"""Which chat may talk and listen through a camera, and until when (DOOR_TALK_PLAN.md §4).

Jeff (2026-12-22): *"a session would be taking over a camera, and that would be something that
would need approval for me. And maybe that approval would be a timed thing."* So a chat holds a
camera's microphone and speaker only after the owner approves a card for a set time, and one
chat holds a camera at once: approving another chat takes it from the first. The owner can
let go of it early. Stills and moves keep their own rules (`LAN_CAMERAS_PLAN.md`).

One owner-only settings row (`CAMERA_TALK_KEY`), `{camera_id: {"chat": id, "until": epoch}}`.
Only the owner's routes write it; a tool only reads it, so the model can ask for a camera but
never hand itself one.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from jbrain.cameras.config import CameraStore
from jbrain.db.session import SessionContext
from jbrain.settings_store import JCONTROL_CHAT_GRANT_S

CAMERA_TALK_KEY = "camera_talk_grants"
# The card's timed choices, in minutes. The fourth, "This chat" (None), is meant to last as
# long as the chat, but nothing ends a chat that stays open, so it is capped like JControl's
# "This chat" (`JCONTROL_CHAT_GRANT_S`, a week) rather than held for good (owner, 2026-12-22:
# "for a set amount of time or for until the session ends"). The owner can release it early.
GRANT_MINUTES = (15, 60, 240)
DEFAULT_MINUTES = 15
CHAT_GRANT_S = JCONTROL_CHAT_GRANT_S


@dataclass(frozen=True)
class TalkGrant:
    camera_id: str
    chat_id: str
    until: float


def _live(raw: Any, now: float) -> dict[str, TalkGrant]:
    out: dict[str, TalkGrant] = {}
    for camera_id, entry in raw.items() if isinstance(raw, dict) else []:
        if not isinstance(entry, dict):
            continue
        chat, until = entry.get("chat"), entry.get("until")
        if (
            isinstance(chat, str)
            and chat
            and isinstance(until, int | float)
            and not isinstance(until, bool)
            and until > now
        ):
            out[str(camera_id)] = TalkGrant(str(camera_id), chat, float(until))
    return out


def _dump(grants: dict[str, TalkGrant]) -> dict[str, dict[str, Any]]:
    return {k: {"chat": g.chat_id, "until": g.until} for k, g in grants.items()}


class TalkGrants:
    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        # One api process: this keeps two writes from each reading the row the other is
        # about to replace, which would drop one grant or resurrect a released one.
        self._write = asyncio.Lock()

    async def all(self, store: CameraStore, ctx: SessionContext) -> dict[str, TalkGrant]:
        return _live(await store.get(ctx, CAMERA_TALK_KEY, {}), self._clock())

    async def holder(
        self, store: CameraStore, ctx: SessionContext, camera_id: str
    ) -> TalkGrant | None:
        return (await self.all(store, ctx)).get(camera_id)

    async def held_by(
        self, store: CameraStore, ctx: SessionContext, camera_id: str, chat_id: str | None
    ) -> bool:
        grant = await self.holder(store, ctx, camera_id)
        return grant is not None and bool(chat_id) and grant.chat_id == chat_id

    async def grant(
        self,
        store: CameraStore,
        ctx: SessionContext,
        camera_id: str,
        chat_id: str,
        minutes: int | None = DEFAULT_MINUTES,
    ) -> TalkGrant:
        """Give the camera to `chat_id` for `minutes` (None: "This chat"), taking it from any
        chat holding it. Expired grants are dropped in the same write, so the row stays as
        small as the live ones."""
        if minutes is not None and minutes not in GRANT_MINUTES:
            raise ValueError(f"minutes must be one of {GRANT_MINUTES} or None")
        async with self._write:
            now = self._clock()
            grants = _live(await store.get(ctx, CAMERA_TALK_KEY, {}), now)
            span = CHAT_GRANT_S if minutes is None else minutes * 60
            made = TalkGrant(camera_id, chat_id, now + span)
            grants[camera_id] = made
            await store.upsert(ctx, CAMERA_TALK_KEY, _dump(grants))
        return made

    async def release(self, store: CameraStore, ctx: SessionContext, camera_id: str) -> bool:
        async with self._write:
            grants = _live(await store.get(ctx, CAMERA_TALK_KEY, {}), self._clock())
            had = grants.pop(camera_id, None) is not None
            await store.upsert(ctx, CAMERA_TALK_KEY, _dump(grants))
        return had
