"""支払先の名前のうち、団体と確かめられないものを公開しないこと(裁定B128)。

**ここに出てくる人名は、すべて作り物である。** 実データの名前を書かない。
"""
import subprocess
import sys

import pytest

from jgkg import payee_names
from jgkg.payee_names import WITHHELD, is_shown, normalize

BASE = "https://jgkg.norr-tech.com"
RS = f"<{BASE}/graph/rs-system/2026-09-11>"
ORGS = f"<{BASE}/graph/houjin-bangou-payees/2026-08-23>"
TYPE = "<http://www.w3.org/1999/02/22-rdf-syntax-ns#type>"
LABEL = "<http://www.w3.org/2004/02/skos/core#prefLabel>"


def _b(term: str) -> str:
    return f"<{BASE}/def/budget#{term}>"


def _c(term: str) -> str:
    return f"<{BASE}/def/core#{term}>"


@pytest.mark.parametrize("name", [
    "株式会社見本", "株式会社長見本工業所", "見本大学", "一般社団法人見本会", "見本税務署", "沖縄防衛局",
    "東京労働局に対する示達", "米国（海軍省）", "国際連合開発計画", "水産庁", "北海道",
    "その他", "個人Ａ", "職員（１２名）", "Sample Institute Ltd", "見本町役場事務局",
    "見本河川国道事務所", "関東農政局見本農業水利事業所", "個人事業主", "Sample Museum",
    "（一社）見本協会", "見本倉庫（株）", "厚生労働省（健康局）への支出委任", "見本特別会計作例勘定",
    "ケニア共和国", "在ケニア大", "職員Ａ（ジュネーブ）", "個人ａ", "某Ａ社", "見本助成金を受給しているＡ社",
    "【代表】見本協会、【共同】作例協会", "サンプル社", "個人Ａほか９名代理人兼本人Ｃ",
    "見本建設・作例工業共同企業体", "会計年度任用職員A", "アジア太平洋経済協力機構（APEC）",
    "ケニア事務所", "国際見本機関(IEA)", "独立行政法人見本協力機構(JICA)", "EBS (UK) LTD.", "国連見本オフィス",
    "ユネスコ", "日本見本技術機構・日本作例事業団共同提案体", "日本工営・日本見本協会共同提案体", "見本株式会社長崎営業所", "両立支援等助成金（テレワークコース）を受給している事業主Ａ", "日本赤十字社", "求職者", "都道府県", WITHHELD,
])  # fmt: skip
def test_organizations_and_generic_words_are_shown(name):
    assert payee_names.is_shown(name)


