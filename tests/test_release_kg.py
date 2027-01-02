"""公開のワークフローの道具の検査。AzureにもGitHubにも出ない。"""
import hashlib
import importlib.util
import json
import types
import urllib.error
from pathlib import Path

import pytest
from fake_box import Box

from jgkg import refresh

SPEC = importlib.util.spec_from_file_location(
    "release_kg", Path(__file__).resolve().parents[1] / "scripts" / "release-kg.py"
)
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)

OLD, NEW = "2027-01-10-0600", "2027-02-10-0600"
COMMIT, LIVE = "a" * 40, "b" * 40
SECRET = "secret-account-name"


def _put_release(box: Box, release: str, changes: dict | None = None) -> None:
    manifest = {"release": release, "git_commit": COMMIT, "git_dirty": False} | (changes or {})
    files = {
        "kg.nq.gz": b"gz", "tdb2.tar.gz": b"tar", "RELEASE_NOTES.md": b"notes",
        "manifest.json": json.dumps(manifest).encode(),
    }
    assets = {n: {"sha256": hashlib.sha256(b).hexdigest(), "byte_size": len(b)} for n, b in files.items()}
    passed = {"release": release, "git_commit": COMMIT, "assets": assets}
    report = {"budget": {"2026": 7}, "架空の名前": 1, "names": {"new_shown": 3, "was_shown_now_withheld": 1}, "note": "架空の名前", "ok": True}
    files |= {"passed.json": json.dumps(passed).encode(), "report.json": json.dumps(report).encode()}
    box.data |= {f"{release}/{name}": body for name, body in files.items()}


class _Commands:
    """`az`・`gh`・`git` の代役。"""

    def __init__(self, box: Box):
        self.box = box
        self.calls: list[list[str]] = []
        self.issues: list[dict] = []
        self.tags: list[str] = []
        self.live = "2026-12-31-made-by-hand"
        self.environment = {
            "can_admins_bypass": False,
            "deployment_branch_policy": {"protected_branches": False, "custom_branch_policies": True},
            "protection_rules": [
                {"type": "branch_policy"}, {"type": "required_reviewers", "reviewers": [{"type": "User"}]},
            ],
        }
        self.live_is_ancestor = self.on_main = self.rules_unchanged = True
        self.broken = ""  # この語を含む命令が失敗する

    def __call__(self, args, **kwargs):
        args = [Path(args[0]).stem.lower(), *args[1:]]
        self.calls.append(args)
        code, out = (1, "") if self.broken and any(self.broken in a for a in args) else self.answer(args)
        out = out if isinstance(out, bytes) else out.encode()
        return types.SimpleNamespace(returncode=code, stdout=out, stderr=SECRET.encode())

    def answer(self, args):
        def value(flag):
            return args[args.index(flag) + 1]

        match args:
            case ["az", "storage", "blob", "list", *_]:
                return 0, json.dumps(list(self.box.data))
            case ["az", "storage", "blob", "download", *_]:
                Path(value("--file")).write_bytes(self.box.data[value("--name")])
                return 0, ""
            case ["gh", "api", "repos/owner/repo/environments/kg-release"]:
                return 0, json.dumps(self.environment)
            case ["gh", "api", *_]:
                return 0, "\n".join(f"refs/tags/{t}" for t in self.tags)
            case ["gh", "release", "download", *_]:
                return 0, json.dumps({"release": self.live, "git_commit": LIVE})
            case ["gh", "issue", "list", *_]:
                return 0, json.dumps(self.issues)
            case ["git", "merge-base", "--is-ancestor", old, new]:
                good = self.live_is_ancestor if (old, new) == (LIVE, COMMIT) else self.on_main
                return (0 if good else 1), ""
            case ["git", "diff", *_]:
                return (0 if self.rules_unchanged else 1), ""
        return 0, ""

    def made(self, *what: str) -> list[list[str]]:
        return [c for c in self.calls if tuple(c[: len(what)]) == what]


@pytest.fixture
def cmd(monkeypatch, tmp_path):
    box = Box()
    _put_release(box, OLD)
    _put_release(box, NEW)
    commands = _Commands(box)
    monkeypatch.setattr(mod.subprocess, "run", commands)
    passed = hashlib.sha256(box.data[f"{NEW}/passed.json"]).hexdigest()
    for key, value in {
        "BUILDS_ACCOUNT": SECRET, "GITHUB_REPOSITORY": "owner/repo", "GITHUB_REPOSITORY_OWNER": "owner",
        "GITHUB_SERVER_URL": "https://example.test", "GITHUB_RUN_ID": "1", "GITHUB_EVENT_NAME": "schedule",
        "GITHUB_OUTPUT": str(tmp_path / "output"), "REQUESTED": "", "RELEASE": NEW,
        "PASSED_SHA256": passed, "GIT_COMMIT": COMMIT,
    }.items():
        monkeypatch.setenv(key, value)
    (tmp_path / "output").write_text("", encoding="utf-8")
    commands.output = lambda: (tmp_path / "output").read_text(encoding="utf-8")
    return commands


