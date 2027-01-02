"""原本の定期取得(Azureのジョブ)が動いているかを見て、おかしければIssueを立てる(裁定B135)。

GitHub Actionsが1日1回流す(.github/workflows/originals-watch.yml)。標準ライブラリだけで動く。

見るジョブは2つ(`JOBS`)。2つ目のIDが空なら、1つ目だけを見る。

読むのは、ジョブの実行の状態と始まった時刻だけである。Issueもログも公開されるので、
Azureの応答とエラー文は出さない(環境変数に置き場の名前が入っている)。失敗の理由は、
置き場の台帳(`ledger/`)の一番新しい、`JOBS` に書いた `kind` の行にある。

終了コード: 0 = 問題なし、1 = 知らせることがある(調べられなかったときも1)。
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import subprocess
import sys

SILENT = "原本の定期取得が動いていない"
FAILING = "原本の定期取得が失敗している"
UNREADABLE = "原本の定期取得を確かめられない"
# ジョブのIDが入る環境変数、Issueの題に足す呼び名、台帳の `kind`
JOBS = (("JOB_ID", "", "run"), ("JOB_ID_PUBLIC", "(法人番号と法令)", "refresh-run"))
API = "2025-01-01"
BOT = "github-actions[bot]"


def _run(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", check=False)


def executions(job_id: str) -> list[list[str]] | None:
    """実行の [状態, 始まった時刻]。読めなければNone。"""
    url, runs = f"https://management.azure.com{job_id}/executions?api-version={API}", []
    while url:
        r = _run(["az", "rest", "--method", "get", "--url", url])
        try:
            page = json.loads(r.stdout) if r.returncode == 0 else {}
            runs += [[e["properties"]["status"], e["properties"]["startTime"]] for e in page["value"]]
        except (ValueError, KeyError):
            return None
        url = page.get("nextLink")
    return runs


def findings(runs: list[list[str]] | None, now: datetime.datetime, days: int) -> list[tuple[str, str]]:
    """知らせることの (題, 見分ける印)。"""
    if runs is None:
        return [(UNREADABLE, now.date().isoformat())]
    ordered = sorted(runs, key=lambda r: datetime.datetime.fromisoformat(r[1]))
    found = []
    since = now - datetime.timedelta(days=days)
    if not ordered or datetime.datetime.fromisoformat(ordered[-1][1]) < since:
        found.append((SILENT, ordered[-1][1] if ordered else "実行が1つも無い"))
    finished = [r for r in ordered if r[0] not in ("Running", "Processing", "Unknown")]
    if finished and finished[-1][0] != "Succeeded":
        found.append((FAILING, finished[-1][1]))
    return found


def _own_comments(issue: dict) -> str:
    """見張りが書いたコメントだけをつなぐ。他人が時刻を先に書いても、知らせを止められない。"""
    return "".join(c["body"] for c in issue["comments"] if c["author"]["login"] == BOT.removesuffix("[bot]"))


def tell(found: list[tuple[str, str, str]]) -> None:
    """`found` は (題, 見分ける印, 台帳の `kind`)。"""
    repo = os.environ["GITHUB_REPOSITORY"]
    link = f"{os.environ['GITHUB_SERVER_URL']}/{repo}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
    # 誰でもIssueを立てられるので、このワークフローが立てた物だけを見る。
    listed = _run([
        "gh", "issue", "list", "--repo", repo, "--state", "open", "--author", BOT,
        "--limit", "100", "--json", "number,title,body,comments",
    ])
    if listed.returncode:
        sys.exit("Issueの一覧を読めない")
    issues = {i["title"]: i for i in json.loads(listed.stdout)}
    for title, mark, kind in found:
        text = f"{mark}\n\n見張りの実行: {link}\n理由は、置き場の台帳の一番新しい `kind: {kind}` の行にある。"
        issue = issues.get(title)
        if issue is None:
            args = ["create", "--title", title, "--body", text, "--assignee", os.environ["GITHUB_REPOSITORY_OWNER"]]
        elif title.startswith(UNREADABLE) or mark in issue["body"] + _own_comments(issue):
            continue
        else:
            args = ["comment", str(issue["number"]), "--body", text]
        if _run(["gh", "issue", *args, "--repo", repo]).returncode:
            sys.exit("Issueに書けない")


def main(argv: list[str], now: datetime.datetime | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--days", type=int, default=8, help="これより長く始まっていなければ知らせる")
    args = ap.parse_args(argv)
    now = now or datetime.datetime.now(datetime.UTC)
    found = [
        (title + name, mark, kind)
        for key, name, kind in JOBS
        if key == "JOB_ID" or os.environ.get(key)
        for title, mark in findings(executions(os.environ[key]), now, args.days)
    ]
    for title, mark, _ in found:
        print(f"{title}: {mark}")
    if not found:
        print("問題なし")
        return 0
    tell(found)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
