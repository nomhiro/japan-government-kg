"""生成物の整合性テスト。設計書§10の必須項目。"""
import re
from pathlib import Path

import pytest
from rdflib import OWL, RDF, RDFS, Graph, URIRef
from rdflib.namespace import DCTERMS, SH, SKOS

from jgkg import validate

# **cwd に依存させない。** リポジトリ直下以外から pytest を起動したときに
# glob が空になると、パラメータ化したテストが1件も収集されず「合格」に見える。
# テストファイルの位置から解決する(tests/test_base_uri.py と同じ理由)
REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMA = REPO_ROOT / "schema"
GENERATED = SCHEMA / "generated"

# 束ねモジュールの名前は**検証が実際に読むファイル名から導く。** ここを文字列で
# 書くと、シェイプファイルを改名したときに検査対象がずれる
AGGREGATE_MODULE = validate.SHAPES_FILENAME.removesuffix(".shacl.ttl")


def _discover_modules() -> list[str]:
    """`schema/*.yaml` からモジュール名を列挙する。

    **ハードコードしてはならない。** `MODULES = ["core", "org"]` と書いてあったため、
    3つ目のモジュールとして `all.yaml` を作ったときに検査対象へ足し忘れ、
    **検証の唯一の入力である `all.shacl.ttl` / `all.owl.ttl` を誰も見ていない**状態が
    続いた(元レビューI6の指摘1)。Task 8 の「片方をハードコードしていて常に真」と
    同じ型の欠陥で、これが3回目である。集合そのものを
    `test_every_generated_ontology_is_covered_by_a_check` が検査する。
    """
    return sorted(p.stem for p in SCHEMA.glob("*.yaml"))


# 全モジュール(束ねモジュールを含む)。**どのファイルがどの検査を受けるか**を
# ここで明示する:
#
#   ALL_MODULES    … @ja の後処理 / OWLとSHACLのIRI一致
#                    → `all.*` を含む。公開対象そのもので、SHACLゲートの実体だから
#   DOMAIN_MODULES … 自分の名前空間でのクラス宣言 / Pydanticモデル / 名前空間の一致
#                    → `all.yaml` は他モジュールを束ねるだけで自分の名前空間に
#                      クラスを1つも宣言しない(実測で own_ns_classes=0)ため対象外
ALL_MODULES = _discover_modules()
DOMAIN_MODULES = [m for m in ALL_MODULES if m != AGGREGATE_MODULE]

# モジュールごとに「そのモジュール自身が宣言すべきクラス」を明示する。
# import されたクラスは各モジュールのOWL/モデルにも現れるため、共通のクラス名で
# 検査すると org の検査が常に真になり空振りする(実際にそうなっていた)
EXPECTED_CLASSES = {
    "core": ["Agent", "Work", "Place", "Event", "MonetaryItem", "Concept", "UnresolvedReference"],
    "org": ["Organization", "GovernmentOrgan", "Ministry"],
    "law": ["Law", "LawRevision"],
    "budget": ["BudgetProject", "Expenditure"],
}
EXPECTED_MODELS = {
    "core": ["Event", "UnresolvedReference"],
    "org": ["Organization", "GovernmentOrgan", "Ministry"],
    "law": ["Law", "LawRevision"],
    "budget": ["BudgetProject", "Expenditure"],
}


def test_every_generated_ontology_is_covered_by_a_check():
    """生成された全OWL/SHACLが、どれかの検査対象に入っていること。

    **モジュールを1つ足したのに検査対象に入らない状態**が起きないことを、
    集合の突き合わせで担保する。左辺は `schema/*.yaml` から、右辺は
    `schema/generated/` の実ファイルから独立に作るので、どちらかだけが増えても落ちる。

    **何があれば落ちるか**: `schema/law.yaml` を足して再生成していない、
    生成物だけあってYAMLが消えている、`_discover_modules` をハードコードに
    戻した、`ALL_MODULES` から束ねモジュールを外した、のいずれでも落ちる。
    """
    assert ALL_MODULES, f"schema/*.yaml が1件も見つからない: {SCHEMA}"
    assert AGGREGATE_MODULE in ALL_MODULES, (
        f"束ねモジュール {AGGREGATE_MODULE!r} が検査対象に入っていない。"
        f" 検出したモジュール: {ALL_MODULES}"
    )
    assert set(DOMAIN_MODULES) | {AGGREGATE_MODULE} == set(ALL_MODULES)

    expected = {GENERATED / f"{m}.{kind}.ttl" for m in ALL_MODULES for kind in ("owl", "shacl")}
    actual = set(GENERATED.glob("*.owl.ttl")) | set(GENERATED.glob("*.shacl.ttl"))
    assert actual == expected, (
        "生成物と検査対象が食い違っている。"
        f" 検査対象なのに無い: {sorted(p.name for p in expected - actual)} /"
        f" 生成物なのに検査対象外: {sorted(p.name for p in actual - expected)}"
    )


def test_expected_class_tables_cover_every_domain_module():
    """`EXPECTED_CLASSES` / `EXPECTED_MODELS` がドメインモジュールを網羅すること。

    **何があれば落ちるか**: 新しいドメインモジュールを足して期待値を書かなければ
    落ちる(KeyErrorで落ちる前に、ここで理由が分かる形で落ちる)。
    """
    assert set(EXPECTED_CLASSES) == set(DOMAIN_MODULES), (
        f"EXPECTED_CLASSES={sorted(EXPECTED_CLASSES)} DOMAIN_MODULES={DOMAIN_MODULES}"
    )
    assert set(EXPECTED_MODELS) == set(DOMAIN_MODULES), (
        f"EXPECTED_MODELS={sorted(EXPECTED_MODELS)} DOMAIN_MODULES={DOMAIN_MODULES}"
    )


def _load(path: Path) -> Graph:
    g = Graph()
    g.parse(path, format="turtle")
    return g


