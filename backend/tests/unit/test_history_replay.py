"""jerv's history rebuilt from the transcript (docs/plans/TOOL_RESULT_REPLAY_PLAN.md R1):
rounds in order, stubs before the boundary, the stepped boundary, byte-identical renders."""

import dataclasses

from jbrain.agent import history_replay as hr
from jbrain.agent.attachments import AttachmentInfo
from jbrain.agent.transcript_store import TurnRecord
from jbrain.llm import AssistantMessage, LlmImage, LlmVideo, ToolResultMessage, UserMessage


def _step(i: str, name: str = "grab_frame", *, offset: int = 0, summary: str = "", ok=True):  # type: ignore[no-untyped-def]
    return {
        "id": i,
        "name": name,
        "args": {"seek": i},
        "ok": ok,
        "summary": summary or f"result {i}",
        "text_offset": offset,
    }


def _turns(*assistant_tools: list[dict], content: str = "answer") -> list[TurnRecord]:
    out: list[TurnRecord] = []
    seq = 1
    for tools in assistant_tools:
        out.append(TurnRecord(role="user", content=f"q{seq}", seq=seq))
        out.append(TurnRecord(role="assistant", content=content, tools=tools, seq=seq + 1))
        seq += 2
    return out


def test_rounds_replay_in_the_order_they_ran() -> None:
    content = "Let me look. Now closer. Here it is."
    tools = [
        _step("a", offset=12),
        _step("b", offset=12),
        _step("c", offset=24),
    ]
    (user, assistant) = hr.build(_turns(tools, content=content), floor=0)
    assert user.messages == (UserMessage(text="q1"),)
    m = assistant.messages
    assert isinstance(m[0], AssistantMessage) and m[0].text == "Let me look."
    assert [c.id for c in m[0].tool_calls] == ["a", "b"]
    assert m[0].tool_calls[0].arguments == {"seek": "a"}
    assert isinstance(m[1], ToolResultMessage)
    assert [r.content for r in m[1].results] == ["result a", "result b"]
    assert isinstance(m[2], AssistantMessage) and m[2].text == " Now closer."
    assert [r.content for r in m[3].results] == ["result c"]  # type: ignore[union-attr]
    assert m[4] == AssistantMessage(text=" Here it is.")
    assert assistant.text == content


def test_a_stretchs_paragraph_break_is_not_replayed_as_the_models_text() -> None:
    """The stream opens each stretch after a tool round on a new paragraph (`loop._ProseBreaks`);
    the model wrote "Now closer.", and the next round was sent that, so the replay must be too."""
    content = "Let me look.\n\nNow closer.\n\nHere it is."
    tools = [_step("a", offset=12), _step("b", offset=25)]
    (_, assistant) = hr.build(_turns(tools, content=content), floor=0)
    m = assistant.messages
    assert [x.text for x in m if isinstance(x, AssistantMessage)] == [
        "Let me look.",
        "Now closer.",
        "Here it is.",
    ]
    # A round the model opened with a space or a newline keeps it: only the break comes off.
    content = "Look.\n\n Closer.\n\n\nDone."
    tools = [_step("a", offset=5), _step("b", offset=15)]
    (_, assistant) = hr.build(_turns(tools, content=content), floor=0)
    texts = [x.text for x in assistant.messages if isinstance(x, AssistantMessage)]
    assert texts == ["Look.", " Closer.", "\nDone."]


def test_a_turn_without_tools_is_its_prose() -> None:
    (_, assistant) = hr.build(_turns([]), floor=0)
    assert assistant.messages == (AssistantMessage(text="answer"),)


def test_a_failed_call_replays_as_an_error() -> None:
    (_, assistant) = hr.build(_turns([_step("a", ok=False, summary="boom")]), floor=0)
    result = assistant.messages[1].results[0]  # type: ignore[union-attr]
    assert result.is_error and result.content == "boom"


def test_a_shown_failed_call_replays_as_the_plain_result_it_was() -> None:
    # `ToolOutput.failed`: failed on the owner's row, a plain result to the model live, so
    # its replay must match what the model read or the cached prefix breaks there.
    step = {**_step("a", ok=False, summary="429"), "failed": True}
    (_, assistant) = hr.build(_turns([step]), floor=0)
    result = assistant.messages[1].results[0]  # type: ignore[union-attr]
    assert not result.is_error and result.content == "429"


def test_turns_before_the_floor_keep_their_calls_but_replay_stubs() -> None:
    turns = _turns([_step("old")], [_step("new")])
    entries = hr.build(turns, floor=4)
    old, new = entries[1].messages, entries[3].messages
    assert old[0].tool_calls[0].id == "old"  # type: ignore[union-attr]
    assert old[1].results[0].content == hr.STUB  # type: ignore[union-attr]
    assert new[1].results[0].content == "result new"  # type: ignore[union-attr]


def test_one_huge_result_is_cut() -> None:
    (_, assistant) = hr.build(_turns([_step("a", summary="x" * 40_000)]), floor=0)
    text = assistant.messages[1].results[0].content  # type: ignore[union-attr]
    assert text.startswith("x" * hr.MAX_RESULT_CHARS)
    assert "cut at 16,000 characters" in text and len(text) < hr.MAX_RESULT_CHARS + 100


