// The crew's ship and the worlds it has seen (docs/mocks/traveller/b-coach.html "Ship" and
// world.html, variant B): the ship as tiles, its crew and its money; a world as its UWP with
// each digit decoded on its own row in the rules pack's words. Every number is the engine's,
// and only a world the referee has put on the card shows.

import { useEffect, useState } from "react";
import {
  type TravellerMarket,
  type TravellerShip,
  type TravellerTerm,
  type TravellerWorld,
  api,
} from "../../api/client";
import { Sheet } from "../../components/Sheet";
import { title } from "../game";
import type { Terms } from "./TravellerPlay";
import { TermInfo } from "./bits";

const FIELDS: { id: string; name: string; names: string[] }[] = [
  { id: "starport", name: "Starport", names: ["starport"] },
  { id: "size", name: "Size", names: ["size", "world size"] },
  { id: "atmosphere", name: "Atmosphere", names: ["atmosphere"] },
  { id: "hydrographics", name: "Hydrographics", names: ["hydrographics"] },
  { id: "population", name: "Population", names: ["population"] },
  { id: "government", name: "Government", names: ["government"] },
  { id: "law", name: "Law level", names: ["law level", "law"] },
  { id: "tech", name: "Tech level", names: ["tech level", "technology level", "tl"] },
];

/** A ship from state, read defensively: a dice-pool ship or none gives null. */
export function travellerShip(raw: unknown): TravellerShip | null {
  if (!raw || typeof raw !== "object") return null;
  const ship = raw as TravellerShip & { systems?: unknown };
  return typeof ship.name === "string" && ship.name && !ship.systems ? ship : null;
}

/** Each UWP field's digit, in order: seven before the dash, the tech level after it. */
export function uwpDigits(uwp: string): { id: string; code: string }[] {
  const [head = "", tech = ""] = uwp.split("-");
  return FIELDS.map((f, i) => ({ id: f.id, code: i < 7 ? (head[i] ?? "?") : tech || "?" }));
}

function money(n: number | undefined): string {
  if (n === undefined) return "";
  return n < 0 ? `−Cr${(-n).toLocaleString("en")}` : `Cr${n.toLocaleString("en")}`;
}

function Tile({
  value,
  label,
  term,
}: {
  value: string;
  label: string;
  term?: TravellerTerm | undefined;
}) {
  return (
    <div>
      <b>{value}</b>
      <span className="tv-with-info">
        {label}
        <TermInfo term={term} />
      </span>
    </div>
  );
}

/** The ship's tiles, in the mock's order, each only where the ship has it. */
export function shipTiles(ship: TravellerShip): { key: string; value: string; label: string }[] {
  const out: { key: string; value: string; label: string }[] = [];
  if (ship.tons !== undefined) out.push({ key: "tons", value: `${ship.tons}`, label: "dTons" });
  if (ship.jump !== undefined) out.push({ key: "jump", value: `J-${ship.jump}`, label: "Jump" });
  if (ship.thrust !== undefined)
    out.push({ key: "thrust", value: `${ship.thrust}G`, label: "Thrust" });
  if (ship.hull !== undefined)
    out.push({ key: "hull", value: `${ship.hull_now ?? ship.hull}/${ship.hull}`, label: "Hull" });
  if (ship.fuel !== undefined) {
    const raw = ship.fuel_unrefined ?? 0;
    out.push({
      key: "fuel",
      value: `${ship.fuel_now ?? ship.fuel}/${ship.fuel}`,
      label: raw > 0 ? `Fuel t (${raw} unrefined)` : "Fuel t",
    });
  }
  if (ship.cargo !== undefined)
    out.push({ key: "cargo", value: `${ship.cargo}`, label: "Cargo t" });
  if (ship.armour !== undefined) {
    const lost = ship.damage?.armour_lost ?? 0;
    out.push({ key: "armour", value: `${Math.max(0, ship.armour - lost)}`, label: "Armor" });
  }
  return out;
}

