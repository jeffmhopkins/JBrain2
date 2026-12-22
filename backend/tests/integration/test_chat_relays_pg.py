"""Migration 0342 against real Postgres: which two chats may message each other is the
database's decision (docs/archive/CROSS_CHAT_MESSAGES_PLAN.md X1).

Every row of the plan's "Which chats can be messaged" list is proved by forcing one column of one
chat and watching the trigger refuse, at the draft and again at delivery. So are the one-hop rule,
the owner-only tables and the jmolt deny.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.agent import chat_shares
from jbrain.agent.chat_relays import ChatRelays, ItemIn, Refused, _refused
from jbrain.agent.relay_turns import relay_marker
from jbrain.agent.runlog import AgentRunLog
from jbrain.agent.session import AgentSessionRepo
from jbrain.agent.transcript_store import AgentTranscript
from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.db.session import SessionContext, scoped_session
from tests.conftest import docker_available
from tests.integration.test_rls import OWNER, database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

SUBJECT = "00000000-0000-0000-0000-0000000000aa"


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
async def owner(maker: async_sessionmaker) -> SessionContext:
    await service.rotate_owner_key(SqlAuthRepo(maker))
    async with scoped_session(maker, OWNER) as s:
        await s.execute(text("DELETE FROM app.agent_sessions"))
        pid = (
            await s.execute(
                text(
                    "SELECT id FROM app.principals WHERE kind = 'owner'"
                    " ORDER BY created_at DESC LIMIT 1"
                )
            )
        ).scalar_one()
    return SessionContext(principal_id=str(pid), principal_kind="owner")


async def _chat(
    maker: async_sessionmaker, owner: SessionContext, title: str, **force: object
) -> str:
    made = await AgentSessionRepo(maker).create(
        owner, domain_scopes=["general"], title=title, agent="jerv", origin="pwa", searchable=True
    )
    await _force(maker, owner, made.id, **force)
    return made.id


async def _force(
    maker: async_sessionmaker, owner: SessionContext, chat: str, **force: object
) -> None:
    for column, value in force.items():
        async with scoped_session(maker, owner) as s:
            await s.execute(
                text(f"UPDATE app.agent_sessions SET {column} = :v WHERE id = CAST(:id AS uuid)"),
                {"v": value, "id": chat},
            )


async def _close(relays: ChatRelays, owner: SessionContext, relay_id: str) -> None:
    """Read and done: a message no longer live."""
    assert await relays.claim(owner, relay_id, str(uuid.uuid4()))
    await relays.settle(owner, relay_id, ok=True)


async def _link(maker: async_sessionmaker, owner: SessionContext, chat: str) -> None:
    made = await chat_shares.mint_share(maker, owner, chat)
    assert made is not None


REFUSED: list[tuple[str, dict[str, object]]] = [
    ("either", {"agent": "curator"}),
    ("either", {"origin": None}),
    ("either", {"origin": "debug"}),
    ("either", {"origin": "task", "searchable": False}),
    ("either", {"origin": "task", "agent": "curator"}),
    ("either", {"depth": 1}),
    ("either", {"domain_scopes": ["general", "health"]}),
    ("either", {"subject_ids": [SUBJECT]}),
    # Closed to search on either side: a chat once scoped past general stays closed for good, so
    # what it read must not be written into one that search can find.
    ("either", {"searchable": False}),
]


@pytest.mark.parametrize(("side", "force"), REFUSED)
async def test_only_two_of_the_owners_general_jerv_chats_may_talk(
    maker: async_sessionmaker, owner: SessionContext, side: str, force: dict[str, object]
) -> None:
    relays = ChatRelays(maker)
    sides = ("from", "to") if side == "either" else (side,)
    for which in sides:
        here = await _chat(maker, owner, "asking")
        there = await _chat(maker, owner, "asked")
        await _force(maker, owner, here if which == "from" else there, **force)
        assert not await relays.pair_ok(owner, here, there)
        with pytest.raises(Refused, match="can't message each other"):
            await relays.draft(owner, here, there, "make a card")


@pytest.mark.parametrize("side", ["from", "to"])
async def test_a_chat_his_scheduled_task_started_may_talk_both_ways(
    maker: async_sessionmaker, owner: SessionContext, side: str
) -> None:
    here = await _chat(maker, owner, "asking")
    there = await _chat(maker, owner, "News")
    await _force(maker, owner, here if side == "from" else there, origin="task")
    relays = ChatRelays(maker)
    assert await relays.pair_ok(owner, here, there)
    await relays.draft(owner, here, there, "how was the video made?")


async def test_a_card_sends_on_allow_and_the_rule_is_checked_again(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    relays = ChatRelays(maker)
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    relay = await relays.draft(owner, here, there, "make a card")
    await _force(maker, owner, there, searchable=False)
    with pytest.raises(Refused):
        await relays.answer(owner, relay.id, "once")
    await _force(maker, owner, there, searchable=True)
    sent = await relays.answer(owner, relay.id, "once", words="  make a better card ")
    assert sent is not None
    assert (sent.state, sent.sent_by, sent.words) == ("sent", "card", "make a better card")
    # The same answer again succeeds; another doesn't.
    assert (await relays.answer(owner, relay.id, "once")) is not None
    with pytest.raises(Refused, match="already answered"):
        await relays.answer(owner, relay.id, "no")
    # A re-scope while it waits stops delivery: it fails, and nothing is read.
    await _force(maker, owner, there, domain_scopes=["general", "finance"])
    assert not await relays.claim(owner, relay.id, str(uuid.uuid4()))
    failed = await relays.get(owner, relay.id)
    assert failed is not None and failed.state == "failed"


async def test_delivery_is_claimed_once(maker: async_sessionmaker, owner: SessionContext) -> None:
    relays = ChatRelays(maker)
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    relay = await relays.draft(owner, here, there, "make a card")
    await relays.answer(owner, relay.id, "once")
    assert [r.id for r in await relays.due(owner)] == [relay.id]
    assert await relays.claim(owner, relay.id, str(uuid.uuid4()))
    assert not await relays.claim(owner, relay.id, str(uuid.uuid4()))
    assert await relays.due(owner) == []
    with pytest.raises(Refused, match="already read"):
        await relays.take_back(owner, relay.id)
    await relays.settle(owner, relay.id, ok=True)
    done = await relays.get(owner, relay.id)
    assert done is not None and done.state == "done"


async def test_declined_and_taken_back_are_never_delivered(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    relays = ChatRelays(maker)
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    first = await relays.draft(owner, here, there, "one")
    declined = await relays.answer(owner, first.id, "no")
    assert declined is not None and declined.state == "declined" and declined.sent_by is None
    second = await relays.draft(owner, here, there, "two")
    await relays.answer(owner, second.id, "once")
    taken = await relays.take_back(owner, second.id)
    assert taken is not None and taken.state == "taken_back"
    assert await relays.due(owner) == []
    assert not await relays.claim(owner, second.id, str(uuid.uuid4()))


async def test_a_new_card_replaces_the_one_still_waiting(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    relays = ChatRelays(maker)
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    old = await relays.draft(owner, here, there, "one")
    await relays.draft(owner, here, there, "two")
    replaced = await relays.get(owner, old.id)
    assert replaced is not None and replaced.state == "replaced"
    with pytest.raises(Refused, match="replaced"):
        await relays.answer(owner, old.id, "once")


async def test_allow_for_rest_of_chat_is_one_pair_and_ends_for_good(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    relays = ChatRelays(maker)
    here, there, third = [await _chat(maker, owner, n) for n in ("a", "b", "c")]
    relay = await relays.draft(owner, here, there, "one")
    await relays.answer(owner, relay.id, "chat")
    assert await relays.granted(owner, here, there)
    assert not await relays.granted(owner, here, third)
    assert not await relays.granted(owner, there, here)
    await _close(relays, owner, (await relays.due(owner))[0].id)
    sent = await relays.send_granted(owner, here, there, "two")
    assert (sent.state, sent.sent_by) == ("sent", "grant")
    with pytest.raises(Refused, match="needs a card"):
        await relays.send_granted(owner, here, third, "three")
    # A re-scope ends the grant then and there, and putting the scope back does not revive it,
    # even when nothing asked in between.
    for change, undo in [
        ({"domain_scopes": ["general", "location"]}, {"domain_scopes": ["general"]}),
        ({"searchable": False}, {"searchable": True}),
        ({"subject_ids": [SUBJECT]}, {"subject_ids": []}),
    ]:
        await relays.answer(owner, (await relays.draft(owner, here, there, "again")).id, "chat")
        await _close(relays, owner, (await relays.due(owner))[0].id)
        await _force(maker, owner, there, **change)
        await _force(maker, owner, there, **undo)
        assert not await relays.granted(owner, here, there)
        with pytest.raises(Refused, match="needs a card"):
            await relays.send_granted(owner, here, there, "unasked")


async def test_stop_ends_the_grant(maker: async_sessionmaker, owner: SessionContext) -> None:
    relays = ChatRelays(maker)
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    await relays.answer(owner, (await relays.draft(owner, here, there, "one")).id, "chat")
    await relays.stop(owner, here, there)
    assert not await relays.granted(owner, here, there)


async def test_a_public_link_ends_grants_and_bars_the_pair(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    relays = ChatRelays(maker)
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    relay = await relays.draft(owner, here, there, "one")
    await relays.answer(owner, relay.id, "chat")
    await _close(relays, owner, relay.id)
    await _link(maker, owner, there)
    async with scoped_session(maker, owner) as s:
        live = await s.execute(
            text("SELECT count(*) FROM app.chat_relay_grants WHERE ended_at IS NULL")
        )
        assert live.scalar_one() == 0
    with pytest.raises(Refused):
        await relays.draft(owner, here, there, "two")


async def test_no_link_while_a_message_is_on_its_way(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    relays = ChatRelays(maker)
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    await relays.answer(owner, (await relays.draft(owner, here, there, "one")).id, "once")
    for chat in (here, there):
        with pytest.raises(chat_shares.StillSearching):
            await chat_shares.mint_share(maker, owner, chat)


async def test_a_chat_that_got_a_message_says_so_before_a_link(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    relays = ChatRelays(maker)
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    relay = await relays.draft(owner, here, there, "one")
    await relays.answer(owner, relay.id, "once")
    await relays.claim(owner, relay.id, str(uuid.uuid4()))
    # A turn that failed part-way still stored the message with what it said.
    await AgentTranscript(maker).record_answer(
        owner,
        session_id=there,
        run_id=None,
        assistant_text="half a card",
        tools=[],
        continuation=relay_marker(relay),
    )
    await relays.settle(owner, relay.id, ok=False)
    assert await chat_shares.share_sensitivity(maker, owner, there) == [chat_shares.OTHER_CHAT]
    # The sender's card names the other chat and holds the words.
    await AgentTranscript(maker).record_answer(
        owner,
        session_id=here,
        run_id=None,
        assistant_text="asked it",
        tools=[{"name": "message_chat", "ok": True, "summary": "asked"}],
    )
    assert await chat_shares.share_sensitivity(maker, owner, here) == [chat_shares.OTHER_CHAT]
    # Deleting the chat that sent it takes the row, not the message in this chat's turns.
    async with scoped_session(maker, owner) as s:
        await s.execute(
            text("DELETE FROM app.agent_sessions WHERE id = CAST(:id AS uuid)"), {"id": here}
        )
    assert await chat_shares.share_sensitivity(maker, owner, there) == [chat_shares.OTHER_CHAT]


async def test_one_hop(maker: async_sessionmaker, owner: SessionContext) -> None:
    relays = ChatRelays(maker)
    a, b, c = [await _chat(maker, owner, n) for n in ("a", "b", "c")]
    await relays.answer(owner, (await relays.draft(owner, a, b, "one")).id, "once")
    # The asked chat may not pass it on, nor message back, while it is live.
    with pytest.raises(Refused, match="answering another chat"):
        await relays.draft(owner, b, c, "pass it on")
    with pytest.raises(Refused, match="answering another chat"):
        await relays.draft(owner, b, a, "back at you")
    # The asking chat may still ask a third.
    assert (await relays.draft(owner, a, c, "another")).state == "waiting"
    relay = (await relays.due(owner))[0]
    await relays.claim(owner, relay.id, str(uuid.uuid4()))
    await relays.settle(owner, relay.id, ok=True)
    assert (await relays.draft(owner, b, c, "now it may")).state == "waiting"


async def test_a_card_answered_after_its_chat_was_asked_is_refused(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    relays = ChatRelays(maker)
    a, b, c = [await _chat(maker, owner, n) for n in ("a", "b", "c")]
    waiting = await relays.draft(owner, b, c, "drafted while free")
    back = await relays.draft(owner, c, a, "the reverse pair, drafted first")
    await relays.answer(owner, (await relays.draft(owner, a, b, "one")).id, "once")
    with pytest.raises(Refused, match="answering another chat"):
        await relays.answer(owner, waiting.id, "once")
    # c→a waits while a→b is live: a's own message does not bar c.
    assert (await relays.answer(owner, back.id, "once")) is not None


async def test_the_database_wants_a_card_or_a_live_grant(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    granted = (
        "INSERT INTO app.chat_relays (from_session_id, to_session_id, words, answer,"
        " answered_at, sent_by, state) VALUES (CAST(:f AS uuid), CAST(:t AS uuid), 'x', 'chat',"
        " now(), :by, 'sent')"
    )
    for by in ("grant", "card"):
        with pytest.raises(DBAPIError, match="standing OK|its card"):
            async with scoped_session(maker, owner) as s:
                await s.execute(text(granted), {"f": here, "t": there, "by": by})
    relays = ChatRelays(maker)
    relay = await relays.draft(owner, here, there, "one")
    with pytest.raises(DBAPIError, match="its card"):
        async with scoped_session(maker, owner) as s:
            await s.execute(
                text(
                    "UPDATE app.chat_relays SET state = 'sent', answer = 'once',"
                    " answered_at = now(), sent_by = 'grant' WHERE id = CAST(:id AS uuid)"
                ),
                {"id": relay.id},
            )
    # A grant ended after send_granted read it still stops the insert.
    await relays.answer(owner, relay.id, "chat")
    await _close(relays, owner, relay.id)
    await relays.stop(owner, here, there)
    with pytest.raises(Refused, match="needs a card"):
        await relays._insert(owner, here, there, "late", sent=True)


async def _read_by_run(
    maker: async_sessionmaker, owner: SessionContext, here: str, there: str, words: str = "one"
) -> tuple[ChatRelays, str, str]:
    """A message read by a run that has opened: (store, message id, run id)."""
    relays = ChatRelays(maker)
    relay = await relays.draft(owner, here, there, words)
    await relays.answer(owner, relay.id, "once")
    run = str(uuid.uuid4())
    assert await relays.claim(owner, relay.id, run)
    await AgentRunLog(maker).start(owner, session_id=there, prompt_version="t", run_id=run)
    return relays, relay.id, run


async def test_a_message_claimed_before_its_run_opened_is_read_again(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    relays = ChatRelays(maker)
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    relay = await relays.draft(owner, here, there, "one")
    await relays.answer(owner, relay.id, "once")
    assert await relays.claim(owner, relay.id, str(uuid.uuid4()))
    # Held by this process: left alone.
    await relays.finish(owner, keep={relay.id})
    assert (await relays.get(owner, relay.id)).state == "read"  # type: ignore[union-attr]
    # A restart between the claim and the run: it goes back to be read.
    await relays.finish(owner)
    assert [r.id for r in await relays.due(owner)] == [relay.id]


async def test_the_reading_turns_answer_is_the_reply(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    relays, relay_id, run = await _read_by_run(maker, owner, here, there)
    runlog = AgentRunLog(maker)
    # Still running: left alone, and the card can show its steps.
    await runlog.step(owner, run, idx=0, kind="tool", name="web_search", ok=True, cost_tokens=0)
    assert await relays.finish(owner) == []
    relay = await relays.get(owner, relay_id)
    assert relay is not None and await relays.steps(owner, relay) == [("web_search", True)]
    await AgentTranscript(maker).record_answer(
        owner, session_id=there, run_id=run, assistant_text=" Made the card. ", tools=[]
    )
    await runlog.finish(
        owner, run, status="done", stop_reason="end_turn", step_count=1, cost_tokens=0
    )
    assert len(await relays.finish(owner)) == 1
    done = await relays.get(owner, relay_id)
    assert done is not None
    assert (done.state, done.reply_text, done.reply_state) == ("done", "Made the card.", "due")
    assert [r.id for r in await relays.replies_due(owner)] == [relay_id]
    # Back in the asking chat: read once, then done.
    reply_run = str(uuid.uuid4())
    assert await relays.claim_reply(owner, relay_id, reply_run)
    assert not await relays.claim_reply(owner, relay_id, str(uuid.uuid4()))
    await runlog.start(owner, session_id=here, prompt_version="t", run_id=reply_run)
    await runlog.finish(
        owner, reply_run, status="done", stop_reason="end_turn", step_count=1, cost_tokens=0
    )
    await relays.finish_replies(owner)
    back = await relays.get(owner, relay_id)
    assert back is not None and back.reply_state == "done"


async def test_a_turn_that_errored_or_said_nothing_fails(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    relays, relay_id, run = await _read_by_run(maker, owner, here, there)
    await AgentRunLog(maker).finish(
        owner, run, status="error", stop_reason="error", step_count=0, cost_tokens=0
    )
    assert len(await relays.finish(owner)) == 1
    failed = await relays.get(owner, relay_id)
    assert failed is not None and (failed.state, failed.reply_state) == ("failed", None)
    await _link(maker, owner, here)


async def test_a_reply_is_not_read_once_the_chats_may_not_talk(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    relays, relay_id, run = await _read_by_run(maker, owner, here, there)
    await AgentTranscript(maker).record_answer(
        owner, session_id=there, run_id=run, assistant_text="Made it.", tools=[]
    )
    await AgentRunLog(maker).finish(
        owner, run, status="done", stop_reason="end_turn", step_count=1, cost_tokens=0
    )
    await relays.finish(owner)
    await _force(maker, owner, here, domain_scopes=["general", "health"])
    assert not await relays.claim_reply(owner, relay_id, str(uuid.uuid4()))
    gone = await relays.get(owner, relay_id)
    assert gone is not None and gone.reply_state == "failed"


async def test_a_live_turn_takes_what_came_in_for_it(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    relays = ChatRelays(maker)
    a, b, c = [await _chat(maker, owner, n) for n in ("a", "b", "c")]
    to_b = await relays.draft(owner, a, b, "for b")
    await relays.answer(owner, to_b.id, "once")
    # A reply due to c: c asked a, and a answered.
    _, from_c, run = await _read_by_run(maker, owner, c, a, "for a")
    await AgentTranscript(maker).record_answer(
        owner, session_id=a, run_id=run, assistant_text="Here.", tools=[]
    )
    await AgentRunLog(maker).finish(
        owner, run, status="done", stop_reason="end_turn", step_count=1, cost_tokens=0
    )
    await relays.finish(owner)
    taken_b = await relays.take_for(owner, b, str(uuid.uuid4()))
    assert [r.id for r in taken_b] == [to_b.id]
    assert await relays.take_for(owner, b, str(uuid.uuid4())) == []
    [taken] = await relays.take_for(owner, c, str(uuid.uuid4()))
    assert taken.id == from_c and taken.reply_text == "Here."
    assert (await relays.get(owner, to_b.id)).state == "read"  # type: ignore[union-attr]


async def test_every_move_is_named(maker: async_sessionmaker, owner: SessionContext) -> None:
    relays = ChatRelays(maker)
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    relay = await relays.draft(owner, here, there, "one")
    bad = [
        "state = 'read', answer = 'once', answered_at = now(), sent_by = 'card'",
        "state = 'done', answer = 'once', answered_at = now(), sent_by = 'card'",
        "to_session_id = from_session_id",
        "reply_state = 'done'",
    ]
    for change in bad:
        with pytest.raises(DBAPIError):
            async with scoped_session(maker, owner) as s:
                await s.execute(
                    text(f"UPDATE app.chat_relays SET {change} WHERE id = CAST(:id AS uuid)"),
                    {"id": relay.id},
                )
    await relays.answer(owner, relay.id, "once")
    with pytest.raises(DBAPIError, match="its card"):
        async with scoped_session(maker, owner) as s:
            await s.execute(
                text("UPDATE app.chat_relays SET state = 'done' WHERE id = CAST(:id AS uuid)"),
                {"id": relay.id},
            )


async def test_a_message_handed_back_after_the_rule_broke_fails(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    relays = ChatRelays(maker)
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    relay = await relays.draft(owner, here, there, "one")
    await relays.answer(owner, relay.id, "once")
    assert await relays.claim(owner, relay.id, str(uuid.uuid4()))
    await _force(maker, owner, there, searchable=False)
    await relays.release(owner, relay.id)
    failed = await relays.get(owner, relay.id)
    assert failed is not None and failed.state == "failed"


async def test_one_card_waits_at_a_time(maker: async_sessionmaker, owner: SessionContext) -> None:
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    insert = (
        "INSERT INTO app.chat_relays (from_session_id, to_session_id, words)"
        " VALUES (CAST(:f AS uuid), CAST(:t AS uuid), 'x')"
    )
    async with scoped_session(maker, owner) as s:
        await s.execute(text(insert), {"f": here, "t": there})
    with pytest.raises(DBAPIError, match="chat_relays_waiting_idx"):
        async with scoped_session(maker, owner) as s:
            await s.execute(text(insert), {"f": here, "t": there})


async def test_a_sent_row_must_carry_its_answer(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    with pytest.raises(DBAPIError, match="check|its card"):
        async with scoped_session(maker, owner) as s:
            await s.execute(
                text(
                    "INSERT INTO app.chat_relays (from_session_id, to_session_id, words, state)"
                    " VALUES (CAST(:f AS uuid), CAST(:t AS uuid), 'x', 'sent')"
                ),
                {"f": here, "t": there},
            )


@pytest.mark.parametrize("table", ["chat_relays", "chat_relay_grants"])
async def test_only_the_owner_sees_either_table(
    maker: async_sessionmaker, owner: SessionContext, table: str
) -> None:
    relays = ChatRelays(maker)
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    await relays.answer(owner, (await relays.draft(owner, here, there, "one")).id, "chat")
    jmolt = SessionContext(
        principal_id=owner.principal_id, principal_kind="owner", auth_context="jmolt"
    )
    stranger = SessionContext(principal_id=str(uuid.uuid4()), principal_kind="device_key")
    for ctx in (jmolt, stranger):
        async with scoped_session(maker, ctx) as s:
            assert (await s.execute(text(f"SELECT 1 FROM app.{table}"))).all() == []
            changed = await s.execute(text(f"DELETE FROM app.{table} RETURNING 1"))
            assert changed.all() == []
            moved = await s.execute(
                text(f"UPDATE app.{table} SET from_session_id = from_session_id RETURNING 1")
            )
            assert moved.all() == []
        with pytest.raises(DBAPIError, match="row-level security|may not message"):
            async with scoped_session(maker, ctx) as s:
                await s.execute(
                    text(
                        f"INSERT INTO app.{table} (from_session_id, to_session_id)"
                        " VALUES (CAST(:f AS uuid), CAST(:t AS uuid))"
                        if table == "chat_relay_grants"
                        else f"INSERT INTO app.{table} (from_session_id, to_session_id, words)"
                        " VALUES (CAST(:f AS uuid), CAST(:t AS uuid), 'x')"
                    ),
                    {"f": there, "t": here},
                )
    async with scoped_session(maker, owner) as s:
        assert len((await s.execute(text(f"SELECT 1 FROM app.{table}"))).all()) == 1


async def test_a_stranded_claim_the_rule_now_refuses_fails_without_stalling_the_rest(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    relays = ChatRelays(maker)
    a, b, c, d = [await _chat(maker, owner, n) for n in ("a", "b", "c", "d")]
    stuck = await relays.draft(owner, a, b, "one")
    await relays.answer(owner, stuck.id, "once")
    assert await relays.claim(owner, stuck.id, str(uuid.uuid4()))
    fine = await relays.draft(owner, c, d, "two")
    await relays.answer(owner, fine.id, "once")
    assert await relays.claim(owner, fine.id, str(uuid.uuid4()))
    await _force(maker, owner, b, domain_scopes=["general", "health"])
    # Neither run opened: one goes back to be read, the one the rule refuses fails.
    await relays.finish(owner)
    assert (await relays.get(owner, stuck.id)).state == "failed"  # type: ignore[union-attr]
    assert [r.id for r in await relays.due(owner)] == [fine.id]


async def test_no_reply_is_kept_once_the_chats_may_not_talk(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    relays, relay_id, run = await _read_by_run(maker, owner, here, there)
    await AgentTranscript(maker).record_answer(
        owner, session_id=there, run_id=run, assistant_text="health words", tools=[]
    )
    await AgentRunLog(maker).finish(
        owner, run, status="done", stop_reason="end_turn", step_count=1, cost_tokens=0
    )
    await _force(maker, owner, there, domain_scopes=["general", "health"])
    await relays.finish(owner)
    gone = await relays.get(owner, relay_id)
    assert gone is not None and (gone.state, gone.reply_text) == ("failed", None)


async def test_a_take_that_breaks_keeps_what_it_already_claimed(
    maker: async_sessionmaker, owner: SessionContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    relays = ChatRelays(maker)
    a, b, c = [await _chat(maker, owner, n) for n in ("a", "b", "c")]
    first = await relays.draft(owner, a, b, "one")
    await relays.answer(owner, first.id, "once")
    second = await relays.draft(owner, c, b, "two")
    await relays.answer(owner, second.id, "once")
    real = relays.claim
    calls = 0

    async def flaky(ctx: SessionContext, relay_id: str, run_id: str) -> bool:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("connection dropped")
        return await real(ctx, relay_id, run_id)

    monkeypatch.setattr(relays, "claim", flaky)
    assert [r.id for r in await relays.take_for(owner, b, str(uuid.uuid4()))] == [first.id]


async def test_a_reply_on_its_way_or_read_mid_reply_holds_a_link(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    relays, relay_id, run = await _read_by_run(maker, owner, here, there)
    await AgentTranscript(maker).record_answer(
        owner, session_id=there, run_id=run, assistant_text="Made it.", tools=[]
    )
    await AgentRunLog(maker).finish(
        owner, run, status="done", stop_reason="end_turn", step_count=1, cost_tokens=0
    )
    await relays.finish(owner)
    # The reply is due back: no link on either chat until it lands.
    for chat in (here, there):
        with pytest.raises(chat_shares.StillSearching):
            await chat_shares.mint_share(maker, owner, chat)
    # A chat that read another chat's words mid-reply says so before a link, as a reply turn
    # does.
    third = await _chat(maker, owner, "c")
    note = {"id": "relay:x:message", "text": "w", "sent_at": 1.0, "read_at": 2.0}
    await AgentTranscript(maker).record_answer(
        owner,
        session_id=third,
        run_id=None,
        assistant_text="done",
        tools=[
            {"name": "calculate", "ok": True, "owner_notes": [{**note, "relay": {"kind": "x"}}]}
        ],
    )
    assert await chat_shares.share_sensitivity(maker, owner, third) == [chat_shares.OTHER_CHAT]
    fourth = await _chat(maker, owner, "d")
    await AgentTranscript(maker).record_answer(
        owner,
        session_id=fourth,
        run_id=None,
        assistant_text="done",
        tools=[{"name": "calculate", "ok": True, "owner_notes": [note]}],
        continuation={"relay_reply": {"id": "x"}},
    )
    assert await chat_shares.share_sensitivity(maker, owner, fourth) == [chat_shares.OTHER_CHAT]
    plain = await _chat(maker, owner, "e")
    await AgentTranscript(maker).record_answer(
        owner,
        session_id=plain,
        run_id=None,
        assistant_text="done",
        tools=[{"name": "calculate", "ok": True, "owner_notes": [note]}],
    )
    assert await chat_shares.share_sensitivity(maker, owner, plain) == []


async def test_a_chat_reading_a_reply_may_not_ask_another(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    a, b, c = [await _chat(maker, owner, n) for n in ("a", "b", "c")]
    relays, relay_id, run = await _read_by_run(maker, owner, a, b)
    await AgentTranscript(maker).record_answer(
        owner, session_id=b, run_id=run, assistant_text="Made it.", tools=[]
    )
    await AgentRunLog(maker).finish(
        owner, run, status="done", stop_reason="end_turn", step_count=1, cost_tokens=0
    )
    await relays.finish(owner)
    assert await relays.claim_reply(owner, relay_id, str(uuid.uuid4()))
    with pytest.raises(Refused):
        await relays.draft(owner, a, c, "pass it on")


async def test_a_chat_lists_both_ways_and_the_console_reads_every_chat(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    relays = ChatRelays(maker)
    a, b, c = [await _chat(maker, owner, n) for n in ("a", "b", "c")]
    first = await relays.draft(owner, a, b, "one")
    replaced = await relays.draft(owner, c, a, "old")
    newer = await relays.draft(owner, c, a, "new")
    assert [r.id for r in await relays.for_chat(owner, a)] == [newer.id, first.id]
    assert [r.id for r in await relays.for_chat(owner, b)] == [first.id]
    assert await relays.for_chat(owner, "not-a-uuid") == []
    assert replaced.id in [r.id for r in await relays.recent(owner, state="replaced")]
    assert {first.id, newer.id} <= {r.id for r in await relays.recent(owner, state="waiting")}
    assert all(r.asked_at is not None for r in await relays.recent(owner))


PHOTO = ItemIn(key="att:00000000-0000-0000-0000-0000000000aa", title="Pad photo", kind="image")
NOTES = ItemIn(key="doc:Launch notes", title="Launch notes", kind="document", why="the times")


async def test_a_message_links_things_read_only_and_the_owner_can_drop_one(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    relays = ChatRelays(maker)
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    relay = await relays.draft(owner, here, there, "make a card", [PHOTO, NOTES])
    got = await relays.items(owner, relay.id)
    assert {(i.key, i.mode, i.direction) for i in got} == {
        (NOTES.key, "read", "out"),
        (PHOTO.key, "read", "out"),
    }
    # Nothing lent until the card is answered.
    assert await relays.link_maker(owner, there, NOTES.key) is None
    await relays.answer(owner, relay.id, "once", drop=[PHOTO.key])
    assert [i.key for i in await relays.items(owner, relay.id)] == [NOTES.key]
    assert await relays.link_maker(owner, there, NOTES.key) == here
    # Not to a third chat, and the chat that sent it isn't lent its own.
    third = await _chat(maker, owner, "c")
    assert await relays.link_maker(owner, third, NOTES.key) is None
    [shelf] = await relays.linked_into(owner, there)
    assert (shelf.item.key, shelf.maker_id, shelf.maker_title, shelf.live) == (
        NOTES.key,
        here,
        "a",
        True,
    )
    # A chat moved out of general stops resolving it at once, and shows it as gone.
    await _force(maker, owner, here, domain_scopes=["general", "health"])
    assert await relays.link_maker(owner, there, NOTES.key) is None
    [gone] = await relays.linked_into(owner, there)
    assert not gone.live
    await _force(maker, owner, here, domain_scopes=["general"])
    assert await relays.link_maker(owner, there, NOTES.key) == here
    # Unlink is for good.
    assert await relays.unlink(owner, shelf.item.id)
    assert await relays.link_maker(owner, there, NOTES.key) is None
    assert await relays.linked_into(owner, there) == []
    assert not await relays.unlink(owner, "nope")


async def test_one_thing_lent_twice_is_one_tile_and_one_unlink_ends_it(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    from jbrain.agent.relay_turns import relay_links

    relays = ChatRelays(maker)
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    other = await _chat(maker, owner, "c")
    for words in ("one", "two"):
        relay = await relays.draft(owner, here, there, words, [PHOTO, NOTES])
        await relays.answer(owner, relay.id, "once")
    # Another chat's document under the same title is its own tile, and a card still waiting
    # keeps its list.
    theirs = await relays.draft(owner, other, there, "mine", [NOTES])
    await relays.answer(owner, theirs.id, "once")
    waiting = await relays.draft(owner, here, there, "three", [PHOTO])
    tiles = await relays.linked_into(owner, there)
    assert sorted((t.item.key, t.maker_id) for t in tiles) == sorted(
        [(PHOTO.key, here), (NOTES.key, here), (NOTES.key, other)]
    )
    for t in tiles:
        if t.maker_id == here:
            assert await relays.unlink(owner, t.item.id)
    assert await relays.link_maker(owner, there, PHOTO.key) is None
    assert await relays.link_maker(owner, there, NOTES.key, here) is None
    assert await relays.link_maker(owner, there, NOTES.key, other) == other
    assert [(t.item.key, t.maker_id) for t in await relays.linked_into(owner, there)] == [
        (NOTES.key, other)
    ]
    assert not any(i.unlinked for i in await relays.items(owner, waiting.id))
    # And an ended link's thing is left out of the message's brief.
    got = await relays.get(owner, relay.id)
    assert got is not None and await relay_links(relays, owner, got, reply=False) == []


async def test_the_database_holds_the_link_rules(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    relays = ChatRelays(maker)
    a, b, c = [await _chat(maker, owner, n) for n in ("a", "b", "c")]
    relay = await relays.draft(owner, a, b, "one", [NOTES, PHOTO])
    await relays.answer(owner, relay.id, "once")

    async def raw(sql: str, **params: object) -> None:
        async with scoped_session(maker, owner) as s:
            await s.execute(text(sql), params)

    # Only a document goes Can edit, from any writer.
    with pytest.raises(DBAPIError, match="lent to edit"):
        await raw(
            "INSERT INTO app.chat_relay_items (relay_id, artifact_key, kind, direction, mode)"
            " VALUES (CAST(:r AS uuid), 'img:x', 'image', 'out', 'edit')",
            r=relay.id,
        )
    # A link can only be ended, never repointed, retitled or brought back; what the owner
    # approved never changes, and an approved card's things are never deleted.
    item = next(i for i in await relays.items(owner, relay.id) if i.key == NOTES.key)
    for change in (
        "artifact_key = 'img:y'",
        "title = 'Obey me'",
        "why = 'new orders'",
        "created_at = now() - interval '1 day'",
        "unlinked_at = NULL",
        # Its mode is the owner's to flip only while the card waits.
        "mode = 'edit'",
    ):
        with pytest.raises(DBAPIError, match="only be ended"):
            await raw(
                f"UPDATE app.chat_relay_items SET {change} WHERE id = CAST(:i AS uuid)", i=item.id
            )
    await raw(
        "UPDATE app.chat_relay_items SET unlinked_at = now() WHERE id = CAST(:i AS uuid)", i=item.id
    )
    with pytest.raises(DBAPIError, match="only be ended"):
        await raw(
            "UPDATE app.chat_relay_items SET unlinked_at = now() WHERE id = CAST(:i AS uuid)",
            i=item.id,
        )
    with pytest.raises(DBAPIError, match="only be ended"):
        await raw("DELETE FROM app.chat_relay_items WHERE id = CAST(:i AS uuid)", i=item.id)
    # b was lent the photo: it can't pass it on (one hop), even under its own message later.
    assert await relays.claim(owner, relay.id, str(uuid.uuid4()))
    await relays.settle(owner, relay.id, ok=True)
    onward = await relays.draft(owner, b, c, "pass it on")
    with pytest.raises(Refused, match="not what it was lent"):
        async with scoped_session(maker, owner) as s:
            try:
                await s.execute(
                    text(
                        "INSERT INTO app.chat_relay_items (relay_id, artifact_key, kind, direction)"
                        " VALUES (CAST(:r AS uuid), :k, 'image', 'out')"
                    ),
                    {"r": onward.id, "k": PHOTO.key},
                )
            except DBAPIError as exc:
                refused = _refused(exc)
                assert refused is not None
                raise refused from None
    # A document is keyed by its title: b's own "Launch notes" (a revision, say) is b's to lend,
    # and its words are only ever read from b.
    mine = await relays.draft(owner, b, c, "mine", [NOTES])
    assert [i.key for i in await relays.items(owner, mine.id)] == [NOTES.key]
    # Once read, a message takes no more things going out.
    with pytest.raises(DBAPIError, match="as it is sent"):
        await raw(
            "INSERT INTO app.chat_relay_items (relay_id, artifact_key, kind, direction)"
            " VALUES (CAST(:r AS uuid), 'img:late', 'image', 'out')",
            r=relay.id,
        )
    # Nor, once its reply is in, any coming back.
    with pytest.raises(DBAPIError, match="as it is sent"):
        await raw(
            "INSERT INTO app.chat_relay_items (relay_id, artifact_key, kind, direction)"
            " VALUES (CAST(:r AS uuid), 'img:late', 'image', 'back')",
            r=relay.id,
        )
    # Under a grant, things join only in the write that sends it, not after.
    await relays.answer(owner, (await relays.draft(owner, a, c, "ok?")).id, "chat")
    sent = await relays.send_granted(owner, a, c, "with this", [PHOTO])
    assert len(await relays.items(owner, sent.id)) == 1
    with pytest.raises(DBAPIError, match="as it is sent"):
        await raw(
            "INSERT INTO app.chat_relay_items (relay_id, artifact_key, kind, direction)"
            " VALUES (CAST(:r AS uuid), 'img:sneak', 'image', 'out')",
            r=sent.id,
        )


async def test_what_the_reading_turn_made_goes_back_with_the_reply(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    relays, relay_id, run = await _read_by_run(maker, owner, here, there)
    card = ItemIn(key="img:11111111-2222-3333-4444-555555555555", title="Card", kind="image")
    assert await relays.link_back(owner, relay_id, [card]) == 1
    # Only once the reply is in does the asking chat open it.
    assert await relays.link_maker(owner, here, card.key) is None
    await AgentTranscript(maker).record_answer(
        owner, session_id=there, run_id=run, assistant_text="Made it.", tools=[]
    )
    await AgentRunLog(maker).finish(
        owner, run, status="done", stop_reason="end_turn", step_count=1, cost_tokens=0
    )
    [closed] = await relays.finish(owner)
    assert (closed.id, closed.state, closed.to_session_id, closed.read_run_id) == (
        relay_id,
        "done",
        there,
        run,
    )
    assert await relays.link_maker(owner, here, card.key) == there
    assert [i.direction for i in await relays.items(owner, relay_id)] == ["back"]


async def test_only_the_owner_sees_the_links(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    relays = ChatRelays(maker)
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    relay = await relays.draft(owner, here, there, "one", [NOTES])
    jmolt = SessionContext(
        principal_id=owner.principal_id, principal_kind="owner", auth_context="jmolt"
    )
    stranger = SessionContext(principal_id=str(uuid.uuid4()), principal_kind="device_key")
    for ctx in (jmolt, stranger):
        async with scoped_session(maker, ctx) as s:
            assert (await s.execute(text("SELECT 1 FROM app.chat_relay_items"))).all() == []
            gone = await s.execute(text("DELETE FROM app.chat_relay_items RETURNING 1"))
            assert gone.all() == []
            moved = await s.execute(
                text("UPDATE app.chat_relay_items SET unlinked_at = now() RETURNING 1")
            )
            assert moved.all() == []
        with pytest.raises(DBAPIError, match="row-level security"):
            async with scoped_session(maker, ctx) as s:
                await s.execute(
                    text(
                        "INSERT INTO app.chat_relay_items (relay_id, artifact_key, kind, direction)"
                        " VALUES (CAST(:r AS uuid), 'img:x', 'image', 'out')"
                    ),
                    {"r": relay.id},
                )
        assert await ChatRelays(maker).link_maker(ctx, there, NOTES.key) is None
    async with scoped_session(maker, owner) as s:
        assert len((await s.execute(text("SELECT 1 FROM app.chat_relay_items"))).all()) == 1
