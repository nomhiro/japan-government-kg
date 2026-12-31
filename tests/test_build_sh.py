"""`scripts/build.sh` の、dockerを使わない経路(`JGKG_NATIVE_JENA=1`)の検査。

`uv` と `tdb2.tdbloader` は偽物に替える。版づくりのイメージの中でだけ使う経路なので、
LinuxとGitのbashで動くことを見る。
"""
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "build.sh"
BASH = shutil.which("bash") if os.name != "nt" else shutil.which("bash", path=r"C:\Program Files\Git\bin")

pytestmark = pytest.mark.skipif(BASH is None, reason="bashが無い")

FAKE = {
    # 段の代わりに、呼ばれた段の名前を残し、パイプラインの成果物だけを置く
    "uv": """#!/bin/sh
echo "$*" | head -1 >> calls.txt
case "$*" in
  *jgkg.pipeline*)
    mkdir -p data/artifact/v1
    echo '<s> <p> <o> <g> .' > data/artifact/v1/kg.nq ;;
esac
""",
    "tdb2.tdbloader": """#!/bin/sh
echo "tdbloader" >> calls.txt
[ "$1" = --loc ] && [ -s "$3" ] || exit 1
[ -z "$(ls "$2")" ] || { echo "前の索引が残っている"; exit 1; }
mkdir "$2/Data-0001" && echo x > "$2/Data-0001/nodes.dat"
""",
    "docker": "#!/bin/sh\necho docker >> calls.txt\nexit 1\n",
    "git": "#!/bin/sh\n[ \"$1\" = rev-parse ] && echo abc\nexit 0\n",
}


@pytest.fixture
def repo(tmp_path):
    for folder in ("scripts", "bin", "tmp"):
        (tmp_path / folder).mkdir()
    shutil.copy(SCRIPT, tmp_path / "scripts" / "build.sh")
    fakes = {f"bin/{name}": body for name, body in FAKE.items()}
    for name, body in {**fakes, "scripts/generate-schema.sh": "#!/bin/sh\n"}.items():
        (tmp_path / name).write_text(body, encoding="utf-8", newline="\n")
        (tmp_path / name).chmod(0o755)
    return tmp_path


def build(repo: Path, **env: str) -> subprocess.CompletedProcess:
    # PATHはbashの中で足す。Windowsの形のパスを、そのままPATHに入れない
    return subprocess.run(
        [BASH, "-c", 'PATH="$PWD/bin:$PATH" TMPDIR="$PWD/tmp" exec bash scripts/build.sh "$@"', "build",
         "--source", "houjin-bangou=2026-08-23", "--out-dir", "data/artifact/v1"],
        cwd=repo, env={**os.environ, "JENA_VERSION": "6.2.0", **env},
        capture_output=True, text=True, encoding="utf-8", check=False,
    )  # fmt: skip


def calls(repo: Path) -> str:
    path = repo / "calls.txt"
    return path.read_text(encoding="utf-8") if path.exists() else ""


def test_the_native_path_builds_the_index_without_docker(repo):
    done = build(repo, JGKG_NATIVE_JENA="1", JGKG_JENA_VERSION="6.2.0")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "docker" not in calls(repo)
    with tarfile.open(repo / "data/artifact/v1/tdb2.tar.gz") as tar:
        assert {name.split("/")[0] for name in tar.getnames()} == {"tdb2"}
        assert "tdb2/Data-0001/nodes.dat" in tar.getnames()
    assert "TDB2展開後サイズ: " in done.stdout
    assert not list((repo / "tmp").iterdir()), "索引の作業場所が残っている"


@pytest.mark.parametrize("installed", ["6.1.0", ""])
def test_another_version_of_jena_stops_before_the_pipeline(repo, installed):
    done = build(repo, JGKG_NATIVE_JENA="1", JGKG_JENA_VERSION=installed)
    assert done.returncode != 0
    assert calls(repo) == ""


def test_docker_is_still_the_default(repo):
    done = build(repo, JGKG_NATIVE_JENA="")
    assert done.returncode != 0
    assert "docker" in calls(repo) and "tdbloader" not in calls(repo)
