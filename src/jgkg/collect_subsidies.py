"""補助金等の交付決定の資料を、府省ごとに取り直す(裁定B144)。取得ジョブが週1回動かす。

- 取った時に、読めることも確かめる。取れない、読めない、前より大きく減った府省は、前の一式の分を
  使い、問題として知らせる。1つの府省の失敗で、ほかを止めない。
- 一式(`subsidy-set`)は、中身が変わったときだけ書く。何がどの資料かは、一式の `index.json` に書く。
"""
import hashlib
import json
import re
from collections import Counter
from collections.abc import Callable

from jgkg.connectors.subsidies import OFFICES, Office, Reader, plain
from jgkg.originals import put
from jgkg.refresh import SUBSIDY_INDEX, SUBSIDY_SOURCE, add_rows, latest_set
from jgkg.transform.subsidies import read

ROWS_KEEP = 0.90  # 同じ府省・年度の行数。これより減ったら、前の分を使う


class FewerRows(Exception):
    """前に取った時より、行が大きく減った。"""


class NothingTaken(Exception):
    """どの府省の資料も取れず、前の一式も無い。"""


def account_in(title: str) -> str:
    """「一般会計(EXCEL:21KB)」の会計。資料の中に会計の欄が無い農林水産省のために読む。"""
    found = re.match(r"([^()]+会計)(?:\(|$)", plain(title))
    return found[1] if found else ""


def take(sources, describe: Callable[[Exception], str]) -> tuple[int, list[str]]:
    """(新しく置いた資料の数, 問題)。`sources` は `collect_public_sources.Sources`。"""
    last = latest_set(sources.rows, "subsidy-set")
    if last and last["fetched_on"] >= sources.today:
        return 0, []
    before = _entries(sources.raw, last)
    problems: list[str] = []
    entries: list[dict] = []
    bodies: dict[str, bytes] = {}
    for office in OFFICES:
        held = [e for e in before if e["office"] == office.key]
        try:
            found = _take_office(Reader(sources.client), office, sources.date, held, bodies)
        except Exception as exc:  # noqa: BLE001 理由を残して、ほかの府省を続ける
            problems.append(f"{SUBSIDY_SOURCE} {office.key}: {describe(exc)}")
            found = held
        entries += found
    kept = [e for e in entries if f"{SUBSIDY_SOURCE}/{e['file']}" not in sources.removed]
    if len(kept) != len(entries):
        problems.append(f"{SUBSIDY_SOURCE}: removed on request")
    if not kept:
        raise NothingTaken
    return _keep(sources, last, kept, bodies), problems


def _entries(raw, last: dict | None) -> list[dict]:
    if last is None:
        return []
    digest = last["files"][SUBSIDY_INDEX]["sha256"]
    body = raw.get_blob_client(f"{SUBSIDY_SOURCE}/{digest}").download_blob().readall()
    return json.loads(body)["files"]


def _take_office(
    reader: Reader, office: Office, today, held: list[dict], bodies: dict[str, bytes]
) -> list[dict]:
    # 前からある資料は、前に取った日のままにする。画面の「取得日」に使う
    since = {e["file"]: e["fetched_on"] for e in held}
    found: dict[str, dict] = {}
    taken: dict[str, bytes] = {}
    for listed in reader.find(office, today):
        body = reader.get(listed.url).content
        digest = hashlib.sha256(body).hexdigest()
        if digest in found:
            # 農林水産省は、同じ資料を2つの会計の所に置くことがある。どちらの会計とも決めない
            found[digest]["account"] = ""
            continue
        taken[digest] = body
        found[digest] = {
            "file": digest, "byte_size": len(body), "office": office.key,
            "ministry": listed.ministry, "fiscal_year": listed.fiscal_year, "period": listed.period,
            "title": listed.title, "url": listed.url, "account": account_in(listed.title),
            "rows": read(body).rows, "fetched_on": since.get(digest, today.isoformat()),
        }  # fmt: skip
    now, then = _rows_by_year(found.values()), _rows_by_year(held)
    if any(now[year] < rows * ROWS_KEEP for year, rows in then.items()):
        raise FewerRows
    bodies |= taken
    return list(found.values())


def _rows_by_year(entries) -> Counter[int]:
    rows: Counter[int] = Counter()
    for entry in entries:
        rows[entry["fiscal_year"]] += entry["rows"]
    return rows


def _keep(sources, last: dict | None, entries: list[dict], bodies: dict[str, bytes]) -> int:
    index = (json.dumps({"files": entries}, ensure_ascii=False, indent=1) + "\n").encode("utf-8")
    digest = hashlib.sha256(index).hexdigest()
    if last and last["files"][SUBSIDY_INDEX]["sha256"] == digest:
        return 0
    held = {r["sha256"] for r in sources.rows if r.get("source") == SUBSIDY_SOURCE}
    files = [(SUBSIDY_INDEX, digest, index, "")]
    files += [(e["file"], e["file"], bodies.get(e["file"]), e["url"]) for e in entries]
    rows = []
    for item, sha256, body, url in files:
        if sha256 in held or body is None:
            continue
        blob = f"{SUBSIDY_SOURCE}/{sha256}"
        rows.append({
            "source": SUBSIDY_SOURCE, "item": item, "sha256": sha256, "byte_size": len(body),
            "fetched_on": sources.today, "requested_url": url, "runner": sources.writer, "blob": blob,
            "result": put(sources.raw, blob, body),
        })  # fmt: skip
    # 全部を置いてから、一式の行を書く。途中で止まっても、前の一式が使われ続ける
    add_rows(sources.ledger, sources.writer, [*rows, {
        "kind": "subsidy-set", "writer": sources.writer, "fetched_on": sources.today,
        "files": {SUBSIDY_INDEX: {"sha256": digest, "byte_size": len(index)}}
        | {e["file"]: {"sha256": e["file"], "byte_size": e["byte_size"]} for e in entries},
    }])  # fmt: skip
    return sum(row["item"] != SUBSIDY_INDEX for row in rows)
