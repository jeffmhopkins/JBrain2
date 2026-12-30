#!/bin/sh
# Nightly backup: schema+data dump plus the attachments, copied differentially into a shared
# `blobstore/` with one manifest per backup (see BLOBSTORE_SYNC). The update's own backup is
# the dump and the pairing keys (BACKUP_DB_ONLY=1, sidecar "db-only"), unless the newest manifest is stale.
# Restore with restore.sh (jbrain restore <stamp>) — drilled end-to-end; keep
# both sides in step when adding volumes or moving data outside Postgres.
#
# POSIX sh (not bash): the import/reset one-shots call this from inside the
# bash-less docker:cli (Alpine) container, so a `#!/usr/bin/env bash` shebang
# fails there with "env: can't execute 'bash'". Busybox date/find/stat must do,
# which is why the date maths goes through `date -d @EPOCH` only.
#
# Retention is by stamp, not mtime: every backup from the last 48 h, then the newest per
# calendar day back KEEP_DAYS days; an update's db-only dump never takes a day's slot. Each
# dump records its attachments in `jbrain-<stamp>.blobs`: `store:<stamp>` (its manifest),
# `db-only`, `none`, or, from before the store, the stamp of the full tarball it pairs with.
# restore.sh reads that, and pruning never drops a tarball or a store file a kept dump needs.
#
# Stamps are UTC (`date -u`): update/import/reset run this in the UTC docker:cli
# container and the nightly cron on the host, and local-time stamps from the two
# did not order by real time.
#
# Nothing is final-named until it is whole: dump and manifest are written to dot-prefixed
# .tmp names and renamed once their step succeeded, so a failed pg_dump never leaves a
# final-named file that would read as the day's newest backup and get the good one pruned.
# A failed attachment sync keeps the dump as db-only rather than lose both.
set -eu

KEEP_DAYS="${KEEP_DAYS:-14}"
RECENT_S=172800

# Epoch seconds to a 14-digit stamp number (YYYYmmddHHMMSS), in UTC like the file
# names, so the two compare directly.
_stamp_at() { date -u -d "@$1" +%Y%m%d%H%M%S; }

# A file's stamp (YYYYmmdd-HHMMSS) as one 14-digit string.
_stamp_num() { printf '%s%s' "${1%%-*}" "${1#*-}"; }

# A >= B for 14-digit stamps, compared as day then time: each half fits 32 bits,
# so no shell's `test` integer width matters.
_ge() {
  [ "${1%??????}" -gt "${2%??????}" ] && return 0
  [ "${1%??????}" -eq "${2%??????}" ] && [ "${1#????????}" -ge "${2#????????}" ]
}

# Our own names only, newest first. Names never carry spaces (we wrote them).
_stamps() { # DIR PREFIX SUFFIX
  ls -1 "$1" 2>/dev/null \
    | grep -E "^$2[0-9]{8}-[0-9]{6}$3\$" \
    | sed "s/^$2//; s/$3\$//" \
    | sort -r || true
}

# Retention verdict for one stamp, walked newest first. Uses _recent, _floor and
# _seen from the caller: a day is "seen" once its newest backup is kept, so an
# older one from the same day goes.
_keep_stamp() {
  _n="$(_stamp_num "$1")"
  _d="${1%%-*}"
  if _ge "$_n" "$_recent"; then
    _seen="$_seen $_d"
    return 0
  fi
  if [ "$_d" -lt "$_floor" ]; then
    return 1
  fi
  case " $_seen " in *" $_d "*) return 1 ;; esac
  _seen="$_seen $_d"
  return 0
}

