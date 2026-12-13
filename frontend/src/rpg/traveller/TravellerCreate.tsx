// Making a Traveller, the rulebook's whole lifepath, one step at a time
// (docs/plans/TRAVELLER_PLAN.md §4; binding mock docs/mocks/traveller/b-coach.html). Each step
// opens with a violet coach card saying what happens now and next (hideable), every term has
// an ⓘ with the rules pack's own explanation and page, and a roll shows its target and DMs
// before it is made. The owner picks every die from hidden boards (DiceSheet), or asks the
// box to roll; the server deals the dice only once the step is chosen.

import {
  type ReactNode,
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  type TravellerEventStep,
  type TravellerGear,
  type TravellerHint,
  type TravellerHintAction,
  type TravellerOdds,
  type TravellerPack,
  type TravellerPackageEntry,
  type TravellerPending,
  type TravellerTerm,
  type TravellerView,
  api,
} from "../../api/client";
import { useBackLayer } from "../../backLayers";
import { Sheet } from "../../components/Sheet";
import { DiceSheet } from "../DiceSheet";
import { errorText } from "../bits";
import { TermBar } from "./TermBar";
import { AppearanceCard, HistoryCard, PersonalityCard, TravellerSummary } from "./TravellerSheet";
import {
  DraftButton,
  TermInfo,
  characteristicDm,
  freshEntries,
  resultLine,
  skillTerm,
  storyLine,
} from "./bits";
import { CHECK_RULE, COACH, ROLL_NAMES, STAGES, stageOf } from "./coach";
import { CALLSIGN_TERM, CULTURES, type Gender, cultureTerm, names } from "./names";

const CHARS = ["STR", "DEX", "END", "INT", "EDU", "SOC"] as const;
const HIDDEN_KEY = "traveller.coach.hidden";

/** Runs a step; resolves true once the box took it, false when it refused. */
type Run = (action: string, args?: Record<string, unknown>) => Promise<boolean>;

function useHiddenCoach(): [Set<string>, (step: string) => void] {
  const [hidden, setHidden] = useState<Set<string>>(() => {
    try {
      return new Set(JSON.parse(localStorage.getItem(HIDDEN_KEY) ?? "[]") as string[]);
    } catch {
      return new Set();
    }
  });
  const toggle = (step: string) =>
    setHidden((prev) => {
      const next = new Set(prev);
      if (next.has(step)) next.delete(step);
      else next.add(step);
      localStorage.setItem(HIDDEN_KEY, JSON.stringify([...next]));
      return next;
    });
  return [hidden, toggle];
}

/** A Traveller in the making, or (with no id) the form that starts one. */
export function TravellerCreate({
  id,
  onStarted,
  onClose,
}: {
  id: number | null;
  onStarted: (id: number) => void;
  onClose: () => void;
}) {
  useBackLayer(onClose);
  if (id === null) return <StartForm onStarted={onStarted} />;
  return <Lifepath key={id} id={id} onClose={onClose} />;
}

/** Names to choose from, by the culture the Traveller grew up in; reroll as often as liked. */
function NameSheet({ onPick, onClose }: { onPick: (name: string) => void; onClose: () => void }) {
  const [culture, setCulture] = useState(CULTURES[0]?.id ?? "");
  const [gender, setGender] = useState<Gender>("any");
  const [callsign, setCallsign] = useState(false);
  const [roll, setRoll] = useState(0);
  // biome-ignore lint/correctness/useExhaustiveDependencies: `roll` is the reroll itself
  const offered = useMemo(
    () => names(culture, gender, callsign),
    [culture, gender, callsign, roll],
  );
  const chosen = CULTURES.find((c) => c.id === culture);
  return (
    <Sheet title="Generate a name" onClose={onClose}>
      <div className="tv-col">
        <span className="rpg-f">Where they grew up</span>
        {CULTURES.map((c) => (
          <Choice
            key={c.id}
            title={c.name}
            on={c.id === culture}
            info={cultureTerm(c)}
            onClick={() => setCulture(c.id)}
          />
        ))}
        {chosen?.gendered && (
          <>
            <span className="rpg-f">Given name</span>
            {(
              [
                ["any", "Any"],
                ["feminine", "Feminine"],
                ["masculine", "Masculine"],
              ] as const
            ).map(([g, label]) => (
              <Choice key={g} title={label} on={gender === g} onClick={() => setGender(g)} />
            ))}
          </>
        )}
        <Choice
          title="Add a nickname or callsign"
          on={callsign}
          info={CALLSIGN_TERM}
          onClick={() => setCallsign(!callsign)}
        />
        <span className="rpg-f">Tap a name to use it</span>
        {offered.map((n) => (
          <button key={n} type="button" className="rpg-btn" onClick={() => onPick(n)}>
            {n}
          </button>
        ))}
        <button type="button" className="rpg-btn pri" onClick={() => setRoll(roll + 1)}>
          Roll again
        </button>
      </div>
    </Sheet>
  );
}

function StartForm({ onStarted }: { onStarted: (id: number) => void }) {
  const [packs, setPacks] = useState<TravellerPack[] | null>(null);
  const [pack, setPack] = useState("");
  const [name, setName] = useState("");
  const [naming, setNaming] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api
      .travellerPacks()
      .then((all) => {
        const found = all.filter((p) => p.ruleset === "traveller");
        setPacks(found);
        setPack(found[0]?.id ?? "");
      })
      .catch((e: unknown) => setError(errorText(e)));
  }, []);

  async function start() {
    setBusy(true);
    setError("");
    try {
      onStarted((await api.travellerStart(name.trim(), pack)).id);
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
    }
  }

  return (
    <main className="screen-body rpg-screen">
      <span className="rpg-label">New Traveller</span>
      <section className="rpg-card rpg-pad tv-form">
        {packs !== null && packs.length === 0 && (
          <p className="rpg-empty">No Traveller rules pack is on this box yet.</p>
        )}
        <label className="tv-field">
          <span>Name</span>
          <input value={name} maxLength={80} onChange={(e) => setName(e.target.value)} />
        </label>
        <button type="button" className="rpg-btn" onClick={() => setNaming(true)}>
          Generate a name
        </button>
        {naming && (
          <NameSheet
            onPick={(n) => {
              setName(n);
              setNaming(false);
            }}
            onClose={() => setNaming(false)}
          />
        )}
        {packs && packs.length > 1 && (
          <div className="tv-col">
            <span className="rpg-f">Rules</span>
            {packs.map((p) => (
              <Choice key={p.id} title={p.name} on={p.id === pack} onClick={() => setPack(p.id)} />
            ))}
          </div>
        )}
        {error && <p className="rpg-msg bad">{error}</p>}
        <button
          type="button"
          className="rpg-btn pri"
          disabled={busy || !name.trim() || !pack}
          onClick={() => void start()}
        >
          Begin the lifepath
        </button>
      </section>
    </main>
  );
}

function Lifepath({ id, onClose }: { id: number; onClose: () => void }) {
  const [view, setView] = useState<TravellerView | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [rolling, setRolling] = useState(false);
  const [hidden, toggleCoach] = useHiddenCoach();
  const latest = useRef<TravellerView | null>(null);

  const [cancelling, setCancelling] = useState(false);
  // What the last step did, in words, until the next one starts.
  const [fresh, setFresh] = useState<string[]>([]);
  const shown = useRef<TravellerView | null>(null);
  const show = useCallback((v: TravellerView) => {
    const before = shown.current?.lifepath.log ?? v.lifepath.log;
    shown.current = v;
    const added = freshEntries(before, v.lifepath.log);
    // Picking what aging takes is its own step: say the roll that asked for it alongside.
    const aged = added.findIndex((e) => e.what === "aged");
    if (aged >= 0 && !added.some((e) => e.what === "ageing")) {
      const log = v.lifepath.log;
      for (let i = log.length - added.length + aged - 1; i >= 0; i--) {
        if (log[i]?.what === "ageing") {
          added.unshift(log[i] as (typeof log)[number]);
          break;
        }
      }
    }
    const lines = added.map(resultLine).filter((x): x is string => x !== null);
    // A career that ends without the player choosing it needs its reason said.
    if (lines.some((l) => l.endsWith("failed.")) && lines.some((l) => l.startsWith("Your time in")))
      lines.push(
        "A failed survival roll, or a promotion roll no higher than your terms served, ends a career.",
      );
    if (lines.length > 0) setFresh(lines);
    setView(v);
  }, []);

  // Reloads never reopen the dice sheet: closing it must leave the "Take them back" card
  // reachable. Only the first load (a roll dealt before a page reload) and a fresh deal open it.
  const load = useCallback(
    (open = false) =>
      api
        .traveller(id)
        .then((v) => {
          show(v);
          if (open && v.roll) setRolling(true);
        })
        .catch((e: unknown) => setError(errorText(e))),
    [id, show],
  );

  useEffect(() => {
    void load(true);
  }, [load]);

  const last = useRef("");
  const run = useCallback(
    async (
      action: string,
      args: Record<string, unknown> = {},
      dice: "mine" | "engine" = "mine",
    ) => {
      setBusy(true);
      setError("");
      setFresh([]);
      last.current = action;
      try {
        const v = await api.travellerStep(id, action, args, dice);
        show(v);
        if (v.roll) setRolling(true);
        return true;
      } catch (e) {
        setError(errorText(e));
        // A refusal after dice were seen keeps them: the view shows them held.
        void load();
        return false;
      } finally {
        setBusy(false);
      }
    },
    [id, load, show],
  );

  // Choosing to stay is the whole decision: the next term starts without asking again.
  useEffect(() => {
    if (view?.step === "term" && last.current === "stay" && !busy) {
      last.current = "";
      void run("continue_career");
    }
  }, [view, busy, run]);

  if (!view) {
    return (
      <main className="screen-body rpg-screen">
        {error ? <p className="rpg-msg bad">{error}</p> : <p className="rpg-empty">Loading…</p>}
      </main>
    );
  }

  const step = view.step;
  const stage = stageOf(step);
  const coach = COACH[step];
  const terms = Object.fromEntries([...view.glossary, ...view.help].map((t) => [t.id, t]));
  const ctx: StepContext = {
    view,
    terms,
    // Dealt dice must be picked or taken back before any other step can run.
    busy: busy || rolling || view.roll !== null,
    run: (a, args) => run(a, args),
    roll: (a, args, engine) => void run(a, args, engine ? "engine" : "mine"),
    close: onClose,
    show,
  };

  // A new Ally, Contact, Rival or Enemy is asked about once, before anything else goes on.
  const asking = view.lifepath.associates.findIndex((a) => a.about === undefined);

  return (
    <PickInfo.Provider value={infoFor(view)}>
      <PickHeld.Provider value={heldFor(view)}>
        <main className="screen-body rpg-screen tv">
          <div
            className="tv-steps"
            role="img"
            aria-label={`Stage ${stage + 1} of ${STAGES.length}`}
          >
            {STAGES.map((s, i) => (
              <i key={s.name} className={i < stage ? "d" : i === stage ? "c" : ""} />
            ))}
          </div>
          <span className="tv-stage">
            Step {stage + 1} of {STAGES.length} · {STAGES[stage]?.name}
          </span>
          <TermBar step={step} path={view.lifepath} />

          {coach && (
            <section
              className={`tv-coach${hidden.has(step) ? " folded" : ""}`}
              aria-label="What now"
            >
              <div className="tv-coach-k">
                <span>{coach.title}</span>
                <button type="button" className="rpg-link" onClick={() => toggleCoach(step)}>
                  {hidden.has(step) ? "Show" : "Hide"}
                </button>
              </div>
              {!hidden.has(step) && coach.body && <p>{coach.body}</p>}
              {!hidden.has(step) && coach.steps && (
                <ol>
                  {coach.steps.map((s) => (
                    <li key={s}>{s}</li>
                  ))}
                </ol>
              )}
              {!hidden.has(step) && view.help.length > 0 && (
                <div className="tv-terms">
                  {view.help.map((t) => (
                    <span key={t.id} className="tv-term">
                      {t.term}
                      <TermInfo term={t} />
                    </span>
                  ))}
                </div>
              )}
            </section>
          )}

          {error && <p className="rpg-msg bad">{error}</p>}
          {fresh.length > 0 && (
            <section className="tv-fresh" aria-label="What just happened">
              <span className="rpg-label">What just happened</span>
              {fresh.map((l, i) => (
                // biome-ignore lint/suspicious/noArrayIndexKey: a fixed list shown once
                <p key={i} className={/failed\.$/.test(l) ? "bad" : ""}>
                  {l}
                </p>
              ))}
              {step !== "done" && fresh.some((l) => /^Injury/.test(l)) && (
                <p className="rpg-f tv-with-info">
                  Injuries can be healed with medical care when your careers are over, on the last
                  screen before play. Your employer may pay part; what you can't pay becomes medical
                  debt.
                  <TermInfo term={terms.medical_care ?? terms.medical_debt} />
                </p>
              )}
            </section>
          )}
          {view.held && (
            <p className="rpg-msg">
              Dice already seen for{" "}
              {ROLL_NAMES[view.held.action]?.toLowerCase() ?? view.held.action}:{" "}
              {view.held.faces.join(", ")}. That step reads them again.
            </p>
          )}

          {asking >= 0 && <AboutCard key={asking} ctx={ctx} index={asking} />}
          {/* Kept mounted while asking, so an event keeps its place among its steps. */}
          <div className="tv-col" style={asking >= 0 ? { display: "none" } : undefined}>
            <StepsHidden.Provider value={asking >= 0}>
              {view.pending.length > 0 ? (
                <PendingCard
                  // A new log line resets a choice's picks; an event keeps its place in its own steps.
                  key={`${view.pending[0]?.kind}:${view.pending[0]?.source}:${view.pending[0]?.kind === "event" ? "" : JSON.stringify(view.lifepath.log.at(-1))}`}
                  ctx={ctx}
                  item={view.pending[0] as TravellerPending}
                />
              ) : (
                <StepControls ctx={ctx} />
              )}
            </StepsHidden.Provider>
          </div>

          {view.roll && !rolling && (
            <section className="rpg-card rpg-pad tv-col">
              <p className="rpg-f">
                Dice are dealt for {ROLL_NAMES[view.roll.action]?.toLowerCase() ?? view.roll.action}
                .
              </p>
              <button type="button" className="rpg-btn pri" onClick={() => setRolling(true)}>
                Pick your dice
              </button>
              {view.roll.picked.length === 0 && (
                <button
                  type="button"
                  className="rpg-btn"
                  disabled={cancelling}
                  onClick={() => {
                    setCancelling(true);
                    void api
                      .travellerCancel(id)
                      .then(setView)
                      .catch((e: unknown) => setError(errorText(e)))
                      .finally(() => setCancelling(false));
                  }}
                >
                  Take them back
                </button>
              )}
            </section>
          )}

          <details className="tv-sofar">
            <summary>Your Traveller so far</summary>
            <TravellerSummary
              path={view.lifepath}
              terms={terms}
              chars={view.characteristics}
              skills={view.skills}
              items={view.item_terms}
            />
            <Log view={view} />
            {step === "term" && (
              <button
                type="button"
                className="rpg-link"
                disabled={ctx.busy}
                onClick={() => ctx.run("finish")}
              >
                Stop here and finish this Traveller
              </button>
            )}
          </details>

          {rolling && view.roll && (
            <DiceSheet
              key={`${view.roll.action}:${view.roll.dice}`}
              title={ROLL_NAMES[view.roll.action] ?? "Roll"}
              note={rollNote(view)}
              infoRule={CHECK_RULE}
              sides={view.roll.sides}
              picks={view.roll.dice}
              picked={view.roll.picked.length}
              onPick={async (section) => {
                try {
                  const v = await api.travellerPick(id, section);
                  latest.current = v;
                  return { face: v.face ?? 0, faces: v.faces ?? [], done: Boolean(v.done) };
                } catch (e) {
                  // The last die ran a step the rules refused: the roll is gone and its faces are
                  // held, so the sheet has nothing left to pick. Close it and show the refusal.
                  setRolling(false);
                  setError(errorText(e));
                  void load();
                  throw e;
                }
              }}
              onDone={() => {
                setRolling(false);
                if (latest.current) show(latest.current);
                void load();
              }}
              onClose={() => {
                setRolling(false);
                void load();
              }}
            />
          )}
        </main>
      </PickHeld.Provider>
    </PickInfo.Provider>
  );
}

