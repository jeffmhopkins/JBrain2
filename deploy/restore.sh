#!/usr/bin/env bash
# Restore a backup taken by backup.sh: database dump + blob archive.
# Drilled end-to-end (backup → wipe → restore → verify) before the system
# held real data; keep it that way after schema changes that add volumes
# or move data outside Postgres.
#
# Usage: ./restore.sh <stamp>        e.g. ./restore.sh 20260610-031500
#        ./restore.sh                lists available backups
set -euo pipefail

cd /opt/jbrain2

STAMP="${1:-}"
if [ -z "$STAMP" ]; then
  echo "usage: restore.sh <stamp>"
  echo "available backups:"
  ls -1 backups/jbrain-*.dump 2>/dev/null | sed 's|backups/jbrain-||; s|\.dump||' || echo "  (none)"
  exit 1
fi

if ! [[ "$STAMP" =~ ^[0-9]{8}-[0-9]{6}$ ]]; then
  echo "not a backup stamp: $STAMP (expected e.g. 20260610-031500)" >&2
  exit 1
fi

DUMP="backups/jbrain-$STAMP.dump"
if [ ! -f "$DUMP" ]; then
  echo "no such dump: $DUMP" >&2
  exit 1
fi

# The same lock as backup.sh: a nightly pruning the store mid-restore, or syncing a volume
# that is half rebuilt, would leave either one broken.
exec 9>backups/.backup.lock
flock -n 9 || { echo "waiting for the backup that is running…"; flock 9; }

# --- pick the blob archive (tested by supervisor/tests/test_backup_retention.py) ---
# backup.sh skips the blob tarball when the volume is unchanged, so a dump's blobs are
# not always its own stamp's. It records the pairing in jbrain-<stamp>.blobs, and that
# is the answer whenever it exists. A dump from before the sidecar always wrote its own
# same-stamp tarball, so only that exact file counts: ordering stamps written in
# different zones could pick an OLDER tarball and drop every attachment added since.
BLOBS=""
MANIFEST=""
SIDECAR="backups/jbrain-$STAMP.blobs"
if [ -f "$SIDECAR" ]; then
  paired="$(cat "$SIDECAR")"
  if [[ "$paired" =~ ^store:([0-9]{8}-[0-9]{6})$ ]]; then
    if [ -f "backups/blobs-${BASH_REMATCH[1]}.list" ]; then
      MANIFEST="backups/blobs-${BASH_REMATCH[1]}.list"
    else
      echo "warning: this dump pairs with blobs-${BASH_REMATCH[1]}.list, which is gone" >&2
    fi
  elif [[ "$paired" =~ ^[0-9]{8}-[0-9]{6}$ ]]; then
    if [ -f "backups/blobs-$paired.tar.gz" ]; then
      BLOBS="backups/blobs-$paired.tar.gz"
    else
      echo "warning: this dump pairs with blobs-$paired.tar.gz, which is gone" >&2
    fi
  fi
elif [ -f "backups/blobs-$STAMP.tar.gz" ]; then
  BLOBS="backups/blobs-$STAMP.tar.gz"
fi
# --- end pick ---

# --- store restore ---
# Rebuild the volume at $1 from the store at $2, as manifest $3 lists it. cp -p keeps each
# file's owner, but the shard directories are made here as root; the api runs as appuser and
# writes each upload's temp file inside its shard, so they, and the root, take the owner of
# the restored files (a fresh volume's root is root's own, not the api's; with no file, appuser's 1000).
STORE_RESTORE='
set -eu
find "$1" -mindepth 1 -delete
while read -r _size _mtime path; do
  mkdir -p "$(dirname "$1/$path")"
  cp -p "$2/$path" "$1/$path"
done < "$3"
owner="$(find "$1" -type f | head -n 1 | xargs -r stat -c %u:%g)"
find "$1" -type d -exec chown "${owner:-1000:1000}" {} +
'
# --- end store restore ---

# --- keys restore ---
# Put the two CAs back from the archive $3 into the volumes at $1 (keys) and $2 (certificates).
# All four are out of the archive before the first one is replaced. The volume roots take the
# files' owner: the api makes the site's certificate there, and a fresh volume's root is root's.
KEYS_RESTORE='
set -eu
umask 077
work="$(mktemp -d)"
trap "rm -rf \"$work\"" EXIT
tar xpf "$3" -C "$work"
put() {
  cp -p "$work/$1" "$2/.$1.tmp"
  mv "$2/.$1.tmp" "$2/$1"
}
for f in owner-ca.key enroll-ca.key owner-ca.crt enroll-ca.crt; do [ -s "$work/$f" ]; done
for f in owner-ca.key enroll-ca.key; do put "$f" "$1"; done
for f in owner-ca.crt enroll-ca.crt; do put "$f" "$2"; done
# A backup from before the box signed the app has none; the box keeps its own.
if [ -s "$work/app-signer.key" ]; then put app-signer.key "$1"; fi
chown "$(stat -c %u:%g "$1/owner-ca.key")" "$1" "$2"
'
# --- end keys restore ---

