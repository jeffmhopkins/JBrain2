"""Public share links for agent chats: mint / list / revoke (owner) + resolve and read (public).

The single writer + reader for `app.chat_share_links` (0238). A link targets ONE chat; the owner
mints it (secret shown once, only its SHA-256 stored), lists and revokes it under the owner
context. A visitor's token resolves under the empty-pin share context, then every read re-opens
PINNED to the link id (`chat_share_context(link_id)`) so the `*_share` policies admit exactly
that chat's session row, turns and runs. The transcript is read through the same
`AgentTranscript.load` the owner's reopen uses, so the visitor gets the same turn shape; its
attachment lookup runs under the visitor context too, where the domain firewall returns none.

The visitor gets every tool step verbatim (its result text, arguments and note snippets), so
`share_sensitivity` reads what the stored turns actually hold and the owner must confirm a
mint that would publish firewalled-domain, mail or memory reads (security plan S4).
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.chat_relays import end_relay_grants, received, relaying
from jbrain.agent.chat_search_asks import end_grants, lock_chat
from jbrain.agent.reflexion import SENSITIVE_SCOPES
from jbrain.agent.transcript_store import AgentTranscript, TurnRecord
from jbrain.auth import keys
from jbrain.db.session import SessionContext, chat_share_context, scoped_session
from jbrain.queue import SYSTEM_CTX

log = structlog.get_logger()


@dataclass(frozen=True)
class ChatShareLink:
    """One chat share link in the owner's sheet: its usage, never the secret."""

    id: str
    session_id: str
    created_at: datetime
    last_viewed_at: datetime | None
    view_count: int


@dataclass(frozen=True)
class SharedChat:
    """What a visitor reads: the chat's title and agent, and every turn as of this load."""

    title: str
    agent: str
    last_active_at: datetime
    turns: list[TurnRecord]


_LINK_FIELDS = "id, session_id, created_at, last_viewed_at, view_count"

PAST_CHATS = "past chats"
# A shared pad's text, which other chats wrote and whatever they had read.
SHARED_PADS = "shared pads"
# The pad tools reach a shared pad by a `shared:` name (agent/padtools.py SHARED).
_PAD_TOOLS = frozenset({"pad_read", "pad_write", "pad_edit", "pad_delete"})
# A message from another chat (`chat_relays`), whose words came from that chat.
OTHER_CHAT = "another chat"

# Tools whose stored step quotes something private that no note source tags with a domain:
# the owner's mail, the agent's memory of them, and the readers of firewalled data whose
# steps carry no `sources` (medical records, location). A test keeps every `.tool` declaring
# a firewalled domain in this map, so a new location tool can't slip past it.
SENSITIVE_TOOLS: dict[str, str] = {
    "archivist_memory_read": "mail",
    "archivist_memory_write": "mail",
    "memory_read": "memory",
    "memory_edit": "memory",
    "recall": "memory",
    "remember": "memory",
    "prefs_read": "memory",
    "prefs_write": "memory",
    # Retired, but its steps live on in old chats: its chart was tagged `health` only when
    # every point was, and finance or mixed readings read as `general` with no sources, so
    # the domain can't be told from the step.
    "chart_measurements": "measurements",
    "read_labs": "health",
    "read_encounters": "health",
    "current_location": "location",
    "nearby_places": "location",
    "navigate": "location",
    "device_status": "location",
    "find_when_at": "location",
    "geocode_reverse": "location",
    "home_status": "location",
    "location_history": "location",
    "location_query": "location",
    "nearby_now": "location",
    "save_place": "location",
    "time_at_place": "location",
    "where_is": "location",
    "where_was_i": "location",
    "where_are_my_tiles": "location",
    "wifi_devices": "location",
    "wifi_device_history": "location",
    # What it found can come from any chat, whatever that chat had read.
    "search_chats": PAST_CHATS,
    "shared_pads": SHARED_PADS,
    # Its card names the other chat and holds the words sent to it.
    "message_chat": OTHER_CHAT,
    # Its card holds a question to the owner about another chat's message.
    "ask_back": OTHER_CHAT,
    # Its card names the chat whose document it wrote a version of.
    "edit_linked": OTHER_CHAT,
    # Its card names the chat it handed things back to.
    "link_back": OTHER_CHAT,
}


