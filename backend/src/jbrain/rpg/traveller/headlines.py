"""What each term of a Traveller's life was, in a line: "Joined the Army (Infantry).
Commissioned, promoted." The history screen opens each term with it, so the log's rolls
read as a life (`TRAVELLER_PLAN.md` §4)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from jbrain.rpg.engine import RuleError
from jbrain.rpg.traveller.careers import Rules

_PASSED = frozenset({"marginal success", "success", "exceptional success"})
_STARTS = (" qualification", ": automatic qualification", ": entry by academy", " entry")
# Steps of a finished life, never of a term: a run of term-end entries stops at them.
_AFTER = frozenset({"medical care", "connection", "package skill"})


def _starts(what: str) -> bool:
    # A Drifter or a forced career (prison, an event's) is entered with no roll before it.
    return (
        what == "drafted"
        or what.startswith("entered ")
        or "qualification failed" in what
        or what.endswith(_STARTS)
    )


def regroup_legacy(log: Iterable[dict[str, Any]]) -> bool:
    """Logs saved before the engine marked the gap between terms numbered leaving and
    mustering out as the next term. Move each such run back to the term it closed; answer
    whether the log ends inside one (the Traveller is mustering out now)."""
    run = False
    for e in log:
        what = str(e.get("what", ""))
        if what.startswith("left "):
            run = True
        elif run and (_starts(what) or what in _AFTER):
            run = False
        if run and isinstance(e.get("term"), int) and e["term"] > 1:
            e["term"] -= 1
    return run


def _assignment(rules: Rules, career_name: str, assignment: Any) -> str:
    for c in rules.careers.values():
        if c.name == career_name:
            try:
                return c.assignment(str(assignment)).name
            except RuleError:
                break
    return str(assignment).replace("_", " ").title()


def headlines(log: Iterable[Mapping[str, Any]], rules: Rules, terms: int) -> dict[str, str]:
    """One line per term lived, keyed by term number as text."""
    by_term: dict[int, list[Mapping[str, Any]]] = {}
    for e in log:
        term = e.get("term")
        if isinstance(term, int) and 1 <= term <= terms:
            by_term.setdefault(term, []).append(e)
    out: dict[str, str] = {}
    current: str | None = None
    for term in sorted(by_term):
        start: str | None = None
        bits: list[str] = []
        drafted = mishap = False
        left: str | None = None
        for e in by_term[term]:
            what = str(e.get("what", ""))
            ok = e.get("outcome") in _PASSED
            if what == "drafted":
                drafted = True
            elif what.startswith("entered "):
                current = what.removeprefix("entered ")
                where = _assignment(rules, current, e.get("assignment"))
                if start is not None and start.startswith("Turned down by"):
                    bits.insert(0, start[0].lower() + start[1:])
                start = f"{'Drafted into' if drafted else 'Joined'} the {current} ({where})"
            elif what.endswith(" qualification") and not ok:
                bits.append(f"turned down by the {what.removesuffix(' qualification')}")
            elif what.endswith(" entry") and "outcome" in e:
                school = what.removesuffix(" entry")
                start = f"Studied at {school}" if ok else f"Turned down by {school}"
            elif what.endswith(" graduation") and "outcome" in e:
                bits.append("graduated" if ok else "did not graduate")
            elif (what in ("commission", "early commission") and ok) or what.startswith(
                "commissioned"
            ):
                bits.append("commissioned")
            elif (what == "advancement" and ok) or what == "promoted by an event":
                bits.append("promoted")
            elif what == "mishap":
                mishap = True
            elif what == "injury":
                bits.append("injured")
            elif what.startswith("left "):
                left = what.removeprefix("left ")
            elif what == "did not graduate this term":
                bits.append("did not graduate")
        if start is None and current is not None:
            start = f"Another term in the {current}"
        if left is not None:
            bits.append(f"left the {left} after a mishap" if mishap else f"left the {left}")
            current = None
        elif mishap:
            bits.append("a mishap")
        lines = [start] if start else []
        if bits:
            told = ", ".join(bits)
            lines.append(told[0].upper() + told[1:])
        if lines:
            out[str(term)] = ". ".join(lines) + "."
    return out
