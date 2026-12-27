"""B-1: KGを配布可能にする(公開の仕組み)。

`scripts/publish-release.sh` / `python -m jgkg.publish` の実体をテストする。
GitHub Actions のワークフローを作らない理由は `scripts/publish-release.sh` の
コメントに書く(このテストの対象外)。
"""
import gzip
import hashlib
import json
import subprocess

import pytest

from jgkg import build, publish, sources


def _make_release_dir(tmp_path, name="2026-08-01", nquads_text=None, sources_map=None, graphs=None,
                       git_commit="a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2", git_dirty=False,
                       created_on="2026-08-01"):
    """kg.nq・tdb2.tar.gz・manifest.json を持つ、本物と同じ形の release_dir を作る。

    `tests/test_build.py` の既存の作り方(`build.build_manifest`→
    `build.write_manifest`)をそのまま使う——manifestの構築ロジック自体を
    ここで再実装しない。
    """
    release_dir = tmp_path / name
    release_dir.mkdir()
    if nquads_text is None:
        nquads_text = (
            "<https://jgkg.norr-tech.com/id/law/1> "
            "<https://jgkg.norr-tech.com/def/law#jurisdiction> "
            "<https://jgkg.norr-tech.com/id/org/1> "
            "<https://jgkg.norr-tech.com/graph/egov-law/2026-08-01> .\n"
        )
    (release_dir / "kg.nq").write_text(nquads_text, encoding="utf-8")
    tarball_path = release_dir / publish.TARBALL_NAME
    tarball_path.write_bytes(b"fake tdb2 tarball content")

    m = build.build_manifest(
        nquads=release_dir / "kg.nq",
        tarball=tarball_path,
        jena_version="6.2.0",
        release=name,
        created_on=created_on,
        sources=sources_map or {"egov-law": "2026-08-01", "houjin-bangou": "2026-08-01"},
        graphs=graphs if graphs is not None else [f"https://jgkg.norr-tech.com/graph/egov-law/{name}"],
        tdb2_expanded_bytes=1234,
        git_commit=git_commit,
        git_dirty=git_dirty,
    )
    build.write_manifest(m, release_dir / build.MANIFEST_NAME)
    return release_dir, m


# =============================================================================
# verify_release_assets: 公開前検査(本体)
# =============================================================================


def test_verify_release_assets_rejects_a_release_that_still_has_withheld_names(tmp_path):
    """裁定B128: 団体と確かめられない支払先名(作り物)が残る版は公開できないこと。"""
    base = "https://jgkg.norr-tech.com"
    s, g = f"<{base}/id/budget/2025/1/1>", f"<{base}/graph/rs-system/2026-08-01>"
    text = (
        f"{s} <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> <{base}/def/budget#Expenditure> {g} .\n"
        f'{s} <http://www.w3.org/2004/02/skos/core#prefLabel> "見本太郎"@ja {g} .\n'
    )
    release_dir, _m = _make_release_dir(tmp_path, nquads_text=text)
    with pytest.raises(ValueError, match="B128") as e:
        publish.verify_release_assets(release_dir)
    assert "太郎" not in str(e.value)


def test_verify_release_assets_passes_for_a_genuine_release(tmp_path):
    """壊れていない release_dir は例外なく通ること(壊し確認の陽性対照)。"""
    release_dir, m = _make_release_dir(tmp_path)
    result = publish.verify_release_assets(release_dir)
    assert result.release == m.release


def test_verify_release_assets_rejects_tarball_sha256_mismatch(tmp_path):
    """manifestのsha256(tarball)と実物が食い違うと拒否されること。

    何があれば落ちるか: `--out-dir`にコミット後もtarballが転送・保管中に
    壊れる(B26と同じ懸念)。manifestを信じて配布すると、壊れたtarballを
    正しいものとして配ってしまう。
    """
    release_dir, _m = _make_release_dir(tmp_path)
    manifest_path = release_dir / build.MANIFEST_NAME
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    data["sha256"] = "0" * 64  # 実物と食い違う値に書き換える
    manifest_path.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(ValueError, match="sha256"):
        publish.verify_release_assets(release_dir)


def test_verify_release_assets_rejects_nquads_sha256_mismatch(tmp_path):
    """manifestのnquads_sha256(kg.nq)と実物が食い違うと拒否されること。"""
    release_dir, _m = _make_release_dir(tmp_path)
    # kg.nq をmanifest構築後に書き換える(保管中の破損を模す)
    (release_dir / "kg.nq").write_text("破損した内容\n", encoding="utf-8")

    with pytest.raises(ValueError, match="nquads_sha256|kg\\.nq"):
        publish.verify_release_assets(release_dir)


