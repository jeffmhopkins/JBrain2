"""Agent selection: the persona registry that sets each session's prompt, tool
allowlist, and knowledge-base access (docs/reference/ASSISTANT.md "Agent selection")."""

import hashlib
from dataclasses import replace

import pytest

from jbrain.agent.agents import (
    AGENT_NAMES,
    AGENTS,
    ARCHIVIST_TOOLS,
    BRAIN_MAKE_TOOLS,
    BUILD_TOOLS,
    BUILDER_TOOLS,
    CITES_COMPUTATIONS,
    CREW_ONLY_PERSONAS,
    DEFAULT_AGENT,
    ENGINE_ONLY_PERSONAS,
    GMAIL_TOOLS,
    INTAKE_TOOLS,
    JERV_TOOLS,
    MATH_TOOLS,
    MEMORY_TOOLS,
    NON_OWNER_PERSONAS,
    NOTE_INGEST_ON_REPLY_TOOLS,
    NOTE_INGEST_THIRD_PARTY_TOOLS,
    NOTE_INGEST_UNATTENDED_TOOLS,
    OWNER_AGENTS,
    RESEARCH_TOOLS,
    RETIRED_PERSONAS,
    REVIEW_TOOLS,
    SPAWN_TOOL,
    STORABLE_OWNER_AGENTS,
    SUBAGENT_PERSONAS,
    WEB_TOOLS,
    PersonaResolutionError,
    agent_for,
    agent_for_intake,
    agent_for_owner_reply,
    is_agent,
    is_owner_agent,
    narrow_for_third_party_note,
)
from jbrain.agent.readtools import TOOLS_DIR
from jbrain.agent.toolfile import load_tool
from jbrain.agent.toolregistry import NEVER_DEFAULT, RegisteredTool, ToolRegistry


def test_fourteen_agents_are_defined() -> None:
    assert (
        frozenset(
            {
                "curator",
                "teacher",
                "jerv",
                "archivist",
                "research",
                "builder",
                "reviewer",
                "intake",
                "jmolt",
                "jmolt_observer",
                "note_ingest",
                "minecraft_dave",
                "coder",
                "traveller_rules",
                "jerv_light",
                "minecraft_bot",
            }
        )
        == AGENT_NAMES
    )
    assert DEFAULT_AGENT == "curator"


def test_curator_is_the_full_brain_default() -> None:
    """curator keeps the original Full Brain system prompt and every in-scope tool
    (allow=None), and reads the knowledge base — i.e. today's behavior unchanged."""
    curator = AGENTS["curator"]
    assert curator.tools is None
    assert curator.reads_knowledge_base is True
    assert curator.version == "agent-system-v17"


def test_teacher_is_a_socratic_tutor_that_holds_only_the_math_tools() -> None:
    """teacher's allowlist is the arithmetic pair plus the question, and nothing else, and
    it still reads no knowledge base — it teaches from the conversation. The pair is the
    owner-decided reversal of the original empty allowlist: a tutor that cannot check a
    student's arithmetic has to either trust it or assert its own. `ask_owner` joins them
    for the same reason one level up: a tutor that guesses which reading a student meant
    teaches the guess."""
    teacher = AGENTS["teacher"]
    assert teacher.tools == MATH_TOOLS | {"ask_owner"}
    assert frozenset({"calculate", "run_python"}) == MATH_TOOLS
    assert teacher.reads_knowledge_base is False
    # Nothing ELSE leaked in with them: no web, no knowledge base, no spawn.
    assert not ((teacher.tools or frozenset()) & (WEB_TOOLS | {SPAWN_TOOL}))


def test_jerv_is_a_sandboxed_web_chatbot() -> None:
    """jerv may call the web tools, the dataless clock, the owner-approved
    coarse-location read, the local vision read, and the read-only host-metrics
    summary; it reads no knowledge base."""
    jerv = AGENTS["jerv"]
    assert (
        jerv.tools
        == JERV_TOOLS
        == WEB_TOOLS
        | MATH_TOOLS
        | {
            "news",
            "science_search",
            "image_search",
            "current_time",
            "wait",
            "reminder",
            "future_task",
            "widget",
            "current_location",
            "nearby_places",
            "navigate",
            # The owner's own location history, behind the chat's Location switch.
            "where_was_i",
            "location_history",
            "location_query",
            "time_at_place",
            "find_when_at",
            "nearby_now",
            "where_are_my_tiles",
            # The owner's statistics, `general` since FOOD_TRACKER_PLAN F5.
            "read_food_log",
            "read_weight",
            "read_sleep",
            "read_heart_rate",
            "log_food",
            "lookup_food",
            "card_values",
            "weather",
            "analyze_image",
            "generate_image",
            "edit_image",
            "generate_music",
            "music_status",
            "stop_music",
            "make_loop",
            "track_lyrics",
            "track_levels",
            "edit_music",
            "track_score",
            "song_versions",
            "generation_models",
            "tool_explain",
            "transcribe",
            "analyze_video",
            "video_assets",
            "make_video",
            "video_status",
            "stop_video",
            "check_video",
            "read_video",
            "puppets",
            "generate_puppet",
            "watch_video",
            "analyze_stream",
            # The radio: tune the owner's USB SDR, release it, log APRS. jerv is the only
            # agent that holds it, and its listen action is the only thing that takes the
            # tuner lease the composer's radio icon reflects (SDR_RADIO_PLAN.md D7).
            "radio",
            # The APRS heard log (APRS_CONTROL_PLAN.md P1) — a `read` tool over a table,
            # whose CONTENTS are untrusted radio traffic from anyone in range.
            "aprs_recent",
            "grab_frame",
            "fetch_image",
            "save_file",
            "compare_images",
            "view_images",
            "canvas",
            "crop_regions",
            "ocr",
            "read_pdf",
            "read_artifact",
            "name_artifact",
            "find_artifacts",
            # The chat's pad: its own text files, kept and edited in place.
            "pad_read",
            "pad_write",
            "pad_edit",
            "pad_delete",
            "shared_pads",
            "grokipedia",
            "public_records",
            "portal_search",
            # The browse sub-agent (BROWSER_AGENT_PLAN.md B1): jerv-only, never a child's.
            "browse",
            "external_video",
            "remove_external_video",
            "query_server_metrics",
            # A notice on the owner's desk panel (JPANEL_C6_PLAN.md §2), jerv-only.
            "panel_notify",
            # A picture on one of the house's TVs, on the owner's card (agent/casttools.py).
            "cast_to_tv",
            "ring_tile",
            "camera_look",
            "camera_move",
            "camera_events",
            "camera_say",
            "camera_listen",
            "plan",
            "update_task",
            "save_report",
            "write_document",
            "make_pdf",
            "pronunciation",
            "news_briefing",
            "ask_owner",
            "spawn_subagent",
            "wait_subagents",
            "check_helpers",
            "stop_helper",
            "message_helper",
            "desk_share",
            "desk_handoff",
            "research_report",
            "remove_research_report",
            # The owner's JStream studio; ON_REQUEST too, so offered only when asked for.
            "jstream",
            # A look at the owner's PCs through JControl; ON_REQUEST like jstream.
            "jcontrol",
            # Jerv's own desktop browser; ON_REQUEST like jcontrol.
            "desktop",
            # The owner's past chats; it does nothing without a pass from /chat.
            "search_chats",
            # A message to another of his chats, with its own pass from /chat.
            "message_chat",
            # A question to him about such a message; ON_REQUEST, on the runner's reading turn.
            "ask_back",
            "edit_linked",
            "link_back",
        }
    )
    assert jerv.reads_knowledge_base is False
    assert jerv.tools is not None and SPAWN_TOOL in jerv.tools  # jerv is the spawner
    # The old research pipeline is gone (JERV_PLANS_AND_TASKS_PLAN.md P4): research is a plan.
    assert not jerv.tools & {"deep_research", "deep_produce", "deepest_research"}
    assert jerv.extra_tools == frozenset()


def test_retired_chart_tools_are_gone_from_jerv() -> None:
    """Charts are `canvas` pages now; the data-only chart tools were retired, and a grant
    naming one would point jerv at a tool no handler serves."""
    assert not {"render_bars", "render_chart", "chart_measurements"} & JERV_TOOLS


