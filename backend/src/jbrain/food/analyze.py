"""The meal estimate as a short tool loop (docs/plans/FOOD_TRACKER_PLAN.md F8b).

The vision model looks at the photo and note, checks its numbers against the box's food
tables (`lookup_food`) and, at most twice, the web (`web_search`), then hands in the meal
with `submit_estimate`. The tables and the web are references: the model decides what fits
and may ignore them all. Its reasoning streams into a running account the meal sheet shows
live and keeps afterwards.

Every call is `local_only`: the photo and note never leave the box. What does leave is a
web search's text, and only the few words of a food's name, cleaned here whatever the model
wrote. A loop that ends without an estimate returns None, and the caller falls back to the
single `vision.meal` call, so a model that never calls a tool still counts the meal.
"""

from __future__ import annotations

import contextlib
import json
import re
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import structlog

from jbrain.agent.briefs import FEED_TAG, neutralize_boundary
from jbrain.db.session import SessionContext
from jbrain.food import refs
from jbrain.food.live import units
from jbrain.food.logic import Basis, ItemDraft, UsualRef, parse_estimate, ref_key
from jbrain.llm import LlmImage, LlmRouter
from jbrain.llm.promptfile import load_prompt
from jbrain.llm.slot_roles import SlotRole
from jbrain.llm.types import (
    AssistantMessage,
    LlmMessage,
    LlmTool,
    LlmTurn,
    ReasoningChunk,
    TextChunk,
    ToolCall,
    ToolResult,
    ToolResultMessage,
    UserMessage,
)
from jbrain.web.search import SearxngClient

log = structlog.get_logger()

_PROMPT = load_prompt(Path(__file__).parent / "prompts" / "vision_meal_tools.prompt")
SYSTEM = _PROMPT.render()
_MAX_TOKENS = int(_PROMPT.config.get("max_tokens", 6144))

# A meal is a handful of foods: past these the model is circling, and the single call is
# the better answer.
MAX_ROUNDS = 6
MAX_LOOKUPS = 8
MAX_SEARCHES = 2
SEARCH_HITS = 5
# The search's text, as sent: a food's name and brand fit in this, a sentence about the
# person does not.
SEARCH_CHARS = 80
SEARCH_WORDS = 8
SNIPPET_CHARS = 300
# The stored account, which a sheet with no live stream polls about every 2 s: writing it
# more often than once a second buys nothing. The live view (`food.live`) is not throttled here.
FLUSH_S = 1.0
MAX_TRACE = 38_000

LOOKUP = "lookup_food"
SEARCH = "web_search"
SUBMIT = "submit_estimate"


class Gone(Exception):
    """The meal was deleted or re-asked while it was being worked out: stop writing."""


@dataclass(frozen=True)
class Hit:
    title: str
    url: str
    snippet: str


class Library(Protocol):
    async def installed(self, ctx: SessionContext) -> bool: ...

    async def lookup(self, ctx: SessionContext, query: str) -> list[refs.FoodRef]: ...


WebSearch = Callable[[str], Awaitable[Sequence[Hit]]]
TraceWriter = Callable[[str], Awaitable[bool]]


class LiveSink(Protocol):
    def push(self, offset: int, piece: str) -> None: ...

    async def flush(self, *, force: bool = False) -> None: ...


_WHEN_WORDS = frozenset(
    (
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
        "mon",
        "tue",
        "tues",
        "wed",
        "thu",
        "thur",
        "thurs",
        "fri",
        "sat",
        "sun",
        "today",
        "yesterday",
        "tonight",
        "tomorrow",
        "morning",
        "afternoon",
        "evening",
        "night",
        "noon",
        "midnight",
        "am",
        "pm",
        "a.m",
        "p.m",
        "o'clock",
        "january",
        "february",
        "march",
        "april",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
        "jan",
        "feb",
        "mar",
        "apr",
        "jun",
        "jul",
        "aug",
        "sep",
        "sept",
        "oct",
        "nov",
        "dec",
    )
)


def search_text(raw: object) -> str:
    """The model's search as the few words of a food name, whatever else it wrote: its first
    line, with no word that holds a digit (a time, date, weight, reading or phone number), no
    day, month or time-of-day word, no symbols, capped. Letters alone can still spell a word
    from the note; the prompt and the cap of two searches are what bound that."""
    lines = str(raw or "").strip().splitlines()
    words: list[str] = []
    for word in (lines[0] if lines else "").split():
        if re.search(r"\d", word):
            continue
        word = re.sub(r"[^\w&'-]", "", word).strip("-'")
        if word and word.lower() not in _WHEN_WORDS and "_" not in word:
            words.append(word)
    return " ".join(words[:SEARCH_WORDS])[:SEARCH_CHARS].strip()


