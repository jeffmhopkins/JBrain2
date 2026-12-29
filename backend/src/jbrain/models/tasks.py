"""Task ORM models (docs/mocks/tasks-launcher-README.md).

A `Task` is a saved prompt that spawns an agent session on a schedule (recurring /
one-off) or on demand. A `TaskRun` records one execution and points at the
`agent_session` it produced, so the owner can open the historical session. Both
tables are owner-only metadata (RLS `is_owner()`, like `agent_sessions`); the
agent's *reads* during a run still go through the session's narrowed firewall.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, Text, func
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from jbrain.models.core import Base


class TaskGroup(Base):
    """An owner-named bucket the Tasks surface sorts tasks into (GUI Direction B).
    `position` orders the groups themselves; a task's membership + intra-group order
    live on `Task.group_id` / `Task.position`. Owner-only metadata (RLS)."""

    __tablename__ = "task_groups"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    principal_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.principals.id")
    )
    name: Mapped[str] = mapped_column(Text)
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Task(Base):
    """A saved prompt + persona + schedule. `next_run_at` is the computed next fire
    (NULL for on-demand or a spent one-off); the scheduler claims rows whose
    `next_run_at <= now`."""

    __tablename__ = "tasks"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    principal_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.principals.id")
    )
    # The owner-named bucket this task sits in (NULL = the trailing "Ungrouped"
    # section); `position` is its 0-based rank within that bucket. Deleting a group
    # SET NULLs its tasks (they become ungrouped), never deleting them.
    group_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.task_groups.id", ondelete="SET NULL"), nullable=True
    )
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    name: Mapped[str] = mapped_column(Text, default="", server_default="")
    prompt: Mapped[str] = mapped_column(Text)
    # The persona the run executes as — its data access is the firewall, not a label
    # (a non-KB agent runs with empty read scopes). Constrained by a DB CHECK.
    agent: Mapped[str] = mapped_column(Text, default="jerv", server_default="jerv")
    # Selected read scope; only honored for a knowledge-base agent (curator).
    domain_scopes: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list, server_default="{}")
    # Schedule spec: kind ∈ on_demand|once|repeat; for repeat, freq ∈
    # daily|weekdays|weekly with `days` (Sun=0..Sat=6) for weekly + `time` "HH:MM";
    # for once, `run_at` is the absolute fire instant. `timezone` interprets `time`.
    schedule_kind: Mapped[str] = mapped_column(
        Text, default="on_demand", server_default="on_demand"
    )
    schedule_freq: Mapped[str | None] = mapped_column(Text, nullable=True)
    schedule_days: Mapped[list[int]] = mapped_column(
        ARRAY(Integer), default=list, server_default="{}"
    )
    schedule_time: Mapped[str | None] = mapped_column(Text, nullable=True)
    run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    timezone: Mapped[str] = mapped_column(Text, default="UTC", server_default="UTC")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # Delivery (the run's result is always saved to history; these are the extras).
    notify_push: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    home_card: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # What its runs may do without a card, and which tool groups they get (tasks/allowances.py).
    allowances: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    # The radio command that fires this task, when `schedule_kind == "on_command"`
    # (docs/plans/APRS_CONTROL_PLAN.md P4). The credential is PER COMMAND: burning one
    # command's codes cannot touch another's, and revoking one is deleting one row.
    command_word: Mapped[str | None] = mapped_column(Text, nullable=True)
    # A filter, never an authenticator: a callsign is plain bytes in a frame.
    command_callsign: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The shared secret, base32 as the owner copies it to the sending side once. Never
    # leaves the box after that — the API returns it only from a rotate, never a read.
    command_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Monotonic and forward-only: a match moves it PAST the matched value, which is what
    # makes it safe that everyone in range heard the code.
    command_counter: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    # Checked before any comparison, so a lockout cannot be worn down by guessing.
    command_failures: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    command_last_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The arming window — when the command is LISTENING, not when it runs. Empty means
    # always, while the task is enabled.
    command_days: Mapped[list[int]] = mapped_column(
        ARRAY(Integer), default=list, server_default="{}"
    )
    command_from: Mapped[str | None] = mapped_column(Text, nullable=True)
    command_until: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Disarm after firing once — the delivery-driver command. The disarm happens in the
    # same statement that burns the counter, so a duplicate of that transmission cannot
    # find it still armed.
    command_once: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # The saved place and the crossing that fire this task, when `schedule_kind == "on_place"`
    # (migration 0407), and the newest crossing it has read, so each is read once.
    place_entity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    place_transition: Mapped[str | None] = mapped_column(Text, nullable=True)
    place_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Whose crossing fires it: one of the owner's Tiles (0409), or NULL for their own phone.
    place_tile_uuid: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The "only if" rule tree (tasks/conditions.py, 0411), and a crossing still waiting on a
    # Tile check: {"at", "place_name", "tile_name"}.
    # `none_as_null`: None is SQL NULL, not the JSON `null` the CHECKs refuse.
    conditions: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    place_pending: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    # The watched home-network device whose going offline or coming back fires this task, when
    # `schedule_kind == "on_device"` (migration 0423); NULL once the owner stops watching it.
    # `device_seen_at` is the newest change of its history the task has read.
    # (The FK lives in the migration only: `app.lan_devices` has no ORM model to point at.)
    device_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    device_transition: Mapped[str | None] = mapped_column(Text, nullable=True)
    device_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TaskRun(Base):
    """One execution of a task. `session_id` points at the spawned agent session
    (ON DELETE SET NULL so deleting a chat doesn't break run history); the row
    cascades when its task is deleted."""

    __tablename__ = "task_runs"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.tasks.id", ondelete="CASCADE")
    )
    principal_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.principals.id")
    )
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.agent_sessions.id", ondelete="SET NULL"), nullable=True
    )
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    status: Mapped[str] = mapped_column(Text, default="running", server_default="running")
    # How it fired — schedule | manual (a "Run now").
    trigger: Mapped[str] = mapped_column(Text, default="schedule", server_default="schedule")
    # A short, owner-only excerpt of the answer for the run-history row.
    summary: Mapped[str] = mapped_column(Text, default="", server_default="")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    step_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cost_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TaskAttachment(Base):
    """A file a task hands every run (docs/plans/TASK_ATTACHMENTS_PLAN.md, migration 0359): a
    fixed copy over a content-addressed blob, made when the owner adds it, so the chat it came
    from can go. `domain_code` is the file's own firewall (RLS `has_domain_scope`); only the
    owner's unscoped routes write a row, never a run."""

    __tablename__ = "task_attachments"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.tasks.id", ondelete="CASCADE")
    )
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    name: Mapped[str] = mapped_column(Text, default="", server_default="")
    note: Mapped[str] = mapped_column(Text, default="", server_default="")
    read_at_start: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    domain_code: Mapped[str] = mapped_column(Text, ForeignKey("app.domains.code"))
    sha256: Mapped[str] = mapped_column(Text)
    filename: Mapped[str] = mapped_column(Text, default="", server_default="")
    media_type: Mapped[str] = mapped_column(Text, default="application/octet-stream")
    size_bytes: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    # Where the copy came from: {"from": "upload"} or {"from": "chat"|"kept", "chat_id",
    # "chat_title", "key", "title"}. Shown on the attachment's sheet, never read for access.
    source: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