# The blob tarball a dump pairs with: the stamp its sidecar records, else (a dump
# from before sidecars) the newest tarball at or before it — restore.sh's rule.
# Prints nothing and fails when there is none, or the sidecar says "none".
blob_for_stamp() { # DIR STAMP
  if [ -f "$1/jbrain-$2.blobs" ]; then
    _p="$(cat "$1/jbrain-$2.blobs")"
    case "$_p" in
      [0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]-[0-9][0-9][0-9][0-9][0-9][0-9])
        printf '%s\n' "$_p"
        return 0
        ;;
    esac
    return 1
  fi
  # No sidecar: a dump from before it existed, which always wrote its own same-stamp
  # tarball. Only that exact match counts — ordering across stamps written in different
  # zones can name an OLDER tarball, and a dump whose own tarball is gone has none.
  if [ -f "$1/blobs-$2.tar.gz" ]; then
    printf '%s\n' "$2"
    return 0
  fi
  return 1
}

prune_backups() { # DIR NOW_EPOCH KEEP_DAYS
  _recent="$(_stamp_at $(($2 - RECENT_S)))"
  _floor="$(_stamp_at $(($2 - $3 * 86400)))"
  _floor="${_floor%??????}"

  # A run that died mid-write leaves its .tmp; a day old, nothing is still writing it.
  find "$1" -maxdepth 1 -type f -name '.*.tmp' -mtime +0 -exec rm -f {} + || true

  _seen=""
  _kept=""
  for _s in $(_stamps "$1" 'jbrain-' '\.dump'); do
    # An update's database-only dump is kept while recent and never counts as its day's
    # backup: it would otherwise displace that day's nightly, the dump its blob archive
    # pairs with, and leave every older day restorable without its attachments.
    if [ "$(cat "$1/jbrain-$_s.blobs" 2>/dev/null)" = db-only ]; then
      _ge "$(_stamp_num "$_s")" "$_recent" && continue
      rm -f "$1/jbrain-$_s.dump" "$1/jbrain-$_s.blobs"
      echo "pruned jbrain-$_s.dump"
      continue
    fi
    if _keep_stamp "$_s"; then
      _kept="$_kept $_s"
    else
      rm -f "$1/jbrain-$_s.dump" "$1/jbrain-$_s.blobs"
      echo "pruned jbrain-$_s.dump"
    fi
  done
  # A sidecar is written just before its dump is renamed into place; one whose dump
  # never arrived is a dead run's, gone once it leaves the 48 h window.
  for _s in $(_stamps "$1" 'jbrain-' '\.blobs'); do
    if [ ! -f "$1/jbrain-$_s.dump" ] && ! _ge "$(_stamp_num "$_s")" "$_recent"; then
      rm -f "$1/jbrain-$_s.blobs"
    fi
  done

  # A manifest belongs to the dump of its own stamp: it goes with it (or, with no dump,
  # once out of the 48 h window, like an orphan sidecar), and the store follows.
  for _s in $(_stamps "$1" 'blobs-' '\.list'); do
    if [ ! -f "$1/jbrain-$_s.dump" ] && ! _ge "$(_stamp_num "$_s")" "$_recent"; then
      rm -f "$1/blobs-$_s.list"
    fi
  done
  gc_blobstore "$1"
  # The phone-pairing keys go with their dump the same way.
  for _s in $(_stamps "$1" 'owner-keys-' '\.tar'); do
    if [ ! -f "$1/jbrain-$_s.dump" ] && ! _ge "$(_stamp_num "$_s")" "$_recent"; then
      rm -f "$1/owner-keys-$_s.tar"
    fi
  done

  # A tarball some kept dump restores with stays whatever its own day says —
  # skipped writes mean a dump's blobs can be days older than the dump.
  _needed=""
  for _s in $_kept; do
    _b="$(blob_for_stamp "$1" "$_s")" && _needed="$_needed $_b"
  done

  _seen=""
  for _s in $(_stamps "$1" 'blobs-' '\.tar\.gz'); do
    if _keep_stamp "$_s"; then
      continue
    fi
    case " $_needed " in *" $_s "*) continue ;; esac
    rm -f "$1/blobs-$_s.tar.gz" "$1/blobs-$_s.sha"
    echo "pruned blobs-$_s.tar.gz"
  done
}

