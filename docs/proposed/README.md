# Proposed (not scheduled)

> **Status:** Living · **Last verified:** 2026-12-13

Forward-looking design specs **dropped in for the record but not on the
roadmap** — the icebox: ideas worth keeping shaped, kept out of the active-plan
list in `../README.md` so they're never mistaken for in-flight work. Per
`../DOC_LIFECYCLE.md`, this folder holds `Proposed` docs only — nothing built,
nothing rejected. A built design moves to `../archive/`; a killed design moves
to `../archive/` with a `Rejected` banner.

When a doc here is picked up, it must be reconciled with the root `CLAUDE.md`
non-negotiables (LLM adapter, storage abstraction, RLS + isolation tests, etc.),
given a roadmap slot in `../ROADMAP.md`, and promoted out of this folder.

## Contents

- `GMAIL_MCP_MIGRATION_PLAN.md` — **contingency only:** what to do if Google ever forces AI
  agents onto its Workspace MCP servers instead of the Gmail REST API (Google's Oct 2026
  `is_agentic` OAuth-client change). Gmail stays on REST by owner decision. The plan swaps
  the transport behind the existing `GmailApi` Protocol and leaves the 10 archivist tools
  unchanged, so the model never sees Google's tool list: an allowlist keeps send/delete
  unreachable. The switch is owner-operable from Settings: per-transport credential slots
  let the REST client stay intact, so rollback is a toggle. Lists the triggers that would justify scheduling it.

- `PANEL_CONVERSATION_PLAN.md` — **press and hold the panel, talk, get a spoken reply.** The
  owner's gesture, and the research answer that both hard halves already ship: whisper.cpp and
  Kokoro TTS are in production in the `tts-stt` container, and a full voice loop already runs
  on the wall kiosk. The real work is getting audio off the panel and back onto it — and one
  measured number that decides the whole design: **whisper takes ~9.8 s per call**, flat,
  because whisper.cpp pads every clip to 30 s.

- `PET_LIFECYCLE_PLAN.md` — the pet arrives as an **egg**, hatches after enough interaction
  over enough minutes, and grows up over ~2 days. The owner's idea, recorded with the question
  it came with — do we need a baby form per creature? Answer: mostly no (a single `growth`
  float through `face.c`'s existing per-form constants buys a baby of every form), and
  specifically yes for the ostrich, whose silhouette **is** its neck and legs. The cost is not
  the drawing: this is net-new durable state in `jpet/` (no age or stage exists today), and
  `pet_state` is one row per principal where two twins need two eggs. Names the four rules
  this repo already learned that bite here — "nothing happened" reads as broken, preschoolers
  love repetition so a one-way ladder fights them, the hatch must wait for the child rather
  than fire on a timer, and quiet hours cut luminance. Cheapest first slice: the egg alone,
  no hatching.

- `JERV_PLANS_AND_TASKS_PLAN.md` — replace Jerv's plan, sub-agent and research tools with
  **one structured plan of tasks and sub-tasks** worked in Jerv's own large context: `plan`,
  `task_note`, `ask_owner` with one-tap options, and `save_report` with citations checked
  against a ledger of what tools actually read. Deep research and deepest become research plans, the fan presets
  become plan templates, sub-agents shrink to a `worker` flag on one task, and one keep-going
  rule hands off to a fresh context seeded by the plan instead of summarizing. Approval still
  gates any plan that runs past the turn. `daily_news` keeps its deterministic briefing engine.
  Coder stays separate by owner decision; only its Overview and question-card look is
  borrowed. The pipeline is deleted only after a week's A/B on `candidate_profile`.

- `JERV_CONTEXT_BUDGET_PLAN.md` — rebalance what a jerv turn spends its context on
  (44 tools ≈ 28.7k tokens of schema per turn, nothing carried across sessions). W1 fixes the
  identity paragraph that made the on-box model discount its own prompt; W2 adds a
  cross-session **scratchpad** on a generalized `app.agent_scratchpad` table (the archivist's
  memory migrates into it) split by **write authority** — the agent writes only dated
  `Threads`/`Watch`, injected inside the `briefs.py` untrusted-data sentinel, while
  `Preferences`/`Corrections` are owner-written from the PWA and carry sanctioned-instruction
  framing; W3 puts config-derived lists into the tool schemas at `schemas_for` time. The
  description trim lives in `TOOL_CATALOG_PLAN` W0b, which W2 must land after. **Revised after
  a four-lens adversarial review** (§8); records five deliberate rejections with corrected
  evidence (Python sandbox, skills-in-memory, per-persona sidecars, `anyOf`, catalog W2/W3).
- `PHOTO_ARCHIVE_PLAN.md` — photos and people: family-first face recognition (InsightFace
  `buffalo_l` on the `rapidocr` sidecar, ~a dozen enrolled people, identity from embeddings
  and never from the VLM, face data never off the box) surfaced to jerv as names beside each
  photo, a **People** launcher to enroll the family, then the archive — hash-keyed dedup,
  deterministic dating, Flash-Next captions, CLIP search, notes-backed date inference — and a
  **Photos** launcher to browse it.
- `MUSIC_GEN_PLAN.md` — music generation on the existing opt-in `comfyui` service
  (ACE-Step 1.5 XL Turbo, AMD/gfx1151-validated): a new audio workflow + audio-aware
  driver output path, an owner-only `generated_audio` artifact table, a `generate_music`
  tool, and a MusicScreen — mirroring the shipped image stack. Backend (Waves M0–M3) +
  frontend (M4), with M0 a blocking on-box host-validation spike. Interactive mock:
  `../mocks/music-gen-live/live-music-tool-card.html`.
- `TEACHER_MODE_AGENTS_PLAN.md` — split the `teacher` persona into two agents:
  an owner **instructor** (authors/approves lessons + curricula, assigns to a
  child, reviews results) and a sandboxed non-owner **student** behind an
  anonymous scoped link (a live, KB-less tutor). Clones the shipped intake-link
  substrate; net-new lesson/curriculum domain model + server-owned lesson-runtime
  state machine + two-sided child-safety layer + two UIs. Waves W1–W8 with a hard
  safety gate before child exposure. Backed by the approved component work in
  `../research/teacher-mode/` (`COMPONENT_CATALOG.md`) and the four mocks in
  `../mocks/teacher-mode/`.
- `CONTEXT_COMPACTION_PLAN.md` — **(cold-reviewed &amp; parked — see its §0)** one cross-session context-management capability so a turn
  keeps going when its context fills instead of dying: an on-demand `compact` tool + automatic
  compaction, both inside the shared `AgentLoop` so jerv, sub-agents, jmolt, Tasks, and
  continuations all inherit it. Two-tier eviction — **offload** artifact-backed tool results to
  their `read_artifact` reference line (lossless), **summarize only the remainder** into one
  DATA-fenced synthetic turn after the stable prefix, keeping the last K rounds verbatim and the
  citation side-channel untouched. Accurate triggering off the existing post-hoc token meter (no
  pre-call tokenizer exists) at a conservative window fraction, with `LlmContextOverflowError` as
  a compact-and-retry backstop. Reuses the tool-artifact substrate + the `briefs.py` fence;
  aligns with `../plans/TOOL_CATALOG_PLAN.md` + `JERV_CONTEXT_BUDGET_PLAN.md`; tuned for the weak
  local summarizer (offload &gt; summarize, extractive copying, no summary-of-a-summary) and
  firewalled per non-negotiable #8 (summarizer on the triggering session's scope, most-restrictive
  domain, fenced content stays fenced). Composed from four research passes (loop seam, existing
  machinery, accurate accounting, strategy + safety). Motivated by jmolt's autonomous hour and
  jerv's long fan turns.
