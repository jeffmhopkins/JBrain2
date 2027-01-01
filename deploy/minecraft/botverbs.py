"""The wrapper's side of the bot's verbs (docs/plans/MINECRAFT_BOT_PLAN.md §B1a, §B1b,
§2).

Two jobs, both security paths:

- **What goes in.** Every verb and argument the backend (and so, from B2, a model) asks
  for is checked here before anything reaches the console: ids against a pattern,
  coordinates inside the world, counts at most 64, a `say` line cleaned and never a
  command. The scriptevent is built with json.dumps, and its id is made here, at random,
  never taken from the caller.
- **What comes back.** A bot result line is believed only for an id this store issued
  and is still waiting on, and only once its fields pass a schema check. Results live
  here, bounded and time-limited, never in the event ring shared with deaths and Dave's
  questions.

Stdlib only, as the rest of the wrapper.
"""

from __future__ import annotations

import collections
import json
import math
import re
import secrets
import threading
import time
from collections.abc import Callable
from typing import Any

VERBS = (
    "spawn",
    "despawn",
    "observe",
    "go_to",
    "collect",
    "craft",
    "place",
    "say",
    "stop",
    "respawn",
    "eat",
    "smelt",
    "attack",
    "follow",
    "strip_mine",
    "look",
    "sleep",
    "deposit",
    "withdraw",
    "shear",
    "mine_to",
    "leave_mine",
    "hole_up",
    "recover",
    "home_wall",
    # Not a verb of the body's: the routine's next step, from the pack (routine.js).
    "plan",
)
STATUSES = ("running", "done", "failed", "refused")
FINAL = ("done", "failed", "refused")
# Every counted verb takes up to a stack. A smelt of 64 fits too: the pack gives it 10 s
# an item and 30 s over, at most 11 minutes (bot_rules.js smeltTicks).
COUNT_MAX = 64
COORD_MAX = 30_000_000
Y_MIN = -64
Y_MAX = 320
SAY_MAX = 200
# One line on the console: BDS's own scriptevent message limit is near 2,048.
LINE_MAX = 1800
PROTECT_MAX = 512
# A deposit names at most this many ids (the pack's DEPOSIT_ITEMS_MAX).
DEPOSIT_ITEMS_MAX = 16
# How many kinds a deposit's answer may tally: a whole inventory's worth.
TALLY_MAX = 36
PROTECT_CHUNK = 64
WAIT_MAX_S = 20.0
# A strip mine's caps (bot_rules.js stripArgs): every dug block stays inside the window
# the protected points cover around the spot they were sent for.
STRIP_DIRS = ("north", "south", "east", "west")
STRIP_DOWN_MAX = 48
STRIP_LENGTH_MAX = 32
BRANCH_LEN_MAX = 4
ORES_MAX = 32
# A look's box (bot_rules.js lookArgs) and its view parts (§B3).
LOOK_RANGE = {
    "ahead": (4, 48),
    "behind": (0, 8),
    "side": (2, 16),
    "up": (2, 12),
    "down": (2, 12),
}
LOOK_BLOCKS_MAX = 25_600
VIEW_PART_MAX = 1700
VIEW_PARTS_MAX = 32
VIEW_ENTITIES_MAX = 32
VIEWS_KEPT = 4
# The palette characters, as the pack's PAL: printable ASCII but base36 digits and the
# two JSON escapes.
PAL = "".join(chr(c) for c in range(32, 127) if not re.match(r'[0-9a-z"\\]', chr(c)))
# The results kept: a few minutes of verbs, enough for a goal's polling to catch up.
KEEP = 64
TTL_S = 600.0
# The ids of bodies the pack reported, for T1 to skip (one now, a few after reloads).
BODIES_KEPT = 8
OBS_MAX = 4000

_ID = re.compile(r"^(minecraft:)?[a-z0-9_]{1,64}$")
_VERB_ID = re.compile(r"^v[0-9a-f]{16}$")
_ENTITY = re.compile(r"^-?\d{1,20}$")
_WORD = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
# A gamertag as Xbox allows it, and the box's own text cap on a place name.
_GAMERTAG = re.compile(r"^[A-Za-z0-9 _]{1,32}$")
_PLACE_NAME_MAX = 40
_CONTROL = re.compile(r"[\x00-\x1f\x7f\u0085\u2028\u2029]")
_DIMS = {"overworld": 0, "nether": 1, "the_end": 2}
# The hostile mobs `attack` may name: the same list as bot_rules.js's ATTACKABLE, which
# the pack checks again (and with it the creeper's sword and the target's name tag).
ATTACKABLE = frozenset(
    {
        "zombie",
        "zombie_villager",
        "zombie_villager_v2",
        "husk",
        "drowned",
        "skeleton",
        "stray",
        "spider",
        "cave_spider",
        "creeper",
        "slime",
        "magma_cube",
        "witch",
        "phantom",
        "pillager",
        "vindicator",
        "silverfish",
        "endermite",
        "hoglin",
        "zoglin",
        "blaze",
        "ghast",
        "wither_skeleton",
        "piglin_brute",
    }
)
REFLEXES = ("eat", "flee", "defend", "retreat", "strike")


