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
PDF = b"%PDF-1.4 %%EOF "


@pytest.fixture(autouse=True)
def _lake(tmp_path, monkeypatch):
    monkeypatch.setenv("JGKG_LAKE_DIR", str(tmp_path))
    lake.get_settings.cache_clear()
    yield
    lake.get_settings.cache_clear()


def _client(pages: dict, seen: list | None = None) -> httpx.Client:
    def answer(request: httpx.Request) -> httpx.Response:
        folder, name = request.url.path.rsplit("/", 1)
        if seen is not None:
            seen.append(name)
        where = "reports" if name.endswith(".html") else "contents/SD20240229"
        found = name in pages and folder == f"/senkyo/seiji_s/seijishikin/{where}"
        if found and isinstance(pages[name], int):
            return httpx.Response(pages[name])
        return httpx.Response(200, content=pages[name]) if found else httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(answer))


GOOD = {"SD20240229.html": PAGE, "01.pdf": PDF + b"1", "02.pdf": PDF + b"2"}


def _names() -> list[str]:
    return sorted(s.path.name for s in lake.list_snapshots(mod.SOURCE_ID))


def test_the_page_and_every_report_on_it_are_kept():
    results, missing = mod.fetch_report("SD20240229", DAY, client=_client(GOOD), interval=0)
    assert _names() == ["SD20240229.html", "SD20240229_01.pdf", "SD20240229_02.pdf"]
    assert (len(results), missing) == (3, [])
    # 団体名はページにしか無いので、ページを取ったままの形で残す。
    assert lake.load(mod.SOURCE_ID, DAY, "SD20240229.html") == PAGE


def test_the_record_says_where_each_file_came_from(tmp_path):
    mod.fetch_report("SD20240229", DAY, client=_client(GOOD), interval=0)
    base = "https://www.soumu.go.jp/senkyo/seiji_s/seijishikin"
    urls = {
        p.name.removesuffix(".meta.json"): json.loads(p.read_text(encoding="utf-8"))["url"]
        for p in (tmp_path / mod.SOURCE_ID / "2026-01-02").glob("*.meta.json")
    }
    assert urls == {
        "SD20240229.html": f"{base}/reports/SD20240229.html",
        "SD20240229_01.pdf": f"{base}/contents/SD20240229/01.pdf",
        "SD20240229_02.pdf": f"{base}/contents/SD20240229/02.pdf",
    }


def test_a_second_run_continues_where_the_first_stopped():
    """相手の不調(5xxや429)では、続けずに止まる。"""
    with pytest.raises(httpx.HTTPStatusError):
        mod.fetch_report("SD20240229", DAY, client=_client(GOOD | {"02.pdf": 503}), interval=0)
    seen: list = []
    mod.fetch_report("SD20240229", DAY, client=_client(GOOD, seen), interval=0)
    assert seen == ["02.pdf"]


@pytest.mark.parametrize("broken", [b"<html>", b"%PDF-1.4 cut", 404])
def test_one_broken_link_does_not_hold_back_the_rest(broken):
    """期限のある資料なので、1本のために残りを取り損ねない。欠けは必ず知らせる。"""
    _, missing = mod.fetch_report("SD20240229", DAY, client=_client(GOOD | {"01.pdf": broken}), interval=0)
    assert missing == ["01.pdf"]
    assert _names() == ["SD20240229.html", "SD20240229_02.pdf"]


@pytest.mark.parametrize(
    "page",
    [
        b"<html>no reports</html>",
        PAGE.replace(b"02.pdf", b"02.xlsx"),
        PAGE.replace(b"SD20240229/02", b"SA20240229/02"),
        PAGE + b"<a href='../contents/SD20240229/03.pdf'>",
        PAGE + b'<a HREF="../contents/SD20240229/03.PDF">',
        PAGE + b'<a href = "../contents/SD20240229/03.pdf">',
        PAGE + b"<a href=../contents/SD20240229/03.pdf>",
        PAGE + b'<a href="/main_content/000000001.pdf">',
        PAGE + b'<a href="SD20240229_2.html">',
    ],
)
def test_a_page_of_an_unknown_shape_is_not_kept(page):
    """形が変わったときに、一部だけを取って「全部取った」と言わない。"""
    with pytest.raises(mod.UnexpectedResponseError):
        mod.fetch_report("SD20240229", DAY, client=_client(GOOD | {"SD20240229.html": page}), interval=0)
    assert _names() == []


@pytest.mark.parametrize("report", ["SK20230929", "../x", "SD2024", "SS20241129/SF"])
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


def test_the_command_says_what_is_missing_and_how_to_go_on(monkeypatch, capsys):
    asked: list = []

    def fake(report, fetched_on):
        asked.append((report, fetched_on))
        return [], (["07.pdf"] if report == "SD20240229" else [])

    monkeypatch.setattr(mod, "fetch_report", fake)
    assert mod.main(["SD20240229", "SA20240229", "--fetched-on", "2026-01-02"]) == 1
    assert asked == [("SD20240229", DAY), ("SA20240229", DAY)]
    out = capsys.readouterr()
    assert "07.pdf" in out.err
    assert "--fetched-on 2026-01-02" in out.err


