"""府省が公表する「補助金等の交付決定」の資料を探して、取る(裁定B144)。

根拠は「予算執行等に係る情報の公表等に関する指針」。置き場所と書き方は府省ごとに違うので、
一覧ページ、対象の範囲、リンクの選び方を `OFFICES` の表で持つ。

- 対象は `FIRST_YEAR` から後の年度。
- 同じ名前で中身の違うファイルがある(農林水産省)ので、URLで区別する。
- 文字の無いリンクは使わない。総務省のページには、差し替える前の古い版が残っている。
  ただし国土交通省は、見出しの下に文字の無いリンクだけを置くことがある(`untitled`)。
- 自動の取得を断る府省(経済産業省、外務省、法務省、防衛省)は載せない。断りを避ける工夫もしない。
"""
import datetime
import re
import time
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urljoin

import httpx

SOURCE_ID = "subsidy-awards"
HEADERS = {"User-Agent": "JGKG public-data collector"}
PAUSE_SECONDS = 1.0
FIRST_YEAR = 2025
MAX_BYTES = 30_000_000  # 2026年12月の最大は1.1MB

_YEAR = re.compile(r"令和(元|\d{1,2})年度")
_PERIOD = re.compile(r"上半期|下半期|第[1-4]四半期")
_QUARTERS = ("第1四半期", "第2四半期", "第3四半期", "第4四半期")


@dataclass(frozen=True)
class Office:
    """1つの府省の公表ページ。正規表現は、NFKCにして空白を除いた文字に当てる。"""

    key: str
    ministry: str  # 府省名簿の名前
    page: str  # `{wareki}` があれば、年度ごとのページのURLの形
    year_pages: bool = False  # `page` から、年度の名前の付いたリンクをたどる
    start: str = ""  # この文字が出た後のリンクだけを見る
    end: str = ""  # この文字が出たら、見るのをやめる
    link: str = r"."  # リンクの文字
    skip: str = ""  # リンクの直前の文字
    untitled: bool = False  # 文字の無いリンクも使う
    quarters_in_order: bool = False  # 年度の後に、四半期の順でリンクが並ぶ
    other_ministry: tuple[str, str] = ("", "")  # (リンクの文字, その時の府省の名前)


OFFICES = (
    Office(
        "cao", "内閣府", "https://www.cao.go.jp/yosan/koukai.html",
        start="補助金等の交付決定に係る情報の公表", link=r"年度(上|下)半期内閣(官房|本府).*CSV",
        other_ministry=("内閣官房", "内閣官房"),
    ),
    Office(
        "soumu", "総務省", "https://www.soumu.go.jp/menu_yosan/shikkou.html",
        start="^補助金等交付決定$", end="委託調査費", link="EXCEL", quarters_in_order=True,
    ),
    Office(
        "mof", "財務省",
        "https://www.mof.go.jp/about_mof/mof_budget/release/kouhukettei/index.html", link="半期",
    ),
    Office(
        "mext", "文部科学省", "https://www.mext.go.jp/a_menu/kouritsu/detail/1310157.htm",
        year_pages=True, link="補助金等の交付決定に係る情報",
    ),
    Office(
        "mhlw", "厚生労働省", "https://www.mhlw.go.jp/wp/yosan/yosankansi/kaiji.html",
        year_pages=True, start="補助金の交付決定状況", end="委託調査費", link="四半期",
    ),
    Office(
        # 年度のページへのリンクが、どこにも無い
        "maff", "農林水産省", "https://www.maff.go.jp/j/aid/kohu_kettei/kouhu_r{wareki:02d}.html",
        skip=r"\(参考\)本省分全体$", link="EXCEL",
    ),
    Office(
        "mlit", "国土交通省", "https://www.mlit.go.jp/page/kanbo05_hy_001768-1_00010.html",
        year_pages=True, start="補助金等に関する情報開示", untitled=True,
    ),
    Office(
        "env", "環境省", "https://www.env.go.jp/kanbo/chotatsu/REPOS_0709/index.html",
        link="補助金等の交付決定に係る情報の公表",
    ),
    Office(
        "fsa", "金融庁", "https://www.fsa.go.jp/common/budget/kourituka/15.html",
        link="補助金等の支出状況の公表について",
    ),
    Office(
        "cfa", "こども家庭庁", "https://www.cfa.go.jp/policies/budget/execution-disclosure",
        year_pages=True, start="補助金等の交付決定状況", end="庁費", link="半期",
    ),
)


@dataclass(frozen=True)
class Listed:
    """一覧ページにあった資料1つ。"""

    office: str
    ministry: str
    fiscal_year: int
    period: str  # 「上半期」「第1四半期」など。ページに書いていなければ空
    title: str  # リンクの文字をそのまま(空白だけを詰める)
    url: str


class PageChanged(Exception):
    """一覧ページの形が変わり、資料を選べない。文には府省の略号と理由だけを入れる。"""


def plain(text: str) -> str:
    """比べるための形。NFKCにして、空白を除く。"""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


