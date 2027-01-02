"""検索・エンティティ詳細それぞれのSPARQLクエリ組み立てと、結果の解釈。

ルート(`app.py`)はここの`search_entities()`/`get_entity_detail()`しか呼ばない
——HTTP層とSPARQL/ドメインロジックを分けるため。
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field

from jgkg.api.kgclient import (
    KGClient,
    Row,
    canonical_iri,
    sparql_iri,
    sparql_iri_for_canonical_uri,
    sparql_string_literal,
)
from jgkg.api.models import (
    AttributeValue,
    AwardSummary,
    DescribingValue,
    EntityDetailResponse,
    EntityRef,
    GraphEdge,
    IncomingTotal,
    NamedLink,
    NeighborhoodResponse,
    PathResponse,
    Provenance,
    Relationship,
    SearchHit,
    SearchResponse,
)

# =============================================================================
# 上限(D-3ブリーフ「件数上限を必ず持つ」。仕様§9.1のhairball防止 +
# 決定#33のegressコスト対策——両方がここに効く)
# =============================================================================

#: 検索結果の既定・最大件数。検索ボックスの1画面に出す量として20を既定に、
#: 100を上限にした(仕様§9.2「検索ボックス起点」のUXで、それ以上は
#: 検索語を絞るべきという判断)。
SEARCH_DEFAULT_LIMIT = 20
SEARCH_MAX_LIMIT = 100

#: エンティティ詳細の関係一覧の既定・最大件数。検索結果より多めにしたのは、
#: 「この事業の支出一覧」のような1対多の関係パネルが検索候補一覧より
#: 広い面積で表示される想定(仕様§9.2「エンティティページ(型別レイアウト)」)
#: のため。それでも無制限にはしない(1つのBudgetProjectが数万件のExpenditure
#: を持つ実データがある——D-2実測の73,919件がまさにこの規模)。
ENTITY_RELATIONSHIPS_DEFAULT_LIMIT = 50
ENTITY_RELATIONSHIPS_MAX_LIMIT = 200

#: **上限を超えるlimitを渡されたら拒否する(黙って丸めない)。**
#: FastAPI側で`Query(ge=1, le=MAX)`を使うと、超過リクエストはこの関数まで
#: 到達せず422になる——「既定は止まる側」(設計書§6.3の作法)をAPIの
#: 入力検証にもそのまま適用した。黙って丸める実装は、利用者が「最大件数を
#: 要求したのに実は少なかった」ことに気づけないまま結果を全件だと
#: 誤解しうる——このプロジェクトが繰り返し扱う「報告が嘘をつく」欠陥型
#: (文書/応答が実態と異なる主張をし、訂正が読者に届かない)の入力側の鏡像
#: だと判断した。

# =============================================================================
# 検索対象の型(D-3ブリーフの例=法令/法人/事業をそのまま採用)
# =============================================================================

#: **ExpenditureとUnresolvedReferenceは意図的に除外する。**
#: - Expenditureは`skos:prefLabel`を持つ(支出先の表示名。emit.py参照)ため
#:   技術的には検索に混ぜられるが、73,919件あり固有の「名前を持つ物」では
#:   なく事業に紐づく事実(1明細)である。法人名で検索すると際限なく一致し、
#:   検索結果自体がhairball化する(仕様§9.1・決定#33のegressコスト対策と
#:   同じ理由をここでも適用した)
#: - UnresolvedReferenceは`skos:prefLabel`を持たないため、そもそも一致しない
#:   (emit.py確認済み)
#: - **ExpenditureBlockも同じ理由で除外する**(裁定B97)。ブロックの
#:   `skos:prefLabel`は「市町村」「児童手当受給者」「全国健康保険協会」等で、
#:   **法人名と重複する**(実測: 5-1と5-2の両方に現れる18,988ブロックすべてで
#:   ブロック名が一致し、その多くが支払先の法人名そのもの)。19,125件あり、
#:   法人名で検索すると同じ名前が「法人」と「ブロック」の2種類で返って
#:   利用者を混乱させる。**辿れる必要はあるが、検索の入口である必要はない**
#: - IndirectCostも除外する。`skos:prefLabel`は「講師謝金」「委員等旅費」等の
#:   費目名で、2,432件が同じような短い語で埋まる(名前を持つ「物」ではない)
#: - **AnnualBudgetも除外する**(裁定B99)。`skos:prefLabel`を**そもそも持たない**
#:   ——「2025年度のシートが2023年度について言っていること」という記録に
#:   固有の名前は無い。UnresolvedReferenceと同じ理由でそもそも一致しない
#: **表示名を持たない型を、何で見分けさせるか**(裁定B108)。
#: 型のローカル名 → 述語のCURIE。
#:
#: **なぜ手書きの表なのか。** この選択はスキーマから導出できない——
#: 「どの属性が兄弟を見分けるか」はデータの意味の話で、LinkMLのスロット定義に
#: その印は無い(`schema/*.yaml` は `annotations` を1つも使っていない)。
#: 印を足すには生成物の再生成が必要で、それはLinuxでしか正しく走らない
#: (裁定B100)。**同じ形の選択を既に手書きしている前例が隣にある**
#: (`_SEARCHABLE_TYPES`)ので、それに揃える。
#:
#: **腐らせないための縛り**: `tests/test_api_queries.py` が、ここに挙げた
#: 述語と型が `schema/generated/all.owl.ttl` に実在することを検査する。
#: 名前を変えたらテストが落ちる。
#:
#: `AnnualBudget` に `fiscalYear`(レビュー年度)ではなく
#: `budgetFiscalYear`(その予算が属する年度)を選ぶ理由: 同じ事業の下に
#: 並ぶ兄弟を区別するのは後者である(IRIの末尾も後者。
#: 例 `budget/2025/2841/annual/2021` は fiscalYear=2025・budgetFiscalYear=2021)。
IDENTIFYING_PREDICATES: dict[str, str] = {
    "AnnualBudget": "budget:budgetFiscalYear",
    "UnresolvedReference": "core:unresolved_text",
    # 裁定B144: 交付決定と公表資料は、原本に名前が無い
    "SubsidyAward": "budget:awardAmount",
    "SubsidyDisclosure": "budget:coveredPeriod",
}


def _identifying_predicate_local_names() -> tuple[str, ...]:
    """宣言した述語のローカル名。SPARQLの行から値を拾うときの鍵になる。"""
    return tuple(curie.split(":", 1)[1] for curie in IDENTIFYING_PREDICATES.values())


_SEARCHABLE_TYPES: tuple[str, ...] = (
    "org:Organization",
    "org:GovernmentOrgan",
    "org:Ministry",
    "org:AbolishedGovernmentOrgan",
    "law:Law",
    "budget:BudgetProject",
    "budget:SubsidyProgram",
)

#: 型の特定さの順位(先頭ほど具体的)。**なぜ必要か**: 名前付きグラフの
#: 和集合(union default graph)では、同じ実体が複数ソースから別々の
#: rdf:typeで記述されることがある——D-3設計時にfixtureで実測: 厚生労働省の
#: URI(`org_uri(houjinBangou)`)が houjin-bangou 由来の`org:GovernmentOrgan`と
#: ministry-codes 由来の`org:Ministry`を**両方**持っていた
#: (`emit.py`の「型は最も具体的なもの1つだけを出す」は1回のemit呼び出し
#: 内で言っているのであり、複数ソースを合わせた結果には及ばない)。
#: 検索結果・エンティティ詳細のtypeフィールドが1エンティティにつき1つの
#: 値であることを保証するため、複数のrdf:typeが観測されたらこの順位で
#: 1つに絞る(値を捨てるわけではなく、「どれを代表として見せるか」を決める)。
_TYPE_SPECIFICITY: tuple[str, ...] = (
    "AbolishedGovernmentOrgan",
    "Ministry",
    "GovernmentOrgan",
    "Organization",
    "LawRevision",
    "Law",
    "Expenditure",
    # 裁定B97で追加。資金の流れの段(ExpenditureBlock)と、支出先を介さない
    # 国自身の支出(IndirectCost)。**検索対象には入れない**(上の注記参照)が、
    # 型の表示名を解決する必要があるためここには入れる —— `/entity`と
    # `/neighborhood`の属性・関係は述語の許可リストではなく除外リスト
    # (`_TYPE_AND_LABEL_PREDICATES`)で動くので、データが入れば自動で辿れる
    "ExpenditureBlock",
    "IndirectCost",
    # 裁定B99で追加。年度ごとの予算と執行の記録。**検索対象には入れない**
    # (表示名を持たない)が、`/entity`で辿れる必要があるためここには入れる
    "AnnualBudget",
    "BudgetProject",
    # 裁定B144で追加。名前で探せるのは補助金等(SubsidyProgram)だけ
    "SubsidyAward",
    "SubsidyProgram",
    "SubsidyDisclosure",
    "BudgetItem",
    "UnresolvedReference",
)

#: 補助金等のグラフだけが使う、物と物をつなぐ述語(裁定B144)。**入ってくる向きでは、
#: ほかの関係と上限を分け、図と経路では後に回す。** 1つの府省や補助金に数千本が集まるので、
#: 同じ上限で述語の順に取ると、前から見せていた予算事業や支出を押し出す
SUBSIDY_PREDICATES: tuple[str, ...] = (
    "budget:awardedTo",
    "budget:chargedTo",
    "budget:grantingMinistry",
    "budget:inDisclosure",
    "budget:underProgram",
    "budget:usedByProject",
)


def _local_name(uri: str) -> str:
    """完全なURIから短い型名/述語名を取り出す(例: `{base}/def/org#Ministry` → "Ministry")。

    APIの消費者には完全なURIより短い名前の方が扱いやすく、完全な語彙は
    `/def/`でいつでも辿れる(そちらが正——設計書§5.7「オントロジー自体を
    公開成果物として扱う」)。
    """
    for sep in ("#", "/"):
        if sep in uri:
            candidate = uri.rsplit(sep, 1)[-1]
            if candidate:
                return candidate
    return uri


def _most_specific_type(local_names: Iterable[str]) -> str:
    names = list(dict.fromkeys(local_names))  # 順序を保ちつつ重複を除く
    if not names:
        return "unknown"
    return min(
        names,
        key=lambda n: (
            _TYPE_SPECIFICITY.index(n) if n in _TYPE_SPECIFICITY else len(_TYPE_SPECIFICITY)
        ),
    )


def _prefixes(base_uri: str) -> str:
    """`emit.py`の`_ns()`と同じ方式(ベースURIを直書きしない。設定から組み立てる)。"""
    return (
        "PREFIX skos: <http://www.w3.org/2004/02/skos/core#>\n"
        "PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>\n"
        "PREFIX prov: <http://www.w3.org/ns/prov#>\n"
        "PREFIX dcterms: <http://purl.org/dc/terms/>\n"
        f"PREFIX core: <{base_uri}/def/core#>\n"
        f"PREFIX org: <{base_uri}/def/org#>\n"
        f"PREFIX law: <{base_uri}/def/law#>\n"
        f"PREFIX budget: <{base_uri}/def/budget#>\n"
    )


def _value(row: Row, key: str) -> str | None:
    term = row.get(key)
    return term.value if term is not None else None


def _id_path(base_uri: str, iri: str) -> str:
    """完全IRIから`id_path`(`/entity/{id_path}`が受け取る経路形)を導出する。

    `get_entity_detail`が組み立てる`entity_uri`(`kgclient.canonical_iri`
    参照)の逆演算。**この関数1本だけを、`id`を組み立てるすべての箇所
    (`SearchHit`・関係の相手側の`EntityRef`・`EntityDetailResponse`、
    さらにモジュール外の`overview.MinistryBudget`)から呼ぶ**(裁定B59)。
    箇所ごとに剥がし処理を手書きすると、このプロジェクトの再発欠陥1
    (導出すべき値を手書きしている)そのものになる。

    **呼び出し箇所の個数はここに書かない(訂正。レビュー要修正10)。**
    以前この節は呼び出し箇所を「3つ」と数えて書いていたが、これは
    古くなった数字だった——箇所が増えるたびに更新が必要になり、更新を
    怠ると偽の主張が残る(この関数はその後、モジュール外の`overview.py`
    からも呼ばれるようになった)。**数えて書くのではなく、「idを組み立てる
    すべての箇所から呼ぶ」という規律だけを書く**——具体的にどこから呼ばれて
    いるかは、この関数名で検索すれば常に正確に分かる。

    **この関数が防ぐのは「同じ`id`に対して箇所ごとに違う剥がし処理を書く」
    ことだけである(訂正。裁定B69)。** 以前のこの節は「id_pathが食い違う
    経路を構造的に塞ぐ」と書いていたが、これは偽だった——`id`を組み立てる
    側(`entity_uri`)自体が誤っていれば、この関数はその誤りを検出も訂正も
    せず、誤った`id`から一貫して誤った`id_path`を導出するだけである。
    実際に裁定B69では、`get_entity_detail`が応答の`id`を素の文字列結合
    (`f"{base_uri}/id/{id_path}"`)で組み立てていたため、`%`を含む
    id_pathでは`id`自体がKGに存在しないIRIになり、この関数はそれをそのまま
    剥がしていた——`id`が`canonical_iri`(`kgclient.py`)を通って正しく
    組み立てられるようになった今、この関数は入力される`id`が正しくなった
    ぶんだけ、自動的に正しい`id_path`を導出する。**この関数自体は
    裁定B69で何も変えていない**——直したのは`id`を組み立てる側である。

    このKGの全エンティティは`uris.py`(`org_uri`・`law_uri`・`budget_uri`等)が
    `{base_uri}/id/...`の形でしか生成しない。この前提が崩れるIRI(ベースURI
    配下の`/id/`を持たない)が来るのはデータ不整合であり、黙って見かけの値
    (例: フルIRIそのもの)を返すよりも、ここで例外にして大きく失敗させる方が
    安全側の選択である(このプロジェクトが繰り返し扱う「報告が嘘をつく」
    欠陥型の入力側の鏡像——上の上限コメント参照)。
    """
    prefix = f"{base_uri}/id/"
    if not iri.startswith(prefix):
        raise ValueError(f"ベースURI配下の/id/を持たないIRIからid_pathを導出できない: {iri!r}")
    return iri[len(prefix) :]


# =============================================================================
# 検索
# =============================================================================


#: 略し方(「厚労省」)や書きかけの名前(「厚生労働」)で見つける型。**法人には広げない**
#: ——名前が数万件あり、字が順に現れるだけの無関係な名前に当たる。
_GOVERNMENT_TYPES: tuple[str, ...] = (
    "org:Ministry",
    "org:GovernmentOrgan",
    "org:AbolishedGovernmentOrgan",
)

#: 略した名前として扱う長さと字。1字では絞れず、長いものは略した名前ではない。
_ABBREVIATION = re.compile(r"[\u3041-\u30ff\u3400-\u9fff]{2,6}")


def _spellings(text: str) -> tuple[str, ...]:
    """同じ語の書き方(入力のまま・半角・全角)。小文字にそろえて返す。

    法人番号公表サイトの名前は英数字が全角(「NTTデータ」は無く、全角の
    「ＮＴＴデータ」がある)。SPARQLには全角と半角をそろえる関数が無いので、
    探す語のほうを両方の書き方にする。KGの名前は書き換えない。
    """
    half = unicodedata.normalize("NFKC", text)
    full = "".join(chr(ord(c) + 0xFEE0) if "!" <= c <= "~" else c for c in half)
    return tuple(dict.fromkeys(t.lower() for t in (text, half, full)))


#: 大文字と小文字をそろえた名前。**`BIND`で変数に置かない** —— 絞る前の全件に
#: 変数を足すことになり、本番のCPUの割り当てで検索が約2割遅くなった(裁定B143)。
_NAME = "LCASE(STR(?label))"


def _government_name_condition(q: str) -> str:
    """府省・国の機関の名前の書き出しか、その略し方に合うか(裁定B143)。

    **略称の対応表を持たない。** 「最初の字が同じで、残りの字が同じ順に現れる」
    だけを見る(厚労省 → **厚**生**労**働**省**)。名称を推測で補わずに済み、
    府省が増えても直す所が無い。
    """
    parts = [f"STRSTARTS({_NAME}, {sparql_string_literal(v)})" for v in _spellings(q)]
    half = unicodedata.normalize("NFKC", q)
    if _ABBREVIATION.fullmatch(half):
        parts.append(f"REGEX({_NAME}, {sparql_string_literal('^' + '.*'.join(half))})")
    return f"(?type IN ({', '.join(_GOVERNMENT_TYPES)}) && ({' || '.join(parts)}))"


def _build_search_query(base_uri: str, q: str, fetch_limit: int) -> str:
    """名前が一致する実体を、順位を付けて`fetch_limit`件まで返す(裁定B143)。

    順位は、0=名前そのもの、1=府省・国の機関の名前の書き出しか略し方、2=ほか。
    **同じ順位の中は名前の順のまま**にする。短い順や前方一致の順にすると、
    「医療」のような広い語の先頭100件が法人で埋まり、トップの地図から
    事業と法令が消える(2026-12-31の版で測った)。

    要約の材料(`OPTIONAL`)も、切る前に全部引く。起動時の温めが、この形を
    頼りに同じ領域を読む(裁定B67)。
    """
    values = " ".join(_SEARCHABLE_TYPES)
    words = q.split()
    if words:
        contains = " && ".join(
            "(" + " || ".join(f"CONTAINS({_NAME}, {sparql_string_literal(v)})" for v in _spellings(w)) + ")"
            for w in words
        )
        whole = " ".join(words)
        government = _government_name_condition(whole)
        names = ", ".join(sparql_string_literal(v) for v in _spellings(whole))
        filter_clause = f"FILTER(({contains}) || {government})"
        rank = f"IF({_NAME} IN ({names}), 0, IF({government}, 1, 2))"
    else:
        # 空の語は、温めが全部の名前に触れるために使う(`warmup.py`)。
        filter_clause, rank = "", "2"
    return _prefixes(base_uri) + f"""
