"""RSの配布ZIPが変わったかを見て、変わっていれば原本の置き場に足す(所有者のPCが週1回動かす)。

クラウドではなくPCで動かすのは、GitHub Actionsから取ると、ZIPのURLにHTMLが返ったためである
(裁定B124)。登録は scripts/register-rs-task.ps1。認証は、所有者の `az login` を使う。

- 見る年度は、台帳の一番新しい `rs-set` の年度。次の年度は、6種類ともZIPで出てから足す。
- ETagが1本でも違えば、全年度の6種類を同じ日付で取り直し、全部を置いてから `rs-set` を書く。
  中身が同じなら、前の取得日のまま、ETagだけを新しくした `rs-set` を書く。
- 動いた回は、うまくいかなくても `rs-check` を1行書く。取得ジョブが、これでPCの生存を見る。

標準出力と手元の記録(%LOCALAPPDATA%\\jgkg-refresh\\send-rs.log)には、件数と例外の種類しか出さない。
終了コード: 0 = 調べて書けた、1 = 調べられなかったか、台帳に書けなかった。

  uv run --group collector python scripts/send-rs.py --originals <置き場のアカウント名>
"""

from __future__ import annotations

import argparse
import datetime
import io
import os
import sys
import time
import zipfile
from pathlib import Path

import httpx

from jgkg import refresh
from jgkg.connectors import rs_system as rs
from jgkg.originals import put, sha256

WRITER = "rs-pc"
GROUPS = refresh.RS_GROUPS + refresh.RS_EXTRA_GROUPS


class CannotCheck(Exception):
    """公式サイトの答えを読めなかった。「変わっていない」とは別のこと。"""


class Removed(Exception):
    """求めに応じて消した原本と、同じ中身が配られている。置き直さない。"""


def fetch_etags(client: httpx.Client, year: int, interval: float) -> dict[str, str]:
    """配られているZIPの、ファイル名とETag。無いファイルにも、HTTP 200のHTMLが返る。"""
    etags = {}
    for group in GROUPS:
        time.sleep(interval)
        r = client.head(rs.url_for(group, year))
        if r.status_code not in (200, 404):
            raise CannotCheck
        if "zip" in r.headers.get("content-type", ""):
            etags[rs.filename_for(group, year)] = _etag(r)
    return etags


def _etag(r: httpx.Response) -> str:
    if not (etag := r.headers.get("etag")):
        raise CannotCheck
    return etag


def fetch_all(client: httpx.Client, years: list[int], day: str, interval: float) -> list[tuple[dict, bytes]]:
    """全年度の6種類の、台帳の行と中身。1本でも開けなければ例外にし、何も置かせない。"""
    found = []
    for year in years:
        for group in GROUPS:
            time.sleep(interval)
            url = rs.url_for(group, year)
            r = client.get(url)
            r.raise_for_status()
            body = r.content
            if not body.startswith(rs.ZIP_MAGIC):
                raise rs.UnexpectedResponseError
            with zipfile.ZipFile(io.BytesIO(body)) as z:
                if not z.namelist() or z.testzip():
                    raise zipfile.BadZipFile
            digest = sha256(body)
            found.append(({
                "source": refresh.RS_SOURCE, "item": rs.filename_for(group, year), "sha256": digest,
                "byte_size": len(body), "fetched_on": day, "requested_url": url,
                "http_status": r.status_code, "etag": _etag(r), "runner": WRITER,
                "blob": f"{refresh.RS_SOURCE}/{digest}",
            }, body))
    return found


def send(raw, ledger, client: httpx.Client, now: datetime.datetime, interval: float) -> bool:
    """調べて、要れば送る。中身か年度が変わったらTrue。"""
    rows, removed = refresh.read_ledger_and_removed(ledger)
    last = refresh.latest_rs_set(rows)
    if last is None:
        raise refresh.NotReady(refresh.RS_SOURCE)
    years = last["years"]
    etags = {}
    for year in years:
        etags |= fetch_etags(client, year, interval)
    if set(etags) != {*refresh.rs_items(years), *refresh.rs_extra_items(years)}:
        raise CannotCheck
    following = max(years) + 1
    if len(fetch_etags(client, following, interval)) == len(GROUPS):
        years = [*years, following]
    elif all(last["files"].get(item, {}).get("etag") == etag for item, etag in etags.items()):
        return False

    found = fetch_all(client, years, now.astimezone(refresh.JST).date().isoformat(), interval)
    files = {row["item"]: {k: row[k] for k in ("sha256", "byte_size", "etag")} for row, _ in found}
    rs_set = {"kind": "rs-set", "writer": WRITER, "fetched_on": last["fetched_on"], "years": years, "files": files}
    before = {item: file["sha256"] for item, file in last["files"].items()}
    if {item: file["sha256"] for item, file in files.items()} == before:
        refresh.add_rows(ledger, WRITER, [rs_set])
        return False
    if any(row["blob"] in removed for row, _ in found):
        raise Removed
    new = [row | {"result": put(raw, row["blob"], body)} for row, body in found]
    refresh.add_rows(ledger, WRITER, [*new, rs_set | {"fetched_on": new[0]["fetched_on"]}])
    return True


def run(
    raw, ledger, client: httpx.Client, now: datetime.datetime, interval: float = rs.FILE_INTERVAL_SECONDS
) -> dict:
    """1回分。どう終わっても `rs-check` を書く。書けなければ例外が上がる。"""
    changed, problems = False, []
    try:
        changed = send(raw, ledger, client, now, interval)
    except Exception as exc:  # noqa: BLE001 例外の文には置き場の名前が入りうるので、種類だけを残す
        problems.append(type(exc).__name__)
    check = {
        "kind": "rs-check", "writer": WRITER, "checked_at": now.isoformat(),
        "ok": not problems, "changed": changed, "problems": problems,
    }
    refresh.add_rows(ledger, WRITER, [check])
    return check


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--originals", required=True, help="原本の置き場のアカウント名")
    args = ap.parse_args(argv)
    now = datetime.datetime.now(datetime.UTC)
    try:
        from azure.identity import AzureCliCredential

        raw, ledger = refresh.boxes(
            f"https://{args.originals}.blob.core.windows.net", AzureCliCredential(process_timeout=60), "raw", "ledger"
        )
        transport = httpx.HTTPTransport(retries=3)
        with httpx.Client(timeout=rs.TIMEOUT, transport=transport, follow_redirects=True) as client:
            check = run(raw, ledger, client, now)
        line, code = f"changed {check['changed']}, problems {check['problems']}", 0 if check["ok"] else 1
    except Exception as exc:  # noqa: BLE001 同上
        line, code = f"rs-check not written: {type(exc).__name__}", 1
    print(line)
    log = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "jgkg-refresh" / "send-rs.log"
    log.parent.mkdir(exist_ok=True)
    with log.open("a", encoding="utf-8") as f:
        f.write(f"{now:%Y-%m-%dT%H:%M:%SZ} {line}\n")
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