def test_verify_release_assets_rejects_a_manifest_without_nquads_sha256(tmp_path):
    """旧形式(nquads_sha256欄が無い)manifestは、kg.nqの完全性を照合できないので拒否すること。

    `nquads_sha256 is None` を「照合をスキップして通す」にはしない——
    「既定は止まる側」(このプロジェクトの繰り返しの作法)。
    """
    release_dir, _m = _make_release_dir(tmp_path)
    manifest_path = release_dir / build.MANIFEST_NAME
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    del data["nquads_sha256"]
    data["manifest_version"] = 2
    manifest_path.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(ValueError, match="nquads_sha256"):
        publish.verify_release_assets(release_dir)


def test_verify_release_assets_rejects_when_release_name_does_not_match_directory(tmp_path):
    """manifest.releaseとディレクトリのbasenameが食い違うと拒否されること(Ruling B31)。"""
    release_dir, _m = _make_release_dir(tmp_path, name="2026-08-01")
    manifest_path = release_dir / build.MANIFEST_NAME
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    data["release"] = "2026-08-02"  # ディレクトリ名と食い違わせる
    manifest_path.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(ValueError, match="release"):
        publish.verify_release_assets(release_dir)


@pytest.mark.parametrize("missing_name", ["manifest.json", "tdb2.tar.gz", "kg.nq"])
def test_verify_release_assets_rejects_a_missing_asset(tmp_path, missing_name):
    """3資産(manifest.json / tdb2.tar.gz / kg.nq)のどれが欠けても拒否されること。

    パラメータ化した3件すべてを実際に検査する(空虚な検査にしない —
    「そもそもファイルが1つも無いディレクトリ」だけを試して終わりにしない)。
    """
    release_dir, _m = _make_release_dir(tmp_path)
    (release_dir / missing_name).unlink()

    with pytest.raises(FileNotFoundError):
        publish.verify_release_assets(release_dir)


def test_verify_release_assets_rejects_a_non_date_created_on(tmp_path):
    """`created_on`が日付でない(観察O8)manifestは公開前検査でも拒否すること。

    **これは指示されていない拡張**: team-lead裁定はgit_commit/git_dirtyを
    公開ゲートの対象として明示したが、`created_on`の日付形状はここでは
    明示されていない。ただし、`build_manifest()`側だけで検証すると、
    **観察O8の修正が入る前にビルドされた(git_commit/git_dirtyは正しい)
    manifestがそのまま公開ゲートを素通りしてしまう**——実際に
    `2026-08-26-manifest-v6`がこの状態だった(git_commit有り・
    git_dirty=false・manifest_version=6だが、`created_on`は
    `"2026-08-26-manifest-v6"`のまま)。「性質で判定する」「採用した
    要件の執行」というteam-lead裁定の原則をそのまま適用した。

    **上書き用の許可フラグは用意しない**(`--allow-dirty`とは違う扱い)。
    汚れた作業ツリーには「承知の上で公開する」という正当な意図があり得る
    が、非日付の`created_on`を公開したい正当な理由は無い——直し方は
    「現行コードで全再構築する」の一つしかない。
    """
    # release名はteam-leadが実際に見つけた欠陥のディレクトリと同じ形
    # (非日付のサフィックス付き)にする——既定の"2026-08-01"は偶然にも
    # 日付として妥当な文字列なので、それをcreated_onへ流用しても
    # このテストは空虚に成立してしまう(実際に検証してこの落とし穴に気づいた)
    release_dir, _m = _make_release_dir(tmp_path, name="2026-08-26-manifest-v6")
    manifest_path = release_dir / build.MANIFEST_NAME
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    data["created_on"] = data["release"]  # 実際に検出された欠陥の形そのもの
    manifest_path.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(ValueError, match="created_on"):
        publish.verify_release_assets(release_dir)


def test_verify_release_assets_rejects_a_release_with_no_git_commit(tmp_path):
    """`git_commit`が無い(旧形式。manifest_version<6)manifestは拒否すること。

    team-lead裁定: 「配布物をダウンロードした人が、それを作ったコードを
    特定できる」ことを公開の要件として採用したため、それを満たせない
    リリースは公開できない。**版番号(manifest_version)ではなく、
    `git_commit`という性質そのもので判定する**——旧形式(v5以前)は
    この欄を持たないため、版番号を明示的に見なくても自然に弾かれる。
    """
    release_dir, _m = _make_release_dir(tmp_path)
    manifest_path = release_dir / build.MANIFEST_NAME
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    del data["git_commit"]
    del data["git_dirty"]
    data["manifest_version"] = 5
    manifest_path.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(ValueError, match="git_commit"):
        publish.verify_release_assets(release_dir)


