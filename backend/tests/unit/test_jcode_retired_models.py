"""Code mode on a box whose `.env` and stored picks predate the Dec 2026 catalog cut.

`update-inner.sh` only appends JCODE_MODEL when it is missing, so a box that enabled code mode
earlier keeps naming the retired coder, and so may the owner's stored Settings pick. Runs
against the REAL catalog (no `legacy_models`), where those names no longer exist."""

from __future__ import annotations

from types import SimpleNamespace
from typing import cast

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from jbrain.api import external_llm, jcode, jcode_llm
from jbrain.llm import engine, local_catalog
from jbrain.llm.router import JCODE_EXECUTOR_TASK

_AUTH = {"Authorization": "Bearer sk-test"}
_RETIRED = "qwen3-coder-next"
# The shipped default and another live Gufo coder.
_DEFAULT = local_catalog.GUFO_QWEN4_ID
_OTHER = local_catalog.GUFO_QWEN4_Q8_ID


class _Store:
    def __init__(self, model: str = "", planner: str = "") -> None:
        self._model, self._planner = model, planner

    async def jcode_model(self, _ctx: object) -> str:
        return self._model

    async def jcode_planner_model(self, _ctx: object) -> str:
        return self._planner


def _request(store: _Store, *, model: str, planner: str) -> Request:
    state = SimpleNamespace(
        settings=SimpleNamespace(jcode_model=model, jcode_planner_model=planner),
        settings_store=store,
    )
    return cast("Request", SimpleNamespace(app=SimpleNamespace(state=state)))


def test_the_retired_coder_is_in_the_retired_list() -> None:
    # The premise of this module: if the coder came back, these tests would prove nothing.
    assert _RETIRED in local_catalog.RETIRED_IDS
    assert local_catalog.get(_RETIRED) is None


async def test_a_retired_stored_pick_falls_through_to_the_configured_model() -> None:
    req = _request(_Store(model=_RETIRED), model=_OTHER, planner="")
    assert await jcode._resolve_model(req, "o") == _OTHER


async def test_a_retired_pick_and_env_fall_back_to_the_shipped_default() -> None:
    req = _request(_Store(model=_RETIRED), model="gpt-oss-120b", planner="")
    assert await jcode._resolve_model(req, "o") == _DEFAULT


async def test_a_live_stored_pick_still_wins() -> None:
    req = _request(_Store(model=_OTHER), model=_DEFAULT, planner="")
    assert await jcode._resolve_model(req, "o") == _OTHER


async def test_a_retired_planner_means_the_executor_plans() -> None:
    req = _request(_Store(planner=_RETIRED), model=_DEFAULT, planner="gpt-oss-120b")
    assert await jcode._resolve_planner_model(req, "o") == ""


async def test_a_retired_stored_planner_falls_through_to_the_configured_one() -> None:
    req = _request(_Store(planner=_RETIRED), model=_DEFAULT, planner=_OTHER)
    assert await jcode._resolve_planner_model(req, "o") == _OTHER


def _proxy(engine_name: str, monkeypatch: pytest.MonkeyPatch, sent: dict) -> FastAPI:
    app = FastAPI()
    app.include_router(jcode_llm.router, prefix="/api")
    app.state.settings = SimpleNamespace(
        jcode_gateway_token="sk-test",
        local_llm_enabled=True,
        local_models=[_DEFAULT, _OTHER],
        local_llm_url="http://gw:8080/v1",
        jcode_model=_RETIRED,
    )
    app.state.residency = None

    async def _load() -> str:
        return engine_name

    app.state.active_engine = engine.ActiveEngine(_load, ttl_s=0.0)

    class _Stream:
        def __init__(self, payload: dict) -> None:
            sent["payload"] = payload

        async def __aenter__(self) -> _Stream:
            return self

        async def __aexit__(self, *a: object) -> None:
            return None

        async def aiter_raw(self):  # noqa: ANN202
            yield b"ok"

    class _Client:
        def __init__(self, *a: object, **k: object) -> None:
            pass

        def stream(self, method: str, path: str, *, json: dict, **_k: object):  # noqa: ANN202
            return _Stream(json)

        async def aclose(self) -> None:
            return None

    monkeypatch.setattr(jcode_llm.httpx, "AsyncClient", _Client)
    return app


def test_a_session_still_naming_the_retired_coder_is_served_not_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: dict = {}
    body = {"model": _RETIRED, "messages": [{"role": "user", "content": "hi"}]}
    r = TestClient(_proxy(engine.GUFO, monkeypatch, sent)).post(
        "/api/jcode/llm/v1/chat/completions", json=body, headers=_AUTH
    )
    assert r.status_code == 200, r.text
    # Every local call goes to the one model Gufo serves.
    assert local_catalog.engine_of(sent["payload"]["model"]) == engine.GUFO


def test_the_external_endpoint_pins_the_shipped_coder_not_a_retired_one() -> None:
    # A retired JCODE_MODEL would 503 every external call ("coder not loaded") forever.
    assert external_llm._coder(SimpleNamespace(jcode_model=_RETIRED)) == _DEFAULT
    assert external_llm._coder(SimpleNamespace(jcode_model=_OTHER)) == _OTHER


async def test_a_retired_executor_pick_does_not_make_the_executor_read_as_the_planner() -> None:
    # The session's executor fell back to the 4B, which is also the planner pick: one model,
    # so every request is the executor's, not the planner's level.
    state = SimpleNamespace(
        settings=SimpleNamespace(jcode_model=_RETIRED, jcode_planner_model=""),
        settings_store=_Store(model=_RETIRED, planner=_DEFAULT),
    )
    req = cast("Request", SimpleNamespace(app=SimpleNamespace(state=state)))
    assert await jcode_llm._role_task(req, _DEFAULT) == JCODE_EXECUTOR_TASK


async def test_the_old_shipped_default_falls_through_to_gufo_s_qwen4() -> None:
    # qwen3.5-4b was the shipped default until the Gufo-only cut (owner, 2026-12-21), so a box's
    # `.env` and stored picks may still name it.
    req = _request(_Store(model="qwen3.5-4b"), model="qwen3.5-4b", planner="qwen3.5-4b")
    assert await jcode._resolve_model(req, "o") == _DEFAULT
    assert await jcode._resolve_planner_model(req, "o") == ""
