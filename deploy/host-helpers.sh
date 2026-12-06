#!/bin/sh
# The host helpers: how a script running in the updater container (the PWA's Update) reaches
# the HOST it is updating, with the same call working from `jbrain update` on the host.
#
# Sourced, never run. update-inner.sh and coder-runtime.sh both source this file fresh from
# `src/deploy/` after the update's `git reset`, so a fix here lands in the update that pulls
# it. update-inner.sh itself runs the copy it STARTED with (the supervisor execs it before
# the pull), which is why these used to need two updates to change.
#
# Every helper has two branches. With HOST_UPDATE set the caller IS the host and acts
# directly; otherwise it is the updater container, and the helper starts a privileged
# one-shot through the Docker socket — `--pid=host` plus `nsenter -t 1` reaches the host's
# own systemd and binaries, a bind mount reaches a host file. Every one-shot runs
# `--network none`: none of them has a reason to talk to anything.

# Set by `jbrain update`; empty in the container. A caller that already decided keeps its
# value.
HOST_UPDATE="${HOST_UPDATE-${JBRAIN_HOST_UPDATE:-}}"

# The image for the privileged one-shots, pinned by digest: these containers run
# --privileged with the host's PID namespace, so what runs in them must be exactly what was
# reviewed, not whatever the floating `docker:cli` tag points at today. The multi-arch index
# digest of docker:29.10.1-cli. The first update after a bump pulls it once.
HELPER_IMAGE="${JBRAIN_UPDATER_IMAGE:-docker:29.10.1-cli@sha256:4e60c31615e83523afbb59773b25d055c0da9edcd5f80a4c6a6eebad49de1a25}"
# Every helper sends its output to /dev/null, so a failed pull would silently skip them
# all. Pull once, loudly, and fall back to the updater's own local image rather than lose
# the host knobs for this update.
# coder-runtime.sh sources this again in its own process: the exported decision spares it a
# second registry timeout.
if [ -n "${JBRAIN_HELPER_IMAGE_RESOLVED:-}" ]; then
  HELPER_IMAGE="$JBRAIN_HELPER_IMAGE_RESOLVED"
elif [ -z "$HOST_UPDATE" ] && ! docker image inspect "$HELPER_IMAGE" >/dev/null 2>&1 \
    && ! docker pull -q "$HELPER_IMAGE" >/dev/null 2>&1; then
  echo "[update] helper image pull failed; using the local docker:cli for host steps"
  HELPER_IMAGE=docker:cli
fi
JBRAIN_HELPER_IMAGE_RESOLVED="$HELPER_IMAGE"
export JBRAIN_HELPER_IMAGE_RESOLVED

# Write a host kernel knob (a path under /proc/sys), from either caller.
#
# The vm.* knobs are not namespaced — there is one set per kernel — so a privileged
# container writes exactly what the host would. That is what finally gives the
# containerized (PWA) caller a route to them: it is the path that rebuilds the gateway
# and loads a model, and until now it did that with none of the host's protection.
# Best-effort: a daemon that refuses --privileged just leaves the knob as it was.
host_kernel_write() {
  if [ -n "$HOST_UPDATE" ]; then
    echo "$2" > "/proc/sys/$1" 2>/dev/null
  else
    docker run --rm --privileged --network none "$HELPER_IMAGE" \
      sh -c "echo $2 > /proc/sys/$1" >/dev/null 2>&1
  fi
}

# Write a host file the owner cannot reach, from either caller, and optionally restart the
# unit that reads it.
#
# The containerized (PWA) branch is the point. `host_kernel_write` above already proved a
# privileged container writes the host's /proc/sys exactly as the host would; a bind mount
# extends that to a host FILE, and `nsenter` into PID 1's namespaces reaches the host's
# systemd to make a daemon re-read it. Without this, anything living in /etc is applied only
# by the host script — which the owner, who runs this box from the PWA with no terminal
# (CLAUDE.md #10), cannot invoke. That is how earlyoom's thresholds sat unapplied.
#
# Best-effort in three independent steps: the write can fail (no --privileged), the restart
# can fail (no nsenter, no systemd) without undoing the write, and a failed restart still
# leaves the file correct for the next boot. $1 = absolute host path, $2 = contents,
# $3 = optional unit to restart.
host_file_write() {
  _dir="$(dirname "$1")"
  if [ -n "$HOST_UPDATE" ]; then
    printf '%s\n' "$2" > "$1" 2>/dev/null || return 1
    [ -n "${3:-}" ] && systemctl restart "$3" >/dev/null 2>&1
    return 0
  fi
  docker run --rm --privileged --network none -v "$_dir:/hostdir" "$HELPER_IMAGE" \
    sh -c "printf '%s\n' \"\$1\" > /hostdir/\"\$2\"" -- "$2" "$(basename "$1")" \
    >/dev/null 2>&1 || return 1
  # The restart needs the HOST's systemd, which lives in PID 1's namespaces.
  [ -n "${3:-}" ] && docker run --rm --privileged --pid=host --network none "$HELPER_IMAGE" \
    nsenter -t 1 -m -u -i -n -p systemctl restart "$3" >/dev/null 2>&1
  return 0
}

