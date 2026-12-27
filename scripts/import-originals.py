"""手元の原本を、非公開の置き場(infra/originals)へ移す。

鍵は中身のsha256である: `raw/<源>/<sha256>`。同じ中身は2回置かない。
既にある鍵には書かない(上書きしない)。1回の実行につき、台帳を1ファイル
`ledger/<時刻>.jsonl` に書く。元のファイルは変えない。

**置いてよいのは `ALLOWED` の源だけである。** 氏名の入りうる資料も含む(裁定B133)。
源を足すときは、先にサイトの公表文(#/privacy)がその資料を挙げているかを見る。

使い方(`--lake` と `--run` は、何回でも書ける):
  uv run --with azure-storage-blob --with azure-identity \\
    python scripts/import-originals.py --account <名前> [--execute] \\
    --lake <源>/<取得日>/<ファイル> の親フォルダ \\
    --run <源>/<実行ID> のフォルダ(jgkg.collection_runs が作ったもの)
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ALLOWED = (
    "egov-law",
    "egov-law-data",
    "houjin-bangou",
    "rs-system",
    "rs-system-api",
    "rs-project-details",
)
UNKNOWN = "不明"
WORKERS = 8


def sha256_of(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _row(source: str, item: str, digest: str, path: Path, fetched_on: str, known: dict) -> dict:
    return {
        "source": source,
        "item": item,
        "sha256": digest,
        "byte_size": path.stat().st_size,
        "fetched_on": fetched_on,
        "requested_url": known.get("url") or UNKNOWN,
        "http_status": known.get("http_status") or UNKNOWN,
        "etag": known.get("etag") or UNKNOWN,
        "runner": "manual",
        "blob": f"{source}/{digest}",
        "path": path,
    }


def plan(lake: Path) -> tuple[list[dict], list[str]]:
    """置く物の台帳の行と、断った物の名前。レイクの形は `<源>/<取得日>/<ファイル>`。"""
    rows, refused = [], []
    for path in sorted(lake.glob("*/*/*")):
        if not path.is_file() or path.name.endswith(".meta.json"):
            continue
        source, fetched_on = path.parts[-3], path.parts[-2]
        if source not in ALLOWED:
            refused.append(f"{source}/{fetched_on}/{path.name}")
            continue
        digest = sha256_of(path)
        meta_path = path.with_name(path.name + ".meta.json")
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
        if meta and meta["sha256"] != digest:
            raise ValueError(f"記録のsha256と中身が違う: {source}/{fetched_on}/{path.name}")
        rows.append(_row(source, path.name, digest, path, fetched_on, meta))
    return rows, refused


def plan_run(folder: Path) -> tuple[list[dict], list[str]]:
    """収集の実行1回分。鍵とファイルとURLの対応は `run.json` にしか無いので、それも置く。"""
    source, run_id = folder.resolve().parts[-2:]
    if source not in ALLOWED:
        return [], [f"{source}/{run_id}"]
    record = folder / "run.json"
    state = json.loads(record.read_text(encoding="utf-8"))
    snapshots = [{"key": k, **s} for k, s in state["snapshots"].items()]
    snapshots += state.get("snapshot_history", [])
    rows, digests = [], {}
    for s in snapshots:
        path = folder / s["filename"]
        if path not in digests:
            digests[path] = sha256_of(path)
        if digests[path] != s["sha256"]:
            raise ValueError(f"記録のsha256と中身が違う: {source}/{run_id}/{path.name}")
        rows.append(
            _row(
                source,
                s["key"],
                s["sha256"],
                path,
                s["fetched_at"][:10],
                {"url": s["url"], "http_status": s["status_code"]},
            )
        )
    rows.append(_row(source, f"{run_id}/run.json", sha256_of(record), record, state["started_at"][:10], {}))
    known = {record, *digests, folder / ".lock"}
    refused = [f"{source}/{run_id}/{p.name}" for p in sorted(folder.iterdir()) if p not in known]
    return rows, refused


def _upload(raw, row: dict) -> str:
    """1つ送り、読み戻して中身のsha256を確かめる。送ったつもりで終わらせない。"""
    from azure.core.exceptions import ResourceExistsError

    blob = raw.get_blob_client(row["blob"])
    try:
        with row["path"].open("rb") as f:
            blob.upload_blob(f, overwrite=False, metadata={"sha256": row["sha256"]})
        result = "uploaded"
    except ResourceExistsError:
        result = "already-there"
    h = hashlib.sha256()
    for chunk in blob.download_blob().chunks():
        h.update(chunk)
    if h.hexdigest() != row["sha256"]:
        raise ValueError(f"読み戻した中身が違う: {row['blob']}")
    return result


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--account", required=True)
    ap.add_argument("--lake", type=Path, action="append", default=[])
    ap.add_argument("--run", type=Path, action="append", default=[])
    ap.add_argument("--execute", action="store_true", help="付けなければ、置く物を数えるだけ")
    args = ap.parse_args(argv)
    if not args.lake and not args.run:
        ap.error("--lake か --run が要る")

    rows, refused = [], []
    for found, no in [*map(plan, args.lake), *map(plan_run, args.run)]:
        rows += found
        refused += no
    blobs = {r["blob"]: r for r in rows}
    total = sum(r["byte_size"] for r in blobs.values())
    print(f"置く: 台帳{len(rows)}行、中身{len(blobs)}件 {total / 1e6:.1f} MB / 断る: {len(refused)}件")
    for source, n in sorted(Counter(r["source"] for r in blobs.values()).items()):
        print(f"  置く {source} {n}件")
    for name in refused:
        print(f"  断る {name}")
    if not rows:
        print("置く物が無い", file=sys.stderr)
        return 1
    if not args.execute:
        print("--execute が無いので、何も送っていない")
        return 0

    from azure.identity import AzureCliCredential
    from azure.storage.blob import BlobServiceClient

    svc = BlobServiceClient(
        f"https://{args.account}.blob.core.windows.net",
        credential=AzureCliCredential(),
        max_single_put_size=1024 * 1024 * 1024,
        connection_timeout=600,
        read_timeout=600,
    )
    raw = svc.get_container_client("raw")
    raw.get_container_properties()  # 並べて送る前に、1回だけサインインする
    results = {}
    with ThreadPoolExecutor(WORKERS) as pool:
        for name, result in zip(blobs, pool.map(lambda r: _upload(raw, r), blobs.values()), strict=True):
            results[name] = result
            if len(results) % 500 == 0:
                print(f"  {len(results)} / {len(blobs)}", flush=True)
    lines = [
        json.dumps({k: v for k, v in r.items() if k != "path"} | {"result": results[r["blob"]]}, ensure_ascii=False)
        for r in rows
    ]
    now = datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%SZ")
    svc.get_blob_client("ledger", f"{now}.jsonl").upload_blob(
        ("\n".join(lines) + "\n").encode("utf-8"), overwrite=False
    )
    for result, n in Counter(results.values()).items():
        print(f"  {result} {n}件")
    print(f"{len(blobs)}件を読み戻して確かめ、台帳 {now}.jsonl に{len(lines)}行を書いた")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
