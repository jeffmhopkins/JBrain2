"""The GrowBot creature's model lane (api/growbot_llm.py): `growbot.token` auth, the installed
models with their vision flag, and the residency-admitted, role-capped forward to the gateway.
A bare app with a fake residency and a faked gateway client: no network, no model.
"""

from __future__ import annotations

import base64
import copy
import io
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI, Request, Response
from fastapi.testclient import TestClient
from PIL import Image

from jbrain.api import growbot_llm
from jbrain.llm import engine, gpu_guard, gufo_cache, local_catalog, openai_slot_fit, prefill
from jbrain.llm.residency import ResidencyError
from jbrain.llm.slot_roles import GROWBOT_ROLE
from jbrain.storage import FsInternalSecrets

_MODELS = "/internal/growbot/llm/v1/models"
_COMPLETIONS = "/internal/growbot/llm/v1/chat/completions"
_VL = local_catalog.GUFO_QWEN4_ID
_FLASH = local_catalog.GUFO_FLASH_NEXT_ID
_IMAGE = {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AAAA"}}


class _Residency:
    def __init__(self, admit: str | None = None, error: Exception | None = None) -> None:
        self.calls: list[str] = []
        self._admit = admit
        self._error = error

    async def ensure_room(self, served: str) -> str | None:
        self.calls.append(served)
        if self._error is not None:
            raise self._error
        return self._admit or served


class _Gateway:
    """Records what the proxy sent; answers with `chunks`, or fails with `error`."""

    def __init__(
        self,
        chunks: tuple[bytes, ...] = (b"ok",),
        error: Exception | None = None,
        status: int = 200,
    ):
        self.status = status
        self.sent: list[dict[str, Any]] = []
        self.base_url = ""
        self.closed = 0
        self._chunks = chunks
        self._error = error

    def __call__(self, *_a: object, **kw: object) -> _Gateway:
        self.base_url = str(kw.get("base_url"))
        return self

    def stream(self, method: str, path: str, *, json: dict[str, Any]) -> Any:
        gateway = self

        class _Stream:
            status_code = gateway.status

            async def __aenter__(self) -> _Stream:
                if gateway._error is not None:
                    raise gateway._error
                gateway.sent.append({"method": method, "path": path, "json": json})
                return self

            async def __aexit__(self, *_a: object) -> None:
                return None

            async def aiter_raw(self) -> Any:
                for chunk in gateway._chunks:
                    yield chunk

            async def aread(self) -> bytes:
                return b"".join(gateway._chunks)

        return _Stream()

    async def aclose(self) -> None:
        self.closed += 1


def _app(
    tmp_path: Path,
    *,
    models: tuple[str, ...] = (_VL,),
    enabled: bool = True,
    gateway_url: str = "http://gw:8080/v1",
    residency: object | None = None,
    gateway: _Gateway | None = None,
    active: str | None = None,
) -> tuple[FastAPI, dict[str, str], _Gateway]:
    app = FastAPI()
    app.include_router(growbot_llm.router, prefix="/internal")
    app.state.settings = SimpleNamespace(
        local_llm_enabled=enabled, local_models=list(models), local_llm_url=gateway_url
    )
    app.state.residency = residency
    # Gufo serves one model: the first one named here (conftest resets the pick).
    local_catalog.set_gufo_selection(models[0] if models else None)
    gw = gateway or _Gateway()
    app.state.growbot_llm_client_factory = gw
    secrets = FsInternalSecrets(tmp_path)
    secrets.ensure("growbot")
    app.state.growbot_secrets = secrets
    if active is not None:

        async def _load() -> str:
            return active

        app.state.active_engine = engine.ActiveEngine(_load, ttl_s=0.0)
    token = (secrets.read("growbot") or b"").decode()
    return app, {"Authorization": f"Bearer {token}"}, gw


@pytest.fixture(autouse=True)
def _fresh_ratio(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(prefill, "_ratio", {})


def _chat(model: str = _VL, content: object = "hi", **extra: object) -> dict[str, Any]:
    return {"model": model, "messages": [{"role": "user", "content": content}], **extra}


@pytest.mark.parametrize(
    "headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": "Token x"}]
)
def test_every_route_needs_the_growbot_token(tmp_path: Path, headers: dict[str, str]) -> None:
    res = _Residency()
    app, _, gw = _app(tmp_path, residency=res)
    client = TestClient(app)
    assert client.get(_MODELS, headers=headers).status_code == 401
    assert client.post(_COMPLETIONS, json=_chat(), headers=headers).status_code == 401
    assert res.calls == [] and gw.sent == []


def test_models_list_the_one_model_the_engine_serves(tmp_path: Path) -> None:
    app, auth, _ = _app(tmp_path, models=(_VL, _FLASH))
    data = TestClient(app).get(_MODELS, headers=auth).json()["data"]
    assert [(m["id"], m["vision"]) for m in data] == [(_VL, True)]
    assert data[0]["object"] == "model" and data[0]["label"]


def test_models_follow_the_serving_engine_and_hosting(tmp_path: Path) -> None:
    app, auth, _ = _app(tmp_path, models=(_FLASH,), active="gufo")
    data = TestClient(app).get(_MODELS, headers=auth).json()["data"]
    assert [(m["id"], m["vision"]) for m in data] == [(_FLASH, True)]
    (tmp_path / "off").mkdir()
    off, auth, _ = _app(tmp_path / "off", enabled=False)
    assert TestClient(off).get(_MODELS, headers=auth).json()["data"] == []


