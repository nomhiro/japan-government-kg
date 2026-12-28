"""週1回の取得の検査。ネットワークにもAzureにも出ない。団体名は作り物。"""
import datetime
import gzip
import json
import types

import httpx
import pytest
from azure.core.exceptions import HttpResponseError, ResourceExistsError, ResourceNotFoundError

from jgkg import collect_political_funds as mod
from jgkg import originals

SITE = "/senkyo/seiji_s/seijishikin"
NOW = datetime.datetime(2027, 2, 27, 21, 0, tzinfo=datetime.UTC)  # 日本時間の2月28日(月の初めではない)
SOURCE = "political-funds-reports"
WATCH = "https://example.test/runs"


def pdf(text: str) -> bytes:
    return b"%PDF-1.4 " + text.encode() + b"\n%%EOF\n"


class Box:
    """足すことと読むことだけができる置き場。既にある名前には、決めた応答を返す。"""

    def __init__(self, status: int = 409):
        self.data: dict[str, bytes] = {}
        self.status = status
        self.lost_reply = False

    def list_blobs(self):
        return [types.SimpleNamespace(name=n) for n in sorted(self.data)]

    def get_blob_client(self, name):
        return _Blob(self, name)

    def rows(self) -> list[dict]:
        return [json.loads(line) for n in sorted(self.data) for line in self.data[n].decode().splitlines()]


class _Blob:
    def __init__(self, box, name):
        self.box, self.name = box, name

    def upload_blob(self, data, overwrite, metadata=None):
        assert overwrite is False
        if self.name in self.box.data:
            if self.box.status == 409:
                raise ResourceExistsError("exists")
            raise _error(self.box.status)
        self.box.data[self.name] = bytes(data)
        if self.box.lost_reply:
            self.box.lost_reply = False
            raise ResourceExistsError("exists")

    def download_blob(self):
        if self.name not in self.box.data:
            raise ResourceNotFoundError("none")
        body = self.box.data[self.name]
        return types.SimpleNamespace(chunks=lambda: iter([body]), readall=lambda: body)


def _error(status: int) -> HttpResponseError:
    exc = HttpResponseError("secret-account-name")
    exc.status_code = status
    return exc


def shift(day: str, conclusion: str | None = "success", event: str = "schedule") -> dict:
    return {"created_at": f"{day}T20:00:00Z", "conclusion": conclusion, "event": event}


class Site:
    """総務省のサイトの代役。`pages` の値は、中身か、返すHTTPの状態。"""

    def __init__(self, **reports: list[str]):
        self.pages: dict[str, bytes | int] = {}
        self.extra = b""
        self.seen: list[str] = []
        self.watch: object = [shift("2027-02-27")]
        self.listed: dict[str, None] = {}
        for report, names in reports.items():
            self.add(report, names)

    def add(self, report: str, names: list[str]) -> None:
        self.listed[report] = None
        links = "".join(f'<a href="../contents/{report}/{n}.pdf">架空の会</a>' for n in names)
        self.pages[f"{SITE}/reports/{report}.html"] = f"<html>{links}</html>".encode()
        for n in names:
            self.pages[f"{SITE}/contents/{report}/{n}.pdf"] = pdf(f"{report}{n}")

    def add_regular(self, report: str, subs: dict[str, list[str]]) -> None:
        self.listed[report] = None
        root = f"{SITE}/reports/{report}/"
        self.pages[root] = "".join(f'<a href="{root}{s}.html">架空の党</a>' for s in subs).encode()
        for sub, names in subs.items():
            links = "".join(f'<a href="{SITE}/contents/{report}/{n}.pdf">架空の会</a>' for n in names)
            self.pages[f"{root}{sub}.html"] = links.encode()
            for n in names:
                self.pages[f"{SITE}/contents/{report}/{n}.pdf"] = pdf(f"{report}{n}")

    def index(self) -> bytes:
        links = [f'<a href="{SITE}/reports/{r}{"/" if r.startswith("SS") else ".html"}">公表</a>' for r in self.listed]
        fixed = f'<a href="/top.html">上</a><a href="S0520.html">注意</a><a href="{SITE}/reports/SK20230929/KSS-r05/">別</a>'
        return ("".join(links) + fixed).encode() + self.extra

    def client(self) -> httpx.Client:
        def answer(request: httpx.Request) -> httpx.Response:
            if request.url.host == "example.test":
                if isinstance(self.watch, int):
                    return httpx.Response(self.watch)
                if isinstance(self.watch, Exception):
                    raise self.watch
                return httpx.Response(200, json={"workflow_runs": self.watch})
            self.seen.append(request.url.path)
            body = self.index() if request.url.path == f"{SITE}/" else self.pages.get(request.url.path, 404)
            if isinstance(body, BaseException):
                raise body
            if isinstance(body, httpx.Response):
                return body
            return httpx.Response(body) if isinstance(body, int) else httpx.Response(200, content=body)

        return httpx.Client(transport=httpx.MockTransport(answer))