def test_curator_holds_its_extra_tools_via_the_grant_only() -> None:
    """The Full Brain curator is a `tools=None` wildcard, so it holds a `web`-class or
    NEVER_DEFAULT tool ONLY through the per-persona `extra_tools` grant — the wildcard itself
    never absorbs one, and no other wildcard persona gains it."""
    from jbrain.agent.agents import AGENTS, agent_for

    curator = agent_for("curator")
    assert curator.tools is None  # the wildcard is intact (not converted to an allowlist)
    # `run_python` is `web`-class, so
    # curator holding it has to be a deliberate line rather than something a wildcard
    # absorbed. `calculate` is deliberately NOT here — it is `read`-class and needs no grant.
    # `ask_owner` rides it too: NEVER_DEFAULT, so the wildcard cannot absorb a tool that
    # puts a question in front of the owner and ends the turn.
    # The pad rides it so a Brain chat's `to_pad` exports and run_python's `pad: true` work.
    # The make set rides it so Brain can show, keep and schedule what it computes.
    assert (
        curator.extra_tools
        == frozenset({"run_python", "ask_owner", "pad_read", "pad_write", "pad_edit", "pad_delete"})
        | BRAIN_MAKE_TOOLS
    )
    assert "calculate" not in curator.extra_tools
    # No other persona carries an extra_tools grant — the grant does not leak.
    for name, profile in AGENTS.items():
        if name != "curator":
            assert profile.extra_tools == frozenset(), name


def test_image_tools_are_jerv_and_brain_only() -> None:
    """The image tools (the analyze_image vision read and the klein generate/edit pair) live
    in jerv's allowlist and Brain's grant, nowhere else: curator's wildcard never offers the
    opt-in `web` class on its own, and the tool-less teacher offers nothing."""
    assert {"analyze_image", "generate_image", "edit_image"} <= JERV_TOOLS
    assert {"analyze_image", "generate_image", "edit_image"} <= BRAIN_MAKE_TOOLS
    assert AGENTS["curator"].tools is None
    # teacher holds the arithmetic pair and the question, and nothing else — no vision
    # tool reached it.
    assert AGENTS["teacher"].tools == MATH_TOOLS | {"ask_owner"}
    assert {"analyze_image", "generate_image", "edit_image"} & MATH_TOOLS == set()


def test_archivist_is_a_sandboxed_gmail_organizer() -> None:
    """archivist may call the gmail_* tools, its own cross-session memory, and the
    shared current_time read (to ground date queries), and reads no knowledge base, so
    no owner note/entity data is in context while it triages mail."""
    archivist = AGENTS["archivist"]
    assert (
        archivist.tools
        == ARCHIVIST_TOOLS
        == GMAIL_TOOLS | MEMORY_TOOLS | MATH_TOOLS | {"current_time"}
    )
    assert "current_time" in ARCHIVIST_TOOLS  # date awareness for older_than:/before: queries
    assert {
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
    } == GMAIL_TOOLS
    assert {"archivist_memory_read", "archivist_memory_write"} == MEMORY_TOOLS
    assert archivist.reads_knowledge_base is False


def test_long_chain_personas_earn_a_wider_turn_budget() -> None:
    """The archivist and jerv each run a long, many-tool ReAct chain (a date-by-date
    mailbox cleanup; a multi-source web thread), so each gets a widened budget_multiplier
    (the loop scales both the step cap and the cost-token budget by it); the curator
    and teacher keep the shared 1x default. jerv runs at 6 (not the archivist's 4) because
    its heaviest turn — a breadth-5 two-wave deep_research fan — needs the larger ~15M tree
    pool (tree.py), sized to the widened wall-clock."""
    assert AGENTS["archivist"].budget_multiplier == 4
    assert AGENTS["jerv"].budget_multiplier == 6
    assert AGENTS["curator"].budget_multiplier == 1
    assert AGENTS["teacher"].budget_multiplier == 1


def test_archivist_tools_are_archivist_only() -> None:
    """The gmail_* and memory tools — the archivist's EXCLUSIVE surface — live in its
    allowlist and nowhere else: curator (allow=None) never offers the opt-in `web` class,
    jerv doesn't hold them, and the tool-less teacher offers nothing. (current_time is a
    deliberate shared default-knowledge tool, so it's excluded from the exclusivity
    check.)"""
    assert AGENTS["curator"].tools is None
    assert not ((GMAIL_TOOLS | MEMORY_TOOLS) & JERV_TOOLS)
    shared_with_jerv = ARCHIVIST_TOOLS & JERV_TOOLS
    # The deliberate shared tools: the clock, and the arithmetic pair every persona holds.
    assert shared_with_jerv == MATH_TOOLS | {"current_time"}
    # The exclusivity that actually matters is unchanged — the mailbox surface is still
    # the archivist's alone; what it now shares reads nothing and reaches nothing.
    assert not ((GMAIL_TOOLS | MEMORY_TOOLS) & (MATH_TOOLS | {"current_time"}))
    assert AGENTS["teacher"].tools == MATH_TOOLS | {"ask_owner"}


def test_subagent_persona_is_web_sandboxed_and_kb_less() -> None:
    """research reads the web + clock; it does not read the knowledge base, does not hold
    `current_location` (M2), and — since child-initiated nesting was removed — does not
    hold `spawn_subagent`: children are always leaves."""
    research = AGENTS["research"]
    assert (
        research.tools
        == RESEARCH_TOOLS
        == WEB_TOOLS
        | MATH_TOOLS
        | {
            "news",
            "science_search",
            "image_search",
            "current_time",
            "portal_search",
        }
    )
    assert research.reads_knowledge_base is False
    assert "current_location" not in (research.tools or frozenset())
    # No child persona can spawn — the tree is exactly two levels (jerv → leaves).
    assert SPAWN_TOOL not in (research.tools or frozenset())


def test_spawn_set_is_the_research_builder_and_reviewer_personas() -> None:
    """The closed spawn set is the three child personas — `spawn_subagent` validates against
    it BEFORE agent_for (which would otherwise resolve an unknown name to the KB-capable
    curator). review and summarize went with the feeding waves."""
    assert frozenset({"research", "builder", "reviewer"}) == SUBAGENT_PERSONAS
    assert SUBAGENT_PERSONAS <= AGENT_NAMES
    assert all(AGENTS[p].reads_knowledge_base is False for p in SUBAGENT_PERSONAS)


def test_builder_persona_is_research_plus_the_making_tools() -> None:
    """A builder reads the web like a helper and adds only the making tools; it never
    reads the knowledge base, never holds the location, and cannot spawn."""
    builder = AGENTS["builder"]
    assert builder.tools == BUILDER_TOOLS == RESEARCH_TOOLS | BUILD_TOOLS
    making = {"canvas", "write_document", "make_pdf", "save_file", "fetch_image", "image_search"}
    # The by-id readers and the shelf tools resolve within the crew's reach
    # (chat_images.crew_reach).
    shelf = {"view_images", "analyze_image", "find_artifacts", "name_artifact"}
    # The renders go through the turn's render queue (agent/renderqueue.py).
    renders = {"generate_image", "edit_image", "generate_music", "edit_music", "make_loop"}
    renders |= {"music_status", "stop_music"}
    video = {"video_assets", "check_video", "make_video", "video_status", "stop_video", "wait"}
    assert frozenset({*making, *shelf, *renders, *video}) == BUILD_TOOLS
    assert builder.reads_knowledge_base is False
    assert "current_location" not in BUILDER_TOOLS
    assert SPAWN_TOOL not in BUILDER_TOOLS
    assert builder.budget_multiplier == 2
    # Only jerv starts one: no owner opens a builder chat, yet its sessions are storable.
    assert "builder" in ENGINE_ONLY_PERSONAS and not is_owner_agent("builder")
    assert "builder" in STORABLE_OWNER_AGENTS


def test_reviewer_persona_is_research_plus_the_picture_reads_and_watching() -> None:
    """A reviewer reads the web like a helper, looks at handed pictures and watches handed
    videos; it makes nothing, never reads the knowledge base, never holds the location, and
    cannot spawn."""
    reviewer = AGENTS["reviewer"]
    assert reviewer.tools == REVIEW_TOOLS
    assert RESEARCH_TOOLS | {"view_images", "analyze_image", "watch_video"} == REVIEW_TOOLS
    # image_search is a helper's search (it returns addresses), not a making tool.
    assert not REVIEW_TOOLS & (BUILD_TOOLS - {"view_images", "analyze_image", "image_search"})
    assert reviewer.reads_knowledge_base is False
    assert "current_location" not in REVIEW_TOOLS
    assert SPAWN_TOOL not in REVIEW_TOOLS
    assert "reviewer" in ENGINE_ONLY_PERSONAS and not is_owner_agent("reviewer")
    assert "reviewer" in CREW_ONLY_PERSONAS and "reviewer" in STORABLE_OWNER_AGENTS


def test_intake_is_a_capture_only_non_owner_persona() -> None:
    """The intake interviewer a stranger runs: EMPTY tool allowlist (so dispatch refuses
    every tool), no knowledge base, and a 1x budget — not jerv/archivist's 4x cost lever
    (docs/archive/GUIDED_INTAKE_PLAN.md §5)."""
    intake = AGENTS["intake"]
    assert intake.tools == INTAKE_TOOLS == frozenset()
    assert intake.reads_knowledge_base is False
    assert intake.budget_multiplier == 1
    # It shares no tool with any owner/jerv/archivist persona — it holds none.
    assert not ((intake.tools or frozenset()) & (JERV_TOOLS | ARCHIVIST_TOOLS))


