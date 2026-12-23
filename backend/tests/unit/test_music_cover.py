"""A track's on-demand cover art: the prompt built from its own words (`music/cover.py`) and
the route that draws it through the shared render core (`api/music_render.py`). The core is
faked; its budget and lock have their own suite (test_image_render.py)."""

from __future__ import annotations

import io
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException, UploadFile

from jbrain.api import music_render
from jbrain.image_gen.comfyui import ImageGenError
from jbrain.image_gen.render import NoRoomError
from jbrain.models.music import GeneratedMusic
from jbrain.music.cover import cover_edit_prompt, cover_prompt
from tests.unit.test_make_loop_tool import SOURCE
from tests.unit.test_music_library_api import _row

OWNER: Any = SimpleNamespace(id="owner-1", kind="owner", subject_id="")


def test_a_sung_track_s_cover_names_its_subjects_but_never_quotes_a_line() -> None:
    text = cover_prompt(
        "creepy goth,  female vocals",
        "[Verse 1]\nThe moon is a lantern\n\nOver the hill\n[Chorus]\nSing\nfour\nfive",
        "Night  drive",
    )
    assert "(creepy goth, female vocals)." in text
    # klein paints any sentence it is shown as lettering (owner, 2026-12-14): the title and the
    # first four sung lines reach it only as loose subject words, never quoted.
    assert "The scene shows night, drive, moon, lantern, hill, sing, four." in text
    assert '"' not in text and "/" not in text
    assert "The moon is a lantern" not in text and "Night drive" not in text
    assert "[Verse" not in text and "five" not in text
    # Not an "album cover", which the model knows as a thing with a title printed on it.
    assert "album" not in text.lower()
    assert text.endswith("carry no writing, lettering, captions, numbers, symbols or logos.")


def test_lyrics_of_only_filler_still_ask_for_a_scene() -> None:
    text = cover_prompt("pop", "[Chorus]\nOoh yeah, la la\nhey hey")
    assert "Show a place or a scene that fits the song." in text


def test_an_edit_keeps_the_no_lettering_rule() -> None:
    assert cover_edit_prompt("  make it   night ") == (
        "make it night. Keep the picture free of any writing or lettering."
    )


def test_an_instrumental_s_cover_is_a_scene() -> None:
    text = cover_prompt("ambient, starport", "")
    assert "rather than a singer" in text and "scene shows" not in text


def test_a_long_style_is_cut() -> None:
    assert len(cover_prompt("x" * 5000, "")) < 700


class _Repo:
    def __init__(self, rows: dict[str, GeneratedMusic]) -> None:
        self.rows = rows
        self.covered: tuple[str, str] | None = None

    async def get(self, session: object, music_id: str) -> GeneratedMusic | None:
        return self.rows.get(music_id)

    async def set_cover(self, session: object, music_id: str, sha: str) -> GeneratedMusic | None:
        self.covered = (music_id, sha)
        row = self.rows.get(music_id)
        if row is not None:
            row.cover_sha256 = sha
        return row


class _Render:
    def __init__(self, *, busy: bool = False, error: Exception | None = None) -> None:
        self._busy = busy
        self.error = error
        self.calls: list[dict] = []

    def busy(self) -> bool:
        return self._busy

    async def render_generate(self, **kw: Any) -> tuple[bytes, object, object]:
        self.calls.append(kw)
        if self.error:
            raise self.error
        return b"\x89PNG cover", None, None

    async def render_edit(self, **kw: Any) -> tuple[bytes, object]:
        self.calls.append(kw)
        if self.error:
            raise self.error
        return b"\x89PNG edited", None


class _Blobs:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.put_bytes: bytes | None = None

    async def put(self, data: bytes) -> str:
        self.put_bytes = data
        (self.root / "sha-cover").write_bytes(data)
        return "sha-cover"

    async def exists(self, sha: str) -> bool:
        return (self.root / sha).is_file()

    async def get(self, sha: str) -> bytes:
        return (self.root / sha).read_bytes()

    def path_for(self, sha: str) -> Path:
        return self.root / sha


def _request(repo: _Repo, render: _Render, blobs: _Blobs) -> Any:
    state = SimpleNamespace(
        generated_music_repo=repo, image_render=render, blob_store=blobs, session_maker=object()
    )
    return SimpleNamespace(app=SimpleNamespace(state=state), headers={})


@pytest.fixture(autouse=True)
def _scoped_route(monkeypatch: pytest.MonkeyPatch) -> None:
    @asynccontextmanager
    async def _s(_maker: object, _ctx: object):
        yield object()

    monkeypatch.setattr(music_render, "scoped_session", _s)


async def test_a_cover_is_drawn_small_and_square_and_kept_on_the_track(tmp_path: Path) -> None:
    repo = _Repo({str(SOURCE): _row(prompt="dark synthwave", lyrics="", title="")})
    render = _Render()
    blobs = _Blobs(tmp_path)
    out = await music_render.make_music_cover(str(SOURCE), OWNER, _request(repo, render, blobs))
    (call,) = render.calls
    assert (call["aspect"], call["resolution"]) == ("square", "small")
    assert "dark synthwave" in call["prompt"]
    assert blobs.put_bytes == b"\x89PNG cover" and repo.covered == (str(SOURCE), "sha-cover")
    assert out.cover is True
    served = await music_render.serve_music_cover(str(SOURCE), OWNER, _request(repo, render, blobs))
    assert served.media_type == "image/png"


async def test_a_busy_box_refuses_at_once_without_rendering(tmp_path: Path) -> None:
    repo = _Repo({str(SOURCE): _row()})
    render = _Render(busy=True)
    with pytest.raises(HTTPException) as exc:
        await music_render.make_music_cover(
            str(SOURCE), OWNER, _request(repo, render, _Blobs(tmp_path))
        )
    assert exc.value.status_code == 409 and render.calls == [] and repo.covered is None


