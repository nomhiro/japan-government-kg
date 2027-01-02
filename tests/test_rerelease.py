"""公開済みの版から、支払先の名前を外した版を作り直す(裁定B128)。名前はすべて作り物。"""
import json
from pathlib import Path

import pytest
from test_pipeline import DAY, WOLFSTYLE_BANGOU, _rs_row_for, _save_rs_snapshot
from test_pipeline import houjin_with_a_company as houjin_with_a_company  # noqa: PLC0414
from test_pipeline import tmp_env as tmp_env  # noqa: PLC0414

from jgkg import build, payee_names, pipeline, rerelease


@pytest.fixture
def old_release(houjin_with_a_company, tmp_path, monkeypatch) -> Path:
    """名前を外す処理が無かった頃の版。"""
    _save_rs_snapshot(DAY, {
        "project_summary": [
            _rs_row_for("project_summary", {
                "project_id": "1", "fiscal_year": "2025", "project_name": "テスト事業1",
                "ministry_name": "厚生労働省",
            }),
        ],
        "budget_summary": [],
        "policy_measure_laws_and_regulations": [],
        "payee_payment_information": [
            _rs_row_for("payee_payment_information", {
                "project_id": "1", "recipient_name": name,
                "recipient_houjin_bangou": number, "expenditure_amount": "300",
                "recipient_other_flag": "FALSE",
            })
            for name, number in (
                ("見本　太郎", "9999999999999"),
                ("見本協会", "9999999999999"),
                ("株式会社ウルフスタイル", WOLFSTYLE_BANGOU),
            )
        ],
    })
    out = tmp_path / "old"
    with monkeypatch.context() as m:
        m.setattr(payee_names, "withhold", lambda path, **_: None)
        report = pipeline.run(
            {"houjin-bangou": DAY, "rs-system": DAY}, out, include_all_corporations=True,
            corporations_scope="payees",
        )
    (out / "tdb2.tar.gz").write_bytes(b"x")
    build.write_manifest(
        build.build_manifest(
            nquads=out / "kg.nq", tarball=out / "tdb2.tar.gz", jena_version="6.2.0",
            release="old", created_on="2026-08-01", sources=report.sources, graphs=report.graphs,
            tdb2_expanded_bytes=1, git_commit="a" * 40, git_dirty=False,
        ),
        out / build.MANIFEST_NAME,
    )
    assert "太郎" in (out / "kg.nq").read_text(encoding="utf-8")
    return out


def test_the_new_release_has_no_name_and_keeps_everything_else(old_release, tmp_path):
    new = tmp_path / "new"
    rerelease.rerelease(old_release, new)
    before = (old_release / "kg.nq").read_text(encoding="utf-8").splitlines()
    after = (new / "kg.nq").read_text(encoding="utf-8").splitlines()
    assert "太郎" not in "".join(after)
    assert "見本協会" in "".join(after)
    assert len(before) == len(after)
    report = json.loads((new / pipeline.REPORT_NAME).read_text(encoding="utf-8"))
    old = build.read_manifest(old_release / build.MANIFEST_NAME)
    assert report["release"] == "new"
    assert (report["sources"], report["graphs"]) == (old.sources, old.graphs)


def test_a_requested_name_is_withheld(old_release, tmp_path, monkeypatch):
    (tmp_path / "names.txt").write_text("見本協会", encoding="utf-8")
    monkeypatch.setenv("JGKG_WITHHELD_NAMES_FILE", str(tmp_path / "names.txt"))
    rerelease.rerelease(old_release, tmp_path / "new")
    assert "見本協会" not in (tmp_path / "new" / "kg.nq").read_text(encoding="utf-8")


def test_a_release_that_does_not_match_its_manifest_is_rejected(old_release, tmp_path):
    with (old_release / "kg.nq").open("a", encoding="utf-8") as f:
        f.write("\n")
    with pytest.raises(ValueError, match="一致しない"):
        rerelease.rerelease(old_release, tmp_path / "new")


def test_the_original_is_not_overwritten(old_release):
    before = (old_release / "kg.nq").read_bytes()
    with pytest.raises(ValueError, match="同じ場所"):
        rerelease.rerelease(old_release, old_release)
    assert (old_release / "kg.nq").read_bytes() == before


def test_a_result_that_breaks_the_schema_is_rejected(old_release, tmp_path, monkeypatch):
    def broken(path, out=None):
        lines = path.read_text(encoding="utf-8").splitlines()
        kept = [x for x in lines if not ("budget/2025/1/0>" in x and "#project>" in x)]
        (out or path).write_text("\n".join(kept) + "\n", encoding="utf-8")

    monkeypatch.setattr(payee_names, "withhold", broken)
    with pytest.raises(ValueError, match="SHACL"):
        rerelease.rerelease(old_release, tmp_path / "new")