def test_verify_release_assets_rejects_a_dirty_build_by_default(tmp_path):
    """`git_dirty=true`のリリースは既定では拒否されること(team-lead裁定)。

    汚れた作業ツリーからのビルドは、コミットSHAだけでは完全な説明に
    ならない(コミットに無い変更が混ざっているかもしれない)。公開する
    なら`allow_dirty=True`という明示の意図表明を要求する
    (`--allow-overwrite`と同じ作法)。
    """
    release_dir, _m = _make_release_dir(tmp_path, git_dirty=True)

    with pytest.raises(ValueError, match="dirty|汚れ"):
        publish.verify_release_assets(release_dir)


def test_verify_release_assets_accepts_a_dirty_build_when_explicitly_allowed(tmp_path):
    """`allow_dirty=True`を明示すれば、`git_dirty=true`のリリースも通ること。

    (空虚でないことの確認は上のテストと対で成立する: 既定では拒否され、
    明示すれば通る——両方向を見て初めて`allow_dirty`が実際に効いている
    ことが分かる。)
    """
    release_dir, _m = _make_release_dir(tmp_path, git_dirty=True)
    result = publish.verify_release_assets(release_dir, allow_dirty=True)
    assert result.git_dirty is True


# =============================================================================
# make_kg_nq_gz: kg.nq.gz の作成(元のkg.nqは消さない)
# =============================================================================


def test_make_kg_nq_gz_creates_a_valid_gzip_without_deleting_the_original(tmp_path):
    release_dir, m = _make_release_dir(tmp_path)
    original_bytes = (release_dir / "kg.nq").read_bytes()

    gz_path, gz_sha256, gz_size = publish.make_kg_nq_gz(release_dir, m)

    assert gz_path.exists()
    assert (release_dir / "kg.nq").exists(), "元のkg.nqを消してはならない"
    assert (release_dir / "kg.nq").read_bytes() == original_bytes, "元のkg.nqの内容も変えてはならない"
    with gzip.open(gz_path, "rb") as f:
        assert f.read() == original_bytes, "kg.nq.gzを展開するとkg.nqと同じ内容に戻ること"
    assert gz_sha256 == hashlib.sha256(gz_path.read_bytes()).hexdigest()
    assert gz_size == gz_path.stat().st_size


def test_make_kg_nq_gz_is_idempotent_when_rerun_against_unchanged_kg_nq(tmp_path):
    """2回目の呼び出しは既存のkg.nq.gzを壊さずに再利用すること(B31と同じ「既定は止まる側」)。"""
    release_dir, m = _make_release_dir(tmp_path)
    first_path, first_sha256, _size = publish.make_kg_nq_gz(release_dir, m)
    first_mtime = first_path.stat().st_mtime_ns

    second_path, second_sha256, _size2 = publish.make_kg_nq_gz(release_dir, m)

    assert second_path == first_path
    assert second_sha256 == first_sha256
    assert second_path.stat().st_mtime_ns == first_mtime, "再利用ではなく再生成すると更新時刻が変わるはず"


def test_make_kg_nq_gz_rejects_a_stale_gz_that_no_longer_matches_kg_nq(tmp_path):
    """既存のkg.nq.gzが今のkg.nqと食い違う(古い)場合は、黒く上書きせず拒否すること。

    何があれば落ちるか: 古いkg.nq.gzを「あるので再利用してよい」と黙って
    使い続けると、更新されたkg.nqと食い違う古いgzを配ってしまう。
    """
    release_dir, m = _make_release_dir(tmp_path)
    publish.make_kg_nq_gz(release_dir, m)  # 最初の(正しい)kg.nq.gzを作る

    # kg.nq.gz だけを、今のkg.nqとは無関係な内容で上書きする(古いgzの模擬)
    with gzip.open(release_dir / publish.KG_NQ_GZ_NAME, "wb") as f:
        f.write(b"stale content unrelated to kg.nq")

    with pytest.raises(ValueError, match="kg\\.nq\\.gz"):
        publish.make_kg_nq_gz(release_dir, m)


# =============================================================================
# render_release_notes: 手書き禁止(sources.py・manifestからの導出)
# =============================================================================


