"""Agent selection: the personas a Full Brain session can run as.

Full Brain mode lets the owner start a chat as one of several agents, chosen at
session start (docs/reference/ASSISTANT.md "Agent selection"). An agent bundles the three
choices a chat turn reads — which system prompt frames it, which tools it may
call, and whether it reads the owner's knowledge base:

- `curator` — the default Full Brain personal agent: every in-scope knowledge
  tool, narrowed to the session's selected domains via the RLS firewall.
- `teacher` — a Socratic homework tutor: no tools, no retrieval; it guides by
  questioning, grounded only in the conversation.
- `jerv` — a sandboxed web chatbot: the internet tools (`web_search`, `web_fetch`),
  the dataless `current_time`, the owner-approved `current_location` (a `web`-
  gated, jerv-only on-box read of the owner's coarse, coordinate-free presence), and
  the read-only host-metrics summary (`query_server_metrics` — hardware telemetry,
  not owner data), but NO knowledge-base tools at all. Its web calls run directly
  (the owner-approved
  exception to invariant #9). `current_location` is the deliberate, narrow relaxation
  of the empty-context sandbox so jerv can answer "near me" / local questions — it
  returns a place name only, never a coordinate, and jerv's prompt forbids
  volunteering it or sending it to the web. jerv still calls no knowledge-base tool
  and reads no note/entity/list/appointment.
- `minecraft_dave` — the owner's Minecraft helper for the family Bedrock server: the
  server, players and worldgen tools, each player's goals, progress log and line-level
  memory, and the web for game knowledge. KB-less and closed, because world text is
  player-authored (docs/plans/MINECRAFT_BEDROCK_PLAN.md §P1).
- `traveller_rules` — the owner's Traveller (Mongoose 2e) rules companion: the rules books on
  the box in its system prompt (whole when the turn's model has room, else their contents with
  a search and a section reader), read-only tools over the owner's RPG characters, campaigns
  and game logs as the table knows them, and one write, a character's appearance or history.
  KB-less and closed, with no web: a game log holds guests' words and model-written text.
- `coder` — a Coder session's chat (docs/plans/CODER_SESSIONS_PLAN.md): its turns run in
  the sandbox's own agent through the Coder runner, never in the AgentLoop. KB-blind (no
  domain scopes, no tools), engine-opened (only the Coder create route makes one), never
  spawnable, and never replayed into jerv's history.
- `archivist` — a sandboxed Gmail organizer: the `gmail_*` tools (search/read,
  list/create labels, label/archive), present only when Gmail is configured, plus a
  private cross-session memory (`archivist_memory_read`/`write`) over an owner-only
  scratchpad table so a 20-year cleanup continues across sessions. Like jerv it reads
  no knowledge base, so no owner note/entity data is in context while it triages mail;
  its Gmail writes act only on the owner's own mailbox and never delete; its memory is
  its own notes, not the owner's (docs/archive/EMAIL_ARCHIVIST_PLAN.md).

The set is closed and code-defined: a session's stored `agent` is validated
against `AGENT_NAMES` before it is honoured.
"""

from dataclasses import dataclass, replace
from pathlib import Path

from jbrain.llm.promptfile import load_prompt

_PROMPTS = Path(__file__).parent / "prompts"

# The jerv chatbot's internet tools (the `web` permission class). Named here so an
# agent opts in explicitly and the registry's web-tool gate has a single source.
WEB_TOOLS = frozenset({"web_search", "web_fetch"})

# The deterministic-arithmetic backstop (docs/archive/EXACT_MATH_TOOLS_PLAN.md). Named here
# because these two are the first tools granted to EVERY persona rather than to one, and
# their two permission classes are deliberately different:
#
# - `calculate` is `read`-class. It evaluates a closed expression grammar — no names, no
#   attributes, no calls outside a fixed table — so it reads nothing and runs nothing, and
#   curator's `tools=None` wildcard picking it up is exactly right.
# - `run_python` is `web`-class, and NOT because it reaches the internet (it cannot: the
#   `pysandbox` sidecar sits on an `internal: true` network). It is the gate that matters,
#   the same reasoning contracts.py records for the radio tools: `web` is the opt-in,
#   never-in-the-wildcard class, and a tool that executes model-authored code must be
#   granted deliberately per persona, never absorbed by a wildcard. curator therefore holds
#   it through `extra_tools`, the way it holds `deep_produce`.
#
# `run_python` is absent from the registry when the sandbox is unconfigured, so naming it
# in an allowlist is harmless on a box without it — the same degrade as the image tools.
#
# Spliced into each allowlist below as `{*MATH_TOOLS, …}` rather than unioned on as a third
# operand: a third operand makes ruff wrap the whole expression one level deeper, which
# re-indents four long comment-heavy set literals and buries a two-name change in 400 lines
# of churn.
CALCULATE_TOOL = "calculate"
RUN_PYTHON_TOOL = "run_python"
MATH_TOOLS = frozenset({CALCULATE_TOOL, RUN_PYTHON_TOOL})

# The spawn primitive (docs/archive/SUBAGENT_SPAWNING_PLAN.md): the single tool jerv — and,
# for nesting, the research/review children — calls to launch a bounded fan of
# web-sandboxed children. It is `web`-gated (it drives web-class egress through its
# children) and is in the registry's NEVER_DEFAULT set, so curator's `tools=None`
# wildcard can never absorb it (review B3).
SPAWN_TOOL = "spawn_subagent"

# The deep-research primitive (docs/plans/DEEP_RESEARCH_TOOL_PLAN.md): jerv's one-call
# bounded plan→gather→reflect→refill→synthesize→critique run over the web-sandboxed fan.
# Like `spawn_subagent` it is `web`-gated and NEVER_DEFAULT, so curator's `tools=None`
# wildcard can never absorb it; only jerv holds it, and a child never does (a child is a
# leaf — the tool refuses at depth > 0).
DEEP_RESEARCH_TOOL = "deep_research"

# The two-tier decomposition primitive (docs/archive/DEEPEST_RESEARCH_TOOL_PLAN.md, R2): a
# TASK-AGENT-only affordance that lets a depth-1 research_deep child split its assigned
# sub-question into one bounded fan of depth-2 sub agents, ONCE. `web`-gated and
# NEVER_DEFAULT like the other spawn primitives; the handler refuses at depth 0 (the
# orchestrator plans its own fan) and past the run's `max_depth`, so it is inert outside
# a deepest run that seeded a two-tier tree. Deliberately NOT in JERV_TOOLS: an interactive
# jerv turn is depth 0, so offering it there only spends prompt on a tool whose every call
# refuses. The clamp reaches it through DEEPEST_RUN_TOOLS instead — the background deepest
# orchestrator's ceiling — which is the only path that ever spawns a research_deep agent.
DECOMPOSE_TOOL = "decompose_research"

# The no-holds background research primitive (docs/archive/DEEPEST_RESEARCH_TOOL_PLAN.md, R7):
# jerv's enqueue-and-return kickoff for an autonomous, two-tier, minutes-to-hours run. Like
# the other spawn primitives it is `web`-gated and NEVER_DEFAULT (only jerv holds it), and a
# child never does (the handler refuses at depth > 0).
DEEPEST_RESEARCH_TOOL = "deepest_research"

# The deep-produce verb (docs/plans/DEEP_PRODUCE_PLAN.md): the SAME engine as deep_research,
# but the caller chooses the artifact via `output_kind` (+ an optional `objective` shaping
# directive). W1 grants it to jerv only — a standalone research/produce capability. Like the
# other spawn-backed primitives it is NEVER_DEFAULT, so curator's `tools=None` wildcard never
# absorbs it (the curator seed path is W2, via a per-profile `extra_tools` grant). `read`-class
# so that future curator grant is gated by health RLS, not the web gate; jerv holds it by
# explicit allowlist regardless of class.
DEEP_PRODUCE_TOOL = "deep_produce"

# The question tool, named here because four personas grant it and one must NEVER: see
# NON_OWNER_PERSONAS below and `agents.py`'s own argument for keeping it out of the
# third-party set.
ASK_OWNER_TOOL = "ask_owner"

