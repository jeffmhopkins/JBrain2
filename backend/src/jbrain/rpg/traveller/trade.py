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
SKILL_LEVEL_MAX: Final = 6
# A market found at a world stands for a week of game time: the book's search takes days, so a
# second search sooner would only be a free re-roll of the same traffic or prices.
MARKET_SECONDS: Final = 7 * 86_400
# p210: each earlier supplier (or buyer) search on a world in the same month is DM-1 to the next.
DEAL_SECONDS: Final = 28 * 86_400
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
    """The trade classifications a UWP earns from the world's numbers. De, Lo, Lt, Ni and Wa
    follow the 2022 update's thresholds rather than the 2020 printing's p228 table, which
    read literally makes an empty world Lo, Lt and Ni (TRAVELLER_RULINGS.md); the rest are
    p228's. A book that prints a world's codes overrides these (`world` takes `codes`)."""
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
        ("In", a in (0, 1, 2, 4, 7, 9) and p >= 9),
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

# The tables' ids in the rules pack. Their rows are the owner's extraction of the book: each DM
# row is typed (`applies`, `field`, `min`, ...) or worded as the book words it ("Starport A",
# "World Population 6-7"), and the words are read by the patterns below.
FARES: Final = "passage_and_freight_costs"
PASSENGER_DMS: Final = "passenger_traffic_dms"
FREIGHT_DMS: Final = "freight_traffic_dms"
LOT_SIZES: Final = "freight_lot_sizes"
MAIL: Final = "mail"
RUNNING: Final = "running_cost_summary"


def _entry(pack: RulesPack | None, table_id: str) -> Mapping[str, Any] | None:
    return pack.section("reference_tables").get(table_id) if pack is not None else None


def _rows(pack: RulesPack | None, table_id: str) -> list[Mapping[str, Any]]:
    """A reference table's rows, or a refusal that names what the pack lacks."""
    entry = _entry(pack, table_id)
    rows = entry.get("rows") if entry is not None else None
    if not isinstance(rows, list) or not rows:
        raise RuleError(
            f"The rules pack has no {table_id} table, so the engine can't run this yet."
        )
    return [r for r in rows if isinstance(r, Mapping)]


def _int(v: Any) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _first(row: Mapping[str, Any], *keys: str) -> int | None:
    """The first of `keys` the row gives as a whole number (`high` or the pack's `high_cr`)."""
    return next((v for k in keys if (v := _int(row.get(k))) is not None), None)


def _credits(text: Any) -> int | None:
    m = re.search(r"Cr\s?([\d,]+)", str(text or ""))
    return int(m.group(1).replace(",", "")) if m else None


def fares(pack: RulesPack | None, parsecs: int) -> dict[str, int]:
    """The fare for each passage and the freight rate per ton, for a trip of so many parsecs."""
    if isinstance(parsecs, bool) or not isinstance(parsecs, int) or not 1 <= parsecs <= PARSECS_MAX:
        raise RuleError(f"parsecs is a whole number 1 to {PARSECS_MAX}.")
    for row in _rows(pack, FARES):
        if _int(row.get("parsecs")) == parsecs:
            got = {k: _first(row, k, f"{k}_cr") for k in PASSAGES}
            got["freight"] = _first(row, "freight", "freight_per_ton_cr")
            return {k: v for k, v in got.items() if v is not None}
    raise RuleError(f"The rules pack's {FARES} has no row for {parsecs} parsecs.")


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


