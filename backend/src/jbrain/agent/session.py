"""Agent sessions: the capability record (selected read scope), the RLS context a
session's tools read under, and the action-policy lookup.

A session is owner-only metadata. Managing sessions (create/list) runs as the
full-scope owner; a session's *reads* run as the owner narrowed to its selected
domains via the `owner_scoped` firewall (migration 0015) — enforced by Postgres,
not by the tools (docs/reference/ASSISTANT.md "Session capabilities").
"""

import contextlib
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    ColumnElement,
    and_,
    cast,
    column,
    delete,
    exists,
    func,
    or_,
    select,
    table,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from jbrain.agent.agents import ENGINE_ONLY_PERSONAS, agent_for
from jbrain.agent.chat_search_asks import lock_chat
from jbrain.agent.contracts import DEFAULT_OWNER_POLICY, PermissionClass, PolicyOutcome
from jbrain.agent.slot_usage import SlotFill
from jbrain.db.session import SessionContext, scoped_session
from jbrain.llm.slot_roles import SlotRole
from jbrain.models.agent import AgentSession, AgentTurn, Run
from jbrain.models.plan import AgentSessionPlan
from jbrain.models.proposals import Proposal

# How long a Just once on the health statistics or location card waits for the reply it starts.
HEALTH_ONCE_WITHIN = "10 minutes"
# The Just once columns `_claim_once` may name: an allowlist, since it builds its SQL.
_ONCE_COLUMNS = frozenset({"health_once_at", "location_once_at"})
_PREVIEW_LEN = 140  # the resume hint on a chat card; longer is clamped in the UI too


# The makers whose chats are the owner's to talk in, as the database lists them (migration 0347):
# the app, the desk panel, and a scheduled task, whose chat he replies in like any other.
TASK_ORIGIN = "task"
OWNER_ORIGINS = ("pwa", "panel", TASK_ORIGIN)
# The Camera alerts chat (agent/camera_alerts.py, migration 0362): opened by the box for a
# motion wake, never by the owner, so it is in none of the lists above.
CAMERA_ALERT_ORIGIN = "camera_alert"
# The owner's watch (`api/watch_talk.py`): its one rolling jerv-light Watch chat (migration 0375).
WATCH_ORIGIN = "watch"
# The chats whose turns start with the owner typing: where a tool that must not run
# unattended may act.
INTERACTIVE_ORIGINS = ("pwa", "panel")


def search_eligible(
    *,
    agent: str,
    depth: int,
    parent_session_id: object,
    origin: str | None,
    domain_scopes: Iterable[str],
    subject_ids: Sequence[object],
) -> bool:
    """Whether a chat may be found by a later one at all, switch aside: a jerv chat the owner or
    his scheduled task started, reading nothing past `general`. The database decides (the
    `agent_sessions_chat_search` policy, migration 0347); this is the same rule for
    what the app shows and accepts, and a test holds the two together."""
    return (
        agent == "jerv"
        and depth == 0
        and parent_session_id is None
        and origin in OWNER_ORIGINS
        and set(domain_scopes) <= {"general"}
        and not subject_ids
    )


class NotSearchable(ValueError):
    """The search switch was turned on for a chat no other chat may ever find."""


class EngineSessionRescope(ValueError):
    """A re-scope aimed at a session the ENGINE opened (a note conversation). Its scope
    is derived from what it was opened to read, so an owner-facing widening of it is a
    hole, not a preference."""