def _tools(*, lookup: bool, search: bool) -> list[LlmTool]:
    item = {
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "grams": {"type": "number"},
            "kcal": {"type": "number"},
            "protein_g": {"type": "number"},
            "carbs_g": {"type": "number"},
            "fat_g": {"type": "number"},
            "usual": {"type": ["string", "null"]},
            "ref": {"type": ["string", "null"]},
        },
        "required": ["name", "grams", "kcal", "protein_g", "carbs_g", "fat_g", "usual", "ref"],
    }
    tools = [
        LlmTool(
            name=SUBMIT,
            description="Hand in the meal's estimate, once, when you have decided.",
            input_schema={
                "type": "object",
                "properties": {"items": {"type": "array", "items": item}},
                "required": ["items"],
            },
        )
    ]
    query = {
        "type": "object",
        "properties": {"query": {"type": "string"}},
        "required": ["query"],
    }
    if lookup:
        tools.append(
            LlmTool(
                name=LOOKUP,
                description=(
                    "Search the box's food tables (USDA, Open Food Facts) for a food name,"
                    " brand and product, or barcode. Values are per 100 g."
                ),
                input_schema=query,
            )
        )
    if search:
        tools.append(
            LlmTool(
                name=SEARCH,
                description=(
                    f"Search the web, at most {MAX_SEARCHES} times per meal, for a food the"
                    " tables lack. Send only the food's name and brand."
                ),
                input_schema=query,
            )
        )
    return tools


def _framed(source: str, lines: list[str]) -> str:
    body = "\n".join(neutralize_boundary(line) for line in lines)
    return f'<{FEED_TAG} source="{source}">\n{body}\n</{FEED_TAG}>'


def _basis(ref: refs.FoodRef) -> Basis:
    name = f"{ref.name} ({ref.brand})" if ref.brand else ref.name
    return Basis(source=ref.source, id=ref.source_id, name=name)


def _register(bases: dict[str, Basis], ref: refs.FoodRef) -> None:
    basis = _basis(ref)
    for key in (
        f"{refs.SOURCE_NAMES[ref.source]} {ref.source_id}",
        f"{ref.source} {ref.source_id}",
    ):
        bases[ref_key(key)] = basis


class Trace:
    """The running account, written through `writer` at most once a second."""

    def __init__(
        self,
        writer: TraceWriter,
        clock: Callable[[], float] = time.monotonic,
        live: LiveSink | None = None,
    ):
        self._writer = writer
        self._clock = clock
        # The sheet's live view (`food.live`): every piece as it lands, beside the stored
        # account, which keeps its once-a-second write and stays the record.
        self._live = live
        self._parts: list[str] = []
        self._size = 0
        # The same length in UTF-16 units, the live view's offsets (`food.live.units`); the cap
        # above stays in characters, as the stored account counts them.
        self._units = 0
        self._dirty = False
        self._last = 0.0

    @property
    def text(self) -> str:
        return "".join(self._parts)

    def _add(self, text: str) -> None:
        room = MAX_TRACE - self._size
        if room <= 0 or not text:
            return
        text = text.replace("\x00", "")[:room]
        if self._live is not None:
            self._live.push(self._units, text)
            self._units += units(text)
        self._parts.append(text)
        self._size += len(text)
        self._dirty = True

    def think(self, text: str) -> None:
        self._add(text)

    def step(self, line: str) -> None:
        """A lookup, a search or the outcome, on its own line between the reasoning."""
        lead = "\n\n" if self._size else ""
        self._add(f"{lead}› {line}\n\n")

    async def flush(self, *, force: bool = False) -> None:
        if self._live is not None:
            await self._live.flush(force=force)
        now = self._clock()
        if not self._dirty or (not force and now - self._last < FLUSH_S):
            return
        self._dirty = False
        self._last = now
        if not await self._writer(self.text):
            raise Gone


@dataclass
class _Budget:
    lookups: int = 0
    searches: int = 0


def _quoted(text: str) -> str:
    return f"“{text}”"


async def _run_tool(
    call: ToolCall,
    ctx: SessionContext,
    library: Library | None,
    web: WebSearch | None,
    budget: _Budget,
    bases: dict[str, Basis],
    trace: Trace,
) -> str:
    raw = call.arguments.get("query")
    if call.name == LOOKUP and library is not None:
        query = str(raw or "").strip()[:200]
        if not query:
            return "Give a food name to look up."
        if budget.lookups >= MAX_LOOKUPS:
            return "No more lookups for this meal: decide with what you have."
        budget.lookups += 1
        found = await library.lookup(ctx, query)
        for ref in found:
            _register(bases, ref)
        count = f"{len(found)} match{'' if len(found) == 1 else 'es'}" if found else "no match"
        trace.step(f"Looked up {_quoted(query)} in the food tables: {count}")
        if not found:
            return f"No match for {neutralize_boundary(repr(query))}. Try another wording."
        return _framed("food tables", [refs.describe(ref) for ref in found])
    if call.name == SEARCH and web is not None:
        query = search_text(raw)
        if not query:
            return "Give a food's name to search for."
        if budget.searches >= MAX_SEARCHES:
            return "No more web searches for this meal: decide with what you have."
        budget.searches += 1
        try:
            hits = list(await web(query))[:SEARCH_HITS]
        except Exception as exc:  # noqa: BLE001 — a failed search is one less reference, not a failed meal
            log.info("food.analyze_search_failed", error=repr(exc))
            trace.step(f"Searched the web for {_quoted(query)}: the search failed")
            return "The web search failed. Estimate without it."
        trace.step(
            f"Searched the web for {_quoted(query)}: {len(hits)} result"
            f"{'' if len(hits) == 1 else 's'}"
        )
        if not hits:
            return "The web search found nothing."
        return _framed(
            "web search",
            [f"{h.title[:200]} ({h.url[:300]}): {h.snippet[:SNIPPET_CHARS]}" for h in hits],
        )
    return f"There is no tool named {neutralize_boundary(repr(call.name))} here."


