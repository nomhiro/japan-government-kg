"""法人番号と法令の新しい原本を取り、要るときだけ版づくりを始めて、結果を見届ける。

Azureのジョブが週1回動かす(infra/refresh)。RSは、所有者のPCが置いた行を読むだけである。

- 1つが失敗しても、残りを続ける。問題は全部ためて、最後に台帳の `kind: refresh-run` に書く。
  `kind: run` は使わない(政治資金のジョブが、自分の前回の記録と読む)。
- 終了コードは、問題が1つでもあれば1。標準出力には件数しか出さない。例外の文には置き場の
  名前やIDが入りうるので、台帳にも例外の種類と状態だけを書く。

手での依頼(所有者の `az login` で、依頼の行を足して版づくりを始める。結果は待たない):
  uv run --group collector python -m jgkg.collect_public_sources --request-only
"""
import argparse
import contextlib
import datetime
import hashlib
import os
import sys
import tempfile
import time
import zipfile
from collections.abc import Callable

import httpx
from azure.core.exceptions import AzureError

from jgkg import collect_subsidies
from jgkg.connectors import egov_law, houjin_bangou
from jgkg.originals import put
from jgkg.refresh import (
    JST,
    RAW_ITEMS,
    SUBSIDY_SOURCE,
    Ambiguous,
    NotReady,
    add_rows,
    boxes,
    input_key,
    latest_inputs,
    latest_request,
    new_release_name,
    read_ledger,
    read_ledger_and_removed,
    read_results,
    rs_key,
)

WRITER = "public-sources"
LAW_ID = RAW_ITEMS["egov-law-data"].removeprefix("law_data_").removesuffix(".json")
MAX_ZIP_BYTES = 500_000_000  # 2026年12月は270MB
TRIES = 3
RETRY_SECONDS = 30
RS_QUIET = datetime.timedelta(days=14)
MONTHLY = datetime.timedelta(days=25)  # 週1回動くので、実際は4週ごとになる

ARM = "https://management.azure.com"
ACI_API = "2026-07-01"
STOP_SECONDS = 15  # stopの後、startまで空ける時間。公式文書は10秒以上と書く
BUSY_TRIES, BUSY_SECONDS = 5, 60
WAIT_SECONDS = 110 * 60  # 版づくりは、中の `timeout 95m` で終わる
POLL_SECONDS = 60
STALE_SECONDS = 600  # startの直後は、前の回の「終わった」が返りうる
ENDED = ("Succeeded", "Failed", "Stopped")


class Failed(Exception):
    """この段は終わらなかった。残りは続ける。文に、置き場の名前やIDを入れない。"""


