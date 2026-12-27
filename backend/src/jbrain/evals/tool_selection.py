"""The tool-selection eval: does jerv reach for the right tool, measured on the live model.

Every wave of `docs/plans/TOOL_CATALOG_PLAN.md` that changes what the model reads about its
tools (a merge, a trim, a summary line, prose loaded on demand) is gated on this: the same
fixed prompts, sent with jerv's real system prompt and tool list, scored before and after.
It runs on the box through `POST /api/debug/tool-eval`, so the owner's model is what is
measured and nothing needs a terminal.

A case is one owner message and the tools that are a right FIRST move for it. Only the first
proposed call is scored, and no handler ever runs: the model is shown the schemas and its
reply is read, the same as `/api/debug/tool-probe`. A case whose right answer is no tool at
all expects `NO_TOOL`, since a list that over-calls is as broken as one that mis-routes. A
first call to `tool_explain` is scored by the tool it asks about, since reading the guide
before calling is exactly what mode (b) asks for; such picks are also counted apart. A reply
cut off by its token cap, and a call that failed, are errors, never a pick: a model that ran
out of room before choosing has not chosen "no tool".

A case can instead name the tools that are a WRONG first move (`avoid`), for a rule about
when not to reach for something: any other pick passes, since a helper-shaped question jerv
should work itself has many right first moves. A case may also fix how helpers run this turn
(`helpers`: `beside` or `serial`), which decides the "[helpers this turn …]" line the probe is
sent with; without it the line says what the box would really do, as a chat turn's does.

A case none of whose expected tools the box offers (the radio, music or video tools on a box
without that hardware or service) is skipped and reported as such, not scored as a miss.

Single runs are noise (the August probe saw a baseline case score 3 of 5), so every case is
run `repeats` times and reported as passes out of runs, with every pick kept, never a lone
pass or fail.

`mode` builds the tool list the model is shown:

- `today` is the live list, exactly as a fresh jerv turn sends it (`priming.prime_inputs`):
  since T3 the catalog, its `CORE` in full and every other tool as one line
  (`agent/tool_catalog.py`).
- `full` is every description in full and no `tool_explain`, the list before the catalog:
  the baseline the catalog is scored against.
- `b` is the catalog with a caller-chosen hot core in place of `CORE`, built from the full
  list, so a change to the core can be tried without a release.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Awaitable, Callable, Collection, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from jbrain import model_calls
from jbrain.agent.tool_catalog import CONSTRAINT_CARRIERS, summarize
from jbrain.llm.types import LlmTool

CASES_DIR = Path(__file__).parent / "tool_selection_cases"

NO_TOOL = "(none)"

Mode = Literal["today", "full", "b"]
HelperMode = Literal["beside", "serial"]
MODES: tuple[Mode, ...] = ("today", "full", "b")

DEFAULT_HOT: frozenset[str] = frozenset({"web_search", "web_fetch"})

EXPLAIN_TOOL = LlmTool(
    name="tool_explain",
    description=(
        "Read the full use-guide for one tool: what it does, when to reach for it, its "
        "parameters with an example, and its pitfalls. The tool list gives each tool a "
        "one-line summary and its exact parameters; call this when the summary is not enough "
        "to be sure this is the right tool or to fill its arguments correctly. It reads a "
        "guide only: it never runs the tool."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "The tool name, exactly as listed."}
        },
        "required": ["name"],
    },
)


@dataclass(frozen=True)
class SelectionCase:
    """One owner message and every tool that is a right first move for it."""

    name: str
    probe: str
    expect: tuple[str, ...]
    tests: str
    source: str = ""
    # Wrong first moves. Scored only when `expect` is empty: then any other pick passes.
    avoid: tuple[str, ...] = ()
    helpers: HelperMode | None = None


def load_cases(persona: str = "jerv") -> list[SelectionCase]:
    """The persona's fixture, in file order."""
    raw = json.loads((CASES_DIR / f"{persona}.json").read_text())
    for c in raw:
        # A misspelt mode would be sent as the other line and score the wrong rule.
        if c.get("helpers") not in (None, "beside", "serial"):
            raise ValueError(f"case {c['name']}: unknown helpers mode {c['helpers']!r}")
    return [
        SelectionCase(
            name=c["name"],
            probe=c["probe"],
            expect=tuple(c.get("expect", ())),
            tests=c["tests"],
            source=c.get("source", ""),
            avoid=tuple(c.get("avoid", ())),
            helpers=c.get("helpers"),
        )
        for c in raw
    ]


