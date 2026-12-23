import { type ReactNode, useEffect, useRef, useState } from "react";
import type {
  EngineEffortInfo,
  ImageModelInfo,
  ImageProvisionStatus,
  ImageSettings,
  JcodeModelInfo,
  KvPool,
  LlmSettings,
  LocalModelInfo,
  ReasoningEffort,
} from "../api/client";
import { ApiError, api } from "../api/client";
import { KvPoolLine } from "../components/KvPoolSheet";
import { LocalEngineSection } from "../components/LocalEngineCard";
import { AlertTriangleIcon } from "../components/icons";
import { useEngineSnapshot } from "../engineState";
import { useForeground } from "../visibility";
import { AiUsageCard } from "./aiUsage";

export function LLMSettingsScreen() {
  const [settings, setSettings] = useState<LlmSettings | null>(null);
  // The on-box image service, for the Images and music card and the Models list. Fetched
  // alongside the LLM settings; null until it loads / when the feature is absent.
  const [image, setImage] = useState<ImageSettings | null>(null);
  const engineSnap = useEngineSnapshot();

  useEffect(() => {
    let stale = false;
    api
      .getLlmSettings()
      .then((s) => {
        if (!stale) setSettings(s);
      })
      .catch(() => {});
    api
      .getImageSettings()
      .then((s) => {
        if (!stale) setImage(s);
      })
      .catch(() => {});
    return () => {
      stale = true;
    };
  }, []);
  // Catalog ids with a per-model action (stage/load/unload/window) in flight — the
  // row's controls show a pending state and lock out a second concurrent action.
  const [busy, setBusy] = useState<Set<string>>(new Set());
  // The server's refusal for a row's last Stage/Load (a 409 names why — another engine
  // serves, the box is switching, it would not fit), shown under that row. These used to
  // fail silently: the button just came back.
  const [rowErrors, setRowErrors] = useState<Map<string, string>>(new Map());
  const setRowError = (id: string, err: unknown) =>
    setRowErrors((prev) => {
      const next = new Map(prev);
      if (err === null) next.delete(id);
      else next.set(id, err instanceof Error ? err.message : String(err));
      return next;
    });

  // Sequence token so an earlier PUT's response can't clobber a later one (and a
  // response after unmount is ignored). Shared across task + per-model writes —
  // the server snapshot is the source of truth, so last response in wins.
  const putSeq = useRef(0);
  // Bumped when an engine-level write is sent AND when it settles: a poll read that began
  // before either may predate the write, so it must not replace the levels the write returned.
  const fxEpoch = useRef(0);
  const [fxTarget, setFxTarget] = useState<string | null>(null);
  useEffect(() => {
    if (fxTarget === null) return;
    const el = document.getElementById(fxTarget);
    setFxTarget(null);
    if (!el) return;
    const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
    el.scrollIntoView?.({ block: "start", behavior: still ? "auto" : "smooth" });
    el.classList.add("llm-fx-flash");
    el.addEventListener("animationend", () => el.classList.remove("llm-fx-flash"), {
      once: true,
    });
  }, [fxTarget]);

  // Live runtime state: while the page is in view, refresh the models every few seconds.
  // Merge ONLY the runtime fields so a poll can't clobber an in-flight edit. A backgrounded
  // app suspends the poll, and a return reads at once.
  const hostingEnabled = settings?.local_hosting_enabled ?? false;
  const imageEnabled = image?.enabled ?? false;
  const foreground = useForeground();
  useEffect(() => {
    // The Models list shows live download and remove progress, so it polls while in view.
    if (!foreground || (!hostingEnabled && !imageEnabled)) return;
    let stop = false;
    const tick = () => {
      if (hostingEnabled) {
        // A write that lands while this read is out carries the newer engine levels.
        const seqAtRead = putSeq.current;
        const epochAtRead = fxEpoch.current;
        api
          .getLlmSettings()
          .then((fresh) => {
            if (stop) return;
            setSettings((prev) =>
              prev
                ? {
                    ...prev,
                    host_memory: fresh.host_memory,
                    // Carry the live runtime + install-progress fields (loaded,
                    // and an in-flight install's queued/enabled/download_gb) so a
                    // download bar climbs and a finished install flips to enabled
                    // without a manual refresh — but not the operator's in-flight
                    // window/staged edits, which the snapshot may not yet reflect.
                    local_models: prev.local_models.map((m) => {
                      const f = fresh.local_models.find((x) => x.id === m.id);
                      return f
                        ? {
                            ...m,
                            loaded: f.loaded,
                            enabled: f.enabled,
                            queued: f.queued,
                            // Carry the uninstall flag too, so a queued uninstall and
                            // its eventual disappearance (model leaves LOCAL_MODELS →
                            // enabled:false) reconcile live, like install's queued.
                            remove_queued: f.remove_queued,
                            disk_gb: f.disk_gb,
                            download_gb: f.download_gb,
                            // Change on this page resizes the pool or swaps the model.
                            kv_pool: f.kv_pool,
                            // A switch flipped elsewhere, unless a write here is still out.
                            available: putSeq.current === seqAtRead ? f.available : m.available,
                            // An engine switch flips which models can load at all.
                            engine: f.engine,
                            loadable_now: f.loadable_now,
                            blocked_reason: f.blocked_reason,
                          }
                        : m;
                    }),
                    // Only the engine's remap marks, never the picks: those may be mid-edit.
                    tasks: prev.tasks.map((t) => {
                      const f = fresh.tasks.find((x) => x.id === t.id);
                      return f
                        ? {
                            ...t,
                            effective_spec: f.effective_spec,
                            remapped: f.remapped,
                            remap_note: f.remap_note,
                          }
                        : t;
                    }),
                    // An engine switch flips which levels are in use and which tasks they
                    // reach.
                    engine_efforts:
                      putSeq.current === seqAtRead && fxEpoch.current === epochAtRead
                        ? fresh.engine_efforts
                        : prev.engine_efforts,
                  }
                : prev,
            );
          })
          .catch(() => {});
      }
      // The image service has no per-model load flag; its VRAM gauge is the live
      // signal, so re-pull the whole snapshot (cheap, owner-only).
      if (imageEnabled) {
        api
          .getImageSettings()
          .then((fresh) => {
            if (!stop) setImage(fresh);
          })
          .catch(() => {});
      }
    };
    tick();
    const id = setInterval(tick, 4000);
    return () => {
      stop = true;
      clearInterval(id);
    };
  }, [hostingEnabled, imageEnabled, foreground]);

  const mark = (id: string) => setBusy((s) => new Set(s).add(id));
  const unmark = (id: string) =>
    setBusy((s) => {
      const next = new Set(s);
      next.delete(id);
      return next;
    });

  // Set (or clear, with null) the box-wide residency free-RAM floor. Keyed on a fixed busy
  // id (not a model id) since it's a global knob, not a per-row action.
  function setFreeRam(fraction: number | null) {
    mark("free-ram");
    const seq = ++putSeq.current;
    api
      .setFreeRamFraction(fraction)
      .then((s) => {
        if (seq === putSeq.current) setSettings(s);
      })
      .catch(() => {})
      .finally(() => unmark("free-ram"));
  }

  // Turn the end-of-turn restore on or off. A box-wide knob like the free-RAM floor, so it
  // gets its own fixed busy id rather than a model id.
  function setAutoRestore(enabled: boolean) {
    mark("auto-restore");
    const seq = ++putSeq.current;
    api
      .setAutoRestore(enabled)
      .then((s) => {
        if (seq === putSeq.current) setSettings(s);
      })
      .catch(() => {})
      .finally(() => unmark("auto-restore"));
  }

  // Switch a model on or off for the engine (keeps the weights). The box refuses the model it
  // serves (409), and says why under the row.
  function setAvailable(id: string, on: boolean) {
    mark(id);
    setRowError(id, null);
    const seq = ++putSeq.current;
    api
      .setLocalAvailable(id, on)
      .then((s) => {
        if (seq === putSeq.current) setSettings(s);
      })
      .catch((err: unknown) => setRowError(id, err))
      .finally(() => unmark(id));
  }

  // Choose the model the code-mode (jcode) agent runs; "" reverts to the default.
  // Returns the full snapshot (guarded reconcile, like stage/context-window).
  function setJcodeModel(model: string) {
    mark("jcode-model");
    const seq = ++putSeq.current;
    api
      .setJcodeModel(model)
      .then((s) => {
        if (seq === putSeq.current) setSettings(s);
      })
      .catch(() => {})
      .finally(() => unmark("jcode-model"));
  }

  // Choose the planner model for code mode's grok `plan` subagent; "" reverts to the
  // config split default, the `planner_same` sentinel collapses the card to a single model.
  function setJcodePlanner(planner: string) {
    mark("jcode-model");
    const seq = ++putSeq.current;
    api
      .setJcodePlanner(planner)
      .then((s) => {
        if (seq === putSeq.current) setSettings(s);
      })
      .catch(() => {})
      .finally(() => unmark("jcode-model"));
  }

  // Queue a model for install, then start its download immediately — no system
  // update. The snapshot reflects the queued flag at once and the per-model bar fills
  // as the sync one-shot pulls the weights. Un-queueing (on=false) just clears it.
  function queueInstall(id: string, on: boolean) {
    mark(id);
    const seq = ++putSeq.current;
    api
      .queueLocalInstall(id, on)
      .then((s) => {
        if (seq === putSeq.current) setSettings(s);
        if (on) startDownload();
      })
      .catch(() => {})
      .finally(() => unmark(id));
  }

  // Queue a provisioned model for uninstall, then apply it now via the same sync
  // one-shot — destructive (it drops the model from LOCAL_MODELS and prunes its
  // weights). The tap-again confirm lives in the button (ConfirmButton), so this just
  // performs the queued action.
  function queueUninstall(id: string, on: boolean) {
    mark(id);
    const seq = ++putSeq.current;
    api
      .queueLocalUninstall(id, on)
      .then((s) => {
        if (seq === putSeq.current) setSettings(s);
        if (on) startDownload();
      })
      .catch(() => {})
      .finally(() => unmark(id));
  }

  // "Download": kick the supervisor's local-model sync one-shot, which downloads the
  // queued weights (and applies queued removals) WITHOUT a system update — installing
  // a model no longer rides a full server update. We follow it two ways: the coarse
  // phase from the sync log tail (here, which surfaces the verbose failure reason),
  // and each model's live download bar (the snapshot poll).
  const [downloadState, setDownloadState] = useState<"idle" | "running" | "failed">("idle");
  const [downloadTail, setDownloadTail] = useState("");
  function startDownload() {
    setDownloadState("running");
    setDownloadTail("");
    api.opsLocalProvisionStart().catch((e) => {
      // 409 = a one-shot is already running; attach to it (the poll shows its state)
      // rather than reporting a spurious failure.
      if (e instanceof ApiError && e.status === 409) return;
      setDownloadState("failed");
    });
  }
  useEffect(() => {
    if (downloadState !== "running" || !foreground) return;
    let stop = false;
    const tick = () => {
      api
        .opsLocalProvisionStatus()
        .then((s) => {
          if (stop) return;
          const lines = s.log_tail.trimEnd().split("\n");
          setDownloadTail(lines[lines.length - 1] ?? "");
          // The download runs inside the one-shot, so an exit means the sync is done
          // (the snapshot poll has the models enabled by now); a non-zero exit surfaces
          // the failure, its reason in the last log line.
          if (s.state === "exited") setDownloadState(s.exit_code === 0 ? "idle" : "failed");
        })
        .catch(() => {});
    };
    tick();
    const id = setInterval(tick, 5000);
    return () => {
      stop = true;
      clearInterval(id);
    };
  }, [downloadState, foreground]);

  // Image-service controls (owner-only): free unloads the resident model; start/stop
  // toggle the service via the supervisor. Each reconciles from a fresh snapshot.
  function freeImage() {
    api
      .freeImageMemory()
      .then(setImage)
      .catch(() => {});
  }
  function startImageService() {
    api
      .startImageService()
      .then(() => api.getImageSettings())
      .then(setImage)
      .catch(() => {});
  }
  function refreshImage() {
    api
      .getImageSettings()
      .then(setImage)
      .catch(() => {});
  }
  function stopImageService() {
    api
      .stopImageService()
      .then(() => api.getImageSettings())
      .then(setImage)
      .catch(() => {});
  }

  if (settings === null) {
    return (
      <main className="screen-body settings">
        <p className="settings-meta">Loading…</p>
      </main>
    );
  }

  // Every engine-level write returns the whole snapshot, but only its levels are taken: the
  // rest may predate a routing edit still in flight. The select shows what the server stored,
  // never a guess, and a refusal (422) shows its detail under the row.
  function writeEngineEffort(rowKey: string, call: () => Promise<LlmSettings>) {
    mark(rowKey);
    setRowError(rowKey, null);
    const seq = ++putSeq.current;
    fxEpoch.current++;
    call()
      .then((s) => {
        if (seq === putSeq.current)
          setSettings((prev) => (prev ? { ...prev, engine_efforts: s.engine_efforts } : prev));
      })
      .catch((err: unknown) => setRowError(rowKey, err))
      .finally(() => {
        fxEpoch.current++;
        unmark(rowKey);
      });
  }

  function setEngineThinking(engine: string, level: ReasoningEffort | null) {
    writeEngineEffort(fxRowKey(engine, "thinking", "all"), () =>
      api.setEngineThinking(engine, level),
    );
  }

  function setEngineReplay(engine: string, on: boolean) {
    writeEngineEffort(fxRowKey(engine, "replay", "on"), () => api.setEngineReplay(engine, on));
  }

  // Jump to the engine card.
  function goToFx(engine: string) {
    setFxTarget(fxCardId(engine));
  }

  const engineEfforts = Object.entries(settings.engine_efforts ?? {});
  // The model the engine serves: locked on the Models list (switching it off would unload every
  // task's model, and the box refuses it).
  const servingLlmId = engineSnap.state?.gufo_model ?? null;
  // Code mode runs on that engine's model too, at its one level, so its card names it instead
  // of offering picks (owner, 2026-10-04).
  const servingFx = engineEfforts.find(([, info]) => info.active);

  return (
    <main className="screen-body settings">
      {/* One page for what runs on the box (owner, 2026-12-23; binding mock
          docs/mocks/llm-settings-refresh/v2-one-level.html): the engine and how hard it
          thinks, the image and music service, then every model in one list. */}
      <EngineCard
        info={(servingFx ?? engineEfforts[0])?.[1] ?? null}
        engine={(servingFx ?? engineEfforts[0])?.[0] ?? null}
        busy={busy}
        errors={rowErrors}
        onSetLevel={setEngineThinking}
        onSetReplay={setEngineReplay}
        hostingEnabled={settings.local_hosting_enabled}
        pool={settings.local_models.find((m) => m.id === servingLlmId)?.kv_pool ?? null}
        gatewayConfigError={settings.gateway_config_error ?? null}
        freeRam={settings.free_ram}
        onSetFreeRam={setFreeRam}
        freeRamBusy={busy.has("free-ram")}
        autoRestore={settings.auto_restore}
        onSetAutoRestore={setAutoRestore}
        autoRestoreBusy={busy.has("auto-restore")}
      />

      {image && (
        <ImagesMusicCard
          image={image}
          onFree={freeImage}
          onStart={startImageService}
          onStop={stopImageService}
          onRefresh={refreshImage}
        />
      )}

      <ModelsCard
        hostingEnabled={settings.local_hosting_enabled}
        models={settings.local_models}
        servingId={servingLlmId}
        image={image}
        busy={busy}
        rowErrors={rowErrors}
        onSetAvailable={setAvailable}
        onInstall={queueInstall}
        onUninstall={queueUninstall}
        onDownload={startDownload}
        downloadState={downloadState}
        downloadTail={downloadTail}
        onImageRefresh={refreshImage}
      />

      {/* Code mode sits at the bottom, under the models (a single-model choice). */}
      {settings.jcode.enabled && (
        <JcodeModelCard
          jcode={settings.jcode}
          busy={busy.has("jcode-model")}
          onChange={setJcodeModel}
          onPlannerChange={setJcodePlanner}
          servingOn={
            servingFx
              ? {
                  model: servingFx[1].model_label
                    ? engineModelName(servingFx[1].model_label)
                    : ENGINE_MODEL,
                  engine: servingFx[1].label,
                  onGo: () => goToFx(servingFx[0]),
                }
              : null
          }
        />
      )}

      <AiUsageCard />
    </main>
  );
}

