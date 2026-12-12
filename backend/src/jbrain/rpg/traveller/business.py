"""The referee's ship-business tools at the table: `cargo` (passengers, freight and mail),
`trade` (speculative goods) and `upkeep` (the monthly bill and hired crew). Each is a function
over a `TravellerTable`, so the rules stay in `trade.py` and the money moves only through the
ship's own account, never a Traveller's credits.

A search for passengers or freight takes the Effect of the Traveller's own check, made first
with `call_for_check` (the owner rolls his own dice for it); prices add the trader's Broker DM
directly. A market found at a world, and a sale price quoted there, stand for a week of game
time, so asking again sooner never re-rolls a bad result.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Final

from jbrain.rpg.engine import RuleError
from jbrain.rpg.table import TableError
from jbrain.rpg.traveller import trade
from jbrain.rpg.traveller.checks import DM
from jbrain.rpg.traveller.play import body_of
from jbrain.rpg.traveller.skills import Skills, fold, split

if TYPE_CHECKING:
    from jbrain.rpg.traveller.play import TravellerTable

# The search is an Average check (8+); an easier one would buy a bigger Effect.
SEARCH_TARGET: Final = 8
# A month's bill is paid once per four weeks of game time, so a retried call can't pay twice.
MONTH_SECONDS: Final = 28 * 86_400
PASSENGER_SKILLS: Final = ("broker", "carouse", "streetwise")
FREIGHT_SKILLS: Final = ("broker", "streetwise")
# A supplier or buyer: Broker; a black market one, Streetwise; online (TL8+), Admin.
SUPPLIER_SKILLS: Final = ("broker", "streetwise", "admin")
WHY_MAX: Final = 300


def _line(text: Any, limit: int = 80) -> str:
    return " ".join(str(text or "").split())[:limit].replace("<", "‹").replace(">", "›")


def _ship(table: TravellerTable) -> dict[str, Any]:
    found = table.state.get("ship")
    if not isinstance(found, dict) or not found.get("name"):
        raise TableError("This game has no ship.")
    for key in ("hold", "passengers", "crew_hired"):
        found.setdefault(key, [])
    return found


def _world(table: TravellerTable, name: Any) -> trade.World:
    # Stored names are made prompt-safe and cut, so the lookup key is made the same way.
    key = trade.safe_text(name, trade.NAME_MAX).casefold()
    if not key:
        raise TableError("Name the world (one on the crew's world card).")
    for w in table.state.get("worlds") or []:
        if str(w.get("name", "")).casefold() == key:
            return trade.World.of(w)
    raise TableError(f"{_line(name)} is not on the world card; put it there with world first.")


def _clock(table: TravellerTable) -> int:
    return int((table.state.get("time") or {}).get("seconds", 0))


def _market(table: TravellerTable) -> dict[str, Any]:
    m = table.state.get("market")
    if not isinstance(m, dict):
        m = {"world": "", "offers": [], "searched": {}, "quotes": {}, "used": [], "next": 1}
        table.state["market"] = m
    return m


def _fresh(table: TravellerTable, key: str, what: str, seconds: int) -> None:
    """Refuse a second search of the same kind within `seconds` of the last: a week for
    traffic, a month for a supplier whose prices the crew may have turned down."""
    m = _market(table)
    now = _clock(table)
    # Older searches no longer bar anything, so they go: the record stays a month's size.
    m["searched"] = {k: v for k, v in m["searched"].items() if now - int(v) < trade.DEAL_SECONDS}
    at = m["searched"].get(key)
    if at is not None and now - int(at) < seconds:
        span = "week" if seconds <= trade.MARKET_SECONDS else "month"
        raise TableError(
            f"The crew already {what} here this {span}; play on with what they found, or let"
            " time pass (pass_time) before they look again."
        )


def _add_offers(
    table: TravellerTable,
    world: trade.World,
    offers: list[dict[str, Any]],
    replaces: Any,
) -> list[dict[str, Any]]:
    """Put a search's offers on the market, each numbered and marked with its world, in place
    of the earlier ones `replaces` picks. Each world keeps its own offers; the newest stand when
    the market is full, so every offer a search reports can be taken."""
    m = _market(table)
    m["world"] = world.name
    now = _clock(table)
    for o in offers:
        o["id"] = f"o{m['next']}"
        o["at"] = world.name
        o["found"] = now
        m["next"] = int(m["next"]) + 1
    kept = [o for o in m["offers"] if not replaces(o) and _standing(table, o)]
    m["offers"] = (kept + offers)[-trade.OFFERS_MAX :]
    return offers


def _search_effect(
    table: TravellerTable, seat: str, skills: tuple[str, ...]
) -> tuple[DM, str, str]:
    """The Effect of the seat's last Average check in this scene with one of `skills`, the
    mark that spends it once the search has run (a search the pack refuses spends nothing),
    and the skill it was made with."""
    m = _market(table)
    scene = table.state["scene"].get("number", 0)
    for i in range(len(table.transcript) - 1, -1, -1):
        e = table.transcript[i]
        if e.get("t") == "scene":
            break
        if e.get("t") != "roll" or e.get("roll") != "check" or e.get("seat") != seat:
            continue
        if not e.get("skill"):
            continue
        base, _spec = split(fold(str(e["skill"])))
        if base not in skills or int(e.get("target") or 0) != SEARCH_TARGET:
            continue
        mark = f"{scene}:{i}"
        if mark in m["used"]:
            break
        effect = int(e.get("effect") or 0)
        return DM(f"{_line(e.get('skill'))} check Effect", effect), mark, base
    names = " or ".join(s.title() for s in skills)
    raise TableError(
        f"First call_for_check for {table._name(seat)}'s {names} check (Average, 8+): its Effect"
        " is the search's DM. Each check serves one search."
    )


def _best_soc(table: TravellerTable) -> int:
    """The crew's highest Social Standing DM, which helps win a mail contract."""
    best: int | None = None
    for s in table.alive():
        try:
            dm = body_of(s["sheet"]).dm("SOC")
        except (RuleError, KeyError, TypeError):
            continue
        best = dm if best is None else max(best, dm)
    return best or 0


