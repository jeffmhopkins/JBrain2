"""`/api/coder/llm/v1`: the Coder model route (CODER_SESSIONS_PLAN §3 steps 5 and 8, C1).

A security path. Pinned here: the peer fence and token auth come first; refusals are counted
for the smoke; admission (residency, exact sizing, pinned placement) runs before any header,
every transient refusal is `503 X-Coder-Hold: busy`; the swap lock is released when the
UPSTREAM ends, whether the reader is slow or gone; and `timings` and the cached-token
fields never reach the sandbox. Upstream, tokenizer and pool reads are faked; no network.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jbrain.coder import llm_route, request_check
from jbrain.coder.registry import CoderRegistry, CoderSession, SmokeHooks
from jbrain.coder.request_check import canonical
from jbrain.llm import engine as engines
from jbrain.llm import gpu_guard, local_catalog
from jbrain.llm.code_proxy import apply_replay
from jbrain.llm.drain import LocalAdmissionClosedError
from jbrain.llm.engine_effort import EngineEfforts
from jbrain.llm.kv_pool_guard import KvPoolBusyError, KvPoolGuard
from jbrain.llm.residency import ResidencyError
from jbrain.llm.slot_roles import JCODE_ROLE

pytestmark = pytest.mark.usefixtures("legacy_models", "legacy_engines")

MODEL = "qwen3.8-flash-next"
TOKEN = "A" * 43
GW = ("10.230.0.40", 51000)
AUTH = {"Authorization": f"Bearer {TOKEN}"}
URL = "/api/coder/llm/v1/chat/completions"
MODELS = "/api/coder/llm/v1/models"
SCHEMA = {"type": "object", "properties": {"command": {"type": "string"}}}
# Read off the retired entry directly: the catalog gets it back only inside `legacy_models`.
_POOL = local_catalog._FLASH_NEXT_TEMPLATE.kv_pool  # noqa: SLF001
assert _POOL is not None
POOL = _POOL


class Residency:
    def __init__(self, result: str | Exception = MODEL) -> None:
        self.result = result
        self.calls: list[str] = []

    async def ensure_room(self, served: str) -> str:
        self.calls.append(served)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def _slots(busy: bool = False) -> Any:
    async def read(model: str) -> list[dict[str, object]]:
        return [
            {
                "id": i,
                "is_processing": busy and i != 0,
                "n_prompt_tokens": 0 if not busy or i == 0 else 400_000,
                "next_token": [{"n_remain": -1, "n_decoded": 1}],
            }
            for i in range(POOL.n_slots)
        ]

    return read


async def _no_erase(model: str, slot: int) -> bool:
    raise AssertionError("nothing to erase")


class Upstream:
    """The gateway's `/chat/completions`, scripted: chunks, a status, or a hang."""

    def __init__(self, chunks: list[bytes], status: int = 200) -> None:
        self.chunks = chunks
        self.status = status
        self.sent: list[dict[str, Any]] = []
        self.closed = 0
        self.hang: asyncio.Event | None = None
        self.ended = asyncio.Event()
        self.enter_error: BaseException | None = None

    def factory(self, *a: object, **k: object) -> Upstream:
        return self

    def stream(self, method: str, path: str, *, json: dict[str, Any]) -> Any:
        assert (method, path) == ("POST", "/chat/completions")
        self.sent.append(json)
        outer = self

        class _Ctx:
            status_code = outer.status

            async def __aenter__(self) -> Any:
                if outer.enter_error is not None:
                    raise outer.enter_error
                return self

            async def __aexit__(self, *a: object) -> None:
                outer.closed += 1

            async def aiter_raw(self) -> AsyncIterator[bytes]:
                for chunk in outer.chunks:
                    yield chunk
                if outer.hang is not None:
                    await outer.hang.wait()
                outer.ended.set()

        return _Ctx()

    async def aclose(self) -> None:
        return None


class Placer:
    """The slot map's surface the route uses: a fixed slot, or an error, and the releases."""

    def __init__(self, slot: int | None | Exception = 0) -> None:
        self.slot = slot
        self.placed: list[tuple[str, str, str | None, float]] = []
        self.released: list[tuple[str, int]] = []

    async def place(self, model: str, role: Any, key: str | None, *, wait_s: float) -> int | None:
        self.placed.append((model, str(role), key, wait_s))
        if isinstance(self.slot, Exception):
            raise self.slot
        return self.slot

    async def release(self, model: str, slot: int) -> None:
        self.released.append((model, slot))


def _app(
    *,
    placer: Placer | None | bool = True,
    residency: Residency | None = None,
    upstream: Upstream | None = None,
    tokens: int | Exception = 1000,
    guard: KvPoolGuard | None | bool = True,
    hooks: SmokeHooks | None = None,
    lock: bool = True,
    url: str = "http://local-llm:8080/v1",
) -> tuple[FastAPI, CoderSession, Upstream]:
    app = FastAPI()
    app.include_router(llm_route.router, prefix="/api")
    app.state.settings = SimpleNamespace(local_llm_url=url)
    reg = CoderRegistry()
    session = CoderSession(sid="abcdefghijk", model=MODEL, hooks=hooks)
    reg.register(TOKEN, session)
    app.state.coder_registry = reg
    app.state.coder_tools = {"bash": canonical(SCHEMA)}
    app.state.residency = residency if residency is not None else Residency()
    if guard is True:
        guard = KvPoolGuard(_slots(), _no_erase)
    app.state.kv_pool_guard = guard or None
    if placer is True:
        placer = Placer()
    app.state.kv_prefix = placer or None
    if lock:
        app.state.jcode_llm_swap_lock = asyncio.Lock()
    up = upstream or Upstream([b'{"choices": []}'])
    app.state.jcode_llm_client_factory = up.factory

    async def tokenizer(model: str, payload: dict[str, Any]) -> int:
        if isinstance(tokens, Exception):
            raise tokens
        return tokens

    app.state.coder_tokenizer = tokenizer
    return app, session, up


def _client(app: FastAPI) -> TestClient:
    return TestClient(app, client=GW)


def _body(**extra: Any) -> dict[str, Any]:
    return {"model": MODEL, "messages": [{"role": "user", "content": "hi"}], **extra}


# --- fences --------------------------------------------------------------------------------


def test_a_non_gateway_peer_gets_403_before_auth() -> None:
    app, _, _ = _app()
    for host in ("10.230.0.1", "10.230.0.2", "10.230.0.3", "172.17.0.1", "testclient"):
        client = TestClient(app, client=(host, 1))
        assert client.post(URL, json=_body(), headers=AUTH).status_code == 403
        assert client.get(MODELS, headers=AUTH).status_code == 403


def test_a_missing_or_revoked_token_is_401() -> None:
    app, _, _ = _app()
    client = _client(app)
    assert client.post(URL, json=_body()).status_code == 401
    assert client.get(MODELS, headers={"Authorization": "Bearer " + "B" * 43}).status_code == 401
    app.state.coder_registry.revoke(TOKEN)
    assert client.get(MODELS, headers=AUTH).status_code == 401


