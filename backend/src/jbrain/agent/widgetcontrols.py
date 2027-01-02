"""A widget's controls: the inputs and buttons the app draws on its card (WIDGETS_PLAN.md §5b, W2).

Dave declares them when he saves the widget, with their defaults; they are approved with the
sources, because a `number` or `choice` input may fill a declared `{slot}` in a source URL and its
range or list then bounds what leaves the box. **Only the owner's tap sets a value** (the PUT
route): a turn, however tainted, can only change the declared defaults, and that change is an ask.
So nothing a turn computes reaches a URL, even a few bits at a time through a watched number.

Every function here is pure: the declared list in, a checked value or the refusal out
(`ControlError`, worded for Dave or the owner).
"""

from __future__ import annotations

import contextlib
import math
import re
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Final
from urllib.parse import quote, urlsplit

from jbrain.agent.url_provenance import names_a_site

INPUT_KINDS: Final = ("number", "choice", "toggle", "text")
# Only these fill a URL slot: the owner picks them from a range or a list checked on the box.
# A text or a toggle reaches the code only.
SLOT_KINDS: Final = frozenset({"number", "choice"})
MAX_INPUTS: Final = 6
MAX_BUTTONS: Final = 4
MAX_OPTIONS: Final = 6
MAX_OPTION_CHARS: Final = 32
MAX_LABEL_CHARS: Final = 24
MAX_UNIT_CHARS: Final = 8
MAX_TEXT_CHARS: Final = 60
MAX_ASK_CHARS: Final = 300
CONTROLS_FILE: Final = "controls.json"
# Past these a number is no setting anyone dials, and a float step this fine never lands on
# the grid a value is checked against.
MAX_ABS_NUMBER: Final = 1e12
MIN_STEP: Final = 1e-6

INPUT_NAME_RE: Final = re.compile(r"[a-z][a-z0-9_]{0,23}")
ACTION_RE: Final = re.compile(r"[a-z0-9][a-z0-9-]{0,23}")
SLOT_RE: Final = re.compile(r"\{([^{}]*)\}")
# Filled by the box, never an input: a fixed still address sits in a CDN's cache for hours
# (resortcams.com's live thumbnail, 2027-01-02), so the run's own clock busts it.
NOW_SLOT: Final = "now"

Control = dict[str, Any]


class ControlError(ValueError):
    """A declared control, a value or a slot that a rule refused; `str(exc)` says which."""


def _plain(raw: object, what: str, limit: int, *, empty: bool = False) -> str:
    """One line of printable text, at most `limit` characters."""
    if not isinstance(raw, str):
        raise ControlError(f"{what} must be text.")
    text = raw.strip()
    if (not text and not empty) or len(text) > limit:
        raise ControlError(f"{what} must be 1 to {limit} characters.")
    if any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise ControlError(f"{what} must be one line of plain text.")
    return text


def _number(raw: object, what: str) -> int | float:
    # bool is an int to Python, and True is not a radius. An int too big for a float
    # overflows `isfinite`, so the bound is checked on the int itself first.
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        raise ControlError(f"{what} must be a number.")
    if isinstance(raw, int) and abs(raw) > MAX_ABS_NUMBER:
        raise ControlError(f"{what} must be a number within ±{MAX_ABS_NUMBER:.0e}.")
    if not math.isfinite(raw) or abs(raw) > MAX_ABS_NUMBER:
        raise ControlError(f"{what} must be a number within ±{MAX_ABS_NUMBER:.0e}.")
    return raw


def _siteless(text: str, what: str) -> str:
    """Text that may end up in the Ask Dave message, which posts as the owner's own words: it
    must name no site, or the URL gate would trust one Dave put there."""
    if names_a_site(text):
        raise ControlError(f"{what} can't name a site, a link or an address.")
    return text


def _on_grid(value: float, low: float, step: float) -> bool:
    turns = (value - low) / step
    return abs(turns - round(turns)) <= 1e-9 * max(1.0, abs(turns))


def _num_input(item: Mapping[str, Any], base: Control) -> Control:
    name = base["name"]
    low = _number(item.get("min"), f"{name}'s min")
    high = _number(item.get("max"), f"{name}'s max")
    step = _number(item.get("step", 1), f"{name}'s step")
    if not low < high:
        raise ControlError(f"{name}'s min must be below its max.")
    if step < MIN_STEP or step > high - low:
        raise ControlError(
            f"{name}'s step must be at least {MIN_STEP} and no wider than its range."
        )
    default = _number(item.get("default", low), f"{name}'s default")
    if not low <= default <= high or not _on_grid(default, low, step):
        raise ControlError(f"{name}'s default must be in its range, on its step.")
    unit = _plain(item.get("unit", ""), f"{name}'s unit", MAX_UNIT_CHARS, empty=True)
    return base | {"min": low, "max": high, "step": step, "unit": unit, "default": default}