@dataclass(frozen=True)
class AgentSessionInfo:
    id: str
    title: str
    status: str
    domain_scopes: tuple[str, ...]
    subject_ids: tuple[str, ...]
    created_at: datetime
    last_active_at: datetime
    # The selected agent persona (docs/reference/ASSISTANT.md "Agent selection"). Defaulted so
    # existing callers/tests that predate agent selection resolve to the curator.
    agent: str = "curator"
    # Sub-agent lineage (docs/archive/SUBAGENT_SPAWNING_PLAN.md). A root chat leaves these at
    # their defaults; a spawned child carries its parent + depth + sandbox flag.
    parent_session_id: str | None = None
    depth: int = 0
    no_memory: bool = False
    # List-view metadata (the Chats cards). Populated by `list`; the single-row
    # `get`/`create` paths leave them at their resting defaults — the chat
    # endpoint doesn't need them.
    turn_count: int = 0
    preview: str = ""
    staged_count: int = 0
    # How many direct sub-agent children this chat spawned (the nested-rail count,
    # docs/archive/SUBAGENT_SPAWNING_PLAN.md Wave S4). 0 for a chat that never fanned out.
    subagent_count: int = 0
    # The latest run's status (running | done | error) — lets the nested rail show a
    # child's settled outcome (a failed child renders rose ✕) and the parent roll-up
    # its failed count. None for a chat that has never run.
    last_run_status: str | None = None
    # The last completed turn's context fill + the window it ran against, so reopening
    # the chat restores the context-usage meter at once (token counts aren't in the
    # stored transcript). None until a turn reports usage, or for a pre-feature chat.
    context_tokens: int | None = None
    context_window: int | None = None
    # Each engaged slot's latest fill ({role: {used, window}}); empty until a turn reports one.
    context_slots: dict[str, Any] = field(default_factory=dict)
    # This chat's plan status (not_approved | approved | in_work), for the Chats-card
    # planning badge (JERV_PLANNING_TOOL_PLAN.md). None when the chat has no plan.
    plan_status: str | None = None
    # Where the chat was started (AgentSession.origin; the set is migration 0375's CHECK).
    origin: str | None = None
    # Started from the phone's power-button sheet (AgentSession.from_assistant).
    from_assistant: bool = False
    # A live public share link points at this chat (the Chats row's link glyph). Populated
    # by `list` only.
    shared: bool = False
    # The owner's switch: whether later chats may find this one.
    searchable: bool = False
    # A live Allow for rest of conversation (`app.chat_search_asks`). Populated by `list` only.
    past_chats_allowed: bool = False
    # Kept this many days after the last message, then `retention_action`; None is forever.
    retention_days: int | None = None
    retention_action: str = "archive"
    # When the retention clock last restarted without a message (AgentSession.kept_from).
    kept_from: datetime | None = None
    # The owner said jerv may never ask to search past chats from this chat.
    past_chats_never: bool = False
    # Future tasks (FUTURE_TASKS_PLAN.md): may jerv book work here (ask | yes | never), and do
    # this chat's rows show on the Tasks page.
    future_tasks_policy: str = "yes"
    future_tasks_listed: bool = True
    # Health statistics: may this chat's turns read the tracker's statistics.
    health_stats: bool = False
    # Food log: may this chat's turns read the food log with Health statistics off.
    food_log: bool = True
    # Location for Jerv: may this chat's turns read the owner's own location history.
    location_access: bool = False
    # Read answers aloud: the play button on this chat's answers, and the wall speaking it.
    read_aloud: bool = True
    # Starred by the owner: the Chats list's Favorites tab.
    favorite: bool = False

    @property
    def search_eligible(self) -> bool:
        return search_eligible(
            agent=self.agent,
            depth=self.depth,
            parent_session_id=self.parent_session_id,
            origin=self.origin,
            domain_scopes=self.domain_scopes,
            subject_ids=self.subject_ids,
        )

    @property
    def chat_prompt(self) -> int:
        """The chat's own prompt: its conversation slot's last fill. A plan step runs on the
        scheduled slot with a short brief instead of the chat, so the headline it last wrote
        was that brief's size, not the chat's (70k shown for a 226k chat). The headline is
        the fallback for a chat stored before per-slot fill, or one never on the local pool."""
        fill = self.context_slots.get(SlotRole.INTERACTIVE.value)
        used = fill.get("used") if isinstance(fill, dict) else None
        return used if isinstance(used, int) else (self.context_tokens or 0)


#: What the desk panel's thread is called until it has a name (`api.panel_agent`): shown in the
#: PWA and on the panel, and NOT a name for `is_unnamed` — the owner's panel chats get the same
#: server-made title a PWA chat does.
PANEL_PLACEHOLDER_TITLE = "Desk panel"


def is_unnamed(session: object) -> bool:
    """Whether a chat still waits for its name: no title, or the desk panel's placeholder on a
    panel-started chat whose agent's chats are named (`names_chats`; Minecraft_Dave's are not,
    so his panel chats stay "Desk panel"). An owner's own title is never unnamed."""
    title = str(getattr(session, "title", "")).strip()
    if not title:
        return True
    if getattr(session, "origin", None) != "panel" or title != PANEL_PLACEHOLDER_TITLE:
        return False
    return agent_for(str(getattr(session, "agent", ""))).names_chats


def _info(
    row: AgentSession,
    *,
    turn_count: int = 0,
    preview: str = "",
    staged_count: int = 0,
    subagent_count: int = 0,
    last_run_status: str | None = None,
    plan_status: str | None = None,
    shared: bool = False,
    past_chats_allowed: bool = False,
) -> AgentSessionInfo:
    return AgentSessionInfo(
        id=str(row.id),
        title=row.title,
        status=row.status,
        agent=row.agent,
        parent_session_id=str(row.parent_session_id) if row.parent_session_id else None,
        depth=row.depth,
        no_memory=row.no_memory,
        domain_scopes=tuple(row.domain_scopes),
        subject_ids=tuple(str(s) for s in row.subject_ids),
        created_at=row.created_at,
        last_active_at=row.last_active_at,
        turn_count=turn_count,
        preview=preview,
        staged_count=staged_count,
        subagent_count=subagent_count,
        last_run_status=last_run_status,
        context_tokens=row.context_tokens,
        context_window=row.context_window,
        context_slots=dict(row.context_slots or {}),
        plan_status=plan_status,
        origin=row.origin,
        from_assistant=row.from_assistant,
        shared=shared,
        past_chats_allowed=past_chats_allowed,
        searchable=row.searchable,
        retention_days=row.retention_days,
        retention_action=row.retention_action,
        kept_from=row.kept_from,
        past_chats_never=row.past_chats_never,
        future_tasks_policy=row.future_tasks_policy,
        future_tasks_listed=row.future_tasks_listed,
        health_stats=row.health_stats,
        # Only a chat with a switch of its own (`owners_own_chat`) reads by it: a helper or a
        # debug chat starts with the column's default on but has no switch to turn it off.
        food_log=row.food_log and row.parent_session_id is None and row.origin != "debug",
        location_access=row.location_access,
        read_aloud=row.read_aloud,
        favorite=row.favorite,
    )