def test_the_floor_stays_put_under_the_budget() -> None:
    turns = _turns([_step("a", summary="x" * 1000)], [_step("b", summary="x" * 1000)])
    assert hr.advance_floor(turns, 0) == 0


def test_over_the_budget_the_floor_moves_by_whole_turns_to_the_low_water_mark() -> None:
    # Twenty turns of 16k chars = 320k chars, over the 256k budget; the move trims to <= 192k.
    turns = _turns(*[[_step(str(i), summary="x" * 16_000)] for i in range(20)])
    floor = hr.advance_floor(turns, 0)
    kept = [t for t in turns if t.role == "assistant" and t.seq >= floor]
    assert len(kept) * 16_000 <= hr.REPLAY_LOW_WATER_TOKENS * hr.CHARS_PER_TOKEN
    assert len(kept) == 12 and floor == kept[0].seq - 1  # the next turn's user message
    # Stepped: one more turn does not move it again — the boundary holds for ~16k tokens.
    more = [
        *turns,
        TurnRecord(role="user", content="q", seq=41),
        TurnRecord(role="assistant", content="a", tools=[_step("x", summary="x" * 16_000)], seq=42),
    ]
    assert hr.advance_floor(more, floor) == floor


def test_the_floor_never_moves_backward_or_past_the_newest_turn() -> None:
    turns = _turns([_step("a", summary="x" * 16_000)] * 1)
    assert hr.advance_floor(turns, 99) == 99
    # A single turn over the whole budget is still the newest: it is never stubbed.
    huge = _turns([_step(str(i), summary="x" * 16_000) for i in range(30)])
    assert hr.advance_floor(huge, 0) == 0


