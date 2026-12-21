"""jerv's `make_loop` handler (jbrain.agent.musicmaketools) end to end over the real loop
toolkit: the render core, the blob store and the repo are faked, and the "track" is a
synthetic tone, so these pin what reaches each and the sentence the model gets back."""

from __future__ import annotations

import io
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, cast

import numpy as np
import pytest
import soundfile as sf

from jbrain.agent import musicmaketools
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.musicmaketools import build_music_make_handlers
from jbrain.db.session import SessionContext
from jbrain.image_gen.render import NoRoomError
from jbrain.models.music import GeneratedMusic
from jbrain.music import loop as looper

SOURCE = uuid.UUID("0a1b2c3d-0000-4000-8000-0000000000aa")
RATE = 8000


def _wav(seconds: float, *, hz: float = 221.7) -> bytes:
    t = np.arange(round(seconds * RATE)) / RATE
    x = (0.4 * np.sin(2 * np.pi * hz * t)).astype(np.float32)
    out = io.BytesIO()
    sf.write(out, np.stack([x, x], 1), RATE, format="WAV")
    return out.getvalue()


def _track(**over: Any) -> GeneratedMusic:
    fields: dict[str, Any] = dict(
        id=SOURCE,
        blob_sha256="sha-src",
        media_type="audio/mpeg",
        model="ace-step-1.5-turbo",
        prompt="ambient, calm",
        duration_s=30.0,
        bpm=120,
        keyscale="D minor",
        timesignature="4",
        steps=8,
        seed=7,
        render_seconds=15.0,
        lyrics="",
        language="en",
        loop_bars=None,
        source_id=None,
    )
    fields.update(over)
    return GeneratedMusic(**fields)


class _Blobs:
    def __init__(self, store: dict[str, bytes]) -> None:
        self.store = store

    async def get(self, sha: str) -> bytes:
        if sha not in self.store:
            raise FileNotFoundError(sha)
        return self.store[sha]

    async def put(self, data: bytes) -> str:
        self.store["sha-loop"] = data
        return "sha-loop"


class _Repo:
    def __init__(self, rows: dict[str, GeneratedMusic]) -> None:
        self.rows = rows
        self.inserted: dict | None = None

    async def get(self, session: object, music_id: str) -> GeneratedMusic | None:
        return self.rows.get(music_id)

    async def find_by_title(self, session: object, title: str) -> list[GeneratedMusic]:
        return []

    async def insert(self, session: object, **kw: Any) -> GeneratedMusic:
        self.inserted = kw
        # The library columns' server defaults, which a row built in Python doesn't get.
        return GeneratedMusic(id=uuid.uuid4(), **{"title": "", "starred": False, "tags": [], **kw})


class _Render:
    def __init__(self, row: GeneratedMusic | None = None, error: Exception | None = None):
        self.row = row
        self.error = error
        self.calls: list[dict] = []

    async def music(self, ctx: SessionContext, **kw: Any) -> GeneratedMusic:
        self.calls.append(kw)
        if self.error:
            raise self.error
        assert self.row is not None
        return self.row


@dataclass
class _Ctx:
    session: SessionContext = field(
        default_factory=lambda: SessionContext(principal_id="owner", principal_kind="owner")
    )
    emit_progress: Any = None
    agent_session_id: str | None = None
    depth: int = 0
    tree: Any = None
    helper: Any = None


def _ctx(**kw: Any) -> ToolContext:
    return cast(ToolContext, _Ctx(**kw))


@pytest.fixture
def scoped(monkeypatch: pytest.MonkeyPatch) -> list[SessionContext]:
    seen: list[SessionContext] = []

    @asynccontextmanager
    async def _scoped(maker: object, ctx: SessionContext):
        seen.append(ctx)
        yield object()

    monkeypatch.setattr("jbrain.agent.musicmaketools.scoped_session", _scoped)
    monkeypatch.setattr("jbrain.music.loop_store.scoped_session", _scoped)
    return seen


def _make(render: _Render, repo: _Repo, blobs: _Blobs):
    handlers = build_music_make_handlers(*cast(Any, (render, blobs, repo, None)))
    return handlers["make_loop"]