def _num(v: Any, what: str) -> float:
    if isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v):
        raise ValueError(f"{what} isn't a number")
    return v


def point(raw: Any, what: str, need_y: bool = True) -> dict[str, float]:
    """x, z and (if given, or `need_y`) y, inside the world border and build height."""
    if not isinstance(raw, dict):
        raise ValueError(f"{what} needs x and z")
    out = {"x": _num(raw.get("x"), f"{what}.x"), "z": _num(raw.get("z"), f"{what}.z")}
    if raw.get("y") is not None or need_y:
        out["y"] = _num(raw.get("y"), f"{what}.y")
    if abs(out["x"]) > COORD_MAX or abs(out["z"]) > COORD_MAX:
        raise ValueError(f"{what} is past the world border")
    if "y" in out and not Y_MIN <= out["y"] <= Y_MAX:
        raise ValueError(f"{what} is outside the build height")
    return out


def _item(raw: Any, what: str) -> str:
    if not isinstance(raw, str) or not _ID.fullmatch(raw.strip().lower()):
        raise ValueError(f"`{raw}` isn't a {what} id")
    return raw.strip().lower().removeprefix("minecraft:")


def _count(raw: Any) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or not 1 <= raw <= COUNT_MAX:
        raise ValueError(f"count is a whole number from 1 to {COUNT_MAX}")
    return raw


def say_text(raw: Any) -> str:
    """One plain line, no § codes, never a command (the pack checks again)."""
    if not isinstance(raw, str):
        raise ValueError("text is a string")
    text = _CONTROL.sub(" ", raw)
    text = re.sub(r"§.?", "", text).strip()[:SAY_MAX].strip()
    if not text:
        raise ValueError("nothing to say")
    if text.startswith("/"):
        raise ValueError("the bot never sends a command")
    return text


_ARGS: dict[str, frozenset[str]] = {
    "spawn": frozenset({"at"}),
    "go_to": frozenset({"x", "y", "z", "player", "place"}),
    "collect": frozenset({"block", "count"}),
    "craft": frozenset({"item", "count"}),
    "place": frozenset({"block", "at"}),
    "say": frozenset({"text"}),
    "smelt": frozenset({"item", "count"}),
    "attack": frozenset({"mob"}),
    "follow": frozenset({"player"}),
    "strip_mine": frozenset({"dir", "down", "length", "branch_every", "branch_len"}),
    "look": frozenset(LOOK_RANGE),
    "deposit": frozenset({"items"}),
    "withdraw": frozenset({"item", "count"}),
    "mine_to": frozenset({"x", "y", "z"}),
    "plan": frozenset({"winding_down", "fresh", "blip", "refused"}),
    "home_wall": frozenset({"gate"}),
}


# ---- trial verbs: a pushed pack's new verbs, tried with no update (owner, 2026-12-30) ----
# A debug push may declare the verbs its scripts add, each arg and answer field held to one
# of a few plain shapes. They last until the pushed scripts do (a reset, a world load or a
# start puts the shipped pack and this registry back), and never stand in for a shipped
# verb or field. One sidecar process, one loaded world: a module-level registry.
TRIAL_NAME = re.compile(r"^[a-z][a-z_]{0,23}$")
TRIAL_MAX = 8
_TRIAL_KINDS: dict[str, Callable[[Any], Any]] = {
    "int": lambda v: _trial_int(v),
    "number": lambda v: _coord(v),
    "word": lambda v: _word(v),
    "flag": lambda v: _flag(v),
    "point": lambda v: _pt(v),
}


def _trial_int(v: Any) -> int | None:
    ok = isinstance(v, int) and not isinstance(v, bool) and abs(v) <= COORD_MAX
    return v if ok else None


# Replaced whole, never changed in place: the console reader walks it on its own thread.
_trial: dict[str, dict[str, dict[str, str]]] = {}