@pytest.fixture
def boxes():
    return Box(), Box()


def run(site: Site, boxes, now=NOW, **kwargs) -> dict:
    site.seen.clear()
    now += datetime.timedelta(seconds=len(boxes[1].data))  # 台帳の名前は、始めた時刻(秒)で決まる
    return mod.collect(*boxes, site.client(), now=now, watch_url=WATCH, interval=0, **kwargs)


def items(boxes) -> list[str]:
    return [r["item"] for r in boxes[1].rows() if "item" in r]


NEW, OLD = "SD20270226", "SD20261127"


def test_everything_new_is_kept_and_written_to_the_ledger(boxes):
    result = run(Site(**{NEW: ["01", "02"]}), boxes)
    assert (result["new"], result["problems"], result["watch"]) == (3, [], "ok")
    assert sorted(items(boxes)) == [f"{NEW}.html", f"{NEW}_01.pdf", f"{NEW}_02.pdf"]
    row = next(r for r in boxes[1].rows() if r.get("item") == f"{NEW}_01.pdf")
    assert row["blob"] == f"{SOURCE}/{row['sha256']}"
    assert boxes[0].data[row["blob"]] == pdf(f"{NEW}01")
    assert row["requested_url"] == f"https://www.soumu.go.jp{SITE}/contents/{NEW}/01.pdf"
    assert row["fetched_on"] == "2027-02-28"


def test_a_quiet_week_only_writes_the_summary(boxes):
    site = Site(**{NEW: ["01"]})
    run(site, boxes)
    before = dict(boxes[0].data)
    result = run(site, boxes)
    assert (result["new"], result["problems"]) == (0, [])
    assert boxes[0].data == before
    assert [r["kind"] for r in boxes[1].rows() if "kind" in r] == ["run", "run"]
    assert f"{SITE}/contents/{NEW}/01.pdf" not in site.seen


def test_what_was_imported_by_hand_is_not_fetched_again(boxes):
    """手で移した台帳の行と、`source` の無い削除の記録が混ざっていても読める。"""
    boxes[1].data["20261228T000000Z.jsonl"] = (
        json.dumps({"source": SOURCE, "item": f"{NEW}_01.pdf", "sha256": "0" * 64})
        + "\n"
        + json.dumps({"source": "rs-system", "item": f"{NEW}_02.pdf", "sha256": "1" * 64})
        + "\n"
        + json.dumps({"action": "removed", "blob": "rs-system/2", "item": "x", "reason": "r"})
        + "\n"
    ).encode()
    site = Site(**{NEW: ["01", "02"]})
    run(site, boxes)
    assert f"{SITE}/contents/{NEW}/01.pdf" not in site.seen
    assert f"{SITE}/contents/{NEW}/02.pdf" in site.seen


def test_a_regular_report_is_read_through_its_sub_pages(boxes):
    site = Site()
    site.add_regular("SS20270226", {"SF/000010": ["1_1"], "SO/01": ["1_1", "2_1"]})
    assert run(site, boxes)["problems"] == []
    assert sorted(items(boxes)) == [
        "SS20270226.html", "SS20270226_1_1.pdf", "SS20270226_2_1.pdf",
        "SS20270226_SF_000010.html", "SS20270226_SO_01.html",
    ]