def test_the_newest_release_that_passed_is_announced_once(cmd):
    assert mod.main(["look"]) == 0
    [made] = cmd.made("gh", "issue", "create")
    assert made[made.index("--title") + 1] == f"KGの新しい版 {NEW} の確認"
    assert made[made.index("--assignee") + 1] == "owner"
    assert f"`uv run --group collector python scripts/review-kg.py {NEW}`" in made[made.index("--body") + 1]
    digest = hashlib.sha256(cmd.box.data[f"{NEW}/passed.json"]).hexdigest()
    assert cmd.output() == f"release={NEW}\npassed_sha256={digest}\n"


def test_the_issue_shows_only_numbers(cmd):
    """report.json に文字列や名前の付いた欄が混ざっても、公開のIssueに出さない。"""
    mod.main(["look"])
    [made] = cmd.made("gh", "issue", "create")
    body = made[made.index("--body") + 1]
    assert "| budget.2026 | 7 |" in body
    assert "| names.new_shown | 3 |" in body
    assert "架空の名前" not in body
    assert "True" not in body
    # 古い版を下書きに戻す前に、伏せた名前を探す手がかりになる
    assert "was_shown_now_withheld" not in body


@pytest.mark.parametrize("state", ["OPEN", "CLOSED"])
def test_a_release_already_announced_is_left_alone_until_started_by_hand(cmd, monkeypatch, state):
    """承認しなかった版の承認を、毎日求めない。"""
    cmd.issues = [{"number": 7, "title": mod.title(NEW), "state": state}]
    assert mod.main(["look"]) == 0
    assert cmd.output() == ""
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    assert mod.main(["look"]) == 0
    assert f"release={NEW}\n" in cmd.output()
    assert not cmd.made("gh", "issue", "create")
    assert len(cmd.made("gh", "issue", "comment", "7")) == 1
    assert len(cmd.made("gh", "issue", "reopen", "7")) == (state == "CLOSED")


def test_only_issues_opened_by_this_workflow_are_looked_at(cmd):
    """公開リポジトリでは誰でもIssueを立てられる。先に同じ題で立てて、知らせを止められない。"""
    mod.main(["look"])
    [asked] = cmd.made("gh", "issue", "list")
    assert asked[asked.index("--author") + 1] == "github-actions[bot]"


@pytest.mark.parametrize("why", ["もう公開した", "公開中より古い", "合格した版が無い"])
def test_nothing_happens_when_there_is_nothing_new(cmd, why):
    if why == "もう公開した":
        cmd.tags = [NEW]
    elif why == "公開中より古い":
        cmd.live_is_ancestor = False
    else:
        cmd.box.data = {f"{NEW}/started.json": b"{}"}
    assert mod.main(["look"]) == 0
    assert cmd.output() == ""
    assert not cmd.made("gh", "issue", "create")


@pytest.mark.parametrize("live", [NEW, "2027-02-01-0600"])
def test_an_older_release_asked_for_by_name_is_not_offered(cmd, monkeypatch, live):
    """月1回の版は、前の版と同じコミットで作られることがある。コミットだけでは古いと分からない。"""
    cmd.live = live
    monkeypatch.setenv("REQUESTED", OLD)
    assert mod.main(["look"]) == 0
    assert cmd.output() == ""
    assert not cmd.made("gh", "issue", "create")


@pytest.mark.parametrize("command", ["look", "check"])
@pytest.mark.parametrize(
    "change",
    [
        {"protection_rules": [{"type": "branch_policy"}]},
        {"protection_rules": [{"type": "required_reviewers", "reviewers": []}]},
        {"deployment_branch_policy": None},
        {"can_admins_bypass": True},
        {"can_admins_bypass": None},
    ],
)
def test_nothing_is_offered_or_deployed_when_no_one_has_to_approve(cmd, command, change):
    cmd.environment |= change
    assert mod.main([command]) == 1
    assert cmd.output() == ""
    assert not cmd.made("gh", "issue")


def test_a_tag_with_a_longer_name_is_not_this_release(cmd):
    cmd.tags = [f"{NEW}-2"]
    mod.main(["look"])
    assert f"release={NEW}\n" in cmd.output()


def test_a_release_made_under_old_rules_is_reported_but_never_offered(cmd):
    cmd.rules_unchanged = False
    assert mod.main(["look"]) == 1
    [made] = cmd.made("gh", "issue", "create")
    assert "作り直す" in made[made.index("--body") + 1]
    assert cmd.output() == ""


def test_the_same_releases_count_as_passed_here_and_in_the_collector(cmd):
    """標準ライブラリだけで動かすために、合格の決まりを2か所に書いている。食い違わせない。"""
    cmd.box.data |= {f"{NEW}/failed.json": b"{}", "2027-03-10-0600/started.json": b"{}"}
    there = [r["release"] for r in refresh.read_results(cmd.box) if r["state"] == "passed"]
    assert mod.passed_releases(cmd.box.data) == there == [OLD]


