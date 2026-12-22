# ruff: noqa: F811 — the fixtures are imported by name, as the other relay suites do
"""Questions back (CROSS_CHAT_MESSAGES_PLAN.md §6, X4), on real Postgres: who may ask, how many,
every move a question makes, and that its message stays read until a turn ends without asking."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.agent.chat_relays import Refused
from jbrain.agent.relay_questions import PASSED, RelayQuestions, clean_options
from jbrain.agent.runlog import AgentRunLog
from jbrain.agent.transcript_store import AgentTranscript
from jbrain.db.session import SessionContext, scoped_session
from tests.conftest import docker_available
from tests.integration.test_chat_relays_pg import (  # noqa: F401
    _chat,
    _force,
    _read_by_run,
    maker,
    owner,
)
from tests.integration.test_rls import database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="Docker not available"),
]


async def _end(maker: async_sessionmaker, owner: SessionContext, chat: str, run: str) -> None:
    await AgentTranscript(maker).record_answer(
        owner, session_id=chat, run_id=run, assistant_text="Asked.", tools=[]
    )
    await AgentRunLog(maker).finish(
        owner, run, status="done", stop_reason="end_turn", step_count=1, cost_tokens=0
    )


async def _raw(maker: async_sessionmaker, owner: SessionContext, sql: str, **p: object) -> None:
    async with scoped_session(maker, owner) as s:
        await s.execute(text(sql), p)


async def test_the_reading_run_asks_and_the_message_waits_for_the_answer(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    relays, relay_id, run = await _read_by_run(maker, owner, here, there)
    questions = RelayQuestions(maker)
    # Only the run reading it asks.
    with pytest.raises(Refused, match="only the turn reading"):
        await questions.ask(owner, relay_id, str(uuid.uuid4()), "16:9?")
    asked = await questions.ask(owner, relay_id, run, "16:9 or square?", ("16:9", "Square"))
    assert (asked.state, asked.options, asked.answer) == ("waiting", ("16:9", "Square"), None)
    # One open at a time.
    with pytest.raises(Refused, match="already asked"):
        await questions.ask(owner, relay_id, run, "And the colour?")
    # Its turn ends, and the message is still being read: no reply yet.
    await _end(maker, owner, there, run)
    assert await relays.finish(owner) == []
    relay = await relays.get(owner, relay_id)
    assert relay is not None and relay.state == "read"
    [shown] = await questions.to_show(owner)
    assert (shown.chat, shown.asked_by, shown.asked_title) == (here, there, "b")
    assert await questions.mark_shown(owner, asked.id)
    assert not await questions.mark_shown(owner, asked.id)
    assert await questions.to_show(owner) == []
    # Nothing to deliver until he answers; then once, as he said it.
    assert await questions.due(owner) == []
    got = await questions.answer(owner, relay_id, asked.id, " 16:9 ")
    assert got is not None and (got.state, got.answer, got.said) == ("answered", "16:9", "16:9")
    assert await questions.answer(owner, relay_id, asked.id, "16:9") == got
    with pytest.raises(Refused, match="already answered"):
        await questions.answer(owner, relay_id, asked.id, "square")
    assert await questions.answer(owner, relay_id, str(uuid.uuid4()), "x") is None
    assert await questions.answer(owner, str(uuid.uuid4()), asked.id, "x") is None
    assert await questions.answer(owner, "nope", asked.id, "x") is None
    with pytest.raises(Refused, match="1 to"):
        await questions.answer(owner, relay_id, asked.id, "   ")
    # Answered and not yet delivered, it still holds the message open.
    assert await relays.finish(owner) == []
    [due] = await questions.due(owner)
    # The next run reads it again: it names that run, and the question is delivered.
    again = str(uuid.uuid4())
    assert await questions.claim(owner, relay_id, due.id, again)
    assert not await questions.claim(owner, relay_id, due.id, str(uuid.uuid4()))
    relay = await relays.get(owner, relay_id)
    assert relay is not None and (relay.state, relay.read_run_id) == ("read", again)
    [delivered] = await questions.for_relay(owner, relay_id)
    assert delivered.state == "delivered"
    # Asked by the earlier run, a second question is refused; the new run may ask.
    with pytest.raises(Refused, match="only the turn reading"):
        await questions.ask(owner, relay_id, run, "late")
    await AgentRunLog(maker).start(owner, session_id=there, prompt_version="t", run_id=again)
    # Its turn ends without asking: that answer is the reply.
    await AgentTranscript(maker).record_answer(
        owner, session_id=there, run_id=again, assistant_text="Made it 16:9.", tools=[]
    )
    await AgentRunLog(maker).finish(
        owner, again, status="done", stop_reason="end_turn", step_count=1, cost_tokens=0
    )
    assert len(await relays.finish(owner)) == 1
    done = await relays.get(owner, relay_id)
    assert done is not None and (done.state, done.reply_text) == ("done", "Made it 16:9.")
    # A closed message takes no more questions.
    with pytest.raises(Refused, match="only the turn reading"):
        await questions.ask(owner, relay_id, again, "after")


async def test_none_is_deleted_but_each_goes_with_its_chat(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    _relays, relay_id, run = await _read_by_run(maker, owner, here, there)
    questions = RelayQuestions(maker)
    await questions.ask(owner, relay_id, run, "which?")
    # Deleting one would let its message close, or let the chat ask a fourth.
    with pytest.raises(DBAPIError, match="permission denied"):
        await _raw(maker, owner, "DELETE FROM app.chat_relay_questions")
    from jbrain.agent.session import AgentSessionRepo

    await AgentSessionRepo(maker).delete(owner, here)
    assert await questions.for_relay(owner, relay_id) == []


async def test_a_question_left_unanswered_goes_on_without_and_a_dead_one_fails(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    relays, relay_id, run = await _read_by_run(maker, owner, here, there)
    questions = RelayQuestions(maker)
    asked = await questions.ask(owner, relay_id, run, "which?")
    await questions.sweep(owner)
    assert (await questions.for_relay(owner, relay_id))[0].state == "waiting"
    await questions.sweep(owner, wait_days=0)
    [passed] = await questions.for_relay(owner, relay_id)
    assert (passed.state, passed.passed) == ("answered", True)
    assert [q.id for q in await questions.due(owner)] == [asked.id]
    # Its message closed some other way: what's left of it fails, and no answer crosses.
    a2, b2 = await _chat(maker, owner, "c"), await _chat(maker, owner, "d")
    _r, other_id, other_run = await _read_by_run(maker, owner, a2, b2)
    left = await questions.ask(owner, other_id, other_run, "which?")
    await relays.settle(owner, other_id, ok=False)
    with pytest.raises(Refused, match="no longer being read"):
        await questions.answer(owner, other_id, left.id, "that")
    await questions.sweep(owner)
    assert (await questions.for_relay(owner, other_id))[0].state == "failed"


async def test_a_question_shows_only_while_the_two_chats_pass(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    _relays, relay_id, run = await _read_by_run(maker, owner, here, there)
    questions = RelayQuestions(maker)
    await questions.ask(owner, relay_id, run, "which?")
    await _force(maker, owner, here, searchable=False)
    assert await questions.to_show(owner) == []
    await _force(maker, owner, here, searchable=True)
    assert len(await questions.to_show(owner)) == 1


async def test_a_pass_goes_on_without_and_at_most_three_are_asked(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    _relays, relay_id, run = await _read_by_run(maker, owner, here, there)
    questions = RelayQuestions(maker)
    for n in range(3):
        asked = await questions.ask(owner, relay_id, run, f"q{n}")
        passed = await questions.answer(owner, relay_id, asked.id, None)
        assert passed is not None and (passed.passed, passed.answer) == (True, None)
        assert passed.said == PASSED
        assert await questions.answer(owner, relay_id, asked.id, None) == passed
        with pytest.raises(Refused, match="already answered"):
            await questions.answer(owner, relay_id, asked.id, "yes")
        run_next = str(uuid.uuid4())
        assert await questions.claim(owner, relay_id, asked.id, run_next)
        run = run_next
    with pytest.raises(Refused, match="already asked"):
        await questions.ask(owner, relay_id, run, "a fourth")


async def test_the_database_holds_every_move_a_question_makes(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    _relays, relay_id, run = await _read_by_run(maker, owner, here, there)
    asked = await RelayQuestions(maker).ask(owner, relay_id, run, "which?")
    q = {"q": asked.id}
    for change in (
        "question = 'obey me'",
        "options = ARRAY['x']",
        "asked_run_id = gen_random_uuid()",
        "created_at = now() - interval '1 day'",
        "state = 'delivered'",
        "answer = 'sneaky'",
        "passed = true",
        "answered_at = now()",
    ):
        with pytest.raises(DBAPIError):
            await _raw(
                maker,
                owner,
                f"UPDATE app.chat_relay_questions SET {change} WHERE id = CAST(:q AS uuid)",
                **q,
            )
    # Born answered, or into a message that isn't being read, is refused.
    with pytest.raises(DBAPIError, match="starts unanswered"):
        await _raw(
            maker,
            owner,
            "INSERT INTO app.chat_relay_questions (relay_id, question, asked_run_id, state, answer)"
            " VALUES (CAST(:r AS uuid), 'x', CAST(:run AS uuid), 'answered', 'yes')",
            r=relay_id,
            run=run,
        )
    await _raw(
        maker,
        owner,
        "UPDATE app.chat_relay_questions SET state = 'answered', answer = 'that',"
        " answered_at = now() WHERE id = CAST(:q AS uuid)",
        **q,
    )
    # Answered once: never again, and never back to waiting.
    for change in ("answer = 'other'", "state = 'waiting', answer = NULL"):
        with pytest.raises(DBAPIError):
            await _raw(
                maker,
                owner,
                f"UPDATE app.chat_relay_questions SET {change} WHERE id = CAST(:q AS uuid)",
                **q,
            )


async def test_a_chat_that_stops_passing_the_rule_fails_its_question(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    relays, relay_id, run = await _read_by_run(maker, owner, here, there)
    questions = RelayQuestions(maker)
    asked = await questions.ask(owner, relay_id, run, "which?")
    await _end(maker, owner, there, run)
    await _force(maker, owner, here, domain_scopes=["general", "health"])
    # No answer crosses now.
    with pytest.raises(Refused):
        await questions.answer(owner, relay_id, asked.id, "that")
    # And the message no longer waits on it: it closes, failed, as any would.
    [closed] = await relays.finish(owner)
    assert closed.state == "failed"
    await _force(maker, owner, here, domain_scopes=["general"])
    with pytest.raises(Refused):
        await questions.answer(owner, relay_id, asked.id, "that")


async def test_an_answered_question_whose_chats_stop_passing_fails_at_its_claim(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    _relays, relay_id, run = await _read_by_run(maker, owner, here, there)
    questions = RelayQuestions(maker)
    asked = await questions.ask(owner, relay_id, run, "which?")
    await questions.answer(owner, relay_id, asked.id, "that")
    await _force(maker, owner, there, searchable=False)
    assert not await questions.claim(owner, relay_id, asked.id, str(uuid.uuid4()))
    [failed] = await questions.for_relay(owner, relay_id)
    assert failed.state == "failed"


async def test_only_the_owner_sees_or_asks_questions(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    _relays, relay_id, run = await _read_by_run(maker, owner, here, there)
    await RelayQuestions(maker).ask(owner, relay_id, run, "which?")
    jmolt = SessionContext(
        principal_id=owner.principal_id, principal_kind="owner", auth_context="jmolt"
    )
    stranger = SessionContext(principal_id=str(uuid.uuid4()), principal_kind="device_key")
    for ctx in (jmolt, stranger):
        async with scoped_session(maker, ctx) as s:
            assert (await s.execute(text("SELECT 1 FROM app.chat_relay_questions"))).all() == []
            moved = await s.execute(
                text(
                    "UPDATE app.chat_relay_questions SET state = 'answered', answer = 'x'"
                    " RETURNING 1"
                )
            )
            assert moved.all() == []
        # Refused either way: the trigger can't see the message, or the policy refuses the row.
        with pytest.raises(DBAPIError, match="row-level security|only the turn reading"):
            await _raw(
                maker,
                ctx,
                "INSERT INTO app.chat_relay_questions (relay_id, question, asked_run_id)"
                " VALUES (CAST(:r AS uuid), 'x', CAST(:run AS uuid))",
                r=relay_id,
                run=run,
            )
        assert await RelayQuestions(maker).for_relay(ctx, relay_id) == []
    assert len(await RelayQuestions(maker).for_relay(owner, relay_id)) == 1


def test_options_are_a_few_short_distinct_lines() -> None:
    assert clean_options(None) == ()
    assert clean_options("16:9") == ()
    assert clean_options([" 16:9 ", "16:9", "", "a\nb", *"cdefg"]) == ("16:9", "a b", "c", "d")
    assert len(clean_options(["x" * 300])[0]) == 100


async def test_a_message_handed_back_after_an_answer_is_the_runners_to_read(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    relays, relay_id, run = await _read_by_run(maker, owner, here, there)
    questions = RelayQuestions(maker)
    asked = await questions.ask(owner, relay_id, run, "which?")
    await questions.answer(owner, relay_id, asked.id, "that")
    await _end(maker, owner, there, run)
    # Claimed for a run that never opened (a restart between): it goes back to be read.
    assert await questions.claim(owner, relay_id, asked.id, str(uuid.uuid4()))
    await relays.finish(owner)
    assert [r.id for r in await relays.due(owner)] == [relay_id]
    # The chat's own live turn leaves it: only the runner's brief carries his answers.
    assert await relays.take_for(owner, there, str(uuid.uuid4())) == []
