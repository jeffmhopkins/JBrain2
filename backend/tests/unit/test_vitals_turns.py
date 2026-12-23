"""A turn's peek on Box vitals (jbrain.vitals_turns): read from the transcript's replay record,
from its prose when it has none, and from the live accumulator while it runs."""

from types import SimpleNamespace

from jbrain.agent.contracts import ReasoningDelta, TextDelta, ToolCallEvent, ToolResultEvent
from jbrain.agent.transcript_accumulator import RoundRecord, TranscriptAccumulator
from jbrain.llm.types import ToolCall
from jbrain.vitals_turns import from_live, from_stored

ROUTE = {"id": "t1", "name": "route_time", "arguments": '{"to": "Rockledge", "at": "17:00"}'}


def test_a_saved_turn_reads_round_by_round_from_its_replay_record() -> None:
    wire = {
        "v": 1,
        "rounds": [{"text": "", "reasoning": "Rush hour.", "model": "m", "calls": [ROUTE]}],
        "final": {"text": "About 21 minutes.", "reasoning": "", "model": "m"},
    }
    step = {"id": "t1", "name": "route_time", "ok": True, "duration_ms": 1200}
    rows = [
        SimpleNamespace(role="user", content="How long?", reasoning="", tools=[], wire=None),
        SimpleNamespace(
            role="assistant",
            content="About 21 minutes.",
            reasoning="Rush hour.",
            tools=[{**step, "result_brief": "24 min"}],
            wire=wire,
        ),
    ]

    asked, rounds, answer = from_stored(rows)

    assert asked == "How long?"
    assert rounds == [
        {
            "reasoning": "Rush hour.",
            "text": "",
            "tools": [
                {
                    "name": "route_time",
                    "arg": "Rockledge",
                    "result": "24 min",
                    # The model's call id, so the sheet's live stream lands its result here.
                    "id": "t1",
                    "ok": True,
                    "ms": 1200,
                }
            ],
        }
    ]
    assert answer == {"reasoning": "", "text": "About 21 minutes."}


def test_a_turn_without_a_replay_record_reads_as_one_block_never_invented_rounds() -> None:
    rows = [
        SimpleNamespace(
            role="assistant",
            content="Done.",
            reasoning="x" * 9000,
            tools=[{"id": "a", "name": "web_search", "args": {"q": "tides"}, "summary": "3 hits"}],
            wire=None,
        )
    ]

    _, rounds, answer = from_stored(rows)

    (only,) = rounds
    assert len(only["reasoning"]) <= 4000
    assert only["tools"][0]["arg"] == "tides"
    assert answer == {"reasoning": "", "text": "Done."}


def test_a_running_turn_shows_its_open_round_with_the_tool_still_running() -> None:
    acc = TranscriptAccumulator()
    call = ToolCall(id="t1", name="route_time", arguments={"to": "Rockledge"})
    acc.feed(ToolCallEvent(id="t1", name="route_time", arguments={"to": "Rockledge"}))
    acc.open_round(RoundRecord(text="", reasoning="Rush hour.", model="m", calls=(call,)))

    rounds, answer = from_live(acc)

    assert rounds[0]["reasoning"] == "Rush hour."
    assert rounds[0]["tools"][0]["ok"] is None
    assert answer is None
    acc.feed(ToolResultEvent(tool_call_id="t1", ok=True, summary="24 min", duration_ms=9))
    assert from_live(acc)[0][0]["tools"][0]["result"] == "24 min"
    # Reading never folds the open round in: the turn's own replay record is unchanged.
    assert acc.rounds_so_far()[0][0]["reasoning"] == "Rush hour."


def test_a_round_still_being_written_is_in_the_live_read_and_the_next_one_starts_fresh() -> None:
    """No record holds a round until its calls are known, so the peek's first read takes it
    from what streamed past the last record, and the sheet's stream carries on from there."""
    acc = TranscriptAccumulator()
    acc.feed(ReasoningDelta(text="Rush hour, "))
    acc.feed(ReasoningDelta(text="so live traffic."))

    rounds, answer = from_live(acc)

    assert (rounds, answer) == (
        [{"reasoning": "Rush hour, so live traffic.", "text": "", "tools": []}],
        None,
    )
    call = ToolCall(id="t1", name="route_time", arguments={"to": "Rockledge"})
    acc.feed(ToolCallEvent(id="t1", name="route_time", arguments={"to": "Rockledge"}))
    acc.open_round(
        RoundRecord(text="", reasoning="Rush hour, so live traffic.", model="m", calls=(call,))
    )
    acc.feed(ToolResultEvent(tool_call_id="t1", ok=True, summary="24 min", duration_ms=9))
    acc.record_round(
        RoundRecord(text="", reasoning="Rush hour, so live traffic.", model="m", calls=(call,))
    )
    acc.feed(TextDelta(text="About 24 "))
    rounds, _ = from_live(acc)
    assert [r["reasoning"] for r in rounds] == ["Rush hour, so live traffic.", ""]
    # Kept as streamed, trailing space and all: the next word joins it.
    assert rounds[-1]["text"] == "About 24 "
    assert rounds[0]["tools"][0]["id"] == "t1"


def test_a_long_round_still_being_written_keeps_its_end_for_the_next_words() -> None:
    acc = TranscriptAccumulator()
    acc.feed(TextDelta(text="x" * 5000 + " the end"))
    (writing,), _ = from_live(acc)
    assert writing["text"].startswith("…") and writing["text"].endswith(" the end")
    assert len(writing["text"]) <= 4000
