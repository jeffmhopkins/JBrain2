"""A Traveller's gear as a history (owner, 2026-12-12): every item bought, found, sold or lost
is one entry, with when, where and why, and what they carry now is read from that log.

The log is `sheet["inventory"]`. `lifepath.items` stays the list everything else reads (the
sheet, the referee's crew lines, the export), and every change here rewrites it from the log,
so the two never disagree. Creation still writes `lifepath.items` on its own (a benefit roll, a
budget "Weapon" chosen as a dart pistol); `log_of` squares the log with it, adding a creation
entry for whatever creation added or took away since the log last saw the list.

Three places change gear: play (the referee's `gear` tool, and a shopping trip the referee
opens), the outfitting shop between games, and creation. Prices are the rules pack's: a buy
pays the list price from the Traveller's credits; a sale gets half of it back, the shop's own
reading (the book leaves second-hand prices to the referee).
"""

from __future__ import annotations

from collections.abc import Mapping, MutableMapping, Sequence
from datetime import datetime
from typing import Any, Final

from jbrain.rpg.engine import RuleError
from jbrain.rpg.traveller.careers import Gear, parse_gear
from jbrain.rpg.traveller.pack import RulesPack
from jbrain.rpg.traveller.skills import fold

ADDS: Final = ("start", "gain", "buy")
TAKES: Final = ("lose", "sell")
# A comment on something they carry ("From Jeff, for a job well done"): it moves nothing.
NOTE: Final = "note"
CHANGES: Final = (*ADDS, *TAKES, NOTE)
WHERE: Final = ("creation", "play", "shop", "sheet")
ITEM_MAX: Final = 120
WHY_MAX: Final = 300
PLACE_MAX: Final = 120
QTY_MAX: Final = 999
# An entry is at most about 800 characters of JSON, so a full log stays near 160k, which the
# export's size limit (`export.SHEET_MAX_CHARS`) leaves room for beside the rest of the sheet.
# A full log is condensed, never refused: the oldest entries fold into what they left behind.
LOG_MAX: Final = 200
# Different things carried at once: a condensed log is one entry per thing plus the newest
# entries, so this bound is what keeps a condensed log under LOG_MAX.
KINDS_MAX: Final = 100
# `lifepath.items` holds one name per unit and an import takes at most 500 of them
# (`export._LIST_MAX`), so a Traveller carries at most this many things in all.
UNITS_MAX: Final = 400
CREDITS_MAX: Final = 1_000_000_000
TL_MAX: Final = 33
SELL_SHARE: Final = 2  # a sale gets 1/SELL_SHARE of the list price
GEAR_SECTIONS: Final = ("weapons", "armour", "equipment")


def _line(text: Any, limit: int) -> str:
    """One line that can't open or close a prompt's tag: this text is read back to the models."""
    return " ".join(str(text).split())[:limit].replace("<", "‹").replace(">", "›")


