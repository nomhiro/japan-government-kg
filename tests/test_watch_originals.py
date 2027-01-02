"""定期取得の見張りの検査。AzureにもGitHubにも出ない。"""
import datetime
import importlib.util
import json
import types
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "watch_originals", Path(__file__).resolve().parents[1] / "scripts" / "watch-originals.py"
)
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)

NOW = datetime.datetime(2027, 1, 10, 22, 0, tzinfo=datetime.UTC)
GOOD = ["Succeeded", "2027-01-08T21:00:05+00:00"]
BAD = ["Failed", "2027-01-08T21:00:05+00:00"]


@pytest.mark.parametrize(
    ("runs", "found"),
    [
        ([GOOD], []),
        ([["Failed", "2027-01-01T21:00:00Z"], GOOD], []),
        ([GOOD, ["Running", "2027-01-10T21:00:00+00:00"]], []),
        ([BAD], [mod.FAILING]),
        ([["Succeeded", "2027-01-01T21:00:00Z"], BAD], [mod.FAILING]),
        # 失敗の後に始まった実行が終わっていない間も、失敗のままである
        ([BAD, ["Running", "2027-01-10T21:00:00+00:00"]], [mod.FAILING]),
        ([["Stopped", "2027-01-08T21:00:00Z"]], [mod.FAILING]),
        ([["Succeeded", "2027-01-01T21:00:00Z"]], [mod.SILENT]),
        ([["Failed", "2027-01-01T21:00:00Z"]], [mod.SILENT, mod.FAILING]),
        ([], [mod.SILENT]),
        (None, [mod.UNREADABLE]),
    ],
)
def test_what_is_reported(runs, found):
    assert [title for title, _ in mod.findings(runs, NOW, days=8)] == found


class _Commands:
    """`az` と `gh` の代役。"""

    def __init__(self, runs, issues=(), public=None):
        self.runs, self.public, self.issues, self.calls = runs, public, list(issues), []

    def __call__(self, args, **kwargs):
        self.calls.append(args)
        if args[0] == "az":
            runs = self.public if "/public/" in args[args.index("--url") + 1] else self.runs
            if runs is None:
                return types.SimpleNamespace(returncode=1, stdout='{"value": []}', stderr="secret-account-name")
            body = {"value": [{"properties": {"status": s, "startTime": t, "template": "secret-account-name"}} for s, t in runs]}
            return types.SimpleNamespace(returncode=0, stdout=json.dumps(body), stderr="")
        out = json.dumps(self.issues) if args[:3] == ["gh", "issue", "list"] else ""
        return types.SimpleNamespace(returncode=0, stdout=out, stderr="")

    def made(self, what: str) -> list[list[str]]:
        return [c for c in self.calls if c[:3] == ["gh", "issue", what]]


@pytest.fixture
def go(monkeypatch):
    monkeypatch.setenv("JOB_ID", "/subscriptions/x/jobs/y")
    monkeypatch.setenv("JOB_ID_PUBLIC", "")  # secretが無いとき、GitHubは空を渡す
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setenv("GITHUB_REPOSITORY_OWNER", "owner")
    monkeypatch.setenv("GITHUB_SERVER_URL", "https://example.test")
    monkeypatch.setenv("GITHUB_RUN_ID", "1")

    def run(runs, issues=()):
        commands = _Commands(runs, issues)
        monkeypatch.setattr(mod.subprocess, "run", commands)
        return mod.main(["--days", "8"], now=NOW), commands

    return run


@pytest.fixture
def go_both(go, monkeypatch):
    """公開の原本のジョブも見る。"""
    monkeypatch.setenv("JOB_ID_PUBLIC", "/subscriptions/x/public/z")

    def run(runs, public, issues=()):
        commands = _Commands(runs, issues, public)
        monkeypatch.setattr(mod.subprocess, "run", commands)
        return mod.main(["--days", "8"], now=NOW), commands

    return run


def _titles(commands) -> list[str]:
    return [c[c.index("--title") + 1] for c in commands.made("create")]