def check_trial(spec: Any) -> dict[str, dict[str, dict[str, str]]]:
    """A push's `verbs`, checked: {verb: {"args": {name: kind}, "fields": {name: kind}}},
    at most TRIAL_MAX of each, kinds from _TRIAL_KINDS, names that no shipped verb, op or
    answer field already has."""
    if not isinstance(spec, dict) or len(spec) > TRIAL_MAX:
        raise ValueError(f"verbs is a map of at most {TRIAL_MAX} new verbs")
    out: dict[str, dict[str, dict[str, str]]] = {}
    for verb, shape in spec.items():
        reserved = verb in VERBS or verb in ("despawn", "observe", "stop", "protect", "look")
        if not isinstance(verb, str) or not TRIAL_NAME.fullmatch(verb) or reserved:
            raise ValueError(f"{verb!r} isn't a name a new verb may take")
        if not isinstance(shape, dict) or set(shape) - {"args", "fields"}:
            raise ValueError(f"{verb} is {{args, fields}}")
        got: dict[str, dict[str, str]] = {}
        for part in ("args", "fields"):
            names = shape.get(part) or {}
            if not isinstance(names, dict) or len(names) > TRIAL_MAX:
                raise ValueError(f"{verb}.{part} is a map of at most {TRIAL_MAX}")
            for name, kind in names.items():
                # The message's own keys and every shipped answer field are the wrapper's.
                taken = name in _TRIAL_TAKEN or (part == "fields" and name in _FIELDS)
                if not isinstance(name, str) or not TRIAL_NAME.fullmatch(name) or taken:
                    raise ValueError(f"{verb}.{part}: {name!r} isn't a name it may take")
                if not isinstance(kind, str) or kind not in _TRIAL_KINDS:
                    raise ValueError(f"{verb}.{name} is one of {', '.join(_TRIAL_KINDS)}")
            got[part] = dict(names)
        out[verb] = got
    return out


_TRIAL_TAKEN = frozenset({"op", "id", "ev", "status", "issued_at"})


def set_trial(spec: dict[str, dict[str, dict[str, str]]] | None) -> None:
    global _trial
    _trial = dict(spec or {})


def trial_verbs() -> list[str]:
    return sorted(_trial)


def _check_trial_verb(shape: dict[str, str], verb: str, args: dict[str, Any]) -> dict[str, Any]:
    extra = set(args) - set(shape)
    if extra:
        raise ValueError(f"{verb} takes no {', '.join(sorted(extra))}")
    out: dict[str, Any] = {}
    for name, kind in shape.items():
        if name not in args:
            continue
        got = _TRIAL_KINDS[kind](args[name])
        if got is None:
            raise ValueError(f"{verb}.{name} isn't a {kind}")
        out[name] = got
    return out


def check_verb(verb: Any, args: Any) -> dict[str, Any]:
    """The pack message's fields for a verb, or ValueError naming what's wrong. A
    `go_to {player}` and a `follow {player}` come back as {"player": name}, for the
    caller to look up in the server's own online list."""
    trial = _trial
    if isinstance(verb, str) and verb in trial:
        if not isinstance(args, dict):
            raise ValueError("args is an object")
        return _check_trial_verb(trial[verb]["args"], verb, args)
    if verb not in VERBS:
        raise ValueError(f"unknown verb: {verb}")
    if not isinstance(args, dict):
        raise ValueError("args is an object")
    extra = set(args) - _ARGS.get(verb, frozenset())
    if extra:
        raise ValueError(f"{verb} takes no {', '.join(sorted(extra))}")
    if verb == "spawn":
        return {"at": point(args["at"], "at")} if args.get("at") is not None else {}
    if verb == "go_to":
        return _go_to(args)
    if verb == "collect":
        return {
            "block": _item(args.get("block"), "block"),
            "count": _count(args.get("count")),
        }
    if verb == "craft":
        return {
            "item": _item(args.get("item"), "item"),
            "count": _count(args.get("count")),
        }
    if verb == "home_wall":
        if "gate" not in args:
            return {}
        if args["gate"] not in ("open", "close"):
            raise ValueError("gate is open or close")
        return {"gate": args["gate"]}
    if verb == "place":
        at = args.get("at", "ahead")
        return {
            "block": _item(args.get("block"), "block"),
            "at": "ahead" if at == "ahead" else point(at, "at"),
        }
    if verb == "say":
        return {"text": say_text(args.get("text"))}
    if verb == "smelt":
        return {
            "item": _item(args.get("item"), "item"),
            "count": _count(args.get("count")),
        }
    if verb == "attack":
        mob = _item(args.get("mob"), "mob")
        if mob not in ATTACKABLE:
            raise ValueError(f"{mob} isn't a hostile mob on the bot's list")
        return {"mob": mob}
    if verb == "follow":
        return {"player": _gamertag(args.get("player"))}
    if verb == "strip_mine":
        return _strip_mine(args)
    if verb == "look":
        return _look(args)
    if verb == "deposit":
        items = args.get("items")
        if items == "all_but_kit":
            return {"items": items}
        if not isinstance(items, list) or not 1 <= len(items) <= DEPOSIT_ITEMS_MAX:
            raise ValueError(
                f'items is "all_but_kit" or a list of 1 to {DEPOSIT_ITEMS_MAX} item ids'
            )
        return {"items": [_item(i, "item") for i in items]}
    if verb == "withdraw":
        return {
            "item": _item(args.get("item"), "item"),
            "count": _count(args.get("count")),
        }
    if verb == "plan":
        out: dict[str, Any] = {
            k: args[k]
            for k in ("winding_down", "fresh", "refused")
            if isinstance(args.get(k), bool)
        }
        if isinstance(args.get("blip"), str):
            out["blip"] = re.sub(r"§.?", "", _CONTROL.sub(" ", args["blip"]))[:160]
        return out
    if verb == "mine_to":
        # A block: whole coordinates, as the pack's observations and ores name them.
        to = point(args, "to")
        return {"to": {k: math.floor(v) for k, v in to.items()}}
    return {}


