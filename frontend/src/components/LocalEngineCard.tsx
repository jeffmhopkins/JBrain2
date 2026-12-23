// Ops → Engine: what Gufo, the box's local inference engine, is doing, and the one place to
// change what it serves. The Engine row names its model, pool and K/V type, and its Change opens
// the engine Sheet (binding mock docs/mocks/engine-three/c-engine-sheet.html, the owner's pick of
// 2026-12-18, now Gufo's alone). Whatever the Sheet picks, the page arms an inline confirm that
// states the consequence before anything is sent; starting Gufo again after a failed start goes
// through the same register.
//
// Original binding mock: docs/mocks/engine-switch/a-segmented-toggle.html (the progress, notice
// and confirm registers are still its); the page layout is docs/mocks/ops-launcher/. The model
// list is docs/mocks/flash-model/a-model-row-sheet.html, inside the Sheet.

import { type ReactNode, useEffect, useRef, useState } from "react";
import type { EngineId, EngineState, EngineSwitchStatus } from "../api/client";
import { EngineCancelUnsupported, api } from "../api/client";
import {
  activeSince,
  armEngineSwitch,
  dismissEngineSwitch,
  engineLabel,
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
  type EngineChoice,
  EngineSheet,
  choiceChanges,
  gbText,
  gufoModel,
  memoryGb,
} from "./EngineSheet";
import { gufoModelName, poolLabel } from "./GufoModelOptions";
const DASH = "—";

/** The name of a Gufo model id, or the id itself. */
function modelName(s: EngineState, id: string | null | undefined): string {
  return gufoModelName(s.gufo_models, id) ?? DASH;
}

/** The switch changed Gufo's model, rather than starting it again on the same one. */
function changesModel(sw: EngineSwitchStatus): boolean {
  return (
    sw.previous === sw.target &&
    typeof sw.flash_model === "string" &&
    sw.flash_model !== sw.flash_model_previous
  );
}

/** What a switch is called in its notices: the model on a model change, else the engine. */
function switchTarget(s: EngineState, sw: EngineSwitchStatus): string {
  return changesModel(sw) ? modelName(s, sw.flash_model) : engineLabel(sw.target);
}

/** What serves after a switch that did not land: the model it left on a model change, else the
 *  engine. */
function switchCurrent(s: EngineState, sw: EngineSwitchStatus): string {
  return changesModel(sw) ? modelName(s, sw.flash_model_previous) : engineLabel(s.effective);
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
    return "A server update is running — the change waits until it finishes.";
  return `A supervisor one-shot (${oneshot}) is running — the change waits until it finishes.`;
}

type Blocked = { kind: "oneshot" | "install" | "missing"; text: string };

/** Why (re)starting Gufo cannot begin right now, before the server is even asked. */
export function blockedReason(s: EngineState, to: EngineId = "gufo"): Blocked | null {
  if (s.oneshot !== null) return { kind: "oneshot", text: oneshotText(s.oneshot) };
  if (!s.installed[to])
    return {
      kind: "install",
      text: `${engineLabel(to)} isn't installed — its weights aren't on the box.`,
    };
  if (s.services[to]?.state === "missing")
    return {
      kind: "missing",
      text: `${engineLabel(to)} has no container yet — Ops → Update creates it once its weights are installed.`,
    };
  return null;
}

/** Why a Sheet choice cannot be carried out now: any change at all while a one-shot runs (a
 *  settings PUT re-stamps the gateway mid-update). */
function choiceBlocked(s: EngineState): Blocked | null {
  return s.oneshot !== null ? blockedReason(s) : null;
}

