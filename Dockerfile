# One image for rag-foundry-api and rag-foundry-worker. Built from uv.lock; runs as non-root.
FROM ghcr.io/astral-sh/uv:0.13.6@sha256:af22a52f5eafef3d78e551599d405c02df61919d18028f0cea8eda93bc9986d0 AS uv

FROM python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS build
COPY --from=uv /uv /uvx /bin/
# Reproducible bytecode: with SOURCE_DATE_EPOCH set, Python writes checked-hash .pyc files
# instead of mtime-based ones. See the invalidation_mode note in
# https://docs.python.org/3/library/py_compile.html
ARG SOURCE_DATE_EPOCH=0
ENV SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH}
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0
WORKDIR /app

# Dependency layer: only manifests and the lockfile, so it caches until they change.
COPY pyproject.toml uv.lock ./
COPY packages/core/pyproject.toml packages/core/pyproject.toml
COPY packages/contracts/pyproject.toml packages/contracts/pyproject.toml
COPY packages/domain/pyproject.toml packages/domain/pyproject.toml
COPY packages/storage/pyproject.toml packages/storage/pyproject.toml
COPY packages/ingestion/pyproject.toml packages/ingestion/pyproject.toml
COPY packages/techniques/pyproject.toml packages/techniques/pyproject.toml
COPY packages/chunking/pyproject.toml packages/chunking/pyproject.toml
COPY packages/providers/pyproject.toml packages/providers/pyproject.toml
COPY packages/indexing/pyproject.toml packages/indexing/pyproject.toml
COPY packages/answering/pyproject.toml packages/answering/pyproject.toml
COPY packages/cache/pyproject.toml packages/cache/pyproject.toml
COPY packages/scout/pyproject.toml packages/scout/pyproject.toml
COPY packages/workflows/pyproject.toml packages/workflows/pyproject.toml
COPY packages/evaluation/pyproject.toml packages/evaluation/pyproject.toml
COPY packages/sandbox/pyproject.toml packages/sandbox/pyproject.toml
COPY packages/jobs/pyproject.toml packages/jobs/pyproject.toml
COPY packages/tools/pyproject.toml packages/tools/pyproject.toml
COPY apps/api/pyproject.toml apps/api/pyproject.toml
COPY apps/worker/pyproject.toml apps/worker/pyproject.toml
RUN uv sync --locked --no-dev --all-packages --no-install-workspace

# Project layer: install workspace members non-editable into the venv.
COPY packages/ packages/
COPY apps/ apps/
# uv writes a wall-clock timestamp into each workspace member's dist-info/uv_cache.json.
# It is only uv's own cache bookkeeping, so it is dropped (and its RECORD line) to keep builds reproducible.
RUN uv sync --locked --no-dev --all-packages --no-editable \
    && find /app/.venv -name uv_cache.json -path '*.dist-info/*' -delete \
    && find /app/.venv -name RECORD -path '*.dist-info/*' -exec sed -i '/\.dist-info\/uv_cache\.json,/d' {} +

FROM python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS runtime
ARG IMAGE_SOURCE=https://github.com/Mouiad-dev/Rag-lab
ARG IMAGE_VERSION=0.0.0-dev
ARG IMAGE_REVISION=unknown
LABEL org.opencontainers.image.source="${IMAGE_SOURCE}" \
      org.opencontainers.image.version="${IMAGE_VERSION}" \
      org.opencontainers.image.revision="${IMAGE_REVISION}" \
      org.opencontainers.image.licenses="LicenseRef-PolyForm-Strict-1.0.0"
RUN groupadd --gid 10001 app \
    && useradd --uid 10001 --gid 10001 --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin app
# Object store root; a named volume mounted here inherits this owner.
RUN mkdir -p /data/objects && chown 10001:10001 /data/objects
COPY --from=build --chown=root:root /app/.venv /app/.venv
# Technique catalogue (read-only data); RAG_FOUNDRY_TECHNIQUES_CATALOGUE points here in compose.
COPY --chown=root:root config/techniques.json /app/config/techniques.json
COPY --chown=root:root LICENSE /app/LICENSE
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app
USER 10001
EXPOSE 8000
CMD ["rag-foundry-api"]