# The differential attachment backup. Attachments are immutable files named by their
# digest, so a nightly full tarball re-compressed ~40 GB to save the few that were new, and
# kept fourteen of them (measured 2026-12-21: backups at 249 GB). Instead every backup copies
# only what the store lacks into one shared `blobstore/` and writes a manifest,
# `blobs-<stamp>.list`, of exactly what the volume held ("<size> <mtime> <path>" a line).
# The store is the union of the kept manifests; restore rebuilds the volume from one.
#
# Run inside a container holding the volume at SRC and the backups at OUT (and by the tests
# directly): prints how many files it copied. The path list is written whole before anything
# is copied, which is what gc_blobstore leans on when it races a sync. A file is copied again
# when its size or mtime differs, and lands under a temporary name first, so a stopped run
# never leaves half a file under a real one. The manifest records the store's copy as it
# landed, so restore's size check always matches what this run wrote. Files are digest-named
# hex, so the line format never meets a space or newline in a name.
BLOBSTORE_SYNC='
set -eu
src="$1"; out="$2"; stamp="$3"
list="$out/.blobs-$stamp.list.tmp"
paths="$out/.blobs-$stamp.paths.tmp"
cd "$src"
# The api writes an upload under a .tmp name and renames it into place: not an attachment yet.
# A find error must fail the backup: a short list would restore as a short volume.
# ns-phone-models holds the phone speech model, 660 MB the box can fetch again from its pin;
# ns-food-refs and ns-medical-refs only ever hold a food or medical table download while it is
# read in (FOOD_TRACKER F7a, MEDICAL_REFS.md). ns-minecraft-textures holds the Mojang block
# textures, fetched again from their pin, and ns-minecraft-media the bot time-lapses, 2 GB a
# sweep keeps turning over (MINECRAFT_BOT_PLAN §B3): a restore shows those goals without them.
find . \( -path ./ns-phone-models -o -path ./ns-food-refs -o -path ./ns-medical-refs \
  -o -path ./ns-minecraft-textures -o -path ./ns-minecraft-media \) -prune \
  -o -type f ! -name "*.tmp" \
  -print > "$out/.blobs-$stamp.raw.tmp"
LC_ALL=C sort "$out/.blobs-$stamp.raw.tmp" > "$out/.blobs-$stamp.sorting.tmp"
mv "$out/.blobs-$stamp.sorting.tmp" "$paths"
rm -f "$out/.blobs-$stamp.raw.tmp"
# Root-only: the copies keep the volume owner (uid 1000, an account on the host).
mkdir -p "$out/blobstore"
chmod 700 "$out/blobstore"
: > "$list"
n=0
while IFS= read -r path; do
  # Renamed or deleted since the listing: not part of this backup.
  cur="$(stat -c "%s %Y" "$path" 2>/dev/null)" || continue
  dst="$out/blobstore/$path"
  have=""
  [ -f "$dst" ] && have="$(stat -c "%s %Y" "$dst")"
  if [ "$have" != "$cur" ]; then
    mkdir -p "${dst%/*}"
    if ! cp -p "$path" "$dst.part"; then
      rm -f "$dst.part"
      [ -e "$path" ] && exit 1
      continue
    fi
    mv "$dst.part" "$dst"
    n=$((n + 1))
  fi
  got="$(stat -c "%s %Y" "$dst")"
  echo "$got $path" >> "$list"
done < "$paths"
rm -f "$paths"
echo "$n"
'

# The owner tunnel's two CAs (docs/plans/OWNER_TUNNEL_PLAN.md §3.1), each key and certificate:
# lost, every paired phone and the app build that carries the old CA stop working. With them the
# key that signs the Android app: lost, the phones refuse its updates. The site's own
# certificate is left out: `owner-keys ensure` makes it again from them. Root-only from its first
# byte, so nothing else that mounts the backups folder can read them. Prints "saved",
# or "none" on a box that has not made them yet.
OWNER_KEYS_SAVE='
set -eu
umask 077
keys="$1"; site="$2"; tmp="$3/.owner-keys-$4.tar.tmp"
for f in "$keys/owner-ca.key" "$keys/enroll-ca.key" "$site/owner-ca.crt" "$site/enroll-ca.crt"; do
  [ -s "$f" ] || { echo none; exit 0; }
