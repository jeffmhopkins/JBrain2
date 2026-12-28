"""Whether a turn may read the owner's health statistics: the tracker's food, weight, sleep and
heart rate (docs/plans/FOOD_TRACKER_PLAN.md, "Health statistics per chat").

The owner, 2026-12-27: "a toggle in session settings for health statistics, default off, but if
I ask about it, presents me with an approval card with just once/all chat". The tools stay
offered everywhere so Jerv knows they exist; each one checks this pass first. Off, a chat turn
the owner reads on a screen gets the card (Just once, All chat) and ends; a turn with nobody to
tap one (spoken on the desk panel or the watch, a task run, a helper) is told the switch is off.

The food log is also a part of its own (owner, 2026-12-27: "a separate toggle … a subsetting of
health, meaning if health is allowed then all food is allowed … default to on"): `food` lets
`read_food_log` alone read while the rest stay off. Health statistics on covers it either way.

`log_food` is not one of these: it reads nothing back and keeps its own approval. The gate
itself is `foodtools.health_gate`; this module holds no loop import, so the loop can carry the
pass.
"""

from __future__ import annotations

from dataclasses import dataclass

FOOD_LOG_TOOL = "read_food_log"
HEALTH_TOOLS = frozenset({FOOD_LOG_TOOL, "read_weight", "read_sleep", "read_heart_rate"})
ASK_VIEW = "health_stats_ask"

ASKED = (
    "Not read yet: health statistics are off in this chat, so the owner is being asked (Just once"
    " or All chat). Your turn ends here; say nothing more."
)
OFF = (
    "Not read: health statistics (food, weight, sleep, heart rate) are off for this chat, and the"
    " owner can't be asked here. Say so in a sentence: they can turn on Health statistics (or, for"
    " what they ate, just its Food log) in this chat's settings, or ask in a chat on their phone."
)
OFF_TASK = (
    "Not read: this task isn't allowed the owner's health statistics. Say the task can't read them"
    " until the owner turns on Health statistics (or, for what they ate, just its Food log) in"
    " the task's Without asking."
)
HELPERS_FIRST = (
    "Not asked yet: asking ends your turn, which would stop your helpers. Collect them all with"
    " wait_subagents first, then call this tool again."
)


@dataclass(frozen=True)
class HealthStatsPass:
    """`allowed`: the chat's switch is on, this turn claimed a Just once, or a task's group is
    on. `can_ask`: an owner reads this turn on a screen, where the card can be tapped."""

    allowed: bool
    can_ask: bool = False
    task: bool = False
    # The Food log switch: the food log readable with `allowed` off. Off unless a caller says so,
    # so a relay or a helper reads no food by default.
    food: bool = False

    def reads(self, tool: str) -> bool:
        return self.allowed or (self.food and tool == FOOD_LOG_TOOL)
