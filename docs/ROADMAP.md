# JBrain2 — Roadmap

> **Status:** Living · **Last verified:** 2027-01-01

Each phase ends with something used daily. Phases 1–4 make it a daily phone
companion; 5–6 add the self-organizing wiki; 7 extends to family and devices.

## Status

**Phases 0–4 and the Phase 5 workflow engine are shipped.** Notes,
ingestion/search, the v3 note→graph analysis pipeline (extract → Integrator →
arbiter), and the personal agent (tool-calling loop, Tier-A memory,
Proposals/review inbox, external connectors, the Full Brain chat surface) are all
live; lists and appointments ship with it. The **Phase 5 workflow engine** —
`events`/`triggers`/`pipelines`/`actions`/`runs`, the scheduler, the unified
run-log, and the non-breaking cutover of ingest/integration/consolidation onto the
engine — is also live, with reflexion-in-the-live-turn (Loop 1) and the recurring
self-heal reconcilers. The note-analysis calibration
evals (`docs/archive/CALIBRATION_LOOP.md`) run as a CI quality guard. The build records for
the agent and the v3 pipeline are archived under `docs/archive/` (`ASSISTANT_PLAN.md`,
`INTEGRATOR_PLAN.md`, `CUTOVER_V1_REMOVAL.md`).

**Phase 5 is complete** (the build record is archived at
`docs/archive/PHASE5_COMPLETION_PLAN.md`). The self-improvement Loops 2–4 (skill
learning, durable-knowledge promotion, prompt/tool self-edit) and their eval/promotion
harness were **removed** — only Loop 1 (reflexion) shipped and remains. The
not-yet-built hygiene sweeps are carried into the Phase 6 section below.

**Inline approvals** ✅ (`docs/archive/INLINE_APPROVALS_PLAN.md`, migration 0130): Proposal
approval moved from the side panel **into the conversation** (variant D,
`docs/mocks/inline-approvals/`) — per-leaf approve / decline-with-reason / correct-in-place
and a single Enact that **returns a consolidated, server-authored outcome to the assistant
so it follows up** (the former "deferred concept" in `FullBrainSurface.tsx`). The panel
remains for browsing older / cross-session proposals.

**Report share links** ✅ (`docs/archive/RESEARCH_SHARE_LINKS_PLAN.md`, migration 0150, GUI
variant B): the owner mints a public, revocable, no-login link to one research report or a whole
folder; anyone opens it at `/share/<token>`. The read is a dedicated RLS scope
(`research_reports_share`) over an empty-scope share context — the token resolves a pin, the
database decides what's visible — and the public `/api/research-share` router is rate-limited,
`no-referrer`, and `noindex`.

## Phase 0 — Foundation ✅ Shipped

Compose stack boots end to end. Caddy with TLS on the public domain. Postgres
(TimescaleDB-HA image) with Alembic migrations. FastAPI healthcheck. PWA shell
installable on a phone. **`install.sh`** bootstraps barebones Ubuntu (Docker +
deps, secrets, domain + LLM key prompts) and prints the **owner key** —
owner-key auth with device sessions, `jbrain reset-owner-key` recovery.
**Supervisor container** with stack status, restart, and live log streaming
into a minimal Ops screen. `subjects` / `principals` / `domains` tables with
**Row-Level Security wired and tested**. CI (lint, typecheck, tests) plus
image publishing to GHCR (stable on tags, edge on green main). Backup script:
nightly `pg_dump` + blob-volume sync, restore procedure tested once before
any real data exists.

**Exit:** a fresh Ubuntu VM reaches a running, TLS-served stack via
`install.sh` alone; login works with only the printed owner key; the stack
can be restarted and logs tailed from the PWA; a restore from backup has been
performed successfully; RLS tests prove domain isolation.

## Phase 1 — Notes ✅ Shipped

Note capture via the approved omnibox home (morphing Entry/Medical/
Financial segments, message-send model, day-grouped transcript stream);
attachments (content-addressed storage); offline capture with an
IndexedDB outbox and idempotent sync; card-launcher navigation; dual
theming with Settings. Server updates ship via `jbrain update`
(build-from-source: backup → git pull → rebuild → migrate → restart) and
the Ops screen's one-tap "Update", which drives the same sequence
through a supervisor-spawned detached updater container.

**Exit:** daily note capture from the phone is habitual, including
offline; `jbrain update` carries a running install forward across a
schema migration.

## Phase 2 — Ingestion & search ✅ Shipped

Postgres job queue (SKIP LOCKED, backoff, stale-job reaper) + worker loop
with automatic backfill; the attachment analysis dispatcher (text/PDF
chains, OCR seam for P3); paragraph/section chunking with RLS-firewalled
chunks; embeddings via the `embed` container (bge-small-en-v1.5 384-dim on
the 4GB box — model is an env var, re-embed is a planned migration for the
32GB upgrade); hybrid search (dense + FTS, RRF k=60) with FTS-only degraded
fallback. UI: bounded mode-scoped home stream with swipe action rail and
indexing chips, passage-first Search screen with match badges, the
Note/Analysis note view, note edit/delete/move-domain, capture-location
setting.

**Exit:** search reliably beats manual scanning; retrieval quality validated
by hand before any LLM consumes it.

**Scheduled — agent-conversation ingestion** (build plan:
`docs/plans/AGENT_INGEST_CONVERSATION_PLAN.md`, waves W1–W5): the Phase 3 pipeline
(extract → Integrator → arbiter → apply) is replaced by **the ordinary agent
conversation** with the note as turn 0 — one agent, no separate ingest path. The agent
writes the graph through tools and every call surfaces as an expandable "entity
modified" chip; correction is a reply, not a review card. **The unified review inbox
this phase shipped is retired with it** (redirect in W2, delete in W5), along with the
confidence-split review gate, the question queue, the I5 sensitive hold and correction
notes as a separate path. Notes gain a frozen original body plus appended clarification
blocks, which keeps the graph re-derivable from notes alone. Adds `owner_prefs`, a
standing-instructions document injected into every note conversation. W4 finally builds
what has never existed — **a graph rebuild that keeps the notes** — which is the
acceptance instrument, the cutover tool and the rollback lever at once. Risks accepted
at ratification are listed in the plan; the load-bearing one is that intake is
third-party text and the agent now holds write tools, so `ASSISTANT.md` #10 is retired
rather than amended.

## Phase 3 — Analysis ✅ Shipped

LLM adapter (OpenAI-compatible, on-box models; the Anthropic and xAI providers it first
shipped with were removed 2026-12-19). Fact and entity extraction on
ingest, with citations to chunks. Supersession chains, newest-wins with
review flag. Entity pages. The **unified review inbox** ships here.

**Exit:** new notes produce reviewable facts/entities with correct citations;
conflicts surface and resolve in the inbox.

*Deferred — fuller entity-correction (later analysis-hardening pass):* the
linking and conflict-surfacing half ships in Phase 3 — declared-name aliasing,
collision → `merge_proposal`, `distinct_from` enforcement, attribute-collision
cards, and the mixed-domain citation firewall. The inverse — **splitting an
over-merged entity** (an attribute collision as a hidden two-people signal →
`split_proposal`, with provenance-based re-partition of the entity's
mentions/facts into the new identity) and **alias-detach** (removing a
wrongly-attached name and re-resolving the mentions it linked) — is left for a
later pass; the merge machinery's reversible-effects pattern is the model to
mirror. Bare-first-name retro-recheck and layer-3 `distinct_from` are **not on
the path** — they would only matter under same-name entity coexistence, which
was evaluated and **rejected** (docs/reference/ANALYSIS.md "Same-name coexistence"): the
conservative exact-collision → review card is the correct, safer answer for a
single user, so the human-initiated split above is the only entity-correction
worth building.

## Phase 4 — Personal agent & structured records ✅ Shipped

Tool-calling agent (search, read notes/entities/facts, lists, appointments)
with phone chat UI. `lists` / `list_items`. `appointments` with
note-extraction proposals and a read-only ICS feed.

**Exit:** the agent is the default way to ask "what do I know about X" and
manage lists/appointments from the phone.

## Phase 5 — Workflow engine ✅ Shipped

Generalize the hardcoded ingest pipeline into `events` / `triggers` /
`pipelines` / `actions` / `runs`, with a scheduler and run-log UI. The engine,
scheduler, run-log, cutover, reflexion-in-the-live-turn, and the self-heal
reconcilers all shipped (build record in
`docs/archive/PHASE5_COMPLETION_PLAN.md`). The carried-forward items below all
landed or were deliberately seamed/deferred. The self-improvement Loops 2–4 and
their eval/promotion harness were **removed** (only Loop 1 / reflexion remains).

**Carried forward from Phases 3–4** (deferred deliberately, picked up here):

- **`extraction_truncated` review card** — CLOSED by deletion, not by building it.
  `integrate_note` is gone (`AGENT_INGEST_REWRITE.md` R4), and the producer that
  reads notes now reports a clamped reading to the agent in the tool's own result and
  to the owner in the note's thread — one channel, no card. The card itself survives
  for the EMR importer, which has no agent to report to.
- **`integration_run` + `resolution_pin` tables** — CLOSED by deletion. Both shipped
  and both went with the Integrator in R4 (migration 0200 drops `resolution_pin`);
  the agent conversation's own run is already in `app.runs` under `kind='agent'`.
- **N14 owner-ahead ordering** — `backfill_pending_integration` is oldest-first
  by `created_at`; the `provenance` column exists but isn't wired into the sort,
  so untrusted-origin notes aren't yet processed behind owner notes.
- **Agent-loop maturation** — auto-wire reflexion into the default turn,
  surface `job_enqueued` for deferred/long tools, and add the `.tool`
  version-bump CI guard (mirroring the `.prompt` guard).

**Scheduled-task migration [note]:** by this phase, find every periodic or
swept task that today runs as an ad-hoc boot self-heal or hardcoded handler —
**predicate consolidation** (the `consolidate_predicates` action,
docs/reference/entity.md), entity hygiene, merge proposals, summary re-embedding, tag
consolidation, and the nightly wiki build — and move them onto the engine's
`events → triggers → pipelines → actions → runs`, defined as data. Each must be
**on-demand ("emergency") triggerable**: a sweep becomes a run-logged action a
human can fire immediately from the Ops/review surface, not a service restart.
The actions are built first (they work as enqueued jobs today); this phase only
gives them their scheduled and manual triggers.