done
work="$(mktemp -d)"
trap "rm -rf \"$work\"" EXIT
cp -p "$keys/owner-ca.key" "$keys/enroll-ca.key" "$site/owner-ca.crt" "$site/enroll-ca.crt" "$work/"
app=""
if [ -s "$keys/app-signer.key" ]; then
  cp -p "$keys/app-signer.key" "$work/"
  app=app-signer.key
fi
rm -f "$tmp"
tar cf "$tmp" -C "$work" owner-ca.key enroll-ca.key owner-ca.crt enroll-ca.crt $app
echo saved
'

# Drop every store file no kept manifest names: what makes a deleted attachment's bytes
# leave the backups once the last backup that held it ages out. With no manifest at all it
# does nothing, so a store whose manifests went missing is never emptied wholesale, and any
# read error leaves the store as it is.
#
# backup.sh holds a lock, so no sync runs alongside; this still keeps one safe if it did.
# The store is listed BEFORE the manifests are read, and an in-flight sync's path list is
# whole before its first copy, so whatever the listing saw it copy is already named. Its
# lists are read path list first, then its manifest, then the final manifests: each is
# complete before the next one replaces it. A fresh .part file is a copy in progress.
gc_blobstore() { # DIR
  [ -d "$1/blobstore" ] || return 0
  ls "$1"/blobs-*.list >/dev/null 2>&1 || return 0
  _t="$1/.blobstore"
  if ! { (cd "$1/blobstore" && find . -type f ! -name '*.part') > "$_t-have.tmp" &&
    _gc_names "$1" > "$_t-keep.tmp" &&
    LC_ALL=C sort "$_t-have.tmp" > "$_t-have.s.tmp" &&
    LC_ALL=C sort -u "$_t-keep.tmp" > "$_t-keep.s.tmp" &&
    LC_ALL=C comm -23 "$_t-have.s.tmp" "$_t-keep.s.tmp" > "$_t-drop.tmp"; }; then
    rm -f "$_t"-*.tmp
    echo "warning: blobstore not pruned (could not read it or its manifests)" >&2
    return 0
  fi
  # A copy a killed sync left behind. Only the lock makes this safe: cp -p stamps a finished
  # copy with its source's old mtime, so age alone cannot tell it from a live one.
  find "$1/blobstore" -type f -name '*.part' -mtime +0 -exec rm -f {} + || true
  _gone=0
  while IFS= read -r _p; do
    rm -f "$1/blobstore/$_p"
    _gone=$((_gone + 1))
  done < "$_t-drop.tmp"
  rm -f "$_t"-*.tmp
  [ "$_gone" -eq 0 ] || echo "pruned $_gone files from blobstore"
}

# Every path a manifest or an in-flight sync names; fails on any unreadable list.
_gc_names() { # DIR
  for _m in "$1"/.blobs-*.paths.tmp; do
    [ -f "$_m" ] || continue
    cat "$_m" || [ ! -e "$_m" ] || return 1
  done
  for _m in "$1"/.blobs-*.list.tmp; do
    [ -f "$_m" ] || continue
    sed 's/^[0-9]* [0-9]* //' "$_m" || [ ! -e "$_m" ] || return 1
  done
  # Globbed only now: a manifest renamed since the loop above is still read.
  for _m in "$1"/blobs-*.list; do
    [ -f "$_m" ] || continue
    sed 's/^[0-9]* [0-9]* //' "$_m" || return 1
  done
}