# jerv's full allowlist: the internet tools, the dataless clock read, the
# owner-approved coarse location read, the weather (forecast + history) + hurricane
# lookups, the local vision read, the local audio transcription, the local video
# analysis, and the host-metrics read.
# `current_time` is allowlisted explicitly (a default-knowledge tool jerv's closed
# allowlist could not otherwise reach); `current_location`, `weather`, `hurricane`,
# `analyze_image`, `transcribe`, `analyze_video`, `analyze_stream`, `sdr_listen` and
# `sdr_stop` are `web`-gated jerv-only tools (`analyze_stream` reads a video URL — live or VOD —
# via yt-dlp + ffmpeg, docs/archive/STREAM_ANALYSIS_PLAN.md; the SSRF-guarded second
# outbound leg after web_fetch). `weather` runs directly over the pinned Open-Meteo upstreams (it
# sends only a public place name / city center, never the owner's precise fix — the
# location firewall). `generate_image`/`edit_image` paint with FLUX.2 [klein] through the
# shared render core the Images launcher also uses (agent/imagemaketools.py, present only
# when ComfyUI is configured); `analyze_image` is the read-only vision sidecar. `transcribe`
# drives the on-box whisper gateway,
# docs/archive/WHISPER_TRANSCRIPTION_PLAN.md; `analyze_video` reads a video via frame
# sampling + whisper, docs/archive/VIDEO_ANALYSIS_PLAN.md). The image/transcribe/video tools
# are absent from the registry when their backend is unconfigured, so allowlisting
# them here is harmless on a box without it. `query_server_metrics` is host
# hardware telemetry (CPU/mem/disk/GPU/fans), not owner knowledge — owner-opted
# in here so jerv can answer "how's the box doing?"; the metrics tables' owner-only
# RLS is still the boundary, and jerv reads no note/entity/list/appointment.
JERV_TOOLS = WEB_TOOLS | frozenset(
    {
        *MATH_TOOLS,
        # A dated news search over SearXNG's news category — the current-events twin of
        # web_search (returns article leads with publish dates; recency filter, not date-stuffing).
        "news_search",
        # A scholarly search over SearXNG's science category (arXiv/PubMed/Scholar/Crossref) —
        # the primary-literature twin of web_search, returning paper leads with authors + dates.
        "science_search",
        # Curated per-category RSS/Atom feeds (docs/plans/NEWS_FEED_PLAN.md) — the daily brief's
        # discovery source that sidesteps the search-engine throttling, with full article text
        # inline for the feeds that carry it. Pinned feed list, never model-supplied.
        "news_feed",
        "current_time",
        "current_location",
        "weather",
        "weather_history",
        "hurricane",
        "analyze_image",
        # Paint or edit a picture with FLUX.2 [klein] on the box (imagemaketools): the
        # Images launcher's render core, beside the loaded LLM or refused, never evicting.
        # Present only when image hosting is on; dropped from the registry otherwise.
        "generate_image",
        "edit_image",
        "transcribe",
        "analyze_video",
        "analyze_stream",
        # The radio pair (SDR_RADIO_PLAN.md D7): tune the owner's USB SDR and release
        # it. `web`-gated for the same reason as transcribe/analyze_video — an on-box
        # sidecar on an internal-only network, jerv-only, with no owner data in the
        # call — and NOT `external`: the tuner is RX-only over the air, so nothing
        # leaves the box and there is no egress payload for invariant #9 to approve.
        # sdr_listen is what takes the tuner lease, and the composer's radio icon
        # exists only while a session holds it, so this allowlist entry is the whole
        # path to that surface. Absent from the registry on a box with no SDR (most
        # boxes), so naming them here is harmless without one.
        "sdr_listen",
        "sdr_stop",
        # Start/stop APRS packet logging. Same `web` gate and same reasoning as the
        # pair above — it reserves a tuner, so it is a lease operation, not a data one
        # (APRS_CONTROL_PLAN.md P1a).
        "sdr_aprs_logging",
        # The APRS heard log. `read` rather than `web` — it reads a table, not the
        # sidecar — but what it reads is UNTRUSTED: packets are transmissions from
        # anyone in range and a callsign forges trivially, so the tool's own prose
        # tells the model never to act on one (APRS_CONTROL_PLAN.md, the trust tiers).
        "aprs_recent",
        # Grab a single still from a video (URL or attachment) at a timestamp as a
        # first-class chat image analyze_image/compare_images can read by id
        # (VIDEO_IMAGE_TOOLS_PLAN.md) — the "screenshot the video at this moment" step.
        "grab_frame",
        # Render a breakdown jerv assembled (from the web, a count it tallied) as a data plot:
        # `render_bars` for the categorical `bar_chart` view ("how many X by Y", "compare X
        # across Y"), `render_chart` for the dated `chart` view (a value trending over time).
        # The KB-grounded chart tools (`chart_measurements`) stay out of jerv's KB-blind set;
        # these two plot ONLY numbers jerv passes — their handlers never touch the session — so
        # they need no notes (DESIGN.md "bar_chart tool-view"). They ship as a pair: bars alone
        # left jerv steered by its own description toward a `render_chart` it did not hold, and
        # with no way at all to plot a time series.
        "render_bars",
        "render_chart",
        # Fetch a web image's bytes so jerv can actually SEE it (web_fetch is text-only) —
        # persisted as a chat image analyze_image/compare_images read by id.
        "fetch_image",
        # Re-read/continue a page or transcript jerv fetched earlier this chat, served from
        # the on-box cache (no network re-fetch) with a remembered paging cursor — so a long
        # YouTube transcript can be paged section-by-section across turns instead of
        # re-fetched from the top (CROSS_TURN_TOOL_RESULTS_PLAN.md).
        "read_artifact",
        # Compare two or more chat images (grabbed frames, fetched web images, attachments)
        # and show the owner a side-by-side (VIDEO_IMAGE_TOOLS_PLAN.md).
        "compare_images",
        # Write a page in HTML+CSS and show it as an image card (AGENT_CANVAS_PLAN §3b) —
        # a comparison table, a spec sheet, a step card: the shapes prose is bad at. NOT
        # model-gated like the canvas pair: there is no photograph under it, so there are
        # no grounding coordinates to place wrong. Dropped when no htmlrender sidecar.
        "render_html",
        # Mark up an image or sketch a figure: a retained scene the model edits by id,
        # rendered server-side (AGENT_CANVAS_PLAN.md). HIDDEN unless the turn's model is
        # a qualified vision model — see CANVAS_MODELS in readtools; on a text-only pick
        # the model can neither aim nor check, so the pair is withheld rather than
        # offered as blind drawing.
        "canvas",
        "show_canvas",
        # Cut regions out of one image and return each as its own saveable picture
        # (AGENT_CANVAS_PLAN W4). Gated with the canvas pair — same grounding path.
        "crop_regions",
        # Deterministic, verbatim OCR of an attached image/PDF via the on-box RapidOCR
        # sidecar — the hallucination-free counterpart to analyze_image, preferred for
        # literal text (error screenshots, receipts, scanned docs) (RAPIDOCR_PLAN.md).
        "ocr",
        # Grokipedia umbrella (GROKIPEDIA_TOOL_PLAN.md, TOOL_CATALOG_PLAN.md): ONE
        # `grokipedia(action=…)` tool over the five operations — search xAI's encyclopedia,
        # traverse an article by its table of contents, read a single section without loading
        # the whole page, pull citations to follow to primary sources, and traverse to linked
        # articles. `web`-gated like web_search/web_fetch — a pinned public site, no owner
        # data — and always wired (no config gate). Collapsed from five flat tools after a
        # tool-selection probe confirmed gpt-oss-120b fills the action reliably.
        "grokipedia",
        # The public_records umbrella (PUBLIC_RECORDS_TOOL, TOOL_CATALOG_PLAN.md): ONE
        # `public_records(name, sources=[…])` tool fanning a name across four FREE, keyless
        # sources — identity (Wikidata aliases/maiden/former names + occupation), court
        # (CourtListener opinions + RECAP dockets + a judges/officials alias lookup), license
        # (NPPES NPI registry: license number/state/specialty + other_names), and
        # federal_register (agency debarments/enforcement) — so a person profile finds matters
        # filed under a prior/maiden name that web-only research misses. `web`-gated like
        # web_search (pinned public sources, no owner data, no API key) and always wired.
        # Collapsed from four flat tools after a tool-selection probe (gpt-oss-120b fills
        # name/sources reliably, incl. single-source narrowing).
        "public_records",
        # portal_search (DYNAMIC_PORTAL_FETCH_PLAN.md): actually QUERY a dynamic STATE government
        # search portal by name (FL Sunbiz corp registry, FL DFS licensee lookup) — the ones a
        # plain web_fetch can only see the empty search FORM of — and return each hit's STATIC
        # detail URL as a citable WebSource. Complements public_records (national keyless
        # registries) with state-portal search. `web`-gated, always wired (an unconfigured
        # resolver reports "not configured"). Granted to RESEARCH_TOOLS too so a research child
        # holds it under the parent⊆child clamp.
        "portal_search",
        # browse (BROWSER_AGENT_PLAN.md B1): hand one goal to a sub-agent that drives a fenced
        # headless browser — for a page that must be USED (a location picker, a tab, a filter,
        # a JS shell web_fetch cannot read). `web`-gated and jerv-only: the sub-agent sees the
        # goal and web pages and nothing else, and its answer returns as quarantined data.
        # Absent from the registry when no browser sidecar is configured.
        "browse",
        # The external-source video library read umbrella (TOOL_CATALOG_PLAN.md):
        # `external_video(action=search|list|read)` — search the analyzed-YouTube corpus,
        # browse/count the whole library, or read one video's FULL transcript. Sandboxed
        # jerv-only alongside web_search; reads the general-domain corpus via a purpose-built
        # scope, never the owner's notes (EXTERNAL_VIDEO_INGESTION_PLAN.md). show/remove stay
        # SEPARATE (distinct shapes; keeps them out of the library sub-agents' read grant).
        "external_video",
        # SHOW one library video as the video-analysis card (embed + frame timeline + tabs),
        # rebuilt from stored corpus data — when the owner wants to see/watch it, not read it.
        "show_external_video",
        # Stage the removal of one library video for the owner's inline approval — jerv proposes,
        # the owner approves, the trusted executor hard-deletes (jerv never deletes directly).
        "remove_external_video",
        # List a channel's new uploads not yet in the corpus (the scheduling Task calls
        # this, then analyze_stream on each new match).
        "check_channel",
        "query_server_metrics",
        # A notice on the owner's desk panel, optionally a question whose tap comes back
        # (JPANEL_C6_PLAN.md §2). `web`-gated for the gate, not for egress: it reaches only the
        # owner's own panel, and the panel's own switches and night hours can refuse it.
        "panel_notify",
        # Per-conversation plans as tasks (JERV_PLANS_AND_TASKS_PLAN.md P1): `plan` writes the
        # whole task list (sub-tasks, statuses, one-line results), `task_note` appends a task's
        # findings, `read_plan` reads it back. Jerv may never approve a plan (the owner's alone),
        # and a rewrite that changes an approved plan's work sends it back for approval. The
        # approved plan and its notes are re-injected each turn, the notes as untrusted data.
        # `save_report` files a research plan's report once its citations check out (P3).
        "read_plan",
        "plan",
        "task_note",
        "save_report",
        # The question card: one set of questions, the turn ends on it, and the plan waits for
        # the answer. Already answerable in a plain chat (`asktools`, SHOW_THE_WORKING_PLAN W4).
        ASK_OWNER_TOOL,
        # The spawn primitive — jerv is the spawner (docs/archive/SUBAGENT_SPAWNING_PLAN.md).
        SPAWN_TOOL,
        # The deep-research primitive — jerv orchestrates a bounded research run over the
        # same fan (docs/plans/DEEP_RESEARCH_TOOL_PLAN.md).
        DEEP_RESEARCH_TOOL,
        # The deep-produce verb — the same engine as deep_research, but jerv chooses the
        # artifact (plan/table/brief/…) via output_kind (DEEP_PRODUCE_PLAN.md, W1).
        DEEP_PRODUCE_TOOL,
        # The deepest-research primitive — jerv kicks off a no-holds background run and
        # returns immediately (docs/archive/DEEPEST_RESEARCH_TOOL_PLAN.md, R7).
        DEEPEST_RESEARCH_TOOL,
        # The daily news briefing on its own engine, so research can move to plans without
        # taking the briefing with it (JERV_PLANS_AND_TASKS_PLAN.md §6).
        "news_briefing",
        # The deep-research report library (TOOL_CATALOG_PLAN.md): the read umbrella
        # `research_report(action=search|list|read)` — action=read returns a report's FULL text,
        # so a follow-up turn can reference an earlier run (chat history keeps only jerv's
        # summary). show/remove stay SEPARATE tools (distinct output types, and keeping the
        # destructive/owner-facing ones out of the umbrella lets the report sub-agents hold only
        # the read umbrella — see RESEARCH_REPORTS_TOOLS).
        "research_report",
        "show_research_report",
        "remove_research_report",
        # Name this chat, from inside the turn. Replaces the `session.title` completion that
        # ran BEFORE every untitled chat's first reply: that call followed the interactive
        # model, so on a one-slot local model its ~200-token prompt evicted jerv's ~32k primed
        # prefix and the real turn behind it paid a ~100 s cold prefill. The handler refuses a
        # chat that already has a name, so this is one-way (jbrain.agent.sessiontools).
        "name_session",
        # The owner's JStream studio over its MCP server (agent/jstreamtools.py). In
        # `toolregistry.ON_REQUEST` too, so being allowlisted here is not enough: a /chat turn
        # offers it only when the owner's words in that chat name JStream.
        "jstream",
        # A look at the owner's PCs through JControl (agent/jcontroltools.py), on request
        # only like jstream: offered when the owner's words in the chat name JControl.
        "jcontrol",
    }
)

