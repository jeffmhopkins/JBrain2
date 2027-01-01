"""The debug console's puppet drawing (api/debug_puppets.py): one drawing on a chosen model,
unsaved, polled, sharing the screen's one-at-a-time hold. The model is faked (rule 5); the
route's auth is the debug console's own, pinned in its tests."""

from __future__ import annotations

import asyncio
import base64
import io
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from PIL import Image

from jbrain.api import debug_puppets
from jbrain.llm import local_catalog
from jbrain.video import narration as speech
from jbrain.video import puppet_gen, puppet_picture, puppets
from tests.unit.test_puppet_gen import _answer, _Router

PRINCIPAL: Any = SimpleNamespace(id="x", label="l", kind="capability_token")


@pytest.fixture(autouse=True)
def _free_hold():
    puppet_gen.release()
    yield
    puppet_gen.release()


def _request(router: Any) -> Any:
    return SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(llm_router=router)), state=SimpleNamespace()
    )


async def _finished(probe_id: str) -> dict[str, Any]:
    for _ in range(200):
        out = await debug_puppets.draw_status(probe_id, PRINCIPAL)
        if out["status"] != "drawing":
            return out
        await asyncio.sleep(0.01)
    raise AssertionError("the drawing never finished")


async def test_draws_one_on_the_chosen_model_and_saves_nothing() -> None:
    router = _Router(_answer())
    model = local_catalog.CATALOG[0]
    body = debug_puppets.DrawProbeBody(words="a kettle captain", model=model.id, seed=5)
    started = await debug_puppets.start_draw(body, _request(router), PRINCIPAL)
    assert started["status"] == "drawing" and started["model"] == model.id
    out = await _finished(started["id"])
    assert out["status"] == "done" and out["name"] == "Captain Kettle"
    assert out["rig_bytes"] > 0 and '-mouth"' in out["svg"] and out["seconds"] >= 0
    assert router.calls[0]["spec_override"] == model.spec
    assert not puppet_gen.drawing()


async def test_a_failed_drawing_says_why_and_lets_the_hold_go() -> None:
    router = _Router("not json at all")
    body = debug_puppets.DrawProbeBody(words="a kettle captain")
    started = await debug_puppets.start_draw(body, _request(router), PRINCIPAL)
    out = await _finished(started["id"])
    assert out["status"] == "failed" and "failed twice" in out["error"]
    assert not puppet_gen.drawing()


async def test_refuses_an_unknown_model_a_busy_hold_and_a_gone_probe() -> None:
    req = _request(_Router(_answer()))
    with pytest.raises(HTTPException) as unknown:
        await debug_puppets.start_draw(
            debug_puppets.DrawProbeBody(words="x", model="no-such-model"), req, PRINCIPAL
        )
    assert unknown.value.status_code == 422
    assert puppet_gen.claim()
    with pytest.raises(HTTPException) as busy:
        await debug_puppets.start_draw(debug_puppets.DrawProbeBody(words="x"), req, PRINCIPAL)
    assert busy.value.status_code == 409
    puppet_gen.release()
    with pytest.raises(HTTPException) as gone:
        await debug_puppets.draw_status("nope", PRINCIPAL)
    assert gone.value.status_code == 404
    no_router: Any = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace()), state=SimpleNamespace()
    )
    with pytest.raises(HTTPException) as none:
        await debug_puppets.start_draw(debug_puppets.DrawProbeBody(words="x"), no_router, PRINCIPAL)
    assert none.value.status_code == 409


class _Seeing:
    """The vision model, answering one verdict and keeping what it was shown."""

    def __init__(self, answer: str) -> None:
        self.answer = answer
        self.calls: list[dict[str, Any]] = []

    async def complete(self, task: str, **kw: Any) -> Any:
        self.calls.append({"task": task, **kw})
        return SimpleNamespace(text=self.answer)


def _b64(color: str, side: int = 64, mode: str = "RGB", fmt: str = "PNG") -> str:
    out = io.BytesIO()
    Image.new(mode, (side, side), color if mode == "RGB" else 1).save(out, format=fmt)
    return base64.b64encode(out.getvalue()).decode()


async def _checked(check_id: str) -> dict[str, Any]:
    for _ in range(200):
        out = await debug_puppets.mouth_check_status(check_id, PRINCIPAL)
        if out["status"] != "checking":
            return out
        await asyncio.sleep(0.01)
    raise AssertionError("the check never finished")


