"""Per-slot context fill for one turn, folded from its event stream.

A chat engages more than one KV slot: jerv's own turns run in the chat slot, a plan step in
the scheduled slot, every sub-agent and deep-research child in the research slot. The meter's
headline is the latest turn's fill; this tally is what lets it also list each slot the chat
touched, against that slot's own cap. Persisted onto `AgentSession.context_slots` at settle.
"""

from typing import TypedDict

from jbrain.agent.contracts import SubagentUsageEvent, UsageEvent
from jbrain.llm.slot_roles import SlotRole


class SlotFill(TypedDict):
    used: int
    window: int


class SlotUsageTally:
    def __init__(self) -> None:
        self.slots: dict[str, SlotFill] = {}

    def feed(self, event: object) -> None:
        if isinstance(event, UsageEvent):
            if event.slot:
                # A ReAct context only grows within a turn, so the latest event is its fullest.
                self.slots[event.slot] = {
                    "used": event.input_tokens + event.output_tokens,
                    "window": event.context_window,
                }
        elif isinstance(event, SubagentUsageEvent):
            # Many children share the research slot, one after another: the slot's figure is
            # the fullest any of them got this turn, the one that came closest to its cap.
            key = SlotRole.RESEARCH.value
            prior = self.slots.get(key)
            if prior is None or event.used >= prior["used"]:
                self.slots[key] = {"used": event.used, "window": event.context_window}