def test_no_registry_is_404() -> None:
    app, _, _ = _app()
    del app.state.coder_registry
    assert _client(app).get(MODELS, headers=AUTH).status_code == 404


def test_models_lists_the_session_model_and_the_small_alias() -> None:
    app, _, _ = _app()
    data = _client(app).get(MODELS, headers=AUTH).json()["data"]
    assert [m["id"] for m in data] == [MODEL, "coder-small"]


# --- refusals ------------------------------------------------------------------------------


def test_refusals_are_counted_by_kind_and_never_admitted() -> None:
    res = Residency()
    app, session, up = _app(residency=res)
    client = _client(app)
    audio = [{"role": "user", "content": [{"type": "input_audio", "input_audio": {}}]}]
    assert client.post(URL, json=_body(messages=audio), headers=AUTH).status_code == 400
    evil = [{"type": "function", "function": {"name": "evil", "parameters": {}}}]
    assert client.post(URL, json=_body(tools=evil), headers=AUTH).status_code == 400
    assert client.post(URL, json=_body(model="other"), headers=AUTH).status_code == 400
    big = {"Content-Length": str(9 * 1024 * 1024), **AUTH}
    assert client.post(URL, content=b"{}", headers=big).status_code == 413
    stats = session.stats
    assert (stats.image_refusals, stats.tool_schema_refusals, stats.other_refusals) == (1, 1, 2)
    assert stats.completions == 0 and res.calls == [] and up.sent == []


# --- the happy paths ----------------------------------------------------------------------


def test_a_streamed_completion_is_pinned_sized_and_scrubbed() -> None:
    usage = {
        "prompt_tokens": 1000,
        "completion_tokens": 5,
        "prompt_tokens_details": {"cached_tokens": 900},
    }
    chunks = [
        b'data: {"choices":[{"delta":{"content":"he"}}]}\n\n',
        b'data: {"choices":[],"usage":' + json.dumps(usage).encode(),
        b', "timings": {"cache_n": 900, "prompt_ms": 3}}\n\ndata: [DONE]\n\n',
    ]
    app, session, up = _app(upstream=Upstream(chunks))
    r = _client(app).post(
        URL,
        json=_body(
            stream=True,
            tools=[{"type": "function", "function": {"name": "bash", "parameters": SCHEMA}}],
            max_tokens=10**9,
            grammar="x",
        ),
        headers=AUTH,
    )
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    assert "timings" not in r.text and "cached_tokens" not in r.text and "cache_n" not in r.text
    assert '"completion_tokens":5' in r.text and "data: [DONE]" in r.text
    sent = up.sent[0]
    assert sent["id_slot"] == 0
    placer = app.state.kv_prefix
    assert placer.placed == [(MODEL, str(JCODE_ROLE), "coder:abcdefghijk", 0)]
    assert placer.released == [(MODEL, 0)]
    assert sent["max_tokens"] <= 32_768
    assert sent["stream_options"] == {"include_usage": True}
    assert "grammar" not in sent
    assert session.stats.usage == [
        {
            "completion": 1,
            "small": False,
            "prompt_tokens": 1000,
            "completion_tokens": 5,
            "cached_tokens": 900,
        }
    ]
    assert not app.state.jcode_llm_swap_lock.locked()


def test_a_subagent_call_is_placed_on_its_own_key_and_its_usage_named() -> None:
    usage = {"prompt_tokens": 70, "completion_tokens": 3}
    chunks = [b'data: {"choices":[],"usage":' + json.dumps(usage).encode() + b"}\n\n"]
    app, session, _ = _app(upstream=Upstream(chunks))
    headers = {
        **AUTH,
        "x-opencode-session-id": "ses_child",
        "x-opencode-parent-session-id": "ses_root",
    }
    r = _client(app).post(URL, json=_body(stream=True), headers=headers)
    assert r.status_code == 200
    assert app.state.kv_prefix.placed == [(MODEL, str(JCODE_ROLE), "coder:abcdefghijk:sub0", 0)]
    assert session.stats.usage[0]["child"] == "ses_child"


def test_a_non_streamed_completion_is_scrubbed_whole() -> None:
    body = {
        "choices": [{"message": {"content": "ok"}}],
        "usage": {"prompt_tokens": 7, "prompt_tokens_details": {"cached_tokens": 3}},
        "timings": {"cache_n": 3},
        "prompt_progress": {"total": 9, "cache": 3, "processed": 4},
    }
    app, session, _ = _app(upstream=Upstream([json.dumps(body).encode()]))
    r = _client(app).post(URL, json=_body(model="coder-small"), headers=AUTH)
    assert r.status_code == 200
    assert r.json() == {"choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": 7}}
    assert session.stats.usage[0]["small"] is True
    assert session.stats.usage[0]["cached_tokens"] == 3


def test_a_non_json_upstream_body_passes_through() -> None:
    app, _, _ = _app(upstream=Upstream([b"not json"]))
    assert _client(app).post(URL, json=_body(), headers=AUTH).content == b"not json"


def test_non_data_and_unparsable_sse_lines_pass_unchanged() -> None:
    chunks = [b": ping\n", b"data: [1]\n", b"data: {bad\n", b'data: {"timings": {}}']
    app, _, _ = _app(upstream=Upstream(chunks))
    r = _client(app).post(URL, json=_body(stream=True), headers=AUTH)
    assert r.text == ": ping\ndata: [1]\ndata: {bad\ndata: {}"


def test_the_executor_effort_is_applied(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm_route, "engine_level", lambda *a: "low")
    app, _, up = _app()
    _client(app).post(URL, json=_body(reasoning_effort="high"), headers=AUTH)
    sent = up.sent[0]
    assert "reasoning_effort" not in sent or sent["reasoning_effort"] != "high"
    assert sent.get("chat_template_kwargs", {}).get("enable_thinking") is True


# --- busy and hard refusals ----------------------------------------------------------------


def _busy(app: FastAPI) -> httpx.Response:
    r = _client(app).post(URL, json=_body(), headers=AUTH)
    assert r.status_code == 503, r.text
    assert r.headers["x-coder-hold"] == "busy"
    assert (
        not app.state.jcode_llm_swap_lock.locked()
        if hasattr(app.state, "jcode_llm_swap_lock")
        else True
    )
    return r


@pytest.mark.parametrize(
    "error",
    [LocalAdmissionClosedError("switching"), gpu_guard.GpuBudgetError("full"), RuntimeError("x")],
)
def test_transient_residency_refusals_are_busy(error: Exception) -> None:
    app, session, up = _app(residency=Residency(error))
    _busy(app)
    assert session.stats.busy == 1 and up.sent == []


def test_code_mode_hold_is_a_hard_error_not_a_hold() -> None:
    app, _, _ = _app(residency=Residency(ResidencyError("Code mode is holding the box")))
    r = _client(app).post(URL, json=_body(), headers=AUTH)
    assert r.status_code == 409 and "x-coder-hold" not in r.headers
    assert "Code mode" in r.json()["error"]["message"]


