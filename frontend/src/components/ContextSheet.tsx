// The composer's Context sheet (DESIGN.md "Conversation-surface foot"), opened by tapping the
// context meter. Live slots: the chat's model, two shares of the shared KV pool (what this chat
// holds, what everything holds), the warm prefixes, and the conversation slots as the release
// queue, with the idle timeout's control. Disk cache: every prompt cache saved on the SSD, named
// by the chat it belongs to. Binding mocks: docs/mocks/context-sheet/ (owner-approved v4) and,
// for the Live tab's pool, docs/mocks/warm-slot-pool/c-queue.html (owner's pick, 2026-12-06).
// Above the tiles, the chat's compaction card: docs/mocks/compaction/ (owner-approved 2026-12-06).

import { type ReactNode, useEffect, useId, useState } from "react";
import type { ContextUsage } from "../agent/useFullBrain";
import {
  type CompactionView,
  type ContextPool,
  type ContextSlot,
  type ContextStream,
  type DiskConversation,
  type DiskPrefix,
  type EngineCache,
  type SessionContextView,
  api,
} from "../api/client";
import { Sheet } from "./Sheet";

// How often the open sheet re-reads the pool: slots fill and empty while the owner watches.
const REFRESH_MS = 3000;

type Tab = "live" | "disk";

interface Props {
  sessionId: string;
  /** The chat's own recorded per-slot fill: what the Live tab lists when the route has no
   * shared pool to read (a cloud model), or before the first read lands. */
  usage: ContextUsage;
  onClose: () => void;
  /** Injected in tests; the real read otherwise. */
  load?: (
    sessionId: string,
    opts: { disk: boolean },
  ) => Promise<SessionContextView>;
  /** The chat's next turn compacts first; the card's Compact now and Cancel set it. Absent:
   * no compaction card (a chat on a picked model, whose levels the sheet cannot read). */
  compactRequested?: boolean;
  onCompactRequest?: ((on: boolean) => void) | undefined;
  /** Stores the idle timeout in minutes; injected in tests. The sheet's route is owner-only,
   * like the setting, so whoever sees the sheet may change it. */
  setIdleTimeout?: (minutes: number) => Promise<unknown>;
  /** Stores one of the owner's compaction levels in tokens, 0 for the window's default;
   * injected in tests. */
  setCompactLevel?: (level: CompactLevel, tokens: number) => Promise<unknown>;
}

const saveIdleTimeout = (minutes: number) =>
  api.updateSettings({ llm_slot_idle_timeout_min: minutes });

type CompactLevel = "suggest" | "force";

const saveCompactLevel = (level: CompactLevel, tokens: number) =>
  api.updateSettings(
    level === "suggest"
      ? { llm_compact_suggest_tokens: tokens }
      : { llm_compact_force_tokens: tokens },
  );

/** The chat's prompt as it stands now. The server's figure is the chat slot's fill when its
 * last turn settled, so a turn running now, or a chat's first, read 0 or the turn before. The
 * stream's own count and the engine's fill of this chat's own conversation slot (not a
 * research child's) both move while the turn runs; whichever has got further is the prompt now.
 * The meter's own figure counts as the stream's when it names the chat's slot, so the two read
 * the same while a plan step grows the chat (`chatHeadline`). */
export function livePrompt(
  c: CompactionView,
  pool: ContextPool | null | undefined,
  usage: ContextUsage,
): number {
  const headline = usage.slot === "interactive" ? usage.used : 0;
  const streamed = Math.max(usage.slots?.interactive?.used ?? 0, headline);
  const held = (pool?.slots ?? [])
    .filter(
      (s) =>
        s.mine && s.role === "interactive" && stateOf(s) === "conversation",
    )
    .reduce((a, s) => Math.max(a, s.used ?? 0), 0);
  const live = Math.max(streamed, held);
  return live > 0 ? live : c.prompt;
}

export function ContextSheet({
  sessionId,
  usage,
  onClose,
  load = api.sessionContext,
  compactRequested = false,
  onCompactRequest,
  setIdleTimeout = saveIdleTimeout,
  setCompactLevel = saveCompactLevel,
}: Props) {
  const [tab, setTab] = useState<Tab>("live");
  const [view, setView] = useState<SessionContextView | null>(null);
  const [failed, setFailed] = useState(false);
  const [diskRead, setDiskRead] = useState(false);

  // Reads are chained, the next one scheduled only once the last settles, so a slow box
  // never piles up requests or lets an older answer land over a newer one. The SSD walk and
  // the chat-title lookup behind it run only while the Disk tab shows; the Live tab keeps
  // the last disk answer it had.
  useEffect(() => {
    let stale = false;
    let timer: number | undefined;
    const disk = tab === "disk";
    const read = () => {
      load(sessionId, { disk })
        .then((v) => {
          if (stale) return;
          setView((prev) => (disk ? v : { ...v, disk: prev?.disk ?? null }));
          if (disk) setDiskRead(true);
          setFailed(false);
        })
        .catch(() => {
          if (!stale) setFailed(true);
        })
        .finally(() => {
          if (!stale) timer = window.setTimeout(read, REFRESH_MS);
        });
    };
    read();
    return () => {
      stale = true;
      window.clearTimeout(timer);
    };
  }, [sessionId, load, tab]);

  return (
    <Sheet title="Context" onClose={onClose}>
      <div
        className="seg-row ctxs-tabs"
        role="tablist"
        aria-label="Context view"
      >
        {(["live", "disk"] as const).map((t) => (
          <button
            key={t}
            type="button"
            role="tab"
            id={`ctxs-tab-${t}`}
            aria-controls="ctxs-panel"
            aria-selected={tab === t}
            className={`seg${tab === t ? " seg-on" : ""}`}
            onClick={() => setTab(t)}
          >
            <span>{t === "live" ? "Live slots" : "Disk cache"}</span>
          </button>
        ))}
      </div>
      <div id="ctxs-panel" role="tabpanel" aria-labelledby={`ctxs-tab-${tab}`}>
        {tab === "live" ? (
          <LiveTab
            view={view}
            usage={usage}
            setIdleTimeout={setIdleTimeout}
            compaction={
              view?.compaction && onCompactRequest ? (
                <CompactionCard
                  key={sessionId}
                  sessionId={sessionId}
                  c={{
                    ...view.compaction,
                    prompt: livePrompt(view.compaction, view.pool, usage),
                  }}
                  requested={compactRequested}
                  onRequest={onCompactRequest}
                  setLevel={setCompactLevel}
                />
              ) : null
            }
          />
        ) : (
          <DiskTab disk={view?.disk ?? null} loading={!diskRead && !failed} />
        )}
      </div>
      {failed && view === null && (
        <p className="ctxs-empty">The box didn't answer. Retrying…</p>
      )}
    </Sheet>
  );
}

