// The RPG (docs/plans/SCIFI_RPG_PLAN.md, wave R3; the binding mock is
// docs/mocks/rpg/c-director.html, the director's view). Every seat in a strip with its stress
// and the spotlight ringed, the clocks under it, then the table's transcript. An AI-only game
// plays while the owner watches, with Pause and Take a seat; a seat he holds gets the main
// chat's composer and, when it rolls, the dice sheet. Every number on screen is the engine's.

import { useCallback, useEffect, useRef, useState } from "react";
import {
  type RpgChoice,
  type RpgEntry,
  type RpgGame,
  type RpgPending,
  type RpgPersona,
  type RpgRollEntry,
  api,
} from "../api/client";
import { useBackLayer } from "../backLayers";
import { Sheet } from "../components/Sheet";
import { ChevronRightIcon } from "../components/icons";
import { DiceSheet } from "../rpg/DiceSheet";
import { RpgComposer } from "../rpg/RpgComposer";
import { OUTCOME_TONE, OUTCOME_WORD, faceTone } from "../rpg/dice";
import {
  clockPie,
  crewSeats,
  gameBadge,
  gmSeat,
  moveText,
  ownerPending,
  ownerSeat,
  personaName,
  pickPending,
  seatLine,
  seatName,
  speaker,
  thinkingSeat,
  title,
} from "../rpg/game";
import { useForeground } from "../visibility";
import "./rpg.css";

// A persona turn takes seconds to tens of seconds on the box; this keeps the table live
// without re-reading the whole transcript (each poll asks only for the tail).
const POLL_MS = 2500;

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

export function RpgScreen() {
  const [games, setGames] = useState<RpgGame[] | null>(null);
  const [open, setOpen] = useState<number | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(
    () =>
      api
        .rpgGames()
        .then((g) => {
          setGames(g);
          setError("");
        })
        .catch((e: unknown) => setError(errorText(e))),
    [],
  );

  useEffect(() => {
    void load();
  }, [load]);

  const close = useCallback(() => {
    setOpen(null);
    void load();
  }, [load]);

  if (open !== null) return <GameView id={open} onClose={close} />;

  return (
    <main className="screen-body rpg-screen">
      {error && <p className="rpg-msg bad">{error}</p>}
      <section className="rpg-card rpg-list" aria-label="Games">
        {games === null && !error && <p className="rpg-empty">Loading…</p>}
        {games?.length === 0 && <p className="rpg-empty">No games yet.</p>}
        {games?.map((g) => {
          const badge = gameBadge(g, []);
          return (
            <button type="button" key={g.id} className="rpg-row" onClick={() => setOpen(g.id)}>
              <span className="rpg-grow">
                <span className="rpg-t">{g.title}</span>
                <span className="rpg-f">
                  Scene {g.state.scene.number}: {g.state.scene.title}
                </span>
              </span>
              <span className={`rpg-badge ${badge.tone}`}>
                {badge.tone === "steel" ? "Your seat" : badge.text}
              </span>
              <ChevronRightIcon size={18} />
            </button>
          );
        })}
      </section>
    </main>
  );
}

