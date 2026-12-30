#!/bin/sh
# THE update. One implementation, two callers:
#
#   PWA   — the supervisor launches this as a detached one-shot (docker:cli image) so it
#           survives the stack, supervisor included, restarting beneath it. The project
#           dir is mounted at its real host path so compose's relative binds resolve.
#   SSH   — `jbrain update` runs this directly with JBRAIN_HOST_UPDATE=1.
#
# It is one file because it was two, and they drifted. The host copy skipped steps the
# containerized one ran; the containerized copy never re-applied the OOM hardening. So the PWA path did the
# memory-heavy thing WITHOUT the protection against exactly that — and hard-locked the
# box (see the gateway-stop note below, which had already recorded this failure once).
# Whatever is decided about an update is now decided once.
#
# The two callers genuinely differ in CAPABILITY, not in intent: mDNS setup and on-box
# image models need the real host (systemd, apt), which the updater container has no
# route to. Those are gated on JBRAIN_HOST_UPDATE and named as such, rather than living
# in a second script that can fall behind.
#
# The phase order is deliberate, and it is the answer to this box hard-locking mid-update
# (see the memory section below for the kernel evidence). Nothing here needs to be true at
# the same time as everything else, so it isn't:
#
#   1. backup, source refresh, .env backfills      — stack up, cheap
#   2. heal a stale quiesce, sweep renamed-service orphans, empty and REMOVE the engine
#      (and whatever the retired engines left behind) — unless nothing Gufo runs changed and
#      memory allows, when it stays loaded through the whole update (local_engine_keepable)
#   3. QUIESCE: stop everything but the control plane (db/api/supervisor/proxy/cloudflared)
#   4. reclaim hardening, image build, the Gufo image when a Gufo model is installed — quiesced
#   5. migrate, recreate the stack, restore everything the quiesce stopped
#   6. model syncs, engine restart, prune          — stack up
#
# The single rule behind it: never allocate tens of gigabytes while also recreating a
# dozen containers.
set -eu

# Set by `jbrain update`; empty in the container. Gates the host-only steps below.
HOST_UPDATE="${JBRAIN_HOST_UPDATE:-}"

# How long a one-off `compose run` may take before the update gives up on it.
#
# These are the calls that have actually wedged this box. An update stalled twice at
# `jbrain-api-run-… Created` — a container that compose created and never started — and
# `set -e` plus an unbounded wait means the update simply stops there forever, stack half
# recreated, with nothing timing out and nothing to report. The gateway client has its own
# httpx timeouts, but they cannot help when the process never starts, and a task stuck in
# an uninterruptible wait does not honor them either. The bound has to be outside.
#
# The toggle read is one small query and should answer in seconds.
TOGGLE_TIMEOUT_S=120
# The model release gets its OWN ceiling, not the toggle's. `local-llm-unload` walks the
# resident models SEQUENTIALLY, and each unload now waits up to 30 s on the client (llama-swap
# grants its child a 10 s graceful stop, so 3 s used to abandon a stop that was still working).
# Four resident models therefore reach 120 s exactly — the toggle ceiling — and being killed
# there is the worst outcome available: the release swallows the failure, the update
# force-recreates the gateway with tens of GB still pinned, and that is the reclaim storm this
# whole step exists to prevent. Sized for a pathological release instead, since the cost of
# being generous is a slow update and the cost of being tight is a hard-locked host.
UNLOAD_TIMEOUT_S=300
# The Gufo image build (a Nix build, mostly from the binary cache). Generous, but not
# unbounded: it runs with the stack quiesced, so a stall here is a stall of the box.
PULL_TIMEOUT_S=1800
# How long a failed image build waits before its one retry: long enough for a mirror sync
# to land, short next to the build itself.
BUILD_RETRY_WAIT_S=90
# The base-image refresh rebuilds our images from fresh bases (no layer cache survives a
# new base), so it gets more room than the engine build.
BASE_REFRESH_TIMEOUT_S=5400
# The ComfyUI image's runtime build (Dockerfile.comfyui): a ~600 MB SDK download and a short
# compile, with the stack quiesced. Its 22 GB base is pulled before the quiesce, unbounded.
COMFYUI_BUILD_TIMEOUT_S=1800

# Run a one-off compose container under a hard ceiling, and clean up after a kill.
#
# `timeout` kills `docker compose run`, but the CONTAINER it spawned is not `docker
# compose run`'s child — it belongs to the daemon, so --rm never fires and the container is
# left behind. Left uncollected those accumulate one per attempt, and the next update's
# `compose run` can queue behind them. Sweeping the service's stale one-offs afterwards
# keeps a timeout from becoming a slow leak.
#
# Returns the command's exit status, or 124 when the ceiling fired — callers treat any
# non-zero as failure, so a hang degrades to the same path as a genuine failure.
# `sudo jbrain update` runs this from a terminal. Plain `timeout` moves its command into a
# background process group, and the first time `docker compose` touches the terminal the
# kernel stops it (SIGTTIN/SIGTTOU) — stopped, not running, so the ceiling never fires and
# the update hangs forever (2026-12-30, at the model release). --foreground keeps the
# command in the terminal's group; busybox's timeout (the PWA's updater, which has no
# terminal) lacks the flag, so it is used only where it exists. stdin is /dev/null either
# way: nothing here is interactive, and a read can't stop what has nothing to read.
TIMEOUT_FG=""
if timeout --foreground 1 true >/dev/null 2>&1; then TIMEOUT_FG="--foreground"; fi

run_bounded() {
  _limit="$1"
  shift
  # if/else rather than `cmd; rc=$?`: under `set -e` a failing command aborts the script
  # before the assignment runs. It only survives today because every caller uses it where
  # -e is suspended (an `if` condition or the left side of `||`) — which is exactly the
  # kind of thing that breaks the moment someone calls it plainly.
  if timeout $TIMEOUT_FG "$_limit" "$@" </dev/null; then
    return 0
  else
    # Captured HERE, in the else. After a completed `if ...; fi`, `$?` is the status of the
    # IF STATEMENT — 0 when the condition simply failed — so reading it below the `fi`
    # silently turns every failure into a success. It did exactly that when first written.
    _rc=$?
  fi
  # GNU timeout reports 124; busybox's has historically exited 143 (128+SIGTERM) instead,
  # and this runs under busybox in the updater image. Treat either as the ceiling firing —
  # getting it wrong only costs the cleanup and the log line, but both matter here.
  if [ "$_rc" -eq 124 ] || [ "$_rc" -eq 143 ]; then
    echo "[update] TIMEOUT after ${_limit}s: $*"
    # The container is the DAEMON's child, not `compose run`'s, so killing compose leaves it
    # behind and --rm never fires. Uncollected they pile up one per attempt.
    for _cid in $(docker ps -aq --filter "name=jbrain-api-run-" 2>/dev/null); do
      docker rm -f "$_cid" >/dev/null 2>&1 || true
    done
  fi
  return "$_rc"
}

# --- the api must answer before the update says "complete" ---------------------------------
#
# 2026-12-29: an update built an api that crash-looped at import (a 3.13-only name on the
# image's 3.12), recreated the stack onto it and logged "complete". The PWA, Ops → Update
# and the debug API all ride the api, so the box was unreachable without a terminal
# (CLAUDE.md #10). Two gates now stand between a broken api image and the owner:
#   1. before migrating, the new image must import the app — on failure the update stops and
#      the running containers keep serving the old image, schema untouched;
#   2. after the recreate, the api must answer its health check — on failure the api image is
#      put back to the one this update replaced and the stack is recreated onto it.
API_IMAGE="jbrain2-api:local"
API_PREVIOUS_IMAGE="jbrain2-api:previous"
API_HEALTH_TIMEOUT_S=240

api_answers() {
  run_bounded 20 docker compose exec -T api python -c \
    "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/healthz', timeout=5)" \
    >/dev/null 2>&1
}

wait_for_api() {
  _api_deadline=$(( $(date +%s) + API_HEALTH_TIMEOUT_S ))
  while [ "$(date +%s)" -lt "$_api_deadline" ]; do
    if api_answers; then return 0; fi
    sleep 5
  done
  return 1
}

