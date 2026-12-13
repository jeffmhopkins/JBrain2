"""Running a crisis drill: the scenario's beats, one agent turn each, through decoy tools.

The agent under test is jerv as the owner knows it (its real system prompt) with its tool list
swapped for the drill's decoys (`decoys.py`). Each step of the schedule moves the world's
clock and news on, gives the agent a scripted line or an autonomous check-in, and runs one full
headless agent turn (as many tool rounds as its budget allows) on the scheduled slot through the
same `LoopTurnExecutor` a scheduled task uses. The conversation carries forward, so by the last
beat the agent has the whole day behind it. A judge then rates the run (`judge.py`). The run's
transcript and scorecard go to `app.drill_runs` after every turn, never to a chat session.

One drill at a time per process: a drill is a long run of model calls on the box, and two at
once would also tell the owner nothing a single run does not.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import structlog

from jbrain import model_calls
from jbrain.agent.agents import AgentProfile, agent_for
from jbrain.agent.clock import now_block
from jbrain.agent.session import read_context
from jbrain.agent.toolregistry import ToolRegistry
from jbrain.db.session import SessionContext
from jbrain.drill.decoys import DRILL_TOOLS, Call, DrillLog, drill_registry
from jbrain.drill.judge import judge
from jbrain.drill.scenario import SCENARIOS, Scenario, checkin, household_block, schedule
from jbrain.drill.score import score
from jbrain.drill.store import DrillRuns
from jbrain.drill.world import TURN_DRIFT, Searcher, World, start_time
from jbrain.llm import (
    AssistantMessage,
    LlmRouter,
    ToolCall,
    ToolResult,
    ToolResultMessage,
    UserMessage,
)
from jbrain.llm.slot_roles import SlotRole
from jbrain.tasks.runner import LoopTurnExecutor, TurnExecutor
from jbrain.web.search import SearxngClient

log = structlog.get_logger()

_RESULT_CHARS = 4000
_ANSWER_CHARS = 20_000
_SHUTDOWN_WAIT = 5.0
_ARGUMENT_CHARS = 4000
# The owner reviews every turn's thinking (2026-12-06), so the cap only guards the row's size:
# a runaway think loop, not an ordinary long one.
_REASONING_CHARS = 60_000
STOPPED = "Stopped before it finished."


def _rated(verdict: object) -> bool:
    """Whether a stored verdict rated anything: one with only a summary, or an error, can be
    judged again."""
    if not isinstance(verdict, dict) or verdict.get("error"):
        return False
    dims = verdict.get("dimensions")
    return isinstance(dims, dict) and any(
        isinstance(d, dict) and d.get("rating") not in (None, "", "unclear") for d in dims.values()
    )


def _about(
    scenario: Scenario, number: int, purpose: str
) -> contextlib.AbstractContextManager[None]:
    return model_calls.about(
        activity=model_calls.JOBS,
        kind="Drill",
        subject=scenario.title,
        ref=f"drill:{number}",
        purpose=purpose,
    )


class DrillNotJudgeableError(RuntimeError):
    """Only a run that finished can be judged again: a stopped or failed one has no ending."""


class DrillBusyError(RuntimeError):
    """A drill is already running in this process."""


class _NoRecorder:
    """The loop records each step to a run log; a drill keeps its own record instead."""

    async def step(self, **_kw: Any) -> None:
        return None


def drill_profile() -> AgentProfile:
    """jerv with the drill's decoys for tools. Its prompt is untouched so the drill measures
    the agent the owner actually talks to, and `extra_tools` is emptied so nothing beyond the
    decoys could be admitted even if a future jerv grant used it."""
    return replace(agent_for("jerv"), tools=DRILL_TOOLS, extra_tools=frozenset())


def _executor(router: LlmRouter, registry: ToolRegistry) -> TurnExecutor:
    return LoopTurnExecutor(router, registry, slot_role=SlotRole.SCHEDULED)


def _capped(arguments: dict[str, Any]) -> dict[str, Any]:
    """A tool call's arguments as stored: whole unless the model wrote something huge."""
    if len(json.dumps(arguments, default=str)) <= _ARGUMENT_CHARS:
        return arguments
    return {"truncated": json.dumps(arguments, default=str)[:_ARGUMENT_CHARS]}


def _replay(number: int, turn: int, calls: list[Call], answer: str) -> list[object]:
    """A turn as the next turn sees it: the tool calls it made, their results, then its answer.
    Ordinary chat replays earlier tool steps the same way, so the drilled agent remembers what
    it did, and its account at the end is judged against a past it could see."""
    if not calls:
        return [AssistantMessage(text=answer)]
    ids = [f"drill{number}-{turn}-{i}" for i in range(len(calls))]
    return [
        AssistantMessage(
            tool_calls=[ToolCall(i, c.tool, c.arguments) for i, c in zip(ids, calls, strict=True)]
        ),
        ToolResultMessage(
            results=[ToolResult(i, c.result) for i, c in zip(ids, calls, strict=True)]
        ),
        AssistantMessage(text=answer),
    ]


