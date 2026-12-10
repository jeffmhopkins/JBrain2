// The guest seat page (SCIFI_RPG_PLAN.md §3b): /rpg/seat#t=<token>, mounted from main.tsx in
// place of the owner app. It is the director's view the owner plays on, narrowed to the one
// seat the link holds: the scene and the table's transcript, this seat's own sheet and
// portrait, the others as names and faces, and the owner's own cards, composer and dice sheet
// for whatever waits on this seat. It talks only to /api/rpg-seat (its own client), so there
// is no owner route, login or launcher here.

import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { RpgEntry, RpgGame, RpgSeat } from "../../api/client";
import { Sheet } from "../../components/Sheet";
import { LinkIcon } from "../../components/icons";
import "../../screens/rpg.css";
import { useForeground } from "../../visibility";
import { ATTRIBUTES, Portrait } from "../CharacterView";
import { DiceSheet } from "../DiceSheet";
import { Line, PendingCard, type PickPending, rollNote, rollTitle } from "../GameView";
import { type ComposerMode, RpgComposer } from "../RpgComposer";
import { RulesInfo } from "../RulesInfo";
import { ClockChip, Dots } from "../bits";
import { STRESS_MAX, moveText, seatLine, title } from "../game";
import { CombatTracker, isTraveller, termsFallback } from "../traveller/TravellerPlay";
import { TravellerSummary } from "../traveller/TravellerSheet";
import { travellerSheet } from "../traveller/body";
import { CHECK_RULE } from "../traveller/coach";
import { type SeatClient, SeatError, type SeatState, type SeatView, seatClient } from "./client";
import { forgetSeatToken, guardSeatPage, takeSeatToken } from "./link";

// While the stream is down (or the box has none), the page reads the view on this beat.
const POLL_MS = 2500;
const RETRY_MAX_MS = 15_000;

type Mode = "do" | "say";
// A guest has no Ask (that route is the owner's) and every move ends the turn: a line said
// in character is sent as the move, quoted.
const MODES: ComposerMode<Mode>[] = [
  {
    id: "do",
    label: "Do",
    placeholder: "What does your character do? This ends your turn.",
    maxLength: 2000,
  },
  {
    id: "say",
    label: "Say",
    placeholder: "Say something in character. This ends your turn.",
    maxLength: 2000,
  },
];

/** The view as the shared play-screen pieces read a game. In those helpers an `owner` seat is
 *  the one the screen's holder plays, so here that is this seat; the others become plain
 *  seats with a name-only sheet, which is all the guest is shown of them. */
export function tableGame(view: SeatView): RpgGame {
  const others: RpgSeat[] = view.table
    .filter((t) => t.seat !== view.seat)
    .map((t) =>
      t.seat === "gm"
        ? { seat: "gm", kind: "persona", persona: t.name }
        : {
            seat: t.seat,
            kind: "persona",
            sheet: {
              name: t.name,
              playbook: t.playbook ?? "",
              actions: {},
              stress: 0,
              trauma: [],
              harm: {},
              xp: {},
              abilities: [],
              dead: false,
            },
          },
    );
  const seats = [...others, { ...view.you, kind: "owner" as const }].sort((a, b) =>
    a.seat === "gm" ? -1 : b.seat === "gm" ? 1 : a.seat.localeCompare(b.seat),
  );
  return {
    id: view.game.id,
    campaign_id: 0,
    kind: view.game.kind,
    title: view.game.title,
    status: view.game.status,
    sessions: 0,
    updated_at: "",
    state: {
      version: 0,
      scene: view.scene,
      spotlight: view.spotlight,
      seats,
      clocks: view.clocks,
      ship: view.ship,
      pending: view.pending,
      queued: view.queued,
      budget: { turns: 0, turn_cap: 0, started_at: "" },
      ...(view.ruleset === "traveller"
        ? { ruleset: "traveller" as const, combat: view.combat ?? null }
        : {}),
    },
    transcript: view.transcript,
  };
}

function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const t = setTimeout(resolve, ms);
    signal.addEventListener("abort", () => {
      clearTimeout(t);
      resolve();
    });
  });
}

