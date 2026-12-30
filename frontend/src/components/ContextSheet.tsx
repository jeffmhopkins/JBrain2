// The composer's Context sheet (DESIGN.md "Conversation-surface foot"), opened by tapping the
// context meter. Live slots: the chat's model, its share of its window, Gufo's shared pool read
// from its own gauges, every stream on the engine, and Gufo's prompt cache; a cloud route lists
// the chat's own recorded fill instead. Binding mock:
// docs/mocks/context-sheet/ (owner-approved v4). Above the tiles, the chat's compaction card:
// docs/mocks/compaction/ (owner-approved 2026-12-06).

import { type ReactNode, useEffect, useState } from "react";
import { PadContextLines } from "../agent/SharedPads";
import type { ContextUsage } from "../agent/useFullBrain";
import {
  type CompactionView,
  type ContextPool,
  type ContextStream,
  type EngineCache,
  type PromptDisk,
  type SessionContextView,
  api,
} from "../api/client";
import { PromptDiskTab, usePromptDisk } from "./PromptDiskView";
import { Sheet } from "./Sheet";

// How often the open sheet re-reads the pool: slots fill and empty while the owner watches.
const REFRESH_MS = 3000;

interface Props {
  sessionId: string;
  /** The chat's own recorded per-slot fill: what the Live tab lists when the route has no
   * shared pool to read (a cloud model), or before the first read lands. */
  usage: ContextUsage;
  onClose: () => void;
  /** Injected in tests; the real read otherwise. */
  load?: (sessionId: string) => Promise<SessionContextView>;
  /** The Disk cache tab's read, injected in tests. */
  loadDisk?: (modelId: string) => Promise<PromptDisk>;
  /** The chat's next turn compacts first; the card's Compact now and Cancel set it. Absent:
   * no compaction card (a chat on a picked model, whose levels the sheet cannot read). */
  compactRequested?: boolean;
  onCompactRequest?: ((on: boolean) => void) | undefined;
}

/** The chat's prompt as it stands now. The server's figure is the chat's fill when its last
 * turn settled, so a turn running now, or a chat's first, read 0 or the turn before; the
 * stream's own count moves while the turn runs, so whichever has got further is the prompt now.
 * The meter's own figure counts as the stream's when it names the chat's slot, so the two read
 * the same while a plan step grows the chat (`chatHeadline`). */
export function livePrompt(c: CompactionView, usage: ContextUsage): number {
  const headline = usage.slot === "interactive" ? usage.used : 0;
  const live = Math.max(usage.slots?.interactive?.used ?? 0, headline);
  return live > 0 ? live : c.prompt;
}