# --- 1件の失敗で、残りを取り損ねない ---


@pytest.mark.parametrize("broken", [404, 500, httpx.ReadTimeout("slow"), httpx.TooManyRedirects("loop"), b"<html>blocked</html>"])
@pytest.mark.parametrize("path", [f"reports/{OLD}.html", f"contents/{OLD}/01.pdf"])
def test_one_broken_file_does_not_hold_back_the_rest(boxes, broken, path):
    site = Site(**{OLD: ["01", "02"], NEW: ["01"]})
    site.pages[f"{SITE}/{path}"] = broken
    result = run(site, boxes)
    assert f"{NEW}_01.pdf" in items(boxes)
    assert result["problems"]
    assert not any(p.startswith("stopped") for p in result["problems"])


def test_a_compressed_answer_is_read(boxes):
    site = Site(**{NEW: ["01"]})
    path = f"{SITE}/contents/{NEW}/01.pdf"
    body = site.pages[path]
    site.pages[path] = httpx.Response(200, headers={"content-encoding": "gzip", "etag": "e1"}, content=gzip.compress(body))
    assert run(site, boxes)["problems"] == []
    row = next(r for r in boxes[1].rows() if r.get("item") == f"{NEW}_01.pdf")
    assert (boxes[0].data[row["blob"]], row["etag"]) == (body, "e1")


def test_what_keeps_failing_does_not_hide_the_rest(boxes):
    """10本続けて直らなくても、次の回は残りと古い公表分に届く。"""
    names = [f"{i:02}" for i in range(40)]
    site = Site(**{OLD: ["01"], NEW: names})
    for n in names[:10]:
        site.pages[f"{SITE}/contents/{NEW}/{n}.pdf"] = 404
    run(site, boxes)
    result = run(site, boxes)
    assert result["pending"] == [f"{NEW}_{n}.pdf" for n in names[:10]]
    assert f"{OLD}_01.pdf" in items(boxes)


def test_reports_whose_pages_keep_failing_come_last(boxes):
    site = Site(**{OLD: ["01"]}, **{f"SD202702{d}": ["01"] for d in range(10, 21)})
    for d in range(10, 21):
        site.pages[f"{SITE}/reports/SD202702{d}.html"] = 404
    run(site, boxes)
    assert f"{OLD}_01.pdf" not in items(boxes)
    run(site, boxes)
    assert f"{OLD}_01.pdf" in items(boxes)


def test_what_a_person_accepted_is_not_asked_for_again(boxes, monkeypatch):
    site = Site(**{NEW: ["01", "02"]})
    site.pages[f"{SITE}/contents/{NEW}/02.pdf"] = 404
    monkeypatch.setattr(mod, "ACCEPTED", frozenset({f"missing: {NEW}_02.pdf"}))
    assert run(site, boxes)["problems"] == []
    assert f"{SITE}/contents/{NEW}/02.pdf" not in site.seen


def test_a_pdf_is_asked_for_after_its_report_left_the_index(boxes):
    site = Site(**{OLD: ["01"], NEW: ["01"]})
    path = f"{SITE}/contents/{OLD}/01.pdf"
    good, site.pages[path] = site.pages[path], 404
    run(site, boxes)
    site.pages[path] = good
    del site.listed[OLD]
    assert run(site, boxes)["pending"] == []


def test_a_date_that_does_not_exist_does_not_stop_the_run(boxes):
    boxes[1].data["a.jsonl"] = (json.dumps({"source": SOURCE, "item": "index.html", "sha256": "0"}) + "\n").encode()
    site = Site(**{NEW: ["01"], "SD20270230": ["01"]})
    result = run(site, boxes)
    assert result["problems"] == [f"unknown link: {SITE}/reports/SD20270230.html"]
    assert f"{NEW}_01.pdf" in items(boxes)


