# syntax=docker/dockerfile:1.7
ARG PYTHON_IMAGE=python:3.12-alpine

FROM ${PYTHON_IMAGE} AS assets
ARG TARGETARCH
ARG MIHOMO_REPO=MetaCubeX/mihomo
ARG RULES_REPO=MetaCubeX/meta-rules-dat
ARG PANEL_REPO=MetaCubeX/metacubexd

RUN apk add --no-cache curl tar gzip ca-certificates

WORKDIR /assets
RUN set -eu; \
    resolve_tag() { \
      repo="$1"; \
      tag=$(curl -fsSLI -o /dev/null -w '%{url_effective}' "https://github.com/${repo}/releases/latest" | sed 's#.*/tag/##'); \
      [ -n "$tag" ] || { echo "ERROR: failed to resolve tag for ${repo}" >&2; exit 1; }; \
      printf '%s\n' "$tag"; \
    }; \
    case "${TARGETARCH:-amd64}" in \
      amd64) ARCH="amd64" ;; \
      arm64) ARCH="arm64" ;; \
      *) echo "Unsupported TARGETARCH: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    MIHOMO_TAG="$(resolve_tag "${MIHOMO_REPO}")"; \
    RULES_TAG="$(resolve_tag "${RULES_REPO}")"; \
    PANEL_TAG="$(resolve_tag "${PANEL_REPO}")"; \
    echo "mihomo=${MIHOMO_TAG} rules=${RULES_TAG} panel=${PANEL_TAG} arch=${ARCH}"; \
    curl -fsSL --retry 3 -o mihomo.gz "https://github.com/${MIHOMO_REPO}/releases/download/${MIHOMO_TAG}/mihomo-linux-${ARCH}-${MIHOMO_TAG}.gz"; \
    gunzip -f mihomo.gz; \
    chmod +x mihomo; \
    curl -fsSL --retry 3 -o geoip.metadb "https://github.com/${RULES_REPO}/releases/download/${RULES_TAG}/geoip.metadb"; \
    curl -fsSL --retry 3 -o geosite.dat "https://github.com/${RULES_REPO}/releases/download/${RULES_TAG}/geosite.dat"; \
    curl -fsSL --retry 3 -o panel.tgz "https://github.com/${PANEL_REPO}/releases/download/${PANEL_TAG}/compressed-dist.tgz"; \
    mkdir -p panel-dist; \
    tar -xzf panel.tgz -C panel-dist; \
    if [ ! -f panel-dist/index.html ]; then \
      inner=$(find panel-dist -mindepth 1 -maxdepth 1 -type d | head -n 1); \
      [ -n "$inner" ] && [ -f "$inner/index.html" ]; \
      mv "$inner"/* panel-dist/ && rmdir "$inner"; \
    fi; \
    echo "$PANEL_TAG" > panel-dist/.panel-version; \
    rm -f panel.tgz

FROM ${PYTHON_IMAGE} AS runner
WORKDIR /app

LABEL org.opencontainers.image.title="mihomo-core"
LABEL org.opencontainers.image.description="Mihomo Core with built-in MetaCubeXD, status page, subscription & hot-update manager"

RUN apk --no-cache upgrade && apk --no-cache add ca-certificates tzdata curl su-exec && \
    addgroup -S mihomo && adduser -S -G mihomo -h /data mihomo

ARG APP_VERSION=2.1.0
ENV PYTHONUNBUFFERED=1 \
    MIHOMO_APP_VERSION=${APP_VERSION} \
    MIHOMO_DATA_DIR=/data \
    MIHOMO_MANAGE_CORE=1 \
    MIHOMO_BIND_HOST=0.0.0.0 \
    MIHOMO_ALLOW_LAN=1 \
    MIHOMO_PROXY_PORT=7890 \
    MIHOMO_API_PORT=9090 \
    MIHOMO_STATUS_PORT=9092 \
    MIHOMO_INSTALL_CHANNEL=docker

COPY app/status_server.py app/core_manager.py app/mihomoctl app/GPL-3.0.txt /app/
COPY --from=assets /assets/mihomo /app/mihomo
COPY --from=assets /assets/geoip.metadb /app/geoip.metadb
COPY --from=assets /assets/geosite.dat /app/geosite.dat
COPY --from=assets /assets/panel-dist /app/panel-dist

RUN chmod +x /app/mihomo /app/mihomoctl /app/status_server.py && \
    mkdir -p /data && chown -R mihomo:mihomo /app /data && \
    ln -sf /app/mihomoctl /usr/local/bin/mihomoctl && \
    printf '#!/bin/sh\nset -e\nmkdir -p "${MIHOMO_DATA_DIR:-/data}"\nchown -R mihomo:mihomo "${MIHOMO_DATA_DIR:-/data}" /app 2>/dev/null || true\nexec su-exec mihomo "$@"\n' > /entrypoint.sh && \
    chmod +x /entrypoint.sh

EXPOSE 7890 9090 9092
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD curl -sf "http://127.0.0.1:${MIHOMO_STATUS_PORT:-9092}/api/health" >/dev/null || exit 1

ENTRYPOINT ["/entrypoint.sh"]
CMD ["python3", "/app/status_server.py", "--manage-core"]
