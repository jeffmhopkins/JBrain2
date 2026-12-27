"""The head-math nudge (agent/head_math.py): what counts as arithmetic worked by hand, when the
note is due, and the loop folding it into jerv's next tool result. No model or database."""

import time

from jbrain.agent.head_math import MAX_NUDGES, MIN_WORKED, nudge, worked_figures
from jbrain.agent.loop import AgentLoop, ToolContext
from jbrain.llm import LlmTurn, LlmUsage, ToolCall, ToolResultMessage, UserMessage
from tests.unit.test_agent_loop import OWNER, make_tool, registry_with, stream_router_with

# The thinking of a real build step (Christmas Tree Ornaments, 2026-12-13), shortened.
BY_HAND = (
    "Raw is portrait 3072×4080. W/H = 4080/3072 = 1.328. Ball boxes ~ w 0.07*3072≈215,"
    " and the angel sits at 0.18 × 4080 = 734 from the top."
)
MATH = frozenset({"calculate", "run_python", "look"})


def test_multi_digit_products_and_quotients_count() -> None:
    worked = worked_figures(BY_HAND)
    assert len(worked) == 3
    assert worked[0].startswith("4080/3072")
    assert worked_figures("3.986008e14/2.59291e20 = 1.53728e-6") != []


def test_powers_and_thousands_separators_count_whole() -> None:
    assert worked_figures("2**16 = 65536") == ["2**16 = 65536"]
    assert worked_figures("6,371 * 2 = 12,742") == ["6,371 * 2 = 12,742"]


def test_a_long_blank_run_stays_linear() -> None:
    start = time.monotonic()
    assert worked_figures("12 * 34" + " " * 50_000 + "x") == []
    assert worked_figures("3 * ( 3072 ) = 9216") != []
    assert time.monotonic() - start < 1


def test_single_digit_sums_ranges_and_unworked_ratios_do_not() -> None:
    assert worked_figures("2*3 = 6, and 4/2 = 2. Rows run 156-192 = 36s.") == []
    assert worked_figures("800/2 = 400, 100 * 2 = 200, 10^3 = 1000") == []
    assert worked_figures("The canvas is 1920×1080 and the ratio 16/9.") == []


def test_the_note_needs_enough_figures_no_compute_call_and_a_compute_tool() -> None:
    assert nudge(BY_HAND, ["canvas"], MATH) is not None
    assert nudge(BY_HAND, ["canvas", "run_python"], MATH) is None
    assert nudge(BY_HAND, ["canvas"], {"canvas", "web_search"}) is None
    two = "a: 4080/3072 = 1.328, b: 0.07*3072 = 215"
    assert MIN_WORKED > 2
    assert nudge(two, ["canvas"], MATH) is None


def test_the_note_quotes_what_it_saw() -> None:
    note = nudge(BY_HAND, [], MATH)
    assert note is not None
    assert "3 figures" in note
    assert "4080/3072 = 1.328" in note


def _step(reasoning: str, i: int) -> LlmTurn:
    return LlmTurn("", (ToolCall(f"c{i}", "look", {}),), "tool_use", LlmUsage(1, 1), reasoning)


async def _run(turns: list[LlmTurn]) -> tuple[list, list]:
    async def _look(arguments: dict, ctx: ToolContext) -> str:
        return "seen"

    async def _calc(arguments: dict, ctx: ToolContext) -> str:
        return "42"

    router, fake = stream_router_with(turns)
    loop = AgentLoop(router, registry_with(make_tool("look", _look), make_tool("calculate", _calc)))
    rounds: list = []
    async for _ in loop.run_stream(
        session=OWNER, scopes=(), conversation=[UserMessage(text="go")], on_round=rounds.append
    ):
        pass
    sent = fake.stream_calls[-1]["messages"]
    results = [r for m in sent if isinstance(m, ToolResultMessage) for r in m.results]
    return results, rounds


async def test_the_loop_puts_the_note_on_the_next_result_and_records_it() -> None:
    results, rounds = await _run(
        [_step(BY_HAND, 1), LlmTurn("Done.", (), "end_turn", LlmUsage(1, 1))]
    )
    assert results[0].content.startswith("seen\n\n[A note from the box:")
    assert results[0].content == "seen" + rounds[0].suffixes["c1"]


async def test_a_turn_gets_at_most_two_notes_and_a_clean_step_none() -> None:
    turns = [_step(BY_HAND, i) for i in range(1, 5)]
    turns.insert(0, _step("Nothing to work out.", 0))
    results, _ = await _run([*turns, LlmTurn("Done.", (), "end_turn", LlmUsage(1, 1))])
    noted = [r for r in results if "[A note from the box:" in r.content]
    assert results[0].content == "seen"
    assert len(noted) == MAX_NUDGES
