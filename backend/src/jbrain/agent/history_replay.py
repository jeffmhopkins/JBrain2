"""jerv's history rebuilt from the transcript, tool calls and results included
(docs/plans/TOOL_RESULT_REPLAY_PLAN.md).

A chat turn used to see earlier turns as their prose only, so the evidence behind an answer
vanished when its turn ended — and the next turn guessed, or disowned an answer it had built
from real results. Here each earlier assistant turn is replayed as the model lived it: the
prose it wrote before each round of calls, the calls, their stored results, then the rest of
its prose.

On a local route (`exact`) a turn whose rounds were recorded (`agent_turns.wire`) replays
EXACTLY as the model was sent it: each round's own text, thinking and model, its calls with the
arguments as they were serialized, results with any model-only suffix, and the turn's own
user-side messages (its volatile blocks included). Anything less and the next turn's prompt is
not an extension of the last one — it diverges at the previous turn's first step, and a hybrid
model, which reuses its cache only from a checkpoint before the divergence, re-reads the whole
chat (docs/reference/PROMPT_CACHE.md, "A follow-up is an exact extension").

Replayed bulk — results, and on the exact path thinking and the turns' own blocks — is bounded
by a token budget, newest first. A turn before the session's stored
`replay_floor_seq` keeps its calls but replays a one-line stub for each result, so jerv knows
what it did and can run it again. The boundary moves only forward and in steps (over the high
water mark it advances whole turns until the kept results are under the low one), so the replay
is byte-identical turn over turn and the engine's prefix cache holds it. On the exact path the
marks are fractions of the whole prompt's estimated size against the context window, far apart:
every move costs one re-read of nearly the whole chat, so it should come rarely and go deep.
Everything is computed from stored rows with a fixed character-per-token ratio — never from a
calibrated estimate that drifts, which would move the boundary on its own.
"""

import json
import math
from collections.abc import Mapping, Sequence, Set
from dataclasses import dataclass
from typing import Any, Literal

from jbrain.agent.attachment_content import decorated_history_text, shelf_history_suffix
from jbrain.agent.compact_override import CompactOverride
from jbrain.agent.loop import PROSE_BREAK, TURN_MAX_TOKENS
from jbrain.agent.transcript_accumulator import INTERRUPTED
from jbrain.agent.transcript_store import TurnRecord
from jbrain.agent.url_provenance import SeenSites
from jbrain.llm import (
    AssistantMessage,
    LlmImage,
    LlmMessage,
    LlmVideo,
    ToolCall,
    ToolResult,
    ToolResultMessage,
    UserMessage,
)
from jbrain.llm.slot_roles import IMAGE_TOKENS_CHARGE, VIDEO_FPS

# Fixed, so the boundary depends on the stored text alone.
CHARS_PER_TOKEN = 4
# What a replayed tool picture is counted as, in tokens: a 1024x576 generated image reads as
# ~600 on Qwen-VL's grid and a 2000 px still ~2,500, under the 4,096 the slot charges at most.
PICTURE_TOKENS = 2048
# The least one reads as (a 1024x576 is ~600): the gap up to the router's fixed charge is what
# the engine's own count may leave out of what the router will book.
PICTURE_LEAST_TOKENS = 512
# The owner's budget for replayed results (2026-10-06), and the level a move brings them back to.
# On the exact path it bounds everything replayed beyond the prose: thinking and each turn's own
# blocks count against it too, so the chat's growth stays inside the same ceiling.
REPLAY_BUDGET_TOKENS = 64 * 1024
REPLAY_LOW_WATER_TOKENS = 48 * 1024
# The exact (local) path compacts rarely and deeply instead (owner, 2026-10-08). A move there
# re-reads nearly the whole chat — measured: 99,160 tokens from zero, ~5½ minutes — and the
# 64k/48k marks, only 16k apart, had a page-heavy chat paying that every couple of research
# turns. Measured against the whole prompt and the window instead, in REAL tokens.
#
# Two levels, not one (owner, 2026-12-06): past `suggest` the Context sheet offers Compact now,
# past `force` the next turn compacts by itself, and either trims to `keep`. Fractions of the
# window for a 262k chat slot (Flash-Next: 157k / 210k / 131k), held to absolute ceilings for a
# 1M one (Qwen4: 384k / 512k / 192k). Measured on the box (2026-12-06, scripts/haystack-bench.py):
# Qwen4 recalled every needle to ~1M, so recall does not set the levels; prefill speed does. It
# falls with depth (~610 tok/s near the start, ~300 by 260k, ~135 near 1M), so re-reading a 256k
# keep takes ~9-11 min, past the local call's 600 s read timeout. 192k re-reads in ~6-7.
# The PWA's meter mirrors this rule (frontend/src/agent/compaction.ts).
SUGGEST_FRACTION = 0.60
FORCE_FRACTION = 0.80
KEEP_FRACTION = 0.50
SUGGEST_CEILING_TOKENS = 384 * 1024
FORCE_CEILING_TOKENS = 512 * 1024
KEEP_CEILING_TOKENS = 192 * 1024