@pytest.mark.asyncio
async def test_a_chat_track_becomes_a_flac_loop_row(scoped: list[SessionContext]) -> None:
    repo = _Repo({str(SOURCE): _track()})
    blobs = _Blobs({"sha-src": _wav(30)})
    seen: list[tuple] = []
    out = await _make(_Render(), repo, blobs)(
        {"source_music_id": str(SOURCE), "bars": 8}, _ctx(emit_progress=lambda *a: seen.append(a))
    )
    assert isinstance(out, ToolOutput)
    kw = repo.inserted
    assert kw is not None
    assert kw["media_type"] == "audio/flac" and kw["loop_bars"] == 8
    assert kw["source_id"] == SOURCE and kw["blob_sha256"] == "sha-loop"
    # A chat loop waits for the card's Add to library (owner, 2026-12-14).
    assert kw["in_library"] is False
    assert kw["duration_s"] == pytest.approx(16.0, abs=0.01)  # 8 bars of 4/4 at 120 BPM
    assert (kw["prompt"], kw["bpm"], kw["seed"], kw["model"]) == (
        "ambient, calm",
        120,
        7,
        "ace-step-1.5-turbo",
    )
    assert blobs.store["sha-loop"][:4] == b"fLaC"
    assert out.view is not None and out.view.data["loop_bars"] == 8
    assert out.view.data["media_type"] == "audio/flac"
    assert "8 bars of 4/4 at 120 BPM" in out and "scored clean" in out
    assert out.result_brief == "8 bars · clean"
    assert seen == [(0, 0, None, "Cutting a seamless loop")]
    # Both the read and the write ran under the caller's own RLS scope.
    assert len(scoped) == 2 and all(c.principal_id == "owner" for c in scoped)


@pytest.mark.asyncio
async def test_a_prompt_renders_a_track_sized_for_the_loop(scoped: list[SessionContext]) -> None:
    rendered = _track(blob_sha256="sha-new", bpm=120, duration_s=40.0)
    render = _Render(row=rendered)
    repo = _Repo({})
    blobs = _Blobs({"sha-new": _wav(40)})
    out = await _make(render, repo, blobs)(
        {"prompt": "ambient", "bpm": 120, "bars": 8, "model": "xl", "seed": 3}, _ctx()
    )
    kw = render.calls[0]
    # A short loop still renders the 45 s floor, so it comes from the track's middle: ACE-Step
    # writes an intro and an ending a loop must stay clear of (owner, 2026-12-14).
    assert kw["duration_s"] == 45.0
    assert (kw["bpm"], kw["seed"], kw["model"]) == (120, 3, "ace-step-1.5-xl-turbo")
    assert "lyrics" not in kw  # loops are instrumental
    assert kw["in_library"] is False
    assert isinstance(out, ToolOutput) and repo.inserted and repo.inserted["loop_bars"] == 8
    assert repo.inserted["in_library"] is False


@pytest.mark.asyncio
async def test_a_prompt_with_no_bars_asks_for_thirty_two_within_the_length_cap(
    scoped: list[SessionContext],
) -> None:
    render = _Render(row=_track(bpm=40))
    await _make(render, _Repo({}), _Blobs({"sha-src": _wav(10)}))(
        {"prompt": "drone", "bpm": 40}, _ctx()
    )
    # 32 bars at 40 BPM is 192 s of loop: the track is the least that holds it clear of its
    # intro and ending, within the 480 s cap.
    assert 192 + 8 + 14 <= render.calls[0]["duration_s"] <= 480


@pytest.mark.asyncio
async def test_a_prompt_with_no_bars_renders_a_minutes_long_loop(
    scoped: list[SessionContext],
) -> None:
    """Game music wants long loops: 32 bars of 4/4 at 120 BPM is 64 s of loop."""
    render = _Render(row=_track())
    await _make(render, _Repo({}), _Blobs({"sha-src": _wav(10)}))(
        {"prompt": "drone", "bpm": 120}, _ctx()
    )
    assert render.calls[0]["duration_s"] >= 64


@pytest.mark.parametrize(
    ("args", "needle"),
    [
        ({}, "exactly one source"),
        ({"source_music_id": "x", "prompt": "y"}, "exactly one source"),
        ({"source_music_id": "x", "bars": 0}, "`bars` must be a whole number from 1 to 256"),
        ({"source_music_id": "x", "bars": 2.5}, "`bars` must be a whole number"),
        ({"prompt": "y", "bpm": 60, "bars": 128, "time_signature": "6"}, "at most 75 bars"),
        ({"prompt": "y", "time_signature": "x/4"}, "`time_signature` must be one of"),
        ({"prompt": "y", "time_signature": "100"}, "`time_signature` must be one of"),
        ({"prompt": "y", "model": "huge"}, "`model` must be standard, xl or yue2"),
    ],
)
@pytest.mark.asyncio
async def test_bad_arguments_are_refused_before_any_work(
    args: dict, needle: str, scoped: list[SessionContext]
) -> None:
    render = _Render()
    out = await _make(render, _Repo({}), _Blobs({}))(args, _ctx())
    assert needle in out
    assert render.calls == [] and scoped == []


