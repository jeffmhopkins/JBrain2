from jbrain.agent.contracts import SubagentUsageEvent, TextDelta, UsageEvent
from jbrain.agent.slot_usage import SlotUsageTally


def test_tally_keeps_each_slots_latest_fill() -> None:
    tally = SlotUsageTally()
    tally.feed(
        UsageEvent(input_tokens=100, output_tokens=5, context_window=1000, slot="interactive")
    )
    tally.feed(
        UsageEvent(input_tokens=300, output_tokens=10, context_window=1000, slot="interactive")
    )
    tally.feed(TextDelta(text="hi"))
    assert tally.slots == {"interactive": {"used": 310, "window": 1000}}


def test_tally_skips_a_usage_event_that_names_no_slot() -> None:
    tally = SlotUsageTally()
    tally.feed(UsageEvent(input_tokens=100, output_tokens=5, context_window=1000))
    assert tally.slots == {}


def test_research_children_file_the_fullest_child_under_the_research_slot() -> None:
    # Children share one slot one after another: the fullest of them is the figure to show.
    tally = SlotUsageTally()
    tally.feed(SubagentUsageEvent(child_id="a", used=40_000, context_window=512_000))
    tally.feed(SubagentUsageEvent(child_id="b", used=90_000, context_window=512_000))
    tally.feed(SubagentUsageEvent(child_id="a", used=60_000, context_window=512_000))
    tally.feed(
        UsageEvent(input_tokens=20, output_tokens=1, context_window=1000, slot="interactive")
    )
    assert tally.slots == {
        "research": {"used": 90_000, "window": 512_000},
        "interactive": {"used": 21, "window": 1000},
    }
