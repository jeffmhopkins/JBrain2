"""The Music library's own routes (`api/music_render.py`): read one track, file it (name, star,
tags, in or out of the library), and share it at a JShare link. The repo, the blobs and JShare's
store are faked here; the real UPDATE grant and RLS are pinned in test_generated_music_pg.py."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from jbrain.api import music_render
from jbrain.jshare.store import ShareItem
from jbrain.models.music import GeneratedMusic
from tests.unit.test_make_loop_tool import SOURCE, _track

OWNER: Any = SimpleNamespace(id="owner-1", kind="owner", subject_id="")
# share_base is faked, so the settings are never read.
SETTINGS: Any = object()
WHEN = datetime(2026, 12, 14, tzinfo=UTC)


def _row(**over: Any) -> GeneratedMusic:
    row = _track(**over)
    row.created_at = WHEN
    for name, value in (("title", ""), ("starred", False), ("tags", []), ("in_library", True)):
        if getattr(row, name) is None:
            setattr(row, name, value)
    return row


class _Repo:
    def __init__(self, rows: dict[str, GeneratedMusic]) -> None:
        self.rows = rows
        self.filed: dict[str, Any] | None = None

    async def get(self, session: object, music_id: str) -> GeneratedMusic | None:
        return self.rows.get(music_id)

    async def file(self, session: object, music_id: str, **kw: Any) -> GeneratedMusic | None:
        self.filed = kw
        row = self.rows.get(music_id)
        if row is not None:
            for name, value in kw.items():
                if value is not None:
                    setattr(row, name, value)
        return row


class _Blobs:
    def __init__(self, root: Path, held: set[str]) -> None:
        self.root = root
        for sha in held:
            (root / sha).write_bytes(b"ID3" + b"\0" * 97)

    async def exists(self, sha: str) -> bool:
        return (self.root / sha).is_file()

    def path_for(self, sha: str) -> Path:
        return self.root / sha


def _request(repo: _Repo, blobs: _Blobs | None = None) -> Any:
    state = SimpleNamespace(generated_music_repo=repo, blob_store=blobs, session_maker=object())
    return SimpleNamespace(app=SimpleNamespace(state=state))


@pytest.fixture(autouse=True)
def _scoped_route(monkeypatch: pytest.MonkeyPatch) -> None:
    @asynccontextmanager
    async def _s(_maker: object, _ctx: object):
        yield object()

    monkeypatch.setattr(music_render, "scoped_session", _s)


async def test_one_track_reads_with_its_library_fields() -> None:
    repo = _Repo({str(SOURCE): _row(in_library=False, tags=["boss"])})
    out = await music_render.get_generated_music(str(SOURCE), OWNER, _request(repo))
    assert (out.in_library, out.tags, out.title, out.starred) == (False, ["boss"], "", False)
    with pytest.raises(HTTPException) as exc:
        await music_render.get_generated_music("nope", OWNER, _request(repo))
    assert exc.value.status_code == 404


async def test_filing_cleans_the_name_and_tags_and_leaves_the_rest() -> None:
    repo = _Repo({str(SOURCE): _row()})
    body = music_render.FileMusicRequest(
        title="  Starport   theme ", tags=["Boss  Fight", "boss fight", " ", "Calm"]
    )
    out = await music_render.file_generated_music(str(SOURCE), body, OWNER, _request(repo))
    assert repo.filed == {
        "title": "Starport theme",
        "starred": None,
        "tags": ["boss fight", "calm"],
        "in_library": None,
    }
    assert (out.title, out.tags, out.starred, out.in_library) == (
        "Starport theme",
        ["boss fight", "calm"],
        False,
        True,
    )


async def test_add_to_library_and_star_are_their_own_fields() -> None:
    repo = _Repo({str(SOURCE): _row(in_library=False)})
    body = music_render.FileMusicRequest.model_validate({"inLibrary": True, "starred": True})
    out = await music_render.file_generated_music(str(SOURCE), body, OWNER, _request(repo))
    assert repo.filed == {"title": None, "starred": True, "tags": None, "in_library": True}
    assert out.in_library is True and out.starred is True


async def test_filing_refuses_an_overlong_tag_and_an_unknown_track() -> None:
    repo = _Repo({str(SOURCE): _row()})
    long_tag = music_render.FileMusicRequest(tags=["x" * (music_render.TAG_MAX + 1)])
    with pytest.raises(HTTPException) as exc:
        await music_render.file_generated_music(str(SOURCE), long_tag, OWNER, _request(repo))
    assert exc.value.status_code == 422 and repo.filed is None
    with pytest.raises(HTTPException) as missing:
        await music_render.file_generated_music(
            "nope", music_render.FileMusicRequest(starred=True), OWNER, _request(repo)
        )
    assert missing.value.status_code == 404


def test_too_many_tags_or_too_long_a_name_is_refused() -> None:
    with pytest.raises(ValidationError):
        music_render.FileMusicRequest(tags=["t"] * (music_render.TAGS_MAX + 1))
    with pytest.raises(ValidationError):
        music_render.FileMusicRequest(title="x" * (music_render.TITLE_MAX + 1))


def _item(**over: Any) -> ShareItem:
    fields: dict[str, Any] = dict(
        id="item-1",
        slug="a" * 26,
        title="Ambient, calm",
        kind="audio",
        filename="ambient.mp3",
        media_type="audio/mpeg",
        size_bytes=100,
        blob_sha256="sha-src",
        site_root="",
        created_at=WHEN,
        last_viewed_at=None,
        view_count=0,
    )
    fields.update(over)
    return ShareItem(**fields)


class _Share:
    """JShare's store: what was looked up and added."""

    def __init__(self, found: ShareItem | None = None) -> None:
        self.found = found
        self.looked: tuple | None = None
        self.added: dict[str, Any] | None = None

    async def find_by_blob(self, maker: object, ctx: object, sha: str, kind: str):
        self.looked = (sha, kind)
        return self.found

    async def add(self, maker: object, ctx: object, **kw: Any) -> ShareItem:
        self.added = kw
        return _item(**{k: v for k, v in kw.items() if k != "slug"}, slug=kw["slug"])


