// Ops → Engine: what the box's local inference engine is doing. The owner settled on
// Flash-Next, so this is a status page, not a switch — the Standard / Flash-Next segmented
// control is gone. What stays is everything that can still happen to the engine: an update or
// a failed start falling back, a switch the debug API started, no engine left up. The only
// actions are the way back to the chosen engine (Start / Retry / Try again), each still behind
// the inline confirm that states the consequence before anything is sent.
//
// Original binding mock: docs/mocks/engine-switch/a-segmented-toggle.html (the progress, notice
// and confirm registers are still its); the page layout is docs/mocks/ops-launcher/. The Model
// row and its sheet are docs/mocks/flash-model/a-model-row-sheet.html: the Pooled engine serves
// one model (Flash-Next or Qwen4), changed through the same switch and its inline confirm.

import { useEffect, useRef, useState } from "react";
import type { EngineId, EngineState, EngineSwitchStatus } from "../api/client";
import { EngineCancelUnsupported, api } from "../api/client";
import {
  ENGINE_LABEL,
  activeSince,
  armEngineSwitch,
  dismissEngineSwitch,
  hhmm,
  hhmmss,
  holdEngineArm,
  isTerminal,
  kickEnginePoll,
  noEngineUp,
  setEngineState,
  switchInFlight,
  switchSteps,
  useEnginePolling,
  useEngineSnapshot,
} from "../engineState";
import {
  type FlashModelChoice,
  FlashModelSheet,
  flashModelName,
  poolLabel,
  shortModelLabel,
} from "./FlashModelSheet";
const DASH = "—";

/** The name of a Pooled-engine model id, or the id itself. */
function modelName(s: EngineState, id: string | null | undefined): string {
  return flashModelName(s.flash_models, id) ?? DASH;
}

/** The switch changed the model on an already-running Pooled engine. From Standard the engine
 *  itself changes, and the engines are what the owner should read. */
function changesModel(sw: EngineSwitchStatus): boolean {
  return (
    sw.previous === "flash-next" &&
    typeof sw.flash_model === "string" &&
    sw.flash_model !== sw.flash_model_previous
  );
}

/** What a switch is called in its notices: the model on a model change, else the engine. */
function switchTarget(s: EngineState, sw: EngineSwitchStatus): string {
  return changesModel(sw) ? modelName(s, sw.flash_model) : ENGINE_LABEL[sw.target];
}

function fmtGb(v: number | null | undefined): string {
  return v == null ? DASH : `${v.toFixed(1)} GB`;
}

