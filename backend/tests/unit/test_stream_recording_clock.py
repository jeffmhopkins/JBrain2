"""The window capture's recording clock: a live window is read in real time, so the card
counts the seconds along instead of sitting on "Opening stream…" for the whole read."""

import asyncio

import pytest

from jbrain.ingest import stream_analysis
from jbrain.stream import StreamSample


async def test_a_live_window_counts_its_seconds_along(monkeypatch) -> None:
    monkeypatch.setattr(stream_analysis, "_CLOCK_TICK_S", 0.01)
    reports: list[tuple[int, int, str]] = []

    async def capture() -> StreamSample:
        await asyncio.sleep(0.05)
        return StreamSample(frames=[])

    sample = await stream_analysis._with_recording_clock(
        capture(), 120.0, True, lambda step, total, label: reports.append((step, total, label))
    )

    assert sample.frames == []
    assert len(reports) > 1  # ticked while it waited, not once at the end
    assert all(total == 120 for _, total, _ in reports)
    assert reports[0][2] == "Recording the live stream 0:00 of 2:00"


async def test_a_stopped_capture_is_cancelled_with_its_clock(monkeypatch) -> None:
    monkeypatch.setattr(stream_analysis, "_CLOCK_TICK_S", 0.01)
    stopped = asyncio.Event()

    async def capture() -> StreamSample:
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            stopped.set()
            raise
        return StreamSample(frames=[])

    task = asyncio.ensure_future(
        stream_analysis._with_recording_clock(
            capture(), 60.0, True, lambda step, total, label: None
        )
    )
    await asyncio.sleep(0.03)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert stopped.is_set()
