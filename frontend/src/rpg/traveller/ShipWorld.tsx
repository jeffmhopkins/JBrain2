// The crew's ship and the worlds it has seen (docs/mocks/traveller/b-coach.html "Ship" and
// world.html, variant B): the ship as tiles, its crew and its money; a world as its UWP with
// each digit decoded on its own row in the rules pack's words. Every number is the engine's,
// and only a world the referee has put on the card shows.

import { useEffect, useState } from "react";
import { type TravellerShip, type TravellerTerm, type TravellerWorld, api } from "../../api/client";
import { Sheet } from "../../components/Sheet";
import type { Terms } from "./TravellerPlay";
import { title } from "../game";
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
  if (ship.fuel !== undefined)
    out.push({ key: "fuel", value: `${ship.fuel_now ?? ship.fuel}/${ship.fuel}`, label: "Fuel t" });
  if (ship.cargo !== undefined)
    out.push({ key: "cargo", value: `${ship.cargo}`, label: "Cargo t" });
  if (ship.armour !== undefined) {
    const lost = ship.damage?.armour_lost ?? 0;
    out.push({ key: "armour", value: `${Math.max(0, ship.armour - lost)}`, label: "Armour" });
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

export function ShipSheet({
  ship,
  crew,
  terms,
  onClose,
}: {
  ship: TravellerShip;
  /** Who is aboard, by name with a line under it ("you", "Persona"). */
  crew: { key: string; name: string; line: string }[];
  terms: Terms;
  onClose: () => void;
}) {
  const tiles = shipTiles(ship);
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
        {crew.length > 0 && (
          <>
            <span className="rpg-label">Crew</span>
            <section className="rpg-card rpg-pad">
              {crew.map((c) => (
                <div key={c.key} className="rpg-kv">
                  <b>{c.name}</b>
                  <span className="rpg-f">{c.line}</span>
                </div>
              ))}
            </section>
          </>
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
              {w.damage} · {title(w.range)}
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