@pytest.mark.parametrize("name", [
    "見本太郎", "見本　太郎", "見本 太郎ほか３名", "ミホン・タロウ", "Taro Mihon",
    "見本太郎氏", "見本法律事務所", "見本太郎税理士事務所", "見本大学　見本太郎",
    "見本歯科", "見本商店", "見本", "TARO MIHON", "Ｍｒ．Ｔａｒｏ　Ｍｉｈｏｎ　Ｄｉｒｅｃｔｏｒ，　Mihon Center",
    "（一社）見本協会　作例太郎", "見本株式会社代表取締役見本太郎", "見本太郎への支出委任", "在見本太郎大", "見本太郎ａ",
    "【代表】見本太郎", "見本大学（見本太郎）", "見本（株） 作例太郎", "見本太郎会計管理者", "見本太郎予算",
    "見本商店(見本太郎)", "MI HON", "MIH TA RO", "見本太郎 講師1", "見本太郎(職員A)", "見本太郎委員1",
    "見本太郎を受給している", "見本大学 Taro Mihon", "Taro Mihon(見本大学)",
    "個人A(Taro Mihon)", "見本大学 見本﨑太郎", "見本大学 林 一", "職員A(林)", "見本大学 ミホンタロウサンプル",
    "見本大学 見の見太郎", "見本大学大学院工学研究科見本太郎", "見本協会専務理事見本太郎",
    "一般社団法人見本会理事見本太郎", "株式会社見本、見本太郎", "株式会社見本/見本太郎", "会社員見本太郎",
    "見本太郎大学生", "国連職員見本太郎", "マリ", "Taro Mihon, Sample University", "ミホンタロウ社員",
    "Taro Mihon (Sample Institute)", "見本太郎、見本花子共同企業体", "東京都見本阿部",
    "見本太郎技術事務所", "見本太郎謝金", "見本・作例協議会", "見本・作例・試作グループ", "見本林業共同事業体", "㈱作例社、見本設計共同提案体",
    "木村太郎事務所", "木村事務所", "見本 太郎 研究グループ", "見太郎・見本協会共同企業体", "Taro Mihon グループ",
    "見本大学 MIHON TARO", "見本大学(MIHON)", "見本太郎・見本大学", "見本太郎-見本大学", "見本太郎&見本協会",
    "Taro Mihon - Sample University", "LI MIN 講師", "個人事業主 MI HON", "見本太郎建築研究所",
    "見本太郎税務センター", "見本太郎による講演会運営業務", "見本﨑太郎・見本協会共同企業体", "見本大学 見本太郎班",
    "株式会社見本部長見本太郎", "見本太郎建築設計事務所・見本計画設計共同体", "TARO MIHON & ASSOCIATES", "HANAKO CONSULTANT",
    "見本総合事務所", "見本サービス", "見本林業", "見本農場", "見本ドッグスクール", "見本警察犬訓練所",
    "見本大学大学院見本研究科見本研究室", "Office Mihon（個人事業主）", "見本電設商会", "見本動物病院", "研究所・見本太郎風景計画・見本共同体",
])  # fmt: skip
def test_names_that_may_be_a_person_are_withheld(name):
    assert not payee_names.is_shown(name)


def _exp(n: int, label: str, *, recipient: str | None = None, block: str = "A",
         payee_label: bool = False) -> list[str]:
    s = f"<{BASE}/id/budget/2025/1/{n}>"
    out = [
        f'{s} {TYPE} {_b("Expenditure")} {RS} .',
        f'{s} {LABEL} "{label}"@ja {RS} .',
        f'{s} {_b("project")} <{BASE}/id/budget/2025/1> {RS} .',
        f'{s} {_b("inBlock")} <{BASE}/id/budget/2025/1/block/{block}> {RS} .',
        f'{s} {_c("amount_jpy")} "100"^^<http://www.w3.org/2001/XMLSchema#integer> {RS} .',
    ]
    if recipient:
        out.append(f'{s} {_b("recipient")} <{BASE}/id/org/{recipient}> {RS} .')
    if payee_label:
        out.append(f'{s} {_b("payeeLabel")} "{label}"@ja {RS} .')
    return out


def _block(block: str, label: str) -> list[str]:
    s = f"<{BASE}/id/budget/2025/1/block/{block}>"
    return [
        f'{s} {TYPE} {_b("ExpenditureBlock")} {RS} .',
        f'{s} {_b("project")} <{BASE}/id/budget/2025/1> {RS} .',
        f'{s} {LABEL} "{label}"@ja {RS} .',
    ]


def _org(number: str, label: str) -> list[str]:
    s = f"<{BASE}/id/org/{number}>"
    return [f'{s} {TYPE} <{BASE}/def/org#Organization> {ORGS} .', f'{s} {LABEL} "{label}"@ja {ORGS} .']


def _run(tmp_path, *groups: list[str]) -> tuple[str, payee_names.WithholdReport]:
    path = tmp_path / "kg.nq"
    path.write_text("\n".join(line for g in groups for line in g) + "\n", encoding="utf-8",
                    newline="\n")
    report = payee_names.withhold(path)
    return path.read_text(encoding="utf-8"), report


