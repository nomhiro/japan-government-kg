"""取得から公開までの自動化の共通部品。置き場、台帳、入力の組、版の結果。

取得ジョブ・PCの道具・版づくり・公開が、同じ決まりで読み書きするために使う。
collector のグループにある部品だけで動く。

台帳の行の順は「ファイル名(書いた時刻)の順、その中は書いた順」。同じ日付の行が2つ
あるときは、後の行を新しいとみなす。
"""
import datetime
import hashlib
import json
from collections.abc import Iterable, Mapping

from jgkg.connectors.rs_system import filename_for
from jgkg.originals import MAX_BYTES, put
from jgkg.transform.rs import OPTIONAL_GROUPS, REQUIRED_GROUPS

RS_SOURCE = "rs-system"
RS_GROUPS = REQUIRED_GROUPS + OPTIONAL_GROUPS
RAW_ITEMS = {
    "houjin-bangou": "zenken.zip",
    "egov-law": "laws.jsonl",
    "egov-law-data": "law_data_412CO0000000315.json",
}
WRITERS = ("public-sources", "rs-pc", "owner")

JST = datetime.timezone(datetime.timedelta(hours=9))
# 後にあるほど優先する。合格を置いた後に落ちた版は、合格にしない。
STATES = ("started", "passed", "failed")


class NotReady(Exception):
    """版づくりに要る原本が、台帳にそろっていない。"""


class Ambiguous(Exception):
    """同じ源・同じ取得日の原本に、違う中身が2つある。"""


def boxes(account_url: str, credential, *names: str) -> tuple:
    """置き場の入れ物を、`names` の順のタプルで返す。まだ接続はしない。"""
    from azure.storage.blob import BlobServiceClient

    service = BlobServiceClient(
        account_url,
        credential=credential,
        max_single_put_size=MAX_BYTES,
        connection_timeout=600,
        read_timeout=600,
    )
    return tuple(service.get_container_client(name) for name in names)


def read_ledger(box) -> list[dict]:
    """台帳の全部の行を、書いた順に返す。消した原本の行と、置かなかった行は除く。"""
    return read_ledger_and_removed(box)[0]


def read_ledger_and_removed(box) -> tuple[list[dict], set[str]]:
    """`read_ledger` の行と、求めに応じて消した原本の名前。原本を置く側は、消した物を置き直さない。"""
    names = sorted(blob.name for blob in box.list_blobs() if blob.name.endswith(".jsonl"))
    rows = [
        json.loads(line)
        for name in names
        for line in box.get_blob_client(name).download_blob().readall().decode("utf-8").splitlines()
    ]
    removed = {row["blob"] for row in rows if row.get("action") == "removed"}
    return [r for r in rows if r.get("blob") not in removed and r.get("result") != "withheld"], removed


def add_rows(
    ledger_box, writer: str, rows: Iterable[dict], *, now: datetime.datetime | None = None
) -> str | None:
    """行を1つのファイルにまとめて台帳に足し、その名前を返す。行が無ければ何もせず None。

    同じ秒に2回書いたら、名前の時刻を1秒ずつ進める。
    知らない書き手と `kind: run` の行は ValueError。`run` を書くと、動いている政治資金の
    ジョブが自分の前回の記録と読む。置き場の失敗は、そのまま上がる。
    """
    rows = list(rows)
    if writer not in WRITERS:
        raise ValueError("知らない書き手")
    if any(row.get("kind") == "run" for row in rows):
        raise ValueError("kind: run は書かない")
    if not rows:
        return None
    body = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode("utf-8")
    at = (now or datetime.datetime.now(datetime.UTC)).astimezone(datetime.UTC)
    for later in range(10):
        stamp = at + datetime.timedelta(seconds=later)
        name = f"{stamp:%Y%m%dT%H%M%SZ}-{writer}.jsonl"
        try:
            put(ledger_box, name, body)
            return name
        except ValueError:  # 同じ名前に、違う中身がある
            continue
    raise ValueError("台帳に書けなかった")


def rs_items(years: Iterable[int]) -> list[str]:
    """`years` の全年度×5種類の、RSのファイル名。"""
    return [filename_for(group, year) for year in years for group in RS_GROUPS]


