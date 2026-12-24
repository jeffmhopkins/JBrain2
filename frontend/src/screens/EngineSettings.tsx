// Server settings → Engine & models: the owner-wide choices for the on-box chat engine (settings
// sweep W2, mock docs/mocks/settings-sweep/Main.dc.html "engine"). How hard it thinks and whether
// it sees its earlier thinking, the memory a load keeps free, whether a model moved aside comes
// back, and when every chat compacts. What is per model (context, KV, cache RAM, on/off,
// install) stays on the Models screen, and switching the engine stays on Ops → Engine: a switch
// is an operation with live progress, smoke checks and a rollback, not a standing preference.

import { type ReactNode, useEffect, useRef, useState } from "react";
import type { AppSettings, EngineEffortInfo, LlmSettings, ReasoningEffort } from "../api/client";
import { api } from "../api/client";
import { fmtCells } from "../components/ContextSheet";
import { engineGlance } from "../components/LocalEngineCard";
import { PickOne } from "../components/PickOne";
import { SettingLine, SettingsSub } from "../components/SettingsList";
import { openEngineCard, useEngineSnapshot } from "../engineState";
import { engineModelName } from "./LLMSettingsScreen";

// What each level means on the engine's model, named the way the owner thinks of it. The
// model's own default is offered once, as Default, so a level equal to it is not listed twice.
const THINKING_NAME: Record<ReasoningEffort, string> = {
  none: "Off",
  low: "Light",
  medium: "Medium",
  high: "High",
};

// Presets for the residency free-RAM floor (fraction kept free). 12.5% / 15% are the tuned
// runbook values; the wider band lets a box trade co-residence room against freeze safety.
const FREE_RAM_PRESETS = [0.05, 0.1, 0.125, 0.15, 0.2, 0.25, 0.3];
const freeRamPct = (f: number) => `${+(f * 100).toFixed(1)}%`;

// The compaction levels on offer. A chat's own window caps them on the box (95% of it), and the
// box keeps Suggest between the trim level and Compact by itself, so one list serves every chat.
// The box takes 0 (the window's default) or 128k..4M; the list runs to 4M, as the old per-chat
// sheet ran to its window's top, so a long-window model is not capped at 1M here.
const COMPACT_PRESETS = [
  128, 192, 256, 320, 384, 448, 512, 640, 768, 896, 1024, 1536, 2048, 3072, 4096,
].map((k) => k * 1024);

type CompactLevel = "suggest" | "force";
const COMPACT_FAILED = "The box didn't take that. Try again.";