@pytest.mark.parametrize("module", DOMAIN_MODULES)
def test_owl_declares_expected_classes(module):
    """そのモジュール自身の名前空間でクラスが宣言されていること。

    import されたクラスも各モジュールのOWLに現れるため、名前空間で絞らないと
    「常に真」の空振りテストになる。
    """
    g = _load(GENERATED / f"{module}.owl.ttl")
    declared = {str(s) for s in g.subjects(RDF.type, OWL.Class)}
    ns = f"/def/{module}#"
    own = {c for c in declared if ns in c}
    assert own, f"{module} が自身の名前空間でクラスを宣言していない"
    for name in EXPECTED_CLASSES[module]:
        assert any(c.endswith(f"{ns}{name}") for c in own), (
            f"{module} が自身の名前空間で {name} を宣言していない。宣言済み: {sorted(own)}"
        )


@pytest.mark.parametrize("module", ALL_MODULES)
def test_definitions_carry_japanese_language_tag(module):
    """定義文に @ja が付いていること。

    linkml==1.11.1 のCLIには言語タグを付けるオプションが無いため、
    scripts/generate-schema.sh が rdflib で後処理して付けている。
    ここが落ちたら後処理が実行されていない。
    rdfs:label は要素名(ASCII識別子)なので対象にしない。

    **`all.*` も対象にする(`ALL_MODULES`)。** ここが `["core", "org"]` だった間、
    検証の唯一の入力かつ公開対象そのものである `all.owl.ttl` / `all.shacl.ttl` から
    @ja を全部消しても全テストが緑だった(再レビュー Important 2 の実測)。
    """
    g = _load(GENERATED / f"{module}.owl.ttl")
    definitions = list(g.objects(None, SKOS.definition))
    assert definitions, "skos:definition が出力されていない"
    untagged = [d for d in definitions if getattr(d, "language", None) != "ja"]
    assert not untagged, f"@ja が付いていない定義文がある: {untagged[:3]}"

    # SHACL側も後処理の対象。sh:description は必ず出力され、すべてタグ付きであること
    shapes = _load(GENERATED / f"{module}.shacl.ttl")
    descriptions = list(shapes.objects(None, SH.description))
    assert descriptions, "sh:description が出力されていない"
    untagged_shapes = [d for d in descriptions if getattr(d, "language", None) != "ja"]
    assert not untagged_shapes, f"SHACLに@jaが付いていない説明文がある: {untagged_shapes[:3]}"


@pytest.mark.parametrize("module", ALL_MODULES)
def test_shacl_target_classes_match_owl_classes(module):
    """設計書§10 最重要: SHACLの sh:targetClass と OWLのクラスIRIが一致すること。

    gen-owl の --use-native-uris は既定 True で、gen-shacl は class_uri 側を使う。
    既定のままだと OWL とSHACLが別のIRIを語るため、ここで固定する。
    """
    owl_g = _load(GENERATED / f"{module}.owl.ttl")
    shacl_g = _load(GENERATED / f"{module}.shacl.ttl")

    owl_classes = {str(s) for s in owl_g.subjects(RDF.type, OWL.Class)}
    targets = {str(o) for o in shacl_g.objects(None, SH.targetClass)}

    assert targets, "SHACLに sh:targetClass が無い"
    missing = targets - owl_classes
    assert not missing, (
        f"SHACLが対象にしているクラスがOWLに存在しない: {sorted(missing)}\n"
        f"gen-owl に --no-use-native-uris を付け忘れている可能性がある"
    )


