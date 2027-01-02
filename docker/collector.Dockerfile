# 週1回の取得の2つのジョブ(裁定B135)。src/jgkg/collect_political_funds.py が既定で、
# src/jgkg/collect_public_sources.py は、ジョブの側で command を指定する。
#
# 原本の置き場に書けるIDで動くので、APIのイメージとは分け、要る部品だけを
# `uv.lock` の版で入れる。
#
# ビルドの例(レジストリの側で作る。commitした物だけを送る):
#   git archive HEAD | tar -x -C <空のフォルダ>
#   az acr build -r <レジストリ> -t <イメージの名前>:<commit> -f docker/collector.Dockerfile <そのフォルダ>
FROM python:3.12-slim

WORKDIR /app
ENV PYTHONPATH=/app/src PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock ./
RUN pip install --no-cache-dir --disable-pip-version-check uv==0.7.20 \
    && uv sync --frozen --only-group collector --no-install-project --no-cache
COPY src ./src
USER 1000
# 足りない部品があれば、ここで止まる
RUN ["/app/.venv/bin/python", "-c", "import jgkg.collect_political_funds, jgkg.collect_public_sources, openpyxl, azure.storage.blob, azure.identity"]
CMD ["/app/.venv/bin/python", "-m", "jgkg.collect_political_funds"]
