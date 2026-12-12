"""The ship as a business: its monthly running costs, the passengers, freight and mail it
carries for pay, and speculative trade in goods (`TRAVELLER_PLAN.md` T5).

The book's numbers (fares, traffic tables, the price table, running costs and salaries, the
trade goods and the DMs that move them) are the rules pack's, typed as
`docs/reference/TRAVELLER_RULES_PACK.md` "Ship business" says; nothing here invents one. A pack
that leaves a table out refuses the step that needs it, by name, rather than guessing. What
code holds is the procedure: which roll feeds which table, and the arithmetic on the result.

Every roll here is the referee's (the traffic, the price), so the engine rolls it with the
table's `rng`; a Traveller's own Broker, Carouse or Streetwise check comes in as its Effect.
Every function checks all its inputs before it changes anything, so a refusal changes
nothing and a retry cannot double a sale.
"""

from __future__ import annotations

import math
import random
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from jbrain.rpg.engine import RuleError
from jbrain.rpg.traveller import dice as d
from jbrain.rpg.traveller.checks import DM

if TYPE_CHECKING:
    # Only a type here: the pack reads settings, and settings read ships, which read this.
    from jbrain.rpg.traveller.pack import RulesPack

PASSAGES: Final = ("high", "middle", "basic", "low")
FREIGHT: Final = ("major", "minor", "incidental")
ZONES: Final = ("green", "amber", "red")
PARSECS_MAX: Final = 6
HOLD_MAX: Final = 60
PASSENGERS_MAX: Final = 60
HIRED_MAX: Final = 30
OFFERS_MAX: Final = 40
NAME_MAX: Final = 80
CREDITS_MAX: Final = 1_000_000_000
TONS_MAX: Final = 1_000_000
COUNT_MAX: Final = 10_000
# A market found at a world stands for a week of game time: the book's search takes days, so a
# second search sooner would only be a free re-roll of the same traffic or prices.
MARKET_SECONDS: Final = 7 * 86_400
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
# Extended hex, as UWPs write values past 9 (I and O are skipped so they aren't read as 1, 0).
_EHEX: Final = "0123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
_CODE = re.compile(r"^[A-Z][a-z]$")
_UWP = re.compile(r"^[A-HX][0-9A-Z]{6}-[0-9A-Z]{1,2}$")


def ehex(code: str) -> int:
    i = _EHEX.find(str(code).upper())
    if i < 0:
        raise RuleError(f"{code!r} is not a UWP digit.")
    return i


def level(code: str) -> int:
    """A UWP value: one eHex digit, or a two-digit decimal tech level ("12")."""
    if len(code) == 1:
        return ehex(code)
    if code.isdigit():
        return int(code)
    raise RuleError(f"{code!r} is not a UWP value.")


def safe_text(text: Any, cap: int = 80) -> str:
    """Words the model or the pack wrote, as one line that can't open or close a prompt tag."""
    return " ".join(str(text or "").split())[:cap].replace("<", "‹").replace(">", "›")


def uwp_values(uwp: str) -> dict[str, str]:
    """Each UWP field's code by name; the starport stays a letter."""
    text = str(uwp or "").strip().upper()
    if not _UWP.match(text):
        raise RuleError(f"{uwp!r} is not a UWP such as B564745-8.")
    head, tech = text.split("-", 1)
    return {**dict(zip(UWP_FIELDS[:7], head, strict=True)), "tech": tech}


def _in(v: int, *spans: tuple[int, int]) -> bool:
    return any(lo <= v <= hi for lo, hi in spans)


