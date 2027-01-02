"""自動で作った版の検査。公開中の版との比べ方と、名前の一覧。氏名と事業は作り物。"""
import copy
import json
import os
import sys
import time

import httpx
import pytest

from jgkg import refresh_checks
from jgkg.payee_names import WITHHELD

BASE = "https://jgkg.norr-tech.com"
TYPE = "<http://www.w3.org/1999/02/22-rdf-syntax-ns#type>"
LABEL = "<http://www.w3.org/2004/02/skos/core#prefLabel>"
REPORT = {"budget_ministries_unresolved": 0, "budget_block_connection_read": True, "budget_blocks": 3}


def _quad(s: str, p: str, o: str, graph: str) -> str:
    p = p if p.startswith("<") else f"<{BASE}/def/budget#{p}>"
    return f"<{BASE}/id/{s}> {p} {o} <{BASE}/graph/{graph}/2026-12-30> ."


def _project(year: int, number: int, amount: int | None = 100) -> list[str]:
    s = f"budget/{year}/{number}"
    rows = [
        _quad(s, LABEL, f'"架空の事業{number}"@ja', "rs-system"),
        _quad(s, TYPE, f"<{BASE}/def/budget#BudgetProject>", "rs-system"),
    ]
    if amount is not None:
        rows.append(_quad(s, "budgetAmount", f'"{amount}"^^<http://www.w3.org/2001/XMLSchema#integer>', "rs-system"))
    return rows


def _payee(name: str, role: str) -> list[str]:
    s = "budget/2026/1/1"
    return [
        _quad(s, TYPE, f"<{BASE}/def/budget#Expenditure>", "rs-system"),
        _quad(s, LABEL, f'"{name}"@ja', "rs-system"),
        _quad(s, "role", f'"{role}"', "rs-system"),
    ]


def _read(tmp_path, *groups: list[str]) -> refresh_checks.Contents:
    path = tmp_path / "kg.nq"
    path.write_text("\n".join(line for g in groups for line in g) + "\n", encoding="utf-8", newline="\n")
    return refresh_checks.read(path)


def test_the_counts_come_from_the_kg_itself(tmp_path):
    law = _quad("law/1", TYPE, f"<{BASE}/def/law#Law>", "egov-law")
    orgs = [_quad(f"org/{n}", TYPE, f"<{BASE}/def/org#Organization>", "houjin-bangou-payees") for n in (1, 2)]
    found = _read(
        tmp_path, _project(2025, 1), _project(2026, 1, 40), _project(2026, 2, None), _payee("架空物産", ""),
        [law, *orgs],
    )  # fmt: skip
    assert found.summary() == {
        "projects_by_year": {"2025": 1, "2026": 2},
        "initial_budget_by_year": {"2025": 100, "2026": 40},
        "laws": 1,
        "corporations": 2,
        "awards": {},
    }


def test_subsidies_are_counted_by_office_and_their_names_are_listed(tmp_path):
    def award(year: int, n: str) -> str:
        return _quad(f"subsidy-award/{year}/1000000000001/{n}", TYPE, f"<{BASE}/def/budget#SubsidyAward>", "subsidy-awards")

    program = _quad("subsidy-program/1000000000001/x", LABEL, '"見本補助金"@ja', "subsidy-awards")
    found = _read(tmp_path, [award(2025, "a"), award(2025, "a-2"), award(2026, "b"), program])
    assert found.summary()["awards"] == {"2025/1000000000001": 2, "2026/1000000000001": 1}
    assert found.strings == {("subsidy", "見本補助金")}


def test_the_first_release_with_subsidies_is_not_a_loss():
    assert refresh_checks.problems({**SUMMARY, "awards": {}}, SUMMARY, REPORT) == []


SUMMARY = {
    "projects_by_year": {"2025": 1000, "2026": 1000},
    "initial_budget_by_year": {"2025": 5000, "2026": 5000},
    "laws": 1000,
    "corporations": 1000,
    "awards": {"2025/1000000000001": 100},
}


def _changed(key: str, value) -> dict:
    new = copy.deepcopy(SUMMARY)
    if isinstance(value, dict):
        new[key].update(value)
    else:
        new[key] = value
    return new


@pytest.mark.parametrize(("key", "value"), [
    ("projects_by_year", {"2025": 900}), ("projects_by_year", {"2027": 900}),
    ("projects_by_year", {"2026": 3000}), ("laws", 950), ("corporations", 2000),
    ("awards", {"2025/1000000000001": 90}), ("awards", {"2026/1000000000001": 1}),
])  # fmt: skip
def test_growth_and_small_losses_pass(key, value):
    assert refresh_checks.problems(SUMMARY, _changed(key, value), REPORT) == []


@pytest.mark.parametrize(("key", "value", "word"), [
    ("projects_by_year", {"2025": 899}, "2025年度の事業数"),
    ("initial_budget_by_year", {"2026": 4499}, "2026年度の当初予算"),
    ("laws", 949, "法令"), ("corporations", 949, "法人"),
    ("awards", {"2025/1000000000001": 89}, "補助金の交付決定"),
])  # fmt: skip
def test_a_large_loss_stops_the_release(key, value, word):
    (found,) = refresh_checks.problems(SUMMARY, _changed(key, value), REPORT)
    assert word in found


