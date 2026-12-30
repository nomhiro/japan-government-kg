"""RSシステム(行政事業レビュー見える化サイト)実データ → 予算事業・支出。

府省 → 予算事業(BudgetProject) → 支出先法人(Expenditure.recipient) という
縦スライスの本体(Task 7)。列には `rs_columns.RS_FILES` / `rs_columns.RS_COL`
経由でのみ触る(このモジュール自身は列インデックスを持たない)。

**ブリーフが要求した `parse_rs(path) -> Iterator[RsRow]`(単一パス)という形は、
RSが単一のCSVではなく事業年度ごとに15本の関連ファイルに分かれる構造(rs_columns.py
モジュールdocstring参照)に合わない。`rs_columns.RS_COL` が単一テーブル前提の
`dict[str, str|int]` から `dict[str, tuple[group_key, index]]` に変わった
Task 6の分岐と同じ理由で、`parse_rs` も単一 `path` ではなく
`Mapping[group_key, Path]` を受ける形に変えた(このタスクの分岐。報告書に明記)。**

3段の解決(§8.1):
  1. 決定的な直結(法人番号・法令ID) — 曖昧さが無い
  2. 正規化した上での一意一致(法人名・法令名/略称) — 「血縁のある正規化のみ」
  3. 一致しなければ UnresolvedReference(理由付き) — 沈黙させない(§8.2)

**センチネル(B18)は上記3段の外にある第4の分類**: `resolve_recipient`が
`SENTINEL_HOUJIN_BANGOU`を検出した場合、束ね行と同様にrecipientを設定
しないが、UnresolvedReferenceも立てない — 束ね行(「意図的に複数を集約」)・
未解決(「照合を試みたが一致しなかった」)のどちらでもなく、「そもそも
照合すべき法人ではない」という別の事実を表すため(task-7-review.md指摘1)。

**実在しない法人番号(Ruling B27)は第5の分類**: `houjin_bangou_exists`
(呼び出し側が全法人ストリームから渡す、実在確認のmembership_test)を渡すと、
形式は13桁でセンチネルでもないが**法人番号公表サイトの全件データに実在しない**
値を同じ作法で扱う——recipientは設定せず、UnresolvedReferenceも立てない。
実データで全法人フラグONでも60件・distinct53件が残ることが確定している
(task-10-review.md裁定要1。ダミー値`1234567890123`や地方公共団体レンジ
`X00002...`等)。センチネルとの違いは「検出に外部データが要る」ことだけで、
「そもそも照合すべき実体が存在しない」という結論の形は同じなので、
B18と全く同じ機構(recipientを張らず、payeeLabelに表示名を残し、
UnresolvedReferenceを作らない)を再利用する。
"""
import csv
import io
import re
import unicodedata
import zipfile
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from jgkg.transform import rs_columns, rs_layout
from jgkg.transform.law import LawRecord
from jgkg.transform.ministry import Ministry
from jgkg.transform.organization import Organization

# =============================================================================
# 金額の正規化(Step 2)
# =============================================================================

_ZENKAKU_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")


def normalize_amount(raw: str) -> int | None:
    """RSの金額文字列を正規化してintにする。

    空文字(strip後)は**欠損**として `None` を返す(0とは違う。budget_summaryの
    '0' は有効なゼロ予算であり、ここでは素通りする — rs_columns.
    find_budget_aggregate_row のdocstringと同じ判定)。カンマ・全角数字を
    正規化する(Step 2の指示)。budget_summaryの一部の列には小数点付き文字列
    ('50617000.0')が現れる実例がある(rs_columns.py [budget_summary] 行構造の
    引用参照。Task 7が使う列(当初予算・支出先の合計支出額)そのものでは未確認だが、
    同じファイル内の同義列に現れる形なので防御的に対応する)ため、末尾の'.0'は
    安全に落とす。それ以外の小数(実データで未確認)は `int()` に委ねて例外にする
    (黙って切り捨てない)。
    """
    s = raw.strip()
    if not s:
        return None
    s = s.translate(_ZENKAKU_DIGITS).replace(",", "").replace("，", "")
    s = s.removesuffix(".0")
    return int(s)


# =============================================================================
# 法人名の正規化(Step 3。§8.1の2段目。血縁のある正規化のみ)
# =============================================================================

# 法人種別語の表記ゆれ。NFKCで ㈱→(株) に分解された後の形も含めて列挙する
_CORPORATE_TYPE_WORDS = (
    "株式会社", "有限会社", "合同会社", "合名会社", "合資会社",
    "(株)", "(有)", "(合)",
)


def normalize_corporate_name(name: str) -> str:
    """法人名を正規化する。全半角統一(NFKC。㈱は(株)に分解される)・空白除去・

    法人種別語の除去のみ(曖昧照合はしない。「血縁のある正規化のみ」)。
    法人種別語を統一する代わりに**除去**するのは、前株(株式会社ウルフスタイル)・
    後株(ウルフスタイル(株))のどちらの表記でも同じ結果になるようにするため
    (どちらを正準形にするかを決める代わりに、両方から同じ情報を引く)。
    """
    n = unicodedata.normalize("NFKC", name)
    n = n.replace(" ", "").replace("　", "")
    for word in _CORPORATE_TYPE_WORDS:
        n = n.replace(word, "")
    return n


# =============================================================================
# センチネル法人番号(task-7-review.md 指摘1。B18)
# =============================================================================

SENTINEL_HOUJIN_BANGOU: frozenset[str] = frozenset({"9999999999999"})
"""RSが「法人番号を持たない支払先」(個人・職員等)に使う13桁のセンチネル値。

法人番号の検査数字(9 - (Σ Pn×Qn mod 9))は基礎番号12桁がすべて9でも
満たされてしまう(Σ=162、162 mod 9=0、検査数字=9)ため、**検査数字では
この値を検出できない**。法人番号全件データ(1.26GB全走査)にこの値の出現は
0件(実在しない番号であることを確認済み)。実データでは13.6%の「支出先名・
法人番号ともに非空の行」がこの値を持ち(157,729行中21,460行)、Expenditureと
してemitされる行のうち9,922件(14.9%)がこの値を持つ(task-7-review.md指摘1)。

この値を法人番号として`budget:recipient`に直結すると、互いに無関係な
5,264通りの支払先名(個人Ａ〜、職員Ａ〜、その他 等)が単一のOrganization URIに
融合し、CQ2/CQ3(「この府省はどの法人にいくら支出したか」)で実在しない1法人が
6.27兆円で最大の支出先として首位に立つ(指摘1)。`resolve_recipient`はこの値を
明示的に除外する(B18裁定)。

**zenken fixture(houjin_bangou_sample.csv等)側で同じ文字列を「明らかに合成」
の負例(R45)として使っているのとは意味が違う**(偶然の一致。統一を意図した
ものではない) — zenken側は「テストがR45の負例として作った、実データには
存在しない値」、RS側は「RS自身が実データにそのまま書き込む、実在するが
法人ではない支払先を表すセンチネル」。
"""


# =============================================================================
# 中間表現(parse_rsの出力・build_projectsの入力)
# =============================================================================


@dataclass(frozen=True)
class BasisLawCitation:
    """policy_measure_laws_and_regulationsの1行(根拠法令の引用1件)。

    law_id・law_titleのいずれも空なら「この行は法令を引用していない」
    (rs_columns.py照合記録「検証4」。全体の46.5%がこの形。抽出失敗ではないので
    build_projectsはこれを未解決としては数えない)。
    """

    law_id: str | None
    law_title: str | None


@dataclass(frozen=True)
class ExpenditureLine:
    """payee_payment_informationの支出先1件分(集計行を選び終えた後)。

    ブロック行(支出先名が空)は既に除かれている前提。is_bundled は
    「その他」フラグ・表示名のいずれかで判定済み(rs_columns.py照合記録
    「検証7」)。

    `role`([16]事業を行う上での役割。B20・task-7-review.md指摘8)は
    **ブロック行にしか物理的に現れない**(この行自身の列16は常に空。
    ブロック番号を介してブロック行から引く。§Task 7照合記録参照)。verbatim
    (解釈しない) — 「一次/二次支出先」等の集計セマンティクスはTask 9が決める。
    """

    recipient_name: str
    recipient_houjin_bangou: str | None
    is_bundled: bool
    amount: int
    role: str = ""
    # 裁定B97: この支出先が属する支出先ブロック番号([13])。verbatim(空文字は
    # 「ブロック番号の記録が無い」。実測2026-09-11では支出先行193,211行すべてで
    # 非空だが、`role`と同じくRS側の記録に委ねる)。ブロック実体との突合は
    # `build_projects`が行う(このクラスは列をそのまま持つだけ)
    block_id: str = ""


@dataclass(frozen=True)
class ExpenditureBlockLine:
    """資金の流れの1つの段(支出先ブロック)。**2つのファイルを突き合わせて作る。**

    名前・役割・金額・支出先の数は **5-1**(payee_payment_information)の
    ブロック行([18]支出先名が空で[17]ブロックの合計支出額が非空の行)にあり、
    入口フラグ(`paid_by_government`)・出どころ(`funded_by`)・補足情報
    (`flow_notes`)は **5-2**(payee_payment_block_connection)にしか無い
    (裁定B97。schema/budget.yaml の `paidByGovernment`/`fundedBy` のdocstring)。

    **5-2にしか現れないブロックも作る**(`amount`/`payee_count` が `None`)。
    実測(2026-09-11): 5-2が辺の端点として挙げる20,372ブロックのうち1,357は
    5-1に金額行を持たない(事業1409の「信用保証協会」「金融機関」「中小企業等」
    など、事業全体の資金の流れを示すための参考記載)。**捨てると`funded_by`が
    存在しないブロックを指し、参照整合ゲート(裁定B4。`budget:fundedBy`は
    reference-classes.jsonに載る)が落ちる** — 段のつながりが切れて流れが
    辿れなくなるのと同じことがグラフ上で起こる。

    `paid_by_government` と `funded_by` は**排他ではない**(実測: 両方を持つ
    ブロックが9件ある。事業1409のブロックAは国からの支払いと「信用保証協会」
    からの保険料支払の両方を受ける)。schema/budget.yaml の
    `paidByGovernment` のdocstringを参照。
    """

    block_id: str          # "A"/"B"/"AA"… (5-1 [13]ブロック番号 / 5-2 [13][16])
    block_name: str        # 5-1 [14]支出先ブロック名(無ければ5-2 [17]/[14])
    role: str              # 5-1 [16]事業を行う上での役割(5-2のみのブロックは空)
    amount: int | None     # 5-1 [17]ブロックの合計支出額(5-2のみのブロックはNone)
    payee_count: int | None  # 5-1 [15]支出先の数(同上)
    paid_by_government: bool  # 5-2 [15]担当組織からの支出 == TRUE の行が1つでもあるか
    funded_by: tuple[str, ...]   # 5-2 [13]。このブロックを宛先とする辺の起点
    flow_notes: tuple[str, ...]  # 5-2 [18]。重複を除いた集合(順序は出現順)