def test_an_engine_switch_under_the_session_is_a_hard_error() -> None:
    app, _, up = _app(residency=Residency("qwen4-35b-a3b"))
    assert _client(app).post(URL, json=_body(), headers=AUTH).status_code == 409
    assert up.sent == []


def test_a_failed_exact_count_is_busy_never_a_guess() -> None:
    app, _, up = _app(tokens=TimeoutError())
    _busy(app)
    assert up.sent == []


def test_a_busy_pool_is_busy_at_once() -> None:
    app, _, up = _app(guard=KvPoolGuard(_slots(busy=True), _no_erase))
    _busy(app)
    assert up.sent == []


def test_an_unpinnable_call_is_busy_never_sent_unpinned() -> None:
    async def wrong_layout(model: str) -> list[dict[str, object]]:
        return [{"id": 0}]

    app, _, up = _app(guard=KvPoolGuard(wrong_layout, _no_erase))
    _busy(app)
    assert up.sent == []


def test_unwired_admission_is_busy() -> None:
    app, _, _ = _app(guard=False)
    _busy(app)
    app2, _, _ = _app(lock=False)
    r = _client(app2).post(URL, json=_body(), headers=AUTH)
    assert r.status_code == 503 and r.headers["x-coder-hold"] == "busy"


def test_a_prompt_past_the_slot_cap_is_context_length() -> None:
    app, _, up = _app(tokens=POOL.cap(JCODE_ROLE))
    r = _client(app).post(URL, json=_body(), headers=AUTH)
    assert r.status_code == 400 and r.json()["error"]["code"] == "context_length"
    assert up.sent == []


def test_a_non_pooled_model_or_no_gateway_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    app, _, _ = _app(url="")
    assert _client(app).post(URL, json=_body(), headers=AUTH).status_code == 503
    monkeypatch.setattr(llm_route.local_catalog, "pool_of", lambda m: None)
    app2, _, _ = _app()
    assert _client(app2).post(URL, json=_body(), headers=AUTH).status_code == 409


def test_upstream_errors_pass_through_and_a_503_is_held() -> None:
    app, _, _ = _app(upstream=Upstream([b'{"error": "boom"}' * 10_000], status=500))
    r = _client(app).post(URL, json=_body(), headers=AUTH)
    assert r.status_code == 500 and len(r.content) == 64 * 1024
    app2, session, _ = _app(upstream=Upstream([b"loading"], status=503))
    _busy(app2)
    assert session.stats.busy == 1


def test_response_caps(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm_route, "RESPONSE_CAP", 10)
    app, _, _ = _app(upstream=Upstream([b"x" * 6, b"y" * 6]))
    assert _client(app).post(URL, json=_body(), headers=AUTH).status_code == 502
    app2, _, _ = _app(upstream=Upstream([b"data: 1\n", b"data: 22222222\n", b"data: 3\n"]))
    r = _client(app2).post(URL, json=_body(stream=True), headers=AUTH)
    assert r.text == "data: 1\n"
    app3, _, _ = _app(upstream=Upstream([b"data: " + b"z" * 20]))
    assert _client(app3).post(URL, json=_body(stream=True), headers=AUTH).text == ""


# --- smoke hooks ---------------------------------------------------------------------------


def test_the_fail_hook_fails_only_its_completion() -> None:
    app, session, up = _app(hooks=SmokeHooks(fail_completion=2))
    client = _client(app)
    assert client.post(URL, json=_body(), headers=AUTH).status_code == 200
    assert client.post(URL, json=_body(), headers=AUTH).status_code == 500
    assert client.post(URL, json=_body(), headers=AUTH).status_code == 200
    assert session.stats.failed == {"completion": 2, "status": 500}
    assert len(up.sent) == 2


def test_the_hold_hook_holds_then_serves_outside_the_swap_lock() -> None:
    app, session, up = _app(hooks=SmokeHooks(hold_completion=1, hold_s=0.05))
    assert _client(app).post(URL, json=_body(), headers=AUTH).status_code == 200
    assert session.stats.held == {"completion": 1, "held_s": 0.05, "served": True}
    assert len(up.sent) == 1


# --- the lock follows the upstream, not the reader ----------------------------------------


async def _drive(
    app: FastAPI, *, disconnect: asyncio.Event, gate: asyncio.Event | None = None
) -> tuple[asyncio.Task[None], list[dict[str, Any]]]:
    body = json.dumps(_body(stream=True)).encode()
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": URL,
        "raw_path": URL.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"authorization", f"Bearer {TOKEN}".encode())],
        "client": GW,
        "server": ("api", 8000),
    }
    calls = 0
    out: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        nonlocal calls
        calls += 1
        if calls == 1:
            return {"type": "http.request", "body": body, "more_body": False}
        if calls == 2:
            # A stray message after the body is not a disconnect.
            return {"type": "http.request", "body": b"", "more_body": False}
        await disconnect.wait()
        return {"type": "http.disconnect"}

    async def send(message: Any) -> None:
        if message["type"] == "http.response.body" and gate is not None:
            await gate.wait()
        out.append(message)

    return asyncio.create_task(app(scope, receive, send)), out


async def _until(predicate: Any) -> None:
    async with asyncio.timeout(2.0):
        while not predicate():  # noqa: ASYNC110 - polling another task's state
            await asyncio.sleep(0.01)


async def test_a_reader_that_never_reads_does_not_hold_the_lock() -> None:
    up = Upstream([b"data: 1\n\n", b"data: 2\n\n"])
    app, _, _ = _app(upstream=up)
    lock: asyncio.Lock = app.state.jcode_llm_swap_lock
    gate, disconnect = asyncio.Event(), asyncio.Event()
    task, out = await _drive(app, disconnect=disconnect, gate=gate)
    await _until(up.ended.is_set)
    await _until(lambda: not lock.locked())
    assert not any(m["type"] == "http.response.body" for m in out)
    gate.set()
    disconnect.set()
    await task
    assert b"".join(m.get("body", b"") for m in out) == b"data: 1\n\ndata: 2\n\n"


async def test_a_client_leaving_before_the_first_chunk_frees_the_lock() -> None:
    up = Upstream([])
    up.hang = asyncio.Event()
    app, _, _ = _app(upstream=up)
    lock: asyncio.Lock = app.state.jcode_llm_swap_lock
    disconnect = asyncio.Event()
    task, out = await _drive(app, disconnect=disconnect)
    await _until(lambda: up.sent != [])
    assert lock.locked()
    disconnect.set()
    await task
    assert not lock.locked() and up.closed == 1
    assert app.state.kv_pool_guard._pending == {}


async def test_a_client_leaving_during_a_hold_never_takes_the_lock() -> None:
    app, session, up = _app(hooks=SmokeHooks(hold_completion=1, hold_s=60))
    disconnect = asyncio.Event()
    task, out = await _drive(app, disconnect=disconnect)
    await _until(lambda: session.stats.held is not None)
    disconnect.set()
    await task
    assert out == [] and up.sent == [] and "served" not in (session.stats.held or {})


