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
from dataclasses import dataclass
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
POWER_MAX: Final = 1_000_000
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
    """The Thrust left after criticals, a jury-rigged location's loss given back (p161)."""
    fixed = ship.get("repaired") or []
    back = sum(int(v) for k, v in (ship.get("thrust_from") or {}).items() if k in fixed)
    lost = max(0, int(ship.get("thrust_lost", 0)) - back)
    return max(0, int(ship["thrust"]) - lost)


def gun_state(ship: Mapping[str, Any], gun: Mapping[str, Any]) -> str:
    """A weapon's state as it fights now: a jury-rigged weapon critical puts a disabled or
    baned one back in service; a destroyed one stays so (p161)."""
    state = str(gun.get("state") or "")
    if state in ("bane", "disabled") and "weapon" in (ship.get("repaired") or []):
        return ""
    return state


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
    for key, top in (
        ("hull", HULL_MAX),
        ("thrust", THRUST_MAX),
        ("armour", ARMOUR_MAX),
        ("power", POWER_MAX),
    ):
        if key not in sheet and extra.get(key) is not None:
            low = 1 if key in ("hull", "power") else 0
            adds[key] = _whole(extra[key], f"our_ship {key}", low, top)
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
        "weapons": [_armed(w, str(guns.get(w["name"]) or "")) for w in have.get("weapons") or []],
        "crits": dict(have.get("crits") or {}),
    }
    took = {k: int(v) for k, v in (damage.get("thrust_from") or {}).items() if k in ship["crits"]}
    if took:
        ship["thrust_from"] = took
    if damage.get("power_cut"):
        ship["power_cut"] = int(damage["power_cut"])
    _jury_rigs_back(table, ship)
    if isinstance(have.get("power"), int):
        ship["power"] = int(have["power"])
    if extra.get("tl") is not None:
        ship["tl"] = _rule(sp.tech_level, extra["tl"], "our_ship tl")
    if extra.get("surprised") is True:
        ship["surprised"] = True
    return ship, adds


def _ammo(gun: Mapping[str, Any]) -> int:
    """What a turret has left; a fight saved before magazines were kept reads as full."""
    return int(gun.get("ammo", sp.MAGAZINE.get(sp.weapon_kind(gun), 0)))


def _armed(gun: Mapping[str, Any], state: str = "") -> dict[str, Any]:
    """A weapon as the fight holds it: its state, and a full magazine where it uses one."""
    out = {**gun, "state": state}
    load = sp.MAGAZINE.get(sp.weapon_kind(gun))
    if load:
        out["ammo"] = load
    return out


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
        "weapons": [_armed(w) for w in _rule(sp.weapons, raw.get("weapons") or [])],
        "crits": {},
        "band": _rule(sp.band, str(raw.get("range") or "")).value,
        "progress": 0,
        "heading": "",
    }
    if raw.get("sensors"):
        _rule(sp.sensors_dm, str(raw["sensors"]))
        out["sensors"] = sp.grade_name(str(raw["sensors"]))
    if raw.get("tl") is not None:
        out["tl"] = _rule(sp.tech_level, raw["tl"], f"{name}'s tl")
    if raw.get("power") is not None:
        out["power"] = _whole(raw["power"], f"{name}'s power", 1, POWER_MAX)
    if raw.get("jump") is not None:
        out["jump"] = _whole(raw["jump"], f"{name}'s jump", 0, THRUST_MAX)
    if raw.get("surprised") is True:
        out["surprised"] = True
    out["crew"] = {
        "pilot": _whole(raw.get("pilot", 1), f"{name}'s pilot", 0, SKILL_MAX),
        "gunner": _whole(raw.get("gunner", 1), f"{name}'s gunner DM", SKILL_MIN, DM_MAX),
        "sensors": _whole(raw.get("sensor_op", 0), f"{name}'s sensor_op DM", SKILL_MIN, DM_MAX),
        # Named `mechanic` before the book's Engineer was read for repairs.
        "engineer": _whole(
            raw.get("engineer", raw.get("mechanic", 0)), f"{name}'s engineer DM", SKILL_MIN, DM_MAX
        ),
    }
    if raw.get("tactics") is not None:
        # Its commander's Tactics (naval) check DM, rolled for its initiative (p155).
        out["crew"]["tactics"] = _whole(raw["tactics"], f"{name}'s tactics DM", SKILL_MIN, DM_MAX)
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
        for one in ONE_ONLY:
            if sum(p["station"] == one for p in out.values()) > 1:
                raise TableError(f"There can be only one {one}.")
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
    who = best("electronics (sensors)")
    if who:
        out[who] = {"station": "sensors"}
    if free:
        # The engineer is whoever is the best at any Engineer specialty (p161).
        who = max(
            free,
            key=lambda s: (
                max(_level(table, s, f"engineer ({x})") for x in ENGINEER_SPECS),
                -crew.index(s),
            ),
        )
        free.remove(who)
        out[who] = {"station": "engineer"}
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
    """Start a space fight (Core p155): each ship's initiative is 2D plus its pilot's Pilot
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
        "salvos": [],
        "boardings": [],
        "seq": 0,
    }
    table.state["space"] = fight
    try:
        for s in fight["ships"]:
            s["thrust_left"] = _thrust_for(s, thrust_now(s))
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
    power = []
    for s in fight["ships"]:
        s["power_said"] = _power_note(s)
        power += s["power_said"]
    return (
        f"The space fight is on, round 1. Initiative, first to last: {listed}. Stations: "
        f"{posted or 'nobody'}. Each round: `manoeuvre` (Thrust to close, open or hold for"
        " evasion), then attacks (a missile rack launches a salvo), then actions (sensor lock,"
        " electronic warfare, repairs, reloads, boarding)." + "".join(f" {x}" for x in power)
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
            # no turn yet for the owner to pick dice on. A check, so INT's DM is in it (p155).
            _, parts = table._check_parts(captain, "tactics (naval)", "INT", [])
            got = checks.check(
                d.throw(2, table.rng), [p for p in parts if p.value], Difficulty.AVERAGE
            )
            tactics = got.effect
            _log_roll(table, captain, "Tactics (naval)", got, why="the captain reads the fight")
    elif ship["crew"].get("tactics") is not None:
        got = _engine_check(
            table, ship, "tactics", ship["name"], "Tactics (naval)", Difficulty.AVERAGE
        )
        tactics = got.effect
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
        # Rolled by the rules of the space fight, not called: the referee's pacing skips it.
        "by_rule": True,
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
    """A pilot spends Thrust this round: to close or open the range (p155-156), or held for
    evasive action (p160), each point dodging one attack. Range is one count per pair of ships:
    Thrust both ways adds up, and Thrust against the other's nets against it."""
    ship = _ship(table, ship_id)
    if ship.get("out") and not (_breaking_away(table, ship) and ship.get("broke_by") == OURS):
        raise TableError(f"{ship['name']} is out of the fight.")
    spend = _whole(thrust, "thrust", 1, THRUST_MAX)
    way = str(direction).strip().lower()
    if way not in DIRECTIONS:
        raise TableError("direction is close, open or evade.")
    _surprised(table, ship)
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
    if other.get("out") and not _breaking_away(table, other):
        raise TableError(f"{other['name']} is out of the fight.")
    closer = way == "close"
    rnd = _fight(table)["round"]
    turn = other.get("turn") or {}
    if turn.get("round") != rnd:
        # Where this pair stood as the round began: every ship's Thrust on it this round is
        # netted from there, so who moves first in the order changes nothing (p156).
        held = int(other.get("progress", 0))
        signed = -held if other.get("heading") == "further" else held
        turn = {"round": rnd, "band": other["band"], "signed": signed, "net": 0}
    was = _band(other)
    turn = {**turn, "net": int(turn["net"]) + (spend if closer else -spend)}
    total = int(turn["signed"]) + int(turn["net"])
    moved = _rule(sp.move, sp.band(turn["band"]), 0, abs(total), closer=total >= 0)
    ship["thrust_left"] -= spend
    other["turn"] = turn
    other.update(
        band=moved.band.value,
        progress=moved.progress,
        heading="" if not total else "closer" if total > 0 else "further",
    )
    text = f"{ship['name']} spends {spend} Thrust to {way} the range"
    if moved.escaped:
        other["out"] = "escaped"
        other["broke_by"] = ship["id"]
        if ship["id"] == OURS:
            text += f": it breaks away from {other['name']}, out of the fight"
        else:
            text += f": {other['name']} breaks away and is out of the fight"
    else:
        if other.get("out") == "escaped":
            other.pop("out")
            text += f": {other['name']} is held, still in the fight"
        need = sp.THRUST_TO_MOVE[moved.band] - moved.progress
        toward = {"closer": " in", "further": " out"}.get(other["heading"], "")
        text += (
            f": {other['name']} at {moved.band.value} range ({need} more Thrust{toward} to move"
            " a band)"
        )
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
    if not closer:
        _undock(table, other)
    opened = sp.BANDS.index(moved.band) > sp.BANDS.index(was)
    fled = _flee(table, other, was) if opened or moved.escaped else []
    return " ".join([text + ".", *fled])


def _breaking_away(table: TravellerTable, ship: Mapping[str, Any]) -> bool:
    """A ship that opened past Distant this round: a pursuer later in the order may still net
    its Thrust against the escape (p156)."""
    turn = ship.get("turn") or {}
    return ship.get("out") == "escaped" and turn.get("round") == _fight(table)["round"]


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
    """One weapon fires once this round: a Gunner check, Average (8+), with the range DM, a boon
    on a target the sensors hold locked, and minus the target pilot's skill if it evades. On a
    hit the weapon's dice plus the Effect (and +1 a die for each linked weapon in its turret),
    less armor, come off the hull."""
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
    _surprised(table, ship)
    i = _weapon_index(ship, weapon)
    gun = ship["weapons"][i]
    if gun_state(ship, gun) in ("disabled", "destroyed"):
        raise TableError(f"{ship['name']}'s {gun['name']} is {gun['state']}.")
    if gun.get("fired"):
        raise TableError(f"{ship['name']}'s {gun['name']} has already fired this round.")
    kind = sp.weapon_kind(gun)
    if kind == "sand":
        raise TableError(
            f"The {gun['name']} only defends: ship_action disperse_sand as a laser fires on"
            f" {ship['name']}."
        )
    if kind == "missile" and _ammo(gun) <= 0:
        raise TableError(f"The {gun['name']} is empty: ship_action reload first.")
    at = _between(ship, other)
    if not sp.in_reach(gun["range"], at):
        raise TableError(
            f"{other['name']} is at {at.value} range, beyond the {gun['name']}'s {gun['range']}."
        )
    reach = sp.sensor_reach(_crits(ship), ship.get("repaired") or [])
    if reach is None or sp.BANDS.index(at) > sp.BANDS.index(reach):
        raise TableError(f"{ship['name']}'s damaged sensors cannot see {other['name']}.")
    fought = _dogfight_dms(table, ship, other, gun)
    _powered(ship, gun)
    if kind == "missile":
        return _launch(table, ship, i, other, at, why, gunner)
    extra = list(_dms(dms))
    near = sp.range_dm(at)
    if near is not None:
        extra.insert(0, near)
    # A sensor lock gives every attack on its target a boon (p161).
    boon = other["id"] in ship.get("locks", [])
    gun_dm = sp.weapon_dm(gun)
    if gun_dm is not None:
        extra.append(gun_dm)
    extra += fought
    aided = _aid_dm(table, ship)
    if aided is not None:
        extra.append(aided)
    if _crits(ship).get("computer") and "computer" not in (ship.get("repaired") or []):
        extra.append(DM("damaged computer", -2))
    evading = int(other.get("evade", 0)) > 0
    if evading:
        dodge = sp.evade_dm(_pilot_level(table, other))
        if dodge is not None:
            extra.append(dodge)
    bane = gun_state(ship, gun) == "bane"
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
        _on_duty(table, seat, *_gun_posts(gun))
        # Checked before the gun is spent: a refused call changes nothing. The evasion point
        # and the shot are spent before the roll lands, as the hit reads them.
        table._crew_seat(seat)
        if table.out(seat):
            raise TableError(f"{table._name(seat)} is out of the action.")
        _spend(gun, other, evading)
        # The target's sand is put up as the shot is called, and put back if the call is
        # refused, so a retry doesn't find it spent.
        was_up = other.get("sand")
        guns_were = [(w, w.get("fired"), w.get("ammo")) for w in other["weapons"]]
        info["sand"] = _sand(table, ship, gun, other)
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
            other["sand"] = was_up
            for w, fired, ammo in guns_were:
                for key, value in (("fired", fired), ("ammo", ammo)):
                    if value is None:
                        w.pop(key, None)
                    else:
                        w[key] = value
            raise
    _spend(gun, other, evading)
    sand = _sand(table, ship, gun, other)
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
        said.append(_hit(table, ship, gun, other, got, sand=sand))
    return " ".join(said)