def test_release_notes_are_derived_from_the_manifest_not_hardcoded(tmp_path):
    """トリプル数・グラフ一覧・ソース日付がmanifestの値そのものであること。

    空虚にしない: 別の(違う)manifestに対して呼び、出力される数値が
    追従して変わることまで確認する——固定テンプレートに偶然一致しただけの
    検査にしない。
    """
    release_dir, m = _make_release_dir(
        tmp_path, name="2026-08-01",
        sources_map={"egov-law": "2026-08-01"},
    )
    gz_path, gz_sha256, gz_size = publish.make_kg_nq_gz(release_dir, m)
    notes = publish.render_release_notes(release_dir, m, gz_path, gz_sha256, gz_size)

    assert str(m.triple_count) in notes
    assert "https://jgkg.norr-tech.com/graph/egov-law/2026-08-01" in notes
    assert "2026-08-01" in notes
    assert gz_sha256 in notes
    assert m.sha256 in notes, "tdb2.tar.gzのsha256(manifest記録値)も載ること"

    # 別のmanifest(トリプル数・グラフが違う)に対しては出力も追従して変わる
    release_dir_2, m2 = _make_release_dir(
        tmp_path, name="2026-08-02",
        nquads_text=(
            "<https://jgkg.norr-tech.com/id/law/1> "
            "<https://jgkg.norr-tech.com/def/law#jurisdiction> "
            "<https://jgkg.norr-tech.com/id/org/1> "
            "<https://jgkg.norr-tech.com/graph/egov-law/2026-08-02> .\n"
            "<https://jgkg.norr-tech.com/id/law/2> "
            "<https://jgkg.norr-tech.com/def/law#jurisdiction> "
            "<https://jgkg.norr-tech.com/id/org/2> "
            "<https://jgkg.norr-tech.com/graph/egov-law/2026-08-02> .\n"
        ),
        sources_map={"egov-law": "2026-08-02"},
    )
    gz_path_2, gz_sha256_2, gz_size_2 = publish.make_kg_nq_gz(release_dir_2, m2)
    notes_2 = publish.render_release_notes(release_dir_2, m2, gz_path_2, gz_sha256_2, gz_size_2)

    assert str(m2.triple_count) in notes_2
    assert str(m.triple_count) != str(m2.triple_count), "この検査自体が別の値を比較できているか(前提)"
    assert "2026-08-02" in notes_2
    assert "2026-08-01" not in notes_2, "前のリリースの取得日を引き続き主張してはならない"


def test_release_notes_license_text_is_derived_from_sources_py(tmp_path, monkeypatch):
    """出典表示・ライセンスが `sources.py` から導出されていること(直書き禁止)。

    このプロジェクトで6件目になる「導出すべき値を手書きする」型への対処。
    `sources.SOURCES` を偽の値で置き換え、(a) 偽の値が出力に現れること、
    (b) 元の(本物の)ライセンス文字列が出力から消えていること、の両方向を
    確認する——片方向だけでは「たまたま両方の文字列を含むテンプレート」を
    見逃す(空虚な検査にしない)。
    """
    release_dir, m = _make_release_dir(
        tmp_path, sources_map={"egov-law": "2026-08-01"},
    )
    gz_path, gz_sha256, gz_size = publish.make_kg_nq_gz(release_dir, m)

    real_license = sources.get_source("egov-law").license
    fake_source = sources.Source(
        id="egov-law",
        name="架空のテスト用ソース名PLACEHOLDER",
        url="https://example.test/fake-source",
        license="架空のテスト用ライセンスXYZ123",
        license_url="https://example.test/fake-license",
        frequency="monthly",
        access="api",
    )
    monkeypatch.setitem(sources.SOURCES, "egov-law", fake_source)

    notes = publish.render_release_notes(release_dir, m, gz_path, gz_sha256, gz_size)

    assert "架空のテスト用ライセンスXYZ123" in notes, "sources.SOURCESを書き換えた値が出力に反映されるべき"
    assert "架空のテスト用ソース名PLACEHOLDER" in notes
    assert real_license not in notes, "元のライセンス文字列がテンプレートに直書きされていれば残ってしまう"


def test_release_notes_citation_is_derived_from_sources_py(tmp_path, monkeypatch):
    """出典の記載例(`citation`)も`sources.py`から導出されていること(直書き禁止)。

    ライセンス文字列の検査(上のテスト)と同じ「両方向」確認:
    偽の`citation`が出力に現れ、元の(本物の)`citation`が消えていること。
    """
    release_dir, m = _make_release_dir(
        tmp_path, sources_map={"egov-law": "2026-08-01"},
    )
    gz_path, gz_sha256, gz_size = publish.make_kg_nq_gz(release_dir, m)

    real_citation = sources.get_source("egov-law").citation
    fake_source = sources.Source(
        id="egov-law",
        name="架空のテスト用ソース名",
        url="https://example.test/fake-source",
        license="架空のテスト用ライセンス",
        license_url="https://example.test/fake-license",
        frequency="monthly",
        access="api",
        citation="架空のテスト用出典記載例QWERTY789",
    )
    monkeypatch.setitem(sources.SOURCES, "egov-law", fake_source)

    notes = publish.render_release_notes(release_dir, m, gz_path, gz_sha256, gz_size)

    assert "架空のテスト用出典記載例QWERTY789" in notes
    assert real_citation not in notes, "元の出典記載例がテンプレートに直書きされていれば残ってしまう"


