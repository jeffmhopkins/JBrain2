# Recipes: saved fetch-and-draw jobs, refresh with one tap, and watches that wake only on change

> **Status:** Scheduled · **Last verified:** 2026-12-26 · **Waves:** R0◻️ R1◻️ R2◻️ R3◻️ R4◻️

On 2026-12-26 the owner had Dave (jerv's Research persona) watch the airspace around SLC-4E
before a Falcon 9 launch: two tail numbers, a radius sweep on the free adsb.lol feed, and a map
card (coastline, aircraft pointed along their track, the four closest with photos and a risk
line) kept current every few minutes. It worked, and it was slow: each refresh was about 26
tool steps, and a 15-minute reminder turn redid all of them. The owner then asked for "a way
for a dynamic page to be written or hosted and screenshots recaptured at will", for a single
"recapture" command, and for scripts that "wake himself if a plane is too close", with one
condition: **generic building blocks, not dedicated tools**.

This plan answers with one object, the **recipe**, and two ways to run it besides asking Dave:
a tap on its card, and a schedule (a **watch**). The owner chose to plan all three together on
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

A **recipe** is a saved, per-chat job with three parts:

1. **Sources.** A short list of literal GET URLs, fixed when the recipe is saved.
2. **Code.** A Python snippet that reads the fetched bodies (and, if it wants, the chat's pad)
   and prints one result: values, optional HTML for a card, and an optional alert signal.
3. **View** (optional). A `canvas` scene the result's HTML re-renders in place.

Three things run a recipe, and **none of them is an LLM turn**:

- **Dave**, with one tool call (`recipe run`), which replaces the 26 steps.
- **The owner**, with the card's Refresh button.
- **A schedule**: a **watch** runs the recipe every 1 to 60 minutes until it expires. The box,
  not the script, decides whether a result is worth a phone push, or worth waking Dave.

Dave writes recipes; nothing about them is flight-specific. The same object covers "a card of
the tide table that refreshes", "tell me when this product is back in stock", "wake me if the
creek gauge passes 6 ft", or "redraw the launch countdown every minute". With recipes, the
dedicated `flight_track` tool (PR 2931) becomes optional: Dave can script the free ADS-B feed
himself.

### What a recipe is not

- **Not a network for the sandbox.** The api fetches; the sandbox stays offline (section 4).
- **Not a live web page.** A recipe's card is a PNG re-rendered when the data changes. A page
  that redraws itself in the PWA (idea 4 in the thread) is deferred; if it is ever built, the
  page asks the box to run a named recipe over `postMessage` and never fetches anything itself
  (the MCP Apps pattern).
- **Not a new store.** State between runs lives in the chat's pad (`run_python` with
  `pad: true` already loads and saves it) and in the watch's last-result row.
- **Not a fourth scheduler.** A watch is a `chat_reminders` row of a new kind, beside
  `reminder` and `task`.

## 3. Data model sketch

`chat_recipes` (new table, RLS like `chat_reminders`, domain stamped from the chat):

| column | notes |
|---|---|
| `id`, `session_id`, `domain`, `created_at`, `updated_at` | session-scoped, firewalled by domain like the chat's artifacts |
| `name` | short, unique in the chat (`airspace-sweep`) |
| `sources` | JSON list of `{name, url}`; at most 6; literal, `https://` only, public hosts only |
| `code` | the Python snippet, at most 20 kB |
| `pad` | bool: whether a run loads and saves the chat's pad |
| `scene_id` | nullable: the `canvas` scene a run re-renders |
| `alert_template` | nullable: the box's words for an alert, with `{field}` slots (section 6) |
| `approved_by_owner_at` | set when the owner's own turn saved it, or the owner approved the card |
| `last_run_at`, `last_ok_at`, `last_error`, `last_result` | the newest run, shown on the card and in Tasks |

A watch is a `chat_reminders` row with `kind = 'watch'`: `recipe_id`, `every_seconds` (floor
60), `expires_at`, and the alert state (`alert_state`, `alert_since`, `last_push_at`,
`last_wake_at`, pushes and wakes today, failures in a row). Each run writes a line to the run
log (`agent/runlog.py`) so a quiet watch is still auditable.

### The script's contract

A run hands the sandbox `sources/<name>` (the fetched bodies, as files on the input desk,
`agent/sandbox_inputs.py`), `meta.json` (each source's status, size and `fetched_at`), and the
pad if asked. The last line printed is one JSON object:

```json
{"html": "<svg>…</svg>", "values": {"closest": "N100DZ", "dist_nm": 12.0},
 "as_of": "2026-12-26T20:23:10Z",
 "alert": {"level": "wake", "key": "N100DZ", "fields": {"tail": "N100DZ", "dist_nm": 4.1}}}
```

`html` re-renders the bound scene. `as_of` is the data's own time (from the feed), never the
render time; without it the card shows the oldest `fetched_at`. `alert.level` is `none`,
`push` or `wake`; `key` names the thing that crossed (one plane, one product), so two planes
crossing are two alerts and one plane staying close is one.

## 4. Security: nothing a recipe computes ever reaches a URL

`web_fetch` is a deliberate exception to invariant 9 (`reference/ASSISTANT.md`, "Controlled
egress only"): it runs directly because jerv's Research persona holds no owner data. A sandbox
that can fetch breaks that, because a script that builds its own URL can carry anything it
loaded out in the path or query, and an allowlist of hosts doesn't help
(`api.adsb.lol/v2/point/<anything>` still carries bytes). So:

1. **The sandbox never gets a network.** The api fetches the sources before the code runs,
   through `WebFetcher.fetch_bytes` and its per-hop SSRF guard, the same path `fetch_image`
   uses. The direct tier only: no reader, byparr, Tavily or browser on a schedule.
2. **URLs are literal and fixed at save.** No templating, no slots filled from the pad or a
   previous result. Changing a source is re-saving the recipe. With that rule, what a run loads
   (pad, artifacts) cannot change what leaves the box, so loading the pad stays allowed.
3. **Only the owner's own turn saves sources outright.** Any other turn (a watch's woken turn,
   a reminder, a turn seeded by outside text, `loop.outside_seed`) gets an approval card that
   lists the exact URLs, the same "approve what leaves the box" idea as the egress Proposal.
   The owner's location is never put into a URL unless the owner typed it.
4. **Bounded fetches.** JSON or text only, at most 2 MB a source, per-host throttling
   (`host_throttle`), a per-run wall clock, one run per recipe at a time (taps coalesce).
5. **Fetched text never steers Dave unescaped.** Alert words come from `alert_template` with
   fields cleaned (letters, digits, `.-_ `) and capped at 40 characters each; a woken turn sees
   the result as data inside the boundary (`briefs.neutralize_boundary`), runs with the
   unattended tool set (no new watches or recipe sources without the owner), and is marked
   outside-seeded.
6. **Firewalls stay put.** No RLS-scoped domain data is loaded into a recipe from a chat that
   can't see it; the row carries the chat's domain; `chat_recipes` gets its RLS isolation test.

## 5. Refresh

A card made from a recipe (`canvas` scene with a `recipe_id`) shows:

- **"Data as of 3:23 PM"** from `as_of`, turning grey and saying "stale" once it is older than
  twice the watch's cadence (or 15 minutes with no watch), on the client clock, so a card never
  looks live when it isn't.
- **A Refresh button**: `POST /api/agent/recipes/{id}/run`. It runs the recipe and re-renders
  the scene with no LLM turn, and the card swaps in the new picture in place, the same way
  live cards already show current state (`frontend/src/agent/views/liveList.ts`).
- **A watch line** when a watch runs it: "Watching every 2 min until 6:15 PM" with Pause.

Dave's side is `recipe run <name>`: one step, and its result is the values and the new
picture, so he can still talk about what changed.

Renders cost a Chromium page in `htmlrender` (1 GB limit). A scheduled run re-renders only
when the HTML changed **and** the card was viewed in the last 10 minutes or an alert fired;
otherwise it records the result and renders on the next view or tap.

## 6. Watches and the alert rules

A watch runs its recipe on a schedule. Each run's `alert` goes through a small state machine
the box owns, the pattern Home Assistant (`numeric_state`) and Grafana alerting converge on:

- **Fire on the crossing.** A key goes from `none` to `push` or `wake`; staying there doesn't
  fire again.
- **Hold for N runs** (default 1, Dave may set 2 or 3) before firing, so one noisy reading
  doesn't ping.
- **Re-arm after it clears** for 2 runs in a row.
- **Cooldown** of 10 minutes per key, and daily caps per watch: 12 pushes, 4 wakes.
- **Roll-up**: several keys crossing in one run are one push.

Two levels:

- **Push**: the box sends the templated line ("N100DZ 4.1 nm from the pad, 3,500 ft") to the
  phone. No LLM.
- **Wake**: the push goes out, and Dave gets one turn in the chat with the result and what
  changed since the last run, run the way camera alerts are (`agent/camera_alerts.py`: one at a
  time, the box-wide turn cap, a wall clock, fails open to the plain line). Dave can answer,
  update the card, or adjust the watch.

**Limits (proposed, open for the owner, section 9):** 5 recipes and 3 watches per chat, 10
watches on the box; every 1 to 60 minutes; each watch expires within 48 hours (Dave sets it
from the task, "launch plus one hour"); created outright only in the owner's own turn.

**No silent death.** Three failed runs in a row send one push ("Airspace watch stopped:
adsb.lol answered 503") and the watch keeps trying at a slower pace until it expires; the
card and the Tasks row show the last error. A watch running when the box restarts resumes on
the next tick; one whose `expires_at` passed while down ends with one push saying so.

## 7. Where the owner sees and controls it

All of it is in the PWA (CLAUDE.md non-negotiable 10):

- **In the chat:** the recipe card (section 5) and a small receipt when a watch is set ("Every
  2 min until 6:15 PM · pushes when a plane is inside 10 nm · Pause · Stop").
- **Tasks page:** a *Watching* section beside *Upcoming* (`frontend/src/tasks/Upcoming.tsx`):
  one row per watch with its chat, cadence, expiry, last run, pushes and wakes today, last
  error, and Pause and Stop.
- **Debug API:** `GET /api/debug/recipes` and `/watches` (read-only) so a session can see why a
  watch did or didn't fire without asking the owner.

The mocks are `mocks/recipes/` (three card layouts and three Tasks layouts to pick from, plus
the watch receipt and the push). The owner picks before R2 starts.

## 8. Waves

- **R0, owner picks the mocks.** Card A/B/C and Tasks A/B/C in `mocks/recipes/`.
- **R1, the recipe.** Migration for `chat_recipes` with its RLS policy and isolation test; the
  `recipe` tool for jerv (`save`, `run`, `list`, `delete`; `save` from a non-owner turn returns
  an approval card); the api-side fetch onto the sandbox desk; the result contract; binding a
  `canvas` scene and re-rendering it; the run log. Tests: the exfiltration boundary (no URL is
  built from a run, a non-owner save asks, non-public hosts are refused), the contract's error
  cases, and a recipe run against a faked feed end to end. jerv's prompt and tool description
  teach "save a recipe once a fetch-compute-draw loop repeats".
- **R2, refresh.** The run route, the card's Refresh button, *Data as of* and stale state, tap
  coalescing, render-only-when-viewed. Built to the chosen card mock.
- **R3, watches.** `kind = 'watch'` on `chat_reminders`; the worker's watch lane; the alert
  state machine with hold, re-arm, cooldown, caps and roll-up; push and wake (the wake through
  the camera-alerts runner pattern); the dead-man push; the chat receipt. Tests: every state
  transition, caps, expiry, restart, and a woken turn that cannot add sources.
- **R4, Tasks and sign-off.** The *Watching* section to the chosen mock, the debug routes, and
  an on-box run of a real watch (the airspace sweep, or whatever the owner is watching that
  day) with the owner.

## 9. Open questions for the owner

1. **Limits.** Are 5 recipes / 3 watches per chat, 10 on the box, 1-minute floor and 48-hour
   expiry right? The 1-minute floor is about load: a fetch plus a short script is cheap, a
   Chromium render every minute is not, which is why renders wait for a viewer.
2. **Should a recipe outlive its chat's retention?** Proposed: no, it goes with the chat.
3. **Should the push for a wake wait for Dave's answer** (like camera alerts, with the plain
   line as the fallback), or go out at once and let Dave follow up? Proposed: at once, since a
   plane near a pad is the case where a 30-second turn is too slow.
4. **Live pages later?** Deferred here. Revisit after R2 if tap-to-refresh plus a watch doesn't
   cover what the owner wants to see.

## 10. Prior art this leans on

- Observable Framework data loaders: the loader is the script, the page is its snapshot.
- Voyager and SkillCraft: agent-written code saved and reused by name after it ran once.
- Home Assistant `numeric_state` and Grafana alerting: fire on a crossing, hold, re-arm,
  cooldown, group.
- Huginn and n8n: deterministic polling with the expensive step (here, an LLM turn) only behind
  a condition.
- MCP Apps: a page that can only ask its host to run named tools, if live pages ever come.
