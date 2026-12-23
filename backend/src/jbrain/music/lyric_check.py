"""Which lyric lines a sung track actually sings, and when (MUSIC_GEN_PLAN.md, "Lyric check").

ACE-Step can drop or change lines without a word (owner, 2026-12-15), so after a sung track
renders, the on-box whisper transcribes it with word times and confidence, and this module
lines what was heard up against the lyrics the track was asked to sing:

1. **Alignment, in code.** Both sides become plain word tokens and a global alignment (fuzzy
   word match, so whisper's "gonna" still meets "going") pairs them. Each lyric line gets the
   share of its words that were heard, the times of its first and last heard word, and their
   mean confidence. A line most of whose words were heard is sung; one with none is skipped.
2. **Reconcile, by the language model.** Only the doubtful lines (partly heard, unheard, or
   heard with low confidence) go to the model, each with the heard words around where it
   should sit. It settles each as sung, changed (sung with other words) or skipped, and picks
   the heard words that are the line. Whisper on a full mix mishears sung words, so a line
   alignment calls skipped is often there in other spellings; that is the model's call to make.
   The model's answer is checked against the heard words it was shown, and a failure keeps the
   alignment's verdicts rather than failing the check.

The result is stored on the track (`generated_music.lyric_check`) as the per-line timing the
player, the card and jerv read.
"""

from __future__ import annotations

import asyncio
import json
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Literal

import structlog

from jbrain import model_calls
from jbrain.llm import LlmRouter
from jbrain.llm.promptfile import load_prompt
from jbrain.transcribe import Word

log = structlog.get_logger()

TASK = "music.lyrics"
VERSION = 1
_PROMPT = load_prompt(Path(__file__).parents[1] / "agent" / "prompts" / "music_lyrics.prompt")
# The verdict plus a full thinking trace at the engine's one level, which checks every line.
_MAX_TOKENS = 6144

Status = Literal["sung", "changed", "skipped"]
_STATUSES = frozenset({"sung", "changed", "skipped"})

_TAG_LINE = re.compile(r"^\[[^\]]*\]$")
# A tag's own cue ("[Chorus - anthemic]") is a direction, not a section name.
_TAG_NAME = re.compile(r"^\[\s*([^\]\-:]*)")
# Scripts written without spaces between words: aligned character by character.
_UNSPACED = frozenset({"ja", "zh", "th", "lo", "my", "km"})

# A line is sung when this share of its words was heard, and skipped when under the lower one.
_SUNG_SHARE = 0.7
_SKIPPED_SHARE = 0.25
# A sung line heard this unsurely goes to the model too.
_LOW_CONFIDENCE = 0.45
# How alike two words must be to pair (difflib ratio): "gonna"/"going" pair, "rain"/"run" don't.
_WORD_MATCH = 0.6
# Heard words shown either side of a doubtful line's window, so the model sees its neighbours.
_CONTEXT_WORDS = 6
# Past this many heard words a line's window is cut, so one wild transcript cannot fill the
# prompt; past this many doubtful lines the rest keep the alignment's verdict.
_WINDOW_CAP = 80
_DOUBTFUL_CAP = 40
# Half the alignment band, in tokens: how far a lyric token may sit from its share of the song.
_BAND = 400


@dataclass(frozen=True)
class LyricLine:
    """One sung lyric line and what became of it. Times are ms into the track, None when the
    line was never heard; `heard` is the words whisper heard for it."""

    n: int
    text: str
    section: str
    status: Status
    start_ms: int | None
    end_ms: int | None
    confidence: float
    heard: str


@dataclass(frozen=True)
class HeardWord:
    t: str
    s: int
    e: int
    c: float


