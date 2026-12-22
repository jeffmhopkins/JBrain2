#!/bin/sh
# The on-box LLM engine, Gufo, on every path that starts it.
#
# A LIBRARY, sourced (`. src/deploy/local-engine.sh`) by the scripts that bring the engine up:
# deploy/update-inner.sh, deploy/local-models-sync.sh, scripts/local-llm-setup.sh, and the
# one-service deploys deploy/refresh-inner.sh / deploy/rebuild-inner.sh. It defines functions
# and runs nothing.
#
# Gufo (the `gufo` service, GUFO_ENGINE_PLAN.md) is the ONLY engine. The standard `local-llm`
# gateway and the `flash-next` ("Pooled") container are retired: their services are gone from
# docker-compose.yml, and local_engine_retire removes whatever a box still holds of them. There
# is no fallback. Gufo is built, created and started only once one of its models is installed;
# a box without one runs no local engine, and the log says so in words the PWA shows.
#
# Gufo answers at the network alias `local-llm`, the hostname every client already uses.
#
# Every `up` carries --no-build: an implicit compose build of the Gufo image is a full Nix
# build, and the model sync runs these helpers with the stack up and serving, unbounded. The
# image is built in exactly two places, each bounded and each with the engine stopped:
# update-inner.sh's quiesced window (local_engine_select) and an engine refresh/rebuild
# (local_engine_rebuild). No image means no engine.
#
# POSIX sh: it runs inside the bash-less docker:cli updater. Every caller runs from the
# install dir (docker-compose.yml + .env + ./src).

# shellcheck disable=SC2034  # ENGINE, SELECTED_ENGINE, GUFO_READY, LOCAL_ENGINE_STARTED are read by the scripts that source this.

local_engine_say() { printf '[local-engine] %s\n' "$*"; }

# Optional command prefixes, each a deliberately word-split command (`run_bounded <seconds>`).
# update-inner.sh sets them to its bounded runner, because it calls these with the stack
# quiesced, where a `compose run` that never starts would hang the whole update.
#   RUNNER         short reads (settings, catalog)
#   UNLOAD_RUNNER  the model release before a stop — walks every resident model, so longer
#   BUILD_RUNNER   the Gufo image build
# Outside the update they fall back to `timeout` where the platform has one.
_le_timeout() { if command -v timeout >/dev/null 2>&1; then echo "timeout $1"; fi; }
LOCAL_ENGINE_RUNNER="${LOCAL_ENGINE_RUNNER:-$(_le_timeout 120)}"
LOCAL_ENGINE_UNLOAD_RUNNER="${LOCAL_ENGINE_UNLOAD_RUNNER:-$(_le_timeout 300)}"
# The Coder-aware unload waits up to 300 s for in-flight Coder completions, then unloads.
LOCAL_ENGINE_CODER_UNLOAD_RUNNER="${LOCAL_ENGINE_CODER_UNLOAD_RUNNER:-$(_le_timeout 420)}"
LOCAL_ENGINE_BUILD_RUNNER="${LOCAL_ENGINE_BUILD_RUNNER:-$(_le_timeout 1800)}"
# How long to wait for a stopped engine's memory to come back, and how often to look.
LOCAL_ENGINE_SETTLE_S="${LOCAL_ENGINE_SETTLE_S:-90}"
LOCAL_ENGINE_POLL_S="${LOCAL_ENGINE_POLL_S:-3}"

# The engine's service, which is also its compose profile (jbrain.llm.engine.SERVICE).
LOCAL_ENGINE_SERVICE=gufo
LOCAL_ENGINE_GUFO_IMAGE="jbrain2-gufo:local"
# What the retired engines left on a box: their compose services, their images, and the
# fixed-name model containers of the jobs that ran on them (the perplexity run, G1's llama.cpp
# probe). Removed by local_engine_retire.
LOCAL_ENGINE_RETIRED_SERVICES="local-llm flash-next"
LOCAL_ENGINE_RETIRED_IMAGES="jbrain2-local-llm:local jbrain2-flash-next:local"
LOCAL_ENGINE_RETIRED_CONTAINERS="jbrain-flash-next-perplexity jbrain-gufo-probe-llama"

