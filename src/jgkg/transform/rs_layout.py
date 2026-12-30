"""RSの2026年11月からの様式を、`rs_columns.py` が照合した行の形へ直す(裁定B137)。

RSは2026年11月に 2-1(予算・執行サマリ)と 5-1(支出先_支出情報)の様式を変え、
2024年度と2025年度の分も同じ様式で作り直した。**読む側を2通りに分けず、入口で
以前の行の形へ直す。** 以前の様式の原本(8〜9月の取得分)も同じ経路で読めるので、
同じ年度を2つの様式で読んで結果を突き合わせられる(2025年度の全件で行った。
結果は裁定B137)。

2-1の変化:
  - 年度の合計が、専用の行ではなく会計ごとの行に**繰り返し**入る。足すと二重に
    なる。(事業, 予算年度)ごとに1つだけ採り、値が食い違えば止める。
  - **0が空欄になった。** 2025年度の全件で、以前0だった欄だけが空欄になり、
    空欄になった欄に0以外が入っていた例は無い。なので0として読む。件数は数える。
  - 「翌年度への繰越し(合計)」の列が無くなった。値が分からないので空のままにする
    (0とは書かない)。

5-1の変化:
  - ブロック・支出先・契約の3種類の行が、1行に畳まれた。ブロックの列は先頭の行に、
    支出先の合計はその支出先の先頭の行にだけ入る。
  - 1つの支出先の合計が、契約ごとに複数の行へ分かれることがある。足して1つにする。
  - **支出先の合計が欠けていることがある。** 2025年度では、同じ支出先に同額の契約が
    2件以上あると1件分しか入らない(20ブロック)。2026年度では、合計の列が空のまま
    契約の金額だけがある(7ブロック)。どちらもブロックの合計と合わないので分かる。同じファイルの契約の金額を足すとブロックの
    合計にちょうど一致するときだけ、その値を採る。一致しなければ何もしない
    (`pipeline._expenditure_block_amount_mismatches` が版を止める)。
"""
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass

from jgkg.transform import rs_columns
from jgkg.transform.rs_columns import ColumnLayoutError

_COMMON = rs_columns.RS_FILES["budget_summary"].full_header[:13]

#: 2-1の新しい見出し(43列。2026-12-30に2025年度と2026年度の両方で照合)
BUDGET_SUMMARY_HEADER: tuple[str, ...] = (
    *_COMMON,
    "予算年度", "当初予算（一般会計・特別会計合計）", "補正予算（一般会計・特別会計合計）",
    "前年度から繰越し（一般会計・特別会計合計）", "予備費等（一般会計・特別会計合計）",
    "計（一般会計・特別会計歳出予算現額合計）", "執行額（一般会計・特別会計合計）", "執行率",
    "翌年度要求額（一般会計・特別会計合計）", "主な増減理由", "その他特記事項", "会計区分", "会計",
    "勘定", "当初予算", "第1次補正予算", "第2次補正予算", "第3次補正予算", "第4次補正予算",
    "第5次補正予算", "前年度から繰越し", "予備費等1", "予備費等2", "予備費等3", "予備費等4",
    "歳出予算現額", "執行額", "翌年度要求額", "要望額", "備考",
)

#: 5-1の新しい見出し。以前と違うのは落札率の1列だけで、**見出しだけでは行の形が
#: 変わったことが分かりにくい**
PAYEE_HEADER: tuple[str, ...] = tuple(
    "落札率（％）" if c == "落札率" else c
    for c in rs_columns.RS_FILES["payee_payment_information"].full_header
)

#: 論理名 → 新しい2-1の列。`carried_over_to_next_year` は新しい様式に無い
_BUDGET_TOTALS: dict[str, int] = {
    name: BUDGET_SUMMARY_HEADER.index(title)
    for name, title in {
        "budget_amount": "当初予算（一般会計・特別会計合計）",
        "supplementary_budget": "補正予算（一般会計・特別会計合計）",
        "carried_over_from_previous_year": "前年度から繰越し（一般会計・特別会計合計）",
        "reserve_fund": "予備費等（一般会計・特別会計合計）",
        "total_budget_available": "計（一般会計・特別会計歳出予算現額合計）",
        "executed_amount": "執行額（一般会計・特別会計合計）",
        "next_year_request": "翌年度要求額（一般会計・特別会計合計）",
    }.items()
}


@dataclass
class LayoutStats:
    """新しい様式を直すときに、値を補ったり捨てたりした件数。以前の様式なら全部0。"""

    #: 合計の欄が空欄で、0として読んだ数((事業, 予算年度)ごとに7欄を数える)
    budget_totals_blank_as_zero: int = 0
    #: 予算年度も金額も空の行(予算の記載が無い事業)。読み飛ばす
    budget_rows_without_year: int = 0
    #: 2行以上に分かれていた合計を、足して1つにした支出先の数
    payees_merged: int = 0
    #: 合計の列が欠けていて、契約の金額の和から採った支出先の数
    payees_restored_from_contracts: int = 0


def convert(
    group_key: str,
    header: tuple[str, ...],
    rows: Iterable[list[str]],
    to_int: Callable[[str], int | None],
    stats: LayoutStats,
) -> Iterator[list[str]] | None:
    """見出しが新しい様式なら、以前の形の行を返す。違えば `None`(呼び出し側が照合する)。"""
    if group_key == "budget_summary" and header == BUDGET_SUMMARY_HEADER:
        return _budget_rows(rows, to_int, stats)
    if group_key == "payee_payment_information" and header == PAYEE_HEADER:
        return _payee_rows(rows, to_int, stats)
    return None


