"""`VideoRenderService` span renders: a revision rendered only where it changed and spliced into
the chat's earlier full-quality video, or a draft clip of the span alone, and every way the
earlier video can fail to fit, which renders the page whole and says why. Against the faked
sidecar and in-memory repos of `test_video_render_service.py`."""

from __future__ import annotations

import io
import tarfile
import uuid
from typing import Any

import pytest

from jbrain.models.video import GeneratedVideo
from jbrain.video import render
from jbrain.video.render import (
    VideoProjectError,
    assets_kept,
    check_span,
    page_source,
    with_source,
)
from jbrain.videorender import SPLICE_BASE, VideoRenderError

# The autouse fixtures that patch the session and undo each rig's patches.
from tests.unit.test_video_render_service import (  # noqa: F401
    Rig,
    _rig,
    _running,
    _scoped,
    _start,
    _strip_done,
    _unpatch,
)

# A page that declares its length and size, as a draft's page does.
SPAN_PAGE = (
    "<!doctype html><html><head><title>t</title></head><body>"
    '<div id="root" data-composition-id="v" data-start="0" data-duration="60"'
    ' data-width="1280" data-height="720"></div></body></html>'
)
BASE = b"\x00\x00\x00\x18ftypmp42" + b"base" * 50


def _members(project: bytes) -> dict[str, bytes]:
    with tarfile.open(fileobj=io.BytesIO(project)) as tar:
        return {m.name: f.read() for m in tar.getmembers() if (f := tar.extractfile(m)) is not None}


async def _earlier(rig: Rig, **over: Any) -> GeneratedVideo:
    """The chat's finished full-quality render of the page, before the revision."""
    values: dict[str, Any] = {
        "status": "ready",
        "quality": "standard",
        "duration_s": 60.0,
        "blob_sha256": await rig.blobs.put(BASE),
        "html_sha256": await rig.blobs.put(SPAN_PAGE.encode()),
    }
    values.update(over)
    return rig.videos.add(**values)


async def _span(rig: Rig, span: tuple[float, float] = (20, 30), **kw: Any) -> GeneratedVideo:
    args: dict[str, Any] = {"html": SPAN_PAGE, "quality": "standard", "span": span}
    args.update(kw)
    return await _start(rig, **args)


async def _done(rig: Rig, row: GeneratedVideo) -> dict[str, str]:
    """The finished render's start parameters."""
    assert await rig.service.wait(row.id, 5) is True
    return rig.sidecar.started[-1]


async def test_a_span_is_spliced_into_the_chats_earlier_video() -> None:
    rig = await _rig()
    earlier = await _earlier(rig)
    rig.sidecar.scripts.append(
        [_running(0, 450), {"state": "done", "done": 1800, "total": 1800, "spliced": True}]
    )
    row = await _span(rig)
    assert f"spliced into a copy of video {earlier.id}" in rig.service.span_note(row.id)
    started = await _done(rig, row)
    assert (started["start_s"], started["end_s"]) == ("20.0", "30.0")
    project = _members(next(iter(rig.sidecar.jobs.values())).project)
    assert project[SPLICE_BASE] == BASE
    # A new video: the earlier one stays as it was, and the new one is the whole length.
    assert row.id != earlier.id and row.status == "ready" and row.duration_s == 60.0
    assert earlier.status == "ready" and earlier.blob_sha256 == await rig.blobs.put(BASE)


async def test_the_renders_own_file_is_spliced_not_the_lighter_stream() -> None:
    rig = await _rig()
    original = b"\x00\x00\x00\x18ftypmp42" + b"orig" * 50
    await _earlier(rig, source_sha256=await rig.blobs.put(original))
    await _done(rig, await _span(rig))
    assert _members(next(iter(rig.sidecar.jobs.values())).project)[SPLICE_BASE] == original


@pytest.mark.parametrize(
    ("over", "why"),
    [
        ({"quality": "draft"}, "draft"),
        ({"width": 1920, "height": 1080}, "1920x1080"),
        ({"fps": 24}, "24 fps"),
        ({"duration_s": 45.0}, "runs 45 s"),
        ({"status": "failed"}, "not a finished video"),
    ],
)
async def test_an_earlier_video_that_does_not_fit_renders_the_page_whole(
    over: dict[str, Any], why: str
) -> None:
    rig = await _rig()
    earlier = await _earlier(rig, **over)
    row = await _span(rig, into_video_id=earlier.id)
    note = rig.service.span_note(row.id)
    assert note.startswith("rendered whole") and why in note
    started = await _done(rig, row)
    assert "start_s" not in started
    assert SPLICE_BASE not in _members(next(iter(rig.sidecar.jobs.values())).project)


async def test_without_an_earlier_video_the_page_renders_whole() -> None:
    rig = await _rig()
    row = await _span(rig)
    assert "no full-quality video" in rig.service.span_note(row.id)
    assert "start_s" not in await _done(rig, row)