@dataclass(frozen=True)
class IndirectCostLine:
    """国自らが支出する間接経費(5-2の[20]項目・[21]金額)の1件。

    **5-1(支出先_支出情報)には現れない** — 国が支出先を介さず自ら支払う分
    なので、支出先の表から漏れる(裁定B97)。判定は金額列[21]の非空で行う
    ([19]は固定文言ではない。rs_columns.pyの`indirect_flag`の注記参照)。
    """

    item: str        # 5-2 [20]国自らが支出する間接経費の項目
    amount: int      # 5-2 [21]同 金額


@dataclass(frozen=True)
class AnnualBudgetLine:
    """1つの予算事業の、1つの会計年度についての予算と執行(裁定B99)。

    **budget_summaryは1シートに直近5年度分の予算履歴を束ねて持っている**
    (実測2026-09-11: 47,100行の予算年度の分布は2021:7,180 / 2022:7,683 /
    2023:9,915 / 2024:10,614 / 2025:11,708行)。`RsRow.budget_amount` は
    そのうちレビューシート年度の1行しか見ないため、**「増えた・減った」に
    答えられない** —— そのために既にあった履歴を捨てていた。

    金額8項目すべてが `int | None` なのは**欠損を0と混同しない**ため
    (§8.2)。実データの集計行では8列すべてが全件非空(rs_columns.py
    検証13)なので`None`は現時点で現れないが、型が欠損を表現できなければ
    将来の欠損が0として静かに合計に混ざる。

    **`next_year_request` の一次データは小数表記である**(`'45013000.0'`。
    この列だけがそう)。`normalize_amount` が末尾の `.0` を落とすので
    他の列と同じ経路で読める —— **自前で数字判定を書くとこの列が全件
    「空」に見える**(rs_columns.py 検証13の訂正が記録している実際の事故)。
    小数部が0でない値は実測23,036件で0件なので、intにして情報は失わない。

    **`initial_budget` は `RsRow.budget_amount` と同じ列(列14)から来る。**
    レビューシート年度については両者が同じ値になる —— どちらも
    `rs_columns.find_budget_aggregate_row` が選ぶ同じ行を読むためである
    (schema/budget.yaml `initialBudget` の不変条件。pipelineがビルド時に
    グラフ上で検査する)。**それでも別スロットにする**のは粒度が違うから
    (BudgetProjectの5,794件と、AnnualBudgetの23,036件を同じ述語に載せると
    `SUM`が二重に数える)。

    **金額は負値を取り得る**(実測: 補正予算589件・予備費等825件・
    前年度からの繰越しと翌年度への繰越しが各1件。減額補正等)。
    """

    budget_fiscal_year: str
    initial_budget: int | None
    supplementary_budget: int | None
    carried_over_from_previous_year: int | None
    reserve_fund: int | None
    total_budget_available: int | None
    executed_amount: int | None
    carried_over_to_next_year: int | None
    next_year_request: int | None


@dataclass(frozen=True)
class RsRow:
    """1つの(project_id, fiscal_year)についての、4ファイルを結合した中間表現。

    fiscal_year は project_summary の事業年度(RS_COL "fiscal_year")。
    budget_amount はこの事業年度の当初予算(合計)で、budget_summaryが持つ
    直近5年度分の履歴のうち、このfiscal_yearに一致する集計行だけを取る
    (過去4年度分の履歴はモデル化しない。Task 7報告書の逸脱台帳参照)。
    その年度の集計行が見つからない場合は `None`(欠損。ColumnLayoutErrorには
    しない — 「この事業がbudget_summaryに1行も無い」ケースは実データでは
    0件だったが、将来のRS更新で起こり得るため、`parse_rs` はこれを
    ColumnLayoutError(実データ上あり得ないはずの状態、を示す例外)ではなく
    欠損として扱う)。

    prior_year_executed_amount は直前の事業年度(fiscal_year - 1)の執行額
    （合計）。B19(task-9-brief.md申し送り)が実測した「支出先の金額
    (payee_payment_information)はレビューシート年度そのものではなく、
    その1年前の執行実績と中央値1.0で一致する」対応の分母に使う値で、
    B24(6)(裁定B24。task-10-brief.md引き継ぐ決定)が要求する「合計/執行額の
    比の分布」という**観測**専用(RDFには出さない。ゲートにも使わない —
    正しい事業でも一致は32%のみと確定済み)。budget_amountと同じ理由で
    見つからなければ欠損として`None`。
    """

    project_id: str
    fiscal_year: str
    project_name: str
    ministry_name: str
    budget_amount: int | None
    prior_year_executed_amount: int | None = None
    basis_law_citations: tuple[BasisLawCitation, ...] = ()
    expenditures: tuple[ExpenditureLine, ...] = ()
    # 裁定B97。`paths` に payee_payment_block_connection が無ければ両方とも
    # 空になる(この2つは任意グループから来る。既定値を持つのはそのため)。
    # **空になったことは`RsParseStats.block_connection_read`が観測できる**
    # ——「ファイルを渡していないから空」と「渡したが該当が無い」を呼び出し元が
    # 区別できないと、資金の流れが丸ごと抜けたリリースが黙って通る
    blocks: tuple[ExpenditureBlockLine, ...] = ()
    indirect_costs: tuple[IndirectCostLine, ...] = ()
    # 裁定B99: この事業についてbudget_summaryが語るすべての会計年度
    # (レビューシート年度を含む)。`budget_amount`が見る1年度分の上位集合で、
    # **年度の集合はデータから導出する**(`_annual_budgets_for`)。
    # 既定を空にするのは、budget_summaryを空にしているfixture・
    # `RsRow`を直接組み立てる呼び出し元(tests/phase1_fixture.py)を
    # 壊さないため(blocks/indirect_costsと同じ理由)
    annual_budgets: tuple[AnnualBudgetLine, ...] = ()


# =============================================================================
# parse_rs: ファイルの読み込みと結合(解決ロジックは持たない)
# =============================================================================

REQUIRED_GROUPS: tuple[str, ...] = (
    "project_summary",
    "budget_summary",
    "policy_measure_laws_and_regulations",
    "payee_payment_information",
)

OPTIONAL_GROUPS: tuple[str, ...] = ("payee_payment_block_connection",)
"""`parse_rs` が `paths` にあれば読むが、無くても落ちないグループ(裁定B97)。

payee_payment_block_connection を `REQUIRED_GROUPS` に入れない理由は歴史的な
ものである——このファイルは裁定B97(2026-09-11)で初めて取得したので、
それより前に作られた fixture・呼び出し元はどれもこのパスを持たない。必須に
すると資金の流れと無関係なテストまで一斉に落ちる。

**代わりに「読まなかった」ことを`RsParseStats.block_connection_read`で
観測できるようにする**(§8.2「欠損を沈黙させない」。このファイルが無いと
`RsRow.blocks`/`RsRow.indirect_costs`が空になるが、空の理由が「渡していない」
なのか「データに無い」なのかを型からは区別できない)。
"""