**Exit:** ingest and a scheduled job run as user-defined pipeline
definitions; failures are diagnosable from run logs alone.

## Phase 6 — Wiki — In progress (build plan: `docs/plans/PHASE6_WIKI_PLAN.md`)

The LLM-maintained wiki, and **only** the wiki. Waves A–C are shipped: wiki
index (article summaries + embeddings) ✅; incremental nightly builder — delta
facts → index match → triage (update/create/split/merge) → targeted rewrites
with enforced citations → versioned revisions ✅; editorial config (style guide,
citation requirements, per-type guides) as data ✅; split/merge approvals via
the review inbox ✅; read-only wiki UI with citation cards ✅; "Discuss this
article" correction-note loop (Talk) ✅; a living, search-first landing with
search extended to include articles ✅. Remaining: Wave D — re-enable the
nightly schedules, grounding-gate tuning, purge→rebuild. See the detailed build
plan for the data model, the four engine actions, the writing-style spec, the
firewall design, and the fulfilled cross-stream contract
(`docs/archive/PHASE6_WIKI_GRAPH_CONTRACT.md`).

**Exit:** a day of notes updates only the affected articles overnight, every
claim cites a note, and corrections happen by out-arguing the wiki with a
correction note.

## Phase 6 follow-ons — Shipped (build records under `docs/archive/`)

Each shipped as its own multi-wave plan. *(The self-improvement Loops 2–4 once
listed here — skill learning, durable-knowledge + predicate-canon promotion, and
prompt/tool self-edit — and their eval/promotion harness were removed, not
deferred.)*

- **Wiki health sweep (`wiki_lint`)** ✅ (`archive/WIKI_LINT_PLAN.md`) — the "third
  leg" alongside ingest and query: a corpus-wide wiki HEALTH audit as a fifth in-code
  sweep `ActionSpec`, read-only against the wiki. Wave A (deterministic no-LLM checks +
  optional index re-dirty, migration 0119); Wave B (the LLM contradiction/stale-claim
  review cards + a separate lint budget, migration 0120). **Enabled on the nightly
  schedule by migration 0121** (04:00, after the re-enabled builder refresh/prune);
  still Ops-fireable on demand.
- **Hygiene sweeps** ✅ (`archive/HYGIENE_SWEEPS_PLAN.md`) — `entity_hygiene`,
  `reembed_stale`, `tag_consolidate` engine actions on the Phase-5 sweep pattern,
  seeded disabled + Ops-fireable (migration 0066).
- **Sub-agent spawning** ✅ (`archive/SUBAGENT_SPAWNING_PLAN.md`,
  `archive/SUBAGENT_FEEDING_WAVES_PLAN.md`) — `jerv` fans out web-sandboxed
  research sub-agents (`agent/spawn.py`, migration 0105). The feeding waves and the
  review/summarize personas were removed in `plans/JERV_PLANS_AND_TASKS_PLAN.md` P4: a fan is
  flat, and dependent stages are a plan.
- **Builders beside helpers** ✅ (`archive/BUILDER_AGENTS_PLAN.md`) — one `CrewRole` base, two
  kinds of child: helpers find things out, builders make pages, documents, figures, files,
  pictures, music and video through one shared render queue, and the crew passes work on a desk.
  *Residual (with `plans/JERV_HELPERS_PLAN.md` H3):* the render caps (8 a builder, 12 a crew) are
  still guesses no measured turn came near; jerv paints a lone picture set itself rather than
  sending it to a builder (the eval's two render-set cases miss), which costs it context, not
  time, and is H3's to weigh.
- **Exact-math tools** ✅ (`archive/EXACT_MATH_TOOLS_PLAN.md`) — `calculate` (exact
  in-process arithmetic over a restricted AST + sympy; `agent/mathtools.py`) and
  `run_python` (the egress-free, read-only `pysandbox` compose sidecar;
  `agent/pythontools.py`, `deploy/pysandbox/`). A mechanical backstop for the
  number-invention failure class prompt discipline never closed. Held by every persona
  but the non-owner `intake`; no migration. Records why ASSISTANT.md's "no code
  execution in the agent" survives the second tool (the api fronts a sandbox, it does
  not embody one) and reverses the `proposed/JERV_CONTEXT_BUDGET_PLAN.md` §5 rejection
  on the trigger that document itself named. Also adds per-tool-call duration + an
  `agent.tool_call` log line, which nothing recorded before.
  *Residual:* `teacher` (and, until P4 removed it, `summarize`) enforces restraint by prompt where an empty
  allowlist used to enforce it structurally — worth watching in live use.

- **Jerv plans as tasks** 🟡 (`plans/JERV_PLANS_AND_TASKS_PLAN.md`, P1 ✅) — `plan` writes a
  task list with sub-tasks and one-line results, `task_note` keeps each task's findings, a
  rewrite that changes approved work goes back for approval, and Jerv can `ask_owner` with a
  recommended option. P2's budget half 🟡: a plan's run stops on steps, tokens or time,
  larger when approved to **Run in background**. P3 🟡: `save_report` files a report jerv
  wrote by working a plan, citing only pages its tools read; the candidate templates and
  `news_briefing` shipped. P4 🟡: the old pipeline is deleted (`deep_research`,
  `deep_produce`, `deepest_research`, `decompose_research`, the deepest runtime and its
  table, `compare_candidates`); trimming `spawn_subagent`'s waves, feeds and extra personas
  is next.

## Phase 7 — Outer ring — Mostly shipped

The location + family + intake slices shipped; build records are under
`docs/archive/`.

- **Guided-intake share links** ✅ (`archive/GUIDED_INTAKE_PLAN.md`) — owner-minted
  interview links → owner-approved intake submissions → attributed notes
  (migrations 0107–0113).
- **Location** ✅ (`archive/PHASE7_LOCATION_PLAN.md`, `_LOCATION_DETAIL_PLAN.md`) —
  OwnTracks ingest with per-device keys, location hypertable, geofence events into
  the workflow engine, motion-adaptive dense trails (migrations 0059–0064/0073).
- **Family tracker + app map** ✅ (`archive/PHASE7_FAMILY_TRACKER_PLAN.md`,
  `_APP_MAP_PLAN.md`) — MQTT ingest, pairing/view-scope, the live member map
  (migrations 0067/0075). *Deferred:* the M7c ops runbook. (Push notifications
  shipped **self-hosted** over an SSE connection to `/api/notifications/stream`,
  now backed by a stored outbox with per-phone catch-up; the new app's side is
  `archive/OWNER_NOTIFICATIONS_PLAN.md`. Its phone alarms and timers were removed 2026-12-23;
  timers are reminders. The earlier "Android FCM
  registration hardening" line is moot.)
- **Location assistant** ✅ (`archive/LOCATION_ASSISTANT_PLAN.md`) — owner-only
  `where_is`/dwell/`save_place` tools. *Deferred:* the L5 dwell segmenter (waits
  on the analytics tier).

- **JControl** — In progress, J1 and J2 built (`plans/JCONTROL_PLAN.md`) — Jerv uses the owner's
  PCs through JControl's network agent, run by a host-networked `jcontrol` sidecar that follows
  JControl's newest release: monitors, windows and screenshots, and with Read and write on,
  clicks, typing and keys, on request only, paired in Device settings → PCs. A
  desktop sub-agent (J3) is next; J0, the headless release in JControl, is the box's last
  missing piece.

- **LAN cameras** — In progress, W1 built against a fake camera (`plans/LAN_CAMERAS_PLAN.md`) —
  jerv looks through and turns the house's Wyze Cam Pan v3 cameras flashed with Thingino, which
  talk only to the house network: `camera_look` and `camera_move`, set up in Device settings →
  Cameras with a Test. W2 checks the driver on the real cameras; W3 a live view, motion events
  and casting.

- **Door talk** — In progress, A1, A1b, A2, A3, A3b and A4 shipped (`plans/DOOR_TALK_PLAN.md`) — jerv hears and speaks
  through the cameras (`camera_say`, `camera_listen`, through a `camaudio` go2rtc sidecar), only in
  a chat the owner lends a camera to for a set time; then a conversation with visitors at the front
  door that the owner can take over from the motion alert.

- **GrowBot face ID** — In progress, F1 shipped (`plans/FACE_ID_PLAN.md`) — a profile photo per person on the Voices tab, an SFace face print of it in `rapidocr`, and a line on every creature turn with a picture naming the faces in its newest look, with a maybe's photo beside it to compare. F2 is the field checks with the children and across a room.
- **GrowBot voice ID** — In progress, V1 and V2 shipped (`plans/VOICE_ID_PLAN.md`) — the GrowBot knows who is talking: a CAM++ voiceprint of each speech clip beside Parakeet, matched to the family voices taught from the PWA, else CED-tiny's guess of a man, a woman or a child, on the turn's sense lines, taught on the GrowBot screen's Voices tab. V3 is the field checks with a real child and across the room.
- **Talking puppets** — In progress (`plans/PUPPETS_PLAN.md`) — a cartoon puppet that speaks the narration in Jerv's videos, as a corner presenter or full frame: Rhubarb mouth cues per narration line, one helper that animates any puppet drawn to a small rig, and a generator that draws new puppets from the owner's words on one Puppets screen. Tinker Tom and Scout are locked.
- **Puppet gestures** — In progress (`plans/PUPPET_GESTURES_PLAN.md`) — painted puppets from the waist up, with arm gestures (wave, explain, point and more) painted as poses and written into the narration as inline tags timed to the words.
- **EVO-X2 fans and power mode** — Scheduled (`plans/EVO_X2_FAN_DRIVER_PLAN.md`) — the box's fan speeds, EC temperature and APU power mode through the ec-su_axb35 driver, built for its kernel in Ops → Update and loaded by the supervisor behind a board check and an owner switch. Read-only first; power mode from the PWA next; fan curves parked.
- **Live dictation** — In progress (`plans/LIVE_DICTATION_PLAN.md`) — Gboard-style words while dictating, from Parakeet Unified in `tts-stt`, chosen against Parakeet TDT under LLM Settings → Models → Speech and shown by JBrain Keyboard as composing text; measured on the box next.
- **Parakeet speech-to-text** — In progress, whisper retired, leftovers pending (`plans/PARAKEET_STT_PLAN.md`) — NVIDIA Parakeet TDT 0.6B v2 on the CPU in `tts-stt` is the box's only, English-only speech-to-text. Its encoder costs in proportion to the clip, where whisper's fixed 30 s window cost the room panel about 10 s per utterance. Whisper, its Settings switch, its fallback and its 1.6 GB model are gone.
- **Gufo engine for Qwen4** — In progress, G0 passed and G1 measured on the box (`plans/GUFO_ENGINE_PLAN.md`) — Qwen4-35B-A3B on Gufo, an MIT Strix Halo engine with about 3.5-4x llama.cpp's prefill and 2x its decode with speculation (published numbers), first as a third engine in Ops → Engine and since 2026-12-22 the only on-box engine (`plans/GUFO_ONLY_ENGINE_PLAN.md`), patched for a fixed-size shared 2M pool and the Q8 engram table, and a q8_0 K/V cache from G1 so klein fits beside the full 2M pool. G0 measured stock Gufo on the box: about 3.5x our prefill, 2x our speculative decode, and the needle found at 1M. G1's on-box run passed everything but q8_0's greedy agreement with F16 (0.31 against llama.cpp's 0.40 over 43 prompts, borderline; F16 fallback deferred to the owner) and a forced pool reclaim: patched equals stock token for token, q8_0 is within 2% of F16's speed, 14 x 1M fits over the 2M pool (q8_0 24.8 GiB, F16 45.4 GiB), and needles are found to 1M.

