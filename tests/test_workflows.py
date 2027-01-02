"""GitHub Actionsのワークフロー定義が壊れていないことを検査する(裁定B83)。

**このテストはローカルでしか役に立たない。** ワークフローのYAMLがパース
できないとき、GitHubはジョブを1つも起動せずにrunをfailureにする——つまり
`ci.yml` が壊れていれば、この検査自体もCIでは走らない。

だから存在意義はpush前にある: 2026-09-02、引用符なしのステップ名に
`: `(コロン+空白)が入った1行で `ci.yml` がパース不能になり、
ローカルのゲート(pytest・ruff・base_uri・build・サイト検査)はすべて緑の
まま通り、CIは**何も測らずに**失敗した。ローカルにワークフローYAMLを
読む検査が1つも無かったのが原因(再発欠陥7: 単体では真、合成で偽)。
"""

import re
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_DIR = REPO_ROOT / ".github" / "workflows"

# ステップに書ける鍵。ここに無い鍵が現れたら、引用符の抜けで
# `name: A(1): B` が入れ子のマッピングに化けた可能性を疑う
# (ハードなパースエラーにならず、構造だけ静かに壊れる場合がある)。
ALLOWED_STEP_KEYS = frozenset(
    {
        "name",
        "id",
        "if",
        "uses",
        "with",
        "run",
        "env",
        "shell",
        "working-directory",
        "continue-on-error",
        "timeout-minutes",
    }
)


def _workflow_files() -> list[Path]:
    files = sorted(p for p in WORKFLOW_DIR.iterdir() if p.suffix in {".yml", ".yaml"})
    assert files, f"ワークフローが1つも無い: {WORKFLOW_DIR}"
    return files


@pytest.mark.parametrize("path", _workflow_files(), ids=lambda p: p.name)
def test_workflow_parses_as_yaml(path: Path) -> None:
    """YAMLとしてパースできること。

    パースできないとCIはジョブを1つも起動せず、**何も測らずに**失敗する。
    """
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:  # pragma: no cover - 壊れたときだけ通る
        pytest.fail(f"{path.name} がYAMLとしてパースできない:\n{exc}")

    assert isinstance(doc, dict), f"{path.name} の最上位がマッピングでない"
    jobs = doc.get("jobs")
    assert isinstance(jobs, dict) and jobs, f"{path.name} に jobs が無い"


@pytest.mark.parametrize("path", _workflow_files(), ids=lambda p: p.name)
def test_workflow_steps_have_only_known_keys(path: Path) -> None:
    """各ステップの鍵が既知の集合に収まること。

    引用符の抜けは、ハードなパースエラーにならずに
    `name:` の値が入れ子のマッピングに化ける形で構造を静かに壊すことがある。
    そのとき未知の鍵が現れる。
    """
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    checked = 0
    for job_name, job in doc["jobs"].items():
        for i, step in enumerate(job.get("steps") or []):
            assert isinstance(step, dict), f"{path.name} {job_name}[{i}] がマッピングでない"
            unknown = set(step) - ALLOWED_STEP_KEYS
            assert not unknown, (
                f"{path.name} の {job_name}[{i}] に未知の鍵 {sorted(unknown)}"
                f" —— 引用符の抜けを疑うこと(name: の値に ': ' が入っていないか)"
            )
            assert "uses" in step or "run" in step, (
                f"{path.name} の {job_name}[{i}] に uses も run も無い"
            )
            checked += 1
    # 空虚にしない: 実際にステップを見たことを保証する
    assert checked >= 3, f"{path.name} で検査したステップが {checked} 件しかない"


# サイトの配信だけは、environment ではなく main の枝を信頼している(裁定B131)
SIGNS_IN_WITHOUT_ENVIRONMENT = {("ci.yml", "deploy")}


