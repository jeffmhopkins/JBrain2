"""The worker's slot placement over the api (jbrain.llm.slot_broker, jbrain.api.llm_internal):
the derived bearer, the place / release / erased routes against the api's own store, and the
worker-side client's polling, view cache and unreachable-api fallback."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from jbrain.config import Settings
from jbrain.llm import engine as engines
from jbrain.llm import gateway_regen, slot_broker
from jbrain.llm.kv_pool_guard import KvPoolBusyError
from jbrain.llm.kv_prefix import KvPrefixStore
from jbrain.llm.slot_broker import SlotBroker, broker_token
from jbrain.llm.slot_map import SlotView
from jbrain.llm.slot_roles import FLASH_NEXT_POOL, SlotRole
from jbrain.main import create_app
from tests.unit.fakes import FakeLocalGateway, FakeSettingsStore

FLASH = "qwen3.8-flash-next"


def _settings(**kw: Any) -> Settings:
    kw.setdefault("secure_cookies", False)
    kw.setdefault("database_url", "postgresql+asyncpg://nobody@localhost:1/none")
    kw.setdefault("supervisor_token", "sek")
    return Settings(**kw)


@pytest.fixture
def api(tmp_path: Path) -> Iterator[tuple[TestClient, KvPrefixStore]]:
    app = create_app(_settings())
    with TestClient(app) as client:
        app.state.settings_store = FakeSettingsStore()
        store = KvPrefixStore(
            FakeLocalGateway(),  # type: ignore[arg-type]
            str(tmp_path),
            engine=engines.FLASH_NEXT,
        )
        app.state.kv_prefix = store
        yield client, store


def _auth(token: str = "sek") -> dict[str, str]:
    return {"Authorization": f"Bearer {broker_token(token)}"}


# ---- the routes ------------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["place", "release", "erased"])
@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer nope"},
        # The raw supervisor token is not the bearer: only the derived one is.
        {"Authorization": "Bearer sek"},
        # Another internal route's derived bearer opens nothing here.
        {"Authorization": f"Bearer {gateway_regen.regen_token('sek')}"},
    ],
)
def test_the_slot_routes_refuse_without_their_bearer(
    api: tuple[TestClient, KvPrefixStore], path: str, headers: dict[str, str]
) -> None:
    client, _store = api
    resp = client.post(f"/internal/llm/slots/{path}", headers=headers, json={})
    assert resp.status_code == 403


def test_the_slot_routes_fail_closed_with_no_secret() -> None:
    app = create_app(_settings(supervisor_token=""))
    with TestClient(app) as client:
        resp = client.post(
            "/internal/llm/slots/place",
            headers={"Authorization": "Bearer "},
            json={"model": FLASH, "role": "research"},
        )
        assert resp.status_code == 403
    assert broker_token("") == ""


def test_place_claims_a_slot_in_the_apis_map_and_release_frees_it(
    api: tuple[TestClient, KvPrefixStore],
) -> None:
    client, store = api
    resp = client.post(
        "/internal/llm/slots/place",
        headers=_auth(),
        json={"model": FLASH, "role": "research", "key": "run-1"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["pooled"] is True and isinstance(body["slot"], int)
    slot = body["slot"]
    view = SlotView.from_json(body["view"])
    assert view is not None and slot not in view.order, "a claimed slot is never offered"
    rows = {r["slot"]: r for r in store.slot_rows(FLASH)}
    assert rows[slot]["claimed"] and rows[slot]["key"] == "run-1"
    resp = client.post(
        "/internal/llm/slots/release", headers=_auth(), json={"model": FLASH, "slot": slot}
    )
    assert resp.status_code == 200
    assert not {r["slot"]: r for r in store.slot_rows(FLASH)}[slot]["claimed"]


def test_a_model_without_a_pool_is_not_placed(api: tuple[TestClient, KvPrefixStore]) -> None:
    client, _store = api
    resp = client.post(
        "/internal/llm/slots/place",
        headers=_auth(),
        json={"model": "gpt-oss-120b", "role": "research"},
    )
    assert resp.json() == {"slot": None, "pooled": False, "view": None}


def test_a_full_pool_answers_no_slot_at_once(api: tuple[TestClient, KvPrefixStore]) -> None:
    client, store = api
    for n in range(FLASH_NEXT_POOL.n_slots):
        assert store.place_now(FLASH, SlotRole.RESEARCH, f"run-{n}") is not None
    resp = client.post(
        "/internal/llm/slots/place", headers=_auth(), json={"model": FLASH, "role": "research"}
    )
    assert resp.json()["slot"] is None and resp.json()["pooled"] is True


def test_an_erase_the_worker_reports_frees_the_slot_in_the_map(
    api: tuple[TestClient, KvPrefixStore],
) -> None:
    client, store = api
    slot = store.place_now(FLASH, SlotRole.RESEARCH, "run-1")
    assert slot is not None
    store.release_slot(FLASH, slot)
    resp = client.post(
        "/internal/llm/slots/erased", headers=_auth(), json={"model": FLASH, "slot": slot}
    )
    assert resp.status_code == 200
    row = {r["slot"]: r for r in store.slot_rows(FLASH)}[slot]
    assert row["state"] == "free" and row["empty"] is True


def test_a_malformed_body_is_refused(api: tuple[TestClient, KvPrefixStore]) -> None:
    client, _store = api
    for body in (
        {"model": FLASH, "role": "nope"},
        {"model": FLASH, "role": "research", "extra": 1},
        {"model": FLASH, "slot": -1},
    ):
        path = "release" if "slot" in body else "place"
        resp = client.post(f"/internal/llm/slots/{path}", headers=_auth(), json=body)
        assert resp.status_code == 422


# ---- the worker's client -------------------------------------------------------------------


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


def _broker(
    answers: list[dict[str, object]] | Exception, seen: list[tuple[str, dict[str, Any]]]
) -> tuple[SlotBroker, _Clock]:
    clock = _Clock()

    def handle(req: httpx.Request) -> httpx.Response:
        assert req.headers["authorization"] == f"Bearer {broker_token('sek')}"
        seen.append((req.url.path, json.loads(req.content)))
        if isinstance(answers, Exception):
            raise answers
        body = answers.pop(0) if len(answers) > 1 else answers[0]
        return httpx.Response(200, json=body)

    broker = SlotBroker(
        "http://api:8000/",
        "sek",
        transport=httpx.MockTransport(handle),
        poll_s=1.0,
        sleep=clock.sleep,
        clock=clock,
    )
    return broker, clock


_VIEW = {"order": [3, 1], "caps": {"1": 65536, "3": 262144}, "roles": {"3": "interactive"}}


async def test_the_client_places_releases_and_keeps_the_view() -> None:
    seen: list[tuple[str, dict[str, Any]]] = []
    broker, clock = _broker([{"slot": 5, "pooled": True, "view": _VIEW}, {"ok": True}], seen)
    assert await broker.place(FLASH, SlotRole.SCHEDULED, "run-1", wait_s=10.0) == 5
    assert seen[0] == (
        slot_broker.PLACE_PATH,
        {"model": FLASH, "role": "scheduled", "key": "run-1"},
    )
    view = broker.view(FLASH)
    assert view is not None and view.order == (3, 1) and view.caps[3] == 262144
    await broker.release(FLASH, 5)
    assert seen[1] == (slot_broker.RELEASE_PATH, {"model": FLASH, "slot": 5})
    clock.now += slot_broker.VIEW_TTL_S + 1
    assert broker.view(FLASH) is None, "a stale order is no order"


async def test_a_busy_pool_is_polled_then_reported_busy() -> None:
    seen: list[tuple[str, dict[str, Any]]] = []
    broker, clock = _broker([{"slot": None, "pooled": True, "view": _VIEW}], seen)
    with pytest.raises(KvPoolBusyError):
        await broker.place(FLASH, SlotRole.RESEARCH, None, wait_s=3.0)
    assert len(seen) == 4 and clock.now >= 3.0


async def test_a_slot_freed_while_polling_is_taken() -> None:
    seen: list[tuple[str, dict[str, Any]]] = []
    busy = {"slot": None, "pooled": True, "view": None}
    broker, _clock = _broker([busy, busy, {"slot": 2, "pooled": True, "view": None}], seen)
    assert await broker.place(FLASH, SlotRole.RESEARCH, None, wait_s=10.0) == 2
    assert len(seen) == 3


async def test_an_unpooled_answer_sends_the_call_unpinned() -> None:
    broker, _clock = _broker([{"slot": None, "pooled": False, "view": None}], [])
    assert await broker.place("gpt-oss-120b", SlotRole.RESEARCH, None, wait_s=10.0) is None


@pytest.mark.parametrize(
    "failure",
    [httpx.ConnectError("api down"), httpx.ReadTimeout("slow")],
)
async def test_an_unreachable_api_sends_the_call_unpinned(failure: Exception) -> None:
    broker, _clock = _broker(failure, [])
    assert await broker.place(FLASH, SlotRole.RESEARCH, "run-1", wait_s=10.0) is None
    await broker.release(FLASH, 3)  # a lost release lapses on the api's claim TTL


async def test_no_secret_means_unpinned_not_an_unauthenticated_call() -> None:
    seen: list[httpx.Request] = []
    broker = SlotBroker(
        "http://api:8000",
        "",
        transport=httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(200, json={})),
    )
    assert await broker.place(FLASH, SlotRole.RESEARCH, None, wait_s=1.0) is None
    assert seen == []


async def test_an_erase_is_reported_off_the_callers_path_and_drops_the_view() -> None:
    seen: list[tuple[str, dict[str, Any]]] = []
    broker, _clock = _broker([{"slot": 5, "pooled": True, "view": _VIEW}, {"ok": True}], seen)
    await broker.place(FLASH, SlotRole.SCHEDULED, None, wait_s=1.0)
    broker.note_erased(FLASH, 3)
    assert broker.view(FLASH) is None
    await asyncio.gather(*broker._tasks)
    assert seen[-1] == (slot_broker.ERASED_PATH, {"model": FLASH, "slot": 3})


def test_an_erase_with_no_running_loop_is_dropped_quietly() -> None:
    broker, _clock = _broker([{"ok": True}], [])
    broker.note_erased(FLASH, 3)
    assert broker._tasks == set()


def test_the_bearer_is_derived_and_differs_from_the_regen_one() -> None:
    assert broker_token("sek") not in ("", "sek", gateway_regen.regen_token("sek"))
    assert broker_token("sek") == broker_token("sek") != broker_token("other")
