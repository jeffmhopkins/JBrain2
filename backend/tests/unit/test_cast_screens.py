"""`Screens`, the api's one way onto a TV: what each cast sends the sidecar, how each reply
reads as an outcome, and that a take-down never raises."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import HTTPException

from jbrain.cast import screens as S
from jbrain.cast import sidecar as cast_sidecar
from jbrain.cast.sidecar import CAST_TIMEOUT_S, Sidecar

TV = "0f4e6b0a-6c1e-4b0a-9a5e-3f1a2b3c4d5e"


class _Sidecar(Sidecar):
    def __init__(self, reply: dict[str, Any] | HTTPException) -> None:
        self.reply = reply
        self.calls: list[dict[str, Any]] = []

    async def call(self, method: str, path: str, **kw: Any) -> dict[str, Any]:
        self.calls.append({"method": method, "path": path, **kw})
        if isinstance(self.reply, HTTPException):
            raise self.reply
        return self.reply


async def test_a_frame_goes_as_base64_with_the_reconnect_allowance() -> None:
    side = _Sidecar({"cast_id": "c1", "state_before": "idle", "why_before": "nothing open"})
    out = await S.Screens(side).frame(TV, "Big TV", b"png", 30, "Hi", "c0")
    assert out == S.TvOutcome(TV, "Big TV", "shown", "nothing open", "c1")
    call = side.calls[0]
    assert call["path"] == f"/tvs/{TV}/cast" and call["timeout_s"] == CAST_TIMEOUT_S
    assert base64.b64decode(call["json"]["image_b64"]) == b"png"
    assert call["json"]["replace"] == "c0"


@pytest.mark.parametrize(
    ("reply", "outcome", "why"),
    [
        ({"cast_id": "c", "state_before": "standby"}, "woke", "was off"),
        ({"cast_id": "c", "state_before": "ours"}, "shown", "updated in place"),
        # The sidecar watched it stay up before it answered (deploy/cast/tvs.py `_confirm`).
        ({"cast_id": "c", "state_before": "standby", "on_tv": "playing"}, "woke", "was off"),
        ({"cast_id": "c", "state_before": "idle", "on_tv": "loading"}, "shown", S.NOT_SEEN_YET),
        ({"cast_id": "c", "state_before": "standby", "on_tv": "closed"}, "failed", S.CLOSED_BY_TV),
        (HTTPException(409, {"why": "Netflix · playing"}), "skipped", "Netflix · playing"),
        (HTTPException(404, {"error": "no such TV"}), "skipped", S.NOT_ON_NETWORK),
        (HTTPException(503, "cast sidecar unreachable"), "failed", "cast sidecar unreachable"),
        # The Parents set, 2026-12-29: the raw text reached the phone.
        (
            HTTPException(
                502, {"error": "RequestTimeout: Execution of start app CC1AD845 timed out"}
            ),
            "failed",
            S.NO_PLAYER,
        ),
        (HTTPException(502, {"error": "AppNotReady: CC1AD845"}), "failed", S.NO_PLAYER),
        (HTTPException(502, {"error": "OSError: [Errno 113] host"}), "failed", S.COULDNT_PLAY),
        (
            HTTPException(502, {"error": "the TV's YouTube app didn't take it (RequestTimeout)"}),
            "failed",
            S.NO_PLAYER,
        ),
        (
            HTTPException(502, {"error": "the TV's YouTube app didn't take it (KeyError)"}),
            "failed",
            "the TV's YouTube app didn't take it",
        ),
    ],
)
async def test_each_reply_reads_as_an_outcome(reply: Any, outcome: str, why: str) -> None:
    out = await S.Screens(_Sidecar(reply)).youtube(TV, "Big TV", "abcdefghijk", 60, False)
    assert (out.outcome, out.why) == (outcome, why)


async def test_a_live_cast_names_only_the_stream_and_a_replace_when_there_is_one() -> None:
    side = _Sidecar({"cast_id": "c"})
    await S.Screens(side).live(TV, "Big TV", "cam_abc", 300, "Porch · live", None)
    assert side.calls[0]["json"] == {"src": "cam_abc", "seconds": 300, "title": "Porch · live"}


async def test_a_clip_is_the_body_and_replace_a_flag() -> None:
    side = _Sidecar({"cast_id": "c"})
    await S.Screens(side).clip(TV, "Big TV", b"mp4", 40, "Song", True)
    call = side.calls[0]
    assert call["content"] == b"mp4" and call["params"]["replace"] == "1"


async def test_a_take_down_says_whether_it_stopped_and_never_raises() -> None:
    assert await S.Screens(_Sidecar({"stopped": True})).stop(TV, "c1") is True
    assert await S.Screens(_Sidecar({"stopped": False})).stop(TV, "c1") is False
    assert await S.Screens(_Sidecar(HTTPException(503, "down"))).stop(TV, "c1") is False


async def test_a_take_down_may_wait_out_a_youtube_launch_on_that_tv() -> None:
    side = _Sidecar({"stopped": True})
    await S.Screens(side).stop(TV, "c1")
    assert side.calls[0]["timeout_s"] == S.STOP_TIMEOUT_S


async def test_a_volume_read_sends_no_level_and_a_change_sends_one() -> None:
    side = _Sidecar({"set": True, "volume": 0.15})
    screens = S.Screens(side)
    await screens.volume(TV, "c1", None)
    await screens.volume(TV, "c1", 0.15)
    assert [c["json"] for c in side.calls] == [{"cast_id": "c1"}, {"cast_id": "c1", "level": 0.15}]
    assert side.calls[0]["path"] == f"/tvs/{TV}/volume"
    assert side.calls[0]["timeout_s"] == S.VOLUME_TIMEOUT_S


async def test_a_remote_button_names_its_cast_and_only_a_time_it_has() -> None:
    side = _Sidecar({"done": True, "player": {}})
    screens = S.Screens(side)
    await screens.control(TV, "c1", "pause", None)
    await screens.control(TV, "c1", "jump", -30.0)
    assert [c["json"] for c in side.calls] == [
        {"cast_id": "c1", "op": "pause"},
        {"cast_id": "c1", "op": "jump", "seconds": -30.0},
    ]
    assert side.calls[0]["path"] == f"/tvs/{TV}/control"


async def test_a_clip_on_disk_streams_with_its_length_declared(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sidecar sizes a clip by its Content-Length before it reads a byte, and a video of
    gigabytes must not be held in memory to send it: so a file goes in pieces, length first."""
    seen: list[tuple[httpx.Headers, bytes]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.headers, await request.aread()))
        return httpx.Response(200, json={"cast_id": "c"})

    class _Secrets:
        def read(self, name: str) -> bytes:
            return b"tok"

    monkeypatch.setattr(cast_sidecar, "_transport", httpx.MockTransport(handler))
    monkeypatch.setattr(cast_sidecar, "UPLOAD_CHUNK", 3)
    clip = tmp_path / "out.mp4"
    clip.write_bytes(b"0123456789")
    side = Sidecar(_Secrets(), "http://cast")  # type: ignore[arg-type]
    await S.Screens(side).clip(TV, "Big TV", clip, 40, "Song", False)
    ((headers, body),) = seen
    assert body == b"0123456789"
    assert headers["content-length"] == "10" and "transfer-encoding" not in headers


async def test_a_clip_cast_to_loop_says_so_and_only_then() -> None:
    side = _Sidecar({"cast_id": "c"})
    await S.Screens(side).clip(TV, "Big TV", b"mp4", 40, "Song", False, loop=True)
    await S.Screens(side).clip(TV, "Big TV", b"mp4", 40, "Song", False)
    assert side.calls[0]["params"]["loop"] == "1" and "loop" not in side.calls[1]["params"]
