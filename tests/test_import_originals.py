"""scripts/import-originals.py の検査。Azureには触らない。"""

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

from jgkg.connectors.rs_system import RS_GROUP_FILENAMES

_SPEC = importlib.util.spec_from_file_location(
    "import_originals", Path(__file__).resolve().parents[1] / "scripts" / "import-originals.py"
)
mod = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(mod)


def _put(lake: Path, source: str, name: str, body: bytes = b"x", sha: str | None = None) -> None:
    p = lake / source / "2026-01-02" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(body)
    meta = {"sha256": sha or hashlib.sha256(body).hexdigest()}
    p.with_name(p.name + ".meta.json").write_text(json.dumps(meta), encoding="utf-8")


def test_rs_files_that_may_hold_names_are_refused():
    allowed = {g for g, n in RS_GROUP_FILENAMES.items() if mod.is_allowed("rs-system", n.format(year=2025) + ".zip")}
    assert allowed == {
        "policy_measure_laws_and_regulations",
        "subsidy_rate",
        "related_projects",
        "budget_summary",
        "budget_detail",
        "remark",
    }


def test_unknown_source_is_refused(tmp_path):
    _put(tmp_path, "rs-project-details", "a.json")
    rows, refused = mod.plan(tmp_path)
    assert rows == []
    assert refused == ["rs-project-details/2026-01-02/a.json"]


def test_blob_name_is_the_content_hash(tmp_path):
    _put(tmp_path, "egov-law", "laws.jsonl", b"abc")
    rows, _ = mod.plan(tmp_path)
    assert [r["blob"] for r in rows] == ["egov-law/" + hashlib.sha256(b"abc").hexdigest()]


def test_file_that_differs_from_its_record_stops_the_import(tmp_path):
    _put(tmp_path, "egov-law", "laws.jsonl", b"abc", sha="0" * 64)
    with pytest.raises(ValueError, match="中身が違う"):
        mod.plan(tmp_path)
