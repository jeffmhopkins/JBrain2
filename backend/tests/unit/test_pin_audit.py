"""The wire-side count of slot pins reaching an engine that hands out its own sessions."""

import pathlib
from typing import Any

import httpx
import pytest

from jbrain import box_events
from jbrain.llm import local_catalog, pin_audit
from jbrain.llm.local_gateway import LocalGatewayClient

GUFO = "qwen4-35b-a3b-q8e-gufo"


def _served(model_id: str) -> str:
    m = local_catalog.get(model_id)
    assert m is not None
    return m.served_model


@pytest.fixture
def recorded(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, str | None]]:
    out: list[tuple[str, str, str | None]] = []

    async def record(kind: str, subject: str, *, detail: str | None = None, **_: Any) -> None:
        out.append((kind, subject, detail))

    monkeypatch.setattr(box_events, "record", record)
    return out


def test_a_pin_on_gufo_is_a_leak_and_on_a_pinning_engine_is_not() -> None:
    gufo, q8e = _served(GUFO), _served("qwen4-35b-a3b-q8e")
    assert pin_audit.leak(gufo, payload={"id_slot": 3}) == "id_slot in the request body"
    assert pin_audit.leak(gufo, path="/slots/2?action=erase") == "slot action /slots/2?action=erase"
    assert pin_audit.leak(gufo, payload={"model": gufo}, path="/v1/chat/completions") == ""
    assert pin_audit.leak(q8e, payload={"id_slot": 3}, path="/slots/2?action=save") == ""
    assert pin_audit.leak("not-a-model", payload={"id_slot": 3}) == ""


async def test_a_leak_is_recorded_as_a_box_event(recorded: list) -> None:
    await pin_audit.check(_served(GUFO), payload={"id_slot": 1})
    await pin_audit.check(_served(GUFO), payload={})
    assert recorded == [
        (box_events.SLOT_PIN_ON_UNPINNED_ENGINE, _served(GUFO), "id_slot in the request body")
    ]


async def test_the_gateway_audits_what_it_sends_upstream(
    recorded: list, tmp_path: pathlib.Path
) -> None:
    served = _served(GUFO)

    def handle(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/running":
            return httpx.Response(200, json={"running": [{"model": served, "state": "ready"}]})
        return httpx.Response(200, json={})

    gw = LocalGatewayClient(
        "http://gw:8080/v1",
        transport=httpx.MockTransport(handle),
        models_dir=str(tmp_path),
    )
    await gw._upstream_post(served, "test", "/slots/0?action=save", {"filename": "x"})
    assert [r[2] for r in recorded] == ["slot action /slots/0?action=save"]