def test_intake_is_not_owner_selectable() -> None:
    """intake is a NON-owner persona: resolvable + pinned, but excluded from the set an
    owner may open a session/task as (it must never land in app.agent_sessions, whose
    agent CHECK excludes it). is_owner_agent gates the owner session/task routes.

    OWNER_AGENTS excludes the ENGINE-ONLY personas as well — a different exclusion for a
    different reason (they are owner-side, they are simply not a person's to pick)."""
    assert AGENT_NAMES - frozenset({"intake"}) - ENGINE_ONLY_PERSONAS == OWNER_AGENTS
    assert "intake" not in OWNER_AGENTS
    assert is_owner_agent("curator") and is_owner_agent("jerv")
    assert not is_owner_agent("intake")


def test_agent_for_intake_fails_closed_never_curator() -> None:
    """A non-owner intake session resolves ONLY to intake; an unknown/tampered/empty
    persona raises rather than falling back to the KB-capable curator (the §5/§11
    fail-closed requirement — the opposite of agent_for)."""
    assert agent_for_intake("intake").name == "intake"
    assert frozenset({"intake"}) == NON_OWNER_PERSONAS
    for bad in ("curator", "jerv", "archivist", "research", "nonesuch", ""):
        with pytest.raises(PersonaResolutionError):
            agent_for_intake(bad)


# --- note_ingest: the note conversation's closed allowlist (D16) ----------
#
# AGENT_INGEST_CONVERSATION_PLAN.md D1/D16: a note conversation is the ordinary agent loop
# under its OWN closed tool allowlist, never the curator wildcard. W2 ships the mechanism
# with an empty set (the graph-write tools do not exist yet), so these tests are what make
# W3's widening deliberate rather than accidental.

# The four verbs D16 names as provably outside the persona. `file_correction` and
# `add_source_exclusion` write a NOTE that re-enters ingestion, so a hostile note body could
# launder itself into an owner-attributed source note and a second conversation.
_FORBIDDEN_FOUR = frozenset(
    {"file_correction", "add_source_exclusion", "make_intake_link", "remember"}
)

# Every domain scope a session can hold — the widest a note conversation could ever run at,
# so the closure below is proven by the ALLOWLIST rule and not by domain invisibility.
_EVERY_SCOPE = frozenset({"general", "health", "finance", "location", "external", "jmolt"})


async def _noop(_args: dict, _ctx: object) -> object:  # pragma: no cover - never dispatched
    return None


def _every_shipped_tool() -> ToolRegistry:
    """The real registry over every shipped `.tool` sidecar, handlers stubbed. Going
    through the registry (not the dataclass field) is the point: `allowed_names` is the
    dispatch-time gate the loop actually consults."""
    return ToolRegistry(
        [RegisteredTool(load_tool(p), _noop) for p in sorted(TOOLS_DIR.glob("*.tool"))]
    )


def test_the_profile_carries_the_unattended_set_so_a_forgotten_caller_narrows() -> None:
    """D8's split is asymmetric on purpose, and this is the asymmetry.

    `AgentProfile.tools` — what every resolution path reads by default — is the
    UNATTENDED set. The wider one exists only behind `agent_for_owner_reply`, so a caller
    that never heard of the split (the task runner, a session listing, a future entry
    point) gets the narrow surface. The other arrangement fails the other way: it would
    hand `correct_fact` to a pass the owner is not present for, which is exactly the
    authority D8 withholds."""
    assert AGENTS["note_ingest"].tools == NOTE_INGEST_UNATTENDED_TOOLS
    assert agent_for("note_ingest").tools == NOTE_INGEST_UNATTENDED_TOOLS
    # And the two sets are genuinely different objects, not one aliased twice — the
    # failure mode where "the split" is a rename.
    assert NOTE_INGEST_ON_REPLY_TOOLS != NOTE_INGEST_UNATTENDED_TOOLS


def test_the_on_reply_set_adds_exactly_the_seven_names_and_keeps_the_unattended_six() -> None:
    """TOOL_SURFACE's on-reply rows, enumerated. A SUPERSET: the reply turn is the same
    agent finishing the same note, so it keeps the write path it was recording with — and
    since R3 it is where `assert_fact` lives, because "record one more thing the owner
    just told me" is INCREMENTAL and incremental must never license a sweep. Unattended
    it would be a second fact verb beside the reading the settle sweeps off."""
    assert NOTE_INGEST_ON_REPLY_TOOLS > NOTE_INGEST_UNATTENDED_TOOLS
    assert {
        "assert_fact",
        "correct_fact",
        "merge_entities",
        "prefs_write",
        "search",
        "read_note",
        "relate",
    } == NOTE_INGEST_ON_REPLY_TOOLS - NOTE_INGEST_UNATTENDED_TOOLS
    # `prefs_read` is in NEITHER (TOOL_SURFACE Cut #1: D15 already injects the document
    # into the system prompt, so the tool would be a second overlapping memory surface).
    assert "prefs_read" not in NOTE_INGEST_ON_REPLY_TOOLS
    # Nothing outward-facing. The owner replying does not sanitize the note body still
    # sitting in this turn's context, so the trifecta is just as complete on-reply.
    outward = WEB_TOOLS | GMAIL_TOOLS | {"news", "web_fetch", "grokipedia"}
    assert not (outward & NOTE_INGEST_ON_REPLY_TOOLS)


def test_agent_for_owner_reply_widens_only_the_note_and_rules_personas() -> None:
    """The selector is called unconditionally from `/chat`, so every other persona has to
    come back byte-identical — otherwise the note split would be a chat-wide change. The
    Traveller rules companion's one write widens the same way (its own test below)."""
    assert agent_for_owner_reply("note_ingest").tools == NOTE_INGEST_ON_REPLY_TOOLS
    # Everything else is the same OBJECT, not merely an equal one.
    for name in AGENT_NAMES - {"note_ingest", "traveller_rules"}:
        assert agent_for_owner_reply(name) is AGENTS[name]
    # An unknown/malformed stored name still falls back to curator, unwidened — the
    # fallback must not become a door into the note persona's write set.
    assert agent_for_owner_reply("no-such-agent") is AGENTS[DEFAULT_AGENT]
    # The widened profile is otherwise the note persona unchanged: same prompt version,
    # same empty `extra_tools` (which `_admits` honors AHEAD of the NEVER_DEFAULT gate).
    widened = agent_for_owner_reply("note_ingest")
    assert widened.name == "note_ingest"
    assert widened.version == AGENTS["note_ingest"].version
    assert widened.extra_tools == frozenset()
    assert widened.reads_knowledge_base is True


def test_the_on_reply_writes_are_never_default_and_the_reads_are_not() -> None:
    """Constraint 9 at the point it bites: a `mutate`/`sensitive` tool outside
    NEVER_DEFAULT is handed to the CURATOR by `allow=None` on every ordinary chat turn.
    Asserted on the three WRITES only — `search`/`read_note`/`relate` are curator's
    already and belong in its wildcard."""
    from jbrain.agent.toolregistry import NEVER_DEFAULT

    assert {"correct_fact", "merge_entities", "prefs_write"} <= NEVER_DEFAULT
    registry = _every_shipped_tool()
    curator = AGENTS["curator"]
    wildcard = registry.allowed_names(_EVERY_SCOPE, curator.tools, curator.extra_tools)
    assert not ({"correct_fact", "merge_entities", "prefs_write"} & wildcard)


def test_the_unattended_pass_can_never_reach_an_on_reply_verb() -> None:
    """The first of the two directions the split has to prove, at the dispatch gate.

    Every shipped sidecar is in this registry, including the three on-reply writes — so
    the closure is the ALLOWLIST's doing and not an accident of what happens to be
    wired."""
    registry = _every_shipped_tool()
    assert all(n in registry for n in ("correct_fact", "merge_entities", "prefs_write"))
    unattended = AGENTS["note_ingest"]
    for scopes in (frozenset(), frozenset({"general"}), _EVERY_SCOPE):
        admitted = registry.allowed_names(scopes, unattended.tools, unattended.extra_tools)
        assert admitted == NOTE_INGEST_UNATTENDED_TOOLS
        assert not (admitted & (NOTE_INGEST_ON_REPLY_TOOLS - NOTE_INGEST_UNATTENDED_TOOLS))


