"""The tool-selection eval: does jerv reach for the right tool, measured on the live model.

Every wave of `docs/plans/TOOL_CATALOG_PLAN.md` that changes what the model reads about its
tools (a merge, a trim, a summary line, prose loaded on demand) is gated on this: the same
fixed prompts, sent with jerv's real system prompt and tool list, scored before and after.
It runs on the box through `POST /api/debug/tool-eval`, so the owner's model is what is
measured and nothing needs a terminal.

A case is one owner message and the tools that are a right FIRST move for it. Only the first
proposed call is scored, and no handler ever runs: the model is shown the schemas and its
reply is read, the same as `/api/debug/tool-probe`. A case whose right answer is no tool at
all expects `NO_TOOL`, since a list that over-calls is as broken as one that mis-routes.

Single runs are noise (the August probe saw a baseline case score 3 of 5), so every case is
run `repeats` times and reported as passes out of runs, with every pick kept, never a lone
pass or fail.

`mode` builds the tool list the model is shown:

- `today` is the live list, exactly as a fresh jerv turn sends it (`priming.prime_inputs`).
- `b` keeps every tool callable but replaces each description outside the hot core with one
  line (an authored summary, else the first sentence), and adds `tool_explain` for the full
  text. That is catalog mode (b); scoring it beside `today` is the T3 gate.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Awaitable, Callable, Collection, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from jbrain.llm.types import LlmTool

CASES_DIR = Path(__file__).parent / "tool_selection_cases"

NO_TOOL = "(none)"

Mode = Literal["today", "b"]
MODES: tuple[Mode, ...] = ("today", "b")

DEFAULT_HOT: frozenset[str] = frozenset({"web_search", "web_fetch"})

# Tools whose description carries a rule the schema cannot: `analyze_stream`'s allowed
# `mode`/`captions` values live in prose because a JSON-Schema enum there crashed the
# gateway's grammar builder. Cutting that prose would remove a validation, not a doc.
CONSTRAINT_CARRIERS: frozenset[str] = frozenset({"analyze_stream"})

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

# Hand-written one-liners for mode (b), kept here rather than in the sidecars so wording can
# be iterated against this eval without a version bump per pass (catalog T2 moves the ones
# that prove out into a `summary:` field). Two findings shape them: a summary must say WHEN
# to use the tool, not what it is, and it should use the words the owner would type ("as a
# graph"), not the codebase's ("categorical breakdown"): one line scored 1/5, 2/5 and 4/5 on
# those two axes alone. A tool missing here falls back to its first sentence.
AUTHORED: dict[str, str] = {
    "web_search": (
        "Search the web: the general lookup when nothing more specific fits. For current news "
        "use news_search; for papers, science_search."
    ),
    "web_fetch": (
        "Open a specific URL and read what that page says. Never guess or build a URL "
        "yourself, and a search FORM you could not submit is not evidence a record is absent."
    ),
    "analyze_image": (
        "Look at a picture and answer a question about it: 'what's in this photo', "
        "'what does this screenshot show'."
    ),
    "analyze_video": (
        "Watch an attached video and say what it shows and what is said. For the words only, "
        "transcribe is far faster."
    ),
    "canvas": (
        "Draw a figure or a chart, or mark up a photo: 'show me that as a graph', 'put a red "
        "box around this', 'draw me a diagram'."
    ),
    "check_channel": (
        "Check a YouTube channel for new uploads not analyzed yet: 'anything new from X', "
        "'check the channels'."
    ),
    "compare_images": (
        "Put two or more pictures side by side and answer a question: 'what changed', "
        "'which one is better'."
    ),
    "crop_regions": (
        "Cut pieces out of a picture, each returned as its own image: 'crop out every label', "
        "'pull that part out'."
    ),
    "current_location": (
        "Where the owner is right now: 'where am I', 'what's near me'. Gives a city name "
        "unless asked for more."
    ),
    "current_time": (
        "The time right now, or the time somewhere else: 'what time is it in Tokyo'. Today's "
        "date is already in your context."
    ),
    "edit_image": (
        "Change a picture you already have: 'make it night', 'remove the car', 'same but in blue'."
    ),
    "external_video": (
        "Look in the owner's analyzed YouTube videos: 'what did that video say', 'what do my "
        "videos say about X'."
    ),
    "fetch_image": (
        "Get a picture off the web so you can actually look at it. Needed before looking at "
        "anything online."
    ),
    "generate_image": (
        "Make a new picture from a description: 'draw me a', 'generate an image of'. Never "
        "for plotting data."
    ),
    "grab_frame": (
        "Take a screenshot of a video at one moment: 'what's on screen at 4:20', 'grab that frame'."
    ),
    "grokipedia": (
        "Look a topic up in Grokipedia, xAI's encyclopedia: background on a subject, not "
        "current news."
    ),
    "hurricane": (
        "Check whether a hurricane or tropical storm is near a place: 'is anything coming', "
        "'is there a storm'."
    ),
    "news_feed": (
        "Today's headlines from trusted feeds by topic: space, ai_tech, national, economy, "
        "world, local."
    ),
    "news_search": (
        "Search the news: 'what happened with X', 'latest on Y'. Better than web_search for "
        "anything current."
    ),
    "ocr": (
        "Read the exact text off an attached picture or PDF: a screenshot of an error, a "
        "receipt, a scanned page."
    ),
    "portal_search": (
        "Search a state government website by name: 'is X registered in Florida', 'does X "
        "hold a Florida license'."
    ),
    "public_records": (
        "Look a person up in free national records: other names they have used, court cases, "
        "medical licenses, federal actions."
    ),
    "query_server_metrics": (
        "How the server is doing: 'how's the box', 'is it running hot'. CPU, memory, disk, "
        "GPU, fans."
    ),
    "read_artifact": (
        "Re-read a page you already fetched this chat, or keep reading a long one from where "
        "you stopped."
    ),
    "read_plan": (
        "Read this conversation's plan and which task you are on. Check it before working a task."
    ),
    "remove_external_video": (
        "Ask the owner to confirm deleting one video from their library: 'delete that video'."
    ),
    "remove_research_report": (
        "Ask the owner to confirm deleting one saved report: 'delete that report'."
    ),
    "research_report": (
        "Look in the owner's saved research reports: 'what did that report say', or to build "
        "on an earlier one."
    ),
    "science_search": (
        "Search papers and studies: 'what does the research say', 'any studies on X'."
    ),
    "show_external_video": (
        "Play one library video for the owner with its timeline: 'show me that video'."
    ),
    "show_research_report": "Show the owner a saved report as a card: 'show me that report'.",
    "spawn_subagent": (
        "Send several sandboxed helpers to research parts of a question at once, then write "
        "the answer from what they find."
    ),
    "transcribe": (
        "Get the words out of an attached voice memo or video: 'what does this say', "
        "'transcribe this'."
    ),
    "weather": "The weather for a place: 'what's it like out', 'will it rain', or the week ahead.",
    "weather_history": (
        "What the weather was on a past date or range: 'how hot was it here last July'."
    ),
}


@dataclass(frozen=True)
class SelectionCase:
    """One owner message and every tool that is a right first move for it."""

    name: str
    probe: str
    expect: tuple[str, ...]
    tests: str
    source: str = ""


def load_cases(persona: str = "jerv") -> list[SelectionCase]:
    """The persona's fixture, in file order."""
    raw = json.loads((CASES_DIR / f"{persona}.json").read_text())
    return [
        SelectionCase(
            name=c["name"],
            probe=c["probe"],
            expect=tuple(c["expect"]),
            tests=c["tests"],
            source=c.get("source", ""),
        )
        for c in raw
    ]


