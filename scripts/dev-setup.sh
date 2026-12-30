#!/usr/bin/env bash
# Bootstraps a complete development environment from a fresh checkout.
#
# Single source of truth for dev tooling: any PR that adds a dependency or
# tool must update this script (see docs/reference/DEVELOPMENT.md). Idempotent — it
# detects which parts of the project exist yet and skips the rest, so it
# stays valid at every phase of the roadmap.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

log() { printf '[dev-setup] %s\n' "$*"; }

# Skip a sync when the lockfile hasn't changed since the last successful run;
# stamp files make repeat sessions near-instant on a cached container.
STAMP_DIR="$ROOT/.dev-setup-stamps"
mkdir -p "$STAMP_DIR"

fresh() { # fresh <stamp-name> <lockfile> — 0 if stamp is current
  [ -f "$STAMP_DIR/$1" ] && [ -f "$2" ] && [ "$STAMP_DIR/$1" -nt "$2" ]
}

# --- System packages (ffmpeg: video frame sampling + audio extraction) ---
# jbrain.media shells out to ffmpeg/ffprobe for the analyze_video pipeline (and the
# backend test suite generates synthetic clips with them). Best-effort apt install,
# like dockerd above: never fatal — the feature degrades (media.ffmpeg_available())
# and its tests skip when the binaries are absent.
#
# --no-install-recommends and the retry/timeout options for the same reasons as the CI
# step this mirrors (.github/workflows/ci.yml): they cut 31 MB of the 94 MB fetch — GPU
# decode drivers and other desktop extras a headless box never reaches — and stop a
# stalled archive mirror from hanging session startup indefinitely.
if ! command -v ffmpeg >/dev/null 2>&1; then
  if command -v apt-get >/dev/null 2>&1 && sudo -n true 2>/dev/null; then
    log "installing ffmpeg (analyze_video frame sampling)"
    apt_opts="-o Acquire::Retries=3 -o Acquire::http::Timeout=30 -o Acquire::https::Timeout=30"
    # shellcheck disable=SC2086  # apt_opts is a deliberate list of flags to split
    sudo apt-get $apt_opts update -qq >/dev/null 2>&1 \
      && sudo apt-get $apt_opts install -y -qq --no-install-recommends ffmpeg >/dev/null 2>&1 \
      || log "WARNING: could not install ffmpeg — analyze_video tests will skip"
  else
    log "ffmpeg not installed and no apt/sudo — analyze_video tests will skip"
  fi
fi

# --- caddy (the owner site's real-Caddy tests) ---
# backend/tests/unit/test_owner_site.py runs the repo's Caddyfile in a real Caddy and skips
# without one. The same pinned, checksum-verified release CI installs
# (.github/actions/setup-caddy): bump both together. Never fatal.
if ! command -v caddy >/dev/null 2>&1; then
  caddy_version=2.10.2
  caddy_sha=5c218bc34c9197369263da7e9317a83acdbd80ef45d94dca5eff76e727c67cdd
  caddy_tgz="$(mktemp)"
  mkdir -p "$HOME/.local/bin"
  if curl -fsSL --retry 3 -o "$caddy_tgz" \
      "https://github.com/caddyserver/caddy/releases/download/v${caddy_version}/caddy_${caddy_version}_linux_amd64.tar.gz" \
    && echo "${caddy_sha}  ${caddy_tgz}" | sha256sum -c - >/dev/null 2>&1 \
    && tar -xzf "$caddy_tgz" -C "$HOME/.local/bin" caddy; then
    log "installed caddy ${caddy_version} to ~/.local/bin"
  else
    log "WARNING: could not install caddy — the owner-site tests will skip"
  fi
  rm -f "$caddy_tgz"
fi

# --- YOLOX-nano (the cameras' object detector, LAN_CAMERAS_PLAN.md W3f) ---
# The weights live in the rapidocr image (deploy/Dockerfile.rapidocr bakes them by the same
# URL and sha256: bump both together), never in git. Fetched here only so the real-model
# tests (backend/tests/unit/test_object_detector_model.py and the "real" case of
# test_camera_watcher_stream.py) can run on a workstation; they also need onnxruntime, which
# is the sidecar's and not the backend venv's:
#   (cd backend && uv run --with onnxruntime==1.20.1 pytest tests/unit/test_object_detector_model.py)
# Without either they skip. Never fatal.
yolox_path="$HOME/.cache/jbrain/models/yolox_nano.onnx"
yolox_sha=c789161ed43c8269fcd4e67c67eeeb4e80c622da2eb296a20bc6007bd18a0b7d
if ! { [ -f "$yolox_path" ] && echo "${yolox_sha}  ${yolox_path}" | sha256sum -c - >/dev/null 2>&1; }; then
  mkdir -p "$(dirname "$yolox_path")"
  yolox_tmp="$(mktemp)"
  if curl -fsSL --retry 3 -o "$yolox_tmp" \
      "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_nano.onnx" \
    && echo "${yolox_sha}  ${yolox_tmp}" | sha256sum -c - >/dev/null 2>&1; then
    mv "$yolox_tmp" "$yolox_path"
    log "fetched YOLOX-nano to ${yolox_path}"
  else
    rm -f "$yolox_tmp"
    log "WARNING: could not fetch YOLOX-nano — the real-model camera tests will skip"
  fi