@dataclass(frozen=True)
class LyricCheck:
    """The stored result. `coverage` is the share of lines sung or changed; `by` says whether
    the model settled the doubtful lines or the alignment's verdicts stand."""

    lines: tuple[LyricLine, ...]
    words: tuple[HeardWord, ...]
    coverage: float
    by: Literal["model", "alignment"]
    checked_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def to_json(self) -> dict[str, Any]:
        return {
            "version": VERSION,
            "state": "done",
            "checked_at": self.checked_at,
            "coverage": round(self.coverage, 4),
            "by": self.by,
            "lines": [asdict(line) for line in self.lines],
            "words": [asdict(w) for w in self.words],
        }


def failed(reason: str) -> dict[str, Any]:
    """The stored shape of a check that could not run, so the card can say why."""
    return {
        "version": VERSION,
        "state": "failed",
        "checked_at": datetime.now(UTC).isoformat(),
        "error": reason[:300],
    }


@dataclass(frozen=True)
class _Sung:
    n: int
    text: str
    section: str
    tokens: tuple[str, ...]


def sung_lines(lyrics: str) -> list[_Sung]:
    """The lyric lines that are meant to be sung, each with its section and tokens. Tags and
    blank lines are not; a line of only punctuation has no tokens and is dropped too."""
    out: list[_Sung] = []
    section = ""
    for raw in lyrics.split("\n"):
        line = raw.strip()
        if not line:
            continue
        if _TAG_LINE.match(line):
            name = _TAG_NAME.match(line)
            section = (name.group(1).strip() if name else "") or section
            continue
        tokens = tuple(_tokens(line))
        if tokens:
            out.append(_Sung(n=len(out), text=line, section=section, tokens=tokens))
    return out


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.casefold())
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def _tokens(text: str, language: str = "") -> list[str]:
    folded = _fold(text)
    words = re.findall(r"\w+", folded.replace("'", "").replace("’", ""))
    if language in _UNSPACED:
        return [ch for word in words for ch in word]
    return words


def _alike(a: str, b: str) -> bool:
    if a == b:
        return True
    if min(len(a), len(b)) <= 2:
        return False
    return SequenceMatcher(None, a, b, autojunk=False).ratio() >= _WORD_MATCH