@dataclass
class RsParseStats:
    """`parse_rs` が解析中に判明した、`build_projects` に渡らない件数(欠陥型4対策)。

    organization.ParseStatsと同じ設計 — **判定に使って捨てるのではなく、
    呼び出し側に返す。** payee_payment_informationの明細行(集計行[23]が空で
    契約単位の内訳[25]が非空)は構造として毎回無視するのが正しい動作だが、
    [23]も[25]も空の行(rs_columns.py照合記録「検証6追記」。実測755行。
    金額が本当に欠落している)は`RsRow.expenditures`がそもそも欠損行を表現
    できる形を持たないため、`parse_rs`を抜けた後では誰も数えられなくなる
    (§8.2「欠損を0と混同しない」の対象なのに、渡す先が無い)。この件数だけは
    parse段階でここに数える。

    task-7-review.md 指摘5・11(要記録・軽微)で、payee_payment_informationの
    ブロック行([18]支出先名が空。20,701行)とproject_summaryの複数行構造
    (241事業・267行)も同様に「渡す先が無いので数えるならここ」と判明した
    ため追加した。恒等式(payee: 全行=ブロック行+構造上の明細行+真の欠落+
    Expenditure。spine: 全行=事業数+重複行)がすべて閉じることをテストで
    固定する(指摘の「読んだ行数=…」を、束ね・センチネル・未解決がExpenditureの
    部分集合であることを踏まえて次元の合う形に直したもの。報告書に明記)。
    """

    payee_rows_missing_amount: int = 0
    payee_rows_block: int = 0
    payee_rows_contract_detail: int = 0
    project_summary_duplicate_rows: int = 0

    # 裁定B99: budget_summaryに行はあるのに、その予算年度の集計行
    # ([14]当初予算（合計）が非空の行)が1件も無かった(予算事業ID, 予算年度)の
    # 組の数。**AnnualBudgetを1件作らずに捨てた数**である。実測(2026-09-11)は
    # 0件 —— 23,036組すべてが集計行をちょうど1件持つ(rs_columns.py 検証13)
    # —— だが、黙って捨てると将来この前提が崩れたときに予算履歴の欠落が
    # 誰にも見えなくなる(欠陥型4。`payee_rows_missing_amount`と同じ立場で、
    # `RsRow.annual_budgets`は「その年度が無い」ことを表現できないため
    # parse段階でしか数えられない)
    budget_summary_years_without_aggregate_row: int = 0

    # =========================================================================
    # 裁定B97: payee_payment_block_connection(5-2)。**このファイルは任意
    # グループ(OPTIONAL_GROUPS)なので、「読まなかった」ことが呼び出し元から
    # 見えなければならない。** `block_connection_read` が偽なら
    # `RsRow.blocks`/`RsRow.indirect_costs` は全事業で空になっている。
    #
    # 行の内訳は恒等式になる(全行 = 入口 + 辺 + 間接経費 + 無内容)。
    # 実測(2026-09-11、全23,381行): 13,219 + 7,494 + 2,432 + 236。
    # [15]担当組織からの支出の値は 'TRUE'/'FALSE'/'' の3種で、TRUEの行は
    # 必ず[13]支出元ブロックが空(例外0件)・FALSEの行は必ず[13][16]が両方
    # 非空、空の行は間接経費行か無内容行のいずれか。
    #
    # **無内容行(9つの内容列がすべて空)を数えるのは、この236行が「取りこぼし」
    # ではなく「一次データにそう入っている」ことを固定するため。** 数えないと
    # 恒等式が閉じず、将来この数が増えたとき(=解析漏れ)と区別できない
    # =========================================================================
    block_connection_read: bool = False
    block_connection_rows: int = 0
    block_connection_rows_paid_by_government: int = 0
    block_connection_rows_edge: int = 0
    block_connection_rows_indirect_cost: int = 0
    block_connection_rows_without_payload: int = 0
    # 同じ事業で同じ項目名の間接経費行が2件以上あり、金額を足して1件にまとめた
    # 行数(裁定B137。以前は先頭だけを採っていた)。**項目名がURIの鍵である**(`uris.indirect_cost_uri`。
    # schema/budget.yaml の IndirectCost のdocstringが(年度,事業,項目名)の
    # 一意性を実測で根拠にしている)ため、捨てずに両方emitすると1つのノードが
    # `core:amount_jpy` を2つ持ち、閉じたシェイプの `sh:maxCount 1` に違反して
    # rs-systemグラフ全体が隔離される。実測(2026-09-11)は0件だが、ここで
    # 黙って落とすと将来この前提が崩れたときに金額の消失が見えなくなる
    block_connection_indirect_cost_duplicate_item: int = 0

    #: 裁定B137: 2026年11月からの様式を直すときに、補った・捨てた件数
    layout: rs_layout.LayoutStats = field(default_factory=rs_layout.LayoutStats)


def _group_rows(
    group_key: str, path: Path, stats: "RsParseStats | None" = None
) -> Iterator[list[str]]:
    """指定した group_key のCSV(配布形態のzip、またはfixtureの生CSV)を読み、

    ヘッダをrs_columns.verify_headerで検査した後のデータ行を返す。**BOMの
    有無に関わらず動く**(`utf-8-sig` は先頭にBOMがあれば剥がし、無ければ
    何もしない。rs_columns.pyのエンコーディング注記参照)。organization.
    parse_source と同じ、配布形態(zip)・生CSV(fixture)の両方を受ける設計。
    """
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as z:
            members = [n for n in z.namelist() if n.lower().endswith(".csv")]
            if len(members) != 1:
                raise ValueError(
                    f"{path}: zip内のCSVが1つではない({members})。"
                    " 配布仕様が変わった可能性がある"
                )
            with z.open(members[0]) as raw:
                text = io.TextIOWrapper(raw, encoding="utf-8-sig", errors="strict", newline="")
                yield from _verified_rows(group_key, text, stats)
    else:
        with path.open("r", encoding="utf-8-sig", errors="strict", newline="") as text:
            yield from _verified_rows(group_key, text, stats)


def _verified_rows(
    group_key: str, text: Iterable[str], stats: "RsParseStats | None" = None
) -> Iterator[list[str]]:
    """見出しを照合してから行を返す。2026年11月からの様式は、以前の形に直して返す。"""
    reader = csv.reader(text)
    header = next(reader)
    layout_stats = stats.layout if stats is not None else rs_layout.LayoutStats()
    converted = rs_layout.convert(
        group_key, tuple(header), reader, normalize_amount, layout_stats
    )
    if converted is None:
        rs_columns.verify_header(group_key, header)
        converted = reader
    yield from converted


def _one_line(value: str) -> str:
    """名前の中の改行を空白1つにする。2026年度の事業名30行と法令名11行にある(実測)。"""
    return re.sub(r"\s*\n\s*", " ", value)


def _group_by_project_id(rows: Iterator[list[str]]) -> dict[str, list[list[str]]]:
    idx = rs_columns.RS_COL["project_id"][1]
    out: dict[str, list[list[str]]] = {}
    for row in rows:
        out.setdefault(row[idx], []).append(row)
    return out


def _current_year_budget_amount(
    rows_for_project: list[list[str]], fiscal_year: str
) -> int | None:
    """この事業年度の当初予算(合計)を取る。見つからなければ欠損として `None`。

    `rs_columns.find_budget_aggregate_row(..., allow_missing=True)` の
    薄いラッパー(task-7-review.md指摘10)。以前はここで選択規則(予算年度が
    一致し当初予算(合計)が非空の行を1件選ぶ)を逐語で複製し、
    `len(matches) > 1` のときだけヘルパを呼びつつ**戻り値を捨てて**
    ローカルの`matches[0]`を返していた — 2つの規則が同じ内容である限りは
    等価だが、将来どちらか一方だけを直すとヘルパの選んだ行と違う値を
    例外も出さずに返す経路になっていた(指摘3の変異実験がこの経路を
    実際に露呈させた)。規則を1箇所(`find_budget_aggregate_row`)に集約し、
    ここは`allow_missing=True`を渡して0件をNoneとして受けるだけにする
    (「その事業がbudget_summaryに1行も無い/この事業年度の行が無い」は、
    まだ実データで確認していないだけの正当な欠損として区別する。実測:
    2026-08-23取得の全5,794事業で0件のはず。`rows_for_project`が空の場合も
    `allow_missing=True`の下でNoneになるので、空チェックを別に持つ必要はない)。
    """
    row = rs_columns.find_budget_aggregate_row(
        rows_for_project, fiscal_year, allow_missing=True
    )
    if row is None:
        return None
    idx_amount = rs_columns.RS_FILES["budget_summary"].col["budget_amount"]
    return normalize_amount(row[idx_amount])


def _prior_year_executed_amount(
    rows_for_project: list[list[str]], fiscal_year: str
) -> int | None:
    """直前の事業年度(fiscal_year - 1)の執行額（合計)を取る(B24(6)の観測用)。

    `_current_year_budget_amount` と同じ選択規則(`find_budget_aggregate_row`)
    を1年ずらして呼ぶだけの薄いラッパー — 規則自体は1箇所(rs_columns.py)に
    集約されているので、ここで選択ロジックを複製しない。見つからなければ
    `None`(そもそも1年目の事業でbudget_summaryに前年度の行が無い等、
    実データではまだ確認していない欠損として扱う。`allow_missing=True`)。
    """
    prior_year = str(int(fiscal_year) - 1)
    row = rs_columns.find_budget_aggregate_row(
        rows_for_project, prior_year, allow_missing=True
    )
    if row is None:
        return None
    idx_executed = rs_columns.RS_FILES["budget_summary"].col["executed_amount"]
    return normalize_amount(row[idx_executed])


def _annual_budgets_for(
    rows_for_project: list[list[str]], stats: RsParseStats
) -> tuple[AnnualBudgetLine, ...]:
    """この事業についてbudget_summaryが語るすべての会計年度分を取る(裁定B99)。

    **年度の集合をハードコードしない。** 「2021〜2025」と書く代わりに、
    その事業の行に現れる[13]予算年度の集合から導出する —— 将来RSが6年度分を
    配れば自動で増え、1年度分しか持たない事業(実測554事業)でも同じ経路で
    通る(実測の年度数分布: 5年3,574 / 4年234 / 3年812 / 2年620 / 1年554、
    計5,794事業・23,036件)。

    **集計行の選択規則は書かない。** `_current_year_budget_amount` と同じ
    `rs_columns.find_budget_aggregate_row(..., allow_missing=True)` を年度ごとに
    呼ぶだけの薄いラッパーである(規則の複製が将来ドリフトすることを避ける
    ため、規則はrs_columns.pyの1箇所に集約されている。同関数のdocstring)。

    年度の順序は昇順で固定する —— URIは年度から決まるので出力の同一性には
    影響しないが、件数だけを見る検算で行順に依存しないようにする。

    **集計行が1件も無い年度は作らない**(その年度について当初予算も歳出予算
    現額も分からないので、金額8項目すべてが`None`のノードになる)。ただし黙って
    落とさず`stats.budget_summary_years_without_aggregate_row`に数える ——
    実測では(予算事業ID, 予算年度)23,036組すべてが集計行をちょうど1件持ち
    0件の組は存在しない(rs_columns.py 検証13)ので、この数が0でなくなったら
    それ自体が配布形態の変化の合図である。
    """
    spec = rs_columns.RS_FILES["budget_summary"]
    idx_fy = spec.col["budget_fiscal_year"]

    out: list[AnnualBudgetLine] = []
    for budget_fiscal_year in sorted({row[idx_fy] for row in rows_for_project}):
        row = rs_columns.find_budget_aggregate_row(
            rows_for_project, budget_fiscal_year, allow_missing=True
        )
        if row is None:
            stats.budget_summary_years_without_aggregate_row += 1
            continue
        out.append(
            AnnualBudgetLine(
                budget_fiscal_year=budget_fiscal_year,
                initial_budget=normalize_amount(row[spec.col["budget_amount"]]),
                supplementary_budget=normalize_amount(row[spec.col["supplementary_budget"]]),
                carried_over_from_previous_year=normalize_amount(
                    row[spec.col["carried_over_from_previous_year"]]
                ),
                reserve_fund=normalize_amount(row[spec.col["reserve_fund"]]),
                total_budget_available=normalize_amount(
                    row[spec.col["total_budget_available"]]
                ),
                executed_amount=normalize_amount(row[spec.col["executed_amount"]]),
                carried_over_to_next_year=normalize_amount(
                    row[spec.col["carried_over_to_next_year"]]
                ),
                # **この列だけが小数表記(`'45013000.0'`)。** 他の8列と同じ
                # `normalize_amount`に通すのが正しい扱いで、末尾の`.0`は
                # そこで落ちる(同関数のdocstringにTask 7時点からの実例
                # `'50617000.0'`がある)
                next_year_request=normalize_amount(row[spec.col["next_year_request"]]),
            )
        )
    return tuple(out)