SELECT ?entity ?type ?label ?lawNum ?prefectureName ?cityName ?fiscalYear ?ministryName WHERE {{
  VALUES ?type {{ {values} }}
  ?entity a ?type ; skos:prefLabel ?label .
  {filter_clause}
  BIND({rank} AS ?rank)
  OPTIONAL {{ ?entity law:lawNum ?lawNum }}
  OPTIONAL {{ ?entity org:prefectureName ?prefectureName }}
  OPTIONAL {{ ?entity org:cityName ?cityName }}
  OPTIONAL {{ ?entity budget:fiscalYear ?fiscalYear }}
  OPTIONAL {{ ?entity (budget:ministry|budget:grantingMinistry)/skos:prefLabel ?ministryName }}
}}
ORDER BY ?rank ?label DESC(?fiscalYear) ?entity
LIMIT {fetch_limit}
"""


def _derive_summary(
    type_local: str,
    law_num: str | None,
    prefecture_name: str | None,
    city_name: str | None,
    fiscal_year: str | None,
    ministry_name: str | None,
) -> str | None:
    """型ごとの要約の判断根拠。

    D-3ブリーフが例として挙げた3種をそのまま採用する
    (「法令なら法令番号、法人なら所在地、事業なら年度と府省」)。
    **理由**: いずれも各型が実データとして既に持つフィールド
    (`schema/law.yaml`のlawNum・`schema/org.yaml`のprefectureName/cityName・
    `schema/budget.yaml`のfiscalYear/ministry)からそのまま組み立てられる
    ——これらとは別に「要約」専用の文字列をどこかで新たに手書きすると
    「導出すべき値を手書きしている」(このプロジェクトの再発欠陥1)になる。
    """
    if type_local == "Law":
        return law_num
    if type_local in ("Organization", "GovernmentOrgan", "Ministry", "AbolishedGovernmentOrgan"):
        parts = [p for p in (prefecture_name, city_name) if p]
        return "".join(parts) if parts else None
    if type_local == "BudgetProject":
        if fiscal_year and ministry_name:
            return f"{fiscal_year}年度・{ministry_name}"
        if fiscal_year:
            return f"{fiscal_year}年度"
        return ministry_name
    if type_local == "SubsidyProgram":
        return ministry_name
    return None


@dataclass
class _SearchAccumulator:
    label: str | None = None
    types: list[str] = field(default_factory=list)
    law_num: str | None = None
    prefecture_name: str | None = None
    city_name: str | None = None
    fiscal_year: str | None = None
    ministry_name: str | None = None


def search_entities(client: KGClient, base_uri: str, q: str, limit: int) -> SearchResponse:
    """検索エンドポイントの本体。ルート(app.py)はこれを呼ぶだけにする。

    **`fetch_limit`を`limit`より大きく取る理由**: 同じentityが複数の型
    (`_TYPE_SPECIFICITY`参照)で重複してヒットすることがあるため、
    要求されたlimit件分の**異なる**entityを確実に確保するための安全域。
    実測では厚生労働省のような政府機関で最大2つの型が重複する
    (GovernmentOrgan/Ministry)ため2倍を安全域とした。**既知の限界**:
    これを超える重複(1entityが3つ以上の型で重複)が起きた場合、
    truncatedの判定を見誤る可能性がある(気になる点に記載)。

    **規模の限界(記録のみ。直さない——今回の範囲外)**: `_build_search_query`
    は`ORDER BY ?rank ?label ?entity`を持つため、LIMITの前に`_SEARCHABLE_TYPES`
    全体の`skos:prefLabel`を全走査する(裁定B60。`warmup.py`が温める領域も
    ここから導出する理由)。全文索引(Jena text/Lucene)を持たない現状の設計
    では、この1リクエストあたりの走査コストはKGの規模に対して線形に増える。
    """
    if q and not q.strip():
        # 空白だけでは探せない。全部の名前に一致したことにしない。
        return SearchResponse(query=q, results=[], limit=limit, truncated=False)
    fetch_limit = 2 * (limit + 1)
    rows = client.query(_build_search_query(base_uri, q, fetch_limit))

    order: list[str] = []
    acc: dict[str, _SearchAccumulator] = {}
    for row in rows:
        entity = row["entity"].value  # type: ignore[union-attr]
        type_local = _local_name(row["type"].value)  # type: ignore[union-attr]
        if entity not in acc:
            order.append(entity)
            acc[entity] = _SearchAccumulator(label=_value(row, "label"))
        a = acc[entity]
        a.types.append(type_local)
        a.law_num = a.law_num or _value(row, "lawNum")
        a.prefecture_name = a.prefecture_name or _value(row, "prefectureName")
        a.city_name = a.city_name or _value(row, "cityName")
        a.fiscal_year = a.fiscal_year or _value(row, "fiscalYear")
        a.ministry_name = a.ministry_name or _value(row, "ministryName")

    truncated = len(order) > limit
    kept = order[:limit]
    hits = []
    for entity in kept:
        a = acc[entity]
        type_local = _most_specific_type(a.types)
        summary = _derive_summary(
            type_local, a.law_num, a.prefecture_name, a.city_name, a.fiscal_year, a.ministry_name
        )
        hits.append(
            SearchHit(
                id=entity,
                id_path=_id_path(base_uri, entity),
                type=type_local,
                label=a.label,
                summary=summary,
            )
        )

    return SearchResponse(query=q, results=hits, limit=limit, truncated=truncated)


# =============================================================================
# エンティティ詳細
# =============================================================================

#: attributes・relationshipsどちらにも出さない述語(type・labelは専用フィールド
#: で別に返すため、汎用の辞書に重複させない)。
#: **relationships側にも要る理由(実装中に実際に踏んだ欠陥)**: `rdf:type`の
#: 目的語(例: `budget:BudgetProject`というオントロジーのクラスURI)はリテラル
#: ではないため、これを除外しないと「関係の相手」としてオントロジーのクラス
#: そのものを指す偽の関係(`type="unknown"`)が紛れ込む——実測で発生し、
#: `tests/test_api_entity.py`の関係数アサートが検出した
_TYPE_AND_LABEL_PREDICATES = frozenset({
    "http://www.w3.org/1999/02/22-rdf-syntax-ns#type",
    "http://www.w3.org/2004/02/skos/core#prefLabel",
})


def _build_own_type_query(base_uri: str, entity_iri: str) -> str:
    """エンティティ自身の型・表示名・見分けのための属性(裁定B108)。

    関係先(`_build_related_labels_query`)と**同じ節**を使う——詳細ページの
    見出しだけ「表示名なし」のまま残る、という食い違いを作らない。
    """
    describe = _describe_optional_clause().replace("?entity ", f"{entity_iri} ")
    return _prefixes(base_uri) + f"""