def _choice_input(item: Mapping[str, Any], base: Control) -> Control:
    name = base["name"]
    raw = item.get("options")
    if not isinstance(raw, list) or not 2 <= len(raw) <= MAX_OPTIONS:
        raise ControlError(f"{name} needs 2 to {MAX_OPTIONS} options.")
    options = [
        _siteless(_plain(o, f"an option of {name}", MAX_OPTION_CHARS), f"an option of {name}")
        for o in raw
    ]
    if len(set(options)) != len(options):
        raise ControlError(f"{name} lists an option twice.")
    default = item.get("default", options[0])
    if default not in options:
        raise ControlError(f"{name}'s default must be one of its options.")
    return base | {"options": options, "default": default}


def _input(item: Mapping[str, Any], kind: str) -> Control:
    name = str(item.get("name") or "").strip()
    if not INPUT_NAME_RE.fullmatch(name):
        raise ControlError(
            f"input name {name!r} must be 1 to 24 lowercase letters, digits and _, like radius."
        )
    if name == NOW_SLOT:
        raise ControlError(f"input name {NOW_SLOT!r} is the run's clock; pick another name.")
    base: Control = {
        "type": kind,
        "name": name,
        "label": _plain(item.get("label"), f"{name}'s label", MAX_LABEL_CHARS),
    }
    if kind == "number":
        return _num_input(item, base)
    if kind == "choice":
        return _choice_input(item, base)
    if kind == "toggle":
        default = item.get("default", False)
        if not isinstance(default, bool):
            raise ControlError(f"{name}'s default must be true or false.")
        return base | {"default": default}
    return base | {"default": _text_value(item.get("default", ""), name)}


def _text_value(raw: object, name: str) -> str:
    # A text reaches the code and the Ask Dave message; the message's rule holds for both,
    # whether Dave set it as the default or the owner typed it.
    return _siteless(_plain(raw, f"{name}'s text", MAX_TEXT_CHARS, empty=True), f"{name}'s text")


def _ask(item: Mapping[str, Any], names: set[str]) -> Control:
    label = _plain(item.get("label"), "the ask button's label", MAX_LABEL_CHARS)
    raw = item.get("message")
    if not isinstance(raw, str) or not raw.strip() or len(raw.strip()) > MAX_ASK_CHARS:
        raise ControlError(f"the ask button's message must be 1 to {MAX_ASK_CHARS} characters.")
    message = raw.strip()
    # The message posts as the owner's own words, whose links the URL gate trusts: a site Dave
    # wrote into it would become one the owner seemed to give. The same extraction the gate
    # runs on the owner's words decides, so a bare hostname or an IP is caught too.
    if "www." in message.lower() or names_a_site(SLOT_RE.sub(" ", message)):
        raise ControlError("the ask button's message can't name a site, a link or an address.")
    for slot in SLOT_RE.findall(message):
        if slot not in names:
            raise ControlError(f"the ask button's message names {{{slot}}}, which is no input.")
    if SLOT_RE.sub("", message).count("{") or SLOT_RE.sub("", message).count("}"):
        raise ControlError("the ask button's message has a stray { or }.")
    return {"type": "ask", "label": label, "message": message}


