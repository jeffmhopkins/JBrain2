"""The api's one way to put something on one of the house's TVs, and take it down.

Every cast the api makes goes through `Screens`, over the sidecar's protocol (deploy/cast):
a notice's frame, a clip, a YouTube video, a camera's live picture, and the pairing code.
It records nothing. `CastService` keeps the week-long record of notices on top of it. The
pairing code uses it bare, because its frame holds an enrollment code that must never be
kept. So `Screens` never logs or stores what it casts, only the outcome. The debug console's
test card is the one cast that goes to the sidecar bare (api/debug_cast.py): a probe of the TV
itself.
"""

from __future__ import annotations

import base64
import re
from collections.abc import Awaitable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import structlog
from fastapi import HTTPException

from jbrain.cast.sidecar import CAST_TIMEOUT_S, Sidecar

log = structlog.get_logger()

#: A clip of up to 2 GB crosses to the sidecar in one request, which then casts
#: it under the cast's own allowance (sidecar.CAST_TIMEOUT_S) before it answers.
CLIP_UPLOAD_TIMEOUT_S = 410.0
#: The sidecar launches the TV's YouTube app (up to 45 s from off, 30 s more for one slow to
#: answer, and once more if a waking TV closes it), waits for it to speak YouTube, hands it the
#: video over YouTube's lounge API (a few 10 s requests), and watches it stay up (up to 15 s,
#: never resent) before it answers, after the same connection and queue checks as any cast:
#: about 270 s at worst.
YOUTUBE_TIMEOUT_S = 300.0
#: A live cast opens the receiver like a still does.
LIVE_TIMEOUT_S = CAST_TIMEOUT_S
#: A take-down waits on the TV's lock, which a cast's launches and the watch that it stays up
#: can hold for about 280 s at worst (deploy/cast/tvs.py). One that
#: times out is still remembered by the sidecar and taken down at the cast's next look.
STOP_TIMEOUT_S = 300.0
#: A volume change waits up to 10 s behind a cast launching, then the TV has 5 s for the
#: level and 5 s more for an unmute (deploy/cast/tvs.py).
VOLUME_TIMEOUT_S = 30.0
#: The same wait behind a launch, then the TV has 8 s for a play, pause or seek.
CONTROL_TIMEOUT_S = 30.0
#: Said for a TV the sidecar can't see (a 404, or missing from its list).
NOT_ON_NETWORK = "not on the network"
#: The sidecar watches a cast stay up before it answers, and sends it again once if the TV
#: closes it (deploy/cast/tvs.py CONFIRM_STEADY_S): these are the two answers that are not
#: "it's playing".
CLOSED_BY_TV = "the TV closed it as it opened, and again on the retry"
#: A launch the TV never finished: pychromecast's RequestTimeout, the sidecar's AppNotReady.
NO_PLAYER = "the TV didn't open its player in time"
#: Any other failure the sidecar answers as `<exception name>: <its text>`.
COULDNT_PLAY = "the TV couldn't play it"
_LAUNCH_ERRORS = frozenset({"RequestTimeout", "AppNotReady"})
_RAISED = re.compile(r"([A-Za-z_]\w*): ")
#: The YouTube route's words end in the exception's name alone (deploy/cast/server.py).
_NAMED = re.compile(r"(.*) \(([A-Za-z_]\w*)\)")
NOT_SEEN_YET = "sent, but the TV hasn't shown it playing yet"


@dataclass(frozen=True)
class TvOutcome:
    tv_id: str
    name: str
    outcome: str
    why: str
    cast_id: str | None = None


#: The outcomes that mean the cast went up on that TV.
UP = frozenset({"shown", "woke"})