def test_new_reports_come_first(boxes):
    site = Site(**{OLD: ["01"], NEW: ["01"]})
    run(site, boxes)
    assert site.seen.index(f"{SITE}/reports/{NEW}.html") < site.seen.index(f"{SITE}/reports/{OLD}.html")
    site.add("SA20250228", ["01"])  # 古いが、まだ持っていない
    run(site, boxes)
    assert site.seen[1] == f"{SITE}/reports/SA20250228.html"


def test_a_server_error_is_tried_again(boxes, monkeypatch):
    site = Site(**{NEW: ["01"]})
    path = f"{SITE}/contents/{NEW}/01.pdf"
    good, site.pages[path] = site.pages[path], 503
    waits = []

    def sleep(seconds):
        waits.append(seconds)
        if site.seen.count(path) == 2:
            site.pages[path] = good

    monkeypatch.setattr(mod.time, "sleep", sleep)
    assert run(site, boxes)["problems"] == []
    assert site.seen.count(path) == 3


def test_too_many_requests_stops_everything_at_once(boxes):
    site = Site(**{OLD: ["01"], NEW: ["01", "02"]})
    site.pages[f"{SITE}/contents/{NEW}/01.pdf"] = 429
    result = run(site, boxes)
    assert result["problems"][0] == "stopped: HTTP 429"
    assert site.seen[-1] == f"{SITE}/contents/{NEW}/01.pdf"
    assert set(result["pending"]) == {f"{OLD}.html", f"{NEW}_01.pdf"} | {f"{NEW}_02.pdf"}


def test_failures_in_a_row_stop_the_run(boxes):
    """HTTP 200の遮断画面が続くとき、断られている相手に問い合わせ続けない。"""
    names = [f"{i:02}" for i in range(40)]
    site = Site(**{NEW: names})
    for n in names[5:]:
        site.pages[f"{SITE}/contents/{NEW}/{n}.pdf"] = b"<html>blocked</html>"
    result = run(site, boxes)
    assert result["problems"][0] == "stopped: 10 failures in a row"
    assert len(site.seen) == 2 + 5 + 10
    assert result["new"] == 6


def test_scattered_failures_do_not_stop_the_run(boxes):
    names = [f"{i:02}" for i in range(19)]
    site = Site(**{NEW: names})
    for n in names[:9] + names[10:]:
        site.pages[f"{SITE}/contents/{NEW}/{n}.pdf"] = 404
    result = run(site, boxes)
    assert len(result["pending"]) == 18
    assert not result["problems"][0].startswith("stopped")


def test_a_run_that_stopped_goes_on_the_next_week(boxes):
    names = [f"{i:02}" for i in range(5)]
    site = Site(**{NEW: names})
    path = f"{SITE}/contents/{NEW}/03.pdf"
    good, site.pages[path] = site.pages[path], 429
    run(site, boxes)
    site.pages[path] = good
    assert run(site, boxes)["problems"] == []
    assert [s for s in site.seen if s.endswith(".pdf")] == [path, f"{SITE}/contents/{NEW}/04.pdf"]


def test_the_ledger_is_written_along_the_way(boxes, monkeypatch):
    """途中で強制終了しても、直前までの分は台帳にある。"""
    names = [f"{i:03}" for i in range(mod.ROWS_PER_LEDGER + 5)]
    site = Site(**{NEW: names})
    site.pages[f"{SITE}/contents/{NEW}/{names[-1]}.pdf"] = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        run(site, boxes)
    assert len(items(boxes)) == mod.ROWS_PER_LEDGER


def test_the_summary_is_kept_when_the_rows_cannot_be_written(boxes, monkeypatch):
    real = _Blob.upload_blob

    def broken(self, data, overwrite, metadata=None):
        if self.name.endswith("-000.jsonl"):
            raise _error(500)
        real(self, data, overwrite, metadata)

    monkeypatch.setattr(_Blob, "upload_blob", broken)
    assert run(Site(**{NEW: ["01"]}), boxes)["problems"] == ["stopped: HttpResponseError"]
    assert [r["kind"] for r in boxes[1].rows()] == ["run"]