const TILE_TERMS: Record<string, string[]> = {
  tons: ["dton", "displacement ton", "dtons"],
  jump: ["jump", "jump drive"],
  thrust: ["thrust", "manoeuvre drive", "maneuver drive"],
  hull: ["hull", "hull points"],
  fuel: ["fuel"],
  cargo: ["cargo"],
  armour: ["armour", "ship armour"],
};

const WEEK_SECONDS = 7 * 86_400;

const BILL: Record<string, string> = {
  payment: "Payment",
  maintenance: "Maintenance",
  "life support": "Life support",
  "crew salaries": "Crew salaries",
};

/** The hold's lots, one line each: goods with what they cost, freight and mail with their pay. */
export function holdLines(ship: TravellerShip): { key: string; name: string; line: string }[] {
  return (ship.hold ?? []).map((lot) => ({
    key: lot.id,
    name: `${lot.name} · ${lot.tons} t`,
    line:
      lot.kind === "goods"
        ? `Bought${lot.from ? ` at ${lot.from}` : ""} for ${money(lot.cost ?? 0)}`
        : `To ${lot.to ?? "?"}, pays ${money(lot.pay ?? 0)} on delivery`,
  }));
}

/** An offer at the world the crew is at, in a line. */
export function offerLine(o: TravellerMarket["offers"][number]): string {
  if (o.kind === "goods")
    return `${o.name ?? "Goods"}: ${o.tons ?? 0} t at ${money(o.price ?? 0)}/t${
      o.illegal ? " (illegal)" : ""
    }`;
  if (o.count !== undefined)
    return `${o.count} ${o.kind} passenger${o.count === 1 ? "" : "s"} to ${o.to ?? "?"}, ${money(
      o.fare ?? 0,
    )} each`;
  return `${o.kind === "mail" ? "Mail" : `${o.kind[0]?.toUpperCase()}${o.kind.slice(1)} freight`} ${
    o.tons ?? 0
  } t to ${o.to ?? "?"}, pays ${money(o.pay ?? 0)}`;
}

function Rows({
  label,
  rows,
}: {
  label: string;
  rows: { key: string; name: string; line: string }[];
}) {
  if (rows.length === 0) return null;
  return (
    <>
      <span className="rpg-label">{label}</span>
      <section className="rpg-card rpg-pad">
        {rows.map((r) => (
          <div key={r.key} className="rpg-kv">
            <b>{r.name}</b>
            <span className="rpg-f">{r.line}</span>
          </div>
        ))}
      </section>
    </>
  );
}

