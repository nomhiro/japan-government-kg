"""scripts/check-rs-updates.py の検査。ネットワークとghは使わない。"""

import importlib.util
import json
from pathlib import Path

import httpx
import pytest

from jgkg.connectors.rs_system import RS_GROUP_FILENAMES

_SPEC = importlib.util.spec_from_file_location(
    "check_rs_updates", Path(__file__).resolve().parents[1] / "scripts" / "check-rs-updates.py"
)
mod = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(mod)


def _client(content_type="application/zip", etag='"a"', seen=None):
    def handle(req: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(req.method)
        return httpx.Response(200, headers={"content-type": content_type, "etag": etag})

    return httpx.Client(transport=httpx.MockTransport(handle))


def test_only_head_requests_are_sent():
    seen: list[str] = []
    etags = mod.fetch_etags(_client(seen=seen), 2026, interval=0)
    assert set(etags) == set(RS_GROUP_FILENAMES)
    assert seen == ["HEAD"] * len(RS_GROUP_FILENAMES)


def test_html_fallback_is_not_reported_as_unchanged():
    """無いファイルにもHTTP 200のHTMLが返る。それを正常なETagとして扱わない。"""
    with pytest.raises(mod.CannotCheck):
        mod.fetch_etags(_client(content_type="text/html"), 2026, interval=0)


def test_changed_and_newly_listed_groups_are_found():
    before = dict.fromkeys(RS_GROUP_FILENAMES, '"a"')
    after = before | {"remark": '"b"'}
    assert mod.changed_groups(before, before) == []
    assert mod.changed_groups(before, after) == ["remark"]
    del before["subsidy_rate"]
    assert mod.changed_groups(before, after) == ["subsidy_rate", "remark"]


def test_same_change_does_not_open_a_second_issue(monkeypatch):
    calls: list[tuple[str, ...]] = []
    titles: list[str] = []

    def fake_gh(*args: str) -> str:
        calls.append(args)
        if args[1] == "create":
            titles.append(args[args.index("--title") + 1])
        return json.dumps([{"title": t} for t in titles])

    monkeypatch.setattr(mod, "_gh", fake_gh)
    title = mod.issue_title(2026, {"remark": '"b"'})
    assert mod.open_issue_once(title, "x") is True
    assert mod.open_issue_once(title, "x") is False
    assert mod.open_issue_once(mod.issue_title(2026, {"remark": '"c"'}), "x") is True
    assert sum(c[1] == "create" for c in calls) == 2


def test_recorded_etags_cover_every_group():
    recorded = json.loads(mod.BASELINE.read_text(encoding="utf-8"))
    assert set(recorded["2026"]) == set(RS_GROUP_FILENAMES)
