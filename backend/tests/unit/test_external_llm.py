"""External-LLM sessions: the owner CRUD + the token-gated public proxy.

The service contract (mint binds a secret, the on/off toggle and revoke fail auth
closed, usage accrues) runs against the fake repo; the proxy's security gates
(bad/disabled token → 401, coder not loaded → 503) and a metered happy path run
against the real app with the upstream gateway faked.
"""

import asyncio
import json
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jbrain.api import external_llm
from jbrain.auth import service as auth_service
from jbrain.config import Settings
from jbrain.llm.kv_pool_guard import KvPoolGuard
from jbrain.llm.slot_roles import FLASH_NEXT_POOL, SlotRole
from jbrain.main import create_app
from tests.unit.fakes import FakeAuthRepo, FakeSettingsStore, FakeSlotPlacer

pytestmark = pytest.mark.usefixtures("legacy_models", "legacy_engines")

_DB = "postgresql+asyncpg://nobody@localhost:1/none"
_COOKIE = "jbrain_session"


# --- service contract (fake repo) ---


@pytest.mark.asyncio
async def test_mint_then_authenticate_and_meter() -> None:
    repo = FakeAuthRepo()
    key, record = await auth_service.mint_external_llm(repo, "Sarah's box", ttl_hours=None)
    assert key and record.label == "Sarah's box" and record.enabled
    assert record.expires_at is None  # None ttl = long-lived

    principal = await auth_service.authenticate_external_llm(repo, key)
    assert principal is not None and principal.kind == "external_llm"

    await auth_service.record_external_usage(repo, record.id, 120, 45)
    await auth_service.record_external_usage(repo, record.id, 30, 5)
    listed = {s.id: s for s in await repo.list_external_llm()}[record.id]
    assert (listed.in_tokens, listed.out_tokens, listed.requests) == (150, 50, 2)


@pytest.mark.asyncio
async def test_off_toggle_and_revoke_fail_auth_closed() -> None:
    repo = FakeAuthRepo()
    key, record = await auth_service.mint_external_llm(repo, "x", ttl_hours=None)
    assert await auth_service.authenticate_external_llm(repo, key) is not None

    # Toggle OFF → auth fails; toggle back ON → auth works again.
    assert await repo.set_external_llm_enabled(record.id, False) is True
    assert await auth_service.authenticate_external_llm(repo, key) is None
    assert await repo.set_external_llm_enabled(record.id, True) is True
    assert await auth_service.authenticate_external_llm(repo, key) is not None

    # Revoke → permanently dead.
    assert await repo.revoke_external_llm(record.id) is True
    assert await auth_service.authenticate_external_llm(repo, key) is None
    assert record.id not in {s.id for s in await repo.list_external_llm()}


@pytest.mark.asyncio
async def test_wrong_kind_key_never_authenticates_as_external() -> None:
    repo = FakeAuthRepo()
    owner_key = await auth_service.rotate_owner_key(repo)
    assert await auth_service.authenticate_external_llm(repo, owner_key) is None
    assert await auth_service.authenticate_external_llm(repo, "") is None


# --- the usage parser (pure) ---


def test_usage_from_chunks_parses_openai_json_and_sse() -> None:
    # Non-streaming: a single JSON object with a top-level OpenAI usage.
    whole = b'{"choices":[],"usage":{"prompt_tokens":33,"completion_tokens":99}}'
    assert external_llm._usage_from_chunks([whole]) == (33, 99)

    # Streaming: OpenAI carries the full usage on the final chunk (include_usage).
    sse = (
        b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n'
        b'data: {"choices":[],"usage":{"prompt_tokens":12,"completion_tokens":34}}\n\n'
        b"data: [DONE]\n\n"
    )
    assert external_llm._usage_from_chunks([sse]) == (12, 34)
    assert external_llm._usage_from_chunks([b"not json"]) == (0, 0)


# --- routes (real app, faked upstream) ---


class _FakeGateway:
    def __init__(self, resident: set[str]) -> None:
        self._resident = resident

    async def running(self) -> set[str]:
        return self._resident


@pytest.fixture
def app_repo() -> Iterator[tuple[FastAPI, FakeAuthRepo]]:
    app = create_app(
        Settings(
            secure_cookies=False,
            database_url=_DB,
            session_cookie=_COOKIE,
            jcode_model="qwen3.5-4b",
            local_llm_url="http://gw:8080/v1",
            jcode_gateway_token="sk-test",
            public_base_url="https://box.example",
        )
    )
    repo = FakeAuthRepo()
    with TestClient(app):
        app.state.auth_repo = repo
        app.state.local_gateway = _FakeGateway({"qwen3.5-4b"})
        yield app, repo


