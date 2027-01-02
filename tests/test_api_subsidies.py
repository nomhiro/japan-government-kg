"""補助金等の交付決定を、APIがどう返すか(裁定B144)。"""
import datetime
from pathlib import Path

import phase1_fixture as fx
import pytest
from fake_subsidies import book, number, row
from rdflib import Dataset, Graph, URIRef

from jgkg import uris
from jgkg.api.kgclient import RdflibKGClient
from jgkg.api.queries import get_entity_detail, get_neighborhood, search_entities
from jgkg.rdf import provenance
from jgkg.rdf import subsidies as rdf
from jgkg.transform import subsidies as rows

BASE = "https://jgkg.norr-tech.com"
DAY = datetime.date(2027, 1, 2)
MINISTRY = fx.KOUSEIROUDOU_BANGOU
COMPANY = fx.WOLFSTYLE_BANGOU
PROJECT = f"budget/2025/{fx.PROJECT_CORE}"


@pytest.fixture(autouse=True)
def tmp_env(tmp_path, monkeypatch):
    monkeypatch.setenv("JGKG_BASE_URI", BASE)
    monkeypatch.setenv("JGKG_LAKE_DIR", str(tmp_path / "lake"))
    monkeypatch.setenv("JGKG_QUARANTINE_DIR", str(tmp_path / "quarantine"))
    from jgkg.config import get_settings
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _add_subsidies(kg: Dataset, folder: Path) -> None:
    lines = [row(no=COMPANY, amount=n) for n in range(100, 1000, 100)]
    documents = [
        rdf.Document("mhlw", "見本省", year, "上半期", f"https://example.test/{year}.xlsx", "", rows.read(book(*some)))
        for year, some in ((2024, lines[:1]), (2025, [*lines[1:], row(no=number(3), amount=5, day=None)]))
    ]  # fmt: skip
    graph = uris.graph_uri("subsidy-awards", DAY)
    with (folder / "s.nq").open("w", encoding="utf-8", newline="\n") as f:
        rdf.emit(documents, {"見本省": MINISTRY}, lambda _: True, graph, f,
                 lambda *_: [uris.budget_uri("2025", fx.PROJECT_CORE)])  # fmt: skip
    kg.parse(folder / "s.nq", format="nquads")
    described: Graph = provenance.provenance_graph(graph, "subsidy-awards", DAY)
    for triple in described:
        kg.graph(URIRef(f"{BASE}/graph/provenance")).add(triple)


@pytest.fixture
def clients(tmp_path) -> tuple[RdflibKGClient, RdflibKGClient]:
    """補助金を足す前と、足した後。"""
    before = fx.build_dataset(tmp_path / "before")
    after = Dataset(default_union=True)
    after.parse(data=before.serialize(format="nquads"), format="nquads")
    _add_subsidies(after, tmp_path)
    return RdflibKGClient(before), RdflibKGClient(after)


@pytest.mark.parametrize("id_path", [f"org/{MINISTRY}", f"org/{COMPANY}", PROJECT])
@pytest.mark.parametrize("limit", [1, 2, 50])
def test_subsidies_never_push_out_what_was_shown_before(clients, id_path, limit):
    """述語の名前順に1つの上限で取ると、予算事業や支出が押し出される。"""
    before, after = (get_entity_detail(c, BASE, id_path, limit) for c in clients)

    def without_subsidies(detail) -> dict:
        return {k: v for k, v in detail.relationships.items() if "Subsidy" not in k and k != "BudgetItem"}

    assert without_subsidies(after) == without_subsidies(before)
    assert set(after.relationships) > set(before.relationships)


@pytest.mark.parametrize("id_path", [f"org/{MINISTRY}", f"org/{COMPANY}", PROJECT])
def test_the_picture_takes_subsidies_last(clients, id_path):
    before = get_neighborhood(clients[0], BASE, id_path, 1, 100, 200, 25)
    room = len(before.edges)
    after = get_neighborhood(clients[1], BASE, id_path, 1, 100, 200, room)
    assert after.edges == before.edges
    assert len(get_neighborhood(clients[1], BASE, id_path, 1, 100, 200, 25).edges) > room


def test_awards_come_newest_year_first_then_the_largest_with_their_contents(clients):
    detail = get_entity_detail(clients[1], BASE, f"org/{COMPANY}", 3)
    shown = [detail.subsidy_awards[r.related.id] for r in detail.relationships["SubsidyAward"]]
    assert [a.amount for a in shown] == [900, 800, 700]
    assert (shown[0].program.label, shown[0].decided_on) == ("見本補助金", "2025-04-01")
    assert shown[0].recipient.id_path == f"org/{COMPANY}"
    assert detail.relationships_truncated
    [total] = [t for t in detail.incoming_totals if t.type == "SubsidyAward"]
    assert (total.predicate, total.total) == ("awardedTo", 9)
    everything = get_entity_detail(clients[1], BASE, f"org/{COMPANY}", 50).relationships["SubsidyAward"]
    assert everything[-1].related.id_path.startswith("subsidy-award/2024/")


def test_an_award_without_a_day_says_so(clients):
    [program] = [h for h in search_entities(clients[1], BASE, "見本補助金", 20).results]
    assert (program.type, program.summary) == ("SubsidyProgram", "厚生労働省")
    detail = get_entity_detail(clients[1], BASE, program.id_path, 50)
    assert detail.relationships["Ministry"][0].predicate == "grantingMinistry"
    smallest = [a for a in detail.subsidy_awards.values() if a.amount == 5]
    assert [(a.decided_on, a.amount_before_change, a.recipient.label) for a in smallest] == [(None, None, None)]


def test_the_papers_of_an_office_come_before_the_names_of_its_subsidies(clients):
    detail = get_entity_detail(clients[1], BASE, f"org/{MINISTRY}", 2)
    papers = detail.relationships["SubsidyDisclosure"]
    assert [r.related.described_by.value for r in papers] == ["令和7年度上半期", "令和6年度上半期"]
    assert "SubsidyProgram" not in detail.relationships


def test_an_award_is_told_apart_by_its_amount(clients):
    detail = get_entity_detail(clients[1], BASE, f"org/{COMPANY}", 1)
    [relation] = detail.relationships["SubsidyAward"]
    award = get_entity_detail(clients[1], BASE, relation.related.id_path, 50)
    assert (award.label, award.described_by.predicate, award.described_by.value) == (None, "awardAmount", "900")
    assert set(award.relationships) == {"Organization", "SubsidyProgram", "SubsidyDisclosure", "BudgetItem"}