def _deal_check(table: TravellerTable, seat: str, what: str) -> tuple[str, str] | str:
    """The seat's supplier or buyer search: Average Broker (Streetwise for the black market,
    Admin online) this scene. Returns its mark and skill, or the words for a failed search,
    which spends the check."""
    effect, mark, skill = _search_effect(table, seat, SUPPLIER_SKILLS)
    if effect.value < 0:
        m = _market(table)
        m["used"] = [*m["used"][-40:], mark]
        return f"{table._name(seat)} finds no {what} this time (Effect {effect.value:+d})."
    return mark, skill


def _crew_skills(table: TravellerTable) -> dict[str, int]:
    """The highest level in each skill among the Travellers aboard, for a DM such as Steward."""
    best: dict[str, int] = {}
    for s in table.alive():
        lp = s["sheet"].get("lifepath") or {}
        skills = Skills.from_dict(lp.get("skills") or {})
        for name in {*skills.base, *skills.specialities}:
            level = skills.level(name) or 0
            best[name] = max(best.get(name, 0), level)
    return best


def _broker(table: TravellerTable, seat: str) -> DM:
    table._crew_seat(seat)
    lp = table._sheet(seat)["lifepath"]
    skills = Skills.from_dict(lp.get("skills") or {})
    held = skills.level("broker")
    label = f"Broker {held}" if held is not None else "Broker unskilled"
    return DM(f"{table._name(seat)}'s {label}", skills.check_dm("broker"))


def _why(why: Any) -> str:
    text = _line(why, WHY_MAX)
    if not text:
        raise TableError("Say why, in a few words.")
    return text


def _offer_words(o: Mapping[str, Any]) -> str:
    kind = o.get("kind")
    if kind in trade.PASSAGES:
        return f"[{o['id']}] {o['count']} {kind} passenger(s) to {o['to']}, Cr{o['fare']:,} each"
    if kind == "goods":
        flag = ", illegal" if o.get("illegal") else ""
        return f"[{o['id']}] {o['name']}: {o['tons']} t at Cr{o['price']:,}/t{flag}"
    return f"[{o['id']}] {kind} {o['tons']} t to {o['to']}, pays Cr{o['pay']:,}"


