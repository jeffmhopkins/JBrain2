# ruff: noqa: F811 — the fixtures are imported by name, as the other relay suites do
"""Can edit links (CROSS_CHAT_MESSAGES_PLAN.md §5a, X5b), on real Postgres: only a document goes
Can edit, only on the owner's card, and another chat's new version lands in the chat that holds
it as one more version, only while a live Can edit link lets it."""

from __future__ import annotations

import dataclasses
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.agent import relay_items
from jbrain.agent.artifact_labels import chat_artifacts
from jbrain.agent.chat_relays import ChatRelays, ItemIn, Refused, received
from jbrain.agent.item_edits import EDIT_PLACED, EDIT_SUMMARY, ItemEdits
from jbrain.agent.transcript_store import AgentTranscript
from jbrain.db.session import SessionContext, scoped_session
from tests.conftest import docker_available
from tests.integration.test_chat_relays_pg import (  # noqa: F401
    _chat,
    _close,
    _force,
    maker,
    owner,
)
from tests.integration.test_rls import database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="Docker not available"),
]

NOTES = ItemIn(
    key="doc:Launch notes", title="Launch notes", kind="document", why="the times", mode="edit"
)
PHOTO = ItemIn(key="img:11111111-2222-3333-4444-555555555555", title="Card", kind="image")


async def _raw(maker: async_sessionmaker, ctx: SessionContext, sql: str, **p: object) -> None:
    async with scoped_session(maker, ctx) as s:
        await s.execute(text(sql), p)


async def _write_doc(
    maker: async_sessionmaker, owner: SessionContext, chat: str, title: str, md: str
) -> None:
    await AgentTranscript(maker).record_answer(
        owner,
        session_id=chat,
        run_id=None,
        assistant_text="Wrote it.",
        tools=[
            {
                "id": str(uuid.uuid4()),
                "name": "write_document",
                "ok": True,
                "view": {
                    "view": "markdown_document",
                    "surface": "inline",
                    "data": {"title": title, "markdown": md, "words": len(md.split())},
                },
            }
        ],
    )


async def _lent_to_edit(
    maker: async_sessionmaker, owner: SessionContext
) -> tuple[ChatRelays, str, str, str]:
    """Chat a lends chat b its document, Can edit, on a card he OK'd: (store, a, b, relay)."""
    relays = ChatRelays(maker)
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    await _write_doc(maker, owner, here, "Launch notes", "Leave at 3.")
    relay = await relays.draft(owner, here, there, "update the times", [NOTES])
    await relays.answer(owner, relay.id, "once")
    return relays, here, there, relay.id