SELECT ?type ?label ?describePredicate ?describeValue WHERE {{
  {entity_iri} a ?type .
  OPTIONAL {{ {entity_iri} skos:prefLabel ?label }}
{describe}}}
"""


def _build_attributes_query(base_uri: str, entity_iri: str) -> str:
    """属性の値がどの名前付きグラフから来たかを`?g`で返す(裁定B82(4a))。

    **上限を付けない。** 属性はスキーマで決まる有限個の述語であり、
    関係(相手が別エンティティ、fan-outしうる)と違ってhairballの原因に
    ならない——上限は「データ依存で際限なく増えうるもの」にだけ効かせる、
    というD-3ブリーフの上限の趣旨(hairball防止)に合わせた区別。

    **出典を必須で結合しない(`_build_relationship_edges_query`とは異なる
    選択。ここが裁定B82(4a)でcontrollerが指摘した判断そのもの)**:

    `_build_relationship_edges_query`は出典を**必須で**結合している
    (`?g prov:wasDerivedFrom ?source ; ...`)。必須結合にすると、出典3項を
    持たないグラフの値は**黙って消える**——関係についてはこれを受け入れて
    いる(壊し確認のテストがその挙動を固定している。
    `tests/test_api_entity.py`の
    `test_entity_detail_relationships_disappear_if_provenance_is_removed`)。

    **属性ではこれを選ばない。** 属性が消えるのは関係が消えるより見えにくい
    ——利用者は「この事業には金額が入っていない」と欠落だと気づけないまま
    読んでしまう(controllerの裁定B82(4a)での指摘)。関係が1件消えても
    「この事業には支出先が1件少ない」程度にしか見えないのに対し、属性は
    エンティティそのものの記述が薄くなったように見え、しかも属性は
    そもそも1エンティティあたり少数(このKGでは数個)しかないため、
    1件の消失が全体に対して占める割合が大きい。

    **そのため`_build_relationship_edges_query`ではなく
    `_build_expansion_query`と同じ形(`GRAPH`句のみ・出典を結合しない)を
    採る。** 出典は最後に`_hydrate_graphs`で一度だけ引く
    (`_build_provenance_query`のdocstring参照。グラフは7本程度なので
    1本のクエリで足りる)。

    **実データでの確認(2026-09-02実測。Fuseki 884,052クアッド)**:
    メタデータ専用の`graph/provenance`自身を除く、実在する名前付きグラフ
    6本(houjin-bangou・houjin-bangou-payees・ministry-codes・egov-law・
    egov-law-data・rs-system)は**全6本が出典3項をすべて持っていた**——
    「出典3項を持たないグラフ」は現状のデータには1つも存在しない。
    **つまり今この選択と必須結合との間には、観測できる挙動差が無い。**
    それでも、将来出典3項を欠くグラフが増えても属性を黙って落とさない
    ための選択として、この形を採用する(必須結合は「今のデータでは安全」
    という理由だけでは正当化できない——将来のデータに対する規律の方を
    優先する)。
    """
    excluded = " , ".join(f"<{p}>" for p in sorted(_TYPE_AND_LABEL_PREDICATES))
    return _prefixes(base_uri) + f"""