@pytest.mark.parametrize("module", DOMAIN_MODULES)
def test_pydantic_models_import(module):
    """生成されたPydanticモデルが import でき、そのモジュールのクラスを持つこと。"""
    import importlib.util

    path = GENERATED / f"{module}_models.py"
    spec = importlib.util.spec_from_file_location(f"{module}_models", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for name in EXPECTED_MODELS[module]:
        assert hasattr(mod, name), f"{module}_models に {name} が無い"


@pytest.mark.parametrize("module", DOMAIN_MODULES)
def test_schema_namespace_matches_config_default(module):
    """LinkMLスキーマの名前空間と設定の既定ベースURIが一致すること。

    ここがずれると、SHACLのシェイプがデータと別の名前空間を対象にするため、
    検証が「対象0件で合格」という空振りになる。最も気づきにくい失敗なので
    テストで固定する。ドメイン確定時は schema/*.yaml と config.py の既定値を
    同時に変更する。
    """
    from jgkg.config import Settings

    default_base = Settings.model_fields["base_uri"].default
    g = _load(GENERATED / f"{module}.owl.ttl")
    classes = [str(s) for s in g.subjects(RDF.type, OWL.Class)]
    own = [c for c in classes if c.startswith("http")]
    assert own, "クラスが宣言されていない"
    assert any(c.startswith(f"{default_base}/def/{module}#") for c in own), (
        f"スキーマの名前空間が設定の既定ベースURI({default_base})と一致しない。"
        f" 実際のクラスIRI例: {own[:3]}"
    )


# 検証の唯一の入力。ここに現れないクラスは「何を入れても conforms=True」になる
ALL_SHACL = GENERATED / validate.SHAPES_FILENAME


def _target_classes(path: Path) -> set[str]:
    return {str(o) for o in _load(path).objects(None, SH.targetClass)}


def test_all_shacl_covers_every_module():
    """全モジュールのNodeShapeが `all.shacl.ttl` に入っていること。

    `schema/all.yaml` の imports に新モジュールを足し忘れると、
    **そのクラスの検証だけが静かに消える**(そのグラフは何を入れても
    `conforms=True` になる)。これを強制する装置が無かった(レビューI6)。

    **何があれば落ちるか**: `all.yaml` の imports からモジュールを1つ外したら
    落ちる。新しい `schema/<m>.yaml` を足して imports に書き忘れたら落ちる。
    再生成していなければ落ちる。実行時には
    `validate.validate_dataset` の網羅性ガードが同じずれを捕まえる。
    """
    modules = DOMAIN_MODULES
    assert modules, "schema/*.yaml が1つも見つからない(検査対象が空)"

    all_targets = _target_classes(ALL_SHACL)
    assert all_targets, f"{ALL_SHACL} に sh:targetClass が無い"

    missing: dict[str, list[str]] = {}
    for module in modules:
        path = GENERATED / f"{module}.shacl.ttl"
        assert path.exists(), (
            f"{path} が無い。schema/{module}.yaml を足したなら"
            " scripts/generate-schema.sh を実行してコミットする"
        )
        targets = _target_classes(path)
        assert targets, f"{path} に sh:targetClass が無い"
        gap = sorted(targets - all_targets)
        if gap:
            missing[module] = gap

    assert not missing, (
        f"モジュールのNodeShapeが all.shacl.ttl に入っていない: {missing}。"
        " schema/all.yaml の imports に追加して再生成する"
        "(入っていないクラスの検証は素通しになる)"
    )


def test_all_shacl_covers_the_classes_emitted_by_the_pipeline():
    """パイプラインが実際に出す型が `all.shacl.ttl` の対象になっていること。

    モジュール間の網羅性(上のテスト)とは別に、**出力側から見た網羅性**を見る。
    `emit` が出す型のどれか1つがシェイプの対象から外れると、そのグラフの
    その型は検証されない。
    """
    emitted = {"Organization", "GovernmentOrgan", "Ministry"}
    targets = _target_classes(ALL_SHACL)
    for name in emitted:
        assert any(t.endswith(f"/def/org#{name}") for t in targets), (
            f"emit が出す org:{name} のシェイプが all.shacl.ttl に無い: {sorted(targets)}"
        )
    # レビュー指摘8: emit_laws が出す law:Law / law:LawRevision もこのテストの
    # 対象に含める(org# 限定のループとは別に、law# を明示的に確認する)
    for name in ("Law", "LawRevision"):
        assert any(t.endswith(f"/def/law#{name}") for t in targets), (
            f"emit が出す law:{name} のシェイプが all.shacl.ttl に無い: {sorted(targets)}"
        )
    assert any(t.endswith("/def/core#UnresolvedReference") for t in targets), (
        f"emit が出す core:UnresolvedReference のシェイプが無い: {sorted(targets)}"
    )
    # Task 7: emit_budget が出す budget:BudgetProject / budget:Expenditure も
    # 同じ理由(org#限定のループでは拾えない)で明示的に確認する
    for name in ("BudgetProject", "Expenditure"):
        assert any(t.endswith(f"/def/budget#{name}") for t in targets), (
            f"emit が出す budget:{name} のシェイプが all.shacl.ttl に無い: {sorted(targets)}"
        )


OVERLAY = SCHEMA / "overlay"


def test_overlay_is_empty_pending_new_axioms():
    """R16(Task 12): オーバーレイは現在トリプル0件であること。

    以前ここにあった21本の owl:disjointWith は schema/core.yaml の
    children_are_mutually_disjoint に移した(R16)。移す前の整合テスト
    (test_overlay_terms_all_exist_in_generated_owl / test_merged_ontology_
    contains_both_sources)は、検査対象(オーバーレイの内容)が0件になった
    時点で「何も主張していないのに合格する」空虚なテストに退化する —
    これはR16の懸念そのもの、かつこのプロジェクトで繰り返し踏んだ欠陥の型
    (「対象0件で全て合格」)である。このテストはその退化を逆手に取り、
    **空であること自体**を主張として固定する。

    **ファイル集合も固定する。** `OVERLAY.glob("*.ttl")` でループするだけの
    検査に戻すと、将来 `schema/overlay/` に新しいファイルが増えたときに
    無審査で `merge_ontology` の入力に混入する(この検査は対象0件のまま
    気づかれずに合格を続ける)。ファイル集合をここで明示することで、
    想定外のファイルが増えたら**このテストの想定から外れて**気づける。

    **公開経路はオーバーレイを読まない(決定44)。** `src/jgkg/site.py` が
    配布するのは生成OWLのモジュール別ファイルのみで、`merge_ontology` を
    呼ぶのは現在このテストだけである。オーバーレイに公理を書いても、それ
    だけでは利用者には届かない — 公開するなら `site.py` への結線が別途必要
    (現在は結線されていない)。

    **何があれば落ちるか**: `core-axioms.ttl` にトリプルを1つでも追加する、
    `schema/overlay/` に新しいファイルを追加する、のいずれでも落ちる。
    新しい公理を書くときは、このテストを書き直し、削除した2テスト相当の
    整合検査(このコミット以前の git history を参照)を復活させ、
    **公開したいなら site.py への結線も行うこと。**
    """
    files = sorted(OVERLAY.glob("*.ttl"))
    assert files == [OVERLAY / "core-axioms.ttl"], (
        f"オーバーレイのファイル集合が想定と異なる: {[f.name for f in files]}。"
        " 新しいオーバーレイファイルを追加したなら、対応する整合テスト"
        "(旧 test_overlay_terms_all_exist_in_generated_owl 相当)を復活させること。"
        " 公開経路はオーバーレイを読まない — 復活させるなら site.py への結線も含めること"
    )

    g = Graph()
    g.parse(files[0], format="turtle")
    assert len(g) == 0, (
        f"{files[0]} が空でない({len(g)}トリプル)。オーバーレイに公理が"
        " 復活したなら、対応する整合テスト(旧 test_merged_ontology_contains_"
        "both_sources 相当)を復活させること。"
        " 公開経路はオーバーレイを読まない — 復活させるなら site.py への結線も含めること"
    )


def _disjoint_with_pairs(g: Graph) -> set[frozenset[str]]:
    """`owl:disjointWith` の直接ペア(pairwise形式)をすべて集める。"""
    return {frozenset((str(s), str(o))) for s, o in g.subject_objects(OWL.disjointWith)}


def _all_disjoint_classes_member_pairs(g: Graph) -> set[frozenset[str]]:
    """`owl:AllDisjointClasses`/`owl:members`(n項形式)の各ノードを、
    要素の全ペアに展開する。

    LinkML 1.11.1 の `children_are_mutually_disjoint` はこの形で出す
    (owlgen.pyに pairwise の `disjoint_with` 生成は実装されていない。実測済み)。
    `owl:AllDisjointClasses` は OWL 2 の構文として「members の要素は
    互いに素である」— pairwiseの `owl:disjointWith` の集合と同じ意味を持つ
    (要素順に意味はない)。
    """
    from itertools import combinations

    from rdflib.collection import Collection

    pairs: set[frozenset[str]] = set()
    for node in g.subjects(RDF.type, OWL.AllDisjointClasses):
        members = g.value(node, OWL.members)
        if members is None:
            continue
        items = [str(x) for x in Collection(g, members)]
        pairs.update(frozenset((a, b)) for a, b in combinations(items, 2))
    return pairs


def test_disjoint_axiom_covers_exactly_the_21_axis_pairs():
    """6軸+UnresolvedReferenceの21ペア(7C2)が、表現形式を問わず互いに素と
    宣言されていること。

    R16(Task 12): 表現の場所を `schema/overlay/core-axioms.ttl` の手書き
    pairwise `owl:disjointWith` から `schema/core.yaml` の
    `children_are_mutually_disjoint`(n項の `owl:AllDisjointClasses`)へ移した。
    このテストは**どちらの表現でも**(移行中の過渡状態で両方が同時に存在しても)
    同じ21ペアという主張を検査できるよう、両方の形式からペアを抽出して和集合を取る。

    **厳密な集合の一致**(不足も余剰も無し)で検査する。「不足なし」だけでは、
    Entityの直接の子が意図せず8つ目増えても素通りする(その場合21ペアに加えて
    新しいクラスを含む6ペアが余剰として現れるが、supersetチェックでは検出できない)。
    手で書くと漏れる実例が既にある(初版でConceptが5軸との排他を落とし15ペア
    しか無かった)ため、厳密な一致で両方向の欠陥を1つのアサーションで捕まえる。
    """
    from itertools import combinations

    from jgkg.schema_merge import merge_ontology

    merged = merge_ontology(
        generated=sorted(GENERATED.glob("*.owl.ttl")),
        overlay=sorted(OVERLAY.glob("*.ttl")),
    )
    core = "https://jgkg.norr-tech.com/def/core#"
    axes = [
        "Agent", "Work", "Place", "Event",
        "MonetaryItem", "Concept", "UnresolvedReference",
    ]
    expected = {frozenset((core + a, core + b)) for a, b in combinations(axes, 2)}
    assert len(expected) == 21, f"axesの列挙自体が21ペアにならない: {len(expected)}"

    actual = _disjoint_with_pairs(merged) | _all_disjoint_classes_member_pairs(merged)

    missing = expected - actual
    extra = actual - expected
    assert not missing and not extra, (
        f"disjoint公理が21ペアと一致しない。"
        f" 不足({len(missing)}件): {sorted(' - '.join(sorted(p)) for p in missing)}"
        f" 余剰({len(extra)}件): {sorted(' - '.join(sorted(p)) for p in extra)}"
    )


# =============================================================================
# 裁定B4: sh:class を自名前空間について除去し、reference-classes.json に移す
# =============================================================================

REFERENCE_CLASSES = GENERATED / "reference-classes.json"


def test_no_self_namespace_sh_class_remains_in_generated_shacl():
    """自名前空間のクラスを指す `sh:class` が、生成された全SHACLから除去
    されていること(裁定B4)。`schema_lang.extract_reference_classes` が
    `reference-classes.json` へ移す。

    **全shapesを走査する。手でプロパティ名をリストしない** — 個々の名前を
    書くと、新しい参照プロパティ(例: 将来の `budget:basisLaw`)が追加された
    ときに検査対象から漏れて、除去し忘れに気づけない。
    """
    base = "https://jgkg.norr-tech.com/def/"
    offending: dict[str, list[str]] = {}
    for path in sorted(GENERATED.glob("*.shacl.ttl")):
        g = _load(path)
        self_ns = {
            str(o)
            for o in g.objects(None, SH["class"])
            if isinstance(o, URIRef) and str(o).startswith(base)
        }
        if self_ns:
            offending[path.name] = sorted(self_ns)
    assert not offending, (
        f"自名前空間へのsh:classが残っているファイルがある: {offending}"
    )


def test_reference_classes_json_contains_the_jurisdiction_pair():
    """`reference-classes.json` に `law:jurisdiction` → `org:Organization` の対が
    入っていること(空でないことも合わせて固定する)。

    **何があれば落ちるか**: `schema_lang` の抽出漏れ、`scripts/generate-schema.sh`
    の再実行忘れ、あるいはファイルが空のまま(「対象0件で合格」の型の退化)で落ちる。
    """
    import json

    assert REFERENCE_CLASSES.exists(), (
        f"{REFERENCE_CLASSES} が無い。scripts/generate-schema.sh を実行する"
    )
    entries = json.loads(REFERENCE_CLASSES.read_text(encoding="utf-8"))
    assert entries, f"{REFERENCE_CLASSES} が空である"

    pairs = {(e["path"], e["expected_class"]) for e in entries}
    assert (
        "https://jgkg.norr-tech.com/def/law#jurisdiction",
        "https://jgkg.norr-tech.com/def/org#Organization",
    ) in pairs, f"jurisdiction→Organizationの対が無い: {sorted(pairs)}"


def test_reference_classes_json_contains_the_budget_pairs():
    """`reference-classes.json` に budget の参照制約(Task 7)が入っていること。

    **何があれば落ちるか**: `schema/budget.yaml` を足して `schema/all.yaml` の
    imports に追加し忘れた、あるいは再生成し忘れたら落ちる(このタスク以前は
    jurisdiction→Organizationの1組しか自名前空間参照が無く、reference-classes
    のゲートは実質「対象0件」で合格していた — Task 7 brief 引き継ぐ決定参照)。
    """
    import json

    entries = json.loads(REFERENCE_CLASSES.read_text(encoding="utf-8"))
    pairs = {(e["path"], e["expected_class"]) for e in entries}
    expected = {
        ("https://jgkg.norr-tech.com/def/budget#ministry",
         "https://jgkg.norr-tech.com/def/org#Organization"),
        ("https://jgkg.norr-tech.com/def/budget#basisLaw",
         "https://jgkg.norr-tech.com/def/law#Law"),
        ("https://jgkg.norr-tech.com/def/budget#recipient",
         "https://jgkg.norr-tech.com/def/core#Agent"),
        ("https://jgkg.norr-tech.com/def/budget#project",
         "https://jgkg.norr-tech.com/def/budget#BudgetProject"),
    }
    missing = expected - pairs
    assert not missing, f"budgetの参照制約の対が足りない: {missing}(検出済み: {sorted(pairs)})"


def test_enum_has_a_single_iri_across_generated_owl():
    """同一の enum が複数のIRIで宣言されていないこと。

    import された enum が import 側の名前空間で再鋳造されると、公開する
    オントロジーの中で同一概念が複数のIRIを持つ。識別子の一貫性を中核に置く
    設計と衝突するため、ここで固定する。
    """
    from collections import defaultdict

    by_local_name: dict[str, set[str]] = defaultdict(set)
    for path in sorted(GENERATED.glob("*.owl.ttl")):
        g = _load(path)
        for s in g.subjects(RDF.type, OWL.Class):
            iri = str(s)
            if "#" not in iri:
                continue
            local = iri.rsplit("#", 1)[1]
            if local.endswith("Enum"):
                by_local_name[local].add(iri)

    conflicts = {name: sorted(iris) for name, iris in by_local_name.items() if len(iris) > 1}
    assert not conflicts, f"同一の enum が複数のIRIで宣言されている: {conflicts}"


# =============================================================================
# 修正ラウンド1(レビューB36・B37): 公開される定義文が実装の外延を言い当てているか
# =============================================================================


def test_ministry_definition_is_bounded_to_currently_existing_organs():
    """org:Ministryの定義文が「現存する」機関に限定されていること(裁定B36)。

    B16の元の欠陥は「定義文がRS経由の3機関を字義上除外している」だった。
    その修正(Task 12)は3機関を含めることには成功したが、逆方向に外延を開き、
    「現存する」の限定を落として廃止済み省庁(大蔵省等。実データで名称出現
    2,271件・34.9%)まで字義上Ministryに含める欠陥を作った(レビューB36)。

    定義文の全文を一致比較するのは自然言語なので過剰(将来の言い回しの改善を
    禁じてしまう)。しかし**「現存」という1語が本文から消えると、まさにこの
    欠陥が再発する**という構造的な依存があるので、部分文字列の存在という
    弱いが的確な検査で十分な検出力がある。

    **何があれば落ちるか**: `schema/org.yaml`のMinistryのdescriptionから
    「現存」を含む語句を削除して再生成すると落ちる(実際に落として確認した。
    報告書参照)。
    """
    g = _load(GENERATED / "org.owl.ttl")
    ministry = URIRef("https://jgkg.norr-tech.com/def/org#Ministry")
    definition = g.value(ministry, SKOS.definition)
    assert definition is not None, "org:Ministryのskos:definitionが無い"
    assert "現存" in str(definition), (
        f"org:Ministryの定義文に『現存』の限定が無い: {definition}"
        "(裁定B36と同じ型の欠陥 — 廃止済み機関を字義上含んでしまう)"
    )


# 裁定B66: 列挙型の許容値のURIは `{enum_uri}{ENUM_IRI_SEPARATOR}{値}` で作られる。
# 既定は"#"だが、`enum_uri`自体が既にハッシュURI(`.../core#UnresolvedReasonEnum`)
# なので既定のままだと2つ目の"#"が生まれRFC 3986に非適合になる。
# `scripts/generate-schema.sh` の `gen-owl --enum-iri-separator /` と値を揃えてある
# ——ここを直し忘れて片方だけ変えると、このテストが対象を見失って
# `skos:definition が無い` で落ちる(空虚な合格にはならない)。
ENUM_IRI_SEPARATOR = "/"


@pytest.mark.parametrize("value", ["NO_CANDIDATE", "OBSOLETE_ORGANIZATION"])
def test_government_organ_shape_wording_names_every_literal_segment_the_code_accepts(value):
    """NO_CANDIDATE/OBSOLETE_ORGANIZATIONの説明文が、実装の
    `_MINISTRY_LITERAL_SEGMENTS` の要素を言い当てていること(裁定B37)。

    両エントリは「政府機関の形」の判定(`_looks_like_government_organ`)の
    肯定/否定を自然言語で述べている。実装は接尾辞の正規表現
    (省/府/庁/院/委員会で終わる)に加えて `_MINISTRY_LITERAL_SEGMENTS`
    (完全一致の集合。現在 `{"人事院", "閣"}`)も受理するが、旧文言は
    「等」で済ませており実データにある「閣」(10件)がNO_CANDIDATE側に
    誤って読める欠陥があった(レビューB37)。

    ハードコードした文字列ではなく実装の定数を直接importして比較するので、
    将来この集合が増減しても定義文と実装のずれをこのテストが検出し続ける。

    **何があれば落ちるか**: `_MINISTRY_LITERAL_SEGMENTS` に新しい要素を
    足したのに `schema/core.yaml` の説明文を更新し忘れると落ちる。
    逆に説明文から既存の要素(「人事院」「閣」)を消すと落ちる。
    """
    from jgkg.transform.law import _MINISTRY_LITERAL_SEGMENTS

    g = _load(GENERATED / "core.owl.ttl")
    subject = URIRef(
        f"https://jgkg.norr-tech.com/def/core#UnresolvedReasonEnum{ENUM_IRI_SEPARATOR}{value}"
    )
    definition = g.value(subject, SKOS.definition)
    assert definition is not None, f"core:UnresolvedReasonEnum#{value}のskos:definitionが無い"

    missing = [seg for seg in _MINISTRY_LITERAL_SEGMENTS if seg not in str(definition)]
    assert not missing, (
        f"{value}の定義文が_MINISTRY_LITERAL_SEGMENTSの要素を言い当てていない: "
        f"{missing}(定義文: {definition})"
    )


# =============================================================================
# 裁定B78: 日本語の表示名(dcterms:title)の対象範囲
# =============================================================================

#: **emit.pyが実際に書く述語から導出する(裁定B97で手書きをやめた)。**
#:
#: 以前はここに34件を手で並べ、docstringに「生成元はemit.pyの実際のトリプル
#: 出力であり、`grep -o 'ns\["[a-z]*"\]\["[a-zA-Z_]*"\]' src/jgkg/rdf/emit.py`で
#: 確認済み」と書いていた。**確認方法がコメントに書いてあるなら、それは
#: コードにできる**(再発欠陥1「導出すべき値を手書きする」)。実際、オントロジーに
#: 新しい述語を6つ足したとき、この一覧の更新を忘れてもテストは落ちなかった
#: ——落ちたのは「余剰」側(titleを付けたのに期待集合に無い)であって、
#: 「emitしているのにtitleが無い」側は手書き一覧が古いままなら検出できない。
#:
#: 導出は2段:
#:   (1) emit.pyのソースから `ns["<module>"]["<name>"]` を全部拾う
#:       (先頭大文字=クラス名は除く)
#:   (2) **オントロジーが自分の名前空間で宣言しているプロパティだけに絞る**
#:       —— `core:label`はLinkMLが`skos:prefLabel`へ写すため
#:       `def/core#label`というIRIは存在せず、titleの対象にもならない
#:
#: (2)で落ちたものは「emitが書いているのにオントロジーが定義していない述語」
#: であり、それ自体が欠陥の徴候なので、**落ちた集合が既知の1件だけである
#: ことを検査する**(下の`test_...`内)。
_EMIT_PY = Path("src/jgkg/rdf/emit.py")
_NS_CALL_RE = re.compile(r'ns\["([a-z]+)"\]\["([A-Za-z_]+)"\]')

#: `core:label`は LinkML が `skos:prefLabel` へ写すので、
#: `def/core#label` というIRIは生成物に存在しない(実測)。
#: **ここに項目が増えたら、それは「emitがオントロジー外の述語を書いている」
#: という新しい事実であり、黙って通してはいけない。**
_EMITTED_BUT_NOT_OWN_PROPERTY = frozenset({"core#label"})


def _dynamic_predicate_names() -> set[str]:
    """**述語名を動的に組み立てている箇所**が書く述語のローカルIRI。

    `_NS_CALL_RE` はリテラルの `ns["mod"]["name"]` しか拾えない。
    `emit.py` が `ns["budget"][predicate]`(ループ変数)で書く箇所は
    **正規表現の視野から完全に外れる** —— 実際に裁定B99で
    `AnnualBudget` の金額8件がそうなり、日本語の表示名が無いまま
    テストが緑になった(controllerが手書き一覧を導出に切り替えた直後に踏んだ)。

    そこで**emit側にモジュール定数として出させ、ここでは値として読む**
    (ソースの形に依存しない)。新しく動的な箇所が増えたら、ここに足す。
    """
    from jgkg.rdf import emit

    return {f"budget#{name}" for name in emit.ANNUAL_BUDGET_AMOUNT_PREDICATES} | _subsidy_predicate_names()


def _subsidy_predicate_names() -> set[str]:
    """補助金等の交付決定(裁定B144)を実際に書き出し、使われた述語を拾う。"""
    import io

    from fake_subsidies import HEADER, book, number, row

    from jgkg.rdf import subsidies
    from jgkg.transform.subsidies import read

    body = book(
        [*row(), 800, "(項)見本費"], header=[*HEADER, "(改)交付決定額", "支出元項名称"],
    )
    document = subsidies.Document("mhlw", "見本省", 2025, "上半期", "https://example.test/1.xlsx", "", read(body))
    out = io.StringIO()
    subsidies.emit(
        [document], {"見本省": number(900)}, lambda _: True, "https://example.test/g", out,
        lambda *_: ["https://example.test/p"],
    )  # fmt: skip
    found = set(re.findall(r"> <[^>]*/def/(budget#[a-z]\w*)> ", out.getvalue()))
    assert len(found) == 17, found  # 書き出しが減ったら、ここで気づく
    return found


def _predicates_written_by_emit() -> set[str]:
    """`emit.py` が書く述語のローカルIRI(`<module>#<name>`)。クラス名は除く。

    リテラルの呼び出し(正規表現)と、**動的に組み立てる箇所(定数から)**の和。
    """
    src = _EMIT_PY.read_text(encoding="utf-8")
    found = {f"{mod}#{name}" for mod, name in _NS_CALL_RE.findall(src)}
    # 先頭大文字は rdf:type の目的語(クラス)なので述語ではない
    literal = {x for x in found if not x.split("#", 1)[1][0].isupper()}
    return literal | _dynamic_predicate_names()


def test_display_names_cover_exactly_the_api_visible_types_and_predicates():
    """`dcterms:title@ja`を持つ主語の集合が、APIが実際に見せる型+述語と厳密に一致すること。

    裁定B78(task-labels-brief.md): 仕様§9.2「専門用語を避けた表示名」に応え、
    `schema/*.yaml`のクラス/スロットに`title:`を足して`dcterms:title`として
    生成する。公開物の`/def/`配下68項目のうちAPIが実際に返さないものは対象外
    (ブリーフの絞り込み方針)。

    型の期待集合は`queries._SEARCHABLE_TYPES`/`_TYPE_SPECIFICITY`という
    実装の定数から導出する(ブリーフが指定した決め方そのもの)。ローカル名から
    OWLクラスIRIへは、`all.owl.ttl`に実在する`owl:Class`宣言を逆引きして解決する
    ——モジュール名の対応表をこのテストに手書きしないため。

    厳密な集合の一致(不足も余剰も無し)で検査する。
    **何があれば落ちるか**: `schema/*.yaml`から`title:`を1つ消して再生成すると、
    そのURIがdcterms:titleを失い「不足」側に現れて落ちる。対象外のクラス/
    スロットに`title:`を足すと「余剰」側に現れて落ちる(部分適用・過剰適用の
    どちらも検出する)。

    モジュール単位の`title:`(各`schema/*.yaml`先頭の、例:「日本政府ナレッジ
    グラフ コアスキーマ」)は対象外——そのオントロジー本体のIRIは`#`を持たず
    フラグメントで終わらない(クラス/スロットのIRIとの形の違い)ため、
    フィルタで自然に除ける。

    **列挙型の許容値(裁定B82(4b))も対象外にする。** 許容値のIRIは
    `{列挙型名}/{値}`という形(裁定B66: 単一の`#`の後に`/`が入る)を持つ
    `owl:Class`で、B78時点では`title:`を持たなかったため元々このテストの
    対象に入っていなかった。今回`title:`を足すと、フィルタしない場合
    このテストの`tagged`に紛れ込み「余剰」判定で落ちる——型/述語とは
    別の対象なので、専用の
    `test_display_names_cover_exactly_the_api_visible_enum_permissible_values`
    で検査する(このテストの対象から除くのが正しい切り分け)。
    """
    from jgkg.api.queries import _SEARCHABLE_TYPES, _TYPE_SPECIFICITY

    g = _load(GENERATED / "all.owl.ttl")

    tagged = {
        str(s)
        for s, o in g.subject_objects(DCTERMS.title)
        if getattr(o, "language", None) == "ja"
        and "#" in str(s)
        and "/" not in str(s).rsplit("#", 1)[-1]
    }

    base = "https://jgkg.norr-tech.com/def/"

    # **emit.pyが書く述語を導出し、オントロジーが自分で宣言しているものだけに絞る。**
    written = _predicates_written_by_emit()
    # **定数に出した述語が、本当にemit.pyのループで使われていることを確かめる。**
    # 定数だけ増やしてループを更新し忘れると、テストは「titleがある」と
    # 満足するのに実際には書かれない —— 空虚な検査になる。
    emit_source = _EMIT_PY.read_text(encoding="utf-8")
    assert "ANNUAL_BUDGET_AMOUNT_PREDICATES," in emit_source, (
        "emit.pyがANNUAL_BUDGET_AMOUNT_PREDICATESをループで使っていない"
        " —— 定数と実際に書かれる述語が食い違っている疑い"
    )
    assert len(written) >= 43, (
        f"emit.pyから拾えた述語が少なすぎる({len(written)}件) —— "
        "正規表現(_NS_CALL_RE)が壊れている疑い。手書き一覧をやめた代償として、"
        "ここが黙って空になるとテスト全体が空虚になる"
    )
    own_properties = {
        str(s)
        for prop_type in (OWL.ObjectProperty, OWL.DatatypeProperty, OWL.AnnotationProperty)
        for s in g.subjects(RDF.type, prop_type)
        if str(s).startswith(base)
    }
    expected_predicates = {base + local for local in written if base + local in own_properties}
    # **絞り込みで落ちたものは「emitが書いているのにオントロジーが定義していない
    # 述語」であり、既知の1件(core:label → skos:prefLabel)以外は欠陥である。**
    dropped = {local for local in written if base + local not in own_properties}
    assert dropped == _EMITTED_BUT_NOT_OWN_PROPERTY, (
        "emit.pyが書いている述語のうち、オントロジーが自分の名前空間で宣言して"
        "いないものの集合が変わった。"
        f" 増えた: {sorted(dropped - _EMITTED_BUT_NOT_OWN_PROPERTY)}"
        f" 減った: {sorted(_EMITTED_BUT_NOT_OWN_PROPERTY - dropped)}"
        " —— 増えた場合は(a)スキーマに足し忘れたか(b)生成物の再生成を"
        "忘れたかのどちらか。減った場合はこの既知集合を更新すること"
    )

    # _SEARCHABLE_TYPES(prefix:Name形式)が_TYPE_SPECIFICITY(ローカル名のみ)の
    # 部分集合であることを確認してから、後者だけを型の期待集合の入力に使う
    # (ブリーフが両方を根拠に挙げているため、片方だけを読んで漏らさないことを
    # 明示的に固定する)
    searchable_local_names = {t.split(":", 1)[1] for t in _SEARCHABLE_TYPES}
    assert searchable_local_names <= set(_TYPE_SPECIFICITY), (
        "_SEARCHABLE_TYPESに_TYPE_SPECIFICITYが持たないローカル名がある: "
        f"{searchable_local_names - set(_TYPE_SPECIFICITY)}"
    )

    owl_classes = {str(s) for s in g.subjects(RDF.type, OWL.Class)}
    expected_types = set()
    for name in _TYPE_SPECIFICITY:
        matches = {c for c in owl_classes if c.endswith(f"#{name}")}
        assert matches, (
            f"_TYPE_SPECIFICITYの{name!r}に対応するOWLクラスがall.owl.ttlに無い"
        )
        assert len(matches) == 1, f"{name!r}が複数のOWLクラスIRIに一致した: {sorted(matches)}"
        expected_types |= matches
    assert len(expected_types) == len(_TYPE_SPECIFICITY), (
        f"_TYPE_SPECIFICITYの要素数({len(_TYPE_SPECIFICITY)})と解決できたクラスURIの"
        f"数({len(expected_types)})が一致しない"
    )

    # **6軸の基底クラスも表示名の対象である(裁定B93)。**
    # E-1でグラフの凡例が軸を見出しとして表示するようになったため、
    # 「APIが返す型」だけでは表示面を覆えなくなった——`Agent`/`Work`等は
    # エンティティの型として返ることは無いが、**凡例に出るので日本語が要る**
    # (実ブラウザで `Agent`/`Work`/`MonetaryItem` が英語のまま出ているのを
    # controllerが確認した)。
    #
    # **手書きで列挙しない。** `core#Entity` を直接の親に持つクラス、という
    # 構造から導出する(`frontend_labels.py` が型→軸を導出するのと同じ根拠)。
    # 7軸目が増えたらこのテストが「不足」で落ちる=表示名を足す必要が分かる。
    entity_iri = URIRef(base + "core#Entity")
    expected_axes = {str(s) for s in g.subjects(RDFS.subClassOf, entity_iri)}
    assert len(expected_axes) == 7, (
        "core#Entity の直接の子(6軸+UnresolvedReference)が7件でない: "
        f"{sorted(expected_axes)}"
    )
    # 軸自身(`core#Entity`)は表示面に出ないので対象外
    assert str(entity_iri) not in expected_axes

    # **スキーマグラフの辺ラベルになる述語も表示名の対象である(裁定B95)。**
    # トップ画面が「型と型のつながり」を絵で見せるようになったため、
    # `owl:Restriction`(`onProperty` + `allValuesFrom`が我々のクラス)で
    # 表される述語は**辺のラベルとして画面に出る** ——
    # `involves_agent` が英語のまま出ているのをcontrollerが見つけた。
    #
    # **手書きで列挙しない。** LinkMLが出す制約の構造から導出する
    # (`rdfs:domain`/`rdfs:range` は0件だった——実測。LinkMLは
    # `owl:Restriction` で表す)。新しい関係を足したら「不足」で落ちる。
    schema_edge_predicates = set()
    for cls in owl_classes:
        for restriction in g.objects(URIRef(cls), RDFS.subClassOf):
            if isinstance(restriction, URIRef):
                continue
            on_property = list(g.objects(restriction, OWL.onProperty))
            target = list(g.objects(restriction, OWL.allValuesFrom))
            if not on_property or not target:
                continue
            if isinstance(target[0], URIRef) and str(target[0]) in owl_classes:
                schema_edge_predicates.add(str(on_property[0]))
    assert len(schema_edge_predicates) >= 8, (
        f"スキーマグラフの辺になる述語が少なすぎる({len(schema_edge_predicates)}件)"
        " —— 導出が壊れている疑い"
    )

    expected = expected_predicates | expected_types | expected_axes | schema_edge_predicates
    missing = expected - tagged
    extra = tagged - expected
    assert not missing and not extra, (
        "表示名(dcterms:title@ja)の対象が食い違っている。"
        f" 不足({len(missing)}件): {sorted(missing)}"
        f" 余剰({len(extra)}件): {sorted(extra)}"
    )


# =============================================================================
# 裁定B82(4b): 列挙型の許容値の表示名(dcterms:title)の対象範囲
# =============================================================================


def test_display_names_cover_exactly_the_api_visible_enum_permissible_values():
    """`dcterms:title@ja`を持つ列挙型許容値の集合が、APIが実際に返す列挙型の

    許容値と厳密に一致すること(裁定B82(4b)。task-enum-labels-brief.md)。

    **期待集合を手で列挙しない。** controllerのブリーフは「8件」と実測
    済みだが、その数を転記せず、以下の経路で`all.owl.ttl`自身から導出する
    (ブリーフが実測で示した、曖昧さの無い経路そのもの):

        1. `_EXPECTED_TITLED_PREDICATE_LOCAL_IRIS`(裁定B78。APIが実際に
           返す述語の集合。既に上のテストが厳密一致で守っている)のうち、
           `rdfs:range`が指す先を集める。
        2. その先が`rdfs:subClassOf`で指されている(=許容値を持つ)なら、
           それは列挙型のIRIである——「述語のうちどれが列挙型を範囲に
           持つか」を手で言い当てない。
        3. その列挙型を`rdfs:subClassOf`で指す許容値IRIの全体が期待集合。

    厳密な集合の一致(不足も余剰も無し)で検査する。
    **何があれば落ちるか**: `schema/{core,budget}.yaml`の許容値から
    `title:`を1つ消して再生成すると、そのURIが「不足」側に現れて落ちる
    (実際に消して確認した。報告書参照)。対象外の許容値に`title:`を
    足すと「余剰」側に現れて落ちる。
    """
    g = _load(GENERATED / "all.owl.ttl")

    base = "https://jgkg.norr-tech.com/def/"
    # 手書き一覧をやめたので(裁定B97)、ここも同じ導出を使う
    api_predicates = {URIRef(base + local) for local in _predicates_written_by_emit()}

    def _is_enum_value_shaped(iri) -> bool:
        # 裁定B66: 許容値IRIは単一の"#"の後に"/"を持つ(区切り文字を
        # "/"にした結果)。通常のクラス継承(例: org:Ministry rdfs:subClassOf
        # org:GovernmentOrgan)もrdfs:subClassOfで指されるが、この形を
        # 持たないので区別できる
        s = str(iri)
        return "#" in s and "/" in s.rsplit("#", 1)[-1]

    enum_classes = set()
    for predicate in api_predicates:
        for range_cls in g.objects(predicate, RDFS.range):
            # 範囲が列挙型かどうかは「rdfs:subClassOfで指す先が許容値の形を
            # している」で判定する——「recipientMatchCategory/unresolved_reason
            # が列挙型を範囲に持つ」という事実自体をここで手書きしない。
            # (通常のクラスも継承でrdfs:subClassOfの対象になるため、
            # 「subClassOfの主語が1件でもあるか」だけでは判定できない
            # ——実測: 最初にこの弱い条件で書いたところ、org:Ministry等の
            # 通常継承クラスまでenum_classesに紛れ込んで11件の余剰が出た)
            if any(_is_enum_value_shaped(v) for v in g.subjects(RDFS.subClassOf, range_cls)):
                enum_classes.add(range_cls)
    assert enum_classes, (
        "API可視の述語(_EXPECTED_TITLED_PREDICATE_LOCAL_IRIS)のうち、"
        "rdfs:rangeが許容値を持つ列挙型を指すものが1件も無い"
    )

    expected = set()
    for enum_class in enum_classes:
        values = {str(v) for v in g.subjects(RDFS.subClassOf, enum_class) if _is_enum_value_shaped(v)}
        assert values, f"{enum_class}の許容値が1件も見つからない"
        expected |= values

    tagged = {
        str(s)
        for s, o in g.subject_objects(DCTERMS.title)
        if getattr(o, "language", None) == "ja" and _is_enum_value_shaped(s)
    }

    missing = expected - tagged
    extra = tagged - expected
    assert not missing and not extra, (
        "列挙型の許容値の表示名(dcterms:title@ja)の対象が食い違っている。"
        f" 不足({len(missing)}件): {sorted(missing)}"
        f" 余剰({len(extra)}件): {sorted(extra)}"
    )