def _signing_in() -> list[tuple[str, dict, dict]]:
    """Azureにサインインできる(id-token: write)ジョブの、(ファイル名, 全体, {名前: ジョブ})。"""
    found = []
    for path in _workflow_files():
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        jobs = {
            name: job
            for name, job in doc["jobs"].items()
            if "id-token" in (job.get("permissions", doc.get("permissions")) or {})
        }
        if jobs:
            found.append((path.name, doc, jobs))
    assert {"ci.yml", "originals-watch.yml", "release-kg.yml"} <= {name for name, _, _ in found}
    return found


def _steps(doc: dict) -> list[dict]:
    return [step for job in doc["jobs"].values() for step in job["steps"]]


def test_actions_are_pinned_where_a_workflow_signs_in() -> None:
    """タグは後から別の物を指しうる。サインインするワークフローは、40桁のコミットで固定する。"""
    loose = [
        f"{name}: {step['uses']}"
        for name, doc, _ in _signing_in()
        for step in _steps(doc)
        if "uses" in step and not re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", step["uses"])
    ]
    assert not loose


def test_jobs_that_sign_in_name_an_environment() -> None:
    """environment を付け忘れると、承認も枝の制限も効かず、信頼の主体も変わる。"""
    forgotten = {
        (name, job_name)
        for name, _, jobs in _signing_in()
        for job_name, job in jobs.items()
        if not job.get("environment")
    }
    assert forgotten == SIGNS_IN_WITHOUT_ENVIRONMENT


def _release_kg() -> dict:
    return yaml.safe_load((WORKFLOW_DIR / "release-kg.yml").read_text(encoding="utf-8"))


def test_unapproved_releases_never_reach_a_public_store() -> None:
    """公開リポジトリの artifact と cache は、ほかの人が読める。承認の前の版を置かない。"""
    for step in _steps(_release_kg()):
        uses, given = step.get("uses", ""), step.get("with", {})
        assert not re.search(r"artifact|/cache", uses), uses
        assert "cache" not in given
        if uses.startswith("astral-sh/setup-uv@"):  # 何も書かないと cache を使う
            assert given["enable-cache"] is False
        if uses.startswith("actions/checkout@"):
            assert given["persist-credentials"] is False


def test_only_the_approved_job_can_deploy_and_only_the_last_can_publish() -> None:
    doc = _release_kg()
    jobs = doc["jobs"]
    assert doc["permissions"] == {}
    assert {name: job["environment"] for name, job in jobs.items()} == {
        "look": "kg-builds", "deploy": "kg-release", "publish": "kg-builds",
    }
    assert [n for n, job in jobs.items() if job["permissions"]["contents"] == "write"] == ["publish"]
    # 出力が空のまま進むと、版が無い日にも承認を求める
    assert "needs.look.outputs.release != ''" in jobs["deploy"]["if"]
    assert "deploy" in jobs["publish"]["needs"]
    # 書き込みの権限を持つジョブでは、外の部品を入れず、イメージも作らない
    text = " ".join(str(step) for step in jobs["publish"]["steps"])
    assert not re.search(r"\buv\b|setup-uv|docker", text)


def test_the_published_index_is_unpacked_with_locked_parts() -> None:
    """承認の後に本番へ出す索引を展開する段で、その日のPyPIの物を入れない。"""
    dockerfile = (WORKFLOW_DIR.parents[1] / "docker" / "serve.Dockerfile").read_text(encoding="utf-8")
    code = re.sub(r"(?m)^#.*$", "", dockerfile).replace("\\\n", " ")
    installed = re.findall(r"pip install(?: --[\w-]+)*([^&\n]*)", code)
    assert [i.strip() for i in installed] == ["uv==0.7.20"]
    assert "uv sync --frozen" in code


def test_inputs_are_never_pasted_into_a_command() -> None:
    """`run:` に式を直接書くと、入力の中身がコマンドとして動く。環境変数で渡す。"""
    pasted = [step["run"] for step in _steps(_release_kg()) if "${{" in step.get("run", "")]
    assert not pasted
