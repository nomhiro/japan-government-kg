import datetime
import io
import zipfile
from pathlib import Path

import httpx
import pytest

from jgkg import lake
from jgkg.connectors import houjin_bangou


@pytest.fixture(autouse=True)
def tmp_lake(tmp_path, monkeypatch):
    monkeypatch.setenv("JGKG_LAKE_DIR", str(tmp_path / "lake"))
    from jgkg.config import get_settings
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def sample_bytes():
    """配布物と同じくzipにする。"""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.write(Path("tests/fixtures/houjin_bangou_sample.csv"), "00_zenkoku_all.csv")
    return out.getvalue()


def _client(payload: bytes) -> httpx.Client:
    def handler(request):
        return httpx.Response(200, content=payload)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_fetch_saves_snapshot_to_lake(sample_bytes):
    day = datetime.date(2026, 8, 1)
    result = houjin_bangou.fetch("https://example.test/zenken.zip", day, client=_client(sample_bytes))

    assert result.skipped is False
    assert result.snapshot.source_id == "houjin-bangou"
    assert lake.load("houjin-bangou", day, houjin_bangou.FILENAME) == sample_bytes


def test_fetch_is_idempotent(sample_bytes):
    """同じ取得日に2度呼んでも例外にならず、2度目はスキップされる。

    冪等性は設計書§11.1の要件。中断からの再開を可能にする。
    """
    day = datetime.date(2026, 8, 1)
    houjin_bangou.fetch("https://example.test/z.zip", day, client=_client(sample_bytes))
    second = houjin_bangou.fetch("https://example.test/z.zip", day, client=_client(sample_bytes))

    assert second.skipped is True
    assert second.snapshot.sha256


def test_fetch_raises_on_http_error():
    def handler(request):
        return httpx.Response(503)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(httpx.HTTPStatusError):
        houjin_bangou.fetch("https://example.test/z.zip", datetime.date(2026, 8, 1), client=client)


def _section(title: str, day: str, whole: int, ken: int) -> str:
    row = '<dl><dt class="mb05">{}</dt><dd><a href="#" onclick="return doDownload({});">zip 1MB</a></dd></dl>'
    return f"<h2><span>{title}</span></h2><p>{day}更新</p>" + row.format("東京都", ken) + row.format("全国", whole)


PAGE = (
    _section("CSV形式・Shift_JIS", "令和8年11月30日", 11, 12)
    + _section("CSV形式・Unicode", "令和8年12月28日", 21, 22)
    + _section("XML形式・Unicode", "令和8年12月28日", 31, 32)
)


def test_find_url_picks_the_whole_country_unicode_csv():
    """番号は毎月変わる。Shift_JIS、XML、都道府県ごとの番号を拾わないこと。"""
    url = houjin_bangou.find_url(_client(PAGE.encode()))
    assert url.endswith("index.html?event=download&selDlFileNo=21")


@pytest.mark.parametrize(
    "page",
    [
        "<html>メンテナンス中</html>",
        PAGE.replace("CSV形式・Unicode", "CSV形式・UTF-8"),
        PAGE.replace("全国", "全部"),
        # Unicodeの節に全国が無い。次の節の番号を拾わないこと
        PAGE.replace("全国", "全部", 2),
        PAGE.replace("doDownload(21)", "download('21')"),
        PAGE + _section("CSV形式・Unicode", "令和8年12月28日", 41, 42),
    ],
)
def test_find_url_stops_when_the_page_has_changed(page):
    with pytest.raises(houjin_bangou.PageChanged):
        houjin_bangou.find_url(_client(page.encode()))


def test_fetch_without_a_url_looks_it_up_and_records_it(sample_bytes):
    def handler(request):
        if "selDlFileNo" in str(request.url):
            assert request.url.params["selDlFileNo"] == "21"
            return httpx.Response(200, content=sample_bytes)
        return httpx.Response(200, text=PAGE)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    result = houjin_bangou.fetch("", datetime.date(2026, 8, 1), client=client)
    assert result.snapshot.path.read_bytes() == sample_bytes
    meta = result.snapshot.path.with_name("zenken.zip.meta.json").read_text(encoding="utf-8")
    assert "selDlFileNo=21" in meta


def test_fetch_does_not_save_a_page_that_is_not_a_zip():
    """番号が古いときなどに返るHTMLを、原本として保存しないこと。"""
    day = datetime.date(2026, 8, 1)
    with pytest.raises(ValueError, match="zip"):
        houjin_bangou.fetch("https://example.test/z.zip", day, client=_client(b"<!doctype html>"))
    assert lake.list_snapshots("houjin-bangou") == []