function errText(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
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
  const steps = switchSteps(loads);
  const at = new Map(sw.stages.map((x) => [x.stage, x.at]));
  // A terminal stage can show for a beat while the api still holds its lock (it waits out
  // the other processes' engine caches before releasing): every step is then behind it.
  const found = steps.findIndex((x) => x.stage === sw.stage);
  const cur = found < 0 ? steps.length : found;
  const step = steps[cur];
  const detail: Record<string, string> = {
    draining: "calls in flight finish first · new local calls wait",
    stopping: `unloading ${engineLabel(sw.previous)} · GTT ${fmtGb(state.memory.gtt_used_gb)}`,
    starting: `waiting for ${engineLabel(sw.target)} to report running`,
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
  if (switchInFlight(s)) return { word: "changing", tone: "warn" };
  if (noEngineUp(s)) return { word: "no engine up", tone: "bad" };
  if (sw !== null && (sw.stage === "rolled_back" || sw.stage === "failed") && !dismissed.has(sw.id))
    return { word: "start failed", tone: "bad" };
  if (!s.consistent) return { word: `${engineLabel(s.effective)} · not up`, tone: "warn" };
  return { word: engineLabel(s.effective), tone: "" };
}

/** Ops → Engine's section. `compact` is the LLM Settings Engine card's: the engine, its
 * Change and the memory bar, without Ops's decode, smoke and log rows. */
export function LocalEngineSection({ compact = false }: { compact?: boolean } = {}) {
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
  // reason appearing later needs its own acknowledgment.
  const [ackedGuard, setAckedGuard] = useState<string | null>(null);
  const [cancelUnsupported, setCancelUnsupported] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [sheet, setSheet] = useState(false);
  // The change the Sheet handed back, awaiting the inline confirm.
  const [choiceArm, setChoiceArm] = useState<EngineChoice | null>(null);
  // Read after a settings PUT's await: a confirm dropped meanwhile (a switch started, the served
  // model moved) must not go on to act on the box it was armed against.
  const choiceArmRef = useRef<EngineChoice | null>(null);
  choiceArmRef.current = choiceArm;
  const [note, setNote] = useState<string | null>(null);
  // A double tap must not send two POSTs: state updates land a render too late to stop it.
  const starting = useRef(false);

  const inFlight = switchInFlight(s);
  const sw = s?.switch ?? null;
  const failed =
    sw !== null &&
    (sw.stage === "rolled_back" || sw.stage === "failed") &&
    !snap.dismissed.has(sw.id);

  // A Sheet confirm describes the box it was armed against: a switch starting anywhere, or the
  // served model changing by another route, leaves it describing a change that no longer applies.
  const servingModel = s?.gufo_model ?? "";
  useEffect(() => {
    if (inFlight) setChoiceArm(null);
  }, [inFlight]);
  // biome-ignore lint/correctness/useExhaustiveDependencies: drop only when the served model moves
  useEffect(() => setChoiceArm(null), [servingModel]);
  // A resize or K/V confirm states the memory before and after; a pool or K/V set by another
  // route makes that stale. This page's own PUTs (`savingOwn`) are the change the confirm is
  // carrying out.
  const gufoNow = s === null ? null : gufoModel(s);
  const gufoPool = gufoNow?.pool_cells ?? null;
  const gufoKv = gufoNow?.kv_type ?? null;
  const gufoRam = gufoNow?.cache_ram_gb ?? null;
  const savingOwn = useRef(false);
  // biome-ignore lint/correctness/useExhaustiveDependencies: drop only when those settings move
  useEffect(() => {
    if (savingOwn.current) return;
    setChoiceArm(null);
  }, [gufoPool, gufoKv, gufoRam]);

  // Each arming starts unacknowledged.
  // biome-ignore lint/correctness/useExhaustiveDependencies: reset on every new arm
  useEffect(() => setAckedGuard(null), [armed, choiceArm]);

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
      setChoiceArm(null);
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
    setChoiceArm(null);
    armEngineSwitch(e);
  }

  /** Save a model's pool size. The api unloads that model if it is resident (it reloads at
   *  the new size on its next call), so a serving model's resize goes through the confirm.
   *  Returns the error's text, or null once saved. */
  async function savePool(id: string, pool: number): Promise<string | null> {
    try {
      await api.setLocalContextWindow(id, pool);
      kickEnginePoll();
      return null;
    } catch (err) {
      return errText(err);
    }
  }

  /** Save a model's K/V cache type; like a resize, the api unloads it if it is resident. */
  async function saveKv(id: string, kv: string | null): Promise<string | null> {
    try {
      await api.setLocalKvType(id, kv);
      kickEnginePoll();
      return null;
    } catch (err) {
      return errText(err);
    }
  }

  /** Save a model's memory for chat checkpoints; the api unloads it if it is resident. */
  async function saveRam(id: string, gb: number): Promise<string | null> {
    try {
      await api.setLocalCacheRam(id, gb);
      kickEnginePoll();
      return null;
    } catch (err) {
      return errText(err);
    }
  }

  /** The Sheet's Continue. Nothing that interrupts the engine happens here: a model change, a
   *  resize or a K/V change arms the inline confirm. */
  function chooseEngine(choice: EngineChoice) {
    setSheet(false);
    setPostError(null);
    setNote(null);
    if (s === null || !choiceChanges(s, choice)) return;
    if (posting || starting.current || switchInFlight(s)) {
      setPostError("A change is running; choose again once it has finished.");
      return;
    }
    const why = choiceBlocked(s);
    if (why !== null) {
      setPostError(why.text);
      return;
    }
    armEngineSwitch(null);
    setChoiceArm(choice);
  }

  /** The Sheet confirm's action: the K/V and pool first (a new model's load is sized by them),
   *  then the model switch — or, for a resize or K/V change alone, the setting, which unloads
   *  what serves. */
  async function confirmChoice(choice: EngineChoice, force: boolean) {
    if (s === null || starting.current) return;
    setPostError(null);
    // Armed against a box that has since come to match it: there is nothing to unload.
    if (!choiceChanges(s, choice)) {
      setChoiceArm(null);
      return;
    }
    const why = choiceBlocked(s);
    if (why !== null) {
      setPostError(why.text);
      return;
    }
    const g = s.gufo_models?.find((x) => x.id === choice.id);
    if (g === undefined) return;
    // Held across the PUTs and the switch, so a double tap sends neither twice.
    starting.current = true;
    try {
      setPosting(true);
      savingOwn.current = true;
      try {
        // What already landed and unloaded Gufo: said when a later save fails, or a retry
        // repeats a change that took.
        const landed: string[] = [];
        if (choice.kv !== (g.kv_type ?? null)) {
          const err = await saveKv(choice.id, choice.kv);
          if (err !== null) {
            setPostError(err);
            return;
          }
          landed.push(`K/V set to ${choice.kv ?? "its default"}`);
          if (choiceArmRef.current !== choice) return;
        }
        if (choice.ram !== null && choice.ram !== (g.cache_ram_gb ?? null)) {
          const err = await saveRam(choice.id, choice.ram);
          if (err !== null) {
            setChoiceArm(null);
            setPostError(
              landed.length > 0
                ? `${landed.join(", ")} (Gufo unloaded); the chat checkpoint change failed: ${err}`
                : err,
            );
            return;
          }
          landed.push(`chat checkpoints set to ${ramText(choice.ram)}`);
          if (choiceArmRef.current !== choice) return;
        }
        if (choice.pool !== g.pool_cells) {
          const err = await savePool(choice.id, choice.pool);
          if (err !== null) {
            setChoiceArm(null);
            setPostError(
              landed.length > 0
                ? `${landed.join(", ")} (Gufo unloaded); the pool change failed: ${err}`
                : err,
            );
            return;
          }
          if (choiceArmRef.current !== choice) return;
        }
        // Another model: its settings are saved, so the switch's load is sized by them.
        if (choice.id !== gufoModel(s)?.id) {
          savingOwn.current = false;
          setPosting(false);
          await post("gufo", force, choice.id);
          return;
        }
        setChoiceArm(null);
      } finally {
        savingOwn.current = false;
        setPosting(false);
      }
      setNote(
        `Gufo was unloaded and reloads at ${poolLabel(choice.pool)}${choice.kv ? ` · ${choice.kv}` : ""} on its next call.`,
      );
    } finally {
      starting.current = false;
    }
  }

  return (
    <section className={compact ? "engine-anchor engine-compact" : "ops-card engine-anchor"}>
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
          posting={posting}
          postError={postError}
          compact={compact}
          watched={watched}
          copied={copied}
          onArm={arm}
          onDisarm={() => armEngineSwitch(null)}
          onStart={(e, force) => void start(e, force)}
          choiceArm={choiceArm}
          note={note}
          onChange={() => {
            setNote(null);
            setSheet(true);
          }}
          onChoiceCancel={() => setChoiceArm(null)}
          onChoiceStart={(choice, force) => void confirmChoice(choice, force)}
          onCopy={(text) => {
            void navigator.clipboard?.writeText(text).then(() => {
              setCopied(true);
              setTimeout(() => setCopied(false), 2000);
            });
          }}
        />
      )}
      {sheet && s !== null && (
        <EngineSheet
          s={s}
          blocked={blockedReason(s)}
          onClose={() => setSheet(false)}
          onContinue={chooseEngine}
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
  posting,
  postError,
  compact,
  watched,
  copied,
  onArm,
  onDisarm,
  onStart,
  onCopy,
  choiceArm,
  note,
  onChange,
  onChoiceCancel,
  onChoiceStart,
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
  posting: boolean;
  postError: string | null;
  compact: boolean;
  watched: string | null;
  copied: boolean;
  onArm: (e: EngineId) => void;
  onDisarm: () => void;
  onStart: (e: EngineId, force: boolean) => void;
  onCopy: (text: string) => void;
  choiceArm: EngineChoice | null;
  note: string | null;
  onChange: () => void;
  onChoiceCancel: () => void;
  onChoiceStart: (choice: EngineChoice, force: boolean) => void;
}) {
  const sw = s.switch;
  // Gufo is the only engine this page offers to (re)start.
  const chosen: EngineId = "gufo";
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
    engineHead = `Changing to ${modelName(s, sw.flash_model)}`;
    engineSub = `${modelName(s, sw.flash_model_previous)} → ${modelName(s, sw.flash_model)}`;
    engineWarn = true;
  } else if (inFlight && sw) {
    engineHead = `Starting ${engineLabel(sw.target)}`;
    engineSub = sw.model ? modelName(s, sw.model) : "local calls wait until it is up";
    engineWarn = true;
  } else if (!s.consistent) {
    engineHead = `${engineLabel(s.effective)} recorded`;
    engineSub =
      s.running.length === 0
        ? "no engine is up"
        : `up: ${s.running.map((e) => engineLabel(e)).join(", ")}`;
    engineWarn = true;
  } else {
    const serves = servingShape(s);
    engineHead = serves
      ? `${engineLabel(s.effective)} · ${serves.what}`
      : `${engineLabel(s.effective)} serving`;
    const when = since ? `${serves ? "serving " : ""}since ${since}` : null;
    engineSub =
      [serves?.count, when].filter(Boolean).join(" · ") || (s.services[s.effective]?.service ?? "");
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

        {choiceArm !== null && armed === null && !inFlight && (
          <ChoiceConfirm
            s={s}
            choice={choiceArm}
            posting={posting}
            acked={s.guard !== null && ackedGuard === s.guard}
            onAck={(on) => onAckGuard(on ? s.guard : null)}
            onCancel={onChoiceCancel}
            onStart={onChoiceStart}
          />
        )}

        {note !== null && <div className="engine-notice ok">{note}</div>}

        {inFlight && sw && <Progress sw={sw} state={s} cancel={cancel} />}

        {!inFlight && sw?.stage === "done" && watched === sw.id && (
          <div className="engine-notice ok">
            {switchTarget(s, sw)} is serving{" "}
            <span>
              — {sw.smoke.length > 0 ? "smoke test passed" : "smoke test skipped (see the log)"},
              ready in {elapsed(sw.started_at, sw.ended_at)} at {hhmm(sw.ended_at) ?? DASH}.
            </span>
          </div>
        )}

        {!inFlight && sw?.stage === "cancelled" && watched === sw.id && (
          <div className="engine-notice off">
            Change canceled — {switchCurrent(s, sw)} still serving{" "}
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
                  Start {engineLabel(chosen)}
                </button>
              </div>
            )}
          </div>
        )}

        {!inFlight && failed && sw && !noEngineUp(s) && (
          <div className="engine-notice err" role="alert">
            {sw.stage === "rolled_back" ? (
              <>
                Loading {switchTarget(s, sw)} failed — <b>rolled back</b>; {switchCurrent(s, sw)} is
                serving again.
              </>
            ) : (
              <>
                Loading {switchTarget(s, sw)} <b>failed</b> and could not be rolled back cleanly.
              </>
            )}
            {sw.reason && <span className="engine-reason">Reason: {sw.reason}</span>}
            <div className="engine-acts">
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
        <button
          type="button"
          className="engine-btn ghost"
          aria-haspopup="dialog"
          disabled={inFlight || posting}
          onClick={onChange}
        >
          Change
        </button>
      </div>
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
      {!compact && (
        <>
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
                      · {engineLabel(sw.target)}
                      {sw.model ? ` · ${sw.model}` : ""} ·{" "}
                      {hhmm(sw.ended_at ?? sw.updated_at) ?? DASH}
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
              <span className="muted">No change recorded yet.</span>
            )}
          </div>
        </>
      )}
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
  const guard = s.guard;
  const name = engineLabel(to);
  return (
    <section className="engine-confirm" aria-label="Confirm engine start">
      <div className="engine-confirm-title">Start {name}?</div>
      <p>
        Local AI pauses for <b>a few minutes</b> — calls in flight finish first (up to a minute),{" "}
        {name} loads and is smoke-tested (text · tool call · image). If a check fails it is stopped
        again and the reason shown here.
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
          {posting ? "Starting…" : `Start ${name}${guard !== null ? " anyway" : ""}`}
        </button>
      </div>
    </section>
  );
}

