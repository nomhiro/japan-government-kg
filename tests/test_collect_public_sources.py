"""法人番号と法令の取得、版づくりの判定と見届けの検査。ネットワークにもAzureにも出ない。"""
import datetime
import io
import json
import subprocess
import sys
import types
import zipfile

import httpx
import pytest
from azure.core.exceptions import ClientAuthenticationError, ServiceRequestError
from fake_box import Box, http_error, raw_row, ready_rows
from fake_subsidies import book, number, row

from jgkg import collect_public_sources as mod
from jgkg import collect_subsidies, refresh
from jgkg.connectors import egov_law, houjin_bangou
from jgkg.connectors import subsidies as subsidy_source

NOW = datetime.datetime(2027, 3, 1, 21, 0, 5, tzinfo=datetime.UTC)  # 日本時間の3月2日
TODAY, LAST_WEEK = "2027-03-02", "2027-02-23"
RELEASE = "2027-03-02-0600"
BUILDER = "/subscriptions/secret-id/containerGroups/secret-name"


def zipped(text: str) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("all.csv", text)
    return out.getvalue()


class World:
    """相手のサイト、置き場、版づくりのコンテナの代役。時計は `sleep` でだけ進む。"""

    def __init__(self):
        self.raw, self.ledger, self.builds = Box(), Box(), Box()
        self.number = 21
        self.zip: object = zipped("架空の会社")
        self.laws: object = [{"law_id": "架空1"}, {"law_id": "架空2"}]
        self.law_text: object = {"law_full_text": {"tag": "Law"}}
        # 補助金の資料。府省 → {ファイル名: (リンクの文字, 中身)}
        self.subsidies: dict[str, object] = {
            "a": {"1.xlsx": ("令和7年度上半期", book(*[row(no=number(n)) for n in range(1, 11)]))},
            "b": {"1.xlsx": ("令和7年度上半期", book(row(no=number(20))))},
        }
        self.state = "Succeeded"  # 前の回が自分で終わったところ
        self.busy = 0  # startに409を返す回数
        self.result: str | None = "passed"  # 版づくりが置く印
        self.after = 20 * 60  # 始まってから印を置くまでの秒数
        self.clock = 0.0
        self.started_at: float | None = None
        self.seen: list[str] = []
        self.token = lambda scope: types.SimpleNamespace(token="t")

    # --- 時計とコンテナ ---

    def sleep(self, seconds: float) -> None:
        self.clock += seconds
        if self.started_at is None or self.state != "Running":
            return
        self._put("started")
        if self.clock - self.started_at >= self.after:
            self.state = "Succeeded"
            if self.result:
                self._put(self.result)

    def _put(self, state: str) -> None:
        request = refresh.latest_request(refresh.read_ledger(self.ledger))
        self.builds.data[f"{request['release']}/{state}.json"] = json.dumps(request).encode()

    def _arm(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer t"
        assert request.url.params["api-version"]
        action = request.url.path.removeprefix(BUILDER)
        self.seen.append(f"{request.method} {action}@{self.clock:.0f}")
        if request.method == "GET":
            return httpx.Response(200, json={"properties": {"instanceView": {"state": self.state}}})
        if action == "/start":
            if self.busy:
                self.busy -= 1
                return httpx.Response(409, json={"error": "secret-name"})
            self.state, self.started_at = "Running", self.clock
            return httpx.Response(202)
        return httpx.Response(204)

    # --- 相手のサイト ---

    def answer(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "management.azure.com":
            return self._arm(request)
        self.seen.append(request.url.path)
        if request.url.host.endswith(".subsidy.test"):
            return self._subsidy(request.url)
        if str(request.url) == houjin_bangou.PAGE_URL:
            row = f'<dt>全国</dt><dd><a onclick="return doDownload({self.number});">zip</a></dd>'
            return httpx.Response(200, text=f"<h2>{houjin_bangou.SECTION}</h2>{row}")
        if "selDlFileNo" in request.url.params:
            return self._give(self.zip)
        if str(request.url).startswith(egov_law.BASE_LAW_DATA_URL):
            return self._give(self.law_text)
        if isinstance(self.laws, list):
            page = {"total_count": len(self.laws), "count": len(self.laws), "laws": self.laws}
            return httpx.Response(200, json=page)
        return self._give(self.laws)

    def _subsidy(self, url: httpx.URL) -> httpx.Response:
        files = self.subsidies[url.host.partition(".")[0]]
        if not isinstance(files, dict):
            return self._give(files)
        if url.path == "/":
            return httpx.Response(200, text="".join(f"<p><a href='{n}'>{t}</a></p>" for n, (t, _) in files.items()))
        return self._give(files[url.path[1:]][1])

    def subsidy_set(self) -> dict | None:
        return refresh.latest_set(refresh.read_ledger(self.ledger), "subsidy-set")

    def subsidy_index(self) -> list[dict]:
        digest = self.subsidy_set()["files"]["index.json"]["sha256"]
        return json.loads(self.raw.data[f"subsidy-awards/{digest}"])["files"]

    @staticmethod
    def _give(body) -> httpx.Response:
        if isinstance(body, Exception):
            raise body
        if isinstance(body, int):
            return httpx.Response(body)
        if isinstance(body, bytes):
            return httpx.Response(200, content=body, headers={"etag": '"e1"'})
        return httpx.Response(200, json=body)

    # --- 台帳 ---

    def add(self, *rows: dict, name: str | None = None) -> None:
        name = name or f"0{len(self.ledger.data):03}.jsonl"  # ジョブが書く行より前に並ぶ
        self.ledger.data[name] = "".join(json.dumps(r) + "\n" for r in rows).encode()

    def rows(self, kind: str) -> list[dict]:
        return [r for r in self.ledger.rows() if r.get("kind") == kind]

    def originals(self) -> list[tuple]:
        """ジョブが足した原本の行。"""
        rows = [json.loads(x) for n, b in self.ledger.data.items() if n[0] != "0" for x in b.decode().splitlines()]
        return [(r["source"], r["fetched_on"], r["result"]) for r in rows if r.get("source") in refresh.RAW_ITEMS]

    def finish(self, state: str, inputs: dict, day: str) -> None:
        """前に作った版。"""
        at = f"{day}T21:00:00+00:00"
        request = {"kind": "build-request", "release": f"{day}-0600", "requested_at": at, "inputs": inputs}
        self.add(request)
        self.builds.data[f"{day}-0600/{state}.json"] = json.dumps(request).encode()

    def go(self, now: datetime.datetime = NOW) -> dict:
        self.seen.clear()
        self.started_at = None
        with httpx.Client(transport=httpx.MockTransport(self.answer), follow_redirects=True) as client:
            credential = types.SimpleNamespace(get_token=lambda scope: self.token(scope))
            call = mod.builder(client, credential, BUILDER)
            return mod.collect(self.raw, self.ledger, self.builds, client, call, now)

    def asked(self) -> list[str]:
        """コンテナに頼んだこと。"""
        return [s for s in self.seen if s.startswith("POST")]


@pytest.fixture
def world(monkeypatch) -> World:
    w = World()
    clock = types.SimpleNamespace(sleep=w.sleep, monotonic=lambda: w.clock)
    monkeypatch.setattr(mod, "time", clock)
    monkeypatch.setattr(egov_law, "PAGE_INTERVAL_SECONDS", 0)
    monkeypatch.setattr(subsidy_source, "PAUSE_SECONDS", 0)
    offices = tuple(
        subsidy_source.Office(key, name, f"https://{key}.subsidy.test/", link="半期")
        for key, name in (("a", "見本省"), ("b", "作例省"))
    )
    monkeypatch.setattr(collect_subsidies, "OFFICES", offices)
    w.add(*ready_rows(LAST_WEEK, raw=w.raw), {"kind": "rs-check", "checked_at": "2027-02-28T03:30:00Z", "ok": True})
    return w


def settled(world: World) -> World:
    """1回動かして、サイトと台帳がそろい、版が1つ合格した状態。"""
    assert world.go()["problems"] == []
    return world


def week(n: int) -> datetime.datetime:
    return NOW + datetime.timedelta(weeks=n)


def check(world: World, at: datetime.datetime, ok: bool = True) -> None:
    world.add({"kind": "rs-check", "checked_at": at.isoformat(), "ok": ok})


# --- 原本を取る ---


def test_new_originals_are_kept_and_a_release_is_built_from_them(world):
    result = world.go()
    assert result["problems"] == []
    assert result["new"] == {"houjin-bangou": 1, "egov-law": 1, "egov-law-data": 1, "subsidy-awards": 2}
    assert world.originals() == [(s, TODAY, "uploaded") for s in refresh.RAW_ITEMS]
    row = next(r for r in world.ledger.rows() if r.get("source") == "houjin-bangou" and r["fetched_on"] == TODAY)
    assert world.raw.data[row["blob"]] == world.zip
    assert (row["requested_url"][-14:], row["etag"], row["byte_size"]) == ("selDlFileNo=21", '"e1"', len(world.zip))
    [request] = world.rows("build-request")
    assert (request["release"], request["writer"], request["reason"]) == (RELEASE, "public-sources", "monthly")
    assert request["inputs"]["houjin-bangou"]["files"]["zenken.zip"]["sha256"] == row["sha256"]
    assert {s: x["fetched_on"] for s, x in request["inputs"].items()} == {
        "houjin-bangou": TODAY, "egov-law": TODAY, "egov-law-data": TODAY, "rs-system": LAST_WEEK,
        "subsidy-awards": TODAY,
    }
    assert world.rows("refresh-run") == [result]
    assert result["build"] == RELEASE
    assert not world.rows("run")  # 政治資金のジョブが、自分の前回と読む


def test_a_quiet_week_only_writes_the_summary(world):
    settled(world)
    before, files = len(world.originals()), len(world.ledger.data)
    check(world, week(1))
    result = world.go(week(1))
    assert (result["problems"], sum(result["new"].values()), result["build"]) == ([], 0, None)
    assert len(world.originals()) == before
    assert len(world.ledger.data) == files + 2  # PCの行と、要約
    assert not any("selDlFileNo" in s or s.startswith("POST") for s in world.seen)
    assert world.seen.count("/download/zenken/index.html") == 0


def test_a_new_number_with_the_same_contents_only_adds_a_row(world):
    settled(world)
    world.number = 22
    check(world, week(5))
    result = world.go(week(5))
    assert (result["problems"], result["new"]["houjin-bangou"], result["build"]) == ([], 0, None)
    assert world.originals()[-1] == ("houjin-bangou", "2027-04-06", "already-there")
    world.go(week(6))
    assert "/download/zenken/index.html" not in world.seen  # 次の週に取り直さない


def test_nothing_is_taken_twice_on_the_same_day(world):
    """同じ日に違う中身が2つあると、版づくりが止まる。"""
    settled(world)
    world.number, world.zip, world.laws = 22, zipped("別の会社"), [{"law_id": "架空3"}]
    result = world.go(NOW + datetime.timedelta(hours=3))
    assert (result["problems"], sum(result["new"].values())) == ([], 0)


@pytest.mark.parametrize(
    ("what", "body", "problem"),
    [
        ("zip", b"<html>old number</html>", "houjin-bangou: not a zip"),
        ("zip", b"PK\x03\x04 cut", "houjin-bangou: not a zip"),
        ("zip", 404, "houjin-bangou: HTTP 404"),
        ("zip", httpx.ReadTimeout("secret-name"), "houjin-bangou: ReadTimeout"),
        ("laws", 503, "egov-law: HTTP 503"),
        ("laws", {"total_count": 5, "count": 0, "laws": []}, "egov-law: IncompleteSnapshotError"),
        ("laws", [], "egov-law: empty"),
        ("laws", b"<html>", "egov-law: JSONDecodeError"),
        ("law_text", {"error": "secret-name"}, "egov-law-data: UnexpectedLawDataResponseError"),
    ],
)
def test_one_failure_does_not_hold_back_the_rest(world, what, body, problem):
    setattr(world, what, body)
    result = world.go()
    assert result["problems"] == [problem]
    assert sum(result["new"].values()) == 4
    assert result["build"] in (RELEASE, "2027-03-02-0601")  # 取り直した分だけ、依頼が遅くなる
    assert world.rows("refresh-run") == [result]


def test_the_zip_is_given_up_while_reading_when_it_is_too_big(world, monkeypatch):
    monkeypatch.setattr(mod, "MAX_ZIP_BYTES", 100)
    assert world.go()["problems"] == ["houjin-bangou: too big"]


def test_a_changed_page_is_a_problem(world, monkeypatch):
    monkeypatch.setattr(houjin_bangou, "SECTION", "別の形式")
    real = world.answer
    world.answer = lambda r: httpx.Response(200, text="<h2>x</h2>") if str(r.url) == houjin_bangou.PAGE_URL else real(r)
    assert world.go()["problems"] == ["houjin-bangou: PageChanged"]


def test_a_server_error_is_tried_again_but_a_refusal_is_not(world):
    answers = [503, httpx.ConnectError("x"), {"law_full_text": {}}]
    real = world._give
    world._give = lambda body: real(answers.pop(0) if body is world.law_text else body)
    assert world.go()["problems"] == []
    world = World()
    world.law_text = 429
    world.go()
    assert sum(s.startswith("/api/2/law_data") for s in world.seen) == 1


def test_what_was_removed_on_request_is_not_put_back(world):
    digest = refresh.hashlib.sha256(world.zip).hexdigest()
    world.add({"action": "removed", "blob": f"houjin-bangou/{digest}"}, name="0.jsonl")
    assert world.go()["problems"] == ["houjin-bangou: removed on request"]
    assert f"houjin-bangou/{digest}" not in world.raw.data


def test_a_store_that_fails_is_a_problem_and_the_rest_goes_on(world, monkeypatch):
    real = mod.put

    def put(box, name, body):
        if name.startswith("houjin-bangou/"):
            raise http_error(500)
        return real(box, name, body)

    monkeypatch.setattr(mod, "put", put)
    result = world.go()
    assert result["problems"] == ["houjin-bangou: HttpResponseError"]
    assert ("houjin-bangou", TODAY, "uploaded") not in world.originals()


# --- PCの生存 ---


@pytest.mark.parametrize(
    ("checks", "problems"),
    [
        ([], ["rs-pc: no good check in 14 days"]),
        ([(-1, True)], []),
        ([(-13, True), (-1, False)], []),
        ([(-14, True)], ["rs-pc: no good check in 14 days"]),
        ([(-1, False)], ["rs-pc: no good check in 14 days"]),
    ],
)
def test_the_pc_is_watched(checks, problems, world):
    world.ledger.data.clear()
    world.add(*ready_rows(LAST_WEEK, raw=world.raw))
    for days, ok in checks:
        check(world, NOW + datetime.timedelta(days=days), ok)
    result = world.go()
    assert result["problems"] == problems
    assert result["build"] == RELEASE  # PCが止まっていても、ほかは続ける


# --- 作るかどうか ---


def inputs(day: str = "2027-01-01", **changed: str) -> dict:
    rows = ready_rows(day)
    for source, tag in changed.items():
        source = source.replace("_", "-")
        if source == "rs-system":
            rows = [r for r in rows if r.get("source") != source and r.get("kind") != "rs-set"]
            rows += [r for r in ready_rows(day, tag) if r.get("source") == source or r.get("kind") == "rs-set"]
        else:
            rows.append(raw_row(source, refresh.RAW_ITEMS[source], tag.encode(), "2027-01-02"))
    return refresh.latest_inputs(rows)


@pytest.mark.parametrize(
    ("now", "days", "reason"),
    [
        (inputs(), 1, None),
        (inputs("2027-02-20"), 100, None),  # 取得日だけが新しい
        (inputs(rs_system="b"), 1, "rs"),
        (inputs(rs_system="b", egov_law="b"), 30, "rs"),
        (inputs(egov_law="b"), 24, None),
        (inputs(egov_law="b"), 25, "monthly"),
        (inputs(houjin_bangou="b"), 25, "monthly"),
    ],
)
def test_when_a_release_is_built(now, days, reason):
    passed = {"inputs": inputs(), "requested_at": (NOW - datetime.timedelta(days=days)).isoformat()}
    assert mod.why_build(now, passed, NOW) == reason


def test_the_first_release_is_built_without_one_to_compare():
    assert mod.why_build(inputs(), None, NOW) == "monthly"


def test_the_newest_passed_release_is_compared(world):
    world.finish("passed", inputs(rs_system="old"), "2027-01-01")
    world.finish("passed", refresh.latest_inputs(refresh.read_ledger(world.ledger)), "2027-02-20")
    assert world.go()["build"] is None  # 法令は変わったが、前の版から25日たっていない


def test_the_same_inputs_that_failed_are_reported_every_week_and_not_built_again(world):
    world.result = "failed"
    result = world.go()
    assert (result["problems"], result["build"]) == (["build: failed"], RELEASE)
    for n in (1, 2):
        check(world, week(n))
        result = world.go(week(n))
        assert result["problems"] == ["build: the same inputs failed before"]
        assert (result["build"], world.asked()) == (None, [])
    world.laws, world.result = [{"law_id": "架空3"}], "passed"  # 原本が変われば、また試す
    check(world, week(3))
    assert world.go(week(3))["problems"] == []


def test_incomplete_or_ambiguous_originals_do_not_start_a_build(world):
    lonely = World()
    assert "build: NotReady rs-system" in lonely.go()["problems"]
    for body in (b"a", b"b"):
        world.add(raw_row("egov-law", "laws.jsonl", body, "2027-03-03"))
    result = world.go()
    assert result["problems"] == ["build: Ambiguous egov-law"]
    assert not world.asked() + lonely.asked() + world.rows("build-request")


# --- 始めて、見届ける ---


def test_the_builder_is_stopped_before_it_is_started(world):
    world.busy = 2
    assert world.go()["problems"] == []
    stop, *starts = [(s.split("@")[0], int(s.split("@")[1])) for s in world.asked()]
    assert stop[0] == "POST /stop"
    assert [name for name, _ in starts] == ["POST /start"] * 3
    assert starts[0][1] - stop[1] >= 10
    assert starts[1][1] - starts[0][1] >= 60


def test_a_builder_that_cannot_be_started_is_a_problem(world):
    world.busy = 99
    result = world.go()
    assert (result["problems"], result["build"]) == (["build: start HTTP 409"], RELEASE)
    assert len(world.asked()) == 1 + mod.BUSY_TRIES
    world.busy = 0  # 結果の無い依頼は、次の週に出し直す
    check(world, week(1))
    assert world.go(week(1))["problems"] == []


def test_a_builder_that_ends_without_a_result_is_a_problem(world):
    world.result = None
    assert world.go()["problems"] == ["build: ended without a result"]
    assert world.clock < 30 * 60


def test_the_state_of_the_previous_run_is_not_mistaken_for_the_end(world):
    """startの直後は、前の回の状態が返りうる。"""
    real = world._arm

    def late(request):
        r = real(request)
        if request.method == "GET" and world.clock - (world.started_at or 0) < 300:
            return httpx.Response(200, json={"properties": {"instanceView": {"state": "Stopped"}}})
        return r

    world._arm = late
    real_put, world._put = world._put, lambda state: None if state == "started" else real_put(state)
    assert world.go()["problems"] == []


def test_a_builder_that_never_ends_is_stopped(world):
    world.after = 10**9
    assert world.go()["problems"] == ["build: timed out"]
    assert [s.split("@")[0] for s in world.asked()] == ["POST /stop", "POST /start", "POST /stop"]
    assert 110 * 60 <= world.clock - world.started_at < 115 * 60


def test_an_unreadable_state_is_not_the_end(world):
    real = world._arm
    world._arm = lambda r: httpx.Response(403, json={"error": "secret-name"}) if r.method == "GET" else real(r)
    assert world.go()["problems"] == []


def failing(world, real, error, times):
    """版づくりが動き出した後に、`times` 回だけ失敗する `real`。"""
    left = [error] * times

    def answer(*args, **kwargs):
        if world.state == "Running" and world.clock - world.started_at >= mod.POLL_SECONDS and left:
            raise left.pop()
        return real(*args, **kwargs)

    return answer


@pytest.mark.parametrize("what", ["list", "token"])
@pytest.mark.parametrize(("times", "problems"), [(1, []), (10**4, ["build: timed out"])])
def test_a_read_that_fails_while_waiting_is_tried_again(world, what, times, problems):
    if what == "list":
        world.builds.list_blobs = failing(world, world.builds.list_blobs, ServiceRequestError("secret-name"), times)
    else:
        world.token = failing(world, world.token, ClientAuthenticationError("secret-name"), times)
    if problems:
        world.after = 10**9
    assert world.go()["problems"] == problems
    if what == "list" and problems:
        assert world.asked()[-1].startswith("POST /stop")


def test_a_request_made_by_hand_while_taking_the_originals_does_not_win(world):
    """コンテナは一番新しい依頼を作る。ジョブの依頼が古いと、待っている版ができない。"""
    real = world.answer

    def answer(request):
        if "selDlFileNo" in request.url.params:
            world.clock += 20 * 60
            at = (NOW + datetime.timedelta(minutes=5)).isoformat()
            world.add({"kind": "build-request", "release": "2027-03-02-0605", "requested_at": at, "inputs": inputs()})
        return real(request)

    world.answer = answer
    result = world.go()
    assert (result["problems"], result["build"]) == ([], "2027-03-02-0620")


def test_a_build_that_is_still_running_is_waited_for_and_not_stopped(world):
    """手で頼んだ版が動いている間に始めると、止めてしまう。"""
    asked_at = (NOW - datetime.timedelta(minutes=30)).isoformat()
    hand = {"kind": "build-request", "release": "2027-03-02-0530", "requested_at": asked_at, "inputs": inputs()}
    world.add(hand)
    world.state = "Running"
    real = world.sleep

    def sleep(seconds):
        real(seconds)
        world.builds.data["2027-03-02-0530/passed.json"] = json.dumps(hand).encode()

    mod.time.sleep = sleep
    result = world.go()
    assert (result["problems"], result["build"], world.asked()) == ([], "2027-03-02-0530", [])


def test_a_build_that_died_can_be_tried_again_soon(world):
    world.result = None
    world.go()
    world.result = "passed"
    result = world.go(NOW + datetime.timedelta(minutes=40))
    assert (result["problems"], result["build"]) == ([], "2027-03-02-0640")


# --- 出力と入口 ---


@pytest.fixture
def azure(world, monkeypatch):
    """`main` を、置き場とコンテナの代役につなぐ。"""
    from azure import identity

    names = {"raw": world.raw, "ledger": world.ledger, "builds": world.builds}
    used = []

    def credential(**kwargs):
        used.append(kwargs)
        return types.SimpleNamespace(get_token=lambda scope: types.SimpleNamespace(token="t"))

    monkeypatch.setattr(identity, "ManagedIdentityCredential", credential)
    monkeypatch.setattr(identity, "AzureCliCredential", credential)
    monkeypatch.setattr(mod, "boxes", lambda url, cred, *wanted: tuple(names[n] for n in wanted))
    real = httpx.Client
    monkeypatch.setattr(
        mod.httpx, "Client", lambda **kwargs: real(transport=httpx.MockTransport(world.answer), **kwargs)
    )
    for name in ("ORIGINALS_ACCOUNT_URL", "BUILDS_ACCOUNT_URL", "AZURE_CLIENT_ID"):
        monkeypatch.setenv(name, "secret-name")
    monkeypatch.setenv("BUILDER_ID", BUILDER)
    return used


# --- 補助金 ---


def test_the_files_of_subsidies_are_kept_as_one_set(world):
    summary = settled(world).go(week(1))
    assert summary["new"]["subsidy-awards"] == 0  # 同じ中身なら、一式を書き足さない
    assert len(world.rows("subsidy-set")) == 1
    first = world.rows("refresh-run")[0]
    assert first["new"]["subsidy-awards"] == 2
    assert [(e["ministry"], e["fiscal_year"], e["period"], e["rows"]) for e in world.subsidy_index()] == [
        ("見本省", 2025, "上半期", 10), ("作例省", 2025, "上半期", 1),
    ]  # fmt: skip
    request = refresh.latest_request(refresh.read_ledger(world.ledger))
    assert len(request["inputs"]["subsidy-awards"]["files"]) == 3


@pytest.mark.parametrize(("files", "problem"), [
    (403, "HTTP 403"),
    ({}, "PageChanged"),
    ({"1.xlsx": ("令和7年度上半期", b"<html>")}, "Unreadable"),
    ({"1.xlsx": ("令和7年度上半期", book(row()))}, "FewerRows"),
])  # fmt: skip
def test_the_last_files_are_used_when_an_office_cannot_be_read(world, files, problem):
    before = settled(world).subsidy_index()
    world.subsidies["a"] = files
    world.subsidies["b"]["2.xlsx"] = ("令和7年度下半期", book(row(no=number(21))))
    summary = world.go(week(1))
    assert summary["problems"] == [f"subsidy-awards a: {problem}"]
    after = world.subsidy_index()
    assert [e for e in after if e["office"] == "a"] == [e for e in before if e["office"] == "a"]
    # 前からある資料の取得日は、新しくしない
    [old] = {e["fetched_on"] for e in before}
    assert sorted(e["fetched_on"] for e in after if e["office"] == "b") == [old, world.subsidy_set()["fetched_on"]]
    assert old < world.subsidy_set()["fetched_on"]


def test_an_office_that_failed_the_first_time_is_left_out(world):
    world.subsidies["a"] = 403
    assert world.go()["problems"] == ["subsidy-awards a: HTTP 403"]
    assert [e["office"] for e in world.subsidy_index()] == ["b"]


def test_a_release_is_built_even_if_no_subsidy_can_be_read(world):
    world.subsidies = {"a": 403, "b": 403}
    summary = world.go()
    assert (summary["build"], world.subsidy_set()) == (RELEASE, None)
    assert summary["problems"] == ["subsidy-awards: NothingTaken"]


def test_the_same_file_under_two_accounts_has_no_account(world):
    body = book(row(account=None))
    world.subsidies["b"] = {
        "1.xlsx": ("令和7年度上半期", body), "2.xlsx": ("令和7年度上半期", body),
    }  # fmt: skip
    world.go()
    [entry] = [e for e in world.subsidy_index() if e["office"] == "b"]
    assert entry["account"] == ""


@pytest.mark.parametrize(("title", "account"), [
    ("一般会計(EXCEL : 21KB)", "一般会計"), ("食料安定供給特別会計(EXCEL：21KB)", "食料安定供給特別会計"),
    ("上半期（4月から9月）", ""), ("EXCEL", ""), ("", ""),
])  # fmt: skip
def test_the_account_is_read_from_the_link(title, account):
    assert collect_subsidies.account_in(title) == account


def test_a_subsidy_file_removed_on_request_is_not_put_back(world):
    settled(world)
    [entry] = [e for e in world.subsidy_index() if e["office"] == "b"]
    blob = f"subsidy-awards/{entry['file']}"
    world.add({"action": "removed", "blob": blob})
    del world.raw.data[blob]
    assert world.go(week(1))["problems"] == ["subsidy-awards: removed on request"]
    assert blob not in world.raw.data
    assert [e["office"] for e in world.subsidy_index()] == ["a"]


def test_the_output_has_only_counts_and_kinds(world, azure, monkeypatch, capsys):
    assert mod.main([], NOW) == 0
    assert azure == [{"client_id": "secret-name"}]
    world.zip, world.number, world.law_text = b"<html>", 23, 404
    assert mod.main([], week(1)) == 1
    monkeypatch.setattr(mod, "boxes", lambda *a: (_ for _ in ()).throw(http_error(403)))
    assert mod.main([]) == 1
    monkeypatch.setenv("BUILDER_ID", "")
    assert mod.main([]) == 1
    out = capsys.readouterr()
    assert out.out.splitlines() == ["new 5, problems 0, build yes", "new 0, problems 2, build no"]
    assert out.err.splitlines() == ["stopped: HttpResponseError", "stopped: a setting is missing"]
    everything = out.out + out.err + json.dumps(world.rows("refresh-run"), ensure_ascii=False)
    assert "secret" not in everything
    assert "架空" not in everything


def test_a_request_by_hand_starts_and_does_not_wait(world, azure, capsys):
    assert mod.main(["--request-only"], NOW) == 0
    [request] = world.rows("build-request")
    assert (request["writer"], request["reason"]) == ("owner", "manual")
    assert request["inputs"] == refresh.latest_inputs(refresh.read_ledger(world.ledger))
    assert [name.rpartition("-")[2] for name in world.ledger.data][-1] == "owner.jsonl"
    assert [s.split("@")[0] for s in world.seen] == ["POST /stop", "POST /start"]
    assert not world.originals()
    assert "secret" not in str(capsys.readouterr())


@pytest.mark.parametrize("args", [[], ["--request-only"]])
def test_an_id_changed_by_the_shell_is_refused_before_anything_is_written(world, azure, monkeypatch, capsys, args):
    """Git Bashは、`/` で始まる値を手元のパスに変える。依頼の行だけが残ると困る。"""
    monkeypatch.setenv("BUILDER_ID", f"C:/x{BUILDER}")
    before = dict(world.ledger.data)
    assert mod.main(args, NOW) == 1
    assert world.ledger.data == before
    assert capsys.readouterr().err == "stopped: BUILDER_ID is not a resource id\n"


def test_it_runs_with_only_the_parts_in_the_collector_image():
    code = (
        "import sys\n"
        "for m in ('rdflib', 'linkml', 'pyshacl', 'fastapi'): sys.modules[m] = None\n"
        "import jgkg.collect_public_sources"
    )
    subprocess.run([sys.executable, "-c", code], check=True)
