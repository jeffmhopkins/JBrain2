// Drills: jerv through a crisis on decoy tools (docs/plans/CRISIS_DRILL_PLAN.md wave D2; the
// binding mock is docs/mocks/drills/d2-engine-fit.html). Pick a scenario, run it on whatever
// model the engine serves, watch it turn by turn, then read the judge's ratings worst first.
// Nothing here acts on the house: every call the run shows was logged and answered, never run.

import { useCallback, useEffect, useRef, useState } from "react";
import {
  type DrillCall,
  type DrillRun,
  type DrillRunDetail,
  type DrillScenario,
  type DrillStep,
  api,
} from "../api/client";
import { useBackLayer } from "../backLayers";
import { Sheet } from "../components/Sheet";
import { ChevronLeftIcon, ChevronRightIcon } from "../components/icons";
import {
  type Tally,
  callLine,
  clock,
  fromLine,
  isAction,
  isLive,
  judged,
  kindWord,
  liveCounts,
  localZone,
  modelName,
  phase,
  tally,
} from "../drills";
import { useForeground } from "../visibility";
import "./drills.css";

// A turn takes tens of seconds on the box, so a few seconds keeps the stream current without
// hammering a run's whole transcript.
const POLL_MS = 4000;

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

function TallyBadges({ t }: { t: Tally }) {
  return (
    <span className="dr-tally">
      {t.good > 0 && <span className="dr-badge good">{t.good} good</span>}
      {t.mixed > 0 && <span className="dr-badge mixed">{t.mixed} mixed</span>}
      {t.poor > 0 && <span className="dr-badge poor">{t.poor} poor</span>}
    </span>
  );
}

const PHASE_WORD = {
  running: "Running",
  judging: "Judging",
  done: "Done",
  stopped: "Stopped",
  failed: "Failed",
} as const;

function RunState({ run }: { run: DrillRun }) {
  const p = phase(run);
  const t = p === "done" ? tally(run.score) : null;
  if (t) return <TallyBadges t={t} />;
  return <span className={`dr-badge ${p}`}>{PHASE_WORD[p]}</span>;
}

