"""What a chat share would publish (security plan S4): the reasons come from the stored turns,
so a chat re-scoped mid-way, or one that read mail or memory, still warns."""

from __future__ import annotations

from pathlib import Path

from jbrain.agent import chat_shares
from jbrain.agent.chat_shares import DOMAIN_TAGGED_TOOLS, SENSITIVE_TOOLS, sensitivity_reasons
from jbrain.agent.reflexion import SENSITIVE_SCOPES
from jbrain.agent.toolfile import load_tool

_TOOLS_DIR = Path(chat_shares.__file__).parent / "tools"


def _step(name: str, **extra: object) -> dict[str, object]:
    return {"id": "t1", "name": name, "ok": True, "sources": [], **extra}


def test_harmless_chat_has_no_reasons() -> None:
    web = _step(
        "web_search",
        args={"query": "spacex"},
        web_sources=[{"url": "https://cnbc.com", "title": "CNBC"}],
    )
    search = _step(
        "search", sources=[{"note_id": "n1", "domain": "general", "snippet": "groceries"}]
    )
    assert sensitivity_reasons(["general"], [[web], [search], []]) == []


def test_firewalled_source_in_a_turn_counts_after_a_rescope() -> None:
    # The session now reads only `general`, but an earlier turn quoted a health note.
    read = _step("search", sources=[{"note_id": "n1", "domain": "health", "snippet": "A1c 6.1"}])
    assert sensitivity_reasons(["general"], [[read]]) == ["health"]


def test_current_firewalled_scope_still_counts() -> None:
    # Later turns show on a live link, so a chat that CAN read finance warns before it has.
    assert sensitivity_reasons(["general", "finance"], []) == ["finance"]


def test_mail_and_memory_tools_count() -> None:
    turns = [[_step("gmail_read", summary="From: bank")], [_step("memory_read")]]
    assert sensitivity_reasons(["general"], turns) == ["mail", "memory"]


def test_sourceless_firewalled_readers_count() -> None:
    assert sensitivity_reasons([], [[_step("read_labs")], [_step("where_was_i")]]) == [
        "health",
        "location",
    ]


def test_memory_and_prefs_tools_count() -> None:
    for name in ("remember", "prefs_read", "prefs_write"):
        assert sensitivity_reasons([], [[_step(name)]]) == ["memory"], name
    assert sensitivity_reasons([], [[_step("archivist_memory_write")]]) == ["mail"]


def test_domain_tagged_readers_count_only_firewalled_rows() -> None:
    """Appointments and lists name each row's domain only in their result text: a health
    appointment read before a re-scope warns, a grocery list does not."""
    appts = _step(
        "read_appointments",
        summary="- Cardiology — Tue 12:45 [health] id=a1\n- Haircut — Wed [general] id=a2",
    )
    assert sensitivity_reasons(["general"], [[appts]]) == ["health"]
    one = _step("read_appointment", summary="Tax prep [finance]\nwhen: Fri")
    assert sensitivity_reasons(["general"], [[one]]) == ["finance"]
    groceries = _step("read_list", summary="Groceries [general]\n[ ] milk id=i1")
    assert sensitivity_reasons(["general"], [[groceries]]) == []
    lists = _step("read_lists", summary="- Meds [health] (1/2 open) id=l1")
    assert sensitivity_reasons(["general"], [[lists]]) == ["health"]
    # An interrupted read carries no rows.
    assert sensitivity_reasons([], [[_step("read_lists")]]) == []


def test_list_made_in_health_then_rescoped_counts() -> None:
    """The reviewer's case: a health-scoped chat makes a Meds list and adds a drug, then the
    chat is re-scoped to `general`. The writers' `[health]` tags still warn."""
    made = _step("create_list", summary="Created list 'Meds' [health] id=L1.")
    added = _step("add_list_item", summary="Added 'metformin 500mg' [health] id=i1.")
    assert sensitivity_reasons(["general"], [[made, added]]) == ["health"]
    assert sensitivity_reasons(["general"], [[added]]) == ["health"]
    checked = _step("check_list_item", summary="Checked off 'metformin 500mg' [health].")
    assert sensitivity_reasons(["general"], [[checked]]) == ["health"]
    groceries = _step("add_list_item", summary="Added 'milk' [general] id=i2.")
    assert sensitivity_reasons(["general"], [[groceries]]) == []


def test_staged_writes_count_by_their_tag() -> None:
    appt = _step(
        "manage_appointment",
        args={"action": "create", "title": "cardiology", "when": "Tue"},
        summary="Staged a request to add this appointment [health] for your approval.",
    )
    assert sensitivity_reasons(["general"], [[appt]]) == ["health"]
    fix = _step("propose_correction", summary="Staged a correction [finance] for your approval.")
    assert sensitivity_reasons(["general"], [[fix]]) == ["finance"]
    link = _step("make_intake_link", summary="Staged an intake link [general] for your approval.")
    assert sensitivity_reasons(["general"], [[link]]) == []


def test_measurement_chart_counts_whatever_its_view_says() -> None:
    # A finance or mixed chart is tagged `general` with no sources.
    chart = _step("chart_measurements", view={"kind": "chart", "domain": "general"})
    assert sensitivity_reasons(["general"], [[chart]]) == ["measurements"]