_TYPED: Final = ("applies", "field", "zone", "code", "skill", "freight_dm_min", "freight_dm_max")
_WORDS: Final = (
    (re.compile(r"effect of", re.I), lambda m: {"skip": True}),
    (re.compile(r"steward", re.I), lambda m: {"skill": "steward"}),
    (re.compile(r"rolling for (\w+)", re.I), lambda m: {"applies": [m[1].lower()]}),
    (
        re.compile(r"population (\d+)\s*-\s*(\d+)", re.I),
        lambda m: {"field": "population", "min": int(m[1]), "max": int(m[2])},
    ),
    (
        re.compile(r"population (\d+) or less", re.I),
        lambda m: {"field": "population", "max": int(m[1])},
    ),
    (
        re.compile(r"population (\d+) or more", re.I),
        lambda m: {"field": "population", "min": int(m[1])},
    ),
    (
        re.compile(r"starport (?:class )?([A-EX])\b", re.I),
        lambda m: {"field": "starport", "codes": [m[1].upper()]},
    ),
    (
        re.compile(r"(?:tech level|TL)(?: of)? (\d+) or less", re.I),
        lambda m: {"field": "tech", "max": int(m[1])},
    ),
    (
        re.compile(r"(?:tech level|TL)(?: of)? (\d+) or more", re.I),
        lambda m: {"field": "tech", "min": int(m[1])},
    ),
    (re.compile(r"(amber|red) zone", re.I), lambda m: {"zone": m[1].lower()}),
    (
        re.compile(r"freight traffic DM ([+-]?\d+) or less", re.I),
        lambda m: {"freight_dm_max": int(m[1])},
    ),
    (
        re.compile(r"freight traffic DM ([+-]?\d+) to ([+-]?\d+)", re.I),
        lambda m: {"freight_dm_min": int(m[1]), "freight_dm_max": int(m[2])},
    ),
    (
        re.compile(r"freight traffic DM ([+-]?\d+) or more", re.I),
        lambda m: {"freight_dm_min": int(m[1])},
    ),
    (re.compile(r"\barmed\b", re.I), lambda m: {"armed": True}),
    (re.compile(r"social standing", re.I), lambda m: {"soc": True}),
    (re.compile(r"naval or scout rank", re.I), lambda m: {"rank": True}),
)


def _condition(row: Mapping[str, Any]) -> dict[str, Any]:
    """What a DM row asks of a search, typed or read from its words. A row the engine can't
    read is skipped: the referee adds it to the check if it applies."""
    if any(k in row for k in (*_TYPED, "armed", "soc", "rank")):
        return dict(row)
    text = str(row.get("text") or row.get("name") or "")
    for pattern, make in _WORDS:
        m = pattern.search(text)
        if m:
            return {**make(m), "dm": row.get("dm")}
    return {"skip": True}


def _holds(cond: Mapping[str, Any], world: World) -> bool:
    if cond.get("zone") is not None and str(cond["zone"]).lower() != world.zone:
        return False
    if cond.get("code") is not None and str(cond["code"])[:2].capitalize() not in world.codes:
        return False
    field = cond.get("field")
    if field is None:
        return True
    if field not in UWP_FIELDS:
        return False
    code = world.value(str(field))
    codes = cond.get("codes")
    if isinstance(codes, list):
        return code.upper() in {str(c).upper() for c in codes}
    if field == "starport":
        return False
    v = level(code)
    low, high = _int(cond.get("min")), _int(cond.get("max"))
    return (low is None or v >= low) and (high is None or v <= high)


def traffic_dms(
    pack: RulesPack | None,
    kind: str,
    world: World,
    *,
    skill_levels: Mapping[str, int] | None = None,
    freight_dm: int | None = None,
    armed: bool = False,
    soc_dm: int = 0,
    rank: int = 0,
) -> list[DM]:
    """The DMs on one traffic roll at `world`: `kind` is a passage (high, ...), a lot size
    (major, ...), `freight` for the freight DMs every lot shares, or `mail`. The search
    check's Effect is the caller's to add."""
    if kind in PASSAGES:
        table, group = PASSENGER_DMS, "passengers"
    elif kind in (*FREIGHT, "freight"):
        table, group = FREIGHT_DMS, "freight"
    else:
        table, group = MAIL, "mail"
    out: list[DM] = []
    for row in _rows(pack, table):
        cond = _condition(row)
        if cond.get("skip"):
            continue
        applies = cond.get("applies")
        if isinstance(applies, list) and not {str(a).lower() for a in applies} & {kind, group}:
            continue
        dm = _int(cond.get("dm")) or 0
        label = safe_text(row.get("text") or row.get("name") or row.get("id") or "traffic", 60)
        if cond.get("skill"):
            dm = (skill_levels or {}).get(str(cond["skill"]).casefold(), 0)
        elif cond.get("soc"):
            dm = soc_dm
        elif cond.get("rank"):
            dm = rank
        elif cond.get("armed"):
            if not armed:
                continue
        elif "freight_dm_min" in cond or "freight_dm_max" in cond:
            low, high = _int(cond.get("freight_dm_min")), _int(cond.get("freight_dm_max"))
            if freight_dm is None or (low is not None and freight_dm < low):
                continue
            if high is not None and freight_dm > high:
                continue
        elif not _holds(cond, world):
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
    """The row a total lands on; past either open end of a table that has none, the end row.
    A total in a gap between rows is the pack's mistake, not the top row's price."""
    row = table.row(total)
    if row is not None:
        return row
    ends = sorted(table.rows, key=lambda r: r.low if r.low is not None else -(10**6))
    if ends[0].low is not None and total < ends[0].low:
        return ends[0]
    if ends[-1].high is not None and total > ends[-1].high:
        return ends[-1]
    raise RuleError(f"The rules pack's {table.id} table has no row for {total}.")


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