def _spend(gun: dict[str, Any], other: dict[str, Any], evading: bool) -> None:
    gun["fired"] = True
    if evading:
        other["evade"] -= 1


def _gun_posts(gun: Mapping[str, Any]) -> tuple[str, ...]:
    # A pilot may fire a fixed mount (p156).
    return ("gunner", "pilot") if gun.get("mount") == "fixed" else ("gunner",)


def _on_duty(table: TravellerTable, seat: str, *stations: str) -> None:
    """A Traveller acts from the duty they hold (p154): someone changing duty does nothing
    else that round, and the new one is theirs from the next (p161)."""
    fight = _fight(table)
    moving = (fight.get("reassign") or {}).get(seat)
    if moving is not None:
        raise TableError(
            f"{table._name(seat)} is moving to {moving['station']} this round and does nothing"
            " else until the next."
        )
    post = fight["stations"].get(seat) or {}
    if stations and post.get("station") not in stations:
        held = post.get("station") or "no duty"
        raise TableError(
            f"{table._name(seat)} is at {held}, not {' or '.join(stations)}: ship_action"
            " reassign moves them, taking effect next round."
        )


def _gunner_for(table: TravellerTable, weapon: int) -> str:
    posts = _fight(table)["stations"]
    for want in (lambda p: p.get("weapon") == weapon, lambda p: "weapon" not in p):
        for seat, p in posts.items():
            if p["station"] == "gunner" and want(p) and not table.out(seat):
                return seat
    raise TableError("Nobody is at that gun: name the crew member firing it in gunner.")


# ---------- missiles ----------


def _next_id(fight: dict[str, Any], prefix: str) -> str:
    fight["seq"] = int(fight.get("seq") or 0) + 1
    return f"{prefix}{fight['seq']}"


def _salvos(table: TravellerTable) -> list[dict[str, Any]]:
    return _fight(table).setdefault("salvos", [])


def _salvo(table: TravellerTable, salvo_id: Any) -> dict[str, Any]:
    key = str(salvo_id or "").strip().lower()
    for v in _salvos(table):
        if v["id"] == key:
            return v
    listed = ", ".join(_salvo_line(table, v) for v in _salvos(table)) or "none"
    raise TableError(f"There is no missile salvo {salvo_id!r}. Salvos in flight: {listed}.")


def _salvo_line(table: TravellerTable, v: Mapping[str, Any]) -> str:
    names = {s["id"]: s["name"] for s in _fight(table)["ships"]}
    when = "striking now" if v["rounds"] <= 0 else f"{v['rounds']} round(s) out"
    n = int(v["missiles"])
    return (
        f"{v['id']} ({n} missile{'s' if n != 1 else ''} from {names.get(v['ship'], v['ship'])}"
        f" at {names.get(v['target'], v['target'])}, {when})"
    )


def _launch(
    table: TravellerTable,
    ship: dict[str, Any],
    i: int,
    other: dict[str, Any],
    at: sp.Band,
    why: str,
    gunner: str | None,
) -> str:
    """A missile rack launches (p161): no roll now. Every missile one ship launches at one
    target in a round, of one kind, flies as one salvo, which strikes in this attack step at
    Medium or nearer and after the Missile Flight table's rounds further out."""
    gun = ship["weapons"][i]
    if ship["id"] == OURS:
        seat = gunner or _gunner_for(table, i)
        _on_duty(table, seat, *_gun_posts(gun))
        table._crew_seat(seat)
        if table.out(seat):
            raise TableError(f"{table._name(seat)} is out of the action.")
    fight = _fight(table)
    gun["fired"] = True
    # Each rack in a double or triple turret launches its own missile, from the turret's one
    # magazine (p157-158).
    fired = min(_ammo(gun), int(gun.get("count") or 1))
    gun["ammo"] = _ammo(gun) - fired
    tl = max(int(gun.get("tl") or sp.MISSILE_TL), int(ship.get("tl") or 0))
    smart = sp.smart_dm(tl, other.get("tl")) if sp.keeps_smart(at) else 0
    for v in _salvos(table):
        if (
            v["ship"] == ship["id"]
            and v["target"] == other["id"]
            and v["round"] == fight["round"]
            and v["damage"] == gun["damage"]
            and v["smart"] == smart
        ):
            v["missiles"] += fired
            break
    else:
        v = {
            "id": _next_id(fight, "m"),
            "ship": ship["id"],
            "target": other["id"],
            "missiles": fired,
            "damage": gun["damage"],
            "launched": at.value,
            "round": fight["round"],
            "rounds": sp.flight(at),
            "flown": 0,
            "smart": smart,
            "distant": at is sp.Band.DISTANT,
        }
        _salvos(table).append(v)
    _log(
        table,
        {
            "event": "launch",
            "ship": ship["id"],
            "target": other["id"],
            "weapon": gun["name"],
            "salvo": v["id"],
            "missiles": v["missiles"],
            "rounds": v["rounds"],
            "text": _text(why),
        },
    )
    left = f"{gun['ammo']} left in the rack"
    if v["rounds"] <= 0:
        return (
            f"{ship['name']}'s {gun['name']} launches ({left}): salvo {_salvo_line(table, v)}."
            f" Point defense and electronic warfare first, then salvo_impact {v['id']}."
        )
    return f"{ship['name']}'s {gun['name']} launches ({left}): salvo {_salvo_line(table, v)}."


def impact(table: TravellerTable, salvo_id: Any) -> str:
    """A salvo strikes (p162): 2D with DM+1 a missile left in it in place of any Gunner skill,
    its Smart DM, DM-6 if launched at Distant, a boon if the launching ship holds a sensor
    lock on the target, and the target's evasion. On a hit one missile's damage less armor
    comes off the hull, multiplied by the Effect."""
    _no_space_roll(table)
    v = _salvo(table, salvo_id)
    if v["rounds"] > 0:
        raise TableError(f"Salvo {v['id']} is still {v['rounds']} round(s) out.")
    _salvos(table).remove(v)
    by_id = {s["id"]: s for s in _fight(table)["ships"]}
    other = by_id.get(v["target"])
    launcher = by_id.get(v["ship"])
    if other is None or other.get("out"):
        _log(table, {"event": "inert", "salvo": v["id"], "target": v["target"]})
        return f"Salvo {v['id']} has no target left; its missiles go inert."
    extra = _rule(sp.salvo_dms, int(v["missiles"]), smart=int(v["smart"]), distant=v["distant"])
    if int(other.get("evade", 0)) > 0:
        other["evade"] -= 1
        dodge = sp.evade_dm(_pilot_level(table, other))
        if dodge is not None:
            extra.append(dodge)
    boon = launcher is not None and other["id"] in (launcher.get("locks") or [])
    got = checks.check(
        d.throw(checks.dice_needed(boon=boon, bane=False), table.rng),
        extra,
        Difficulty.AVERAGE,
        boon=boon,
    )
    label = f"Salvo {v['id']} from {launcher['name'] if launcher else v['ship']}"
    entry = {
        "t": "roll",
        "seat": "gm",
        "roll": "attack",
        "who": label,
        "difficulty": Difficulty.AVERAGE.label,
        "target_id": other["id"],
        "target_name": other["name"],
        **got.to_dict(),
        "why": f"{v['missiles']} missile(s) strike",
        "picked_by": "engine",
    }
    table._add(entry)
    table.roll_log.append({k: v2 for k, v2 in entry.items() if k != "t"})
    if not got.succeeded:
        _log(
            table,
            {"event": "impact", "salvo": v["id"], "target": other["id"], "points": 0,
             "hit": False},
        )  # fmt: skip
        return f"{label} misses {other['name']} (Effect {got.effect:+d}); the missiles are spent."
    expr = d.parse(str(v["damage"]))
    found = _rule(
        sp.salvo_hit,
        str(v["damage"]),
        d.throw(expr.faces_needed, table.rng),
        got,
        armour_now(other),
    )
    _log(
        table,
        {
            "event": "impact",
            "salvo": v["id"],
            "ship": v["ship"],
            "target": other["id"],
            "dice": list(found.rolled.dice),
            "expr": found.rolled.expr,
            "effect": found.effect,
            "armour": found.armour,
            "points": found.points,
            "hit": True,
        },
    )
    said = [
        f"{label} hits {other['name']} (Effect {got.effect:+d}): ({found.rolled.total} − armor"
        f" {found.armour}) × {max(1, found.effect)} = {found.points} hull."
    ]
    said += _hull(table, other, found.points)
    if found.critical and not other.get("out"):
        said += _critical(table, other, sp.severity(found.points))
    return " ".join(s for s in said if s)


def _missiles_lost(table: TravellerTable, v: dict[str, Any], lost: int, how: str) -> str:
    v["missiles"] = max(0, int(v["missiles"]) - max(0, lost))
    _log(
        table,
        {"event": how, "salvo": v["id"], "target": v["target"], "lost": lost,
         "missiles": v["missiles"]},
    )  # fmt: skip
    if v["missiles"] <= 0:
        _salvos(table).remove(v)
        return f"Salvo {v['id']} is gone."
    return f"Salvo {v['id']} has {v['missiles']} missile(s) left."


def _flee(table: TravellerTable, other: Mapping[str, Any], was: sp.Band) -> list[str]:
    """Opening the range from a salvo's target buys time (p162): each salvo between the two
    ships flies the Missile Flight table's extra rounds for the new band, and one that would
    pass its 10 rounds of fuel goes inert."""
    now = sp.band(other["band"])
    said = []
    for v in list(_salvos(table)):
        if {v["ship"], v["target"]} != {OURS, other["id"]}:
            continue
        # A ship breaking away may yet be held by a pursuer later in the order (p156), so its
        # salvos stay in flight: next_round drops those at a ship still out when it ends.
        if other.get("out") and not _breaking_away(table, other):
            if v["target"] != other["id"]:
                continue
            _salvos(table).remove(v)
            _log(table, {"event": "inert", "salvo": v["id"], "target": v["target"]})
            said.append(f"Salvo {v['id']} loses its target.")
            continue
        v["rounds"] += max(0, sp.flight(now) - sp.flight(was))
        if int(v["flown"]) + int(v["rounds"]) > sp.MISSILE_FUEL_ROUNDS:
            _salvos(table).remove(v)
            _log(table, {"event": "inert", "salvo": v["id"], "target": v["target"]})
            said.append(f"Salvo {v['id']} can't reach its target before its fuel runs out.")
    return said


# ---------- reactions: sand ----------


def _sand(
    table: TravellerTable, ship: Mapping[str, Any], gun: Mapping[str, Any], other: dict[str, Any]
) -> int:
    """The armor sand adds against this laser shot (p160): what the target's gunner put up
    against it, or, for a ship the referee runs, a sandcaster it still has this round, its
    gunner's Gunner (turret) check giving 1D + Effect."""
    if not sp.is_laser(gun):
        return 0
    up = other.get("sand")
    if up and up.get("against") in ("", ship["id"]):
        other["sand"] = None
        return int(up["armour"])
    if other["id"] == OURS or (other.get("surprised") and _fight(table)["round"] == 1):
        return 0
    caster = next(
        (
            w
            for w in other["weapons"]
            if sp.weapon_kind(w) == "sand"
            and not w.get("fired")
            and gun_state(other, w) not in ("disabled", "destroyed")
            and _ammo(w) > 0
            and w["name"] not in (other.get("offline") or [])
        ),
        None,
    )
    if caster is None:
        return 0
    caster["fired"] = True
    caster["ammo"] = _ammo(caster) - 1
    bane = gun_state(other, caster) == "bane"
    got = _engine_check(
        table,
        other,
        "gunner",
        f"{other['name']}'s {caster['name']}",
        "disperse sand",
        Difficulty.AVERAGE,
        bane=bane,
    )
    return _sand_up(table, other, got, against=ship["id"], keep=False, linked=sp.linked(caster))


