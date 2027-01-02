# Widgets: saved fetch-and-draw jobs, refresh with one tap, and watches that wake only on change

> **Status:** In progress · **Last verified:** 2027-01-02 · **Waves:** W0✅ W1✅ W2✅ W3✅ W4◻️ W5✅ W6✅

On 2026-12-26 the owner had Dave (jerv, the agent behind the Research tab) watch the airspace around SLC-4E
before a Falcon 9 launch: two tail numbers, a radius sweep on the free adsb.lol feed, and a map
card (coastline, aircraft pointed along their track, the four closest with photos and a risk
line) kept current every few minutes. It worked, and it was slow: each refresh was about 26
tool steps, and a 15-minute reminder turn redid all of them. The owner then asked for "a way
for a dynamic page to be written or hosted and screenshots recaptured at will", for a single
"recapture" command, and for scripts that "wake himself if a plane is too close", with one
condition: **generic building blocks, not dedicated tools**.

This plan answers with one object, the **widget** (the owner's word for it, 2026-12-26: "so a
recipe is essentially a widget ... let's go widget"), and two ways to run it besides asking
Dave: a tap on its card, and a schedule (a **watch**). The owner chose to plan all three together on
2026-12-26. Three brainstorm agents (codebase, prior art, red team) reviewed the first idea list
and converged on this shape; their findings are folded in below. Paths are relative to `docs/`.

## 1. Why each refresh took 26 steps

Read from the chat's `agent_turns` on the box:

- **The sandbox can't fetch.** `run_python` runs in `pysandbox`, which has no network by design
  (`deploy/pysandbox/`, `agent/pythontools.py`): owner files can be loaded into it, and a
  sandbox that can't reach out can't leak them. So Dave fetched the JSON with `web_fetch`, read
  it, and retyped the numbers into Python.
- **A card is a picture.** `canvas` renders HTML to a PNG in the network-blocked `htmlrender`
  sidecar (`agent/drawtools.py`). The scene is retained and editable by id, but nothing
  re-runs the code that produced its HTML, so every refresh rebuilt the page by hand, then
  nudged labels (31 `canvas` calls in that chat).
- **Every check is a full turn.** `reminder` repeats no faster than every 15 minutes, at most
  24 times, and each occurrence pings the phone and starts a whole LLM turn
  (`agent/remindertools.py`, `agent/reminder_turns.py`), even when nothing changed. The
  future-tasks owner rule is the opposite: no "bajillion things always requesting turns".

## 2. The concept

A **widget** is a saved, per-chat job with three parts:

1. **Sources.** A short list of literal GET URLs, fixed when the widget is saved (the one
   exception, an owner control filling a declared slot, is section 5b).
2. **Code.** A Python snippet that reads the fetched bodies (and, if it wants, the chat's pad)
   and prints one result: values, optional HTML for a card, and an optional alert signal.
3. **View** (optional). The result's HTML, drawn by `htmlrender` as the widget's card. W1
   renders it straight to a chat image (the `canvas` page path's renderer and scale, no
   scene). W2 kept that: the card is a `widget_card` view that shows the widget's newest
   picture by id and swaps it in place, so no `canvas` scene binding was needed (section 5).

Three things run a widget, and **none of them is an LLM turn**:

- **Dave**, with one tool call (`widget run`), which replaces the 26 steps.
- **The owner**, with the card's Refresh button.
- **A schedule**: a **watch** runs the widget every 1 to 60 minutes until it expires. The box,
  not the script, decides whether a result is worth a phone push, or worth waking Dave.

Dave writes widgets; nothing about them is flight-specific. The same object covers "a card of
the tide table that refreshes", "tell me when this product is back in stock", "wake me if the
creek gauge passes 6 ft", or "redraw the launch countdown every minute". With widgets, the
dedicated `flight_track` tool (PR 2931, not merged yet) becomes optional: Dave can script the free ADS-B feed
himself.

### What a widget is not

- **Not a network for the sandbox.** The api fetches; the sandbox stays offline (section 4).
- **Not a live web page.** A widget's card is a PNG re-rendered when the data changes. A page
  that redraws itself in the PWA (idea 4 in the thread) is deferred; if it is ever built, the
  page asks the box to run a named widget over `postMessage` and never fetches anything itself
  (the MCP Apps pattern).
- **Not a new store.** State between runs lives in the chat's pad (`run_python` with
  `pad: true` already loads and saves it) and in the watch's last-result row.
- **Not a fourth scheduler.** A watch is a `chat_reminders` row of a new kind, beside
  `reminder` and `task`.

## 3. Data model sketch

`chat_widgets` (new table, RLS like `chat_reminders`, domain stamped from the chat):

| column | notes |
|---|---|
| `id`, `session_id`, `domain`, `created_at`, `updated_at` | session-scoped, firewalled by domain like the chat's artifacts |
| `name` | short, unique in the chat (`airspace-sweep`) |
| `sources` | JSON list of `{name, url}`; at most 6; literal, `https://` only, public hosts only |
| `code` | the Python snippet, at most 20 kB |
| `pad` | bool: whether a run loads and saves the chat's pad |
| `width`, `theme` | the card's CSS width (default 720) and page ground (default dark) |
| `alert_template` | nullable: the box's words for an alert, with `{field}` slots (section 6); stored by W1, read from W3 |
| `approved_at`, `approved_by` | set when the owner's own turn saved it (`owner_turn`) or the owner tapped Allow (`owner_card`); a run refuses until then |
| `proposed_sources`, `proposed_code`, `proposed_at` | an open ask: new sources for an approved widget wait here while the approved ones keep running (a never-approved widget's ask is its own `sources`) |
| `last_run_at`, `last_ok_at`, `last_error`, `last_result`, `last_image_id` | the newest run, shown on the card and in Tasks; a failure keeps the last good result and picture |

As built in W1 (migration `0389_chat_widgets`): the RLS policy is `chat_reminders`'s
(`has_domain_scope` on the stamped domain), the name is unique per chat, and a CHECK holds the
code to 20 kB and the sources to 6. A widget has no `scene_id` (see "View" above).

W2's migration adds `controls` (the declared inputs and buttons, at most 12, approved with the
sources), `proposed_controls` and `proposed_pad` (beside `proposed_sources` while an ask is open:
turning the pad on asks too, since a pad run reads the chat's files), `control_values`
(only what the owner set on the card; a default is never copied in, so a later save that moves
a default moves it for every input he never touched) and `last_html_sha` (the hash of the last
drawn HTML with its width and theme, so an unchanged run reuses `last_image_id`).

After the first real use (2026-12-27, its own migration): `files` (the chat's own attachments
every run reads, at most 5 and 2 MB in all, each `{name, attachment_id, filename, size}`) and
`proposed_files` (beside `proposed_sources` while an ask is open: naming files asks like turning
the pad on, and they are in the digest by name and attachment, only when there are some, so an
older card still answers). A new table, `chat_widget_answers` (RLS `has_domain_scope` on the
chat's stamped domain, cascading with the chat), keeps each Allow or Don't on an ask card until
Dave's next turn is told (`told_at`); it is a table, not a column, because a declined new widget
is deleted.

A watch is a `chat_reminders` row with `kind = 'watch'`: `widget_id`, `every_seconds` (floor
60), `expires_at`, and the alert state (`alert_state`, `alert_since`, `last_push_at`,
`last_wake_at`, pushes and wakes today, failures in a row). Each run writes a line to the run
log (`agent/runlog.py`) so a quiet watch is still auditable. That needs a new run kind: the
`runs` CHECK allows only today's kinds, and kind `agent` requires a `prompt_version` a run with
no LLM doesn't have, so W3 adds kind `widget` in its migration. (Moved from W1: a W1 run is a
tool call inside a turn, which the turn's run log already records, so the new kind is first
needed by the watch lane.)

As built in W3 (its migration, `widget_watches`): the watch columns are `widget_id` (cascades
from the widget), `every_seconds` (60 to 3600), `expires_at`, `paused_at`, `push_when` and
`wake_when` (Dave's receipt lines, 160 characters, never sent anywhere), `alert_state` (per key:
the level it last fired at, the hold count and level, clear runs, since, last fire, times
cleared), `alert_day` with `pushes_today` and `wakes_today`, `failures_in_row`,
`last_watch_run_at` and `dead_told_at`. `fire_at` is the next run. CHECKs hold a watch row to its
widget, cadence and end and keep `widget_id` off every other kind, and a partial unique index
holds a widget to one open watch. An ask is the row with `proposed_at` set and `approved_at`
null, as a future task's. On `chat_widgets`: `proposed_alert_template` (the alert words wait with
an open ask, and are in the digest), `alert_hold` (1 to 3), `viewed_at` and `pending_html`. A
watch run's line in the run log is kind `widget`, `pipeline` `widget:<name>`, written closed.

### The script's contract

A run hands the sandbox `artifacts/<name>` (the fetched bodies) and `artifacts/meta.json`
(each source's literal and final URL, status, content type, size and `fetched_at`), through
`PySandboxClient.run`'s existing `artifacts=` input, so the sidecar needed no change; and the
pad if asked. The last line printed is one JSON object, or, since the sandbox cuts stdout at
10,000 characters and a map's SVG is longer, the same object written to `widget.json` in the
working folder (never saved into the pad):

```json
{"html": "<svg>…</svg>", "values": {"closest": "N100DZ", "dist_nm": 12.0},
 "as_of": "2026-12-26T20:23:10Z",
 "alert": {"level": "wake", "key": "N100DZ", "fields": {"tail": "N100DZ", "dist_nm": 4.1}}}
```

`html` is drawn as the card's picture. `as_of` is the data's own time (from the feed), never the
render time; without it the card shows the oldest `fetched_at`. From W2 a run also gets
`artifacts/controls.json`, `{"inputs": {...}, "action": "zoom-in"}` (the owner's current values
and the pressed button, or `null`), and the stored result keeps `fetched_at` and `action`. A widget
with `files` also gets each one as `artifacts/<name>` (`att-<id8>-<stem>.<ext>` by default, the
names `run_python`'s `artifacts` uses; the sidecar takes flat names only, so not a `files/`
folder), read again under the chat's own attachment context on every run; a file deleted since
the save fails the run with *its file tle.txt (iss tle.txt) is no longer in this chat*. `alert.level` is `none`,
`push` or `wake`; `key` names the thing that crossed (one plane, one product), so two planes
crossing are two alerts and one plane staying close is one.

## 4. Security: nothing a widget computes ever reaches a URL

`web_fetch` is a deliberate exception to invariant 9 (`reference/ASSISTANT.md`, "Controlled
egress only"): it runs directly because jerv holds almost no personal context (ASSISTANT.md names the
exceptions, such as `current_location` and the owner's artifacts). A sandbox
that can fetch breaks that, because a script that builds its own URL can carry anything it
loaded out in the path or query, and an allowlist of hosts doesn't help
(`api.adsb.lol/v2/point/<anything>` still carries bytes). So:

1. **The sandbox never gets a network.** The api fetches the sources before the code runs,
   through the `WebFetcher` direct path and its per-hop SSRF guard, the one `fetch_image`
   uses (W1 calls its `fetch_file` form, which also returns the final URL and whether the cap
   cut the body). A source whose redirects end on plain http stops the run. The direct tier only: no reader, byparr, Tavily or browser on a schedule. A redirect is
   fine: the remote server picks its target, nothing the run computed, and every hop is guarded;
   `meta.json` records the final URL.
2. **URLs are literal and fixed at save.** No templating from the pad or a previous result;
   the one exception is an owner-typed `number` or `choice` control (section 5b). Changing a source is re-saving the widget. With that rule, what a run loads
   (pad, artifacts) cannot change what leaves the box, so loading the pad stays allowed.
3. **Only a clean owner turn saves sources outright**, by the rule future tasks already use
   (`futuretasktools.may_schedule`): the owner's own /chat turn, not a reminder's, future
   task's or watch's, and **before it has read any outside text** (`ctx.read_outside`, which
   counts this turn's own `web_fetch`). Every other save gets an approval card that lists the
   exact URLs, the same "approve what leaves the box" idea as the egress Proposal. That means
   the common case, Dave fetching a feed and then saving the widget in the same turn, asks:
   one tap on a card that shows every address, which is the point. Each source also passes
   the `url_provenance` / `seen_sites` check `web_fetch` applies to a URL the model wrote.
   The owner's answer is bound to what the card stood for (a digest of its addresses, the
   code saved with them and the pad flag): a later save that changed any of them makes the old
   card's Allow a 409, never an approval of something the owner did not see. A code-only save
   leaves an open ask as it was; only the owner's answer, or his own clean turn setting new
   sources, ends it. `widget run` and `widget list` mark the turn as having read outside text
   (the loop counts `widget` as inside so a save is judged by what came before it), and a
   replayed `widget` call seeds the next turns' taint (`OUTSIDE_TEXT_TOOLS`). `widget` is in `position_gate.EGRESS_TOOLS`, so a save
   whose sources hold the turn's own coordinates is refused before it runs.
   The owner's location is never put into a URL unless the owner typed it.
4. **Bounded fetches.** JSON, text, or a PNG, JPEG, WebP or GIF picture told by its first bytes
   (since 2027-01-02, so a webcam's still refreshes with the run), at most 2 MB a source, per-host throttling
   (`host_throttle`), a per-run wall clock, one run per widget at a time (taps coalesce). A live
   camera is grabbed through its stream's own snapshot address (a player's `poster`), never by
   reading the video.
5. **Fetched text never steers Dave unescaped.** Alert words come from `alert_template` with
   fields cleaned (letters, digits, `.-_ `) and capped at 40 characters each; a woken turn sees
   the result as data inside the boundary (`briefs.neutralize_boundary`) and runs narrowed to
   a closed set, the way a camera wake runs on `CAMERA_ALERT_TOOLS` (reminder turns today keep
   jerv's full tools, which is wrong for a turn that starts from a stranger's feed).
   `WATCH_WAKE_TOOLS`: `widget run` on its own widget, `canvas` on its bound scene, `pad_read`,
   the clock. No `web_fetch`, `fetch_image`, `browse`, `save_file`, `current_location`,
   `reminder` or widget saves. Dave says what he saw; anything more waits for the owner.
6. **Firewalls stay put.** No RLS-scoped domain data is loaded into a widget from a chat that
   can't see it; the row carries the chat's domain; `chat_widgets` gets its RLS isolation test.
7. **A widget may read the chat's own files** (`files`, added 2026-12-27), by the argument that
   already lets it load the pad: the sandbox is offline, the URLs are literal and fixed at save,
   and a slot is filled only from the owner's own control values (or, for the reserved
   `{now}` in a query, the run's Unix seconds, since 2027-01-02: a CDN held a live cam's
   thumbnail address for hours), so nothing a file holds can change what leaves the box. A file must be this chat's own (an upload or a `save_file`
   download whose row names this chat; another chat's file of the same domain is a miss), and
   is read under the chat's attachment context, so a domain it can't see stays out. Naming or
   changing the files is in the digest and asks from any but a clean owner turn, as the pad
   does. Checked against the other ways a run's output travels: the **Ask Dave** message is
   refilled on the box from the stored template and the owner's `control_values` only (set by
   his `PUT`, never by a run), and still passes `names_a_site`; a **watch push** is the alert
   template with each field cleaned to `[A-Za-z0-9.-_ ]`, 40 characters, a field still reading
   as a site emptied and the filled line checked again, so file text reaches the phone only as
   those cleaned words; a **wake** sees the values fenced as data on `WATCH_WAKE_TOOLS`, which
   hold no fetch and no save. None of them can carry a file-derived value into a URL or around
   `names_a_site`.

## 5. Refresh

A card made from a widget (as built in W2, a `widget_card` view keyed by `widget_id`) shows:

- **"Data as of 3:23 PM"** from `as_of`, turning gray and saying "stale" once it is older than
  twice the watch's cadence (or 15 minutes with no watch), on the client clock, so a card never
  looks live when it isn't.
- **A Refresh button**: `POST /api/agent/widgets/{id}/run`. It runs the widget and re-renders
  the scene with no LLM turn, and the card swaps in the new picture in place, the same way
  live cards already show current state (`frontend/src/agent/views/liveList.ts`).
- **A watch line** when a watch runs it: "Watching every 2 min until 6:15 PM" with Pause.

Dave's side is `widget run <name>`: one step, and its result is the values and the new
picture, so he can still talk about what changed.

Renders cost a Chromium page in `htmlrender` (1 GB limit). A scheduled run re-renders only
when the HTML changed **and** the card was viewed in the last 10 minutes or an alert fired;
otherwise it records the result and renders on the next view or tap.

As built in W3: the card pings `POST /api/agent/widgets/{id}/viewed` (owner-only) while it is on
screen (an IntersectionObserver, about every 4 minutes), which stamps `viewed_at` and draws a
picture a watch run left in `pending_html`. A watch run whose HTML changed with no view in the
last 10 minutes keeps the HTML there; one that fires an alert draws at once, since the push sends
the owner to the card. A watched card goes stale after twice the watch's cadence, and shows
*Watching every 2 min until 6:15 PM · 1 push, 1 wake today* under the picture and in its sheet.

**As built in W2.** Card **B**: the time chip ("↻ 3:23 PM", from `as_of` when it is an ISO time,
else `fetched_at`) sits at the card's bottom-right and is the refresh (on the picture's corner
until 2026-12-27, when it moved to a row under the picture because it covered what the picture
showed); there is no separate button
or "Data as of" line until the card is stale, when the chip turns amber and reads "stale", the
picture grays and a "Stale · data as of 3:01 PM" line shows under it (`card-stale.png`). A failed
run keeps the last good picture and shows its error under the card. The route is owner-only
`POST /api/agent/widgets/{id}/run` (body `{"action": null | "<button>"}`), beside
`GET /api/agent/widgets/{id}` (the newest state every card of the widget reads on mount,
`frontend/src/agent/views/liveWidget.ts`); a run while one is going is 409 with "already
running", and the client joins the run in flight rather than tapping again. With no schedules
yet, every run renders unless its HTML, width and theme hash the same as the last drawn
picture's, which it then reuses.