# --- exact sizing against llama-server ----------------------------------------------------


async def test_exact_prompt_tokens_applies_the_template_then_tokenizes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[str, dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append((request.url.path, body))
        if request.url.path.endswith("/apply-template"):
            return httpx.Response(200, json={"prompt": "<s>hi"})
        return httpx.Response(200, json={"tokens": [1, 2, 3]})

    real = httpx.AsyncClient
    monkeypatch.setattr(
        llm_route.httpx,
        "AsyncClient",
        lambda **k: real(transport=httpx.MockTransport(handler), **k),
    )
    payload = {"model": MODEL, "messages": [], "stream": True, "stream_options": {}}
    assert await llm_route.exact_prompt_tokens("http://llm:8080/v1", MODEL, payload) == 3
    assert seen[0] == (f"/upstream/{MODEL}/apply-template", {"model": MODEL, "messages": []})
    assert seen[1][0] == f"/upstream/{MODEL}/tokenize"
    assert seen[1][1]["content"] == "<s>hi"


async def test_exact_prompt_tokens_refuses_a_malformed_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/apply-template"):
            return httpx.Response(200, json={"prompt": "x"})
        return httpx.Response(200, json={"tokens": 5})

    real = httpx.AsyncClient
    monkeypatch.setattr(
        llm_route.httpx,
        "AsyncClient",
        lambda **k: real(transport=httpx.MockTransport(handler), **k),
    )
    with pytest.raises(ValueError):
        await llm_route.exact_prompt_tokens("http://llm:8080", MODEL, {})


async def test_exact_prompt_tokens_on_gufo_asks_its_own_chat_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Gufo 400s llama-server's `/tokenize` with `add_special: true`, so the template-then-
    # tokenize count held every Coder call there as `busy` for good.
    seen: list[tuple[str, dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json={"object": "response.input_tokens", "input_tokens": 7})

    real = httpx.AsyncClient
    monkeypatch.setattr(
        llm_route.httpx,
        "AsyncClient",
        lambda **k: real(transport=httpx.MockTransport(handler), **k),
    )
    monkeypatch.setattr(llm_route.local_catalog, "engine_of", lambda m: engines.GUFO)
    payload = {"model": MODEL, "messages": [], "stream": True, "stream_options": {}}
    assert await llm_route.exact_prompt_tokens("http://llm:8080/v1", MODEL, payload) == 7
    assert seen == [
        (f"/upstream/{MODEL}/v1/chat/completions/input_tokens", {"model": MODEL, "messages": []})
    ]


@pytest.mark.parametrize("count", [None, "7", True])
async def test_exact_prompt_tokens_on_gufo_refuses_a_malformed_count(
    monkeypatch: pytest.MonkeyPatch, count: object
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"input_tokens": count})

    real = httpx.AsyncClient
    monkeypatch.setattr(
        llm_route.httpx,
        "AsyncClient",
        lambda **k: real(transport=httpx.MockTransport(handler), **k),
    )
    monkeypatch.setattr(llm_route.local_catalog, "engine_of", lambda m: engines.GUFO)
    with pytest.raises(ValueError):
        await llm_route.exact_prompt_tokens("http://llm:8080", MODEL, {})


def _status_error(code: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "http://llm/tokenize")
    return httpx.HTTPStatusError(
        "refused", request=request, response=httpx.Response(code, request=request)
    )


@pytest.mark.parametrize("code", [400, 404, 501])
def test_an_engine_refusing_the_count_is_a_plain_error_not_a_hold(code: int) -> None:
    app, session, up = _app(tokens=_status_error(code))
    r = _client(app).post(URL, json=_body(), headers=AUTH)
    assert r.status_code == 409 and "x-coder-hold" not in r.headers
    assert r.json()["error"]["code"] == "count"
    assert up.sent == [] and session.stats.busy == 0


def test_an_engine_failing_the_count_on_its_side_is_still_held() -> None:
    app, session, up = _app(tokens=_status_error(503))
    r = _client(app).post(URL, json=_body(), headers=AUTH)
    assert r.status_code == 503 and r.headers["x-coder-hold"] == "busy"
    assert up.sent == [] and session.stats.busy == 1


def test_the_default_tokenizer_is_used_when_none_is_injected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def exact(url: str, model: str, payload: dict[str, Any]) -> int:
        return 10

    monkeypatch.setattr(llm_route, "exact_prompt_tokens", exact)
    app, _, up = _app()
    del app.state.coder_tokenizer
    assert _client(app).post(URL, json=_body(), headers=AUTH).status_code == 200
    assert up.sent


# --- slot placement and failures before the head -------------------------------------------


@pytest.mark.parametrize(
    "placer",
    [None, Placer(None), Placer(KvPoolBusyError("every slot is busy"))],
    ids=["unwired", "unpinned", "busy"],
)
def test_no_slot_is_busy_and_nothing_is_sent(placer: Placer | None) -> None:
    app, session, up = _app(placer=placer or False)
    r = _client(app).post(URL, json=_body(), headers=AUTH)
    assert r.status_code == 503 and r.headers["x-coder-hold"] == "busy"
    assert up.sent == [] and session.stats.busy == 1
    assert placer is None or placer.released == []


def test_an_unreachable_upstream_is_busy_and_frees_the_slot() -> None:
    up = Upstream([])
    up.enter_error = httpx.ConnectError("llama-swap is restarting")
    app, session, _ = _app(upstream=up)
    r = _client(app).post(URL, json=_body(), headers=AUTH)
    assert r.status_code == 503 and r.headers["x-coder-hold"] == "busy"
    assert session.stats.busy == 1 and app.state.kv_prefix.released == [(MODEL, 0)]
    assert not app.state.jcode_llm_swap_lock.locked()


def test_an_unexpected_failure_before_the_head_answers_502() -> None:
    up = Upstream([])
    up.enter_error = RuntimeError("boom")
    app, _, _ = _app(upstream=up)
    r = _client(app).post(URL, json=_body(), headers=AUTH)
    assert r.status_code == 502 and r.json()["error"]["code"] == "upstream"
    assert app.state.kv_prefix.released == [(MODEL, 0)]


# --- C2: a session's token, from `coder_sandboxes` -------------------------------------------

SESSION_TOKEN = "S" * 43
SESSION_AUTH = {"Authorization": f"Bearer {SESSION_TOKEN}"}


def _session_app(
    state: str = "running", turn: timedelta | None = timedelta(minutes=5)
) -> tuple[FastAPI, list[str]]:
    from jbrain.coder.sessions import TokenRow

    app, _, _ = _app(upstream=Upstream([b'{"choices": []}']))
    asked: list[str] = []
    until = datetime.now(UTC) + turn if turn is not None else None

    async def lookup(token: str) -> TokenRow | None:
        asked.append(token)
        if token != SESSION_TOKEN:
            return None
        return TokenRow(
            sid="sessionsid1", owner_id="o", model=MODEL, state=state, turn_open_until=until
        )

    app.state.coder_token_lookup = lookup
    return app, asked


def test_a_session_token_completes_inside_its_turn() -> None:
    app, asked = _session_app()
    client = _client(app)
    r = client.post(URL, json=_body(), headers=SESSION_AUTH)
    assert r.status_code == 200 and asked == [SESSION_TOKEN]
    session = app.state.coder_registry.session_for("sessionsid1", MODEL)
    assert session.stats.completions == 1
    data = client.get(MODELS, headers=SESSION_AUTH).json()["data"]
    assert [m["id"] for m in data] == [MODEL, "coder-small"]


@pytest.mark.parametrize("turn", [None, timedelta(seconds=-1)], ids=["no-turn", "past"])
def test_a_session_completion_outside_its_turn_is_refused_never_held(
    turn: timedelta | None,
) -> None:
    app, _ = _session_app(turn=turn)
    client = _client(app)
    r = client.post(URL, json=_body(), headers=SESSION_AUTH)
    assert r.status_code == 403 and "x-coder-hold" not in r.headers
    # Listing models is not a completion: it needs no turn.
    assert client.get(MODELS, headers=SESSION_AUTH).status_code == 200


def test_a_stopped_or_unknown_session_token_is_401() -> None:
    app, asked = _session_app(state="stopped")
    client = _client(app)
    assert client.get(MODELS, headers=SESSION_AUTH).status_code == 401
    assert client.get(MODELS, headers={"Authorization": "Bearer " + "Q" * 43}).status_code == 401
    # A malformed token never reaches the database.
    assert client.get(MODELS, headers={"Authorization": "Bearer short"}).status_code == 401
    assert asked == [SESSION_TOKEN, "Q" * 43]


def test_the_peer_fence_comes_before_the_session_lookup() -> None:
    app, asked = _session_app()
    r = TestClient(app, client=("10.230.0.1", 1)).get(MODELS, headers=SESSION_AUTH)
    assert r.status_code == 403 and asked == []


def test_the_gate_carries_the_row_s_network_mode_onto_the_session() -> None:
    from jbrain.coder.sessions import TokenRow

    app, _, _ = _app(upstream=Upstream([b'{"choices": []}']))
    rows = [("code", ("docs.example.org",)), ("off", ())]

    async def lookup(token: str) -> TokenRow | None:
        mode, hosts = rows[0]
        return TokenRow(
            sid="sessionsid1",
            owner_id="o",
            model=MODEL,
            state="running",
            turn_open_until=None,
            network_mode=mode,
            extra_hosts=hosts,
            repo_url="https://gitlab.example.com/a/b.git",
        )

    app.state.coder_token_lookup = lookup
    client = _client(app)
    assert client.get(MODELS, headers=SESSION_AUTH).status_code == 200
    session = app.state.coder_registry.session_for("sessionsid1", MODEL)
    assert (session.network_mode, session.extra_hosts) == ("code", ("docs.example.org",))
    assert session.repo_host == "gitlab.example.com"
    # A change on the row reaches the next call.
    rows.pop(0)
    client.get(MODELS, headers=SESSION_AUTH)
    assert (session.network_mode, session.extra_hosts) == ("off", ())


# --- C3: the runner's holds and budget, usage, and in-flight streams ----------------------


class _Runner:
    def __init__(self, hold: str | None = None, refuse: str | None = None) -> None:
        self.hold = hold
        self.refuse = refuse
        self.admitted: list[str] = []
        self.counted: list[str] = []
        self.usage: list[tuple[str, dict[str, Any]]] = []
        self.busy: list[str] = []
        self.steps: list[tuple[bool, bool]] = []

    def note_busy(self, sid: str) -> None:
        self.busy.append(sid)

    def hold_reason(self, sid: str) -> str | None:
        return self.hold

    def admit_completion(self, sid: str) -> str | None:
        self.admitted.append(sid)
        return self.refuse

    def count_completion(self, sid: str, *, small: bool = False, compaction: bool = False) -> None:
        self.counted.append(sid)
        self.steps.append((small, compaction))

    def on_usage(self, sid: str, usage: dict[str, Any]) -> None:
        self.usage.append((sid, usage))


@pytest.mark.parametrize("reason", ["update", "reattach"])
def test_a_held_session_s_completion_is_503_marked(reason: str) -> None:
    app, _ = _session_app()
    runner = _Runner(hold=reason)
    app.state.coder_runner = runner
    r = _client(app).post(URL, json=_body(), headers=SESSION_AUTH)
    assert r.status_code == 503 and r.headers["x-coder-hold"] == reason
    # A held completion is not charged to the turn's budget.
    assert runner.admitted == []


def test_a_completion_past_the_turn_s_budget_is_refused_never_held() -> None:
    app, _ = _session_app()
    app.state.coder_runner = _Runner(refuse="this turn has used its completion budget")
    r = _client(app).post(URL, json=_body(), headers=SESSION_AUTH)
    assert r.status_code == 403 and "x-coder-hold" not in r.headers
    assert "budget" in r.json()["detail"]


def test_a_session_s_usage_reaches_the_runner() -> None:
    body = {"choices": [], "usage": {"prompt_tokens": 70, "completion_tokens": 2}}
    app, _ = _session_app()
    app.state.jcode_llm_client_factory = Upstream([json.dumps(body).encode()]).factory
    runner = _Runner()
    app.state.coder_runner = runner
    assert _client(app).post(URL, json=_body(), headers=SESSION_AUTH).status_code == 200
    assert runner.admitted == ["sessionsid1"] and runner.counted == ["sessionsid1"]
    assert runner.usage[0][0] == "sessionsid1"
    assert runner.usage[0][1]["prompt_tokens"] == 70
    assert runner.steps == [(False, False)]


def test_a_compaction_call_is_told_to_the_runner_as_one() -> None:
    body = {"choices": [], "usage": {"prompt_tokens": 70, "completion_tokens": 2}}
    app, _ = _session_app()
    app.state.jcode_llm_client_factory = Upstream([json.dumps(body).encode()]).factory
    runner = _Runner()
    app.state.coder_runner = runner
    system = {"role": "system", "content": request_check.COMPACTION_SYSTEM}
    payload = {**_body(), "messages": [system, {"role": "user", "content": "summarize"}]}
    assert _client(app).post(URL, json=payload, headers=SESSION_AUTH).status_code == 200
    assert runner.steps == [(False, True)]
    # A subagent child's call runs beside the session's steps, never as one.
    child = {
        **SESSION_AUTH,
        "x-opencode-session-id": "ses_child",
        "x-opencode-parent-session-id": "ses_root",
    }
    app.state.jcode_llm_client_factory = Upstream([json.dumps(body).encode()]).factory
    assert _client(app).post(URL, json=_body(), headers=child).status_code == 200
    assert runner.steps[-1] == (True, False)


def test_a_completion_the_model_server_answers_busy_is_not_charged() -> None:
    app, _ = _session_app()
    app.state.jcode_llm_client_factory = Upstream([b"{}"], status=503).factory
    runner = _Runner()
    app.state.coder_runner = runner
    r = _client(app).post(URL, json=_body(), headers=SESSION_AUTH)
    assert r.status_code == 503 and r.headers["x-coder-hold"] == "busy"
    assert runner.admitted == ["sessionsid1"] and runner.counted == []
    # Told to the runner, so the owner's screen can show the turn waiting for the model.
    assert runner.busy == ["sessionsid1"]


async def test_an_abandoned_stream_is_charged_when_it_started() -> None:
    # The sandbox leaving mid-stream never reaches the usage at the end; the charge was
    # taken as the model began answering.
    app, _ = _session_app()
    up = Upstream([b'data: {"choices":[]}\n\n'])
    up.hang = asyncio.Event()
    app.state.jcode_llm_client_factory = up.factory
    runner = _Runner()
    app.state.coder_runner = runner
    transport = httpx.ASGITransport(app=app, client=GW)
    async with httpx.AsyncClient(transport=transport, base_url="http://api") as client:
        request = asyncio.create_task(
            client.post(URL, json=_body(stream=True), headers=SESSION_AUTH, timeout=10)
        )
        for _ in range(200):
            if runner.counted:
                break
            await asyncio.sleep(0.01)
        request.cancel()
        with contextlib.suppress(BaseException):
            await request
    assert runner.counted == ["sessionsid1"] and runner.usage == []


def test_the_smoke_is_never_held_or_budgeted() -> None:
    app, _, _ = _app()
    runner = _Runner(hold="update", refuse="no")
    app.state.coder_runner = runner
    assert _client(app).post(URL, json=_body(), headers=AUTH).status_code == 200
    assert runner.admitted == []


@pytest.mark.parametrize(
    ("host", "ok"),
    [
        ("127.0.0.1", True),
        ("::1", True),
        ("10.230.0.40", False),
        ("172.18.0.5", False),
        ("testclient", False),
    ],
)
def test_the_in_flight_count_answers_loopback_only(host: str, ok: bool) -> None:
    app, _, _ = _app()
    r = TestClient(app, client=(host, 1)).get("/api/coder/llm/inflight")
    assert (r.status_code == 200) is ok, r.text
    assert not llm_route.loopback(None)


async def test_in_flight_streams_are_counted_and_abortable() -> None:
    app, _, up = _app(upstream=Upstream([b'data: {"choices":[]}\n\n']))
    up.hang = asyncio.Event()
    reg = app.state.coder_registry
    transport = httpx.ASGITransport(app=app, client=GW)
    local = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 1)), base_url="http://api"
    )
    async with (
        httpx.AsyncClient(transport=transport, base_url="http://api") as client,
        local,
    ):
        # Only the api itself reads the count; a gateway peer is told nothing is there.
        assert (await client.get("/api/coder/llm/inflight")).status_code == 404
        assert (await local.get("/api/coder/llm/inflight")).json() == {"streams": 0}
        request = asyncio.create_task(
            client.post(URL, json=_body(stream=True), headers=AUTH, timeout=10)
        )
        for _ in range(200):
            if reg.inflight:
                break
            await asyncio.sleep(0.01)
        assert (await local.get("/api/coder/llm/inflight")).json() == {"streams": 1}
        # A turn's close aborts its completions from the api side.
        assert reg.abort_streams("abcdefghijk") == 1
        with contextlib.suppress(Exception):
            await asyncio.wait_for(request, 5)
        for _ in range(200):
            if not reg.inflight:
                break
            await asyncio.sleep(0.01)
        assert reg.inflight == 0 and reg.streams == {}
    assert not app.state.jcode_llm_swap_lock.locked()


