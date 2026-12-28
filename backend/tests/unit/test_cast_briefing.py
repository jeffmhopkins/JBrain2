"""A spoken briefing cast to a TV (cast/briefing.py), built by the real ffmpeg.

What is pinned: a report splits into the stories the phone's player skips between (a lead, each
level-1/2 heading, nothing from Sources on); words go to the TTS in sentence-bounded pieces; the
clip is one MP4 whose length is its stories' sound end to end, with each story's start recorded
so Prev and Next can seek to it; a second cast of the same report reuses the clip; and a refusal
or a TV that doesn't take it leaves the job failed with the words, never stuck.
"""

from __future__ import annotations

import asyncio
import io
import json
import math
import shutil
import struct
import subprocess
import wave
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from jbrain.cast import briefing as B
from jbrain.cast.screens import TvOutcome
from jbrain.cast.service import CastRefused, CastView

REPORT = """Good evening, here is the news.

## Weather
A **nor'easter** is building toward the coast [^1]. Travel will be slow.

## Space
The launch moved to [Friday](https://example.com). Crews are standing by.

### Detail
Still part of the space story.

## Sources
[^1] https://example.com/weather
"""


def test_stories_split_as_the_phone_player_does() -> None:
    got = B.stories(REPORT)
    assert [s.title for s in got] == ["", "Weather", "Space"]
    assert got[0].words == "Good evening, here is the news."
    assert "nor'easter" in got[1].words and "[^1]" not in got[1].words
    assert "Friday" in got[2].words and "example.com" not in got[2].words
    assert "Still part of the space story." in got[2].words
    assert all("http" not in s.words for s in got)


def test_heading_without_words_and_empty_report_say_nothing() -> None:
    assert B.stories("## Empty\n\n## Also empty\n") == []
    assert B.stories("") == []


def test_chunks_break_between_sentences_and_bound_long_ones() -> None:
    words = "One two. Three four five. Six."
    assert B.chunks(words, limit=12) == ["One two.", "Three four", "five. Six."]
    assert B.chunks(words, limit=400) == [words]
    long = " ".join(["word"] * 300)
    pieces = B.chunks(long, limit=50)
    assert all(len(p) <= 50 for p in pieces)
    assert " ".join(pieces) == long


pytestmark_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="needs ffmpeg and ffprobe",
)


def _wav(seconds: float, rate: int = 24000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(
            b"".join(
                struct.pack("<h", int(6000 * math.sin(2 * math.pi * 330 * i / rate)))
                for i in range(int(seconds * rate))
            )
        )
    return buf.getvalue()


@dataclass
class FakeCasts:
    outcome: str = "shown"
    why: str = ""
    refuse: str | None = None
    plays: list[dict[str, Any]] = field(default_factory=list)
    stops: list[tuple[str, list[str]]] = field(default_factory=list)
    hold: asyncio.Event | None = None
    playing: asyncio.Event = field(default_factory=asyncio.Event)

    async def stop(self, notice_id: str, tv_ids: list[str]) -> dict[str, bool]:
        self.stops.append((notice_id, tv_ids))
        return dict.fromkeys(tv_ids, True)

    async def play(self, **kw: Any) -> CastView:
        self.playing.set()
        if self.hold is not None:
            await self.hold.wait()
        if self.refuse:
            raise CastRefused(self.refuse)
        clip: Path = kw["clip"]
        self.plays.append({**kw, "size": await asyncio.to_thread(lambda: clip.stat().st_size)})
        return CastView(
            id=f"n{len(self.plays)}",
            sender=kw["sender"],
            title=kw["title"],
            body="",
            seconds=60,
            created_at=datetime.now(UTC),
            stopped_at=None,
            tvs=[
                TvOutcome(
                    kw["tv_ids"][0], "Den", self.outcome, "" if self.outcome == "shown" else "busy"
                )
            ],
        )


def _slide(_title: str, _stories: list[B.Story], k: int) -> bytes:
    from PIL import Image  # noqa: PLC0415 - only the ffmpeg tests draw

    buf = io.BytesIO()
    Image.new("RGB", (320, 180), (20 * k, 40, 60)).save(buf, format="PNG")
    return buf.getvalue()


async def _settle(svc: B.BriefingCasts, job_id: str) -> B.Job:
    for _ in range(600):
        job = svc.get(job_id)
        assert job is not None
        if job.state in ("cast", "failed"):
            return job
        await asyncio.sleep(0.05)
    raise AssertionError("job never settled")


def _probe(path: Path) -> dict[str, Any]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True,
        check=True,
    )
    return json.loads(out.stdout)