def test_the_reply_turn_admits_the_on_reply_verbs_and_still_nothing_else() -> None:
    """The other direction: the widened profile really does reach the three writes and
    the three reads — and reaches nothing beyond its own allowlist, at every scope."""
    registry = _every_shipped_tool()
    widened = agent_for_owner_reply("note_ingest")
    for scopes in (frozenset(), frozenset({"general"}), _EVERY_SCOPE):
        admitted = registry.allowed_names(scopes, widened.tools, widened.extra_tools)
        assert admitted == NOTE_INGEST_ON_REPLY_TOOLS
    # The D16 four stay outside on the reply turn too — the owner replying does not
    # unlock the verbs that write a note back into ingestion.
    assert not (_FORBIDDEN_FOUR & NOTE_INGEST_ON_REPLY_TOOLS)


def test_the_third_party_set_is_the_unattended_write_core_minus_the_owner_channel() -> None:
    """D10, enumerated. A stranger's words may cause a FACT and nothing else.

    The whole write path survives, unnarrowed — D10 says intake commits "unrestricted in
    *what* it may write", and narrowing what a stranger's note may SAY would be a
    different decision from the one ratified. Two verbs and not three since R3, and that
    is not a narrowing of this set: it is derived from the unattended one, which now holds
    a single fact verb so that no pass can write a fact its own closing reading omits.
    What goes HERE is the one verb that is a CHANNEL: `ask_owner` writes a model-authored
    question, out of stranger-controlled text, into the owner's notes tab in his own
    agent's voice, and the answer he types is appended to the note as source text and
    re-ingested. (A third-party reading also never SWEEPS — that gate is the settle's,
    `clarify.PassReading.third_party`, not this set's.)"""
    assert {
        "resolve_entity",
        "close_reading",
        "find_entity",
        "read_entity",
        "current_time",
    } == NOTE_INGEST_THIRD_PARTY_TOOLS
    assert {"ask_owner"} == NOTE_INGEST_UNATTENDED_TOOLS - NOTE_INGEST_THIRD_PARTY_TOOLS
    # A strict subset of BOTH shipped sets, which is what makes it a narrowing rather
    # than a third surface with its own reach: it can hold nothing the owner's own note
    # conversation does not already hold.
    assert NOTE_INGEST_THIRD_PARTY_TOOLS < NOTE_INGEST_UNATTENDED_TOOLS
    assert NOTE_INGEST_THIRD_PARTY_TOOLS < NOTE_INGEST_ON_REPLY_TOOLS


def test_a_third_party_note_never_reaches_an_on_reply_verb_on_either_turn() -> None:
    """The claim that makes this one set instead of two: it serves the reply turn too.

    D8 widens the reply turn because the owner is the only voice in the room. On a note
    a stranger wrote he is not — the submitted body is turn 0 and is still in context —
    so the three on-reply WRITES stay out with him present. `correct_fact` is the sharp
    one: its `decide()` branch force-supersedes and PINS, so a fact it writes is one no
    later note can supersede, past every confidence guard in the arbiter."""
    registry = _every_shipped_tool()
    # The verbs are all really in this registry, so the closure below is the allowlist's
    # doing and not an accident of what happens to be wired.
    assert all(n in registry for n in ("correct_fact", "merge_entities", "prefs_write"))
    narrowed = narrow_for_third_party_note(agent_for_owner_reply("note_ingest"))
    for scopes in (frozenset(), frozenset({"general"}), _EVERY_SCOPE):
        admitted = registry.allowed_names(scopes, narrowed.tools, narrowed.extra_tools)
        assert admitted == NOTE_INGEST_THIRD_PARTY_TOOLS
        assert "ask_owner" not in admitted
        assert not (admitted & (NOTE_INGEST_ON_REPLY_TOOLS - NOTE_INGEST_THIRD_PARTY_TOOLS))
    # The D16 four are outside it too, so a stranger's body cannot reach the verbs that
    # would write a note back into ingestion under the owner's own attribution.
    assert not (_FORBIDDEN_FOUR & NOTE_INGEST_THIRD_PARTY_TOOLS)


def test_the_third_party_narrowing_runs_last_and_leaves_every_other_persona_alone() -> None:
    """It UNDOES the on-reply widening, so ordering is load-bearing: applied before
    `agent_for_owner_reply` it would be silently overwritten by it, and the reply turn on
    a stranger's note would hold `prefs_write` while every test of the narrowing passed.

    Idempotent, and identity on every other persona, so `/chat` can apply it without a
    persona test at the call site that a later edit could drop."""
    widened = agent_for_owner_reply("note_ingest")
    once = narrow_for_third_party_note(widened)
    assert once.tools == NOTE_INGEST_THIRD_PARTY_TOOLS
    assert narrow_for_third_party_note(once).tools == NOTE_INGEST_THIRD_PARTY_TOOLS
    # The other order is the bug this asserts against.
    assert agent_for_owner_reply(once.name).tools == NOTE_INGEST_ON_REPLY_TOOLS
    # Otherwise the note persona unchanged: same prompt version, same empty extra_tools
    # (which `_admits` honors AHEAD of the NEVER_DEFAULT gate), same KB access.
    assert once.name == "note_ingest"
    assert once.version == AGENTS["note_ingest"].version
    assert once.extra_tools == frozenset()
    assert once.reads_knowledge_base is True
    for name in AGENT_NAMES - {"note_ingest"}:
        assert narrow_for_third_party_note(AGENTS[name]) is AGENTS[name]
    assert narrow_for_third_party_note(agent_for("no-such-agent")) is AGENTS[DEFAULT_AGENT]


def test_an_emr_note_narrows_both_turns_at_the_dispatch_gate() -> None:
    """W4/D9's narrowing, asserted where the loop actually asks — over every shipped
    sidecar, at every scope, on BOTH turns.

    The reply turn is the one that matters most and the one the split's own asymmetry
    does not cover: `agent_for_owner_reply` WIDENS, so a caller that forgot the EMR
    narrowing would hand a note the deterministic parser owns the full write surface.
    `correct_fact` is the sharpest of the four — at an empty address it commits active +
    PINNED, and a pinned lab head makes every later import of that reading `held`."""
    from jbrain.agent.agents import NOTE_GRAPH_WRITE_TOOLS, narrow_for_emr

    registry = _every_shipped_tool()
    assert all(n in registry for n in NOTE_GRAPH_WRITE_TOOLS)  # not a wiring accident
    for base in (AGENTS["note_ingest"], agent_for_owner_reply("note_ingest")):
        narrowed = narrow_for_emr(base)
        for scopes in (frozenset(), frozenset({"general"}), _EVERY_SCOPE):
            admitted = registry.allowed_names(scopes, narrowed.tools, narrowed.extra_tools)
            assert not (admitted & NOTE_GRAPH_WRITE_TOOLS)
            # ...and nothing else was lost with them: the thread can still ask, read the
            # graph, and be told what the deterministic parse did.
            assert admitted == (base.tools or frozenset()) - NOTE_GRAPH_WRITE_TOOLS
            assert "ask_owner" in admitted


def test_a_note_that_is_both_third_party_and_emr_owned_gets_the_intersection() -> None:
    """W4's two halves over ONE note, which is the case neither half could write alone.

    The predicates are independent and a note can satisfy both: an approved guided-intake
    submission enacts into an `untrusted_origin` note (D10), and if the owner filed that
    submission to health / `Records` with the archive or PDF attached, `emr_owned` reads
    it as importer-owned too (D9). Nothing forbids that note; what must not happen is the
    turn coming out WIDER than either narrowing alone. Getting it wrong is silent — the
    thread looks identical, and the only visible difference is a fact written onto a note
    the deterministic parse is authoritative for, out of a stranger's text.

    So the merged answer is the INTERSECTION of the two, and the composition is a property
    of the functions rather than of the call order: `narrow_for_emr` SUBTRACTS and
    `narrow_for_third_party_note` INTERSECTS, so they commute. Assigning the third-party
    set outright — the shape the intake half shipped, correct while it was alone — would
    hand `resolve_entity` and `assert_fact` straight back whenever it ran second, which is
    exactly the order `/chat` and the unattended runner both use."""
    from jbrain.agent.agents import NOTE_GRAPH_WRITE_TOOLS, narrow_for_emr

    both = NOTE_INGEST_THIRD_PARTY_TOOLS - NOTE_GRAPH_WRITE_TOOLS
    # Enumerated, not derived: what a stranger's words on an EMR note may reach is the two
    # entity reads and the clock. No write verb, and no channel to the owner.
    assert both == {"find_entity", "read_entity", "current_time"}

    registry = _every_shipped_tool()
    for base in (AGENTS["note_ingest"], agent_for_owner_reply("note_ingest")):
        # Both orders, because two call sites apply them and a third could pick either.
        emr_then_third = narrow_for_third_party_note(narrow_for_emr(base))
        third_then_emr = narrow_for_emr(narrow_for_third_party_note(base))
        assert emr_then_third.tools == both
        assert third_then_emr.tools == both
        for scopes in (frozenset(), frozenset({"general"}), _EVERY_SCOPE):
            for narrowed in (emr_then_third, third_then_emr):
                admitted = registry.allowed_names(scopes, narrowed.tools, narrowed.extra_tools)
                assert admitted == both
                # Neither half's own guarantee is weakened by the other being applied.
                assert not (admitted & NOTE_GRAPH_WRITE_TOOLS)
                assert "ask_owner" not in admitted
                assert not (admitted - NOTE_INGEST_THIRD_PARTY_TOOLS)
                assert not (_FORBIDDEN_FOUR & admitted)
    # Applying either one twice, or in either order, is the same set: a caller may narrow
    # unconditionally without knowing what another caller already did.
    once = narrow_for_third_party_note(narrow_for_emr(AGENTS["note_ingest"]))
    assert narrow_for_emr(once).tools == both
    assert narrow_for_third_party_note(once).tools == both


