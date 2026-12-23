"""make_video's `span`: a revised draft re-rendered only where it changed, spliced into the
chat's earlier full-quality video (jbrain.agent.videomaketools), on the rig of
test_videomaketools.py: the real service against the faked sidecar."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from jbrain.agent.loop import ToolOutput
from jbrain.videorender import SPLICE_BASE
from tests.unit.test_video_span_service import _members

# The autouse fixture that patches the session for the tools and the service.
from tests.unit.test_videomaketools import PAGE, Rig, _done, _rig, _scoped  # noqa: F401

BASE = b"\x00\x00\x00\x18ftypmp42" + b"earlier" * 20


async def _draft(rig: Rig) -> str:
    return str(rig.drafts.add(await rig.blobs.put(PAGE.encode())).id)


async def _earlier(rig: Rig) -> Any:
    return rig.videos.add(
        status="ready",
        quality="standard",
        width=1920,
        height=1080,
        duration_s=12.0,
        blob_sha256=await rig.blobs.put(BASE),
        html_sha256=await rig.blobs.put(PAGE.encode()),
    )


async def test_a_span_of_a_draft_is_spliced_into_the_chats_earlier_video() -> None:
    rig = _rig()
    earlier = await _earlier(rig)
    rig.sidecar.scripts.append(_done(360))
    out = await rig.call("make_video", {"draft_id": await _draft(rig), "span": [4, 8]})
    assert isinstance(out, ToolOutput) and out.view is not None
    assert out.startswith(f"The span: 4-8 s rendered and spliced into a copy of video {earlier.id}")
    new = list(rig.videos.rows)[-1]
    assert await rig.service.wait(new, 5)
    assert (rig.sidecar.started[-1]["start_s"], rig.sidecar.started[-1]["end_s"]) == ("4.0", "8.0")
    assert _members(next(iter(rig.sidecar.jobs.values())).project)[SPLICE_BASE] == BASE


async def test_into_video_id_names_the_video_and_a_misfit_renders_whole() -> None:
    rig = _rig()
    draft_render = rig.videos.add(
        status="ready", quality="draft", width=1920, height=1080, blob_sha256="d" * 64
    )
    await _earlier(rig)
    out = await rig.call(
        "make_video",
        {"draft_id": await _draft(rig), "span": "[4, 8]", "into_video_id": str(draft_render.id)},
    )
    assert out.startswith("The span: rendered whole:") and "is a draft" in out
    assert await rig.service.wait(list(rig.videos.rows)[-1], 5)
    assert "start_s" not in rig.sidecar.started[-1]


async def test_an_unknown_into_video_starts_nothing() -> None:
    rig = _rig()
    out = await rig.call(
        "make_video", {"draft_id": await _draft(rig), "span": [4, 8], "into_video_id": "deadbeef0"}
    )
    assert out == "No video with that id is in this chat."
    assert rig.videos.rows == {}


@pytest.mark.parametrize(
    ("args", "says"),
    [
        ({"recipe": "slideshow", "span": [1, 2]}, "span goes with draft_id"),
        ({"span": [3, 2]}, "span must be [from_s, to_s]"),
        ({"span": [1]}, "span must be [from_s, to_s]"),
        ({"span": "soon"}, "span must be [from_s, to_s]"),
        ({"span": [True, 2]}, "span must be [from_s, to_s]"),
        ({"span": [20, 30]}, "past the page's 12 s"),
    ],
)
async def test_a_bad_span_is_a_sentence_and_starts_nothing(args: dict[str, Any], says: str) -> None:
    rig = _rig()
    if "recipe" not in args:
        args = {**args, "draft_id": await _draft(rig)}
    out = await rig.call("make_video", args)
    assert says in out
    assert rig.videos.rows == {}


async def test_a_draft_clip_of_a_span_is_not_flagged_as_short(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jbrain.video import qc

    rig = _rig()
    monkeypatch.setattr(qc, "black_ends", lambda *_: asyncio.sleep(0, (0.0, 0.0)))
    rig.sidecar.scripts.append(_done(120))
    out = await rig.call(
        "make_video", {"draft_id": await _draft(rig), "span": [4, 8], "quality": "draft"}
    )
    assert "draft clip of 4-8 s" in out
    new = list(rig.videos.rows)[-1]
    assert await rig.service.wait(new, 5)
    row = rig.videos.rows[new]
    row.status, row.duration_s = "ready", 4.0
    status = await rig.call("video_status", {"video_id": str(new)})
    assert "declares" not in status
    # Its length is still checked, against the span it rendered.
    row.duration_s = 2.0
    assert "it runs 2 s, but its page declares 4 s" in await rig.call(
        "video_status", {"video_id": str(new)}
    )