# --- C6b: a desktop session's tools ---------------------------------------------------------


@pytest.mark.parametrize("desktop", [True, False])
def test_the_desktop_tools_pass_only_for_a_desktop_session(desktop: bool) -> None:
    from jbrain.coder.request_check import DESKTOP_TOOLS_FILE, recorded_tools
    from jbrain.coder.sessions import TokenRow

    app, _, _ = _app(upstream=Upstream([b'{"choices": []}']))

    async def lookup(token: str) -> TokenRow | None:
        return TokenRow(
            sid="sessionsid1",
            owner_id="o",
            model=MODEL,
            state="running",
            turn_open_until=datetime.now(UTC) + timedelta(minutes=5),
            desktop=desktop,
        )

    app.state.coder_token_lookup = lookup
    schema = json.loads(recorded_tools(DESKTOP_TOOLS_FILE)["desktop_click"])
    tool = {
        "type": "function",
        "function": {"name": "desktop_click", "description": "Click.", "parameters": schema},
    }
    r = _client(app).post(URL, json=_body(tools=[tool]), headers=SESSION_AUTH)
    assert r.status_code == (200 if desktop else 400)
    session = app.state.coder_registry.session_for("sessionsid1", MODEL)
    assert session.desktop is desktop


# --- replaying the model's own thinking --------------------------------------------------