def _look(args: dict[str, Any]) -> dict[str, Any]:
    out = {k: _whole(args.get(k, d), k, lo, hi) for k, (lo, hi), d in _look_rows()}
    size = (out["ahead"] + out["behind"] + 1) * (out["up"] + out["down"] + 1)
    if size * (2 * out["side"] + 1) > LOOK_BLOCKS_MAX:
        raise ValueError(f"a look is at most {LOOK_BLOCKS_MAX} blocks")
    return out


_LOOK_DEFAULT = {"ahead": 32, "behind": 8, "side": 12, "up": 10, "down": 6}


def _look_rows() -> list[tuple[str, tuple[int, int], int]]:
    return [(k, r, _LOOK_DEFAULT[k]) for k, r in LOOK_RANGE.items()]


def _whole(v: Any, what: str, lo: int, hi: int) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise ValueError(f"{what} is a whole number from {lo} to {hi}")
    return v


def _strip_mine(args: dict[str, Any]) -> dict[str, Any]:
    if args.get("dir") not in STRIP_DIRS:
        raise ValueError("dir is north, south, east or west")
    every = _whole(args.get("branch_every", 0), "branch_every", 0, STRIP_LENGTH_MAX)
    if every == 1:
        raise ValueError("branch_every is 0 (no branches) or at least 2")
    return {
        "dir": args["dir"],
        "down": _whole(args.get("down"), "down", 0, STRIP_DOWN_MAX),
        "length": _whole(args.get("length"), "length", 1, STRIP_LENGTH_MAX),
        "branch_every": every,
        "branch_len": _whole(args.get("branch_len", 0), "branch_len", 0, BRANCH_LEN_MAX),
    }


def _gamertag(name: Any) -> str:
    if not isinstance(name, str) or not _GAMERTAG.fullmatch(name):
        raise ValueError("player is a gamertag")
    return name


def _go_to(args: dict[str, Any]) -> dict[str, Any]:
    given = [k for k in ("player", "place") if k in args]
    coords = any(k in args for k in ("x", "y", "z"))
    if len(given) + int(coords) != 1:
        raise ValueError("go_to takes x and z (and y), or a player, or a place")
    if coords:
        return {"to": point(args, "the target", need_y=False)}
    if "player" in args:
        return {"player": _gamertag(args["player"])}
    place = args["place"]
    # The backend looked the name up in the saved places; here it is only coordinates.
    if not isinstance(place, dict):
        raise ValueError("place is a saved place the backend looked up")
    if place.get("dim", "overworld") != "overworld":
        raise ValueError("the bot plays in the overworld; that place isn't there")
    name = place.get("name")
    if not isinstance(name, str) or len(name) > _PLACE_NAME_MAX:
        raise ValueError("place.name is the saved place's name")
    return {"to": point(place, "the place", need_y=False)}


