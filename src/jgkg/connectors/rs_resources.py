"""RS事業別の追加API。原本保存・再開・開始終了の年度一覧照合を行う。"""
import argparse
import hashlib
import json
from pathlib import Path
from uuid import UUID

import httpx

from jgkg.collection import REGISTRY_PATH
from jgkg.collection_runs import CollectionRun
from jgkg.connectors.rs_api import BASE, Reader, inventory

RESOURCES = {
    "payment-groups": list,
    "payment-edges": list,
    "consecutive/budgets": list,
    "consecutive/executions": list,
    "activity-flows": dict,
    "contractor-payments": list,
    "related-materials": list,
}


def validate_resource(resource: str, data, uid: str):
    if not isinstance(data, RESOURCES[resource]):
        raise TypeError(f"追加APIの形式不一致: {resource}")
    rows = data if isinstance(data, list) else data.get("nodes")
    if not isinstance(rows, list):
        raise TypeError("活動フローのnodesが無い")
    if isinstance(data, dict) and not isinstance(data.get("edges"), list):
        raise TypeError("活動フローのedgesが無い")
    ids = set()
    for row in rows:
        identifier = str(UUID(row["id"]))
        if identifier in ids:
            raise ValueError("追加APIのID重複")
        ids.add(identifier)
        if "project_id" in row and row["project_id"] != uid:
            raise ValueError("追加APIの事業ID不一致")
        if resource == "payment-groups":
            if not isinstance(row.get("payments"), list):
                raise ValueError("支出先配列が無い")
            for payment in row["payments"]:
                if payment.get("payment_group_id") != identifier:
                    raise ValueError("支出先の所属ブロック不一致")
                if not isinstance(payment.get("contracts"), list):
                    raise TypeError("契約明細配列が無い")
                for contract in payment["contracts"]:
                    if contract.get("payment_id") != payment["id"]:
                        raise ValueError("契約明細の支出先ID不一致")
    return len(rows)


def collect_resources(year: int, root: Path, run_id: str, resources: list[str],
                      limit: int | None = None, client: httpx.Client | None = None,
                      interval: float = 2, project_ids: list[str] | None = None) -> dict:
    if (not resources or len(set(resources)) != len(resources)
            or any(x not in RESOURCES for x in resources)
            or not 2000 <= year <= 2100 or (limit is not None and limit < 1)):
        raise ValueError("対象年度・API・標本件数が不正")
    scope = {"fiscal_year": year, "resources": resources}
    if project_ids is not None:
        scope["project_ids"] = sorted({str(UUID(x)) for x in project_ids})
        if not scope["project_ids"]:
            raise ValueError("標本の事業IDが空")
    run = CollectionRun(root, "rs-project-details", run_id, scope)
    owned = client is None
    client = client or httpx.Client(timeout=60, follow_redirects=False,
                                    headers={"User-Agent": "JGKG public-data collector"})
    try:
        with run.locked():
            run.state["source_id"] = "rs-system-api-resources"
            contract = hashlib.sha256(REGISTRY_PATH.read_bytes()).hexdigest()
            if run.state.get("contract_sha256", contract) != contract:
                raise ValueError("収集契約が変わったため新しいrun_idが必要")
            run.state["contract_sha256"] = contract
            reader = Reader(client, interval)
            initial = inventory(reader, run, year, "start")
            run.state.update(discovery_complete=True, expected_count=len(initial),
                             expected_resource_count=len(initial) * len(resources),
                             fetched_count=0, fetched_resource_count=0)
            run.save()
            if project_ids is not None and not set(project_ids) <= initial.keys():
                raise ValueError("標本に年度一覧外の事業IDがある")
            fetched = 0
            for uid, updated in initial.items():
                if project_ids is not None and uid not in project_ids:
                    continue
                if limit is not None and fetched >= limit:
                    break
                for resource in resources:
                    key = f"{resource.replace('/', '-')}-{uid}"
                    record = run.state["snapshots"].get(key, {})
                    raw = run.cached(key)
                    if (raw is None or updated is None
                            or record.get("list_updated_at") != updated):
                        response, data = reader.get(f"{BASE}{uid}/{resource}/",
                                                    object_only=False)
                        count = validate_resource(resource, data, uid)
                        run.store(key, str(response.url), response.content,
                                  response.headers.get("content-type", ""))
                        run.state["snapshots"][key].update(list_updated_at=updated,
                                                           row_count=count)
                    else:
                        validate_resource(resource, json.loads(raw), uid)
                    run.state["fetched_resource_count"] += 1
                    run.save()
                fetched += 1
                run.state.update(fetched_count=fetched, checkpoint=uid)
                run.save()
            final = inventory(reader, run, year, "end")
            stable = (initial == final and run.state["inventory_hashes"]["start"]
                      == run.state["inventory_hashes"]["end"])
            run.finish(stable and fetched == len(initial), inventory_stable=stable,
                       graph_validated=False)
            return run.state
    finally:
        if owned:
            client.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", type=int, required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--resources", nargs="+", choices=RESOURCES,
                        default=["payment-groups", "payment-edges"])
    parser.add_argument("--root", type=Path, default=Path("data/collection-runs"))
    parser.add_argument("--limit", type=int)
    parser.add_argument("--project-ids", nargs="+", help="指定IDのみの標本。全件完了にはしない")
    args = parser.parse_args()
    state = collect_resources(args.year, args.root, args.run_id, args.resources, args.limit,
                              project_ids=args.project_ids)
    print(json.dumps({k: state[k] for k in ("status", "expected_count", "fetched_count",
                                           "fetched_resource_count", "inventory_stable")}))
    return 0 if state["status"] == "complete" else 2


if __name__ == "__main__":
    raise SystemExit(main())
