#!/usr/bin/env bash
# 版づくりのコンテナの入口。main を取り、版を1つ作る。
#
# **いつも0で終わる。** 0以外で終わると、ACIがコンテナを勝手にやり直すことがある。
# 成否は、置き場の passed.json / failed.json で伝える(src/jgkg/refresh_build.py)。
# 標準出力には段の名前だけを出し、ほかの出力は全部 JGKG_BUILD_LOG に書く。
set -uo pipefail

if [ "${1:-}" != build ]; then
  # 95分で止める合図を送る。後始末(ログと failed.json を置く)に5分残す
  timeout --kill-after=5m 95m bash "$0" build
  echo "exit: $?"
  exit 0
fi

set -e
WORK=$(mktemp -d)
export JGKG_BUILD_LOG="$WORK/log.txt"

echo "stage: clone"
git clone --quiet --depth 1 --branch main \
  https://github.com/nomhiro/japan-government-kg.git "$WORK/repo" >>"$JGKG_BUILD_LOG" 2>&1
cd "$WORK/repo"

echo "stage: sync"
uv sync --frozen --group collector >>"$JGKG_BUILD_LOG" 2>&1
# 途中の `uv run` に、入れた部品を変えさせない
export UV_NO_SYNC=1

# 止める合図がそのまま届くように、間に何も挟まない
exec .venv/bin/python -m jgkg.refresh_build