def market_text(state: Mapping[str, Any]) -> str:
    """The offers still standing at each world, for the referee's sheet."""
    m = state.get("market")
    if not isinstance(m, Mapping) or not m.get("offers"):
        return ""
    now = int((state.get("time") or {}).get("seconds", 0))
    live = [o for o in m["offers"] if now - int(o.get("found", 0)) < trade.MARKET_SECONDS]
    if not live:
        return ""
    return "Offers: " + "; ".join(
        _line(f"{_offer_words(o)} at {o.get('at') or m.get('world')}", 200) for o in live[-20:]
    )


def business_text(ship: Mapping[str, Any]) -> str:
    """The hold, the passengers and the hired crew, for the referee's sheet."""
    bits = []
    hold = ship.get("hold") or []
    if hold:
        free = trade.room(ship)
        bits.append(
            "hold: "
            + "; ".join(f"[{lot.get('id')}] {trade.tons_cost_words(lot)}" for lot in hold[:20])
            + (f" ({free} t free)" if free is not None else "")
        )
    passengers = ship.get("passengers") or []
    if passengers:
        bits.append(
            "passengers: "
            + "; ".join(f"{p.get('count')} {p.get('kind')} to {p.get('to')}" for p in passengers)
        )
    hired = ship.get("crew_hired") or []
    if hired:
        bits.append(
            "hired crew: "
            + "; ".join(
                f"{c.get('name')} ({c.get('role')}, Cr{c.get('salary'):,}/mo)" for c in hired
            )
        )
    return ". ".join(_line(b, 1500) for b in bits)


# ---------- cargo: passengers, freight and mail ----------


def cargo(table: TravellerTable, a: Mapping[str, Any]) -> str:
    action = str(a.get("action") or "").strip().lower()
    why = _why(a.get("why"))
    ship = _ship(table)
    try:
        if action == "look":
            return _look(table, ship, a, why)
        if action == "take":
            return _take(table, ship, a, why)
        if action == "deliver":
            world = _world(table, a.get("world"))
            paid, said = trade.deliver(ship, world.name)
            ship["account"] = int(ship.get("account") or 0) + paid
            table._change("cargo", None, {"delivered": said, "paid": paid, "why": why})
            return (
                f"Delivered at {world.name}: {'; '.join(said)}. Cr{paid:,} into the ship's"
                f" account (now Cr{ship['account']:,})."
            )
    except RuleError as exc:
        raise TableError(str(exc)) from None
    raise TableError("action is look, take or deliver.")


def _look(table: TravellerTable, ship: dict[str, Any], a: Mapping[str, Any], why: str) -> str:
    origin = _world(table, a.get("world"))
    dest = _world(table, a.get("to"))
    if origin.name == dest.name:
        raise TableError("to is another world than the one the ship is at.")
    parsecs = a.get("parsecs")
    seat = str(a.get("seat") or "")
    key = f"traffic:{origin.name.casefold()}>{dest.name.casefold()}"
    _fresh(table, key, f"looked for passengers and freight to {dest.name}", trade.MARKET_SECONDS)
    trade.fares(table.rules, parsecs)  # type: ignore[arg-type]
    effect, mark, skill = _search_effect(table, seat, PASSENGER_SKILLS)
    offers, said = trade.find_traffic(
        table.rules,
        origin,
        dest,
        parsecs,  # type: ignore[arg-type]
        effect,
        table.rng,
        # Freight is found with Broker or Streetwise; a Carouse check finds passengers only.
        freight_effect=effect if skill in FREIGHT_SKILLS else None,
        skill_levels=_crew_skills(table),
        armed=bool(ship.get("weapons")),
        soc_dm=_best_soc(table),
    )
    m = _market(table)
    m["used"] = [*m["used"][-40:], mark]
    _add_offers(
        table,
        origin,
        offers,
        lambda o: o.get("at") == origin.name and o.get("to") == dest.name and o["kind"] != "goods",
    )
    m["searched"][key] = _clock(table)
    table._change(
        "cargo", seat, {"found": len(offers), "from": origin.name, "to": dest.name, "why": why}
    )
    found = "; ".join(_offer_words(o) for o in offers) or "nobody and nothing"
    return (
        f"At {origin.name}, bound for {dest.name} ({parsecs} parsec(s)). Rolls: "
        f"{'; '.join(said)}. On offer: {found}. Tell the players, then cargo take the ones they"
        " accept."
    )


def _standing(table: TravellerTable, o: Mapping[str, Any]) -> bool:
    """An offer stands for the week its market does; after that the passengers have found
    another ship and the supplier's prices have moved."""
    return _clock(table) - int(o.get("found", 0)) < trade.MARKET_SECONDS