@pytestmark_ffmpeg
async def test_build_casts_one_clip_with_each_story_start(tmp_path: Path) -> None:
    spoken: list[str] = []

    async def speak(words: str) -> bytes:
        spoken.append(words)
        return _wav(1.0)

    casts = FakeCasts()
    svc = B.BriefingCasts(casts, speak, slide=_slide, root=tmp_path)  # type: ignore[arg-type]
    job = svc.start(report_md=REPORT, title="Daily news", tv_id="tv1", sender="owner")
    assert job.total == 3 and job.titles == ["Intro", "Weather", "Space"]
    job = await _settle(svc, job.id)
    assert job.state == "cast", job.why
    assert job.notice_id == "n1" and svc.for_notice("n1") is job
    assert len(spoken) == 3
    (play,) = casts.plays
    assert play["tv_ids"] == ["tv1"] and play["replace"] is False and play["sender"] == "owner"
    # Three one-second stories, each with its beat, after the lead-in.
    expected = 3 * (1.0 + B.GAP_S) + B.K.LEAD_IN_S
    assert play["clip_seconds"] == pytest.approx(expected, abs=0.3)
    assert job.chapters[0] == pytest.approx(B.K.LEAD_IN_S, abs=0.05)
    assert job.chapters[1] == pytest.approx(B.K.LEAD_IN_S + 1.0 + B.GAP_S, abs=0.1)
    assert job.chapters[2] == pytest.approx(B.K.LEAD_IN_S + 2 * (1.0 + B.GAP_S), abs=0.15)
    info = _probe(play["clip"])
    kinds = sorted(s["codec_name"] for s in info["streams"])
    assert kinds == ["aac", "h264"]
    assert float(info["format"]["duration"]) == pytest.approx(expected, abs=0.4)

    # The same report again starts from the kept clip: nothing is read aloud twice.
    again = await _settle(
        svc, svc.start(report_md=REPORT, title="Daily news", tv_id="tv2", sender="jerv").id
    )
    assert again.state == "cast" and len(spoken) == 3
    assert casts.plays[1]["clip"] == play["clip"]


@pytestmark_ffmpeg
async def test_a_tv_that_skips_it_fails_the_job_with_its_words(tmp_path: Path) -> None:
    async def speak(_w: str) -> bytes:
        return _wav(0.4)

    skips = FakeCasts(outcome="skipped", why="busy")
    svc = B.BriefingCasts(skips, speak, slide=_slide, root=tmp_path)  # type: ignore[arg-type]
    job = await _settle(svc, svc.start(report_md="Hello.", title="", tv_id="t", sender="owner").id)
    assert job.state == "failed" and job.why == "busy" and job.title == "News briefing"


@pytestmark_ffmpeg
async def test_a_refused_cast_fails_the_job(tmp_path: Path) -> None:
    async def speak(_w: str) -> bytes:
        return _wav(0.4)

    svc = B.BriefingCasts(FakeCasts(refuse="no_tvs"), speak, slide=_slide, root=tmp_path)  # type: ignore[arg-type]
    job = await _settle(svc, svc.start(report_md="Hello.", title="x", tv_id="t", sender="owner").id)
    assert job.state == "failed" and job.why == "no_tvs"


async def test_a_voice_that_fails_fails_the_job(tmp_path: Path) -> None:
    async def speak(_w: str) -> bytes:
        raise CastRefused("tts_unavailable", 503)

    svc = B.BriefingCasts(FakeCasts(), speak, slide=_slide, root=tmp_path)  # type: ignore[arg-type]
    job = await _settle(svc, svc.start(report_md="Hello.", title="x", tv_id="t", sender="owner").id)
    assert job.state == "failed" and job.why == "tts_unavailable"
    assert await asyncio.to_thread(lambda: list(tmp_path.iterdir())) == []


