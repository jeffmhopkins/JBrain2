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
# image is built in exactly two places, each bounded and each with the engine stopped (an
# update that leaves Gufo up, local_engine_keepable, builds no image for it):
# update-inner.sh's quiesced window (local_engine_select) and an engine refresh/rebuild
# (local_engine_rebuild). No image means no engine.
#
# POSIX sh: it runs inside the bash-less docker:cli updater. Every caller runs from the
# install dir (docker-compose.yml + .env + ./src).

# shellcheck disable=SC2034  # ENGINE, SELECTED_ENGINE, GUFO_READY, GUFO_BUILT, LOCAL_ENGINE_STARTED are read by the scripts that source this.

local_engine_say() { printf '[local-engine] %s\n' "$*"; }

# Optional command prefixes, each a deliberately word-split command (`run_bounded <seconds>`).
# update-inner.sh sets them to its bounded runner, because it calls these with the stack
# quiesced, where a `compose run` that never starts would hang the whole update.
#   RUNNER         short reads (settings, catalog)
#   UNLOAD_RUNNER  the model release before a stop — walks every resident model, so longer
#   BUILD_RUNNER   the Gufo image build
# Outside the update they fall back to `timeout` where the platform has one, run as
# update-inner.sh's run_bounded runs it: --foreground where supported and stdin from
# /dev/null, because plain `timeout` under a terminal (`sudo jbrain update`) puts compose in
# a background process group that the kernel stops on terminal access, and again after the
# ceiling's SIGTERM, so the timeout never ends it. The CODER_UNLOAD default hung an update exactly so.
_le_bounded() {
  _le_limit="$1"
  shift
  if timeout --foreground 1 true >/dev/null 2>&1; then
    timeout --foreground "$_le_limit" "$@" </dev/null
  else
    timeout "$_le_limit" "$@" </dev/null
  fi
}
_le_timeout() { if command -v timeout >/dev/null 2>&1; then echo "_le_bounded $1"; fi; }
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
# normalizes a stored `standard` or `flash-next`), and so does any unreadable answer.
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

# --- the next Gufo, beside the current one (GUFO_ENGINE_PLAN G8) ------------------------------
#
# The image holds one Gufo, or that one and `gufo-next`: upstream's main with the same patches,
# which the owner can switch to and compare. It is built after the current one and over the same
# tag only when it succeeds, so a next build that fails, or runs out of time, costs nothing but
# the choice of it.
LOCAL_ENGINE_NEXT_MARKER="${LOCAL_ENGINE_NEXT_MARKER:-local-models/gufo-next.txt}"

# Tell the api, which cannot look inside the image, whether it holds the next build
# (jbrain.llm.engine.GUFO_NEXT_MARKER). Read from the image each time, never assumed from a
# build's exit code: a failed build of the current engine keeps the image before it, and
# whatever that held. Fails when there is none.
_le_next_mark() {
  _le_next="$(docker run --rm --network none --entrypoint head "$LOCAL_ENGINE_GUFO_IMAGE" \
    -n 1 /opt/gufo-next-source.txt 2>/dev/null || true)"
  if [ -z "$_le_next" ]; then
    rm -f "$LOCAL_ENGINE_NEXT_MARKER"
    return 1
  fi
  printf '%s\n' "$_le_next" > "$LOCAL_ENGINE_NEXT_MARKER" && chmod 644 "$LOCAL_ENGINE_NEXT_MARKER"
}

