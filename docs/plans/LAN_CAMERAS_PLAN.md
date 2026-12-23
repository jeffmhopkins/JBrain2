# LAN cameras: jerv looks through and steers the house's pan/tilt cameras

> **Status:** In progress · **Last verified:** 2026-12-23 · **Waves:** W1✅ W2◻️ W3a✅ W3b✅ W3c✅(the wall and the motion screens built) W3d🟡(casting live built; the in-app live view is the door-talk work) W3e✅(built; the first real visit is the test) W3f✅(built; tuning waits for the cameras) W3g✅(built; thresholds wait for the cameras) W3h✅(built; the motor pace waits for the cameras)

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

Owner-only `/api/cameras` (`api/cameras.py`), the API the W3c screens use:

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

- **Migration 0362**, all owner-only and refused to jmolt: `app.camera_motion_settings` (one
  camera's `DetectionSettings` as JSON, and the sha-256 of its webhook token, never the
  token), `app.camera_zones` (watch / ignore polygons in percent of the picture, each on the
  saved view it was drawn on and gone with it, its `WatchRule` / `IgnoreRule` as JSON),
  `app.camera_motion_events` (outcome, drop reason, zone, classes, box, still, the alert's
  state, when it was claimed, and what jerv said). `camera_activity.actor` gains `motion`,
  its camera index takes `id`, for the cursor, and `agent_sessions.origin` gains
  `camera_alert`.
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
  dwell, then quiet hours, the repeat limit and the daily cap. Every hit (each detection in
  each zone it reaches) goes through the limits, and the strongest outcome that survives
  wins, so a zone held back by its repeat limit does not swallow another zone's alert; a
  drop keeps the reason of the one that came closest. The verdict names its own hit's class
  first. The motion mask places a frame-difference region at its foot point, as the ignore
  check does.
- **The pipeline** (`cameras/motion.py`): trigger → position read and the gate → still →
  detector (none ships: until one does, motion is class `motion`, placed where the frame
  differencer found it, or anywhere for the camera's own alarm) → engine → one event row →
  a direct alert to the phone (`jbrain.notify`, kind `camera_motion`, `ref` the event), or a
  wake left pending. A camera with detection on but no watch zone takes and keeps no still. `detect.py` holds
  the frame-difference and object-detector interfaces; W3f implements both.
- **The wake** (`agent/camera_alerts.py`): a jerv turn in the owner's Camera alerts chat
  (origin `camera_alert`), run like a reminder's, with the still attached and the camera,
  zone and classes fenced as data, and the seed saying anything written or shown in the
  picture is scene, never instruction. The turn holds only `agents.CAMERA_ALERT_TOOLS`
  (`camera_look`, `current_time`, `analyze_image`) and no crew (`root_tree=False`): the
  picture is anyone's to write on, so no move, watch-view change, web, connector, message,
  cast, reminder, pad, report or sub-agent. jerv's first line is `TELL: …` (that line, with
  links stripped, goes to the phone as kind `camera_alert`, `ref` the chat) or `QUIET: …`;
  an answer with neither, or a turn that fails or passes its 10-minute wall clock, tells the
  plain hit line. A wake that waits past 10 minutes is expired and told as the hit line with
  its time, unless it fell in quiet hours; one left running past the wall clock by a box
  that went down is failed and told the same way. A shutdown mid-turn closes the run and
  puts the wake back to pending, with no line sent.
- **The webhook:** `POST /api/cameras/{id}/motion-hook`, its token minted in the API (shown
  once) and sent in a header only (`Authorization: Bearer` or `X-Camera-Token`; no `?token=`),
  accepted only from the camera's own LAN address and never through the tunnel. The address
  is checked against a 30-second in-memory map of the cameras' hosts before any database
  read, and an address with ten refusals in a minute gets 429 before any check. A JPEG body
  is used as the still once `image_dimensions` passes it (the pixel-bomb guard); any other
  body is ignored and the box takes its own. **The payload shape is
  unverified until W2.**
- **Back to the watch view:** every 30 s, read from the activity log; a camera whose last
  move left it off its watch view for longer than its delay is sent back (actor `motion`).
- **Retention** (`cameras/retention.py`, hourly): events and the camera log by each camera's
  settings, dropped motion's stills after a day (unlinked and deleted in the same pass, both
  capped per pass), and camera stills once their camera's history time is up, unless an
  event holds one or the owner kept it. The freed rows' digests are written to a to-free
  list in `app.settings` in the same transaction, and cleared only once offered to
  `blob_refs`, so a pass that fails in between is retried, never orphaned. **By design, a
  still an old chat's turn still shows is not spared**: once its camera's history time is
  up the card in that chat shows it as gone. (The 📌 Keep and the Kept shelf are how to
  hold one.)