def trade_codes(uwp: str) -> list[str]:
    """The trade classifications a UWP earns, as the core rules define them from the world's
    numbers. A book that prints a world's codes overrides these (`world` takes `codes`)."""
    raw = uwp_values(uwp)
    s, a, h, p, g, law = (
        ehex(raw[k])
        for k in ("size", "atmosphere", "hydrographics", "population", "government", "law")
    )
    tl = level(raw["tech"])
    rules = (
        ("Ag", _in(a, (4, 9)) and _in(h, (4, 8)) and _in(p, (5, 7))),
        ("As", s == 0 and a == 0 and h == 0),
        ("Ba", p == 0 and g == 0 and law == 0),
        ("De", _in(a, (2, 9)) and h == 0),
        ("Fl", a >= 10 and h >= 1),
        ("Ga", _in(s, (6, 8)) and a in (5, 6, 8) and _in(h, (5, 7))),
        ("Hi", p >= 9),
        ("Ht", tl >= 12),
        ("Ic", _in(a, (0, 1)) and h >= 1),
        ("In", a in (0, 1, 2, 4, 7, 9, 10, 11, 12) and p >= 9),
        ("Lo", _in(p, (1, 3))),
        ("Lt", p >= 1 and tl <= 5),
        ("Na", _in(a, (0, 3)) and _in(h, (0, 3)) and p >= 6),
        ("Ni", _in(p, (4, 6))),
        ("Po", _in(a, (2, 5)) and _in(h, (0, 3))),
        ("Ri", a in (6, 8) and _in(p, (6, 8)) and _in(g, (4, 9))),
        ("Va", a == 0),
        ("Wa", (_in(a, (3, 9)) or a >= 13) and h >= 10),
    )
    return [code for code, held in rules if held]


def clean_codes(raw: Any) -> list[str]:
    """Trade codes as a book prints them ("Ag Ni", ["Hi", "In"]), each two letters."""
    items = raw.split() if isinstance(raw, str) else raw if isinstance(raw, list) else []
    out: list[str] = []
    for c in items:
        code = str(c).strip()[:2].capitalize()
        if _CODE.match(code) and code not in out:
            out.append(code)
    return out[:12]


def zone_of(raw: Any) -> str:
    z = str(raw or "green").strip().lower()
    if z not in ZONES:
        raise RuleError("zone is green, amber or red.")
    return z


# ---------- the pack's tables ----------


def _rows(pack: RulesPack | None, table_id: str) -> list[Mapping[str, Any]]:
    """A reference table's rows, or a refusal that names what the pack lacks."""
    entry = pack.section("reference_tables").get(table_id) if pack is not None else None
    rows = entry.get("rows") if entry is not None else None
    if not isinstance(rows, list) or not rows:
        raise RuleError(
            f"The rules pack has no {table_id} table, so the engine can't run this yet."
        )
    return [r for r in rows if isinstance(r, Mapping)]


def _int(v: Any) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def fares(pack: RulesPack | None, parsecs: int) -> dict[str, int]:
    """The fare for each passage and the freight rate per ton, for a trip of so many parsecs."""
    if isinstance(parsecs, bool) or not isinstance(parsecs, int) or not 1 <= parsecs <= PARSECS_MAX:
        raise RuleError(f"parsecs is a whole number 1 to {PARSECS_MAX}.")
    for row in _rows(pack, "passage_rates"):
        if _int(row.get("parsecs")) == parsecs:
            return {k: v for k in (*PASSAGES, "freight") if (v := _int(row.get(k))) is not None}
    raise RuleError(f"The rules pack's passage_rates has no row for {parsecs} parsecs.")


@dataclass(frozen=True)
class World:
    name: str
    uwp: str
    codes: tuple[str, ...]
    zone: str = "green"

    @classmethod
    def of(cls, raw: Mapping[str, Any]) -> World:
        uwp = str(raw.get("uwp") or "")
        codes = clean_codes(raw.get("codes")) or trade_codes(uwp)
        return cls(str(raw.get("name") or ""), uwp, tuple(codes), str(raw.get("zone") or "green"))

    def value(self, field: str) -> str:
        return uwp_values(self.uwp)[field]