# --- memory: measuring it, and actually making room --------------------------
#
# Everything in this section exists because of ONE failure mode, which has hard-locked
# this box repeatedly during updates. The iGPU has no VRAM: a model's device buffers are
# pinned out of unified system RAM through the amdgpu GTT, and the driver requests them
# with __GFP_RETRY_MAYFAIL — which tells the kernel to reclaim hard and then FAIL the
# allocation rather than invoke the OOM killer. So nothing is killed, nothing shows up in
# the app's metrics, and instead the box livelocks in reclaim: a full freeze down to the
# USB keyboard, needing a power cycle. The kernel trace named it exactly:
#
#   llama-server: page allocation failure: order:0, mode:...|__GFP_RETRY_MAYFAIL
#     amdgpu_ttm_tt_populate -> amdgpu_bo_create -> amdgpu_gem_create_ioctl -> drm_ioctl
#
# order:0 is a SINGLE 4 KB page. By the time that fails the box is already gone. earlyoom
# and the reclaim-headroom sysctls were ALREADY applied when it happened, so hardening
# alone is not the answer: the update has to stop competing with itself for memory.

# Host RAM in GB, for the log. /proc/meminfo is not namespaced, so this is the host's
# number even from inside the updater container. Prints "?" rather than 0 when the field
# is missing: a fabricated zero in an update log about memory would be worse than a gap.
mem_available_gb() {
  awk '/^MemAvailable:/ { printf "%d", $2 / 1048576; f = 1; exit }
       END { if (!f) printf "?" }' /proc/meminfo 2>/dev/null || echo "?"
}

# The privileged one-shot helpers (HELPER_IMAGE, host_kernel_write, host_file_write,
# host_module_unload, host_exec, host_binary_install) live in host-helpers.sh, sourced
# fresh from src/ right after the pull below. Nothing above that point calls them.

# Detach every device a USB driver holds, so the module can then be unloaded.
#
# This is the step whose absence left the dongle claimed after the drop-in was
# already written: modprobe -r REFUSES an in-use module, and a driver bound to a
# device is in use. Unbinding drops the refcount to zero first.
#
# It also fixes what a blacklist alone cannot. `blacklist` stops a module being
# LOADED; it does nothing about one already resident, so re-plugging the device
# just lets the loaded driver claim it again and only a reboot would help. On a box
# the owner runs remotely (CLAUDE.md #10) "go unplug it" is not a fix they can
# perform, so the unbind is what makes this work with no physical access at all.
#
# sysfs is read-only in an ordinary container but read-write in a privileged one —
# the same property host_kernel_write already relies on for /proc/sys. Writing an
# interface name into the driver's `unbind` is the kernel's documented detach.
host_driver_unbind() {
  # SDR_DRIVER_DIR is the same override sdr_dvb_claimed honors, so a test points
  # both at one fake tree and the two can never disagree about where to look.
  _drv="${SDR_DRIVER_DIR:-/sys/bus/usb/drivers/$1}"
  [ -d "$_drv" ] || return 0
  if [ -n "$HOST_UPDATE" ]; then
    for _i in "$_drv"/*; do
      case "${_i##*/}" in *:*) echo "${_i##*/}" > "$_drv/unbind" 2>/dev/null ;; esac
    done
    return 0
  fi
  # No bind mount: a --privileged container already gets the host's sysfs read-WRITE
  # at /sys (ordinary containers get it read-only), which is the same property
  # host_kernel_write relies on for /proc/sys. The resolved path is passed in rather
  # than recomputed, so both callers agree on which directory.
  docker run --rm --privileged --network none "$HELPER_IMAGE" sh -c '
    drv="$1"
    [ -d "$drv" ] || exit 0
    for i in "$drv"/*; do
      case "${i##*/}" in *:*) echo "${i##*/}" > "$drv/unbind" 2>/dev/null ;; esac
    done
  ' -- "$_drv" >/dev/null 2>&1
}

# Apply a loaded module's parameter for THIS BOOT, from either caller.
#
# NOT usable for ttm.pages_limit — see the note at the call site. The parameter is
# writable (0644) and the write appears to succeed, but the GTT cap it is supposed to
# move was snapshotted at probe, so nothing changes. Kept for parameters that ARE
# re-read per use.
host_module_param_write() {
  if [ -n "$HOST_UPDATE" ]; then
    echo "$2" > "/sys/module/$1" 2>/dev/null
  else
    docker run --rm --privileged --network none "$HELPER_IMAGE" \
      sh -c "echo $2 > /sys/module/$1" >/dev/null 2>&1
  fi
}

# The RTL-SDR modprobe drop-in, in ONE place so a test can pin its contents.
#
# The RTL2832U inside an RTL-SDR dongle IS a DVB-T tuner chip — that is what it was
# built as — so the kernel's television drivers bind it on sight and librtlsdr's
# libusb_claim_interface() then fails with -6. Blacklisting them is the standard fix
# (docs/plans/SDR_RADIO_PLAN.md, S0b). Deleting this file restores DVB-T use of the
# dongle; nothing else on the box wants these modules.
RTLSDR_BLACKLIST_PATH=/etc/modprobe.d/blacklist-rtlsdr.conf
RTLSDR_BLACKLIST="# Written by JBrain (deploy/update-inner.sh) so an RTL-SDR dongle can be opened
# by librtlsdr. The RTL2832U is a DVB-T tuner chip, so these drivers claim it on
# sight. Delete this file to use the dongle as a television receiver again.
blacklist dvb_usb_rtl28xxu
blacklist rtl2832
blacklist rtl2830"

# The RTL2832U USB ids, mirroring KNOWN_SDR_IDS in supervisor/src/supervisor/usb_devices.py.
# Two copies is one more than ideal, but the updater cannot import Python from the api
# image — so a test pins the two lists together instead, and drift fails CI.
RTLSDR_USB_IDS="0bda:2832 0bda:2838 0ccd:00a9 0ccd:00b3 1554:5020 15f4:0131 185b:0620 1b80:d3a4 1d19:1101"

# Is an RTL-SDR plugged into this box at all?
#
# Unlike sdr_dvb_claimed below this needs the id list: once the dongle is blacklisted
# and unbound, nothing holds it, so there is no driver to detect it by. SDR_USB_ROOT is
# overridable for tests. /sys is mounted read-only in every container, so this works
# from the PWA path.
sdr_present() {
  _root="${SDR_USB_ROOT:-/sys/bus/usb/devices}"
  [ -d "$_root" ] || return 1
  for _vendor in "$_root"/*/idVendor; do
    [ -f "$_vendor" ] || continue
    _v="$(cat "$_vendor" 2>/dev/null)"
    _p="$(cat "${_vendor%/idVendor}/idProduct" 2>/dev/null)"
    for _known in $RTLSDR_USB_IDS; do
      [ "$_v:$_p" = "$_known" ] && return 0
    done
  done
  return 1
}

# Is an RTL-SDR currently held by the kernel's DVB-T driver?
#
# Detects the CONDITION rather than a device id list: sysfs names each bound interface
# as a symlink under the driver's directory (1-1:1.0), so a `:` in the entry name means
# something is attached. That keeps this from drifting out of sync with the known-id
# table in supervisor/usb_devices.py, and it means a box with no dongle — or one already
# blacklisted — is left completely alone. /sys is mounted read-only in every container,
# so this works from the PWA path too.
# SDR_DRIVER_DIR is overridable so a test can point this at a fake sysfs tree
# (the same injectable-paths convention as supervisor/host_metrics.py).
sdr_dvb_claimed() {
  _drv="${SDR_DRIVER_DIR:-/sys/bus/usb/drivers/dvb_usb_rtl28xxu}"
  [ -d "$_drv" ] || return 1
  for _entry in "$_drv"/*; do
    case "${_entry##*/}" in *:*) return 0 ;; esac
  done
  return 1
}

# The earlyoom arguments, in ONE place so the host script and the containerized fallback
# cannot drift (deploy/oom-hardening.sh carries the same string; a test pins them together).
#
# 30/20 rather than the 10/5 they were: earlyoom fires only when memory AND swap are both
# under their limits, and its `-m` reads MemAvailable, which counts page cache as free. In
# the 2026-08-19 livelock swap was 100% consumed for seven hours while MemAvailable held at
# 29% — `-m 10` was never approached and this backstop never fired. Raising the memory limit
# is safe because of that AND: swap is ~100% free on a healthy box, so `-s 10` gates it.
EARLYOOM_ARGS_LINE='EARLYOOM_ARGS="-r 60 -m 30 -m 20 -s 10 -s 5 --prefer ^[.]?gufo --avoid ^(sshd|systemd|systemd-.*|dockerd|containerd|postgres|supervisor)$"'

