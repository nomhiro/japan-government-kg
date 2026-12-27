"""scripts/import-originals.py の検査。Azureには触らない。"""

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

from jgkg.collection_runs import CollectionRun
from jgkg.connectors.rs_system import RS_GROUP_FILENAMES

_SPEC = importlib.util.spec_from_file_location(
    "import_originals", Path(__file__).resolve().parents[1] / "scripts" / "import-originals.py"
)
mod = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(mod)


def _put(lake: Path, source: str, name: str, body: bytes = b"x", sha: str | None = None, **more) -> None:
    p = lake / source / "2026-01-02" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(body)
    # jgkg.lake が書く .meta.json と同じ鍵を持たせる。
    meta = {
        "source_id": source,
        "fetched_on": "2026-01-02",
        "path": str(p),
        "sha256": sha or hashlib.sha256(body).hexdigest(),
        "byte_size": len(body),
        **more,
    }
    p.with_name(p.name + ".meta.json").write_text(json.dumps(meta), encoding="utf-8")


def test_every_kind_of_rs_file_is_accepted(tmp_path):
    names = [n.format(year=2025) + ".zip" for n in RS_GROUP_FILENAMES.values()]
    for name in names:
        _put(tmp_path, "rs-system", name, name.encode())
    rows, refused = mod.plan(tmp_path)
    assert sorted(r["item"] for r in rows) == sorted(names)
    assert refused == []


def test_unknown_source_is_refused(tmp_path):
    _put(tmp_path, "political-funds", "a.pdf")
    rows, refused = mod.plan(tmp_path)
    assert rows == []
    assert refused == ["political-funds/2026-01-02/a.pdf"]


def test_blob_name_is_the_content_hash(tmp_path):
    _put(tmp_path, "egov-law", "laws.jsonl", b"abc")
    rows, _ = mod.plan(tmp_path)
    assert [r["blob"] for r in rows] == ["egov-law/" + hashlib.sha256(b"abc").hexdigest()]


def test_file_that_differs_from_its_record_stops_the_import(tmp_path):
    _put(tmp_path, "egov-law", "laws.jsonl", b"abc", sha="0" * 64)
    with pytest.raises(ValueError, match="中身が違う"):
        mod.plan(tmp_path)


def test_response_headers_in_the_record_reach_the_ledger(tmp_path):
    _put(tmp_path, "egov-law", "laws.jsonl", b"abc", http_status=200, etag='"e"')
    [row] = mod.plan(tmp_path)[0]
    assert (row["http_status"], row["etag"]) == (200, '"e"')


def _run(tmp_path: Path, collection: str = "rs-project-details") -> Path:
    """収集器(jgkg.collection_runs)に作らせる。形を手で真似ない。"""
    run = CollectionRun(tmp_path, collection, "r1", {"year": 2026})
    with run.locked():
        run.store("detail-1", "https://example.test/1", b"old", "application/json")
        run.store("detail-1", "https://example.test/1", b"new", "application/json")
        run.store("detail-2", "https://example.test/2", b"new", "application/json")
        run.finish(True)
    return run.directory


def test_a_collection_run_is_imported_with_its_own_record(tmp_path):
    rows, refused = mod.plan_run(_run(tmp_path))
    got = sorted((r["item"], r["requested_url"], r["sha256"]) for r in rows if r["item"] != "r1/run.json")
    old, new = (hashlib.sha256(b).hexdigest() for b in (b"old", b"new"))
    assert got == sorted(
        [
            ("detail-1", "https://example.test/1", old),
            ("detail-1", "https://example.test/1", new),
            ("detail-2", "https://example.test/2", new),
        ]
    )
    assert [r["blob"] for r in rows if r["item"] == "r1/run.json"] == [
        "rs-project-details/" + hashlib.sha256((tmp_path / "rs-project-details/r1/run.json").read_bytes()).hexdigest()
    ]
    assert refused == []


def test_a_run_of_an_unknown_source_is_refused(tmp_path):
    assert mod.plan_run(_run(tmp_path, "political-funds")) == ([], ["political-funds/r1"])


def test_a_file_the_run_does_not_know_is_reported(tmp_path):
    folder = _run(tmp_path)
    (folder / "stray.json").write_bytes(b"x")
    assert mod.plan_run(folder)[1] == ["rs-project-details/r1/stray.json"]


@pytest.mark.parametrize("damage", ["change", "remove"])
def test_a_damaged_run_stops_the_import(tmp_path, damage):
    folder = _run(tmp_path)
    path = folder / (hashlib.sha256(b"new").hexdigest() + ".json")
    if damage == "change":
        path.write_bytes(b"broken")
    else:
        path.unlink()
    with pytest.raises((ValueError, FileNotFoundError)):
        mod.plan_run(folder)
