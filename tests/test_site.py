"""静的配信物の整合テスト。

**このテストが守るのは「生成物が解決を要求しているURLが、配信物に必ず存在する」こと。**
要求されるパスは生成物から導出する(ハードコードしない)。モジュールを増やしたときに
検査対象から黙って抜け落ちる、という型がこのプロジェクトで3回起きているため。
"""
import json
import re
from pathlib import Path

import pytest

from jgkg import site
from jgkg.config import get_settings

GENERATED = Path(__file__).resolve().parent.parent / "schema" / "generated"


@pytest.fixture(autouse=True)
def _fixed_base(monkeypatch):
    monkeypatch.setenv("JGKG_BASE_URI", "https://jgkg.norr-tech.com")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_required_paths_is_not_empty():
    """空集合に対する検査は常に通る(空振り)。まず対象があることを主張する。"""
    required = site.required_paths(GENERATED)
    assert len(required) >= 5, f"導出できたパスが少なすぎる: {sorted(required)}"
    # モジュール名だけのIRIと、ファイル名付きのIRIの両方が現れるはず
    assert any(p.endswith(".owl.ttl") for p in required), sorted(required)
    assert any(not p.endswith(".ttl") for p in required), sorted(required)


def test_build_covers_every_required_path(tmp_path):
    made = site.build(GENERATED, tmp_path)
    assert made, "配信物が1件も作られていない"
    missing = site.missing_paths(GENERATED, tmp_path)
    assert missing == set(), f"生成物が要求しているのに配信物に無い: {sorted(missing)}"


def test_missing_path_is_detected(tmp_path):
    """**この検査は何があれば落ちるか。** 1つ消したら検出できることを確かめる。"""
    site.build(GENERATED, tmp_path)
    required = sorted(site.required_paths(GENERATED))
    victim = tmp_path / required[0].lstrip("/")
    victim.unlink()
    missing = site.missing_paths(GENERATED, tmp_path)
    assert required[0] in missing, "ファイルを消しても検出されない(検査が空振りしている)"


def test_served_files_use_the_configured_base_uri(tmp_path):
    """配信物の中身が別のドメインを名乗っていたら公開してはならない。"""
    site.build(GENERATED, tmp_path)
    base = get_settings().base_uri.rstrip("/")
    core = (tmp_path / "def" / "core.owl.ttl").read_text(encoding="utf-8")
    assert base in core, f"配信物に {base} が現れない"
    assert "localhost" not in core, "開発用のドメインが配信物に残っている"


# =============================================================================
# 最終レビュー要修正1/要修正2(裁定B40): module_names()の導出、
# _headersの手書きワイルドカードを構造的な生成に置き換える
# =============================================================================


def test_module_names_derives_all_five_phase1_modules():
    """`module_names()`が`*.owl.ttl`から5モジュール全部を導出すること。

    何があれば落ちるか: `scripts/verify-site.py`が以前手書きしていた
    `("core", "org", "all")`のように固定の一覧に戻すと、`law`/`budget`が
    抜けたままこのテストが落ちる(実際に起きた欠陥そのもの)。
    """
    assert set(site.module_names(GENERATED)) == {"core", "org", "law", "budget", "all"}


def test_build_and_module_names_agree_on_the_module_alias_paths(tmp_path):
    """`build()`が実際に作るモジュールエイリアスのパスの集合が、

    `module_names()`が返す集合と完全に一致すること(要修正2の「二度と
    乖離できない形」——両者が同じ関数を呼んでいるため、原理的に一致する
    はずだが、それをここで実際に確認する)。
    """
    made = site.build(GENERATED, tmp_path)
    # モジュールエイリアス(`/def/core`)は最後のパス片に拡張子が無い
    # (`.ttl`ファイルのコピー`/def/core.owl.ttl`等と区別する)
    alias_paths = {
        p for p in made if p.startswith("/def/") and "." not in p.rsplit("/", 1)[-1]
    }
    assert alias_paths == {f"/def/{m}" for m in site.module_names(GENERATED)}


