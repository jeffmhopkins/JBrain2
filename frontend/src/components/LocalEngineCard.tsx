// Ops → Engine: what the box's local inference engine is doing, and the one place to change it.
// The Engine row names the serving engine with its model and pool, and its Change opens one
// Sheet of the three engines (binding mock docs/mocks/engine-three/c-engine-sheet.html, the
// owner's pick of 2026-12-18). Whatever the Sheet picks, the page arms an inline confirm that
// states the consequence before anything is sent; the way back to the chosen engine after a
// fallback or a failed start (Start / Retry / Try again) goes through the same register.
//
// Original binding mock: docs/mocks/engine-switch/a-segmented-toggle.html (the progress, notice
// and confirm registers are still its); the page layout is docs/mocks/ops-launcher/. The Pooled
// engine's model list is docs/mocks/flash-model/a-model-row-sheet.html, now inside the Sheet.

import { type ReactNode, useEffect, useRef, useState } from "react";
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
  peekEngineSnapshot,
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
  loadGb,
  memoryGb,
} from "./EngineSheet";
import { flashModelName, poolLabel } from "./FlashModelSheet";
const DASH = "—";

/** The name of a Pooled-engine model id, or the id itself. */
function modelName(s: EngineState, id: string | null | undefined): string {
  const models = s.flash_models?.some((m) => m.id === id) ? s.flash_models : s.gufo_models;
  return flashModelName(models, id) ?? DASH;
}

/** The switch changed the model on an already-running Pooled or Gufo engine. From another engine
 *  the engine itself changes, and the engines are what the owner should read. */