/** The step each check describes, by the action that rolls it. */
const CHECK_ACTIONS: Record<string, string> = {
  graduation: "graduate",
  "early commission": "early_commission",
  commission: "commission",
  survival: "survival",
  advancement: "advancement",
};

function rollNote(view: TravellerView): string {
  const c = view.check;
  // A pending roll (ship shares, an event's table) is dealt during a step with a check of its
  // own: only the step's own roll reads that target.
  if (!c || CHECK_ACTIONS[c.roll] !== view.roll?.action)
    return "Tap a section on each board; each hides a fair die.";
  const dms = c.characteristics.map((x) => `${x.name} ${x.dm >= 0 ? "+" : ""}${x.dm}`).join(" or ");
  const extra = c.dms.map((d) => `, ${d.value > 0 ? "+" : ""}${d.value} ${d.label}`).join("");
  return `2D ${dms}${extra}: ${c.target}+ to succeed.`;
}

interface StepContext {
  view: TravellerView;
  terms: Record<string, TravellerTerm>;
  busy: boolean;
  run: Run;
  roll: (action: string, args?: Record<string, unknown>, engine?: boolean) => void;
  close: () => void;
  /** Take a view the screen fetched itself (a saved history), as a step's would be. */
  show: (v: TravellerView) => void;
}

/** The two ways to roll: pick your own dice (the default), or let the box roll. */
function RollButtons({
  ctx,
  action,
  args,
  label,
}: {
  ctx: StepContext;
  action: string;
  args?: Record<string, unknown>;
  label?: string;
}) {
  return (
    <div className="tv-roll">
      <button
        type="button"
        className="rpg-btn pri"
        disabled={ctx.busy}
        onClick={() => ctx.roll(action, args)}
      >
        {label ?? ROLL_NAMES[action] ?? "Roll"} · pick your dice
      </button>
      <button
        type="button"
        className="rpg-link"
        disabled={ctx.busy}
        onClick={() => ctx.roll(action, args, true)}
      >
        Roll for me
      </button>
    </div>
  );
}

