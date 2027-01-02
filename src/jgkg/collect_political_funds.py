"""政治資金収支報告書の、新しい公表分だけを取り、非公開の置き場に足す(裁定B135)。

Azureのジョブが週1回動かす(infra/collector)。手元のディスクは使わない。

- 「済み」の印は、置き場の台帳(`ledger/`)に同じ名前の行があることだけである。途中で
  止まっても、次の回は残りだけを取る。
- 1件の失敗で残りを取り損ねない。飛ばして続け、取れるまで毎回知らせる。
- 終了コードは、問題が1つでもあれば1。中身は、台帳の `kind: run` の行を読む。
  標準出力には、件数と例外の種類しか出さない(団体名や置き場の名前を残さない)。
"""
import datetime
import json
import os
import re
import sys
import time

import httpx

from jgkg.connectors import political_funds as pf
from jgkg.originals import MAX_BYTES, put, sha256

# 人が確かめて、知らせなくてよいと決めた問題。`problems` に出る文をそのまま足す。
ACCEPTED: frozenset[str] = frozenset()

JST = datetime.timezone(datetime.timedelta(hours=9))
ROWS_PER_LEDGER = 50
MAX_FILE_BYTES = 300_000_000  # ジョブのメモリは1GiB。2026年までの最大は105MB
TRIES = 3
FAILURES_IN_A_ROW = 10
REREAD_WEEKLY_DAYS = 56  # 定期公表は約140ページある。これより古い物は、月の最初の回だけ読み直す
EARLIEST_REMOVAL_DAYS = 1000  # 掲載は公表から3年。これより早く消えたら知らせる
QUIET_DAYS = 120  # 新しい公表の間隔は、2026年までの最長で92日
WATCH_DAYS = 3

INDEX_LINK = re.compile(rf"{pf.SITE_PATH}/reports/(?:(S[DA]\d{{8}})\.html|(SS\d{{8}})/|SK\d{{8}}/.*)")
NOTICE = "S0520.html"


class Failed(Exception):
    """この1件は取れなかった。残りは続ける。"""


class Stopped(Exception):
    """相手に断られているらしい。残りも取らずに終わる。"""


def published(report: str) -> datetime.date:
    return datetime.date.fromisoformat(report[2:])


def read_index(page: bytes) -> tuple[list[str], list[str]]:
    """公表日の一覧から、取る公表分と、読み方の分からないリンクを返す。"""
    reports, unknown = [], []
    links = [link.decode("ascii", "replace") for link in re.findall(rb'href="([^"]*)"', page)]
    ours = [link for link in links if pf.SITE_PATH in link]
    for link in ours:
        found = INDEX_LINK.fullmatch(link)
        if not found:
            unknown.append(link)
        elif report := found[1] or found[2]:
            try:
                published(report)
                reports.append(report)
            except ValueError:
                unknown.append(link)
    outside = ("/", "#", "http:", "https:", "javascript:", "mailto:")
    unknown += [link for link in links if not link.startswith(outside) and link != NOTICE]
    missed = page.count(f"{pf.SITE_PATH}/reports".encode()) - sum("/reports" in link for link in ours)
    if missed:
        unknown.append(f"({missed} not read)")
    if not reports:
        raise Stopped("no report on the index")
    return list(dict.fromkeys(reports)), unknown


class Ledger:
    """台帳。読んだ行と、これから書く行。"""

    def __init__(self, box, stamp: str):
        self.box, self.stamp, self.part = box, stamp, 0
        self.rows: list[dict] = []
        self.known: dict[str, set[str]] = {}
        self.removed: set[str] = set()
        self.last_run: dict = {}
        for blob in box.list_blobs():
            for line in box.get_blob_client(blob.name).download_blob().readall().decode("utf-8").splitlines():
                self._read(json.loads(line))

    def _read(self, row: dict) -> None:
        # 同じ台帳に、ほかの収集者も書く
        if row.get("kind") == "run" and row.get("collector") == pf.SOURCE_ID:
            self.last_run = max(self.last_run, row, key=lambda r: r.get("started", ""))
        elif row.get("action") == "removed":
            self.removed.add(row["blob"].rsplit("/", 1)[-1])
        elif row.get("source") == pf.SOURCE_ID:
            self.known.setdefault(row["item"], set()).add(row["sha256"])

    def add(self, row: dict) -> None:
        self.rows.append(row)
        self._read(row)
        if len(self.rows) >= ROWS_PER_LEDGER:
            self.write()

    def write(self) -> None:
        if self.rows:
            body = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in self.rows)
            put(self.box, f"{self.stamp}-{self.part:03d}.jsonl", body.encode("utf-8"))
            self.part, self.rows = self.part + 1, []

    def write_summary(self, summary: dict) -> None:
        body = json.dumps(summary, ensure_ascii=False) + "\n"
        put(self.box, f"{self.stamp}-run.jsonl", body.encode("utf-8"))