def test_build_headers_gives_each_made_path_its_own_block_not_a_wildcard(tmp_path):
    """`_headers`が`/def/*`のようなワイルドカードを含まず、

    `made`にある各パスへ個別のブロックを与えること(要修正1)。

    何があれば落ちるか: 生成ロジックが以前のワイルドカード
    (`/def/*\\n  Content-Type: ...`)に戻ると、このテストの
    `"/def/*" not in content`が落ちる。
    """
    made = site.build(GENERATED, tmp_path)
    content = site.build_headers(made)

    assert "/def/*" not in content, "ワイルドカードのブロックが残っている"
    for path in made:
        if path == "/sitemap.txt":
            continue
        assert f"{path}\n" in content, f"{path} 用のブロックが無い: {content!r}"
    assert "Content-Type: text/turtle; charset=utf-8" in content
    assert "Access-Control-Allow-Origin: *" in content
    # 共通ブロック(全パス向け。ワイルドカードだがContent-Typeを含まないので安全)
    assert "/*\n  X-Content-Type-Options: nosniff" in content


def test_build_headers_gives_no_block_to_a_path_that_was_never_made():
    """`made`に含まれないパスには、`_headers`に一致するブロックが無いこと

    (要修正1の核心——欠落したパスがturtleを名乗れないことの直接証明)。

    何があれば落ちるか: 個別パスのブロックではなく`/def/*`的な
    ワイルドカードに戻すと、実在しない`/def/law`のようなパスも
    (作られていないのに)このブロックにマッチしてしまい、このテストの
    `"/def/law" not in content`が落ちる。
    """
    content = site.build_headers({"/def/core", "/def/core.owl.ttl"})
    assert "/def/law" not in content
    assert "/def/core\n" in content


def test_write_headers_writes_the_file_to_out_dir(tmp_path):
    made = site.build(GENERATED, tmp_path)
    path = site.write_headers(made, tmp_path)
    assert path == tmp_path / "_headers"
    assert path.read_text(encoding="utf-8") == site.build_headers(made)


def test_build_and_write_headers_never_write_crlf(tmp_path):
    """`sitemap.txt`/`_headers`はどの環境でビルドしても同じバイト列であること。

    **何があれば落ちるか**: `write_text`から`newline="\\n"`を外すと、
    Windows上ではLFがCRLFに変換される(既定の`newline=None`の挙動)。
    CI(Linux)は常にLFで作るため、Windows上でビルドしたときだけ配信済みの
    本番(LF)とバイトが食い違い、`scripts/verify-site.py`のsha256比較
    (裁定B63)が環境差だけで恒久的に赤くなる(実測で発生を確認した欠陥)。
    """
    made = site.build(GENERATED, tmp_path)
    site.write_headers(made, tmp_path)
    assert b"\r\n" not in (tmp_path / "sitemap.txt").read_bytes()
    assert b"\r\n" not in (tmp_path / "_headers").read_bytes()


# =============================================================================
# 最終レビュー⚠️B/⚠️C: verify-site.pyの手書きの乗数(`len(MODULES) * 3`)と
# build_headers()の手書きの除外リスト(`!= "/sitemap.txt"`)を導出に置き換える
# =============================================================================


def test_build_headers_gives_no_turtle_block_to_a_non_def_path():
    """`/def/`で始まらないパス(`/robots.txt`等)には、turtleのブロックを

    与えないこと(最終レビュー⚠️C。要修正1の除外リストを`!= "/sitemap.txt"`
    という1要素の手書きから`p.startswith("/def/")`という構造の判定に
    変えたため。以前の実装は`/sitemap.txt`以外の非`/def/`パスが増えたとき、
    除外リストへの追記漏れで誤ってturtleを名乗らせてしまう可能性があった)。
    """
    content = site.build_headers({"/def/core", "/robots.txt", "/sitemap.txt"})
    assert "/def/core\n" in content
    assert "/robots.txt\n" not in content
    assert "/sitemap.txt\n" not in content