function CheckCard({ ctx }: { ctx: StepContext }) {
  const c = ctx.view.check;
  if (!c) return null;
  const term = ctx.terms[c.roll] ?? ctx.terms[`${c.roll}s`];
  return (
    <div className="tv-check">
      <span className="tv-check-t">
        {c.roll[0]?.toUpperCase()}
        {c.roll.slice(1)}
        <TermInfo term={term} />: {c.characteristics.map((x) => x.name).join(" or ")} {c.target}+
      </span>
      {c.characteristics.length > 1 && (
        <span className="rpg-f">Either characteristic may be used; the better DM counts.</span>
      )}
      <dl className="tv-parts">
        {c.characteristics.map((x) => (
          <div key={x.name}>
            <dt>
              {x.name} {x.value}
            </dt>
            <dd>
              {x.dm >= 0 ? "+" : ""}
              {x.dm}
            </dd>
          </div>
        ))}
        {c.dms.map((d) => (
          <div key={d.label}>
            <dt>{d.label[0]?.toUpperCase() + d.label.slice(1)}</dt>
            <dd>
              {d.value > 0 ? "+" : ""}
              {d.value}
            </dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

function Commission({ ctx }: { ctx: StepContext }) {
  const { view, run, busy } = ctx;
  const early = view.step !== "commission";
  return (
    <section className="rpg-card rpg-pad tv-col">
      <CheckCard ctx={ctx} />
      <RollButtons ctx={ctx} action={early ? "early_commission" : "commission"} />
      <button
        type="button"
        className="rpg-btn"
        disabled={busy}
        onClick={() => run(early ? "skip_early_commission" : "skip_commission")}
      >
        Skip the commission
      </button>
    </section>
  );
}

/** An event granted this term's promotion, so nothing is rolled for it. Where a commission is
 *  open the event lets the player spend it there instead, and advancement is then rolled. */
function EventPromotion({ ctx, commission }: { ctx: StepContext; commission?: boolean }) {
  const { run, busy, roll } = ctx;
  return (
    <section className="rpg-card rpg-pad tv-col">
      <p className="rpg-f">
        {commission
          ? "An event this term gives an automatic promotion or commission, so neither is rolled. Take the commission now (then there's no advancement roll this term), or keep it as the promotion."
          : "An event this term gives an automatic promotion, so advancement isn't rolled."}
        <TermInfo term={ctx.terms[commission ? "commission" : "advancement"]} />
      </p>
      {commission ? (
        <>
          <button
            type="button"
            className="rpg-btn pri"
            disabled={busy}
            onClick={() => roll("commission")}
          >
            Take the commission
          </button>
          <button
            type="button"
            className="rpg-btn"
            disabled={busy}
            onClick={() => run("skip_commission")}
          >
            Keep it as the promotion
          </button>
        </>
      ) : (
        <button
          type="button"
          className="rpg-btn pri"
          disabled={busy}
          onClick={() => roll("advancement")}
        >
          Take the promotion
        </button>
      )}
    </section>
  );
}

function StepControls({ ctx }: { ctx: StepContext }) {
  const { view } = ctx;
  const o = view.options as Record<string, unknown>;
  switch (view.step) {
    case "characteristics":
      return (
        <section className="rpg-card rpg-pad tv-col">
          <RollButtons ctx={ctx} action="roll_characteristics" label="Roll 2D six times" />
        </section>
      );
    case "assign":
      return <Assign ctx={ctx} />;
    case "background":
      return <Background ctx={ctx} />;
    case "term":
      return <TermStart key={ctx.view.lifepath.terms} ctx={ctx} />;
    case "education skills":
      return <EducationSkills ctx={ctx} />;
    case "education event":
      return (
        <section className="rpg-card rpg-pad tv-col">
          <RollButtons ctx={ctx} action="education_event" />
        </section>
      );
    case "graduation":
      return (
        <section className="rpg-card rpg-pad tv-col">
          <CheckCard ctx={ctx} />
          <RollButtons ctx={ctx} action="graduate" />
        </section>
      );
    case "basic training":
      return <Training ctx={ctx} />;
    case "academy skills":
      return <AcademySkills ctx={ctx} />;
    case "commission":
      if (view.lifepath.term?.promoted) return <EventPromotion ctx={ctx} commission />;
      return <Commission ctx={ctx} />;
    case "early commission":
      return <Commission ctx={ctx} />;
    case "skill roll":
      return <SkillRoll ctx={ctx} tables={(o.tables as string[]) ?? []} />;
    case "survival":
      return (
        <section className="rpg-card rpg-pad tv-col">
          <CheckCard ctx={ctx} />
          <RollButtons ctx={ctx} action="survival" />
        </section>
      );
    case "mishap":
      return (
        <section className="rpg-card rpg-pad tv-col">
          <RollButtons ctx={ctx} action="mishap" />
        </section>
      );
    case "event":
      return (
        <section className="rpg-card rpg-pad tv-col">
          <RollButtons ctx={ctx} action="event" />
        </section>
      );
    case "advancement":
      if (view.lifepath.term?.promoted) return <EventPromotion ctx={ctx} />;
      return (
        <section className="rpg-card rpg-pad tv-col">
          <CheckCard ctx={ctx} />
          <RollButtons ctx={ctx} action="advancement" />
        </section>
      );
    case "ageing":
      return (
        <section className="rpg-card rpg-pad tv-col">
          <RollButtons ctx={ctx} action="age_roll" />
        </section>
      );
    case "term end":
      return <TermEnd ctx={ctx} />;
    case "muster out":
      return <Muster key={String((o as { rolls?: number }).rolls)} ctx={ctx} />;
    case "done":
      return <Finished ctx={ctx} />;
    default:
      return (
        <section className="rpg-card rpg-pad">
          <p className="rpg-f">This Traveller's life is over.</p>
        </section>
      );
  }
}

function Assign({ ctx }: { ctx: StepContext }) {
  const rolled = ctx.view.lifepath.rolled ?? [];
  const [placed, setPlaced] = useState<Record<string, number>>({});
  const [held, setHeld] = useState<number | null>(null);
  const used = new Set(Object.values(placed));
  const dmTerm = ctx.terms.characteristic_dm;
  return (
    <section className="rpg-card rpg-pad tv-col">
      <span className="rpg-f">Your six rolls: tap one, then the characteristic it goes on.</span>
      <div className="tv-chips">
        {rolled.map((total, i) => (
          <button
            // biome-ignore lint/suspicious/noArrayIndexKey: the six rolls in the order thrown
            key={i}
            type="button"
            className={`tv-chip${held === i ? " on" : ""}${used.has(i) ? " used" : ""}`}
            disabled={used.has(i)}
            onClick={() => setHeld(i)}
          >
            {total}
          </button>
        ))}
      </div>
      {CHARS.map((c) => {
        const at = placed[c];
        const value = at === undefined ? null : (rolled[at] ?? null);
        return (
          <div key={c} className="tv-pick">
            <button
              type="button"
              className="tv-row"
              onClick={() => {
                if (held !== null) {
                  setPlaced({
                    ...Object.fromEntries(Object.entries(placed).filter(([, v]) => v !== held)),
                    [c]: held,
                  });
                  setHeld(null);
                } else if (at !== undefined) {
                  const { [c]: _, ...rest } = placed;
                  setPlaced(rest);
                }
              }}
            >
              <span className="tv-grow">{c}</span>
              <span className="tv-val">{value ?? "—"}</span>
              <span className="tv-dm">{value === null ? "" : signed(characteristicDm(value))}</span>
            </button>
            <TermInfo term={ctx.view.characteristics?.[c]} />
          </div>
        );
      })}
      <span className="rpg-f tv-with-info">
        Each number gives a DM <TermInfo term={dmTerm} />
      </span>
      <button
        type="button"
        className="rpg-btn pri"
        disabled={ctx.busy || Object.keys(placed).length !== 6}
        onClick={() => ctx.run("assign", { order: placed })}
      >
        Keep these
      </button>
    </section>
  );
}

function signed(n: number): string {
  return n >= 0 ? `+${n}` : `${n}`;
}

function Background({ ctx }: { ctx: StepContext }) {
  const o = ctx.view.options as { count?: number; skills?: string[] };
  const count = o.count ?? 0;
  const [picks, setPicks] = useState<string[]>([]);
  return (
    <section className="rpg-card rpg-pad tv-col">
      <span className="rpg-f">
        Pick {count} {count === 1 ? "skill" : "skills"}, each at level 0.
      </span>
      <div className="tv-chips">
        {(o.skills ?? []).map((s) => {
          const on = picks.includes(s);
          return (
            <span key={s} className="tv-pick">
              <button
                type="button"
                className={`tv-chip wide${on ? " on" : ""}`}
                disabled={!on && picks.length >= count}
                onClick={() => setPicks(on ? picks.filter((p) => p !== s) : [...picks, s])}
              >
                {s}
              </button>
              <TermInfo term={skillTerm(ctx.view.skills, s)} />
            </span>
          );
        })}
      </div>
      <button
        type="button"
        className="rpg-btn pri"
        disabled={ctx.busy || picks.length !== count}
        onClick={() => ctx.run("background", { skills: picks })}
      >
        Take these
      </button>
    </section>
  );
}

interface CareerOption {
  id: string;
  name: string;
  assignments: { id: string; name: string }[];
  drafted_only: boolean;
}

/** A big tappable answer to the one question on screen: a title, a line on what it means, and
 *  a badge (odds, "automatic"). */
function Choice({
  title,
  sub,
  badge,
  info,
  on,
  disabled,
  onClick,
}: {
  title: string;
  sub?: string | undefined;
  badge?: ReactNode;
  info?: TravellerTerm | undefined;
  on?: boolean;
  disabled?: boolean;
  onClick: () => void;
}) {
  return (
    <div className={`tv-choice${on ? " on" : ""}`}>
      <button
        type="button"
        className="tv-choice-b"
        aria-pressed={on ?? undefined}
        disabled={disabled}
        onClick={onClick}
      >
        <span className="tv-choice-t">
          <span className="tv-opt-name">{title}</span>
          {badge}
        </span>
        {sub && <span className="tv-opt-sum">{sub}</span>}
      </button>
      {info && <TermInfo term={info} />}
    </div>
  );
}

/** A box built from what the guide says of a career, assignment or education, so every
 *  option on those screens opens its ⓘ like the rest. */
function guideTerm(
  id: string,
  name: string,
  summary: string | undefined,
  pages: string,
  rolls: (string | null | undefined)[],
): TravellerTerm | undefined {
  const parts = [summary, ...rolls].filter((x): x is string => !!x);
  if (parts.length === 0) return undefined;
  return { id, term: name, kind: "rule", summary: parts.join(" "), pages };
}

const oddsLine = (what: string, o: TravellerOdds | null | undefined) =>
  o ? `${what}: ${o.label}${o.chance == null ? "" : ` (${o.chance}% for you)`}.` : null;

/** The box for one thing an option names ("Gun Combat 1", "DEX +1", "Ally"): its skill,
 *  its characteristic, or the pack's glossary entry of that name. */
function partTerm(ctx: StepContext, part: string): TravellerTerm | undefined {
  const bare = part
    .replace(/^(?:Raise|Gain|Roll|Add an?|Add)\s+/i, "")
    .replace(/\s+\d+\+.*$/, "")
    .trim();
  const skill = skillTerm(ctx.view.skills, bare);
  if (skill) return skill;
  const char = bare.match(/^(?:[+-]\d+\s+)?(STR|DEX|END|INT|EDU|SOC)\b/);
  if (char?.[1]) return ctx.view.characteristics?.[char[1]];
  const key = bare
    .toLowerCase()
    .replace(/^\d+d?\s+/, "")
    .replace(/\s+\d+$/, "")
    .replace(/s$/, "");
  return (
    ctx.terms[key.replaceAll(" ", "_")] ??
    Object.values(ctx.terms).find(
      (t) => t.term.toLowerCase() === key || t.aka?.some((a) => a.toLowerCase() === key),
    )
  );
}

/** An option's box. One naming several things ("Vacc Suit 1, DEX +1", "Admin or Advocate")
 *  gets a box saying what each is, never just the first or the last. */
function optionTerm(ctx: StepContext, label: string): TravellerTerm | undefined {
  const parts = label.split(/,\s*|\s+or\s+/i).filter((x) => x.trim());
  const terms = parts.map((x) => partTerm(ctx, x)).filter((t): t is TravellerTerm => !!t);
  if (parts.length <= 1 || terms.length === 0) return terms[0];
  const seen = [...new Map(terms.map((t) => [t.id, t])).values()];
  if (seen.length === 1) return seen[0];
  return {
    id: `option_${label}`,
    term: label,
    kind: "rule",
    summary: seen.map((t) => `${t.term}: ${t.summary}`).join(" "),
    pages: "",
  };
}

/** A step's way back to the one before it. The platform back gesture and the RPG's top-bar
 * chevron take it too, so going back a step never drops the whole lifepath. */
function StepBack({ onBack }: { onBack: () => void }) {
  const hidden = useContext(StepsHidden);
  return (
    <>
      {!hidden && <BackLayer onBack={onBack} />}
      <button type="button" className="rpg-link tv-back" onClick={onBack}>
        ← Back
      </button>
    </>
  );
}

/** True while the steps are kept mounted but hidden (a new associate is being asked about):
 * a back then must not step back on a card the owner cannot see. */
const StepsHidden = createContext(false);

function BackLayer({ onBack }: { onBack: () => void }) {
  useBackLayer(onBack);
  return null;
}

/** The one question on screen, with a way back to the one before it. */
function Ask({
  title,
  why,
  info,
  onBack,
  children,
}: {
  title: string;
  why?: string | undefined;
  info?: TravellerTerm | undefined;
  onBack?: (() => void) | undefined;
  children: ReactNode;
}) {
  return (
    <section className="tv-col tv-ask">
      {onBack && <StepBack onBack={onBack} />}
      <span className="rpg-t tv-with-info">
        {title}
        {info && <TermInfo term={info} />}
      </span>
      {why && <span className="rpg-f">{why}</span>}
      {children}
    </section>
  );
}

type TermScreen =
  | { at: "start" }
  | { at: "careers" }
  | { at: "assignments"; career: string }
  | { at: "join"; career: string; assignment: string }
  | { at: "education" }
  | { at: "apply"; education: string };

/** A new term, one question at a time: career or study, which career, which assignment, then
 *  the single roll to join. Each screen has only what that question needs. */
// Terms whose note was already offered at the stay-or-leave step, so the next term's start
// doesn't ask again. Kept for the tab's life: a reload asks once more, which costs a tap.
const offeredNotes = new Set<string>();
const offeredKey = (id: number, term: number) => `${id}:${term}`;

/** A term that ended without the stay-or-leave step (education, a mishap, a forced move, a
 *  muster) offers its note before the next term begins, so every term gets one. */
function TermStart({ ctx }: { ctx: StepContext }) {
  const { view, run, busy } = ctx;
  const path = view.lifepath;
  const term = path.terms;
  const saved = path.notes?.[String(term)] ?? "";
  const [asked, setAsked] = useState(
    () => !path.between || term < 1 || saved !== "" || offeredNotes.has(offeredKey(view.id, term)),
  );
  const [note, setNote] = useState(saved);
  const [drafting, setDrafting] = useState(false);
  if (asked) return <NewTerm ctx={ctx} />;
  const goOn = async () => {
    if (note.trim() && !(await run("term_note", { term, text: note }))) return;
    offeredNotes.add(offeredKey(view.id, term));
    setAsked(true);
  };
  return (
    <Ask
      title={`Term ${term} is over`}
      why="Before the next term: a few words on what happened in this one, if you like."
    >
      <label className="tv-field">
        <span className="tv-with-info">
          Your notes on term {term} (optional) <TermInfo term={NOTE_GUIDE} />
        </span>
        <textarea
          aria-label={`Your notes on term ${term}`}
          rows={3}
          maxLength={1000}
          value={note}
          disabled={drafting}
          placeholder="What happened, who you met, what it meant to them."
          onChange={(e) => setNote(e.target.value)}
        />
      </label>
      <DraftButton
        draft={(idea) => api.travellerTermNoteDraft(view.id, term, idea)}
        text={note}
        onDraft={setNote}
        onBusy={setDrafting}
        disabled={busy}
      />
      <button
        type="button"
        className="rpg-btn pri"
        disabled={busy || drafting}
        onClick={() => void goOn()}
      >
        {note.trim() ? "Save and go on" : `Go on to term ${term + 1}`}
      </button>
    </Ask>
  );
}

function NewTerm({ ctx }: { ctx: StepContext }) {
  const { view, run, busy } = ctx;
  const o = view.options as {
    careers?: CareerOption[];
    education?: { id: string; name: string }[];
    forced?: { career: string; why: string; assignment?: string } | null;
  };
  const all = o.careers ?? [];
  const careers = all.filter((c) => !c.drafted_only);
  const path = view.lifepath;
  const current = path.current === null ? null : path.careers[path.current];
  const inCareer = current && !current.mustered ? current : null;
  const showEducation = (o.education ?? []).length > 0 && path.careers.length === 0;
  const first: TermScreen =
    inCareer || showEducation || path.careers.length > 0 ? { at: "start" } : { at: "careers" };
  const [screen, setScreen] = useState<TermScreen>(first);
  const [forcedAssignment, setForcedAssignment] = useState("");
  const forced = o.forced;
  const forcedCareer = forced ? all.find((c) => c.id === forced.career) : undefined;
  const guide = view.guide;
  const name = (id: string) => all.find((c) => c.id === id)?.name ?? id;

  if (forced && forcedCareer && (!inCareer || inCareer.career !== forced.career)) {
    const fixed = forced.assignment;
    if (!fixed && !forcedAssignment && forcedCareer.assignments.length > 1) {
      return (
        <Ask
          title={`This term is ${forcedCareer.name}`}
          why={`${forced.why[0]?.toUpperCase()}${forced.why.slice(1)} sends you there. Pick which part of it you serve in.`}
        >
          {forcedCareer.assignments.map((a) => (
            <Choice
              key={a.id}
              title={a.name}
              sub={
                guide?.careers
                  .find((x) => x.id === forcedCareer.id)
                  ?.assignments.find((x) => x.id === a.id)?.summary
              }
              info={(() => {
                const ga = guide?.careers
                  .find((x) => x.id === forcedCareer.id)
                  ?.assignments.find((x) => x.id === a.id);
                return guideTerm(`assignment_${a.id}`, a.name, ga?.summary, "", [
                  oddsLine("Survival", ga?.survival),
                  oddsLine("Advancement", ga?.advancement),
                ]);
              })()}
              onClick={() => setForcedAssignment(a.id)}
            />
          ))}
        </Ask>
      );
    }
    const pick = fixed ?? (forcedAssignment || forcedCareer.assignments[0]?.id || "");
    return (
      <Ask
        title={`This term is ${forcedCareer.name}`}
        why={`${forced.why[0]?.toUpperCase()}${forced.why.slice(1)} sends you there: no roll to join.`}
        onBack={forcedAssignment ? () => setForcedAssignment("") : undefined}
      >
        <button
          type="button"
          className="rpg-btn pri"
          disabled={busy}
          onClick={() => run("take_forced", { assignment: pick })}
        >
          Begin the term
        </button>
      </Ask>
    );
  }

  if (view.lifepath.term?.failed_qualification) return <AfterFailing ctx={ctx} careers={all} />;

  if (screen.at === "start") {
    if (inCareer) {
      return (
        <Ask
          title={`Term ${path.terms + 1} as ${name(inCareer.career)}`}
          why="You chose to stay: no roll to get back in."
        >
          <button
            type="button"
            className="rpg-btn pri"
            disabled={busy}
            onClick={() => run("continue_career")}
          >
            Begin the term
          </button>
        </Ask>
      );
    }
    if (path.careers.length > 0) {
      return (
        <Ask
          title="Your career is over. What next?"
          why={`Your Traveller is ${path.age}. Another career adds skills and benefits, but every term risks injury, and from term 4 age starts to cost you.`}
        >
          <Choice
            title="Start another career"
            sub="Apply to a new career: one roll to get in."
            info={ctx.terms.qualification}
            onClick={() => setScreen({ at: "careers" })}
          />
          <Choice
            title="Finish this Traveller"
            sub="Stop here and start adventuring with what you have."
            disabled={busy}
            onClick={() => run("finish")}
          />
        </Ask>
      );
    }
    return (
      <Ask
        title="How does your Traveller start?"
        why="Study first (university or an academy) and enter a career a few years later, better trained. Or go straight into a career now."
      >
        <Choice
          title="Go into a career"
          sub="Pick a career and roll to be accepted."
          info={ctx.terms.qualification}
          onClick={() => setScreen({ at: "careers" })}
        />
        <Choice
          title="Study first"
          sub="One try per term, in terms 1 to 3."
          info={ctx.terms.pre_career_education}
          onClick={() => setScreen({ at: "education" })}
        />
      </Ask>
    );
  }

  const back = (to: TermScreen) => () => setScreen(to);
  if ((screen.at === "education" || screen.at === "apply") && !showEducation) {
    // The one try at study this term is spent: this term is a career.
    setScreen({ at: "careers" });
    return null;
  }

  if (screen.at === "careers") {
    return (
      <Ask
        title="Which career?"
        why="The percentage is your chance of getting in. Fail, and this term you're drafted or drift instead."
        info={ctx.terms.qualification}
        onBack={first.at === "start" ? back({ at: "start" }) : undefined}
      >
        {careers.map((c) => {
          const g = guide?.careers.find((x) => x.id === c.id);
          return (
            <Choice
              key={c.id}
              title={c.name}
              sub={g?.summary}
              badge={<Odds label="" odds={g?.qualify} />}
              info={guideTerm(`career_${c.id}`, c.name, g?.summary, g?.pages ?? "", [
                oddsLine("Qualification", g?.qualify),
                ...(g?.qualify_dms ?? []),
              ])}
              onClick={() => setScreen({ at: "assignments", career: c.id })}
            />
          );
        })}
      </Ask>
    );
  }

  if (screen.at === "assignments") {
    const c = all.find((x) => x.id === screen.career);
    const g = guide?.careers.find((x) => x.id === screen.career);
    return (
      <Ask
        title={`Which part of ${c?.name ?? screen.career}?`}
        why="Each assignment has its own survival and promotion rolls, shown as your chance."
        info={ctx.terms.assignment}
        onBack={back({ at: "careers" })}
      >
        {(c?.assignments ?? []).map((a) => {
          const ga = g?.assignments.find((x) => x.id === a.id);
          return (
            <Choice
              key={a.id}
              title={a.name}
              sub={ga?.summary}
              info={guideTerm(`assignment_${a.id}`, a.name, ga?.summary, "", [
                oddsLine("Survival", ga?.survival),
                oddsLine("Advancement", ga?.advancement),
              ])}
              badge={
                <span className="tv-odds-row">
                  <Odds label="Survive" odds={ga?.survival} />
                  <Odds label="Promote" odds={ga?.advancement} />
                </span>
              }
              onClick={() => setScreen({ at: "join", career: screen.career, assignment: a.id })}
            />
          );
        })}
      </Ask>
    );
  }

  if (screen.at === "join") {
    const c = all.find((x) => x.id === screen.career);
    const g = guide?.careers.find((x) => x.id === screen.career);
    const a = c?.assignments.find((x) => x.id === screen.assignment);
    // The assignment's own odds: a university DM can name one assignment (p14).
    const odds = g?.assignments.find((x) => x.id === screen.assignment)?.qualify ?? g?.qualify;
    // Only an automatic entry skips the roll; a sure roll is still rolled.
    const free = !odds || odds.label === "automatic";
    return (
      <Ask
        title={`Apply to ${c?.name ?? screen.career}`}
        why={
          free
            ? `As ${a?.name ?? screen.assignment}. Anyone can join: no roll needed.`
            : `As ${a?.name ?? screen.assignment}. One application a term: roll ${odds.label} or better on two dice.`
        }
        info={ctx.terms.qualification}
        onBack={back({ at: "assignments", career: screen.career })}
      >
        <div className="tv-odds-row">
          <Odds label="Chance to get in" odds={odds} />
        </div>
        {(g?.qualify_dms ?? []).length > 0 && (
          <ul className="tv-bullets">
            {g?.qualify_dms.map((d) => (
              <li key={d}>{d}</li>
            ))}
          </ul>
        )}
        <RollButtons
          ctx={ctx}
          action="qualify"
          args={{ career: screen.career, assignment: screen.assignment }}
          label={free ? "Join" : "Roll to join"}
        />
      </Ask>
    );
  }

  if (screen.at === "education") {
    return (
      <Ask
        title="Where to study?"
        why="Getting in takes a roll; graduating takes another at the end of the term."
        info={ctx.terms.pre_career_education}
        onBack={back({ at: "start" })}
      >
        {(o.education ?? []).map((e) => {
          const g = guide?.education.find((x) => x.id === e.id);
          return (
            <Choice
              key={e.id}
              title={e.name}
              sub={g?.summary}
              badge={<Odds label="" odds={g?.entry} />}
              info={guideTerm(`education_${e.id}`, e.name, g?.summary, "", [
                oddsLine("Entry", g?.entry),
                oddsLine("Graduation", g?.graduation),
              ])}
              onClick={() => setScreen({ at: "apply", education: e.id })}
            />
          );
        })}
      </Ask>
    );
  }

  const e = (o.education ?? []).find((x) => x.id === screen.education);
  const g = guide?.education.find((x) => x.id === screen.education);
  return (
    <Ask
      title={`Apply to ${e?.name ?? screen.education}`}
      why={g?.summary}
      onBack={back({ at: "education" })}
    >
      <div className="tv-odds-row">
        <Odds label="Get in" odds={g?.entry} />
        <Odds label="Graduate" odds={g?.graduation} />
      </div>
      <RollButtons
        ctx={ctx}
        action="enter_education"
        args={{ education: screen.education }}
        label="Roll to get in"
      />
    </Ask>
  );
}

/** One qualification a term: after a failed roll the only ways on are the draft (once in a
 *  life) and Drifter. One question, two answers; Drifter then asks its assignment. */
function AfterFailing({ ctx, careers }: { ctx: StepContext; careers: CareerOption[] }) {
  const { view, run, busy } = ctx;
  const drifter = careers.find((c) => c.id === "drifter");
  const g = view.guide?.careers.find((x) => x.id === "drifter");
  const drafted = Boolean(view.lifepath.drafted);
  const [pick, setPick] = useState<"" | "draft" | "drifter">(drafted ? "drifter" : "");

  if (pick === "draft") {
    return (
      <Ask
        title="Roll the draft"
        why="One die picks the service that takes you. You're in automatically: no roll to join."
        info={ctx.terms.draft}
        onBack={() => setPick("")}
      >
        <RollButtons ctx={ctx} action="draft" label="Roll the draft" />
      </Ask>
    );
  }
  if (pick === "drifter" && drifter) {
    return (
      <Ask
        title="Drift how?"
        why="Drifters take odd jobs and live on the edge. Pick how you get by."
        info={ctx.terms.drifter_fallback}
        onBack={drafted ? undefined : () => setPick("")}
      >
        {drifter.assignments.map((a) => {
          const ga = g?.assignments.find((x) => x.id === a.id);
          return (
            <Choice
              key={a.id}
              title={a.name}
              sub={ga?.summary}
              info={guideTerm(`assignment_${a.id}`, a.name, ga?.summary, "", [
                oddsLine("Survival", ga?.survival),
                oddsLine("Advancement", ga?.advancement),
              ])}
              badge={
                <span className="tv-odds-row">
                  <Odds label="Survive" odds={ga?.survival} />
                  <Odds label="Promote" odds={ga?.advancement} />
                </span>
              }
              disabled={busy}
              onClick={() => run("qualify", { career: "drifter", assignment: a.id })}
            />
          );
        })}
      </Ask>
    );
  }
  return (
    <Ask
      title="You didn't get in. What now?"
      why="One application a term. This term goes to one of these; next term you can apply anywhere again."
    >
      <Choice
        title="Take the draft"
        sub="A random service takes you, no roll to join. Once in a life."
        badge={<span className="tv-odds">recommended</span>}
        info={ctx.terms.draft}
        onClick={() => setPick("draft")}
      />
      {drifter && (
        <Choice
          title="Become a Drifter"
          sub={g?.summary ?? "Anyone can drift: no roll to join."}
          badge={<span className="tv-odds hi">automatic</span>}
          info={ctx.terms.drifter_fallback}
          onClick={() => setPick("drifter")}
        />
      )}
    </Ask>
  );
}

/** A roll and this Traveller's chance at it, colored by how likely it is. */
function Odds({ label, odds }: { label: string; odds: TravellerOdds | null | undefined }) {
  if (!odds) return <span className="tv-odds hi">{label ? `${label}: ` : ""}automatic</span>;
  const tone =
    odds.chance === null ? "" : odds.chance >= 70 ? " hi" : odds.chance >= 40 ? " mid" : " lo";
  return (
    <span className={`tv-odds${tone}`}>
      {label && `${label} `}
      {odds.chance !== null ? <b>{odds.chance}%</b> : odds.label}
    </span>
  );
}

function EducationSkills({ ctx }: { ctx: StepContext }) {
  const o = ctx.view.options as { skills?: string[]; choices?: string[] };
  const skills = o.choices ?? (o.skills ?? []).map((s) => s.replace(/\s*\(any\)$/i, ""));
  const [zero, setZero] = useState("");
  const [one, setOne] = useState("");
  return (
    <Ask
      title="What do you study?"
      why="Pick two subjects from your course. One starts at level 1, the other at 0; graduating raises them to 2 and 1."
    >
      <Pick
        label="Main subject, level 1"
        value={one}
        options={skills.filter((s) => s !== zero)}
        onChange={setOne}
      />
      <Pick
        label="Second subject, level 0"
        value={zero}
        options={skills.filter((s) => s !== one)}
        onChange={setZero}
      />
      <button
        type="button"
        className="rpg-btn pri"
        disabled={ctx.busy || !zero || !one}
        onClick={() => ctx.run("education_skills", { level_0: zero, level_1: one })}
      >
        Study these
      </button>
    </Ask>
  );
}

function Training({ ctx }: { ctx: StepContext }) {
  const o = ctx.view.options as {
    table?: string[];
    choices?: { label: string; skill: boolean }[][];
    every_skill?: boolean;
  };
  if (o.every_skill) {
    return (
      <section className="rpg-card rpg-pad tv-col">
        <ul className="tv-bullets">
          {(o.table ?? []).map((t) => (
            <li key={t}>
              <span className="tv-with-info">
                {t} <TermInfo term={optionTerm(ctx, t)} />
              </span>
            </li>
          ))}
        </ul>
        <button
          type="button"
          className="rpg-btn pri"
          disabled={ctx.busy}
          onClick={() => ctx.run("basic_training")}
        >
          Train in all of these at 0
        </button>
      </section>
    );
  }
  return (
    <section className="rpg-card rpg-pad tv-col">
      <span className="rpg-f">Pick one to train in at 0.</span>
      {(o.table ?? []).map((t, i) =>
        (o.choices?.[i]?.length ?? 1) > 1 ? (
          (o.choices?.[i] ?? []).map((side, j) => (
            <Choice
              // biome-ignore lint/suspicious/noArrayIndexKey: a fixed table; the engine picks rows by position
              key={`${i}:${j}`}
              title={side.label}
              info={optionTerm(ctx, side.label)}
              disabled={ctx.busy || !side.skill}
              onClick={() => ctx.run("basic_training", { pick: i, option: j })}
            />
          ))
        ) : (
          <Choice
            // biome-ignore lint/suspicious/noArrayIndexKey: a fixed table; the engine picks rows by position
            key={i}
            title={t}
            info={optionTerm(ctx, t)}
            disabled={ctx.busy || o.choices?.[i]?.[0]?.skill === false}
            onClick={() => ctx.run("basic_training", { pick: i })}
          />
        ),
      )}
    </section>
  );
}

function AcademySkills({ ctx }: { ctx: StepContext }) {
  const table = (ctx.view.options as { table?: string[] }).table ?? [];
  const [picks, setPicks] = useState<Record<number, string>>({});
  const chosen = Object.keys(picks).map(Number);
  return (
    <section className="rpg-card rpg-pad tv-col">
      {table.map((t, i) => {
        const on = i in picks;
        return (
          <div
            // biome-ignore lint/suspicious/noArrayIndexKey: a fixed table; the engine picks rows by position
            key={i}
            className="tv-row"
          >
            <button
              type="button"
              className={`tv-chip wide${on ? " on" : ""}`}
              disabled={!on && chosen.length >= 3}
              onClick={() => {
                if (on) {
                  const { [i]: _, ...rest } = picks;
                  setPicks(rest);
                } else setPicks({ ...picks, [i]: "" });
              }}
            >
              {t}
            </button>
            <TermInfo term={optionTerm(ctx, t)} />
            {on && specsOf(ctx, t).length > 0 && !/\((?!any\))[^)]+\)/i.test(t) && (
              <Pick
                label="Specialty"
                value={picks[i] ?? ""}
                options={specsOf(ctx, t)}
                skill={t}
                onChange={(v) => setPicks({ ...picks, [i]: v })}
              />
            )}
          </div>
        );
      })}
      <button
        type="button"
        className="rpg-btn pri"
        disabled={
          ctx.busy ||
          chosen.length !== 3 ||
          chosen.some(
            (i) =>
              !picks[i] &&
              specsOf(ctx, table[i] ?? "").length > 0 &&
              !/\((?!any\))[^)]+\)/i.test(table[i] ?? ""),
          )
        }
        onClick={() =>
          ctx.run("academy_skills", {
            picks: chosen.map((i) => ({ index: i, speciality: picks[i] || null })),
          })
        }
      >
        Take these three
      </button>
    </section>
  );
}

// What each kind of skill table is for, in the app's own words; a career's assignment
// tables are named for the assignment.
const TABLE_KINDS: Record<string, string> = {
  personal_development: "Personal growth: mostly raises to your characteristics and broad skills.",
  service_skills: "The skills everyone in this career learns on the job.",
  advanced_education: "Specialist and academic skills; open only with enough Education.",
  officer: "Command skills; open only to a commissioned officer.",
};

function tableTerm(id: string, name: string, rows: string[]): TravellerTerm {
  const kind = TABLE_KINDS[id] ?? `The skills of the ${name} assignment.`;
  const list = rows.map((r, i) => `${i + 1}: ${r}`).join("; ");
  return {
    id: `table_${id}`,
    term: name,
    kind: "rule",
    summary: list ? `${kind} Roll 1D: ${list}.` : kind,
    pages: "",
  };
}

function SkillRoll({ ctx, tables }: { ctx: StepContext; tables: string[] }) {
  const rows = (ctx.view.options as { rows?: Record<string, string[]> }).rows ?? {};
  const [table, setTable] = useState("");
  const name = (t: string) => {
    const w = t.replaceAll("_", " ");
    return w[0]?.toUpperCase() + w.slice(1);
  };
  if (table) {
    return (
      <Ask
        title={`Roll on ${name(table)}`}
        why="One die picks which line you gain: a skill goes up a level, or a characteristic rises."
        onBack={() => setTable("")}
      >
        {(rows[table] ?? []).length > 0 && (
          <ol className="tv-done-list">
            {(rows[table] ?? []).map((r, i) => (
              // biome-ignore lint/suspicious/noArrayIndexKey: the table's rows by die face
              <li key={i}>
                <span className="tv-with-info">
                  {r} <TermInfo term={optionTerm(ctx, r)} />
                </span>
              </li>
            ))}
          </ol>
        )}
        <RollButtons ctx={ctx} action="skill_roll" args={{ table }} label="Roll 1D" />
      </Ask>
    );
  }
  return (
    <Ask
      title="Which skill table?"
      why="Each table is a list of six things you might learn. Pick the one whose list suits the Traveller you want."
    >
      {tables.map((t) => (
        <Choice
          key={t}
          title={name(t)}
          sub={(rows[t] ?? []).join(", ")}
          info={tableTerm(t, name(t), rows[t] ?? [])}
          onClick={() => setTable(t)}
        />
      ))}
    </Ask>
  );
}

function Muster({ ctx }: { ctx: StepContext }) {
  const o = ctx.view.options as { rolls?: number; cash_rolls_left?: number };
  const [column, setColumn] = useState("");
  const rolls = o.rolls ?? 0;
  const cash = o.cash_rolls_left ?? 0;
  if (column) {
    return (
      <Ask
        title={column === "cash" ? "Roll for cash" : "Roll for a benefit"}
        why={`${rolls} ${rolls === 1 ? "roll" : "rolls"} left.`}
        onBack={() => setColumn("")}
        info={ctx.terms.mustering_out}
      >
        <RollButtons ctx={ctx} action="muster_roll" args={{ column }} label="Roll 1D" />
      </Ask>
    );
  }
  return (
    <Ask
      title={`Mustering out: ${rolls} ${rolls === 1 ? "roll" : "rolls"} left`}
      why="Each roll is either money or a benefit. Pick one for this roll; you'll be asked again for the next."
      info={ctx.terms.mustering_out}
    >
      <Choice
        title="A benefit"
        sub="Gear, a better characteristic, ship shares or even a ship."
        info={ctx.terms.other_benefits}
        onClick={() => setColumn("benefits")}
      />
      {cash > 0 && (
        <Choice
          title="Cash"
          sub={`Credits to start with. At most three cash rolls in a whole life (${cash} left).`}
          info={ctx.terms.cash_benefits}
          onClick={() => setColumn("cash")}
        />
      )}
    </Ask>
  );
}

function Finished({ ctx }: { ctx: StepContext }) {
  const packages =
    (ctx.view.options as { packages?: Record<string, TravellerPackageEntry[]> }).packages ?? {};
  const [who, setWho] = useState("");
  const [skill, setSkill] = useState("");
  const [specs, setSpecs] = useState<Record<string, string>>({});
  // A group takes from one package: once a pick is made, only that package stays open.
  const taken = Object.entries(packages).find(([, es]) => es.some((e) => e.taken))?.[0];
  const [chosen, setChosen] = useState("");
  const using = taken ?? (chosen || undefined);
  return (
    <section className="tv-col tv-ask">
      <span className="rpg-t">{ctx.view.name} is made.</span>
      <span className="rpg-f">
        The life is written. Anything below is optional; tap Done to see the finished sheet.
      </span>
      {(ctx.view.unchosen_items ?? []).map((i) => {
        const name = ctx.view.lifepath.items[i] ?? "item";
        return (
          <div key={`${i}:${name}`} className="tv-col">
            <span className="rpg-label">Your {name} isn't chosen yet</span>
            <span className="rpg-f">
              A {name} benefit is a budget: pick the real thing from the rulebook.
            </span>
            <button
              type="button"
              className="rpg-btn"
              disabled={ctx.busy}
              onClick={() => ctx.run("reopen_item", { index: i })}
            >
              Choose what your {name} is
            </button>
          </div>
        );
      })}
      {ctx.view.lifepath.injuries.map((hurt, i) => (
        <div
          // biome-ignore lint/suspicious/noArrayIndexKey: the engine names an injury by position
          key={i}
          className="tv-col"
        >
          <span className="rpg-label tv-with-info">
            Medical care: {hurt.characteristic} −{hurt.points}{" "}
            <TermInfo term={ctx.terms.medical_care ?? ctx.terms.medical_debt} />
          </span>
          <span className="rpg-f">
            Restoring it costs Cr{(hurt.points * 5000).toLocaleString("en-US")} (Cr5,000 a point).
            {hurt.career
              ? ` The ${sourceTitle(String(hurt.career))} may pay part: roll 2D + your rank there.`
              : ""}{" "}
            What your cash can't cover becomes medical debt.
          </span>
          <RollButtons
            ctx={ctx}
            action="medical_care"
            args={{ injury: i }}
            label={`Get medical care for ${hurt.characteristic}`}
          />
        </div>
      ))}
      {ctx.view.lifepath.debt > 0 && (
        <button
          type="button"
          className="rpg-btn"
          disabled={ctx.busy}
          onClick={() => ctx.run("settle_debt")}
        >
          Pay debts from cash
        </button>
      )}
      <TrainingCard ctx={ctx} />
      <TermNotes ctx={ctx} />
      <PersonalityCard view={ctx.view} onSaved={ctx.show} busy={ctx.busy} />
      <HistoryCard view={ctx.view} onSaved={ctx.show} busy={ctx.busy} />
      <AppearanceCard view={ctx.view} onSaved={ctx.show} busy={ctx.busy} />
      <button type="button" className="rpg-btn pri" disabled={ctx.busy} onClick={ctx.close}>
        Done: see {ctx.view.name}
      </button>
      <details className="tv-adjust">
        <summary>
          <span className="tv-with-info">
            Playing with others? <TermInfo term={ctx.terms.connections_rule} />
          </span>
        </summary>
        <span className="rpg-f">
          If another player's Traveller shared part of this life, each of you gains a skill for it.
        </span>
        <Pick
          label="Skill you gain"
          value={skill}
          options={Object.values(ctx.view.skills ?? {})
            .map((t) => t.term)
            .sort()}
          onChange={setSkill}
        />
        <input
          placeholder="Their Traveller's name"
          value={who}
          onChange={(e) => setWho(e.target.value)}
        />
        <button
          type="button"
          className="rpg-btn"
          disabled={ctx.busy || !who.trim() || !skill}
          onClick={() => ctx.run("connection", { skill, with_traveller: who })}
        >
          Add the connection
        </button>
      </details>
      {Object.keys(packages).length > 0 && (
        <details className="tv-adjust">
          <summary>
            <span className="tv-with-info">
              Did your referee give the group a skill package?{" "}
              <TermInfo term={ctx.terms.skill_package} />
            </span>
          </summary>
          <span className="rpg-f">
            The group shares one package; each player takes skills from it in turn.
          </span>
          {using && !taken && (
            <button type="button" className="rpg-link tv-back" onClick={() => setChosen("")}>
              ← Other packages
            </button>
          )}
          {!using &&
            Object.keys(packages).map((pid) => (
              <Choice
                key={pid}
                title={pid.replaceAll("_", " ")}
                sub={(packages[pid] ?? []).map((e) => e.label).join(", ")}
                info={{
                  id: `package_${pid}`,
                  term: pid.replaceAll("_", " "),
                  kind: "rule",
                  summary: `A set of skills the referee picks for the group (${(packages[pid] ?? []).map((e) => e.label).join(", ")}). The Travellers share them out: each skill goes to one of you, at its listed level, and helps only if that is higher than what you have.`,
                  pages: "",
                }}
                onClick={() => setChosen(pid)}
              />
            ))}
          {Object.entries(packages)
            .filter(([pid]) => pid === using)
            .map(([pid, entries]) => (
              <div key={pid} className="tv-col">
                <span className="rpg-label tv-with-info">
                  Skill package: {pid.replaceAll("_", " ")}{" "}
                  <TermInfo term={ctx.terms.skill_package} />
                </span>
                {entries.map((e, i) => {
                  const at = `${pid}:${i}`;
                  const spec = specs[at] ?? "";
                  return (
                    <div key={at} className="tv-row">
                      {e.specialities !== null &&
                        !e.taken &&
                        (e.specialities.length > 0 ? (
                          <Pick
                            label={`Specialty of ${e.label}`}
                            value={spec}
                            options={e.specialities}
                            skill={e.label}
                            onChange={(v) => setSpecs((was) => ({ ...was, [at]: v }))}
                          />
                        ) : (
                          <Pick
                            label={`Specialty of ${e.label}`}
                            value={spec}
                            options={specsOf(ctx, e.label)}
                            skill={e.label}
                            onChange={(v) => setSpecs((was) => ({ ...was, [at]: v }))}
                          />
                        ))}
                      <button
                        type="button"
                        className={`tv-chip wide${e.taken ? " on" : ""}`}
                        disabled={ctx.busy || e.taken || (e.specialities !== null && !spec)}
                        onClick={() =>
                          ctx.run("package_skill", {
                            package: pid,
                            index: i,
                            ...(spec ? { speciality: spec } : {}),
                          })
                        }
                      >
                        {e.label}
                      </button>
                      <TermInfo term={optionTerm(ctx, e.label)} />
                    </div>
                  );
                })}
              </div>
            ))}
        </details>
      )}
    </section>
  );
}

/** Training between adventures: one skill at a time, in eight-week study periods, each closed
 *  by an EDU check; enough won periods raise the skill. Weeks are tapped, never typed. */
function TrainingCard({ ctx }: { ctx: StepContext }) {
  const t = ctx.view.training ?? null;
  const [skill, setSkill] = useState("");
  const [spec, setSpec] = useState("");
  const specs = skill ? specsOf(ctx, skill) : [];
  const term = ctx.terms.training ?? ctx.terms.study_period;
  const left = t ? t.period_weeks - t.weeks : 0;
  const steps = [1, 4, left].filter((n, i, all) => n > 0 && n <= left && all.indexOf(n) === i);
  return (
    <section className="tv-col" aria-label="Training">
      <span className="rpg-label tv-with-info">
        Training between adventures <TermInfo term={term} />
      </span>
      {t ? (
        <>
          <span className="rpg-f">
            Studying {t.skill} toward level {t.level}: {t.weeks} of {t.period_weeks} weeks into this
            study period, {t.periods} of {t.needed} period{t.needed === 1 ? "" : "s"} passed.
          </span>
          {t.due ? (
            <>
              <span className="rpg-f">
                The period is over. Roll {t.characteristic} {t.target}+ (DM {signed(t.dm)}): pass
                and it counts; fail and nothing was learned this period.
              </span>
              <RollButtons ctx={ctx} action="study_check" />
            </>
          ) : (
            <div className="tv-row">
              <span className="rpg-f">Weeks given wholly to study:</span>
              {steps.map((n) => (
                <button
                  key={n}
                  type="button"
                  className="tv-chip"
                  disabled={ctx.busy}
                  onClick={() => ctx.run("study", { weeks: n })}
                >
                  +{n} week{n === 1 ? "" : "s"}
                </button>
              ))}
            </div>
          )}
          <button
            type="button"
            className="rpg-link"
            disabled={ctx.busy}
            onClick={() => ctx.run("stop_training")}
          >
            Stop studying {t.skill}
          </button>
        </>
      ) : (
        <span className="rpg-f">
          Between adventures a Traveller can study one skill, eight weeks at a time. Each study
          period ends with an EDU check, and a new level takes as many passed periods as the level
          (one for level 0).
        </span>
      )}
      <details className="tv-adjust">
        <summary>{t ? "Study something else" : "Choose a skill to study"}</summary>
        {t && (
          <span className="rpg-f">Starting another skill drops this one's weeks and periods.</span>
        )}
        <Pick
          label="Skill to study"
          value={skill}
          options={Object.values(ctx.view.skills ?? {})
            .map((x) => x.term)
            .sort()}
          onChange={(v) => {
            setSkill(v);
            setSpec("");
          }}
        />
        {specs.length > 0 && (
          <Pick
            label={`Specialty of ${skill} (needed past level 0)`}
            value={spec}
            options={specs}
            skill={skill}
            onChange={setSpec}
          />
        )}
        <button
          type="button"
          className="rpg-btn"
          disabled={ctx.busy || !skill}
          onClick={() => ctx.run("train", { skill, ...(spec ? { speciality: spec } : {}) })}
        >
          Start studying{skill ? ` ${skill}${spec ? ` (${spec})` : ""}` : ""}
        </button>
      </details>
    </section>
  );
}

function PendingCard({ ctx, item }: { ctx: StepContext; item: TravellerPending }) {
  const { run, busy } = ctx;
  // One specialty per option: a value picked for one skill never rides along on another.
  const [specs, setSpecs] = useState<Record<number, string>>({});
  switch (item.kind) {
    case "choice":
      return (
        <section className="tv-col tv-ask" aria-label="Choose">
          <span className="rpg-t">{sourceTitle(item.source)}</span>
          <span className="rpg-f">
            {`You gain: ${item.entry}. `}
            {(item.options ?? []).some((o) => o.specialities !== null) &&
              "Some skills come in specialties (Pilot: small craft, spacecraft...). Pick which one you trained in, then tap the skill."}
          </span>
          {(item.options ?? []).map((opt, i) => {
            const spec = specs[i] ?? "";
            const setSpec = (v: string) => setSpecs((was) => ({ ...was, [i]: v }));
            return (
              <div key={`${i}:${opt.label}`} className="tv-col">
                {opt.specialities !== null &&
                  (opt.specialities.length > 0 ? (
                    <Pick
                      label={`Which ${opt.label} specialty`}
                      value={spec}
                      options={opt.specialities}
                      skill={specSkill(ctx, opt.label, opt.specialities)}
                      onChange={setSpec}
                    />
                  ) : (
                    <Pick
                      label={`Specialty of ${opt.label}`}
                      value={spec}
                      options={specsOf(ctx, opt.label)}
                      skill={specSkill(ctx, opt.label, opt.specialities)}
                      onChange={setSpec}
                    />
                  ))}
                <Choice
                  title={opt.label}
                  info={optionTerm(ctx, opt.label)}
                  disabled={busy || (opt.specialities !== null && !spec)}
                  onClick={() => run("choose", { option: i, speciality: spec || null })}
                />
              </div>
            );
          })}
        </section>
      );
    case "event":
      return <EventCard ctx={ctx} item={item} />;
    case "item":
      return <ItemCard key={item.source + (item.benefit ?? "")} ctx={ctx} item={item} />;
    case "text":
      return (
        <section className="rpg-card rpg-pad tv-col">
          <span className="rpg-label">{item.source}</span>
          <p>{item.text}</p>
          <button
            type="button"
            className="rpg-btn pri"
            disabled={busy}
            onClick={() => run("acknowledge")}
          >
            Done
          </button>
        </section>
      );
    case "shares":
      return (
        <section className="rpg-card rpg-pad tv-col">
          <span className="rpg-label">{item.source}</span>
          <RollButtons ctx={ctx} action="roll_shares" label={`Roll ${item.dice} ship shares`} />
        </section>
      );
    case "parole":
      return (
        <section className="rpg-card rpg-pad tv-col">
          <span className="rpg-label tv-with-info">
            Parole threshold <TermInfo term={ctx.terms.parole_threshold} />
          </span>
          <RollButtons ctx={ctx} action="roll_parole" />
        </section>
      );
    case "ageing":
      return <AgeingCard ctx={ctx} item={item} />;
    case "crisis":
      return (
        <section className="rpg-card rpg-pad tv-col">
          <span className="rpg-label tv-with-info">
            Aging crisis <TermInfo term={ctx.terms.ageing_crisis} />
          </span>
          <RollButtons
            ctx={ctx}
            action="ageing_crisis"
            args={{ pay: true }}
            label="Pay for care (1D × Cr10,000)"
          />
          <button
            type="button"
            className="rpg-btn danger"
            disabled={busy}
            onClick={() => run("ageing_crisis", { pay: false })}
          >
            Refuse care
          </button>
        </section>
      );
    default:
      return null;
  }
}

const ABOUT: Record<string, string> = {
  contact: "someone with useful skills or a useful position who has had friendly dealings with you",
  ally: "a friend who will go out of their way to help you",
  rival: "someone who opposes you and gets in your way, usually within the law",
  enemy: "someone who wants you dead, jailed or ruined",
};

const NOTE_GUIDE: TravellerTerm = {
  id: "term_note",
  term: "Your notes on a term",
  kind: "rule",
  summary: [
    "Optional, and only for you and the story: the rules never read it.",
    "Write what this term was like for your Traveller: where they served, who they met,",
    "what went wrong, what they still think about. A few sentences is plenty.",
    "At the end, these notes and the record of each term are written up into your",
    "character's history, which you can edit or keep.",
  ].join(" "),
  pages: "",
};

/** The end of a term: the player's own words on it, then stay or leave. The note is saved
 *  before either choice, so typing it and tapping on never loses it. */
function TermEnd({ ctx }: { ctx: StepContext }) {
  const { view, run, busy } = ctx;
  const term = view.lifepath.terms;
  const saved = view.lifepath.notes?.[String(term)] ?? "";
  const [note, setNote] = useState(saved);
  const [drafting, setDrafting] = useState(false);
  const held = busy || drafting;
  const t = view.lifepath.term;
  const rec = view.lifepath.current === null ? null : view.lifepath.careers[view.lifepath.current];
  const served = rec?.terms ?? 0;
  const go = async (action: string) => {
    if (note.trim() !== saved && !(await run("term_note", { term, text: note }))) return;
    offeredNotes.add(offeredKey(view.id, term));
    await run(action);
  };
  return (
    <Ask
      title={`Term ${term} is over. Stay or leave?`}
      why={
        t.must_leave
          ? "The rules force you out this time."
          : t.must_stay
            ? "The rules keep you in for another term."
            : "Staying keeps your rank and skips the roll to join. Leaving cashes in your service: one Benefit roll per term served, more for high rank."
      }
      info={ctx.terms.mustering_out}
    >
      <label className="tv-field">
        <span className="tv-with-info">
          Your notes on term {term} (optional) <TermInfo term={NOTE_GUIDE} />
        </span>
        <textarea
          aria-label={`Your notes on term ${term}`}
          rows={3}
          maxLength={1000}
          value={note}
          disabled={drafting}
          placeholder="What happened, who you met, what it meant to them."
          onChange={(e) => setNote(e.target.value)}
        />
      </label>
      <DraftButton
        draft={(idea) => api.travellerTermNoteDraft(view.id, term, idea)}
        text={note}
        onDraft={setNote}
        onBusy={setDrafting}
        disabled={busy}
      />
      {!t.must_leave && (
        <Choice
          title="Stay for another term"
          sub="Four more years: survive, an event, a promotion roll."
          disabled={held}
          onClick={() => void go("stay")}
        />
      )}
      {!t.must_stay && (
        <Choice
          title="Leave and muster out"
          sub={`Collect your benefits (${served} ${served === 1 ? "term" : "terms"} served). You can start another career or finish after.`}
          disabled={held}
          onClick={() => void go("leave")}
        />
      )}
    </Ask>
  );
}

/** Every term's note, on the finished sheet: education, a mishap or a forced move ends a term
 *  without the stay-or-leave step, and those are often the terms most worth a line. */
function TermNotes({ ctx }: { ctx: StepContext }) {
  const count = ctx.view.lifepath.terms;
  if (count < 1) return null;
  return (
    <details className="tv-adjust">
      <summary>
        <span className="tv-with-info">
          Your notes on each term <TermInfo term={NOTE_GUIDE} />
        </span>
      </summary>
      {Array.from({ length: count }, (_, i) => i + 1).map((term) => (
        <TermNoteField key={term} ctx={ctx} term={term} />
      ))}
    </details>
  );
}

function TermNoteField({ ctx, term }: { ctx: StepContext; term: number }) {
  const saved = ctx.view.lifepath.notes?.[String(term)] ?? "";
  const [note, setNote] = useState(saved);
  const [drafting, setDrafting] = useState(false);
  return (
    <label className="tv-field">
      <span>Term {term}</span>
      <textarea
        aria-label={`Your notes on term ${term}`}
        rows={2}
        maxLength={1000}
        value={note}
        disabled={drafting}
        onChange={(e) => setNote(e.target.value)}
      />
      <DraftButton
        draft={(idea) => api.travellerTermNoteDraft(ctx.view.id, term, idea)}
        text={note}
        onDraft={setNote}
        disabled={ctx.busy}
        onBusy={setDrafting}
        what={`the note on term ${term}`}
      />
      {note.trim() !== saved && (
        <button
          type="button"
          className="rpg-btn"
          disabled={ctx.busy || drafting}
          onClick={() => ctx.run("term_note", { term, text: note })}
        >
          Save the note on term {term}
        </button>
      )}
    </label>
  );
}

/** A new associate, in the player's own words: who they are and how you know them, in a
 *  sentence or two. The referee plays them from this line. */
function AboutCard({ ctx, index }: { ctx: StepContext; index: number }) {
  const { run, busy, view, terms } = ctx;
  const who = view.lifepath.associates[index];
  const [text, setText] = useState("");
  const [writing, setWriting] = useState(false);
  if (!who) return null;
  const kind = title(who.kind);
  const guide: TravellerTerm = {
    id: `about_${who.kind}`,
    term: `Describing your ${kind}`,
    kind: "rule",
    summary: [
      "Write one or two short sentences: who they are, and how you know them.",
      `A ${kind} is ${ABOUT[who.kind] ?? "someone from your past"}.`,
      'Give them a name and one detail the referee can use, e.g. "Sela Okafor, the',
      'quartermaster I covered for; she still owes me."',
    ].join(" "),
    pages: "",
  };
  return (
    <Ask title={`Who is your new ${kind}?`} info={terms[who.kind]}>
      <span className="rpg-f tv-with-info">
        From: {sourceTitle(who.note)}. A sentence or two about them.
        <TermInfo term={guide} />
      </span>
      <label className="tv-field">
        <span>About your {kind}</span>
        <textarea
          rows={3}
          maxLength={400}
          value={text}
          placeholder="Name, who they are, how you know them."
          disabled={writing}
          onChange={(e) => setText(e.target.value)}
        />
      </label>
      <DraftButton
        draft={(idea) => api.travellerAssociateDraft(view.id, index, idea)}
        text={text}
        onDraft={setText}
        what={`your ${kind}`}
        onBusy={setWriting}
        disabled={busy}
      />
      <button
        type="button"
        className="rpg-btn pri"
        disabled={busy || writing || !text.trim()}
        onClick={() => run("describe_associate", { index, about: text })}
      >
        Save
      </button>
      <button
        type="button"
        className="rpg-link"
        disabled={busy || writing}
        onClick={() => run("describe_associate", { index, about: null })}
      >
        Skip: I'll leave it to the referee
      </button>
    </Ask>
  );
}

const credits = (n: number) => `Cr${n.toLocaleString("en-US")}`;

function gearStats(g: TravellerGear): string {
  const s = g.stats;
  const bits = [
    s.damage != null ? `Damage ${String(s.damage)}` : null,
    s.protection != null ? `Protection ${String(s.protection)}` : null,
    s.range != null && s.range !== "melee" ? `Range ${String(s.range)}` : null,
    Array.isArray(s.traits) && s.traits.length > 0 ? s.traits.join(", ") : null,
  ].filter(Boolean);
  return [bits.join(" · "), g.summary].filter(Boolean).join(". ");
}

/** A benefit the book gives as a budget ("Weapon": up to Cr1000 at TL12): one question at a
 *  time, first the kind of thing, then the thing itself, then a confirm. A repeat may be a
 *  level in a related skill instead. */
function ItemCard({ ctx, item }: { ctx: StepContext; item: TravellerPending }) {
  const { run, busy } = ctx;
  const benefit = item.benefit ?? "item";
  const gear = item.gear ?? [];
  const skills = item.repeat_skills ?? [];
  const [mode, setMode] = useState<"item" | "skill" | null>(skills.length ? null : "item");
  const kinds = [...new Set(gear.map((g) => g.category ?? g.section))];
  const [kind, setKind] = useState<string | null>(kinds.length === 1 ? (kinds[0] ?? null) : null);
  const [chosen, setChosen] = useState<TravellerGear | null>(null);
  const [skill, setSkill] = useState("");
  const [spec, setSpec] = useState("");
  const limits =
    item.budget != null
      ? `anything up to ${credits(item.budget)}${item.tl != null ? `, TL${item.tl} or lower` : ""}`
      : "the thing itself";
  const why = `Your ${benefit} benefit is ${limits}. Choose what it actually is.`;
  if (mode === null) {
    return (
      <Ask title={`Choose your ${benefit}`} info={ctx.terms.other_benefits} why={why}>
        <span className="rpg-f">
          You already took a {benefit}, so the rules let you take a skill level instead.
        </span>
        <Choice
          title={`Another ${benefit}`}
          info={ctx.terms.other_benefits}
          onClick={() => setMode("item")}
        />
        <Choice
          title="A skill level instead"
          sub={skills.map((s) => s.skill).join(" or ")}
          info={optionTerm(ctx, skills.map((x) => x.skill).join(" or "))}
          onClick={() => setMode("skill")}
        />
      </Ask>
    );
  }
  const back = skills.length ? () => setMode(null) : undefined;
  if (mode === "skill") {
    const pickedSkill =
      skills.find((s) => s.skill === skill) ?? (skills.length === 1 ? skills[0] : undefined);
    return (
      <Ask title="Which skill goes up one level?" onBack={back}>
        {skills.length > 1 && (
          <Pick
            label="Skill"
            value={skill}
            options={skills.map((s) => s.skill)}
            onChange={(v) => {
              setSkill(v);
              setSpec("");
            }}
          />
        )}
        {pickedSkill?.specialities && (
          <Pick
            label="Specialty"
            value={spec}
            options={pickedSkill.specialities}
            skill={pickedSkill.skill}
            onChange={setSpec}
          />
        )}
        <button
          type="button"
          className="rpg-btn pri"
          disabled={busy || !pickedSkill || (pickedSkill.specialities !== null && !spec)}
          onClick={() =>
            run("pick_item", { skill: pickedSkill?.skill, ...(spec ? { speciality: spec } : {}) })
          }
        >
          Raise {pickedSkill?.skill ?? "the skill"}
          {spec ? ` (${spec})` : ""}
        </button>
      </Ask>
    );
  }
  if (gear.length === 0) {
    return (
      <Ask title={`Choose your ${benefit}`} why={why} onBack={back}>
        <span className="rpg-f">
          The rules pack lists nothing that fits this budget, so your referee decides what it is.
        </span>
        <button
          type="button"
          className="rpg-btn pri"
          disabled={busy}
          onClick={() => run("pick_item", {})}
        >
          Keep it as "{benefit}" for now
        </button>
      </Ask>
    );
  }
  if (chosen) {
    return (
      <Ask title={`Take the ${chosen.name}?`} onBack={() => setChosen(null)}>
        <span className="rpg-f">
          {credits(chosen.cost)} · TL{chosen.tl}
        </span>
        <span>{gearStats(chosen)}</span>
        <button
          type="button"
          className="rpg-btn pri"
          disabled={busy}
          onClick={() => run("pick_item", { gear: chosen.id })}
        >
          Take the {chosen.name}
        </button>
      </Ask>
    );
  }
  if (kind === null) {
    return (
      <Ask title={`Choose your ${benefit}`} info={ctx.terms.other_benefits} why={why} onBack={back}>
        <span className="rpg-f">First, what kind?</span>
        {kinds.map((k) => (
          <Choice
            key={k}
            title={title(k.replaceAll("_", " "))}
            sub={`${gear.filter((g) => (g.category ?? g.section) === k).length} to choose from`}
            info={ctx.terms.other_benefits}
            onClick={() => setKind(k)}
          />
        ))}
      </Ask>
    );
  }
  return (
    <Ask
      title={`Which ${title(kind.replaceAll("_", " ")).toLowerCase()}?`}
      why={kinds.length === 1 ? why : undefined}
      onBack={kinds.length > 1 ? () => setKind(null) : back}
    >
      {gear
        .filter((g) => (g.category ?? g.section) === kind)
        .map((g) => (
          <Choice
            key={g.id}
            title={g.name}
            badge={
              <span className="tv-odds">
                <b>{credits(g.cost)}</b> TL{g.tl}
              </span>
            }
            sub={gearStats(g)}
            info={{
              id: `gear_${g.id}`,
              term: g.name,
              kind: "item",
              summary: [g.summary, `${credits(g.cost)}, TL${g.tl}.`, gearStats(g)]
                .filter(Boolean)
                .join(" "),
              pages: "",
            }}
            onClick={() => setChosen(g)}
          />
        ))}
    </Ask>
  );
}

/** Which skill of an option ("Vacc Suit 1, Pilot 1") its specialty list belongs to. */
function specSkill(ctx: StepContext, label: string, specs: string[] | null): string {
  const parts = label.split(/,\s*/);
  const all = specs ?? [];
  const owner = parts.find((p) => {
    const term = skillTerm(ctx.view.skills, p);
    const theirs = (term?.specialities ?? []).map(fold);
    return all.length > 0 ? all.some((x) => theirs.includes(fold(x))) : theirs.length > 0;
  });
  return owner ?? label;
}

/** A skill's specialties from the rules pack, to pick from instead of typing. */
function specsOf(ctx: StepContext, skill: string): string[] {
  return skillTerm(ctx.view.skills, skill)?.specialities ?? [];
}

/** A pick from a list: the one form control the creation screens use, so nothing is typed. */
/** What a card's ⓘ says: a characteristic, a skill, or (given its skill) a specialty. */
type InfoOf = (value: string, skill?: string) => TravellerTerm | undefined;
const PickInfo = createContext<InfoOf>(() => undefined);
/** What the Traveller already has of a skill (or a specialty, given its skill). */
type HeldOf = (value: string, skill?: string) => string | null;
const PickHeld = createContext<HeldOf>(() => null);

const fold = (n: string) => n.toLowerCase().replace(/[-_]/g, " ").replace(/\s+/g, " ").trim();

/** "You have 1", "You have power 1, j drive 2", or null for a skill not held. */
function heldFor(view: TravellerView): HeldOf {
  const { base, specialities } = view.lifepath.skills;
  return (value, skill) => {
    if (skill) {
      const key = fold(skill.replace(/\s+\d+$/, "").split(" (")[0] ?? "");
      const lvl = specialities[key]?.[fold(value)];
      return lvl === undefined ? null : `You have ${lvl}`;
    }
    const name = value.replace(/\s+\d+$/, "");
    const [b, spec] = name.split(" (");
    const key = fold(b ?? "");
    const specs = specialities[key] ?? {};
    if (spec) {
      const lvl = specs[fold(spec.replace(/\)$/, ""))];
      return lvl === undefined ? null : `You have ${lvl}`;
    }
    const held = Object.entries(specs);
    if (held.length > 0) return `You have ${held.map(([k, v]) => `${k} ${v}`).join(", ")}`;
    return base[key] === undefined ? null : `You have ${base[key]}`;
  };
}