def _lot_sizes(pack: RulesPack | None) -> dict[str, Any]:
    return {str(r.get("kind") or r.get("roll") or "").lower(): r for r in _rows(pack, LOT_SIZES)}


def find_traffic(
    pack: RulesPack | None,
    origin: World,
    dest: World,
    parsecs: int,
    effect: DM | None,
    rng: random.Random,
    *,
    freight_effect: DM | None = None,
    skill_levels: Mapping[str, int] | None = None,
    armed: bool = False,
    soc_dm: int = 0,
    rank: int = 0,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Who and what wants passage from `origin` to `dest`: each passage class and freight lot
    size rolled on the pack's traffic tables, then mail. Returns the offers and a line per
    roll for the log. `effect` is the searcher's check for passengers; `freight_effect` the
    same check where its skill also serves freight (Broker or Streetwise, not Carouse)."""
    rate = fares(pack, parsecs)
    passenger_table = _dice_table(pack, "passenger_traffic")
    freight_table = _dice_table(pack, "freight_traffic")
    lots = _lot_sizes(pack)
    offers: list[dict[str, Any]] = []
    said: list[str] = []
    taken: set[str] = set()
    base = [effect] if effect is not None else []
    for kind in PASSAGES:
        if kind not in rate:
            continue
        dms = traffic_dms(pack, kind, origin, skill_levels=skill_levels)
        got = _roll(2, [*base, *dms], rng)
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
    cargo_base = [freight_effect] if freight_effect is not None else []
    # Mail reads the freight traffic DM before any lot size's own (a major lot's penalty).
    general = traffic_dms(pack, "freight", origin, skill_levels=skill_levels)
    freight_dm = sum(p.value for p in [*cargo_base, *general])
    if "freight" in rate:
        for kind in FREIGHT:
            size = _expr((lots.get(kind) or {}).get("tons"), f"{kind} lot size")
            if size is None:
                continue
            dms = traffic_dms(pack, kind, origin, skill_levels=skill_levels)
            got = _roll(2, [*cargo_base, *dms], rng)
            expr = _expr(_clamped_row(freight_table, got.total).fields.get("lots"), "lots")
            count = d.roll(expr, rng).total if expr is not None else 0
            # One place is kept for mail, so a busy port's freight never crowds it out.
            count = max(0, min(count, OFFERS_MAX - 1 - len(offers)))
            said.append(f"{kind} freight: {got.words()}: {count} lot(s)")
            for _ in range(count):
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
    mail = _mail(pack, origin, freight_dm, rng, armed=armed, soc_dm=soc_dm, rank=rank)
    if mail is not None:
        offer, line = mail
        said.append(line)
        if offer is not None:
            offers.append({**offer, "id": _offer_id("m", taken), "to": dest.name})
    return offers[:OFFERS_MAX], said


def _mail(
    pack: RulesPack | None,
    world: World,
    freight_dm: int,
    rng: random.Random,
    *,
    armed: bool,
    soc_dm: int,
    rank: int = 0,
) -> tuple[dict[str, Any] | None, str] | None:
    """Mail, where the pack has its rule: the freight DM's band and the mail DMs on 2D against
    the pack's target, then so many containers, each a fixed tonnage and pay."""
    entry = _entry(pack, MAIL)
    if entry is None:
        return None
    rows = entry.get("rows")
    first = rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], Mapping) else {}
    rule = {**first, **entry}
    target = _first(rule, "target")
    if target is None and (m := re.match(r"\s*(\d+)", str(rule.get("target") or ""))):
        target = int(m.group(1))
    tons = _first(rule, "tons", "tons_per_container")
    pay = _first(rule, "pay", "pay_per_container_cr")
    count = _expr(rule.get("containers"), "mail containers")
    if target is None or tons is None or pay is None or count is None:
        raise RuleError("The rules pack's mail table needs target, containers, tons and pay.")
    dms = (
        traffic_dms(
            pack, "mail", world, freight_dm=freight_dm, armed=armed, soc_dm=soc_dm, rank=rank
        )
        if isinstance(rows, list) and rows
        else []
    )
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
    roll: str = ""

    @property
    def common(self) -> bool:
        return "All" in self.availability