- `DEEP_RESEARCH_MODULE_SPLIT_PLAN.md` — break the ~2,300-line `deep_research.py`
  orchestrator monolith into topic modules (`research_sources.py`, `research_directives.py`,
  `research_report_view.py`, `research_backstops.py`), leaving `DeepResearchService` in
  `deep_research.py`. A pure mechanical move with NO behavior change; the one gotcha is
  re-exporting the moved private helpers from `deep_research` so the tests' imports still
  resolve. Its own PR, done in a git-push-capable session. Follows from the scratchpad work
  (PR #1049).
_(`DITOO_PLAN.md` was superseded by `ROOM_ENDPOINT_PLAN.md` when the owner dropped the Ditoo
for two Wi-Fi AMOLED endpoints, and now lives in `../archive/`.
`ROOM_ENDPOINT_PLAN.md` itself was promoted to `../plans/` (Scheduled) on 2026-09-19, when the
two panels arrived and the owner set the constraints that decide its delivery path.
The jcode plans, `GUIDED_INTAKE_PLAN.md`, and `SUBAGENT_SPAWNING_PLAN.md` were
promoted out of the icebox and have since shipped; `JPET_PLAN.md` and `JPET_V2_PLAN.md`
shipped and now live in `../archive/`. `EXTERNAL_VIDEO_INGESTION_PLAN.md`,
`DEEP_RESEARCH_TOOL_PLAN.md`, and
`VIDEO_IMAGE_TOOLS_PLAN.md` were promoted to `../plans/` and are in progress.
`ENTITY_GRAPH_INGEST_V2_PLAN.md` was ratified and promoted to `../plans/` (In progress — V1 landed).
`DEEP_PRODUCE_PLAN.md` was reviewed, hardened, and promoted to `../plans/` (In progress — W1✅ W2✅ W3◻️).
`TOOL_CATALOG_PLAN.md` was promoted to `../plans/` (In progress — W1 umbrellas shipped).
`JMOLT_PLAN.md` was researched (three passes: platform/repo/culture digest, persona
workshop `../research/jmolt/PERSONA_CANDIDATES.md`, threat model
`../research/jmolt/THREAT_MODEL.md`), had its nine owner decisions ratified, and was
promoted to `../plans/` (Scheduled — W1◻️ W2◻️ W3◻️ W4◻️).
`CROSS_TURN_TOOL_RESULTS_PLAN.md` was promoted to `../plans/` (In progress — W0+W1 landed).
`DEEPEST_RESEARCH_TOOL_PLAN.md` was promoted, shipped (R1–R8), and now lives in `../archive/`.
`DYNAMIC_PORTAL_FETCH_PLAN.md` was promoted, shipped (P1–P3, 2026-08), and now lives in `../archive/`.
`GROKIPEDIA_TOOL_PLAN.md` was promoted, shipped (W1–W3, PR #993), and now lives in `../archive/`.
`JMOLT_SITTINGS_PLAN.md` was split out of `CONTEXT_COMPACTION_PLAN.md`, promoted to `../plans/`, and
is in progress (W1 landed).
`MINECRAFT_BEDROCK_PLAN.md` was scoped with the owner over one conversation and promoted to
`../plans/` on 2026-10-10 when M0a (the debug-driven server rig, on by default) was built.
`SDR_RADIO_PLAN.md` was scoped with the owner (seven decisions, a closed GUI gate for the omnibox
tuner), promoted to `../plans/`, and is in progress (S0a — the debug USB probe — landed).)_
`FLASH_ENGINE_QWEN4_MTP_PLAN.md` was scheduled by the owner on 2026-12-05 and promoted to
`../plans/` (In progress — Q1 built).
