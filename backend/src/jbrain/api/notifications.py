"""The owner notifications stream — self-hosted push delivery.

The native owner app opens one SSE connection here over its own connection to the box; the
server streams `Notification` events it renders as local device notifications. No third
party, no FCM: the owner's own device talking to the owner's own server. Auth is the owner
gate (a non-owner 403s); publishing lives in `jbrain.notify`.

Catch-up (docs/archive/OWNER_NOTIFICATIONS_PLAN.md N1): each event carries its outbox `seq` as
the SSE `id`. A reconnect names where it got to (`?after=`, or the standard `Last-Event-ID`
header); an enrolled phone that names nothing resumes from the cursor it last acknowledged
(`POST /notifications/ack`). The stored events after that point replay first, then live ones,
with any live event the replay already carried skipped.
"""

import asyncio
import json
from collections.abc import AsyncGenerator, Awaitable, Callable

import structlog
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from jbrain.api.deps import OwnerDep
from jbrain.api.notes import ctx_for
from jbrain.api.settings import SettingsStoreDep
from jbrain.notify.bus import Notification, NotifyBus
from jbrain.notify.channels import CHANNELS, routed
from jbrain.notify.outbox import OwnerMissing, SqlOwnerOutbox
from jbrain.owner_tunnel.devices import OwnerDeviceInfo
from jbrain.owner_tunnel.guard import STATE_KEY

log = structlog.get_logger()
router = APIRouter()

# Emit an SSE keepalive comment when no event arrives for this long, so an idle path doesn't
# drop the long-lived connection. Under Cloudflare's ~100 s idle cut with room to spare, and
# long enough that a phone in Doze isn't woken for nothing.
_KEEPALIVE_S = 60.0
# The outbox's `seq` is a Postgres bigint.
_SEQ_MAX = 2**63 - 1


def _bus(request: Request) -> NotifyBus:
    return request.app.state.notify_bus


def _outbox(request: Request) -> SqlOwnerOutbox | None:
    return getattr(request.app.state, "notify_outbox", None)


def _device(request: Request) -> OwnerDeviceInfo | None:
    """The enrolled phone this request came through, when it came over the owner site."""
    return request.scope.get("state", {}).get(STATE_KEY)


def wire(note: Notification) -> dict[str, object]:
    note = routed(note)
    return {
        "kind": note.kind,
        "title": note.title,
        "body": note.body,
        "ref": note.ref,
        "channel": note.channel,
        "open": note.open,
        "collapse": note.collapse,
        "private": note.private,
        "signal": note.signal,
        "seq": note.seq,
        "id": note.id,
    }


def sse_event(note: Notification) -> bytes:
    """One notification as an SSE frame: its `seq` as the event id when it was stored, so the
    client's reconnect can say where it got to."""
    head = f"id: {note.seq}\n" if note.seq else ""
    return f"{head}data: {json.dumps(wire(note))}\n\n".encode()


async def stream_notifications(
    bus: NotifyBus,
    is_disconnected: Callable[[], Awaitable[bool]],
    *,
    keepalive_s: float = _KEEPALIVE_S,
    replay: Callable[[], Awaitable[list[Notification]]] | None = None,
) -> AsyncGenerator[bytes, None]:
    """Yield SSE frames for one connection until the client disconnects: an opening
    comment (flushes headers past a buffering proxy), the replayed backlog, each published
    notification, and a keepalive comment on idle. Subscribes before the replay so nothing
    published during it is missed. Unsubscribes on exit however the loop ends."""
    q = bus.subscribe()
    try:
        yield b": connected\n\n"
        replayed = 0
        if replay is not None:
            for note in await replay():
                replayed = max(replayed, note.seq)
                yield sse_event(note)
        while not await is_disconnected():
            try:
                note = await asyncio.wait_for(q.get(), timeout=keepalive_s)
            except TimeoutError:
                yield b": keepalive\n\n"
                continue
            if note.seq and note.seq <= replayed:
                continue
            yield sse_event(note)
    finally:
        bus.unsubscribe(q)