# --- 取り漏れを、成功と言わない ---


def test_a_listed_report_that_can_no_longer_be_read_is_a_problem(boxes):
    site = Site(**{NEW: ["01"]})
    run(site, boxes)
    site.pages[f"{SITE}/reports/{NEW}.html"] = 404
    result = run(site, boxes)
    assert result["problems"] == [f"unreadable: {NEW}.html"]
    assert result["failures"] == {f"{NEW}.html": "HTTP 404"}


@pytest.mark.parametrize("body", [b"%PDF-1.4 cut", b"<html>%%EOF</html>"])
def test_a_broken_pdf_is_not_kept(boxes, body):
    site = Site(**{NEW: ["01"]})
    site.pages[f"{SITE}/contents/{NEW}/01.pdf"] = body
    assert run(site, boxes)["pending"] == [f"{NEW}_01.pdf"]


def test_a_file_that_is_too_big_is_given_up_while_reading(boxes, monkeypatch):
    monkeypatch.setattr(mod, "MAX_FILE_BYTES", 1000)
    site = Site(**{NEW: ["01", "02"]})
    site.pages[f"{SITE}/contents/{NEW}/01.pdf"] = pdf("x" * 2000)
    result = run(site, boxes)
    assert result["pending"] == [f"{NEW}_01.pdf"]
    assert f"{NEW}_02.pdf" in items(boxes)


def test_what_was_never_taken_stays_a_problem_after_it_leaves_the_site(boxes):
    site = Site(**{NEW: ["01", "02"], "SD20261113": ["01"]})
    site.pages[f"{SITE}/contents/{NEW}/02.pdf"] = 404
    site.pages[f"{SITE}/reports/SD20261113.html"] = b"<html>none</html>"
    run(site, boxes)
    site.add(NEW, ["01"])
    del site.listed["SD20261113"]
    for _ in range(2):
        assert run(site, boxes)["problems"] == ["missing: SD20261113.html", f"missing: {NEW}_02.pdf"]


@pytest.mark.parametrize(
    "link",
    [
        "reports/2027/0528/index.html", "reports/sd20270528.html", "reports/SDA20270528.html",
        "reports/SD2027-0528.html", "reports/SX20270226.html", "reports2/x.html", "reports/SD20270528/",
    ],
)
def test_a_link_of_an_unknown_shape_is_a_problem(boxes, link):
    site = Site(**{NEW: ["01"]})
    site.extra = f'<a href="{SITE}/{link}">公表</a>'.encode()
    result = run(site, boxes)
    assert [p.split(":")[0] for p in result["problems"]] == ["unknown link"]
    assert f"{NEW}_01.pdf" in items(boxes)


@pytest.mark.parametrize("link", [b"<a href='%s/reports/SD20270528.html'>", b"<a HREF=%s/reports/SD20270528.html>", b'<a href="next.html">%s'])
def test_a_link_that_was_not_read_is_a_problem(boxes, link):
    site = Site(**{NEW: ["01"]})
    site.extra = link % SITE.encode()
    assert run(site, boxes)["problems"]


def test_an_index_without_reports_is_a_problem(boxes):
    assert run(Site(), boxes)["problems"][0].startswith("stopped")


def test_a_report_that_left_the_index_too_early_is_a_problem(boxes):
    site = Site(**{OLD: ["01"], NEW: ["01"], "SD20240229": ["01"]})
    run(site, boxes)
    del site.listed[OLD], site.listed["SD20240229"]  # 後のほうは、公表から3年近くたっている
    assert run(site, boxes)["problems"] == [f"gone: {OLD}"]


def test_no_new_report_for_a_long_time_is_a_problem(boxes):
    site = Site(**{NEW: ["01"]})
    run(site, boxes)
    site.watch = [shift("2027-07-10")]
    late = run(site, boxes, now=datetime.datetime(2027, 7, 10, 21, tzinfo=datetime.UTC))
    assert late["problems"] == [f"nothing new since {NEW[2:]}"]