def test_def_entry_count_agrees_with_the_actual_def_paths_build_makes(tmp_path):
    """`def_entry_count()`が主張する件数が、`build()`が実際に作る

    `/def/`配下パスの実数と一致すること(要修正2と同じ「二度と乖離できない
    形」を、この乗数にも適用する)。

    何があれば落ちるか: `build()`側にモジュールあたりの生成ファイルを
    増やす/減らす変更が入っても`def_entry_count()`側の式を更新しないと、
    この一致テストが落ちる(`scripts/verify-site.py`が黙って誤った
    期待値を持つ、という実際の欠陥の再発を防ぐ)。
    """
    made = site.build(GENERATED, tmp_path)
    actual_def_paths = len([p for p in made if p.startswith("/def/")])
    assert site.def_entry_count(GENERATED) == actual_def_paths


# =============================================================================
# A-2: `scripts/check-site-build.py` が使う観測用の関数
# (built_def_paths/headers_declared_paths/sitemap_declared_paths)。
# `build()`/`build_headers()`の内部計算を再利用せず、実際に書かれたファイル・
# テキストを読み直すだけであること(循環検証にしないための土台)を確認する。
# =============================================================================


def test_built_def_paths_matches_the_def_paths_build_actually_makes(tmp_path):
    made = site.build(GENERATED, tmp_path)
    expected = {p for p in made if p.startswith("/def/")}
    assert site.built_def_paths(tmp_path) == expected


def test_built_def_paths_is_empty_when_there_is_no_def_directory(tmp_path):
    """空虚な合格を作らない土台: ビルドされていない`out_dir`では空集合を返す

    (`_headers`/`sitemap.txt`との一致比較が「0件同士で一致」という
    見た目だけの合格にならないよう、`scripts/check-site-build.py`側で
    この空集合自体を明示的に検査する――実測: 空の`out_dir`に対して
    実行すると、`missing_paths`とこの非空検査の2件がNGになり、
    `_headers`/`sitemap`の一致検査だけは「0件同士で一致」してOKになる
    ことを確認した。全体としては失敗になるので空虚な合格にはならない)。
    """
    assert site.built_def_paths(tmp_path) == set()


def test_headers_declared_paths_matches_built_def_paths_after_a_real_build(tmp_path):
    made = site.build(GENERATED, tmp_path)
    site.write_headers(made, tmp_path)
    assert site.headers_declared_paths(tmp_path) == site.built_def_paths(tmp_path)


def test_sitemap_declared_paths_matches_built_def_paths_after_a_real_build(tmp_path):
    site.build(GENERATED, tmp_path)
    assert site.sitemap_declared_paths(tmp_path) == site.built_def_paths(tmp_path)


def test_headers_declared_paths_detects_a_stale_headers_file_with_the_real_file_untouched(tmp_path):
    """`_headers`だけが古くなった場合(実ファイルは残っている)を検出できること。

    何があれば落ちるか: `_headers`の内容を一度も読まない検査
    (`missing_paths()`のように生成物から要求パスを再計算するだけの形)では、
    この種の劣化(`_headers`だけが古い/手で欠落させた)を原理的に見逃す。
    """
    made = site.build(GENERATED, tmp_path)
    site.write_headers(made, tmp_path)
    victim = min(site.built_def_paths(tmp_path))

    headers_path = tmp_path / "_headers"
    blocks = headers_path.read_text(encoding="utf-8").split("\n\n")
    kept = [b for b in blocks if not b.startswith(f"{victim}\n")]
    headers_path.write_text("\n\n".join(kept), encoding="utf-8")

    assert victim not in site.headers_declared_paths(tmp_path)
    assert victim in site.built_def_paths(tmp_path), "実ファイルは消していないはず"


