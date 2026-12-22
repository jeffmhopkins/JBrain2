"""Agent sessions API: start and list the capability records that scope a Full
Brain chat (docs/reference/ASSISTANT.md "Session capabilities").

Owner-only. A session selects a read scope (domains × subjects); /chat then runs
its tools narrowed to that scope via the owner_scoped firewall. Managing sessions
runs as the full-scope owner — the narrowing applies to a session's tool reads,
not to the session list.
"""

import asyncio
import contextlib
import dataclasses
import difflib
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, cast

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import AwareDatetime, BaseModel, Field, model_validator

from jbrain import model_calls
from jbrain.agent import chat_shares, context_view
from jbrain.agent.agents import DEFAULT_AGENT, OWNER_AGENTS, is_owner_agent
from jbrain.agent.artifact_labels import (
    MAX_KEY,
    MAX_NAME,
    MAX_NOTE,
    ArtifactLabelRepo,
    Label,
    LabelConflict,
    load_crew,
)
from jbrain.agent.chat_media import ChatMediaReaper
from jbrain.agent.kept_artifacts import can_keep
from jbrain.agent.remindertools import Reminder, ReminderRepo
from jbrain.agent.session import (
    AgentSessionInfo,
    AgentSessionRepo,
    EngineSessionRescope,
    NotSearchable,
)
from jbrain.agent.transcript_store import AgentTranscript, TurnRecord
from jbrain.api.chat_search import could_ask, may_ask, searching
from jbrain.api.deps import PrincipalDep, owner_only
from jbrain.api.notes import ctx_for
from jbrain.db.session import scoped_session
from jbrain.llm import engine as engines
from jbrain.llm import kv_prefix, local_catalog, slot_roles
from jbrain.llm.router import box_default_spec, spec_on_engine
from jbrain.models.pad import OWNER_SCOPE, PadEntry, PadError, PadRepo

log = structlog.get_logger()

router = APIRouter(prefix="/sessions", dependencies=[Depends(owner_only)])


def get_agent_sessions(request: Request) -> AgentSessionRepo:
    return cast(AgentSessionRepo, request.app.state.agent_sessions)


def get_agent_transcript(request: Request) -> AgentTranscript:
    return cast(AgentTranscript, request.app.state.agent_transcript)


class SessionCreate(BaseModel):
    # The selected read scope: domain codes the session may read. Empty means the
    # owner's default — but the UI always sends an explicit, least-privilege set.
    domain_scopes: list[str] = Field(default_factory=list)
    subject_ids: list[str] = Field(default_factory=list)
    title: str = ""
    # The selected agent persona (docs/reference/ASSISTANT.md "Agent selection"); validated
    # against the closed set before it is stored.
    agent: str = DEFAULT_AGENT
    # Whether later chats may search this one. Only a jerv chat within `general` can be
    # (`search_eligible`); for any other it is stored off.
    searchable: bool = True


class SessionOut(BaseModel):
    id: str
    title: str
    status: str
    agent: str
    domain_scopes: list[str]
    subject_ids: list[str]
    created_at: datetime
    last_active_at: datetime
    # Chats-card metadata (0/"" outside the list view).
    turn_count: int = 0
    preview: str = ""
    staged_count: int = 0
    # Sub-agent nesting (docs/archive/SUBAGENT_SPAWNING_PLAN.md Wave S4): a child carries its
    # parent's id (so the PWA nests it and drops it from top-level bucketing); a
    # parent carries how many direct children it spawned (the rail count).
    parent_session_id: str | None = None
    subagent_count: int = 0
    # The latest run's status (running | done | error) — drives the nested rail's
    # per-child outcome glyph and the parent's failed roll-up.
    last_run_status: str | None = None
    # The last completed turn's context fill + window, so the composer's context-usage
    # meter restores when the owner reopens a chat (null until a turn reports usage).
    context_tokens: int | None = None
    context_window: int | None = None
    # Each KV slot the chat engaged → its latest {used, window}: the meter's tap-to-expand list.
    context_slots: dict[str, dict[str, int]] = Field(default_factory=dict)
    # This chat's plan status (not_approved | approved | in_work), for the Chats-card
    # planning badge; null when the chat has no plan (JERV_PLANNING_TOOL_PLAN.md).
    plan_status: str | None = None
    # A live public share link points at this chat (the Chats row's link glyph).
    shared: bool = False
    # Whether later chats may search this one, and whether they ever could: the app draws the
    # switch and the barred mark only where `search_eligible`.
    searchable: bool = False
    search_eligible: bool = False
    # Jerv may ask here to search past chats (the app's pill shows on these).
    can_search_chats: bool = False
    # An Allow for rest of conversation is on: this chat may search past chats until Stop.
    past_chats_allowed: bool = False
    # A chat jerv could ask in, and whether the owner said Never for it: Settings shows the
    # Never switch on every chat that could ask, so a Never can be lifted.
    could_search_chats: bool = False
    past_chats_never: bool = False
    # Kept this many days after the last message, then archived or deleted; null is forever.
    retention_days: int | None = None
    retention_action: Literal["archive", "delete"] = "archive"
    # When the sweep next acts on it, counted as `lapsed` counts it; null while kept forever.
    retention_due_at: datetime | None = None
    # Reminders still to run here and the soonest one's time: the Chats row's and the top
    # bar's timer chip (list view only).
    reminder_count: int = 0
    next_reminder_at: datetime | None = None