def _sand_up(
    table: TravellerTable,
    ship: dict[str, Any],
    got: Check,
    *,
    against: str,
    keep: bool,
    linked: int = 0,
) -> int:
    """1D + Effect armor, and +1 for each linked sandcaster past the first (p158)."""
    if not got.succeeded:
        _log(table, {"event": "sand", "ship": ship["id"], "armour": 0})
        return 0
    armour = d.roll("1D", table.rng).total + got.effect + linked
    _log(table, {"event": "sand", "ship": ship["id"], "armour": armour})
    if keep:
        ship["sand"] = {"against": against, "armour": armour}
    return armour


def _engine_check(
    table: TravellerTable,
    ship: Mapping[str, Any],
    crew: str,
    who: str,
    label: str,
    target: Difficulty,
    *,
    dms: list[DM] | None = None,
    bane: bool = False,
) -> Check:
    """A check by a crew the referee runs, on the engine's dice, logged as any other."""
    own = _crew_dm(ship, crew) if crew else 0
    parts = [DM(f"{ship['name']}'s crew", own), *(dms or [])]
    got = checks.check(
        d.throw(checks.dice_needed(boon=False, bane=bane), table.rng),
        [p for p in parts if p.value],
        target,
        bane=bane,
    )
    entry = {
        "t": "roll",
        "seat": "gm",
        "roll": "check",
        "who": who,
        "skill": label,
        "characteristic": None,
        "difficulty": target.label,
        **got.to_dict(),
        "picked_by": "engine",
    }
    table._add(entry)
    table.roll_log.append({k: v for k, v in entry.items() if k != "t"})
    return got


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
            gun = ship["weapons"][int(info["weapon"])]
            return _hit(table, ship, gun, other, got, sand=int(info.get("sand") or 0))
        return ""
    if kind == "lock":
        if got.succeeded:
            ship = _ship(table, info["ship"])
            _lock(table, ship, _ship(table, info["target"]))
        return ""
    if kind == "repair" and got.succeeded:
        _repaired(table, _ship(table, info["ship"]), str(info["location"]))
    if kind == "point_defence":
        return _shot_down(table, _salvo(table, info["salvo"]), got)
    if kind == "jam_missiles":
        return _jammed(table, _salvo(table, info["salvo"]), got)
    if kind == "sand" and info.get("boarding"):
        found = _boarding(table, info["boarding"])
        return _sand_boarders(table, found, got) if found else ""
    if kind == "sand":
        ship = _ship(table, info["ship"])
        caster = ship["weapons"][int(info["weapon"])] if "weapon" in info else {}
        armour = _sand_up(
            table,
            ship,
            got,
            against=str(info.get("against") or ""),
            keep=True,
            linked=sp.linked(caster),
        )
        return f"Sand adds {armour} armor against the next laser." if armour else ""
    if kind in ("break_lock", "jam_comms"):
        return _contest(table, _ship(table, info["ship"]), _ship(table, info["target"]), kind, got)
    if kind == "dogfight":
        return _dogfought(table, info, got)
    if kind == "dock":
        return _docking(table, info, got)
    if kind == "overload":
        return _overloaded(table, _ship(table, info["ship"]), str(info["system"]), got)
    if kind == "leadership":
        return _led(table, _ship(table, info["ship"]), got)
    if kind == "aid":
        return _aided(table, _ship(table, info["ship"]), got)
    if kind == "offline":
        return _offlined(table, _ship(table, info["ship"]), list(info["systems"]), got)
    return ""


# ---------- damage and criticals ----------