def test_sitemap_declared_paths_detects_a_stale_sitemap_with_the_real_file_untouched(tmp_path):
    """`sitemap.txt`だけが古くなった場合を検出できること

    (このセッションで実際に起きた欠陥――law/budget追加後もsitemapが9件の
    まま追従しなかった――と同じ形を、実ファイルは残したまま再現する)。
    """
    site.build(GENERATED, tmp_path)
    victim = min(site.built_def_paths(tmp_path))
    base = get_settings().base_uri.rstrip("/")

    sitemap_path = tmp_path / "sitemap.txt"
    lines = sitemap_path.read_text(encoding="utf-8").splitlines()
    kept = [line for line in lines if line != f"{base}{victim}"]
    sitemap_path.write_text("\n".join(kept) + "\n", encoding="utf-8")

    assert victim not in site.sitemap_declared_paths(tmp_path)
    assert victim in site.built_def_paths(tmp_path), "実ファイルは消していないはず"


# =============================================================================
# 裁定B81: アプリを`/`に、語彙の一覧ページを`/def/`に置く
# =============================================================================


def test_sitemap_lists_the_app_root_and_the_def_index_page(tmp_path):
    """`sitemap.txt`が`/`(アプリ)と`/def/`(一覧ページ)の両方を列挙すること。

    どちらも`build()`が`schema/generated/`から導出する`made`には入らない
    (前者はVite、後者は手書きの静的ページ)ため、ルート行と同じ扱いで
    直接書くことを固定する。
    """
    site.build(GENERATED, tmp_path)
    base = get_settings().base_uri.rstrip("/")
    lines = (tmp_path / "sitemap.txt").read_text(encoding="utf-8").splitlines()
    assert f"{base}/" in lines
    assert f"{base}/def/" in lines


def test_sitemap_declared_paths_excludes_the_bare_def_index_entry(tmp_path):
    """`{base}/def/`(一覧ページ自身)は`sitemap_declared_paths()`の対象外。

    何があれば落ちるか: この除外を外すと、`built_def_paths()`(index.htmlを
    除く。turtleコンテンツだけ)との一致検査が常に「sitemap側だけ1件多い」
    という偽の不一致になる(下のテストが実際にそれを確認する)。
    """
    site.build(GENERATED, tmp_path)
    assert "/def/" not in site.sitemap_declared_paths(tmp_path)


def test_sitemap_and_built_def_paths_agree_after_a_real_build(tmp_path):
    """`/def/`一覧ページの行を足しても、turtleコンテンツの一致検査は崩れない。

    (`check-site-build.py`が実際に回す比較そのもの)。
    """
    site.build(GENERATED, tmp_path)
    assert site.sitemap_declared_paths(tmp_path) == site.built_def_paths(tmp_path)


def test_built_def_paths_excludes_the_hand_written_index_page(tmp_path):
    """`site/def/index.html`(一覧ページ。build-site.shが別途コピーする)が

    実在しても、`built_def_paths()`(turtleコンテンツの観測)には含まれない
    こと——含めると`_headers`にHTMLへのturtleブロックを要求してしまう。
    """
    site.build(GENERATED, tmp_path)
    (tmp_path / "def" / "index.html").write_text("<html></html>", encoding="utf-8")
    built = site.built_def_paths(tmp_path)
    assert "/def/index.html" not in built
    # 前提: 一覧ページ以外のturtleコンテンツは変わらず含まれる(空虚化防止)
    assert built, "turtleコンテンツが1件も観測されない"


def test_build_headers_gives_assets_a_short_revalidating_ttl_and_no_turtle_type(tmp_path):
    """`_headers`が`/assets/*`に**短いTTL+再検証**だけを与えること(裁定B85)。

    **1年/immutableに戻してはいけない。** `_headers`のパターンは
    **応答の中身に関係なくパスにマッチする**ので、配備が伝播する前に
    要求された資産パスに返る「200 + HTMLフォールバック」にも同じヘッダが付く。
    2026-09-02、それが実際に起きてPoPが**1年間**古いHTMLを
    `/assets/index-BZcjP9V0.js` として返し続けた(CI実行2回・20分離れて
    同一sha256。別PoPからは正しいJSが返った)。
    **一過性の伝播遅れが恒久的な破損に固定された。**

    内容ハッシュ付きファイル名は正しさをTTLに依存させない(内容が変われば
    別名になる)ので、1年という長さが買うのは再検証1往復の節約だけである。

    Content-Typeは被せない(Viteの静的資産はファイル名からCloudflareが
    正しく決める)。
    """
    content = site.build_headers({"/def/core", "/def/core.owl.ttl"})
    assert "/assets/*\n  Cache-Control: public, max-age=3600, must-revalidate" in content
    assets_block = content.split("/assets/*\n", 1)[1].split("\n\n", 1)[0]
    assert "Content-Type" not in assets_block
    # **退行防止**: 長いTTLもimmutableも復活させない
    assert "immutable" not in assets_block, assets_block
    assert "31536000" not in assets_block, assets_block
    ttl = int(re.search(r"max-age=(\d+)", assets_block).group(1))
    assert ttl <= 3600, f"資産のTTLが長すぎる({ttl}秒)。裁定B85のdocstringを読むこと"


