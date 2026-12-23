"""Per-engine reasoning levels (jbrain.llm.engine_effort): the owner's one level on the engine,
else the model's own default, carried by every task that runs there whatever its Standard
bucket, with a per-call `effort_override` still winning. The router, the warm-up, the
cache, the snapshot and the owner/debug routes; the table's RLS is in
tests/integration/test_llm_engine_effort_rls.py."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from jbrain.api import llm_settings
from jbrain.api.deps import current_principal
from jbrain.auth import service as auth_service
from jbrain.auth.service import PrincipalInfo
from jbrain.config import Settings
from jbrain.llm import FakeLlmClient, engine_effort, local_catalog
from jbrain.llm import engine as engines
from jbrain.llm.engine_effort import EngineEffortCache, EngineEfforts
from jbrain.llm.router import (
    LlmRouter,
    resolve_tasks,
    resolve_tiers,
    warm_reasoning_effort,
)
from jbrain.llm.types import UserMessage
from jbrain.main import create_app
from tests.unit.fakes import FakeAuthRepo, FakeLocalGateway, FakeSettingsStore

FN = "qwen3.8-flash-next-gufo"
FLASH = engines.GUFO


@pytest.fixture(autouse=True)
def _serve_flash_next() -> Iterator[None]:
    # Flash-Next is the Gufo model with the four levels and a "high" template default.
    local_catalog.set_gufo_selection(FN)
    yield
    local_catalog.set_gufo_selection(None)


_DB = "postgresql+asyncpg://nobody@localhost:1/none"


# --- the levels and the resolution -----------------------------------------------------------


def test_the_model_default_is_the_template_default_in_our_terms() -> None:
    assert engine_effort.model_default(FLASH) == "high"


def test_flash_next_takes_the_four_levels() -> None:
    # "none" is the hybrid's thinking-off toggle; the rest are its thinking_effort_map keys.
    assert engine_effort.levels_for(FLASH) == ("none", "low", "medium", "high")


def test_the_one_level_is_the_owners_pick_else_the_models_default() -> None:
    assert engine_effort.level_on(EngineEfforts({(FLASH, "tier", "all"): "low"}), FLASH) == "low"
    assert engine_effort.level_on(EngineEfforts(), FLASH) == "high"
    # A failed read (no efforts at all) runs the default too.
    assert engine_effort.level_on(None, FLASH) == "high"
    # The old per-task and per-tier rows are not read.
    stale = EngineEfforts({(FLASH, "task", "agent.turn"): "none", (FLASH, "tier", "low"): "none"})
    assert engine_effort.level_on(stale, FLASH) == "high"


def test_a_stored_level_the_model_no_longer_takes_reads_as_unset() -> None:
    # Qwen4 has no "high": a level kept from Flash-Next falls back to Qwen4's own default.
    local_catalog.set_gufo_selection(local_catalog.GUFO_QWEN4_ID)
    try:
        levels = engine_effort.levels_for(FLASH)
        assert "high" not in levels
        got = engine_effort.level_on(EngineEfforts({(FLASH, "tier", "all"): "high"}), FLASH)
        assert got == engine_effort.model_default(FLASH) and got in levels
    finally:
        local_catalog.set_gufo_selection(FN)


# --- the router ------------------------------------------------------------------------------


class _Admit:
    async def ensure_room(self, served_model: str) -> None:
        return None


def _router(
    engine_now: dict[str, Any],
    rows: dict[tuple[str, str, str], str] | None = None,
    overrides: dict[str, dict[str, str]] | None = None,
    *,
    loader: Callable[[], Awaitable[EngineEfforts]] | None = None,
    reads: list[int] | None = None,
) -> tuple[LlmRouter, FakeLlmClient, FakeLlmClient]:
    local, cloud = FakeLlmClient(["local"]), FakeLlmClient(["cloud"])
    stored = overrides or {}

    async def _overrides() -> dict[str, dict[str, str]]:
        return stored

    async def _engine() -> engines.Engine:
        return engine_now["engine"]

    async def _efforts() -> EngineEfforts:
        if reads is not None:
            reads.append(1)
        return EngineEfforts(dict(rows or {}))

    router = LlmRouter(
        {"local": local},
        resolve_tasks({}),
        tiers=resolve_tiers({}),
        overrides_loader=_overrides,
        residency=_Admit(),
        engine_loader=_engine,
        engine_efforts_loader=loader or _efforts,
    )
    return router, local, cloud


_ALL_LOCAL = {
    "agent.turn": {"spec": "local:gpt-oss-120b", "reasoning_effort": "high"},
    "wiki.rewrite": {"spec": "local:gpt-oss-120b"},
    "fact.adjudicate": {"spec": "local:gpt-oss-120b"},
    "vision.ocr": {"spec": "local:qwen3-vl-30b-a3b"},
}


@pytest.mark.asyncio
async def test_every_task_runs_at_the_one_level_whatever_its_bucket() -> None:
    rows = {(FLASH, "tier", "all"): "low", (FLASH, "task", "wiki.rewrite"): "none"}
    router, local, _ = _router({"engine": FLASH}, rows, _ALL_LOCAL)
    for task in ("agent.turn", "wiki.rewrite", "fact.adjudicate", "triage.classify", "vision.ocr"):
        await router.complete(task, system="s", user_text="u")
    assert {(c["model"], c["reasoning_effort"]) for c in local.calls} == {(FN, "low")}


@pytest.mark.asyncio
async def test_with_no_level_a_title_and_a_caption_think_as_the_model_recommends() -> None:
    """Their Standard bucket once sent "low"; on the engine they run the model's default now
    (owner, 2026-12-23), as does a task whose stored Standard pick named another level."""
    stored = {**_ALL_LOCAL, "agent.turn": {"spec": "local:gpt-oss-120b", "reasoning_effort": "low"}}
    router, local, _ = _router({"engine": FLASH}, None, stored)
    for task in ("agent.turn", "research.title", "triage.classify", "vision.ocr", "browse.step"):
        await router.complete(task, system="s", user_text="u")
    assert {c["reasoning_effort"] for c in local.calls} == {"high"}


@pytest.mark.asyncio
async def test_a_per_call_effort_on_complete_wins_over_the_one_level() -> None:
    router, local, _ = _router({"engine": FLASH}, {(FLASH, "tier", "all"): "medium"}, _ALL_LOCAL)
    await router.complete("agent.turn", system="s", user_text="u", effort_override="none")
    assert local.calls[-1]["reasoning_effort"] == "none"


@pytest.mark.asyncio
async def test_a_per_call_effort_override_still_wins_on_flash_next() -> None:
    router, local, _ = _router({"engine": FLASH}, {(FLASH, "tier", "all"): "none"}, _ALL_LOCAL)
    msgs = [UserMessage(text="hi")]

    await router.converse("agent.turn", system="s", messages=msgs)
    assert local.converse_calls[-1]["reasoning_effort"] == "none"
    await router.converse("agent.turn", system="s", messages=msgs, effort_override="high")
    assert local.converse_calls[-1]["reasoning_effort"] == "high"
    assert await router.effective_reasoning_effort("agent.turn") == "none"
    assert await router.effective_reasoning_effort("agent.turn", effort_override="low") == "low"


@pytest.mark.asyncio
async def test_a_per_call_local_spec_override_lands_on_flash_next_with_its_level() -> None:
    router, local, _ = _router({"engine": FLASH}, {(FLASH, "tier", "all"): "medium"})
    await router.complete(
        "agent.turn", system="s", user_text="u", spec_override="local:qwen3.8-27b-q4"
    )
    assert local.calls[-1]["model"] == FN and local.calls[-1]["reasoning_effort"] == "medium"


@pytest.mark.asyncio
async def test_a_failed_read_runs_the_models_default() -> None:
    async def _broken() -> EngineEfforts:
        raise RuntimeError("db down")

    stored = {"triage.classify": {"spec": "local:gpt-oss-120b"}}
    router, local, _ = _router({"engine": FLASH}, overrides=stored, loader=_broken)
    await router.complete("triage.classify", system="s", user_text="u")
    assert local.calls[-1]["reasoning_effort"] == "high"


def _thinking_step() -> list[Any]:
    """A tool loop in flight whose one step thought: replayable to Flash-Next."""
    from jbrain.llm.types import AssistantMessage

    step = AssistantMessage(text="", reasoning="thought " * 50, reasoning_model=FN)
    return [UserMessage(text="q"), step]


def test_replay_is_on_unless_the_owner_turned_it_off() -> None:
    assert EngineEfforts().replays(FLASH)
    assert not EngineEfforts(replay_off=frozenset({FLASH})).replays(FLASH)
    # Per engine: another engine's switch leaves this one on.
    assert EngineEfforts(replay_off=frozenset({"standard"})).replays(FLASH)


def test_replay_is_supported_where_the_sole_model_preserves_reasoning() -> None:
    assert engine_effort.replay_supported(FLASH)


@pytest.mark.asyncio
async def test_a_flash_next_turn_replays_its_thinking_by_default() -> None:
    router, local, _ = _router({"engine": FLASH}, None, _ALL_LOCAL)
    await router.converse("agent.turn", system="s", messages=_thinking_step())
    assert local.converse_calls[-1]["replay_reasoning"] is True


@pytest.mark.asyncio
async def test_the_owners_off_switch_stops_the_replay_on_that_engine() -> None:
    async def _off() -> EngineEfforts:
        return EngineEfforts(replay_off=frozenset({FLASH}))

    router, local, _ = _router({"engine": FLASH}, overrides=_ALL_LOCAL, loader=_off)
    await router.converse("agent.turn", system="s", messages=_thinking_step())
    assert local.converse_calls[-1]["replay_reasoning"] is False
    parts = [
        p async for p in router.converse_stream("agent.turn", system="s", messages=_thinking_step())
    ]
    assert parts and local.stream_calls[-1]["replay_reasoning"] is False


@pytest.mark.asyncio
async def test_a_failed_read_keeps_the_replay_on() -> None:
    async def _broken() -> EngineEfforts:
        raise RuntimeError("db down")

    router, local, _ = _router({"engine": FLASH}, overrides=_ALL_LOCAL, loader=_broken)
    await router.converse("agent.turn", system="s", messages=_thinking_step())
    assert local.converse_calls[-1]["replay_reasoning"] is True


def test_the_warm_up_carries_the_engine_level() -> None:
    assert warm_reasoning_effort("agent.turn", FN, "high", "low", engine_sets=True) == "low"
    # The engine sets the level even to none sent, as the router does.
    assert warm_reasoning_effort("agent.turn", FN, "high", None, engine_sets=True) is None
    assert warm_reasoning_effort("agent.turn", FN, "high", None) == "high"
    # Still gated on the model being warmed.
    assert warm_reasoning_effort("agent.turn", "qwen3-vl-30b-a3b", None, "low") is None


@pytest.mark.asyncio
async def test_the_load_warm_identity_resolves_agent_turns_flash_next_level() -> None:
    store = FakeSettingsStore()
    store.values["llm_task_overrides"] = {"agent.turn": {"reasoning_effort": "low"}}
    assert await llm_settings._warm_effort(FN, settings_store=cast(Any, store)) == "high"
    store.engine_effort_rows[(FLASH, "tier", "all")] = "none"
    assert await llm_settings._warm_effort(FN, settings_store=cast(Any, store)) == "none"


# --- the cache -------------------------------------------------------------------------------


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


@pytest.mark.asyncio
async def test_the_cache_holds_for_its_ttl_and_a_write_invalidates_it() -> None:
    store = FakeSettingsStore()
    clock = _Clock()
    reads: list[int] = []

    async def _load() -> EngineEfforts:
        reads.append(1)
        return await store.llm_engine_efforts(None)

    cache = EngineEffortCache(_load, ttl_s=5.0, clock=clock)
    assert (await cache.get()).rows == {}
    await store.set_llm_engine_efforts(None, {(FLASH, "task", "agent.turn"): "low"})
    # The write invalidated every in-process cache: seen at once, not after the TTL.
    assert (await cache.get()).level(FLASH, "task", "agent.turn") == "low"
    await cache.get()
    assert len(reads) == 2
    store.engine_effort_rows[(FLASH, "task", "agent.turn")] = "high"  # another process wrote
    assert (await cache.get()).level(FLASH, "task", "agent.turn") == "low"
    clock.now = 5.0
    assert (await cache.get()).level(FLASH, "task", "agent.turn") == "high"


@pytest.mark.asyncio
async def test_a_read_racing_a_write_is_not_kept_as_fresh() -> None:
    """A load that began before an invalidate saw the rows before the write; storing it would
    hide the owner's change for a whole TTL."""
    rows: dict[tuple[str, str, str], str] = {}
    entered, release = asyncio.Event(), asyncio.Event()
    reads: list[int] = []

    async def _load() -> EngineEfforts:
        snapshot = dict(rows)
        reads.append(1)
        if len(reads) == 1:
            entered.set()
            await release.wait()
        return EngineEfforts(snapshot)

    cache = EngineEffortCache(_load, ttl_s=60.0, clock=_Clock())
    slow = asyncio.create_task(cache.get())
    await entered.wait()
    rows[(FLASH, "task", "agent.turn")] = "low"  # the owner writes while the read is out
    cache.invalidate()
    release.set()
    assert (await slow).rows == {}  # that call answers with what it read...
    # ...but the next one reads again rather than trusting the stale value for the TTL.
    assert (await cache.get()).level(FLASH, "task", "agent.turn") == "low"
    assert len(reads) == 2