def _hit(
    table: TravellerTable,
    ship: Mapping[str, Any],
    gun: Mapping[str, Any],
    other: dict[str, Any],
    got: Check,
    *,
    sand: int = 0,
) -> str:
    expr = d.parse(str(gun["damage"]))
    faces = d.throw(expr.faces_needed, table.rng)
    found = _rule(
        sp.hit,
        str(gun["damage"]),
        faces,
        got,
        armour_now(other) + sand,
        linked=sp.linked_damage(gun),
    )
    shield = f" (sand {sand})" if sand else ""
    twins = f" + linked {found.linked}" if found.linked else ""
    said = [
        f"{gun['name']} hits {other['name']} for {found.rolled.total} + Effect {found.effect}"
        f"{twins} − armor {found.armour}{shield} = {found.points} hull."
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
            **({"sand": sand} if sand else {}),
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
    """A location rolled on 2D, again while it names one the ship doesn't have (p158)."""
    lacks = _lacks(table, ship)
    loc = sp.location(d.throw(2, table.rng))
    for _ in range(REROLLS_MAX):
        if loc not in lacks:
            break
        loc = sp.location(d.throw(2, table.rng))
    return _critical_at(table, ship, loc, severity)


# Enough re-rolls that a ship lacking three of eleven locations all but never runs out.
REROLLS_MAX: Final = 50


def _lacks(table: TravellerTable, ship: Mapping[str, Any]) -> set[str]:
    """The critical locations a ship doesn't have: no weapons, and, for the crew's ship as
    its sheet gives it or another whose `jump` the referee gave as 0, no jump drive; the crew's
    with no cargo hold."""
    out = set() if ship["weapons"] else {"weapon"}
    sheet = table.state.get("ship") or {} if ship["id"] == OURS else ship
    if sheet.get("jump") == 0:
        out.add("j-drive")
    if ship["id"] == OURS and sheet.get("cargo") == 0:
        out.add("cargo")
    return out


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
    # A new hit to a location being worked on starts the repair over, with no DM earned (p161).
    for key in ("repair_work", "repaired_until"):
        if loc in (ship.get(key) or {}):
            ship[key] = {k: v for k, v in ship[key].items() if k != loc}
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
    before = int(ship.get("thrust_lost", 0))
    if step.thrust == sp.THRUST_ZERO:
        ship["thrust_lost"] = int(ship["thrust"])
    elif step.thrust:
        ship["thrust_lost"] = min(int(ship["thrust"]), before - step.thrust)
    if step.thrust:
        # Kept by location, so a jury-rig there gives back only what it took.
        took = dict(ship.get("thrust_from") or {})
        took[step.location] = int(took.get(step.location, 0)) + ship["thrust_lost"] - before
        ship["thrust_from"] = took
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
        # Thrust by location goes on the sheet too, so a jury-rig in a later fight gives
        # back what a location took before it.
        took = {k: int(v) for k, v in (ship.get("thrust_from") or {}).items() if v}
        damage = {
            k: v
            for k, v in (
                ("thrust_lost", int(ship.get("thrust_lost") or 0)),
                ("thrust_from", took),
                ("armour_lost", int(ship.get("armour_lost") or 0)),
                ("power_cut", int(ship.get("power_cut") or 0)),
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
    ours["thrust_from"] = {
        k: int(v) for k, v in (damage.get("thrust_from") or {}).items() if k in ours["crits"]
    }
    if damage.get("power_cut"):
        ours["power_cut"] = int(damage["power_cut"])
    else:
        ours.pop("power_cut", None)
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
    weapon: Any = None,
    edges: Any = None,
    thrust: Any = None,
    willing: Any = False,
    party: Any = None,
    systems: Any = None,
) -> str:
    """A crew action in the actions step: a sensor lock on a ship (Electronics (sensors),
    Average, with the sensors' grade DM) or a jury-rig of a damaged system (Engineer, Average,
    INT or EDU, at DM minus its Severity and DM+1 for each round already spent on it), which
    sets its effects aside, bar hull damage and what was destroyed, for 1D hours; or one
    of the rest `_ACTIONS` names (p160-163): the gunners' reactions, electronic warfare,
    reloading and boarding."""
    from jbrain.rpg.traveller.play import _dms

    ship = _ship(table, ship_id)
    if ship.get("out"):
        raise TableError(f"{ship['name']} is out of the fight.")
    if table.pending is not None and table.pending["type"] == "roll":
        raise TableError("A roll is already waiting; let it land first.")
    _surprised(table, ship)
    kind = str(what).strip().lower().replace(" ", "_").replace("-", "_")
    kind = _ACTION_ALIASES.get(kind, kind)
    extra = list(_dms(dms))
    was_work = ship.get("repair_work")
    if kind in _ACTIONS:
        return _ACTIONS[kind](
            table,
            ship,
            _Ask(
                target=target,
                seat=seat,
                weapon=weapon,
                edges=edges,
                why=_text(why),
                dms=extra,
                thrust=thrust,
                willing=willing is True,
                party=party,
                systems=systems,
            ),
        )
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
        station, base = "sensors", "sensors"
    elif kind == "repair":
        loc = sp.location_named(str(location or "")) or str(location or "")
        sev = sp.held(_crits(ship), loc)
        if not sev:
            have = ", ".join(_crits(ship)) or "nothing"
            raise TableError(f"{ship['name']} has no critical at {location!r}; damaged: {have}.")
        if not sp.repairable(loc, sev):
            raise TableError(
                f"The {loc} at Severity {sev} is hull damage or destroyed: a jury-rig can't"
                " mend it, only a yard once the ship is out of the fight."
            )
        if loc in (ship.get("repaired") or []):
            raise TableError(f"The {loc} is already jury-rigged.")
        work = dict(ship.get("repair_work") or {})
        done = work.get(loc) or {}
        rnd = _fight(table)["round"]
        if done.get("round") == rnd:
            raise TableError(f"The {loc} has already been worked on this round.")
        rounds = int(done.get("rounds") or 0)
        more = sp.repair_work_dm(rounds)
        extra = [sp.repair_dm(sev), *([more] if more else []), *extra]
        info = {"kind": "repair", "ship": ship["id"], "location": loc}
        label = f"jury-rig the {loc}"
        station, base = "engineer", "engineer"
        # The round's work counts toward the next try whether or not this one takes (p161).
        work[loc] = {"round": rnd, "rounds": rounds + 1}
        ship["repair_work"] = work
    else:
        raise TableError(f"action is one of sensor_lock, repair, {', '.join(_ACTIONS)}.")
    if ship["id"] == OURS:
        return _undo_on_refusal(
            lambda: _crew_acts(table, seat, station, kind, label, why, extra, info),
            lambda: ship.update(repair_work=was_work),
        )
    parts = [DM(f"{ship['name']}'s crew", _crew_dm(ship, base)), *extra]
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


def _crew_acts(
    table: TravellerTable,
    seat: str | None,
    station: str,
    kind: str,
    label: str,
    why: str,
    extra: list[DM],
    info: dict[str, Any],
) -> str:
    who = seat or _post(table, station)
    if not who:
        raise TableError(f"Nobody is at {station}: name the crew member in seat.")
    _on_duty(table, who, station)
    skill, char = _engineer(table, who) if kind == "repair" else ("electronics (sensors)", "INT")
    return table.call_for_check(
        who, skill, char, Difficulty.AVERAGE, f"{label}: {_text(why)}", dms=extra, space=info
    )


@dataclass(frozen=True)
class _Ask:
    target: str | None
    seat: str | None
    weapon: Any
    edges: Any
    why: str
    dms: list[DM]
    thrust: Any = None
    willing: bool = False
    party: Any = None
    systems: Any = None


def _roll(
    table: TravellerTable,
    ship: dict[str, Any],
    ask: _Ask,
    info: dict[str, Any],
    *,
    station: str,
    skill: str,
    char: str,
    label: str,
    target: Difficulty = Difficulty.AVERAGE,
    dms: list[DM] | None = None,
    crew: str,
    bane: bool = False,
    seat: str | None = None,
) -> str | Check:
    """Who rolls an action's check: a crew member (the owner picks his dice; the result lands
    through `landed`), or, for a ship the referee runs, the engine, whose Check comes back."""
    extra = [*(dms or []), *ask.dms]
    if ship["id"] == OURS:
        who = seat or ask.seat or _post(table, station)
        if who:
            _on_duty(table, who, station)
        if not who:
            raise TableError(f"Nobody is at {station}: name the crew member in seat.")
        return table.call_for_check(
            who,
            skill,
            char,
            target,
            f"{label}: {ask.why}",
            dms=extra,
            bane=bane,
            space=info,
        )
    return _engine_check(table, ship, crew, ship["name"], label, target, dms=extra, bane=bane)


def _sensor_dms(ship: Mapping[str, Any]) -> list[DM]:
    out = [DM(f"{ship['sensors']} sensors", sp.sensors_dm(ship["sensors"]))]
    hurt = sp.sensor_dm(_crits(ship), ship.get("repaired") or [])
    if hurt:
        out.append(hurt)
    return [x for x in out if x.value]


def _gun_for(ship: Mapping[str, Any], ask: _Ask, kind: str) -> int:
    if ask.weapon is None or ask.weapon == "":
        found = [i for i, w in enumerate(ship["weapons"]) if _fits(w, kind)]
        ready = [i for i in found if not ship["weapons"][i].get("fired")]
        if not (ready or found):
            raise TableError(f"{ship['name']} has no weapon for that: name one in weapon.")
        return (ready or found)[0]
    return _weapon_index(ship, ask.weapon)


def _fits(gun: Mapping[str, Any], kind: str) -> bool:
    if kind == "point_defence":
        return sp.is_laser(gun) and gun.get("mount") == "turret"
    return sp.weapon_kind(gun) == kind


def _usable(ship: Mapping[str, Any], gun: Mapping[str, Any]) -> None:
    if gun_state(ship, gun) in ("disabled", "destroyed"):
        raise TableError(f"{ship['name']}'s {gun['name']} is {gun['state']}.")
    if gun.get("fired"):
        raise TableError(f"{ship['name']}'s {gun['name']} has already been used this round.")


def _undo_on_refusal(fn: Any, *undo: Any) -> Any:
    try:
        return fn()
    except TableError:
        for u in undo:
            u()
        raise


def _point_defence(table: TravellerTable, ship: dict[str, Any], ask: _Ask) -> str:
    """A gunner's reaction (p160): a turret laser against a salvo about to strike this ship,
    Gunner (turret), Average; its Effect is the missiles destroyed. The laser cannot also fire
    this round."""
    v = _salvo(table, ask.target)
    if v["target"] != ship["id"]:
        raise TableError("Point defense only meets a salvo aimed at the gunner's own ship.")
    if v["rounds"] > 0:
        raise TableError(f"Salvo {v['id']} is still {v['rounds']} round(s) out: too far to hit.")
    i = _gun_for(ship, ask, "point_defence")
    gun = ship["weapons"][i]
    if not _fits(gun, "point_defence"):
        raise TableError("Point defense takes a turret-mounted laser, beam or pulse.")
    _usable(ship, gun)
    _powered(ship, gun)
    seat = None
    if ship["id"] == OURS:
        seat = ask.seat or _gunner_for(table, i)
    gun["fired"] = True
    got = _undo_on_refusal(
        lambda: _roll(
            table,
            ship,
            ask,
            {"kind": "point_defence", "ship": ship["id"], "salvo": v["id"]},
            station="gunner",
            skill=sp.gunner_skill(gun["mount"]),
            char="DEX",
            label=f"point defense with the {gun['name']} against salvo {v['id']}",
            dms=[x for x in (sp.point_defence_dm(gun),) if x],
            crew="gunner",
            bane=gun_state(ship, gun) == "bane",
            seat=seat,
        ),
        lambda: gun.pop("fired", None),
    )
    return got if isinstance(got, str) else _shot_down(table, v, got)


def _shot_down(table: TravellerTable, v: dict[str, Any], got: Check) -> str:
    if not got.succeeded:
        _log(table, {"event": "point_defence", "salvo": v["id"], "target": v["target"], "lost": 0})
        return "Point defense misses."
    return f"Point defense downs {got.effect}. " + _missiles_lost(
        table, v, got.effect, "point_defence"
    )


def _jam_missiles(table: TravellerTable, ship: dict[str, Any], ask: _Ask) -> str:
    """Electronic warfare against a salvo heading for this ship or another ship of its side
    within Close range (p161-162): Electronics (sensors), Difficult, its Effect the missiles
    misdirected; once a round on each salvo."""
    v = _salvo(table, ask.target)
    if v["target"] != ship["id"] and not _covers(table, ship, v["target"]):
        raise TableError(
            "Electronic warfare here meets a salvo aimed at the operator's ship, or at a ship of"
            " its side within Close range of it."
        )
    rnd = _fight(table)["round"]
    if v.get("jammed") == rnd:
        raise TableError(f"Salvo {v['id']} has already been jammed this round.")
    v["jammed"] = rnd
    got = _undo_on_refusal(
        lambda: _roll(
            table,
            ship,
            ask,
            {"kind": "jam_missiles", "ship": ship["id"], "salvo": v["id"]},
            station="sensors",
            skill="electronics (sensors)",
            char="INT",
            label=f"jam salvo {v['id']}",
            target=sp.JAM_MISSILES,
            dms=_sensor_dms(ship),
            crew="sensors",
        ),
        lambda: v.pop("jammed", None),
    )
    return got if isinstance(got, str) else _jammed(table, v, got)


def _covers(table: TravellerTable, ship: Mapping[str, Any], target_id: str) -> bool:
    """Whether a ship of the same side is surely within Close range (10 km) of this one. Range
    is kept only from the crew's ship, so two of the referee's ships each Adjacent to it (under
    1 km) are the ones known to be that near each other."""
    target = _ship(table, target_id)
    if target["side"] != ship["side"] or target.get("out") or OURS in (ship["id"], target["id"]):
        return False
    return _band(ship) is sp.Band.ADJACENT and _band(target) is sp.Band.ADJACENT


def _jammed(table: TravellerTable, v: dict[str, Any], got: Check) -> str:
    if not got.succeeded or got.effect <= 0:
        _log(table, {"event": "jam", "salvo": v["id"], "target": v["target"], "lost": 0})
        return "The jamming doesn't take."
    return f"Jamming sends {got.effect} astray. " + _missiles_lost(table, v, got.effect, "jam")


def _disperse_sand(table: TravellerTable, ship: dict[str, Any], ask: _Ask) -> str:
    """A gunner's reaction (p160): a turret sandcaster, Gunner (turret), Average, one canister;
    success adds 1D + Effect to the ship's armor against the next laser shot at it this round
    (from `target` only, when named)."""
    against = ""
    boarding = _boarding(table, ask.target)
    if boarding is not None:
        if boarding["target"] != ship["id"]:
            raise TableError("Sand meets boarders coming across to the gunner's own ship.")
        if boarding.get("round") != _fight(table)["round"] or boarding["stage"] != "assault":
            raise TableError("Sand meets boarders as they come across, the round they launch.")
    elif ask.target:
        other = _ship(table, ask.target)
        if other["side"] == ship["side"]:
            raise TableError("Sand is put up against a ship of the other side.")
        against = other["id"]
    i = _gun_for(ship, ask, "sand")
    gun = ship["weapons"][i]
    if sp.weapon_kind(gun) != "sand":
        raise TableError(f"The {gun['name']} is not a sandcaster.")
    _usable(ship, gun)
    _powered(ship, gun)
    if _ammo(gun) <= 0:
        raise TableError(f"The {gun['name']} is out of sand: ship_action reload first.")
    seat = None
    if ship["id"] == OURS:
        seat = ask.seat or _gunner_for(table, i)
    gun["fired"] = True
    gun["ammo"] = _ammo(gun) - 1

    def back() -> None:
        gun.pop("fired", None)
        gun["ammo"] = int(gun["ammo"]) + 1

    got = _undo_on_refusal(
        lambda: _roll(
            table,
            ship,
            ask,
            {
                "kind": "sand",
                "ship": ship["id"],
                "weapon": i,
                "against": against,
                **({"boarding": boarding["id"]} if boarding else {}),
            },
            station="gunner",
            skill=sp.gunner_skill(gun["mount"]),
            char="DEX",
            label=f"disperse sand from the {gun['name']}",
            crew="gunner",
            bane=gun_state(ship, gun) == "bane",
            seat=seat,
        ),
        back,
    )
    if isinstance(got, str):
        return got
    if boarding is not None:
        return _sand_boarders(table, boarding, got)
    armour = _sand_up(table, ship, got, against=against, keep=True, linked=sp.linked(gun))
    return f"Sand adds {armour} armor against the next laser." if armour else "The sand misses."


def _boarding(table: TravellerTable, key: Any) -> dict[str, Any] | None:
    wanted = str(key or "").strip().lower()
    return next((b for b in _fight(table).get("boardings") or [] if b["id"] == wanted), None)


def _sand_boarders(table: TravellerTable, boarding: Mapping[str, Any], got: Check) -> str:
    """Sand directed at boarders as they cross (p160): on a success each of them takes 8D at
    personal scale. The crew's own boarders take it on their sheets; the referee's are a party
    the engine keeps no sheets for, so the referee applies the roll to them."""
    _log(table, {"event": "sand_boarders", "ship": boarding["target"],
                 "target": boarding["ship"], "hit": got.succeeded})  # fmt: skip
    if not got.succeeded:
        return "The sand misses the boarders."
    party = [x for x in boarding.get("party") or [] if not table.out(x)]
    if boarding["ship"] == OURS and party:
        said = []
        for seat in party:
            rolled = d.roll(sp.SAND_BOARDERS, table.rng)
            table._take(
                seat,
                rolled.total,
                armour=None,
                dice=list(rolled.dice),
                dice_total=rolled.total,
                expr=rolled.expr,
                why="sand thrown at the boarders",
            )
            said.append(f"{table._name(seat)} {rolled.total}")
        return "Sand tears into the boarders: " + ", ".join(said) + " damage."
    rolled = d.roll(sp.SAND_BOARDERS, table.rng)
    return (
        f"Sand tears into the boarders: each takes 8D at personal scale (this cast {rolled.total})."
        " Apply it to them, and weigh what is left of the party in the boarding's edges."
    )


def _reload(table: TravellerTable, ship: dict[str, Any], ask: _Ask) -> str:
    """Any Traveller with Gunner reloads a missile rack or sandcaster (p161); it makes no
    attack this round."""
    i = _weapon_index(ship, ask.weapon) if ask.weapon not in (None, "") else None
    if i is None:
        empty = [
            k
            for k, w in enumerate(ship["weapons"])
            if sp.weapon_kind(w) in sp.MAGAZINE and _ammo(w) < sp.MAGAZINE[
                sp.weapon_kind(w)]
        ]  # fmt: skip
        if not empty:
            raise TableError(f"{ship['name']} has nothing to reload.")
        i = empty[0]
    gun = ship["weapons"][i]
    load = sp.MAGAZINE.get(sp.weapon_kind(gun))
    if not load:
        raise TableError(f"The {gun['name']} takes no reloading.")
    _usable(ship, gun)
    if ship["id"] == OURS:
        who = ask.seat or _gunner_for(table, i)
        _on_duty(table, who)
        table._crew_seat(who)
        if table.out(who):
            raise TableError(f"{table._name(who)} is out of the action.")
        if _level(table, who, sp.gunner_skill(gun["mount"])) < 0:
            raise TableError(f"{table._name(who)} has no Gunner skill to reload with.")
    gun["fired"] = True
    gun["ammo"] = load
    _log(table, {"event": "reload", "ship": ship["id"], "weapon": gun["name"]})
    return f"{ship['name']}'s {gun['name']} is reloaded ({load}); it makes no attack this round."


def _break_lock(table: TravellerTable, ship: dict[str, Any], ask: _Ask) -> str:
    """Electronic warfare (p161): opposed Electronics (sensors) against the sensor operator of
    a ship holding a lock on this one; winning breaks the lock."""
    other = _ship(table, str(ask.target or ""))
    if ship["id"] not in (other.get("locks") or []):
        raise TableError(f"{other['name']} holds no sensor lock on {ship['name']}.")
    return _contest_start(table, ship, other, ask, "break_lock")


def _jam_comms(table: TravellerTable, ship: dict[str, Any], ask: _Ask) -> str:
    """Electronic warfare (p161): opposed Electronics (comms) against the target's operator;
    winning jams its communications for the rest of the fight."""
    other = _ship(table, str(ask.target or ""))
    if other["side"] == ship["side"] or other.get("out"):
        raise TableError("Jam a ship of the other side still in the fight.")
    return _contest_start(table, ship, other, ask, "jam_comms")


_EW_SKILL: Final = {"break_lock": "electronics (sensors)", "jam_comms": "electronics (comms)"}


def _contest_start(
    table: TravellerTable, ship: dict[str, Any], other: dict[str, Any], ask: _Ask, kind: str
) -> str:
    got = _roll(
        table,
        ship,
        ask,
        {"kind": kind, "ship": ship["id"], "target": other["id"]},
        station="sensors",
        skill=_EW_SKILL[kind],
        char="INT",
        label=f"{kind.replace('_', ' ')} on {other['name']}",
        dms=_sensor_dms(ship) if kind == "break_lock" else [],
        crew="sensors",
    )
    return got if isinstance(got, str) else _contest(table, ship, other, kind, got)


def _contest(
    table: TravellerTable, ship: dict[str, Any], other: dict[str, Any], kind: str, got: Check
) -> str:
    """The other side's operator answers on the engine's dice: the crew's own, when the
    referee's ship acts against them, from their skill at that station. The acting side must
    beat the other's Effect; a tie leaves things as they were."""
    theirs = _defend(table, other, kind)
    won = got.effect > theirs.effect
    if won and kind == "break_lock":
        other["locks"] = [x for x in other.get("locks") or [] if x != ship["id"]]
    if won and kind == "jam_comms":
        other["jammed"] = True
    _log(
        table,
        {"event": kind, "ship": ship["id"], "target": other["id"], "won": won},
    )
    what = "breaks the lock" if kind == "break_lock" else "jams its comms"
    return (
        f"{ship['name']} (Effect {got.effect:+d}) against {other['name']} (Effect"
        f" {theirs.effect:+d}): " + (f"it {what}." if won else "it fails.")
    )


def _defend(table: TravellerTable, ship: Mapping[str, Any], kind: str) -> Check:
    dms = _sensor_dms(ship) if kind == "break_lock" else []
    if ship["id"] != OURS:
        return _engine_check(
            table, ship, "sensors", ship["name"], "resist " + kind.replace("_", " "),
            Difficulty.AVERAGE, dms=dms,
        )  # fmt: skip
    seat = _post(table, "sensors")
    skill = _EW_SKILL[kind]
    if seat is None:
        parts = [DM(f"nobody on {skill}", -3), *dms]
    else:
        _, parts = table._check_parts(seat, table._skill(skill), "INT", dms)
    got = checks.check(d.throw(2, table.rng), [p for p in parts if p.value], Difficulty.AVERAGE)
    _log_roll(table, seat or "gm", skill, got, why=f"resisting {kind.replace('_', ' ')}")
    return got


# ---------- boarding ----------


def _board(table: TravellerTable, ship: dict[str, Any], ask: _Ask) -> str:
    """A boarding action (p163) from a ship at Adjacent range of its target, in the actions
    step. It is decided after 2D rounds; `edges` gives each side's advantages."""
    other = _ship(table, str(ask.target or ""))
    if other["side"] == ship["side"] or other.get("out"):
        raise TableError("Board a ship of the other side still in the fight.")
    if _between(ship, other) is not sp.Band.ADJACENT:
        raise TableError(f"{other['name']} is not at Adjacent range: close to under 1 km first.")
    fight = _fight(table)
    boardings = fight.setdefault("boardings", [])
    if any(b["ship"] == ship["id"] and b["target"] == other["id"] for b in boardings):
        raise TableError(f"{ship['name']} is already boarding {other['name']}.")
    raw = ask.edges if isinstance(ask.edges, Mapping) else {}
    sides = {}
    for side in ("attacker", "defender"):
        got = raw.get(side) or []
        if not isinstance(got, list) or len(got) > len(sp.BOARDING_DMS) + 1:
            raise TableError(f'edges.{side} is a short list, such as ["armour", "numbers"].')
        dms = _rule(sp.boarding_dms, [str(x) for x in got])
        if side == "attacker" and any(x.value < 0 for x in dms):
            raise TableError("Only the defender can lack marines on duty.")
        sides[side] = [x.source for x in dms]
    party = _party(table, ship, ask)
    counters = fight.setdefault("counters", [])
    counter = f"{ship['id']}>{other['id']}"
    bonus = {"attacker": 0, "defender": 0}
    if counter in counters:
        counters.remove(counter)
        bonus["attacker"] = sp.COUNTER_BOARDING_DM
    rounds = d.roll("2D", table.rng).total
    entry = {
        "id": _next_id(fight, "b"),
        "ship": ship["id"],
        "target": other["id"],
        "edges": sides,
        "dm": bonus,
        "rounds": rounds,
        "stage": "assault",
        "round": fight["round"],
        "party": party,
    }
    boardings.append(entry)
    _log(
        table,
        {"event": "board", "ship": ship["id"], "target": other["id"], "rounds": rounds,
         "text": ask.why},
    )  # fmt: skip
    return (
        f"{ship['name']}'s boarders go across to {other['name']}: decided in {rounds} rounds"
        f" (boarding {entry['id']})."
    )


def _party(table: TravellerTable, ship: Mapping[str, Any], ask: _Ask) -> list[str]:
    """The crew who go across: those named, else everyone at the marine station."""
    if ship["id"] != OURS:
        return []
    named = [ask.party] if isinstance(ask.party, str) and ask.party else ask.party
    named = named if isinstance(named, list) else []
    for seat in named:
        table._crew_seat(str(seat))
    if named:
        return [str(x) for x in named]
    posts = _fight(table)["stations"]
    return [seat for seat, p in posts.items() if p["station"] == "marine"]


def _edges(entry: Mapping[str, Any], side: str) -> list[DM]:
    by_label = {label: value for label, value in sp.BOARDING_DMS.values()}
    by_label["no marines on duty"] = sp.NO_MARINES_DM
    out = [DM(x, by_label[x]) for x in entry["edges"].get(side) or [] if x in by_label]
    bonus = int((entry.get("dm") or {}).get(side) or 0)
    if bonus:
        out.append(DM("pressing the fight", bonus))
    return out


def _boarding_round(table: TravellerTable, entry: dict[str, Any]) -> list[str]:
    """A round passes for a boarding: when its rounds run out it is resolved (p163), both sides
    rolling 2D with their edges, the defender's total taken from the attacker's."""
    fight = _fight(table)
    by_id = {s["id"]: s for s in fight["ships"]}
    attacker, defender = by_id.get(entry["ship"]), by_id.get(entry["target"])
    if attacker is None or defender is None or attacker.get("out") or defender.get("out"):
        fight["boardings"].remove(entry)
        return []
    entry["rounds"] -= 1
    if entry["rounds"] > 0:
        return []
    if entry["stage"] == "pacify":
        fight["boardings"].remove(entry)
        return _captured(table, attacker, defender)
    a = checks.check(d.throw(2, table.rng), _edges(entry, "attacker"), 0)
    b = checks.check(d.throw(2, table.rng), _edges(entry, "defender"), 0)
    for who, got in ((attacker, a), (defender, b)):
        entry_roll = {
            "t": "roll",
            "seat": "gm",
            "roll": "check",
            "who": who["name"],
            "skill": "boarding action",
            "characteristic": None,
            "difficulty": "Opposed",
            **got.to_dict(),
            "picked_by": "engine",
        }
        table._add(entry_roll)
        table.roll_log.append({k: v for k, v in entry_roll.items() if k != "t"})
    row = sp.boarding(a.total - b.total)
    said = [f"Boarding of {defender['name']}: {a.total} against {b.total}. {row.text}"]
    _log(
        table,
        {"event": "boarding", "ship": attacker["id"], "target": defender["id"],
         "margin": row.margin, "outcome": row.outcome, "text": row.text},
    )  # fmt: skip
    if row.hull_dice:
        rolled = d.roll(row.hull_dice, table.rng)
        said.append(f"{rolled.total} damage to {defender['name']}'s hull.")
        said += _hull(table, defender, rolled.total)
    if row.outcome in ("routed", "repelled", "taken") or defender.get("out"):
        fight["boardings"].remove(entry)
    if row.outcome == "routed" and _docked(table, attacker, defender):
        fight.setdefault("counters", []).append(f"{defender['id']}>{attacker['id']}")
    elif row.outcome == "taken" and not defender.get("out"):
        said += _captured(table, attacker, defender)
    elif row.again and entry in fight["boardings"]:
        entry["rounds"] = d.roll(row.again, table.rng).total
        entry["dm"] = {"attacker": 0, "defender": 0}
        if row.dm_side:
            entry["dm"][row.dm_side] = sp.FIGHTING_ON_DM
        if row.outcome == "taking":
            entry["stage"] = "pacify"
            said.append(f"Pacified in {entry['rounds']} rounds.")
        else:
            said.append(f"Decided again in {entry['rounds']} rounds.")
    return said


def _captured(
    table: TravellerTable, attacker: Mapping[str, Any], defender: dict[str, Any]
) -> list[str]:
    defender["out"] = "taken" if defender["id"] == OURS else "captured"
    _log(table, {"event": "captured", "ship": defender["id"], "target": attacker["id"]})
    if defender["id"] == OURS:
        return [f"{attacker['name']}'s boarders hold the crew's ship."]
    return [f"{defender['name']} is in {attacker['name']}'s hands."]


_ACTIONS: Final = {
    "point_defence": _point_defence,
    "disperse_sand": _disperse_sand,
    "jam_missiles": _jam_missiles,
    "break_lock": _break_lock,
    "jam_comms": _jam_comms,
    "reload": _reload,
    "board": _board,
    "dogfight": lambda t, s, a: _dogfight(t, s, a),
    "dock": lambda t, s, a: _dock(t, s, a),
    "overload_drive": lambda t, s, a: _overload(t, s, a, "m-drive"),
    "overload_plant": lambda t, s, a: _overload(t, s, a, "power plant"),
    "leadership": lambda t, s, a: _leadership(t, s, a),
    "aid_gunners": lambda t, s, a: _aid_gunners(t, s, a),
    "offline_system": lambda t, s, a: _offline(t, s, a),
    "online_system": lambda t, s, a: _online(t, s, a),
    "reassign": lambda t, s, a: _reassign(t, s, a),
}
_ACTION_ALIASES: Final = {
    "point_defense": "point_defence",
    "sand": "disperse_sand",
    "sandcaster": "disperse_sand",
    "electronic_warfare": "jam_missiles",
    "boarding": "board",
    "boarding_action": "board",
    "docking": "dock",
    "improve_initiative": "leadership",
    "overload_m_drive": "overload_drive",
    "overload_power": "overload_plant",
    "offline": "offline_system",
    "online": "online_system",
    "aid": "aid_gunners",
    "reassignment": "reassign",
    "change_duty": "reassign",
}


# ---------- dogfights and docking (p156, p162-163) ----------


def _pair(a: Mapping[str, Any], b: Mapping[str, Any]) -> str:
    return "|".join(sorted((a["id"], b["id"])))


def _sides(table: TravellerTable, ship: dict[str, Any], ask: _Ask) -> dict[str, Any]:
    """The crew's ship and the referee's in a two-ship contest, whichever of them acts."""
    other = _ship(table, str(ask.target or ""))
    if other["side"] == ship["side"] or other.get("out"):
        raise TableError("Name a ship of the other side still in the fight.")
    ours, theirs = (ship, other) if ship["id"] == OURS else (other, ship)
    return {"ours": ours, "theirs": theirs, "actor": ship, "other": other}


def _dogfight_now(
    table: TravellerTable, a: Mapping[str, Any], b: Mapping[str, Any]
) -> dict[str, Any] | None:
    fight = _fight(table)
    key = _pair(a, b)
    return next(
        (
            r
            for r in fight.get("dogfights") or []
            if r["pair"] == key and r["round"] == fight["round"]
        ),
        None,
    )


def _dogfight(table: TravellerTable, ship: dict[str, Any], ask: _Ask) -> str:
    """A dogfight round (p162-163), for ships within Close range: opposed Pilot checks, each
    with its tonnage DMs and the Thrust put into it: the crew's ship puts in `thrust` (the
    players' choice), the referee's ship all it has left. The winner gains DM+2 on all its
    attacks this round and the loser DM-2; a draw keeps both ships' fixed mounts off each
    other. It opens the round, so it is refused once either ship has fired."""
    side = _sides(table, ship, ask)
    ours, theirs = side["ours"], side["theirs"]
    if sp.BANDS.index(_band(theirs)) > sp.BANDS.index(sp.Band.CLOSE):
        raise TableError(f"{theirs['name']} is at {theirs['band']} range: dogfights are in Close.")
    if _dogfight_now(table, ours, theirs):
        raise TableError("These two have already dogfought this round.")
    if any(w.get("fired") for s_ in (ours, theirs) for w in s_["weapons"]):
        raise TableError("A dogfight opens the round, before either ship fires.")
    put = 0 if ask.thrust in (None, "") else _whole(ask.thrust, "thrust", 0, THRUST_MAX)
    if put > int(ours["thrust_left"]):
        raise TableError(f"{ours['name']} has only {ours['thrust_left']} Thrust left this round.")
    fight = _fight(table)
    last = next(
        (
            r
            for r in fight.get("dogfights") or []
            if r["pair"] == _pair(ours, theirs) and r["round"] == fight["round"] - 1
        ),
        None,
    )
    thrusts = {OURS: put, theirs["id"]: int(theirs["thrust_left"])}
    # The enemies in the dogfight: those the crew has already dogfought this round, and this one.
    crowd = len(
        {theirs["id"]}
        | {
            r["pair"].replace(OURS, "").strip("|")
            for r in fight.get("dogfights") or []
            if r["round"] == fight["round"] and OURS in r["pair"].split("|")
        }
    )

    def dms(who: Mapping[str, Any]) -> list[DM]:
        lead = int(last["margin"]) if last and last["winner"] == who["id"] else 0
        out = sp.dogfight_dms(
            _tons(who.get("tons")),
            others=max(0, crowd - 1) if who["id"] == OURS else 0,
            thrust=thrusts[who["id"]],
            lead=lead,
        )
        return [*out, *_helm_dms(who)]

    spent = dict(thrusts)
    for s_ in (ours, theirs):
        s_["thrust_left"] = int(s_["thrust_left"]) - spent[s_["id"]]

    def back() -> None:
        for s_ in (ours, theirs):
            s_["thrust_left"] = int(s_["thrust_left"]) + spent[s_["id"]]

    acting = ship["id"] == OURS
    npc_dms = [*dms(theirs), *([] if acting else ask.dms)]
    info = {
        "kind": "dogfight",
        "npc": theirs["id"],
        "npc_dms": [[x.source, x.value] for x in npc_dms],
    }
    got = _undo_on_refusal(
        lambda: table.call_for_check(
            _pilot_seat(table, ask),
            sp.pilot_skill(ours.get("tons")),
            "DEX",
            Difficulty.AVERAGE,
            f"dogfight with {theirs['name']}: {ask.why}",
            dms=[*dms(ours), *(ask.dms if acting else [])],
            space=info,
        ),
        back,
    )
    return str(got)


def _pilot_seat(table: TravellerTable, ask: _Ask) -> str:
    seat = ask.seat or _post(table, "pilot")
    if seat:
        _on_duty(table, seat, "pilot")
    if not seat:
        raise TableError("Nobody is at the helm: name the crew member flying in seat.")
    return seat


def _npc_pilot(
    table: TravellerTable,
    theirs: Mapping[str, Any],
    label: str,
    raw: Any,
    *,
    bane: bool = False,
    target: Difficulty = Difficulty.AVERAGE,
) -> Check:
    dms = [DM(str(x[0]), int(x[1])) for x in raw or []]
    return _engine_check(table, theirs, "pilot", theirs["name"], label, target, dms=dms, bane=bane)


def _dogfought(table: TravellerTable, info: Mapping[str, Any], got: Check) -> str:
    """The crew's pilot has rolled; the other pilot answers on the engine's dice."""
    fight = _fight(table)
    ours, theirs = _ship(table, OURS), _ship(table, str(info["npc"]))
    them = _npc_pilot(table, theirs, "dogfight", info.get("npc_dms"))
    margin = got.effect - them.effect
    winner = OURS if margin > 0 else theirs["id"] if margin < 0 else ""
    key = _pair(ours, theirs)
    fight["dogfights"] = [
        r
        for r in fight.get("dogfights") or []
        if r["round"] >= fight["round"] - 1
        and not (r["pair"] == key and r["round"] == fight["round"])
    ]
    fight["dogfights"].append(
        {"pair": key, "round": fight["round"], "winner": winner, "margin": abs(margin)}
    )
    _log(table, {"event": "dogfight", "ship": OURS, "target": theirs["id"], "winner": winner})
    if not winner:
        return "The dogfight is a draw: neither ship's fixed mounts bear on the other."
    who = ours if winner == OURS else theirs
    return (
        f"{who['name']} wins the dogfight by {abs(margin)}: DM+2 on its attacks, DM-2 on"
        " the other's."
    )


def _dogfight_dms(
    table: TravellerTable, ship: Mapping[str, Any], other: Mapping[str, Any], gun: Mapping[str, Any]
) -> list[DM]:
    """A dogfight's result on every attack the ship makes this round (p162-163). Within Close
    range ships dogfight whether or not anyone called it (it is automatic), so a ship of 100
    tons or more takes its DM-6 on every attack there, or in any dogfight it is in."""
    record = _dogfight_now(table, ship, other)
    if record is not None and not record["winner"] and gun.get("mount") == "fixed":
        raise TableError(f"The dogfight was a draw: the {gun['name']}'s fixed mount can't bear.")
    fight = _fight(table)
    mine = [
        r
        for r in fight.get("dogfights") or []
        if r["round"] == fight["round"] and ship["id"] in r["pair"].split("|")
    ]
    close = sp.BANDS.index(_between(ship, other)) <= sp.BANDS.index(sp.Band.CLOSE)
    out = []
    if any(r["winner"] == ship["id"] for r in mine):
        out.append(DM("won the dogfight", sp.DOGFIGHT_WIN_DM))
    elif any(r["winner"] and r["winner"] != ship["id"] for r in mine):
        out.append(DM("lost the dogfight", -sp.DOGFIGHT_WIN_DM))
    if (mine or close) and sp.big_ship(_tons(ship.get("tons"))):
        out.append(DM("too big to dogfight", sp.DOGFIGHT_BIG_DM))
    return out


def _docked(table: TravellerTable, a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    return _pair(a, b) in (_fight(table).get("docked") or [])


def _dock(table: TravellerTable, ship: dict[str, Any], ask: _Ask) -> str:
    """Docking (p156), a combat maneuver for a point of Thrust at Adjacent range: a Routine
    Pilot check (p143), or, when the other ship doesn't want it, opposed Pilot checks with a
    bane on the docking ship. Docked ships can board each other."""
    side = _sides(table, ship, ask)
    ours, theirs = side["ours"], side["theirs"]
    if _band(theirs) is not sp.Band.ADJACENT:
        raise TableError(f"{theirs['name']} is not at Adjacent range: close to under 1 km first.")
    if _docked(table, ours, theirs):
        raise TableError("The two ships are already docked.")
    if int(ship["thrust_left"]) < 1:
        raise TableError(f"{ship['name']} has no Thrust left to dock with.")
    ship["thrust_left"] -= 1

    def back() -> None:
        ship["thrust_left"] += 1

    acting = ship["id"] == OURS
    npc_dms = [*_helm_dms(theirs), *([] if acting else ask.dms)]
    info = {
        "kind": "dock",
        "npc": theirs["id"],
        "actor": ship["id"],
        "willing": ask.willing,
        "npc_dms": [[x.source, x.value] for x in npc_dms],
    }
    if not acting and ask.willing:
        got = _npc_pilot(table, theirs, "dock", info["npc_dms"], target=sp.DOCK)
        return _docking(table, info, got, ours_rolled=False)
    got = _undo_on_refusal(
        lambda: table.call_for_check(
            _pilot_seat(table, ask),
            sp.pilot_skill(ours.get("tons")),
            "DEX",
            sp.DOCK,
            f"{'dock with' if acting else 'keep clear of'} {theirs['name']}: {ask.why}",
            dms=[*_helm_dms(ours), *(ask.dms if acting else [])],
            bane=acting and not ask.willing,
            space=info,
        ),
        back,
    )
    return str(got)


def _helm_dms(ship: Mapping[str, Any]) -> list[DM]:
    hurt = sp.pilot_dm(_crits(ship), ship.get("repaired") or [])
    return [hurt] if hurt else []


def _docking(
    table: TravellerTable, info: Mapping[str, Any], got: Check, *, ours_rolled: bool = True
) -> str:
    fight = _fight(table)
    ours, theirs = _ship(table, OURS), _ship(table, str(info["npc"]))
    acting_ours = info["actor"] == OURS
    if info.get("willing") or not ours_rolled:
        done = got.succeeded
    else:
        # The referee's pilot answers; the crew's roll is the docker's when they act, the
        # one keeping clear when the other ship acts (which docks with a bane).
        them = _npc_pilot(
            table, theirs, "dock", info.get("npc_dms"), bane=not acting_ours, target=sp.DOCK
        )
        docker, clear = (got, them) if acting_ours else (them, got)
        done = docker.succeeded and docker.effect > clear.effect
    _log(table, {"event": "dock", "ship": info["actor"], "target": theirs["id"] if acting_ours
                 else OURS, "done": done})  # fmt: skip
    if not done:
        return "The ships don't dock."
    fight.setdefault("docked", []).append(_pair(ours, theirs))
    return f"{ours['name']} and {theirs['name']} are docked: boarders can cross."


def _undock(table: TravellerTable, other: Mapping[str, Any]) -> None:
    fight = _fight(table)
    key = _pair({"id": OURS}, other)
    if key in (fight.get("docked") or []):
        fight["docked"].remove(key)
        _log(table, {"event": "undock", "ship": OURS, "target": other["id"]})


# ---------- the engineer and the captain (p160) ----------


def _overload(table: TravellerTable, ship: dict[str, Any], ask: _Ask, system: str) -> str:
    """Overloading the M-drive (Thrust +1 next round) or the power plant (+10% power next
    round): Engineer, Difficult, a cumulative DM-2 for each time before; failing at Effect -6
    or worse is a Severity 1 critical to it."""
    tries = dict(ship.get("overloads") or {})
    before = int(tries.get(system, 0))
    spec = "m-drive" if system == "m-drive" else "power"
    dm = sp.overload_dm(before)
    tries[system] = before + 1
    was = ship.get("overloads")
    ship["overloads"] = tries

    def back() -> None:
        ship["overloads"] = was

    got = _undo_on_refusal(
        lambda: _roll(
            table,
            ship,
            ask,
            {"kind": "overload", "ship": ship["id"], "system": system},
            station="engineer",
            skill=f"engineer ({spec})",
            char="INT",
            label=f"overload the {system}",
            target=sp.OVERLOAD,
            dms=[dm] if dm else [],
            crew="engineer",
        ),
        back,
    )
    return got if isinstance(got, str) else _overloaded(table, ship, system, got)


def _overloaded(table: TravellerTable, ship: dict[str, Any], system: str, got: Check) -> str:
    _log(table, {"event": "overload", "ship": ship["id"], "location": system,
                 "done": got.succeeded})  # fmt: skip
    if got.succeeded:
        if system == "m-drive":
            ship["boost"] = 1
            return f"{ship['name']}'s M-drive will give Thrust +1 next round."
        ship["power_boost"] = True
        return f"{ship['name']}'s power plant will give 10% more power next round."
    if got.effect <= sp.OVERLOAD_BREAKS:
        return " ".join(["The overload fails badly."] + _critical_at(table, ship, system, 1))
    return "The overload doesn't take."


def _leadership(table: TravellerTable, ship: dict[str, Any], ask: _Ask) -> str:
    """Improve initiative (p160): the captain's Leadership check, whose Effect, even a
    negative one, is added to the ship's initiative for the next round only. Once a round."""
    rnd = _fight(table)["round"]
    if ship.get("led") == rnd:
        raise TableError(f"{ship['name']}'s captain has already rallied the crew this round.")
    was = ship.get("led")
    ship["led"] = rnd

    def back() -> None:
        ship["led"] = was

    got = _undo_on_refusal(
        lambda: _roll(
            table,
            ship,
            ask,
            {"kind": "leadership", "ship": ship["id"]},
            station="captain",
            skill="leadership",
            char="SOC",
            label="rally the crew",
            crew="",
        ),
        back,
    )
    return got if isinstance(got, str) else _led(table, ship, got)


def _led(table: TravellerTable, ship: dict[str, Any], got: Check) -> str:
    ship["lead_next"] = got.effect
    _log(table, {"event": "leadership", "ship": ship["id"], "effect": got.effect})
    return f"{ship['name']}'s initiative {got.effect:+d} next round."


# ---------- the pilot's aid (p156) ----------


def _aid_gunners(table: TravellerTable, ship: dict[str, Any], ask: _Ask) -> str:
    """Aid Gunners, a combat maneuver for a point of Thrust, once a round: the pilot's Pilot
    check starts a task chain with the gunners, its Effect's chain DM going on each of the
    ship's gunner attacks this round."""
    rnd = _fight(table)["round"]
    if (ship.get("aid") or {}).get("round") == rnd:
        raise TableError(f"{ship['name']}'s pilot is already aiding the gunners this round.")
    if int(ship["thrust_left"]) < 1:
        raise TableError(f"{ship['name']} has no Thrust left to aid its gunners with.")
    ship["thrust_left"] -= 1
    was = ship.get("aid")
    ship["aid"] = {"round": rnd, "dm": 0}

    def back() -> None:
        ship["thrust_left"] += 1
        ship["aid"] = was

    got = _undo_on_refusal(
        lambda: _roll(
            table,
            ship,
            ask,
            {"kind": "aid", "ship": ship["id"]},
            station="pilot",
            skill=sp.pilot_skill(ship.get("tons")),
            char="DEX",
            label="aid the gunners",
            dms=_helm_dms(ship),
            crew="pilot",
        ),
        back,
    )
    return got if isinstance(got, str) else _aided(table, ship, got)


def _aided(table: TravellerTable, ship: dict[str, Any], got: Check) -> str:
    dm = checks.task_chain_dm(got.effect)
    ship["aid"] = {"round": _fight(table)["round"], "dm": dm}
    _log(table, {"event": "aid", "ship": ship["id"], "dm": dm})
    return f"The pilot's line gives {ship['name']}'s gunners DM{dm:+d} this round."


def _aid_dm(table: TravellerTable, ship: Mapping[str, Any]) -> DM | None:
    aid = ship.get("aid") or {}
    if aid.get("round") != _fight(table)["round"] or not aid.get("dm"):
        return None
    return DM("pilot aiding", int(aid["dm"]))


# ---------- power (p143-144, p160) ----------


NON_ESSENTIALS: Final = "non-essentials"


def power_of(ship: Mapping[str, Any]) -> dict[str, int] | None:
    """The ship's Power this round and where it goes, or None when nobody gave its plant's
    Power (the fight then keeps no account of it). Basic systems are fed first (half of
    them with the non-essentials off), then each weapon still online, then the M-drive with
    what is left, a point of Thrust per tenth of the hull's tonnage."""
    power, tons = ship.get("power"), ship.get("tons")
    if not isinstance(power, int) or not isinstance(tons, int) or power <= 0:
        return None
    sev = (
        0 if "power plant" in (ship.get("repaired") or []) else sp.held(_crits(ship), "power plant")
    )
    have = sp.power_now(power, sev, overloaded=bool(ship.get("powered")))
    cut = int(ship.get("power_cut") or 0)
    if cut and "power plant" not in (ship.get("repaired") or []):
        # Poor maintenance's quarter off the plant (p145) stands with, not on top of, a fight's
        # power plant critical: the plant gives the lower of the two.
        whole = sp.power_now(power, 0, overloaded=bool(ship.get("powered")))
        have = min(have, whole * (100 - cut) // 100)
    off = set(ship.get("offline") or [])
    basic = sp.basic_power(tons) // (2 if NON_ESSENTIALS in off else 1)
    guns = sum(
        sp.weapon_power(w)
        for w in ship["weapons"]
        if w["name"] not in off and w.get("state") != "destroyed"
    )
    spare = have - basic - guns
    return {
        "have": have,
        "basic": basic,
        "weapons": guns,
        "thrust": max(0, spare // sp.thrust_power(tons)),
        "short": max(0, -spare),
    }


def _powered(ship: Mapping[str, Any], gun: Mapping[str, Any]) -> None:
    """A weapon taken offline can't fire, and when the plant can't feed basic systems and
    every weapon still online, the ones that draw Power can't either until some go offline."""
    if gun["name"] in (ship.get("offline") or []):
        raise TableError(f"{ship['name']}'s {gun['name']} is offline.")
    budget = power_of(ship)
    if budget and budget["short"] and sp.weapon_power(gun):
        raise TableError(
            f"{ship['name']} has {budget['have']} Power: basic systems take {budget['basic']}"
            f" and its weapons {budget['weapons']}, {budget['short']} short. Take weapons or"
            " non-essentials offline (ship_action offline_system) before firing."
        )


def _thrust_for(ship: Mapping[str, Any], thrust: int) -> int:
    budget = power_of(ship)
    return thrust if budget is None else min(thrust, budget["thrust"])


def _systems(ship: Mapping[str, Any], raw: Any) -> list[str]:
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list) or not raw or len(raw) > WEAPONS_LISTED:
        raise TableError("systems is a list: weapon names, or non-essentials.")
    out: list[str] = []
    for x in raw:
        key = fold(str(x))
        if key in ("non essentials", "non essential", "nonessentials", "nonessential", "basic"):
            name = NON_ESSENTIALS
        else:
            name = ship["weapons"][_weapon_index(ship, x)]["name"]
            if sum(w["name"] == name for w in ship["weapons"]) > 1:
                # Offline state is kept by name, so twins would go off and on together.
                raise TableError(
                    f"{ship['name']} has more than one {name}: they can't be told apart."
                )
        if name not in out:
            out.append(name)
    return out


WEAPONS_LISTED: Final = 13


def _offline(table: TravellerTable, ship: dict[str, Any], ask: _Ask) -> str:
    """Offline System (p160): an Engineer (power) check shuts down any number of systems,
    their Power free from the next round on."""
    systems = _systems(ship, ask.systems)
    got = _roll(
        table,
        ship,
        ask,
        {"kind": "offline", "ship": ship["id"], "systems": systems},
        station="engineer",
        skill="engineer (power)",
        char="EDU",
        label=f"take {', '.join(systems)} offline",
        crew="engineer",
    )
    return got if isinstance(got, str) else _offlined(table, ship, systems, got)


def _offlined(table: TravellerTable, ship: dict[str, Any], systems: list[str], got: Check) -> str:
    _log(table, {"event": "offline", "ship": ship["id"], "systems": systems,
                 "done": got.succeeded})  # fmt: skip
    if not got.succeeded:
        return "The systems stay on."
    ship["going_offline"] = sorted({*(ship.get("going_offline") or []), *systems})
    return f"{', '.join(systems)} go offline from next round."


def _online(table: TravellerTable, ship: dict[str, Any], ask: _Ask) -> str:
    """Bringing offline systems back takes a round (p160): they are back from the next."""
    systems = _systems(ship, ask.systems)
    off = ship.get("offline") or []
    missing = [x for x in systems if x not in off]
    if missing:
        raise TableError(f"{', '.join(missing)} is not offline.")
    ship["coming_online"] = sorted({*(ship.get("coming_online") or []), *systems})
    _log(table, {"event": "online", "ship": ship["id"], "systems": systems})
    return f"{', '.join(systems)} come back online next round."


def _power_round(ship: dict[str, Any]) -> list[str]:
    """What the engineer set in motion last round takes hold."""
    off = set(ship.get("offline") or [])
    off |= set(ship.pop("going_offline", None) or [])
    off -= set(ship.pop("coming_online", None) or [])
    ship["offline"] = sorted(off)
    said = _power_note(ship)
    if said == ship.get("power_said"):
        return []
    ship["power_said"] = said
    return said


def _power_note(ship: Mapping[str, Any]) -> list[str]:
    budget = power_of(ship)
    if budget is None:
        return []
    said = []
    if budget["thrust"] < thrust_now(ship):
        said.append(f"{ship['name']} has Power for only Thrust {budget['thrust']}.")
    if budget["short"]:
        what = "basic systems" if budget["have"] < budget["basic"] else "its weapons"
        said.append(f"{ship['name']} is {budget['short']} Power short for {what}.")
    return said


def jump_power(table: TravellerTable) -> str | None:
    """Why the crew's ship can't jump out of a fight for want of Power, or None. A jump takes
    the drive's draw on top of basic systems and the weapons still online; the M-drive is
    dimmed for it (p144), and the engineer takes the rest offline to make room."""
    fight = table.state.get("space")
    sheet = table.state.get("ship") or {}
    if not fight or not isinstance(sheet.get("jump"), int):
        return None
    ours = next(s for s in fight["ships"] if s["id"] == OURS)
    budget = power_of(ours)
    if budget is None:
        return None
    need = (
        budget["basic"] + budget["weapons"] + sp.drive_power(int(ours["tons"]), int(sheet["jump"]))
    )
    if need <= budget["have"]:
        return None
    return (
        f"The jump needs {need} Power (basic systems, weapons online and the jump drive) and"
        f" the plant gives {budget['have']}: take weapons or non-essentials offline"
        " (ship_action offline_system), or mend the plant."
    )


def _lock(table: TravellerTable, ship: dict[str, Any], other: Mapping[str, Any]) -> None:
    if other["id"] not in ship["locks"]:
        ship["locks"].append(other["id"])
    _log(table, {"event": "lock", "ship": ship["id"], "target": other["id"]})


def _repaired(table: TravellerTable, ship: dict[str, Any], loc: str) -> None:
    """A jury-rig holds for 1D hours (p161), counted in six-minute rounds."""
    hours = d.roll("1D", table.rng).total
    ship["repaired"] = sorted({*(ship.get("repaired") or []), loc})
    ship["repaired_until"] = {
        **(ship.get("repaired_until") or {}),
        loc: _fight(table)["round"] + hours * sp.REPAIR_HOUR_ROUNDS,
    }
    work = dict(ship.get("repair_work") or {})
    work.pop(loc, None)
    ship["repair_work"] = work
    _log(table, {"event": "repair", "ship": ship["id"], "location": loc, "hours": hours})


def _repairs_lapse(ship: dict[str, Any], rnd: int) -> list[str]:
    until = dict(ship.get("repaired_until") or {})
    gone = [loc for loc, last in until.items() if rnd > int(last)]
    if not gone:
        return []
    for loc in gone:
        until.pop(loc)
    ship["repaired_until"] = until
    ship["repaired"] = [x for x in ship.get("repaired") or [] if x not in gone]
    return [f"{ship['name']}'s jury-rigged {', '.join(gone)} gives out."]


def _engineer(table: TravellerTable, seat: str) -> tuple[str, str]:
    """Repair System is an Engineer check, INT or EDU (p161): the Traveller's best Engineer
    specialty, on the better of the two."""
    from jbrain.rpg.traveller.play import skills_of

    held = skills_of(table._sheet(seat))
    skill = max(
        (f"engineer ({x})" for x in ENGINEER_SPECS),
        key=lambda x: held.check_dm(x),
    )
    body = table.body(seat)
    char = "INT" if body.dm("INT") >= body.dm("EDU") else "EDU"
    return skill, char


ENGINEER_SPECS: Final = ("m-drive", "j-drive", "power", "life support")


def _crew_dm(ship: Mapping[str, Any], base: str) -> int:
    """A referee's crew number; a fight saved before the engineer's was named reads `mechanic`."""
    crew = ship["crew"]
    if base == "engineer" and "engineer" not in crew:
        return int(crew.get("mechanic", 0))
    return int(crew.get(base, 0))


# ---------- duties (p154, p161) ----------

# There can only be one pilot and one captain (p154).
ONE_ONLY: Final = ("pilot", "captain")


def _reassign(table: TravellerTable, ship: dict[str, Any], ask: _Ask) -> str:
    """Reassignment (p161): a Traveller changes duty instead of any other action, doing nothing
    else this round and holding the new duty from the next. `target` is the new station, a
    gunner's with its weapon ("gunner: pulse laser")."""
    if ship["id"] != OURS:
        raise TableError("Reassignment is for the crew's own ship; yours act as you say.")
    fight = _fight(table)
    seat = str(ask.seat or "")
    if not seat:
        raise TableError("Name the Traveller changing duty in seat.")
    table._crew_seat(seat)
    if table.out(seat):
        raise TableError(f"{table._name(seat)} is out of the action.")
    _on_duty(table, seat)
    head, _, gun = str(ask.target or "").partition(":")
    station = _rule(sp.station, head)
    entry: dict[str, Any] = {"station": station.value}
    if gun.strip():
        entry["weapon"] = _weapon_index(ship, gun.strip())
    if station.value in ONE_ONLY:
        moving = fight.get("reassign") or {}
        for other, p in fight["stations"].items():
            if (
                other != seat
                and p["station"] == station.value
                and not table.out(other)
                and other not in moving
            ):
                raise TableError(
                    f"{table._name(other)} is the {station.value}: there can be only one."
                )
    fight["reassign"] = {**(fight.get("reassign") or {}), seat: entry}
    _log(table, {"event": "reassign", "ship": OURS, "seat": seat, "station": station.value})
    return f"{table._name(seat)} moves to {station.value}, taking it up next round."


def _duties_round(table: TravellerTable) -> list[str]:
    fight = _fight(table)
    moving = fight.pop("reassign", None) or {}
    for seat, entry in moving.items():
        fight["stations"][seat] = entry
    return [f"{table._name(seat)} is now at {p['station']}." for seat, p in moving.items()]


def _surprised(table: TravellerTable, ship: Mapping[str, Any]) -> None:
    """A surprised ship takes no actions in the first round (p155)."""
    if ship.get("surprised") and _fight(table)["round"] == 1:
        raise TableError(f"{ship['name']} was taken by surprise and can do nothing this round.")


# ---------- rounds ----------


def next_round(table: TravellerTable) -> str:
    """A new six-minute round: each ship's Thrust and guns are its own again; held evasion,
    sand still hanging and fuel leaking a round's worth go. Missiles in flight come a round
    nearer, and a boarding a round nearer its end. A salvo due this round must strike first."""
    fight = _fight(table)
    _no_space_roll(table)
    gone = {x["id"] for x in fight["ships"] if x.get("out")}
    if fight.get("docked"):
        fight["docked"] = [p for p in fight["docked"] if not set(p.split("|")) & gone]
    for v in [v for v in _salvos(table) if v["target"] in gone]:
        _salvos(table).remove(v)
        _log(table, {"event": "inert", "salvo": v["id"], "target": v["target"]})
    due = [v for v in _salvos(table) if v["rounds"] <= 0]
    if due:
        raise TableError(
            "A salvo is striking this round: "
            + ", ".join(_salvo_line(table, v) for v in due)
            + ". Point defense and jamming, then salvo_impact, before the next round."
        )
    fight["round"] += 1
    said = [f"Round {fight['round']} begins."]
    for v in list(_salvos(table)):
        v["rounds"] -= 1
        v["flown"] += 1
        if v["rounds"] <= 0:
            said.append(f"Salvo {_salvo_line(table, v)}.")
    for b in list(fight.get("boardings") or []):
        said += _boarding_round(table, b)
    said += _duties_round(table)
    for s in fight["ships"]:
        said += _repairs_lapse(s, fight["round"])
        s["evade"] = 0
        s["sand"] = None
        s["powered"] = bool(s.pop("power_boost", False))
        said += _power_round(s)
        s["thrust_left"] = _thrust_for(s, thrust_now(s)) + int(s.pop("boost", 0) or 0)
        s["initiative_dm"] = int(s.pop("lead_next", 0) or 0)
        for w in s["weapons"]:
            w.pop("fired", None)
        if (
            s["id"] == OURS
            and sp.held(_crits(s), "fuel") == 2
            and "fuel" not in (s.get("repaired") or [])
        ):
            said += _fuel(table, "leak")
    was = list(fight["order"])
    fight["order"] = [
        s["id"]
        for s in sorted(
            fight["ships"],
            key=lambda s: int(s["initiative"]) + int(s.get("initiative_dm") or 0),
            reverse=True,
        )
    ]
    if fight["order"] != was:
        names = {s["id"]: s["name"] for s in fight["ships"]}
        said.append("New order: " + ", ".join(names[i] for i in fight["order"]) + ".")
    _log(table, {"event": "round", "round": fight["round"]})
    return " ".join(said)


def end(table: TravellerTable, summary: str) -> str:
    fight = _fight(table)
    _no_space_roll(table)
    ours = next(s for s in fight["ships"] if s["id"] == OURS)
    _mirror(table, ours)
    held = _jury_rigs_out(table, ours, int(fight["round"]))
    table.state["space"] = None
    _log(table, {"event": "end", "text": _text(summary, 500)})
    if held:
        return f"The space fight is over. The jury-rigged {held} holds for now, until it gives out."
    return "The space fight is over."


def _now(table: TravellerTable) -> int:
    return int((table.state.get("time") or {}).get("seconds", 0))


def _jury_rigs_out(table: TravellerTable, ours: Mapping[str, Any], rnd: int) -> str:
    """A jury-rig lasts its 1D hours (p161), not just the fight: what is left of each goes on
    the ship sheet as the game-clock second it gives out, so a jump (or the next fight) still
    has it."""
    sheet = table.state.get("ship")
    if not isinstance(sheet, dict):
        return ""
    crits = sheet.get("crits") or {}
    until = ours.get("repaired_until") or {}
    rigs = {
        loc: _now(table) + (int(until[loc]) - rnd) * sp.ROUND_MINUTES * 60
        for loc in ours.get("repaired") or []
        if loc in crits and loc in until and int(until[loc]) > rnd
    }
    if rigs:
        sheet["jury_rigged"] = rigs
    else:
        sheet.pop("jury_rigged", None)
    return ", ".join(sorted(rigs))


def _jury_rigs_back(table: TravellerTable, ship: dict[str, Any]) -> None:
    """A jury-rig still holding on the sheet carries into a new fight, its hours left counted
    in rounds from this one."""
    sheet = table.state.get("ship") or {}
    rigs = {
        loc: -(-(int(last) - _now(table)) // (sp.ROUND_MINUTES * 60))
        for loc, last in (sheet.get("jury_rigged") or {}).items()
        if loc in ship["crits"] and int(last) > _now(table)
    }
    if rigs:
        ship["repaired"] = sorted(rigs)
        ship["repaired_until"] = rigs


def jump_drive_severity(
    sheet: Mapping[str, Any], fight: Mapping[str, Any] | None = None, now: int = 0
) -> int:
    """The j-drive critical the ship sheet carries out of a fight, 0 when whole, or when it is
    jury-rigged, in the fight now or by a jury-rig still holding at game-clock second `now`: a
    disabled drive is an effect a jury-rig sets aside (p161)."""
    crits = sheet.get("crits")
    sev = sp.held(crits, "j-drive") if isinstance(crits, Mapping) else 0
    if not sp.repairable("j-drive", sev):
        return sev
    ours = next((s for s in (fight or {}).get("ships") or [] if s["id"] == OURS), None)
    if ours is not None:
        return 0 if "j-drive" in (ours.get("repaired") or []) else sev
    rig = (sheet.get("jury_rigged") or {}).get("j-drive")
    return 0 if isinstance(rig, int) and rig > now else sev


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
        if s.get("jammed"):
            line += ", comms jammed"
        if s.get("sand"):
            line += f", sand up (+{s['sand']['armour']} armor against the next laser)"
        if s.get("tl"):
            line += f", TL{s['tl']}"
        if s.get("surprised") and fight["round"] == 1:
            line += ", surprised (no actions this round)"
        if s.get("initiative_dm"):
            line += f", initiative {s['initiative_dm']:+d} this round"
        if s.get("boost"):
            line += ", M-drive overloaded (Thrust +1 next round)"
        if s.get("powered"):
            line += ", power plant overloaded (+10% power this round)"
        budget = power_of(s)
        if budget:
            line += f", Power {budget['have']}"
            if budget["short"]:
                line += f" ({budget['short']} short for its weapons)"
        if s.get("offline"):
            line += f", offline: {', '.join(s['offline'])}"
        if s.get("going_offline"):
            line += f", going offline next round: {', '.join(s['going_offline'])}"
        if s.get("coming_online"):
            line += f", back online next round: {', '.join(s['coming_online'])}"
        if (s.get("aid") or {}).get("round") == fight["round"]:
            line += f", pilot aiding gunners DM{s['aid']['dm']:+d}"
        for pair in fight.get("docked") or []:
            if s["id"] in pair.split("|"):
                mate = by_id.get(pair.replace(s["id"], "").strip("|"))
                line += f", docked with {mate['name'] if mate else '?'}"
        for r in fight.get("dogfights") or []:
            if r["round"] == fight["round"] and s["id"] in r["pair"].split("|"):
                foe = by_id.get(r["pair"].replace(s["id"], "").strip("|"))
                how = "drew" if not r["winner"] else "won" if r["winner"] == s["id"] else "lost"
                line += f", {how} its dogfight with {foe['name'] if foe else '?'}"
        guns = [
            f"{w['name']} {w['damage'] or 'sand'} {w['range']}"
            + (f" {w['state']}" if w.get("state") else "")
            + (f" ({w['ammo']} left)" if "ammo" in w else "")
            + (" used" if w.get("fired") else "")
            for w in s["weapons"]
        ]
        if guns and (gm or s["id"] == OURS):
            line += "; weapons " + ", ".join(guns)
        if gm and s["id"] != OURS:
            c = s["crew"]
            line += (
                f"; crew pilot {c['pilot']}, gunner {c['gunner']:+d},"
                f" sensors {c['sensors']:+d}, engineer {_crew_dm(s, 'engineer'):+d}"
            )
        if s.get("out"):
            line += f" ({s['out']})"
        rows.append(line)
    posts = "; ".join(
        f"{names.get(seat, seat)} at {p['station']}"
        + (f" ({by_id[OURS]['weapons'][p['weapon']]['name']})" if "weapon" in p else "")
        for seat, p in fight["stations"].items()
    )
    for v in fight.get("salvos") or []:
        frm, at = by_id.get(v["ship"]), by_id.get(v["target"])
        when = "strikes this round" if v["rounds"] <= 0 else f"{v['rounds']} round(s) out"
        rows.append(
            f"- Missile salvo [{v['id']}]: {v['missiles']} from {frm['name'] if frm else '?'} at"
            f" {at['name'] if at else '?'}, {when}"
        )
    for b in fight.get("boardings") or []:
        frm, at = by_id.get(b["ship"]), by_id.get(b["target"])
        doing = "pacifying" if b["stage"] == "pacify" else "fighting aboard"
        rows.append(
            f"- Boarding [{b['id']}]: {frm['name'] if frm else '?'}'s boarders {doing}"
            f" {at['name'] if at else '?'}, {b['rounds']} round(s) to go"
        )
    for seat, p in (fight.get("reassign") or {}).items():
        rows.append(f"- {names.get(seat, seat)} moving to {p['station']} next round")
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
