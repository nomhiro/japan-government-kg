"""scripts/send-rs.py の検査。ネットワークにもAzureにも出ない。"""

import datetime
import importlib.util
import io
import json
import shutil
import subprocess
import types
import zipfile
from pathlib import Path

import httpx
import pytest
from fake_box import Box, http_error, ready_rows

from jgkg import refresh
from jgkg.connectors.rs_system import filename_for, url_for
from jgkg.originals import sha256

_SPEC = importlib.util.spec_from_file_location(
    "send_rs", Path(__file__).resolve().parents[1] / "scripts" / "send-rs.py"
)
mod = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(mod)

# UTCではまだ3日。日付は日本時間で付ける
NOW = datetime.datetime(2027, 1, 3, 20, 0, tzinfo=datetime.UTC)


def zipped(text: str) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr(zipfile.ZipInfo("a.csv"), text)
    return out.getvalue()


class Site:
    """公式サイトの代役。置いていないファイルには、本物と同じくHTTP 200のHTMLを返す。"""

    def __init__(self, *years: int):
        self.files: dict[str, bytes] = {}
        self.etag_of: dict[str, str] = {}
        self.asked: list[str] = []
        self.refused = ""
        for year in years:
            for group in mod.GROUPS:
                self.publish(group, year, "first")

    def publish(self, group: str, year: int, text: str | bytes, etag: str | None = None) -> None:
        url = str(httpx.URL(url_for(group, year)))
        self.files[url] = text if isinstance(text, bytes) else zipped(f"{group} {year} {text}")
        self.etag_of[url] = etag or f'"{sha256(self.files[url])[:8]}"'

    def client(self) -> httpx.Client:
        def answer(req: httpx.Request) -> httpx.Response:
            self.asked.append(req.method)
            url = str(req.url)
            if url not in self.files:
                status = 503 if self.refused and self.refused in url else 200
                return httpx.Response(status, headers={"content-type": "text/html", "etag": '"h"'}, content=b"<html>")
            headers = {"content-type": "application/zip", "etag": self.etag_of[url]}
            return httpx.Response(200, headers=headers, content=self.files[url])

        return httpx.Client(transport=httpx.MockTransport(answer))


def known(site: Site, raw: Box, *years: int, etag: str | None = None) -> Box:
    """`site` の今の中身を、2026-12-30に取った台帳。"""
    rows = []
    for year in years:
        for group in mod.GROUPS:
            url = str(httpx.URL(url_for(group, year)))
            digest = sha256(site.files[url])
            raw.data[f"rs-system/{digest}"] = site.files[url]
            rows.append({
                "source": "rs-system", "item": filename_for(group, year), "sha256": digest,
                "byte_size": len(site.files[url]), "fetched_on": "2026-12-30", "blob": f"rs-system/{digest}",
                "etag": etag or site.etag_of[url],
            })
    files = {r["item"]: {k: r[k] for k in ("sha256", "byte_size", "etag")} for r in rows}
    if etag:
        files = {item: {k: v for k, v in f.items() if k != "etag"} for item, f in files.items()}
    rows.append({"kind": "rs-set", "fetched_on": "2026-12-30", "years": list(years), "files": files})
    box = Box()
    box.data["20261231T000000Z.jsonl"] = "".join(json.dumps(r) + "\n" for r in rows).encode()
    return box


@pytest.fixture
def world():
    site, raw = Site(2025, 2026), Box()
    return site, raw, known(site, raw, 2025, 2026)


def run(site: Site, raw: Box, ledger: Box) -> dict:
    check = mod.run(raw, ledger, site.client(), NOW, interval=0)
    assert ledger.rows()[-1] == check | {"kind": "rs-check", "writer": "rs-pc", "checked_at": NOW.isoformat()}
    return check


def latest(ledger: Box) -> dict:
    return refresh.latest_rs_set(refresh.read_ledger(ledger))


def test_nothing_is_downloaded_while_the_etags_are_the_same(world):
    site, raw, ledger = world
    before = len(ledger.data)
    check = run(site, raw, ledger)
    assert (check["ok"], check["changed"], check["problems"]) == (True, False, [])
    assert site.asked == ["HEAD"] * 18
    assert len(ledger.data) == before + 1