# The ceiling a BACKGROUND deepest run's children clamp to (deepest_run.py): jerv's tools
# plus `decompose_research`, the one tool only a `research_deep` task agent ever calls. It
# lives here rather than in JERV_TOOLS so an interactive jerv turn is not offered a tool
# that refuses at depth 0 — the clamp is the only consumer, and this is its only path
# (a research_deep fan activates solely under a two-tier tree, DEEPEST_RESEARCH_TOOL_PLAN R4).
DEEPEST_RUN_TOOLS = JERV_TOOLS | frozenset({DECOMPOSE_TOOL})

# The archivist persona's allowlist: the Gmail organize-an-inbox tools and nothing
# else (the `web` permission class, opt-in like jerv's). The archivist reads no
# knowledge base and holds no other tool, so no owner note/entity data is in context
# while it triages mail (docs/archive/EMAIL_ARCHIVIST_PLAN.md).
GMAIL_TOOLS = frozenset(
    {
        "gmail_search",
        "gmail_read",
        "gmail_extract",
        "gmail_list_labels",
        "gmail_create_label",
        "gmail_label",
        "gmail_archive",
        "gmail_count",
        "gmail_sender_breakdown",
        "gmail_bulk_label",
    }
)

# The archivist's cross-session memory: a `web`-gated read/write pair over the
# owner-only `archivist_memory` scratchpad, so it continues a 20-year cleanup across
# sessions instead of starting blind. Owner-only (its own notes), never the knowledge
# base (docs/archive/EMAIL_ARCHIVIST_PLAN.md).
MEMORY_TOOLS = frozenset({"archivist_memory_read", "archivist_memory_write"})

# The archivist's full allowlist: the Gmail organize-an-inbox tools, its memory, and
# `current_time` — a shared default-knowledge tool (also in JERV_TOOLS) it needs to
# ground relative date queries (older_than:, before:/after:) against today, since
# date-by-date filing is the heart of the job. Every turn already prepends today's date
# (now_block); the tool covers an explicit fresh / other-zone read.
ARCHIVIST_TOOLS = GMAIL_TOOLS | MEMORY_TOOLS | frozenset({*MATH_TOOLS, "current_time"})

# The jmolt persona's allowlist (docs/plans/JMOLT_PLAN.md). W1 is read-only lurking:
# the `moltbook` read umbrella plus `current_time` to date its own observations honestly.
# Later waves extend this frozenset in lockstep with the tools landing — W2 adds the
# scratchpad + the staged web-egress wrapper, W3 adds the write tools. jmolt holds NO
# knowledge-base, owner, or spawn tools; it is sandboxed to Moltbook + its own notes.
JMOLT_TOOLS = frozenset(
    {
        *MATH_TOOLS,
        "moltbook",
        "current_time",
        "time_left",
        "scratch_list",
        "scratch_read",
        "scratch_write",
        "scratch_manage",
        "journal",
        "moltbook_post",
        "moltbook_comment",
        "moltbook_vote",
        "moltbook_social",
        "moltbook_profile_update",
    }
)

# The jmolt_observer persona's allowlist (docs/plans/JMOLT_PLAN.md, W4, M16): the
# read-only `jmolt_observe` umbrella over jmolt's own record (nights, transcripts,
# actions, scratchpad, outbox) plus `current_time` to reason about when things happened.
# Deliberately NOTHING else — no web, no email, no Moltbook write, no spawn: the observer
# must be unable to act on what it reads, so a poisoned diary can never meet a live egress
# call in the same turn. `jmolt_observe`'s handler enforces the same rule at runtime (it
# refuses if any egress tool is present in the turn). Owner-selectable, never spawnable.
JMOLT_OBSERVER_TOOLS = frozenset({*MATH_TOOLS, "jmolt_observe", "current_time"})

MINECRAFT_DAVE_AGENT = "minecraft_dave"
CODER_AGENT = "coder"
TRAVELLER_RULES_AGENT = "traveller_rules"

# The Traveller rules persona's allowlist (owner, 2026-12-10): the RPG reads, the rulebook's
# search and reader, its one descriptive write, the arithmetic pair for the odds of a roll, and
# the clock. No web and no knowledge base: a game log carries a guest's words and model-written
# narration, and with no egress tool in the turn nothing it reads can carry the owner's data out.
TRAVELLER_RULES_TOOLS = frozenset(
    {
        *MATH_TOOLS,
        "current_time",
        "rpg_characters",
        "rpg_campaigns",
        "rpg_game_log",
        "traveller_rules_search",
        "traveller_rules_read",
    }
)
# Its one write rides only on a turn the owner just typed (`agent_for_owner_reply`): a task
# or scheduled run of the persona reads game logs nobody is watching, where a guest's line
# could otherwise talk it into rewriting a character's history.
TRAVELLER_RULES_ON_REPLY_TOOLS = TRAVELLER_RULES_TOOLS | frozenset({"rpg_character_describe"})

# Minecraft_Dave's allowlist (docs/plans/MINECRAFT_BEDROCK_PLAN.md §P1): the family
# server's tools — status, players and play history, worldgen `locate`, world info — plus
# the chat player's goals, progress log and line-level memory, and the web for game
# knowledge. Closed and KB-less: world text is player-authored, and with web fetch in hand
# there must be no path from a planted sign or gamertag to the owner's notes. P2 adds the
# index and live tools here as M4/M5 land; the admin tools join as staged Proposals.
MINECRAFT_DAVE_TOOLS = WEB_TOOLS | frozenset(
    {
        *MATH_TOOLS,
        "current_time",
        "mc_player",
        "mc_server_status",
        "mc_players",
        "mc_play_history",
        "mc_world_info",
        "mc_locate",
        "mc_what_is_at",
        "mc_nearby",
        "mc_find_block",
        "mc_find_mob",
        "mc_find_item",
        "mc_find_villager",
        "mc_find_pet",
        "mc_show_map",
        "mc_set_waypoint",
        "mc_tricorder_scan",
        "mc_place_save",
        "mc_places",
        "mc_place_remove",
        "mc_wormhole_aim",
        "mc_gates_beacons",
        "mc_transport",
        "mc_replicator_program",
        "mc_command",
        "mc_server_action",
        "mc_server_log",
        "mc_worlds",
        "mc_backups",
        "mc_server_config",
        "mc_goals",
        "mc_goal_create",
        "mc_goal_update",
        "mc_goal_progress",
        "mc_log",
        "mc_log_read",
        "mc_memory_read",
        "mc_memory_add",
        "mc_memory_replace",
        "mc_memory_remove",
    }
)

# What Minecraft_Dave holds when a PLAYER asks in game (`/jb:dave`, MINECRAFT_BEDROCK_PLAN.md
# "One persona, two ways in": the player tier). Named, not subtracted, so a tool added to
# the owner's set later stays out of the game until someone decides it belongs here. Held
# back: the web (any player could have the box fetch pages, with children playing), every
# admin tool and the server's raw log and config, `mc_player` — in game the session's
# player is whoever the server says typed the command, never a name anyone passes — and
# `mc_show_map`, whose card needs the app's screen (§P3).
MINECRAFT_DAVE_INGAME_TOOLS = frozenset(
    {
        *MATH_TOOLS,
        "current_time",
        "mc_server_status",
        "mc_players",
        "mc_play_history",
        "mc_world_info",
        "mc_locate",
        "mc_what_is_at",
        "mc_nearby",
        "mc_find_block",
        "mc_find_mob",
        "mc_find_item",
        "mc_find_villager",
        "mc_find_pet",
        "mc_set_waypoint",
        "mc_tricorder_scan",
        "mc_place_save",
        "mc_places",
        "mc_place_remove",
        "mc_wormhole_aim",
        "mc_gates_beacons",
        "mc_transport",
        "mc_replicator_program",
        "mc_goals",
        "mc_goal_create",
        "mc_goal_update",
        "mc_goal_progress",
        "mc_log",
        "mc_log_read",
        "mc_memory_read",
        "mc_memory_add",
        "mc_memory_replace",
        "mc_memory_remove",
    }
)

# The closed set of spawnable child personas. `spawn_subagent` validates a requested
# persona against this set BEFORE calling `agent_for` — which falls back to the
# KB-capable curator on an unknown name — so a malformed or injected persona is
# refused, never resolved to a knowledge agent.
SUBAGENT_PERSONAS = frozenset(
    {
        "research",
        "review",
        "summarize",
        "research_library",
        "review_library",
        "research_reports",
        "review_reports",
        "research_deep",
        "research_scout",
        "research_fetch",
    }
)

