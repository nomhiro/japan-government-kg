"""URIの構築。設計書§4.2で固定したパターンをここだけで表現する。"""
import datetime
import hashlib
import re
from urllib.parse import quote

from jgkg.config import get_settings

# **数字はASCIIに固定する(裁定B22)。** Pythonの`\d`は既定でUnicode対応で、
# 全角数字(U+FF10-FF19)にもマッチする。実測: 全角の"１２３４５６７８９０１２３"は
# `\d{13}`にマッチしつつ`int()`はASCII版と同じ整数値にパースされる —
# つまり見た目も符号位置も違う2つの文字列が、dedup_organizationsのキー
# (`int(houjin_bangou)`)では同一視されてしまう(意図しない衝突)。
# `[0-9]`はASCII専用なので、この経路を数字レベルで閉じる
HOUJIN_BANGOU_RE = re.compile(r"^[0-9]{13}$")


def _base() -> str:
    return get_settings().base_uri


def org_uri(houjin_bangou: str) -> str:
    if not HOUJIN_BANGOU_RE.match(houjin_bangou):
        raise ValueError(f"法人番号は13桁の数字である必要がある: {houjin_bangou!r}")
    return f"{_base()}/id/org/{houjin_bangou}"


def law_uri(law_id: str) -> str:
    if not law_id:
        raise ValueError("法令IDが空である")
    return f"{_base()}/id/law/{quote(law_id, safe='')}"


def law_version_uri(
    law_id: str, date: datetime.date, amendment_law_num: str | None = None
) -> str:
    """`law:LawRevision` のURI。

    施行日だけを鍵にすると、同一施行日の改正が2件あれば1つのURIに合流し、
    `amendmentLawNum` が2値になって閉じたシェイプの `sh:maxCount 1` に違反する
    (レビュー指摘10。隔離の単位はグラフなので、その取得日の全法令が丸ごと
    落ちる)。改正法令番号を追加の鍵にして区別する。`None`(改正法令番号が
    無い行。現状のコネクタでは起こらないが型としてはあり得る)の場合は、
    従来どおり日付のみのURIにする(鍵の材料が無いところへ無理に材料を作らない)。
    """
    if amendment_law_num:
        return f"{law_uri(law_id)}/{date:%Y%m%d}_{quote(amendment_law_num, safe='')}"
    return f"{law_uri(law_id)}/{date:%Y%m%d}"


def unresolved_jurisdiction_uri(law_id: str, name: str) -> str:
    """経路1(法令番号→府省)で解決できなかった名称の `core:UnresolvedReference` ノードのURI。

    `name` だけを鍵にしない。複数の法令が同じ旧省庁名(例: 大蔵省令が数百件)を
    指すたびに1つのノードへ収束すると、UnresolvedReference の件数が法令ごとの
    ミス件数(CQ9が数えたいもの)ではなく「名称の種類数」に潰れてしまう
    """
    if not law_id or not name:
        raise ValueError("law_id と name はいずれも空であってはならない")
    return f"{_base()}/id/unresolved/jurisdiction/{quote(law_id, safe='')}/{quote(name, safe='')}"


def unresolved_ministry_uri(name: str) -> str:
    """府省参照表(名称主キー、裁定B12)で突合できなかった行の
    `core:UnresolvedReference` ノードのURI。

    `unresolved_jurisdiction_uri` と違い、鍵は `name` 単独でよい。参照表の
    1行=1つの「解決できるはずの府省」であり、同じ行が複数の法令から指される
    経路1(法令→府省)のような「件数が潰れる」問題が起こらないため
    (裁定B12: 未解決府省URIの鍵を ministry_code から名称(percent-encode)へ変更)
    """
    if not name:
        raise ValueError("name が空である")
    return f"{_base()}/id/unresolved/ministry/{quote(name, safe='')}"


def abolished_organ_uri(name: str) -> str:
    """`org:AbolishedGovernmentOrgan`インスタンスのURI(C-3)。

    houjin_bangouを持たない(2001年より前に廃止された組織には法人番号の
    制度自体が無かった)ため、`org_uri`と同じ`/id/org/`配下ではなく、
    `unresolved_ministry_uri`と同じ考え方で名称を鍵にする——ただし
    `/id/unresolved/ministry/`とは別の(「未解決」ではなく「実在する
    廃止済み機関」を表す)専用のサブパスにする。houjin_bangouは常に
    13桁のASCII数字(`HOUJIN_BANGOU_RE`)なので数字としての衝突は
    起こらないが、サブパスを分けることで両者の違いを明示する。
    """
    if not name:
        raise ValueError("name が空である")
    return f"{_base()}/id/org/abolished/{quote(name, safe='')}"