#: The retention choices the chat panel's Settings offers (None: forever), as 0340 checks them.
RETENTION_DAYS: frozenset[int | None] = frozenset({None, 7, 30, 90, 365})
RETENTION_ACTIONS = frozenset({"archive", "delete"})


def _unsearchable_past(domain_scopes: Iterable[str]) -> dict[str, bool]:
    """A chat re-scoped past `general` stops being searchable in the same write, and stays that
    way when it is narrowed again until the owner says otherwise."""
    return {} if set(domain_scopes) <= {"general"} else {"searchable": False}


def read_context(principal_id: str, scopes: Sequence[str]) -> SessionContext:
    """The RLS context a session's tools read under: owner identity (so owner-only
    tables stay visible) narrowed to `scopes` via owner_scoped. A health-only
    session physically cannot read a finance row (invariant #4)."""
    return SessionContext(
        principal_id=principal_id,
        principal_kind="owner",
        domain_scopes=tuple(scopes),
        owner_scoped=True,
    )


def outcome_for(
    permission: PermissionClass,
    policy: Mapping[PermissionClass, PolicyOutcome] = DEFAULT_OWNER_POLICY,
) -> PolicyOutcome:
    """What a session does with a tool of this permission class: run it now
    (`direct`), stage a Proposal (`staged`), or refuse it (`denied`). The loop
    consults this before dispatching a tool call."""
    return policy[permission]


# A chat whose retention ran out, as `lapsed` and `apply_lapsed` both read it: a top-level chat
# with a limit, past it counted from the later of its last message and the clock's restart, not
# archived yet unless the policy deletes, and with no reminder still to go off.
_LAPSED = (
    "retention_days IS NOT NULL AND parent_session_id IS NULL"
    " AND GREATEST(last_active_at, kept_from) < now() - make_interval(days => retention_days)"
    " AND (retention_action = 'delete' OR status <> 'archived')"
    " AND NOT EXISTS (SELECT 1 FROM app.chat_reminders r"
    "   WHERE r.session_id = app.agent_sessions.id"
    "     AND r.fired_at IS NULL AND r.canceled_at IS NULL)"
)


def owners_own_chat() -> ColumnElement[bool]:
    """A chat whose switch the owner may turn: a root chat outside the debug console. A helper
    asks through its parent, and a debug chat's turns are the token holder's, not his."""
    return and_(
        AgentSession.parent_session_id.is_(None),
        or_(AgentSession.origin.is_(None), AgentSession.origin != "debug"),
    )


