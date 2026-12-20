"""The song page's ask bar (YUE2_MUSIC_PLAN Y3, the owner's pick A with B's ask bar,
2026-12-18): the owner's words about a YuE2 song turned by the agent's model into one edit,
the same arguments jerv's `edit_music` takes. The screen shows the plan's steps; nothing
renders until the owner applies it, so a misread ask costs a glance, not a render.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from jbrain import model_calls
from jbrain.image_gen.gufo_music import YUE2_MAX_S
from jbrain.image_gen.render import MUSIC_BPM_RANGE
from jbrain.llm.promptfile import load_prompt
from jbrain.llm.types import UserMessage
from jbrain.models.music import GeneratedMusic
from jbrain.music import abc_reshape, splice
from jbrain.music.assist import _EFFORT, _ROLE, _TASK, AssistError, Conversant
from jbrain.music.stems import STEMS

EDIT_PROMPT: Final = load_prompt(Path(__file__).parent / "edit.prompt")
# A whole edited score comes back in the answer, so the budget is a score's, not a caption's.
_MAX_TOKENS = 8000
_TRIES = 2
_TEXT_FIELDS = ("style", "lyrics", "score", "section")


@dataclass(frozen=True)
class EditPlan:
    steps: list[str]
    style: str | None = None
    lyrics: str | None = None
    score: str | None = None
    section: str | None = None
    occurrence: int | None = None
    start: float | None = None
    end: float | None = None
    # Stems of the exact take to take out, or the only ones to keep (Y5): a mix, not a render.
    remove: tuple[str, ...] = ()
    keep: tuple[str, ...] = ()
    # Y6: done to the score in code, never by the model (`abc_reshape`).
    key: str | None = None
    tempo: int | None = None
    longer: int | None = None
    refusal: str | None = None

    @property
    def reshapes(self) -> bool:
        return self.key is not None or self.tempo is not None or self.longer is not None


def sections_line(check: dict[str, Any] | None) -> str:
    """The song's sections in order with their times, from its lyric check."""
    runs = splice.section_runs(check)
    if not runs:
        return "(not checked yet: no times)"
    return "; ".join(f"{name} {a:.0f}-{b:.0f} s" for name, a, b in runs)


def parse_plan(text: str) -> EditPlan:
    words = text.strip()
    if words.startswith("```"):
        words = words.split("\n", 1)[1] if "\n" in words else ""
        words = words.rsplit("```", 1)[0]
    start, end = words.find("{"), words.rfind("}")
    try:
        raw = json.loads(words[start : end + 1]) if start >= 0 < end else None
    except json.JSONDecodeError:
        raw = None
    if not isinstance(raw, dict):
        raise AssistError("The model's plan wasn't readable; try again.")
    steps = [str(s).strip() for s in raw.get("steps") or [] if str(s).strip()]
    refusal = str(raw.get("refusal") or "").strip() or None
    text_fields = {k: (str(raw[k]).strip() or None) if raw.get(k) else None for k in _TEXT_FIELDS}
    occurrence = _int(raw.get("occurrence"))
    lo, hi = _float(raw.get("start")), _float(raw.get("end"))
    if text_fields["section"] and (lo is not None or hi is not None):
        lo = hi = None
    if (lo is None) != (hi is None):
        lo = hi = None
    remove, keep = _stems(raw.get("remove")), _stems(raw.get("keep"))
    if remove and keep:
        keep = ()
    if remove or keep:
        # A mix of the take as it is: whatever else the model filled would be a new take.
        return EditPlan(steps=steps, remove=remove, keep=keep, refusal=refusal)
    key = str(raw.get("key") or "").strip() or None
    tempo, longer = _positive(raw.get("tempo")), _positive(raw.get("longer"))
    plan = EditPlan(
        steps=steps,
        occurrence=occurrence if text_fields["section"] else None,
        start=lo,
        end=hi,
        key=key,
        tempo=tempo,
        longer=longer,
        refusal=refusal,
        style=text_fields["style"],
        lyrics=text_fields["lyrics"],
        score=text_fields["score"],
        section=text_fields["section"],
    )
    if (
        not plan.refusal
        and not plan.reshapes
        and not any((plan.style, plan.lyrics, plan.score, plan.section, plan.start is not None))
    ):
        raise AssistError("The model planned no change; say it another way.")
    return plan


def _stems(value: object) -> tuple[str, ...]:
    items = value if isinstance(value, list) else [value] if isinstance(value, str) else []
    named = [str(s).strip().lower() for s in items]
    return tuple(dict.fromkeys(s for s in named if s in STEMS))


def _int(value: object) -> int | None:
    try:
        return max(1, round(float(str(value)))) if value is not None else None
    except (ValueError, OverflowError):
        return None


def _positive(value: object) -> int | None:
    """A tempo or bar count, or None: a model writes 0 for "no change" as often as null."""
    try:
        number = round(float(str(value))) if value is not None else 0
    except (ValueError, OverflowError):
        return None
    return number if number > 0 else None


def reshape_song(
    row: GeneratedMusic,
    *,
    score: str | None,
    key: str | None,
    tempo: int | None,
    longer: int | None,
) -> abc_reshape.Reshaped:
    """A key, tempo or longer applied to a stored song's score (Y6), for jerv's `edit_music`,
    the ask bar and the song page alike. `score` is an edited score to start from; with
    `longer` it is instead the longer score whose new bars were written for it."""
    source = row.score_abc or ""
    return abc_reshape.reshape(
        source if longer is not None or not score else score,
        key=key,
        tempo=tempo,
        longer=longer,
        bpm=row.bpm,
        quarters_per_bar=splice.quarters_per_bar(row.timesignature),
        duration_s=row.duration_s,
        max_s=YUE2_MAX_S,
        bpm_range=MUSIC_BPM_RANGE,
        written=score if longer is not None and score else None,
    )


def _float(value: object) -> float | None:
    try:
        number = float(str(value)) if value is not None else None
    except ValueError:
        return None
    return number if number is not None and math.isfinite(number) and number >= 0 else None


async def plan_edit(
    llm: Conversant,
    *,
    ask: str,
    style: str,
    lyrics: str,
    score: str,
    duration_s: float,
    lyric_check: dict[str, Any] | None,
    bpm: int,
    keyscale: str,
) -> EditPlan:
    system = EDIT_PROMPT.render(
        style=style.strip() or "(none)",
        lyrics=lyrics.strip() or "(none: instrumental)",
        sections=sections_line(lyric_check),
        duration=f"{duration_s:.0f}",
        tempo=str(bpm),
        key=keyscale,
        score=score.strip(),
    )
    last: AssistError | None = None
    for _ in range(_TRIES):
        with model_calls.about(
            activity=model_calls.CHAT, kind="Music", purpose="Planning a change to a song"
        ):
            result = await llm.converse(
                _TASK,
                system=system,
                messages=[UserMessage(text=ask.strip())],
                max_tokens=_MAX_TOKENS,
                slot_role=_ROLE,
                effort_override=_EFFORT,
            )
        try:
            return parse_plan(str(getattr(result, "text", "") or ""))
        except AssistError as exc:
            last = exc
    assert last is not None
    raise last