## 5b. Controls: buttons and inputs on a widget

The owner asked on 2026-12-26 for "a dedicated button and input component that can be
customized" on a widget. A widget may declare a short list of **controls**, drawn by the app
under its picture (not inside the PNG, so they stay real, tappable, accessible elements):

- **Inputs**: `number` (min, max, step, unit), `choice` (a fixed list), `toggle`, and short
  `text` (at most 60 characters). Each has a name, a label and a default; the current values
  are saved on the widget, so the next run, the watch and the phone widget all use them.
- **Buttons**: each runs the widget with the current inputs plus its own fixed `action` value
  (`"refresh"`, `"zoom-in"`, `"next-launch"`), and the code decides what that means. A button
  can also be **Ask Dave**: it posts a fixed message, filled from the inputs, into the chat.
  That text was written by Dave, perhaps after reading outside text, so it is not the owner's
  words: the approval card shows it word for word, the button opens a confirm showing the
  filled message before it posts, and the turn it starts counts as having read outside text
  (`ctx.read_outside`), so `may_schedule` and widget saves ask rather than act.

**Only the owner's tap writes input values.** Dave sets defaults, which are part of the saved
widget and shown on the approval card; `widget run` (Dave's, or a woken turn's) takes no
inputs and uses the values the owner last set. Otherwise a tainted turn could put computed
values into a number slot and a 1-minute watch would carry them out a few bits at a time.