@pytest.mark.asyncio
async def test_the_cache_keeps_the_last_value_when_a_read_fails() -> None:
    clock = _Clock()
    value: dict[str, Any] = {"rows": {(FLASH, "tier", "low"): "none"}}

    async def _load() -> EngineEfforts:
        if value["rows"] is None:
            raise RuntimeError("db down")
        return EngineEfforts(value["rows"])

    cache = EngineEffortCache(_load, ttl_s=1.0, clock=clock)
    assert (await cache.get()).level(FLASH, "tier", "low") == "none"
    value["rows"] = None
    clock.now = 2.0
    assert (await cache.get()).level(FLASH, "tier", "low") == "none"


# --- the API ---------------------------------------------------------------------------------


@pytest.fixture
def box(tmp_path: Path) -> Iterator[tuple[TestClient, FakeSettingsStore, str]]:
    settings = Settings(
        secure_cookies=False,
        database_url=_DB,
        debug_access_enabled=True,
        local_models_dir=str(tmp_path),
        local_llm_enabled=True,
        local_models=[FN],
    )
    app = create_app(settings)
    repo = FakeAuthRepo()
    store = FakeSettingsStore()
    store.values["llm_local_gufo_model"] = FN
    with TestClient(app) as client:
        app.state.auth_repo = repo
        app.state.settings_store = store
        app.state.local_gateway = FakeLocalGateway()
        key = asyncio.run(auth_service.rotate_owner_key(repo))
        resp = client.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
        assert resp.status_code == 204
        debug_key, _ = asyncio.run(auth_service.mint_capability(repo, "claude", ttl_hours=24))
        yield client, store, debug_key