@pytest.mark.asyncio
async def test_an_unknown_track_is_a_sentence(scoped: list[SessionContext]) -> None:
    out = await _make(_Render(), _Repo({}), _Blobs({}))({"source_music_id": "nope"}, _ctx())
    assert "No track nope" in out


@pytest.mark.asyncio
async def test_a_loop_is_not_looped_again(scoped: list[SessionContext]) -> None:
    repo = _Repo({str(SOURCE): _track(loop_bars=8)})
    out = await _make(_Render(), repo, _Blobs({}))({"source_music_id": str(SOURCE)}, _ctx())
    assert "already a seamless loop" in out and repo.inserted is None


@pytest.mark.asyncio
async def test_missing_audio_is_a_sentence(scoped: list[SessionContext]) -> None:
    repo = _Repo({str(SOURCE): _track()})
    out = await _make(_Render(), repo, _Blobs({}))({"source_music_id": str(SOURCE)}, _ctx())
    assert "audio is missing" in out


@pytest.mark.asyncio
async def test_too_many_bars_for_the_track_is_the_toolkit_s_sentence(
    scoped: list[SessionContext],
) -> None:
    repo = _Repo({str(SOURCE): _track()})
    out = await _make(_Render(), repo, _Blobs({"sha-src": _wav(10)}))(
        {"source_music_id": str(SOURCE), "bars": 32}, _ctx()
    )
    assert "holds at most" in out and repo.inserted is None


@pytest.mark.asyncio
async def test_a_render_refusal_is_relayed(scoped: list[SessionContext]) -> None:
    out = await _make(_Render(error=NoRoomError("needs 14 GB.")), _Repo({}), _Blobs({}))(
        {"prompt": "ambient"}, _ctx()
    )
    assert "nothing was unloaded" in out


@pytest.mark.asyncio
async def test_an_audible_join_is_reported(
    scoped: list[SessionContext], monkeypatch: pytest.MonkeyPatch
) -> None:
    rough = looper.SeamScore(level_db=5.5, spectral=0.2, click=1.0)
    real = looper.make_loop

    def _rough(*a: Any, **kw: Any) -> looper.Loop:
        made = real(*a, **kw)
        return looper.Loop(made.audio, made.rate, made.bars, made.start_s, rough)

    monkeypatch.setattr("jbrain.music.loop.make_loop", _rough)
    repo = _Repo({str(SOURCE): _track()})
    out = await _make(_Render(), repo, _Blobs({"sha-src": _wav(30)}))(
        {"source_music_id": str(SOURCE)}, _ctx()
    )
    assert "may be audible (a 5.5 dB level step" in out
    assert isinstance(out, ToolOutput) and out.result_brief.endswith("check the join")


@pytest.mark.asyncio
async def test_a_fresh_track_too_short_to_loop_is_named_for_a_retry(
    scoped: list[SessionContext],
) -> None:
    # The model ended early: the rendered track cannot hold the bars it was sized for.
    render = _Render(row=_track(blob_sha256="sha-new"))
    out = await _make(render, _Repo({}), _Blobs({"sha-new": _wav(10)}))(
        {"prompt": "ambient", "bpm": 120, "bars": 8}, _ctx()
    )
    assert "holds at most" in out and f"music_id {SOURCE}" in out


@pytest.mark.asyncio
async def test_a_fresh_track_that_will_not_decode_gets_no_retry_hint(
    scoped: list[SessionContext],
) -> None:
    render = _Render(row=_track(blob_sha256="sha-new"))
    out = await _make(render, _Repo({}), _Blobs({"sha-new": b"garbage"}))(
        {"prompt": "ambient", "bars": 4}, _ctx()
    )
    assert "could not be decoded" in out and "fewer bars" not in out


@pytest.mark.parametrize(
    ("seconds", "bpm", "beats", "bars"),
    [(30, 72, 4, 8), (30, 80, 4, 12), (60, 90, 4, 24), (8, 60, 4, 2), (120, 120, 3, 80)],
)
def test_seconds_become_whole_phrases(seconds: float, bpm: float, beats: int, bars: int) -> None:
    """jerv spent a minute and a half on bar arithmetic and landed on 9 bars, mid-phrase: the
    tool takes seconds and answers in whole 4-bar phrases."""
    assert musicmaketools.bars_for_seconds(seconds, bpm, beats) == bars