- **Carried from W3a:** a `(created_at, id)` cursor for the activity list (`before_id`), and
  `save_view` with `watch` refused from any chat the owner did not start (only origins
  `pwa` and `panel` may move the watch view: not a task's chat, the Camera alerts chat, or
  one with no origin).
- **API** (owner-only, `api/camera_motion.py`): `GET|PUT /cameras/{id}/motion/settings`,
  `POST|DELETE /cameras/{id}/motion/webhook`, `POST /cameras/{id}/motion/clear-today`,
  `GET|POST /cameras/{id}/zones` (the watch view's, or `?view_id=`),
  `PATCH|DELETE /cameras/{id}/zones/{zone_id}`, `GET /cameras/motion/events` (`camera_id`,
  `outcome`, `before`/`before_id`), `GET /cameras/motion/events/{id}`,
  `GET /cameras/motion/counts?days=` (per day in the owner's zone, by outcome and reason).

Left for later: the frame differencer and a detector (built in W3f), an image on the phone's
notification (the feed carries text
only), the Camera alerts chat's "Woken by" divider and the PWA screens (W3c), mapping the
watch view to the camera's firmware preset, and "ignore things like this" from an event.
Unverified until the cameras arrive: the webhook's wire, whether the camera mutes its alarm
while the motors run, and how the sensitivity numbers feel on a real scene.

### W3c — the camera screens in the PWA ✅

The owner picked mock A, **Camera wall** (`docs/mocks/camera-screens/a-camera-wall.html`;
two cameras, always). Built against W3a's API and a fake one in `npm run dev:mock`:

- A **Cameras** launcher tile beside Cast and Home network, its line how many cameras answer
  and when jerv (or a task) last looked (*2 · jerv 4m ago*); read once per launcher open,
  since each status read logs in to every camera.
- `CamerasScreen.tsx` (rules in `cameras.ts`): **Cameras | Activity** tabs and a refresh-all
  button. The wall is a card per camera: its latest still with an age badge and pan/tilt,
  the name with an online dot, the newest thing done with it, and **Look again**, **Aim**
  and **Cast**. Stills refresh every 15 s while the wall is on screen (not under the Aim
  sheet, not on Activity, not backgrounded). An empty or unreadable list says so and links
  to Settings → Devices → Cameras, which the link opens on Devices.
- **Aim** is a bottom sheet: the still every 3 s while open, Pan and Tilt bars with an amber
  tick where the last move started, a nudge pad with Home in the middle, a 3 / 10 / 25 %
  step, Look again, Cast still, and saved views: tap to go, *+ Save here*, and Edit for
  rename, delete (a second tap) and the watch-view mark. A refused move says why.
- **Cast** reuses the Cast screen's TV list and words: the still goes as `picture_b64` with
  *Porch · 14:32* as its title (the box's *picture* layout), to the TVs that would take it,
  for 15 s, 30 s or 1 min. No backend change.
- **Activity** is the log newest first by day, filterable by camera and by who (jerv / Tasks
  / You); a row shows the look's still, and opens jerv's chat (a task's run is a chat too),
  else the Tasks screen. The owner's own moves open nothing.

- **Motion screens** (`CameraMotion.tsx`, rules in `cameraMotion.ts`), the owner-approved
  `motion-*.html` mocks fitted to the wall: they were drawn over direction B's viewfinder, so
  B's ⋯ menu became a ⋯ on each camera card (Detection settings, Zones, Motion events) and B's
  history drawer became Activity. Each is a page inside the Cameras screen with a back chevron
  (back from Zones returns to Detection when opened from it), over W3b's API:
  - **Detection settings** per camera: on/off, the watch view, the return-to-watch delay
    (1 min / 2 min / 10 min / Never), zones (a count, opening the editor), sensitivity (a slider
    that saves once it settles), what it looks for and who hears (read from the watch zones'
    classes and actions, since those are per zone in the API), quiet hours and what happens in
    them, the repeat limit, the daily wake cap, how long events are kept, keeping dropped
    stills, and the camera's own motion alarm: *Make a token* shows it once with a copy button
    and the header to send, *New token* asks twice, *Clear* drops it. *Turn off and clear
    today's events* is a second tap. Every change saves at once and is put back if refused.
  - **Zone editor** on the watch view's live still: Watch / Ignore, corners (tap the first to
    close) or a dragged box, undo, today's motion as amber dots with a switch, a name and (for
    ignore) everything or some classes, then the zones listed with their rules in a line.
    Drawing is off while the camera points elsewhere, with *Go to Gate to draw*; a camera with
    no watch view is sent to Aim. A watch zone's **rules sheet** opens after it is saved or
    tapped: name, classes, *Only if it stays* (any / 2 s / 5 s / 30 s), Always or set hours,
    and *Then*: wake jerv, tell me straight away, or just log; Delete on a second tap.
  - **Activity** merges motion events with the camera log as a third kind of row (the still
    with its box, *Person · Path & gate*, a violet *woke jerv · told you*, steel *told you* or
    gray *logged* tag), adjacent dropped motion folds into one *N dropped · 11:05 to 14:40* row
    whose sheet says why (an ignore zone by name) with some of them and *Edit zones*, and an
    **Events** chip shows motion alone. A today's-counts strip (motion / dropped / logged /
    woke jerv, per camera with a camera chip) heads it. The two lists page back together, so
    nothing shows out of order.
  - **The event** (what a motion alert opens): the still with the detection box and the zone
    it hit, its class, zone and outcome tags, jerv's take, **Look now** (Aim), **Ask jerv**
    (the Camera alerts chat, when jerv was woken), **Dismiss**, and *Not interesting: ignore
    things like this*: an ignore zone around the box (anything, or only that class), or the
    zone set to just log.
  - **Not watching**: an amber note on a card while detection is on and the camera points off
    its watch view, with when it goes back (*Back to Gate in 1:40*, counted from its last move)
    and **Go back now**.
  - **Notification taps**: `?notify=camera_motion&ref=<event>` (or
    `window.__jbrainNotification(kind, ref)` from a host already showing the app) opens the
    event over the wall, and `camera_alert` with a chat id opens that chat.
- Left out, because the API doesn't do them yet: snoozing an alert for a while, telling jerv
  why something isn't interesting, a zone's on/off switch, moving an existing zone's corners
  (delete and redraw), a camera-wide class filter and per-device who-hears switches (a panel,
  a TV), *Stay 30 min* away from the watch view, an hourly histogram (the counts are per day),
  and Dismiss marking an event seen (it closes the page). The Android owner app doesn't yet
  hand a tapped notification's kind and ref to the page, so a phone tap still opens the app
  where it was; that is an Android change. Not built from mock A: a chat's camera still card
  gaining *Open in Cameras*.

### W3d — live view and casting 🟡

A live RTSP view in the PWA and casting a camera to a TV. The live view in the PWA is built
with the door-talk work, on the same `camaudio` go2rtc restream. Casting is built (owner,
2026-12-22: "a path for cameras to be routed to chromecasts … hey someone's at the front door
and have it automatically cast to a television"; mock `docs/mocks/camera-screens/live-cast.html`,
approved the same day):

- **The relay** (`deploy/cast/live.py`). A TV fetches what it plays and can't send a header,
  and go2rtc is never on the LAN, so the api asks the cast sidecar for a live cast by stream
  name alone (`POST /tvs/<id>/live {"src", "seconds", "title"}`, `src` = `cam_<camera id>`).
  The sidecar offers it under a one-time `/live/<nonce>/stream.m3u8` and relays only
  go2rtc's own HLS leaves for that stream (`api/stream.m3u8?src=`, `api/hls/playlist.m3u8`,
  `api/hls/segment.ts`, plus the fMP4 `init.mp4` / `segment.m4s`) from `CAST_LIVE_UPSTREAM`
  (default `http://127.0.0.1:1984`, go2rtc published to the host's loopback), with go2rtc's
  Basic auth (user `jbrain`, the password from `camaudio.token` in `camaudio_secrets`,
  mounted read-only at `/run/jbrain-camaudio`; no token fails closed). Legacy TS segments,
  which the Default Media Receiver plays without being told the segment format; the TV
  plays it as a `LIVE` stream, CORS open since the receiver fetches HLS from script. The
  nonce lapses with the cast (+60 s), and Stop drops it at once.
- **The gate is the TV gate.** A live cast goes only to a TV that is idle or off, as every
  cast does; the owner chose that a door visit skips a busy TV too (2026-12-22). It is at
  most 2 hours ("until I stop"), bounded in the sidecar (`gate.MAX_LIVE_S`).
- **The service** (`CastService.live`): one `cast_notice` row per live cast (title
  *Porch · live*, the camera's still or a plain card as its picture), so it is on the Cast
  screen's Sent list like any notice, and an in-memory list of what is live now
  (`live_now`, by camera) for the Cameras screen. More time recasts over its own casts
  (`replace` with each TV's cast id) and closes the old record.
- **API** (owner-only, `api/camera_cast.py`): `GET /cameras/live-casts`,
  `POST /cameras/{id}/cast-live {"tv_ids", "seconds"}`,
  `POST /cameras/live-casts/{notice}/extend {"seconds"}`, `POST /cameras/live-casts/{notice}/stop`.
- **The Cameras screen.** Cast opens on **Live** (1 min, 5 min, 15 min, Until I stop) with
  **Still** beside it (the old still cast; Aim's *Cast still* opens on it). A camera live on
  a TV shows **LIVE ON TV** on its picture, *On Living room TV · 3:48 left*, **+5 min** and
  **Stop**.
- **jerv** (`cast_to_tv` v8): `camera` names a camera to show live, always on a cast card
  (*Cast Porch live to Big TV*), even for a TV *This chat* freed for pictures: a live camera
  is more than a picture, and the model naming it may have been steered by a page. The card
  is enacted only for a camera the owner still has, under its current name. `status` and
  `stop` work on it like any notice.
- **The relay is held tight** (from the PR's security review): a playlist or segment must
  name a go2rtc session this nonce's own master playlist handed out (`id` and `n` only), so a
  nonce can't reach another camera's session; at most 3 reads at once per nonce and 8 in all;
  a 30 s socket timeout; go2rtc's `Content-Length` forwarded; the nonce dropped when the cast
  fails or is replaced. A live cast still empty 30 s after its resend is quit, so a dead
  stream doesn't hold the TV for hours.

Needs go2rtc's `hls` module and those five HLS paths allowed in `camaudio` (asked of the
door-talk work, PR 2627, whose go2rtc otherwise serves only `/api`, `/api/streams`, `/api/ws`
and the frame/mp4/mjpeg paths). A live cast that ends any way (its time, Stop, another cast
in its place, or a dead stream given up on) ends its relay too (`Fleet.on_live_end`); the
Cameras screen's list is the api's own and may show one the TV gave up on until its time.

Not yet: a live cast in the camera Activity log (its `kind` CHECK needs a migration; it lands
with W3e, after W3b's migration), and the measured delay on a real TV (go2rtc's HLS is a few
seconds behind by design).

### W3e — a door visit casts itself ✅

A person in the front door camera's watch zone puts that camera live on the TVs the owner
picked in its Detection settings, with no card: the switch is his standing okay. Decided with
the owner (2026-12-22): a busy TV is skipped (the phone still gets the alert), and it comes
off 30 s after the last sighting, never past 3 minutes.

- **The settings** are two more `DetectionSettings` fields, `cast_live` and `cast_tvs` (the
  sidecar's TV ids), so JSON and no column. The PWA's Detection page has "Put it on a TV":
  the switch and a check per TV the finder sees, plus any picked TV it can't see now, so it
  can still be unpicked.
- **What starts one** (`cameras/door_cast.py`): the pipeline hands every verdict to
  `DoorCast.on_hit` (`MotionPipeline(on_hit=…)`, called before the stream's drop limit and
  never allowed to fail the event). A visit starts on a person in a watch zone whose verdict
  alerts (notify or wake), unless quiet hours sent it to jerv (quiet hours set to alert as
  usual cast as usual). A sighting is any verdict naming a person in
  a watch zone, whatever its outcome (held back by the repeat limit, or not stood long
  enough yet), and only keeps one up. A sound event (the door talk's knock or doorbell) is
  never a sighting. It does not touch the phone alert or jerv's wake, and it is not the door
  talk's business: that takeover screen is on the phone or panel and talks through the
  camera, never a TV (agreed with that thread, 2026-12-23).
- **The cast** is `CastService.live`, sender `motion`, 180 s on the chosen TVs, the event's
  still as its poster. It runs in its own task, so a TV slow to wake never holds the
  camera's next trigger. The sidecar's gate skips a busy TV as it does every cast. Every two
  seconds the visit checks that the person is still seen; 30 s without a sighting, it takes
  the cast down. At 3 minutes the sidecar quits it on its own time, even after a restart
  (the visit is in memory). Stopped or given more time from the Cameras screen, or covered
  by jerv's own cast, it is no longer the visit's. Once its cast is over, for any reason,
  the visit stays until the door has been empty 30 s, so a person still standing there
  never brings it straight back after a Stop or the 3 minute cap. A still the frame code
  can't read casts the plain card instead.
- **Activity.** Every live cast (by hand, by jerv, or by this switch) writes a `cast` row in
  the camera's Activity: the TVs it went up on, for how long, and the ones that didn't take
  it, with the reason (`CastService._log_live`). More time from the Cameras screen is the
  owner's row, even on the door's cast. The door's visit adds a row when it comes off,
  saying after how long and why. The `door_cast` migration lets `cast_notice.sender` say `motion`
  and `camera_activity.kind` say `cast`. A jerv cast's row doesn't link its chat yet:
  `casttools` doesn't pass one.
- **Known limits.** Only the verdict's own detection counts as a sighting: a car alerting
  in one zone while a person stands in a log-only zone doesn't keep the cast up. The box
  sees a person only when the frame differencer triggers, so
  someone standing very still for 30 s can see the TV go off. The TV gets the camera's
  sound too: a TV near the door while jerv talks through the camera could echo into its
  mic.

### W3f — the box's own motion: the stream read, frame differencing and a CPU detector ✅

The camera's webhook was the only trigger, and with no detector every trigger was plain
"motion". Now the box watches each armed camera itself (owner, 2026-12-22: "what is the small
thing that is actually running and watching these video? Does it cost video ram?" — no: CPU
only, measured below).

- **The stream, through the relay** (`cameras/watcher.py`). A camera is read while it could
  alert: detection on, a watch view, and a watch zone on it (re-read every 30 s). The api
  asks `camaudio` for the camera's `ch1` substream as a second go2rtc stream,
  `cam_<id>_sub` (`CameraAudio.video_url`, `rtsp_url(..., "ch1")`), and reads go2rtc's RTSP
  restream (`?video`) with **ffmpeg**, already in the api image and already how the
  microphones are read: `-vf fps=3,scale=640:360`, raw RGB up a pipe. So the api never
  connects to a camera for video and go2rtc holds the one camera session. Chosen over PyAV
  (not a dependency, and its decode would run inside the api's own process and GIL) and over
  a new sidecar (the api already sits on the `cameras` network, and the pipeline it feeds is
  the api's). A stream that ends is read again after 5 s; one that gave no frames is put to
  go2rtc again and backs off to 2 minutes; 20 s without a frame is a stall.
- **Frame differencing** (`cameras/framediff.py`, numpy and Pillow, no OpenCV in the api):
  a 320 x 180 grey copy, a running-average background (slower where something moves), a
  pixel threshold from the camera's sensitivity (45 grey levels at 0, 15 at 100), 10 px cells
  counted busy at 20 % changed, neighbouring cells joined (one idle cell bridged) into
  regions, the smallest region 4 cells at sensitivity 0 and 1 at 100. Ignore zones that drop
  everything are a pixel mask. A change over 45 % of the unmasked picture (a turn, the lights, the IR
  switch) resets the background instead of alerting. Regions are percent of the picture.
- **When it moved, the pipeline runs** (source `stream`), at most every 2 s per camera and
  never while that camera's last run is still going, with the frame as a JPEG (it becomes the
  event's still) and the regions. A stream drop is recorded once per reason per camera per
  5 minutes (`STREAM_DROP_EVERY_S`), so a tree in the wind is not an event every 2 s; the
  webhook's are all recorded as before.
- **The detector** (`deploy/rapidocr/objects.py`, `POST /detect/objects` on the `rapidocr`
  sidecar, which already pins onnxruntime and OpenCV): **YOLOX-nano** (Megvii, Apache-2.0;
  not Ultralytics, AGPL, or YOLOv9, GPL), 416 px input, COCO folded to person (person),
  vehicle (bicycle, car, motorcycle, bus, truck, boat) and animal (bird to giraffe). One CPU
  thread, the CPU execution provider only. Its 3.6 MB of weights are baked into the rapidocr
  image by URL and sha256 (`ADD --checksum`, the YuNet and Depth Anything pattern), so Ops →
  Update installs it with no terminal, and the build runs it on the committed public-domain
  test picture and fails if it finds no person. CI builds the image on every PR that touches
  it. The api's client (`cameras/objects.py`) sends only frames that moved, cropped to the
  square around the motion (at least half the picture's height), and keeps only objects that
  touch a motion region, so a parked car never alerts. COCO has no package: "package" stays a
  jerv look.
- **The camera's `detector` setting** (in `DetectionSettings`, no migration), on by default.
  With it off, or with the sidecar unreachable (asked again after a minute), motion counts as
  plain "motion" as before. With it on, a zone that lists "motion" still hears the regions.
  `GET|PUT …/motion/settings` answer `detector_ready` (true, false, or null before the
  first call) for the settings screen, whose *Object model* switch (W3g) sets it.
- **The webhook stays** an optional trigger; with the detector on, its still is checked by the
  model too (the whole picture, since it has no regions).

**Measured in container** (this build's CI-like container: 4 vCPU, no GPU and no `/dev/dri`;
2 cameras, each a 640 x 360 20 fps H.264 sample of a figure walking across a yard, pushed over
RTSP to the watcher's ffmpeg, the real sidecar over HTTP, 120 s, a figure in frame about two
thirds of the time):

| | CPU, % of one core | Memory |
|---|---|---|
| each ffmpeg reader | 1.6 % | 63 MiB RSS (26 MiB its own) |
| the api's share (differencing, JPEG, the pipeline with fake camera and stores) | 6.5 % | +28 MiB RSS |
| the rapidocr sidecar (YOLOX-nano) | 3.5 % | 72 MiB idle, 119 MiB with the net loaded |
| a detector call | 30 ms median, 42 ms p95 in the sidecar; 61 ms round trip | 106 calls in 120 s |

GPU and VRAM: zero. onnxruntime runs `CPUExecutionProvider` only, and neither the api nor
rapidocr maps a GPU device. A still scene costs only the two ffmpeg decodes and the
differencing; the detector runs only on motion.

Unverified until the cameras arrive (W2): that Thingino serves `ch1` at 640 x 360 (another
size is scaled to it, so a non-16:9 substream would be stretched), go2rtc's `?video` filter on
its RTSP server, how the sensitivity numbers feel on a real scene by day and by IR at night,
and the measured cost at the camera's real frame rate.


### W3g — reviewing motion, packages at the door, and the object model's switch ✅

Three asks from the owner (2026-12-23): a task that "would review all motion in the last
hour, and verify there is nothing that needs my attention"; "someone coming up to the door
and dropping off boxes but not knocking"; and the W3f follow-up, a switch for the detector.

- **`camera_events`** (`agent/cameraeventtools.py`, a `.tool` sidecar, `web`-class). Lists
  the motion events of a window (one camera or all; `minutes`, default 60, or `since` /
  `until`; an outcome filter: any, alerts, not_dropped, dropped, logged, notify, wake) with
  each one's time in the owner's zone, zone, classes, outcome, drop reason and jerv's line,
  fenced as camera data. `show` attaches up to 4 chosen events' stills as images. A camera
  switched off in the chat (`ChatCameraGate`) is left out, or carded when named. jerv-only, in
  `NEVER_CREW_TOOLS` and the owner reads like `camera_look`, in the *Cameras* task tool
  group, and **not** in `CAMERA_ALERT_TOOLS`: a woken jerv judges one event and never reads
  the history.
- **A task stays quiet** (`tasks/runner.py` `quiet_answer`). Opt-in: only a task whose own
  prompt contains the word `QUIET` (in capitals) has its answer read for it. The answer is
  read after the turn's last tool call (the last tool step's `text_offset`), so a "Let me
  check…" preamble doesn't hide it. One whose first word is `QUIET`, in capitals, sends no
  notification or push; the run and its answer are kept in the task's history as always.
  `TELL:` is the other way to start: the rest of the answer is told, without the word, with
  links removed (`camera_alerts.without_links`) and capped at 200 characters. Any other
  answer, and every task that doesn't name `QUIET`, notifies as before. The review is a
  second layer over the live alerts and can be talked into staying quiet by what it reads.
- **Packages at the door** (`cameras/packages.py`, `cameras/package_store.py`, the
  `camera_packages` migration, table `app.camera_packages`, owner-only RLS with jmolt denied).
  Per camera, off by default, a `PackageRule` in `DetectionSettings.packages`: on, the door
  view (the watch view, or a saved view a pan/tilt camera turns to), the door area (all
  watch zones, one zone of the door view, or the whole picture), *gone after* (no person for
  15 s to 15 min, `PackageRule.gone_after_s` 15-900, default 60 s; the PWA offers 30 s to
  5 min), *still there after* (never, or 2, 4 or 8 h) and *tell me when it's taken*.
  - The before still comes only from the box's own stream read (the watcher, through the
    camaudio relay). A box without the relay, with only the camera's webhook as a trigger,
    skips every visit as `no_before_still`; the settings answer `stream_ready` and the PWA
    says so. The rule alone arms the watcher and the detector, so a door area of the whole
    picture works with no watch zone drawn.
  - The watcher keeps the last 6 calm frames per camera (one every 5 s, only when the
    differencer is settled and saw nothing). A person the detector finds at the door view,
    feet in or within 10 % of the door area and not in an ignore-everything zone, opens or
    extends a *visit*, keeping the newest calm frame from 1 s to 30 min before as the before
    still (none if the camera moved within 8 s of it, or the frame is from before the
    camera's previous visit ended). A camera parked on a door view that
    is not its watch view has no zones to alert there; the detector still looks so a person
    counts toward the visit.
  - Every 5 s, an open visit whose person has been gone for *gone after* is checked: the
    camera must be at the door view and not moving. One turned away (`off_door_view`) or
    swinging (`camera_moving`) is asked again each tick until 30 min from the visit's start,
    then **skipped** with that reason; `no_door_view` and `unreachable` skip at once, and a
    visit with no before still is skipped `no_before_still`. While a visit is open at a door
    view that is not the watch view, the way back to the watch view waits. A fresh still is
    taken, and if a person is still in it the visit goes on. The after still is
    compared with the before by frame difference over the door area (brightness shift
    removed by the whole picture's median): under 0.5 % changed is *nothing left*, and over
    45 % (a light, the IR switch) still goes to jerv, flagged `scene_changed`. A visit still
    open after 30 min is skipped as `person_stayed`.
  - Something new is a *pending* row; the alert runner (`agent/camera_alerts.py`) claims it
    like a motion wake, fenced, with the before and after stills attached and the same closed
    `CAMERA_ALERT_TOOLS`. jerv answers `PACKAGE` or `NONE`; only `PACKAGE` sends the one line
    **"Package left at Front door"** (kind `camera_package`, a tap opens the visit page with
    the after still, the new area boxed, and the before still). A pending check unclaimed in
    3 h (`package_store.CHECK_EXPIRES_S`) is failed and told as the box's own **"Something
    was left at Front door, not checked"**, with no model text; a running one whose turn is
    lost is failed and never told.
  - Follow-ups for a day, one look every 10 min, over the new thing's box: the door like the
    after still is *still there* (the *still there after* line once, when due); like the
    before still, *taken* (told only with the switch on); like neither, nothing is said.
  - The stills of open and recent visits are spared by camera retention; closed visits
    older than the retention window are deleted with their events.
  - `GET /cameras/motion/packages` and `…/packages/{id}` (owner only) serve the rows; a
    settings save checks the door view and zone belong to the camera.
- **The PWA** (`CameraMotion.tsx`, the detection page): *What sees it* with the *Object
  model* switch and its state (`detector_ready`), and *Packages at the door* with the switch,
  the pick-one rows (`PickOne`) and the taken switch; the package visit page a tap opens.

Unverified until the cameras arrive (W2): the 0.5 % and 45 % thresholds on a real porch by
day and by IR, whether YOLOX-nano finds a courier at the door's distance, how exactly a
pan/tilt camera returns to a saved door view (the before and after must line up), and the
before still's timing at the real frame rate. The phone notification carries no image: the
still is one tap away. **Follow-up:** the PWA has no list of package visits, so a visit that
was skipped or found nothing is seen only through the API.

### W3h — follow and go home, and the zone editor's sounds ✅

The owner, 2026-12-23: "since it's a PTZ, could we have a default position that it's looking
at, and then when it has motion it follows it? ... as the Amazon guy goes to deliver, it tracks
it to the front door. And then after it times out or whatever it goes back to the home
position."

- **The setting** is `DetectionSettings.follow`, a `FollowRule` (JSON, no column), off by
  default: the classes to follow (person, vehicle, animal; person by default), the mode
  (`smooth` or `views`), `max_follow_s` (90, at most 180, the Detection page's longest pick), `return_after_s` (10 s out of sight), and the
  motor numbers, all guesses until W2: `move_every_s` (2 s), `settle_s` (1.5 s),
  `slow_move_s` (4 s), `dead_zone_pct` (15 % of the picture each way from the middle) and the
  share of each axis's travel one picture spans (`fov_pan_pct` 25, `fov_tilt_pct` 30).
- **Starting** (`cameras/follow.py`, `CameraFollow.spotted`): the pipeline hands each
  detection it makes at the watch view (also on a camera with no watch zone: the rule alone
  arms the watcher and the detector, as the package rule does) to the follow, and a followed
  class there starts one. Not while one runs, and not for 30 s after one ended (a full
  `max_follow_s` after one that timed out, so someone standing at the door isn't followed
  over and over).
- **Tracking** (`Tracker`, pure): the box nearest where the last one was (else the biggest),
  its centre's offset from the middle. *Smooth* is a `goto` (`aim.py`, so the percent mapping
  and the clamp are the shared ones) by 80 % of the offset times the field of view, each axis
  only past the dead zone. *Views* jumps to the saved view nearest where the box would be
  centred, only if it is 5 % of travel nearer than the view the camera sits at. A move waits
  `move_every_s` since the last.
- **Its own movement is not motion.** While a camera follows, and for `settle_s` after each of
  its moves (the way home too), the watcher hands its frames to the follow instead of the
  differencer, resets the background and keeps no calm frame. The follow reads the newest
  frame once the settle is over, or a still when the stream has none. The pipeline treats a
  following camera as off its watch view, so the zones are paused and a webhook trigger drops
  as `off_watch_view` (or `camera_moving` just after a turn), but not for what the
  microphone heard (`heard`): a knock or the doorbell during a follow skips both and still
  goes through the zones. A watch zone's `min_dwell_s` is not met while it follows (the
  pipeline never sees the person again until the camera is home), a trade-off the runbook
  states. The box's way back
  (`return_to_watch`) leaves a following camera alone.
- **The package watch while it follows**: each look's detections also go to
  `PackageWatch.looked` (the same door-view check, door area and `sighted` the pipeline's
  `_door_seen` uses), since the pipeline doesn't run while a camera follows: a driver first
  seen out by the street and followed to the door view still opens a visit.
- **Yielding**: the PWA's move route and `camera_move` call `yield_now` as their move goes out,
  through `aim(on_send=…)`, so only once `aim` has found the request good (the tool through
  `build_camera_handlers(on_aim=…)`); it ends the follow at once with no way back. The
  activity log is read before every follow move and before the way back as a backstop (a
  move by anyone but `follow` or `motion` since it began ends it the same way). It starts
  only from the watch view: the follow reads the position first and rests if it is elsewhere.
- **Failing safe**: a follow that raises anything but a cancel (the yield), a `CameraError`
  included, rests and tries once, on a
  fresh connection, to put the camera on its watch view (logged as `follow` `return`); the
  box's `return_to_watch` sends home at once, whatever `return_after_s` says, a camera whose
  last move (ok or not) was the follow's and not at the watch view. `CameraFollow.stop()` at shutdown
  ends each follow and sends its camera home within `STOP_HOME_S` (5 s).
- **Going back**: lost for `return_after_s`, or `max_follow_s` up: to the watch view, or, with
  a package visit open (`PackageWatch.open_view`), to that visit's door view, where
  `return_to_watch` already waits while the visit is open there. `PackageWatch._last_move`
  skips the follow's round trip (`follow_start`, `follow`, `return`), paging the log past a
  long one, since a follow starts at
  the watch view, keeps no calm frame and lands back where it began, so a visit opening right
  after still gets the before still from before the follow; a follow ended at a door view
  (`door`) counts as a real move.
- **A slow camera**: `ThinginoCamera.last_move_s` times each move from its command to
  `settle()` seeing the motors stop. Two smooth moves in a row slower than `slow_move_s` switch
  that camera to views for the rest of the box's run; the settings answer's `follow` (`following`,
  `mode`, `note`) says so, and the Detection page shows it.
- **The log**: the `camera_follow` migration lets `camera_activity.actor` say `follow`; the
  start is a `move` row `follow_start` (no motion), each turn `follow`, the way back `return`
  or `door`, with why in `detail`. Activity shows them as the owner's (*Started following with
  Porch*, *Followed with Porch to pan 57 · tilt 50*, the way back as a move to the view).
- **The PWA**: the Detection page's *Follow* section (the switch with a line saying what it
  does or why not, then *Follow* chips, *How it moves*, *Follow for at most*, *Back home*, *Turn
  at most once every*, each a `PickOne` bar). The zone rules sheet offers *Knock*, *Doorbell*
  and *Speech* on a watch zone only (an ignore zone refuses a sound), says a sound alerts at once,
  and has *Answer at the door* (`WatchRule.answer`), whose line says it does nothing while the
  camera's door is set to just alert.

Unverified until the cameras arrive (W2): the Pan v3's real step speed (known only
second-hand, about 350 ms a step), so the pace, the settle and the slow limit; the field of
view numbers, so whether a smooth move centres or over- or undershoots; which way is up
(`PAN_RIGHT`, `TILT_UP`); and whether YOLOX-nano keeps a courier at the door's distance from
frame to frame. **Not done:** a move already on its way when the owner aims the camera still
lands (the yield stops the next one), the follow does not open or extend a package visit
while it is away from the door view, and following state is in memory (a restart mid-follow
leaves the camera where it was until the box's way back brings it home).