_BASE = "/api/settings/llm/engine-thinking/gufo"


def _flash(body: dict[str, Any]) -> dict[str, Any]:
    return body["engine_efforts"]["gufo"]


def test_the_snapshot_reports_the_levels_and_the_one_in_use(
    box: tuple[TestClient, FakeSettingsStore, str],
) -> None:
    client, store, _ = box
    flash = _flash(client.get("/api/settings/llm").json())
    assert set(client.get("/api/settings/llm").json()["engine_efforts"]) == {"gufo"}
    assert flash["label"] == "Gufo" and flash["active"] is True
    assert flash["levels"] == ["none", "low", "medium", "high"]
    # Qwen3.8's template default, xhigh, is our "high": what every task runs at unset.
    assert flash["model_default"] == "high"
    assert (flash["level"], flash["effective"]) == (None, "high")
    assert "tiers" not in flash and "tasks" not in flash


def test_the_snapshot_names_the_model_the_engine_serves(
    box: tuple[TestClient, FakeSettingsStore, str],
) -> None:
    client, store, _ = box
    # No pick reads as the first Gufo entry.
    store.values.pop("llm_local_gufo_model")
    flash = _flash(client.get("/api/settings/llm").json())
    first = local_catalog.gufo_model("")
    assert first is not None and flash["model_label"] == first.label

    # The owner picked Flash-Next: the card must name it, not the first catalog entry.
    store.values["llm_local_gufo_model"] = "qwen3.8-flash-next-gufo"
    flash = _flash(client.get("/api/settings/llm").json())
    picked = local_catalog.gufo_model("qwen3.8-flash-next-gufo")
    assert picked is not None and flash["model_label"] == picked.label
    assert "Flash-Next" in flash["model_label"]


