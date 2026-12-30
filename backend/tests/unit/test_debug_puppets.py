"""The debug console's puppet drawing (api/debug_puppets.py): one drawing on a chosen model,
unsaved, polled, sharing the screen's one-at-a-time hold. The model is faked (rule 5); the
route's auth is the debug console's own, pinned in its tests."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from jbrain.api import debug_puppets
from jbrain.llm import local_catalog
from jbrain.video import puppet_gen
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
