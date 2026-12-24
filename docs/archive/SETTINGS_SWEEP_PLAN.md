# Settings sweep — Server settings and Device settings

> **Status:** Shipped 2026-12 · no migrations · **Waves:** W1✅ W2✅ W3✅

The owner's 2026-12-24 redesign (binding mock `../mocks/settings-sweep/Main.dc.html`,
DESIGN.md "Server settings and Device settings"). The ten-tile Settings screen and its
full-width cards go. The launcher gets two tiles, each opening one screen of grouped
one-line rows like a chat's Settings tab: a category opens in place to its settings, a
setting opens in place to its controls and one short hint. Settings are sorted by where
they take effect: the box itself (**Server settings**) or a physical thing you hold, plug
in or pair (**Device settings**: this phone, other phones and the watch, cameras, desk
panels, radios, GrowBots, PCs, location trackers). There is no Service settings screen:
a service's own settings stay on its launcher screen (Minecraft, jmolt, Location sharing,
Images & music), and the assistant's (voice, search, connections) are Server settings.
The everyday launcher screens stay for using things (Radio, Cameras, jpanel, GrowBot,
Location); setting up and pairing moves here, and each setting is removed from wherever
it used to be (owner: "make sure we remove them from anywhere they're not supposed to
be").

## §1 The pattern

- `components/SettingsList.tsx`: a category row (title, value, chevron; opens in place,
  one category open at a time) and a setting line (title, value, a warning line shown
  while something is wrong now, opening in place to its controls and hint). Both reuse
  the `cp-*` look of `agent/SettingRow.tsx` so the two read as one system.
- Long card paragraphs become one or two lines inside the opened row. What a setting
  does and what to watch for stay; how it works goes.
- Amber is only for something wrong now (a panel not reporting, a phone waiting to be
  let in). A standing caution about a chosen setting (wall display, auto-approve plans,
  calendar feed, JControl *Always allow*, a live debug key) is plain hint text inside the
  opened line, never on a closed row (owner, 2026-12-24: "remove the yellow text if not a
  real issue"). The first build showed them amber on the closed rows.

## §2 Waves

- **W1 ✅ — the two screens, from what Settings has today.** The list components; the two
  launcher tiles replacing *Settings*, with every deep link (`devices` from a
  notification, the Access page) pointed at its new home; Server settings (Updates →
  Weekly security refresh, Background work → GrowBot priority, the assistant: Voice &
  wall display, Assistant, Web search, Connections; Network; Access) and Device settings
  (This phone: appearance, location tag, time zone line, storage, notifications, signed
  in and build; Phones & watch; Cameras setup; Radios and callsign; PCs, the pairing half
  of the JControl card). The two wall-display switches become two one-line picks, *Read
  answers aloud* and *Show chats on the wall* (the mock's merged pick was dropped:
  read-aloud also gates chat playback, so each flag keeps its own line). Image analysis becomes *Reading pictures* under
  Assistant. The old SettingsScreen tile grid and its category pages are deleted.
- **W2 ✅ — bring in what lives elsewhere, and remove it there.** Ops → Updates' three Auto
  switches (Update now stays in Ops); Engine & models (engine, thinking and replay, free
  memory, auto-restore, from Ops → Engine and Models, plus the compaction thresholds
  from a chat's Context sheet); ad blocking from Home network (per-site rules stay);
  Desk panels (the shared audio and screen settings, and each panel's clock, chime,
  replies, notices and alarms, from jpanel); each camera's alert basics (zones stay on
  its motion page); GrowBots (rider, calibration); Location trackers (rename, remove);
  This phone gains launcher hidden tiles, map style and read-aloud autoplay. From the
  owner's look at W1 on the box: Voice & wall display splits into **Voice** and **Wall
  display**; GrowBot goes first moves into Engine & models and Background work goes; the
  lone "This phone" heading goes; App build, Cameras' count and the pronunciation-engine
  line read true.
- **W3 ✅ — the owner's decisions** (§3). The owner approved the three cuts, each deleted
  whole, not just hidden: the Browser agent's Fast / Classic choice went with the B1 loop
  itself (the fast loop is the only one; `browse_loop` and the debug route's `loop` are gone),
  Gmail's refresh-token paste field went with the `refresh_token` field of
  `PUT /api/settings/gmail` (Connect is the only way a token is stored), and Image analysis's
  text-only mode went with `image_analysis_mode` (every picture is transcribed and described).
  A value a box saved before is left in `app.settings`, unread; no migration. The new rows
  were deferred (§3).

## §3 Decisions

- **Cuts — approved and shipped in W3:** the Browser agent Fast/Classic choice, the Gmail
  refresh-token field, and Image analysis's text-only mode.
- **New rows — deferred by the owner** (carried in `../ROADMAP.md` so they are not lost): the
  settings the box has with no control anywhere — wiki build and lint daily budgets and kill
  switches, coder sessions at once, and model routing (`llm_task_overrides`). The mock shows
  them tagged *New* (*Daily limits*, *Which model does what*).