The run hands the code `controls.json` (`{"inputs": {...}, "action": "zoom-in"}`). Tapping a
control is a run like the Refresh button: no LLM turn, one run at a time.

**Inputs and URLs.** The owner is typing these, not the code computing them, so an input may
fill a **declared slot** in a source URL (`.../dist/{radius}`), but only a `number` or `choice`
input, checked against its range or list on the box before the fetch. The approval card shows
each slot with its range or list. `text` and `toggle`
values never reach a URL, only the code. The rule in section 4 still holds: nothing the code
computes reaches a URL. The slot list is part of the sources, so it is approved with them.

Example for the airspace widget: a *Radius* number (10 to 60 nm), a *Show* choice (all, low
only, inside the danger area), and buttons *Refresh* and *Ask Dave* ("Tell me about the closest plane inside {radius} nm").

**As built in W2** (`agent/widgetcontrols.py`, `frontend/src/agent/WidgetCard.tsx`). Controls are
declared with `widget save controls=[...]`: at most 6 inputs, 4 buttons and one `ask`; input
names `[a-z][a-z0-9_]`, labels up to 24 characters, a number's default in range and on its step,
a choice of 2 to 6 options. They are part of the approval digest and the approval card lists
each one word for word and each URL slot with its range or list; a changed control asks like a
changed source. A slot must name a declared number or choice and sit in the path or query, never
the host, and is filled percent-encoded from values checked again at run time (a stored value
the control no longer allows runs as the default; a choice with a `.` or `..` option fills no
slot). Numbers are bounded (±1e12, step at least 1e-6). Nothing that can reach the Ask Dave
message names a site, by the URL gate's own extraction (`url_provenance.names_a_site`: a URL, a
bare hostname, an IP literal): not the template, a choice option, a text default or a text the
owner sets, since the message posts as the owner's words and the gate trusts sites in those. The values are set by
owner-only `PUT /api/agent/widgets/{id}/controls`, each checked against its control; no tool
writes them. Controls C: a "⚙ Controls" chip on the picture opens a bottom sheet (stepper,
segments, switch, text, then *Refresh*, the declared buttons and *Ask Dave*); a press stores the
values that changed, then runs with its action. Ask Dave stores them, shows the message the
server filled in a "Send this to Dave?" sheet, and on Send posts it with `widget_ask: true` and
the widget's id. The box fills the stored template with the owner's values again and refuses a
send that differs or names a site. The turn's outside reads are seeded (`loop.outside_seed`) so
`may_save` and `may_schedule` ask; the stored user turn keeps `meta.widget_ask`, so a later turn
replaying it is seeded too (`history_replay.Entry.outside`) and its message seeds no site into
the URL gate (`url_provenance.seeded(skip=...)`). An edit of that message keeps the mark.

