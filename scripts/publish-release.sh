#!/usr/bin/env bash
# リリースディレクトリの資産を検査し、GitHub Releasesへ公開する。
#
# 使い方:
#   scripts/publish-release.sh data/artifact/2026-08-25-corrected            # dry-run(既定)
#   scripts/publish-release.sh data/artifact/2026-08-25-corrected --publish  # 実際に公開する
#
# **定期の版は、ここではなく .github/workflows/release-kg.yml が公開する**(裁定B141。
# 手順は docs/refresh.md)。版はAzureのコンテナが原本から作って検査し、ワークフローは、
# 所有者の承認の後に、できた物を下ろして配備し、公開する。
#
# このスクリプトは、手元で作った版(`data/artifact/<name>/`)を公開するときに使う。
# `data/` はリポジトリに入らないので、手元の版を公開できるのは、それを持っている人だけである。
# 既定がdry-runなのは、外向きの操作に意図の表明を求めるため。
#
# 実体は `python -m jgkg.publish`(検査・kg.nq.gz作成・リリースノート組み立て・
# `gh` 呼び出しはすべてそちら側でコードとしてテストできる場所に置く。
# このスクリプト自体は薄いラッパーに留める——`build.sh`が引数解釈を
# `pipeline.py`に置いているのと同じ作法)。
set -euo pipefail

# .env を読む。求めを受けて外す名前(JGKG_WITHHELD_NAMES_FILE)をビルドにだけ渡すと、
# 公開前の検査がそれを知らないまま通してしまう(裁定B128)
if [ -f .env ]; then
  set -a
  . ./.env
  set +a
fi

# PYTHONUTF8=1: これを付けずにWindows上で直接実行すると、標準出力の日本語が
# プラットフォームの既定コードページ(UTF-8でない)で解釈されて文字化けする
# (serve.sh・build.shと同じ既知の癖)。
PYTHONUTF8=1 uv run python -m jgkg.publish "$@"