SELECT ?p ?o ?g WHERE {{
  GRAPH ?g {{ {entity_iri} ?p ?o }}
  FILTER(isLiteral(?o))
  FILTER(?p NOT IN ({excluded}))
}}
ORDER BY ?p ?o ?g
"""


def _edge_pattern(entity_iri: str, direction: str) -> str:
    """関係1本のパターン。一覧と件数の2つのクエリが、同じ条件で数えるために共有する。"""
    triple = (
        f"GRAPH ?g {{ {entity_iri} ?p ?other }}\n  FILTER(!isLiteral(?other))"
        if direction == "outgoing"
        else f"GRAPH ?g {{ ?other ?p {entity_iri} }}"
    )
    excluded = " , ".join(f"<{p}>" for p in sorted(_TYPE_AND_LABEL_PREDICATES))
    return f"""{triple}
  FILTER(?p NOT IN ({excluded}))
  ?g prov:wasDerivedFrom ?source ;
     prov:generatedAtTime ?fetchedOn ;
     dcterms:rights ?license ."""


#: 相手のレビューシートの年度。新しい順に並べる(裁定B137)。予算事業・支出などのURIは
#: `/id/budget/{シート年度}/…`(`uris.budget_uri`)で、それ以外の相手では空文字になる。
#: URIの順のままだと古い年度が先に並び、府省のように相手が多い記録では、上限で切った
#: あとに新しい年度が1件も残らない。**`budget:fiscalYear`を結合して引かない** ——
#: 支出は自分と事業の両方に年度を持つので、同じ関係が2行になる
_NEWEST_SHEET_FIRST = 'DESC(SUBSTR(STRAFTER(STR(?other), "/id/budget/"), 1, 4))'


def _build_relationship_edges_query(
    base_uri: str, entity_iri: str, direction: str, fetch_limit: int
) -> str:
    """関係を1方向だけ引く。**向きごとに別の上限を掛ける**(裁定B121)。

    以前は両方向を1本のUNIONにまとめ、1つのLIMITで切っていた。
    "incoming" が "outgoing" より前に並ぶので、入ってくる関係が上限に
    達すると、所管府省や根拠法令が1件も返らず、画面が「記録されていません」
    と事実と違うことを書いた。`fetch_limit`は必須の引数にし、片方だけ
    上限を付け忘れることを防ぐ。

    入ってくる補助金等の関係は含めない(`_build_subsidy_edges_query` が取る)。
    """
    apart = (
        f"FILTER(?p NOT IN ({', '.join(SUBSIDY_PREDICATES)}))" if direction == "incoming" else ""
    )
    return _prefixes(base_uri) + f"""
SELECT ("{direction}" AS ?direction) ?p ?other ?g ?source ?fetchedOn ?license WHERE {{
  {_edge_pattern(entity_iri, direction)}
  {apart}
}}
ORDER BY ?p {_NEWEST_SHEET_FIRST} ?other ?g
LIMIT {fetch_limit}
"""


def _build_subsidy_edges_query(base_uri: str, entity_iri: str, fetch_limit: int) -> str:
    """入ってくる補助金等の関係(裁定B144)。

    交付決定は新しい年度から、同じ年度では額の大きい順に取る。府省では、資料、補助金等、
    科目の順に取る。
    """
    return _prefixes(base_uri) + f"""
SELECT ("incoming" AS ?direction) ?p ?other ?g ?source ?fetchedOn ?license WHERE {{
  VALUES ?p {{ {" ".join(SUBSIDY_PREDICATES)} }}
  GRAPH ?g {{ ?other ?p {entity_iri} }}
  ?g prov:wasDerivedFrom ?source ;
     prov:generatedAtTime ?fetchedOn ;
     dcterms:rights ?license .
  OPTIONAL {{ ?other budget:awardAmount ?amount }}
  OPTIONAL {{ ?other skos:prefLabel ?name }}
  OPTIONAL {{ ?other budget:coveredPeriod ?period }}
  BIND(SUBSTR(STRAFTER(STR(?other), "/id/subsidy-award/"), 1, 4) AS ?year)
  BIND(IF(BOUND(?period), 0, IF(CONTAINS(STR(?other), "/id/subsidy-program/"), 1, 2)) AS ?kind)
}}
ORDER BY ?p DESC(?year) ?kind DESC(?amount) DESC(?period) ?name ?other ?g
LIMIT {fetch_limit}
"""


def _build_award_query(base_uri: str, uris: Iterable[str]) -> str:
    values = " ".join(f"<{u}>" for u in uris)
    return _prefixes(base_uri) + f"""
