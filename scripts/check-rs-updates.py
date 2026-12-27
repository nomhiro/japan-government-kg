"""RSの配布ZIPが更新されたかを、中身を取らずに調べる(手元か、日本国内の環境で流す)。

**GitHub Actionsでは使えない**(裁定B124)。2026-12-27に試すと、配布ZIPのURLに
HTTP 200のHTMLが返った。手元からは同じURLでZIPが返る。

配布ZIPのETagをHEADだけで集め、`data/reference/rs-etags.json` に記録した値と
比べる。違えば GitHub の Issue を1件立てる。**ZIPの中身は取得しない** ——
取り込むかどうかは人が決める。

- 同じ変化で毎日Issueを立てない。変化の指紋を題に入れ、同じ題のIssueが
  (閉じたものも含めて)あれば何もしない。取り込んだ後や、取り込まないと
  決めた後は、`--write` で記録を更新する。
- 無いファイルにもCloudFrontはHTTP 200のHTMLを返す(rs_system.pyの「既知の罠」)。
  Content-Typeがzipでなければ「取得できない」として扱い、失敗にする。
  **読めなかったことを「変わっていない」と報告しない。**

終了コード: 0 = 調べられた(変化の有無を問わない)、1 = 調べられなかった。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

import httpx

from jgkg.connectors.rs_system import FILE_INTERVAL_SECONDS, RS_GROUP_FILENAMES, url_for

BASELINE = Path(__file__).resolve().parents[1] / "data" / "reference" / "rs-etags.json"
TITLE_PREFIX = "RSの配布ZIPが更新された"


class CannotCheck(RuntimeError):
    """ETagを読めなかった。「変わっていない」とは別のこと。"""


def fetch_etags(client: httpx.Client, year: int, interval: float = FILE_INTERVAL_SECONDS) -> dict[str, str]:
    etags: dict[str, str] = {}
    for group in RS_GROUP_FILENAMES:
        r = client.head(url_for(group, year))
        kind = r.headers.get("content-type", "")
        etag = r.headers.get("etag")
        if r.status_code != 200 or "zip" not in kind or not etag:
            raise CannotCheck(f"{group}({year}年度): HTTP {r.status_code} / {kind!r} / ETag {etag!r}")
        etags[group] = etag
        time.sleep(interval)
    return etags


def changed_groups(before: dict[str, str], after: dict[str, str]) -> list[str]:
    return [g for g in RS_GROUP_FILENAMES if before.get(g) != after.get(g)]


def issue_title(year: int, after: dict[str, str]) -> str:
    fingerprint = hashlib.sha256(json.dumps(after, sort_keys=True).encode()).hexdigest()[:8]
    return f"{TITLE_PREFIX}({year}年度、{fingerprint})"


def issue_body(year: int, changed: list[str]) -> str:
    rows = "\n".join(f"- {RS_GROUP_FILENAMES[g].format(year=year)}" for g in changed)
    return (
        "更新の確認で、行政事業レビューの配布ZIPのETagが記録と違うことが分かりました。"
        "中身は取得していません。\n\n"
        f"違っていたファイル({len(changed)}本):\n{rows}\n\n"
        "取り込むか、取り込まないと決めたら、"
        f"`uv run python scripts/check-rs-updates.py --year {year} --write` で"
        "記録を更新してください。\n"
    )


def _gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, encoding="utf-8").stdout


def open_issue_once(title: str, body: str) -> bool:
    """同じ題のIssueが無ければ立てる。立てたらTrue。"""
    found = json.loads(
        _gh("issue", "list", "--state", "all", "--limit", "100", "--search", f"{TITLE_PREFIX} in:title", "--json", "title")
    )
    if any(i["title"] == title for i in found):
        return False
    _gh("issue", "create", "--title", title, "--body", body)
    return True


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--year", type=int, default=2026)
    ap.add_argument("--write", action="store_true", help="いまのETagを記録する(Issueは立てない)")
    ap.add_argument("--open-issue", action="store_true", help="違えばIssueを立てる(GH_TOKENが要る)")
    args = ap.parse_args(argv)

    recorded = json.loads(BASELINE.read_text(encoding="utf-8")) if BASELINE.exists() else {}
    try:
        with httpx.Client(timeout=30, transport=httpx.HTTPTransport(retries=3)) as client:
            after = fetch_etags(client, args.year)
    except (CannotCheck, httpx.HTTPError) as exc:
        print(f"!! 調べられなかった: {exc!r}", file=sys.stderr)
        return 1

    if args.write:
        recorded[str(args.year)] = after
        BASELINE.write_bytes((json.dumps(recorded, indent=2, sort_keys=True) + "\n").encode("utf-8"))
        print(f"{len(after)}本のETagを記録した")
        return 0

    if str(args.year) not in recorded:
        print(f"!! {args.year}年度の記録が無い。--write で記録する", file=sys.stderr)
        return 1
    changed = changed_groups(recorded[str(args.year)], after)
    print(f"{args.year}年度: {len(after)}本を調べ、{len(changed)}本が記録と違う")
    for g in changed:
        print(f"  {g}")
    if changed and args.open_issue:
        made = open_issue_once(issue_title(args.year, after), issue_body(args.year, changed))
        print("Issueを立てた" if made else "同じ変化のIssueが既にある")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
