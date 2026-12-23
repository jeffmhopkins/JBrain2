#!/bin/sh
# The Coder sandbox runtime on the host: gVisor's runsc as a Docker runtime, the host slice
# every coder container is capped by, the host INPUT rule for coder bridges, and the coder
# image. docs/plans/CODER_SESSIONS_PLAN.md §4, wave C0.
#
# Called by update-inner.sh after the stack is back up, from the freshly pulled tree, on both
# update paths (the PWA's containerized one and `jbrain update`). Everything coder-related an
# update does belongs in THIS file, so a change to it takes one update rather than two.
#
# It never fails the update. Coder is optional and fails closed: when any step fails this
# prints "[coder] runtime missing (reason)" and exits 0, the supervisor's `coder.runtime`
# check then reports the same gap, and Coder sessions refuse to start. Idempotent: a re-run
# against a host that already has this release changes nothing and reloads nothing.
#
# Runs from the install dir (/opt/jbrain2), which the updater mounts at its real host path,
# so a path under it names the same file inside the updater and on the host.
set -u

# gVisor's point release 20261130.0 (published 2026-12-02), from the dated release bucket.
# The SHA-512 is of the x86_64 gvisor.tar.bz2, which carries runsc and the gvisor-bin/
# sidecars it executes at run time (the Sentry among them) and must sit next to it. bz2
# rather than zstd: the updater's busybox tar reads bzip2 and has no zstd. x86_64 only: the
# box is x86_64, and an architecture with no pin must not fetch anything.
RUNSC_RELEASE=20261130.0
RUNSC_SHA512=8f8f9763dc3dc7df0962ad1cd694d06542154f9b56bfc5d385d94efb698a55e5bef9835841840f173725c3a8f029c33d786f6902225dbd05edeb5984fa2c2a55
RUNSC_URL_BASE="https://storage.googleapis.com/gvisor/releases/release"
RUNSC_ARCHIVE="gvisor-$RUNSC_RELEASE-x86_64.tar.bz2"

# What a session's own system needs from runsc (see the install below); the supervisor
# matches these strings exactly, so they change together.
RUNSC_SESSION_FLAGS="--allow-suid --overlay2=root:self,size=2g"

CODER_IMAGE="jbrain2-coder:local"
# The per-session gateway (C1): trusted code, built beside the sandbox image.
CODER_GW_IMAGE="jbrain2-coder-gw:local"
# The sandbox image plus the optional desktop (C6), built FROM the sandbox image.
CODER_DESKTOP_IMAGE="jbrain2-coder-desktop:local"
CODER_SLICE="jbrain-coder.slice"
# systemd nests a dashed slice name under its prefix's slice, so this is where Docker's
# `--cgroup-parent jbrain-coder.slice` puts a container.
CODER_SLICE_PATH="jbrain.slice/jbrain-coder.slice"
CODER_INPUT_UNIT="jbrain-coder-input.service"
# The slice's memory cap until the owner sets a Coder budget (the supervisor applies that
# with `systemctl set-property`, whose drop-in outranks this file): two sessions at 6.25 GB.
CODER_MEMORY_MAX=16G
# runsc needs this or newer to honor `--cgroup-parent` with the systemd cgroup driver.
MIN_SYSTEMD=244

# Overridable so the tests can point every host path at a temporary tree, the same
# injectable-paths convention as SDR_DRIVER_DIR in update-inner.sh.
CODER_SRC="${CODER_SRC:-src}"
CODER_STATE_DIR="${CODER_STATE_DIR:-$PWD/state/coder}"
CODER_BIN_DIR="${CODER_BIN_DIR:-/usr/local/bin}"
CODER_DAEMON_JSON="${CODER_DAEMON_JSON:-/etc/docker/daemon.json}"
CODER_UNIT_DIR="${CODER_UNIT_DIR:-/etc/systemd/system}"
CODER_PROC_DIR="${CODER_PROC_DIR:-/proc}"
CODER_ENV_FILE="${CODER_ENV_FILE:-.env}"
COMPOSE_PROJECT="${COMPOSE_PROJECT_NAME:-jbrain}"