def _offer(table: TravellerTable, offer_id: Any, world: trade.World) -> dict[str, Any]:
    """An offer standing at the world the ship is at."""
    key = str(offer_id or "").strip().lower()
    for o in _market(table)["offers"]:
        if o["id"] != key:
            continue
        if str(o.get("at", "")).casefold() != world.name.casefold():
            raise TableError(f"Offer {key} stands at {o.get('at')}, not {world.name}.")
        if not _standing(table, o):
            raise TableError(f"Offer {key} has lapsed: it stood for a week. Look again.")
        return o
    raise TableError(f"There is no offer {_line(offer_id, 20)!r} standing here.")


def _take(table: TravellerTable, ship: dict[str, Any], a: Mapping[str, Any], why: str) -> str:
    raw = a.get("offers")
    ids = raw if isinstance(raw, list) else [raw] if raw else []
    if not ids:
        raise TableError('offers lists the ids of the offers to take, such as ["o1", "o3"].')
    world = _world(table, a.get("world"))
    unique = dict.fromkeys(str(i).strip().lower() for i in ids)
    picked = [_offer(table, i, world) for i in unique]
    if any(o["kind"] == "goods" for o in picked):
        raise TableError("Goods are bought with trade buy.")
    # All or nothing: try them on a copy first, so a lot that won't fit takes none.
    trial = {**ship, "hold": list(ship["hold"]), "passengers": list(ship["passengers"])}
    for o in picked:
        trade.take(trial, o, origin=str(o.get("at") or ""))
    made = [trade.take(ship, o, origin=str(o.get("at") or "")) for o in picked]
    m = _market(table)
    m["offers"] = [o for o in m["offers"] if o not in picked]
    table._change("cargo", None, {"took": [_offer_words(o) for o in picked], "why": why})
    return (
        "Aboard: "
        + "; ".join(
            f"{x.get('count', '')} {x['kind']} passenger(s) to {x['to']}".strip()
            if x["kind"] in trade.PASSAGES
            else trade.tons_cost_words(x)
            for x in made
        )
        + "."
    )


# ---------- trade: speculative goods ----------


def speculate(table: TravellerTable, a: Mapping[str, Any]) -> str:
    action = str(a.get("action") or "").strip().lower()
    why = _why(a.get("why"))
    ship = _ship(table)
    try:
        if action == "goods":
            world = _world(table, a.get("world"))
            seat = str(a.get("seat") or "")
            broker = _broker(table, seat)
            key = f"goods:{world.name.casefold()}"
            _fresh(table, key, "found a supplier", trade.DEAL_SECONDS)
            trade.require_prices(table.rules)
            found = _deal_check(table, seat, "supplier")
            if isinstance(found, str):
                table._change("trade", seat, {"found": 0, "at": world.name, "why": why})
                return found + " Another search needs another check."
            mark, skill = found
            black = skill == "streetwise"
            offers, said = trade.find_goods(
                table.rules, world, broker, table.rng, black_market=black
            )
            m = _market(table)
            m["used"] = [*m["used"][-40:], mark]
            _add_offers(
                table, world, offers, lambda o: o["kind"] == "goods" and o.get("at") == world.name
            )
            _market(table)["searched"][key] = _clock(table)
            table._change("trade", seat, {"found": len(offers), "at": world.name, "why": why})
            shown = "; ".join(_offer_words(o) for o in offers)
            return (
                f"A supplier at {world.name} ({' '.join(world.codes) or 'no trade codes'}) offers:"
                f" {shown}. Rolls: {'; '.join(said)}. trade buy takes what the players choose."
            )
        if action == "buy":
            return _buy(table, ship, a, why)
        if action == "quote":
            return _quote(table, ship, a, why)
        if action == "sell":
            return _sell(table, ship, a, why)
    except RuleError as exc:
        raise TableError(str(exc)) from None
    raise TableError("action is goods, buy, quote or sell.")