def _row_holds(row: Mapping[str, Any], world: World) -> bool:
    if row.get("zone") is not None and str(row["zone"]).lower() != world.zone:
        return False
    if row.get("code") is not None and str(row["code"])[:2].capitalize() not in world.codes:
        return False
    field = row.get("field")
    if field is None:
        return True
    if field not in UWP_FIELDS:
        return False
    code = world.value(str(field))
    codes = row.get("codes")
    if isinstance(codes, list):
        return code.upper() in {str(c).upper() for c in codes}
    if field == "starport":
        return False
    v = level(code)
    low, high = _int(row.get("min")), _int(row.get("max"))
    return (low is None or v >= low) and (high is None or v <= high)


def traffic_dms(
    pack: RulesPack | None,
    kind: str,
    origin: World,
    dest: World,
    parsecs: int,
    skill_levels: Mapping[str, int] | None = None,
    freight_dm: int | None = None,
) -> list[DM]:
    """The pack's `traffic_dms` that apply to one search: `kind` is a passage (high, …), a
    freight lot size (major, …) or mail; a row naming `passengers` or `freight` applies to
    every kind of that group. A world row reads the origin unless it says `world`."""
    group = "passengers" if kind in PASSAGES else "freight" if kind in FREIGHT else kind
    out: list[DM] = []
    for row in _rows(pack, "traffic_dms"):
        applies = row.get("applies")
        names = {str(a) for a in applies} if isinstance(applies, list) else set()
        if not names & {kind, group}:
            continue
        dm = _int(row.get("dm")) or 0
        label = safe_text(row.get("name") or row.get("id") or "traffic", 60)
        if row.get("skill"):
            dm = (skill_levels or {}).get(str(row["skill"]).casefold(), 0)
        elif _int(row.get("per_parsec")) is not None:
            dm = int(row["per_parsec"]) * max(0, parsecs - 1)
        elif row.get("freight_dm_min") is not None or row.get("freight_dm_max") is not None:
            low, high = _int(row.get("freight_dm_min")), _int(row.get("freight_dm_max"))
            if freight_dm is None or (low is not None and freight_dm < low):
                continue
            if high is not None and freight_dm > high:
                continue
        else:
            which = str(row.get("world") or "origin")
            worlds = (
                [origin, dest] if which == "both" else [dest if which == "destination" else origin]
            )
            for w in worlds:
                if _row_holds(row, w) and dm:
                    out.append(DM(f"{label} ({w.name})" if which == "both" else label, dm))
            continue
        if dm:
            out.append(DM(label, dm))
    return out


def _dice_table(pack: RulesPack | None, table_id: str) -> Any:
    table = pack.table(table_id) if pack is not None else None
    if table is None:
        raise RuleError(
            f"The rules pack has no {table_id} table, so the engine can't run this yet."
        )
    return table


def _clamped_row(table: Any, total: int) -> Any:
    """The row a total lands on; past either open end of a table that has none, its last row."""
    row = table.row(total)
    if row is not None:
        return row
    ends = sorted(table.rows, key=lambda r: r.low if r.low is not None else -(10**6))
    return ends[0] if total < (ends[0].low or 0) else ends[-1]


@dataclass(frozen=True)
class Rolled:
    dice: tuple[int, ...]
    dms: tuple[DM, ...]
    total: int

    def words(self) -> str:
        parts = ", ".join(f"{p.source} {p.value:+d}" for p in self.dms) or "no DMs"
        return f"2D {list(self.dice)} with {parts} = {self.total}"


def _roll(count: int, dms: Sequence[DM], rng: random.Random) -> Rolled:
    faces = d.throw(count, rng)
    return Rolled(faces, tuple(dms), sum(faces) + sum(p.value for p in dms))


def _expr(text: Any, what: str) -> d.DiceExpr | None:
    raw = str(text or "").strip()
    if raw in ("", "0", "-", "none"):
        return None
    try:
        return d.parse(raw)
    except RuleError:
        raise RuleError(f"The rules pack's {what} {raw!r} is not a dice expression.") from None