def _basis_law_citations_for(rows_for_project: list[list[str]]) -> tuple[BasisLawCitation, ...]:
    spec = rs_columns.RS_FILES["policy_measure_laws_and_regulations"]
    idx_id = spec.col["basis_law_id"]
    idx_title = spec.col["basis_law_text"]
    out = []
    for r in rows_for_project:
        law_id = r[idx_id].strip() or None
        law_title = _one_line(r[idx_title].strip()) or None
        out.append(BasisLawCitation(law_id=law_id, law_title=law_title))
    return tuple(out)


def _is_bundled_row(row: list[str], idx_flag: int, idx_name: int) -> bool:
    """束ね行の判定。「その他」フラグ・表示名のいずれかが立っていれば束ね行とする

    (rs_columns.py照合記録「検証7」: フラグが立った行に法人番号が入っている行は
    実データに0件なので、この判定を先に行っても法人番号直結の対象を取りこぼさない)。
    """
    return row[idx_flag].strip().upper() == "TRUE" or row[idx_name].strip() == "その他"


def _block_roles_for(
    rows_for_project: list[list[str]], idx_name: int, idx_block: int, idx_role: int
) -> dict[str, str]:
    """(ブロック番号 → [16]役割の文言)の対応を作る(B20)。

    [16]は**ブロック行(支出先名が空の行)にしか物理的に現れない** — 支出先行
    自身の[16]は常に空文字(実データ全193,912行で確認。
    rs_columns.py照合記録「検証12」)。1ブロックの支出先は
    複数の物理行に分かれる(検証6)ため、支出先行を作る前にブロック行だけを
    1パス先取りして対応表を作る必要がある(1回のループで両方をこなそうとすると
    「ブロック行が対応する支出先行より必ず先に現れる」という、検証していない
    ファイル順序への依存が生まれるため、2パスにする)。

    **1ブロックに物理行が2件以上ある実例が1件だけある**(project_id=1409・
    ブロックA・株式会社日本政策金融公庫。[15]支出先の数='0'/役割='-'の行と、
    [15]='1'/役割='※信用保証協会が代位弁済を行った場合...'の行が両方存在する。
    全20,701ブロック行のうち、この1件だけが(project_id,ブロック番号)の
    複合キーに対して2行を持つ)。**後に現れた行の役割で上書きする**(単純な
    後勝ち。この1件のためだけに「どちらがより完全な記述か」を判定する規則を
    作らない — 実害は最大1ブロック)。
    """
    out: dict[str, str] = {}
    for r in rows_for_project:
        if not r[idx_name].strip():  # ブロック行
            out[r[idx_block]] = r[idx_role].strip()
    return out


# =============================================================================
# 資金の流れ(支出先ブロック・間接経費。裁定B97)
# =============================================================================


@dataclass(frozen=True)
class _BlockAttributes:
    """5-1のブロック行が持つ属性(5-2と突き合わせる前の「半分」)。

    `amount` が `int`(`None`ではない)なのは、この辞書に入るのが
    「[17]ブロックの合計支出額が非空のブロック行」だけだからである
    ——金額の無いブロックは5-1側の属性を一切持たないものとして扱い、
    `ExpenditureBlockLine.amount=None` で表す(そちらは`None`を許す)。
    """

    block_name: str
    role: str
    amount: int
    payee_count: int | None


def _block_attributes_for(rows_for_project: list[list[str]]) -> dict[str, _BlockAttributes]:
    """5-1のブロック行から(ブロック番号 → 名前・役割・金額・支出先の数)を作る。

    `_block_roles_for`(支出先行へ`role`を伝播させるための対応表)と**対象が
    違う**ので別関数にする: あちらはブロック行をすべて採って後勝ちで上書き
    するが、ここは**[17]ブロックの合計支出額が非空の行だけ**を採る。
    実測(2026-09-11): その条件を満たすブロック行は19,125行で、
    (事業, ブロック番号)に対しちょうど1行(重複0件)——事業1409ブロックAが
    2つのブロック行を持つ唯一の実例(`_block_roles_for` のdocstring)も、
    一方は[17]が空なのでここでは衝突しない。したがって後勝ちの上書き規則を
    ここに複製する必要は無い。

    ブロック番号が空のブロック行(実測203行)は鍵が作れないので採らない
    (うち[17]が非空の行は0件なので、この除外で金額は失われない)。
    """
    spec = rs_columns.RS_FILES["payee_payment_information"]
    idx_payee = spec.col["recipient_name"]
    idx_block = spec.col["block_number"]
    idx_block_name = spec.col["block_name"]
    idx_count = spec.col["block_payee_count"]
    idx_role = spec.col["expenditure_role"]
    idx_amount = spec.col["block_amount"]

    out: dict[str, _BlockAttributes] = {}
    for r in rows_for_project:
        if r[idx_payee].strip():
            continue  # 支出先行(ブロック行ではない)
        block_id = r[idx_block].strip()
        amount = normalize_amount(r[idx_amount])
        if not block_id or amount is None:
            continue
        out[block_id] = _BlockAttributes(
            block_name=r[idx_block_name].strip(),
            role=r[idx_role].strip(),
            amount=amount,
            payee_count=normalize_amount(r[idx_count]),
        )
    return out


def _blocks_for(
    block_attributes: Mapping[str, _BlockAttributes], connection_rows: list[list[str]]
) -> tuple[ExpenditureBlockLine, ...]:
    """5-1の属性と5-2のつながりを突き合わせて `ExpenditureBlockLine` を組み立てる。

    ブロックの集合は **5-1の金額行 ∪ 5-2の支出先ブロック ∪ 5-2の支出元ブロック**
    にする。支出元側まで含めるのは`funded_by`を閉じるためである
    ——実測(2026-09-11): 5-2の支出元ブロック4,257件のうち2件
    (事業274ブロックA・事業19873ブロックC)はどこの支出先にも現れず5-1にも
    金額行が無い。この2件を作らないと`budget:fundedBy`が型の無いURIを指し、
    参照整合ゲート(裁定B4)がリリース全体を止める。

    出現順は「5-1のブロック行の順 → 5-2の行の順(支出先が先、支出元が後)」。
    順序そのものに意味は無いが、同じ入力から同じ順で出ることを固定しておく
    (emitの出力が実行ごとに揺れないようにする)。

    名前は5-1の[14]を優先し、5-1に属性が無い(または名前が空の)ブロックだけ
    5-2の名前([17]支出先ブロック名 / [13]が非空の行の[14]支出元ブロック名)で
    埋める。実測: 5-1と5-2の両方に現れる18,988ブロックすべてで2つのファイルの
    名前が一致する(食い違い0件。schema/budget.yaml の ExpenditureBlock の
    docstring)ので、どちらを優先しても値は変わらない。
    """
    spec = rs_columns.RS_FILES["payee_payment_block_connection"]
    idx_from = spec.col["block_from"]
    idx_from_name = spec.col["block_from_name"]
    idx_paid = spec.col["paid_by_government"]
    idx_to = spec.col["block_to"]
    idx_to_name = spec.col["block_to_name"]
    idx_note = spec.col["flow_note"]

    order: list[str] = list(block_attributes)
    seen: set[str] = set(order)
    name_from_connection: dict[str, str] = {}
    paid_by_government: set[str] = set()
    funded_by: dict[str, list[str]] = {}
    flow_notes: dict[str, list[str]] = {}

    def _remember(block_id: str, name: str) -> None:
        if block_id not in seen:
            seen.add(block_id)
            order.append(block_id)
        if name and block_id not in name_from_connection:
            name_from_connection[block_id] = name

    for r in connection_rows:
        block_to = r[idx_to].strip()
        if not block_to:
            # 間接経費行・無内容行。実測(2026-09-11): [16]が空で[13]が非空の行、
            # および[16]が空で[15]がTRUEの行はいずれも0件なので、ここで抜けても
            # 辺と入口フラグは失われない
            continue
        _remember(block_to, r[idx_to_name].strip())
        block_from = r[idx_from].strip()
        if block_from:
            _remember(block_from, r[idx_from_name].strip())
            sources = funded_by.setdefault(block_to, [])
            if block_from not in sources:
                sources.append(block_from)
        if r[idx_paid].strip().upper() == "TRUE":
            paid_by_government.add(block_to)
        note = r[idx_note].strip()
        if note:
            notes = flow_notes.setdefault(block_to, [])
            if note not in notes:
                notes.append(note)

    out: list[ExpenditureBlockLine] = []
    for block_id in order:
        attrs = block_attributes.get(block_id)
        out.append(
            ExpenditureBlockLine(
                block_id=block_id,
                block_name=(
                    attrs.block_name
                    if attrs is not None and attrs.block_name
                    else name_from_connection.get(block_id, "")
                ),
                role=attrs.role if attrs is not None else "",
                amount=attrs.amount if attrs is not None else None,
                payee_count=attrs.payee_count if attrs is not None else None,
                paid_by_government=block_id in paid_by_government,
                funded_by=tuple(funded_by.get(block_id, ())),
                flow_notes=tuple(flow_notes.get(block_id, ())),
            )
        )
    return tuple(out)