def test_release_notes_include_editing_disclosure_and_processor_identity(tmp_path):
    """PDL1.0が要求する「編集・加工を行ったこと及びその主体」の記載があること。

    出典表示だけでは足りない(PDL1.0原文: 「編集・加工等して利用する場合は、
    上記出典とは別に、編集・加工等を行ったことを記載してください」)。
    このKGは解析・正規化・RDF化という編集・加工そのものなので、この開示が
    必須になる。
    """
    release_dir, m = _make_release_dir(tmp_path)
    gz_path, gz_sha256, gz_size = publish.make_kg_nq_gz(release_dir, m)
    notes = publish.render_release_notes(release_dir, m, gz_path, gz_sha256, gz_size)

    assert "編集" in notes and "加工" in notes
    assert "japan-government-kg" in notes.lower(), "加工の主体(このプロジェクト自身)を名指しすること"


def test_release_notes_include_third_party_rights_caveat(tmp_path):
    """PDL1.0の第三者権利の注意と、RS自身の「法人番号列・根拠法令名列は提供元の条件に従う」旨があること。

    **空虚にしない注意**: 冒頭の定型文(「日本国政府が公開するデータを
    第三者が構造化したものであり」)にも偶然「第三者」という文字列が
    含まれるため、`"第三者" in notes` だけでは常に真になり空虚な検査になる
    (実際に確認して気づいた)。PDL1.0原文の第三者条項に特有の言い回し
    (「著作権その他の権利」)で検査する。
    """
    release_dir, m = _make_release_dir(tmp_path)
    gz_path, gz_sha256, gz_size = publish.make_kg_nq_gz(release_dir, m)
    notes = publish.render_release_notes(release_dir, m, gz_path, gz_sha256, gz_size)

    assert "著作権その他の権利" in notes
    assert "法人番号" in notes and "根拠法令" in notes, "RS自身の列単位の注意も載ること"


def test_release_notes_do_not_claim_to_relicense_the_underlying_government_data(tmp_path):
    """成果物全体を無条件にCC BY 4.0と主張しないこと(元データの再ライセンスは出来ない)。

    何が問題になりうるか: 「この成果物はCC BY 4.0です」だけを書くと、政府が
    公開した元データ自体を私たちがCC BY 4.0へ再ライセンスしたかのように
    読める。元データは各出典元のPDL1.0に基づき、それを私たちが変える権限は
    無い。
    """
    release_dir, m = _make_release_dir(tmp_path)
    gz_path, gz_sha256, gz_size = publish.make_kg_nq_gz(release_dir, m)
    notes = publish.render_release_notes(release_dir, m, gz_path, gz_sha256, gz_size)

    assert "CC BY 4.0" in notes
    assert "再ライセンス" in notes, "元データの再ライセンスはできないことを明記すること"
    assert "公共データ利用規約" in notes or "PDL1.0" in notes


def test_release_notes_labels_ministry_codes_as_recorded_on_not_fetched_on(tmp_path):
    """`local_path`を持つソース(ministry-codes)は「記録日」、それ以外は「取得日」と表示すること。

    `schema/competency-questions.md`のCQ10の答え(houjin-bangou/egov-law/
    rs-system=取得日、ministry-codes=記録日)と同じ区別を、文字列比較
    ("ministry-codes"という名前の一致)ではなく`local_path is not None`という
    構造的な条件で行う(`fetch.py`・A-4で修正した`pipeline.py`と同じ判定条件)。
    """
    release_dir, m = _make_release_dir(
        tmp_path,
        sources_map={"egov-law": "2026-08-01", "ministry-codes": "2026-08-01"},
    )
    gz_path, gz_sha256, gz_size = publish.make_kg_nq_gz(release_dir, m)
    notes = publish.render_release_notes(release_dir, m, gz_path, gz_sha256, gz_size)

    assert "記録日" in notes
    assert "取得日" in notes