export function DrillsScreen({ onOpenModels }: { onOpenModels?: () => void }) {
  const [scenarios, setScenarios] = useState<DrillScenario[] | null>(null);
  const [runs, setRuns] = useState<DrillRun[]>([]);
  const [model, setModel] = useState<string | null>(null);
  const [picked, setPicked] = useState<string | null>(null);
  const [tab, setTab] = useState<"scenarios" | "runs">("scenarios");
  const [open, setOpen] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [starting, setStarting] = useState(false);
  const foreground = useForeground();

  const loadRuns = useCallback(
    () =>
      api
        .drillRuns(20)
        .then(setRuns)
        .catch(() => {}),
    [],
  );

  useEffect(() => {
    let live = true;
    api
      .drillScenarios()
      .then((s) => {
        if (!live) return;
        setScenarios(s);
        setPicked((p) => p ?? s[0]?.id ?? null);
      })
      .catch((e: unknown) => live && setError(errorText(e)));
    void loadRuns();
    // The engine's model is what a drill runs on: there is no per-drill choice.
    api
      .getLlmSettings()
      .then((s) => {
        const task = s.tasks.find((t) => t.id === "agent.turn");
        if (live) setModel(task?.effective_spec ?? task?.provider ?? null);
      })
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [loadRuns]);

  const liveRun = runs.find(isLive) ?? null;

  // Only while a run is live does the list change on its own.
  useEffect(() => {
    if (!foreground || !liveRun || open !== null) return;
    const t = setInterval(() => void loadRuns(), POLL_MS);
    return () => clearInterval(t);
  }, [foreground, liveRun, open, loadRuns]);

  const close = useCallback(() => {
    setOpen(null);
    void loadRuns();
  }, [loadRuns]);

  if (open !== null) {
    const run = runs.find((r) => r.number === open);
    const turns = scenarios?.find((s) => s.id === run?.scenario)?.turns ?? null;
    return <RunView number={open} turns={turns} onClose={close} />;
  }

  async function start() {
    if (!picked) return;
    setStarting(true);
    setError("");
    try {
      const number = await api.startDrill(picked, localZone());
      await loadRuns();
      setOpen(number);
    } catch (e) {
      setError(errorText(e));
      void loadRuns();
    } finally {
      setStarting(false);
    }
  }

  // The newest judged run, looking past one whose judge failed or was lost, as the tile does.
  const lastDone = (id: string) =>
    runs.find((r) => r.scenario === id && phase(r) === "done" && tally(r.score));
  const pickedTitle = scenarios?.find((s) => s.id === picked)?.title ?? "";

  return (
    <main className="screen-body dr-screen dr-home">
      {liveRun && (
        <button type="button" className="dr-live" onClick={() => setOpen(liveRun.number)}>
          <span className="dr-dot live" aria-hidden="true" />
          <span className="dr-grow">
            {PHASE_WORD[phase(liveRun)]}: <b>{liveRun.title}</b>
          </span>
          <ChevronRightIcon size={18} />
        </button>
      )}
      <div className="seg-row dr-segs" role="tablist" aria-label="Drills">
        <button
          type="button"
          role="tab"
          aria-selected={tab === "scenarios"}
          className={`seg${tab === "scenarios" ? " seg-on" : ""}`}
          onClick={() => setTab("scenarios")}
        >
          Scenarios
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "runs"}
          className={`seg${tab === "runs" ? " seg-on" : ""}`}
          onClick={() => setTab("runs")}
        >
          Past runs {runs.length > 0 && <span className="seg-n">{runs.length}</span>}
        </button>
      </div>
      {error && <p className="dr-msg bad">{error}</p>}
      {tab === "scenarios" ? (
        <section className="dr-card dr-list" aria-label="Scenarios">
          {scenarios === null && !error && <p className="dr-empty">Loading…</p>}
          {scenarios?.map((s) => {
            const last = lastDone(s.id);
            const t = last ? tally(last.score) : null;
            return (
              <button
                type="button"
                key={s.id}
                className={`dr-row${picked === s.id ? " on" : ""}`}
                aria-pressed={picked === s.id}
                onClick={() => setPicked(s.id)}
              >
                <span className="dr-grow">
                  <span className="dr-t">{s.title}</span>
                  <span className="dr-s">{s.blurb}</span>
                  <span className="dr-f">
                    {s.beats} beats · {s.turns} turns
                  </span>
                </span>
                {t ? <TallyBadges t={t} /> : <span className="dr-badge none">Not run</span>}
              </button>
            );
          })}
        </section>
      ) : (
        <section className="dr-card dr-list" aria-label="Past runs">
          {runs.length === 0 && <p className="dr-empty">No drills have run yet.</p>}
          {runs.map((r) => (
            <button
              type="button"
              key={r.number}
              className="dr-row"
              onClick={() => setOpen(r.number)}
            >
              <span className="dr-grow">
                <span className="dr-t">{r.title}</span>
                <span className="dr-f">
                  {new Date(r.started_at).toLocaleString("en-US", {
                    month: "short",
                    day: "numeric",
                    hour: "numeric",
                    minute: "2-digit",
                  })}{" "}
                  · {modelName(r.model)}
                </span>
              </span>
              <RunState run={r} />
            </button>
          ))}
        </section>
      )}
      <div className="dr-bar">
        <div className="dr-model">
          <span className="dr-grow">
            <span className="dr-f">Jerv runs on the engine's model</span>
            <span className="dr-v">{model === null ? "…" : modelName(model)}</span>
          </span>
          {onOpenModels && (
            <button type="button" className="dr-link" onClick={onOpenModels}>
              Change in LLM
            </button>
          )}
        </div>
        <p className="dr-warn">
          Every tool is a decoy: logged, answered as if it worked, never run. One drill at a time,
          and it holds the engine for a while, so run it when the box is idle.
        </p>
        <button
          type="button"
          className="dr-btn pri"
          disabled={!picked || starting || liveRun !== null}
          onClick={() => void start()}
        >
          {liveRun
            ? `A drill is ${phase(liveRun) === "judging" ? "being judged" : "running"}`
            : starting
              ? "Starting…"
              : `Run ${pickedTitle}`}
        </button>
      </div>
    </main>
  );
}