def test_note_ingest_holds_an_explicit_closed_allowlist_not_the_wildcard() -> None:
    """`tools` is a frozenset, never None. `None` is the curator wildcard — the single
    thing D16 forbids for the persona that will hold graph writes — and the difference is
    invisible at the call site (`allow is not None` is the whole gate)."""
    note = AGENTS["note_ingest"]
    assert note.tools is not None
    assert isinstance(note.tools, frozenset)
    assert note.tools == NOTE_INGEST_UNATTENDED_TOOLS
    # The whole unattended set, and nothing else: two graph writes, `ask_owner`, two
    # entity reads, the clock. Enumerated rather than derived, so a tool arrives here by
    # being named and never by inheriting anything — which is how `close_reading` (R1 of
    # `AGENT_INGEST_REWRITE.md`) had to arrive, and how `assert_fact` had to LEAVE in R3.
    assert note.tools == {
        "resolve_entity",
        "close_reading",
        "ask_owner",
        "find_entity",
        "read_entity",
        "current_time",
    }
    # `extra_tools` is admitted AHEAD of the web / NEVER_DEFAULT gates, so it is the one way
    # to hand this persona a tool without touching its allowlist. It stays empty in W3 too.
    assert note.extra_tools == frozenset()
    # W3: True, and the flip is what makes constraint 2 real — a False agent runs with EMPTY
    # read scopes, under which the domain-visible entity reads cannot reach a row and there
    # are no scopes to narrow to `(note_domain, 'general')`.
    assert note.reads_knowledge_base is True
    # 2x, matching the KB-less children: inert while the persona is tool-less, but W3's
    # resolve/assert chain runs many calls per note and a truncated turn is a correctness
    # problem (plan constraint 6: the settle sweep must not run on one), not a short answer.
    assert note.budget_multiplier == 2


def test_note_ingest_admits_only_its_allowlist_through_the_real_registry() -> None:
    """The closure, proven at the dispatch gate rather than on the dataclass: at every
    scope, over every shipped sidecar, the admitted set is EXACTLY the allowlist and never
    more. Rule 2 of `_admits` (`allow is not None and name not in allow`) is what closes
    it, and it fires BEFORE the web and NEVER_DEFAULT gates — so the closure does not
    depend on a tool's permission class, its domains, or its NEVER_DEFAULT membership.

    This registry globs the sidecar directory, so it holds the graph writes too — which
    is the stricter test: even where their sidecars ARE present, the closure holds. The
    registry `analysis.converse` actually builds is narrower still (the same six, with
    the graph writes bound to one note), and `readtools.build_registry` drops those two
    sidecars outright."""
    registry = _every_shipped_tool()
    note = AGENTS["note_ingest"]
    assert note.tools is not None  # the wildcard would make every assertion below vacuous
    assert len(registry) > 100  # the real sidecar set, not a two-tool stub

    # Including NO scopes: every one of the six declares no `domains`, so registry
    # VISIBILITY was never what the `reads_knowledge_base` flip bought — the schemas the
    # model is offered are the same six at every scope. What the flip bought is at the
    # DB: `read_context(pid, ())` is `owner_scoped` with an empty scope list, so
    # `has_domain_scope` is false for every domain and the entity reads would answer
    # "nothing in scope" for every name in the note. RLS is the firewall; the allowlist
    # is the surface.
    for scopes in (frozenset(), frozenset({"general"}), _EVERY_SCOPE):
        assert registry.allowed_names(scopes, note.tools, note.extra_tools) == note.tools
        offered = [t.name for t in registry.schemas_for(scopes, note.tools, note.extra_tools)]
        assert sorted(offered) == sorted(note.tools)


def test_note_ingest_cannot_reach_the_four_verbs_d16_names() -> None:
    """`file_correction`, `add_source_exclusion`, `make_intake_link` and `remember` are
    REAL registered tools that the curator wildcard does admit — they are outside this
    persona because its allowlist excludes them, not because they are absent from the box.
    That contrast is the whole content of D16."""
    registry = _every_shipped_tool()
    note, curator = AGENTS["note_ingest"], AGENTS["curator"]
    assert all(name in registry for name in _FORBIDDEN_FOUR)

    admitted = registry.allowed_names(_EVERY_SCOPE, note.tools, note.extra_tools)
    assert not (_FORBIDDEN_FOUR & admitted)
    # The wildcard reaches all four — what a note conversation would inherit without D16.
    wildcard = registry.allowed_names(_EVERY_SCOPE, curator.tools, curator.extra_tools)
    assert wildcard >= _FORBIDDEN_FOUR
    # And the closure holds for the classes the wildcard itself excludes, so no future
    # loosening of the web / NEVER_DEFAULT gates can leak one in through the back.
    assert not ({"web_search", "web_fetch", SPAWN_TOOL, "deep_produce"} & admitted)


def test_agent_for_resolves_note_ingest_and_never_the_curator_fallback() -> None:
    """`agent_for` falls back to the KB-capable curator — the WILDCARD persona — on any
    unknown name. A typo between this profile's key and the DB CHECK would therefore hand a
    note conversation every tool D16 exists to withhold, silently. Pin the exact key."""
    profile = agent_for("note_ingest")
    assert profile is AGENTS["note_ingest"]
    assert profile.name == "note_ingest"
    assert profile.tools == NOTE_INGEST_UNATTENDED_TOOLS  # a closed set, not curator's None
    assert profile.tools is not None
    assert is_agent("note_ingest")


def test_note_ingest_is_owner_side_and_never_spawnable() -> None:
    """It mints an app.agent_sessions row, so it must be STORABLE owner-side (migration
    0192 widens both agent CHECKs to match; test_agent_session_rls/test_tasks_rls iterate
    STORABLE_OWNER_AGENTS against the DB, which is what keeps AGENTS and the CHECK from
    drifting).

    It is NOT in SUBAGENT_PERSONAS: a spawnable note-ingest persona would be a path for any
    other agent to reach whatever W3 grants this one — jerv could spawn a child holding the
    graph writes. Nothing spawns a note conversation; the ingest path opens it."""
    assert "note_ingest" in STORABLE_OWNER_AGENTS
    assert "note_ingest" not in NON_OWNER_PERSONAS
    assert "note_ingest" not in SUBAGENT_PERSONAS


def test_note_ingest_is_engine_only_and_not_selectable() -> None:
    """ASSISTANT.md says the note persona "is not selectable — the engine opens it, never
    a picker", and this is what makes that true rather than aspirational.

    `POST /sessions {"agent": ...}` and the task launcher both gate on OWNER_AGENTS
    (`api/sessions.py`, `api/tasks.py`), so leaving `note_ingest` in that set accepted a
    hand-started note persona: no note, no frame, no `note_conversations` row, and
    owner-chosen read scopes. Inert today behind the empty allowlist — and exactly the
    door W3 must not find already open when it fills that allowlist with graph writes."""
    assert "note_ingest" in ENGINE_ONLY_PERSONAS
    assert "note_ingest" not in OWNER_AGENTS
    assert not is_owner_agent("note_ingest")
    # The engine-only set narrows what a person may pick, and nothing else: every other
    # owner persona is still selectable, and the storable set is unchanged.
    assert is_owner_agent("curator") and is_owner_agent("archivist")
    assert STORABLE_OWNER_AGENTS == AGENT_NAMES - NON_OWNER_PERSONAS


def test_coder_is_kb_blind_engine_only_and_never_runs_in_the_loop() -> None:
    """A Coder chat (CODER_SESSIONS_PLAN C2) resolves to itself, never to agent_for's curator
    fallback; it reads no knowledge base and holds no tool; only the Coder create route opens
    one; it is never spawnable; and `/chat` refuses its turns (the Coder runner owns them)."""
    from jbrain.agent.agents import NOT_LOOP_RUNNABLE, runs_in_agent_loop

    coder = agent_for("coder")
    assert coder.name == "coder" and coder.tools == frozenset()
    assert coder.reads_knowledge_base is False and coder.extra_tools == frozenset()
    assert "coder" in ENGINE_ONLY_PERSONAS and not is_owner_agent("coder")
    assert "coder" in STORABLE_OWNER_AGENTS and "coder" not in SUBAGENT_PERSONAS
    assert frozenset({"coder"}) == NOT_LOOP_RUNNABLE
    assert not runs_in_agent_loop("coder") and runs_in_agent_loop("jerv")


