"""scripts/review-kg.py の検査。AzureにもGitHubにも出ない。名前は全部、架空の物である。"""

import gzip
import importlib.util
import io
import json
import sys
import tempfile
from pathlib import Path

import pytest
from fake_box import Box

from jgkg.config import get_settings

_SPEC = importlib.util.spec_from_file_location(
    "review_kg", Path(__file__).resolve().parents[1] / "scripts" / "review-kg.py"
)
mod = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(mod)

R = "2027-01-05-0600"


@pytest.fixture(autouse=True)
def folder(monkeypatch, tmp_path):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    return tmp_path


def stores(was_shown=(), listed="", **more):
    builds, review, settings = Box(), Box(), Box()
    settings.data["withheld-names.txt"] = listed.encode("utf-8-sig")
    version = settings.get_blob_client("withheld-names.txt").download_blob().properties.etag
    builds.data[f"{R}/passed.json"] = json.dumps({"withheld_list_version": version} | more).encode()
    builds.data[f"{R}/kg.nq.gz"] = kg("見本団体")
    review.data[f"{R}/names.json"] = json.dumps({
        "new_shown": [
            {"kind": "name", "value": "見本団体𠮷"},
            {"kind": "text", "value": "見本の\n説明"},
            {"kind": "project", "value": "見本事業"},
        ],
        "withheld": ["見本太郎"],
        "was_shown_now_withheld": list(was_shown),
    }).encode()
    return builds, review, settings


def test_the_lists_are_shown_and_the_copy_is_kept_on_this_pc(capsys, folder):
    assert mod.show_release(*stores(), R) == 0
    said = capsys.readouterr().out
    for line in ("新しく出る名前 1件", "見本の 説明", "見本事業", "今回伏せた元の名前 1件", "見本太郎", "承認してよい"):
        assert line in said
    assert len(list(folder.glob("jgkg-review-*/names.json"))) == 1


def test_a_name_outside_the_windows_code_page_can_be_printed(monkeypatch):
    out = io.TextIOWrapper(io.BytesIO(), encoding="cp932")
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(mod.refresh, "boxes", lambda *_: stores())
    assert mod.main([R, "--builds", "exampleaccount"]) == 0
    out.flush()
    assert "見本団体𠮷" in out.buffer.getvalue().decode("utf-8")


def test_a_list_of_names_changed_after_the_build_stops_the_approval(capsys):
    builds, review, settings = stores()
    settings.data["withheld-names.txt"] = "見本次郎\n".encode()
    assert mod.show_release(builds, review, settings, R) == 1
    assert "承認しない" in capsys.readouterr().out
    # 版を作った側が記録していなくても、同じとはみなさない
    assert mod.show_release(*stores(withheld_list_version=None), R) == 1


@pytest.mark.parametrize("name", [None, "failed", "started"])
def test_a_release_that_did_not_pass_is_not_shown(capsys, name):
    builds, review, settings = stores()
    if name != "failed":
        del builds.data[f"{R}/passed.json"]
    if name:
        builds.data[f"{R}/{name}.json"] = json.dumps({"stage": "checks", "error": "ValueError"}).encode()
    assert mod.show_release(builds, review, settings, R) == 1
    said = capsys.readouterr().out
    assert "承認しない" in said and "見本" not in said


def kg(value: str, graph: str = "rs-system/2026-12-30", term: str = "prefLabel") -> bytes:
    literal = value.replace('"', '\\"')
    line = f'<urn:s> <https://example.test/{term}> "{literal}" <{get_settings().base_uri}/graph/{graph}> .\n'
    return gzip.compress(line.encode())


def published(monkeypatch, files: dict[str, bytes]) -> None:
    """公開済みの版の代役。"""

    def gh(*args):
        if args[1] == "list":
            assert "--exclude-drafts" in args
            return "\n".join(files) + "\n"
        assert args[1] == "download"
        Path(args[args.index("--dir") + 1], "kg.nq.gz").write_bytes(files[args[2]])
        return ""

    monkeypatch.setattr(mod, "_gh", gh)


def to_draft(said: str) -> list[str]:
    return [line.split()[3] for line in said.splitlines() if "gh release edit" in line]