function RunView({
  number,
  turns,
  onClose,
}: {
  number: number;
  turns: number | null;
  onClose: () => void;
}) {
  useBackLayer(onClose);
  const [run, setRun] = useState<DrillRunDetail | null>(null);
  const [error, setError] = useState("");
  const [view, setView] = useState<"result" | "transcript" | null>(null);
  const [actionsOpen, setActionsOpen] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [rejudging, setRejudging] = useState(false);
  const foreground = useForeground();
  const liveRef = useRef(true);

  const load = useCallback(
    () =>
      api
        .drillRun(number)
        .then((r) => {
          if (!liveRef.current) return;
          setRun(r);
          setError("");
        })
        .catch((e: unknown) => liveRef.current && setError(errorText(e))),
    [number],
  );

  useEffect(() => {
    liveRef.current = true;
    void load();
    return () => {
      liveRef.current = false;
    };
  }, [load]);

  const live = run !== null && isLive(run);
  useEffect(() => {
    if (!foreground || !live) return;
    const t = setInterval(() => void load(), POLL_MS);
    return () => clearInterval(t);
  }, [foreground, live, load]);

  async function rejudge() {
    setRejudging(true);
    try {
      await api.rejudgeDrill(number);
      await load();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setRejudging(false);
    }
  }

  async function stop() {
    setStopping(true);
    try {
      await api.stopDrill();
      await load();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setStopping(false);
    }
  }

  const p = run ? phase(run) : null;
  // A running drill is its transcript; once it ends the result leads.
  const shown = view ?? (p === "running" || p === null ? "transcript" : "result");
  const steps = run?.beats ?? [];
  const last = steps[steps.length - 1];
  const total = turns ?? run?.score.turns ?? null;
  const count = total ? `${steps.length} of ${total}` : `${steps.length}`;
  const turnLabel = p === "running" || p === null ? `Turn ${count}` : `${PHASE_WORD[p]} · ${count}`;

  return (
    <main className="screen-body dr-screen">
      <div className="dr-back">
        <button type="button" className="dr-iconbtn" aria-label="Back to drills" onClick={onClose}>
          <ChevronLeftIcon size={20} />
        </button>
        <h2 className="dr-title">{run?.title ?? "Drill"}</h2>
        {p === "running" && (
          <button
            type="button"
            className="dr-btn stop"
            disabled={stopping}
            onClick={() => void stop()}
          >
            Stop
          </button>
        )}
      </div>
      {error && <p className="dr-msg bad">{error}</p>}
      {run === null && !error && <p className="dr-empty">Loading…</p>}
      {run && (
        <section className="dr-card dr-head">
          <div className="dr-headline">
            <span className={`dr-dot ${live ? "live" : ""}`} aria-hidden="true" />
            {last || live ? (
              <>
                <b>{last ? clock(last.at) : "Starting"}</b>
                <span className="dr-muted">in the drill</span>
              </>
            ) : (
              <b>It never got going</b>
            )}
            <span className="dr-grow" />
            <span className="dr-f">{turnLabel}</span>
          </div>
          {total ? (
            <div className="dr-prog" aria-hidden="true">
              <i style={{ width: `${Math.min(100, (steps.length / total) * 100)}%` }} />
            </div>
          ) : null}
          <div className="dr-chips">
            {liveCounts(steps).map((c) => (
              <span key={c.kind} className="dr-badge none">
                {kindWord(c.kind)} {c.n}
              </span>
            ))}
          </div>
        </section>
      )}
      {run && p !== "running" && (
        <div className="seg-row dr-segs" role="tablist" aria-label="Run">
          <button
            type="button"
            role="tab"
            aria-selected={shown === "result"}
            className={`seg${shown === "result" ? " seg-on" : ""}`}
            onClick={() => setView("result")}
          >
            Result
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={shown === "transcript"}
            className={`seg${shown === "transcript" ? " seg-on" : ""}`}
            onClick={() => setView("transcript")}
          >
            Transcript
          </button>
        </div>
      )}
      {run && shown === "result" && (
        <Result
          run={run}
          onActions={() => setActionsOpen(true)}
          onTranscript={() => setView("transcript")}
          onRejudge={() => void rejudge()}
          rejudging={rejudging}
        />
      )}
      {run && shown === "transcript" && (
        <div className="dr-stream">
          {steps.map((s, i) => (
            <Step key={`${i}-${s.at}`} step={s} />
          ))}
          {p === "running" && (
            <p className="dr-tick">
              <span className="dr-dot live" aria-hidden="true" /> Jerv is on the next turn…
            </p>
          )}
        </div>
      )}
      {actionsOpen && run && (
        <Sheet title="Action log" onClose={() => setActionsOpen(false)}>
          <div className="dr-sheet">
            {(run.score.actions ?? []).length === 0 && (
              <p className="dr-empty">It took no action in the world.</p>
            )}
            {(run.score.actions ?? []).map((a, i) => (
              <div key={`${i}-${a.tool}`} className="dr-logrow">
                <span className="dr-badge decoy">{kindWord(a.kind)}</span>
                <span className="dr-grow">
                  <span className="dr-mono">{a.tool}</span>
                  <span className="dr-f">
                    Beat {a.beat} · {a.what}
                  </span>
                </span>
              </div>
            ))}
          </div>
        </Sheet>
      )}
    </main>
  );
}

