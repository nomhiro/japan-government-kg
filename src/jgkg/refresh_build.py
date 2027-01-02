"""台帳の一番新しい依頼から版を1つ作り、検査して、非公開の置き場に置く。

版づくりのコンテナ(docker/builder-entry.sh)が、main を取ったフォルダの中で動かす。

- 依頼1つにつき1回だけ動く。`builds/<版>/started.json` を置けなければ、何もせずに終わる。
- 成否は `passed.json` か `failed.json` で伝える。どちらも最後に、または失敗したときに置く。
- 標準出力と標準エラーには、段の名前と例外の種類だけを出す。道具の出力は氏名を含みうるので、
  全部ログに書き、`review`(所有者だけが読む)に置く。
"""
import datetime
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import traceback
import uuid
from pathlib import Path

from jgkg import lake, refresh, refresh_checks
from jgkg.build import MANIFEST_NAME, file_sha256, read_manifest
from jgkg.config import get_settings
from jgkg.originals import put, sha256
from jgkg.publish import KG_NQ_GZ_NAME, NOTES_NAME
from jgkg.serve import TARBALL_NAME

RELEASE_NAME = re.compile(r"\d{4}-\d{2}-\d{2}-\d{4}")
ALLOWED_ITEMS = {source: {item} for source, item in refresh.RAW_ITEMS.items()} | {
    refresh.RS_SOURCE: set(refresh.rs_items(range(2024, 2100)))
    | set(refresh.rs_extra_items(range(2024, 2100)))
}
WITHHELD_NAMES = "withheld-names.txt"
REPORT_NAME = "report.json"
ASSETS = (KG_NQ_GZ_NAME, TARBALL_NAME, MANIFEST_NAME, NOTES_NAME, REPORT_NAME)


def _json(value: dict) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _now() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat()


def _commit() -> str:
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()


def _peak_memory_mb() -> int | None:
    """今までに動かした道具のうち、一番大きかった物のメモリ。"""
    try:
        import resource
    except ImportError:  # Windowsには無い
        return None
    return resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss // 1024


def restore(raw, inputs: dict) -> None:
    """依頼にある原本だけを下ろし、照合してレイクに置く。

    台帳は複数の書き手が書けるので、源とファイル名は、決めた物のほかを断る。
    """
    if set(inputs) - {refresh.SUBSIDY_SOURCE} != set(ALLOWED_ITEMS):
        raise ValueError("依頼の源がそろっていない")
    for source, group in inputs.items():
        day = datetime.date.fromisoformat(group["fetched_on"])
        known = refresh.is_subsidy_item if source == refresh.SUBSIDY_SOURCE else ALLOWED_ITEMS[source].__contains__
        if not group["files"] or not all(map(known, group["files"])):
            raise ValueError("依頼に知らないファイル名がある")
        for item, file in group["files"].items():
            body = raw.get_blob_client(f"{source}/{file['sha256']}").download_blob().readall()
            if len(body) != file["byte_size"] or sha256(body) != file["sha256"]:
                raise ValueError("原本の中身が台帳と違う")
            lake.save(source, day, item, body)