function infoFor(view: TravellerView): InfoOf {
  return (value, skill) => {
    const char = view.characteristics?.[value.toUpperCase()];
    if (char) return char;
    if (skill) {
      const base = skillTerm(view.skills, skill);
      const info = base?.speciality_info ?? {};
      const key = Object.keys(info).find((k) => fold(k) === fold(value));
      if (base && key) {
        return {
          id: `${base.id}_${key.toLowerCase().replace(/\W+/g, "_")}`,
          term: `${base.term} (${key})`,
          kind: "speciality",
          summary: `${info[key]} ${base.term}: ${base.summary}`,
          pages: base.pages,
        };
      }
      return base;
    }
    return skillTerm(view.skills, value);
  };
}

/** A choice from a short list, as cards to tap, each with its ⓘ: never a dropdown, which can
 *  hide what an option is for. `skill` says the options are that skill's specialties. */
function Pick({
  label,
  value,
  options,
  onChange,
  skill,
}: {
  label: string;
  value: string;
  options: readonly (string | readonly [string, string])[];
  onChange: (v: string) => void;
  skill?: string | undefined;
}) {
  const info = useContext(PickInfo);
  const held = useContext(PickHeld);
  return (
    <fieldset className="tv-col tv-pick" aria-label={label}>
      <span className="rpg-f">{label}</span>
      {options.map((o) => {
        const [v, l] = typeof o === "string" ? [o, o] : o;
        const on = v === value;
        const term = info(v, skill);
        return (
          <div key={v} className={`tv-choice${on ? " on" : ""}`}>
            <button
              type="button"
              aria-pressed={on}
              className="tv-choice-b"
              onClick={() => onChange(v)}
            >
              <span className="tv-choice-t">
                <span className="tv-opt-name">{l.charAt(0).toUpperCase() + l.slice(1)}</span>
                {on && <span className="tv-pick-on">✓</span>}
              </span>
              {held(v, skill) && <span className="tv-opt-sum">{held(v, skill)}</span>}
            </button>
            {term && <TermInfo term={term} />}
          </div>
        );
      })}
    </fieldset>
  );
}

