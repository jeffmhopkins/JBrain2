# Location assistant — tool catalog (reference)

> **Status:** Living · **Last verified:** 2026-12-30

Candidate AI-assistant tools, inline UI components, and automations for the Phase 7
**location** domain, so the assistant can answer questions ("what was Jeff's battery
last night at Walmart?"), show maps inline ("map of Jeff over the last week"), and
manage places — plus the proactive/analytics ideas we deliberately parked.

Produced by a multi-researcher brainstorm + an independent red-team pass (3 clusters).
This is a **reference list** — only the ✅ items are slated to build now
(see `docs/archive/LOCATION_ASSISTANT_PLAN.md`); 🟡/⛔ are recorded so we don't re-derive them.

## Status legend
- ✅ **DO** — build-ready, privacy-clean, no missing infrastructure.
- 🟡 **MAYBE** — valuable but needs a dependency, tuning, or an owner decision.
- ⛔ **DON'T** — firewall-crossing, surveillance-shaped, or an owner-deferred line.

## Cross-cutting invariants (apply to every location tool)
- **Full-owner only.** Location reads need `app.is_full_owner()`; a narrowed /
  `owner_scoped` session sees zero rows. Every chat turn runs narrowed
  (`session.read_context`), so the tools' wrapper (`locationtools._owner_only`) decides:
  the owner in a chat whose scopes hold `location` reads under their un-narrowed
  session, which still carries the chat's scopes, so person, device and place names from
  a domain the chat lacks stay out (`ToolContext.chat_session`,
  `locations._named_in_scope`); a chat without `location`, a sub-agent's empty scopes and any non-owner are
  refused before any read, in words (a failed observation, never a raise, which the
  model would read as "hit an internal error"). Until 2026-12-25 the wrapper checked the
  narrowed session itself and so refused every chat.
- **Names, not coordinates.** Tools return names / times / distances / render-only
  GeoJSON to the owner UI — never raw lat/lon into the model's text, never the
  `raw` jsonb / SSID metadata. The one exception is a Brain chat's `to_pad` file (below).
- **Raw fixes for analysis.** `location_history` and `location_query` take
  `to_pad: "<name>.csv"` (owner, 2026-12-28: "pull the raw locations and raw speeds from
  fixes ... analysis on like speeds during travel"; and a month's waits at one red light): every
  fix in the window goes to the chat's pad (`agent/pad_export.py`) as time (local, to the
  second), the phone's speed, course, accuracy, altitude and battery, and `gap_s` / `step_m`
  since the fix before; `location_query` adds `dist_m`, `east_m`, `north_m` from the saved
  place's center in whole meters, and a `radius_m` under the fence narrows it to one corner.
  Both take local days `from`/`to` (up to 31). The owner gate runs first, as for every read.
  **Latitude and longitude** (6 places) go in the file only for a turn holding no tool that
  leaves the box besides the offline `run_python` (a Brain chat): the owner chose raw
  coordinates over the names-only line for that case (2026-12-28). Brain's `widget` doesn't
  count as leaving in a turn without `web_fetch`, where a widget takes no sources
  (`widgettools.holds_web`); nor do the two staged NLM lookups, whose text is checked for a
  coordinate pair instead. Jerv, which holds the web,
  gets neither the coordinates nor `east_m`/`north_m` (an offset from a place whose address it
  can look up is a position), only `dist_m`. For the same turn, `position_gate.egresses` lets
  `run_python` carry a coordinate near the owner's fix (a filter on the corner they live by),
  since its sandbox has no network; every other egress tool, and run_python for any turn that
  holds one, is still checked. The tool's answer never holds a coordinate, and the sidecars tell
  the model never to write one into its reply. An export is a copy in the chat's pad, which is
  owner-only (migration 0323) but not behind the location firewall: it stays in that chat after
  the chat drops `location` or the fixes are deleted, until the pad file is. The phone saves a fix about every 2 s while
  moving (about 5,000 a day since 2026-12-25) and keeps every fix, so a pad file's 1 MB holds two
  to three days of the whole trail, or a month near one intersection.
- **Notes are the sole source of truth (#7).** No tool writes a fact or the
  `place_geofence` mirror directly; place authoring is an owner-approved note.
- **Egress only via owner-approved Proposal (#9).** Anything off-box is staged.
- **Three shared enablers** gate many items: the **person⇄device link** (#1), the
  **stay-point/trip segmenter** (#14), and a **proactive delivery channel** (the
  chat is pull-only today — nothing can be *pushed*). A **Timescale continuous
  aggregate** is the one infra add for trend rollups.
- **Cards only on request.** `location_history` and `location_query` attach the
  `location_map` card only when the model passes `show: true` (owner, 2026-12-25); a
  run that only needs the facts answers in words.
- **Stays are not gaps.** The trail splits only where the phone went quiet AND turned
  up more than `trail.STAY_RADIUS_M` away; the app reports sparsely while still, so a
  quiet stretch that ends in place is a stay. `location_history` lists the stays from
  `locations/visits.py` (the Location screen's own stays, 5 minutes or more; the phone goes quiet while it sits still, so a stay its fixes show
  for 2 minutes or more lasts until about a drive's length before the next fix, when that
  came within one 15-minute heartbeat), named by
  the saved place holding them, else the nearest shop on the on-box map (below), else
  the nearest town (offline), in the tool's prose and on the card above the folded legs
  list.
- **A stop keeps its real arrival.** The stays are found over the window's fixes plus the
  24 hours before it, so a stay already under way when the window opens is told from when it
  began ("since 05:46 (began before the window; …)"), never from the window's first fix. A
  phone sitting still can go quiet for hours, and the 12-hour window's first fix was told as
  the arrival, two hours late (2026-12-30). A stay that opens the record, with nothing in the
  look back, is "first seen …, maybe there earlier", with the silence before it; one that
  opens the look back itself is "there since at least …", a floor, with no silence claimed. A silence of
  over an hour inside a stay is told with its times.
- **Stop names come from a map kept on the box.** Server settings → The assistant → Map
  places downloads a US state's places from Overture Maps (`jbrain/mapplaces`, migration
  0385: `app.map_places` and `app.map_regions`, both owner-only). A stay off every saved place is told
  as "probably <name> (<street, town>)", from the place within 100 m of its center, with
  kinds that are usually a home office left out. The point is looked up on the box and never
  leaves it. The download sends only which public files to read and the byte ranges for the state's
  bounding box, starts only from the owner's tap, and is counted on the outside-calls
  screen as `overture-maps`. While it runs, the list route carries `progress` (the step,
  places read so far, and DuckDB's own share of the scan done), which the line draws as a bar;
  Overture gives no size up front, so there is no time-based estimate.
- **The place editor guesses the address under its pin.** Adding or editing a place (from
  Saved places or a long-pressed stop) shows "Address guess · Near <street, town>" from the
  same map places: the nearest one within 150 m whose street starts with a house number
  (`GET /api/locations/address-guess`, `SqlMapPlaces.nearest_address`), naming the business
  only when it isn't a home-office kind. Nothing shows when the state isn't downloaded or
  nothing numbered is close. Beside it, "Open in Google Maps" links the pin's point; only
  the owner's tap sends it to Google. Both follow the pin as it moves.

## The catalog

| # | Tool | Category | Status | Gate / why |
|--|------|----------|--------|-----------|
| 1 | Person⇄device link | Foundation | ✅ | unlocks "who"; note-authored fact via `entities.subject_id` |
| 2 | Repo reads trio (nearest-fix / latest-place / dwells) | Foundation | ✅ | powers most reads |
| 3 | `location_map` view | Component | ✅ | gap-aware, downsampled, proxy tiles |
| 4 | `place_card` view | Component | ✅ | owner-gated visit stats |
| 5 | `where_was_i` / `where_is` | Core read | ✅ | place/address only |
| 6 | `location_query` (battery@Walmart) | Core read | ✅ | aggregate + place name |
| 7 | `location_history` (map of X) | Core read | ✅ | downsample + gap-split |
| 8 | `time_at_place` / nights-away | Core read | ✅ | local-calendar, clamped dwells |
| 9 | `find_when_at` | Core read | ✅ | fail-closed place resolve |
| 10 | `device_status` / `battery_lowwatch` | Core read | ✅ | read-only flags |
| 11 | `home_status` | Core read | ✅ | current state + freshness |
| 12 | `nearby_now` (KNN) | Core read | ✅ | bounded-radius KNN |
| 13 | `save_place` (geofence-from-here) | Core write | ✅ | stages owner place-note Proposal (#7) |
| 13a | `where_are_my_tiles` | Core read | ✅ | the owner's Tile trackers; names + times, no card |
| 14 | Stay-point / trip segmenter | Analytics | 🟡 | a first cut ships as `locations/visits.py::segment` (the Location screen and `location_history`); the full SQL `segments` primitive is still deferred (L5) |
| 15 | `commute_summary` | Analytics | 🟡 | needs ≥N distinct days |
| 16 | Distance / time trends | Analytics | 🟡 | continuous-aggregate migration |
| 17 | `mode_of_transport` | Analytics | 🟡 | p50/p85 + glitch reject |
| 18 | Presence heatmap | Analytics | 🟡 | dwell-weighted, coarsened |
| 19 | Rhythm punchcard / first-last-seen | Analytics | 🟡 | "no data" ≠ "not present" |
| 20 | Place discovery + `geofence_from_pattern` | Analytics | 🟡 | DBSCAN; proposes note (#7) |
| 21 | `who_was_with` / co-location | Analytics | 🟡 | needs #1; sustained + gated |
| 22 | Unusual-day anomaly (pull) | Analytics | 🟡 | baseline/variance guard |
| 23 | Territory hull + coverage report | Analytics | 🟡 | pair with confidence |
| 24 | `note_location` | Cross-domain | 🟡 | display-only; dual-scope if health/finance |
| 25 | `errand_check` | Cross-domain | 🟡 | dual-scope + privacy gate |
| 26 | `note_here` | Cross-domain | 🟡 | fail-closed name, no coords |
| 27 | Place-arrival surfacer | Proactive | 🟡 | needs push channel |
| 28 | Reminders-by-place | Proactive | 🟡 | conditional "not home by 10pm" → ⛔ yet |
| 29 | Nightly/weekly digests | Proactive | ✅ | pull artifact, no push needed |
| 30 | Went-dark / low-batt / flapping | Proactive | 🟡 | flapping → radius-correction Proposal |
| 31 | App-open presence chip + tone | Proactive | ✅ | assistant context only; the app-open toast was retired 2026-12-23 |
| 32 | Arrival briefing | Proactive | 🟡 | pull-only; push variant gated |
| 33 | `life_replay` | Wild | 🟡 | grounded; own-devices co-location only |
| 34 | Predictive departure nudge | Wild | ⛔ yet | push channel + opt-in + Proposal |
| 35 | Route clustering / CoG drift / wiki pages | Wild | ✅ (Phase 6) | rides the wiki, not built yet |
| 36 | `place_spend` (finance × location) | Cross-firewall | ⛔ | E2 forbids; needs sanctioned primitive |
| 37 | `health_place_correlation` | Cross-firewall | ⛔ | most-protected domain; near-permanent |
| 38 | Device provisioning via agent | Sensitive | ⛔ | keep owner-only UI |
| 39 | Proactive anomaly auto-alerts | Surveillance | ⛔ | keep anomaly pull-only |
| 40 | `create_location_note` (auto-author) | #7 line | ⛔ | events-only; the owner-deferred line |

**Tally:** ✅ 15 · 🟡 19 · ⛔ 6 (5 hard + 1 "yet"). **Build-now spine:** 1–13, 29, 31
(the item-14 segmenter was deferred to the analytics tier — see
`../archive/LOCATION_ASSISTANT_PLAN.md`; 35 is ✅ but Phase-6-gated).

## Per-tool notes (red-teamed)

Each line: the build approach + the single most important mitigation the red-team folded in.

### Foundations & components (✅)
- **1. Person⇄device link.** `device.yaml` gains an `operatedBy` ref→person predicate, authored only via an owner note (never the LLM); the Device entity hard-links to its OwnTracks subject through the existing `entities.subject_id`; `SqlDeviceRepo.linked_person(ctx, subject_id)` joins it under RLS. *Mitigation:* a note-authored fact, invisible to non-full-owner sessions — closes the "Jeff" gap without an LLM-writable human↔track join.
- **2. Repo reads trio.** `nearest_fix` (±max-gap, returns `gap_seconds`), `latest_place` (from current `geofence_state`), `dwells` (enter→exit pairing, clamps open intervals, drops non-positive). *Mitigation:* `nearest_fix` surfaces the gap so no tool reports a stale fix as a real position.
- **3. `location_map` view.** Register in `views/registry.tsx` reusing `leafletMap.ts` (tiles via `/api/tiles`); gap-aware trail + ~2k-point downsample. *Mitigation:* coordinates live only in render-only slots.
- **4. `place_card` view.** Name + mini-map + address + last-visited/visit-count + note-sourced entity chips; stats omitted when not full-owner. *Mitigation:* derived stats owner-gated; chips note-sourced (no invented neighbors).

### Core reads (✅)
- **5. `where_was_i` / `where_is`.** Resolve subject (default owner device via #1) → `nearest_fix`/`latest_place` → on-box reverse-geocode + nearest place → prose + single-pin map; flags stale fixes. *Mitigation:* place/address only; coords confined to the map slot.
- **6. `location_query`.** Resolve `place`→fence (mirror, else on-box geocode) → `fixes_within(... ST_DWithin)` → **aggregate** (count, battery min/last, mean accuracy) + place name + map. *Mitigation:* place owner-gated, radius/window clamped, answer is aggregate-with-name.
- **7. `location_history`.** `fixes(...limit)` → downsample + gap-split → summary + trail map. *Mitigation:* downsample/gap-split before the payload crosses the wire.
- **8. `time_at_place` / nights-away.** Sum clamped `dwells`; nights bucket Home-fence dwells by the owner's local civil date (DST-safe). *Mitigation:* validated dwell-pairing on a local calendar.
- **9. `find_when_at`.** Resolve place→fence (ambiguous → ask), last-visit (owner tz) + frequency over a capped window; "no recorded visits" when none. *Mitigation:* fail-closed fence resolution.
- **10. `device_status` / `battery_lowwatch`.** `device_activity` + `DeviceRepo.list` + #1 labels; staleness/low as enum flag tones in a table. *Mitigation:* strictly read-only — flags are computed, never persisted.
- **11. `home_status`.** Per-subject `latest_place` cross-checked against `device_activity` freshness, person-labeled. *Mitigation:* current state + freshness, so an old fix is never "is here now"; hardest full-owner gate.
- **12. `nearby_now`.** Bounded-radius `ST_DWithin`/`<->` KNN over fences + past-stay clusters, name+distance only. *Mitigation:* GiST-indexed bounded KNN — no whole-table scan, no coordinate dump.
- **13. `save_place`.** `mutate` tool, full-owner; resolves current position → **stages a place-note Proposal** (owner approves text + `{center,radiusMeters}`) → ingest → extraction → `project_place_geofences`. The projector reads the fence straight off a saved-place note's own sentence when the Place has never had a `geofence` fact (any status, so a correction that retracts one stays retracted) and the note's name is the place's, or the place's name cut at a word. Only the owner's own notes count (provenance human, agent or owner_correction, never an intake stranger's), in the place's own domain (on the owner's box it wrote loose `geofence.radius` / `coordinates` facts instead, 2026-12-24), and the `geofence_sweep` picks up such a place within 15 minutes. The Location screen's *Add place* writes the same sentence. *Mitigation:* never a direct fact/mirror write (#7); no sub-agent can plant a place.
- **13a. `where_are_my_tiles`** (`docs/plans/TILE_TRACKERS_PLAN.md`). Each linked Tile's newest visit in `app.tile_sightings`: which listener heard it (box or phone), how long ago, whether it is in range now, and the place, named the way a stop is (saved place, else the map's nearest door as a guess, else the nearest town). Text only, so there is no card to opt out of. *Mitigation:* the owner's own Tiles only; a `subject` is refused for Jerv; never a coordinate.

### Analytics (🟡 tier — segmenter deferred)
- **14. Stay-point/trip segmenter (🟡 deferred — L5).** A first cut is `locations/visits.py::segment` (stays within 75 m for 5 minutes or more, in Python over the fixes), shared by the Location screen and `location_history`. The SQL primitive below is not shipped (see `../archive/LOCATION_ASSISTANT_PLAN.md`). Intended design: `segments(...accuracy_gate, roaming_radius, min_dwell, max_gap)`: accuracy-gate, sessionize with `lag` distance + gap-split, label stays vs in-transit with confidence. *Mitigation:* gate + gap-split in the base CTE so dependents inherit clean segmentation.
- **15–23 (🟡).** commute_summary (≥N distinct days), distance/time trends (continuous aggregate), mode_of_transport (p50/p85 + glitch reject), presence heatmap (dwell-weighted, coarsened), rhythm punchcard ("no data"≠absence), place discovery + geofence_from_pattern (DBSCAN, proposes a note), who_was_with/co-location (sustained + gated, needs #1), unusual-day anomaly (baseline/variance guard, pull-only), territory hull + coverage report (pair every extent with confidence).

### Cross-domain (🟡)
- **24. `note_location`** (display-only; dual-scope if the note is health/finance). **25. `errand_check`** (dual-scope + privacy gate on health appointments; dwell-gated). **26. `note_here`** (fail-closed name-or-unknown, no coords).

### Proactive (✅ pull + 🟡 push-gated)
- **29. Nightly/weekly digests (✅).** SYSTEM_CTX scheduled `compile_place_digest` (seeded like 0064) reads geofence events → a pull artifact in the Locations tab. *Mitigation:* full-owner read, idempotent, only place names.
- **31. App-open presence chip + tone (✅).** On chat open, pull the owner's own latest place; optional coarse "currently at: <place>" in ephemeral session context. *Mitigation:* owner reading own location; never volunteers location into exportable output.
- **27, 28, 30, 32 (🟡).** Place-arrival surfacer, reminders-by-place, went-dark/low-batt/flapping (flapping proposes a radius-correction note), arrival briefing — all need the **proactive delivery channel** (or stay pull-only); the "not home by 10pm" conditional additionally needs an **absence detector** (⛔ yet).

### Wild
- **33. `life_replay` (🟡).** On-demand grounded day narrative, citation-backed, ephemeral; co-location limited to the owner's own devices. **34. Predictive departure nudge (⛔ yet).** Push + standing predictive watch — needs a push channel + per-routine opt-in + Proposal-staged outbound. **35. Route clustering / CoG drift / wiki place-pages (✅, Phase-6-gated).** Ride the wiki authoring path (#7), sequenced after the wiki lands.

### Don't (⛔)
- **36. `place_spend`** (finance × location) — E2 forbids fanning one firewall into another; needs an owner-sanctioned cross-domain read primitive first. **37. `health_place_correlation`** — strictly stronger; most-protected domain; near-permanent don't. **38. Device provisioning via the agent** — keep credential minting in the owner-only UI. **39. Proactive anomaly auto-alerts** — keep anomaly pull-only. **40. `create_location_note`** (auto-author from transitions) — the owner-deferred #7 line; transitions stay events-only.