class Screens:
    def __init__(self, sidecar: Sidecar) -> None:
        self._sidecar = sidecar

    async def list(self) -> dict[str, Any]:
        return await self._sidecar.call("GET", "/tvs")

    async def frame(
        self, tv_id: str, name: str, png: bytes, seconds: int, title: str, replace: bool | str
    ) -> TvOutcome:
        """A still. `replace` lets it take the place of the box's own cast still on that TV,
        or, given a cast id, only of that one."""
        return await self._outcome(
            tv_id,
            name,
            self._sidecar.call(
                "POST",
                f"/tvs/{tv_id}/cast",
                json={
                    "image_b64": base64.b64encode(png).decode(),
                    "seconds": seconds,
                    "title": title,
                    "replace": replace,
                },
                timeout_s=CAST_TIMEOUT_S,
            ),
        )

    async def clip(
        self,
        tv_id: str,
        name: str,
        clip: bytes | Path,
        seconds: int,
        title: str,
        replace: bool,
        loop: bool = False,
    ) -> TvOutcome:
        return await self._outcome(
            tv_id,
            name,
            self._sidecar.call(
                "POST",
                f"/tvs/{tv_id}/play",
                params={
                    "seconds": seconds,
                    "title": title[:80],
                    **({"replace": "1"} if replace else {}),
                    **({"loop": "1"} if loop else {}),
                },
                content=clip,
                timeout_s=CLIP_UPLOAD_TIMEOUT_S,
            ),
        )

    async def youtube(
        self,
        tv_id: str,
        name: str,
        video_id: str,
        seconds: int,
        replace: bool,
        loop: bool = False,
    ) -> TvOutcome:
        return await self._outcome(
            tv_id,
            name,
            self._sidecar.call(
                "POST",
                f"/tvs/{tv_id}/youtube",
                json={
                    "video_id": video_id,
                    "seconds": seconds,
                    "replace": replace,
                    **({"loop": True} if loop else {}),
                },
                timeout_s=YOUTUBE_TIMEOUT_S,
            ),
        )

    async def live(
        self,
        tv_id: str,
        name: str,
        stream: str,
        seconds: int,
        title: str,
        replace: str | bool | None,
    ) -> TvOutcome:
        return await self._outcome(
            tv_id,
            name,
            self._sidecar.call(
                "POST",
                f"/tvs/{tv_id}/live",
                json={
                    "src": stream,
                    "seconds": seconds,
                    "title": title[:80],
                    **({"replace": replace} if replace else {}),
                },
                timeout_s=LIVE_TIMEOUT_S,
            ),
        )

    async def stop(self, tv_id: str, cast_id: str) -> bool:
        """Take that cast down, if it is still the one on the screen (the sidecar checks).
        False when it was not, or the sidecar could not be reached."""
        try:
            out = await self._sidecar.call(
                "POST",
                f"/tvs/{tv_id}/stop",
                json={"cast_id": cast_id},
                timeout_s=STOP_TIMEOUT_S,
            )
        except HTTPException as exc:
            # The status alone: never what was cast.
            log.warning("cast.stop_failed", status=exc.status_code)
            return False
        return bool(out.get("stopped"))

    async def volume(self, tv_id: str, cast_id: str, level: float | None) -> dict[str, Any]:
        """The TV's volume (0..1), read, or set to `level` while that cast is still the one on
        its screen (the sidecar checks): `{"set", "volume", "muted", "why"}`."""
        body: dict[str, Any] = {"cast_id": cast_id}
        if level is not None:
            body["level"] = level
        return await self._sidecar.call(
            "POST", f"/tvs/{tv_id}/volume", json=body, timeout_s=VOLUME_TIMEOUT_S
        )

    async def control(
        self, tv_id: str, cast_id: str, op: str, seconds: float | None
    ) -> dict[str, Any]:
        """A remote's button (play, pause, seek, jump, mute, unmute, loop, unloop) for that
        cast's player, while it is still the one on the screen (the sidecar checks):
        `{"done", "why", "player"}`."""
        body: dict[str, Any] = {"cast_id": cast_id, "op": op}
        if seconds is not None:
            body["seconds"] = seconds
        return await self._sidecar.call(
            "POST", f"/tvs/{tv_id}/control", json=body, timeout_s=CONTROL_TIMEOUT_S
        )

    async def _outcome(self, tv_id: str, name: str, call: Awaitable[dict[str, Any]]) -> TvOutcome:
        try:
            out = await call
        except HTTPException as exc:
            detail = exc.detail if isinstance(exc.detail, dict) else {"error": exc.detail}
            if exc.status_code == 409:
                return TvOutcome(tv_id, name, "skipped", str(detail.get("why") or "in use"))
            if exc.status_code == 404:
                return TvOutcome(tv_id, name, "skipped", NOT_ON_NETWORK)
            error = str(detail.get("error") or detail)
            return TvOutcome(tv_id, name, "failed", _plain(tv_id, error))
        if out.get("on_tv") == "closed":
            return TvOutcome(tv_id, name, "failed", CLOSED_BY_TV)
        woke = out.get("state_before") == "standby"
        replaced = out.get("state_before") == "ours"
        return TvOutcome(
            tv_id,
            name,
            "woke" if woke else "shown",
            NOT_SEEN_YET
            if out.get("on_tv") == "loading"
            else "was off"
            if woke
            else "updated in place"
            if replaced
            else str(out.get("why_before") or ""),
            str(out.get("cast_id") or "") or None,
        )


def _plain(tv_id: str, error: str) -> str:
    """What a failed cast says to whoever pressed it: never an exception's own text, which
    the log keeps by name."""
    if named := _NAMED.fullmatch(error):
        log.warning("cast.failed", tv=tv_id, error=named.group(2))
        return NO_PLAYER if named.group(2) in _LAUNCH_ERRORS else named.group(1)[:200]
    if raised := _RAISED.match(error):
        log.warning("cast.failed", tv=tv_id, error=raised.group(1))
        return NO_PLAYER if raised.group(1) in _LAUNCH_ERRORS else COULDNT_PLAY
    return error[:200]
