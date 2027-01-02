"""国税庁 法人番号公表サイト 全件データのコネクタ。

全件データのURLには、毎月変わる番号(selDlFileNo)が入る。URLを渡さなければ、公式の
ダウンロードページから今月の番号を引く。特定のURLから取りたいときだけ、.env の
JGKG_HOUJIN_BANGOU_URL に設定する。
"""
import datetime
import re

import httpx

from jgkg import lake
from jgkg.connectors.base import FetchResult, fetch_to_lake

SOURCE_ID = "houjin-bangou"
# 配布物はzip(中身: CSV + PGP署名 .asc)。**取得したバイト列をそのまま保存する**
# (sha256 が配布物と一致し、出典として追跡できる)。読む側は parse_source が解く
FILENAME = "zenken.zip"
PAGE_URL = "https://www.houjin-bangou.nta.go.jp/download/zenken/"
# ページは「文字コードと形式」の見出し(h2)ごとに、全国と都道府県の番号を並べる。
# 番号は形式ごとに違う。読む側はUTF-8で読むので、ほかの節の番号を拾ってはならない
SECTION = "CSV形式・Unicode"
TIMEOUT = httpx.Timeout(60.0, read=600.0)  # 全件データは大きいので読み取りを長く取る


class PageChanged(RuntimeError):
    """ダウンロードページの形が変わり、番号を1つに決められない。"""


def find_url(client: httpx.Client) -> str:
    """全国・CSV形式・Unicode の、いまのダウンロードURL。"""
    resp = client.get(PAGE_URL)
    resp.raise_for_status()
    parts = re.split(r"<h2[^>]*>(.*?)</h2>", resp.text, flags=re.DOTALL)
    sections = [
        body
        for title, body in zip(parts[1::2], parts[2::2], strict=True)
        if re.sub(r"<[^>]+>|\s+", "", title) == SECTION
    ]
    numbers = {
        n
        for body in sections
        for whole in re.findall(r"<dt[^>]*>\s*全国\s*</dt>(.*?)(?=<dt|\Z)", body, flags=re.DOTALL)
        for n in re.findall(r"doDownload\((\d+)\)", whole)
    }
    if len(sections) != 1 or len(numbers) != 1:
        raise PageChanged(f"{PAGE_URL} の形が変わった(節{len(sections)}個、番号{len(numbers)}個)")
    return f"{PAGE_URL}index.html?event=download&selDlFileNo={numbers.pop()}"


def fetch(url: str, fetched_on: datetime.date, client: httpx.Client | None = None) -> FetchResult:
    owns_client = client is None
    c = client or httpx.Client(timeout=TIMEOUT, follow_redirects=True)

    def _get() -> bytes:
        resp = c.get(source_url)
        resp.raise_for_status()
        # 番号が古いとHTMLが200で返りうる。原本として保存すると、同じ日に取り直せない
        if not resp.content.startswith(b"PK\x03\x04"):
            raise ValueError(f"zipが返らなかった: {source_url} ({resp.headers.get('content-type')})")
        return resp.content

    try:
        existing = lake.find(SOURCE_ID, fetched_on, FILENAME)
        if existing is not None:
            return FetchResult(snapshot=existing, skipped=True)
        source_url = url or find_url(c)
        return fetch_to_lake(SOURCE_ID, fetched_on, FILENAME, _get, url=source_url)
    finally:
        if owns_client:
            c.close()