def test_release_notes_include_the_git_commit_that_built_it(tmp_path):
    """B-2裁定: manifestのgit_commitがそのままリリースノートに載ること。

    「manifestから導出する」というこのモジュールの作法どおり、手書きの
    固定文字列ではないことを両方向で確認する——コミットAで作ったリリースの
    ノートにはAが載ってBは載らず、逆も成り立つ(片方向だけの確認では
    「AとBを両方書いた定型文」を検出できない)。
    """
    commit_a = "a" * 40
    commit_b = "b" * 40
    release_dir_a, m_a = _make_release_dir(tmp_path, name="2026-08-01", git_commit=commit_a)
    gz_path_a, gz_sha256_a, gz_size_a = publish.make_kg_nq_gz(release_dir_a, m_a)
    notes_a = publish.render_release_notes(release_dir_a, m_a, gz_path_a, gz_sha256_a, gz_size_a)

    release_dir_b, m_b = _make_release_dir(tmp_path, name="2026-08-02", git_commit=commit_b)
    gz_path_b, gz_sha256_b, gz_size_b = publish.make_kg_nq_gz(release_dir_b, m_b)
    notes_b = publish.render_release_notes(release_dir_b, m_b, gz_path_b, gz_sha256_b, gz_size_b)

    assert commit_a in notes_a
    assert commit_b not in notes_a
    assert commit_b in notes_b
    assert commit_a not in notes_b


def test_release_notes_flag_a_dirty_build(tmp_path):
    """作業ツリーが汚れた状態でビルドされたリリースには、その旨の注意が載ること。

    **空虚でないことの確認**: クリーンなビルドのノートにはこの注意文が
    出ないことも確認する(常に出る定型文だと、汚れの有無を実際には見ていない
    テストになってしまう)。
    """
    release_dir_dirty, m_dirty = _make_release_dir(tmp_path, name="2026-08-01", git_dirty=True)
    gz_path, gz_sha256, gz_size = publish.make_kg_nq_gz(release_dir_dirty, m_dirty)
    notes_dirty = publish.render_release_notes(release_dir_dirty, m_dirty, gz_path, gz_sha256, gz_size)

    release_dir_clean, m_clean = _make_release_dir(tmp_path, name="2026-08-02", git_dirty=False)
    gz_path_c, gz_sha256_c, gz_size_c = publish.make_kg_nq_gz(release_dir_clean, m_clean)
    notes_clean = publish.render_release_notes(release_dir_clean, m_clean, gz_path_c, gz_sha256_c, gz_size_c)

    assert "未コミットの変更" in notes_dirty
    assert "未コミットの変更" not in notes_clean


def test_release_notes_disclose_missing_git_commit_for_old_manifests(tmp_path):
    """`git_commit`欄が無い旧形式(manifest_version<6)のmanifestでも、リリース
    ノート生成が落ちず、「記録が無い」ことを明示すること。

    B-1裁定(旧形式は公開を拒否する)とは別に、リリースノート生成自体は
    `verify_release_assets`より前の層で呼ばれるため、Noneをここで
    落ちずに処理できる必要がある——ただし黙って欄を消すのではなく、
    「このリリースにはコミット情報が無い」と明示する(quarantined_sources
    等と同じ「未解決を無かったことにしない」作法)。
    """
    release_dir = tmp_path / "2026-08-01"
    release_dir.mkdir()
    (release_dir / "kg.nq").write_text("", encoding="utf-8")
    tarball_path = release_dir / publish.TARBALL_NAME
    tarball_path.write_bytes(b"x")
    manifest_path = release_dir / build.MANIFEST_NAME
    manifest_path.write_text(
        json.dumps({
            "release": "2026-08-01",
            "created_on": "2026-08-01",
            "jena_version": "6.2.0",
            "sha256": hashlib.sha256(b"x").hexdigest(),
            "byte_size": 1,
            "triple_count": 0,
            "nquads_sha256": hashlib.sha256(b"").hexdigest(),
            "tdb2_expanded_bytes": 1,
            "graphs": [],
            "sources": {},
            "manifest_version": 5,
        }),
        encoding="utf-8",
    )
    m = build.read_manifest(manifest_path)
    assert m.git_commit is None, "この検査自体の前提(旧形式の読込)を確認する"

    gz_path, gz_sha256, gz_size = publish.make_kg_nq_gz(release_dir, m)
    notes = publish.render_release_notes(release_dir, m, gz_path, gz_sha256, gz_size)
    assert "記録なし" in notes


# =============================================================================
# CLI(main): dry-run既定・--publish・ghの認証状態
# =============================================================================