def test_one_changed_file_fetches_every_year_again_on_one_date(world):
    site, raw, ledger = world
    site.publish("payee_payment_information", 2025, "second")
    assert run(site, raw, ledger)["changed"] is True
    rs_set = latest(ledger)
    assert (rs_set["fetched_on"], rs_set["years"]) == ("2027-01-04", [2025, 2026])
    assert set(rs_set["files"]) == {*refresh.rs_items([2025, 2026]), *refresh.rs_extra_items([2025, 2026])}
    new = [r for r in ledger.rows() if r.get("runner") == "rs-pc"]
    assert len(new) == 12
    assert {r["fetched_on"] for r in new} == {"2027-01-04"}
    for row in new:
        assert sha256(raw.data[row["blob"]]) == row["sha256"] == rs_set["files"][row["item"]]["sha256"]
    # 次の回は、もう変わっていない
    site.asked.clear()
    assert run(site, raw, ledger)["changed"] is False
    assert "GET" not in site.asked


def test_the_same_contents_keep_the_date_and_only_learn_the_etags():
    site, raw = Site(2025, 2026), Box()
    ledger = known(site, raw, 2025, 2026, etag="不明")
    before = latest(ledger)
    assert run(site, raw, ledger)["changed"] is False
    after = latest(ledger)
    assert after["fetched_on"] == "2026-12-30"
    assert {i: f["sha256"] for i, f in after["files"].items()} == {i: f["sha256"] for i, f in before["files"].items()}
    assert all(f["etag"].startswith('"') for f in after["files"].values())
    assert not [r for r in ledger.rows() if r.get("runner") == "rs-pc"]
    site.asked.clear()
    run(site, raw, ledger)
    assert "GET" not in site.asked


def test_the_table_of_items_is_added_to_a_set_that_does_not_have_it(world):
    site, raw, ledger = world
    rows = ledger.rows()
    for item in refresh.rs_extra_items([2025, 2026]):
        del rows[-1]["files"][item]
    ledger.data = {"20261231T000000Z.jsonl": "".join(json.dumps(r) + "\n" for r in rows).encode()}
    before = refresh.rs_key(refresh.latest_inputs(rows + _others()))
    assert run(site, raw, ledger)["changed"] is True
    assert set(latest(ledger)["files"]) >= set(refresh.rs_extra_items([2025, 2026]))
    assert refresh.rs_key(refresh.latest_inputs(ledger.rows() + _others())) == before


def _others() -> list[dict]:
    return [r for r in ready_rows("2026-12-30") if r.get("source") in refresh.RAW_ITEMS]


@pytest.mark.parametrize("out", [0, 5, 6])
def test_the_next_year_counts_only_when_all_six_are_out(world, out):
    site, raw, ledger = world
    for group in mod.GROUPS[:out]:
        site.publish(group, 2027, "first")
    check = run(site, raw, ledger)
    assert (check["ok"], check["changed"]) == (True, out == 6)
    assert latest(ledger)["years"] == ([2025, 2026, 2027] if out == 6 else [2025, 2026])


def _page_instead_of_zip(site):
    del site.files[str(httpx.URL(url_for("budget_summary", 2025)))]


def _next_year_refused(site):
    site.refused = "/2027/"


def _broken_zip(site):
    site.publish("budget_summary", 2026, b"PK\x03\x04 broken")


def _empty_zip(site):
    site.publish("budget_summary", 2026, b"PK\x05\x06" + bytes(18))


def _not_a_zip(site):
    site.publish("budget_summary", 2026, b"<html>")


@pytest.mark.parametrize("spoil", [_page_instead_of_zip, _next_year_refused, _broken_zip, _empty_zip, _not_a_zip])
def test_what_cannot_be_read_is_told_and_nothing_is_stored(world, spoil):
    site, raw, ledger = world
    stored, before = dict(raw.data), latest(ledger)
    spoil(site)
    check = run(site, raw, ledger)
    assert (check["ok"], check["changed"], len(check["problems"])) == (False, False, 1)
    assert raw.data == stored
    assert latest(ledger) == before


def test_without_a_known_set_it_only_tells(world):
    site, raw, _ = world
    assert run(site, raw, Box())["problems"] == ["NotReady"]
    assert site.asked == []


def test_an_original_removed_on_request_is_not_put_back(world):
    site, raw, ledger = world
    gone = next(r["blob"] for r in ledger.rows() if r.get("item") == filename_for("project_summary", 2025))
    ledger.data["20261231T000001Z.jsonl"] = json.dumps({"action": "removed", "blob": gone}).encode()
    del raw.data[gone]
    site.publish("budget_summary", 2026, "second")
    assert run(site, raw, ledger)["problems"] == ["Removed"]
    assert gone not in raw.data


