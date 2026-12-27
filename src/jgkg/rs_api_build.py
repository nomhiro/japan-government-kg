"""検証済み収集実行を出典付きKGへ統合する。python -m jgkg.rs_api_build"""
import argparse
import gzip
import hashlib
import json
from collections import Counter
from datetime import date
from pathlib import Path

from rdflib import RDF, Dataset, Literal, Namespace, URIRef

from jgkg._io import atomic_write
from jgkg.config import get_settings
from jgkg.connectors.rs_resources import validate_resource
from jgkg.rdf.emit import emit_budget, emit_review_detail, emit_review_supplement
from jgkg.transform.rs_api import detail_records, payment_records, project_number
from jgkg.uris import budget_uri, expenditure_uri, graph_uri, law_uri, org_uri
from jgkg.validate import check_reference_integrity, validate_dataset


def read_raw(directory: Path, record: dict):
    filename = record["filename"]
    if filename != f"{record['sha256']}.json":
        raise ValueError("原本ファイル名不一致")
    raw = (directory / filename).read_bytes()
    if hashlib.sha256(raw).hexdigest() != record["sha256"]:
        raise ValueError("原本ハッシュ不一致")
    return json.loads(raw)


def load_run(directory: Path, source: str, allow_partial: bool = False):
    if (directory / ".lock").exists():
        raise ValueError("収集中の原本はKG化しない")
    state = json.loads((directory / "run.json").read_text(encoding="utf-8"))
    if state["source_id"] != source:
        raise ValueError("収集実行の出典不一致")
    if state["status"] not in {"complete", "partial"}:
        raise ValueError("失敗・未完了の実行はKG入力にしない")
    if not allow_partial and (state["status"] != "complete" or not state["inventory_stable"]):
        raise ValueError("全件取得未完了の実行はKG置換対象にしない")
    inventories = []
    for phase in ("start", "end"):
        records = {}
        expected = None
        pages = sorted((int(k.rsplit("-", 1)[1]), v)
                       for k, v in state["snapshots"].items() if k.startswith(f"{phase}-page-"))
        for i, (page, record) in enumerate(pages, 1):
            if page != i:
                raise ValueError("一覧ページの欠落")
            raw = read_raw(directory, record)
            if expected is not None and raw["count"] != expected:
                raise ValueError("一覧件数の変化")
            expected = raw["count"]
            if (raw.get("next") is None) != (i == len(pages)):
                raise ValueError("一覧ページの終端不一致")
            for row in raw["results"]:
                if (row["id"] in records or row["fiscal_year"] != state["scope"]["fiscal_year"]
                        or row.get("is_published") is not True):
                    raise ValueError("一覧の重複・年度・公開状態不一致")
                records[row["id"]] = row
        if expected != len(records) or expected != state["expected_count"]:
            raise ValueError("一覧と実行件数不一致")
        inventories.append(records)
    if inventories[0] != inventories[1]:
        raise ValueError("原本からの開始終了一覧照合が不一致")
    return state, inventories[0]


def merge(target: Dataset, incoming: Dataset):
    for s, p, o, g in incoming.quads():
        target.graph(g).add((s, p, o))