def parse_controls(raw: object) -> tuple[Control, ...]:
    """The declared controls, checked and in a canonical shape, inputs first, then the buttons,
    then the one ask; or ControlError naming the first that can't be one."""
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise ControlError('controls must be a list of {"type": ..., ...}.')
    found: list[Control] = []
    buttons: list[Control] = []
    asks: list[Mapping[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ControlError('each control is an object like {"type": "number", ...}.')
        kind = str(item.get("type") or "").strip().lower()
        if kind in INPUT_KINDS:
            found.append(_input(item, kind))
        elif kind == "button":
            action = str(item.get("action") or "").strip()
            if not ACTION_RE.fullmatch(action):
                raise ControlError(
                    f"button action {action!r} must be 1 to 24 lowercase letters, digits and"
                    " dashes, like zoom-in."
                )
            label = _plain(item.get("label"), f"button {action}'s label", MAX_LABEL_CHARS)
            buttons.append({"type": "button", "label": label, "action": action})
        elif kind == "ask":
            asks.append(item)
        else:
            raise ControlError(
                f"control type {kind!r} is not one of number, choice, toggle, text, button, ask."
            )
    if len(found) > MAX_INPUTS or len(buttons) > MAX_BUTTONS or len(asks) > 1:
        raise ControlError(
            f"a widget has at most {MAX_INPUTS} inputs, {MAX_BUTTONS} buttons and one ask button."
        )
    names = [c["name"] for c in found]
    if len(set(names)) != len(names):
        raise ControlError("two inputs share a name.")
    actions = [b["action"] for b in buttons]
    if len(set(actions)) != len(actions):
        raise ControlError("two buttons share an action.")
    ask = [_ask(asks[0], set(names))] if asks else []
    return (*found, *buttons, *ask)


def inputs_of(controls: Sequence[Control]) -> dict[str, Control]:
    return {c["name"]: c for c in controls if c.get("type") in INPUT_KINDS}


def actions_of(controls: Sequence[Control]) -> frozenset[str]:
    return frozenset(c["action"] for c in controls if c.get("type") == "button")


def ask_of(controls: Sequence[Control]) -> Control | None:
    return next((c for c in controls if c.get("type") == "ask"), None)


def check_value(control: Control, raw: object) -> object:
    """`raw` as a value of `control`, or ControlError: a number in its range on its step, one of
    a choice's options, a bool for a toggle, one short line for a text."""
    name, kind = control["name"], control["type"]
    if kind == "number":
        value = _number(raw, name)
        if not control["min"] <= value <= control["max"] or not _on_grid(
            value, control["min"], control["step"]
        ):
            raise ControlError(
                f"{name} must be from {control['min']} to {control['max']} in steps of"
                f" {control['step']}."
            )
        return (
            int(value) if isinstance(control["step"], int) and float(value).is_integer() else value
        )
    if kind == "choice":
        if raw not in control["options"]:
            raise ControlError(f"{name} must be one of {', '.join(control['options'])}.")
        return raw
    if kind == "toggle":
        if not isinstance(raw, bool):
            raise ControlError(f"{name} must be on or off.")
        return raw
    return _text_value(raw, name)


def effective_values(controls: Sequence[Control], stored: Mapping[str, Any]) -> dict[str, Any]:
    """Each input's current value: the owner's, while it still fits the declared control (a
    re-save may have narrowed a range), else the default."""
    out: dict[str, Any] = {}
    for name, control in inputs_of(controls).items():
        out[name] = control["default"]
        if name in stored:
            with contextlib.suppress(ControlError):
                out[name] = check_value(control, stored[name])
    return out


def checked_values(controls: Sequence[Control], raw: object) -> dict[str, Any]:
    """The owner's values as sent, every one checked against its declared input."""
    if not isinstance(raw, dict):
        raise ControlError("values must be an object of input name to value.")
    declared = inputs_of(controls)
    out: dict[str, Any] = {}
    for name, value in raw.items():
        if name not in declared:
            raise ControlError(f"this widget has no input named {name!r}.")
        out[name] = check_value(declared[name], value)
    return out


def check_slots(url: str, controls: Sequence[Control]) -> list[str]:
    """The `{name}` slots in a source URL, or ControlError: a slot sits in the path or the
    query only, never the host, and names a declared number or choice."""
    slots = SLOT_RE.findall(url)
    bare = SLOT_RE.sub("", url)
    if "{" in bare or "}" in bare:
        raise ControlError("has a stray { or }; a slot is {name}.")
    if not slots:
        return []
    if "{" in urlsplit(url).netloc:
        raise ControlError("puts a slot in the host; a slot fills the path or query only.")
    parts = urlsplit(url)
    if any(NOW_SLOT in SLOT_RE.findall(piece) for piece in (parts.path, parts.fragment)):
        raise ControlError(f"puts {{{NOW_SLOT}}} outside the query; it only busts a cache.")
    declared = inputs_of(controls)
    for slot in slots:
        if slot == NOW_SLOT:
            continue
        control = declared.get(slot)
        if control is None:
            raise ControlError(f"fills {{{slot}}}, which is no input of this widget.")
        if control["type"] not in SLOT_KINDS:
            raise ControlError(
                f"fills {{{slot}}} from a {control['type']} input; only a number or a choice"
                " fills an address."
            )
        # Percent-encoding leaves dots alone, and a `..` piece walks the path up.
        if control["type"] == "choice" and any(o in (".", "..") for o in control["options"]):
            raise ControlError(f"fills {{{slot}}} from a choice with a . or .. option.")
    return slots


def _text(value: object) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def fill_url(url: str, values: Mapping[str, Any], now: datetime) -> str:
    """The address with each slot filled from checked values, every one percent-encoded so a
    choice can only ever be one path or query piece, and {now} with the run's Unix seconds."""
    filled = {**values, NOW_SLOT: int(now.timestamp())}
    return SLOT_RE.sub(lambda m: quote(_text(filled[m.group(1)]), safe=""), url)


def fill_message(message: str, values: Mapping[str, Any]) -> str:
    def one(m: re.Match[str]) -> str:
        value = values.get(m.group(1))
        if isinstance(value, bool):
            return "on" if value else "off"
        return _text(value) if value is not None else m.group(0)

    return SLOT_RE.sub(one, message)


def slot_view(url: str, controls: Sequence[Control]) -> list[dict[str, Any]]:
    """Each slot of an address with what may fill it, for the approval card."""
    declared = inputs_of(controls)
    out: list[dict[str, Any]] = []
    for slot in dict.fromkeys(SLOT_RE.findall(url)):
        control = declared.get(slot)
        if control is None:
            continue
        if control["type"] == "number":
            out.append(
                {
                    "name": slot,
                    "kind": "number",
                    "min": control["min"],
                    "max": control["max"],
                    "step": control["step"],
                    "unit": control["unit"],
                }
            )
        else:
            out.append({"name": slot, "kind": "choice", "options": control["options"]})
    return out