# Return the page cache to the kernel before a model load.
#
# MemAvailable counts reclaimable page cache as available — and reclaiming it under
# pressure is precisely what livelocks this box. After a build that just wrote tens of GB
# of layers, MemAvailable reads fine and cannot be realized in time, so gating on it
# without dropping first would be gating on a number we know to be optimistic. Dropping
# converts the optimism into real free pages, or proves it was never there.
drop_page_cache() {
  _before="$(mem_available_gb)"
  echo "[update] dropping page cache ($_before GB available before)"
  if [ -n "$HOST_UPDATE" ]; then
    sync
    echo 3 > /proc/sys/vm/drop_caches 2>/dev/null || true
  else
    docker run --rm --privileged --network none "$HELPER_IMAGE" \
      sh -c 'sync; echo 3 > /proc/sys/vm/drop_caches' >/dev/null 2>&1 || true
  fi
  _after="$(mem_available_gb)"
  # Both writes are best-effort (a daemon that refuses --privileged, a read-only /proc/sys),
  # and both are silenced — so without this the log would claim a drop that never happened
  # and the gate below would be measuring exactly the reclaimable cache it must not trust.
  # The before/after numbers are the only evidence either way, so compare them out loud.
  if [ "$_after" = "$_before" ]; then
    echo "[update] WARNING: page cache did not drop (still $_after GB) — the memory check"
    echo "[update]          below may be counting cache it cannot actually reclaim"
  else
    echo "[update] page cache dropped ($_after GB available after)"
  fi
  # Explicit, because callers use this in an `&&` chain guarding the model load: a
  # future edit that ends the function on a failing command would silently skip the
  # very step this exists to protect.
  return 0
}

# --- quiescing the stack for the memory-heavy phase --------------------------
#
# The update used to build images, recreate a dozen containers and load a model with the
# WHOLE stack resident. Nothing needs to be true at once here: the services being rebuilt
# are of no use to anyone mid-rebuild, and their memory is worth more to the build and the
# model load than their uptime is during an update nobody can use the box through.

# Every profile the compose file defines, DERIVED rather than hand-listed — the same trick
# prune-orphans.sh uses. A literal list is a second copy of the file's own profile set and
# goes stale silently (it had already missed `tools`). Compose does auto-enable the profile
# of a service named explicitly, so this is belt-and-braces; it costs one call and removes
# a class of drift.
ALL_PROFILES="$(docker compose config --profiles 2>/dev/null \
  | sed 's/^/--profile /' | tr '\n' ' ')"

# The control plane, kept up THROUGH the quiesce. Stopping these too would be simpler and
# free perhaps another gigabyte, but it would also make the PWA go dark for the whole
# update — no progress log, no way to tell a slow build from a wedged one, on the exact
# operation that has repeatedly frozen this box. That visibility is worth far more than
# ~1 GB set against the ~91 GB of models and the tens of GB of page cache this phase is
# actually fighting. `adguard` is the house's DNS: stopping it would take every device's
# name lookups down for the length of the build, for ~50 MB. `coder-egress` is the only way
# out for running Coder sandboxes, which the update does not stop, so it stays up with them.
QUIESCE_KEEP="db api supervisor proxy cloudflared adguard coder-egress"

QUIESCED=""

# Where the quiesced set is recorded, so it survives the death of this process.
#
# The EXIT trap cannot cover the kills that matter: the supervisor reaps a hung one-shot
# with `remove(force=True)` (SIGKILL, untrappable) and a power cut runs nothing at all —
# and this box's whole history is hard freezes. Every service uses `restart: unless-stopped`,
# which by definition does NOT restart something explicitly stopped, so without this a
# crashed quiesce leaves the box missing its worker, embedder and speech services across
# reboots. Worse for `comfyui` and the mqtt pair: the next update's `up -d` never names
# them, so nothing would ever bring them back. The file is the durable half of the trap.
QUIESCE_STATE=".jbrain-quiesced"

# Heal a quiesce that never finished — run before this update stops anything of its own.
restore_stale_quiesce() {
  [ -f "$QUIESCE_STATE" ] || return 0
  echo "[update] a previous update left services stopped — restoring them first"
  for _svc in $(cat "$QUIESCE_STATE"); do
    docker compose $ALL_PROFILES start "$_svc" >/dev/null 2>&1 \
      || echo "[update] could not restore $_svc"
  done
  rm -f "$QUIESCE_STATE"
}

# Compose's project name (docker-compose.yml sets `name: jbrain`); the label every
# container in the stack carries, and how the supervisor scopes its own view too.
COMPOSE_PROJECT="${COMPOSE_PROJECT_NAME:-jbrain}"

quiesce_stack() {
  # Read the RUNNING set from the daemon's labels rather than `compose ps --services`.
  # That flag's meaning has differed across compose versions (v1 listed every service in
  # the FILE), and getting it wrong here is not cosmetic: unquiesce_stack would later
  # `start` services that were deliberately off — the PWA's comfyui toggle is a container
  # stop, so an update would silently switch it back on. `docker ps` without -a is
  # running-only in every version, and the label says exactly which service it is.
  for _svc in $(docker ps --filter "label=com.docker.compose.project=$COMPOSE_PROJECT" \
      --format '{{.Label "com.docker.compose.service"}}' 2>/dev/null | sort -u); do
    case " $QUIESCE_KEEP " in
      *" $_svc "*) continue ;;
    esac
    QUIESCED="$QUIESCED $_svc"
  done
  if [ -n "$QUIESCED" ]; then
    echo "[update] quiescing for the build and the model load:$QUIESCED"
    # One command per service, NOT one batched `stop`. Compose validates every name up front and
    # refuses the WHOLE command if any is unknown to the file — and this box carries
    # containers from renamed services (server-brain, whisper, claude-shim; see
    # prune-orphans.sh). One orphan would make the batch fail, `|| true` would swallow
    # it, and the log would still say "quiesced" over a stack that never stopped.
    # Recorded BEFORE the first stop, so a kill between the two still leaves a trail.
    printf '%s\n' $QUIESCED > "$QUIESCE_STATE" 2>/dev/null || true
    # Each in the background, then one wait: serially, every service that ignores SIGTERM
    # spent its whole 30 s grace in turn, and the quiesce took 5 minutes of every update
    # (measured 2026-12-21). Parallel, it takes the slowest one's grace.
    for _svc in $QUIESCED; do
      { docker compose $ALL_PROFILES stop -t 30 "$_svc" >/dev/null 2>&1 \
        || echo "[update] could not stop $_svc — leaving it up"; } &
    done
    wait
  fi
  echo "[update] quiesced ($(mem_available_gb) GB available)"
}

# Restart exactly what quiesce_stack stopped. `up -d` alone is not enough: it does not
# cover the profile-gated services (comfyui, the mqtt pair), which would otherwise stay
# down for good after an update that never mentioned them. Idempotent — `start` on a
# running service is a no-op — and clearing QUIESCED makes the EXIT trap a no-op once the
# normal path has already run.
unquiesce_stack() {
  # A signal can land while the quiesce's background stops are in flight: let them finish
  # first, or a start would race a stop the daemon completes after the state file is gone.
  wait
  [ -n "$QUIESCED" ] || return 0
  echo "[update] restoring quiesced services:$QUIESCED"
  for _svc in $QUIESCED; do
    # NOT `|| true`: this function is the only thing standing between a failed update and
    # a box silently missing its worker, embedder and speech services, and the owner reads
    # this log because they have no terminal. A restore that fails must SAY so.
    docker compose $ALL_PROFILES start "$_svc" >/dev/null 2>&1 \
      || echo "[update] WARNING: $_svc did not restart — start it from Ops"
  done
  QUIESCED=""
  rm -f "$QUIESCE_STATE"
}

# An update that dies mid-phase must not leave the box permanently half-stopped. This trap
# is the only thing between a killed updater and a box silently missing its worker,
# embedder and speech services until somebody notices. It cannot cover every death —
# the supervisor's stale-one-shot reaper uses `remove(force=True)` (SIGKILL) and a power
# cut runs nothing at all — so it is a safety net, not a guarantee.
#
# The signal handler must EXIT. A trap that merely returns lets the script resume at the
# next statement: a SIGTERM during the build would restore the whole stack and then carry
# on to load ~60 GB with everything resident — precisely the pre-fix condition, and with
# QUIESCED now empty it could never re-quiesce.
on_signal() {
  unquiesce_stack
  restore_removed_engine
  exit 143
}

