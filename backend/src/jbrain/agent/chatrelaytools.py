"""jerv's `message_chat` tool: a message to another of the owner's chats, only when he asks and
says yes (docs/archive/CROSS_CHAT_MESSAGES_PLAN.md).

What a call may do comes from `ToolContext.chat_message`, which only `/chat` sets, from the
message the owner sent. With a pass, the call shows the owner the message on a card and ends the
turn; under the pair's Allow for rest of chat it sends at once, with no card. Which two chats may
talk is the database's rule (`chat_relays`), and a refusal there is the answer here too.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent import relay_items
from jbrain.agent.chat_message_pass import (
    ASK_BACK,
    EDIT_LINKED,
    LINK_BACK,
    MAX_SENDS_PER_TURN,
    MESSAGE_CHAT,
)
from jbrain.agent.chat_relays import MAX_ITEMS, MAX_WORDS, ChatRelays, ItemIn, Refused, Relay
from jbrain.agent.contracts import ViewPayload
from jbrain.agent.doctools import MAX_DOCUMENT_CHARS
from jbrain.agent.item_edits import MAX_NOTE, Editable, ItemEdits
from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.agent.relay_questions import (
    MAX_QUESTION,
    QUESTION_VIEW,
    Question,
    RelayQuestions,
    clean_options,
)
from jbrain.db.session import SessionContext
from jbrain.models.note_conversation import AWAITING_OWNER

VIEW = "chat_message"

NO_PASS = (
    "Not sent: only the owner can start this, by asking in the message you are answering. If"
    ' another chat could do this better, say so, and tell the owner to say "ask that chat".'
)
HELPERS_FIRST = (
    "Not asked yet: asking ends your turn, which would stop your helpers. Collect them all with"
    " wait_subagents first, then call message_chat again."
)
SPENT = f"Not sent: a reply sends at most {MAX_SENDS_PER_TURN} messages to other chats."
READ_ONE = (
    "Not sent: this turn read a message or a reply from another chat, so it can't message one"
    " (one hop). Tell the owner, and he can ask in his next message."
)
ASKED = (
    "The owner is being shown your message on a card, to send or not. Your turn ends here. Once"
    " sent, the card follows it; there is nothing to wait for."
)
SENT = (
    "Sent, under the owner's standing OK for that chat. It starts on it as soon as it is free;"
    " its reply shows in that chat. Tell the owner, in a line, that you asked it."
)


NO_ASK = (
    "Not asked: you can ask the owner only on a turn reading a message from another chat."
    " Ask him in your answer instead."
)
ASKED_ONE = "Not asked: one question per turn. Wait for his answer to the first."
ASKED_BACK = (
    "The owner is being shown your question in the chat that sent the message. Your turn ends"
    " here; when he answers, you pick the message up again with his answer."
)


EDIT_VIEW = "linked_document_edit"
NO_LINK_BACK = (
    "Not linked: only a turn reading a message from another chat hands things back to it."
)
LINKED_BACK = (
    "These go back with your reply, each a read-only link that stays here: {names}. Say in your"
    " reply what each is."
)
NOT_EDITABLE = (
    "Not written: no other chat lent this one a document by that title to edit. A document"
    " lent read only can't be changed from here: make your own with write_document, or tell"
    " the owner the other chat would need to lend it to edit."
)
EDITED = (
    "Written as a new version of “{title}” in the chat it lives in ({maker}); it lands there as"
    " soon as that chat is free, and the version before stays there. Tell the owner, in a"
    " line, what you changed."
)


def edit_view(link: Editable, edit_id: str, markdown: str, note: str) -> ViewPayload:
    """The new version as the editing chat shows it: a document card naming where it lives,
    not one of this chat's own (its shelf leaves it out)."""
    return ViewPayload(
        view=EDIT_VIEW,
        data={
            "edit_id": edit_id,
            "title": link.title,
            "markdown": markdown,
            "words": len(markdown.split()),
            "note": note,
            "maker": {"id": link.maker_id, "title": link.maker_title},
        },
    )


def question_view(question: Question, chat: str, title: str) -> ViewPayload:
    """The question's card, in the chat that asked it and the chat where it's answered."""
    return ViewPayload(
        view=QUESTION_VIEW,
        data={
            "relay_id": question.relay_id,
            "question_id": question.id,
            "question": question.question,
            "options": list(question.options),
            # The chat that sent the message, where the owner answers.
            "chat": {"id": chat, "title": title},
        },
    )


