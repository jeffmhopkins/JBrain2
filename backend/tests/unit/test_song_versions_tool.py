"""jerv's song tools beyond one edit (owner, 2026-12-19): a stem turned down rather than off,
and a song's versions listed, played and kept from chat, as the song page's Versions tab."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from jbrain.models.music import GeneratedMusic
from tests.unit.test_make_loop_tool import SOURCE, _ctx
from tests.unit.test_music_stems import (  # noqa: F401 (scoped is a fixture)
    SONG,
    _Blobs,
    _edit,
    _PrefixRepo,
    _song,
    _Splitter,
    _wav,
    scoped,
)

RERENDER = uuid.UUID("33333333-3333-4333-8333-333333333333")
MIX = uuid.UUID("44444444-4444-4444-8444-444444444444")


class _FamilyRepo(_PrefixRepo):
    async def family(self, session: object, music_id: str, *, limit: int) -> list[GeneratedMusic]:
        return sorted(self.rows.values(), key=lambda r: r.created_at)

    async def file(self, session: object, music_id: str, **kw: Any) -> GeneratedMusic | None:
        row = self.rows.get(music_id)
        if row is not None:
            row.starred, row.in_library = kw["starred"], kw["in_library"]
        return row


def _family() -> _FamilyRepo:
    base = datetime(2026, 12, 19, tzinfo=UTC)
    song = _song(title="Saturday Morning", prompt="pop, piano")
    redo = _song(
        id=RERENDER,
        title="Saturday Morning",
        prompt="pop, acoustic guitar",
        source_id=SOURCE,
        in_library=False,
    )
    mix = _song(
        id=MIX,
        title="Saturday Morning (no drums)",
        source_id=SOURCE,
        render_seconds=0.0,
        in_library=False,
    )
    for i, row in enumerate((song, redo, mix)):
        row.created_at = base + timedelta(minutes=i)
    return _FamilyRepo({str(r.id): r for r in (song, redo, mix)})


def _versions(repo: _FamilyRepo) -> Any:
    return _edit(repo, _Blobs({}), _Splitter())["song_versions"]


@pytest.mark.usefixtures("scoped")
async def test_the_versions_are_listed_by_tag_with_what_each_changed() -> None:
    out = await _versions(_family())({"music_id": "Saturday Morning"}, _ctx())
    text = str(out)
    assert "3 versions of Saturday Morning" in text
    assert "v1 (music_id " in text and "Original" in text and "this one" in text
    assert "v2 (music_id " in text and "Style changed, from v1" in text
    assert "v3 (music_id " in text and "Mix · no drums, from v1" in text


@pytest.mark.usefixtures("scoped")
async def test_show_puts_one_version_on_a_card() -> None:
    out = await _versions(_family())({"music_id": "Saturday Morning", "show": "v2"}, _ctx())
    assert out.view is not None and out.view.data["music_id"] == str(RERENDER)
    assert "v2 of Saturday Morning shown" in str(out)


@pytest.mark.usefixtures("scoped")
async def test_keep_stars_and_files_the_pick_only() -> None:
    repo = _family()
    out = await _versions(repo)({"music_id": str(SOURCE)[:8], "keep": str(MIX)[:8]}, _ctx())
    kept = repo.rows[str(MIX)]
    assert kept.starred and kept.in_library
    assert not repo.rows[str(RERENDER)].starred
    assert "v3 is starred and in the owner's songs" in str(out)


@pytest.mark.usefixtures("scoped")
@pytest.mark.parametrize(
    ("args", "words"),
    [
        ({"show": "v9"}, "No version v9"),
        ({"show": "v1", "keep": "v2"}, "one of the two"),
        ({"music_id": "Sunday"}, "No track Sunday"),
    ],
)
async def test_a_version_that_isn_t_there_says_so(args: dict, words: str) -> None:
    out = await _versions(_family())({"music_id": "Saturday Morning", **args}, _ctx())
    assert words in str(out)


@pytest.mark.usefixtures("scoped")
async def test_drums_at_half_turns_them_down_and_keeps_the_rest() -> None:
    repo = _PrefixRepo({str(SOURCE): _song()})
    blobs = _Blobs({"sha-src": _wav(SONG)})
    out = await _edit(repo, blobs, _Splitter())["edit_music"](
        {"music_id": str(SOURCE), "levels": {"Drums": 50, "vocals": "120"}}, _ctx()
    )
    assert "Mix made and shown" in out and "drums 50%" in out and "vocals 120%" in out


@pytest.mark.usefixtures("scoped")
@pytest.mark.parametrize(
    ("args", "words"),
    [
        ({"levels": {"drums": 200}}, "0 to 150%"),
        ({"levels": {"drums": "loud"}}, "is a percent"),
        ({"levels": {"drums": True}}, "is a percent"),
        ({"remove": ["drums"], "levels": {"drums": 50}}, "drums is taken out"),
        ({"levels": "drums 50"}, "stems and percents"),
        ({"levels": {"kazoo": 50}}, "No stem 'kazoo'"),
        ({"levels": {"drums": 50}, "style": "x"}, "without `style`"),
    ],
)
async def test_a_level_it_can_t_take_is_refused(args: dict, words: str) -> None:
    repo = _PrefixRepo({str(SOURCE): _song()})
    out = await _edit(repo, _Blobs({"sha-src": _wav(SONG)}), _Splitter())["edit_music"](
        {"music_id": str(SOURCE), **args}, _ctx()
    )
    assert words in str(out)


@pytest.mark.usefixtures("scoped")
async def test_levels_on_top_of_a_removal_set_what_is_left() -> None:
    repo = _PrefixRepo({str(SOURCE): _song()})
    out = await _edit(repo, _Blobs({"sha-src": _wav(SONG)}), _Splitter())["edit_music"](
        {"music_id": str(SOURCE), "remove": ["drums"], "levels": {"bass": 70}}, _ctx()
    )
    assert "no drums, bass 70%" in out
