"""scripts/import-originals.py の検査。Azureには触らない。"""

import hashlib
import importlib.util
import json
import sys
import types
from pathlib import Path

import pytest

from jgkg.collection_runs import CollectionRun
from jgkg.connectors.rs_system import RS_GROUP_FILENAMES
from jgkg.sources import SOURCES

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


def test_every_accepted_source_is_registered():
    assert set(mod.ALLOWED) <= set(SOURCES)
    assert "political-funds-reports" in mod.ALLOWED


def test_unknown_source_is_refused(tmp_path):
    _put(tmp_path, "no-such-source", "a.pdf")
    rows, refused = mod.plan(tmp_path)
    assert rows == []
    assert refused == ["no-such-source/2026-01-02/a.pdf"]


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


def test_a_file_without_its_record_is_refused(tmp_path):
    """jgkg.lake は、記録の無いファイルを未コミットとして扱う。"""
    _put(tmp_path, "egov-law", "laws.jsonl")
    (tmp_path / "egov-law/2026-01-02/laws.jsonl.meta.json").unlink()
    assert mod.plan(tmp_path) == ([], ["egov-law/2026-01-02/laws.jsonl"])


def test_a_record_without_its_file_is_reported(tmp_path):
    _put(tmp_path, "egov-law", "laws.jsonl")
    (tmp_path / "egov-law/2026-01-02/laws.jsonl").unlink()
    assert mod.plan(tmp_path) == ([], ["egov-law/2026-01-02/laws.jsonl"])


def test_the_url_in_the_record_reaches_the_ledger(tmp_path):
    _put(tmp_path, "political-funds-reports", "a.pdf", url="https://example.test/a.pdf")
    [row] = mod.plan(tmp_path)[0]
    assert row["requested_url"] == "https://example.test/a.pdf"


def test_a_file_at_another_depth_is_reported(tmp_path):
    _put(tmp_path, "egov-law", "laws.jsonl")
    deep = tmp_path / "egov-law/2026-01-02/sub/x"
    deep.parent.mkdir()
    deep.write_bytes(b"x")
    rows, refused = mod.plan(tmp_path)
    assert (len(rows), refused) == (1, ["egov-law/2026-01-02/sub/x"])


def test_a_folder_that_is_not_a_date_stops_the_import(tmp_path):
    """収集の実行の親を --lake に渡すと、取得日に実行IDが入ってしまう。"""
    folder = tmp_path / "egov-law/rs-2026-full"
    folder.mkdir(parents=True)
    (folder / "x.json").write_bytes(b"x")
    with pytest.raises(ValueError):
        mod.plan(tmp_path)


def _run(tmp_path: Path, source: str = "rs-system-api-details", run_id: str = "r1", complete: bool = True) -> Path:
    """収集器(jgkg.collection_runs)に作らせる。形を手で真似ない。"""
    run = CollectionRun(tmp_path, "rs-project-details", run_id, {"year": 2026})
    with run.locked():
        run.state["source_id"] = source
        run.store("detail-1", "https://example.test/1", b"old", "application/json")
        run.store("detail-1", "https://example.test/1", b"new", "application/json")
        run.store("detail-2", "https://example.test/2", b"new", "application/json")
        run.finish(complete)
    return run.directory


def test_a_collection_run_is_imported_with_its_own_record(tmp_path):
    folder = _run(tmp_path)
    rows, refused = mod.plan_run(folder)
    old, new, record = (hashlib.sha256(b).hexdigest() for b in (b"old", b"new", (folder / "run.json").read_bytes()))
    assert sorted((r["item"], r["requested_url"], r["blob"]) for r in rows) == sorted(
        [
            ("detail-1", "https://example.test/1", f"rs-system-api-details/{old}"),
            ("detail-1", "https://example.test/1", f"rs-system-api-details/{new}"),
            ("detail-2", "https://example.test/2", f"rs-system-api-details/{new}"),
            ("run.json", "不明", f"rs-system-api-details/{record}"),
        ]
    )
    assert {(r["run_id"], r["run_status"]) for r in rows} == {("r1", "complete")}
    today = json.loads((folder / "run.json").read_text(encoding="utf-8"))["snapshots"]["detail-2"]["fetched_at"][:10]
    [row] = [r for r in rows if r["item"] == "detail-2"]
    assert (row["fetched_on"], row["http_status"], row["byte_size"]) == (today, 200, 3)
    assert refused == []


def test_an_unfinished_run_keeps_its_status(tmp_path):
    rows, _ = mod.plan_run(_run(tmp_path, complete=False))
    assert {r["run_status"] for r in rows} == {"partial"}


def test_a_run_of_an_unknown_source_is_refused(tmp_path):
    assert mod.plan_run(_run(tmp_path, "no-such-source")) == ([], ["no-such-source/r1"])


def test_a_file_the_run_does_not_know_is_reported(tmp_path):
    folder = _run(tmp_path)
    (folder / "stray.json").write_bytes(b"x")
    assert mod.plan_run(folder)[1] == ["rs-system-api-details/r1/stray.json"]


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


class _Exists(Exception):
    pass