def _indirect_costs_for(
    connection_rows: list[list[str]], stats: RsParseStats
) -> tuple[IndirectCostLine, ...]:
    """5-2の[20]項目・[21]金額から間接経費を取る(裁定B97)。

    判定は**金額列[21]の非空**で行う。[19]は「間接経費」という固定文言では
    なく自由記述である(実測2026-09-11: 2,432行のうち「間接経費」は2,023行で、
    残りは「事務費」「旅費」「文部科学省」等。rs_columns.pyの`indirect_flag`の
    注記参照)。[19][20][21]は2,432行すべてで3列同時に非空なので、どの列で
    判定しても同じ集合になるが、**金額が無い行を作らない**ために金額列を選ぶ
    (`IndirectCostLine.amount`は`int`であり欠損を表現できない)。

    同じ項目名が同じ事業に2回現れた場合は**金額を足して1件にし**、まとめた行数を
    `stats.block_connection_indirect_cost_duplicate_item` に数える(裁定B137)。項目名が
    URIの鍵なので、2件にはできない。以前は先頭だけを採っていた。2025年度に重複は無く、
    2026年度に5件ある(実測2026-12-30)。先頭だけでは、国が支払った額が足りなくなる。
    """
    spec = rs_columns.RS_FILES["payee_payment_block_connection"]
    idx_item = spec.col["indirect_item"]
    idx_amount = spec.col["indirect_amount"]

    amounts: dict[str, int] = {}
    for r in connection_rows:
        amount = normalize_amount(r[idx_amount])
        if amount is None:
            continue
        item = r[idx_item].strip()
        if item in amounts:
            stats.block_connection_indirect_cost_duplicate_item += 1
        amounts[item] = amounts.get(item, 0) + amount
    return tuple(IndirectCostLine(item=i, amount=a) for i, a in amounts.items())


def _counted_block_connection_rows(
    rows: Iterator[list[str]], stats: RsParseStats
) -> Iterator[list[str]]:
    """5-2の全行を読みながら、行の種別を`stats`に数えてそのまま流す。

    **事業ごとではなくファイル全体で数える。** `_expenditures_for` 等が
    事業ループの中で数えるのと違うのは、ここが答えるべき問いが「このファイルを
    読んだか・何行読んだか」(OPTIONAL_GROUPSのdocstring)であり、
    project_summaryの背骨に載っていない事業の行も「読んだ行」だからである。

    種別は4つで互いに素、和は全行に等しい(`RsParseStats`の該当節に実測値)。
    """
    spec = rs_columns.RS_FILES["payee_payment_block_connection"]
    idx_paid = spec.col["paid_by_government"]
    idx_to = spec.col["block_to"]
    idx_amount = spec.col["indirect_amount"]
    payload = (
        spec.col["block_from"], spec.col["block_from_name"], idx_paid, idx_to,
        spec.col["block_to_name"], spec.col["flow_note"], spec.col["indirect_flag"],
        spec.col["indirect_item"], idx_amount,
    )

    for row in rows:
        stats.block_connection_rows += 1
        if row[idx_to].strip():
            if row[idx_paid].strip().upper() == "TRUE":
                stats.block_connection_rows_paid_by_government += 1
            else:
                stats.block_connection_rows_edge += 1
        elif row[idx_amount].strip():
            stats.block_connection_rows_indirect_cost += 1
        elif not any(row[i].strip() for i in payload):
            stats.block_connection_rows_without_payload += 1
        else:
            # 上の3種のどれでもないのに内容がある行。実測0件だが、恒等式を
            # 閉じたまま「未知の形の行が現れた」ことを見せるために例外にする
            # (黙って無視すると、資金の流れが欠けた理由が誰にも見えなくなる)
            raise rs_columns.ColumnLayoutError(
                "payee_payment_block_connection に未知の形の行がある"
                f"(支出先ブロックも間接経費の金額も空だが内容がある): {row!r}。"
                " RSの配布フォーマットが変わった可能性がある"
            )
        yield row


def _expenditures_for(
    rows_for_project: list[list[str]], stats: RsParseStats
) -> tuple[ExpenditureLine, ...]:
    """支出先の集計行だけを取り、明細行(契約単位の内訳)は無視する。

    rs_columns.py照合記録「検証6」: 1支出先につき[23]支出先の合計支出額が
    非空の行はちょうど1件(実データ74,291組全件で確認済み)。単純な行フィルタで
    足りる(budget_summaryのようなfind_*_aggregate_rowは不要)。

    [23]が空の行には2種類ある(検証6追記): (a) [25]契約単位の内訳が非空の
    構造上の明細行(想定内。黙って無視するのが正しい動作。
    `stats.payee_rows_contract_detail` に数える)、(b) [23]も[25]も空で
    金額が本当に欠落している行(実測755行。`stats.payee_rows_missing_amount`
    に数える)。ブロック行(支出先名が空。実測20,701行。[23][25]とも
    非空の行は0件=金額の喪失なし。指摘11)は `stats.payee_rows_block` に
    数える。3つとも数えないと、`RsRow.expenditures`が該当行を表現できる形を
    持たないため、この関数を抜けた時点で誰も数えられなくなる
    (欠陥型4「消費者のいない記録」)。
    """
    spec = rs_columns.RS_FILES["payee_payment_information"]
    idx_name = spec.col["recipient_name"]
    idx_bangou = spec.col["recipient_houjin_bangou"]
    idx_flag = spec.col["recipient_other_flag"]
    idx_amount = spec.col["expenditure_amount"]
    idx_contract_amount = spec.col["contract_amount"]
    idx_block = spec.col["block_number"]
    idx_role = spec.col["expenditure_role"]

    block_role = _block_roles_for(rows_for_project, idx_name, idx_block, idx_role)

    out = []
    for r in rows_for_project:
        name = r[idx_name].strip()
        if not name:
            stats.payee_rows_block += 1  # ブロック行(支出先名が空)
            continue
        amount_raw = r[idx_amount]
        amount = normalize_amount(amount_raw)
        if amount is None:
            if normalize_amount(r[idx_contract_amount]) is None:
                stats.payee_rows_missing_amount += 1  # (b) 本当に欠落
            else:
                stats.payee_rows_contract_detail += 1  # (a) 構造上の明細行
            continue
        bangou = r[idx_bangou].strip() or None
        is_bundled = _is_bundled_row(r, idx_flag, idx_name)
        out.append(
            ExpenditureLine(
                recipient_name=name,
                recipient_houjin_bangou=None if is_bundled else bangou,
                is_bundled=is_bundled,
                amount=amount,
                role=block_role.get(r[idx_block], ""),
                block_id=r[idx_block].strip(),
            )
        )
    return tuple(out)


def parse_rs(
    paths: Mapping[str, Path],
    stats: RsParseStats | None = None,
    *,
    sheet_year: str | None = None,
) -> Iterator[RsRow]:
    """RSの複数ファイルを読み、project_idで結合した `RsRow` を生成する。

    `paths` は group_key(rs_columns.RS_FILESのキー) → ファイルパス(配布形態の
    zip、またはfixtureの生CSV)。`REQUIRED_GROUPS` の4つが必須(organization_
    informationはRS_COLがどの論理名にも使わないため対象外。rs_columns.py参照)。
    project_id の集合は project_summary を正準の出典とする(RS_COLの設計。
    他の3ファイルも実データでは同じ集合を持つが、project_summaryが「この
    事業年度のレビューシートに載っている事業」の正の出典)。

    **`OPTIONAL_GROUPS`(payee_payment_block_connection。裁定B97)は無くても
    落ちない** —— 無ければ`RsRow.blocks`/`RsRow.indirect_costs`が全事業で
    空になる。**空の理由は`stats.block_connection_read`で区別できる**
    (OPTIONAL_GROUPSのdocstring参照。「渡していないから空」を「データに
    無いから空」と混同させない)。

    `sheet_year` を渡すと、project_summaryの事業年度がその年度でない行で止まる
    (年度の違うファイルを混ぜて結合しないため。結合の鍵は事業IDだけである)。

    `stats` に `RsParseStats` を渡すと、`build_projects` が受け取れない
    parse段階の欠損件数(`payee_rows_missing_amount`)がそこに書き込まれる
    (organization.parse_fileのstats引数と同じ設計)。渡さなければ内部で
    使い捨てる(件数を要らない呼び出し元(単発テスト等)を壊さないため)。
    """
    missing = [g for g in REQUIRED_GROUPS if g not in paths]
    if missing:
        raise ValueError(f"paths に必須のグループが無い: {missing}")

    st = stats if stats is not None else RsParseStats()

    project_spec = rs_columns.RS_FILES["project_summary"]
    idx_pid = project_spec.col["project_id"]
    idx_name = project_spec.col["project_name"]
    idx_ministry = project_spec.col["ministry_name"]
    idx_fy = project_spec.col["fiscal_year"]

    spine: dict[str, tuple[str, str, str]] = {}
    order: list[str] = []
    for row in _group_rows("project_summary", paths["project_summary"]):
        pid = row[idx_pid]
        if sheet_year is not None and row[idx_fy] != sheet_year:
            raise rs_columns.ColumnLayoutError(
                f"project_summary: {sheet_year}年度のファイルに{row[idx_fy]!r}年度の行がある"
                f"(事業{pid})"
            )
        if pid not in spine:
            spine[pid] = (_one_line(row[idx_name]), row[idx_ministry], row[idx_fy])
            order.append(pid)
        else:
            # project_summaryも「1事業=複数行」構造を持つ(task-7-review.md
            # 指摘5。241事業・267行。[22]主要経費のみ行間で異なり、採用する
            # project_name/ministry_name/fiscal_yearは241事業全件で一致する
            # ことを確認済み — rs_columns.py照合記録参照)。先頭行だけを採り、
            # 以降を捨てるのは正しい動作だが、捨てた行数を数えないと「渡す先が
            # 無いので誰も数えられない」記録になる(欠陥型4)
            st.project_summary_duplicate_rows += 1

    budget_by_pid = _group_by_project_id(
        _group_rows("budget_summary", paths["budget_summary"], st)
    )
    law_by_pid = _group_by_project_id(
        _group_rows("policy_measure_laws_and_regulations", paths["policy_measure_laws_and_regulations"])
    )
    payee_by_pid = _group_by_project_id(
        _group_rows("payee_payment_information", paths["payee_payment_information"], st)
    )

    # 裁定B97: 任意グループ。無ければ空の辞書のまま進む(blocks/indirect_costsが
    # 全事業で空になり、そのことは st.block_connection_read が偽であることから
    # 読み取れる)
    connection_by_pid: dict[str, list[list[str]]] = {}
    # `st`ではなくローカルで判定する —— `stats`は呼び出し元から渡される
    # 使い回し可能なオブジェクトであり、そこに書いた値を同じ関数の分岐条件に
    # 使うと、前回の呼び出しの痕跡でこの回の挙動が変わる経路ができる
    has_block_connection = "payee_payment_block_connection" in paths
    if has_block_connection:
        st.block_connection_read = True
        connection_by_pid = _group_by_project_id(
            _counted_block_connection_rows(
                _group_rows(
                    "payee_payment_block_connection",
                    paths["payee_payment_block_connection"],
                ),
                st,
            )
        )

    for pid in order:
        project_name, ministry_name, fiscal_year = spine[pid]
        rows_for_project = budget_by_pid.get(pid, [])
        payee_rows = payee_by_pid.get(pid, [])
        connection_rows = connection_by_pid.get(pid, [])
        yield RsRow(
            project_id=pid,
            fiscal_year=fiscal_year,
            project_name=project_name,
            ministry_name=ministry_name,
            budget_amount=_current_year_budget_amount(rows_for_project, fiscal_year),
            prior_year_executed_amount=_prior_year_executed_amount(rows_for_project, fiscal_year),
            annual_budgets=_annual_budgets_for(rows_for_project, st),
            basis_law_citations=_basis_law_citations_for(law_by_pid.get(pid, [])),
            expenditures=_expenditures_for(payee_rows, st),
            # ブロックは5-2が無ければ組み立てない(5-1だけでは入口フラグ・
            # 出どころが分からず、「段を区別して合計する」というこのクラスの
            # 存在理由が満たせないため。半分だけのブロックをKGに出すと
            # paidByGovernment偽のブロックと区別できない)
            blocks=(
                _blocks_for(_block_attributes_for(payee_rows), connection_rows)
                if has_block_connection
                else ()
            ),
            indirect_costs=_indirect_costs_for(connection_rows, st),
        )


