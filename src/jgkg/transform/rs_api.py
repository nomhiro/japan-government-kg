"""保存済みRS詳細JSONを既存の事業・法令IDへ接続する。"""
import re
from dataclasses import dataclass

from jgkg.transform.rs import (
    SENTINEL_HOUJIN_BANGOU,
    BudgetProjectRecord,
    ExpenditureBlockRecord,
    ExpenditureRecord,
    IndirectCostRecord,
    UnresolvedBudgetReference,
)
from jgkg.uris import HOUJIN_BANGOU_RE


@dataclass(frozen=True)
class DetailRecords:
    project: BudgetProjectRecord
    indirect: tuple[IndirectCostRecord, ...]
    unresolved: tuple[UnresolvedBudgetReference, ...]
    laws: tuple[dict, ...]


def project_number(value) -> str:
    if not isinstance(value, str) or not value.isascii() or not value.isdigit():
        raise ValueError("事業番号がASCII数字ではない")
    return str(int(value))


def detail_records(data: dict) -> DetailRecords:
    pid = project_number(data["project_number"])
    year = str(data["fiscal_year"])
    laws = []
    unresolved = []
    for citation in data.get("legal_bases", []):
        # 手入力IDや名称のみの根拠をe-Gov法令IDとみなさない。
        identifier = citation.get("id")
        if (citation.get("is_manual_input") is False
                and isinstance(identifier, str) and re.fullmatch(r"[0-9A-Z]{15}", identifier)):
            laws.append(citation)
        else:
            key = citation.get("name") or identifier
            if key:
                unresolved.append(UnresolvedBudgetReference(
                    "basis_law", year, pid, None, str(key), "NO_CANDIDATE"))
    ministry = data.get("ministry_name")
    if ministry:
        # 詳細の府省UUIDを法人番号へ変換できる一次資料がない。原文を保持する。
        unresolved.append(UnresolvedBudgetReference(
            "ministry", year, pid, None, ministry, "NO_CANDIDATE"))
    indirect = []
    for item in (data.get("payment_indirect_costs") or {}).get("costs", []):
        amount = item.get("amount")
        if amount is not None:
            if type(amount) is not int:
                raise ValueError("間接経費が整数円ではない")
            indirect.append(IndirectCostRecord(pid, year, item["label"], amount))
    return DetailRecords(
        BudgetProjectRecord(pid, year, data["name"], None, None,
                            tuple(sorted({item["id"] for item in laws}))),
        tuple(indirect), tuple(unresolved), tuple(laws),
    )


def payment_records(year: str, pid: str, groups: list, edges: list):
    """支出先ブロック・支出先別合計を既存語彙へ。負値は非開示として保持。"""
    codes = {group["id"]: group["display_code"] for group in groups}
    if len(set(codes.values())) != len(codes):
        raise ValueError("支出ブロック番号重複")
    funded = {key: [] for key in codes}
    direct = set()
    notes = {key: [] for key in codes}
    unsupported_edges = 0
    for edge in edges:
        target, source = edge["target_node_id"], edge["source_node_id"]
        if target not in codes or (source is not None and source not in codes):
            # 契約先等の未対応ノードを既存ブロックと取り違えない。原本には全件残る。
            unsupported_edges += 1
            continue
        if edge["is_connected_to_source_root"]:
            direct.add(target)
        elif source is not None:
            funded[target].append(codes[source])
        if edge.get("label"):
            notes[target].append(edge["label"])
    blocks, payments, unresolved, organizations, trace = [], [], [], {}, []
    non_disclosed = 0
    seq = 0
    for gi, group in enumerate(groups):
        amount = group.get("total_amount")
        if amount is not None and type(amount) is not int:
            raise ValueError("ブロック合計が整数円ではない")
        if group.get("negative_total_amount_count") or (amount is not None and amount < 0):
            amount = None
        blocks.append(ExpenditureBlockRecord(
            pid, year, group["display_code"], group["name"], "", amount,
            group.get("payment_count"), group["id"] in direct,
            tuple(sorted(set(funded[group["id"]]))), tuple(sorted(set(notes[group["id"]]))),
        ))
        for pi, payment in enumerate(group["payments"]):
            amount = payment.get("total_contract_amount")
            if amount is not None and type(amount) is not int:
                raise ValueError("支出先合計が整数円ではない")
            if (amount is None or amount < 0 or payment.get("negative_total_contract_amount_count")):
                non_disclosed += 1
                continue
            number = payment.get("corporate_number")
            bundled = payment["is_others"]
            sentinel = number in SENTINEL_HOUJIN_BANGOU
            valid = isinstance(number, str) and HOUJIN_BANGOU_RE.fullmatch(number)
            recipient = number if valid and not sentinel and not bundled else None
            category = ("bundled" if bundled else "sentinel_or_nonexistent_houjin_bangou"
                        if sentinel else "resolved" if recipient else "unresolved")
            if recipient:
                organizations[recipient] = number
            elif category == "unresolved":
                unresolved.append(UnresolvedBudgetReference(
                    "recipient", year, pid, seq, payment["name"], "NO_CANDIDATE"))
            payments.append(ExpenditureRecord(
                pid, year, seq, recipient, amount, payment["name"], bundled, category,
                payment["name"] if sentinel else None, "", group["display_code"],
            ))
            trace.append({"seq": seq, "pointer": f"/{gi}/payments/{pi}/total_contract_amount"})
            seq += 1
    return blocks, payments, unresolved, organizations, trace, {
        "non_disclosed_payments": non_disclosed, "unsupported_edges": unsupported_edges,
    }