export function ShipSheet({
  ship,
  crew,
  terms,
  market,
  now,
  onClose,
}: {
  ship: TravellerShip;
  /** Who is aboard, by name with a line under it ("you", "Persona"). */
  crew: { key: string; name: string; line: string }[];
  terms: Terms;
  /** What is on offer where the crew is, in a game. */
  market?: TravellerMarket | undefined;
  /** The game's clock in seconds, which says which offers still stand. */
  now?: number | undefined;
  onClose: () => void;
}) {
  const tiles = shipTiles(ship);
  const used = (ship.hold ?? []).reduce((n, lot) => n + lot.tons, 0);
  const hired = (ship.crew_hired ?? []).map((c) => ({
    key: `hired-${c.name}`,
    name: c.name,
    line: `${c.role}, hired at ${money(c.salary)} / mo`,
  }));
  const bill = Object.entries(ship.last_month ?? {}).filter(([k]) => k !== "total");
  // The offers where the crew last looked; another world's wait until they are back there.
  const here = (market?.offers ?? []).filter(
    (o) =>
      (!o.at || o.at === market?.world) &&
      (now === undefined || o.found === undefined || now - o.found < WEEK_SECONDS),
  );
  return (
    <Sheet title={ship.name} onClose={onClose}>
      <div className="rpg-form">
        <section className="rpg-card rpg-pad tv-ship">
          {(ship.class_name || ship.class) && (
            <span className="rpg-f">{ship.class_name ?? ship.class}</span>
          )}
          <div className="tv-ship-hd">
            <b>{ship.name}</b>
            <span className="rpg-badge dim">{ship.where || "Where unknown"}</span>
          </div>
          {tiles.length > 0 ? (
            <div className="tv-stat">
              {tiles.map((t) => (
                <Tile
                  key={t.key}
                  value={t.value}
                  label={t.label}
                  term={terms.find(...(TILE_TERMS[t.key] ?? []))}
                />
              ))}
            </div>
          ) : (
            <p className="rpg-f">The setting gives this ship no numbers yet.</p>
          )}
        </section>
        <ShipCombat ship={ship} terms={terms} />
        <Rows label="Crew" rows={[...crew, ...hired]} />
        <Rows
          label={
            ship.cargo !== undefined ? `Hold · ${used} of ${ship.cargo} t` : `Hold · ${used} t`
          }
          rows={holdLines(ship)}
        />
        <Rows
          label="Passengers"
          rows={(ship.passengers ?? []).map((p) => ({
            key: p.id,
            name: `${p.count} ${p.kind}`,
            line: `To ${p.to}, ${money(p.fare)} each on arrival`,
          }))}
        />
        {market && here.length > 0 && (
          <Rows
            label={`On offer at ${market.world}`}
            rows={here.map((o) => ({ key: o.id, name: o.id, line: offerLine(o) }))}
          />
        )}
        <span className="rpg-label">Money</span>
        <section className="rpg-card rpg-pad">
          {ship.payment !== undefined && (
            <div className="rpg-kv">
              <span className="rpg-f tv-with-info">
                Monthly payment
                <TermInfo term={terms.find("mortgage", "ship payment", "payment")} />
              </span>
              <b className="tv-mono">{money(ship.payment)}</b>
            </div>
          )}
          {ship.maintenance !== undefined && (
            <div className="rpg-kv">
              <span className="rpg-f tv-with-info">
                Maintenance
                <TermInfo term={terms.find("maintenance", "upkeep")} />
              </span>
              <b className="tv-mono">{money(ship.maintenance)} / mo</b>
            </div>
          )}
          {(ship.maintenance_skipped ?? 0) > 0 && (
            <div className="rpg-kv">
              <span className="rpg-f">Maintenance skipped</span>
              <b className="tv-mono">{ship.maintenance_skipped} mo behind</b>
            </div>
          )}
          {bill.length > 0 && (
            <div className="rpg-kv">
              <span className="rpg-f">
                Last month: {bill.map(([k, v]) => `${BILL[k] ?? k} ${money(v)}`).join(", ")}
              </span>
              <b className="tv-mono">{money(ship.last_month?.total ?? 0)}</b>
            </div>
          )}
          <div className="rpg-kv">
            <span className="rpg-f">Ship's account</span>
            <b className="tv-mono">{money(ship.account ?? 0)}</b>
          </div>
        </section>
      </div>
    </Sheet>
  );
}