fi

# --- Rhubarb Lip Sync (a talking puppet's mouth cues, PUPPETS_PLAN.md §1) ---
# The tts-stt image bakes it (deploy/Dockerfile.tts-stt, same version and sha256: bump both
# together) and serves it as /mouth. Fetched here only so the real-binary case of
# backend/tests/unit/test_tts_server.py can run on a workstation; it skips without it.
# Only the binary and its `res` model are kept. Never fatal.
rhubarb_dir="$HOME/.cache/jbrain/rhubarb"
rhubarb_sha=a9a9074862cff47b2d59b8bf399a678a3b0b74f9452ad6ad94cb292913dd8667
if [ ! -x "$rhubarb_dir/rhubarb" ] && ! command -v unzip >/dev/null 2>&1; then
  log "WARNING: no unzip — Rhubarb Lip Sync not fetched; the real lip-sync test will skip"
elif [ ! -x "$rhubarb_dir/rhubarb" ]; then
  rhubarb_zip="$(mktemp)"
  rhubarb_tmp="$(mktemp -d)"
  if curl -fsSL --retry 3 -o "$rhubarb_zip" \
      "https://github.com/DanielSWolf/rhubarb-lip-sync/releases/download/v1.14.0/Rhubarb-Lip-Sync-1.14.0-Linux.zip" \
    && echo "${rhubarb_sha}  ${rhubarb_zip}" | sha256sum -c - >/dev/null 2>&1 \
    && unzip -q "$rhubarb_zip" 'Rhubarb-Lip-Sync-1.14.0-Linux/rhubarb' 'Rhubarb-Lip-Sync-1.14.0-Linux/res/*' -d "$rhubarb_tmp"; then
    mkdir -p "$(dirname "$rhubarb_dir")"
    rm -rf "$rhubarb_dir"
    mv "$rhubarb_tmp/Rhubarb-Lip-Sync-1.14.0-Linux" "$rhubarb_dir"
    log "fetched Rhubarb Lip Sync to ${rhubarb_dir}"
  else
    log "WARNING: could not fetch Rhubarb Lip Sync — the real lip-sync test will skip"
  fi
  rm -rf "$rhubarb_zip" "$rhubarb_tmp"
fi

# --- direwolf (the APRS soft-TNC the sdr sidecar decodes with) ---
# Only needed to REGENERATE the captured KISS fixture
# (supervisor/tests/fixtures/aprs_kiss_frames.hex): the tests themselves parse that
# capture and need no radio and no direwolf, which is the point of capturing it. It
# ships `gen_packets` too, so the whole round trip — synthesize APRS audio, decode it,
# compare frames — can be re-run on a workstation when the parser changes.
# Never fatal: without it the fixture simply cannot be rebuilt.
if ! command -v direwolf >/dev/null 2>&1; then
  if command -v apt-get >/dev/null 2>&1 && sudo -n true 2>/dev/null; then
    log "installing direwolf (regenerating the APRS KISS fixture)"
    apt_opts="-o Acquire::Retries=3 -o Acquire::http::Timeout=30 -o Acquire::https::Timeout=30"
    # shellcheck disable=SC2086  # apt_opts is a deliberate list of flags to split
    sudo apt-get $apt_opts update -qq >/dev/null 2>&1 \
      && sudo apt-get $apt_opts install -y -qq --no-install-recommends direwolf >/dev/null 2>&1 \
      || log "WARNING: could not install direwolf — the APRS fixture cannot be regenerated"
  else
    log "direwolf not installed and no apt/sudo — the APRS fixture cannot be regenerated"
  fi
fi