# p228's classifications by name. The trade goods table (p212-213) writes a good's codes as
# names, and an extraction that keeps them can't be cut to two letters: "High Tech" would read
# as Hi (High Population), "Low Tech" as Lo and "Non-Industrial" as no code at all.
_CODE_NAMES: Final = {
    "agricultural": "Ag",
    "asteroid": "As",
    "asteroids": "As",
    "barren": "Ba",
    "desert": "De",
    "fluid oceans": "Fl",
    "fluid ocean": "Fl",
    "garden": "Ga",
    "high population": "Hi",
    "high pop": "Hi",
    "high tech": "Ht",
    "ice capped": "Ic",
    "industrial": "In",
    "low population": "Lo",
    "low pop": "Lo",
    "low tech": "Lt",
    "non agricultural": "Na",
    "non industrial": "Ni",
    "poor": "Po",
    "rich": "Ri",
    "vacuum": "Va",
    "water world": "Wa",
}


def code_of(raw: Any) -> str:
    """A trade code as a pack writes it, a code ("Ht") or the book's name ("High Tech",
    "High-Tech +2"), as its two letters."""
    words = re.sub(r"\s*[+-]?\d+\s*$", "", str(raw).strip())
    key = " ".join(words.replace("-", " ").split()).lower()
    return _CODE_NAMES.get(key) or str(raw).strip()[:2].capitalize()


def _dm_key(raw: Any) -> str:
    # A zone DM (p212-213's "Amber Zone +2") is matched against the world's zone, so it keeps
    # its whole word.
    word = str(raw).strip().split()[0] if str(raw).strip() else ""
    if word.lower() in ("amber", "red"):
        return word.capitalize()
    return code_of(raw)


def _dms_map(raw: Any) -> dict[str, int]:
    if not isinstance(raw, Mapping):
        return {}
    return {_dm_key(k): v for k, v in raw.items() if isinstance(v, int) and not isinstance(v, bool)}


def goods(pack: RulesPack | None) -> list[Good]:
    """The pack's trade goods: each `trade` entry with a base price and a tonnage. An entry
    without them (Exotics, whose price the referee sets) is passed over."""
    out: list[Good] = []
    for gid, e in (pack.section("trade") if pack is not None else {}).items():
        price = _first(e, "base_price", "base_price_cr")
        try:
            tons = d.parse(str(e.get("tons") or ""))
        except RuleError:
            continue
        if price is None or price <= 0:
            continue
        avail = e.get("availability")
        codes = tuple(
            "All" if str(c).strip().lower() == "all" else code_of(c)
            for c in (avail if isinstance(avail, list) else [avail] if avail else [])
        )
        out.append(
            Good(
                id=gid,
                name=safe_text(e.get("name") or gid, NAME_MAX),
                availability=codes,
                tons=tons,
                base_price=price,
                purchase=_dms_map(e.get("purchase", e.get("purchase_dm"))),
                sale=_dms_map(e.get("sale", e.get("sale_dm"))),
                illegal=e.get("illegal") is True,
                roll=str(e.get("roll") or e.get("d66") or ""),
            )
        )
    if not out:
        raise RuleError(
            "The rules pack lists no trade goods with prices, so the engine can't run trade yet."
        )
    return out