def scriptevent(op: str, vid: str, fields: dict[str, Any]) -> str:
    """The one console line for a pack message, escaped by json.dumps."""
    # No field, a pushed verb's arg included, stands in for the op or the wrapper's id.
    if "op" in fields or "id" in fields:
        raise ValueError("a verb's fields can't name its op or id")
    line = "scriptevent jb:bot " + json.dumps(
        {"op": op, "id": vid, **fields}, separators=(",", ":")
    )
    if len(line) > LINE_MAX:
        raise ValueError("that message is too long for one console line")
    return line


def protect_points(raw: Any) -> list[list[float | int | None]]:
    """Protected points as the pack takes them: [x, y, z, dim]. A place saved without a
    height keeps y None, and the pack protects its whole column."""
    if not isinstance(raw, list) or len(raw) > PROTECT_MAX:
        raise ValueError(f"points is a list of at most {PROTECT_MAX}")
    out: list[list[float | int | None]] = []
    for p in raw:
        if not isinstance(p, dict) or p.get("dim") not in _DIMS:
            raise ValueError("each point has a dim: overworld, nether or the_end")
        xyz = point(p, "a point", need_y=False)
        y = round(xyz["y"]) if "y" in xyz else None
        out.append([round(xyz["x"]), y, round(xyz["z"]), _DIMS[p["dim"]]])
    return out


def protect_center(raw: Any) -> list[float | int]:
    """The spot a protected set was sent for, as the pack takes it: [x, z, dim]. The pack
    touches nothing outside the window around it that the backend's points cover."""
    if not isinstance(raw, dict) or raw.get("dim") not in _DIMS:
        raise ValueError("center has a dim: overworld, nether or the_end")
    xz = point(raw, "center", need_y=False)
    return [round(xz["x"]), round(xz["z"]), _DIMS[raw["dim"]]]


def protect_chunks(
    points: list[list[float | int | None]], center: list[float | int]
) -> list[dict[str, Any]]:
    """The pack messages that replace its protected points: the first replaces (and
    names the center), the rest add, and only the last says done, so a cut-off send
    never counts as loaded."""
    parts = [
        points[i : i + PROTECT_CHUNK] for i in range(0, len(points), PROTECT_CHUNK)
    ] or [[]]
    chunks: list[dict[str, Any]] = [
        {
            "mode": "replace" if i == 0 else "add",
            "points": part,
            "done": i == len(parts) - 1,
        }
        for i, part in enumerate(parts)
    ]
    chunks[0]["center"] = center
    return chunks


# ---- results ------------------------------------------------------------------------


def _str(n: int) -> Callable[[Any], str | None]:
    def check(v: Any) -> str | None:
        return _CONTROL.sub(" ", v)[:n] if isinstance(v, str) else None

    return check


def _pt(v: Any) -> dict[str, float] | None:
    try:
        return point(v, "at")
    except ValueError:
        return None


def _entity(v: Any) -> str | None:
    return v if isinstance(v, str) and _ENTITY.fullmatch(v) else None


def _int(v: Any) -> int | None:
    ok = isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 1_000_000
    return v if ok else None


def _number(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v):
        return None
    return v


def _flag(v: Any) -> bool | None:
    return v if isinstance(v, bool) else None


def _word(v: Any) -> str | None:
    return v if isinstance(v, str) and _WORD.fullmatch(v) else None


def _id(v: Any) -> str | None:
    return (
        v.removeprefix("minecraft:")
        if isinstance(v, str) and _ID.fullmatch(v)
        else None
    )


def _picked(v: Any) -> dict[str, int] | None:
    if not isinstance(v, dict) or len(v) > 8:
        return None
    out = {k: n for k, n in v.items() if _id(k) and _int(n) is not None}
    return out


def _tally(v: Any) -> dict[str, int] | None:
    if not isinstance(v, dict) or len(v) > TALLY_MAX:
        return None
    return {k: n for k, n in v.items() if _id(k) and _int(n) is not None}


def _missing(v: Any) -> list[dict[str, Any]] | None:
    if not isinstance(v, list):
        return None
    out = []
    for m in v[:4]:
        if isinstance(m, dict) and _id(m.get("need")) and _int(m.get("n")) is not None:
            out.append(
                {"need": m["need"], "n": m["n"], "have": _int(m.get("have")) or 0}
            )
    return out


def _ores(v: Any) -> list[dict[str, Any]] | None:
    if not isinstance(v, list):
        return None
    out = []
    for o in v[:ORES_MAX]:
        if isinstance(o, dict) and _id(o.get("block")) and (at := _pt(o.get("at"))):
            out.append({"block": _id(o["block"]), "at": at})
    return out


