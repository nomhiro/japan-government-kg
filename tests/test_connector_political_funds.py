"""政治資金収支報告書の取得の検査。ネットワークには出ない。団体名は作り物。"""
import datetime
import json

import httpx
import pytest

from jgkg import lake
from jgkg.connectors import political_funds as mod
from jgkg.sources import get_source

DAY = datetime.date(2026, 1, 2)
PAGE = """<html><meta charset="utf-8"><a href="/top.html">総務省</a>
<a href="../contents/SD20240229/01.pdf">架空の会</a><a href="../contents/SD20240229/02.pdf">架空の会(二)</a>
<a href="../contents/SD20240229/01.pdf">架空の会</a></html>""".encode()
PDF = b"%PDF-1.4 "


@pytest.fixture(autouse=True)
def _lake(tmp_path, monkeypatch):
    monkeypatch.setenv("JGKG_LAKE_DIR", str(tmp_path))
    lake.get_settings.cache_clear()
    yield
    lake.get_settings.cache_clear()


def _client(pages: dict, seen: list | None = None) -> httpx.Client:
    def answer(request: httpx.Request) -> httpx.Response:
        name = request.url.path.rsplit("/", 1)[-1]
        if seen is not None:
            seen.append(name)
        return httpx.Response(200, content=pages[name]) if name in pages else httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(answer))


GOOD = {"SD20240229.html": PAGE, "01.pdf": PDF + b"1", "02.pdf": PDF + b"2"}


def _names() -> list[str]:
    return sorted(s.path.name for s in lake.list_snapshots(mod.SOURCE_ID))


def test_the_page_and_every_report_on_it_are_kept():
    results = mod.fetch_report("SD20240229", DAY, client=_client(GOOD), interval=0)
    assert _names() == ["SD20240229.html", "SD20240229_01.pdf", "SD20240229_02.pdf"]
    assert len(results) == 3
    # 団体名はページにしか無いので、ページを取ったままの形で残す。
    assert lake.load(mod.SOURCE_ID, DAY, "SD20240229.html") == PAGE


def test_the_record_says_where_each_file_came_from(tmp_path):
    mod.fetch_report("SD20240229", DAY, client=_client(GOOD), interval=0)
    meta = json.loads((tmp_path / mod.SOURCE_ID / "2026-01-02/SD20240229_02.pdf.meta.json").read_text(encoding="utf-8"))
    assert meta["url"] == "https://www.soumu.go.jp/senkyo/seiji_s/seijishikin/contents/SD20240229/02.pdf"


def test_a_second_run_continues_where_the_first_stopped():
    partial = {k: v for k, v in GOOD.items() if k != "02.pdf"}
    with pytest.raises(httpx.HTTPStatusError):
        mod.fetch_report("SD20240229", DAY, client=_client(partial), interval=0)
    seen: list = []
    mod.fetch_report("SD20240229", DAY, client=_client(GOOD, seen), interval=0)
    assert seen == ["02.pdf"]


def test_a_web_page_in_place_of_a_pdf_is_not_kept():
    with pytest.raises(mod.UnexpectedResponseError):
        mod.fetch_report("SD20240229", DAY, client=_client(GOOD | {"01.pdf": b"<html>"}), interval=0)
    assert _names() == ["SD20240229.html"]


@pytest.mark.parametrize(
    "page",
    [
        b"<html>no reports</html>",
        PAGE.replace(b"02.pdf", b"02.xlsx"),
        PAGE.replace(b"SD20240229/02", b"SA20240229/02"),
    ],
)
def test_a_page_of_an_unknown_shape_is_not_kept(page):
    """形が変わったときに、一部だけを取って「全部取った」と言わない。"""
    with pytest.raises(mod.UnexpectedResponseError):
        mod.fetch_report("SD20240229", DAY, client=_client(GOOD | {"SD20240229.html": page}), interval=0)
    assert _names() == []


@pytest.mark.parametrize("report", ["SK20230929", "SS20241129", "../x", "SD2024"])
def test_only_the_reports_we_may_take_are_requested(report):
    """SK(政党交付金使途等報告書)は、個別法令の制約があると総務省が書いている。"""
    seen: list = []
    with pytest.raises(ValueError):
        mod.fetch_report(report, DAY, client=_client(GOOD, seen), interval=0)
    assert seen == []


def test_requests_are_spaced_out(monkeypatch):
    waits: list = []
    monkeypatch.setattr(mod.time, "sleep", waits.append)
    mod.fetch_report("SD20240229", DAY, client=_client(GOOD))
    assert waits == [mod.FILE_INTERVAL_SECONDS] * 3
    assert mod.FILE_INTERVAL_SECONDS >= 2


def test_the_source_is_registered():
    assert get_source(mod.SOURCE_ID).id == mod.SOURCE_ID