@pytestmark_ffmpeg
async def test_too_long_refuses_before_any_cast(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(B.K, "MAX_SECONDS", 1)
    # Past the up-front guess, so it is the exact length after reading that refuses.
    monkeypatch.setattr(B, "_TOO_LONG_MARGIN", 1e9)

    async def speak(_w: str) -> bytes:
        return _wav(0.6)

    casts = FakeCasts()
    svc = B.BriefingCasts(casts, speak, slide=_slide, root=tmp_path)  # type: ignore[arg-type]
    job = await _settle(svc, svc.start(report_md=REPORT, title="x", tv_id="t", sender="owner").id)
    assert job.state == "failed" and job.why == "too_long" and casts.plays == []


def test_nothing_to_say_is_refused_up_front(tmp_path: Path) -> None:
    async def speak(_w: str) -> bytes:
        return b""

    svc = B.BriefingCasts(FakeCasts(), speak, root=tmp_path)  # type: ignore[arg-type]
    with pytest.raises(CastRefused) as exc:
        svc.start(report_md="## Sources\nhttp://x", title="x", tv_id="t", sender="owner")
    assert exc.value.reason == "nothing_to_say"


def test_default_slide_draws_a_frame() -> None:
    png = B.default_slide("Daily news", B.stories(REPORT), 1)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


@pytestmark_ffmpeg
async def test_a_cancelled_job_never_reaches_the_tv(tmp_path: Path) -> None:
    gate = asyncio.Event()

    async def speak(_w: str) -> bytes:
        await gate.wait()
        return _wav(0.4)

    casts = FakeCasts()
    svc = B.BriefingCasts(casts, speak, slide=_slide, root=tmp_path)  # type: ignore[arg-type]
    job = svc.start(report_md="Hello.", title="x", tv_id="t", sender="owner")
    assert svc.cancel(job.id) is job and job.why == "cancelled"
    gate.set()
    for _ in range(200):
        if not svc._tasks:
            break
        await asyncio.sleep(0.05)
    assert job.state == "failed" and job.why == "cancelled" and casts.plays == []
    assert svc.cancel("nope") is None


@pytestmark_ffmpeg
async def test_called_off_on_its_way_to_the_tv_comes_straight_down(tmp_path: Path) -> None:
    async def speak(_w: str) -> bytes:
        return _wav(0.4)

    casts = FakeCasts(hold=asyncio.Event())
    svc = B.BriefingCasts(casts, speak, slide=_slide, root=tmp_path)  # type: ignore[arg-type]
    job = svc.start(report_md="Hello.", title="x", tv_id="t", sender="owner")
    await asyncio.wait_for(casts.playing.wait(), 30)
    assert job.state == "casting"
    svc.cancel(job.id)
    assert casts.hold is not None
    casts.hold.set()
    for _ in range(200):
        if not svc._tasks:
            break
        await asyncio.sleep(0.05)
    assert job.state == "failed" and job.why == "cancelled"
    assert casts.stops == [("n1", ["t"])]


@pytestmark_ffmpeg
async def test_story_starts_land_on_whole_frames(tmp_path: Path) -> None:
    async def speak(words: str) -> bytes:
        return _wav(0.73)

    casts = FakeCasts()
    svc = B.BriefingCasts(casts, speak, slide=_slide, root=tmp_path)  # type: ignore[arg-type]
    job = await _settle(svc, svc.start(report_md=REPORT, title="x", tv_id="t", sender="o").id)
    assert job.state == "cast", job.why
    step = 1 / B.FPS
    for a, b in zip(job.chapters[1:], job.chapters[2:], strict=False):
        assert round((b - a) / step, 6) % 1 == 0
    info = _probe(casts.plays[0]["clip"])
    assert float(info["format"]["duration"]) == pytest.approx(job.seconds, abs=0.25)


@pytestmark_ffmpeg
async def test_a_second_cast_of_the_same_briefing_shows_the_shared_progress(
    tmp_path: Path,
) -> None:
    gate = asyncio.Event()

    async def speak(_w: str) -> bytes:
        await gate.wait()
        return _wav(0.4)

    svc = B.BriefingCasts(FakeCasts(), speak, slide=_slide, root=tmp_path)  # type: ignore[arg-type]
    one = svc.start(report_md=REPORT, title="x", tv_id="a", sender="o")
    two = svc.start(report_md=REPORT, title="x", tv_id="b", sender="o")
    gate.set()
    one, two = await _settle(svc, one.id), await _settle(svc, two.id)
    assert one.state == two.state == "cast" and two.done == two.total == 3
    assert one.chapters == two.chapters


def test_plainly_too_long_is_refused_before_any_reading(tmp_path: Path) -> None:
    async def speak(_w: str) -> bytes:
        raise AssertionError("nothing is read")

    svc = B.BriefingCasts(FakeCasts(), speak, root=tmp_path)  # type: ignore[arg-type]
    with pytest.raises(CastRefused) as exc:
        svc.start(report_md="word " * 10_000, title="x", tv_id="t", sender="owner")
    assert exc.value.reason == "too_long"


def test_hundreds_of_stories_are_refused_up_front(tmp_path: Path) -> None:
    async def speak(_w: str) -> bytes:
        raise AssertionError("nothing is read")

    svc = B.BriefingCasts(FakeCasts(), speak, root=tmp_path)  # type: ignore[arg-type]
    md = "".join(f"## {k}\nWord.\n" for k in range(B.MAX_STORIES + 1))
    with pytest.raises(CastRefused) as exc:
        svc.start(report_md=md, title="x", tv_id="t", sender="owner")
    assert exc.value.reason == "too_many_stories"


async def test_a_build_everyone_called_off_stops_reading(tmp_path: Path) -> None:
    said: list[str] = []
    first = asyncio.Event()
    go = asyncio.Event()

    async def speak(w: str) -> bytes:
        said.append(w)
        first.set()
        await go.wait()
        return _wav(0.2)

    svc = B.BriefingCasts(FakeCasts(), speak, slide=_slide, root=tmp_path)  # type: ignore[arg-type]
    job = svc.start(report_md=REPORT, title="x", tv_id="t", sender="owner")
    await asyncio.wait_for(first.wait(), 10)
    svc.cancel(job.id)
    go.set()
    for _ in range(200):
        if not svc._tasks:
            break
        await asyncio.sleep(0.05)
    assert job.why == "cancelled" and len(said) == 1


def test_its_folder_starts_empty(tmp_path: Path) -> None:
    root = tmp_path / "briefs"
    root.mkdir()
    (root / "jbrain-brief-old").mkdir()

    async def speak(_w: str) -> bytes:
        return b""

    B.BriefingCasts(FakeCasts(), speak, root=root)  # type: ignore[arg-type]
    assert list(root.iterdir()) == []
