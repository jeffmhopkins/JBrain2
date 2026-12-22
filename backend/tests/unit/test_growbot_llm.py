"""The GrowBot creature's model lane (api/growbot_llm.py): `growbot.token` auth, the installed
models with their vision flag, and the residency-admitted, slot-pinned forward to the gateway.
A bare app with a fake residency and a faked gateway client: no network, no model.
"""

from __future__ import annotations

import base64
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
from jbrain.llm.kv_pool_guard import KvPoolGuard
from jbrain.llm.residency import ResidencyError
from jbrain.llm.slot_roles import FLASH_NEXT_POOL, GROWBOT_ROLE
from jbrain.storage import FsInternalSecrets
from tests.unit.fakes import FakeSlotPlacer
from tests.unit.legacy_models import LEGACY

pytestmark = pytest.mark.usefixtures("legacy_models", "legacy_engines")

_MODELS = "/internal/growbot/llm/v1/models"
_COMPLETIONS = "/internal/growbot/llm/v1/chat/completions"
_VL = "qwen3-vl-30b-a3b"
_FLASH = "qwen3.8-flash-next"
_IMAGE = {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AAAA"}}
# What the adapter sends Qwen3.8's template for our "high": its own scale differs.
_QWEN38 = next(m for m in LEGACY if m.id == "qwen3.8-27b")
_QWEN38_HIGH = _QWEN38.thinking_effort_map["high"]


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

        return _Stream()

    async def aclose(self) -> None:
        self.closed += 1


_GROWBOT_SLOT = 10


def _app(
    tmp_path: Path,
    *,
    models: tuple[str, ...] = ("qwen3-vl-30b", "gpt-oss-120b", "qwen3.8-27b"),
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
    # The api's slot map, faked: every pooled request is placed in the same slot.
    app.state.kv_prefix = FakeSlotPlacer(slot=_GROWBOT_SLOT)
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


def test_models_list_the_one_creature_model_vision_first(tmp_path: Path) -> None:
    app, auth, _ = _app(tmp_path)
    data = TestClient(app).get(_MODELS, headers=auth).json()["data"]
    assert [(m["id"], m["vision"]) for m in data] == [(_VL, True)]
    assert data[0]["object"] == "model" and data[0]["label"]
    (tmp_path / "blind").mkdir()
    blind, auth, _ = _app(tmp_path / "blind", models=("gpt-oss-120b",))
    data = TestClient(blind).get(_MODELS, headers=auth).json()["data"]
    assert [(m["id"], m["vision"]) for m in data] == [("gpt-oss-120b", False)]


def test_models_follow_the_serving_engine_and_hosting(tmp_path: Path) -> None:
    app, auth, _ = _app(tmp_path, models=(_FLASH, "qwen3-vl-30b"), active="flash-next")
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
    assert (
        TestClient(app).post(_COMPLETIONS, json=_chat("qwen3-vl-30b"), headers=auth).status_code
        == 200
    )
    assert gw.sent[0]["json"]["model"] == _VL


def test_the_page_never_chooses_what_loads(tmp_path: Path) -> None:
    # Upstream's lanes name cloud models, other installed models, or nothing: every one runs
    # on the creature's model, so no turn can make the box swap.
    res = _Residency()
    app, auth, gw = _app(tmp_path, residency=res)
    client = TestClient(app)
    for name in ("google/gemini-2.5-flash", "gpt-oss-120b", "qwen3.8-27b", "llama-3.3-70b", ""):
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
    assert set(sent) == {"model", "messages", "temperature", "stop", "max_tokens"}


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


def test_an_image_for_a_blind_model_is_refused(tmp_path: Path) -> None:
    res = _Residency()
    app, auth, gw = _app(tmp_path, models=("gpt-oss-120b",), residency=res)
    body = _chat("gpt-oss-120b", content=[{"type": "text", "text": "what is this"}, _IMAGE])
    r = TestClient(app).post(_COMPLETIONS, json=body, headers=auth)
    assert r.status_code == 400 and r.json()["error"]["code"] == "vision_not_supported"
    assert res.calls == [] and gw.sent == []


def test_while_flash_next_serves_a_standard_name_runs_on_it(tmp_path: Path) -> None:
    app, auth, gw = _app(
        tmp_path, models=(_FLASH, "qwen3-vl-30b"), residency=_Residency(), active="flash-next"
    )
    r = TestClient(app).post(_COMPLETIONS, json=_chat(_VL, content=[_IMAGE]), headers=auth)
    assert r.status_code == 200
    sent = gw.sent[0]["json"]
    assert sent["model"] == _FLASH
    # Pooled: held to the GrowBot slot and pinned there, never a slot the client names.
    assert sent["id_slot"] == _GROWBOT_SLOT


def test_the_client_cannot_pick_a_slot(tmp_path: Path) -> None:
    app, auth, gw = _app(tmp_path, models=(_FLASH,), active="flash-next")
    body = _chat(_FLASH, id_slot=0, slot_id=0, n_predict=-1, max_tokens=50)
    assert TestClient(app).post(_COMPLETIONS, json=body, headers=auth).status_code == 200
    sent = gw.sent[0]["json"]
    assert sent["id_slot"] == _GROWBOT_SLOT
    assert "slot_id" not in sent and "n_predict" not in sent and sent["max_tokens"] == 50


def test_a_turn_too_long_for_the_slot_is_refused_before_admission(tmp_path: Path) -> None:
    res = _Residency()
    app, auth, gw = _app(tmp_path, models=(_FLASH,), residency=res, active="flash-next")
    # A picture whose size cannot be read is charged flat (4096), so 40 of them overflow.
    body = _chat(_FLASH, content=[_IMAGE] * 40)
    r = TestClient(app).post(_COMPLETIONS, json=body, headers=auth)
    assert r.status_code == 400 and r.json()["error"]["code"] == "context_length_exceeded"
    assert res.calls == [] and gw.sent == []


def test_a_live_guard_pins_the_growbot_slot(tmp_path: Path) -> None:
    async def idle(model: str) -> list[dict[str, object]]:
        return [
            {"id": i, "is_processing": False, "n_prompt_tokens": 0}
            for i in range(FLASH_NEXT_POOL.n_slots)
        ]

    async def erase(model: str, slot: int) -> bool:
        raise AssertionError("an empty pool needs no room made")

    app, auth, gw = _app(tmp_path, models=(_FLASH,), active="flash-next")
    app.state.kv_pool_guard = guard = KvPoolGuard(idle, erase)
    assert TestClient(app).post(_COMPLETIONS, json=_chat(_FLASH), headers=auth).status_code == 200
    assert gw.sent[0]["json"]["id_slot"] == _GROWBOT_SLOT
    assert guard._pending == {}


@pytest.mark.parametrize("stream", [False, True])
def test_a_busy_pool_answers_with_an_openai_error(tmp_path: Path, stream: bool) -> None:
    async def full(model: str) -> list[dict[str, object]]:
        # Every slot decoding with the pool already past full: no room, and no wait.
        return [
            {
                "id": i,
                "is_processing": True,
                "n_prompt_tokens": 60_000,
                "next_token": [{"n_remain": -1, "n_decoded": 1}],
            }
            for i in range(FLASH_NEXT_POOL.n_slots)
        ]

    async def erase(model: str, slot: int) -> bool:
        raise AssertionError("busy slots are never erased")

    app, auth, gw = _app(tmp_path, models=(_FLASH,), active="flash-next")
    app.state.kv_pool_guard = KvPoolGuard(full, erase, wait_s=0.0)
    r = TestClient(app).post(_COMPLETIONS, json=_chat(_FLASH, stream=stream), headers=auth)
    assert r.status_code == 200 and gw.sent == []
    error = _error(r, stream)
    assert error["code"] == "kv_pool_busy"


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
    app, auth, gw = _app(tmp_path, models=(_FLASH, "qwen3-vl-30b"), residency=_Residency(_FLASH))
    assert TestClient(app).post(_COMPLETIONS, json=_chat(), headers=auth).status_code == 200
    sent = gw.sent[0]["json"]
    assert sent["model"] == _FLASH
    assert sent["id_slot"] == _GROWBOT_SLOT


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
        ("qwen3.8-27b", {}, {"chat_template_kwargs": {"enable_thinking": False}}),
        (
            "qwen3.8-27b",
            {"reasoning": {"effort": "high"}},
            {"chat_template_kwargs": {"enable_thinking": True, "reasoning_effort": _QWEN38_HIGH}},
        ),
        # gpt-oss has no real "off": its floor is low.
        ("gpt-oss-120b", {"reasoning_effort": "bogus"}, {"reasoning_effort": "low"}),
        ("gpt-oss-120b", {"reasoning_effort": "medium"}, {"reasoning_effort": "medium"}),
        # A model with no reasoning carries no field at all.
        (_VL, {"reasoning_effort": "high", "chat_template_kwargs": {"x": 1}}, {}),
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


def test_a_turn_too_long_for_the_slot_it_was_admitted_to_is_an_openai_error(
    tmp_path: Path,
) -> None:
    # Fitted against an unpooled model, then admitted onto Flash-Next: re-fitted there.
    res = _Residency(_FLASH)
    app, auth, gw = _app(tmp_path, models=(_FLASH, "qwen3-vl-30b"), residency=res)
    body = _chat(content=[_IMAGE] * 40, stream=True)
    r = TestClient(app).post(_COMPLETIONS, json=body, headers=auth)
    assert _error(r, True)["code"] == "context_length_exceeded"
    assert res.calls == [_VL] and gw.sent == []


class _Lock:
    def __init__(self) -> None:
        self.entered = 0

    async def __aenter__(self) -> None:
        self.entered += 1

    async def __aexit__(self, *_a: object) -> None:
        return None


@pytest.mark.parametrize("pooled", [False, True])
def test_a_turn_that_may_swap_takes_the_box_wide_swap_lock(tmp_path: Path, pooled: bool) -> None:
    models, active = ((_FLASH,), "flash-next") if pooled else (("qwen3-vl-30b",), None)
    app, auth, _ = _app(tmp_path, models=models, active=active)
    swap, own = _Lock(), _Lock()
    app.state.jcode_llm_swap_lock = swap
    app.state.growbot_llm_lock = own
    assert TestClient(app).post(_COMPLETIONS, json=_chat(), headers=auth).status_code == 200
    # Standard swaps under jcode's lock; a pooled engine serves one model and keeps its own.
    assert (swap.entered, own.entered) == ((0, 1) if pooled else (1, 0))


def test_the_level_is_judged_on_the_admitted_model(tmp_path: Path) -> None:
    # The creature's model has no reasoning; admission switched the engine to a model that does.
    app, auth, gw = _app(tmp_path, residency=_Residency("qwen3.8-27b"))
    assert TestClient(app).post(_COMPLETIONS, json=_chat(), headers=auth).status_code == 200
    sent = gw.sent[0]["json"]
    assert sent["model"] == "qwen3.8-27b"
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
    app, auth, gw = _app(tmp_path, models=(_FLASH,), residency=res, active="flash-next")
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
    assert estimate + 9_000 + 16_000 < FLASH_NEXT_POOL.cap(GROWBOT_ROLE)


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