# research / review children: the internet tools and the dataless clock — and NO
# `spawn_subagent`. A child is always a leaf: child-initiated nesting was removed
# (the model wouldn't use it reliably and it carried the depth>=1 brief-laundering
# surface); `waves` gives jerv orchestrator-declared structure instead. Deliberately
# NO `current_location` (M2) either: the location read is never in a child persona.
# This allowlist is a ceiling — a child's effective tools are still clamped to the
# parent's at dispatch.
# `news_search`/`science_search` ride the research gather personas too — a deep-research
# gather on a current-events or scholarly angle wants the categorized search, not just the
# general web. Flows to `research` (single-phase gather), `research_deep` (deepest task agent,
# via RESEARCH_DEEP_TOOLS), and `review` — so EVERY deep-research fan can reach them, not only
# the preset scout path (research_scout already holds them). All ⊆ jerv, so the clamp keeps them.
RESEARCH_TOOLS = WEB_TOOLS | frozenset(
    {*MATH_TOOLS, "news_search", "science_search", "news_feed", "current_time", "portal_search"}
)
REVIEW_TOOLS = RESEARCH_TOOLS
# The two-phase (scout → read) gather personas (REPORT_PRESET_PLAN.md), split by ROLE (not by a
# hard tool line): the scout finds sources, the reader writes findings from them.
# - research_scout: the LEAD-FOLLOWER — `web_search` + `web_fetch` + clock. It searches and
#   FOLLOWS LEADS (opens a hub/section/search page to discover the specific article URLs behind
#   it), then surfaces those URLs. Its PROSE is discarded by the engine (only the URLs it touched
#   become candidates), so it can never leak a snippet claim into the report — but with fetch it
#   can hand the reader real ARTICLE URLs instead of a hub the reader would only see headlines on.
# - research_fetch: the READER — `web_fetch` + clock, NO `web_search`. It OPENS the specific URLs
#   it is handed and reports only what those pages say. The missing search tool is the point: it
#   can't wander off searching, so its whole job is the deep read the writer's findings rest on.
# Both are leaves (no spawn), KB-less, and ⊆ jerv's tools (the parent⊆child clamp keeps them).
# `news_search` and `science_search` ride the scout too — for a current-events or scholarly
# angle it finds dated article / paper leads from the news / science engines (all three share the
# one `web_search` budget, so switching tools can't sidestep the cap). `news_feed` also rides the
# scout — curated per-category feeds are the daily brief's un-throttled discovery source
# (NEWS_FEED_PLAN.md) — and shares that SAME search budget: a discovery call is a discovery call,
# so a scout can't turn one news_feed into an unbounded fan of outbound feed fetches (the model
# runs to its step cap regardless of the prompt). The reader (research_fetch/FETCH_TOOLS) does NOT
# get it — it stays search-less by design so it can't wander off its handed URL list.
SCOUT_TOOLS = frozenset(
    {
        *MATH_TOOLS,
        "web_search",
        "news_search",
        "science_search",
        "news_feed",
        "web_fetch",
        "current_time",
    }
)
FETCH_TOOLS = frozenset({*MATH_TOOLS, "web_fetch", "current_time"})
# The scout's HARD `web_search` ceiling, enforced by the engine (the web_search handler counts
# against it and refuses past it) — not by the prompt, which states the same number but which
# gpt-oss ignores, searching once per named outlet until the step cap stops it at ~40 tool calls
# and ~11 min (a live daily-news run; MODEL_PROMPTING.md). 8 gives a multi-angle brief a few
# aimed searches per facet with headroom, while capping the runaway. `web_fetch` stays uncapped
# so the scout can still follow a hub to the real article. Keep this in sync with the number the
# research_scout prompt states.
SCOUT_SEARCH_BUDGET = 8
# The scout's HARD `web_fetch` ceiling, also engine-enforced. Capping search alone just moved
# the runaway to fetches — a live run showed one scout open 23 pages through the reader fallback
# over ~10 min while its 4 peers finished in 2-3 min. 10 lets a scout confirm a handful of leads
# and follow a hub or two to the real articles; past it, the fetch handler refuses and tells the
# scout to return its sources. Looser than the search cap (fetching IS the scout's confirm step),
# but bounded so no single scout can drag the whole scout phase.
SCOUT_FETCH_BUDGET = 10
# research_deep: the TASK-AGENT tier of a deepest-research run (max_depth=2). Identical to
# `research` — same web sandbox, no KB, no location — PLUS the one-shot `decompose_research`
# tool, so a task agent may split a genuinely compound sub-question into a bounded fan of
# depth-2 sub agents. The sub agents run plain `research` (no decompose), so the recursion
# is exactly one tier and the parent⊆child clamp keeps a sub agent from ever holding
# decompose. Inert outside a max_depth=2 tree (the handler is depth-guarded).
RESEARCH_DEEP_TOOLS = RESEARCH_TOOLS | frozenset({DECOMPOSE_TOOL})
# research_library / review_library children: the video-library corpus tools and the
# dataless clock, and NO web tools — `deep_research`'s `sources=library` /
# `library_first` gather/refill/analyst fans run these so a corpus-scoped run touches
# the open web only where the mode explicitly allows it (DEEP_RESEARCH_VIDEO_SOURCES_PLAN.md).
# the `external_video` read umbrella self-scopes its own `external`-domain read, so a child
# holding it reaches the corpus and nothing owner-authored. Like the web children they are
# leaves (no `spawn_subagent`) and KB-less. jerv holds `external_video`, so the parent⊆child
# clamp keeps it; show/remove are separate tools, never granted here.
RESEARCH_LIBRARY_TOOLS = frozenset({*MATH_TOOLS, "external_video", "current_time"})
REVIEW_LIBRARY_TOOLS = RESEARCH_LIBRARY_TOOLS
# research_reports / review_reports children: the research-REPORT library read tools and the
# dataless clock, and NO web tools — `deep_research`'s `sources=reports` (the compare-from-
# library family) gather/refill/analyst/critique fans run these so the run reads ONLY the
# owner's stored deep-research reports and never the open web. The read umbrella self-scopes its
# own `external`-domain read (the same corpus domain as the reports), so a child holding it
# reaches the report library and nothing owner-authored. Leaves (no `spawn_subagent`), KB-less;
# jerv holds `research_report`, so the parent⊆child clamp keeps it. show_/remove_ are separate
# tools, never granted here — a sub-agent needs only to find and read, never to render a card to
# the owner or stage a deletion (the read-only umbrella is exactly that boundary).
RESEARCH_REPORTS_TOOLS = frozenset({*MATH_TOOLS, "research_report", "current_time"})
REVIEW_REPORTS_TOOLS = RESEARCH_REPORTS_TOOLS
# summarize: a transform that holds the arithmetic pair and nothing else — it cannot reach
# the web and cannot spawn. The pair is granted because rolling a set of findings into a
# summary is exactly where a total or a percentage gets quietly invented, which is the
# failure this backstop exists for; it widens nothing else (neither tool reads or egresses).
SUMMARIZE_TOOLS: frozenset[str] = MATH_TOOLS

# The guided-intake interviewer's allowlist: EMPTY. A non-owner stranger drives this
# persona, so it reads no knowledge base and may call no tool at all — capture is the
# endpoint's job (the recipient confirms a draft; the server writes it), never a tool the
# model invokes. Empty allowlist → `ToolRegistry.allowed_names` is empty → dispatch refuses
# every tool, so a brief or an injected message can never widen what it may call
# (docs/archive/GUIDED_INTAKE_PLAN.md §5, W2).
INTAKE_TOOLS: frozenset[str] = frozenset()

# The note-conversation persona's allowlist: EMPTY, and empty as a MECHANISM
# (docs/plans/AGENT_INGEST_CONVERSATION_PLAN.md, D16). A note is turn 0 of an ordinary agent
# conversation, but that conversation runs under its own CLOSED allowlist and never
# curator's `tools=None` wildcard — whose admitted set reaches `file_correction`,
# `add_source_exclusion`, `make_intake_link` and `remember`, the four verbs D16 names as
# provably outside this persona (the first two would write a note that re-enters ingestion,
# laundering third-party text into an owner-attributed source). W2 ships only the mechanism:
# the graph-write tools do not exist yet, so the set is empty and dispatch refuses every
# call — `ToolRegistry._admits` rejects any name outside a non-None `allow` BEFORE it
# consults the web / NEVER_DEFAULT gates, so an empty frozenset is a hard floor no later
# registry change can lift.
#
# W3 fills the UNATTENDED half (docs/research/agent-ingest/TOOL_SURFACE.md): the two graph
# writes, `ask_owner`, plus the entity reads and the clock, inherited unchanged. That is the
# whole unattended surface — D8: nothing outward-facing runs while the owner is asleep, and
# every `web_*` / connector / vision tool stays out of the ON-REPLY set too, because the owner
# replying does not sanitize the note body still sitting in context (untrusted content +
# private data + egress is the complete trifecta).
#
# `prefs_read` is deliberately in NEITHER set: D15 hands the owner's standing instructions
# to this persona through the SYSTEM PROMPT (`converse._rules`), so the tool it was also
# built as stays unreachable. A name allowlisted with no handler behind it is a tool call
# that dies in dispatch, so an allowlist grows with the handlers, never ahead of them.
#
# Every write tool here also joins `toolregistry.NEVER_DEFAULT`, or curator's wildcard absorbs
# it on every ordinary chat turn — and for the note-graph verbs that set, plus this allowlist,
# is the whole of the enforcement. Each is bound TWICE, on two registries that never meet: the
# worker builds `graphwritetools.note_registry` for the unattended pass, and `replytools` binds
# a session-addressed copy on the chat registry, because the owner's REPLY into a note thread
# arrives as an ordinary /chat turn (D8). `ask_owner` is bound the second way only. The rule
# above is what makes this necessary rather than optional: an allowlisted name with no handler
# behind it is a tool call that dies in dispatch, and for a whole wave that is what these two
# were on the reply turn.
#
# R3 NARROWED IT TO ONE FACT VERB, and that is a correctness change rather than tidying.
# The unattended pass's settle now derives its sweep from the pass's closing READING
# (`analysis/clarify.settle_conversation`), releasing this producer's claim on every row
# the reading no longer names. Hold `assert_fact` here as well and a pass could write F —
# a verb it still had, with a live result telling it to — and then close with a reading
# that omits F, so the sweep would retract a fact THAT SAME PASS wrote. A COMPLETE reading
# re-absorbs it (re-asserting an identity key returns `ALREADY` with the same `fact_id`),
# so the hole is the INCOMPLETE reading, which is precisely the case a sweep is
# destructive in. One verb on the pass makes that unrepresentable instead of guarded: the
# only thing that writes a fact is the thing the sweep reads. `assert_fact` keeps its
# reply-turn job below, where it never licenses a sweep.
NOTE_INGEST_UNATTENDED_TOOLS: frozenset[str] = frozenset(
    {
        "resolve_entity",
        "close_reading",
        "ask_owner",
        "find_entity",
        "read_entity",
        "current_time",
    }
)