def require_prices(pack: RulesPack | None) -> None:
    """Refuse, before any check is spent, a deal the pack can't price."""
    goods(pack)
    _dice_table(pack, "modified_price")


def good(pack: RulesPack | None, good_id: str) -> Good | None:
    return next((g for g in goods(pack) if g.id == good_id), None)


def _best(dms: Mapping[str, int], codes: Iterable[str]) -> tuple[str, int] | None:
    held = [(c, dms[c]) for c in codes if c in dms]
    return max(held, key=lambda x: x[1]) if held else None


def _deal_codes(world: World) -> tuple[str, ...]:
    """What a good's DMs are matched against: the world's trade codes and its travel zone."""
    return (*world.codes, world.zone.capitalize()) if world.zone != "green" else world.codes


LAW_LEVELS: Final = "law_level"


def ban_level(pack: RulesPack | None, item: Good) -> int | None:
    """The Law Level a good is banned at, where the book gives one. The law table bans only
    weapons and armor, so only a weapons good has one: p211's own example reads "any weapons"
    against the Military weapons row."""
    if "weapon" not in f"{item.id} {item.name}".lower():
        return None
    table = pack.table(LAW_LEVELS) if pack is not None else None
    for row in table.rows if table is not None else ():
        words = f"{row.text} {row.fields.get('weapons_banned') or ''}".lower()
        if "military weapons" in words and row.low is not None:
            return row.low
    return None