function GameView({ id, onClose }: { id: number; onClose: () => void }) {
  useBackLayer(onClose);
  const [game, setGame] = useState<RpgGame | null>(null);
  const [entries, setEntries] = useState<RpgEntry[]>([]);
  const [personas, setPersonas] = useState<RpgPersona[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [seatsOpen, setSeatsOpen] = useState(false);
  // The pick the owner swiped the dice sheet away from; it comes back from its card.
  const [shelved, setShelved] = useState<string | null>(null);
  const foreground = useForeground();
  // The dice sheet, held by its own state rather than by the pending: the last pick clears the
  // pending on the server, and a poll landing in the outcome's hold must not unmount it.
  const [rolling, setRolling] = useState<PickPending | null>(null);
  // The last die's outcome is on screen: nothing may swap or close the sheet until it ends.
  const holding = useRef(false);
  // An action's refusal, kept apart from read errors so the next poll does not wipe it.
  const [actError, setActError] = useState("");
  const finished = useRef(new Set<string>());
  const count = useRef(0);
  const live = useRef(true);
  const streamEnd = useRef<HTMLDivElement>(null);
  // Reads run one at a time: two tails asked for from the same count would append the same
  // lines twice, and a late answer would put an older state back.
  const chain = useRef<Promise<void>>(Promise.resolve());
  const queued = useRef(0);

  const fetchOnce = useCallback(
    async (full: boolean) => {
      try {
        const g = await api.rpgGame(
          id,
          full || count.current === 0 ? undefined : count.current - 1,
        );
        if (!live.current) return;
        const tail = g.transcript ?? [];
        if (full || count.current === 0) {
          count.current = tail.length;
          setEntries(tail);
        } else if (tail.length) {
          count.current += tail.length;
          setEntries((prev) => [...prev, ...tail]);
        }
        setGame(g);
        setError("");
      } catch (e) {
        if (live.current) setError(errorText(e));
      }
    },
    [id],
  );

  const load = useCallback(
    (full = false): Promise<void> => {
      queued.current += 1;
      const next = chain.current
        .then(() => fetchOnce(full))
        .finally(() => {
          queued.current -= 1;
        });
      chain.current = next;
      return next;
    },
    [fetchOnce],
  );

  useEffect(() => {
    live.current = true;
    count.current = 0;
    void load(true);
    api
      .rpgPersonas()
      .then((p) => live.current && setPersonas(p))
      .catch(() => {});
    return () => {
      live.current = false;
    };
  }, [load]);

  const active = game !== null && game.status !== "done" && game.status !== "paused";
  useEffect(() => {
    if (!foreground || !active) return;
    // A poll skips while a read is already queued: that read brings the same news.
    const t = setInterval(() => {
      if (queued.current === 0) void load();
    }, POLL_MS);
    return () => clearInterval(t);
  }, [foreground, active, load]);

  const pickNow = game ? pickPending(game) : null;
  // biome-ignore lint/correctness/useExhaustiveDependencies: a new pick is a new id; polls re-create the object
  useEffect(() => {
    if (holding.current) return;
    // The pick went away without the dice (handed back, ended or paused elsewhere).
    if (!pickNow) {
      setRolling(null);
      return;
    }
    if (shelved === pickNow.id || finished.current.has(pickNow.id)) return;
    setRolling((r) => (r?.id === pickNow.id ? r : pickNow));
  }, [pickNow?.id, shelved, rolling?.id]);

  // Keep the newest line in view as the table plays.
  // biome-ignore lint/correctness/useExhaustiveDependencies: scroll when a line lands
  useEffect(() => {
    streamEnd.current?.scrollIntoView?.({ block: "end" });
  }, [entries.length]);

  async function act(fn: () => Promise<unknown>): Promise<boolean> {
    setBusy(true);
    setActError("");
    try {
      await fn();
      await load();
      return true;
    } catch (e) {
      setActError(errorText(e));
      await load();
      return false;
    } finally {
      setBusy(false);
    }
  }

  if (!game) {
    return (
      <main className="screen-body rpg-screen">
        {error ? <p className="rpg-msg bad">{error}</p> : <p className="rpg-empty">Loading…</p>}
      </main>
    );
  }

  const badge = gameBadge(game, personas);
  const mine = ownerSeat(game);
  const pending = ownerPending(game);
  const thinking = thinkingSeat(game);
  const seats = [gmSeat(game), ...crewSeats(game)].filter((s) => s !== undefined);
  const spot = game.state.spotlight?.seat;
  const pick = rolling;
  const pickSeat = pick ? game.state.seats.find((s) => s.seat === pick.seat) : undefined;

  // Pause and the seats: a bar under an AI-only table, and in the header while the owner
  // plays, so his composer keeps the bottom of the screen as it does in the chat.
  const controls = (
    <>
      {game.status !== "done" && (
        <button
          type="button"
          className={`rpg-btn${mine ? " sm" : ""}`}
          disabled={busy}
          onClick={() =>
            void act(() => api.rpgLifecycle(game.id, game.status === "paused" ? "resume" : "pause"))
          }
        >
          {game.status === "paused" ? "Resume" : "Pause"}
        </button>
      )}
      <button
        type="button"
        className={`rpg-btn pri${mine ? " sm" : ""}`}
        onClick={() => setSeatsOpen(true)}
      >
        {mine ? "Seats" : "Take a seat"}
      </button>
    </>
  );

  return (
    <main className="screen-body rpg-screen rpg-game">
      <header className="rpg-head">
        <span className="rpg-head-t">{game.title}</span>
        {game.state.queued && <span className="rpg-dot amber" aria-hidden="true" />}
        <span className={`rpg-badge ${badge.tone}`}>{badge.text}</span>
        {mine && controls}
      </header>

      <div className="rpg-seats" aria-label="Seats">
        {seats.map((s) => (
          <div key={s.seat} className={`rpg-seat${s.seat === spot ? " spot" : ""}`}>
            <span className={`rpg-av${s.seat === "gm" ? " gm" : ""}`} aria-hidden="true">
              {seatName(s, personas).charAt(0).toUpperCase()}
            </span>
            <span className="rpg-seat-n">{seatName(s, personas)}</span>
            <span className="rpg-seat-l">{s.kind === "owner" ? "you" : seatLine(s)}</span>
          </div>
        ))}
      </div>

      {game.state.clocks.length > 0 && (
        <div className="rpg-clocks" aria-label="Clocks">
          {game.state.clocks.map((c) => (
            <span key={c.id} className="rpg-clock">
              <svg viewBox="0 0 16 16" aria-hidden="true">
                <circle cx="8" cy="8" r="7" />
                <path d={clockPie(c.filled, c.segments)} />
              </svg>
              {c.name}
              <span className="rpg-clock-n">
                {c.filled}/{c.segments}
              </span>
            </span>
          ))}
        </div>
      )}

      <div className="rpg-stream">
        <div className="rpg-lines" role="log">
          {entries.map((e, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: the transcript is append-only, so an index is a line's identity
            <Line key={i} entry={e} game={game} personas={personas} />
          ))}
        </div>
        {thinking && (
          <div className="rpg-pc rpg-thinking">
            <span className="rpg-who">{seatName(thinking, personas)} · thinking</span>
          </div>
        )}
        {pending && (
          <PendingCard
            key={pending.id}
            game={game}
            pending={pending}
            busy={busy}
            personas={personas}
            onChoose={(choice) => act(() => api.rpgRollChoose(game.id, pending.id, choice))}
            onHelp={(help) => act(() => api.rpgHelp(game.id, pending.id, help))}
            // Re-read first: picks made before the swipe move the board on.
            onReopenDice={() => void load().then(() => setShelved(null))}
          />
        )}
        {(actError || error) && <p className="rpg-msg bad">{actError || error}</p>}
        <div ref={streamEnd} />
      </div>

      {mine ? (
        <RpgComposer
          enabled={pending?.type === "move" && game.status !== "paused"}
          busy={busy}
          waiting={
            game.status === "paused"
              ? "The game is paused."
              : pending
                ? "Answer the card above first."
                : "The table is playing…"
          }
          onSend={(mode, text) =>
            pending?.type === "move"
              ? act(() => api.rpgMove(game.id, pending.id, moveText(mode, text)))
              : Promise.resolve(false)
          }
        />
      ) : null}
      {!mine && <div className="rpg-bar">{controls}</div>}

      {seatsOpen && (
        <SeatSheet
          game={game}
          personas={personas}
          busy={busy}
          onTake={(seat) =>
            act(() => api.rpgTakeSeat(game.id, seat)).then(() => setSeatsOpen(false))
          }
          onHand={(seat, persona) =>
            act(() => api.rpgHandSeat(game.id, seat, persona)).then(() => setSeatsOpen(false))
          }
          onClose={() => setSeatsOpen(false)}
        />
      )}

      {pick && (
        <DiceSheet
          key={pick.id}
          title={`Roll for ${seatName(pickSeat, personas)}${
            pick.roll === "action" ? ` · ${title(pick.action)}` : ` · ${title(pick.roll)}`
          }`}
          note={rollNote(pick)}
          sides={pick.sides ?? 6}
          picks={pick.picks ?? 0}
          picked={pick.picked ?? 0}
          onPick={async (section) => {
            const res = await api.rpgRollPick(game.id, pick.id, section);
            if (res.done) holding.current = true;
            return res;
          }}
          onDone={() => {
            holding.current = false;
            finished.current.add(pick.id);
            setRolling(null);
            void load();
          }}
          onClose={() => {
            if (holding.current) {
              holding.current = false;
              finished.current.add(pick.id);
            }
            setShelved(pick.id);
            setRolling(null);
          }}
        />
      )}
    </main>
  );
}

type PickPending = NonNullable<ReturnType<typeof pickPending>>;

/** "3d6, keep the highest · Risky · Standard". */
function rollNote(p: Extract<RpgPending, { type: "roll" }>): string {
  const n = p.pool ?? 0;
  const dice = n <= 0 ? "2d6, keep the lowest" : `${n}d6, keep the highest`;
  if (p.roll === "action") return `${dice} · ${title(p.position)} · ${title(p.effect)}`;
  return `${dice} · resist with ${title(p.attribute)}`;
}

function Line({
  entry,
  game,
  personas,
}: {
  entry: RpgEntry;
  game: RpgGame;
  personas: RpgPersona[];
}) {
  switch (entry.t) {
    case "scene":
      return (
        <p className="rpg-scene">
          Scene {entry.number} · {entry.title}
        </p>
      );
    case "narration":
      return (
        <div className="rpg-gm">
          <span className="rpg-who">{speaker(entry.seat, game, personas)}</span>
          <span className="rpg-tx">{entry.text}</span>
        </div>
      );
    case "speech":
      return (
        <div
          className={`rpg-pc${game.state.seats.find((s) => s.seat === entry.seat)?.kind === "owner" ? " me" : ""}`}
        >
          <span className="rpg-who">{speaker(entry.seat, game, personas)}</span>
          <span className="rpg-tx">{entry.text}</span>
        </div>
      );
    case "roll":
      return <RollCard entry={entry} game={game} personas={personas} />;
    case "change":
      return <p className="rpg-change">{changeText(entry, game, personas)}</p>;
    case "end":
      return (
        <div className="rpg-gm rpg-end">
          <span className="rpg-who">The game ends</span>
          <span className="rpg-tx">{entry.summary}</span>
        </div>
      );
    default:
      return null;
  }
}

function changeText(
  e: Extract<RpgEntry, { t: "change" }>,
  game: RpgGame,
  personas: RpgPersona[],
): string {
  const who = e.seat
    ? seatName(
        game.state.seats.find((s) => s.seat === e.seat),
        personas,
      )
    : "";
  const d = e.detail as Record<string, string | number | undefined>;
  switch (e.kind) {
    case "stress": {
      const by = Number(d.by ?? 0);
      return by < 0 ? `${who} clears ${-by} stress` : `${who} takes ${by} stress`;
    }
    case "harm":
      return `${who}: level ${d.level ?? "?"} harm, ${d.harm ?? ""}`.trim();
    case "clock":
      return `${d.clock ?? "A clock"} +${d.ticks ?? 1}`;
    case "trauma":
      return `${who} marks trauma${d.trauma ? `: ${d.trauma}` : ""}`;
    default:
      return `${title(e.kind)}${who ? ` · ${who}` : ""}`;
  }
}

function Dots({ n }: { n: number }) {
  return (
    <span className="rpg-dots" aria-label={`${n} of 3`}>
      {[0, 1, 2].map((i) => (
        <span key={i} className={i < n ? "on" : ""} />
      ))}
    </span>
  );
}

function RollCard({
  entry,
  game,
  personas,
}: {
  entry: RpgRollEntry;
  game: RpgGame;
  personas: RpgPersona[];
}) {
  const seat = game.state.seats.find((s) => s.seat === entry.seat);
  const name = seatName(seat, personas);
  const what = entry.action ? title(entry.action) : title(entry.roll);
  const rating = entry.action ? (seat?.sheet?.actions[entry.action] ?? null) : null;
  let keptShown = false;
  return (
    <div className="rpg-roll">
      <div className="rpg-roll-hd">
        <b>
          {name} · {what}
        </b>
        {rating !== null && <Dots n={rating} />}
        {entry.position && <span className="rpg-tag amber">{title(entry.position)}</span>}
        {entry.effect && <span className="rpg-tag steel">{title(entry.effect)}</span>}
        <span className="rpg-grow" />
        {entry.picked_by === "owner" && <span className="rpg-f">picked by you</span>}
      </div>
      <div className="rpg-roll-row">
        <span className="rpg-dice-faces">
          {entry.dice.map((d, i) => {
            const kept = !keptShown && d === entry.kept;
            if (kept) keptShown = true;
            return (
              // biome-ignore lint/suspicious/noArrayIndexKey: dice in the order thrown
              <span key={i} className={`rpg-die ${faceTone(d)}${kept ? "" : " off"}`}>
                {d}
              </span>
            );
          })}
        </span>
        <span className={`rpg-outcome-s rpg-${OUTCOME_TONE[entry.outcome]}`}>
          {OUTCOME_WORD[entry.outcome]}
        </span>
      </div>
    </div>
  );
}

function PendingCard({
  game,
  pending,
  busy,
  personas,
  onChoose,
  onHelp,
  onReopenDice,
}: {
  game: RpgGame;
  pending: RpgPending;
  busy: boolean;
  personas: RpgPersona[];
  onChoose: (choice: RpgChoice) => Promise<boolean>;
  onHelp: (help: boolean) => Promise<boolean>;
  onReopenDice: () => void;
}) {
  const seat = game.state.seats.find((s) => s.seat === pending.seat);
  const name = `${seatName(seat, personas)}${seat?.sheet ? ` · ${seat.sheet.playbook}` : ""}`;
  if (pending.type === "move") {
    const best = Object.entries(seat?.sheet?.actions ?? {})
      .filter(([, v]) => v > 0)
      .sort((a, b) => b[1] - a[1])
      .slice(0, 3);
    return (
      <div className="rpg-yours">
        <span className="rpg-yours-t">Your move, {name}</span>
        {best.length > 0 && (
          <div className="rpg-kv">
            <span className="rpg-f">Best fits</span>
            <span className="rpg-best">
              {best.map(([a, v]) => (
                <span key={a}>
                  {title(a)} <Dots n={v} />
                </span>
              ))}
            </span>
          </div>
        )}
        <p className="rpg-f">
          {seatName(gmSeat(game), personas) || "The GM"} will set position and effect once you say
          what you do.
        </p>
      </div>
    );
  }
  if (pending.type === "help") {
    const for_ = seatName(
      game.state.seats.find((s) => s.seat === pending.for_seat),
      personas,
    );
    return (
      <div className="rpg-yours">
        <span className="rpg-yours-t">
          Help {for_} {pending.action}?
        </span>
        <p className="rpg-f">It adds a die to their roll and costs you 1 stress.</p>
        <div className="rpg-btns">
          <button
            type="button"
            className="rpg-btn"
            disabled={busy}
            onClick={() => void onHelp(false)}
          >
            Not this time
          </button>
          <button
            type="button"
            className="rpg-btn pri"
            disabled={busy}
            onClick={() => void onHelp(true)}
          >
            Help
          </button>
        </div>
      </div>
    );
  }
  if (pending.type === "downtime") {
    return (
      <div className="rpg-yours">
        <span className="rpg-yours-t">Downtime</span>
        <p className="rpg-f">{pending.left} actions left. Pick them on the campaign screen.</p>
      </div>
    );
  }
  if (pending.stage === "pick") {
    return (
      <div className="rpg-yours">
        <span className="rpg-yours-t">Your roll, {name}</span>
        <button type="button" className="rpg-btn pri" onClick={onReopenDice}>
          Pick your dice
        </button>
      </div>
    );
  }
  if (pending.roll !== "action") {
    return (
      <div className="rpg-yours">
        <span className="rpg-yours-t">{pending.consequence}</span>
        <p className="rpg-f">
          Resist with {title(pending.attribute)} to reduce or avoid it. It costs stress: 6 minus
          your best die.
        </p>
        <div className="rpg-btns">
          <button
            type="button"
            className="rpg-btn"
            disabled={busy}
            onClick={() => void onChoose({ resist: false })}
          >
            Take it
          </button>
          <button
            type="button"
            className="rpg-btn pri"
            disabled={busy}
            onClick={() => void onChoose({ resist: true })}
          >
            Resist
          </button>
        </div>
      </div>
    );
  }
  return (
    <ActionChoice
      pending={pending}
      game={game}
      personas={personas}
      busy={busy}
      onChoose={onChoose}
    />
  );
}

function ActionChoice({
  pending,
  game,
  personas,
  busy,
  onChoose,
}: {
  pending: Extract<RpgPending, { type: "roll"; roll: "action" }>;
  game: RpgGame;
  personas: RpgPersona[];
  busy: boolean;
  onChoose: (choice: RpgChoice) => Promise<boolean>;
}) {
  const [push, setPush] = useState(false);
  const [bargain, setBargain] = useState(false);
  const [trade, setTrade] = useState<"effect" | "position" | null>(null);
  const [help, setHelp] = useState<string | null>(null);
  const seat = game.state.seats.find((s) => s.seat === pending.seat);
  const rating = seat?.sheet?.actions[pending.action] ?? 0;
  const pool = rating + (help ? 1 : 0) + (push || bargain ? 1 : 0);
  const o = pending.options;
  // A trade moves both dials one step: risk for reward, or safety for less.
  const position =
    trade === "effect" ? "desperate" : trade === "position" ? "controlled" : pending.position;
  const effect = trade === "effect" ? "great" : trade === "position" ? "limited" : pending.effect;
  return (
    <div className="rpg-yours">
      <div className="rpg-roll-hd">
        <b>
          {seatName(seat, personas)} · {title(pending.action)}
        </b>
        <Dots n={rating} />
        <span className="rpg-tag amber">{title(position)}</span>
        <span className="rpg-tag steel">{title(effect)}</span>
      </div>
      {pending.why && <p className="rpg-f">{pending.why}</p>}
      <div className="rpg-opts">
        {o.push && (
          <button
            type="button"
            className={`rpg-chip${push ? " on" : ""}`}
            aria-pressed={push}
            onClick={() => {
              setPush(!push);
              setBargain(false);
            }}
          >
            Push: +1d, 2 stress
          </button>
        )}
        {o.bargain && (
          <button
            type="button"
            className={`rpg-chip${bargain ? " on" : ""}`}
            aria-pressed={bargain}
            onClick={() => {
              setBargain(!bargain);
              setPush(false);
            }}
          >
            Bargain: +1d
          </button>
        )}
        {o.help_offers.map((s) => {
          const who = seatName(
            game.state.seats.find((x) => x.seat === s),
            personas,
          );
          return (
            <button
              key={s}
              type="button"
              className={`rpg-chip${help === s ? " on" : ""}`}
              aria-pressed={help === s}
              onClick={() => setHelp(help === s ? null : s)}
            >
              Help from {who}: +1d
            </button>
          );
        })}
        {o.trade.includes("effect") && (
          <button
            type="button"
            className={`rpg-chip${trade === "effect" ? " on" : ""}`}
            aria-pressed={trade === "effect"}
            onClick={() => setTrade(trade === "effect" ? null : "effect")}
          >
            More risk, more effect
          </button>
        )}
        {o.trade.includes("position") && (
          <button
            type="button"
            className={`rpg-chip${trade === "position" ? " on" : ""}`}
            aria-pressed={trade === "position"}
            onClick={() => setTrade(trade === "position" ? null : "position")}
          >
            Less risk, less effect
          </button>
        )}
      </div>
      {bargain && o.bargain && <p className="rpg-bargain">The cost: {o.bargain}</p>}
      <button
        type="button"
        className="rpg-btn pri"
        disabled={busy}
        onClick={() => void onChoose({ push, bargain, trade, help })}
      >
        Roll {pool <= 0 ? "2d, keep the lowest" : `${pool}d`}
      </button>
    </div>
  );
}

function SeatSheet({
  game,
  personas,
  busy,
  onTake,
  onHand,
  onClose,
}: {
  game: RpgGame;
  personas: RpgPersona[];
  busy: boolean;
  onTake: (seat: string) => void;
  onHand: (seat: string, persona: string) => void;
  onClose: () => void;
}) {
  const fallback = personas.find((p) => p.name === "crew")?.name ?? "crew";
  return (
    <Sheet title="Take a seat" onClose={onClose}>
      <p className="rpg-f rpg-sheet-note">
        The persona hands the character over at the end of its turn. Give it back any time.
      </p>
      <div className="rpg-seat-rows">
        {crewSeats(game).map((s) => (
          <div key={s.seat} className="rpg-seat-row">
            <span className="rpg-av" aria-hidden="true">
              {seatName(s, personas).charAt(0).toUpperCase()}
            </span>
            <span className="rpg-grow">
              <span className="rpg-t">
                {seatName(s, personas)}
                {s.sheet ? ` · ${s.sheet.playbook}` : ""}
              </span>
              <span className="rpg-f">
                {s.kind === "owner" ? "You" : personaName(s.persona, personas)}
              </span>
            </span>
            {s.kind === "owner" ? (
              <button
                type="button"
                className="rpg-btn sm"
                disabled={busy}
                onClick={() => onHand(s.seat, s.persona ?? fallback)}
              >
                Give back
              </button>
            ) : (
              <button
                type="button"
                className="rpg-btn sm"
                disabled={busy}
                onClick={() => onTake(s.seat)}
              >
                Take
              </button>
            )}
          </div>
        ))}
      </div>
    </Sheet>
  );
}
