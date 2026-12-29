FROM python:3.12-slim AS base

# ffmpeg/ffprobe: the worker's analyze_video job samples video frames and extracts
# the audio track through them (jbrain.media). A slim base has neither.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg \
 && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project --no-dev

COPY src ./src
COPY migrations ./migrations
COPY alembic.ini ./
RUN uv sync --frozen --no-dev

ENV PATH="/app/.venv/bin:$PATH"

# Build provenance: the git revision + build time of the source COPY'd above, so
# the running server can report exactly what is deployed (debug /version). Set by
# deploy/update-inner.sh via compose build args; "unknown" on a plain local build.
# Placed after the heavy layers so re-stamping a new SHA rebuilds only these
# trivial trailing layers, not the uv sync.
ARG JBRAIN_GIT_SHA=unknown
ARG JBRAIN_GIT_DESCRIBE=unknown
ARG JBRAIN_BUILD_TIME=unknown
ENV JBRAIN_GIT_SHA=$JBRAIN_GIT_SHA \
    JBRAIN_GIT_DESCRIBE=$JBRAIN_GIT_DESCRIBE \
    JBRAIN_BUILD_TIME=$JBRAIN_BUILD_TIME

# Pinned uid: the host bind-mounts the local-models dir into this container, and
# scripts/local-llm-setup.sh chowns that host dir to this same uid so the non-root
# app can re-stamp llama-swap.yaml on a settings change (staging, a context-window
# edit). A drifting uid would silently re-break that write, so fix it here.
RUN useradd --create-home --uid 1000 appuser
# Pre-own the mount points so the named volumes inherit write access. Without
# this the volume mounts as root and the non-root app can't write — the tile
# cache in particular would fail every write, blanking the location basemap.
RUN mkdir -p /data/blobs /data/tiles && chown appuser /data/blobs /data/tiles
# The `internal_secrets` volume, where the api mints the /internal callers' tokens
# (api/internal_auth.py). Same reason as above, and 0700: only root (the wall,
# mosquitto's entrypoint) and the app itself ever read it.
RUN mkdir -p /run/jbrain-internal && chown appuser /run/jbrain-internal \
 && chmod 0700 /run/jbrain-internal
# The api-only `coder_secrets` volume (CODER_SESSIONS_PLAN §3 step 1): a fresh named volume
# copies this owner and mode, so the non-root api can create the relay key there.
RUN mkdir -p /var/lib/jbrain/coder_secrets && chown appuser /var/lib/jbrain/coder_secrets \
 && chmod 0700 /var/lib/jbrain/coder_secrets
# The `enroll_secrets` volume: the wall's enrollment-screen token alone, so only the wall
# (as root) and the app read it.
RUN mkdir -p /run/jbrain-enroll && chown appuser /run/jbrain-enroll \
 && chmod 0700 /run/jbrain-enroll
# The `growbot_secrets` volume: the GrowBot sidecar's token alone (docs/plans/GROWBOT_PLAN.md §2).
RUN mkdir -p /run/jbrain-growbot && chown appuser /run/jbrain-growbot \
 && chmod 0700 /run/jbrain-growbot
# The `jcontrol_secrets` volume: the jcontrol sidecar's token alone (docs/runbooks/JCONTROL.md).
RUN mkdir -p /run/jbrain-jcontrol && chown appuser /run/jbrain-jcontrol \
 && chmod 0700 /run/jbrain-jcontrol
# The `lanwatch_secrets` volume: the lanwatch sidecar's token alone (LAN_DEVICES_PLAN.md).
RUN mkdir -p /run/jbrain-lanwatch && chown appuser /run/jbrain-lanwatch \
 && chmod 0700 /run/jbrain-lanwatch
# The `camaudio_secrets` volume: camaudio.token alone (DOOR_TALK_PLAN.md §2). go2rtc reads it
# as root, cast as uid 1000 (this user).
RUN mkdir -p /run/jbrain-camaudio && chown appuser /run/jbrain-camaudio \
 && chmod 0700 /run/jbrain-camaudio
# The owner tunnel's two key volumes (jbrain/owner_tunnel/keys.py). The CA keys stay 0700;
# the site volume is read by the proxy, as root.
RUN mkdir -p /run/jbrain-owner-keys /run/jbrain-owner-site \
 && chown appuser /run/jbrain-owner-keys /run/jbrain-owner-site \
 && chmod 0700 /run/jbrain-owner-keys
USER appuser
# DuckDB's https reader, baked in so a state download never fetches an extension at run time
# (jbrain/mapplaces/overture.py loads it from here).
RUN python -c "import duckdb; duckdb.sql('INSTALL httpfs')"

EXPOSE 8000
CMD ["uvicorn", "jbrain.main:app", "--host", "0.0.0.0", "--port", "8000"]
