# TDB2 のインデックス構築に使う。Jena のバージョンは manifest に記録するため
# ここで固定し、実行側と照合する(設計書§6.3)。
FROM eclipse-temurin:21-jre

# JENA_VERSION は .env で指定する。最初の実行時に Apache Jena の
# 現行安定版を確認して設定する。
ARG JENA_VERSION
# Apacheの公式の .sha512 の値(6.2.0)。JENA_VERSION を変えるときは、これも替える
ARG JENA_SHA512=2b467d2ff940c207aea935e012ecbb0f0ab3e6bf59b3fc4b3fbc6cf9cea11f1428e97882ec078a5ffc57e114e0f5c88ea98c4575e687cc1dd232f99324b7b2a2
ENV JENA_HOME=/opt/apache-jena-${JENA_VERSION}
ENV PATH=${JENA_HOME}/bin:${PATH}
ENV JGKG_JENA_VERSION=${JENA_VERSION}

RUN set -eux; \
    apt-get update && apt-get install -y --no-install-recommends curl ca-certificates; \
    rm -rf /var/lib/apt/lists/*; \
    curl -fsSL -o /tmp/jena.tar.gz \
      "https://archive.apache.org/dist/jena/binaries/apache-jena-${JENA_VERSION}.tar.gz"; \
    echo "${JENA_SHA512}  /tmp/jena.tar.gz" | sha512sum -c -; \
    tar -xzf /tmp/jena.tar.gz -C /opt; \
    rm /tmp/jena.tar.gz; \
    tdb2.tdbloader --version || true

WORKDIR /work
