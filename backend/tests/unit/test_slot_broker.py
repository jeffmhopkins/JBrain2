"""The worker's slot placement over the api (jbrain.llm.slot_broker, jbrain.api.llm_internal):
the derived bearer, the place / release / erased routes against the api's own store, and the
worker-side client's polling, view cache and unreachable-api fallback."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from jbrain.config import Settings
from jbrain.llm import engine as engines
from jbrain.llm import gateway_regen, kv_prefix, slot_broker
from jbrain.llm.kv_pool_guard import KvPoolBusyError
from jbrain.llm.kv_prefix import KvPrefixStore
from jbrain.llm.slot_broker import SlotBroker, broker_token
from jbrain.llm.slot_map import BROKERED_CLAIM_TTL_S, SlotView
from jbrain.llm.slot_roles import FLASH_NEXT_POOL, SlotRole
from jbrain.main import create_app
from tests.unit.fakes import FakeLocalGateway, FakeSettingsStore

pytestmark = pytest.mark.usefixtures("legacy_models", "legacy_engines")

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


@pytest.mark.parametrize("path", ["place", "release", "erased", "renew", "view"])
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
    slot, claim = body["slot"], body["claim"]
    assert isinstance(claim, str) and claim
    view = SlotView.from_json(body["view"])
    assert view is not None and slot not in view.order, "a claimed slot is never offered"
    rows = {r["slot"]: r for r in store.slot_rows(FLASH)}
    assert rows[slot]["claimed"] and rows[slot]["key"] == "run-1"
    resp = client.post(
        "/internal/llm/slots/release",
        headers=_auth(),
        json={"model": FLASH, "slot": slot, "claim": claim},
    )
    assert resp.status_code == 200 and resp.json() == {"ok": True}
    assert not {r["slot"]: r for r in store.slot_rows(FLASH)}[slot]["claimed"]


def test_a_release_naming_no_live_claim_ends_nobodys(
    api: tuple[TestClient, KvPrefixStore],
) -> None:
    """A late release from before an api restart (or a repeat, or a guess by a holder of the
    bearer) must not end another call's claim on the same slot."""
    client, store = api
    slot = store.place_now(FLASH, SlotRole.RESEARCH, "run-1")  # the api's own call
    assert slot is not None
    for claim in ("from-before-the-restart", "0" * 32):
        resp = client.post(
            "/internal/llm/slots/release",
            headers=_auth(),
            json={"model": FLASH, "slot": slot, "claim": claim},
        )
        assert resp.status_code == 200 and resp.json() == {"ok": False}
    assert {r["slot"]: r for r in store.slot_rows(FLASH)}[slot]["claimed"]


