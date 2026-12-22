# LAN cameras: jerv looks through and steers the house's pan/tilt cameras

> **Status:** In progress · **Last verified:** 2026-12-22 · **Waves:** W1✅ W2◻️ W3a✅ W3b✅ W3c◻️ W3d◻️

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
- **Shared aim.** `jbrain/cameras/aim.py` holds the percent-to-steps mapping, the clamp, and
  each move (`nudge`, `goto`, `view`, `home`, `where`), so a move from jerv and one from the
  PWA land on the same motor step.
- **Saved views and the activity log** (migration 0355, both owner-only and refused to jmolt).
  `app.camera_views` is a name and pan/tilt per camera, at most one of them the camera's
  *watch view* (a partial unique index). `app.camera_activity` is every look and move: the
  camera, who (jerv in a chat, a scheduled task, or the owner in the PWA), the chat and task
  links, where it pointed before and after, the view it landed on, and the still it took.
  The repo stamps a task run's chat as `task` with its task, so the tools need not know.
  Writing the log never fails the call it records. A camera still's `generated_images` row
  carries `camera_id`, and its card names the camera by id.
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

### W3a — the PWA's camera API, saved views and the activity log (backend) ✅

Owner-only `/api/cameras` (`api/cameras.py`), no GUI yet (the screens wait for the owner's
pick of `docs/mocks/camera-screens/`):

- `GET /cameras`: every camera, online or not, with pan/tilt, the view it sits at and its
  watch view. A short login and two motor reads each (3 s cap), run at once and reused for
  10 s; `?fresh=true` probes again.
- `GET /cameras/{id}/still`: the JPEG, `no-store`. Not logged: the PWA refreshes it as a
  preview.
- `POST /cameras/{id}/move`: `nudge` / `goto` / `view` / `home` / `where`, through `aim.py`,
  logged with the owner as actor (`where` is a read and is not logged).
- `GET|POST /cameras/{id}/views`, `PATCH|DELETE /cameras/{id}/views/{view_id}`: a view is
  saved at a pan/tilt, or where the camera points now; `watch: true` moves the watch mark.
- `GET /cameras/activity?camera_id=&before=&limit=`: newest first, paged by `created_at`.

`camera_move` (v2) takes `action: view` with a view name, and `action: save_view` to name
where the camera points now (so views can be made by asking jerv before the PWA has a screen
for them); every answer names the saved view the camera sits at. Removing a camera in Settings drops its views.

### W3b — motion: zones, rules, events and alerts (backend) ✅

Built ahead of the cameras and of the owner's review of the motion mocks, so the rules are
data: pydantic models stored as JSON (`jbrain/cameras/motion_rules.py`), and changing what a
rule can say needs no migration. Research: `docs/mocks/camera-screens/motion-research.md`.

- **Migration 0355**, all owner-only and refused to jmolt: `app.camera_motion_settings` (one
  camera's `DetectionSettings` as JSON, and the sha-256 of its webhook token, never the
  token), `app.camera_zones` (watch / ignore polygons in percent of the picture, each on the
  saved view it was drawn on and gone with it, its `WatchRule` / `IgnoreRule` as JSON),
  `app.camera_motion_events` (outcome, drop reason, zone, classes, box, still, the alert's
  state and what jerv said). `camera_activity.actor` gains `motion`, and its camera index
  takes `id`, for the cursor.
- **Settings per camera:** on/off, sensitivity (a minimum confidence and box size), quiet
  hours and what they do (jerv decides / log only / as usual), the repeat limit per zone,
  the daily jerv-wake cap, how long events and the camera log are kept, keeping dropped
  stills a day, and the delay before an aimed-away camera goes back to its watch view.
- **Rules per watch zone:** classes (person, vehicle, animal, package, motion), minimum
  dwell, hours, and action: wake jerv, tell the owner straight away, or log only. An ignore
  zone drops everything or only some classes.
- **The rules engine** (`motion_rules.evaluate`, pure): a camera off, with no watch view,
  mid-move or aimed away is dropped before any still; then confidence and size, ignore zones
  before watch zones, the box's foot point in the polygon, the zone's classes, hours and
  dwell, then quiet hours, the repeat limit and the daily cap. Of several detections the
  strongest action wins; a drop keeps the reason of the one that came closest.
- **The pipeline** (`cameras/motion.py`): trigger → position read and the gate → still →
  detector (none ships: until one does, motion is class `motion`, placed where the frame
  differencer found it, or anywhere for the camera's own alarm) → engine → one event row →
  a direct alert to the phone (`jbrain.notify`), or a wake left pending. `detect.py` holds
  the frame-difference and object-detector interfaces; only test fakes implement them.
- **The wake** (`agent/camera_alerts.py`): a jerv turn in the owner's Camera alerts chat,
  run like a reminder's, with the still attached and the camera, zone and classes fenced as
  data. jerv's first line is `TELL: …` (that line goes to the phone) or `QUIET: …`; an
  answer with neither, or a turn that fails, tells the plain hit line.
- **The webhook:** `POST /api/cameras/{id}/motion-hook`, its token minted in the API (shown
  once), accepted only from the camera's own LAN address and never through the tunnel. A
  JPEG body is used as the still; any other body is ignored. **The payload shape is
  unverified until W2.**
- **Back to the watch view:** every 30 s, read from the activity log; a camera whose last
  move left it off its watch view for longer than its delay is sent back (actor `motion`).
- **Retention** (`cameras/retention.py`, hourly): events and the camera log by each camera's
  settings, dropped motion's stills after a day, and camera stills once their camera's
  history time is up, unless an event holds one or the owner kept it.
- **Carried from W3a:** a `(created_at, id)` cursor for the activity list (`before_id`), and
  `save_view` with `watch` refused from a scheduled task's chat.
- **API** (owner-only, `api/camera_motion.py`): `GET|PUT /cameras/{id}/motion/settings`,
  `POST|DELETE /cameras/{id}/motion/webhook`, `POST /cameras/{id}/motion/clear-today`,
  `GET|POST /cameras/{id}/zones` (the watch view's, or `?view_id=`),
  `PATCH|DELETE /cameras/{id}/zones/{zone_id}`, `GET /cameras/motion/events` (`camera_id`,
  `outcome`, `before`/`before_id`), `GET /cameras/motion/events/{id}`,
  `GET /cameras/motion/counts?days=` (per day in the owner's zone, by outcome and reason).

Left for later: the frame differencer and a detector (they need the RTSP stream, W3d, and a
model whose licence fits), an image on the phone's notification (the feed carries text
only), the Camera alerts chat's "Woken by" divider and the PWA screens (W3c), mapping the
watch view to the camera's firmware preset, and "ignore things like this" from an event.
Unverified until the cameras arrive: the webhook's wire, whether the camera mutes its alarm
while the motors run, and how the sensitivity numbers feel on a real scene.

### W3c — the camera screens in the PWA ◻️

Waits for the owner's pick of the mocks in `docs/mocks/camera-screens/`.

### W3d — live view and casting ◻️

A live RTSP view in the PWA and casting a camera to a TV.