# True when the newest blob archive is younger than MAX_AGE_S. A database-only backup leans
# on the nightly for the attachments, so with the nightly missing or failing (nothing on the
# PWA would say) it takes the full path itself instead of never again. On a box whose
# attachments never change that costs a listing and nothing copied.
blobs_archived_since() { # DIR NOW_EPOCH MAX_AGE_S
  _last="$({ _stamps "$1" 'blobs-' '\.tar\.gz'; _stamps "$1" 'blobs-' '\.list'; } \
    | sort -r | head -n 1)"
  [ -n "$_last" ] || return 1
  _ge "$(_stamp_num "$_last")" "$(_stamp_at $(($2 - $3)))"
}

# Give back the page cache the attachment copies left. Each file is read and written once, so
# caching it helps nobody, and on this box cache is not free memory: the api counts it as used
# (host_metrics.read_memory_gb), and 40 GB of it left 1 GB of room for a picture beside Gufo
# until the next update (2026-12-23). The kernel can only drop the whole cache here, which is
# what an update does too. Best effort: it never costs the backup.
drop_copied_cache() {
  _drop="${JBRAIN_DROP_CACHES:-/proc/sys/vm/drop_caches}"
  # Tried rather than tested: in a container /proc/sys is read-only, and busybox's `-w` tells
  # root it is writable all the same.
  { { sync && echo 3 > "$_drop"; } || docker run --rm --privileged --network none alpine \
    sh -c 'sync; echo 3 > /proc/sys/vm/drop_caches' >/dev/null
  } 2>/dev/null || { echo "warning: could not clear the backup's page cache" >&2; return 0; }
  echo "page cache cleared"
}

# When the backups live on their own drive (bind-mounted over ./backups), a missing drive
# leaves the empty folder underneath, and a backup written there quietly fills the main
# drive while the owner believes it is on the other one. So the owner opts in with
# `backups.drive` beside the folder, and the drive's copy of the folder holds the marker:
# with the flag and no marker, refuse. The marker is in the folder, not the flag, so it
# vanishes exactly when the drive does.
require_backup_drive() { # DIR
  [ -e "$1.drive" ] || return 0
  [ -e "$1/.jbrain-backup-drive" ] && return 0
  echo "ERROR: backups go on the backup drive ($1.drive is set), but $1 holds no" \
    ".jbrain-backup-drive marker: the drive is not mounted. Nothing was backed up." >&2
  return 1
}

# Sourced by the tests for the functions above; nothing below runs.
if [ "${BACKUP_LIB_ONLY:-}" = 1 ]; then
  return 0 2>/dev/null || exit 0
fi

cd "${JBRAIN_DIR:-/opt/jbrain2}"
require_backup_drive backups || exit 1
mkdir -p backups

# One backup at a time: the nightly cron, an update, an import and a reset can all start one,
# and pruning in one would race another's copy; restore.sh takes it too. flock is util-linux
# on the host and busybox in the docker:cli container (no -w there); the same file through
# the bind mount is the same lock. Taken before the stamp, so a run that waited is stamped
# when it really ran.
if command -v flock >/dev/null 2>&1; then
  exec 9>backups/.backup.lock
  flock -n 9 || { echo "waiting for the backup already running…"; flock 9; }
fi

STAMP="$(date -u +%Y%m%d-%H%M%S)"
DUMP_TMP="backups/.jbrain-$STAMP.dump.tmp"
LIST_TMP="backups/.blobs-$STAMP.list.tmp"
# 36 h: a nightly missed once still leaves an update database-only.
DB_ONLY_MAX_AGE_S=129600

KEYS_TMP="backups/.owner-keys-$STAMP.tar.tmp"
trap 'rm -f "$DUMP_TMP" "$LIST_TMP" "$KEYS_TMP" backups/.blobs-"$STAMP".*.tmp' EXIT

# Before writing, too: on a full disk, this is what makes room for the dump.
prune_backups backups "$(date +%s)" "$KEEP_DAYS"

