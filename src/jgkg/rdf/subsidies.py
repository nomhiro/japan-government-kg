"""補助金等の交付決定を、N-Quadsの行として書く(裁定B144)。

十数万件あるので、rdflibのDatasetには載せない。法人(`stream_emit`)と同じく、1つの物の全部の行を
続けて書き、`validate.validate_stream` で小分けに検証する。参照先(法人、府省、補助金、資料、科目)は、
ここで実在を確かめた物だけを書く。
"""
import datetime
import json
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import IO

from rdflib import RDF, Graph, Literal, URIRef
from rdflib.namespace import SKOS

from jgkg import lake, uris
from jgkg.connectors.subsidies import OFFICES, SOURCE_ID, plain
from jgkg.rdf.provenance import provenance_graph
from jgkg.rdf.stream_emit import _n3_line
from jgkg.transform import subsidies as rows

INDEX = "index.json"


@dataclass(frozen=True)
class Document:
    """公表資料1つと、その中身。"""

    office: str  # 公表しているサイトの略号(`connectors.subsidies.OFFICES`)。グラフをこれで分ける
    ministry: str
    fiscal_year: int
    period: str
    url: str
    account: str  # 資料の中に会計の欄が無い府省で、リンクの文字から読んだ会計
    reading: rows.Reading
    sha256: str = ""
    fetched_on: datetime.date | None = None  # この資料を初めて取った日。無ければ一式の日

    @property
    def covered(self) -> str:
        return f"令和{self.fiscal_year - 2018}年度{self.period}"


@dataclass
class Emitted:
    """書いた件数。名前は持たない。"""

    awards: int = 0
    programs: int = 0
    disclosures: int = 0
    items: int = 0
    rows: int = 0
    not_shown: Counter[str] = field(default_factory=Counter)

    def add(self, other: "Emitted") -> None:
        for name in ("awards", "programs", "disclosures", "items", "rows"):
            setattr(self, name, getattr(self, name) + getattr(other, name))
        self.not_shown += other.not_shown

    def counts(self) -> dict[str, int]:
        """報告に載せる件数。読んだ行と、載せた行と載せない行の合計が合わなければ止める。"""
        if self.rows != self.awards + sum(self.not_shown.values()):
            raise ValueError("補助金の行の数が合わない")
        return {
            "rows": self.rows, "awards": self.awards, "programs": self.programs,
            "disclosures": self.disclosures, "items": self.items,
            **{f"not_shown_{reason}": n for reason, n in sorted(self.not_shown.items())},
        }  # fmt: skip


def load(fetched_on: datetime.date) -> list[Document]:
    """レイクに置いた一式を読む。一覧に無いファイルは読まない。"""
    index = json.loads(lake.load(SOURCE_ID, fetched_on, INDEX))
    documents = []
    for entry in index["files"]:
        snapshot = lake.find(SOURCE_ID, fetched_on, entry["file"])
        if snapshot is None:
            raise FileNotFoundError(f"補助金の資料がレイクに無い: {entry['file']}")
        documents.append(Document(
            office=entry["office"], ministry=entry["ministry"], fiscal_year=entry["fiscal_year"], period=entry["period"],
            url=entry["url"], account=entry["account"], reading=rows.read(snapshot.path.read_bytes()),
            sha256=snapshot.sha256, fetched_on=datetime.date.fromisoformat(entry["fetched_on"]),
        ))  # fmt: skip
    if not documents:
        raise ValueError("補助金の資料が1つも無い")
    return documents


def by_office(documents: Iterable[Document]) -> dict[str, list[Document]]:
    """公表しているサイトごとに分ける。出典(公表ページ)がサイトごとに違うため、グラフも分ける。"""
    found: dict[str, list[Document]] = {}
    for document in documents:
        found.setdefault(document.office, []).append(document)
    return dict(sorted(found.items()))


def described(
    office: str, documents: list[Document], fetched_on: datetime.date
) -> tuple[str, Graph]:
    """(そのサイトのグラフのURI, グラフについての記述)。

    取得日は、そのサイトで一番新しい資料を取った日にする。取れなかった府省は前の資料を使い続けるので、
    一式の日を書くと、実際より新しく見える。
    """
    site = next(o for o in OFFICES if o.key == office)
    page = site.page.format(wareki=max(d.fiscal_year for d in documents) - 2018)
    graph_uri = uris.graph_uri(f"{SOURCE_ID}-{office}", fetched_on)
    return graph_uri, provenance_graph(
        graph_uri, SOURCE_ID, max(d.fetched_on or fetched_on for d in documents), sha256=sorted({d.sha256 for d in documents}),
        url=page, name=f"補助金等の交付決定({site.ministry})",
    )


def numbers(documents: Iterable[Document]) -> set[int]:
    """交付先の法人番号。法人の台帳から読む範囲を決めるために使う。"""
    return {int(award.number) for document in documents for award in document.reading.awards}