def _buy(table: TravellerTable, ship: dict[str, Any], a: Mapping[str, Any], why: str) -> str:
    offer = _offer(table, a.get("offer"), _world(table, a.get("world")))
    if offer["kind"] != "goods":
        raise TableError("That offer is passage or freight; cargo take loads it.")
    tons = a.get("tons")
    want = int(offer["tons"]) if tons is None else tons
    if isinstance(want, bool) or not isinstance(want, int) or not 1 <= want <= int(offer["tons"]):
        raise TableError(f"tons is a whole number 1 to {offer['tons']}.")
    cost = want * int(offer["price"])
    have = int(ship.get("account") or 0)
    if cost > have:
        raise TableError(f"That costs Cr{cost:,}; the ship's account holds Cr{have:,}.")
    made = trade.take(ship, offer, tons=want, origin=str(offer.get("at") or ""))
    ship["account"] = have - cost
    offer["tons"] = int(offer["tons"]) - want
    m = _market(table)
    if offer["tons"] <= 0:
        m["offers"] = [o for o in m["offers"] if o is not offer]
    table._change(
        "trade", None, {"bought": made["name"], "tons": want, "account": -cost, "why": why}
    )
    return (
        f"Bought {want} t of {made['name']} for Cr{cost:,} ([{made['id']}] in the hold). The"
        f" ship's account is Cr{ship['account']:,}."
    )


def _lot(ship: Mapping[str, Any], lot_id: Any) -> dict[str, Any]:
    key = str(lot_id or "").strip().lower()
    for lot in ship.get("hold") or []:
        if lot.get("id") == key:
            if lot.get("kind") != "goods":
                raise TableError("That lot is freight or mail: it is delivered, not sold.")
            return lot
    raise TableError(f"There is no lot {_line(lot_id, 20)!r} of goods in the hold.")


def _quote(table: TravellerTable, ship: dict[str, Any], a: Mapping[str, Any], why: str) -> str:
    world = _world(table, a.get("world"))
    lot = _lot(ship, a.get("lot"))
    if str(lot.get("from", "")).casefold() == world.name.casefold():
        raise TableError("Cargo is sold at another world than the one it was bought at.")
    item = trade.good(table.rules, str(lot.get("good")))
    if item is None:
        raise TableError("The rules pack no longer lists that good, so it can't be priced.")
    seat = str(a.get("seat") or "")
    broker = _broker(table, seat)
    m = _market(table)
    now = _clock(table)
    m["quotes"] = {
        k: q for k, q in m["quotes"].items() if now - int(q.get("at", 0)) < trade.DEAL_SECONDS
    }
    # Keyed by the good, not the lot: buying it in small lots must not buy extra price rolls.
    key = f"{world.name.casefold()}|{lot.get('good')}"
    held = m["quotes"].get(key)
    if held is not None:
        raise TableError(
            f"A buyer here already offered Cr{held['price']:,}/t for {lot['name']}; turned down,"
            " they won't deal again within the month. Sell it, or carry it on."
        )
    trade.require_prices(table.rules)
    found = _deal_check(table, seat, "buyer")
    if isinstance(found, str):
        table._change("trade", seat, {"quoted": lot["name"], "price": 0, "why": why})
        return found + " Another search needs another check."
    m["used"] = [*m["used"][-40:], found[0]]
    per_ton, words = trade.price(table.rules, item, world, broker, table.rng, selling=True)
    m["quotes"][key] = {"price": per_ton, "world": world.name, "good": lot.get("good"), "at": now}
    total = per_ton * int(lot["tons"])
    table._change("trade", seat, {"quoted": lot["name"], "price": per_ton, "why": why})
    return (
        f"A buyer at {world.name} offers Cr{per_ton:,}/t for {lot['name']} ({words}): Cr{total:,}"
        f" for all {lot['tons']} t, against Cr{int(lot.get('cost') or 0):,} paid. trade sell"
        " takes the offer."
    )