/** What Gufo serves, for the Engine row: the model, its pool and K/V type, and its session
 *  count. Null when it reports no model. */
function servingShape(s: EngineState): { what: string; count: string } | null {
  const g = gufoModel(s);
  if (!g) return null;
  return {
    what: `${modelName(s, g.id)} · ${poolLabel(g.pool_cells)}${g.kv_type ? ` · ${g.kv_type}` : ""}`,
    count: `${g.n_slots} sessions`,
  };
}

/** The memory kept for chat checkpoints, as the notes and confirms name it. */
function ramText(gb: number): string {
  return gb === 0 ? "off" : `${gb} GB`;
}

/** The confirm a Sheet choice arms: another model on Gufo, or a resize, K/V or checkpoint
 *  change of what serves now (which unloads it). */
function ChoiceConfirm({
  s,
  choice,
  posting,
  acked,
  onAck,
  onCancel,
  onStart,
}: {
  s: EngineState;
  choice: EngineChoice;
  posting: boolean;
  acked: boolean;
  onAck: (on: boolean) => void;
  onCancel: () => void;
  onStart: (choice: EngineChoice, force: boolean) => void;
}) {
  const guard = s.guard;
  // Became unable to start after it was armed (a one-shot began): no action, rather than a dead one.
  const blocked = choiceBlocked(s);
  const served = gufoModel(s);
  const current = modelName(s, served?.id);
  let title: string;
  let verb: string;
  let body: ReactNode;
  if (served === null || choice.id !== served.id) {
    const next = modelName(s, choice.id);
    const g = s.gufo_models?.find((x) => x.id === choice.id);
    title = `Serve ${next}?`;
    verb = "Serve it";
    body = (
      <p>
        Local calls pause, in-flight work finishes (up to a minute), then {current} unloads and{" "}
        <b>{next}</b> loads on its {g?.n_slots ?? DASH} sessions with a{" "}
        <b>{poolLabel(choice.pool)}</b> pool
        {choice.kv ? (
          <>
            {" "}
            and <b>{choice.kv}</b> K/V
          </>
        ) : null}
        {g ? ` (${gbText(memoryGb(g, choice.pool, choice.kv, choice.ram))})` : ""}. It is
        smoke-tested (text · tool call · image); if a check fails, {current} comes back by itself.
      </p>
    );
  } else {
    const g = served;
    const kvChanged = choice.kv !== (g.kv_type ?? null);
    const poolChanged = choice.pool !== g.pool_cells;
    const ramChanged = choice.ram !== (g.cache_ram_gb ?? null);
    const parts: ReactNode[] = [];
    if (kvChanged)
      parts.push(
        <span key="kv">
          K/V to <b>{choice.kv}</b>
        </span>,
      );
    if (ramChanged)
      parts.push(
        <span key="ram">
          {kvChanged ? (poolChanged ? ", " : " and ") : ""}chat checkpoints to{" "}
          <b>{ramText(choice.ram ?? 0)}</b>
        </span>,
      );
    if (poolChanged)
      parts.push(
        <span key="pool">
          {kvChanged || ramChanged ? " and " : ""}pool to <b>{poolLabel(choice.pool)}</b>
        </span>,
      );
    const was = g ? memoryGb(g, g.pool_cells, g.kv_type ?? null, g.cache_ram_gb ?? null) : null;
    const now = g ? memoryGb(g, choice.pool, choice.kv, choice.ram) : null;
    title = kvChanged
      ? `Change Gufo's K/V to ${choice.kv}?`
      : poolChanged
        ? `Resize Gufo's pool to ${poolLabel(choice.pool)}?`
        : `Set chat checkpoints to ${ramText(choice.ram ?? 0)}?`;
    verb = !kvChanged && poolChanged ? "Resize it" : "Change it";
    body = (
      <p>
        Sets {parts}. Gufo <b>unloads now</b> — calls in flight are cut off — and reloads on its
        next call, which waits for the load. Open sessions start over with an empty cache.
        {was !== null && now !== null && was !== now ? (
          <>
            {" "}
            Memory goes from {gbText(was)} to <b>{gbText(now)}</b>.
          </>
        ) : null}
      </p>
    );
  }
  return (
    <section className="engine-confirm" aria-label="Confirm engine change">
      <div className="engine-confirm-title">{title}</div>
      {body}
      {blocked !== null && <p className="engine-guard">{blocked.text}</p>}
      {blocked === null && guard !== null && (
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
        {/* One button, never swapped under the finger: a guard turns it into a DISABLED
            "… anyway" until the box above is ticked. */}
        {blocked === null && (
          <button
            type="button"
            className={`engine-btn ${guard === null ? "primary" : "danger"}`}
            disabled={posting || (guard !== null && !acked)}
            onClick={() => onStart(choice, guard !== null)}
          >
            {posting ? "Starting…" : `${verb}${guard !== null ? " anyway" : ""}`}
          </button>
        )}
      </div>
    </section>
  );
}