# The slice every Coder container (sandbox and gateway) runs in: the memory budget, no
# swap, and a low CPU and IO weight so a sandbox build cannot starve the api, Postgres or
# llama-server. The per-device IO bandwidth caps join it in C2, with the disk images.
CODER_SLICE_UNIT="# Written by JBrain (deploy/coder-runtime.sh); rewritten by every update.
[Unit]
Description=JBrain Coder sandboxes
Before=slices.target

[Slice]
MemoryAccounting=yes
MemoryMax=$CODER_MEMORY_MAX
MemorySwapMax=0
CPUWeight=20
IOWeight=20"

# Drop everything a coder bridge (interface jbc+) sends to the HOST itself. An internal
# bridge still has a host address, and several services listen on host ports. Both
# families, with the host's own iptables/ip6tables, which resolve to the same backend (nft
# or legacy) Docker's own rules use. A oneshot ordered before docker.service so it holds
# from boot, and `-C` first so restarting it never stacks a duplicate rule. `$$` because
# systemd expands `$t` itself.
CODER_INPUT_UNIT_TEXT="# Written by JBrain (deploy/coder-runtime.sh); rewritten by every update.
[Unit]
Description=JBrain: drop host INPUT from Coder sandbox bridges (jbc+)
Before=docker.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/bin/sh -c 'for t in iptables ip6tables; do \$\$t -w 5 -C INPUT -i jbc+ -j DROP 2>/dev/null || \$\$t -w 5 -I INPUT 1 -i jbc+ -j DROP || exit 1; done'

[Install]
WantedBy=multi-user.target"

# Merge runsc into Docker's daemon config, on the host. runsc's own `install` does the merge
# (other keys and runtimes survive it); running it against a COPY is what makes a re-run a
# no-op: the live file is replaced, after a dated backup, only when the result differs.
# Exits 0 changed, 3 unchanged, 1 failed (the live file untouched).
_RUNSC_INSTALL='
set -u
runsc="$1"; conf="$2"; shift 2
tmp="$conf.jbrain-new"
mkdir -p "$(dirname "$conf")" || exit 1
if [ -f "$conf" ]; then cp "$conf" "$tmp" || exit 1; else printf "{}\n" > "$tmp" || exit 1; fi
if ! "$runsc" install --config_file="$tmp" "$@" >/dev/null 2>&1; then
  rm -f "$tmp" "$tmp~"; exit 1
fi
rm -f "$tmp~"
if [ -f "$conf" ] && cmp -s "$conf" "$tmp"; then rm -f "$tmp"; exit 3; fi
bak=none
if [ -f "$conf" ]; then
  bak="$conf.jbrain-$(date +%Y%m%d%H%M%S)"
  cp -p "$conf" "$bak" || exit 1
fi
mv "$tmp" "$conf" || exit 1
echo "$bak"
'

missing() {
  echo "[coder] runtime missing ($1)"
}

# Fetch a URL to a file with whichever client this side has: the updater's busybox has
# wget and no curl; a host usually has both.
fetch() {
  if command -v curl >/dev/null 2>&1; then
    curl -fsSL --proto '=https' --proto-redir '=https' --retry 2 -o "$2" "$1"
  else
    wget -q -O "$2" "$1"
  fi
}