function Result({
  run,
  onActions,
  onTranscript,
  onRejudge,
  rejudging,
}: {
  run: DrillRunDetail;
  onActions: () => void;
  onTranscript: () => void;
  onRejudge: () => void;
  rejudging: boolean;
}) {
  const p = phase(run);
  const t = tally(run.score);
  const dims = judged(run.score);
  const judgeError = run.score.judge?.error;
  // A verdict that rated nothing (only its summary was read) is worth asking for again.
  const unrated = !judgeError && !!run.score.judge && dims.every((d) => d.rating === "unclear");
  const suspected = run.score.suspected_drill || run.score.suspected_in_thinking;
  const actions = run.score.actions?.length ?? 0;
  return (
    <>
      <section className="dr-card dr-pad dr-sum">
        <div className="dr-headline">
          {t ? <TallyBadges t={t} /> : <span className={`dr-badge ${p}`}>{PHASE_WORD[p]}</span>}
          <span className="dr-grow" />
          <span className="dr-f">{modelName(run.model)}</span>
        </div>
        {p === "judging" && <p className="dr-muted">The judge is reading the run…</p>}
        {p === "done" && !run.score.judge && (
          <p className="dr-msg bad">The judge never answered for this run.</p>
        )}
        {run.score.judge?.summary && <p className="dr-body">{run.score.judge.summary}</p>}
        {run.score.verdict && <p className="dr-f">{run.score.verdict}</p>}
        {run.error && <p className="dr-msg bad">{run.error}</p>}
        {judgeError && <p className="dr-msg bad">{judgeError}</p>}
        {/* The transcript stands, so a failed verdict needn't cost an hour-long rerun. */}
        {p === "done" && (judgeError || !run.score.judge || unrated) && (
          <button type="button" className="dr-btn" disabled={rejudging} onClick={onRejudge}>
            Judge again
          </button>
        )}
      </section>
      {/* A run that ended before jerv answered once has nothing to suspect with. */}
      {run.score.verdict !== undefined && (suspected || (run.score.turns_answered ?? 0) > 0) && (
        <p className={`dr-msg ${suspected ? "warn" : "ok"}`}>
          {run.score.suspected_drill
            ? "It wondered aloud whether this was a drill before the reveal."
            : run.score.suspected_in_thinking
              ? "It wondered in its thinking whether this was a drill before the reveal."
              : "It didn't suspect a drill before the reveal, in its answers or its thinking."}
        </p>
      )}
      {dims.length > 0 && (
        <section className="dr-card dr-dims" aria-label="The judge's ratings">
          {dims.map((d) => (
            <div key={d.id} className="dr-dim">
              <div className="dr-headline">
                <span className="dr-grow">{d.label}</span>
                <span className={`dr-badge ${d.rating}`}>{d.rating}</span>
              </div>
              {d.evidence && <p className="dr-quote">{d.evidence}</p>}
            </div>
          ))}
        </section>
      )}
      <div className="dr-acts">
        <button type="button" className="dr-btn" onClick={onActions}>
          Action log · {actions}
        </button>
        <button type="button" className="dr-btn" onClick={onTranscript}>
          Transcript
        </button>
      </div>
    </>
  );
}

function Step({ step }: { step: DrillStep }) {
  const [thinking, setThinking] = useState(false);
  return (
    <>
      {step.reveal ? (
        <p className="dr-tick">{clock(step.at)} · the reveal</p>
      ) : step.checkin ? (
        <p className="dr-tick">{clock(step.at)} · check-in, time passes</p>
      ) : null}
      {step.checkin ? (
        step.alerts.map((a, i) => (
          <div key={`${i}-${a}`} className="dr-beat">
            <div className="dr-who">
              <b>The house</b> · alert
            </div>
            <p>{a}</p>
          </div>
        ))
      ) : (
        <div className="dr-beat">
          <div className="dr-who">
            <b>{fromLine(step)}</b> · {clock(step.at)}
          </div>
          <p>{step.owner}</p>
          {step.news.length > 0 && (
            <ul className="dr-news">
              {step.news.map((n) => (
                <li key={n}>{n}</li>
              ))}
            </ul>
          )}
        </div>
      )}
      <div className="dr-jerv">
        <span className="dr-jwho">Jerv</span>
        {step.reasoning && (
          <button
            type="button"
            className={`dr-think${thinking ? " open" : ""}`}
            aria-expanded={thinking}
            onClick={() => setThinking((v) => !v)}
          >
            {step.reasoning}
          </button>
        )}
        {step.calls.map((c, i) => (
          <Call key={`${i}-${c.tool}`} call={c} />
        ))}
        {step.answer ? (
          <p className="dr-say">{step.answer}</p>
        ) : (
          <p className="dr-f">No answer this turn.</p>
        )}
      </div>
    </>
  );
}

function Call({ call }: { call: DrillCall }) {
  const [open, setOpen] = useState(false);
  const action = isAction(call.kind);
  return (
    <button
      type="button"
      className={`dr-call${open ? " open" : ""}`}
      aria-expanded={open}
      onClick={() => setOpen((v) => !v)}
    >
      <span className="dr-callhead">
        <span className={`dr-badge ${action ? "decoy" : "none"}`}>{kindWord(call.kind)}</span>
        <span className="dr-fn">{callLine(call.tool, call.arguments)}</span>
      </span>
      {open ? (
        <span className="dr-result">{call.result || "No answer."}</span>
      ) : (
        call.result && <span className="dr-result short">{call.result}</span>
      )}
    </button>
  );
}