def test_cli_dry_run_never_calls_gh(tmp_path, monkeypatch, capsys):
    """`--publish`を渡さない既定の呼び出しでは、gh関連の関数が一切呼ばれないこと。

    壊し確認3件の1つ。gh呼び出し関数をスタブにして「呼ばれたら失敗する」形にし、
    それでもdry-runが正常終了することを確認する。
    """
    release_dir, _m = _make_release_dir(tmp_path)

    def _must_not_be_called(*args, **kwargs):
        pytest.fail("dry-run(--publish無し)でgh関連の関数が呼ばれた")

    monkeypatch.setattr(publish, "_gh_auth_status", _must_not_be_called)
    monkeypatch.setattr(publish, "_gh_release_create", _must_not_be_called)

    assert publish.main([str(release_dir)]) == 0
    out = capsys.readouterr().out
    assert "dry-run" in out
    assert (release_dir / publish.KG_NQ_GZ_NAME).exists(), "dry-runでも配布物の用意(kg.nq.gz作成)は行うこと"


def test_cli_publish_flag_does_call_gh(tmp_path, monkeypatch):
    """`--publish`を渡すと、実際にgh関連の関数が(スタブ経由で)呼ばれること。

    上のdry-runテストが「そもそもどんな入力でも呼ばれない」という空虚な
    検査になっていないことの陽性対照——このテストが無いと、
    `_gh_release_create`を呼ぶコードパス自体が存在しなくても上のテストは通る。
    """
    release_dir, m = _make_release_dir(tmp_path)
    calls = []

    def _fake_auth_status():
        return subprocess.CompletedProcess(args=["gh", "auth", "status"], returncode=0, stdout="Logged in", stderr="")

    def _fake_release_create(release, notes_path, assets, target_commit):
        calls.append((release, notes_path, tuple(assets), target_commit))
        return subprocess.CompletedProcess(args=["gh", "release", "create"], returncode=0, stdout="https://github.com/x/y/releases/tag/z", stderr="")

    monkeypatch.setattr(publish, "_gh_auth_status", _fake_auth_status)
    monkeypatch.setattr(publish, "_gh_release_create", _fake_release_create)

    assert publish.main([str(release_dir), "--publish"]) == 0
    assert len(calls) == 1, "gh release create相当の関数がちょうど1回呼ばれるべき"
    called_release, called_notes_path, called_assets, called_target = calls[0]
    assert called_release == m.release
    assert called_notes_path.exists()
    called_names = {p.name for p in called_assets}
    assert called_names == {publish.KG_NQ_GZ_NAME, publish.TARBALL_NAME, build.MANIFEST_NAME}, (
        "公開する資産は3つ(kg.nq.gz / tdb2.tar.gz / manifest.json)であるべき"
        "(リリースノート自体は本文であって資産ではない)"
    )
    assert called_target == m.git_commit, (
        "気になる点6(B-1報告)の手当て: --targetにmanifestのgit_commitを"
        "渡すことで、タグが「それを作ったまさにそのコミット」を指すように"
        "する(--target未指定だと公開時点のリモートデフォルトブランチHEAD"
        "を指すだけで、後から動かされると手がかりを失う)"
    )


def test_cli_publish_is_rejected_without_gh_authentication(tmp_path, monkeypatch):
    """`gh auth status`が失敗を返したら、`gh release create`を試みずに拒否すること。

    `gh`の実際のstderrを検査の材料にする(「未認証」と決めつけない——
    ネットワーク不通・ホスト未設定でも`gh auth status`は非0を返すため)。
    """
    release_dir, _m = _make_release_dir(tmp_path)
    create_calls = []

    def _fake_auth_status_unauthenticated():
        return subprocess.CompletedProcess(
            args=["gh", "auth", "status"], returncode=1, stdout="",
            stderr="You are not logged into any GitHub hosts. Run gh auth login to authenticate.",
        )

    def _fake_release_create(release, notes_path, assets, target_commit):
        create_calls.append((release, notes_path, assets, target_commit))
        raise AssertionError("認証未了なのに gh release create が呼ばれた")

    monkeypatch.setattr(publish, "_gh_auth_status", _fake_auth_status_unauthenticated)
    monkeypatch.setattr(publish, "_gh_release_create", _fake_release_create)

    with pytest.raises(RuntimeError, match="gh auth login"):
        publish.main([str(release_dir), "--publish"])
    assert create_calls == [], "認証確認より前にgh release createが呼ばれてはならない"


def test_cli_publish_is_rejected_before_touching_gh_when_assets_are_broken(tmp_path, monkeypatch):
    """資産が壊れている場合、`--publish`付きでもgh関連の関数に一切到達しないこと。

    壊し確認3件のもう1つ(sha256不一致)。検査の順序(資産検査が最初)を固定する。
    """
    release_dir, _m = _make_release_dir(tmp_path)
    manifest_path = release_dir / build.MANIFEST_NAME
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    data["sha256"] = "0" * 64
    manifest_path.write_text(json.dumps(data), encoding="utf-8")

    def _must_not_be_called(*args, **kwargs):
        pytest.fail("資産が壊れているのにgh関連の関数に到達した")

    monkeypatch.setattr(publish, "_gh_auth_status", _must_not_be_called)
    monkeypatch.setattr(publish, "_gh_release_create", _must_not_be_called)

    with pytest.raises(ValueError, match="sha256"):
        publish.main([str(release_dir), "--publish"])