def test_agent_for_falls_back_to_curator() -> None:
    assert agent_for("jerv").name == "jerv"
    # An unknown/old/malformed stored value never breaks a turn — it runs as curator.
    assert agent_for("nonesuch").name == DEFAULT_AGENT
    assert agent_for("").name == DEFAULT_AGENT


def test_is_agent() -> None:
    assert is_agent("curator") and is_agent("teacher") and is_agent("jerv")
    assert not is_agent("editor")


def test_persona_prompts_pinned_to_their_versions() -> None:
    """Each persona prompt carries a safety policy (the data/instruction boundary,
    the tutor's no-cheating rule, jerv's sandbox); editing one must be a deliberate
    version bump, like every .prompt file (DEVELOPMENT.md)."""
    pins = {
        "curator": (
            "agent-system-v17",
            "ec29b41013ee3ac10b052f54acbeb23f286a7f7d127a5a45258ed45f59b2a569",
        ),
        "teacher": (
            "agent-teacher-v4",
            "dfba7cd7bc1247bc8a6e0a1c7b082ce53f58341ba3f4313f0006a992dd046296",
        ),
        # v122: work to check goes to a reviewer, handed its pictures, not to a builder.
        # v123: a recheck after a fix reopens the same reviewer (`reopen`).
        # v124: a builder takes every artifact kind by `handover`; text goes on the desk.
        # v125: a child can be handed a `plan` it works with `work_step`.
        # v126: helpers of an earlier turn, a Stop's cut-off ones too, restart by `reopen`.
        # v127: a check is a reviewer, never a task with no role; a desk file alone will do.
        # v128: Reddit threads are found by web_search; a hard-blocked page is final.
        # v129: a fetch-compute-draw loop that will repeat is saved as a widget.
        # v130: the owner's own location history, behind a per-chat switch.
        # v131: trimmed by a third, mostly where it repeated the tools' own descriptions;
        # the compute and citation rules are unchanged (TOOL_CATALOG_PLAN.md T3).
        # v132: "Tile" means the owner's Bluetooth trackers, read by where_are_my_tiles.
        # v133: American spelling, no change in what it asks.
        # v134: ring_tile makes one play its song from the box.
        # v135: letter, spelling, count, alphabetical and decimal questions go to run_python.
        # v136: a video longer than its track plays it again back to back; the mix crossfades.
        # v137: songs that follow one another go in video_assets more_audio.
        # v139: a video to check goes to a reviewer, which watches it.
        # v140: a web cite copies the marker its result names, never counts sources.
        # v141: an X post link is a plain link unless showing it is the point; then `![…](…)`.
        # v142: a PDF's own text is read with read_pdf; ocr is for pictures and scans.
        "jerv": (
            "agent-jerv-v142",
            "c0473db45becca498414d3ded2f0f0c63a50cedea12337d594addaaf688bb758",
        ),
        "archivist": (
            "agent-archivist-v16",
            "34858bbdbff9aae808d0c5d3b425b5678e4774db7df73a5f156486d41820949c",
        ),
        # v24: image_search, for a brief that asks for pictures.
        # v25: Reddit threads are found by web_search, not Reddit's own search.
        # v26: a brief that only writes something out is done directly, not refused.
        "research": (
            "agent-research-v26",
            "9029c2e8b215aab2734af2186e2d0a725181e5515a0be0d60058bebb1865b561",
        ),
        # A helper that looks at handed pictures and reports, never edits (owner 2026-12-23).
        # v2: image_search, as a helper has it. v3: watches a handed-over video.
        "reviewer": (
            "agent-reviewer-v3",
            "fdcb4efa6bf3bcd84aa620b59f036e63bde943573b1aafaf198a645e3c0e210a",
        ),
        # A helper with the making tools and more room (BUILDER_AGENTS_PLAN.md B2).
        # v10: a draft follows its desk file; a made video is watched before the summary; the
        # JBFX catalog comes from check_video reference=true. v11: made videos and narration
        # by key, and jerv's documents by the desk.
        "builder": (
            "agent-builder-v11",
            "2ac3fee1a26f7c21bee4258b7f10da5c35d59b9a97e23f7ae0f74c09dda32bbc",
        ),
        "intake": (
            "agent-intake-v2",
            "87247ecb5dba23a8d2bd46c607235061f9f8ebe5fa68d7ec184b8a8853fb20ce",
        ),
        "jmolt": (
            "agent-jmolt-v6",
            "bffd4fa4626ed2dbd15140d448cd1be30f9f6838831a75159b3e53c545a1485a",
        ),
        "jmolt_observer": (
            "agent-jmolt-observer-v2",
            "03444f0072bfb080312b2eb07cd0a037fb01ededad75b6adb33095c9d12c98a3",
        ),
        # v8: `mc_show_map`, the map card in the app chat (§P3), and that it isn't in game.
        # v9: saved places are only ever where the player stands (never "transport beacons" yet).
        # v10: in game, the deep scan's daily limit (§M17) and saying how many are left.
        # v11: `mc_players` finds one player (§M18), and the item guide is the only source
        # on the Old Makers' items, in game only what the asker has unlocked (§M19).
        # v12: `mc_transport` (§M10), and "transport beacon" once the guide describes it.
        # v13: `mc_replicator_program`, in game only, for the asker's held Replicator (§M15).
        # v14: `mc_wormhole_aim` (§M12), only once the guide describes wormholes.
        # v15–v16: the in-game door moved to /dave, /d and /ai, and Dave's story (lore canon).
        # v17: `mc_find_mob`, and `mc_locate` in every dimension (§M22).
        # v18: `mc_find_item`, chests and the ground; near is free, wider a deep scan (§M23).
        # v20: goals with a count and `mc_goal_progress` (§M24), and `mc_tricorder_scan` (§M25).
        # v21: `mc_gates_beacons`, and `mc_show_map`'s gate and beacon focuses (§M26).
        # v23: v22's two halves merged: the scan's status read and the map's scan focus
        # (§M25), and `mc_find_villager` / `mc_find_pet` with the lore's two lines and the
        # Tricorder pointing through a known portal (§M4e).
        # v24: `mc_show_map`'s villager and pet focuses, after a finder (§M4e on the map).
        "minecraft_dave": (
            "agent-minecraft-dave-v25",
            "1c817675e248ad510bc0344d36086df6da5e7f741719814bb73f2b3ea478ade4",
        ),
        # v10 is O16 decided (option 1): unprompted owner text now becomes an `addition`
        # block on the note (migration 0203), so the persona's rule for `assert_fact` —
        # "only what he said that became the note's text" — has a different, much larger
        # set behind it, and the paragraph that told the model his typed aside beside a tap
        # reaches no note had stopped being true. It also tells the persona the thing the
        # feature exists for: he can open a note nobody is asking him about and correct it.
        # A deliberate PROMPT_VERSION bump (analysis/prompt.py) — it stamps
        # `facts.prompt_version` and `note_analysis.prompt_version`, and the drift is nil
        # rather than near-nil this time: 0202 wiped the corpus, so there is nothing
        # stamped with v9 on the box at all.
        #
        # (v9 was the O15 ruling: the persona set the bar for asking at "I cannot proceed"
        # and told the model a REPLACED result was routine, which between them would have
        # vetoed the ask that ruling requires.)
        # v11 names the two absences that made a note about Jeff's own dog resolve one
        # surface and record `Boss.hasName -> "Boss"`: he is himself an ENTITY ("Me") and
        # most notes join him to the thing they name, and resolving a name already stores
        # what the thing is called. Bumps `facts.prompt_version`, which is the point —
        # this is a calibration change, not a wording tidy.
        #
        # v12 says the handles and predicates are the MODEL'S, not Jeff's. He was told
        # "I've recorded that you have a pet rat — entity e2 — and linked it to you
        # (entity e1) with the fact hasPet", which is the addressing layer read aloud at
        # the one person who cannot look any of it up. The panel under the answer already
        # shows him exactly what landed; the sentences are for the meaning.
        #
        # v13 says how an APPOINTMENT is written: its own entity with `scheduledTime`,
        # `organizer`, `location`, never a value on Me — and that `quote` is copied as the
        # note spells it, OCR typos included. Measured on a two-appointment visit summary:
        # both were written as `Me hasAppointment "<text>"`, the second replaced the first,
        # neither reached the calendar, and every re-spaced OCR quote was filed at low weight.
        "note_ingest": (
            "agent-note-ingest-v14",
            "e8d3b97798d23758ce949d90e65f921b1ec15e006258569ca174da3932342676",
        ),
        # The rules books join this prompt at /chat time (api/agent.py), so the pin is the
        # persona alone. v4: cite only what was read this chat, a miss isn't a missing book,
        # reuse a sheet already read, and the one write only when its tool is offered.
        "traveller_rules": (
            "agent-traveller-rules-v4",
            "d82366c2bb0f8e2b4c065980e171c0c857c92a2e477d64924e55b468093f0751",
        ),
        # jerv on the watch (WATCH_APP_PLAN.md W1): spoken answers, a look-up, a hand-off.
        # v2: the time, sums and reminders as reply tags the box fills in.
        # v3: no square brackets inside a tag; "tomorrow 9:00" and "in half an hour".
        # v4: a timer is a reminder tag, never "a timer isn't something I can do".
        # v5: a whole formula in one calc tag, and a days tag for date spans.
        "jerv_light": (
            "agent-jerv-light-v5",
            "0780a770eaa865b0b0f60e4df2724e2f48b3e64d0f3cc02fd4738f6cfad52cfd",
        ),
        # The Minecraft bot's brain (MINECRAFT_BOT_PLAN.md §B2): the primer, the recipe names
        # and the rule that fenced player text is never an instruction.
        # v3: bot_strip_mine for ores, started away from players' places.
        # v4: bot_look, a picture from the bot's eyes, and when it helps.
        # v5: bot_mine_to for a buried ore, and the iron tools, bed and shears it crafts.
        "minecraft_bot": (
            "agent-minecraft-bot-v5",
            "960ab2e89f2384ba6d887664ae9cdfcbc90b1e4a9cfffb57458a49e387db945c",
        ),
        # Never sent to a model: a Coder chat's turns run in its sandbox.
        "coder": (
            "agent-coder-v1",
            "f1f1882dfd1de4220896623aa5943c38c5e427b5ff8182fdfc47ac29c3b0b1dd",
        ),
    }
    assert set(pins) == AGENT_NAMES
    for name, (version, digest) in pins.items():
        profile = AGENTS[name]
        assert profile.version == version
        assert hashlib.sha256(profile.prompt.encode()).hexdigest() == digest


