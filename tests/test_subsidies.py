"""補助金等の交付決定(裁定B144)。資料を探す、読む、書き出す。ネットワークには出ない。"""
import csv
import datetime
import io
import zipfile
from pathlib import Path

import pytest
from fake_subsidies import HEADER, book, number, row
from rdflib import Dataset, URIRef

from jgkg import uris, validate
from jgkg.connectors import subsidies as source
from jgkg.connectors.subsidies import OFFICES
from jgkg.rdf import subsidies as rdf
from jgkg.transform import subsidies as rows

DAY = datetime.date(2025, 4, 1)
MINISTRY = number(900)


def read_one(line: list, **kwargs) -> rows.Award:
    [award] = rows.read(book(line, **kwargs)).awards
    return award


# --- 読む ---


def test_a_row_becomes_an_award():
    assert read_one(row()) == rows.Award(
        number(1), "見本補助金", 1000, None, DAY, "一般会計", "", "見本事業費補助金"
    )


@pytest.mark.parametrize(("cell", "amount"), [
    (1234, 1234), (1234.0, 1234), ("1,234", 1234), ("1,234円", 1234), ("(1,234円)", 1234), ("△ 1,234", -1234),
    ("-1,234", -1234), ("1,234\n(減額交付決定後 1,000)", 1234),
])  # fmt: skip
def test_amounts_are_read(cell, amount):
    assert read_one(row(amount=cell)).amount == amount


@pytest.mark.parametrize("cell", [None, "-", "*", "?", "別紙のとおり", "1,23"])
def test_a_row_without_a_readable_amount_is_only_counted(cell):
    reading = rows.read(book(row(amount=cell)))
    assert (reading.awards, dict(reading.skipped)) == ([], {"no_amount": 1})


@pytest.mark.parametrize(("cell", "day"), [
    (datetime.datetime(2025, 4, 1), DAY),  # noqa: DTZ001 Excelの日付は時差を持たない
    (45748, DAY), ("R7.4.1", DAY), ("令和7年4月1日", DAY), ("令和元年5月1日", datetime.date(2019, 5, 1)),
    ("令和7年4月1日\n令和7年5月1日", None), ("#REF!", None), ("*", None), (None, None), (7, None), ("令和7年13月1日", None),
])  # fmt: skip
def test_days_are_read_and_never_guessed(cell, day):
    assert read_one(row(day=cell)).decided_on == day


@pytest.mark.parametrize(("cell", "reason"), [
    ("法人番号なし", "no_number"), ("-", "no_number"), ("", "no_number"), ("#N/A", "no_number"),
    ("1234567890123", "bad_number"), ("12345678901234", "bad_number"),
    (f"{number(1)}\n{number(2)}", "several_numbers"),
])  # fmt: skip
def test_a_row_without_one_valid_number_is_only_counted(cell, reason):
    reading = rows.read(book(row(no=cell)))
    assert (reading.awards, dict(reading.skipped)) == ([], {reason: 1})


def test_the_number_used_for_people_without_one_is_left_to_the_register():
    """RSが番号の無い支払先に使う値は、検査用の数字が合ってしまう。台帳に無いので載らない。"""
    assert read_one(row(no="9999999999999")).number == "9999999999999"


def test_the_number_may_be_written_with_other_words():
    assert read_one(row(no=f"(見本協会)\n{number(3)}")).number == number(3)
    assert read_one(row(no=int(number(3)))).number == number(3)


def test_notes_totals_and_hidden_sheets_are_not_rows():
    reading = rows.read(book(row(), ["※注記"], [None, "合計", "", 1000], hidden=[HEADER, row()]))
    assert (reading.rows, reading.hidden_sheets) == (1, 1)


def test_the_amount_after_a_change_is_used():
    header = [*HEADER, "(改)交付決定額"]
    award = read_one([*row(amount=1000), 800], header=header)
    assert (award.amount, award.before) == (800, 1000)
    award = read_one([*row(amount=1000), None], header=header)
    assert (award.amount, award.before) == (1000, None)


def test_a_header_of_two_rows_is_joined():
    made = book(
        ["", "", "", "", "項", "目", "", "名称", "", ""],
        ["見本補助金", "一般会計", 800, 1000, "(項)見本費", "(目)見本補助金", DAY, "見本協会", number(1), "見本市"],
        header=["事業名", "支出元会計区分", "交付決定額", "変更前交付決定額", "予算科目", "", "交付決定日", "交付先", "法人番号", "所在地"],
    )  # fmt: skip
    # 「予算科目」は左の列にだけ書いてあり、右の列は下の段の「目」だけになる
    [award] = rows.read(made).awards
    assert (award.amount, award.before, award.ko, award.moku) == (800, 1000, "見本費", "見本補助金")


def test_the_name_of_an_officer_is_never_read():
    made = book([*row(), "見本太郎"], header=[*HEADER, "契約担当官等の氏名"])
    assert "見本太郎" not in repr(rows.read(made))