def test_only_one_job_is_looked_at_without_the_second_id(go):
    _, commands = go([GOOD])
    assert len([c for c in commands.calls if c[0] == "az"]) == 1


def test_both_jobs_are_looked_at_and_told_apart(go_both):
    assert go_both([GOOD], [GOOD])[0] == 0
    code, commands = go_both([BAD], [BAD])
    assert (code, _titles(commands)) == (1, [mod.FAILING, f"{mod.FAILING}(法人番号と法令)"])
    political, public = (c[c.index("--body") + 1] for c in commands.made("create"))
    assert "`kind: run`" in political
    assert "`kind: refresh-run`" in public
    assert _titles(go_both(None, [BAD])[1]) == [mod.UNREADABLE, f"{mod.FAILING}(法人番号と法令)"]


def test_an_issue_of_one_job_does_not_silence_the_other(go_both):
    issue = {"number": 7, "title": mod.FAILING, "body": f"x {BAD[1]}", "comments": []}
    _, commands = go_both([BAD], [BAD], [issue])
    assert _titles(commands) == [f"{mod.FAILING}(法人番号と法令)"]
    # 読めないことは、開いているIssueがある間は1回だけ言う
    issue["title"] = f"{mod.UNREADABLE}(法人番号と法令)"
    _, commands = go_both([GOOD], None, [issue])
    assert not commands.made("create") + commands.made("comment")


def test_nothing_is_said_when_all_is_well(go):
    code, commands = go([GOOD])
    assert code == 0
    assert not [c for c in commands.calls if c[0] == "gh"]


def test_an_issue_is_opened_for_the_owner(go, capsys):
    code, commands = go([BAD])
    [made] = commands.made("create")
    assert code == 1
    assert made[made.index("--title") + 1] == mod.FAILING
    assert made[made.index("--assignee") + 1] == "owner"
    assert "secret-account-name" not in str(commands.made("create")) + str(capsys.readouterr())


def test_unreadable_history_is_reported_without_the_reason(go, capsys):
    code, commands = go(None)
    [made] = commands.made("create")
    assert (code, made[made.index("--title") + 1]) == (1, mod.UNREADABLE)
    assert "secret-account-name" not in str(commands.made("create")) + str(capsys.readouterr())


def test_only_issues_opened_by_this_workflow_are_looked_at(go):
    """公開リポジトリでは誰でもIssueを立てられる。他人の同じ題で、知らせを止められない。"""
    _, commands = go([BAD])
    [asked] = commands.made("list")
    assert asked[asked.index("--author") + 1] == "github-actions[bot]"


def test_the_same_failure_is_said_once_and_a_new_one_is_added(go):
    issue = {"number": 7, "title": mod.FAILING, "body": f"x {BAD[1]}", "comments": []}
    _, commands = go([BAD], [issue])
    assert not commands.made("create") + commands.made("comment")
    _, commands = go([BAD, ["Failed", "2027-01-09T21:00:00+00:00"]], [issue])
    [said] = commands.made("comment")
    assert said[3] == "7"
    assert not commands.made("create")
    issue["comments"] = [{"author": {"login": "someone"}, "body": "2027-01-09T21:00:00+00:00"}]
    _, commands = go([BAD, ["Failed", "2027-01-09T21:00:00+00:00"]], [issue])
    assert commands.made("comment")  # 他人が先に書いても、知らせは止まらない
    issue["comments"][0]["author"]["login"] = "github-actions"
    _, commands = go([BAD, ["Failed", "2027-01-09T21:00:00+00:00"]], [issue])
    assert not commands.made("create") + commands.made("comment")


def test_another_problem_opens_another_issue(go):
    issue = {"number": 7, "title": mod.FAILING, "body": "x", "comments": []}
    _, commands = go([["Succeeded", "2027-01-01T21:00:00Z"]], [issue])
    [made] = commands.made("create")
    assert made[made.index("--title") + 1] == mod.SILENT