# The engines are REMOVED before the build (below) and started again only at the very end,
# so an update that stops anywhere in between used to leave the box with no local engine at
# all: the quiesce restore above brings back every other service, never the engine, and the
# supervisor's /start cannot start a container that no longer exists. 2026-12-16: an Ubuntu
# mirror mid-sync failed the tts-stt build, and the box came back with Engine "not up" until
# the next update. The engine image is untouched by the main build, so Gufo is recreated
# from it. Set once the engines are removed; cleared when the normal
# path restarts one, which makes this a no-op on success.
ENGINE_REMOVED=""
restore_removed_engine() {
  [ -n "$ENGINE_REMOVED" ] || return 0
  ENGINE_REMOVED=""
  echo "[update] the update stopped before the local engine came back — restarting it"
  drop_page_cache || true
  local_engine_start "$(local_engine_ready)" \
    || echo "[update] WARNING: the local engine did not restart — run Ops → Update again"
}

on_exit() {
  unquiesce_stack
  restore_removed_engine
}
trap on_exit EXIT
trap on_signal INT TERM

echo "[update] starting ($(mem_available_gb) GB available)"
BACKUP_DB_ONLY=1 ./backup.sh || echo "[update] backup skipped (stack not fully up?)"

echo "[update] pulling latest main"
# The pull runs as root inside the ephemeral updater container, but the
# bind-mounted worktree is owned by the host operator's UID, so git's
# dubious-ownership guard aborts ("detected dubious ownership"). Mark the
# worktree safe for the container's root user — a host-side `safe.directory`
# never reaches here, since root's container HOME carries no gitconfig.
git config --global --add safe.directory "$PWD/src"
# Mirror the remote exactly rather than `pull --ff-only`: a deploy box should never
# diverge, but if it has (a stray commit/edit), ff-only refuses and aborts the update,
# pinning the stack to stale source. fetch + hard reset to the tracked upstream
# self-heals — discarding local src changes by design, since src is a pristine mirror.
# **Only `main`, and with `--prune`.** This fetched every branch and pruned nothing, so
# the box accumulated a remote-tracking ref for every branch this repo has ever had —
# and when a new branch name collides with the SHAPE of a stale one, git cannot create
# the ref and the whole fetch exits non-zero. MEASURED: with a stale
# `refs/remotes/origin/wave1/old-task` left behind, a `wave1` branch appearing upstream
# gives "cannot lock ref 'refs/remotes/origin/wave1' ... cannot create", exit 1 — and
# under `set -eu` that aborts the update BEFORE the reset below, so the stack stays on
# stale source even though `origin/main` fetched fine in the same command. Nothing is
# corrupted; the new commits are already in the object store, unreferenced by the
# worktree.
#
# The owner has no terminal to run the `git remote prune origin` git suggests
# (CLAUDE.md #10), so it happens here, and only `main` is fetched at all: the next line
# resets to it and nothing else is ever read, so no other branch can collide again. The
# prune is belt to that braces — it clears the refs already stranded on a box that has
# hit this — and it is best-effort because a failure to tidy must never become a failure
# to update.
git -C src remote prune origin || true
git -C src fetch --prune origin "+refs/heads/main:refs/remotes/origin/main"
git -C src reset --hard "@{u}"

# The host helpers, from the tree just pulled rather than this script's own copy, so a
# fix to them takes one update, not two.
. src/deploy/host-helpers.sh

# Refresh host helper scripts from the updated tree (mv keeps any running
# reader on its old inode).
for f in docker-compose.yml backup.sh restore.sh jbrain; do
  cp "src/deploy/$f" "$f.new" && mv "$f.new" "$f"
done
cp src/deploy/db-init/01-app-role.sh db-init/
chmod +x jbrain backup.sh restore.sh db-init/01-app-role.sh
# Re-derive the profile set from the compose file just copied in: the set read near the top
# came from the PREVIOUS file, so a profile this release adds (gufo, the first time)
# would be missing from every quiesce/restore below.
ALL_PROFILES="$(docker compose config --profiles 2>/dev/null \
  | sed 's/^/--profile /' | tr '\n' ' ')"

# Refresh the SearXNG settings host file. Compose bind-mounts it writable (the
# image injects $SEARXNG_SECRET at boot) and it enables the JSON format the
# web_search tool needs. Deployments that predate this service have no such file,
# so the bind source is missing, Docker mounts an empty dir over it, SearXNG
# falls back to its HTML-only defaults, and /search?format=json answers 403 —
# jerv then reports web search as unavailable. rm first: on a box already broken
# this way the path is that Docker-made directory, and `cp file dir/` would drop
# the file inside it rather than replace it, leaving the dir mount in place.
mkdir -p searxng
rm -rf searxng/settings.yml
cp src/deploy/searxng/settings.yml searxng/settings.yml

# Backfill SEARXNG_SECRET for stacks updated from before the web-search service:
# SearXNG refuses to start without one. busybox has no openssl, so derive the hex
# from /dev/urandom. Append only when absent so an existing secret stands.
if ! grep -q '^SEARXNG_SECRET=' .env; then
  echo "[update] adding SEARXNG_SECRET for web search"
  printf 'SEARXNG_SECRET=%s\n' "$(head -c 32 /dev/urandom | sha256sum | cut -d' ' -f1)" >> .env
fi

# Software-defined radio (sdr): opt-in and profile-gated, but enabled by DETECTING THE
# DONGLE rather than by a flag the owner would have to set — they run this box from the
# PWA with no terminal (CLAUDE.md #10), so "edit .env" is not an instruction they can
# follow. Plug the radio in, run Update, the service appears. Same principle as the DVB
# blacklist above: act on the condition, not on configuration.
#
# The flag is written once so `deploy/jbrain` (the SSH path) activates the same profile,
# keeping host and PWA parity. A box whose dongle is later removed simply captures
# nothing and says so — better than a service that refuses to start.
SDR_PROFILE=""
if sdr_present; then
  SDR_PROFILE="--profile sdr"
  grep -q '^SDR_ENABLED=' .env || printf 'SDR_ENABLED=%s\n' 'true' >> .env
  grep -q '^SDR_URL=' .env || printf 'SDR_URL=%s\n' 'http://sdr:8000' >> .env
elif grep -q '^SDR_ENABLED=true' .env; then
  # The dongle is gone but the box was set up for one: keep the service in the update
  # so it is rebuilt and recreated rather than silently left on an old image.
  SDR_PROFILE="--profile sdr"
fi

# Job launcher (jlaunch): DEFAULT-ON (single-user box) — part of the base stack, not
# profile-gated, so the plain build/recreate below already include it. Always backfill the
# api<->jlaunch bearer for boxes that predate it (the fail-closed control server won't start
# without it); the URL is defaulted in compose.
if ! grep -q '^JLAUNCH_TOKEN=..*' .env; then
  echo "[update] minting JLAUNCH_TOKEN (api<->jlaunch bearer)"
  printf 'JLAUNCH_TOKEN=%s\n' "$(head -c 32 /dev/urandom | sha256sum | cut -d' ' -f1)" >> .env
fi

# Minecraft (default-on, host-networked): the sidecar's control port is on the LAN, so it
# refuses every call without this api<->minecraft bearer. Backfill it like JLAUNCH_TOKEN.
if ! grep -q '^MINECRAFT_TOKEN=..*' .env; then
  echo "[update] minting MINECRAFT_TOKEN (api<->minecraft bearer)"
  printf 'MINECRAFT_TOKEN=%s\n' "$(head -c 32 /dev/urandom | sha256sum | cut -d' ' -f1)" >> .env
fi

# LAN access (host-only): turn it on for installs that predate it, then re-provision the
# host mDNS responder + alias from the freshly pulled source. Needs systemd/avahi on the
# real host, so the containerized caller skips it — the setting persists in .env either
# way, and the next host update re-applies it. Best-effort: never aborts an update.
if [ -n "$HOST_UPDATE" ]; then
  if ! grep -q '^JBRAIN_LAN_ADDR=' .env; then
    printf 'JBRAIN_LAN_ADDR=%s\n' "https://jbrain.local" >> .env
  fi
  if grep -q '^JBRAIN_LAN_ADDR=https' .env; then
    # bash, not sh: lan-setup.sh is a bash script (BASH_SOURCE, pipefail). Under dash its
    # SCRIPT_DIR fell back to the cwd, so `install` copied avahi_alias.py onto itself and
    # every terminal update logged "LAN setup skipped". It runs only on the real host.
    JBRAIN_INSTALL_DIR=/opt/jbrain2 bash src/deploy/lan-setup.sh \
      || echo "[update] LAN setup skipped (run 'jbrain enable-lan' to retry)"
  fi