# ---------- passengers, freight and mail ----------


def _offer_id(prefix: str, taken: set[str]) -> str:
    n = 1
    while f"{prefix}{n}" in taken:
        n += 1
    taken.add(f"{prefix}{n}")
    return f"{prefix}{n}"


def find_traffic(
    pack: RulesPack | None,
    origin: World,
    dest: World,
    parsecs: int,
    effect: DM | None,
    rng: random.Random,
    *,
    skill_levels: Mapping[str, int] | None = None,
    armed: bool = False,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Who and what wants passage from `origin` to `dest`: each passage class and freight lot
    size rolled on the pack's traffic tables, then mail. Returns the offers and a line per
    roll for the log. `effect` is the Traveller's search check (its Effect as a DM)."""
    rate = fares(pack, parsecs)
    passenger_table = _dice_table(pack, "passenger_traffic")
    freight_table = _dice_table(pack, "freight_traffic")
    lots = {str(r.get("kind")): r for r in _rows(pack, "freight_lots")}
    offers: list[dict[str, Any]] = []
    said: list[str] = []
    taken: set[str] = set()
    base = [effect] if effect is not None else []
    for kind in PASSAGES:
        if kind not in rate:
            continue
        got = _roll(2, [*base, *traffic_dms(pack, kind, origin, dest, parsecs, skill_levels)], rng)
        expr = _expr(
            _clamped_row(passenger_table, got.total).fields.get("passengers"), "passengers"
        )
        count = min(COUNT_MAX, d.roll(expr, rng).total) if expr is not None else 0
        said.append(f"{kind} passengers: {got.words()}: {count}")
        if count > 0:
            offers.append(
                {
                    "id": _offer_id("p", taken),
                    "kind": kind,
                    "count": count,
                    "to": dest.name,
                    "fare": rate[kind],
                }
            )
    # Mail reads the freight traffic DM before any lot size's own (a major lot's penalty).
    general = traffic_dms(pack, "freight", origin, dest, parsecs, skill_levels)
    freight_dm = sum(p.value for p in [*base, *general])
    if "freight" in rate:
        for kind in FREIGHT:
            size = _expr((lots.get(kind) or {}).get("tons"), f"{kind} lot size")
            if size is None:
                continue
            dms = [*base, *traffic_dms(pack, kind, origin, dest, parsecs, skill_levels)]
            got = _roll(2, dms, rng)
            expr = _expr(_clamped_row(freight_table, got.total).fields.get("lots"), "lots")
            count = d.roll(expr, rng).total if expr is not None else 0
            said.append(f"{kind} freight: {got.words()}: {count} lot(s)")
            for _ in range(min(count, OFFERS_MAX)):
                tons = max(1, min(TONS_MAX, d.roll(size, rng).total))
                offers.append(
                    {
                        "id": _offer_id("f", taken),
                        "kind": kind,
                        "tons": tons,
                        "to": dest.name,
                        "pay": tons * rate["freight"],
                    }
                )
    mail = _mail(
        pack, origin, dest, parsecs, freight_dm, rng, armed=armed, skill_levels=skill_levels
    )
    if mail is not None:
        offer, line = mail
        said.append(line)
        if offer is not None:
            offers.append({**offer, "id": _offer_id("m", taken), "to": dest.name})
    return offers[:OFFERS_MAX], said


def _mail(
    pack: RulesPack | None,
    origin: World,
    dest: World,
    parsecs: int,
    freight_dm: int,
    rng: random.Random,
    *,
    armed: bool,
    skill_levels: Mapping[str, int] | None,
) -> tuple[dict[str, Any] | None, str] | None:
    """Mail, where the pack has its rule: the freight DM's band and the mail DMs on 2D against
    the pack's target, then so many containers, each a fixed tonnage and pay."""
    entry = pack.section("reference_tables").get("mail_rules") if pack is not None else None
    rows = (entry or {}).get("rows")
    rule = rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], Mapping) else None
    if rule is None:
        return None
    target, tons, pay = (_int(rule.get(k)) for k in ("target", "tons", "pay"))
    count = _expr(rule.get("containers"), "mail containers")
    if target is None or tons is None or pay is None or count is None:
        raise RuleError("The rules pack's mail_rules row needs target, containers, tons and pay.")
    dms = traffic_dms(pack, "mail", origin, dest, parsecs, skill_levels, freight_dm=freight_dm)
    if armed and (armed_dm := _int(rule.get("armed_dm"))):
        dms.append(DM("armed ship", armed_dm))
    got = _roll(2, dms, rng)
    if got.total < target:
        return None, f"mail: {got.words()}, needing {target}+: none"
    n = max(1, d.roll(count, rng).total)
    return (
        {"kind": "mail", "containers": n, "tons": n * tons, "pay": n * pay},
        f"mail: {got.words()}, needing {target}+: {n} container(s)",
    )