def retention_due_at(info: AgentSessionInfo) -> datetime | None:
    if info.retention_days is None:
        return None
    start = max(info.last_active_at, info.kept_from or info.last_active_at)
    return start + timedelta(days=info.retention_days)


def session_out(info: AgentSessionInfo) -> SessionOut:
    return SessionOut(
        id=info.id,
        title=info.title,
        status=info.status,
        agent=info.agent,
        domain_scopes=list(info.domain_scopes),
        subject_ids=list(info.subject_ids),
        created_at=info.created_at,
        last_active_at=info.last_active_at,
        turn_count=info.turn_count,
        preview=info.preview,
        staged_count=info.staged_count,
        parent_session_id=info.parent_session_id,
        subagent_count=info.subagent_count,
        last_run_status=info.last_run_status,
        context_tokens=info.context_tokens,
        context_window=info.context_window,
        context_slots=info.context_slots,
        plan_status=info.plan_status,
        shared=info.shared,
        can_search_chats=may_ask(info),
        past_chats_allowed=info.past_chats_allowed,
        could_search_chats=could_ask(info),
        past_chats_never=info.past_chats_never,
        retention_days=info.retention_days,
        retention_action=cast(Literal["archive", "delete"], info.retention_action),
        retention_due_at=retention_due_at(info),
        searchable=info.searchable,
        search_eligible=info.search_eligible,
    )


@router.post("")
async def create_session(
    request: Request, principal: PrincipalDep, body: SessionCreate
) -> SessionOut:
    if not is_owner_agent(body.agent):
        raise HTTPException(
            status_code=422, detail=f"unknown agent: {body.agent!r} (one of {sorted(OWNER_AGENTS)})"
        )
    repo = get_agent_sessions(request)
    info = await repo.create(
        ctx_for(principal),
        domain_scopes=body.domain_scopes,
        subject_ids=body.subject_ids,
        title=body.title,
        agent=body.agent,
        # The panel's Recent list (`api.panel_convo`) shows the chats started here.
        origin="pwa",
        searchable=body.searchable,
    )
    # The owner's default for new chats, set in Settings; forever unless he chose otherwise.
    store = getattr(request.app.state, "settings_store", None)
    if store is not None:
        days, action = await store.chat_retention_default(ctx_for(principal))
        if days is not None:
            await repo.set_retention(ctx_for(principal), info.id, days, action)
            info = dataclasses.replace(info, retention_days=days, retention_action=action)
    return session_out(info)


@router.get("")
async def list_sessions(request: Request, principal: PrincipalDep) -> list[SessionOut]:
    repo = get_agent_sessions(request)
    ctx = ctx_for(principal)
    out = [session_out(i) for i in await repo.list(ctx)]
    timers = await _reminders(request).summary(ctx)
    for s in out:
        if s.id in timers:
            s.reminder_count, s.next_reminder_at = timers[s.id]
    return out


class SessionPatch(BaseModel):
    # A field left out is left alone. `retention_days` null is forever, so it counts as given
    # when it is in the body at all; `retention_action` goes with it.
    title: str | None = None
    searchable: bool | None = None
    past_chats_never: bool | None = None
    retention_days: int | None = None
    retention_action: Literal["archive", "delete"] | None = None


@router.patch("/{session_id}")
async def update_session(
    request: Request, principal: PrincipalDep, session_id: str, body: SessionPatch
) -> Response:
    """Rename a chat, or let later chats search it or not. The switch goes first: a refused one
    (422, a chat no other may ever search) renames nothing."""
    ctx = ctx_for(principal)
    repo = get_agent_sessions(request)
    if body.searchable is not None:
        try:
            await repo.set_searchable(ctx, session_id, body.searchable)
        except NotSearchable as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    if "retention_days" in body.model_fields_set or body.retention_action is not None:
        current = await repo.get(ctx, session_id)
        if current is None:
            raise HTTPException(status_code=404, detail="no such chat")
        days = (
            body.retention_days
            if "retention_days" in body.model_fields_set
            else current.retention_days
        )
        # Forever forgets a delete, so a later limit starts from Archive, never a hidden Delete.
        action = body.retention_action or (current.retention_action if days else "archive")
        try:
            await repo.set_retention(ctx, session_id, days, action)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    if body.past_chats_never is not None:
        await repo.set_past_chats_never(ctx, session_id, body.past_chats_never)
    if body.title is not None:
        await repo.rename(ctx, session_id, body.title)
    return Response(status_code=204)


class SessionRescope(BaseModel):
    domain_scopes: list[str]