def law_sale_dm(pack: RulesPack | None, item: Good, world: World) -> DM | None:
    """p211: a locally banned good's Sale DM is the world's Law Level less the level it is
    banned at; None where the world doesn't ban it."""
    ban = ban_level(pack, item)
    if ban is None:
        return None
    law = level(world.value("law"))
    if law <= ban:
        return None
    return DM(f"banned at Law {ban}, here Law {law}", law - ban)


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
    codes = _deal_codes(world)
    up = _best(mine, codes)
    # Universally and locally illegal at once: p211 takes whichever Sale DM is higher.
    smuggled = law_sale_dm(pack, item, world) if selling else None
    if smuggled is not None and (up is None or smuggled.value > up[1]):
        dms.append(smuggled)
    elif up is not None:
        dms.append(DM(f"{up[0]} {'sale' if selling else 'purchase'}", up[1]))
    if (down := _best(theirs, codes)) is not None:
        dms.append(DM(f"{down[0]} {'purchase' if selling else 'sale'}", -down[1]))
    faces = d.throw(3, rng)
    total = sum(faces) + sum(p.value for p in dms)
    row = _clamped_row(table, total)
    side = "sale" if selling else "purchase"
    pct = _first(row.fields, side, f"{side}_pct")
    if pct is None:
        raise RuleError("The rules pack's modified_price rows need purchase and sale percents.")
    per_ton = max(1, item.base_price * pct // 100)
    parts = ", ".join(f"{p.source} {p.value:+d}" for p in dms if p.value)
    return per_ton, f"3D {list(faces)}{', ' + parts if parts else ''} = {total}: {pct}%"


def available(pack: RulesPack | None, world: World, *, black_market: bool = False) -> list[Good]:
    """Goods a supplier at this world has for certain: the common ones and those its codes
    make; illegal ones only from a black market supplier."""
    return [
        g
        for g in goods(pack)
        if (g.common or set(g.availability) & set(world.codes)) and (black_market or not g.illegal)
    ]


def find_goods(
    pack: RulesPack | None,
    world: World,
    broker: DM,
    rng: random.Random,
    *,
    black_market: bool = False,
    extra: Sequence[DM] = (),
) -> tuple[list[dict[str, Any]], list[str]]:
    """A supplier's goods: those `available` names, then 1D more rolled on D66 by each good's
    `roll` (an illegal good's only for a black market supplier; a repeat adds more of it).
    Each lot's tons are rolled and its price per ton set by `price`."""
    every = goods(pack)
    sure = available(pack, world, black_market=black_market)
    by_roll = {g.roll: g for g in every if g.roll}
    lots: dict[str, int] = {}
    said: list[str] = []
    for g in sure:
        lots[g.id] = max(1, min(TONS_MAX, d.roll(g.tons, rng).total))
    extra_rolls = d.throw(1, rng)[0]
    for _ in range(extra_rolls):
        faces = d.throw(2, rng)
        key = f"{faces[0]}{faces[1]}"
        g = by_roll.get(key)
        if g is None or (g.illegal and not black_market):
            said.append(f"random good {key}: none")
            continue
        more = max(1, d.roll(g.tons, rng).total)
        lots[g.id] = min(TONS_MAX, lots.get(g.id, 0) + more)
        said.append(f"random good {key}: {g.name}")
    offers: list[dict[str, Any]] = []
    taken: set[str] = set()
    named = {g.id: g for g in every}
    for gid, tons in lots.items():
        g = named[gid]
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
    """Tons free in the hold, after the cargo and the room passengers take there, or None for
    a ship whose sheet gives no cargo capacity."""
    cap = ship.get("cargo")
    return None if not isinstance(cap, int) else cap - hold_tons(ship) - passenger_space(ship)[1]


def low_berths_free(ship: Mapping[str, Any]) -> int | None:
    cap = ship.get("low_berths")
    if not isinstance(cap, int):
        return None
    used = sum(
        int(p.get("count") or 0) for p in ship.get("passengers") or [] if p.get("kind") == "low"
    )
    return cap - used


# p149 and p206: four basic passengers share a stateroom, or each takes 2 t of spare room; a
# high passenger brings a ton of baggage.
BASIC_PER_STATEROOM: Final = 4
BASIC_TONS: Final = 2
HIGH_BAGGAGE_TONS: Final = 1
# p149: a Steward level per ten high and per hundred middle; Steward 0 serves ten middle.
HIGH_PER_STEWARD: Final = 10
MIDDLE_PER_STEWARD: Final = 100
MIDDLE_PER_STEWARD_0: Final = 10


def _aboard(ship: Mapping[str, Any], kind: str) -> int:
    return sum(
        int(p.get("count") or 0) for p in ship.get("passengers") or [] if p.get("kind") == kind
    )


def _passenger_rooms(ship: Mapping[str, Any]) -> int | None:
    """Staterooms the sheet leaves for passengers: its count less one per hired hand. A
    generous bound (the Travellers' own cabins are the referee's call), but it stops a ship
    boarding more fares than it has rooms."""
    cap = ship.get("staterooms")
    return cap - len(ship.get("crew_hired") or []) if isinstance(cap, int) else None


def passenger_space(ship: Mapping[str, Any]) -> tuple[int, int]:
    """The staterooms and hold tons the passengers aboard take. High and middle passengers
    each take a stateroom first; basic ones crowd four to a room left over, and the rest
    bunk in the hold."""
    high, middle, basic = (_aboard(ship, k) for k in ("high", "middle", "basic"))
    cap = _passenger_rooms(ship)
    rooms = high + middle
    shared = basic if cap is None else min(basic, max(0, cap - rooms) * BASIC_PER_STATEROOM)
    rooms += -(-shared // BASIC_PER_STATEROOM)
    return rooms, high * HIGH_BAGGAGE_TONS + (basic - shared) * BASIC_TONS


def staterooms_free(ship: Mapping[str, Any]) -> int | None:
    """Staterooms no passenger has yet, crowded basic passengers included."""
    cap = _passenger_rooms(ship)
    return None if cap is None else cap - passenger_space(ship)[0]


def steward_need(high: int, middle: int) -> int:
    return -(-high // HIGH_PER_STEWARD) + -(-middle // MIDDLE_PER_STEWARD)


def _check_berths(ship: Mapping[str, Any], stewards: tuple[int, bool] | None) -> None:
    """Refuse a passenger list the ship can't carry: more baggage and bunks than the hold, or
    more service than its stewards' levels give (`stewards` is the crew's Steward levels
    summed, and whether anyone has the skill at all; None skips the check)."""
    high, middle = _aboard(ship, "high"), _aboard(ship, "middle")
    free = room(ship)
    if free is not None and free < 0:
        raise RuleError(
            "The hold can't take them: each high passenger brings a ton of baggage, and each"
            f" basic passenger past four to a free stateroom takes {BASIC_TONS} t."
        )
    if stewards is None:
        return
    levels, any_steward = stewards
    need = steward_need(high, middle)
    if need <= levels or (high == 0 and middle <= MIDDLE_PER_STEWARD_0 and any_steward):
        return
    raise RuleError(
        f"{high} high and {middle} middle passenger(s) need {need} level(s) of Steward (one per"
        f" {HIGH_PER_STEWARD} high, one per {MIDDLE_PER_STEWARD} middle; Steward 0 serves"
        f" {MIDDLE_PER_STEWARD_0} middle); the crew has {levels}. Hire a steward (upkeep hire)."
    )


def _lot_id(ship: Mapping[str, Any]) -> str:
    taken = {str(x.get("id")) for x in (*(ship.get("hold") or []), *(ship.get("passengers") or []))}
    n = 1
    while f"c{n}" in taken:
        n += 1
    return f"c{n}"


def take(
    ship: dict[str, Any],
    offer: Mapping[str, Any],
    *,
    tons: int | None = None,
    origin: str,
    stewards: tuple[int, bool] | None = None,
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
        cap = _passenger_rooms(ship)
        if kind in ("high", "middle") and cap is not None:
            taken = _aboard(ship, "high") + _aboard(ship, "middle")
            if taken + count > cap:
                raise RuleError(f"Only {max(0, cap - taken)} stateroom(s) are free for passengers.")
        if kind != "low":
            _check_berths({**ship, "passengers": [*(ship.get("passengers") or []), made]}, stewards)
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


def deliver(ship: dict[str, Any], world: str, *, late_cut: int = 0) -> tuple[int, list[str]]:
    """Everything bound for `world` leaves the ship and its pay comes due: the passengers'
    fares and the freight and mail pay, each freight lot's cut by `late_cut` percent when it
    arrives late (p208: 1D+4 x 10%, rolled by the caller). Returns the credits and a line per
    item."""
    if not 0 <= late_cut <= 100:
        raise RuleError("late_cut is a percentage, 0 to 100.")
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
            due = int(lot["pay"])
            late = ""
            if late_cut and lot.get("kind") in FREIGHT:
                due = due * (100 - late_cut) // 100
                late = f", {late_cut}% off for lateness"
            paid += due
            said.append(f"{lot['name']} ({lot['tons']} t) Cr{due:,}{late}")
        else:
            keep_h.append(lot)
    if not said:
        raise RuleError(f"Nothing aboard is bound for {world}.")
    ship["passengers"], ship["hold"] = keep_p, keep_h
    return paid, said


def running(pack: RulesPack | None) -> tuple[dict[str, int], dict[str, int]]:
    """Life support rates (`person`, `low_berth`, `stateroom`) and salaries by role, from the
    pack's running cost table: typed (`id` or `role` with `monthly`) or as the book words it
    ("Salary: Pilot", "Cr1000 per stateroom, ... Cr100 per low berth")."""
    rates: dict[str, int] = {}
    salaries: dict[str, int] = {}
    for row in _rows(pack, RUNNING):
        text = " ".join(str(row.get("text") or "").split())
        cost = row.get("monthly", row.get("monthly_cost"))
        if row.get("role") or text.lower().startswith("salary"):
            role = str(row.get("role") or text.split(":", 1)[-1]).strip().casefold()
            pay = _int(cost) if _int(cost) is not None else _credits(cost)
            if role and pay is not None:
                salaries[role] = pay
        elif row.get("id") in ("person", "low_berth", "stateroom") and _int(cost) is not None:
            rates[str(row["id"])] = int(cost)
        elif "life support" in text.lower():
            for amount, what in re.findall(r"Cr\s?([\d,]+) per ([a-z ]+?)(?:,|$)", str(cost)):
                key = {"person": "person", "low berth": "low_berth", "stateroom": "stateroom"}
                if what.strip() in key:
                    rates[key[what.strip()]] = int(amount.replace(",", ""))
    return rates, salaries


FACILITIES: Final = "starport_facilities"
FUEL_KINDS: Final = ("refined", "unrefined")


def fuel_prices(pack: RulesPack | None) -> dict[str, int]:
    """Credits a ton of refined and of unrefined fuel, from the running cost table's Fuel row:
    typed (`refined`, `unrefined`) or as the book words it ("Cr500 per refined ton, ...")."""
    for row in _rows(pack, RUNNING):
        text = " ".join(str(row.get("text") or row.get("id") or "").split()).lower()
        if not text.startswith("fuel"):
            continue
        got = {k: v for k in FUEL_KINDS if (v := _int(row.get(k))) is not None}
        words = str(row.get("monthly", row.get("monthly_cost")) or "")
        for amount, kind in re.findall(r"Cr\s?([\d,]+) per (refined|unrefined) ton", words, re.I):
            got.setdefault(kind.lower(), int(amount.replace(",", "")))
        if len(got) == len(FUEL_KINDS):
            return got
    raise RuleError(f"The rules pack's {RUNNING} has no fuel prices, so fuel can't be sold.")


def _port_row(pack: RulesPack | None, port: str) -> Mapping[str, Any]:
    for row in _rows(pack, FACILITIES):
        if str(row.get("roll") or row.get("class") or "").strip().upper() == port.upper():
            return row
    raise RuleError(f"The rules pack's {FACILITIES} has no class {port} starport.")


def port_fuel(pack: RulesPack | None, port: str) -> str | None:
    """The fuel a class of starport sells: refined, unrefined, or None."""
    words = str(_port_row(pack, port).get("fuel") or "").strip().lower()
    return next((k for k in ("unrefined", "refined") if words.startswith(k)), None)


def berthing_cost(pack: RulesPack | None, port: str, rng: random.Random) -> tuple[int, str]:
    """A class of starport's berthing fee, rolled from its row ("1D x Cr500"); 0 where it is
    free. Returns the credits and the roll in words."""
    words = str(_port_row(pack, port).get("berthing_cost") or "").strip()
    m = re.match(r"(\d*D\d*)\s*[x×*]\s*Cr\s?([\d,]+)", words, re.I)
    if m is None:
        if _credits(words) is not None:
            return int(_credits(words) or 0), words
        return 0, "free"
    got = d.roll(d.parse(m[1]), rng)
    each = int(m[2].replace(",", ""))
    return got.total * each, f"{m[1]} {list(got.dice)} x Cr{each:,}"


def salary(pack: RulesPack | None, role: str) -> int | None:
    return running(pack)[1].get(" ".join(str(role).split()).casefold())


def month(
    pack: RulesPack | None,
    ship: Mapping[str, Any],
    travellers: int,
    *,
    maintenance: bool = True,
) -> dict[str, int]:
    """A month's running costs, by item: the mortgage payment and maintenance from the ship's
    sheet (unless the crew skip it), life support (every stateroom, and everyone aboard not in
    a low berth; each occupied low berth at its own rate) and the hired crew's pay."""
    out: dict[str, int] = {}
    if isinstance(ship.get("payment"), int) and ship["payment"]:
        out["payment"] = int(ship["payment"])
    if maintenance and isinstance(ship.get("maintenance"), int) and ship["maintenance"]:
        out["maintenance"] = int(ship["maintenance"])
    rates = running(pack)[0]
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
            hand = {
                "name": _text(c.get("name")),
                "role": _text(c.get("role")),
                "salary": _count(c.get("salary"), CREDITS_MAX) or 0,
            }
            if (lvl := _count(c.get("level"), SKILL_LEVEL_MAX)) is not None:
                hand["level"] = lvl
            hired.append(hand)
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
