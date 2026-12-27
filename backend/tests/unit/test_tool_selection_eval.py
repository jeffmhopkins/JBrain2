"""The tool-selection eval: the fixture stays true to jerv's real tools, mode b changes only
descriptions, and a run reports passes, picks and failed calls as separate things."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator, Iterator, Sequence
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request

from jbrain import model_calls
from jbrain.agent.agents import JERV_TOOLS
from jbrain.agent.loop import TURN_MAX_TOKENS
from jbrain.agent.tool_catalog import AUTHORED
from jbrain.agent.tool_usage import PersonaTurns, ToolUsage
from jbrain.api import debug
from jbrain.evals import tool_selection as ts
from jbrain.llm.slot_roles import SlotRole
from jbrain.llm.types import LlmTool, LlmTurn, LlmUsage, ToolCall
from tests.unit.test_debug_api import _auth, debug_client  # noqa: F401 - fixture


@pytest.fixture(autouse=True)
def _no_eval_running() -> Iterator[None]:
    """A test that fails mid-run must not leave the single-run guard set for the next."""
    debug._TOOL_EVAL_RUNNING.clear()
    yield
    debug._TOOL_EVAL_RUNNING.clear()


def _tool(name: str, description: str = "Does a thing. And much more besides.") -> LlmTool:
    return LlmTool(name=name, description=description, input_schema={"type": "object"})


def test_every_expected_tool_is_one_jerv_holds() -> None:
    """A case that expects a renamed or retired tool can never pass, and reads as a model miss."""
    cases = ts.load_cases()
    assert len(cases) >= 30
    for case in cases:
        assert case.expect or case.avoid, case.name
        assert not (case.expect and case.avoid), case.name
        for name in (*case.expect, *case.avoid):
            assert name == ts.NO_TOOL or name in JERV_TOOLS, (case.name, name)


def test_the_fixture_asks_for_helpers_both_ways_under_both_run_modes() -> None:
    """A fixture of only should-spawn cases would score an over-delegating prompt as perfect."""
    helper = [c for c in ts.load_cases() if c.name.startswith("helpers_")]
    assert len(helper) >= 20
    assert all(c.helpers in ("beside", "serial") for c in helper)
    for mode in ("beside", "serial"):
        assert any(c.helpers == mode and c.expect == ("spawn_subagent",) for c in helper)
        assert any(c.helpers == mode and c.avoid == ("spawn_subagent",) for c in helper)


def test_an_avoid_case_passes_on_any_pick_but_the_ones_it_names() -> None:
    result = ts.CaseResult(name="n", expect=(), avoid=("spawn_subagent",))
    result.picks = ["web_search", ts.NO_TOOL, "spawn_subagent", "plan"]
    assert result.passes == 3


def test_an_avoid_case_is_skipped_when_the_box_offers_nothing_it_avoids() -> None:
    case = ts.SelectionCase(name="n", probe="p", expect=(), tests="t", avoid=("spawn_subagent",))
    assert not ts.offered_case(case, {"web_search"})
    assert ts.offered_case(case, {"web_search", "spawn_subagent"})


def test_case_names_are_unique_so_a_case_can_be_rerun_by_name() -> None:
    names = [c.name for c in ts.load_cases()]
    assert len(names) == len(set(names))


def test_the_fixture_keeps_no_tool_controls() -> None:
    assert sum(1 for c in ts.load_cases() if c.expect == (ts.NO_TOOL,)) >= 3


def test_every_authored_summary_names_a_jerv_tool() -> None:
    assert set(AUTHORED) <= JERV_TOOLS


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
    out = ts.build_tools(base, "b", frozenset({"web_search"}), _tool("tool_explain"))

    by_name = {t.name: t for t in out}
    assert by_name["web_search"].description == long
    assert by_name["analyze_stream"].description == long  # its prose carries a constraint
    assert by_name["weather"].description == AUTHORED["weather"]
    assert by_name["zzz_unlisted"].description == "First sentence here."
    # Every tool stays callable with its exact schema, in the same order, with the explainer
    # where the live list sorts it.
    # (before the first name that sorts after it: this base is not in the registry's order).
    assert [t.name for t in out] == ["tool_explain", *[t.name for t in base]]
    assert all(t.input_schema == {"type": "object"} for t in out)


def test_mode_b_with_the_core_is_the_live_catalog() -> None:
    from jbrain.agent import tool_catalog as tc

    long = "First sentence here. " + "More detail. " * 20
    full = [_tool(n, long) for n in ("analyze_image", "canvas", "weather")]
    explain = _tool("tool_explain")
    live = tc.catalog([*full[:2], explain, full[2]])
    assert ts.build_tools(full, "b", tc.CORE, explain) == live


def test_first_pick_skips_bookkeeping_and_reads_a_plain_answer_as_no_tool() -> None:
    assert ts.first_pick([]) == (ts.NO_TOOL, False)
    assert ts.first_pick([("name_session", {})]) == (ts.NO_TOOL, False)
    picked = ts.first_pick([("name_session", {}), ("weather", {}), ("web_search", {})])
    assert picked == ("weather", False)


def test_asking_for_the_guide_first_counts_as_choosing_the_tool_it_names() -> None:
    """Mode b tells the model to read `tool_explain` when a summary is not enough; scoring
    that as a miss would mark mode b down for doing what it asks."""
    assert ts.first_pick([("tool_explain", {"name": "weather"})]) == ("weather", True)
    assert ts.first_pick([("tool_explain", {})]) == ("tool_explain", True)


def test_a_case_is_scored_only_when_the_box_offers_one_of_its_answers() -> None:
    radio = ts.SelectionCase(name="r", probe="p", expect=("sdr_listen",), tests="t")
    hello = ts.SelectionCase(name="h", probe="p", expect=(ts.NO_TOOL,), tests="t")
    assert not ts.offered_case(radio, {"weather"})
    assert ts.offered_case(radio, {"sdr_listen"})
    assert ts.offered_case(hello, set())


async def test_a_run_counts_passes_and_keeps_errors_apart_from_picks() -> None:
    cases = [
        ts.SelectionCase(name="rain", probe="rain?", expect=("weather",), tests="t"),
        ts.SelectionCase(name="hi", probe="hi", expect=(ts.NO_TOOL,), tests="t"),
    ]
    answers: dict[str, list[Any]] = {
        "rain?": [
            [("weather", {})],
            [("web_search", {})],
            RuntimeError("gateway 500"),
            [("tool_explain", {"name": "weather"})],
        ],
        "hi": [[], [], ts.CutOff(), []],
    }

    async def converse(
        _system: str, _tools: Sequence[LlmTool], user_text: str, _helpers: str | None
    ) -> tuple[list[tuple[str, dict[str, Any]]], int]:
        answer = answers[user_text].pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer, 100

    results = await ts.run_cases(converse, system="s", tools=[], cases=cases, repeats=4)

    rain, hi = results
    assert (rain.passes, rain.runs, rain.explained) == (2, 4, 1)
    assert rain.pick_counts() == {"weather": 2, "web_search": 1}
    assert rain.errors == ["gateway 500"]
    # A reply cut off before choosing is an error, never a free pass for a no-tool case.
    assert (hi.passes, hi.runs) == (3, 4)
    assert hi.errors == ["cut off at the token cap before choosing"]


class _Router:
    def __init__(self, picks: list[str]) -> None:
        self.picks = picks
        self.calls: list[dict[str, Any]] = []
        self.release: Any = None
        self.engine = "standard"

    async def effective_spec(self, _task: str, _strength: str | None = None) -> tuple[str, str]:
        return "local", "qwen4-test"

    async def active_engine(self) -> str:
        return self.engine

    async def converse(self, task: str, **kw: Any) -> LlmTurn:
        if self.release is not None:
            await self.release.wait()
        self.calls.append({"task": task, "about": model_calls.current(), **kw})
        name = self.picks[(len(self.calls) - 1) % len(self.picks)]
        if name == "CUT":
            return LlmTurn(
                text="",
                tool_calls=[],
                stop_reason="max_tokens",
                usage=LlmUsage(input_tokens=1000, output_tokens=16384),
            )
        return LlmTurn(
            text="",
            tool_calls=[ToolCall(id="c", name=name, arguments={})] if name else [],
            stop_reason="tool_use" if name else "end_turn",
            usage=LlmUsage(input_tokens=1000, output_tokens=10),
        )


class _Registry:
    def get(self, name: str) -> Any:
        return SimpleNamespace(as_llm_tool=lambda: _tool(name))


def _request(router: _Router) -> Request:
    app = FastAPI()
    app.state.debug_jobs = {}
    app.state.debug_job_tasks = set()
    app.state.llm_router = router
    app.state.agent_registry = _Registry()
    return Request({"type": "http", "app": app, "headers": [], "method": "POST", "path": "/"})


async def test_the_eval_route_scores_the_fixture_with_jervs_own_prompt_and_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    async def fake_prime(
        _registry: Any, served: str | None, agent: str, *, full: bool = False
    ) -> Any:
        seen["served"], seen["agent"], seen["full"] = served, agent, full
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
    # Mode b is briefed from the full list, so its hot set is the only core in play.
    assert seen == {"served": "qwen4-test", "agent": "jerv", "full": True}
    assert (out.passes, out.runs) == (2, 4)
    assert [c.name for c in out.cases] == ["forecast", "thanks"]
    assert out.cases[1].picks == {"weather": 2}
    assert out.mean_input_tokens == 1000
    assert out.tool_count == 3  # mode b adds tool_explain
    assert out.skipped == []
    first = router.calls[0]
    assert first["system"] == "JERV PROMPT"
    # The turn's date line leads, as on a real turn, and the turn's own output cap applies.
    assert len(first["messages"]) == 2
    assert first["messages"][0].text.startswith("[current date & time")
    assert first["messages"][1].text == "is it going to rain in Titusville tomorrow?"
    assert first["max_tokens"] == TURN_MAX_TOKENS
    # A console run must not overwrite the warm jerv prefix in the interactive slot.
    assert first["slot_role"] == SlotRole.WORKSHOP
    # Box vitals lists each probe as the eval and its case, never as one long chat turn.
    about = first["about"]
    assert (about.activity, about.kind, about.purpose) == (
        model_calls.JOBS,
        "Tool eval",
        "Case forecast",
    )
    assert router.calls[-1]["about"].purpose == "Case thanks"


async def test_a_helper_case_is_sent_its_own_run_mode_and_others_the_boxes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_prime(_registry: Any, _served: str | None, _agent: str, **_: Any) -> Any:
        return "P", [_tool("weather"), _tool("web_search"), _tool("spawn_subagent")], frozenset()

    monkeypatch.setattr(debug, "prime_inputs", fake_prime)
    router = _Router(["web_search"])
    router.engine = "gufo"
    request = _request(router)

    submitted = await debug.tool_eval(
        debug.ToolEvalRequest(
            repeats=1, cases=["forecast", "helpers_serial_compare", "helpers_compare_four"]
        ),
        request,
        cast(Any, object()),
    )
    for task in list(request.app.state.debug_job_tasks):
        await task

    job = request.app.state.debug_jobs[submitted.job_id]
    assert job["status"] == "done", job["error"]
    out = cast(debug.ToolEvalOut, job["result"])
    by_name = {c.name: c for c in out.cases}
    # An avoid case passes on a search; a should-spawn case does not.
    assert by_name["helpers_serial_compare"].passes == 1
    assert by_name["helpers_serial_compare"].avoid == ["spawn_subagent"]
    assert by_name["helpers_compare_four"].passes == 0
    line = {
        call["messages"][-1].text: call["messages"][1].text.splitlines()[1] for call in router.calls
    }
    probes = {c.name: c.probe for c in ts.load_cases()}
    assert "beside you" in line[probes["forecast"]]  # the box is on Gufo
    assert "ONE AT A TIME" in line[probes["helpers_serial_compare"]]
    assert "beside you" in line[probes["helpers_compare_four"]]


async def test_a_case_whose_tools_the_box_lacks_is_skipped_not_missed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_prime(_registry: Any, _served: str | None, _agent: str, **_: Any) -> Any:
        return "P", [_tool("weather")], frozenset()

    monkeypatch.setattr(debug, "prime_inputs", fake_prime)
    router = _Router(["CUT"])
    request = _request(router)
    submitted = await debug.tool_eval(
        debug.ToolEvalRequest(repeats=1, cases=["radio_listen", "hello"]),
        request,
        cast(Any, object()),
    )
    for task in list(request.app.state.debug_job_tasks):
        await task

    out = cast(debug.ToolEvalOut, request.app.state.debug_jobs[submitted.job_id]["result"])
    assert out.skipped == ["radio_listen"]
    assert [c.name for c in out.cases] == ["hello"]
    # Cut off before choosing: an error, so the no-tool control does not pass by default.
    assert (out.cases[0].passes, out.cases[0].runs) == (0, 1)
    assert out.cases[0].errors


async def test_only_one_eval_runs_at_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_prime(_registry: Any, _served: str | None, _agent: str, **_: Any) -> Any:
        return "P", [_tool("weather")], frozenset()

    monkeypatch.setattr(debug, "prime_inputs", fake_prime)
    router = _Router(["weather"])
    router.release = asyncio.Event()
    request = _request(router)
    body = debug.ToolEvalRequest(repeats=1, cases=["forecast"])
    await debug.tool_eval(body, request, cast(Any, object()))
    with pytest.raises(HTTPException) as busy:
        await debug.tool_eval(body, request, cast(Any, object()))
    assert busy.value.status_code == 409

    router.release.set()
    for task in list(request.app.state.debug_job_tasks):
        await task
    # Free again once the run ends.
    again = await debug.tool_eval(body, request, cast(Any, object()))
    for task in list(request.app.state.debug_job_tasks):
        await task
    assert request.app.state.debug_jobs[again.job_id]["status"] == "done"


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


async def test_a_run_that_fails_while_building_its_prompt_frees_the_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken_prime(_registry: Any, _served: str | None, _agent: str) -> Any:
        raise RuntimeError("no route for agent.turn")

    monkeypatch.setattr(debug, "prime_inputs", broken_prime)
    request = _request(_Router(["weather"]))
    body = debug.ToolEvalRequest(repeats=1, cases=["forecast"])
    failed = await debug.tool_eval(body, request, cast(Any, object()))
    for task in list(request.app.state.debug_job_tasks):
        await task
    assert request.app.state.debug_jobs[failed.job_id]["status"] == "error"
    # Not stuck: the next run is accepted rather than refused as busy.
    again = await debug.tool_eval(body, request, cast(Any, object()))
    for task in list(request.app.state.debug_job_tasks):
        await task
    assert again.job_id != failed.job_id


def test_both_routes_need_a_token(debug_client: tuple[TestClient, str]) -> None:  # noqa: F811
    client, _ = debug_client
    assert client.get("/api/debug/tool-usage").status_code == 401
    assert client.post("/api/debug/tool-eval", json={}).status_code == 401


def test_usage_route_reads_on_a_read_only_owner_session(
    debug_client: tuple[TestClient, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, key = debug_client
    seen: dict[str, Any] = {}

    class _Session:
        async def execute(self, statement: Any) -> None:
            seen.setdefault("statements", []).append(str(statement))

    @contextlib.asynccontextmanager
    async def fake_scoped(_maker: Any, ctx: Any) -> AsyncIterator[_Session]:
        seen["ctx"] = ctx
        yield _Session()

    async def fake_usage(_session: Any, *, days: int, persona: str | None) -> Any:
        seen["args"] = (days, persona)
        row = ToolUsage("jerv", "weather", 3, 1, 2, None, 5)
        return [PersonaTurns("jerv", 5)], [row]

    monkeypatch.setattr(debug, "scoped_session", fake_scoped)
    monkeypatch.setattr(debug, "tool_usage", fake_usage)
    got = client.get("/api/debug/tool-usage?days=7&persona=jerv", headers=_auth(key))

    assert got.status_code == 200
    body = got.json()
    assert body["turns"] == [{"persona": "jerv", "turns": 5}]
    assert body["tools"][0] == {
        "persona": "jerv",
        "tool": "weather",
        "calls": 3,
        "failed": 1,
        "sessions": 2,
        "last_at": None,
        "listed_turns": 5,
    }
    assert seen["args"] == (7, "jerv")
    assert seen["ctx"].principal_kind == "owner"
    assert seen["statements"] == ["SET TRANSACTION READ ONLY"]
    assert client.get("/api/debug/tool-usage?days=0", headers=_auth(key)).status_code == 422


def test_a_misspelt_helper_mode_fails_the_load(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = {"name": "n", "probe": "p", "avoid": ["spawn_subagent"], "tests": "t"}
    (tmp_path / "jerv.json").write_text(json.dumps([{**case, "helpers": "besides"}]))
    monkeypatch.setattr(ts, "CASES_DIR", tmp_path)
    with pytest.raises(ValueError, match="unknown helpers mode"):
        ts.load_cases()
