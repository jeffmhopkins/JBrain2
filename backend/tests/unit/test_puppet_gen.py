"""Drawing a puppet from words (`video/puppet_gen.py`) and the checks on what a model sends
back (`puppets.checked_fields`). The model is faked (rule 5)."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from jbrain.video import puppet_gen as gen
from jbrain.video import puppets as pp
from tests.unit.test_video_puppets import RIG


def _answer(**over: Any) -> str:
    base: dict[str, Any] = {
        "name": "Captain Kettle",
        "svg": RIG,
        "mouth": {"style": "beak", "line": "#112233", "fill": "#445566", "tongue": "#778899"},
        "voice": "kokoro-bm_george",
        "speed": 1.1,
        "motion": {"bob": 0.3, "blink": 0.6, "brow": 0.2},
    }
    return json.dumps(base | over)


class _Router:
    def __init__(self, *replies: str) -> None:
        self.replies = list(replies)
        self.calls: list[dict[str, Any]] = []

    async def complete(self, task: str, **kw: Any) -> Any:
        self.calls.append({"task": task, **kw})
        return SimpleNamespace(
            text=self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        )


async def test_a_drawing_comes_back_checked_with_the_prompt_it_was_asked_with() -> None:
    router = _Router(_answer())
    got = await gen.draw(router, "  a  kettle  captain ", seed=5, model="local:qwen")  # type: ignore[arg-type]
    assert got.name == "Captain Kettle" and got.seed == 5 and got.voice == "kokoro-bm_george"
    assert got.mouth["style"] == "beak" and got.speed == 1.1 and got.motion["bob"] == 0.3
    assert got.rig == pp.sanitize_rig(RIG)
    call = router.calls[0]
    assert call["task"] == gen.TASK and call["spec_override"] == "local:qwen"
    assert call["user_text"] == "a kettle captain"
    # The contract, both examples and the roster all reach the model.
    for part in ("rig contract", 'id="mouth"', "kokoro-bm_lewis", "Tinker Tom", "Scout"):
        assert part in call["system"]
    assert call["json_schema"]["required"] == ["name", "svg", "mouth", "voice", "speed", "motion"]


async def test_a_refused_drawing_is_asked_for_again_with_the_fence_sentence() -> None:
    bad = _answer(svg=RIG.replace('id="mouth"', 'id="lips"'))
    router = _Router(bad, _answer())
    got = await gen.draw(router, "a robot")  # type: ignore[arg-type]
    assert got.name == "Captain Kettle" and 1 <= got.seed < 2_000_000_000
    assert "missing the part mouth" in router.calls[1]["user_text"]
    with pytest.raises(gen.DrawError, match="failed twice. The last time: The answer was not"):
        await gen.draw(_Router("not json"), "a robot")  # type: ignore[arg-type]
    with pytest.raises(gen.DrawError, match="no svg"):
        await gen.draw(_Router(json.dumps({"svg": 3})), "a robot")  # type: ignore[arg-type]
    with pytest.raises(gen.DrawError, match="Say what"):
        await gen.draw(_Router(_answer()), "   ")  # type: ignore[arg-type]


async def test_refining_sends_the_puppet_to_start_from() -> None:
    router = _Router(_answer())
    tom = pp.builtins()["tom"]
    await gen.draw(router, "same, but green", base=tom)  # type: ignore[arg-type]
    sent = json.loads(router.calls[0]["user_text"])
    assert sent == {
        "start_from": {"name": "Tinker Tom", "svg": tom.rig},
        "change": "same, but green",
    }


def test_untrusted_fields_are_pulled_into_range() -> None:
    got = pp.checked_fields(
        {
            "name": "  A   very " + "long " * 20,
            "mouth": {"style": "laser", "line": "red;x", "fill": "#abc", "tongue": 3},
            "motion": {"bob": 9, "blink": -1, "brow": "x"},
            "voice": "am_puck",
            "speed": 4,
        }
    )
    assert got["name"].startswith("A very long") and len(got["name"]) <= pp.NAME_MAX
    assert got["mouth"] == {
        "style": "lips",
        "line": "#3e2718",
        "fill": "#abc",
        "tongue": "#c9605a",
    }
    assert got["motion"] == {"bob": 1.0, "blink": 0.0, "brow": 0.5}
    assert got["voice"] == "kokoro-am_puck" and got["speed"] == pp.SPEED_RANGE[1]
    blank = pp.checked_fields({"mouth": "x", "motion": None, "voice": "kokoro-nope", "speed": True})
    assert blank["name"] == "New puppet" and blank["voice"] == "kokoro-am_michael"
    assert blank["speed"] == 1.0 and blank["mouth"]["style"] == "lips"


def test_the_voice_roster_is_the_speech_services_own() -> None:
    src = (Path(__file__).parents[3] / "deploy/tts-stt/tts_server.py").read_text()
    roster = re.search(r"CURATED_KOKORO_VOICES: tuple\[str, \.\.\.\] = \((.*?)\n\)", src, re.S)
    assert roster is not None, "the curated voice roster moved; re-pin this test"
    names = re.findall(r'"([a-z]{2}_[a-z]+)"', roster.group(1))
    assert tuple(f"kokoro-{n}" for n in names) == pp.VOICES
    assert all(p.voice in pp.VOICES for p in pp.builtins().values())


async def test_one_drawing_runs_at_a_time() -> None:
    gate = asyncio.Event()

    class _Slow(_Router):
        async def complete(self, task: str, **kw: Any) -> Any:
            await gate.wait()
            return await super().complete(task, **kw)

    first = asyncio.create_task(gen.draw(_Slow(_answer()), "a kettle"))  # type: ignore[arg-type]
    try:
        await asyncio.sleep(0)
        assert gen.drawing() and not gen.claim()
        with pytest.raises(gen.DrawBusy, match="already being drawn"):
            await gen.draw(_Router(_answer()), "a teapot")  # type: ignore[arg-type]
    finally:
        gate.set()
        assert (await first).name == "Captain Kettle"
    assert not gen.drawing()
    # A caller that claimed first hands the hold over, and it goes even when the words fail.
    assert gen.claim()
    with pytest.raises(gen.DrawError, match="Say what"):
        await gen.draw(_Router(_answer()), " ", claimed=True)  # type: ignore[arg-type]
    assert not gen.drawing()


@pytest.fixture(autouse=True)
def _no_drawing_held() -> Any:
    """A failed test must not leave the one drawing's hold taken for the next."""
    yield
    gen.release()