# The owner-facing name (jbrain.llm.engine.LABEL), for the update log the PWA shows.
local_engine_label() { echo Gufo; }

_le_last_line() { printf '%s\n' "${1:-}" | tr -d '\r' | sed '/^[[:space:]]*$/d' | tail -n1 | tr -d ' '; }

# The engine setting, through the api image's CLI. It always names Gufo now (the CLI
# normalises a stored `standard` or `flash-next`), and so does any unreadable answer.
local_engine_read() {
  # shellcheck disable=SC2086  # the runner is a deliberately word-split command prefix.
  $LOCAL_ENGINE_RUNNER docker compose run --rm --no-deps -T api python -m jbrain.cli local-engine \
    >/dev/null 2>&1 || true
  echo gufo
}

# The ids LOCAL_MODELS (.env) says are installed, space-separated. That line is written only
# by automation (the model sync), so it is the record of what has weights on disk.
local_engine_installed_ids() {
  grep '^LOCAL_MODELS=' .env 2>/dev/null | tail -n1 | sed 's/^LOCAL_MODELS=//' \
    | tr -d '[]" ' | tr ',' ' ' || true
}

# Whether any id in $1 (a whitespace list) is a Gufo model, by the catalog's own `engine`
# field — so a later variant needs no edit here. Only an entry whose engine is `gufo` counts:
# the hidden weights base it reads (qwen4-35b-a3b-q8e) is not one. Prints `yes`, `no` or
# `unknown`: a catalog read that times out or fails is NOT a "no", because callers act
# destructively on "no" (deleting the image, the config file). An empty list is a clean `no`.
local_engine_answer() {
  if [ -z "$(printf '%s' "${1:-}" | tr -d '[:space:]')" ]; then
    echo no
    return 0
  fi
  # shellcheck disable=SC2086  # the runner is a deliberately word-split command prefix.
  _le_out="$($LOCAL_ENGINE_RUNNER docker compose run --rm --no-deps -T -e IDS="$1" -e ENGINE=gufo api python -c '
import os
from jbrain.llm import local_catalog
ids = os.environ["IDS"].split()
engine = os.environ["ENGINE"]
print("yes" if any(getattr(local_catalog.get(i), "engine", "") == engine for i in ids) else "no")
' 2>/dev/null || true)"
  case "$(_le_last_line "$_le_out")" in
    yes) echo yes ;;
    no) echo no ;;
    *) echo unknown ;;
  esac
}

# Succeeds only on a definite yes.
local_engine_any() { [ "$(local_engine_answer "${1:-}")" = yes ]; }

local_engine_image_present() {
  docker image inspect "$LOCAL_ENGINE_GUFO_IMAGE" >/dev/null 2>&1
}

# "1" when Gufo can run: one of its models is installed per LOCAL_MODELS AND its image exists
# (nothing here builds one). Else empty. The value local_engine_start takes.
local_engine_ready() {
  if local_engine_any "$(local_engine_installed_ids)" && local_engine_image_present; then
    echo 1
  fi
}

# "Up" = holds (or is about to re-take) its memory: running, paused, restarting or removing —
# the one predicate the supervisor (gateway.ENGINE_UP_STATES) and the api (llm.engine.UP_STATES)
# share. A crash-looping (restarting) engine re-allocates on every loop, so it is released and
# stopped like a running one, never skipped as down.
_le_running() {
  [ -n "$(docker compose --profile "$LOCAL_ENGINE_SERVICE" ps -q --status running --status paused \
    --status restarting --status removing "$LOCAL_ENGINE_SERVICE" 2>/dev/null)" ]
}

_le_mem_available_kb() {
  awk '/^MemAvailable:/ { print $2; exit }' /proc/meminfo 2>/dev/null || echo 0
}