@pytest.mark.parametrize("stream", [False, True])
def test_a_turn_is_admitted_then_forwarded_verbatim(tmp_path: Path, stream: bool) -> None:
    res = _Residency()
    gw = _Gateway(chunks=(b"data: {}\n\n", b"data: [DONE]\n\n"))
    app, auth, _ = _app(tmp_path, residency=res, gateway=gw)
    r = TestClient(app).post(
        _COMPLETIONS, json=_chat(content=[_IMAGE], stream=stream), headers=auth
    )
    assert r.status_code == 200
    assert r.text == "data: {}\n\ndata: [DONE]\n\n"
    media = "text/event-stream" if stream else "application/json"
    assert r.headers["content-type"].startswith(media)
    assert res.calls == [_VL]
    assert gw.base_url == "http://gw:8080/v1"
    (sent,) = gw.sent
    assert (sent["method"], sent["path"]) == ("POST", "/chat/completions")
    assert sent["json"]["model"] == _VL
    assert sent["json"]["messages"][0]["content"] == [_IMAGE]
    assert sent["json"]["max_tokens"] == growbot_llm.DEFAULT_MAX_TOKENS
    assert gw.closed == 1


def test_a_catalog_id_names_its_served_model(tmp_path: Path) -> None:
    app, auth, gw = _app(tmp_path, residency=_Residency())
    assert TestClient(app).post(_COMPLETIONS, json=_chat(_VL), headers=auth).status_code == 200
    assert gw.sent[0]["json"]["model"] == _VL


def test_the_page_never_chooses_what_loads(tmp_path: Path) -> None:
    # Upstream's lanes name cloud models, other installed models, or nothing: every one runs
    # on the creature's model, so no turn can make the box swap.
    res = _Residency()
    app, auth, gw = _app(tmp_path, residency=res)
    client = TestClient(app)
    for name in ("google/gemini-2.5-flash", _FLASH, "gpt-oss-120b", "llama-3.3-70b", ""):
        assert client.post(_COMPLETIONS, json=_chat(name), headers=auth).status_code == 200
    assert res.calls == [_VL] * 5
    assert {s["json"]["model"] for s in gw.sent} == {_VL}


def test_no_installed_model_is_refused_before_admission(tmp_path: Path) -> None:
    res = _Residency()
    app, auth, gw = _app(tmp_path, residency=res, enabled=False)
    r = TestClient(app).post(_COMPLETIONS, json=_chat(), headers=auth)
    assert r.status_code == 400 and r.json()["error"]["code"] == "model_not_found"
    assert res.calls == [] and gw.sent == []


def test_only_chat_fields_reach_the_engine(tmp_path: Path) -> None:
    app, auth, gw = _app(tmp_path)
    extra = {
        "grammar": "root ::= x",
        "json_schema": {},
        "n_probs": 50,
        "logit_bias": {"1": 5},
        "cache_prompt": False,
        "samplers": ["x"],
        "tools": [],
        "response_format": {"type": "json_object"},
        "temperature": 0.4,
        "stop": ["\n"],
    }
    assert TestClient(app).post(_COMPLETIONS, json=_chat(**extra), headers=auth).status_code == 200
    sent = gw.sent[0]["json"]
    # The rest are the box's own: Gufo's cache hints and the template's thinking switch.
    assert set(sent) == {
        "model",
        "messages",
        "temperature",
        "stop",
        "max_tokens",
        "cache_ram",
        "cache_persist",
        "cache_persist_prefix",
        "chat_template_kwargs",
    }


@pytest.mark.parametrize("header", ["x-growbot-dream", "x-growbot-page-dream"])
def test_a_dream_is_held_to_a_json_object_and_a_turn_is_not(tmp_path: Path, header: str) -> None:
    """Owner, 2026-12-28: a dream came back with a list left open and was dropped whole. A
    dream, the page's or the sidecar's for later, is held to a JSON object by the engine; a
    turn, or a dream that only says it is one in its body, keeps the box's own fields."""
    app, auth, gw = _app(tmp_path)
    c = TestClient(app)
    body = _chat(response_format={"type": "text"})
    assert c.post(_COMPLETIONS, json=body, headers={**auth, header: "1"}).status_code == 200
    assert gw.sent[-1]["json"]["response_format"] == growbot_llm.DREAM_FORMAT
    for headers in (auth, {**auth, header: "yes"}):
        assert c.post(_COMPLETIONS, json=body, headers=headers).status_code == 200
        assert "response_format" not in gw.sent[-1]["json"]


