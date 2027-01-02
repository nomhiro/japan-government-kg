"""本番のアプリの、KGのサーバ(fuseki)のイメージだけを替える。

    show <コンテナ>   今のイメージの名前を標準出力に出す。公開のログに流さず、変数かファイルで受ける
    set <イメージ>    fuseki のイメージを替え、新しいリビジョンが動くまで待つ。戻すときも同じ

`deploy/aca.json` を流すと、渡さない値(最小の台数など)が既定に戻る。ここでは、読んだ
`properties.template` を丸ごと返し、イメージだけを変える。アプリのリソースIDは環境変数
`APP_ID` で渡す。応答には環境変数の値が入るので、出さない。
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

API = "2025-01-01"


class Stop(Exception):
    """替えられなかった理由。文に、応答の中身を入れない。"""


def _az(method: str, *args: str) -> bytes:
    url = f"https://management.azure.com{os.environ['APP_ID']}?api-version={API}"
    r = subprocess.run(
        [shutil.which("az") or "az", "rest", "--only-show-errors", "--method", method, "--url", url, *args],
        capture_output=True, check=False,
    )  # fmt: skip
    if r.returncode:
        raise Stop({"get": "アプリを読めない", "patch": "アプリに書けない"}[method])
    return r.stdout


def read_app() -> dict:
    return json.loads(_az("get"))


def container(template: dict, name: str) -> dict:
    found = [c for c in template["containers"] if c["name"] == name]
    if len(found) != 1:
        raise Stop(f"コンテナ {name} が1つでない")
    return found[0]


def patch_body(app: dict, image: str) -> dict:
    """送る本文。配列は丸ごと置き換わるので、読んだ template を全部返す。"""
    template = copy.deepcopy(app["properties"]["template"])
    container(template, "fuseki")["image"] = image
    if template.get("revisionSuffix"):
        template["revisionSuffix"] = ""  # 同じ名前のリビジョンは2つ作れない
    return {"location": app["location"], "properties": {"template": template}}


def set_image(image: str, tries: int = 60, pause: float = 10) -> None:
    app = read_app()
    before = app["properties"]["latestRevisionName"]
    if container(app["properties"]["template"], "fuseki")["image"] == image:
        before = None  # 同じイメージなら、新しいリビジョンはできない
    with tempfile.TemporaryDirectory() as tmp:
        body = Path(tmp) / "body.json"
        body.write_text(json.dumps(patch_body(app, image), ensure_ascii=False), encoding="utf-8")
        _az("patch", "--headers", "Content-Type=application/json", "--body", f"@{body}", "--output", "none")
    for _ in range(tries):
        time.sleep(pause)
        try:
            now = read_app()["properties"]
        except Stop:  # 読めない回があっても、待ち続ける
            continue
        latest, state = now["latestRevisionName"], now["provisioningState"]
        if state in ("Failed", "Canceled"):
            raise Stop(f"配備が終わらなかった({state})")
        if (
            state == "Succeeded"
            and container(now["template"], "fuseki")["image"] == image
            and latest != before
            and now.get("latestReadyRevisionName") == latest
        ):
            return
    raise Stop("新しいリビジョンが動き出さない")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("show").add_argument("container")
    sub.add_parser("set").add_argument("image")
    args = ap.parse_args(argv)
    try:
        if args.command == "show":
            print(container(read_app()["properties"]["template"], args.container)["image"])
        else:
            set_image(args.image)
            print("Succeeded。新しいリビジョンが動いている")
        return 0
    except Stop as exc:
        print(f"止めた: {exc}", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001 例外の文には、応答の中身が入りうる
        print(f"止めた: {type(exc).__name__}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
