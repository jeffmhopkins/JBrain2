"""The silence check (jbrain.music.levels), where jerv's music tools report it, and
`track_levels` (owner, 2026-12-20: a 90 s video bed whose music had stopped long before its end,
and nothing in the turn could tell)."""

from __future__ import annotations

import io
import uuid
from dataclasses import dataclass, field
from typing import Any, cast

import numpy as np
import pytest
import soundfile as sf

from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.musicmaketools import build_music_make_handlers
from jbrain.db.session import SessionContext
from jbrain.models.music import GeneratedMusic
from jbrain.music import levels

RATE = 22050
MUSIC_ID = uuid.UUID("0a1b2c3d-0000-4000-8000-0000000000ee")


def _tone(seconds: float, amp: float = 0.3) -> np.ndarray:
    t = np.arange(int(RATE * seconds)) / RATE
    return (amp * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def _track(*parts: tuple[str, float]) -> np.ndarray:
    """Stretches of `tone` or `silence`, in order."""
    out = [_tone(s) if kind == "tone" else np.zeros(int(RATE * s), np.float32) for kind, s in parts]
    return np.concatenate(out)


def _flac(x: np.ndarray) -> bytes:
    buf = io.BytesIO()
    sf.write(buf, np.stack([x, x], axis=1), RATE, format="FLAC", subtype="PCM_16")
    return buf.getvalue()


# ---------- the measure ----------


def test_music_that_stops_early_is_a_silent_tail() -> None:
    heard = levels.measure(_track(("tone", 52.3), ("silence", 37.7)), RATE)
    assert heard.tail_s == pytest.approx(37.7, abs=0.15)
    assert heard.head_s == 0 and heard.gaps == [] and not heard.all_silent
    said = levels.problem(heard)
    assert said is not None and "The music stops at 0:52." in said
    assert "the last 38 s of the 90 s file are silence" in said
    assert "track_levels" in said
    assert levels.brief(heard) == "silent after 0:52"


def test_a_hole_inside_and_silence_at_the_start_are_named() -> None:
    heard = levels.measure(
        _track(("silence", 2.5), ("tone", 10), ("silence", 4), ("tone", 10)), RATE
    )
    assert heard.head_s == pytest.approx(2.5, abs=0.15)
    assert [(round(g.start_s), round(g.end_s)) for g in heard.gaps] == [(12, 16)]
    said = levels.problem(heard, pointer=False)
    assert said is not None
    assert "the first 2.5 s are silence" in said and "inside at 0:12.5-0:16.5" in said
    assert "track_levels" not in said
    assert levels.brief(heard) == "has silence"


def test_a_track_that_plays_through_has_no_problem() -> None:
    # A rest under the gap threshold and a ring-out under the tail one are music.
    heard = levels.measure(
        _track(("tone", 20), ("silence", 1.0), ("tone", 20), ("silence", 1.5)), RATE
    )
    assert levels.problem(heard) is None and levels.brief(heard) is None
    assert heard.tail_s == pytest.approx(1.5, abs=0.15)


def test_a_fade_is_quieter_but_not_silence() -> None:
    x = _tone(30)
    x[-RATE * 10 :] *= np.linspace(1.0, 0.02, RATE * 10, dtype=np.float32)
    heard = levels.measure(x, RATE)
    assert heard.silences == () and levels.problem(heard) is None
    last = heard.steps(5.0)[-1][1]
    assert -40 < last < -10


def test_a_silent_render_says_so() -> None:
    heard = levels.measure(np.zeros(RATE * 10, np.float32), RATE)
    assert heard.all_silent and levels.brief(heard) == "silent"
    assert "silent from start to end" in (levels.problem(heard) or "")
    assert "Silent from start to end." in levels.report(heard, step_s=5)


def test_a_track_too_quiet_to_hear_is_silent_outright() -> None:
    heard = levels.measure(_tone(10, amp=1e-4), RATE)
    assert heard.all_silent


def test_the_report_names_level_peak_clipping_silences_and_a_timeline() -> None:
    x = _track(("tone", 6), ("silence", 4))
    x[100] = 1.0
    heard = levels.measure(np.stack([x, x], axis=1), RATE)
    text = levels.report(heard, step_s=2.0)
    assert "dBFS, peak 0.0 dBFS" in text and "ms of clipped samples" in text
    assert "Silent: 0:06.0-0:10.0 (4.0 s, end)." in text
    assert "Music from 0:00.0 to 0:06.0." in text
    rows = [ln for ln in text.splitlines() if ln[:1].isdigit()]
    assert len(rows) == 5 and rows[0].startswith("0:00.0") and "#" in rows[0]
    assert rows[-1].split()[1] == "-99"
    zoomed = levels.report(heard, step_s=0.5, start_s=5.0, end_s=7.0)
    assert [ln.split()[0] for ln in zoomed.splitlines() if ln[:1].isdigit()] == [
        "0:05.0",
        "0:05.5",
        "0:06.0",
        "0:06.5",
    ]
    assert "No silence" in levels.report(levels.measure(_tone(5), RATE), step_s=1)


def test_an_envelope_on_its_own_scale_finds_the_same_silence() -> None:
    fps = 30
    env = np.concatenate([np.full(fps * 50, 0.6), np.zeros(fps * 40)])
    heard = levels.from_envelope(env, fps, 90.0)
    assert not heard.absolute and heard.tail_s == pytest.approx(40, abs=0.2)
    assert levels.from_envelope(np.zeros(fps * 5), fps, 5.0).all_silent


def test_a_silent_file_off_the_tenth_is_still_silent_throughout() -> None:
    heard = levels.measure(np.zeros(int(48000 * 5.04), np.float32), 48000)
    assert heard.all_silent and levels.brief(heard) == "silent"
    assert "silent from start to end" in (levels.problem(heard) or "")


def test_stereo_out_of_phase_is_not_silence() -> None:
    x = _tone(10)
    heard = levels.measure(np.stack([x, -x], axis=1), RATE)
    assert heard.silences == () and not heard.all_silent


def test_timeline_edges_do_not_slip_a_window() -> None:
    heard = levels.measure(_tone(2), RATE)
    assert [round(t, 1) for t, _ in heard.steps(0.3, 0.3, 0.5)] == [0.3]
    assert len(heard.steps(0.1, 0.0, 1.1)) == 11


def test_a_faint_noise_floor_envelope_is_silent_by_its_peak() -> None:
    env = np.full(30 * 10, 0.6)
    assert levels.from_envelope(env, 30, 10.0, peak_dbfs=-80.0).all_silent
    assert not levels.from_envelope(env, 30, 10.0, peak_dbfs=-6.0).all_silent


def test_clock() -> None:
    assert levels.clock(0) == "0:00.0" and levels.clock(92.34) == "1:32.3"


# ---------- in jerv's tools ----------


def _row(**over: Any) -> GeneratedMusic:
    fields: dict[str, Any] = dict(
        id=MUSIC_ID,
        blob_sha256="sha",
        media_type="audio/flac",
        model="ace-step-1.5-turbo",
        prompt="ambient",
        duration_s=90.0,
        bpm=66,
        keyscale="D minor",
        timesignature="4",
        steps=8,
        seed=1,
        render_seconds=40.0,
        lyrics="",
        language="en",
        loop_bars=None,
        title="Soft Dunes",
    )
    fields.update(over)
    return GeneratedMusic(**fields)


class _Blobs:
    def __init__(self, data: bytes | None) -> None:
        self.data = data

    async def get(self, sha256: str) -> bytes:
        if self.data is None:
            raise FileNotFoundError(sha256)
        return self.data


class _Render:
    def __init__(self, row: GeneratedMusic) -> None:
        self.row = row

    async def music(self, ctx: SessionContext, **kw: Any) -> GeneratedMusic:
        return self.row

    async def usable_music_models(self) -> list[str]:
        return []


class _Repo:
    def __init__(self, row: GeneratedMusic | None) -> None:
        self.row = row

    async def get(self, session: Any, music_id: str) -> GeneratedMusic | None:
        return self.row if self.row and str(self.row.id) == music_id else None

    async def get_by_prefix(self, session: Any, prefix: str) -> GeneratedMusic | None:
        return self.row if self.row and str(self.row.id).startswith(prefix) else None

    async def find_by_title(self, session: Any, title: str) -> list[GeneratedMusic]:
        return [self.row] if self.row and self.row.title.lower() == title.lower() else []


class _Session:
    async def __aenter__(self) -> _Session:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def execute(self, *a: Any, **k: Any) -> None:
        return None


@dataclass
class _Ctx:
    session: SessionContext = field(
        default_factory=lambda: SessionContext(principal_id="owner", principal_kind="owner")
    )
    emit_progress: Any = None
    agent_session_id: str | None = None
    depth: int = 0
    tree: Any = None


def _handlers(data: bytes | None, row: GeneratedMusic | None = None) -> dict:
    row = row or _row()
    return build_music_make_handlers(
        cast(Any, _Render(row)),
        cast(Any, _Blobs(data)),
        cast(Any, _Repo(row)),
        cast(Any, lambda: _Session()),
    )


def _ctx() -> ToolContext:
    return cast(ToolContext, _Ctx())


@pytest.fixture(autouse=True)
def _no_rls(monkeypatch: pytest.MonkeyPatch) -> None:
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def scoped(maker: Any, ctx: Any):
        yield None

    monkeypatch.setattr("jbrain.agent.musicmaketools.scoped_session", scoped)


async def test_a_render_whose_music_stops_early_says_so() -> None:
    data = _flac(_track(("tone", 52.3), ("silence", 37.7)))
    out = await _handlers(data)["generate_music"]({"prompt": "ambient", "seconds": 90}, _ctx())
    assert isinstance(out, ToolOutput)
    assert "Silence check: The music stops at 0:52.3" in str(out)
    assert out.result_brief is not None and out.result_brief.endswith("· silent after 0:52")


async def test_a_render_that_plays_through_says_it_was_checked() -> None:
    out = await _handlers(_flac(_tone(20)))["generate_music"]({"prompt": "ambient"}, _ctx())
    assert "Silence check: sound plays through to the end." in str(out)


async def test_a_render_whose_audio_cannot_be_read_still_shows() -> None:
    out = await _handlers(None)["generate_music"]({"prompt": "ambient"}, _ctx())
    assert isinstance(out, ToolOutput) and "Track made and shown" in str(out)
    assert "Silence check" not in str(out)
    bad = await _handlers(b"not audio")["generate_music"]({"prompt": "ambient"}, _ctx())
    assert "Silence check" not in str(bad)


async def test_track_levels_reports_the_timeline_by_id_or_name() -> None:
    tool = _handlers(_flac(_track(("tone", 8), ("silence", 4))))["track_levels"]
    out = await tool({"music_id": str(MUSIC_ID)[:8]}, _ctx())
    assert isinstance(out, ToolOutput)
    text = str(out)
    assert text.startswith(f"Levels of Soft Dunes (music_id {MUSIC_ID}, 12.0 s).")
    assert "Silent: 0:08.0-0:12.0 (4.0 s, end)." in text
    assert "Silence check: The music stops at 0:08.0" in text and "track_levels shows" not in text
    assert out.result_brief == "silent after 0:08"
    by_name = await tool(
        {"music_id": "soft dunes", "start_s": 7, "end_s": 9, "step_s": 0.5}, _ctx()
    )
    assert [ln.split()[0] for ln in str(by_name).splitlines() if ln[:1].isdigit()] == [
        "0:07.0",
        "0:07.5",
        "0:08.0",
        "0:08.5",
    ]


async def test_track_levels_on_a_clean_track() -> None:
    out = await _handlers(_flac(_tone(5)))["track_levels"]({"music_id": str(MUSIC_ID)}, _ctx())
    assert isinstance(out, ToolOutput) and out.result_brief == "no silence"


@pytest.mark.parametrize(
    ("args", "data", "said"),
    [
        ({}, b"", "Give the music_id"),
        ({"music_id": "ffffffff"}, b"", "No track ffffffff"),
        ({"music_id": str(MUSIC_ID), "start_s": 5, "end_s": 2}, b"", "end_s after it"),
        ({"music_id": str(MUSIC_ID), "step_s": "x"}, b"", "must be a number"),
        ({"music_id": str(MUSIC_ID)}, None, "missing from the box"),
        ({"music_id": str(MUSIC_ID)}, b"junk", "could not be decoded"),
    ],
)
async def test_track_levels_refusals(args: dict, data: bytes | None, said: str) -> None:
    data = _flac(_tone(10)) if data == b"" else data
    out = await _handlers(data)["track_levels"](args, _ctx())
    assert said in str(out)


async def test_an_end_past_the_track_is_held_to_it() -> None:
    tool = _handlers(_flac(_tone(10)))["track_levels"]
    out = await tool({"music_id": str(MUSIC_ID), "end_s": 10000}, _ctx())
    assert "every 1 s" in str(out)
    past = await tool({"music_id": str(MUSIC_ID), "start_s": 20, "end_s": 30}, _ctx())
    assert "inside the track's 10.0 s" in str(past)


async def test_a_long_span_steps_coarser_to_fit() -> None:
    out = await _handlers(_flac(_tone(200)))["track_levels"]({"music_id": str(MUSIC_ID)}, _ctx())
    rows = [ln for ln in str(out).splitlines() if ln[:1].isdigit()]
    assert len(rows) <= 90 and "every 2.3 s" in str(out)
    assert rows[-1].startswith("3:1")


def test_body_span_is_between_a_songs_fades() -> None:
    t = np.arange(0, 60, 0.1)
    db = np.full_like(t, -14.0)
    db[t < 8] = -14 - 40 * (1 - t[t < 8] / 8)
    out = t > 45
    db[out] = -14 - 50 * (t[out] - 45) / 15
    span = levels.body_span(db, 0.1)
    assert span is not None
    assert 6.5 < span[0] < 8.0
    assert 45.5 < span[1] < 47.0


def test_body_span_of_a_flat_track_is_all_of_it() -> None:
    assert levels.body_span(np.full(300, -20.0), 0.1) == (0.0, 30.0)


def test_body_span_ignores_a_quiet_bar_inside_the_song() -> None:
    db = np.full(600, -14.0)
    db[300:310] = -40.0  # one second's rest mid-song
    span = levels.body_span(db, 0.1)
    assert span == (0.0, 60.0)


def test_body_span_of_silence_or_a_blip_is_none() -> None:
    assert levels.body_span(np.array([]), 0.1) is None
    assert levels.body_span(np.full(20, -14.0), 0.1) is None