SELECT ?award ?amount ?before ?decidedOn ?program ?programName ?recipient ?recipientName WHERE {{
  VALUES ?award {{ {values} }}
  ?award budget:awardAmount ?amount ;
         budget:underProgram ?program ;
         budget:awardedTo ?recipient .
  OPTIONAL {{ ?award budget:amountBeforeChange ?before }}
  OPTIONAL {{ ?award budget:decidedOn ?decidedOn }}
  OPTIONAL {{ ?program skos:prefLabel ?programName }}
  OPTIONAL {{ ?recipient skos:prefLabel ?recipientName }}
}}
"""


def _subsidy_awards(client: KGClient, base_uri: str, uris: Iterable[str]) -> dict[str, AwardSummary]:
    """交付決定の中身。名前を持たないので、一覧に金額だけが並ばないように添える。"""
    wanted = sorted(uris)
    if not wanted:
        return {}
    found: dict[str, AwardSummary] = {}
    for row in client.query(_build_award_query(base_uri, wanted)):
        award, program, recipient = (_value(row, k) or "" for k in ("award", "program", "recipient"))
        before = _value(row, "before")
        # 同じ法人の名前は、複数のグラフにあっても1つの値なので、行は増えない。
        # 名前が2つある法人があっても、最初の1つに決める
        found.setdefault(award, AwardSummary(
            amount=int(_value(row, "amount") or 0),
            amount_before_change=None if before is None else int(before),
            decided_on=_value(row, "decidedOn"),
            program=NamedLink(id_path=_id_path(base_uri, program), label=_value(row, "programName")),
            recipient=NamedLink(id_path=_id_path(base_uri, recipient), label=_value(row, "recipientName")),
        ))
    return found


def _build_incoming_totals_query(base_uri: str, entity_iri: str) -> str:
    """入ってくる関係の件数を、述語と相手の型の組ごとに数える(裁定B121)。

    相手が複数の型を持つと、型ごとに数えたときに重複する。関係1本ごとに
    型をまとめてから数え、どの型の下に置くかは`_most_specific_type`に任せる
    (`relationships`の分け方と同じ規則にするため)。
    """
    return _prefixes(base_uri) + f"""
SELECT ?p ?types (COUNT(*) AS ?n) WHERE {{
  SELECT ?p ?other ?g (GROUP_CONCAT(DISTINCT STR(?t); separator=" ") AS ?types) WHERE {{
    {_edge_pattern(entity_iri, "incoming")}
    OPTIONAL {{ ?other a ?t }}
  }}
  GROUP BY ?p ?other ?g
}}
GROUP BY ?p ?types
"""


def _incoming_totals(client: KGClient, base_uri: str, entity_iri: str) -> list[IncomingTotal]:
    counts: dict[tuple[str, str], int] = {}
    for row in client.query(_build_incoming_totals_query(base_uri, entity_iri)):
        predicate = _value(row, "p")
        if predicate is None:  # 1件も無いとき、集計は空の1行を返しうる
            continue
        types = [_local_name(t) for t in (_value(row, "types") or "").split()]
        key = (_local_name(predicate), _most_specific_type(types))
        counts[key] = counts.get(key, 0) + int(_value(row, "n") or 0)
    return [
        IncomingTotal(predicate=predicate, type=type_name, total=total)
        for (predicate, type_name), total in sorted(counts.items())
    ]


def _build_related_labels_query(base_uri: str, uris: Iterable[str]) -> str:
    """型・表示名と、**表示名が無い型を見分けるための属性**を1回で引く。

    `?describePredicate`/`?describeValue` を足したのは裁定B108。
    **別クエリにしない**: `_hydrate_entity_refs` のdocstringが言う
    「同じことを3箇所で別々に書かない」がそのまま当てはまる
    (近傍・詳細・パスの3経路がこの1本を通る)。

    宣言(`IDENTIFYING_PREDICATES`)が空なら OPTIONAL 自体を出さない
    ——空の `VALUES` はSPARQLの構文として成立しない。
    """
    values = " ".join(f"<{u}>" for u in uris)
    describe = _describe_optional_clause()
    return _prefixes(base_uri) + f"""
SELECT ?entity ?type ?label ?describePredicate ?describeValue WHERE {{
  VALUES ?entity {{ {values} }}
  OPTIONAL {{ ?entity a ?type }}
  OPTIONAL {{ ?entity skos:prefLabel ?label }}
{describe}}}
"""


def _describe_optional_clause() -> str:
    """見分けのための属性を引く OPTIONAL 節。宣言が空なら空文字列。"""
    if not IDENTIFYING_PREDICATES:
        return ""
    curies = " ".join(f"({curie})" for curie in sorted(set(IDENTIFYING_PREDICATES.values())))
    return f"""  OPTIONAL {{
    VALUES (?describePredicate) {{ {curies} }}
    ?entity ?describePredicate ?describeValue .
  }}