def _obs(v: Any) -> dict[str, Any] | None:
    # Player-written text in it is marked {"untrusted": …} by the pack; the backend
    # fences it. Here only its shape and size are held to.
    if not isinstance(v, dict) or len(json.dumps(v)) > OBS_MAX:
        return None
    return v


_FIELDS: dict[str, Callable[[Any], Any]] = {
    "why": _str(240),
    "outcome": _str(160),
    "verb": lambda v: v if v in VERBS else None,
    "at": _pt,
    "died_at": _pt,
    "entity": _entity,
    "removed": _entity,
    "obs": _obs,
    "full_path": _flag,
    "loaded": _flag,
    "dead": _flag,
    "broken": _int,
    "count": _int,
    "made": _int,
    "crafts": _int,
    "restored": _int,
    "protected": _int,
    "hunger": _number,
    "picked": _picked,
    "block": _id,
    "item": _id,
    "ate": _id,
    "placed": _id,
    "armed": _id,
    "under": _id,
    "tried": _int,
    "output": _id,
    "fuel": _id,
    "mob": _id,
    "hits": _int,
    "said": _str(SAY_MAX),
    "stopped": _word,
    "running": _word,
    "reflex": lambda v: v if v in REFLEXES else None,
    "missing": _missing,
    "moved": _tally,
    "left": _tally,
    # A deposit into a full chest: the rubble it threw away for room.
    "thrown": _tally,
    "skipped": _flag,
    "ores": _ores,
    "reached": _flag,
    # A placed bed set the bot's respawn point beside it.
    "spawn": _flag,
    # A mine cut short kept its stair out, for a leave_mine.
    "way_out": _flag,
    # A hole_up's answer: whether the bot is still down its hole.
    "hole": _flag,
    # A respawn's count of its own drops it saw where it died; a recover's tally of them.
    "drops": _int,
    "recovered": _int,
    "lying": _int,
    # A home_wall's: the wall stands, the blocks it takes and has, and the gate it worked.
    "walled": _flag,
    "need": _int,
    "have": _int,
    "blocks": _int,
    "of": _int,
    "gate": lambda v: v if v in ("open", "close") else None,
    # A refusal the ground or the home's own blocks make, which a later try won't change.
    "lasting": _flag,
    # A plan's answer: the routine's next step, and its progress.
    "step": lambda v: _step(v),
    "tally": _tally,
}

# The routine's steps: a verb of the body's, or a wait or a stop with why.
_STEP_VERBS = frozenset(VERBS) - {"plan", "observe", "despawn"} | {"wait", "stop"}
_STEP_ARGS_MAX = 400


def _step(v: Any) -> dict[str, Any] | None:
    """A plan's step, held to its shape: the backend sends it on as a verb, which the
    verb's own check holds to its args again."""
    if not isinstance(v, dict) or v.get("verb") not in _STEP_VERBS:
        return None
    args = v.get("args", {})
    if not isinstance(args, dict) or len(json.dumps(args)) > _STEP_ARGS_MAX:
        return None
    why = v.get("why") or ""
    return {"verb": v["verb"], "args": args, "why": _CONTROL.sub(" ", str(why))[:240]}


def result_fields(data: Any) -> dict[str, Any] | None:
    """A bot line's fields once checked, or None for a line that isn't one. Fields it
    doesn't know, or of the wrong type, are dropped rather than passed on."""
    if not isinstance(data, dict) or data.get("ev") != "bot":
        return None
    if data.get("status") not in STATUSES:
        return None
    out: dict[str, Any] = {"status": data["status"]}
    for key, check in _FIELDS.items():
        if key in data:
            got = check(data[key])
            if got is not None:
                out[key] = got
    # A trial verb's own fields, from whichever verb declared them: the line names no verb.
    for shape in list(_trial.values()):
        for key, kind in shape["fields"].items():
            if key in data and key not in out:
                got = _TRIAL_KINDS[kind](data[key])
                if got is not None:
                    out[key] = got
    return out


# ---- views (§B3) ---------------------------------------------------------------------

_RUN = re.compile(r"(.)([0-9a-z]*)", re.S)
# A view's block and entity ids keep any namespace but the game's own: the box's own
# blocks (`jbrain:replicator`) are in the world too.
_NS_ID = re.compile(r"^(?:[a-z0-9_]{1,32}:)?[a-z0-9_]{1,64}$")