def _whole(value: Any, low: int, high: int, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise RuleError(f"{what} is a whole number {low} to {high:,}.")
    return value


# ---------- what they carry ----------


def held(log: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """What the log leaves them with, in the order each thing first came: name as first
    written, count, the pack's gear id where a buy named one, and its comment: the latest
    note on it, or else why the first of them came."""
    out: dict[str, dict[str, Any]] = {}
    for e in log:
        key = fold(str(e.get("item", "")))
        if not key:
            continue
        qty = int(e.get("qty") or 0)
        row = out.setdefault(
            key, {"name": e["item"], "qty": 0, "gear": None, "note": "", "noted": False}
        )
        if e.get("change") == NOTE:
            row["note"], row["noted"] = str(e.get("why") or ""), True
        elif e.get("change") in ADDS:
            if row["qty"] <= 0 and not row["noted"]:
                row["note"] = str(e.get("why") or "")
            row["qty"] += qty
            row["gear"] = row["gear"] or e.get("gear")
        elif e.get("change") in TAKES:
            row["qty"] -= qty
            if row["qty"] <= 0:
                # All of it gone: a new one later is a new thing, not the old one's comment.
                row.update(qty=0, note="", noted=False, gear=None)
    return [{k: v for k, v in r.items() if k != "noted"} for r in out.values() if r["qty"] > 0]


def _counts(names: list[Any]) -> dict[str, tuple[str, int]]:
    out: dict[str, tuple[str, int]] = {}
    for n in names:
        key = fold(str(n))
        if key:
            first, count = out.get(key, (str(n), 0))
            out[key] = (first, count + 1)
    return out


def log_of(sheet: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The stored log, squared with `lifepath.items`: anything creation added or removed that
    the log has not seen becomes a creation entry, so the history accounts for every item."""
    raw = sheet.get("inventory")
    log = [dict(e) for e in raw if isinstance(e, Mapping)] if isinstance(raw, list) else []
    path = sheet.get("lifepath")
    items = list(path.get("items") or []) if isinstance(path, Mapping) else []
    now = {fold(str(r["name"])): r["qty"] for r in held(log)}
    want = _counts(items)
    for key, (name, count) in want.items():
        if count > now.get(key, 0):
            log.append(_creation("start", name, count - now.get(key, 0)))
    for r in held(log):
        key = fold(str(r["name"]))
        extra = r["qty"] - want.get(key, ("", 0))[1]
        if extra > 0:
            log.append(_creation("lose", r["name"], extra))
    return log


def _creation(change: str, item: str, qty: int) -> dict[str, Any]:
    return {
        "change": change,
        "item": _line(item, ITEM_MAX),
        "qty": qty,
        "where": "creation",
        "why": "From their career" if change == "start" else "Changed in character creation",
        "at": None,
    }


def _condensed(log: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The newest entries, after one entry per thing the older ones left them with: at most
    KINDS_MAX of those, so at least LOG_MAX - KINDS_MAX - 1 recent entries survive."""
    keep = LOG_MAX - KINDS_MAX - 1
    old, kept = log[:-keep], log[-keep:]
    base = [
        {
            "change": "start",
            "item": r["name"],
            "qty": r["qty"],
            "where": "sheet",
            "why": r["note"] or "Carried before the older log was condensed",
            "at": None,
            **({"gear": r["gear"]} if r["gear"] else {}),
        }
        for r in held(old)
    ]
    return base + kept


def _money(path: Mapping[str, Any]) -> int:
    raw = path.get("credits") or 0
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        raise RuleError("This Traveller's credits can't be read.")
    return raw


def _items(log: Sequence[Mapping[str, Any]]) -> list[str]:
    return [r["name"] for r in held(log) for _ in range(r["qty"])]


# ---------- changing it ----------


def record(
    sheet: MutableMapping[str, Any],
    change: str,
    item: str,
    *,
    why: str,
    where: str,
    at: datetime,
    qty: int = 1,
    cost: int | None = None,
    gear: str | None = None,
    place: str = "",
) -> dict[str, Any]:
    """One change to a Traveller's gear, applied to their sheet. A buy pays `cost` (the total)
    from their credits and a sale adds it; neither can leave them below zero or sell what they
    do not carry. A note sets the comment on something they carry (`why`, empty to clear it).
    Returns the entry as logged."""
    if change not in CHANGES or change == "start":
        raise RuleError("change is gain, buy, lose, sell or note.")
    if where not in WHERE:
        raise RuleError(f"where is one of {', '.join(WHERE)}.")
    name = _line(item, ITEM_MAX)
    if not fold(name):
        raise RuleError("Name the item.")
    reason = _line(why, WHY_MAX)
    if not reason and change != NOTE:
        raise RuleError("Say why, in a few words.")
    qty = _whole(qty, 1, QTY_MAX, "qty")
    path = sheet.get("lifepath")
    if not isinstance(path, Mapping):
        raise RuleError("This character has no Traveller sheet.")
    log = log_of(sheet)
    if len(log) >= LOG_MAX:
        log = _condensed(log)
    have = next((r for r in held(log) if fold(str(r["name"])) == fold(name)), None)
    if change == NOTE:
        if have is None:
            raise RuleError(f"{sheet.get('name', 'They')} carries no {name}.")
        name, qty = have["name"], 1
    if change in TAKES:
        if have is None or have["qty"] < qty:
            carried = have["qty"] if have else 0
            raise RuleError(f"{sheet.get('name', 'They')} carries {carried} of {name}, not {qty}.")
        name = have["name"]
    if change in ADDS and have is None and len(held(log)) >= KINDS_MAX:
        raise RuleError(f"A Traveller carries at most {KINDS_MAX} different things; drop some.")
    if change in ADDS and sum(r["qty"] for r in held(log)) + qty > UNITS_MAX:
        raise RuleError(f"A Traveller carries at most {UNITS_MAX} things in all; drop some first.")
    credits = _money(path)
    if change in ("buy", "sell"):
        cost = _whole(cost, 0, CREDITS_MAX - 1, "cost")
        if change == "buy":
            if cost > credits:
                raise RuleError(f"{sheet.get('name', 'They')} has only Cr{credits:,}.")
            credits -= cost
        else:
            # Never below what they had: an imported sheet may hold more than this cap.
            credits = max(credits, min(CREDITS_MAX - 1, credits + cost))
    else:
        cost = None
    entry: dict[str, Any] = {
        "change": change,
        "item": name,
        "qty": qty,
        "where": where,
        "why": reason,
        "at": at.isoformat(),
    }
    if cost is not None:
        entry["cost"] = cost
        entry["credits"] = credits
    if gear:
        entry["gear"] = _line(gear, 80)
    if place.strip():
        entry["place"] = _line(place, PLACE_MAX)
    log.append(entry)
    sheet["inventory"] = log
    sheet["lifepath"] = {**path, "items": _items(log), "credits": credits}
    return entry


def view(sheet: Mapping[str, Any]) -> dict[str, Any]:
    """What a screen shows: what they carry now and the whole log, oldest first."""
    log = log_of(sheet)
    return {"held": held(log), "log": log}


def clean(raw: Any) -> list[dict[str, Any]]:
    """An imported log, kept only as entries of the shapes this module writes: anything else
    in a backup file is dropped, never trusted."""
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for e in raw[:LOG_MAX]:
        if not isinstance(e, Mapping) or e.get("change") not in CHANGES:
            continue
        name = _line(e.get("item", ""), ITEM_MAX)
        qty = e.get("qty")
        if not fold(name) or isinstance(qty, bool) or not isinstance(qty, int):
            continue
        if not 1 <= qty <= QTY_MAX:
            continue
        kept: dict[str, Any] = {
            "change": e["change"],
            "item": name,
            "qty": qty,
            "where": e.get("where") if e.get("where") in WHERE else "creation",
            "why": _line(e.get("why", ""), WHY_MAX),
            "at": _line(e["at"], 40) if isinstance(e.get("at"), str) else None,
        }
        for key in ("cost", "credits"):
            v = e.get(key)
            if isinstance(v, int) and not isinstance(v, bool) and 0 <= v < CREDITS_MAX:
                kept[key] = v
        for key, limit in (("gear", 80), ("place", PLACE_MAX)):
            if isinstance(e.get(key), str) and e[key].strip():
                kept[key] = _line(e[key], limit)
        out.append(kept)
    return out


# ---------- the shop's shelves ----------

_SHELVES: dict[int, tuple[RulesPack, dict[str, Gear]]] = {}


def catalogue(pack: RulesPack) -> dict[str, Gear]:
    """Every priced, TL-rated thing in the pack's weapons, armour and equipment, by id. A pack
    is immutable, so its shelves are kept with it until the library replaces it."""
    found = _SHELVES.get(id(pack))
    if found is not None and found[0] is pack:
        return found[1]
    shelves: dict[str, Gear] = {}
    for section in GEAR_SECTIONS:
        for raw in pack.section(section).values():
            got = parse_gear(section, raw)
            if got is not None:
                shelves[got.id] = got
    _SHELVES.clear()
    _SHELVES[id(pack)] = (pack, shelves)
    return shelves


def shelf(pack: RulesPack, tl: int | None = None) -> list[dict[str, Any]]:
    """The catalogue as a screen lists it: by section, category, TL and price."""
    rows = [g for g in catalogue(pack).values() if tl is None or g.tl <= tl]
    rows.sort(key=lambda g: (g.section, g.category or "", g.tl, g.cost, g.name))
    return [{**g.to_dict(), "pages": _pages(pack, g)} for g in rows]


def _pages(pack: RulesPack, gear: Gear) -> str:
    raw = pack.section(gear.section).get(gear.id.split(":", 1)[1]) or {}
    return str(raw.get("pages") or "")


def by_name(pack: RulesPack, name: str) -> Gear | None:
    key = fold(name)
    return next((g for g in catalogue(pack).values() if fold(g.name) == key), None)


def trade(
    sheet: MutableMapping[str, Any],
    pack: RulesPack,
    change: str,
    what: str,
    qty: int,
    *,
    where: str,
    at: datetime,
    tl: int | None = None,
    why: str = "",
    place: str = "",
) -> dict[str, Any]:
    """Buy a piece of the pack's gear (`what` is its id) at its list price, or sell one they
    carry (`what` is its id or the name on their sheet) for half. `tl` caps what a buy may be:
    the world's tech level on a shopping trip."""
    found = catalogue(pack).get(what)
    if found is None and change == "sell":
        found = by_name(pack, what)
        if found is None and fold(what):
            raise RuleError(f"The shop doesn't deal in {_line(what, ITEM_MAX)}; drop it instead.")
    if found is None:
        raise RuleError("The shop has no such item.")
    qty = _whole(qty, 1, QTY_MAX, "qty")
    if change == "buy":
        if tl is not None and found.tl > tl:
            raise RuleError(f"{found.name} is TL{found.tl}; this shop sells up to TL{tl}.")
        cost = found.cost * qty
        reason = why or f"Bought for Cr{cost:,}"
    elif change == "sell":
        cost = found.cost * qty // SELL_SHARE
        reason = why or f"Sold for Cr{cost:,}"
    else:
        raise RuleError("The shop buys and sells.")
    return record(
        sheet,
        change,
        found.name,
        why=reason,
        where=where,
        at=at,
        qty=qty,
        cost=cost,
        gear=found.id,
        place=place,
    )
