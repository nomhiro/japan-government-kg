"""手元の原本を、非公開の置き場(infra/originals)へ移す。

鍵は中身のsha256である: `raw/<源>/<sha256>`。同じ中身は2回置かない。
既にある鍵には書かない(上書きしない)。1回の実行につき、台帳を1ファイル
`ledger/<時刻>.jsonl` に書く。元のファイルは変えない。

**氏名の入りうる種類は断る。** 個人情報の利用目的を公表する前に置いてよいのは
`ALLOWED` の源だけで、RSは氏名の見つからなかった5種に限る。

使い方:
  uv run --with azure-storage-blob --with azure-identity \\
    python scripts/import-originals.py --account <名前> --lake <フォルダ> [--execute]
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import sys
from pathlib import Path

ALLOWED = ("egov-law", "egov-law-data", "houjin-bangou", "rs-system")
# 6-1(備考)は自由記述で、2025年度の分に担当者の氏名とみられる記載が1か所あった。
RS_WITHOUT_NAMES = ("1-3", "1-4", "1-5", "2-1", "2-2")
UNKNOWN = "不明"


def is_allowed(source: str, filename: str) -> bool:
    if source not in ALLOWED:
        return False
    return source != "rs-system" or filename.startswith(tuple(f"{k}_" for k in RS_WITHOUT_NAMES))


def sha256_of(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def plan(lake: Path) -> tuple[list[dict], list[str]]:
    """置く物の台帳の行と、断った物の名前。レイクの形は `<源>/<取得日>/<ファイル>`。"""
    rows, refused = [], []
    for path in sorted(lake.glob("*/*/*")):
        if not path.is_file() or path.name.endswith(".meta.json"):
            continue
        source, fetched_on = path.parts[-3], path.parts[-2]
        if not is_allowed(source, path.name):
            refused.append(f"{source}/{fetched_on}/{path.name}")
            continue
        digest = sha256_of(path)
        meta_path = path.with_name(path.name + ".meta.json")
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
        if meta and meta["sha256"] != digest:
            raise ValueError(f"記録のsha256と中身が違う: {source}/{fetched_on}/{path.name}")
        rows.append(
            {
                "source": source,
                "item": path.name,
                "sha256": digest,
                "byte_size": path.stat().st_size,
                "fetched_on": fetched_on,
                "requested_url": meta.get("url", UNKNOWN),
                "http_status": UNKNOWN,
                "etag": UNKNOWN,
                "runner": "manual",
                "blob": f"{source}/{digest}",
                "path": path,
            }
        )
    return rows, refused


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--account", required=True)
    ap.add_argument("--lake", type=Path, required=True)
    ap.add_argument("--execute", action="store_true", help="付けなければ、置く物を数えるだけ")
    args = ap.parse_args(argv)

    rows, refused = plan(args.lake)
    total = sum(r["byte_size"] for r in rows)
    print(f"置く: {len(rows)}件 {total / 1e6:.1f} MB / 断る: {len(refused)}件")
    for name in refused:
        print(f"  断る {name}")
    if not args.execute:
        print("--execute が無いので、何も送っていない")
        return 0

    from azure.core.exceptions import ResourceExistsError
    from azure.identity import AzureCliCredential
    from azure.storage.blob import BlobServiceClient

    svc = BlobServiceClient(
        f"https://{args.account}.blob.core.windows.net",
        credential=AzureCliCredential(),
        max_single_put_size=1024 * 1024 * 1024,
        connection_timeout=600,
        read_timeout=600,
    )
    lines = []
    for r in rows:
        blob = svc.get_blob_client("raw", r["blob"])
        try:
            with r["path"].open("rb") as f:
                blob.upload_blob(f, overwrite=False, metadata={"sha256": r["sha256"]})
            r["result"] = "uploaded"
        except ResourceExistsError:
            r["result"] = "already-there"
        # 送ったつもりで終わらせない。読み戻して、中身のsha256を確かめる。
        h = hashlib.sha256()
        for chunk in blob.download_blob().chunks():
            h.update(chunk)
        if h.hexdigest() != r["sha256"]:
            print(f"!! 読み戻した中身が違う: {r['blob']}", file=sys.stderr)
            return 1
        print(f"  {r['result']} {r['source']}/{r['fetched_on']}/{r['item']}")
        lines.append(json.dumps({k: v for k, v in r.items() if k != "path"}, ensure_ascii=False))
    now = datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%SZ")
    svc.get_blob_client("ledger", f"{now}.jsonl").upload_blob(
        ("\n".join(lines) + "\n").encode("utf-8"), overwrite=False
    )
    print(f"{len(lines)}件を読み戻して確かめ、台帳 {now}.jsonl を書いた")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