# Release the models through the gateway (the `local-llm` alias reaches whatever engine answers
# it). Best-effort: an engine that is unreachable or holds nothing is a success.
_le_unload() {
  # shellcheck disable=SC2086  # the runner is a deliberately word-split command prefix.
  $LOCAL_ENGINE_UNLOAD_RUNNER docker compose run --rm --no-deps -T api \
    python -m jbrain.cli local-llm-unload >/dev/null 2>&1 \
    || local_engine_say "unload skipped ($1 unreachable?)"
}

# Wait, bounded, until `$1` (a command that succeeds while the engine is still up) fails and
# MemAvailable has stopped climbing. Starting anything while tens of GB are still being
# reclaimed is the allocation collision the update's pre-build release exists to avoid.
_le_settle() {
  _le_waited=0
  _le_prev="$(_le_mem_available_kb)"
  while [ "$_le_waited" -lt "$LOCAL_ENGINE_SETTLE_S" ]; do
    sleep "$LOCAL_ENGINE_POLL_S"
    _le_waited=$((_le_waited + LOCAL_ENGINE_POLL_S))
    [ "$LOCAL_ENGINE_POLL_S" -gt 0 ] || _le_waited=$((_le_waited + 1))
    _le_now="$(_le_mem_available_kb)"
    # Settled: the container is down and memory grew by under 512 MB since the last look.
    if ! "$1" && [ $((_le_now - _le_prev)) -lt 524288 ]; then
      local_engine_say "$2 stopped; memory settled after ${_le_waited}s"
      return 0
    fi
    _le_prev="$_le_now"
  done
  local_engine_say "WARNING: $2 not settled after ${_le_waited}s — continuing"
  return 0
}

# Take Gufo down without dumping its memory on the kernel all at once: release its models,
# stop it, then wait until it is gone and memory has settled.
local_engine_release() {
  if ! _le_running; then
    docker compose --profile "$LOCAL_ENGINE_SERVICE" stop "$LOCAL_ENGINE_SERVICE" >/dev/null 2>&1 || true
    return 0
  fi
  local_engine_say "releasing $LOCAL_ENGINE_SERVICE's models before stopping it"
  _le_unload "$LOCAL_ENGINE_SERVICE"
  docker compose --profile "$LOCAL_ENGINE_SERVICE" stop "$LOCAL_ENGINE_SERVICE" >/dev/null 2>&1 || true
  _le_settle _le_running "$LOCAL_ENGINE_SERVICE"
}

# The retired engines' containers in this project, by the compose labels: the services are
# gone from the compose file, so `docker compose` can no longer name them. $1 is extra
# `docker ps` flags (the up-state filters).
_le_retired_ids() {
  for _le_svc in $LOCAL_ENGINE_RETIRED_SERVICES; do
    # shellcheck disable=SC2086  # $1 is a deliberately word-split flag list.
    docker ps -aq $1 --filter "label=com.docker.compose.project=${COMPOSE_PROJECT_NAME:-jbrain}" \
      --filter "label=com.docker.compose.service=$_le_svc" 2>/dev/null || true
  done
}

_le_retired_running() {
  [ -n "$(_le_retired_ids '--filter status=running --filter status=paused --filter status=restarting --filter status=removing')" ]
}