# --- jbrain-predict (the Minecraft map's seed-predicted "satellite" layer) ---
# Built into the minecraft image by deploy/Dockerfile.minecraft; the tests stand in a fake
# for it, so this is only for rendering real predicted tiles on a workstation
# (MC_PREDICT_BIN=~/.cache/jbrain/jbrain-predict). The cubiomes commit MUST match the
# Dockerfile's CUBIOMES_COMMIT. Never fatal: without it the map draws real chunks only.
# Rebuilt whenever predict.c or the pin changes (the stamp beside it), so a workstation
# never keeps predicting with an older generator.
predict_bin="$HOME/.cache/jbrain/jbrain-predict"
cubiomes_commit=e61f90580cbdd883214a8054670dacae655e59c0
predict_stamp="$cubiomes_commit $(sha256sum deploy/minecraft/predict/predict.c | cut -d' ' -f1)"
if { [ ! -x "$predict_bin" ] || [ "$(cat "$predict_bin.stamp" 2>/dev/null)" != "$predict_stamp" ]; } \
  && command -v gcc >/dev/null 2>&1 && command -v git >/dev/null 2>&1; then
  log "building jbrain-predict (cubiomes $cubiomes_commit)"
  cub_dir="$(mktemp -d)"
  if git clone -q --filter=blob:none https://github.com/Cubitect/cubiomes "$cub_dir" \
    && git -C "$cub_dir" checkout -q "$cubiomes_commit" \
    && make -s -C "$cub_dir" libcubiomes >/dev/null 2>&1 \
    && mkdir -p "$(dirname "$predict_bin")" \
    && gcc -O2 -I"$cub_dir" -o "$predict_bin" deploy/minecraft/predict/predict.c \
      "$cub_dir/libcubiomes.a" -lm -pthread; then
    printf '%s' "$predict_stamp" >"$predict_bin.stamp"
  else
    log "WARNING: could not build jbrain-predict — local map tiles draw real chunks only"
  fi
  rm -rf "$cub_dir"
fi

# --- Python (backend + supervisor: FastAPI, pytest, ruff, pyright) ---
# backend/.python-version pins 3.13 so coverage's sys.monitoring core
# (COVERAGE_CORE=sysmon) is available — it cuts the pytest coverage overhead from
# ~+84% to ~+15%. `uv sync` below auto-fetches that interpreter; nothing to install
# by hand. CI (.github/workflows/ci.yml) pins the same runtime and sets the env var.
# supervisor/.python-version pins 3.13 too, and for a different reason: the sdr sidecar it
# tests runs on Debian trixie's CPython 3.13 (deploy/Dockerfile.sdr), and with no pin uv took
# the CI runner's system 3.14, for which the locked numpy has no wheel. The source build it fell
# back to (gcc 15, on that runner) measured the demodulator's filters wrong; test_sdr_demod.py
# caught it. The supervisor's own image is 3.12; pyright's 3.11 floor covers that gap.
ensure_uv() {
  if ! command -v uv >/dev/null 2>&1; then
    log "installing uv"
    curl -LsSf https://astral.sh/uv/install.sh | sh
    export PATH="$HOME/.local/bin:$PATH"
  fi
}