# Unload a host kernel module, from either caller.
#
# The sibling of host_file_write for the other half of a blacklist: the drop-in stops
# the module being AUTOLOADED next time, but it does not evict the copy already bound
# to a device. Without this an owner with no terminal (CLAUDE.md #10) would have to
# reboot the box to finish the job.
#
# Best-effort by design: a daemon that refuses --privileged, a missing nsenter, or a
# module genuinely in use all leave the drop-in in place, so the next boot gets it.
host_module_unload() {
  if [ -n "$HOST_UPDATE" ]; then
    modprobe -r "$1" >/dev/null 2>&1
  else
    docker run --rm --privileged --pid=host --network none "$HELPER_IMAGE" \
      nsenter -t 1 -m -u -i -n -p modprobe -r "$1" >/dev/null 2>&1
  fi
}

# Run a command in the host's namespaces with the HOST's own binaries, and pass through its
# output and exit status.
#
# The general form of the nsenter restart in host_file_write: systemctl, findmnt, runsc and
# the docker daemon's config all live on the host, and a privileged container's own busybox
# copies of them would act on the container instead. No stdin is attached.
host_exec() {
  if [ -n "$HOST_UPDATE" ]; then
    "$@"
  else
    docker run --rm --privileged --pid=host --network none "$HELPER_IMAGE" \
      nsenter -t 1 -m -u -i -n -p "$@"
  fi
}

# The install half of host_binary_install, as one script both branches run: on the host
# directly, or in the helper container against bind mounts. Exits 0 installed, 3 already
# installed (nothing touched), 2 checksum mismatch (nothing touched), 1 any other failure.
#
# It RE-CHECKS the checksum the caller already checked: the archive sits in a host folder
# between the download and this copy, and the copy is what puts it on root's PATH.
# Each member is renamed into place from a staging dir on the same filesystem, so a
# reader sees the old file or the new one, never half of one. The stamp records which
# archive is installed, so a re-run with the same pin changes nothing.
_HOST_BINARY_INSTALL='
set -u
archive="$1"; sum="$2"; dest="$3"; shift 3
stamp="$dest/.jbrain-$(basename "$archive").sha512"
unchanged=1
[ "$(cat "$stamp" 2>/dev/null)" = "$sum" ] || unchanged=""
for m in "$@"; do [ -e "$dest/$m" ] || unchanged=""; done
[ -n "$unchanged" ] && exit 3
stage="$dest/.jbrain-stage.$$"
rm -rf "$stage" && mkdir -p "$stage/x" || exit 1
trap '"'"'rm -rf "$stage"'"'"' EXIT
# Check and extract the SAME private copy, so the bytes checked are the bytes installed.
cp "$archive" "$stage/a.tbz2" || exit 1
echo "$sum  $stage/a.tbz2" | sha512sum -c - >/dev/null 2>&1 || exit 2
tar -xjf "$stage/a.tbz2" -C "$stage/x" || exit 1
for m in "$@"; do [ -e "$stage/x/$m" ] || exit 1; done
for m in "$@"; do
  if [ -d "$stage/x/$m" ]; then
    rm -rf "$dest/.jbrain-old.$m"
    if [ -e "$dest/$m" ]; then mv "$dest/$m" "$dest/.jbrain-old.$m" || exit 1; fi
    if ! mv "$stage/x/$m" "$dest/$m"; then
      # Put the old tree back: runsc without its gvisor-bin cannot start at all.
      [ -e "$dest/.jbrain-old.$m" ] && mv "$dest/.jbrain-old.$m" "$dest/$m"
      exit 1
    fi
    rm -rf "$dest/.jbrain-old.$m"
  else
    mv -f "$stage/x/$m" "$dest/$m" || exit 1
  fi
done
printf "%s\n" "$sum" > "$stamp" || exit 1
'

# Install members of a pinned .tar.bz2 into a host directory, from either caller.
#
# $1 = folder holding the archive (a host path), $2 = archive file name, $3 = its SHA-512,
# $4 = host destination directory, then the members to install, in order (a directory
# member is swapped whole). Returns the script's codes above. The source folder is mounted
# read-only: the helper has no reason to change what it checks.
host_binary_install() {
  _src="$1" _name="$2" _sum="$3" _dest="$4"
  shift 4
  if [ -n "$HOST_UPDATE" ]; then
    sh -c "$_HOST_BINARY_INSTALL" -- "$_src/$_name" "$_sum" "$_dest" "$@"
  else
    docker run --rm --privileged --network none \
      -v "$_src:/src:ro" -v "$_dest:/dest" "$HELPER_IMAGE" \
      sh -c "$_HOST_BINARY_INSTALL" -- "/src/$_name" "$_sum" /dest "$@"
  fi
}