class Run:
    def __init__(self, raw, box, client: httpx.Client, now: datetime.datetime, interval: float):
        self.raw, self.client, self.interval = raw, client, interval
        self.today = now.astimezone(JST).date()
        self.ledger = Ledger(box, now.strftime("%Y%m%dT%H%M%SZ"))
        self.wanted: set[str] = set(self.ledger.last_run.get("pending", []))
        self.failed_before = self.ledger.last_run.get("failures", {}).keys()
        self.failures: dict[str, str] = {}
        # 最後まで読めた定期公表。印の無い物は、毎回読み直す
        self.finished: set[str] = set(self.ledger.last_run.get("finished_reports", []))
        self.tried: set[str] = set()
        self.new = self.in_a_row = 0

    def pending(self) -> list[str]:
        return sorted(self.wanted - self.ledger.known.keys())

    def age(self, report: str) -> int:
        return (self.today - published(report)).days

    def get(self, url: str) -> tuple[bytes, httpx.Headers]:
        """1つ取る。5xxと接続の失敗は、間を空けてやり直す。"""
        for attempt in range(1, TRIES + 1):
            time.sleep(self.interval * (1 if attempt == 1 else 10))
            try:
                with self.client.stream("GET", url) as r:
                    if r.status_code == 429:
                        raise Stopped("HTTP 429")
                    if r.status_code < 500:
                        if r.status_code != 200:
                            raise Failed(f"HTTP {r.status_code}")
                        chunks, size = [], 0
                        for chunk in r.iter_bytes():
                            size += len(chunk)
                            if size > MAX_FILE_BYTES:
                                raise Failed("too big")
                            chunks.append(chunk)
                        return b"".join(chunks), r.headers
                    reason = f"HTTP {r.status_code}"
            except httpx.RequestError as exc:
                reason = type(exc).__name__
        raise Failed(reason)

    def take(self, item: str, url: str, check) -> list[str]:
        """1つ取って確かめ、置き場に足し、台帳に書く。`check` は、続きに読む名前を返す。"""
        self.wanted.add(item)
        self.tried.add(item)
        try:
            body, headers = self.get(url)
            names = check(body)
        except (Failed, pf.UnexpectedResponseError) as exc:
            self.failures[item] = str(exc)
            self.in_a_row += 1
            if self.in_a_row >= FAILURES_IN_A_ROW:
                raise Stopped(f"{self.in_a_row} failures in a row") from exc
            return []
        self.in_a_row = 0
        digest = sha256(body)
        if digest not in self.ledger.known.get(item, ()):
            name = f"{pf.SOURCE_ID}/{digest}"
            # 求めに応じて消した物は、別の名前で載っていても置き直さない。
            result = "withheld" if digest in self.ledger.removed else put(self.raw, name, body)
            self.ledger.add({
                "source": pf.SOURCE_ID, "item": item, "sha256": digest, "byte_size": len(body),
                "fetched_on": self.today.isoformat(), "requested_url": url, "http_status": 200,
                "etag": headers.get("etag", "不明"),
                "last_modified": headers.get("last-modified", "不明"),
                "runner": "collector", "blob": name, "result": result,
            })
            self.new += 1
        return names

    def take_report(self, report: str) -> None:
        def page(filename: str, url: str, read) -> list[str]:
            return self.take(filename, url, lambda body: read(report, body))

        self.finished.discard(report)
        items = {f"{report}_{name}" for name in pf.walk(report, page)}
        self.wanted |= items
        # 前回も取れなかった物は、全部の公表分を回った後に試す
        self.take_pdfs(items - self.failed_before)
        if not any(item.startswith(report) for item in self.failures):
            self.finished.add(report)

    def take_pdfs(self, items: set[str]) -> None:
        def check(body: bytes) -> list[str]:
            pf.check_pdf(body)
            return []

        for item in sorted(items - self.ledger.known.keys() - self.tried):
            if item.endswith(".pdf") and f"missing: {item}" not in ACCEPTED:
                self.take(item, pf.pdf_url(item[:10], item[11:]), check)

    def due(self, report: str) -> bool:
        """読むか。最後まで読めた古い定期公表は、月の最初の回だけ読み直す。"""
        return (
            not report.startswith("SS")
            or self.age(report) <= REREAD_WEEKLY_DAYS
            or self.today.day <= 7
            or report not in self.finished
        )

    def take_all(self, problems: list[str]) -> None:
        index, _ = self.get(f"{pf.BASE_URL}/")
        reports, unknown = read_index(index)
        problems += [f"unknown link: {link}" for link in unknown]
        held = {item[:10] for item in self.ledger.known if pf.REPORT.match(item)}
        problems += [
            f"gone: {r}" for r in sorted(held - set(reports)) if self.age(r) <= EARLIEST_REMOVAL_DAYS
        ]
        newest = min(reports, key=self.age)
        if self.age(newest) > QUIET_DAYS:
            problems.append(f"nothing new since {newest[2:]}")
        self.wanted |= {f"{r}.html" for r in reports}
        # まだ持っていない公表分を先に、新しい順に取る。前回読めなかったページのある公表分は
        # 最後にする。同じ物の不調で、毎週ほかの物を取り損ねることが無いようにする。
        bad = {item[:10] for item in self.failed_before if item.endswith(".html")}
        for report in sorted(reports, key=lambda r: (r in bad, r in held, self.age(r))):
            if self.due(report):
                self.take_report(report)
        self.take_pdfs(self.wanted)