export function useEngineSettings() {
  const [llm, setLlm] = useState<LlmSettings | null>(null);
  // Keyed writes in flight; each control locks while its own is out.
  const [busy, setBusy] = useState<Set<string>>(new Set());
  // The box's refusal for a row's last write (a 422 names why), shown under it.
  const [errors, setErrors] = useState<Map<string, string>>(new Map());
  // The owner's compaction levels; null is the window's default. undefined until read.
  const [compact, setCompact] = useState<Record<CompactLevel, number | null> | undefined>(
    undefined,
  );
  const [compactError, setCompactError] = useState<string | null>(null);
  // Every write returns the whole snapshot; an earlier one's answer must not land over a later.
  const putSeq = useRef(0);

  useEffect(() => {
    let live = true;
    api
      .getLlmSettings()
      .then((s) => {
        if (live) setLlm(s);
      })
      .catch(() => {});
    return () => {
      live = false;
    };
  }, []);

  /** Takes the compaction levels from the screen's one /api/settings read. */
  function apply(s: AppSettings) {
    setCompact({
      suggest: s.llm_compact_suggest_tokens ?? null,
      force: s.llm_compact_force_tokens ?? null,
    });
  }

  function applyDefaults() {
    setCompact({ suggest: null, force: null });
  }

  const mark = (key: string, on: boolean) =>
    setBusy((b) => {
      const next = new Set(b);
      if (on) next.add(key);
      else next.delete(key);
      return next;
    });
  const setError = (key: string, err: unknown) =>
    setErrors((prev) => {
      const next = new Map(prev);
      if (err === null) next.delete(key);
      else next.set(key, err instanceof Error ? err.message : String(err));
      return next;
    });

  /** One keyed write. `take` picks what of the returned snapshot to keep. */
  function write(
    key: string,
    call: () => Promise<LlmSettings>,
    take: (prev: LlmSettings, got: LlmSettings) => LlmSettings = (_p, got) => got,
  ) {
    mark(key, true);
    setError(key, null);
    const seq = ++putSeq.current;
    call()
      .then((got) => {
        if (seq === putSeq.current) setLlm((prev) => (prev ? take(prev, got) : got));
      })
      .catch((err: unknown) => setError(key, err))
      .finally(() => mark(key, false));
  }

  // Only the levels are taken from an engine write: nothing else here changes with it.
  const levels = (prev: LlmSettings, got: LlmSettings) => ({
    ...prev,
    engine_efforts: got.engine_efforts,
  });

  function setThinking(engine: string, level: ReasoningEffort | null) {
    write("thinking", () => api.setEngineThinking(engine, level), levels);
  }

  function setReplay(engine: string, on: boolean) {
    write("replay", () => api.setEngineReplay(engine, on), levels);
  }

  // Null clears the override back to the box's default.
  function setFreeRam(fraction: number | null) {
    write("free-ram", () => api.setFreeRamFraction(fraction));
  }

  function setAutoRestore(on: boolean) {
    write("auto-restore", () => api.setAutoRestore(on));
  }

  // 0 stores "the window's default", so the level follows the model if it changes.
  function setCompactLevel(level: CompactLevel, tokens: number) {
    if (compact === undefined) return;
    const before = compact;
    setCompact({ ...compact, [level]: tokens || null });
    setCompactError(null);
    api
      .updateSettings(
        level === "suggest"
          ? { llm_compact_suggest_tokens: tokens }
          : { llm_compact_force_tokens: tokens },
      )
      .catch(() => {
        setCompact(before);
        setCompactError(COMPACT_FAILED);
      });
  }

  return {
    llm,
    busy,
    errors,
    compact,
    compactError,
    apply,
    applyDefaults,
    setThinking,
    setReplay,
    setFreeRam,
    setAutoRestore,
    setCompactLevel,
  };
}

export type EngineSettings = ReturnType<typeof useEngineSettings>;

/** The engine that serves, and its thinking: the one the engine runs, else the first listed. */
function servingEffort(llm: LlmSettings | null): [string, EngineEffortInfo] | null {
  const all = Object.entries(llm?.engine_efforts ?? {});
  return all.find(([, info]) => info.active) ?? all[0] ?? null;
}

function compactText(n: number | null): string {
  return n === null ? "Default" : fmtCells(n);
}

/** The closed Engine & models row: the engine, and its thinking once read. */
export function engineSummary(e: EngineSettings, engineWord: string): string {
  const fx = servingEffort(e.llm);
  if (!fx) return engineWord;
  const level = fx[1].level ?? null;
  return `${engineWord} · thinking ${level === null ? "default" : THINKING_NAME[level].toLowerCase()}`;
}

/** The word the engine tile uses, so this row and Ops never disagree. */
export function useEngineWord(): string {
  const snap = useEngineSnapshot();
  return engineGlance(snap.state, snap.error, snap.dismissed).word;
}