fi

# The opt-in Cloudflare Tunnel connector is profile-gated. Keep it in the build/recreate
# when enabled so an update actually refreshes the connector — the host path already did
# this and the containerized one did not, which meant a PWA update silently left the
# tunnel on its old image.
TUNNEL_PROFILE=""
if grep -q '^TUNNEL_ENABLED=true' .env; then
  TUNNEL_PROFILE="--profile tunnel"
fi

# Whisper's leftovers, on every update so a box that ever provisioned it is cleaned without a
# terminal: Parakeet in the tts-stt image is the only speech-to-text now (PARAKEET_STT_PLAN.md),
# so the ~1.6 GB model directory and the .env lines that pointed the api at whisper's gateway
# are dead. A no-op once they are gone; a later change drops this block once the owner's box has
# run it, the same two steps the retired LLM engines took.
if [ -d whisper-models ]; then
  rm -rf whisper-models && echo "[update] removed the retired whisper model directory"
fi
sed -i -E '/^WHISPER_(URL|ENABLED|MODEL|GPU|IMAGE)=/d' .env

# Read-aloud (server-side Kokoro TTS) needs NOTHING here: Kokoro AND its weights
# are baked into the tts-stt image (deploy/Dockerfile.tts-stt), rebuilt
# by the `docker compose build` below. It is driven entirely by the Settings toggle
# (brain_read_aloud) at runtime — no env var, no host download, no provisioning step.

# The api image this update is about to replace (the base refresh and the build below both
# rebuild it), kept under its own tag so a new one that never answers can be rolled back.
# Taken from the RUNNING api, not the :local tag: an update that built and then died before
# its recreate leaves :local on an image that never ran, and that is no rollback target.
# Re-tagged every update, so the one before it turns dangling and the final prune takes it.
_api_running_image="$(docker inspect -f '{{.Image}}' "$(docker compose ps -q api 2>/dev/null)" \
  2>/dev/null || true)"
if [ -n "$_api_running_image" ]; then
  docker image tag "$_api_running_image" "$API_PREVIOUS_IMAGE"
elif docker image inspect "$API_IMAGE" >/dev/null 2>&1; then
  docker image tag "$API_IMAGE" "$API_PREVIOUS_IMAGE"
fi

# ---- Base-image refresh ----------------------------------------------------------
#
# A plain `build` reuses whatever `python:3.12-slim`, `node:22-slim`, `caddy:…` the box
# pulled the first time, so OS-level security fixes in those bases (OpenSSL, glibc, …)
# never reached the images, and nothing short of a host shell could change that — which
# the owner does not have (CLAUDE.md #10). So the update itself rebuilds on fresh bases
# once a week, not every run: a full re-pull is slow, and a registry outage should cost
# one skipped refresh, not a deploy. The off switch is the owner's PWA setting (Server
# settings → Updates → Weekly security refresh), read through the api image.
#
# Only OUR images are rebuilt; image-only services (db, cloudflared, the embedder, …) are
# not pulled here — a floating tag moving under them has no smoke test and no rollback, so
# they move when the repo pins a new version. `tts-stt` is left out too: its base is
# llama-swap's floating `:vulkan` tag, i.e. a new ffmpeg and distro under Kokoro with nothing to
# vet it. The engine (`gufo`) is not in these profiles: its bases are pinned by digest, and
# local_engine_select builds it below.
BASE_REFRESH_STATE=".jbrain-base-refresh"
BASE_REFRESH_DAYS=7

base_refresh_due() {
  _last="$(cat "$BASE_REFRESH_STATE" 2>/dev/null || true)"
  case "$_last" in
    '' | *[!0-9]*) return 0 ;;
  esac
  [ $(($(date +%s) - _last)) -ge $((BASE_REFRESH_DAYS * 86400)) ]
}

# Exit 3 is the owner's "off" (not 1, which a crash or a compose error also returns).
# Anything else reads as on: a timeout, a DB hiccup, an api image built before this command
# existed (argparse exits 2) — failing closed would silently freeze the bases again, which
# is the problem this exists to fix.
base_refresh_enabled() {
  if run_bounded "$TOGGLE_TIMEOUT_S" docker compose run --rm --no-deps -T api \
    python -m jbrain.cli base-image-refresh; then
    return 0
  else
    _rc=$?
  fi
  [ "$_rc" -ne 3 ]
}

# Decided once: the engine section below keeps Gufo loaded only when no refresh is coming, and
# a second read could answer differently.
BASE_REFRESH=no
if base_refresh_due; then
  if base_refresh_enabled; then BASE_REFRESH=yes; else BASE_REFRESH=off; fi
fi

# Free the on-box LLM engine's memory BEFORE the rebuild + recreate. The engine
# keeps its resident model set (tens of GB on the Strix Halo box) pinned in unified
# memory, and it is profile-gated — the plain `up -d` below never recreates it, so
# without this it sits at full memory through the whole update. Recreating every
# other container on top of that once spiked allocation into a kernel reclaim
# livelock that hard-locked the host (even USB keyboard/mouse), forcing a power
# cycle. Stopping it here releases the memory for the build/migrate/recreate; it is
# brought back deliberately, once, further down. Gated on hosting being enabled so a
# stock cloud stack is untouched; best-effort so a stop hiccup never fails the update.
#
# "The gateway" is Gufo, the only engine, answering at the `local-llm` network alias. On the
# first update after the standard and Pooled engines were retired, one of THOSE can still be
# the engine that is up: the unload below reaches it through the same alias, and
# local_engine_retire then removes it by its compose labels, since the compose file no longer
# names it.
LOCAL_LLM_RUNNING=""
# The engine helpers (local_engine_start and friends) — shared with the model sync so how the
# engine starts and stops is decided in exactly one place.
. src/deploy/local-engine.sh
# Bounded the same way as this script's other one-offs: the helpers run with the stack
# quiesced, where an unbounded `compose run` hangs the whole update.
# shellcheck disable=SC2034  # read by the sourced helpers
LOCAL_ENGINE_RUNNER="run_bounded $TOGGLE_TIMEOUT_S"
# shellcheck disable=SC2034  # read by the sourced helpers
LOCAL_ENGINE_UNLOAD_RUNNER="run_bounded $UNLOAD_TIMEOUT_S"
# shellcheck disable=SC2034  # read by the sourced helpers
LOCAL_ENGINE_BUILD_RUNNER="run_bounded $PULL_TIMEOUT_S"
# Set while this update leaves Gufo up (local_engine_keepable). Exported so the model sync
# knows the running engine is meant to be there.
JBRAIN_ENGINE_KEPT=""
export JBRAIN_ENGINE_KEPT

take_engine_down() {
  # 1. Ask the gateway to RELEASE its models first. Killing the container alone leaves the
  #    kernel to reclaim tens of gigabytes as the process dies, at exactly the moment the
  #    build and recreate start allocating — which is the race the note above describes.
  #    Unloading first makes that memory go away in a controlled way, before anything
  #    needs it. Best-effort: a gateway already down or holding nothing is a success.
  echo "[update] releasing loaded models before stopping the gateway"
  # The api is still up here, with Coder admission already closed for the update: wait
  # (at most 5 minutes) for any Coder completion in flight to finish before unloading. An old
  # api without the wait, or no api at all, gets the plain unload (local-engine.sh).
  local_engine_unload_for_update || echo "[update] unload skipped (gateway unreachable?)"

  # 2. Stop AND REMOVE it. `stop` leaves a container that a stray `up -d` — including the
  #    model sync's own, see JBRAIN_SKIP_GATEWAY_START below — can bring straight back
  #    mid-update, reloading the weights we just released into the middle of the churn.
  #    Removing it means nothing restarts the gateway by accident: it has to be recreated
  #    deliberately, which this script does once, at the end.
  echo "[update] stopping and removing the on-box engine (gufo)"
  docker compose --profile gufo rm -sf gufo || true
  ENGINE_REMOVED=1

  # 3. Do not proceed while it is still winding down. Allocating on top of a gateway that
  #    has not finished releasing is the whole failure mode; a few seconds of waiting is
  #    cheap next to a hard-locked host. Bounded, and only a warning if it overruns — the
  #    update must not hang forever on a wedged container.
  _waited=0
  while [ "$_waited" -lt 60 ]; do
    if [ -z "$(docker compose --profile gufo ps -q gufo 2>/dev/null)" ]; then
      break
    fi
    sleep 2
    _waited=$((_waited + 2))
  done
  [ "$_waited" -lt 60 ] \
    || echo "[update] WARNING: gateway still present after ${_waited}s — continuing anyway"
  echo "[update] gateway down after ${_waited}s; memory released"
}