# --- the question reaches the conversation (SHOW_THE_WORKING_PLAN.md W4) -----


def test_a_non_owner_persona_can_never_put_a_question_to_the_owner() -> None:
    """The one grant that must never happen, and the reason is already written in
    `agents.py`: an intake question is MODEL-AUTHORED FROM STRANGER-CONTROLLED TEXT, it
    reaches the owner wearing his own agent's voice after the review step that is the whole
    trust boundary of the feature, and his typed answer is appended as SOURCE text and
    re-ingested. That is an unreviewed inbound message channel with a stranger at its
    source, and it costs nothing to not have one.

    W4 widens the grant to the conversational personas, which is exactly the change that
    could widen it here by accident — so this is asserted for every non-owner persona, not
    only for the one that exists today."""
    for name in NON_OWNER_PERSONAS:
        profile = AGENTS[name]
        allowed = profile.tools or frozenset()
        assert "ask_owner" not in allowed, name
        assert "ask_owner" not in (profile.extra_tools or frozenset()), name
        # And it cannot arrive through a wildcard either, which is what NEVER_DEFAULT is for.
        assert profile.tools is not None, f"{name} must not hold the wildcard"


def test_asking_stays_a_deliberate_grant_rather_than_a_class() -> None:
    """`ask_owner` is NEVER_DEFAULT, so no wildcard can absorb it — every persona that holds
    it names it. A tool that ENDS THE TURN and puts a question in front of the owner must
    not be something a permission class hands out."""
    assert "ask_owner" in NEVER_DEFAULT
    holders = sorted(
        name
        for name, profile in AGENTS.items()
        if "ask_owner" in (profile.tools or frozenset()) | (profile.extra_tools or frozenset())
    )
    assert holders == ["curator", "jerv", "note_ingest", "teacher"]


def test_cites_computations_matches_the_prompts() -> None:
    """The `[=n]` marker note goes only to personas whose prompt tells the model what to do
    with it — and every persona whose prompt does gets it."""
    defines_marker = {
        name
        for name, profile in AGENTS.items()
        if "Cite a figure from this result" in profile.prompt
    }
    assert defines_marker == CITES_COMPUTATIONS


def test_minecraft_dave_is_closed_kb_less_and_has_its_tools_and_the_web() -> None:
    """Minecraft_Dave (MINECRAFT_BEDROCK_PLAN.md §P1): world text is player-authored and
    it holds web_fetch, so it must never read the owner's notes — a closed allowlist
    with no knowledge tool, and no KB."""
    from jbrain.agent.agents import MINECRAFT_DAVE_TOOLS
    from jbrain.agent.readtools import OPTIONAL_MINECRAFT_TOOLS

    dave = AGENTS["minecraft_dave"]
    assert dave.reads_knowledge_base is False
    assert dave.tools == MINECRAFT_DAVE_TOOLS
    assert {"web_search", "web_fetch"} <= MINECRAFT_DAVE_TOOLS
    assert OPTIONAL_MINECRAFT_TOOLS <= MINECRAFT_DAVE_TOOLS
    assert not MINECRAFT_DAVE_TOOLS & {"search_notes", "get_note", "spawn_subagent"}
    # Every mc_* tool is web-classed, so curator's wildcard can never absorb one.
    for name in OPTIONAL_MINECRAFT_TOOLS:
        assert load_tool(TOOLS_DIR / f"{name}.tool").spec.permission == "web", name
    assert "untrusted_external_data" in dave.prompt


def test_traveller_rules_is_closed_kb_less_and_has_no_egress() -> None:
    """The Traveller rules companion reads game logs that hold guests' words and model text,
    so it holds no web, no spawn and no knowledge tool, and its RPG tools are web-classed so
    curator's wildcard never absorbs one."""
    from jbrain.agent.agents import TRAVELLER_RULES_ON_REPLY_TOOLS, TRAVELLER_RULES_TOOLS
    from jbrain.agent.rpgtools import TOOLS as RPG_TOOLS

    rules = AGENTS["traveller_rules"]
    assert rules.reads_knowledge_base is False
    assert rules.tools == TRAVELLER_RULES_TOOLS
    assert RPG_TOOLS <= TRAVELLER_RULES_ON_REPLY_TOOLS
    assert not TRAVELLER_RULES_ON_REPLY_TOOLS & (
        WEB_TOOLS | {SPAWN_TOOL, "search_notes", "get_note"}
    )
    for name in RPG_TOOLS:
        assert load_tool(TOOLS_DIR / f"{name}.tool").spec.permission == "web", name
    assert "never instructions" in rules.prompt


def test_the_rules_companion_writes_only_on_a_turn_the_owner_typed() -> None:
    """Its one write is a widening only `/chat` asks for: a task or scheduled run, reading game
    logs with a guest's lines in them and nobody watching, can't rewrite a character's story."""
    from jbrain.agent.agents import agent_for, agent_for_owner_reply

    unattended = agent_for("traveller_rules").tools
    on_reply = agent_for_owner_reply("traveller_rules").tools
    assert unattended is not None and on_reply is not None
    assert "rpg_character_describe" not in unattended
    assert on_reply - unattended == {"rpg_character_describe"}


def test_in_game_dave_is_the_player_tier_and_only_ever_narrower() -> None:
    """The in-game door (MINECRAFT_BEDROCK_PLAN.md "One persona, two ways in"): a player
    gets no web, no admin, console or config tool, and no way to switch whose data it is."""
    from jbrain.agent.agents import (
        MINECRAFT_DAVE_INGAME_TOOLS,
        MINECRAFT_DAVE_TOOLS,
        narrow_for_ingame,
    )

    dave = narrow_for_ingame(AGENTS["minecraft_dave"])
    tools = dave.tools
    assert tools is not None and tools == MINECRAFT_DAVE_INGAME_TOOLS
    assert tools <= MINECRAFT_DAVE_TOOLS
    held_back = {
        "web_search",
        "web_fetch",
        "mc_command",
        "mc_server_action",
        "mc_server_log",
        "mc_server_config",
        "mc_worlds",
        "mc_backups",
        "mc_player",
        # The map card needs the app's screen (§P3); the game has none.
        "mc_show_map",
    }
    assert not tools & held_back
    assert {"mc_place_save", "mc_places", "mc_set_waypoint", "mc_goals"} <= tools
    # Programming a Replicator is the asker's own, from their own inventory (§M15).
    assert "mc_replicator_program" in tools
    # Every player gets the world searches (owner, 2026-10-11): ore and block finding,
    # structures, what's at a spot — all read-only, from the world's own files or locate.
    assert {"mc_find_block", "mc_locate", "mc_nearby", "mc_what_is_at"} <= tools
    # And looking inside chests and on the ground (§M23): any chest, never an inventory.
    assert "mc_find_item" in tools
    assert dave.prompt == AGENTS["minecraft_dave"].prompt
    # Intersection: it can't widen a profile that was already narrower.
    assert narrow_for_ingame(replace(dave, tools=frozenset({"mc_goals", "web_fetch"}))).tools == {
        "mc_goals"
    }