def test_the_withheld_values_are_handed_back_only_when_asked(tmp_path):
    """版づくりが、所有者の読む一覧を作るために使う。伏せた名前と、名前を消した説明の、元の文字列。"""
    role = f'<{BASE}/id/budget/2025/1/1> {_b("role")} "見本太郎による調査"^^<{BASE}/s> {RS} .'
    path = tmp_path / "kg.nq"
    lines = [*_exp(1, "見本太郎"), role, *_exp(2, "株式会社見本")]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    found = {"前からある値"}
    payee_names.withhold(path, withheld=found)
    assert found == {"前からある値", "見本太郎", "見本太郎による調査"}


def test_every_place_that_carries_the_name_is_replaced(tmp_path):
    """表示名、支払先名、ブロック名、役割と流れの説明の中の名前。金額は残る。"""
    s = f"<{BASE}/id/budget/2025/1/1>"
    out, report = _run(
        tmp_path,
        _exp(1, "見本　太郎", payee_label=True),
        _block("A", "見本太郎"),
        [f'{s} {_b("role")} "見本 太郎による講演" {RS} .'],
        [f'<{BASE}/id/budget/2025/1/block/A> {_b("flowNote")} "見本太郎へ支払い" {RS} .'],
    )
    assert "太郎" not in out
    assert out.count(WITHHELD) == 5
    assert "による講演" in out
    assert '"100"' in out
    assert report.expenditures == 1
    assert report.blocks == 1


def test_a_name_in_a_description_is_found_across_width_and_spaces(tmp_path):
    s = f"<{BASE}/id/budget/2025/1/1>"
    out, _ = _run(
        tmp_path,
        _exp(1, "Ｔａｒｏ　Ｍｉｈｏｎ"),
        [f'{s} {_b("role")} "講師 Taro Ｍｉｈｏｎ による講演" {RS} .'],
    )
    assert f"講師 {WITHHELD} による講演" in out


def test_a_name_with_a_corporate_number_uses_the_registered_name(tmp_path):
    """法人番号のある行は、法人の名前を出す。個人名が添えてあれば、登録名に替える。"""
    out, _ = _run(
        tmp_path,
        _exp(1, "見本商店　見本太郎", recipient="1"),
        _exp(2, "見本商店", recipient="1"),
        _block("A", "見本商店"),
        _org("1", "有限会社見本商店"),
    )
    assert "太郎" not in out
    assert WITHHELD not in out
    assert '"見本商店"@ja' in out


def test_a_personal_name_beside_a_registered_company_is_removed_from_descriptions(tmp_path):
    s = f"<{BASE}/id/budget/2025/1/1>"
    out, _ = _run(
        tmp_path,
        _exp(1, "見本商店 作例太郎", recipient="1"),
        _block("A", "作例太郎による講演業務"),
        [f'{s} {_b("role")} "見本商店の作例太郎による講演" {RS} .'],
        _org("1", "有限会社見本商店"),
    )
    assert "太郎" not in out
    assert "見本商店の" in out


def test_a_withheld_abbreviation_does_not_withhold_the_organization_that_contains_it(tmp_path):
    out, _ = _run(
        tmp_path,
        _exp(1, "MHN"),
        _exp(2, "国際見本機関（MHN）"),
        _exp(3, "Mihon"),
        _block("A", "Mihon委託"),
    )
    assert "国際見本機関（MHN）" in out
    assert "Mihon" not in out


def test_the_name_in_an_unresolved_node_and_its_iri_is_replaced(tmp_path):
    from urllib.parse import quote

    node = f"<{BASE}/id/budget/2025/1/1/unresolved/{quote('見本太郎', safe='')}>"
    e = f"<{BASE}/id/budget/2025/1/1>"
    out, _ = _run(
        tmp_path,
        _exp(1, "見本太郎"),
        [
            f'{node} {TYPE} {_c("UnresolvedReference")} {RS} .',
            f'{node} {_c("unresolved_text")} "見本太郎"@ja {RS} .',
            f'{node} {_c("unresolved_key")} "見本太郎" {RS} .',
            f'{node} {_c("unresolvedFor")} {e} {RS} .',
        ],
    )
    assert "太郎" not in out
    assert quote("見本太郎", safe="") not in out
    assert quote(WITHHELD, safe="") in out