/** A change as the event's steps keep it, without the specialty the player picked, so a
 *  tapped action matches the hint that offered it. */
function changeKey(kind: unknown, args: unknown): string {
  const { speciality: _, ...rest } = (args ?? {}) as Record<string, unknown>;
  return JSON.stringify([kind, rest]);
}

type StepDone = TravellerEventStep | undefined;

/** The changes a step of this event has applied: kept on the event by the engine, so an
 *  identical event in an earlier term never reads as done. */
function appliedKeys(step: StepDone): Set<string> {
  return new Set((step?.applied ?? []).map((x) => changeKey(x.kind, x.args)));
}

function title(kind: string): string {
  return kind.charAt(0).toUpperCase() + kind.slice(1);
}

function article(kind: string): string {
  return `${/^[aeiou]/i.test(kind) ? "an" : "a"} ${title(kind)}`;
}

/** This step's own check, in words: "11 against 8+: success". */
function stepCheck(step: StepDone): string | null {
  if (!step?.check) return null;
  const ok = step.check === "success" ? "success" : "failure";
  if (step.total === undefined) return `Your roll was a ${ok}.`;
  return `You rolled ${step.total} against ${step.target}+: ${ok}.`;
}

/** One action the event's words ask for. A skill with an open specialty asks which first. */
function HintButton({
  ctx,
  item,
  action,
  done,
  step,
  record,
  onApplied,
  locked = false,
}: {
  ctx: StepContext;
  item: TravellerPending;
  action: TravellerHintAction;
  done: Set<string>;
  /** The event step this action answers: the engine keeps what each step did. */
  step: number;
  record: StepDone;
  onApplied?: (() => void) | undefined;
  /** Another answer to this step's "or" was taken: this one is closed. */
  locked?: boolean;
}) {
  const [spec, setSpec] = useState("");
  const [skill, setSkill] = useState("");
  const [open, setOpen] = useState(false);
  const info = useContext(PickInfo);
  const held = useContext(PickHeld);
  const { busy, run } = ctx;
  // A pick (an injury, one of your skills, any skill) is made once per step.
  const picked = (record?.applied ?? []).find((x) => x.kind === "skill");
  if (action.pick === "injury_dice" && record?.injury) {
    return (
      <span className="rpg-msg">
        ✓ Lost {record.injury.lost} {record.injury.characteristic}.
      </span>
    );
  }
  if ((action.pick === "own_skill" || action.pick === "any_skill") && picked) {
    const a = picked.args as Record<string, unknown>;
    return (
      <span className="rpg-msg">
        ✓ {String(a.skill)}
        {a.speciality ? ` (${String(a.speciality)})` : ""} raised.
      </span>
    );
  }
  if (action.pick === "injury_dice") {
    return (
      <div className="tv-col">
        <Pick
          label="Which characteristic"
          value={skill}
          options={["STR", "DEX", "END"]}
          onChange={setSkill}
        />
        {skill && (
          <RollButtons
            ctx={ctx}
            action="injury_roll"
            args={{ characteristic: skill, step }}
            label={`Roll 1D: lose that much ${skill}`}
          />
        )}
      </div>
    );
  }
  if (action.pick === "own_skill") {
    const own = item.own_skills ?? [];
    const chosen = own.find((o) => o.skill === skill);
    return (
      <div className="tv-col">
        <Pick
          label="Which of your skills"
          value={skill}
          options={own.map((o) => [o.skill, o.label] as const)}
          onChange={(v) => {
            setSkill(v);
            setSpec("");
          }}
        />
        {chosen?.specialities && (
          <Pick
            label="Which specialty"
            value={spec}
            options={chosen.specialities}
            skill={chosen.skill}
            onChange={setSpec}
          />
        )}
        <button
          type="button"
          className="rpg-btn"
          disabled={busy || !chosen || (chosen.specialities !== null && !spec)}
          onClick={() =>
            run("adjust", {
              kind: "skill",
              step,
              args: { skill, ...(spec ? { speciality: spec } : {}) },
            })
          }
        >
          {chosen ? `Raise ${chosen.label}` : action.label}
        </button>
      </div>
    );
  }
  if (action.pick === "any_skill") {
    const every = item.any_skills ?? [];
    const chosen = every.find((o) => o.skill === skill);
    return (
      <div className="tv-col">
        <Pick
          label="Any skill"
          value={skill}
          options={every.map((o) => o.skill)}
          onChange={(v) => {
            setSkill(v);
            setSpec("");
          }}
        />
        {chosen?.specialities && (
          <Pick
            label="Which specialty"
            value={spec}
            options={chosen.specialities}
            skill={chosen.skill}
            onChange={setSpec}
          />
        )}
        <button
          type="button"
          className="rpg-btn"
          disabled={busy || !chosen || (chosen.specialities !== null && !spec)}
          onClick={() =>
            run("adjust", {
              kind: "skill",
              step,
              args: {
                skill,
                ...(spec ? { speciality: spec } : {}),
                ...(action.level != null ? { level: action.level } : {}),
              },
            })
          }
        >
          {action.label}
          {chosen ? `: ${skill}${spec ? ` (${spec})` : ""}` : ""}
        </button>
      </div>
    );
  }
  if (action.pick === "convert") {
    const turned = (record?.applied ?? []).find((x) => x.kind === "convert_associate");
    if (turned) {
      const a = turned.args as { to?: string };
      return <span className="rpg-msg">✓ They are now {article(String(a.to))}.</span>;
    }
    const from = action.from ?? [];
    const mine = (item.associates ?? []).filter((x) => from.includes(x.kind));
    if (mine.length === 0) {
      return (
        <span className="rpg-f">
          You have no {from.map(title).join(" or ")}, so nobody turns here.
        </span>
      );
    }
    const who = mine.length === 1 ? mine[0] : mine.find((x) => String(x.index) === skill);
    return (
      <div className="tv-col">
        {mine.length > 1 && (
          <Pick
            label="Which one"
            value={skill}
            options={mine.map(
              (x) => [String(x.index), `${title(x.kind)}: ${x.about || x.note}`] as const,
            )}
            onChange={setSkill}
          />
        )}
        {mine.length === 1 && who && (
          <span className="rpg-f">
            Your {title(who.kind)} ({who.about || who.note}) turns on you.
          </span>
        )}
        {(action.to ?? []).map((to) => (
          <Choice
            key={to}
            title={`They become ${article(to)}`}
            info={ctx.terms[to]}
            disabled={busy || !who}
            onClick={() =>
              void run("adjust", {
                kind: "convert_associate",
                step,
                args: { index: who?.index ?? -1, to },
              })
            }
          />
        ))}
      </div>
    );
  }
  if (action.action === "event_check") {
    return (
      <RollButtons
        ctx={ctx}
        action="event_check"
        args={{ ...action.args, step }}
        label={action.label}
      />
    );
  }
  if (action.action === "parole_roll") {
    return record?.parole ? (
      <span className="rpg-msg">✓ Parole threshold now {record.parole.value}.</span>
    ) : (
      <RollButtons
        ctx={ctx}
        action="parole_roll"
        args={{ ...action.args, step }}
        label={action.label}
      />
    );
  }
  const args = action.args as { kind: string; args: Record<string, unknown> };
  const isDone = done.has(changeKey(args.kind, args.args));
  const needs = action.specialities && action.specialities.length > 0 ? action.specialities : null;
  // A skill's card says what the skill is for and what the Traveller has of it already.
  const named = typeof args.args.skill === "string" ? args.args.skill : null;
  const shown = named
    ? `${named}${typeof args.args.speciality === "string" ? ` (${args.args.speciality})` : ""}`
    : null;
  const term = shown ? info(shown) : ctx.terms[args.kind];
  const has = shown ? held(shown) : null;
  const apply = (speciality: string) =>
    void run("adjust", {
      kind: args.kind,
      step,
      args: { ...args.args, ...(speciality ? { speciality } : {}) },
    }).then((ok) => ok && onApplied?.());
  return (
    <div className="tv-col">
      <div className={`tv-choice${isDone ? " on" : ""}${open ? " on" : ""}`}>
        <button
          type="button"
          className="tv-choice-b"
          disabled={busy || isDone || locked}
          onClick={() => (needs ? setOpen(!open) : apply(""))}
        >
          <span className="tv-choice-t">
            <span className="tv-opt-name">
              {isDone ? "✓ " : ""}
              {action.label}
            </span>
          </span>
          {has && <span className="tv-opt-sum">{has}</span>}
          {needs && !isDone && !open && (
            <span className="tv-opt-sum">Tap, then pick which specialty.</span>
          )}
        </button>
        {term && <TermInfo term={term} />}
      </div>
      {needs && open && !isDone && !locked && (
        <>
          <Pick
            label={`Which ${named ?? "speciality"}?`}
            value={spec}
            options={needs}
            skill={named ?? undefined}
            onChange={setSpec}
          />
          <button
            type="button"
            className="rpg-btn pri"
            disabled={busy || !spec}
            onClick={() => apply(spec)}
          >
            {action.label.replace(/ \d+$/, "")} ({spec || "pick one"})
          </button>
        </>
      )}
    </div>
  );
}