@pytest.mark.parametrize("header", [
    [h for h in HEADER if h != "交付決定額"], [*HEADER, "法人番号"], ["見本"],
])  # fmt: skip
def test_a_sheet_with_an_unknown_shape_is_refused(header):
    with pytest.raises(rows.Unreadable):
        rows.read(book(row(), header=header))


@pytest.mark.parametrize("body", [b"<html>", b"PK\x03\x04broken", b"\xff\xfe\x00"])
def test_something_else_is_refused(body):
    with pytest.raises(rows.Unreadable):
        rows.read(body)


def test_a_csv_is_read():
    out = io.StringIO()
    csv.writer(out).writerows([HEADER, row()])
    assert len(rows.read(out.getvalue().encode("cp932")).awards) == 1


# --- 探す ---


def office(**kwargs) -> source.Office:
    return source.Office("x", "見本省", "https://example.test/", **kwargs)


def listed(html: str, year: int | None = None, **kwargs) -> list[tuple]:
    found = source.listed_on(office(**kwargs), source.flow(html.encode()), "https://example.test/a/", year)
    return [(i.fiscal_year, i.period, i.title, i.url) for i in found]


def test_files_are_chosen_by_the_heading_before_them():
    html = (
        "<h3>令和8年度</h3><p><a href='b.xlsx'>上半期（4月から9月）</a> <a href='b.pdf'>上半期</a></p>"
        "<h3>令和７年度</h3><a href='c.xlsx'>【下半期】</a><h3>令和6年度</h3><a href='d.xlsx'>上半期</a>"
        "<h3>平成30年度</h3><a href='e.xlsx'>上半期</a>"
    )
    assert listed(html, link="半期") == [
        (2026, "上半期", "上半期（4月から9月）", "https://example.test/a/b.xlsx"),
        (2025, "下半期", "【下半期】", "https://example.test/a/c.xlsx"),
    ]


def test_an_old_file_under_a_new_heading_is_not_taken():
    html = "<h3>令和7年度</h3><a href='a.xlsx'>補助金(平成30年度上半期分)</a>"
    assert listed(html) == []


def test_only_the_section_of_subsidies_is_read():
    html = "<a href='a.xlsx'>EXCEL</a><h3>補助金</h3><a href='b.xlsx'>EXCEL</a><a href='c.xlsx'></a><h3>委託費</h3><a href='d.xlsx'>EXCEL</a>"
    assert [i[3][-6:] for i in listed(html, 2025, start="^補助金$", end="委託費")] == ["b.xlsx"]
    assert len(listed(html, 2025, start="^補助金$", end="委託費", untitled=True)) == 2


# --- 書き出す ---


def document(*lines: list, url="https://example.test/1.xlsx", period="上半期", account="") -> rdf.Document:
    return rdf.Document("mhlw", "見本省", 2025, period, url, account, rows.read(book(*lines)))


def emitted(documents, tmp_path: Path, missing=(), **kwargs) -> tuple[rdf.Emitted, Dataset, Path]:
    path = tmp_path / "s.nq"
    graph = uris.graph_uri("subsidy-awards", datetime.date(2027, 1, 2))
    with path.open("w", encoding="utf-8", newline="\n") as f:
        done = rdf.emit(documents, {"見本省": MINISTRY}, lambda n: n not in missing, graph, f, **kwargs)
    found = Dataset(default_union=True)
    found.parse(path, format="nquads")
    return done, found, path


def test_each_site_has_its_own_graph_and_its_own_page_as_the_source():
    day = datetime.date(2027, 1, 2)
    some = [rdf.Document(o, "見本省", y, "上半期", "https://example.test/1", "", None, f"{o}{y}", datetime.date(y + 1, 1, 1))
            for o, y in (("mhlw", 2025), ("maff", 2025), ("maff", 2026))]  # fmt: skip
    groups = rdf.by_office(some)
    assert {o: len(ds) for o, ds in groups.items()} == {"maff": 2, "mhlw": 1}
    graph, about = rdf.described("maff", groups["maff"], day)
    assert graph == uris.graph_uri("subsidy-awards-maff", day)
    found = {p.split("/")[-1].split("#")[-1]: {str(o) for o in about.objects(URIRef(graph), p)} for p in set(about.predicates())}
    assert found["wasDerivedFrom"] == {"https://www.maff.go.jp/j/aid/kohu_kettei/kouhu_r08.html"}
    assert found["source"] == {"補助金等の交付決定(農林水産省)"}
    assert found["sourceSha256"] == {"maff2025", "maff2026"}
    assert found["generatedAtTime"] == {"2027-01-01"}  # 一番新しい資料を取った日
    # どのサイトも、公表ページのURLを作れる
    for office in OFFICES:
        _, about = rdf.described(office.key, some[:1], day)
        assert "{" not in "".join(map(str, about.objects()))


def values(found: Dataset, predicate: str) -> list:
    return sorted(o.toPython() for o in found.objects(None, uris_term(predicate)))


def uris_term(name: str) -> URIRef:
    return URIRef(uris.term_uri("budget", name))