def test_a_descriptive_block_name_is_kept_unless_it_names_a_withheld_payee(tmp_path):
    out, _ = _run(
        tmp_path,
        _block("A", "見本地区における調査研究の委託業務"),
        _exp(1, "見本太郎", block="B"),
        _block("B", "見本太郎による調査業務"),
    )
    assert "見本地区における調査研究の委託業務" in out
    assert "太郎" not in out


def test_a_block_named_after_the_project_is_kept(tmp_path):
    project = f"<{BASE}/id/budget/2025/1>"
    out, _ = _run(
        tmp_path,
        [
            f'{project} {TYPE} {_b("BudgetProject")} {RS} .',
            f'{project} {LABEL} "国際見本市の振興"@ja {RS} .',
        ],
        _block("A", "国際見本市"),
    )
    assert out.count("国際見本市") == 2


def test_other_graphs_are_not_touched_and_the_result_is_stable(tmp_path):
    law = f'<{BASE}/id/law/1> {LABEL} "見本太郎"@ja <{BASE}/graph/egov-law/2026-08-25> .'
    out, _ = _run(tmp_path, [law], _exp(1, "見本太郎"), _block("A", "見本太郎"))
    assert law in out
    path = tmp_path / "kg.nq"
    assert payee_names.count_exposed(path) == 0
    again = payee_names.withhold(path)
    assert path.read_text(encoding="utf-8") == out
    assert again.changed_lines == 0


def test_count_exposed_finds_a_file_that_was_not_processed(tmp_path):
    path = tmp_path / "kg.nq"
    path.write_text("\n".join(_exp(1, "見本太郎")) + "\n", encoding="utf-8")
    assert payee_names.count_exposed(path) > 0


def test_a_name_can_be_withheld_on_request(tmp_path, monkeypatch):
    path = tmp_path / "kg.nq"
    path.write_text("\n".join(_exp(1, "見本協会ほか３名")) + "\n", encoding="utf-8")
    assert payee_names.count_exposed(path) == 0
    (tmp_path / "names.txt").write_text("見本 協会\n\n", encoding="utf-8-sig")
    monkeypatch.setenv("JGKG_WITHHELD_NAMES_FILE", str(tmp_path / "names.txt"))
    assert payee_names.count_exposed(path) > 0  # 次の版で戻っても、公開前に止まる
    payee_names.withhold(path)
    assert "見本協会" not in path.read_text(encoding="utf-8")
    # 支払先でなくても、説明文とブロック名から外す
    s = f"<{BASE}/id/budget/2025/1/1>"
    lines = [*_exp(1, "作例組合"), *_block("A", "見本協会の講演業務")]
    lines.append(f'{s} {_b("role")} "見本協会との調整" {RS} .')
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    payee_names.withhold(path)
    assert "見本協会" not in path.read_text(encoding="utf-8")
    monkeypatch.setenv("JGKG_WITHHELD_NAMES_FILE", str(tmp_path / "none.txt"))
    with pytest.raises(FileNotFoundError):
        payee_names.withhold(path)