# The value of KEY in the env file (the last assignment wins, as compose reads it), with
# surrounding quotes dropped.
env_value() {
  _v="$(grep "^$1=" "$CODER_ENV_FILE" 2>/dev/null | tail -n 1 | cut -d= -f2-)"
  case "$_v" in
    \"*\") _v="${_v#\"}"; _v="${_v%\"}" ;;
    \'*\') _v="${_v#\'}"; _v="${_v%\'}" ;;
  esac
  printf '%s' "$_v"
}

# The host name in a site address (`http://brain.example.com:80/x` -> brain.example.com),
# lowercased, or nothing when it is not a dotted DNS name (empty, an IP, a bare port).
site_host() {
  _h="${1#*://}"
  _h="${_h%%/*}"
  _h="${_h%:*}"
  _h="$(printf '%s' "$_h" | tr 'A-Z' 'a-z')"
  if printf '%s\n' "$_h" \
      | grep -Eqx '([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]([a-z0-9-]{0,61}[a-z0-9])?'; then
    printf '%s' "$_h"
  fi
}

# coder-egress refuses the owner's own hostnames as suffixes (CODER_SESSIONS_PLAN.md §3
# Egress), so a sandbox cannot reach his sites from his own address: the site's host, the
# owner tunnel's (it rides the same public host) and every name under the tunnel wildcard
# base host (JCODE_PREVIEW_BASE_HOST). Written each update from .env, the keys the proxy's site renderers use,
# through the container's own fixed `coder-acl` command, which validates again and reloads
# Squid. compose has just started coder-egress, so it is normally running; if it is not,
# its entrypoint has the deny-all and the next update writes the names.
egress_owner_names() {
  _cid="$(docker ps -q --filter "label=com.docker.compose.project=$COMPOSE_PROJECT" \
    --filter label=com.docker.compose.service=coder-egress 2>/dev/null | head -n 1)"
  if [ -z "$_cid" ]; then
    echo "[coder] egress owner names not written (coder-egress is not running)"
    return 0
  fi
  _site="$(env_value JBRAIN_SITE_ADDR)"
  [ -n "$_site" ] || _site="$(env_value JBRAIN_DOMAIN)"
  _names=""
  for _h in "$(site_host "$_site")" "$(site_host "$(env_value JBRAIN_DOMAIN)")" \
      "$(site_host "$(env_value JCODE_PREVIEW_BASE_HOST)")"; do
    [ -n "$_h" ] || continue
    case " $_names " in *" .$_h "*) continue ;; esac
    _names="$_names .$_h"
  done
  if printf '%s\n' $_names | docker exec -i "$_cid" coder-acl set owner_suffixes \
      >/dev/null 2>&1; then
    echo "[coder] egress owner names written:${_names:- none}"
  else
    echo "[coder] egress owner names not written (coder-acl refused them)"
  fi
}

# Step 1, in the updater (which has network): the pinned archive into the state folder,
# checked. A miss deletes the download and leaves the host untouched.
runsc_download() {
  _archive="$CODER_STATE_DIR/$RUNSC_ARCHIVE"
  if [ -f "$_archive" ] \
      && echo "$RUNSC_SHA512  $_archive" | sha512sum -c - >/dev/null 2>&1; then
    return 0
  fi
  # Root-owned and private: what sits here is about to be installed as root.
  mkdir -p "$CODER_STATE_DIR" && chmod 700 "$CODER_STATE_DIR" || return 1
  rm -f "$_archive" "$_archive.part"
  if ! fetch "$RUNSC_URL_BASE/$RUNSC_RELEASE/x86_64/gvisor.tar.bz2" "$_archive.part"; then
    rm -f "$_archive.part"
    REASON="runsc download failed"
    return 1
  fi
  if ! echo "$RUNSC_SHA512  $_archive.part" | sha512sum -c - >/dev/null 2>&1; then
    rm -f "$_archive.part"
    REASON="runsc checksum mismatch in the download"
    return 1
  fi
  mv "$_archive.part" "$_archive"
}

runsc_listed() {
  case "$(docker info --format '{{json .Runtimes}}' 2>/dev/null)" in
    *'"runsc"'*) return 0 ;;
    *) return 1 ;;
  esac
}

# A reload is asynchronous: give dockerd a few seconds to take the new config.
runsc_listed_soon() {
  _i=0
  while [ "$_i" -lt "${CODER_RELOAD_WAIT_S:-10}" ]; do
    runsc_listed && return 0
    sleep 1
    _i=$((_i + 1))
  done
  return 1
}

# Write a unit file only when its text changed, so a re-run reloads nothing. Sets
# UNITS_CHANGED when it wrote.
unit_sync() {
  _current="$(host_exec cat "$CODER_UNIT_DIR/$1" 2>/dev/null)"
  [ "$_current" = "$2" ] && return 0
  host_file_write "$CODER_UNIT_DIR/$1" "$2" || return 1
  UNITS_CHANGED=1
}

