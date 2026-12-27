# Tile trackers: the owner's Tiles found by the box and the phone (in progress)

> **Status:** In progress · **Last verified:** 2026-12-27 · **Waves:** T0✅ T1🟡 T2◻️ T3◻️ T4◻️ T5◻️

The owner, 2026-12-27: *"Are you able to try and do something where we use that Bluetooth to see the
tiles around?"*, then *"we should be able to use the actual phone as well"*. The box's MediaTek radio
(`0e8d:0717`, `btusb`) and the owner's Android phone listen for his Tile trackers and record where and
when each was last heard. Only the owner's own Tiles: the household decided the box should not track
anyone else's location (2026-12-27), so a Tile that matches none of his keys is never named or kept.

## How a Tile is recognized

A Tile advertises 16-bit service `0xFEED` with 10 bytes of service data: version `0x02`, a flags byte,
and an 8-byte privateId that changes every 15 minutes. Some models also rotate their Bluetooth address.
The privateId is an HMAC chain over the Tile's `auth_key`, which only the owner's Tile account can
supply (`backend/src/jbrain/tile_trackers/ids.py` gives the scheme and its source, tile-ble-ha, MIT).
Without the key a Tile can be heard but not named, and its address alone holds for some models only.
Ringing also needs the key, because the Tile authenticates commands against it.

## Waves

- **T0 ✅ The scan.** `POST /api/debug/ble/scan` (`docs/runbooks/DEBUG_ACCESS.md`): a passive raw-HCI
  scan from a throwaway supervisor helper with host networking and `NET_RAW` + `NET_ADMIN` only.
  First run on the box, 2026-12-27: 4 Tiles heard in 30 s, at −66, −69, −83 and −87 dBm, plus 7 other
  devices that were only counted.
- **T1 🟡 Link the owner's Tiles.** Server settings → Connections → Tile: the Tile (Life360) email and
  password, stored like the box's other credentials (`tile_email`, `tile_password` and each Tile's
  key in `tile_trackers` are secret rows the debug SQL console cannot read, migration 0404). Stored
  only after Tile accepts the pair, and the saved password is only ever sent with the saved email. A
  scan then names the owner's Tiles; every other Tile, and every Tile before any are linked, is
  reported by signal alone, with no address or broadcast ID. Only version-2 (hashed) adverts are
  matched. `GET /api/tile-trackers` lists the linked Tiles (id, name, archetype) for the Location
  screen, with `last_heard`, `signal` and `recent` left empty until T2 fills them. A Google-sign-in
  account sets a password first (Forgot password on
  life360.com). Built; on-box sign-in pending.
- **T2 ◻️ Sightings.** A `tile_sightings` table in the `location` domain (RLS, isolation test): one
  row per Tile per place visit, holding tile id, source (`box` / `phone` / `tile_cloud`), place
  (latitude, longitude, accuracy, or "the box"), first heard, last heard and best signal. It is shaped
  so a widget or a watch (`WIDGETS_PLAN.md`) reads each Tile's latest row, and an arrive/leave alert
  is a row opening or closing at a place. A background listen on the box writes `box` rows. Agent
  reads follow the location approval Jerv's Research chats get.
- **T3 ◻️ The phone.** The Android app adds `BLUETOOTH_SCAN` and a hardware-filtered scan for
  service data `0xFEED` delivered by `PendingIntent`, so Android wakes the app only when a Tile is
  heard. It posts the service data with the phone's current fix, reusing the location tracker the
  app already runs with background permission, and the box matches it against the keys. Android
  throttles background scans, so a sighting can arrive about a minute late.
- **T4 ◻️ Ring.** Connect to a Tile in range of the box or the phone and ring it through the TOA/MEP
  command channel, authenticated with its key (tile-ble-ha's `toa_protocol.py` is the reference).
- **T5 ◻️ Tile's own network.** Optional and off by default: sign in to Tile with the stored pair on a
  schedule and read each Tile's crowd-sourced last location as `tile_cloud` sightings.

The location screen launcher's design for Tiles is mocked separately before it is built.
