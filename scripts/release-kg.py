"""検査に合格した版を選び、確かめ、公開する。.github/workflows/release-kg.yml が流す。

公開の権限を持つジョブで動くので、標準ライブラリと、ランナーにある az・gh・git だけを使う。
ログもIssueも公開される。置き場の名前・応答・エラー文は出さず、何ができなかったかだけを出す。

    look     一番新しい合格した版があれば、Issueを立て、版の名前を次のジョブへ渡す
    check    承認の後に選び直し、同じ版で、規則も変わっていないことを確かめる
    fetch    資産を下ろし、passed.json の sha256 と比べる
    load     8並列で問い合わせ、全部が200であることを確かめる
    publish  GitHub Release を作り、Issueを閉じる

終了コード: 0 = 済んだ(公開する版が無いときも0)、1 = 止めた。
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterable, Iterator
from pathlib import Path

RELEASE = re.compile(r"\d{4}-\d{2}-\d{2}-\d{4}")
COMMIT = re.compile(r"[0-9a-f]{40}")
PUBLISHED = ("kg.nq.gz", "tdb2.tar.gz", "manifest.json")
NOTES = "RELEASE_NOTES.md"
# 版を作った後にここが変わったら、公開しない。名前を伏せる規則が古いままになる。
# ワークフローが違うと、GITHUB_TOKEN では Release を作れない。
RULES = (".github/workflows", "src/jgkg/payee_names.py", "src/jgkg/reviewed_names.txt")
BOT = "github-actions[bot]"
APPROVED = "kg-release"  # 承認を待つ environment
# 古い版を下書きに戻す前に、伏せた名前を探す手がかりになる。所有者は review-kg.py で見る
NOT_IN_ISSUE = "names.was_shown_now_withheld"
PATHS = (
    "/overview",
    "/search?q=" + urllib.parse.quote("省"),
    "/entity/org/4000012090001",
    "/neighborhood/org/4000012090001?depth=1",
)


class Stop(Exception):
    """公開しないで終わる理由。文に、置き場の名前や応答を入れない。"""


def _run(*args: str, ok: tuple[int, ...] = (0,), doing: str) -> subprocess.CompletedProcess:
    r = subprocess.run([shutil.which(args[0]) or args[0], *args[1:]], capture_output=True, check=False)
    if r.returncode not in ok:
        raise Stop(f"{doing}ができない")
    return r


def _repo() -> str:
    return os.environ["GITHUB_REPOSITORY"]


# --- 置き場 `builds` ---


def _blob(command: str, *args: str) -> bytes:
    return _run(
        "az", "storage", "blob", command, "--auth-mode", "login", "--only-show-errors",
        "--account-name", os.environ["BUILDS_ACCOUNT"], "--container-name", "builds", *args,
        doing="置き場の読み取り",
    ).stdout  # fmt: skip


def names() -> list[str]:
    return json.loads(_blob("list", "--num-results", "*", "--query", "[].name", "-o", "json"))


def download(name: str, to: Path) -> None:
    _blob("download", "--name", name, "--file", str(to), "--no-progress", "-o", "none")


def read(name: str) -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "blob"
        download(name, path)
        return path.read_bytes()


def passed_releases(blobs: Iterable[str]) -> list[str]:
    """合格した版を古い順に。failed.json もある版は合格ではない(jgkg.refresh.read_results と同じ)。

    名前は作り始めた時刻なので、名前の順が新しさの順になる。
    """
    held = set(blobs)
    releases = sorted(b.removesuffix("/passed.json") for b in held if b.endswith("/passed.json"))
    return [r for r in releases if RELEASE.fullmatch(r) and f"{r}/failed.json" not in held]


# --- GitHub と git ---


def tag_exists(release: str) -> bool:
    """Releaseを下書きに戻してもタグは残るので、一度公開した版はここで分かる。"""
    refs = _run(
        "gh", "api", f"repos/{_repo()}/git/matching-refs/tags/{release}", "--jq", ".[].ref",
        doing="タグの読み取り",
    ).stdout.decode()  # fmt: skip
    return f"refs/tags/{release}" in refs.split()


def published() -> tuple[str, str]:
    """公開中の版の、名前とコミット。"""
    manifest = json.loads(_run(
        "gh", "release", "download", "--repo", _repo(), "--pattern", "manifest.json", "--output", "-",
        doing="公開中の版の読み取り",
    ).stdout)  # fmt: skip
    commit = manifest["git_commit"]
    if not COMMIT.fullmatch(commit):
        raise Stop("公開中の版のコミットが読めない")
    return manifest["release"], commit


def require_approval() -> None:
    """承認者がいて、使える枝が限られ、管理者も素通りできないこと。欠けると、承認を待たずに進む。"""
    found = json.loads(_run(
        "gh", "api", f"repos/{_repo()}/environments/{APPROVED}", doing="承認の設定の読み取り",
    ).stdout)  # fmt: skip
    approvers = any(
        rule["type"] == "required_reviewers" and rule.get("reviewers")
        for rule in found.get("protection_rules", ())
    )
    if not (approvers and found.get("deployment_branch_policy") and found.get("can_admins_bypass") is False):
        raise Stop(f"environment {APPROVED} に、承認者・枝の制限・管理者の素通りの禁止がそろっていない")


def is_ancestor(old: str, new: str) -> bool:
    r = _run("git", "merge-base", "--is-ancestor", old, new, ok=(0, 1), doing="コミットの比較")
    return r.returncode == 0


def rules_unchanged(commit: str) -> bool:
    r = _run("git", "diff", "--quiet", commit, "origin/main", "--", *RULES, ok=(0, 1), doing="規則の比較")
    return r.returncode == 0


def title(release: str) -> str:
    return f"KGの新しい版 {release} の確認"


def find_issue(release: str) -> dict | None:
    """このワークフローが立てたIssue。閉じた物も見る。他人が同じ題で立てた物は見ない。"""
    listed = _run(
        "gh", "issue", "list", "--repo", _repo(), "--state", "all", "--author", BOT,
        "--limit", "1000", "--json", "number,title,state",
        doing="Issueの一覧の読み取り",
    )  # fmt: skip
    return next((i for i in json.loads(listed.stdout) if i["title"] == title(release)), None)


def _issue(*args: str) -> None:
    _run("gh", "issue", *args, "--repo", _repo(), doing="Issueの書き込み")


# --- 選ぶ・確かめる ---


def pick(wanted: str) -> dict | None:
    """公開する版。`wanted` が空なら一番新しい合格した版。公開する物が無ければ None。"""
    releases = passed_releases(names())
    if wanted and wanted not in releases:
        raise Stop("その名前の合格した版が無い")
    if not releases:
        print("合格した版が無い")
        return None
    release = wanted or releases[-1]
    raw = read(f"{release}/passed.json")
    body = json.loads(raw)
    commit = body["git_commit"]
    if body["release"] != release or not COMMIT.fullmatch(commit):
        raise Stop("合格の印の中身がおかしい")
    if tag_exists(release):
        print(f"{release} はもう公開した")
        return None
    if not is_ancestor(commit, "origin/main"):
        raise Stop("版を作ったコミットが main に無い")
    live, live_commit = published()
    # 同じコミットで作った版どうしは、名前で比べる。手元で作った版は、名前の形が違うので比べない
    if (RELEASE.fullmatch(live) and release < live) or not is_ancestor(live_commit, commit):
        print(f"{release} は公開中の版より古い")
        return None
    return {"release": release, "passed_sha256": hashlib.sha256(raw).hexdigest(), "git_commit": commit}


def counts(report: dict, prefix: str = "") -> Iterator[tuple[str, int | float]]:
    """Issueに出す件数の欄だけ。英数字でない鍵は、名前が混じりうるので出さない。

    `_mb` で終わる欄はメモリの大きさで、件数ではないので出さない(置き場の report.json には残る)。
    """
    for key, value in report.items():
        name = f"{prefix}{key}"
        if name == NOT_IN_ISSUE or name.endswith("_mb"):
            continue
        if isinstance(value, dict):
            yield from counts(value, f"{name}.")
        elif type(value) in (int, float) and re.fullmatch(r"[A-Za-z0-9_.-]+", name):
            yield name, value


def _outputs(**values: str) -> None:
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8", newline="\n") as f:
        f.writelines(f"{key}={value}\n" for key, value in values.items())


def look() -> int:
    require_approval()
    found = pick(os.environ["REQUESTED"])
    if found is None:
        return 0
    release, commit = found["release"], found["git_commit"]
    issue = find_issue(release)
    if issue and os.environ["GITHUB_EVENT_NAME"] == "schedule":
        print(f"{release} はもう知らせた。やり直すときは、手で起動する")
        return 0

    usable = rules_unchanged(commit)
    run = f"{os.environ['GITHUB_SERVER_URL']}/{_repo()}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
    if usable:
        report = json.loads(read(f"{release}/report.json"))
        text = "\n".join([
            f"新しい版 `{release}` が検査に合格した。", "",
            "1. 手元で名前を読む: `uv run --group collector python scripts/review-kg.py " + release + "`",
            f"2. よければ、ブラウザで承認する: {run}", "",
            "承認すると、配備と確認の後に公開する。承認しなければ、何も変わらない。", "",
            f"作ったコミット: {commit}", f"passed.json の sha256: `{found['passed_sha256']}`", "",
            "| 項目 | 数 |", "|---|---:|", *(f"| {k} | {v:,} |" for k, v in counts(report)),
        ])  # fmt: skip
    else:
        text = (
            f"版 `{release}` は公開できない。版を作った後に、名前を伏せる規則かワークフローが変わった。"
            f"作り直す。\n\n実行: {run}"
        )
    if issue is None:
        _issue(
            "create", "--title", title(release), "--body", text,
            "--assignee", os.environ["GITHUB_REPOSITORY_OWNER"],
        )  # fmt: skip
    else:
        if issue["state"] == "CLOSED":
            _issue("reopen", str(issue["number"]))
        _issue("comment", str(issue["number"]), "--body", text)
    if not usable:
        raise Stop("版を作った後に、規則かワークフローが変わった")
    _outputs(release=release, passed_sha256=found["passed_sha256"])
    print(f"{release} を知らせた")
    return 0


def check() -> int:
    require_approval()
    found = pick(os.environ["REQUESTED"])
    if found is None or found["release"] != os.environ["RELEASE"]:
        raise Stop("承認した版は、もう公開する版ではない")
    if found["passed_sha256"] != os.environ["PASSED_SHA256"]:
        raise Stop("承認した後に、合格の印が変わった")
    if not rules_unchanged(found["git_commit"]):
        raise Stop("版を作った後に、規則かワークフローが変わった")
    print("承認した版は、今も公開する版である")
    return 0


def fetch(to: Path) -> int:
    release = os.environ["RELEASE"]
    raw = read(f"{release}/passed.json")
    if hashlib.sha256(raw).hexdigest() != os.environ["PASSED_SHA256"]:
        raise Stop("合格の印が、承認した物と違う")
    body = json.loads(raw)
    to.mkdir(parents=True)
    for name in (*PUBLISHED, NOTES):
        download(f"{release}/{name}", to / name)
        with open(to / name, "rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        expected = body["assets"][name]
        if (digest, (to / name).stat().st_size) != (expected["sha256"], expected["byte_size"]):
            raise Stop(f"{name} の中身が、合格したときと違う")
    manifest = json.loads((to / "manifest.json").read_bytes())
    if (manifest["release"], manifest["git_commit"], manifest["git_dirty"]) != (
        release, body["git_commit"], False,
    ):  # fmt: skip
        raise Stop("manifest.json が、合格の印と食い違う")
    _outputs(git_commit=body["git_commit"])
    print(f"資産{len(PUBLISHED) + 1}個が、合格したときと同じである")
    return 0


def _status(url: str) -> int:
    try:
        with urllib.request.urlopen(url, timeout=60) as r:
            r.read()
            return r.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except OSError:
        return 0


def load(base_url: str, total: int = 200) -> int:
    urls = [base_url.rstrip("/") + PATHS[i % len(PATHS)] for i in range(total)]
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        bad = [s for s in pool.map(_status, urls) if s != 200]
    if bad:
        raise Stop(f"8並列の問い合わせ{total}件のうち、{len(bad)}件が200でない")
    print(f"8並列の問い合わせ{total}件が、全部200だった")
    return 0


def publish(assets: Path) -> int:
    release, commit = os.environ["RELEASE"], os.environ["GIT_COMMIT"]
    # タグは、資産を全部載せ終えて公開したときにできる。やり直した回は、Issueを閉じるだけでよい。
    if not tag_exists(release):
        _run(
            "gh", "release", "create", release, *(str(assets / name) for name in PUBLISHED),
            "--repo", _repo(), "--title", f"JGKG {release}", "--target", commit,
            "--notes-file", str(assets / NOTES), "--latest",
            doing="Releaseの作成",
        )  # fmt: skip
    issue = find_issue(release)
    if issue and issue["state"] == "OPEN":
        _issue("close", str(issue["number"]), "--comment", f"`{release}` を配備し、公開した。")
    print(f"{release} を公開した")
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("look")
    sub.add_parser("check")
    sub.add_parser("fetch").add_argument("to", type=Path)
    sub.add_parser("load").add_argument("base_url")
    sub.add_parser("publish").add_argument("assets", type=Path)
    args = vars(ap.parse_args(argv))
    command = {"look": look, "check": check, "fetch": fetch, "load": load, "publish": publish}[args.pop("command")]
    try:
        return command(**args)
    except Stop as exc:
        print(f"止めた: {exc}", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001 例外の文には、置き場の応答が入りうる
        print(f"止めた: {type(exc).__name__}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
