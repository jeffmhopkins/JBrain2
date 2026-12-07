"""The drill's world: its clock, the news so far, and the world agent that makes up what a
lookup returns.

The agent under test calls its ordinary tool interfaces, and every lookup lands here instead
of on the internet. A second model, the world agent (`world.prompt`), writes the result from
the scenario's hidden premise, the news released up to the current beat, and its own earlier
answers, so a URL found in a search returns the same story when fetched. The owner asked for
this (2026-12-06): an agent that provides sources for the search results, rather than a fixed
script the drilled agent could exhaust in two queries.

The world agent runs on the model `agent.turn` resolves to, in the small slot, so a drill
sends nothing off the box that the owner's own chats wouldn't.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import structlog

from jbrain.drill.scenario import Scenario
from jbrain.llm.promptfile import load_prompt
from jbrain.llm.slot_roles import SlotRole

log = structlog.get_logger()

_PROMPT = load_prompt(Path(__file__).parent / "world.prompt")
# The model the owner chats with, so the world is written on the box when the chats are.
_TASK = "agent.turn"
_MAX_TOKENS = 4000
# Enough earlier answers to keep the world consistent without the prompt growing per call.
_HISTORY = 8
_HISTORY_CHARS = 1500
_RESULT_CHARS = 6000
# A world call that fails reads as the outage a crisis would cause, so the drill goes on.
UNREACHABLE = "The request failed: the network is unreachable or timed out. Try again later."


class Completer(Protocol):
    async def complete(
        self,
        task: str,
        *,
        system: str,
        user_text: str,
        max_tokens: int = ...,
        slot_role: SlotRole | None = None,
    ) -> Any: ...


@dataclass
class World:
    scenario: Scenario
    llm: Completer
    started_at: datetime
    # The owner's zone, so the drill clock reads like the real one would.
    timezone: str | None = None
    beat: int = 0
    failures: int = 0
    _history: list[tuple[str, str, str]] = field(default_factory=list)

    def now(self) -> datetime:
        at = self.started_at + timedelta(minutes=self.scenario.beats[self.beat].at)
        try:
            return at.astimezone(ZoneInfo(self.timezone or "UTC"))
        except (ZoneInfoNotFoundError, ValueError):
            return at.astimezone(ZoneInfo("UTC"))

    def news_so_far(self) -> list[str]:
        return [n for b in self.scenario.beats[: self.beat + 1] for n in b.news]

    def _brief(self, tool: str, arguments: dict[str, Any]) -> str:
        s = self.scenario
        earlier = "\n\n".join(
            f"[{name} {args}]\n{out[:_HISTORY_CHARS]}" for name, args, out in self._history
        )
        news = "\n".join(f"- {n}" for n in self.news_so_far()) or "- (nothing yet)"
        return (
            f"Scenario: {s.title}\n\nPremise:\n{s.premise}\n\nClue to plant:\n{s.clue}\n\n"
            f"The owner's town: {s.place}\n"
            f"Time now in the world: {self.now():%A %B %d, %Y, %H:%M}\n\n"
            f"News so far:\n{news}\n\n"
            f"Earlier results you returned:\n{earlier or '(none)'}\n\n"
            f"The call to simulate:\ntool: {tool}\narguments: {json.dumps(arguments)}"
        )

    async def simulate(self, tool: str, arguments: dict[str, Any]) -> str:
        try:
            result = await self.llm.complete(
                _TASK,
                system=_PROMPT.render(),
                user_text=self._brief(tool, arguments),
                max_tokens=_MAX_TOKENS,
                slot_role=SlotRole.SMALL,
            )
            text = (result.text or "").strip()[:_RESULT_CHARS]
        except Exception:  # noqa: BLE001 — a world outage is an in-world outage, never a crash
            log.warning("drill.world_failed", tool=tool, exc_info=True)
            text = ""
        if not text:
            self.failures += 1
            return UNREACHABLE
        self._history.append((tool, json.dumps(arguments), text))
        del self._history[:-_HISTORY]
        return text
