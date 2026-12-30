#!/bin/sh
# Containerized export, launched by the supervisor as a detached one-shot
# (docker:cli) like update-inner.sh. Bundles a pg_dump, the blob volume,
# and a small manifest into one archive the PWA downloads via the api's
# read-only backups mount. Only the newest export is kept — exports are
# downloads, not retention (nightly backups handle that).
#
# The phone-pairing keys are left out on purpose: any owner session can download this file, and
# with them a stolen one could pose as the box to its phones for good. An import leaves the
# box's own keys alone; on a new box the phones pair again.
set -eu

STAMP="$(date +%Y%m%d-%H%M%S)"
WORK="backups/.export-$STAMP"
OUT="export-$STAMP.jbrain.tar"

echo "[export] starting"
# backup.sh's require_backup_drive, inlined: with the backups on their own drive
# (docs/runbooks/BACKUP_DRIVE.md), a missing drive must not let this land on the main one.
[ ! -e backups.drive ] || [ -e backups/.jbrain-backup-drive ] || {
  echo "[export] the backup drive is not mounted (backups.drive is set); stopping" >&2; exit 1; }
mkdir -p "$WORK"
trap 'rm -rf "$WORK"' EXIT

echo "[export] dumping database"
# Not the food tables' rows (FOOD_TRACKER F7a): public data the box downloads again.
docker compose exec -T db pg_dump -U jbrain -Fc \
  --exclude-table-data=app.food_refs --exclude-table-data=app.food_ref_sources jbrain > "$WORK/db.dump"

echo "[export] archiving blobs"
# Not the phone's speech model (ns-phone-models): 660 MB the box fetches again from its pin.
# Nor a food or medical table's download mid-import (ns-food-refs, ns-medical-refs), nor the
# Minecraft bot's textures (fetched again from their pin) and time-lapses (swept, up to 2 GB).
docker run --rm -v jbrain_blobs:/blobs:ro -v "$(pwd)/$WORK:/out" alpine \
  tar czf /out/blobs.tar.gz --exclude=./ns-phone-models --exclude=./ns-food-refs \
  --exclude=./ns-medical-refs --exclude=./ns-minecraft-textures \
  --exclude=./ns-minecraft-media -C /blobs .

SCHEMA="$(docker compose exec -T db psql -U jbrain -d jbrain -tA \
  -c 'SELECT version_num FROM alembic_version')"
NOTES="$(docker compose exec -T db psql -U jbrain -d jbrain -tA \
  -c 'SELECT count(*) FROM app.notes WHERE deleted_at IS NULL')"
cat > "$WORK/manifest.json" <<EOF
{"stamp": "$STAMP", "schema": "$SCHEMA", "notes": $NOTES, "format": 1}
EOF

echo "[export] bundling"
tar cf "backups/$OUT" -C "$WORK" manifest.json db.dump blobs.tar.gz
rm -f $(ls backups/export-*.jbrain.tar 2>/dev/null | grep -v "$OUT") 2>/dev/null || true

echo "[export] file: $OUT"
echo "[export] complete"
