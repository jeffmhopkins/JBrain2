// A space fight on the play screen: each ship in initiative order with its range band from the
// crew's ship, hull, armor, Thrust and what has been hit; the crew's guns; and who stands at
// which station. Every number is the engine's (backend traveller/space_play.py).

import type {
  RpgGame,
  RpgPersona,
  TravellerShipWeapon,
  TravellerSpaceFight,
  TravellerSpaceShip,
} from "../../api/client";
import { seatName, title } from "../game";
import { Coach, type Terms } from "./TravellerPlay";
import { TermInfo } from "./bits";

export const BANDS = ["adjacent", "close", "short", "medium", "long", "very long", "distant"];
const OURS = "ship";

function share(now: number, full: number): number {
  return full > 0 ? Math.round((100 * Math.max(0, now)) / full) : 0;
}

/** The ship's Thrust and armor as they stand, after what criticals took; a jury-rigged
 *  location's Thrust loss is given back while the jury-rig holds. */
export function shipNow(s: TravellerSpaceShip): { thrust: number; armour: number } {
  const fixed = s.repaired ?? [];
  const back = Object.entries(s.thrust_from ?? {})
    .filter(([loc]) => fixed.includes(loc))
    .reduce((sum, [, n]) => sum + n, 0);
  return {
    thrust: Math.max(0, s.thrust - Math.max(0, (s.thrust_lost ?? 0) - back)),
    armour: Math.max(0, s.armour - (s.armour_lost ?? 0)),
  };
}

/** A gun as the crew's card shows it: its dice (a sandcaster has none), how many share its
 *  turret, reach, and what it has left in its turret. `rigged` is a jury-rigged weapon hit,
 *  which puts a disabled or baned gun back in service. */
export function gunText(w: TravellerShipWeapon, rigged = false): string {
  const left = w.ammo === undefined ? "" : ` · ${w.ammo} ${w.damage ? "missiles" : "sand"} left`;
  const back = rigged && (w.state === "bane" || w.state === "disabled");
  const state = back ? `${w.state}, jury-rigged` : w.state;
  const now = state ? ` · ${state}` : w.fired ? " · used" : "";
  const many = (w.count ?? 1) > 1 ? ` ×${w.count}` : "";
  return `${w.name}${many} ${w.damage || "sand"} · ${title(w.range)}${left}${now}`;
}

/** A ship's state this round: caught by surprise, docked, how a dogfight went, its pilot's
 *  aid. */
export function closeIn(fight: TravellerSpaceFight, s: TravellerSpaceShip): string[] {
  const name = (id: string) => fight.ships.find((x) => x.id === id)?.name ?? id;
  const out: string[] = [];
  if (s.surprised && fight.round === 1) out.push("Surprised: no actions this round");
  for (const pair of fight.docked ?? []) {
    const [a = "", b = ""] = pair.split("|");
    if (a === s.id || b === s.id) out.push(`Docked with ${name(a === s.id ? b : a)}`);
  }
  for (const d of fight.dogfights ?? []) {
    if (d.round !== fight.round) continue;
    const [a = "", b = ""] = d.pair.split("|");
    if (a !== s.id && b !== s.id) continue;
    const other = name(a === s.id ? b : a);
    if (!d.winner) out.push(`Dogfight drawn with ${other}`);
    else out.push(d.winner === s.id ? `Won dogfight vs ${other}` : `Lost dogfight vs ${other}`);
  }
  if (s.aid && s.aid.round === fight.round && s.aid.dm !== 0) {
    out.push(`Pilot aiding gunners ${s.aid.dm > 0 ? "+" : ""}${s.aid.dm}`);
  }
  return out;
}

/** Where another ship sits: seven bands out from the crew's ship, the one it is at lit. */
function RangeStrip({ band }: { band: string }) {
  const at = BANDS.indexOf(band);
  return (
    <span className="tv-range" role="img" aria-label={`${title(band)} range`}>
      {BANDS.map((b, i) => (
        <span key={b} className={i === at ? "on" : i < at ? "past" : ""} />
      ))}
      <span className="tv-range-n">{title(band)}</span>
    </span>
  );
}

/** A crew member's station, with the gun they man. */
export function stationText(fight: TravellerSpaceFight, seat: string): string {
  const post = fight.stations[seat];
  if (!post) return "";
  const ours = fight.ships.find((s) => s.id === OURS);
  const gun = post.weapon !== undefined ? ours?.weapons[post.weapon]?.name : undefined;
  return gun ? `${title(post.station)} · ${gun}` : title(post.station);
}

