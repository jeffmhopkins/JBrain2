"""The wire-side check that nothing pins a slot on an engine that does not pin slots.

Gufo hands out its own sessions (`local_catalog.pins_slots` is False for it), and every slot
path is gated on that. This is the proof the gates hold where it counts: at each point a
request actually leaves for the engine, a body carrying `id_slot` or a `/slots/{i}?action=`
call to such a model is recorded as a box event, so the debug console can read the count
across the api and the worker (GUFO_ENGINE_PLAN G2 exit: it stays at zero while Gufo serves).
"""

from __future__ import annotations

import re
from collections.abc import Mapping

import structlog

from jbrain import box_events
from jbrain.llm import local_catalog

log = structlog.get_logger()

_SLOT_ACTION = re.compile(r"/slots/\d+\?action=")


def leak(served_model: str, *, payload: Mapping[str, object] | None = None, path: str = "") -> str:
    """What about this outgoing request pins a slot on a model whose engine does not, or ""."""
    model = local_catalog.get_by_served(served_model)
    if model is None or model.pins_slots:
        return ""
    if payload is not None and "id_slot" in payload:
        return "id_slot in the request body"
    if _SLOT_ACTION.search(path):
        return f"slot action {path}"
    return ""


async def check(
    served_model: str, *, payload: Mapping[str, object] | None = None, path: str = ""
) -> None:
    """Record a leak as a box event; never blocks or fails the request (a narration)."""
    what = leak(served_model, payload=payload, path=path)
    if not what:
        return
    log.error("llm.slot_pin_on_unpinned_engine", model=served_model, what=what)
    await box_events.record(
        box_events.SLOT_PIN_ON_UNPINNED_ENGINE, served_model, detail=what, status="failed"
    )