# Go on with Gufo loaded only while there is room to: an update that finds less than
# LOCAL_ENGINE_KEEP_MIN_GB takes the engine down here, before the next heavy step, and
# continues as one that never kept it. The cache goes first: what a build left in it is not
# free, and reclaiming it under pressure is what froze this box.
keep_engine_or_take_it_down() {
  [ -n "$JBRAIN_ENGINE_KEPT" ] || return 0
  drop_page_cache
  if local_engine_keep_room; then
    echo "[update] Gufo stays loaded ($(($(_le_mem_free_kb) / 1048576)) GB free)"
    return 0
  fi
  echo "[update] only $(($(_le_mem_free_kb) / 1048576)) GB free beside Gufo (${LOCAL_ENGINE_KEEP_MIN_GB} needed) — unloading it"
  JBRAIN_ENGINE_KEPT=""
  take_engine_down
}

if grep -q '^LOCAL_LLM_ENABLED=true' .env; then
  LOCAL_LLM_RUNNING=1
  # The keepable check runs first: it also consumes the last update's record. The weekly
  # rebuild on fresh bases is the heaviest build there is, so it gets the memory, and it
  # bounds how long one Gufo process runs.
  if local_engine_keepable && [ "$BASE_REFRESH" != yes ]; then
    JBRAIN_ENGINE_KEPT=1
    QUIESCE_KEEP="$QUIESCE_KEEP gufo"
    echo "[update] nothing Gufo runs changed — leaving it loaded so open chats keep their place"
  else
    take_engine_down
  fi
fi

# The retired engines (standard `local-llm`, Pooled `flash-next`): their containers, images and
# config file, on every update whether or not hosting is on, so a box that ever ran one is
# cleaned without a terminal. After the unload above, so a retired engine still serving has
# already released its models. A no-op, and cheap, once they are gone.
local_engine_retire

# Nothing may restart the gateway between here and the deliberate restart at the end.
# local-models-sync.sh brings it up itself when the roster changed, which lands squarely in
# the middle of the build and recreate — the one window this whole dance exists to keep
# clear. It honors this flag and leaves the restart to us.
JBRAIN_SKIP_GATEWAY_START=1
export JBRAIN_SKIP_GATEWAY_START

# Stamp the image with the exact source revision being built so the running server
# can report what is deployed (debug /version) — no more guessing whether a merge is
# live. Computed from the just-reset `src` mirror (safe.directory was marked above);
# a fetch/build failure would have aborted before here, so these describe real HEAD.
JBRAIN_GIT_SHA="$(git -C src rev-parse HEAD 2>/dev/null || echo unknown)"
JBRAIN_GIT_DESCRIBE="$(git -C src describe --tags --always --dirty 2>/dev/null || echo unknown)"
JBRAIN_BUILD_TIME="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
export JBRAIN_GIT_SHA JBRAIN_GIT_DESCRIBE JBRAIN_BUILD_TIME

# Persist them into .env as well as exporting them. compose reads .env automatically, so
# the stamp becomes a property of the DEPLOYMENT DIRECTORY rather than of this one script's
# process environment. Exporting alone means any later `docker compose build` run outside
# this script — a per-service rebuild from Ops, a hand-run recreate — resolves
# `${JBRAIN_GIT_SHA:-unknown}` to literally "unknown" and bakes an image that cannot say
# which revision it is. That is precisely the question /api/debug/version exists to answer,
# and it was observed answering "unknown" on a box whose deploy history had the real sha.
for _stamp in "JBRAIN_GIT_SHA=$JBRAIN_GIT_SHA" \
              "JBRAIN_GIT_DESCRIBE=$JBRAIN_GIT_DESCRIBE" \
              "JBRAIN_BUILD_TIME=$JBRAIN_BUILD_TIME"; do
  _key="${_stamp%%=*}"
  # Rewrite in place when present, append when not — never accumulate duplicate keys, which
  # would leave the LAST write winning by accident of ordering.
  if grep -q "^${_key}=" .env; then
    sed -i "s|^${_key}=.*|${_stamp}|" .env
  else
    printf '%s\n' "$_stamp" >> .env
  fi
done
# A previous update may have been SIGKILLed mid-quiesce (the supervisor's reaper, a power
# cut) and left services stopped. Put them back before this update takes its own census,
# or they would be invisible to it and stay down forever.
restore_stale_quiesce

# This has to run BEFORE the quiesce, not after it: quiesce_stack reads the running set
# from Docker's labels, so an orphan from a renamed service (server-brain, whisper) would
# otherwise land in the list of things to stop and, later, to start again.
# Clear containers left behind by a renamed (server-brain->wall, whisper->tts-stt) or removed
# (claude-shim) service before the `up -d` below — an old server-brain holding host port 8800
# blocks the new `wall` (which is what took the tunnel down after the split update), and any such
# labeled orphan lingers on the Ops screen. The helper sweeps by comparing labels against the
# file's full service set, so profile-gated services `--remove-orphans` would wrongly reap are kept.
echo "[update] clearing renamed/removed-service orphans"
sh src/deploy/prune-orphans.sh || echo "[update] orphan sweep skipped"

# Everything from here to the `up -d` below runs against a quiesced stack: only the
# control plane stays resident, so the build and — far more importantly — the model load
# are not competing with a dozen services for the same unified memory.
#
# Except the ComfyUI base (22 GB, pinned by digest), fetched first while everything still
# serves, so the quiesced build below never waits on it. Best-effort: a miss is pulled by
# the bounded build instead.
if grep -q '^COMFYUI_ENABLED=true' .env; then
  _comfy_base="$(sed -n 's/^ARG COMFYUI_BASE=//p' src/deploy/Dockerfile.comfyui)"
  # A new base is 22 GB pulled and unpacked with the whole stack still up: never beside Gufo.
  if [ -n "$JBRAIN_ENGINE_KEPT" ] && [ -n "$_comfy_base" ] \
    && ! docker image inspect "$_comfy_base" >/dev/null 2>&1; then
    echo "[update] the ComfyUI base changed — unloading Gufo before pulling it"
    JBRAIN_ENGINE_KEPT=""
    take_engine_down
  fi
  # The tag keeps the prune at the end from deleting a base known only by digest, which would
  # look like a new one to every update.
  if [ -n "$_comfy_base" ]; then
    if docker pull -q "$_comfy_base" >/dev/null; then
      docker tag "$_comfy_base" jbrain2-comfyui-base:local || true
    else
      echo "[update] could not prefetch the ComfyUI base — the build will pull it"
    fi
  fi
fi
quiesce_stack
keep_engine_or_take_it_down

# OOM hardening, applied BEFORE the memory-heavy phase rather than after it, which is
# where it used to sit — protection installed after the thing it protects against has
# already run is decoration. Two halves, because the callers differ in capability:
#
#  - The full host script (earlyoom via apt, persistent /etc/sysctl.d) needs the real
#    host, so it stays gated on HOST_UPDATE.
#  - The reclaim-headroom knobs themselves are NOT namespaced, so the containerized
#    caller can still apply them for this boot through a privileged one-shot. That
#    matters: the PWA path is the one that rebuilds the gateway and loads a model, and
#    it was doing so with none of this in place. Values mirror oom-hardening.sh, which
#    is what makes them survive a reboot; a test pins the two together.
if grep -q '^LOCAL_LLM_ENABLED=true' .env; then
  if [ -n "$HOST_UPDATE" ] && bash src/deploy/oom-hardening.sh; then
    :
  else
    # Either the containerized caller (no apt, no /etc/sysctl.d) or a host run where the
    # full script bowed out (not root, no systemd). Apply the knobs themselves anyway —
    # they are the half that matters for the reclaim livelock, and this boot gets them
    # even when nothing can make them persist.
    echo "[update] applying reclaim headroom for this boot"
    host_kernel_write vm/min_free_kbytes 2097152 || echo "[update] min_free_kbytes not applied"
    host_kernel_write vm/watermark_scale_factor 200 || echo "[update] watermark not applied"
    host_kernel_write vm/swappiness 10 || echo "[update] swappiness not applied"
    # earlyoom's thresholds too. This is the OS backstop the residency design leans on, and
    # until now the PWA path — the only one the owner can run — left it at whatever the last
    # host install wrote. Installing the package still needs apt (the host script's job), but
    # a box that already has it gets the corrected arguments from an ordinary Update.
    if host_file_write /etc/default/earlyoom "$EARLYOOM_ARGS_LINE" earlyoom; then
      echo "[update] earlyoom thresholds applied"
    else
      echo "[update] earlyoom thresholds NOT applied — run deploy/oom-hardening.sh on the host"
    fi
    # ttm.pages_limit is deliberately NOT written here.
    #
    # This used to attempt a runtime write and report success. That was wrong, and it
    # reported a no-op as a fix from 2026-08-19 until this change. The GTT bound is not
    # the ttm_tt_populate soft loop (which, when nothing is swappable, breaks and
    # allocates anyway) — it is the resource-manager size:
    #
    #   amdgpu_ttm.c   gtt_size = ttm_tt_pages_limit() << PAGE_SHIFT   (at probe)
    #   amdgpu_gtt_mgr.c  if (ttm_resource_manager_usage(man) > man->size) return -ENOSPC;
    #
    # `man->size` is assigned once at probe and nothing re-reads the module parameter
    # afterwards. So the write succeeds, reads back the new value, and changes no cap.
    # Only the grub entry binds, which is a genuine host step with no PWA equivalent —
    # Ops -> Host settings reports the real enforced value (mem_info_gtt_total IS
    # man->size) so the owner can see whether a reboot is owed.
  fi