def test_what_was_removed_before_the_newest_set_is_not_put_back(world):
    """一番新しい `rs-set` に無い物でも、消した印があれば置き直さない。"""
    site, raw, ledger = world
    site.publish("budget_summary", 2026, "gone")
    digest = sha256(site.files[str(httpx.URL(url_for("budget_summary", 2026)))])
    ledger.data["20261231T000001Z.jsonl"] = json.dumps({"action": "removed", "blob": f"rs-system/{digest}"}).encode()
    assert run(site, raw, ledger)["problems"] == ["Removed"]
    assert f"rs-system/{digest}" not in raw.data


def test_a_set_is_not_written_unless_every_original_is_stored(world, monkeypatch):
    site, raw, ledger = world
    before = latest(ledger)
    site.publish("budget_summary", 2026, "second")
    kept = []

    def put(box, name, body):
        if len(kept) == 9:
            raise http_error(500)
        kept.append(name)
        return "uploaded"

    monkeypatch.setattr(mod, "put", put)
    assert run(site, raw, ledger)["problems"] == ["HttpResponseError"]
    assert latest(ledger) == before


@pytest.mark.parametrize("broken", [False, True])
def test_the_exit_code_and_the_log_do_not_name_the_store(world, monkeypatch, tmp_path, capsys, broken):
    site, raw, ledger = world

    def refuse():
        raise http_error(403)

    if broken:
        monkeypatch.setattr(ledger, "list_blobs", refuse)
        monkeypatch.setattr(ledger, "get_blob_client", lambda name: refuse())
    monkeypatch.setattr(refresh, "boxes", lambda url, credential, *names: (raw, ledger))
    monkeypatch.setattr(mod, "httpx", types.SimpleNamespace(
        Client=lambda **_: site.client(), HTTPTransport=lambda **_: None,
    ))
    monkeypatch.setattr(mod.run, "__defaults__", (0,))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert mod.main(["--originals", "secret-account-name"]) == int(broken)
    log = (tmp_path / "jgkg-refresh" / "send-rs.log").read_text(encoding="utf-8")
    said = capsys.readouterr().out
    assert "secret-account-name" not in log + said
    assert ("HttpResponseError" if broken else "changed False, problems []") in log


def test_the_task_script_can_be_read_by_the_powershell_of_windows():
    """BOMが無いと、Windows PowerShell 5.1は日本語を読み違えて、構文の誤りで止まる。"""
    script = Path(_SPEC.origin).with_name("register-rs-task.ps1").read_bytes()
    assert script.startswith(b"\xef\xbb\xbf")


SHELL = shutil.which("pwsh") or shutil.which("powershell")


@pytest.mark.skipif(not SHELL, reason="PowerShellが無い")
@pytest.mark.parametrize(
    ("branch", "changed", "option", "registers", "says"),
    [
        ("main", False, "", True, ""),
        ("work", False, "", False, "main でない"),
        ("main", True, "", False, "コミットしていない変更"),
        ("work", True, "-WhatIf", False, "main でない"),
    ],
)
def test_the_task_is_registered_only_from_a_clean_main(tmp_path, branch, changed, option, registers, says):
    """登録したフォルダのコードが、所有者の資格で毎週動く。本物のタスクには触れない。"""
    script = tmp_path / "scripts" / "register-rs-task.ps1"
    script.parent.mkdir()
    shutil.copy(Path(_SPEC.origin).with_name(script.name), script)

    def git(*args):
        who = ("-c", "user.name=example", "-c", "user.email=example@example.test")
        subprocess.run(["git", "-C", str(tmp_path), *who, *args], check=True, capture_output=True)

    git("init", "-b", branch)
    git("add", ".")
    git("commit", "-m", "x")
    if changed:
        (tmp_path / "new.py").touch()
    names = ("Register-ScheduledTask", "uv", *(f"New-ScheduledTask{n}" for n in ("Action", "Trigger", "Principal", "SettingsSet")))
    fakes = "".join(f"function {n} {{ '{n} called' | Write-Host }}; " for n in names)
    r = subprocess.run(
        [SHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
         f"[Console]::OutputEncoding = [Text.UTF8Encoding]::new(); {fakes}& '{script}' -Originals exampleaccount {option}"],
        capture_output=True, encoding="utf-8", errors="replace", check=False,
    )  # fmt: skip
    said = r.stdout + r.stderr
    assert ("Register-ScheduledTask called" in said) is registers, said
    assert ("uv called" in said) is registers
    assert (r.returncode == 0) is (registers or option != "")
    assert says in said