def _reasoned() -> dict[str, Any]:
    return _body(
        messages=[
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "ok", "reasoning_content": "think"},
            {"role": "user", "content": "more"},
        ]
    )


def test_the_route_keeps_the_sessions_thinking_in_its_prompt() -> None:
    app, _, up = _app()
    _client(app).post(URL, json=_reasoned(), headers=AUTH)
    sent = up.sent[0]
    assert sent["chat_template_kwargs"]["preserve_thinking"] is True
    assert sent["messages"][1]["reasoning_content"] == "think"


def test_apply_replay_honors_the_owner_toggle_and_the_template_gate() -> None:
    engine = local_catalog.engine_of(MODEL)
    on = {"chat_template_kwargs": {"enable_thinking": True}, "messages": []}
    apply_replay(on, EngineEfforts(), MODEL)
    assert on["chat_template_kwargs"] == {"enable_thinking": True, "preserve_thinking": True}
    unwired: dict[str, Any] = {"chat_template_kwargs": "junk"}
    apply_replay(unwired, None, MODEL)
    assert unwired["chat_template_kwargs"] == {"preserve_thinking": True}

    def stripped(efforts: EngineEfforts | None, served: str) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "messages": ["odd", {"role": "assistant", "content": "", "reasoning_content": "x"}]
        }
        apply_replay(payload, efforts, served)
        return payload

    off = stripped(EngineEfforts(replay_off=frozenset({engine})), MODEL)
    assert off["messages"][1] == {"role": "assistant", "content": ""}
    assert "chat_template_kwargs" not in off
    # A template that cannot render a replayed trace never gets one, toggle on or not.
    assert "reasoning_content" not in stripped(EngineEfforts(), "qwen3.5-4b")["messages"][1]