export function ContextSheet({
  sessionId,
  usage,
  onClose,
  load = api.sessionContext,
  loadDisk = api.promptDisk,
  compactRequested = false,
  onCompactRequest,
}: Props) {
  const [view, setView] = useState<SessionContextView | null>(null);
  const [failed, setFailed] = useState(false);
  const [tab, setTab] = useState<"live" | "disk">("live");
  const modelId = view?.model?.model_id ?? null;
  // Read once the tab is opened, not on the Live tab's every refresh.
  const disk = usePromptDisk(tab === "disk" ? modelId : null, loadDisk);

  // Reads are chained, the next one scheduled only once the last settles, so a slow box
  // never piles up requests or lets an older answer land over a newer one.
  useEffect(() => {
    let stale = false;
    let timer: number | undefined;
    const read = () => {
      load(sessionId)
        .then((v) => {
          if (stale) return;
          setView(v);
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
  }, [sessionId, load]);

  return (
    <Sheet title="Context" onClose={onClose}>
      {modelId && (
        <div className="seg-row ctxs-tabs" role="tablist" aria-label="Context view">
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
              <span>{t === "live" ? "Live pool" : "Disk cache"}</span>
            </button>
          ))}
        </div>
      )}
      <div id="ctxs-panel" role="tabpanel" aria-labelledby={`ctxs-tab-${tab}`}>
        {tab === "disk" && modelId ? (
          <PromptDiskTab disk={disk.disk} failed={disk.failed} />
        ) : (
          <LiveTab
            view={view}
            usage={usage}
            compaction={
              view?.compaction && onCompactRequest ? (
                <CompactionCard
                  key={sessionId}
                  sessionId={sessionId}
                  c={{
                    ...view.compaction,
                    prompt: livePrompt(view.compaction, usage),
                  }}
                  requested={compactRequested}
                  onRequest={onCompactRequest}
                />
              ) : null
            }
          />
        )}
      </div>
      {failed && view === null && <p className="ctxs-empty">The box didn't answer. Retrying…</p>}
      <PadContextLines sessionId={sessionId} />
    </Sheet>
  );
}

// ---- formatting -------------------------------------------------------------------------

// Pool sizes and caps are powers of two, so k and M are binary here: a 2^21 pool reads "2M".
export function fmtCells(n: number): string {
  if (n <= 0) return "0";
  if (n >= 1_048_576 * 0.95) return `${(n / 1_048_576).toFixed(1).replace(/\.0$/, "")}M`;
  return `${Math.max(1, Math.round(n / 1024))}k`;
}

// A part of `total` that must not read as all of it: 998k of a 1M pool rounds to "1M" in
// fmtCells, so "1M of 1M held" sat beside 97%.
function fmtPart(n: number, total: number): string {
  const s = fmtCells(n);
  if (n >= total || s !== fmtCells(total)) return s;
  const m = Math.floor((n / 1_048_576) * 10) / 10;
  return total >= 1_048_576 * 1.5 && m > 0 ? `${m}M` : `${Math.floor(n / 1024)}k`;
}

// A terse decimal count: "850", "12.3k", "256k", "1M".
function fmtTokens(n: number): string {
  if (n < 1000) return String(n);
  if (n >= 999_500) return `${(n / 1_000_000).toFixed(1).replace(/\.0$/, "")}M`;
  const k = n / 1000;
  return `${k < 10 ? k.toFixed(1) : Math.round(k)}k`;
}

/** A context count as the composer's meter reads it, so every place that shows one agrees. A
 * local window is a power of two, and this sheet (its levels too) reads it in binary k: in
 * decimal the meter said 112k where the sheet said 109k for the same prompt. A cloud window
 * (128,000, a multiple of 1024 too) keeps decimal. */
export function fmtContext(n: number, window: number): string {
  return window >= 1024 && (window & (window - 1)) === 0 ? fmtCells(n) : fmtTokens(n);
}

export function fmtGb(bytes: number): string {
  return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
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
}: {
  view: SessionContextView | null;
  usage: ContextUsage;
  compaction: ReactNode;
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
            model.reasoning_effort && `reasoning ${capitalize(model.reasoning_effort)}`,
          ]
            .filter(Boolean)
            .join(" · ")}
        </p>
      )}
      {compaction}
      {pool ? <FloatingPoolView pool={pool} usage={usage} /> : <RecordedSlots usage={usage} />}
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
  c,
  requested,
  onRequest,
}: {
  sessionId: string;
  c: CompactionView;
  requested: boolean;
  onRequest: (on: boolean) => void;
}) {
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
  const due = c.prompt >= c.suggest && (later === null || c.prompt >= later + laterGrowth(c));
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
  const title = pending ? "Compacts with your next message" : due ? "Time to compact" : null;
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
        <span className="ctxs-compact-fill" style={{ width: pctOf(c.prompt) }} />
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
      <p className="ctxs-compact-where">
        Both levels are for every chat: Server settings → Engine &amp; models.
      </p>
      {requested && !forced && (
        <div className="ctxs-compact-actions">
          <button type="button" onClick={() => onRequest(false)}>
            Cancel
          </button>
        </div>
      )}
      {due && !pending && (
        <div className="ctxs-compact-actions">
          <button type="button" className="ctxs-compact-go" onClick={() => onRequest(true)}>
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

/** "<1 min", "47 min", "3 h", "3 h 10 min": how long ago a stream last ran. */
export function fmtSpan(minutes: number): string {
  const m = Math.max(0, Math.floor(minutes));
  if (m < 1) return "<1 min";
  if (m < 60) return `${m} min`;
  const h = Math.floor(m / 60);
  const rest = m % 60;
  return rest ? `${h} h ${rest} min` : `${h} h`;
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
  // What is running is the prompts the engine is reading or decoding now. A slot can keep its
  // last fill once done, so only a busy one counts; a server too old to send `busy` has its
  // fills counted as they come.
  const running = (pool.slots ?? []).reduce(
    (a, s) => a + (s.busy === false ? 0 : (s.used ?? 0)),
    0,
  );
  // Bytes to cells by the block's own size, so the bar reads in the units the chat's do. This
  // takes the gauge to be the `--shared-state-tokens` block alone; Gufo reserves each
  // session's fixed state apart from it.
  const perCell = cache?.shared_bytes && pool.n_ctx > 0 ? cache.shared_bytes / pool.n_ctx : 0;
  const cells = (bytes: number | null | undefined) =>
    perCell > 0 && bytes != null ? Math.min(bytes / perCell, pool.n_ctx) : null;
  const held = cells(cache?.held_bytes);
  const gauged = held !== null;
  // Held less reclaimable is not what is running: measured on the box (2026-12-29), Gufo keeps
  // about 33k charged and unreclaimable with no request in flight, and its reclaimable gauge
  // also counts room a session mapped past its need. Read as "Working", that floor showed 36k
  // working while nothing ran. So the running part is the live slots alone, and the rest of
  // what is held is what sessions keep between turns. A request reading its prompt can be
  // ahead of the last gauge, so the held part is at least what is running.
  const working = running;
  const inUse = gauged ? Math.max(held, working) : running;
  const kept = gauged ? Math.max(inUse - working, 0) : 0;
  const free = Math.max(pool.n_ctx - inUse, 0);
  const w = (n: number) => `${pool.n_ctx > 0 ? Math.min(n / pool.n_ctx, 1) * 100 : 0}%`;
  const now = pool.now || Date.now() / 1000;
  const streams = pool.streams ?? [];
  // The slots and the model-call record are read apart, and a request starting its prefill can
  // be busy in one before it has a fill in the other, so either one says something runs.
  const anyRunning = working > 0 || streams.some((st) => st.running);
  const mine = streams.find((st) => st.whose === "this chat");
  const mineWaits = mine !== undefined && !streams.some((st) => st.whose !== "other" && st.running);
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
              ? `${fmtPart(inUse, pool.n_ctx)} of ${fmtCells(pool.n_ctx)} held, ${
                  working > 0
                    ? `${fmtPart(working, pool.n_ctx)} running now`
                    : anyRunning
                      ? "a request starting"
                      : "nothing running now"
                }`
              : `${fmtPart(inUse, pool.n_ctx)} of ${fmtCells(pool.n_ctx)} in use`
          }
        />
      </div>
      <div className="ctxs-poolbar" aria-hidden="true">
        <span className="ctxs-seg-conv" style={{ width: w(working) }} />
        <span className="ctxs-seg-warm" style={{ width: w(kept) }} />
      </div>
      <div className="ctxs-legend">
        <span>
          <i className="ctxs-key ctxs-key-conv" /> Running {fmtPart(working, pool.n_ctx)}
        </span>
        {gauged && (
          <span>
            <i className="ctxs-key ctxs-key-warm" /> Kept between turns {fmtPart(kept, pool.n_ctx)}
          </span>
        )}
        <span>
          <i className="ctxs-key" /> Free {fmtCells(free)}
        </span>
      </div>
      <p className="ctxs-sub">
        {gauged
          ? [
              "Gufo's sessions share this pool. Between turns a session keeps its prompt here, so its next turn starts warm, until a new request needs the room.",
              mineWaits &&
                "While this chat waits for you, its prompt can still be in the kept part.",
              "The kept part also counts room set aside past what each prompt needs, so it can be more than the streams below add up to.",
            ]
              .filter(Boolean)
              .join(" ")
          : "This engine keeps its own prompt cache, so no slot is held for a chat."}
      </p>
      <div className="ctxs-head ctxs-head-split">
        <h3>Streams on this engine</h3>
        <small>last hour</small>
      </div>
      {streams.length === 0 ? (
        <p className="ctxs-sub">Nothing has run on this engine in the last hour.</p>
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
  const share = st.prompt && st.cached != null ? pct(st.cached, st.prompt) : null;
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
        <span className="ctxs-figure">{st.prompt ? fmtCells(st.prompt) : "—"}</span>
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
        {st.whose === "helper" && <span className="ctxs-chip ctxs-chip-mine">helper</span>}
        {st.whose === "other" && st.kind && <span className="ctxs-chip">{st.kind}</span>}
        {st.running ? (
          <span className="ctxs-chip">working now</span>
        ) : (
          <span className="ctxs-chip">{ago < 1 ? "just now" : `${fmtSpan(ago)} ago`}</span>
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
            ? cache.disk_tier
              ? `${fmtGb(cache.ram_bytes)} in RAM for the latest chats' restore points, starting prompts saved to the SSD (Disk cache tab)`
              : `${fmtGb(cache.ram_bytes)} kept in RAM`
            : cache.disk_tier
              ? "Chats kept live in the pool, starting prompts saved to the SSD (Disk cache tab)"
              : "Kept in RAM",
          reuse !== null && `${reuse}% of prompt tokens served from cache since Gufo started`,
          !cache.disk_tier && "not saved to the SSD on this engine yet",
        ]
          .filter(Boolean)
          .join(" · ")}
      </p>
    </>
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
  jcode: "Coder",
};

function RecordedSlots({ usage }: { usage: ContextUsage }) {
  const entries = Object.entries(usage.slots ?? {}).filter(([, f]) => f.window > 0);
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
  children,
}: {
  label: string;
  children: ReactNode;
}) {
  return (
    <ul className="ctxs-list" aria-label={label}>
      {children}
    </ul>
  );
}
