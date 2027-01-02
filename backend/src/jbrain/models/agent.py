"""Agent ORM models. `AgentSession` is the capability record: which domains and
subjects a session may read (docs/reference/ASSISTANT.md "Session capabilities")."""

import uuid
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Identity,
    Integer,
    SmallInteger,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from jbrain.models.core import Base

# THE HARD CEILING ON ONE `/chat` TURN's wall time — the number `api/agent.py` enforces
# with `asyncio.timeout`, defined here so it has ONE spelling. It is not only that
# module's business: a turn runs in a session, and anything that reasons about "how long
# may a session legitimately be mid-turn" has to read the same number or invent a second
# one that drifts. `models/note_conversation.STALE_CONVERSATION` is the reader that
# proved it — it derived its reclaim horizon from the NOTE turn's cap alone, while the
# owner's reply turn runs under this one, and reclaimed live reply turns for twice as
# long as it thought it was safe from.
#
# The sizing argument lives with the enforcement (`api/agent.py:_MAX_TURN_WALL_CLOCK_S`).
TURN_WALL_CLOCK = timedelta(seconds=7500)


class AgentSession(Base):
    __tablename__ = "agent_sessions"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    principal_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.principals.id")
    )
    title: Mapped[str] = mapped_column(Text, default="", server_default="")
    status: Mapped[str] = mapped_column(Text, default="active", server_default="active")
    # The selected agent persona (docs/reference/ASSISTANT.md "Agent selection"): which
    # system prompt, tool allowlist, and knowledge-base access the session runs
    # under. Defaults to the Full Brain curator; constrained by a DB CHECK.
    agent: Mapped[str] = mapped_column(Text, default="curator", server_default="curator")
    # Sub-agent lineage (docs/archive/SUBAGENT_SPAWNING_PLAN.md, migration 0105). A root
    # chat has parent_session_id=NULL/depth=0; a spawned child points at its parent
    # and carries depth=parent.depth+1 (DB-CHECKed to 0..2 — the two-sub-agent-layer
    # cap is structural). `no_memory` is the sandbox flag the spawn helper sets so a
    # child turn is never episodically appended. Deleting a parent cascades to its
    # children (they are sub-state of the parent turn, never orphaned top-level rows).
    parent_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.agent_sessions.id", ondelete="CASCADE"), nullable=True
    )
    depth: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    no_memory: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Where an owner chat was started (migration 0239): "panel" (the desk panel's thread), "pwa"
    # (the PWA's New chat), "task" (a scheduled task's run, 0347), NULL for the game door, a
    # sub-agent or a note conversation. The panel's Recent list is the panel's and the PWA's
    # chats only.
    origin: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Started from the phone's power-button sheet (migration 0383): the Chats list's pill.
    from_assistant: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Whether later chats may find this one (migration 0338): the owner's switch. False for every
    # maker but the app, the panel and his tasks, so a new kind of session stays out.
    searchable: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # The chat's own retention (migration 0340): kept `retention_days` after its last message,
    # then archived or deleted; NULL days is forever. And the owner's Never: jerv may not ask to
    # search past chats from here.
    retention_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    retention_action: Mapped[str] = mapped_column(Text, default="archive", server_default="archive")
    # When the clock last restarted without a message: a policy set or an unarchive. The time
    # counts from the later of this and the last message, so neither acts on a chat at once.
    kept_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    past_chats_never: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Future tasks (migration 0358): whether jerv may book work for later here (ask | yes |
    # never), and whether this chat's rows show on the Tasks page. Hidden rows still run.
    future_tasks_policy: Mapped[str] = mapped_column(Text, default="yes", server_default="yes")
    future_tasks_listed: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # Health statistics (migration 0401): whether this chat's turns may read the tracker's food,
    # weight, sleep and heart rate, and a Just once tapped and not yet claimed by a reply.
    health_stats: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    health_once_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Food log (migration 0410): the food log alone, readable with Health statistics off. On by
    # default; Health statistics on covers it whatever this says.
    food_log: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # Read answers aloud (migration 0441): the play button on this chat's answers, and the wall
    # speaking its turns. On for a new chat.
    read_aloud: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # Starred from the Chats row's swipe rail (migration 0448): the list's Favorites tab.
    favorite: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Location for Jerv (migration 0404): whether this chat's Jerv turns may read the owner's own
    # location history, and a Just once tapped and not yet claimed by a reply.
    location_access: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    location_once_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # The last completed turn's context fill (its fullest step's prompt + output) and
    # the window it ran against — persisted so reopening the chat restores the
    # context-usage meter at once (token counts aren't in the stored transcript). Null
    # until a turn reports usage; a pre-feature chat stays null and the meter waits for
    # the next turn rather than showing a wrong figure.
    # The first turn seq whose tool results jerv's history still replays in full (migration
    # 0222, docs/plans/TOOL_RESULT_REPLAY_PLAN.md); earlier turns replay stubs. Only grows.
    replay_floor_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    context_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    context_window: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # The latest fill of each KV slot the chat engaged ({role: {used, window}}, migration
    # 0277), so tapping the meter lists the chat slot, the plan steps' scheduled slot and the
    # research slot apart. Merged per turn: a slot a later turn skips keeps its last figure.
    context_slots: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    # Selected read scope: domain codes and subject ids the session may read.
    domain_scopes: Mapped[list[str]] = mapped_column(ARRAY(Text))
    subject_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(UUID(as_uuid=True)), default=list, server_default="{}"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_active_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Run(Base):
    """One workflow run — the audit/training trace (owner-only). Generalizes the
    former `agent_runs` (migration 0037): `kind` discriminates agent vs
    integration/pipeline runs. `session_id`/`prompt_version` are nullable for
    session-less engine runs but required for `kind='agent'` (DB CHECK), so the
    agent invariant survives the relaxation. `ran_as` records E1's scope choice
    (scoped vs owner-system) for the audit; `domain_code`/`principal_id` carry the
    triggering stamp + identity the dispatcher narrows from (filled by sibling
    task A3)."""

    __tablename__ = "runs"
    __table_args__ = (
        # The agent invariant the nullable relaxation must not erode: an agent run
        # still carries both its session and prompt version.
        CheckConstraint(
            "kind <> 'agent' OR (session_id IS NOT NULL AND prompt_version IS NOT NULL)",
            name="runs_agent_requires_session",
        ),
        {"schema": "app"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    kind: Mapped[str] = mapped_column(Text, default="agent", server_default="agent")
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.agent_sessions.id", ondelete="CASCADE"), nullable=True
    )
    pipeline: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The spawning parent's run, for the sub-agent tree cost rollup (migration
    # 0105). NULL for a root run; SET NULL on parent deletion so a child's audit
    # row survives. The kind CHECK admits 'subagent' for these child runs.
    parent_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.runs.id", ondelete="SET NULL"), nullable=True
    )
    trigger_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.triggers.id", ondelete="SET NULL"), nullable=True
    )
    ran_as: Mapped[str] = mapped_column(Text, default="scoped", server_default="scoped")
    domain_code: Mapped[str | None] = mapped_column(
        Text, ForeignKey("app.domains.code"), nullable=True
    )
    principal_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.principals.id"), nullable=True
    )
    status: Mapped[str] = mapped_column(Text, default="running", server_default="running")
    stop_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # A free-text "processed X of Y" line a long-running job updates as it works (the
    # Ops "Runs" screen polls it live); cleared when the run closes. Counts/phase only.
    progress_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    step_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cost_tokens: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    prompt_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    # What the run was actually asked to do, resolved at turn start (migration 0166):
    # model, provider, reasoning effort, context window, tool names, persona, and the
    # message that set it off. Display-only provenance for the vitals detail surface —
    # never queried by field, so it rides as one JSONB blob rather than seven columns.
    # NULL for runs that predate it and for drivers that don't stamp.
    call_stamp: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RunStep(Base):
    """One step within a run: a model turn, a tool call, or an enqueued action.
    Generalizes the former `agent_steps` (migration 0037). `job_id` is a nullable
    FK to the executor job the step enqueued, SET NULL on job age-out so a run-log
    read never breaks (N2)."""

    __tablename__ = "run_steps"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.runs.id", ondelete="CASCADE")
    )
    idx: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    tool_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # The executor job this step enqueued. Plain uuid (no ORM FK): app.jobs is not
    # a mapped table (it's the queue.py raw-SQL substrate), so an ORM FK would fail
    # mapper resolution; the DB-level FK (ON DELETE SET NULL, N2) lives in the
    # migration instead.
    job_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    ok: Mapped[bool] = mapped_column(Boolean)
    cost_tokens: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    # The step's captured structured-log trace (the Runs "full logs" review view): a
    # JSONB array of compact event dicts a job emitted, or NULL when it logged nothing.
    detail: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB, nullable=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AgentTurn(Base):
    """One conversation turn in a session's transcript (docs/reference/ASSISTANT.md
    "Sessions"). Owner-only; `seq` is the total insertion order (a user turn is
    written just before its assistant turn). Assistant turns carry the tool steps
    + note sources for the "Worked" block; user turns carry an empty list."""

    __tablename__ = "agent_turns"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True))
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.agent_sessions.id", ondelete="CASCADE")
    )
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.runs.id", ondelete="SET NULL"), nullable=True
    )
    role: Mapped[str] = mapped_column(Text)  # user | assistant
    content: Mapped[str] = mapped_column(Text)
    tools: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    # The model's reasoning trace for an assistant turn (gpt-oss/GLM); "" otherwise.
    reasoning: Mapped[str] = mapped_column(Text, default="", server_default="")
    # An assistant turn exactly as the model was sent it (`TranscriptAccumulator.wire`), so a
    # later turn replays it byte for byte; None for a turn replayed from its prose.
    wire: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # A Coder turn's latest plan (`TranscriptAccumulator.plan`); None for every other turn.
    plan: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB, nullable=True)
    # A plan auto-continuation turn's place in its plan (`{"step": n, "of": m}`), or the
    # reminder that started a reminder turn (`{"reminder": words, "fire_at": iso}`), so the
    # chat marks where it carried on by itself; None for every turn the owner started.
    continuation: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # An owner turn's message-menu marks (`{"refs": [...], "edited": true}`): what it quoted
    # or corrected, and whether it replaced an edited message; None for every other turn.
    meta: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TurnAttachment(Base):
    """A file attached to a chat turn (image/PDF/text). Linked to the SESSION at
    upload (pre-upload, reference-by-id); `turn_id` is bound when the user turn is
    recorded (Stage-2 Wave 2). A NEW table rather than reusing app.attachments,
    whose `note_id` is NOT NULL. `domain_code` is the firewall scope, computed from
    the session's scopes at upload (TurnAttachmentRepo.domain_for_session)."""

    __tablename__ = "turn_attachments"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.agent_sessions.id", ondelete="CASCADE")
    )
    turn_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.agent_turns.id", ondelete="SET NULL"), nullable=True
    )
    domain_code: Mapped[str] = mapped_column(Text, ForeignKey("app.domains.code"))
    sha256: Mapped[str] = mapped_column(Text)
    filename: Mapped[str] = mapped_column(Text)
    media_type: Mapped[str] = mapped_column(Text)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # Vision-cache flags mirroring note attachments; populated in Wave 2 when the
    # OCR/caption pipeline lands for chat files.
    has_extracts: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    has_description: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Cached analyze_video result (migration 0084): {summary, duration_ms,
    # frames:[{t_ms, caption, thumb_id}], transcript:{text, words}|null}. NULL until
    # jerv analyses the clip; the thumbnail endpoint validates a thumb_id against the
    # frame list here before serving the blob (the firewall, invariant #3).
    analysis: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # The clip jerv sees inline (migration 0221): {clip_id, seconds, tokens, transcript} once
    # transcoded, or {seconds, tokens, clip_id: null} for a clip too long to inline. NULL until
    # a video-capable turn first looks at it.
    native_clip: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # Put on the chat's shelf from the Artifacts tab rather than sent with a message
    # (migration 0349): jerv learns its name only, and loads it by key when asked.
    shelved: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # The task attachment this is a run's read-only copy of (migration 0359), so the chat shows
    # it as brought from the task; NULL for everything the owner or jerv put in the chat.
    from_task_attachment: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("app.task_attachments.id", ondelete="SET NULL"),
        nullable=True,
    )


