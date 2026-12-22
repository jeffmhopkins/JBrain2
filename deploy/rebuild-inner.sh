#!/bin/sh
# Rebuild ONE compose service, launched by the supervisor as a detached one-shot
# (docker:cli image) so it survives the target service — even the api/proxy it
# recreates — restarting beneath it. The project dir is mounted at its real host
# path, so compose's relative bind + build paths resolve correctly.
#
# A targeted subset of `jbrain update`: no git pull, no backup, no migrate — just
# `docker compose build <svc>` (a no-op for an image-only service) then `up -d <svc>`
# to recreate it. Used to apply a code/Dockerfile change already on the box (e.g. a
# new baked tts-stt voice) without a full system update.
#
# $1 is the compose service name; the supervisor validates it against the live
# service set and shell-quotes it before this runs, so it is a known-safe token.
set -eu

SERVICE="${1:?rebuild: missing service name}"

# The on-box LLM engine is never `up -d`'d here: naming a profiled service enables its profile,
# so that would START it, after a long build on a serving box. local_engine_rebuild builds it
# with the engine released, recreates it stopped, and starts it again only if it was up. The
# retired engines have no service left to build.
case "$SERVICE" in
  # ComfyUI's image compiles its ROCm runtime with every core, and `up -d` would start it even
  # if the owner switched it off: only the update builds it, quiesced, and keeps it off.
  comfyui)
    echo "[rebuild] comfyui is built by Ops → Update (a quiesced build that keeps its on/off state)"
    exit 1
    ;;
  local-llm|flash-next)
    echo "[rebuild] $SERVICE is a retired engine — Gufo is the only on-box engine, and Ops → Update removes what is left of this one"
    exit 1
    ;;
  gufo)
    . src/deploy/local-engine.sh
    echo "[rebuild] $SERVICE is the on-box engine: quiesced build, started again if it was up"
    rc=0
    local_engine_rebuild || rc=$?
    echo "[rebuild] $SERVICE: done (exit $rc)"
    exit "$rc"
    ;;
esac

echo "[rebuild] $SERVICE: building image"
docker compose build "$SERVICE"

echo "[rebuild] $SERVICE: recreating container"
docker compose up -d "$SERVICE"

echo "[rebuild] $SERVICE: done"