def test_a_problem_a_person_accepted_is_not_reported_again(boxes, monkeypatch):
    site = Site(**{NEW: ["01", "02"]})
    site.pages[f"{SITE}/contents/{NEW}/02.pdf"] = 404
    assert run(site, boxes)["problems"] == [f"missing: {NEW}_02.pdf"]
    monkeypatch.setattr(mod, "ACCEPTED", frozenset({f"missing: {NEW}_02.pdf"}))
    assert run(site, boxes)["problems"] == []


# --- 読み直しの間隔 ---


def test_an_old_regular_report_is_read_again_only_once_a_month(boxes):
    site = Site(**{NEW: ["01"]})
    site.add_regular("SS20261127", {"SF/000010": ["1_1"]})
    run(site, boxes)
    run(site, boxes)
    assert not any("SS20261127" in s for s in site.seen)
    run(site, boxes, now=datetime.datetime(2027, 3, 5, 21, tzinfo=datetime.UTC))
    assert any("SS20261127" in s for s in site.seen)


def test_a_regular_report_cut_short_without_a_summary_is_finished_the_next_week(boxes):
    site = Site(**{NEW: ["01"]})
    site.add_regular("SS20261127", {"SF/000010": ["1_1", "1_2"]})
    path = f"{SITE}/contents/SS20261127/1_2.pdf"
    good, site.pages[path] = site.pages[path], KeyboardInterrupt()
    boxes[1].data["a.jsonl"] = (json.dumps({"source": SOURCE, "item": "SS20261127.html", "sha256": "0"}) + "\n").encode()
    with pytest.raises(KeyboardInterrupt):
        run(site, boxes)
    site.pages[path] = good
    run(site, boxes)
    assert "SS20261127_1_2.pdf" in items(boxes)


def test_an_old_page_that_can_no_longer_be_read_stays_a_problem(boxes):
    site = Site(**{NEW: ["01"]})
    site.add_regular("SS20261127", {"SF/000010": ["1_1"]})
    run(site, boxes, now=datetime.datetime(2027, 2, 27, 1, tzinfo=datetime.UTC))
    site.pages[f"{SITE}/reports/SS20261127/SF/000010.html"] = 404
    march = datetime.datetime(2027, 3, 5, 21, tzinfo=datetime.UTC)
    site.watch = [shift("2027-03-05"), shift("2027-03-12")]
    for now in (march, march + datetime.timedelta(days=7)):
        assert run(site, boxes, now=now)["problems"] == ["unreadable: SS20261127_SF_000010.html"]


def test_an_unfinished_regular_report_is_read_every_week(boxes):
    site = Site(**{NEW: ["01"]})
    site.add_regular("SS20261127", {"SF/000010": ["1_1"], "SO/01": ["2_1"]})
    site.pages[f"{SITE}/reports/SS20261127/SO/01.html"] = 404
    run(site, boxes)
    run(site, boxes)
    assert f"{SITE}/reports/SS20261127/SO/01.html" in site.seen


def test_a_changed_page_is_kept_beside_the_old_one(boxes):
    site = Site(**{NEW: ["01"]})
    run(site, boxes)
    site.add(NEW, ["01", "02"])
    assert run(site, boxes)["new"] == 2
    assert items(boxes).count(f"{NEW}.html") == 2


# --- 置き場 ---


@pytest.mark.parametrize("status", [403, 409])
def test_what_is_already_there_is_read_back(boxes, status):
    boxes[0].status = status
    site = Site(**{NEW: ["01"]})
    run(site, boxes)
    boxes[1].data.clear()
    assert run(site, boxes)["problems"] == []
    assert {r["result"] for r in boxes[1].rows() if "result" in r} == {"already-there"}


def test_different_bytes_under_the_same_name_are_an_error():
    box = Box()
    box.data["a"] = b"other"
    with pytest.raises(ValueError):
        originals.put(box, "a", b"mine")


def test_no_permission_is_not_mistaken_for_already_there(monkeypatch):
    box = Box()
    monkeypatch.setattr(_Blob, "upload_blob", lambda *a, **k: (_ for _ in ()).throw(_error(403)))
    with pytest.raises(ResourceNotFoundError):
        originals.put(box, "a", b"mine")