def describe(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    if isinstance(exc, Failed):
        return str(exc)
    if isinstance(exc, (NotReady, Ambiguous)):  # 文は源の名前だけ
        return f"{type(exc).__name__} {exc}"
    return type(exc).__name__


def again(step: Callable[[], int]) -> int:
    """相手の5xxと接続の失敗、途中で件数が動いたときは、間を空けてやり直す。"""
    for attempt in range(1, TRIES + 1):
        try:
            return step()
        except (httpx.RequestError, httpx.HTTPStatusError, egov_law.IncompleteSnapshotError) as exc:
            refused = isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code < 500
            if refused or attempt == TRIES:
                raise
        time.sleep(RETRY_SECONDS * attempt)
    raise AssertionError


class Sources:
    """原本を取って、置き場と台帳に足す。`take` は、新しい中身を足したら1、無ければ0。"""

    def __init__(self, raw, ledger, client: httpx.Client, today: datetime.date):
        self.raw, self.ledger, self.client, self.today = raw, ledger, client, today.isoformat()
        self.date, self.writer = today, WRITER
        self.rows, self.removed = read_ledger_and_removed(ledger)

    def newest(self, source: str) -> dict:
        found = [r for r in self.rows if (r.get("source"), r.get("item")) == (source, RAW_ITEMS[source])]
        return max(reversed(found), key=lambda r: r["fetched_on"], default={})

    def take(self, source: str) -> int:
        held = self.newest(source)
        # 同じ日に違う中身が2つあると、版づくりがどちらを使うか決められない。続きは次の回に取る
        if held.get("fetched_on", "") >= self.today:
            return 0
        if source == houjin_bangou.SOURCE_ID:
            return self._take_houjin(source, held)
        if source == egov_law.SOURCE_ID:
            url, body = egov_law.BASE_URL, egov_law.read_all(self.client)
        else:
            url = f"{egov_law.BASE_LAW_DATA_URL}/{LAW_ID}"
            body = egov_law.read_law_data(LAW_ID, self.client)
        if not body:
            raise Failed("empty")
        digest = hashlib.sha256(body).hexdigest()
        if digest == held.get("sha256"):
            return 0
        self._keep(source, url, "不明", digest, len(body), lambda: body)
        return 1

    def _take_houjin(self, source: str, held: dict) -> int:
        """URLの番号が変わったときだけ取る。270MBあるので、一時ファイルに受ける。"""
        url = houjin_bangou.find_url(self.client)
        if url == held.get("requested_url"):
            return 0
        with tempfile.TemporaryFile() as f:
            with self.client.stream("GET", url) as r:
                r.raise_for_status()
                for chunk in r.iter_bytes():
                    f.write(chunk)
                    if f.tell() > MAX_ZIP_BYTES:
                        raise Failed("too big")
            size = f.tell()
            f.seek(0)
            # 番号が古いと、HTMLが200で返りうる
            if f.read(4) != b"PK\x03\x04" or not zipfile.is_zipfile(f):
                raise Failed("not a zip")
            f.seek(0)
            digest = hashlib.file_digest(f, "sha256").hexdigest()
            f.seek(0)
            # 中身が同じでも、次の回に取り直さないように、新しいURLの行を足す
            same = digest == held.get("sha256")
            self._keep(source, url, r.headers.get("etag", "不明"), digest, size, None if same else f.read)
        return 0 if same else 1

    def _keep(
        self, source: str, url: str, etag: str, digest: str, size: int, read: Callable[[], bytes] | None
    ) -> None:
        """原本を置いて、台帳に書く。`read` がNoneなら、もう置いてある物なので行だけを足す。"""
        blob = f"{source}/{digest}"
        if blob in self.removed:
            raise Failed("removed on request")
        result = put(self.raw, blob, read()) if read else "already-there"
        add_rows(self.ledger, WRITER, [{
            "source": source, "item": RAW_ITEMS[source], "sha256": digest, "byte_size": size,
            "fetched_on": self.today, "requested_url": url, "http_status": 200, "etag": etag,
            "runner": WRITER, "blob": blob, "result": result,
        }])


def check_rs(rows: list[dict], now: datetime.datetime) -> None:
    """RSを取るPCが、最近うまく動いたか。1行も無い間も知らせる。"""
    good = [r["checked_at"] for r in rows if r.get("kind") == "rs-check" and r["ok"]]
    if not any(now - datetime.datetime.fromisoformat(at) < RS_QUIET for at in good):
        raise Failed(f"no good check in {RS_QUIET.days} days")


def why_build(inputs: dict, passed: dict | None, now: datetime.datetime) -> str | None:
    """作る理由。`passed` は、前に合格した版の passed.json。作らないならNone。"""
    if passed is None:
        return "monthly"
    if rs_key(inputs) != rs_key(passed["inputs"]):
        return "rs"
    since = now - datetime.datetime.fromisoformat(passed["requested_at"])
    if input_key(inputs) != input_key(passed["inputs"]) and since >= MONTHLY:
        return "monthly"
    return None


def request_build(ledger, writer: str, reason: str, inputs: dict, now: datetime.datetime) -> str:
    release = new_release_name(now)
    add_rows(ledger, writer, [{
        "kind": "build-request", "writer": writer, "release": release,
        "requested_at": now.astimezone(datetime.UTC).isoformat(), "reason": reason, "inputs": inputs,
    }])
    return release


Call = Callable[..., httpx.Response]


def builder(client: httpx.Client, credential, builder_id: str) -> Call:
    """版づくりのコンテナ(ACI)に、読む・始める・止めるだけを頼む口。応答は出力しない。"""

    def call(method: str, action: str = "") -> httpx.Response:
        # 待つ間に期限が切れるので、毎回もらう(期限までは同じ物が返る)
        token = credential.get_token(f"{ARM}/.default").token
        return client.request(
            method, f"{ARM}{builder_id}{action}", params={"api-version": ACI_API},
            headers={"Authorization": f"Bearer {token}"}, timeout=60,
        )

    return call


def start_builder(call: Call) -> None:
    """版づくりを始める。始め方はここだけに書く。

    自分で終わったコンテナは、先にstopを呼ばないとstartが409になる(2026-12-31に最小の
    コンテナで確かめた。動いている途中でも、同じ手順で始め直せる)。stopの後に
    Stoppedになることは待たない(終わったコンテナの状態は変わらない)。
    """
    for action, pause in (("/stop", 0), ("/start", STOP_SECONDS)):
        for _ in range(BUSY_TRIES):
            time.sleep(pause)
            status = call("POST", action).status_code
            if status != 409:
                break
            pause = BUSY_SECONDS
        if status >= 300:
            raise Failed(f"{action[1:]} HTTP {status}")


def builder_state(call: Call) -> str:
    """コンテナの状態。読めなければ空。"""
    try:
        return call("GET").json()["properties"]["instanceView"]["state"]
    except (AzureError, httpx.HTTPError, ValueError, KeyError, TypeError):
        return ""


def wait(builds, call: Call, release: str) -> None:
    """合格か失敗の印が置かれるまで待つ。合格でなければ Failed。"""
    begun = time.monotonic()
    while (waited := time.monotonic() - begun) < WAIT_SECONDS:
        time.sleep(POLL_SECONDS)
        state = builder_state(call)  # 印より先に読む。後に読むと、間に置かれた印を見落とす
        try:
            names = {blob.name.rpartition("/")[2] for blob in builds.list_blobs(name_starts_with=f"{release}/")}
        except AzureError:  # 1回読めなくても、版づくりは続いている
            continue
        if "failed.json" in names:
            raise Failed("failed")
        if "passed.json" in names:
            return
        if state in ENDED and ("started.json" in names or waited >= STALE_SECONDS):
            raise Failed("ended without a result")
    with contextlib.suppress(AzureError, httpx.HTTPError):
        call("POST", "/stop")
    raise Failed("timed out")


def build(ledger, builds, call: Call, rows: list[dict], summary: dict, now: datetime.datetime) -> None:
    """要るなら版づくりを始めて、結果を待つ。始めた版の名前は `summary["build"]` に入れる。"""
    results = {r["release"]: r for r in read_results(builds)}
    last = latest_request(rows)
    state = results.get(last["release"], {}).get("state") if last else None
    if last and state not in ("passed", "failed"):
        age = now - datetime.datetime.fromisoformat(last["requested_at"])
        # 手で頼んだ版がまだ動いている。始めると止めてしまうので、結果だけを待つ
        if age.total_seconds() < WAIT_SECONDS and builder_state(call) not in ENDED:
            summary["build"] = last["release"]
            return wait(builds, call, last["release"])
    inputs = latest_inputs(rows)
    if state == "failed" and input_key(last["inputs"]) == input_key(inputs):
        raise Failed("the same inputs failed before")
    passed = [r["body"] for r in results.values() if r["state"] == "passed"]
    reason = why_build(inputs, passed[-1] if passed else None, now)
    if reason:
        summary["build"] = request_build(ledger, WRITER, reason, inputs, now)
        start_builder(call)
        wait(builds, call, summary["build"])


def collect(raw, ledger, builds, client: httpx.Client, call: Call, now: datetime.datetime) -> dict:
    summary = {
        "kind": "refresh-run", "writer": WRITER, "started": now.isoformat(), "finished": None,
        "problems": [], "new": dict.fromkeys([*RAW_ITEMS, SUBSIDY_SOURCE], 0), "build": None,
    }

    def attempt(name: str, step: Callable):
        try:
            return step()
        except Exception as exc:  # noqa: BLE001 理由を台帳に残して、残りを続ける
            summary["problems"].append(f"{name}: {describe(exc)}")
            return None

    begun = time.monotonic()
    sources = Sources(raw, ledger, client, now.astimezone(JST).date())
    for source in RAW_ITEMS:
        new = attempt(source, lambda source=source: again(lambda: sources.take(source)))
        summary["new"][source] = new or 0
    taken = attempt(SUBSIDY_SOURCE, lambda: collect_subsidies.take(sources, describe))
    if taken:
        summary["new"][SUBSIDY_SOURCE] = taken[0]
        summary["problems"] += taken[1]
    rows = attempt("ledger", lambda: read_ledger(ledger))
    if rows is not None:
        attempt("rs-pc", lambda: check_rs(rows, now))
        # 取っている間に手で足された依頼より、このジョブの依頼が古くならないように、今の時刻を使う
        later = now + datetime.timedelta(seconds=time.monotonic() - begun)
        attempt("build", lambda: build(ledger, builds, call, rows, summary, later))
    summary["finished"] = datetime.datetime.now(datetime.UTC).isoformat()
    add_rows(ledger, WRITER, [summary])
    return summary


def _settings(*names: str) -> list[str]:
    values = [os.environ.get(name, "") for name in names]
    if not all(values):
        raise Failed("a setting is missing")
    # Git Bashは、`/` で始まる値を手元のパスに変える。依頼を書いた後に気づくのでは遅い
    if not os.environ["BUILDER_ID"].startswith("/subscriptions/"):
        raise Failed("BUILDER_ID is not a resource id")
    return values


def run(now: datetime.datetime) -> int:
    from azure.identity import ManagedIdentityCredential

    originals, results, client_id, builder_id = _settings(
        "ORIGINALS_ACCOUNT_URL", "BUILDS_ACCOUNT_URL", "AZURE_CLIENT_ID", "BUILDER_ID"
    )
    credential = ManagedIdentityCredential(client_id=client_id)
    raw, ledger = boxes(originals, credential, "raw", "ledger")
    [builds] = boxes(results, credential, "builds")
    with httpx.Client(timeout=houjin_bangou.TIMEOUT, follow_redirects=True) as client:
        call = builder(client, credential, builder_id)
        summary = collect(raw, ledger, builds, client, call, now)
    print(
        f"new {sum(summary['new'].values())}, problems {len(summary['problems'])}, "
        f"build {'yes' if summary['build'] else 'no'}"
    )
    return 1 if summary["problems"] else 0


def request_only(now: datetime.datetime) -> int:
    from azure.identity import AzureCliCredential

    originals, builder_id = _settings("ORIGINALS_ACCOUNT_URL", "BUILDER_ID")
    credential = AzureCliCredential(process_timeout=60)
    [ledger] = boxes(originals, credential, "ledger")
    with httpx.Client() as client:
        request_build(ledger, "owner", "manual", latest_inputs(read_ledger(ledger)), now)
        start_builder(builder(client, credential, builder_id))
    print("requested")
    return 0


def main(argv: list[str], now: datetime.datetime | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--request-only", action="store_true", help="依頼を足して始めるだけで終わる")
    args = parser.parse_args(argv)
    try:
        return (request_only if args.request_only else run)(now or datetime.datetime.now(datetime.UTC))
    except Exception as exc:  # noqa: BLE001 例外の文には置き場の名前が入りうるので、種類だけを出す
        print(f"stopped: {describe(exc)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