## 6. Watches and the alert rules

A watch runs its widget on a schedule. Each run's `alert` goes through a small state machine
the box owns, the pattern Home Assistant (`numeric_state`) and Grafana alerting converge on:

- **Fire on the crossing.** A key goes from `none` to `push` or `wake`; staying there doesn't
  fire again.
- **Hold for N runs** (default 1, Dave may set 2 or 3) before firing, so one noisy reading
  doesn't ping.
- **Re-arm after it clears** for 2 runs in a row (per level, as built: below a level re-arms it).
- **Cooldown** of 10 minutes per key and level, and daily caps per watch: 12 pushes, 4 wakes.
- **Roll-up**: several keys crossing in one run are one push.

Two levels:

- **Push**: the box sends the templated line ("N100DZ 4.1 nm from the pad, 3,500 ft") to the
  phone. No LLM.
- **Wake**: the push goes out, and Dave gets one turn in the chat with the result and what
  changed since the last run, run the way camera alerts are (`agent/camera_alerts.py`: one at a
  time, the box-wide turn cap, a wall clock, fails open to the plain line). Dave can answer,
  update the card, or adjust the watch.

**Limits (proposed, open for the owner, section 9):** 5 widgets and 3 watches per chat, 10
watches on the box; every 1 to 60 minutes; each watch expires within 48 hours (Dave sets it
from the task, "launch plus one hour"); created outright only in the owner's own turn.