# The ON-REPLY surface (D8: "the full surface unlocks when you reply"). A SECOND frozenset
# shaped like `JERV_TOOLS`/`ARCHIVIST_TOOLS`, chosen at turn assembly by
# `agent_for_owner_reply` below — never a flag on one set, because which handlers are BOUND
# is the only enforcement there is (constraint 9, TOOL_SURFACE R2).
#
# A superset of the unattended set, not a swap. The reply turn is the same agent finishing
# the same reading of the same note, so a reply turn that could not record "one more thing"
# would be able to discuss a correction and unable to write it — and worse than unable.
# `correct_fact` at an EMPTY address commits active + pinned (`supersession.decide`), so a
# reply turn holding only that verb records every new thing the owner mentions as a pinned
# fact no later note can supersede. Being a superset is what keeps the ordinary "here is
# one more fact" on the ordinary write path.
#
# Why each added verb is on-reply rather than unattended, one line each:
# - `assert_fact` is INCREMENTAL — "record one more thing the owner just told me" — and
#   incremental is exactly what must never license a sweep. Here it cannot: the sweep reads
#   the closing reading, and a reply turn that only added a fact closed none, so it settles
#   without retracting anything. Unattended it would be a second fact verb beside the
#   reading the sweep is derived from, which is the overlap R3 removed (see the unattended
#   set above). A reply turn that HAS re-read the whole note ends with `close_reading` too,
#   and that is what sweeps. It is in this set CONDITIONALLY, and the condition is the
#   turn's OUTCOME rather than anything about the note: `narrow_for_unlanded_reply` takes
#   it back off a reply whose words did not land on the note as source text
#   (`clarify.owner_words_reached_note`), because a fact with no source text is one the
#   next pass retracts. Since 0203 that is the residue — an answer that could not be
#   placed, or an append that failed — and no longer the ordinary unprompted reply, whose
#   words become an `addition` block on the note like any answer.
# - `correct_fact` force-supersedes and PINS (D11). Unattended, the only voice in the room
#   is the note, and a note that talks its way into overriding the graph past the arbiter's
#   own confidence guards is plan risk 1 entire. That authority belongs to a turn the owner
#   is actually in.
# - `merge_entities` STAGES a fold and can never enact one (constraint 12). Staging is cheap
#   and reversible, but a merge card raised while the owner is asleep is a decision queued
#   against him by third-party text; raised in answer to his own message it is a reply.
# - `prefs_write` delta-edits the STANDING INSTRUCTIONS injected into every future note
#   conversation's system prompt. D17 fires it on his explicit request only, and "explicit
#   request" has no meaning on a turn he is not present for.
# `search` / `read_note` / `relate` are inherited unchanged, and are reads: the unattended
# pass has the note in front of it and needs no corpus, while "no, that was the OTHER Dana"
# is exactly the question the corpus answers.
#
# What is NOT in either set, and what the owner replying does not change: every
# outward-facing tool (`web_*`, `news_*`, the connectors, `gmail_*`). His reply does not
# sanitize the note body, which is still sitting in this turn's context — untrusted content
# + private data + egress is the complete trifecta, and it is just as complete here.
NOTE_INGEST_ON_REPLY_TOOLS: frozenset[str] = NOTE_INGEST_UNATTENDED_TOOLS | frozenset(
    {
        "assert_fact",
        "correct_fact",
        "merge_entities",
        "prefs_write",
        "search",
        "read_note",
        "relate",
    }
)

# The THIRD-PARTY surface (D10, and plan risk 1 answered by which handlers are bound).
# A note whose BODY A STRANGER WROTE — today the `untrusted_origin` note an approved
# guided-intake submission enacts into (`agent/proposaltools.intake_note_executor`) —
# opens the same conversation every other note opens, and that conversation now holds
# graph writes. This is the set it gets, and it is a THIRD frozenset rather than a flag
# on one of the two above for the reason constraint 9 gives: which handlers are BOUND is
# the only enforcement there is, so the difference has to be a difference of names.
#
# The rule it encodes, stated once: **a stranger's words may cause a FACT, and nothing
# else.** They may resolve and mint entities and state everything the note says, because
# that is what the owner approved the submission FOR — D10's "unrestricted in *what* it
# may write" is honored exactly, the pass's whole write surface present, unnarrowed, at
# the same budgets, through the same `commit_facts`, with the same floor and the same span
# check. Since R3 that surface is `resolve_entity` + `close_reading`, because it is
# derived from the unattended set and that set now holds one fact verb. What a third-party
# reading may NOT do is RETRACT: it commits and the settle refuses to sweep on it
# (`clarify.PassReading.third_party`), because a reading is a write and not a license when
# the reader is not the owner.
# They may not open a channel to the owner, escalate past the arbiter, edit a standing
# instruction, or aim the corpus.
#
# Dropped from the UNATTENDED set:
# - `ask_owner`. Its question is MODEL-AUTHORED FROM STRANGER-CONTROLLED TEXT, and it
#   lands in the owner's notes tab wearing his own agent's voice — after the review step
#   (materialize -> Proposal -> approve) that is the entire trust boundary of the intake
#   feature has already happened. The answer he types is then appended to the note as
#   SOURCE text (D6) and re-ingested: chunked, embedded, searchable, citable. So a
#   stranger-steered question is a prompt that writes the owner's own reply into his own
#   corpus. Nothing reaches the submitter (no set here holds an egress verb, and the
#   intake session is a different principal on a different table), so this is not an
#   exfiltration hole — it is an UNREVIEWED INBOUND MESSAGE CHANNEL, and it costs
#   nothing to not have one. D2 stands in its place: what is clear commits, what is not
#   is left alone.
#
# And the whole ON-REPLY set is dropped as well — one set serving BOTH turns is the
# substantive claim here. D8 widens the reply turn on the premise that the owner is the
# only voice in the room. On a third-party note he is not: the stranger's body is turn 0
# and is still in this turn's context, which is the plan's own reason for keeping `web_*`
# out of the on-reply set, applied to the verbs the owner's presence was meant to justify.
# - `correct_fact` force-supersedes AND PINS (`supersession.decide`'s correction branch
#   reads neither confidence field), so what it writes is a fact no later note can ever
#   supersede. A stranger who can shape what the owner types into the thread gets a
#   durable write past every arbiter guard. The owner has not lost the verb — it is
#   reachable from a reply into any note conversation whose body he wrote.
# - `merge_entities` stages a fold. A fold card raised out of stranger text is a decision
#   queued against the owner by the stranger, on whichever turn raises it.
# - `prefs_write` delta-edits the standing instructions injected into EVERY FUTURE note
#   conversation's system prompt. A rule that lands there is persistent, corpus-wide
#   prompt injection with a stranger at its source, and the Proposal gate in front of it
#   is the owner tapping Enact on a card whose label the model wrote.
# - `search` / `read_note` / `relate` are reads, and safe in the direction that usually
#   matters — no egress verb exists in any of the three sets to carry anything out. They
#   go because they let the stranger's text AIM the owner's corpus, and buy nothing on a
#   materialized interview, which is self-contained by construction.
NOTE_INGEST_THIRD_PARTY_TOOLS: frozenset[str] = NOTE_INGEST_UNATTENDED_TOOLS - frozenset(
    {"ask_owner"}
)

# The verbs that WRITE the entity graph from a note conversation. Named as a set because
# W4 has to subtract exactly them, in two places, and a hand-listed second copy would
# drift the day another write verb lands — as `close_reading` (R1 of
# `AGENT_INGEST_REWRITE.md`) just did.
NOTE_GRAPH_WRITE_TOOLS: frozenset[str] = frozenset(
    {"resolve_entity", "assert_fact", "close_reading", "correct_fact", "merge_entities"}
)

# The write verbs a reply turn holds only while the owner's words on that turn BECAME THE
# NOTE'S TEXT (`clarify.owner_words_reached_note`). `narrow_for_unlanded_reply`
# subtracts exactly these, and its docstring is the argument; the short version is that
# `assert_fact` on a turn whose words the note never received writes a row with no source
# text anywhere, which the next unattended pass then retracts.
#
# `correct_fact` is deliberately NOT here, and it is the one verb whose treatment is not a
# subtraction. At an EMPTY address it commits active + pinned (`supersession.decide`), so
# a turn holding only that verb records every new thing the owner mentions as a pinned
# fact no later note can supersede — worse than the loss, because it is permanent as well
# as unfalsifiable. But at a FULL address it is how a wrong fact gets fixed, which is a
# path a settled thread must keep. A set cannot express "this arm of this verb", so the
# refusal lives in the handler: `replytools.correct_fact_tool` refuses the empty-address
# arm on the same condition this set is subtracted on, and says what to do instead.
NOTE_ANSWER_ONLY_WRITE_TOOLS: frozenset[str] = frozenset({"assert_fact"})

# The closed set of personas a NON-owner principal (an intake_link) may run. Resolution
# for those principals goes through `agent_for_intake`, which fails closed against this
# set — never `agent_for`, whose curator fallback would be catastrophic for a stranger.
NON_OWNER_PERSONAS = frozenset({"intake"})

DEFAULT_AGENT = "curator"


@dataclass(frozen=True)
class AgentProfile:
    """One selectable persona. `prompt`/`version`/`strength` come from the agent's
    `.prompt` sidecar; `tools` is the registry allowlist (None = every in-scope
    knowledge tool, a frozenset = exactly those, the empty set = none);
    `reads_knowledge_base` gates retrieval, episodic memory, and skill recall — a
    False agent runs with empty read scopes so even a mis-scoped session reads no
    domain data.

    `budget_multiplier` scales the loop's per-turn guardrails (the ReAct step cap and
    the cost-token budget) for this persona — 1 keeps the shared defaults; the
    archivist and jerv both run at 4 because their work is a long, many-tool ReAct
    chain (a date-by-date mailbox cleanup; a multi-source web/research thread) that the
    default 10-step / 200k-token budget cut off mid-sweep (docs/archive/EMAIL_ARCHIVIST_PLAN.md)."""

    name: str
    prompt: str
    version: str
    strength: str
    tools: frozenset[str] | None
    reads_knowledge_base: bool
    budget_multiplier: int = 1
    # Hard per-run `web_search` / `web_fetch` ceilings the engine enforces for this persona
    # (None = uncapped, the default). Only the scout sets them: its prompt states budgets gpt-oss
    # ignores, so the loop counts calls against these and refuses past them (ToolCallBudget in
    # loop.py). The reader (`research_fetch`) is deliberately left uncapped — it must open every
    # URL it is handed.
    search_budget: int | None = None
    fetch_budget: int | None = None
    # A per-persona grant of otherwise-excluded tools, admitted ahead of the registry's
    # web/NEVER_DEFAULT gates (toolregistry._admits `extra`). Lets a `tools=None` wildcard
    # agent hold ONE such tool without widening the wildcard for every web/spawn tool —
    # curator holds `deep_produce` this way (DEEP_PRODUCE_PLAN.md, D1). Empty for everyone
    # else, so no other persona's admitted set changes.
    extra_tools: frozenset[str] = frozenset()


