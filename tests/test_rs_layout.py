"""2026年11月からのRSの様式を、以前の形に直して読むこと(裁定B137)。

材料はすべて架空。同じ中身を以前の様式と新しい様式で書き、`parse_rs` の答えが
同じになることを見る(実データの2025年度全件でも同じ突き合わせをした)。
"""
import csv
from pathlib import Path

import pytest

from jgkg.transform import rs, rs_columns, rs_layout
from jgkg.transform.rs_columns import ColumnLayoutError

COL = rs_columns.RS_FILES["payee_payment_information"].col


def _write(path: Path, header, rows) -> Path:
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    return path


def _by_title(header, values: dict[str, str]) -> list[str]:
    row = [""] * len(header)
    for title, value in values.items():
        row[header.index(title)] = value
    return row


def _budget(year: str, **totals: str) -> list[str]:
    h = rs_layout.BUDGET_SUMMARY_HEADER
    row = _by_title(h, {"予算年度": year, "会計区分": "一般会計"})
    row[2] = "1"
    for title, value in totals.items():
        row[h.index(f"{title}（一般会計・特別会計合計）")] = value
    return row


def _payee(**values: str) -> list[str]:
    row = [""] * len(rs_layout.PAYEE_HEADER)
    row[COL["project_id"]] = "1"
    for key, value in values.items():
        row[COL[key]] = value
    return row


def _parse(tmp_path: Path, *, budget=(), payee=(), year="2026", sheet_year=None, name="架空の事業"):
    files = rs_columns.RS_FILES
    spec = files["project_summary"]
    project = [""] * spec.expected_columns
    for key, value in {"project_id": "1", "fiscal_year": year, "project_name": name,
                       "ministry_name": "総務省"}.items():
        project[spec.col[key]] = value
    stats = rs.RsParseStats()
    paths = {
        "project_summary": _write(tmp_path / "p.csv", spec.full_header, [project]),
        "budget_summary": _write(tmp_path / "b.csv", rs_layout.BUDGET_SUMMARY_HEADER, budget),
        "policy_measure_laws_and_regulations": _write(
            tmp_path / "l.csv", files["policy_measure_laws_and_regulations"].full_header, []),
        "payee_payment_information": _write(tmp_path / "e.csv", rs_layout.PAYEE_HEADER, payee),
    }
    (row,) = rs.parse_rs(paths, stats=stats, sheet_year=sheet_year)
    return row, stats


def test_the_year_total_repeated_on_every_account_row_is_taken_once(tmp_path):
    row, stats = _parse(tmp_path, budget=[
        _budget("2026", 当初予算="300", 執行額=""), _budget("2026", 当初予算="300", 執行額=""),
    ])
    (annual,) = row.annual_budgets
    assert (row.budget_amount, annual.initial_budget) == (300, 300)
    assert annual.executed_amount == 0, "空欄は0として読む"
    assert annual.carried_over_to_next_year is None, "無くなった列を0と書かない"
    assert stats.layout.budget_totals_blank_as_zero == 6


def test_totals_that_differ_between_rows_stop_the_build(tmp_path):
    with pytest.raises(ColumnLayoutError, match="行によって違う"):
        _parse(tmp_path, budget=[_budget("2026", 当初予算="300"), _budget("2026", 当初予算="301")])


def test_a_row_without_a_budget_year_is_skipped_only_when_it_has_no_amount(tmp_path):
    row, stats = _parse(tmp_path, budget=[_budget("")])
    assert row.annual_budgets == () and stats.layout.budget_rows_without_year == 1
    with pytest.raises(ColumnLayoutError, match="予算年度が空"):
        _parse(tmp_path, budget=[_budget("", 当初予算="1")])


def test_folded_payee_rows_give_blocks_payees_and_contracts(tmp_path):
    row, stats = _parse(tmp_path, payee=[
        _payee(block_number="A", block_name="架空の段", block_payee_count="2",
               expenditure_role="役割", block_amount="150", recipient_name="架空物産株式会社",
               expenditure_amount="100", contract_amount="100"),
        _payee(block_number="A", recipient_name="架空商事株式会社",
               expenditure_amount="30", contract_amount="30"),
        _payee(block_number="A", recipient_name="架空商事株式会社",
               expenditure_amount="20", contract_amount="20"),
    ])
    assert stats.payee_rows_block == 1
    # 以前の様式と同じ、ブロックの中の名前順(URIの連番がこの順で決まる)
    assert [(e.recipient_name, e.amount) for e in row.expenditures] == [
        ("架空商事株式会社", 50), ("架空物産株式会社", 100),
    ]
    assert stats.layout.payees_merged == 1
    assert stats.payee_rows_contract_detail == 3


@pytest.mark.parametrize("written", ["40", ""])
def test_a_missing_payee_total_is_restored_only_when_contracts_match_the_block(tmp_path, written):
    """同額の契約が2件あると1件分しか書かれない(2025年度)/空のまま(2026年度)。"""
    payee = [
        _payee(block_number="A", block_name="架空の段", block_amount="80",
               recipient_name="架空物産株式会社", expenditure_amount=written, contract_amount="40"),
        _payee(block_number="A", recipient_name="架空物産株式会社", contract_amount="40"),
    ]
    row, stats = _parse(tmp_path, payee=payee)
    assert [e.amount for e in row.expenditures] == [80]
    assert stats.layout.payees_restored_from_contracts == 1

    payee[0][COL["block_amount"]] = "90"  # 契約を足しても合わないなら、直さない
    row, stats = _parse(tmp_path, payee=payee)
    assert [e.amount for e in row.expenditures] == ([40] if written else [])
    assert stats.layout.payees_restored_from_contracts == 0


def test_an_unknown_header_still_stops(tmp_path):
    header = ("知らない列", *rs_layout.PAYEE_HEADER[1:])
    path = _write(tmp_path / "x.csv", header, [])
    with pytest.raises(ColumnLayoutError):
        list(rs._group_rows("payee_payment_information", path))


def test_the_sheet_year_must_match_the_rows(tmp_path):
    with pytest.raises(ColumnLayoutError, match="2026年度のファイルに'2025'年度"):
        _parse(tmp_path, year="2025", sheet_year="2026")


def test_a_line_break_inside_a_project_name_becomes_a_space(tmp_path):
    row, _ = _parse(tmp_path, name="架空の\n事業")
    assert row.project_name == "架空の 事業"