# Steps that carry no sources: each row's domain is only in the result text, as `[health]`
# (the appointment and list readers' formatters, and the writers whose domain can default
# from the session's scope, which tag what they resolved). Scanning it keeps a grocery list
# shareable without a second tap.
DOMAIN_TAGGED_TOOLS = frozenset(
    {
        "read_appointments",
        "read_appointment",
        "manage_appointment",
        "read_lists",
        "read_list",
        "create_list",
        "add_list_item",
        "check_list_item",
        "propose_correction",
        "make_intake_link",
    }
)
_DOMAIN_TAG = re.compile(r"\[(" + "|".join(sorted(SENSITIVE_SCOPES)) + r")\]")


def _tool_reason(name: str) -> str | None:
    # Every gmail tool, the write ones included: their result text names the messages.
    if name.startswith("gmail_"):
        return "mail"
    return SENSITIVE_TOOLS.get(name)


def _collect_reasons(node: Any, reasons: set[str]) -> None:
    """Walk a stored `tools` value in full — a step's sources, nested views and any shape a
    later producer adds — so detection doesn't depend on where a domain tag sits."""
    if isinstance(node, dict):
        domain = node.get("domain")
        if isinstance(domain, str) and domain in SENSITIVE_SCOPES:
            reasons.add(domain)
        name = node.get("name")
        if isinstance(name, str) and "ok" in node:
            reason = _tool_reason(name)
            if reason is not None:
                reasons.add(reason)
            if name in _PAD_TOOLS and _names_shared(node.get("args")):
                reasons.add(SHARED_PADS)
            summary = node.get("summary")
            if name in DOMAIN_TAGGED_TOOLS and isinstance(summary, str):
                reasons.update(_DOMAIN_TAG.findall(summary))
        for value in node.values():
            _collect_reasons(value, reasons)
    elif isinstance(node, list):
        for value in node:
            _collect_reasons(value, reasons)


def _names_shared(args: object) -> bool:
    # Only the pad's name: a chat's own pad may well hold the text "shared:".
    name = args.get("name") if isinstance(args, dict) else None
    return isinstance(name, str) and name.startswith("shared:")


def sensitivity_reasons(scopes: Iterable[str], turn_tools: Iterable[Any]) -> list[str]:
    """Why a share of this chat publishes private data, sorted; empty when it doesn't. The
    session's CURRENT firewalled scopes count (later turns show on the link too), and so does
    every stored step, since a chat re-scoped mid-way keeps the turns it read before."""
    reasons = {s for s in scopes if s in SENSITIVE_SCOPES}
    for tools in turn_tools:
        _collect_reasons(tools, reasons)
    return sorted(reasons)


async def share_sensitivity(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext, session_id: str
) -> list[str] | None:
    """`sensitivity_reasons` for one chat, read under the OWNER's context. None when the chat
    doesn't exist."""
    sid = _uuid_or_none(session_id)
    if sid is None:
        return None
    async with scoped_session(maker, ctx) as session:
        return await _chat_sensitivity(session, sid)


async def _chat_sensitivity(session: AsyncSession, sid: str) -> list[str] | None:
    chat = (
        await session.execute(
            text(
                "SELECT domain_scopes, parent_session_id, shared_pads_at FROM app.agent_sessions"
                " WHERE id = cast(:sid AS uuid)"
            ),
            {"sid": sid},
        )
    ).first()
    if chat is None:
        return None
    reasons = set(sensitivity_reasons(chat.domain_scopes or [], await _stored_tools(session, sid)))
    if chat.parent_session_id is not None:
        # jerv may have put what it found in past chats into this helper's task, which no step
        # of the helper's own would show.
        asked_by = sensitivity_reasons([], await _stored_tools(session, chat.parent_session_id))
        reasons |= {PAST_CHATS} & set(asked_by)
        parent_pads = await session.execute(
            text("SELECT shared_pads_at FROM app.agent_sessions WHERE id = :p"),
            {"p": chat.parent_session_id},
        )
        if parent_pads.scalar() is not None:
            reasons.add(SHARED_PADS)
    if await received(session, sid):
        reasons.add(OTHER_CHAT)
    # A chat that ever had pads may quote one: a pad's top reaches each turn with no step to
    # show for it, and a `shared:` reference can feed any builder tool.
    if chat.shared_pads_at is not None:
        reasons.add(SHARED_PADS)
    return sorted(reasons)