def test_his_live_turns_keep_a_checkpoint_on_gufo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Owner, 2026-12-22: his conversation counts as one of the owner's chats. The lane says so
    itself: the page's body never does, and a replay of a logged turn never takes the room."""
    monkeypatch.setattr(gufo_cache, "_replied", {})
    gufo = local_catalog.GUFO_QWEN4_ID
    usage = b'data: {"choices":[],"timings":{"prompt_n":100,"cache_n":25000}}\n\n'
    app, auth, gw = _app(tmp_path, models=(gufo,), gateway=_Gateway(chunks=(usage,)), active="gufo")
    c = TestClient(app)
    who = {**auth, "x-growbot-persona": "11111111-1111-1111-1111-111111111111"}
    body = _chat(stream=True, cache_ram=False, cache_persist=True)
    ahead = {**body, "messages": [{"role": "user", "content": t} for t in ("state", ".")]}
    seal = {
        **body,
        "messages": [{"role": "assistant", "content": "hi"}, {"role": "user", "content": "."}],
    }
    warm = {**who, "x-growbot-warm": "1"}
    # An idle beat after any quiet stays behind the owner's chat.
    gufo_cache.owner_replied("a")
    c.post(_COMPLETIONS, json=body, headers=who)
    assert list(gufo_cache._replied)[-1] == "chat:a"
    # Waking him puts him first, so his greeting is kept.
    c.post(_COMPLETIONS, json=body, headers={**who, "x-growbot-woke": "1"})
    assert list(gufo_cache._replied)[0] == "chat:a" and gw.sent[-1]["json"]["cache_ram"] is True
    # A streamed turn says how far a long read has got, for the page's strip; a whole one can't.
    assert gw.sent[-1]["json"]["return_progress"] is True
    c.post(_COMPLETIONS, json=_chat(stream=False), headers=who)
    assert "return_progress" not in gw.sent[-1]["json"]
    # His own remark and the seal after it leave the owner's chat first.
    gufo_cache.owner_replied("a")
    for sent, headers in ((body, who), (seal, warm)):
        assert c.post(_COMPLETIONS, json=sent, headers=headers).status_code == 200
        assert list(gufo_cache._replied)[-1] == "chat:a"
    c.post(_COMPLETIONS, json=body, headers={**who, "x-growbot-dream": "1"})
    assert gw.sent[-1]["json"]["cache_ram"] is False
    # Somebody talking to him puts him first.
    c.post(_COMPLETIONS, json=ahead, headers=warm)
    assert list(gufo_cache._replied)[0] == "chat:a"
    gw.sent.clear()
    gufo_cache._replied.pop("chat:a")
    for sent, headers in ((ahead, warm), (body, who)):
        assert c.post(_COMPLETIONS, json=sent, headers=headers).status_code == 200
    assert [(s["json"]["cache_ram"], s["json"]["cache_persist"]) for s in gw.sent] == [
        (True, False),
        (True, False),
    ]
    assert list(gufo_cache._replied.values()) == [25_100]

    async def replay(request: Request) -> Response:
        return await growbot_llm.serve_turn(request, dict(body), replay=True)

    app.add_api_route("/replayed", replay, methods=["POST"], response_model=None)
    c.post("/replayed")
    assert gw.sent[-1]["json"]["cache_ram"] is False


@pytest.mark.parametrize(
    ("budget", "expected"),
    [
        ({"max_tokens": 10_000_000}, growbot_llm.DEFAULT_MAX_TOKENS),
        ({"max_completion_tokens": 10_000_000}, growbot_llm.DEFAULT_MAX_TOKENS),
        ({"max_tokens": 40, "max_completion_tokens": 900}, 40),
        ({"max_tokens": 0}, growbot_llm.DEFAULT_MAX_TOKENS),
        ({"max_tokens": True}, growbot_llm.DEFAULT_MAX_TOKENS),
        ({"max_tokens": "50"}, growbot_llm.DEFAULT_MAX_TOKENS),
    ],
)
def test_the_output_budget_is_capped_on_an_engine_with_no_pool(
    tmp_path: Path, budget: dict[str, object], expected: int
) -> None:
    app, auth, gw = _app(tmp_path)
    assert (
        TestClient(app)
        .post(_COMPLETIONS, json=_chat(_VL, "hi", **budget), headers=auth)
        .status_code
        == 200
    )
    sent = gw.sent[0]["json"]
    assert sent["max_tokens"] == expected and "max_completion_tokens" not in sent


def test_an_oversized_inline_image_is_refused(tmp_path: Path) -> None:
    res = _Residency()
    app, auth, gw = _app(tmp_path, residency=res)
    url = "data:image/jpeg;base64," + "A" * growbot_llm.MAX_IMAGE_CHARS
    body = _chat(content=[{"type": "image_url", "image_url": {"url": url}}])
    r = TestClient(app).post(_COMPLETIONS, json=body, headers=auth)
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_content"
    assert res.calls == [] and gw.sent == []


@pytest.mark.parametrize(
    "part",
    [
        # The engine would fetch these itself: SSRF from the box.
        {"type": "image_url", "image_url": {"url": "http://169.254.169.254/latest/meta-data"}},
        {"type": "image_url", "image_url": {"url": "https://example.com/cat.jpg"}},
        {"type": "image_url", "image_url": "http://router.lan/admin"},
        {"type": "image_url", "image_url": {"url": "file:///etc/passwd"}},
        {"type": "image_url", "image_url": {"url": "data:text/html;base64,AAAA"}},
        {"type": "image_url", "image_url": {"url": "data:image/png,not-base64"}},
        {"type": "image_url", "image_url": {"url": " data:image/png;base64,AAAA"}},
        {"type": "image_url", "image_url": {}},
        {"type": "image_url"},
        # Other part kinds may carry URLs too: only text and inline images pass.
        {"type": "video_url", "video_url": {"url": "http://x/v.mp4"}},
        {"type": "file", "file": {"url": "http://x/f"}},
        "http://x/bare-string-part",
    ],
)
def test_a_non_inline_image_or_unknown_part_is_refused(tmp_path: Path, part: object) -> None:
    res = _Residency()
    app, auth, gw = _app(tmp_path, residency=res)
    body = _chat(content=[{"type": "text", "text": "look"}, part])
    r = TestClient(app).post(_COMPLETIONS, json=body, headers=auth)
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_content"
    assert res.calls == [] and gw.sent == []


