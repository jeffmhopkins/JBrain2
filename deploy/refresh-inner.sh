#!/bin/sh
# Pull main and rebuild ONE compose service — the fast path between `rebuild` (which
# applies code already on the box and never pulls) and `update` (which pulls and then
# rebuilds the world, taking ten minutes and unloading every model on the way).
#
# It exists because the sdr sidecar is pure Python behind an apt-only image, so a
# one-line change to a measurement costs a full system update to try. That turns every
# question about the radio into a ten-minute round trip, and the owner has no terminal
# to shortcut it with (CLAUDE.md #10) — so the shortcut has to be an operable route.
#
# **It takes no ref, and that is the security property**, exactly as `update` does not:
# the reset target is the tracked upstream, so a caller can ask for what a merged PR
# already put on `main` and nothing else. A ref parameter here would turn a capability
# token into remote code execution on the box.
#
# **It is a PARTIAL deploy, deliberately.** The source mirror moves to main for every
# service, but only the named one is rebuilt — so the api can be running older code than
# `src` describes until a full `update` follows. That is the right trade for iterating on
# one sidecar and the wrong one for shipping, which is why the log says so and the
# runbook says so louder. It also does NOT refresh the host helper files (compose,
# backup.sh, jbrain): a compose or Dockerfile-path change still needs a full update.
#
# $1 is the compose service name; the supervisor validates it against the live service
# set and shell-quotes it before this runs, so it is a known-safe token.
set -eu

SERVICE="${1:?refresh: missing service name}"

echo "[refresh] $SERVICE: pulling latest main"
# Same dubious-ownership dance as the full update: this runs as root in an ephemeral
# container against a worktree owned by the host operator's UID, and root's container
# HOME carries no gitconfig, so a host-side safe.directory never reaches here.
git config --global --add safe.directory "$PWD/src"
# Mirror the remote exactly rather than `pull --ff-only`, for the same reason the update
# does: a deploy box should never diverge, and if it has, ff-only would abort and pin the
# stack to stale source. `@{u}` is the tracked upstream — there is no ref to pass in.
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
echo "[refresh] source now at $(git -C src rev-parse HEAD)"

# The on-box LLM engine is never `up -d`'d here: naming a profiled service enables its profile,
# so that would START it, after a long build on a serving box. local_engine_rebuild builds it
# with the engine released, recreates it stopped, and starts it again only if it was up. The
# retired engines have no service left to build.
case "$SERVICE" in
  # ComfyUI's image compiles its ROCm runtime with every core, and `up -d` would start it even
  # if the owner switched it off: only the update builds it, quiesced, and keeps it off.
  comfyui)
    echo "[refresh] comfyui is built by Ops → Update (a quiesced build that keeps its on/off state)"
    exit 1
    ;;
  local-llm|flash-next)
    echo "[refresh] $SERVICE is a retired engine — Gufo is the only on-box engine, and Ops → Update removes what is left of this one"
    exit 1
    ;;
  gufo)
    . src/deploy/local-engine.sh
    echo "[refresh] $SERVICE is the on-box engine: quiesced build, started again if it was up"
    rc=0
    local_engine_rebuild || rc=$?
    echo "[refresh] $SERVICE: done (exit $rc) — PARTIAL deploy, only this service was rebuilt"
    exit "$rc"
    ;;
esac

echo "[refresh] $SERVICE: building image"
docker compose build "$SERVICE"

echo "[refresh] $SERVICE: recreating container"
docker compose up -d "$SERVICE"

echo "[refresh] $SERVICE: done — PARTIAL deploy, only this service was rebuilt"
