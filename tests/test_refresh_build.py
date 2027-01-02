"""自動の版づくりの検査。ネットワークにもAzureにも出ず、版づくりの道具は偽物に替える。"""
import datetime
import hashlib
import importlib.util
import json
import signal
from pathlib import Path

import pytest
from fake_box import Box, ready_rows

from jgkg import collect_public_sources, lake, refresh, refresh_build, refresh_checks
from jgkg.config import get_settings

RELEASE = "2027-01-05-0601"
COMMIT = "c" * 40
SECRET = "見本　太郎"  # 作り物の氏名


class World:
    """置き場の代役と、道具の代役。"""

    def __init__(self, tmp_path: Path):
        self.raw, self.ledger, self.builds, self.review, self.settings = (Box() for _ in range(5))
        self.settings.data["withheld-names.txt"] = b""
        self.rows = ready_rows("2026-12-30", raw=self.raw)
        self.work = tmp_path / "work"
        self.work.mkdir()
        self.commands: list[list[str]] = []
        self.break_at = ""

    def request(self, **changes) -> dict:
        row = {
            "kind": "build-request", "writer": "owner", "release": RELEASE, "reason": "manual",
            "requested_at": "2027-01-04T21:01:00+00:00", "inputs": refresh.latest_inputs(self.rows),
        }  # fmt: skip
        return {**row, **changes}

    def go(self, *requests: dict) -> bool:
        lines = [json.dumps(row) for row in [*self.rows, *requests]]
        self.ledger.data["20270104T210100Z-owner.jsonl"] = "\n".join(lines).encode()
        with (self.work / "log.txt").open("ab") as log:
            return refresh_build.build_latest(
                self.raw, self.ledger, self.builds, self.review, self.settings, self.work, log
            )

    def tool(self, build, cmd: list[str]) -> None:
        """build.sh と publish の代わり。成果物を置き、氏名の入った出力をログに書く。"""
        self.commands.append(cmd)
        build.log.write(f"output {SECRET}\n".encode())
        name = "build" if "scripts/build.sh" in cmd else "publish"
        if name == self.break_at:
            raise RuntimeError(SECRET)
        if name == "build":
            assert Path(build.env["JGKG_WITHHELD_NAMES_FILE"]).read_bytes() == b""
            Path(build.env["JGKG_WITHHELD_RECORD_FILE"]).write_text(json.dumps([SECRET]), encoding="utf-8")
            build.out.mkdir(parents=True)
            (build.out / "tdb2.tar.gz").write_bytes(b"index")
            (build.out / "manifest.json").write_text(json.dumps({
                "release": RELEASE, "created_on": "2027-01-05", "jena_version": "6.2.0", "sha256": "x",
                "byte_size": 5, "triple_count": 1, "git_commit": COMMIT, "git_dirty": False, "graphs": [], "sources": {},
            }), encoding="utf-8")  # fmt: skip
        else:
            (build.out / "kg.nq.gz").write_bytes(b"kg")
            (build.out / "RELEASE_NOTES.md").write_bytes(b"notes")

    def result(self, box: Box, name: str) -> dict:
        return json.loads(box.data[f"{RELEASE}/{name}"])


@pytest.fixture
def world(tmp_path, monkeypatch):
    for key in ("LAKE_DIR", "QUARANTINE_DIR"):
        monkeypatch.setenv(f"JGKG_{key}", str(tmp_path / key.lower()))
    monkeypatch.chdir(tmp_path)
    get_settings.cache_clear()
    world = World(tmp_path)
    monkeypatch.setattr(refresh_build, "_commit", lambda: COMMIT)
    monkeypatch.setattr(refresh_build.Build, "tool", lambda build, cmd: world.tool(build, cmd))
    monkeypatch.setattr(
        refresh_checks, "check", lambda out, withheld, *rest: ({"release": RELEASE}, {"withheld": [*withheld]})
    )
    before = signal.getsignal(signal.SIGTERM)
    yield world
    signal.signal(signal.SIGTERM, before)
    get_settings.cache_clear()


def names(box: Box) -> set[str]:
    return {name.removeprefix(f"{RELEASE}/") for name in box.data}


