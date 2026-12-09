// Making a Traveller, the rulebook's whole lifepath, one step at a time
// (docs/plans/TRAVELLER_PLAN.md §4; binding mock docs/mocks/traveller/b-coach.html). Each step
// opens with a violet coach card saying what happens now and next (hideable), every term has
// an ⓘ with the rules pack's own explanation and page, and a roll shows its target and DMs
// before it is made. The owner picks every die from hidden boards (DiceSheet), or asks the
// box to roll; the server deals the dice only once the step is chosen.

import { useCallback, useEffect, useRef, useState } from "react";
import {
  type TravellerOdds,
  type TravellerPack,
  type TravellerPackageEntry,
  type TravellerPending,
  type TravellerTerm,
  type TravellerView,
  api,
} from "../../api/client";
import { useBackLayer } from "../../backLayers";
import { DiceSheet } from "../DiceSheet";
import { errorText } from "../bits";
import { TravellerSummary } from "./TravellerSheet";
import { TermInfo, characteristicDm, logLine, skillTerm } from "./bits";
import { CHECK_RULE, COACH, ROLL_NAMES, STAGES, stageOf } from "./coach";

const CHARS = ["STR", "DEX", "END", "INT", "EDU", "SOC"] as const;
const HIDDEN_KEY = "traveller.coach.hidden";

type Run = (action: string, args?: Record<string, unknown>) => void;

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
  return <Lifepath key={id} id={id} />;
}