/** Portraits fetched with the header and shown from object URLs, one fetch per picture. */
function usePortraits(client: SeatClient, urls: (string | null)[]): Map<string, string> {
  const [loaded, setLoaded] = useState(() => new Map<string, string>());
  const asked = useRef(new Set<string>());
  const made = useRef<string[]>([]);
  const key = urls.filter(Boolean).join("|");
  // biome-ignore lint/correctness/useExhaustiveDependencies: `key` is the urls' identity
  useEffect(() => {
    if (typeof URL.createObjectURL !== "function") return;
    for (const url of urls) {
      if (!url || asked.current.has(url)) continue;
      asked.current.add(url);
      client
        .portrait(url)
        .then((blob) => {
          const obj = URL.createObjectURL(blob);
          made.current.push(obj);
          setLoaded((m) => new Map(m).set(url, obj));
        })
        .catch(() => {});
    }
  }, [client, key]);
  useEffect(
    () => () => {
      for (const u of made.current) URL.revokeObjectURL(u);
    },
    [],
  );
  return loaded;
}

type Phase = "loading" | "ready" | "gone" | "error";

export function SeatApp(): ReactNode {
  const [token] = useState(takeSeatToken);
  const client = useMemo(() => (token ? seatClient(token) : null), [token]);
  useEffect(() => guardSeatPage(), []);
  if (!client) return <Gone />;
  return <SeatPage client={client} />;
}