@pytest.fixture
def store(monkeypatch):
    """Azureの代わり。`{(コンテナ, 名前): 中身}`。`corrupt` に入れた中身は、壊れて届く。"""
    blobs: dict = {}
    corrupt: set = set()

    class Blob:
        def __init__(self, key):
            self.key = key

        def upload_blob(self, data, overwrite, metadata=None):
            if self.key in blobs and not overwrite:
                raise _Exists
            blobs[self.key] = b"?" if data in corrupt else data

        def download_blob(self):
            return types.SimpleNamespace(chunks=lambda: iter([blobs[self.key]]))

    class Service:
        def __init__(self, *a, **k):
            pass

        def get_container_client(self, container):
            return types.SimpleNamespace(
                get_container_properties=lambda: None,
                get_blob_client=lambda name: Blob((container, name)),
            )

        def get_blob_client(self, container, name):
            return Blob((container, name))

    for name, attrs in {
        "azure": {},
        "azure.core": {},
        "azure.core.exceptions": {"HttpResponseError": _Exists, "ResourceExistsError": _Exists},
        "azure.identity": {"AzureCliCredential": lambda **k: None},
        "azure.storage": {},
        "azure.storage.blob": {"BlobServiceClient": Service},
    }.items():
        module = types.ModuleType(name)
        vars(module).update(attrs)
        monkeypatch.setitem(sys.modules, name, module)
    return types.SimpleNamespace(blobs=blobs, corrupt=corrupt)


def _raw(store) -> dict:
    return {name: body for (container, name), body in store.blobs.items() if container == "raw"}


def _ledgers(store) -> list[list[dict]]:
    return [
        [json.loads(line) for line in body.decode("utf-8").splitlines()]
        for (container, _), body in store.blobs.items()
        if container == "ledger"
    ]


def test_nothing_is_sent_without_execute(tmp_path, store):
    _put(tmp_path, "egov-law", "laws.jsonl", b"abc")
    assert mod.main(["--account", "x", "--lake", str(tmp_path)]) == 0
    assert store.blobs == {}


def test_lake_and_run_are_sent_and_every_row_is_in_the_ledger(tmp_path, store):
    lake, runs = tmp_path / "lake", tmp_path / "runs"
    _put(lake, "egov-law", "laws.jsonl", b"abc")
    folder = _run(runs)
    record = (folder / "run.json").read_bytes()
    assert mod.main(["--account", "x", "--execute", "--lake", str(lake), "--run", str(folder)]) == 0
    raw = _raw(store)
    assert sorted(raw.values()) == sorted([b"abc", b"old", b"new", record])
    assert all(name.endswith("/" + hashlib.sha256(body).hexdigest()) for name, body in raw.items())
    [rows] = _ledgers(store)
    # 同じ中身の2つの詳細も、台帳では別の行に残る。
    assert sorted(r["item"] for r in rows) == ["detail-1", "detail-1", "detail-2", "laws.jsonl", "run.json"]
    assert {r["result"] for r in rows} == {"uploaded"}


def test_what_is_already_there_is_not_overwritten(tmp_path, store):
    _put(tmp_path, "egov-law", "laws.jsonl", b"abc")
    name = "egov-law/" + hashlib.sha256(b"abc").hexdigest()
    store.blobs["raw", name] = b"something else"
    with pytest.raises(ValueError, match="読み戻した中身が違う"):
        mod.main(["--account", "x", "--execute", "--lake", str(tmp_path)])
    assert _raw(store) == {name: b"something else"}
    assert _ledgers(store) == []


def test_a_broken_upload_stops_before_the_ledger(tmp_path, store):
    _put(tmp_path, "egov-law", "laws.jsonl", b"abc")
    store.corrupt.add(b"abc")
    with pytest.raises(ValueError, match="読み戻した中身が違う"):
        mod.main(["--account", "x", "--execute", "--lake", str(tmp_path)])
    assert _ledgers(store) == []


def test_a_file_that_changes_after_planning_is_never_sent(tmp_path, store, monkeypatch):
    """違う中身を、前の中身の名前で置いてしまうと、上書きしないので直せない。"""
    _put(tmp_path, "egov-law", "laws.jsonl", b"abc")
    plan = mod.plan

    def then_change(lake):
        found = plan(lake)
        (tmp_path / "egov-law/2026-01-02/laws.jsonl").write_bytes(b"changed")
        return found

    monkeypatch.setattr(mod, "plan", then_change)
    with pytest.raises(ValueError, match="計画の後に中身が変わった"):
        mod.main(["--account", "x", "--execute", "--lake", str(tmp_path)])
    assert store.blobs == {}


def test_a_folder_with_nothing_in_it_stops_the_import(tmp_path, store):
    good = tmp_path / "good"
    _put(good, "egov-law", "laws.jsonl")
    argv = ["--account", "x", "--execute", "--lake", str(good), "--lake", str(tmp_path / "typo")]
    assert mod.main(argv) == 1
    assert store.blobs == {}


def test_refused_files_make_the_exit_code_nonzero(tmp_path, store, capsys):
    _put(tmp_path, "egov-law", "laws.jsonl", b"abc")
    _put(tmp_path, "no-such-source", "a.pdf")
    assert mod.main(["--account", "x", "--execute", "--lake", str(tmp_path)]) == 1
    assert list(_raw(store).values()) == [b"abc"]
    assert "断る no-such-source/2026-01-02/a.pdf" in capsys.readouterr().out


def test_a_file_too_big_to_send_at_once_is_refused_before_sending(tmp_path, store, monkeypatch, capsys):
    _put(tmp_path, "egov-law", "big", b"12345")
    _put(tmp_path, "egov-law", "small", b"1")
    monkeypatch.setattr(mod, "MAX_BYTES", 3)
    assert mod.main(["--account", "a", "--lake", str(tmp_path), "--execute"]) == 1
    assert len(_raw(store)) == 1
    assert len(_ledgers(store)) == 1
