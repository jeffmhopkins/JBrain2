// A Traveller game's own pieces of the play screen (docs/mocks/traveller/b-coach.html, "A check,
// read", "Your roll, before you make it" and "Combat tracker and an attack"): the check and damage
// cards in the transcript, the card for the owner's roll before he makes it, and the fight's
// tracker. Every number is the engine's; a coach card says what is happening now and an ⓘ on
// each term opens the rules pack's own words.

import { useEffect, useState } from "react";
import {
  type RpgEntry,
  type RpgGame,
  type RpgPersona,
  type RpgSeat,
  type TravellerBody,
  type TravellerCheckPending,
  type TravellerDm,
  type TravellerOutcome,
  type TravellerRollEntry,
  type TravellerTerm,
  api,
} from "../../api/client";
import { seatName, title } from "../game";
import { TermInfo, skillTerm } from "./bits";
import { PHYSICAL, bodyOf, bodyState, current, travellerSheet } from "./body";

const COACH_KEY = "traveller.play.coach.hidden";

export type Terms = {
  /** Find a glossary entry by any of the names it may go by (id, term or aka). */
  find: (...names: string[]) => TravellerTerm | undefined;
  skills: Record<string, TravellerTerm>;
};

/** No glossary: a guest's seat, or a pack that would not read. Every ⓘ is left off. */
export const termsFallback: Terms = { find: () => undefined, skills: {} };

export function isTraveller(game: RpgGame): boolean {
  return game.state.ruleset === "traveller";
}

/** The glossary of the pack the game's Travellers were made on, read once per game. */
export function useTerms(game: RpgGame | null): Terms {
  return usePackTerms(gamePack(game));
}

/** The rules pack a game's Travellers were made on. */
export function gamePack(game: RpgGame | null): string | undefined {
  return game
    ? game.state.seats.map((s) => travellerSheet(s)?.pack).find((p): p is string => Boolean(p))
    : undefined;
}