def _uuid_or_none(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


def _health_defaults(agent: str) -> dict[str, bool]:
    """A new chat's health switches by who it talks to (owner, 2026-12-28): Brain holds the
    owner's records, so it reads his statistics too unless he turns them off; Research has the
    web, so it reads none of them, the food log included, until he turns them on or taps a
    card. Any other persona keeps the columns' defaults."""
    if agent == "curator":
        return {"health_stats": True}
    if agent == "jerv":
        return {"food_log": False}
    return {}


class AgentSessionRepo:
    """CRUD for agent sessions, on RLS-scoped sessions. Session management runs as
    the owner (full scope); the read narrowing applies to a session's tool reads,
    not to the session list itself."""

    def __init__(self, maker: async_sessionmaker[AsyncSession]):
        self._maker = maker

    async def create(
        self,
        ctx: SessionContext,
        *,
        domain_scopes: Sequence[str],
        subject_ids: Sequence[str] = (),
        title: str = "",
        agent: str = "curator",
        parent_session_id: str | None = None,
        depth: int = 0,
        no_memory: bool = False,
        origin: str | None = None,
        searchable: bool = False,
        from_assistant: bool = False,
    ) -> AgentSessionInfo:
        async with scoped_session(self._maker, ctx) as session:
            return await self.create_on(
                session,
                ctx,
                domain_scopes=domain_scopes,
                subject_ids=subject_ids,
                title=title,
                agent=agent,
                parent_session_id=parent_session_id,
                depth=depth,
                no_memory=no_memory,
                origin=origin,
                searchable=searchable,
                from_assistant=from_assistant,
            )

    async def create_on(
        self,
        session: AsyncSession,
        ctx: SessionContext,
        *,
        domain_scopes: Sequence[str],
        subject_ids: Sequence[str] = (),
        title: str = "",
        agent: str = "curator",
        parent_session_id: str | None = None,
        depth: int = 0,
        no_memory: bool = False,
        origin: str | None = None,
        searchable: bool = False,
        from_assistant: bool = False,
    ) -> AgentSessionInfo:
        """`create`, on the caller's already-RLS-scoped transaction.

        For a caller that must open a session AND the row that gives it meaning
        atomically: `analysis/converse.py` writes the `note_conversations` row beside
        it, and the note's one-live index can refuse that row. In two transactions a
        refusal strands the session — an empty thread in the owner's chat list that
        only a compensating delete removes, and that delete can itself fail. Here the
        rollback takes both."""
        row = AgentSession(
            principal_id=uuid.UUID(ctx.principal_id),
            title=title,
            agent=agent,
            parent_session_id=uuid.UUID(parent_session_id) if parent_session_id else None,
            depth=depth,
            no_memory=no_memory,
            origin=origin,
            from_assistant=from_assistant,
            searchable=searchable
            and search_eligible(
                agent=agent,
                depth=depth,
                parent_session_id=parent_session_id,
                origin=origin,
                domain_scopes=domain_scopes,
                subject_ids=subject_ids,
            ),
            domain_scopes=list(domain_scopes),
            subject_ids=[uuid.UUID(s) for s in subject_ids],
            **_health_defaults(agent),
        )
        session.add(row)
        await session.flush()
        await session.refresh(row)
        return _info(row)

    async def set_domain_scopes(
        self, session: AsyncSession, session_id: str, domain_scopes: Sequence[str]
    ) -> None:
        """Re-stamp a session's domain scopes, on the caller's already-scoped
        transaction.

        `domain_scopes` is an RLS NARROWING, not a label: `read_context` builds an
        owner-scoped context from it and `api/agent.py` reads it off the row for the
        owner's reply turn. It is fixed at creation, which is right while a session is
        about one thing — and a NOTE conversation is reopened for the note's next
        reading (`analysis/converse.py`), so if the note's domain moved in between, the
        stamp is stale. Before conversations were resumable every re-read minted a fresh
        session and the staleness could not arise; this is what replaces that.

        Deliberately narrow: no `title`, no `agent`, nothing else. The only thing that
        goes stale across a resume is the firewall stamp, and a general-purpose session
        mutator is a bigger door than this needs."""
        await session.execute(
            update(AgentSession)
            .where(AgentSession.id == uuid.UUID(session_id))
            .values(domain_scopes=list(domain_scopes), **_unsearchable_past(domain_scopes))
        )

    async def list(self, ctx: SessionContext, only: str | None = None) -> list[AgentSessionInfo]:
        # `only` narrows it to one chat, carrying the same counts: a notification's tap opens
        # its chat from that, not from the whole list, which at thousands of chats takes seconds.
        # Each card carries its turn count, a resume preview (the latest turn,
        # clamped), and how many Proposals it has staged — three correlated
        # subqueries so the list is one round-trip, all under the owner's RLS.
        turn_count = (
            select(func.count())
            .select_from(AgentTurn)
            .where(AgentTurn.session_id == AgentSession.id, AgentTurn.role == "user")
            .scalar_subquery()
        )
        preview = (
            select(func.left(AgentTurn.content, _PREVIEW_LEN))
            .where(AgentTurn.session_id == AgentSession.id)
            .order_by(AgentTurn.seq.desc())
            .limit(1)
            .scalar_subquery()
        )
        staged_count = (
            select(func.count())
            .select_from(Proposal)
            .where(Proposal.session_id == AgentSession.id, Proposal.status == "staged")
            .scalar_subquery()
        )
        # Direct sub-agent children, for the nested-rail count (Wave S4). A self-join
        # via an alias so the inner count correlates on the outer row's id.
        child = aliased(AgentSession)
        subagent_count = (
            select(func.count())
            .select_from(child)
            .where(child.parent_session_id == AgentSession.id)
            .scalar_subquery()
        )
        # The latest run's status, so the nested rail can show a child's settled
        # outcome (done vs error) and the parent its failed roll-up.
        last_run_status = (
            select(Run.status)
            .where(Run.session_id == AgentSession.id)
            .order_by(Run.started_at.desc())
            .limit(1)
            .scalar_subquery()
        )
        # This chat's plan status, for the Chats-card planning badge — one more
        # correlated subquery (NULL when the chat has no plan row). A conversation may hold
        # MANY plans (migration 0158), so this MUST resolve the ACTIVE (latest-created) one —
        # a bare scalar subquery over multiple rows would raise "more than one row returned by
        # a subquery" and 500 the whole Chats list. Ordering mirrors PlanRepo._active_select.
        plan_status = (
            select(AgentSessionPlan.status)
            .where(AgentSessionPlan.session_id == AgentSession.id)
            .order_by(AgentSessionPlan.created_at.desc(), AgentSessionPlan.plan_id.desc())
            .limit(1)
            .scalar_subquery()
        )
        # Whether a live public share link points at this chat (migration 0238). The links
        # table has no ORM model; a lightweight table construct keeps this one round-trip.
        links = table(
            "chat_share_links",
            column("session_id"),
            column("revoked_at"),
            schema="app",
        )
        shared = (
            exists()
            .where(links.c.session_id == AgentSession.id, links.c.revoked_at.is_(None))
            .correlate(AgentSession)
        )
        asks = table(
            "chat_search_asks",
            column("session_id"),
            column("answer"),
            column("ended_at"),
            schema="app",
        )
        past_chats_allowed = (
            exists()
            .where(
                asks.c.session_id == AgentSession.id,
                asks.c.answer == "chat",
                asks.c.ended_at.is_(None),
            )
            .correlate(AgentSession)
        )
        async with scoped_session(self._maker, ctx) as session:
            query = select(
                AgentSession,
                turn_count,
                preview,
                staged_count,
                subagent_count,
                last_run_status,
                plan_status,
                shared,
                past_chats_allowed,
            ).order_by(AgentSession.last_active_at.desc())
            if only is not None:
                try:
                    query = query.where(AgentSession.id == uuid.UUID(only))
                except ValueError:
                    return []
            rows = await session.execute(query)
            return [
                _info(
                    row,
                    turn_count=tc,
                    preview=pv or "",
                    staged_count=sc,
                    subagent_count=kc,
                    last_run_status=rs,
                    plan_status=ps,
                    shared=bool(sh),
                    past_chats_allowed=bool(pa),
                )
                for row, tc, pv, sc, kc, rs, ps, sh, pa in rows
            ]

    async def get(self, ctx: SessionContext, session_id: str) -> AgentSessionInfo | None:
        async with scoped_session(self._maker, ctx) as session:
            row = await session.get(AgentSession, uuid.UUID(session_id))
            return _info(row) if row is not None else None

    async def titles(self, ctx: SessionContext, session_ids: Iterable[str]) -> dict[str, str]:
        """Each id's chat title, in one read on the caller's RLS scope. An id that is not a
        uuid, or no chat the caller can see, is left out."""
        asked: dict[uuid.UUID, list[str]] = {}
        for sid in session_ids:
            with contextlib.suppress(ValueError):
                asked.setdefault(uuid.UUID(sid), []).append(sid)
        if not asked:
            return {}
        async with scoped_session(self._maker, ctx) as session:
            rows = await session.execute(
                select(AgentSession.id, AgentSession.title).where(AgentSession.id.in_(asked))
            )
            # Keyed by the id as asked, however it was spelled.
            return {sid: title for found, title in rows.all() for sid in asked[found]}

    async def children(self, ctx: SessionContext, session_id: str) -> set[str]:
        """The ids of the sub-agents a chat started directly, on the caller's RLS scope."""
        async with scoped_session(self._maker, ctx) as session:
            rows = await session.execute(
                select(AgentSession.id).where(
                    AgentSession.parent_session_id == uuid.UUID(session_id)
                )
            )
            return {str(r) for (r,) in rows.all()}

    async def helpers(self, ctx: SessionContext, session_id: str) -> Sequence[AgentSessionInfo]:
        """The sub-agents a chat started directly, oldest first, on the caller's RLS scope: the
        helpers of its earlier turns jerv may restart (`reopen`)."""
        async with scoped_session(self._maker, ctx) as session:
            rows = await session.scalars(
                select(AgentSession)
                .where(AgentSession.parent_session_id == uuid.UUID(session_id))
                .order_by(AgentSession.created_at, AgentSession.id)
            )
            return [_info(r) for r in rows.all()]

    async def touch(self, ctx: SessionContext, session_id: str) -> None:
        """Mark a session active now — drives the Sessions-page ordering."""
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                update(AgentSession)
                .where(AgentSession.id == uuid.UUID(session_id))
                .values(last_active_at=datetime.now(UTC))
            )

    async def end(self, ctx: SessionContext, session_id: str) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                update(AgentSession)
                .where(AgentSession.id == uuid.UUID(session_id))
                .values(status="ended")
            )

    async def set_status(self, ctx: SessionContext, session_id: str, status: str) -> None:
        """Flip a session's lifecycle status (archived ⇄ active) — archiving tidies a
        chat out of the live list without deleting it or its transcript. Bringing one back
        restarts its retention clock, or the sweep would archive it again within the hour."""
        restart = {"kept_from": func.now()} if status == "active" else {}
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                update(AgentSession)
                .where(AgentSession.id == uuid.UUID(session_id))
                .values(status=status, **restart)
            )

    async def set_scopes(
        self, ctx: SessionContext, session_id: str, domain_scopes: Sequence[str]
    ) -> None:
        """Re-scope a session after start (owner-only — the endpoint is owner-gated,
        and RLS still enforces the firewall per query). Scope is a rail the owner
        nudges, not a gate frozen at creation (docs/reference/ASSISTANT.md "Sessions").

        NOT for an ENGINE-OPENED persona. The engine-only split closed session
        *creation* — nothing can `POST /sessions {"agent":"note_ingest"}` — but this
        route was left ungated on persona, so it would happily rewrite the scopes of a
        note conversation the owner never started: a graph-WRITE persona whose scope is
        derived from its note (`converse.note_read_scopes`, plan constraint 2), widened
        from outside to whatever an owner-authenticated request asks for. Refused here
        rather than in the route so every caller is covered
        (docs/plans/AGENT_INGEST_CONVERSATION_PLAN.md W3)."""
        async with scoped_session(self._maker, ctx) as session:
            agent = (
                await session.execute(
                    select(AgentSession.agent).where(AgentSession.id == uuid.UUID(session_id))
                )
            ).scalar_one_or_none()
            if agent in ENGINE_ONLY_PERSONAS:
                raise EngineSessionRescope(
                    f"{agent!r} sessions are opened by the engine and scoped by what they read;"
                    " they cannot be re-scoped"
                )
            await session.execute(
                update(AgentSession)
                .where(AgentSession.id == uuid.UUID(session_id))
                .values(domain_scopes=list(domain_scopes), **_unsearchable_past(domain_scopes))
            )
            # Results read under the old scope must never replay into the new one
            # (docs/plans/TOOL_RESULT_REPLAY_PLAN.md): every turn so far replays stubs.
            await self._raise_replay_floor(
                session,
                session_id,
                select(func.coalesce(func.max(AgentTurn.seq), 0) + 1)
                .where(AgentTurn.session_id == uuid.UUID(session_id))
                .scalar_subquery(),
            )

    async def replay_floor(self, ctx: SessionContext, session_id: str) -> int:
        """The first turn seq whose tool results still replay in full; 0 for none stubbed."""
        async with scoped_session(self._maker, ctx) as session:
            floor = (
                await session.execute(
                    select(AgentSession.replay_floor_seq).where(
                        AgentSession.id == uuid.UUID(session_id)
                    )
                )
            ).scalar_one_or_none()
        return int(floor or 0)

    async def advance_replay_floor(self, ctx: SessionContext, session_id: str, seq: int) -> None:
        """Move the replay boundary to `seq`, never back: a boundary that moved backward would
        re-expand old results and break the prompt cache it exists to keep."""
        async with scoped_session(self._maker, ctx) as session:
            await self._raise_replay_floor(session, session_id, seq)

    @staticmethod
    async def _raise_replay_floor(session: AsyncSession, session_id: str, seq: object) -> None:
        await session.execute(
            update(AgentSession)
            .where(AgentSession.id == uuid.UUID(session_id))
            .values(replay_floor_seq=func.greatest(AgentSession.replay_floor_seq, seq))
        )

    async def set_searchable(self, ctx: SessionContext, session_id: str, on: bool) -> None:
        """Let later chats find this one, or bar it. Raises `NotSearchable` for a chat that may
        never be found; barring always works."""
        async with scoped_session(self._maker, ctx) as session:
            row = await session.get(AgentSession, uuid.UUID(session_id), with_for_update=True)
            if row is None:
                return
            if on and not _info(row).search_eligible:
                raise NotSearchable("other chats can't search this one")
            row.searchable = on

    async def set_retention(
        self, ctx: SessionContext, session_id: str, days: int | None, action: str
    ) -> None:
        """How long the chat is kept after its last message (None: forever) and what then
        happens to it. The clock restarts now, so a new policy never acts on an old chat at once.
        Raises `ValueError` for a choice Settings doesn't offer."""
        if days not in RETENTION_DAYS or action not in RETENTION_ACTIONS:
            raise ValueError(
                "keep a chat forever, or 7, 30, 90 or 365 days, then archive or delete"
            )
        if days is None:
            # Forever forgets a Delete, so a later limit starts from Archive, never a hidden one.
            action = "archive"
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                update(AgentSession)
                .where(AgentSession.id == uuid.UUID(session_id))
                .values(retention_days=days, retention_action=action, kept_from=func.now())
            )

    async def _update_own_chat(
        self, ctx: SessionContext, session_id: str, **values: object
    ) -> bool:
        """One write to the owner's own chat row. False: no such chat, or a helper or debug chat
        (`owners_own_chat`)."""
        sid = _uuid_or_none(session_id)
        if sid is None:
            return False
        async with scoped_session(self._maker, ctx) as session:
            done = await session.execute(
                update(AgentSession)
                .where(AgentSession.id == sid, owners_own_chat())
                .values(**values)
                .returning(AgentSession.id)
            )
            return done.first() is not None

    async def _claim_once(self, ctx: SessionContext, session_id: str, column: str) -> bool:
        """Spend a Just once on this turn: one write, so two turns can't share it. A pass
        older than `HEALTH_ONCE_WITHIN` (the app closed before its reply) is cleared unused."""
        if column not in _ONCE_COLUMNS:
            raise ValueError(f"not a Just once column: {column}")
        if _uuid_or_none(session_id) is None:
            return False
        async with scoped_session(self._maker, ctx) as session:
            # The old value, locked, then cleared in the same transaction: RETURNING would
            # only give back the NULL just written.
            fresh = (
                await session.execute(
                    text(
                        f"SELECT {column} > now() - interval"
                        f" '{HEALTH_ONCE_WITHIN}' FROM app.agent_sessions"
                        f" WHERE id = CAST(:sid AS uuid) AND {column} IS NOT NULL"
                        " FOR UPDATE"
                    ),
                    {"sid": session_id},
                )
            ).scalar_one_or_none()
            if fresh is None:
                return False
            await session.execute(
                text(
                    f"UPDATE app.agent_sessions SET {column} = NULL WHERE id = CAST(:sid AS uuid)"
                ),
                {"sid": session_id},
            )
            return bool(fresh)

    async def set_health_stats(self, ctx: SessionContext, session_id: str, on: bool) -> bool:
        """The chat's Health statistics switch. Off also drops a Just once not yet claimed, so
        a pass given before the owner switched it off never reads after."""
        return await self._update_own_chat(ctx, session_id, health_stats=on, health_once_at=None)

    async def grant_health_once(self, ctx: SessionContext, session_id: str) -> bool:
        """The owner's Just once: the next reply in this chat may read the statistics."""
        return await self._update_own_chat(ctx, session_id, health_once_at=func.now())

    async def drop_health_once(self, ctx: SessionContext, session_id: str) -> bool:
        """A Just once whose reply never started (the chat was busy): cleared, so a later turn
        doesn't read under a pass the owner gave for that reply."""
        return await self._update_own_chat(ctx, session_id, health_once_at=None)

    async def claim_health_once(self, ctx: SessionContext, session_id: str) -> bool:
        return await self._claim_once(ctx, session_id, "health_once_at")

    async def set_food_log(self, ctx: SessionContext, session_id: str, on: bool) -> bool:
        """The chat's Food log switch. No Just once of its own: the health card's covers it."""
        return await self._update_own_chat(ctx, session_id, food_log=on)

    async def set_read_aloud(self, ctx: SessionContext, session_id: str, on: bool) -> bool:
        """The chat's Read answers aloud switch (it moved here from Server settings → Voice)."""
        return await self._update_own_chat(ctx, session_id, read_aloud=on)

    async def set_favorite(self, ctx: SessionContext, session_id: str, on: bool) -> bool:
        """Star or unstar a chat from its Chats row. A helper is listed under its parent and a
        debug chat is the token holder's, so neither takes a star (`owners_own_chat`)."""
        return await self._update_own_chat(ctx, session_id, favorite=on)

    async def set_location_access(self, ctx: SessionContext, session_id: str, on: bool) -> bool:
        """The chat's Location switch, the health one's twin: off drops an unclaimed Just once."""
        return await self._update_own_chat(
            ctx, session_id, location_access=on, location_once_at=None
        )

    async def grant_location_once(self, ctx: SessionContext, session_id: str) -> bool:
        return await self._update_own_chat(ctx, session_id, location_once_at=func.now())

    async def drop_location_once(self, ctx: SessionContext, session_id: str) -> bool:
        return await self._update_own_chat(ctx, session_id, location_once_at=None)

    async def claim_location_once(self, ctx: SessionContext, session_id: str) -> bool:
        return await self._claim_once(ctx, session_id, "location_once_at")

    async def set_past_chats_never(self, ctx: SessionContext, session_id: str, on: bool) -> None:
        """Bar jerv from asking to search past chats here, or lift the bar. Barring also ends
        every ask still open (a grant, one waiting, a one-reply Allow mid-search), in the same
        write and under the chat's lock as Stop takes it, so nothing given before the Never
        outlives it."""
        async with scoped_session(self._maker, ctx) as session:
            if not await lock_chat(session, session_id):
                return
            await session.execute(
                update(AgentSession)
                .where(AgentSession.id == uuid.UUID(session_id))
                .values(past_chats_never=on)
            )
            if on:
                await session.execute(
                    text(
                        "UPDATE app.chat_search_asks SET ended_at = now()"
                        " WHERE session_id = CAST(:sid AS uuid) AND ended_at IS NULL"
                    ),
                    {"sid": session_id},
                )

    async def set_future_tasks(
        self,
        ctx: SessionContext,
        session_id: str,
        *,
        policy: str | None = None,
        listed: bool | None = None,
    ) -> None:
        """The Settings tab's two future-task controls: whether jerv may schedule work here
        (`ask`, `yes` or `never`) and whether its tasks show on the Tasks page. A field left
        None is left alone. Neither touches a task already booked: Never takes the tool away
        and refuses an approval, and a hidden chat's tasks still run and still count."""
        values: dict[str, object] = {}
        if policy is not None:
            if policy not in ("ask", "yes", "never"):
                raise ValueError(f"unknown future-task policy: {policy!r}")
            values["future_tasks_policy"] = policy
        if listed is not None:
            values["future_tasks_listed"] = listed
        if not values:
            return
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                update(AgentSession)
                .where(AgentSession.id == uuid.UUID(session_id))
                .values(**values)
            )

    async def lapsed(self, ctx: SessionContext) -> Sequence[tuple[str, str]]:
        """Top-level chats whose retention ran out: `(id, action)`, archive only for one not
        archived yet. A sub agent goes with its parent, never on its own clock, and a chat with
        a reminder still to go off waits for it."""
        async with scoped_session(self._maker, ctx) as session:
            rows = await session.execute(
                text(f"SELECT id::text, retention_action FROM app.agent_sessions WHERE {_LAPSED}")
            )
            return [(r[0], r[1]) for r in rows]

    async def apply_lapsed(self, ctx: SessionContext, session_id: str) -> str | None:
        """Archive or delete one chat if it is still lapsed now, in one statement, so a message,
        a Forever, an unarchive or a reminder that landed since `lapsed` read it keeps the chat.
        What was done ("archive" / "delete"), or None when the chat was kept."""
        params = {"sid": session_id}
        async with scoped_session(self._maker, ctx) as session:
            gone = await session.execute(
                text(
                    "DELETE FROM app.agent_sessions WHERE id = CAST(:sid AS uuid)"
                    f" AND retention_action = 'delete' AND {_LAPSED} RETURNING id"
                ),
                params,
            )
            if gone.first() is not None:
                return "delete"
            archived = await session.execute(
                text(
                    "UPDATE app.agent_sessions SET status = 'archived'"
                    " WHERE id = CAST(:sid AS uuid)"
                    f" AND retention_action = 'archive' AND {_LAPSED} RETURNING id"
                ),
                params,
            )
            return "archive" if archived.first() is not None else None

    async def rename(self, ctx: SessionContext, session_id: str, title: str) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                update(AgentSession)
                .where(AgentSession.id == uuid.UUID(session_id))
                .values(title=title)
            )

    async def rename_if_unnamed(self, ctx: SessionContext, session_id: str, title: str) -> bool:
        """Name a chat only while it is still unnamed (`is_unnamed`), in one statement, so a
        title written in the background never overwrites a name the owner gave meanwhile.
        Whether it renamed."""
        async with scoped_session(self._maker, ctx) as session:
            row = await session.get(AgentSession, uuid.UUID(session_id))
            if row is None or not is_unnamed(row):
                return False
            result = await session.execute(
                update(AgentSession)
                .where(
                    AgentSession.id == uuid.UUID(session_id),
                    AgentSession.title == row.title,
                )
                .values(title=title)
            )
        return bool(getattr(result, "rowcount", 0))

    async def record_context(
        self,
        ctx: SessionContext,
        session_id: str,
        tokens: int | None,
        window: int,
        slots: Mapping[str, SlotFill] | None = None,
    ) -> None:
        """Persist the just-finished turn's context fill (`tokens` = its fullest step's
        prompt + output) and the `window` it ran against, so the meter restores when the
        chat is reopened. `slots` is the turn's per-slot fill (`SlotUsageTally`), merged over
        the stored map so a slot this turn skipped keeps its last figure. Best-effort at the
        call site — it must never block settling a turn (the transcript is the source of
        truth; this is only the meter's seed). `tokens` None keeps the stored headline and its
        window: a plan step's fill is not the chat's prompt, and the chat may run on another."""
        values: dict[str, Any] = {}
        if tokens is not None:
            values = {"context_tokens": tokens, "context_window": window}
        if slots:
            values["context_slots"] = AgentSession.context_slots.op("||")(
                cast({k: dict(v) for k, v in slots.items()}, JSONB)
            )
        if not values:
            return
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                update(AgentSession)
                .where(AgentSession.id == uuid.UUID(session_id))
                .values(**values)
            )

    async def delete(self, ctx: SessionContext, session_id: str) -> None:
        """Remove the session; the run log and transcript cascade with it."""
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                delete(AgentSession).where(AgentSession.id == uuid.UUID(session_id))
            )
