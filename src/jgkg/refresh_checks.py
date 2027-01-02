"""自動で作った版を、合格にしてよいか確かめる。公開中の版と比べ、実際に動かして引く。

新旧の件数は、どちらも kg.nq から同じ数え方で出す(公開中の版には、パイプラインの報告が
無いため)。増えた分は止めず、報告に書く。所有者が読んで承認する。

ここの出力(呼んだ道具の出力も)は、所有者だけが読むログに入る。
"""
import gzip
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from jgkg import build
from jgkg.payee_names import (
    _LITERAL,
    _NAME_TERMS,
    _TEXT_TERMS,
    SUBSIDY_GRAPH,
    WITHHELD,
    _quads,
    _term,
    _unescape,
)
from jgkg.pipeline import REPORT_NAME
from jgkg.serve import DB_DIRNAME, stage_release

RELEASES = "https://github.com/nomhiro/japan-government-kg/releases"
YEAR_KEEPS = 0.90  # 同じ年度の事業数と当初予算。これより減ったら止める
TOTAL_KEEPS = 0.95  # 法令と法人の数
REQUESTS, PARALLEL = 200, 8
FUSEKI_RSS_LIMIT_MB = 1200  # 本番のコンテナは1.5GB(裁定B139)
FUSEKI_URL = "http://localhost:3030/kg/sparql"
API_URL = "http://localhost:8055"
_PROJECT = re.compile(r"<.*/id/(budget/(\d{4})/[^/>]+)>")


class CheckFailed(Exception):
    """合格にしない。文には、件数と欄の名前だけを入れる。"""


@dataclass
class Contents:
    """1つの版の kg.nq から数えた物と、RSのグラフの文字列。"""

    projects: dict[str, int | None] = field(default_factory=dict)  # 事業 → 当初予算
    laws: int = 0
    corporations: int = 0
    awards: Counter[str] = field(default_factory=Counter)  # 年度/府省の法人番号 → 交付決定の数
    strings: set[tuple[str, str]] = field(default_factory=set)

    def summary(self) -> dict:
        years, budget = Counter(), Counter()
        for project, amount in self.projects.items():
            year = project.split("/")[1]
            years[year] += 1
            budget[year] += amount or 0
        return {
            "projects_by_year": dict(sorted(years.items())),
            "initial_budget_by_year": dict(sorted(budget.items())),
            "laws": self.laws,
            "corporations": self.corporations,
            "awards": dict(sorted(self.awards.items())),
        }


def read(nquads: Path) -> Contents:
    found = Contents()
    for _, quad in _quads(nquads):
        if quad is None:
            continue
        s, p, o, g = quad
        term = _term(p)
        if term == "type":
            kind = _term(o.rstrip(">"))
            if kind == "BudgetProject" and (m := _PROJECT.fullmatch(s)):
                found.projects.setdefault(m.group(1), None)
            found.laws += kind == "Law"
            found.corporations += "/graph/houjin-bangou" in g
            if kind == "SubsidyAward":
                found.awards["/".join(s.split("/")[-3:-1])] += 1
        elif SUBSIDY_GRAPH in g and term == "prefLabel" and (literal := _LITERAL.match(o)):
            found.strings.add(("subsidy", _unescape(literal.group(1))))
        elif "/graph/rs-system" in g and (literal := _LITERAL.match(o)):
            project = _PROJECT.fullmatch(s)
            if project and term == "budgetAmount":
                found.projects[project.group(1)] = int(literal.group(1))
            elif project and term in ("prefLabel", "projectName"):
                found.strings.add(("project", _unescape(literal.group(1))))
            elif term in _NAME_TERMS:
                found.strings.add(("name", _unescape(literal.group(1))))
            elif term in _TEXT_TERMS:
                found.strings.add(("text", _unescape(literal.group(1))))
    return found