function changesModel(sw: EngineSwitchStatus): boolean {
  return (
    sw.previous === sw.target &&
    sw.target !== "standard" &&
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

/** Why a Sheet choice cannot be carried out now: another engine that cannot start, or any
 *  change at all while a one-shot runs (a settings PUT on the serving engine re-stamps the
 *  gateway mid-update). */
function choiceBlocked(s: EngineState, c: EngineChoice): Blocked | null {
  return c.engine !== s.effective || s.oneshot !== null ? blockedReason(s, c.engine) : null;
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
      setChoiceArm(null);
    }
  }, [effective]);

  // The same for a Sheet confirm: a switch starting anywhere, or the served model changing by
  // another route, leaves it describing a change that no longer applies.
  const servingModel = `${s?.flash_model ?? ""}|${s?.gufo_model ?? ""}`;
  useEffect(() => {
    if (inFlight) setChoiceArm(null);
  }, [inFlight]);
  // biome-ignore lint/correctness/useExhaustiveDependencies: drop only when the served model moves
  useEffect(() => setChoiceArm(null), [servingModel]);
  // A resize or K/V confirm on the serving engine states the memory before and after; a pool or
  // K/V set by another route makes that stale. A switch confirm reads only its own choice, and
  // this page's own PUTs (`savingOwn`) are the change the confirm is carrying out.
  const gufoNow = s === null ? null : gufoModel(s);
  const gufoPool = gufoNow?.pool_cells ?? null;
  const gufoKv = gufoNow?.kv_type ?? null;
  const gufoRam = gufoNow?.cache_ram_gb ?? null;
  const servedPool = s?.flash_models?.find((m) => m.id === s.flash_model)?.pool_cells ?? null;
  const savingOwn = useRef(false);
  // biome-ignore lint/correctness/useExhaustiveDependencies: drop only when those settings move
  useEffect(() => {
    if (savingOwn.current) return;
    setChoiceArm((c) => (c !== null && c.engine === effective ? null : c));
  }, [gufoPool, gufoKv, gufoRam, servedPool]);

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

  /** Save what the choice sets on an engine that is not serving: nothing resident reads it, so
   *  no confirm guards it. Returns the note to show, "" when nothing was saved, or null when a
   *  save failed (its error already shown). */
  async function saveIdleSettings(c: EngineChoice): Promise<string | null> {
    if (s === null) return null;
    if (c.engine === "flash-next" && c.id !== null && c.pool !== null) {
      const m = s.flash_models?.find((x) => x.id === c.id);
      if (m === undefined || c.pool === m.pool_cells) return "";
      const err = await savePool(c.id, c.pool);
      if (err !== null) {
        setPostError(err);
        return null;
      }
      return `${modelName(s, c.id)}'s pool is set to ${poolLabel(c.pool)}; it applies when the Pooled engine next starts.`;
    }
    if (c.engine === "gufo") {
      const g = s.gufo_models?.find((x) => x.id === c.id);
      if (g === undefined) return "";
      // "Gufo" while it has one model; its name once there is a choice.
      const name = (s.gufo_models?.length ?? 0) > 1 ? modelName(s, c.id) : "Gufo";
      const parts: string[] = [];
      if (c.kv !== (g.kv_type ?? null)) {
        const err = await saveKv(c.id, c.kv);
        if (err !== null) {
          setPostError(err);
          return null;
        }
        parts.push(`K/V is set to ${c.kv ?? "its default"}`);
      }
      if (c.ram !== null && c.ram !== (g.cache_ram_gb ?? null)) {
        const err = await saveRam(c.id, c.ram);
        if (err !== null) {
          setPostError(
            parts.length > 0
              ? `${name}'s ${parts[0]}; the chat checkpoint change failed: ${err}`
              : err,
          );
          return null;
        }
        parts.push(`chat checkpoints are set to ${ramText(c.ram)}`);
      }
      if (c.pool !== g.pool_cells) {
        const err = await savePool(c.id, c.pool);
        if (err !== null) {
          // The K/V did land: say so, or the owner retries a change that already took.
          setPostError(
            parts.length > 0
              ? `${name}'s ${parts.join(" and its ")}; the pool change failed: ${err}`
              : err,
          );
          return null;
        }
        parts.push(`pool is set to ${poolLabel(c.pool)}`);
      }
      return parts.length > 0
        ? `${name}'s ${parts.join(" and its ")}; it applies when Gufo next starts.`
        : "";
    }
    return "";
  }

  /** The Sheet's Continue. Nothing that interrupts the engine happens here: another engine, a
   *  model change, or a resize or K/V change of what serves now arms the inline confirm. What
   *  the choice sets on an engine that is not serving is saved straight away, with a note. */
  async function chooseEngine(choice: EngineChoice) {
    setSheet(false);
    setPostError(null);
    setNote(null);
    if (s === null || !choiceChanges(s, choice)) return;
    if (posting || starting.current || switchInFlight(s)) {
      setPostError("A switch is running; choose again once it has finished.");
      return;
    }
    const why = choiceBlocked(s, choice);
    if (why !== null) {
      setPostError(why.text);
      return;
    }
    if (choice.engine !== s.effective) {
      starting.current = true;
      setPosting(true);
      let saved: string | null;
      try {
        saved = await saveIdleSettings(choice);
      } finally {
        starting.current = false;
        setPosting(false);
      }
      if (saved === null) return;
      if (saved !== "") setNote(saved);
      // The box may have moved during the save: a confirm armed now would describe the old one.
      const now = peekEngineSnapshot().state;
      if (now === null || switchInFlight(now) || now.effective !== s.effective) return;
    }
    armEngineSwitch(null);
    setChoiceArm(choice);
  }

  /** The Sheet confirm's action. A switch to another engine sends the switch (its settings
   *  were saved at Continue). On the serving engine: the pool first (a new model's load is
   *  sized by it), then the model switch — or, for a resize or K/V change, the setting alone,
   *  which unloads what serves. */
  async function confirmChoice(choice: EngineChoice, force: boolean) {
    if (s === null || starting.current) return;
    setPostError(null);
    // Armed against a box that has since come to match it: there is nothing to unload.
    if (!choiceChanges(s, choice)) {
      setChoiceArm(null);
      return;
    }
    const why = choiceBlocked(s, choice);
    if (why !== null) {
      setPostError(why.text);
      return;
    }
    // Held across the PUTs and the switch, so a double tap sends neither twice.
    starting.current = true;
    try {
      if (choice.engine !== s.effective) {
        // Gufo's model only when it changes, so a one-model Gufo switch reads as it always did.
        const model =
          choice.engine === "flash-next"
            ? (choice.id ?? undefined)
            : choice.engine === "gufo" && choice.id !== gufoModel(s)?.id
              ? choice.id
              : undefined;
        await post(choice.engine, force, model);
        return;
      }
      if (choice.engine === "flash-next" && choice.id !== null && choice.pool !== null) {
        const m = s.flash_models?.find((x) => x.id === choice.id);
        if (m === undefined) return;
        if (choice.pool !== m.pool_cells) {
          setPosting(true);
          savingOwn.current = true;
          const err = await savePool(choice.id, choice.pool);
          savingOwn.current = false;
          setPosting(false);
          if (err !== null) setPostError(err);
          if (err !== null || choiceArmRef.current !== choice) return;
        }
        if (choice.id === (s.flash_model ?? null)) {
          setChoiceArm(null);
          setNote(
            `${modelName(s, m.id)} was unloaded and reloads with a ${poolLabel(choice.pool)} pool on its next call.`,
          );
          return;
        }
        await post("flash-next", force, choice.id);
        return;
      }
      if (choice.engine === "gufo") {
        const g = s.gufo_models?.find((x) => x.id === choice.id);
        if (g === undefined) return;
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
      }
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
          blocked={(e) => blockedReason(s, e)}
          onClose={() => setSheet(false)}
          onContinue={(choice) => void chooseEngine(choice)}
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
  fallback: boolean;
  posting: boolean;
  postError: string | null;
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
    const serves = servingShape(s);
    engineHead = serves
      ? `${ENGINE_LABEL[s.effective]} · ${serves.what}`
      : `${ENGINE_LABEL[s.effective]} serving`;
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
              switched in {elapsed(sw.started_at, sw.ended_at)} at {hhmm(sw.ended_at) ?? DASH}.
            </span>
          </div>
        )}

        {!inFlight && sw?.stage === "cancelled" && watched === sw.id && (
          <div className="engine-notice off">
            Switch canceled — {ENGINE_LABEL[s.effective]} still serving{" "}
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

/** What the serving engine serves, for the Engine row: the model and its pool (and Gufo's K/V
 *  type), and its slot count. Null for Standard, whose roster has no one model. */
function servingShape(s: EngineState): { what: string; count: string } | null {
  if (s.effective === "flash-next") {
    const m = s.flash_models?.find((x) => x.id === s.flash_model);
    if (!m) return null;
    return {
      what: `${modelName(s, m.id)} · ${poolLabel(m.pool_cells)}`,
      count: `${m.quant} · ${m.n_slots} slots`,
    };
  }
  if (s.effective === "gufo") {
    const g = gufoModel(s);
    if (!g) return null;
    return {
      what: `${modelName(s, g.id)} · ${poolLabel(g.pool_cells)}${g.kv_type ? ` · ${g.kv_type}` : ""}`,
      count: `${g.n_slots} sessions`,
    };
  }
  return null;
}

/** The memory kept for chat checkpoints, as the notes and confirms name it. */
function ramText(gb: number): string {
  return gb === 0 ? "off" : `${gb} GB`;
}

/** The confirm a Sheet choice arms: a switch to another engine, a model change on the Pooled
 *  engine, or a resize / K/V change of what serves now (which unloads it). */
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
  const blocked = choiceBlocked(s, choice);
  const current =
    s.effective === "flash-next"
      ? modelName(s, s.flash_model)
      : s.effective === "gufo"
        ? modelName(s, gufoModel(s)?.id)
        : ENGINE_LABEL[s.effective];
  let title: string;
  let verb: string;
  let body: ReactNode;
  if (choice.engine !== s.effective) {
    const to = ENGINE_LABEL[choice.engine];
    let loads: ReactNode = null;
    if (choice.engine === "flash-next" && choice.id !== null && choice.pool !== null) {
      const m = s.flash_models?.find((x) => x.id === choice.id);
      loads = (
        <>
          {" "}
          and loads <b>{modelName(s, choice.id)}</b> on its {m?.n_slots ?? DASH} slots with a{" "}
          <b>{poolLabel(choice.pool)}</b> shared pool
          {m ? ` (${gbText(loadGb(m, choice.pool, m.kv_type ?? null))})` : ""}
        </>
      );
    } else if (choice.engine === "gufo") {
      const g = s.gufo_models?.find((x) => x.id === choice.id);
      loads = (
        <>
          {" "}
          and loads <b>{modelName(s, choice.id)}</b> with a <b>{poolLabel(choice.pool)}</b> pool
          {choice.kv ? (
            <>
              {" "}
              and <b>{choice.kv}</b> K/V
            </>
          ) : null}
          {g ? ` (${gbText(memoryGb(g, choice.pool, choice.kv, choice.ram))})` : ""}
        </>
      );
    }
    title = `Switch to ${to}?`;
    verb = "Switch";
    body = (
      <p>
        Local AI pauses for <b>a few minutes</b> — calls in flight finish first (up to a minute),{" "}
        {ENGINE_LABEL[s.effective]} stops, {to} starts{loads}, then it is smoke-tested (text · tool
        call · image). If a check fails, {current} comes back by itself.
      </p>
    );
  } else if (choice.engine === "flash-next" && choice.id !== null && choice.pool !== null) {
    const next = modelName(s, choice.id);
    const nextSlots = s.flash_models?.find((m) => m.id === choice.id)?.n_slots;
    if (choice.id === (s.flash_model ?? null)) {
      title = `Resize ${next}'s pool to ${poolLabel(choice.pool)}?`;
      verb = "Resize it";
      body = (
        <p>
          {next} <b>unloads now</b> — calls in flight are cut off — and reloads with a{" "}
          <b>{poolLabel(choice.pool)}</b> shared pool on its next call, which waits for the load.
        </p>
      );
    } else {
      title = `Serve ${next}?`;
      verb = "Serve it";
      body = (
        <p>
          Local calls pause, in-flight work finishes (up to a minute), then {current} unloads and{" "}
          <b>{next}</b> loads on its {nextSlots ?? DASH} slots with a{" "}
          <b>{poolLabel(choice.pool)}</b> shared pool. It is smoke-tested (text · tool call ·
          image); if a check fails, {current} comes back by itself.
        </p>
      );
    }
  } else if (choice.engine === "gufo" && choice.id !== gufoModel(s)?.id) {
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
  } else if (choice.engine === "gufo") {
    const g = gufoModel(s);
    const kvChanged = choice.kv !== (g?.kv_type ?? null);
    const poolChanged = choice.pool !== g?.pool_cells;
    const ramChanged = choice.ram !== (g?.cache_ram_gb ?? null);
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
  } else {
    return null;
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