"""


def get_entity_detail(
    client: KGClient, base_uri: str, id_path: str, limit: int
) -> EntityDetailResponse | None:
    """エンティティ詳細エンドポイントの本体。存在しなければ`None`(呼び出し側が404にする)。"""
    # **素の文字列結合(f"{base_uri}/id/{id_path}")にしない(裁定B69)。**
    # id_pathはFastAPI/Starletteが既に1回URLデコードした生文字列であり、
    # %を含むIDでは素の結合とcanonical_iri(再エンコードする)が分岐する
    # ——応答のidがKGに存在しないIRIになる欠陥だった。応答のid(entity_uri)
    # とSPARQLクエリ(entity_iri)の両方をcanonical_iri/sparql_iri(内部で
    # canonical_iriを呼ぶだけ)という同じ1本の関数経由にすることで、
    # 二度と分岐しないようにする(kgclient.canonical_iriのdocstring参照)。
    entity_uri = canonical_iri(base_uri, id_path)
    entity_iri = sparql_iri(base_uri, id_path)

    own_rows = client.query(_build_own_type_query(base_uri, entity_iri))
    if not own_rows:
        return None
    own_types = [_local_name(_value(r, "type")) for r in own_rows if _value(r, "type")]
    own_label = next((_value(r, "label") for r in own_rows if _value(r, "label")), None)
    type_local = _most_specific_type(own_types)
    # 見分けのための属性(裁定B108)。関係先と**同じ規則**を通すので、
    # 一覧では見分けられるのに詳細の見出しだけ「表示名なし」になる、
    # という食い違いが起きない。
    own_describes: dict[str, str] = {}
    for row in own_rows:
        _collect_describing(row, own_describes)

    attribute_rows = client.query(_build_attributes_query(base_uri, entity_iri))
    attributes: dict[str, list[AttributeValue]] = {}
    # **同じ(述語, 値)の組は1行にまとめ、主張するグラフを`graphs`に集める。**
    # ここで複製すると、複数ソースが同じ事実を持つだけで「別々の値が2つ
    # ある」ように見えてしまう(`AttributeValue`のdocstring参照)。
    _attr_rows_by_key: dict[tuple[str, str], AttributeValue] = {}
    for row in attribute_rows:
        pred = _local_name(_value(row, "p"))
        value = _value(row, "o")
        if value is None:
            continue
        graph = _value(row, "g") or ""
        key = (pred, value)
        attr_value = _attr_rows_by_key.get(key)
        if attr_value is None:
            attr_value = AttributeValue(value=value, graphs=[])
            _attr_rows_by_key[key] = attr_value
            attributes.setdefault(pred, []).append(attr_value)
        if graph and graph not in attr_value.graphs:
            attr_value.graphs.append(graph)

    # **`limit`は入ってくる関係にだけ効く(裁定B121)。** 出ていく関係は
    # そのエンティティ自身の記述で、公開中のKGでは最大15本しか無い。
    # それでも無制限にはせず、APIの最大件数で止める。
    outgoing_rows = client.query(
        _build_relationship_edges_query(
            base_uri, entity_iri, "outgoing", ENTITY_RELATIONSHIPS_MAX_LIMIT + 1
        )
    )
    incoming_rows = client.query(
        _build_relationship_edges_query(base_uri, entity_iri, "incoming", limit + 1)
    )
    subsidy_rows = client.query(_build_subsidy_edges_query(base_uri, entity_iri, limit + 1))
    truncated = (
        len(incoming_rows) > limit
        or len(subsidy_rows) > limit
        or len(outgoing_rows) > ENTITY_RELATIONSHIPS_MAX_LIMIT
    )
    kept_edges = (
        outgoing_rows[:ENTITY_RELATIONSHIPS_MAX_LIMIT] + incoming_rows[:limit] + subsidy_rows[:limit]
    )

    related_uris = {_value(r, "other") for r in kept_edges if _value(r, "other")}
    related_refs = _hydrate_entity_refs(client, base_uri, related_uris)

    relationships: dict[str, list[Relationship]] = {}
    # **出典を辺ごとに複製せず、グラフのキーで参照する**(D-4の裁定2)。
    # 同じグラフ由来の辺が違う出典を主張することが構造的に不可能になり、
    # かつ同じ4つの文字列を辺の数だけ送らなくなる(決定#33: 件数上限は
    # 外向き通信量のコスト対策でもある)。`models.py`の`Relationship.graph`参照
    graphs: dict[str, Provenance] = {}
    for row in kept_edges:
        other = _value(row, "other")
        if other is None:
            continue
        related_ref = related_refs.get(other) or _unknown_entity_ref(base_uri, other)
        related_type = related_ref.type
        graph = _value(row, "g") or ""
        if graph and graph not in graphs:
            graphs[graph] = Provenance(
                graph=graph,
                source=_value(row, "source") or "",
                fetched_on=_value(row, "fetchedOn") or "",
                license=_value(row, "license") or "",
            )
        rel = Relationship(
            predicate=_local_name(_value(row, "p")),
            direction=_value(row, "direction") or "outgoing",
            related=related_ref,
            graph=graph,
        )
        # **型別にグループ化する(D-3ブリーフ)。** キーは相手側エンティティの
        # 型——「所管府省」と「根拠法令」のような述語別ではなく、Law/
        # Ministry/Expenditureのような相手の型別に束ねる方が、型別レイアウト
        # (仕様§9.2)のUIパネル構成に直接使える
        relationships.setdefault(related_type, []).append(rel)

    # **属性が参照するグラフの出典を、最後に一度だけ引く。**
    # 関係の出典クエリ(`_build_relationship_edges_query`)は必須結合なので
    # `graphs`に既に3項が揃っている——属性は必須結合していない
    # (`_build_attributes_query`のdocstring参照)ため、まだ引けていない
    # グラフだけを`_hydrate_graphs`で追加で引く(`get_neighborhood`・
    # `find_path`と同じ「探索は軽く・出典は最後に一度だけ」という形)。
    attribute_graph_uris = {g for values in attributes.values() for av in values for g in av.graphs}
    missing_graph_uris = attribute_graph_uris - graphs.keys()
    if missing_graph_uris:
        graphs.update(_hydrate_graphs(client, base_uri, missing_graph_uris))

    return EntityDetailResponse(
        id=entity_uri,
        # `id_path`引数をそのまま使わず、`_id_path`で`entity_uri`から再導出する
        # (裁定B59)。ただし`_id_path`が防ぐのは箇所ごとの手書きのばらつき
        # だけで、`entity_uri`自体が誤っていれば`id_path`も一貫して誤ったまま
        # 導出される(裁定B69の訂正。queries.pyの`_id_path`docstring参照)。
        # `entity_uri`を`canonical_iri`(kgclient.py)から組み立てることが、
        # 裁定B69での実際の修正(このEntityDetailResponse呼び出しの直前)。
        id_path=_id_path(base_uri, entity_uri),
        type=type_local,
        label=own_label,
        described_by=_describing_value(type_local, own_label, own_describes),
        attributes=attributes,
        relationships=relationships,
        graphs=graphs,
        subsidy_awards=_subsidy_awards(
            client, base_uri, (r.id for r in related_refs.values() if r.type == "SubsidyAward")
        ),
        incoming_totals=_incoming_totals(client, base_uri, entity_iri),
        relationships_limit=limit,
        relationships_truncated=truncated,
    )


# =============================================================================
# 共通: ノードの型・ラベルの取得と、出典の取得
# =============================================================================


def _unknown_entity_ref(base_uri: str, uri: str) -> EntityRef:
    """型もラベルも引けなかったIRIの`EntityRef`。

    **黙って落とさない。** KGに`rdf:type`が無いIRIが関係の相手側に現れること
    はありうる(隔離されたソースの残骸など)——応答から消すと利用者には
    「そこには何も無い」と見えるので、`type="unknown"`として出す。
    """
    return EntityRef(id=uri, id_path=_id_path(base_uri, uri), type="unknown", label=None)


def _hydrate_entity_refs(
    client: KGClient, base_uri: str, uris: Iterable[str]
) -> dict[str, EntityRef]:
    """IRIの集合に対して型とラベルを**1回のクエリ**で引き、`EntityRef`にする。

    **1本にまとめる理由**: エンティティ詳細・近傍サブグラフ・パス探索の
    3箇所が同じことをする。箇所ごとに書くと、`id_path`の導出や「型は最も
    具体的なもの1つ」(`_most_specific_type`)の規則がばらつく——
    **裁定B59とB69がまさにその族の欠陥だった**(同じ値を2つの規則で作る)。
    """
    wanted = sorted({u for u in uris if u})
    if not wanted:
        return {}
    rows = client.query(_build_related_labels_query(base_uri, wanted))
    acc: dict[str, tuple[list[str], str | None, dict[str, str]]] = {}
    for row in rows:
        uri = _value(row, "entity")
        if uri is None:
            continue
        types, label, describes = acc.get(uri, ([], None, {}))
        type_uri = _value(row, "type")
        # **同じ型を2度入れない。** 見分け用のOPTIONALを足した分、1つの
        # エンティティにつき行数が増える(型×値の組で返る)ため、素に
        # appendすると型が重複する(裁定B108)。
        if type_uri:
            type_local = _local_name(type_uri)
            if type_local not in types:
                types.append(type_local)
        label = label or _value(row, "label")
        _collect_describing(row, describes)
        acc[uri] = (types, label, describes)
    out: dict[str, EntityRef] = {}
    for uri, (types, label, describes) in acc.items():
        type_local = _most_specific_type(types)
        out[uri] = EntityRef(
            id=uri,
            id_path=_id_path(base_uri, uri),
            type=type_local,
            label=label,
            described_by=_describing_value(type_local, label, describes),
        )
    return out


def _collect_describing(row: Row, into: dict[str, str]) -> None:
    """1行から `?describePredicate`/`?describeValue` を拾う(裁定B108)。

    **先に来た値を優先する。** 同じ述語が複数値を持つ実データは今のところ
    無いが、あったときに行順で結果が揺れるより、最初の1つに固定した方が
    応答が決定的になる。
    """
    predicate_uri = _value(row, "describePredicate")
    value = _value(row, "describeValue")
    if not predicate_uri or value is None or value == "":
        return
    into.setdefault(_local_name(predicate_uri), value)


def _describing_value(
    type_local: str, label: str | None, describes: dict[str, str]
) -> DescribingValue | None:
    """表示名が無い型について、宣言した述語の値を返す(裁定B108)。

    **表示名がある型には付けない。** 「`label`が`None`のときだけ入る」と
    いう契約にしておくと、消費側が「名前があるのに見分け属性も出ている」
    という曖昧な状態を扱わなくて済む。
    """
    if label is not None:
        return None
    curie = IDENTIFYING_PREDICATES.get(type_local)
    if curie is None:
        return None
    predicate = curie.split(":", 1)[1]
    value = describes.get(predicate)
    if value is None:
        return None
    return DescribingValue(predicate=predicate, value=value)


def _build_provenance_query(base_uri: str, graph_uris: Iterable[str]) -> str:
    """名前付きグラフの集合に対して出典を**1回のクエリ**で引く。

    **探索の途中で出典を結合しない**(D-4)。`_build_relationship_edges_query`
    は出典を**必須で**結合しているため、`prov:wasDerivedFrom`等を持たない
    グラフの辺は**黙って消える**——エンティティ詳細の契約としてはそれでよいが
    (壊し確認のテストがその挙動を固定している)、**連結性の探索では
    辺が消えると経路が見つからなくなる。** そのため探索は軽いクエリ
    (`?direction ?p ?other ?g`だけ)で行い、出典は**最後に一度だけ**引く。
    グラフは7本程度なので1本のクエリで足りる。
    """
    values = " ".join(f"<{g}>" for g in sorted({g for g in graph_uris if g}))
    return _prefixes(base_uri) + f"""