@pytest.mark.asyncio
async def test_a_prompt_with_seconds_renders_that_many_phrases(
    scoped: list[SessionContext],
) -> None:
    render = _Render(row=_track(blob_sha256="sha-new", bpm=72, duration_s=60.0))
    repo = _Repo({})
    await _make(render, repo, _Blobs({"sha-new": _wav(60)}))(
        {"prompt": "ambient", "bpm": 72, "seconds": 30}, _ctx()
    )
    assert repo.inserted and repo.inserted["loop_bars"] == 8


@pytest.mark.asyncio
async def test_seconds_past_the_bar_limit_ask_for_fewer_seconds(
    scoped: list[SessionContext],
) -> None:
    render = _Render()
    out = await _make(render, _Repo({}), _Blobs({}))(
        {"prompt": "y", "bpm": 200, "time_signature": "2", "seconds": 470}, _ctx()
    )
    assert "ask for fewer seconds" in out and render.calls == []


@pytest.mark.asyncio
async def test_bars_win_over_seconds(scoped: list[SessionContext]) -> None:
    render = _Render(row=_track(blob_sha256="sha-new", bpm=120, duration_s=45.0))
    repo = _Repo({})
    await _make(render, repo, _Blobs({"sha-new": _wav(45)}))(
        {"prompt": "y", "bpm": 120, "bars": 8, "seconds": 1}, _ctx()
    )
    assert repo.inserted and repo.inserted["loop_bars"] == 8


@pytest.mark.asyncio
async def test_yue2_is_not_looped_until_its_beat_is_checked(scoped: list[SessionContext]) -> None:
    """YUE2_MUSIC_PLAN Y4: a loop's bar grid needs the score's tempo to match the audio."""
    repo = _Repo({str(SOURCE): _track(model="yue2-3b")})
    out = await _make(_Render(), repo, _Blobs({}))({"source_music_id": str(SOURCE)}, _ctx())
    assert "can't loop a YuE2 song yet" in out and repo.inserted is None
    render = _Render()
    out = await _make(render, _Repo({}), _Blobs({}))({"prompt": "p", "model": "yue2"}, _ctx())
    assert "can't use yue2 yet" in out and render.calls == []
    # The model is checked first, so a yue2 ask hears why before any other complaint.
    out = await _make(render, _Repo({}), _Blobs({}))(
        {"prompt": "p", "model": "yue2", "bars": 200}, _ctx()
    )
    assert "can't use yue2 yet" in out


# --- a builder's loops (BUILDER_AGENTS_PLAN B4b) ----------------------------------------------

CREW_CHAT = "66666666-0000-4000-8000-000000000006"


class _CrewRepo(_Repo):
    """`get_in_crew`: only the tracks the crew made (`crew`) or jerv handed over."""

    def __init__(self, rows: dict[str, GeneratedMusic], crew: set[str]) -> None:
        super().__init__(rows)
        self.crew = crew

    async def get_in_crew(
        self, session: object, ref: str, *, chat: uuid.UUID, granted: frozenset[uuid.UUID]
    ) -> GeneratedMusic | None:
        assert chat == uuid.UUID(CREW_CHAT)
        hit = next((r for k, r in self.rows.items() if k.startswith(ref)), None)
        return hit if hit is not None and (str(hit.id) in self.crew or hit.id in granted) else None


def _builder(handover: set[str] | None = None) -> ToolContext:
    from types import SimpleNamespace

    from jbrain.agent.tree import TreeState

    tree = TreeState()
    tree.handover |= handover or set()
    return _ctx(
        depth=1, tree=tree, agent_session_id="child-1", helper=SimpleNamespace(chat=CREW_CHAT)
    )


@pytest.mark.asyncio
async def test_a_builder_loops_only_a_crew_track_and_its_loop_is_the_crews(
    scoped: list[SessionContext],
) -> None:
    owners = uuid.UUID("0a1b2c3d-0000-4000-8000-0000000000ee")
    repo = _CrewRepo({str(SOURCE): _track(), str(owners): _track(id=owners)}, crew={str(SOURCE)})
    make = _make(_Render(), repo, _Blobs({"sha-src": _wav(30)}))
    out = await make({"source_music_id": str(SOURCE)[:8], "bars": 8}, _builder())
    assert isinstance(out, ToolOutput)
    assert repo.inserted is not None and repo.inserted["agent_session_id"] == "child-1"
    repo.inserted = None
    missed = await make({"source_music_id": str(owners), "bars": 8}, _builder())
    assert "No track with that id is yours to use" in missed and repo.inserted is None
    handed = await make({"source_music_id": str(owners), "bars": 8}, _builder({f"music:{owners}"}))
    assert isinstance(handed, ToolOutput)