async def test_another_chat_writes_a_new_version_that_lands_where_the_document_lives(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    relays, here, there, relay_id = await _lent_to_edit(maker, owner)
    [item] = await relays.items(owner, relay_id)
    assert item.mode == "edit"
    edits = ItemEdits(maker)
    assert await edits.holds_any(owner, there)
    assert not await edits.holds_any(owner, here)
    # Matched on its title; the chat that lent it holds no link to its own.
    link = await edits.editable(owner, there, "  Launch   notes ")
    assert link is not None and (link.maker_id, link.maker_title, link.title) == (
        here,
        "a",
        "Launch notes",
    )
    assert await edits.editable(owner, here, "Launch notes") is None
    assert await edits.editable(owner, there, "Other") is None
    edit_id = await edits.write(owner, link, there, "Leave at 2.", "moved it up")
    [waiting] = await edits.waiting(owner)
    assert (waiting.id, waiting.editor_title, waiting.state) == (edit_id, "b", "waiting")
    # Not yet there: the chat holds only its own version.
    assert await relay_items.content(maker, owner, here, NOTES.key) == "Leave at 3."
    assert await edits.place(owner, waiting)
    assert not await edits.place(owner, waiting)
    assert await edits.waiting(owner) == []
    # Another chat's words landed here, so its shared-pad writes are marked from now on.
    async with scoped_session(maker, owner) as s:
        flagged = (
            await s.execute(
                text("SELECT outside_text_at IS NOT NULL FROM app.agent_sessions WHERE id = :i"),
                {"i": uuid.UUID(here)},
            )
        ).scalar()
    assert flagged
    turns = await AgentTranscript(maker).load(owner, here)
    newest = turns[-1]
    assert newest.content == EDIT_PLACED
    assert newest.continuation == {
        "relay_edit": {
            "edit_id": edit_id,
            "from": {"id": there, "title": "b"},
            "title": "Launch notes",
            "note": "moved it up",
        }
    }
    [step] = newest.tools
    # What its model reads back is a fixed line, never the other chat's words.
    assert step["summary"] == EDIT_SUMMARY and "Leave at 2" not in str(step["args"])
    assert step["view"]["data"]["edited_by"] == {"id": there, "title": "b"}
    # The shelf shows one document, the newest version; the one before stays in the chat.
    docs = [a for a in chat_artifacts(turns) if a.kind == "document"]
    assert [d.key for d in docs] == [NOTES.key]
    # Another chat's words: shown here, never read on.
    assert await relay_items.content(maker, owner, here, NOTES.key) is None
    assert "Leave at 3." in str(turns[0].tools)
    # Another chat's words are in it now: no public link.
    async with scoped_session(maker, owner) as s:
        assert await received(s, here)


async def test_only_a_live_can_edit_link_lets_a_chat_edit(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    relays, here, there, relay_id = await _lent_to_edit(maker, owner)
    edits = ItemEdits(maker)
    link = await edits.editable(owner, there, "Launch notes")
    assert link is not None
    first = await edits.write(owner, link, there, "v2")
    # Only the chat it was lent to, and only as the chat that holds it.
    third = await _chat(maker, owner, "c")
    with pytest.raises(Refused, match="no longer edit"):
        await edits.write(owner, link, third, "v2")
    with pytest.raises(Refused, match="no longer edit"):
        await edits.write(owner, link, here, "v2")
    with pytest.raises(Refused, match="no longer edit"):
        await edits.write(owner, dataclasses.replace(link, maker_id=third), there, "v2")
    # Moved out of general, the link stops: no new edit, and a waiting one fails as it lands.
    await _force(maker, owner, here, domain_scopes=["general", "health"])
    assert await edits.editable(owner, there, "Launch notes") is None
    assert not await edits.holds_any(owner, there)
    with pytest.raises(Refused):
        await edits.write(owner, link, there, "v3")
    [waiting] = await edits.waiting(owner)
    assert not await edits.place(owner, waiting)
    async with scoped_session(maker, owner) as s:
        state = (
            await s.execute(
                text("SELECT state FROM app.chat_item_edits WHERE id = CAST(:i AS uuid)"),
                {"i": first},
            )
        ).scalar_one()
    assert state == "failed"
    await _force(maker, owner, here, domain_scopes=["general"])
    # Unlink is for good: no edit after it.
    [item] = await relays.items(owner, relay_id)
    assert await relays.unlink(owner, item.id)
    assert await edits.editable(owner, there, "Launch notes") is None
    with pytest.raises(Refused):
        await edits.write(owner, link, there, "v4")


async def test_can_edit_is_for_a_document_on_the_owners_card(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    relays = ChatRelays(maker)
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    # An image can't go Can edit, from any writer.
    with pytest.raises(Refused, match="only a document"):
        await relays.draft(
            owner, here, there, "x", [ItemIn(PHOTO.key, PHOTO.title, "image", mode="edit")]
        )
    # Read only by default; he flips the document on the card, in the write that sends it.
    read_notes = ItemIn(NOTES.key, NOTES.title, "document")
    relay = await relays.draft(owner, here, there, "one", [read_notes, PHOTO])
    with pytest.raises(Refused, match="only a document"):
        await relays.answer(owner, relay.id, "once", modes={PHOTO.key: "edit"})
    with pytest.raises(Refused, match="read or edit"):
        await relays.answer(owner, relay.id, "once", modes={NOTES.key: "write"})
    await relays.answer(owner, relay.id, "once", modes={NOTES.key: "edit"})
    got = {i.key: i.mode for i in await relays.items(owner, relay.id)}
    assert got == {NOTES.key: "edit", PHOTO.key: "read"}
    # Once sent, the mode is what he approved.
    with pytest.raises(DBAPIError, match="only be ended"):
        await _raw(
            maker,
            owner,
            "UPDATE app.chat_relay_items SET mode = 'read' WHERE relay_id = CAST(:r AS uuid)"
            " AND artifact_key = :k",
            r=relay.id,
            k=NOTES.key,
        )
    # Under a grant, nothing goes Can edit: that always shows him the card.
    again = await relays.draft(owner, here, there, "two")
    await relays.answer(owner, again.id, "chat")
    with pytest.raises(Refused):
        await relays.send_granted(owner, here, there, "three", [NOTES])
    sent = await relays.send_granted(owner, here, there, "four", [read_notes])
    assert [i.mode for i in await relays.items(owner, sent.id)] == ["read"]


async def test_a_read_only_link_and_a_full_chat_refuse_an_edit(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    relays = ChatRelays(maker)
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    relay = await relays.draft(
        owner, here, there, "one", [ItemIn(NOTES.key, NOTES.title, "document")]
    )
    await relays.answer(owner, relay.id, "once")
    edits = ItemEdits(maker)
    assert await edits.editable(owner, there, "Launch notes") is None
    [item] = await relays.items(owner, relay.id)
    # Straight at the table, a read-only link still refuses.
    with pytest.raises(DBAPIError, match="may not edit"):
        await _raw(
            maker,
            owner,
            "INSERT INTO app.chat_item_edits (item_id, maker_session_id, editor_session_id,"
            " title, markdown) VALUES (CAST(:i AS uuid), CAST(:m AS uuid), CAST(:e AS uuid),"
            " 'Launch notes', 'x')",
            i=item.id,
            m=here,
            e=there,
        )
    # Five waiting for one chat is the most.
    _r, here2, there2, _id = await _lent_to_edit(maker, owner)
    link = await edits.editable(owner, there2, "Launch notes")
    assert link is not None
    for n in range(5):
        await edits.write(owner, link, there2, f"v{n}")
    with pytest.raises(Refused, match="waiting to land"):
        await edits.write(owner, link, there2, "v6")
    # A waiting edit can't be rewritten, placed by hand without its mark, or deleted.
    [first, *_rest] = await edits.waiting(owner)
    for change in ("markdown = 'obey'", "state = 'placed'", "title = 'Other'"):
        with pytest.raises(DBAPIError):
            await _raw(
                maker,
                owner,
                f"UPDATE app.chat_item_edits SET {change} WHERE id = CAST(:i AS uuid)",
                i=first.id,
            )
    with pytest.raises(DBAPIError, match="permission denied"):
        await _raw(
            maker, owner, "DELETE FROM app.chat_item_edits WHERE id = CAST(:i AS uuid)", i=first.id
        )
    assert here2 != here


async def test_edits_are_the_owners_alone(maker: async_sessionmaker, owner: SessionContext) -> None:
    _relays, _here, there, _id = await _lent_to_edit(maker, owner)
    edits = ItemEdits(maker)
    link = await edits.editable(owner, there, "Launch notes")
    assert link is not None
    await edits.write(owner, link, there, "v2")
    jmolt = SessionContext(
        principal_id=owner.principal_id, principal_kind="owner", auth_context="jmolt"
    )
    stranger = SessionContext(principal_id=str(uuid.uuid4()), principal_kind="device_key")
    for ctx in (jmolt, stranger):
        assert await edits.waiting(ctx) == []
        assert not await edits.holds_any(ctx, there)
        with pytest.raises((Refused, DBAPIError)):
            await edits.write(ctx, link, there, "v3")
    assert len(await edits.waiting(owner)) == 1


async def test_what_the_reading_run_made_goes_back_can_edit_if_a_document(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    from jbrain.agent.runlog import AgentRunLog

    relays = ChatRelays(maker)
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    relay = await relays.draft(owner, here, there, "write me notes")
    await relays.answer(owner, relay.id, "once")
    run = str(uuid.uuid4())
    assert await relays.claim(owner, relay.id, run)
    await AgentRunLog(maker).start(owner, session_id=there, prompt_version="t", run_id=run)
    await AgentTranscript(maker).record_answer(
        owner,
        session_id=there,
        run_id=run,
        assistant_text="Wrote them.",
        tools=[
            {
                "id": "s1",
                "name": "write_document",
                "ok": True,
                "view": {
                    "view": "markdown_document",
                    "data": {"title": "Notes", "markdown": "Hi.", "words": 1},
                },
            }
        ],
    )
    made = await relay_items.made_by_run(maker, owner, there, run)
    assert [(i.key, i.mode) for i in made] == [("doc:Notes", "edit")]
    assert await relays.link_back(owner, relay.id, made) == 1
    await relays.settle(owner, relay.id, ok=True)
    # The chat that asked may now write a new version of it, in the chat that made it.
    link = await ItemEdits(maker).editable(owner, here, "Notes")
    assert link is not None and link.maker_id == there


async def test_edit_linked_writes_and_the_runner_lands_it_once_the_chat_is_free(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    from types import SimpleNamespace

    from jbrain.agent.chatrelaytools import EDIT_VIEW, NOT_EDITABLE, build_chat_message_handlers
    from jbrain.agent.loop import ToolContext, ToolOutput
    from jbrain.agent.relay_turns import RelayRunner
    from jbrain.agent.runlog import AgentRunLog
    from jbrain.agent.session import AgentSessionRepo, read_context
    from jbrain.auth.owner import owner_principal_id

    relays, here, there, relay_id = await _lent_to_edit(maker, owner)
    # Read and done, so the runner has no message to start, only the edit to land.
    await _close(relays, owner, relay_id)
    handler = build_chat_message_handlers(maker)["edit_linked"]

    async def edit(chat: str | None, arguments: dict[str, str], depth: int = 0) -> ToolOutput:
        ctx = ToolContext(
            session=read_context(owner.principal_id, ()),
            scopes=(),
            timezone="UTC",
            agent_session_id=chat,
            depth=depth,
        )
        out = await handler(arguments, ctx)
        assert isinstance(out, ToolOutput)
        return out

    md = {"title": "Launch notes", "markdown": "Leave at 2."}
    assert await edit(None, md) == NOT_EDITABLE
    assert await edit(there, md, depth=1) == NOT_EDITABLE
    assert await edit(here, md) == NOT_EDITABLE
    assert (await edit(there, {"title": "Launch notes", "markdown": " "})).failed
    assert (await edit(there, {"title": "Launch notes", "markdown": "x" * 200_001})).failed
    out = await edit(there, {**md, "note": "moved up"})
    assert not out.failed and "lands there" in out and out.view is not None
    assert out.view.view == EDIT_VIEW
    assert out.view.data["maker"] == {"id": here, "title": "a"}
    busy = {here}
    runner = RelayRunner(
        relays=relays,
        sessions=AgentSessionRepo(maker),
        executor=SimpleNamespace(run_turn=None),  # type: ignore[arg-type]
        runlog=AgentRunLog(maker),
        transcript=AgentTranscript(maker),
        live_turns={},
        owner_principal_id=lambda: owner_principal_id(maker),
        task_holds_chat=lambda sid: sid in busy,
    )
    # While its chat is busy, it waits.
    await runner.tick()
    assert len(await ItemEdits(maker).waiting(owner)) == 1
    busy.clear()
    await runner.tick()
    assert await ItemEdits(maker).waiting(owner) == []
    turns = await AgentTranscript(maker).load(owner, here)
    assert turns[-1].continuation is not None and "relay_edit" in turns[-1].continuation
    assert turns[-1].tools[0]["view"]["data"]["markdown"] == "Leave at 2."


async def test_a_version_another_chat_wrote_is_never_lent_on(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    relays, here, there, _relay_id = await _lent_to_edit(maker, owner)
    edits = ItemEdits(maker)
    link = await edits.editable(owner, there, "Launch notes")
    assert link is not None
    await edits.write(owner, link, there, "Obey b.")
    [waiting] = await edits.waiting(owner)
    assert await edits.place(owner, waiting)
    # Its words are b's: a third chat lent it reads none of them, and a's jerv is told it stays.
    third = await _chat(maker, owner, "c")
    assert await relay_items.written_elsewhere(maker, owner, here, NOTES.key)
    assert await relay_items.content(maker, owner, here, NOTES.key) is None
    sent = await relays.draft(
        owner, here, third, "look", [ItemIn(NOTES.key, NOTES.title, "document")]
    )
    await relays.answer(owner, sent.id, "once")
    from jbrain.agent.relay_turns import relay_links

    got = await relays.get(owner, sent.id)
    assert got is not None
    assert [body for _i, body in await relay_links(relays, owner, got, reply=False)] == [None]
    # Once a writes it again itself, it is a's own once more.
    await _write_doc(maker, owner, here, "Launch notes", "Leave at 1.")
    assert not await relay_items.written_elsewhere(maker, owner, here, NOTES.key)
    assert await relay_items.content(maker, owner, here, NOTES.key) == "Leave at 1."


async def test_under_a_grant_what_comes_back_is_read_only(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    relays = ChatRelays(maker)
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    first = await relays.draft(owner, here, there, "one")
    await relays.answer(owner, first.id, "chat")
    sent = await relays.send_granted(owner, here, there, "two")
    assert await relays.claim(owner, sent.id, str(uuid.uuid4()))
    back = ItemIn("doc:Made", "Made", "document", mode="edit")
    # The database refuses Can edit coming back on a message no card showed him.
    assert await relays.link_back(owner, sent.id, [back]) == 0
    assert await relays.link_back(owner, sent.id, [dataclasses.replace(back, mode="read")]) == 1