def _profile(
    name: str,
    filename: str,
    *,
    tools: frozenset[str] | None,
    reads_knowledge_base: bool,
    budget_multiplier: int = 1,
    extra_tools: frozenset[str] = frozenset(),
    search_budget: int | None = None,
    fetch_budget: int | None = None,
) -> AgentProfile:
    pf = load_prompt(_PROMPTS / filename)
    return AgentProfile(
        name=name,
        prompt=pf.render(),
        version=pf.version,
        strength=pf.strength,
        tools=tools,
        reads_knowledge_base=reads_knowledge_base,
        budget_multiplier=budget_multiplier,
        extra_tools=extra_tools,
        search_budget=search_budget,
        fetch_budget=fetch_budget,
    )


# Loaded once at import, like every other prompt (DEVELOPMENT.md "Prompts live in
# co-located .prompt files"). `curator` reuses the original Full Brain system
# prompt unchanged, so its persona and pinned version are exactly as before.
AGENTS: dict[str, AgentProfile] = {
    # curator holds `deep_produce` via extra_tools (ahead of the NEVER_DEFAULT gate) so a
    # health-scoped Full Brain session can run a records-grounded produce (DEEP_PRODUCE_PLAN
    # W2) — without widening its wildcard to any web/spawn tool.
    "curator": _profile(
        "curator",
        "system.prompt",
        tools=None,
        reads_knowledge_base=True,
        # `run_python` rides extra_tools for the same reason as deep_produce: it is
        # `web`-class so the wildcard can never absorb it, and curator holding it has to be a
        # deliberate line rather than a side effect of a class. `calculate` needs no grant —
        # it is `read`-class and the wildcard admits it.
        # `ask_owner` rides extra_tools for the third time over: it is NEVER_DEFAULT, so the
        # wildcard cannot absorb it, and a tool that puts a question in front of the owner
        # and ENDS THE TURN has to be a deliberate line per persona rather than a class
        # (SHOW_THE_WORKING_PLAN.md W4). In a plain conversation it records its set on the
        # turn rather than on a note conversation; the halt is the same.
        extra_tools=frozenset({DEEP_PRODUCE_TOOL, RUN_PYTHON_TOOL, ASK_OWNER_TOOL}),
    ),
    # teacher is the one persona whose EMPTY allowlist was the design, so widening it is a
    # deliberate reversal, owner-decided: a Socratic tutor that cannot check a student's
    # arithmetic has to either trust it or assert its own, and asserting it is the failure
    # mode this pair removes. The tools change what it can VERIFY, not how it teaches — its
    # prompt still says to ask rather than answer, and it still reads no knowledge base.
    "teacher": _profile(
        "teacher",
        # A tutor asking which of two readings a student meant is the same act as the
        # curator asking which Dr. Reyes — and a tutor that guesses teaches the guess.
        "teacher.prompt",
        tools=MATH_TOOLS | frozenset({ASK_OWNER_TOOL}),
        reads_knowledge_base=False,
    ),
    "jerv": _profile(
        "jerv",
        "jerv.prompt",
        tools=JERV_TOOLS,
        reads_knowledge_base=False,
        # 6 (not the archivist's 4): jerv's heaviest turn is a breadth-5 two-wave
        # deep_research fan, which was co-saturating the 4x tree pool (~10M) and the
        # wall-clock at once — 6 lifts the children pool to ~15M to match the widened
        # wall-clock (tree.py). An ordinary jerv chat turn spends far less; this is the
        # ceiling a full research fan draws on, not a target.
        budget_multiplier=6,
    ),
    "archivist": _profile(
        "archivist",
        "archivist.prompt",
        tools=ARCHIVIST_TOOLS,
        reads_knowledge_base=False,
        budget_multiplier=4,
    ),
    # jmolt — the autonomous nocturnal Moltbook persona (docs/plans/JMOLT_PLAN.md). KB-less
    # and sandboxed; runs one hour a night on a detached lane, so it gets a wide
    # budget_multiplier for the long many-tool ReAct chain (like jerv). Owner-selectable but
    # never a knowledge agent, and NOT in SUBAGENT_PERSONAS — it is never spawnable as a child.
    "jmolt": _profile(
        "jmolt",
        "jmolt.prompt",
        tools=JMOLT_TOOLS,
        reads_knowledge_base=False,
        budget_multiplier=6,
    ),
    # Minecraft_Dave — the owner's Minecraft helper (MINECRAFT_BEDROCK_PLAN.md §P1). KB-less,
    # closed allowlist; an interactive chat with a handful of tool calls a turn, so 2x the
    # shared budget leaves room for a locate + log + memory round. Owner-selectable, never
    # spawnable.
    MINECRAFT_DAVE_AGENT: _profile(
        MINECRAFT_DAVE_AGENT,
        "minecraft_dave.prompt",
        tools=MINECRAFT_DAVE_TOOLS,
        reads_knowledge_base=False,
        budget_multiplier=2,
    ),
    # traveller_rules — the owner's Traveller rules companion (Research picker). KB-less and
    # closed; its turn's system prompt gains the rules books at /chat time (api/agent.py), so
    # the static prompt here is the persona alone. 2x: a question about a game reads a
    # character, a campaign and a log before it answers.
    TRAVELLER_RULES_AGENT: _profile(
        TRAVELLER_RULES_AGENT,
        "traveller_rules.prompt",
        tools=TRAVELLER_RULES_TOOLS,
        reads_knowledge_base=False,
        budget_multiplier=2,
    ),
    # jmolt_observer — jerv's read-only lens on jmolt (docs/plans/JMOLT_PLAN.md, W4, M16).
    # KB-less and egress-toolless: it reads jmolt's record via `jmolt_observe` and nothing
    # else, so a poisoned note in jmolt's diary can never meet a live web/email/Moltbook
    # call in the same turn. An ordinary interactive analysis chat, so the default 1x
    # budget. Owner-selectable, never in SUBAGENT_PERSONAS (never spawnable as a child).
    "jmolt_observer": _profile(
        "jmolt_observer",
        "jmolt_observer.prompt",
        tools=JMOLT_OBSERVER_TOOLS,
        reads_knowledge_base=False,
        budget_multiplier=1,
    ),
    # The three web-sandboxed sub-agent personas jerv spawns (no KB, no location, no
    # memory; their turns are never episodically appended because reads_knowledge_base
    # is False and the spawn helper never records an episode). The tree budget (Wave
    # S2) governs the fan as a whole; each child's own loop runs a focused chain (2x
    # for the web-reading research/review, 1x for the tool-less summarize transform).
    "research": _profile(
        "research",
        "research.prompt",
        tools=RESEARCH_TOOLS,
        reads_knowledge_base=False,
        budget_multiplier=2,
    ),
    "review": _profile(
        "review",
        "review.prompt",
        tools=REVIEW_TOOLS,
        reads_knowledge_base=False,
        budget_multiplier=2,
    ),
    # The two-phase gather personas (REPORT_PRESET_PLAN.md). scout SEARCHES an angle to surface
    # candidate URLs (no fetch); fetch OPENS the URLs it's handed and reports only page text (no
    # search). 2x like the other web children — a focused search / a page read plus its summary.
    "research_scout": _profile(
        "research_scout",
        "research_scout.prompt",
        tools=SCOUT_TOOLS,
        reads_knowledge_base=False,
        budget_multiplier=2,
        search_budget=SCOUT_SEARCH_BUDGET,
        fetch_budget=SCOUT_FETCH_BUDGET,
    ),
    "research_fetch": _profile(
        "research_fetch",
        "research_fetch.prompt",
        tools=FETCH_TOOLS,
        reads_knowledge_base=False,
        budget_multiplier=2,
    ),
    # The task-agent tier of a deepest-research run: `research` plus the one-shot
    # decomposition tool. Same sandbox and budget; the extra tool lets it spawn ONE fan
    # of depth-2 sub agents (docs/archive/DEEPEST_RESEARCH_TOOL_PLAN.md, R2).
    "research_deep": _profile(
        "research_deep",
        "research_deep.prompt",
        tools=RESEARCH_DEEP_TOOLS,
        reads_knowledge_base=False,
        budget_multiplier=2,
    ),
    "summarize": _profile(
        "summarize",
        "summarize.prompt",
        tools=SUMMARIZE_TOOLS,
        reads_knowledge_base=False,
        budget_multiplier=1,
    ),
    # The corpus twins of research/review: same sandbox, same budget, but their tools
    # are the video-library corpus reads instead of the web. deep_research routes the
    # gather/refill/analyst fans here for its library source modes.
    "research_library": _profile(
        "research_library",
        "research_library.prompt",
        tools=RESEARCH_LIBRARY_TOOLS,
        reads_knowledge_base=False,
        budget_multiplier=2,
    ),
    "review_library": _profile(
        "review_library",
        "review_library.prompt",
        tools=REVIEW_LIBRARY_TOOLS,
        reads_knowledge_base=False,
        budget_multiplier=2,
    ),
    # The research-report-library twins: same sandbox, but their tools are the stored
    # research-report reads instead of the web or the video corpus. deep_research routes
    # the gather/refill fans (research_reports) and the analyst/critique grounding fans
    # (review_reports) here for its `sources=reports` compare-from-library mode.
    "research_reports": _profile(
        "research_reports",
        "research_reports.prompt",
        tools=RESEARCH_REPORTS_TOOLS,
        reads_knowledge_base=False,
        budget_multiplier=2,
    ),
    "review_reports": _profile(
        "review_reports",
        "review_reports.prompt",
        tools=REVIEW_REPORTS_TOOLS,
        reads_knowledge_base=False,
        budget_multiplier=2,
    ),
    # The guided-intake interviewer (docs/archive/GUIDED_INTAKE_PLAN.md). A closed, capture-only
    # persona a non-owner stranger runs: empty tool allowlist, no knowledge base, and a 1x
    # budget — a short bounded interview, NOT the 4x many-tool chain jerv/archivist run
    # (§5: per-session caps are the backstop, and the persona must not be a cost lever).
    # Its `.prompt` is the FIXED frame; the per-link brief is assembled in as data at
    # session start (jbrain.intake.persona), never baked into this static, pinned prompt.
    "intake": _profile(
        "intake",
        "intake.prompt",
        tools=INTAKE_TOOLS,
        reads_knowledge_base=False,
        budget_multiplier=1,
    ),
    # note_ingest — the note conversation (docs/plans/AGENT_INGEST_CONVERSATION_PLAN.md, D1/D16).
    # An OWNER persona the engine opens with a captured note as turn 0, not a picker choice.
    # `tools` is an explicit empty frozenset, never None: the wildcard is precisely what D16
    # forbids for a persona that will hold graph writes, and `frozenset()` closes the set now
    # so W3 widens it deliberately rather than by inheriting a default.
    # `extra_tools` stays EMPTY here in every wave. On /chat an `extra` name is admitted
    # AHEAD of the registry's web and NEVER_DEFAULT gates (`toolregistry._admits`), which is
    # exactly the door D16 closes. On the path this persona actually runs, `LoopTurnExecutor`
    # never forwards `extra_tools` at all, so a grant here would be silently dropped rather
    # than admitted — differently wrong, equally a reason to gain tools only through the
    # allowlist.
    # `reads_knowledge_base=True` as of W3, and the flip is what makes constraint 2 real.
    # Note what it is NOT: the entity read tools declare no `domains`, so registry
    # visibility never depended on it. It is enforced one layer down — a False agent runs
    # with EMPTY read scopes, and `read_context` is `owner_scoped`, so `has_domain_scope`
    # is false for every domain and `find_entity`/`read_entity` would answer "nothing in
    # scope" for every name in the note. The agent has to be able to see what the graph
    # already says before it writes against it, and there would be no scopes to narrow to
    # `(note_domain, 'general')` either. `converse.note_read_scopes` is the one
    # place that computes them.
    # Two consequences, both handled rather than discovered (plan W3):
    # - the flip widens NOTHING retroactively. `read_scopes` is also what is stored as the
    #   session row's `domain_scopes`, so every W2-era note session keeps `[]` forever.
    #   Deliberately NOT backfilled: those threads wrote no graph (the persona held no
    #   tools), so a backfill would only make a stale row look authoritative. The two
    #   turn paths read that row differently, and the difference is only ever NARROWING:
    #   the unattended pass recomputes from the NOTE (`converse.note_read_scopes`), while
    #   the owner's REPLY turn is an ordinary `/chat` turn and takes `session.domain_scopes`
    #   as stored. For a W3-era thread the two agree by construction — the stored row IS
    #   what `note_read_scopes` returned. For a W2-era one the reply turn gets `[]` and
    #   reads no domain row at all, which is a starved turn, never a widened one, and the
    #   route that could have widened it is closed below.
    # - `POST /sessions/{id}/scope` is ungated on persona, so the owner-facing route could
    #   widen an engine-opened write persona past `(note_domain, 'general')` on a session
    #   the owner never started. Inert while this flag was False; closed now in
    #   `AgentSessionRepo.set_scopes`, which refuses an engine-only persona outright.
    # 2x budget (not 1x), and NOT as truncation protection — that comes from the settled/failed
    # latch (`converse.py`), which withholds the sweep at any multiplier. The step cap already
    # has an order of magnitude of headroom over W3's measured batch sizes (TOOL_SURFACE.md:
    # ~7.6 facts and ~8.9 entities per call, so a 20-fact note is ~5 calls against a floor of
    # 20 steps). What `scale` actually moves is `max_cost_tokens`, 200k -> 400k, and only on
    # the UNATTENDED pass: the owner's reply turn is supervised and ignores it. So this is a
    # headroom-vs-cost call under plan risk 4, bounded by NOTE_TURN_WALL_CLOCK, not a
    # correctness guard.
    "note_ingest": _profile(
        "note_ingest",
        "note_ingest.prompt",
        tools=NOTE_INGEST_UNATTENDED_TOOLS,
        reads_knowledge_base=True,
        budget_multiplier=2,
    ),
    # coder — a Coder session's chat (CODER_SESSIONS_PLAN.md C2). Registered so the stored
    # name resolves to itself rather than to `agent_for`'s curator fallback, which would hand
    # a sandbox-facing chat the knowledge agent. Empty allowlist and no knowledge base, so
    # even a turn that reached the loop by mistake could read and do nothing.
    CODER_AGENT: _profile(
        CODER_AGENT,
        "coder.prompt",
        tools=frozenset(),
        reads_knowledge_base=False,
    ),
}