def _view_id(v: Any) -> str | None:
    if not isinstance(v, str) or not _NS_ID.fullmatch(v):
        return None
    return v.removeprefix("minecraft:")


def _coord(v: Any, lo: float = -COORD_MAX, hi: float = COORD_MAX) -> float | None:
    n = _number(v)
    return n if n is not None and lo <= n <= hi else None


def check_view(data: Any) -> dict[str, Any] | None:
    """A whole view as the pack sent it, every field held to its shape, or None. The
    runs must decode to exactly the box, in palette characters the palette has."""
    if not isinstance(data, dict):
        return None
    o, size, pal, runs = data.get("o"), data.get("s"), data.get("p"), data.get("r")
    if not isinstance(o, list) or not isinstance(size, list):
        return None
    if not len(o) == len(size) == 3:
        return None
    if not all(isinstance(v, int) and not isinstance(v, bool) for v in o + size):
        return None
    if not all(abs(v) <= COORD_MAX for v in o) or not Y_MIN - 16 <= o[1] <= Y_MAX:
        return None
    if not all(1 <= v <= 97 for v in size) or math.prod(size) > LOOK_BLOCKS_MAX:
        return None
    if not isinstance(pal, list) or not 1 <= len(pal) <= len(PAL):
        return None
    ids = [_view_id(p) for p in pal]
    if any(i is None for i in ids) or not isinstance(runs, str):
        return None
    total = 0
    for m in _RUN.finditer(runs):
        idx = PAL.find(m.group(1))
        if idx < 0 or idx >= len(ids):
            return None
        total += int(m.group(2), 36) if m.group(2) else 1
        if total > LOOK_BLOCKS_MAX:
            return None
    if total != math.prod(size):
        return None
    bot = data.get("bot")
    if not isinstance(bot, dict):
        return None
    pos = [_coord(bot.get(k)) for k in ("x", "y", "z")]
    d = bot.get("d")
    if None in pos or not isinstance(d, list) or len(d) != 3:
        return None
    look = [_coord(v, -1.0001, 1.0001) for v in d]
    if None in look or not 0.9 <= math.hypot(*(v or 0.0 for v in look)) <= 1.1:
        return None
    ents = []
    raw_ents = data.get("ents")
    for e in raw_ents if isinstance(raw_ents, list) else []:
        if not isinstance(e, dict) or len(ents) >= VIEW_ENTITIES_MAX:
            continue
        kind = _view_id(e.get("k"))
        at = [_coord(e.get(k)) for k in ("x", "y", "z")]
        if kind and None not in at:
            ents.append({"k": kind, "x": at[0], "y": at[1], "z": at[2]})
    t = _int(data.get("t"))
    return {
        "o": o,
        "s": size,
        "p": ids,
        "r": runs,
        "bot": {"x": pos[0], "y": pos[1], "z": pos[2], "d": look},
        "ents": ents,
        "t": t if t is not None and t < 24_000 else 0,
    }