export function EngineLines({
  e,
  engineWord,
}: { e: EngineSettings; engineWord: string }): ReactNode {
  const fx = servingEffort(e.llm);
  const hosting = e.llm?.local_hosting_enabled ?? false;
  return (
    <>
      <SettingsSub
        title="The chat engine"
        sub="Per-model sizes (context, KV cache, cache RAM) stay on the Models screen."
      />
      <SettingLine
        id="engine"
        title="Engine"
        value={engineWord}
        hint="Switching unloads the current model first. Ops → Engine runs the switch and shows how it goes."
      >
        <button type="button" className="plan-mini" onClick={() => openEngineCard()}>
          Open Ops → Engine
        </button>
      </SettingLine>
      {fx && <ThinkingLine e={e} engine={fx[0]} info={fx[1]} />}
      {hosting && e.llm && (
        <>
          <FreeRamLine e={e} freeRam={e.llm.free_ram} />
          <SettingLine
            id="restore"
            title="Bring a moved-aside model back"
            value={e.llm.auto_restore ? "On" : "Off"}
            changed={!e.llm.auto_restore}
            hint={
              e.llm.auto_restore
                ? "A model moved aside for a render comes back when the turn ends."
                : "Off: a model moved aside loads again only when a turn needs it."
            }
          >
            <PickOne
              label="Bring a moved-aside model back"
              value={e.llm.auto_restore ? "on" : "off"}
              onPick={(k) => e.setAutoRestore(k === "on")}
              options={[
                { key: "on", label: "On", disabled: e.busy.has("auto-restore") },
                { key: "off", label: "Off", disabled: e.busy.has("auto-restore") },
              ]}
            />
            <RowError text={e.errors.get("auto-restore")} />
          </SettingLine>
        </>
      )}
      <CompactLine e={e} />
    </>
  );
}

function RowError({ text }: { text: string | undefined }): ReactNode {
  if (!text) return null;
  return (
    <p className="settings-meta settings-error" role="alert">
      {text}
    </p>
  );
}

// The engine's one thinking level and its replay switch. The model is fixed and fast, so every
// task runs at ONE level: its own recommended thinking unless the owner picks lighter (owner,
// 2026-12-23). A per-call level (a chat turn's pick, GrowBot's dial) still wins.
function ThinkingLine({
  e,
  engine,
  info,
}: {
  e: EngineSettings;
  engine: string;
  info: EngineEffortInfo;
}): ReactNode {
  const level = info.level ?? null;
  const modelDefault = info.model_default ?? null;
  // The default is offered as Default; a stored level the model no longer takes stays listed
  // so the pick can show it.
  const offered = info.levels.filter((l) => l !== modelDefault);
  if (level !== null && !offered.includes(level)) offered.push(level);
  const modelLabel = info.model_label ? engineModelName(info.model_label) : null;
  const subject = modelLabel ?? "The engine's model";
  const short = modelLabel?.split(" ")[0] ?? "the model";
  const replayOn = info.replay_reasoning ?? true;
  const replaySupported = info.replay_supported ?? false;
  const thinkingHint =
    level === null
      ? `Every task thinks as ${short} recommends. A chat's own pick still wins.`
      : level === "none"
        ? "No task thinks first. A chat's own pick still wins."
        : `Every task thinks at ${THINKING_NAME[level].toLowerCase()}. A chat's own pick still wins.`;
  const replayHint = !replaySupported
    ? `${subject}'s template can't be shown its earlier thinking, so this changes nothing.`
    : replayOn
      ? `${subject} sees its own reasoning from earlier steps.`
      : "Off: earlier steps go back to the model without their thinking.";
  const lockLevel = e.busy.has("thinking");
  const lockReplay = e.busy.has("replay") || !replaySupported;
  return (
    <SettingLine
      id="thinking"
      title="Thinking"
      value={level === null ? "Default" : THINKING_NAME[level]}
      changed={level !== null}
      hint={thinkingHint}
    >
      {!info.active && (
        <p className="settings-meta">
          {info.label} isn't serving. This level is kept and applies the next time it does.
        </p>
      )}
      <PickOne
        label="Thinking"
        value={level ?? "default"}
        onPick={(k) => e.setThinking(engine, k === "default" ? null : (k as ReasoningEffort))}
        options={[
          { key: "default", label: "Default", title: `${short}'s default`, disabled: lockLevel },
          ...offered.map((l) => ({ key: l, label: THINKING_NAME[l], disabled: lockLevel })),
        ]}
      />
      <RowError text={e.errors.get("thinking")} />
      {/* An older server sends no toggle; it always replayed where the template allowed. */}
      {info.replay_reasoning !== undefined && (
        <>
          <PickOne
            label="Keep earlier thinking"
            value={replayOn ? "on" : "off"}
            onPick={(k) => e.setReplay(engine, k === "on")}
            options={[
              { key: "on", label: "Replay on", disabled: lockReplay },
              { key: "off", label: "Replay off", disabled: lockReplay },
            ]}
          />
          <p className="sl-hint">{replayHint}</p>
          <RowError text={e.errors.get("replay")} />
        </>
      )}
    </SettingLine>
  );
}