@pytest.mark.parametrize(("payee", "text"), [
    ("見本大学　見本太郎", "見本太郎による講演"),
    ("見本太郎氏", "見本太郎による講演"),
    ("見本太郎、見本花太郎", "見本花太郎への謝金"),
    ("ﾐﾎﾝ ﾀﾛｳﾀﾞ太郎", "ﾐﾎﾝ ﾀﾛｳﾀﾞ太郎の講演"),
    ("Taro Mihon太郎", "TARO MIHON太郎の講演"),
    ("見本大学 見﨑太郎", "見﨑太郎による講演"),
    ("見 太郎", "講師 見太郎 への謝金"),
])  # fmt: skip
def test_the_personal_part_of_a_withheld_payee_is_removed_from_descriptions(tmp_path, payee, text):
    s = f"<{BASE}/id/budget/2025/1/1>"
    block = f"<{BASE}/id/budget/2025/1/block/A>"
    out, _ = _run(
        tmp_path,
        _exp(1, payee),
        _block("A", text),
        [f'{s} {_b("role")} "{text}" {RS} .', f'{block} {_b("flowNote")} "{text}" {RS} .'],
    )
    assert "太郎" not in out


def test_two_word_latin_names_are_found_in_either_order(tmp_path):
    s = f"<{BASE}/id/budget/2025/1/1>"
    out, _ = _run(
        tmp_path, _exp(1, "Taro Mihon"), [f'{s} {_b("role")} "Lecture by MIHON Taro" {RS} .']
    )
    assert "mihon" not in out.lower()


def test_lines_that_become_equal_are_written_once_and_tabs_are_read(tmp_path):
    block = f"<{BASE}/id/budget/2025/1/block/A>"
    out, _ = _run(
        tmp_path,
        _exp(1, "見本太郎"),
        _exp(2, "見本花子"),
        _block("A", "見本協会"),
        [
            f'{block} {_b("flowNote")} "見本太郎へ\t支払い\\n" {RS} .',
            f'{block} {_b("flowNote")} "見本花子へ\t支払い\\n" {RS} .',
        ],
    )
    assert out.count("flowNote") == 1


def test_a_line_that_cannot_be_read_stops_the_check(tmp_path):
    path = tmp_path / "kg.nq"
    path.write_text(f'<{BASE}/x> {LABEL} "見本太郎" {RS}.\n', encoding="utf-8")
    with pytest.raises(ValueError, match="読めない行"):
        payee_names.count_exposed(path)


def test_the_command_writes_a_new_file_and_prints_no_name(tmp_path):
    src, dst = tmp_path / "in.nq", tmp_path / "out.nq"
    src.write_text("\n".join(_exp(1, "見本太郎")) + "\n", encoding="utf-8")
    done = subprocess.run(
        [sys.executable, "-m", "jgkg.payee_names", str(src), str(dst)],
        capture_output=True, text=True, encoding="utf-8", env=_env(), check=True,
    )
    assert "太郎" not in dst.read_text(encoding="utf-8")
    assert "太郎" in src.read_text(encoding="utf-8")
    assert "太郎" not in done.stdout + done.stderr


def _env() -> dict[str, str]:
    import os

    return {**os.environ, "PYTHONUTF8": "1", "PYTHONPATH": "src"}


# --- 読んで確かめた呼び名(裁定B138) ---------------------------------------------


REVIEWED = ["年金受給者", "都道府県（市町村国保分）", "利水者等", "札幌開発建設部", "業務経費"]


@pytest.mark.parametrize("name", REVIEWED)
def test_a_reviewed_name_is_shown(name: str) -> None:
    assert is_shown(name)


@pytest.mark.parametrize("name", REVIEWED)
@pytest.mark.parametrize("form", ["{p}{n}", "{p} {n}", "{n}{p}", "{n} {p}", "{n}（{p}）", "{p}（{n}）", "{n}・{p}"])
def test_a_person_beside_a_reviewed_name_stays_withheld(name: str, form: str) -> None:
    """一覧は全体の一致だけに使う。氏名が添えられた表記を、一覧が通してはならない。"""
    assert not is_shown(form.format(n=name, p="見本太郎"))


