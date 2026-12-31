"""A reply's first line in a Qwen3 voice played as the box renders it (growbot-box.js
`__gbStreamLine`). The player runs in node against a fake Web Audio context and a fake stream
(growbot_stream_line_harness.js): it schedules the frames back to back, hands the line back to
the page's whole-clip path when nothing has played, and a stop silences every frame."""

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


@pytest.mark.parametrize("scenario", ["down", "silent"])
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