@pytest.mark.parametrize(
    ("error", "status", "words"),
    [
        (NoRoomError("Not enough free memory"), 503, "Not enough free memory"),
        (ImageGenError("boom"), 502, "image model did not respond"),
    ],
)
async def test_a_refused_or_failed_render_keeps_no_cover(
    tmp_path: Path, error: Exception, status: int, words: str
) -> None:
    repo = _Repo({str(SOURCE): _row()})
    with pytest.raises(HTTPException) as exc:
        await music_render.make_music_cover(
            str(SOURCE), OWNER, _request(repo, _Render(error=error), _Blobs(tmp_path))
        )
    assert exc.value.status_code == status and words in str(exc.value.detail)
    assert repo.covered is None


async def test_an_unknown_track_or_a_missing_cover_is_a_404(tmp_path: Path) -> None:
    request = _request(_Repo({str(SOURCE): _row()}), _Render(), _Blobs(tmp_path))
    with pytest.raises(HTTPException) as made:
        await music_render.make_music_cover("nope", OWNER, request)
    assert made.value.status_code == 404
    with pytest.raises(HTTPException) as served:
        await music_render.serve_music_cover(str(SOURCE), OWNER, request)
    assert served.value.status_code == 404


def _png(side: int = 8) -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (side, side), (200, 40, 40)).save(out, format="PNG")
    return out.getvalue()


def _upload(data: bytes, name: str = "pick.png") -> UploadFile:
    return UploadFile(io.BytesIO(data), filename=name)


async def test_a_paint_is_a_preview_and_keeps_nothing(tmp_path: Path) -> None:
    repo = _Repo({str(SOURCE): _row(prompt="dark synthwave", lyrics="", title="")})
    render = _Render()
    blobs = _Blobs(tmp_path)
    out = await music_render.paint_music_cover(str(SOURCE), OWNER, _request(repo, render, blobs))
    assert out.body == b"\x89PNG cover" and out.media_type == "image/png"
    assert out.headers["cache-control"] == "no-store"
    (call,) = render.calls
    assert (call["aspect"], call["resolution"]) == ("square", "small")
    assert blobs.put_bytes is None and repo.covered is None


async def test_a_paint_on_a_busy_box_is_refused_at_once(tmp_path: Path) -> None:
    repo = _Repo({str(SOURCE): _row()})
    render = _Render(busy=True)
    with pytest.raises(HTTPException) as exc:
        await music_render.paint_music_cover(
            str(SOURCE), OWNER, _request(repo, render, _Blobs(tmp_path))
        )
    assert exc.value.status_code == 409 and render.calls == []


async def test_an_edit_works_on_the_kept_cover_or_a_sent_preview(tmp_path: Path) -> None:
    row = _row()
    repo = _Repo({str(SOURCE): row})
    render = _Render()
    blobs = _Blobs(tmp_path)
    request = _request(repo, render, blobs)
    with pytest.raises(HTTPException) as none:
        await music_render.edit_music_cover(str(SOURCE), OWNER, request, "make it night")
    assert none.value.status_code == 409 and render.calls == []

    (tmp_path / "sha-old").write_bytes(b"\x89PNG old")
    row.cover_sha256 = "sha-old"
    out = await music_render.edit_music_cover(str(SOURCE), OWNER, request, "make it night")
    assert out.body == b"\x89PNG edited" and repo.covered is None
    assert render.calls[-1]["source_bytes"] == b"\x89PNG old"
    assert render.calls[-1]["prompt"].startswith("make it night. Keep the picture free")

    await music_render.edit_music_cover(str(SOURCE), OWNER, request, "add a kite", _upload(_png()))
    # A sent preview is re-encoded like any picture before the edit model sees it.
    assert render.calls[-1]["source_bytes"].startswith(b"\x89PNG\r\n\x1a\n")


async def test_keep_stores_a_clean_png_and_files_it(tmp_path: Path) -> None:
    repo = _Repo({str(SOURCE): _row()})
    blobs = _Blobs(tmp_path)
    out = await music_render.keep_music_cover(
        str(SOURCE), OWNER, _request(repo, _Render(), blobs), _upload(_png(2000))
    )
    assert out.cover is True and repo.covered == (str(SOURCE), "sha-cover")
    from PIL import Image

    with Image.open(io.BytesIO(blobs.put_bytes or b"")) as kept:
        # Shrunk to the render's own size: a phone photo never sits behind a thumbnail.
        assert kept.format == "PNG" and kept.size == (1024, 1024)


async def test_keep_refuses_what_is_not_a_picture(tmp_path: Path) -> None:
    repo = _Repo({str(SOURCE): _row()})
    with pytest.raises(HTTPException) as exc:
        await music_render.keep_music_cover(
            str(SOURCE),
            OWNER,
            _request(repo, _Render(), _Blobs(tmp_path)),
            _upload(b"<html>nope</html>", "x.png"),
        )
    assert exc.value.status_code == 415 and "A cover must be" in str(exc.value.detail)
    assert repo.covered is None


async def test_a_picture_too_many_pixels_is_a_413(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jbrain.rpg import portrait

    def _huge(_data: bytes) -> tuple[int, int]:
        raise portrait.ImageTooLarge("too many pixels")

    monkeypatch.setattr(portrait, "image_dimensions", _huge)
    repo = _Repo({str(SOURCE): _row()})
    with pytest.raises(HTTPException) as exc:
        await music_render.keep_music_cover(
            str(SOURCE), OWNER, _request(repo, _Render(), _Blobs(tmp_path)), _upload(_png())
        )
    assert exc.value.status_code == 413 and repo.covered is None
