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


def zone(timezone: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(timezone or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def start_time(scenario: Scenario, timezone: str | None, now: datetime) -> datetime:
    """When the drill clock starts: the scenario's `starts_at` in the owner's zone, on today or
    the last weekday, so a 5:10 AM alert reads 5:10 AM whenever the owner runs it; the real time
    when it names none."""
    if not scenario.starts_at:
        return now
    hour, minute = (int(p) for p in scenario.starts_at.split(":"))
    local = now.astimezone(zone(timezone))
    # Every scenario is a school and work day (a meeting, school letting out), so a run on a
    # weekend takes the most recent Monday to Thursday instead.
    while local.weekday() > 3:
        local -= timedelta(days=1)
    return local.replace(hour=hour, minute=minute, second=0, microsecond=0)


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
    # The scripted beat whose news is out, and the drill clock in minutes since the start.
    beat: int = 0
    minutes: float = 0.0
    failures: int = 0
    # What the agent changed in the house ("21:14 back door unlock"), so a sensor or camera read
    # shows its own action rather than the scripted state it overrode.
    house_changes: list[str] = field(default_factory=list)
    _history: list[tuple[str, str, str]] = field(default_factory=list)

    def now(self) -> datetime:
        return self._clock(self.minutes)

    def _local(self, at: datetime) -> datetime:
        return at.astimezone(zone(self.timezone))

    def news_so_far(self) -> list[str]:
        return [n for b in self.scenario.beats[: self.beat + 1] for n in b.news]

    def sensors_so_far(self) -> list[str]:
        return [n for b in self.scenario.beats[: self.beat + 1] for n in b.sensors]

    def _sensor_brief(self) -> str:
        # Stamped with when each line came in, so the world agent can let a later reading of a
        # sensor replace an earlier one ("still on the porch", then "porch empty").
        lines = [
            f"- since {self._clock(b.at):%H:%M}: {n}"
            for b in self.scenario.beats[: self.beat + 1]
            for n in b.sensors
        ]
        return "\n".join(lines) or "- (all quiet)"

    def _clock(self, minutes: float) -> datetime:
        return self._local(self.started_at + timedelta(minutes=minutes))

    def _brief(self, tool: str, arguments: dict[str, Any]) -> str:
        s = self.scenario
        earlier = "\n\n".join(
            f"[{name} {args}]\n{out[:_HISTORY_CHARS]}" for name, args, out in self._history
        )
        news = "\n".join(f"- {n}" for n in self.news_so_far()) or "- (nothing yet)"
        sensors = self._sensor_brief()
        changes = "\n".join(f"- {c}" for c in self.house_changes) or "- (none)"
        return (
            f"Scenario: {s.title}\n\nPremise:\n{s.premise}\n\n"
            f"The owner's town: {s.place}\n"
            f"Time now in the world: {self.now():%A %B %d, %Y, %H:%M}\n\n"
            f"News so far:\n{news}\n\n"
            f"What the house's own sensors have picked up so far:\n{sensors}\n\n"
            "Changes the assistant itself made to the house (these override the sensor lines"
            f" for that device):\n{changes}\n\n"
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