# Remove what the retired engines (standard, Pooled) left behind: their containers, the
# fixed-name job containers, the Pooled engine's config file and their images. Idempotent and
# cheap when there is nothing (a few `docker ps` and `image inspect` calls), so every update
# and every engine start runs it. A retired engine still up has its models released first,
# then is stopped and left to settle, for the same reason as local_engine_release. Every step
# is best-effort: a leftover that will not go keeps the box no worse than before.
local_engine_retire() {
  if _le_retired_running; then
    local_engine_say "a retired engine is still running — releasing its models before removing it"
    _le_unload "the retired engine"
    # shellcheck disable=SC2046  # one id per word.
    docker stop -t 30 $(_le_retired_ids '--filter status=running --filter status=paused --filter status=restarting') \
      >/dev/null 2>&1 || true
    _le_settle _le_retired_running "the retired engine"
  fi
  for _le_id in $(_le_retired_ids ''); do
    docker rm -f "$_le_id" >/dev/null 2>&1 \
      && local_engine_say "removed a retired engine's container ($_le_id)"
  done
  for _le_name in $LOCAL_ENGINE_RETIRED_CONTAINERS; do
    # Looked up first: `rm -f` of a missing container succeeds, which would log a removal
    # on every update.
    docker container inspect "$_le_name" >/dev/null 2>&1 || continue
    docker rm -f "$_le_name" >/dev/null 2>&1 \
      && local_engine_say "removed the retired job container $_le_name"
  done
  if [ -f "$PWD/local-models/llama-swap.flash-next.yaml" ]; then
    rm -f -- "$PWD/local-models/llama-swap.flash-next.yaml" \
      && local_engine_say "removed the retired Pooled engine's llama-swap.flash-next.yaml"
  fi
  for _le_img in $LOCAL_ENGINE_RETIRED_IMAGES; do
    _le_size="$(docker image inspect -f '{{.Size}}' "$_le_img" 2>/dev/null || true)"
    case "$_le_size" in '' | *[!0-9]*) continue ;; esac
    if docker image rm -f "$_le_img" >/dev/null 2>&1; then
      local_engine_say "removed the retired engine image $_le_img (freed $((_le_size / 1073741824)) GB)"
    else
      local_engine_say "WARNING: could not remove the retired engine image $_le_img"
    fi
  done
  return 0
}

# The update's first release, while the api is still up with Coder admission closed: wait
# (bounded, in the CLI) for Coder completions in flight before unloading. The CLI runs INSIDE
# the running api (`exec`), because the api answers its in-flight count on loopback only —
# no other container can read it. The running api can be the OLD image, whose CLI has no
# --wait-for-coder (argparse exits 2), and `exec` fails outright when the api is down: on any
# failure the plain unload runs from a one-off container, as it did before the wait existed.
#
# It then REMOVES the engines itself — the retired ones and Gufo — rather than leaving that to
# the caller. The first update after the retirement runs the PREVIOUS update-inner.sh (sh keeps
# the old file open across the `git pull`) against this library and the new compose file, and
# that script's own `rm -sf local-llm flash-next gufo` fails wholesale on the missing services:
# Gufo would stay, be restarted by the quiesce restore and loaded by the keep-warm prime in the
# middle of the build. This is the old script's first library call, so removing here covers it.
# The current update-inner.sh removes Gufo right after; on a removed container that is a no-op.
# Returns the unload's status, which the caller logs.
local_engine_unload_for_update() {
  _le_rc=0
  _le_urc=0
  # shellcheck disable=SC2086  # the runner is a deliberately word-split command prefix.
  $LOCAL_ENGINE_CODER_UNLOAD_RUNNER docker compose exec -T api \
    python -m jbrain.cli local-llm-unload --wait-for-coder || _le_rc=$?
  if [ "$_le_rc" -ne 0 ]; then
    local_engine_say "Coder-aware unload unavailable (exit $_le_rc); unloading without the wait"
    # shellcheck disable=SC2086  # the runner is a deliberately word-split command prefix.
    $LOCAL_ENGINE_UNLOAD_RUNNER docker compose run --rm --no-deps -T api \
      python -m jbrain.cli local-llm-unload || _le_urc=$?
  fi
  local_engine_retire
  _le_was=''
  if _le_running; then _le_was=1; fi
  docker compose --profile "$LOCAL_ENGINE_SERVICE" rm -sf "$LOCAL_ENGINE_SERVICE" >/dev/null 2>&1 || true
  # The old script's own wait polls the missing services, so it cannot see this one go.
  [ -z "$_le_was" ] || _le_settle _le_running "$LOCAL_ENGINE_SERVICE"
  return "$_le_urc"
}