function ShipRow({
  ship,
  terms,
  locked,
  extra = [],
}: {
  ship: TravellerSpaceShip;
  terms: Terms;
  locked: string[];
  /** What it is doing with another ship this round: docked, a dogfight's result. */
  extra?: string[];
}) {
  const now = shipNow(ship);
  const hull = share(ship.hull_now, ship.hull);
  const fixed = ship.repaired ?? [];
  return (
    <div className={`tv-fighter${ship.out ? " out" : ""}`}>
      <span className="tv-init">{ship.initiative}</span>
      <span className="tv-grow">
        <span className="tv-fighter-n">
          {ship.name}
          {ship.id === OURS ? " · your ship" : ""}
        </span>
        {ship.band && <RangeStrip band={ship.band} />}
        <span className="tv-meters">
          <span className="tv-meter-k tv-with-info">
            Hull
            <span className="rpg-meter">
              <span
                className={hull === 0 ? "tv-zero" : hull < 100 ? "tv-hurt" : ""}
                style={{ width: `${hull}%` }}
              />
            </span>
            {ship.hull_now}/{ship.hull}
          </span>
          <span className="tv-with-info">
            Armor {now.armour}
            <TermInfo term={terms.find("armour", "ship armour")} />
          </span>
          <span className="tv-with-info">
            Thrust {ship.thrust_left}/{now.thrust}
            <TermInfo term={terms.find("thrust", "manoeuvre drive", "maneuver drive")} />
          </span>
        </span>
        <span className="tv-chips">
          {ship.evade > 0 && <span className="rpg-badge steel">Evading {ship.evade}</span>}
          {ship.sand && <span className="rpg-badge steel">Sand +{ship.sand.armour}</span>}
          {ship.jammed && <span className="rpg-badge amber">Comms jammed</span>}
          {(ship.initiative_dm ?? 0) !== 0 && (
            <span className="rpg-badge steel">
              Initiative {(ship.initiative_dm ?? 0) > 0 ? "+" : ""}
              {ship.initiative_dm}
            </span>
          )}
          {(ship.boost ?? 0) > 0 && <span className="rpg-badge steel">Drive overloaded</span>}
          {(ship.offline ?? []).length > 0 && (
            <span className="rpg-badge amber">Offline: {(ship.offline ?? []).join(", ")}</span>
          )}
          {extra.map((x, i) => (
            <span key={`${i}-${x}`} className="rpg-badge amber">
              {x}
            </span>
          ))}
          {locked.length > 0 && (
            <span className="rpg-badge steel">Locked on {locked.join(", ")}</span>
          )}
          {Object.entries(ship.crits ?? {}).map(([loc, sev]) => (
            <span key={loc} className={`rpg-badge ${fixed.includes(loc) ? "dim" : "amber"}`}>
              {title(loc)} {sev}
              {fixed.includes(loc) ? " · jury-rigged" : ""}
            </span>
          ))}
        </span>
      </span>
      {ship.out && <span className="rpg-badge dim">{title(ship.out)}</span>}
    </div>
  );
}

/** The space fight: its round, each ship in initiative order, the crew's guns and stations. */
export function SpaceTracker({
  game,
  personas,
  terms,
}: {
  game: RpgGame;
  personas: RpgPersona[];
  terms: Terms;
}) {
  const fight = game.state.space;
  if (!fight) return null;
  const byId = new Map(fight.ships.map((s) => [s.id, s]));
  const ships = fight.order.map((id) => byId.get(id)).filter((s) => s !== undefined);
  const ours = byId.get(OURS);
  const stations = Object.keys(fight.stations).map((seat) => {
    const found = game.state.seats.find((s) => s.seat === seat);
    return {
      seat,
      name: seatName(found, personas) || seat,
      mine: found?.kind === "owner",
      post: stationText(fight, seat),
    };
  });
  return (
    <>
      <Coach id="space-fight" head={`Space combat · round ${fight.round}`}>
        Each six-minute round goes in three steps. Pilots spend Thrust to close, to open the range
        or to evade. Gunners fire each weapon once; missiles take rounds to cross the range, and
        lasers or jamming can stop them first. Then the crew acts: a sensor lock, jamming, a
        jury-rig on whatever was hit, reloading, or boarding a ship alongside.
      </Coach>
      <section className="rpg-card tv-fight" aria-label="Space combat">
        <div className="tv-fight-hd">
          <span className="tv-with-info">
            Initiative
            <TermInfo term={terms.find("space combat", "initiative")} />
          </span>
          <span className="rpg-badge steel">Round {fight.round}</span>
        </div>
        {ships.map((s) => (
          <ShipRow
            key={s.id}
            ship={s}
            terms={terms}
            locked={s.locks.map((id) => byId.get(id)?.name ?? id)}
            extra={closeIn(fight, s)}
          />
        ))}
        {ours && ours.weapons.length > 0 && (
          <div className="tv-guns">
            <span className="rpg-f">Your guns</span>
            {ours.weapons.map((w, i) => (
              <span
                key={`${i}-${w.name}`}
                className={`rpg-badge ${w.state ? "amber" : w.fired ? "dim" : "steel"}`}
              >
                {gunText(w, (ours.repaired ?? []).includes("weapon"))}
              </span>
            ))}
          </div>
        )}
        {(fight.salvos ?? []).length > 0 && (
          <div className="tv-guns">
            <span className="rpg-f tv-with-info">
              Missiles in flight
              <TermInfo term={terms.find("missile combat", "missile salvo")} />
            </span>
            {(fight.salvos ?? []).map((v) => (
              <span key={v.id} className={`rpg-badge ${v.rounds <= 0 ? "amber" : "steel"}`}>
                {v.missiles} from {byId.get(v.ship)?.name ?? v.ship} at{" "}
                {byId.get(v.target)?.name ?? v.target} ·{" "}
                {v.rounds <= 0 ? "striking now" : `${v.rounds} round${v.rounds === 1 ? "" : "s"}`}
              </span>
            ))}
          </div>
        )}
        {(fight.boardings ?? []).length > 0 && (
          <div className="tv-guns">
            <span className="rpg-f tv-with-info">
              Boarding
              <TermInfo term={terms.find("boarding action")} />
            </span>
            {(fight.boardings ?? []).map((b) => (
              <span key={b.id} className="rpg-badge amber">
                {byId.get(b.ship)?.name ?? b.ship}
                {b.stage === "pacify" ? " pacifying " : " boarding "}
                {byId.get(b.target)?.name ?? b.target} · {b.rounds} round
                {b.rounds === 1 ? "" : "s"}
              </span>
            ))}
          </div>
        )}
        {stations.length > 0 && (
          <div className="tv-stations">
            {stations.map((s) => (
              <div key={s.seat} className="rpg-kv">
                <b>
                  {s.name}
                  {s.mine ? " · you" : ""}
                </b>
                <span className="rpg-f">{s.post}</span>
              </div>
            ))}
          </div>
        )}
      </section>
    </>
  );
}