def emit(
    documents: list[Document],
    ministry_numbers: Mapping[str, str],
    exists: Callable[[str], bool],
    graph_uri: str,
    out: IO[str],
    used_by: Callable[[str, str, str, str], Iterable[str]] = lambda *_: (),
) -> Emitted:
    """`exists(法人番号)` が偽の交付先は載せず、件数だけを数える。

    `used_by(府省の名前, 会計, 項, 目)` は、その科目を使う事業のURI。実在する物だけを返すこと。
    """
    names = {number: name for name, number in ministry_numbers.items()}
    done = Emitted()
    graph = URIRef(graph_uri).n3()
    base = uris.term_uri("budget", "")

    def write(subject: str, kind: str, values: Iterable[tuple[str, str]]) -> None:
        s = URIRef(subject).n3()
        out.write(_n3_line(s, RDF.type.n3(), URIRef(base + kind).n3(), graph))
        for predicate, value in values:
            p = SKOS.prefLabel.n3() if predicate == "label" else URIRef(base + predicate).n3()
            out.write(_n3_line(s, p, value, graph))

    shown: list[tuple[Document, str, list[rows.Award]]] = []
    for document in documents:
        ministry = ministry_numbers[document.ministry]  # 名簿に無ければ、コードの誤りなので止める
        kept = [award for award in document.reading.awards if exists(award.number)]
        skipped = document.reading.skipped + Counter(
            not_registered=len(document.reading.awards) - len(kept)
        )
        done.rows += document.reading.rows
        done.not_shown += skipped
        shown.append((document, ministry, kept))

    for document, ministry, kept in shown:
        write(uris.subsidy_disclosure_uri(ministry, document.url), "SubsidyDisclosure", [
            ("grantingMinistry", _iri(uris.org_uri(ministry))),
            ("awardFiscalYear", _literal(document.fiscal_year)),
            ("coveredPeriod", _literal(document.covered)),
            ("sourceUrl", _literal(document.url)),
            ("rowsPublished", _literal(document.reading.rows)),
            ("rowsNotShown", _literal(document.reading.rows - len(kept))),
        ])  # fmt: skip
        done.disclosures += 1

    programs = {(ministry, award.program) for _, ministry, kept in shown for award in kept}
    for ministry, name in sorted(programs):
        write(uris.subsidy_program_uri(ministry, name), "SubsidyProgram", [
            ("label", Literal(name, lang="ja").n3()),
            ("grantingMinistry", _iri(uris.org_uri(ministry))),
        ])  # fmt: skip
    done.programs = len(programs)

    items = {
        (ministry, *item)
        for document, ministry, kept in shown for award in kept if (item := item_of(document, award))
    }
    for ministry, account, kou, moku in sorted(items):
        write(uris.budget_item_uri(ministry, account, kou, moku), "BudgetItem", [
            ("label", Literal(moku or kou, lang="ja").n3()),
            ("grantingMinistry", _iri(uris.org_uri(ministry))),
            *((p, _literal(v)) for p, v in
              (("itemAccount", account), ("itemKou", kou), ("itemMoku", moku)) if v),
            *(("usedByProject", _iri(p)) for p in sorted(used_by(names[ministry], account, kou, moku))),
        ])  # fmt: skip
    done.items = len(items)

    seen: Counter[str] = Counter()
    for document, ministry, kept in shown:
        for award in kept:
            first = uris.subsidy_award_uri(document.fiscal_year, ministry, _parts(document, award))
            seen[first] += 1
            subject = uris.subsidy_award_uri(
                document.fiscal_year, ministry, _parts(document, award), seen[first]
            )
            write(subject, "SubsidyAward", _award_values(document, ministry, award))
            done.awards += 1
    return done


def item_of(document: Document, award: rows.Award) -> tuple[str, str, str] | None:
    """(会計, 項, 目)。項も目も書いていなければ None。"""
    if not award.ko and not award.moku:
        return None
    return award.account or plain(document.account), award.ko, award.moku


def _parts(document: Document, award: rows.Award) -> tuple[str, ...]:
    """決定のURIの材料。**順と書き方を変えない**(`uris.subsidy_award_uri`)。"""
    return (
        document.period, award.number, award.program, award.account or plain(document.account),
        award.ko, award.moku, str(award.amount),
        "" if award.before is None else str(award.before),
        "" if award.decided_on is None else award.decided_on.isoformat(),
    )  # fmt: skip


def _award_values(
    document: Document, ministry: str, award: rows.Award
) -> Iterator[tuple[str, str]]:
    yield "underProgram", _iri(uris.subsidy_program_uri(ministry, award.program))
    yield "awardedTo", _iri(uris.org_uri(award.number))
    yield "inDisclosure", _iri(uris.subsidy_disclosure_uri(ministry, document.url))
    yield "awardAmount", _literal(award.amount)
    if award.before is not None:
        yield "amountBeforeChange", _literal(award.before)
    if award.decided_on is not None:
        yield "decidedOn", _literal(award.decided_on)
    if item := item_of(document, award):
        yield "chargedTo", _iri(uris.budget_item_uri(ministry, *item))


def _iri(uri: str) -> str:
    return URIRef(uri).n3()


def _literal(value: str | int | datetime.date) -> str:
    return Literal(value).n3()