async def test_a_mouth_check_with_a_reference_shows_it_last_and_says_so() -> None:
    seeing = _Seeing('{"same": false, "changed": "the lips are shut"}')
    body = debug_puppets.MouthCheckBody(
        face=_b64("red"),
        other=_b64("blue"),
        shape="ah",
        teeth=_b64("white"),
        reference=_b64("gray"),
    )
    started = await debug_puppets.start_mouth_check(body, _request(seeing), PRINCIPAL)
    out = await _checked(started["id"])
    assert out["status"] == "done" and out["same"] is False
    assert out["changed"] == "the lips are shut" and "same" in out["text"]
    call = seeing.calls[0]
    assert len(call["images"]) == 4 and call["local_only"] is True
    assert puppet_picture.REFERENCE_CHECK in call["user_text"]
    assert puppet_picture.TEETH_CHECK in call["user_text"]


async def test_a_mouth_check_without_a_reference_is_the_shipped_check() -> None:
    seeing = _Seeing('{"same": true}')
    body = debug_puppets.MouthCheckBody(face=_b64("red"), other=_b64("blue"), shape="oo")
    out = await _checked(
        (await debug_puppets.start_mouth_check(body, _request(seeing), PRINCIPAL))["id"]
    )
    assert out["same"] is True and out["changed"] is None
    call = seeing.calls[0]
    assert len(call["images"]) == 2
    assert call["user_text"] == puppet_picture.MOUTH_CHECK.format(
        want=puppet_picture.LOOKS["oo"], teeth=""
    )
    # Another wording is sent as it is.
    body = debug_puppets.MouthCheckBody(face=_b64("red"), other=_b64("blue"), ask="Same?")
    await _checked((await debug_puppets.start_mouth_check(body, _request(seeing), PRINCIPAL))["id"])
    assert seeing.calls[1]["user_text"] == "Same?"


async def test_a_mouth_check_refuses_what_it_cannot_check() -> None:
    seeing = _Seeing("{}")
    bad = [
        ({"look": "watercolor"}, 422),
        ({"look": "felt", "shape": "oo"}, 422),
        ({"other": "not base64!"}, 400),
        ({"other": base64.b64encode(b"not a picture").decode()}, 400),
        ({"other": _b64("blue", side=2049, mode="1")}, 400),
        ({"other": _b64("blue", fmt="BMP")}, 400),
        ({"shape": None, "reference": _b64("gray")}, 422),
    ]
    for over, status in bad:
        fields: dict[str, Any] = {"face": _b64("red"), "other": _b64("blue"), "shape": "ah"}
        body = debug_puppets.MouthCheckBody(**{**fields, **over})
        with pytest.raises(HTTPException) as err:
            await debug_puppets.start_mouth_check(body, _request(seeing), PRINCIPAL)
        assert err.value.status_code == status
    with pytest.raises(HTTPException) as err:
        await debug_puppets.mouth_check_status("nope", PRINCIPAL)
    assert err.value.status_code == 404
    no_router: Any = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace()), state=SimpleNamespace()
    )
    body = debug_puppets.MouthCheckBody(face=_b64("red"), other=_b64("blue"))
    with pytest.raises(HTTPException) as err:
        await debug_puppets.start_mouth_check(body, no_router, PRINCIPAL)
    assert err.value.status_code == 409


async def test_a_mouth_check_that_dies_says_why() -> None:
    class _Broken:
        async def complete(self, task: str, **kw: Any) -> Any:
            raise RuntimeError("the model fell over")

    body = debug_puppets.MouthCheckBody(face=_b64("red"), other=_b64("blue"), shape="ah")
    out = await _checked(
        (await debug_puppets.start_mouth_check(body, _request(_Broken()), PRINCIPAL))["id"]
    )
    assert out["status"] == "failed" and "fell over" in out["error"]