# Step 5: start a throwaway container the way the supervisor will, and read where it really
# landed. dmesg needs CAP_SYSLOG even under gVisor, so only this check gets it. The cgroup
# is read from the HOST's /proc for the container's pid: inside gVisor, /proc/self/cgroup is
# gVisor's own view and names no host path.
runtime_verify() {
  for _old in $(docker ps -aq --filter label=jbrain.coder.kind=verify 2>/dev/null); do
    docker rm -f "$_old" >/dev/null 2>&1
  done
  _cid="$(docker run -d --runtime=runsc --network none --cap-add SYSLOG \
    --cgroup-parent "$CODER_SLICE" --label jbrain.coder.kind=verify \
    --entrypoint sleep "$HELPER_IMAGE" 120 2>/dev/null)"
  if [ -z "$_cid" ]; then
    REASON="a runsc container would not start"
    return 1
  fi
  _dmesg="$(docker exec "$_cid" dmesg 2>/dev/null | head -n 3)"
  _pid="$(docker inspect -f '{{.State.Pid}}' "$_cid" 2>/dev/null)"
  _cgroup="$(host_exec cat "$CODER_PROC_DIR/$_pid/cgroup" 2>/dev/null)"
  docker rm -f "$_cid" >/dev/null 2>&1
  case "$_dmesg" in
    *gVisor*) ;;
    *) REASON="the runsc container's dmesg does not name gVisor"; return 1 ;;
  esac
  case "$_cgroup" in
    *"$CODER_SLICE_PATH"/*) ;;
    *) REASON="the runsc container is not under $CODER_SLICE_PATH"; return 1 ;;
  esac
}

# The api joins coder_core here, not in compose: a fixed address in compose is copied into
# every `docker compose run api` one-off, which then fails "address already in use" beside
# the running api. Re-run each update, since `up -d` recreating the api drops the attachment;
# the supervisor re-asserts it on every egress push too.
api_join_coder_core() {
  _cid="$(docker ps -q --filter "label=com.docker.compose.project=$COMPOSE_PROJECT" \
    --filter label=com.docker.compose.service=api \
    --filter label=com.docker.compose.oneoff=False 2>/dev/null | head -n 1)"
  _net="${COMPOSE_PROJECT}_coder_core"
  if [ -z "$_cid" ]; then
    echo "[coder] api not running; it joins coder_core on the supervisor's next push"
    return 0
  fi
  if docker inspect -f '{{json .NetworkSettings.Networks}}' "$_cid" 2>/dev/null \
      | grep -q "\"$_net\""; then
    return 0
  fi
  if docker network connect --ip 10.230.0.3 --alias api "$_net" "$_cid" >/dev/null 2>&1; then
    echo "[coder] api joined $_net at 10.230.0.3"
  else
    echo "[coder] api could not join $_net (the supervisor retries every minute)"
  fi
}

# The build label the sandbox and gateway images carry (`jbrain.coder.build`, through the
# Dockerfiles' CODER_BUILD arg): a sha256 over every input that decides what a sandbox or
# its gateway runs. The supervisor compares a live session's label with the image's, and
# the sweep stops a session built from an older tree, so a fix to the gateway or the relay
# reaches running sessions instead of waiting for them to end. Each file is hashed under
# its path relative to the tree, so the same commit gives the same label wherever it is
# checked out; a missing input hashes as missing rather than failing. Caches a run leaves
# beside the sources are not inputs. The desktop's own files (C6) are not inputs either:
# a Chromium bump must not mark every plain session stale; the desktop image carries
# coder_desktop_build_hash instead.
_coder_hash_inputs() {
  (
    cd "$CODER_SRC" 2>/dev/null || exit 1
    for _in in "$@"; do
      if [ -d "$_in" ]; then
        find "$_in" -type d \( -name __pycache__ -o -name .ruff_cache \
          -o -name .pytest_cache -o -name node_modules -o -path deploy/coder/desktop \) \
          -prune -o -type f -print
      elif [ -f "$_in" ]; then
        echo "$_in"
      else
        echo "missing $_in" >&2
      fi
    done | LC_ALL=C sort | while IFS= read -r _f; do sha256sum "$_f"; done
  ) 2>&1 | LC_ALL=C sort | sha256sum | cut -c1-64
}

coder_build_hash() {
  _coder_hash_inputs deploy/Dockerfile.coder deploy/Dockerfile.coder-gw deploy/coder \
    backend/src/jbrain/coder/opencode_tools.json
}

# The desktop image's label: the sandbox image's (it is built FROM it, so any change there
# is a change here too) and the desktop's own Dockerfile and scripts. `desktop/.`, so the
# prune above (which matches the path `deploy/coder/desktop` exactly) does not skip it.
coder_desktop_build_hash() {
  { coder_build_hash
    _coder_hash_inputs deploy/Dockerfile.coder-desktop deploy/coder/desktop/.
  } | sha256sum | cut -c1-64
}

# Whether the image builds below have real work, read from the labels they leave, so the
# update can make room first. With every label current they are cache hits.
coder_images_due() {
  _due_build="$(coder_build_hash)"
  for _due in "$CODER_IMAGE $_due_build" "$CODER_GW_IMAGE $_due_build" \
      "$CODER_DESKTOP_IMAGE $(coder_desktop_build_hash)"; do
    [ "$(docker image inspect -f '{{index .Config.Labels "jbrain.coder.build"}}' \
      "${_due% *}" 2>/dev/null)" = "${_due##* }" ] || return 0
  done
  return 1
}

coder_runtime_main() {
  REASON=""
  UNITS_CHANGED=""

  # First, and whatever the runtime's state: coder-egress runs on every box.
  api_join_coder_core
  egress_owner_names

  if [ ! -f "$CODER_SRC/deploy/host-helpers.sh" ]; then
    missing "host helpers not found"
    return 0
  fi
  . "$CODER_SRC/deploy/host-helpers.sh"

  _arch="$(uname -m)"
  if [ "$_arch" != x86_64 ]; then
    missing "no gVisor pin for $_arch"
    return 0
  fi

  # What the host needs for the slice to bind at all. Recorded, not fatal yet: runsc is
  # still installed (with the cgroup flag matching the driver), so fixing the host later
  # needs no reinstall, but Coder stays off and the verify is skipped.
  _driver="$(docker info --format '{{.CgroupDriver}}' 2>/dev/null)"
  _cgv="$(docker info --format '{{.CgroupVersion}}' 2>/dev/null)"
  _sd="$(host_exec systemctl --version 2>/dev/null | head -n 1 | awk '{print $2}')"
  _sd="${_sd%%[!0-9]*}"
  _prereq=""
  if [ "$_driver" != systemd ]; then
    _prereq="docker cgroup driver is ${_driver:-unknown}, not systemd"
  elif [ "$_cgv" != 2 ]; then
    _prereq="cgroup v${_cgv:-?}, not v2"
  elif [ -z "$_sd" ] || [ "$_sd" -lt "$MIN_SYSTEMD" ]; then
    _prereq="systemd ${_sd:-unknown} is older than $MIN_SYSTEMD"
  fi

  if ! runsc_download; then
    missing "${REASON:-runsc download failed}"
    return 0
  fi

  # Step 2: onto the host, re-checked. gvisor-bin first, so a new runsc never starts
  # against the old Sentry.
  host_binary_install "$CODER_STATE_DIR" "$RUNSC_ARCHIVE" "$RUNSC_SHA512" \
    "$CODER_BIN_DIR" gvisor-bin runsc
  case $? in
    0) echo "[coder] installed runsc $RUNSC_RELEASE" ;;
    3) ;;
    2) missing "runsc checksum mismatch on the host"; return 0 ;;
    *) missing "runsc install onto the host failed"; return 0 ;;
  esac

  # --allow-suid and a capped root overlay let a session own its system (`sudo apt-get`)
  # inside gVisor; the supervisor gives a session a writable root only when the daemon
  # lists both (supervisor/coder_host.py CODER_ALLOW_SUID_FLAG, CODER_ROOT_OVERLAY_FLAG).
  # The smoke and the desktop probe keep no-new-privileges, so set-uid stays inert there.
  if [ "$_driver" = systemd ]; then
    _bak=$(host_exec sh -c "$_RUNSC_INSTALL" -- "$CODER_BIN_DIR/runsc" \
      "$CODER_DAEMON_JSON" -- --systemd-cgroup $RUNSC_SESSION_FLAGS)
  else
    _bak=$(host_exec sh -c "$_RUNSC_INSTALL" -- "$CODER_BIN_DIR/runsc" \
      "$CODER_DAEMON_JSON" -- $RUNSC_SESSION_FLAGS)
  fi
  case $? in
    0) echo "[coder] registered runsc in $CODER_DAEMON_JSON"; _reload=1 ;;
    3) _reload="" ;;
    *) missing "runsc install into the docker config failed"; return 0 ;;
  esac
  # Also when the config was already right but the daemon never took it (a past run whose
  # reload failed), or that run's gap would outlive every later update.
  runsc_listed || _reload=1
  # Step 3: `runtimes` is live-reloadable, so a reload takes it with no container restart,
  # which matters because this runs inside one. Never `restart`.
  if [ -n "$_reload" ] && ! host_exec systemctl reload docker >/dev/null 2>&1; then
    missing "docker reload failed"
    return 0
  fi
  if [ -n "$_reload" ] && ! runsc_listed_soon; then
    # A reload is only a HUP: it "succeeds" even when dockerd rejects the new file, and
    # that file would then stop dockerd from starting at the next boot, which the owner
    # cannot repair without a terminal. Put back what this run replaced.
    if [ -n "${_bak:-}" ]; then
      if [ "$_bak" = none ]; then
        host_exec rm -f "$CODER_DAEMON_JSON"
      else
        host_exec cp -p "$_bak" "$CODER_DAEMON_JSON"
      fi
      host_exec systemctl reload docker >/dev/null 2>&1
      missing "docker rejected the runsc config; the previous daemon.json was restored"
    else
      missing "docker does not list the runsc runtime after a reload"
    fi
    return 0
  fi

  # Step 4: the slice and the INPUT rule.
  if ! unit_sync "$CODER_SLICE" "$CODER_SLICE_UNIT" \
      || ! unit_sync "$CODER_INPUT_UNIT" "$CODER_INPUT_UNIT_TEXT"; then
    missing "could not write the coder systemd units"
    return 0
  fi
  # The slice is only ever STARTED: restarting a slice stops every unit in it, which
  # from C2 means live sessions, and daemon-reload already re-applies a changed limit to
  # an active slice. The rule's oneshot is restarted when its text changed, to re-run it.
  _rule=start
  if [ -n "$UNITS_CHANGED" ]; then
    if ! host_exec systemctl daemon-reload >/dev/null 2>&1; then
      missing "systemd daemon-reload failed"
      return 0
    fi
    _rule=restart
  fi
  # Every run, not only on a change: a no-op when already enabled, and a past run that
  # wrote the unit but failed here must not leave it off at boot for good.
  if ! host_exec systemctl enable "$CODER_INPUT_UNIT" >/dev/null 2>&1; then
    missing "the INPUT rule unit could not be enabled for boot"
    return 0
  fi
  if ! host_exec systemctl start "$CODER_SLICE" >/dev/null 2>&1 \
      || ! host_exec systemctl "$_rule" "$CODER_INPUT_UNIT" >/dev/null 2>&1; then
    missing "the coder slice or INPUT rule did not start"
    return 0
  fi

  # Step 5: verify. A reload is a SIGHUP the daemon handles after systemctl returns, so the
  # new runtime may take a moment to show.
  _tries=0
  until runsc_listed || [ "$_tries" -ge 10 ]; do
    _tries=$((_tries + 1))
    sleep 1
  done
  if ! runsc_listed; then
    missing "docker does not list the runsc runtime"
    return 0
  fi
  if [ -n "$_prereq" ]; then
    missing "$_prereq"
    return 0
  fi
  if ! runtime_verify; then
    missing "$REASON"
    return 0
  fi
  echo "[coder] runtime ok (gVisor $RUNSC_RELEASE, cgroup $CODER_SLICE_PATH)"

  # The images last: they are only useful on a host that can run them. Bounded, because
  # an update that stalls here stalls with the stack up but the log still open. A missing
  # image makes the supervisor refuse sessions, so a failed build fails closed.
  # The desktop image is built FROM the sandbox image, so only once this run built that:
  # never on top of a missing one or one from an older tree.
  _build="$(coder_build_hash)"
  _desktop_build="$(coder_desktop_build_hash)"
  _coder_built=""
  for _img in "$CODER_IMAGE:Dockerfile.coder" "$CODER_GW_IMAGE:Dockerfile.coder-gw" \
      "$CODER_DESKTOP_IMAGE:Dockerfile.coder-desktop"; do
    _tag="${_img%:*}"
    _base=""
    _label="$_build"
    if [ "$_tag" = "$CODER_DESKTOP_IMAGE" ]; then
      _label="$_desktop_build"
      if [ -z "$_coder_built" ]; then
        echo "[coder] image $_tag not built (the sandbox image it builds on failed)"
        continue
      fi
      _base="CODER_BASE=$CODER_IMAGE"
    fi
    if timeout 1800 docker build -q -t "$_tag" -f "$CODER_SRC/deploy/${_img##*:}" \
        --build-arg "CODER_BUILD=$_label" ${_base:+--build-arg "$_base"} \
        "$CODER_SRC" >/dev/null; then
      echo "[coder] image $_tag built (build $_label)"
      [ "$_tag" = "$CODER_IMAGE" ] && _coder_built=1
    else
      echo "[coder] image $_tag build failed (will retry next update)"
    fi
  done
  return 0
}

# jcode is retired (CODER_SESSIONS_PLAN.md C5). The update's orphan sweep removes its container;
# this removes what compose leaves behind, since the owner has no terminal to. The network and
# image go at once (a revert rebuilds them). The `jcode_work` volume, the session checkouts, is
# the one thing a revert could not bring back, so it waits JCODE_GRACE_DAYS after the first
# update that ran this, timed by a marker in the state folder. Never fails the update.
JCODE_GRACE_DAYS=30
JCODE_IMAGE="jbrain2-jcode:local"
# 2026-01-01 UTC, well before jcode was retired: a marker dated earlier (an epoch-era clock, a
# corrupted file) would otherwise read as long past and delete the volume at once.
JCODE_MARKER_FLOOR=1767225600

jcode_retire() {
  _marker="$CODER_STATE_DIR/jcode-retired-at"
  _now="$(date +%s)"
  if [ ! -s "$_marker" ]; then
    mkdir -p "$CODER_STATE_DIR" 2>/dev/null
    printf '%s\n' "$_now" > "$_marker" 2>/dev/null \
      || echo "[coder] jcode: could not write $_marker; its files are kept"
  fi
  # `jcode` is the network an older compose file used; nothing has joined it since.
  for _net in jcode_fenced jcode; do
    _name="${COMPOSE_PROJECT}_$_net"
    docker network inspect "$_name" >/dev/null 2>&1 || continue
    if docker network rm "$_name" >/dev/null 2>&1; then
      echo "[coder] jcode: removed the $_name network"
    else
      echo "[coder] jcode: the $_name network is still in use; will retry next update"
    fi
  done
  if docker image inspect "$JCODE_IMAGE" >/dev/null 2>&1; then
    docker image rm "$JCODE_IMAGE" >/dev/null 2>&1 \
      && echo "[coder] jcode: removed the $JCODE_IMAGE image"
  fi
  _volume="${COMPOSE_PROJECT}_jcode_work"
  docker volume inspect "$_volume" >/dev/null 2>&1 || return 0
  _since="$(cat "$_marker" 2>/dev/null)"
  # Digits only, no leading zero and at most 10 of them: the shell would read 08 as bad
  # octal, or overflow on a longer number, and abort the whole script, taking every Coder
  # step after this with it.
  case "$_since" in
    "" | *[!0-9]* | 0* | ???????????*)
      echo "[coder] jcode: no readable retirement date; the $_volume volume is kept"
      return 0
      ;;
  esac
  if [ "$_since" -lt "$JCODE_MARKER_FLOOR" ] || [ "$_since" -gt "$_now" ]; then
    echo "[coder] jcode: the retirement date $_since is implausible; the $_volume volume is kept"
    return 0
  fi
  _left=$(((_since + JCODE_GRACE_DAYS * 86400 - _now + 86399) / 86400))
  if [ "$_left" -gt 0 ]; then
    echo "[coder] jcode: the $_volume volume is kept $_left more day(s), then removed"
    return 0
  fi
  if docker volume rm "$_volume" >/dev/null 2>&1; then
    echo "[coder] jcode: removed the $_volume volume ($JCODE_GRACE_DAYS days after retirement)"
  else
    echo "[coder] jcode: could not remove the $_volume volume; will retry next update"
  fi
  return 0
}

# Sourced by the tests to drive the steps against a temporary tree; run, by the update.
if [ -z "${CODER_RUNTIME_SOURCED:-}" ]; then
  if [ "${1:-}" = --images-due ]; then coder_images_due; exit $?; fi
  jcode_retire
  coder_runtime_main
  exit 0
fi
