"""府省が公表する「補助金等の交付決定」の資料を、1行ずつの記録にする(裁定B144)。

- 列は見出しの言葉で選ぶ。要る列が無い、または2つあるシートは `Unreadable`。位置では選ばない。
- **契約担当官等の氏名の列は読まない。** 交付先の名前も記録に残さない。画面に出す名前は、
  法人番号の台帳から取る。
- 読んだ行は、載せる行か、載せない理由(`Reading.skipped`)のどちらかに必ず数える。
"""
import csv
import datetime
import io
import re
import unicodedata
import warnings
import zipfile
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jgkg.connectors.subsidies import plain

HEADER_ROWS = 25
COLUMNS = {
    "payee": r"(補助金等?)?交付先(交付先|名称|名|の名称等)?",
    "number": r"法人番号",
    "program": r"事業名|補助事業等の名称",
    "amount": r"(補助金等)?交付決定額(交付決定額)?(\((円|単位:円|円単位|単位)\))?",
    "revised": r"\(改\)交付決定額",
    "before": r"変更前交付決定額(\((円|単位:円|円単位|単位)\))?",
    "date": r"交付決定日|交付決定年月日|補助金等?交付決定(等?に係る支出負担行為(ないし|又は)意思決定)?の日",
    "account": r"支出元会計区分(会計)?|備考\(支出元会計区分\)",
    "subaccount": r"勘定名",
    "ko": r"項|支出科目\(項\)|予算科目項|支出元項名称",
    "moku": r"目|\(目\)|支出元\(目\)名称|支出元目名称",
    "ko_only": r"支出科目",  # 国土交通省。中身は「項」の名前
}
REQUIRED = ("payee", "number", "program", "amount", "date")
SECOND_ROW = r"項|目|名称|交付先|勘定名|会計|公益法人の区分|交付決定額\(.*\)|変更前交付決定額\(.*\)"
_NUMBER = re.compile(r"(?<![0-9])[0-9]{13}(?![0-9])")
_AMOUNT = re.compile(r"\(?([-△▲]?)([0-9]+(?:,[0-9]{3})*)円?\)?")
_WAREKI = re.compile(r"(?:令和|R)(元|[0-9]{1,2})[年.]([0-9]{1,2})[月.]([0-9]{1,2})")
_EPOCH = datetime.date(1899, 12, 30)


class Unreadable(Exception):
    """読めない資料。文には理由だけを入れ、セルの中身を入れない。"""


@dataclass(frozen=True)
class Award:
    """公表資料の1行。法人番号は検査用の数字まで合っている。"""

    number: str
    program: str
    amount: int
    before: int | None
    decided_on: datetime.date | None
    account: str
    ko: str
    moku: str


@dataclass
class Reading:
    awards: list[Award] = field(default_factory=list)
    skipped: Counter[str] = field(default_factory=Counter)
    hidden_sheets: int = 0

    @property
    def rows(self) -> int:
        return len(self.awards) + sum(self.skipped.values())


def valid_number(text: str) -> bool:
    """法人番号の検査用の数字(先頭の1桁)を確かめる。"""
    if not re.fullmatch(r"[0-9]{13}", text):
        return False
    total = sum(int(c) * (1 if i % 2 == 0 else 2) for i, c in enumerate(reversed(text[1:])))
    return int(text[0]) == 9 - total % 9


def _sheets(body: bytes) -> Iterator[tuple[bool, list[list[Any]]]]:
    """(隠してあるか, 行) を返す。"""
    if body[:2] != b"PK":
        for name in ("utf-8-sig", "cp932"):
            try:
                yield False, list(csv.reader(io.StringIO(body.decode(name))))
                return
            except UnicodeDecodeError:
                continue
        raise Unreadable("unknown format")
    import openpyxl

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        book = openpyxl.load_workbook(io.BytesIO(body), read_only=True, data_only=True)
        for sheet in book.worksheets:
            sheet.reset_dimensions()  # 範囲の記録が実際と違うファイルがある
            yield sheet.sheet_state != "visible", [list(r) for r in sheet.iter_rows(values_only=True)]
        book.close()


