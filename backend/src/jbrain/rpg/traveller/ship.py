"""A Traveller crew's ship and the worlds the table has seen (TRAVELLER_PLAN.md §6, T5's first
step): what the ship sheet and the world card show.

The ship's numbers come from the setting's `ship:` mapping, or, for any it leaves out, from the
rules pack's `spacecraft` entry its `class` names; nothing here is invented. In play the referee
moves its fuel, hull, account and whereabouts with the `ship` tool. A world is recorded only
once the table has seen it, with its UWP; the card decodes each digit from the pack's `uwp`
section, which holds the owner's own words for each code.
"""

from __future__ import annotations

import math
import random
import re
from collections.abc import Mapping
from typing import Any, Final

from jbrain.rpg.traveller import dice as d
from jbrain.rpg.traveller import space, trade
from jbrain.rpg.traveller.checks import RuleError
from jbrain.rpg.traveller.skills import fold

# The sheet's tiles, each a whole number, with the bound a typo can't pass.
STATS: Final = {
    "tons": 1_000_000,
    "jump": 9,
    "thrust": 9,
    "hull": 100_000,
    "fuel": 100_000,
    "cargo": 1_000_000,
    "payment": 100_000_000,
    "maintenance": 100_000_000,
    # What life support is billed on, and how many low passengers fit (`trade.py`).
    "staterooms": 1_000,
    "low_berths": 1_000,
    "armour": 100,
    # The power plant's Power points (p143), which a space fight spends.
    "power": 1_000_000,
}
ACCOUNT_MAX: Final = 10_000_000_000
NAME_MAX: Final = 80
WHERE_MAX: Final = 120
WORLDS_MAX: Final = 200
NOTE_MAX: Final = 300
# Months of skipped maintenance a sheet counts, the bound the jump check takes.
SKIPPED_MAX: Final = 60
BERTHING_MAX: Final = 1_000_000
# Poor Maintenance's Power Plant result cuts the plant's Power points by a quarter (p145).
POOR_POWER_CUT: Final = 25
# The locations whose criticals take Thrust, kept apart so a repair gives back only its own.
_THRUST_LOCATIONS: Final = ("m-drive", "power plant")
# Starport, size, atmosphere, hydrographics, population, government, law level, then tech level.
UWP_FIELDS: Final = (
    "starport",
    "size",
    "atmosphere",
    "hydrographics",
    "population",
    "government",
    "law",
    "tech",
)
_UWP: Final = re.compile(r"^[A-HX][0-9A-Z]{6}-[0-9A-Z]{1,2}$")