function StartForm({ onStarted }: { onStarted: (id: number) => void }) {
  const [packs, setPacks] = useState<TravellerPack[] | null>(null);
  const [pack, setPack] = useState("");
  const [name, setName] = useState("");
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
        {packs && packs.length > 1 && (
          <label className="tv-field">
            <span>Rules</span>
            <select value={pack} onChange={(e) => setPack(e.target.value)}>
              {packs.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>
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

function Lifepath({ id }: { id: number }) {
  const [view, setView] = useState<TravellerView | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [rolling, setRolling] = useState(false);
  const [hidden, toggleCoach] = useHiddenCoach();
  const latest = useRef<TravellerView | null>(null);

  const [cancelling, setCancelling] = useState(false);

  // Reloads never reopen the dice sheet: closing it must leave the "Take them back" card
  // reachable. Only the first load (a roll dealt before a page reload) and a fresh deal open it.
  const load = useCallback(
    (open = false) =>
      api
        .traveller(id)
        .then((v) => {
          setView(v);
          if (open && v.roll) setRolling(true);
        })
        .catch((e: unknown) => setError(errorText(e))),
    [id],
  );

  useEffect(() => {
    void load(true);
  }, [load]);

  const run = useCallback(
    async (
      action: string,
      args: Record<string, unknown> = {},
      dice: "mine" | "engine" = "mine",
    ) => {
      setBusy(true);
      setError("");
      try {
        const v = await api.travellerStep(id, action, args, dice);
        setView(v);
        if (v.roll) setRolling(true);
      } catch (e) {
        setError(errorText(e));
        // A refusal after dice were seen keeps them: the view shows them held.
        void load();
      } finally {
        setBusy(false);
      }
    },
    [id, load],
  );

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
    run: (a, args) => void run(a, args),
    roll: (a, args, engine) => void run(a, args, engine ? "engine" : "mine"),
  };

  return (
    <main className="screen-body rpg-screen tv">
      <div className="tv-steps" role="img" aria-label={`Stage ${stage + 1} of ${STAGES.length}`}>
        {STAGES.map((s, i) => (
          <i key={s.name} className={i < stage ? "d" : i === stage ? "c" : ""} />
        ))}
      </div>
      <span className="tv-stage">
        Step {stage + 1} of {STAGES.length} · {STAGES[stage]?.name}
      </span>

      {coach && (
        <section className={`tv-coach${hidden.has(step) ? " folded" : ""}`} aria-label="What now">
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
      {view.held && (
        <p className="rpg-msg">
          Dice already seen for {ROLL_NAMES[view.held.action]?.toLowerCase() ?? view.held.action}:{" "}
          {view.held.faces.join(", ")}. That step reads them again.
        </p>
      )}

      {view.pending.length > 0 ? (
        <PendingCard
          key={`${view.pending[0]?.kind}:${view.pending[0]?.source}:${JSON.stringify(view.lifepath.log.at(-1))}`}
          ctx={ctx}
          item={view.pending[0] as TravellerPending}
        />
      ) : (
        <StepControls ctx={ctx} />
      )}

      {view.roll && !rolling && (
        <section className="rpg-card rpg-pad tv-col">
          <p className="rpg-f">
            Dice are dealt for {ROLL_NAMES[view.roll.action]?.toLowerCase() ?? view.roll.action}.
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

      <TravellerSummary
        path={view.lifepath}
        terms={terms}
        chars={view.characteristics}
        skills={view.skills}
      />
      <Log view={view} />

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
            if (latest.current) setView(latest.current);
            void load();
          }}
          onClose={() => {
            setRolling(false);
            void load();
          }}
        />
      )}
    </main>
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

function StepControls({ ctx }: { ctx: StepContext }) {
  const { view, run, busy } = ctx;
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
      return <NewTerm ctx={ctx} />;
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
    case "early commission":
    case "commission":
      return (
        <section className="rpg-card rpg-pad tv-col">
          <CheckCard ctx={ctx} />
          <RollButtons
            ctx={ctx}
            action={view.step === "commission" ? "commission" : "early_commission"}
          />
          <button
            type="button"
            className="rpg-btn"
            disabled={busy}
            onClick={() =>
              run(view.step === "commission" ? "skip_commission" : "skip_early_commission")
            }
          >
            Skip the commission
          </button>
        </section>
      );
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
      return (
        <section className="rpg-card rpg-pad tv-col">
          <button type="button" className="rpg-btn pri" disabled={busy} onClick={() => run("stay")}>
            Stay for another term
          </button>
          <button type="button" className="rpg-btn" disabled={busy} onClick={() => run("leave")}>
            Leave and muster out
          </button>
        </section>
      );
    case "muster out":
      return <Muster ctx={ctx} />;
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

function NewTerm({ ctx }: { ctx: StepContext }) {
  const { view, run, busy } = ctx;
  const o = view.options as {
    careers?: CareerOption[];
    education?: { id: string; name: string }[];
    forced?: { career: string; why: string; assignment?: string } | null;
  };
  const careers = (o.careers ?? []).filter((c) => !c.drafted_only);
  const path = view.lifepath;
  const current = path.current === null ? null : path.careers[path.current];
  const inCareer = current && !current.mustered ? current : null;
  const [career, setCareer] = useState(inCareer?.career ?? careers[0]?.id ?? "");
  const picked = (o.careers ?? []).find((c) => c.id === career);
  const [assignment, setAssignment] = useState("");
  const chosen = assignment || picked?.assignments[0]?.id || "";
  const forced = o.forced;
  const forcedCareer = forced ? (o.careers ?? []).find((c) => c.id === forced.career) : undefined;
  const [forcedAssignment, setForcedAssignment] = useState("");
  const [tab, setTab] = useState<"careers" | "education">("careers");
  const [expanded, setExpanded] = useState(false);

  if (forced && forcedCareer && (!inCareer || inCareer.career !== forced.career)) {
    const fixed = forced.assignment;
    const pick = fixed ?? (forcedAssignment || forcedCareer.assignments[0]?.id || "");
    return (
      <section className="rpg-card rpg-pad tv-col">
        <span className="rpg-t">
          This term is {forcedCareer.name} ({forced.why}).
        </span>
        {!fixed && (
          <select value={pick} onChange={(e) => setForcedAssignment(e.target.value)}>
            {forcedCareer.assignments.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
          </select>
        )}
        <button
          type="button"
          className="rpg-btn pri"
          disabled={busy}
          onClick={() => run("take_forced", { assignment: pick })}
        >
          Begin the term
        </button>
      </section>
    );
  }

  const tried = Boolean(view.lifepath.term?.failed_qualification);
  const guide = view.guide;
  if (tried) return <AfterFailing ctx={ctx} careers={o.careers ?? []} />;
  const showEducation = (o.education ?? []).length > 0 && path.careers.length === 0;
  return (
    <section className="tv-col">
      {inCareer && (
        <button
          type="button"
          className="rpg-btn pri"
          disabled={busy}
          onClick={() => run("continue_career")}
        >
          Another term in{" "}
          {(o.careers ?? []).find((c) => c.id === inCareer.career)?.name ?? inCareer.career}
        </button>
      )}
      {showEducation && (
        <div className="tv-seg" role="tablist">
          {(["careers", "education"] as const).map((t) => (
            <button
              key={t}
              type="button"
              role="tab"
              aria-selected={tab === t}
              className={tab === t ? "on" : ""}
              onClick={() => setTab(t)}
            >
              {t === "careers" ? "A career" : "Education first"}
            </button>
          ))}
        </div>
      )}
      <span className="rpg-f tv-with-info">
        {tab === "careers" || !showEducation
          ? "Tap a career to see its assignments and your odds."
          : "Study before your first career: one try per term, in terms 1 to 3."}
        <TermInfo
          term={
            tab === "careers" || !showEducation
              ? ctx.terms.qualification
              : ctx.terms.pre_career_education
          }
        />
      </span>
      {(tab === "careers" || !showEducation) &&
        careers.map((c) => {
          const g = guide?.careers.find((x) => x.id === c.id);
          const open = career === c.id && expanded;
          return (
            <section key={c.id} className={`tv-opt${open ? " open" : ""}`}>
              <button
                type="button"
                className="tv-opt-head"
                aria-expanded={open}
                onClick={() => {
                  setExpanded(!(career === c.id && expanded));
                  setCareer(c.id);
                  setAssignment("");
                }}
              >
                <span className="tv-opt-name">{c.name}</span>
                <Odds label="Qualify" odds={g?.qualify} />
              </button>
              {g?.summary && <p className={`tv-opt-sum${open ? "" : " clamp"}`}>{g.summary}</p>}
              {open && (
                <div className="tv-col">
                  {(g?.qualify_dms ?? []).length > 0 && (
                    <ul className="tv-list">
                      {g?.qualify_dms.map((d) => (
                        <li key={d}>{d}</li>
                      ))}
                    </ul>
                  )}
                  <span className="rpg-label">Assignment</span>
                  {c.assignments.map((a) => {
                    const ga = g?.assignments.find((x) => x.id === a.id);
                    const on = chosen === a.id;
                    return (
                      <button
                        key={a.id}
                        type="button"
                        className={`tv-assign${on ? " on" : ""}`}
                        aria-pressed={on}
                        onClick={() => setAssignment(a.id)}
                      >
                        <span className="tv-opt-name">{a.name}</span>
                        {ga?.summary && <span className="tv-opt-sum">{ga.summary}</span>}
                        <span className="tv-odds-row">
                          <Odds label="Survive" odds={ga?.survival} />
                          <Odds label="Promote" odds={ga?.advancement} />
                        </span>
                      </button>
                    );
                  })}
                  <RollButtons
                    ctx={ctx}
                    action="qualify"
                    args={{ career: c.id, assignment: chosen }}
                    label={`Roll to join ${c.name}`}
                  />
                </div>
              )}
            </section>
          );
        })}
      {showEducation &&
        tab === "education" &&
        (o.education ?? []).map((e) => {
          const g = guide?.education.find((x) => x.id === e.id);
          return (
            <section key={e.id} className="tv-opt open">
              <div className="tv-opt-head">
                <span className="tv-opt-name">{e.name}</span>
                <Odds label="Get in" odds={g?.entry} />
              </div>
              {g?.summary && <p className="tv-opt-sum">{g.summary}</p>}
              <span className="tv-odds-row">
                <Odds label="Graduate" odds={g?.graduation} />
              </span>
              <RollButtons
                ctx={ctx}
                action="enter_education"
                args={{ education: e.id }}
                label={`Apply to ${e.name}`}
              />
            </section>
          );
        })}
      <button type="button" className="rpg-link" disabled={busy} onClick={() => run("finish")}>
        Stop here and finish this Traveller
      </button>
    </section>
  );
}

/** One qualification a term: after a failed roll the only choices left are the draft (once
 *  in a life) and Drifter, so the screen offers just those, one card each. */
function AfterFailing({ ctx, careers }: { ctx: StepContext; careers: CareerOption[] }) {
  const { view, run, busy } = ctx;
  const drifter = careers.find((c) => c.id === "drifter");
  const g = view.guide?.careers.find((x) => x.id === "drifter");
  const [assignment, setAssignment] = useState("");
  const chosen = assignment || drifter?.assignments[0]?.id || "";
  const drafted = Boolean(view.lifepath.drafted);
  return (
    <section className="tv-col">
      <section className="rpg-card rpg-pad tv-col">
        <span className="rpg-t">You didn't get in.</span>
        <span className="rpg-f">
          {`One try at a career each term. This term goes to ${drafted ? "Drifter" : "one of these"}; next term you can try any career again.`}
        </span>
      </section>
      {!drafted && (
        <section className="tv-opt open">
          <div className="tv-opt-head">
            <span className="tv-opt-name tv-with-info">
              The draft <TermInfo term={ctx.terms.draft} />
            </span>
            <span className="tv-odds">once in a life</span>
          </div>
          <p className="tv-opt-sum">
            Roll 1D and a service takes you: no qualification roll, the dice pick which one.
          </p>
          <RollButtons ctx={ctx} action="draft" label="Roll the draft" />
        </section>
      )}
      {drifter && (
        <section className="tv-opt open">
          <div className="tv-opt-head">
            <span className="tv-opt-name tv-with-info">
              Drifter <TermInfo term={ctx.terms.drifter_fallback} />
            </span>
            <span className="tv-odds">automatic</span>
          </div>
          {g?.summary && <p className="tv-opt-sum">{g.summary}</p>}
          {drifter.assignments.map((a) => {
            const ga = g?.assignments.find((x) => x.id === a.id);
            const on = chosen === a.id;
            return (
              <button
                key={a.id}
                type="button"
                className={`tv-assign${on ? " on" : ""}`}
                aria-pressed={on}
                onClick={() => setAssignment(a.id)}
              >
                <span className="tv-opt-name">{a.name}</span>
                {ga?.summary && <span className="tv-opt-sum">{ga.summary}</span>}
                <span className="tv-odds-row">
                  <Odds label="Survive" odds={ga?.survival} />
                  <Odds label="Promote" odds={ga?.advancement} />
                </span>
              </button>
            );
          })}
          <button
            type="button"
            className="rpg-btn pri"
            disabled={busy}
            onClick={() => run("qualify", { career: "drifter", assignment: chosen })}
          >
            Become a Drifter
          </button>
        </section>
      )}
      <button type="button" className="rpg-link" disabled={busy} onClick={() => run("finish")}>
        Or stop here and finish this Traveller
      </button>
    </section>
  );
}

/** A roll and this Traveller's chance at it, coloured by how likely it is. */
function Odds({ label, odds }: { label: string; odds: TravellerOdds | null | undefined }) {
  if (!odds) return <span className="tv-odds">{label}: automatic</span>;
  const tone =
    odds.chance === null ? "" : odds.chance >= 70 ? " hi" : odds.chance >= 40 ? " mid" : " lo";
  return (
    <span className={`tv-odds${tone}`}>
      {label} {odds.label}
      {odds.chance !== null && <b>{odds.chance}%</b>}
    </span>
  );
}

function EducationSkills({ ctx }: { ctx: StepContext }) {
  const o = ctx.view.options as { skills?: string[]; choices?: string[] };
  const skills = o.choices ?? (o.skills ?? []).map((s) => s.replace(/\s*\(any\)$/i, ""));
  const [zero, setZero] = useState(skills[0] ?? "");
  const [one, setOne] = useState(skills[1] ?? "");
  return (
    <section className="rpg-card rpg-pad tv-col">
      <label className="tv-field">
        <span>
          At level 0 (graduating raises it to 1, so add a speciality in brackets if it needs one)
        </span>
        <input value={zero} onChange={(e) => setZero(e.target.value)} list="tv-edu-skills" />
      </label>
      <label className="tv-field">
        <span>At level 1 (add a speciality in brackets if it needs one)</span>
        <input value={one} onChange={(e) => setOne(e.target.value)} list="tv-edu-skills" />
        <datalist id="tv-edu-skills">
          {skills.map((s) => (
            <option key={s} value={s} />
          ))}
        </datalist>
      </label>
      <button
        type="button"
        className="rpg-btn pri"
        disabled={ctx.busy || !zero || !one}
        onClick={() => ctx.run("education_skills", { level_0: zero, level_1: one })}
      >
        Take these
      </button>
    </section>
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
        <ul className="tv-list">
          {(o.table ?? []).map((t) => (
            <li key={t}>{t}</li>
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
            <button
              // biome-ignore lint/suspicious/noArrayIndexKey: a fixed table; the engine picks rows by position
              key={`${i}:${j}`}
              type="button"
              className="rpg-btn"
              disabled={ctx.busy || !side.skill}
              onClick={() => ctx.run("basic_training", { pick: i, option: j })}
            >
              {side.label}
            </button>
          ))
        ) : (
          <button
            // biome-ignore lint/suspicious/noArrayIndexKey: a fixed table; the engine picks rows by position
            key={i}
            type="button"
            className="rpg-btn"
            disabled={ctx.busy || o.choices?.[i]?.[0]?.skill === false}
            onClick={() => ctx.run("basic_training", { pick: i })}
          >
            {t}
          </button>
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
            {on && (
              <input
                className="tv-grow"
                placeholder="speciality, if it needs one"
                value={picks[i]}
                onChange={(e) => setPicks({ ...picks, [i]: e.target.value })}
              />
            )}
          </div>
        );
      })}
      <button
        type="button"
        className="rpg-btn pri"
        disabled={ctx.busy || chosen.length !== 3}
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

function SkillRoll({ ctx, tables }: { ctx: StepContext; tables: string[] }) {
  const [table, setTable] = useState(tables[0] ?? "");
  return (
    <section className="rpg-card rpg-pad tv-col">
      <span className="rpg-label">Which table</span>
      <div className="tv-chips">
        {tables.map((t) => (
          <button
            key={t}
            type="button"
            className={`tv-chip wide${t === table ? " on" : ""}`}
            onClick={() => setTable(t)}
          >
            {t.replaceAll("_", " ")}
          </button>
        ))}
      </div>
      <RollButtons ctx={ctx} action="skill_roll" args={{ table }} />
    </section>
  );
}

function Muster({ ctx }: { ctx: StepContext }) {
  const o = ctx.view.options as { rolls?: number; cash_rolls_left?: number };
  return (
    <section className="rpg-card rpg-pad tv-col">
      <span className="rpg-f">
        {o.rolls ?? 0} {o.rolls === 1 ? "roll" : "rolls"} left · cash rolls left in a life:{" "}
        {o.cash_rolls_left ?? 0}
        <TermInfo term={ctx.terms.mustering_out} />
      </span>
      <RollButtons ctx={ctx} action="muster_roll" args={{ column: "benefits" }} label="Benefits" />
      {(o.cash_rolls_left ?? 0) > 0 && (
        <RollButtons ctx={ctx} action="muster_roll" args={{ column: "cash" }} label="Cash" />
      )}
    </section>
  );
}

function Finished({ ctx }: { ctx: StepContext }) {
  const packages =
    (ctx.view.options as { packages?: Record<string, TravellerPackageEntry[]> }).packages ?? {};
  const [who, setWho] = useState("");
  const [skill, setSkill] = useState("");
  const [specs, setSpecs] = useState<Record<string, string>>({});
  // A group takes from one package: once a pick is made, only that package stays open.
  const using = Object.entries(packages).find(([, es]) => es.some((e) => e.taken))?.[0];
  return (
    <section className="rpg-card rpg-pad tv-col">
      <span className="rpg-t">{ctx.view.name} is made.</span>
      <span className="rpg-label tv-with-info">
        Connections <TermInfo term={ctx.terms.connections_rule} />
      </span>
      <input
        placeholder="Skill, e.g. Pilot (small craft)"
        value={skill}
        onChange={(e) => setSkill(e.target.value)}
      />
      <input
        placeholder="Shared with which Traveller"
        value={who}
        onChange={(e) => setWho(e.target.value)}
      />
      <button
        type="button"
        className="rpg-btn"
        disabled={ctx.busy || !who.trim() || !skill.trim()}
        onClick={() => ctx.run("connection", { skill, with_traveller: who })}
      >
        Add the connection
      </button>
      {Object.entries(packages)
        .filter(([pid]) => !using || pid === using)
        .map(([pid, entries]) => (
          <div key={pid} className="tv-col">
            <span className="rpg-label tv-with-info">
              Skill package: {pid.replaceAll("_", " ")} <TermInfo term={ctx.terms.skill_package} />
            </span>
            {entries.map((e, i) => {
              const at = `${pid}:${i}`;
              const spec = specs[at] ?? "";
              return (
                <div key={at} className="tv-row">
                  {e.specialities !== null &&
                    !e.taken &&
                    (e.specialities.length > 0 ? (
                      <select
                        value={spec}
                        onChange={(ev) => setSpecs((was) => ({ ...was, [at]: ev.target.value }))}
                        aria-label={`Speciality of ${e.label}`}
                      >
                        <option value="">Speciality…</option>
                        {e.specialities.map((x) => (
                          <option key={x}>{x}</option>
                        ))}
                      </select>
                    ) : (
                      <input
                        placeholder="Speciality"
                        aria-label={`Speciality of ${e.label}`}
                        value={spec}
                        onChange={(ev) => setSpecs((was) => ({ ...was, [at]: ev.target.value }))}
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
                </div>
              );
            })}
          </div>
        ))}
      {ctx.view.lifepath.injuries.map((hurt, i) => (
        <div
          // biome-ignore lint/suspicious/noArrayIndexKey: the engine names an injury by position
          key={i}
          className="tv-col"
        >
          <span className="rpg-label tv-with-info">
            Injury: {hurt.characteristic} −{hurt.points} <TermInfo term={ctx.terms.medical_debt} />
          </span>
          <RollButtons
            ctx={ctx}
            action="medical_care"
            args={{ injury: i }}
            label="Pay to restore it"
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
    </section>
  );
}

function PendingCard({ ctx, item }: { ctx: StepContext; item: TravellerPending }) {
  const { run, busy } = ctx;
  // One speciality per option: a value picked for one skill never rides along on another.
  const [specs, setSpecs] = useState<Record<number, string>>({});
  switch (item.kind) {
    case "choice":
      return (
        <section className="rpg-card rpg-pad tv-col" aria-label="Choose">
          <span className="rpg-label">{item.source}</span>
          <span className="rpg-f">{item.entry}</span>
          {(item.options ?? []).map((opt, i) => {
            const spec = specs[i] ?? "";
            const setSpec = (v: string) => setSpecs((was) => ({ ...was, [i]: v }));
            return (
              <div key={`${i}:${opt.label}`} className="tv-col">
                {opt.specialities !== null &&
                  (opt.specialities.length > 0 ? (
                    <select
                      value={spec}
                      onChange={(e) => setSpec(e.target.value)}
                      aria-label={`Speciality of ${opt.label}`}
                    >
                      <option value="">Speciality…</option>
                      {opt.specialities.map((s) => (
                        <option key={s}>{s}</option>
                      ))}
                    </select>
                  ) : (
                    <input
                      placeholder="Speciality"
                      aria-label={`Speciality of ${opt.label}`}
                      value={spec}
                      onChange={(e) => setSpec(e.target.value)}
                    />
                  ))}
                <button
                  type="button"
                  className="rpg-btn"
                  disabled={busy || (opt.specialities !== null && !spec)}
                  onClick={() => run("choose", { option: i, speciality: spec || null })}
                >
                  {opt.label}
                </button>
              </div>
            );
          })}
        </section>
      );
    case "event":
      return <EventCard ctx={ctx} item={item} />;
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
            Ageing crisis <TermInfo term={ctx.terms.ageing_crisis} />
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

const ADJUST_KINDS = [
  ["skill", "A skill"],
  ["characteristic", "A characteristic"],
  ["contact", "A contact"],
  ["ally", "An ally"],
  ["rival", "A rival"],
  ["enemy", "An enemy"],
  ["dm", "A DM on a later roll"],
  ["benefit_rolls", "Benefit rolls"],
  ["credits", "Credits"],
  ["item", "An item"],
  ["eject", "Leave the career"],
  ["promotion", "A promotion"],
] as const;

/** An open event: what the pack typed is applied; what it says only in words, the owner
 *  applies here, as on a paper sheet. */
function EventCard({ ctx, item }: { ctx: StepContext; item: TravellerPending }) {
  const { run, busy } = ctx;
  const [kind, setKind] = useState<string>("skill");
  const [text, setText] = useState("");
  const [value, setValue] = useState("1");
  const byHand = (item.applied ?? []).filter((a) => "by_hand" in a);
  const rolls = item.rolls ?? [];
  function adjust() {
    const n = Number.parseInt(value, 10);
    const args: Record<string, unknown> =
      kind === "skill"
        ? skillArgs(text)
        : kind === "characteristic"
          ? { characteristic: text.toUpperCase(), change: n }
          : kind === "dm"
            ? { which: text, value: n }
            : kind === "item"
              ? { name: text }
              : kind === "benefit_rolls" || kind === "credits"
                ? { change: n }
                : ["contact", "ally", "rival", "enemy"].includes(kind)
                  ? { note: text || item.source }
                  : {};
    run("adjust", { kind, args });
  }
  return (
    <section className="rpg-card rpg-pad tv-col" aria-label="Event">
      <span className="rpg-label">{item.source}</span>
      <p className="tv-event">{item.text}</p>
      {byHand.length > 0 && (
        <p className="rpg-f">Apply by hand what the words say; the rest is done.</p>
      )}
      {rolls.length > 0 && (
        <RollButtons
          ctx={ctx}
          action="event_roll"
          label={`Roll on ${rolls[0]?.table.replaceAll("_", " ")}`}
        />
      )}
      <details className="tv-adjust">
        <summary>Apply something by hand</summary>
        <select value={kind} onChange={(e) => setKind(e.target.value)} aria-label="What">
          {ADJUST_KINDS.map(([k, l]) => (
            <option key={k} value={k}>
              {l}
            </option>
          ))}
        </select>
        {["skill", "characteristic", "dm", "item", "contact", "ally", "rival", "enemy"].includes(
          kind,
        ) && (
          <input
            placeholder={
              kind === "skill"
                ? "e.g. Gambler 1"
                : kind === "characteristic"
                  ? "e.g. SOC"
                  : kind === "dm"
                    ? "qualification, advancement, commission, benefit or survival"
                    : "note"
            }
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
        )}
        {["characteristic", "dm", "benefit_rolls", "credits"].includes(kind) && (
          <input
            inputMode="numeric"
            value={value}
            onChange={(e) => setValue(e.target.value)}
            aria-label="By how much"
          />
        )}
        <button type="button" className="rpg-btn" disabled={busy} onClick={adjust}>
          Apply
        </button>
      </details>
      <EventCheck ctx={ctx} />
      <button
        type="button"
        className="rpg-btn pri"
        disabled={busy || rolls.length > 0}
        onClick={() => run("close_event")}
      >
        Done with this event
      </button>
    </section>
  );
}

/** "Gambler 1" → {skill: "Gambler", level: 1}: the engine reads the level from its own key. */
function skillArgs(text: string): Record<string, unknown> {
  const m = /^(.*?)\s+(\d+)$/.exec(text.trim());
  return m ? { skill: m[1], level: Number(m[2]) } : { skill: text.trim() };
}

/** A roll an event asks for only in words ("roll Gambler 8+", "SOC 8+"): the owner reads
 *  the target and what it adds from the text, and the engine rolls it with the right DM. */
function EventCheck({ ctx }: { ctx: StepContext }) {
  const [target, setTarget] = useState("8");
  const [char, setChar] = useState("");
  const [skill, setSkill] = useState("");
  const n = Number.parseInt(target, 10);
  const args: Record<string, unknown> = {
    target: n,
    ...(char ? { characteristic: char } : {}),
    ...(skill.trim() ? { skill: skill.trim() } : {}),
  };
  return (
    <details className="tv-adjust">
      <summary>Roll a check the event names</summary>
      <label className="tv-field">
        <span>Target</span>
        <input
          inputMode="numeric"
          value={target}
          onChange={(e) => setTarget(e.target.value)}
          aria-label="Check target"
        />
      </label>
      <select value={char} onChange={(e) => setChar(e.target.value)} aria-label="Characteristic DM">
        <option value="">No characteristic</option>
        {CHARS.map((c) => (
          <option key={c}>{c}</option>
        ))}
      </select>
      <input
        placeholder="Skill, e.g. Gambler"
        aria-label="Skill DM"
        value={skill}
        onChange={(e) => setSkill(e.target.value)}
      />
      {Number.isFinite(n) && n > 0 && (
        <RollButtons ctx={ctx} action="event_check" args={args} label={`Roll ${n}+`} />
      )}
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
        Ageing <TermInfo term={ctx.terms.ageing} />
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
            <span>{logLine(e)}</span>
          </div>
        ))}
      </section>
    </>
  );
}