@dataclass(frozen=True)
class CompactLevels:
    """Prompt sizes, in tokens, for one context window."""

    suggest: int
    force: int
    keep: int


# The owner's own levels, set from the Context sheet (owner, 2026-12-09), are held under this
# share of the window: past it a turn is too close to the cap to compact before it overflows.
OVERRIDE_MAX_FRACTION = 0.95


def compact_levels(window: int, override: CompactOverride | None = None) -> CompactLevels:
    default = CompactLevels(
        suggest=min(int(window * SUGGEST_FRACTION), SUGGEST_CEILING_TOKENS),
        force=min(int(window * FORCE_FRACTION), FORCE_CEILING_TOKENS),
        keep=min(int(window * KEEP_FRACTION), KEEP_CEILING_TOKENS),
    )
    if override is None or (override.suggest is None and override.force is None):
        return default
    force = default.force
    keep = default.keep
    if override.force is not None:
        force = min(override.force, int(window * OVERRIDE_MAX_FRACTION))
        # A compaction must leave the chat well under the level that fires the next one, but
        # never under the fixed overhead, where the whole-prompt rule (and the sheet's card)
        # would stop applying on a small window.
        keep = min(default.keep, max(force // 2, EXACT_OVERHEAD_TOKENS))
    suggest = default.suggest if override.suggest is None else override.suggest
    # Suggesting below the keep level would offer a compaction with nothing to trim.
    return CompactLevels(suggest=max(min(suggest, force), keep), force=force, keep=keep)


# The window when the caller cannot name one: the local chat slot's cap.
EXACT_CONTEXT_WINDOW = 262_144
# What every prompt carries besides the history: the system prompt, the tool array and this
# turn's own `now`/context blocks. Measured at 43.6k tokens for jerv on the box (2026-10-08),
# rounded up. Only a chat with no real count yet (turns stored before the count was) leans on
# it; once a turn carries one, that count already holds all of this.
EXACT_OVERHEAD_TOKENS = 48 * 1024
# A chat's own characters-per-token, measured off its last call, is held to this range: code
# and JSON run near 2.5, prose near 4.5, and anything outside is a count gone wrong.
MEASURED_CHARS_PER_TOKEN = (2.5, 4.5)
# Room the newest research turn must leave for a model call to answer in — the loop's per-call
# output cap, a quarter of it. Keeping that turn whole with less than this is a render past the
# slot cap, which overflows the moment it is sent, so it yields too.
OUTPUT_ROOM_TOKENS = TURN_MAX_TOKENS // 4
# One huge page must not spend the whole budget.
MAX_RESULT_CHARS = 16_000
# Tools whose output is never replayed in full, whatever the budget. None yet: the session's
# own RLS read is the firewall for a result as it is for the prose around it.
NEVER_REPLAYED: frozenset[str] = frozenset()

STUB = "[result not shown — older than this chat's replay budget; call the tool again to see it]"
_CUT = "\n[result cut at {n:,} characters — call the tool again to read the rest]"


@dataclass(frozen=True)
class Entry:
    """One earlier turn: its role, the text the anchor matcher keys on (a user turn exactly as
    the PWA's history entry spells it), and the messages the model receives for it. `tail`
    follows the turn's image anchor, where one is placed: a replayed user turn's own blocks and
    message came after its live anchor, so they must again."""

    role: Literal["user", "assistant"]
    text: str
    messages: tuple[LlmMessage, ...]
    tail: tuple[LlmMessage, ...] = ()
    # The turn's stored results and cited URLs whatever `messages` replays — what the URL
    # provenance gate (agent/url_provenance.py) seeds from, so a site a compacted turn found
    # stays fetchable after its result is cut to a stub. Never sent to the model.
    provenance: tuple[str, ...] = ()
    # A user turn that posted a widget's Ask Dave message: Dave's words, not the owner's, so a
    # later turn replaying it starts as having read outside text and trusts none of its sites.
    outside: bool = False


# The marker of a card the box posted with no turn behind it (`AgentTranscript.record_shown`).
BOX_CARD_MARKERS = frozenset({"widget_added"})


def box_card(turn: TurnRecord) -> bool:
    """A row the box posted in the chat for the owner to see, not a turn: Dave never said it,
    so it is not replayed to him (what it means reaches him as a system note instead)."""
    marker = turn.continuation
    return (
        turn.role == "assistant"
        and isinstance(marker, dict)
        and bool(BOX_CARD_MARKERS & marker.keys())
    )


def _replayable(step: dict[str, Any]) -> bool:
    # A shown-only step (jerv light's reply tags) is the box's work, not a call the model made.
    return bool(step.get("id")) and bool(step.get("name")) and not step.get("shown_only")


def replayed_error(step: dict[str, Any]) -> bool:
    """Whether a stored step goes back to the model as an error: as it went the first time,
    so a `failed` step (shown failed, read as a plain result) keeps the cached prefix."""
    return step.get("ok") is False and not step.get("failed")


def result_text(step: dict[str, Any]) -> str:
    summary = str(step.get("summary") or "")
    if len(summary) > MAX_RESULT_CHARS:
        return summary[:MAX_RESULT_CHARS] + _CUT.format(n=MAX_RESULT_CHARS)
    return summary


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _wire(turn: TurnRecord) -> dict[str, Any] | None:
    """The turn's recorded rounds, or None when there is no usable record (a turn stored before
    it existed, or a malformed one): the turn then replays from its prose. Every call must
    resolve to a stored step, whose result the replay sends."""
    wire = turn.wire
    if turn.role != "assistant" or not isinstance(wire, dict) or wire.get("v") != 1:
        return None
    if wire.get("full"):
        # The turn ended at (or near) the slot's ceiling: replayed whole it would overflow
        # every follow-up. The prose replay cuts its results — one re-read, and the chat lives.
        return None
    rounds = wire.get("rounds")
    if not isinstance(rounds, list):
        return None
    steps = {str(s.get("id")) for s in turn.tools if _replayable(s)} | _cut(wire)
    for r in rounds:
        if not isinstance(r, dict) or not isinstance(r.get("calls"), list):
            return None
        if any(_str(r.get(k)) is None for k in ("text", "reasoning", "model")):
            return None
        for call in r["calls"]:
            if not isinstance(call, dict) or _str(call.get("id")) not in steps:
                return None
            try:
                if not isinstance(json.loads(str(call.get("arguments"))), dict):
                    return None
            except ValueError:
                return None
    final = wire.get("final")
    if final is not None and (
        not isinstance(final, dict)
        or any(_str(final.get(k)) is None for k in ("text", "reasoning", "model"))
    ):
        return None
    return wire


def _cut(wire: dict[str, Any]) -> set[str]:
    """The calls a Stop kept from ever starting: made by the model, but with no stored step."""
    cut = wire.get("cut")
    return {c for c in cut if isinstance(c, str)} if isinstance(cut, list) else set()


def _input(wire: dict[str, Any] | None) -> tuple[tuple[str, ...], tuple[str, ...]] | None:
    """The turn's own user-side messages as sent: (before its image anchor, after it)."""
    record = wire.get("input") if wire is not None else None
    if not isinstance(record, dict):
        return None
    head, tail = record.get("head"), record.get("tail")
    if not isinstance(head, list) or not isinstance(tail, list) or not tail:
        return None
    if not all(isinstance(t, str) for t in (*head, *tail)):
        return None
    return tuple(head), tuple(tail)


def _turn_chars(turn: TurnRecord, *, exact: bool = False) -> int:
    wire = _wire(turn) if exact else None
    if wire is None:
        return sum(
            len(result_text(s))
            for s in turn.tools
            if _replayable(s) and s.get("name") not in NEVER_REPLAYED
        )
    suffixes = wire.get("suffixes") or {}
    rounds = wire["rounds"]
    results = sum(
        len(str(s.get("summary") or "")) + len(str(suffixes.get(s.get("id"), "")))
        for s in turn.tools
        if _replayable(s) and s.get("name") not in NEVER_REPLAYED
    )
    # A replayed picture has no characters, but it has tokens: counted at a typical tool
    # picture's size so the boundary moves with them, and the chat's measured ratio is not
    # skewed by tokens no character accounts for.
    results += _pictures(turn) * PICTURE_TOKENS * CHARS_PER_TOKEN
    thinking = sum(len(r["reasoning"]) for r in rounds)
    thinking += len(wire["final"]["reasoning"]) if wire.get("final") else 0
    own = _input(wire)
    blocks = sum(len(t) for t in (*own[0], *own[1])) if own is not None else 0
    return results + thinking + blocks


def _prose_chars(turn: TurnRecord) -> int:
    """What a turn replays whatever the floor: its prose, its calls' arguments, and a stub
    per result (counted on every turn — a few hundred characters over, never under)."""
    steps = [s for s in turn.tools if _replayable(s)] if turn.role == "assistant" else []
    return len(turn.content) + sum(len(json.dumps(s.get("args") or {})) + len(STUB) for s in steps)


def _measured(turn: TurnRecord) -> int | None:
    """The real size, in tokens, of the turn's last model call — its prompt plus what it wrote —
    as the engine reported it. None for a turn stored before the count was recorded."""
    wire = turn.wire
    usage = wire.get("usage") if turn.role == "assistant" and isinstance(wire, dict) else None
    if not isinstance(usage, dict):
        return None
    read, wrote = usage.get("input"), usage.get("output")
    if not isinstance(read, int) or not isinstance(wrote, int) or read <= 0:
        return None
    return read + max(wrote, 0)


def _unread_results(turn: TurnRecord) -> int:
    """Characters of results the turn's last call never read: its last round's, when the turn
    ended on calls rather than on an answer (a halt, a cut, a Stop)."""
    wire = turn.wire
    if not isinstance(wire, dict) or wire.get("final") is not None:
        return 0
    rounds = wire.get("rounds")
    last = rounds[-1] if isinstance(rounds, list) and rounds else None
    called = {c.get("id") for c in last.get("calls", [])} if isinstance(last, dict) else set()
    suffixes = wire.get("suffixes") or {}
    text = sum(
        len(str(s.get("summary") or "")) + len(str(suffixes.get(s.get("id"), "")))
        for s in turn.tools
        if s.get("id") in called
    )
    return text + _pictures(turn, called) * PICTURE_TOKENS * CHARS_PER_TOKEN


def _ended_full(turns: Sequence[TurnRecord]) -> bool:
    """The newest assistant turn overflowed, or ended within reach of the window (`full`)."""
    newest = next((t for t in reversed(turns) if t.role == "assistant"), None)
    wire = newest.wire if newest is not None else None
    return isinstance(wire, dict) and bool(wire.get("full"))


def advance_floor(
    turns: Sequence[TurnRecord],
    floor: int,
    *,
    exact: bool = False,
    context_window: int | None = None,
    overhead_tokens: int = EXACT_OVERHEAD_TOKENS,
    pending_chars: int = 0,
    compact_now: bool = False,
    override: CompactOverride | None = None,
) -> int:
    """The boundary this render uses: `floor`, moved forward by whole turns when the bulk
    it keeps exceeds the budget, until it is under the low water mark. The newest turn with
    tool RESULTS is never compacted, nor anything after it — it is what a follow-up asks about.
    Keyed on results, not on bulk: on the exact path every recorded turn has some (its `now`
    block, its thinking), and protecting merely the newest would let a "thanks" after a big
    research turn stub that turn for good. Moving it is the ONE place a render deliberately
    stops extending the last one: every turn it passes is re-rendered compact, once, and the
    engine re-reads from the oldest of them.

    `exact` sizes the whole prompt against `context_window` instead (`_whole_prompt`), unless
    the window is too small for that to leave the history any room. `pending_chars` is the
    message this render adds, which no stored row holds yet. `compact_now` is the owner's
    Compact now: on the exact path it trims to the keep level whatever the size. `override` is
    the owner's own suggest and force levels."""
    kept = [
        t for t in turns if t.role == "assistant" and t.seq >= floor and _turn_chars(t, exact=exact)
    ]
    if not kept:
        return floor
    window = context_window or EXACT_CONTEXT_WINDOW
    levels = compact_levels(window, override)
    if exact and overhead_tokens <= levels.keep:
        return _whole_prompt(
            turns, kept, floor, levels, window, overhead_tokens, pending_chars, compact_now
        )
    # The cloud path; and a small local window (a 32k or 64k model), whose fixed overhead alone
    # is past the keep level — the whole-prompt rule would compact it on every turn.
    total = sum(_turn_chars(t, exact=exact) for t in kept)
    if total <= REPLAY_BUDGET_TOKENS * CHARS_PER_TOKEN:
        return floor
    protected = _protected(kept)
    for turn in kept:
        if turn.seq >= protected:
            break
        total -= _turn_chars(turn, exact=exact)
        floor = turn.seq + 1
        if total <= REPLAY_LOW_WATER_TOKENS * CHARS_PER_TOKEN:
            break
    return floor


def _protected(kept: Sequence[TurnRecord]) -> int:
    with_results = [t.seq for t in kept if _turn_chars(t)]
    return with_results[-1] if with_results else kept[-1].seq


def prompt_tokens(
    turns: Sequence[TurnRecord],
    floor: int,
    *,
    overhead_tokens: int = EXACT_OVERHEAD_TOKENS,
    pending_chars: int = 0,
) -> tuple[float, float]:
    """The exact path's estimate of the next prompt, in real tokens, and the characters per
    token it was measured at. The newest turn that carries the engine's own count of its last
    call anchors the size; what came after it — later turns stored without a count, results
    that call never read, and this render's new message — is estimated from its characters at
    the chat's OWN ratio, measured off that same render, so a code- or JSON-heavy chat is not
    undercounted. A pasted document or an image on the new message is not in that estimate;
    everything already in the history is, by the count. A chat with no count at all falls back
    to the fixed overhead and 4 characters a token."""

    def bulk(t: TurnRecord) -> int:
        return _turn_chars(t, exact=True) if t.role == "assistant" and t.seq >= floor else 0

    anchor = next((i for i in range(len(turns) - 1, -1, -1) if _measured(turns[i])), None)
    if anchor is None:
        chars = overhead_tokens * CHARS_PER_TOKEN
        chars += sum(_prose_chars(t) + bulk(t) for t in turns) + pending_chars
        return chars / CHARS_PER_TOKEN, float(CHARS_PER_TOKEN)
    real = _measured(turns[anchor]) or 0
    unread = _unread_results(turns[anchor])
    rendered = overhead_tokens * CHARS_PER_TOKEN
    rendered += sum(_prose_chars(t) + bulk(t) for t in turns[: anchor + 1]) - unread
    low, high = MEASURED_CHARS_PER_TOKEN
    ratio = min(high, max(low, rendered / real))
    since = sum(_prose_chars(t) + bulk(t) for t in turns[anchor + 1 :])
    return real + (unread + since + pending_chars) / ratio, ratio


def _whole_prompt(
    turns: Sequence[TurnRecord],
    kept: Sequence[TurnRecord],
    floor: int,
    levels: CompactLevels,
    window: int,
    overhead_tokens: int,
    pending_chars: int,
    compact_now: bool,
) -> int:
    """The exact path's rule, in real tokens (`prompt_tokens`). Compacts when the prompt
    reaches the force level, when the owner asked (`compact_now`), or regardless when the
    newest turn ended `full` (it overflowed, or came within reach of the window) — down to the
    keep level. The newest research turn yields only when keeping it would leave less than
    `OUTPUT_ROOM_TOKENS` of the window to answer in."""
    size, ratio = prompt_tokens(
        turns, floor, overhead_tokens=overhead_tokens, pending_chars=pending_chars
    )
    # The router books each picture and frame pair at its ceiling, not at what it reads as, and
    # refuses a prompt past the window before sending it. A refused turn stores nothing that
    # would compact the chat, so the chat compacts here first.
    booked = sum(_unbooked(t) for t in kept)
    room = window - OUTPUT_ROOM_TOKENS
    crowded = booked > 0 and size + booked > room
    if size < levels.force and not crowded and not compact_now and not _ended_full(turns):
        return floor
    if compact_now and size <= levels.keep and not crowded and not _ended_full(turns):
        # Already as small as a compaction would leave it: moving now buys a re-read for nothing.
        return floor
    protected = _protected(kept)
    for turn in kept:
        if turn.seq >= protected and size + booked <= room:
            break
        size -= _turn_chars(turn, exact=True) / ratio
        booked -= _unbooked(turn)
        floor = turn.seq + 1
        # Half the window, not just under it: a crowded chat would compact again next turn.
        if size <= levels.keep and size + booked <= window * KEEP_FRACTION:
            break
    return floor


def _assistant_messages(turn: TurnRecord, *, full: bool) -> tuple[LlmMessage, ...]:
    steps = [s for s in turn.tools if _replayable(s)]
    content = turn.content
    out: list[LlmMessage] = []
    at = 0
    i = 0
    while i < len(steps):
        # One round: the calls made at the same point in the prose.
        offset = min(max(int(steps[i].get("text_offset") or 0), at), len(content))
        round_steps = [steps[i]]
        i += 1
        while i < len(steps) and int(steps[i].get("text_offset") or 0) <= offset:
            round_steps.append(steps[i])
            i += 1
        out.append(
            AssistantMessage(
                text=_round_text(content, at, offset),
                tool_calls=tuple(
                    ToolCall(
                        id=str(s["id"]), name=str(s["name"]), arguments=dict(s.get("args") or {})
                    )
                    for s in round_steps
                ),
            )
        )
        out.append(
            ToolResultMessage(
                results=tuple(
                    ToolResult(
                        tool_call_id=str(s["id"]),
                        content=(
                            result_text(s) if full and s.get("name") not in NEVER_REPLAYED else STUB
                        ),
                        is_error=replayed_error(s),
                    )
                    for s in round_steps
                )
            )
        )
        at = offset
    rest = _round_text(content, at, len(content))
    if rest or not out:
        out.append(AssistantMessage(text=rest))
    return tuple(out)


def _round_text(content: str, at: int, end: int) -> str:
    """A round's text as the model wrote it. The streamed answer opens each stretch that
    follows a tool round, after some answer, with exactly `PROSE_BREAK` (`loop._ProseBreaks`),
    which the model never wrote: the live loop sent the next round the model's own text, so a
    replay carrying the break would no longer extend that prompt."""
    text = content[at:end]
    return text.removeprefix(PROSE_BREAK) if at > 0 else text


def _refs(wire: dict[str, Any], key: str) -> dict[str, list[dict[str, Any]]]:
    """Each result's recorded `key` ("images" or "videos") by call id; malformed entries are
    left out, which replays that result without them."""
    record = wire.get(key)
    if not isinstance(record, dict):
        return {}
    out: dict[str, list[dict[str, Any]]] = {}
    for call_id, refs in record.items():
        if (
            isinstance(refs, list)
            and refs
            and all(
                isinstance(r, dict) and _str(r.get("media_type")) and _str(r.get("sha"))
                for r in refs
            )
        ):
            out[str(call_id)] = refs
    return out


def _image_refs(wire: dict[str, Any]) -> dict[str, list[tuple[str, str]]]:
    """Each result's recorded pictures as (media type, digest), by call id."""
    return {k: [(r["media_type"], r["sha"]) for r in v] for k, v in _refs(wire, "images").items()}


def _video_refs(wire: dict[str, Any]) -> dict[str, list[tuple[str, str, float | None]]]:
    """Each result's recorded clips as (media type, digest, seconds), by call id."""

    def seconds(ref: dict[str, Any]) -> float | None:
        value = ref.get("seconds")
        return float(value) if isinstance(value, int | float) else None

    return {
        k: [(r["media_type"], r["sha"], seconds(r)) for r in v]
        for k, v in _refs(wire, "videos").items()
    }


def _frame_pairs(seconds: float | None) -> int:
    """The images a clip costs: the engine samples a frame a second and merges each two."""
    return math.ceil(((seconds or 0) * VIDEO_FPS + 1) / 2)


def media_digests(
    turns: Sequence[TurnRecord], floor: int, *, images: bool, videos: bool
) -> list[str]:
    """The digests of every tool picture and clip an exact render from `floor` replays, newest
    turn first, so the caller can read their bytes before `build`."""
    keys = [k for k, wanted in (("images", images), ("videos", videos)) if wanted]
    out: dict[str, None] = {}
    for turn in reversed(turns):
        wire = _wire(turn) if turn.seq >= floor else None
        for key in keys if wire is not None else ():
            for refs in _refs(wire or {}, key).values():
                out.update(dict.fromkeys(r["sha"] for r in refs))
    return list(out)


def _pictures(turn: TurnRecord, calls: Set[str] | None = None) -> int:
    """How many images the turn's replayed tool pictures and clips cost (`calls` only those
    calls'): a clip costs one per merged pair of frames."""
    wire = _wire(turn)
    if wire is None:
        return 0
    count = 0
    for call_id, stills in _image_refs(wire).items():
        count += len(stills) if calls is None or call_id in calls else 0
    for call_id, clips in _video_refs(wire).items():
        count += sum(_frame_pairs(s) for *_, s in clips) if calls is None or call_id in calls else 0
    return count


def _unbooked(turn: TurnRecord) -> int:
    """What the router may book for the turn's pictures and clips past what the engine counted
    for them. A clip's frames are cut near 1080p, so a pair reads as `PICTURE_TOKENS`; a picture
    can be small."""
    wire = _wire(turn)
    if wire is None:
        return 0
    stills = sum(len(refs) for refs in _image_refs(wire).values())
    pairs = _pictures(turn) - stills
    return stills * (IMAGE_TOKENS_CHARGE - PICTURE_LEAST_TOKENS) + pairs * (
        IMAGE_TOKENS_CHARGE - PICTURE_TOKENS
    )


def _shown(
    refs: Sequence[tuple[str, str]] | None, media: Mapping[str, str]
) -> tuple[LlmImage, ...]:
    """A result's pictures as the model was shown them, or none when any one is unreadable:
    a partial set is a different prompt anyway, and fewer pictures cost less to re-read."""
    if not refs or any(sha not in media for _, sha in refs):
        return ()
    return tuple(LlmImage(media_type=kind, data=media[sha]) for kind, sha in refs)


def _played(
    refs: Sequence[tuple[str, str, float | None]] | None, media: Mapping[str, str]
) -> tuple[LlmVideo, ...]:
    """`_shown` for a result's clips."""
    if not refs or any(sha not in media for _, sha, _ in refs):
        return ()
    return tuple(LlmVideo(media_type=kind, data=media[sha], seconds=s) for kind, sha, s in refs)


def _exact_messages(
    turn: TurnRecord, wire: dict[str, Any], media: Mapping[str, str]
) -> tuple[LlmMessage, ...]:
    """The turn's rounds exactly as the model was sent them, then its final answer. A result
    that showed the model pictures or a clip shows them again (`media`, by digest): without them the
    next turn's prompt diverged at the first such result, and a hybrid model re-read the chat
    from its start."""
    # A call a Stop kept from starting has no step, but the engine holds it: it answers as the
    # one that was cut does.
    steps: dict[str, dict[str, Any]] = {
        c: {"ok": False, "summary": INTERRUPTED} for c in _cut(wire)
    }
    steps |= {str(s["id"]): s for s in turn.tools if _replayable(s)}
    suffixes = wire.get("suffixes") or {}
    pictures, clips = _image_refs(wire), _video_refs(wire)
    out: list[LlmMessage] = []
    for r in wire["rounds"]:
        calls = tuple(
            ToolCall(id=c["id"], name=c["name"], arguments=json.loads(c["arguments"]))
            for c in r["calls"]
        )
        out.append(
            AssistantMessage(
                text=r["text"],
                tool_calls=calls,
                reasoning=r["reasoning"],
                reasoning_model=r["model"],
            )
        )
        if not calls:
            continue
        out.append(
            ToolResultMessage(
                results=tuple(
                    ToolResult(
                        tool_call_id=c.id,
                        content=(
                            STUB
                            if c.name in NEVER_REPLAYED
                            else str(steps[c.id].get("summary") or "") + str(suffixes.get(c.id, ""))
                        ),
                        is_error=replayed_error(steps[c.id]),
                        images=(
                            () if c.name in NEVER_REPLAYED else _shown(pictures.get(c.id), media)
                        ),
                        videos=(
                            () if c.name in NEVER_REPLAYED else _played(clips.get(c.id), media)
                        ),
                    )
                    for c in calls
                )
            )
        )
    final = wire.get("final")
    if final is not None:
        out.append(
            AssistantMessage(
                text=final["text"], reasoning=final["reasoning"], reasoning_model=final["model"]
            )
        )
        return tuple(out)
    # No final round recorded (the turn stopped on a tool, a cap or an error): the prose after
    # the rounds, which no earlier prompt held, so any spelling of it extends the last one.
    said = "".join(r["text"] for r in wire["rounds"])
    if turn.content.startswith(said):
        rest = _round_text(turn.content, len(said), len(turn.content))
    else:
        # The prose no longer starts with the rounds' own text: a round's text was moved into
        # the thinking (gpt-oss's leaked analysis), or the stream opened a later stretch on a
        # new paragraph (`loop._ProseBreaks`). The answer is what was streamed after the last
        # call, as the prose replay reads it.
        called = {c["id"] for r in wire["rounds"] for c in r["calls"]}
        offsets = [int(s.get("text_offset") or 0) for s in turn.tools if s.get("id") in called]
        rest = _round_text(turn.content, max(offsets, default=0), len(turn.content))
    if rest or not out:
        out.append(AssistantMessage(text=rest))
    return tuple(out)


def _user_text(turn: TurnRecord) -> str:
    media = [
        a
        for a in turn.attachments
        if not a.shelved
        and (a.media_type.startswith("image/") or a.media_type.startswith("video/"))
    ]
    text = decorated_history_text(turn.content, media) if media else turn.content
    return text + shelf_history_suffix(turn.attachments)


def _provenance(turn: TurnRecord) -> tuple[str, ...]:
    texts: list[str] = []
    for step in turn.tools:
        if step.get("shown_only"):
            # Its words are the model's own (a reminder's line), which vouch for no site.
            continue
        texts.append(str(step.get("summary") or ""))
        for source in step.get("web_sources") or ():
            if isinstance(source, dict):
                texts.append(str(source.get("url") or ""))
    return tuple(t for t in texts if t)


def transcript_sites(turns: Sequence[TurnRecord]) -> SeenSites:
    """The URL provenance set a session's stored transcript vouches for: what the owner typed
    and what its tools returned, never the assistant's prose. For a turn that is not handed
    the chat as messages (a plan continuation, whose conversation is model-written plan text)."""
    seen = SeenSites()
    for turn in turns:
        if turn.role == "user":
            seen.add_text(turn.content, owner=True)
        elif turn.role == "assistant":
            for text in _provenance(turn):
                seen.add_text(text)
    return seen


def _users(texts: Sequence[str]) -> tuple[LlmMessage, ...]:
    return tuple(UserMessage(text=t) for t in texts)


def build(
    turns: Sequence[TurnRecord],
    floor: int,
    *,
    exact: bool = False,
    media: Mapping[str, str] | None = None,
) -> list[Entry]:
    """Every earlier turn, oldest first. Results of turns before `floor` are stubbed.

    `exact` (a local route) replays each recorded turn at or after `floor` exactly as it was
    sent — its own user-side messages included, on the user turn before it (or on itself when
    no user turn was stored, the deferred auto-resume), and the pictures and clips its results
    showed the model, from `media` (base64 by digest, `media_digests`; none of a kind the
    route cannot see).
    Off, every turn replays from its prose."""
    entries: list[Entry] = []
    turns = [t for t in turns if not box_card(t)]
    for index, turn in enumerate(turns):
        nxt = turns[index + 1] if index + 1 < len(turns) else None
        if turn.role == "user":
            text = _user_text(turn)
            # A plan step after it is not its reply (a turn that failed before it stored one):
            # the step carries its own input, and the owner's words keep theirs.
            own = (
                _input(_wire(nxt))
                if exact
                and nxt is not None
                and nxt.role == "assistant"
                and nxt.continuation is None
                and nxt.seq >= floor
                else None
            )
            outside = bool((turn.meta or {}).get("widget_ask"))
            if own is None:
                entries.append(Entry("user", text, (UserMessage(text=text),), outside=outside))
            else:
                entries.append(Entry("user", text, _users(own[0]), _users(own[1]), outside=outside))
        elif turn.role == "assistant":
            wire = _wire(turn) if exact and turn.seq >= floor else None
            if wire is None:
                messages = _assistant_messages(turn, full=turn.seq >= floor)
            else:
                messages = _exact_messages(turn, wire, media or {})
                own = _input(wire)
                if own is not None and (
                    index == 0 or turns[index - 1].role != "user" or turn.continuation is not None
                ):
                    messages = (*_users(own[0]), *_users(own[1]), *messages)
            entries.append(Entry("assistant", turn.content, messages, provenance=_provenance(turn)))
    return entries