def test_a_lost_year_stops_the_release_even_if_the_total_grew():
    new = _changed("projects_by_year", {"2027": 9000})
    del new["projects_by_year"]["2025"]
    assert refresh_checks.problems(SUMMARY, new, REPORT) == ["2025年度が無い"]


@pytest.mark.parametrize("wrong", [
    {"budget_ministries_unresolved": 1}, {"budget_ministries_unresolved": None},
    {"budget_block_connection_read": False}, {"budget_blocks": 0}, {"budget_blocks": None},
])  # fmt: skip
def test_a_pipeline_report_with_a_hole_stops_the_release(wrong):
    assert len(refresh_checks.problems(SUMMARY, SUMMARY, {**REPORT, **wrong})) == 1


def test_the_list_for_the_owner_shows_what_changed(tmp_path):
    old = _read(tmp_path, _project(2026, 1), _payee("見本太郎", "見本太郎による講演"))
    new = _read(tmp_path, _project(2026, 2), _payee(WITHHELD, "新しい調査"), _project(2026, 1))
    withheld = {"見本太郎", "見本太郎による講演", "前から伏せている名前"}
    assert refresh_checks.names(old, new, withheld) == {
        "new_shown": [
            {"kind": "project", "value": "架空の事業2"}, {"kind": "text", "value": "新しい調査"},
        ],
        "withheld": sorted(withheld),
        "was_shown_now_withheld": ["見本太郎", "見本太郎による講演"],
    }  # fmt: skip


def test_a_name_still_shown_elsewhere_is_not_called_withheld(tmp_path):
    kg = _read(tmp_path, _payee("見本", "見本"))
    assert refresh_checks.names(kg, kg, {"見本"})["was_shown_now_withheld"] == []


def test_the_report_carries_numbers_only(tmp_path, monkeypatch):
    out = tmp_path / "2027-01-05-0601"
    out.mkdir()
    lines = [*_project(2026, 1), *_payee("架空物産", "見本の仕事")]
    (out / "kg.nq").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    leaky = {**REPORT, "release": "見本太郎", "reference_violations": ["見本太郎"], "by_reason": {"見本太郎": 1}}
    (out / "pipeline-report.json").write_text(json.dumps(leaky), encoding="utf-8")
    published = tmp_path / "published.nq"
    published.write_text("\n".join(_project(2026, 1)) + "\n", encoding="utf-8", newline="\n")
    manifest = type("M", (), {"release": "2026-12-31-names-shown"})
    monkeypatch.setattr(refresh_checks, "fetch_published", lambda folder: (published, manifest))
    monkeypatch.setattr(refresh_checks, "serve_and_ask", lambda *args: 700)
    report, listed = refresh_checks.check(out, {"見本太郎"}, tmp_path, None, None)
    assert "見本太郎" not in json.dumps(report, ensure_ascii=False)
    assert report["pipeline"] == REPORT and report["fuseki_memory_mb"] == 700
    assert report["names"] == {
        "new_shown_name": 1, "new_shown_text": 1, "new_shown_project": 0, "withheld": 1,
        "was_shown_now_withheld": 0,
    }  # fmt: skip
    assert listed["withheld"] == ["見本太郎"]


def test_the_heap_is_the_one_used_in_production():
    assert refresh_checks.jvm_args().startswith("-Xmx")


def test_every_parallel_answer_must_be_200():
    paths = refresh_checks.paths_to_ask([f"budget/2026/{n}" for n in range(500)])
    assert len(paths) == 200 and len(set(paths)) > 100

    def client(answer) -> httpx.Client:
        return httpx.Client(base_url="http://example.test", transport=httpx.MockTransport(answer))

    refresh_checks.ask_in_parallel(client(lambda r: httpx.Response(200)), paths)
    bad = paths[0]
    with pytest.raises(refresh_checks.CheckFailed, match="件が200でない"):
        refresh_checks.ask_in_parallel(client(lambda r: httpx.Response(500 if r.url.path == bad else 200)), paths)


def test_a_server_that_dies_is_noticed(tmp_path, monkeypatch):
    def refused(*args, **kwargs):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(refresh_checks.httpx, "get", refused)
    cmd = [sys.executable, "-c", "pass"]
    with (
        (tmp_path / "log").open("wb") as log,
        pytest.raises(refresh_checks.CheckFailed, match="起動せず"),
        refresh_checks._server(cmd, "http://example.test/", log, cwd=tmp_path, env={}),
    ):
        pass


def test_a_server_is_stopped_after_the_checks(tmp_path, monkeypatch):
    """止め忘れると、時間切れまでコンテナが動き続ける。"""
    monkeypatch.setattr(refresh_checks.httpx, "get", lambda *args, **kwargs: httpx.Response(200))
    cmd = [sys.executable, "-c", "import time; time.sleep(60)"]
    started = time.monotonic()
    with (
        (tmp_path / "log").open("wb") as log,
        pytest.raises(RuntimeError),
        refresh_checks._server(cmd, "http://example.test/", log, cwd=tmp_path, env={}) as pid,
    ):
        raise RuntimeError
    assert time.monotonic() - started < 30
    if os.name != "nt":
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