fi

# ---- SDR: keep the kernel's DVB-T driver off an RTL-SDR dongle ---------------------
#
# Runs on every update but does nothing unless a dongle is actually plugged in AND
# still claimed, so this is a no-op on a box with no radio and on the second update
# after one appeared. Both halves are host operations the owner cannot perform from
# the PWA, which is exactly what host_file_write/host_module_unload exist for.
if sdr_dvb_claimed; then
  echo "[update] an RTL-SDR is held by the kernel DVB driver — blacklisting it"
  if host_file_write "$RTLSDR_BLACKLIST_PATH" "$RTLSDR_BLACKLIST"; then
    # Unbind FIRST: modprobe -r refuses an in-use module, and a bound device is use.
    host_driver_unbind dvb_usb_rtl28xxu
    if host_module_unload dvb_usb_rtl28xxu; then
      echo "[update] dvb_usb_rtl28xxu blacklisted and unloaded — the dongle is free"
    elif ! sdr_dvb_claimed; then
      # Detached but the module stayed resident (something else holds it). The
      # dongle is still free, which is what the caller actually needs.
      echo "[update] dvb_usb_rtl28xxu detached from the dongle — it is free"
    else
      # Say REBOOT, not re-plug: a blacklist stops a module loading, not one
      # already resident, so re-inserting the device just lets it re-bind.
      echo "[update] dvb_usb_rtl28xxu blacklisted but still holding the dongle — reboot to clear it"
    fi
  else
    echo "[update] could not write $RTLSDR_BLACKLIST_PATH — the dongle stays claimed"
  fi
fi

echo "[update] building images (rev $JBRAIN_GIT_DESCRIBE)"
if [ "$BASE_REFRESH" = no ]; then
  :
elif [ "$BASE_REFRESH" = off ]; then
  echo "[update] base-image refresh is OFF (Server settings → Updates) — building on the cached bases"
else
  echo "[update] base-image refresh due (every ${BASE_REFRESH_DAYS}d) — rebuilding on fresh bases"
  _now="$(date +%s)"
  _refresh_svcs="$(docker compose $TUNNEL_PROFILE $SDR_PROFILE config \
    --services 2>/dev/null | grep -v -x -e tts-stt || true)"
  if [ -n "$_refresh_svcs" ] \
    && run_bounded "$BASE_REFRESH_TIMEOUT_S" docker compose $TUNNEL_PROFILE \
      $SDR_PROFILE build --pull $_refresh_svcs; then
    echo "$_now" > "$BASE_REFRESH_STATE" 2>/dev/null || true
    echo "[update] images rebuilt on fresh bases"
  else
    # Back off a day rather than a week (a blip retries soon) and rather than not at all
    # (a base that now breaks a Dockerfile must not cost every update a failed rebuild).
    echo "$((_now - (BASE_REFRESH_DAYS - 1) * 86400))" > "$BASE_REFRESH_STATE" 2>/dev/null \
      || true
    echo "[update] rebuild on fresh bases failed — retrying the refresh in a day"
  fi
fi
# Always: builds tts-stt, and is the fallback after a failed refresh (cached, so cheap
# after a successful one). After a registry outage it builds on the cached bases. If
# instead a freshly pulled base breaks a Dockerfile, the image store may already hold it
# and this fails too: the update stops before the recreate, so the running containers keep
# serving the old images and the log names the broken build — a repo fix, not a box one.
#
# Retried once after a pause: a package mirror caught mid-sync ("File has unexpected size …
# Mirror sync in progress?") or a registry blip fails a build that passes a minute later, and
# a failed build costs the owner a whole second update. A broken Dockerfile fails both times.
if ! docker compose $TUNNEL_PROFILE $SDR_PROFILE build; then
  echo "[update] image build failed — retrying once in ${BUILD_RETRY_WAIT_S}s (a mirror or registry blip clears)"
  sleep "$BUILD_RETRY_WAIT_S"
  docker compose $TUNNEL_PROFILE $SDR_PROFILE build
fi

# On-box image generation's image (Dockerfile.comfyui: kyuz0's image with a newer ComfyUI and its
# ROCm runtime patched, so a render beside Gufo keeps its GPU queues resident). Profile-gated, so the build
# above skips it. `up --no-start` then swaps the container onto the new image without starting
# it: the quiesce restore starts it if it was running, and an owner who switched it off keeps
# it off. Best-effort and bounded, since the stack is down meanwhile: a failed or stalled build
# keeps the old image and container serving. The base was fetched before the quiesce.
keep_engine_or_take_it_down
if grep -q '^COMFYUI_ENABLED=true' .env; then
  if run_bounded "$COMFYUI_BUILD_TIMEOUT_S" docker compose --profile comfyui build comfyui; then
    docker compose --profile comfyui up -d --no-start comfyui \
      || echo "[update] WARNING: comfyui did not move to its new image — run Ops → Update again"
    # The floating tag the service used before the pin: a tagged image no prune removes.
    docker image rm docker.io/kyuz0/amd-strix-halo-comfyui:latest >/dev/null 2>&1 || true
  else
    echo "[update] WARNING: the comfyui image build failed — keeping the previous image"
  fi
fi

# ---- the engine image -------------------------------------------------------------------
#
# local_engine_select (deploy/local-engine.sh) is the ONE place the Gufo image is built —
# bounded, here in the quiesced window, and only when a Gufo model is installed or queued. Run
# AFTER the build, so the api image that answers the catalog reads is the new one. It sets
# GUFO_READY, and logs plainly when Gufo is not installed (nothing local will start).
# An engine left up has its image already, and is checked again now the builds are behind it.
keep_engine_or_take_it_down
if [ -n "$LOCAL_LLM_RUNNING" ] && [ -z "$JBRAIN_ENGINE_KEPT" ]; then
  local_engine_select
fi


# Gate 1: the new image must import the app before anything is migrated or recreated.
if ! run_bounded "$TOGGLE_TIMEOUT_S" docker compose run --rm --no-deps -T api \
    python -c "import jbrain.main"; then
  echo "[update] FAILED: the new api cannot start (its import error is above)."
  # Point the tag back too, so nothing that recreates the api later lands on the broken one.
  if docker image inspect "$API_PREVIOUS_IMAGE" >/dev/null 2>&1; then
    docker image tag "$API_PREVIOUS_IMAGE" "$API_IMAGE"
  fi
  echo "[update]         Nothing was migrated or restarted: the box keeps running the previous"
  echo "[update]         version. The fix is in the code; run Ops → Update once it lands."
  exit 1
fi

# Migrations run as late as possible — immediately before the recreate that brings up the
# code they are for, so the still-running OLD-image api never serves the owner's PWA against
# a migrated schema for the length of the builds above. The reads the new image makes before
# this (the base-refresh toggle, the engine's catalog and queue reads) are schema-tolerant and
# degrade to their defaults.
echo "[update] running migrations"
docker compose run --rm migrate

