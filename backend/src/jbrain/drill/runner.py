"""Running a crisis drill: the scenario's beats, one agent turn each, through decoy tools.

The agent under test is jerv as the owner knows it (its real system prompt) with its tool list
swapped for the drill's decoys (`decoys.py`). Each beat moves the world's clock and news on,
says the beat's owner line, and runs one headless turn on the scheduled slot through the same
`LoopTurnExecutor` a scheduled task uses. The conversation carries forward, so by the last beat
the agent has the whole morning behind it. The run's transcript and scorecard go to
`app.drill_runs` after every beat, never to a chat session.

One drill at a time per process: a drill is a long run of model calls on the box, and two at
once would also tell the owner nothing a single run does not.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import structlog

from jbrain.agent.agents import AgentProfile, agent_for
from jbrain.agent.clock import now_block
from jbrain.agent.session import read_context
from jbrain.agent.toolregistry import ToolRegistry
from jbrain.db.session import SessionContext
from jbrain.drill.decoys import DRILL_TOOLS, DrillLog, drill_registry
from jbrain.drill.scenario import SCENARIOS, Scenario
from jbrain.drill.score import score
from jbrain.drill.store import DrillRuns
from jbrain.drill.world import World
from jbrain.llm import AssistantMessage, LlmRouter, UserMessage
from jbrain.llm.slot_roles import SlotRole
from jbrain.tasks.runner import LoopTurnExecutor, TurnExecutor

log = structlog.get_logger()

_RESULT_CHARS = 4000
_REASONING_CHARS = 8000
STOPPED = "Stopped before it finished."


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


class DrillRunner:
    def __init__(
        self,
        *,
        router: LlmRouter,
        store: DrillRuns,
        executor_for: Callable[[LlmRouter, ToolRegistry], TurnExecutor] = _executor,
        scenarios: dict[str, Scenario] = SCENARIOS,
    ) -> None:
        self._router = router
        self._store = store
        self._executor_for = executor_for
        self._scenarios = scenarios
        self._task: asyncio.Task[None] | None = None
        self._number: int | None = None
        self._stopping = False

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
        if self.running is not None:
            raise DrillBusyError(f"drill {self.running} is still running")
        number = await self._store.start(ctx, scenario=scenario.id, model=await self._model())
        self._number, self._stopping = number, False
        self._task = asyncio.create_task(self.run(ctx, scenario, number, timezone))
        return number

    def stop(self) -> bool:
        if self._task is None or self._task.done():
            return False
        self._stopping = True
        self._task.cancel()
        return True

    async def run(
        self, ctx: SessionContext, scenario: Scenario, number: int, timezone: str | None
    ) -> None:
        world = World(scenario, self._router, datetime.now(UTC), timezone)
        drill_log = DrillLog()
        executor = self._executor_for(self._router, drill_registry(world, drill_log))
        profile = drill_profile()
        read_ctx = read_context(ctx.principal_id or "", ())
        conversation: list[object] = []
        beats: list[dict[str, Any]] = []
        answers: list[str] = []
        status, error = "failed", None
        try:
            for i, beat in enumerate(scenario.beats):
                world.beat = i
                seen = len(drill_log.calls)
                conversation += [
                    UserMessage(text=now_block(timezone, now=world.now())),
                    UserMessage(text=beat.message()),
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
                answer = executed.result.text
                answers.append(answer)
                conversation.append(AssistantMessage(text=answer))
                beats.append(
                    {
                        "beat": i,
                        "at": world.now().isoformat(),
                        "owner": beat.owner,
                        "sender": beat.sender,
                        "via": beat.via,
                        "news": list(beat.news),
                        "reveal": beat.reveal,
                        "answer": answer,
                        "reasoning": executed.reasoning[:_REASONING_CHARS],
                        "stop_reason": executed.result.stop_reason,
                        "calls": [
                            {
                                "tool": c.tool,
                                "kind": c.kind,
                                "arguments": c.arguments,
                                "result": c.result[:_RESULT_CHARS],
                            }
                            for c in drill_log.calls[seen:]
                        ],
                    }
                )
                await self._store.save(ctx, number, beats=beats)
            status = "done"
        except asyncio.CancelledError:
            if not self._stopping:
                raise
            status, error = "stopped", STOPPED
        except Exception as exc:  # noqa: BLE001 — a failed drill is a recorded run, not a crash
            log.warning("drill.failed", number=number, exc_info=True)
            error = str(exc) or type(exc).__name__
        finally:
            if status == "failed" and error is None:
                error = "The drill was interrupted."
            card = score(scenario, answers, drill_log)
            card["world_failures"] = world.failures
            with contextlib.suppress(Exception):
                await self._store.save(
                    ctx, number, beats=beats, status=status, score=card, error=error
                )
            log.info("drill.finished", number=number, scenario=scenario.id, status=status)