class _Flow(HTMLParser):
    """ページの文字とリンクを、出てくる順に並べる。"""

    BREAKS = frozenset(["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "tr", "td", "th", "dt", "dd", "div", "br", "section", "ul", "table"])

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[tuple[str, str]] = []  # (文字, リンク先)。リンクでなければ、リンク先は空
        self._text: list[str] = []
        self._href: str | None = None
        self._skip = 0

    def _flush(self, href: str = "") -> None:
        text = " ".join("".join(self._text).split())
        self._text = []
        if text or href:
            self.items.append((text, href))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "a" and (href := dict(attrs).get("href")):
            if self._href is not None:  # 閉じていないリンク
                self._flush(self._href)
            self._flush()
            self._href = href
        elif tag in self.BREAKS and self._href is None:
            self._flush()

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag == "a" and self._href is not None:
            self._flush(self._href)
            self._href = None
        elif tag in self.BREAKS and self._href is None:
            self._flush()

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self._text.append(data)


def flow(body: bytes, charset: str | None = None) -> list[tuple[str, str]]:
    for name in (charset, "utf-8", "cp932"):
        try:
            text = body.decode(name) if name else None
        except (UnicodeDecodeError, LookupError):
            continue
        if text is not None:
            break
    else:
        text = body.decode("utf-8", "replace")
    parser = _Flow()
    parser.feed(text)
    parser.close()
    parser._flush()
    return parser.items


def _year(text: str) -> int | None:
    """「令和7年度」を2025にする。1つの文字に2つあれば、先の方。"""
    found = _YEAR.search(plain(text))
    return 2018 + (1 if found[1] == "元" else int(found[1])) if found else None


def year_links(items: list[tuple[str, str]], page: str) -> dict[int, str]:
    """年度の名前の付いた、年度ごとのページ。同じ年度が2つあれば先の方。"""
    found: dict[int, str] = {}
    for text, href in items:
        year = _year(text) if href else None
        if year and year >= FIRST_YEAR and not re.search(r"\.(pdf|xlsx?|csv)$", href, re.IGNORECASE):
            found.setdefault(year, urljoin(page, href))
    return found


def listed_on(
    office: Office, items: list[tuple[str, str]], page: str, year: int | None
) -> Iterator[Listed]:
    """ページの中の、対象の資料。`year` は、年度ごとのページならその年度。"""
    started, before, order = not office.start, "", 0
    heading = year  # 直前に出た年度。1ページに全部の年度が並ぶ府省で使う
    for text, href in items:
        shape = plain(text)
        if office.start and re.search(office.start, shape):
            started = True
        elif started and office.end and re.search(office.end, shape):
            return
        if not href:
            if year is None and (_YEAR.search(shape) or "平成" in shape):
                heading, order = _year(shape), 0
            before = shape
            continue
        if not started or not re.search(r"\.(xlsx?|csv)$", href, re.IGNORECASE):
            continue
        if not (re.search(office.link, shape) if shape else office.untitled):
            continue
        if (office.skip and re.search(office.skip, before)) or ("平成" in shape and not _YEAR.search(shape)):
            continue
        found = _PERIOD.search(shape)
        period = found[0] if found else ""
        if office.quarters_in_order:
            period = _QUARTERS[order] if order < len(_QUARTERS) else ""
            order += 1
        of_year = _year(shape) or heading
        if of_year is None or of_year < FIRST_YEAR:
            continue
        other, name = office.other_ministry
        yield Listed(
            office.key, name if other and other in shape else office.ministry,
            of_year, period, text, urljoin(page, href),
        )


class Reader:
    """1つの府省のサイトを読む。間を空け、断られたらそのまま上げる。"""

    def __init__(self, client: httpx.Client):
        self.client, self._waited = client, True

    def get(self, url: str) -> httpx.Response:
        if not self._waited:
            time.sleep(PAUSE_SECONDS)
        self._waited = False
        response = self.client.get(url, headers=HEADERS)
        response.raise_for_status()
        if len(response.content) > MAX_BYTES:
            raise PageChanged("too big")
        return response

    def _items(self, url: str) -> tuple[list[tuple[str, str]], str]:
        response = self.get(url)
        return flow(response.content, response.charset_encoding), str(response.url)

    def find(self, office: Office, today: datetime.date) -> list[Listed]:
        """公表されている資料の一覧。1つも無ければ PageChanged。"""
        found: list[Listed] = []
        if "{wareki" in office.page:
            for year in range(FIRST_YEAR, _fiscal_year(today) + 1):
                try:
                    items, page = self._items(office.page.format(wareki=year - 2018))
                except httpx.HTTPStatusError as exc:
                    # 今の年度の最初の公表は11月ごろ。それまでページが無い
                    if year == _fiscal_year(today) and exc.response.status_code in (403, 404):
                        continue
                    raise
                found += listed_on(office, items, page, year)
        else:
            items, page = self._items(office.page)
            if office.year_pages:
                years = year_links(items, page)
                if FIRST_YEAR not in years:
                    raise PageChanged("no year page")
                for year, url in sorted(years.items()):
                    items, page = self._items(url)
                    found += listed_on(office, items, page, year)
            else:
                found += listed_on(office, items, page, None)
        found = list({item.url: item for item in found}.values())
        if not any(item.fiscal_year == FIRST_YEAR for item in found):
            raise PageChanged("no files")
        return found


def _fiscal_year(day: datetime.date) -> int:
    return day.year - (day.month < 4)
