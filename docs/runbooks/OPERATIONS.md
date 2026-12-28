# Location operations runbook

> **Status:** Living · **Last verified:** 2026-12-28

Operating phone location safely: revoking a phone, the encryption-at-rest compensating
control, and what to back up. The in-database firewall (RLS) is covered in `ARCHITECTURE.md`.

## Revoking a phone

Revoke a phone or an older tracker from **Device settings → Location trackers** (its line →
**Revoke**, then **Tap again**). It tombstones the device principal (`principals.revoked_at`), so
its next upload is refused; its past locations stay. **Delete** (also a second tap) erases its
history too. A phone added through the JBrain app is let in and revoked as a device in **Device
settings → Phones & watch**; the tracker the Location screen follows (that phone, as a rule) is
Rename-only under Location trackers, so two taps can't erase its whole history.

If the box runs the MQTT broker, `mqtt-auth` denies the next connect and the per-publish
`mqtt-acl` re-check denies a revoked device even on its own namespace, so a connected phone is
dropped on its next publish (bounded by the broker's ACL-cache TTL; keep it short). The broker
reaches both routes with its own api-minted token as go-auth's User-Agent and the api refuses any
other caller, so nothing else on the internal networks can use them as a device-key oracle. An
update `start`s a profile service it stopped rather than recreating it, so **Rebuild `mqtt` from Ops
once after the update that brought the token**; until then every phone is refused.

## Encryption at rest (compensating control)

There is **no data-retention cap, and no per-domain gate** for
location history (T7) — so the compensating control is that the data is encrypted
at rest. This is a **deploy-host invariant**, not application code:

1. Put the Postgres data volume (and the blob/backup dirs) on an **encrypted
   filesystem** — LUKS on the data disk, or a cloud provider's encrypted volume.
   On a single self-hosted box, LUKS with a passphrase entered at boot is the
   baseline; an unattended box should use a TPM-sealed key.
2. The Postgres data (Docker named volume `db_data`, mounted at
   `/home/postgres/pgdata/data`) and blobs (named volume `blobs`) inherit the host
   filesystem's encryption, as does the backups host bind mount (`./backups`) —
   there is nothing to configure in compose beyond ensuring the Docker root and
   that host path live on the encrypted mount.
3. **Backups carry the same data.** `deploy/backup.sh` output must land on
   encrypted storage too; never copy a backup to an unencrypted disk or an
   un-encrypted cloud bucket.

This does not defend against a live-server compromise (the data is decrypted in
use) — it defends a **stolen disk / decommissioned drive / lifted backup**, which
is the threat retention limits would otherwise bound.

## Device Keystore key — backup & escrow

The device key (the credential a phone publishes its location with) lives in the **Android Keystore** and is **non-exportable by
design** (plan B8): it never leaves the secure element, never reaches page
JavaScript, and cannot be backed up off the device.

There is therefore nothing to *escrow* — recovery is **re-pairing**, not key
restore:

- **Lost / replaced phone:** at home, pair the new phone from Settings → Devices (the
  code goes on a TV, or on the screen of a laptop browser at `https://jbrain.local`), then
  revoke the old one there. With no paired phone left, sign in at `https://jbrain.local` from
  any browser at home with the owner key first: the key is taken only from the home network,
  so away from home there is no way in until you are back (owner decision, no remote
  break-glass).
- **The owner key is the root of trust.** It mints pairing codes and is the only
  credential that can re-provision devices, so *it* is what must be backed up — keep
  the owner key in a password manager / hardware token, offline. Losing it means
  rotating it over SSH with `jbrain reset-owner-key`, not data loss. (That
  rotation is terminal-only by design — the root of trust cannot be re-minted
  from a surface it authenticates — but per CLAUDE.md #10 the host-access
  dependency is an acknowledged, inherent gap, not a workflow to point the owner
  at casually.)
- **A rotation mints a NEW owner principal** — the superseded row stays, with
  `revoked_at` set. Owner-only tables are gated on `app.is_owner()` (the role), so
  nothing becomes unreadable, but anything *keyed* by principal id addresses the old
  row after a rotation and reads as if it were empty. Two rules follow, and both were
  learned the hard way when the archivist reported a cleared memory and the hourly
  triage sweep silently stopped honoring the owner's corrections: resolving "the
  owner principal" means `WHERE kind = 'owner' AND revoked_at IS NULL`, and a store
  keyed by principal id carries its document forward when the current principal has
  none (`ArchivistMemoryRepo.read`). Rotation is still not data loss — but only
  because the readers account for it. The carry-forward cannot repair a box where the
  new principal already wrote a row (there is nothing left to fall back from), so
  migration `0199` is the one-time fold of any already-stranded document onto the
  active owner; it runs on the next **Ops → Update** and touches nothing on a box that
  never rotated.
- Pairing codes are **one-time and short-lived**; never reuse or store a redeemed
  code. The box keeps only each code's SHA-256 (migration `0241`), so reading the
  table — the debug console included — yields nothing redeemable; a code already on
  screen when that migration ran was hashed in place and still redeems.
