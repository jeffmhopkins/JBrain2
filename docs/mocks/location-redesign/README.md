# Location screens: three directions

> **Status:** Chosen: C (owner, 2026-12-22) · **Last verified:** 2026-12-27

The GUI half of the location rework (the back end half is "Track location from the Android app"). Each
page shows a Pixel 10 Pro (412 × 915) in dark and light, and every control works: tabs and pick-one bars
switch, the sharing chip opens its sheet, visits frame the map, the map drags. The mock clock is Tue 7:46 PM.

All three:
- **No translucent panels on the map.** Only small solid round buttons (layers, center on me) touch it.
- **Sharing / Paused / Off** in one tap, as agreed with the back end: one owner-level state that every app
  phone obeys (`GET/PUT /api/locations/sharing`). Paused takes an end time and turns itself back on.
  Paused and Off stop the phone recording.
- **This phone** card from the app's own report (background permission, precise, battery saver, queued
  fixes). No more "Pair a phone": the app pairs in Settings → Devices. Old trackers fold into one row.
- **Stops and trips** from `GET /api/locations/visits` (worked out from fixes, named by saved place, else
  street address), so the timeline is never empty just because no geofence was crossed.
- **Live, Trail and Heat** stay, on the box's own tile service. Map style (match the app / dark / light)
  and saved places move into the layers sheet.
- The standard pick-one bar from "Make pick-one controls match", outline icons, no emoji, quiet buttons.

## Pages
- `a-map-tray.html` — **A · Map with a tray**: one screen, the map edge to edge, every control in a solid
  tray at the bottom; pull it up for the day's stops.
- `b-three-tabs.html` — **B · Now / Timeline / Map**: three tabs, each with one job; Now holds the
  sharing switch and this phone; the map is a plain card with controls under it.
- `c-day-replay.html` — **C · Day replay**: Day / Week / Month; map on top, a slider across the day's
  place band moves a dot along the trail, stops underneath. Week and Month show heat plus where the time
  went, replacing the "Your week in places" card. As built, a grabber under the map folds the
  stops and slider away (tap, or swipe down) so the map fills the screen; tap or swipe up brings
  them back (owner, 2026-12-27).

## Files
- `node render.js <this folder> <name>…` renders a 2× picture of a page.
- `tiles-dark.jpg`, `tiles-light.jpg` — a stand-in for the box's tile proxy: OpenStreetMap tiles of a
  generic downtown, toned to look like the dark and light basemaps. The place names are made up.
- `tokens.css` — the app's tokens, copied verbatim; `loc.css`, `loc.js` — shared mock code.