# Backend runtime deps are declared in backend/pyproject.toml and installed by the
# `uv sync --all-extras` below (no per-dep line here). New dependencies of note:
# the EMR importer's `pyzipper` (AES-encrypted ZIP extraction, docs/plans/EMR_IMPORT_PLAN.md
# §6.1), guarded by tests/unit/test_emr_deps.py; and `yt-dlp` (the analyze_stream tool's
# stream-URL → media-URL resolver, docs/archive/STREAM_ANALYSIS_PLAN.md), guarded by
# tests/unit/test_stream_deps.py; and `feedparser` (RSS/Atom parsing for the news_feed
# tool, docs/plans/NEWS_FEED_PLAN.md), guarded by tests/unit/test_feed_deps.py; and `sympy`
# (exact arithmetic for the `calculate` tool, docs/archive/EXACT_MATH_TOOLS_PLAN.md), guarded
# by tests/unit/test_math_deps.py; and `cmudict` (the pronunciation dictionary behind
# jbrain/g2p.py, which converts a panel's pet name to the phonemes MultiNet7 actually matches
# — docs/plans/ROOM_ENDPOINT_PLAN.md §10.4df), guarded by tests/unit/test_g2p.py, which pins
# output strings rather than presence because a missing dictionary degrades SILENTLY: the
# panel falls back to converting on-chip and nothing anywhere says so; and `tld` (the bundled
# Public Suffix List behind the browse tool's fetch-first gate, docs/plans/BROWSER_AGENT_PLAN.md
# B1), guarded by tests/unit/test_browse_gate.py; and `regex` (a pattern engine with a
# per-call timeout, for web_fetch's search across a GitHub repo snapshot,
# docs/archive/GITHUB_FETCH_PLAN.md), guarded by tests/unit/test_web_github.py; and `cryptography`
# (the owner tunnel's CAs, TLS leaf and device-CSR signing, docs/plans/OWNER_TUNNEL_PLAN.md
# §3.1), guarded by tests/unit/test_owner_keys.py; and `segno` (the enrollment QR the box's own
# screen shows, §3.5), guarded by tests/unit/test_owner_enrollment.py; and `numpy` with
# `soundfile` (the music loop toolkit, docs/plans/MUSIC_GEN_PLAN.md M2; soundfile's wheel bundles
# libsndfile with MP3), guarded by tests/unit/test_music_loop.py; and `duckdb` (reads one
# state's slice of the public Overture Maps places for the on-box stop names, jbrain/mapplaces;
# its `httpfs` extension is baked into the api image and fetched on first use here), guarded by
# tests/unit/test_map_places.py; and `markdown-it-py` (a report or Markdown document laid out as
# HTML for jerv's `make_pdf`, jbrain/agent/pdftools.py), guarded by tests/unit/test_pdftools.py.
# All are pure pip deps
# synced here (yt-dlp reuses the ffmpeg installed above); the smoke tests enforce CLAUDE.md
# rule #8.
#
# The `run_python` tool needs NO dependency here: its interpreter is the `pysandbox` compose
# service (deploy/Dockerfile.pysandbox), deliberately a separate container so nothing it runs
# shares this environment. A dev box without the stack running simply has the tool absent from
# the registry (an unset pysandbox_url drops the sidecar), which is the intended degrade.
#
# The `browse` tool needs no dependency here either (docs/plans/BROWSER_AGENT_PLAN.md): the
# browser is the `browser` compose service (Microsoft's playwright-mcp image) behind the
# `egress` proxy (deploy/Dockerfile.egress), and the backend speaks MCP to it over the httpx
# it already ships (jbrain/web/mcp_client.py) — no `mcp` SDK, no Playwright in this venv. The
# tests fake the server (tests/unit/browse_fakes.py), so a dev box needs no browser at all.
sync_python() { # sync_python <dir>
  local dir="$1" stamp="py-${1//\//-}"
  if [ ! -f "$dir/pyproject.toml" ]; then
    log "no $dir/pyproject.toml yet — skipping"
    return 0
  fi
  if fresh "$stamp" "$dir/uv.lock"; then
    log "$dir dependencies already current"
    return 0
  fi
  ensure_uv
  log "syncing $dir dependencies (uv sync --all-extras)"
  (cd "$dir" && uv sync --all-extras)
  touch "$STAMP_DIR/$stamp"
}

sync_python backend
sync_python supervisor
sync_python jlaunch

# --- Frontend (React/Vite, vitest, biome) ---
# npm deps of note: katex (math), leaflet (maps), xterm (the Coder and Jobs terminals), @novnc/novnc (the Coder
# desktop viewer), lowlight + highlight.js
# (chat code-block syntax color — a lazy chunk, curated grammars only), abcjs (a YuE2
# song's score drawn as notation on the song page — a lazy chunk, MIT).
if [ -f frontend/package.json ]; then
  if fresh node frontend/package-lock.json; then
    log "frontend dependencies already current"
  else
    log "installing frontend dependencies (npm install)"
    (cd frontend && npm install)
    touch "$STAMP_DIR/node"
  fi
else
  log "no frontend/package.json yet — skipping Node setup"
fi