def test_set_the_one_level_then_back_to_the_default(
    box: tuple[TestClient, FakeSettingsStore, str],
) -> None:
    client, store, _ = box
    # Rows an older screen set go with the first write: nothing reads them any more.
    store.engine_effort_rows[(FLASH, "task", "agent.turn")] = "none"
    store.engine_effort_rows[(FLASH, "tier", "low")] = "low"
    resp = client.put(_BASE, json={"level": "low"})
    assert resp.status_code == 200
    assert (_flash(resp.json())["level"], _flash(resp.json())["effective"]) == ("low", "low")
    assert store.engine_effort_rows == {(FLASH, "tier", "all"): "low"}

    resp = client.put(_BASE, json={"level": None})
    assert resp.status_code == 200
    assert (_flash(resp.json())["level"], _flash(resp.json())["effective"]) == (None, "high")
    assert store.engine_effort_rows == {}
    # The Standard picks were never touched.
    assert "llm_task_overrides" not in store.values


_REPLAY = "/api/settings/llm/engine-replay/gufo"


def test_the_replay_toggle_reads_on_and_turns_off_and_back_on(
    box: tuple[TestClient, FakeSettingsStore, str],
) -> None:
    client, store, _ = box
    flash = _flash(client.get("/api/settings/llm").json())
    # A box that never set it, as every box did before the toggle, reads on.
    assert flash["replay_reasoning"] is True and flash["replay_supported"] is True

    resp = client.put(_REPLAY, json={"on": False})
    assert resp.status_code == 200 and _flash(resp.json())["replay_reasoning"] is False
    assert store.values["llm_engine_replay_off"] == [FLASH]

    resp = client.put(_REPLAY, json={"on": True})
    assert resp.status_code == 200 and _flash(resp.json())["replay_reasoning"] is True
    assert store.values["llm_engine_replay_off"] == []
    # The levels were never touched.
    assert store.engine_effort_rows == {}


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/settings/llm/engine-replay/standard", {"on": False}),
        ("/api/settings/llm/engine-replay/nope", {"on": False}),
        (_REPLAY, {"on": "sometimes"}),
        (_REPLAY, {"on": False, "extra": 1}),
    ],
)
def test_a_bad_replay_change_is_422_and_writes_nothing(
    box: tuple[TestClient, FakeSettingsStore, str], path: str, body: Any
) -> None:
    client, store, _ = box
    assert client.put(path, json=body).status_code == 422
    assert "llm_engine_replay_off" not in store.values