# Names the files in $1, having read every byte: busybox's `tar t` skips over the last
# file's contents, so an archive cut short there would still list whole.
KEYS_CHECK='
set -eu
tar xOf "$1" > /dev/null
tar tf "$1"
'

KEYS=""
[ -f "backups/owner-keys-$STAMP.tar" ] && KEYS="owner-keys-$STAMP.tar"

# Read the whole archive BEFORE anything changes. A tarball cut short by a full disk
# (the old backup.sh wrote it straight to its final name) would otherwise wipe the
# volume and then extract half of it. A damaged archive stops the restore here, with
# the database and the attachments both untouched.
# The store's equivalent: every file the manifest names must be in the store, at its size.
if [ -n "$MANIFEST" ]; then
  missing=0
  while read -r size _mtime path; do
    f="backups/blobstore/$path"
    if [ ! -f "$f" ] || [ "$(stat -c %s "$f")" != "$size" ]; then
      missing=$((missing + 1))
    fi
  done < "$MANIFEST"
  if [ "$missing" -ne 0 ]; then
    echo "error: $missing files ${MANIFEST#backups/} names are missing from the blobstore — restore aborted, nothing changed" >&2
    exit 1
  fi
fi
if [ -n "$BLOBS" ]; then
  if ! docker run --rm -v /opt/jbrain2/backups:/in:ro alpine \
    tar tzf "/in/${BLOBS#backups/}" >/dev/null; then
    echo "error: ${BLOBS#backups/} is damaged or truncated — restore aborted, nothing changed" >&2
    exit 1
  fi
fi

if [ -n "$KEYS" ]; then
  names="$(docker run --rm -v /opt/jbrain2/backups:/in:ro alpine \
    sh -c "$KEYS_CHECK" -- "/in/$KEYS" | sort | tr '\n' ' ')" || names=""
  if [ "${names#app-signer.key }" != "enroll-ca.crt enroll-ca.key owner-ca.crt owner-ca.key " ]; then
    echo "error: $KEYS is damaged — restore aborted, nothing changed" >&2
    exit 1
  fi
fi

# Writers must be off the database before objects get dropped; the db
# container itself stays up to run the restore.
docker compose stop api worker

# --clean --if-exists drops and recreates everything in the dump — tables,
# extensions, RLS policies, and grants — so the app role's least-privilege
# setup survives the round trip. Runs as the superuser, same as migrations.
docker compose exec -T db pg_restore -U jbrain -d jbrain \
  --clean --if-exists --exit-on-error < "$DUMP"

# Blob store: replace the volume contents with the paired archive. With none (the
# sidecar says "none", or names a tarball that is gone) the volume is left as-is:
# wiping it with no archive to extract would be the one unrecoverable step here.
if [ -n "$BLOBS" ]; then
  echo "blobs from ${BLOBS#backups/}"
  docker run --rm -v jbrain_blobs:/blobs -v /opt/jbrain2/backups:/in:ro alpine \
    sh -c "tar tzf '/in/${BLOBS#backups/}' >/dev/null && find /blobs -mindepth 1 -delete && tar xzf '/in/${BLOBS#backups/}' -C /blobs"
elif [ -n "$MANIFEST" ]; then
  echo "blobs from ${MANIFEST#backups/}"
  docker run --rm -v jbrain_blobs:/blobs -v /opt/jbrain2/backups:/in:ro alpine \
    sh -c "$STORE_RESTORE" -- /blobs /in/blobstore "/in/${MANIFEST#backups/}"
elif [ "${paired:-}" = db-only ]; then
  echo "blobs left as they are (a database-only backup)"
else
  echo "warning: no blob archive for $STAMP — attachment bytes left as-is" >&2
fi

# With no archive (a backup from before they were in it) the box keeps the keys it has.
if [ -n "$KEYS" ]; then
  echo "phone-pairing keys from $KEYS"
  docker run --rm -v jbrain_owner_keys:/keys -v jbrain_owner_site:/site \
    -v /opt/jbrain2/backups:/in:ro alpine sh -c "$KEYS_RESTORE" -- /keys /site "/in/$KEYS"
  # The site's certificate is made again if these are other keys than the box had.
  docker compose run --rm --no-deps -T api python -m jbrain.cli owner-keys ensure \
    || echo "warning: the owner site's certificate was not made; the next update retries" >&2
fi

docker compose up -d
if [ -n "$KEYS" ]; then
  # Caddy reads its certificate files only when it starts.
  docker compose restart proxy || echo "warning: proxy restart failed" >&2
fi

echo "restore complete: $STAMP"
# Revoking is a row in the database, so this holds with or without a key archive.
echo "a phone revoked since this backup works again: check Device settings -> Phones & watch"