def problems(old: dict, new: dict, report: dict) -> list[str]:
    """止める理由。`old` と `new` は `summary()`、`report` は新しい版のパイプラインの報告。"""
    found = []
    for year in old["projects_by_year"]:
        if year not in new["projects_by_year"]:
            found.append(f"{year}年度が無い")
            continue
        for key, label in (("projects_by_year", "事業数"), ("initial_budget_by_year", "当初予算の合計")):
            if new[key][year] < old[key][year] * YEAR_KEEPS:
                found.append(f"{year}年度の{label}が減った: {old[key][year]} → {new[key][year]}")
    for key, label in (("laws", "法令"), ("corporations", "法人")):
        if new[key] < old[key] * TOTAL_KEEPS:
            found.append(f"{label}の数が減った: {old[key]} → {new[key]}")
    for group, count in old["awards"].items():
        if new["awards"].get(group, 0) < count * YEAR_KEEPS:
            found.append(f"補助金の交付決定が減った({group}): {count} → {new['awards'].get(group, 0)}")
    if report["budget_ministries_unresolved"] != 0:
        found.append("所管府省の分からない事業がある")
    if not report["budget_block_connection_read"] or not report["budget_blocks"]:
        found.append("資金の流れが読めていない")
    return found


def names(old: Contents, new: Contents, withheld: set[str]) -> dict:
    """所有者が読む一覧。氏名を含みうるので、`review` の外に出さない。"""
    new_shown = sorted((k, v) for k, v in new.strings - old.strings if v != WITHHELD)
    # 新しい版のほかの所に同じ文字列が出ていれば、伏せたことにならないので数えない
    gone = {v for _, v in old.strings} - {v for _, v in new.strings}
    return {
        "new_shown": [{"kind": kind, "value": value} for kind, value in new_shown],
        "withheld": sorted(withheld),
        "was_shown_now_withheld": sorted(withheld & gone),
    }


def fetch_published(folder: Path) -> tuple[Path, build.Manifest]:
    """公開中の版の kg.nq と manifest.json を下ろし、sha256を照合する。"""
    folder.mkdir(parents=True)
    with httpx.Client(follow_redirects=True, timeout=300) as client:

        def get(url: str, path: Path) -> None:
            with client.stream("GET", url) as r:
                r.raise_for_status()
                with path.open("wb") as f:
                    for chunk in r.iter_bytes():
                        f.write(chunk)

        get(f"{RELEASES}/latest/download/manifest.json", folder / build.MANIFEST_NAME)
        manifest = build.read_manifest(folder / build.MANIFEST_NAME)
        # 途中で新しい版が公開されても混ざらないように、版の名前で取る
        get(f"{RELEASES}/download/{manifest.release}/kg.nq.gz", folder / "kg.nq.gz")
    nquads = folder / "kg.nq"
    with gzip.open(folder / "kg.nq.gz") as src, nquads.open("wb") as dst:
        shutil.copyfileobj(src, dst, 1 << 20)
    if build.file_sha256(nquads) != manifest.nquads_sha256:
        raise CheckFailed("公開中の版のsha256が合わない")
    return nquads, manifest


def jvm_args(template: Path = Path("deploy/aca.json")) -> str:
    """本番のFusekiに渡している JVM_ARGS。"""
    for resource in json.loads(template.read_text(encoding="utf-8"))["resources"]:
        for container in resource["properties"].get("template", {}).get("containers", []):
            if container["name"] == "fuseki":
                return next(e["value"] for e in container["env"] if e["name"] == "JVM_ARGS")
    raise CheckFailed("deploy/aca.json に fuseki が無い")


@contextmanager
def _server(cmd: list[str], url: str, log, *, cwd: Path, env: dict[str, str]) -> Iterator[int]:
    """サーバを起動し、`url` が200を返すまで待つ。最後に必ず止める。"""
    process = subprocess.Popen(cmd, cwd=cwd, env={**os.environ, **env}, stdout=log, stderr=log)
    try:
        for _ in range(300):
            if process.poll() is not None:
                raise CheckFailed("サーバが起動せずに終わった")
            try:
                if httpx.get(url, timeout=10).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(1)
        else:
            raise CheckFailed("サーバが応答しない")
        yield process.pid
        if process.poll() is not None:
            raise CheckFailed("サーバが途中で落ちた")
    finally:
        process.terminate()
        try:
            process.wait(30)
        except subprocess.TimeoutExpired:
            process.kill()


