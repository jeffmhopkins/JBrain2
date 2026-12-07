"""Per-slot context fill for one turn, folded from its event stream.

A chat engages more than one KV slot: jerv's own turns run in the chat slot, a plan step in
the scheduled slot, every sub-agent and deep-research child in the research slot. The meter's
headline is the latest turn's fill; this tally is what lets it also list each slot the chat
touched, against that slot's own cap. Persisted onto `AgentSession.context_slots` at settle.
"""

import time
from typing import TypedDict

from jbrain.agent.contracts import SubagentUsageEvent, UsageEvent
from jbrain.llm.slot_roles import SlotRole


class SlotFill(TypedDict):
    used: int
    window: int


# The chat that last ran in each role, as this process saw it: session id and when. The
# Context sheet's "this chat" tag reads it for a role's warm slot. A conversation slot's own
# record lives in the disk store's slot map (`KvPrefixStore.slot_rows`), which knows which slot
# a chat was placed in; this one covers the keyless roles a chat reaches (plan steps, research
# children). Turns the worker runs never land here, so a slot it took over still reads as the
# last api chat's; the live fill beside it is what keeps that honest. Lost on restart, like the
# slots themselves.
_holders: dict[str, tuple[str, float]] = {}


def note_holder(slot: str, session_id: str) -> None:
    _holders[slot] = (session_id, time.time())


def holder_of(slot: str) -> str | None:
    held = _holders.get(slot)
    return None if held is None else held[0]


class SlotUsageTally:
    def __init__(self, session_id: str | None = None) -> None:
        self.slots: dict[str, SlotFill] = {}
        # The chat this turn belongs to: every slot it fills is noted as that chat's.
        self._session_id = session_id

    def feed(self, event: object) -> None:
        if isinstance(event, UsageEvent):
            if event.slot:
                # A ReAct context only grows within a turn, so the latest event is its fullest.
                self.slots[event.slot] = {
                    "used": event.input_tokens + event.output_tokens,
                    "window": event.context_window,
                }
                if self._session_id is not None:
                    note_holder(event.slot, self._session_id)
        elif isinstance(event, SubagentUsageEvent):
            # Many children share the research slot, one after another: the slot's figure is
            # the fullest any of them got this turn, the one that came closest to its cap.
            key = SlotRole.RESEARCH.value
            prior = self.slots.get(key)
            if prior is None or event.used >= prior["used"]:
                self.slots[key] = {"used": event.used, "window": event.context_window}
            if self._session_id is not None:
                note_holder(key, self._session_id)