// ---- Per-engine reasoning (Gufo's reasoning card, GUI gate B) ----

// Said where the server names no model (an older server): the engine serves one of several
// catalog entries, so no single name can be assumed.
const ENGINE_MODEL = "the engine's model";

// A catalog label in a sentence: "Qwen4 35B-A3B · Q8 engram · vision + reasoning (Gufo engine)"
// reads "Qwen4 35B-A3B Q8 engram". The last part is the capability/engine tail, which the card's
// own title already says; a middle part tells two builds of one model apart, so it stays.
export function engineModelName(label: string): string {
  const parts = label.split(" · ");
  return (parts.length > 1 ? parts.slice(0, -1) : parts).join(" ");
}

// What each level means on the engine's model, named the way the owner thinks of it. The
// model's own default is offered once, as Default, so a level equal to it is not listed twice.
const THINKING_NAME: Record<ReasoningEffort, string> = {
  none: "Off",
  low: "Light",
  medium: "Medium",
  high: "High",
};

const fxRowKey = (engine: string, scope: string, key: string) => `fx:${engine}:${scope}:${key}`;
const fxCardId = (engine: string) => `fx-${engine}`;

function FxError({ text }: { text: string | undefined }) {
  if (!text) return null;
  return (
    <p className="llm-local-note llm-local-error llm-fx-error" role="alert">
      {text}
    </p>
  );
}