def _owner(app: FastAPI, repo: FakeAuthRepo) -> TestClient:
    client = TestClient(app)
    key = asyncio.run(auth_service.rotate_owner_key(repo))
    assert (
        client.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
    ).status_code == 204
    return client


def test_owner_mint_list_toggle_revoke(app_repo: tuple[FastAPI, FakeAuthRepo]) -> None:
    app, repo = app_repo
    owner = _owner(app, repo)
    minted = owner.post("/api/jcode/external", json={"label": "Remote"}).json()
    assert minted["token"] and minted["url"] == f"https://box.example/api/ext/llm/{minted['id']}"
    sid = minted["id"]

    listed = owner.get("/api/jcode/external").json()
    assert [s["id"] for s in listed] == [sid] and listed[0]["enabled"] is True
    assert "token" not in listed[0]

    assert (
        owner.post(f"/api/jcode/external/{sid}/enabled", json={"enabled": False}).status_code == 200
    )
    assert owner.get("/api/jcode/external").json()[0]["enabled"] is False
    assert owner.delete(f"/api/jcode/external/{sid}").status_code == 204
    assert owner.get("/api/jcode/external").json() == []


def test_management_is_owner_only(app_repo: tuple[FastAPI, FakeAuthRepo]) -> None:
    app, _ = app_repo
    anon = TestClient(app)
    assert anon.post("/api/jcode/external", json={}).status_code == 401
    assert anon.get("/api/jcode/external").status_code == 401


def test_proxy_rejects_bad_or_disabled_token(app_repo: tuple[FastAPI, FakeAuthRepo]) -> None:
    app, repo = app_repo
    owner = _owner(app, repo)
    sid = owner.post("/api/jcode/external", json={}).json()["id"]
    caller = TestClient(app)

    # No / wrong token → 401.
    body = {"model": "ignored", "messages": []}
    assert caller.post(f"/api/ext/llm/{sid}/v1/chat/completions", json=body).status_code == 401
    bad = {"Authorization": "Bearer nope"}
    assert (
        caller.post(f"/api/ext/llm/{sid}/v1/chat/completions", json=body, headers=bad).status_code
        == 401
    )


def test_proxy_503_when_coder_not_loaded(app_repo: tuple[FastAPI, FakeAuthRepo]) -> None:
    app, repo = app_repo
    owner = _owner(app, repo)
    minted = owner.post("/api/jcode/external", json={}).json()
    app.state.local_gateway = _FakeGateway(set())  # nothing resident
    caller = TestClient(app)
    auth = {"Authorization": f"Bearer {minted['token']}"}
    r = caller.post(
        f"/api/ext/llm/{minted['id']}/v1/chat/completions", json={"messages": []}, headers=auth
    )
    assert r.status_code == 503


def test_openai_chat_completions_forwards_pins_and_meters(
    app_repo: tuple[FastAPI, FakeAuthRepo], monkeypatch: pytest.MonkeyPatch
) -> None:
    app, repo = app_repo
    owner = _owner(app, repo)
    minted = owner.post("/api/jcode/external", json={}).json()
    sent: dict[str, object] = {}

    # Fake the upstream gateway: capture the base URL, forwarded path + body, and return a
    # usage-bearing OpenAI JSON. No auth header is forwarded — the gateway is unauthed.
    class _FakeStream:
        def __init__(self, path: str, payload: object) -> None:
            sent["path"] = path
            sent["payload"] = payload

        async def __aenter__(self) -> "_FakeStream":
            return self

        async def __aexit__(self, *a: object) -> None:
            return None

        async def aiter_raw(self):  # noqa: ANN202
            yield b'{"choices":[],"usage":{"prompt_tokens":40,"completion_tokens":60}}'

    class _FakeClient:
        def __init__(self, *a: object, base_url: str = "", **k: object) -> None:
            self.base_url = base_url

        def stream(self, _method: str, path: str, *, json: object):  # noqa: ANN202
            # Recorded by the client that streams: the patch is on httpx itself, so the app's
            # background pollers build this fake too, and the last one built won.
            sent["base_url"] = self.base_url
            return _FakeStream(path, json)

        async def aclose(self) -> None:
            return None

    monkeypatch.setattr(external_llm.httpx, "AsyncClient", _FakeClient)
    caller = TestClient(app)
    auth = {"Authorization": f"Bearer {minted['token']}"}
    r = caller.post(
        f"/api/ext/llm/{minted['id']}/v1/chat/completions",
        json={"model": "gpt-whatever", "messages": [{"role": "user", "content": "hi"}]},
        headers=auth,
    )
    assert r.status_code == 200
    # Forwarded straight to the gateway's OpenAI endpoint, pinned to the on-box coder.
    assert sent["base_url"] == "http://gw:8080/v1"
    assert sent["path"] == "/chat/completions"
    assert sent["payload"]["model"] == "qwen3.5-4b"  # type: ignore[index]
    assert "id_slot" not in sent["payload"]  # type: ignore[operator]  # no pool, no pin
    # OpenAI-shaped usage was metered onto the session.
    listed = owner.get("/api/jcode/external").json()[0]
    assert (listed["in_tokens"], listed["out_tokens"], listed["requests"]) == (40, 60, 1)


