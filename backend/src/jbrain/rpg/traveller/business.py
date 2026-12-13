"""The referee's ship-business tools at the table: `cargo` (passengers, freight and mail),
`trade` (speculative goods) and `upkeep` (the monthly bill and hired crew). Each is a function
over a `TravellerTable`, so the rules stay in `trade.py` and the money moves only through the
ship's own account, never a Traveller's credits.

A search for passengers or freight takes the Effect of the Traveller's own check, made first
with `call_for_check` (the owner rolls his own dice for it); prices add the trader's Broker DM
directly. Traffic found at a world stands for a week of game time, so asking again sooner never
re-rolls a bad result. A supplier or buyer may be sought again, as the book allows, at DM-1 for
each earlier search on that world that month; the engine adds that and the starport's DM to the
check's Effect itself.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Final

from jbrain.rpg.engine import RuleError
from jbrain.rpg.table import TableError
from jbrain.rpg.traveller import dice as d
from jbrain.rpg.traveller import ship as ship_rules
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
ONLINE_TL: Final = 8
# p210: the starport's class helps find a supplier; p211, a buyer is found by the same rules.
PORT_DMS: Final = {"A": 6, "B": 4, "C": 2}
# p147: skimming a gas giant is a Difficult (10+) Pilot check.
SKIM_TARGET: Final = 10
# p210: a local broker has Broker 1D-2, and DM+1 for each 5% of the deal's value (10% for a
# black market one) given them, to DM+4 at most.
LOCAL_BROKER_STEP: Final = 5
BLACK_BROKER_STEP: Final = 10
LOCAL_BROKER_DM_MAX: Final = 4
# p145: skipped maintenance rolls 2D + months skipped each later month; a critical on 8+.
POOR_MAINTENANCE_TARGET: Final = 8
# A hired steward the referee gave no level is counted at Steward 1, a trained hand.
HIRED_LEVEL: Final = 1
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


def _fresh(table: TravellerTable, key: str, what: str) -> None:
    """Refuse a second traffic search on a route within a week of the last: the week's
    passengers and freight are the ones already found, not a fresh roll."""
    m = _market(table)
    now = _clock(table)
    # Older searches no longer bar anything, so they go: the record stays a week's size.
    m["searched"] = {k: v for k, v in m["searched"].items() if now - int(v) < trade.MARKET_SECONDS}
    if key in m["searched"]:
        raise TableError(
            f"The crew already {what} here this week; play on with what they found, or let"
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
    table: TravellerTable, seat: str, skills: tuple[str, ...], target: int = SEARCH_TARGET
) -> tuple[DM, str, str]:
    """The Effect of the seat's last check against `target` in this scene with one of
    `skills`, the mark that spends it once the search has run (a search the pack refuses
    spends nothing), and the skill it was made with."""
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
        if base not in skills or int(e.get("target") or 0) != target:
            continue
        mark = f"{scene}:{i}"
        if mark in m["used"]:
            break
        effect = int(e.get("effect") or 0)
        return DM(f"{_line(e.get('skill'))} check Effect", effect), mark, base
    names = " or ".join(s.title() for s in skills)
    hard = "Average, 8+" if target == SEARCH_TARGET else f"{target}+"
    raise TableError(
        f"First call_for_check for {table._name(seat)}'s {names} check ({hard}): its Effect"
        " decides it. Each check serves one try."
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


def _best_rank(table: TravellerTable) -> int:
    """The crew's highest Navy or Scout rank (an officer's rank where commissioned), which
    helps win a mail contract (p209)."""
    best = 0
    for s in table.alive():
        lp = s["sheet"].get("lifepath") or {}
        for c in lp.get("careers") or []:
            if not isinstance(c, Mapping) or str(c.get("career", "")).lower() not in (
                "navy",
                "scout",
            ):
                continue
            officer = c.get("officer_rank")
            rank = officer if isinstance(officer, int) else c.get("rank")
            if isinstance(rank, int) and not isinstance(rank, bool):
                best = max(best, rank)
    return best


def _deal_check(
    table: TravellerTable, seat: str, what: str, world: trade.World
) -> tuple[str, str] | str:
    """The seat's supplier or buyer search: Average Broker (Streetwise for the black market,
    Admin online at a TL8+ world) this scene, its Effect moved by the starport's DM and DM-1
    for each earlier search for one on this world this month, failed ones too (p210). The
    check is spent either way. Returns the skill it was made with and the search's DMs in
    words, or the words for a failed search."""
    effect, mark, skill = _search_effect(table, seat, SUPPLIER_SKILLS)
    if skill == "admin" and trade.level(world.value("tech")) < ONLINE_TL:
        raise TableError(
            f"{world.name} is below TL{ONLINE_TL}, so it has no network to search online: the"
            " search is Broker (or Streetwise for a black market) in person."
        )
    m = _market(table)
    now = _clock(table)
    tried = {
        k: kept
        for k, v in (m.get("attempts") or {}).items()
        if (kept := [int(t) for t in v if now - int(t) < trade.DEAL_SECONDS])
    }
    key = f"{what}:{world.name.casefold()}"
    before = len(tried.get(key, []))
    tried[key] = [*tried.get(key, []), now][-20:]
    m["attempts"] = tried
    m["used"] = [*m["used"][-40:], mark]
    dms = [effect]
    port = world.value("starport")
    if PORT_DMS.get(port):
        dms.append(DM(f"Starport {port}", PORT_DMS[port]))
    if before:
        dms.append(DM(f"{before} earlier search(es) here this month", -before))
    total = sum(p.value for p in dms)
    words = ", ".join(f"{p.source} {p.value:+d}" for p in dms)
    if total < 0:
        return f"{table._name(seat)} finds no {what} this time ({words} = {total:+d})."
    return skill, f"{words} = {total:+d}"


def _hired_level(hand: Mapping[str, Any]) -> int:
    lvl = hand.get("level")
    return lvl if isinstance(lvl, int) and not isinstance(lvl, bool) else HIRED_LEVEL


def _crew_skills(table: TravellerTable) -> dict[str, int]:
    """The highest level in each skill among everyone aboard, the Travellers and the hired
    crew in their roles, for a DM such as the Chief Steward's (p207)."""
    best: dict[str, int] = {}
    for s in table.alive():
        lp = s["sheet"].get("lifepath") or {}
        skills = Skills.from_dict(lp.get("skills") or {})
        for name in {*skills.base, *skills.specialities}:
            level = skills.level(name) or 0
            best[name] = max(best.get(name, 0), level)
    for hand in (table.state.get("ship") or {}).get("crew_hired") or []:
        role = fold(str(hand.get("role") or ""))
        if role:
            best[role] = max(best.get(role, 0), _hired_level(hand))
    return best