def paths_to_ask(projects: list[str], count: int = REQUESTS) -> list[str]:
    """画面と同じ種類の問い合わせを、事業を等間隔に選んで作る。"""
    projects = sorted(projects)
    kinds = ("/entity/{}", "/neighborhood/{}", "/search?q=事業", "/entity/{}")
    return [kinds[i % len(kinds)].format(projects[i * len(projects) // count]) for i in range(count)]


def ask_in_parallel(client: httpx.Client, paths: list[str]) -> None:
    """全部が200でなければ止める。"""

    def ask(path: str) -> bool:
        try:
            return client.get(path).status_code == 200
        except httpx.HTTPError:
            return False

    with ThreadPoolExecutor(PARALLEL) as pool:
        failed = list(pool.map(ask, paths)).count(False)
    if failed:
        raise CheckFailed(f"{PARALLEL}並列の問い合わせ{len(paths)}件のうち、{failed}件が200でない")


def anonymous_memory_mb(pid: int) -> int:
    """ヒープなど、ファイルに戻せない分のメモリ(Linuxだけ)。"""
    status = Path(f"/proc/{pid}/status").read_text(encoding="utf-8")
    return int(re.search(r"^RssAnon:\s+(\d+) kB", status, re.MULTILINE).group(1)) // 1024


def serve_and_ask(release_dir: Path, contents: Contents, work: Path, run: Callable, log) -> int:
    """配る索引を本番と同じヒープで動かし、CQとAPIを引く。Fusekiのメモリ(MB)を返す。"""
    index = work / "current" / DB_DIRNAME
    stage_release(release_dir, index, expected_jena_version=os.environ["JGKG_JENA_VERSION"])
    config = Path("fuseki/kg.ttl").read_text(encoding="utf-8")
    where = '"/fuseki/databases/kg"'
    if where not in config:
        raise CheckFailed("fuseki/kg.ttl の索引の場所が読めない")
    (work / "kg.ttl").write_text(config.replace(where, f'"{index.as_posix()}"'), encoding="utf-8")

    fuseki = [f"{os.environ['FUSEKI_HOME']}/fuseki-server", f"--config={work / 'kg.ttl'}"]
    api = [sys.executable, "-m", "uvicorn", "jgkg.api.app:create_production_app", "--factory", "--port", "8055"]
    years = list(contents.summary()["projects_by_year"])
    with _server(
        fuseki, f"{FUSEKI_URL}?query=ASK%7B%7D", log, cwd=work, env={"JVM_ARGS": jvm_args()}
    ) as pid:
        run([sys.executable, "scripts/run_cq.py", "--endpoint", FUSEKI_URL, "--head", "0"])
        with _server(
            api, f"{API_URL}/overview", log, cwd=Path.cwd(), env={"JGKG_SPARQL_ENDPOINT": FUSEKI_URL}
        ):
            run([sys.executable, "scripts/smoke-test-api.py", "--base-url", API_URL, "--sheet-year", *years])
            with httpx.Client(base_url=API_URL, timeout=60) as client:
                ask_in_parallel(client, paths_to_ask(list(contents.projects)))
        used = anonymous_memory_mb(pid)
    if used > FUSEKI_RSS_LIMIT_MB:
        raise CheckFailed(f"Fusekiのメモリが多すぎる: {used}MB")
    return used


def check(release_dir: Path, withheld: set[str], work: Path, run: Callable, log) -> tuple[dict, dict]:
    """全部の検査をし、`(report, names)` を返す。合格にできなければ CheckFailed。

    `run(cmd)` は、出力をログへ送って道具を動かし、失敗なら例外を上げる。
    """
    pipeline_report = json.loads((release_dir / REPORT_NAME).read_text(encoding="utf-8"))
    published, manifest = fetch_published(work / "published")
    old, new = read(published), read(release_dir / "kg.nq")
    published.unlink()
    if found := problems(old.summary(), new.summary(), pipeline_report):
        raise CheckFailed("、".join(found))
    used = serve_and_ask(release_dir, new, work, run, log)
    listed = names(old, new, withheld)
    kinds = Counter(row["kind"] for row in listed["new_shown"])
    report = {
        "release": release_dir.name,
        "published_release": manifest.release,
        # 文字列の欄には、伏せる前の名前が入りうる。数の欄だけを写す
        "pipeline": {k: v for k, v in pipeline_report.items() if isinstance(v, int)},
        "kg": new.summary(),
        "published_kg": old.summary(),
        "names": {
            **{f"new_shown_{kind}": kinds[kind] for kind in ("name", "text", "project")},
            "withheld": len(listed["withheld"]),
            "was_shown_now_withheld": len(listed["was_shown_now_withheld"]),
        },
        "fuseki_memory_mb": used,
    }
    return report, listed
