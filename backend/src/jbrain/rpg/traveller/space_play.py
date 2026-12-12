"""A space fight at the table: the crew at their stations aboard their ship against the ships
the referee brings, changed only through the engine (`traveller/space.py` for the rules).

The referee's space tools call these with the game's `TravellerTable`. A crew member's own
check (a gunner's shot, a sensor lock, a jury-rig) goes through `call_for_check`, so the owner
picks his own dice as in any check and a persona's is rolled at once; the result lands in
`landed`. An enemy ship's crew is a few numbers the referee sets (its pilot's skill and its
gunners', sensor operator's and engineer's DMs), and the engine rolls for them.

Range is kept from the crew's ship to each other ship, so a fight is told from their deck. The
crew's ship's hull, fuel and critical hits are mirrored to the ship sheet as they change, so the
sheet and the campaign carry what the fight did.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Final

from jbrain.rpg.engine import RuleError
from jbrain.rpg.table import TableError
from jbrain.rpg.traveller import checks
from jbrain.rpg.traveller import dice as d
from jbrain.rpg.traveller import space as sp
from jbrain.rpg.traveller.checks import DM, Check, Difficulty
from jbrain.rpg.traveller.skills import fold

if TYPE_CHECKING:
    from jbrain.rpg.traveller.play import TravellerTable

OURS: Final = "ship"
SHIPS_MAX: Final = 8
SKILL_MIN: Final = -3
SKILL_MAX: Final = 6
DM_MAX: Final = 10
HULL_MAX: Final = 100_000
THRUST_MAX: Final = 9
ARMOUR_MAX: Final = 100
# Rows past which an entry would be a wall of text on a phone.
TEXT_MAX: Final = 300
_ID = re.compile(r"[^a-z0-9]+")
DIRECTIONS: Final = ("close", "open", "evade")
GUN_STATES: Final = ("", "bane", "disabled", "destroyed")


def _fight(table: TravellerTable) -> dict[str, Any]:
    found = table.state.get("space")
    if not found:
        raise TableError("There is no space fight on; start_space_combat first.")
    return found


def _ship(table: TravellerTable, ship_id: str) -> dict[str, Any]:
    fight = _fight(table)
    key = str(ship_id).strip()
    for s in fight["ships"]:
        if s["id"] == key:
            return s
    ids = ", ".join(f"{s['id']} ({s['name']})" for s in fight["ships"])
    raise TableError(f"There is no ship {ship_id!r} in the fight. The ships: {ids}.")


def _whole(value: Any, label: str, lo: int, hi: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise TableError(f"{label} is a whole number {lo} to {hi}.")
    return value


def _text(value: Any, limit: int = TEXT_MAX) -> str:
    # The model's words, read back into later prompts: one line that can't open or close a tag.
    return " ".join(str(value or "").split())[:limit].replace("<", "‹").replace(">", "›")


def _rule(fn: Any, *args: Any, **kw: Any) -> Any:
    try:
        return fn(*args, **kw)
    except RuleError as exc:
        raise TableError(str(exc)) from None


def _log(table: TravellerTable, detail: dict[str, Any]) -> None:
    """A space-fight line in the transcript, each ship it names with its name beside its id, so
    the screen can say it after the fight is gone."""
    names = {s["id"]: s["name"] for s in (table.state.get("space") or {}).get("ships") or []}
    for key in ("ship", "other", "target"):
        if key in detail and detail[key] in names:
            detail[f"{key}_name"] = names[detail[key]]
    table._change("space", None, detail)


# ---------- reading a ship ----------


def thrust_now(ship: Mapping[str, Any]) -> int:
    return max(0, int(ship["thrust"]) - int(ship.get("thrust_lost", 0)))


def armour_now(ship: Mapping[str, Any]) -> int:
    return max(0, int(ship.get("armour", 0)) - int(ship.get("armour_lost", 0)))


def _ready(table: TravellerTable) -> list[dict[str, Any]]:
    return [s for s in _fight(table)["ships"] if not s.get("out")]


def _band(ship: Mapping[str, Any]) -> sp.Band:
    return sp.band(ship["band"])


def _between(a: Mapping[str, Any], b: Mapping[str, Any]) -> sp.Band:
    """Range is kept from the crew's ship, and only the two sides fire on each other."""
    return _band(b) if a["id"] == OURS else _band(a)


def _crits(ship: Mapping[str, Any]) -> dict[str, int]:
    return dict(ship.get("crits") or {})


# ---------- starting ----------


