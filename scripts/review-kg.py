"""所有者が、公開を承認する前に版を読む。引数が無ければ、自動化の今の状態を出す。

  uv run --group collector python scripts/review-kg.py [<版>]

置き場は、`--originals` と `--builds` にアカウント名を渡すか、環境変数
ORIGINALS_ACCOUNT_URL と BUILDS_ACCOUNT_URL に書く(取得ジョブと同じ名前)。認証は `az login`。

氏名が出るので、所有者のPCだけで動かす。出力をIssueやログに貼らない。承認も、古い版を
下書きに戻すことも、この道具はしない。

終了コード: 0 = 読んで問題が無ければ承認してよい、1 = 承認しない。
"""

from __future__ import annotations

import argparse
import datetime
import gzip
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Iterable
from pathlib import Path

from jgkg import payee_names, refresh

ROOT = Path(__file__).resolve().parents[1]
KINDS = {"name": "名前", "text": "説明文", "project": "事業名"}
STATES = {"passed": "合格", "started": "まだ結果が無い"}


def _time(iso: str) -> str:
    return f"{datetime.datetime.fromisoformat(iso).astimezone(refresh.JST):%Y-%m-%d %H:%M}"


def _state(result: dict) -> str:
    if result["state"] == "failed":
        return f"失敗(段 {result['body'].get('stage')}、{result['body'].get('error')})"
    return STATES[result["state"]]


def _value(entry: str | dict) -> str:
    return entry["value"] if isinstance(entry, dict) else entry


def _list(title: str, values: Iterable[str]) -> None:
    values = sorted(set(values))
    print(f"\n== {title} {len(values)}件")
    for value in values:
        print(f"  {' '.join(value.split())}")


def show_state(ledger, builds) -> None:
    """取得ジョブ、PCの確認、版の結果の、一番新しい物。"""
    ledger_rows = refresh.read_ledger(ledger)
    rows = {row.get("kind"): row for row in ledger_rows}
    if job := rows.get("refresh-run"):
        print(f"取得ジョブ: {_time(job['finished'])} に終わった。問題 {len(job['problems'])}件")
        for problem in job["problems"]:
            print(f"  {problem}")
    else:
        print("取得ジョブ: まだ動いていない")
    if check := rows.get("rs-check"):
        said = "RSが変わった" if check["changed"] else "RSは変わっていない"
        print(f"PCの確認: {_time(check['checked_at'])} {said if check['ok'] else '失敗 ' + '、'.join(check['problems'])}")
    else:
        print("PCの確認: まだ動いていない")
    results = refresh.read_results(builds)
    request = refresh.latest_request(ledger_rows)
    if request and request["release"] not in {r["release"] for r in results}:
        print(f"版 {request['release']}: 依頼したが、まだ始まっていない")
    for result in results[:-6:-1]:
        print(f"版 {result['release']}: {_state(result)}")


def _gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, encoding="utf-8", cwd=ROOT).stdout


def _asked(term: str, text: str, requested: Iterable[str]) -> bool:
    """`text` に、求めで外す名前があるか。伏せる規則と同じ見方で探す。"""
    core = payee_names._core(text)
    found = [name for name in requested if name in core]
    # 説明文の中の2文字の名前は、別の語の一部かもしれない
    if not found or term in payee_names._NAME_TERMS:
        return bool(found)
    return term in payee_names._TEXT_TERMS and payee_names._replace_names(text, found) != text


def _mentions(path: Path, values: list[str], requested: Iterable[str]) -> set[str]:
    """版に出ている名前と文のうち、`values` のどれかか、求めで外す名前を含む物。"""
    seen, found = set(), set()
    with gzip.open(path, "rt", encoding="utf-8", newline="\n") as f:
        for line in f:
            quad = payee_names._QUAD.match(line.rstrip("\r\n")) if "/graph/rs-system" in line else None
            literal = quad and payee_names._LITERAL.match(quad[3])
            term = payee_names._term(quad[2]) if quad else ""
            if literal and (term, quad[3]) not in seen:
                seen.add((term, quad[3]))
                text = payee_names._unescape(literal[1])
                if any(v in text for v in values) or _asked(term, text, requested):
                    found.add(text)
    return found


