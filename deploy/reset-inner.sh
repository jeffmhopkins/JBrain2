#!/bin/sh
# Containerized reset, launched by the supervisor as a detached one-shot
# (docker:cli) like import-inner.sh. A testing convenience: returns the
# database to its just-migrated factory state and clears all blobs, carrying
# ONLY the owner key (and its live sessions) across — so the owner is neither
# locked out nor logged out, while everything else (all notes/content, every
# derived row, all other principals/keys, and even seed-table edits) is gone.
#
# Why a full schema rebuild instead of a TRUNCATE allow-list: the app schema
# holds dozens of tables and grows every phase, so a hand-maintained "content
# tables" list silently goes stale and leaves new tables' data behind. Dropping
# and re-migrating resets *everything* by construction and restores seed data
# (the domains firewall, the workflow triggers/schedules/actions) to defaults
# in one step. DROP SCHEMA + alembic both need the superuser role, which is why
# this is a supervisor one-shot and never an api-side query — the api's
# least-privilege role can do neither.
set -eu

echo "[reset] starting"

echo "[reset] safety backup"
./backup.sh

# Stash the live owner key + its sessions in the public schema, which survives
# the app-schema drop, so the same owner key still logs in and existing owner
# cookies stay valid across the rebuild. Superuser psql bypasses RLS, so this
# sees the rows the api role never could.
echo "[reset] preserving owner key"
docker compose exec -T db psql -U jbrain -d jbrain -v ON_ERROR_STOP=1 -c \
  "DROP TABLE IF EXISTS public._reset_keep_principals, public._reset_keep_sessions;
   CREATE TABLE public._reset_keep_principals AS
     SELECT * FROM app.principals WHERE kind = 'owner' AND revoked_at IS NULL;
   CREATE TABLE public._reset_keep_sessions AS
     SELECT s.* FROM app.device_sessions s
       JOIN public._reset_keep_principals p ON p.id = s.principal_id
      WHERE s.revoked_at IS NULL"

# Stop the writers so the schema can be dropped out from under them and the api
# never serves a query against half-rebuilt tables; the import one-shot stops the
# same pair for the same reason. The PWA's reset view tolerates the api gap (it
# polls /reset/status through the api and flags 'unreachable' meanwhile).
echo "[reset] stopping writers"
docker compose stop api worker

# Coder sandboxes (docs/plans/CODER_SESSIONS_PLAN.md §3) outlive the rows that track them:
# the containers, their per-session networks and their disk images sit outside compose and
# outside the schema, so a reset that only rebuilt the schema would leave running sandboxes
# and full disks that no row names. With the api stopped nothing starts a new one. Only
# what carries the `jbrain.coder` label, a `jbc<sid>` name, or an image in the coder disk
# folder is touched. Best-effort: a sandbox left behind must not stop the reset, and the
# api's sweep removes a container whose sid has no row.
echo "[reset] removing coder sandboxes"
_coder_ids="$(docker ps -aq --filter label=jbrain.coder)" || _coder_ids=""
if [ -n "$_coder_ids" ]; then
  # shellcheck disable=SC2086 # one id per word
  docker rm -f $_coder_ids >/dev/null || echo "[reset] some coder containers were not removed"
fi
for _net in $(docker network ls --format '{{.Name}}' | grep -E '^jbc[a-z0-9]{11}$' || true); do
  docker network rm "$_net" >/dev/null || echo "[reset] coder network $_net was not removed"
done

# The disks are loop-mounted host files, so they come off on the HOST, through the same
# privileged helper the update uses. The same steps as the supervisor's disk_remove, for
# every image: unmount, detach, delete; a mount that will not come off keeps its image.
_CODER_DISKS_REMOVE='
base="$1"
for mnt in "$base"/mnt/*; do
  [ -d "$mnt" ] || continue
  while mountpoint -q "$mnt" 2>/dev/null; do umount "$mnt" || continue 2; done
  rmdir "$mnt" || true
done
rc=0
for img in "$base"/img/*.img "$base"/img/*.img.part; do
  [ -e "$img" ] || continue
  sid="$(basename "$img")"; sid="${sid%%.*}"
  if mountpoint -q "$base/mnt/$sid" 2>/dev/null; then rc=1; continue; fi
  for dev in $(losetup -n -O NAME -j "$img" 2>/dev/null); do losetup -d "$dev"; done
  rm -f "$img" || rc=1
done
exit "$rc"
'
. src/deploy/host-helpers.sh
if host_exec sh -c "$_CODER_DISKS_REMOVE" -- "${CODER_DISK_BASE:-/var/lib/jbrain/coder}" \
    >/dev/null 2>&1; then
  echo "[reset] coder disks removed"
else
  echo "[reset] some coder disks were not removed"
fi

echo "[reset] dropping schema"
docker compose exec -T db psql -U jbrain -d jbrain -v ON_ERROR_STOP=1 -c \
  "DROP SCHEMA IF EXISTS app CASCADE; DROP TABLE IF EXISTS public.alembic_version"

# Rebuild via the same migration runner a deploy uses, so the factory state and
# its seed data are exactly what `alembic upgrade head` produces.
echo "[reset] rebuilding schema"
docker compose run --rm migrate

echo "[reset] restoring owner key"
docker compose exec -T db psql -U jbrain -d jbrain -v ON_ERROR_STOP=1 -c \
  "INSERT INTO app.principals
     (id, kind, subject_id, key_hash, label, created_at, revoked_at)
     SELECT id, kind, subject_id, key_hash, label, created_at, revoked_at
       FROM public._reset_keep_principals;
   INSERT INTO app.device_sessions
     (id, principal_id, token_hash, label, created_at, last_seen_at, revoked_at)
     SELECT id, principal_id, token_hash, label, created_at, last_seen_at, revoked_at
       FROM public._reset_keep_sessions;
   DROP TABLE public._reset_keep_principals, public._reset_keep_sessions"

echo "[reset] clearing blobs"
docker run --rm -v jbrain_blobs:/blobs alpine find /blobs -mindepth 1 -delete

echo "[reset] restarting stack"
docker compose up -d

echo "[reset] complete"