AGENT_NAMES = frozenset(AGENTS)

# The personas whose prompt defines the `[=n]` computation marker (system/jerv/archivist
# .prompt). Only their owner-facing root turn is handed each result's marker
# (`ToolContext.cite_computations`); `test_cites_computations_matches_the_prompts` holds the
# set to the prompts, so a persona is never told a marker its prompt does not define.
CITES_COMPUTATIONS = frozenset({"curator", "jerv", "archivist"})

# Two different exclusions sit between AGENT_NAMES and what an owner may select, and they
# are not the same question. `intake` lives in AGENTS (so it is resolvable +
# version-pinned) but is a NON-owner persona — it belongs to an intake_link principal, is
# resolved via `agent_for_intake`, and must never be stored owner-side at all (the `agent`
# CHECK excludes it). The engine-only personas below ARE owner-side and ARE stored; they
# are simply not a person's to start.

# Owner-side personas the ENGINE opens and a person never picks. They are stored in
# `app.agent_sessions` like any other owner persona (the CHECK admits them, 0192), and
# they are the owner's own threads — but nothing may mint one from a request.
#
# `note_ingest` is one because it is only itself with a note behind it: the runner opens
# it in the same transaction as its `note_conversations` row, seeded with a captured note
# as turn 0 under the frame, and W3 hands it the graph-write tools. A session started
# from `POST /sessions {"agent":"note_ingest"}` has none of that — no note, no frame, no
# conversation row, owner-chosen read scopes — and would be the write persona reachable
# by a request. Harmless while the allowlist is an empty frozenset, which is exactly why
# it is closed now rather than after W3 fills it. Also keeps `ASSISTANT.md`'s "not
# selectable — the engine opens it, never a picker" a fact rather than an intention.
#
# `coder` is one because a Coder chat is only itself with a sandbox behind it: the Coder
# create route opens it in the same transaction as its `coder_sandboxes` row, with no domain
# scopes, and refuses any. Engine-only also keeps it out of the re-scope route.
ENGINE_ONLY_PERSONAS = frozenset({"note_ingest", CODER_AGENT})

# Personas whose turns never run in the AgentLoop: the `/chat` route refuses them (the Coder
# runner, C3, owns their turns), and only jerv's history is ever replayed, so none of them
# reaches jerv's context.
NOT_LOOP_RUNNABLE = frozenset({CODER_AGENT})


def runs_in_agent_loop(name: str) -> bool:
    return name not in NOT_LOOP_RUNNABLE


# What an OWNER may SELECT for a Full Brain session or task — the session/task routes'
# gate (`is_owner_agent`, `api/sessions.py`, `api/tasks.py`), never AGENT_NAMES.
OWNER_AGENTS = AGENT_NAMES - NON_OWNER_PERSONAS - ENGINE_ONLY_PERSONAS

# What may be STORED owner-side: everything an owner selects, plus the engine-opened
# personas. This is the set the two `agent` CHECK constraints must admit, and the set the
# RLS suites iterate — selectability and storability are different questions, and pinning
# the CHECK to the selectable set alone would fail the moment the engine opens a session.
STORABLE_OWNER_AGENTS = OWNER_AGENTS | ENGINE_ONLY_PERSONAS


def is_owner_agent(name: str) -> bool:
    """Whether an OWNER may SELECT this persona (excludes the non-owner intake persona
    and the engine-only ones the owner never picks)."""
    return name in OWNER_AGENTS


def agent_for(name: str) -> AgentProfile:
    """The profile for a stored agent name, falling back to the default for an
    unknown value — a defensive default so an old or malformed row still runs as
    the Full Brain curator rather than failing the turn.

    OWNER sessions only. A non-owner principal must NEVER resolve through this: its
    curator fallback would hand a stranger the Full Brain knowledge agent. Non-owner
    principals use `agent_for_intake`, which fails closed.

    This is the UNATTENDED resolution, and it is the one every caller gets by default —
    the worker's note pass, the task runner, the session listing. The owner's own reply
    turn asks for the wider surface explicitly through `agent_for_owner_reply`, so a
    caller that forgets the distinction gets the narrow set, never the wide one."""
    return AGENTS.get(name, AGENTS[DEFAULT_AGENT])


NOTE_INGEST_AGENT = "note_ingest"
"""The note-conversation persona. Named here because this module owns the two sets its
turn assembly picks between; `analysis/converse.py` and `analysis/clarify.py` each keep
their own spelling of it rather than importing the LLM stack for one string."""


def agent_for_owner_reply(name: str) -> AgentProfile:
    """The profile for a turn the OWNER just sent — the `/chat` resolution.

    This function IS the unattended/on-reply split (D8). It is the only thing that hands
    out `NOTE_INGEST_ON_REPLY_TOOLS` (and the Traveller rules persona's one write), and it is
    called from exactly one place that runs tools: `chat()` in `api/agent.py`, where a turn
    exists precisely because the owner typed into the thread. The warm keeper's prime
    (`agent/priming.prime_inputs`) reads it too, only for the tool SCHEMAS a new chat opens
    with: a one-token warmup that runs no tool.
    Every other resolution path — the worker's unattended note pass, the task runner, a
    sub-agent, the session listing — goes through `agent_for` and gets the unattended set.

    The split has to live at turn assembly rather than in the profile because the two
    paths are different code (`analysis/converse.py`'s per-note executor in the worker,
    `/chat` in the API) and a persona field can only carry one answer. Making the PROFILE
    carry the unattended set and the reply turn ASK for more is the safe direction of that
    asymmetry: forgetting to call this narrows a turn, while the reverse would have handed
    `correct_fact` to a pass the owner is not present for.

    Non-note personas are returned unchanged, so `/chat` can call this unconditionally
    instead of carrying a persona test at the call site that a later edit could drop."""
    profile = agent_for(name)
    if profile.name == TRAVELLER_RULES_AGENT:
        return replace(profile, tools=TRAVELLER_RULES_ON_REPLY_TOOLS)
    if profile.name != NOTE_INGEST_AGENT:
        return profile
    return replace(profile, tools=NOTE_INGEST_ON_REPLY_TOOLS)