def test_an_inline_image_in_any_message_passes(tmp_path: Path) -> None:
    app, auth, gw = _app(tmp_path, residency=_Residency())
    png = {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}}
    body = {
        "model": _VL,
        "messages": [
            {"role": "system", "content": "you are a robot"},
            {"role": "user", "content": [png, _IMAGE, {"type": "text", "text": "who is this"}]},
        ],
    }
    assert TestClient(app).post(_COMPLETIONS, json=body, headers=auth).status_code == 200
    assert len(gw.sent) == 1


def test_a_remote_image_in_an_earlier_turn_is_refused_too(tmp_path: Path) -> None:
    app, auth, gw = _app(tmp_path, residency=_Residency())
    remote = {"type": "image_url", "image_url": {"url": "http://10.0.0.1/"}}
    body = {
        "model": _VL,
        "messages": [
            {"role": "user", "content": [remote]},
            {"role": "assistant", "content": "a cat"},
            {"role": "user", "content": [_IMAGE]},
        ],
    }
    assert TestClient(app).post(_COMPLETIONS, json=body, headers=auth).status_code == 400
    assert gw.sent == []


def test_an_image_for_a_blind_model_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Every Gufo model sees today; a blind one would still be refused before admission.
    monkeypatch.setattr(growbot_llm.local_catalog, "supports_vision", lambda _served: False)
    res = _Residency()
    app, auth, gw = _app(tmp_path, residency=res)
    body = _chat(_VL, content=[{"type": "text", "text": "what is this"}, _IMAGE])
    r = TestClient(app).post(_COMPLETIONS, json=body, headers=auth)
    assert r.status_code == 400 and r.json()["error"]["code"] == "vision_not_supported"
    assert res.calls == [] and gw.sent == []


def test_the_client_cannot_pick_a_slot(tmp_path: Path) -> None:
    app, auth, gw = _app(tmp_path, models=(_FLASH,))
    body = _chat(_FLASH, id_slot=0, slot_id=0, n_predict=-1, max_tokens=50)
    assert TestClient(app).post(_COMPLETIONS, json=body, headers=auth).status_code == 200
    sent = gw.sent[0]["json"]
    assert (
        "id_slot" not in sent
        and "slot_id" not in sent
        and "n_predict" not in sent
        and sent["max_tokens"] == 50
    )


def test_a_turn_too_long_for_the_slot_is_refused_before_admission(tmp_path: Path) -> None:
    res = _Residency()
    app, auth, gw = _app(tmp_path, models=(_FLASH,), residency=res)
    # A picture whose size cannot be read is charged flat (4096), so 40 of them overflow.
    body = _chat(_FLASH, content=[_IMAGE] * 40)
    r = TestClient(app).post(_COMPLETIONS, json=body, headers=auth)
    assert r.status_code == 400 and r.json()["error"]["code"] == "context_length_exceeded"
    assert res.calls == [] and gw.sent == []


def _error(r: httpx.Response, stream: bool) -> dict[str, Any]:
    if stream:
        frames = [f for f in r.text.split("\n\n") if f]
        assert frames[-1] == "data: [DONE]"
        return json.loads(frames[0].removeprefix("data: "))["error"]
    return r.json()["error"]


@pytest.mark.parametrize(
    "refusal", [ResidencyError("too big"), gpu_guard.GpuBudgetError("no device room")]
)
@pytest.mark.parametrize("stream", [False, True])
def test_a_residency_refusal_ends_the_turn_before_the_gateway(
    tmp_path: Path, refusal: Exception, stream: bool
) -> None:
    app, auth, gw = _app(tmp_path, residency=_Residency(error=refusal))
    r = TestClient(app).post(_COMPLETIONS, json=_chat(stream=stream), headers=auth)
    assert r.status_code == 200
    assert _error(r, stream)["code"] == "model_unavailable"
    assert gw.sent == []  # the gateway never loads an unadmitted model
    assert gw.closed == 1


def test_a_housekeeping_hiccup_still_serves(tmp_path: Path) -> None:
    app, auth, gw = _app(tmp_path, residency=_Residency(error=RuntimeError("blip")))
    assert TestClient(app).post(_COMPLETIONS, json=_chat(), headers=auth).text == "ok"
    assert len(gw.sent) == 1


def test_the_admitted_model_is_the_one_sent(tmp_path: Path) -> None:
    app, auth, gw = _app(tmp_path, models=(_FLASH, _VL), residency=_Residency(_FLASH))
    assert TestClient(app).post(_COMPLETIONS, json=_chat(), headers=auth).status_code == 200
    sent = gw.sent[0]["json"]
    assert sent["model"] == _FLASH and "id_slot" not in sent