def test_a_session_cut_on_a_loop_is_still_metered(
    app_repo: tuple[FastAPI, FakeAuthRepo], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review of #2435: a stream cut on a loop never reaches the gateway's usage chunk, and the
    burn is the largest exactly then, so it is billed from what was written."""
    app, repo = app_repo
    owner = _owner(app, repo)
    minted = owner.post("/api/jcode/external", json={}).json()
    delta = b'data: {"choices":[{"delta":{"content":"Let me check the star once more. "}}]}\n\n'

    class _Looping:
        async def __aenter__(self) -> "_Looping":
            return self

        async def __aexit__(self, *a: object) -> None:
            return None

        async def aiter_raw(self):  # noqa: ANN202
            for _ in range(2_000):
                yield delta

    class _Client:
        def __init__(self, *a: object, **k: object) -> None:
            pass

        def stream(self, _method: str, _path: str, *, json: object):  # noqa: ANN202
            return _Looping()

        async def aclose(self) -> None:
            return None

    monkeypatch.setattr(external_llm.httpx, "AsyncClient", _Client)
    r = TestClient(app).post(
        f"/api/ext/llm/{minted['id']}/v1/chat/completions",
        json={"stream": True, "messages": [{"role": "user", "content": "hi"}]},
        headers={"Authorization": f"Bearer {minted['token']}"},
    )
    assert r.status_code == 200 and r.text.endswith("data: [DONE]\n\n")
    listed = owner.get("/api/jcode/external").json()[0]
    assert listed["in_tokens"] > 0 and listed["out_tokens"] > 1_000


def _pooled_proxy(app: FastAPI, monkeypatch: pytest.MonkeyPatch, sent: dict[str, object]) -> None:
    class _Stream:
        async def __aenter__(self) -> "_Stream":
            return self

        async def __aexit__(self, *a: object) -> None:
            return None

        async def aiter_raw(self):  # noqa: ANN202
            yield b"{}"

    class _Client:
        def __init__(self, *a: object, **k: object) -> None:
            pass

        def stream(self, _method: str, _path: str, *, json: object):  # noqa: ANN202
            sent["payload"] = dict(json)  # type: ignore[call-overload]
            return _Stream()

        async def aclose(self) -> None:
            return None

    monkeypatch.setattr(external_llm.httpx, "AsyncClient", _Client)
    monkeypatch.setattr(external_llm.local_catalog, "pool_of", lambda _m: FLASH_NEXT_POOL)
    monkeypatch.setattr(
        "jbrain.llm.openai_slot_fit.local_catalog.pool_of", lambda _m: FLASH_NEXT_POOL
    )
    # No live /slots to read here: without a guard the call is pinned straight to the slot
    # the placer chose.
    app.state.kv_pool_guard = None
    placer = FakeSlotPlacer(slot=5)
    app.state.kv_prefix = placer
    sent["placer"] = placer


def test_a_pooled_coder_is_pinned_to_the_jcode_slot_and_never_the_callers(
    app_repo: tuple[FastAPI, FakeAuthRepo], monkeypatch: pytest.MonkeyPatch
) -> None:
    # A remote coder is jcode traffic: on a pooled model it takes the jcode slot whatever the
    # caller asked for, and the knobs that pick a slot or multiply its size never reach it.
    app, repo = app_repo
    minted = _owner(app, repo).post("/api/jcode/external", json={}).json()
    sent: dict[str, object] = {}
    _pooled_proxy(app, monkeypatch, sent)
    body: dict[str, object] = {
        "messages": [{"role": "user", "content": "hi"}],
        "id_slot": 0,
        "slot_id": 0,
        "n_predict": -1,
        "n": 3,
        "n_cmpl": 3,
    }
    r = TestClient(app).post(
        f"/api/ext/llm/{minted['id']}/v1/chat/completions",
        json=body,
        headers={"Authorization": f"Bearer {minted['token']}"},
    )
    assert r.status_code == 200
    payload = sent["payload"]
    assert isinstance(payload, dict)
    assert payload["id_slot"] == 5
    placer = sent["placer"]
    assert isinstance(placer, FakeSlotPlacer)
    assert placer.placed[0][1] is SlotRole.JCODE and placer.released
    assert 0 < payload["max_tokens"] <= FLASH_NEXT_POOL.cap(SlotRole.JCODE)
    assert not {"slot_id", "n_predict", "n", "n_cmpl"} & payload.keys()


def test_a_prompt_over_the_jcode_cap_is_an_openai_context_error(
    app_repo: tuple[FastAPI, FakeAuthRepo], monkeypatch: pytest.MonkeyPatch
) -> None:
    app, repo = app_repo
    minted = _owner(app, repo).post("/api/jcode/external", json={}).json()
    sent: dict[str, object] = {}
    _pooled_proxy(app, monkeypatch, sent)
    huge = "word " * (FLASH_NEXT_POOL.cap(SlotRole.JCODE) * 2)
    r = TestClient(app).post(
        f"/api/ext/llm/{minted['id']}/v1/chat/completions",
        json={"messages": [{"role": "user", "content": huge}]},
        headers={"Authorization": f"Bearer {minted['token']}"},
    )
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "context_length_exceeded"
    assert "payload" not in sent


def test_a_busy_pool_streams_an_openai_error_then_done(
    app_repo: tuple[FastAPI, FakeAuthRepo], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The 200 is already out when the guard gives up, so the reason rides in the stream
    # rather than the client seeing it cut with nothing said.
    app, repo = app_repo
    minted = _owner(app, repo).post("/api/jcode/external", json={}).json()
    sent: dict[str, object] = {}
    _pooled_proxy(app, monkeypatch, sent)

    async def full(model: str) -> list[dict[str, object]]:
        return [
            {
                "id": i,
                "is_processing": i != 4,
                "n_prompt_tokens": 0 if i == 4 else 200_000,
                "next_token": [{"n_remain": -1, "n_decoded": 1}],
            }
            for i in range(FLASH_NEXT_POOL.n_slots)
        ]

    async def erase(model: str, slot: int) -> bool:
        raise AssertionError("busy slots are never erased")

    app.state.kv_pool_guard = KvPoolGuard(full, erase, wait_s=0.0)
    r = TestClient(app).post(
        f"/api/ext/llm/{minted['id']}/v1/chat/completions",
        json={"messages": [{"role": "user", "content": "hi"}], "stream": True},
        headers={"Authorization": f"Bearer {minted['token']}"},
    )
    assert r.status_code == 200 and "payload" not in sent
    frames = [f for f in r.text.split("\n\n") if f]
    assert frames[-1] == "data: [DONE]"
    assert json.loads(frames[0].removeprefix("data: "))["error"]["code"] == "kv_pool_busy"


def test_openai_models_lists_pinned_coder_and_is_gated(
    app_repo: tuple[FastAPI, FakeAuthRepo],
) -> None:
    app, repo = app_repo
    owner = _owner(app, repo)
    minted = owner.post("/api/jcode/external", json={}).json()
    caller = TestClient(app)

    # No token → 401.
    assert caller.get(f"/api/ext/llm/{minted['id']}/v1/models").status_code == 401
    # With the bearer → advertises only the pinned coder.
    auth = {"Authorization": f"Bearer {minted['token']}"}
    body = caller.get(f"/api/ext/llm/{minted['id']}/v1/models", headers=auth).json()
    assert [m["id"] for m in body["data"]] == ["qwen3.5-4b"]


def test_the_owners_public_url_names_the_endpoint(app_repo: tuple[FastAPI, FakeAuthRepo]) -> None:
    # Set in Settings → Devices (OWNER_TUNNEL_PLAN wave A5c), it wins over the env's.
    app, repo = app_repo
    app.state.settings_store = FakeSettingsStore(
        values={"public_base_url": "https://brain.example.net"}
    )
    minted = _owner(app, repo).post("/api/jcode/external", json={"label": "Remote"}).json()
    assert minted["url"] == f"https://brain.example.net/api/ext/llm/{minted['id']}"