SELECT ?g ?source ?fetchedOn ?license WHERE {{
  VALUES ?g {{ {values} }}
  ?g prov:wasDerivedFrom ?source ;
     prov:generatedAtTime ?fetchedOn ;
     dcterms:rights ?license .
}}
"""


def _hydrate_graphs(
    client: KGClient, base_uri: str, graph_uris: Iterable[str]
) -> dict[str, Provenance]:
    """グラフのキー → 出典のマップを作る(D-4の裁定2の正規化形)。

    **出典が引けなかったグラフも、キーだけは残さない** ——
    `models.py`が「応答に現れるすべての`graph`が`graphs`に存在する」と
    宣言しているため、引けなかったものは空文字列の`Provenance`で埋める。
    **黙って欠かすと消費者がキーの不在を扱わなければならなくなる。**
    """
    wanted = sorted({g for g in graph_uris if g})
    if not wanted:
        return {}
    rows = client.query(_build_provenance_query(base_uri, wanted))
    found: dict[str, Provenance] = {}
    for row in rows:
        g = _value(row, "g")
        if g is None:
            continue
        found[g] = Provenance(
            graph=g,
            source=_value(row, "source") or "",
            fetched_on=_value(row, "fetchedOn") or "",
            license=_value(row, "license") or "",
        )
    for g in wanted:
        if g not in found:
            # **引けなかったことを`available=False`で明示する。**
            # 空文字列だけを返すと「出典が無い」ことを黙って隠すことになり、
            # 仕様§9.2に対してUIが空のリンクを描く(`models.py`の
            # `Provenance.available`のdocstring参照。タスクレビューの指摘)
            found[g] = Provenance(
                graph=g, source="", fetched_on="", license="", available=False
            )
    return found


# =============================================================================
# 近傍サブグラフとパス探索(D-4。仕様§9.1の残る2用途)
# =============================================================================

#: 深さは**1か2のみ**。仕様§9.1が「指定ノードから深さ1-2のノード/エッジ」と
#: 書いている。3以上は拒否する(黙って2に丸めない——上のlimitの節と同じ理由)。
NEIGHBORHOOD_DEFAULT_DEPTH = 1
NEIGHBORHOOD_MAX_DEPTH = 2

#: 総ノード数・総エッジ数の上限。Sigma.js(仕様§9.2)で一画面に描いて
#: 意味が読める規模を既定にし、上限はその5倍に置いた。**「全体グラフの
#: 一括表示は実装しない」(§9.2)ため、上限を大きくする動機が無い。**
NEIGHBORHOOD_DEFAULT_NODE_LIMIT = 100
NEIGHBORHOOD_MAX_NODE_LIMIT = 500
NEIGHBORHOOD_DEFAULT_EDGE_LIMIT = 200
NEIGHBORHOOD_MAX_EDGE_LIMIT = 1000

#: **1ノードあたりの分岐数の上限。総数の上限だけでは足りない。**
#: 実データの府省は数千の辺を持つ(支出73,919件が事業と府省に集まる)——
#: 深さ2で総数上限だけを掛けると、**ハブ1個の隣接だけで上限を食い潰し、
#: 他の方向が1つも見えない**。利用者には「そこには何も無い」と見える
#: (このプロジェクトが繰り返し扱う「報告が嘘をつく」型)。
NEIGHBORHOOD_DEFAULT_FANOUT_LIMIT = 25
NEIGHBORHOOD_MAX_FANOUT_LIMIT = 100

#: パス探索の深さ。**法令↔法人の経路は「法令→府省→事業→支出→法人」で
#: 4ホップ**(設計書§1.2(C)の縦スライスそのもの)なので、既定を4に置いた。
#: 上限6は、その縦スライスに1〜2ホップの寄り道が入っても届く余裕。
PATH_DEFAULT_MAX_DEPTH = 4
PATH_MAX_MAX_DEPTH = 6

#: **訪問ノード数の予算**(hairball防止をAPI側で保証する。仕様§9.1)。
#: 双方向BFSなので、両側の訪問数の合計に効く。
PATH_DEFAULT_VISIT_BUDGET = 400
PATH_MAX_VISIT_BUDGET = 2000

#: パス探索の1ノードあたりの分岐数の上限。**これが効くと探索は不完全になり、
#: `exhaustive`は真になれない**(切ったのに「尽くした」と言うのは嘘である)。
PATH_DEFAULT_FANOUT_LIMIT = 50
PATH_MAX_FANOUT_LIMIT = 200


def _build_expansion_query(base_uri: str, entity_iri: str, fanout_limit: int) -> str:
    """1ホップ分の辺を**両方向**取る軽いクエリ(出典を結合しない)。

    **`_build_relationship_edges_query`を流用しない理由(2つ)**:

    **(1) あちらは出典を必須で結合している。** `?g prov:wasDerivedFrom ...`が
    OPTIONALでないため、**出典3項を持たないグラフの辺は黙って消える。**
    エンティティ詳細の契約としてはそれでよい(壊し確認のテストがその挙動を
    固定している)が、**連結性の探索で辺が消えると経路が見つからなくなる。**

    **(2) 探索中の出典の結合は無駄である。** 出典は最後に一度だけ引けばよい
    (`_hydrate_graphs`。グラフは7本程度)——D-4の裁定2で出典を正規化した
    ことが、ここで効いている。

    **目的語をベースURI配下の`/id/`名前空間に明示的に限定する。**
    `!isLiteral`だけでは語彙の項(`/def/`)や外部IRIも通る——
    実測では現状`/def/`を指すのは`rdf:type`だけ(除外済み)で等価だが、
    **規則として名前空間で縛る方が将来のデータに対して安全**である。
    """
    excluded = " , ".join(f"<{p}>" for p in sorted(_TYPE_AND_LABEL_PREDICATES))
    return _prefixes(base_uri) + f"""
