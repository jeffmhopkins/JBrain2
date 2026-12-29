# Tile trackers: the owner's Tiles found by the box and the phone (in progress)

> **Status:** In progress · **Last verified:** 2026-12-29 · **Waves:** T0✅ T1✅ T2✅ T3✅ T4🟡 T5◻️ T6🟡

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
- **T1 ✅ Link the owner's Tiles.** Device settings → Tiles → Tile account (moved from Server
  settings → Connections on 2026-12-29, at the owner's word): the Tile (Life360) email and
  password, stored like the box's other credentials (`tile_email`, `tile_password` and each Tile's
  key in `tile_trackers` are secret rows the debug SQL console cannot read, migration 0405). Stored
  only after Tile accepts the pair, and the saved password is only ever sent with the saved email. A
  scan then names the owner's Tiles; every other Tile, and every Tile before any are linked, is
  reported by signal alone, with no address or broadcast ID. Only version-2 (hashed) adverts are
  matched. `GET /api/tile-trackers` lists the linked Tiles (id, name, archetype) for the Location
  screen, with `last_heard`, `signal` and `recent` filled by T2. The sign-in is the
  Tile account, not the Life360 one (they are separate logins; Tile's API answered a Life360 password
  with 401 "Invalid credentials" on the box, 2026-12-27). A Google-sign-in Tile account sets a Tile
  password first, with Forgot password on the Tile app's sign-in screen. Only the sign-in step's
  401/403 is reported as a bad password. Merged; on-box sign-in pending.
- **T2 ✅ Sightings.** `app.tile_sightings` (migration 0406) holds one row per Tile, per source
  (`box` / `phone` / `network`), per visit: place (latitude, longitude and accuracy, or "Near the
  box"), first heard, last heard, best and last signal, and a hearing count. A hearing extends the
  latest row while it comes within 15 minutes and 150 m of it; otherwise it opens a new one, so an
  arrive/leave alert for a widget or a watch (`WIDGETS_PLAN.md`) is a row opening or closing. The
  table takes the location firewall: only a full owner reads or writes it, and the isolation test is
  `tests/integration/test_tile_sightings_rls.py`. The box listens all the time, 20 s scans back to
  back through the supervisor's scan, standing aside while a ring holds the radio (owner,
  2026-12-28; it was 12 s every 2 minutes), and only once a Tile is linked and the location switch
  allows it; a busy radio or a scan that fails is skipped. Only the owner's matched Tiles are
  stored. `GET /api/tile-trackers` now fills `last_heard`, `signal` (while heard in the last 5
  minutes) and `recent` (the last 5 visits). Unlinking deletes every sighting. Jerv reads them with
  `where_are_my_tiles` (2026-12-28), one of its location reads behind the chat's Location switch
  (`agent/location_pass.py`), and a Brain chat by its `location` scope: names and times, never a
  coordinate, and no card. Built.
- **T3 ✅ The phone.** Device settings → Tiles shows a **Listen with this phone** switch inside the
  Android app once Tiles are linked. It reads the app's own state (`window.__jbrainTiles`, answered
  on `__jbrainTilesState` with `on` and a `why`: Nearby devices, location, sharing or Bluetooth) and
  turning it off stops the scan (`TileScan.wanted`, on by default). Turning it on asks for Nearby devices (`BLUETOOTH_SCAN`, not
  `neverForLocation`, since each hearing is placed). The location tracker then runs a system scan
  filtered in the radio to service data `0xFEED`, low power, batched a minute at a time and delivered
  by `PendingIntent` to `TileScanReceiver`, so Android wakes the app only when a Tile is heard. It
  follows the location switch: on with it, off with it, and a hearing while paused is not kept. Each
  advert (at most one a minute per advert) is queued with the phone's last fix and sent after the
  fixes to `POST /api/locations/app/tiles`, which takes the same phone key and guards as the fixes
  route. The phone holds no keys: the box matches each advert against the owner's and drops the
  rest, records `phone` sightings, and drops a hearing from while the switch was off. When the fix it
  came with is missing or over a minute off, the hearing takes the phone's own stored fix nearest it
  in time instead (the fixes land first), so a Tile carried around sits where the phone is (owner,
  2026-12-28). With no fix within 15 minutes either way it is "Near your phone" rather than at a
  stale spot. Built.