/** An open event, one step at a time. What the pack typed is already applied; what it says in
 *  words comes as one step per sentence. A step with a roll asks which skill to use, then shows
 *  that one roll and its result; a step with changes offers them to tap, and tapping one moves
 *  on. A table the event sends you to always comes first, alone. */
function EventCard({ ctx, item }: { ctx: StepContext; item: TravellerPending }) {
  const { run, busy } = ctx;
  const rolls = item.rolls ?? [];
  const hints = item.hints ?? [];
  const [at, setAt] = useState(0);
  const [using, setUsing] = useState<string | null>(null);
  const stepDone = (i: number): StepDone => item.steps?.[String(i)];
  const done = appliedKeys(stepDone(at));
  const title = sourceTitle(item.source);
  if (rolls.length > 0) {
    const roll = rolls[0];
    const table = roll?.table.replaceAll("_", " ") ?? "";
    const ways = roll?.ways ?? ["roll"];
    const twice = roll?.lowest_of === 3 ? "three times" : "twice";
    return (
      <Ask title={title} why={item.text}>
        {ways.length > 1 && <span className="rpg-f">The rules give you a choice: take one.</span>}
        {ways.includes("result") && (
          <Choice
            title={`Take result ${roll?.result} on the ${table} table`}
            sub={roll?.result_text}
            disabled={busy}
            onClick={() => void run("event_roll", { how: "result" })}
          />
        )}
        {ways.includes("lowest") && (
          <RollButtons
            ctx={ctx}
            action="event_roll"
            args={{ how: "lowest" }}
            label={`Roll ${twice} on the ${table} table, keep the lower`}
          />
        )}
        {ways.includes("highest") && (
          <RollButtons
            ctx={ctx}
            action="event_roll"
            args={{ how: "highest" }}
            label={`Roll ${roll?.highest_of === 3 ? "three times" : "twice"} on the ${table} table, keep the higher`}
          />
        )}
        {ways.includes("roll") && (
          <RollButtons ctx={ctx} action="event_roll" label={`Roll on the ${table} table`} />
        )}
      </Ask>
    );
  }
  // A step written for the other result of this event's check ("If you fail, ...") is
  // passed over once that check is rolled.
  const outcome = item.outcome ?? null;
  const fits = (i: number) => {
    const w = hints[i]?.when;
    return !w || !outcome || w === outcome;
  };
  const go = (n: number) => {
    let i = n;
    const forward = n >= at;
    while (i >= 0 && i < hints.length && !fits(i)) i += forward ? 1 : -1;
    setAt(Math.max(0, i));
    setUsing(null);
  };
  const finish = (
    <button
      type="button"
      className="rpg-btn pri"
      disabled={busy}
      onClick={() => run("close_event")}
    >
      Done with this event
    </button>
  );
  const quote = <blockquote className="tv-event">{item.text}</blockquote>;
  if (hints.length === 0 || at >= hints.length) {
    return (
      <section className="tv-col tv-ask" aria-label="Event">
        {at > 0 && <StepBack onBack={() => go(at - 1)} />}
        <span className="rpg-t">{title}</span>
        {quote}
        <span className="rpg-f">
          {hints.length === 0
            ? (item.done ?? []).length > 0
              ? `Already done for you: ${(item.done ?? []).join("; ")}.`
              : "Nothing to do: it's already on your sheet."
            : "That's everything the event asks for."}
        </span>
        {/* A pack can type part of an event and word the rest; the guide may miss a part. */}
        <SomethingElse ctx={ctx} />
        {finish}
      </section>
    );
  }
  const h = hints[at] as TravellerHint;
  const stale = !fits(at);
  if (stale) {
    // Rolled into a step for the other result: say so, and move on.
    return (
      <Ask title={`${title} · step ${at + 1} of ${hints.length}`} why={h.sentence}>
        <span className="rpg-f">
          This part is for a {h.when === "success" ? "success" : "failure"}; your roll was a{" "}
          {outcome}. Skip it.
        </span>
        <button type="button" className="rpg-btn pri" onClick={() => go(at + 1)}>
          Next step
        </button>
      </Ask>
    );
  }
  const tests = h.actions.filter((a) => a.action === "event_check");
  const changes = h.actions.filter((a) => a.action !== "event_check");
  // The engine keeps each step's check: once made it stands, through Back and reloads.
  const rolled = stepDone(at)?.check !== undefined;
  const test = tests.length === 1 ? tests[0] : tests.find((a) => a.label === using);
  // A bare "roll 2D" has no skill or characteristic: its total is all the next step reads.
  const bare =
    tests.length === 1 &&
    !("skill" in (test?.args ?? {})) &&
    !("characteristic" in (test?.args ?? {}));
  const total = stepDone(at)?.total;
  const result = !rolled
    ? null
    : bare && total !== undefined
      ? `You rolled ${total}.`
      : stepCheck(stepDone(at));
  // "A or B": one answer closes the rest. "Two other ... by 2": that many, then closed.
  // The rewards follow the last check target ("8+"), not any "+" (a "DM+2" is a reward).
  const targets = [...h.sentence.matchAll(/\d+\+/g)];
  const last = targets[targets.length - 1];
  const rewards = last ? h.sentence.slice((last.index ?? 0) + last[0].length) : h.sentence;
  const exclusive = /\bor\b|\beither\b/i.test(rewards);
  const key = (a: TravellerHintAction) => {
    const x = a.args as { kind?: string; args?: unknown } | undefined;
    return changeKey(x?.kind, x?.args);
  };
  const taken = changes.filter((a) => done.has(key(a))).length;
  const limit = Math.max(1, ...changes.map((a) => a.count ?? 1));
  const closed = (exclusive || changes.some((a) => a.count)) && taken >= limit;
  // "Gain an Ally but gain an Enemy": with no "or", every change applies. The step waits for
  // all of them (or an explicit skip), so one tap never leaves the rest behind.
  const allApply =
    !exclusive &&
    !changes.some((a) => a.count || a.pick) &&
    changes.length > 1 &&
    tests.length === 0;
  const owed = allApply && taken < changes.length;
  return (
    <section className="tv-col tv-ask" aria-label="Event">
      {at > 0 && <StepBack onBack={() => go(at - 1)} />}
      <span className="rpg-t">
        {title} · step {at + 1} of {hints.length}
      </span>
      {quote}
      {at === 0 && (item.done ?? []).length > 0 && (
        <>
          <span className="rpg-f">Already done for you:</span>
          <ul className="tv-done-list">
            {(item.done ?? []).map((d) => (
              <li key={d}>{d}</li>
            ))}
          </ul>
        </>
      )}
      <div className="tv-hint">
        <span className="tv-hint-n">{at + 1}</span>
        <span className="tv-hint-s">{h.sentence}</span>
      </div>
      {tests.length > 0 && !rolled && !test && (
        <>
          <span className="rpg-f">Which do you roll? The percentage is your chance with each.</span>
          {tests.map((a) => (
            <Choice
              key={a.label}
              title={a.label.replace(/^Roll /, "")}
              badge={a.chance != null && <Odds label="" odds={{ label: "", chance: a.chance }} />}
              info={optionTerm(ctx, a.label.replace(/\s+\d+\+.*$/, ""))}
              onClick={() => setUsing(a.label)}
            />
          ))}
        </>
      )}
      {tests.length > 0 && !rolled && test && (
        <RollButtons
          ctx={ctx}
          action="event_check"
          args={{ ...test.args, step: at }}
          label={test.label}
        />
      )}
      {result && (
        <span className={`rpg-msg${bare || result.endsWith("success.") ? "" : " bad"}`}>
          {result}
        </span>
      )}
      {changes.length > 0 && (tests.length === 0 || rolled) && (
        <>
          <span className="rpg-f">
            {tests.length > 0
              ? "Tap what your result gives you, if anything."
              : changes.some((a) => a.count)
                ? `Pick ${limit === 1 ? "one" : limit}.`
                : allApply
                  ? `You get all ${changes.length} of these: tap each one. ${taken} of ${changes.length} taken.`
                  : changes.length > 1
                    ? 'Tap what applies to you (where it says "or", just one).'
                    : "Tap it if it applies to you."}
          </span>
          {changes.map((a) => (
            <HintButton
              key={a.label}
              ctx={ctx}
              item={item}
              action={a}
              done={done}
              step={at}
              record={stepDone(at)}
              locked={closed && !done.has(key(a))}
              onApplied={
                // The last one claimed moves on by itself: a step that waits after every
                // tap looks stuck, and taking one more is all it was waiting for.
                tests.length === 0 &&
                (changes.length === 1 || (allApply && taken === changes.length - 1))
                  ? () => go(at + 1)
                  : undefined
              }
            />
          ))}
        </>
      )}
      {(tests.length === 0 || rolled) && !owed && (
        <button type="button" className="rpg-btn" disabled={busy} onClick={() => go(at + 1)}>
          {at + 1 < hints.length ? "Next step" : "Finish this event"}
        </button>
      )}
      {owed && (
        <button type="button" className="rpg-link" disabled={busy} onClick={() => go(at + 1)}>
          This step doesn't apply to me: skip it
        </button>
      )}
      {tests.length > 0 && !rolled && (
        <button type="button" className="rpg-link" disabled={busy} onClick={() => go(at + 1)}>
          This roll doesn't apply to me: skip it
        </button>
      )}
    </section>
  );
}