**No silent death.** Three failed runs in a row send one push ("Airspace watch stopped:
adsb.lol answered 503") and the watch keeps trying at a slower pace until it expires; the
card and the Tasks row show the last error. A watch running when the box restarts resumes on
the next tick; one whose `expires_at` passed while down ends with one push saying so.

**As built in W3** (`agent/watchalerts.py`, `agent/watches.py`, `agent/watchlane.py`):

- **Where it runs.** The watch lane runs in the api's lifespan beside the reminder and
  camera-alert runners, not in the worker: the sandbox and renderer clients, the notify bus
  that reaches the phone and the live-turn registry a wake streams through are the api's. Each
  10-second tick closes the watches past their end, then claims up to 2 due ones box-wide
  (`claim_due` moves `fire_at` on in the claiming statement, so a watch runs once per slot) and
  runs each through the same `WidgetRunner` a tap uses, so a widget never runs twice at once (a
  run that finds it busy is skipped, not counted as a failure). Its fetcher shares a fetch of one
  URL for 8 s, asks a host at most once a second, and leaves a host that answered 429 alone for
  2 minutes.
- **The alert.** A run's `alert` is one `{level, key, fields}` object or `{"alerts": [...]}`
  for several keys (at most 20). Hold fires at the lowest level every held run reached; a key
  held through a cooldown fires once it ends if it still reads the same. The point is never to
  miss a plane coming close, so each level is its own:
  - **Cooldown per level.** A push's 10 minutes never hold back a wake: a key pushed at 8:00
    that reads in the wake band at 8:01 wakes at 8:01.
  - **Re-arm per level** (the lead's call). A key that reads below a level for 2 runs in a row
    re-arms that level: a wake that drops to the push band and comes back to the wake band
    wakes again once its own 10-minute cooldown has passed, within the day's caps; reading
    clear re-arms both. A wake still cooling stays held (and pushes instead if the key has not
    pushed since it re-armed).
  - **Caps counted apart.** 12 push-only runs and 4 wakes a day. A wake counts only toward the
    wake cap, and the push cap never swallows one (a push riding on a wake is free); a wake
    past its cap goes out as a push if the key has not pushed, and a push past its cap is
    swallowed and counted as fired, so it does not ping when the day turns over. The day is the
    owner's calendar day, on the lane and on the card's counts alike.
  - **Saved before sent.** The run's new alert state is recorded before the push goes out, so a
    failed save sends nothing and the next run decides again: a push is never sent twice.
- **The push.** The widget's `alert_template` (one line, 160 characters, `{field}` slots, no
  site, checked at save and in the digest) filled from the first key that fired, with *(+N
  more)* for the rest; a field still reading as a site after cleaning is left empty, since
  cleaning keeps dots, and the filled line is checked again, since two clean slots can spell
  one (`{a}.{b}` with *evil* and *com*): then the box's own words go instead. With no template, the box's own *‹name› crossed its alert line*. Kind
  `widget_alert` (channel `reminders`; a wake's on `needs_you`, ending *Dave is looking.*),
  opening the chat. The dead-man and the late-expiry words are kind `widget_watch` (`health`),
  built from the error's kind (*source near.json answered 503*, *its code failed*), never its
  text. A push from a health or finance chat carries the widget's name and its cleaned values
  to the phone's lock screen, the same as a reminder from such a chat carries its words: the
  owner chose to watch it there.
- **The code of a watched widget.** Unwatched, a code-only re-save of an approved widget saves
  from any turn (it can't change what leaves the box). Watched, the code decides each run's
  level and fields, so a hostile page read by an unattended turn could otherwise make every
  run a wake: a code or `alert_hold` change to a widget with an open watch (asked for or
  running) saves outright only from the owner's own clean turn, and otherwise waits as an ask
  (`proposed_code`, `proposed_alert_hold`) bound to the digest, which now covers the hold when
  it is not the default. The card names the change (*code* or *hold*). A watch ask's own digest
binds the widget's code and hold as they stood (`widgets.code_key`), so a turn that re-saves
the code while nothing watches it and then asks for a watch can't have an older card start new
code; and `chat_widgets.code_by_owner` records whether the code was last set by the owner's clean
turn or his Allow, so the watch card says *Its code changed since you last approved it* when not.
- **The wake.** `WatchWakeRunner`: one wake turn at a time box-wide, under the box-wide turn
  cap, a 5-minute wall clock, dropped after waiting 5 minutes (the push already went), a newer
  alert replacing one not yet run. The profile is jerv on `agents.WATCH_WAKE_TOOLS` = `widget`
  (the tool refuses every action but `run`, and every widget but the watched one, through the
  `widgets.watch_wake` context variable; nothing saves), `current_time` and `pad_read`. `canvas`
  is left out: a widget has no bound scene to scope it to. The brief is the widget's values and
  the run before's, fenced as data; the turn starts with `outside_seed=("watch",)`, and its
  answer is recorded with the divider marker `{"watch_woke", "line", "at"}` (*Watch woke Dave ·
  …*) and marked outside.
- **The caps.** 3 watches a chat and 10 on the box (an ask holds a place; the box count runs
  under the owner's full context), one per widget; every 1 to 60 minutes; an end within 48 hours,
  required. Setting a widget's watch again changes it in place; a running one only from the
  owner's own clean turn. `widget pause` and `unwatch` work from any turn, `resume` only from
  the owner's (the receipt has Resume).

## 7. Where the owner sees and controls it

All of it is in the PWA (CLAUDE.md non-negotiable 10):

- **In the chat:** the widget card (section 5) and a small receipt when a watch is set ("Every
  2 min until 6:15 PM · pushes when a plane is inside 10 nm · Pause · Stop").
- **The chat's Tasks tab:** the owner's call (2026-12-26): "session tasks should live in a tab
  next to artifacts and settings and sub agents". A chat's watches and future tasks live in a
  new **Tasks** tab of the chat panel, beside *Artifacts*, *Settings* and *Sub agents* (the
  left-swipe panel's tabs, `archive/CHAT_PANEL_TABS_PLAN.md`): one row per watch with its
  widget, cadence, expiry, last run, pushes and wakes today, last error, and Pause and Stop,
  then the chat's future tasks. Its widgets' controls open in the bottom sheet (Controls C).
- **Tasks page:** keeps only a compact *Watching* chip and filter for the box-wide view (how
  many watches run across all chats, and which chats); the rows themselves live in each chat.
- **Debug API:** `GET /api/debug/widgets` and `/watches` (read-only) so a session can see why a
  watch did or didn't fire without asking the owner.

The mocks are `mocks/widgets/` (three card layouts, three controls layouts and three Tasks
layouts, plus the stale card, the watch receipt, the approval card, the push and the woken
turn). Card B and Controls C are picked (section 8, W0); the Tasks layouts there are superseded
by the chat's Tasks tab, which gets its own mock first in W4.

**As built in W4** (the owner picked layout **A** of `mocks/widgets/tasks-tab.html`; the
on-box run of a real watch with the owner is still to do, so W4 stays open):

- **The chat's Tasks tab** (`frontend/src/agent/ChatTasks.tsx`): a fourth tab of the chat panel,
  its count the chat's watches plus its future tasks. Three groups under uppercase headers:
  *Watching*, one row per open watch (cadence, end, last run, today's pushes and wakes, the last
  error, a bar of how far through its time it is, a Pause switch and a Stop that takes a second
  tap), through the receipt's own `/api/agent/watches/{id}` routes; *Upcoming*, the chat's future
  tasks with a tap-twice Cancel (the list moved here from the Settings row's sheet, which keeps
  only who may book and the Tasks-page switch; a refused card's *See this chat's tasks* now opens
  this tab); *Widgets*, each with its picture, *Data as of*, Run (the card's run route, no Dave
  turn) and a tap that opens the card's own controls sheet (Controls C). The picture opens the
  widget itself, its whole card in a sheet, and the controls sheet leads with *Open the widget*
  (owner, 2027-01-02: "I can't see a way to open the widget from the task view"). The footnote says the
  Tasks page lists watches from every chat. A non-jerv chat reads nothing and says so. The tab
  reads `GET /api/sessions/{id}/watches` and `GET /api/sessions/{id}/widgets` (owner-only, under
  the chat's narrowed context) when the panel opens, after each turn, and every 30 s while a
  watch runs; a widget's state goes into the shared card store, so a Run there redraws its cards
  in the chat too. The mock's *Watch…* button on an unwatched widget is left out: a watch is set
  by asking Dave, which the chat already is.
- **The Tasks page** (`frontend/src/tasks/Watching.tsx`): a *Watching N* chip, shown while any
  watch is open, whose filter lists only how many watches run of the box's 10 and in which chats,
  one line per chat that opens it. It reads `GET /api/agent/watches` (owner-only, under the
  owner's whole context, so a health chat's watch counts there and nowhere narrower).
- **Debug API** (`backend/src/jbrain/api/debug_widgets.py`): `GET /api/debug/widgets` and
  `GET /api/debug/watches`, read only, under the debug token. A watch's row says what the next
  tick does and why (`why`), its next and last run, failing streak, alert state per key with each
  level's cooldown end, and the day's caps used; widgets show their sources as hosts, not
  addresses. `runbooks/DEBUG_ACCESS.md` documents both.

**As built, the watch UI** (owner's asks after the first real watch, 2026-12-27; clickable mock
`mocks/widgets/watch-layouts.html`, built by `gen_watch_layouts.py`; picked: Rows A, the bubble
f1-f3 and the chats pill cl):

- **A widget's title.** `chat_widgets.title` (migration `0403_widget_title_watch_push`, at most 60
  characters, covered by the widget's own RLS policy): the name the owner reads, *Where's the ISS*
  where the slug *wheres-the-iss* was shown. `widget.tool` v5 takes `title` on save (a plain
  string, no site in it, since it is a push's title; control, line-break, bidi and zero-width
  characters are taken out first); a save without one keeps it, and on an approved widget only the
  owner's own clean turn changes it (another turn's title is not applied, and the tool output says
  so, and how: rename first in the turn the owner asks). `widget rename name=… title=…` (v8) sets
  only the title, under the same rule; the owner has no rename button, so Dave does it when asked
  (owner, 2026-12-28: Dave told him only he could rename one, and pointed at a button that isn't
  there). A set title is bound into the approval digest (`ask_digest`, only when set, so an untitled
  card drawn before still answers), so a re-save that only renames a widget makes the open card's
  Allow stale (409). Without one the slug shows
  prettified (*Wheres the iss*). It names the widget on the card, the approval card, the receipt,
  the Tasks rows, the floating button, the Artifacts tab and **the push**: a watch's push, its
  dead-man word and its ended word are titled with it behind a fixed prefix, *Watch · Where's the
  ISS* (`watchlane.PUSH_PREFIX`), so an agent-written title can't pass on the lock screen as another
  notice of the box's; no longer *wheres-the-iss watch*.
- **A watch's last push.** `chat_reminders.last_push_at` and `last_push_line` (the push's own
  body, at most 300 characters), written with the run's alert state before the push goes out.
  `WatchOut` (the chat's rows, the receipt) and `BoxWatchOut` (`GET /api/agent/watches`) carry them,
  the title, `paused_at`, the widget's `last_ok_at`, and on the box list the widget's newest picture,
  `push_when`, `started_at` and `last_run_at`, all under the same contexts as before. Both serve
  `pushed_today` (the push fell on the owner's day), and the box list serves a failing watch's cause
  in the box's own words (`error_words`), never the run's raw error.
- **The Tasks tab's rows are Rows A**: one card per watch like its receipt (section 7 of
  `reference/DESIGN.md`, "Tasks"): title, cadence pill, the `push_when` words, the newest news, a
  labeled time bar, Pause or Resume and a tap-twice Stop. *Widgets not watched* lists only widgets
  with no watch. The Tasks page's *Watching* filter draws the same cards with their chat.
- **Tap to jump.** A tap on a watch card, the Tasks page's card or the bubble's *Go to chat* opens
  the chat at the receipt card of the turn that set the watch (`frontend/src/agent/watchJump.ts`).
  The receipt names its watch (`data-watch`), so the watch id is the whole target and no column is
  needed: the transcript loads whole, and the first receipt naming the watch is where it was set.
  A jump waits up to 12 s for its chat and card, then lapses.
- **The push opens the chat at the watch.** The push's tap target stays `chat:<id>`: the Android
  app's own allow-list (`Tapped.kt`) takes only that form, so a new form would open nothing on a
  phone not yet updated. The PWA, opening a chat from a tap, reads the box's watches and lands on
  the chat's watch whose newest push is later than the chat's last turn (a wake's turn comes after
  its push, and then the chat's foot is where to land). With the chat's row unread (the chats list
  failed to load) it guesses no watch and opens the chat at its foot.
- **The floating watch button** (`frontend/src/components/WatchFloat.tsx`): `reference/DESIGN.md`
  "The floating watch button". Owner-only, beside the cast button in `App.tsx`.
- **The chats list's pill**: `SessionOut.watch_pill` on `GET /api/sessions` (count, the word that
  matters most, the soonest-ending running watch's start and end), read under the list's own
  context, the widgets joined in the one read (no read per watch) and the owner's zone read once; a
  failed watch read lends no pill and never fails the list.
- **A widget in the Artifacts tab**: one item per widget (`widget:<id>`) from its `widget_card`
  views, its tile the widget's newest picture through the card store (so `chat_widgets.last_image_id`,
  never an attachment per run), opening the card with its refresh. A widget's pictures are generated
  images, never chat attachments, so no widget's `files` can name one; a widget item can't be kept
  past its chat (`kept_artifacts.UNKEEPABLE_PREFIXES`). jerv's artifact tools (`artifact_labels`)
  fold the same `widget:<id>` items, so `find_artifacts`, `name_artifact` and the label block see
  them.

## 7b. Widget library

The owner's ask (2026-12-27): a widget that works in one chat should be usable in others without
Dave writing it again. Clickable mock `mocks/widgets/library.html` (built by `gen_library.py`),
three ways to browse plus the save card and a widget's page; the owner picked **Library B** (a list
with search, topic chips and Add on every row) and the **C sheet** (the same rows inside a chat).
The same day he changed it: *"Agent should be the one to add."* So the C sheet and every Add
button in the mock (each row's, the widget page's **Add to a chat…** and its chat picker) were
dropped; the page browses, and Dave adds when the owner asks. As built in W6 (`agent/widgetlibrary.py`, `api/widget_library.py`,
`frontend/src/agent/WidgetLibrary.tsx` and `WidgetLibrarySave.tsx`):

- **A self-contained copy.** `widget_library` (its own migration) holds the widget's code, its
  approved sources only (an ask still open is not copied), its controls' definitions and defaults
  (never `control_values`, the owner's settings), its alert words and hold, its card's width and
  theme, a slug `name` (unique per domain) with the owner's title, a one-line description, a
  one-word topic, and the chat and widget it was saved from (nullable, set null when they go). Its
  files and newest picture are copied into the blob store as the library's own digests
  (`files[].sha256`, `preview_sha256`, registered in `blob_refs.BLOB_REFERENCES`), so deleting
  the chat it came from takes nothing away. **Only the pad files its code opens go**
  (`widgetlibrary.code_pad_files`: a pad file's name quoted, or at the end of a path, in the
  code), as `files[]` entries marked `pad`, listed on the save card by name and size *from the
  pad*; the rest of the pad stays (*The rest of its pad holds home-location.json · left out*).
  The Save is bound to their text as well (`widgetlibrary.save_digest`: the widget's
  `library_digest` plus each going file's name and sha256; just `library_digest` when none go),
  so a pad file rewritten or created after the card makes the tap a 409. An add writes them into
  the new chat's pad (last, so a refused add leaves the pad alone; a copy still waiting on its
  card writes them too, and a Don't leaves them), where the code opens them, and turns `pad` on;
  one the pad already holds with the same text is left, and a different one refuses the add
  rather than lay over the chat's own work (owner, 2026-12-28: a copy failed on a missing
  `spacex-logo.b64`). An item saved before this carries none: save it again from its chat.
- **The firewall.** An item carries the domain stamped from its chat, under the `has_domain_scope`
  policy `chat_widgets` uses (and its RLS isolation test). The library page reads under the
  owner's whole context; Dave's `library_find` and `library_add` read under his chat's narrowed
  context, so a health chat's widget is never found by, or added to, a general chat. RLS alone is
  not enough for a chat that sees several domains (health and finance): it is stamped one, and a
  copy in it, its files, and any save back out would carry that stamp. So a chat finds and adds
  only items of its own stamped domain, and `WidgetLibrary.add` refuses any other (*It was saved
  from a health chat, so it goes only in a health chat*).
- **Brain widgets stay on the box** (owner, 2026-12-28, picked on a card: *Brain widgets on-box
  only*). Brain holds `widget` through `agents.BRAIN_MAKE_TOOLS` but no web, so in a turn
  without `web_fetch` a save with sources and a library copy that fetches are refused
  (`widgettools.holds_web`); a Brain widget reads its pad (fresh numbers from a read tool's
  `to_pad` or `run_python`) and its files. A picture painted or kept in the same chat is one of
  those files as `img:<id>`: `WidgetRunner._picture_file` copies it in as a shelved attachment
  of that chat (another chat's picture is a miss, and a re-save reuses the copy), so a run, the
  library's pack and a copy's unpack carry it like an upload (owner: *"That'll let it spice up
  some of the widgets"*). A Brain chat holds several scopes, which `artifact_domain` stamps
  `general`, and that let a Research chat find its library item and copy out its pad files;
  so a chat's widgets are stamped by `widgets.widget_domain`, the most sensitive firewalled
  domain it holds (health, then finance, then location), and only a chat stamped the same
  finds the item.
- **Saving is always the owner's tap.** `widget library_save` (the chat widget's name, a title, a
  description, a topic) only posts the save card (`widget_library_save`), even in the owner's own
  clean turn, since the library is box-wide: the picture, editable Name, Description and Topic,
  *What goes with it* (its code's size, each host it fetches, each file by name and size, the pad
  left out, the controls by count, *defaults, not your settings*), and Save / Not now. The Save
  (owner-only `POST /api/agent/widget-library`) is bound to the widget as the card showed it
  (`widgets.library_digest`: its approved sources, code, controls, files, alert words and hold,
  title, width, theme and pad flag), so a re-save in between is a 409. The picture packed is the
  one the card showed (the card sends its `image_id`; only a picture of that widget's chat is
  taken), not part of the digest, since a watched widget redraws every few minutes. The item keeps
  the widget's `code_by_owner`. A name the library holds in that domain comes back `taken`, and
  the card offers **Replace it** (writes over that item; the server refuses a Replace of an item of
  another domain or another name) or a new name, and a changed name forgets the clash. The
  library holds at most 200 items across the whole box, counted under the owner's context, so
  his list is never cut short; the description and topic are checked before anything is copied. Description and title name no site (`url_provenance.names_a_site`), as they are read
  by other chats' Dave. A reopened card reads *Saved to the library* when the newest copy saved
  from that widget is of the version it showed (`GET .../from-widget/{id}`).
- **Adding is Dave's.** The owner asks in a chat, in his own words (*put the space station map
  here*); there is no owner add route. `widget library_find` takes those loose words and ranks the
  library against them in Python (`widgetlibrary.rank`; the library is at most 200 items and the
  box has no `pg_trgm`): each word's best fit across the title, name, topic and description,
  weighed in that order, case, punctuation and plural-insensitive, a word's start or a typo
  counting less than an exact word, the top five with *matched space, station (description)*.
  No query lists the whole library, newest first (up to 40). The results are fenced data (titles,
  topics, descriptions, hosts and ids, all written by the owner on save cards) and mark no outside
  read. `library_add id=…` makes a new chat widget with `library_id` set and a free name
  (`wheres-the-iss-2` beside one already there), counted against the chat's 5 under its lock.
  Only then are its files copied in as the chat's own shelved attachments, so `files` reads them
  as any widget's, and its picture as the chat's image, so the card has one before it runs; a
  refused add leaves nothing in the chat, and a failed copy takes the new widget back out. From
  the owner's own turn it is approved outright (`owner_turn`), keeping the item's
  `code_by_owner`, since the sources were allowed when it was saved, and Dave's tool result
  carries its card. Outside text read earlier in the turn doesn't make it ask
  (`widgets.may_add_from_library`): the copy fetches only the addresses the owner allowed and runs
  the code he saved, which nothing read can change (owner, 2026-12-28: "I shouldn't give these
  approvals if it's in my widget library"). A copy that carries pad files is the exception: it turns
  this chat's pad on, which reads this chat's own work, so after outside text it asks like any
  other pad change. Any turn not his (a reminder's, a watch's, a future
  task's, a helper's) gets the usual approval card. A query of filler words only
  (*the widget*) lists everything. Known gap: the owner's Don't on that card removes the copy but
  leaves its copied files shelved in the chat's Artifacts, where he can delete them. The Library page's search runs the same ranking, so it finds what Dave would.
- **Copies are independent.** A chat's widget changed later never changes the library's copy, and a
  Replace never changes a chat's. A widget's page lists the chats using it (by `library_id`), and
  *used in N chats* counts chats, not copies.
  **Remove** (owner-only `DELETE`, tap twice) takes the item out; the chats keep their copies and
  their `library_id` clears.
- **Where.** The launcher's **Widgets** tile opens the library (a row on Tasks until the owner
  gave it its own door, 2026-12-29), its list ending *Ask Dave to add one to a chat*; a
  widget's page shows its picture (tap for full screen) with when it was drawn (`preview_at`) and a **Refresh**, then *Saved … from
  "<chat>"*, *Fetches*, *Files*, *Inputs*, *In chats*, *Ask Dave to add it to a chat* and
  **Remove**. **Refresh** (owner-only `POST /api/agent/widget-library/{id}/refresh`) runs the
  item in no chat (`WidgetRunner.run_detached`): its saved sources, the inputs' defaults, its
  files and pad files from the library's own copies, nothing written back; the picture it draws
  becomes the item's (`preview_at` set, `updated_at` left, since the widget itself is unchanged),
  and a failed run keeps the old picture and returns why. Before it, the page showed the picture
  packed at save as current, and a saved countdown read hours off (owner, 2026-12-28).
  Debug: `GET /api/debug/widget-library`
  (`runbooks/DEBUG_ACCESS.md`). `widget.tool` v7 documents the three actions.

### Share links (2026-12-29)

The owner's ask: *"I want to be able to have a share link for widgets."* A widget's page in the
Library has **Share** (beside Remove), which opens the chat share sheet's layout
(`agent/WidgetShareSheet.tsx`): **Create share link** mints a link shown once (only its SHA-256
is kept), **Send with…** and **Copy**, how often each link was opened, and **Revoke**. Links are
also listed and revoked on the JShare screen (kind `widget`), and Remove takes them with the item
(the table cascades). Built in migration `0429_widget_share_links`, `agent/widget_shares.py`, the
owner's routes at the end of `api/widget_library.py` (`GET`/`POST /{id}/shares`,
`DELETE /shares/{share_id}`) and the public ones in `api/widget_share.py`.

- **What a visitor gets.** `/widget/s/<token>` (`screens/WidgetShareApp.tsx`, no login, the chat
  share page's band and footer) shows the title, the description, the picture and when it was
  drawn. Not its code, sources, hosts, files, inputs, topic or the chats using it. The public
  routes are `GET /api/widget-share/{token}`, `GET .../picture` and `POST .../redraw`, each
  rate-limited per address, `no-referrer`, `noindex` and `no-store`.
- **Redraw on open** (picked 2026-12-29 over showing only the last picture; easy to change):
  the page asks for a redraw when it opens and every two minutes
  while it is on screen, and the box runs the item at most once every two minutes per item,
  whoever asks (`REDRAW_FLOOR`; a failed run is floored too, kept in memory). The run is the
  library page's Refresh: the sources and files the owner approved at save, the inputs'
  defaults, no LLM turn, the new picture kept as the item's. It runs under the owner who minted
  the link, narrowed to `general`. The visitor never sees the run's error, which can quote what
  the code read; a failed, busy or sandbox-less redraw answers with the picture as it was.
- **Only `general` items.** An item saved from a health, finance or location chat may draw that
  chat's files into its picture, so the mint refuses it (422, *It was saved from a health chat,
  so it can't be shared outside the box*), the page shows no Share for it, and the RLS policy
  admits only a `general` item even for a link row written by hand.
- **Known gap.** Until the first redraw succeeds, a visitor sees the picture the item already
  holds, which may be the one packed at save, drawn with the owner's own inputs in that chat.
  It is the same picture the owner sees on the page where they tap Share.

## 8. Waves

- **W0 ✅, owner picks the mocks.** Card A/B/C, Controls A/B/C and Tasks A/B/C in `mocks/widgets/`.
  Picked on 2026-12-26: card layout **B** (corner chip) and controls layout **C** (sheet). Tasks
  A/B/C are superseded the same day by the owner's call to put a chat's tasks in a Tasks tab
  of the chat panel (section 7).
- **W1 ✅, the widget.** Migration for `chat_widgets` with its RLS policy and isolation test; the
  `widget` tool for jerv (`save`, `run`, `list`, `delete`; `save` from a non-owner turn returns
  an approval card, answered on `POST /api/sessions/{id}/widgets/{widget}/approve|decline`);
  the api-side fetch into the sandbox's `artifacts/`; the result contract; the result's HTML
  rendered by `htmlrender` and kept as a chat image (no `canvas` scene binding, which moves to
  W2 with the card; the `widget` run kind moves to W3). Tests: the exfiltration boundary (no
  URL is built from a run, a non-owner save asks, non-public hosts are refused), the contract's
  error cases, and a widget run against a faked feed end to end. jerv's prompt and tool
  description teach "save a widget once a fetch-compute-draw loop repeats". Built in
  `agent/widgets.py`, `agent/widgettools.py`, `api/widgets.py` and
  `frontend/src/agent/WidgetApproval.tsx`.
- **W2 ✅, refresh and controls.** The run route, the card's Refresh button, *Data as of* and
  stale state, tap coalescing, render-only-when-viewed, and the controls of section 5b (inputs,
  buttons, Ask Dave, checked URL slots). Tests: only an owner tap writes inputs, `widget run`
  takes none, an out-of-range slot value is refused, an Ask Dave turn counts as outside.
  Built to the chosen card and controls mocks. Built in `agent/widgetcontrols.py`, the run,
  state and controls routes in `api/widgets.py`, the `widget_card` view in
  `frontend/src/agent/WidgetCard.tsx` and its store `views/liveWidget.ts`. Diverged: the refresh
  is the time chip itself (card B), not a separate button; render-only-when-viewed waits for
  W3's schedules, and W2 skips a render only when the HTML is unchanged.
- **W3 ✅, watches.** `kind = 'watch'` on `chat_reminders`; the watch lane (in the api, beside the
  reminder runner; section 6 "As built"); the alert state machine with hold, re-arm, cooldown,
  caps and roll-up; push and wake (the wake through the camera-alerts runner pattern); the
  dead-man push; render only when viewed or alerting; the chat receipt (`watch_receipt`, with
  Pause, Resume and Stop, or Allow and Don't on an ask, on `/api/agent/watches/{id}`). Tests:
  every state transition, caps, expiry, restart, and a woken turn that cannot add sources. Built
  in `agent/watchalerts.py`, `agent/watches.py`, `agent/watchlane.py`, the watch actions of the
  `widget` tool, the watch routes in `api/widgets.py` and `frontend/src/agent/WatchReceipt.tsx`.
- **W4, the chat's Tasks tab and sign-off.** A mock first (three layouts, clickable: `mocks/widgets/tasks-tab.html`, built by `gen_tasks_tab.py`): the chat panel's new **Tasks** tab
  beside Artifacts, Settings and Sub agents, holding the chat's watches and future tasks
  (section 7), and the compact *Watching* chip and filter on the Tasks page. Then both built to
  the picked mock, the debug routes, and an on-box run of a real watch (the airspace sweep, or
  whatever the owner is watching that day) with the owner.
- **W5, the phone widget** (after the Android app's shell lands, `ANDROID_APP_PLAN.md`). A
  home-screen widget in the Android app that shows a chosen widget's newest picture and its
  *Data as of* line, and reruns it on tap through the same run route, with no LLM turn. The
  app's paired device key reads only widgets the owner pinned. Android redraws home-screen
  widgets on its own schedule (no faster than every 30 minutes), so a watch's change pushes a
  redraw. Its own mocks first.
  **As built (2026-12-29, W5 ✅)**, from the owner's ask to find JBrain in the launcher's *Add
  widget* list and pick a widget there. A home-screen widget shows a **library** item rather than
  a chat's widget, since the library is what the owner browses and its Refresh already runs an item
  on its own. Android lists one entry per app widget class, so the launcher shows one *JBrain
  widget*; adding it opens `homewidget/HomeWidgetPick`, which lists the library from the box, and
  the long-press *Reconfigure* reopens it. The widget is the item's picture edge to edge with no
  frame of its own, one line under it (*title · drawn at*) and a refresh button; a tap on the
  picture opens the app. Android's update (every 30 minutes, `updatePeriodMillis`'s floor) and the
  button both run the item through `POST /api/app/widgets/{id}/refresh`, the library page's
  Refresh (`WidgetRunner.run_detached`, no LLM turn), in a `JobService`; the picture and its time
  are kept in no-backup storage so a redraw paints at once. The routes (`api/phone_widgets.py`:
  `list`, `{id}/picture`, `{id}/refresh`) are the phone's own, like `/app/logs`: only past the
  owner site's guard, JSON POSTs only (`from_the_tracker`), as the owner. Two departures from the
  sketch above: no mocks (the widget draws the library's own picture and nothing else), and no
  separate pin list, because the phone's key already signs the owner's WebView in, so a pin would
  guard nothing; the picker is the pin. A watch's change does not push a redraw yet, and a
  countdown in the picture moves only when it is drawn again.

- **W6 ✅, the widget library** (section 7b; the owner's pick Library B of
  `mocks/widgets/library.html`, without its Add buttons and C sheet, which he dropped the same day:
  Dave adds). The `widget_library` table with its RLS policy and isolation test,
  `chat_widgets.library_id`, the save card and its owner-only routes, the page and a widget's page
  (browse, search, Remove), Dave's `library_save`, `library_find` from loose words and
  `library_add`, and the debug route. Tests: a health chat's save invisible to a general context,
  a stale card, the pad and the owner's values never packed, files that outlive their chat, an add
  that makes an approved copy with its files, a tainted `library_add` that asks, the cap, Remove
  that keeps the copies, and loose words finding the widget meant (*space station map*, *planes
  near the pad*, a typo).

### Fixes after the first real use (2026-12-27)

The owner's first real widget, an ISS tracker Dave built, went wrong in ways the waves missed:
Dave changed only its code in a turn that had read pages, the save became an ask card (right by
design), the owner tapped Allow, and the new code failed (*TypeError: not enough arguments for
format string (line 46)*) with a DeprecationWarning tail, shown raw under the old picture. Dave
never tried the code first. `save_file` also refused an SVG, and the time chip covered the
picture's corner. Fixed:

1. **A save is tried once before it is kept or asked about** (`WidgetRunner.dry_run`): against
   fresh copies of sources the owner already allowed (the same literal address, its slots filled
   from his values for the approved controls). Since `plans/WIDGET_HELPERS_PLAN.md` W1 a new
   address is tried too, its slots filled from the save's declared defaults only, and one that
   fails to fetch fails the try; the result and the ask card say what each address answered
   (status, type, size). A code error or a result the contract refuses saves nothing and
   asks nothing; the error goes back to Dave to fix. A feed that is down, or the sandbox, does
   not block the save. The try draws no picture, leaves the run stamps alone and loads the pad
   without ever writing it back. Whether the save may go through outright is decided before the
   try. A failed try hands Dave its error, text the feeds and files shaped, so the rest of that
   turn counts as having read outside text; a clean try hands him nothing from them, so "save it
   and watch it" in the owner's clean turn still saves and watches outright.
2. **The card says a failure plainly**: *This version didn't run. Showing the last good picture,
   from 8:30 AM.* (or *The widget didn't run.*), the error behind *Details*, wrapped inside its
   padded box. Python's warning lines are dropped from the kept stderr tail.
3. **The time chip and Controls moved to a row under the picture**, card B's bottom-right kept;
   a watched card's watch line sits on that same row between them and truncates first.
4. **`save_file` keeps an SVG as text** (`text/plain`, `.txt`), never as a picture the app would
   draw, since an SVG can carry script.
5. **`files`**: a widget reads up to 5 of the chat's own files (2 MB in all), section 3 and
   section 4 item 7. The tool takes `"att:<id>"` or `"att:<id> as tle.txt"` to pick the name (a plain string, since
   jerv's local grammar path is unproven with a union in a tool schema); the
   ask card shows each file's short id (`att:<id8>`) and size, so two files named alike differ.
6. **Dave hears the card's answer.** An Allow or Don't is kept (`chat_widget_answers`) and his
   next turn in the chat starts with a data-framed line per answer, told once and recorded with
   the turn. A tap on the chat's last turn, with nothing running, also starts the turn as the
   card's answer (`card_answer: "widget_allow"` with the widget's slug, from `WidgetApproval.tsx`
   through the transcript's `CoderAskContext`): the box writes *I allowed the widget
   falcon9-next-launch. Run it.* (or Don't), naming the widget by its slug, never its title,
   which a turn after outside text may have written, and marks the turn so the chat draws no
   bubble in the owner's voice (owner, 2026-12-28). So Dave carries on and runs what was just allowed; an older card answered
   later stays a tap (owner, 2026-12-28: he tapped Allow and nothing resumed). Best-effort: an
   answer is marked told when that turn reads it, so a turn that fails right after loses the line
   (the card still shows the answer).
7. **The tool says so** (`widget.tool` v4): the code cap is for code (data goes in `files` or the
   pad), and every save is tried first.

## 9. Open questions for the owner

1. **Limits.** Are 5 widgets / 3 watches per chat, 10 on the box, 1-minute floor and 48-hour
   expiry right? The 1-minute floor is about load: a fetch plus a short script is cheap, a
   Chromium render every minute is not, which is why renders wait for a viewer.
2. **Should a widget outlive its chat's retention?** Proposed: no, it goes with the chat.
3. **Should the push for a wake wait for Dave's answer** (like camera alerts, with the plain
   line as the fallback), or go out at once and let Dave follow up? Proposed: at once, since a
   plane near a pad is the case where a 30-second turn is too slow.
4. **Live pages later?** Deferred here. Revisit after W2 if tap-to-refresh plus a watch doesn't
   cover what the owner wants to see.

## 10. Prior art this leans on

- Observable Framework data loaders: the loader is the script, the page is its snapshot.
- Voyager and SkillCraft: agent-written code saved and reused by name after it ran once.
- Home Assistant `numeric_state` and Grafana alerting: fire on a crossing, hold, re-arm,
  cooldown, group.
- Huginn and n8n: deterministic polling with the expensive step (here, an LLM turn) only behind
  a condition.
- MCP Apps: a page that can only ask its host to run named tools, if live pages ever come.