@router.post("/{session_id}/scope")
async def rescope_session(
    request: Request, principal: PrincipalDep, session_id: str, body: SessionRescope
) -> Response:
    """Adjust a chat's read scope after start — owner-only; RLS still enforces the
    firewall on every query the session's tools run.

    A session the ENGINE opened (a note conversation) is refused: its scope comes from
    the note it reads, and it holds graph-write tools (409, not 404 — the session exists
    and the owner may read it; only this verb does not apply to it)."""
    ctx = ctx_for(principal)
    before = await get_agent_sessions(request).get(ctx, session_id)
    if before is not None and (
        any(d != "general" for d in before.domain_scopes) or before.subject_ids
    ):
        # Its history may carry what the old scope let it read: never on disk, even once the
        # scope narrows to `general` (FLASH_NEXT F4c). Recorded before the change lands, under
        # the canonical id the chat keys its conversation on.
        await _exclude_from_disk(request, ctx, str(before.id))
    try:
        await get_agent_sessions(request).set_scopes(ctx, session_id, body.domain_scopes)
    except EngineSessionRescope as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    # A conversation's saved slot state on disk was judged against its OLD scope; any change
    # drops it (the next turn re-judges under the new one).
    await _forget_disk_conversation(request, _canonical_id(before, session_id))
    return Response(status_code=204)


@router.post("/{session_id}/archive")
async def archive_session(request: Request, principal: PrincipalDep, session_id: str) -> Response:
    """Tidy a chat out of the live list without deleting it (status → archived)."""
    await get_agent_sessions(request).set_status(ctx_for(principal), session_id, "archived")
    return Response(status_code=204)


@router.post("/{session_id}/unarchive")
async def unarchive_session(request: Request, principal: PrincipalDep, session_id: str) -> Response:
    """Restore an archived chat to the live list (status → active)."""
    await get_agent_sessions(request).set_status(ctx_for(principal), session_id, "active")
    return Response(status_code=204)


@router.delete("/{session_id}")
async def delete_session(request: Request, principal: PrincipalDep, session_id: str) -> Response:
    """Delete a session; its runs and transcript cascade with it — and so does any slot
    state the disk prompt cache saved for it (FLASH_NEXT F4c), and the pictures, tracks and
    videos it made that nothing keeps (`chat_media`)."""
    ctx = ctx_for(principal)
    before = await get_agent_sessions(request).get(ctx, session_id)
    media = _media(request) if before is not None else None
    # Read while the chat stands: its Keep tags and its crew go with it.
    plan = await media.plan(ctx, session_id) if media is not None else None
    # What he tagged Keep goes to the Kept shelf first; a copy that fails raises, so nothing
    # kept is deleted unsaved.
    kept = getattr(request.app.state, "kept_artifacts", None)
    saved = await kept.save_from_chat(ctx, session_id) if kept and before else []
    try:
        await get_agent_sessions(request).delete(ctx, session_id)
    except Exception:
        # The chat stays, so its copies would be strays on the shelf.
        if saved and kept is not None:
            await kept.remove(ctx, saved)
        raise
    if media is not None and plan is not None:
        service = getattr(request.app.state, "video_render", None)
        try:
            await media.apply(ctx, plan, service.cancel if service is not None else None)
        except Exception:
            # The chat is gone either way; what's left is only disk to reclaim, never a 500.
            log.exception("chat_media.apply_failed", session_id=session_id)
    await _forget_disk_conversation(request, _canonical_id(before, session_id))
    return Response(status_code=204)


def _media(request: Request) -> ChatMediaReaper | None:
    return getattr(request.app.state, "chat_media", None)


class DeletePreviewOut(BaseModel):
    kept: int
    images: int
    tracks: int
    videos: int


@router.get("/{session_id}/delete-preview")
async def delete_preview(
    request: Request, principal: PrincipalDep, session_id: str
) -> DeletePreviewOut:
    """What the delete prompt says before he confirms: how many artifacts move to Kept, and
    how many pictures, tracks and videos go with the chat."""
    ctx = ctx_for(principal)
    if await get_agent_sessions(request).get(ctx, session_id) is None:
        raise HTTPException(status_code=404, detail="session not found")
    media = _media(request)
    plan = await media.plan(ctx, session_id) if media is not None else None
    return DeletePreviewOut(
        kept=plan.kept if plan else 0,
        images=plan.count("generated_images") if plan else 0,
        tracks=plan.count("generated_music") if plan else 0,
        videos=plan.count("generated_videos") if plan else 0,
    )


def _canonical_id(info: AgentSessionInfo | None, raw: str) -> str:
    """The id the chat keys its disk conversation on (`str(session.id)`), whatever case or form
    the route was called with — a forget under another spelling would miss its files."""
    if info is not None:
        return str(info.id)
    try:
        return str(uuid.UUID(raw))
    except ValueError:
        return raw


async def _exclude_from_disk(request: Request, ctx: Any, session_id: str) -> None:
    store = getattr(request.app.state, "settings_store", None)
    if store is None:
        return
    await store.exclude_llm_kv_conversation(ctx, session_id)


async def _forget_disk_conversation(request: Request, session_id: str) -> None:
    store = getattr(request.app.state, "kv_prefix", None)
    if store is None:
        return
    try:
        await store.forget_conversation(session_id)
    except Exception:  # noqa: BLE001 — the session change already happened; log, never fail it
        log.warning("sessions.kv_conversation_forget_failed", exc_info=True)


class TurnAttachmentOut(BaseModel):
    id: str
    filename: str
    media_type: str
    size_bytes: int


