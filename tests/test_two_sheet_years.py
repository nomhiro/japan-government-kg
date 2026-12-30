"""同じ事業のレビューシートが2年度分ある版で、二重に数えず、新しい年度を先に出すこと(裁定B137)。

既存の共有fixtureは「同じ事業が2つの年度にある」形を持たないので、専用に作る。
事業・支払先は架空。
"""
from pathlib import Path

import pytest
from rdflib import Dataset
from test_pipeline import DAY, _rs_csv_text, _rs_money_flow_groups, _zip_single_csv
from test_pipeline import houjin_with_a_company as houjin_with_a_company  # noqa: PLC0414
from test_pipeline import tmp_env as tmp_env  # noqa: PLC0414

from jgkg import lake, pipeline
from jgkg.api.kgclient import RdflibKGClient
from jgkg.api.queries import get_entity_detail, get_neighborhood, search_entities
from jgkg.connectors import rs_system
from jgkg.rdf import emit
from jgkg.transform import rs
from jgkg.transform.organization import Organization

BASE = "https://jgkg.norr-tech.com"
CQ_DIR = Path("queries/cq")
MINISTRY = "2000012020001"


def _row(year: int, pid: str) -> rs.RsRow:
    def annual(y: int, initial: int, request: int) -> rs.AnnualBudgetLine:
        return rs.AnnualBudgetLine(
            budget_fiscal_year=str(y), initial_budget=initial, supplementary_budget=0,
            carried_over_from_previous_year=0, reserve_fund=0, total_budget_available=initial,
            executed_amount=0, carried_over_to_next_year=None, next_year_request=request,
        )

    def block(block_id: str, *, paid: bool, sources: tuple[str, ...]) -> rs.ExpenditureBlockLine:
        return rs.ExpenditureBlockLine(
            block_id=block_id, block_name=f"段{block_id}", payee_count=1, role="", amount=year,
            paid_by_government=paid, funded_by=sources, flow_notes=(),
        )

    return rs.RsRow(
        project_id=pid, fiscal_year=str(year), project_name=f"架空の事業{pid}",
        ministry_name="総務省", budget_amount=100, prior_year_executed_amount=None,
        basis_law_citations=(),
        expenditures=(rs.ExpenditureLine(
            block_id="A", recipient_name="架空物産株式会社", recipient_houjin_bangou=None,
            is_bundled=False, amount=year,
        ),),
        blocks=(block("A", paid=True, sources=()), block("B", paid=False, sources=("A",))),
        annual_budgets=(annual(year - 1, 90, 100), annual(year, 100, 110)),
    )


def _kg(*years: int, projects: int = 1) -> Dataset:
    ministry = Organization(
        uri=f"{BASE}/id/org/{MINISTRY}", houjin_bangou=MINISTRY, name="総務省", kind_code="101",
        is_government_organ=True,
    )
    from jgkg.transform.ministry import Ministry

    ref = {"総務省": [Ministry(uri=ministry.uri, houjin_bangou=MINISTRY, name="総務省")]}
    rows = [_row(y, str(p)) for y in years for p in range(1, projects + 1)]
    built = rs.build_projects(rows, ref, {}, {})
    ds = Dataset(default_union=True)
    for part in (
        emit.emit_organizations([ministry], "houjin-bangou", DAY),
        emit.emit_budget(
            built.projects, built.expenditures, built.unresolved, "rs-system", DAY,
            blocks=built.blocks, indirect_costs=built.indirect_costs,
            annual_budgets=built.annual_budgets,
        ),
    ):
        for s, p, o, g in part.quads((None, None, None, None)):
            ds.graph(g).add((s, p, o))
    return ds


def _answer(ds: Dataset, number: int) -> list[tuple[str, ...]]:
    path = next(CQ_DIR.glob(f"cq{number}-*.rq"))
    return [tuple(str(v) for v in r) for r in ds.query(path.read_text(encoding="utf-8"))]


@pytest.mark.parametrize("number", [13, 16, 17, 20])
def test_adding_an_older_sheet_does_not_change_the_answer(number):
    newest_only = _answer(_kg(2026), number)
    assert newest_only, f"CQ{number}の答えが無い(比べる物が無い)"
    assert _answer(_kg(2025, 2026), number) == newest_only


def test_search_lists_the_newer_sheet_first():
    hits = search_entities(RdflibKGClient(_kg(2025, 2026)), BASE, "架空の事業1", limit=1).results
    assert [h.id_path for h in hits] == ["budget/2026/1"]


def test_the_ministry_page_and_graph_keep_the_newer_sheet_when_cut():
    client = RdflibKGClient(_kg(2025, 2026, projects=3))
    detail = get_entity_detail(client, BASE, f"org/{MINISTRY}", limit=3)
    projects = [r.related.id_path for r in detail.relationships["BudgetProject"]]
    assert projects == ["budget/2026/1", "budget/2026/2", "budget/2026/3"]

    near = get_neighborhood(
        client, BASE, f"org/{MINISTRY}", depth=1, node_limit=100, edge_limit=100, fanout_limit=3,
    )
    shown = {n.id_path for n in near.nodes if n.type == "BudgetProject"}
    assert shown == {"budget/2026/1", "budget/2026/2", "budget/2026/3"}


# --- 原本の読み込み ----------------------------------------------------------


def _save_sheet(year: str, *, leave_out: str | None = None) -> None:
    for group, rows in _rs_money_flow_groups().items():
        if group == leave_out:
            continue
        text = _rs_csv_text(group, rows)
        if group in ("project_summary", "budget_summary"):
            text = text.replace("2025", year)
        lake.save("rs-system", DAY, rs_system.filename_for(group, year), _zip_single_csv(text))


@pytest.mark.usefixtures("houjin_with_a_company")
def test_run_reads_every_sheet_year_fetched_on_the_same_day(tmp_path):
    _save_sheet("2025")
    _save_sheet("2026")
    report = pipeline.run(
        {"houjin-bangou": DAY, "rs-system": DAY}, tmp_path / "out", include_all_corporations=True,
    )
    assert report.budget_projects_by_sheet_year == {"2025": 1, "2026": 1}
    assert report.budget_expenditures == 2
    assert report.reference_violations == []


def test_a_sheet_year_with_a_missing_file_stops_instead_of_borrowing_another_year():
    _save_sheet("2025")
    _save_sheet("2026", leave_out="payee_payment_information")
    with pytest.raises(FileNotFoundError, match="2026年度"):
        pipeline._rs_paths_by_year(DAY)


def test_money_flow_must_exist_for_every_sheet_year_or_none():
    _save_sheet("2025")
    _save_sheet("2026", leave_out="payee_payment_block_connection")
    with pytest.raises(FileNotFoundError, match="一部の年度"):
        pipeline._rs_paths_by_year(DAY)


def test_one_year_must_be_named_when_two_were_fetched():
    _save_sheet("2025")
    _save_sheet("2026")
    with pytest.raises(ValueError, match="複数の年度"):
        pipeline._rs_group_paths(DAY)
    assert "2026" in pipeline._rs_group_paths(DAY, "2026")["project_summary"].name