def test_the_general_command_points_to_this_one(capsys):
    from jgkg.fetch import main

    assert main(["--source", mod.SOURCE_ID, "--fetched-on", "2026-01-02"]) != 0
    assert "jgkg.connectors.political_funds" in capsys.readouterr().err


ROOT = "/senkyo/seiji_s/seijishikin"
REGULAR = {
    f"{ROOT}/reports/SS20241129/": f'''<a href="/english/index.html">E</a>
<a href="{ROOT}/reports/SS20241129/SF/000010.html">架空の党</a>
<a href="{ROOT}/reports/SS20241129/SG/index.html">まとめ</a>'''.encode(),
    f"{ROOT}/reports/SS20241129/SF/000010.html": f'''<a href="{ROOT}/">戻る</a>
<a href="{ROOT}/contents/SS20241129/000010_0012.pdf">架空の党</a>'''.encode(),
    # まとめのページは、ほかのページと同じPDFも指す。名前に空白の入ったPDFが実物にある。
    f"{ROOT}/reports/SS20241129/SG/index.html": f'''<a href="{ROOT}/reports/gaiji1.html">字</a>
<a href="{ROOT}/contents/SS20241129/000010_0012.pdf">架空の党</a>
<a href="{ROOT}/contents/SS20241129/000020_0001 .pdf">架空の会</a>'''.encode(),
    f"{ROOT}/contents/SS20241129/000010_0012.pdf": PDF + b"1",
    f"{ROOT}/contents/SS20241129/000020_0001 .pdf": PDF + b"2",
}


def _regular_client(pages: dict, seen: list | None = None) -> httpx.Client:
    def answer(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request.url.path)
        body = pages.get(request.url.path)
        return httpx.Response(404) if body is None else httpx.Response(200, content=body)

    return httpx.Client(transport=httpx.MockTransport(answer))


def test_a_regular_report_is_taken_through_its_sub_pages(tmp_path):
    seen: list = []
    _, missing = mod.fetch_report("SS20241129", DAY, client=_regular_client(REGULAR, seen), interval=0)
    assert missing == []
    assert _names() == [
        "SS20241129.html",
        "SS20241129_000010_0012.pdf",
        "SS20241129_000020_0001 .pdf",
        "SS20241129_SF_000010.html",
        "SS20241129_SG_index.html",
    ]
    # ページを全部読んでからPDFを取る。同じPDFは1回しか取らない。
    assert seen == [*list(REGULAR)[:3], *list(REGULAR)[3:]]
    folder = tmp_path / mod.SOURCE_ID / "2026-01-02"
    for name, end in {
        "SS20241129_SF_000010.html": "/reports/SS20241129/SF/000010.html",
        "SS20241129_000020_0001 .pdf": "/contents/SS20241129/000020_0001%20.pdf",
    }.items():
        assert json.loads((folder / f"{name}.meta.json").read_text(encoding="utf-8"))["url"].endswith(end)


@pytest.mark.parametrize(
    ("path", "extra"),
    [
        ("reports/SS20241129/", b'<a href="/senkyo/seiji_s/seijishikin/reports/SS20241129/new/1.html">'),
        ("reports/SS20241129/", b"<a href='/senkyo/seiji_s/seijishikin/reports/SS20241129/SF/000020.html'>"),
        ("reports/SS20241129/", b'<a href="/senkyo/seiji_s/seijishikin/contents/SS20241129/1.pdf">'),
        ("reports/SS20241129/SF/000010.html", b'<a href="/senkyo/seiji_s/seijishikin/contents/SS20251128/1.pdf">'),
        ("reports/SS20241129/SF/000010.html", b'<a href="/senkyo/seiji_s/seijishikin/reports/SS20241129/SF/2.html">'),
        ("reports/SS20241129/SF/000010.html", b"<a href='/x/1.pdf'>"),
        ("reports/SS20241129/SF/000010.html", b'<a href="/senkyo/seiji_s/seijishikin/contents/SS20241129/1">'),
    ],
)
def test_a_regular_report_of_an_unknown_shape_takes_no_pdf(path, extra):
    pages = dict(REGULAR)
    pages[f"{ROOT}/{path}"] += extra
    with pytest.raises(mod.UnexpectedResponseError):
        mod.fetch_report("SS20241129", DAY, client=_regular_client(pages), interval=0)
    assert not [n for n in _names() if n.endswith(".pdf")]


def test_a_missing_sub_page_stops_the_report():
    pages = {k: v for k, v in REGULAR.items() if not k.endswith("SG/index.html")}
    with pytest.raises(httpx.HTTPStatusError):
        mod.fetch_report("SS20241129", DAY, client=_regular_client(pages), interval=0)


def test_looking_for_one_file_does_not_read_every_record(monkeypatch):
    """数千件を1本ずつ取るので、毎回すべての記録を読むと、件数の2乗で遅くなる。"""
    mod.fetch_report("SD20240229", DAY, client=_client(GOOD), interval=0)
    monkeypatch.setattr(lake, "list_snapshots", lambda source_id: pytest.fail("全部の記録を読んだ"))
    results, _ = mod.fetch_report("SD20240229", DAY, client=_client({}), interval=0)
    assert [r.skipped for r in results] == [True] * 3