class TurnOut(BaseModel):
    role: str
    content: str
    # Assistant turns carry the tool steps + their note sources for the "Worked"
    # block: [{id, name, ok, sources: [{note_id, domain, snippet}]}].
    tools: list[dict[str, Any]] = Field(default_factory=list)
    # The assistant turn's reasoning trace (gpt-oss/GLM), for the "thinking"
    # disclosure; "" for user turns and non-reasoning models.
    reasoning: str = ""
    # The chat files a USER turn carried (Stage-2 attachments), replayed as chips;
    # always empty for an assistant turn.
    attachments: list[TurnAttachmentOut] = Field(default_factory=list)
    # An assistant turn's total wall time in ms (run start → recorded at settle), the
    # bubble's "Thought for …" on reopen; null for user turns and run-less turns.
    elapsed_ms: int | None = None
    # A Coder assistant turn's latest plan, the card a reopened chat shows; null otherwise.
    plan: list[dict[str, Any]] | None = None
    # Why an assistant turn's run ended ("end_turn", "repetition", "budget", ...), so a
    # reopened failed turn still shows its failure; null for user turns and run-less turns.
    stop_reason: str | None = None
    # A plan auto-continuation turn's `{"step": n, "of": m}` or a reminder turn's
    # `{"reminder": words, "fire_at": iso}`, drawn as the divider above it; null for every
    # turn the owner started.
    continuation: dict[str, Any] | None = None


@router.get("/{session_id}/transcript")
async def session_transcript(
    request: Request, principal: PrincipalDep, session_id: str
) -> list[TurnOut]:
    """Replay a session's stored conversation so reopening it shows the same chat."""
    turns = await get_agent_transcript(request).load(ctx_for(principal), session_id)
    return [turn_out(t) for t in turns]


class ArtifactLabelOut(BaseModel):
    key: str
    name: str
    note: str
    # '' (a draft), final or source; a source's `source_for` is its final's key.
    role: str
    source_for: str
    # The owner's Keep tag: saved to the Kept shelf when the chat is deleted.
    kept: bool = False

    @classmethod
    def of(cls, lb: Label) -> "ArtifactLabelOut":
        return cls(
            key=lb.key,
            name=lb.name,
            note=lb.note,
            role=lb.role,
            source_for=lb.source_for,
            kept=lb.kept,
        )


class ArtifactLabelSet(BaseModel):
    # The panel's artifact key (`img:<id>`, `att:<id>`, ...). A field left out keeps its
    # value; clearing name, note and role removes the label. A `source_for` makes a source.
    key: str = Field(min_length=3, max_length=MAX_KEY)
    name: str | None = Field(default=None, max_length=MAX_NAME * 2)
    note: str | None = Field(default=None, max_length=MAX_NOTE * 2)
    role: Literal["", "final", "source"] | None = None
    source_for: str | None = Field(default=None, max_length=MAX_KEY)
    # A PWA cached from before Final and Source still sends its star as `keeper`.
    keeper: bool | None = None
    # The Keep tag. This owner-only route is its only writer: jerv's tool has no such field.
    kept: bool | None = None

    @model_validator(mode="after")
    def _one_meaning(self) -> "ArtifactLabelSet":
        # The rule name_artifact holds jerv to: a link is a source's, and never to itself.
        if self.source_for and self.role in ("", "final"):
            raise ValueError("source_for links a source; it can't go with that role")
        if self.source_for and self.source_for == self.key:
            raise ValueError("an artifact can't be a source for itself")
        if self.kept and not can_keep(self.key):
            raise ValueError("this artifact can't be kept past its chat yet")
        if self.role is None and self.keeper is not None:
            self.role = "final" if self.keeper else ""
        return self


def _artifact_labels(request: Request) -> ArtifactLabelRepo:
    return cast(ArtifactLabelRepo, request.app.state.artifact_labels)


@router.get("/{session_id}/artifact-labels")
async def list_artifact_labels(
    request: Request, principal: PrincipalDep, session_id: str
) -> list[ArtifactLabelOut]:
    """The names, notes and Final / Source marks on this chat's artifacts, for the panel."""
    repo = _artifact_labels(request)
    resolved = await repo.session_context(ctx_for(principal), session_id)
    if resolved is None:
        raise HTTPException(status_code=404, detail="no such chat")
    labels = await repo.list(resolved[0], session_id)
    return [ArtifactLabelOut.of(lb) for lb in labels]


class CrewMemberOut(BaseModel):
    session_id: str
    title: str
    agent: str
    turns: list[TurnOut]


@router.get("/{session_id}/crew")
async def chat_crew(
    request: Request, principal: PrincipalDep, session_id: str
) -> list[CrewMemberOut]:
    """The helpers and builders this chat started, newest first, with their turns, so the
    panel folds what they made into the chat's shelf (BUILDER_AGENTS_PLAN.md §4.3). Read under
    the chat's own read context, as its labels are."""
    resolved = await _artifact_labels(request).session_context(ctx_for(principal), session_id)
    if resolved is None:
        raise HTTPException(status_code=404, detail="no such chat")
    crew = await load_crew(
        get_agent_sessions(request), get_agent_transcript(request), resolved[0], session_id
    )
    return [
        CrewMemberOut(
            session_id=m.session_id,
            title=m.title,
            agent=m.agent,
            turns=[turn_out(t) for t in m.turns],
        )
        for m in crew
    ]