// How much RAM a load keeps free: the evictor holds this fraction free before every local
// load. Lower fits more models at once; higher keeps more room against the kernel-reclaim freeze.
function FreeRamLine({
  e,
  freeRam,
}: {
  e: EngineSettings;
  freeRam: { fraction: number; default: number; override: number | null };
}): ReactNode {
  // The effective and default values are always offered, so a hand-set one stays pickable.
  const options = Array.from(
    new Set([...FREE_RAM_PRESETS, freeRam.fraction, freeRam.default]),
  ).sort((a, b) => a - b);
  const locked = e.busy.has("free-ram");
  return (
    <SettingLine
      id="ram"
      title="Free memory to keep"
      value={freeRamPct(freeRam.fraction)}
      changed={freeRam.fraction !== freeRam.default}
      hint="Kept free before every model load. Lower fits more models at once; higher keeps more room against a freeze."
    >
      <PickOne
        label="Free memory to keep"
        value={String(freeRam.fraction)}
        onPick={(k) => {
          const next = Number(k);
          // Picking the default clears the override rather than storing it.
          e.setFreeRam(next === freeRam.default ? null : next);
        }}
        options={options.map((f) => ({
          key: String(f),
          label: freeRamPct(f),
          sub: f === freeRam.default ? "default" : undefined,
          disabled: locked,
        }))}
      />
      <RowError text={e.errors.get("free-ram")} />
    </SettingLine>
  );
}

function CompactLine({ e }: { e: EngineSettings }): ReactNode {
  const c = e.compact;
  const pick = (level: CompactLevel, label: string) => {
    const current = c?.[level] ?? null;
    const other = level === "suggest" ? (c?.force ?? null) : (c?.suggest ?? null);
    // Suggest offers nothing past the owner's own auto level, nor auto anything under suggest.
    const fits = (n: number) =>
      other === null || (level === "suggest" ? n <= other : n >= other) || n === current;
    const choices = Array.from(new Set([...COMPACT_PRESETS, ...(current ? [current] : [])]))
      .filter(fits)
      .sort((a, b) => a - b);
    return (
      <label className="settings-field">
        {label}
        <select
          value={current ?? 0}
          disabled={c === undefined}
          onChange={(ev) => e.setCompactLevel(level, Number(ev.target.value))}
        >
          <option value={0}>Default (follows the chat's window)</option>
          {choices.map((n) => (
            <option key={n} value={n}>
              {fmtCells(n)} tokens
            </option>
          ))}
        </select>
      </label>
    );
  };
  return (
    <SettingLine
      id="compact"
      title="Compact long chats"
      value={c === undefined ? "…" : `${compactText(c.suggest)} · ${compactText(c.force)}`}
      changed={c !== undefined && (c.suggest !== null || c.force !== null)}
      hint="For every chat. Its Context sheet shows where it stands; the box keeps both under 95% of a chat's window."
    >
      {pick("suggest", "Suggest compacting at")}
      {pick("force", "Compact by itself at")}
      {e.compactError && (
        <p className="settings-meta settings-error" role="alert">
          {e.compactError}
        </p>
      )}
    </SettingLine>
  );
}