def _sell(table: TravellerTable, ship: dict[str, Any], a: Mapping[str, Any], why: str) -> str:
    world = _world(table, a.get("world"))
    lot = _lot(ship, a.get("lot"))
    if str(lot.get("from", "")).casefold() == world.name.casefold():
        raise TableError("Cargo is sold at another world than the one it was bought at.")
    m = _market(table)
    # The buyer's price at this world, a week at most old: a price got elsewhere sells nothing.
    quote = m["quotes"].get(f"{world.name.casefold()}|{lot.get('good')}")
    if quote is None or _clock(table) - int(quote.get("at", 0)) >= trade.MARKET_SECONDS:
        raise TableError(f"Get a buyer's price at {world.name} first: trade quote for that lot.")
    tons = a.get("tons")
    sold = int(lot["tons"]) if tons is None else tons
    if isinstance(sold, bool) or not isinstance(sold, int) or not 1 <= sold <= int(lot["tons"]):
        raise TableError(f"tons is a whole number 1 to {lot['tons']}.")
    paid = sold * int(quote["price"])
    cost_share = int(lot.get("cost") or 0) * sold // int(lot["tons"])
    ship["account"] = int(ship.get("account") or 0) + paid
    if sold == int(lot["tons"]):
        ship["hold"] = [x for x in ship["hold"] if x is not lot]
    else:
        lot["cost"] = int(lot.get("cost") or 0) - cost_share
        lot["tons"] = int(lot["tons"]) - sold
    table._change("trade", None, {"sold": lot["name"], "tons": sold, "account": paid, "why": why})
    gain = paid - cost_share
    return (
        f"Sold {sold} t of {lot['name']} for Cr{paid:,} ({'profit' if gain >= 0 else 'loss'}"
        f" Cr{abs(gain):,}). The ship's account is Cr{ship['account']:,}."
    )


# ---------- upkeep: the month's bill and the hired crew ----------


def upkeep(table: TravellerTable, a: Mapping[str, Any]) -> str:
    action = str(a.get("action") or "").strip().lower()
    why = _why(a.get("why"))
    ship = _ship(table)
    try:
        if action == "month":
            paid_at = table.state.get("upkeep_at")
            now = _clock(table)
            if isinstance(paid_at, int) and now - paid_at < MONTH_SECONDS:
                raise TableError(
                    "This month is already paid; pass_time to the next month before paying again."
                )
            bill = trade.month(table.rules, ship, len(table.alive()))
            if not bill:
                raise TableError("This ship has nothing to pay: no payment, upkeep or crew.")
            total = sum(bill.values())
            ship["account"] = int(ship.get("account") or 0) - total
            ship["last_month"] = {**bill, "total": total}
            table.state["upkeep_at"] = now
            table._change("upkeep", None, {"bill": bill, "account": -total, "why": why})
            short = (
                " The account is overdrawn: the bank and the crew will want their money."
                if ship["account"] < 0
                else ""
            )
            items = ", ".join(f"{k} Cr{v:,}" for k, v in bill.items())
            return (
                f"The month's bill: {items}; Cr{total:,} in all. The ship's account is"
                f" Cr{ship['account']:,}.{short}"
            )
        if action == "hire":
            return _hire(table, ship, a, why)
        if action == "dismiss":
            name = _line(a.get("name"))
            keep = [c for c in ship["crew_hired"] if c["name"].casefold() != name.casefold()]
            if len(keep) == len(ship["crew_hired"]):
                raise TableError(f"No hired crew member is named {name!r}.")
            ship["crew_hired"] = keep
            table._change("upkeep", None, {"dismissed": name, "why": why})
            return f"{name} leaves the crew."
    except RuleError as exc:
        raise TableError(str(exc)) from None
    raise TableError("action is month, hire or dismiss.")


def _hire(table: TravellerTable, ship: dict[str, Any], a: Mapping[str, Any], why: str) -> str:
    name = _line(a.get("name"))
    role = _line(a.get("role"), 40)
    if not name or not role:
        raise TableError("A hire needs the person's name and their role (Pilot, Steward, …).")
    if any(c["name"].casefold() == name.casefold() for c in ship["crew_hired"]):
        raise TableError(f"{name} is already on the crew.")
    if len(ship["crew_hired"]) >= trade.HIRED_MAX:
        raise TableError("The hired crew is full.")
    pay = a.get("salary")
    if pay is None:
        pay = trade.salary(table.rules, role)
        if pay is None:
            raise TableError(
                f"The rules give no salary for {role!r}; name the role as the book does, or"
                " give the salary agreed."
            )
    if isinstance(pay, bool) or not isinstance(pay, int) or not 0 <= pay <= trade.CREDITS_MAX:
        raise TableError("salary is a whole number of credits a month.")
    ship["crew_hired"].append({"name": name, "role": role, "salary": pay})
    table._change("upkeep", None, {"hired": name, "role": role, "salary": pay, "why": why})
    return f"{name} joins the crew as {role} at Cr{pay:,} a month."