# Build both into the image: the service's own build (the current engine), then the next one
# over it. Returns 1 when the current engine did not build, 2 when only the next one did not.
_le_build_images() {
  _le_src_rc=0
  # Gone while the tag may point at an image without the next build, so a build cut short leaves
  # the api on the current one.
  rm -f "$LOCAL_ENGINE_NEXT_MARKER"
  # shellcheck disable=SC2086  # the runner is a deliberately word-split command prefix.
  $LOCAL_ENGINE_BUILD_RUNNER docker compose --profile "$LOCAL_ENGINE_SERVICE" build "$LOCAL_ENGINE_SERVICE" \
    || _le_src_rc=1
  if [ "$_le_src_rc" -eq 0 ]; then
    local_engine_say "building the next Gufo beside it"
    # shellcheck disable=SC2086  # the runner is a deliberately word-split command prefix.
    $LOCAL_ENGINE_BUILD_RUNNER docker build --target with-next -t "$LOCAL_ENGINE_GUFO_IMAGE" \
      -f src/deploy/Dockerfile.gufo src || _le_src_rc=2
    [ "$_le_src_rc" -eq 0 ] \
      || local_engine_say "WARNING: the next Gufo did not build — only the current one can be chosen"
  fi
  _le_next_mark || true
  return "$_le_src_rc"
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
#   $1  "1" when Gufo can run (local_engine_ready, captured once by the caller)
#
# Whatever the retired engines left is removed first. Gufo not ready — no Gufo model installed,
# or no image — starts nothing and SAYS SO; the owner reads this in the PWA's update log. A
# failed start is logged the same way and returns non-zero. Sets LOCAL_ENGINE_STARTED to gufo
# when it started, empty otherwise.
local_engine_start() {
  LOCAL_ENGINE_STARTED=''
  _le_ready="${1:-}"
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
  _le_images=0
  _le_build_images || _le_images=$?
  # A next build that failed alone leaves the current engine serving, and says so above: the
  # refresh itself succeeded, as the update counts it.
  [ "$_le_images" -ne 1 ] || _le_brc=1
  [ "$_le_images" -ne 1 ] \
    || local_engine_say "WARNING: $LOCAL_ENGINE_SERVICE did not build — keeping its previous image"
  if [ ! -e "$LOCAL_ENGINE_NEXT_MARKER" ] \
    && grep -q gufo-next local-models/llama-swap.gufo.yaml 2>/dev/null; then
    # The launch lines name a build this image no longer holds. The api writes them again,
    # for the current one, as it starts.
    local_engine_say "going back to the current Gufo"
    docker compose restart api >/dev/null 2>&1 || _le_brc=1
  fi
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

# --- leaving Gufo up through an update ------------------------------------------------------
#
# Taking the engine down costs every open chat its session: it is read again from its first
# token, minutes for a long one, and most updates change nothing Gufo runs. So an update whose
# Gufo inputs are the ones the running container was built from leaves it up, provided enough
# memory is free for the build beside it (update-inner.sh asks that again once the stack is
# quiesced, and after the build). Any doubt takes it down, as every update used to.

# What the running engine was built from and which image that is, written by an update that
# finished everything it does to the engine (local_engine_record). An update deletes it as it
# starts, so one that fails or is killed anywhere is followed by one that starts clean.
LOCAL_ENGINE_KEEP_STATE="${LOCAL_ENGINE_KEEP_STATE:-.jbrain-gufo-built}"
# Set by the model sync while an MTP graft is owed: it only runs with the engine down.
LOCAL_ENGINE_GRAFT_OWED="${LOCAL_ENGINE_GRAFT_OWED:-.jbrain-gufo-graft-owed}"
# GB that must be free, with the stack quiesced and the page cache dropped, to build images
# beside a loaded Gufo. Enough that a build has no reason to reclaim. A Gufo that dies or
# reloads meanwhile is loaded again only through the api's own admission, which wants its
# whole footprint free first. A kept Gufo can still fill more of its K/V pool as chats go on
# (about 1.6 GB for a 128k-token chat), which the 30 leaves room for but nothing bounds.
LOCAL_ENGINE_KEEP_MIN_GB="${LOCAL_ENGINE_KEEP_MIN_GB:-30}"
# Everything that decides what Gufo is and how it is launched: its image's sources, the MTP
# graft on its weights, and the catalog and launch line its config is rendered from.
LOCAL_ENGINE_INPUTS="deploy/Dockerfile.gufo deploy/gufo deploy/patches/gufo
  deploy/patches/gufo-next deploy/mtpgraft
  backend/src/jbrain/llm/local_catalog.py backend/src/jbrain/llm/llama_swap_config.py
  backend/src/jbrain/llm/launch_flags.py backend/src/jbrain/llm/slot_roles.py"

# One hash over those inputs in the checked-out source and the service as compose resolves it,
# build section and networks included (`config --hash` leaves both out). Fails, printing
# nothing, when any part cannot be read.
local_engine_inputs() {
  _le_in=''
  for _le_path in $LOCAL_ENGINE_INPUTS; do
    _le_obj="$(git -C src rev-parse --verify -q "HEAD:$_le_path")" || return 1
    _le_in="$_le_in $_le_obj"
  done
  _le_obj="$(docker compose --profile "$LOCAL_ENGINE_SERVICE" config "$LOCAL_ENGINE_SERVICE" 2>/dev/null)" \
    || return 1
  [ -n "$_le_obj" ] || return 1
  printf '%s %s' "$_le_in" "$_le_obj" | sha256sum | cut -d' ' -f1
}

# "<inputs> <image>" for the engine that is up. Fails when none is, or when its container is
# not running the image on disk.
_le_running_build() {
  _le_cid="$(docker compose --profile "$LOCAL_ENGINE_SERVICE" ps -q --status running \
    "$LOCAL_ENGINE_SERVICE" 2>/dev/null)" || return 1
  [ -n "$_le_cid" ] || return 1
  _le_img="$(docker image inspect -f '{{.Id}}' "$LOCAL_ENGINE_GUFO_IMAGE" 2>/dev/null)" || return 1
  [ -n "$_le_img" ] || return 1
  [ "$(docker inspect -f '{{.Image}}' "$_le_cid" 2>/dev/null)" = "$_le_img" ] || return 1
  _le_src="$(local_engine_inputs)" || return 1
  echo "$_le_src $_le_img"
}

# Record the engine now up as one the next update may keep. The image is part of it because an
# engine refresh or rebuild replaces the image outside an update.
local_engine_record() {
  _le_built="$(_le_running_build)" || return 0
  printf '%s\n' "$_le_built" > "$LOCAL_ENGINE_KEEP_STATE" 2>/dev/null || rm -f "$LOCAL_ENGINE_KEEP_STATE"
}

# Succeeds when this update can leave Gufo up, memory aside. Consumes the record.
local_engine_keepable() {
  _le_was_built="$(cat "$LOCAL_ENGINE_KEEP_STATE" 2>/dev/null || true)"
  rm -f "$LOCAL_ENGINE_KEEP_STATE"
  [ -n "$_le_was_built" ] || return 1
  if [ -e "$LOCAL_ENGINE_GRAFT_OWED" ]; then
    local_engine_say "an MTP graft is owed; Gufo is unloaded for it"
    return 1
  fi
  _le_built="$(_le_running_build)" || return 1
  if [ "$_le_was_built" != "$_le_built" ]; then
    local_engine_say "Gufo or its settings changed since the last update; it is unloaded and rebuilt"
    return 1
  fi
  # Asked of the running api, which knows the queues and the gateway, and which waits for
  # Coder completions in flight: the api is recreated either way, and that cuts them. An api
  # from before this command exits 2.
  # shellcheck disable=SC2086  # the runner is a deliberately word-split command prefix.
  $LOCAL_ENGINE_CODER_UNLOAD_RUNNER docker compose exec -T api \
    python -m jbrain.cli local-llm-keep || return 1
}

# Memory really free, as jbrain.host_metrics.read_memory_gb counts it. Not MemAvailable: that
# includes the weights Gufo has mapped, which no cache drop returns while it runs.
_le_mem_free_kb() {
  awk '/^MemFree:/ || /^SReclaimable:/ { kb += $2 } END { print kb + 0 }' \
    "${LOCAL_ENGINE_MEMINFO:-/proc/meminfo}" 2>/dev/null || echo 0
}

# Whether enough memory is free to go on with Gufo loaded.
local_engine_keep_room() {
  _le_kb="$(_le_mem_free_kb)"
  [ "${_le_kb:-0}" -ge $((LOCAL_ENGINE_KEEP_MIN_GB * 1048576)) ]
}

# The update's engine decision, run once after the image build (update-inner.sh). Sets:
#   SELECTED_ENGINE, ENGINE  gufo, the only engine
#   GUFO_READY               "1" when a Gufo model is installed and its image exists
#   GUFO_BUILT               "1" when the current engine's image was built here, so it holds
#                            this source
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
  GUFO_BUILT=''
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
      _le_images=0
      _le_build_images || _le_images=$?
      # A failed next build counts as done: trying it again on every update would take the
      # current engine down each time. A change to its inputs, or an engine refresh, tries again.
      [ "$_le_images" -eq 1 ] || GUFO_BUILT=1
      [ "$_le_images" -ne 1 ] \
        || local_engine_say "WARNING: the gufo image did not build — keeping its previous image, if any"
      GUFO_READY="$(local_engine_ready)"
      ;;
    no)
      # Uninstalled (or never installed): the pre-build release already removed its
      # container; drop the image and the cache volume (its weight digests and primed
      # prefixes) too, so backing out from the PWA leaves nothing behind.
      docker image rm "$LOCAL_ENGINE_GUFO_IMAGE" >/dev/null 2>&1 || true
      rm -f "$LOCAL_ENGINE_NEXT_MARKER"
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