@pytest.mark.parametrize("stream", [False, True])
def test_an_unreachable_gateway_is_an_openai_error(tmp_path: Path, stream: bool) -> None:
    gw = _Gateway(error=httpx.ConnectError("refused"))
    app, auth, _ = _app(tmp_path, gateway=gw)
    r = TestClient(app).post(_COMPLETIONS, json=_chat(stream=stream), headers=auth)
    assert _error(r, stream)["code"] == "gateway_unavailable"
    assert gw.closed == 1


def test_bad_bodies_and_no_engine(tmp_path: Path) -> None:
    app, auth, _ = _app(tmp_path)
    client = TestClient(app)
    assert client.post(_COMPLETIONS, content=b"{nope", headers=auth).status_code == 400
    assert client.post(_COMPLETIONS, json=[1], headers=auth).status_code == 400
    assert client.post(_COMPLETIONS, json={"model": _VL}, headers=auth).status_code == 400
    (tmp_path / "x").mkdir()
    bare, auth, _ = _app(tmp_path / "x", gateway_url="")
    assert TestClient(bare).post(_COMPLETIONS, json=_chat(), headers=auth).status_code == 503


@pytest.mark.parametrize(
    ("model", "extra", "expected"),
    [
        # A hybrid reasoner: thinking off unless the app asks, and OpenRouter's object dropped.
        (_FLASH, {}, {"chat_template_kwargs": {"enable_thinking": False}}),
        (
            _FLASH,
            {"reasoning": {"effort": "high"}},
            {"chat_template_kwargs": {"enable_thinking": True, "reasoning_effort": "xhigh"}},
        ),
    ],
)
def test_the_box_sets_the_reasoning_level(
    tmp_path: Path, model: str, extra: dict[str, Any], expected: dict[str, Any]
) -> None:
    installed = local_catalog.get_by_served(model)
    assert installed is not None
    app, auth, gw = _app(tmp_path, models=(installed.id,))
    assert (
        TestClient(app).post(_COMPLETIONS, json=_chat(model, **extra), headers=auth).status_code
        == 200
    )
    sent = gw.sent[0]["json"]
    got = {
        k: sent[k] for k in ("reasoning_effort", "reasoning", "chat_template_kwargs") if k in sent
    }
    assert got == expected


class _Lock:
    def __init__(self) -> None:
        self.entered = 0

    async def __aenter__(self) -> None:
        self.entered += 1

    async def __aexit__(self, *_a: object) -> None:
        return None


def test_a_pooled_turn_keeps_its_own_lock(tmp_path: Path) -> None:
    app, auth, _ = _app(tmp_path, models=(_FLASH,))
    swap, own = _Lock(), _Lock()
    app.state.jcode_llm_swap_lock = swap
    app.state.growbot_llm_lock = own
    assert TestClient(app).post(_COMPLETIONS, json=_chat(), headers=auth).status_code == 200
    # The engine serves one model, so nothing swaps and the box-wide lock is never taken.
    assert (swap.entered, own.entered) == (0, 1)


def test_the_level_is_judged_on_the_admitted_model(tmp_path: Path) -> None:
    # Admission switched the engine to another model: its own template decides the level.
    app, auth, gw = _app(tmp_path, models=(_VL, _FLASH), residency=_Residency(_FLASH))
    assert TestClient(app).post(_COMPLETIONS, json=_chat(), headers=auth).status_code == 200
    sent = gw.sent[0]["json"]
    assert sent["model"] == _FLASH
    assert sent["chat_template_kwargs"] == {"enable_thinking": False}


@pytest.mark.parametrize("stream", [False, True])
def test_a_gateway_error_status_is_an_openai_error(tmp_path: Path, stream: bool) -> None:
    gw = _Gateway(chunks=(b"<html>boom</html>",), status=500)
    app, auth, _ = _app(tmp_path, gateway=gw)
    r = TestClient(app).post(_COMPLETIONS, json=_chat(stream=stream), headers=auth)
    assert r.status_code == 200
    assert "boom" not in r.text
    assert _error(r, stream)["code"] == "gateway_error"


def test_the_creatures_frames_ask_for_their_own_small_floor(tmp_path: Path) -> None:
    app, auth, gw = _app(tmp_path, residency=_Residency())
    client = TestClient(app)
    sent = _chat(content=[_IMAGE], image_min_tokens=4096)
    assert client.post(_COMPLETIONS, json=sent, headers=auth).status_code == 200
    assert gw.sent[-1]["json"]["image_min_tokens"] == growbot_llm.CREATURE_IMAGE_MIN_TOKENS
    # A text-only turn names no floor, and the page can never pick one.
    assert (
        client.post(_COMPLETIONS, json=_chat(image_min_tokens=9), headers=auth).status_code == 200
    )
    assert "image_min_tokens" not in gw.sent[-1]["json"]


def _jpeg(w: int, h: int) -> dict[str, Any]:
    out = io.BytesIO()
    Image.new("RGB", (w, h), (90, 120, 150)).save(out, "JPEG", quality=70)
    url = "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode()
    return {"type": "image_url", "image_url": {"url": url}}