function sourceTitle(source: string): string {
  return source[0]?.toUpperCase() + source.slice(1).replaceAll("_", " ");
}

const ELSE_KINDS = [
  ["skill", "A skill"],
  ["characteristic", "A characteristic"],
  ["contact", "A Contact"],
  ["ally", "An Ally"],
  ["rival", "A Rival"],
  ["enemy", "An Enemy"],
  ["dm", "A DM on a later roll"],
  ["benefit_rolls", "Benefit rolls"],
  ["eject", "Leave the career"],
  ["stay", "Stay in the career"],
  ["promotion", "A promotion"],
  ["parole", "Parole threshold"],
  ["no_graduation", "No graduation this term"],
] as const;
const DM_WHICH = ["qualification", "advancement", "commission", "benefit", "survival"] as const;
const CHANGES = ["-3", "-2", "-1", "+1", "+2", "+3", "+4"] as const;

/** For words no step above covered: the same changes, picked from lists, never typed. */
function SomethingElse({ ctx }: { ctx: StepContext }) {
  const [kind, setKind] = useState("");
  const [skill, setSkill] = useState("");
  const [spec, setSpec] = useState("");
  const [level, setLevel] = useState("");
  const [char, setChar] = useState("");
  const [which, setWhich] = useState("");
  const [change, setChange] = useState("");
  const skills = Object.values(ctx.view.skills ?? {})
    .map((t) => t.term)
    .sort();
  const specs = skill ? specsOf(ctx, skill) : [];
  const n = Number.parseInt(change, 10);
  const args: Record<string, unknown> | null =
    kind === "skill"
      ? skill && (specs.length === 0 || spec)
        ? {
            skill,
            ...(spec ? { speciality: spec } : {}),
            ...(level && level !== "up" ? { level: Number(level) } : {}),
          }
        : null
      : kind === "characteristic"
        ? char && change
          ? { characteristic: char, change: n }
          : null
        : kind === "dm"
          ? which && change
            ? { which, value: n }
            : null
          : kind === "benefit_rolls" || kind === "parole"
            ? change
              ? { change: n }
              : null
            : kind
              ? {}
              : null;
  return (
    <details className="tv-adjust">
      <summary>Fix something by hand (only if the guide missed part of the event)</summary>
      <Pick label="What" value={kind} options={ELSE_KINDS} onChange={setKind} />
      {kind === "skill" && (
        <>
          <Pick
            label="Skill"
            value={skill}
            options={skills}
            onChange={(v) => {
              setSkill(v);
              setSpec("");
            }}
          />
          {specs.length > 0 && (
            <Pick label="Specialty" value={spec} options={specs} skill={skill} onChange={setSpec} />
          )}
          <Pick
            label="Level"
            value={level}
            options={[
              ["up", "Up one level"],
              ["0", "Level 0"],
              ["1", "Level 1"],
              ["2", "Level 2"],
            ]}
            onChange={setLevel}
          />
        </>
      )}
      {kind === "characteristic" && (
        <Pick label="Characteristic" value={char} options={CHARS} onChange={setChar} />
      )}
      {kind === "dm" && (
        <Pick label="On which roll" value={which} options={DM_WHICH} onChange={setWhich} />
      )}
      {["characteristic", "dm", "benefit_rolls", "parole"].includes(kind) && (
        <Pick label="By how much" value={change} options={CHANGES} onChange={setChange} />
      )}
      <button
        type="button"
        className="rpg-btn"
        disabled={ctx.busy || args === null}
        onClick={() => args && ctx.run("adjust", { kind, args })}
      >
        Apply
      </button>
    </details>
  );
}