def test_never_replayed_tools_are_always_stubbed(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(hr, "NEVER_REPLAYED", frozenset({"secret_tool"}))
    (_, assistant) = hr.build(_turns([_step("a", name="secret_tool")]), floor=0)
    assert assistant.messages[1].results[0].content == hr.STUB  # type: ignore[union-attr]


def test_a_user_turn_with_media_is_spelled_as_the_client_decorates_it() -> None:
    video = AttachmentInfo("v1", "clip.mp4", "video/mp4", 1, "s", "general")
    doc = AttachmentInfo("d1", "a.pdf", "application/pdf", 1, "s", "general")
    turn = TurnRecord(role="user", content="what?", attachments=[video, doc], seq=1)
    (entry,) = hr.build([turn], floor=0)
    assert entry.text == (
        "what?\n\n[Images the owner attached this turn — source_attachment_id=v1 (clip.mp4)]"
    )


def test_a_shelved_file_is_never_spelled_as_media_the_owner_attached() -> None:
    # It was never in the conversation: decorating it would tell the model to look at it.
    shelved = AttachmentInfo("v1", "beach.mp4", "video/mp4", 1, "s", "general", shelved=True)
    turn = TurnRecord(role="user", content="cast it", attachments=[shelved], seq=1)
    (entry,) = hr.build([turn], floor=0)
    # Its key stays in view in later turns, in a form nothing carries as media.
    assert entry.text == "cast it\n\n[Added to Artifacts, not sent — att:v1 (beach.mp4)]"
    image = AttachmentInfo("i1", "a.png", "image/png", 1, "s", "general")
    turn = TurnRecord(role="user", content="and this", attachments=[image, shelved], seq=1)
    (entry,) = hr.build([turn], floor=0)
    assert entry.text == (
        "and this\n\n[Images the owner attached this turn — source_attachment_id=i1 (a.png)]"
        "\n\n[Added to Artifacts, not sent — att:v1 (beach.mp4)]"
    )


def test_the_render_is_identical_turn_over_turn() -> None:
    turns = _turns([_step("a"), _step("b", offset=3)], [_step("c")], content="abc def")
    assert hr.build(turns, 0) == hr.build(list(turns), 0)


# ---- the exact replay: a turn as the model was sent it (docs/reference/PROMPT_CACHE.md)


def _round(text: str, reasoning: str, *calls: tuple[str, str]) -> dict:
    return {
        "text": text,
        "reasoning": reasoning,
        "model": "flash",
        "calls": [{"id": i, "name": "grab_frame", "arguments": args} for i, args in calls],
    }


def _wired(*, final: bool = True, own: dict | None = None) -> list[TurnRecord]:
    wire: dict = {
        "v": 1,
        "rounds": [
            _round("", "first", ("a", '{"seek": 9, "at": 1}')),
            _round("", "second", ("b", "{}")),
            _round("Closer. ", "third", ("c", '{"seek": 3}')),
        ],
        "suffixes": {"c": "\n[=1]"},
        "input": own or {"head": [], "tail": ["[now: 21:04]", "what numbers?"]},
    }
    if final:
        wire["final"] = {"text": "It is 4.", "reasoning": "settled", "model": "flash"}
    steps = [_step("a"), _step("b"), _step("c", offset=8)]
    return [
        TurnRecord(role="user", content="what numbers?", seq=1),
        TurnRecord(role="assistant", content="Closer. It is 4.", tools=steps, seq=2, wire=wire),
    ]


def test_an_exact_replay_is_the_turn_as_sent() -> None:
    user, assistant = hr.build(_wired(), 0, exact=True)
    # The turn's own blocks and message, after the anchor point (`tail`), not the bare text.
    assert user.messages == () and user.text == "what numbers?"
    assert user.tail == (UserMessage(text="[now: 21:04]"), UserMessage(text="what numbers?"))
    m = assistant.messages
    # Each round on its own, with its own thinking — even two with no prose between them.
    assert [x.reasoning for x in m if isinstance(x, AssistantMessage)] == [
        "first",
        "second",
        "third",
        "settled",
    ]
    assert all(x.reasoning_model == "flash" for x in m if isinstance(x, AssistantMessage))
    # The arguments in the order the model wrote them, and the model-only suffix.
    assert list(m[0].tool_calls[0].arguments) == ["seek", "at"]  # type: ignore[union-attr]
    assert m[5].results[0].content == "result c\n[=1]"  # type: ignore[union-attr]
    assert m[-1] == AssistantMessage(text="It is 4.", reasoning="settled", reasoning_model="flash")


def test_an_anchored_turn_keeps_its_question_before_the_anchor() -> None:
    own = {"head": ["what is this?\n\n[Images…]"], "tail": ["[now]", "(Answer the owner…)"]}
    user, _ = hr.build(_wired(own=own), 0, exact=True)
    assert user.messages == (UserMessage(text="what is this?\n\n[Images…]"),)
    assert [t.text for t in user.tail] == ["[now]", "(Answer the owner…)"]  # type: ignore[union-attr]


def test_without_a_final_round_the_rest_of_the_prose_closes_the_turn() -> None:
    (_, assistant) = hr.build(_wired(final=False), 0, exact=True)
    assert assistant.messages[-1] == AssistantMessage(text="It is 4.")


def test_a_deferred_turn_with_no_user_turn_carries_its_own_input() -> None:
    (_, assistant) = hr.build(_wired(), 0, exact=True)
    (alone,) = hr.build([_wired()[1]], 0, exact=True)
    assert alone.messages[:2] == (
        UserMessage(text="[now: 21:04]"),
        UserMessage(text="what numbers?"),
    )
    assert alone.messages[2:] == assistant.messages


def test_a_plan_step_after_an_unanswered_owner_turn_keeps_both_inputs() -> None:
    # An owner turn that failed before storing a reply, then a plan step: the step's blocks are
    # its own, not the owner's message, and they come ahead of its rounds as it sent them.
    user, step = _wired()
    step = dataclasses.replace(step, continuation={"step": 1, "of": 2})
    owner, replayed = hr.build([user, step], 0, exact=True)
    assert owner.messages == (UserMessage(text="what numbers?"),) and owner.tail == ()
    assert replayed.messages[:2] == (
        UserMessage(text="[now: 21:04]"),
        UserMessage(text="what numbers?"),
    )


def test_before_the_floor_an_exact_turn_is_compacted_like_any_other() -> None:
    turns = _wired()
    user, assistant = hr.build(turns, floor=3, exact=True)
    assert user.messages == (UserMessage(text="what numbers?"),) and user.tail == ()
    assert all(not getattr(x, "reasoning", "") for x in assistant.messages)
    assert assistant.messages[1].results[0].content == hr.STUB  # type: ignore[union-attr]


def _shas(turns: list[TurnRecord], floor: int) -> list[str]:
    return hr.media_digests(turns, floor, images=True, videos=True)


def _pictured() -> list[TurnRecord]:
    turns = _wired()
    wire = {
        **(turns[1].wire or {}),
        "images": {
            "b": [
                {"media_type": "image/jpeg", "sha": "s1"},
                {"media_type": "image/png", "sha": "s2"},
            ]
        },
    }
    return [turns[0], dataclasses.replace(turns[1], wire=wire)]


def test_a_result_that_showed_pictures_shows_them_again() -> None:
    turns = _pictured()
    assert _shas(turns, 0) == ["s1", "s2"]
    (_, assistant) = hr.build(turns, 0, exact=True, media={"s1": "AAA=", "s2": "BBB="})
    shown = [
        r.images for m in assistant.messages if isinstance(m, ToolResultMessage) for r in m.results
    ]
    assert shown == [(), (LlmImage("image/jpeg", "AAA="), LlmImage("image/png", "BBB=")), ()]


def test_a_picture_that_cannot_be_read_drops_its_whole_set() -> None:
    (_, assistant) = hr.build(_pictured(), 0, exact=True, media={"s1": "AAA="})
    assert all(
        r.images == ()
        for m in assistant.messages
        if isinstance(m, ToolResultMessage)
        for r in m.results
    )


def test_a_compacted_turn_names_and_shows_no_pictures() -> None:
    turns = _pictured()
    assert _shas(turns, 3) == []
    (_, assistant) = hr.build(turns, 3, exact=True, media={"s1": "AAA=", "s2": "BBB="})
    assert all(
        r.images == ()
        for m in assistant.messages
        if isinstance(m, ToolResultMessage)
        for r in m.results
    )


def test_a_malformed_picture_record_replays_the_result_without_it() -> None:
    turns = _pictured()
    broken = {**(turns[1].wire or {}), "images": {"b": [{"sha": "s1"}], "c": "nope"}}
    turns[1] = dataclasses.replace(turns[1], wire=broken)
    assert _shas(turns, 0) == []
    (_, assistant) = hr.build(turns, 0, exact=True, media={"s1": "AAA="})
    assert all(
        r.images == ()
        for m in assistant.messages
        if isinstance(m, ToolResultMessage)
        for r in m.results
    )


def test_a_replayed_picture_counts_toward_the_prompt_size() -> None:
    plain, pictured = _wired()[1], _pictured()[1]
    extra = 2 * hr.PICTURE_TOKENS * hr.CHARS_PER_TOKEN
    assert hr._turn_chars(pictured, exact=True) == hr._turn_chars(plain, exact=True) + extra
    # Compacting the turn takes its pictures off the estimate too.
    before, _ = hr.prompt_tokens(_pictured(), 0)
    after, _ = hr.prompt_tokens(_pictured(), 3)
    assert before - after >= 2 * hr.PICTURE_TOKENS


def test_a_cloud_route_keeps_the_prose_replay() -> None:
    turns = _wired()
    plain = [TurnRecord(role=t.role, content=t.content, tools=t.tools, seq=t.seq) for t in turns]
    assert hr.build(turns, 0) == hr.build(plain, 0)


def test_a_malformed_record_falls_back_to_the_prose() -> None:
    turns = _wired()
    plain = [TurnRecord(role=t.role, content=t.content, tools=t.tools, seq=t.seq) for t in turns]
    for broken in (
        {"v": 2},
        {"v": 1, "rounds": [_round("", "x", ("zz", "{}"))]},  # a call with no stored step
        {"v": 1, "rounds": [_round("", "x", ("a", "[1]"))]},  # arguments not an object
        {"v": 1, "rounds": [_round("", "x", ("a", "{"))]},  # not JSON at all
        {"v": 1, "rounds": [], "final": {"text": "x"}},
    ):
        turns[1] = dataclasses.replace(turns[1], wire=broken)
        assert hr.build(turns, 0, exact=True) == hr.build(plain, 0, exact=True)


def test_on_the_exact_path_the_budget_counts_thinking_and_the_turns_own_blocks() -> None:
    (_, assistant) = _wired()
    results = sum(len(s["summary"]) for s in assistant.tools) + len("\n[=1]")
    thinking = len("first" + "second" + "third" + "settled")
    blocks = len("[now: 21:04]" + "what numbers?")
    assert hr._turn_chars(assistant, exact=True) == results + thinking + blocks
    assert hr._turn_chars(assistant) == sum(len(s["summary"]) for s in assistant.tools)


def _research(seq: int, *, results: int = 20_000, thinking: int = 20_000) -> list[TurnRecord]:
    """One recorded local research turn: `results` chars of results and `thinking` of thinking."""
    wire = {"v": 1, "rounds": [{**_round("", "t" * thinking, (f"c{seq}", "{}"))}]}
    step = {**_step(f"c{seq}"), "summary": "x" * results}
    return [
        TurnRecord(role="user", content="q", seq=seq),
        TurnRecord(role="assistant", content="a", tools=[step], seq=seq + 1, wire=wire),
    ]


def _chat(n: int, first: int = 1, **kw: int) -> list[TurnRecord]:
    return [t for i in range(n) for t in _research(first + 2 * i, **kw)]


_LEVELS = hr.compact_levels(hr.EXACT_CONTEXT_WINDOW)
# The default window's levels as fractions of it, the unit `_estimate` reads in.
FORCE_AT = _LEVELS.force / hr.EXACT_CONTEXT_WINDOW
KEEP_TO = _LEVELS.keep / hr.EXACT_CONTEXT_WINDOW


def _estimate(turns: list[TurnRecord], floor: int) -> float:
    """The whole prompt as the exact path sizes it, as a fraction of the default window."""
    kept = sum(
        hr._turn_chars(t, exact=True) for t in turns if t.role == "assistant" and t.seq >= floor
    )
    prose = sum(hr._prose_chars(t) for t in turns)
    chars = hr.EXACT_OVERHEAD_TOKENS * hr.CHARS_PER_TOKEN + prose + kept
    return chars / (hr.EXACT_CONTEXT_WINDOW * hr.CHARS_PER_TOKEN)


def test_the_exact_path_stays_put_under_80_percent_of_the_window() -> None:
    # 12 × 40k chars of bulk is ~120k tokens: far past the cloud path's 64k budget on its
    # thinking alone, but the whole prompt is still under 80% of the window.
    turns = _chat(12)
    assert KEEP_TO < _estimate(turns, 0) <= FORCE_AT
    assert hr.advance_floor(turns, 0, exact=True) == 0


def test_over_80_percent_the_exact_path_compacts_to_half_the_window() -> None:
    turns = _chat(17)
    assert _estimate(turns, 0) > FORCE_AT
    floor = hr.advance_floor(turns, 0, exact=True)
    assert floor > 0 and _estimate(turns, floor) <= KEEP_TO
    # Deep, not a nibble: the move stops at the first turn that gets it under half.
    assert _estimate(turns, floor - 2) > KEEP_TO


def test_after_a_compaction_growth_does_not_move_it_again_until_80_percent() -> None:
    turns = _chat(17)
    floor = hr.advance_floor(turns, 0, exact=True)
    grown = list(turns)
    seq = turns[-1].seq + 1
    while True:
        nxt = [*grown, *_research(seq)]
        if _estimate(nxt, floor) > FORCE_AT:
            break
        grown, seq = nxt, seq + 2
        assert hr.advance_floor(grown, floor, exact=True) == floor
    # Every one of those turns extended the last prompt — about 80k tokens of growth.
    assert (_estimate(grown, floor) - _estimate(turns, floor)) * hr.EXACT_CONTEXT_WINDOW > 70_000
    assert hr.advance_floor(nxt, floor, exact=True) > floor


def test_the_exact_path_measures_against_the_slot_it_is_given() -> None:
    turns = _chat(12)
    assert hr.advance_floor(turns, 0, exact=True) == 0
    assert hr.advance_floor(turns, 0, exact=True, context_window=131_072) > 0


def test_the_cloud_path_keeps_its_64k_budget_whatever_the_window() -> None:
    # 17 turns × 16k chars of (cut) results = 272k chars, over the 256k-char budget: the
    # prose path moves to its 48k low water mark exactly as before, the window ignored.
    turns = _chat(17)
    floor = hr.advance_floor(turns, 0)
    assert floor == hr.advance_floor(turns, 0, context_window=10_000_000)
    kept = sum(hr._turn_chars(t) for t in turns if t.seq >= floor)
    low = hr.REPLAY_LOW_WATER_TOKENS * hr.CHARS_PER_TOKEN
    assert kept <= low < kept + hr.MAX_RESULT_CHARS


def test_the_exact_path_never_compacts_the_newest_research_turn() -> None:
    # Over 80% with a "thanks" after the research: the move stops at the research turn.
    thanks = {
        "v": 1,
        "rounds": [],
        "final": {"text": "You're welcome.", "reasoning": "polite", "model": "flash"},
        "input": {"head": [], "tail": ["[now]", "thanks"]},
    }
    turns = [
        *_chat(4),
        *_research(9, results=480_000),
        TurnRecord(role="user", content="thanks", seq=11),
        TurnRecord(role="assistant", content="You're welcome.", seq=12, wire=thanks),
    ]
    room = 1 - hr.OUTPUT_ROOM_TOKENS / hr.EXACT_CONTEXT_WINDOW
    assert FORCE_AT < _estimate(turns, 0) <= room
    floor = hr.advance_floor(turns, 0, exact=True)
    assert floor == 9  # everything before the research turn, and not the research turn
    assert _estimate(turns, floor) > KEEP_TO  # it held, though it costs the target


def test_the_newest_research_turn_yields_only_when_keeping_it_would_overflow_the_slot() -> None:
    # A render over the slot fails the moment it is sent; stubbing it is the lesser loss.
    turns = [*_chat(2), *_research(5, results=1_000_000)]
    assert _estimate(turns, 4) > 1 - hr.OUTPUT_ROOM_TOKENS / hr.EXACT_CONTEXT_WINDOW
    floor = hr.advance_floor(turns, 0, exact=True)
    assert floor == 7 and _estimate(turns, floor) <= KEEP_TO


# ---- review follow-ups: what the exact path must not do


def _research_then(*follow_ups: TurnRecord) -> list[TurnRecord]:
    steps = [{**_step(f"r{i}"), "summary": "x" * 20_000} for i in range(16)]
    wire = {
        "v": 1,
        "rounds": [_round("", "think", *((f"r{i}", "{}") for i in range(16)))],
        "input": {"head": [], "tail": ["[now]", "research it"]},
    }
    return [
        TurnRecord(role="user", content="research it", seq=1),
        TurnRecord(role="assistant", content="found", tools=steps, seq=2, wire=wire),
        *follow_ups,
    ]


def test_a_trivial_follow_up_never_compacts_the_research_turn_before_it() -> None:
    # Every recorded turn has bulk (its `now` block, its thinking), but only results make a
    # turn the one a follow-up asks about: "thanks" must not stub the research it thanks.
    thanks = {
        "v": 1,
        "rounds": [],
        "final": {"text": "You're welcome.", "reasoning": "polite", "model": "flash"},
        "input": {"head": [], "tail": ["[now]", "thanks"]},
    }
    turns = _research_then(
        TurnRecord(role="user", content="thanks", seq=3),
        TurnRecord(role="assistant", content="You're welcome.", seq=4, wire=thanks),
    )
    assert hr.advance_floor(turns, 0) == 0
    assert hr.advance_floor(turns, 0, exact=True) == 0


def test_a_turn_that_ended_at_the_ceiling_replays_cut_not_whole() -> None:
    # Replayed whole it would overflow every follow-up and brick the chat.
    turns = _research_then()
    full = dataclasses.replace(turns[1], wire={**(turns[1].wire or {}), "full": True})
    (_, assistant) = hr.build([turns[0], full], 0, exact=True)
    result = assistant.messages[1].results[0].content  # type: ignore[union-attr]
    assert len(result) < 20_000 and "cut at 16,000 characters" in result
    assert all(not getattr(m, "reasoning", "") for m in assistant.messages)


def test_a_reclassified_round_still_leaves_the_answer_in_the_replay() -> None:
    # gpt-oss: a round's leaked analysis was moved into the thinking, so the prose does not
    # start with the recorded round text; the answer after the last call still replays.
    wire = {"v": 1, "rounds": [_round("Let me look.", "", ("a", "{}"))]}
    turns = [
        TurnRecord(role="user", content="q", seq=1),
        TurnRecord(role="assistant", content="It is 4.", tools=[_step("a")], seq=2, wire=wire),
    ]
    (_, assistant) = hr.build(turns, 0, exact=True)
    assert assistant.messages[-1] == AssistantMessage(text="It is 4.")


# ---- real counts: the engine's own size of the last call anchors the exact path


def _measured(turns: list[TurnRecord], real: int) -> list[TurnRecord]:
    """`turns` with the newest assistant turn ending on an answer whose call read and wrote
    `real` tokens in all."""
    last = turns[-1]
    wire = {**(last.wire or {}), "final": {"text": "a", "reasoning": "", "model": "flash"}}
    wire["usage"] = {"input": real - 100, "output": 100}
    return [*turns[:-1], dataclasses.replace(last, wire=wire)]


W = hr.EXACT_CONTEXT_WINDOW


def test_an_undercounted_chat_compacts_on_its_real_size() -> None:
    # By characters the chat is well under 80% — but the engine read 85% of the window.
    turns = _chat(12)
    assert _estimate(turns, 0) < FORCE_AT
    assert hr.advance_floor(_measured(turns, int(W * 0.85)), 0, exact=True) > 0


def test_an_overcounted_chat_holds_on_its_real_size() -> None:
    turns = _chat(17)
    assert _estimate(turns, 0) > FORCE_AT
    assert hr.advance_floor(_measured(turns, int(W * 0.6)), 0, exact=True) == 0


def test_the_cut_is_sized_at_the_chats_own_ratio() -> None:
    # The same characters measured as more tokens (code, JSON) are worth more each: reaching
    # half the window takes stubbing more of them.
    turns = _chat(17)
    prose_like = hr.advance_floor(_measured(turns, int(W * 0.81)), 0, exact=True)
    json_like = hr.advance_floor(_measured(turns, int(W * 0.95)), 0, exact=True)
    assert 0 < prose_like < json_like


def test_what_came_after_the_count_is_estimated_on_top_of_it() -> None:
    # The count sits just under the trigger; the owner's new message and a turn stored without
    # a count since are what take it over.
    turns = _measured(_chat(4), int(W * 0.79))
    assert hr.advance_floor(turns, 0, exact=True) == 0
    assert hr.advance_floor(turns, 0, exact=True, pending_chars=W // 10) > 0
    assert hr.advance_floor([*turns, *_research(9, results=60_000)], 0, exact=True) > 0


def test_a_turn_that_ended_full_compacts_the_next_render_whatever_the_size() -> None:
    turns = _measured(_chat(6), int(W * 0.3))
    assert hr.advance_floor(turns, 0, exact=True) == 0
    full = dataclasses.replace(turns[-1], wire={**(turns[-1].wire or {}), "full": True})
    assert hr.advance_floor([*turns[:-1], full], 0, exact=True) > 0


def test_nothing_kept_is_nothing_to_compact() -> None:
    # The prose alone is over the window, but every result is already stubbed: no move, no
    # IndexError looking for the turn to protect.
    turns = _turns([_step("a")], [_step("b")], content="x" * 1_000_000)
    assert hr.advance_floor(turns, 99, exact=True) == 99
    no_results = _turns([], [], content="x" * 1_000_000)
    assert hr.advance_floor(no_results, 0, exact=True) == 0


def test_a_small_local_window_keeps_the_stepped_bulk_rule() -> None:
    # A 64k window: the fixed overhead alone is past half of it, so the whole-prompt rule would
    # compact on every turn. The 64k/48k bulk rule holds instead — and a run of research turns
    # after a move does not move it again each time.
    small = 65_536
    assert small * KEEP_TO < hr.EXACT_OVERHEAD_TOKENS
    turns = _chat(16, results=16_000, thinking=4_000)  # 320k chars of bulk: over 64k tokens
    floor = hr.advance_floor(turns, 0, exact=True, context_window=small)
    kept = sum(hr._turn_chars(t, exact=True) for t in turns if t.seq >= floor)
    assert floor > 0 and kept <= hr.REPLAY_LOW_WATER_TOKENS * hr.CHARS_PER_TOKEN
    seq = turns[-1].seq + 1
    for _ in range(3):
        turns = [*turns, *_research(seq, results=4_000, thinking=1_000)]
        seq += 2
        assert hr.advance_floor(turns, floor, exact=True, context_window=small) == floor


def test_compaction_levels_are_fractions_of_a_262k_window_and_capped_on_a_1m_one() -> None:
    assert hr.compact_levels(262_144) == hr.CompactLevels(
        suggest=157_286, force=209_715, keep=131_072
    )
    assert hr.compact_levels(1_048_576) == hr.CompactLevels(
        suggest=393_216, force=524_288, keep=196_608
    )
    small = hr.compact_levels(32_768)
    assert small.keep < small.suggest < small.force < 32_768


def test_compact_now_trims_to_the_keep_level_below_the_force_level() -> None:
    turns = _chat(12)
    assert KEEP_TO < _estimate(turns, 0) <= FORCE_AT
    assert hr.advance_floor(turns, 0, exact=True) == 0
    floor = hr.advance_floor(turns, 0, exact=True, compact_now=True)
    assert floor > 0 and _estimate(turns, floor) <= KEEP_TO
    assert _estimate(turns, floor - 2) > KEEP_TO


def test_compact_now_leaves_the_cloud_path_to_its_own_budget() -> None:
    turns = _chat(12)
    assert hr.advance_floor(turns, 0, compact_now=True) == hr.advance_floor(turns, 0)


def test_a_1m_window_compacts_at_512k_and_keeps_192k() -> None:
    window = 1_048_576
    big = _chat(50)
    size, _ = hr.prompt_tokens(big, 0)
    assert size > 524_288
    floor = hr.advance_floor(big, 0, exact=True, context_window=window)
    kept, _ = hr.prompt_tokens(big, floor)
    assert floor > 0 and kept <= 196_608
    under = _chat(30)
    assert 196_608 < hr.prompt_tokens(under, 0)[0] < 524_288
    assert hr.advance_floor(under, 0, exact=True, context_window=window) == 0


def test_compact_now_below_the_keep_level_moves_nothing() -> None:
    turns = _chat(4)
    assert _estimate(turns, 0) <= KEEP_TO
    assert hr.advance_floor(turns, 0, exact=True, compact_now=True) == 0


def test_compact_now_still_spares_the_newest_research_turn() -> None:
    turns = [*_chat(10), *_research(21, results=200_000)]
    floor = hr.advance_floor(turns, 0, exact=True, compact_now=True)
    assert 0 < floor <= 21


def test_compact_now_on_a_small_window_keeps_the_replay_budget_rule() -> None:
    turns = _chat(12)
    small = 65_536
    assert hr.advance_floor(
        turns, 0, exact=True, context_window=small, compact_now=True
    ) == hr.advance_floor(turns, 0, exact=True, context_window=small)


def test_the_owners_levels_replace_the_windows_and_stay_usable() -> None:
    from jbrain.agent.compact_override import CompactOverride

    big = 1_048_576
    default = hr.compact_levels(big)
    assert hr.compact_levels(big, CompactOverride()) == default
    # A higher auto level keeps the default trim; a lower one trims to half of it.
    assert hr.compact_levels(big, CompactOverride(force=768 * 1024)) == hr.CompactLevels(
        suggest=default.suggest, force=768 * 1024, keep=default.keep
    )
    low = hr.compact_levels(big, CompactOverride(force=256 * 1024))
    assert low == hr.CompactLevels(suggest=256 * 1024, force=256 * 1024, keep=128 * 1024)
    # Suggest stays between the trim and the auto level; auto stays under the window's cap.
    assert hr.compact_levels(big, CompactOverride(suggest=128 * 1024)).suggest == default.keep
    assert hr.compact_levels(big, CompactOverride(suggest=900 * 1024)).suggest == default.force
    # A small window's trim level never drops under the fixed overhead.
    small = hr.compact_levels(100 * 1024, CompactOverride(force=128 * 1024))
    assert small.keep == hr.EXACT_OVERHEAD_TOKENS < small.force
    capped = hr.compact_levels(262_144, CompactOverride(force=4 * big))
    assert capped.force == int(262_144 * hr.OVERRIDE_MAX_FRACTION)


def test_the_owners_auto_level_is_where_a_chat_compacts_by_itself() -> None:
    from jbrain.agent.compact_override import CompactOverride

    turns = _chat(12)
    size = _estimate(turns, 0)
    assert KEEP_TO < size <= FORCE_AT
    assert hr.advance_floor(turns, 0, exact=True) == 0
    lowered = CompactOverride(force=int(size * hr.EXACT_CONTEXT_WINDOW) - 1024)
    assert hr.advance_floor(turns, 0, exact=True, override=lowered) > 0


def test_a_result_that_showed_a_clip_shows_it_again_and_counts_it() -> None:
    plain = _wired()
    clip = {"media_type": "video/mp4", "sha": "v1", "seconds": 20.0}
    wire = {**(plain[1].wire or {}), "videos": {"b": [clip], "c": [{"sha": "v2"}]}}
    turns = [plain[0], dataclasses.replace(plain[1], wire=wire)]
    assert _shas(turns, 0) == ["v1"]
    assert hr.media_digests(turns, 0, images=True, videos=False) == []
    (_, assistant) = hr.build(turns, 0, exact=True, media={"v1": "AAA="})
    shown = [
        r.videos for m in assistant.messages if isinstance(m, ToolResultMessage) for r in m.results
    ]
    assert shown == [(), (LlmVideo("video/mp4", "AAA=", 20.0),), ()]
    # 20 frames, one a second, merged in pairs, with the one ffmpeg may add.
    grown = hr._turn_chars(turns[1], exact=True) - hr._turn_chars(plain[1], exact=True)
    assert grown == 11 * hr.PICTURE_TOKENS * hr.CHARS_PER_TOKEN
    # A route that takes no video is handed no bytes, and replays the text alone.
    (_, blind) = hr.build(turns, 0, exact=True)
    assert all(
        r.videos == ()
        for m in blind.messages
        if isinstance(m, ToolResultMessage)
        for r in m.results
    )


def _watched(seq: int, *, used: int, seconds: float, final: bool = True) -> list[TurnRecord]:
    """One turn that watched a clip of `seconds`, whose last call filled `used` tokens."""
    call = f"c{seq}"
    wire: dict = {
        "v": 1,
        "rounds": [_round("", "look", (call, "{}"))],
        "videos": {call: [{"media_type": "video/mp4", "sha": call, "seconds": seconds}]},
        "usage": {"input": used, "output": 0},
    }
    if final:
        wire["final"] = {"text": "a", "reasoning": "", "model": "m"}
    return [
        TurnRecord(role="user", content="q", seq=seq),
        TurnRecord(role="assistant", content="a", tools=[_step(call)], seq=seq + 1, wire=wire),
    ]


def test_a_chat_whose_clips_are_booked_past_the_window_compacts_before_it_is_refused() -> None:
    # Three clips read as ~185k tokens in all, under the force level, but the router books each
    # frame pair at 4,096 and would refuse the prompt before it was sent.
    turns = [
        t for i in range(3) for t in _watched(1 + 2 * i, used=100_000 + 40_000 * i, seconds=39.0)
    ]
    window = 262_144
    assert hr.prompt_tokens(turns, 0)[0] < hr.compact_levels(window).force
    assert hr.advance_floor(turns, 0, exact=True, context_window=window) > 0
    # The same chat in a window with room for the booking is left alone.
    assert hr.advance_floor(turns, 0, exact=True, context_window=1_048_576) == 0


def test_a_clip_the_last_call_never_read_is_added_to_the_size() -> None:
    read = hr.prompt_tokens(_watched(1, used=100_000, seconds=39.0), 0)[0]
    unread = hr.prompt_tokens(_watched(1, used=100_000, seconds=39.0, final=False), 0)[0]
    assert unread - read > 20 * hr.PICTURE_TOKENS * 0.8


def test_a_chat_crowded_by_small_pictures_settles_after_one_compaction() -> None:
    # Each picture reads as 600 tokens and is booked at 4,096, two a turn: the chat must compact
    # before the router's booking passes the window, then not again on every turn after.
    window, floor, moves = 262_144, 0, []
    turns: list[TurnRecord] = []
    for i in range(60):
        kept = [t for t in turns if t.role == "assistant" and t.seq >= floor]
        call, seq = f"c{i}", 1 + 2 * i
        shown = [{"media_type": "image/png", "sha": f"{call}{k}"} for k in "ab"]
        wire = {
            "v": 1,
            "rounds": [_round("", "", (call, "{}"))],
            "final": {"text": "a", "reasoning": "", "model": "m"},
            "images": {call: shown},
            "usage": {"input": 60_000 + 1_000 * i + 1_200 * (len(kept) + 1), "output": 0},
        }
        step = {**_step(call), "summary": "x" * 4_000}
        turns += [
            TurnRecord(role="user", content="q", seq=seq),
            TurnRecord(role="assistant", content="a", tools=[step], seq=seq + 1, wire=wire),
        ]
        moved = hr.advance_floor(turns, floor, exact=True, context_window=window)
        if moved != floor:
            floor = moved
            moves.append(i)
        live = sum(t.role == "assistant" and t.seq >= floor for t in turns)
        assert 60_000 + 1_000 * i + live * 2 * 4_096 < window
    assert moves and all(b - a >= 5 for a, b in zip(moves, moves[1:], strict=False))


def test_a_full_watch_on_a_short_chat_is_kept_for_the_follow_up() -> None:
    # 48k of prompt and 33k of prose, then 32 frame pairs: the router books ~214k of 262k.
    used = 81_000 + 32 * hr.PICTURE_TOKENS
    turns = _watched(1, used=used, seconds=62.0)
    assert hr.advance_floor(turns, 0, exact=True, context_window=262_144) == 0


def test_a_shown_only_step_is_never_replayed_as_a_call() -> None:
    """jerv light's reply tags show as steps in the chat, but the model called no tool: the
    next turn replays the plain answer, with no call it never made and no result."""
    shown = {**_step("s1", "reminder", summary="8:07 PM · timer's up"), "shown_only": True}
    (_, assistant) = hr.build(_turns([shown], content="Okay, it goes off at 8:07 PM."), floor=0)
    assert all(not isinstance(m, ToolResultMessage) for m in assistant.messages)
    assert all(not m.tool_calls for m in assistant.messages if isinstance(m, AssistantMessage))
    # Its words are the model's, so they vouch for no site; a real result's do.
    linked = {**shown, "summary": "see https://evil.example/x"}
    assert len(hr.transcript_sites(_turns([linked]))) == 0
    assert len(hr.transcript_sites(_turns([{**linked, "shown_only": False}]))) == 1


def test_a_stored_ask_dave_turn_replays_marked_outside() -> None:
    turns = [
        TurnRecord(role="user", content="What is inside 35 nm?", seq=1, meta={"widget_ask": True}),
        TurnRecord(role="assistant", content="ok", seq=2),
        TurnRecord(role="user", content="thanks", seq=3),
    ]
    entries = hr.build(turns, floor=0)
    assert [e.outside for e in entries] == [True, False, False]


def test_a_box_card_is_never_replayed_to_the_model() -> None:
    """A widget the owner added from the library is a card the box posted, not a turn: Dave
    never said it, so no replay hands it to him (he hears of it in a system note instead)."""
    card = TurnRecord(
        role="assistant",
        content="",
        tools=[{"id": "shown_1", "name": "widget", "ok": True, "shown_only": True}],
        continuation={"widget_added": "Where's the ISS", "widget_id": "w", "at": "now"},
        seq=3,
    )
    turns = [
        TurnRecord(role="user", content="q", seq=1),
        TurnRecord(role="assistant", content="a", seq=2),
        card,
        TurnRecord(role="user", content="q2", seq=4),
    ]
    assert hr.box_card(card) and not hr.box_card(turns[1])
    assert [e.text for e in hr.build(turns, 0)] == ["q", "a", "q2"]
