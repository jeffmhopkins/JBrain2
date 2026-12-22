# LAN cameras: jerv looks through and steers the house's pan/tilt cameras

> **Status:** In progress · **Last verified:** 2026-12-22 · **Waves:** W1✅ W2◻️ W3◻️

The owner ordered two Wyze Cam Pan v3 cameras to flash with
[Thingino](https://github.com/themactep/thingino-firmware), an open firmware that talks
only to the house network: no Wyze cloud, no app. He asked for jerv to be able to look
through them and turn them, built before they arrive. Runbook:
`../runbooks/LAN_CAMERAS.md`.

## Shape

- **Settings → Devices → Cameras (PWA).** Add, edit and remove cameras (name, LAN
  address, user, password) and Test one, which logs in, takes a still and reads the
  motor position, showing the still or the camera's error. No terminal step anywhere.
- **One secret settings row** (`settings_store.CAMERAS_KEY`, a list), so adding a camera
  needs no new table. It is in `SECRET_SETTING_KEYS`, and migration 0353 adds it to the
  read-only-transaction policy, so the debug SQL console can never read a password. The
  API never returns a password, only `has_password`; a save that leaves one out keeps the
  saved one, matched by the camera's server-issued `id`.
- **The address is a private-LAN IP literal** (`jbrain.lan.lan_address`, shared with the
  JStream discovery), checked on save, on Test and again when the row is parsed: never a
  hostname (a DNS answer could aim it anywhere), loopback, `0.0.0.0/8`, multicast or the
  box's own Docker pools. Camera calls go straight from the api with httpx
  (`trust_env=False`, no redirects followed), never through the web netguard fetchers, which
  exist to keep the box off private addresses.
- **jerv's tools.** `camera_look` (a still, kept as a `provenance='camera'` chat image and
  attached for a seeing model) and `camera_move` (`nudge` by a percent of travel, `goto` a
  pan/tilt percent, `home`, `where`, optionally `look_after`). Both `web`-class, jerv-only,
  in `NEVER_CREW_TOOLS`, and in a new *Cameras* task tool group. A move runs without an
  approval card: it changes only where the lens points, is clamped to the motors' ends, and
  the next move undoes it (the same reasoning that runs `panel_notify` directly).
- **One driver module.** `jbrain/cameras/thingino.py` holds every path, parameter and
  response shape. Nothing else knows the wire, so the first real install corrects it, or
  swaps it for ONVIF PTZ, in one PR. The tests run against a fake Thingino
  (`backend/tests/unit/fake_thingino.py`) that changes with it.

## What the driver assumes (from a sibling T31X camera, not a Pan v3)

- Login: `POST /x/login.cgi` with JSON `{"username", "password": base64(password)}`, which
  sets a session cookie. A 401/403, a redirect to a login page, or HTML where a still or
  JSON was expected means log in again, once.
- Still: `GET /x/dl0.jpg`.
- Motor range: `GET /x/json-motor-params.cgi` → `steps_pan`, `steps_tilt`, `pos_0_x`,
  `pos_0_y`.
- Motor: `GET /x/json-motor.cgi?d=j` (read `xpos`/`ypos`), `d=g&x=&y=` (relative steps),
  `d=x&x=&y=` (absolute), `d=r` (recalibrate, then `d=x` to `pos_0`). Answers
  `{code, result, message}`; the numbers are looked for at the top level and one level down.
- A move is waited out by polling `d=j` until two reads agree (at most 8 s).
- `PAN_RIGHT` and `TILT_UP` are the step signs for "right" and "up"; either may be backwards.

## Waves

### W1 — built against a fake camera ✅

The settings API and PWA section, the two tools, the driver, the LAN guard, migration 0353,
and tests: the driver against the fake camera, the tool handlers, the settings API (the LAN
guard and the never-echoed password covered whole), and the PWA section.

### W2 — verify on the real cameras and fix the driver ◻️

On the first flashed Pan v3: Test from Settings, then check each assumption above (the login
shape and cookie name, what a lapsed session answers, where `xpos`/`ypos` sit, the step
counts and home, which way is right and up, how long `d=r` takes) and correct
`thingino.py` and the fake together. If the motor CGI is missing or wrong on the Pan v3,
switch the driver to ONVIF PTZ instead.

### W3 — live view, motion, and casting ◻️

A live RTSP view in the PWA, motion events over MQTT or ONVIF reaching jerv, and casting a
camera to a TV.