def budget_uri(fiscal_year: str, project_id: str) -> str:
    """`budget:BudgetProject` のURI。

    `project_id` 単独では一意でない(同じ事業が複数の予算年度に渡って
    存在する。budget.yaml の `projectId` docstring参照)。同一性は
    `(project_id, fiscal_year)` の組で決まるため、両方をURIの材料にする
    (Task 7 brief §URI規約)。
    """
    if not fiscal_year or not project_id:
        raise ValueError("fiscal_year と project_id はいずれも空であってはならない")
    return f"{_base()}/id/budget/{quote(fiscal_year, safe='')}/{quote(project_id, safe='')}"


def expenditure_uri(fiscal_year: str, project_id: str, seq: int) -> str:
    """`budget:Expenditure` のURI。ハッシュの安定IDではなく連番(ソース内の行順)。

    **連番が版間で安定しない場合は Task 10 の置換セマンティクスが吸収する**
    (グラフごと置き換わるため、個別IDの持続性はこのタスクの要件ではない。
    Task 7 brief §URI規約)。
    """
    if seq < 0:
        raise ValueError(f"seq は0以上である必要がある: {seq!r}")
    return f"{budget_uri(fiscal_year, project_id)}/{seq}"


def expenditure_block_uri(fiscal_year: str, project_id: str, block_id: str) -> str:
    """`budget:ExpenditureBlock`(資金の流れの1つの段)のURI。裁定B97。

    `expenditure_uri` と違い**連番ではなくRSのブロック番号("A"/"B"/…/"AA"…)を
    使う。** (fiscal_year, project_id, block_id)が自然キーとして一意である
    ことが実測済みで(19,125ブロック全件。schema/budget.yaml の `blockId` の
    docstring)、かつ**5-1と5-2という2つのファイルから同じブロックを指す必要が
    ある**ため——連番にすると「5-2の[13]支出元ブロック='B'」を解決するために
    行番号への対応表が別に要り、`budget:fundedBy` の張り先がファイルの行順に
    依存してしまう。

    `/block/` を挟むのは `expenditure_uri`(`{budget_uri}/{seq}`)との衝突を
    避けるため。seqは常にASCII数字なので "block" という語と混ざることは無いが、
    パスを分けておけばURIを見た人間にも種別が分かる。
    """
    if not block_id:
        raise ValueError("block_id が空である")
    return f"{budget_uri(fiscal_year, project_id)}/block/{quote(block_id, safe='')}"


def annual_budget_uri(fiscal_year: str, project_id: str, budget_fiscal_year: str) -> str:
    """`budget:AnnualBudget`(ある会計年度の予算と執行)のURI。裁定B99。

    鍵は**予算年度**(`budget_fiscal_year`。RSの[13]予算年度)であり、
    `fiscal_year`(レビューシート自体の年度)とは別物である —— 2025年の
    シートは2021〜2025について語るので、この2つは一致しないのが普通。
    両方をURIの材料にするのは、将来2026年のシートが配られたときに
    「2026年のシートが言う2025年度」と「2025年のシートが言う2025年度」が
    別ノードになるようにするため(同じ年度についての記述が改訂されても
    どちらのシートの主張かが残る。`budget_uri`が事業年度を含めるのと同じ立場)。

    `/annual/` を挟むのは `expenditure_uri`(`{budget_uri}/{seq}`)との衝突を
    避けるため —— 予算年度は常にASCII数字なので、パスを分けないと
    `.../2025/1/2021` が支出の連番2021番と区別できなくなる
    (`expenditure_block_uri` が `/block/` を挟むのと同じ理由)。
    """
    if not budget_fiscal_year:
        raise ValueError("budget_fiscal_year が空である")
    return f"{budget_uri(fiscal_year, project_id)}/annual/{quote(budget_fiscal_year, safe='')}"


def indirect_cost_uri(fiscal_year: str, project_id: str, item: str) -> str:
    """`budget:IndirectCost`(国自らが支出する間接経費)のURI。裁定B97。

    鍵は項目名(「講師謝金」「委員等旅費」等)。(fiscal_year, project_id, 項目名)
    の組が一意であることが実測済み(2,432行全件で重複0件。schema/budget.yaml の
    `IndirectCost` のdocstring)。項目名は日本語の自由記述なので
    `unresolved_basis_law_uri` と同じく `quote(..., safe="")` で符号化する。
    """
    if not item:
        raise ValueError("item が空である")
    return f"{budget_uri(fiscal_year, project_id)}/indirect-cost/{quote(item, safe='')}"


def unresolved_budget_ministry_uri(fiscal_year: str, project_id: str, name: str) -> str:
    """予算事業→府省の解決に失敗した名称の `core:UnresolvedReference` ノードのURI。

    `unresolved_ministry_uri`(参照表の1行が突合できない、という別の軸)とは
    意図的に別関数にする。あちらは名称のみを鍵にするが、こちらを名称のみで
    鍵にすると、同じ未突合の府省名を指す予算事業が何百件あっても1ノードに
    収束し、事業ごとの件数(法令の`unresolved_jurisdiction_uri`と同じ理由、
    CQ9型の集計)が測れなくなる。鍵に `(fiscal_year, project_id)` を含める。
    """
    if not fiscal_year or not project_id or not name:
        raise ValueError("fiscal_year・project_id・name はいずれも空であってはならない")
    return (
        f"{_base()}/id/unresolved/budget-ministry/"
        f"{quote(fiscal_year, safe='')}/{quote(project_id, safe='')}/{quote(name, safe='')}"
    )