async def test_the_newest_video_that_fits_is_the_one_spliced_into() -> None:
    rig = await _rig()
    await _earlier(rig)
    newer = await _earlier(rig, blob_sha256=await rig.blobs.put(BASE + b"newer"))
    await _earlier(rig, quality="draft")  # newest of all, but a draft
    row = await _span(rig)
    assert str(newer.id) in rig.service.span_note(row.id)
    await _done(rig, row)
    assert _members(next(iter(rig.sidecar.jobs.values())).project)[SPLICE_BASE] == BASE + b"newer"


async def test_another_chats_video_is_never_spliced_into() -> None:
    rig = await _rig()
    theirs = await _earlier(rig, agent_session_id=uuid.uuid4())
    row = await _span(rig, into_video_id=theirs.id)
    assert "not one of this chat's videos" in rig.service.span_note(row.id)
    assert "start_s" not in await _done(rig, row)


async def test_a_replaced_asset_renders_whole_and_a_new_one_does_not() -> None:
    rig = await _rig()
    pic = {"name": "p1.jpg", "sha256": await rig.blobs.put(b"\xff\xd8one")}
    old = rig.assets.add({"pictures": [pic]})
    await _earlier(rig, manifest_id=old.id)
    added = {"name": "p2.jpg", "sha256": await rig.blobs.put(b"\xff\xd8two")}
    grown = rig.assets.add({"pictures": [pic, added]})
    row = await _span(rig, html=None, draft_id=await _draft(rig, grown.id))
    assert "spliced" in rig.service.span_note(row.id)
    await _done(rig, row)

    swapped = rig.assets.add({"pictures": [{"name": "p1.jpg", "sha256": added["sha256"]}]})
    row = await _span(rig, html=None, draft_id=await _draft(rig, swapped.id))
    assert "played assets or a track this page no longer has" in rig.service.span_note(row.id)
    await _done(rig, row)


async def _draft(rig: Rig, manifest_id: uuid.UUID) -> uuid.UUID:
    return rig.drafts.add(await rig.blobs.put(SPAN_PAGE.encode()), manifest_id=manifest_id).id


def test_assets_kept_means_every_earlier_asset_unchanged_and_the_same_track() -> None:
    track = {"name": "t.mp3", "sha256": "a", "audio_data_sha256": "b"}
    old = {"pictures": [{"name": "p1", "sha256": "1"}], "track": track}
    assert assets_kept(old, {**old, "clips": [{"name": "c1", "sha256": "2"}]})
    assert not assets_kept(old, {"pictures": [{"name": "p1", "sha256": "9"}], "track": track})
    assert not assets_kept(old, {"pictures": old["pictures"]})  # the track went
    assert not assets_kept({"pictures": old["pictures"]}, old)  # a track came
    assert assets_kept(None, None)


