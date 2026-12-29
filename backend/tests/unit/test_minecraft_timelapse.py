"""The Minecraft bot's time-lapse (MINECRAFT_BOT_PLAN §B3): the recorder beside a goal, its
captions, which stills stay, the MP4 helper, and the debug routes. The store's SQL is in
tests/integration/test_bot_media_rls.py."""

from __future__ import annotations

import asyncio
import io
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from fastapi import HTTPException
from PIL import Image

from jbrain import media
from jbrain.api import debug_minecraft as dm
from jbrain.minecraft import bot as mc_bot
from jbrain.minecraft import botbrain, timelapse

OWNER: Any = SimpleNamespace(principal_kind="owner")
RUN = "0a0b0c0d-0000-4000-8000-000000000001"


def _jpeg(rgb: tuple[int, int, int] = (90, 120, 200), size: tuple[int, int] = (640, 360)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, rgb).save(buf, "JPEG")
    return buf.getvalue()


class FakeStore:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, int], bytes] = {}

    async def add(self, ctx: Any, run_id: str, kind: str, n: int, data: bytes) -> None:
        self.rows[(kind, n)] = data

    async def listing(self, ctx: Any, run_id: str) -> list[dict[str, Any]]:
        return [{"kind": k, "n": n, "bytes": len(d)} for (k, n), d in sorted(self.rows.items())]

    async def get(self, ctx: Any, run_id: str, kind: str, n: int) -> bytes | None:
        return self.rows.get((kind, n))

    async def delete_run(self, ctx: Any, run_id: str) -> int:
        n = len(self.rows)
        self.rows.clear()
        return n


def test_captions_clocks_and_stills() -> None:
    out = timelapse.caption(_jpeg(), "03:20  collect oak_log 10")
    with Image.open(io.BytesIO(out)) as im:
        assert im.size == (640, 360)
        px = np.asarray(im.convert("RGB")).astype(int)
    assert px[358, 320].sum() < px[10, 320].sum()  # the dark band along the bottom
    assert timelapse.clock_text(200.7) == "03:20" and timelapse.clock_text(-3) == "00:00"
    assert timelapse.stills([0, 1, 2]) == {0, 1, 2}
    kept = timelapse.stills(list(range(100)), 5)
    assert kept == {0, 25, 50, 74, 99} or (len(kept) == 5 and {0, 99} <= kept)


def test_a_step_label_names_the_verb_and_its_checked_arguments() -> None:
    assert botbrain.step_label("collect", {"block": "oak_log", "count": 10}) == (
        "collect oak_log 10"
    )
    assert botbrain.step_label("say", {"text": "hello everyone"}) == "say"
    assert botbrain.step_label("go_to", {"x": 1, "z": 2, "place": {"name": "x"}}) == "go_to 1 2"
    assert len(botbrain.step_label("collect", {"block": "a" * 99})) == 60


@pytest.fixture
def camera(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    state: dict[str, Any] = {"looks": 0, "fail": None}

    async def look(settings: Any, args: Any = None) -> dict[str, Any]:
        state["looks"] += 1
        if state["fail"] is not None:
            raise state["fail"]
        return {"view": True}

    async def picture(view: Any, camera: str, fmt: str = "PNG", atlas: Any = None) -> bytes:
        assert camera == "chase" and fmt == "JPEG"
        return _jpeg()

    monkeypatch.setattr(mc_bot, "look", look)
    monkeypatch.setattr(mc_bot, "picture", picture)
    return state


def _recorder(store: FakeStore, label: str = "", every_s: float = 0.01) -> timelapse.Recorder:
    return timelapse.Recorder(
        SimpleNamespace(),
        store,  # type: ignore[arg-type]
        OWNER,
        RUN,
        label=lambda: label,
        elapsed=lambda: 65.0,
        every_s=every_s,
    )


async def test_a_frame_is_captioned_and_kept_and_a_lost_one_is_skipped(
    camera: dict[str, Any],
) -> None:
    store = FakeStore()
    rec = _recorder(store, "collect oak_log 10")
    assert await rec.frame() and rec.n == 1 and ("frame", 0) in store.rows
    camera["fail"] = HTTPException(429, "the bot's camera is busy")
    assert not await rec.frame() and rec.n == 1
    camera["fail"] = RuntimeError("the database went away")
    assert not await rec.frame()  # never raises into the goal
    camera["fail"] = None
    rec.n = timelapse.FRAMES_MAX
    looks = camera["looks"]
    assert not await rec.frame() and camera["looks"] == looks  # the 240 cap: no look at all


async def test_the_recorder_runs_on_its_clock_and_when_poked(camera: dict[str, Any]) -> None:
    store = FakeStore()
    rec = _recorder(store, every_s=60)
    task = asyncio.create_task(rec.run())
    await asyncio.sleep(0.05)
    assert rec.n == 1  # one at the start
    rec.poke()
    await asyncio.sleep(0.05)
    assert rec.n == 2  # and one after the verb, without waiting the minute
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.skipif(not media.ffmpeg_available(), reason="needs ffmpeg")
async def test_frames_become_an_mp4() -> None:
    mp4 = await media.frames_to_mp4([_jpeg((i * 20, 80, 120)) for i in range(8)], fps=4)
    assert mp4[4:8] == b"ftyp"
    with pytest.raises(media.TranscodeError):
        await media.frames_to_mp4([], fps=4)
    with pytest.raises(media.TranscodeError):
        await media.frames_to_mp4([b"not a jpeg", b"nor this"], fps=4)


def _req(brain: Any) -> Any:
    return SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(bot_brain=brain)), state=SimpleNamespace()
    )


async def test_the_media_routes_serve_a_goals_video_and_frames() -> None:
    store = FakeStore()

    async def owner() -> Any:
        return OWNER

    brain = SimpleNamespace(media=store, owner=owner)
    req = _req(brain)
    with pytest.raises(HTTPException) as exc:
        await dm.minecraft_bot_run_video(RUN, req, None)  # type: ignore[arg-type]
    assert exc.value.status_code == 404
    store.rows[("video", 0)] = b"\x00\x00\x00\x18ftypisom"
    store.rows[("frame", 3)] = _jpeg()
    video = await dm.minecraft_bot_run_video(RUN, req, None)  # type: ignore[arg-type]
    assert video.media_type == "video/mp4"
    frame = await dm.minecraft_bot_run_frame(RUN, 3, req, None)  # type: ignore[arg-type]
    assert frame.media_type == "image/jpeg"
    with pytest.raises(HTTPException):
        await dm.minecraft_bot_run_frame(RUN, 4, req, None)  # type: ignore[arg-type]
    listed = await dm.minecraft_bot_run_media(RUN, req, None)  # type: ignore[arg-type]
    assert [m["kind"] for m in listed["media"]] == ["frame", "video"]
    assert await dm.minecraft_bot_run_media_delete(RUN, req, None) == {"deleted": 2}  # type: ignore[arg-type]
    assert req.state.debug_detail == f"minecraft bot media delete {RUN}"
    with pytest.raises(HTTPException) as exc:
        await dm.minecraft_bot_run_media(RUN, _req(SimpleNamespace(media=None)), None)  # type: ignore[arg-type]
    assert exc.value.status_code == 503


def test_a_goal_records_by_default_within_its_bounds() -> None:
    body = dm.BotGoalIn(goal="get wood")
    assert body.record and body.every_s == timelapse.EVERY_S_DEFAULT
    for bad in (4, 61):
        with pytest.raises(ValueError):
            dm.BotGoalIn(goal="get wood", every_s=bad)
