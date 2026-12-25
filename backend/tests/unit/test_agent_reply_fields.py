"""/chat fills jerv light's reply tags before the answer is filed (api/agent.py)."""

from types import SimpleNamespace

import pytest

from jbrain.agent.live_turn import _LiveTurn
from jbrain.agent.transcript_accumulator import TranscriptAccumulator
from jbrain.api import agent as agent_api
from jbrain.db.session import SessionContext
from tests.unit.test_remindertools import FakeRepo

HEARD = "remind me in ten minutes to take the bread out"
REPLY = "Okay, I'll remind you [[remind: in 10 min | the bread]]."


def _parts(*, agent: str = "jerv_light", debug: bool = False, origin: str = "watch"):
    repo = FakeRepo()
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(reminders=repo)),
        state=SimpleNamespace(debug_turn=debug),
    )
    body = agent_api.ChatRequest(session_id="watch-chat", message=HEARD, spoken=True)
    session = SimpleNamespace(agent=agent, id="watch-chat", origin=origin)
    acc = TranscriptAccumulator()
    acc.answer[:] = [REPLY[:20], REPLY[20:]]
    return repo, request, body, session, acc, _LiveTurn("watch-chat")


async def _fill(request, body, session, acc, live) -> None:
    owner = SessionContext(principal_id="p", principal_kind="owner")
    await agent_api.fill_reply_fields(request, body, session, owner, "America/New_York", acc, live)


@pytest.mark.asyncio
async def test_a_watch_turn_sets_the_reminder_on_his_words_and_files_the_filled_reply() -> None:
    repo, request, body, session, acc, live = _parts()
    await _fill(request, body, session, acc, live)
    (row,) = repo.rows
    assert (row.session_id, row.message, row.prompt) == ("watch-chat", "the bread", HEARD)
    assert "[[" not in acc.answer_text and acc.answer_text.startswith("Okay, I'll remind you at ")
    assert [r.id for r in live.reminders_set] == [row.id]
    # The chat shows the reminder as a step though the model called no tool (owner, 2026-12-24).
    (step,) = acc.tool_steps()
    assert (step["name"], step["ok"], step["shown_only"]) == ("reminder", True, True)
    assert step["args"] == {"action": "set", "message": "the bread", "when": "in 10 min"}
    assert step["summary"].endswith("the bread") and step["text_offset"] == 0


@pytest.mark.asyncio
async def test_another_agent_s_reply_is_left_as_it_is() -> None:
    repo, request, body, session, acc, live = _parts(agent="jerv")
    await _fill(request, body, session, acc, live)
    assert acc.answer_text == REPLY and repo.rows == [] and live.reminders_set == []


@pytest.mark.parametrize("kw", [{"debug": True}, {"origin": "debug"}])
@pytest.mark.asyncio
async def test_a_turn_the_owner_did_not_speak_sets_no_reminder(kw: dict) -> None:
    repo, request, body, session, acc, live = _parts(**kw)
    await _fill(request, body, session, acc, live)
    assert repo.rows == [] and live.reminders_set == []
    assert acc.answer_text == "I can't set a reminder from here."


@pytest.mark.asyncio
async def test_a_composed_message_is_not_his_words() -> None:
    repo, request, _body, session, acc, live = _parts()
    body = agent_api.ChatRequest(
        session_id="watch-chat",
        message=HEARD,
        deferred_outcome=True,  # type: ignore[call-arg]
    )
    await _fill(request, body, session, acc, live)
    assert repo.rows == []


@pytest.mark.asyncio
async def test_the_next_turn_replays_the_filled_reply_not_the_tags() -> None:
    from jbrain.agent.transcript_accumulator import RoundRecord

    _repo, request, body, session, acc, live = _parts()
    acc.record_round(RoundRecord(REPLY, "", "m"))
    await _fill(request, body, session, acc, live)
    wire = acc.wire()
    assert wire is not None and wire["final"]["text"] == acc.answer_text
    assert "[[" not in wire["final"]["text"]


@pytest.mark.asyncio
async def test_words_said_before_a_tool_call_are_not_replayed_twice() -> None:
    from jbrain.agent.transcript_accumulator import RoundRecord
    from jbrain.llm import ToolCall

    _repo, request, body, session, acc, live = _parts()
    acc.answer[:] = ["Let me look. ", REPLY]
    acc.record_round(
        RoundRecord(
            "Let me look. ", "", "m", calls=[ToolCall(id="c1", name="web_search", arguments={})]
        )
    )
    acc.record_round(RoundRecord(REPLY, "", "m"))
    await _fill(request, body, session, acc, live)
    wire = acc.wire()
    assert wire is not None
    assert wire["final"]["text"].startswith("Okay, I'll remind you at ")
    assert "Let me look" not in wire["final"]["text"]
    assert acc.answer_text.startswith("Let me look. Okay, I'll remind you at ")


@pytest.mark.asyncio
async def test_a_final_round_that_is_not_where_the_answer_ends_acts_on_nothing() -> None:
    from jbrain.agent.transcript_accumulator import RoundRecord

    repo, request, body, session, acc, live = _parts()
    acc.record_round(RoundRecord("Something else.", "", "m"))
    await _fill(request, body, session, acc, live)
    assert repo.rows == [] and "[[" not in acc.answer_text