def test_sync_app_copies_the_dist_index_and_hashed_assets(tmp_path):
    """`sync_app()`が`dist_dir/index.html`と`dist_dir/assets/*`を`out_dir`直下へ

    コピーし、作ったURLの集合(`/`と`/assets/...`)を返すこと。npm/viteは
    使わず、Viteが書く形を模した最小のディレクトリで検査する。
    """
    dist_dir = tmp_path / "dist"
    (dist_dir / "assets").mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html>app</html>", encoding="utf-8")
    (dist_dir / "assets" / "index-abc123.js").write_text("console.log(1)", encoding="utf-8")
    (dist_dir / "assets" / "index-def456.css").write_text("body{}", encoding="utf-8")

    out_dir = tmp_path / "site"
    out_dir.mkdir()
    made = site.sync_app(dist_dir, out_dir)

    assert made == {"/", "/assets/index-abc123.js", "/assets/index-def456.css"}
    assert (out_dir / "index.html").read_text(encoding="utf-8") == "<html>app</html>"
    assert (out_dir / "assets" / "index-abc123.js").is_file()


def test_sync_app_removes_stale_hashed_assets_from_a_previous_build(tmp_path):
    """`sync_app()`を2回呼ぶと、1回目だけに存在したハッシュ名のファイルが

    2回目の後には残らないこと(裁定B81: `verify-site.py`のバイト比較対象を
    「いま作ったもの」だけに保つ——古いチャンクが残っていると、比較対象の
    集合そのものが増え続ける)。
    """
    out_dir = tmp_path / "site"
    out_dir.mkdir()

    dist1 = tmp_path / "dist1"
    (dist1 / "assets").mkdir(parents=True)
    (dist1 / "index.html").write_text("v1", encoding="utf-8")
    (dist1 / "assets" / "index-old111.js").write_text("old", encoding="utf-8")
    site.sync_app(dist1, out_dir)
    assert (out_dir / "assets" / "index-old111.js").is_file()

    dist2 = tmp_path / "dist2"
    (dist2 / "assets").mkdir(parents=True)
    (dist2 / "index.html").write_text("v2", encoding="utf-8")
    (dist2 / "assets" / "index-new222.js").write_text("new", encoding="utf-8")
    made = site.sync_app(dist2, out_dir)

    assert not (out_dir / "assets" / "index-old111.js").exists(), "古いハッシュ付き資産が残っている"
    assert (out_dir / "assets" / "index-new222.js").is_file()
    assert made == {"/", "/assets/index-new222.js"}
    assert (out_dir / "index.html").read_text(encoding="utf-8") == "v2"