// The engine's one thinking level and its replay switch. The model is fixed and fast, so every
// task runs at ONE level: its own recommended thinking unless the owner picks lighter (owner,
// 2026-12-23). A per-call level (a chat turn's pick, GrowBot's dial) still wins.
function ThinkingRows({
  engine,
  info,
  modelLabel,
  busy,
  errors,
  onSetLevel,
  onSetReplay,
}: {
  engine: string;
  info: EngineEffortInfo;
  modelLabel: string | null;
  busy: Set<string>;
  errors: Map<string, string>;
  onSetLevel: (level: ReasoningEffort | null) => void;
  onSetReplay: (on: boolean) => void;
}) {
  const ids = { thinking: `fx-${engine}-thinking`, replay: `fx-${engine}-replay` };
  const levelKey = fxRowKey(engine, "thinking", "all");
  const replayKey = fxRowKey(engine, "replay", "on");
  const level = info.level ?? null;
  const modelDefault = info.model_default ?? null;
  // The default is offered as Default; a stored level the model no longer takes stays listed
  // so the select can show it.
  const offered = info.levels.filter((l) => l !== modelDefault);
  if (level !== null && !offered.includes(level)) offered.push(level);
  const replayOn = info.replay_reasoning ?? true;
  const replaySupported = info.replay_supported ?? false;
  const subject = modelLabel ?? "The engine's model";
  const short = modelLabel?.split(" ")[0] ?? "the model";
  const thinkingHint =
    level === null
      ? `Every task thinks as ${short} recommends.`
      : level === "none"
        ? "No task thinks first. A chat's own pick still wins."
        : `Every task thinks at ${THINKING_NAME[level].toLowerCase()}. A chat's own pick still wins.`;
  const replayHint = !replaySupported
    ? `${subject}'s template can't be shown its earlier thinking, so this changes nothing.`
    : replayOn
      ? `${subject} sees its own reasoning from earlier steps.`
      : "Off: earlier steps go back to the model without their thinking.";
  return (
    <>
      {!info.active && (
        <p className="llm-fx-notice">
          {info.label} isn't serving. This level is kept and applies the next time it does.
        </p>
      )}
      <div className="llm-fx-replay">
        <span className="llm-fx-replay-text">
          <span className="llm-member-name" id={ids.thinking}>
            Thinking
          </span>
          <span className="llm-fx-replay-hint">{thinkingHint}</span>
        </span>
        <select
          className={`llm-select llm-fx-select${level ? " llm-fx-set" : ""}`}
          aria-labelledby={ids.thinking}
          value={level ?? "default"}
          disabled={busy.has(levelKey)}
          onChange={(e) =>
            onSetLevel(e.target.value === "default" ? null : (e.target.value as ReasoningEffort))
          }
        >
          <option value="default">{short}'s default</option>
          {offered.map((l) => (
            <option key={l} value={l}>
              {THINKING_NAME[l]}
            </option>
          ))}
        </select>
      </div>
      <FxError text={errors.get(levelKey)} />
      {/* An older server sends no toggle; it always replayed where the template allowed. */}
      {info.replay_reasoning !== undefined && (
        <>
          <div className="llm-fx-replay">
            <span className="llm-fx-replay-text">
              <span className="llm-member-name" id={ids.replay}>
                Keep earlier thinking
              </span>
              <span className="llm-fx-replay-hint">{replayHint}</span>
            </span>
            <button
              type="button"
              role="switch"
              aria-labelledby={ids.replay}
              aria-checked={replayOn}
              className={`settings-switch${replayOn ? " on" : ""}`}
              disabled={busy.has(replayKey) || !replaySupported}
              onClick={() => onSetReplay(!replayOn)}
            >
              <span className="knob" />
            </button>
          </div>
          <FxError text={errors.get(replayKey)} />
        </>
      )}
    </>
  );
}

