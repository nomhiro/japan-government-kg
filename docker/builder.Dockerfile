# 版づくりの道具だけを入れたイメージ(infra/refresh の `build-kg` が使う)。
#
# コードは入れない。起動のたびに、公開リポジトリの main を取って動かす(builder-entry.sh)。
# ローカルとの違いは、索引をdockerを使わずに作ることだけである(scripts/build.sh の
# JGKG_NATIVE_JENA)。
#
# ビルドの例(手元で作る。commitした物だけを使う):
#   git archive HEAD | tar -x -C <空のフォルダ>
#   docker build --platform linux/amd64 --provenance=false -f docker/builder.Dockerfile \
#     -t <レジストリ>.azurecr.io/<イメージの名前>:<commit> <そのフォルダ>
#   docker push <レジストリ>.azurecr.io/<イメージの名前>:<commit>
# `az acr build` では作れない。新しいtarの呼び出しにレジストリの側が対応しておらず、
# `Cannot open: Function not implemented` で止まる(2027-01-02に実測)。
FROM eclipse-temurin:21-jre

# 版を上げるときは、https://downloads.apache.org/jena/binaries/<ファイル名>.sha512 の値も替える
ARG JENA_VERSION=6.2.0
ARG JENA_SHA512=2b467d2ff940c207aea935e012ecbb0f0ab3e6bf59b3fc4b3fbc6cf9cea11f1428e97882ec078a5ffc57e114e0f5c88ea98c4575e687cc1dd232f99324b7b2a2
ARG FUSEKI_SHA512=ba65f5867d2d4741b2ed9e2af5a0d4fbb447909894ab2a0c6bc4dac8997f4fe339c87b13c48d45d054977769f0f8bf763ea346b1f7792d5cdc458041bd43a132

# JENA_VERSION は build.sh が manifest に書く版、JGKG_JENA_VERSION は実際に入っている版
ENV JENA_VERSION=${JENA_VERSION} \
    JGKG_JENA_VERSION=${JENA_VERSION} \
    JGKG_NATIVE_JENA=1 \
    FUSEKI_HOME=/opt/fuseki \
    PATH=/opt/apache-jena-${JENA_VERSION}/bin:${PATH} \
    UV_PYTHON=3.12 \
    UV_PYTHON_INSTALL_DIR=/opt/python \
    PYTHONUNBUFFERED=1

COPY --from=ghcr.io/astral-sh/uv:0.7.20 /uv /usr/local/bin/uv

RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates curl git; \
    rm -rf /var/lib/apt/lists/*; \
    base=https://archive.apache.org/dist/jena/binaries; \
    curl -fsSL -o /tmp/jena.tar.gz "${base}/apache-jena-${JENA_VERSION}.tar.gz"; \
    curl -fsSL -o /tmp/fuseki.tar.gz "${base}/apache-jena-fuseki-${JENA_VERSION}.tar.gz"; \
    echo "${JENA_SHA512}  /tmp/jena.tar.gz" | sha512sum -c -; \
    echo "${FUSEKI_SHA512}  /tmp/fuseki.tar.gz" | sha512sum -c -; \
    tar -xzf /tmp/jena.tar.gz -C /opt; \
    tar -xzf /tmp/fuseki.tar.gz -C /opt; \
    rm /tmp/jena.tar.gz /tmp/fuseki.tar.gz; \
    ln -s "/opt/apache-jena-fuseki-${JENA_VERSION}" "${FUSEKI_HOME}"; \
    test -x "${FUSEKI_HOME}/fuseki-server"; \
    command -v tdb2.tdbloader; \
    uv python install 3.12; \
    useradd --create-home --uid 10001 builder

COPY docker/builder-entry.sh /usr/local/bin/builder-entry.sh
USER builder
WORKDIR /home/builder
ENTRYPOINT ["bash", "/usr/local/bin/builder-entry.sh"]
