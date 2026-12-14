"""Saved, parameterized report PRESETS (docs/archive/REPORT_PRESET_PLAN.md): the daily briefing
(`news_briefing`) and the research-plan templates (`plan(template=…)`).

A preset is a checked-in template that pins a report's SHAPE — its section outline and
the gather angles the research children work — so the same structure comes out for every
subject you point it at (every candidate on a ballot, every product in a bake-off). It is
what a template renders into a draft plan's tasks, and what the briefing engine runs.

A preset file is pure YAML (`*.preset`) with `{{ variable }}` slots — the SAME mustache
the prompt files use — filled per run from a `variables` dict. Rendering is strict: a
template that names a variable the caller didn't supply is a clean refusal, never a blank
substitution, so a half-filled report can't ship. Structure is validated at load
(startup), like every prompt file, so a malformed preset fails fast rather than mid-run.

The `source_mode` allowlist is checked by each consumer when it takes a rendered preset
(`news_briefing` refuses anything but a web briefing), not here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import structlog
import yaml

log = structlog.get_logger()

_PRESETS_DIR = Path(__file__).parent / "presets"

# The `{{ name }}` slot — the same shape `llm/promptfile.py` substitutes, so a preset author
# reuses the one templating convention the repo already has.
_VAR = re.compile(r"\{\{\s*(\w+)\s*\}\}")


class PresetError(ValueError):
    """A preset file is malformed (load time), or a render is missing a variable / names an
    unknown preset (call time). Surfaced to the caller as a clean refusal, never a crash."""


@dataclass(frozen=True)
class Preset:
    """One saved report template, as authored — every string still carries its `{{ var }}`
    slots. `variables` is the union of slots used across all templates, so a render can check
    the caller supplied them all before any substitution runs."""

    name: str
    description: str
    question: str
    objective: str
    source_mode: str
    sections: tuple[str, ...]
    angles: tuple[tuple[str, str], ...]  # (title, brief)
    variables: tuple[str, ...]
    # Optional TTL (REPORT_EXPIRY_PLAN.md): N days after which the nightly expiry sweep reaps
    # the persisted report. None = keep forever (the default; candidate_profile omits it,
    # daily_news sets 7). A scalar policy, not a `{{var}}` slot.
    retention_days: int | None
    # Which consumer takes this preset: `plan` (the default, a `plan(template=…)` research
    # template) or `briefing` (the lean deterministic-gather → single-writer builder behind
    # `news_briefing`, docs/plans/DAILY_NEWS_V2_PLAN.md). A scalar, not a `{{var}}` slot.
    engine: str
    # Optional public-records subject (a `{{var}}` template, e.g. `{{candidate}}`): when set, a
    # plan from this template opens with a records-sweep task under that name and its aliases.
    # Empty/absent = off (web mode only). Rendered like question/objective.
    records_subject: str


@dataclass(frozen=True)
class RenderedPreset:
    """A preset with every `{{ var }}` filled from a run's variables — what a plan template
    turns into tasks (an angle per research task, `sections` for the write-up) and what the
    briefing engine runs."""

    name: str
    question: str
    objective: str
    source_mode: str
    sections: tuple[str, ...]
    angles: tuple[tuple[str, str], ...]
    # The preset's TTL, passed straight through render (it carries no `{{var}}`), so the engine
    # stamps `expires_at` on the persisted report. None = keep forever.
    retention_days: int | None
    # The consumer that takes this preset (`plan` default, or `briefing`), passed through.
    engine: str
    # The rendered public-records subject (empty = off). Carries the run's {{candidate}}.
    records_subject: str


def _slots(text: str) -> set[str]:
    return {m.group(1) for m in _VAR.finditer(text)}


def _render(text: str, variables: dict[str, str], *, where: str) -> str:
    """Substitute every `{{ var }}` in `text`. A slot with no matching variable is a
    PresetError (strict, like promptfile.render) — a half-filled report is worse than a
    clean refusal, and `where` names the field so the error is actionable."""
    missing: set[str] = set()

    def sub(m: re.Match[str]) -> str:
        name = m.group(1)
        if name not in variables:
            missing.add(name)
            return m.group(0)
        return str(variables[name])

    out = _VAR.sub(sub, text)
    if missing:
        raise PresetError(f"{where}: missing variable(s) {sorted(missing)}")
    return out


def _pos_int_field(preset: str, field: str, value: object) -> int | None:
    """A scalar preset policy that is either absent (None) or a positive integer. A bool is an
    int subclass, so exclude it explicitly; anything non-positive or non-int is a load-time
    refusal (fail fast at startup) rather than a silently dropped policy."""
    if value is None:
        return None
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    raise PresetError(f"preset {preset!r}: `{field}` must be a positive integer")


def _coerce_preset(name: str, raw: object) -> Preset:
    """Validate one loaded YAML doc into a Preset, or raise PresetError. Structure only —
    the `source_mode` allowlist lives with each consumer, which refuses an unknown value
    when it takes the rendered preset."""
    if not isinstance(raw, dict):
        raise PresetError(f"preset {name!r}: top level must be a mapping")
    question = raw.get("question")
    if not isinstance(question, str) or not question.strip():
        raise PresetError(f"preset {name!r}: a non-empty `question` template is required")
    sections_raw = raw.get("sections")
    if not isinstance(sections_raw, list) or not sections_raw:
        raise PresetError(f"preset {name!r}: `sections` must be a non-empty list of headings")
    sections = tuple(str(s).strip() for s in sections_raw if str(s).strip())
    if not sections:
        raise PresetError(f"preset {name!r}: `sections` has no non-empty heading")
    angles_raw = raw.get("angles")
    if not isinstance(angles_raw, list) or not angles_raw:
        raise PresetError(f"preset {name!r}: `angles` must be a non-empty list of research briefs")
    angles: list[tuple[str, str]] = []
    for i, a in enumerate(angles_raw):
        if not isinstance(a, dict):
            raise PresetError(f"preset {name!r}: angle {i} must be a mapping with a `brief`")
        brief = a.get("brief")
        if not isinstance(brief, str) or not brief.strip():
            raise PresetError(f"preset {name!r}: angle {i} needs a non-empty `brief`")
        title = a.get("title")
        title = title.strip() if isinstance(title, str) and title.strip() else brief.strip()
        angles.append((title, brief.strip()))
    objective = raw.get("objective") or ""
    if not isinstance(objective, str):
        raise PresetError(f"preset {name!r}: `objective` must be a string")
    source_mode = str(raw.get("sources") or "web")
    engine = str(raw.get("engine") or "plan")
    # The public-records subject template (empty = off). A `{{var}}` template, so its slots
    # join `variables` below.
    records_subject = str(raw.get("records_subject") or "").strip()
    # The records sweep reads the open web; refuse it on a library/reports preset at load
    # rather than let the policy rot as a silent no-op.
    if records_subject and source_mode != "web":
        raise PresetError(
            f"preset {name!r}: `records_subject` requires `sources: web` (the public-records "
            "sweep reads the open web; it is inert on a library/reports source)"
        )
    # Optional scalar policies. Absent → None (the feature is off). Present → a positive int; a
    # bool, non-int, or non-positive value is a load-time refusal (fail fast at startup, like
    # every other malformed field) rather than a silently ignored policy.
    #   retention_days — the persisted report's TTL in days (REPORT_EXPIRY_PLAN.md).
    retention_days = _pos_int_field(name, "retention_days", raw.get("retention_days"))
    # The variables the caller must supply = every slot used anywhere in the template, the
    # records_subject template included (its {{candidate}} must be a declared, required variable).
    used: set[str] = set()
    for text in (
        question,
        objective,
        records_subject,
        *sections,
        *(b for _, b in angles),
        *(t for t, _ in angles),
    ):
        used |= _slots(text)
    return Preset(
        name=name,
        description=str(raw.get("description") or ""),
        question=question.strip(),
        objective=objective.strip(),
        source_mode=source_mode,
        sections=sections,
        angles=tuple(angles),
        variables=tuple(sorted(used)),
        retention_days=retention_days,
        engine=engine,
        records_subject=records_subject,
    )


def _load_all() -> dict[str, Preset]:
    """Load every `*.preset` file in the presets dir at import, keyed by file stem. A
    malformed file raises at import (startup), so a broken preset never reaches a run."""
    out: dict[str, Preset] = {}
    if not _PRESETS_DIR.is_dir():
        return out
    for path in sorted(_PRESETS_DIR.glob("*.preset")):
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        preset = _coerce_preset(path.stem, raw)
        out[preset.name] = preset
    return out


_PRESETS: dict[str, Preset] = _load_all()


def available() -> list[str]:
    """The names of every loaded preset, for an unknown-preset refusal message."""
    return sorted(_PRESETS)


def get(name: str) -> Preset | None:
    return _PRESETS.get(name)


def render_preset(name: str, variables: dict[str, str]) -> RenderedPreset:
    """Fill a preset's `{{ var }}` slots from `variables`. Raises PresetError for an unknown
    preset or a missing variable (both caller-correctable refusals)."""
    preset = _PRESETS.get(name)
    if preset is None:
        raise PresetError(f"unknown preset {name!r}; available: {available()}")
    v = variables or {}
    return RenderedPreset(
        name=preset.name,
        question=_render(preset.question, v, where=f"preset {name!r} question"),
        objective=_render(preset.objective, v, where=f"preset {name!r} objective")
        if preset.objective
        else "",
        source_mode=preset.source_mode,
        sections=tuple(
            _render(s, v, where=f"preset {name!r} section {i}")
            for i, s in enumerate(preset.sections)
        ),
        angles=tuple(
            (
                _render(t, v, where=f"preset {name!r} angle {i} title"),
                _render(b, v, where=f"preset {name!r} angle {i} brief"),
            )
            for i, (t, b) in enumerate(preset.angles)
        ),
        retention_days=preset.retention_days,
        engine=preset.engine,
        records_subject=_render(preset.records_subject, v, where=f"preset {name!r} records_subject")
        if preset.records_subject
        else "",
    )


def owner_zone(tz_name: str | None):  # -> ZoneInfo
    """The owner's IANA zone, or UTC when unset/unrecognized. A bad zone must never crash a
    render (mirrors SettingsStore.owner_timezone's fail-safe), so any error falls back to UTC."""
    if tz_name:
        try:
            return ZoneInfo(tz_name)
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return ZoneInfo("UTC")


def today_str(now_local: datetime) -> str:
    """The run date as a spoken, human date string (e.g. "Friday, August 09, 2026"), auto-supplied
    as the `{{today}}` preset variable. It dates a daily preset's question so each day is a distinct
    dedup row, and gives the writer the day to voice. Computed in the OWNER's local timezone — an
    evening run in US Eastern is already the next calendar day in UTC, so a UTC date would be a day
    ahead and split the dedup row (REPORT_PRESET_PLAN.md)."""
    return now_local.strftime("%A, %B %d, %Y")


def now_str(now_local: datetime) -> str:
    """The current LOCAL date + time of day, auto-supplied as `{{now}}`. It lets a time-sensitive
    preset frame its window relative to the ACTUAL moment (a "last 24 hours up to now" briefing run
    at 6 a.m. is really yesterday's news; run at 8 p.m., today's), rather than a bare calendar date
    that reads the same morning or night. Zone abbreviation included so the model knows the
    offset."""
    stamp = now_local.strftime("%A, %B %-d, %Y at %-I:%M %p")
    zone = now_local.strftime("%Z") or "UTC"
    return f"{stamp} {zone}"


def date_variables(tz_name: str | None) -> dict[str, str]:
    """The auto-supplied `{{today}}` and `{{now}}` for a run started now, in the owner's zone."""
    now_local = datetime.now(owner_zone(tz_name))
    return {"today": today_str(now_local), "now": now_str(now_local)}