# ---------- speculative trade ----------


@dataclass(frozen=True)
class Good:
    id: str
    name: str
    availability: tuple[str, ...]
    tons: d.DiceExpr
    base_price: int
    purchase: Mapping[str, int]
    sale: Mapping[str, int]
    illegal: bool = False

    @property
    def common(self) -> bool:
        return "All" in self.availability


def _dms_map(raw: Any) -> dict[str, int]:
    if not isinstance(raw, Mapping):
        return {}
    return {
        str(k)[:2].capitalize(): v
        for k, v in raw.items()
        if isinstance(v, int) and not isinstance(v, bool)
    }


def goods(pack: RulesPack | None) -> list[Good]:
    """The pack's trade goods: each `trade` entry with a base price and a tonnage. An entry
    without them is a glossary-style note, not a good, and is passed over."""
    out: list[Good] = []
    for gid, e in (pack.section("trade") if pack is not None else {}).items():
        price = _int(e.get("base_price"))
        try:
            tons = d.parse(str(e.get("tons") or ""))
        except RuleError:
            continue
        if price is None or price <= 0:
            continue
        avail = e.get("availability")
        codes = tuple(
            "All" if str(c).strip().lower() == "all" else str(c).strip()[:2].capitalize()
            for c in (avail if isinstance(avail, list) else [avail] if avail else [])
        )
        out.append(
            Good(
                id=gid,
                name=safe_text(e.get("name") or gid, NAME_MAX),
                availability=codes,
                tons=tons,
                base_price=price,
                purchase=_dms_map(e.get("purchase")),
                sale=_dms_map(e.get("sale")),
                illegal=e.get("illegal") is True,
            )
        )
    if not out:
        raise RuleError(
            "The rules pack lists no trade goods with prices, so the engine can't run trade yet."
        )
    return out


def good(pack: RulesPack | None, good_id: str) -> Good | None:
    return next((g for g in goods(pack) if g.id == good_id), None)


def _best(dms: Mapping[str, int], codes: Iterable[str]) -> tuple[str, int] | None:
    held = [(c, dms[c]) for c in codes if c in dms]
    return max(held, key=lambda x: x[1]) if held else None