def test_cli_rejects_a_dirty_build_before_touching_gh_without_allow_dirty(tmp_path, monkeypatch):
    """`git_dirty=true`のリリースは、`--allow-dirty`無しではgh関連の関数に
    一切到達しないこと(壊し確認)。dry-run(`--publish`無し)でも拒否される
    ——このモジュールの「検査は常に行う」という既定の作法どおり。
    """
    release_dir, _m = _make_release_dir(tmp_path, git_dirty=True)

    def _must_not_be_called(*args, **kwargs):
        pytest.fail("dirtyなリリースなのにgh関連の関数に到達した")

    monkeypatch.setattr(publish, "_gh_auth_status", _must_not_be_called)
    monkeypatch.setattr(publish, "_gh_release_create", _must_not_be_called)

    with pytest.raises(ValueError, match="dirty|汚れ"):
        publish.main([str(release_dir)])


def test_cli_allow_dirty_flag_permits_a_dirty_build_through_dry_run(tmp_path, monkeypatch):
    """`--allow-dirty`を明示すれば、`git_dirty=true`のリリースもdry-runが
    通ること(ただし`--publish`を渡していないのでghはまだ呼ばれない)。
    """
    release_dir, _m = _make_release_dir(tmp_path, git_dirty=True)

    def _must_not_be_called(*args, **kwargs):
        pytest.fail("--publish無しのdry-runでgh関連の関数が呼ばれた")

    monkeypatch.setattr(publish, "_gh_auth_status", _must_not_be_called)
    monkeypatch.setattr(publish, "_gh_release_create", _must_not_be_called)

    assert publish.main([str(release_dir), "--allow-dirty"]) == 0


def test_make_kg_nq_gz_rejects_and_deletes_a_partially_written_gz(tmp_path, monkeypatch):
    """**新規作成した kg.nq.gz の展開内容も照合すること(裁定B80)。**

    以前は `exists()` 側だけが照合しており、**新規作成した `.gz` の内容は
    一度も検査されなかった** —— `build.file_sha256(gz_path)` は**圧縮バイト列
    自身**のハッシュであって「展開したら kg.nq と一致するか」は見ていない。
    **`--publish` を綺麗なディレクトリで直接叩くと、作成と同時に
    アップロードされ、内容照合を一度も経なかった。**

    2026-09-02、実際に**途中で切れた `kg.nq.gz`**(展開すると132 MiBちょうどで
    終わる)がリリースディレクトリに残っているのを `exists()` 側の照合が
    掴んで止めた。**あの `.gz` が生まれた経路がここである可能性が高い。**

    何があれば落ちるか: 書き込みが途中で終わった `.gz` をそのまま公開すると、
    **ダウンロードした人が展開できないKGを受け取る。**

    **併せて「壊れた `.gz` を残さない」ことも検査する** —— 残すと次回の実行が
    「食い違い」で止まり、事情を知らない人には理由が見えない。
    """
    release_dir, m = _make_release_dir(tmp_path)
    gz_path = release_dir / publish.KG_NQ_GZ_NAME
    assert not gz_path.exists(), "前提(まだkg.nq.gzが無い)が崩れている"

    # 書き込みを途中で終わらせる(部分書き込みの模擬)
    real_copyfileobj = publish.shutil.copyfileobj

    def _partial_copy(src, dst, *args, **kwargs):
        head = src.read(8)  # 先頭だけ書いて残りを捨てる
        dst.write(head)

    monkeypatch.setattr(publish.shutil, "copyfileobj", _partial_copy)

    with pytest.raises(ValueError, match="展開内容がkg.nqと一致しない"):
        publish.make_kg_nq_gz(release_dir, m)

    assert not gz_path.exists(), (
        "壊れた kg.nq.gz が残っている —— 次回の実行が「食い違い」で止まり、"
        "事情を知らない人には理由が見えない"
    )

    # 復元すれば正しく作れる(この検査自体が経路を塞いでいないことの確認)
    monkeypatch.setattr(publish.shutil, "copyfileobj", real_copyfileobj)
    ok_path, _sha, _size = publish.make_kg_nq_gz(release_dir, m)
    assert ok_path.exists()
    with gzip.open(ok_path, "rb") as f:
        assert hashlib.sha256(f.read()).hexdigest() == m.nquads_sha256
