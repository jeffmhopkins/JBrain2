"""Which cameras each chat may use, by name (DOOR_TALK_PLAN.md A1b).

Jeff (2026-12-22): *"a session would have a toggle in the setting as it would allowed. Maybe
even by camera name. And then pictures would be always allowed or video capture. And then
audio and chat interaction would be by approval only."* So a chat's Settings tab has a switch
per camera. With it on, jerv takes stills and moves that camera in the chat without asking;
with it off, the first look or move puts a card in the chat that switches it on. Hearing and
speaking always need the timed card on top (`talk_grants`), and approving that card switches
the camera on too.

One owner-only settings row (`CAMERA_CHAT_KEY`), `{chat_id: {camera_id: until}}`, where
`until` is None for a switch the owner turned on (it stays on until they turn it off) or an
epoch for a task run's window (`tasks.runner`), which ends by itself. Only the owner's routes,
the card's enact and the task runner write it; a tool only reads it.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Iterable
from typing import Any

from jbrain.cameras.config import CameraStore, load_cameras
from jbrain.db.session import SessionContext

CAMERA_CHAT_KEY = "camera_chat_switches"


def _is_until(value: object) -> bool:
    return value is None or (isinstance(value, int | float) and not isinstance(value, bool))


def _live(raw: Any, now: float) -> dict[str, dict[str, float | None]]:
    out: dict[str, dict[str, float | None]] = {}
    for chat, cams in raw.items() if isinstance(raw, dict) else []:
        kept = {
            str(c): (None if u is None else float(u))
            for c, u in (cams.items() if isinstance(cams, dict) else [])
            if _is_until(u) and (u is None or u > now)
        }
        if kept:
            out[str(chat)] = kept
    return out


class ChatCameras:
    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        # One api process: two writes must not each replace the row the other just read.
        self._write = asyncio.Lock()

    async def _all(self, store: CameraStore, ctx: SessionContext) -> dict[str, Any]:
        return _live(await store.get(ctx, CAMERA_CHAT_KEY, {}), self._clock())

    async def windows(
        self, store: CameraStore, ctx: SessionContext, chat_id: str
    ) -> dict[str, float | None]:
        """The cameras on in this chat, each with its end (None: until switched off)."""
        return dict((await self._all(store, ctx)).get(chat_id, {}))

    async def on_in(self, store: CameraStore, ctx: SessionContext, chat_id: str) -> set[str]:
        return set(await self.windows(store, ctx, chat_id))

    async def is_on(
        self, store: CameraStore, ctx: SessionContext, chat_id: str | None, camera_id: str
    ) -> bool:
        return bool(chat_id) and camera_id in await self.on_in(store, ctx, str(chat_id))

    async def switch(
        self,
        store: CameraStore,
        ctx: SessionContext,
        chat_id: str,
        camera_ids: Iterable[str],
        *,
        on: bool,
        seconds: float | None = None,
    ) -> None:
        """Turn cameras on (until switched off, or for `seconds`) or off in one chat, in one
        write. Expired entries are dropped in the same write. An owner's switch is never
        shortened by a task window: a camera already on for good stays on for good."""
        async with self._write:
            rows = await self._all(store, ctx)
            chat = rows.setdefault(chat_id, {})
            until = None if seconds is None else self._clock() + seconds
            for camera_id in camera_ids:
                if not on:
                    chat.pop(camera_id, None)
                elif not (camera_id in chat and chat[camera_id] is None):
                    chat[camera_id] = until
            if not chat:
                rows.pop(chat_id, None)
            await store.upsert(ctx, CAMERA_CHAT_KEY, rows)

    async def close_windows(self, store: CameraStore, ctx: SessionContext, chat_id: str) -> None:
        """End every timed window in one chat, leaving a switch the owner turned on."""
        async with self._write:
            rows = await self._all(store, ctx)
            chat = {c: u for c, u in rows.get(chat_id, {}).items() if u is None}
            if chat == rows.get(chat_id, {}):
                return
            if chat:
                rows[chat_id] = chat
            else:
                rows.pop(chat_id, None)
            await store.upsert(ctx, CAMERA_CHAT_KEY, rows)


class RunCameraOpener:
    """`tasks.runner.RunCameras`: a task whose Cameras group is on gets every camera
    switched on in its run's chat, for the run's window only."""

    def __init__(self, store: Callable[[], CameraStore], switches: ChatCameras) -> None:
        self._store = store
        self._switches = switches

    async def open_for_run(self, ctx: SessionContext, chat_id: str, seconds: float) -> None:
        cameras = await load_cameras(self._store(), ctx)
        if cameras:
            await self._switches.switch(
                self._store(), ctx, chat_id, [c.id for c in cameras], on=True, seconds=seconds
            )

    async def close_for_run(self, ctx: SessionContext, chat_id: str) -> None:
        await self._switches.close_windows(self._store(), ctx, chat_id)