def view(relay: Relay, items: list[ItemIn] | None = None) -> ViewPayload:
    return ViewPayload(
        view=VIEW,
        data={
            "relay_id": relay.id,
            "to": {"id": relay.to_session_id, "title": relay.to_title},
            "words": relay.words,
            "state": relay.state,
            "sent_by": relay.sent_by,
            # What goes with it, each a link: the card shows them, and their modes, for the OK.
            "items": [
                {"key": i.key, "title": i.title, "kind": i.kind, "mode": i.mode, "why": i.why}
                for i in items or []
            ],
        },
    )


def _said(out: str, notes: list[str]) -> str:
    return out if not notes else out + "\n" + "\n".join(notes)


def build_chat_message_handlers(maker: async_sessionmaker[AsyncSession]) -> dict[str, ToolHandler]:
    relays = ChatRelays(maker)
    questions = RelayQuestions(maker)
    edits = ItemEdits(maker)

    async def message_chat(arguments: Mapping[str, Any], ctx: ToolContext) -> str:
        granted, here = ctx.chat_message, ctx.agent_session_id
        if granted is None or here is None or ctx.depth != 0:
            return ToolOutput(NO_PASS, failed=True)
        if granted.closed:
            return ToolOutput(READ_ONE, failed=True)
        if granted.spent:
            return ToolOutput(SPENT, failed=True)
        there = str(arguments.get("chat") or "").strip()
        words = str(arguments.get("message") or "").strip()
        if not there or there == here:
            return ToolOutput(
                "`chat` is the id of another chat, from a search_chats result.", failed=True
            )
        if not words or len(words) > MAX_WORDS:
            return ToolOutput(f"`message` is 1 to {MAX_WORDS} characters.", failed=True)
        owner = _owner(ctx)
        asked = arguments.get("items")
        on_shelf = await relay_items.shelf(maker, owner, here) if asked else []
        items, notes = relay_items.pick(asked, on_shelf)
        kept: list[ItemIn] = []
        for it in items:
            # One this chat was lent goes no further: left out here, so the message still goes.
            if not it.key.startswith(("doc:", "report:")) and await relays.link_maker(
                owner, here, it.key
            ):
                notes.append(f"{it.title} was lent to this chat by another one; it stays.")
            elif it.key.startswith("doc:") and await relay_items.written_elsewhere(
                maker, owner, here, it.key
            ):
                notes.append(f"{it.title}'s newest version was written by another chat; it stays.")
            else:
                kept.append(it)
        items = kept
        # The owner's own upload, or Can edit, always goes past his card, grant or not.
        needs_card = relay_items.needs_card(items, on_shelf)
        try:
            if (
                not granted.card_only
                and not needs_card
                and await relays.granted(owner, here, there)
            ):
                relay = await relays.send_granted(owner, here, there, words, items)
                granted.sends += 1
                return ToolOutput(
                    _said(SENT, notes),
                    view=view(relay, items),
                    result_brief=f"asked {relay.to_title}",
                )
            if ctx.crew is not None and ctx.crew.uncollected():
                return ToolOutput(HELPERS_FIRST, failed=True)
            relay = await relays.draft(owner, here, there, words, items)
        except Refused as exc:
            return ToolOutput(f"Not sent: {exc}. Tell the owner why.", failed=True)
        granted.sends += 1
        return ToolOutput(
            _said(ASKED, notes),
            halt=AWAITING_OWNER,
            hold_round=True,
            view=view(relay, items),
            result_brief="asked you",
        )

    async def ask_back(arguments: Mapping[str, Any], ctx: ToolContext) -> str:
        granted = ctx.ask_back
        if granted is None or ctx.depth != 0:
            return ToolOutput(NO_ASK, failed=True)
        if granted.asked:
            return ToolOutput(ASKED_ONE, failed=True)
        question = " ".join(str(arguments.get("question") or "").split())
        if not question or len(question) > MAX_QUESTION:
            return ToolOutput(f"`question` is 1 to {MAX_QUESTION} characters.", failed=True)
        if ctx.crew is not None and ctx.crew.uncollected():
            return ToolOutput(HELPERS_FIRST.replace("message_chat", ASK_BACK), failed=True)
        owner = _owner(ctx)
        relay = await relays.get(owner, granted.relay_id)
        if relay is None:
            return ToolOutput(NO_ASK, failed=True)
        # Taken before the write, so a second call in the same round can't pass this check too.
        granted.asked = True
        try:
            asked = await questions.ask(
                owner, relay.id, granted.run_id, question, clean_options(arguments.get("options"))
            )
        except Refused as exc:
            granted.asked = False
            return ToolOutput(f"Not asked: {exc}. Do your best and say what you assumed.")
        return ToolOutput(
            ASKED_BACK,
            halt=AWAITING_OWNER,
            hold_round=True,
            view=question_view(asked, relay.from_session_id, relay.from_title),
            result_brief="asked the owner",
        )

    async def edit_linked(arguments: Mapping[str, Any], ctx: ToolContext) -> str:
        here = ctx.agent_session_id
        if here is None or ctx.depth != 0:
            return ToolOutput(NOT_EDITABLE, failed=True)
        title = " ".join(str(arguments.get("title") or "").split())
        markdown = str(arguments.get("markdown") or "").strip()
        note = " ".join(str(arguments.get("note") or "").split())[:MAX_NOTE]
        if not title or not markdown:
            return ToolOutput("`title` and the whole new `markdown` are needed.", failed=True)
        if len(markdown) > MAX_DOCUMENT_CHARS:
            return ToolOutput(
                f"Not written: the document is over {MAX_DOCUMENT_CHARS} characters.", failed=True
            )
        owner = _owner(ctx)
        link = await edits.editable(owner, here, title)
        if link is None:
            return ToolOutput(NOT_EDITABLE, failed=True)
        try:
            edit_id = await edits.write(owner, link, here, markdown, note)
        except Refused as exc:
            return ToolOutput(f"Not written: {exc}.", failed=True)
        return ToolOutput(
            EDITED.format(title=link.title, maker=link.maker_title or "another chat"),
            view=edit_view(link, edit_id, markdown, note),
            result_brief=f"edited {link.title}",
        )

    async def link_back(arguments: Mapping[str, Any], ctx: ToolContext) -> str:
        granted, here = ctx.ask_back, ctx.agent_session_id
        if granted is None or here is None or ctx.depth != 0:
            return ToolOutput(NO_LINK_BACK, failed=True)
        owner = _owner(ctx)
        asked = arguments.get("items")
        on_shelf = await relay_items.shelf(maker, owner, here)
        items, notes = relay_items.pick(asked, on_shelf)
        uploads = {a.key for a in on_shelf if a.origin == "upload"}
        kept: list[ItemIn] = []
        for it in items:
            if it.key in uploads:
                notes.append(f"{it.title} is the owner's upload; only he can send it on.")
            elif not it.key.startswith(("doc:", "report:")) and await relays.link_maker(
                owner, here, it.key
            ):
                notes.append(f"{it.title} was lent to this chat by another one; it stays.")
            elif it.key.startswith("doc:") and await relay_items.written_elsewhere(
                maker, owner, here, it.key
            ):
                notes.append(f"{it.title}'s newest version was written by another chat; it stays.")
            else:
                kept.append(dataclasses.replace(it, mode="read"))
        known = {i.key for i in granted.back}
        sent: list[ItemIn] = []
        for it in kept:
            if it.key in known:
                sent.append(it)
            elif len(granted.back) < MAX_ITEMS:
                granted.back.append(it)
                known.add(it.key)
                sent.append(it)
            else:
                notes.append(f"{it.title or it.key} stays: a reply carries at most {MAX_ITEMS}.")
        if not sent:
            return ToolOutput(_said("Nothing to hand back.", notes), failed=True)
        names = ", ".join(i.title or i.key for i in sent)
        return ToolOutput(
            _said(LINKED_BACK.format(names=names), notes),
            result_brief=f"sent back {len(sent)}",
        )

    return {
        MESSAGE_CHAT: message_chat,
        ASK_BACK: ask_back,
        EDIT_LINKED: edit_linked,
        LINK_BACK: link_back,
    }


def _owner(ctx: ToolContext) -> SessionContext:
    """The owner, unscoped: the rows are owner-only, and the database rule, not this turn's read
    scopes, decides which chats may talk."""
    return SessionContext(principal_id=ctx.session.principal_id, principal_kind="owner")