async def _stored_tools(session: AsyncSession, sid: object) -> list[Any]:
    rows = await session.execute(
        text("SELECT tools FROM app.agent_turns WHERE session_id = cast(:sid AS uuid)"),
        {"sid": str(sid)},
    )
    return list(rows.scalars())


def _row_to_link(row: Any) -> ChatShareLink:
    return ChatShareLink(
        id=str(row.id),
        session_id=str(row.session_id),
        created_at=row.created_at,
        last_viewed_at=row.last_viewed_at,
        view_count=int(row.view_count or 0),
    )


def _uuid_or_none(value: str) -> str | None:
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return None


class SensitiveShare(Exception):
    """The chat holds private reads and the owner has not confirmed the link."""

    def __init__(self, reasons: list[str]) -> None:
        super().__init__("this chat holds private reads")
        self.reasons = reasons


class StillSearching(Exception):
    """A turn that can search past chats is running, or a message to or from another chat is on
    its way, and what it carries is not stored yet."""


async def mint_share(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    session_id: str,
    *,
    confirmed: bool = True,
    searching: Callable[[Collection[str]], bool] = lambda _chats: False,
) -> tuple[str, ChatShareLink] | None:
    """Mint a link to one chat under the OWNER's context; the bearer secret is returned exactly
    once. None when the chat doesn't exist (a non-uuid id included), so a link can't point at
    nothing.

    `searching` says whether a turn that can search past chats runs in any of these chats. It is
    asked first, then the stored steps are read, then the link is made, all under the chat's row
    lock, which every search takes too (`chat_search_asks.allowed_now`): so a search either
    finished and is in the warning, or finds the link and does not run. A message on its way to or
    from the chat refuses the link the same way (`chat_relays.relaying`), under the same lock the
    message takes. The link also ends the chat's own Allow for rest of conversation, and every
    standing OK to message it or from it."""
    sid = _uuid_or_none(session_id)
    if sid is None:
        return None
    secret = keys.generate_capability_key()
    async with scoped_session(maker, ctx) as session:
        if not await lock_chat(session, sid):
            return None
        parent = (
            await session.execute(
                text(
                    "SELECT parent_session_id::text FROM app.agent_sessions"
                    " WHERE id = cast(:sid AS uuid)"
                ),
                {"sid": sid},
            )
        ).scalar_one()
        if searching({sid, parent} if parent else {sid}) or await relaying(session, sid):
            raise StillSearching
        reasons = await _chat_sensitivity(session, sid)
        if reasons and not confirmed:
            raise SensitiveShare(reasons)
        await end_grants(session, sid)
        await end_relay_grants(session, sid)
        row = (
            await session.execute(
                text(
                    "INSERT INTO app.chat_share_links (token_hash, session_id, principal_id)"
                    " SELECT :h, s.id, cast(:pid AS uuid) FROM app.agent_sessions s"
                    " WHERE s.id = cast(:sid AS uuid)"
                    f" RETURNING {_LINK_FIELDS}"
                ),
                {"h": keys.hash_token(secret), "sid": sid, "pid": ctx.principal_id},
            )
        ).first()
    if row is None:
        return None
    link = _row_to_link(row)
    log.info("chat_share_mint", share_id=link.id, session_id=sid)
    return secret, link


async def list_shares(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext, session_id: str
) -> list[ChatShareLink]:
    """One chat's live (non-revoked) links, newest first — usage only, no secrets."""
    sid = _uuid_or_none(session_id)
    if sid is None:
        return []
    async with scoped_session(maker, ctx) as session:
        rows = (
            await session.execute(
                text(
                    f"SELECT {_LINK_FIELDS} FROM app.chat_share_links"
                    " WHERE session_id = cast(:sid AS uuid) AND revoked_at IS NULL"
                    " ORDER BY created_at DESC, id"
                ),
                {"sid": sid},
            )
        ).all()
    return [_row_to_link(r) for r in rows]


