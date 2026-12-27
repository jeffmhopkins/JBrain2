"""The alert rules a watch runs on: what a run's `alert` makes the box do (WIDGETS_PLAN.md §6).

Pure: no I/O, no clock of its own, so every rule is a unit test. A run's code reports each thing
it watches as `{"level": "none"|"push"|"wake", "key": ..., "fields": {...}}` (one object, or a
list for several keys); `step` folds that into the watch's stored state and says whether this
run pushes, wakes Dave, or stays quiet. The shape is Home Assistant's `numeric_state` and Grafana
alerting's, which converge on the same few rules:

- **Fire on the crossing.** A key fires when it rises above the level it last fired at (none to
  push or wake, or push to wake); staying there fires nothing more.
- **Hold** for the widget's 1-3 runs in a row before firing, so one noisy reading never pings.
- **Re-arm** after the key reads clear (absent or `none`) for 2 runs in a row.
- **Cooldown** of 10 minutes per key between fires, and daily caps per watch (12 pushes, 4
  wakes): a wake past its cap goes out as a push, a push past its cap is swallowed.
- **Roll-up**: several keys firing in one run are one push (and at most one wake).

The words that reach the phone are the widget's own `alert_template` with `{field}` slots, never
the feed's: each field is cut to letters, digits and `.-_ ` and 40 characters, so a stranger's
feed can put a value in a slot but no link, no markup and no sentence of its own.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Final, Literal

Level = Literal["none", "push", "wake"]
LEVELS: Final[tuple[Level, ...]] = ("none", "push", "wake")
_RANK: Final[dict[str, int]] = {"none": 0, "push": 1, "wake": 2}

DEFAULT_HOLD: Final = 1
MAX_HOLD: Final = 3
REARM_CLEAR_RUNS: Final = 2
COOLDOWN: Final = timedelta(minutes=10)
MAX_PUSHES_PER_DAY: Final = 12
MAX_WAKES_PER_DAY: Final = 4
# A run reports at most this many keys, and the state keeps at most this many: a feed of a
# thousand planes is bounded before it is folded.
MAX_KEYS: Final = 20
MAX_KEY_CHARS: Final = 40
MAX_FIELD_CHARS: Final = 40
MAX_FIELDS: Final = 12
MAX_TEMPLATE_CHARS: Final = 160

_UNSAFE: Final = re.compile(r"[^A-Za-z0-9.\-_ ]")
_SLOT: Final = re.compile(r"\{([a-z][a-z0-9_]{0,23})\}")
_FIELD_NAME: Final = re.compile(r"[a-z][a-z0-9_]{0,23}")


def clean(value: object, limit: int = MAX_FIELD_CHARS) -> str:
    """A feed value as it may appear in a push: letters, digits and `.-_ `, at most `limit`
    characters. A float keeps a short spelling, so 4.100000001 reads 4.1."""
    if isinstance(value, bool):
        text = "yes" if value else "no"
    elif isinstance(value, float):
        text = f"{value:.6g}"
    else:
        text = str(value)
    return " ".join(_UNSAFE.sub("", " ".join(text.split())).split())[:limit].strip()


def template_slots(template: str) -> list[str]:
    return _SLOT.findall(template)


def template_problem(template: str) -> str | None:
    """Why `template` can't be a widget's alert words, or None. The site check is the caller's
    (`url_provenance.names_a_site`): this module stays free of the agent stack."""
    if len(template) > MAX_TEMPLATE_CHARS:
        return f"alert_template must be at most {MAX_TEMPLATE_CHARS} characters."
    if "\n" in template or "\r" in template:
        return "alert_template is one line."
    if not template.strip():
        return "alert_template is empty."
    if "{" in _SLOT.sub("", template) or "}" in _SLOT.sub("", template):
        return (
            "alert_template's slots are {name} in lowercase letters, digits and _, like"
            " {tail} {dist_nm} nm from the pad."
        )
    return None


def render(template: str, fields: Mapping[str, str]) -> str:
    """The template with each `{slot}` filled from the already-cleaned `fields` (a missing one
    is left empty), squeezed to single spaces."""
    text = _SLOT.sub(lambda m: fields.get(m.group(1), ""), template)
    return " ".join(text.split())


@dataclass(frozen=True)
class Reading:
    level: Level
    key: str
    fields: dict[str, str]


def readings(raw: object) -> list[Reading]:
    """A run's `alert`, one object or a list of them, as cleaned readings. Anything malformed is
    left out rather than failing the run: the picture and values still matter."""
    items = raw if isinstance(raw, list) else [raw] if isinstance(raw, dict) else []
    out: dict[str, Reading] = {}
    for item in items[: MAX_KEYS * 2]:
        if not isinstance(item, dict):
            continue
        level = item.get("level")
        if level not in _RANK:
            continue
        key = clean(item.get("key", ""), MAX_KEY_CHARS) or "alert"
        raw_fields = item.get("fields")
        fields: dict[str, str] = {}
        if isinstance(raw_fields, dict):
            for name, value in list(raw_fields.items())[:MAX_FIELDS]:
                if isinstance(name, str) and _FIELD_NAME.fullmatch(name):
                    fields[name] = clean(value)
        before = out.get(key)
        # One key read twice in a run counts at its higher level.
        if before is None or _RANK[level] > _RANK[before.level]:
            out[key] = Reading(level, key, fields)
        if len(out) >= MAX_KEYS:
            break
    return list(out.values())


@dataclass
class KeyState:
    """One key's place in the rules. `fired` is the level it last fired at since it re-armed;
    `held` counts runs in a row above that level, at no less than `held_level`; `clear` counts
    runs in a row it read clear."""

    fired: Level = "none"
    held: int = 0
    held_level: Level = "none"
    clear: int = 0
    since: str | None = None
    last_fire: str | None = None
    cleared: int = 0

    def stored(self) -> dict[str, Any]:
        return {
            "fired": self.fired,
            "held": self.held,
            "held_level": self.held_level,
            "clear": self.clear,
            "since": self.since,
            "last_fire": self.last_fire,
            "cleared": self.cleared,
        }

    @classmethod
    def of(cls, raw: object) -> KeyState:
        if not isinstance(raw, dict):
            return cls()

        def level(name: str) -> Level:
            value = raw.get(name)
            return value if value in _RANK else "none"  # type: ignore[return-value]

        def count(name: str) -> int:
            value = raw.get(name)
            return value if isinstance(value, int) and not isinstance(value, bool) else 0

        def stamp(name: str) -> str | None:
            value = raw.get(name)
            return value if isinstance(value, str) else None

        return cls(
            fired=level("fired"),
            held=count("held"),
            held_level=level("held_level"),
            clear=count("clear"),
            since=stamp("since"),
            last_fire=stamp("last_fire"),
            cleared=count("cleared"),
        )


@dataclass(frozen=True)
class Counts:
    """The watch's fires today, on the owner's calendar day `day`."""

    day: date | None = None
    pushes: int = 0
    wakes: int = 0

    def on(self, today: date) -> Counts:
        return self if self.day == today else Counts(today, 0, 0)


@dataclass(frozen=True)
class Fired:
    key: str
    level: Level
    fields: dict[str, str]


@dataclass(frozen=True)
class Step:
    """What one run decided: `level` is the run's one push (`push`), push and wake (`wake`), or
    nothing (`none`); `fired` the keys behind it, the highest first; `state` and `counts` the
    watch's new stored state."""

    level: Level
    fired: tuple[Fired, ...]
    state: dict[str, dict[str, Any]]
    counts: Counts
    suppressed: tuple[str, ...] = field(default=())