// ---- formatting -------------------------------------------------------------------------

// Pool sizes and caps are powers of two, so k and M are binary here: a 2^21 pool reads "2M".
export function fmtCells(n: number): string {
  if (n <= 0) return "0";
  if (n >= 1_048_576 * 0.95)
    return `${(n / 1_048_576).toFixed(1).replace(/\.0$/, "")}M`;
  return `${Math.max(1, Math.round(n / 1024))}k`;
}

export function fmtGb(bytes: number): string {
  return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
}

/** "Today 4:31 PM", "Yesterday 7:48 PM", "Wed 8:20 PM", or a date past a week. */
export function fmtWhen(epochS: number, now: Date = new Date()): string {
  const d = new Date(epochS * 1000);
  const time = d.toLocaleTimeString(undefined, {
    hour: "numeric",
    minute: "2-digit",
  });
  const startOf = (x: Date) =>
    new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const days = Math.round((startOf(now) - startOf(d)) / 86_400_000);
  if (days <= 0) return `Today ${time}`;
  if (days === 1) return `Yesterday ${time}`;
  if (days < 7)
    return `${d.toLocaleDateString(undefined, { weekday: "short" })} ${time}`;
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function capitalize(s: string): string {
  return s.charAt(0).toUpperCase() + s.slice(1);
}

function pct(n: number, d: number): number {
  return d > 0 ? Math.round(Math.min(n / d, 1) * 100) : 0;
}

function level(p: number): string {
  return p >= 90 ? " ctx-high" : p >= 70 ? " ctx-mid" : "";
}

// ---- Live slots -------------------------------------------------------------------------

function LiveTab({
  view,
  usage,
  compaction,
  setIdleTimeout,
}: {
  view: SessionContextView | null;
  usage: ContextUsage;
  compaction: ReactNode;
  setIdleTimeout: (minutes: number) => Promise<unknown>;
}) {
  const model = view?.model;
  const pool = view?.pool;
  return (
    <>
      {model && (
        <p className="ctxs-model">
          {[
            model.label,
            model.engine && `${model.engine} engine`,
            model.reasoning_effort &&
              `reasoning ${capitalize(model.reasoning_effort)}`,
          ]
            .filter(Boolean)
            .join(" · ")}
        </p>
      )}
      {compaction}
      {pool && pool.pins_slots === false ? (
        <FloatingPoolView pool={pool} usage={usage} />
      ) : pool ? (
        <PoolView pool={pool} setIdleTimeout={setIdleTimeout} />
      ) : (
        <RecordedSlots usage={usage} />
      )}
    </>
  );
}

// ---- Compaction -------------------------------------------------------------------------

// "Later" hides the suggestion until the chat grows half the way from there to the force level
// (64k at most), so it comes back before the chat compacts by itself, rather than never or on
// every turn. A Later from before a compaction is void once the chat is back under it.
const LATER_GROWTH = 64 * 1024;

function laterGrowth(c: CompactionView): number {
  return Math.min(LATER_GROWTH, Math.floor((c.force - c.suggest) / 2));
}
const laterKey = (sessionId: string) => `jbrain.compactLater.${sessionId}`;

function laterAt(sessionId: string): number | null {
  try {
    const raw = localStorage.getItem(laterKey(sessionId));
    return raw === null ? null : Number(raw);
  } catch {
    return null;
  }
}

function CompactionCard({
  sessionId,
  c: served,
  requested,
  onRequest,
  setLevel,
}: {
  sessionId: string;
  c: CompactionView;
  requested: boolean;
  onRequest: (on: boolean) => void;
  setLevel: (level: CompactLevel, tokens: number) => Promise<unknown>;
}) {
  // A pick shows at once and holds until a read agrees with it, as the idle timeout's does.
  const [picked, setPicked] = useState<Partial<Record<CompactLevel, number>>>(
    {},
  );
  const [levelFailed, setLevelFailed] = useState(false);
  const c = { ...served, ...picked };
  const { suggest, force } = served;
  useEffect(() => {
    setPicked((p) => {
      const left = Object.fromEntries(
        Object.entries(p).filter(
          ([k, v]) => (k === "suggest" ? suggest : force) !== v,
        ),
      );
      return Object.keys(left).length === Object.keys(p).length ? p : left;
    });
  }, [suggest, force]);
  const pickLevel = (level: CompactLevel, tokens: number) => {
    const fallback =
      level === "suggest" ? served.suggest_default : served.force_default;
    // Shown as the box will apply it, so the next read agrees and the pick lets go.
    const wanted = tokens || (fallback ?? served[level]);
    const shown =
      level === "suggest"
        ? Math.max(Math.min(wanted, c.force), c.keep)
        : Math.min(wanted, served.max_level ?? wanted);
    setPicked((p) => ({ ...p, [level]: shown }));
    setLevelFailed(false);
    setLevel(level, tokens).catch(() => {
      setPicked((p) => {
        const { [level]: _dropped, ...rest } = p;
        return rest;
      });
      setLevelFailed(true);
    });
  };
  const [stored, setLater] = useState(() => laterAt(sessionId));
  const later = stored !== null && c.prompt >= stored ? stored : null;
  useEffect(() => {
    if (stored !== null && later === null) {
      try {
        localStorage.removeItem(laterKey(sessionId));
      } catch {
        // Nothing to clean up where storage is unavailable.
      }
      setLater(null);
    }
  }, [stored, later, sessionId]);
  const forced = c.prompt >= c.force;
  const due =
    c.prompt >= c.suggest &&
    (later === null || c.prompt >= later + laterGrowth(c));
  const pending = forced || requested;
  const loud = pending || due;
  const pctOf = (n: number) => `${Math.min((n / c.window) * 100, 100)}%`;
  const dismiss = () => {
    try {
      localStorage.setItem(laterKey(sessionId), String(c.prompt));
    } catch {
      // Private mode: the card simply comes back next time the sheet opens.
    }
    setLater(c.prompt);
  };
  const title = pending
    ? "Compacts with your next message"
    : due
      ? "Time to compact"
      : null;
  return (
    <section
      className={`ctxs-tile ctxs-compact${loud ? " ctxs-compact-due" : ""}`}
      aria-label="Compaction"
    >
      <div className="ctxs-compact-head">
        {title ? (
          <span className="ctxs-compact-title">{title}</span>
        ) : (
          <span>This chat's prompt</span>
        )}
        <span>
          {fmtCells(c.prompt)} / {fmtCells(c.window)}
        </span>
      </div>
      <div className="ctxs-compact-track" aria-hidden="true">
        <span
          className="ctxs-compact-fill"
          style={{ width: pctOf(c.prompt) }}
        />
        <span
          className="ctxs-compact-tick"
          style={{
            left: pctOf(c.suggest),
            ["--tick" as string]: "var(--warn)",
          }}
        >
          <span>suggest {fmtCells(c.suggest)}</span>
        </span>
        <span
          className="ctxs-compact-tick ctxs-compact-tick-force"
          style={{
            left: pctOf(c.force),
            ["--tick" as string]: "var(--danger)",
          }}
        >
          <span>auto {fmtCells(c.force)}</span>
        </span>
      </div>
      <p className="ctxs-compact-text">
        {pending
          ? `Before it answers, Jerv trims older turns to about ${fmtCells(c.keep)} and re-reads what is left.`
          : due
            ? `Older turns get trimmed to about ${fmtCells(c.keep)}. Your next message waits for one re-read, then replies stay fast. If you don't, Jerv compacts by itself at ${fmtCells(c.force)}.`
            : `Jerv suggests compacting at ${fmtCells(c.suggest)} and compacts by itself at ${fmtCells(c.force)}.`}
      </p>
      {served.max_level ? (
        <div className="ctxs-compact-levels">
          <LevelPicker
            label="Suggest compacting at"
            level="suggest"
            c={c}
            custom={
              "suggest" in picked
                ? picked.suggest !== c.suggest_default
                : !!c.suggest_custom
            }
            onPick={pickLevel}
          />
          <LevelPicker
            label="Compact by itself at"
            level="force"
            c={c}
            custom={
              "force" in picked
                ? picked.force !== c.force_default
                : !!c.force_custom
            }
            onPick={pickLevel}
          />
        </div>
      ) : null}
      {levelFailed && (
        <p className="ctxs-empty">The box didn't take that. Try again.</p>
      )}
      {requested && !forced && (
        <div className="ctxs-compact-actions">
          <button type="button" onClick={() => onRequest(false)}>
            Cancel
          </button>
        </div>
      )}
      {due && !pending && (
        <div className="ctxs-compact-actions">
          <button
            type="button"
            className="ctxs-compact-go"
            onClick={() => onRequest(true)}
          >
            Compact now
          </button>
          <button type="button" onClick={dismiss}>
            Later
          </button>
        </div>
      )}
    </section>
  );
}

// The level choices: whole steps up to the highest the box takes for this window, coarser on a
// big window so the list stays short, plus the default and the level in force wherever they
// fall between. Suggest stays between the trim level and the auto level, and auto at or over
// suggest.
export function levelChoices(c: CompactionView, level: CompactLevel): number[] {
  const max = c.max_level ?? 0;
  const step = (max > 512 * 1024 ? 64 : 32) * 1024;
  const floor = 128 * 1024;
  const all = new Set<number>([c[level]]);
  const fallback = level === "suggest" ? c.suggest_default : c.force_default;
  if (fallback) all.add(fallback);
  for (let n = floor; n <= max; n += step) all.add(n);
  // The default always stays pickable: the box clamps it like any other pick.
  return [...all]
    .filter(
      (n) =>
        (level === "suggest" ? n <= c.force && n >= c.keep : n >= c.suggest) ||
        n === c[level] ||
        n === fallback,
    )
    .sort((a, b) => a - b);
}

function LevelPicker({
  label,
  level,
  c,
  custom,
  onPick,
}: {
  label: string;
  level: CompactLevel;
  c: CompactionView;
  custom: boolean;
  onPick: (level: CompactLevel, tokens: number) => void;
}) {
  const fallback = level === "suggest" ? c.suggest_default : c.force_default;
  return (
    <label className="ctxs-compact-level">
      <span>{label}</span>
      <select
        value={c[level]}
        // Picking the default stores 0, so it follows the window if the model changes.
        onChange={(e) => {
          const n = Number(e.target.value);
          onPick(level, n === fallback ? 0 : n);
        }}
      >
        {levelChoices(c, level).map((n) => (
          <option key={n} value={n}>
            {fmtCells(n)}
            {n === fallback
              ? " (default)"
              : n === c[level] && custom
                ? " (yours)"
                : ""}
          </option>
        ))}
      </select>
    </label>
  );
}

// The release queue (owner's pick C, docs/mocks/warm-slot-pool/c-queue.html): conversations in
// the order the box would let them go, oldest last use first, each with its time left before
// the idle timeout; the ones working now below a line, because a busy slot is never released.
// Warm prefixes are chips above, free slots a count.
type SlotState = "free" | "warm" | "conversation";

// An older server sends no `state`; its `holds` says as much as it knew.
function stateOf(s: ContextSlot): SlotState {
  if (s.state) return s.state;
  if (s.holds === "warm_prefix") return "warm";
  return s.holds ? "conversation" : "free";
}

/** "<1 min", "47 min", "3 h", "3 h 10 min": a 12 h timeout counted in hours and minutes. */
export function fmtSpan(minutes: number): string {
  const m = Math.max(0, Math.floor(minutes));
  if (m < 1) return "<1 min";
  if (m < 60) return `${m} min`;
  const h = Math.floor(m / 60);
  const rest = m % 60;
  return rest ? `${h} h ${rest} min` : `${h} h`;
}

// The owner's choices (WARM_SLOT_POOL_PLAN §2, mock C); the server takes any 360..1440.
export const IDLE_TIMEOUT_CHOICES = [360, 720, 1440] as const;

function storedMinutes(pool: ContextPool): number | null {
  return pool.idle_timeout_s == null
    ? null
    : Math.round(pool.idle_timeout_s / 60);
}

function PoolView({
  pool,
  setIdleTimeout,
}: {
  pool: ContextPool;
  setIdleTimeout: (minutes: number) => Promise<unknown>;
}) {
  // The pick shows at once. A read that agrees with it, or the first read after the box took
  // it, ends it: from then on the box's value is the truth, even one it stored differently.
  const [chosen, setChosen] = useState<{
    minutes: number;
    saved: boolean;
  } | null>(null);
  const [saveFailed, setSaveFailed] = useState(false);
  const served = storedMinutes(pool);
  // Each poll is a new `pool`.
  useEffect(() => {
    const stored = storedMinutes(pool);
    setChosen((c) =>
      c !== null && (c.saved || c.minutes === stored) ? null : c,
    );
  }, [pool]);
  const timeoutMin = chosen?.minutes ?? served;
  const now = pool.now || Date.now() / 1000;
  const used = (s: ContextSlot) => s.used ?? 0;
  const sum = (xs: ContextSlot[]) => xs.reduce((a, s) => a + used(s), 0);
  const conversations = pool.slots.filter((s) => stateOf(s) === "conversation");
  const warm = pool.slots.filter((s) => stateOf(s) === "warm");
  const freeSlots = pool.slots.filter((s) => stateOf(s) === "free").length;
  const mine = pool.slots.filter((s) => s.mine);
  const mineCells = sum(mine);
  const convCells = sum(conversations.filter((s) => !s.mine));
  const warmCells = sum(warm);
  const allCells = sum(pool.slots);
  const freeCells = Math.max(pool.n_ctx - allCells, 0);
  // No last use since the api started: the box counts it the oldest, so it leads the queue.
  const idleMin = (s: ContextSlot) =>
    s.last_used == null ? null : Math.max(now - s.last_used, 0) / 60;
  const idle = conversations
    .filter((s) => !s.busy)
    .sort(
      (a, b) =>
        (idleMin(b) ?? Number.POSITIVE_INFINITY) -
          (idleMin(a) ?? Number.POSITIVE_INFINITY) || a.slot - b.slot,
    );
  const busy = conversations
    .filter((s) => s.busy)
    .sort((a, b) => Number(b.mine) - Number(a.mine) || a.slot - b.slot);
  const roles = new Set(warm.map((s) => s.role)).size;
  const pick = (minutes: number) => {
    setChosen({ minutes, saved: false });
    setSaveFailed(false);
    setIdleTimeout(minutes).then(
      () =>
        setChosen((c) =>
          c?.minutes === minutes ? { minutes, saved: true } : c,
        ),
      () => {
        setChosen(null);
        setSaveFailed(true);
      },
    );
  };
  const s = mine.length === 1 ? "" : "s";
  const w = (n: number) => `${(n / pool.n_ctx) * 100}%`;
  return (
    <>
      <div className="ctxs-tiles">
        <Tile
          label="This chat"
          value={`${pct(mineCells, pool.n_ctx)}%`}
          sub={`${fmtCells(mineCells)} of the pool, in ${mine.length} slot${s}`}
        />
        <Tile
          label="Whole KV pool"
          value={`${pct(allCells, pool.n_ctx)}%`}
          sub={`${fmtCells(allCells)} of ${fmtCells(pool.n_ctx)} in use`}
        />
      </div>
      <div className="ctxs-poolbar" aria-hidden="true">
        <span className="ctxs-seg-mine" style={{ width: w(mineCells) }} />
        <span className="ctxs-seg-conv" style={{ width: w(convCells) }} />
        <span className="ctxs-seg-warm" style={{ width: w(warmCells) }} />
      </div>
      <div className="ctxs-legend">
        <span>
          <i className="ctxs-key ctxs-key-mine" /> This chat{" "}
          {fmtCells(mineCells)}
        </span>
        <span>
          <i className="ctxs-key ctxs-key-conv" /> Other conversations{" "}
          {fmtCells(convCells)}
        </span>
        <span>
          <i className="ctxs-key ctxs-key-warm" /> Warm {fmtCells(warmCells)}
        </span>
        <span>
          <i className="ctxs-key" /> Free {fmtCells(freeCells)}
        </span>
      </div>
      <div className="ctxs-head ctxs-head-split">
        <h3>Warm and ready</h3>
        <small>
          {roles} role{roles === 1 ? "" : "s"} · {freeSlots} slot
          {freeSlots === 1 ? "" : "s"} free
        </small>
      </div>
      {warm.length > 0 ? (
        <div className="ctxs-warm" aria-label="Warm and ready">
          {warm.map((slot) => (
            <span key={slot.slot} className="ctxs-warm-chip">
              {slot.label}
              <small>{fmtCells(used(slot))}</small>
            </span>
          ))}
        </div>
      ) : (
        <p className="ctxs-sub">No prompt is kept warm right now.</p>
      )}
      <div className="ctxs-head ctxs-head-split">
        <h3>Release order</h3>
        <small>oldest first</small>
      </div>
      <ul className="ctxs-list ctxs-queue" aria-label="Release order">
        {idle.map((slot, i) => (
          <QueueRow
            key={slot.slot}
            slot={slot}
            next={i === 0}
            idleMin={idleMin(slot)}
            timeoutMin={timeoutMin}
          />
        ))}
        {idle.length === 0 && (
          <li className="ctxs-sep">No idle conversations</li>
        )}
        {busy.length > 0 && (
          <li className="ctxs-sep">Working now · never released</li>
        )}
        {busy.map((slot) => (
          <QueueRow
            key={slot.slot}
            slot={slot}
            next={false}
            idleMin={idleMin(slot)}
            timeoutMin={timeoutMin}
          />
        ))}
      </ul>
      {timeoutMin !== null && (
        <label className="ctxs-timeout">
          <span>Release idle conversations after</span>
          <select
            value={timeoutMin}
            onChange={(e) => pick(Number(e.target.value))}
          >
            {/* A value set elsewhere (the debug API takes any 6..24 h) still reads true. */}
            {[...new Set([...IDLE_TIMEOUT_CHOICES, timeoutMin])]
              .sort((a, b) => a - b)
              .map((m) => (
                <option key={m} value={m}>
                  {m % 60 === 0 ? `${m / 60} hours` : fmtSpan(m)}
                </option>
              ))}
          </select>
        </label>
      )}
      {saveFailed && (
        <p className="ctxs-empty">The box didn't take that. Try again.</p>
      )}
    </>
  );
}

// An engine whose sessions float (Gufo) places no slot for a chat, so its slot map is empty:
// the slot view read "This chat 0%, in 0 slots" mid-turn, with no warm prefix or release queue
// that could ever fill. The chat's tile reads its own prompt against its window instead, and
// the pool Gufo's own gauges: its sessions share one K/V block, and an idle one keeps its
// prompt there until a request needs the room, so most of the block can be held while
// nothing runs, which `/slots` (0 for every idle session) never showed. Who holds it comes
// from the box's record of its model calls: this chat, its helpers, every other agent.
function FloatingPoolView({
  pool,
  usage,
}: {
  pool: ContextPool;
  usage: ContextUsage;
}) {
  const cache = pool.engine_cache ?? null;
  const running = pool.slots.reduce((a, s) => a + (s.used ?? 0), 0);
  // Bytes to cells by the block's own size, so the bar reads in the units the chat's do. This
  // takes the gauge to be the `--shared-state-tokens` block alone; Gufo reserves each
  // session's fixed state apart from it.
  const perCell =
    cache?.shared_bytes && pool.n_ctx > 0 ? cache.shared_bytes / pool.n_ctx : 0;
  const cells = (bytes: number | null | undefined) =>
    perCell > 0 && bytes != null ? Math.min(bytes / perCell, pool.n_ctx) : null;
  const held = cells(cache?.held_bytes);
  const idle = cells(cache?.idle_bytes);
  const gauged = held !== null && idle !== null;
  // A request still reading its prompt can be ahead of the last gauge, so the live fill is
  // the floor of what is working, and what is kept idle is what that leaves of the held part.
  const working = gauged
    ? Math.max(held - Math.min(idle, held), running)
    : running;
  const kept = gauged ? Math.max(Math.min(idle, held - working), 0) : 0;
  const inUse = gauged ? Math.max(held, working) : running;
  const free = Math.max(pool.n_ctx - inUse, 0);
  const w = (n: number) =>
    `${pool.n_ctx > 0 ? Math.min(n / pool.n_ctx, 1) * 100 : 0}%`;
  const now = pool.now || Date.now() / 1000;
  const streams = pool.streams ?? [];
  return (
    <>
      <div className="ctxs-tiles">
        <Tile
          label="This chat"
          value={`${pct(usage.used, usage.window)}%`}
          sub={`${fmtCells(usage.used)} of its ${fmtCells(usage.window)} window`}
        />
        <Tile
          label="Whole KV pool"
          value={`${pct(inUse, pool.n_ctx)}%`}
          sub={
            gauged
              ? `${fmtCells(inUse)} of ${fmtCells(pool.n_ctx)} held, ${fmtCells(kept)} by idle sessions`
              : `${fmtCells(inUse)} of ${fmtCells(pool.n_ctx)} in use`
          }
        />
      </div>
      <div className="ctxs-poolbar" aria-hidden="true">
        <span className="ctxs-seg-conv" style={{ width: w(working) }} />
        <span className="ctxs-seg-warm" style={{ width: w(kept) }} />
      </div>
      <div className="ctxs-legend">
        <span>
          <i className="ctxs-key ctxs-key-conv" /> Working {fmtCells(working)}
        </span>
        {gauged && (
          <span>
            <i className="ctxs-key ctxs-key-warm" /> Kept idle {fmtCells(kept)}
          </span>
        )}
        <span>
          <i className="ctxs-key" /> Free {fmtCells(free)}
        </span>
      </div>
      <p className="ctxs-sub">
        {gauged
          ? "Gufo's sessions share this pool. An idle one keeps its prompt here, so its next turn starts warm, until a new request needs the room."
          : "This engine keeps its own prompt cache, so no slot is held for a chat."}
      </p>
      <div className="ctxs-head ctxs-head-split">
        <h3>Streams on this engine</h3>
        <small>last hour</small>
      </div>
      {streams.length === 0 ? (
        <p className="ctxs-sub">
          Nothing has run on this engine in the last hour.
        </p>
      ) : (
        <ScrollList label="Streams on this engine">
          {streams.map((st, i) => (
            <StreamRow key={`${st.whose}-${st.title}-${i}`} st={st} now={now} />
          ))}
        </ScrollList>
      )}
      {cache && <EngineCacheLine cache={cache} />}
    </>
  );
}

function StreamRow({ st, now }: { st: ContextStream; now: number }) {
  const mine = st.whose === "this chat";
  const share =
    st.prompt && st.cached != null ? pct(st.cached, st.prompt) : null;
  const ago = Math.max(now - st.last_used, 0) / 60;
  return (
    <li className={`ctxs-row${mine ? " ctxs-mine" : ""}`}>
      <div className="ctxs-line">
        <span className="ctxs-name ctxs-title">{st.title}</span>
        {st.running && (
          <span className="ctxs-busy" aria-hidden="true">
            ●
          </span>
        )}
        <span className="ctxs-figure">
          {st.prompt ? fmtCells(st.prompt) : "—"}
        </span>
      </div>
      <div className="ctxs-sub">
        {[
          `${st.calls} call${st.calls === 1 ? "" : "s"}`,
          share !== null && `${share}% of its last prompt from cache`,
        ]
          .filter(Boolean)
          .join(" · ")}
      </div>
      <div className="ctxs-chips">
        {mine && <span className="ctxs-chip ctxs-chip-mine">this chat</span>}
        {st.whose === "helper" && (
          <span className="ctxs-chip ctxs-chip-mine">helper</span>
        )}
        {st.whose === "other" && st.kind && (
          <span className="ctxs-chip">{st.kind}</span>
        )}
        {st.running ? (
          <span className="ctxs-chip">working now</span>
        ) : (
          <span className="ctxs-chip">
            {ago < 1 ? "just now" : `${fmtSpan(ago)} ago`}
          </span>
        )}
      </div>
    </li>
  );
}

// Gufo's own prefix cache: what it keeps in RAM, and how much of every prompt it served.
function EngineCacheLine({ cache }: { cache: EngineCache }) {
  const reuse =
    cache.reused_tokens != null && cache.prompt_tokens
      ? pct(cache.reused_tokens, cache.prompt_tokens)
      : null;
  return (
    <>
      <h3 className="ctxs-head">Prompt cache</h3>
      <p className="ctxs-sub">
        {[
          cache.ram_bytes
            ? `${fmtGb(cache.ram_bytes)} kept in RAM`
            : cache.disk_tier
              ? "Chats kept live in the pool, persona prefixes saved to the SSD"
              : "Kept in RAM",
          reuse !== null &&
            `${reuse}% of prompt tokens served from cache since Gufo started`,
          !cache.disk_tier && "not saved to the SSD on this engine yet",
        ]
          .filter(Boolean)
          .join(" · ")}
      </p>
    </>
  );
}

function QueueRow({
  slot,
  next,
  idleMin,
  timeoutMin,
}: {
  slot: ContextSlot;
  next: boolean;
  idleMin: number | null;
  timeoutMin: number | null;
}) {
  const [open, setOpen] = useState(false);
  const detailId = useId();
  const p = slot.used === null ? 0 : pct(slot.used, slot.cap);
  const idleWhole = idleMin === null ? null : Math.floor(idleMin);
  // With no last use to count from, the box gives no time left: no clock.
  const left =
    timeoutMin === null || idleWhole === null
      ? null
      : Math.max(timeoutMin - idleWhole, 0);
  const figure =
    slot.used === null
      ? `— / ${fmtCells(slot.cap)}`
      : `${fmtCells(slot.used)} / ${fmtCells(slot.cap)}`;
  const lastUsed =
    idleWhole === null
      ? "not since the box restarted"
      : idleWhole < 1
        ? "now"
        : `${fmtSpan(idleWhole)} ago`;
  return (
    <li className={`ctxs-row ctxs-row-tap${slot.mine ? " ctxs-mine" : ""}`}>
      <button
        type="button"
        className="ctxs-expand"
        aria-expanded={open}
        aria-controls={detailId}
        onClick={() => setOpen((o) => !o)}
      >
        <span className="ctxs-line">
          <span className="ctxs-slotid">{slot.slot}</span>
          <span className="ctxs-name ctxs-title">
            {slot.title || slot.label}
          </span>
          {slot.busy && (
            <span className="ctxs-busy" aria-hidden="true">
              ●
            </span>
          )}
          <span className="ctxs-figure">{figure}</span>
        </span>
        <span className="ctxs-chips">
          {slot.mine && (
            <span className="ctxs-chip ctxs-chip-mine">this chat</span>
          )}
          {next && (
            <span className="ctxs-chip ctxs-chip-next">released next</span>
          )}
          {slot.busy ? (
            <span className="ctxs-chip">working now</span>
          ) : (
            <span className="ctxs-chip">
              idle {idleWhole === null ? "—" : fmtSpan(idleWhole)}
              {left !== null &&
                ` · ${left > 0 ? `${fmtSpan(left)} left` : "due now"}`}
            </span>
          )}
        </span>
        {slot.busy || left === null || timeoutMin === null ? (
          <span className="ctxs-bar" aria-hidden="true">
            <span className="ctxs-fill" style={{ width: `${p}%` }} />
          </span>
        ) : (
          <span className="ctxs-bar ctxs-clock" aria-hidden="true">
            <span
              className="ctxs-fill"
              style={{ width: `${(left / timeoutMin) * 100}%` }}
            />
          </span>
        )}
      </button>
      {open && (
        <div id={detailId} className="ctxs-detail ctxs-sub">
          <div>
            {[slot.label, `last used ${lastUsed}`, slot.busy && "working now"]
              .filter(Boolean)
              .join(" · ")}
          </div>
          <div>
            {slot.busy
              ? "Never released while working."
              : left === null
                ? "Released oldest first if a turn needs room."
                : `Released in ${fmtSpan(left)} if idle, or sooner if a turn needs room.`}
          </div>
          {slot.disk && (
            <div className={`ctxs-disk-${slot.disk.kind}`}>
              {slot.disk.kind === "restored"
                ? "⤓ Restored from disk"
                : "⤒ Saved to disk"}
              {slot.disk.tokens != null && ` · ${fmtCells(slot.disk.tokens)}`}
              {slot.disk.at != null && ` · ${fmtWhen(slot.disk.at)}`}
            </div>
          )}
        </div>
      )}
    </li>
  );
}

// The chat's own recorded fill per slot, for a route with no shared pool to read.
const RECORDED_LABELS: Record<string, string> = {
  interactive: "Chat",
  interactive_alt: "Chat",
  scheduled: "Plan steps",
  research: "Research agents",
  browse: "Browser",
  workshop: "Workshop",
  jcode: "jcode",
};

function RecordedSlots({ usage }: { usage: ContextUsage }) {
  const entries = Object.entries(usage.slots ?? {}).filter(
    ([, f]) => f.window > 0,
  );
  const rows = entries.length
    ? entries
    : usage.window > 0
      ? [["interactive", { used: usage.used, window: usage.window }] as const]
      : [];
  return (
    <>
      <h3 className="ctxs-head">Slots this chat used</h3>
      <ScrollList label="Slots this chat used">
        {rows.map(([key, fill]) => {
          const p = pct(fill.used, fill.window);
          return (
            <li key={key} className={`ctxs-row ctxs-mine${level(p)}`}>
              <div className="ctxs-line">
                <span className="ctxs-name">{RECORDED_LABELS[key] ?? key}</span>
                <span className="ctxs-figure">
                  {fmtCells(fill.used)} / {fmtCells(fill.window)} · {p}%
                </span>
              </div>
              <span className="ctxs-bar" aria-hidden="true">
                <span className="ctxs-fill" style={{ width: `${p}%` }} />
              </span>
            </li>
          );
        })}
      </ScrollList>
    </>
  );
}

// ---- Disk cache -------------------------------------------------------------------------

function DiskTab({
  disk,
  loading,
}: {
  disk: SessionContextView["disk"];
  loading: boolean;
}) {
  if (!disk) {
    return (
      <p className="ctxs-empty">
        {loading ? "Reading the SSD…" : "No prompt cache on this box's engine."}
      </p>
    );
  }
  // The budget holds per engine, so the headline is this chat's engine's share; the others
  // (a retired model's leftovers are the standard engine's) get a line each beneath it.
  const current = disk.engines.find((e) => e.current) ?? null;
  const others = disk.engines.filter((e) => e !== current && e.bytes > 0);
  const ours = (engine: string | null) =>
    current === null || engine === current.engine;
  const convBytes = disk.conversations
    .filter((c) => ours(c.engine))
    .reduce((a, c) => a + c.bytes, 0);
  const prefixBytes = disk.prefixes
    .filter((p) => ours(p.engine))
    .reduce((a, p) => a + p.bytes, 0);
  const shown = current ? current.bytes : disk.total_bytes;
  const budget = Math.max(disk.budget_bytes, shown, 1);
  const count =
    disk.conversations.filter((c) => ours(c.engine)).length +
    disk.prefixes.filter((p) => ours(p.engine)).length;
  const budgetText = fmtGb(disk.budget_bytes).replace(".0 ", " ");
  // An engine that saves nothing to the SSD (Gufo today): every file here is another
  // engine's, so none of it is this chat's engine's share and none serves this chat.
  if (disk.engine_disk_tier === false) {
    const held = disk.engines.filter((e) => e.bytes > 0);
    return (
      <>
        <p className="ctxs-sub">
          Gufo keeps its prompt prefixes in its own cache, apart from these
          files, so nothing listed here is used by this chat. The files below
          are prefixes the other engines saved.
        </p>
        {held.map((e) => (
          <p key={e.engine} className="ctxs-sub ctxs-engine-other">
            {fmtGb(e.bytes)} left by the {e.engine} engine, used again if you
            switch back
          </p>
        ))}
        <DiskLists disk={disk} />
      </>
    );
  }
  return (
    <>
      <div className="ctxs-total">
        <span className="ctxs-total-value">{fmtGb(shown)}</span>
        <span className="ctxs-sub">
          of the {budgetText} {current ? `${current.engine} engine ` : "SSD "}
          budget · {count} checkpoint{count === 1 ? "" : "s"}
        </span>
      </div>
      <div className="ctxs-poolbar" aria-hidden="true">
        <span
          className="ctxs-seg-mine"
          style={{ width: `${(convBytes / budget) * 100}%` }}
        />
        <span
          className="ctxs-seg-other"
          style={{ width: `${(prefixBytes / budget) * 100}%` }}
        />
      </div>
      <div className="ctxs-legend">
        <span>
          <i className="ctxs-key ctxs-key-mine" /> Conversations{" "}
          {fmtGb(convBytes)}
        </span>
        <span>
          <i className="ctxs-key ctxs-key-other" /> Prefixes{" "}
          {fmtGb(prefixBytes)}
        </span>
      </div>
      {others.map((e) => (
        <p key={e.engine} className="ctxs-sub ctxs-engine-other">
          + {fmtGb(e.bytes)} on the {e.engine} engine, under its own{" "}
          {budgetText} budget
        </p>
      ))}
      <DiskLists disk={disk} />
    </>
  );
}

function DiskLists({
  disk,
}: {
  disk: NonNullable<SessionContextView["disk"]>;
}) {
  return (
    <>
      <h3 className="ctxs-head">
        Saved conversations · {disk.conversations.length}
      </h3>
      {disk.conversations.length === 0 ? (
        <p className="ctxs-sub">
          {disk.conversations_enabled
            ? "None saved yet. A chat is saved when it goes idle."
            : "Keep chats on disk is off (Ops → Engine)."}
        </p>
      ) : (
        <ScrollList label="Saved conversations">
          {disk.conversations.map((c, i) => (
            <ConversationRow key={`${c.title}-${i}`} c={c} />
          ))}
        </ScrollList>
      )}
      <h3 className="ctxs-head">Prompt prefixes · {disk.prefixes.length}</h3>
      <ScrollList label="Prompt prefixes" short>
        {disk.prefixes.map((p, i) => (
          <PrefixRow key={`${p.label}-${i}`} p={p} />
        ))}
      </ScrollList>
    </>
  );
}

function ConversationRow({ c }: { c: DiskConversation }) {
  const meta = [
    c.agent,
    c.turns != null && `${c.turns} turn${c.turns === 1 ? "" : "s"}`,
    c.tokens != null && `${fmtCells(c.tokens)} tokens`,
    c.saved_at != null && `saved ${fmtWhen(c.saved_at)}`,
  ].filter(Boolean);
  return (
    <li className={`ctxs-row${c.mine ? " ctxs-mine" : ""}`}>
      <div className="ctxs-line">
        <span className="ctxs-name ctxs-title">{c.title}</span>
        <span className="ctxs-figure">{fmtGb(c.bytes)}</span>
      </div>
      <div className="ctxs-sub">{meta.join(" · ")}</div>
      {c.mine && (
        <div className="ctxs-chips">
          <span className="ctxs-chip ctxs-chip-mine">this chat</span>
        </div>
      )}
    </li>
  );
}

// Tap to see what a prefix holds: its model and engine, the slot it was saved from, its
// reasoning level and tools, and the head of its system prompt, which is what tells one
// persona's prefix from another's.
function PrefixRow({ p }: { p: DiskPrefix }) {
  const [open, setOpen] = useState(false);
  const meta = [
    p.model,
    p.tokens != null && `${fmtCells(p.tokens)} tokens`,
    `last used ${fmtWhen(p.last_used)}`,
  ];
  const facts: [string, string][] = [
    ["Model", p.retired ? `${p.model} (retired)` : p.model],
    ["Engine", p.engine],
  ];
  if (p.slot != null) facts.push(["Slot", String(p.slot)]);
  if (p.reasoning_effort)
    facts.push(["Reasoning", capitalize(p.reasoning_effort)]);
  if (p.tools != null) facts.push(["Tools", String(p.tools)]);
  facts.push(["Checkpoints", p.checkpoints ? "saved with it" : "none"]);
  return (
    <li className={`ctxs-row ctxs-row-tap${p.retired ? " ctxs-dim" : ""}`}>
      <button
        type="button"
        className="ctxs-expand"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        {/* Spans, not divs: a button holds phrasing content only. CSS lays them out. */}
        <span className="ctxs-line">
          <span className="ctxs-name">{p.label}</span>
          <span className="ctxs-figure">{fmtGb(p.bytes)}</span>
        </span>
        <span className="ctxs-sub">{meta.filter(Boolean).join(" · ")}</span>
        {p.retired && (
          <span className="ctxs-chips">
            <span className="ctxs-chip">
              retired model: cleared at the next prune
            </span>
          </span>
        )}
      </button>
      {open && (
        <div className="ctxs-detail">
          <dl className="ctxs-facts">
            {facts.map(([k, v]) => (
              <div key={k}>
                <dt>{k}</dt>
                <dd>{v}</dd>
              </div>
            ))}
          </dl>
          {p.system_head ? (
            <>
              <div className="ctxs-sub">
                System prompt
                {p.system_chars != null &&
                  ` · ${p.system_chars.toLocaleString()} characters`}
              </div>
              <p className="ctxs-prompt">
                {p.system_head}
                {p.system_chars != null &&
                  p.system_chars > p.system_head.length &&
                  "…"}
              </p>
            </>
          ) : (
            <p className="ctxs-sub">
              Saved before the box described its prefixes. Its details fill in
              the next time this prefix is primed.
            </p>
          )}
        </div>
      )}
    </li>
  );
}

// ---- shared -----------------------------------------------------------------------------

function Tile({
  label,
  value,
  sub,
}: {
  label: string;
  value: string;
  sub: string;
}) {
  return (
    <div className="ctxs-tile">
      <div className="ctxs-tile-label">{label}</div>
      <div className="ctxs-tile-value">{value}</div>
      <div className="ctxs-sub">{sub}</div>
    </div>
  );
}

// A list that scrolls inside itself once it passes about five rows, so the sheet holds one
// height however much the box has saved. Its scroll shadow (CSS) shows only while there is
// more to scroll to.
function ScrollList({
  label,
  short,
  children,
}: {
  label: string;
  short?: boolean;
  children: ReactNode;
}) {
  return (
    <ul
      className={`ctxs-list${short ? " ctxs-list-short" : ""}`}
      aria-label={label}
    >
      {children}
    </ul>
  );
}
