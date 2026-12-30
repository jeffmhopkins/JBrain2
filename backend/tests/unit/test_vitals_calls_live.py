"""GET /api/ops/vitals/calls/live (REAL_STREAMING_PLAN.md S5): every running call's words to Box
vitals, each call sent only once its gate passes, the hub's backlog included."""

import json
import uuid
from typing import Any

import pytest

from jbrain import live_hub, model_calls, queue, vitals_turns, worker
from jbrain.api import ops
from jbrain.db.session import SessionContext

CTX = SessionContext(principal_id="owner-1", principal_kind="owner")


def _hub() -> live_hub.LiveHub:
    hub = live_hub.LiveHub(engine=None)  # type: ignore[arg-type]
    hub._ensure = lambda: None  # type: ignore[method-assign]
    return hub


def _frame(raw: bytes) -> dict[str, Any]:
    return json.loads(raw.decode().removeprefix("data: "))


async def test_only_calls_the_gate_passes_are_sent_backlog_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shown, hidden = str(uuid.uuid4()), str(uuid.uuid4())
    asked: list[str] = []

    async def gate(_maker: object, _ctx: object, call: str) -> bool:
        asked.append(call)
        return call == shown

    monkeypatch.setattr(vitals_turns, "call_shown", gate)
    hub = _hub()
    hub.deliver(live_hub.Slice(model_calls.call_key("t1", hidden), 0, 0, "blood test").payload())
    hub.deliver(live_hub.Slice(model_calls.call_key("t1", shown), 0, 0, "Let me ").payload())
    stream = ops._calls_live(hub, object(), CTX, model_calls.CALL_PREFIX)  # type: ignore[arg-type]
    assert await anext(stream) == b": open\n\n"
    first = _frame(await anext(stream))
    assert (first["call"], first["text"], first["turn"]) == (shown, "Let me ", "t1")
    hub.deliver(live_hub.Slice(model_calls.call_key("t1", hidden), 0, 10, " results").payload())
    hub.deliver(live_hub.Slice("call:t1:not-a-call", 0, 0, "junk").payload())
    hub.deliver(live_hub.Slice(model_calls.call_key("t1", shown), 0, 7, "look").payload())
    hub.deliver(live_hub.Slice(model_calls.call_key("t1", shown), 0, 11, "", end=True).payload())
    second, third = _frame(await anext(stream)), _frame(await anext(stream))
    assert (second["type"], second["text"]) == ("delta", "look")
    assert (third["type"], third["offset"]) == ("end", 11)
    # One verdict per call, however many of its slices arrive.
    assert sorted(asked) == sorted([hidden, shown])
    await stream.aclose()
    assert hub.subscriber_count == 0


async def test_a_turn_s_stream_hears_only_that_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    async def gate(*_a: object) -> bool:
        return True

    monkeypatch.setattr(vitals_turns, "call_shown", gate)
    hub = _hub()
    mine, other = str(uuid.uuid4()), str(uuid.uuid4())
    hub.deliver(live_hub.Slice(model_calls.call_key("t2", other), 0, 0, "other").payload())
    hub.deliver(live_hub.Slice(model_calls.call_key("t1", mine), 0, 0, "mine").payload())
    stream = ops._calls_live(hub, object(), CTX, model_calls.call_key("t1", ""))  # type: ignore[arg-type]
    await anext(stream)
    assert _frame(await anext(stream))["call"] == mine
    await stream.aclose()


def test_a_worker_job_s_calls_are_walled() -> None:
    # A system job crosses every domain and its stamp does not say which.
    with worker.about_job(
        queue.Job(id="j1", kind="ingest_note", payload={}, attempts=0, max_attempts=3)
    ):
        assert model_calls.current().walled