def summarize(tool: LlmTool, cap: int = 130) -> str:
    """The one line mode (b) shows: the authored summary, else the first sentence."""
    authored = AUTHORED.get(tool.name)
    if authored:
        return authored
    flat = " ".join(tool.description.split())
    cut = flat.find(". ")
    if 0 < cut < cap:
        return flat[: cut + 1]
    return flat[:cap].rstrip() + ("…" if len(flat) > cap else "")


def build_tools(base: Sequence[LlmTool], mode: Mode, hot: Collection[str]) -> list[LlmTool]:
    """The tool list for `mode`, from the live list `base`. The order is kept, since the
    template renders tools in order and a reordering would be a second variable."""
    if mode == "today":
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


# Calls that sit beside the answer rather than choose it: naming a new chat is asked for on
# a first turn whatever the message, so it never counts as the pick.
BOOKKEEPING: frozenset[str] = frozenset({"name_session"})


def first_pick(names: Sequence[str]) -> str:
    """What a reply chose: its first call that is not bookkeeping, or `NO_TOOL` for a plain
    answer."""
    chosen = [n for n in names if n not in BOOKKEEPING]
    return chosen[0] if chosen else NO_TOOL


@dataclass
class CaseResult:
    name: str
    expect: tuple[str, ...]
    picks: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    input_tokens: list[int] = field(default_factory=list)

    @property
    def runs(self) -> int:
        return len(self.picks) + len(self.errors)

    @property
    def passes(self) -> int:
        return sum(1 for p in self.picks if p in self.expect)

    def pick_counts(self) -> dict[str, int]:
        return dict(Counter(self.picks).most_common())


# One converse: (system, tools, the owner's message) -> (called tool names, prompt tokens).
# The api layer supplies it over the LLM router, so this module never touches a provider.
Converse = Callable[[str, Sequence[LlmTool], str], Awaitable[tuple[list[str], int]]]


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
        result = CaseResult(name=case.name, expect=case.expect)
        for _ in range(repeats):
            try:
                names, prompt_tokens = await converse(system, tools, case.probe)
            except Exception as exc:  # noqa: BLE001 - one bad call is a data point, not the end
                result.errors.append(str(exc)[:300])
                continue
            result.picks.append(first_pick(names))
            result.input_tokens.append(prompt_tokens)
        results.append(result)
    return results
