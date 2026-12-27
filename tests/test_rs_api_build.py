import json
from uuid import UUID

import httpx
import pytest
from fastapi.testclient import TestClient
from rdflib import RDF, Dataset, Namespace, URIRef

from jgkg.api.app import create_app
from jgkg.api.kgclient import RdflibKGClient
from jgkg.connectors.rs_api import collect
from jgkg.connectors.rs_resources import collect_resources, validate_resource
from jgkg.rs_api_build import build
from jgkg.transform.rs_api import payment_records
from jgkg.uris import budget_uri, review_uri

UID = str(UUID(int=1))
ACTIVITY = str(UUID(int=2))
PERSON = str(UUID(int=3))
DETAIL = {
    "id": UID, "fiscal_year": 2026, "is_published": True,
    "project_number": "000001", "name": "研修事業", "updated_at": "v1",
    "purpose": "能力の向上", "ministry_name": "内閣官房",
    "legal_bases": [{"id": "322AC0000000120", "name": "国家公務員法",
                     "is_manual_input": False}],
    "activities": [{"id": ACTIVITY, "project_id": UID, "activity_content": "研修"}],
    "business_managers": [{"id": PERSON, "name": "担当者", "organizations": []}],
}


def client_for(detail=DETAIL):
    def handle(request):
        if request.url.path.endswith("fiscal-years/"):
            return httpx.Response(200, json=[2026])
        if request.url.path.endswith(f"/{UID}/"):
            return httpx.Response(200, json=detail)
        if request.url.path.endswith(("payment-groups/", "payment-edges/")):
            return httpx.Response(200, json=[])
        return httpx.Response(200, json={"count": 1, "next": None, "results": [detail]})
    return httpx.Client(transport=httpx.MockTransport(handle))


def test_collection_to_validated_kg_preserves_origin_and_project_uri(
    tmp_path, allow_loopback_for_asgi_testclient,
):
    with client_for() as client:
        collect(2026, tmp_path, "details", client=client, interval=0)
        state = collect_resources(2026, tmp_path, "resources", ["payment-groups", "payment-edges"],
                                  client=client, interval=0)
    assert state["status"] == "complete"
    manifest = build(tmp_path / "rs-project-details/details", tmp_path / "artifact",
                     resources_dir=tmp_path / "rs-project-details/resources")
    assert manifest["record_counts"]["details"] == 1
    assert manifest["record_counts"]["activities"] == 1
    assert manifest["record_counts"]["responsibilities"] == 1
    assert manifest["reference_integrity_conforms"]
    ds = Dataset(default_union=True)
    ds.parse(tmp_path / "artifact/kg.nq", format="nquads")
    review = Namespace("https://jgkg.norr-tech.com/def/review#")
    detail = URIRef(review_uri("2026", "1", UID))
    assert (detail, review.reviewProject, URIRef(budget_uri("2026", "1"))) in ds
    assert (detail, RDF.type, review.ReviewDetail) in ds
    original = json.loads(str(ds.value(detail, review.detailJson)))
    assert original == DETAIL
    assert str(ds.value(detail, review.sourceUrl)).endswith(f"/{UID}/")
    # 外部の出典URLを関係先エンティティと誤認するとHTTP詳細が500になる。
    with TestClient(create_app(RdflibKGClient(ds))) as http:
        path = str(detail).removeprefix("https://jgkg.norr-tech.com/id/")
        response = http.get("/entity/" + path)
        assert response.status_code == 200
        assert response.json()["type"] == "ReviewDetail"
        response = http.get("/neighborhood/" + path, params={"depth": 1})
        assert response.status_code == 200
        assert response.json()["edges"]


def test_partial_and_corrupt_input_do_not_produce_complete_artifact(tmp_path):
    with client_for() as client:
        collect(2026, tmp_path, "details", client=client, interval=0)
    path = tmp_path / "rs-project-details/details/run.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    state["status"] = "partial"
    path.write_text(json.dumps(state), encoding="utf-8")
    with pytest.raises(ValueError, match="全件取得未完了"):
        build(path.parent, tmp_path / "artifact")
    state["status"] = "failed"
    path.write_text(json.dumps(state), encoding="utf-8")
    with pytest.raises(ValueError, match="失敗・未完了"):
        build(path.parent, tmp_path / "artifact", allow_partial=True)
    state["status"] = "complete"
    path.write_text(json.dumps(state), encoding="utf-8")
    filename = state["snapshots"][f"detail-{UID}"]["filename"]
    (path.parent / filename).write_bytes(b"corrupted")
    with pytest.raises(ValueError, match="原本ハッシュ"):
        build(path.parent, tmp_path / "artifact")
    assert not (tmp_path / "artifact/manifest.json").exists()


def test_reuse_keeps_original_acquisition_time_across_contract_hash(tmp_path):
    with client_for() as client:
        previous = collect(2026, tmp_path, "old", client=client, interval=0)
        path = tmp_path / "rs-project-details/old/run.json"
        previous["contract_sha256"] = "old-contract"
        path.write_text(json.dumps(previous), encoding="utf-8")
        current = collect(2026, tmp_path, "new", client=client, interval=0, reuse_run=path.parent)
    before = previous["snapshots"][f"detail-{UID}"]
    after = current["snapshots"][f"detail-{UID}"]
    assert after["fetched_at"] == before["fetched_at"]
    assert after["sha256"] == before["sha256"]
    assert after["reused_from"] == str(path.parent)


def test_resource_resume_and_wrong_parent_refusal(tmp_path):
    with client_for() as client:
        before = collect_resources(2026, tmp_path, "r", ["payment-groups", "payment-edges"],
                                   client=client, interval=0)
        after = collect_resources(2026, tmp_path, "r", ["payment-groups", "payment-edges"],
                                  client=client, interval=0)
    assert before["snapshots"][f"payment-groups-{UID}"] == after["snapshots"][f"payment-groups-{UID}"]
    with pytest.raises(ValueError, match="事業ID不一致"):
        validate_resource("payment-edges", [{"id": ACTIVITY, "project_id": PERSON}], UID)
    with pytest.raises(TypeError, match="形式不一致"):
        validate_resource("payment-groups", {"results": []}, UID)


def test_payments_preserve_zero_bundles_non_disclosure_and_flow():
    groups = [{"id": UID, "display_code": "A", "name": "ブロック", "payment_count": 3,
               "total_amount": 0, "payments": [
                   {"id": ACTIVITY, "name": "個人", "is_others": False,
                    "corporate_number": "9999999999999", "total_contract_amount": 0},
                   {"id": PERSON, "name": "その他", "is_others": True,
                    "corporate_number": None, "total_contract_amount": 10},
                   {"id": str(UUID(int=4)), "name": "非開示", "is_others": False,
                    "corporate_number": None, "total_contract_amount": 0,
                    "negative_total_contract_amount_count": 1},
               ]}]
    edges = [{"target_node_id": UID, "source_node_id": None,
              "is_connected_to_source_root": True, "label": None}]
    blocks, payments, unresolved, orgs, trace, counts = payment_records("2026", "1", groups, edges)
    assert blocks[0].paid_by_government
    assert payments[0].amount == 0
    assert payments[0].recipient_match_category == "sentinel_or_nonexistent_houjin_bangou"
    assert payments[1].recipient_match_category == "bundled"
    assert not unresolved and not orgs
    assert len(trace) == 2 and counts["non_disclosed_payments"] == 1