def build_tools(base: Sequence[LlmTool], mode: Mode, hot: Collection[str]) -> list[LlmTool]:
    """The tool list for `mode`, from `base`: the live list for `today`, the full one
    (`prime_inputs(full=True)`) otherwise. The order is kept, since the template renders tools
    in order and a reordering would be a second variable."""
    if mode != "b":
        return list(base)
    out = [
        tool
        if tool.name in hot or tool.name in CONSTRAINT_CARRIERS
        else LlmTool(name=tool.name, description=summarize(tool), input_schema=tool.input_schema)
        for tool in base
    ]
    out.append(EXPLAIN_TOOL)
    return out


def tool_chars(tools: Sequence[LlmTool]) -> int:
    """Description plus schema characters: the part of the prompt a mode changes."""
    return sum(len(t.description) + len(json.dumps(t.input_schema)) for t in tools)


# Calls that sit beside the answer rather than choose it. Naming a chat was jerv's own call
# until T1 moved it to the server (agent/chat_title.py); a run on an older catalog may still
# make it, and it never counts as the pick.
BOOKKEEPING: frozenset[str] = frozenset({"name_session"})


def first_pick(calls: Sequence[tuple[str, dict[str, Any]]]) -> tuple[str, bool]:
    """What a reply chose, and whether it chose it by asking `tool_explain` first: its first
    call that is not bookkeeping (a `tool_explain` call standing for the tool it names), or
    `NO_TOOL` for a plain answer."""
    chosen = [(n, a) for n, a in calls if n not in BOOKKEEPING]
    if not chosen:
        return NO_TOOL, False
    name, args = chosen[0]
    if name == EXPLAIN_TOOL.name:
        asked = args.get("name") if isinstance(args, dict) else None
        return (asked if isinstance(asked, str) and asked else name), True
    return name, False


def offered_case(case: SelectionCase, offered: Collection[str]) -> bool:
    """Whether the box offers at least one right answer for `case`, so it can be scored. An
    avoid-only case needs a tool it avoids on offer, or it would pass without being asked."""
    if not case.expect:
        return any(a in offered for a in case.avoid)
    return any(e == NO_TOOL or e in offered for e in case.expect)


@dataclass
class CaseResult:
    name: str
    expect: tuple[str, ...]
    avoid: tuple[str, ...] = ()
    picks: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    input_tokens: list[int] = field(default_factory=list)
    # How many picks came through a `tool_explain` call first.
    explained: int = 0

    @property
    def runs(self) -> int:
        return len(self.picks) + len(self.errors)

    @property
    def passes(self) -> int:
        if not self.expect:
            return sum(1 for p in self.picks if p not in self.avoid)
        return sum(1 for p in self.picks if p in self.expect)

    def pick_counts(self) -> dict[str, int]:
        return dict(Counter(self.picks).most_common())


class CutOff(Exception):
    """The reply hit its token cap before it finished: no choice was made."""


# One converse: (system, tools, the owner's message, the case's helper mode) -> (the calls as
# (name, arguments), prompt tokens). The api layer supplies it over the LLM router, so this
# module never touches a provider; it raises `CutOff` for a reply that ran out of room.
Converse = Callable[
    [str, Sequence[LlmTool], str, HelperMode | None],
    Awaitable[tuple[list[tuple[str, dict[str, Any]]], int]],
]


async def run_cases(
    converse: Converse,
    *,
    system: str,
    tools: Sequence[LlmTool],
    cases: Sequence[SelectionCase],
    repeats: int,
) -> list[CaseResult]:
    """Run every case `repeats` times, one call at a time (the box has one slot to give),
    keeping a failed call as an error rather than a miss so a crash never reads as a choice."""
    results: list[CaseResult] = []
    for case in cases:
        result = CaseResult(name=case.name, expect=case.expect, avoid=case.avoid)
        for _ in range(repeats):
            try:
                with model_calls.about(purpose=f"Case {case.name}"):
                    calls, prompt_tokens = await converse(system, tools, case.probe, case.helpers)
            except CutOff:
                result.errors.append("cut off at the token cap before choosing")
                continue
            except Exception as exc:  # noqa: BLE001 - one bad call is a data point, not the end
                result.errors.append(str(exc)[:300])
                continue
            pick, explained = first_pick(calls)
            result.picks.append(pick)
            result.explained += explained
            result.input_tokens.append(prompt_tokens)
        results.append(result)
    return results
