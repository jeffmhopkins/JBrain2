"""The watch's events for the open Home network screens (jbrain.lanwatch.events and
`GET /api/lan-devices/events`).

What is pinned: every subscriber hears a change, a status is told only when it changes, a
subscriber that falls behind is dropped and its stream ended, the stream opens with a comment,
sends a heartbeat when quiet, and is owner only (the router-level check in
test_lan_devices_api.py covers it; here, that the route is on that router).
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from jbrain.api import lan_devices
from jbrain.lanwatch import watch
from jbrain.lanwatch.events import LanEvents

from .test_lan_watch import NOW, _device


def test_every_subscriber_hears_a_change_and_a_status_only_when_it_changes() -> None:
    events = LanEvents()
    a, b = events.subscribe(), events.subscribe()
    events.change("d1", "online")
    events.status("ok")
    events.status("ok")
    events.status("failed")
    for q in (a, b):
        got = [q.get_nowait() for _ in range(q.qsize())]
        assert got == [
            {"type": "change", "device_id": "d1", "transition": "online"},
            {"type": "status", "state": "ok"},
            {"type": "status", "state": "failed"},
        ]
    events.unsubscribe(a)
    assert events.listening == 1


def test_a_subscriber_that_falls_behind_is_dropped() -> None:
    events = LanEvents(maxsize=2)
    slow, keeping_up = events.subscribe(), events.subscribe()
    for i in range(3):
        events.change(f"d{i}", "online")
        keeping_up.get_nowait()
    assert events.listening == 1
    # What it had is gone; it is told to end.
    assert slow.get_nowait() is None and slow.empty()


def test_announce_tells_the_screens() -> None:
    events = LanEvents()
    q = events.subscribe()
    watch.announce(None, [watch.Change(_device(notify=False), "offline", NOW, NOW)], "UTC", events)
    assert q.get_nowait() == {"type": "change", "device_id": "d-01", "transition": "offline"}


async def _frames(gen: Any, n: int) -> list[bytes]:
    out = []
    for _ in range(n):
        out.append(await gen.__anext__())
    return out


async def test_the_stream_opens_beats_and_carries_events() -> None:
    events = LanEvents()
    gone = {"v": False}

    async def disconnected() -> bool:
        return gone["v"]

    gen = lan_devices.stream_events(events, disconnected, heartbeat_s=0.01)
    assert await gen.__anext__() == b": connected\n\n"
    assert await gen.__anext__() == b": heartbeat\n\n"
    events.change("d1", "online")
    frame = await gen.__anext__()
    while frame == b": heartbeat\n\n":
        frame = await gen.__anext__()
    assert json.loads(frame.decode().removeprefix("data: ")) == {
        "type": "change",
        "device_id": "d1",
        "transition": "online",
    }
    gone["v"] = True
    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(_frames(gen, 2), 1)
    assert events.listening == 0


async def test_a_dropped_subscribers_stream_ends() -> None:
    events = LanEvents(maxsize=1)

    async def connected() -> bool:
        return False

    gen = lan_devices.stream_events(events, connected, heartbeat_s=5)
    await gen.__anext__()
    events.change("d1", "online")
    events.change("d2", "online")
    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(gen.__anext__(), 1)


async def test_the_route_streams_and_is_owner_only() -> None:
    assert any(getattr(r, "path", "") == "/lan-devices/events" for r in lan_devices.router.routes)
    owner: Any = SimpleNamespace(id="o", label="me", kind="owner")
    bare: Any = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    with pytest.raises(HTTPException) as err:
        await lan_devices.device_events(bare, owner)
    assert err.value.status_code == 503
    req: Any = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(lan_events=LanEvents())),
        is_disconnected=lambda: asyncio.sleep(0, result=True),
    )
    resp = await lan_devices.device_events(req, owner)
    assert resp.media_type == "text/event-stream"
    assert resp.headers["cache-control"] == "no-cache"