def test_a_completion_is_listed_on_box_vitals_with_the_timings_the_sandbox_never_sees(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Coder's calls were missing from the vitals page entirely. The row opens as the request
    goes upstream and reads the engine's timings off the bytes before the scrub."""
    from contextlib import asynccontextmanager

    from jbrain import model_calls

    seen: list[dict[str, Any]] = []
    outcome: dict[str, Any] = {}

    @asynccontextmanager
    async def fake_track(caller: str, label: str, **kw: Any) -> AsyncIterator[model_calls.Call]:
        seen.append({"caller": caller, **kw})
        yield model_calls.Call(outcome)

    monkeypatch.setattr(model_calls, "track", fake_track)
    chunks = [
        b'data: {"choices":[{"delta":{"content":"he"}}]}\n\n',
        b'data: {"choices":[],"usage":{"prompt_tokens":1000,"completion_tokens":5},'
        b'"timings":{"cache_n":900,"prompt_ms":30.0,"predicted_ms":100.0}}\n\n',
    ]
    app, _, _ = _app(upstream=Upstream(chunks))
    r = _client(app).post(URL, json=_body(stream=True), headers=AUTH)
    assert r.status_code == 200 and "prompt_ms" not in r.text
    (row,) = seen
    assert (row["caller"], row["kind"], row["ref"]) == ("code", "Coder", "coder:abcdefghijk")
    assert (outcome["input_tokens"], outcome["output_tokens"], outcome["prompt_ms"]) == (
        1000,
        5,
        30.0,
    )


# --- C6b: a desktop session's screenshots ----------------------------------------------------

SHOT = b"\x89PNG\r\n\x1a\nsandbox-bytes"
CLEAN = b"\x89PNG\r\n\x1a\nsupervisor-bytes"


def _shot_body(*shots: bytes) -> dict[str, Any]:
    import base64

    parts: list[dict[str, Any]] = [{"type": "text", "text": "Attached media from tool result:"}]
    for shot in shots:
        url = "data:image/png;base64," + base64.b64encode(shot).decode()
        parts.append({"type": "image_url", "image_url": {"url": url}})
    return _body(messages=[{"role": "user", "content": "look"}, {"role": "user", "content": parts}])


def _desktop_app(
    answer: bytes | Exception = CLEAN, *, desktop: bool = True
) -> tuple[FastAPI, CoderSession, Upstream, list[bytes], list[dict[str, Any]]]:
    app, session, up = _app()
    session.desktop = desktop
    seen: list[bytes] = []
    counted: list[dict[str, Any]] = []

    async def reencode(png: bytes) -> bytes:
        seen.append(png)
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def tokenizer(model: str, payload: dict[str, Any]) -> int:
        counted.append(payload)
        return 1000

    app.state.coder_reencode = reencode
    app.state.coder_tokenizer = tokenizer
    return app, session, up, seen, counted


def _sent_parts(up: Upstream) -> list[dict[str, Any]]:
    return up.sent[-1]["messages"][1]["content"]


@pytest.mark.parametrize("desktop", [True, False])
def test_an_image_reaches_the_model_only_as_the_supervisor_s_png(desktop: bool) -> None:
    # A desktop's screenshot, or (in any session) an image the owner attached.
    import base64

    app, session, up, seen, counted = _desktop_app(desktop=desktop)
    r = _client(app).post(URL, json=_shot_body(SHOT), headers=AUTH)
    assert r.status_code == 200 and seen == [SHOT]
    url = _sent_parts(up)[1]["image_url"]["url"]
    assert url == "data:image/png;base64," + base64.b64encode(CLEAN).decode()
    # The template and tokenizer get a marker in its place, and the image its ceiling.
    assert counted[0]["messages"][1]["content"][1] == {"type": "text", "text": "[image]"}
    assert "image_url" not in json.dumps(counted)
    assert session.stats.image_refusals == 0


def test_each_image_is_sized_at_its_ceiling(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(local_catalog, "VISION_MAX_IMAGE_TOKENS", 10**9)
    app, _, up, _, _ = _desktop_app()
    r = _client(app).post(URL, json=_shot_body(SHOT), headers=AUTH)
    assert r.status_code == 400 and r.json()["error"]["code"] == "context_length"
    assert up.sent == []


def test_each_screenshot_is_reencoded_once() -> None:
    app, session, up, seen, _ = _desktop_app()
    client = _client(app)
    assert client.post(URL, json=_shot_body(SHOT), headers=AUTH).status_code == 200
    assert client.post(URL, json=_shot_body(SHOT), headers=AUTH).status_code == 200
    assert seen == [SHOT] and len(up.sent) == 2


def test_new_images_past_the_session_s_budget_become_text_until_a_minute_passes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(llm_route, "REENCODES_PER_MINUTE", 2)
    clock = [1000.0]
    monkeypatch.setattr(llm_route.time, "monotonic", lambda: clock[0])
    app, session, up, seen, _ = _desktop_app(desktop=False)
    client = _client(app)
    assert (
        client.post(URL, json=_shot_body(SHOT + b"0", SHOT + b"1"), headers=AUTH).status_code == 200
    )
    # Cached answers cost nothing; a third new image waits, as text, and is not kept.
    assert (
        client.post(URL, json=_shot_body(SHOT + b"0", SHOT + b"2"), headers=AUTH).status_code == 200
    )
    assert len(seen) == 2 and _sent_parts(up)[1]["type"] == "image_url"
    rate = llm_route.REFUSED_IMAGE_TEXT.format(reason=llm_route.RATE_REASON)
    assert _sent_parts(up)[2] == {"type": "text", "text": rate}
    clock[0] += 61
    assert client.post(URL, json=_shot_body(SHOT + b"2"), headers=AUTH).status_code == 200
    assert seen[-1] == SHOT + b"2" and len(session.reencodes) == 1


def test_the_cache_keeps_the_most_recently_used(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm_route, "SCREENSHOT_CACHE", 2)
    app, session, _, seen, _ = _desktop_app()
    client = _client(app)
    client.post(URL, json=_shot_body(SHOT + b"0"), headers=AUTH)
    client.post(URL, json=_shot_body(SHOT + b"1"), headers=AUTH)
    client.post(URL, json=_shot_body(SHOT + b"0"), headers=AUTH)  # a hit: now newest
    client.post(URL, json=_shot_body(SHOT + b"2"), headers=AUTH)  # evicts "1"
    assert len(session.screenshots) == 2 and len(seen) == 3
    client.post(URL, json=_shot_body(SHOT + b"0"), headers=AUTH)
    assert len(seen) == 3
    client.post(URL, json=_shot_body(SHOT + b"1"), headers=AUTH)
    assert len(seen) == 4


def test_the_cache_is_bounded_by_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm_route, "SCREENSHOT_CACHE_BYTES", 100)
    app, session, _, _, _ = _desktop_app(b"\x89PNG" + b"x" * 60)
    client = _client(app)
    client.post(URL, json=_shot_body(SHOT + b"0"), headers=AUTH)
    client.post(URL, json=_shot_body(SHOT + b"1"), headers=AUTH)
    # Each answer is ~110 bytes as a data URL: only the newest is kept, never none.
    assert len(session.screenshots) == 1


def test_a_desktop_session_takes_a_larger_body() -> None:
    from jbrain.coder.request_check import DESKTOP_LLM_BODY_CAP, LLM_BODY_CAP

    app, session, _, _, _ = _desktop_app()
    big = _body(messages=[{"role": "user", "content": "x" * (LLM_BODY_CAP + 10)}])
    client = _client(app)
    assert client.post(URL, json=big, headers=AUTH).status_code == 200
    session.desktop = False
    assert client.post(URL, json=big, headers=AUTH).status_code == 413
    session.desktop = True
    huge = _body(messages=[{"role": "user", "content": "x" * (DESKTOP_LLM_BODY_CAP + 10)}])
    assert client.post(URL, json=huge, headers=AUTH).status_code == 413


def test_a_refused_screenshot_becomes_text_and_is_counted() -> None:
    from jbrain.coder.supervisor import CoderSupervisorError

    app, session, up, seen, _ = _desktop_app(CoderSupervisorError(422, "supervisor: not a PNG"))
    client = _client(app)
    r = client.post(URL, json=_shot_body(SHOT), headers=AUTH)
    assert r.status_code == 200
    assert _sent_parts(up)[1] == {"type": "text", "text": "[an image left out: not a PNG]"}
    assert session.stats.image_refusals == 1
    # The refusal is kept: the resent history never asks the supervisor again.
    assert client.post(URL, json=_shot_body(SHOT), headers=AUTH).status_code == 200
    assert seen == [SHOT] and _sent_parts(up)[1]["type"] == "text"


def test_a_docker_failure_is_text_never_a_hold() -> None:
    from jbrain.coder.supervisor import CoderSupervisorError

    app, session, up, _, _ = _desktop_app(CoderSupervisorError(502, "supervisor: could not start"))
    client = _client(app)
    r = client.post(URL, json=_shot_body(SHOT), headers=AUTH)
    assert r.status_code == 200 and "could not start" in _sent_parts(up)[1]["text"]
    # Not kept: a failure that may not repeat is asked again on the next call.
    assert session.screenshots == {}


@pytest.mark.parametrize("status", [503, 504])
def test_a_busy_or_unreachable_decoder_holds_the_call(status: int) -> None:
    from jbrain.coder.supervisor import CoderSupervisorError

    app, session, up, _, _ = _desktop_app(CoderSupervisorError(status, "supervisor: busy"))
    r = _client(app).post(URL, json=_shot_body(SHOT), headers=AUTH)
    assert r.status_code == 503 and r.headers[llm_route.HOLD_HEADER] == "busy"
    assert r.json()["error"]["code"] == "busy" and up.sent == []
    assert session.stats.busy == 1


def test_an_unwired_decoder_holds_the_call() -> None:
    app, _, up, _, _ = _desktop_app()
    del app.state.coder_reencode
    r = _client(app).post(URL, json=_shot_body(SHOT), headers=AUTH)
    assert r.status_code == 503 and up.sent == []


def test_a_model_without_vision_never_sees_or_decodes_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(local_catalog, "supports_vision", lambda served: False)
    app, session, up, seen, _ = _desktop_app()
    r = _client(app).post(URL, json=_shot_body(SHOT), headers=AUTH)
    assert r.status_code == 200 and seen == []
    assert "cannot see images" in _sent_parts(up)[1]["text"]
    assert session.stats.image_refusals == 1


def test_other_images_are_counted_as_refusals() -> None:
    app, session, up, seen, _ = _desktop_app()
    body = _shot_body()
    body["messages"][1]["content"].append(
        {"type": "image_url", "image_url": {"url": "http://192.168.1.1/x.png"}}
    )
    r = _client(app).post(URL, json=body, headers=AUTH)
    assert r.status_code == 200 and seen == [] and session.stats.image_refusals == 1


def test_the_default_decoder_is_the_supervisor() -> None:
    from jbrain.coder import supervisor as coder_sup

    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, content=CLEAN, headers={"content-type": "image/png"})

    app, _, up, _, _ = _desktop_app()
    del app.state.coder_reencode
    sup = httpx.AsyncClient(base_url="http://sup", transport=httpx.MockTransport(handler))
    app.state.coder_deps = SimpleNamespace(supervisor=sup, token="sup-token")
    r = _client(app).post(URL, json=_shot_body(SHOT), headers=AUTH)
    assert r.status_code == 200 and calls[0].content == SHOT
    assert calls[0].url.path == "/coder/reencode"
    assert calls[0].headers["authorization"] == "Bearer sup-token"
    assert calls[0].extensions["timeout"]["read"] == coder_sup.REENCODE_TIMEOUT_S