def _stewards(table: TravellerTable) -> tuple[int, bool]:
    """The crew's Steward levels summed, and whether anyone aboard has the skill at all: what
    the passengers' service needs (p149)."""
    total, anyone = 0, False
    for s in table.alive():
        lp = s["sheet"].get("lifepath") or {}
        held = Skills.from_dict(lp.get("skills") or {}).level("steward")
        if held is not None:
            total, anyone = total + held, True
    for hand in (table.state.get("ship") or {}).get("crew_hired") or []:
        if fold(str(hand.get("role") or "")) == "steward":
            total, anyone = total + _hired_level(hand), True
    return total, anyone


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
    if (raw := ship_rules.unrefined(ship)) > 0:
        bits.append(f"{raw} t of the fuel is unrefined (DM-2 on the jump that burns it)")
    if (behind := int(ship.get("maintenance_skipped") or 0)) > 0:
        bits.append(f"maintenance {behind} month(s) skipped (upkeep maintain catches it up)")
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
            late = a.get("late") is True
            # p208: freight delivered late is paid 1D+4 x 10% less.
            cut = (d.throw(1, table.rng)[0] + 4) * 10 if late else 0
            paid, said = trade.deliver(ship, world.name, late_cut=cut)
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
    _fresh(table, key, f"looked for passengers and freight to {dest.name}")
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
        rank=_best_rank(table),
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
    stewards = _stewards(table)
    for o in picked:
        trade.take(trial, o, origin=str(o.get("at") or ""), stewards=stewards)
    made = [trade.take(ship, o, origin=str(o.get("at") or ""), stewards=stewards) for o in picked]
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
            _broker(table, seat)
            _local_cut(a, black=True)
            trade.require_prices(table.rules)
            found = _deal_check(table, seat, "supplier", world)
            if isinstance(found, str):
                table._change("trade", seat, {"found": 0, "at": world.name, "why": why})
                return found + " Another search needs another check."
            skill, search = found
            black = skill == "streetwise"
            broker, cut = _dealer(table, seat, a, black=black)
            offers, said = trade.find_goods(
                table.rules, world, broker, table.rng, black_market=black
            )
            if cut:
                for o in offers:
                    o["cut"] = cut
            # Another supplier's goods stand beside the first's: the book allows several.
            _add_offers(table, world, offers, lambda o: False)
            table._change("trade", seat, {"found": len(offers), "at": world.name, "why": why})
            shown = "; ".join(_offer_words(o) for o in offers)
            return (
                f"A supplier at {world.name} ({' '.join(world.codes) or 'no trade codes'}) offers:"
                f" {shown}. Search: {search}. Rolls: {'; '.join(said)}. trade buy takes what the"
                " players choose."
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


def _local_cut(a: Mapping[str, Any], *, black: bool) -> int | None:
    """The percent of the deal's value a hired local broker takes, or None for none hired."""
    cut = a.get("local_broker")
    if cut is None:
        return None
    step = BLACK_BROKER_STEP if black else LOCAL_BROKER_STEP
    top = step * LOCAL_BROKER_DM_MAX
    if isinstance(cut, bool) or not isinstance(cut, int) or not 0 <= cut <= top:
        raise TableError(
            f"local_broker is the percent of the deal the broker takes: 0 to {top}, DM+1 for"
            f" each {LOCAL_BROKER_STEP}% ({BLACK_BROKER_STEP}% for a black market broker)."
        )
    return cut


def _dealer(
    table: TravellerTable, seat: str, a: Mapping[str, Any], *, black: bool
) -> tuple[DM, int]:
    """The Broker DM on the price roll and the percent of the deal paid for it: the Traveller's
    own Broker, or a hired local broker's 1D-2 plus DM+1 per step of their cut (p210-211)."""
    # Checked as a black market cut before the search, so a larger one never refuses after
    # the check is spent; past DM+4 the broker is only paid more.
    cut = _local_cut(a, black=True)
    if cut is None:
        return _broker(table, seat), 0
    step = BLACK_BROKER_STEP if black else LOCAL_BROKER_STEP
    skill = max(0, d.throw(1, table.rng)[0] - 2)
    bonus = min(LOCAL_BROKER_DM_MAX, cut // step)
    label = f"local broker (Broker {skill}" + (f", +{bonus} for {cut}%)" if bonus else ")")
    return DM(label, skill + bonus), cut


def _buy(table: TravellerTable, ship: dict[str, Any], a: Mapping[str, Any], why: str) -> str:
    offer = _offer(table, a.get("offer"), _world(table, a.get("world")))
    if offer["kind"] != "goods":
        raise TableError("That offer is passage or freight; cargo take loads it.")
    tons = a.get("tons")
    want = int(offer["tons"]) if tons is None else tons
    if isinstance(want, bool) or not isinstance(want, int) or not 1 <= want <= int(offer["tons"]):
        raise TableError(f"tons is a whole number 1 to {offer['tons']}.")
    goods_cost = want * int(offer["price"])
    fee = goods_cost * int(offer.get("cut") or 0) // 100
    cost = goods_cost + fee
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
    broker = f", and Cr{fee:,} to the local broker" if fee else ""
    return (
        f"Bought {want} t of {made['name']} for Cr{goods_cost:,}{broker} ([{made['id']}] in the"
        f" hold). The ship's account is Cr{ship['account']:,}."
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
    _broker(table, seat)
    _local_cut(a, black=True)
    m = _market(table)
    now = _clock(table)
    m["quotes"] = {
        k: q for k, q in m["quotes"].items() if now - int(q.get("at", 0)) < trade.DEAL_SECONDS
    }
    # Keyed by the good, not the lot: one buyer's price serves every lot of it. Another buyer
    # may be sought (p211), at the search's DM-1 per earlier try, and their price replaces it.
    key = f"{world.name.casefold()}|{lot.get('good')}"
    trade.require_prices(table.rules)
    found = _deal_check(table, seat, "buyer", world)
    if isinstance(found, str):
        table._change("trade", seat, {"quoted": lot["name"], "price": 0, "why": why})
        return found + " Another search needs another check."
    broker, cut = _dealer(table, seat, a, black=found[0] == "streetwise")
    per_ton, words = trade.price(table.rules, item, world, broker, table.rng, selling=True)
    m["quotes"][key] = {
        "price": per_ton,
        "world": world.name,
        "good": lot.get("good"),
        "at": now,
        **({"cut": cut} if cut else {}),
    }
    total = per_ton * int(lot["tons"])
    table._change("trade", seat, {"quoted": lot["name"], "price": per_ton, "why": why})
    return (
        f"A buyer at {world.name} (search: {found[1]}) offers Cr{per_ton:,}/t for {lot['name']}"
        f" ({words}): Cr{total:,}"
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
    gross = sold * int(quote["price"])
    fee = gross * int(quote.get("cut") or 0) // 100
    paid = gross - fee
    cost_share = int(lot.get("cost") or 0) * sold // int(lot["tons"])
    ship["account"] = int(ship.get("account") or 0) + paid
    if sold == int(lot["tons"]):
        ship["hold"] = [x for x in ship["hold"] if x is not lot]
    else:
        lot["cost"] = int(lot.get("cost") or 0) - cost_share
        lot["tons"] = int(lot["tons"]) - sold
    table._change("trade", None, {"sold": lot["name"], "tons": sold, "account": paid, "why": why})
    gain = paid - cost_share
    broker = f" after Cr{fee:,} to the local broker" if fee else ""
    return (
        f"Sold {sold} t of {lot['name']} for Cr{paid:,}{broker}"
        f" ({'profit' if gain >= 0 else 'loss'} Cr{abs(gain):,}). The ship's account is"
        f" Cr{ship['account']:,}."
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
            skip = a.get("skip_maintenance") is True
            bill = trade.month(table.rules, ship, len(table.alive()), maintenance=not skip)
            if not bill and not skip:
                raise TableError("This ship has nothing to pay: no payment, upkeep or crew.")
            fault = _poor_maintenance(table, ship)
            total = sum(bill.values())
            ship["account"] = int(ship.get("account") or 0) - total
            ship["last_month"] = {**bill, "total": total}
            skipped = ""
            if skip and ship.get("maintenance"):
                months = min(ship_rules.SKIPPED_MAX, int(ship.get("maintenance_skipped") or 0) + 1)
                ship["maintenance_skipped"] = months
                skipped = (
                    f" Maintenance skipped: {months} month(s) behind, DM-{months} on the jump"
                    " check, and a 2D roll for a breakdown each month until it is caught up"
                    " (upkeep maintain)."
                )
            table.state["upkeep_at"] = now
            table._change(
                "upkeep",
                None,
                {"bill": bill, "account": -total, "skipped": skip, "fault": fault, "why": why},
            )
            short = (
                " The account is overdrawn: the bank and the crew will want their money."
                if ship["account"] < 0
                else ""
            )
            items = ", ".join(f"{k} Cr{v:,}" for k, v in bill.items()) or "nothing"
            return (
                f"The month's bill: {items}; Cr{total:,} in all. The ship's account is"
                f" Cr{ship['account']:,}.{short}{skipped}{' ' + fault if fault else ''}"
            )
        if action == "maintain":
            return _maintain(table, ship, why)
        if action == "refuel":
            return _refuel(table, ship, a, why)
        if action == "berth":
            return _berth(table, ship, a, why)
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
    raise TableError("action is month, maintain, refuel, berth, hire or dismiss.")


def _poor_maintenance(table: TravellerTable, ship: dict[str, Any]) -> str:
    """p145: a ship behind on maintenance rolls 2D + the months skipped each month; on 8+ it
    suffers a critical rolled on the pack's Poor Maintenance table. Returns what happened, ""
    for a ship that is not behind."""
    months = int(ship.get("maintenance_skipped") or 0)
    if months <= 0:
        return ""
    faces = d.throw(2, table.rng)
    total = sum(faces) + months
    head = f"Poor maintenance: 2D {list(faces)} + {months} = {total}"
    if total < POOR_MAINTENANCE_TARGET:
        return f"{head}, no breakdown this month."
    found = table.rules.table("poor_maintenance") if table.rules is not None else None
    if found is None:
        return f"{head}: a critical hit, but the rules pack has no poor_maintenance table."
    roll = d.throw(2, table.rng)
    row = found.row(sum(roll))
    if row is None:
        return f"{head}: a critical hit, but the pack's table has no row for {sum(roll)}."
    said = ship_rules.poor_maintenance(ship, row.text, table.rng)
    return f"{head}: a critical hit, {row.text} (2D {list(roll)}): {said}."


def _maintain(table: TravellerTable, ship: dict[str, Any], why: str) -> str:
    """Catch up the skipped months' maintenance at once, which ends the breakdown rolls and
    the jump DM."""
    months = int(ship.get("maintenance_skipped") or 0)
    if months <= 0:
        raise TableError("The ship's maintenance is up to date.")
    cost = months * int(ship.get("maintenance") or 0)
    ship["account"] = int(ship.get("account") or 0) - cost
    ship.pop("maintenance_skipped", None)
    # Logged as the ship's own spending, which the change feed words as a payment.
    table._change(
        "ship", None, {"account": -cost, "why": _line(f"{months} month(s) of maintenance: {why}")}
    )
    return (
        f"{months} month(s) of skipped maintenance caught up for Cr{cost:,}. The ship's account"
        f" is Cr{ship['account']:,}."
    )


def _refuel(table: TravellerTable, ship: dict[str, Any], a: Mapping[str, Any], why: str) -> str:
    """Fuel bought at a starport at its class's grade and price, or gathered free in the wild:
    skimmed from a gas giant on a Difficult Pilot check, or drawn from water. Wild fuel and a
    class C or D port's are unrefined, which the jump check then finds (p147, p226)."""
    source = str(a.get("source") or "starport").strip().lower()
    tons = a.get("tons")
    if source not in ("starport", "gas giant", "water"):
        raise TableError("source is starport, gas giant or water.")
    if "fuel" not in ship:
        raise TableError("This ship's sheet has no fuel; the setting doesn't give one.")
    room = int(ship["fuel"]) - int(ship.get("fuel_now", ship["fuel"]))
    want = room if tons is None else tons
    if isinstance(want, bool) or not isinstance(want, int) or want < 0:
        raise TableError("tons is a whole number of tons of fuel, 1 or more.")
    if room <= 0 or want == 0:
        raise TableError("The tanks are full." if room <= 0 else "tons is 1 or more.")
    seat = str(a.get("seat") or "")
    words = ""
    cost = 0
    if source == "starport":
        world = _world(table, a.get("world"))
        try:
            port = world.value("starport")
            kind = trade.port_fuel(table.rules, port)
            if kind is None:
                raise TableError(
                    f"A class {port} starport sells no fuel: skim a gas giant or draw water."
                )
            each = trade.fuel_prices(table.rules)[kind]
        except RuleError as exc:
            raise TableError(str(exc)) from None
    else:
        kind, each = "unrefined", 0
        if source == "gas giant":
            effect, mark, _skill = _search_effect(table, seat, ("pilot",), SKIM_TARGET)
            m = _market(table)
            m["used"] = [*m["used"][-40:], mark]
            if effect.value < 0:
                table._change("ship", seat, {"skimmed": 0, "why": _line(why, WHY_MAX)})
                return (
                    f"{table._name(seat)} can't hold the skim (Effect {effect.value:+d}): no fuel."
                    " Another pass needs another Pilot check."
                )
            words = f" on {table._name(seat)}'s Pilot check (Effect {effect.value:+d})"
    cost = min(want, room) * each
    have = int(ship.get("account") or 0)
    if cost > have:
        raise TableError(f"That fuel costs Cr{cost:,}; the ship's account holds Cr{have:,}.")
    try:
        got = ship_rules.refuel(ship, want, kind)
    except RuleError as exc:
        raise TableError(str(exc)) from None
    ship["account"] = have - cost
    hours = d.throw(1, table.rng)[0]
    table._change(
        "ship", seat or None, {"fuel": got, "kind": kind, "account": -cost, "why": _line(why)}
    )
    table.pass_time(hours, "hours", f"refueling: {_line(why)}")
    risk = " Unrefined: DM-2 on the jump that burns it." if kind == "unrefined" else ""
    paid = f" for Cr{cost:,} (Cr{each:,}/t)" if cost else ""
    return (
        f"{got} t of {kind} fuel taken on{words}{paid} in {hours} hour(s); the tanks hold"
        f" {ship['fuel_now']}/{ship['fuel']} t. The ship's account is Cr{ship['account']:,}.{risk}"
    )


def _berth(table: TravellerTable, ship: dict[str, Any], a: Mapping[str, Any], why: str) -> str:
    """Land or dock at a world's starport and pay its berthing fee, rolled the first time and
    kept for that starport after (p226)."""
    world = _world(table, a.get("world"))
    entry = next(
        w
        for w in table.state.get("worlds") or []
        if str(w.get("name", "")).casefold() == world.name.casefold()
    )
    fee = entry.get("berthing")
    rolled = ""
    if not isinstance(fee, int) or isinstance(fee, bool):
        try:
            fee, rolled = trade.berthing_cost(table.rules, world.value("starport"), table.rng)
        except RuleError as exc:
            raise TableError(str(exc)) from None
        entry["berthing"] = fee
        rolled = f" (rolled {rolled}, this port's fee from now on)"
    ship["account"] = int(ship.get("account") or 0) - fee
    table._change("ship", None, {"account": -fee, "why": _line(f"berthing at {world.name}: {why}")})
    return (
        f"Berthing at {world.name}'s starport: Cr{fee:,}{rolled}. The ship's account is"
        f" Cr{ship['account']:,}."
    )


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
    hand: dict[str, Any] = {"name": name, "role": role, "salary": pay}
    lvl = a.get("level")
    if lvl is not None:
        if isinstance(lvl, bool) or not isinstance(lvl, int) or not 0 <= lvl <= 6:
            raise TableError("level is their skill in the role, 0 to 6.")
        hand["level"] = lvl
    ship["crew_hired"].append(hand)
    table._change("upkeep", None, {"hired": name, "role": role, "salary": pay, "why": why})
    return f"{name} joins the crew as {role} at Cr{pay:,} a month."
