"""The owner's phone alarms and timers (docs/archive/OWNER_NOTIFICATIONS_PLAN.md N3).

Two kinds of caller, both the owner:

- the Alarms screen (and jerv, through `alarms.tools`): list, add, change, delete;
- the phone: `GET /alarms/sync?after=` for everything changed since the version it holds,
  tombstones included, and `POST /alarms/{id}/events` for what it rang and what the owner
  did (stopped, snoozed, or missed after 10 minutes).

Separate from the desk panel's alarms (`api/panel_alarms.py`): the owner, 2026-12-22, keeps
the two systems apart, and neither rings the other.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import AwareDatetime, BaseModel, Field, field_validator

from jbrain.alarms.repo import LABEL_MAX, Alarm, NotForTimers, SqlAlarmRepo, TooMany, next_ring
from jbrain.api.deps import OwnerDep
from jbrain.api.notes import ctx_for

router = APIRouter(tags=["alarms"])

_SEQ_MAX = 2**63 - 1


def _repo(request: Request) -> SqlAlarmRepo:
    return request.app.state.alarm_repo


def _zone_ok(value: str) -> str:
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError("an IANA time zone, e.g. America/New_York") from exc
    return value


class AlarmOut(BaseModel):
    id: str
    kind: Literal["alarm", "timer"]
    label: str
    minute: int | None
    days: int
    zone: str
    duration_s: int | None
    fire_at: str | None
    ring_at: str | None = None
    sound: str
    snooze_min: int
    enabled: bool
    session_id: str | None
    last_event: str | None
    last_event_at: str | None
    version: int
    deleted: bool
    next_ring: str | None = None


def _out(alarm: Alarm, now: datetime | None = None) -> AlarmOut:
    ring = next_ring(alarm, now or datetime.now(UTC))
    return AlarmOut(**alarm.wire(), next_ring=ring.isoformat() if ring else None)


class AlarmIn(BaseModel):
    minute: int = Field(ge=0, le=1439)
    days: int = Field(default=0, ge=0, le=127)
    zone: str = "America/New_York"
    label: str = Field(default="", max_length=LABEL_MAX)
    sound: Literal["beacon", "chime", "rise"] = "beacon"
    snooze_min: int = Field(default=10, ge=1, le=30)

    _zone = field_validator("zone")(_zone_ok)


class TimerIn(BaseModel):
    seconds: int = Field(ge=1, le=86400)
    label: str = Field(default="", max_length=LABEL_MAX)


class AlarmPatch(BaseModel):
    minute: int | None = Field(default=None, ge=0, le=1439)
    days: int | None = Field(default=None, ge=0, le=127)
    zone: str | None = None
    label: str | None = Field(default=None, max_length=LABEL_MAX)
    sound: Literal["beacon", "chime", "rise"] | None = None
    snooze_min: int | None = Field(default=None, ge=1, le=30)
    enabled: bool | None = None

    @field_validator("zone")
    @classmethod
    def _zone(cls, value: str | None) -> str | None:
        return None if value is None else _zone_ok(value)


class EventIn(BaseModel):
    event: Literal["rang", "stopped", "snoozed", "missed"]
    # The phone's clock, with its offset: a naive time would be read in the box's zone.
    at: AwareDatetime


class SyncOut(BaseModel):
    alarms: list[AlarmOut]
    version: int
    # The newest version the box has. Below what the phone holds, the box was restored or
    # replaced: the phone starts over from 0.
    head: int


@router.get("/alarms")
async def list_alarms(request: Request, principal: OwnerDep) -> list[AlarmOut]:
    now = datetime.now(UTC)
    return [_out(a, now) for a in await _repo(request).live(ctx_for(principal))]


@router.post("/alarms", status_code=201)
async def add_alarm(request: Request, principal: OwnerDep, body: AlarmIn) -> AlarmOut:
    try:
        alarm = await _repo(request).create_alarm(ctx_for(principal), **body.model_dump())
    except TooMany:
        raise HTTPException(409, "at most 50 alarms and timers") from None
    return _out(alarm)


@router.post("/alarms/timers", status_code=201)
async def add_timer(request: Request, principal: OwnerDep, body: TimerIn) -> AlarmOut:
    try:
        timer = await _repo(request).create_timer(
            ctx_for(principal), seconds=body.seconds, label=body.label
        )
    except TooMany:
        raise HTTPException(409, "at most 50 alarms and timers") from None
    return _out(timer)


@router.get("/alarms/sync")
async def sync_alarms(
    request: Request, principal: OwnerDep, after: int = Query(default=0, ge=0, le=_SEQ_MAX)
) -> SyncOut:
    """Every change past `after`, deletes included, and the version to hold next."""
    rows, version, head = await _repo(request).changes(ctx_for(principal), after)
    now = datetime.now(UTC)
    return SyncOut(alarms=[_out(a, now) for a in rows], version=version, head=head)


def _uuid(alarm_id: str) -> str:
    try:
        return str(uuid.UUID(alarm_id))
    except ValueError:
        raise HTTPException(404, "no such alarm") from None


@router.patch("/alarms/{alarm_id}")
async def change_alarm(
    request: Request, principal: OwnerDep, alarm_id: str, body: AlarmPatch
) -> AlarmOut:
    try:
        got = await _repo(request).update(
            ctx_for(principal), _uuid(alarm_id), **body.model_dump(exclude_none=True)
        )
    except NotForTimers:
        raise HTTPException(409, "a timer's end can't change; only its label and switch") from None
    if got is None:
        raise HTTPException(404, "no such alarm")
    return _out(got)


@router.delete("/alarms/{alarm_id}", status_code=204)
async def delete_alarm(request: Request, principal: OwnerDep, alarm_id: str) -> Response:
    if not await _repo(request).delete(ctx_for(principal), _uuid(alarm_id)):
        raise HTTPException(404, "no such alarm")
    return Response(status_code=204)


@router.post("/alarms/{alarm_id}/events")
async def alarm_event(
    request: Request, principal: OwnerDep, alarm_id: str, body: EventIn
) -> AlarmOut:
    """What the phone rang and what the owner did with it."""
    got = await _repo(request).record_event(
        ctx_for(principal), _uuid(alarm_id), body.event, body.at
    )
    if got is None:
        raise HTTPException(404, "no such alarm")
    return _out(got)
