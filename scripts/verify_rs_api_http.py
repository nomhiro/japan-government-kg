"""指定KGの件数を照合し、ローカルAPIの実HTTP入口でレビュー詳細を確認する。"""
import argparse
import hashlib
import json
import socket
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
import uvicorn

from jgkg.api.app import create_app
from jgkg.api.kgclient import RemoteKGClient
from jgkg.config import get_settings


def verify(artifact: Path, sparql_url: str):
    manifest = json.loads((artifact / "manifest.json").read_text(encoding="utf-8"))
    if hashlib.sha256((artifact / "kg.nq.gz").read_bytes()).hexdigest() != manifest["kg_nq_gz_sha256"]:
        raise ValueError("検証対象KGのハッシュ不一致")
    base = get_settings().base_uri
    client = RemoteKGClient(sparql_url)
    rows = client.query("SELECT (COUNT(*) AS ?n) WHERE { GRAPH ?g { ?s ?p ?o } }")
    if int(rows[0]["n"].value) != manifest["triple_count"]:
        raise ValueError("接続先KGのクアッド数がmanifestと一致しない")
    details = client.query(f"SELECT ?entity WHERE {{ ?entity a <{base}/def/review#ReviewDetail> }} ORDER BY ?entity LIMIT 1")
    if not details:
        raise ValueError("接続先KGにレビュー詳細がない")
    entity = details[0]["entity"].value
    host = "127.0.0.1"
    sock = socket.socket()
    sock.bind((host, 0))
    port = sock.getsockname()[1]
    app = create_app(client, base_uri=base)
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    started = time.monotonic()
    try:
        while not server.started:
            if not thread.is_alive() or time.monotonic() - started > 120:
                raise RuntimeError("ローカルAPIの起動未確認")
            time.sleep(0.2)
        checks = []
        with httpx.Client(base_url=f"http://{host}:{port}", timeout=120) as http:
            response = http.get("/entity/" + entity.removeprefix(base + "/id/"))
            response.raise_for_status()
            detail = response.json()
            if detail.get("type") != "ReviewDetail":
                raise ValueError("HTTP応答の詳細型が不一致")
            relationships = [r for group in detail["relationships"].values() for r in group]
            if not any(x["predicate"] == "reviewProject" for x in relationships):
                raise ValueError("HTTPから対象事業へ辿れない")
            checks.append({"path": "/entity", "status": response.status_code,
                           "type": detail["type"], "relationship_count": len(relationships)})
            response = http.get("/neighborhood/" + entity.removeprefix(base + "/id/"),
                                params={"depth": 1})
            response.raise_for_status()
            neighborhood = response.json()
            if not neighborhood["nodes"] or not neighborhood["edges"]:
                raise ValueError("HTTP近傍にノード・辺がない")
            checks.append({"path": "/neighborhood", "status": response.status_code,
                           "node_count": len(neighborhood["nodes"]),
                           "edge_count": len(neighborhood["edges"])})
        report = {"verified_at": datetime.now(UTC).isoformat(), "sparql_url": sparql_url,
                  "quad_count": manifest["triple_count"], "entity": entity,
                  "artifact_sha256": manifest["kg_nq_gz_sha256"], "checks": checks,
                  "production_verified": False}
        (artifact / "http-verification.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return report
    finally:
        server.should_exit = True
        thread.join(timeout=30)
        sock.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact", type=Path, required=True)
    parser.add_argument("--sparql-url", required=True)
    args = parser.parse_args()
    print(json.dumps(verify(args.artifact, args.sparql_url), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
