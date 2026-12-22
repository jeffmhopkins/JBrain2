#!/bin/sh
# Nightly backup: schema+data dump plus the attachments, copied differentially into a shared
# `blobstore/` with one manifest per backup (see BLOBSTORE_SYNC). The update's own backup is
# the dump alone (BACKUP_DB_ONLY=1, sidecar "db-only"), unless the newest manifest is stale.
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
# A backup is the dump AND its blobs or nothing: both are written to dot-prefixed
# .tmp names and renamed only once every step succeeded, so a failed pg_dump or sync
# never leaves a final-named file that would read as the day's newest backup and
# get the good one pruned.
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
# directly): prints how many files it copied. A file is copied again when its size or mtime
# differs, and lands under a temporary name first, so a stopped run never leaves half a file
# under a real one.
BLOBSTORE_SYNC='
set -eu
src="$1"; out="$2"; stamp="$3"
list="$out/.blobs-$stamp.list.tmp"
cd "$src"
find . -type f -exec stat -c "%s %Y %n" {} + | LC_ALL=C sort -k3 > "$list"
n=0
while read -r size mtime path; do
  dst="$out/blobstore/$path"
  if [ -f "$dst" ] && [ "$(stat -c "%s %Y" "$dst")" = "$size $mtime" ]; then continue; fi
  mkdir -p "${dst%/*}"
  cp -p "$path" "$dst.part"
  mv "$dst.part" "$dst"
  n=$((n + 1))
done < "$list"
echo "$n"
'

# Drop every store file no kept manifest names: what makes a deleted attachment's bytes
# leave the backups once the last backup that held it ages out. With no manifest at all it
# does nothing, so a store whose manifests went missing is never emptied wholesale.
gc_blobstore() { # DIR
  [ -d "$1/blobstore" ] || return 0
  ls "$1"/blobs-*.list >/dev/null 2>&1 || return 0
  cat "$1"/blobs-*.list | sed 's/^[0-9]* [0-9]* //' | LC_ALL=C sort -u > "$1/.blobstore-keep.tmp"
  (cd "$1/blobstore" && find . -type f) | LC_ALL=C sort > "$1/.blobstore-have.tmp"
  _gone=0
  LC_ALL=C comm -23 "$1/.blobstore-have.tmp" "$1/.blobstore-keep.tmp" > "$1/.blobstore-drop.tmp"
  while IFS= read -r _p; do
    rm -f "$1/blobstore/$_p"
    _gone=$((_gone + 1))
  done < "$1/.blobstore-drop.tmp"
  rm -f "$1/.blobstore-keep.tmp" "$1/.blobstore-have.tmp" "$1/.blobstore-drop.tmp"
  [ "$_gone" -eq 0 ] || echo "pruned $_gone files from blobstore"
}

# True when the newest blob archive is younger than MAX_AGE_S. A database-only backup leans
# on the nightly for the attachments, so with the nightly missing or failing (nothing on the
# PWA would say) it takes the full path itself instead of never again. On a box whose
# attachments never change the newest archive simply ages; the full path then only
# fingerprints and reuses it, which is cheap.
blobs_archived_since() { # DIR NOW_EPOCH MAX_AGE_S
  _last="$({ _stamps "$1" 'blobs-' '\.tar\.gz'; _stamps "$1" 'blobs-' '\.list'; } \
    | sort -r | head -n 1)"
  [ -n "$_last" ] || return 1
  _ge "$(_stamp_num "$_last")" "$(_stamp_at $(($2 - $3)))"
}

# Sourced by the tests for the functions above; nothing below runs.
if [ "${BACKUP_LIB_ONLY:-}" = 1 ]; then
  return 0 2>/dev/null || exit 0
fi

cd "${JBRAIN_DIR:-/opt/jbrain2}"
STAMP="$(date -u +%Y%m%d-%H%M%S)"
DUMP_TMP="backups/.jbrain-$STAMP.dump.tmp"
LIST_TMP="backups/.blobs-$STAMP.list.tmp"
# 36 h: a nightly missed once still leaves an update database-only.
DB_ONLY_MAX_AGE_S=129600

mkdir -p backups
trap 'rm -f "$DUMP_TMP" "$LIST_TMP"' EXIT

# Before writing, too: on a full disk, this is what makes room for the dump.
prune_backups backups "$(date +%s)" "$KEEP_DAYS"

docker compose exec -T db pg_dump -U jbrain -Fc jbrain > "$DUMP_TMP"

# Blob volume lands in Phase 1; archive it once it exists. "none" records a dump
# with no blob volume, which restore leaves alone.
PAIRED=none
# The update's own backup is the database alone (BACKUP_DB_ONLY=1). An update changes the
# schema and never the attachments, and re-compressing every attachment cost 11-15 minutes
# of each update (measured 2026-12-21); the nightly backup still archives them. "db-only"
# is no stamp, so restore leaves the live volume as it is, which for undoing an update is
# the point.
if [ "${BACKUP_DB_ONLY:-}" = 1 ] && blobs_archived_since backups "$(date +%s)" "$DB_ONLY_MAX_AGE_S"; then
  echo "blobs not archived (database-only backup; the nightly backup keeps them)"
  PAIRED=db-only
elif docker volume inspect jbrain_blobs >/dev/null 2>&1; then
  COPIED="$(docker run --rm -v jbrain_blobs:/blobs:ro -v "$PWD/backups:/out" alpine \
    sh -c "$BLOBSTORE_SYNC" -- /blobs /out "$STAMP")"
  # Only a whole sync names its manifest, so a failed one is never restorable.
  mv "$LIST_TMP" "backups/blobs-$STAMP.list"
  echo "blobs: $COPIED new or changed files copied to blobstore"
  PAIRED="store:$STAMP"
fi

# Sidecar first, then the dump: a dump never exists without its pairing.
printf '%s\n' "$PAIRED" > "backups/jbrain-$STAMP.blobs"
mv "$DUMP_TMP" "backups/jbrain-$STAMP.dump"

prune_backups backups "$(date +%s)" "$KEEP_DAYS"

echo "backup complete: $STAMP (blobs: $PAIRED)"