@router.put("/{session_id}/artifact-labels")
async def set_artifact_label(
    request: Request, principal: PrincipalDep, session_id: str, body: ArtifactLabelSet
) -> ArtifactLabelOut:
    """Name, note or mark (final or source) one of this chat's artifacts. Returns the label
    as stored; a label cleared of everything comes back empty (and is gone)."""
    repo = _artifact_labels(request)
    resolved = await repo.session_context(ctx_for(principal), session_id)
    if resolved is None:
        raise HTTPException(status_code=404, detail="no such chat")
    label_ctx, domain = resolved
    try:
        label = await repo.set(
            label_ctx,
            session_id,
            body.key,
            domain_code=domain,
            name=body.name,
            note=body.note,
            role=body.role,
            source_for=body.source_for,
            kept=body.kept,
        )
    except LabelConflict as exc:
        raise HTTPException(
            status_code=409, detail="labelled under a scope this chat no longer has"
        ) from exc
    if label is None:
        return ArtifactLabelOut.of(Label(body.key, "", ""))
    return ArtifactLabelOut.of(label)


class ReminderOut(BaseModel):
    id: str
    message: str
    fire_at: datetime
    # When it was set, so the strip's bar can show how far along it is.
    created_at: datetime | None
    # The phone has pinged and jerv's turn waits for the chat to be free.
    notified: bool
    # A repeating one's cadence and place in its series (this is `repeat_index` + 1 of
    # `repeat_count`); null for a one-off.
    every_minutes: int | None = None
    repeat_index: int | None = None
    repeat_count: int | None = None

    @classmethod
    def of(cls, r: Reminder) -> "ReminderOut":
        return cls(
            id=r.id,
            message=r.message,
            fire_at=r.fire_at,
            created_at=r.created_at,
            notified=r.notified_at is not None,
            every_minutes=r.every_minutes if r.repeats else None,
            repeat_index=r.repeat_index if r.repeats else None,
            repeat_count=r.repeat_count if r.repeats else None,
        )


class ReminderSnooze(BaseModel):
    # The strip offers +5; an hour is the most one tap should move a reminder.
    minutes: int = Field(default=5, ge=1, le=60)


def _reminders(request: Request) -> ReminderRepo:
    return cast(ReminderRepo, request.app.state.reminders)


async def _reminder_ctx(request: Request, principal: Any, session_id: str) -> Any:
    resolved = await _reminders(request).session_context(ctx_for(principal), session_id)
    if resolved is None:
        raise HTTPException(status_code=404, detail="no such chat")
    return resolved[0]


def _reminder_key(reminder_id: str) -> str:
    try:
        return str(uuid.UUID(reminder_id))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="no such reminder") from exc


@router.get("/{session_id}/reminders")
async def list_reminders(
    request: Request, principal: PrincipalDep, session_id: str
) -> list[ReminderOut]:
    """This chat's reminders whose turn has not run, soonest first, for the pinned strip."""
    _chat_key(session_id)
    ctx = await _reminder_ctx(request, principal, session_id)
    return [ReminderOut.of(r) for r in await _reminders(request).pending(ctx, session_id)]


