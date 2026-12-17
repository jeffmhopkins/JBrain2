"""The tool-selection eval: the fixture stays true to jerv's real tools, mode b changes only
descriptions, and a run reports passes, picks and failed calls as separate things."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, cast

import pytest
from fastapi import FastAPI, HTTPException
from starlette.requests import Request

from jbrain.agent.agents import JERV_TOOLS
from jbrain.api import debug
from jbrain.evals import tool_selection as ts
from jbrain.llm.types import LlmTool, LlmTurn, LlmUsage, ToolCall


def _tool(name: str, description: str = "Does a thing. And much more besides.") -> LlmTool:
    return LlmTool(name=name, description=description, input_schema={"type": "object"})


def test_every_expected_tool_is_one_jerv_holds() -> None:
    """A case that expects a renamed or retired tool can never pass, and reads as a model miss."""
    cases = ts.load_cases()
    assert len(cases) >= 30
    for case in cases:
        assert case.expect, case.name
        for name in case.expect:
            assert name == ts.NO_TOOL or name in JERV_TOOLS, (case.name, name)


def test_case_names_are_unique_so_a_case_can_be_rerun_by_name() -> None:
    names = [c.name for c in ts.load_cases()]
    assert len(names) == len(set(names))


def test_the_fixture_keeps_no_tool_controls() -> None:
    assert sum(1 for c in ts.load_cases() if c.expect == (ts.NO_TOOL,)) >= 3


def test_every_authored_summary_names_a_jerv_tool() -> None:
    assert set(ts.AUTHORED) <= JERV_TOOLS


def test_today_is_the_live_list_unchanged() -> None:
    base = [_tool("a"), _tool("b")]
    assert ts.build_tools(base, "today", frozenset()) == base


def test_mode_b_shortens_only_descriptions_outside_the_hot_core() -> None:
    long = "First sentence here. " + "More detail. " * 200
    base = [
        _tool("web_search", long),
        _tool("analyze_stream", long),
        _tool("weather", long),
        _tool("zzz_unlisted", long),
    ]
    out = ts.build_tools(base, "b", frozenset({"web_search"}))

    by_name = {t.name: t for t in out}
    assert by_name["web_search"].description == long
    assert by_name["analyze_stream"].description == long  # its prose carries a constraint
    assert by_name["weather"].description == ts.AUTHORED["weather"]
    assert by_name["zzz_unlisted"].description == "First sentence here."
    # Every tool stays callable with its exact schema, in the same order, plus the explainer.
    assert [t.name for t in out] == [*[t.name for t in base], "tool_explain"]
    assert all(t.input_schema == {"type": "object"} for t in out[:-1])


def test_first_pick_skips_bookkeeping_and_reads_a_plain_answer_as_no_tool() -> None:
    assert ts.first_pick([]) == ts.NO_TOOL
    assert ts.first_pick(["name_session"]) == ts.NO_TOOL
    assert ts.first_pick(["name_session", "weather", "web_search"]) == "weather"


async def test_a_run_counts_passes_and_keeps_errors_apart_from_picks() -> None:
    cases = [
        ts.SelectionCase(name="rain", probe="rain?", expect=("weather",), tests="t"),
        ts.SelectionCase(name="hi", probe="hi", expect=(ts.NO_TOOL,), tests="t"),
    ]
    answers: dict[str, list[Any]] = {
        "rain?": [["weather"], ["web_search"], RuntimeError("gateway 500")],
        "hi": [[], [], []],
    }

    async def converse(
        _system: str, _tools: Sequence[LlmTool], user_text: str
    ) -> tuple[list[str], int]:
        answer = answers[user_text].pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer, 100

    results = await ts.run_cases(converse, system="s", tools=[], cases=cases, repeats=3)

    rain, hi = results
    assert (rain.passes, rain.runs) == (1, 3)
    assert rain.pick_counts() == {"weather": 1, "web_search": 1}
    assert rain.errors == ["gateway 500"]
    assert (hi.passes, hi.runs) == (3, 3)


class _Router:
    def __init__(self, picks: list[str]) -> None:
        self.picks = picks
        self.calls: list[dict[str, Any]] = []

    async def effective_spec(self, _task: str, _strength: str | None) -> tuple[str, str]:
        return "local", "qwen4-test"

    async def converse(self, task: str, **kw: Any) -> LlmTurn:
        self.calls.append({"task": task, **kw})
        name = self.picks[(len(self.calls) - 1) % len(self.picks)]
        return LlmTurn(
            text="",
            tool_calls=[ToolCall(id="c", name=name, arguments={})] if name else [],
            stop_reason="tool_use" if name else "end_turn",
            usage=LlmUsage(input_tokens=1000, output_tokens=10),
        )


def _request(router: _Router) -> Request:
    app = FastAPI()
    app.state.debug_jobs = {}
    app.state.debug_job_tasks = set()
    app.state.llm_router = router
    app.state.agent_registry = object()
    return Request({"type": "http", "app": app, "headers": [], "method": "POST", "path": "/"})


async def test_the_eval_route_scores_the_fixture_with_jervs_own_prompt_and_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    async def fake_prime(_registry: Any, served: str | None, agent: str) -> Any:
        seen["served"], seen["agent"] = served, agent
        return "JERV PROMPT", [_tool("weather"), _tool("web_search")], frozenset()

    monkeypatch.setattr(debug, "prime_inputs", fake_prime)
    router = _Router(["weather"])
    request = _request(router)

    submitted = await debug.tool_eval(
        debug.ToolEvalRequest(mode="b", repeats=2, cases=["forecast", "thanks"]),
        request,
        cast(Any, object()),
    )
    for task in list(request.app.state.debug_job_tasks):
        await task

    job = request.app.state.debug_jobs[submitted.job_id]
    assert job["status"] == "done", job["error"]
    out = cast(debug.ToolEvalOut, job["result"])
    assert seen == {"served": "qwen4-test", "agent": "jerv"}
    assert (out.passes, out.runs) == (2, 4)
    assert [c.name for c in out.cases] == ["forecast", "thanks"]
    assert out.cases[1].picks == {"weather": 2}
    assert out.mean_input_tokens == 1000
    assert out.tool_count == 3  # mode b adds tool_explain
    first = router.calls[0]
    assert first["system"] == "JERV PROMPT"
    # A console run must not overwrite the warm jerv prefix in the interactive slot.
    assert first.get("slot_role") is not None


async def test_the_eval_route_refuses_an_unknown_case_or_hot_tool() -> None:
    request = _request(_Router(["weather"]))
    with pytest.raises(HTTPException) as bad_case:
        await debug.tool_eval(
            debug.ToolEvalRequest(cases=["no_such_case"]), request, cast(Any, object())
        )
    assert bad_case.value.status_code == 400
    with pytest.raises(HTTPException) as bad_hot:
        await debug.tool_eval(
            debug.ToolEvalRequest(hot=["not_a_tool"]), request, cast(Any, object())
        )
    assert bad_hot.value.status_code == 400