# --- Docker (testcontainers integration tests + the LLM-in-the-middle harness) ---
# Best-effort: managed environments start their own daemon. This sandbox does
# not, and its kernel has no usable bridge networking, so we start dockerd
# bridge-less and the test/harness code falls back to host networking
# (tests/conftest.py pgvector_container, scripts/llm-harness.sh). Never fatal:
# unit tests and linters don't need Docker.
HARNESS_IMAGE="timescale/timescaledb-ha:pg17"  # prod Postgres image, also used by the harness
SEARXNG_IMAGE="${SEARXNG_IMAGE:-docker.io/searxng/searxng:2026.12.23-83df62b08}"  # jerv web search (stock stack service)
# Opt-in JBrain360 broker (`mqtt` profile), the same digest-pinned build compose runs.
MQTT_IMAGE="${MQTT_IMAGE:-iegomez/mosquitto-go-auth:latest@sha256:acd65f8566f22126e3bf3b72fe5bee8a5002ca57695f211b1904013953560c3f}"
BYPARR_IMAGE="${BYPARR_IMAGE:-ghcr.io/thephaseless/byparr@sha256:874f719518f617d03a60e03411fc5d090647e1a877041e81f8dc965927c7deb6}"  # bot-challenge solver (stock stack service)
# Base image for the locally-built `htmlrender` sidecar (HTML -> PNG). Pre-pulled because
# it carries Chromium plus its ~80 runtime apt packages, so a cold build on first
# `jbrain up` is a long, surprising wait.
HTMLRENDER_BASE_IMAGE="${HTMLRENDER_BASE_IMAGE:-mcr.microsoft.com/playwright/python:v1.64.1-noble}"
# Base for the locally-built `sdr` sidecar (docs/plans/SDR_RADIO_PLAN.md). Deliberately
# a plain slim Python: the service is stdlib plus the `rtl-sdr` apt package, so nothing
# else needs pre-pulling. Listed here so a new dependency in that image is a visible edit
# to this file (CLAUDE.md #8) rather than a silent one in the Dockerfile.
SDR_BASE_IMAGE="${SDR_BASE_IMAGE:-python:3.12-slim}"
# The sdr image also apt-installs `rtl-sdr` (librtlsdr + rtl_fm) and `ffmpeg` (the
# Opus encoder for the live listening stream). Both are image-level, not Python
# dependencies, and are named here so a change to them is a visible edit to this
# file (CLAUDE.md #8) rather than a silent one in the Dockerfile.

if ! docker info >/dev/null 2>&1; then
  if command -v dockerd >/dev/null 2>&1 && sudo -n true 2>/dev/null; then
    log "starting dockerd (bridge-less — sandbox kernel has no bridge networking)"
    sudo dockerd --iptables=false --bridge=none >/tmp/dockerd.log 2>&1 &
    for _ in $(seq 1 15); do docker info >/dev/null 2>&1 && break; sleep 1; done
  fi
fi

if docker info >/dev/null 2>&1; then
  log "docker daemon available — integration tests and the LLM harness can run"
  # Pre-pull the harness/Postgres image so the first integration run isn't
  # racing a Docker Hub rate limit; best-effort, retried a few times.
  if ! docker image inspect "$HARNESS_IMAGE" >/dev/null 2>&1; then
    log "pre-pulling $HARNESS_IMAGE (harness + integration DB)"
    for _ in 1 2 3; do docker pull "$HARNESS_IMAGE" >/dev/null 2>&1 && break; sleep 10; done \
      || log "WARNING: could not pre-pull $HARNESS_IMAGE — it will pull on first use"
  fi
  # Pre-pull the SearXNG image (jerv web search) so a `jbrain up`/update isn't a
  # cold pull; best-effort. CI never starts the service (web search/fetch are faked
  # via MockTransport), so this is local/dev only.
  if ! docker image inspect "$SEARXNG_IMAGE" >/dev/null 2>&1; then
    log "pre-pulling $SEARXNG_IMAGE (jerv web search)"
    for _ in 1 2 3; do docker pull "$SEARXNG_IMAGE" >/dev/null 2>&1 && break; sleep 10; done \
      || log "WARNING: could not pre-pull $SEARXNG_IMAGE — it will pull when the stack starts"
  fi
  # Pre-pull the opt-in MQTT broker image (JBrain360 M0, `mqtt` profile) so the
  # secure spine isn't a cold pull; best-effort. CI never runs the profile (the
  # auth/ACL endpoints are tested directly), so this is local/dev convenience only.
  if ! docker image inspect "$MQTT_IMAGE" >/dev/null 2>&1; then
    log "pre-pulling $MQTT_IMAGE (opt-in mqtt profile)"
    for _ in 1 2 3; do docker pull "$MQTT_IMAGE" >/dev/null 2>&1 && break; sleep 10; done \
      || log "WARNING: could not pre-pull $MQTT_IMAGE — it will pull when the profile is enabled"
  fi
  # Pre-pull the bot-challenge solver image (Byparr, stock stack) so a `jbrain up`/update
  # isn't a cold pull; best-effort. CI never starts the service (web fetch is faked via
  # MockTransport), so this is local/dev only.
  if ! docker image inspect "$BYPARR_IMAGE" >/dev/null 2>&1; then
    log "pre-pulling $BYPARR_IMAGE (bot-challenge solver)"
    for _ in 1 2 3; do docker pull "$BYPARR_IMAGE" >/dev/null 2>&1 && break; sleep 10; done \
      || log "WARNING: could not pre-pull $BYPARR_IMAGE — it will pull when the stack starts"
  fi
  # Pre-pull the htmlrender base (Chromium + its runtime deps) so building the locally-
  # built sidecar isn't a multi-minute cold pull on first `jbrain up`; best-effort. CI
  # never starts the service (the client is tested against a MockTransport), so this is
  # local/dev only.
  if ! docker image inspect "$HTMLRENDER_BASE_IMAGE" >/dev/null 2>&1; then
    log "pre-pulling $HTMLRENDER_BASE_IMAGE (htmlrender sidecar base)"
    for _ in 1 2 3; do docker pull "$HTMLRENDER_BASE_IMAGE" >/dev/null 2>&1 && break; sleep 10; done \
      || log "WARNING: could not pre-pull $HTMLRENDER_BASE_IMAGE — it will pull on first build"
  fi