def look_at_watch(client: httpx.Client, url: str, now: datetime.datetime, interval: float) -> str:
    """GitHubの見張りが動いているか。読めないときは、動いているとは言わない。"""
    for attempt in range(TRIES):
        time.sleep(interval * 10 * attempt)
        try:
            r = client.get(url)
        except httpx.RequestError:
            continue
        if r.status_code in (403, 429) or r.status_code >= 500:
            continue
        if r.status_code != 200:
            return "stopped"
        since = now - datetime.timedelta(days=WATCH_DAYS)
        try:
            alive = any(
                w["event"] == "schedule"  # 手で動かした分は、予定が動いている証拠にならない
                and w["conclusion"] in (None, "success", "failure")
                and datetime.datetime.fromisoformat(w["created_at"]) > since
                for w in r.json()["workflow_runs"]
            )
        except (ValueError, KeyError, TypeError):
            continue
        return "ok" if alive else "stopped"
    return "unknown"


def collect(
    raw,
    box,
    client: httpx.Client,
    now: datetime.datetime,
    watch_url: str,
    interval: float = pf.FILE_INTERVAL_SECONDS,
) -> dict:
    run = Run(raw, box, client, now, interval)
    before = run.ledger.last_run
    problems: list[str] = []
    for step in (lambda: run.take_all(problems), run.ledger.write):
        try:
            step()
        except Exception as exc:  # noqa: BLE001 理由を台帳に残してから、失敗で終わる
            known = isinstance(exc, (Failed, Stopped))
            problems.insert(0, f"stopped: {exc if known else type(exc).__name__}")
    watch = look_at_watch(client, watch_url, now, interval)
    if watch == "stopped":
        problems.append("watch: stopped")
    elif watch == "unknown" and before.get("watch") == "unknown":
        problems.append("watch: unknown twice")
    pending = run.pending()
    problems += [f"missing: {item}" for item in pending]
    problems += [f"unreadable: {item}" for item in sorted(run.failures.keys() - set(pending))]
    summary = {
        "kind": "run",
        "collector": pf.SOURCE_ID,
        "started": now.isoformat(),
        "finished": datetime.datetime.now(datetime.UTC).isoformat(),
        "new": run.new,
        "watch": watch,
        "problems": [p for p in problems if p not in ACCEPTED],
        "pending": pending,
        "failures": run.failures,
        "finished_reports": sorted(r for r in run.finished if r.startswith("SS")),
    }
    run.ledger.write_summary(summary)
    return summary


def _boxes(account: str, client_id: str):
    from azure.identity import ManagedIdentityCredential
    from azure.storage.blob import BlobServiceClient

    service = BlobServiceClient(
        f"https://{account}.blob.core.windows.net",
        credential=ManagedIdentityCredential(client_id=client_id),
        max_single_put_size=MAX_BYTES,
        connection_timeout=600,
        read_timeout=600,
    )
    return service.get_container_client("raw"), service.get_container_client("ledger")


def main() -> int:
    try:
        settings = [os.environ[k] for k in ("ORIGINALS_ACCOUNT", "AZURE_CLIENT_ID", "WATCH_RUNS_URL")]
        if not all(settings):
            raise KeyError("空の設定がある")
        account, client_id, watch_url = settings
        raw, box = _boxes(account, client_id)
        with httpx.Client(timeout=pf.TIMEOUT, follow_redirects=True) as client:
            run = collect(raw, box, client, datetime.datetime.now(datetime.UTC), watch_url)
    except Exception as exc:  # noqa: BLE001 例外の文には置き場の名前が入りうるので、種類だけを出す
        print(f"stopped: {type(exc).__name__}", file=sys.stderr)
        return 1
    print(f"new {run['new']}, problems {len(run['problems'])}, watch {run['watch']}")
    return 1 if run["problems"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
