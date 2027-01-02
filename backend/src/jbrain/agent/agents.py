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
  and reads no note/entity/list/appointment. Its own location history is the second
  relaxation, behind each chat's Location switch and its Just once / All chat card
  (agent/location_pass.py).
- `jerv_light` — jerv on the owner's watch (docs/plans/WATCH_APP_PLAN.md): answers in one to
  three spoken sentences under its own quick router task (`agent.voice_turn`), with only the
  web look-up and `pass_to_jerv`, which starts a new jerv chat for anything bigger, and the
  time, sums and reminders as reply tags the box fills in (`agent/reply_fields.py`). No
  knowledge base and no notes, like jerv. Engine-opened, so no picker offers it.
- `minecraft_dave` — the owner's Minecraft helper for the family Bedrock server: the
  server, players and worldgen tools, each player's goals, progress log and line-level
  memory, and the web for game knowledge. KB-less and closed, because world text is
  player-authored (docs/plans/MINECRAFT_BEDROCK_PLAN.md §P1).
- `minecraft_bot` — the Minecraft bot's brain (docs/plans/MINECRAFT_BOT_PLAN.md §B2): one
  goal is one headless turn that plays the bot's body one verb at a time, under its own router
  task (`agent.minecraft_bot`) at low effort. Only the verbs, `bot_observe` and `bot_look`:
  no notes, no memory, no web, no admin or console, and it reads no scopes, because
  anything in its context can come out through `bot_say` to every player. Engine-opened,
  never picked.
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
against `AGENT_NAMES` before it is honored.
"""

from dataclasses import dataclass, replace
from pathlib import Path

from jbrain.agent.crew import JERV_CREW_TOOLS
from jbrain.agent.location_pass import LOCATION_TOOLS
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
#   it through `extra_tools`.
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
# The chat pad (agent/padtools.py), granted together: a pad that can be written but not
# read or cleared would fill and stay full.
PAD_TOOLS = frozenset({"pad_read", "pad_write", "pad_edit", "pad_delete"})
# What Brain needs to turn a calculation into something the owner keeps (owner, 2026-12-28:
# "make sure that the brain chat hasn't lagged behind so we can make things like widgets").
# Each is `web`-class only because that class keeps a tool out of the wildcard; none reaches
# the internet: figures and widget cards draw in the network-less `htmlrender`, pictures are
# read and painted on the box, and a widget in a chat without the web takes no sources
# (`widgettools.save`). Left out on purpose: the web, `plan` (its re-injection and
# auto-continuation are wired to jerv's chats alone) and `shared_pads`, which outlast the chat
# and are read by jerv chats that hold no health or finance scope.
BRAIN_MAKE_TOOLS = frozenset(
    {
        "canvas",
        "write_document",
        # The same document, or a page laid out, printed to a PDF in the network-less renderer.
        "make_pdf",
        "view_images",
        "analyze_image",
        "compare_images",
        "crop_regions",
        "ocr",
        "read_pdf",
        # On-box FLUX.2 [klein] through ComfyUI (owner, 2026-12-28: "allow Brain to use image
        # editing and generation", to spice up its widgets).
        "generate_image",
        "edit_image",
        "widget",
        # Music and video the same way (owner, 2026-12-28: "Brain chat should also be able to
        # make stuff like videos"): ACE-Step and YuE2 on the box, the videorender sidecar on its
        # `internal: true` network, whisper and ffmpeg over this chat's own files. Not
        # `grab_frame`, `fetch_image` or `save_file`: each takes a web address.
        "generation_models",
        "generate_music",
        "music_status",
        "stop_music",
        "make_loop",
        "track_lyrics",
        "track_levels",
        "edit_music",
        "track_score",
        "song_versions",
        "video_assets",
        "make_video",
        "video_status",
        "stop_video",
        "check_video",
        "read_video",
        "watch_video",
        "transcribe",
        "analyze_video",
        "reminder",
        "future_task",
        "wait",
    }
)

# The spawn primitive (docs/archive/SUBAGENT_SPAWNING_PLAN.md): the single tool jerv — and,
# formerly for nesting, the children — calls to launch a bounded fan of
# web-sandboxed children. It is `web`-gated (it drives web-class egress through its
# children) and is in the registry's NEVER_DEFAULT set, so curator's `tools=None`
# wildcard can never absorb it (review B3).
SPAWN_TOOL = "spawn_subagent"
# Its crew tools, `crew.JERV_CREW_TOOLS`: wait for, look in on, stop and direct the helpers a
# streaming chat turn's spawn left running.

# The question tool, named here because four personas grant it and one must NEVER: see
# NON_OWNER_PERSONAS below and `agents.py`'s own argument for keeping it out of the
# third-party set.
ASK_OWNER_TOOL = "ask_owner"

# jerv's full allowlist: the internet tools, the dataless clock read, the
# owner-approved coarse location read, the weather lookup (forecast, history and storms),
# the local vision read, the local audio transcription, the local video
# analysis, and the host-metrics read.
# `current_time` is allowlisted explicitly (a default-knowledge tool jerv's closed
# allowlist could not otherwise reach); `current_location`, `weather`,
# `analyze_image`, `transcribe`, `analyze_video`, `analyze_stream` and `radio`
# are `web`-gated jerv-only tools (`analyze_stream` reads a video URL — live or VOD —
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
# RLS is still the boundary. jerv reads no note, entity, list, appointment, lab or
# record data; the owner's food, weight, burned, sleep and heart-rate statistics are the
# one exception (owner, 2026-12-26 and 2026-12-27: "this is just personal statistics …
# fully accessible by jerv"), read in `general` alone by those handlers (agent/foodtools.py).
JERV_TOOLS = WEB_TOOLS | frozenset(
    {
        # The owner's statistics (FOOD_TRACKER_PLAN.md §6, F5), in `general`: food (with the
        # watch's calories burned), weigh-ins, sleep and heart rate. Jerv holds no health read.
        "read_food_log",
        "read_weight",
        "read_sleep",
        "read_heart_rate",
        # A meal from the chat (F6): logged only on the owner's tap or his own yes, asked in
        # words with the chat's Food log on, or at once for one he counted (foodlogtools.py).
        "log_food",
        # The box's copy of USDA and Open Food Facts (F8a): public reference data, read-only.
        "lookup_food",
        # The owner's trading-card stacks (CARD_VALUES_PLAN.md W3), in `general`: read them and
        # start a scan of a clip or photos attached in the chat. Data only, no card.
        "card_values",
        *MATH_TOOLS,
        # Recent news (TOOL_CATALOG_PLAN.md T1): a dated search over SearXNG's news category
        # with a `query`, or the curated per-category RSS/Atom feeds (NEWS_FEED_PLAN.md) with a
        # `category`, full article text inline for the feeds that carry it.
        "news",
        # A scholarly search over SearXNG's science category (arXiv/PubMed/Scholar/Crossref) —
        # the primary-literature twin of web_search, returning paper leads with authors + dates.
        "science_search",
        # Real photos over SearXNG's images category (Google/Brave/Qwant images, Openverse,
        # Flickr, Unsplash, Commons): direct image addresses from many sites, so fetch_image and
        # save_file are no longer limited to pages that name their own files (owner, 2026-12-19).
        "image_search",
        "current_time",
        # A bounded pause (agent/clock.py), so backing off a 429 is a visible step rather
        # than a 40-second sleep buried in run_python (owner, 2026-12-19).
        "wait",
        # A timer or reminder that goes off on the owner's phone (agent/remindertools.py):
        # "remind me in 20 minutes" outlives the turn (owner, 2026-12-19).
        "reminder",
        # Work a chat books for later, run as one turn in that chat when it comes due
        # (agent/futuretasktools.py, FUTURE_TASKS_PLAN.md).
        "future_task",
        # A fetch-compute-draw loop saved once and rerun in one step (agent/widgettools.py,
        # WIDGETS_PLAN.md): the api fetches its literal sources, the sandbox runs its code.
        "widget",
        "current_location",
        # The owner's own location history behind the chat's Location switch, asked for with a
        # Just once / All chat card while it is off (owner, 2026-12-27; agent/location_pass.py).
        *LOCATION_TOOLS,
        # Businesses and amenities near the owner from OpenStreetMap, in one step, so
        # "nearest gas station" is not a minute of map-site scraping (owner, 2026-12-23).
        "nearby_places",
        # Opens Google Maps to the nearest match for an address or a kind of place, without
        # asking which one (owner, 2027-01-01).
        "navigate",
        # Forecast, history and the nearest tropical storm, picked by `when` (T1).
        "weather",
        "analyze_image",
        # Paint or edit a picture with FLUX.2 [klein] on the box (imagemaketools): the
        # Images launcher's render core, beside the loaded LLM or refused, never evicting.
        # Present only when image hosting is on; dropped from the registry otherwise.
        "generate_image",
        "edit_image",
        # Compose a track (instrumental, or sung) with ACE-Step 1.5 on the box (musicmaketools): the
        # Music launcher's render core, on the same memory rules and the same gate.
        "generate_music",
        # A chat's track renders beside the turn (agent/musicrenders.py): where it stands, and
        # an end to one no longer wanted.
        "music_status",
        "stop_music",
        # Cut a seamless loop of whole bars from a track (or a new one): the loop toolkit.
        "make_loop",
        # Which lyric lines a sung track sang, and when (music/lyric_check.py).
        "track_lyrics",
        # How loud a track is over time and where it is silent (music/levels.py).
        "track_levels",
        # Change a stored song (YUE2_MUSIC_PLAN Y3/Y5/Y6): its score, words, style, one part,
        # key, tempo or length re-rendered, or instruments taken out of the exact take; and its
        # ABC score read first. Registered since Y3 but never allowlisted, so jerv could not
        # call either (owner, 2026-12-19: "from agent chat I need to be able to tell it to
        # remove drums").
        "edit_music",
        "track_score",
        # A song's versions from chat: listed, one played on a card, the owner's pick kept.
        "song_versions",
        # Which models the music and image tools run on, read before researching how to
        # prompt them.
        "generation_models",
        # The full text of a tool the catalog lists in one line (agent/tool_catalog.py).
        # Holding it is what puts a turn's tool list in catalog form.
        "tool_explain",
        "transcribe",
        "analyze_video",
        # Make a video on the videorender sidecar (HTML_VIDEO_PLAN.md §5): gather the chat's
        # pictures, clips and track, then render a recipe or a checked free-form page, or read
        # one back for editing. Dropped from the registry on a box without the sidecar.
        "video_assets",
        "make_video",
        "video_status",
        "stop_video",
        "check_video",
        "read_video",
        # The cartoon puppets a video can put on screen talking (PUPPETS_PLAN.md §4): list
        # them, or draw a new one as a draft whose id a video takes at once.
        "puppets",
        "generate_puppet",
        # Watch a render or an attached video in jerv's own context, a span at a time. Hidden
        # on a turn whose model cannot take video; dropped from the registry without ffmpeg.
        "watch_video",
        "analyze_stream",
        # The radio (SDR_RADIO_PLAN.md D7; one tool since TOOL_CATALOG_PLAN.md T1): tune the
        # owner's USB SDR, release it, and start or stop APRS logging. `web`-gated for the
        # same reason as transcribe/analyze_video — an on-box
        # sidecar on an internal-only network, jerv-only, with no owner data in the
        # call — and NOT `external`: the tuner is RX-only over the air, so nothing
        # leaves the box and there is no egress payload for invariant #9 to approve.
        # radio's listen is what takes the tuner lease, and the composer's radio icon
        # exists only while a session holds it, so this allowlist entry is the whole
        # path to that surface. Absent from the registry on a box with no SDR (most
        # boxes), so naming them here is harmless without one.
        # APRS logging rides the same `web` gate for the same reason: it reserves a tuner,
        # so it is a lease operation, not a data one (APRS_CONTROL_PLAN.md P1a).
        "radio",
        # The APRS heard log. `read` rather than `web` — it reads a table, not the
        # sidecar — but what it reads is UNTRUSTED: packets are transmissions from
        # anyone in range and a callsign forges trivially, so the tool's own prose
        # tells the model never to act on one (APRS_CONTROL_PLAN.md, the trust tiers).
        "aprs_recent",
        # Grab a single still from a video (URL or attachment) at a timestamp as a
        # first-class chat image analyze_image/compare_images can read by id
        # (VIDEO_IMAGE_TOOLS_PLAN.md) — the "screenshot the video at this moment" step.
        "grab_frame",
        # Fetch a web image's bytes so jerv can actually SEE it (web_fetch is text-only) —
        # persisted as a chat image analyze_image/compare_images read by id.
        "fetch_image",
        # Keep a web picture or file (PDF, audio, video, text) in the chat's Artifacts, and
        # list a page's pictures to pick one from (agent/savetools.py).
        "save_file",
        # Re-read/continue a page or transcript jerv fetched earlier this chat, served from
        # the on-box cache (no network re-fetch) with a remembered paging cursor — so a long
        # YouTube transcript can be paged section-by-section across turns instead of
        # re-fetched from the top (CROSS_TURN_TOOL_RESULTS_PLAN.md).
        "read_artifact",
        # The chat's pad (agent/padtools.py): text files kept and edited in place, so long
        # work (a video page, a document) is fixed by find-and-replace, never retyped.
        "pad_read",
        "pad_write",
        "pad_edit",
        "pad_delete",
        # Shared pads (docs/archive/SHARED_PADS_PLAN.md): notes that outlast the chat, reached
        # through the pad tools as `shared:<pad>`; offered always, and the turn's pass decides
        # what they may do, since a tool offered only once the owner switches pads on was
        # denied by the chats that began without it (the lesson of search_chats).
        "shared_pads",
        # Name, note or mark (final / source) a chat's artifact, and search them by name
        # (migration 0316): a long chat's renders stay findable without hunting for ids.
        "name_artifact",
        "find_artifacts",
        # Compare two or more chat images (grabbed frames, fetched web images, attachments)
        # and show the owner a side-by-side (VIDEO_IMAGE_TOOLS_PLAN.md). For a model that cannot
        # see; one that can gets `view_images` instead (`toolregistry.vision_hidden`).
        "compare_images",
        # Put chat images back in a seeing model's own view, by id (agent/visiontools.py).
        "view_images",
        # The one figure tool (FIGURE_TOOL_PLAN.md): a page in HTML+CSS shown as an image
        # card (a comparison table, a spec sheet, text over a picture), or marks over the
        # owner's photo, as a retained scene edited by id and shown with `show: true`.
        # Offered to every model; photo figures and shape marks are gated in the handler
        # to the measured vision models (CANVAS_MODELS in readtools).
        "canvas",
        # Cut regions out of one image and return each as its own saveable picture
        # (AGENT_CANVAS_PLAN W4). Hidden unless the model is in CANVAS_MODELS — it
        # grounds regions with the vision model.
        "crop_regions",
        # Deterministic, verbatim OCR of an attached image/PDF via the on-box RapidOCR
        # sidecar — the hallucination-free counterpart to analyze_image, preferred for
        # literal text (error screenshots, receipts, scanned docs) (RAPIDOCR_PLAN.md).
        "ocr",
        # An attached PDF's own text by page range: a whole book past what the turn took in.
        "read_pdf",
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
        # The external-source video library umbrella (TOOL_CATALOG_PLAN.md, T1):
        # `external_video(action=search|list|read|show|channel)` — search the analyzed-YouTube
        # corpus, browse/count it, read one video's FULL transcript, show its analysis card, or
        # list a channel's new uploads not yet in it (a scheduled Task calls that, then
        # analyze_stream on each). Reads the general-domain corpus via a purpose-built scope,
        # never the owner's notes (EXTERNAL_VIDEO_INGESTION_PLAN.md). Remove stays SEPARATE.
        "external_video",
        # Stage the removal of one library video for the owner's inline approval — jerv proposes,
        # the owner approves, the trusted executor hard-deletes (jerv never deletes directly).
        "remove_external_video",
        "query_server_metrics",
        # A notice on the owner's desk panel, optionally a question whose tap comes back
        # (JPANEL_C6_PLAN.md §2). `web`-gated for the gate, not for egress: it reaches only the
        # owner's own panel, and the panel's own switches and night hours can refuse it.
        "panel_notify",
        # A picture on one of the house's TVs (agent/casttools.py). `web`-gated for the gate:
        # each cast waits on the owner's card unless he allowed that TV for the chat.
        "cast_to_tv",
        # One of the owner's Tiles plays its song from the box's Bluetooth (agent/tiletools.py,
        # TILE_TRACKERS_PLAN.md T4). `web`-gated for the gate: owner only, and only a sound.
        "ring_tile",
        # The owner's pan/tilt cameras on the house network (agent/cameratools.py): a still,
        # and a move. `web`-gated; both run uncarded on a camera switched on in the chat (its
        # Settings tab, agent/camerachat.py) and ask once on one switched off. A move needs no
        # card of its own: it only changes where the lens points and the next move undoes it.
        "camera_look",
        "camera_move",
        # The motion the cameras recorded, and a few of its stills (agent/cameraeventtools.py):
        # what an hourly review task reads. Gated by the same per-chat camera switch.
        "camera_events",
        # Speaking and hearing through a camera (agent/cameraaudiotools.py,
        # DOOR_TALK_PLAN.md): only in a chat the owner has lent the camera, on a timed card.
        "camera_say",
        "camera_listen",
        # Per-conversation plans as tasks (JERV_PLANS_AND_TASKS_PLAN.md P1): `plan` writes the
        # whole task list (sub-tasks, statuses, one-line results), `update_task` moves one task
        # (status, a progress line, new sub-tasks) and with a `note` appends its findings, and
        # `plan` with nothing to save reads it back (T1 folded read_plan and task_note in).
        # Jerv may never approve a plan (the owner's alone),
        # and a rewrite that changes an approved plan's work sends it back for approval. The
        # approved plan and its notes are re-injected each turn, the notes as untrusted data.
        # `save_report` files a research plan's report once its citations check out (P3).
        "plan",
        "update_task",
        "save_report",
        # A Markdown document as a chat artifact the owner can share or download, and a PDF of
        # a report, a document or a laid-out page (agent/pdftools.py).
        "write_document",
        "make_pdf",
        # Teach the read-aloud voice a word: a picker card of respellings the owner plays and
        # picks from (agent/pronunciationtools.py).
        "pronunciation",
        # The question card: one set of questions, the turn ends on it, and the plan waits for
        # the answer. Already answerable in a plain chat (`asktools`, SHOW_THE_WORKING_PLAN W4).
        ASK_OWNER_TOOL,
        # The spawn primitive — jerv is the spawner (docs/archive/SUBAGENT_SPAWNING_PLAN.md).
        # In a chat its helpers run beside jerv, and `wait_subagents` reads them
        # (docs/plans/JERV_HELPERS_PLAN.md).
        SPAWN_TOOL,
        # Its crew tools: wait for, look in on, stop and direct the helpers (agent/crew.py).
        *JERV_CREW_TOOLS,
        # The daily news briefing on its own engine, so research can move to plans without
        # taking the briefing with it (JERV_PLANS_AND_TASKS_PLAN.md §6).
        "news_briefing",
        # The deep-research report library (TOOL_CATALOG_PLAN.md, T1): the umbrella
        # `research_report(action=search|list|read|show)` — action=read returns a report's FULL
        # text, so a follow-up turn can reference an earlier run (chat history keeps only jerv's
        # summary), and action=show re-opens its card. Remove stays a SEPARATE tool, so no
        # grant of the umbrella reaches a deletion.
        "research_report",
        "remove_research_report",
        # The owner's JStream studio over its MCP server (agent/jstreamtools.py). In
        # `toolregistry.ON_REQUEST` too, so being allowlisted here is not enough: a /chat turn
        # offers it only when the owner's words in that chat name JStream.
        "jstream",
        # A look at the owner's PCs through JControl (agent/jcontroltools.py), on request
        # only like jstream: offered when the owner's words in the chat name JControl.
        "jcontrol",
        # Jerv's own desktop browser (agent/desktoptools.py), on request only like jcontrol:
        # offered when the owner's words in the chat say "desktop" or "browser".
        "desktop",
        # The owner's past chats (agent/chatsearchtools.py), read only after he allows it on
        # a card.
        "search_chats",
        # A message to another of the owner's chats (agent/chatrelaytools.py), sent only
        # once he allows it on a card or has allowed that chat for this one.
        "message_chat",
        # A question to the owner about such a message, offered only on the turn reading it.
        "ask_back",
        # A new version of a document another chat lent this one to edit, offered only then.
        "edit_linked",
        # What this chat already has, handed back with the reply, on the turn reading a message.
        "link_back",
    }
)

# jerv light, the watch's spoken jerv (docs/plans/WATCH_APP_PLAN.md W1): a quick answer in a
# few spoken words, so a short closed list keeps its prompt small and its prefix cheap to keep
# primed. Like jerv it reads and writes no notes (owner, 2026-12-23). The web look-up jerv uses,
# and the hand-off that starts a new jerv chat for anything bigger (agent/handoff.py).
# The time, sums and reminders are tags in its reply that the box fills in
# (agent/reply_fields.py), not agent-loop calls, so a plain answer costs one model call.
JERV_LIGHT_AGENT = "jerv_light"
HANDOFF_TOOL = "pass_to_jerv"
JERV_LIGHT_TOOLS = WEB_TOOLS | frozenset({HANDOFF_TOOL})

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

MINECRAFT_BOT_AGENT = "minecraft_bot"
# The bot's verbs (MINECRAFT_BOT_PLAN.md §B1's table) and a fresh look, and nothing else: no
# notes, web, admin or console tool. Each verb goes through the same wrapper routes and the
# same protected-points send as the debug console's (`minecraft/bot.py`).
MINECRAFT_BOT_TOOLS = frozenset(
    {
        "bot_go",
        "bot_collect",
        "bot_strip_mine",
        "bot_mine_to",
        "bot_craft",
        "bot_smelt",
        "bot_place",
        "bot_attack",
        "bot_eat",
        "bot_respawn",
        "bot_follow",
        "bot_say",
        "bot_stop",
        "bot_observe",
        "bot_look",
    }
)
# A goal's caps (§B2): at most 80 verbs, so 80 tool rounds and the answer, with a few to
# spare for a round the loop retries. The cost cap is sized for 80 cached steps: a step
# bills its fresh prompt (one verb's result and observation, ~1k) and its short output, so
# 8k a step leaves room for the one full prefill after the compaction and a few cache misses.
MINECRAFT_BOT_STEPS = 84
MINECRAFT_BOT_COST_TOKENS = 80 * 8_000

# The closed set of spawnable child personas. `spawn_subagent` validates a requested
# persona against this set BEFORE calling `agent_for` — which falls back to the
# KB-capable curator on an unknown name — so a malformed or injected persona is
# refused, never resolved to a knowledge agent.
# The review and summarize personas went with the feeding waves (JERV_PLANS_AND_TASKS_PLAN
# P4): a check or a condensation is the parent's own job now, not a second child.
SUBAGENT_PERSONAS = frozenset({"research", "builder", "reviewer"})

# research children: the internet tools and the dataless clock — and NO
# `spawn_subagent`. A child is always a leaf: child-initiated nesting was removed
# (the model wouldn't use it reliably and it carried the depth>=1 brief-laundering
# surface); multi-step work is a `plan` instead. Deliberately
# NO `current_location` (M2) either: the location read is never in a child persona.
# This allowlist is a ceiling — a child's effective tools are still clamped to the
# parent's at dispatch.
# `news`/`science_search` ride the research children too: an angle on current events or
# scholarship wants the categorized search, not just the general web. All ⊆ jerv, so the
# clamp keeps them.
# `image_search` too (2026-12-24): jerv sends helpers to find pictures, and without it they read
# Commons pages one by one with web_fetch, the one road to an image address they had. It only
# returns addresses; fetching or keeping a picture stays a builder's.
RESEARCH_TOOLS = WEB_TOOLS | frozenset(
    {*MATH_TOOLS, "news", "science_search", "image_search", "current_time", "portal_search"}
)

# What a builder adds to a helper's tools (docs/archive/BUILDER_AGENTS_PLAN.md §4.4): it makes
# things (a page or figure, a document, a saved file) rather than only finding them out, and
# looks at pictures by id. Every by-id read a child makes resolves only to what its crew made or
# jerv handed over (`chat_images.crew_reach`, §4.3). `ocr` reads only an upload in the caller's
# own session, which a child has none of. A builder finds and names the shelf's things within
# that reach, names and notes only (Final and Source stay jerv's, B2b-3). The desk's pad
# tools are a crew tool, not here (crewroles.BUILDER_DESK_TOOLS). It renders pictures and
# music through the turn's one render queue, within the crew's caps (agent/renderqueue.py,
# B4a), and remixes and loops a track by id within the crew's reach, never by name (B4b). Its
# videos are its own session's (assets, pages, renders), gathered only from what its crew made
# or jerv handed it, a render counting as three against the caps (B4c).
BUILD_TOOLS: frozenset[str] = frozenset(
    {
        "canvas",
        "generate_image",
        "edit_image",
        "generate_music",
        "edit_music",
        "music_status",
        "stop_music",
        "make_loop",
        "video_assets",
        "check_video",
        "make_video",
        "video_status",
        "stop_video",
        # A bounded pause, to let a video it started finish before it hands back.
        "wait",
        "write_document",
        "make_pdf",
        "save_file",
        "fetch_image",
        "image_search",
        "view_images",
        "analyze_image",
        "find_artifacts",
        "name_artifact",
    }
)
BUILDER_TOOLS = RESEARCH_TOOLS | BUILD_TOOLS

# A reviewer (owner 2026-12-23: "a dedicated review sub agent type ... pass an artifact and do
# a review"): a helper that also looks at the pictures jerv hands it, so a check such as
# proofreading a canvas render needs no builder. It makes and changes nothing: of the desk it
# only reads (crewroles.REVIEWER), and its picture reads resolve within its crew's reach like
# a builder's (`chat_images.crew_reach`).
LOOK_TOOLS: frozenset[str] = frozenset({"view_images", "analyze_image"})
# It watches a video jerv hands it too (owner 2026-12-29: "have a reviewer also take things
# like videos"): jerv sent three builders to review a render because a reviewer took only
# pictures, and none of them could watch it. `watch_video` resolves within the crew's reach.
REVIEW_TOOLS = RESEARCH_TOOLS | LOOK_TOOLS | {"watch_video"}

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

# The CAMERA-ALERT surface: what jerv holds on the turn a motion wake runs
# (agent/camera_alerts.py). Nobody is present, and the picture in the brief is one anyone
# who can walk past the camera can write on, so it is the note pass's argument again:
# untrusted content + private data + egress is the whole trifecta, and the turn gets the
# first and none of the rest. It may look again and read the clock; it may not move the
# camera or its watch view, reach the web or a connector, message, cast, remind, write a
# pad or a report, or spawn a crew. The owner replying in that chat is an ordinary `/chat`
# turn and gets jerv's own set, as he does anywhere.
CAMERA_ALERT_TOOLS: frozenset[str] = frozenset({"camera_look", "current_time", "analyze_image"})

# The WATCH-WAKE surface: what jerv holds on the one turn a widget watch's alert wakes him
# (agent/watchlane.py, WIDGETS_PLAN.md §4.5). The brief is a feed's numbers, which whoever runs
# the feed wrote, so it is the camera wake's argument again: he may rerun that one widget (the
# `widget` tool refuses every other action and widget on this turn, `widgettools.watch_wake`),
# read the clock and read the chat's pad, and nothing else: no fetch, picture, browse, file save,
# location, reminder, future task or widget save. He says what he saw; anything more waits for
# the owner, whose reply there is an ordinary /chat turn with jerv's own set.
WATCH_WAKE_TOOLS: frozenset[str] = frozenset({"widget", "current_time", "pad_read"})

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
    # A per-persona grant of otherwise-excluded tools, admitted ahead of the registry's
    # web/NEVER_DEFAULT gates (toolregistry._admits `extra`). Lets a `tools=None` wildcard
    # agent hold ONE such tool without widening the wildcard for every web/spawn tool —
    # curator holds `run_python` and `ask_owner` this way. Empty for everyone else, so no
    # other persona's admitted set changes.
    extra_tools: frozenset[str] = frozenset()
    # Whether the server names this persona's unnamed chats from their first message
    # (agent/chat_title.py). The two that held the old `name_session` tool.
    names_chats: bool = False
    # A headless turn's own sizing (`tasks.runner.LoopTurnExecutor`), for a persona whose
    # turns are unlike a chat's: the router task its calls run on, the reasoning level every
    # call carries, and the step and cost caps. Left at these defaults, a turn is sized
    # from `agent.turn`'s effort exactly as before. Only the Minecraft bot sets them
    # (docs/plans/MINECRAFT_BOT_PLAN.md §B2): many short steps at low effort.
    turn_task: str = "agent.turn"
    turn_effort: str | None = None
    turn_steps: int | None = None
    turn_cost_tokens: int | None = None


def _profile(
    name: str,
    filename: str,
    *,
    tools: frozenset[str] | None,
    reads_knowledge_base: bool,
    budget_multiplier: int = 1,
    extra_tools: frozenset[str] = frozenset(),
    names_chats: bool = False,
    turn_task: str = "agent.turn",
    turn_effort: str | None = None,
    turn_steps: int | None = None,
    turn_cost_tokens: int | None = None,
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
        names_chats=names_chats,
        turn_task=turn_task,
        turn_effort=turn_effort,
        turn_steps=turn_steps,
        turn_cost_tokens=turn_cost_tokens,
    )


# Loaded once at import, like every other prompt (DEVELOPMENT.md "Prompts live in
# co-located .prompt files"). `curator` reuses the original Full Brain system
# prompt unchanged, so its persona and pinned version are exactly as before.
AGENTS: dict[str, AgentProfile] = {
    "curator": _profile(
        "curator",
        "system.prompt",
        tools=None,
        reads_knowledge_base=True,
        # `run_python` rides extra_tools because it is `web`-class, so the wildcard can never
        # absorb it, and curator holding it has to be a
        # deliberate line rather than a side effect of a class. `calculate` needs no grant —
        # it is `read`-class and the wildcard admits it.
        # `ask_owner` rides extra_tools too: it is NEVER_DEFAULT, so the
        # wildcard cannot absorb it, and a tool that puts a question in front of the owner
        # and ENDS THE TURN has to be a deliberate line per persona rather than a class
        # (SHOW_THE_WORKING_PLAN.md W4). In a plain conversation it records its set on the
        # turn rather than on a note conversation; the halt is the same.
        # The pad rides it too (owner, 2026-12-28: Brain chats should bring location, sleep and
        # heart rate into Python). The read tools' `to_pad` exports and run_python's `pad: true`
        # both need the chat's pad, and a wildcard can't absorb the `web`-class pad tools, so
        # without this every export in a Brain chat was refused as "this chat has no pad".
        extra_tools=frozenset({RUN_PYTHON_TOOL, ASK_OWNER_TOOL, *PAD_TOOLS, *BRAIN_MAKE_TOOLS}),
        names_chats=True,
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
        names_chats=True,
        reads_knowledge_base=False,
        # 6 (not the archivist's 4): sized when jerv's heaviest turn was a breadth-5
        # two-wave research fan, which co-saturated the 4x tree pool (~10M) and the
        # wall-clock at once. A research plan works in jerv's own context now; this stays
        # the ceiling a two-wave spawn_subagent fan draws on, not a target.
        budget_multiplier=6,
    ),
    # jerv light (WATCH_APP_PLAN.md W1). Engine-opened: the voice route opens its Watch chat,
    # so it is in no picker. 1x: a spoken answer takes a look-up at most.
    JERV_LIGHT_AGENT: _profile(
        JERV_LIGHT_AGENT,
        "jerv_light.prompt",
        tools=JERV_LIGHT_TOOLS,
        reads_knowledge_base=False,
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
    # The Minecraft bot's brain (MINECRAFT_BOT_PLAN.md §B2): KB-less, closed, engine-opened by
    # the goal route. Its turn is sized by its own task, level and caps, not agent.turn's.
    MINECRAFT_BOT_AGENT: _profile(
        MINECRAFT_BOT_AGENT,
        "minecraft_bot.prompt",
        tools=MINECRAFT_BOT_TOOLS,
        reads_knowledge_base=False,
        turn_task="agent.minecraft_bot",
        turn_effort="low",
        turn_steps=MINECRAFT_BOT_STEPS,
        turn_cost_tokens=MINECRAFT_BOT_COST_TOKENS,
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
    # The web-sandboxed sub-agent persona jerv spawns (no KB, no location, no
    # memory; their turns are never episodically appended because reads_knowledge_base
    # is False and the spawn helper never records an episode). The tree budget (Wave
    # S2) governs the fan as a whole; each child's own loop runs a focused 2x chain.
    "research": _profile(
        "research",
        "research.prompt",
        tools=RESEARCH_TOOLS,
        reads_knowledge_base=False,
        budget_multiplier=2,
    ),
    # The builder sub-agent jerv spawns for a big, separable making part
    # (docs/archive/BUILDER_AGENTS_PLAN.md): a helper's web sandbox plus the making tools, and
    # like it no KB, no location, no memory. Its longer loops come from its crew role.
    "builder": _profile(
        "builder",
        "builder.prompt",
        tools=BUILDER_TOOLS,
        reads_knowledge_base=False,
        budget_multiplier=2,
    ),
    # The reviewer sub-agent jerv spawns to check one piece of work and report, never edit it.
    "reviewer": _profile(
        "reviewer",
        "reviewer.prompt",
        tools=REVIEW_TOOLS,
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
#
# `builder` is one because it only makes sense as jerv's child: its prompt works on jerv's desk
# and hands its files back to jerv, so a chat an owner opened as it would have neither. A
# `reviewer` likewise checks work jerv hands it, so on its own it has nothing to check.
#
# `jerv_light` is one because its prompt speaks: a chat typed at it would get one-line spoken
# answers with no Markdown, and its Watch chat is the voice route's to open (W1).
#
# `minecraft_bot` is one because a goal is only itself with the bot's world behind it: the
# goal route opens its session with no scopes, under the caps (one at a time, ten a day), and
# a chat typed at it would drive the body around every one of them.
ENGINE_ONLY_PERSONAS = frozenset(
    {"note_ingest", CODER_AGENT, "builder", "reviewer", JERV_LIGHT_AGENT, MINECRAFT_BOT_AGENT}
)

# Personas only jerv's crew runs: a session of one is a child's record, never a chat the owner
# talks in. A builder's canvas refuses owner pictures by id only as a child (depth > 0), so a
# root turn in its session would hold that reach with a web-steered context. A reviewer's
# `view_images` is the same: owner-wide at depth 0, its crew's reach only as a child.
CREW_ONLY_PERSONAS = frozenset({"builder", "reviewer"})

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


# Child personas deleted with the old research pipeline (JERV_PLANS_AND_TASKS_PLAN.md P4), each
# mapped to the sandboxed web leaf it was a variant of. Old child sessions and Tasks still carry
# these names (the `agent` CHECKs admit them), and without the map `agent_for`'s curator
# fallback would turn a KB-less leaf into the Full Brain wildcard reading the row's scopes.
RETIRED_PERSONAS: dict[str, str] = {
    "research_scout": "research",
    "research_fetch": "research",
    "research_deep": "research",
    "research_library": "research",
    "research_reports": "research",
    "review": "research",
    "review_library": "research",
    "review_reports": "research",
    "summarize": "research",
}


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
    caller that forgets the distinction gets the narrow set, never the wide one.

    A retired child persona resolves to its sandboxed successor, never the curator."""
    return AGENTS.get(RETIRED_PERSONAS.get(name, name), AGENTS[DEFAULT_AGENT])


NOTE_INGEST_AGENT = "note_ingest"
"""The note-conversation persona. Named here because this module owns the two sets its
turn assembly picks between; `analysis/converse.py` and `analysis/clarify.py` each keep
their own spelling of it rather than importing the LLM stack for one string."""


def camera_alert_profile() -> AgentProfile:
    """jerv, narrowed to `CAMERA_ALERT_TOOLS` with no extra grants, for a motion wake."""
    return replace(agent_for("jerv"), tools=CAMERA_ALERT_TOOLS, extra_tools=frozenset())


def watch_wake_profile() -> AgentProfile:
    """jerv, narrowed to `WATCH_WAKE_TOOLS` with no extra grants, for a watch's wake turn."""
    return replace(agent_for("jerv"), tools=WATCH_WAKE_TOOLS, extra_tools=frozenset())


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

    So the honest behavior is to refuse the WRITE and say so, which is what removing the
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