def price(
    pack: RulesPack | None,
    item: Good,
    world: World,
    broker: DM,
    rng: random.Random,
    *,
    selling: bool,
    extra: Sequence[DM] = (),
) -> tuple[int, str]:
    """One ton's price: 3D, the Broker DM, the world's best DM for this side of the deal less its
    best for the other side, on the pack's modified price table. Returns credits per ton and
    the roll in words."""
    table = _dice_table(pack, "modified_price")
    mine, theirs = (item.sale, item.purchase) if selling else (item.purchase, item.sale)
    dms = [broker, *extra]
    if (up := _best(mine, world.codes)) is not None:
        dms.append(DM(f"{up[0]} {'sale' if selling else 'purchase'}", up[1]))
    if (down := _best(theirs, world.codes)) is not None:
        dms.append(DM(f"{down[0]} {'purchase' if selling else 'sale'}", -down[1]))
    faces = d.throw(3, rng)
    total = sum(faces) + sum(p.value for p in dms)
    row = _clamped_row(table, total)
    pct = _int(row.fields.get("sale" if selling else "purchase"))
    if pct is None:
        raise RuleError("The rules pack's modified_price rows need purchase and sale percents.")
    per_ton = max(1, item.base_price * pct // 100)
    parts = ", ".join(f"{p.source} {p.value:+d}" for p in dms if p.value)
    return per_ton, f"3D {list(faces)}{', ' + parts if parts else ''} = {total}: {pct}%"


def available(pack: RulesPack | None, world: World) -> list[Good]:
    """Goods a supplier at this world has: the common ones and those its codes make."""
    return [g for g in goods(pack) if g.common or set(g.availability) & set(world.codes)]


def find_goods(
    pack: RulesPack | None,
    world: World,
    broker: DM,
    rng: random.Random,
    *,
    extra: Sequence[DM] = (),
) -> tuple[list[dict[str, Any]], list[str]]:
    offers: list[dict[str, Any]] = []
    said: list[str] = []
    taken: set[str] = set()
    for g in available(pack, world):
        tons = max(1, min(TONS_MAX, d.roll(g.tons, rng).total))
        per_ton, words = price(pack, g, world, broker, rng, selling=False, extra=extra)
        said.append(f"{g.name}: {tons} t at Cr{per_ton:,}/t ({words})")
        offers.append(
            {
                "id": _offer_id("g", taken),
                "kind": "goods",
                "good": g.id,
                "name": g.name,
                "tons": tons,
                "price": per_ton,
                **({"illegal": True} if g.illegal else {}),
            }
        )
    return offers[:OFFERS_MAX], said


# ---------- the hold, the passengers and the crew ----------


def hold_tons(ship: Mapping[str, Any]) -> int:
    return sum(int(lot.get("tons") or 0) for lot in ship.get("hold") or [])


def room(ship: Mapping[str, Any]) -> int | None:
    """Tons free in the hold, or None for a ship whose sheet gives no cargo capacity."""
    cap = ship.get("cargo")
    return None if not isinstance(cap, int) else cap - hold_tons(ship)


def low_berths_free(ship: Mapping[str, Any]) -> int | None:
    cap = ship.get("low_berths")
    if not isinstance(cap, int):
        return None
    used = sum(
        int(p.get("count") or 0) for p in ship.get("passengers") or [] if p.get("kind") == "low"
    )
    return cap - used


def _lot_id(ship: Mapping[str, Any]) -> str:
    taken = {str(x.get("id")) for x in (*(ship.get("hold") or []), *(ship.get("passengers") or []))}
    n = 1
    while f"c{n}" in taken:
        n += 1
    return f"c{n}"


def take(
    ship: dict[str, Any], offer: Mapping[str, Any], *, tons: int | None = None, origin: str
) -> dict[str, Any]:
    """Load an offer: passengers aboard, a freight lot or mail into the hold, or goods bought
    (`tons` of them, at most what is offered). Returns what went aboard. Goods are paid for
    from the ship's account by the caller, who knows the cost from what this returns."""
    kind = str(offer.get("kind"))
    free = room(ship)
    if kind in PASSAGES:
        if len(ship.get("passengers") or []) >= PASSENGERS_MAX:
            raise RuleError("The passenger list is full.")
        count = int(offer["count"])
        if kind == "low" and (berths := low_berths_free(ship)) is not None and count > berths:
            raise RuleError(f"Only {berths} low berth(s) are free.")
        made = {
            "id": _lot_id(ship),
            "kind": kind,
            "count": count,
            "to": offer["to"],
            "fare": int(offer["fare"]),
            "from": origin,
        }
        ship.setdefault("passengers", []).append(made)
        return made
    if len(ship.get("hold") or []) >= HOLD_MAX:
        raise RuleError("The hold's manifest is full.")
    if kind == "goods":
        have = int(offer["tons"])
        want = have if tons is None else tons
        if isinstance(want, bool) or not isinstance(want, int) or not 1 <= want <= have:
            raise RuleError(f"tons is a whole number 1 to {have}.")
        if free is not None and want > free:
            raise RuleError(f"The hold has room for {max(0, free)} t, not {want}.")
        made = {
            "id": _lot_id(ship),
            "kind": "goods",
            "good": offer["good"],
            "name": offer["name"],
            "tons": want,
            "cost": want * int(offer["price"]),
            "from": origin,
        }
    else:
        need = int(offer["tons"])
        if free is not None and need > free:
            raise RuleError(f"The hold has room for {max(0, free)} t; this lot is {need} t.")
        made = {
            "id": _lot_id(ship),
            "kind": kind,
            "name": "Mail" if kind == "mail" else f"{kind.capitalize()} freight lot",
            "tons": need,
            "to": offer["to"],
            "pay": int(offer["pay"]),
            "from": origin,
        }
    ship.setdefault("hold", []).append(made)
    return made


def deliver(ship: dict[str, Any], world: str) -> tuple[int, list[str]]:
    """Everything bound for `world` leaves the ship and its pay comes due: the passengers'
    fares and the freight and mail pay. Returns the credits and a line per item."""
    key = world.casefold()
    paid = 0
    said: list[str] = []
    keep_p, keep_h = [], []
    for p in ship.get("passengers") or []:
        if str(p.get("to", "")).casefold() == key:
            due = int(p["fare"]) * int(p["count"])
            paid += due
            said.append(f"{p['count']} {p['kind']} passenger(s) Cr{due:,}")
        else:
            keep_p.append(p)
    for lot in ship.get("hold") or []:
        if lot.get("kind") != "goods" and str(lot.get("to", "")).casefold() == key:
            paid += int(lot["pay"])
            said.append(f"{lot['name']} ({lot['tons']} t) Cr{int(lot['pay']):,}")
        else:
            keep_h.append(lot)
    if not said:
        raise RuleError(f"Nothing aboard is bound for {world}.")
    ship["passengers"], ship["hold"] = keep_p, keep_h
    return paid, said


def salary(pack: RulesPack | None, role: str) -> int | None:
    key = " ".join(str(role).split()).casefold()
    for row in _rows(pack, "crew_salaries"):
        if " ".join(str(row.get("role") or "").split()).casefold() == key:
            return _int(row.get("monthly"))
    return None


def month(pack: RulesPack | None, ship: Mapping[str, Any], travellers: int) -> dict[str, int]:
    """A month's running costs, by item: the mortgage payment and maintenance from the ship's
    sheet, life support for everyone aboard at the pack's rates, and the hired crew's pay."""
    out: dict[str, int] = {}
    if isinstance(ship.get("payment"), int) and ship["payment"]:
        out["payment"] = int(ship["payment"])
    if isinstance(ship.get("maintenance"), int) and ship["maintenance"]:
        out["maintenance"] = int(ship["maintenance"])
    rates = {str(r.get("id")): _int(r.get("monthly")) for r in _rows(pack, "running_costs")}
    hired = ship.get("crew_hired") or []
    aboard = travellers + len(hired)
    low = 0
    for p in ship.get("passengers") or []:
        if p.get("kind") == "low":
            low += int(p.get("count") or 0)
        else:
            aboard += int(p.get("count") or 0)
    life = (rates.get("person") or 0) * aboard + (rates.get("low_berth") or 0) * low
    if isinstance(ship.get("staterooms"), int):
        life += (rates.get("stateroom") or 0) * int(ship["staterooms"])
    if life:
        out["life support"] = life
    wages = sum(int(c.get("salary") or 0) for c in hired)
    if wages:
        out["crew salaries"] = wages
    return out


# ---------- a saved ship's business, kept to its bounds ----------


def _text(v: Any, cap: int = NAME_MAX) -> str:
    return " ".join(str(v or "").split())[:cap].replace("<", "‹").replace(">", "›")


def _count(v: Any, top: int) -> int | None:
    n = _int(v)
    return n if n is not None and 0 <= n <= top else None


def clean_business(raw: Mapping[str, Any], out: dict[str, Any]) -> None:
    """Copy a ship's hold, passengers, hired crew and last month's bill into `out`, each entry
    well formed and within its caps, so a bad game state never reaches the campaign."""
    hold = []
    for lot in raw.get("hold") or [] if isinstance(raw.get("hold"), list) else []:
        if not isinstance(lot, Mapping) or lot.get("kind") not in ("goods", "mail", *FREIGHT):
            continue
        tons = _count(lot.get("tons"), TONS_MAX)
        if not tons:
            continue
        kept: dict[str, Any] = {
            "id": _text(lot.get("id"), 8).lower(),
            "kind": lot["kind"],
            "name": _text(lot.get("name")) or "Cargo",
            "tons": tons,
            "from": _text(lot.get("from")),
        }
        if lot["kind"] == "goods":
            kept["good"] = _text(lot.get("good"), 64)
            kept["cost"] = _count(lot.get("cost"), CREDITS_MAX) or 0
        else:
            kept["to"] = _text(lot.get("to"))
            kept["pay"] = _count(lot.get("pay"), CREDITS_MAX) or 0
        hold.append(kept)
    passengers = []
    for p in raw.get("passengers") or [] if isinstance(raw.get("passengers"), list) else []:
        if not isinstance(p, Mapping) or p.get("kind") not in PASSAGES:
            continue
        count = _count(p.get("count"), 10_000)
        if not count:
            continue
        passengers.append(
            {
                "id": _text(p.get("id"), 8).lower(),
                "kind": p["kind"],
                "count": count,
                "to": _text(p.get("to")),
                "fare": _count(p.get("fare"), CREDITS_MAX) or 0,
                "from": _text(p.get("from")),
            }
        )
    hired = []
    for c in raw.get("crew_hired") or [] if isinstance(raw.get("crew_hired"), list) else []:
        if isinstance(c, Mapping) and _text(c.get("name")):
            hired.append(
                {
                    "name": _text(c.get("name")),
                    "role": _text(c.get("role")),
                    "salary": _count(c.get("salary"), CREDITS_MAX) or 0,
                }
            )
    # A missing or repeated id gets a fresh one, so a lot is never sold for another.
    seen: set[str] = set()
    for item in (*hold, *passengers):
        if not item["id"] or item["id"] in seen:
            n = 1
            while f"c{n}" in seen or any(x["id"] == f"c{n}" for x in (*hold, *passengers)):
                n += 1
            item["id"] = f"c{n}"
        seen.add(item["id"])
    # Kept only when there is something to keep, so a ship that never traded stays as it was.
    for key, items, cap in (
        ("hold", hold, HOLD_MAX),
        ("passengers", passengers, PASSENGERS_MAX),
        ("crew_hired", hired, HIRED_MAX),
    ):
        if items:
            out[key] = items[:cap]
    bill = raw.get("last_month")
    if isinstance(bill, Mapping) and bill:
        out["last_month"] = {
            _text(k, 40): n for k, v in bill.items() if (n := _count(v, CREDITS_MAX)) is not None
        }


def tons_cost_words(lot: Mapping[str, Any]) -> str:
    if lot.get("kind") == "goods":
        each = math.floor(int(lot.get("cost") or 0) / max(1, int(lot.get("tons") or 1)))
        return f"{lot.get('name')} {lot.get('tons')} t (paid Cr{each:,}/t)"
    pay = int(lot.get("pay") or 0)
    return f"{lot.get('name')} {lot.get('tons')} t to {lot.get('to')} (Cr{pay:,} on delivery)"