// The code-mode (jcode) agent's model selectors. Rendered only when code mode is
// enabled; both dropdowns list installed, tool-capable local models (the API's
// `jcode.options`). The card splits the agent into two roles: the EXECUTOR (grok's
// default model — the coder) and the PLANNER (grok's `plan` subagent — a reasoner).
// The planner also offers "Same as executor" to collapse the card to a single model.
function JcodeModelCard({
  jcode,
  busy,
  onChange,
  onPlannerChange,
  servingOn,
}: {
  jcode: JcodeModelInfo;
  busy: boolean;
  onChange: (model: string) => void;
  onPlannerChange: (planner: string) => void;
  /** Set while an engine with one model serves: both roles run on it, so there is nothing to
   * pick — the card names it and links to its reasoning card's Code mode row instead. */
  servingOn: { model: string; engine: string; onGo: () => void } | null;
}) {
  // An effective selection may not be among the installed options (e.g. the config
  // default before its weights are installed) — surface it as a disabled option so the
  // select shows the truth instead of silently snapping to another model.
  const execMissing = !!jcode.model && !jcode.options.some((o) => o.id === jcode.model);
  const single = jcode.planner === jcode.planner_same;
  const plannerMissing =
    !single && !!jcode.planner && !jcode.options.some((o) => o.id === jcode.planner);
  const hasChoices = jcode.options.length > 0 || execMissing;
  return (
    <section className="llm-group llm-jcode" aria-label="Code mode model card">
      <div className="llm-group-head">
        <div className="llm-group-title">
          <span className="llm-group-name">Code mode</span>
          <span className="llm-group-count">2 roles</span>
        </div>
        {servingOn ? (
          <p className="llm-group-desc">
            The jcode coding agent — the executor writes code, the planner drives grok’s{" "}
            <code>plan</code> subagent. Your picks are kept, but don't apply while{" "}
            {servingOn.engine} serves.
          </p>
        ) : (
          <p className="llm-group-desc">
            The local models the jcode coding agent runs — the executor writes code, the planner
            drives grok’s <code>plan</code> subagent. Pick “Same as executor” to run one model for
            both. New sessions use the current choice; an in-flight session keeps what it started
            with.
          </p>
        )}

        {servingOn ? (
          <p className="llm-remap llm-jcode-serving">
            Runs on {servingOn.model} while {servingOn.engine} serves, at the thinking set in{" "}
            <button
              type="button"
              className="llm-fx-link"
              aria-label={`Set code mode reasoning on ${servingOn.engine}`}
              onClick={servingOn.onGo}
            >
              Engine ↑
            </button>
          </p>
        ) : hasChoices ? (
          <>
            <span className="llm-field-tag">Executor</span>
            <select
              className="llm-select"
              aria-label="Code mode executor model"
              value={jcode.model}
              disabled={busy}
              onChange={(e) => onChange(e.target.value)}
            >
              {execMissing && (
                <option value={jcode.model} disabled>
                  {jcode.model} (not installed)
                </option>
              )}
              {jcode.options.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.label}
                  {o.id === jcode.default ? " · default" : ""}
                </option>
              ))}
            </select>

            <span className="llm-field-tag">Planner</span>
            <select
              className="llm-select"
              aria-label="Code mode planner model"
              value={single ? jcode.planner_same : jcode.planner}
              disabled={busy}
              onChange={(e) => onPlannerChange(e.target.value)}
            >
              <option value={jcode.planner_same}>Same as executor (single model)</option>
              {plannerMissing && (
                <option value={jcode.planner} disabled>
                  {jcode.planner} (not installed)
                </option>
              )}
              {jcode.options.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.label}
                  {o.id === jcode.planner_default ? " · suggested" : ""}
                </option>
              ))}
            </select>
          </>
        ) : (
          <p className="llm-na-note">
            Install a tool-capable local model (above) to choose one for code mode.
          </p>
        )}
      </div>
    </section>
  );
}

// Small inline glyphs for the omnibox tabs: a memory chip for resident, swap arrows for
// available, a check for installed (image), a grid for the catalog(ue).
const TabIcon = {
  resident: (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
      <rect x="3" y="5" width="18" height="14" rx="2" />
      <path d="M7 9v6M11 9v6M15 12h2" />
    </svg>
  ),
  available: (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
      <path d="M4 8h13M14 5l3 3-3 3" />
      <path d="M20 16H7M10 13l-3 3 3 3" />
    </svg>
  ),
  installed: (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
      <path d="M20 6 9 17l-5-5" />
    </svg>
  ),
  catalog: (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
      <rect x="3" y="3" width="7" height="7" rx="1" />
      <rect x="14" y="3" width="7" height="7" rx="1" />
      <rect x="3" y="14" width="7" height="7" rx="1" />
      <rect x="14" y="14" width="7" height="7" rx="1" />
    </svg>
  ),
} as const;

type TabIconKey = keyof typeof TabIcon;

// The omnibox segmented tabs (reuses `.seg-row`/`.seg`/`.seg-on`). The active
// segment is a clean tint fill — the parent section sets `--mode`/`--mode-tint`,
// and these tabs deliberately do NOT live under `.llm-group`, so they never inherit
// its inset ring.
function OmniTabs<T extends string>({
  label,
  tabs,
  active,
  onTab,
}: {
  label: string;
  tabs: { id: T; label: string; icon: TabIconKey }[];
  active: T;
  onTab: (tab: T) => void;
}) {
  return (
    <div className="seg-row onbox-tabs" role="tablist" aria-label={label}>
      {tabs.map((t) => (
        <button
          key={t.id}
          type="button"
          role="tab"
          aria-selected={active === t.id}
          className={`seg${active === t.id ? " seg-on" : ""}`}
          onClick={() => onTab(t.id)}
        >
          <span className="seg-ic">{TabIcon[t.icon]}</span>
          {t.label}
        </button>
      ))}
    </div>
  );
}

// Presets for the residency free-RAM floor (fraction kept free). 12.5% / 15% are the tuned
// runbook values; the wider band lets a box trade co-residence room against freeze safety.
const FREE_RAM_PRESETS = [0.05, 0.1, 0.125, 0.15, 0.2, 0.25, 0.3];
const freeRamPct = (f: number) => `${+(f * 100).toFixed(1)}%`;

// How much RAM a load keeps free: the evictor holds this fraction free before every local
// load. Lower fits more models at once; higher keeps more room against the kernel-reclaim freeze.
function FreeRamControl({
  freeRam,
  busy,
  onChange,
}: {
  freeRam: { fraction: number; default: number; override: number | null };
  busy: boolean;
  onChange: (fraction: number | null) => void;
}) {
  // Always fold in the effective + default values so the current one is selectable even if
  // it isn't a preset (e.g. a hand-set env value).
  const options = Array.from(
    new Set([...FREE_RAM_PRESETS, freeRam.fraction, freeRam.default]),
  ).sort((a, b) => a - b);
  return (
    <div className="llm-fx-replay">
      <span className="llm-fx-replay-text">
        <span className="llm-member-name" id="free-ram-label">
          Keep free before a load
        </span>
        <span className="llm-fx-replay-hint">
          Lower fits more models at once. Higher keeps more room against a freeze.
        </span>
      </span>
      <select
        aria-labelledby="free-ram-label"
        className="llm-select llm-fx-select"
        value={String(freeRam.fraction)}
        disabled={busy}
        onChange={(e) => {
          const next = Number(e.target.value);
          onChange(next === freeRam.default ? null : next);
        }}
      >
        {options.map((f) => (
          <option key={f} value={f}>
            {freeRamPct(f)}
            {f === freeRam.default ? " · default" : ""}
          </option>
        ))}
      </select>
    </div>
  );
}