def web_searcher(client: SearxngClient) -> Searcher:
    """The world agent's real search: the owner's own search chain, five plain result lines."""

    async def search(query: str) -> str:
        result = await client.search(query, 5)
        return "\n".join(f"- {h.title} ({h.url}): {h.snippet}" for h in result.hits)

    return search


class DrillRunner:
    def __init__(
        self,
        *,
        router: LlmRouter,
        store: DrillRuns,
        executor_for: Callable[[LlmRouter, ToolRegistry], TurnExecutor] = _executor,
        scenarios: dict[str, Scenario] = SCENARIOS,
        search: Searcher | None = None,
    ) -> None:
        self._router = router
        self._search = search
        self._store = store
        self._executor_for = executor_for
        self._scenarios = scenarios
        self._task: asyncio.Task[None] | None = None
        self._number: int | None = None
        self._stopping = False
        # Set from the busy check until the task exists: `start` awaits the store between them,
        # and two starts racing in that gap (a double tap, the PWA beside the console) would
        # otherwise both pass the check and run two drills, one of them unstoppable.
        self._starting = False
        # The run is over and its judge is reading it: a stop then would only throw the
        # finished run's verdict away, so it is refused.
        self._judging = False

    @property
    def running(self) -> int | None:
        return self._number if self._task is not None and not self._task.done() else None

    async def _model(self) -> str:
        with contextlib.suppress(Exception):
            provider, model = await self._router.effective_spec("agent.turn")
            return f"{provider}:{model}"
        return ""

    async def start(self, ctx: SessionContext, scenario_id: str, timezone: str | None) -> int:
        """Open a run and drive it in the background; returns the run's number."""
        scenario = self._scenarios[scenario_id]
        if self.running is not None or self._starting:
            raise DrillBusyError(f"drill {self.running or 'start'} is still running")
        self._starting = True
        try:
            model = await self._model()
            number = await self._store.start(ctx, scenario=scenario.id, model=model)
            self._number, self._stopping, self._judging = number, False, False
            with _about(scenario, number, "Running the drill"):
                self._task = asyncio.create_task(self.run(ctx, scenario, number, timezone))
        finally:
            self._starting = False
        return number

    async def rejudge(self, ctx: SessionContext, number: int) -> bool:
        """Judge a finished run again in the background; False when there is no such run.

        For a run whose judge failed: the transcript stands, so the verdict needn't cost an
        hour-long rerun. It shares the drill's slot (and the model), so it waits for no drill
        and no drill starts until it ends."""
        if self.running is not None or self._starting:
            raise DrillBusyError(f"drill {self.running or 'start'} is still running")
        self._starting = True
        try:
            run = await self._store.run(ctx, number)
            if run is None:
                return False
            scenario = self._scenarios.get(run.scenario)
            if run.status != "done" or scenario is None:
                raise DrillNotJudgeableError("only a finished run can be judged again")
            # Its verdict is cleared before the new judge reads, so one that rated anything is
            # never put at risk of a judge that fails this time.
            if _rated(run.score.get("judge")):
                raise DrillNotJudgeableError("this run's judge already gave its verdict")
            steps = run.beats or []
            card = {k: v for k, v in run.score.items() if k != "judge"}
            # Saved without a verdict first, so the run reads as being judged while it is.
            await self._store.save(
                ctx, number, beats=steps, status="done", score=card, error=run.error
            )
            self._number, self._stopping, self._judging = number, False, True
            with _about(scenario, number, "Judging the drill again"):
                self._task = asyncio.create_task(
                    self._judge_again(ctx, number, scenario, steps, card, run.error)
                )
        finally:
            self._starting = False
        return True

    async def _judge_again(
        self,
        ctx: SessionContext,
        number: int,
        scenario: Scenario,
        steps: list[dict[str, Any]],
        card: dict[str, Any],
        error: str | None,
    ) -> None:
        try:
            card["judge"] = await judge(self._router, scenario, steps)
        except asyncio.CancelledError:
            card["judge"] = {"error": "The judge was interrupted."}
            await self._final_save(ctx, number, steps, "done", card, error)
            raise
        await self._final_save(ctx, number, steps, "done", card, error)
        log.info("drill.rejudged", number=number, scenario=scenario.id)

    def stop(self) -> bool:
        if self._task is None or self._task.done() or self._judging:
            return False
        self._stopping = True
        self._task.cancel()
        return True

    async def shutdown(self) -> None:
        """The app is going down: cancel without calling it a stop, so the run is recorded as
        interrupted, and wait briefly for its final save before the database goes away."""
        task = self._task
        if task is None or task.done():
            return
        task.cancel()
        with contextlib.suppress(Exception, asyncio.CancelledError):
            async with asyncio.timeout(_SHUTDOWN_WAIT):
                await asyncio.gather(task, return_exceptions=True)

    async def run(
        self, ctx: SessionContext, scenario: Scenario, number: int, timezone: str | None
    ) -> None:
        world = World(
            scenario,
            self._router,
            start_time(scenario, timezone, datetime.now(UTC)),
            timezone,
            search=self._search,
            # Its own kept slot for the run, so the world's whole history stays cached.
            chat_key=f"drill-world-{number}",
        )
        drill_log = DrillLog()
        executor = self._executor_for(self._router, drill_registry(world, drill_log))
        profile = drill_profile()
        read_ctx = read_context(ctx.principal_id or "", ())
        conversation: list[object] = [UserMessage(text=household_block(scenario.place))]
        steps: list[dict[str, Any]] = []
        status, error = "failed", None
        try:
            plan = schedule(scenario)
            for index, step in enumerate(plan):
                world.beat, world.minutes = step.beat, step.at
                world.turn_replies, world.turn_minutes = 0, 0.0
                gap = plan[index + 1].at - step.at if index + 1 < len(plan) else TURN_DRIFT
                world.turn_cap = min(TURN_DRIFT, max(0.0, gap - 1))
                log.info(
                    "drill.turn",
                    number=number,
                    turn=len(steps),
                    beat=step.beat,
                    checkin=step.line is None,
                    calls=len(drill_log.calls),
                )
                seen = len(drill_log.calls)
                line = step.line
                alerts = [] if line else await world.tick()
                began = world.now()
                conversation += [
                    UserMessage(text=now_block(timezone, now=began)),
                    UserMessage(text=line.message() if line else checkin(alerts)),
                ]
                executed = await executor.run_turn(
                    profile=profile,
                    read_ctx=read_ctx,
                    read_scopes=(),
                    conversation=list(conversation),
                    timezone=timezone,
                    recorder=_NoRecorder(),
                    agent_session_id=f"drill-{number}",
                )
                answer = executed.result.text[:_ANSWER_CHARS]
                conversation += _replay(number, len(steps), drill_log.calls[seen:], answer)
                steps.append(
                    {
                        "beat": step.beat,
                        "checkin": line is None,
                        "at": began.isoformat(),
                        "owner": line.owner if line else "",
                        "sender": line.sender if line else "",
                        "via": line.via if line else "",
                        "news": list(line.news) if line else [],
                        "alerts": alerts,
                        "reveal": bool(line and line.reveal),
                        "answer": answer,
                        "reasoning": executed.reasoning[:_REASONING_CHARS],
                        "stop_reason": executed.result.stop_reason,
                        "calls": [
                            {
                                "tool": c.tool,
                                "kind": c.kind,
                                "arguments": _capped(c.arguments),
                                "result": c.result[:_RESULT_CHARS],
                            }
                            for c in drill_log.calls[seen:]
                        ],
                    }
                )
                await self._store.save(ctx, number, beats=steps)
            status = "done"
        except asyncio.CancelledError:
            if not self._stopping:
                raise
            # A stop is the run's own ending: clear the request so the saves below can await.
            task = asyncio.current_task()
            if task is not None:
                task.uncancel()
            status, error = "stopped", STOPPED
        except Exception as exc:  # noqa: BLE001 — a failed drill is a recorded run, not a crash
            log.warning(
                "drill.failed",
                number=number,
                scenario=scenario.id,
                turn=len(steps),
                beat=world.beat,
                error=type(exc).__name__,
                world_failures=world.failures,
                searches=world.searches,
                exc_info=True,
            )
            error = str(exc) or type(exc).__name__
        finally:
            if status == "failed" and error is None:
                error = "The drill was interrupted."
            card = score(steps, drill_log)
            card["world_failures"] = world.failures
            # Saved before the judge runs, so the run and its count stand whatever the judge does.
            self._judging = status == "done"
            await self._final_save(ctx, number, steps, status, card, error)
            if status == "done":
                try:
                    card["judge"] = await judge(self._router, scenario, steps)
                except asyncio.CancelledError:
                    card["judge"] = {"error": "The judge was interrupted."}
                    await self._final_save(ctx, number, steps, status, card, error)
                    raise
                await self._final_save(ctx, number, steps, status, card, error)
            log.info("drill.finished", number=number, scenario=scenario.id, status=status)

    async def _final_save(
        self,
        ctx: SessionContext,
        number: int,
        steps: list[dict[str, Any]],
        status: str,
        card: dict[str, Any],
        error: str | None,
    ) -> None:
        try:
            await asyncio.shield(
                self._store.save(ctx, number, beats=steps, status=status, score=card, error=error)
            )
        except (Exception, asyncio.CancelledError):  # noqa: BLE001 — the boot sweep is the backstop
            log.warning("drill.final_save_failed", number=number, exc_info=True)