def build(details_dir: Path, output: Path, base_artifact: Path | None = None,
          resources_dir: Path | None = None, allow_partial: bool = False,
          shapes: Path = Path("schema/generated"), extra_runs: list[Path] | None = None) -> dict:
    state, rows = load_run(details_dir, "rs-system-api-details", allow_partial)
    year = str(state["scope"]["fiscal_year"])
    ds = Dataset(default_union=True)
    base = get_settings().base_uri
    law = Namespace(f"{base}/def/law#")
    org = Namespace(f"{base}/def/org#")
    if base_artifact:
        manifest = json.loads((base_artifact / "manifest.json").read_text(encoding="utf-8"))
        raw = (base_artifact / "kg.nq.gz").read_bytes()
        if (manifest.get("source") != "rs-system-api"
                or manifest.get("query", {}).get("fiscal_year") != int(year)
                or hashlib.sha256(raw).hexdigest() != manifest["kg_nq_gz_sha256"]):
            raise ValueError("統合元KGの出典・年度・ハッシュ不一致")
        ds.parse(data=gzip.decompress(raw), format="nquads")
        budget = Namespace(f"{base}/def/budget#")
        actual = {str(x) for x in ds.subjects(RDF.type, budget.BudgetProject)}
        expected = {budget_uri(year, project_number(row["project_number"])) for row in rows.values()}
        if actual != expected:
            raise ValueError("統合元KGと収集実行の事業集合不一致")
    stats = Counter()
    trace = []
    dates = set()
    ids = set()
    for uid, listed in rows.items():
        record = state["snapshots"].get(f"detail-{uid}")
        if record is None:
            if allow_partial:
                continue
            raise ValueError("詳細原本の欠落")
        raw = read_raw(details_dir, record)
        if (raw["id"] != uid or raw["fiscal_year"] != int(year)
                or raw.get("is_published") is not True
                or record.get("list_updated_at") != listed.get("updated_at")
                or (raw.get("updated_at") is not None and listed.get("updated_at") is not None
                    and raw["updated_at"] != listed["updated_at"])):
            raise ValueError("詳細のID・年度・公開状態・更新日時不一致")
        converted = detail_records(raw)
        pid = converted.project.project_id
        if pid in ids:
            raise ValueError("正規化事業番号重複")
        ids.add(pid)
        fetched_on = date.fromisoformat(record["fetched_at"][:10])
        dates.add(fetched_on.isoformat())
        incoming = emit_budget([converted.project], (), converted.unresolved,
                               state["source_id"], fetched_on, record["sha256"],
                               indirect_costs=converted.indirect)
        graph = incoming.graph(graph_uri(state["source_id"], fetched_on))
        emit_review_detail(graph, raw, record)
        for i, citation in enumerate(raw.get("legal_bases", [])):
            if citation in converted.laws:
                node = URIRef(law_uri(citation["id"]))
                graph.add((node, RDF.type, law.Law))
                graph.add((node, law.lawId, Literal(citation["id"])))
                # 名称・条項は詳細JSONに保持。同一IDの異なる引用名を正式題名にしない。
                trace.append({"subject": budget_uri(year, pid), "predicate": "budget:basisLaw",
                              "pointer": f"/legal_bases/{i}/id", **record})
        merge(ds, incoming)
        stats.update(details=1, activities=len(raw.get("activities", [])),
                     responsibilities=sum(len(raw.get(role, [])) for role in (
                         "people_in_charge", "business_managers",
                         "additional_jurisdictional_people_in_charge",
                         "additional_jurisdictional_business_managers")),
                     legal_links=len(converted.project.basis_law_ids),
                     unresolved_references=len(converted.unresolved))
    resource_inputs = []
    if resources_dir:
        resource_inputs.append((resources_dir, allow_partial))
    resource_inputs.extend((path, True) for path in (extra_runs or []))
    resource_coverage = []
    for resource_dir, permit_partial in resource_inputs:
        resource_state, resource_rows = load_run(resource_dir, "rs-system-api-resources", permit_partial)
        if resource_rows != rows:
            raise ValueError("詳細と追加APIの年度一覧が不一致")
        resource_coverage.append({"run": str(resource_dir.resolve()),
                                  "run_sha256": hashlib.sha256((resource_dir / "run.json").read_bytes()).hexdigest(),
                                  "resources": resource_state["scope"]["resources"],
                                  "status": resource_state["status"],
                                  "fetched_count": resource_state["fetched_count"],
                                  "expected_count": resource_state["expected_count"]})
        for uid, listed in rows.items():
            pid = project_number(listed["project_number"])
            saved = {}
            for resource in resource_state["scope"]["resources"]:
                key = f"{resource.replace('/', '-')}-{uid}"
                record = resource_state["snapshots"].get(key)
                if record is None:
                    if permit_partial:
                        continue
                    raise ValueError("追加API原本の欠落")
                raw = read_raw(resource_dir, record)
                if record.get("list_updated_at") != listed.get("updated_at"):
                    raise ValueError("追加APIの一覧更新日時不一致")
                validate_resource(resource, raw, uid)
                saved[resource] = (raw, record)
                fetched_on = date.fromisoformat(record["fetched_at"][:10])
                dates.add(fetched_on.isoformat())
                incoming = emit_budget((), (), (), resource_state["source_id"],
                                       fetched_on, record["sha256"])
                graph = incoming.graph(graph_uri(resource_state["source_id"], fetched_on))
                emit_review_supplement(graph, year, pid, uid, resource, raw, record)
                merge(ds, incoming)
                stats["resource_responses"] += 1
            if {"payment-groups", "payment-edges"} <= saved.keys():
                groups, record = saved["payment-groups"]
                edges, edge_record = saved["payment-edges"]
                blocks, payments, unresolved, organizations, pointers, counts = payment_records(
                    year, pid, groups, edges)
                incoming = emit_budget((), payments, unresolved, resource_state["source_id"],
                                       date.fromisoformat(record["fetched_at"][:10]),
                                       [record["sha256"], edge_record["sha256"]], blocks=blocks)
                graph = incoming.graph(graph_uri(resource_state["source_id"],
                                                 date.fromisoformat(record["fetched_at"][:10])))
                for number in organizations:
                    node = URIRef(org_uri(number))
                    graph.add((node, RDF.type, org.Organization))
                    graph.add((node, org.houjinBangou, Literal(number)))
                merge(ds, incoming)
                for pointer in pointers:
                    trace.append({"subject": expenditure_uri(year, pid, pointer["seq"]),
                                  "predicate": "core:amount_jpy", "pointer": pointer["pointer"],
                                  **record})
                stats.update(blocks=len(blocks), payments=len(payments),
                             unresolved_references=len(unresolved), **counts)
    if not allow_partial and stats["details"] != state["expected_count"]:
        raise ValueError("抽出詳細件数が不一致")
    results = validate_dataset(ds, shapes)
    failures = [r.report_text for r in results if not r.conforms]
    if failures:
        raise ValueError("SHACL不適合: " + "\n".join(failures))
    violations = check_reference_integrity(ds, shapes)
    if violations:
        raise ValueError(f"参照整合不適合: {violations[:10]}")
    serialized = ds.serialize(format="nquads", encoding="utf-8")
    nquads = b"\n".join(sorted(x for x in serialized.splitlines() if x.strip())) + b"\n"
    compressed = gzip.compress(nquads, mtime=0)
    evidence = ("\n".join(json.dumps(x, ensure_ascii=False, sort_keys=True) for x in trace)
                + "\n").encode("utf-8")
    manifest = {
        "release": output.name, "scope": state["scope"],
        "complete": not allow_partial, "record_counts": dict(stats),
        "completeness_basis": "公開詳細全件と全件指定の追加API。標本追加APIはresource_coverageで別判定",
        "source_run": str(details_dir.resolve()), "source_run_sha256": hashlib.sha256(
            (details_dir / "run.json").read_bytes()).hexdigest(),
        "resource_coverage": resource_coverage,
        "source_dates": sorted(dates), "triple_count": len(nquads.splitlines()),
        "shacl_conforms": True, "reference_integrity_conforms": True,
        "kg_nq_sha256": hashlib.sha256(nquads).hexdigest(),
        "kg_nq_gz_sha256": hashlib.sha256(compressed).hexdigest(),
        "trace_sha256": hashlib.sha256(evidence).hexdigest(),
        "limitations": ["原資料の氏名だけで人物の名寄せをしない",
                        "法人番号はRS記載のID直結。国税庁全件での実在確認は未実施",
                        "非開示を含む支出先合計を確定金額として出さない",
                        "年度一覧の安定は追加APIの同時点スナップショットを保証しない"],
    }
    output.mkdir(parents=True, exist_ok=True)
    for name, data in (("kg.nq", nquads), ("kg.nq.gz", compressed), ("trace.jsonl", evidence)):
        atomic_write(output / name, data)
    atomic_write(output / "manifest.json", json.dumps(manifest, ensure_ascii=False,
                                                     indent=2).encode("utf-8"))
    # 原本取得の記録は変更しない。抽出・検証は成果物の別履歴へ記録する。
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--details-run", type=Path, required=True)
    parser.add_argument("--resources-run", type=Path)
    parser.add_argument("--extra-run", type=Path, action="append", help="全件完了とは別に標本追加APIを統合")
    parser.add_argument("--base-artifact", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--allow-partial", action="store_true", help="標本検証専用。全件置換には使わない")
    args = parser.parse_args()
    print(json.dumps(build(args.details_run, args.output, args.base_artifact,
                           args.resources_run, args.allow_partial, extra_runs=args.extra_run),
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