@pytest.mark.parametrize(
    "response,status",
    [
        (httpx.Response(200, content=b"x", headers={"content-type": "text/plain"}), 502),
        (httpx.Response(413, json={"detail": "too big"}), 422),
        (httpx.Response(422, json={"detail": "not a PNG"}), 422),
        (httpx.Response(503, json={"detail": "busy"}), 503),
        (httpx.Response(500, text="boom"), 502),
    ],
)
async def test_the_supervisor_client_maps_its_answers(
    response: httpx.Response, status: int
) -> None:
    from jbrain.coder import supervisor as coder_sup

    client = httpx.AsyncClient(
        base_url="http://sup", transport=httpx.MockTransport(lambda r: response)
    )
    with pytest.raises(coder_sup.CoderSupervisorError) as info:
        await coder_sup.reencode(client, "t", SHOT)
    assert info.value.status == status


async def test_an_unreachable_supervisor_is_504() -> None:
    from jbrain.coder import supervisor as coder_sup

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    client = httpx.AsyncClient(base_url="http://sup", transport=httpx.MockTransport(down))
    with pytest.raises(coder_sup.CoderSupervisorError) as info:
        await coder_sup.reencode(client, "t", SHOT)
    assert info.value.status == 504


# --- an engine that floats sessions (Gufo, GUFO_ENGINE_PLAN G2) ------------------------------


def _floating(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm_route.local_catalog, "pins_slots", lambda m: False)


def test_a_floating_engine_is_sent_unpinned_with_no_guard_or_placer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _floating(monkeypatch)
    app, _, up = _app(guard=False, placer=False)
    r = _client(app).post(URL, json=_body(max_tokens=10**9, id_slot=3), headers=AUTH)
    assert r.status_code == 200
    sent = up.sent[0]
    assert "id_slot" not in sent
    assert sent["max_tokens"] <= 32_768
    assert not app.state.jcode_llm_swap_lock.locked()


def test_a_floating_engine_still_holds_the_jcode_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    _floating(monkeypatch)
    app, _, up = _app(guard=False, placer=False, tokens=POOL.cap(JCODE_ROLE))
    r = _client(app).post(URL, json=_body(), headers=AUTH)
    assert r.status_code == 400 and r.json()["error"]["code"] == "context_length"
    assert up.sent == []