else
  log "WARNING: no docker daemon — testcontainers integration tests and the LLM" \
      "harness will be skipped; unit tests and linters are unaffected"
fi

# --- Android app build (opt-in, NOT bootstrapped here) ---
# The JBrain app (android/) builds against the Android SDK — ~1 GB of
# downloads a web/CI container never needs — so it is provisioned separately by
# android/setup-android-sdk.sh, and CI's `android` job sets up its own SDK. JBrain
# Keyboard (android/keyboard, its own Gradle build) also needs the NDK, which that
# script installs. The app's first Gradle build also fetches sherpa-onnx's release AAR (on-phone
# hearing, 56 MB) into android/app/libs and checks it against its pinned sha256
# (android/app/build.gradle.kts); an --offline build needs that done once with the network on.
# The keyboard's first build also builds FUTO Swipe (android/keyboard/futo-swipe/build.sh: cmake,
# python3-venv with Python 3.12 or 3.13, ~4 minutes and a few hundred MB of pinned, checksummed
# downloads), and fetches CleverKeys' swipe model, beside the ONNX Runtime AAR Gradle fetches,
# likewise once with the network on.
# Mentioned here per the dev-setup single-source-of-truth rule; a no-op in dev.

# --- Local-network access / mDNS (production host only, NOT bootstrapped here) ---
# LAN access (docs/runbooks/LOCAL_ACCESS.md, on by default) installs avahi-daemon +
# python3-dbus + python3-gi on the deploy host (deploy/lan-setup.sh) so the box
# answers as jbrain.local via a CNAME alias; Caddy serves local HTTPS via its
# internal CA. That is a production-host concern with no dev equivalent — the
# proxy entrypoint renders the LAN site from JBRAIN_LAN_ADDR at container start.
# Mentioned here per the dev-setup single-source-of-truth rule; a no-op in dev.

# --- Local model hosting (opt-in, NOT bootstrapped here) ---
# Self-hosted models (Settings → LLM, AMD Strix Halo class box) are provisioned
# separately by scripts/local-llm-setup.sh: it downloads tens of GB of weights
# and starts a GPU service, so it must NEVER run from this auto-bootstrapped
# path (web/CI containers have no GPU). Mentioned here per the dev-setup
# single-source-of-truth rule; deliberately a no-op in dev.

# --- Image generation / ComfyUI (opt-in, NOT bootstrapped here) ---
# The Images launcher drives a ROCm ComfyUI serving FLUX.2 [klein] 4B
# on a gfx1151 box. Like the local LLM gateway it is a JBrain-managed compose
# service (the `comfyui` profile), provisioned SEPARATELY by
# scripts/comfyui-setup.sh: it downloads tens of GB of weights and starts a GPU
# service, so it must NEVER run from this auto-bootstrapped path (web/CI containers
# have no GPU); after that Ops → Update keeps the weights in sync
# (deploy/image-models-sync.sh). The backend's one image dependency, `websockets` (a client used to
# stream ComfyUI's live generation progress + previews — docs/archive/IMAGE_GEN_LIVE_PLAN.md),
# is a normal pyproject dep that `uv sync` above installs; nothing GPU-specific is
# bootstrapped here. Empty JBRAIN_COMFYUI_URL (the default) disables the feature, so this
# is a no-op in dev/CI. Mentioned here per the dev-setup
# single-source-of-truth rule (CLAUDE.md rule #8); see docs/runbooks/STRIX_HALO_SETUP.md
# ("Image generation"), docs/archive/IMAGE_GEN_SERVICE_PLAN.md, and docs/archive/IMAGE_GEN_LIVE_PLAN.md.