class BotResults:
    """The verbs this wrapper issued and what the pack said about each."""

    def __init__(
        self, clock: Callable[[], float] = time.monotonic, keep: int = KEEP
    ) -> None:
        self._clock = clock
        self._keep = keep
        self._cv = threading.Condition()
        self._entries: collections.OrderedDict[str, dict[str, Any]] = (
            collections.OrderedDict()
        )
        self.entity: str | None = None
        self._bodies: collections.deque[str] = collections.deque(maxlen=BODIES_KEPT)
        self.last_obs: dict[str, Any] | None = None
        # Views of `look`s, by verb id, newest last.
        self._views: collections.OrderedDict[str, dict[str, Any]] = (
            collections.OrderedDict()
        )

    def issue(self, verb: str) -> str:
        """A fresh random id for a verb about to be sent."""
        vid = "v" + secrets.token_hex(8)
        with self._cv:
            self._purge()
            self._entries[vid] = {
                "id": vid,
                "verb": verb,
                "status": "sent",
                "issued_at": time.time(),
                "_t": self._clock(),
            }
        return vid

    def forget(self, vid: str) -> None:
        """A verb that never reached the console waits on nothing."""
        with self._cv:
            self._entries.pop(vid, None)

    def _purge(self) -> None:
        now = self._clock()
        for vid in [v for v, e in self._entries.items() if now - e["_t"] > TTL_S]:
            del self._entries[vid]
        while len(self._entries) >= self._keep:
            self._entries.popitem(last=False)

    def offer(self, raw: str) -> bool:
        """A strictly-matched bot line from the console. True if it was taken."""
        try:
            data = json.loads(raw)
        except ValueError:
            return False
        fields = result_fields(data)
        vid = data.get("id") if isinstance(data, dict) else None
        if fields is None or not isinstance(vid, str):
            return False
        with self._cv:
            entry = self._entries.get(vid)
            if entry is None or entry["status"] in FINAL:
                # Not ours, or already answered: a second "done" can't rewrite it.
                return False
            entry.update({k: v for k, v in fields.items() if k != "verb"})
            entry["_t"] = self._clock()
            entry["updated_at"] = time.time()
            self._note(entry["verb"], fields)
            self._cv.notify_all()
        return True

    def offer_view(self, raw: str) -> bool:
        """A strictly-matched view part. Taken only for an outstanding `look` this
        wrapper issued, in order, within the part caps; the view counts once its last
        part has landed and the whole checks out."""
        try:
            data = json.loads(raw)
        except ValueError:
            return False
        if not isinstance(data, dict) or data.get("ev") != "view":
            return False
        vid, part, of, chunk = (data.get(k) for k in ("id", "part", "of", "data"))
        if not isinstance(vid, str) or not isinstance(chunk, str):
            return False
        if isinstance(part, bool) or isinstance(of, bool):
            return False
        if not (isinstance(part, int) and isinstance(of, int) and 0 <= part < of):
            return False
        if of > VIEW_PARTS_MAX or len(chunk) > VIEW_PART_MAX:
            return False
        with self._cv:
            entry = self._entries.get(vid)
            if entry is None or entry["verb"] != "look" or entry["status"] in FINAL:
                return False
            got = entry.setdefault("_parts", [])
            if part != len(got) or entry.setdefault("_of", of) != of:
                entry.pop("_parts", None)
                entry.pop("_of", None)
                return False
            got.append(chunk)
            if len(got) == of:
                entry.pop("_parts")
                # The console reader runs this: a malformed view is dropped, never raised.
                try:
                    view = check_view(json.loads("".join(got)))
                except (ValueError, TypeError, AttributeError):
                    view = None
                if view is not None:
                    self._views[vid] = view
                    while len(self._views) > VIEWS_KEPT:
                        self._views.popitem(last=False)
            self._cv.notify_all()
        return True

    def view(self, vid: str) -> dict[str, Any] | None:
        with self._cv:
            return self._views.get(vid)

    def _note(self, verb: str, fields: dict[str, Any]) -> None:
        if fields.get("entity") and fields["status"] == "done":
            self.entity = fields["entity"]
            if fields["entity"] not in self._bodies:
                self._bodies.append(fields["entity"])
        if verb == "despawn" and fields["status"] == "done":
            self.entity = None
        if verb == "despawn" and fields.get("why") == "no bot":
            self.entity = None
        if "obs" in fields:
            self.last_obs = fields["obs"]

    def lost(self, why: str) -> None:
        """The pack restarted (a script reload): its body and any verb it was running
        are gone, so a verb still open ends `failed` with `why`."""
        with self._cv:
            for e in self._entries.values():
                if e["status"] not in FINAL:
                    e.update(status="failed", why=why, updated_at=time.time())
            self.entity = None
            self.last_obs = None
            self._cv.notify_all()

    def get(self, vid: str) -> dict[str, Any] | None:
        with self._cv:
            e = self._entries.get(vid)
            return _public(e) if e else None

    def wait(self, vid: str, wait_s: float) -> dict[str, Any] | None:
        """The verb's latest answer once it is final or `wait_s` (20 s at most) ends."""
        deadline = time.monotonic() + max(0.0, min(wait_s, WAIT_MAX_S))
        with self._cv:
            while True:
                e = self._entries.get(vid)
                if e is None:
                    return None
                left = deadline - time.monotonic()
                if e["status"] in FINAL or left <= 0:
                    return _public(e)
                self._cv.wait(timeout=left)

    def running(self) -> dict[str, Any] | None:
        """The newest issued verb that is still going."""
        with self._cv:
            # A look runs beside the verb, a second or two: it never hides the verb.
            for e in reversed(self._entries.values()):
                if e["status"] == "running" and e["verb"] != "look":
                    return {"id": e["id"], "verb": e["verb"]}
        return None

    def bodies(self) -> frozenset[str]:
        with self._cv:
            return frozenset(self._bodies)


def is_verb_id(vid: str) -> bool:
    return bool(_VERB_ID.fullmatch(vid))


def _public(e: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in e.items() if not k.startswith("_")}