@pytest.fixture
def share(monkeypatch: pytest.MonkeyPatch) -> _Share:
    fake = _Share()
    monkeypatch.setattr(music_render.jshare_store, "find_by_blob", fake.find_by_blob)
    monkeypatch.setattr(music_render.jshare_store, "add", fake.add)

    async def _base(_request: object, _settings: object) -> str:
        return "https://box.example"

    monkeypatch.setattr(music_render.jshare_api, "share_base", _base)
    return fake


async def test_sharing_publishes_the_track_s_own_bytes(share: _Share, tmp_path: Path) -> None:
    repo = _Repo({str(SOURCE): _row(prompt="dark synthwave, driving", title="")})
    blobs = _Blobs(tmp_path, {"sha-src"})
    out = await music_render.share_generated_music(
        str(SOURCE), OWNER, _request(repo, blobs), SETTINGS
    )
    assert share.looked == ("sha-src", "audio")
    added = share.added
    assert added is not None
    assert (added["kind"], added["media_type"], added["blob_sha256"]) == (
        "audio",
        "audio/mpeg",
        "sha-src",
    )
    assert (added["title"], added["filename"], added["size_bytes"]) == (
        "Dark synthwave, driving",
        "dark-synthwave.mp3",
        100,
    )
    assert out.url == f"https://box.example/s/{added['slug']}/"


async def test_a_named_loop_shares_as_flac_under_its_name(share: _Share, tmp_path: Path) -> None:
    row = _row(title="Boss / Fight!", media_type="audio/flac", loop_bars=8)
    blobs = _Blobs(tmp_path, {"sha-src"})
    await music_render.share_generated_music(
        str(SOURCE), OWNER, _request(_Repo({str(SOURCE): row}), blobs), SETTINGS
    )
    assert share.added is not None
    assert (share.added["title"], share.added["filename"]) == ("Boss / Fight!", "boss-fight.flac")


async def test_sharing_again_hands_back_the_same_link(share: _Share, tmp_path: Path) -> None:
    share.found = _item(slug="b" * 26)
    blobs = _Blobs(tmp_path, {"sha-src"})
    out = await music_render.share_generated_music(
        str(SOURCE), OWNER, _request(_Repo({str(SOURCE): _row()}), blobs), SETTINGS
    )
    assert share.added is None and out.url == f"https://box.example/s/{'b' * 26}/"


@pytest.mark.parametrize(("known", "held"), [(False, {"sha-src"}), (True, set())])
async def test_sharing_a_missing_track_or_its_missing_audio_is_a_404(
    share: _Share, tmp_path: Path, known: bool, held: set[str]
) -> None:
    repo = _Repo({str(SOURCE): _row()} if known else {})
    with pytest.raises(HTTPException) as exc:
        await music_render.share_generated_music(
            str(SOURCE), OWNER, _request(repo, _Blobs(tmp_path, held)), SETTINGS
        )
    assert exc.value.status_code == 404 and share.added is None