// The end-of-turn restore switch. ON is the long-standing behavior: after a displacement (an
// image render, a code session) the box puts the displaced models back when the turn ends, so
// it settles at a steady state instead of cold-loading next turn. OFF stops that, which is
// what you want while diagnosing the box. A SURPRISE control, not a safety one: every load is
// guarded against device memory either way, and the engine's model stays loaded regardless.
function AutoRestoreControl({
  enabled,
  busy,
  onChange,
}: {
  enabled: boolean;
  busy: boolean;
  onChange: (enabled: boolean) => void;
}) {
  return (
    <div className="llm-fx-replay">
      <span className="llm-fx-replay-text">
        <span className="llm-member-name" id="auto-restore-label">
          Put models back after a turn
        </span>
        <span className="llm-fx-replay-hint">
          {enabled
            ? "A model moved aside for a render comes back when the turn ends."
            : "Off: a model moved aside loads again only when a turn needs it."}
        </span>
      </span>
      <button
        type="button"
        role="switch"
        aria-labelledby="auto-restore-label"
        aria-checked={enabled}
        className={`settings-switch${enabled ? " on" : ""}`}
        disabled={busy}
        onClick={() => onChange(!enabled)}
      >
        <span className="knob" />
      </button>
    </div>
  );
}

// The Engine card: what serves every AI task and Change (the Ops engine section, compact), how
// hard it thinks, and the memory rules for a load. One card, since Gufo serves one model.
function EngineCard({
  info,
  engine,
  busy,
  errors,
  onSetLevel,
  onSetReplay,
  hostingEnabled,
  pool,
  gatewayConfigError,
  freeRam,
  onSetFreeRam,
  freeRamBusy,
  autoRestore,
  onSetAutoRestore,
  autoRestoreBusy,
}: {
  info: EngineEffortInfo | null;
  engine: string | null;
  busy: Set<string>;
  errors: Map<string, string>;
  onSetLevel: (engine: string, level: ReasoningEffort | null) => void;
  onSetReplay: (engine: string, on: boolean) => void;
  hostingEnabled: boolean;
  pool: KvPool | null;
  gatewayConfigError: string | null;
  freeRam: { fraction: number; default: number; override: number | null };
  onSetFreeRam: (fraction: number | null) => void;
  freeRamBusy: boolean;
  autoRestore: boolean;
  onSetAutoRestore: (enabled: boolean) => void;
  autoRestoreBusy: boolean;
}) {
  const modelLabel = info?.model_label ? engineModelName(info.model_label) : null;
  return (
    <section
      className="llm-group llm-fxcard llm-card"
      id={engine ? fxCardId(engine) : undefined}
      aria-label="Engine"
    >
      <h2 className="llm-card-title">Engine</h2>
      <LocalEngineSection compact />
      {/* The pool is set from Change, so the card shows it read-only. */}
      {pool && (
        <div className="llm-card-pool">
          <KvPoolLine pool={pool} title="KV pool" />
        </div>
      )}
      {/* The gateway is serving flags that no longer match the saved settings: the re-stamp
          happens once, just before a load, and is best-effort, so without this the only trace
          is a log line nobody reads. */}
      {gatewayConfigError && (
        <output className="llm-local-note llm-config-stale">
          <span className="ico-inline">
            <AlertTriangleIcon />
          </span>
          The gateway is serving stale flags: a model may be running at settings other than the ones
          shown. It re-applies on the next load of that model.{" "}
          <span className="llm-config-stale-why">{gatewayConfigError}</span>
        </output>
      )}
      {info && engine && (
        <ThinkingRows
          engine={engine}
          info={info}
          modelLabel={modelLabel}
          busy={busy}
          errors={errors}
          onSetLevel={(level) => onSetLevel(engine, level)}
          onSetReplay={(on) => onSetReplay(engine, on)}
        />
      )}
      {hostingEnabled && (
        <>
          <h3 className="llm-card-sub">Loading models</h3>
          <FreeRamControl freeRam={freeRam} busy={freeRamBusy} onChange={onSetFreeRam} />
          <AutoRestoreControl
            enabled={autoRestore}
            busy={autoRestoreBusy}
            onChange={onSetAutoRestore}
          />
        </>
      )}
    </section>
  );
}

// The Images and music card: ComfyUI's Free/Stop/Start, a missing recommended set's
// download, and how long a model stays loaded after a render.
function ImagesMusicCard({
  image,
  onFree,
  onStart,
  onStop,
  onRefresh,
}: {
  image: ImageSettings;
  onFree: () => void;
  onStart: () => void;
  onStop: () => void;
  onRefresh: () => void;
}) {
  return (
    <section className="llm-group llm-card" aria-label="Images and music">
      <h2 className="llm-card-title">Images and music</h2>
      <ImageServiceRow
        image={image}
        onFree={onFree}
        onStart={onStart}
        onStop={onStop}
        onRefresh={onRefresh}
      />
      {!image.enabled && (
        <p className="llm-local-hint">
          Image generation is off on this box, so there is nothing to start.
        </p>
      )}
    </section>
  );
}

type ModelsTab = "box" | "catalog";
type ModelsFilter = "all" | "text" | "image" | "music";
const MODEL_FILTERS: [ModelsFilter, string][] = [
  ["all", "All"],
  ["text", "Text"],
  ["image", "Image"],
  ["music", "Music"],
];

interface ModelRowSpec {
  key: string;
  name: string;
  kind: Exclude<ModelsFilter, "all">;
  meta: string;
  control: ReactNode;
}

function kindOf(m: ImageModelInfo): "image" | "music" {
  return m.kind === "music" ? "music" : "image";
}

// klein's generate and edit are one set of files used two ways: on the box each has its own
// switch, while Catalog shows the pair as one row, and its Remove takes both (the box sends
// the twin with it). The edit twin is the generate id with "-edit".
function catalogImageModels(models: ImageModelInfo[]): ImageModelInfo[] {
  const ids = new Set(models.map((m) => m.id));
  return models.filter((m) => !(m.kind === "edit" && ids.has(m.id.replace(/-edit$/, ""))));
}

function pairName(m: ImageModelInfo, models: ImageModelInfo[]): string {
  const twin = models.some((x) => x.id === `${m.id}-edit`);
  return twin ? (m.label.split(" · ")[0] ?? m.label) : m.label;
}