# =============================================================================
# laws_index_by_title(Step 4準備)
# =============================================================================


def laws_index_by_title(records: Iterable[LawRecord]) -> dict[str, list[LawRecord]]:
    """`LawRecord` を題名・略称の両方でグループ化する(B13の名称フォールバックの入力)。

    `law.to_ministry_reference` と同じ理由で値を `list[LawRecord]` にする —
    同じ題名/略称を持つ法令が複数あれば、それがAMBIGUOUSの検出そのものになる。
    1件のLawRecordが複数のキー(題名+各略称)の下に現れ得る。
    """
    idx: dict[str, list[LawRecord]] = {}
    for r in records:
        if r.law_title:
            idx.setdefault(r.law_title, []).append(r)
        for a in r.abbrev:
            if a:
                idx.setdefault(a, []).append(r)
    return idx


_TRAILING_PAREN_RE = re.compile(r"（[^（）]*）\s*$")


@dataclass(frozen=True)
class LawResolution:
    """`resolve_basis_law` の結果。3値(§8.1)を1つの型にまとめる。"""

    record: LawRecord | None
    method: Literal["law_id", "title_raw", "title_stripped"] | None
    reason: Literal["NO_CANDIDATE", "AMBIGUOUS"] | None
    key: str | None  # 未解決のとき、core:unresolved_key に入れる値


def resolve_basis_law(
    citation: BasisLawCitation,
    laws_by_id: Mapping[str, LawRecord],
    laws_by_title: Mapping[str, list[LawRecord]],
) -> LawResolution:
    """1件の根拠法令引用を解決する(B13: law_id直結が主)。

    呼び出し側は「law_id・law_titleのいずれも空(引用そのものが無い)」行を
    あらかじめ除いていること(build_projectsのbasis_law_out_of_scope集計)。
    """
    if citation.law_id:
        # B13: law_idがある行はtitleへフォールバックしない(決定的な経路の
        # 結果そのものが答え。見つからなければNO_CANDIDATE — この時点で
        # 「law_idはあるがe-Govスナップショットには無い」ことが分かる)
        record = laws_by_id.get(citation.law_id)
        if record is not None:
            return LawResolution(record, "law_id", None, None)
        return LawResolution(None, None, "NO_CANDIDATE", citation.law_id)

    title = citation.law_title
    if not title:
        return LawResolution(None, None, "NO_CANDIDATE", "")

    matches = laws_by_title.get(title, [])
    if len(matches) == 1:
        return LawResolution(matches[0], "title_raw", None, None)
    if len(matches) > 1:
        return LawResolution(None, None, "AMBIGUOUS", title)

    # Trap 1(照合記録「検証5」): RS表記は題名の末尾に公布情報の全角括弧書きを
    # 持つことがある。e-Govのlaw_titleは公布情報を含まないため、末尾の
    # `（…）`を1回だけ剥がして完全一致を再試行する(曖昧照合はしない —
    # 剥がすのはこの1パターンのみで、カンマ区切りの複数法令並記等は
    # そのままNO_CANDIDATEになる)
    stripped = _TRAILING_PAREN_RE.sub("", title).strip()
    if stripped and stripped != title:
        matches = laws_by_title.get(stripped, [])
        if len(matches) == 1:
            return LawResolution(matches[0], "title_stripped", None, None)
        if len(matches) > 1:
            return LawResolution(None, None, "AMBIGUOUS", stripped)

    return LawResolution(None, None, "NO_CANDIDATE", title)


# =============================================================================
# build_recipient_name_index(Step 3: RSの支出先名の集合に限定してストリーミング)
# =============================================================================


def build_recipient_name_index(
    organizations: Iterable[Organization], target_normalized_names: set[str]
) -> dict[str, list[str]]:
    """法人番号 全件データを1パスで流し、`target_normalized_names` に含まれる

    正規化名だけを辞書に残す。**5.8M件を辞書に全載せしない**(R19)。
    `organizations` は `organization.parse_source` のジェネレータをそのまま
    渡すこと(全件をlist化しない)。
    """
    idx: dict[str, list[str]] = {}
    for org in organizations:
        normalized = normalize_corporate_name(org.name)
        if normalized in target_normalized_names:
            idx.setdefault(normalized, []).append(org.houjin_bangou)
    return idx


@dataclass(frozen=True)
class RecipientResolution:
    """`resolve_recipient` の結果。

    束ね行・センチネル行・実在しない法人番号の行(Ruling B27)はどれも
    method/reason ともに `None`(解決を試みていないことを型で表す —
    NO_CANDIDATEと紛れさせない)。`is_sentinel`/`is_nonexistent`で区別する:
    束ね行は「複数の支払先を意図的に集約した」行、センチネル行は「そもそも
    法人ではない支払先(個人・職員等)」の行、実在しない法人番号の行は
    「法人番号の形はしているが法人番号公表サイトの全件データに存在しない」
    行——どれも`budget:recipient`は張らないが、センチネル・実在しない法人番号
    の2つは**UnresolvedReferenceも作らない**(照合すべき実体がそもそも
    存在しないので「未解決」と呼ぶと嘘になる。B18・task-7-review.md指摘1/
    Ruling B27)。
    """

    houjin_bangou: str | None
    method: Literal["houjin_bangou", "name"] | None
    reason: Literal["NO_CANDIDATE", "AMBIGUOUS"] | None
    is_sentinel: bool = False
    is_nonexistent: bool = False


def resolve_recipient(
    line: ExpenditureLine,
    name_index: Mapping[str, list[str]],
    houjin_bangou_exists: Callable[[str], bool] | None = None,
) -> RecipientResolution:
    """支出先1件を解決する(B14: 法人番号直結 → 名称正規化の一意一致 → 未解決)。

    束ね行(is_bundled)は解決を試みない(B14: 「その他」への束ね行は名称解決の
    対象ではなく、束ね行として計数する。黙って落とさない — Expenditure自体は
    呼び出し側(build_projects)が作る)。

    **センチネル法人番号(`SENTINEL_HOUJIN_BANGOU`。B18・指摘1)は法人番号直結
    の対象から除外する** — 束ね行の判定の直後、法人番号直結の判定より前に
    見る(法人番号が非空でもセンチネルなら直結しない。束ね行チェックを先に
    置く理由は§8.1と同じ順序で、束ね行はそもそも法人番号を見ない設計だから)。

    **`houjin_bangou_exists`(Ruling B27)**: 渡された場合、センチネルでない
    非空の法人番号がこの述語で偽と判定されたら直結しない(`is_nonexistent`)。
    **既定は`None`(=検査しない)**——呼び出し側(pipeline.py)が全法人
    ストリームを実行した場合だけ、実際に認識した法人番号の集合から作った
    membership_testを渡す(B21のexternally_typedと同じ「黙って緩めない」
    精神。既存の呼び出し元(この引数を渡さない全ての呼び出し)は今までと
    同じ挙動を保つ)。
    """
    if line.is_bundled:
        return RecipientResolution(None, None, None)
    if line.recipient_houjin_bangou in SENTINEL_HOUJIN_BANGOU:
        return RecipientResolution(None, None, None, is_sentinel=True)
    if line.recipient_houjin_bangou:
        if houjin_bangou_exists is not None and not houjin_bangou_exists(
            line.recipient_houjin_bangou
        ):
            return RecipientResolution(None, None, None, is_nonexistent=True)
        return RecipientResolution(line.recipient_houjin_bangou, "houjin_bangou", None)

    normalized = normalize_corporate_name(line.recipient_name)
    candidates = name_index.get(normalized, [])
    if len(candidates) == 1:
        return RecipientResolution(candidates[0], "name", None)
    if len(candidates) > 1:
        return RecipientResolution(None, None, "AMBIGUOUS")
    return RecipientResolution(None, None, "NO_CANDIDATE")


# =============================================================================
# build_projects(rows, ministry_ref, laws_by_id, laws_by_title) -> BuildResult
# =============================================================================