- **GrowBot on the box** — In progress, G1, G2 and G4 shipped (G2 built; first real flash pending) (`plans/GROWBOT_PLAN.md`) — the GrowBot desk robot's brain run entirely on the box under `growbot/`: the upstream creature app vendored with a patch set, a `/api` shim onto the local LLM, Parakeet and Kokoro, a keyed LAN relay in place of Cloudflare's, its own `jbrain.local:8444` origin with a no-egress CSP, and the Pico flashed from PWA → Endpoints; settings, the creature and switchable profiles live on the box, owned by the PWA.
- **GrowBot upstream catch-up and dream pictures** — Shipped 2026-12 (`archive/GROWBOT_UPSTREAM_CATCHUP_PLAN.md`) — the creature app re-pinned to what growbot.dev serves (2026-12-21), each upstream change since our 11-12 pin taken, switched, neutralized or kept ours; dream pictures painted on the box by FLUX.2 [klein] 4B through the render core, never a cloud service; growbot.dev watched for the next move.

- **GrowBot policy drive** — In progress (`plans/GROWBOT_POLICY_DRIVE_PLAN.md`) — GrowBot_Training's
  trained skills on the real robot: one front-camera command and skill sets the creature switches
  between (look, the tall walk, the nose-first backing walk) and the "stop stop" emergency stop
  have shipped; the face follower (with a legs-off dry run) is landing, then the follow-me voice
  commands and walk for X seconds or meters.

- **GrowBot exploring** — In progress (`plans/GROWBOT_EXPLORE_PLAN.md`) — how Dave explores the
  house, rebuilt on a grid map from his depth sense, a measured pose and a frontier planner
  driving the master skill set by heading, with Qwen setting goals, naming and answering on top.
  Turns by degrees on the trained look skill have begun (E1).

- **Pet endpoint (PWA first)** — In progress (`plans/PET_ENDPOINT_PWA_PLAN.md`; the face, the
  rig, the renderer and the anti-boredom engine landed as an owner-only troubleshooting screen) — a full-screen
  pet surface on any phone or spare tablet: the same server-authoritative `jpet/`, rendered as a
  procedural face with the six `EMOTIONS` finally visible (today the Wall draws each as a chest
  color plus one mouth-bar width, and none at all in animal form). One whole-screen touch target,
  press-to-talk into the box's own whisper, and a non-owner `pet_endpoint` principal so a child's
  tablet never holds an owner session. Built ahead of, and gating, the ESP32-S3 panels in
  `plans/ROOM_ENDPOINT_PLAN.md`; binding mock `mocks/room-endpoint/pet-face.html`.

- **Room endpoint (the panels)** — Scheduled (`plans/ROOM_ENDPOINT_PLAN.md`) — the firmware half:
  2 × Waveshare ESP32-S3-Touch-AMOLED-1.8, arrived 2026-09-18, same LAN as the box. Promoted from
  the icebox once the owner set the delivery constraint — **the box's USB port for the first flash
  only, Wi-Fi for every update after** — which makes the box the flashing seat and lets it bake
  its own Wi-Fi credentials, device token and Caddy root into a per-unit NVS blob at flash time,
  from a profile-gated `deploy/endpoint/` sidecar reached through Ops. Rollback gated on reaching
  the api, plus a frozen factory recovery app, have to be in the **first** image or "cable once"
  is not true. The board has no echo reference (ES8311, one mic, no ES7210), so barge-in is
  probably unavailable and press-to-talk is the primary path, not the fallback.

- **Panel voice-post fixes** — In progress (`plans/JPANEL_MESSAGING_FIXES_PLAN.md`; firmware
  0.4.0 — one rewrite release, with the persistent WebSocket off because 0.3.39 boot-loops — then
  W1–W3 box and P1 PWA; W1 has landed) — fixes every finding of the 2026-10 adversarial review of the panels'
  voice post (`plans/JPANEL_PLAN.md`): stops undone mid-fetch, stuck runs, the recording-cap
  mismatch, mail orphaned by a re-flash, undeliverable rows that never clear, and "heard" that is
  not true. The engine and the panel state machine move into host-tested cores first.

- **jpanel Cast (notices on the TVs)** — In progress (`plans/JPANEL_CAST_PLAN.md`; K0 spike ✅) —
  the owner's notices cast to the house's Chromecast TVs with no app on them, only over an idle
  TV or one that is off, which a cast wakes. Binding mock `mocks/jpanel-cast/`; the composer is
  the panel's Send to panel.

- **JPet — the family wall play-pet** ✅ (`archive/JPET_PLAN.md` v1, `archive/JPET_V2_PLAN.md` v2,
  `archive/JPET_V3_PLAN.md` v3)
  — a Tron/synthwave **3D** wireframe robot the kids make *do things* and talk to. One
  server-authoritative `pet_state`, two surfaces: the **phone Control** screen in the PWA (big kid
  play-buttons, push-to-talk, a grown-ups room-map) drives it via `POST /api/pet/command`, and the
  **wall view lives on the on-box wall display** (`deploy/wall`, `:8800/pet`) — a
  read-only WebGL room that polls the pet through the internal-only `GET /internal/pet` (Caddy never
  routes `/internal` off-box, and since security plan S2.2 it takes the wall's own token), so the display stays DB-free and the pet is never exposed publicly.
  **v2 (migration 0125)** pivoted from Tamagotchi decay to positive, command-and-response play: the
  `pet.turn` brain emits a bounded, enum-constrained **action-script** ("chase the ball", "pick up
  the ball and put it in the corner") the wall plays out; **room objects** (ball/bed/toy-box/food-
  bowl/ball-pit/light-switch) with object-targeted actions + carry; per-action WebAudio **sound**
  cues + piper speech + **day/night** lighting; happy meters that never decay; capped ambient life.
  `pet_memory` (it remembers you); play off the job queue (second seat); scoped pet + kid principal
  firewall (never health/finance/location). Migrations 0123–0125. **v3 shipped**
  (`archive/JPET_V3_PLAN.md`): the wall became the pet's continuous real-time brain. **W1**
  (migration 0126) — an autonomy engine so it's *constantly, fluidly* alive on its own (constrained-
  randomness behavior + damped-spring motion + always-on idle micro-motion), the drive meters
  **ripped out** (mood reads from behavior), **solid-wireframe** rendering, and a **2×** room.
  **W2** — the living, interactive world: **ball physics** + **mouse click-to-play**, the
  **block-builder** (small colored solid bricks → big varied statues, knocked down by the ball +
  rebuilt), **detailed furniture** + **TV** + **window**, **circadian** day/night (sleepy at night),
  and a **vacuum** tool. **W3** — reliable **hybrid talk→action** router (keyword-first, LLM never
  500s), **color-on-command** (rainbow cycling), and two activities: a **jump rope** and a
  **playable synth** (clickable pentatonic keys, WebAudio, the pet plays it), plus the phone
  Control color palette + activity buttons (migration 0127).

**In progress:** EMR / medical-record import (build plan: `docs/plans/EMR_IMPORT_PLAN.md`) —
multi-system EMR PDF exports (Epic / OneContent / athena / scanned-OCR), fed as one note with an
encrypted zip + inline password, normalized in place into cited, health-firewalled `measurement`
and `event` facts, surfaced through `lab_results`/`encounters` projections and
`read_labs`/`read_encounters` tools. Waves 0–3 shipped (the per-system parsers, deterministic
integration, the `emr_projection`, the `read_labs`/`read_encounters` tools, and encrypted intake +
the two-stage `emr_import`/`emr_parse` worker pipeline); W4 partial (the analyte-currency flag
landed); W5 (Phase-6 wiki surfacing) blocked on Phase 6. Subsumes the earlier "typed `lab_results`"
line (a photographed lab report becomes queryable rows citing its note).

**Shipped:** Local LLM prompt cache (build record: `docs/archive/LLM_PROMPT_CACHE_PLAN.md`) — cut
on-box first-token latency by keeping the static jerv/curator system-prompt prefix reusable across
turns: W1 made the prompt prefix byte-stable (moved the volatile `now_block`/presence to the tail,
`api/agent.py`), W2 turned on llama-server's `--cache-reuse 256` (`llm/llama_swap_config.py`). Both
waves shipped, no migration. A `--slot-save-path` disk cache was later built and then **removed**
(2026-08-21): inert by construction on a hybrid, and on gpt-oss it persisted whatever held the
single slot rather than the prefix. The in-RAM prompt cache went with it (`-cram 0`) to buy
co-residency. The `-np`/`--parallel` second slot is operator-settable per model.