- **T4 🟡 Ring.** From the box, built (2026-12-28): Jerv's `ring_tile`, a **Ring** button beside each
  Tile in Device settings → Tiles (`POST /api/tile-trackers/{id}/ring`), and the debug
  console's `POST /api/debug/ble/ring`, all through `tile_trackers/ring.py`. It scans 8 s to find
  the Tile's current address by its key (the scan now reports each address's type), then the
  supervisor's `POST /ble/ring` runs `supervisor/ble_ring.py` in the scan's throwaway helper, under
  the same one-radio lock: an LE link over the kernel's own L2CAP socket on the ATT channel (no
  bluetoothd), the two Tile characteristics found by ATT discovery, then the TOA/MEP handshake and
  the song command, each channel command tagged with an HMAC keyed from the Tile's `auth_key`
  (ported from tile-ble-ha's `toa_protocol.py` and `ring_ble.py`, MIT, verified there on live
  Tiles). The key reaches the helper in its environment, never its command line or any answer. The
  helper first turns on the kernel's LE switch through the management channel, which bluetoothd
  would otherwise do, and resets the radio (a power cycle when it is already up). The first ring on
  the box, 2026-12-28, heard the Tile at -64 dBm but both connects timed out, with the radio already
  up. Two causes fit: the controller still locked into the scan's legacy commands, or the Tile held
  by the phone's Tile app (a Tile takes one link at a time). So the scan now counts each Tile's
  adverts that invite a connection against those that don't, and a ring's steps open with that count
  and the signal, naming a Tile heard only as held. The retry (2026-12-28, evening) ruled both out:
  the keys were open to a connection at -61 dBm and still timed out, while the badge, heard four
  times as often, rang on its second connect. A Tile at rest advertises only every several seconds,
  so a connect now waits 35 s (tile-ble-ha's wait), and the steps carry a radio trace from the
  kernel's monitor channel: the controller's scan and connect commands, any it refused, and how the
  connection ended. Whether a ring worked tells whether the Tile is at home, so Jerv and tasks need
  the Location pass for it; the api allows one ring per 20 s and ten an hour. Proven on the owner's
  badge (2026-12-28); the debug route's `steps` say how far a ring got. From the phone, built
  (2026-12-29): when the box answers `not_heard`, Device settings → Tiles rings from the Android app
  (`PhoneRing.kt`, the same TOA/MEP handshake over Android's GATT, after tile-ble-ha's MIT
  `TileRinger`). The phone holds no key. It scans 15 s for `0xFEED` adverts and sends them to
  `POST /api/locations/app/tiles/find`, which names the Tile's current address by its key and hands
  out the box's own random `randA` and token for that one ring (`tile_trackers/phone_ring.py`: one
  device and one Tile, used once, for 2 minutes). The box picks them because the same `auth_key`
  derives the Tile's tracking seed: a phone that chose them could spell the seed's input and get
  the seed back. After opening the channel with them, the phone sends only the channel's prefix
  and data to `POST /api/locations/app/tiles/channel-key`, which answers with that link's 16-byte
  session key (`tile_ids.channel_key`); a second call needs a second find (409). The key works
  the whole channel, not only the song, which the Tile's own protocol allows anyway. Both routes
  take the phone's own key and the tracker guards; 20 found Tiles a device, refilled at one a
  minute. Needs Nearby devices
  (`BLUETOOTH_SCAN` + `BLUETOOTH_CONNECT`). Waiting on a first ring on the owner's phone.
- **T5 ◻️ Tile's own network.** Optional and off by default: sign in to Tile with the stored pair on a
  schedule and read each Tile's crowd-sourced last location as `network` sightings.

- **T6 🟡 Tiles in arrive/leave tasks.** An `on_place` task (`tasks/place_trigger.py`) can name one
  of the owner's linked Tiles as who arrives or leaves (`place_tile_uuid`, migration 0409; the Tasks
  screen's **Who** picker). `tile_trackers/places.py` keeps each Tile's inside/outside per saved
  place in `app.tile_place_state` (location firewall, isolation test
  `tests/integration/test_tile_place_alerts_pg.py`) and emits a `location.tile_transition` event per
  crossing, a type of its own so the phone's dwell history never reads a Tile as a device. A placed
  hearing inside a subject-less fence is an arrival and one past its 50 m buffer a departure; a fix
  worse than 100 m says nothing. The box knows no location of its own, so it stands at the saved
  place named Home: its hearings carry Home's center (accuracy: Home's radius) so home Tiles show on
  the map (Tiles within 15 m of each other share one square, every name listed beside it and each
  name its own tap target), and they put the Tile at Home and outside every other place. Silence is
  a departure only from Home, and only after 10 minutes of a box that kept scanning (20 before it
  listened all the time: the faintest Tile, at -83 dBm, went 15 to 27 minutes unheard by the
  two-minute scans) (a gap in its scans restarts the count, and a Tile the scan heard is never
  gone); elsewhere silence just means the phone walked away. A hearing older than a Tile's state at
  a place (a phone's backlog) changes nothing. The crossing events are for a full owner alone (a
  restrictive policy on `app.events`), as the table is. The run is told which Tile moved. Places
  other than Home need the phone's hearings (T3). Built.

The location screen launcher's design for Tiles is mocked separately before it is built.