def _our_ship(table: TravellerTable, given: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """The crew's ship as it enters the fight, and what the sheet takes from `our_ship`: a
    sheet with no combat numbers yet takes them from the referee, once, kept for the rest of
    the game, but only once the whole fight has been accepted."""
    sheet = table.state.get("ship")
    if not isinstance(sheet, dict) or not sheet.get("name"):
        raise TableError("The crew has no ship in this game, so there is no space fight.")
    extra = dict(given) if isinstance(given, Mapping) else {}
    # The key is `armour`; a model writing American English may send `armor`.
    extra.setdefault("armour", extra.get("armor"))
    adds: dict[str, Any] = {}
    for key, top in (("hull", HULL_MAX), ("thrust", THRUST_MAX), ("armour", ARMOUR_MAX)):
        if key not in sheet and extra.get(key) is not None:
            adds[key] = _whole(extra[key], f"our_ship {key}", 1 if key == "hull" else 0, top)
    if "hull" in adds:
        adds["hull_now"] = adds["hull"]
    if "weapons" not in sheet and extra.get("weapons") is not None:
        adds["weapons"] = _rule(sp.weapons, extra["weapons"])
    if "sensors" not in sheet and extra.get("sensors"):
        _rule(sp.sensors_dm, str(extra["sensors"]))
        adds["sensors"] = sp.grade_name(str(extra["sensors"]))
    have = {**sheet, **adds}
    for key in ("hull", "thrust"):
        if key not in have:
            raise TableError(
                f"The crew's ship sheet has no {key}: give it in our_ship from the rules."
            )
    # What earlier fights left broken, carried on the sheet until the ship tool mends it.
    damage = have.get("damage") or {}
    guns = damage.get("guns") or {}
    ship = {
        "id": OURS,
        "name": _text(have["name"], 80),
        "side": "crew",
        "tons": have.get("tons"),
        "thrust": int(have["thrust"]),
        "thrust_lost": min(int(have["thrust"]), int(damage.get("thrust_lost") or 0)),
        "hull": int(have["hull"]),
        "hull_now": int(have.get("hull_now", have["hull"])),
        "armour": int(have.get("armour", 0)),
        "armour_lost": int(damage.get("armour_lost") or 0),
        "sensors": str(have.get("sensors") or "basic"),
        "weapons": [
            {**w, "state": str(guns.get(w["name"]) or "")} for w in have.get("weapons") or []
        ],
        "crits": dict(have.get("crits") or {}),
    }
    return ship, adds


def _their_ship(raw: Any, taken: set[str]) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise TableError("Each ship is {name, thrust, hull, armour, weapons, pilot, gunner}.")
    name = _text(raw.get("name"), 80)
    if not name:
        raise TableError("Each ship needs a name.")
    base = _ID.sub("-", name.lower()).strip("-")[:30] or "ship"
    ship_id, n = base, 2
    while ship_id in taken or ship_id == OURS:
        ship_id, n = f"{base}-{n}", n + 1
    hull = _whole(raw.get("hull"), f"{name}'s hull", 1, HULL_MAX)
    out = {
        "id": ship_id,
        "name": name,
        "side": "them",
        "tons": _tons(raw.get("tons")),
        "thrust": _whole(raw.get("thrust", 0), f"{name}'s thrust", 0, THRUST_MAX),
        "hull": hull,
        "hull_now": hull,
        "armour": _whole(raw.get("armour", 0), f"{name}'s armor", 0, ARMOUR_MAX),
        "sensors": "basic",
        "weapons": [{**w, "state": ""} for w in _rule(sp.weapons, raw.get("weapons") or [])],
        "crits": {},
        "band": _rule(sp.band, str(raw.get("range") or "")).value,
        "progress": 0,
        "heading": "",
    }
    if raw.get("sensors"):
        _rule(sp.sensors_dm, str(raw["sensors"]))
        out["sensors"] = sp.grade_name(str(raw["sensors"]))
    out["crew"] = {
        "pilot": _whole(raw.get("pilot", 1), f"{name}'s pilot", 0, SKILL_MAX),
        "gunner": _whole(raw.get("gunner", 1), f"{name}'s gunner DM", SKILL_MIN, DM_MAX),
        "sensors": _whole(raw.get("sensor_op", 0), f"{name}'s sensor_op DM", SKILL_MIN, DM_MAX),
        "mechanic": _whole(raw.get("mechanic", 0), f"{name}'s mechanic DM", SKILL_MIN, DM_MAX),
    }
    return out


def _tons(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return max(1, min(1_000_000, value))


def _stations(table: TravellerTable, raw: Any, ours: Mapping[str, Any]) -> dict[str, Any]:
    """Who stands where. Given, each is `{seat: station}` (a gunner may name its weapon as
    "gunner: <weapon>"); left out, each Traveller able to act takes the station their best
    skill suits, the pilot first, then a gunner per weapon, sensors and an engineer."""
    crew = [s["seat"] for s in table.in_play()]
    out: dict[str, Any] = {}
    if isinstance(raw, Mapping) and raw:
        for seat, what in raw.items():
            if seat not in crew:
                raise TableError(f"{seat!r} is not a crew seat able to act.")
            head, _, gun = str(what).partition(":")
            station = _rule(sp.station, head)
            entry: dict[str, Any] = {"station": station.value}
            if gun.strip():
                entry["weapon"] = _weapon_index(ours, gun.strip())
            out[str(seat)] = entry
        return out
    free = list(crew)

    def best(skill: str) -> str | None:
        if not free:
            return None
        pick = max(free, key=lambda s: (_level(table, s, skill), -crew.index(s)))
        free.remove(pick)
        return pick

    who = best(sp.pilot_skill(ours.get("tons")))
    if who:
        out[who] = {"station": "pilot"}
    for i, w in enumerate(ours["weapons"]):
        who = best(sp.gunner_skill(w["mount"]))
        if who:
            out[who] = {"station": "gunner", "weapon": i}
    for station, skill in (("sensors", "electronics (sensors)"), ("engineer", "mechanic")):
        who = best(skill)
        if who:
            out[who] = {"station": station}
    for seat in free:
        out[seat] = (
            {"station": "captain"}
            if not any(v["station"] == "captain" for v in out.values())
            else {"station": "engineer"}
        )
    return out


def _level(table: TravellerTable, seat: str, skill: str) -> int:
    from jbrain.rpg.traveller.play import skills_of

    return skills_of(table._sheet(seat)).check_dm(skill)


def _weapon_index(ship: Mapping[str, Any], name: Any) -> int:
    weapons = ship["weapons"]
    if isinstance(name, int) and not isinstance(name, bool) and 0 <= name < len(weapons):
        return name
    key = fold(str(name))
    for i, w in enumerate(weapons):
        if fold(w["name"]) == key:
            return i
    for i, w in enumerate(weapons):
        if key and key in fold(w["name"]):
            return i
    listed = ", ".join(w["name"] for w in weapons) or "none"
    raise TableError(f"{ship['name']} has no weapon {name!r}. Its weapons: {listed}.")


def start(
    table: TravellerTable,
    ships: Any,
    why: str,
    *,
    stations: Any = None,
    our_ship: Any = None,
) -> str:
    """Start a space fight (Core p165): each ship's initiative is 2D plus its pilot's Pilot
    skill and its Thrust, the crew's captain adding their Tactics (naval) Effect."""
    if table.state.get("space"):
        raise TableError("A space fight is already on; end_space_combat first.")
    if not isinstance(ships, list) or not ships:
        raise TableError("A space fight needs the ships the crew faces, in ships.")
    if len(ships) > SHIPS_MAX:
        raise TableError(f"At most {SHIPS_MAX} other ships in one fight; group the rest.")
    if not str(why).strip():
        raise TableError("Say what starts the fight.")
    _no_space_roll(table)
    if table.in_jump_space():
        raise TableError("The ship is in jump space; no one can reach it there.")
    ours, adds = _our_ship(table, our_ship)
    theirs: list[dict[str, Any]] = []
    for raw in ships:
        theirs.append(_their_ship(raw, {s["id"] for s in theirs}))
    posts = _stations(table, stations, ours)
    fight: dict[str, Any] = {
        "round": 1,
        "why": _text(why, 500),
        "ships": [ours, *theirs],
        "stations": posts,
        "order": [],
    }
    table.state["space"] = fight
    try:
        for s in fight["ships"]:
            s["thrust_left"] = thrust_now(s)
            s["evade"] = 0
            s["locks"] = []
            s["initiative"] = _initiative(table, s)
    except (TableError, RuleError):
        table.state["space"] = None
        raise
    table.state["ship"].update(adds)
    fight["order"] = [
        s["id"] for s in sorted(fight["ships"], key=lambda s: s["initiative"], reverse=True)
    ]
    _log(table, {"event": "start", "text": fight["why"], "round": 1})
    listed = ", ".join(f"{s['name']} {s['initiative']}" for s in _in_order(table))
    posted = "; ".join(
        f"{table._name(seat)} {p['station']}"
        + (f" ({ours['weapons'][p['weapon']]['name']})" if "weapon" in p else "")
        for seat, p in posts.items()
    )
    return (
        f"The space fight is on, round 1. Initiative, first to last: {listed}. Stations: "
        f"{posted or 'nobody'}. Each round: `manoeuvre` (Thrust to close, open or hold for"
        " evasion), then attacks, then actions (sensor lock, repairs)."
    )


def _no_space_roll(table: TravellerTable) -> None:
    """A crew member's space roll still waiting would land in the wrong fight."""
    pending = table.pending
    if pending is not None and pending.get("type") == "roll" and pending.get("space"):
        raise TableError("A space-fight roll is still waiting; let it land first.")


def _in_order(table: TravellerTable) -> list[dict[str, Any]]:
    fight = _fight(table)
    by_id = {s["id"]: s for s in fight["ships"]}
    return [by_id[i] for i in fight["order"] if i in by_id]


def _post(table: TravellerTable, station: str) -> str | None:
    for seat, p in _fight(table)["stations"].items():
        if p["station"] == station and not table.out(seat):
            return seat
    return None


def _pilot_level(table: TravellerTable, ship: Mapping[str, Any]) -> int:
    """The pilot's skill, less a damaged M-drive's DM on the pilot's checks."""
    if ship["id"] != OURS:
        level = int(ship["crew"]["pilot"])
    else:
        seat = _post(table, "pilot")
        level = _level(table, seat, sp.pilot_skill(ship.get("tons"))) if seat else SKILL_MIN
    hurt = sp.pilot_dm(_crits(ship), ship.get("repaired") or [])
    return level + (hurt.value if hurt else 0)


def _initiative(table: TravellerTable, ship: dict[str, Any]) -> int:
    tactics = 0
    if ship["id"] == OURS:
        captain = _post(table, "captain")
        if captain:
            # One roll the engine makes for the whole fight, as personal initiative is: there is
            # no turn yet for the owner to pick dice on.
            got = checks.check(
                d.throw(2, table.rng),
                [DM("Tactics (naval)", _level(table, captain, "tactics (naval)"))],
                Difficulty.AVERAGE,
            )
            tactics = got.effect
            _log_roll(table, captain, "Tactics (naval)", got, why="the captain reads the fight")
    got = sp.initiative(
        d.throw(2, table.rng),
        _pilot_level(table, ship),
        thrust_now(ship),
        tactics_effect=tactics,
    )
    entry = {
        "t": "roll",
        "seat": "gm",
        "roll": "initiative",
        "who": ship["name"],
        **got.to_dict(),
        # The card reads the initiative as the Effect; a ship's is the whole total.
        "effect": got.total,
        "picked_by": "engine",
    }
    table._add(entry)
    table.roll_log.append({k: v for k, v in entry.items() if k != "t"})
    return got.total


def _log_roll(table: TravellerTable, seat: str, skill: str, got: Check, *, why: str) -> None:
    entry = {
        "t": "roll",
        "seat": seat,
        "roll": "check",
        "skill": skill,
        "characteristic": None,
        "difficulty": Difficulty.AVERAGE.label,
        **got.to_dict(),
        "why": why,
        "picked_by": "engine",
    }
    table._add(entry)
    table.roll_log.append({k: v for k, v in entry.items() if k != "t"})


# ---------- the maneuver step ----------


def manoeuvre(
    table: TravellerTable,
    ship_id: str,
    thrust: Any,
    direction: str,
    why: str,
    *,
    target: str | None = None,
) -> str:
    """A pilot spends Thrust this round: to close or open the range (p166), or held for
    evasive action (p171), each point dodging one attack."""
    ship = _ship(table, ship_id)
    if ship.get("out"):
        raise TableError(f"{ship['name']} is out of the fight.")
    spend = _whole(thrust, "thrust", 1, THRUST_MAX)
    way = str(direction).strip().lower()
    if way not in DIRECTIONS:
        raise TableError("direction is close, open or evade.")
    if spend > int(ship["thrust_left"]):
        raise TableError(f"{ship['name']} has only {ship['thrust_left']} Thrust left this round.")
    if way == "evade":
        ship["thrust_left"] -= spend
        ship["evade"] += spend
        _log(
            table,
            {"event": "evade", "ship": ship["id"], "thrust": spend, "text": _text(why)},
        )
        return f"{ship['name']} holds {ship['evade']} Thrust for evasive action this round."
    if ship["id"] == OURS:
        others = [s for s in _ready(table) if s["id"] != OURS]
        if target:
            other = _ship(table, target)
        elif len(others) == 1:
            other = others[0]
        else:
            raise TableError("Say which ship the crew closes on or opens from, in target.")
    else:
        other = ship
    if other["id"] == OURS:
        raise TableError("Range is from the crew's ship: name another ship.")
    if other.get("out"):
        raise TableError(f"{other['name']} is out of the fight.")
    closer = way == "close"
    heading = "closer" if closer else "further"
    # Turning back loses the Thrust already spent toward the other way (p166).
    progress = int(other.get("progress", 0)) if other.get("heading") == heading else 0
    moved = _rule(sp.move, _band(other), progress, spend, closer=closer)
    ship["thrust_left"] -= spend
    other.update(band=moved.band.value, progress=moved.progress, heading=heading)
    text = f"{ship['name']} spends {spend} Thrust to {way} the range"
    if moved.escaped:
        other["out"] = "escaped"
        if ship["id"] == OURS:
            text += f": it breaks away from {other['name']}, out of the fight"
        else:
            text += f": {other['name']} breaks away and is out of the fight"
    else:
        need = sp.THRUST_TO_MOVE[moved.band] - moved.progress
        text += f": {other['name']} at {moved.band.value} range ({need} more Thrust to move a band)"
    _log(
        table,
        {
            "event": "move",
            "ship": ship["id"],
            "other": other["id"],
            "band": moved.band.value,
            "thrust": spend,
            "text": _text(why),
        },
    )
    return text + "."


# ---------- the attack step ----------


def attack(
    table: TravellerTable,
    ship_id: str,
    weapon: Any,
    target: str,
    why: str,
    *,
    gunner: str | None = None,
    dms: Any = None,
) -> str:
    """One weapon fires once this round: a Gunner check, Average (8+), with the range DM, +2
    on a target the sensors hold locked, and minus the target pilot's skill if it evades. On a
    hit the weapon's dice plus the Effect, less armor, come off the hull."""
    from jbrain.rpg.traveller.play import _dms

    ship = _ship(table, ship_id)
    if ship.get("out"):
        raise TableError(f"{ship['name']} is out of the fight.")
    other = _ship(table, target)
    if other["id"] == ship["id"]:
        raise TableError("A ship cannot fire on itself.")
    if other.get("out"):
        raise TableError(f"{other['name']} is out of the fight.")
    if ship["side"] == other["side"]:
        raise TableError("Both ships are on the same side.")
    if table.pending is not None and table.pending["type"] == "roll":
        raise TableError("A roll is already waiting; let it land first.")
    i = _weapon_index(ship, weapon)
    gun = ship["weapons"][i]
    if gun.get("state") in ("disabled", "destroyed"):
        raise TableError(f"{ship['name']}'s {gun['name']} is {gun['state']}.")
    if gun.get("fired"):
        raise TableError(f"{ship['name']}'s {gun['name']} has already fired this round.")
    at = _between(ship, other)
    if not sp.in_reach(gun["range"], at):
        raise TableError(
            f"{other['name']} is at {at.value} range, beyond the {gun['name']}'s {gun['range']}."
        )
    reach = sp.sensor_reach(_crits(ship), ship.get("repaired") or [])
    if reach is None or sp.BANDS.index(at) > sp.BANDS.index(reach):
        raise TableError(f"{ship['name']}'s damaged sensors cannot see {other['name']}.")
    extra = list(_dms(dms))
    near = sp.range_dm(at)
    if near is not None:
        extra.insert(0, near)
    # A sensor lock gives every attack on its target a boon (p161).
    boon = other["id"] in ship.get("locks", [])
    gun_dm = sp.weapon_dm(gun)
    if gun_dm is not None:
        extra.append(gun_dm)
    if _crits(ship).get("computer") and "computer" not in (ship.get("repaired") or []):
        extra.append(DM("damaged computer", -2))
    evading = int(other.get("evade", 0)) > 0
    if evading:
        dodge = sp.evade_dm(_pilot_level(table, other))
        if dodge is not None:
            extra.append(dodge)
    bane = gun.get("state") == "bane"
    info = {
        "ship": ship["id"],
        "weapon": i,
        "target": other["id"],
        "target_name": other["name"],
        "kind": "attack",
    }
    label = f"{ship['name']}'s {gun['name']}"
    if ship["id"] == OURS:
        seat = gunner or _gunner_for(table, i)
        # Checked before the gun is spent: a refused call changes nothing. The evasion point
        # and the shot are spent before the roll lands, as the hit reads them.
        table._crew_seat(seat)
        if table.out(seat):
            raise TableError(f"{table._name(seat)} is out of the action.")
        _spend(gun, other, evading)
        try:
            return table.call_for_check(
                seat,
                sp.gunner_skill(gun["mount"]),
                "DEX",
                Difficulty.AVERAGE,
                f"{label} at {other['name']}: {_text(why)}",
                dms=extra,
                boon=boon,
                bane=bane,
                space=info,
            )
        except TableError:
            gun.pop("fired", None)
            if evading:
                other["evade"] += 1
            raise
    _spend(gun, other, evading)
    parts = [DM(f"{ship['name']}'s gunner", int(ship["crew"]["gunner"])), *extra]
    got = checks.check(
        d.throw(checks.dice_needed(boon=boon, bane=bane), table.rng),
        [p for p in parts if p.value],
        Difficulty.AVERAGE,
        boon=boon,
        bane=bane,
    )
    entry = {
        "t": "roll",
        "seat": "gm",
        "roll": "attack",
        "who": label,
        "difficulty": Difficulty.AVERAGE.label,
        "target_id": other["id"],
        "target_name": other["name"],
        **got.to_dict(),
        "why": _text(why, 1000),
        "picked_by": "engine",
    }
    table._add(entry)
    table.roll_log.append({k: v for k, v in entry.items() if k != "t"})
    said = [f"{label} {'hits' if got.succeeded else 'misses'} (Effect {got.effect:+d})."]
    if got.succeeded:
        said.append(_hit(table, ship, gun, other, got))
    return " ".join(said)


def _spend(gun: dict[str, Any], other: dict[str, Any], evading: bool) -> None:
    gun["fired"] = True
    if evading:
        other["evade"] -= 1


def _gunner_for(table: TravellerTable, weapon: int) -> str:
    posts = _fight(table)["stations"]
    for want in (lambda p: p.get("weapon") == weapon, lambda p: "weapon" not in p):
        for seat, p in posts.items():
            if p["station"] == "gunner" and want(p) and not table.out(seat):
                return seat
    raise TableError("Nobody is at that gun: name the crew member firing it in gunner.")


def landed(table: TravellerTable, pending: Mapping[str, Any], got: Check) -> str:
    """A crew member's space check has been rolled: apply what it does."""
    try:
        return _landed(table, pending["space"], got)
    except (TableError, IndexError, KeyError):
        # The fight it was rolled in has ended: the roll stands in the log and does nothing.
        return ""


def _landed(table: TravellerTable, info: Mapping[str, Any], got: Check) -> str:
    if not table.state.get("space"):
        return ""
    kind = info["kind"]
    if kind == "attack":
        ship = _ship(table, info["ship"])
        other = _ship(table, info["target"])
        if got.succeeded and not other.get("out"):
            return _hit(table, ship, ship["weapons"][int(info["weapon"])], other, got)
        return ""
    if kind == "lock":
        if got.succeeded:
            ship = _ship(table, info["ship"])
            _lock(table, ship, _ship(table, info["target"]))
        return ""
    if kind == "repair" and got.succeeded:
        _repaired(table, _ship(table, info["ship"]), str(info["location"]))
    return ""


# ---------- damage and criticals ----------


def _hit(
    table: TravellerTable,
    ship: Mapping[str, Any],
    gun: Mapping[str, Any],
    other: dict[str, Any],
    got: Check,
) -> str:
    expr = d.parse(str(gun["damage"]))
    faces = d.throw(expr.faces_needed, table.rng)
    found = _rule(sp.hit, str(gun["damage"]), faces, got, armour_now(other))
    said = [
        f"{gun['name']} hits {other['name']} for {found.rolled.total} + Effect {found.effect}"
        f" − armor {found.armour} = {found.points} hull."
    ]
    _log(
        table,
        {
            "event": "hit",
            "ship": ship["id"],
            "target": other["id"],
            "weapon": gun["name"],
            "dice": list(found.rolled.dice),
            "expr": found.rolled.expr,
            "effect": found.effect,
            "armour": found.armour,
            "points": found.points,
        },
    )
    said += _hull(table, other, found.points)
    if found.critical and not other.get("out"):
        said += _critical(table, other, sp.severity(found.points))
    return " ".join(s for s in said if s)


def _hull(table: TravellerTable, ship: dict[str, Any], points: int) -> list[str]:
    if points <= 0:
        return []
    before = int(ship["hull_now"])
    ship["hull_now"] = max(0, before - points)
    said = [f"{ship['name']} hull {ship['hull_now']}/{ship['hull']}."]
    if ship["hull_now"] == 0:
        ship["out"] = "destroyed"
        said.append(f"{ship['name']} is wrecked.")
        _log(table, {"event": "wrecked", "ship": ship["id"]})
    _mirror(table, ship)
    if ship.get("out"):
        return said
    for _ in range(sp.sustained(int(ship["hull"]), before, int(ship["hull_now"]))):
        if ship.get("out"):
            break
        said.append("Sustained damage:")
        said += _critical(table, ship, 1)
    return said


def _critical(table: TravellerTable, ship: dict[str, Any], severity: int) -> list[str]:
    faces = d.throw(2, table.rng)
    return _critical_at(table, ship, sp.location(faces), severity)


def _critical_at(table: TravellerTable, ship: dict[str, Any], loc: str, severity: int) -> list[str]:
    crit = sp.critical(_crits(ship), loc, severity)
    if crit.overflow:
        rolled = d.roll("6D", table.rng)
        _log(
            table,
            {"event": "critical", "ship": ship["id"], "location": loc, "severity": 6,
             "text": f"{loc} can take no more: {rolled.total} more hull"},
        )  # fmt: skip
        return [f"Critical, {loc}: past Severity 6, {rolled.total} more to the hull."] + _hull(
            table, ship, rolled.total
        )
    ship["crits"] = {**_crits(ship), loc: crit.severity}
    if loc in (ship.get("repaired") or []):
        ship["repaired"] = [x for x in ship["repaired"] if x != loc]
    said = []
    for step in crit.steps:
        said.append(f"Critical, {loc} Severity {step.severity}: {step.text}.")
        _log(
            table,
            {
                "event": "critical",
                "ship": ship["id"],
                "location": loc,
                "severity": step.severity,
                "text": step.text,
            },
        )
        said += _apply(table, ship, step)
    _mirror(table, ship)
    return said


def _apply(table: TravellerTable, ship: dict[str, Any], step: sp.Step) -> list[str]:
    said: list[str] = []
    if step.thrust == sp.THRUST_ZERO:
        ship["thrust_lost"] = int(ship["thrust"])
    elif step.thrust:
        ship["thrust_lost"] = min(
            int(ship["thrust"]), int(ship.get("thrust_lost", 0)) - step.thrust
        )
    if step.thrust:
        ship["thrust_left"] = min(int(ship["thrust_left"]), thrust_now(ship))
        said.append(f"Thrust now {thrust_now(ship)}.")
    lost = step.armour_lost or (
        d.roll(step.armour_dice, table.rng).total if step.armour_dice else 0
    )
    if lost:
        ship["armour_lost"] = int(ship.get("armour_lost", 0)) + lost
        said.append(f"Armor now {armour_now(ship)}.")
    if step.weapon:
        rank = GUN_STATES.index(step.weapon)
        # A critical only ever makes a gun worse.
        guns = [w for w in ship["weapons"] if GUN_STATES.index(w.get("state") or "") < rank]
        if guns:
            gun = table.rng.choice(guns)
            gun["state"] = step.weapon
            said.append(f"The {gun['name']}: {step.weapon}.")
    if step.fuel and ship["id"] == OURS:
        said += _fuel(table, step.fuel)
    if step.crew_dice and ship["id"] == OURS:
        said += _crew_hurt(table, step)
    if step.hull_dice:
        rolled = d.roll(step.hull_dice, table.rng)
        said.append(f"{rolled.total} more to the hull.")
        said += _hull(table, ship, rolled.total)
    if step.hull_critical and not ship.get("out"):
        # "Hull Severity increased by +1" or "+1D": the hull's critical rises that much.
        rise = d.roll(step.hull_critical, table.rng).total if step.hull_critical != "1" else 1
        sev = min(sp.SEVERITY_MAX, sp.held(_crits(ship), "hull") + rise)
        said += _critical_at(table, ship, "hull", max(1, sev))
    return said


def _fuel(table: TravellerTable, how: str) -> list[str]:
    sheet = table.state.get("ship") or {}
    if "fuel" not in sheet:
        return []
    have = int(sheet.get("fuel_now", sheet["fuel"]))
    if how == "all":
        gone = have
    elif how == "tenths":
        gone = min(have, int(sheet["fuel"]) * d.roll("1D", table.rng).total // 10)
    else:
        gone = min(have, d.roll("1D", table.rng).total)
    if gone <= 0:
        return []
    sheet["fuel_now"] = have - gone
    table._change("ship", None, {"fuel": -gone, "why": "fuel lost to a hit"})
    return [f"{gone} t of fuel lost."]


def _crew_hurt(table: TravellerTable, step: sp.Step) -> list[str]:
    aboard = [s["seat"] for s in table.alive()]
    if not aboard:
        return []
    if step.crew_hit == "one":
        hurt = [table.rng.choice(aboard)]
    elif step.crew_hit == "1D":
        # Shuffle and slice rather than rng.sample: the memory-reader inventory test flags
        # any `.sample(` call as a read of the owner's memory.
        pool = list(aboard)
        table.rng.shuffle(pool)
        hurt = pool[: d.roll("1D", table.rng).total]
    else:
        hurt = aboard
    for seat in hurt:
        rolled = d.roll(step.crew_dice, table.rng)
        table._take(
            seat,
            rolled.total,
            armour=0,
            dice=list(rolled.dice),
            dice_total=rolled.total,
            expr=rolled.expr,
            why="a hit to the crew's ship",
        )
    return [f"{', '.join(table._name(s) for s in hurt)} hurt by the blast."]


def _mirror(table: TravellerTable, ship: Mapping[str, Any]) -> None:
    """The crew's ship's hull and criticals onto the ship sheet, so it shows the fight live."""
    if ship["id"] != OURS:
        return
    sheet = table.state.get("ship")
    if isinstance(sheet, dict):
        sheet["hull_now"] = int(ship["hull_now"])
        sheet["crits"] = dict(ship.get("crits") or {})
        guns = {w["name"]: w["state"] for w in ship["weapons"] if w.get("state")}
        damage = {
            k: v
            for k, v in (
                ("thrust_lost", int(ship.get("thrust_lost") or 0)),
                ("armour_lost", int(ship.get("armour_lost") or 0)),
                ("guns", guns),
            )
            if v
        }
        if damage:
            sheet["damage"] = damage
        else:
            sheet.pop("damage", None)


def from_sheet(table: TravellerTable) -> None:
    """The ship tool changed the sheet mid-fight (hull mended, a critical repaired): the fight's
    copy of the crew's ship follows, so its next hit doesn't put the old numbers back."""
    fight = table.state.get("space")
    sheet = table.state.get("ship")
    if not fight or not isinstance(sheet, dict):
        return
    ours = next(s for s in fight["ships"] if s["id"] == OURS)
    ours["hull_now"] = int(sheet.get("hull_now", ours["hull_now"]))
    ours["crits"] = dict(sheet.get("crits") or {})
    ours["repaired"] = [x for x in ours.get("repaired") or [] if x in ours["crits"]]
    damage = sheet.get("damage") or {}
    ours["thrust_lost"] = min(int(ours["thrust"]), int(damage.get("thrust_lost") or 0))
    ours["armour_lost"] = int(damage.get("armour_lost") or 0)
    guns = damage.get("guns") or {}
    for w in ours["weapons"]:
        w["state"] = str(guns.get(w["name"]) or "")
    ours["thrust_left"] = min(int(ours["thrust_left"]), thrust_now(ours))


# ---------- the actions step ----------


def action(
    table: TravellerTable,
    ship_id: str,
    what: str,
    why: str,
    *,
    target: str | None = None,
    location: str | None = None,
    seat: str | None = None,
    dms: Any = None,
) -> str:
    """A crew action in the actions step: a sensor lock on a ship (Electronics (sensors),
    Average, with the sensors' grade DM) or a jury-rig of a damaged system (Mechanic, Average,
    at DM minus its Severity), which sets its lasting effects aside until the fight ends."""
    from jbrain.rpg.traveller.play import _dms

    ship = _ship(table, ship_id)
    if ship.get("out"):
        raise TableError(f"{ship['name']} is out of the fight.")
    if table.pending is not None and table.pending["type"] == "roll":
        raise TableError("A roll is already waiting; let it land first.")
    kind = str(what).strip().lower().replace(" ", "_")
    extra = list(_dms(dms))
    if kind == "sensor_lock":
        other = _ship(table, str(target or ""))
        if other["side"] == ship["side"] or other.get("out"):
            raise TableError("Lock on to a ship of the other side still in the fight.")
        extra = [DM(f"{ship['sensors']} sensors", sp.sensors_dm(ship["sensors"])), *extra]
        hurt = sp.sensor_dm(_crits(ship), ship.get("repaired") or [])
        if hurt:
            extra.append(hurt)
        info = {"kind": "lock", "ship": ship["id"], "target": other["id"]}
        label = f"sensor lock on {other['name']}"
        station, skill, char, base = "sensors", "electronics (sensors)", "INT", "sensors"
    elif kind == "repair":
        loc = sp.location_named(str(location or "")) or str(location or "")
        sev = sp.held(_crits(ship), loc)
        if not sev:
            have = ", ".join(_crits(ship)) or "nothing"
            raise TableError(f"{ship['name']} has no critical at {location!r}; damaged: {have}.")
        extra = [sp.repair_dm(sev), *extra]
        info = {"kind": "repair", "ship": ship["id"], "location": loc}
        label = f"jury-rig the {loc}"
        station, skill, char, base = "engineer", "mechanic", "EDU", "mechanic"
    else:
        raise TableError("action is sensor_lock or repair.")
    if ship["id"] == OURS:
        who = seat or _post(table, station)
        if not who:
            raise TableError(f"Nobody is at {station}: name the crew member in seat.")
        return table.call_for_check(
            who, skill, char, Difficulty.AVERAGE, f"{label}: {_text(why)}", dms=extra, space=info
        )
    parts = [DM(f"{ship['name']}'s crew", int(ship["crew"][base])), *extra]
    got = checks.check(d.throw(2, table.rng), [p for p in parts if p.value], Difficulty.AVERAGE)
    entry = {
        "t": "roll",
        "seat": "gm",
        "roll": "check",
        "who": ship["name"],
        "skill": label,
        "characteristic": None,
        "difficulty": Difficulty.AVERAGE.label,
        **got.to_dict(),
        "why": _text(why, 1000),
        "picked_by": "engine",
    }
    table._add(entry)
    table.roll_log.append({k: v for k, v in entry.items() if k != "t"})
    if got.succeeded:
        if kind == "sensor_lock":
            _lock(table, ship, _ship(table, info["target"]))
        else:
            _repaired(table, ship, info["location"])
    return f"{ship['name']} tries to {label}: Effect {got.effect:+d}, " + (
        "done." if got.succeeded else "it fails."
    )


def _lock(table: TravellerTable, ship: dict[str, Any], other: Mapping[str, Any]) -> None:
    if other["id"] not in ship["locks"]:
        ship["locks"].append(other["id"])
    _log(table, {"event": "lock", "ship": ship["id"], "target": other["id"]})


def _repaired(table: TravellerTable, ship: dict[str, Any], loc: str) -> None:
    ship["repaired"] = sorted({*(ship.get("repaired") or []), loc})
    _log(table, {"event": "repair", "ship": ship["id"], "location": loc})


# ---------- rounds ----------


def next_round(table: TravellerTable) -> str:
    """A new six-minute round: each ship's Thrust and guns are its own again; held evasion
    and fuel leaking a round's worth go."""
    fight = _fight(table)
    _no_space_roll(table)
    fight["round"] += 1
    said = [f"Round {fight['round']} begins, in the same order."]
    for s in fight["ships"]:
        s["thrust_left"] = thrust_now(s)
        s["evade"] = 0
        for w in s["weapons"]:
            w.pop("fired", None)
        if (
            s["id"] == OURS
            and sp.held(_crits(s), "fuel") == 2
            and "fuel" not in (s.get("repaired") or [])
        ):
            said += _fuel(table, "leak")
    _log(table, {"event": "round", "round": fight["round"]})
    return " ".join(said)


def end(table: TravellerTable, summary: str) -> str:
    fight = _fight(table)
    _no_space_roll(table)
    ours = next(s for s in fight["ships"] if s["id"] == OURS)
    _mirror(table, ours)
    table.state["space"] = None
    _log(table, {"event": "end", "text": _text(summary, 500)})
    return "The space fight is over."


def jump_drive_severity(sheet: Mapping[str, Any]) -> int:
    """The j-drive critical the ship sheet carries out of a fight, 0 when whole."""
    crits = sheet.get("crits")
    return sp.held(crits, "j-drive") if isinstance(crits, Mapping) else 0


# ---------- what the sheets say ----------


def space_text(state: Mapping[str, Any], *, gm: bool) -> str:
    fight = state.get("space")
    if not fight:
        return "No space fight is on."
    names = {
        s["seat"]: str((s.get("sheet") or {}).get("name") or s["seat"]) for s in state["seats"]
    }
    by_id = {s["id"]: s for s in fight["ships"]}
    rows = []
    for sid in fight["order"]:
        s = by_id.get(sid)
        if s is None:
            continue
        line = f"- {s['name']} [{s['id']}] initiative {s['initiative']}"
        line += "" if s["id"] == OURS else f", at {s['band']} range"
        line += (
            f": hull {s['hull_now']}/{s['hull']}, armor {armour_now(s)},"
            f" Thrust {s['thrust_left']}/{thrust_now(s)} left"
        )
        if s.get("evade"):
            line += f", {s['evade']} held to evade"
        if s.get("crits"):
            fixed = s.get("repaired") or []
            line += ", criticals " + ", ".join(
                f"{k} {v}{' (jury-rigged)' if k in fixed else ''}" for k, v in s["crits"].items()
            )
        if s.get("locks"):
            line += ", locked on " + ", ".join(by_id[x]["name"] for x in s["locks"] if x in by_id)
        guns = [
            f"{w['name']} {w['damage']} {w['range']}"
            + (f" {w['state']}" if w.get("state") else "")
            + (" fired" if w.get("fired") else "")
            for w in s["weapons"]
        ]
        if guns and (gm or s["id"] == OURS):
            line += "; weapons " + ", ".join(guns)
        if gm and s["id"] != OURS:
            c = s["crew"]
            line += (
                f"; crew pilot {c['pilot']}, gunner {c['gunner']:+d},"
                f" sensors {c['sensors']:+d}, mechanic {c['mechanic']:+d}"
            )
        if s.get("out"):
            line += f" ({s['out']})"
        rows.append(line)
    posts = "; ".join(
        f"{names.get(seat, seat)} at {p['station']}"
        + (f" ({by_id[OURS]['weapons'][p['weapon']]['name']})" if "weapon" in p else "")
        for seat, p in fight["stations"].items()
    )
    return (
        f"Round {fight['round']}, in initiative order:\n"
        + "\n".join(rows)
        + f"\nStations: {posts or 'nobody'}."
    )


def station_of(state: Mapping[str, Any], seat: str) -> str:
    fight = state.get("space")
    if not fight:
        return ""
    p = fight["stations"].get(seat)
    return p["station"] if p else ""