async def revoke_share(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext, share_id: str
) -> bool:
    """Revoke a link (owner). True when a live link was revoked; a non-uuid / unknown /
    already-revoked id is a clean False. The public read fails closed at once: every policy
    re-checks `revoked_at IS NULL` on each visit."""
    lid = _uuid_or_none(share_id)
    if lid is None:
        return False
    async with scoped_session(maker, ctx) as session:
        row = (
            await session.execute(
                text(
                    "UPDATE app.chat_share_links SET revoked_at = now()"
                    " WHERE id = cast(:id AS uuid) AND revoked_at IS NULL RETURNING id"
                ),
                {"id": lid},
            )
        ).first()
    if row is not None:
        log.info("chat_share_revoke", share_id=lid)
    return row is not None


async def resolve_share(
    maker: async_sessionmaker[AsyncSession], token: str, *, count_view: bool = False
) -> tuple[str, str] | None:
    """A bearer token's live link as `(link_id, session_id)`, or None (empty/unknown/revoked).
    Reads by hash under the no-pin share context; `count_view` bumps the counter best-effort
    under the SYSTEM context, since the visitor has no write anywhere."""
    token = (token or "").strip()
    if not token:
        return None
    async with scoped_session(maker, chat_share_context()) as session:
        row = (
            await session.execute(
                text(
                    "SELECT id, session_id FROM app.chat_share_links"
                    " WHERE token_hash = :h AND revoked_at IS NULL"
                ),
                {"h": keys.hash_token(token)},
            )
        ).first()
    if row is None:
        return None
    if count_view:
        async with scoped_session(maker, SYSTEM_CTX) as session:
            await session.execute(
                text(
                    "UPDATE app.chat_share_links"
                    " SET view_count = view_count + 1, last_viewed_at = now() WHERE id = :id"
                ),
                {"id": str(row.id)},
            )
    return str(row.id), str(row.session_id)


async def read_shared_chat(
    maker: async_sessionmaker[AsyncSession],
    transcript: AgentTranscript,
    link_id: str,
    session_id: str,
) -> SharedChat | None:
    """The chat a link grants, read PINNED to `link_id`: its header and every turn as of now.
    None when RLS admits no session row (the link was revoked between resolve and read)."""
    ctx = chat_share_context(link_id)
    async with scoped_session(maker, ctx) as session:
        head = (
            await session.execute(
                text(
                    "SELECT title, agent, last_active_at FROM app.agent_sessions"
                    " WHERE id = cast(:sid AS uuid)"
                ),
                {"sid": session_id},
            )
        ).first()
    if head is None:
        return None
    turns = await transcript.load(ctx, session_id)
    return SharedChat(
        title=head.title, agent=head.agent, last_active_at=head.last_active_at, turns=turns
    )


async def shared_hosts(maker: async_sessionmaker[AsyncSession], link_id: str) -> set[str]:
    """Every web host the shared chat's tool steps reached, read pinned to `link_id` — the
    allowlist for the share's favicon route, so a token can't make the box fetch arbitrary
    sites' icons."""
    async with scoped_session(maker, chat_share_context(link_id)) as session:
        rows = (
            await session.execute(
                text(
                    # A malformed step must read as no hosts, not an error: each array is
                    # guarded before it is expanded.
                    "SELECT DISTINCT ws->>'url' AS url FROM app.agent_turns t,"
                    " jsonb_array_elements(CASE WHEN jsonb_typeof(t.tools) = 'array'"
                    "   THEN t.tools ELSE '[]'::jsonb END) AS step,"
                    " jsonb_array_elements(CASE WHEN jsonb_typeof(step->'web_sources') = 'array'"
                    "   THEN step->'web_sources' ELSE '[]'::jsonb END) AS ws"
                )
            )
        ).all()
    hosts: set[str] = set()
    for row in rows:
        host = urlsplit(str(row.url or "")).hostname
        if host:
            hosts.add(host.lower())
    return hosts