def test_the_replay_route_is_the_owners_and_has_a_debug_twin(
    box: tuple[TestClient, FakeSettingsStore, str],
) -> None:
    client, store, key = box
    app: Any = client.app
    app.dependency_overrides[current_principal] = lambda: PrincipalInfo(
        id="other", kind="device_key", label="not the owner", jcode_session_id="s1"
    )
    try:
        assert client.put(_REPLAY, json={"on": False}).status_code == 403
    finally:
        app.dependency_overrides.pop(current_principal, None)
    assert "llm_engine_replay_off" not in store.values

    url = "/api/debug/llm/engine-replay/gufo"
    assert client.put(url, json={"on": False}).status_code == 401
    headers = {"Authorization": f"Bearer {key}"}
    resp = client.put(url, json={"on": False}, headers=headers)
    assert resp.status_code == 200 and _flash(resp.json())["replay_reasoning"] is False
    standard = url.replace("gufo", "standard")
    assert client.put(standard, json={"on": True}, headers=headers).status_code == 422
    assert store.values["llm_engine_replay_off"] == [FLASH]


@pytest.mark.asyncio
async def test_a_browse_step_on_the_engine_runs_the_one_level() -> None:
    # It used to send "low" from its Standard bucket; it runs as every other task does now.
    for rows, expected in (({}, "high"), ({(FLASH, "tier", "all"): "none"}, "none")):
        router, local, _ = _router({"engine": FLASH}, rows, _ALL_LOCAL)
        await router.converse("browse.step", system="s", messages=[UserMessage(text="u")])
        assert (local.converse_calls[0]["model"], local.converse_calls[0]["reasoning_effort"]) == (
            FN,
            expected,
        )


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("PUT", _BASE, {"level": "xhigh"}),  # not a Flash-Next level
        ("PUT", _BASE, {"level": "low", "x": 1}),
        ("PUT", _BASE, {}),
        ("PUT", "/api/settings/llm/engine-thinking/standard", {"level": "low"}),
        ("PUT", "/api/settings/llm/engine-thinking/turbo", {"level": "low"}),
    ],
)
def test_invalid_changes_are_422_and_write_nothing(
    box: tuple[TestClient, FakeSettingsStore, str], method: str, path: str, body: Any
) -> None:
    client, store, _ = box
    assert client.request(method, path, json=body).status_code == 422
    assert store.engine_effort_rows == {}