SELECT ?direction ?p ?other ?g WHERE {{
  {{
    GRAPH ?g {{ {entity_iri} ?p ?other }}
    BIND("outgoing" AS ?direction)
  }} UNION {{
    GRAPH ?g {{ ?other ?p {entity_iri} }}
    BIND("incoming" AS ?direction)
  }}
  FILTER(?p NOT IN ({excluded}))
  FILTER(isIRI(?other))
  FILTER(STRSTARTS(STR(?other), "{base_uri}/id/"))
  BIND(?direction = "incoming" && ?p IN ({", ".join(SUBSIDY_PREDICATES)}) AS ?later)
}}
ORDER BY ?later ?direction ?p {_NEWEST_SHEET_FIRST} ?other
LIMIT {fanout_limit + 1}
"""


@dataclass(frozen=True)
class _Hop:
    """探索中の1本の辺。`GraphEdge`にする前の内部表現。"""

    source: str
    target: str
    predicate: str
    graph: str

    def other_than(self, uri: str) -> str:
        return self.target if self.source == uri else self.source


def _expand(
    client: KGClient, base_uri: str, uri: str, fanout_limit: int
) -> tuple[list[_Hop], bool]:
    """1ノードの隣接を取る。戻り値は`(辺, 分岐数の上限で切ったか)`。

    **フロンティアをVALUESで束ねて1クエリにしない。** 束ねると1つのLIMITが
    全体に効き、**ハブが予算を食い潰して他のノードが1本も寄与できない**
    ——それは仕様§9.1が「API側で保証する」と定めたhairball防止の失敗そのもの
    である。**1ノード1クエリにすれば、1ノードあたりの分岐数の上限が
    構造から出てくる。** 束ねるのは後の最適化であって最初の形ではない。
    """
    # **`sparql_iri`を使わない。** `uri`はSPARQLの結果として受け取った
    # **既に正準形の**完全IRIであり、`_id_path`で剥がして`sparql_iri`に渡すと
    # **セグメントごとに再エンコードされて二重エンコードになる**
    # (`%E5%8E%9A` -> `%25E5%258E%259A`)——D-4の実装中に実際に踏み、
    # `%`を含むノード(厚生省)の辺が1本も見つからなかった。
    # 裁定B59・B69と同じ族(同じ値を2つの規則で作る)が1層深いところにあった。
    # 使い分けの規則は`kgclient.sparql_iri_for_canonical_uri`のdocstringにある
    iri = sparql_iri_for_canonical_uri(uri)
    rows = client.query(_build_expansion_query(base_uri, iri, fanout_limit))
    truncated = len(rows) > fanout_limit
    hops: list[_Hop] = []
    for row in rows[:fanout_limit]:
        other = _value(row, "other")
        predicate = _value(row, "p")
        if other is None or predicate is None:
            continue
        outgoing = (_value(row, "direction") or "outgoing") == "outgoing"
        hops.append(
            _Hop(
                source=uri if outgoing else other,
                target=other if outgoing else uri,
                predicate=_local_name(predicate),
                graph=_value(row, "g") or "",
            )
        )
    return hops, truncated


def _entity_exists(client: KGClient, base_uri: str, id_path: str) -> EntityRef | None:
    """エンティティが存在すれば`EntityRef`を返す。無ければ`None`(呼び出し側が404)。"""
    iri = sparql_iri(base_uri, id_path)
    rows = client.query(_build_own_type_query(base_uri, iri))
    if not rows:
        return None
    uri = canonical_iri(base_uri, id_path)
    types = [_local_name(_value(r, "type")) for r in rows if _value(r, "type")]
    label = next((_value(r, "label") for r in rows if _value(r, "label")), None)
    return EntityRef(
        id=uri, id_path=_id_path(base_uri, uri), type=_most_specific_type(types), label=label
    )


def get_neighborhood(
    client: KGClient,
    base_uri: str,
    id_path: str,
    depth: int,
    node_limit: int,
    edge_limit: int,
    fanout_limit: int,
) -> NeighborhoodResponse | None:
    """近傍サブグラフの本体。存在しなければ`None`(呼び出し側が404にする)。"""
    center = _entity_exists(client, base_uri, id_path)
    if center is None:
        return None

    seen_nodes: dict[str, None] = {center.id: None}  # 挿入順を保つ集合
    hops: dict[_Hop, None] = {}  # 同じ辺が両端から2回出るので重複を除く
    fanout_truncated_nodes: list[str] = []
    nodes_truncated = False
    edges_truncated = False

    frontier = [center.id]
    for _level in range(depth):
        next_frontier: list[str] = []
        for node in frontier:
            if len(hops) >= edge_limit:
                edges_truncated = True
                break
            node_hops, hit_fanout = _expand(client, base_uri, node, fanout_limit)
            if hit_fanout:
                fanout_truncated_nodes.append(node)
            for hop in node_hops:
                if hop in hops:
                    continue
                if len(hops) >= edge_limit:
                    edges_truncated = True
                    break
                # **相手ノードを受け入れられるかを、辺を確定する前に決める。**
                #
                # 以前はここで先に `hops[hop] = None` していた —— `node_limit` に
                # 達すると**`nodes` に無いノードを指す辺が残った**(ダングリング
                # エッジ)。実証: ハブが6辺・node_limit=2 のとき nodes 2件に対して
                # edges 6件が返り、そのうち5件の端点が nodes に存在しなかった。
                # **`nodes_truncated` は正直に真を返していたのに、返したグラフ
                # 自体が壊れていた** —— D-5が `edges.source`/`target` は常に
                # `nodes` にある前提で描画すると破綻する。
                #
                # **不変条件: 応答のすべての辺の source と target が nodes にある。**
                # (`tests/test_api_graph.py` が上限の組み合わせを掃いて検査する)
                other = hop.other_than(node)
                if other not in seen_nodes:
                    if len(seen_nodes) >= node_limit:
                        # **ノード数の上限で相手を入れられないので、辺も入れない。**
                        # 切ったこと自体は `nodes_truncated` が伝える
                        # (`edges_truncated` はエッジ数の上限で切ったときだけ真に
                        # する —— 「返した nodes の間の辺は全部ある」という意味を
                        # 保つため)
                        nodes_truncated = True
                        continue
                    seen_nodes[other] = None
                    next_frontier.append(other)
                hops[hop] = None
        frontier = next_frontier
        if not frontier:
            break

    refs = _hydrate_entity_refs(client, base_uri, seen_nodes)
    nodes = [refs.get(uri) or _unknown_entity_ref(base_uri, uri) for uri in seen_nodes]
    edges = [
        GraphEdge(source=h.source, target=h.target, predicate=h.predicate, graph=h.graph)
        for h in hops
    ]
    return NeighborhoodResponse(
        center=center,
        depth=depth,
        nodes=nodes,
        edges=edges,
        graphs=_hydrate_graphs(client, base_uri, (h.graph for h in hops)),
        node_limit=node_limit,
        edge_limit=edge_limit,
        fanout_limit=fanout_limit,
        nodes_truncated=nodes_truncated,
        edges_truncated=edges_truncated,
        fanout_truncated_nodes=sorted(set(fanout_truncated_nodes)),
    )


def find_path(
    client: KGClient,
    base_uri: str,
    from_path: str,
    to_path: str,
    max_depth: int,
    visit_budget: int,
    fanout_limit: int,
) -> PathResponse | None:
    """パス探索の本体。両端のどちらかが存在しなければ`None`(呼び出し側が404)。

    **SPARQLの可変長パス(`*`/`+`)を使わない。** あれは「到達可能か」しか
    返さず、**経路そのものを返さない** ——仕様§9.1が要求するのは
    「2エンティティ間の**経路**」である。884,052クアッドに対する無制限の
    列挙は危険なので、**API層で境界付きの双方向BFS**を行う。

    **辺の向きを無視して探索する(`undirected=True`)。**
    実測: `UnresolvedReference`は出る辺771本・**入る辺0本**、
    `Expenditure`の`project`は法令↔法人の経路にとって「逆向き」——
    **向きを守って探索するとほとんど何も見つからない。**
    """
    start = _entity_exists(client, base_uri, from_path)
    goal = _entity_exists(client, base_uri, to_path)
    if start is None or goal is None:
        return None

    # 各側で「そのノードへ来た辺」を覚える(経路の復元用)
    came: tuple[dict[str, _Hop | None], dict[str, _Hop | None]] = (
        {start.id: None},
        {goal.id: None},
    )
    frontiers: tuple[list[str], list[str]] = ([start.id], [goal.id])
    visited = {start.id, goal.id}
    fanout_truncated = False
    searched_depth = 0
    budget_exhausted = False
    meeting: str | None = None

    if start.id == goal.id:
        meeting = start.id

    while meeting is None and searched_depth < max_depth:
        # 小さい方のフロンティアを広げる(双方向BFSの定石。訪問数を抑える)
        side = 0 if len(frontiers[0]) <= len(frontiers[1]) else 1
        if not frontiers[side]:
            break
        searched_depth += 1
        next_frontier: list[str] = []
        for node in frontiers[side]:
            if len(visited) >= visit_budget:
                budget_exhausted = True
                break
            node_hops, hit_fanout = _expand(client, base_uri, node, fanout_limit)
            if hit_fanout:
                fanout_truncated = True
            for hop in node_hops:
                other = hop.other_than(node)
                if other in came[side]:
                    continue
                came[side][other] = hop
                if other in came[1 - side]:
                    meeting = other
                    break
                if len(visited) >= visit_budget:
                    budget_exhausted = True
                    break
                visited.add(other)
                next_frontier.append(other)
            if meeting is not None or budget_exhausted:
                break
        frontiers = (next_frontier, frontiers[1]) if side == 0 else (frontiers[0], next_frontier)
        if meeting is not None or budget_exhausted:
            break

    depth_limited = meeting is None and searched_depth >= max_depth
    # **片側のフロンティアが空になれば、その側の到達可能集合を尽くしたことに
    # なるので、経路は存在しない**(双方向BFSの性質)。「両方が空」を条件に
    # すると、辺を1本も持たないノード(実データの`LawRevision` 9,550件。
    # 観察O10)を始点にしたときに「尽くした」と言えなくなる ——
    # **正しく言えるときに言わないのも、応答が実態とずれることである。**
    frontiers_empty = not frontiers[0] or not frontiers[1]
    # **切ったのに「尽くした」と言わない。** 予算切れ・深さ打ち切り・
    # 分岐数の上限のいずれかが効いていたら、探索は不完全である
    exhaustive = (
        meeting is None
        and not budget_exhausted
        and not depth_limited
        and not fanout_truncated
        and frontiers_empty
    )

    node_uris: list[str] = []
    path_hops: list[_Hop] = []
    if meeting is not None:
        forward: list[_Hop] = []
        cursor = meeting
        while (hop := came[0].get(cursor)) is not None:
            forward.append(hop)
            cursor = hop.other_than(cursor)
        forward.reverse()
        backward: list[_Hop] = []
        cursor = meeting
        while (hop := came[1].get(cursor)) is not None:
            backward.append(hop)
            cursor = hop.other_than(cursor)
        path_hops = forward + backward
        node_uris = [start.id]
        cursor = start.id
        for hop in path_hops:
            cursor = hop.other_than(cursor)
            node_uris.append(cursor)

    refs = _hydrate_entity_refs(client, base_uri, node_uris)
    return PathResponse(
        start=start,
        goal=goal,
        nodes=[refs.get(u) or _unknown_entity_ref(base_uri, u) for u in node_uris],
        edges=[
            GraphEdge(source=h.source, target=h.target, predicate=h.predicate, graph=h.graph)
            for h in path_hops
        ],
        graphs=_hydrate_graphs(client, base_uri, (h.graph for h in path_hops)),
        found=meeting is not None,
        max_depth=max_depth,
        visit_budget=visit_budget,
        visited=len(visited),
        searched_depth=searched_depth,
        budget_exhausted=budget_exhausted,
        depth_limited=depth_limited,
        fanout_limit=fanout_limit,
        fanout_truncated=fanout_truncated,
        exhaustive=exhaustive,
        undirected=True,
    )