def _whole(value: Any, label: str, top: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= top:
        raise RuleError(f"The ship's {label} is a whole number 0 to {top:,}.")
    return value


def spec(
    raw: Mapping[str, Any],
    craft: Mapping[str, Any] | None = None,
    arms: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """The ship as a setting gives it: its name, class and each stat the setting or the pack's
    spacecraft entry names. A stat neither names is left out, and the sheet leaves its tile out.
    `arms` is the pack's weapons section, which gives the damage and range of the weapons a
    spacecraft entry names in words."""
    name = " ".join(str(raw.get("name") or "").split())[:NAME_MAX]
    if not name:
        raise RuleError("The ship needs a name.")
    out: dict[str, Any] = {"name": name}
    if raw.get("class"):
        out["class"] = " ".join(str(raw["class"]).split())[:NAME_MAX]
    if craft and craft.get("name"):
        out["class_name"] = " ".join(str(craft["name"]).split())[:NAME_MAX]
    for key, top in STATS.items():
        if raw.get(key) is not None:
            out[key] = _whole(raw[key], key, top)
        elif craft and _craft_value(craft, key) is not None:
            try:
                out[key] = _whole(_craft_value(craft, key), key, top)
            except RuleError:
                # Armor and Power are new to the sheet, so a pack written before them may hold
                # them in words ("4 (crystaliron)"): that tile is left out rather than lose the
                # whole entry.
                if key not in ("armour", "power"):
                    raise
    if raw.get("account") is not None:
        out["account"] = _whole(raw["account"], "account", ACCOUNT_MAX)
    _combat(out, raw, craft or {}, arms)
    return out


def _craft_value(craft: Mapping[str, Any], key: str) -> Any:
    # A spacecraft entry gives its armor in words ("Crystaliron, Armor 2") beside the number.
    if key == "armour" and not isinstance(craft.get("armour"), int):
        return craft.get("armour_value")
    return craft.get(key)


def _combat(
    out: dict[str, Any],
    raw: Mapping[str, Any],
    craft: Mapping[str, Any],
    arms: Mapping[str, Mapping[str, Any]] | None = None,
) -> None:
    """What a space fight reads (traveller/space.py): the sensor suite's grade and the weapons.
    The setting's are checked strictly; a pack's spacecraft entry is the owner's own extraction,
    in whatever shape his book gave, so one that doesn't read is passed over, not refused."""
    for key, read in (("sensors", _grade), ("weapons", space.weapons)):
        if raw.get(key) is not None:
            out[key] = read(raw[key])
        elif craft.get(key) is not None:
            try:
                out[key] = (
                    space.pack_weapons(craft[key], arms) if key == "weapons" else read(craft[key])
                )
            except RuleError:
                continue


def _grade(value: Any) -> str:
    if not str(value).strip():
        raise RuleError("sensors is a grade: basic, civilian, military, improved or advanced.")
    space.sensors_dm(str(value))
    return space.grade_name(str(value))


def new_ship(base: Mapping[str, Any]) -> dict[str, Any]:
    """The ship as a campaign starts it: tanks full, hull whole, the account as the setting
    opens it, docked nowhere yet."""
    ship = dict(base)
    if "fuel" in ship:
        ship["fuel_now"] = ship["fuel"]
    if "hull" in ship:
        ship["hull_now"] = ship["hull"]
    ship.setdefault("account", 0)
    ship.setdefault("where", "")
    return ship


def clean(raw: Any) -> dict[str, Any] | None:
    """A ship as a game hands it back, kept to the keys this module writes and their bounds,
    so a bad state never reaches the campaign. None for one with no name."""
    if not isinstance(raw, Mapping) or not str(raw.get("name") or "").strip():
        return None
    out: dict[str, Any] = {"name": str(raw["name"])[:NAME_MAX]}
    for key in ("class", "class_name"):
        if raw.get(key):
            out[key] = str(raw[key])[:NAME_MAX]
    for key, top in STATS.items():
        if isinstance(raw.get(key), int) and not isinstance(raw.get(key), bool):
            out[key] = max(0, min(top, raw[key]))
    for key, of in (("fuel_now", "fuel"), ("hull_now", "hull")):
        if of in out and isinstance(raw.get(key), int) and not isinstance(raw.get(key), bool):
            out[key] = max(0, min(out[of], raw[key]))
    # The unrefined share of the tanks (DM-2 on a jump) and the months of maintenance skipped
    # (the Poor Maintenance roll and DM-1 a month on a jump) travel with the ship.
    unrefined = _bounded(raw.get("fuel_unrefined"), int(out.get("fuel_now", out.get("fuel", 0))))
    if unrefined:
        out["fuel_unrefined"] = unrefined
    skipped = _bounded(raw.get("maintenance_skipped"), SKIPPED_MAX)
    if skipped:
        out["maintenance_skipped"] = skipped
    account = raw.get("account")
    out["account"] = (
        max(-ACCOUNT_MAX, min(ACCOUNT_MAX, account))
        if isinstance(account, int) and not isinstance(account, bool)
        else 0
    )
    out["where"] = str(raw.get("where") or "")[:WHERE_MAX]
    trade.clean_business(raw, out)
    crits = {
        loc: space.held(raw.get("crits") or {}, loc)
        for loc in space.EFFECTS
        if isinstance(raw.get("crits"), Mapping)
    }
    if any(crits.values()):
        out["crits"] = {k: v for k, v in crits.items() if v}
    for key in ("sensors", "weapons"):
        # A bad one is dropped rather than refuse the ship: the next game reads the setting's
        # afresh.
        _combat(out, {}, {key: raw[key]} if key in raw else {})
    damage = _damage(raw.get("damage"), out)
    if damage:
        out["damage"] = damage
    return out


def _bounded(v: Any, top: int) -> int:
    return max(0, min(top, v)) if isinstance(v, int) and not isinstance(v, bool) else 0


def unrefined(ship: Mapping[str, Any]) -> int:
    """Tons of unrefined fuel in the tanks."""
    return _bounded(ship.get("fuel_unrefined"), int(ship.get("fuel_now", ship.get("fuel", 0))))


def refuel(ship: dict[str, Any], tons: int | None, kind: str) -> int:
    """Put fuel in the tanks, up to full (all the room left when `tons` is None); unrefined
    fuel is counted, so the jump check finds it. Returns the tons that went in."""
    if "fuel" not in ship:
        raise RuleError("This ship's sheet has no fuel; the setting doesn't give one.")
    now = int(ship.get("fuel_now", ship["fuel"]))
    space = int(ship["fuel"]) - now
    if tons is not None and (isinstance(tons, bool) or not isinstance(tons, int) or tons < 1):
        raise RuleError("tons is a whole number of tons of fuel, 1 or more.")
    got = space if tons is None else min(space, tons)
    if got <= 0:
        raise RuleError("The tanks are full.")
    ship["fuel_now"] = now + got
    if kind == "unrefined":
        ship["fuel_unrefined"] = unrefined(ship) + got
    return got


def change(
    ship: dict[str, Any],
    *,
    fuel: int | None = None,
    hull: int | None = None,
    account: int | None = None,
    where: str | None = None,
    repair: str | None = None,
) -> tuple[list[str], dict[str, Any]]:
    """Move the ship's fuel and hull by a signed amount (within 0 and its full measure), its
    account by a signed amount of credits, or set where it is. Every argument is checked before
    any is applied, so a refusal changes nothing and a retry can't spend twice. Returns what
    changed in words, and the amounts actually applied (a top-up past full adds only the room
    left), for the log."""
    for by, of in ((fuel, "fuel"), (hull, "hull")):
        if by is None:
            continue
        if isinstance(by, bool) or not isinstance(by, int) or by == 0:
            raise RuleError(f"{of} is a whole number to add or take away, not 0.")
        if of not in ship:
            raise RuleError(f"This ship's sheet has no {of}; the setting doesn't give one.")
    have = int(ship.get("account") or 0)
    if account is not None:
        if isinstance(account, bool) or not isinstance(account, int) or account == 0:
            raise RuleError("account is a whole number of credits to add or take away, not 0.")
        if not -ACCOUNT_MAX <= have + account <= ACCOUNT_MAX:
            raise RuleError("That is more than the ship's account can hold.")
    fixed = _repairs(ship, repair)
    if fuel is None and hull is None and account is None and where is None and repair is None:
        raise RuleError("Say what changes: fuel, hull, account, where or repair.")
    said: list[str] = []
    applied: dict[str, Any] = {}
    for key, by, of in (("fuel_now", fuel, "fuel"), ("hull_now", hull, "hull")):
        if by is None:
            continue
        now = int(ship.get(key, ship[of]))
        new = max(0, min(int(ship[of]), now + by))
        raw = unrefined(ship)
        ship[key] = new
        applied[of] = new - now
        if of == "fuel" and new < now and raw:
            # The unrefined fuel is burned first: the jump that uses it is the one at risk.
            ship["fuel_unrefined"] = max(0, raw - (now - new))
        said.append(f"{of} {new}/{ship[of]}")
    if account is not None:
        ship["account"] = have + account
        applied["account"] = account
        said.append(f"account Cr{ship['account']:,}")
    if where is not None:
        # The model's words, read back into later prompts from the ship sheet and the change
        # log, so they are kept to one line that can't open or close a tag.
        text = " ".join(str(where).split())[:WHERE_MAX].replace("<", "‹").replace(">", "›")
        ship["where"] = text
        applied["where"] = text
        said.append(f"now {text or 'between places'}")
    if fixed:
        crits = dict(ship.get("crits") or {})
        damage = dict(ship.get("damage") or {})
        took = dict(damage.get("thrust_from") or {})
        jury = dict(ship.get("jury_rigged") or {})
        for loc in fixed:
            crits.pop(loc, None)
            jury.pop(loc, None)
            # The one-off losses each location caused go with its repair. Thrust kept by
            # location comes back only as far as that location took it.
            mends = _MENDS.get(loc, ())
            if took and "thrust_lost" in mends:
                back = int(took.pop(loc, 0))
                left = max(0, int(damage.get("thrust_lost") or 0) - back)
                mends = tuple(k for k in mends if k != "thrust_lost")
                damage["thrust_lost"] = left
            for key in mends:
                damage.pop(key, None)
        if took:
            damage["thrust_from"] = took
        else:
            damage.pop("thrust_from", None)
        if not damage.get("thrust_lost") or not any(k in crits for k in _THRUST_LOCATIONS):
            # Loss a sheet kept before Thrust was kept by location goes with the last such
            # critical mended.
            damage.pop("thrust_lost", None)
        if jury:
            ship["jury_rigged"] = jury
        else:
            ship.pop("jury_rigged", None)
        ship["crits"] = crits
        if damage:
            ship["damage"] = damage
        else:
            ship.pop("damage", None)
        applied["repaired"] = fixed
        said.append(f"{', '.join(fixed)} repaired")
    return said, applied


def _worst(ship: dict[str, Any], loc: str, severity: int) -> None:
    crits = dict(ship.get("crits") or {})
    crits[loc] = max(space.held(crits, loc), severity)
    ship["crits"] = crits


def poor_maintenance(ship: dict[str, Any], result: str, rng: random.Random) -> str:
    """Apply a Poor Maintenance critical (p145), named by the row the pack's table gave, to
    the ship sheet, and say what it did. Each but the fuel leak lands as the nearest critical
    the sheet keeps, so `ship repair` mends it as it mends a fight's; the crew's rads from a
    damaged power plant are told to the referee."""
    what = result.lower()
    if "fuel" in what:
        if "fuel" not in ship:
            return "a fuel leak (the sheet has no fuel to lose)"
        tenths = d.throw(1, rng)[0]
        lost = math.ceil(int(ship["fuel"]) * tenths / 10)
        now = int(ship.get("fuel_now", ship["fuel"]))
        if now:
            change(ship, fuel=-min(now, max(1, lost)))
        return f"a fuel leak: {tenths * 10}% of the tanks' capacity ({lost} t) lost"
    if "drive" in what:
        if d.throw(1, rng)[0] <= 3:
            _worst(ship, "m-drive", 1)
            damage = dict(ship.get("damage") or {})
            top = int(ship.get("thrust") or 0)
            before = int(damage.get("thrust_lost") or 0)
            damage["thrust_lost"] = min(top, before + 1)
            if damage["thrust_lost"] > before:
                # Kept by location, as a fight keeps it, so a jury-rig gives back only this.
                took = dict(damage.get("thrust_from") or {})
                took["m-drive"] = int(took.get("m-drive", 0)) + damage["thrust_lost"] - before
                damage["thrust_from"] = took
            ship["damage"] = damage
            return "the M-drive is hit: Thrust -1, and the pilot's checks suffer"
        _worst(ship, "j-drive", 2)
        return "the jump drive is hit and disabled until repaired"
    if "weapon" in what:
        _worst(ship, "weapon", 1)
        guns = [w["name"] for w in ship.get("weapons") or []]
        if not guns:
            return "a weapon is faulty (the sheet lists none)"
        name = rng.choice(guns)
        damage = dict(ship.get("damage") or {})
        held = dict(damage.get("guns") or {})
        held.setdefault(name, "bane")
        damage["guns"] = held
        ship["damage"] = damage
        return f"{name} is faulty: a bane on its attacks"
    _worst(ship, "power plant", 1)
    damage = dict(ship.get("damage") or {})
    damage["power_cut"] = POOR_POWER_CUT
    ship["damage"] = damage
    hurt = d.throw(1, rng)[0]
    if "hull" in ship:
        change(ship, hull=-hurt)
    return (
        f"the power plant: power down a quarter, {hurt} hull damage past the armor, and every"
        " crew member takes 2D x 10 rads a week until it is repaired"
    )


_MENDS: Final = {
    "m-drive": ("thrust_lost",),
    "power plant": ("thrust_lost", "power_cut"),
    "armour": ("armour_lost",),
    "weapon": ("guns",),
}


def _damage(raw: Any, ship: Mapping[str, Any]) -> dict[str, Any]:
    """What fights and poor maintenance left broken beyond the criticals' Severity: Thrust
    and armor lost, the Thrust each location took, a plant's Power cut and each damaged
    gun's state, bounded by the ship's own numbers."""
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, Any] = {}
    for key, of in (("thrust_lost", "thrust"), ("armour_lost", "armour")):
        v = raw.get(key)
        if isinstance(v, int) and not isinstance(v, bool) and v > 0:
            out[key] = min(v, int(ship.get(of) or STATS[of]))
    names = {w["name"] for w in ship.get("weapons") or []}
    guns = raw.get("guns")
    if isinstance(guns, Mapping):
        kept = {
            str(k): str(v)
            for k, v in guns.items()
            if str(k) in names and v in ("bane", "disabled", "destroyed")
        }
        if kept:
            out["guns"] = kept
    took = raw.get("thrust_from")
    if isinstance(took, Mapping):
        top = int(ship.get("thrust") or STATS["thrust"])
        kept_from = {
            k: min(v, top)
            for k, v in took.items()
            if k in _THRUST_LOCATIONS and isinstance(v, int) and not isinstance(v, bool) and v > 0
        }
        if kept_from:
            out["thrust_from"] = kept_from
    cut = raw.get("power_cut")
    if isinstance(cut, int) and not isinstance(cut, bool) and 0 < cut <= POOR_POWER_CUT:
        out["power_cut"] = cut
    return out


def _repairs(ship: Mapping[str, Any], repair: str | None) -> list[str]:
    """The critical hits a repair mends: one location, or "all"."""
    if repair is None:
        return []
    crits = ship.get("crits") or {}
    key = space.location_named(str(repair)) or fold(str(repair))
    if key == "all":
        if not crits:
            raise RuleError("The ship has no critical hits to repair.")
        return sorted(crits)
    if key not in crits:
        have = ", ".join(crits) or "none"
        raise RuleError(f"The ship has no critical hit at {repair!r}; it has {have}.")
    return [key]


def uwp(code: Any) -> str:
    """A world's UWP as the books write it ("B564745-8"), or a refusal."""
    text = str(code or "").strip().upper()
    if not _UWP.match(text):
        raise RuleError(
            "uwp is a world's code: a starport letter, six digits, a dash and its tech level"
            " (B564745-8)."
        )
    return text


def digits(code: str) -> dict[str, str]:
    """Each UWP field's code, by field name."""
    head, tech = code.split("-", 1)
    return {**dict(zip(UWP_FIELDS[:7], head, strict=True)), "tech": tech}


def _derived(code: str) -> list[str]:
    """The codes a UWP earns; none for one the classifications can't read (a tech level such
    as "1A"), so a world saved before codes existed never stops a campaign."""
    try:
        return trade.trade_codes(code)
    except RuleError:
        return []


def see_world(
    worlds: list[dict[str, Any]],
    name: str,
    code: Any,
    note: str,
    *,
    at: str,
    codes: Any = None,
    zone: Any = None,
    berthing: Any = None,
) -> dict[str, Any]:
    """Record (or update) a world the table has seen. Its trade codes are the ones the book
    prints when given, else what its UWP earns; its travel zone is green unless said. Its
    starport's berthing fee, once rolled, is kept while its UWP stands (p226: rolled once per
    starport)."""
    # Read back into every later prompt, so kept to a line that can't open or close a tag.
    clean_name = trade.safe_text(name, NAME_MAX)
    if not clean_name:
        raise RuleError("A world needs a name.")
    read = uwp(code)
    given = trade.clean_codes(codes)
    key = clean_name.casefold()
    for w in worlds:
        if str(w.get("name", "")).casefold() == key:
            # Codes the book gave stand until the world's UWP changes; then the new UWP's.
            same = w.get("uwp") == read
            kept = trade.clean_codes(w.get("codes")) if same else []
            fee = _berthing(berthing) if berthing is not None else None
            if fee is None and same:
                fee = _berthing(w.get("berthing"))
            w.pop("berthing", None)
            if fee is not None:
                w["berthing"] = fee
            w.update(
                uwp=read,
                note=str(note or w.get("note") or "")[:NOTE_MAX],
                at=at,
                codes=given or kept or _derived(read),
                zone=trade.zone_of(zone or w.get("zone")),
            )
            return w
    if len(worlds) >= WORLDS_MAX:
        raise RuleError(f"The table already knows {WORLDS_MAX} worlds.")
    made = {
        "name": clean_name,
        "uwp": read,
        "note": str(note or "")[:NOTE_MAX],
        "at": at,
        "codes": given or _derived(read),
        "zone": trade.zone_of(zone),
    }
    if (fee := _berthing(berthing)) is not None:
        made["berthing"] = fee
    worlds.append(made)
    # Only for the caller's log line ("a new world" or an update); not stored.
    return {**made, "new": True}


def _berthing(v: Any) -> int | None:
    if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= BERTHING_MAX:
        return None
    return v


def clean_worlds(raw: Any) -> list[dict[str, Any]]:
    """A game's worlds as they go back to the campaign: each well formed, at most the cap."""
    out: list[dict[str, Any]] = []
    for w in raw if isinstance(raw, list) else []:
        if not isinstance(w, Mapping):
            continue
        try:
            see_world(
                out,
                str(w.get("name") or ""),
                w.get("uwp"),
                str(w.get("note") or ""),
                at=str(w.get("at") or ""),
                codes=w.get("codes"),
                zone=w.get("zone") if w.get("zone") in trade.ZONES else None,
                berthing=w.get("berthing"),
            )
        except RuleError:
            continue
    return out


def merge_worlds(have: Any, new: Any) -> list[dict[str, Any]]:
    """The campaign's worlds with a game's added or updated by name."""
    out = clean_worlds(have)
    for w in clean_worlds(new):
        try:
            see_world(
                out,
                w["name"],
                w["uwp"],
                w["note"],
                at=w["at"],
                codes=w["codes"],
                zone=w["zone"],
                berthing=w.get("berthing"),
            )
        except RuleError:
            # Full: a new world can't join, but later updates to known ones still land.
            continue
    return out