def published_with(values: list[str], requested: Iterable[str], still_shown: set[str]) -> list[str]:
    """公開済み(下書きを除く)の版のうち、伏せた名前を含む物。全部の版を下ろして調べる。

    新しい版にも出る文字列(`still_shown`)は、古い版を下書きに戻しても隠せないので数えない。
    """
    tags = _gh("release", "list", "--exclude-drafts", "--limit", "1000", "--json", "tagName", "--jq", ".[].tagName")
    found = []
    for tag in tags.split():
        with tempfile.TemporaryDirectory() as folder:
            _gh("release", "download", tag, "--pattern", "kg.nq.gz", "--dir", folder)
            if _mentions(Path(folder) / "kg.nq.gz", values, requested) - still_shown:
                found.append(tag)
    return found


def show_release(builds, review, settings, release: str) -> int:
    """名前の一覧と、承認してよいか。"""
    result = next((r for r in refresh.read_results(builds) if r["release"] == release), None)
    if result is None or result["state"] != "passed":
        print(f"承認しない: 版 {release} は合格していない({_state(result) if result else '見つからない'})")
        return 1
    body = review.get_blob_client(f"{release}/names.json").download_blob().readall()
    copy = Path(tempfile.mkdtemp(prefix="jgkg-review-")) / "names.json"
    copy.write_bytes(body)
    names = json.loads(body)
    hidden = [_value(n) for n in names["was_shown_now_withheld"]]

    print(f"版 {release}")
    _list("今回伏せた元の名前", map(_value, names["withheld"]))
    for kind in dict.fromkeys([*KINDS, *(n["kind"] for n in names["new_shown"])]):
        _list(f"新しく出る{KINDS.get(kind, kind)}", (n["value"] for n in names["new_shown"] if n["kind"] == kind))
    _list("公開中の版に出ていて、今回伏せた名前", hidden)
    print(f"\n一覧の写し: {copy}\n読み終えたら、フォルダごと消す。")

    listed = settings.get_blob_client("withheld-names.txt").download_blob()
    now = listed.properties
    if result["body"].get("withheld_list_version") != (now.version_id or now.etag):
        print("\n承認しない: 版を作った後に、外す名前の一覧が変わった。版を作り直す")
        return 1

    # 伏せた文の全体だけで探すと、文が少し変わったときに、名前の残る古い版を見落とす
    requested = payee_names.parse_requested(listed.readall().decode("utf-8-sig"))
    if hidden or requested:
        print("\n公開済みの版を全部下ろして、伏せた名前を探す(1つの版に1分ほど)")
        with tempfile.TemporaryDirectory() as folder:
            new = Path(folder) / "kg.nq.gz"
            new.write_bytes(builds.get_blob_client(f"{release}/kg.nq.gz").download_blob().readall())
            still_shown = _mentions(new, hidden, requested)
        _list("伏せた名前を含むが、この版にも出る物", still_shown)
        old = published_with(hidden, requested, still_shown)
        print(f"\n伏せた名前を含む公開済みの版: {len(old)}件")
        if old:
            print("新しい版の配備と公開が終わった後に、下書きに戻す:")
        for tag in old:
            print(f"  gh release edit {tag} --draft")
    print("\n外す名前の一覧は、版を作った時と同じ。上の一覧に個人の氏名が無ければ、承認してよい")
    return 0


def main(argv: list[str]) -> int:
    # 氏名には、Windowsの既定の文字コードに無い漢字がある
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("release", nargs="?")
    ap.add_argument("--originals", help="原本の置き場のアカウント名")
    ap.add_argument("--builds", help="版の置き場のアカウント名")
    args = ap.parse_args(argv)

    def boxes(option: str, *names: str) -> tuple:
        from azure.identity import AzureCliCredential

        account, variable = getattr(args, option), f"{option.upper()}_ACCOUNT_URL"
        url = f"https://{account}.blob.core.windows.net" if account else os.environ.get(variable)
        if not url:
            ap.error(f"--{option} か {variable} が要る")
        return refresh.boxes(url, AzureCliCredential(process_timeout=60), *names)

    if args.release:
        return show_release(*boxes("builds", "builds", "review", "settings"), args.release)
    show_state(*boxes("originals", "ledger"), *boxes("builds", "builds"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