/** What the ship fights with and what fights have broken, until it is repaired. */
export function ShipCombat({ ship, terms }: { ship: TravellerShip; terms: Terms }) {
  const crits = Object.entries(ship.crits ?? {});
  const guns = ship.damage?.guns ?? {};
  const lost = ship.damage?.thrust_lost ?? 0;
  if (!ship.weapons?.length && !ship.sensors && crits.length === 0 && !lost) return null;
  return (
    <>
      <span className="rpg-label">Combat</span>
      <section className="rpg-card rpg-pad">
        {ship.sensors && (
          <div className="rpg-kv">
            <span className="rpg-f tv-with-info">
              Sensors
              <TermInfo term={terms.find("sensors")} />
            </span>
            <b>{title(ship.sensors)}</b>
          </div>
        )}
        {(ship.weapons ?? []).map((w, i) => (
          <div key={`${i}-${w.name}`} className="rpg-kv">
            <span className="rpg-f">{w.name}</span>
            <b className="tv-mono">
              {w.damage || "Defensive"} · {title(w.range)}
              {guns[w.name] ? ` · ${guns[w.name]}` : ""}
            </b>
          </div>
        ))}
        {lost > 0 && (
          <div className="rpg-kv">
            <span className="rpg-f">Thrust lost</span>
            <b className="tv-mono">−{lost}</b>
          </div>
        )}
        {crits.length > 0 && (
          <div className="tv-chips" aria-label="Critical hits">
            {crits.map(([loc, sev]) => (
              <span key={loc} className="rpg-badge amber">
                {title(loc)} {sev}
              </span>
            ))}
          </div>
        )}
      </section>
    </>
  );
}

/** The pack's words for each UWP code, read once per pack. */
export function useUwpCodes(pack: string | undefined): Record<string, Record<string, string>> {
  const [codes, setCodes] = useState<Record<string, Record<string, string>>>({});
  useEffect(() => {
    if (!pack) return;
    let live = true;
    api
      .travellerUwp(pack)
      .then((c) => {
        if (live) setCodes(c);
      })
      // A pack with no words for the codes still shows each digit and its field.
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [pack]);
  return codes;
}

export function WorldCard({
  world,
  codes,
  terms,
}: {
  world: TravellerWorld;
  codes: Record<string, Record<string, string>>;
  terms: Terms;
}) {
  const digits = uwpDigits(world.uwp);
  return (
    <article className="rpg-card rpg-pad tv-world" aria-label={world.name}>
      <div className="tv-ship-hd">
        <b>{world.name}</b>
        <span className="tv-uwp tv-with-info">
          {world.uwp}
          <TermInfo term={terms.find("uwp", "universal world profile")} />
        </span>
      </div>
      {world.note && <span className="rpg-f">{world.note}</span>}
      {(world.codes?.length || (world.zone && world.zone !== "green")) && (
        <div className="tv-codes">
          {world.codes?.map((c) => (
            <span key={c} className="rpg-badge dim tv-with-info">
              {c}
              <TermInfo term={terms.find(c, `${c} trade code`)} />
            </span>
          ))}
          {world.zone && world.zone !== "green" && (
            <span className="rpg-badge">{`${world.zone[0]?.toUpperCase()}${world.zone.slice(1)} zone`}</span>
          )}
        </div>
      )}
      <div className="tv-dec">
        {digits.map((d, i) => {
          const field = FIELDS[i];
          if (!field) return null;
          const meaning = codes[d.id]?.[d.code.toUpperCase()];
          return (
            <div key={d.id} className="tv-dec-row">
              <span className="tv-dec-c">{d.code}</span>
              <span className="tv-grow">
                <b className="tv-with-info">
                  {field.name}
                  <TermInfo term={terms.find(...field.names)} />
                </b>
                {meaning && <span className="rpg-f">{meaning}</span>}
              </span>
            </div>
          );
        })}
      </div>
    </article>
  );
}

export function WorldsSheet({
  worlds,
  pack,
  terms,
  onClose,
}: {
  worlds: TravellerWorld[];
  pack: string | undefined;
  terms: Terms;
  onClose: () => void;
}) {
  const codes = useUwpCodes(pack);
  return (
    <Sheet title="Worlds" onClose={onClose}>
      <div className="rpg-form">
        {worlds.length === 0 ? (
          <p className="rpg-f">No worlds yet. A world shows here once the crew has seen it.</p>
        ) : (
          [...worlds]
            .reverse()
            .map((w) => <WorldCard key={w.name} world={w} codes={codes} terms={terms} />)
        )}
      </div>
    </Sheet>
  );
}