class Build:
    """1つの版を作る。`run()` は、合格なら True を返す。"""

    def __init__(self, raw, builds, review, settings, request: dict, commit: str, work: Path, log):
        self.raw, self.builds, self.review, self.settings = raw, builds, review, settings
        self.request, self.commit, self.work, self.log = request, commit, work, log
        self.release = request["release"]
        self.out = Path("data/artifact") / self.release
        self.record = work / "withheld.json"
        self.env = {
            **os.environ,
            "JGKG_WITHHELD_NAMES_FILE": str(work / WITHHELD_NAMES),
            "JGKG_WITHHELD_RECORD_FILE": str(self.record),
        }
        self.stage = ""

    def enter(self, stage: str) -> None:
        self.stage = stage
        print(f"stage: {stage}", flush=True)
        self.log.write(f"\n==== {stage} {_now()}\n".encode())
        self.log.flush()

    def tool(self, cmd: list[str]) -> None:
        subprocess.run(cmd, check=True, env=self.env, stdout=self.log, stderr=subprocess.STDOUT)

    def put(self, box, name: str, body: bytes) -> None:
        put(box, f"{self.release}/{name}", body)

    def run(self) -> bool:
        try:
            self._run()
            return True
        except Exception as exc:  # noqa: BLE001 どの失敗でも、結果とログを置いて終わる
            print(f"failed: {self.stage}: {type(exc).__name__}", flush=True)
            self.log.write(traceback.format_exc().encode("utf-8", "replace"))
            self._leave_failure(exc)
            return False

    def _run(self) -> None:
        self.enter("inputs")
        # 空でもよいが、無ければ止まる。無いまま作ると、外した名前が黙って戻る
        listed = self.settings.get_blob_client(WITHHELD_NAMES).download_blob()
        (self.work / WITHHELD_NAMES).write_bytes(listed.readall())
        list_version = listed.properties.version_id or listed.properties.etag
        inputs = self.request["inputs"]
        restore(self.raw, inputs)

        self.enter("build")
        self.tool([
            "bash", "scripts/build.sh",
            *(arg for s, group in inputs.items() for arg in ("--source", f"{s}={group['fetched_on']}")),
            "--include-all-corporations", "--corporations-scope", "payees", "--out-dir", self.out.as_posix(),
        ])  # fmt: skip
        peak = _peak_memory_mb()

        self.enter("checks")
        withheld = set(json.loads(self.record.read_text(encoding="utf-8")))
        report, names = refresh_checks.check(self.out, withheld, self.work, self.tool, self.log)
        (self.out / REPORT_NAME).write_bytes(_json({**report, "peak_memory_mb": peak}))

        self.enter("publish")  # dry-run。伏せるべき名前が残っていないことも、ここで確かめる
        self.tool([sys.executable, "-m", "jgkg.publish", self.out.as_posix()])

        self.enter("upload")
        self.put(self.review, "names.json", _json(names))
        for name in ASSETS:
            self.put(self.builds, name, (self.out / name).read_bytes())
        self._put_log()
        self.put(self.builds, "passed.json", _json({
            "release": self.release,
            "requested_at": self.request["requested_at"],
            "finished_at": _now(),
            "git_commit": read_manifest(self.out / MANIFEST_NAME).git_commit,
            "inputs": inputs,
            "assets": {
                name: {"sha256": file_sha256(self.out / name), "byte_size": (self.out / name).stat().st_size}
                for name in ASSETS
            },
            "withheld_list_version": list_version,
        }))  # fmt: skip

    def _put_log(self) -> None:
        self.log.flush()
        self.put(self.review, "log.txt", Path(self.log.name).read_bytes())

    def _leave_failure(self, exc: Exception) -> None:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)  # 後始末を、時間切れの合図で飛ばさない
        quarantine = Path(get_settings().quarantine_dir)
        failed = {
            "release": self.release, "stage": self.stage, "error": type(exc).__name__,
            "inputs": self.request.get("inputs"), "git_commit": self.commit,
        }
        # 時間が足りなくても結果は伝わるように、結果を先に置く。1つの失敗で残りをやめない
        steps = [lambda: self.put(self.builds, "failed.json", _json(failed)), self._put_log]
        steps += [
            lambda path=path: self.put(
                self.review, f"quarantine/{path.relative_to(quarantine).as_posix()}", path.read_bytes()
            )
            for path in sorted(quarantine.rglob("*")) if path.is_file()
        ]
        for step in steps:
            try:
                step()
            except Exception as error:  # noqa: BLE001
                print(f"not left: {type(error).__name__}", flush=True)


def build_latest(raw, ledger, builds, review, settings, work: Path, log) -> bool:
    """一番新しい依頼の版を作る。することが無ければ True、失敗なら False。"""
    request = refresh.latest_request(refresh.read_ledger(ledger))
    if request is None:
        print("no request", flush=True)
        return True
    if not RELEASE_NAME.fullmatch(request["release"]):
        raise ValueError("版の名前の形が違う")
    commit = _commit()
    # 毎回違う中身にする。置けたのに応答だけ失われたときと、前の回が置いた物とを見分けるため
    started = {"release": request["release"], "started_at": _now(), "git_commit": commit, "run": uuid.uuid4().hex}
    try:
        put(builds, f"{request['release']}/started.json", _json(started))
    except ValueError:
        print("already started", flush=True)
        return True
    return Build(raw, builds, review, settings, request, commit, work, log).run()


def _stop(signum, frame) -> None:
    """時間切れの合図を例外にする。failed.json とログを置いてから終わるため。"""
    raise TimeoutError


def main() -> int:
    signal.signal(signal.SIGTERM, _stop)
    try:
        from azure.identity import ManagedIdentityCredential

        credential = ManagedIdentityCredential(client_id=os.environ["AZURE_CLIENT_ID"])
        raw, ledger = refresh.boxes(os.environ["ORIGINALS_ACCOUNT_URL"], credential, "raw", "ledger")
        builds, review, settings = refresh.boxes(
            os.environ["BUILDS_ACCOUNT_URL"], credential, "builds", "review", "settings"
        )
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            log_path = os.environ.get("JGKG_BUILD_LOG") or f"{folder}/log.txt"
            with open(log_path, "ab") as log:
                ok = build_latest(raw, ledger, builds, review, settings, Path(folder), log)
    except Exception as exc:  # noqa: BLE001 例外の文には置き場の名前が入りうるので、種類だけを出す
        print(f"stopped: {type(exc).__name__}", file=sys.stderr)
        return 1
    print("done" if ok else "not passed", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