async def analyze(
    router: LlmRouter,
    ctx: SessionContext,
    *,
    task: str,
    strength: str | None,
    user_text: str,
    images: Sequence[LlmImage],
    usuals: Sequence[UsualRef],
    library: Library | None,
    web: WebSearch | None,
    trace: Trace,
) -> list[ItemDraft] | None:
    """The meal's lines, or None when the loop ended without a usable estimate. Raises what
    the router raises (a cloud route among it) and `Gone`."""
    tools = _tools(lookup=library is not None, search=web is not None)
    messages: list[LlmMessage] = [UserMessage(text=user_text, images=images)]
    budget = _Budget()
    bases: dict[str, Basis] = {}
    nudged = False
    for _round in range(MAX_ROUNDS):
        turn: LlmTurn | None = None
        stream = router.converse_stream(
            task,
            system=SYSTEM,
            messages=messages,
            tools=tools,
            max_tokens=_MAX_TOKENS,
            strength=strength,
            # `vision.meal`'s own role, named: the loop is the meal estimate, not a chat turn.
            slot_role=SlotRole.INGEST,
            local_only=True,
        )
        # Closed at once when a write fails or the meal is gone, so the model stops generating
        # before the fallback asks it again.
        async with contextlib.aclosing(stream):  # type: ignore[type-var]
            async for part in stream:
                if isinstance(part, (ReasoningChunk, TextChunk)):
                    trace.think(part.text)
                elif isinstance(part, LlmTurn):
                    turn = part
                    # The turn is whole: put its last words out now, before a tool runs and
                    # holds them back for its length.
                    await trace.flush(force=True)
                    continue
                await trace.flush()
        if turn is None:
            return None
        submit = next((c for c in turn.tool_calls if c.name == SUBMIT), None)
        if submit is not None:
            try:
                drafts = parse_estimate(submit.arguments, usuals, bases)
            except ValueError:
                drafts = None
            if drafts is not None:
                based = sum(1 for d in drafts if d.ref_source)
                trace.step(
                    f"Settled on {len(drafts)} item{'' if len(drafts) == 1 else 's'}"
                    + (f", {based} based on the food tables" if based else "")
                )
                await trace.flush(force=True)
                return drafts
        if not turn.tool_calls:
            # A model that answered in prose (or JSON in its text) gets one reminder of the
            # way to hand in; a second such turn is the single call's to answer.
            parsed = _json_in(turn.text)
            if parsed is not None:
                try:
                    drafts = parse_estimate(parsed, usuals, bases)
                except ValueError:
                    drafts = None
                if drafts is not None:
                    trace.step(f"Settled on {len(drafts)} item{'' if len(drafts) == 1 else 's'}")
                    await trace.flush(force=True)
                    return drafts
            if nudged:
                return None
            nudged = True
            messages.append(
                AssistantMessage(
                    text=turn.text, reasoning=turn.reasoning, reasoning_model=turn.model
                )
            )
            messages.append(UserMessage(text=f"Hand in the estimate by calling {SUBMIT}."))
            continue
        results = [
            ToolResult(
                tool_call_id=call.id,
                content=(
                    "That estimate could not be read: give every item all its fields."
                    if call.name == SUBMIT
                    else await _run_tool(call, ctx, library, web, budget, bases, trace)
                ),
            )
            for call in turn.tool_calls
        ]
        await trace.flush()
        messages.append(
            AssistantMessage(
                text=turn.text,
                tool_calls=turn.tool_calls,
                reasoning=turn.reasoning,
                reasoning_model=turn.model,
            )
        )
        messages.append(ToolResultMessage(results=results))
    return None


def _json_in(text: str) -> Any:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(text[start : end + 1])
    except ValueError:
        return None


def searxng_search(client: SearxngClient) -> WebSearch:
    """The box's own SearXNG as the estimate's web search: no hosted tier, so a food's name
    goes to the engines SearXNG asks and to no paid API keyed to the owner."""

    async def search(query: str) -> list[Hit]:
        result = await client.search(query, SEARCH_HITS)
        return [Hit(h.title, h.url, h.snippet) for h in result.hits]

    return search