def test_a_ledger_whose_reply_was_lost_still_counts(boxes):
    boxes[1].lost_reply = True
    assert run(Site(**{NEW: ["01"]}), boxes)["problems"] == []


def test_what_was_removed_on_request_is_not_put_back(boxes):
    digest = originals.sha256(pdf(f"{NEW}01"))
    row = {"action": "removed", "blob": f"{SOURCE}/{digest}", "item": "SD20260101_09.pdf", "reason": "r"}
    boxes[1].data["x-removed.jsonl"] = (json.dumps(row) + "\n").encode()
    site = Site(**{NEW: ["01"]})
    assert run(site, boxes)["problems"] == []
    assert f"{SOURCE}/{digest}" not in boxes[0].data
    run(site, boxes)
    assert not any(s.endswith(".pdf") for s in site.seen)  # 取り直しもしない


# --- 見張りの見張り ---


@pytest.mark.parametrize(
    ("answer", "watch"),
    [
        ([], "stopped"),
        ([shift("2027-02-20")], "stopped"),
        ([shift("2027-02-27", "skipped")], "stopped"),
        ([shift("2027-02-27", event="workflow_dispatch"), shift("2027-01-01")], "stopped"),
        ([shift("2027-02-27", "failure")], "ok"),
        ([shift("2027-02-27", None)], "ok"),
        (403, "unknown"), (503, "unknown"), (httpx.ConnectTimeout("x"), "unknown"),
        (httpx.TooManyRedirects("x"), "unknown"), ("not a list", "unknown"), ([{}], "unknown"),
        (404, "stopped"),
    ],
)
def test_the_job_looks_at_the_watch(boxes, answer, watch):
    site = Site(**{NEW: ["01"]})
    site.watch = answer
    result = run(site, boxes)
    assert result["watch"] == watch
    assert f"{NEW}_01.pdf" in items(boxes)
    assert result["problems"] == (["watch: stopped"] if watch == "stopped" else [])
    if watch == "unknown":  # 1回は見逃す。2回続いたら知らせる
        assert run(site, boxes)["problems"] == ["watch: unknown twice"]


def test_the_watch_is_compared_with_the_latest_run(boxes):
    site = Site(**{NEW: ["01"]})
    good = site.watch
    for answer in (403, good, 403):
        site.watch = answer
        assert run(site, boxes)["problems"] == []


# --- 出力 ---


def test_the_output_has_only_counts_and_kinds(boxes, monkeypatch, capsys):
    monkeypatch.setenv("ORIGINALS_ACCOUNT", "secret-account-name")
    monkeypatch.setenv("AZURE_CLIENT_ID", "x")
    monkeypatch.setenv("WATCH_RUNS_URL", WATCH)
    monkeypatch.setattr(mod, "_boxes", lambda account, client_id: (_ for _ in ()).throw(_error(403)))
    assert mod.main() == 1
    monkeypatch.setattr(mod, "_boxes", lambda account, client_id: boxes)
    monkeypatch.setattr(mod, "collect", lambda *a, **k: {"new": 3, "problems": ["missing: 架空の会"], "watch": "ok"})
    assert mod.main() == 1
    monkeypatch.setattr(mod, "collect", lambda *a, **k: {"new": 3, "problems": [], "watch": "ok"})
    assert mod.main() == 0
    out = capsys.readouterr()
    assert "3" in out.out
    assert "secret-account-name" not in out.out + out.err
    assert "架空" not in out.out + out.err


def test_the_job_does_not_start_without_the_address_of_the_watch(monkeypatch):
    monkeypatch.setenv("ORIGINALS_ACCOUNT", "a")
    monkeypatch.setenv("AZURE_CLIENT_ID", "x")
    monkeypatch.setenv("WATCH_RUNS_URL", "")
    monkeypatch.setattr(mod, "_boxes", lambda *a: pytest.fail("始まった"))
    assert mod.main() == 1