def latest_rs_set(rows: list[dict]) -> dict | None:
    """一番新しい `rs-set` の行。取得日が同じなら後に書いた行。無ければ None。"""
    found = [row for row in rows if row.get("kind") == "rs-set"]
    return max(reversed(found), key=lambda row: row["fetched_on"], default=None)


def latest_inputs(rows: list[dict]) -> dict:
    """版づくりに使う入力の組。`read_ledger` の行を渡す。

    `{源: {"fetched_on": 日付, "files": {名前: {"sha256": …, "byte_size": …}}}}`

    源が欠けている、`rs-set` のファイルがそろっていない、`rs-set` の原本の行が台帳に
    無い(消した物を含む)なら NotReady。一番新しい取得日に、違う中身が2つあれば Ambiguous。
    """
    inputs = {}
    for source, item in RAW_ITEMS.items():
        found = [r for r in rows if r.get("source") == source and r.get("item") == item]
        if not found:
            raise NotReady(source)
        day = max(row["fetched_on"] for row in found)
        found = [row for row in found if row["fetched_on"] == day]
        if len({row["sha256"] for row in found}) > 1:
            raise Ambiguous(source)
        inputs[source] = {"fetched_on": day, "files": {item: _file(found[-1])}}

    rs = latest_rs_set(rows)
    if rs is None or not rs["years"] or set(rs["files"]) != set(rs_items(rs["years"])):
        raise NotReady(RS_SOURCE)
    held = {(r["item"], r["sha256"]) for r in rows if r.get("source") == RS_SOURCE}
    if any((item, file["sha256"]) not in held for item, file in rs["files"].items()):
        raise NotReady(RS_SOURCE)
    files = {item: _file(file) for item, file in sorted(rs["files"].items())}
    inputs[RS_SOURCE] = {"fetched_on": rs["fetched_on"], "files": files}
    return inputs


def _file(row: Mapping) -> dict:
    return {"sha256": row["sha256"], "byte_size": row["byte_size"]}


def input_key(inputs: Mapping) -> str:
    """入力の中身の印。源・ファイル名・sha256だけから作るので、取得日が違っても同じになる。"""
    files = sorted(
        (source, item, file["sha256"]) for source, s in inputs.items() for item, file in s["files"].items()
    )
    return hashlib.sha256(json.dumps(files).encode("utf-8")).hexdigest()


def rs_key(inputs: Mapping) -> str:
    """RSの分だけの `input_key`。"""
    return input_key({RS_SOURCE: inputs[RS_SOURCE]})


def latest_request(rows: list[dict]) -> dict | None:
    """一番新しい `build-request` の行。時刻が同じなら後に書いた行。無ければ None。"""
    found = [row for row in rows if row.get("kind") == "build-request"]
    return max(
        reversed(found),
        key=lambda row: datetime.datetime.fromisoformat(row["requested_at"]),
        default=None,
    )


def new_release_name(now_utc: datetime.datetime) -> str:
    """版の名前。日本時間の `YYYY-MM-DD-HHMM`。時差の無い時刻は ValueError。"""
    if now_utc.tzinfo is None:
        raise ValueError("時差の無い時刻")
    return now_utc.astimezone(JST).strftime("%Y-%m-%d-%H%M")


def read_results(builds_box) -> list[dict]:
    """版ごとの結果を、版の名前の順に返す。

    `{"release": 版, "state": "passed" | "failed" | "started", "body": そのJSONの中身}`
    failed.json があれば、passed.json があっても failed。3つとも無い版は返さない。
    """
    states: dict[str, str] = {}
    for blob in builds_box.list_blobs():
        release, _, name = blob.name.partition("/")
        state = name.removesuffix(".json")
        if name.endswith(".json") and state in STATES:
            states[release] = max(states.get(release, state), state, key=STATES.index)
    return [
        {
            "release": release,
            "state": state,
            "body": json.loads(
                builds_box.get_blob_client(f"{release}/{state}.json").download_blob().readall()
            ),
        }
        for release, state in sorted(states.items())
    ]