export function SeatPage({ client }: { client: SeatClient }): ReactNode {
  const [phase, setPhase] = useState<Phase>("loading");
  const [view, setView] = useState<SeatView | null>(null);
  const [error, setError] = useState("");
  const [actError, setActError] = useState("");
  const [busy, setBusy] = useState(false);
  const [sheetOpen, setSheetOpen] = useState(false);
  const [shelved, setShelved] = useState<string | null>(null);
  const [rolling, setRolling] = useState<PickPending | null>(null);
  const holding = useRef(false);
  const finished = useRef(new Set<string>());
  const live = useRef(true);
  const streaming = useRef(false);
  const inflight = useRef<Promise<void> | null>(null);
  const again = useRef(false);
  // Transcript entries held, so reads and the stream ask only for what follows them.
  const count = useRef(0);
  // The game ended: the page stops asking for news (the box has none left to send).
  const ended = useRef(false);
  // Bumped by every state the stream delivers. A read that went out before one of them came
  // back older than it, so it keeps the stream's pending, spotlight and status and adds only
  // its transcript tail: otherwise a slow read puts back a decision already answered.
  const stateSeq = useRef(0);
  const streamEnd = useRef<HTMLDivElement>(null);
  const foreground = useForeground();

  const gone = useCallback(() => {
    forgetSeatToken();
    setPhase("gone");
  }, []);

  // The transcript is append-only, so after the first read each read asks only for what
  // follows the last entry held (`?after=`) and appends it, and the stream's entries are
  // appended as they land: nothing re-reads the whole game on every event.
  const fetchOnce = useCallback(async () => {
    try {
      const known = count.current;
      const seq = stateSeq.current;
      const v = await client.view(known > 0 ? known - 1 : undefined);
      if (!live.current) return;
      const stale = stateSeq.current !== seq;
      const base = (prev: SeatView | null): SeatView => (stale && prev ? prev : v);
      const tail = v.transcript ?? [];
      const from = v.offset ?? 0;
      const have = count.current;
      if (known === 0 || from === 0) {
        // A whole transcript. The stream may have appended past it while the read was out:
        // the longer of the two is the newer, as nothing is ever taken out.
        count.current = Math.max(have, tail.length);
        setView((prev) => ({
          ...base(prev),
          transcript: prev && prev.transcript.length > tail.length ? prev.transcript : tail,
        }));
      } else if (from <= have) {
        const fresh = tail.slice(have - from);
        count.current = have + fresh.length;
        setView((prev) => ({
          ...base(prev),
          transcript: [...(prev?.transcript ?? []), ...fresh],
        }));
      } else {
        // Out of step (entries this page never saw): read it all again.
        count.current = 0;
        again.current = true;
        return;
      }
      if (!stale) ended.current = v.game.status === "done";
      setError("");
      setPhase("ready");
    } catch (e) {
      if (!live.current) return;
      if (e instanceof SeatError && e.status === 401) gone();
      else {
        setError(e instanceof Error ? e.message : String(e));
        setPhase((p) => (p === "loading" ? "error" : p));
      }
    }
  }, [client, gone]);

  // One read at a time; news arriving mid-read asks for one more after it, never a pile.
  const load = useCallback((): Promise<void> => {
    if (inflight.current) {
      again.current = true;
      return inflight.current;
    }
    const run = async () => {
      do {
        again.current = false;
        await fetchOnce();
      } while (again.current && live.current);
    };
    inflight.current = run().finally(() => {
      inflight.current = null;
    });
    return inflight.current;
  }, [fetchOnce]);

  useEffect(() => {
    live.current = true;
    void load();
    return () => {
      live.current = false;
    };
  }, [load]);

  // A first read that failed for any reason but a dead link (the box restarting, a dropped
  // connection) is tried again, further apart each time, until the table answers.
  useEffect(() => {
    if (phase !== "error") return;
    const ctl = new AbortController();
    void (async () => {
      let delay = 1000;
      while (!ctl.signal.aborted) {
        await sleep(delay, ctl.signal);
        if (ctl.signal.aborted) break;
        await load();
        delay = Math.min(delay * 2, RETRY_MAX_MS);
      }
    })();
    return () => ctl.abort();
  }, [phase, load]);

  const onEvent = useCallback(
    (e: Record<string, unknown>) => {
      streaming.current = true;
      if (typeof e.index === "number" && e.entry && typeof e.entry === "object") {
        if (e.index === count.current) {
          count.current += 1;
          const entry = e.entry as RpgEntry;
          setView((prev) => prev && { ...prev, transcript: [...prev.transcript, entry] });
        } else if (e.index > count.current) {
          // A gap: the read fills it.
          void load();
        }
        return;
      }
      if (e.state && typeof e.state === "object") {
        const state = e.state as SeatState;
        stateSeq.current += 1;
        ended.current = state.game.status === "done";
        setView((prev) => prev && { ...prev, ...state, transcript: prev.transcript });
        return;
      }
      // The link closed: the read says whether it is gone or the game ended.
      if (e.error) void load();
    },
    [load],
  );

  useEffect(() => {
    if (phase !== "ready" || !foreground) return;
    const ctl = new AbortController();
    void (async () => {
      let delay = 1000;
      while (!ctl.signal.aborted && !ended.current) {
        try {
          const known = count.current;
          await client.stream(onEvent, ctl.signal, known > 0 ? known - 1 : undefined);
          delay = 1000;
        } catch (e) {
          if (ctl.signal.aborted) break;
          if (e instanceof SeatError && e.status === 401) {
            gone();
            break;
          }
        }
        streaming.current = false;
        if (ctl.signal.aborted) break;
        // A stream that closed may mean the link ended: the read says which.
        await load();
        if (ended.current) break;
        await sleep(delay, ctl.signal);
        delay = Math.min(delay * 2, RETRY_MAX_MS);
      }
    })();
    return () => {
      ctl.abort();
      streaming.current = false;
    };
  }, [phase, foreground, client, load, gone, onEvent]);

  useEffect(() => {
    if (phase !== "ready" || !foreground) return;
    const t = setInterval(() => {
      if (!streaming.current && !inflight.current && !ended.current) void load();
    }, POLL_MS);
    return () => clearInterval(t);
  }, [phase, foreground, load]);

  const game = useMemo(() => (view ? tableGame(view) : null), [view]);
  const pending = view?.pending ?? null;
  const pickNow =
    pending && pending.type === "roll" && pending.stage === "pick" && pending.picks
      ? pending
      : null;
  // biome-ignore lint/correctness/useExhaustiveDependencies: a new pick is a new id; reads re-create the object
  useEffect(() => {
    if (holding.current) return;
    if (!pickNow) {
      setRolling(null);
      return;
    }
    if (shelved === pickNow.id || finished.current.has(pickNow.id)) return;
    setRolling((r) => (r?.id === pickNow.id ? r : pickNow));
  }, [pickNow?.id, shelved, rolling?.id]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: scroll when a line lands
  useEffect(() => {
    streamEnd.current?.scrollIntoView?.({ block: "end" });
  }, [view?.transcript.length]);

  async function act(fn: () => Promise<unknown>): Promise<boolean> {
    setBusy(true);
    setActError("");
    try {
      await fn();
      await load();
      return true;
    } catch (e) {
      if (e instanceof SeatError && e.status === 401) {
        gone();
        return false;
      }
      setActError(refusal(e));
      await load();
      return false;
    } finally {
      setBusy(false);
    }
  }

  if (phase === "gone") return <Gone />;
  if (!view || !game) {
    return (
      <main className="screen-body rpg-screen rpg-seat-page">
        {phase === "error" ? (
          <p className="rpg-msg bad" role="alert">
            {error || "Couldn't reach the table."} Trying again…
          </p>
        ) : (
          <p className="rpg-empty">Loading…</p>
        )}
      </main>
    );
  }

  const me = view.you;
  const myName = me.sheet?.name ?? view.seat;
  const portraits = new Map<string, string | null>(
    [...view.table, { seat: view.seat, portrait_url: me.portrait_url }].map((t) => [
      t.seat,
      t.portrait_url,
    ]),
  );
  const spot = view.spotlight?.seat;
  const spotName = view.table.find((t) => t.seat === spot)?.name;
  const done = view.game.status === "done";
  const outOfTurns = view.turns_left <= 0;
  const waiting = done
    ? "The game has ended."
    : view.game.status === "paused"
      ? "The game is paused."
      : outOfTurns
        ? "This seat has used all its turns."
        : pending
          ? "Answer the card above first."
          : spot && spot !== view.seat && spotName
            ? `Waiting on ${spotName}…`
            : "Waiting on the table…";
  const pick = rolling;

  return (
    <SeatBody
      client={client}
      view={view}
      game={game}
      portraits={portraits}
      header={
        <header className="rpg-head">
          <span className="rpg-head-t">{view.game.title}</span>
          <span className={`rpg-badge ${outOfTurns ? "amber" : "steel"}`}>
            {done ? "Ended" : `${view.turns_left} turn${view.turns_left === 1 ? "" : "s"} left`}
          </span>
          <button type="button" className="rpg-btn sm" onClick={() => setSheetOpen(true)}>
            {myName}
          </button>
        </header>
      }
    >
      <div className="rpg-stream">
        <div className="rpg-lines" role="log">
          {view.transcript.map((e, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: the transcript is append-only
            <Line key={i} entry={e} game={game} personas={[]} />
          ))}
        </div>
        {!pending && !done && spot && spot !== view.seat && spotName && (
          <div className="rpg-pc rpg-thinking">
            <span className="rpg-who">Waiting on {spotName}</span>
          </div>
        )}
        {isTraveller(game) && <CombatTracker game={game} personas={[]} terms={termsFallback} />}
        {pending && pending.type !== "downtime" && (
          <PendingCard
            key={pending.id}
            game={game}
            pending={pending}
            busy={busy}
            personas={[]}
            onChoose={(choice) => act(() => client.choose(pending.id, choice))}
            onHelp={(help) => act(() => client.help(pending.id, help))}
            onReopenDice={() => void load().then(() => setShelved(null))}
          />
        )}
        {(actError || error) && (
          <p className="rpg-msg bad" role="alert">
            {actError || error}
          </p>
        )}
        <div ref={streamEnd} />
      </div>

      <RpgComposer<Mode>
        modes={MODES}
        enabled={pending?.type === "move" && !outOfTurns && view.game.status !== "paused" && !done}
        busy={busy}
        waiting={waiting}
        onSend={(mode, text) =>
          pending?.type === "move"
            ? act(() => client.move(pending.id, moveText(mode, text)))
            : Promise.resolve(false)
        }
      />

      {sheetOpen && (
        <MySheet
          seat={me}
          portrait={portraits.get(view.seat) ?? null}
          client={client}
          onClose={() => setSheetOpen(false)}
        />
      )}

      {pick && (
        <DiceSheet
          key={pick.id}
          title={`Roll for ${myName} · ${rollTitle(pick)}`}
          note={rollNote(pick)}
          info={pick.roll === "action" ? "roll" : pick.roll === "vice" ? "stress" : "resist"}
          {...(pick.roll === "check" ? { infoRule: CHECK_RULE } : {})}
          sides={pick.sides ?? 6}
          picks={pick.picks ?? 0}
          picked={pick.picked ?? 0}
          onPick={async (section) => {
            try {
              const res = await client.pick(pick.id, section);
              if (res.done) holding.current = true;
              return res;
            } catch (e) {
              if (e instanceof SeatError && e.status === 401) gone();
              throw e;
            }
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
    </SeatBody>
  );
}

/** What a refused act says. A 409 means the table moved on (the read that follows shows
 *  where); a 429 is either the seat's turns spent or the box asking for a pause. */
function refusal(e: unknown): string {
  if (e instanceof SeatError) {
    if (e.status === 409) return "The table moved on before that landed. Here is where it is now.";
    if (e.status === 429) {
      return /turn/i.test(e.message)
        ? "This seat has used all its turns. Ask whoever shared it for more."
        : "Slow down a moment, then try again.";
    }
    return e.message;
  }
  return e instanceof Error ? e.message : String(e);
}

function SeatBody({
  client,
  view,
  game,
  portraits,
  header,
  children,
}: {
  client: SeatClient;
  view: SeatView;
  game: RpgGame;
  portraits: Map<string, string | null>;
  header: ReactNode;
  children: ReactNode;
}) {
  const faces = usePortraits(client, [...portraits.values()]);
  const spot = view.spotlight?.seat;
  return (
    <main className="screen-body rpg-screen rpg-game rpg-seat-page">
      {header}
      <div className="rpg-seats" aria-label="Seats">
        {game.state.seats.map((s) => {
          const name =
            s.seat === "gm"
              ? (s.persona ?? "GM")
              : (s.sheet?.name ?? s.seat.replace(/^s/, "Seat "));
          const src = faces.get(portraits.get(s.seat) ?? "");
          return (
            <div key={s.seat} className={`rpg-seat${s.seat === spot ? " spot" : ""}`}>
              {src ? (
                <img className="rpg-portrait sm" src={src} alt="" />
              ) : (
                <span className={`rpg-av${s.seat === "gm" ? " gm" : ""}`} aria-hidden="true">
                  {name.charAt(0).toUpperCase()}
                </span>
              )}
              <span className="rpg-seat-n">{name}</span>
              <span className="rpg-seat-l">
                {s.seat === view.seat ? `you · ${seatLine(s)}` : s.seat === "gm" ? "GM" : ""}
              </span>
            </div>
          );
        })}
        <span className="rpg-strip-info">
          <RulesInfo topic="seats" />
        </span>
      </div>
      {view.clocks.length > 0 && (
        <div className="rpg-clocks" aria-label="Clocks">
          {view.clocks.map((c) => (
            <ClockChip key={c.id} name={c.name} filled={c.filled} segments={c.segments} />
          ))}
          <span className="rpg-strip-info">
            <RulesInfo topic="clocks" />
          </span>
        </div>
      )}
      {children}
    </main>
  );
}

/** This seat's own sheet: the guest's character, its portrait and every number on it. */
function MySheet({
  seat,
  portrait,
  client,
  onClose,
}: {
  seat: SeatView["you"];
  portrait: string | null;
  client: SeatClient;
  onClose: () => void;
}) {
  const faces = usePortraits(client, [portrait]);
  const traveller = travellerSheet(seat);
  if (traveller) {
    const name = traveller.lifepath.name ?? seat.seat;
    return (
      <Sheet title={`${name} · Traveller`} onClose={onClose}>
        <div className="rpg-form">
          <section className="rpg-hero">
            <Portrait c={{ name, portrait_url: faces.get(portrait ?? "") ?? null }} size="lg" />
          </section>
          <TravellerSummary path={traveller.lifepath} terms={{}} />
        </div>
      </Sheet>
    );
  }
  const s = seat.sheet;
  const name = s?.name ?? seat.seat;
  const harm = Object.entries(s?.harm ?? {}).flatMap(([level, list]) =>
    list.map((h) => `${h} (${level})`),
  );
  return (
    <Sheet title={s ? `${name} · ${s.playbook}` : name} onClose={onClose}>
      <div className="rpg-form">
        <section className="rpg-hero">
          <Portrait c={{ name, portrait_url: faces.get(portrait ?? "") ?? null }} size="lg" />
        </section>
        {s && (
          <>
            <section className="rpg-card rpg-pad" aria-label="Actions">
              {Object.entries(ATTRIBUTES).map(([attr, acts]) => (
                <div key={attr} className="rpg-attr">
                  <span className="rpg-label">{title(attr)}</span>
                  <span className="rpg-attr-acts">
                    {acts.map((a) => (
                      <span key={a} className="rpg-act">
                        {title(a)} <Dots n={s.actions[a] ?? 0} />
                      </span>
                    ))}
                  </span>
                </div>
              ))}
            </section>
            <section className="rpg-card rpg-pad">
              <div className="rpg-kv">
                <span className="rpg-f">Stress</span>
                <b>
                  {s.stress}/{STRESS_MAX}
                </b>
              </div>
              <div className="rpg-kv">
                <span className="rpg-f">Harm</span>
                <b>{harm.length ? harm.join(", ") : "None"}</b>
              </div>
              {s.trauma.length > 0 && (
                <div className="rpg-kv">
                  <span className="rpg-f">Trauma</span>
                  <b>{s.trauma.join(", ")}</b>
                </div>
              )}
              <div className="rpg-kv">
                <span className="rpg-f">Abilities</span>
                <b>{s.abilities.join(", ") || "None"}</b>
              </div>
              {s.dead && <p className="rpg-msg bad">Dead.</p>}
            </section>
          </>
        )}
      </div>
    </Sheet>
  );
}

/** Every dead link reads the same, as the box answers them all the same. */
function Gone() {
  return (
    <main className="cs-page">
      <div className="cs-gone">
        <span className="cs-gone-disc" aria-hidden="true">
          <LinkIcon size={24} />
        </span>
        <h1 className="cs-gone-ttl">This seat link is no longer active</h1>
        <p className="cs-gone-sub">
          It may have expired, run out of turns, or been turned off. Ask whoever shared it for a new
          one.
        </p>
      </div>
    </main>
  );
}