def test_the_graph_passes_the_schema_and_every_row_is_counted(tmp_path):
    lines = [row(), row(no=number(2), amount=-5), row(no="なし"), row(no=number(3)), row(amount="-")]
    project = uris.budget_uri("2026", "1")
    done, found, path = emitted(
        [document(*lines)], tmp_path, missing={number(3)},
        used_by=lambda ministry, account, kou, moku: [project] if moku == "見本事業費補助金" else [],
    )  # fmt: skip
    assert all(r.conforms for r in validate.validate_stream(path, Path("schema/generated"), tmp_path))
    assert done.counts() == {
        "rows": 5, "awards": 2, "programs": 1, "disclosures": 1, "items": 1,
        "not_shown_no_amount": 1, "not_shown_no_number": 1, "not_shown_not_registered": 1,
    }  # fmt: skip
    assert (values(found, "awardAmount"), values(found, "rowsPublished"), values(found, "rowsNotShown")) == ([-5, 1000], [5], [3])
    assert [str(o) for o in found.objects(None, uris_term("usedByProject"))] == [project]


def test_the_name_of_a_payee_is_not_written(tmp_path):
    _, _, path = emitted([document(row(payee="見本太郎"))], tmp_path)
    assert "見本太郎" not in path.read_text(encoding="utf-8")


def test_the_terms_that_other_questions_read_are_not_used(tmp_path):
    """RSの支出と同じ述語を使うと、型で絞らない問い合わせが、同じお金を二重に数える。"""
    _, found, _ = emitted([document(row())], tmp_path)
    used = {str(p).rsplit("#")[-1] for p in found.predicates()}
    assert not used & {"recipient", "ministry", "fiscalYear", "amount_jpy", "project", "projectName"}


def test_an_award_keeps_its_uri_when_other_rows_change(tmp_path):
    one, two = row(), row(no=number(2))
    before = set(emitted([document(one, two)], tmp_path)[1].subjects(uris_term("awardAmount")))
    after = set(emitted([document(two, row(no=number(3)), one)], tmp_path)[1].subjects(uris_term("awardAmount")))
    assert before < after


def test_the_same_row_twice_is_two_awards(tmp_path):
    _, found, _ = emitted([document(row(), row())], tmp_path)
    first, second = sorted(map(str, found.subjects(uris_term("awardAmount"))))
    assert second == f"{first}-2"


def test_the_uri_of_an_award_is_fixed():
    """ここが変わると、公開した決定のURIが全部変わる。"""
    [award] = document(row()).reading.awards
    uri = uris.subsidy_award_uri(2025, MINISTRY, rdf._parts(document(row()), award))
    assert uri.endswith(f"/id/subsidy-award/2025/{MINISTRY}/28057677b4c99afa")


def test_the_account_of_the_link_is_used_when_the_file_has_none(tmp_path):
    _, found, _ = emitted([document(row(account=None), account="見本特別会計")], tmp_path)
    assert values(found, "itemAccount") == ["見本特別会計"]


# --- 同じ科目を使う事業 ---


@pytest.fixture
def table(tmp_path) -> Path:
    header = list(rows.ProjectsByItem.COLUMNS)
    lines = [
        ["1", "見本省", "見本庁", "2025", "一般会計", "", "見本費", "見本補助金"],
        ["2", "見本省", "見本省", "2025", "見本特別会計", "見本勘定", "見本費", "見本補助金"],
        ["3", "見本省", "見本省", "2023", "一般会計", "", "見本費", "見本補助金"],
        ["4", "見本省", "見本省", "2025", "一般会計", "", "作例費", "見本補助金"],
    ]
    out = io.StringIO()
    csv.writer(out).writerows([header, *lines])
    path = tmp_path / "2-2.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("2-2.csv", out.getvalue().encode("utf-8-sig"))
    return path


@pytest.mark.parametrize(("item", "projects"), [
    (("見本省", "一般会計", "見本費", "見本補助金"), {"1"}),
    (("見本庁", "一般会計", "見本費", "見本補助金"), {"1"}),
    (("見本省", "見本特別会計(見本勘定)", "見本費", "見本補助金"), {"2"}),
    (("見本省", "見本特別会計", "", "見本補助金"), {"2"}),
    (("見本省", "", "見本費", "見本補助金"), {"1", "2"}),
    (("見本省", "一般会計", "", "見本補助金"), {"1", "4"}),
    (("見本省", "一般会計", "見本費", ""), {"1"}),
    (("作例省", "一般会計", "見本費", "見本補助金"), set()),
])  # fmt: skip
def test_projects_that_use_the_same_item(table, item, projects):
    assert rows.ProjectsByItem(table, {2025, 2026})(*item) == projects


def test_the_offices_written_on_the_site_are_the_ones_we_read():
    shown = Path("frontend/src/lib/subsidies.ts").read_text(encoding="utf-8").split("SUBSIDY_OFFICES = [")[1]
    offices = [name for o in source.OFFICES for name in (o.ministry, o.other_ministry[1]) if name]
    assert shown.split("]")[0].replace(chr(34), "").replace("\n", "").replace(" ", "").strip(",").split(",") == offices