@router.post("/{session_id}/reminders/{reminder_id}/snooze")
async def snooze_reminder(
    request: Request,
    principal: PrincipalDep,
    session_id: str,
    reminder_id: str,
    body: ReminderSnooze | None = None,
) -> ReminderOut:
    """Push one of this chat's pending reminders later (from now, if it is already due)."""
    _chat_key(session_id)
    key = _reminder_key(reminder_id)
    ctx = await _reminder_ctx(request, principal, session_id)
    minutes = (body or ReminderSnooze()).minutes
    try:
        moved = await _reminders(request).snooze(
            ctx, session_id, key, minutes=minutes, now=datetime.now(UTC)
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if moved is None:
        raise HTTPException(status_code=404, detail="no such reminder")
    return ReminderOut.of(moved)


class ReminderMove(BaseModel):
    # The edit sheet's new time; it must carry its offset so "3:00 PM" means the owner's 3:00.
    fire_at: AwareDatetime


@router.patch("/{session_id}/reminders/{reminder_id}")
async def move_reminder(
    request: Request,
    principal: PrincipalDep,
    session_id: str,
    reminder_id: str,
    body: ReminderMove,
) -> ReminderOut:
    """Set one of this chat's pending reminders to a new time (the strip's edit sheet)."""
    _chat_key(session_id)
    key = _reminder_key(reminder_id)
    ctx = await _reminder_ctx(request, principal, session_id)
    try:
        moved = await _reminders(request).reschedule(
            ctx, session_id, key, fire_at=body.fire_at, now=datetime.now(UTC)
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if moved is None:
        raise HTTPException(status_code=404, detail="no such reminder")
    return ReminderOut.of(moved)


@router.delete("/{session_id}/reminders/{reminder_id}", status_code=204)
async def cancel_reminder(
    request: Request, principal: PrincipalDep, session_id: str, reminder_id: str
) -> None:
    """Take back one of this chat's reminders before its turn runs."""
    _chat_key(session_id)
    key = _reminder_key(reminder_id)
    ctx = await _reminder_ctx(request, principal, session_id)
    if not await _reminders(request).cancel(ctx, session_id, key):
        raise HTTPException(status_code=404, detail="no such reminder")


class PadFileOut(BaseModel):
    name: str
    size: int
    lines: int
    version: int
    updated_at: datetime
    # A version's note of what saved it ("pad_edit, 2 changes", "restored v3").
    note: str = ""
    # Who saved it: "jerv", "owner", or "helper:<child id>" for a desk file a helper stashed.
    author: str = "jerv"

    @classmethod
    def of(cls, e: PadEntry) -> "PadFileOut":
        return cls(
            name=e.name,
            size=e.size,
            lines=e.lines,
            version=e.version,
            updated_at=e.updated_at,
            note=e.note,
            author=e.author,
        )


class PadTextOut(BaseModel):
    name: str
    version: int
    content: str
    # With `diff`: `content` is the unified diff from that version to this one.
    diff_from: int | None = None


class PadRestore(BaseModel):
    version: int = Field(ge=1)


# What the panel's Changes view shows: past this the diff is cut, never sent whole.
MAX_PAD_DIFF_CHARS = 400_000


def _pad_diff(name: str, old: str, new: str, before: int, after: int) -> str:
    changes = "".join(
        difflib.unified_diff(
            old.splitlines(keepends=True),
            new.splitlines(keepends=True),
            f"{name} version {before}",
            f"{name} version {after}",
            n=3,
        )
    )
    if len(changes) <= MAX_PAD_DIFF_CHARS:
        return changes
    cut = changes[:MAX_PAD_DIFF_CHARS].rsplit("\n", 1)[0]
    return cut + f"\n[the diff goes on for {len(changes) - len(cut)} more characters]\n"


def _chat_key(session_id: str) -> uuid.UUID:
    try:
        return uuid.UUID(session_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="no such chat") from exc


@router.get("/{session_id}/pad")
async def list_pad(request: Request, principal: PrincipalDep, session_id: str) -> list[PadFileOut]:
    """The chat's pad files (agent/padtools.py), for the Artifacts panel. Owner-only RLS on
    the table is the firewall; an unknown chat simply has none."""
    chat = _chat_key(session_id)
    async with scoped_session(request.app.state.session_maker, ctx_for(principal)) as db:
        entries = await PadRepo().list(db, chat, scope=OWNER_SCOPE)
    return [PadFileOut.of(e) for e in entries]


@router.get("/{session_id}/pad/{name:path}/versions")
async def pad_versions(
    request: Request, principal: PrincipalDep, session_id: str, name: str
) -> list[PadFileOut]:
    """A pad file's kept versions, newest first."""
    chat = _chat_key(session_id)
    async with scoped_session(request.app.state.session_maker, ctx_for(principal)) as db:
        kept = await PadRepo().history(db, chat, name, scope=OWNER_SCOPE)
    if not kept:
        raise HTTPException(status_code=404, detail="no such file")
    return [PadFileOut.of(e) for e in kept]


@router.get("/{session_id}/pad/{name:path}")
async def read_pad(
    request: Request,
    principal: PrincipalDep,
    session_id: str,
    name: str,
    version: int | None = None,
    diff: int | None = None,
) -> PadTextOut:
    """A pad file's text: as it stands, or one kept version; with `diff`, what changed from
    that version to it, as a unified diff."""
    chat = _chat_key(session_id)
    repo = PadRepo()
    async with scoped_session(request.app.state.session_maker, ctx_for(principal)) as db:
        if version is None:
            entry = next(
                (e for e in await repo.list(db, chat, scope=OWNER_SCOPE) if e.name == name), None
            )
            text = await repo.get(db, chat, name, scope=OWNER_SCOPE) if entry else None
            version = entry.version if entry else 0
        else:
            text = await repo.get_version(db, chat, name, version, scope=OWNER_SCOPE)
        old = (
            await repo.get_version(db, chat, name, diff, scope=OWNER_SCOPE)
            if diff is not None
            else None
        )
    if text is None or (diff is not None and old is None):
        raise HTTPException(status_code=404, detail="no such file")
    if old is None or diff is None:
        return PadTextOut(name=name, version=version, content=text)
    # Off the event loop: two 1 MB files can take difflib a while, and nothing else should wait.
    changes = await asyncio.to_thread(_pad_diff, name, old, text, diff, version)
    return PadTextOut(name=name, version=version, content=changes, diff_from=diff)


@router.post("/{session_id}/pad/{name:path}/restore")
async def restore_pad(
    request: Request, principal: PrincipalDep, session_id: str, name: str, body: PadRestore
) -> PadFileOut:
    """Make a kept version the file's text again, as its newest version: the owner undoing an
    edit that went wrong. Nothing is lost, since the version it replaces is kept too."""
    chat = _chat_key(session_id)
    repo = PadRepo()
    async with scoped_session(request.app.state.session_maker, ctx_for(principal)) as db:
        text = await repo.get_version(db, chat, name, body.version, scope=OWNER_SCOPE)
        if text is None:
            raise HTTPException(status_code=404, detail="no such version")
        try:
            await repo.put(db, chat, name, text, f"restored v{body.version}", scope=OWNER_SCOPE)
        except PadError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        entry = next(e for e in await repo.list(db, chat, scope=OWNER_SCOPE) if e.name == name)
    return PadFileOut.of(entry)


# `name:path`: a desk file's name holds its one folder (`desk/prices.csv`).
@router.delete("/{session_id}/pad/{name:path}", status_code=204)
async def delete_pad(request: Request, principal: PrincipalDep, session_id: str, name: str) -> None:
    """Delete a pad file and its versions: the owner clearing what the agent no longer needs."""
    chat = _chat_key(session_id)
    async with scoped_session(request.app.state.session_maker, ctx_for(principal)) as db:
        gone = await PadRepo().delete(db, chat, name, scope=OWNER_SCOPE)
    if not gone:
        raise HTTPException(status_code=404, detail="no such file")


def turn_out(t: TurnRecord) -> TurnOut:
    """One stored turn in the wire shape the PWA replays — shared with the public chat share,
    so a shared chat renders from exactly what the owner's reopen does."""
    return TurnOut(
        role=t.role,
        content=t.content,
        tools=t.tools,
        reasoning=t.reasoning,
        elapsed_ms=t.elapsed_ms,
        plan=t.plan,
        stop_reason=t.stop_reason,
        continuation=t.continuation,
        attachments=[
            TurnAttachmentOut(
                id=a.id,
                filename=a.filename,
                media_type=a.media_type,
                size_bytes=a.size_bytes,
            )
            for a in t.attachments
        ],
    )


# --- share links -----------------------------------------------------------------------
# Owner mint / list / revoke for public chat share links (migration 0238). The public read
# side is a SEPARATE, unauthenticated router (api/chat_share.py).


class ChatShareOut(BaseModel):
    """A chat's live share link: usage only, never the secret."""

    id: str
    created_at: datetime
    last_viewed_at: datetime | None
    view_count: int


class MintedChatShareOut(ChatShareOut):
    # The bearer secret — shown EXACTLY once; the client builds `${origin}/chat/s/${token}`.
    token: str


class ChatShareMint(BaseModel):
    # The owner saw `sensitive` and tapped again. Required only when the chat is sensitive,
    # so a harmless chat still mints from a bare POST.
    confirm_sensitive: bool = False


class ChatShareSensitivityOut(BaseModel):
    # Why a link would publish private data (firewalled domains, mail, memory); empty when
    # it wouldn't. Computed from the stored turns, not the session's current scopes alone.
    sensitive: list[str]


def _share_out(link: chat_shares.ChatShareLink) -> ChatShareOut:
    return ChatShareOut(
        id=link.id,
        created_at=link.created_at,
        last_viewed_at=link.last_viewed_at,
        view_count=link.view_count,
    )


@router.get("/{session_id}/shares/sensitivity")
async def chat_share_sensitivity(
    request: Request, principal: PrincipalDep, session_id: str
) -> ChatShareSensitivityOut:
    """What a share of this chat would publish that the owner should be warned about."""
    reasons = await chat_shares.share_sensitivity(
        request.app.state.session_maker, ctx_for(principal), session_id
    )
    if reasons is None:
        raise HTTPException(status_code=404, detail="no such session")
    return ChatShareSensitivityOut(sensitive=reasons)


@router.post("/{session_id}/shares", status_code=201)
async def mint_chat_share(
    request: Request,
    principal: PrincipalDep,
    session_id: str,
    body: ChatShareMint | None = None,
) -> MintedChatShareOut:
    """Mint a public read link to this chat. 404 when the chat doesn't exist; 409 with the
    reasons when it holds private reads and the owner hasn't confirmed, so a stale client's
    warning can't be the only thing between a firewalled note and a public link. 409 too while a
    turn that can search past chats runs: what it finds isn't stored yet to warn about."""
    maker = request.app.state.session_maker
    ctx = ctx_for(principal)
    try:
        minted = await chat_shares.mint_share(
            maker,
            ctx,
            session_id,
            confirmed=body is not None and body.confirm_sensitive,
            searching=lambda chats: searching(request.app.state, chats),
        )
    except chat_shares.StillSearching:
        raise HTTPException(
            status_code=409,
            detail="jerv is looking in your past chats or messaging another chat; wait for it"
            " to finish",
        ) from None
    except chat_shares.SensitiveShare as exc:
        raise HTTPException(
            status_code=409, detail={"message": str(exc), "sensitive": exc.reasons}
        ) from None
    if minted is None:
        raise HTTPException(status_code=404, detail="no such session")
    token, link = minted
    return MintedChatShareOut(**_share_out(link).model_dump(), token=token)


@router.get("/{session_id}/shares")
async def list_chat_shares(
    request: Request, principal: PrincipalDep, session_id: str
) -> list[ChatShareOut]:
    """This chat's live share links, newest first."""
    links = await chat_shares.list_shares(
        request.app.state.session_maker, ctx_for(principal), session_id
    )
    return [_share_out(link) for link in links]


@router.delete("/shares/{share_id}", status_code=204)
async def revoke_chat_share(request: Request, principal: PrincipalDep, share_id: str) -> None:
    """Revoke a chat share link; it stops working at once. 404 on an unknown or already
    revoked id."""
    if not await chat_shares.revoke_share(
        request.app.state.session_maker, ctx_for(principal), share_id
    ):
        raise HTTPException(status_code=404, detail="no such share link")


@router.get("/{session_id}/context")
async def session_context(
    request: Request, principal: PrincipalDep, session_id: str, disk: bool = True
) -> context_view.ContextViewOut:
    """The composer's Context sheet: the model this chat runs on, every slot of its shared KV
    pool with live fill and which hold this chat, and every prompt cache saved on the SSD.
    Each part is read best-effort and left null when its source is down. `disk=false` skips
    the SSD walk: the sheet polls every few seconds and only its Disk tab shows it. The
    slots' chat titles are read on every poll, in one query."""
    ctx = ctx_for(principal)
    repo = get_agent_sessions(request)
    try:
        found = await repo.get(ctx, session_id)
    except ValueError:  # not a uuid: no chat by that id either
        found = None
    if found is None:
        raise HTTPException(status_code=404, detail="no such session")
    state = request.app.state
    store = kv_prefix.process_store()
    out = context_view.ContextViewOut()
    pool: slot_roles.KvPool | None = None
    engine: engines.Engine | None = None
    # Whether this chat runs on the box: only then does the box's engine's disk tier say
    # anything about what serves it.
    on_box = False
    try:
        settings_store = state.settings_store
        overrides = await settings_store.llm_task_overrides(ctx)
        default = box_default_spec(state.settings)
        spec = (overrides.get("agent.turn") or {}).get("spec") or default
        live: engines.Engine = await settings_store.llm_local_engine_effective(ctx)
        engine = live
        spec = spec_on_engine(spec, live, default)
        provider, _, model = spec.partition(":")
        effort: str | None = None
        with contextlib.suppress(Exception):
            effort = await state.llm_router.effective_reasoning_effort("agent.turn")
        if provider == local_catalog.LOCAL_PROVIDER:
            on_box = True
            served = local_catalog.remap_for_engine(model, live) or model
            model_id = local_catalog.id_for_served(served)
            entry = local_catalog.get(model_id) if model_id is not None else None
            out.model = context_view.ContextModelOut(
                label=entry.label if entry is not None else served,
                engine=engines.LABEL.get(live),
                reasoning_effort=effort,
            )
            pool = local_catalog.pool_of(served)
            if pool is not None:
                windows = await settings_store.llm_local_context_windows(ctx)
                pool = pool.resized(windows.get(model_id)) if model_id is not None else pool
                gateway = getattr(state, "local_gateway", None)
                chat_title = found.title

                async def titles_of(keys: list[str]) -> dict[str, str]:
                    # One read for every other conversation slot, on the owner's RLS scope: a
                    # key that is no chat of theirs (or no uuid) is left out.
                    others = [k for k in keys if k != session_id]
                    found = await repo.titles(ctx, others) if others else {}
                    return {**found, session_id: chat_title}

                out.pool = await context_view.pool_view(
                    session_id,
                    served,
                    pool,
                    None if gateway is None else gateway.slots,
                    store,
                    titles_of,
                )
                if not out.pool.pins_slots:
                    maker = state.session_maker
                    # The id as stored, however the URL spelled it: refs carry that spelling.
                    chat_id = str(found.id)

                    async def streams_of(
                        served_model: str, first: tuple[str, ...]
                    ) -> list[dict[str, Any]]:
                        return await model_calls.streams(
                            maker,
                            ctx,
                            model=served_model,
                            seconds=context_view.STREAMS_WINDOW_S,
                            first=first,
                        )

                    await context_view.add_floating(
                        out.pool,
                        chat_id,
                        served,
                        read_streams=streams_of,
                        read_helpers=lambda: repo.children(ctx, chat_id),
                        read_metrics=None if gateway is None else gateway.metrics,
                        read_titles=titles_of,
                    )
            # The chat slot's cap, as `LlmRouter.context_window` resolves it for a chat turn:
            # the pool's, else a saved per-model window, else the catalog's. Like the rest of
            # the sheet it reads the default route; a per-chat model pick lives in the PWA.
            if pool is not None:
                window = pool.cap(slot_roles.SlotRole.INTERACTIVE)
            else:
                saved = await settings_store.llm_local_context_windows(ctx)
                window = (saved.get(model_id) if model_id is not None else None) or (
                    local_catalog.context_window(served)
                )
            out.compaction = context_view.compaction_view(
                found, window, await settings_store.llm_compact_override(ctx)
            )
        else:
            out.model = context_view.ContextModelOut(label=model, reasoning_effort=effort)
    except Exception:  # noqa: BLE001 — a routing or settings hiccup blanks the live part only
        log.warning("sessions.context_live_unread", exc_info=True)
    if disk and store is not None:
        try:
            listing = await store.disk_listing()
            out.disk = context_view.disk_view(
                session_id, listing, await repo.list(ctx), pool, engine
            )
            if not on_box:
                out.disk.engine_disk_tier = True
        except Exception:  # noqa: BLE001 — an unreadable store blanks the Disk tab only
            log.warning("sessions.context_disk_unread", exc_info=True)
    return out