/** A rules pack's glossary, read once per pack. */
export function usePackTerms(pack: string | undefined | null): Terms {
  const [terms, setTerms] = useState<Terms>(termsFallback);
  useEffect(() => {
    if (!pack) return;
    let live = true;
    api
      .travellerGlossary(pack)
      .then((all) => {
        if (live) setTerms(termsOf(all));
      })
      // The ⓘ are help, not play: a pack that won't read leaves the game playable without them.
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [pack]);
  return terms;
}

export function termsOf(all: TravellerTerm[]): Terms {
  const by = new Map<string, TravellerTerm>();
  const skills: Record<string, TravellerTerm> = {};
  for (const t of all) {
    for (const n of [t.id, t.term, ...(t.aka ?? [])]) {
      const k = fold(n);
      if (!by.has(k)) by.set(k, t);
    }
    if (t.kind === "skill") skills[t.term.toLowerCase().replace(/[-_]/g, " ")] = t;
  }
  return {
    find: (...names) => names.map((n) => by.get(fold(n))).find(Boolean),
    skills,
  };
}

function fold(name: string): string {
  return name
    .toLowerCase()
    .replace(/[-_\s]+/g, " ")
    .trim();
}

function signed(n: number): string {
  return n > 0 ? `+${n}` : n < 0 ? `−${-n}` : "+0";
}

export const TRAVELLER_OUTCOME_TONE: Record<TravellerOutcome, "ok" | "warn" | "bad"> = {
  "exceptional success": "ok",
  success: "ok",
  "marginal success": "warn",
  "marginal failure": "warn",
  failure: "bad",
  "exceptional failure": "bad",
};

export function outcomeWord(o: TravellerOutcome, attack: boolean): string {
  const ok = o.endsWith("success");
  if (attack) return ok ? "Hit" : "Miss";
  return title(o);
}

/** The chance the dice reach `need`: 2D, or 3D keeping the best (boon) or worst (bane) two. */
export function chance(need: number, boon: boolean, bane: boolean): number {
  const three = boon !== bane;
  let hit = 0;
  let all = 0;
  for (let a = 1; a <= 6; a++)
    for (let b = 1; b <= 6; b++) {
      if (!three) {
        all++;
        if (a + b >= need) hit++;
        continue;
      }
      for (let c = 1; c <= 6; c++) {
        const s = [a, b, c].sort((x, y) => x - y);
        const kept = boon ? (s[1] ?? 0) + (s[2] ?? 0) : (s[0] ?? 0) + (s[1] ?? 0);
        all++;
        if (kept >= need) hit++;
      }
    }
  return Math.round((100 * hit) / all);
}

function useCoach(id: string): [boolean, () => void] {
  const [hidden, setHidden] = useState<boolean>(() => {
    try {
      return (JSON.parse(localStorage.getItem(COACH_KEY) ?? "[]") as string[]).includes(id);
    } catch {
      return false;
    }
  });
  const toggle = () =>
    setHidden((was) => {
      let all: string[] = [];
      try {
        all = JSON.parse(localStorage.getItem(COACH_KEY) ?? "[]") as string[];
      } catch {
        all = [];
      }
      const next = was ? all.filter((x) => x !== id) : [...new Set([...all, id])];
      try {
        localStorage.setItem(COACH_KEY, JSON.stringify(next));
      } catch {
        // Storage refused (private mode, full): the card still folds for this visit.
      }
      return !was;
    });
  return [hidden, toggle];
}

/** What is happening now, in a line or two; the owner can fold it away for good. */
export function Coach({
  id,
  head,
  children,
}: {
  id: string;
  head: string;
  children: string;
}) {
  const [hidden, toggle] = useCoach(id);
  return (
    <section className={`tv-coach${hidden ? " folded" : ""}`} aria-label={head}>
      <div className="tv-coach-k">
        <span>{head}</span>
        <button type="button" className="rpg-link" aria-expanded={!hidden} onClick={toggle}>
          {hidden ? "Show" : "Hide"}
        </button>
      </div>
      {!hidden && <p>{children}</p>}
    </section>
  );
}

function DmRows({ dms, terms }: { dms: TravellerDm[]; terms: Terms }) {
  return (
    <>
      {dms.map((d, i) => (
        // biome-ignore lint/suspicious/noArrayIndexKey: DMs in the order the engine applied them
        <div key={i}>
          <dt className="tv-with-info">
            {d.source}
            <TermInfo term={dmTerm(d.source, terms)} />
          </dt>
          <dd>{signed(d.value)}</dd>
        </div>
      ))}
    </>
  );
}

/** A DM's box: its skill's, or the characteristic DM rule's for "INT 11". */
function dmTerm(source: string, terms: Terms): TravellerTerm | undefined {
  if (/^(STR|DEX|END|INT|EDU|SOC|PSI)\b/.test(source)) return terms.find("dm", "characteristic dm");
  // The engine names an untrained skill "Hull Welding unskilled".
  const skill = source.replace(/\s+unskilled$/i, "");
  return skillTerm(terms.skills, skill) ?? terms.find(skill);
}

function Dice({ dice, kept }: { dice: number[]; kept: number[] }) {
  const left = [...kept];
  return (
    <span className="rpg-dice-faces">
      {dice.map((d, i) => {
        const at = left.indexOf(d);
        if (at >= 0) left.splice(at, 1);
        const cls = `rpg-die ${d >= 5 ? "hi" : d >= 3 ? "mid" : "lo"}${at < 0 ? " off" : ""}`;
        const label = at < 0 ? `${d}, dropped` : String(d);
        return (
          // biome-ignore lint/suspicious/noArrayIndexKey: dice in the order thrown
          <span key={i} className={cls} role="img" aria-label={label}>
            {d}
          </span>
        );
      })}
    </span>
  );
}

function Difficulty({
  name,
  target,
  terms,
}: {
  name?: string | null | undefined;
  target: number;
  terms: Terms;
}) {
  return (
    <span className="tv-with-info">
      <span className="rpg-badge steel">
        {name ? `${name} ` : ""}
        {target}+
      </span>
      <TermInfo term={terms.find("difficulty", "task difficulty")} />
    </span>
  );
}

/** A Traveller roll in the transcript. */
export function TravellerRollCard({
  entry,
  game,
  personas,
  terms,
}: {
  entry: TravellerRollEntry;
  game: RpgGame;
  personas: RpgPersona[];
  terms: Terms;
}) {
  const seat = game.state.seats.find((s) => s.seat === entry.seat);
  const name = seatName(seat, personas);
  if (entry.roll === "damage") return <DamageCard entry={entry} terms={terms} />;
  if (entry.roll === "reaction") {
    return (
      <div className="rpg-roll tv-play-roll">
        <div className="rpg-roll-hd">
          <b>
            {entry.npc} reacts{entry.seat ? ` to ${name}` : ""}
          </b>
          <span className="rpg-grow" />
          <span className="rpg-f tv-with-info">
            {entry.table_name}
            <TermInfo term={terms.find("reaction", entry.table_name)} />
          </span>
        </div>
        {entry.why && <span className="rpg-f">{entry.why}</span>}
        <div className="rpg-roll-row">
          <Dice dice={entry.dice} kept={entry.dice} />
          <span className="rpg-f">
            {entry.expr} = {entry.natural}
          </span>
        </div>
        <dl className="tv-parts">
          <DmRows dms={entry.dms} terms={terms} />
          <div className="tv-total">
            <dt>Total</dt>
            <dd>{entry.total}</dd>
          </div>
        </dl>
        <p className="tv-log-line">{entry.result ?? "The table has no row for that total."}</p>
      </div>
    );
  }
  if (entry.roll === "initiative") {
    return (
      <p className="rpg-change tv-with-info">
        {entry.who ?? name}: initiative {signed(entry.effect)} ({entry.dice.join(" + ")}, total{" "}
        {entry.total})
        <TermInfo term={terms.find("initiative")} />
      </p>
    );
  }
  const attack = entry.roll === "attack";
  // An NPC's attack sits on the referee's seat and names its attacker in `who`.
  const by = entry.who ?? name;
  const what = attack
    ? `${by} attacks ${entry.target_name ?? "a target"}`
    : entry.treat
      ? `${by} · ${entry.skill ?? "Medic"}: ${entry.treat} on ${entry.target_name ?? "a patient"}`
      : `${by} · ${entry.skill ?? entry.characteristic ?? "Check"}`;
  const tone = TRAVELLER_OUTCOME_TONE[entry.outcome] ?? "warn";
  const thrown = entry.kept.reduce((a, b) => a + b, 0);
  return (
    <div className="rpg-roll tv-play-roll">
      <div className="rpg-roll-hd">
        <b>{what}</b>
        <span className="rpg-grow" />
        <Difficulty name={entry.difficulty} target={entry.target} terms={terms} />
      </div>
      {entry.why && <span className="rpg-f">{entry.why}</span>}
      <div className="rpg-roll-row">
        <Dice dice={entry.dice} kept={entry.kept} />
        <span className="rpg-f">= {thrown}</span>
        <span className="rpg-grow" />
        {entry.picked_by === "owner" && <span className="rpg-f">picked by you</span>}
      </div>
      <dl className="tv-parts">
        {(entry.boon || entry.bane) && entry.boon !== entry.bane && (
          <div>
            <dt className="tv-with-info">
              {entry.boon ? "Boon" : "Bane"}
              <TermInfo term={terms.find(entry.boon ? "boon" : "bane", "boon and bane")} />
            </dt>
            <dd>3D, {entry.boon ? "best" : "worst"} 2</dd>
          </div>
        )}
        <DmRows dms={entry.dms} terms={terms} />
        <div className="tv-total">
          <dt>Total vs {entry.target}</dt>
          <dd>{entry.total}</dd>
        </div>
      </dl>
      <div className="tv-effect">
        <span className="tv-with-info rpg-f">
          Effect
          <TermInfo
            term={terms.find("effect")}
            lead={`Yours: ${entry.total} − ${entry.target} = ${signed(entry.effect)}, ${entry.outcome}.`}
          />
        </span>
        <span className={`tv-effect-n rpg-${tone}`}>{signed(entry.effect)}</span>
        <span className={`rpg-outcome-s rpg-${tone}`}>{outcomeWord(entry.outcome, attack)}</span>
      </div>
    </div>
  );
}

/** Where the characteristics' points went, in the order taken: "7 off END, then 4 off STR". */
export function takenText(taken: Record<string, number>): string {
  const parts = Object.entries(taken)
    .filter(([, v]) => v > 0)
    .map(([k, v]) => `${v} off ${k}`);
  if (parts.length === 0) return "No harm done";
  return parts.join(", then ");
}

function DamageCard({
  entry,
  terms,
}: {
  entry: Extract<TravellerRollEntry, { roll: "damage" }>;
  terms: Terms;
}) {
  const fell = entry.destroyed
    ? "destroyed"
    : entry.dead
      ? "dead"
      : entry.unconscious
        ? "unconscious"
        : entry.stunned_rounds
          ? "stunned"
          : "";
  return (
    <div className="rpg-roll tv-play-roll">
      <div className="rpg-roll-hd">
        <b>
          {entry.target_name} takes {entry.points} {entry.stun ? "stun " : ""}
          damage
        </b>
        <span className="rpg-grow" />
        {fell && <span className="rpg-badge amber">{title(fell)}</span>}
      </div>
      {entry.why && <span className="rpg-f">{entry.why}</span>}
      <dl className="tv-parts">
        <div>
          <dt className="tv-with-info">
            Damage {entry.expr}
            {entry.dice.length > 0 ? ` (${entry.dice.join(", ")})` : ""}
            <TermInfo term={terms.find("damage")} />
          </dt>
          <dd>{diceTotal(entry)}</dd>
        </div>
        {entry.bonuses.map((b, i) => (
          // biome-ignore lint/suspicious/noArrayIndexKey: bonuses in the order applied
          <div key={i}>
            <dt>+ {b.source}</dt>
            <dd>{signed(b.value)}</dd>
          </div>
        ))}
        {entry.armour > 0 && (
          <div>
            <dt className="tv-with-info">
              − Armor
              {entry.ap > 0 ? ` (AP ${entry.ap})` : ""}
              <TermInfo term={terms.find("armour", "armor")} />
            </dt>
            <dd>−{Math.max(0, entry.armour - entry.ap)}</dd>
          </div>
        )}
        {entry.points > Math.max(0, entry.raw - Math.max(0, entry.armour - entry.ap)) && (
          <div>
            <dt>Effect 6+ always does at least 1</dt>
            <dd>1</dd>
          </div>
        )}
        <div className="tv-total">
          <dt>Damage</dt>
          <dd>{entry.points}</dd>
        </div>
      </dl>
      <span className="rpg-f tv-with-info">
        {takenText(entry.taken)} ·{" "}
        {entry.hits ? `Hits ${entry.hits_left ?? 0} of ${entry.hits}` : `UPP ${entry.upp}`}
        <TermInfo term={terms.find("damage", "wounds")} lead={damageLead(entry)} />
      </span>
    </div>
  );
}

/** The damage before bonuses: the engine's dice total, or, for damage set without dice, the
 *  points as set. Not `raw` less bonuses, since the engine floors `raw` at 0. */
export function diceTotal(entry: {
  dice: number[];
  raw: number;
  expr?: string;
  dice_total?: number | null;
}): number {
  if (typeof entry.dice_total === "number") return entry.dice_total;
  if (!entry.dice.length) return entry.raw;
  // A hit saved before the engine wrote its total: the faces and the expression's modifier.
  const mod = /([+-]\d+)$/.exec((entry.expr ?? "").replace(/\s+/g, ""));
  return entry.dice.reduce((a, b) => a + b, 0) + (mod ? Number(mod[1]) : 0);
}

function damageLead(entry: Extract<TravellerRollEntry, { roll: "damage" }>): string {
  const where = takenText(entry.taken);
  if (entry.hits) {
    if (entry.destroyed) return `${entry.target_name}: ${where}. Its body is destroyed.`;
    if (entry.dead) return `${entry.target_name}: ${where}. Its Hits are gone: dead.`;
    if (entry.unconscious) return `${entry.target_name}: ${where}. A tenth of its Hits: out.`;
    if (entry.driven_off) return `${entry.target_name}: ${where}. Half its Hits: it may flee.`;
    return `${entry.target_name}: ${where}.`;
  }
  if (entry.dead) return `${entry.target_name}: ${where}. Every physical characteristic is at 0.`;
  if (entry.unconscious) return `${entry.target_name}: ${where}. Two characteristics at 0: out.`;
  if (entry.stunned_rounds)
    return `${entry.target_name}: ${where}. Stunned: no actions for ${entry.stunned_rounds} round${entry.stunned_rounds === 1 ? "" : "s"}.`;
  return `${entry.target_name}: ${where}.`;
}

/** The owner's roll, read before it is made: the target, every DM and the dice it needs. */
export function TravellerPendingCard({
  pending,
  name,
  terms,
  onReopenDice,
}: {
  pending: TravellerCheckPending;
  name: string;
  terms: Terms;
  onReopenDice: () => void;
}) {
  const sum = pending.dms.reduce((a, d) => a + d.value, 0);
  const need = pending.target - sum;
  const odds = chance(need, pending.boon, pending.bane);
  const three = pending.boon !== pending.bane;
  const what = pending.attack
    ? `${pending.skill ?? "Attack"} on ${pending.attack.target_name}`
    : pending.treat
      ? `${pending.skill ?? "Medic"}: ${pending.treat.method} on ${pending.treat.patient_name ?? "your patient"}`
      : (pending.skill ?? pending.characteristic ?? "A check");
  return (
    <div className="rpg-yours tv-play-roll">
      <Coach id="your-roll" head="Your roll, before you make it">
        {three
          ? `Read the target and every DM first. A ${pending.boon ? "boon means three dice, best" : "bane means three dice, worst"} two kept.`
          : "Read the target and every DM first. Two dice plus your DMs; meet the target and it works. How far over or under is the Effect."}
      </Coach>
      <div className="rpg-roll-hd">
        <b className="rpg-steel">
          {name} · {what}
        </b>
        <span className="rpg-grow" />
        <Difficulty name={pending.difficulty} target={pending.target} terms={terms} />
      </div>
      {pending.why && <span className="rpg-f">{pending.why}</span>}
      <dl className="tv-parts">
        <DmRows dms={pending.dms} terms={terms} />
        {three && (
          <div>
            <dt className="tv-with-info">
              {pending.boon ? "Boon" : "Bane"}
              <TermInfo
                term={terms.find(pending.boon ? "boon" : "bane", "boon and bane")}
                lead={`Yours: roll 3 dice, keep the ${pending.boon ? "best" : "worst"} 2.`}
              />
            </dt>
            <dd>3D, {pending.boon ? "best" : "worst"} 2</dd>
          </div>
        )}
        <div className="tv-total">
          <dt>Dice needed</dt>
          <dd>{need <= 2 ? "any" : need > 12 ? "can't" : `${need}+`}</dd>
        </div>
      </dl>
      <span className="rpg-f">
        {need > 12
          ? "Even 12 on the dice falls short of the target. The referee says what a miss costs."
          : `Effect 0 or better succeeds: a ${odds}% chance.${
              pending.attack ? " A hit adds its Effect to the damage." : ""
            }`}
      </span>
      <button type="button" className="rpg-btn pri" onClick={onReopenDice}>
        Pick your dice ({pending.pool})
      </button>
    </div>
  );
}

/** The owner's move in a Traveller game: what he's best at, and that the referee calls rolls. */
export function TravellerMoveCard({
  seat,
  name,
  referee,
  terms,
}: {
  seat: RpgSeat | undefined;
  name: string;
  referee: string;
  terms: Terms;
}) {
  const sheet = travellerSheet(seat);
  const skills = Object.entries(sheet?.lifepath.skills?.base ?? {})
    .sort((a, b) => b[1] - a[1])
    .slice(0, 4);
  return (
    <div className="rpg-yours">
      <span className="rpg-yours-t">Your move, {name}</span>
      {skills.length > 0 && (
        <div className="rpg-kv">
          <span className="rpg-f">Best skills</span>
          <span className="rpg-best">
            {skills.map(([k, v]) => (
              <span key={k} className="tv-with-info">
                {title(k)} {v}
                <TermInfo term={skillTerm(terms.skills, k)} />
              </span>
            ))}
          </span>
        </div>
      )}
      <p className="rpg-f">
        Say what you do. {referee} calls for a check when the outcome is in doubt, and says which
        skill and how hard.
      </p>
    </div>
  );
}

interface Fighter {
  id: string;
  name: string;
  initiative: number;
  body: TravellerBody | null;
  /** An animal's Hits, [left, start], shown in place of STR, DEX and END. */
  hits: [number, number] | null;
  mine: boolean;
  out: string;
}

/** The fight: its round, then each side in initiative order with STR, DEX and END left. */
export function CombatTracker({
  game,
  personas,
  terms,
}: {
  game: RpgGame;
  personas: RpgPersona[];
  terms: Terms;
}) {
  const fight = game.state.combat;
  if (!fight) return null;
  const rows: Fighter[] = fight.order.map((c) => {
    const seat = game.state.seats.find((s) => s.seat === c.id);
    const npc = fight.npcs.find((n) => n.id === c.id);
    const hits: [number, number] | null = npc?.hits ? [npc.hits_now ?? npc.hits, npc.hits] : null;
    const body = hits ? null : seat ? bodyOf(seat) : (npc?.chars ?? null);
    const state = hits
      ? ""
      : bodyState(
          body,
          Boolean(npc?.dead || travellerSheet(seat)?.dead),
          Boolean(travellerSheet(seat)?.awake),
        );
    const stunned = (fight.stunned?.[c.id] ?? 0) >= fight.round;
    const down =
      npc?.dead || state === "dead"
        ? "dead"
        : state === "unconscious"
          ? state
          : stunned
            ? "stunned"
            : npc?.out
              ? "out"
              : npc?.driven_off
                ? "driven off?"
                : "";
    return {
      id: c.id,
      name: seat ? seatName(seat, personas) : c.name,
      initiative: c.initiative,
      body,
      hits,
      mine: seat?.kind === "owner",
      out: down,
    };
  });
  const acting = game.state.spotlight?.seat;
  return (
    <>
      <Coach id="fight" head={`Round ${fight.round}`}>
        Everyone acts in initiative order. On a turn: one significant action (shoot, run, give first
        aid) and one minor one (move, draw, aim), or three minor ones. Dodging or diving for cover
        is a reaction, taken when shot at.
      </Coach>
      <section className="rpg-card tv-fight" aria-label="The fight">
        <div className="tv-fight-hd">
          <span className="tv-with-info">
            Initiative
            <TermInfo term={terms.find("initiative")} />
          </span>
          <span className="rpg-badge steel">Round {fight.round}</span>
        </div>
        {rows.map((r) => (
          <div
            key={r.id}
            className={`tv-fighter${r.out ? " out" : ""}${r.id === acting ? " now" : ""}`}
            aria-current={r.id === acting ? "true" : undefined}
          >
            <span className="tv-init">{r.initiative}</span>
            <span className="tv-grow">
              <span className="tv-fighter-n">
                {r.name}
                {r.mine ? " · you" : ""}
              </span>
              {r.hits && (
                <span className="tv-meters">
                  <span className="tv-meter-k">
                    Hits
                    <span className="rpg-meter">
                      <span
                        className={
                          r.hits[0] <= 0 ? "tv-zero" : r.hits[0] < r.hits[1] ? "tv-hurt" : ""
                        }
                        style={{
                          width: `${Math.max(0, Math.round((100 * r.hits[0]) / r.hits[1]))}%`,
                        }}
                      />
                    </span>
                    {r.hits[0]}
                  </span>
                </span>
              )}
              {r.body && (
                <span className="tv-meters">
                  {PHYSICAL.map((k) => {
                    const full = r.body?.full[k] ?? 0;
                    const now = r.body ? current(r.body, k) : 0;
                    const share = full > 0 ? Math.round((100 * now) / full) : 0;
                    return (
                      <span key={k} className="tv-meter-k">
                        {k}
                        <span className="rpg-meter">
                          <span
                            className={share === 0 ? "tv-zero" : share < 100 ? "tv-hurt" : ""}
                            style={{ width: `${share}%` }}
                          />
                        </span>
                        {now}
                      </span>
                    );
                  })}
                </span>
              )}
            </span>
            {r.out && <span className="rpg-badge dim">{title(r.out)}</span>}
          </div>
        ))}
      </section>
    </>
  );
}

const HEAL_HOW: Record<string, string> = {
  "first aid": "First aid",
  surgery: "Surgery",
  "medical care": "Medical care",
  rest: "Rest",
  stun: "An hour's rest",
};

/** A heal line: how (first aid, days of care), what came back and, after a failed surgery or
 * untreated rest, what was lost. */
function healText(d: Record<string, unknown>, who: string, why: string): string {
  if (d.method === "wake") {
    const minutes = Number(d.minutes ?? 0);
    const span = `${minutes} minute${minutes === 1 ? "" : "s"}`;
    return d.woke ? `${who} comes round after ${span}${why}` : `${who} is still out after ${span}`;
  }
  const points = Object.entries((d.healed as Record<string, number>) ?? {});
  const got = points.filter(([, v]) => v > 0).map(([k, v]) => `${v} ${k}`);
  const lost = points.filter(([, v]) => v < 0).map(([k, v]) => `${-v} ${k}`);
  const said = [
    got.length ? `recovers ${got.join(", ")}` : "",
    lost.length ? `loses ${lost.join(", ")}` : "",
  ].filter(Boolean);
  const days = Number(d.days ?? 0);
  const how = typeof d.method === "string" ? HEAL_HOW[d.method] : undefined;
  const by = typeof d.by === "string" && d.by ? ` by ${d.by}` : "";
  const span = days ? `, ${days} day${days === 1 ? "" : "s"}` : "";
  const head = how ? `${how}${by}${span}: ` : "";
  const end = d.dead ? `. ${who} has died` : "";
  return `${head}${who} ${said.join(" and ") || (how ? "recovers nothing" : "recovers a little")}${why}${end}`;
}

/** A Traveller change line ("Ines has Cr1,200 (+200)"), or null for one the dice-pool code reads. */
export function travellerChangeText(
  e: Extract<RpgEntry, { t: "change" }>,
  who: string,
): string | null {
  const d = e.detail as Record<string, unknown>;
  const why = typeof d.why === "string" && d.why ? ` (${d.why})` : "";
  switch (e.kind) {
    case "credits": {
      const by = Number(d.by ?? 0);
      const now = Number(d.credits ?? 0).toLocaleString("en");
      const moved =
        by >= 0 ? `gains Cr${by.toLocaleString("en")}` : `spends Cr${(-by).toLocaleString("en")}`;
      return `${who} ${moved}${why}; now Cr${now}`;
    }
    case "gear": {
      const qty = Number(d.qty ?? 1);
      const item = `${qty > 1 ? `${qty} × ` : ""}${String(d.item ?? "something")}`;
      const verb: Record<string, string> = {
        gain: "gains",
        buy: "buys",
        lose: "loses",
        sell: "sells",
        wear: "puts on",
        "take off": "takes off",
      };
      if (d.change === "note") return `${who}'s ${String(d.item ?? "")}: ${String(d.why ?? "")}`;
      const money =
        typeof d.cost === "number"
          ? ` for Cr${d.cost.toLocaleString("en")}; now Cr${Number(d.credits ?? 0).toLocaleString("en")}`
          : why;
      return `${who} ${verb[String(d.change)] ?? "changes"} ${item}${money}`;
    }
    case "rads":
      return `${who} takes ${String(d.rads ?? "?")} rads, ${String(d.total ?? "?")} in all${
        Number(d.end_lost ?? 0) > 0 ? `, losing ${String(d.end_lost)} END for good` : ""
      }${why}`;
    case "shop":
      return d.open
        ? `A shop opens at ${String(d.place ?? "the port")}, up to TL${String(d.tl ?? "?")}`
        : "The shop closes";
    case "heal":
      return healText(d, who, why);
    case "opposed": {
      const a = `${String(d.a ?? "?")} (Effect ${signed(Number(d.a_effect ?? 0))})`;
      const b = `${String(d.b ?? "?")} (Effect ${signed(Number(d.b_effect ?? 0))})`;
      if (d.winner == null) return `Opposed: ${a} and ${b} tie`;
      return d.winner === d.a ? `Opposed: ${a} beats ${b}` : `Opposed: ${b} beats ${a}`;
    }
    case "combat":
      if (d.started) return "The fight begins: round 1";
      if (typeof d.ended === "string") return `The fight is over${d.ended ? `: ${d.ended}` : ""}`;
      return `Round ${String(d.round ?? "?")}`;
    case "ship": {
      const parts: string[] = [];
      const fuel = Number(d.fuel ?? 0);
      const hull = Number(d.hull ?? 0);
      const account = Number(d.account ?? 0);
      if (fuel) parts.push(fuel < 0 ? `burns ${-fuel} t of fuel` : `takes on ${fuel} t of fuel`);
      if (hull) parts.push(hull < 0 ? `takes ${-hull} hull damage` : `repairs ${hull} hull`);
      if (account)
        parts.push(
          account < 0
            ? `pays Cr${(-account).toLocaleString("en")}`
            : `banks Cr${account.toLocaleString("en")}`,
        );
      if (typeof d.where === "string") parts.push(d.where ? `now ${d.where}` : "leaves port");
      if (Array.isArray(d.repaired)) parts.push(`repairs its ${d.repaired.join(", ")}`);
      return `The ship ${parts.join(", ") || "changes"}${why}`;
    }
    case "cargo": {
      if (Array.isArray(d.delivered))
        return `Delivered: ${(d.delivered as string[]).join("; ")}; Cr${Number(
          d.paid ?? 0,
        ).toLocaleString("en")} to the ship${why}`;
      if (Array.isArray(d.took))
        return `Taken aboard: ${(d.took as string[]).length} offer(s)${why}`;
      return `${who} looks for passengers and freight to ${String(d.to ?? "?")}: ${Number(
        d.found ?? 0,
      )} offer(s)${why}`;
    }
    case "trade": {
      const cr = (n: unknown) => `Cr${Math.abs(Number(n ?? 0)).toLocaleString("en")}`;
      if (typeof d.bought === "string")
        return `The ship buys ${String(d.tons)} t of ${d.bought} for ${cr(d.account)}${why}`;
      if (typeof d.sold === "string")
        return `The ship sells ${String(d.tons)} t of ${d.sold} for ${cr(d.account)}${why}`;
      if (typeof d.quoted === "string")
        return `A buyer offers ${cr(d.price)}/t for ${d.quoted}${why}`;
      return `${who} finds a supplier at ${String(d.at ?? "?")}: ${Number(d.found ?? 0)} good(s)${why}`;
    }
    case "upkeep": {
      if (typeof d.hired === "string")
        return `${d.hired} joins the crew as ${String(d.role ?? "crew")}${why}`;
      if (typeof d.dismissed === "string") return `${d.dismissed} leaves the crew${why}`;
      return `The ship pays its month: Cr${Math.abs(Number(d.account ?? 0)).toLocaleString(
        "en",
      )}${why}`;
    }
    case "space":
      return spaceChangeText(d);
    case "look": {
      const marks = typeof d.marks === "string" ? d.marks : "";
      return marks ? `${who} now: ${marks}` : `${who} looks themselves again`;
    }
    case "world":
      return `${d.new === false ? "World card updated" : "New world on the card"}: ${String(
        d.name ?? "?",
      )} ${String(d.uwp ?? "")}`.trim();
    case "training": {
      const skill = String(d.skill ?? "a skill");
      if (d.raised) return `${who} reaches ${skill} ${String(d.level)} by study`;
      if (d.period === "lost") return `${who} learns nothing this study period in ${skill}`;
      if (d.period === "won" && Number(d.periods) >= Number(d.needed))
        return `${who} finishes studying ${skill}, but the skill limits leave no room for it`;
      if (d.period === "won")
        return `${who} passes a study period in ${skill} (${String(d.periods)} of ${String(d.needed)})`;
      return `${who} studies ${skill}: ${String(d.weeks)} of 8 weeks${why}`;
    }
    case "fact": {
      const value = String(d.value ?? "");
      return value === "(retired)"
        ? `No longer stands: ${String(d.key ?? "?")}`
        : `Now stands: ${String(d.key ?? "?")}, ${value}`;
    }
    case "time": {
      // The engine always names the unit in the plural: "1 hours" reads "1 hour".
      const passed = String(d.passed ?? "Time").replace(/^1 (\w+)s$/, "1 $1");
      return `${passed} pass${passed.startsWith("1 ") ? "es" : ""}${why}`;
    }
    default:
      return null;
  }
}

/** Systems as the engineer named them, read aloud. */
function systemsText(v: unknown): string {
  return Array.isArray(v) && v.length ? v.map(String).join(", ") : "systems";
}

/** A space-fight line: the ships by name, as the box logged them. */

export function spaceChangeText(d: Record<string, unknown>): string {
  const ship = String(d.ship_name ?? d.ship ?? "A ship");
  const target = String(d.target_name ?? d.target ?? "a ship");
  const text = typeof d.text === "string" ? d.text : "";
  switch (d.event) {
    case "start":
      return `Space combat begins${text ? `: ${text}` : ""}`;
    case "round":
      return `Space combat: round ${String(d.round ?? "?")}`;
    case "end":
      return `Space combat is over${text ? `: ${text}` : ""}`;
    case "evade":
      return `${ship} holds ${String(d.thrust)} Thrust to evade`;
    case "move":
      return `${ship} spends ${String(d.thrust)} Thrust: ${String(
        d.other_name ?? d.other ?? "the other ship",
      )} now at ${String(d.band)} range`;
    case "hit":
      return `${String(d.weapon ?? "A weapon")} hits ${target}: ${String(d.points)} hull damage`;
    case "critical":
      return `Critical hit on ${ship}, ${String(d.location)} (Severity ${String(d.severity)}): ${text}`;
    case "wrecked":
      return `${ship} is wrecked`;
    case "lock":
      return `${ship} has a sensor lock on ${target}`;
    case "repair":
      return `${ship} jury-rigs its ${String(d.location)}`;
    case "launch":
      return `${ship} launches a missile at ${target}${
        Number(d.rounds) > 0 ? `: ${String(d.rounds)} rounds out` : ""
      }`;
    case "impact":
      if (Number(d.points) > 0) return `Missiles strike ${target}: ${String(d.points)} hull damage`;
      return d.hit ? `Missiles strike ${target} but don't get through` : `Missiles miss ${target}`;
    case "point_defence":
      return `Point defense downs ${String(d.lost ?? 0)} missile${Number(d.lost) === 1 ? "" : "s"}`;
    case "jam":
      return `Jamming sends ${String(d.lost ?? 0)} missile${Number(d.lost) === 1 ? "" : "s"} astray`;
    case "inert":
      return "A missile salvo goes inert";
    case "sand":
      return Number(d.armour) > 0
        ? `${ship} puts up sand: armor +${String(d.armour)} against a laser`
        : `${ship}'s sand misses`;
    case "reload":
      return `${ship} reloads its ${String(d.weapon ?? "turret")}`;
    case "break_lock":
      return d.won ? `${ship} breaks ${target}'s sensor lock` : `${ship} fails to break the lock`;
    case "jam_comms":
      return d.won ? `${ship} jams ${target}'s comms` : `${ship} fails to jam ${target}'s comms`;
    case "board":
      return `${ship} sends boarders across to ${target}`;
    case "boarding":
      return `Boarding of ${target}: ${text}`;
    case "captured":
      return `${ship} is taken by boarders`;
    case "dogfight":
      return d.winner
        ? `${String(d.winner) === String(d.target) ? target : ship} wins the dogfight`
        : `${ship} and ${target} fight to a draw`;
    case "dock":
      return d.done ? `${ship} docks with ${target}` : `${ship} fails to dock with ${target}`;
    case "undock":
      return `${ship} breaks away from ${target}`;
    case "overload":
      return d.done
        ? `${ship} overloads its ${String(d.location)}`
        : `${ship}'s ${String(d.location)} overload fails`;
    case "offline":
      return d.done
        ? `${ship} takes ${systemsText(d.systems)} offline`
        : `${ship} fails to take ${systemsText(d.systems)} offline`;
    case "online":
      return `${ship} brings ${systemsText(d.systems)} back online`;
    case "aid":
      return `${ship}'s pilot aids the gunners: DM${Number(d.dm) >= 0 ? "+" : ""}${String(d.dm)}`;
    case "sand_boarders":
      return d.hit
        ? `${ship}'s sand tears into the boarders`
        : `${ship}'s sand misses the boarders`;
    case "leadership":
      return `${ship}'s captain: initiative ${Number(d.effect) >= 0 ? "+" : ""}${String(d.effect)} next round`;
    default:
      return "Space combat";
  }
}