def test_a_days_small_looks_fit_the_creatures_slot(tmp_path: Path) -> None:
    """growbot-looks.js: a full pile of small looks rides every turn. At the creature's floor
    each costs ~270 tokens, not the flat 4096 that would refuse the turn. Sixty of them and a
    frame stay well inside the slot, with room for the prompt and the talk."""
    res = _Residency()
    app, auth, gw = _app(tmp_path, models=(_FLASH,), residency=res)
    looks = [{"role": "user", "content": [_jpeg(120, 160)] * 60}]
    body = {"model": _FLASH, "messages": [*looks, {"role": "user", "content": [_jpeg(240, 320)]}]}
    assert TestClient(app).post(_COMPLETIONS, json=body, headers=auth).status_code == 200
    assert len(gw.sent) == 1
    sent = gw.sent[0]["json"]
    assert sent["image_min_tokens"] == growbot_llm.CREATURE_IMAGE_MIN_TOKENS
    estimate = openai_slot_fit.estimate_prompt_tokens(
        _FLASH, sent, image_floor=growbot_llm.CREATURE_IMAGE_MIN_TOKENS
    )
    assert 61 * 256 <= estimate <= 61 * 300
    pool = local_catalog.pool_of(_FLASH)
    assert pool is not None and estimate + 9_000 + 16_000 < pool.cap(GROWBOT_ROLE)


def test_a_picture_is_charged_at_its_size_against_the_floor() -> None:
    small, frame = _jpeg(120, 160), _jpeg(240, 320)
    tokens = openai_slot_fit.image_tokens
    # Under the floor a picture is scaled up to it, aspect kept.
    assert 256 <= tokens(small["image_url"]["url"], 256) <= 280
    assert 256 <= tokens(frame["image_url"]["url"], 256) <= 280
    # Over the floor it reads at its own size: 8 x 10 blocks of 32 px, plus the markers.
    assert tokens(frame["image_url"]["url"], 16) == 8 * 10 + 4
    # Never past the flat charge, and an unreadable picture is charged flat.
    huge = _jpeg(4000, 4000)["image_url"]["url"]
    assert tokens(huge, 256) == 4096
    assert tokens("data:image/jpeg;base64,AAAA", 256) == 4096
    assert tokens("data:image/png;base64,@@@", 256) == 4096


def test_a_png_reads_its_size_too() -> None:
    out = io.BytesIO()
    Image.new("RGB", (320, 240)).save(out, "PNG")
    url = "data:image/png;base64," + base64.b64encode(out.getvalue()).decode()
    assert openai_slot_fit.image_tokens(url, 16) == 10 * 8 + 4
    # A chunk ahead of IHDR (Apple's CgBI, which the decoder skips) is not a size: charged flat.
    raw = out.getvalue()
    cgbi = raw[:8] + b"\x00\x00\x00\x04CgBI" + bytes(4) + bytes(4) + raw[8:]
    url = "data:image/png;base64," + base64.b64encode(cgbi).decode()
    assert openai_slot_fit.image_tokens(url, 16) == 4096


def _sof(marker: int, w: int, h: int) -> bytes:
    return bytes([0xFF, marker, 0, 17, 8, *h.to_bytes(2, "big"), *w.to_bytes(2, "big"), 3]) + bytes(
        12
    )