def test_a_worker_claim_lapses_unless_renewed(
    api: tuple[TestClient, KvPrefixStore], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, store = api
    now = [1000.0]
    monkeypatch.setattr(kv_prefix.time, "monotonic", lambda: now[0])
    body = client.post(
        "/internal/llm/slots/place",
        headers=_auth(),
        json={"model": FLASH, "role": "research", "key": "run-1"},
    ).json()
    slot, claim = body["slot"], body["claim"]
    for _ in range(5):
        now[0] += BROKERED_CLAIM_TTL_S / 2
        resp = client.post(
            "/internal/llm/slots/renew",
            headers=_auth(),
            json={"model": FLASH, "claims": [claim, "not-a-claim"]},
        )
        assert resp.json() == {"renewed": 1}
    assert {r["slot"]: r for r in store.slot_rows(FLASH)}[slot]["claimed"]
    now[0] += BROKERED_CLAIM_TTL_S + 1
    assert not {r["slot"]: r for r in store.slot_rows(FLASH)}[slot]["claimed"]


def test_the_view_route_answers_the_maps_current_order(
    api: tuple[TestClient, KvPrefixStore],
) -> None:
    client, store = api
    slot = store.place_now(FLASH, SlotRole.RESEARCH, "run-1")
    resp = client.post("/internal/llm/slots/view", headers=_auth(), json={"model": FLASH})
    view = SlotView.from_json(resp.json()["view"])
    assert view is not None and slot not in view.order
    resp = client.post("/internal/llm/slots/view", headers=_auth(), json={"model": "gpt-oss-120b"})
    assert resp.json() == {"view": None}


def test_a_model_without_a_pool_is_not_placed(api: tuple[TestClient, KvPrefixStore]) -> None:
    client, _store = api
    resp = client.post(
        "/internal/llm/slots/place",
        headers=_auth(),
        json={"model": "gpt-oss-120b", "role": "research"},
    )
    assert resp.json() == {"slot": None, "pooled": False, "claim": None, "view": None}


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
    # The worker is running a call of its own (whose room the erase made): its claim is the
    # report's credential.
    placed = store.place_brokered(FLASH, SlotRole.SCHEDULED, None)
    assert placed is not None
    resp = client.post(
        "/internal/llm/slots/erased",
        headers=_auth(),
        json={"model": FLASH, "slot": slot, "claim": placed[1]},
    )
    assert resp.status_code == 200 and resp.json() == {"ok": True}
    row = {r["slot"]: r for r in store.slot_rows(FLASH)}[slot]
    assert row["state"] == "free" and row["empty"] is True


def test_an_erase_report_without_a_live_claim_is_not_heard(
    api: tuple[TestClient, KvPrefixStore],
) -> None:
    client, store = api
    slot = store.place_now(FLASH, SlotRole.RESEARCH, "run-1")
    assert slot is not None
    store.release_slot(FLASH, slot)
    resp = client.post(
        "/internal/llm/slots/erased",
        headers=_auth(),
        json={"model": FLASH, "slot": slot, "claim": "made-up"},
    )
    assert resp.json() == {"ok": False}
    row = {r["slot"]: r for r in store.slot_rows(FLASH)}[slot]
    assert row["state"] == "conversation" and row["key"] == "run-1"


def test_a_malformed_body_is_refused(api: tuple[TestClient, KvPrefixStore]) -> None:
    client, _store = api
    for path, body in (
        ("place", {"model": FLASH, "role": "nope"}),
        ("place", {"model": FLASH, "role": "research", "extra": 1}),
        ("release", {"model": FLASH, "slot": -1, "claim": "c"}),
        ("release", {"model": FLASH, "slot": 1}),
        ("erased", {"model": FLASH, "slot": 1, "claim": "c" * 65}),
        ("renew", {"model": FLASH, "claims": ["c"] * 257}),
    ):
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
        # Yield, as a real sleep does: the renewer would otherwise starve the loop.
        await asyncio.sleep(0)


async def _stop_renewing(broker: SlotBroker) -> None:
    """The fake clock's sleep returns at once, so a held claim's renewer would spin through
    the queued answers; a test about something else stops it first."""
    renewer = broker._renewer
    if renewer is not None:
        renewer.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await renewer
    broker._renewer = None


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


def _placed(slot: int, claim: str = "c-1", view: object = _VIEW) -> dict[str, object]:
    return {"slot": slot, "pooled": True, "claim": claim, "view": view}


async def test_the_client_places_releases_its_claim_and_keeps_the_view() -> None:
    seen: list[tuple[str, dict[str, Any]]] = []
    broker, clock = _broker([_placed(5), {"ok": True}], seen)
    assert await broker.place(FLASH, SlotRole.SCHEDULED, "run-1", wait_s=10.0) == 5
    assert seen[0] == (
        slot_broker.PLACE_PATH,
        {"model": FLASH, "role": "scheduled", "key": "run-1"},
    )
    view = broker.view(FLASH)
    assert view is not None and view.order == (3, 1) and view.caps[3] == 262144
    await broker.release(FLASH, 5)
    assert seen[1] == (slot_broker.RELEASE_PATH, {"model": FLASH, "slot": 5, "claim": "c-1"})
    await broker.release(FLASH, 5)
    assert len(seen) == 2, "a second release has no claim left to send"
    clock.now += 3600
    assert broker.view(FLASH) == view, "an old order still beats the smallest-first fallback"


@pytest.mark.parametrize("slot", [-1, FLASH_NEXT_POOL.n_slots, 10_000])
async def test_a_slot_outside_the_layout_sends_the_call_unpinned(slot: int) -> None:
    """llama-server wraps an out-of-range `id_slot` onto another slot without an error."""
    seen: list[tuple[str, dict[str, Any]]] = []
    broker, _clock = _broker([_placed(slot)], seen)
    assert await broker.place(FLASH, SlotRole.RESEARCH, None, wait_s=10.0) is None
    await broker.release(FLASH, slot)
    assert [p for p, _ in seen] == [slot_broker.PLACE_PATH]


async def test_an_answer_without_a_claim_sends_the_call_unpinned() -> None:
    broker, _clock = _broker([{"slot": 4, "pooled": True, "view": None}], [])
    assert await broker.place(FLASH, SlotRole.RESEARCH, None, wait_s=10.0) is None


async def test_held_claims_are_renewed_while_the_calls_run() -> None:
    seen: list[tuple[str, dict[str, Any]]] = []
    answers = [_placed(5, "c-1"), _placed(7, "c-2")] + [{"renewed": 2}] * 50
    clock = _Clock()

    def handle(req: httpx.Request) -> httpx.Response:
        seen.append((req.url.path, json.loads(req.content)))
        return httpx.Response(200, json=answers.pop(0))

    broker = SlotBroker(
        "http://api:8000",
        "sek",
        transport=httpx.MockTransport(handle),
        sleep=clock.sleep,
        clock=clock,
        renew_s=0.01,
    )
    assert await broker.place(FLASH, SlotRole.RESEARCH, "run-1", wait_s=1.0) == 5
    assert await broker.place(FLASH, SlotRole.RESEARCH, "run-2", wait_s=1.0) == 7
    await asyncio.sleep(0.05)
    renewals = [body for path, body in seen if path == slot_broker.RENEW_PATH]
    assert renewals and sorted(renewals[-1]["claims"]) == ["c-1", "c-2"]
    renewer = broker._renewer
    await broker.release(FLASH, 5)
    await broker.release(FLASH, 7)
    assert renewer is not None
    await asyncio.wait_for(renewer, 1.0)  # nothing held: the renewer stops on its own
    assert renewer.done()


async def test_a_busy_pool_is_polled_then_reported_busy() -> None:
    seen: list[tuple[str, dict[str, Any]]] = []
    broker, clock = _broker([{"slot": None, "pooled": True, "view": _VIEW}], seen)
    with pytest.raises(KvPoolBusyError):
        await broker.place(FLASH, SlotRole.RESEARCH, None, wait_s=3.0)
    assert len(seen) == 4 and clock.now >= 3.0


async def test_a_slot_freed_while_polling_is_taken() -> None:
    seen: list[tuple[str, dict[str, Any]]] = []
    busy = {"slot": None, "pooled": True, "view": None}
    broker, _clock = _broker([busy, busy, _placed(2, view=None)], seen)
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


async def test_an_erase_is_reported_with_a_claim_and_keeps_the_rest_of_the_view() -> None:
    """One erase must not drop the whole order: the same eviction pass's next victim still
    follows the api's order (old conversations before warm jerv and scheduled slots), not the
    smallest-cache-first fallback."""
    seen: list[tuple[str, dict[str, Any]]] = []
    view = {"order": [3, 1, 6], "caps": {"1": 65536, "3": 262144}, "roles": {"6": "interactive"}}
    broker, _clock = _broker([_placed(5, "c-1", view), {"ok": True}], seen)
    await broker.place(FLASH, SlotRole.SCHEDULED, None, wait_s=1.0)
    await _stop_renewing(broker)
    broker.note_erased(FLASH, 3)
    kept = broker.view(FLASH)
    assert kept is not None and kept.order == (1, 6) and kept.caps[1] == 65536
    await asyncio.gather(*broker._tasks)
    assert seen[-1] == (slot_broker.ERASED_PATH, {"model": FLASH, "slot": 3, "claim": "c-1"})


async def test_a_refreshed_view_replaces_the_last_and_a_failed_refresh_keeps_it() -> None:
    seen: list[tuple[str, dict[str, Any]]] = []
    fresh = {"order": [6], "caps": {}, "roles": {}}
    broker, _clock = _broker([_placed(5), {"view": fresh}, {"view": "garbage"}], seen)
    await broker.place(FLASH, SlotRole.SCHEDULED, None, wait_s=1.0)
    await _stop_renewing(broker)
    assert await broker.refresh_view(FLASH)
    assert seen[-1] == (slot_broker.VIEW_PATH, {"model": FLASH})
    view = broker.view(FLASH)
    assert view is not None and view.order == (6,)
    assert not await broker.refresh_view(FLASH), "an unreadable answer is no fresh view"
    assert broker.view(FLASH) == view, "an unreadable answer keeps the last view"
    down, clock = _broker(httpx.ConnectError("api down"), [])
    assert not await down.refresh_view(FLASH)
    assert down.view(FLASH) is None


async def test_a_failed_view_backs_off_instead_of_asking_per_candidate() -> None:
    seen: list[tuple[str, dict[str, Any]]] = []
    broker, clock = _broker([{"view": {"order": [6], "caps": {}, "roles": {}}}], seen)
    broker._view_failed_at = clock.now
    assert not await broker.refresh_view(FLASH)
    assert seen == [], "inside the backoff the api is not asked"
    clock.now += slot_broker.VIEW_BACKOFF_S
    assert await broker.refresh_view(FLASH)


async def test_aclose_stops_the_renewer() -> None:
    answers = [_placed(5, "c-1")] + [{"renewed": 1}] * 1000

    def handle(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=answers.pop(0) if answers else {"renewed": 1})

    async def slow(_s: float) -> None:
        await asyncio.sleep(0.001)

    broker = SlotBroker("http://api:8000", "sek", transport=httpx.MockTransport(handle), sleep=slow)
    assert await broker.place(FLASH, SlotRole.RESEARCH, "run-1", wait_s=1.0) == 5
    renewer = broker._renewer
    await broker.aclose()
    assert renewer is not None and renewer.done()


def test_an_erase_with_no_running_loop_is_dropped_quietly() -> None:
    broker, _clock = _broker([{"ok": True}], [])
    broker.note_erased(FLASH, 3)
    assert broker._tasks == set()


def test_the_bearer_is_derived_and_differs_from_the_regen_one() -> None:
    assert broker_token("sek") not in ("", "sek", gateway_regen.regen_token("sek"))
    assert broker_token("sek") == broker_token("sek") != broker_token("other")