class TurnToolArtifact(Base):
    """An expensive/large tool result jerv can reference across turns (a fetched web
    page, a YouTube caption transcript) — docs/plans/CROSS_TURN_TOOL_RESULTS_PLAN.md.

    The agent analog of a cache: a NEW table (not `turn_attachments`, whose payload
    is an uploaded file) modeled on the same by-reference shape. The heavy text lives
    content-addressed in the blob store (`sha256`); the row holds only metadata + the
    paging cursor (`last_offset`) so a `read_artifact` continues where it stopped.
    `domain_code` is the firewall scope, stamped from the session's scopes at creation
    (jerv, empty-scoped, stamps 'general') so `has_domain_scope` needs no join.
    `session_id` cascades; `turn_id` is nullable (created during the assistant turn,
    session-scoped). `(session_id, source_url)` is unique so a re-fetch refreshes the
    one row."""

    __tablename__ = "turn_tool_artifacts"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.agent_sessions.id", ondelete="CASCADE")
    )
    turn_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.agent_turns.id", ondelete="SET NULL"), nullable=True
    )
    domain_code: Mapped[str] = mapped_column(Text, ForeignKey("app.domains.code"))
    kind: Mapped[str] = mapped_column(Text)
    source_url: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text, default="", server_default="")
    sha256: Mapped[str] = mapped_column(Text)
    total_chars: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    last_offset: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ArtifactLabel(Base):
    """A name, note and role on one of a chat's artifacts (migrations 0316, 0320), set from
    the Artifacts panel or by jerv's `name_artifact`. `artifact_key` is the panel's own key
    (`img:<id>`, `att:<id>`, ...); `domain_code` is stamped like a tool artifact's. `role` is
    '' (a draft), 'final' or 'source'; a source's `source_for` is the key of the final it fed."""

    __tablename__ = "artifact_labels"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.agent_sessions.id", ondelete="CASCADE")
    )
    domain_code: Mapped[str] = mapped_column(Text, ForeignKey("app.domains.code"))
    artifact_key: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text, default="", server_default="")
    note: Mapped[str] = mapped_column(Text, default="", server_default="")
    role: Mapped[str] = mapped_column(Text, default="", server_default="")
    source_for: Mapped[str] = mapped_column(Text, default="", server_default="")
    # The owner's Keep tag (migration 0343): saved to the Kept shelf when the chat is deleted.
    kept: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class KeptArtifact(Base):
    """A kept artifact whose chat was deleted (migration 0343): the card it was shown with, its
    label, the chat's title, and for a file the blob it points at. No link to the chat."""

    __tablename__ = "kept_artifacts"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    domain_code: Mapped[str] = mapped_column(Text, ForeignKey("app.domains.code"))
    artifact_key: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text, default="", server_default="")
    name: Mapped[str] = mapped_column(Text, default="", server_default="")
    note: Mapped[str] = mapped_column(Text, default="", server_default="")
    role: Mapped[str] = mapped_column(Text, default="", server_default="")
    chat_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    chat_title: Mapped[str] = mapped_column(Text, default="", server_default="")
    view: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    sha256: Mapped[str | None] = mapped_column(Text, nullable=True)
    filename: Mapped[str] = mapped_column(Text, default="", server_default="")
    media_type: Mapped[str] = mapped_column(Text, default="", server_default="")
    size_bytes: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    kept_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ChatReminder(Base):
    """A timer or reminder set from a chat (migration 0329). When `fire_at` passes it is
    announced on the owner's devices (`notified_at`), then its `prompt` runs as a jerv turn in
    the chat once the chat is free (`fired_at`); `canceled_at` is taken back first. `depth`
    counts reminders set by a reminder's turn. `domain_code` is stamped like an artifact
    label's. A repeating one (migration 0336) is one row per occurrence sharing `series_id`:
    occurrence `repeat_index` of `repeat_count`, `repeat_every_minutes` after the one before,
    counted from `repeat_anchor`."""

    __tablename__ = "chat_reminders"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.agent_sessions.id", ondelete="CASCADE")
    )
    domain_code: Mapped[str] = mapped_column(Text, ForeignKey("app.domains.code"))
    message: Mapped[str] = mapped_column(Text)
    prompt: Mapped[str] = mapped_column(Text, default="", server_default="")
    depth: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    fire_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    fired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    canceled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    series_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    repeat_every_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    repeat_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    repeat_index: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    repeat_anchor: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # A future task (migration 0358) is this row with `kind = 'task'`: `title` names it, the
    # `prompt` is the work, `message` the done ping's words. Proposed and not yet approved, it
    # is never claimed. `late_until` ends its wait; the rest record what became of it.
    kind: Mapped[str] = mapped_column(Text, default="reminder", server_default="reminder")
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    set_by: Mapped[str] = mapped_column(Text, default="turn", server_default="turn")
    proposed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    late_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempts: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    outcome: Mapped[str | None] = mapped_column(Text, nullable=True)
    notify_done: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # A widget watch (W3) is this row with `kind = 'watch'`: `fire_at` is its next
    # run, `widget_id` what it reruns, `alert_state` the per-key alert state machine
    # (`agent/watchalerts.py`) with the day's push and wake counts beside it.
    widget_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.chat_widgets.id", ondelete="CASCADE"), nullable=True
    )
    every_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    push_when: Mapped[str | None] = mapped_column(Text, nullable=True)
    wake_when: Mapped[str | None] = mapped_column(Text, nullable=True)
    alert_state: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    alert_day: Mapped[date | None] = mapped_column(Date, nullable=True)
    pushes_today: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    wakes_today: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    failures_in_row: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    last_watch_run_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    dead_told_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # A watch's newest push and its words (0403), for its rows' "Pushed 9:12 AM: ..." line.
    last_push_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_push_line: Mapped[str | None] = mapped_column(Text, nullable=True)


