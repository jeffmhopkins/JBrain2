"""A reply's first line in a Qwen3 voice played as the box renders it (growbot-box.js
`__gbStreamLine`). The player runs in node against a fake Web Audio context and a fake stream
(growbot_stream_line_harness.js): it schedules the frames back to back, hands the line back to
the page's whole-clip path when nothing has played, a stop silences every frame, and the
mouth follows it."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

_GROWBOT = Path(__file__).resolve().parents[3] / "growbot"
_HARNESS = Path(__file__).with_name("growbot_stream_line_harness.js")


def _run(scenario: str) -> dict[str, Any]:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    shim = _GROWBOT / "site" / "growbot-box.js"
    out = subprocess.run(
        [node, str(_HARNESS), str(shim), scenario], capture_output=True, text=True, check=True
    )
    return json.loads(out.stdout)


def test_the_built_site_carries_the_player_as_written() -> None:
    shim = (_GROWBOT / "site" / "growbot-box.js").read_text(encoding="utf-8")
    assert (_GROWBOT / "patches" / "growbot-box.js").read_text(encoding="utf-8") == shim
    page = (_GROWBOT / "site" / "v3" / "next.html").read_text(encoding="utf-8")
    # Only a reply's first line, not one already being fetched ahead, and the rest as before.
    assert "if(first&&!_fishPend[k]&&typeof window.__gbStreamLine===" in page
    assert "fallback:function(){ if(mine()) gbWhole(); }}))" in page


def test_a_first_line_plays_its_frames_back_to_back() -> None:
    got = _run("play")
    assert got["took"] is True
    assert got["sent"]["body"] == {"text": "Hi.", "voice": "qwen3-ryan", "stream": 1}
    # A short first frame, so the first sound waits on as little as it can.
    assert got["durs"][0] == 120 and sum(got["durs"]) == 1000
    starts, durs = got["starts"], got["durs"]
    assert all(starts[i] + durs[i] == starts[i + 1] for i in range(len(starts) - 1))
    assert got["log"].index("started") < got["log"].index("done")
    assert got["line"] is True  # the page's Web Audio line is free again


@pytest.mark.parametrize("scenario", ["down", "silent", "empty"])
def test_a_line_with_no_sound_yet_goes_back_to_the_whole_clip(scenario: str) -> None:
    got = _run(scenario)
    assert got["log"][-1] == "fallback" and "started" not in got["log"]
    assert "done" not in got["log"]


def test_a_stop_silences_every_frame_and_ends_nothing() -> None:
    """fishStop's rule: a stopped line is silenced and its onDone is never called."""
    got = _run("stop")
    assert got["stopped"] == len(got["starts"]) and "done" not in got["log"]


@pytest.mark.parametrize("scenario", ["kokoro", "off"])
def test_kokoro_and_a_persona_without_the_switch_keep_the_whole_clip(scenario: str) -> None:
    got = _run(scenario)
    assert got["took"] is False and got["sent"] is None


def test_the_mouth_reads_the_line_from_its_start_as_it_grows() -> None:
    """growbot-face.js reads a streamed line's `when` and `env` (one level per 20 ms)."""
    got = _run("play")
    assert got["when"] == got["starts"][0]
    assert got["env"] == 50  # the whole second, one stand-in for the whole line
    face = (_GROWBOT / "patches" / "growbot-face.js").read_text(encoding="utf-8")
    assert "ln.src.env || envelope(ln.src.buffer)" in face


def test_a_context_that_never_ends_a_frame_still_ends_the_line() -> None:
    got = _run("watchdog")
    assert got["log"][-1] == "done" and got["tail"] is True


def test_a_stream_cut_after_the_first_sound_plays_out_what_came() -> None:
    got = _run("cut")
    assert "fallback" not in got["log"] and got["log"][-1] == "done"
    assert len(got["starts"]) == 2


def test_a_stale_line_is_silenced_and_still_ends() -> None:
    got = _run("stale")
    assert got["log"][-1] == "done" and got["tail"] is False


def test_an_iphone_waits_for_the_element_route_before_the_first_frame() -> None:
    got = _run("arm1")
    assert got["arm"] == 1
    assert got["log"][:4] == ["out", "el-play", "tick", "started"]


def test_a_frozen_context_keeps_the_whole_clip() -> None:
    got = _run("frz")
    assert got["took"] is False and got["sent"] is None


def test_an_end_that_comes_after_the_last_frame_ends_the_line_at_once() -> None:
    """A render near real time: its last frame has played when the stream says it is over,
    and the next sentence must not wait on the watchdog's slack."""
    got = _run("late")
    assert got["doneAt"] == got["endAt"]


@pytest.mark.parametrize("scenario", ["play", "late", "stop", "cut", "stale", "down"])
def test_an_aborted_stream_never_leaves_an_unhandled_rejection(scenario: str) -> None:
    assert "unhandled" not in _run(scenario)["log"]


def test_the_mouths_levels_cover_the_line_frame_for_frame() -> None:
    got = _run("late")
    assert got["envMs"] == got["starts"][-1] + got["durs"][-1] - got["when"]