@pytest.mark.parametrize("entry", ['見本"三郎"', {"kind": "name", "value": '見本"三郎"'}])
def test_every_published_release_with_a_newly_withheld_name_is_listed(monkeypatch, capsys, entry):
    files = {
        "r1": kg('見本"三郎" ほか'), "r2": kg("別の見本"), "r3": kg('見本"三郎"'), "r4": kg('見本"三郎"', "houjin-bangou/x"),
        "r5": kg('見本"三郎"', term="projectName"),
    }
    published(monkeypatch, files)
    mod.show_release(*stores(was_shown=[entry]), R)
    assert to_draft(capsys.readouterr().out) == ["r1", "r3", "r5"]


def test_a_requested_name_is_searched_by_itself_even_when_the_sentence_changed(monkeypatch, capsys):
    """文が変わると、伏せた文の全体では古い版が見つからない。"""
    company = kg("見本太郎商事株式会社")
    published(monkeypatch, {
        "r1": kg("見本太郎による講演の運営", term="role"),
        "r2": kg("見本 太郎による調査", term="flowNote"),
        "r3": kg("株式会社見本太郎"),
        "r4": kg("別の見本"),
        "r5": company,  # 新しい版にも同じ物が出る。下書きに戻しても、隠せない
        "r6": kg("作例集の作成", term="role"),  # 2文字の名前と重なるだけの、別の語
    })
    builds, review, settings = stores(listed="見本太郎\r\n作例\r\n")
    builds.data[f"{R}/kg.nq.gz"] = company
    assert mod.show_release(builds, review, settings, R) == 0
    said = capsys.readouterr().out
    assert to_draft(said) == ["r1", "r2", "r3"]
    assert "見本太郎商事株式会社" in said


def test_the_newest_state_is_told_in_words(capsys):
    ledger, builds = Box(), Box()
    mod.show_state(ledger, builds)
    assert "まだ動いていない" in capsys.readouterr().out

    def job(finished, problems):
        return {"kind": "refresh-run", "finished": finished, "problems": problems, "new": {}, "build": None}

    rows = [
        job("2026-12-28T21:09:00+00:00", ["old"]),
        job("2027-01-04T21:09:00+00:00", ["egov-law: HTTPError"]),
        {"kind": "rs-check", "checked_at": "2027-01-04T03:30:00+00:00", "ok": False, "changed": False, "problems": ["CannotCheck"]},
        {"kind": "build-request", "release": "2027-01-12-0600", "requested_at": "2027-01-11T21:00:00+00:00"},
    ]
    ledger.data["a.jsonl"] = "".join(json.dumps(r) + "\n" for r in rows).encode()
    builds.data[f"{R}/failed.json"] = b'{"stage": "checks", "error": "ValueError"}'
    builds.data["2026-12-31-0900/passed.json"] = b"{}"
    mod.show_state(ledger, builds)
    assert capsys.readouterr().out.splitlines() == [
        "取得ジョブ: 2027-01-05 06:09 に終わった。問題 1件",
        "  egov-law: HTTPError",
        "PCの確認: 2027-01-04 12:30 失敗 CannotCheck",
        "版 2027-01-12-0600: 依頼したが、まだ始まっていない",
        "版 2027-01-05-0600: 失敗(段 checks、ValueError)",
        "版 2026-12-31-0900: 合格",
    ]


def test_the_stores_are_named_by_the_option_or_the_environment(monkeypatch):
    asked = []
    monkeypatch.setattr(mod.refresh, "boxes", lambda url, credential, *names: asked.append((url, names)) or stores())
    monkeypatch.setenv("BUILDS_ACCOUNT_URL", "https://example.test")
    assert mod.main([R]) == 0
    account = "exampleaccount"
    assert mod.main([R, "--builds", account]) == 0
    names = ("builds", "review", "settings")
    assert asked == [("https://example.test", names), (f"https://{account}.blob.core.windows.net", names)]
    monkeypatch.delenv("ORIGINALS_ACCOUNT_URL", raising=False)
    with pytest.raises(SystemExit):
        mod.main([])