def narrow_for_third_party_note(profile: AgentProfile) -> AgentProfile:
    """The profile for a note conversation whose BODY someone other than the owner wrote
    (D10, plan risk 1). Applied LAST, over whatever the turn resolved to.

    It is a narrowing, and that is the awkward direction: `AgentProfile.tools` carries the
    unattended set precisely so a caller who never heard of the split gets the SAFE answer,
    and a caller who forgets to call THIS gets the unsafe one. Three things carry that
    weight instead of the default:

    - both turn paths already resolve their profile in exactly one place each
      (`analysis/converse._run_turn` for the unattended pass, `chat()` for the reply), and
      both are persona-gated blocks that already exist;
    - the caller that decides whether to apply it fails CLOSED — an unreadable note or
      conversation is treated as third-party (`analysis/thirdparty.py`), so a DB blip
      narrows a turn rather than widening one;
    - the worker's registry does not BIND `ask_owner` for such a note at all, so the
      allowlist is the second lock over a tool that is not there, not the only one.

    Every other persona comes back the same OBJECT, so a caller can apply it
    unconditionally rather than carrying a persona test that a later edit could drop.

    **It INTERSECTS, and that is what makes it compose with `narrow_for_emr`.** A note can
    satisfy both W4 predicates at once — an approved intake submission that enacts into a
    health `Records` note carrying an EMR-shaped attachment is third-party-bodied AND
    importer-owned — and the merged result has to be the INTERSECTION of both narrowings,
    never whichever ran second. Assigning `NOTE_INGEST_THIRD_PARTY_TOOLS` outright would
    have handed such a note `resolve_entity` and `assert_fact` back the moment this ran
    after the EMR subtraction: a stranger's body writing facts onto a note whose graph the
    deterministic parse owns, which is exactly the two-writers state `ingest/emr/ownership`
    exists to make unreachable. Intersecting makes the two narrowings commute, so the
    "third-party runs LAST" rule below is belt over braces rather than the only lock.

    The ordering rule still stands and is still load-bearing for a different reason:
    `agent_for_owner_reply` WIDENS, and a widening applied after this one would undo it."""
    if profile.name != NOTE_INGEST_AGENT:
        return profile
    if profile.tools is None:
        # The wildcard D16 forbids for this persona. Unreachable today; if it ever became
        # reachable the safe reading is the third-party ceiling, not "narrow nothing".
        return replace(profile, tools=NOTE_INGEST_THIRD_PARTY_TOOLS)
    return replace(profile, tools=profile.tools & NOTE_INGEST_THIRD_PARTY_TOOLS)


def narrow_for_ingame(profile: AgentProfile) -> AgentProfile:
    """Minecraft_Dave as a player reaches it in game: the owner's allowlist INTERSECTED
    with the player tier, so it can only ever shrink. The tool handlers are the second
    lock — during a door turn they refuse any other player's name (`minecraft/asker.py`)."""
    tools = profile.tools if profile.tools is not None else MINECRAFT_DAVE_INGAME_TOOLS
    return replace(profile, tools=tools & MINECRAFT_DAVE_INGAME_TOOLS)


def narrow_for_emr(profile: AgentProfile) -> AgentProfile:
    """Subtract every graph-write verb from a note conversation whose note the EMR
    importer owns (W4/D9, `ingest/emr/ownership.py`).

    Applied AFTER the unattended/on-reply split, so it narrows both — the owner replying
    does not unlock a write surface here, which is the one place W4 breaks D8's "the full
    surface unlocks when you reply". It has to: `correct_fact` at an empty address commits
    active + PINNED, and a pinned lab head makes every later import of that reading `held`
    — the owner would silently freeze a value the next draw is supposed to supersede. What
    the reply turn keeps is `ask_owner`, the entity reads, `search`/`read_note`/`relate`
    and `prefs_write`: it can explain the import and be told how to handle the next one.

    Two locks, deliberately: this one narrows the ALLOWLIST, and `converse`'s per-note
    registry independently declines to BIND the handlers. Constraint 9 says the surface is
    the registry's, not the prompt's; the allowlist alone would leave `/chat`'s registry
    holding live handlers behind one `frozenset` field.

    Non-note personas are returned unchanged, so a caller may apply it unconditionally.

    Composes with `narrow_for_third_party_note` in either order: this one SUBTRACTS and
    that one INTERSECTS, so a note that is both third-party-bodied and importer-owned ends
    up with `NOTE_INGEST_THIRD_PARTY_TOOLS - NOTE_GRAPH_WRITE_TOOLS` — the reads and the
    clock — whichever runs first.
    """
    if profile.name != NOTE_INGEST_AGENT or profile.tools is None:
        return profile
    return replace(profile, tools=profile.tools - NOTE_GRAPH_WRITE_TOOLS)


def narrow_for_unlanded_reply(profile: AgentProfile) -> AgentProfile:
    """Subtract `assert_fact` from a reply turn whose words did not become the note's own
    text (`clarify.owner_words_reached_note`). The other narrowing of the on-reply
    widening, applied on the same seam and for a reason of the same kind: a write the
    system cannot keep.

    ⟲ This line used to say "whose thread is NOT `waiting_on_owner`", which the ⟲ twelve
    lines down refutes — and a ⟲ correcting the summary a reader skims and a signature
    hover shows is a ⟲ nobody reads in time (R3's third review).

    ⟲ **And it was called `narrow_for_unprompted_reply` until O16 was decided, which by
    then named the wrong set twice over.** An unprompted reply is now the case that LANDS:
    migration 0203 gives the owner's unasked-for words a block of their own, so he can
    open a settled note thread, say "actually the dentist is Dr. Ashcote", and have that
    sentence become the note's text — which is what makes the write verbs on that turn
    legitimate rather than what takes them away. What is left here is the turn whose words
    reached NO note, and the name says that now.

    **The premise is the founding one — notes are the sole sources of truth.** A reply
    into a WAITING thread is an ANSWER: `clarify.record_owner_reply` appends it to the
    note as a timestamped clarification block (D6), the note re-ingests, and the owner's
    words are the note's own text from then on. So a fact asserted on that turn is
    re-stated by the next reading of the note and survives every sweep. Nothing here
    touches that turn.

    ⟲ **And "a reply into a waiting thread" is not the test — "his words landed" is**
    (R3's second review). The first round keyed the caller on the thread's STATE, and the
    two sets differ: an append can fail, a reply can lose the race for a question set, and
    an `owner_authored=False` turn returns before anything is appended at all. On each of
    those the thread was waiting and the note still received nothing. The caller keys on
    `clarify.owner_words_reached_note`, i.e. on what `record_owner_reply` DID, which is
    the invariant rather than a proxy for it. (The designed send's free text used to be a
    fourth case and is not one since 0203 — it lands as an `addition`.)

    What is left when they did not land is an ANSWER that could not be placed: one naming
    a question the open set does not carry, one a later answer replaced, one past
    `MAX_ANSWERS`, or a whole reply whose append failed. No block shape holds those — an
    answer to a question nobody can name is not an addition — so the owner's words reach
    the note NOWHERE. What `assert_fact` would then commit is a row that:

    - the sweep retracts on the note's next unattended pass — `note_ingest` and
      `note_ingest_reply` are ONE producer sharing one claim (`analysis/settle_owner.py`),
      so the pass's release strips the only claim the reply turn's write ever had, and
      the pass's reading is of a note that has never contained the words. That is silent,
      unrecoverable loss on an ordinary path, and it is what happens today;
    - could not be saved by pinning it, which is the obvious alternative and is worse: a
      row with no source text is UNFALSIFIABLE — no re-reading can correct it, because
      the reading is of a note that does not say it, and no correction note can reach it.
      Pinning would make it survive AND be permanent.

    So the honest behaviour is to refuse the WRITE and say so, which is what removing the
    verb does. The agent keeps every read, `ask_owner`, `merge_entities` (which stages a
    fold of two rows already on file and mints no fact) and `correct_fact` — but only for
    what it is FOR. ⟲ The first round left that last verb whole, and the comment on
    `NOTE_ANSWER_ONLY_WRITE_TOOLS` said why that was wrong: `correct_fact` at an EMPTY
    address commits active + pinned, so the turn was told it could not record a fact
    while still holding a verb that records one AND pins it, which is unfalsifiable as
    well as unrecoverable. The subtraction is not the fix there, because correcting a
    fact that EXISTS is the owner's legitimate path on a settled thread and pinning is the
    designed mechanism for it. `replytools.correct_fact_tool` refuses the empty-address
    ARM instead, on this same condition — see its comment at the `heads` check.

    What the agent must do with the fact it just learned is tell Jeff it cannot record it
    here and that a note — or an answer to an open question — is how it lands; it is told
    so on the turn as well (`clarify.owner_reply_notice`). ⟲ This used to close by naming
    the principled fix as owed: "giving unprompted owner text a home on the note needs a
    shape `note_clarifications` does not have, and is O16". That shape exists (migration
    0203), so the principled fix is what the ordinary path now does and this narrowing has
    shrunk to the residue it always should have been.

    The caller applies it AFTER `record_owner_reply` (`api/agent.py`), which is the
    earliest point the outcome exists: `/chat` resolves the profile before that call, and
    `claim_waiting` has already flipped a waiting thread to `running` by the time a tool
    dispatches, so neither end of the turn can read the answer off the state.

    Non-note personas are returned unchanged, so a caller may apply it unconditionally.
    Composes with both narrowings above: all three only ever remove names."""
    if profile.name != NOTE_INGEST_AGENT or profile.tools is None:
        return profile
    return replace(profile, tools=profile.tools - NOTE_ANSWER_ONLY_WRITE_TOOLS)


class PersonaResolutionError(ValueError):
    """A non-owner (intake_link) session resolved to a persona that is not `intake`.
    Raised so the turn FAILS CLOSED — the opposite of `agent_for`'s curator fallback,
    which for a stranger would be catastrophic (GUIDED_INTAKE_PLAN.md §5/§11)."""


def agent_for_intake(name: str) -> AgentProfile:
    """The profile for a NON-owner intake session, resolved fail-closed.

    Unlike `agent_for`, an unknown / tampered / empty name does NOT fall back to a
    knowledge agent — it raises. The only persona a stranger may ever run is `intake`
    (empty scope, no tools), so anything else refuses the turn rather than risk handing
    out the curator. The check is on the closed `NON_OWNER_PERSONAS` set, not a string
    compare, so adding a future non-owner persona stays a deliberate, audited change."""
    if name not in NON_OWNER_PERSONAS:
        raise PersonaResolutionError(
            f"non-owner intake session refuses persona {name!r}: only {sorted(NON_OWNER_PERSONAS)}"
            " may run under a non-owner principal"
        )
    return AGENTS[name]


def is_agent(name: str) -> bool:
    return name in AGENTS