# --- Minecraft spawn-wreck design spike (opt-in, NOT bootstrapped here) ---
# spikes/minecraft-spawn-wreck/ generates the escape pod + mothership builds and
# renders previews with Blender, using Mojang's textures fetched into ~/.cache by its
# own fetch_textures.sh. Blender is a multi-hundred-MB apt install that no build, test
# or CI job needs, so it is deliberately not installed here. Mentioned per the
# dev-setup single-source-of-truth rule (CLAUDE.md rule #8).

# --- Gmail archivist (opt-in, NOT bootstrapped here) ---
# The `archivist` persona organizes a Gmail history via gmail_* tools over a thin
# httpx client (no new dependency — httpx is a normal pyproject dep). Auth is a
# one-time OAuth2 bootstrap done by the OWNER, never in dev/CI:
#   JBRAIN_GMAIL_CLIENT_ID=... JBRAIN_GMAIL_CLIENT_SECRET=... \
#     python scripts/gmail-oauth-bootstrap.py
# which mints JBRAIN_GMAIL_REFRESH_TOKEN to paste into config. Empty
# JBRAIN_GMAIL_REFRESH_TOKEN (the default) disables the feature and drops the gmail_*
# tools, so this is a no-op here. Mentioned per CLAUDE.md rule #8; full click-path in
# docs/archive/EMAIL_ARCHIVIST_PLAN.md ("OAuth setup" appendix).

# --- Endpoint firmware / ESP-IDF (opt-in, NOT bootstrapped here) ---
# firmware/ is the room endpoint's ESP32-S3 image (docs/plans/ROOM_ENDPOINT_PLAN.md). Its
# toolchain is ESP-IDF plus an Xtensa cross-compiler — ~2.5 GB of clone and another ~1 GB of
# toolchain — which would dominate the startup of every web session for a package almost no
# session touches. So it is deliberately NOT installed here, and the authority on whether the
# firmware builds is CI (.github/workflows/firmware.yml, pinned to v5.5.5, the version
# Waveshare's own examples for this board target).
#
# To build it locally anyway:
#   scripts/firmware-setup.sh          # one-time, ~10 min, installs into ~/esp-idf
#   . ~/esp-idf/export.sh && (cd firmware && idf.py build)
#   scripts/firmware-dist.sh           # REQUIRED after any firmware change
#
# firmware-c6/ (Jeff's ESP32-C6 jpanel) is the same shape on a RISC-V toolchain, also opt-in:
#   IDF_TARGETS=esp32c6 scripts/firmware-setup.sh
#   . ~/esp-idf/export.sh && (cd firmware-c6 && idf.py build)
#   scripts/firmware-dist.sh firmware-c6
# Its managed components — LVGL, the sh8601 display driver, esp_codec_dev and, since 0.0.19,
# joltwallet/littlefs for the notices' `storage` partition — are fetched by `idf.py` itself
# from the Espressif component registry, at the exact versions and content hashes
# firmware-c6/dependencies.lock pins, so there is nothing more to install for them.
#
# That third step is not optional bookkeeping: the built images in firmware/dist/ ARE the
# distribution — the box flashes them off its own checkout instead of downloading a release
# — so a firmware change that skips it ships the old image under a new version number.
# firmware.yml rebuilds and fails the PR when dist/ is not byte-for-byte what the source
# produces, so this is caught, but it is caught in CI rather than here.
#
# firmware-c6's app framework also runs on the host with no ESP-IDF at all: its pure-C suite
# (`make -C firmware-c6/host test`) needs only a C compiler, and the LVGL sim
# (`firmware-c6/sim/render.sh <out-dir>`) only cmake and a C compiler — it fetches its pinned
# LVGL release at configure time. Both already exist in this container, so nothing is
# installed here for them.
#
# Its color emoji (0.0.23) are generated C, committed: `firmware-c6/tools/gen_emoji.py` is plain
# Python with no dependencies, and fetches the Noto Color Emoji PNGs that
# `components/ui_kit/emoji/emoji_set.txt` names (sha256-pinned, tag v2.051) into
# ~/.cache/jbrain-emoji on first run. Nothing is installed here for it, and neither the IDF build
# nor the sim needs the network for emoji.
#
# The twins' panel has a browser bench (`docs/mocks/jpanel-s3/`): its own UI code compiled to
# WebAssembly by `firmware/mock/build.sh`. That needs a clang with the wasm32 target (this
# container's clang 18 has it) and fetches the rest itself — wasi-sdk 24's sysroot and builtins,
# sha256-pinned, and binaryen's wasm-opt from npm — into ~/.cache/jbrain-wasm on first run, so
# nothing is installed here for it either. `node firmware/mock/smoke.mjs` drives the result.
#
# Mentioned here per the dev-setup single-source-of-truth rule (CLAUDE.md rule #8).