def test_nested_and_malformed_shapes() -> None:
    nested = _step("spawn_subagent", view={"items": [{"domain": "location"}]})
    assert sensitivity_reasons([], [[nested], None, "junk", {"x": 1}]) == ["location"]
    # A bare `name` with no step shape (a view row, an entity label) is not a tool call.
    assert sensitivity_reasons([], [[_step("search", view={"name": "gmail_read"})]]) == []


def test_every_firewalled_tool_is_listed() -> None:
    """A `.tool` that declares a firewalled domain must be in the map, so a new location tool
    can't publish its reads without the warning."""
    missing = []
    for path in sorted(_TOOLS_DIR.glob("*.tool")):
        spec = load_tool(path).spec
        if set(spec.domains) & SENSITIVE_SCOPES and spec.name not in SENSITIVE_TOOLS:
            missing.append(spec.name)
    assert missing == []


# Readers and writers that need no entry: their steps carry domain-tagged note sources,
# entity refs or fact writes, a required `domain` argument, or nothing private (the agent's
# own state, a Minecraft player's, the radio, the published rules book, a wiki rebuild, a
# session title). A new reader, or any tool whose `.tool` says `permission: mutate|sensitive`
# or `mutating: true`, must be classified here or in `chat_shares`, so one can't publish
# private rows unnoticed.
_UNTAGGED_OK = frozenset(
    {
        "read_note",
        "read_entity",
        "read_wiki",
        "read_artifact",
        "read_plan",
        "close_reading",
        "mc_log_read",
        "mc_memory_add",
        "mc_memory_read",
        "mc_memory_remove",
        "mc_memory_replace",
        "scratch_read",
        "sdr_read",
        "traveller_rules_read",
        # The chat's own video, made from what the chat itself was given: nothing past it.
        "read_video",
        "video_status",
        # The chat's own pad: text the agent wrote in this chat, nothing past it.
        "pad_read",
        # A PDF uploaded to this chat, read as `ocr` reads it: the file is the chat's own.
        "read_pdf",
        # Writers: facts/entities carry their domain, or `domain` is a required argument.
        "assert_fact",
        "correct_fact",
        "resolve_entity",
        "merge_entities",
        "propose_merge",
        "file_correction",
        "add_source_exclusion",
        # Nothing private on the step.
        "ask_owner",
        "request_rebuild",
        "remove_list_item",
        # A label on the chat's own artifact: nothing past the chat itself.
        "name_artifact",
        # The owner's statistics, `general` since FOOD_TRACKER_PLAN F5 ("fully accessible by
        # jerv"): no firewalled domain on the step. No `domains:` line either, which would
        # hide them from a scope-less turn (toolregistry._visible).
        "read_food_log",
        "read_weight",
        "read_sleep",
        "read_heart_rate",
        # A meal proposed into `general` (F6): nothing firewalled on the step.
        "log_food",
        # Public food tables (F8a): no domain at all.
        "lookup_food",
        # Trading-card stacks, `general` (CARD_VALUES_PLAN.md W3): prices and card names.
        "card_values",
    }
)


def _needs_classifying(path: Path) -> bool:
    spec = load_tool(path).spec
    name = spec.name
    if name.startswith("gmail_"):
        return False
    reader = (
        name.startswith("read_")
        or name.endswith("_read")
        or any(word in name for word in ("memory", "prefs", "recall", "remember"))
    )
    return reader or spec.permission in ("mutate", "sensitive") or spec.mutating


def test_every_reader_and_writer_tool_is_classified() -> None:
    unclassified = [
        load_tool(path).spec.name
        for path in sorted(_TOOLS_DIR.glob("*.tool"))
        if _needs_classifying(path)
        and load_tool(path).spec.name not in SENSITIVE_TOOLS
        and load_tool(path).spec.name not in DOMAIN_TAGGED_TOOLS
        and load_tool(path).spec.name not in _UNTAGGED_OK
    ]
    assert unclassified == []


def test_shared_pads_count_but_the_chats_own_pads_do_not() -> None:
    shared = _step("pad_read", args={"name": "shared:House projects"})
    own = _step("pad_write", args={"name": "groceries", "content": "shared: milk"})
    assert sensitivity_reasons([], [[shared]]) == ["shared pads"]
    assert sensitivity_reasons([], [[own]]) == []
    assert sensitivity_reasons([], [[_step("shared_pads", args={"action": "list"})]]) == [
        "shared pads"
    ]


def test_a_shared_chat_carries_no_meal_log_food_counted() -> None:
    from jbrain.api.chat_share import _withheld
    from jbrain.api.sessions import TurnOut

    card = {"view": "meal_card", "data": {"items": [{"name": "secret eggs"}]}}
    logged = _step("log_food", args={"text": "secret toast"}, view=card)
    stray = _step("other_tool", args={"q": "kept"}, view=card)
    plain = _step("web_search", args={"query": "kept"})
    turn = TurnOut(role="assistant", content="x", tools=[logged, stray, plain])
    out = _withheld(turn)
    assert "secret" not in out.model_dump_json()
    assert out.tools[0]["view"] is None and out.tools[0]["args"] == {}
    assert out.tools[1]["view"] is None
    assert out.tools[2] == plain