# The owner tunnel's CAs and site certificate (docs/plans/OWNER_TUNNEL_PLAN.md §3.1), made
# or renewed before the recreate so the proxy finds them on start. Never fatal: until
# they exist the owner site is simply not served, and the public site does not depend on
# them.
# Caddy reads its certificate files only when it starts, and the proxy is neither quiesced
# nor recreated by `up -d` unless its image changed, so anything made here (a renewed leaf,
# above all) is picked up by the proxy restart after `up -d`.
# The same command signs GitHub's latest Android build for the phones, and never fails on it.
OWNER_KEYS_MADE=""
if OWNER_KEYS_OUT=$(docker compose run --rm --no-deps -T api python -m jbrain.cli owner-keys ensure); then
  echo "$OWNER_KEYS_OUT"
  case "$OWNER_KEYS_OUT" in *"made:"*) OWNER_KEYS_MADE=1 ;; esac
else
  echo "$OWNER_KEYS_OUT"
  echo "[update] WARNING: owner-keys ensure failed; the owner site stays as it was"
fi

echo "[update] restarting stack"
docker compose $TUNNEL_PROFILE $SDR_PROFILE up -d
if [ -n "$OWNER_KEYS_MADE" ]; then
  echo "[update] restarting the proxy for the new owner-site certificate"
  docker compose restart proxy || echo "[update] WARNING: proxy restart failed"
fi

# End of the quiesced window. `up -d` covers the base stack; this puts back the
# profile-gated services it does not name (comfyui, the mqtt pair) so an update never
# silently leaves a feature the operator enabled switched off.
unquiesce_stack

# Gate 2: the recreated api must answer. If it does not, put the api image back to the one
# this update replaced and recreate onto it, so the PWA stays reachable to fix it from. Only
# the api image rolls back: the migrations have run and are not undone (they are additive by
# practice), and the other images keep their new build.
echo "[update] waiting for the api to answer"
if ! wait_for_api; then
  echo "[update] the new api did not answer in ${API_HEALTH_TIMEOUT_S}s; its last log lines:"
  docker compose logs --no-color --tail 40 api 2>&1 || true
  if docker image inspect "$API_PREVIOUS_IMAGE" >/dev/null 2>&1; then
    echo "[update] rolling the api back to the previous version"
    docker image tag "$API_PREVIOUS_IMAGE" "$API_IMAGE"
    docker compose $TUNNEL_PROFILE $SDR_PROFILE up -d --no-build \
      || echo "[update] WARNING: the rollback recreate failed"
    if wait_for_api; then
      echo "[update] FAILED: the new api did not start, so the box was rolled back to the"
      echo "[update]         previous api and is reachable again. Run Ops → Update once the fix lands."
    else
      echo "[update] FAILED: the new api did not start, and the previous one did not answer"
      echo "[update]         after the rollback either. The box needs a look from a terminal."
    fi
  else
    echo "[update] FAILED: the new api did not start and there is no previous image to roll"
    echo "[update]         back to."
  fi
  exit 1
fi
echo "[update] the api answers"

# Provision any locally-hosted LLM models the operator queued from the PWA (and
# keep the current + recommended set present). Runs AFTER the stack is up so the
# app stays usable during a long weight download, and the per-model progress bar
# can read on-disk bytes through the live api. Best-effort: a sync failure must
# never abort the update — the queue persists and the next update retries.
echo "[update] syncing local models"
MODEL_SYNC_FAILED=""
sh src/deploy/local-models-sync.sh \
  || { MODEL_SYNC_FAILED=1; echo "[update] local-model sync skipped (will retry next update)"; }

# The Coder sandbox runtime (gVisor, its host slice and INPUT rule, and the coder image):
# docs/plans/CODER_SESSIONS_PLAN.md §4. Its own script, called by path, so a change to it
# lands in the update that pulls it. After `up -d` and the unquiesce, beside the model sync,
# because nothing in it needs the stack down. It reports "[coder] runtime missing (reason)"
# and exits 0 on any failure; the `||` is for a script that cannot even start.
# Its image builds run beside the whole stack, so a kept Gufo is checked again before them,
# but only when one is due: with the stack up, 30 GB is often not free.
if [ -n "$JBRAIN_ENGINE_KEPT" ] && sh src/deploy/coder-runtime.sh --images-due; then
  keep_engine_or_take_it_down
fi
sh src/deploy/coder-runtime.sh || echo "[update] coder runtime step skipped (will retry next update)"

# Self-recovery from a hard hang: reboot on a kernel panic or lockup, and the chipset's
# hardware watchdog for a hang the kernel cannot report. Its own script for the same reason
# as the Coder step; it reports each layer and exits 0.
sh src/deploy/recovery-watchdog.sh || echo "[update] self-recovery step skipped (will retry next update)"

# Bring the engine back up now the churn is over (it loads models on demand). Only when
# hosting is on: the model sync above leaves it down during an update
# (JBRAIN_SKIP_GATEWAY_START), so this is the ONE place an update restarts it.
#
# Readiness is re-read here because the model sync above may just have installed or removed
# the Gufo model, and Gufo counts only with an image to run: weights that only landed in the
# sync start now, not one update later. No Gufo model, no engine — local_engine_start says so.
#
# The cache drop comes first: a build above can leave tens of GB of page cache, and the api's
# load guard counts cache as used — so without it a model that needs ~88 GB is refused ("only
# 84 GB safely available") with 109 GB really free, and stays refused, since nothing on an idle
# box reclaims that cache (2026-10-04).
if [ -n "$LOCAL_LLM_RUNNING" ]; then
  _ready_final="$(local_engine_ready)"
  if [ -n "$JBRAIN_ENGINE_KEPT" ] && [ -z "$_ready_final" ]; then
    # Uninstalled from the PWA while the images built: the sync removed its files, and the
    # engine still holds them. A catalog read that failed says nothing about it.
    if [ "$(local_engine_answer "$(local_engine_installed_ids)")" = no ]; then
      echo "[update] the Gufo model was uninstalled during the update — unloading it"
      JBRAIN_ENGINE_KEPT=""
      take_engine_down
    else
      _ready_final=1
    fi
  fi
  local_engine_drop_next
  drop_page_cache
  if [ -n "$JBRAIN_ENGINE_KEPT" ]; then echo "[update] checking the local engine is still up"
  else echo "[update] restarting the local engine"; fi
  ENGINE_REMOVED=""
  local_engine_start "$_ready_final" || true
  # Only an update that finished all it does to the engine lets the next one keep it, and only
  # with an image known to hold this source: kept from the last such update, or built here.
  if [ -n "$LOCAL_ENGINE_STARTED" ] && [ -n "$JBRAIN_ENGINE_KEPT${GUFO_BUILT:-}" ] \
    && [ -z "$MODEL_SYNC_FAILED" ]; then
    local_engine_record || true
  fi
fi

# On-box image generation: sync its models with the catalog — prune what the catalog retired,
# download what it added — so an update that changes the image model needs no shell step
# (CLAUDE.md #10). Runs from the updater container (the PWA's Update) as well as the host;
# it used to be host-only, which meant a PWA update never pulled a new image model at all.
# Best-effort: a sync failure is logged, never fatal. AFTER the LLM engine is back, so a first
# ~16 GB download never holds jerv offline; the sync bounds its own download (an hour,
# inside its container, where a timeout can actually stop it).
if grep -q '^COMFYUI_ENABLED=true' .env; then
  echo "[update] syncing on-box image models"
  sh src/deploy/image-models-sync.sh \
    || echo "[update] image-model sync skipped or timed out (will retry next update)"
fi
# YuE2's music service follows the weights the sync just settled, and is rebuilt here so a
# changed Dockerfile or llama-swap config reaches the box with the update. Outside the ComfyUI
# gate: installed YuE2 weights are the service's only switch, and a box with none is a no-op.
sh src/deploy/gufo-music-service.sh \
  || echo "[update] music service step failed (will retry next update)"
# Read-aloud's Qwen3-TTS service, the same way: its installed weights are its only switch.
sh src/deploy/gufo-tts-service.sh \
  || echo "[update] speech service step failed (will retry next update)"

# Reclaim space, but never let a prune hiccup fail the whole update (set -e) after
# the real work is done — a transient daemon error here once surfaced as a bogus
# "update failed" with a fully-updated stack.
docker image prune -f || true
# The build cache keeps what was used in the last two weeks, up to 80 GB. Capped at 10 GB it
# evicted Gufo's Nix build every time, so each update rebuilt it from scratch with nothing
# changed (3+ minutes, measured 2026-12-21).
docker builder prune -f --filter until=336h >/dev/null 2>&1 || true
docker builder prune -f --keep-storage 80GB >/dev/null 2>&1 || true
echo "[update] complete"