# Record Gufo as the EFFECTIVE engine, for the api, with $1 (when set) the reason it is not
# serving — the engine card shows it. Best-effort: an unreachable DB leaves the last value,
# and the next start writes it again.
local_engine_set_effective() {
  if [ -n "${1:-}" ]; then
    # shellcheck disable=SC2086  # the runner is a deliberately word-split command prefix.
    $LOCAL_ENGINE_RUNNER docker compose run --rm --no-deps -T api \
      python -m jbrain.cli set-local-engine-effective gufo --reason "$1" >/dev/null 2>&1 \
      || local_engine_say "WARNING: could not record gufo as the effective engine"
    return 0
  fi
  # shellcheck disable=SC2086  # the runner is a deliberately word-split command prefix.
  $LOCAL_ENGINE_RUNNER docker compose run --rm --no-deps -T api \
    python -m jbrain.cli set-local-engine-effective gufo >/dev/null 2>&1 \
    || local_engine_say "WARNING: could not record gufo as the effective engine"
}

# Bring up the engine.
#
#   local_engine_start READY            READY is "1" when Gufo can run (local_engine_ready,
#                                       captured once by the caller)
#   local_engine_start ENGINE READY     the previous update-inner.sh's shape: ENGINE was the
#                                       owner's setting (always `gufo` now), READY the ready
#                                       list. The first update after the retirement runs that
#                                       old script against this library, and READY is still
#                                       this library's local_engine_ready, so it is read the
#                                       same way. An engine name alone never means ready.
#
# Whatever the retired engines left is removed first. Gufo not ready — no Gufo model installed,
# or no image — starts nothing and SAYS SO; the owner reads this in the PWA's update log. A
# failed start is logged the same way and returns non-zero. Sets LOCAL_ENGINE_STARTED to gufo
# when it started, empty otherwise.
local_engine_start() {
  LOCAL_ENGINE_STARTED=''
  if [ "$#" -ge 2 ]; then _le_ready="$2"; else _le_ready="${1:-}"; fi
  local_engine_retire
  case "$_le_ready" in
    1) ;;
    *)
      local_engine_say "no on-box engine started: Gufo is not installed or has no image (install it from Settings -> On-box models, then Ops -> Update)"
      local_engine_set_effective "Gufo is not installed or has no image"
      return 0
      ;;
  esac
  _le_rc=0
  docker compose --profile "$LOCAL_ENGINE_SERVICE" up -d --no-build "$LOCAL_ENGINE_SERVICE" || _le_rc=$?
  if [ "$_le_rc" -eq 0 ]; then
    LOCAL_ENGINE_STARTED=gufo
    local_engine_set_effective
    local_engine_say "Gufo engine started"
    return 0
  fi
  local_engine_say "WARNING: the Gufo engine did not start — no on-box engine is serving (Ops -> Update tries again)"
  local_engine_set_effective "the Gufo engine did not start on the last update"
  return "$_le_rc"
}

# Rebuild the Gufo image for deploy/refresh-inner.sh and deploy/rebuild-inner.sh.
#
# A plain `up -d gufo` there would start it, and its implicit build is a long compile on a
# serving box. So an engine refresh is a QUIESCED build, the same discipline as the update's:
# release Gufo if it is up (models unloaded, stopped, memory settled), build under the bounded
# runner, recreate the container STOPPED (`up --no-start --no-build`), then start it again only
# if it was up before. The supervisor refuses any engine /start or /restart while the one-shot
# runs, so nothing restarts it underneath the build.
#
# A failed build keeps the previous image (compose leaves it), still brings the engine back,
# and returns non-zero so the one-shot reads as failed.
local_engine_rebuild() {
  _le_was=''
  if _le_running; then _le_was=1; fi
  [ -z "$_le_was" ] || local_engine_release
  _le_brc=0
  local_engine_say "building $LOCAL_ENGINE_SERVICE with no engine running (bounded)"
  # shellcheck disable=SC2086  # the runner is a deliberately word-split command prefix.
  $LOCAL_ENGINE_BUILD_RUNNER docker compose --profile "$LOCAL_ENGINE_SERVICE" build "$LOCAL_ENGINE_SERVICE" \
    || { _le_brc=1; local_engine_say "WARNING: $LOCAL_ENGINE_SERVICE did not build — keeping its previous image"; }
  docker compose --profile "$LOCAL_ENGINE_SERVICE" up --no-start --no-build "$LOCAL_ENGINE_SERVICE" >/dev/null 2>&1 \
    || { _le_brc=1; local_engine_say "WARNING: could not recreate $LOCAL_ENGINE_SERVICE (stopped)"; }
  if [ -n "$_le_was" ]; then
    local_engine_say "bringing the engine back"
    local_engine_start "$(local_engine_ready)" || _le_brc=1
  else
    local_engine_say "the engine was not running before; $LOCAL_ENGINE_SERVICE is left created and stopped"
  fi
  return "$_le_brc"
}