def test_the_reviewed_list_holds_only_what_the_rules_withhold(monkeypatch: pytest.MonkeyPatch) -> None:
    lines = payee_names.REVIEWED_NAMES_FILE.read_text(encoding="utf-8").splitlines()
    names = [x for x in lines if x and not x.startswith("#")]
    assert names == sorted(set(names)), "並び順か重複"
    assert all(normalize(x) == x for x in names), "幅や空白をそろえた形で書く"
    monkeypatch.setattr(payee_names, "_REVIEWED", frozenset())
    assert not [x for x in names if is_shown(x)], "規則だけで出る名前は書かない"


def test_a_reviewed_name_does_not_replace_a_registered_name(tmp_path):
    """一覧は、伏せた名前を出すためだけに使う。登録名が出ている支払先を、総称に変えない。"""
    s = f"<{BASE}/id/budget/2025/1/1>"
    out, report = _run(
        tmp_path,
        _exp(1, "札幌開発建設部", recipient="1"),
        [f'{s} {_b("role")} "札幌開発建設部への示達" {RS} .'],
        _org("1", "国土交通省"),
    )
    assert f'{s} {LABEL} "国土交通省"@ja' in out
    assert report.registered_names == 1
    assert "札幌開発建設部への示達" in out


def test_a_reviewed_payee_and_block_are_shown_without_a_corporate_number(tmp_path):
    out, report = _run(tmp_path, _exp(1, "年金受給者", payee_label=True), _block("A", "年金受給者"))
    assert WITHHELD not in out
    assert report.expenditures == report.blocks == 0


# --- 補助金の交付決定(裁定B144) ---

SUBSIDIES = f"<{BASE}/graph/subsidy-awards/2027-01-02>"


def test_a_name_to_remove_is_removed_from_the_names_of_subsidies_too(tmp_path, monkeypatch):
    requested = tmp_path / "names.txt"
    requested.write_text("見本太郎\n", encoding="utf-8")
    monkeypatch.setenv("JGKG_WITHHELD_NAMES_FILE", str(requested))
    program = f"<{BASE}/id/subsidy-program/1/x>"
    lines = [
        f'{program} {LABEL} "見本太郎記念館補助金"@ja {SUBSIDIES} .',
        f'<{BASE}/id/subsidy-program/1/y> {LABEL} "作例補助金"@ja {SUBSIDIES} .',
        f'<{BASE}/id/subsidy-award/1> {_b("awardAmount")} "100"^^<http://www.w3.org/2001/XMLSchema#integer> {SUBSIDIES} .',
    ]
    path = tmp_path / "kg.nq"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    assert payee_names.count_exposed(path) == 1
    record: set[str] = set()
    payee_names.withhold(path, withheld=record)
    assert record == {"見本太郎記念館補助金"}
    after = path.read_text(encoding="utf-8").splitlines()
    assert after == [f'{program} {LABEL} "{WITHHELD}"@ja {SUBSIDIES} .', *lines[1:]]
    assert payee_names.count_exposed(path) == 0


def test_towns_of_subsidy_receivers_do_not_change_what_is_shown(tmp_path):
    """交付先の法人が増えても、国の事業の支払先の名前の判定は変わらない。"""
    receiver, payment = f"<{BASE}/id/org/9>", f"<{BASE}/id/budget/2025/1/1>"
    city = f"<{BASE}/def/org#cityName>"
    lines = [
        f"{payment} {TYPE} <{BASE}/def/budget#Expenditure> {RS} .",
        f'{payment} {LABEL} "架空村"@ja {RS} .',
    ]
    extra = [f'{receiver} {LABEL} "株式会社作例"@ja {ORGS} .', f'{receiver} {city} "架空村"@ja {ORGS} .']
    plans = []
    for n, rows in enumerate((lines, lines + extra)):
        path = tmp_path / f"{n}.nq"
        path.write_text("\n".join(rows) + "\n", encoding="utf-8", newline="\n")
        plans.append(payee_names._plan(path).labels)
    assert plans[0] == plans[1] == {payment: WITHHELD}