def test_names_that_are_not_a_release_are_ignored():
    assert mod.passed_releases([f"{NEW};x/passed.json", f"x/{NEW}/passed.json", f"{NEW}/passed.json"]) == [NEW]


def test_a_requested_release_must_have_passed(cmd, monkeypatch, capsys):
    monkeypatch.setenv("REQUESTED", "$(x)")
    assert mod.main(["look"]) == 1
    assert not cmd.made("az", "storage", "blob", "download")


def test_check_accepts_the_approved_release(cmd):
    assert mod.main(["check"]) == 0


@pytest.mark.parametrize("why", ["新しい版ができた", "印が変わった", "規則が変わった", "mainに無い", "公開した"])
def test_check_stops_when_something_changed_while_waiting(cmd, monkeypatch, why):
    if why == "新しい版ができた":
        _put_release(cmd.box, "2027-03-10-0600")
    elif why == "印が変わった":
        monkeypatch.setenv("PASSED_SHA256", "0" * 64)
    elif why == "規則が変わった":
        cmd.rules_unchanged = False
    elif why == "mainに無い":
        cmd.on_main = False
    else:
        cmd.tags = [NEW]
    assert mod.main(["check"]) == 1


def test_fetch_brings_the_assets_that_passed(cmd, tmp_path):
    assert mod.main(["fetch", str(tmp_path / "assets")]) == 0
    assert (tmp_path / "assets" / "tdb2.tar.gz").read_bytes() == b"tar"
    assert cmd.output() == f"git_commit={COMMIT}\n"


@pytest.mark.parametrize("name", ["passed.json", "kg.nq.gz", "tdb2.tar.gz", "manifest.json", "RELEASE_NOTES.md"])
def test_fetch_refuses_an_asset_that_changed(cmd, tmp_path, name):
    cmd.box.data[f"{NEW}/{name}"] += b" "
    assert mod.main(["fetch", str(tmp_path / "assets")]) == 1
    assert cmd.output() == ""


@pytest.mark.parametrize("change", [{"release": OLD}, {"git_commit": LIVE}, {"git_dirty": True}])
def test_fetch_refuses_a_manifest_that_disagrees(cmd, tmp_path, monkeypatch, change):
    _put_release(cmd.box, NEW, change)
    passed = hashlib.sha256(cmd.box.data[f"{NEW}/passed.json"]).hexdigest()
    monkeypatch.setenv("PASSED_SHA256", passed)
    assert mod.main(["fetch", str(tmp_path / "assets")]) == 1


def test_publish_makes_the_release_and_closes_the_issue(cmd, tmp_path):
    cmd.issues = [{"number": 7, "title": mod.title(NEW), "state": "OPEN"}]
    assert mod.main(["publish", str(tmp_path)]) == 0
    [made] = cmd.made("gh", "release", "create")
    assert made[3] == NEW
    assert made[made.index("--target") + 1] == COMMIT
    assert [Path(a).name for a in made[4:7]] == list(mod.PUBLISHED)
    assert len(cmd.made("gh", "issue", "close", "7")) == 1


def test_publish_again_only_closes_the_issue(cmd, tmp_path):
    cmd.tags = [NEW]
    cmd.issues = [{"number": 7, "title": mod.title(NEW), "state": "OPEN"}]
    assert mod.main(["publish", str(tmp_path)]) == 0
    assert not cmd.made("gh", "release", "create")
    assert len(cmd.made("gh", "issue", "close", "7")) == 1


@pytest.mark.parametrize("broken", ["list", "download", "merge-base", "diff", "environments", "matching-refs", "create"])
def test_a_failed_command_stops_without_leaking_its_words(cmd, capsys, broken):
    """読めなかったことを「無い」と取り違えない。エラー文に入る置き場の名前も出さない。"""
    if broken in ("merge-base", "diff"):
        cmd.answer = lambda args, real=cmd.answer: (128, "") if broken in args else real(args)
    else:
        cmd.broken = broken
    assert mod.main(["look"]) == 1
    assert cmd.output() == ""
    assert SECRET not in str(capsys.readouterr())


def test_load_wants_every_answer_to_be_200(monkeypatch):
    seen = []
    monkeypatch.setattr(mod, "_status", lambda url: seen.append(url) or 200)
    assert mod.main(["load", "https://example.test/"]) == 0
    assert len(seen) == 200
    assert "https://example.test/overview" in seen
    monkeypatch.setattr(mod, "_status", lambda url: 503 if "search" in url else 200)
    assert mod.main(["load", "https://example.test"]) == 1


@pytest.mark.parametrize(
    ("exc", "status"),
    [(urllib.error.HTTPError("https://example.test", 503, "", None, None), 503), (TimeoutError(), 0)],
)
def test_an_error_is_counted_and_does_not_stop_the_rest(monkeypatch, exc, status):
    def fail(*args, **kwargs):
        raise exc

    monkeypatch.setattr(mod.urllib.request, "urlopen", fail)
    assert mod._status("https://example.test") == status