# --- Panel flasher / `endpoint` sidecar (opt-in, NOT bootstrapped here) ---
# deploy/endpoint/ flashes a room-endpoint panel over the box's USB port, and reads that
# panel's console back over the same one (Ops -> Room endpoints), and loads MicroPython
# and the GrowBot firmware onto the desk robot's Pico 2 W (deploy/endpoint/pico.py). Its
# dependencies — esptool, esp-idf-nvs-partition-gen, pyserial, mpremote (pip) and
# picotool 2.x (Debian trixie's apt package) — live inside its
# own image (deploy/Dockerfile.endpoint), not in any dev venv, so there is nothing to
# bootstrap. It is STOCK STACK rather than profile-gated (unlike `sdr`, which needs a
# dongle most boxes do not have): gating it would have meant an .env edit on the host to
# enable a feature reachable only through the PWA, which is CLAUDE.md #10 read backwards.
# Nothing runs in dev/CI regardless — no compose here. The pure halves ARE tested:
# supervisor's pytest loads
# deploy/endpoint/*.py by path and its pyright typechecks them, exactly as it does for
# deploy/sdr (CLAUDE.md #11). Mentioned per rule #8; see
# docs/plans/ROOM_ENDPOINT_PLAN.md §10.

# --- TV casting / `cast` sidecar (stock stack, NOT bootstrapped here) ---
# deploy/cast/ watches the house's Chromecast TVs (the jpanel Cast spike). Its one dependency,
# PyChromecast, is pinned in its image (deploy/Dockerfile.cast) AND in supervisor's dev extra,
# which the supervisor venv above already installs: supervisor's pytest loads deploy/cast/*.py
# by path and its pyright typechecks them (CLAUDE.md #11). No compose runs here, so there is
# nothing else to set up. Mentioned per rule #8; see deploy/cast/README.md.

# --- Camera audio / `camaudio` (stock stack, NOT bootstrapped here) ---
# deploy/camaudio/ runs go2rtc from a digest-pinned image (deploy/Dockerfile.camaudio) for the
# cameras' microphones and speakers; the api reaches it over HTTP and RTSP and its tests use a
# fake, so nothing here installs go2rtc. The motion watcher reads each camera's substream
# through it with the system ffmpeg (installed above); its stream test stands go2rtc in with
# a second ffmpeg pushing over RTSP. Mentioned per rule #8; see docs/plans/DOOR_TALK_PLAN.md §2
# and docs/plans/LAN_CAMERAS_PLAN.md W3f.

# --- The house's DNS / `adguard` (stock stack, NOT bootstrapped here) ---
# deploy/adguard/ runs AdGuard Home from a digest-pinned image (deploy/Dockerfile.adguard)
# with apache2-utils for bcrypt; nothing here installs it. Its config pinning (pin.awk) is
# tested by supervisor's pytest with the system `awk`. Mentioned per rule #8; see
# docs/runbooks/HOME_DNS.md.

# --- Dave simulator (opt-in, NOT bootstrapped here) ---
# growbot/sim/ runs the real creature page (headless Chromium) against GrowBot_Training's
# MuJoCo sim body, so Dave can be tested end to end without the robot or a phone. It needs
# a sibling GrowBot_Training checkout (installed editable), Playwright for Python with a
# Chromium, imageio[ffmpeg] for the run video, and libosmesa6 for headless MuJoCo
# rendering; growbot/sim/requirements.txt pins the Python side and growbot/sim/README.md
# gives the commands. A live run also needs an owner debug token. None of it is installed
# by default because nothing in CI runs a browser against it: the backend suite tests its
# pure halves by path (backend/tests/unit/test_growbot_sim.py). Mentioned per rule #8.

# --- Video renderer sidecar (image-only, NOT bootstrapped here) ---
# deploy/videorender runs the HyperFrames CLI (npm, pinned by its package-lock.json) with a
# pinned Chrome headless shell and ffmpeg, all inside deploy/Dockerfile.videorender. Nothing
# here installs them: the backend suite tests server.py by path with a fake CLI
# (backend/tests/unit/test_videorender_server.py), and CI's `docker build` of the image runs
# a real smoke render. To try the real CLI by hand, `npm ci` in deploy/videorender with Node
# >= 22.19 and set HYPERFRAMES_BROWSER_PATH. Mentioned per rule #8.

log "done"