def test_sync_app_does_not_touch_the_def_directory_or_other_site_files(tmp_path):
    """`sync_app()`が`/def/`・`sitemap.txt`・`_headers`等に一切触れないこと

    (`/`と`/def/`は完全に独立したツリーという裁定B81の前提の直接確認)。
    """
    out_dir = tmp_path / "site"
    made_def = site.build(GENERATED, out_dir)
    site.write_headers(made_def, out_dir)
    before_def = {p: p.read_bytes() for p in sorted((out_dir / "def").rglob("*")) if p.is_file()}
    before_sitemap = (out_dir / "sitemap.txt").read_bytes()
    before_headers = (out_dir / "_headers").read_bytes()

    dist_dir = tmp_path / "dist"
    (dist_dir / "assets").mkdir(parents=True)
    (dist_dir / "index.html").write_text("app", encoding="utf-8")
    (dist_dir / "assets" / "a-123.js").write_text("x", encoding="utf-8")
    site.sync_app(dist_dir, out_dir)

    after_def = {p: p.read_bytes() for p in sorted((out_dir / "def").rglob("*")) if p.is_file()}
    assert after_def == before_def
    assert (out_dir / "sitemap.txt").read_bytes() == before_sitemap
    assert (out_dir / "_headers").read_bytes() == before_headers


# =============================================================================
# 裁定B127: Azure Static Web Apps の配信設定
# =============================================================================


def test_swa_config_sends_every_alias_to_a_file_with_a_turtle_extension(tmp_path):
    """拡張子の無いパスは、実在する`.ttl`へ読み替えられること。

    Static Web Apps は、拡張子の無いファイルを`application/octet-stream`で返し、
    routes に書いた`Content-Type`は効かない(実測 2026-12-27)。型は拡張子でしか
    付けられない。
    """
    made = site.build(GENERATED, tmp_path)
    config = site.build_swa_config(made)
    routes = {r["route"]: r for r in config["routes"]}
    for module in site.module_names(GENERATED):
        target = routes[f"/def/{module}"]["rewrite"]
        assert (tmp_path / target.lstrip("/")).read_bytes() == (
            tmp_path / "def" / module
        ).read_bytes()
    assert config["mimeTypes"][".ttl"] == "text/turtle; charset=utf-8"


def test_swa_config_covers_exactly_the_paths_that_were_made(tmp_path):
    """欠けたパスが、読み替えで見つかったように見えないこと(要修正1と同じ考え方)。"""
    made = site.build(GENERATED, tmp_path)
    routes = [r["route"] for r in site.build_swa_config(made)["routes"]]
    assert {r for r in routes if r.startswith("/def/")} == site.built_def_paths(tmp_path)
    assert not [r for r in routes if r.startswith("/def/") and "*" in r]


def test_swa_config_problems_finds_a_rewrite_that_would_break(tmp_path):
    """配る前に、設定と実際のファイルの食い違いを見つけること。"""
    made = site.build(GENERATED, tmp_path)
    assert site.swa_config_problems(tmp_path) == ["staticwebapp.config.json が無い"]
    path = site.write_swa_config(made, tmp_path)
    assert site.swa_config_problems(tmp_path) == []

    config = json.loads(path.read_text(encoding="utf-8"))
    core = next(r for r in config["routes"] if r["route"] == "/def/core")
    core["rewrite"] = "/def/law.owl.ttl"
    config["routes"] = [r for r in config["routes"] if r["route"] != "/def/org"]
    path.write_text(json.dumps(config), encoding="utf-8")
    assert site.swa_config_problems(tmp_path) == [
        "設定に無いパス: /def/org",
        "読み替え先の中身が違う: /def/core -> /def/law.owl.ttl",
    ]


def test_swa_config_never_answers_an_unknown_path_with_the_app(tmp_path):
    """未知のパスに200でアプリを返さないこと(裁定B113)。"""
    config = site.build_swa_config({"/def/core", "/def/core.owl.ttl"})
    assert "navigationFallback" not in config
    assert config["responseOverrides"]["404"] == {"rewrite": "/404.html", "statusCode": 404}


def test_write_swa_config_stays_under_the_size_limit_and_uses_lf(tmp_path):
    """上限は20KB(Microsoftの文書)。超えると配備が通らない。"""
    made = site.build(GENERATED, tmp_path)
    path = site.write_swa_config(made, tmp_path)
    assert path == tmp_path / "staticwebapp.config.json"
    body = path.read_bytes()
    assert b"\r\n" not in body
    assert len(body) < 20_000
    assert json.loads(body) == site.build_swa_config(made)
