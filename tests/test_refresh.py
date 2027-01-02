"""自動化の共通部品の検査。ネットワークにもAzureにも出ない。"""
import datetime
import json
import re
import subprocess
import sys
import types
from pathlib import Path

import pytest
from fake_box import Box, raw_row, ready_rows

from jgkg import collect_political_funds, refresh
from jgkg.originals import MAX_BYTES

NOW = datetime.datetime(2027, 1, 4, 21, 0, 5, tzinfo=datetime.UTC)


def ledger(**files: list[dict]) -> Box:
    """`名前=行の一覧` から台帳を作る。名前の順が、書いた順になる。"""
    box = Box()
    for name, rows in files.items():
        box.data[f"{name}.jsonl"] = "".join(json.dumps(r) + "\n" for r in rows).encode()
    return box


def law(body: bytes, day: str) -> dict:
    return raw_row("egov-law", "laws.jsonl", body, day)


def test_rs_is_the_five_kinds_the_pipeline_reads():
    assert [name[:3] for name in refresh.rs_items([2026])] == ["1-2", "2-1", "1-3", "5-1", "5-2"]


def test_it_runs_with_only_the_parts_in_the_collector_image():
    code = (
        "import sys\n"
        "for m in ('rdflib', 'linkml', 'pyshacl', 'fastapi'): sys.modules[m] = None\n"
        "import jgkg.refresh"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_removed_and_withheld_originals_are_not_read():
    old, gone = law(b"old", "2027-01-01"), law(b"gone", "2027-01-02")
    kept_out = law(b"no", "2027-01-03") | {"result": "withheld"}
    # 消した印は、元の行より前の名前のファイルにあっても効く
    box = ledger(a=[{"action": "removed", "blob": gone["blob"]}], b=[old, gone, kept_out, {"kind": "rs-check"}])
    box.data["note.txt"] = b"not a ledger"
    assert refresh.read_ledger(box) == [old, {"kind": "rs-check"}]


def test_inputs_are_the_newest_of_each_source():
    rows = ready_rows("2027-01-01", "a")
    new = law(b"new", "2027-01-08")
    others = [
        raw_row("egov-law", "sample.jsonl", b"x", "2027-01-09"),
        raw_row("rs-system-api", "laws.jsonl", b"y", "2027-01-09"),
    ]
    inputs = refresh.latest_inputs([new, new, *rows, *others])
    assert list(inputs) == ["houjin-bangou", "egov-law", "egov-law-data", "rs-system"]
    assert inputs["egov-law"] == {
        "fetched_on": "2027-01-08",
        "files": {"laws.jsonl": {"sha256": new["sha256"], "byte_size": 3}},
    }
    assert inputs["houjin-bangou"]["fetched_on"] == "2027-01-01"
    assert len(inputs["rs-system"]["files"]) == 10
    assert {frozenset(f) for f in inputs["rs-system"]["files"].values()} == {frozenset({"sha256", "byte_size"})}


def test_subsidies_and_the_table_of_items_are_used_only_when_they_are_there():
    rows = ready_rows("2027-01-01")
    base = refresh.latest_inputs(rows)
    index = raw_row("subsidy-awards", "index.json", b"{}", "2027-01-08")
    file = raw_row("subsidy-awards", "f" * 64, b"x", "2027-01-08")
    whole = {"kind": "subsidy-set", "fetched_on": "2027-01-08", "files": {r["item"]: r for r in (index, file)}}
    found = refresh.latest_inputs([*rows, index, file, whole])
    assert set(found) - set(base) == {"subsidy-awards"}
    assert refresh.rs_key(found) == refresh.rs_key(base)
    with pytest.raises(refresh.NotReady):  # 一式の原本が1つ足りない
        refresh.latest_inputs([*rows, index, whole])

    tables = [raw_row("rs-system", item, b"t", "2027-01-01") for item in refresh.rs_extra_items([2025, 2026])]
    rows[-1]["files"] |= {r["item"]: r for r in tables}
    found = refresh.latest_inputs([*tables, *rows])
    assert len(found["rs-system"]["files"]) == 12
    # 予算科目の表だけが増えても、急いで版を作らない
    assert refresh.rs_key(found) == refresh.rs_key(base)
    assert refresh.input_key(found) != refresh.input_key(base)


def test_two_different_originals_on_the_newest_day_stop():
    rows = ready_rows("2027-01-01")
    with pytest.raises(refresh.Ambiguous):
        refresh.latest_inputs([*rows, law(b"b", "2027-01-08"), law(b"c", "2027-01-08")])
    # 古い日の食い違いは、台帳を直せないので、いつまでも止めない
    refresh.latest_inputs([*rows, law(b"b", "2027-01-08"), law(b"c", "2027-01-08"), law(b"d", "2027-01-15")])


def test_the_later_rs_set_of_the_same_day_is_used():
    first, second = ready_rows("2027-01-01", "a"), ready_rows("2027-01-01", "b")
    raw_rows = [r for r in first if r.get("source") != "rs-system"]
    rows = [*raw_rows, *(r for r in first + second if r.get("source") == "rs-system"), first[-1], second[-1]]
    assert refresh.latest_rs_set(rows) == second[-1]
    assert refresh.rs_key(refresh.latest_inputs(rows)) == refresh.rs_key(refresh.latest_inputs(second))


def _no_rs_set(rows):
    rows.pop()


def _one_file_short(rows):
    rows[-1]["files"].popitem()


def _strange_name(rows):
    rows[-1]["files"]["../x.zip"] = rows[-1]["files"].popitem()[1]


def _no_year(rows):
    rows[-1] |= {"years": [], "files": {}}


def _original_removed(rows):
    del rows[-2]


def _no_houjin(rows):
    del rows[0]


@pytest.mark.parametrize(
    "spoil", [_no_rs_set, _one_file_short, _strange_name, _no_year, _original_removed, _no_houjin]
)
def test_an_incomplete_set_is_not_ready(spoil):
    rows = ready_rows("2027-01-01")
    refresh.latest_inputs(rows)
    spoil(rows)
    with pytest.raises(refresh.NotReady):
        refresh.latest_inputs(rows)


def test_the_keys_follow_the_contents_and_not_the_dates():
    base = refresh.latest_inputs(ready_rows("2027-01-01"))
    later = refresh.latest_inputs(ready_rows("2027-02-01"))
    assert (refresh.input_key(base), refresh.rs_key(base)) == (refresh.input_key(later), refresh.rs_key(later))
    law_changed = refresh.latest_inputs([*ready_rows("2027-01-01"), law(b"new", "2027-01-08")])
    assert refresh.input_key(law_changed) != refresh.input_key(base)
    assert refresh.rs_key(law_changed) == refresh.rs_key(base)
    rs_changed = refresh.latest_inputs(ready_rows("2027-01-01", "b"))
    assert refresh.rs_key(rs_changed) != refresh.rs_key(base)


def test_the_latest_request_is_chosen_by_its_time():
    def request(release: str, at: str) -> dict:
        return {"kind": "build-request", "release": release, "requested_at": at}

    early, late = request("a", "2027-01-04T21:00:00Z"), request("b", "2027-01-04T21:00:00.5+00:00")
    assert refresh.latest_request([late, early, {"kind": "rs-check"}]) == late
    assert refresh.latest_request([early, request("c", early["requested_at"])])["release"] == "c"
    assert refresh.latest_request([]) is None


def test_a_release_is_named_in_japan_time():
    assert refresh.new_release_name(NOW) == "2027-01-05-0600"
    with pytest.raises(ValueError):
        refresh.new_release_name(NOW.replace(tzinfo=None))


def test_results_of_each_release():
    box = Box()
    for name in (
        "r1/started.json", "r1/passed.json", "r1/manifest.json", "r2/started.json", "r2/failed.json",
        "r3/started.json", "r4/kg.nq.gz", "r5/passed.json", "r5/failed.json",
    ):
        box.data[name] = json.dumps({"from": name}).encode()
    assert [(r["release"], r["state"], r["body"]["from"]) for r in refresh.read_results(box)] == [
        ("r1", "passed", "r1/passed.json"),
        ("r2", "failed", "r2/failed.json"),
        ("r3", "started", "r3/started.json"),
        ("r5", "failed", "r5/failed.json"),
    ]


@pytest.mark.parametrize("status", [409, 403])
def test_rows_written_in_the_same_second_are_both_kept_in_order(status):
    box = Box(status)
    rows = [{"kind": "rs-set", "n": 1}, {"kind": "rs-check", "n": 2}, {"kind": "rs-check", "n": 3}]
    names = [refresh.add_rows(box, "rs-pc", [row], now=NOW) for row in rows]
    assert names == [f"20270104T21000{n}Z-rs-pc.jsonl" for n in (5, 6, 7)]
    assert refresh.read_ledger(box) == rows


def test_rows_that_would_break_the_ledger_are_refused():
    box = Box()
    for writer, row in (("rs-pc", {"kind": "run"}), ("someone", {"kind": "rs-check"})):
        with pytest.raises(ValueError):
            refresh.add_rows(box, writer, [row])
    assert refresh.add_rows(box, "owner", []) is None
    assert box.data == {}


def test_the_new_rows_do_not_change_what_the_political_funds_job_reads():
    run = {"kind": "run", "collector": "political-funds-reports", "started": "2027-01-02T21:00:00+00:00", "pending": ["x"]}
    box = ledger(a=[run])
    kinds = ("rs-set", "rs-check", "refresh-run", "build-request")
    refresh.add_rows(box, "public-sources", [{"kind": k, "started": "2027-01-04"} for k in kinds])
    refresh.add_rows(box, "public-sources", ready_rows("2027-01-04"))
    read = collect_political_funds.Ledger(box, "x")
    assert (read.last_run, read.known) == (run, {})


def test_the_boxes_send_in_one_piece_and_come_back_in_order(monkeypatch):
    asked = {}

    class Service:
        def __init__(self, url, **options):
            asked.update(options, url=url)

        def get_container_client(self, name):
            return name

    monkeypatch.setitem(sys.modules, "azure.storage", types.ModuleType("azure.storage"))
    monkeypatch.setitem(sys.modules, "azure.storage.blob", types.SimpleNamespace(BlobServiceClient=Service))
    assert refresh.boxes("https://example.test", None, "raw", "ledger") == ("raw", "ledger")
    assert (asked["url"], asked["max_single_put_size"]) == ("https://example.test", MAX_BYTES)


def test_originals_access_covers_every_source():
    """源を足したのに、置き場の権限を足し忘れると、取得ジョブも版づくりも403で止まる。"""
    bicep = (Path(__file__).parents[1] / "infra/refresh/originals-access.bicep").read_text(encoding="utf-8")
    collected = set(re.findall(r"\\'([a-z-]+)/\*\\'", re.search(r"^var collected = .*$", bicep, re.MULTILINE)[0]))
    built = set(re.findall(r"\\'([a-z-]+)/\*\\'", re.search(r"^var built = .*$", bicep, re.MULTILINE)[0]))
    assert collected == {*refresh.RAW_ITEMS, refresh.SUBSIDY_SOURCE}
    assert built == {refresh.RS_SOURCE}
