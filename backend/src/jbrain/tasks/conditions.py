"""The "only if" side of a task's trigger (owner, 2026-12-27: "we'll need a way to kind of
combine trigger elements ... willy-nilly scratch pad it together").

A rule is a small tree. A group is `{"all": [...]}` or `{"any": [...]}`; a leaf is an object
keyed by `kind`. The tree is stored as JSON on `tasks.conditions`, so a new kind is a new leaf
here and in `check()`, with no migration. Everything is judged on when the event happened, in
the task's own time zone, not on when the tick got to it.

A leaf can also be *not known yet*: whether a Tile was left behind is only clear a few minutes
after the owner leaves (`TILE_WAIT_S`), so `decide` answers True, False, or None for "ask again
on a later tick". A kind this code doesn't know is False: a task never runs on a rule it can't
read.
"""

from __future__ import annotations

from collections.abc import Mapping, Set
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DAYS = "days"
BETWEEN = "between"
TILE = "tile"
TILE_STATES = ("behind", "with_me")
# How long after a crossing the box waits to hear a Tile on the owner's phone. A Tile on the
# keyring is heard within a scan or two; one sitting at home never is. Short, because a
# "you left your keys" alert is only worth something while the owner is still close.
TILE_WAIT_S = 3 * 60
MAX_NODES = 30
MAX_DEPTH = 4


@dataclass(frozen=True)
class Facts:
    """What a rule is judged against: when the event happened, the task's zone, which Tiles
    the owner's phone has heard since then, and how far its uploads have caught up.

    `reported_until` is the newest fix the phone has sent. The phone sends its Tile hearings in
    the same flush as its fixes, so a fix from past the wait means every hearing up to then is
    in: only then does "not heard" mean "left behind", and a phone that went quiet never
    reads as having left its keys."""

    at: datetime
    tz: str
    heard: Set[str] = field(default_factory=frozenset)
    reported_until: datetime | None = None


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        return ZoneInfo("UTC")


def _clock(value: object) -> time | None:
    try:
        hh, mm = str(value).split(":")
        return time(int(hh), int(mm))
    except ValueError:
        return None


def _between(node: Mapping[str, Any], local: datetime) -> bool:
    start, end = _clock(node.get("from")), _clock(node.get("until"))
    if start is None or end is None:
        return False
    clock = local.time().replace(second=0, microsecond=0)
    if start <= end:
        return start <= clock < end
    return clock >= start or clock < end  # past midnight


def _day(node: Mapping[str, Any], local: datetime, windows: list[Mapping[str, Any]]) -> bool:
    days = node.get("days")
    if not isinstance(days, list):
        return False
    # A window that runs past midnight belongs to the evening it started: "Friday, 10 PM to
    # 2 AM" takes a 1 AM Saturday crossing, so the day is the one before. Any such window in
    # the rule counts, wherever the editor nested it beside the days.
    day = local
    for w in windows:
        start, end = _clock(w.get("from")), _clock(w.get("until"))
        if start and end and start > end and local.time() < end:
            day = local - timedelta(days=1)
    return day.isoweekday() % 7 in days


def _tile(node: Mapping[str, Any], facts: Facts) -> bool | None:
    heard = node.get("tile") in facts.heard
    if node.get("is") == "with_me":
        if heard:
            return True
    elif node.get("is") == "behind":
        if heard:
            return False
    else:
        return False
    caught_up = (
        facts.reported_until is not None
        and (facts.reported_until - facts.at).total_seconds() >= TILE_WAIT_S
    )
    if not caught_up:
        return None
    return node.get("is") == "behind"


def _windows(node: object) -> list[Mapping[str, Any]]:
    """Every time window in the rule: they say which day a past-midnight crossing belongs to."""
    if not isinstance(node, Mapping):
        return []
    if node.get("kind") == BETWEEN:
        return [node]
    out: list[Mapping[str, Any]] = []
    for k in node.get("all") or node.get("any") or []:
        out += _windows(k)
    return out


def _decide(
    node: object, facts: Facts, local: datetime, windows: list[Mapping[str, Any]]
) -> bool | None:
    if not isinstance(node, Mapping):
        return False
    if "all" in node or "any" in node:
        kids = node.get("all") if "all" in node else node.get("any")
        if not isinstance(kids, list):
            return False
        answers = [_decide(k, facts, local, windows) for k in kids]
        if "all" in node:
            if False in answers:
                return False
            return None if None in answers else True
        if True in answers:
            return True
        return None if None in answers else False
    kind = node.get("kind")
    if kind == DAYS:
        return _day(node, local, windows)
    if kind == BETWEEN:
        return _between(node, local)
    if kind == TILE:
        return _tile(node, facts)
    return False


def decide(rule: Mapping[str, Any] | None, facts: Facts) -> bool | None:
    """True to run, False to drop the event, None to wait for a later tick. No rule runs."""
    if not rule:
        return True
    return _decide(rule, facts, facts.at.astimezone(_zone(facts.tz)), _windows(rule))


def tiles(rule: object) -> set[str]:
    """The Tiles a rule asks about, so the tick reads only those sightings."""
    if not isinstance(rule, Mapping):
        return set()
    if rule.get("kind") == TILE and isinstance(rule.get("tile"), str):
        return {rule["tile"]}
    out: set[str] = set()
    for k in rule.get("all") or rule.get("any") or []:
        out |= tiles(k)
    return out


def check(rule: object, *, depth: int = 0) -> int:
    """Raise ValueError unless `rule` is a well-formed tree; returns its node count. Groups
    count too, so a wide tree of empty groups can't slip past the cap."""
    if not isinstance(rule, Mapping):
        raise ValueError("a condition is an object")
    if depth > MAX_DEPTH:
        raise ValueError(f"conditions nest at most {MAX_DEPTH} deep")
    if "all" in rule or "any" in rule:
        if len(rule) != 1:
            raise ValueError('a group is {"all": [...]} or {"any": [...]}')
        kids = rule.get("all") if "all" in rule else rule.get("any")
        if not isinstance(kids, list):
            raise ValueError("a group holds a list")
        if len(kids) > MAX_NODES:
            raise ValueError(f"at most {MAX_NODES} conditions")
        nodes = 1 + sum(check(k, depth=depth + 1) for k in kids)
        if nodes > MAX_NODES:
            raise ValueError(f"at most {MAX_NODES} conditions")
        return nodes
    kind = rule.get("kind")
    if kind == DAYS:
        days = rule.get("days")
        if (
            set(rule) != {"kind", "days"}
            or not isinstance(days, list)
            or not days
            or len(days) != len(set(days))
            or any(not isinstance(d, int) or isinstance(d, bool) or not 0 <= d <= 6 for d in days)
        ):
            raise ValueError("days are 0..6 (Sun..Sat), at least one")
    elif kind == BETWEEN:
        if set(rule) != {"kind", "from", "until"}:
            raise ValueError("between has from and until")
        start, end = _clock(rule.get("from")), _clock(rule.get("until"))
        if start is None or end is None or start == end:
            raise ValueError("between takes two different HH:MM times")
    elif kind == TILE:
        tile = rule.get("tile")
        if (
            set(rule) != {"kind", "tile", "is"}
            or not isinstance(tile, str)
            or not 1 <= len(tile) <= 64
            or rule.get("is") not in TILE_STATES
        ):
            raise ValueError("a Tile condition names a Tile and behind or with_me")
    else:
        raise ValueError(f"unknown condition {kind!r}")
    return 1
