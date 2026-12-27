"""政治資金収支報告書(総務大臣届出分)の取得。取ったままの形でレイクに置くだけで、中身は読まない。

    uv run python -m jgkg.connectors.political_funds SD20240229 SA20240229

総務省のサイトでの掲載は、公表から3年で終わる。待つと取れなくなるので、原本だけを
先に残す(裁定B134)。KGには入れない。寄附をした個人の氏名・住所・職業が載っている。

引数は、一覧ページの名前である。`SD` は解散分、`SA` は追加分。

- `SS`(定期公表)は、一覧の形が違うので、まだ受け取らない。
- `SK` は「政党交付金使途等報告書」で、別の資料である。個別法令による利用の制約があると
  総務省が書いているので、受け取らない。

途中で止まったら、同じ `--fetched-on` で流し直す。取り終えたファイルは取り直さない。
"""
import argparse
import datetime
import re
import sys
import time

import httpx

from jgkg.connectors.base import FetchResult, fetch_to_lake

SOURCE_ID = "political-funds-reports"
BASE_URL = "https://www.soumu.go.jp/senkyo/seiji_s/seijishikin"
REPORT = re.compile(r"S[DA]\d{8}")
TIMEOUT = httpx.Timeout(120.0, connect=30.0)
FILE_INTERVAL_SECONDS = 3.0


class UnexpectedResponseError(ValueError):
    """HTTP 200だが、期待した形ではない。"""


def pdf_names(report: str, page: bytes) -> list[str]:
    """一覧ページが挙げるPDFの名前。

    掲載が終わると取り直せないので、取り漏れを黙って通さない。知らない形のリンクか、
    数の合わない `.pdf` か、続きのページらしいものがあれば止まる。
    """
    names = []
    for link in re.findall(rb'href="([^"]*contents/[^"]*)"', page):
        found = re.fullmatch(rf"\.\./contents/{report}/([0-9A-Za-z_-]+\.pdf)", link.decode("ascii", "replace"))
        if not found:
            raise UnexpectedResponseError(f"{report} の一覧に、知らない形のリンクがある: {link!r}")
        names.append(found[1])
    if len(re.findall(rb"\.pdf\b", page, re.IGNORECASE)) != len(names) or re.search(rb"S[A-Z]\d{8}_?\d*\.html", page):
        raise UnexpectedResponseError(f"{report} の一覧に、拾えていないリンクがある")
    if not names:
        raise UnexpectedResponseError(f"{report} の一覧に、PDFへのリンクが無い")
    return list(dict.fromkeys(names))


def fetch_report(
    report: str,
    fetched_on: datetime.date,
    client: httpx.Client | None = None,
    interval: float = FILE_INTERVAL_SECONDS,
) -> tuple[list[FetchResult], list[str]]:
    """一覧ページ1つと、そこに載っているPDFを全部、1本ずつ間隔を空けて取る。

    返すのは、取れた物と、取れなかったPDFの名前。無いPDF(404)とPDFでない応答は飛ばして
    続ける。相手の不調(429、5xx、接続の失敗)では、続けずに例外で止まる。
    """
    if not REPORT.fullmatch(report):
        raise ValueError(f"受け取らない名前: {report!r}(SDかSAに、公表日の8桁)")
    owns_client = client is None
    c = client or httpx.Client(timeout=TIMEOUT, follow_redirects=True)

    def get(url: str) -> bytes:
        time.sleep(interval)
        resp = c.get(url)
        resp.raise_for_status()
        return resp.content

    def get_page() -> bytes:
        page = get(page_url)
        pdf_names(report, page)  # 形を確かめてから残す
        return page

    def get_pdf(url: str) -> bytes:
        body = get(url)
        if not body.startswith(b"%PDF-"):
            raise UnexpectedResponseError(f"PDFではない応答: {url}")
        return body

    page_url = f"{BASE_URL}/reports/{report}.html"
    try:
        missing = []
        results = [fetch_to_lake(SOURCE_ID, fetched_on, f"{report}.html", get_page, url=page_url)]
        for name in pdf_names(report, results[0].snapshot.path.read_bytes()):
            url = f"{BASE_URL}/contents/{report}/{name}"
            try:
                results.append(
                    fetch_to_lake(SOURCE_ID, fetched_on, f"{report}_{name}", lambda url=url: get_pdf(url), url=url)
                )
            except UnexpectedResponseError:
                missing.append(name)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code not in (404, 410):
                    raise
                missing.append(name)
        return results, missing
    finally:
        if owns_client:
            c.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("report", nargs="+")
    ap.add_argument("--fetched-on", type=datetime.date.fromisoformat, default=None)
    args = ap.parse_args(argv)
    fetched_on = args.fetched_on or datetime.date.today()  # noqa: DTZ011
    again = f"python -m jgkg.connectors.political_funds {' '.join(args.report)} --fetched-on {fetched_on}"
    incomplete = False
    for report in args.report:
        try:
            results, missing = fetch_report(report, fetched_on)
        except httpx.HTTPError as exc:
            print(f"{report}: stopped ({exc}). To go on: {again}", file=sys.stderr)
            return 1
        if missing:
            incomplete = True
            print(f"{report}: missing {', '.join(missing)}. To retry: {again}", file=sys.stderr)
        size = sum(r.snapshot.byte_size for r in results)
        skipped = sum(r.skipped for r in results)
        print(f"{report}: PDF {sum(r.snapshot.path.suffix == '.pdf' for r in results)}, {size / 1e6:.1f} MB, already had {skipped}", flush=True)
    return 1 if incomplete else 0


if __name__ == "__main__":
    raise SystemExit(main())