def _raw(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return "" if value is None else str(value)


def _text(value: Any) -> str:
    return plain(_raw(value))


def _header(rows: list[list[Any]]) -> tuple[int, dict[str, int]]:
    """見出しの次の行の番号と、役ごとの列。見出しが2段なら、上下をつなげて読む。"""
    for i, row in enumerate(rows[:HEADER_ROWS]):
        top = [_text(c) for c in row]
        if "法人番号" not in top and not any(re.fullmatch(COLUMNS["payee"], c) for c in top):
            continue
        below = [_text(c) for c in rows[i + 1]] if i + 1 < len(rows) else []
        two = any(re.fullmatch(SECOND_ROW, c) for c in below) and not any(_NUMBER.search(c) for c in below)
        if two:
            width = max(len(top), len(below))
            top += [""] * (width - len(top))
            below += [""] * (width - len(below))
            top = [a + b for a, b in zip(top, below, strict=True)]
        columns: dict[str, int] = {}
        for role, pattern in COLUMNS.items():
            found = [j for j, cell in enumerate(top) if re.fullmatch(pattern, cell)]
            if len(found) > 1:
                raise Unreadable(f"two columns for {role}")
            if found:
                columns[role] = found[0]
        if missing := [role for role in REQUIRED if role not in columns]:
            raise Unreadable(f"no column for {' '.join(missing)}")
        return i + (2 if two else 1), columns
    raise Unreadable("no header")


def _amount(value: Any) -> int | None:
    """円の整数。文字のときは1行目だけを読む(2行目には「減額交付決定後」などの注記がある)。"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return round(value)
    lines = [plain(line) for line in str(value).splitlines()]
    found = _AMOUNT.fullmatch(next((line for line in lines if line), ""))
    if not found:
        return None
    return int(found[2].replace(",", "")) * (-1 if found[1] else 1)


def _date(value: Any) -> datetime.date | None:
    """決定の日。日付が2つ以上書いてあれば、どちらとも決めず None。"""
    if isinstance(value, datetime.datetime):
        value = value.date()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if not 40_000 <= value <= 60_000:  # Excelの日付の番号。2009年から2064年
            return None
        value = _EPOCH + datetime.timedelta(days=int(value))
    if isinstance(value, datetime.date):
        return value
    found = set(_WAREKI.findall(_text(value)))
    if len(found) != 1:
        return None
    year, month, day = found.pop()
    try:
        return datetime.date(2018 + (1 if year == "元" else int(year)), int(month), int(day))
    except ValueError:
        return None


def _numbers(value: Any) -> set[str]:
    """セルにある13桁の番号。改行で2つ並ぶことがあるので、空白を除く前に探す。"""
    spaced = unicodedata.normalize("NFKC", _raw(value))
    return set(_NUMBER.findall(spaced)) or set(_NUMBER.findall(plain(spaced)))


def _name(value: Any) -> str:
    """名前の表記。改行と続いた空白を詰める。幅や記号は変えない。"""
    return " ".join(str(value).split()) if value is not None else ""


def _item(value: Any) -> str:
    """科目の名前。厚生労働省などは「(項)」「(目)」を前に付ける。"""
    return re.sub(r"^\((項|目)\)", "", _text(value)).strip("-")


def _account(*values: Any) -> str:
    text = "".join(t for v in values if (t := _text(v).strip("-―ー")))
    return text[1:-1] if re.fullmatch(r"\([^()]*\)", text) else text


def _read_sheet(rows: list[list[Any]], into: Reading) -> None:
    start, columns = _header(rows)

    def cell(row: list[Any], role: str) -> Any:
        j = columns.get(role)
        return row[j] if j is not None and j < len(row) else None

    for row in rows[start:]:
        payee, number = _text(cell(row, "payee")), _text(cell(row, "number"))
        # 注記、区分の凡例、計の行
        if not payee and not number or re.fullmatch(r"(合|小|総)?計", payee):
            continue
        amount = _amount(cell(row, "amount"))
        before = _amount(cell(row, "before"))
        if (revised := _amount(cell(row, "revised"))) is not None:
            amount, before = revised, amount
        program = _name(cell(row, "program"))
        numbers = _numbers(cell(row, "number"))
        if amount is None:
            into.skipped["no_amount"] += 1
        elif not program or program.startswith("#"):
            into.skipped["no_program"] += 1
        elif len(numbers) > 1:
            into.skipped["several_numbers"] += 1
        elif not numbers:
            into.skipped["bad_number" if re.search(r"[0-9]{5}", number) else "no_number"] += 1
        elif not valid_number(only := numbers.pop()):
            into.skipped["bad_number"] += 1
        else:
            into.awards.append(Award(
                number=only, program=program, amount=amount, before=before,
                decided_on=_date(cell(row, "date")),
                account=_account(cell(row, "account"), cell(row, "subaccount")),
                ko=_item(cell(row, "ko")) or _item(cell(row, "ko_only")),
                moku=_item(cell(row, "moku")),
            ))  # fmt: skip


def read(body: bytes) -> Reading:
    """資料1つを読む。見えているシートが1つも無いか、読めないシートがあれば Unreadable。"""
    reading = Reading()
    seen = 0
    try:
        for hidden, rows in _sheets(body):
            if hidden:
                reading.hidden_sheets += 1
            elif any(_text(c) for row in rows for c in row):
                seen += 1
                _read_sheet(rows, reading)
    except Unreadable:
        raise
    except Exception as exc:
        raise Unreadable(type(exc).__name__) from exc
    if not seen:
        raise Unreadable("no sheet")
    return reading


def merge(readings: Iterable[Reading]) -> Reading:
    total = Reading()
    for reading in readings:
        total.awards += reading.awards
        total.skipped += reading.skipped
        total.hidden_sheets += reading.hidden_sheets
    return total


class ProjectsByItem:
    """同じ科目を使う、行政事業レビューの事業の候補(RSの2-2)。

    `years` は予算年度。会計は括弧と区切りを除いて比べ、片方がもう片方を含めば同じとみなす
    (RSは勘定まで、府省は会計までしか書かないことがある)。資料に会計が無ければ、会計は見ない。
    """

    COLUMNS = ("予算事業ID", "政策所管府省庁", "府省庁", "予算年度", "会計", "勘定", "項", "目")

    def __init__(self, table: Path, years: set[int]):
        self._found: dict[tuple[str, str, str], set[tuple[str, str]]] = {}
        with zipfile.ZipFile(table) as z:
            [name] = [n for n in z.namelist() if n.lower().endswith(".csv")]
            with z.open(name) as raw:
                lines = csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig", newline=""))
                if missing := set(self.COLUMNS) - set(lines.fieldnames or ()):
                    raise ValueError(f"RSの予算科目の表に列が無い: {sorted(missing)}")
                for line in lines:
                    if line["予算年度"] in {str(y) for y in years}:
                        self._add(line)

    def _add(self, line: dict[str, str]) -> None:
        kou, moku = plain(line["項"]), plain(line["目"])
        use = (self._bare(line["会計"] + line["勘定"]), line["予算事業ID"])
        for ministry in {plain(line["政策所管府省庁"]), plain(line["府省庁"])}:
            # 府省の資料には、項か目の一方しか無いことがある
            for key in {(ministry, kou, moku), (ministry, kou, ""), (ministry, "", moku)}:
                self._found.setdefault(key, set()).add(use)

    @staticmethod
    def _bare(account: str) -> str:
        return re.sub(r"[()\-・]", "", plain(account))

    def __call__(self, ministry: str, account: str, kou: str, moku: str) -> set[str]:
        """予算事業IDの集合。"""
        wanted = self._bare(account)
        return {
            project
            for theirs, project in self._found.get((plain(ministry), kou, moku), ())
            if wanted in theirs or theirs and theirs in wanted
        }