# The food tables (USDA and Open Food Facts, a few GB) are public data the box downloads again
# from the Food page: their rows stay out of every dump, so a restore shows them not downloaded.
docker compose exec -T db pg_dump -U jbrain -Fc \
  --exclude-table-data=app.food_refs --exclude-table-data=app.food_ref_sources jbrain > "$DUMP_TMP"

# Blob volume lands in Phase 1; archive it once it exists. "none" records a dump
# with no blob volume, which restore leaves alone.
PAIRED=none
SYNC_FAILED=""
COPIED=0
# The update's own backup is the database and the pairing keys (BACKUP_DB_ONLY=1). An update
# changes the schema and never the attachments, and re-compressing every attachment cost 11-15 minutes
# of each update (measured 2026-12-21); the nightly backup still archives them. "db-only"
# is no stamp, so restore leaves the live volume as it is, which for undoing an update is
# the point.
if [ "${BACKUP_DB_ONLY:-}" = 1 ] && blobs_archived_since backups "$(date +%s)" "$DB_ONLY_MAX_AGE_S"; then
  echo "blobs not archived (database-only backup; the nightly backup keeps them)"
  PAIRED=db-only
elif docker volume inspect jbrain_blobs >/dev/null 2>&1; then
  if COPIED="$(docker run --rm -v jbrain_blobs:/blobs:ro -v "$PWD/backups:/out" alpine \
    sh -c "$BLOBSTORE_SYNC" -- /blobs /out "$STAMP")"; then
    # Only a whole sync names its manifest, so a failed one is never restorable.
    mv "$LIST_TMP" "backups/blobs-$STAMP.list"
    echo "blobs: $COPIED new or changed files copied to blobstore"
    PAIRED="store:$STAMP"
  else
    # The dump is still good, so it is kept (db-only, which retention lets go). An update's
    # backup carries on: it never touches the attachments. Anything else fails: reset and
    # import go on to wipe the volume, and the nightly must not read as green.
    echo "warning: attachment backup failed — keeping the database dump alone" >&2
    PAIRED=db-only
    [ "${BACKUP_DB_ONLY:-}" = 1 ] || SYNC_FAILED=1
  fi
fi

# In every backup, an update's too: a few KB, and an update may be what replaces them. A failure
# never costs the dump, but the run then fails as a failed attachment sync does.
KEYS_FAILED=""
if docker volume inspect jbrain_owner_keys >/dev/null 2>&1; then
  if KEYS_OUT="$(docker run --rm -v jbrain_owner_keys:/keys:ro -v jbrain_owner_site:/site:ro \
    -v "$PWD/backups:/out" alpine sh -c "$OWNER_KEYS_SAVE" -- /keys /site /out "$STAMP")"; then
    [ "$KEYS_OUT" != saved ] || mv "$KEYS_TMP" "backups/owner-keys-$STAMP.tar"
    echo "phone-pairing keys: $KEYS_OUT"
  else
    echo "warning: backing up the phone-pairing keys failed" >&2
    [ "${BACKUP_DB_ONLY:-}" = 1 ] || KEYS_FAILED=1
  fi
fi

# Sidecar first, then the dump: a dump never exists without its pairing.
printf '%s\n' "$PAIRED" > "backups/jbrain-$STAMP.blobs"
mv "$DUMP_TMP" "backups/jbrain-$STAMP.dump"

prune_backups backups "$(date +%s)" "$KEEP_DAYS"

# Also after a sync that failed partway, which says nothing about how much it copied. An
# update's backup leaves it to the update, which drops the cache before anything heavy.
if [ "${BACKUP_DB_ONLY:-}" != 1 ] && { [ -n "$SYNC_FAILED" ] || [ "${COPIED:-0}" != 0 ]; }; then
  drop_copied_cache
fi

echo "backup complete: $STAMP (blobs: $PAIRED)"
[ -z "$SYNC_FAILED" ] || { echo "error: attachments were not backed up" >&2; exit 1; }
[ -z "$KEYS_FAILED" ] || { echo "error: phone-pairing keys were not backed up" >&2; exit 1; }