async def test_a_large_earlier_video_past_the_project_cap_renders_whole(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = await _rig()
    await _earlier(rig)
    monkeypatch.setattr(render, "MAX_PROJECT_BYTES", len(BASE) - 1)
    row = await _span(rig)
    assert "over 1 GB" in rig.service.span_note(row.id)
    await _done(rig, row)


async def test_a_draft_span_is_a_clip_of_its_own_with_stills_from_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = await _rig()
    await _earlier(rig)
    asked: list[list[float]] = []

    async def snapshots(
        _project: bytes, at: list[float], *, spare: bool = False
    ) -> list[tuple[float, bytes]]:
        asked.append(at)
        raise VideoRenderError("no stills here", status=422)

    monkeypatch.setattr(rig.service._client, "snapshots", snapshots)
    rig.sidecar.scripts.append([_running(0, 300), {"state": "done", "done": 300, "total": 300}])
    row = await _span(rig, quality="draft")
    assert "draft clip of 20-30 s" in rig.service.span_note(row.id)
    await _strip_done(rig, row.id)
    started = await _done(rig, row)
    assert (started["start_s"], started["end_s"]) == ("20.0", "30.0")
    assert SPLICE_BASE not in _members(next(iter(rig.sidecar.jobs.values())).project)
    # The card's pictures are of the clip, not of the whole page.
    assert asked and all(20 <= t <= 30 for t in asked[0])
    assert row.duration_s == 10.0


@pytest.mark.parametrize(
    ("span", "seconds", "why"),
    [
        ((1, 2), None, "data-duration"),
        ((70, 80), 60.0, "past the page's"),
        ((5, 5), 60.0, "from_s < to_s"),
        ((-1, 5), 60.0, "0 <= from_s"),
    ],
)
def test_a_span_must_lie_in_the_page(span: tuple[float, float], seconds: Any, why: str) -> None:
    with pytest.raises(VideoProjectError, match=why):
        check_span(span, seconds)
    assert check_span((50, 90), 60.0) == (50, 60.0)


async def test_a_span_outside_the_page_records_nothing() -> None:
    rig = await _rig()
    with pytest.raises(VideoProjectError):
        await _span(rig, span=(61, 70))
    assert rig.videos.rows == {}


def _page(text: str, root: str = "") -> str:
    return SPAN_PAGE.replace('<div id="root"', f'<div id="root"{root}').replace(
        "<title>t</title>", f"<title>{text}</title>"
    )


async def test_of_two_same_shape_videos_neither_known_this_pages_neither_is_guessed() -> None:
    rig = await _rig()
    one = await _earlier(rig, html_sha256=await rig.blobs.put(_page("one").encode()))
    await _earlier(rig, html_sha256=await rig.blobs.put(_page("two").encode()))
    row = await _span(rig, html=_page("one, revised"))
    note = rig.service.span_note(row.id)
    assert note.startswith("rendered whole: 2 earlier videos fit") and "into_video_id" in note
    assert "start_s" not in await _done(rig, row)

    named = await _span(rig, html=_page("one, revised"), into_video_id=one.id)
    assert f"spliced into a copy of video {one.id}" in rig.service.span_note(named.id)
    await _done(rig, named)


async def test_the_only_video_that_fits_is_spliced_into_though_its_page_is_unknown() -> None:
    rig = await _rig()
    only = await _earlier(rig, html_sha256=await rig.blobs.put(_page("one").encode()))
    row = await _span(rig, html=_page("one, revised"))
    assert f"spliced into a copy of video {only.id}" in rig.service.span_note(row.id)
    await _done(rig, row)


async def test_a_draft_splices_into_its_own_pad_files_video_not_a_newer_others() -> None:
    rig = await _rig()
    own = await _earlier(
        rig, html_sha256=await rig.blobs.put(with_source(_page("a"), "a.html").encode())
    )
    other = await _earlier(
        rig, html_sha256=await rig.blobs.put(with_source(_page("b"), "b.html").encode())
    )
    draft = rig.drafts.add(await rig.blobs.put(with_source(_page("a2"), "a.html").encode()))
    row = await _span(rig, html=None, draft_id=draft.id)
    assert f"spliced into a copy of video {own.id}" in rig.service.span_note(row.id)
    await _done(rig, row)

    # Only the other pad file's video left: it is of another page, so the page renders whole.
    rig.videos.rows.pop(own.id)
    rig.videos.rows.pop(row.id)
    row = await _span(rig, html=None, draft_id=draft.id)
    assert f"video {other.id} is of another page" in rig.service.span_note(row.id)
    await _done(rig, row)


@pytest.mark.parametrize(
    ("old", "new", "spliced"),
    [
        (""" data-finish='{"grade":"warm"}'""", "", False),
        (""" data-finish='{"grade":"warm"}'""", """ data-finish='{"grade": "cool"}'""", False),
        (
            """ data-finish='{"grade":"warm","grain":0.2}'""",
            """ data-finish='{"grain": 0.2, "grade": "warm"}'""",
            True,
        ),  # fmt: skip
        ("", ' data-mix="off"', False),
        (' class="a"', ' class="b"', True),
    ],
)
async def test_a_root_whose_look_changed_renders_whole(old: str, new: str, spliced: bool) -> None:
    rig = await _rig()
    await _earlier(rig, html_sha256=await rig.blobs.put(_page("p", old).encode()))
    row = await _span(rig, html=_page("p", new))
    note = rig.service.span_note(row.id)
    assert ("spliced into" in note) is spliced, note
    if not spliced:
        assert note.startswith("rendered whole: the page's root changed data-")
    await _done(rig, row)


async def test_a_splice_rendered_whole_takes_its_stills_of_the_whole_video(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = await _rig()
    await _earlier(rig)
    asked: list[list[float]] = []

    async def snapshots(
        _project: bytes, at: list[float], *, spare: bool = False
    ) -> list[tuple[float, bytes]]:
        asked.append(at)
        raise VideoRenderError("no stills here", status=422)

    monkeypatch.setattr(rig.service._client, "snapshots", snapshots)
    whole = {"span_note": "rendered whole: the earlier video could not be read"}
    rig.sidecar.scripts.append(
        [{**_running(0, 1800), **whole}] * 40 + [{"state": "done", "done": 1800, "total": 1800}]
    )
    row = await _span(rig)
    await _strip_done(rig, row.id)
    await _done(rig, row)
    assert asked and min(asked[0]) < 20 and max(asked[0]) > 30


async def test_a_spliced_span_takes_its_stills_of_the_span(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = await _rig()
    await _earlier(rig)
    asked: list[list[float]] = []

    async def snapshots(
        _project: bytes, at: list[float], *, spare: bool = False
    ) -> list[tuple[float, bytes]]:
        asked.append(at)
        raise VideoRenderError("no stills here", status=422)

    monkeypatch.setattr(rig.service._client, "snapshots", snapshots)
    planned = {"span": [19.5, 30.5]}
    rig.sidecar.scripts.append(
        [{**_running(0, 330), **planned}] * 40 + [{"state": "done", "done": 330, "total": 330}]
    )
    row = await _span(rig)
    await _strip_done(rig, row.id)
    await _done(rig, row)
    assert asked and all(20 <= t <= 30 for t in asked[0])


def test_only_the_apis_own_pad_mark_counts() -> None:
    typed = "<html></html>\n<!-- jbrain pad: evil.html -->\n<!-- jbrain pad: x.html -->\n"
    assert page_source(typed) == ("<html></html>", "x.html")
    assert with_source(typed, None) == "<html></html>"
    assert page_source(with_source(typed, "mine.html")) == ("<html></html>", "mine.html")
