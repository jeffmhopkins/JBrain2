# Settings sweep mocks

The owner's settings redesign, iterated with them on the Claude canvas *Settings redesign
mock* on 2026-12-24 and approved the same day ("Perfect! Let's go ahead and build it").
The `.dc.html` files are its artboards, kept here as the record.

- **`Main.dc.html`** — the binding spec. The launcher gets two tiles, **Server settings**
  and **Device settings**, each opening one screen of one-line rows in the style of a
  chat's Settings tab (`agent/SettingRow.tsx`). A category opens in place to its
  settings; a setting opens in place to its controls and a one-line hint. Nothing pushes
  a page. The mock shows a privacy warning on the closed line while its risky choice is
  on; the build dropped that (below). The
  *Changes* switch marks each line kept, shortened, merged, moved, new or proposed for
  removal.
- **`Changes.dc.html`** — the list of what moves where and what is cut.

How it got here: the first version had ten category pages (rejected: "the expansion
should all stay in that same screen"), then three tiles Server / Services / Device, then
devices took everything you plug in or carry (radios, panels, phones, the watch, cameras,
PCs, trackers), and finally Service settings was dropped: a service's own settings live
on its launcher screen, and the assistant's (voice, search, connections) went to Server.
The build plan, shipped, is `../../archive/SETTINGS_SWEEP_PLAN.md`.

The mock's one Off / Show / Show and speak wall pick was dropped in the build: read-aloud
also gates the play button on chat answers, so it stays its own On / Off line beside a wall
Off / Show line.

After the owner saw the build (2026-12-24), it parts further from the mock: amber is only
for something wrong now, and a caution about a chosen setting (the wall's no login, plans
auto-approved, the calendar feed, JControl *Always allow*, a live debug key) is plain hint
text inside its opened line, never on a closed row ("remove the yellow text if not a real
issue"). *Voice & wall display* is two categories, **Voice** and **Wall display**; *Background
work* is gone, its GrowBot line under **Engine & models**; and Device settings has no "This
phone" heading over its lone "This phone" category. `../../reference/DESIGN.md` "Server
settings and Device settings" is the current spec.