def _int_or_none(raw: str | None) -> int | None:
    raw = (raw or "").strip()
    if not (raw.isascii() and raw.isdigit() and len(raw) <= 18):
        return None
    return int(raw)


@router.get("/notifications/stream")
async def notifications_stream(
    request: Request,
    principal: OwnerDep,
    after: int | None = Query(default=None, ge=0, le=_SEQ_MAX),
) -> StreamingResponse:
    """Stream owner notifications as SSE until the client disconnects (owner-only)."""
    outbox = _outbox(request)
    device = _device(request)
    start = after if after is not None else _int_or_none(request.headers.get("last-event-id"))
    device_id = device.id if device is not None else None
    replay: Callable[[], Awaitable[list[Notification]]] | None = None
    if outbox is not None and (start is not None or device_id is not None):
        store = outbox

        async def _replay() -> list[Notification]:
            try:
                if start is not None:
                    point = start
                else:
                    point = await store.cursor(device_id) if device_id else 0
                return await store.since(point)
            except OwnerMissing:
                return []
            except Exception:
                log.warning("notify.replay_failed", exc_info=True)
                return []

        replay = _replay

    return StreamingResponse(
        stream_notifications(_bus(request), request.is_disconnected, replay=replay),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


#: A test may land on any channel but the phone's own alarm one, which the box never rings.
TEST_CHANNELS = tuple(c for c in CHANNELS if c != "alarms")


class TestIn(BaseModel):
    channel: str = "replies"


class TestOut(BaseModel):
    channel: str
    # How many phone streams were open when it was sent: 0 means no phone got it. It is not
    # stored, so a phone that connects later doesn't get it.
    listening: int


def send_test(bus: NotifyBus, channel: str) -> TestOut:
    """One test notification down the stream real ones take, so a phone can be checked without
    jerv. Live only, never stored. A tap opens the app's front page."""
    if channel not in TEST_CHANNELS:
        raise HTTPException(422, f"channel must be one of {', '.join(TEST_CHANNELS)}")
    bus.publish_live(
        Notification(
            kind="test",
            title="Test notification",
            body=f"From the box, on the {channel.replace('_', ' ')} channel.",
            channel=channel,
            collapse="test",
        )
    )
    return TestOut(channel=channel, listening=bus.subscriber_count)


@router.post("/notifications/test")
async def notifications_test(
    request: Request, principal: OwnerDep, body: TestIn | None = None
) -> TestOut:
    """Settings' "Send a test notification"."""
    return send_test(_bus(request), (body or TestIn()).channel)


class NotifySettings(BaseModel):
    # "jerv answered" pop-ups for chats the owner wrote in; questions to him go regardless.
    replies: bool


@router.get("/notifications/settings")
async def notification_settings(principal: OwnerDep, store: SettingsStoreDep) -> NotifySettings:
    return NotifySettings(replies=await store.notify_replies(ctx_for(principal)))


@router.put("/notifications/settings")
async def set_notification_settings(
    principal: OwnerDep, store: SettingsStoreDep, body: NotifySettings
) -> NotifySettings:
    await store.set_notify_replies(ctx_for(principal), body.replies)
    return NotifySettings(replies=await store.notify_replies(ctx_for(principal)))


class AckIn(BaseModel):
    seq: int = Field(ge=0, le=_SEQ_MAX)


class AckOut(BaseModel):
    acked_seq: int


@router.post("/notifications/ack")
async def notifications_ack(request: Request, principal: OwnerDep, body: AckIn) -> AckOut:
    """An enrolled phone says it has shown everything up to `seq`. Only a phone has a cursor:
    a request that did not come through the owner site is refused."""
    outbox = _outbox(request)
    device = _device(request)
    if outbox is None:
        raise HTTPException(503, "notifications are not stored on this box")
    if device is None:
        raise HTTPException(409, "only an enrolled phone keeps a notification cursor")
    return AckOut(acked_seq=await outbox.ack(device.id, body.seq))
