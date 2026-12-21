"""jerv's `generate_music` handler (jbrain.agent.musicmaketools); `make_loop` is in
test_make_loop_tool.py.

The render core is faked (it has its own suite, test_image_render.py), so these pin the
handler's own contract: what reaches the core, the card it shows, and the sentence the model
gets back for every bad argument and documented failure.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, cast

import pytest

from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.musicmaketools import build_music_make_handlers
from jbrain.db.session import SessionContext
from jbrain.image_gen.comfyui import ImageGenError, ImageGenInterrupted
from jbrain.image_gen.render import ModelNotInstalledError, NoRoomError, RenderValidationError
from jbrain.models.music import GeneratedMusic

MUSIC_ID = uuid.UUID("0a1b2c3d-0000-4000-8000-0000000000dd")


def _row(**over: Any) -> GeneratedMusic:
    fields: dict[str, Any] = dict(
        id=MUSIC_ID,
        blob_sha256="sha",
        media_type="audio/mpeg",
        model="ace-step-1.5-turbo",
        prompt="ambient, calm",
        duration_s=90.0,
        bpm=84,
        keyscale="D minor",
        timesignature="4",
        steps=8,
        seed=418230,
        render_seconds=47.2,
        lyrics="",
        language="en",
        loop_bars=None,
        title="Quiet Orbit",
    )
    fields.update(over)
    return GeneratedMusic(**fields)


class _Render:
    """The shared render core: records each call, replays a scripted outcome."""

    def __init__(
        self,
        error: Exception | None = None,
        row: GeneratedMusic | None = None,
        usable: list[str] | None = None,
    ) -> None:
        self.error = error
        self.row = row
        # None usable leaves a blank model to the core, as a box with nothing switched on does.
        self.usable = usable or []
        self.calls: list[dict] = []

    async def usable_music_models(self) -> list[str]:
        return list(self.usable)

    async def music(self, ctx: SessionContext, **kw: Any) -> GeneratedMusic:
        self.calls.append(kw)
        if kw["on_progress"] is not None:
            kw["on_progress"](3, 8, None)
        if self.error:
            raise self.error
        return self.row or _row()


@dataclass
class _Ctx:
    session: SessionContext = field(
        default_factory=lambda: SessionContext(principal_id="owner", principal_kind="owner")
    )
    emit_progress: Any = None
    agent_session_id: str | None = None
    depth: int = 0
    tree: Any = None


def _ctx(**kw: Any) -> ToolContext:
    return cast(ToolContext, _Ctx(**kw))


class _NoBlobs:
    """A blob store holding nothing: the silence check reads no audio and stays quiet."""

    async def get(self, sha256: str) -> bytes:
        raise FileNotFoundError(sha256)


def _tool(render: _Render):
    return build_music_make_handlers(*cast(Any, (render, _NoBlobs(), None, None)))["generate_music"]


@pytest.mark.asyncio
async def test_a_track_reaches_the_core_and_shows_the_card() -> None:
    render = _Render()
    out = await _tool(render)(
        {
            "prompt": "  ambient, calm  ",
            "seconds": "90",
            "bpm": 84.4,
            "key": "d min",
            "time_signature": "3/4",
            "seed": "7",
            "title": '  "Quiet Orbit"\n',
        },
        _ctx(),
    )
    kw = render.calls[0]
    assert (kw["prompt"], kw["duration_s"], kw["bpm"], kw["keyscale"]) == (
        "ambient, calm",
        90.0,
        84,
        "D minor",
    )
    assert (kw["timesignature"], kw["seed"], kw["on_progress"]) == ("3", 7, None)
    assert (kw["lyrics"], kw["language"], kw["model"]) == (None, None, None)
    # Kept out of the Music library until the card's Add to library (owner, 2026-12-14).
    assert kw["in_library"] is False
    # jerv names the track itself, mid-turn: no second model call (music/title.py).
    assert kw["title"] == "Quiet Orbit"
    assert isinstance(out, ToolOutput)
    assert "not in the library until they do" in out
    assert out.view is not None and out.view.view == "generated_music"
    assert out.view.data == {
        "music_id": str(MUSIC_ID),
        "title": "Quiet Orbit",
        "prompt": "ambient, calm",
        "duration_s": 90.0,
        "bpm": 84,
        "keyscale": "D minor",
        "timesignature": "4",
        "seed": 418230,
        "model": "ace-step-1.5-turbo",
        "render_seconds": 47.2,
        "lyrics": "",
        "language": "en",
        "media_type": "audio/mpeg",
        "loop_bars": None,
        "finish": None,
    }
    # The id and seed are the model's handles for another take; no URL is ever handed over.
    assert str(MUSIC_ID) in out and "seed 418230" in out and "http" not in out
    assert out.result_brief == "90 s · 84 BPM"
    assert "4/4, instrumental" in out


@pytest.mark.asyncio
async def test_a_song_passes_its_words_language_and_size() -> None:
    render = _Render(row=_row(lyrics="[Verse]\nla", language="ja", timesignature="6"))
    out = await _tool(render)(
        {
            "prompt": "j-pop, bright",
            "lyrics": "  [Verse]\nla  ",
            "language": "JA",
            "model": "XL",
            "seed": 418230.0,
        },
        _ctx(),
    )
    kw = render.calls[0]
    assert (kw["lyrics"], kw["language"], kw["model"], kw["seed"]) == (
        "[Verse]\nla",
        "ja",
        "ace-step-1.5-xl-turbo",
        418230,
    )
    # 6 reads as 6/8, the way the card and the launcher say it.
    assert "6/8, sung in ja" in out


@pytest.mark.asyncio
async def test_the_standard_model_is_named_by_its_plain_word() -> None:
    render = _Render()
    await _tool(render)({"prompt": "x", "model": "standard"}, _ctx())
    assert render.calls[0]["model"] == "ace-step-1.5-turbo"


@pytest.mark.asyncio
async def test_defaults_leave_the_frame_to_the_core() -> None:
    render = _Render()
    await _tool(render)({"prompt": "lo-fi"}, _ctx())
    kw = render.calls[0]
    assert kw["duration_s"] == 60.0
    assert (kw["bpm"], kw["keyscale"], kw["timesignature"], kw["seed"]) == (
        None,
        None,
        None,
        None,
    )


@pytest.mark.parametrize(
    ("given", "want"),
    [
        ("D minor", "D minor"),
        ("f# major", "F# major"),
        ("Bbm", "Bb minor"),
        ("E", "E major"),
        ("Eb maj", "Eb major"),
        ("CM", "C major"),
        ("Cm", "C minor"),
        ("a MINOR", "A minor"),
        ("H dorian", "H dorian"),  # unreadable: passed through for the core to refuse
    ],
)
@pytest.mark.asyncio
async def test_keys_are_spelled_the_way_the_core_wants(given: str, want: str) -> None:
    render = _Render()
    await _tool(render)({"prompt": "x", "key": given}, _ctx())
    assert render.calls[0]["keyscale"] == want


@pytest.mark.parametrize(
    ("args", "needle"),
    [
        ({}, "Give a `prompt`"),
        ({"prompt": "   "}, "Give a `prompt`"),
        ({"prompt": "x", "seconds": 5}, "`seconds` must be between 10 and 480"),
        ({"prompt": "x", "seconds": "long"}, "`seconds` must be a number"),
        ({"prompt": "x", "seconds": True}, "`seconds` must be a number"),
        ({"prompt": "x", "bpm": 300}, "`bpm` must be between 40 and 200"),
        ({"prompt": "x", "seed": "abc"}, "`seed` must be a whole number"),
        ({"prompt": "x", "seed": 1.5}, "`seed` must be a whole number"),
        ({"prompt": "x", "seed": False}, "`seed` must be a whole number"),
        ({"prompt": "x", "bpm": "nan"}, "`bpm` must be a number"),
        ({"prompt": "x", "seconds": "inf"}, "`seconds` must be a number"),
        ({"prompt": "a" * 2001}, "`prompt` is too long"),
        ({"prompt": "x", "lyrics": "a" * 4001}, "`lyrics` are too long"),
        ({"prompt": "x", "language": "klingon"}, "`language` must be a code"),
        ({"prompt": "x", "model": "huge"}, "`model` must be standard, xl or yue2"),
    ],
)
@pytest.mark.asyncio
async def test_bad_arguments_are_refused_before_any_render(args: dict, needle: str) -> None:
    render = _Render()
    out = await _tool(render)(args, _ctx())
    assert needle in out
    assert render.calls == []


@pytest.mark.asyncio
async def test_progress_goes_to_the_live_status_line_without_a_preview() -> None:
    seen: list[tuple] = []
    render = _Render()
    await _tool(render)(
        {"prompt": "x", "seconds": 30}, _ctx(emit_progress=lambda *a: seen.append(a))
    )
    assert seen == [(3, 8, None, "Composing 30 s of music, step 3 of 8")]


@pytest.mark.parametrize(
    ("error", "needle"),
    [
        (NoRoomError("needs 14 GB, 9 GB free."), "nothing was unloaded"),
        (ModelNotInstalledError("isn't downloaded"), "isn't downloaded"),
        (RenderValidationError("key must be"), "key must be"),
        (ImageGenInterrupted("stop"), "The owner stopped the render"),
        (ImageGenError("<html>rejected workflow</html>"), "The music model failed"),
    ],
)
@pytest.mark.asyncio
async def test_each_render_failure_is_a_sentence(error: Exception, needle: str) -> None:
    out = await _tool(_Render(error))({"prompt": "x"}, _ctx())
    assert needle in out
    assert not isinstance(out, ToolOutput)
    assert "<html>" not in out


_SIXTEEN_LINES = "[Verse]\n" + "\n".join(["walking down the road tonight"] * 16)


@pytest.mark.asyncio
async def test_a_song_with_no_length_is_sized_to_its_words() -> None:
    render = _Render()
    await _tool(render)({"prompt": "folk, male vocal", "lyrics": _SIXTEEN_LINES}, _ctx())
    # 90 BPM in 4/4 is 8/3 s a bar; 16 sung lines, 1 tag and 4 spare bars are 37 bars.
    assert render.calls[0]["duration_s"] == 100.0


@pytest.mark.asyncio
async def test_a_short_song_still_gets_the_launchers_shortest_auto_length() -> None:
    render = _Render()
    await _tool(render)({"prompt": "x", "lyrics": "[Chorus]\nla la"}, _ctx())
    assert render.calls[0]["duration_s"] == 30.0


@pytest.mark.asyncio
async def test_a_length_too_short_for_the_lyrics_is_refused_with_the_fix() -> None:
    render = _Render()
    out = await _tool(render)(
        {"prompt": "x", "lyrics": _SIXTEEN_LINES, "seconds": 30, "bpm": 90}, _ctx()
    )
    assert render.calls == []
    assert "16 sung lines need about 99 seconds" in out
    # 99 s fits 90 s under the fifth's slack: the shortest length that holds them.
    assert "ask for 90 seconds" in out
    assert "trim the lyrics to 4 lines" in out


@pytest.mark.asyncio
async def test_a_length_a_little_short_still_renders() -> None:
    render = _Render()
    await _tool(render)({"prompt": "x", "lyrics": _SIXTEEN_LINES, "seconds": 90}, _ctx())
    assert render.calls[0]["duration_s"] == 90.0


@pytest.mark.asyncio
async def test_lyrics_past_the_longest_track_say_to_cut_them() -> None:
    render = _Render()
    words = "[Verse]\n" + "\n".join(["la"] * 120)
    out = await _tool(render)({"prompt": "x", "lyrics": words, "seconds": 480}, _ctx())
    assert render.calls == []
    assert "past the longest track (480 seconds)" in out
    assert "Trim the lyrics to" in out


@pytest.mark.asyncio
async def test_lyrics_past_the_longest_track_are_refused_with_no_length_too() -> None:
    render = _Render()
    words = "[Verse]\n" + "\n".join(["la"] * 120)
    out = await _tool(render)({"prompt": "x", "lyrics": words}, _ctx())
    assert render.calls == []
    assert "past the longest track" in out


@pytest.mark.asyncio
async def test_a_song_in_six_eight_counts_three_quarter_beats_a_bar() -> None:
    render = _Render()
    words = "\n".join(["la"] * 10)
    await _tool(render)(
        {"prompt": "x", "lyrics": words, "bpm": 120, "time_signature": "6/8"}, _ctx()
    )
    # The launcher's own 6/8 case (lyricsLength.test.ts): 10 lines at 120 BPM is 40 s.
    assert render.calls[0]["duration_s"] == 40.0


@pytest.mark.asyncio
async def test_a_song_with_an_unknown_metre_is_refused() -> None:
    render = _Render()
    out = await _tool(render)({"prompt": "x", "lyrics": "la", "time_signature": "7"}, _ctx())
    assert render.calls == []
    assert "`time_signature` must be one of 2, 3, 4 or 6" in out


@pytest.mark.asyncio
async def test_lyrics_of_tags_alone_keep_the_instrumental_length() -> None:
    render = _Render()
    await _tool(render)({"prompt": "x", "lyrics": "[Instrumental]"}, _ctx())
    assert render.calls[0]["duration_s"] == 60.0


@pytest.mark.asyncio
async def test_yue2_lets_the_model_choose_its_length_and_reports_progress_as_a_share() -> None:
    render = _Render(row=_row(model="yue2-3b", finish="complete"))
    said: list[str] = []
    out = await _tool(render)(
        {"prompt": "warm piano pop", "lyrics": "[Verse]\nhello there", "model": "YuE2"},
        _ctx(emit_progress=lambda *a: said.append(a[3])),
    )
    kw = render.calls[0]
    assert kw["model"] == "yue2-3b" and kw["duration_s"] is None and kw["language"] is None
    assert said == ["Composing a song with YuE2, 3% done"]
    assert isinstance(out, ToolOutput) and "ended the song early" not in out


@pytest.mark.asyncio
async def test_a_capped_yue2_song_still_reports_progress_as_a_share() -> None:
    render = _Render(row=_row(model="yue2-3b", finish="complete"))
    said: list[str] = []
    await _tool(render)(
        {
            "prompt": "warm piano pop",
            "lyrics": "[Verse]\nhello there",
            "model": "yue2",
            "seconds": 120,
        },
        _ctx(emit_progress=lambda *a: said.append(a[3])),
    )
    assert render.calls[0]["duration_s"] == 120
    assert said == ["Composing a song with YuE2, 3% done"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("args", "words"),
    [
        ({"language": "ja", "lyrics": "[Verse]\nhello"}, "English (en) and Chinese (zh) only"),
        ({"seconds": 400, "lyrics": "[Verse]\nhello"}, "between 10 and 360"),
        ({"seconds": 12, "lyrics": "\n".join(["one two three four five six"] * 20)}, "trim"),
    ],
)
async def test_what_yue2_cant_take_is_refused_in_words(args: dict, words: str) -> None:
    render = _Render()
    out = await _tool(render)({"prompt": "p", "model": "yue2", **args}, _ctx())
    assert isinstance(out, str) and words in out and render.calls == []


@pytest.mark.asyncio
async def test_a_yue2_song_cut_short_says_so() -> None:
    render = _Render(row=_row(model="yue2-3b", finish="truncated"))
    out = await _tool(render)({"prompt": "p", "lyrics": "[Verse]\nhello", "model": "yue2"}, _ctx())
    assert isinstance(out, ToolOutput) and "ended the song early" in out
    assert out.view is not None and out.view.data["finish"] == "truncated"


@pytest.mark.asyncio
async def test_an_unknown_model_names_all_three() -> None:
    out = await _tool(_Render())({"prompt": "p", "model": "big"}, _ctx())
    assert out == "`model` must be standard, xl or yue2."


_ALL = ["ace-step-1.5-turbo", "ace-step-1.5-xl-turbo", "yue2-3b"]
_SONG = "[Verse]\nThe kettle sings\n[Chorus]\nStay a while"


@pytest.mark.parametrize(
    ("usable", "args", "model"),
    [
        # Owner, 2026-12-20: ACE-Step by default, YuE2 for any dedicated song with lyrics.
        (_ALL, {}, "ace-step-1.5-turbo"),
        (_ALL, {"lyrics": _SONG}, "yue2-3b"),
        (_ALL, {"lyrics": _SONG, "language": "zh"}, "yue2-3b"),
        # Section tags alone are no song: still an instrumental.
        (_ALL, {"lyrics": "[Intro]\n[Outro]"}, "ace-step-1.5-turbo"),
        # What YuE2 can't take goes to ACE-Step rather than being refused.
        (_ALL, {"lyrics": _SONG, "language": "es"}, "ace-step-1.5-turbo"),
        (_ALL, {"lyrics": _SONG, "seconds": 420}, "ace-step-1.5-turbo"),
        (_ALL, {"lyrics": _SONG, "time_signature": "3"}, "ace-step-1.5-turbo"),
        # YuE2 not installed or switched off: songs stay on ACE-Step.
        (_ALL[:2], {"lyrics": _SONG}, "ace-step-1.5-turbo"),
        # Standard switched off: XL is ACE-Step's next.
        (["ace-step-1.5-xl-turbo", "yue2-3b"], {}, "ace-step-1.5-xl-turbo"),
        # Only YuE2 on: a song still goes to it.
        (["yue2-3b"], {"lyrics": _SONG}, "yue2-3b"),
        # ... but what it can't take leaves the core to say ACE-Step is switched off.
        (["yue2-3b"], {"lyrics": _SONG, "language": "es"}, None),
        # Lyrics that only say there are none are an instrumental.
        (_ALL, {"lyrics": "instrumental"}, "ace-step-1.5-turbo"),
        (_ALL, {"lyrics": "(No vocals)"}, "ace-step-1.5-turbo"),
        (_ALL, {"lyrics": "[Intro]\nnone\n[Outro]"}, "ace-step-1.5-turbo"),
        # Nothing on: the core refuses with its reason.
        ([], {"lyrics": _SONG}, None),
    ],
)
@pytest.mark.asyncio
async def test_a_blank_model_picks_by_the_ask_and_the_switches(
    usable: list[str], args: dict, model: str | None
) -> None:
    render = _Render(usable=usable, row=_row(model=model or "ace-step-1.5-turbo"))
    await _tool(render)({"prompt": "warm piano pop", **args}, _ctx())
    assert render.calls[0]["model"] == model


@pytest.mark.asyncio
async def test_a_named_model_wins_over_the_default() -> None:
    """An ACE-Step take the owner isn't happy with is redone on YuE2 by naming it, and a song
    can be kept on ACE-Step the same way."""
    render = _Render(usable=_ALL, row=_row(model="yue2-3b", finish="complete"))
    await _tool(render)({"prompt": "lofi", "lyrics": _SONG, "model": "yue2"}, _ctx())
    await _tool(render)({"prompt": "pop", "lyrics": _SONG, "model": "standard"}, _ctx())
    assert [c["model"] for c in render.calls] == ["yue2-3b", "ace-step-1.5-turbo"]


@pytest.mark.parametrize("usable", [_ALL, ["yue2-3b"]])
@pytest.mark.parametrize("lyrics", [None, "[Intro]\n[Outro]"])
@pytest.mark.asyncio
async def test_yue2_never_takes_an_instrumental(usable: list[str], lyrics: str | None) -> None:
    """YuE2 sang over beds asked for with no words (owner, 2026-12-20): an instrumental never
    defaults to it, and naming it for one is refused before any render."""
    render = _Render(usable=usable)
    args = {"prompt": "ambient, calm pads"} | ({"lyrics": lyrics} if lyrics else {})
    await _tool(render)(args, _ctx())
    named = await _tool(render)({**args, "model": "yue2"}, _ctx())
    assert [c["model"] for c in render.calls] == (
        ["ace-step-1.5-turbo"] if len(usable) > 1 else [None]
    )
    assert "only for songs with lyrics" in named


@pytest.mark.asyncio
async def test_a_builders_track_is_stamped_and_capped() -> None:
    """A builder's track is its crew's, and stops at its render cap (BUILDER_AGENTS_PLAN B4a)."""
    from jbrain.agent.renderqueue import BUILDER_RENDERS
    from jbrain.agent.tree import TreeState

    render = _Render()
    tool = _tool(render)
    tree = TreeState()
    ctx = _ctx(depth=1, tree=tree, agent_session_id="child-1")
    for _ in range(BUILDER_RENDERS):
        await tool({"prompt": "ambient", "seconds": "30"}, ctx)
    assert {kw["agent_session_id"] for kw in render.calls} == {"child-1"}
    out = await tool({"prompt": "ambient", "seconds": "30"}, ctx)
    assert isinstance(out, str) and out.startswith("Nothing was rendered")
    assert len(render.calls) == BUILDER_RENDERS