@dataclass
class BuildStats:
    """解決率・束ね件数・未解決内訳(§11.1の観測性。欠陥型4対策)。

    PipelineReportに載せてenforce_release_gate/Task 11が読める形にすることは
    pipeline.pyへの結線を担うタスク(Task 11。brief引き継ぐ決定・環境注記参照)
    の作業だが、その入力になる件数はここで確定させる。
    """

    projects_seen: int = 0
    ministries_resolved: int = 0
    ministries_unresolved: int = 0
    budget_amount_missing: int = 0
    basis_law_out_of_scope: int = 0
    basis_law_resolved_by_id: int = 0
    basis_law_resolved_by_title_raw: int = 0
    basis_law_resolved_by_title_stripped: int = 0
    basis_law_unresolved: int = 0
    expenditures_seen: int = 0
    expenditures_bundled: int = 0
    recipients_sentinel: int = 0
    # Ruling B27: 形式は法人番号だがhoujin_bangou_existsが偽と判定した件数
    # (実データで全法人フラグONでも60件・distinct53件が残ることが確定して
    # いる。センチネルと同じ「recipientを張らずUnresolvedReferenceも作らない」
    # 扱い)。`houjin_bangou_exists`を渡さない呼び出しでは常に0のまま
    recipients_nonexistent_houjin_bangou: int = 0
    recipients_resolved_by_houjin_bangou: int = 0
    recipients_resolved_by_name: int = 0
    recipients_unresolved: int = 0
    # =========================================================================
    # 裁定B97: 資金の流れ。`blocks_paid_by_government`(入口ブロック)が
    # 「国が払った額」の分母になるブロック数で、この3つが0のまま(かつ
    # `RsParseStats.block_connection_read`が偽)なら5-2を渡していない
    # =========================================================================
    blocks_seen: int = 0
    blocks_paid_by_government: int = 0
    indirect_costs_seen: int = 0
    # 支出先行の[13]ブロック番号に対応するブロックを組み立てられなかった件数
    # (`budget:inBlock`を張らずに支出自体は残す)。**参照整合ゲート(裁定B4)は
    # `budget:inBlock`も検査する**ので、存在しないブロックURIを張ると
    # リリース全体が止まる。実測(2026-09-11)は0件 —— 支出としてemitされる
    # 19,125ブロック分の支出先行はすべて5-1に金額のあるブロック行を持つ ——
    # だが、黙って落とすと将来この前提が崩れたときに「段が付いていない支出」の
    # 存在が誰にも見えなくなる(欠陥型4)
    expenditures_block_unknown: int = 0
    # =========================================================================
    # 裁定B99: 年度ごとの予算と執行。実測(2026-09-11)は23,036件
    # (=5,794事業の予算年度の総数。1事業あたり1〜5年度)。
    # **`projects_seen`と同じ桁ではない** —— 事業数(5,794)の約4倍になるのが
    # 正常であり、5,794付近なら「レビューシート年度の1件しか取っていない」
    # (=このクラスを作った理由が消えている)合図である
    # =========================================================================
    annual_budgets_seen: int = 0


@dataclass(frozen=True)
class BudgetProjectRecord:
    project_id: str
    fiscal_year: str
    project_name: str
    ministry_houjin_bangou: str | None
    budget_amount: int | None
    basis_law_ids: tuple[str, ...]
    # B24(6): 観測専用(RDFには出さない。emit_budgetの対象外)。RsRowの
    # 同名フィールドのdocstring参照
    prior_year_executed_amount: int | None = None


#: `resolve_recipient`/`build_projects`が下す決定と1対1に対応する4分類
#: (budget.yaml RecipientMatchCategoryEnumの語彙そのもの。D-2裁定:
#: emit側はこの値を書くだけで、推論し直さない)
RecipientMatchCategory = Literal[
    "resolved", "unresolved", "bundled", "sentinel_or_nonexistent_houjin_bangou"
]


@dataclass(frozen=True)
class ExpenditureRecord:
    project_id: str
    fiscal_year: str
    seq: int
    recipient_houjin_bangou: str | None
    amount: int
    label: str
    is_bundled: bool
    # D-2裁定: build_projectsが`resolve_recipient`の結果から既に下した分類を
    # そのまま持たせる(既定値を持たせない——支出は必ずいずれか1つに分類
    # されるため、「決定を忘れた」場合に黙って埋めず呼び出し元を落とす。
    # 既定は止まる側)。cq06(旧: recipient/payeeLabel/UnresolvedReferenceの
    # 有無からOPTIONALで推論)が読み替える先はこのフィールドがemitした
    # budget:recipientMatchCategoryそのもの
    recipient_match_category: RecipientMatchCategory
    # センチネル行(B18)・実在しない法人番号の行(Ruling B27)の表示名。
    # `recipient_houjin_bangou`がNoneでも「未解決」ではない行だけがこれを持つ
    # (束ね行はlabelで足りるので持たない — budget.yaml Expenditureの
    # docstring参照)
    payee_label: str | None = None
    role: str = ""
    # 裁定B97: この支出が属する支出先ブロック(`budget:inBlock`)。
    # **`ExpenditureLine.block_id`(列の値そのもの)とは別物である** ——
    # ここに入るのは「同じ事業の`BuildResult.blocks`に実在するブロック番号」
    # だけで、対応するブロックが無ければ`None`にして
    # `BuildStats.expenditures_block_unknown`に数える(同フィールドのdocstring)。
    # 5-2を渡さないリリースでは全件`None`になる(ブロック自体が無いため)
    block_id: str | None = None


@dataclass(frozen=True)
class ExpenditureBlockRecord:
    """`budget:ExpenditureBlock` としてemitする1ブロック(裁定B97)。

    `ExpenditureRecord` と同じく、解決の判断は`build_projects`が済ませてあり
    emitはこれを書くだけにする。`funded_by` は同じ事業内のブロック番号の列で、
    **`BuildResult.blocks` に必ず実在する**(`_blocks_for` が支出元側の
    ブロックも作るため。同関数のdocstring)。emitはこれをそのまま
    `uris.expenditure_block_uri` に渡してよい。
    """

    project_id: str
    fiscal_year: str
    block_id: str
    block_name: str
    role: str
    amount: int | None
    payee_count: int | None
    paid_by_government: bool
    funded_by: tuple[str, ...]
    flow_notes: tuple[str, ...]


@dataclass(frozen=True)
class IndirectCostRecord:
    """`budget:IndirectCost` としてemitする1件(裁定B97)。"""

    project_id: str
    fiscal_year: str
    item: str
    amount: int


@dataclass(frozen=True)
class AnnualBudgetRecord:
    """`budget:AnnualBudget` としてemitする1件(裁定B99)。

    `ExpenditureBlockRecord`/`IndirectCostRecord` と同じく、解決の判断は
    `build_projects` が済ませてありemitはこれを書くだけにする。ここには
    解決すべき参照が無い(`project` は同じ事業のURIだけを指す)ので、
    `AnnualBudgetLine` に (project_id, fiscal_year) を添えた形そのままになる。

    **`fiscal_year` と `budget_fiscal_year` は別物である。** 前者は
    この記録が載っているレビューシート自体の年度(実測では全件2025)、
    後者は語られている会計年度(2021〜2025)。同一性は
    (fiscal_year, project_id, budget_fiscal_year)の組で決まる
    (`uris.annual_budget_uri`)。
    """

    project_id: str
    fiscal_year: str
    budget_fiscal_year: str
    initial_budget: int | None
    supplementary_budget: int | None
    carried_over_from_previous_year: int | None
    reserve_fund: int | None
    total_budget_available: int | None
    executed_amount: int | None
    carried_over_to_next_year: int | None
    next_year_request: int | None


@dataclass(frozen=True)
class UnresolvedBudgetReference:
    """emit_budgetがcore:UnresolvedReferenceを立てるための最小限の情報。

    `kind` で対象の軸を区別する: "ministry"/"basis_law" は主体がBudgetProject、
    "recipient" は主体がExpenditure(uris.pyの3つの専用URI関数に対応する)。
    """

    kind: Literal["ministry", "basis_law", "recipient"]
    fiscal_year: str
    project_id: str
    seq: int | None  # kind=="recipient" のときのみ意味を持つ
    key: str
    reason: str


@dataclass(frozen=True)
class BuildResult:
    projects: tuple[BudgetProjectRecord, ...]
    expenditures: tuple[ExpenditureRecord, ...]
    unresolved: tuple[UnresolvedBudgetReference, ...]
    stats: BuildStats = field(default_factory=BuildStats)
    # 裁定B97。5-2(payee_payment_block_connection)を渡さないリリースでは
    # 両方とも空になる(RsRow側で空になっているため)
    blocks: tuple[ExpenditureBlockRecord, ...] = ()
    indirect_costs: tuple[IndirectCostRecord, ...] = ()
    # 裁定B99。budget_summaryを空にしている呼び出し元(fixture)や、`RsRow`を
    # 直接組み立てる呼び出し元では空になる(`RsRow.annual_budgets`が空のため)
    annual_budgets: tuple[AnnualBudgetRecord, ...] = ()