async def test_one_mouth_check_at_a_time_and_none_while_a_puppet_is_painted() -> None:
    held = asyncio.Event()

    class _Slow:
        async def complete(self, task: str, **kw: Any) -> Any:
            await held.wait()
            return SimpleNamespace(text='{"same": true}')

    body = debug_puppets.MouthCheckBody(face=_b64("red"), other=_b64("blue"), shape="ah")
    first = await debug_puppets.start_mouth_check(body, _request(_Slow()), PRINCIPAL)
    with pytest.raises(HTTPException) as err:
        await debug_puppets.start_mouth_check(body, _request(_Slow()), PRINCIPAL)
    assert err.value.status_code == 409
    held.set()
    assert (await _checked(first["id"]))["same"] is True
    assert puppet_gen.claim()
    with pytest.raises(HTTPException) as err:
        await debug_puppets.start_mouth_check(body, _request(_Slow()), PRINCIPAL)
    assert err.value.status_code == 409


def _wav(seconds: float = 0.5) -> bytes:
    import wave

    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x10\x00" * int(16000 * seconds))
    return out.getvalue()


async def test_a_puppet_s_line_is_read_for_its_mouth_never_its_audio(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def owner(request: Any) -> Any:
        return SimpleNamespace(principal_id="o"), SimpleNamespace()

    heard: list[str] = []

    def speaker(ctx: Any, store: Any, clones: Any, tts_url: str) -> Any:
        async def say(puppet: Any, words: str) -> Any:
            if words == "fail":
                raise speech.NarrationError("That voice is gone")
            heard.append(words)
            cues = [
                {"start": 0.0, "end": 0.2, "value": "X"},
                {"start": 0.2, "end": 0.4, "value": "C"},
                {"start": 0.4, "end": 0.5, "value": "X"},
            ]
            return _wav(), 0.5, cues, None

        return say

    monkeypatch.setattr(debug_puppets, "_owner_store", owner)
    monkeypatch.setattr(debug_puppets, "speaker_for", speaker)
    request: Any = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(session_maker=None)), state=SimpleNamespace()
    )
    settings: Any = SimpleNamespace(brain_tts_url="http://tts")
    body = debug_puppets.SayProbeBody(text="  hello   there ")
    out = await debug_puppets.say_probe("tom", body, request, settings, PRINCIPAL)  # type: ignore[arg-type]
    assert heard == ["hello there"] and out["shapes"] == {"X": 2, "C": 1}
    assert out["duration_s"] == 0.5 and out["levels"] is not None
    # Every field named: one that carried the audio would fail here.
    assert set(out) == {
        "voice",
        "duration_s",
        "cues",
        "gestures",
        "shapes",
        "painted_mouths",
        "levels",
    }
    assert out["painted_mouths"] == []
    painted = replace(
        puppets.builtins()["tom"],
        rig='<svg><image id="mouth-oh" href="#"/><image id="mouth-mm" href="#"/></svg>',
    )

    async def found(repo: Any, ctx: Any, puppet_id: str) -> Any:
        return painted

    monkeypatch.setattr(debug_puppets, "find", found)
    got = await debug_puppets.say_probe("x", body, request, settings, PRINCIPAL)
    assert got["painted_mouths"] == ["mm", "oh"]
    assert request.state.debug_detail == f"puppet say x in {painted.voice}"
    with pytest.raises(HTTPException) as failed:
        await debug_puppets.say_probe(
            "x", debug_puppets.SayProbeBody(text="fail"), request, settings, PRINCIPAL
        )
    assert failed.value.status_code == 502
    with pytest.raises(HTTPException) as blank:
        await debug_puppets.say_probe(
            "x", debug_puppets.SayProbeBody(text="   "), request, settings, PRINCIPAL
        )
    assert blank.value.status_code == 422
    # Gesture tags alone have nothing to say either, and nothing is spoken for them.
    with pytest.raises(HTTPException) as tags_only:
        await debug_puppets.say_probe(
            "x", debug_puppets.SayProbeBody(text="[wave] [shrug]"), request, settings, PRINCIPAL
        )
    assert tags_only.value.status_code == 422 and "[wave]" not in " ".join(heard)
    monkeypatch.undo()
    monkeypatch.setattr(debug_puppets, "_owner_store", owner)
    monkeypatch.setattr(debug_puppets, "speaker_for", speaker)
    with pytest.raises(HTTPException) as gone:
        await debug_puppets.say_probe("nobody", body, request, settings, PRINCIPAL)  # type: ignore[arg-type]
    assert gone.value.status_code == 404
    with pytest.raises(HTTPException) as mute:
        await debug_puppets.say_probe(
            "tom",
            body,
            request,
            SimpleNamespace(brain_tts_url=""),  # type: ignore[arg-type]
            PRINCIPAL,
        )
    assert mute.value.status_code == 503
