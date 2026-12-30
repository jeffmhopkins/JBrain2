"""A third identical attempt at a failed call is refused, not run (agent/failed_repeat.py)."""

from jbrain.agent.contracts import DoneEvent, ToolResultEvent, ToolSpec
from jbrain.agent.failed_repeat import REPEATS_ALLOWED, FailedCalls
from jbrain.agent.loop import AgentLoop, Guardrails, ToolContext, ToolOutput
from jbrain.agent.toolfile import ToolFile
from jbrain.agent.toolregistry import RegisteredTool, ToolHandler, ToolRegistry
from jbrain.db.session import SessionContext
from jbrain.llm import FakeLlmClient, LlmRouter, LlmTurn, LlmUsage, ToolCall, UserMessage

OWNER = SessionContext(principal_kind="owner")


def tool(name: str, handler: ToolHandler, *, mutating: bool = False) -> RegisteredTool:
    spec = ToolSpec(
        name=name, version=1, params={"type": "object"}, permission="read", mutating=mutating
    )
    return RegisteredTool(toolfile=ToolFile(spec=spec, description=name), handler=handler)


def calling(*calls: tuple[str, dict]) -> list[LlmTurn]:
    turns = [
        LlmTurn("", (ToolCall(f"c{i}", name, args),), "tool_use", LlmUsage(1, 1))
        for i, (name, args) in enumerate(calls)
    ]
    return [*turns, LlmTurn("done", (), "end_turn", LlmUsage(1, 1))]


async def results(turns: list[LlmTurn], *tools: RegisteredTool) -> list[ToolResultEvent]:
    fake = FakeLlmClient(turns=turns, stream_chunks=[])
    router = LlmRouter({"local": fake}, {"agent.turn": ("local", "test-model")})
    loop = AgentLoop(
        router, ToolRegistry(list(tools)), guardrails=Guardrails(max_consecutive_tool_errors=10)
    )
    events = [
        e
        async for e in loop.run_stream(
            session=OWNER, scopes=("general",), conversation=[UserMessage(text="go")]
        )
    ]
    assert any(isinstance(e, DoneEvent) for e in events)
    return [e for e in events if isinstance(e, ToolResultEvent)]


class Counting:
    def __init__(self, *, fail: bool = True, raises: bool = False) -> None:
        self.runs = 0
        self.fail = fail
        self.raises = raises

    async def __call__(self, arguments: dict, ctx: ToolContext) -> ToolOutput:
        self.runs += 1
        if self.raises:
            raise RuntimeError("down")
        return ToolOutput("edit needs `id`", failed=self.fail, result_brief="nothing applied")


async def test_the_third_identical_failed_call_is_refused_without_running() -> None:
    canvas = Counting()
    same = ("canvas", {"ops": [{"op": "edit", "find": "a"}]})
    got = await results(calling(same, same, same, same), tool("canvas", canvas))
    assert canvas.runs == REPEATS_ALLOWED
    assert [r.ok for r in got] == [False] * 4
    assert "already failed 2 times" in got[2].summary
    assert "edit needs `id`" in got[2].summary


async def test_a_raised_error_gets_one_identical_retry_too() -> None:
    flaky = Counting(raises=True)
    got = await results(calling(*[("fetch", {"u": 1})] * 3), tool("fetch", flaky))
    assert flaky.runs == 2
    assert "Not run" in got[2].summary


async def test_changed_arguments_still_run() -> None:
    canvas = Counting()
    calls = [("canvas", {"n": i}) for i in range(4)]
    await results(calling(*calls), tool("canvas", canvas))
    assert canvas.runs == 4


async def test_a_failed_step_is_refused_as_a_failed_step_not_an_error() -> None:
    # Spawn's refusals and a 429 stay out of the consecutive-error cap; their stand-in does too.
    canvas = Counting()
    same = ("canvas", {"x": 1})
    got = await results(calling(same, same, same), tool("canvas", canvas))
    assert got[2].failed and "Not run" in got[2].summary


async def test_another_tool_working_lets_the_failed_call_run_again() -> None:
    # A search that puts a URL in provenance before a save, or helpers collected first.
    query, waited = Counting(), Counting(fail=False)
    same = ("location_query", {"q": "home"})
    await results(
        calling(same, same, ("web_search", {}), same, same, same),
        tool("location_query", query),
        tool("web_search", waited),
    )
    assert query.runs == 4


async def test_a_success_of_the_same_tool_lets_the_failed_call_run_again() -> None:
    canvas = Counting()
    ok = Counting(fail=False)

    async def either(arguments: dict, ctx: ToolContext) -> ToolOutput:
        return await (ok if arguments.get("good") else canvas)(arguments, ctx)

    bad, good = ("canvas", {"good": False}), ("canvas", {"good": True})
    await results(calling(bad, bad, good, bad), tool("canvas", either))
    assert canvas.runs == 3


def test_failures_in_a_row_are_counted_and_any_success_clears_them() -> None:
    memo = FailedCalls()
    memo.record("a", {}, ok=False, said="no", error=True)
    memo.record("b", {}, ok=False, said="no", error=False)
    memo.record("a", {}, ok=False, said="no", error=False)
    memo.record("b", {}, ok=False, said="no", error=False)
    a, b = memo.refusal("a", {}), memo.refusal("b", {})
    assert a and a.error and b and not b.error
    memo.record("c", {"x": 1}, ok=True, said="", error=False)
    assert memo.refusal("a", {}) is None and memo.refusal("b", {}) is None


def test_argument_order_does_not_make_a_new_call() -> None:
    memo = FailedCalls()
    for _ in range(REPEATS_ALLOWED):
        memo.record("t", {"a": 1, "b": 2}, ok=False, said="bad   \n  input", error=True)
    refused = memo.refusal("t", {"b": 2, "a": 1})
    assert refused and "bad input" in refused.text