class ChatWidget(Base):
    """A saved fetch-and-draw job in a chat (migration 0389, WIDGETS_PLAN.md §3). `sources` are
    the literal URLs a run fetches, fixed at save; it runs only once `approved_at` is set. An
    approved widget's re-save with new sources from a turn that may not save outright waits in
    `proposed_sources`/`proposed_code` while the approved ones keep running. `domain_code` is
    stamped like a reminder's; `session_id` cascades."""

    __tablename__ = "chat_widgets"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.agent_sessions.id", ondelete="CASCADE")
    )
    domain_code: Mapped[str] = mapped_column(Text, ForeignKey("app.domains.code"))
    name: Mapped[str] = mapped_column(Text)
    # Added after W4 (0403): the name the owner reads, where the slug was shown; null shows the
    # slug prettified.
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    sources: Mapped[list[dict[str, str]]] = mapped_column(JSONB, default=list)
    code: Mapped[str] = mapped_column(Text)
    pad: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    width: Mapped[int] = mapped_column(Integer, default=720, server_default="720")
    theme: Mapped[str] = mapped_column(Text, default="dark", server_default="dark")
    alert_template: Mapped[str | None] = mapped_column(Text, nullable=True)
    proposed_sources: Mapped[list[dict[str, str]] | None] = mapped_column(JSONB, nullable=True)
    proposed_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    proposed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Who allowed the current sources: the owner's own clean turn, or his tap on the card. A
    # later code-only save (from any turn) leaves it as is, since it changes no address.
    approved_by: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_ok_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_result: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    last_image_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    # Added in W2. Controls are approved with the sources, since a number or choice may
    # fill a source's `{slot}`; `control_values` is written only by the owner's own PUT.
    controls: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    proposed_controls: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB, nullable=True)
    proposed_pad: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    control_values: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    last_html_sha: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Added in W3. The alert words wait with an open ask like the code does; `pending_html` is
    # a watch run's picture left undrawn because nobody had the card open.
    proposed_alert_template: Mapped[str | None] = mapped_column(Text, nullable=True)
    alert_hold: Mapped[int] = mapped_column(SmallInteger, default=1, server_default="1")
    proposed_alert_hold: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    code_by_owner: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    viewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    pending_html: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The chat's own files every run reads (attachment ids and the names the code opens them
    # by); a change from any but the owner's clean turn waits in `proposed_files`.
    files: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    proposed_files: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB, nullable=True)
    # A standing schedule (0432, WIDGET_HELPERS_PLAN.md §2): when the lane next runs it, and
    # how many scheduled runs in a row failed.
    # SQL NULL, not JSON null, when cleared: the shape CHECK admits only an object or NULL.
    schedule: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Its research helper (0434, WIDGET_HELPERS_PLAN.md §3): the approved block, the one an open
    # ask would set, the newest typed result, and the helper's own chat.
    research: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    proposed_research: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    research_snapshot: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    research_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.agent_sessions.id", ondelete="SET NULL"), nullable=True
    )
    schedule_failures: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    # The code a code-only save replaced (0437), for the card's Undo: `{code, code_sha, at}`.
    previous: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    # The newest canvas figure shown for it, for the card's "Open the big view" (0440).
    big_view_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    # The library item it was added from (0408), for the library's "used in N chats"; a
    # removed item clears it and leaves the widget.
    library_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("app.widget_library.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WidgetLibraryItem(Base):
    """A widget saved to the box-wide library (0408, WIDGETS_PLAN.md "Widget library"): a
    self-contained copy, its files and picture held as the library's own blob digests so the
    chat it came from can go. Never its pad or the owner's control values. Domain stamped from
    the chat it was saved from, under the same `has_domain_scope` policy as `chat_widgets`."""

    __tablename__ = "widget_library"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    domain_code: Mapped[str] = mapped_column(Text, ForeignKey("app.domains.code"))
    name: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    topic: Mapped[str] = mapped_column(Text, default="", server_default="")
    code: Mapped[str] = mapped_column(Text)
    sources: Mapped[list[dict[str, str]]] = mapped_column(JSONB, default=list)
    controls: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    width: Mapped[int] = mapped_column(Integer, default=720, server_default="720")
    theme: Mapped[str] = mapped_column(Text, default="dark", server_default="dark")
    alert_template: Mapped[str | None] = mapped_column(Text, nullable=True)
    alert_hold: Mapped[int] = mapped_column(SmallInteger, default=1, server_default="1")
    # The saved widget's: whether its code was set by the owner's clean turn or allowed since,
    # so a copy added outright keeps what a watch on it may push without asking.
    code_by_owner: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # Each `{name, sha256, filename, size, media_type}`: digests the library holds itself.
    files: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    preview_sha256: Mapped[str | None] = mapped_column(Text, nullable=True)
    # When that picture was drawn (0420); null for one packed before it was kept.
    preview_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The saved widget's research block and newest result (0435), the result kept current by
    # that widget's runs, so the phone and a share page draw today's research with no model.
    research: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    research_snapshot: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    source_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("app.agent_sessions.id", ondelete="SET NULL"),
        nullable=True,
    )
    # The chat widget it was saved from and what that widget was then (`library_digest`), so
    # the save card can say it is saved.
    source_widget_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.chat_widgets.id", ondelete="SET NULL"), nullable=True
    )
    source_digest: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ChatWidgetAnswer(Base):
    """The owner's Allow or Don't on a widget's ask card, kept until Dave's next turn in the chat
    is told (`told_at`). Its own table, not a column of the widget, since a declined new widget
    is deleted. Domain stamped like the widget's."""

    __tablename__ = "chat_widget_answers"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.agent_sessions.id", ondelete="CASCADE")
    )
    domain_code: Mapped[str] = mapped_column(Text, ForeignKey("app.domains.code"))
    widget_name: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text)
    change: Mapped[str] = mapped_column(Text)
    answered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    told_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AgentMemory(Base):
    """Working/behavioral memory as rows rendered as MD (docs/reference/ASSISTANT.md
    "Memory model"). Owner-only, domain-narrowed; behavioral tiers are
    owner-confirmed-write only (invariant #3). Append-only revisions: a delta
    edit writes a new row and points the old one's `superseded_by` at it."""

    __tablename__ = "agent_memory"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    principal_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.principals.id")
    )
    # Behavioral/core memory references the owner subject only; plain uuid (no FK),
    # matching agent_sessions.subject_ids.
    subject_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    domain_code: Mapped[str] = mapped_column(Text, ForeignKey("app.domains.code"))
    block_kind: Mapped[str] = mapped_column(Text)  # core | task | self_semantic
    body_md: Mapped[str] = mapped_column(Text)
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    superseded_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.agent_memory.id"), nullable=True
    )
    source: Mapped[str] = mapped_column(
        Text, default="owner_confirmed", server_default="owner_confirmed"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AgentEpisode(Base):
    """A conversation/task trace — auto-appended, never citable. Scoped to the
    SET of domains the turn touched (`domain_scopes`); a multi-scope episode is
    visible only to a session holding all of them (invariant #4). The
    segregated-namespace `embedding` (its own table, filled via SQL like
    chunks.embedding) keeps an episode from ever matching as a citable chunk."""

    __tablename__ = "agent_episodes"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.agent_sessions.id", ondelete="SET NULL"), nullable=True
    )
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.runs.id", ondelete="SET NULL"), nullable=True
    )
    domain_scopes: Mapped[list[str]] = mapped_column(ARRAY(Text))
    body: Mapped[str] = mapped_column(Text)
    importance: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    embedding_model: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_accessed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class AgentEpisodeRef(Base):
    """A pointer (note/fact/entity id) from an episode back into the cited graph —
    never a copy (invariant #2). Cascades with its episode; the note FK is the
    purge target when a note is deleted (invariant #11). Exactly one id is set."""

    __tablename__ = "agent_episode_refs"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    episode_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.agent_episodes.id", ondelete="CASCADE")
    )
    note_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.notes.id", ondelete="CASCADE"), nullable=True
    )
    fact_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.facts.id", ondelete="CASCADE"), nullable=True
    )
    entity_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.entities.id", ondelete="CASCADE"), nullable=True
    )