def align(lyric_tokens: list[str], heard_tokens: list[str]) -> list[int | None]:
    """For each lyric token, the heard token it pairs with, or None. Needleman-Wunsch with a
    fuzzy match: whisper's words come in the song's order, so a global alignment keeps a
    repeated chorus paired with the right pass instead of the first one it resembles.

    Banded: lyrics and transcript move through the song together, so each lyric token is only
    compared with heard tokens near its share of the way through. Without the band, 4000
    characters of Japanese against their transcript, aligned character by character, are 16
    million cells of pure Python."""
    n, m = len(lyric_tokens), len(heard_tokens)
    if n == 0 or m == 0:
        return [None] * n
    match, gap = 2, -1
    # Wide enough that a run of dropped lines or a stretch of invented words still fits, and
    # that neighbouring rows always overlap however unequal the two lengths are.
    band = max(_BAND, abs(n - m) // 4 + _BAND, m // n + 2)
    lo = [max(0, i * m // n - band) for i in range(n + 1)]
    hi = [min(m, i * m // n + band) for i in range(n + 1)]
    lo[0], hi[n] = 0, m
    neg = -(10**9)
    # A song repeats a small vocabulary, so the fuzzy comparison runs once per distinct pair.
    seen: dict[tuple[str, str], bool] = {}

    def alike(i: int, j: int) -> bool:
        key = (lyric_tokens[i], heard_tokens[j])
        if key not in seen:
            seen[key] = _alike(*key)
        return seen[key]

    # prev / row hold rows i-1 and i of the scores (the first i lyric and j heard tokens, at
    # j - lo[i]). moves[i] keeps the step that reached each cell, all the traceback needs:
    # 0 a pair, 1 a lyric token unheard, 2 a heard token unmatched.
    prev: list[int] = [j * gap for j in range(hi[0] + 1)]
    moves: list[bytearray] = [bytearray([2] * (hi[0] + 1))]
    for i in range(1, n + 1):
        plo, phi = lo[i - 1], hi[i - 1]
        row: list[int] = []
        move = bytearray()
        for j in range(lo[i], hi[i] + 1):
            best, step = neg, 1
            if plo <= j <= phi:
                best = prev[j - plo] + gap
            if j > lo[i] and row[-1] + gap > best:
                best, step = row[-1] + gap, 2
            if j > 0 and plo <= j - 1 <= phi:
                diag = prev[j - 1 - plo] + (match if alike(i - 1, j - 1) else gap)
                if diag >= best:
                    best, step = diag, 0
            row.append(best)
            move.append(step)
        prev = row
        moves.append(move)
    pairs: list[int | None] = [None] * n
    i, j = n, m
    while i > 0 and j > 0:
        step = moves[i][j - lo[i]]
        if step == 0:
            if alike(i - 1, j - 1):
                pairs[i - 1] = j - 1
            i, j = i - 1, j - 1
        elif step == 1:
            i -= 1
        else:
            j -= 1
    return pairs


@dataclass
class _Verdict:
    line: _Sung
    status: Status
    first: int | None
    last: int | None
    share: float
    confidence: float


def judge(lines: list[_Sung], words: list[HeardWord], language: str) -> list[_Verdict]:
    """The alignment's verdict on every line: heard share, heard-word span and confidence."""
    flat: list[tuple[int, int]] = []  # (line index, token index within the line)
    lyric_tokens: list[str] = []
    for li, line in enumerate(lines):
        toks = _tokens(line.text, language)
        for ti, tok in enumerate(toks):
            flat.append((li, ti))
            lyric_tokens.append(tok)
    heard_tokens: list[str] = []
    owner: list[int] = []  # heard token -> index of the heard word it came from
    for wi, word in enumerate(words):
        for tok in _tokens(word.t, language):
            heard_tokens.append(tok)
            owner.append(wi)
    pairs = align(lyric_tokens, heard_tokens)
    hits: list[list[int]] = [[] for _ in lines]
    totals = [0] * len(lines)
    for (li, _), paired in zip(flat, pairs, strict=True):
        totals[li] += 1
        if paired is not None:
            hits[li].append(owner[paired])
    out: list[_Verdict] = []
    for li, line in enumerate(lines):
        heard = sorted(set(hits[li]))
        share = len(hits[li]) / totals[li] if totals[li] else 0.0
        conf = sum(words[w].c for w in heard) / len(heard) if heard else 0.0
        status: Status = (
            "sung" if share >= _SUNG_SHARE else "skipped" if share < _SKIPPED_SHARE else "changed"
        )
        out.append(
            _Verdict(
                line=line,
                status=status,
                first=heard[0] if heard else None,
                last=heard[-1] if heard else None,
                share=share,
                confidence=conf,
            )
        )
    return out


def _doubtful(v: _Verdict) -> bool:
    return v.status != "sung" or v.confidence < _LOW_CONFIDENCE


def _window(verdicts: list[_Verdict], at: int, n_words: int) -> tuple[int, int]:
    """The heard words a doubtful line could be: those between the nearest sure lines either
    side, with a few more for context, cut to `_WINDOW_CAP` around where the line should sit:
    its own partial hits when it has some, else its share of the way through its run of
    doubtful lines. Without that centring, every line of a long doubtful run at the start of a
    song would be shown only the run's first words."""
    lo, run_start = 0, 0
    for k in range(at - 1, -1, -1):
        v = verdicts[k]
        if not _doubtful(v) and v.last is not None:
            lo, run_start = v.last + 1, k + 1
            break
    hi, run_end = n_words - 1, len(verdicts) - 1
    for k in range(at + 1, len(verdicts)):
        v = verdicts[k]
        if not _doubtful(v) and v.first is not None:
            hi, run_end = v.first - 1, k - 1
            break
    lo, hi = max(0, lo - _CONTEXT_WORDS), min(n_words - 1, hi + _CONTEXT_WORDS)
    if hi - lo + 1 <= _WINDOW_CAP:
        return lo, hi
    here = verdicts[at]
    if here.first is not None and here.last is not None:
        centre = (here.first + here.last) // 2
    else:
        share = (at - run_start + 0.5) / (run_end - run_start + 1)
        centre = lo + int((hi - lo) * share)
    start = min(max(lo, centre - _WINDOW_CAP // 2), hi - _WINDOW_CAP + 1)
    return start, start + _WINDOW_CAP - 1


def _prompt_text(
    verdicts: list[_Verdict], words: list[HeardWord]
) -> tuple[str, dict[int, tuple[int, int]]]:
    """The model's input: every lyric line with the alignment's verdict, and for each doubtful
    one (the first `_DOUBTFUL_CAP` of them) the numbered heard words it could be. Returns the
    text and each doubtful line's window, which its answer must stay inside."""
    parts = ["Lyrics, with the alignment's first verdict on each line:"]
    for v in verdicts:
        mark = f"{v.status}, {round(v.share * 100)}% of words heard"
        if v.first is not None:
            mark += f", heard {v.first}-{v.last}, confidence {v.confidence:.2f}"
        parts.append(f"L{v.line.n} [{v.line.section or 'Song'}] {v.line.text}  ({mark})")
    windows: dict[int, tuple[int, int]] = {}
    parts.append("\nDoubtful lines, each with the numbered heard words where it would be:")
    for at, v in enumerate(verdicts):
        if not _doubtful(v) or len(windows) >= _DOUBTFUL_CAP:
            continue
        lo, hi = _window(verdicts, at, len(words))
        windows[v.line.n] = (lo, hi)
        heard = " ".join(f"{i}:{words[i].t}({words[i].c:.2f})" for i in range(lo, hi + 1))
        parts.append(f"L{v.line.n}: {heard or '(nothing heard here)'}")
    return "\n".join(parts), windows


_Settled = dict[int, tuple[Status, int | None, int | None]]


def _parse(raw: str, windows: dict[int, tuple[int, int]]) -> _Settled:
    """The model's verdicts, kept only where they are well formed: a doubtful line's number, a
    known status, and a heard-word span inside the window it was shown (none for skipped)."""
    text = raw.strip()
    start, end = text.find("["), text.rfind("]")
    if start < 0 or end <= start:
        return {}
    try:
        items = json.loads(text[start : end + 1])
    except ValueError:
        return {}
    out: _Settled = {}
    if not isinstance(items, list):
        return out
    for item in items:
        if not isinstance(item, dict):
            continue
        n, status = item.get("line"), item.get("status")
        if not isinstance(n, int) or n not in windows or status not in _STATUSES:
            continue
        if status == "skipped":
            out[n] = ("skipped", None, None)
            continue
        first, last = item.get("from"), item.get("to")
        lo, hi = windows[n]
        if not (isinstance(first, int) and isinstance(last, int) and lo <= first <= last <= hi):
            continue
        out[n] = (status, first, last)  # type: ignore[assignment]
    return out


def _fits(first: int | None, last: int | None, floor: int, ceiling: int | None) -> bool:
    """A span that starts after `floor` and ends before `ceiling` (None: no line after)."""
    if first is None or last is None:
        return False
    return first > floor and (ceiling is None or last < ceiling)


def _in_order(
    verdicts: list[_Verdict], settled: _Settled
) -> list[tuple[Status, int | None, int | None]]:
    """Every line's final (status, first, last): lines are sung in order and no two share heard
    words, whatever the model answered. The sure lines hold their spans; each doubtful line,
    in order, keeps the model's span if it fits between the line placed before it and the next
    sure line, else its alignment span if that fits, else no span (its alignment status)."""
    sure_starts: list[int | None] = [None] * len(verdicts)
    following: int | None = None
    for k in range(len(verdicts) - 1, -1, -1):
        sure_starts[k] = following
        v = verdicts[k]
        if not _doubtful(v) and v.first is not None:
            following = v.first
    out: list[tuple[Status, int | None, int | None]] = []
    last_end = -1
    for k, v in enumerate(verdicts):
        if not _doubtful(v):
            out.append((v.status, v.first, v.last))
            last_end = v.last if v.last is not None else last_end
            continue
        floor, ceiling = last_end, sure_starts[k]
        found = settled.get(v.line.n)
        if found is not None and (
            found[0] == "skipped" or _fits(found[1], found[2], floor, ceiling)
        ):
            out.append(found)
        elif _fits(v.first, v.last, floor, ceiling):
            out.append((v.status, v.first, v.last))
        else:
            out.append((v.status if v.status != "sung" else "changed", None, None))
        end = out[-1][2]
        last_end = end if end is not None else last_end
    return out


async def reconcile(
    router: LlmRouter, verdicts: list[_Verdict], words: list[HeardWord], *, ref: str
) -> bool:
    """Let the model settle the doubtful lines, in place. True when it answered usably; False
    (verdicts untouched) when it failed or there was nothing to settle."""
    if not any(_doubtful(v) for v in verdicts):
        return False
    user_text, windows = _prompt_text(verdicts, words)
    try:
        with model_calls.about(
            activity=model_calls.JOBS, kind="Song", ref=ref, purpose="Checking a song's lyrics"
        ):
            result = await router.complete(
                TASK, system=_PROMPT.render(), user_text=user_text, max_tokens=_MAX_TOKENS
            )
    except Exception:  # noqa: BLE001 — the alignment stands; the check never fails on the model
        log.warning("music.lyrics.reconcile_failed", ref=ref, exc_info=True)
        return False
    settled = _parse(result.text or "", windows)
    placed = _in_order(verdicts, settled)
    for v, (status, first, last) in zip(verdicts, placed, strict=True):
        if (status, first, last) == (v.status, v.first, v.last):
            continue
        v.status, v.first, v.last = status, first, last
        span = range(first, last + 1) if first is not None and last is not None else ()
        v.confidence = sum(words[i].c for i in span) / len(span) if span else 0.0
    return any(placed[k] == settled.get(v.line.n) for k, v in enumerate(verdicts))


def heard_words(transcript_words: tuple[Word, ...]) -> list[HeardWord]:
    return [
        HeardWord(t=w.text, s=w.start_ms, e=w.end_ms, c=round(w.confidence, 3))
        for w in transcript_words
        if w.text.strip()
    ]


def build(
    verdicts: list[_Verdict], words: list[HeardWord], by: Literal["model", "alignment"]
) -> LyricCheck:
    lines: list[LyricLine] = []
    for v in verdicts:
        span = words[v.first : v.last + 1] if v.first is not None and v.last is not None else []
        lines.append(
            LyricLine(
                n=v.line.n,
                text=v.line.text,
                section=v.line.section,
                status=v.status,
                start_ms=span[0].s if span else None,
                end_ms=span[-1].e if span else None,
                confidence=round(v.confidence, 3),
                heard=" ".join(w.t for w in span),
            )
        )
    sung = sum(1 for line in lines if line.status != "skipped")
    return LyricCheck(
        lines=tuple(lines),
        words=tuple(words),
        coverage=sung / len(lines) if lines else 1.0,
        by=by,
    )


async def check(
    router: LlmRouter | None,
    lyrics: str,
    transcript_words: tuple[Word, ...],
    *,
    language: str,
    ref: str,
) -> LyricCheck | None:
    """The whole check over one transcript, or None when the lyrics have nothing to sing."""
    lines = sung_lines(lyrics)
    if not lines:
        return None
    words = heard_words(transcript_words)
    # A long song is a few hundred thousand alignment cells: off the event loop.
    verdicts = await asyncio.to_thread(judge, lines, words, language)
    settled = router is not None and await reconcile(router, verdicts, words, ref=ref)
    return build(verdicts, words, "model" if settled else "alignment")