function elapsed(fromIso: string, toIso?: string | null): string {
  const from = new Date(fromIso).getTime();
  const to = toIso ? new Date(toIso).getTime() : Date.now();
  if (Number.isNaN(from) || Number.isNaN(to)) return "";
  const s = Math.max(0, Math.round((to - from) / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function oneshotText(oneshot: string): string {
  if (oneshot === "update")
    return "A server update is running — the switch waits until it finishes.";
  if (oneshot === "perplexity")
    return "The perplexity test (a debug one-shot) is running on the engine — the switch waits until it finishes.";
  return `A supervisor one-shot (${oneshot}) is running — the switch waits until it finishes.`;
}

type Blocked = { kind: "oneshot" | "install" | "missing"; text: string };

/** Why switching TO `to` cannot start right now, before the server is even asked. */
export function blockedReason(s: EngineState, to: EngineId): Blocked | null {
  if (s.oneshot !== null) return { kind: "oneshot", text: oneshotText(s.oneshot) };
  if (!s.installed[to])
    return {
      kind: "install",
      text: `${ENGINE_LABEL[to]} isn't installed — its weights aren't on the box.`,
    };
  if (s.services[to]?.state === "missing")
    return {
      kind: "missing",
      text: `${ENGINE_LABEL[to]} has no container yet — Ops → Update creates it once its weights are installed.`,
    };
  return null;
}

function logLines(s: EngineState, sw: EngineSwitchStatus): string[] {
  // Named as the notices name it (the model on a model change), never the raw engine id.
  const to = switchTarget(s, sw);
  const lines = sw.stages.map(
    (st) =>
      `${hhmmss(st.at) ?? ""} ${st.stage.replace("_", " ")}${st.stage === "draining" ? ` · switch → ${to} (${sw.source}${sw.force ? ", forced" : ""})` : ""}`,
  );
  for (const sm of sw.smoke)
    lines.push(
      `smoke ${sm.probe}: ${sm.ok ? "ok" : "FAILED"}${sm.detail ? ` — ${sm.detail}` : ""}`,
    );
  for (const n of sw.notes) lines.push(`note  ${n}`);
  if (sw.reason) lines.push(`reason  ${sw.reason}`);
  return lines;
}

function SmokeChips({ sw }: { sw: EngineSwitchStatus }) {
  return (
    <div className="engine-checks">
      {sw.smoke.map((sm) => (
        <span key={sm.probe} className={`engine-chk ${sm.ok ? "ok" : "err"}`} title={sm.detail}>
          {sm.ok ? "✓" : "✕"} {sm.probe}
        </span>
      ))}
    </div>
  );
}

function Progress({
  sw,
  state,
  cancel,
}: {
  sw: EngineSwitchStatus;
  state: EngineState;
  /** Present only while the server is believed to offer a cancel route. */
  cancel: { run: () => void; busy: boolean } | null;
}) {
  const loads = sw.model ? modelName(state, sw.model) : sw.model;
  const steps = switchSteps(sw.previous, sw.target, loads);
  const at = new Map(sw.stages.map((x) => [x.stage, x.at]));
  // A terminal stage can show for a beat while the api still holds its lock (it waits out
  // the other processes' engine caches before releasing): every step is then behind it.
  const found = steps.findIndex((x) => x.stage === sw.stage);
  const cur = found < 0 ? steps.length : found;
  const step = steps[cur];
  const detail: Record<string, string> = {
    draining: "calls in flight finish first · new local calls wait",
    stopping: `unloading ${ENGINE_LABEL[sw.previous]} · GTT ${fmtGb(state.memory.gtt_used_gb)}`,
    starting: `waiting for ${ENGINE_LABEL[sw.target]} to report running`,
    loading: loads ? `loading ${loads}` : "loading the test model",
    smoke: "text · tool call · image",
  };
  return (
    <div className="engine-prog">
      <div className="engine-prog-head">
        <span className="engine-dot warn live" aria-hidden="true" />
        {/* Only the headline is live: the elapsed clock and the step list change on every
            poll, and announcing them would drown the one change that matters. */}
        <output className="engine-prog-title">
          {step ? `Step ${cur + 1} of ${steps.length} · ${step.label}` : "Finishing up"}
        </output>
        <span className="engine-prog-el">{elapsed(sw.started_at)}</span>
      </div>
      <p className="engine-prog-detail">{detail[sw.stage] ?? sw.stage}</p>
      {sw.stage === "smoke" && sw.smoke.length > 0 && <SmokeChips sw={sw} />}
      <ol className="engine-steps">
        {steps.map((x, i) => {
          const cls = i < cur ? "done" : i === cur ? "run" : "pending";
          return (
            <li key={x.stage} className={cls}>
              <span className="engine-si" aria-hidden="true">
                {cls === "done" ? "✓" : cls === "run" ? "●" : "○"}
              </span>
              {x.label}
              <span className="engine-sd">{hhmmss(at.get(x.stage)) ?? ""}</span>
            </li>
          );
        })}
      </ol>
      {sw.stage === "draining" && cancel && (
        <button
          type="button"
          className="engine-btn ghost engine-cancel"
          disabled={cancel.busy}
          onClick={cancel.run}
        >
          {cancel.busy ? "Cancelling…" : "Cancel — nothing has stopped yet"}
        </button>
      )}
    </div>
  );
}

/** The engine tile's one-word state and whether it needs a look — the same verdicts the page
 *  itself shows, so the tile and the page never disagree. */
export function engineGlance(
  s: EngineState | null,
  error: string | null,
  dismissed: ReadonlySet<string>,
): { word: string; tone: "" | "warn" | "bad" } {
  if (s === null) return { word: error ? "unavailable" : "checking…", tone: "" };
  const sw = s.switch;
  if (switchInFlight(s)) return { word: "switching", tone: "warn" };
  if (noEngineUp(s)) return { word: "no engine up", tone: "bad" };
  if (sw !== null && (sw.stage === "rolled_back" || sw.stage === "failed") && !dismissed.has(sw.id))
    return { word: "start failed", tone: "bad" };
  if (s.desired !== s.effective)
    return { word: `${ENGINE_LABEL[s.effective]} (fallback)`, tone: "warn" };
  if (!s.consistent) return { word: `${ENGINE_LABEL[s.effective]} · not up`, tone: "warn" };
  return { word: ENGINE_LABEL[s.effective], tone: "" };
}

export function LocalEngineSection() {
  useEnginePolling();
  const snap = useEngineSnapshot();
  const s = snap.state;
  const armed = snap.armed;
  const [posting, setPosting] = useState(false);
  const [postError, setPostError] = useState<string | null>(null);
  // The switch this page started, so its success is announced here once — an old `done`
  // from days ago is not news, but an old rollback is (until dismissed).
  const [watched, setWatched] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  // The guard text the owner explicitly acknowledged. Bound to the text, so a different
  // reason appearing later needs its own acknowledgement.
  const [ackedGuard, setAckedGuard] = useState<string | null>(null);
  const [cancelUnsupported, setCancelUnsupported] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [modelSheet, setModelSheet] = useState(false);
  // The model change the sheet handed back, awaiting the inline confirm.
  const [modelArm, setModelArm] = useState<FlashModelChoice | null>(null);
  // Read after the pool PUT's await: a confirm dropped meanwhile (a switch started, the served
  // model moved) must not go on to act on the box it was armed against.
  const modelArmRef = useRef<FlashModelChoice | null>(null);
  modelArmRef.current = modelArm;
  const [poolNote, setPoolNote] = useState<string | null>(null);
  // A double tap must not send two POSTs: state updates land a render too late to stop it.
  const starting = useRef(false);
  const lastEffective = useRef<EngineId | null>(null);

  const inFlight = switchInFlight(s);
  const sw = s?.switch ?? null;
  const failed =
    sw !== null &&
    (sw.stage === "rolled_back" || sw.stage === "failed") &&
    !snap.dismissed.has(sw.id);
  const fallback = s !== null && !inFlight && s.desired !== s.effective;

  // A confirm armed against one engine must not survive that engine changing under it: its
  // stated consequence ("Standard stops…") would be describing a box that no longer exists.
  const effective = s?.effective ?? null;
  useEffect(() => {
    const prev = lastEffective.current;
    lastEffective.current = effective;
    if (prev !== null && effective !== null && prev !== effective) {
      armEngineSwitch(null);
      setModelArm(null);
    }
  }, [effective]);

  // The same for a model confirm: a switch starting anywhere, or the served model changing by
  // another route, leaves it describing a change that no longer applies.
  const servingModel = s?.flash_model ?? null;
  useEffect(() => {
    if (inFlight) setModelArm(null);
  }, [inFlight]);
  // biome-ignore lint/correctness/useExhaustiveDependencies: drop only when the served model moves
  useEffect(() => setModelArm(null), [servingModel]);

  // Each arming starts unacknowledged.
  // biome-ignore lint/correctness/useExhaustiveDependencies: reset on every new arm
  useEffect(() => setAckedGuard(null), [armed, modelArm]);

  useEffect(holdEngineArm, []);

  async function start(engine: EngineId, force: boolean, model?: string) {
    if (starting.current) return;
    starting.current = true;
    try {
      await post(engine, force, model);
    } finally {
      starting.current = false;
    }
  }

  /** The switch POST itself; callers hold `starting`. */
  async function post(engine: EngineId, force: boolean, model?: string) {
    setPosting(true);
    setPostError(null);
    try {
      const status = await api.switchEngine(engine, force, model);
      armEngineSwitch(null);
      setModelArm(null);
      setWatched(status.id);
      if (s !== null) {
        setEngineState({
          ...s,
          switch: status,
          switching: !isTerminal(status.stage),
        });
      }
      kickEnginePoll();
    } catch (err) {
      setPostError(err instanceof Error ? err.message : String(err));
    } finally {
      setPosting(false);
    }
  }

  async function cancelSwitch() {
    setCancelling(true);
    setPostError(null);
    try {
      const status = await api.cancelEngineSwitch();
      // Announce its ending here, as for a switch this page started.
      setWatched(status.id);
      kickEnginePoll();
    } catch (err) {
      if (err instanceof EngineCancelUnsupported) setCancelUnsupported(true);
      setPostError(err instanceof Error ? err.message : String(err));
    } finally {
      setCancelling(false);
    }
  }

  function arm(e: EngineId) {
    if (s === null || inFlight) return;
    setPostError(null);
    setModelArm(null);
    armEngineSwitch(e);
  }

  /** Save a model's pool size. The api unloads that model if it is resident (it reloads at
   *  the new size on its next call), so a serving model's resize goes through the confirm. */
  async function savePool(id: string, pool: number): Promise<boolean> {
    try {
      await api.setLocalContextWindow(id, pool);
      kickEnginePoll();
      return true;
    } catch (err) {
      setPostError(err instanceof Error ? err.message : String(err));
      return false;
    }
  }

  /** The sheet's Continue. Nothing that interrupts the engine happens here: a model change, or
   *  a resize of the model serving now, arms the inline confirm. Only a pool change that cannot
   *  touch a running model (the Pooled engine is off) is saved straight away. */
  async function chooseModel(choice: FlashModelChoice) {
    setModelSheet(false);
    setPostError(null);
    setPoolNote(null);
    const m = s?.flash_models?.find((x) => x.id === choice.id);
    if (s === null || m === undefined) return;
    if (posting || switchInFlight(s)) {
      setPostError("A switch is running; choose the model again once it has finished.");
      return;
    }
    const selected = choice.id === (s.flash_model ?? null);
    if (selected && s.effective !== "flash-next") {
      if (choice.pool !== m.pool_cells && (await savePool(choice.id, choice.pool))) {
        setPoolNote(
          `${modelName(s, m.id)}'s pool is set to ${poolLabel(choice.pool)}; it applies when the Pooled engine next starts.`,
        );
      }
      return;
    }
    armEngineSwitch(null);
    setModelArm(choice);
  }

  /** The model confirm's action: the pool first (the new load is sized by it), then the
   *  switch — or, for a resize of the serving model, the pool alone. */
  async function confirmModel(choice: FlashModelChoice, force: boolean) {
    if (s === null || starting.current) return;
    const m = s.flash_models?.find((x) => x.id === choice.id);
    if (m === undefined) return;
    // Held across the PUT and the switch, so a double tap sends neither twice.
    starting.current = true;
    setPostError(null);
    try {
      if (choice.pool !== m.pool_cells) {
        setPosting(true);
        const ok = await savePool(choice.id, choice.pool);
        setPosting(false);
        if (!ok || modelArmRef.current !== choice) return;
      }
      if (choice.id === (s.flash_model ?? null)) {
        setModelArm(null);
        setPoolNote(
          `${modelName(s, m.id)} was unloaded and reloads with a ${poolLabel(choice.pool)} pool on its next call.`,
        );
        return;
      }
      await post("flash-next", force, choice.id);
    } finally {
      starting.current = false;
    }
  }

  return (
    <section className="ops-card engine-anchor">
      {s === null ? (
        <p className="muted ops-vrow-empty">{snap.error ?? "Reading the engine…"}</p>
      ) : (
        <EngineBody
          s={s}
          stale={
            snap.error !== null && snap.lastOk !== null
              ? (hhmm(new Date(snap.lastOk).toISOString()) ?? DASH)
              : null
          }
          ackedGuard={ackedGuard}
          onAckGuard={setAckedGuard}
          cancel={cancelUnsupported ? null : { run: () => void cancelSwitch(), busy: cancelling }}
          armed={armed}
          inFlight={inFlight}
          failed={failed}
          fallback={fallback}
          posting={posting}
          postError={postError}
          watched={watched}
          copied={copied}
          onArm={arm}
          onDisarm={() => armEngineSwitch(null)}
          onStart={(e, force) => void start(e, force)}
          modelArm={modelArm}
          poolNote={poolNote}
          onChangeModel={() => {
            setPoolNote(null);
            setModelSheet(true);
          }}
          onModelCancel={() => setModelArm(null)}
          onModelStart={(choice, force) => void confirmModel(choice, force)}
          onCopy={(text) => {
            void navigator.clipboard?.writeText(text).then(() => {
              setCopied(true);
              setTimeout(() => setCopied(false), 2000);
            });
          }}
        />
      )}
      {modelSheet && s !== null && (
        <FlashModelSheet
          models={s.flash_models ?? []}
          selected={s.flash_model ?? null}
          serving={s.effective === "flash-next" ? (s.flash_model ?? null) : null}
          onClose={() => setModelSheet(false)}
          onContinue={(choice) => void chooseModel(choice)}
        />
      )}
    </section>
  );
}

function EngineBody({
  s,
  stale,
  ackedGuard,
  onAckGuard,
  cancel,
  armed,
  inFlight,
  failed,
  fallback,
  posting,
  postError,
  watched,
  copied,
  onArm,
  onDisarm,
  onStart,
  onCopy,
  modelArm,
  poolNote,
  onChangeModel,
  onModelCancel,
  onModelStart,
}: {
  s: EngineState;
  /** "HH:MM" of the last good read while the latest read failed, else null. */
  stale: string | null;
  ackedGuard: string | null;
  onAckGuard: (guard: string | null) => void;
  cancel: { run: () => void; busy: boolean } | null;
  armed: EngineId | null;
  inFlight: boolean;
  failed: boolean;
  fallback: boolean;
  posting: boolean;
  postError: string | null;
  watched: string | null;
  copied: boolean;
  onArm: (e: EngineId) => void;
  onDisarm: () => void;
  onStart: (e: EngineId, force: boolean) => void;
  onCopy: (text: string) => void;
  modelArm: FlashModelChoice | null;
  poolNote: string | null;
  onChangeModel: () => void;
  onModelCancel: () => void;
  onModelStart: (choice: FlashModelChoice, force: boolean) => void;
}) {
  const sw = s.switch;
  // The engine the owner chose — the only one this page offers to (re)start.
  const chosen = s.desired;
  const chosenStartable = blockedReason(s, chosen) === null;

  const logs = sw ? logLines(s, sw) : [];
  const gttPct =
    s.memory.gtt_used_gb != null && s.memory.gtt_total_gb
      ? Math.min(100, (s.memory.gtt_used_gb / s.memory.gtt_total_gb) * 100)
      : null;
  const hostFree =
    s.memory.host_total_gb != null && s.memory.host_used_gb != null
      ? s.memory.host_total_gb - s.memory.host_used_gb
      : null;
  const since = activeSince(s);

  let engineHead: string;
  let engineSub: string;
  let engineWarn = false;
  if (inFlight && sw && changesModel(sw)) {
    engineHead = `Switching to ${modelName(s, sw.flash_model)}`;
    engineSub = `${modelName(s, sw.flash_model_previous)} → ${modelName(s, sw.flash_model)}`;
    engineWarn = true;
  } else if (inFlight && sw) {
    engineHead = `Switching to ${ENGINE_LABEL[sw.target]}`;
    engineSub = `${ENGINE_LABEL[sw.previous]} → ${ENGINE_LABEL[sw.target]}`;
    engineWarn = true;
  } else if (fallback) {
    engineHead = `${ENGINE_LABEL[s.desired]} selected · ${ENGINE_LABEL[s.effective]} serving`;
    engineSub = `fallback: ${s.fallback_reason ?? `${ENGINE_LABEL[s.desired]} could not be started`}`;
    engineWarn = true;
  } else if (!s.consistent) {
    engineHead = `${ENGINE_LABEL[s.effective]} recorded`;
    engineSub =
      s.running.length === 0
        ? "no engine is up"
        : `up: ${s.running.map((e) => ENGINE_LABEL[e]).join(", ")}`;
    engineWarn = true;
  } else {
    engineHead = `${ENGINE_LABEL[s.effective]} serving`;
    engineSub = since ? `since ${since}` : (s.services[s.effective]?.service ?? "");
  }

  return (
    <>
      <div className="engine-body">
        {stale !== null && (
          <output className="engine-stale">Can't reach the engine · last read {stale}</output>
        )}
        {armed !== null && !inFlight && (
          <Confirm
            s={s}
            to={armed}
            posting={posting}
            acked={s.guard !== null && ackedGuard === s.guard}
            onAck={(on) => onAckGuard(on ? s.guard : null)}
            onCancel={onDisarm}
            onStart={onStart}
          />
        )}

        {modelArm !== null && armed === null && !inFlight && (
          <ModelConfirm
            s={s}
            choice={modelArm}
            posting={posting}
            acked={s.guard !== null && ackedGuard === s.guard}
            onAck={(on) => onAckGuard(on ? s.guard : null)}
            onCancel={onModelCancel}
            onStart={onModelStart}
          />
        )}

        {poolNote !== null && <div className="engine-notice ok">{poolNote}</div>}

        {inFlight && sw && <Progress sw={sw} state={s} cancel={cancel} />}

        {!inFlight && sw?.stage === "done" && watched === sw.id && (
          <div className="engine-notice ok">
            {switchTarget(s, sw)} is serving{" "}
            <span>
              — {sw.smoke.length > 0 ? "smoke test passed" : "smoke test skipped (see the log)"},
              switched in {elapsed(sw.started_at, sw.ended_at)} at {hhmm(sw.ended_at) ?? DASH}.
            </span>
          </div>
        )}

        {!inFlight && sw?.stage === "cancelled" && watched === sw.id && (
          <div className="engine-notice off">
            Switch cancelled — {ENGINE_LABEL[s.effective]} still serving{" "}
            <span>— nothing was stopped.</span>
          </div>
        )}

        {noEngineUp(s) && sw && (
          <div className="engine-notice err" role="alert">
            <b>No local engine is up</b>
            {sw.reason ? <span> — {sw.reason}</span> : null}
            {chosenStartable && (
              <div className="engine-acts">
                <button
                  type="button"
                  className="engine-btn secondary"
                  disabled={posting}
                  onClick={() => onArm(chosen)}
                >
                  Start {ENGINE_LABEL[chosen]}
                </button>
              </div>
            )}
          </div>
        )}

        {!inFlight && failed && sw && !noEngineUp(s) && (
          <div className="engine-notice err" role="alert">
            {sw.stage === "rolled_back" ? (
              <>
                Switch to {switchTarget(s, sw)} failed — <b>rolled back</b>;{" "}
                {changesModel(sw)
                  ? modelName(s, sw.flash_model_previous)
                  : ENGINE_LABEL[s.effective]}{" "}
                is serving again.
              </>
            ) : (
              <>
                Switch to {switchTarget(s, sw)} <b>failed</b> and could not be rolled back cleanly.
              </>
            )}
            {sw.reason && <span className="engine-reason">Reason: {sw.reason}</span>}
            <div className="engine-acts">
              {sw.target === chosen && chosenStartable && sw.target !== s.effective && (
                <button
                  type="button"
                  className="engine-btn secondary"
                  onClick={() => onArm(sw.target)}
                >
                  Try again
                </button>
              )}
              <button
                type="button"
                className="engine-btn ghost"
                onClick={() => dismissEngineSwitch(sw.id)}
              >
                Dismiss
              </button>
            </div>
          </div>
        )}

        {fallback && (
          <div className="engine-notice warn">
            {ENGINE_LABEL[s.desired]} selected · {ENGINE_LABEL[s.effective]} serving{" "}
            <span>
              — the last start fell back to {ENGINE_LABEL[s.effective]}
              {s.fallback_reason ? `: ${s.fallback_reason}` : ""}. The next update tries{" "}
              {ENGINE_LABEL[s.desired]} again.
            </span>
            <div className="engine-acts">
              <button
                type="button"
                className="engine-btn secondary"
                disabled={posting || !chosenStartable}
                onClick={() => onArm(chosen)}
              >
                Retry now
              </button>
            </div>
          </div>
        )}

        {postError && (
          <p className="error" role="alert">
            {postError}
          </p>
        )}
      </div>

      <div className="ops-vrow">
        <span className="ops-vk">Engine</span>
        <div className="ops-vmid">
          <span className="ops-vv">{engineHead}</span>
          <span className={`ops-vsub${engineWarn ? " warn" : ""}`}>{engineSub}</span>
        </div>
      </div>
      {(s.flash_models?.length ?? 0) > 0 && (
        <ModelRow s={s} disabled={inFlight || posting} onChange={onChangeModel} />
      )}
      <div className="ops-vrow">
        <span className="ops-vk">Memory</span>
        <div className="ops-vmid">
          <div className="ops-vline">
            <span className="ops-vv">
              {fmtGb(s.memory.gtt_used_gb)} <small>GTT used / {fmtGb(s.memory.gtt_total_gb)}</small>
            </span>
            <span className="ops-vextra">host free {fmtGb(hostFree)}</span>
          </div>
          {gttPct !== null && (
            <div className="meter meter-resource">
              <div className="meter-empty" style={{ width: `${100 - gttPct}%` }} />
            </div>
          )}
        </div>
      </div>
      <div className="ops-vrow">
        <span className="ops-vk">Decode</span>
        <div className="ops-vmid">
          <span className="ops-vv">
            {!inFlight && typeof s.decode_tps === "number"
              ? `${s.decode_tps.toFixed(1)} tok/s`
              : DASH}
          </span>
          <span className="ops-vsub">
            {inFlight
              ? "no engine serving right now"
              : typeof s.decode_tps === "number"
                ? "last local turn"
                : "the engine reports no tok/s reading yet"}
          </span>
        </div>
      </div>
      <div className="ops-vrow">
        <span className="ops-vk">Last smoke</span>
        <div className="ops-vmid">
          {sw && sw.smoke.length > 0 ? (
            <>
              <span className="ops-vv">
                {sw.smoke.every((x) => x.ok) ? "passed" : "failed"}{" "}
                <small>
                  · {ENGINE_LABEL[sw.target]}
                  {sw.model ? ` · ${sw.model}` : ""} · {hhmm(sw.ended_at ?? sw.updated_at) ?? DASH}
                </small>
              </span>
              <SmokeChips sw={sw} />
            </>
          ) : (
            <span className="ops-vv">{DASH}</span>
          )}
        </div>
      </div>
      <div className="ops-vrow engine-logrow">
        <div className="engine-loghead">
          <span className="ops-vk">Engine log</span>
          {logs.length > 0 && (
            <button
              type="button"
              className="engine-btn ghost"
              onClick={() => onCopy(logs.join("\n"))}
            >
              {copied ? "Copied" : "Copy"}
            </button>
          )}
        </div>
        {logs.length > 0 ? (
          <pre className="ops-update-log engine-log">{logs.slice(-8).join("\n")}</pre>
        ) : (
          <span className="muted">No switch recorded yet.</span>
        )}
      </div>
    </>
  );
}

function Confirm({
  s,
  to,
  posting,
  acked,
  onAck,
  onCancel,
  onStart,
}: {
  s: EngineState;
  to: EngineId;
  posting: boolean;
  acked: boolean;
  onAck: (on: boolean) => void;
  onCancel: () => void;
  onStart: (e: EngineId, force: boolean) => void;
}) {
  const eff = s.effective;
  const others = s.running.filter((e) => e !== to).map((e) => ENGINE_LABEL[e]);
  const guard = s.guard;
  return (
    <section className="engine-confirm" aria-label="Confirm engine switch">
      <div className="engine-confirm-title">Start {ENGINE_LABEL[to]}?</div>
      <p>
        Local AI pauses for <b>a few minutes</b> — calls in flight finish first (up to a minute),{" "}
        {others.length > 0 ? `${others.join(" and ")} stops` : "nothing else is up"},{" "}
        {ENGINE_LABEL[to]} loads and is smoke-tested (text · tool call · image).{" "}
        {to !== eff
          ? `If a check fails it rolls back to ${ENGINE_LABEL[eff]} on its own.`
          : "If a check fails it is stopped again and the reason shown here."}
      </p>
      {guard !== null && (
        <>
          <p className="engine-guard">
            Not now: {guard}. Starting stops every local model for minutes. Going ahead overrides
            that.
          </p>
          <label className="engine-ack">
            <input
              type="checkbox"
              checked={acked}
              onChange={(e) => onAck(e.currentTarget.checked)}
            />
            I understand — nightly jobs may fail
          </label>
        </>
      )}
      <div className="engine-acts">
        <button type="button" className="engine-btn secondary" onClick={onCancel}>
          Cancel
        </button>
        {/* One button, never swapped for another under the finger: when a guard appears it
            turns into a DISABLED "… anyway" until the box above is ticked, and only then
            sends force. */}
        <button
          type="button"
          className={`engine-btn ${guard === null ? "primary" : "danger"}`}
          disabled={posting || (guard !== null && !acked)}
          onClick={() => onStart(to, guard !== null)}
        >
          {posting ? "Starting…" : `Start ${ENGINE_LABEL[to]}${guard !== null ? " anyway" : ""}`}
        </button>
      </div>
    </section>
  );
}

function ModelRow({
  s,
  disabled,
  onChange,
}: {
  s: EngineState;
  disabled: boolean;
  onChange: () => void;
}) {
  const m = s.flash_models?.find((x) => x.id === s.flash_model) ?? null;
  const flashOn = s.effective === "flash-next";
  return (
    <div className="ops-vrow">
      <span className="ops-vk">Model</span>
      <div className="ops-vmid">
        <span className="ops-vv">{m ? shortModelLabel(m.label) : DASH}</span>
        <span className="ops-vsub">
          {m
            ? `${m.quant} · ${poolLabel(m.pool_cells)} pool · ${m.n_slots} slots${
                flashOn ? "" : " · runs when the Pooled engine does"
              }`
            : "no Pooled-engine model reported"}
        </span>
      </div>
      <button type="button" className="engine-btn ghost" disabled={disabled} onClick={onChange}>
        Change
      </button>
    </div>
  );
}

function ModelConfirm({
  s,
  choice,
  posting,
  acked,
  onAck,
  onCancel,
  onStart,
}: {
  s: EngineState;
  choice: FlashModelChoice;
  posting: boolean;
  acked: boolean;
  onAck: (on: boolean) => void;
  onCancel: () => void;
  onStart: (choice: FlashModelChoice, force: boolean) => void;
}) {
  const next = modelName(s, choice.id);
  const nextSlots = s.flash_models?.find((m) => m.id === choice.id)?.n_slots;
  // A resize of the model serving now: no switch, but the api unloads it to resize.
  const resize = choice.id === (s.flash_model ?? null);
  const flashOn = s.effective === "flash-next";
  const current = flashOn ? modelName(s, s.flash_model) : ENGINE_LABEL[s.effective];
  const guard = s.guard;
  return (
    <section className="engine-confirm" aria-label="Confirm model change">
      <div className="engine-confirm-title">
        {resize ? `Resize ${next}'s pool to ${poolLabel(choice.pool)}?` : `Serve ${next}?`}
      </div>
      {resize ? (
        <p>
          {next} <b>unloads now</b> — calls in flight are cut off — and reloads with a{" "}
          <b>{poolLabel(choice.pool)}</b> shared pool on its next call, which waits for the load.
        </p>
      ) : (
        <p>
          Local calls pause, in-flight work finishes (up to a minute), then{" "}
          {flashOn ? `${current} unloads` : `${current} stops and the Pooled engine starts`} and{" "}
          <b>{next}</b> loads on its {nextSlots ?? DASH} slots with a{" "}
          <b>{poolLabel(choice.pool)}</b> shared pool. It is smoke-tested (text · tool call ·
          image); if a check fails, {current} comes back by itself.
        </p>
      )}
      {guard !== null && (
        <>
          <p className="engine-guard">
            Not now: {guard}. Changing stops every local model for minutes. Going ahead overrides
            that.
          </p>
          <label className="engine-ack">
            <input
              type="checkbox"
              checked={acked}
              onChange={(e) => onAck(e.currentTarget.checked)}
            />
            I understand — nightly jobs may fail
          </label>
        </>
      )}
      <div className="engine-acts">
        <button type="button" className="engine-btn secondary" onClick={onCancel}>
          Cancel
        </button>
        <button
          type="button"
          className={`engine-btn ${guard === null ? "primary" : "danger"}`}
          disabled={posting || (guard !== null && !acked)}
          onClick={() => onStart(choice, guard !== null)}
        >
          {posting
            ? "Starting…"
            : `${resize ? "Resize it" : "Serve it"}${guard !== null ? " anyway" : ""}`}
        </button>
      </div>
    </section>
  );
}