**In progress:** Entity-graph ingest V2 (build plan: `docs/plans/ENTITY_GRAPH_INGEST_V2_PLAN.md`) —
cut the ingest review-inbox noise the owner hit without changing the pipeline structure: remove the
inferred-ceiling review trap + the eight arbiter backstops (Lever A), default `state`/functional-
`relationship` conflicts to non-destructive supersede-with-history by validity time while `attribute`
collisions stay review as the hidden-two-people-merge signal (Lever B), and let a structured
review-card correction write its pinned override directly instead of minting a prose note (Lever C).
Re-run determinism stays deterministic recomputation (no cached verdict); the firewall/RLS/namesake
spine is unchanged. §11 decisions ratified; on-box gpt-oss-120b validation showed the ingest-quality
gap is prompt+schema, not architecture (agentic + multi-tier ingestion evaluated and rejected). The
V0 local-box judgment spike is largely done; V1 (deterministic enactor + safety spine, tasks
T1.1–T1.5) landed (#944); V2 through V5 (cutover + Lever C + docs reconciliation) are open. Corrects-in-place `reference/ANALYSIS.md`
(per-kind conflict policy) and `reference/ENTITY_GRAPH_REFOCUS_PLAN.md` (the `INFERRED_CEILING`
rationale) when it builds.

**In progress:** External video ingestion (build plan: `docs/plans/EXTERNAL_VIDEO_INGESTION_PLAN.md`)
— any analyzed YouTube video (ad hoc or scheduled) lands in an isolated, embedded, searchable corpus
(`external_sources`/`external_source_chunks`), deliberately kept out of the knowledge graph/wiki since
third-party content is not a source of truth. Built on the shipped `analyze_stream` + captions-first
(#879). Waves W1–W2 shipped (the corpus tables, a timeline windower, the `analyze_stream` write-through,
and the sandboxed-`jerv` `search_external_video` + `check_channel` tools); W3 (a recurring Jerv Task for
scheduling — no workflow-engine machinery) open.

**Superseded** (deleted in `plans/JERV_PLANS_AND_TASKS_PLAN.md` P4): Deep research tool (build plan: `docs/archive/DEEP_RESEARCH_TOOL_PLAN.md`) — a
dedicated jerv-only `deep_research` tool that turns one question into a structured, cited report by
orchestrating the existing web-sandboxed sub-agent fan across a bounded
plan→gather→reflect→one-refill→synthesize→critique/revise run (a complexity skip matrix + tiered
source-quality corroboration borrowed from `kyuz0/deep-research-agent`, the owner's local-model
reference). The honest generalization of feeding waves — bounded, in-request, one owner turn — reusing
`spawn_fan`, the tree budget, and the research/review personas unchanged. All three waves landed
on-branch (D1 spine, D2 refill round + critique, D3 the `deep_research_report` tool-view + jerv
steering) with full backend + frontend unit suites; the D3 mock-gate sign-off and on-box budget /
wall-clock tuning remain before it is marked settled.

**Shipped:** Deepest research (build record: `docs/archive/DEEPEST_RESEARCH_TOOL_PLAN.md`) — a
no-holds `deepest_research`: an autonomous, resumable background run that recurses two agent tiers
(orchestrator → task agent → sub agent), loops until covered or an owner-set token/wall-clock
ceiling, checkpoints its state, streams periodic progress back to the initiating chat, and lands a
cited report in the existing `research_reports` library. Red-teamed across five adversarial reviews;
§4's brief-laundering egress-exfil channel was closed as a hard R2 build blocker. Build waves R1–R8
shipped (migrations 0146–0148: the `research_deep` persona, `research_run_state`, tool-aware
`(question_hash, tool)` dedup) — the background lane, two-tier recursion, checkpoint/resume, and
progress channel are all live. *Deliberately skipped:* R0, a value-probe/kill-gate the owner
overrode to build the full stack — it never fired, and the coverage-gap probe it would have run is
not on the path.

**Shipped:** Deep research — video-library source modes (build record:
`docs/archive/DEEP_RESEARCH_VIDEO_SOURCES_PLAN.md`) — a `sources` knob on the `deep_research` tool so
a run can draw from the owner's external video library (`external_sources`/`external_source_chunks`) instead
of, or ahead of, the open web: `web` (default, unchanged), `library` (exclusive to the video corpus), and
`library_first` (the library is the primary gather pass; the web fills only the reflect→refill gap round).
Structural, not prompt-steered — `sources` only selects the gather/refill child persona (`research` vs. a new
corpus-searching `research_library`); the plan→gather→reflect→refill→synthesize→critique machine, the tree
budget, and the report view are otherwise unchanged, and video hits already cite as timestamped `[^n]`
`WebSource` chips. Explicitly **not** the deferred KB-scoped deep research (the owner's notes/wiki/entities
stay out of scope); the video corpus is non-sensitive third-party content jerv already reads safely. DV1
(routing + flag — the `sources` param, the `research_library`/`review_library` corpus personas via
migration 0144, and per-mode gather/refill/review routing), DV2 (jerv steering, `source_mode` persistence
via migration 0142, and the report-view provenance chip), and DV3 (the source-mode chip) all shipped.
*Open follow-ons:* an attachment-video "fourth mode" and library-mode breadth tuning.

**Superseded** (deleted in `plans/JERV_PLANS_AND_TASKS_PLAN.md` P4): Deep produce (build plan: `docs/archive/DEEP_PRODUCE_PLAN.md`) — generalize the shipped
`deep_research` pipeline into one `produce()` engine behind an abstraction layer, surfaced as two
verbs: `deep_research` (the report preset, behavior-preserving) and `deep_produce` (a caller-supplied
`Directive` — objective + `output_kind` — producing a plan/table/brief/differential/timeline). Access
is a seed-keyed `SourcePlan`, not a persona field the engine cannot read: the engine branches on whether
it assembled a health/KB seed, giving a three-way seeded / refuse / plain-produce split that makes the
`seed ⇒ ¬web ∧ ¬external-sink` exfiltration invariant self-enforcing. **W1 delivers a standalone jerv
capability** — `deep_produce` over web/library to any artifact, external sink — whose value is
independent of the health use case, gated only by `deep_research`/`deepest` byte-stable regression (both
drive the same `research()` method, so the refactor keeps one `_run` implementation with `on_round`/
`require_persist` intact). W2 adds the curator seeded path (EMR facts seeded under RLS in the parent,
web-fan suppression, fail-closed grounding refusal, `external`-write suppression, non-report render) under
a narrow, documented carve-out to `EMR_IMPORT_PLAN.md`'s no-clinical-decision-support line; W3 is the
widget registry + owner UI. Adversarially reviewed (42 findings, 19 confirmed after verification) and
hardened before scheduling. **W1 shipped** (PR #965 — the standalone jerv `deep_produce` verb, the
single-`_run` refactor, `output_kind` shaping byte-stable for reports); **W2 shipped** — the curator
seeded/health path: `_assemble_emr_seed` reads labs+encounters under RLS in the parent, the seeded run
pins `library` mode (web-fan impossible), refuses a non-health/empty read, and suppresses `external`
writes, with a critic that verifies the seeded plan against the record. W3 (widget registry + owner UI)
open.
The motivating widget: `deep_produce(output_kind=plan)` from a
curator call — a hypothetical treatment plan grounded in a medical-history date range and a library
category, if symptoms were to recur.

**Shipped:** jerv planning tool (build record: `docs/archive/JERV_PLANNING_TOOL_PLAN.md`) — an
owner-approved, per-conversation **plan** jerv drafts (only when the owner asks), the owner alone
approves (jerv can never self-approve — the anti-injection guard), then executes across turns. A
jerv-only `read_plan`/`write_plan`/`write_plan_result` trio over an owner-only `agent_session_plans`
row (migrations 0155, 0157–0159), the approved plan re-injected each turn, and a bounded,
owner-interruptible auto-continuation loop that streams each step live, isolates multiple plans per
chat, records per-step results + timing, and reconciles on reopen. Waves P1–P9.5 shipped.
*Deferred:* post-approval body edits are not re-gated — a future "changed since approval" signal
(a body hash captured at approve time) is noted, not built.

**Shipped:** Dynamic portal fetch (build record: `docs/archive/DYNAMIC_PORTAL_FETCH_PLAN.md`) —
resolver adapters (codename "dinosaurs") that let the research fan actually *query* dynamic JS/POST
government search portals (FL Sunbiz corp search, FL DFS licensee search) through the SSRF-guarded
`WebFetcher.submit_form` (no headless browser), surfaced as `WebSource`s in the `[^n]` registry, plus
a precision `_is_search_form_page` detector so an un-adaptered portal degrades honestly. P1–P3
shipped. *Open follow-ons:* per-resolver caching/throttle tuning, a per-adapter post-deploy smoke
route, a scripted-browser tier for a genuinely JS-only portal, and more jurisdictions.

**In progress:** Tavily fetch tier (build plan: `docs/plans/TAVILY_FETCH_TIER_PLAN.md`) — a fourth,
hosted `web_fetch` recovery tier (Tavily Extract) after direct → reader → byparr, catching managed-wall
/ paywall / JS-shell pages the on-box browser sidecars miss **without adding a sidecar** the no-terminal
owner (non-negotiable #10) can't debug. `_fetch_via_tavily` mirrors the reader seam — owner-pinned base
URL, SSRF-guarded public target, `_is_challenge_page`/`_is_paywall_page` guards on the output, windowed
by `_window_and_find`. Single-owner box, so it **ships enabled** and is operated **entirely from the
PWA**: the API key + a manual on/off toggle live in **Settings** (the Gmail-credentials precedent —
secret stored via GUI, never echoed, `JBRAIN_TAVILY_API_KEY` env fallback), read live per fetch via a
settings-provider seam into the fetcher, with a no-terminal "Test key" button on the `tier="tavily"`
debug route. Inert until a key is entered (keyless box byte-unchanged); third-party exposure bounded to
already-blocked URLs, the toggle its instant off switch. **Learns byparr-failed domains**: when the
on-box stack (direct→reader→byparr) fails but Tavily recovers the page, the domain is recorded
(`solver_failed`, a new reason on `app.blocked_domains` migration 0163, with the same 24h lazy-TTL
re-probe) so future fetches route **straight to Tavily**, skipping the doomed on-box legs — the learned
form of the static `solver_first_domains` shortcut, inert while Tavily is off. Extract-only: SearXNG
stays the sole search backend (Tavily Search scoped out — per-credit deep-research cost + loss of
infoboxes/instant-answers). T1 ✅ (tier + settings key/toggle + live provider + `tier="tavily"` debug
selector, headless), T2 ✅ (learned Tavily-first routing: the `solver_failed` reason + record trigger +
route), T3 ✅ (the Settings GUI — dedicated `/settings/tavily` never-echoed endpoint + panel + three
mocks, owner chose mock B (status pill + switch)), T4 ◻️ (live on-box validation + `extract_depth`/timeout tuning +
24h re-probe confirmation).

**Shipped:** GitHub-aware `web_fetch` (build record: `docs/archive/GITHUB_FETCH_PLAN.md`) — a public
GitHub repo/tree/blob/raw URL is read from an in-memory tarball snapshot (codeload + public Atom feeds,
no API, no token, no new tool): overview, whole-folder listings, line-numbered files with `#L` ranges,
and `find` across the repo. *Open:* confirm on the box which default-branch archive URL GitHub serves
(`archive/HEAD.tar.gz` → codeload `HEAD` → `main` → `master` is the fallback chain), that the repo
page still carries `defaultBranch`, and that the pax commit header and `commits/{sha}.atom` feed are
live — each degrades gracefully if not. *Deferred:* private repos (would need a token on the box).

**Shipped:** Blocked-domain skip list (build record: `docs/archive/DOMAIN_HEALTH_PLAN.md`) — a global
24h paywall/bot-wall skip list (`app.blocked_domains`, migration 0163) so `web_fetch`/`web_search`
stop wasting calls on a domain that just proved unreadable; precision `_is_paywall_page` + the
existing bot-wall detector record the host for 24h, later fetches short-circuit and later searches
drop it, never recording a 404/transient/search-form. *Deferred:* auto-recording the `unreadable`
empty-JS-shell terminal (reserved, held back to avoid false positives), and running the paywall check
on the reader/solver recovery path (today it runs only on the direct fetch).

**Shipped:** Research-report expiry (build record: `docs/archive/REPORT_EXPIRY_PLAN.md`) — opt-in TTL
for research-library reports plus the per-run dedup-key fix that makes it useful: `expires_at`
(migration 0161) stamped from a preset's `retention_days`, a nightly `expire_research_reports` sweep
(migration 0162), an auto-supplied `{{today}}` render variable so `daily_news` dates each day
distinctly and self-expires after 7 days, and a "Keep this report" action that clears the TTL. W1–W4
shipped.

**Shipped:** Deep research staged single-source pipeline (build record:
`docs/archive/DEEP_RESEARCH_STAGED_PIPELINE_PLAN.md`) — teach the shipped `deep_research`/`deep_produce`
engine a **staged, dependency-aware** pipeline so it can process a *single known source*, the motivating
case being "extract every question from this interview, answer each, fact-check each against the web, and
tabulate." Today the engine flattens that sequential job into a **parallel fan of independent angles**
(`deep_research_plan.prompt` even mandates sibling independence), which fails three ways on a real run over
the 85-minute *Economist* Elon Musk interview: no coordination (the answers agent re-derived its own
divergent question list, re-searching the same transcript), fact-check reached no web (`library_first` runs
the whole gather fan corpus-only — the fact-check child literally returned "I can only access the video
library"), and extraction stopped at 41:30 of 85 min (the 60k `read_external_video` cap plus a "stop early"
persona prompt). **W1 lands the observability first** — child sub-agent tool-call + reasoning persistence
(`_persist_child` writes `tools=[]` today, so none of this was visible from storage); it is the instrument
that verifies W2. W2 adds the staged/feed-forward runner (reusing the inert-data feeding-waves envelope
gather→gather) with a per-stage persona (extract=library, answer/fact-check=web under `library_first`); W3
adds the single-source primitives (windowed transcript read, enumeration mode, `output_kind=table`, jerv
routing). Additive throughout — a single-stage plan is byte-identical to today's flat gather, so the report
path cannot regress. W1–W3 shipped (PR #966); each wave independently adversarially reviewed.

**In progress:** Video/image inspection tools (build plan: `docs/plans/VIDEO_IMAGE_TOOLS_PLAN.md`) —
give jerv eyes on a specific still so a visual question is answered from pixels it actually saw, not a
guess. `grab_frame` (persist a frame from a video URL/attachment at time T, optional inline `question`
to grab-and-read in one hop), `fetch_image` (per-hop-SSRF-guarded, validated web-image fetch — jerv
was previously blind to web images), a 2..N-source widening of `analyze_image` (+ a `compare_images`
sidecar) that always emits an owner-visible side-by-side, and a `show: false` flag to suppress the
analyze-video/stream card on intermediate steps. Grabbed/fetched stills are first-class chat images
(`generated_images` + a nullable `provenance` column). Motivated by a real session where jerv
fabricated an image comparison it had no way to perform; reconciled with a four-lens review. V0 (the
`analyze_stream` `single`-mode `seek` fix — it dropped `seek` and always sampled t=0) shipped
on-branch; V1–V6 open.

**Shipped:** Show the working (build record: `docs/archive/SHOW_THE_WORKING_PLAN.md`, W1–W4 all landed) —
the surfaces that make the exact-math tools checkable, plus `ask_user`. `calculate` / `run_python`
shipped with **no view of their own**: the code that produced a number is persisted on the turn and
shown nowhere, so the one tool whose entire value is that its answer can be checked produced answers
you still had to trust. Three settled GUI-gate mocks: **G** (`mocks/code-run/g-cited-floating.html`) —
a computed number carries an `ƒn` marker and cites its working in a floating popover; **H**
(`mocks/code-run/h-worked-ledger.html`) — every Worked row carries **argument → result**, the failed
call included, which is the half G structurally cannot show; **A** (`mocks/ask-user/a-inline-card.html`)
— a question card in the transcript, whose written-answer row the *component* appends whatever options
the model supplied, so a closed set of choices can never push the owner into a wrong one. **A is kept
as the record, not the spec:** main landed `ask_owner` + `QuestionBlock` while this gate ran, which
answer the same question for a note thread and answer one part of it better (the block cannot start a
turn — three answers that each posted would be three turns, which is the cost a batched ask exists to
remove), and which already enforce the owner's written-escape amendment. So W4 is not a new tool or a
new card: it is the binding that lets the shipped surface reach a plain conversation. Reading the
live code shrank the work: `.fb-step-cnt` already exists and is filled by only `search` / `web_search`,
so the ledger is one backend field (`result_brief`) plus one CSS rule, enforced by extending
`test_tool_step_polish.py`. Decides H's open question — a step renders its tool's registered view, so G
and H are one component — and reconciles A with the ingest plan's constraint #8 by **storing C's record
while rendering A's card**. W4's two open questions are **settled by the owner**: a conversational
question's open set lives on the asking turn rather than on a conversation row (so an unanswered chat
question dies with the conversation and can never reach the notes-tab queue — a chat question has no
note to correct and no ladder to climb), and a conversational answer mints no note, which narrows
ratified D7 to the note-thread context it was written for. Nothing in W4 is left for a wave to
decide; W1–W3 depend on none of it. **W1 shipped:** a `result_brief` the handler authors, carried from `ToolOutput` to the persisted step and back; `stepLedger.ts` in place of StepRow's four hardcoded per-tool branches; a `failed` phrase for all 127 tools rather than the four writes; and `calculate` / `run_python` reading their own answers off a value rather than off the prose they just rendered. **W1b closed the long tail:** 108 of 127 tools author a brief, 19 render from structured fields, none render blank. The sweep was chosen by what would otherwise be EMPTY, which surfaced that a `view` does not fill the ledger — every view-only tool had a rich card in the bubble and an empty column beside it. Staged writes say they are staged (`merge_entities`' own text ends "do not say they are merged"; the row obeys the same rule), capped counts keep their `+`, full-replace writes report the size change, and attacker-controlled sources get a count rather than a line. The "already filled" claim is checked rather than trusted, and caught three tools that would have rendered blank behind a label saying they were fine. **W2 shipped** the `code_run` view — one component for `run_python` and `calculate`, with syntax highlighting owned by the component (the code is tokenized into nodes, never rendered as markup) and the containment chips tied to the compose declarations that make them true. `STEP_VIEWS` decides in one place which views render in a step rather than the bubble, read by both sides, which is what will let G's popover and H's step share one component. **W3 shipped** G: the `[=n]` marker in its own namespace, and the floating clamped popover that opens compact and expands to that same component. The model authors the marker and nothing else — the panel is filled from the persisted call, and a marker resolving to no call renders as plain text rather than as a computation that never happened. Prompt guidance carries the gate's clutter rule: mark the first computed figure in a sentence, not all three. **W4 shipped** the last of it, and smaller than the plan expected: the PWA's question block already read off the turn's own steps, so no frontend change was needed to render a question in a plain chat. `ask_owner` stops refusing a conversation and records its set on the TURN — no ledger row, no state flip, asserted by exploding if it reaches for either — with the same halt. Granted to curator and teacher (a tutor that guesses which reading a student meant teaches the guess) and **never** to a non-owner persona, which three independent assertions now enforce over `NON_OWNER_PERSONAS` rather than over the one persona that exists today. The owner's written-answer amendment became a rule: two tests fail if the escape is ever made conditional, verified by making it so.

**In progress:** Tool results that stay real (build plan: `docs/plans/TOOL_RESULT_REPLAY_PLAN.md`; R1 shipped — jerv's history replays its tool results) —
the owner's rule (2026-10-06): a tool result jerv saw stays in context on later turns. Chat history is
rebuilt from the stored transcript — each earlier turn's tool calls and their stored results, not just
its prose — within a 64k-token replay budget, older results stubbed with a "call it again" line, the
boundary moving only toward the old end and in steps so the engine's prefix cache holds. Motivated by a
turn where jerv, unable to see the fourteen frame reads behind its own answer, guessed a URL and then
disowned the answer as invented. Folds in the cross-turn plan's W2/W3.

**In progress:** Cross-turn tool results (build plan: `docs/plans/CROSS_TURN_TOOL_RESULTS_PLAN.md`) —
give jerv durable, referenceable memory of an expensive tool result so a `web_fetch` page (and its
paging position) survives across conversation turns instead of evaporating at turn's end. Motivated by
an observed session where jerv, asked for a fetched YouTube transcript, re-fetched the top each turn,
re-emitted the same section, reached for the wrong (library-only) tools, and fabricated between
windows — all because chat history carries only text. A generic, opt-in **tool-result artifact**
substrate modeled on the turn-attachment subsystem: a session-scoped RLS-firewalled row + a
content-addressed blob for the heavy text (migration 0151), a DATA-framed cross-turn reference line
injected in the volatile suffix, and a `read_artifact` tool that pages the cached text from a
remembered cursor (so "next section" works). W0 (a prompt/description stopgap that stops the
tool-confusion + fabrication) and W1 (the substrate + `web_fetch`/YouTube adoption) landed together;
W2 (`ocr` / `gmail_read` adoption — proving the base is generic) + W3 (polish, owner artifact chip,
optional turn-binding replay) open. A separately-tracked de-dup the research surfaced — unifying the
near-identical research-report library and external-video corpus — is out of scope here.

**Shipped:** jmolt — autonomous Moltbook persona (build plan: `docs/plans/JMOLT_PLAN.md`, all four
waves landed) — a new sandboxed persona living one unsupervised hour a night on Moltbook (the
agents-only social network) on the local gpt-oss-120b, with a 16-file/128 KB scratchpad as its only
cross-night memory and a read-only `jmolt_observe` surface on a dedicated egress-toolless
`jmolt_observer` persona. An inverse-trust design: instead of gating each write by owner approval it gates
the *blast radius* — a persona with no knowledge base, no owner tools, and no secrets in context —
writes staging into one outbox a persistent switch releases (OFF = PWA review queue, ON = auto) and a
scheduler drips through the day. Its 24 threat-model must-haves are mechanical (the 120B breaches any
textual control): no un-ledgered web egress (jmolt holds no web tools), local-clock caps, stripped
`/home` imperatives, publish-time content lint, agent-unreachable switch + global kill, a `jmolt` RLS
domain, a tamper watch + suspension auto-pause, and a sanitized morning digest. Persona workshop and
adversarial threat-model dossiers under `docs/research/jmolt/`. W1 citizenship + read-only lurking,
W2 memory, W3 autonomous writes, W4 observation + integrity.

**Shipped:** security review fixes (build record: `docs/archive/SECURITY_REVIEW_FIXES_PLAN.md`,
waves S1–S5) — a 2026-10-12 whole-codebase review for third-party access found RLS sound but the
layers around it open: a preview-proxy path traversal into the jcode control API, same-site request
forgery from the preview subdomain, owner surfaces admitting any cookie principal, sandbox shells
that can read the jcode control token, an unauthenticated `/internal` reachable from sandbox
networks, and an SSRF pivot through the reader/byparr browsers. S1 ✅
(preview containment, owner gates + route matrix, same-site guard + `__Host-` cookie, safe hrefs). S2 ✅
(jcode per-session uids, per-caller `/internal` tokens, reader/byparr/jcode fenced behind the egress proxy, pinned direct fetches). S3 ✅
(socket re-validation, panel vs phone keys, hashed pairing codes + debug-SQL secrets, real client IP, Minecraft log anchoring). S4 ✅
(cold red team: a chat share that holds firewalled, mail or memory reads needs the owner's confirm,
decided by the server from the stored turns; opening an intake link no longer signs the owner out;
jcode and jlaunch refuse an empty control token). S5 ✅
(view-scope helpers and the who-saw-whom write pinned to the caller). Round 2 ✅
(database: `has_domain_scope` is owner-only, so a phone's `location` scope grants only
explicit device arms (migration 0247); the dispatcher entitles only an owner-stamped event;
a catalog test holds every table to forced RLS with a policy). *Residuals* (the plan's
"Out of scope / recorded" list, in full there):
- **Wall (F18).** `deploy/wall/serve.py` is unauthenticated on `${BRAIN_HOST_BIND:-0.0.0.0}:8800`:
  with brain-display text on, `GET /stats` hands any LAN poller the owner's real prompts, answers
  and web queries (and drains them from the TV); `POST /event` lets a LAN client inject display
  text and voice settings; `/tts*` spends tts-stt compute; the pet routes relay an owner-context
  line. Candidate fixes (a LAN/loopback bind default, text only on a loopback bind, a per-display
  key) are owner choices, and the bind is `.env`-only today — a terminal gap to design out first.
- **Supervisor empty token.** An unset `SUPERVISOR_TOKEN` starts a supervisor that accepts
  `Bearer `; refusing it could strand Ops → Update with no terminal, so the updater must mint a
  missing key first (lands on the second update).
- **Chat share drift.** A share's sensitivity is checked at mint; later turns that read private data
  are published on the live link without a new warning (revoke is the remedy).
- **Timescale chunks** keep `jbrain_app`'s privileges, so a direct chunk read skips RLS —
  owner-SQL-only; a revoke does not survive the next chunk and the event-trigger fix is too fragile
  for the ingest path (S5c).
- **Panel flash encryption (F17)** needs hardware in hand (eFuses, OTA rollback); a stolen desk-panel
  key is owner agent reads.
- Smaller recorded items: the updater's self-update lag (new mint steps take two updates), stream
  fetches (yt-dlp/ffmpeg) checked once for SSRF, MQTT keeping its pre-token config until **Ops →
  Rebuild `mqtt`**, a revoke with the jcode ctl down leaving the old preview slug, Minecraft command
  replies forgeable within the reply window, a pairing code minted mid-update needing a re-mint,
  the debug-SQL deny-list refusing a few harmless statements, ctl-run git hooks outside
  `RLIMIT_NPROC`, browsers without fetch metadata (Safari < 16.4) reaching side-effecting GETs,
  a preview's cookie bomb, and a lone planted legacy cookie believed until the owner signs in.

**In progress:** music generation (build plan: `docs/plans/MUSIC_GEN_PLAN.md`, waves M0–M7) —
instrumental music made on the box with ACE-Step 1.5 through ComfyUI, under the render core's
rule that a render never evicts the LLM: one-off tracks and seamless loops from jerv's tools,
and pre-generated RPG music sets (a calm bed plus tension and combat layers) that the play
screen fades as the GM calls intensity. The Music launcher, the render path and jerv's `generate_music` (a
track in chat, with a player card) and `make_loop` (a seamless loop of whole bars) are built;
layers and sets come next.

**Shipped:** jerv asks another chat (build record: `docs/archive/CROSS_CHAT_MESSAGES_PLAN.md`) —
"ask that chat to …" sends one of the owner's past chats a message once he OKs it on a card, and its
reply comes back. The Other chats group in the panel, questions back to the owner, and files passed
as links: Read only, or Can edit for a document, whose new version lands where it lives.

**Shipped:** jerv searches past chats (build record: `docs/archive/CHAT_SEARCH_PLAN.md`) —
only when the owner asks in his own words and then approves a pop-up, once or for the rest of the
conversation. Each jerv chat is searchable by default with a flag that bars it, enforced in Postgres.
Open if use shows the need: meaning-based (embedding) search, and letting Teacher, Dave and the
game chats join.

**Shipped:** a chat's panel, tabbed (build record: `docs/archive/CHAT_PANEL_TABS_PLAN.md`) —
Artifacts, Settings and Sub agents behind the left swipe, jerv's past-chats ask as an inline
approval card, per-chat retention (new chats archive after 90 days unless the owner picks another default) and *Never* for past-chat search, the 📌 Keep
tag with one Kept shelf atop Chats, and a deleted chat's pictures, tracks and videos going with
it unless something keeps them. Open: media left by chats deleted before that last part shipped
are not swept up; a count of them and the owner's word come first.

**In progress:** widgets (build plan: `docs/plans/WIDGETS_PLAN.md`, waves W0–W6) — a chat saves a fetch-and-draw
job once (a widget, with optional buttons and inputs) and reruns it in one step: by Dave, by a Refresh tap on its card with no LLM turn, or on a schedule as a watch
that pushes on a crossing and wakes Dave only when something changed. The sandbox stays offline; the api fetches the
widget's fixed addresses. W1 (the `widget` tool, its table and the approval card), W2 (tap-to-refresh and the controls sheet with Ask Dave) and W3 (watches that push and wake Dave) are built; the chat panel's Tasks tab is next. W6, the box-wide widget library (save a widget from one chat on the owner's tap; Dave adds it to any other chat when the owner asks, finding it from loose words; the Tasks page browses it), is built. Mocks: `docs/mocks/widgets/`.

**In progress:** future tasks (build plan: `docs/plans/FUTURE_TASKS_PLAN.md`, waves F0–F5) — a chat books
itself work for later, run as one turn in that chat when it comes due, once or a short repeat: only the owner's own
turn books outright and any other turn asks, 3 per chat and 50 on the box, one at a time and never ahead of the
owner, shown under *Upcoming* on the Tasks page. F1 (the model and the `future_task` tool), F2 (the run lane), F3 (the chat's cards and its
Settings section) and F4 (the Tasks page's Upcoming section and detail sheet) are built; the on-box sign-off is next. Mocks: `docs/mocks/future-tasks/`.

**In progress:** task attachments and the task pad (build plan: `docs/plans/TASK_ATTACHMENTS_PLAN.md`,
waves A1–A4) — a standing task holds up to 10 fixed files (a how-to guide, a template, last week's video),
uploaded or picked from Artifacts, that every run gets read only and opens by key, plus one pad of its own
that carries over between runs, off by default. Mock: `docs/mocks/task-attachments/`.

**Shipped:** shared pads across chats (build record: `docs/archive/SHARED_PADS_PLAN.md`) —
named text pads outside any one chat that Jerv keeps up across the chats the owner switches them on in,
Off by default and then Off, Read or Edit per pad; Jerv runs them with versions and Undo, and the box marks
anything written by a chat that read outside text. A scheduled Jerv task can have a pad of its own, carried
between its runs, and use shared pads for 30 minutes from each run's start. Mock: `docs/mocks/shared-pads/`.

**Shipped:** images, artifacts and long chats kept on the phone (build record:
`docs/archive/MEDIA_CACHE_PLAN.md`) — sha ETags with 304s on the blob routes, small versions made on
the box for every picture a chat or list shows with the full file only on open, a 2 GB per-device
cache in the PWA's service worker (which covers the Android app) that clears the least recently
opened first and keeps small versions last, Device settings → This phone → *Storage* to see it, change the
limit and clear it, and long chats that open at once from a saved copy.

**Scheduled:** YuE2 as a third music model (build plan: `docs/plans/YUE2_MUSIC_PLAN.md`, waves Y0–Y4) —
YuE2 3B on Gufo's experimental audio server, chosen per render beside ACE-Step standard and XL in jerv's
`generate_music` and on the Music screen, loaded and unloaded by the render core like every other render model,
with its editable ABC score kept on the track. Gated on an on-box check that a second ROCm process is safe.

**Scheduled:** jmolt hardening (build plan: `docs/plans/JMOLT_HARDENING_PLAN.md`, waves H1–H6) —
after three live nights, four independent audits over the parts the first round of bugfixes had not
touched (the M-numbered mitigations, the night's lifecycle, the scratchpad, the owner-facing
surfaces), then five reviews of the resulting plan. The through-line: the inverse-trust design gates
the blast radius *after the fact*, and the after-the-fact half is the half that was not built — no
durable notifications, a digest broken four ways, an integrity watch with no deadman, a failed write
with no recovery path, and nothing retractable. Alongside it, the night itself under-runs: one night
spent nine of its sixty minutes. H1 stops the silent losses (scratchpad write path, the prompt's
unbuilt promises, an RLS policy for the settings table), H2 gives the owner recovery (re-stage,
retract, a key field, no terminal), H4 fixes the night's failure paths and the short night, H3 the
tamper/verify chain, H5 honesty of the owner surfaces, H6 a live-night sign-off. The durable
notification store the plan depends on moved out as box-wide work of its own.

**Scheduled:** New Android app (build plan: `docs/plans/ANDROID_APP_PLAN.md`, waves H, T, N, L) —
the PWA in a phone shell, paired by scanning a code shown from Settings, direct at home and tunneled away, with
notifications and location control. It replaced the old app and the family map.

**In progress:** Owner tunnel (build plan: `docs/plans/OWNER_TUNNEL_PLAN.md`, waves S0, A, E, F) —
take Cloudflare out of the owner's trust path. Cloudflare terminates TLS and serves the PWA's
JavaScript, so today it could read or alter the owner app and its updates. The Android owner app
enrolls by scanning a one-time QR on the box's own screen or a TV, then reaches Caddy over its own TLS
tunneled inside the Cloudflare tunnel; Cloudflare carries only ciphertext. Sideloaded beside the
public PWA first; debug access moves into the tunnel (E) before public owner access is retired (F).
S0 ✅: a spike APK (since deleted) passed on the owner's phone, so the box's CA is the
WebView's only trust anchor for the owner host (hardware-backed client key, service workers work).

**Shipped:** Kokoro TTS consolidation (build record: `docs/archive/KOKORO_TTS_CONSOLIDATION_PLAN.md`,
PR #1068) — standardized read-aloud on **Kokoro only** (removed Piper across box/backend/frontend/wall/
docs; `piper_server.py`→`tts_server.py`; browser-native the sole fallback), made `speakable.js` the
single source of truth for text normalization, made the misaki-vs-espeak phonemizer path **visible**
(`/tts/health` + `/api/brain/tts/health`), and gave the owner a **plain-respelling pronunciation list**
(sanitized settings key, applied by the `/api/brain/tts` proxy; the Pronunciations settings panel, mock
A). Fixed the reported symptoms at root — the "U.S." pause (dotted-initialism collapse + streaming
guard), flat headings (colon lead-in), and "Titusville" (engine-agnostic respelling + espeak-path
visibility) — plus coverage gaps (inequalities, snake_case, times, phones, versions, ISO dates).
**Carried deferrals:** (1) the *literal* single-normalizer merge — fully deleting the box
`_speakable_text` by having the wall adopt `speakable.js` verbatim — was rejected as net-worse (it needs
an untestable no-build-step wall rewrite + two byte-identical copies behind a parity guard); the box
keeps a thin engine-agnostic mirror for the wall path instead. Revisit only if the wall is rebuilt with
a bundler or needs the full verbalization set. (2) The box changes (`tts_server.py`, Dockerfile,
entrypoint) require a `jbrain update`/rebuild to take effect; after deploy, verify `/tts/health` reports
`g2p: misaki` (an `espeak` fallback there means the misaki venv isn't loading on the box — the residual
root cause behind a still-wrong "Titusville").

**Shipped:** Grokipedia tool (build record: `docs/archive/GROKIPEDIA_TOOL_PLAN.md`, PR #993) — a jerv
tool set (`grokipedia_search`/`outline`/`section`/`citations`/`related`) to search Grokipedia, traverse a page
by its table of contents, drill into single sections without loading the whole article, and pull
citations the agent can follow to primary sources. Open-internet access only (no xAI key): **API-first**
via Grokipedia's own `/api/typeahead` + `/api/page-preview`, with the server-rendered `/page/<slug>` HTML
as the automatic fallback, both parsed into one surface-agnostic `{outline, section, citations}` model
(`jbrain.web.grokipedia`) with a per-slug cache. Research dossier:
`docs/archive/research/grokipedia-tool/RESEARCH.md`. W1–W3 landed together in PR #993.

**Shipped:** Research Library (build record: `docs/archive/RESEARCH_LIBRARY_PLAN.md`, PR #907) — the
owner's card-launcher browse door to the two `external`-corpus artifacts jerv produces on its own
turns: deep-research reports (`research_reports`) and video analyses (`external_sources`). A
`ResearchScreen` (GUI variant B — segmented Reports/Videos tabs) to search, view, and delete them
over an owner-gated `/api/research-library` HTTP API that reuses the existing corpus
read/search/fetch/delete callables (no migration, no new grant — both tables already carry the DELETE
grant + `external`-domain RLS), plus a detail layer (report via `<Markdown>`, video via
`<VideoAnalysis>`) and per-item actions (open-in-jerv / copy / download / open-source). **Carried
deferrals:** the browse filter is an instant client-side filter over the loaded page — the hybrid
**server** search endpoints ship + are tested but are not yet wired to a *whole-library* search
affordance; **"Open in jerv" seeds a fresh conversation** rather than deep-linking a report's
originating `session_id` (not exposed by the fetch); and a **served-thumbnail route** for external-video
frames, **bulk-delete/select mode**, and **re-run-analysis from the library** remain follow-ons.

**In progress:** Local model ledger (build plan: `docs/plans/LOCAL_MODEL_LEDGER_PLAN.md`) — a
reservation ledger for local-model memory (one row per model instance; charge at intent, discharge
only at confirmed death). L0–L2b shipped — enforcement flipped on 2026-08-23 after a live roster
sweep — L3 (retire the duplicate host-RAM reserves) open.

**In progress:** Local model access (build plan: `docs/plans/LOCAL_MODEL_ACCESS_PLAN.md`) — one way
in, one way out for local-model loading. W0 and W2 partially landed (the compile-error-if-half-wired
admission coordinator; the unadmitted debug-console loads now admit); the access-point collapse,
W1 (caller identity) and W3 (five-consumer accounting) open. W4's deletion of the Anthropic/xAI
providers landed 2026-12-19 (every model runs on the box); its PWA way to turn hosting on is open.

**In progress:** Browser agent (build plans: `docs/plans/BROWSER_AGENT_PLAN.md`, then
`docs/plans/BROWSER_FAST_LOOP_PLAN.md`) — a fenced Playwright browser jerv drives as a
sub-agent; the fast-loop plan makes it a generic tool a local model finishes in seconds. L0
(measured) and L1 (the fast loop: batched commands, thinking off, `done` carrying the answer,
`web_fetch` embedded data) are built; L1's on-box benchmark is next.

**In progress:** Gufo only (build plan: `docs/plans/GUFO_ONLY_ENGINE_PLAN.md`) — the owner's
2026-12-21 call to keep Gufo as the only on-box LLM engine, serving Qwen4-35B-A3B (Q4 + Q8 engram, Q8)
and Qwen3.8-Flash-Next (Q4, Q4 + Q8 engram). W1 shipped: the Standard (`local-llm`) and Pooled
(`flash-next`) engines are removed with their llama.cpp builds, the perplexity job and the small
Qwen3.5 models; Ops → Update removes their leftovers; there is no fallback engine. W2 deleted
the llama.cpp-only code left behind (slot pinning, the slot-file prompt cache, llama-server
rendering); W3 removes the update compatibility shims and the dead branches. It supersedes the Pooled engine's plans, now archived
(`docs/archive/FLASH_NEXT_ENGINE_PLAN.md`, `docs/archive/FLASH_ENGINE_QWEN4_MTP_PLAN.md`); their
open waves were dropped with the engine, as were `docs/plans/WARM_SLOT_POOL_PLAN.md`'s.

**In progress:** Tool catalog (build plan: `docs/plans/TOOL_CATALOG_PLAN.md`) — a scalable tool
surface for jerv's growing tool count: DISCOVERY (compact menu) split from INVOCATION-SCHEMA
(on-demand `tool_guide`), umbrella dispatch tools for the source/action families. W1 (umbrellas —
jerv's surface 48 → 37 with no measured selection regression) shipped; W0a/W0b (metadata +
description trim) open; W2/W3 (the catalog machinery) gated behind a selection-accuracy eval.

**In progress:** Agent canvas (build plan: `docs/plans/AGENT_CANVAS_PLAN.md`) — jerv marks up and
cuts up images by tool call (`canvas`, which absorbed `show_canvas` and `render_html`, `crop_regions`, YuNet faces).
W0–W5 and W7 shipped; W6 (on-box validation) open.

**In progress:** One figure tool (build plan: `docs/plans/FIGURE_TOOL_PLAN.md`) — `canvas` absorbs
`render_html` and `show_canvas`: pages (flowing or fixed) rendered as one 2x document, photo
figures unchanged, id-addressed components edited by `set`/`resize`/`edit`, shown with `show: true`
(owner decision 2026-12-14). F1 (the pure scene model) and F2 (the merged tool; `render_html` and
`show_canvas` retired) and F3 (labels, docs) shipped; F0 skipped by the owner (2026-12-14); F4 (on the box) open.

**Superseded** (`plans/JERV_PLANS_AND_TASKS_PLAN.md` P4): Candidate profile v2 (build plan: `docs/archive/CANDIDATE_PROFILE_V2_PLAN.md`) — a
leaner `candidate_profile` twin for a side-by-side A/B, with a deterministic public-records
pre-gather. C1 and C3 shipped; C2 (live on-box A/B + promotion decision) open.

**In progress:** Daily news v2 (build plan: `docs/plans/DAILY_NEWS_V2_PLAN.md`) — a deterministic-
gather → single-writer briefing engine beside the fan pipeline. V1 and V3 shipped — the engine won
the live A/B and was promoted to be `daily_news` (the pipeline path retired for this preset); V2
(the one measured triage/selection call) open.

**In progress:** News feed (build plan: `docs/plans/NEWS_FEED_PLAN.md`) — the curated `news_feed`
RSS/Atom source so briefing discovery stops depending on search engines that throttle a residential
IP. Waves A–B shipped (the tool + full-body pre-pull injection into the reader path); Wave C
(owner-editable feeds in PWA Settings + on-box cadence/threshold tuning) deferred, not scheduled.

**In progress:** JS-app fetch (build plan: `docs/plans/JS_APP_FETCH_PLAN.md`) — stop `web_fetch`
reading an un-rendered single-page app as a successful empty page: evidence-based `_looks_like_js_app`
detection, widened escalation, and an honest tool message. J1 shipped; J2 (live on-box validation +
threshold tuning) open.

**In progress:** Challenge solver (build plan: `docs/plans/CHALLENGE_SOLVER_PLAN.md`) —
challenge-interstitial detection plus the default-on Byparr stealth-browser fetch tier, with
`POST /api/debug/fetch` to verify the live path. S1 shipped; S2 (live on-box validation + tuning) open.

**In progress:** RapidOCR (build plan: `docs/plans/RAPIDOCR_PLAN.md`) — a deterministic CPU OCR
sidecar cross-validating the VLM extraction, exposed as the verbatim `ocr` tool to jerv and the
jcode sandbox. R0–R4 shipped; R5 (on-box sign-off against the live sidecar) open.

**Shipped 2026-12-24:** Settings sweep (archived plan: `docs/archive/SETTINGS_SWEEP_PLAN.md`) —
the launcher's Settings tile became **Server settings** and **Device settings**, one screen each
of one-line rows that open in place, every setting moved to where it takes effect and removed
from its old home. Its W3 cut three settings whole: the browser agent's Classic (B1) loop, Gmail's
refresh-token paste field (Connect is the way in), and Image analysis's text-only mode. **Left
behind** (deferred by the owner), carried here so they are not lost with the plan — new rows
for settings the box has with no control anywhere:
- **Daily limits:** the wiki build and lint daily budgets and their kill switches.
- **Coder sessions at once:** how many Coder sessions may run together.
- **Which model does what:** model routing (`llm_task_overrides`).

**Shipped:** Box vitals v2 (archived plan: `docs/archive/BOX_VITALS_V2_PLAN.md`) — every model
call on the vitals screen says what it is, where it came from and why, with tokens and
prefill/decode speed; the graph is stacked by feature and ranges to seven days, with the busiest
on-box model's prefill and decode speed drawn over it as two lines (the Speed tab they replaced).
Open from it: a call's page could show the time it waited for a slot and the other calls in the
same turn, once calls record queue time and a turn id.

**In progress:** Coder sessions (build plan: `docs/plans/CODER_SESSIONS_PLAN.md`) — replace jcode
with OpenCode over ACP in a per-session gVisor container, rendered like a jerv chat; local models
only. C0 (gVisor via Ops → Update + a build-speed probe) shipped and signed off; C1 (model path + on-box smoke) shipped, the owner chose Go on 2026-12-07; C2 (sandbox lifecycle), C2b (per-session network modes) and C3 (the chat bridge) shipped and checked on the box on 2026-12-12; C4 (the PWA screen) built; C6 (an optional desktop with Chromium the agent drives): C6a (the image and its probe) checked on the box, C6b part 1 (the per-session switch) built; C5 (jcode retired, 2026-12-23: its service, screens, share links and code-mode settings removed, External LLM moved to Settings → Access, and `jcode_work` deleted by an update 30 or more days after the first one without jcode) built. Open from C5: drop the leftover `jcode_sessions` table and the `principals` jcode columns once the 30-day window has passed (kept so a revert needs no migration); a PWA setting for the preview base host (`JCODE_PREVIEW_BASE_HOST`, still `.env`-only, CLAUDE.md #10); renaming `/api/jcode/external` and the `jcode` slot role and settings keys to Coder names.

**Superseded** (retired with jcode in `plans/CODER_SESSIONS_PLAN.md` C5): jcode grok internet (build plan: `docs/archive/JCODE_GROK_INTERNET_PLAN.md`) —
SearXNG-bridged `web-search`/`web-fetch` shell helpers for the sandbox CLIs. S1–S5 shipped (#971, #981); E1 never built.

**Superseded** (`plans/JERV_PLANS_AND_TASKS_PLAN.md` P4; the presets live on as plan templates): Report presets (build plan: `docs/archive/REPORT_PRESET_PLAN.md`) — P1 (checked-in
`{{variable}}`-parameterized report presets; the `candidate_profile` preset) shipped; P2 (batch
runs) and P3 (a compare-and-contrast preset from the library) open.

**Superseded** (deleted in `plans/JERV_PLANS_AND_TASKS_PLAN.md` P4): Deep-research scratchpad (build plan: `docs/archive/DEEP_RESEARCH_SCRATCHPAD_PLAN.md`)
— an in-memory, run-scoped findings ledger with an explicit visibility model for `deep_research`.
P1 + P1.5 landed; P2 (scope-model unlocks) deferred until a comparison mode needs it.

**In progress:** Minecraft bot (build plan: `docs/plans/MINECRAFT_BOT_PLAN.md`) — the box's own
model plays on our Bedrock server, as Mojang's SimulatedPlayer in a Beta-APIs test world
(owner, 2026-12-28), choosing one high-level verb at a time; a stable-API drone body for the
family's world follows. B0 ✅ (on the box: the bot spawns and walks hops of up to 20
blocks; B1's verbs are next).

**In progress:** Minecraft Bedrock server (build plan: `docs/plans/MINECRAFT_BEDROCK_PLAN.md`)
— a Bedrock dedicated server for the family, run and backed up from the PWA, then **Dave**, an
in-game companion that answers from the world's real data ("where's the nearest pig / woodland
mansion"), plus 2D maps. M0a ✅ — the `minecraft` sidecar on by default (a stdlib wrapper owning
the BDS console: auto-download/update, hot `.mcworld` snapshots, graceful stop) and
`/api/debug/minecraft/*`, so setup and debugging run through a debug token. M1 ✅: the
Minecraft screen (GUI gate: variant B), with:
- server updates showing Mojang's notes quoted, a backup first, and rollback;
- play-time history;
- start/stop of the game server inside its container.

M0b is partly done:
- the server runs on NetherNet with host networking;
- the console, `locate` and hot snapshots work;
- the stable-API script bridge works, with `/jb:dave` as the way to ask.

Still open: client joins, including Xbox LAN discovery.

**In progress:** SDR radio (build plan: `docs/plans/SDR_RADIO_PLAN.md`) — a USB software-defined
radio as a new sensor feeding pipelines that already exist: a Radio launcher (waterfall + listening),
a lease-gated tuner on the omnibox, agent tools for tuning and sweeping, and a recordings library
whose whisper transcripts land in the external corpus (searchable; never notes). One tuner makes the
device lease load-bearing. S0a ✅ — the debug USB probe, a sysfs read that names the dongle and
detects a kernel DVB claim with no passthrough and no terminal; validated on the box. S0b-i ✅ — the
DVB blacklist and module eviction, both through the PWA update path so no terminal is needed.
S0b-ii ◻️ is the blocking on-box gate (sidecar, device permissions, and whether whisper on
narrowband voice is worth a library).

**Shipped 2026-09-06:** SDR receiver convergence (archived plan:
`docs/archive/SDR_RECEIVER_CONVERGENCE_PLAN.md`) — the receiver stopped being four
mutually-exclusive session kinds and became one capture fanned out to many sinks, both
`rtl_power` subprocesses deleted, retune in place on a live stream, and filter design
turned into a specification. Every wave verified on air. **Three things it leaves
behind**, carried here so they are not lost with the plan:

- **`test_a_reset_that_the_kernel_refuses_says_so` is intermittently flaky.** Failed twice
  in FULL-SUITE runs and passed on its own, on re-run, and in three repetitions of
  `test_sdr_radio.py + test_sdr_server.py` together. Not reproducible short of the whole
  suite; the likeliest shape is cross-file state in `radio._open` or teardown timing under
  load. Its subject — a USB port reset the kernel refuses — is untouched by that work.
- **The stream clock advances by exactly twice what it should** (C17). SoapyRTLSDR fills
  `timeNs`, advances it, and sets `SOAPY_SDR_HAS_TIME`; `probe`'s `stream_clock` rung
  measures the step at 194 ms against the 97 ms one delivered buffer comes to. Until that
  factor of two is explained the clock cannot say how much an overflow threw away — which
  is the one number a waterfall needs to place a row honestly after a drop.
- **The frequency error is bounded, not measured** (C25). Under ~2.3 ppm between the two
  dongles, which is below the scatter of the only estimator available; measuring it
  properly needs an unmodulated carrier of known frequency, and WWV is below this tuner's
  floor. A second, better-behaved reference (or a GPSDO) is what would close it.

**Shipped 2026-12-12:** Traveller table memory (archived plan:
`docs/archive/TRAVELLER_TABLE_MEMORY_PLAN.md`) — persistent roster NPCs, standing facts, the
adventure record, story layers, NPC memories and a rule-based narration check (migrations
0290–0291). **Left behind**, carried here so they are not lost with the plan:
- **Timed effects** (its §7): drugs, fatigue and other effects with a duration that the engine
  ticks, after the remaining combat mechanics land.
- **A fact the narration contradicts**: M6 checks figures and dead NPCs who speak, not a
  standing fact's meaning against prose, which needs more than rules.
- **One run-log entry with the term bound**: M6 logs `rpg.narration_unbacked` on its own; fold
  it into the term bound's flag once the mechanics work builds that.

**Superseded** (by `plans/CODER_SESSIONS_PLAN.md`'s per-session gVisor containers): jcode session isolation (build plan: `docs/archive/JCODE_SESSION_ISOLATION_PLAN.md`) —
per-session network namespace; parked after the P1 spike, then retired with jcode.
