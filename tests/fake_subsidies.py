"""補助金の資料の代役。**名前も番号も、全部作り物である。**"""
import io

import openpyxl

from jgkg.transform.subsidies import valid_number

HEADER = ["事業名", "補助金交付先名", "法人番号", "交付決定額", "支出元会計区分", "支出元(目)名称",
          "補助金交付決定に係る支出負担行為ないし意思決定の日"]  # fmt: skip


def number(n: int) -> str:
    """検査用の数字まで合った、作り物の法人番号。"""
    return next(s for d in range(1, 10) if valid_number(s := f"{d}{n:012d}"))


def row(name="見本補助金", payee="株式会社見本", no=None, amount=1000, account="一般会計",
        item="(目)見本事業費補助金", day="令和7年4月1日"):  # fmt: skip
    return [name, payee, number(1) if no is None else no, amount, account, item, day]


def book(*rows: list, header: list | None = None, hidden: list[list] | None = None) -> bytes:
    made = openpyxl.Workbook()
    sheet = made.active
    for line in [["様式1"], header or HEADER, *rows]:
        sheet.append(line)
    if hidden:
        extra = made.create_sheet("控え")
        extra.sheet_state = "hidden"
        for line in hidden:
            extra.append(line)
    out = io.BytesIO()
    made.save(out)
    return out.getvalue()