function LlmSwitch({
  model: m,
  busy,
  onSetAvailable,
}: {
  model: LocalModelInfo;
  busy: boolean;
  onSetAvailable: (id: string, on: boolean) => void;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={m.available}
      aria-label={`${engineModelName(m.label)} on`}
      className={`settings-switch${m.available ? " on" : ""}`}
      disabled={busy || m.remove_queued}
      onClick={() => onSetAvailable(m.id, !m.available)}
    >
      <span className="knob" />
    </button>
  );
}

// An LLM's Catalog control: Download (queued for the next sync, which starts at once), its
// progress and a Cancel while queued, Remove with a second tap to confirm, Keep while a remove
// waits. The model the engine serves can't be removed.
function LlmCatalogControl({
  model: m,
  serving,
  busy,
  onInstall,
  onUninstall,
}: {
  model: LocalModelInfo;
  serving: boolean;
  busy: boolean;
  onInstall: (id: string, on: boolean) => void;
  onUninstall: (id: string, on: boolean) => void;
}) {
  if (serving) return <span className="llm-row-lock">Serving</span>;
  if (m.enabled && m.remove_queued)
    return (
      <button
        type="button"
        className="llm-local-btn"
        disabled={busy}
        onClick={() => onUninstall(m.id, false)}
      >
        Keep
      </button>
    );
  if (m.enabled)
    return <ConfirmButton label="Remove" busy={busy} onConfirm={() => onUninstall(m.id, true)} />;
  if (m.queued)
    return (
      <button
        type="button"
        className="llm-local-btn"
        disabled={busy}
        onClick={() => onInstall(m.id, false)}
      >
        Cancel
      </button>
    );
  return (
    <button
      type="button"
      className="llm-local-btn load"
      disabled={busy}
      onClick={() => onInstall(m.id, true)}
    >
      Download
    </button>
  );
}

function llmMeta(m: LocalModelInfo, tab: ModelsTab): string {
  const size = m.disk_gb != null ? `${m.disk_gb} GB` : `~${m.size_gb} GB`;
  const parts = [m.quant, size];
  if (m.queued) {
    const own = m.own_size_gb ?? m.size_gb;
    parts.push(
      m.download_gb != null
        ? `downloading ${Math.min(100, Math.round((m.download_gb / own) * 100))}%`
        : "queued",
    );
  } else if (m.remove_queued) parts.push("removing on the next update");
  else if (tab === "box" && !m.available) parts.push("switched off");
  else if (tab === "catalog") parts.push(m.enabled ? "on the box" : "not on the box");
  return parts.filter(Boolean).join(" · ");
}

function imageMeta(m: ImageModelInfo, tab: ModelsTab): string {
  const size = `${m.disk_gb == null ? "~" : ""}${m.disk_gb ?? m.size_gb} GB`;
  if (tab === "box") return `${size} · ~${m.vram_gb} GB loaded${m.off ? " · switched off" : ""}`;
  return `${size} · ${m.enabled ? "on the box" : "not on the box"}`;
}

// Every model in one list, one row shape: name, a kind chip, one line of size, the control on
// the right. On the box: a switch for every model (the one the engine serves is locked).
// Catalog: Download or Remove for every model, FLUX's generate and edit as one row.
function ModelsCard({
  hostingEnabled,
  models,
  servingId,
  image,
  busy,
  rowErrors,
  onSetAvailable,
  onInstall,
  onUninstall,
  onDownload,
  downloadState,
  downloadTail,
  onImageRefresh,
}: {
  hostingEnabled: boolean;
  models: LocalModelInfo[];
  servingId: string | null;
  image: ImageSettings | null;
  busy: Set<string>;
  rowErrors: Map<string, string>;
  onSetAvailable: (id: string, on: boolean) => void;
  onInstall: (id: string, on: boolean) => void;
  onUninstall: (id: string, on: boolean) => void;
  onDownload: () => void;
  downloadState: "idle" | "running" | "failed";
  downloadTail: string;
  onImageRefresh: () => void;
}) {
  const [tab, setTab] = useState<ModelsTab>("box");
  const [filter, setFilter] = useState<ModelsFilter>("all");
  const imgs = image?.models ?? [];
  const imgHosting = image?.enabled ?? false;
  const llms = hostingEnabled ? models : [];
  const rows: ModelRowSpec[] = [];
  if (tab === "box") {
    for (const m of llms.filter((x) => x.enabled)) {
      rows.push({
        key: m.id,
        name: engineModelName(m.label),
        kind: "text",
        meta: llmMeta(m, tab),
        // A served model that is somehow off keeps its switch, so it can be put back on.
        control:
          m.id === servingId && m.available ? (
            <span className="llm-row-lock">Serving</span>
          ) : (
            <LlmSwitch model={m} busy={busy.has(m.id)} onSetAvailable={onSetAvailable} />
          ),
      });
    }
    for (const m of imgs.filter((x) => x.enabled)) {
      rows.push({
        key: m.id,
        name: m.label,
        kind: kindOf(m),
        meta: imageMeta(m, tab),
        control: m.switchable ? <ModelSwitch model={m} onDone={onImageRefresh} /> : null,
      });
    }
  } else {
    for (const m of llms) {
      rows.push({
        key: m.id,
        name: engineModelName(m.label),
        kind: "text",
        meta: llmMeta(m, tab),
        control: (
          <LlmCatalogControl
            model={m}
            serving={m.id === servingId}
            busy={busy.has(m.id)}
            onInstall={onInstall}
            onUninstall={onUninstall}
          />
        ),
      });
    }
    for (const m of catalogImageModels(imgs)) {
      rows.push({
        key: m.id,
        name: pairName(m, imgs),
        kind: kindOf(m),
        meta: imageMeta(m, tab),
        control: imgHosting ? (
          <ImageDownloadRow
            onDone={onImageRefresh}
            follows={(t) => {
              const [verb, ...ids] = t.split(" ");
              return (verb === "download" || verb === "remove") && ids.includes(m.id);
            }}
            action={(own) => optInAction(m, own)}
          />
        ) : null,
      });
    }
  }
  const shown = rows.filter((r) => filter === "all" || r.kind === filter);
  const queued = llms.filter((m) => !m.enabled && m.queued);
  const removing = llms.filter((m) => m.enabled && m.remove_queued);
  const queuedGb = queued.reduce((sum, m) => sum + m.size_gb, 0);
  const pending = queued.length > 0 || removing.length > 0 || downloadState !== "idle";
  return (
    <section className="llm-group llm-card" aria-label="Models">
      <h2 className="llm-card-title">Models</h2>
      <div className="llm-models-tabs">
        <OmniTabs
          label="Models"
          active={tab}
          onTab={setTab}
          tabs={[
            { id: "box", label: "On the box", icon: "installed" },
            { id: "catalog", label: "Catalog", icon: "catalog" },
          ]}
        />
      </div>
      <fieldset className="seg-row llm-models-filter" aria-label="Show">
        {MODEL_FILTERS.map(([id, label]) => (
          <button
            key={id}
            type="button"
            className={`seg${filter === id ? " seg-on" : ""}`}
            aria-pressed={filter === id}
            onClick={() => setFilter(id)}
          >
            {label}
          </button>
        ))}
      </fieldset>
      <div className="llm-models-list">
        {shown.map((r) => (
          <div key={r.key} className="llm-img-row llm-model-row">
            <div className="llm-img-name">
              {r.name}
              <span
                className={`llm-chip llm-chip-${r.kind === "text" ? "text" : r.kind === "music" ? "music" : "imggen"}`}
              >
                {r.kind}
              </span>
            </div>
            <div className="llm-img-meta">{r.meta}</div>
            <div className="llm-model-ctl">{r.control}</div>
            <FxError text={rowErrors.get(r.key)} />
          </div>
        ))}
        {shown.length === 0 && (
          <p className="llm-local-hint">
            {tab === "box" ? "No models of this kind on the box." : "No models of this kind."}
          </p>
        )}
        {image && !image.enabled && filter !== "text" && (
          <p className="llm-local-hint">Image generation is off on this box.</p>
        )}
        {!hostingEnabled && (filter === "all" || filter === "text") && (
          <p className="llm-local-hint">On-box language models are off on this box.</p>
        )}
      </div>
      {tab === "catalog" && pending && (
        <div className="llm-local-queue">
          <div className="llm-local-queue-text">
            <b>
              {[
                queued.length > 0 && `${queued.length} to download · ${Math.round(queuedGb)} GB`,
                removing.length > 0 && `${removing.length} to remove`,
              ]
                .filter(Boolean)
                .join(" · ") || "Language models"}
            </b>
            <span>
              {downloadState === "running"
                ? downloadTail || "Downloading weights…"
                : downloadState === "failed"
                  ? `Download failed: ${downloadTail || "check the Ops screen"}`
                  : "Starts on Download; tap again to retry."}
            </span>
          </div>
          <button
            type="button"
            className="llm-local-btn load"
            disabled={downloadState === "running"}
            onClick={onDownload}
          >
            {downloadState === "running"
              ? "Working…"
              : queued.length > 0
                ? "Download now"
                : "Apply now"}
          </button>
        </div>
      )}
    </section>
  );
}

