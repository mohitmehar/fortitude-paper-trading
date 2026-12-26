# One Dockerfile, four targets. Each service gets only its own dependencies, so
# the engine's image does not contain the agent's model client (handover 3.1).

FROM python:3.12-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH"

# uv by digest, not by tag: an image that resolves differently next month is not
# a reproducible build (handover 13.4, pinning).
COPY --from=ghcr.io/astral-sh/uv:0.13.6 /uv /uvx /usr/local/bin/

WORKDIR /app

# Dependency manifests first, so a source change does not re-resolve the world.
COPY pyproject.toml uv.lock ./
COPY packages/core-py/pyproject.toml packages/core-py/
COPY packages/schemas/py/pyproject.toml packages/schemas/py/
COPY services/api/pyproject.toml services/api/
COPY services/engine/pyproject.toml services/engine/
COPY services/agent/pyproject.toml services/agent/
COPY services/worker/pyproject.toml services/worker/

# --------------------------------------------------------------------------
# Per-service layers. `--frozen` means the lockfile decides; a drifted lockfile
# fails the build rather than silently resolving something else.
# --------------------------------------------------------------------------
FROM base AS deps-api
RUN uv sync --frozen --no-dev --package fortitude-api

FROM base AS deps-engine
RUN uv sync --frozen --no-dev --package fortitude-engine

FROM base AS deps-agent
RUN uv sync --frozen --no-dev --package fortitude-agent

FROM base AS deps-worker
RUN uv sync --frozen --no-dev --package fortitude-worker

# --------------------------------------------------------------------------
# Runtime images. Each runs as its own unprivileged user, matching the Linux
# users on the box, because on the box the user is what the socket permissions
# and the IMDS iptables rule key off (handover 3.4, TB4).
# --------------------------------------------------------------------------
FROM deps-api AS api
RUN useradd --create-home --uid 10001 fortitude-api
COPY packages/ packages/
COPY services/api/ services/api/
USER fortitude-api
EXPOSE 8000
CMD ["python", "-m", "fortitude_api"]

FROM deps-engine AS engine
RUN useradd --create-home --uid 10002 fortitude-engine
COPY packages/ packages/
COPY services/engine/ services/engine/
USER fortitude-engine
EXPOSE 9101
CMD ["python", "-m", "fortitude_engine"]

FROM deps-agent AS agent
RUN useradd --create-home --uid 10004 fortitude-agent
COPY packages/ packages/
COPY services/agent/ services/agent/
USER fortitude-agent
CMD ["python", "-m", "fortitude_agent"]

FROM deps-worker AS worker
RUN useradd --create-home --uid 10005 fortitude-worker
COPY packages/ packages/
COPY services/worker/ services/worker/
USER fortitude-worker
CMD ["python", "-m", "fortitude_worker"]