def build_projects(
    rows: Iterable[RsRow],
    ministry_ref: Mapping[str, list[Ministry]],
    laws_by_id: Mapping[str, LawRecord],
    laws_by_title: Mapping[str, list[LawRecord]],
    name_index: Mapping[str, list[str]] = {},  # 読み取り専用。呼び出し側が変更しない
    houjin_bangou_exists: Callable[[str], bool] | None = None,
) -> BuildResult:
    """`RsRow` を解決済みの `BudgetProjectRecord` / `ExpenditureRecord` にする。

    **ブリーフ本文の署名は `(rows, ministry_ref, laws_by_title)` の3引数だが、
    3つの理由で逸脱する(Task 7報告書の逸脱台帳を参照)**:

    1. B13(law_id直結を主にする裁定)後は law_id 単体でも引けないと経路2の
       (1)が実装できないため、`laws_by_id` を第4引数として加えた
       (law.derive_jurisdictionが `old_ministries` を追加したのと同じ理由)
    2. Step 3(名称正規化による支出先解決)の結果を受け取る `name_index` が
       ブリーフのどの引数にも対応しないため、第5引数として加えた(既定は空辞書
       — 名称フォールバックを使わない呼び出し元(例: build_recipient_name_index
       を回す前の1回目のパースだけを見たいテスト)を壊さないため)。
       `build_recipient_name_index` の出力をそのまま渡せる形
       (`dict[normalized_name, list[houjin_bangou]]`)
    3. Ruling B27(Task 10修正ラウンド1): 実在しない法人番号を第5分類として
       弾くための`houjin_bangou_exists`を第6引数として加えた(既定は`None`
       =検査しない。`resolve_recipient`にそのまま渡すだけの薄い引き渡し)

    返り値も3-tupleではなく `BuildResult`(dataclass。中に stats を持つ)にした
    — 解決率・束ね件数・未解決内訳を「消費者のいない記録」にしないため(欠陥型4)。

    `ministry_ref` は `law.to_ministry_reference` と同じ形
    (`dict[name, list[Ministry]]`)。
    """
    stats = BuildStats()
    projects: list[BudgetProjectRecord] = []
    expenditures: list[ExpenditureRecord] = []
    unresolved: list[UnresolvedBudgetReference] = []
    blocks: list[ExpenditureBlockRecord] = []
    indirect_costs: list[IndirectCostRecord] = []
    annual_budgets: list[AnnualBudgetRecord] = []

    for row in rows:
        stats.projects_seen += 1

        ministry_matches = ministry_ref.get(row.ministry_name, [])
        ministry_bangou: str | None = None
        if len(ministry_matches) == 1:
            ministry_bangou = ministry_matches[0].houjin_bangou
            stats.ministries_resolved += 1
        else:
            reason = "AMBIGUOUS" if len(ministry_matches) > 1 else "NO_CANDIDATE"
            stats.ministries_unresolved += 1
            unresolved.append(
                UnresolvedBudgetReference(
                    kind="ministry", fiscal_year=row.fiscal_year, project_id=row.project_id,
                    seq=None, key=row.ministry_name, reason=reason,
                )
            )

        if row.budget_amount is None:
            stats.budget_amount_missing += 1

        basis_law_ids: list[str] = []
        seen_law_ids: set[str] = set()
        for citation in row.basis_law_citations:
            if not citation.law_id and not citation.law_title:
                # 引用そのものが無い行(rs_columns.py検証4)。抽出失敗ではないので
                # 未解決にも解決にも数えない
                stats.basis_law_out_of_scope += 1
                continue
            resolution = resolve_basis_law(citation, laws_by_id, laws_by_title)
            if resolution.record is not None:
                if resolution.method == "law_id":
                    stats.basis_law_resolved_by_id += 1
                elif resolution.method == "title_raw":
                    stats.basis_law_resolved_by_title_raw += 1
                else:
                    stats.basis_law_resolved_by_title_stripped += 1
                if resolution.record.law_id not in seen_law_ids:
                    seen_law_ids.add(resolution.record.law_id)
                    basis_law_ids.append(resolution.record.law_id)
            else:
                stats.basis_law_unresolved += 1
                unresolved.append(
                    UnresolvedBudgetReference(
                        kind="basis_law", fiscal_year=row.fiscal_year, project_id=row.project_id,
                        seq=None, key=resolution.key or "", reason=resolution.reason or "NO_CANDIDATE",
                    )
                )

        projects.append(
            BudgetProjectRecord(
                project_id=row.project_id,
                fiscal_year=row.fiscal_year,
                project_name=row.project_name,
                ministry_houjin_bangou=ministry_bangou,
                budget_amount=row.budget_amount,
                basis_law_ids=tuple(basis_law_ids),
                prior_year_executed_amount=row.prior_year_executed_amount,
            )
        )

        # 裁定B97: ブロックと間接経費はここで解決を要しない(参照先は同じ事業内
        # のブロックだけで、`_blocks_for`が閉じていることを保証している)。
        # 支出の`inBlock`が指せるブロック番号の集合を先に確定させる
        known_block_ids = {b.block_id for b in row.blocks}
        for block in row.blocks:
            stats.blocks_seen += 1
            if block.paid_by_government:
                stats.blocks_paid_by_government += 1
            blocks.append(
                ExpenditureBlockRecord(
                    project_id=row.project_id,
                    fiscal_year=row.fiscal_year,
                    block_id=block.block_id,
                    block_name=block.block_name,
                    role=block.role,
                    amount=block.amount,
                    payee_count=block.payee_count,
                    paid_by_government=block.paid_by_government,
                    funded_by=block.funded_by,
                    flow_notes=block.flow_notes,
                )
            )
        for cost in row.indirect_costs:
            stats.indirect_costs_seen += 1
            indirect_costs.append(
                IndirectCostRecord(
                    project_id=row.project_id,
                    fiscal_year=row.fiscal_year,
                    item=cost.item,
                    amount=cost.amount,
                )
            )

        # 裁定B99: 年度ごとの予算と執行。ブロックと同じく解決を要しない
        # (`project`が指すのは自分と同じ事業のURIだけ)。年度の重複除去は
        # `_annual_budgets_for`が年度の集合から組み立てる時点で済んでいる
        # ——URIの鍵が(年度, 事業, 予算年度)なので、同じ予算年度が2件来ると
        # 1ノードが`initialBudget`を2つ持って閉じたシェイプに違反する
        for annual in row.annual_budgets:
            stats.annual_budgets_seen += 1
            annual_budgets.append(
                AnnualBudgetRecord(
                    project_id=row.project_id,
                    fiscal_year=row.fiscal_year,
                    budget_fiscal_year=annual.budget_fiscal_year,
                    initial_budget=annual.initial_budget,
                    supplementary_budget=annual.supplementary_budget,
                    carried_over_from_previous_year=annual.carried_over_from_previous_year,
                    reserve_fund=annual.reserve_fund,
                    total_budget_available=annual.total_budget_available,
                    executed_amount=annual.executed_amount,
                    carried_over_to_next_year=annual.carried_over_to_next_year,
                    next_year_request=annual.next_year_request,
                )
            )

        for seq, line in enumerate(row.expenditures):
            stats.expenditures_seen += 1
            if line.is_bundled:
                stats.expenditures_bundled += 1
            recipient = resolve_recipient(line, name_index, houjin_bangou_exists)
            # D-2裁定: cq06が3重のOPTIONALで推論していた4分類を、その推論の
            # 元になっているこの分岐自身から直接書く(推論し直さない)。
            # 各分岐は上のresolve_recipientが返す状態と1対1(相互排他)なので
            # 判定順はどれからでも成立するが、既存のstats集計(下記)と同じ
            # 優先順(束ね→センチネル/実在しない法人番号→解決→未解決)に揃える
            if line.is_bundled:
                recipient_match_category: RecipientMatchCategory = "bundled"
            elif recipient.is_sentinel or recipient.is_nonexistent:
                recipient_match_category = "sentinel_or_nonexistent_houjin_bangou"
            elif recipient.method is not None:
                recipient_match_category = "resolved"
            else:
                recipient_match_category = "unresolved"
            # 裁定B97: 列にブロック番号があっても、対応するブロックを組み立て
            # られていなければ`inBlock`を張らない(存在しないURIを指すと参照
            # 整合ゲートがリリース全体を止める)。**その事業のブロックが1件も
            # 無いとき(=5-2を渡していないリリース、またはその事業が5-1にも
            # 5-2にもブロックを持たない)は数えない** —— 全件Noneになるのが
            # 「ブロックという概念がこのリリースに無い」の正しい表現であり、
            # 数えると5-2を渡さないテスト全部で警報が鳴り続けて意味を失う。
            # 数えるのは「同じ事業に他のブロックはあるのに、この支出のブロック
            # 番号だけ解決できない」=本当に異常な場合に限る
            block_id: str | None = None
            if line.block_id and line.block_id in known_block_ids:
                block_id = line.block_id
            elif line.block_id and known_block_ids:
                stats.expenditures_block_unknown += 1
            expenditures.append(
                ExpenditureRecord(
                    project_id=row.project_id,
                    fiscal_year=row.fiscal_year,
                    seq=seq,
                    recipient_houjin_bangou=recipient.houjin_bangou,
                    amount=line.amount,
                    label=line.recipient_name,
                    is_bundled=line.is_bundled,
                    recipient_match_category=recipient_match_category,
                    # センチネル行(B18)・実在しない法人番号の行(Ruling B27)
                    # だけがpayeeLabelを持つ。束ね行はlabelで表示名を既に
                    # 持つため、ここでは重複させない
                    payee_label=(
                        line.recipient_name
                        if (recipient.is_sentinel or recipient.is_nonexistent)
                        else None
                    ),
                    role=line.role,
                    block_id=block_id,
                )
            )
            if recipient.is_sentinel:
                # B18: 法人でない支払先(センチネル)。「未解決」ではない
                # (照合すべき実体が無い)ので UnresolvedReference は作らない
                stats.recipients_sentinel += 1
            elif recipient.is_nonexistent:
                # Ruling B27: 形式は法人番号だが実在しない。センチネルと同じ
                # 理由でUnresolvedReferenceは作らない
                stats.recipients_nonexistent_houjin_bangou += 1
            elif recipient.method == "houjin_bangou":
                stats.recipients_resolved_by_houjin_bangou += 1
            elif recipient.method == "name":
                stats.recipients_resolved_by_name += 1
            elif recipient.reason is not None:
                stats.recipients_unresolved += 1
                unresolved.append(
                    UnresolvedBudgetReference(
                        kind="recipient", fiscal_year=row.fiscal_year, project_id=row.project_id,
                        seq=seq, key=line.recipient_name, reason=recipient.reason,
                    )
                )

    return BuildResult(
        projects=tuple(projects),
        expenditures=tuple(expenditures),
        unresolved=tuple(unresolved),
        stats=stats,
        blocks=tuple(blocks),
        indirect_costs=tuple(indirect_costs),
        annual_budgets=tuple(annual_budgets),
    )


__all__ = [
    "OPTIONAL_GROUPS",
    "REQUIRED_GROUPS",
    "SENTINEL_HOUJIN_BANGOU",
    "AnnualBudgetLine",
    "AnnualBudgetRecord",
    "BasisLawCitation",
    "BudgetProjectRecord",
    "BuildResult",
    "BuildStats",
    "ExpenditureBlockLine",
    "ExpenditureBlockRecord",
    "ExpenditureLine",
    "ExpenditureRecord",
    "IndirectCostLine",
    "IndirectCostRecord",
    "LawResolution",
    "RecipientResolution",
    "RsParseStats",
    "RsRow",
    "UnresolvedBudgetReference",
    "build_projects",
    "build_recipient_name_index",
    "laws_index_by_title",
    "normalize_amount",
    "normalize_corporate_name",
    "parse_rs",
    "resolve_basis_law",
    "resolve_recipient",
]