// A destructive action button that requires a second tap to confirm — replaces a
// browser confirm() dialog for the weight-deleting Uninstall/Remove. First tap arms it
// (the label flips to "Confirm?"); a second tap within a few seconds fires onConfirm,
// otherwise it disarms itself. Local state, so each row's button arms independently.
function ConfirmButton({
  label,
  busy,
  onConfirm,
}: {
  label: string;
  busy: boolean;
  onConfirm: () => void;
}) {
  const [armed, setArmed] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    [],
  );
  function onClick() {
    if (timer.current) clearTimeout(timer.current);
    if (armed) {
      setArmed(false);
      onConfirm();
    } else {
      setArmed(true);
      timer.current = setTimeout(() => setArmed(false), 3000);
    }
  }
  return (
    <button
      type="button"
      className={`llm-local-btn danger${armed ? " armed" : ""}`}
      disabled={busy}
      aria-label={armed ? `Confirm ${label.toLowerCase()}` : label}
      onClick={onClick}
    >
      {busy ? "…" : armed ? "Confirm?" : label}
    </button>
  );
}

// How long the image model stays loaded after a render. "Never" is for an RPG
// session's run of scene art: it holds ~16 GB until Free, Stop or a shorter time.
const KEEP_WARM_CHOICES: Array<[number, string]> = [
  [0, "Unload right away"],
  [120, "2 minutes"],
  [300, "5 minutes"],
  [600, "10 minutes"],
  [1800, "30 minutes"],
  [3600, "1 hour"],
  [14400, "4 hours"],
  [-1, "Never (until freed)"],
];

function KeepWarmRow() {
  const [seconds, setSeconds] = useState<number | null>(null);
  useEffect(() => {
    api
      .getImageKeepWarm()
      .then(setSeconds)
      .catch(() => {});
  }, []);
  if (seconds === null) return null;
  const known = KEEP_WARM_CHOICES.some(([v]) => v === seconds);
  return (
    <div className="llm-fx-replay llm-img-keepwarm">
      <span className="llm-fx-replay-text">
        <span className="llm-member-name">Keep loaded after a render</span>
        <span className="llm-fx-replay-hint">
          Longer makes the next picture quicker; shorter gives the memory back sooner.
        </span>
      </span>
      <select
        className="llm-select llm-fx-select"
        aria-label="Keep the image model loaded after a render"
        value={seconds}
        onChange={(e) => {
          const next = Number(e.target.value);
          api
            .setImageKeepWarm(next)
            .then(setSeconds)
            // Show what is stored rather than a choice that may not have saved.
            .catch(() =>
              api
                .getImageKeepWarm()
                .then(setSeconds)
                .catch(() => {}),
            );
        }}
      >
        {!known && <option value={seconds}>{seconds} s</option>}
        {KEEP_WARM_CHOICES.map(([v, label]) => (
          <option key={v} value={v}>
            {label}
          </option>
        ))}
      </select>
    </div>
  );
}

// The last meaningful line of a one-shot's log, for a one-line progress readout.
function lastLine(tail: string): string {
  const lines = tail.split("\n").filter((l) => l.trim() !== "");
  return (lines.at(-1) ?? "").trim();
}

interface ProvisionAction {
  run: () => Promise<void>;
  idle: string;
  busy: string;
  retry: string;
  note: string;
  stopped: string;
  danger: boolean;
}

const WHOLE_SET: ProvisionAction = {
  run: () => api.provisionImageModel(),
  idle: "Download image model",
  busy: "Downloading…",
  retry: "Retry download",
  note: "About 16 GB, once. ComfyUI starts when it is in.",
  stopped: "The download stopped",
  danger: false,
};

// One run can be several rows' (klein's generate and edit go together), so a row that starts or
// polls one tells the others; each row still shows only a run that `follows` it.
const PROVISION_EVENT = "jbrain:image-provision";
function shareProvision(s: ImageProvisionStatus): void {
  window.dispatchEvent(new CustomEvent<ImageProvisionStatus>(PROVISION_EVENT, { detail: s }));
}