function AgeingCard({ ctx, item }: { ctx: StepContext; item: TravellerPending }) {
  const [p2, p1, m1] = item.effect ?? [0, 0, 0];
  const [two, setTwo] = useState<string[]>([]);
  const [one, setOne] = useState<string[]>([]);
  const [mental, setMental] = useState<string[]>([]);
  const physical = ["STR", "DEX", "END"];
  const mind = ["INT", "EDU"];
  const pickRow = (
    label: string,
    need: number,
    from: string[],
    got: string[],
    set: (v: string[]) => void,
  ) =>
    need > 0 && (
      <div className="tv-col">
        <span className="rpg-f">
          {label}: pick {need}
        </span>
        <div className="tv-chips">
          {from.map((c) => {
            const on = got.includes(c);
            return (
              <button
                key={c}
                type="button"
                className={`tv-chip${on ? " on" : ""}`}
                disabled={!on && got.length >= need}
                onClick={() => set(on ? got.filter((x) => x !== c) : [...got, c])}
              >
                {c}
              </button>
            );
          })}
        </div>
      </div>
    );
  return (
    <section className="rpg-card rpg-pad tv-col">
      <span className="rpg-label tv-with-info">
        Aging <TermInfo term={ctx.terms.ageing} />
      </span>
      {pickRow(
        "Lose 2 from a physical characteristic",
        p2,
        physical.filter((c) => !one.includes(c)),
        two,
        setTwo,
      )}
      {pickRow(
        "Lose 1 from a physical characteristic",
        p1,
        physical.filter((c) => !two.includes(c)),
        one,
        setOne,
      )}
      {pickRow("Lose 1 from a mental characteristic", m1, mind, mental, setMental)}
      <button
        type="button"
        className="rpg-btn pri"
        disabled={ctx.busy || two.length !== p2 || one.length !== p1 || mental.length !== m1}
        onClick={() => ctx.run("age_picks", { by_two: two, by_one: one, mental })}
      >
        Apply
      </button>
    </section>
  );
}

function Log({ view }: { view: TravellerView }) {
  const entries = [...view.lifepath.log].reverse().slice(0, 12);
  if (entries.length === 0) return null;
  return (
    <>
      <span className="rpg-label">What happened</span>
      <section className="rpg-card rpg-pad tv-log">
        {entries.map((e, i) => (
          // biome-ignore lint/suspicious/noArrayIndexKey: the log only grows; newest first
          <div key={i} className="tv-log-row">
            <span className="tv-log-term">T{e.term}</span>
            <span>{storyLine(e)}</span>
          </div>
        ))}
      </section>
    </>
  );
}