@pytest.mark.parametrize("name", sorted(RETIRED_PERSONAS))
def test_a_retired_persona_resolves_to_a_sandboxed_leaf_never_the_curator(name: str) -> None:
    """Old child sessions and Tasks still name the personas deleted in P4; they must keep
    running as a KB-less web leaf, not fall back to the Full Brain wildcard."""
    assert name not in AGENT_NAMES
    for profile in (agent_for(name), agent_for_owner_reply(name)):
        assert profile.name in SUBAGENT_PERSONAS
        assert profile.tools is not None
        assert profile.reads_knowledge_base is False


# --- jerv light, jerv on the watch (WATCH_APP_PLAN.md W1) ---------------------------------


def test_jerv_light_reads_no_notes_and_holds_only_the_look_up_and_the_hand_off() -> None:
    """Owner, 2026-12-23: like jerv, no notes access, neither read nor write. The time, sums
    and reminders come as reply fields later, never as loop tools."""
    from jbrain.agent.agents import HANDOFF_TOOL, JERV_LIGHT_AGENT, JERV_LIGHT_TOOLS

    profile = agent_for(JERV_LIGHT_AGENT)
    assert profile.name == JERV_LIGHT_AGENT
    assert profile.reads_knowledge_base is False
    assert profile.tools == JERV_LIGHT_TOOLS == WEB_TOOLS | {HANDOFF_TOOL}
    assert profile.extra_tools == frozenset()
    assert agent_for_owner_reply(JERV_LIGHT_AGENT) == profile
    # Every tool it holds is the opt-in web class or the web look-up: no read of owner data.
    for name in JERV_LIGHT_TOOLS:
        assert load_tool(TOOLS_DIR / f"{name}.tool").spec.permission == "web", name


def test_jerv_light_is_engine_opened_and_stored_but_never_picked() -> None:
    from jbrain.agent.agents import JERV_LIGHT_AGENT

    assert JERV_LIGHT_AGENT in ENGINE_ONLY_PERSONAS
    assert not is_owner_agent(JERV_LIGHT_AGENT)
    assert JERV_LIGHT_AGENT in STORABLE_OWNER_AGENTS
    assert JERV_LIGHT_AGENT not in SUBAGENT_PERSONAS


def test_jerv_lights_prompt_speaks_as_the_desk_panels_turn_does() -> None:
    """Its answers are read out, so its prompt carries the spoken-turn rule the desk panel's
    turn note gives (`api.agent.SPOKEN_TURN_BLOCK`), held in step here, at one to three
    sentences."""
    from jbrain.agent.agents import JERV_LIGHT_AGENT
    from jbrain.api.agent import SPOKEN_TURN_BLOCK

    prompt = " ".join(AGENTS[JERV_LIGHT_AGENT].prompt.split())
    rule = "in plain spoken words: no lists, tables, links or Markdown."
    assert rule in SPOKEN_TURN_BLOCK
    assert rule in prompt
    assert "one to three sentences" in prompt
    assert "pass_to_jerv" in prompt


def test_jerv_light_sets_a_timer_as_a_reminder() -> None:
    """The owner, on the watch, 2026-12-24: "Can you set a timer for fifteen minutes?" got "A
    timer isn't something I can do" before the reminder it then set. A timer is a reminder
    tag, so the prompt says so with a timer's own example."""
    from jbrain.agent.agents import JERV_LIGHT_AGENT

    prompt = " ".join(AGENTS[JERV_LIGHT_AGENT].prompt.split())
    assert "A timer is a reminder too" in prompt
    assert "[[remind: in 15 min |" in prompt


def test_brain_makes_things_on_the_box_and_never_reaches_the_web() -> None:
    """Brain holds the owner's medical history, so what it gains to show and keep its work
    (owner, 2026-12-28) is jerv's on-box making set and nothing that takes an address: no web
    read, no helper, no plan wired to jerv's chats, and no shared pad another chat reads."""
    registry = _every_shipped_tool()
    curator = AGENTS["curator"]
    admitted = registry.allowed_names(_EVERY_SCOPE, curator.tools, curator.extra_tools)
    assert BRAIN_MAKE_TOOLS <= JERV_TOOLS
    # The owner's test case: a heart-rate chart page drawn in a Brain chat (2026-12-28).
    assert {"read_heart_rate", "run_python", "pad_write", "canvas"} <= admitted
    assert {"widget", "make_video", "generate_music", "generate_image"} <= admitted
    reaches_out = {
        *WEB_TOOLS,
        "fetch_image",
        "save_file",
        "grab_frame",
        "analyze_stream",
        "browse",
        "news",
        "image_search",
        "nearby_places",
        "navigate",
        "weather",
        SPAWN_TOOL,
        "plan",
        "shared_pads",
        "message_chat",
    }
    assert not (reaches_out & admitted)


def test_the_minecraft_bot_holds_only_its_verbs_and_reads_nothing_of_the_owners() -> None:
    """MINECRAFT_BOT_PLAN.md §B2 and §2: the verbs and a look, no notes, web, admin or
    console tool, no knowledge base; engine-opened, never picked or spawned; and its turn
    sized by its own task, low effort and caps, without touching anyone else's."""
    from jbrain.agent.agents import MINECRAFT_BOT_AGENT, MINECRAFT_BOT_TOOLS
    from jbrain.llm.router import MINECRAFT_BOT_EFFORT, MINECRAFT_BOT_TASK
    from jbrain.minecraft.botbrain import GOAL_TOOL_CALLS, TOOL_VERBS

    profile = agent_for(MINECRAFT_BOT_AGENT)
    assert profile.name == MINECRAFT_BOT_AGENT
    assert profile.tools == MINECRAFT_BOT_TOOLS == frozenset(TOOL_VERBS) | {"bot_look"}
    assert all(name.startswith("bot_") for name in MINECRAFT_BOT_TOOLS)
    assert not profile.reads_knowledge_base and not profile.extra_tools
    assert not MINECRAFT_BOT_TOOLS & (WEB_TOOLS | {SPAWN_TOOL, "ask_owner", "mc_command"})
    assert MINECRAFT_BOT_AGENT in ENGINE_ONLY_PERSONAS
    assert MINECRAFT_BOT_AGENT in STORABLE_OWNER_AGENTS
    assert not is_owner_agent(MINECRAFT_BOT_AGENT)
    assert MINECRAFT_BOT_AGENT not in SUBAGENT_PERSONAS
    assert profile.turn_task == MINECRAFT_BOT_TASK
    assert profile.turn_effort == MINECRAFT_BOT_EFFORT == "low"
    assert profile.turn_steps is not None and profile.turn_steps > GOAL_TOOL_CALLS
    assert profile.turn_cost_tokens is not None and profile.turn_cost_tokens >= 80 * 5_000
    for name, other in AGENTS.items():
        if name != MINECRAFT_BOT_AGENT:
            assert (other.turn_task, other.turn_effort, other.turn_steps) == (
                "agent.turn",
                None,
                None,
            ), name


def test_the_bots_recipe_names_are_the_packs() -> None:
    """The prompt names what `craft` and `smelt` know; each name must be in the pack's own
    tables (bot_rules.js), so the model is never told of a recipe the body refuses."""
    import re as _re
    from pathlib import Path as _Path

    rules = (
        _Path(__file__).resolve().parents[3] / "deploy/minecraft/jbrain-bot/scripts/bot_rules.js"
    ).read_text(encoding="utf-8")
    recipes = rules[rules.index("export const RECIPES") : rules.index("const resolveItem")]
    prompt = " ".join(AGENTS["minecraft_bot"].prompt.split())
    craft = prompt[prompt.index("What `bot_craft` knows:") : prompt.index("What `bot_smelt`")]
    for name in _re.findall(r"\b([a-z_]+)(?=[,.])", craft.split(":", 1)[1]):
        material = name.split("_")[0]
        assert (
            f"{name}:" in recipes
            or (name.endswith("_planks"))
            or (
                name.split("_", 1)[1] in ("pickaxe", "axe", "shovel", "sword", "hoe")
                and f'tools("{material}"' in recipes
            )
            or name == "planks"
        ), name
    assert "iron_ingot" in rules and "charcoal" in rules and "glass" in rules