// A provision one-shot's button and its live log line: the whole set's Download (the
// catalog's weights synced, then ComfyUI started, shown while a recommended model is missing,
// so a box never waits on an Ops → Update), or one opt-in model's Download or Remove. Attaches
// to its run already going (another tab, or the debug API) instead of starting a second.
function ImageDownloadRow({
  onDone,
  follows = (target) => target === "",
  action = () => WHOLE_SET,
}: {
  onDone: () => void;
  /** Whether a run (its status `target`: "" the whole set, "download <id>" or "remove <id>")
   * is this row's: the one-shot is shared, and another row's run must never show here. */
  follows?: (target: string) => boolean;
  /** What the button does, given this row's own latest run (null when it has none). */
  action?: (own: ImageProvisionStatus | null) => ProvisionAction;
}) {
  const [shared, setStatus] = useState<ImageProvisionStatus | null>(null);
  const [error, setError] = useState("");
  const [armed, setArmed] = useState(false);
  const armTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(
    () => () => {
      if (armTimer.current) clearTimeout(armTimer.current);
    },
    [],
  );
  const status = shared && follows(shared.target ?? "") ? shared : null;
  const running = status?.state === "running";
  const { run, idle, busy, retry, note, stopped, danger } = action(status);
  // The parent re-renders on its own 4 s settings poll with a fresh callback each time; a
  // ref keeps that from restarting (and so starving) this poll's interval.
  const doneRef = useRef(onDone);
  doneRef.current = onDone;
  useEffect(() => {
    let live = true;
    api
      .imageProvisionStatus()
      .then((s) => live && setStatus(s))
      .catch(() => {});
    const heard = (e: Event) => setStatus((e as CustomEvent<ImageProvisionStatus>).detail);
    window.addEventListener(PROVISION_EVENT, heard);
    return () => {
      live = false;
      window.removeEventListener(PROVISION_EVENT, heard);
    };
  }, []);
  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => {
      api
        .imageProvisionStatus()
        .then((s) => {
          shareProvision(s);
          if (s.state !== "running") doneRef.current();
        })
        .catch(() => {});
    }, 5000);
    return () => window.clearInterval(timer);
  }, [running]);
  const start = () => {
    // Remove deletes gigabytes in one tap otherwise: the first tap arms it, as elsewhere.
    if (danger && !armed) {
      setArmed(true);
      armTimer.current = setTimeout(() => setArmed(false), 3000);
      return;
    }
    if (armTimer.current) clearTimeout(armTimer.current);
    setArmed(false);
    setError("");
    let refused = "";
    run()
      .catch((e: unknown) => {
        refused =
          e instanceof ApiError && e.status === 409
            ? `${e.message || "Another operation is running"}. Try again when it finishes.`
            : e instanceof Error
              ? e.message
              : String(e);
      })
      .then(() => api.imageProvisionStatus())
      .then((s) => {
        shareProvision(s);
        const mine = follows(s.target ?? "");
        // A 409 from this same run going elsewhere just attaches to it; any other holder
        // (another model's run, an update, an LLM download, an engine switch) is said out loud.
        if (refused && !(mine && s.state === "running")) setError(refused);
        // A download with nothing to fetch can finish before the first poll.
        else if (!refused && mine && s.state === "exited") doneRef.current();
      })
      .catch(() => {});
  };
  const failed = status?.state === "exited" && status.exit_code !== 0;
  return (
    <div className="llm-img-download">
      <button
        type="button"
        className={`llm-local-btn ${danger ? `danger${armed ? " armed" : ""}` : "load"}`}
        disabled={running}
        aria-label={armed ? `Confirm ${idle.toLowerCase()}` : undefined}
        onClick={start}
      >
        {running ? busy : armed ? "Confirm?" : failed ? retry : idle}
      </button>
      <span className={`llm-img-download-note${running || failed ? "" : " idle"}`}>
        {running
          ? lastLine(status.log_tail) || "Starting…"
          : failed
            ? `${stopped}: ${lastLine(status.log_tail)}`
            : note}
      </span>
      {error && <span className="llm-img-download-note bad">{error}</span>}
    </div>
  );
}

// The image section's service control row: ComfyUI's reachability status plus its
// Start / Stop / Free controls, the keep-warm picker, and Download while the catalog's
// model is missing. The catalog rows render below it.
function ImageServiceRow({
  image,
  onFree,
  onStart,
  onStop,
  onRefresh,
}: {
  image: ImageSettings;
  onFree: () => void;
  onStart: () => void;
  onStop: () => void;
  onRefresh: () => void;
}) {
  // `enabled` is "every file on disk"; disk_gb is set by the first file alone, which would
  // hide this row halfway through a download. Only the recommended set counts: an opt-in
  // model (YuE2) has its own Download on its row, and this one never fetches it, nor a model the
  // owner removed on purpose.
  const missing =
    image.enabled && image.models.some((m) => m.recommended && !m.enabled && !m.removed);
  const state = image.reachable ? "running" : image.enabled ? "stopped" : "off";
  return (
    <div className={`onbox-svc llm-img llm-img-${state}`}>
      <div className="llm-img-head">
        <span className="llm-img-title">Image · ComfyUI</span>
        <span className={`llm-img-state ${state}`}>{state}</span>
        <div className="llm-img-acts">
          {image.reachable ? (
            <>
              <button type="button" className="llm-local-btn" onClick={onFree}>
                Free
              </button>
              <button type="button" className="llm-local-btn danger" onClick={onStop}>
                Stop
              </button>
            </>
          ) : image.enabled ? (
            <button type="button" className="llm-local-btn load" onClick={onStart}>
              Start
            </button>
          ) : null}
        </div>
      </div>
      {missing && <ImageDownloadRow onDone={onRefresh} />}
      {image.enabled && <KeepWarmRow />}
    </div>
  );
}

// An opt-in model's run, while it goes or after it failed, keeps its own verb (Retry
// remove, Retry download: a cut-off download resumes). Otherwise any file on disk offers
// Remove, so a half-done remove, or a download given up on, can still be freed.
function optInAction(m: ImageModelInfo, own: ImageProvisionStatus | null): ProvisionAction {
  const pending =
    own && (own.state === "running" || (own.state === "exited" && own.exit_code !== 0));
  // A recommended model counts as on the box only when whole: its Remove keeps a file another
  // model reads (the klein VAE), and that file alone must not hide its Download for good. An
  // opt-in model's own folder, even half there, is still offered to Remove.
  const onBox = m.recommended ? m.enabled : m.disk_gb != null;
  const remove = pending ? (own.target ?? "").startsWith("remove ") : onBox;
  return remove
    ? {
        run: () => api.removeImageModel(m.id),
        idle: "Remove",
        busy: "Removing…",
        retry: "Retry remove",
        // klein's generate and edit are one set of files, so they go and come back together.
        note:
          m.kind === "generate" || m.kind === "edit"
            ? `Deletes its files, and ${m.kind === "edit" ? "generate" : "edit"}'s with it, keeping any file another model reads; Download brings both back.`
            : "Deletes its files, keeping any file another model reads; Download brings it back.",
        stopped: "The remove stopped",
        danger: true,
      }
    : {
        run: () => api.downloadImageModel(m.id),
        idle: "Download",
        busy: "Downloading…",
        retry: "Retry download",
        note: `About ${m.size_gb} GB.`,
        stopped: "The download stopped",
        danger: false,
      };
}

// An image or music model's on/off switch (owner, 2026-12-20). Off keeps the weights; the Music screen and
// jerv pass the model over and every render refuses it. Shown as switched at once; the drawer's
// reload only moves it when the stored value itself changes, so a saved flip never snaps back
// while that reload is on its way. A failed save puts it back.
function ModelSwitch({ model, onDone }: { model: ImageModelInfo; onDone: () => void }) {
  const [on, setOn] = useState(!model.off);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    setOn(!model.off);
  }, [model.off]);
  async function flip(): Promise<void> {
    const next = !on;
    setOn(next);
    setSaving(true);
    setError("");
    try {
      await api.switchImageModel(model.id, next);
      onDone();
    } catch {
      setOn(!next);
      setError("Couldn't save that; try again.");
    } finally {
      setSaving(false);
    }
  }
  return (
    <span className="llm-img-switch">
      {error && <span className="llm-img-download-note bad">{error}</span>}
      <button
        type="button"
        role="switch"
        aria-checked={on}
        aria-label={`Use ${model.label}`}
        className={`settings-switch${on ? " on" : ""}`}
        disabled={saving}
        onClick={() => void flip()}
      >
        <span className="knob" />
      </button>
    </span>
  );
}