def test_the_routes_need_a_session() -> None:
    app = create_app(Settings(secure_cookies=False, database_url=_DB))
    with TestClient(app) as anon:
        assert anon.put(_BASE, json={"level": "low"}).status_code == 401


@pytest.mark.parametrize("kind", ["device_key", "jcode_share_link", "capability_token"])
def test_a_non_owner_session_is_refused_and_writes_nothing(
    box: tuple[TestClient, FakeSettingsStore, str], kind: str
) -> None:
    client, store, _ = box
    app: Any = client.app
    app.dependency_overrides[current_principal] = lambda: PrincipalInfo(
        id="other", kind=kind, label="not the owner", jcode_session_id="s1"
    )
    try:
        assert client.put(_BASE, json={"level": "low"}).status_code == 403
    finally:
        app.dependency_overrides.pop(current_principal, None)
    assert store.engine_effort_rows == {}


def test_the_debug_twin_shares_the_validation_and_the_write(
    box: tuple[TestClient, FakeSettingsStore, str],
) -> None:
    client, store, key = box
    url = "/api/debug/llm/engine-thinking/gufo"
    headers = {"Authorization": f"Bearer {key}"}
    assert client.put(url, json={"level": "none"}).status_code == 401
    resp = client.put(url, json={"level": "none"}, headers=headers)
    assert resp.status_code == 200 and _flash(resp.json())["level"] == "none"
    assert client.put(url, json={"level": "lots"}, headers=headers).status_code == 422
    assert store.engine_effort_rows == {(FLASH, "tier", "all"): "none"}