def test_a_request_becomes_a_passed_release(world, capfd):
    assert world.go(world.request())
    assert list(world.builds.data)[-1] == f"{RELEASE}/passed.json", "合格の印は最後に置く"
    assert names(world.builds) == {
        "started.json", "kg.nq.gz", "tdb2.tar.gz", "manifest.json", "RELEASE_NOTES.md", "report.json",
        "passed.json",
    }  # fmt: skip
    assert names(world.review) == {"names.json", "log.txt"}
    passed = world.result(world.builds, "passed.json")
    assert passed["inputs"] == world.request()["inputs"] and passed["git_commit"] == COMMIT
    assert passed["requested_at"] == "2027-01-04T21:01:00+00:00" and passed["withheld_list_version"]
    assert passed["assets"]["kg.nq.gz"]["byte_size"] == 2
    assert world.result(world.review, "names.json") == {"withheld": [SECRET]}
    # 氏名を含みうる道具の出力は、所有者だけが読むログにだけ残る
    out = "".join(capfd.readouterr())
    assert "太郎" not in out and "stage: upload" in out
    assert not any("太郎" in body.decode() for body in world.builds.data.values())
    assert "太郎" in world.review.data[f"{RELEASE}/log.txt"].decode()


def _script(name: str):
    path = Path(__file__).resolve().parents[1] / "scripts" / name
    spec = importlib.util.spec_from_file_location(path.stem.replace("-", "_"), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_part_reads_what_the_part_before_it_wrote(world, monkeypatch, tmp_path, capsys):
    """依頼 → 版づくり → 公開 → 所有者の確認 → 次の週の判定を、書いた物をそのまま渡してつなぐ。"""
    now = datetime.datetime(2027, 1, 4, 21, 1, tzinfo=datetime.UTC)
    inputs = refresh.latest_inputs(world.rows)
    assert collect_public_sources.request_build(world.ledger, "owner", "manual", inputs, now) == RELEASE
    old, new = refresh_checks.Contents(), refresh_checks.Contents(strings={("name", "見本の会社")})
    monkeypatch.setattr(refresh_checks, "check", lambda out, withheld, *rest: (
        {"release": RELEASE, "kg": new.summary(), "fuseki_memory_mb": 953}, refresh_checks.names(old, new, withheld)
    ))  # fmt: skip
    monkeypatch.setattr(refresh_build, "_peak_memory_mb", lambda: 332)  # Linuxでだけ測れる。件数ではない
    assert world.go()

    release_kg = _script("release-kg.py")

    def blob(command: str, *args: str) -> bytes:
        if command == "list":
            return json.dumps(list(world.builds.data)).encode()
        Path(args[args.index("--file") + 1]).write_bytes(world.builds.data[args[args.index("--name") + 1]])
        return b""

    monkeypatch.setattr(release_kg, "_blob", blob)
    monkeypatch.setattr(release_kg, "tag_exists", lambda release: False)
    monkeypatch.setattr(release_kg, "published", lambda: ("2026-12-31-x", "a" * 40))
    monkeypatch.setattr(release_kg, "is_ancestor", lambda old, new: True)
    found = release_kg.pick("")
    assert (found["release"], found["git_commit"]) == (RELEASE, COMMIT)
    monkeypatch.setenv("RELEASE", RELEASE)
    monkeypatch.setenv("PASSED_SHA256", found["passed_sha256"])
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
    assert release_kg.fetch(tmp_path / "assets") == 0
    assert dict(release_kg.counts(world.result(world.builds, "report.json"))) == {"kg.laws": 0, "kg.corporations": 0}

    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    assert _script("review-kg.py").show_release(world.builds, world.review, world.settings, RELEASE) == 0
    said = capsys.readouterr().out
    assert "見本の会社" in said and SECRET.split()[0] in said

    [result] = refresh.read_results(world.builds)
    assert collect_public_sources.why_build(inputs, result["body"], now + datetime.timedelta(days=60)) is None


def test_the_build_gets_the_dates_of_the_request(world):
    world.go(world.request())
    command = " ".join(world.commands[0])
    assert "--source houjin-bangou=2026-12-30" in command and "--source rs-system=2026-12-30" in command
    assert f"--out-dir data/artifact/{RELEASE}" in command and "--previous-release" not in command
    saved = {s.path.name for s in lake.list_snapshots("rs-system")}
    assert saved == set(refresh.rs_items([2025, 2026]))


def test_the_same_request_runs_only_once(world, capfd):
    assert world.go(world.request())
    before = dict(world.builds.data)
    assert world.go(world.request())
    assert len(world.commands) == 2 and world.builds.data == before
    assert "already started" in capfd.readouterr().out


def test_a_lost_reply_is_not_taken_for_another_run(world):
    world.builds.lost_reply = True
    assert world.go(world.request())
    assert "passed.json" in names(world.builds)


def test_no_request_does_nothing(world):
    assert world.go()
    assert not world.builds.data


def test_an_odd_release_name_is_refused(world):
    with pytest.raises(ValueError, match="版の名前"):
        world.go(world.request(release="../x"))
    assert not world.builds.data


@pytest.mark.parametrize("stage", ["build", "publish"])
def test_a_failure_leaves_the_stage_and_the_log(world, capfd, stage, tmp_path):
    held = tmp_path / "quarantine_dir" / "2026" / "bad.nq"
    held.parent.mkdir(parents=True)
    held.write_bytes(b"held")
    world.break_at = stage
    assert not world.go(world.request())
    assert world.result(world.builds, "failed.json") == {
        "release": RELEASE, "stage": stage, "error": "RuntimeError", "git_commit": COMMIT,
        "inputs": world.request()["inputs"],
    }  # fmt: skip
    assert names(world.builds) == {"started.json", "failed.json"}
    assert names(world.review) == {"log.txt", "quarantine/2026/bad.nq"}
    assert "太郎" not in "".join(capfd.readouterr())


def test_a_failure_of_the_log_does_not_hide_the_result(world):
    world.break_at = "build"
    world.review.data[f"{RELEASE}/log.txt"] = b"another"
    assert not world.go(world.request())
    assert "failed.json" in names(world.builds)


def test_the_list_of_names_to_withhold_must_exist(world):
    world.settings.data.clear()
    assert not world.go(world.request())
    assert world.result(world.builds, "failed.json")["stage"] == "inputs"
    assert not world.commands


def _other_body(world: World, inputs: dict) -> None:
    world.raw.data[f"egov-law/{inputs['egov-law']['files']['laws.jsonl']['sha256']}"] = b"other"


def _odd_file_name(world: World, inputs: dict) -> None:
    files = inputs["egov-law"]["files"]
    files["../laws.jsonl"] = files.pop("laws.jsonl")


def _missing_source(world: World, inputs: dict) -> None:
    del inputs["egov-law-data"]


def _add_subsidies(world: World, inputs: dict, name: str = "") -> str:
    bodies = {"index.json": b'{"files": []}'}
    bodies[name or hashlib.sha256(b"x").hexdigest()] = b"x"
    files = {n: {"sha256": hashlib.sha256(b).hexdigest(), "byte_size": len(b)} for n, b in bodies.items()}
    world.raw.data |= {f"subsidy-awards/{f['sha256']}": bodies[n] for n, f in files.items()}
    inputs["subsidy-awards"] = {"fetched_on": "2027-01-02", "files": files}
    return list(files)[1]


def test_a_request_with_subsidies_puts_them_in_the_lake(world):
    request = world.request()
    file = _add_subsidies(world, request["inputs"])
    assert world.go(request)
    assert "--source subsidy-awards=2027-01-02" in " ".join(world.commands[0])
    assert {s.path.name for s in lake.list_snapshots("subsidy-awards")} == {"index.json", file}


def _odd_subsidy_file(world: World, inputs: dict) -> None:
    _add_subsidies(world, inputs, "../x")


@pytest.mark.parametrize("spoil", [_other_body, _odd_file_name, _missing_source, _odd_subsidy_file])
def test_originals_that_do_not_match_the_request_stop_the_build(world, spoil):
    request = world.request()
    spoil(world, request["inputs"])
    assert not world.go(request)
    assert world.result(world.builds, "failed.json")["error"] == "ValueError"
    assert not world.commands


def test_running_out_of_time_still_leaves_the_result(world, monkeypatch):
    def out_of_time(*args):
        refresh_build._stop(signal.SIGTERM, None)

    monkeypatch.setattr(refresh_checks, "check", out_of_time)
    assert not world.go(world.request())
    failed = world.result(world.builds, "failed.json")
    assert (failed["stage"], failed["error"]) == ("checks", "TimeoutError")
    assert signal.getsignal(signal.SIGTERM) == signal.SIG_IGN


def test_the_entry_shows_only_the_kind_of_error(monkeypatch, capfd):
    monkeypatch.setattr(signal, "signal", lambda *args: None)
    monkeypatch.setenv("AZURE_CLIENT_ID", "架空のID")
    monkeypatch.delenv("ORIGINALS_ACCOUNT_URL", raising=False)
    assert refresh_build.main() == 1
    assert capfd.readouterr().err.strip() == "stopped: KeyError"