def _budget_rows(
    rows: Iterable[list[str]], to_int: Callable[[str], int | None], stats: LayoutStats
) -> Iterator[list[str]]:
    spec = rs_columns.RS_FILES["budget_summary"]
    idx_pid = spec.col["project_id"]
    idx_year = BUDGET_SUMMARY_HEADER.index("予算年度")

    common: dict[tuple[str, str], list[str]] = {}
    totals: dict[tuple[str, str], tuple[int | None, ...]] = {}
    for row in rows:
        year = row[idx_year].strip()
        values = tuple(to_int(row[i]) for i in _BUDGET_TOTALS.values())
        if not year:
            if any(v is not None for v in values):
                raise ColumnLayoutError(
                    f"budget_summary: 事業{row[idx_pid]}に、予算年度が空で金額のある行がある"
                )
            stats.budget_rows_without_year += 1
            continue
        key = (row[idx_pid], year)
        common.setdefault(key, row[: len(_COMMON)])
        known = totals.get(key)
        blank = all(v is None for v in values)
        if known is None or all(v is None for v in known):
            totals[key] = values
        elif not blank and values != known:
            raise ColumnLayoutError(
                f"budget_summary: 事業{key[0]}の{key[1]}年度の合計が、行によって違う"
                f"({known} と {values})。どちらを採るか決められない"
            )

    for key, values in totals.items():
        out = [""] * spec.expected_columns
        out[: len(_COMMON)] = common[key]
        out[spec.col["budget_fiscal_year"]] = key[1]
        for name, value in zip(_BUDGET_TOTALS, values, strict=True):
            if value is None:
                stats.budget_totals_blank_as_zero += 1
                value = 0
            out[spec.col[name]] = str(value)
        yield out


@dataclass
class _Payee:
    row: list[str]
    totals: list[int]
    contracts: list[int]

    @property
    def total(self) -> int:
        return sum(self.totals)


def _payee_rows(
    rows: Iterable[list[str]], to_int: Callable[[str], int | None], stats: LayoutStats
) -> Iterator[list[str]]:
    spec = rs_columns.RS_FILES["payee_payment_information"]
    c = spec.col
    #: ブロックの属性の列(番号・名前・支出先の数・役割・合計)と、支出先の列
    block_cols = [c[k] for k in ("block_number", "block_name", "block_payee_count",
                                 "expenditure_role", "block_amount")]
    payee_cols = [c[k] for k in ("recipient_name", "recipient_houjin_bangou", "recipient_address",
                                 "recipient_kind_code", "recipient_other_flag")]

    blocks: dict[tuple[str, str], list[str]] = {}
    payees: dict[tuple[str, str], dict[tuple[str, ...], _Payee]] = {}
    for row in rows:
        key = (row[c["project_id"]], row[c["block_number"]].strip())
        block = blocks.get(key)
        if block is None:
            block = blocks[key] = [
                *row[: len(_COMMON)], *([""] * (spec.expected_columns - len(_COMMON)))
            ]
        for i in block_cols:
            if not row[i].strip():
                continue
            if not block[i]:
                block[i] = row[i]
            elif i == c["block_amount"] and to_int(block[i]) != to_int(row[i]):
                raise ColumnLayoutError(
                    f"payee_payment_information: 事業{key[0]}ブロック{key[1]}の合計が行によって違う"
                )

        total, contract = to_int(row[c["expenditure_amount"]]), to_int(row[c["contract_amount"]])
        name = row[c["recipient_name"]].strip()
        if not name:
            if total is not None or contract is not None:
                raise ColumnLayoutError(
                    f"payee_payment_information: 事業{key[0]}に、支出先名が無いのに金額のある行がある"
                )
            continue
        ident = (name, row[c["recipient_houjin_bangou"]].strip(),
                 row[c["recipient_other_flag"]].strip())
        payee = payees.setdefault(key, {}).get(ident)
        if payee is None:
            base = [*row[: len(_COMMON)], *([""] * (spec.expected_columns - len(_COMMON)))]
            base[c["block_number"]] = row[c["block_number"]]
            for i in payee_cols:
                base[i] = row[i]
            payee = payees[key][ident] = _Payee(base, [], [])
        if total is not None:
            payee.totals.append(total)
        if contract is not None:
            payee.contracts.append(contract)

    for key, block in blocks.items():
        yield block
        # 支出の連番(`uris.expenditure_uri`)は行の順から決まる。以前の様式はブロックの中が
        # 支出先名の順だった(2025年度の5,794事業中5,739で一致)ので、同じ順にする。
        # 新しい様式の順(金額の大きい順)のままだと、同じ支出のURIが版の間で入れ替わる
        group = [p for _, p in sorted(payees.get(key, {}).items(), key=lambda kv: kv[0][:2])]
        restored = _restored_from_contracts(group, to_int(block[c["block_amount"]]))
        for payee in group:
            amount: int | None = payee.total if payee.totals else None
            if id(payee) in restored:
                amount = sum(payee.contracts)
                stats.payees_restored_from_contracts += 1
            elif len(payee.totals) > 1:
                stats.payees_merged += 1
            out = list(payee.row)
            if amount is not None:
                out[c["expenditure_amount"]] = str(amount)
            yield out
            for contract in payee.contracts:
                detail = list(payee.row)
                detail[c["contract_amount"]] = str(contract)
                yield detail


def _restored_from_contracts(group: list[_Payee], block_amount: int | None) -> set[int]:
    """合計の列が欠けている支出先(の`id`)。直してブロックの合計に一致するときだけ返す。"""
    if block_amount is None or sum(p.total for p in group) == block_amount:
        return set()
    short = [p for p in group if sum(p.contracts) > p.total]
    fixed = sum(p.total for p in group) + sum(sum(p.contracts) - p.total for p in short)
    return {id(p) for p in short} if fixed == block_amount else set()