def _parse(raw: object) -> dict[str, KeyState]:
    if not isinstance(raw, dict):
        return {}
    return {str(k): KeyState.of(v) for k, v in raw.items()}


def _when(stamp: str | None) -> datetime | None:
    if stamp is None:
        return None
    try:
        return datetime.fromisoformat(stamp)
    except ValueError:
        return None


def step(
    state: object,
    alert: object,
    *,
    now: datetime,
    today: date,
    counts: Counts,
    hold: int = DEFAULT_HOLD,
) -> Step:
    """Fold one run's `alert` into the watch's `state` (the stored `alert_state`)."""
    hold = max(1, min(MAX_HOLD, hold))
    keys = _parse(state)
    counts = counts.on(today)
    seen = {r.key: r for r in readings(alert)}
    candidates: list[tuple[Reading, KeyState]] = []
    for key, reading in seen.items():
        st = keys.setdefault(key, KeyState())
        if reading.level == "none":
            continue
        st.clear = 0
        if _RANK[reading.level] <= _RANK[st.fired]:
            st.held, st.held_level = 0, "none"
            continue
        if st.held == 0:
            st.held_level = reading.level
            st.since = st.since if st.fired != "none" else now.isoformat()
        elif _RANK[reading.level] < _RANK[st.held_level]:
            # A hold fires at the level every run in it reached: one wake reading between
            # pushes is not a held wake.
            st.held_level = reading.level
        st.held += 1
        if st.held >= hold:
            candidates.append((reading, st))
    for key, st in keys.items():
        if key in seen and seen[key].level != "none":
            continue
        st.held, st.held_level = 0, "none"
        st.clear += 1
        if st.fired != "none" and st.clear >= REARM_CLEAR_RUNS:
            st.fired, st.since = "none", None
            st.cleared += 1
    fired: list[Fired] = []
    suppressed: list[str] = []
    pushes, wakes = counts.pushes, counts.wakes
    level: Level = "none"
    for reading, st in sorted(candidates, key=lambda c: -_RANK[c[1].held_level]):
        last = _when(st.last_fire)
        if last is not None and now - last < COOLDOWN:
            # Still held: it fires once the cooldown is over, if it still reads the same.
            suppressed.append(reading.key)
            continue
        want: Level = st.held_level
        if want == "wake" and (wakes >= MAX_WAKES_PER_DAY or level == "wake"):
            # One wake per run; past the day's wakes it still pushes.
            want = "push" if wakes >= MAX_WAKES_PER_DAY else "wake"
        if level == "none" and pushes >= MAX_PUSHES_PER_DAY:
            # Past the day's pushes: swallowed, and marked fired so it does not ping the moment
            # the day turns over while the same thing is still there.
            st.fired, st.held, st.held_level = st.held_level, 0, "none"
            suppressed.append(reading.key)
            continue
        if want == "wake" and level != "wake":
            level = "wake"
        elif level == "none":
            level = "push"
        st.fired, st.held, st.held_level = st.held_level, 0, "none"
        st.last_fire = now.isoformat()
        fired.append(Fired(reading.key, want, reading.fields))
    if level != "none":
        pushes += 1
    if level == "wake":
        wakes += 1
    return Step(
        level=level,
        fired=tuple(fired),
        state=_trim(keys, now),
        counts=Counts(today, pushes, wakes),
        suppressed=tuple(suppressed),
    )


def _trim(keys: dict[str, KeyState], now: datetime) -> dict[str, dict[str, Any]]:
    """Drop keys with nothing left to remember (re-armed, not holding, cooldown over), then the
    oldest past `MAX_KEYS`."""
    kept: dict[str, KeyState] = {}
    for key, st in keys.items():
        last = _when(st.last_fire)
        idle = st.fired == "none" and st.held == 0
        if idle and (last is None or now - last >= COOLDOWN) and st.clear >= REARM_CLEAR_RUNS:
            continue
        kept[key] = st
    ordered = sorted(kept.items(), key=lambda kv: kv[1].last_fire or kv[1].since or "")
    return {k: st.stored() for k, st in ordered[-MAX_KEYS:]}


def line(template: str | None, fired: tuple[Fired, ...], fallback: str) -> str:
    """The push's words: the template filled from the first key that fired (the highest), and
    how many more rode along. With no template, the box's own `fallback`."""
    if not fired:
        return fallback
    first = render(template, fired[0].fields) if template else ""
    text = first or fallback
    more = len(fired) - 1
    return f"{text} (+{more} more)" if more > 0 else text
