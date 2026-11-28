# Multi-stage build:
#   1. "builder" installs the app and its dependencies into a virtual environment with uv.
#   2. The final image copies only that environment onto a clean Python base,
#      so uv, caches and build files never end up in production.
#
# Base images are pinned to a digest, so every build starts from exactly the same base.
# Dependabot proposes new digests; keep the two Python lines on the same digest.
# The runtime stage also installs the latest Debian security fixes, so CI rebuilds that
# stage without cache on every run.

FROM ghcr.io/astral-sh/uv:0.13.4@sha256:9f130421e930bfbdc563c00740466603f8723158e90297d07957c2294640262b AS uv

# ---------------------------------------------------------------- builder
FROM python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS builder

COPY --from=uv /uv /bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

# Dependencies first, in their own layer: this layer is only rebuilt when
# uv.lock or pyproject.toml changes, not on every code change.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-dev --no-install-project

# Then the app itself, installed as a normal (non-editable) package,
# so the final image does not need the source tree.
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable

# ---------------------------------------------------------------- runtime
FROM python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS runtime

# Install security fixes that Debian released after the base image was built,
# and remove pip: the app never installs packages at runtime.
# Then add a dedicated user without a home directory or login shell: the app never runs as root.
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/* \
    && rm -rf /usr/local/bin/pip* /usr/local/lib/python3*/site-packages/pip* /usr/local/lib/python3*/ensurepip \
    && groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app

# Owned by root and read-only for the app user, so a compromised app can't change its own code.
COPY --from=builder /app/.venv /app/.venv

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8000

USER app
WORKDIR /app
EXPOSE 8000

# Docker marks the container unhealthy when /healthz stops answering.
# (Cloud Run ignores HEALTHCHECK and uses its own probes; that comes in step 6.)
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --start-interval=1s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/healthz', timeout=2)"]

# Cloud Run tells the app which port to use through $PORT. "exec" makes uvicorn
# process 1, so it receives the stop signal and shuts down cleanly.
CMD ["sh", "-c", "exec uvicorn offerte_assistent.main:app --host 0.0.0.0 --port \"$PORT\""]