def unresolved_basis_law_uri(fiscal_year: str, project_id: str, key: str) -> str:
    """予算事業の根拠法令引用が解決に失敗した場合の `core:UnresolvedReference` ノードのURI。

    `key` は試みた識別子(law_idが分かっていればそれ、無ければ法令名)。
    `unresolved_jurisdiction_uri` と同じ理由で `(fiscal_year, project_id)` を
    鍵に含める(同じ未解決の法令名/IDを指す予算事業が複数あっても1ノードに
    収束させない)。
    """
    if not fiscal_year or not project_id or not key:
        raise ValueError("fiscal_year・project_id・key はいずれも空であってはならない")
    return (
        f"{_base()}/id/unresolved/budget-basis-law/"
        f"{quote(fiscal_year, safe='')}/{quote(project_id, safe='')}/{quote(key, safe='')}"
    )


def unresolved_recipient_uri(fiscal_year: str, project_id: str, seq: int, key: str) -> str:
    """支出(Expenditure)の支出先が解決に失敗した場合の `core:UnresolvedReference` ノードのURI。

    支出自体が `expenditure_uri` で連番により一意なので、その連番を鍵に含める
    だけで事業内の衝突を避けられる(法令・府省の未解決URIのように名称だけで
    件数が潰れる心配は無い — 1つの支出行につき未解決ノードは最大1つ)。
    `key` は支出先名(束ね行なら「その他」等の表示名そのもの)。
    """
    if not fiscal_year or not project_id or not key:
        raise ValueError("fiscal_year・project_id・key はいずれも空であってはならない")
    if seq < 0:
        raise ValueError(f"seq は0以上である必要がある: {seq!r}")
    return f"{expenditure_uri(fiscal_year, project_id, seq)}/unresolved/{quote(key, safe='')}"


def graph_uri(source_id: str, fetched_on: datetime.date) -> str:
    if not source_id:
        raise ValueError("ソースIDが空である")
    return f"{_base()}/graph/{quote(source_id, safe='')}/{fetched_on:%Y-%m-%d}"


def term_uri(module: str, term: str) -> str:
    return f"{_base()}/def/{quote(module, safe='')}#{term}"


def _mark(*parts: str) -> str:
    """値の組から作る16桁の印。区切りは、値に現れない改行にする。"""
    if any("\n" in part for part in parts):
        raise ValueError("印の材料に改行がある")
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:16]


def subsidy_program_uri(ministry_number: str, name: str) -> str:
    """`budget:SubsidyProgram` のURI。名前は最大165文字あり、そのまま入れると長すぎるので印にする。"""
    if not name:
        raise ValueError("補助金の名前が空である")
    return f"{_base()}/id/subsidy-program/{_number(ministry_number)}/{_mark(name)}"


def subsidy_disclosure_uri(ministry_number: str, url: str) -> str:
    """`budget:SubsidyDisclosure`(公表資料1つ)のURI。"""
    if not url:
        raise ValueError("資料のURLが空である")
    return f"{_base()}/id/subsidy-disclosure/{_number(ministry_number)}/{_mark(url)}"


def budget_item_uri(ministry_number: str, account: str, kou: str, moku: str) -> str:
    """`budget:BudgetItem` のURI。項と目の一方は空でよい。"""
    if not kou and not moku:
        raise ValueError("項も目も空である")
    return f"{_base()}/id/budget-item/{_number(ministry_number)}/{_mark(account, kou, moku)}"


def subsidy_award_uri(
    fiscal_year: int, ministry_number: str, parts: tuple[str, ...], occurrence: int = 1
) -> str:
    """`budget:SubsidyAward` のURI(裁定B144)。

    原本に決定のIDは無い。行番号は、府省が行を足すとずれる。そこで、行の中身(`parts`)から
    印を作る。全く同じ中身の行が2つ以上あるときは、`occurrence` が2つ目から `-2`、`-3` になる。
    府省が金額などを直した行は、別のURIになる。**`parts` の順と書き方を変えると、全部のURIが変わる。**
    """
    if occurrence < 1:
        raise ValueError("occurrence は1から数える")
    suffix = f"-{occurrence}" if occurrence > 1 else ""
    return f"{_base()}/id/subsidy-award/{fiscal_year}/{_number(ministry_number)}/{_mark(*parts)}{suffix}"


def _number(houjin_bangou: str) -> str:
    if not HOUJIN_BANGOU_RE.match(houjin_bangou):
        raise ValueError(f"法人番号は13桁の数字である必要がある: {houjin_bangou!r}")
    return houjin_bangou