# The update's engine decision, run once after the image build (update-inner.sh). Sets:
#   SELECTED_ENGINE, ENGINE  gufo, the only engine
#   GUFO_READY               "1" when a Gufo model is installed and its image exists
#
# The image is BUILT here, bounded, only when a Gufo model is installed (LOCAL_MODELS) or queued
# for install and not queued for removal — a box that never provisions it never builds it, and
# a first install has its image ready when the model sync lands the weights rather than one
# update later. The image and Gufo's cache volume are DELETED only on a definite "no" from the
# catalog: a read that failed (timeout, DB, an old api image) leaves them.
local_engine_select() {
  SELECTED_ENGINE="$(local_engine_read)"
  ENGINE=gufo
  GUFO_READY=''
  # shellcheck disable=SC2086  # the runner is a deliberately word-split command prefix.
  _le_queued="$($LOCAL_ENGINE_RUNNER docker compose run --rm --no-deps -T api \
    python -m jbrain.cli local-provision-ids 2>/dev/null || true)"
  # shellcheck disable=SC2086  # the runner is a deliberately word-split command prefix.
  _le_removing="$($LOCAL_ENGINE_RUNNER docker compose run --rm --no-deps -T api \
    python -m jbrain.cli local-remove-ids 2>/dev/null || true)"
  _le_ids=''
  for _le_id in $(local_engine_installed_ids) $_le_queued; do
    # Catalog ids only: a TIMEOUT line from a bounded runner is words, not ids.
    printf '%s' "$_le_id" | grep -Eq '^[A-Za-z0-9._-]+$' || continue
    if printf '%s\n' "$_le_removing" | grep -qxF "$_le_id"; then continue; fi
    _le_ids="$_le_ids $_le_id"
  done
  case "$(local_engine_answer "$_le_ids")" in
    yes)
      local_engine_say "a Gufo model is installed or queued — building the gufo engine image"
      # shellcheck disable=SC2086  # the runner is a deliberately word-split command prefix.
      $LOCAL_ENGINE_BUILD_RUNNER docker compose --profile "$LOCAL_ENGINE_SERVICE" build "$LOCAL_ENGINE_SERVICE" \
        || local_engine_say "WARNING: the gufo image did not build — keeping its previous image, if any"
      GUFO_READY="$(local_engine_ready)"
      ;;
    no)
      # Uninstalled (or never installed): the pre-build release already removed its
      # container; drop the image and the cache volume (its weight digests and primed
      # prefixes) too, so backing out from the PWA leaves nothing behind.
      docker image rm "$LOCAL_ENGINE_GUFO_IMAGE" >/dev/null 2>&1 || true
      docker volume rm "${COMPOSE_PROJECT_NAME:-jbrain}_gufo_cache" >/dev/null 2>&1 || true
      ;;
    *)
      local_engine_say "could not read the catalog — leaving the gufo image as it is"
      GUFO_READY="$(local_engine_ready)"
      ;;
  esac
  if [ -z "$GUFO_READY" ]; then
    local_engine_say "Gufo is not installed or has no image — no on-box engine runs until it is (Settings -> On-box models)"
  fi
  local_engine_say "local engine: gufo (ready: ${GUFO_READY:-no})"
  return 0
}