def _url(data: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(data).decode()


def test_the_size_is_read_as_the_engines_decoder_reads_it() -> None:
    """A size the engine would not use never under-books: fill bytes before a marker are
    skipped as stb_image skips them, so a crafted picture cannot hide its real frame behind a
    fake one the decoder never reads."""
    tokens = openai_slot_fit.image_tokens
    soi = b"\xff\xd8"
    fake_small = b"\xff\xfe\x00\x0c" + _sof(0xC0, 16, 16)[:10]
    # FF FF C0: a fill byte, then the real 4000x3000 frame; a naive walk reads "FF" as a marker.
    crafted = soi + b"\xff" + _sof(0xC0, 4000, 3000) + fake_small
    assert tokens(_url(crafted), 256) == 4096
    assert tokens(_url(soi + _sof(0xC2, 320, 240)), 16) == 10 * 8 + 4
    # A frame type the decoder refuses, or the scan before any frame: charged flat.
    assert tokens(_url(soi + _sof(0xC3, 32, 32)), 16) == 4096
    assert tokens(_url(soi + b"\xff\xda\x00\x02" + _sof(0xC0, 32, 32)), 16) == 4096
    # A frame header buried past the decoded start is charged flat, not decoded whole.
    padded = soi + b"\xff\xe1" + (65_000).to_bytes(2, "big") + bytes(64_998) + _sof(0xC0, 32, 32)
    assert tokens(_url(padded), 16) == 4096


def test_a_face_line_that_would_overflow_the_slot_is_dropped_not_the_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jbrain.growbot.faces import Seen

    app, auth, gw = _app(tmp_path, models=(_FLASH,), residency=_Residency())

    async def faces(_request: object, messages: list[Any]) -> tuple[list[Any], Seen]:
        # A maybe's photo past what the slot holds: the turn must still go, as it came.
        heavy = [{**messages[-1], "content": [_IMAGE] * 40}]
        return heavy, Seen(faces=1, maybe=["Quorra"])

    monkeypatch.setattr(growbot_llm, "_faces", faces)
    body = _chat(_FLASH, content=[_IMAGE])
    r = TestClient(app).post(_COMPLETIONS, json=body, headers=auth)
    assert r.status_code == 200
    sent = gw.sent[0]["json"]["messages"]
    assert len(sent[-1]["content"]) == 1


# --- short clips (GROWBOT_CLIP_PLAN W3) ------------------------------------------------------

_FRAME = "data:image/jpeg;base64,AAAA"


def _clip(frames: object = (_FRAME,) * 4, fps: object = 4, **extra: object) -> dict[str, Any]:
    video: dict[str, Any] = {"frames": list(frames) if isinstance(frames, tuple) else frames}
    if fps is not None:
        video["fps"] = fps
    return {"type": "input_video", "input_video": {**video, **extra}}


def test_a_clip_of_inline_frames_reaches_an_engine_that_takes_clips(tmp_path: Path) -> None:
    app, auth, gw = _app(tmp_path, residency=_Residency())
    body = _chat(content=[{"type": "text", "text": "what happened"}, _clip()])
    assert TestClient(app).post(_COMPLETIONS, json=body, headers=auth).status_code == 200
    sent = gw.sent[0]["json"]["messages"][0]["content"]
    assert sent[1] == _clip()
    # Its pictures are encoded at the creature's own floor, as a still's are.
    assert gw.sent[0]["json"]["image_min_tokens"] == growbot_llm.CREATURE_IMAGE_MIN_TOKENS


def test_a_clip_becomes_one_still_per_pair_for_an_engine_that_cannot_take_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(growbot_llm.local_catalog, "supports_video", lambda _served: False)
    app, auth, gw = _app(tmp_path, residency=_Residency())
    frames = tuple(f"data:image/jpeg;base64,F{i}" for i in range(5))
    body = _chat(content=[_clip(frames, fps=2)])
    assert TestClient(app).post(_COMPLETIONS, json=body, headers=auth).status_code == 200
    sent = gw.sent[0]["json"]["messages"][0]["content"]
    assert [p.get("text") or p["image_url"]["url"] for p in sent] == [
        "<0.2 seconds>",
        frames[0],
        "<1.2 seconds>",
        frames[2],
        "<2.0 seconds>",
        frames[4],
    ]


@pytest.mark.parametrize(
    "part",
    [
        # A frame the engine would fetch: SSRF from the box, as for a picture.
        _clip(("http://169.254.169.254/a.jpg", _FRAME)),
        _clip((_FRAME, "file:///etc/passwd")),
        _clip((_FRAME, 7)),
        # A container the engine would have to decode.
        {"type": "input_video", "input_video": {"data": "AAAA"}},
        _clip((_FRAME,)),
        _clip((_FRAME,) * (growbot_llm.MAX_VIDEO_FRAMES + 1)),
        _clip("not-a-list"),
        _clip(fps=None),
        _clip(fps=True),
        _clip(fps=30),
        _clip(fps=0),
        _clip(url="http://x/"),
        {"type": "input_video"},
    ],
)
def test_a_clip_that_is_not_inline_frames_is_refused(tmp_path: Path, part: object) -> None:
    res = _Residency()
    app, auth, gw = _app(tmp_path, residency=res)
    r = TestClient(app).post(_COMPLETIONS, json=_chat(content=[part]), headers=auth)
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_content"
    assert res.calls == [] and gw.sent == []


def test_an_oversized_clip_frame_is_refused(tmp_path: Path) -> None:
    app, auth, gw = _app(tmp_path, residency=_Residency())
    big = "data:image/jpeg;base64," + "A" * growbot_llm.MAX_IMAGE_CHARS
    r = TestClient(app).post(_COMPLETIONS, json=_chat(content=[_clip((_FRAME, big))]), headers=auth)
    assert r.status_code == 400 and gw.sent == []


def test_a_clip_is_charged_one_picture_per_pair() -> None:
    payload = _chat(content=[_clip((_FRAME,) * 5)])
    assert openai_slot_fit.prompt_chars(payload)[1] == 3
    assert openai_slot_fit._image_urls(payload) == [_FRAME] * 3


# What Gufo answers a clip part with when its image is older than the clip patch.
_NO_CLIPS = "message content parts must use text or image_url"


class _RefusesFirst(_Gateway):
    """Answers the first POST with a 400, as a Gufo image older than the clip patch does. Each
    body is recorded as it was sent: the lane reuses its payload for the second try."""

    def __init__(self, status: int = 400, message: str = _NO_CLIPS) -> None:
        super().__init__()
        self._first = (status, json.dumps({"error": {"message": message}}).encode())

    def stream(self, method: str, path: str, *, json: dict[str, Any]) -> Any:
        if self.sent:
            self.status, self._chunks = 200, (b"ok",)
        else:
            self.status, self._chunks = self._first[0], (self._first[1],)
        return super().stream(method, path, json=copy.deepcopy(json))


def test_a_refused_clip_goes_once_more_as_stills_and_the_refusal_stands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(local_catalog, "_VIDEO_REFUSED", {})
    app, auth, gw = _app(tmp_path, residency=_Residency(), gateway=_RefusesFirst())
    body = _chat(content=[{"type": "text", "text": "what happened"}, _clip()])
    r = TestClient(app).post(_COMPLETIONS, json=body, headers=auth)
    assert r.status_code == 200 and "error" not in r.text
    first, second = (s["json"]["messages"][0]["content"] for s in gw.sent)
    assert first[1]["type"] == "input_video"
    assert [p["type"] for p in second] == ["text", "text", "image_url", "text", "image_url"]
    assert local_catalog.video_refused(_VL)
    # Until the refusal lapses, a clip goes as stills from the start.
    TestClient(app).post(_COMPLETIONS, json=body, headers=auth)
    assert all(p["type"] != "input_video" for p in gw.sent[2]["json"]["messages"][0]["content"])


def test_a_refused_turn_without_a_clip_is_not_sent_again(tmp_path: Path) -> None:
    app, auth, gw = _app(tmp_path, residency=_Residency(), gateway=_RefusesFirst())
    r = TestClient(app).post(_COMPLETIONS, json=_chat(content=[_IMAGE]), headers=auth)
    assert "gateway_error" in r.text and len(gw.sent) == 1


def test_a_clip_admitted_to_a_model_without_clips_goes_as_stills(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(growbot_llm.local_catalog, "supports_video", lambda s: s == _VL)
    app, auth, gw = _app(tmp_path, residency=_Residency(admit=_FLASH))
    r = TestClient(app).post(_COMPLETIONS, json=_chat(content=[_clip()]), headers=auth)
    assert r.status_code == 200
    sent = gw.sent[0]["json"]
    assert sent["model"] == _FLASH
    assert all(p["type"] != "input_video" for p in sent["messages"][0]["content"])


@pytest.mark.parametrize(
    ("status", "message"),
    [(503, _NO_CLIPS), (429, "busy"), (400, "context length exceeded"), (400, "")],
)
def test_a_clip_turn_that_fails_for_another_reason_is_not_retried_or_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: int, message: str
) -> None:
    monkeypatch.setattr(local_catalog, "_VIDEO_REFUSED", {})
    gw = _RefusesFirst(status, message)
    app, auth, _ = _app(tmp_path, residency=_Residency(), gateway=gw)
    r = TestClient(app).post(_COMPLETIONS, json=_chat(content=[_clip()]), headers=auth)
    assert "gateway_error" in r.text and len(gw.sent) == 1
    assert not local_catalog.video_refused(_VL)


def _page_clip(n: int = 4, eye: str = "your forward eye, the screen side") -> list[dict[str, Any]]:
    """A clip as growbot-clip.js labels it in think(): a label and a picture per frame."""
    parts: list[dict[str, Any]] = []
    for k in range(n):
        ended = ", ended now" if k == n - 1 else ""
        at = f"{k * 0.25 * 3:.1f}"
        label = f"[camera clip ({eye}) \u2014 frame {k + 1} of {n}, {at} s into 2.2 s{ended}]"
        parts.append({"type": "text", "text": label})
        parts.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,F{k}"}})
    return parts


def test_the_pages_clip_reaches_gufo_as_one_clip_part(tmp_path: Path) -> None:
    app, auth, gw = _app(tmp_path, residency=_Residency())
    content = [_IMAGE, *_page_clip(4), {"type": "text", "text": "what happened"}]
    r = TestClient(app).post(_COMPLETIONS, json=_chat(content=content), headers=auth)
    assert r.status_code == 200
    sent = gw.sent[0]["json"]["messages"][0]["content"]
    assert sent[0] == _IMAGE and sent[-1] == {"type": "text", "text": "what happened"}
    assert sent[1] == {
        "type": "text",
        "text": "[camera clip (your forward eye, the screen side) \u2014 4 frames over 2.2 s,"
        " oldest first, ended now]",
    }
    assert sent[2]["type"] == "input_video"
    assert sent[2]["input_video"]["frames"] == [f"data:image/jpeg;base64,F{k}" for k in range(4)]
    assert sent[2]["input_video"]["fps"] == round(3 / 2.2, 2)
    assert len(sent) == 4


@pytest.mark.parametrize(
    "mangle",
    [
        lambda p: p[:-1],  # a frame's picture is missing
        lambda p: [p[0], p[1], p[4], p[5], p[2], p[3], *p[6:]],  # out of order
        lambda p: p[2:],  # starts mid-clip
        lambda p: [{"type": "text", "text": "[camera (your forward eye) \u2014 now]"}, p[1]],
        # A frame count no int() will read (Python's 4,300-digit limit) is no clip, not a 500.
        lambda p: [{**p[0], "text": p[0]["text"].replace("of 4", "of " + "9" * 5000)}, p[1]],
    ],
)
def test_anything_but_a_whole_clip_in_order_stays_as_stills(tmp_path: Path, mangle: Any) -> None:
    app, auth, gw = _app(tmp_path, residency=_Residency())
    content = mangle(_page_clip(4))
    TestClient(app).post(_COMPLETIONS, json=_chat(content=content), headers=auth)
    sent = gw.sent[0]["json"]["messages"][0]["content"]
    assert all(p["type"] != "input_video" for p in sent)
    assert len(sent) == len(content)


def test_the_pages_clip_stays_as_stills_for_an_engine_without_clips(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(growbot_llm.local_catalog, "supports_video", lambda _served: False)
    app, auth, gw = _app(tmp_path, residency=_Residency())
    content = _page_clip(4)
    TestClient(app).post(_COMPLETIONS, json=_chat(content=content), headers=auth)
    assert gw.sent[0]["json"]["messages"][0]["content"] == content


def test_the_label_the_lane_reads_is_the_one_the_page_writes() -> None:
    js = (
        Path(__file__).resolve().parents[3] / "growbot" / "patches" / "growbot-clip.js"
    ).read_text(encoding="utf-8")
    assert '"[camera clip (" + eyeWord + ") \\u2014 frame " + (c.k + 1) + " of " + c.n' in js
    assert '" s into " + len' in js and '", ended "' in js
