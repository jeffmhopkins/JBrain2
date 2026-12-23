// Box vitals: the model calls, each saying what it is, where it came from, why it ran, and
// how fast it read and wrote (docs/mocks/vitals-v2/, mock A). The speeds over time are lines
// on the graph itself (vitalsSpeedLines.ts); the range's slowest calls fold into this list.

import {
  type CSSProperties,
  type ReactNode,
  type RefObject,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

import {
  type CallTrace,
  type ModelCall,
  type ModelCallGroup,
  type ModelCalls,
  api,
} from "../api/client";
import { ChevronLeftIcon, ChevronRightIcon } from "../components/icons";
import { useFootFollow } from "../footFollow";
import { vitalsClockOffset } from "../hostVitals";
import { useStreamFade } from "../streamFade";

/** The features the page colors by, in a fixed order so a color always means one thing.
 *  The order is also the stack's, bottom up: the four busiest first. Renders hold the GPU
 *  with no model call behind them; their lanes come from the box's own render record. */
export const ACTIVITIES = [
  { key: "chat", name: "Chat & assistant", color: "var(--lane-chat)" },
  { key: "jobs", name: "Background jobs", color: "var(--lane-jobs)" },
  { key: "images", name: "Images", color: "var(--lane-images)" },
  { key: "music", name: "Music", color: "var(--lane-music)" },
  { key: "games", name: "Games & creatures", color: "var(--lane-games)" },
  { key: "coder", name: "Coder", color: "var(--lane-coder)" },
] as const;

export function activityColor(key: string): string {
  return ACTIVITIES.find((a) => a.key === key)?.color ?? "var(--text-3)";
}

/** How many rows a list shows before it offers the rest, on every list of the screen.
 *
 *  Chosen at the GUI gate — option J, `docs/mocks/vitals-scrolling/j-capped-lists.html`,
 *  over K (a collapsing graph header) and L (segmented lists). Four is the most a section
 *  can carry and still leave the next section's heading on screen. */
export const ROW_CAP = 4;

type Named = { kind: string; caller: string; who: string; label: string };

/** What a call is, in the owner's words. A described call says it itself ("Campaign GM");
 *  one from before calls were described, or made outside any scope, falls back on its
 *  caller and task label. */
export function callTitle(c: Named): string {
  if (c.kind !== "") return c.kind;
  if (c.caller === "creature") {
    const doing: Record<string, string> = {
      think: "thinking",
      "warm-up": "warming up",
      replay: "replaying a turn",
    };
    return `${c.who === "" ? "creature" : c.who} ${doing[c.label] ?? c.label}`;
  }
  if (c.caller === "code") return `code mode: ${c.label}`;
  return c.label;
}

/** Where it came from: the chat, campaign, repo or job, else a creature's name. */
export function callWhere(c: { subject: string; who: string; kind: string }): string {
  if (c.subject !== "") return c.subject;
  return c.kind !== "" ? c.who : "";
}

export function formatCount(n: number): string {
  if (n < 1000) return String(n);
  if (n < 1_000_000) return `${(n / 1000).toFixed(n < 10_000 ? 1 : 0)}k`;
  return `${(n / 1_000_000).toFixed(1)}M`;
}

export function formatRate(tps: number | null): string {
  if (tps === null) return "—";
  return `${tps >= 100 ? Math.round(tps) : tps.toFixed(tps >= 10 ? 0 : 1)} t/s`;
}

export function formatDuration(ms: number): string {
  const s = Math.max(0, Math.round(ms / 1000));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${String(s % 60).padStart(2, "0")}s`;
  const h = Math.floor(m / 60);
  if (h < 48) return `${h}h ${String(m % 60).padStart(2, "0")}m`;
  return `${Math.floor(h / 24)}d ${h % 24}h`;
}

function ago(atMs: number, now: number): string {
  const s = Math.max(0, Math.round((now - atMs) / 1000));
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 172_800) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86_400)}d ago`;
}

function cachedShare(input: number | null, cached: number | null): string {
  if (input === null || input === 0 || cached === null || cached === 0) return "";
  return ` · ${Math.round((cached / input) * 100)}% cached`;
}

/** The numbers line under a call: prompt read (and how much came from cache), answer
 *  written, and both speeds. */
function CallNumbers({ call }: { call: ModelCall }) {
  const written = call.output_tokens ?? call.live_tokens;
  return (
    <span className="vc-nums">
      {call.input_tokens !== null && (
        <span>
          <b>{formatCount(call.input_tokens)}</b> in
          {cachedShare(call.input_tokens, call.cached_tokens)}
        </span>
      )}
      {written !== null && (
        <span>
          <b>{formatCount(written)}</b> out
        </span>
      )}
      {call.prefill_tps !== null && <span>prefill {formatRate(call.prefill_tps)}</span>}
      {call.decode_tps !== null && <span>decode {formatRate(call.decode_tps)}</span>}
      <span>
        {call.model}
        {call.local ? "" : " · cloud"}
      </span>
    </span>
  );
}

/** Who set a call going, on its title line, when that was not the owner's own app: a
 *  debug-console call is never passed off as his (owner, 2026-12-17). */
function Via({ via }: { via: string }) {
  return via === "" ? null : <span className="kind via">{via}</span>;
}

/** The server narrates a running call every two seconds; each read's new words ripple in
 *  across most of the wait for the next, so the line keeps moving between reads. */
const READ_SPREAD_MS = 1800;
/** How much of the line's old end is looked for in the new text to find where the new
 *  writing starts. Long enough that a repeated word does not match by chance. */
const ANCHOR = 24;

/** The characters `next` adds past the end of `prev`. The server keeps only the newest stretch
 *  of a call's text, so the two overlap anywhere, not at the start; with no overlap (a fresh
 *  call, or more written between reads than the stretch holds) all of it is new. */
export function addedSince(prev: string, next: string): number {
  if (prev === "") return next.length;
  const anchor = prev.slice(-ANCHOR);
  const at = next.lastIndexOf(anchor);
  return at < 0 ? next.length : next.length - (at + anchor.length);
}

/** What a running call is writing this second, faded in as it arrives. On the Vitals list
 *  it is one line, newest words at the right edge, enough to see what is active (owner,
 *  2026-12-17: "a 1 line streaming stream of text from the turn that's active"). With
 *  `lines`, it wraps like a chat reply and shows only its last few lines, new ones riding
 *  in at the bottom and pushing the old up, so the call's own page can be read (owner,
 *  2026-12-18: "four lines … like a normal chat reply"). */
export function LiveLine({
  text,
  lines,
  spreadMs = READ_SPREAD_MS,
}: {
  text: string;
  lines?: number;
  /** How long one arrival's new words ripple in over: a read's whole wait by default, the
   *  chat's own spread for text that streams word by word. */
  spreadMs?: number;
}) {
  // The list's single line flattens every break; the wrapped view keeps paragraph breaks
  // but not runs of blank lines, which would spend the few lines it has on nothing.
  const flat =
    lines === undefined
      ? text.replace(/\s+/g, " ")
      : text
          .replace(/[ \t]+/g, " ")
          .replace(/\n\s*\n\s*/g, "\n\n")
          .trimStart();
  // The server keeps only the newest stretch, so the fade counts what has been written, not
  // the stretch's length. The line mounts whole: only writing read while it is on screen fades.
  const written = useRef(0);
  const added = useRef(0);
  const last = useRef(flat);
  if (flat !== last.current) {
    added.current = addedSince(last.current, flat);
    written.current += added.current;
    last.current = flat;
  }
  const box = useRef<HTMLSpanElement>(null);
  // The four-line view eases each new line in rather than pushing a whole line in one frame
  // (footFollow.ts); four lines leave no room for a runway, so it follows the foot itself.
  const lineBox = useRef<HTMLDivElement>(null);
  const noRunway = useRef<HTMLElement | null>(null);
  useFootFollow(lineBox, noRunway, lines !== undefined, flat);
  useStreamFade(box, lines !== undefined, flat, {
    total: written.current,
    fadeExisting: false,
    spreadMs,
  });
  useGlide(box, lines === undefined, flat, added);
  if (lines !== undefined) {
    return (
      <div
        ref={lineBox}
        className="vc-live-lines"
        style={{ "--vc-lines": lines } as CSSProperties}
        aria-label={`writing: ${flat}`}
      >
        <span ref={box}>{flat}</span>
      </div>
    );
  }
  return (
    <span className="vc-live" aria-label={`writing: ${flat}`}>
      <span ref={box}>{flat}</span>
    </span>
  );
}

/** How long a read's new words take to slide in: the server narrates every two seconds, so
 *  at a steady writing speed one glide ends as the next read lands and the line never stops. */
const GLIDE_MS = 2000;

/** The x offset a computed `transform` holds: `matrix(a, b, c, d, x, y)`, or none. */
function translateXOf(transform: string): number {
  const parts = /^matrix\(([^)]*)\)$/.exec(transform)?.[1]?.split(",");
  const x = Number(parts?.[4]);
  return Number.isFinite(x) ? x : 0;
}

/** The one-line view slides along like a ticker: a read's new words enter from the right
 *  edge and the line glides left at a steady pace, instead of jumping a read's width at once
 *  and fading words in place, which the owner found hard to read (2026-12-23). A glide still
 *  running when the next read lands carries on from where it is. */
function useGlide(
  ref: RefObject<HTMLSpanElement | null>,
  on: boolean,
  text: string,
  added: RefObject<number>,
): void {
  const run = useRef<Animation | null>(null);
  // biome-ignore lint/correctness/useExhaustiveDependencies: `text` marks each read; the DOM is read, not it
  useLayoutEffect(() => {
    const el = ref.current;
    const chars = added.current ?? 0;
    if (!on || el === null || chars <= 0 || typeof el.animate !== "function") return;
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;
    const node = el.firstChild;
    if (!(node instanceof Text)) return;
    const range = document.createRange();
    range.setStart(node, Math.max(0, node.length - chars));
    range.setEnd(node, node.length);
    const width = range.getBoundingClientRect().width;
    if (width <= 0) return;
    // Where the glide in flight has the line now, so this one starts from there.
    const now = translateXOf(getComputedStyle(el).transform);
    run.current?.cancel();
    // More than a box of new words: the oldest of them were never going to be read.
    const box = el.parentElement?.clientWidth ?? width;
    const from = Math.min(now + width, box);
    run.current = el.animate(
      [{ transform: `translateX(${from}px)` }, { transform: "translateX(0)" }],
      { duration: GLIDE_MS, easing: "linear" },
    );
  }, [on, text]);
  useEffect(() => () => run.current?.cancel(), []);
}

/** The first lines of what a turn was asked, so a card says what it is about at a glance
 *  (owner, 2026-12-22). Two lines at most, the second cut where the card ends. */
function Preview({ text }: { text: string }) {
  if (text === "") return null;
  return <span className="vc-preview">{text}</span>;
}

function Stripe({ activity }: { activity: string }) {
  return <span className="vc-stripe" style={{ background: activityColor(activity) }} />;
}

/** A running call: what it is, where from, why, and what it is doing this second. */
function RunningCall({
  call,
  now,
  onOpen,
}: {
  call: ModelCall;
  now: number;
  onOpen: (call: ModelCall) => void;
}) {
  const reading = call.first_token_ms === null;
  const where = callWhere(call);
  return (
    <button type="button" className="vc-call" onClick={() => onOpen(call)}>
      <Stripe activity={call.activity} />
      <span className="vc-body">
        <span className="vc-what">
          <i className="vitals-dot run" />
          <span className="t">{callTitle(call)}</span>
          <Via via={call.via} />
          {!call.local && <span className="kind">cloud</span>}
          <span className="el">{formatDuration(now - call.started_ms)}</span>
        </span>
        {where !== "" && <span className="vc-where">{where}</span>}
        <Preview text={call.preview} />
        {call.purpose !== "" && <span className="vc-why">{call.purpose}</span>}
        <span className="vc-phase">
          {reading ? (
            "reading the prompt…"
          ) : (
            <>
              writing · <b>{formatRate(call.decode_tps)}</b>
            </>
          )}
        </span>
        {!reading && call.live_text && <LiveLine text={call.live_text} />}
        <CallNumbers call={call} />
      </span>
      <ChevronRightIcon size={16} />
    </button>
  );
}

/** A settled call, one line of each. */
export function CallRow({
  call,
  now,
  onOpen,
}: {
  call: ModelCall;
  now: number;
  onOpen: (call: ModelCall) => void;
}) {
  const where = callWhere(call);
  const ended = call.status === "failed" || call.status === "stopped";
  const took = (call.ended_ms ?? now) - call.started_ms;
  return (
    <button type="button" className="vc-call compact" onClick={() => onOpen(call)}>
      <Stripe activity={call.activity} />
      <span className="vc-body">
        <span className="vc-what">
          <span className="t">{callTitle(call)}</span>
          <Via via={call.via} />
          {!call.local && <span className="kind">cloud</span>}
          {ended && <span className="kind bad">{call.status}</span>}
          <span className="el dim">
            {formatDuration(took)} · {ago(call.started_ms, now)}
          </span>
        </span>
        {where !== "" && <span className="vc-where">{where}</span>}
        <Preview text={call.preview} />
        {ended && call.error !== "" && <span className="vc-where bad">{call.error}</span>}
        <CallNumbers call={call} />
      </span>
      <ChevronRightIcon size={16} />
    </button>
  );
}

function sameGroup(g: ModelCallGroup, c: ModelCall): boolean {
  if (g.card !== "") return g.card === c.card;
  return (
    c.card === "" &&
    g.activity === c.activity &&
    g.kind === c.kind &&
    g.subject === c.subject &&
    g.caller === c.caller &&
    g.who === c.who &&
    g.label === c.label &&
    g.model === c.model &&
    g.via === c.via
  );
}

/** One card on the list: a turn, a lone call, or a thing's calls (a chat's naming, a
 *  creature's thinks). A turn opens its peek; a lone call its own page; a group its newest
 *  calls in place. */
function GroupRow({
  group,
  calls,
  now,
  onOpen,
  onOpenTurn,
}: {
  group: ModelCallGroup;
  calls: ModelCall[];
  now: number;
  onOpen: (call: ModelCall) => void;
  onOpenTurn: (turn: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const where = callWhere(group);
  const mine = open ? calls.filter((c) => sameGroup(group, c)) : [];
  const single = group.card.startsWith("call:");
  // A lone call older than the newest rows can't open its page from here, and it has no
  // calls to unfold, so its card only reads.
  const lone = single ? calls.find((c) => c.id === group.card.slice(5)) : undefined;
  const tap = (): void => {
    if (group.turn !== "") onOpenTurn(group.turn);
    else if (lone !== undefined) onOpen(lone);
    else if (!single) setOpen((v) => !v);
  };
  const expands = group.turn === "" && !single;
  return (
    <>
      <button
        type="button"
        className="vc-call compact"
        aria-expanded={expands ? open : undefined}
        onClick={tap}
      >
        <Stripe activity={group.activity} />
        <span className="vc-body">
          <span className="vc-what">
            <span className="t">{callTitle(group)}</span>
            <Via via={group.via} />
            {!group.local && <span className="kind">cloud</span>}
            {group.running > 0 && <i className="vitals-dot run" />}
            <span className="el dim">
              {formatDuration(group.busy_ms)}
              {group.last_ms !== null && ` · ${ago(group.last_ms, now)}`}
            </span>
          </span>
          {where !== "" && <span className="vc-where">{where}</span>}
          <Preview text={group.preview} />
          <span className="vc-nums">
            <span>
              <b>{group.calls}</b> {group.calls === 1 ? "call" : "calls"}
              {group.failed > 0 && `, ${group.failed} failed`}
            </span>
            {group.input_tokens > 0 && (
              <span>
                <b>{formatCount(group.input_tokens)}</b> in
                {cachedShare(group.input_tokens, group.cached_tokens)}
              </span>
            )}
            {group.output_tokens > 0 && (
              <span>
                <b>{formatCount(group.output_tokens)}</b> out
              </span>
            )}
            {group.prefill_tps !== null && <span>prefill {formatRate(group.prefill_tps)}</span>}
            {group.decode_tps !== null && <span>decode {formatRate(group.decode_tps)}</span>}
            <span>{group.model}</span>
          </span>
        </span>
        {!expands && (group.turn !== "" || lone !== undefined) && <ChevronRightIcon size={16} />}
      </button>
      {open && (
        // Indented under its group so the opened calls read as its children, not as more
        // groups in the same list.
        <section className="vc-children" aria-label={`${callTitle(group)} calls`}>
          {mine.length > 0 ? (
            mine.map((c) => <CallRow key={c.id} call={c} now={now} onOpen={onOpen} />)
          ) : (
            <p className="vc-empty">Older than the newest {calls.length} calls kept one by one.</p>
          )}
        </section>
      )}
    </>
  );
}

function More({
  hidden,
  total,
  open,
  onToggle,
}: {
  hidden: number;
  total: number;
  open: boolean;
  onToggle: () => void;
}) {
  return (
    <button type="button" className="vitals-more" aria-expanded={open} onClick={onToggle}>
      <span>{open ? "Show fewer" : `Show all ${total}`}</span>
      {!open && <span className="hint">{hidden} more</span>}
    </button>
  );
}

/** Lone calls that ran back to back looking alike (a debug run's eval cases) fold under the
 *  first as "N more like this", so separate cards never flood the list (owner, 2026-12-22). */
export type CardRun = { lead: ModelCallGroup; rest: ModelCallGroup[] };

const RUN_FOLD_AT = 3;

export function foldRuns(groups: ModelCallGroup[]): CardRun[] {
  const out: CardRun[] = [];
  for (const g of groups) {
    const last = out[out.length - 1];
    const alike =
      last !== undefined &&
      g.card.startsWith("call:") &&
      last.lead.card.startsWith("call:") &&
      g.running === 0 &&
      callTitle(g) === callTitle(last.lead) &&
      g.via === last.lead.via;
    if (alike) last.rest.push(g);
    else out.push({ lead: g, rest: [] });
  }
  // A short run reads fine as it is; only a long one folds.
  return out.flatMap((r) =>
    r.rest.length + 1 >= RUN_FOLD_AT
      ? [r]
      : [r.lead, ...r.rest].map((lead) => ({ lead, rest: [] })),
  );
}

function groupKey(g: ModelCallGroup): string {
  return g.card !== ""
    ? g.card
    : JSON.stringify([g.activity, g.kind, g.subject, g.caller, g.who, g.label, g.model, g.via]);
}

type Tab = "turns" | "calls" | "slow";

/** A slow call's row: what it was, and a bar for its decode speed against the fastest
 *  listed, so the slow ones read at a glance. */
function SlowRow({
  call,
  top,
  onOpen,
}: {
  call: ModelCall;
  top: number;
  onOpen: (call: ModelCall) => void;
}) {
  const tps = call.decode_tps ?? 0;
  const share = top > 0 ? tps / top : 0;
  const tone = share < 0.5 ? "bad" : share < 0.8 ? "warn" : "ok";
  const what = call.preview !== "" ? call.preview.split("\n")[0] : callWhere(call);
  return (
    <button type="button" className="vc-slow" onClick={() => onOpen(call)}>
      <span className="vc-slow-name">
        <span className="t">{callTitle(call)}</span>
        {what !== "" && <span className="vc-slow-what">{what}</span>}
      </span>
      <span className={`vc-slow-bar ${tone}`} style={{ width: `${Math.max(6, share * 72)}px` }} />
      <span className="vc-slow-tps">{formatRate(call.decode_tps)}</span>
    </button>
  );
}

/** Running calls first (what the GPU is doing this second), then the window's calls under
 *  one tab row (owner's pick D of docs/mocks/vitals-turns/, 2026-12-22): Turns, a card per
 *  turn or thing; Calls, each call newest first; Slowest, the range's slowest by decode. */
export function CallsSection({
  calls,
  slowest,
  rangeLabel,
  now,
  onOpen,
  onOpenTurn,
}: {
  calls: ModelCalls | null;
  /** The range's slowest on-box calls by decode speed, slowest first. */
  slowest: ModelCall[];
  rangeLabel: string;
  now: number;
  onOpen: (call: ModelCall) => void;
  onOpenTurn: (turn: string) => void;
}) {
  const [all, setAll] = useState(false);
  const [tab, setTab] = useState<Tab>("turns");
  const [unfolded, setUnfolded] = useState<ReadonlySet<string>>(() => new Set());
  const [help, setHelp] = useState(false);
  if (calls === null) return <p className="vitals-quiet">reading the model calls…</p>;
  const total = calls.groups.reduce((n, g) => n + g.calls, 0);
  const groups = [...calls.groups].sort(
    (a, b) => b.running - a.running || (b.last_ms ?? 0) - (a.last_ms ?? 0),
  );
  const runs = foldRuns(groups);
  const shown = all ? runs : runs.slice(0, ROW_CAP);
  const top = Math.max(0, ...slowest.map((c) => c.decode_tps ?? 0));
  const tabs: { key: Tab; label: string }[] = [
    { key: "turns", label: `Turns ${formatCount(groups.length)}` },
    { key: "calls", label: `Calls ${formatCount(total)}` },
    { key: "slow", label: "Slowest" },
  ];
  const card = (g: ModelCallGroup) => (
    <GroupRow
      key={groupKey(g)}
      group={g}
      calls={calls.calls}
      now={now}
      onOpen={onOpen}
      onOpenTurn={onOpenTurn}
    />
  );
  return (
    <>
      {calls.running.length > 0 && (
        <>
          <div className="vitals-sec-head">
            Running now <span className="count live">{calls.running.length}</span>
          </div>
          <section className="vc-list">
            {calls.running.map((c) => (
              <RunningCall
                key={c.id}
                call={c}
                now={now}
                onOpen={(call) => (call.turn !== "" ? onOpenTurn(call.turn) : onOpen(call))}
              />
            ))}
          </section>
        </>
      )}
      <div className="vitals-sec-head">
        Model calls, last {rangeLabel} <span className="count">{formatCount(total)}</span>
        <button
          type="button"
          className="vc-info"
          aria-label="What these numbers mean"
          aria-expanded={help}
          onClick={() => setHelp((v) => !v)}
        >
          i
        </button>
      </div>
      {help && (
        <p className="vitals-note">
          Every call to a model, whoever made it. Prefill is the prompt read fresh (not from cache);
          decode is the answer written. Cloud calls are listed but use no GPU.
        </p>
      )}
      {groups.length === 0 ? (
        <p className="vitals-quiet">No model calls in the last {rangeLabel}.</p>
      ) : (
        <>
          <div className="seg-row vc-tabs" role="tablist" aria-label="Model calls">
            {tabs.map((t, i) => (
              <button
                key={t.key}
                id={`vc-tab-${t.key}`}
                type="button"
                role="tab"
                aria-selected={tab === t.key}
                aria-controls="vc-tabpanel"
                tabIndex={tab === t.key ? 0 : -1}
                className={`seg${tab === t.key ? " seg-on" : ""}`}
                onClick={() => setTab(t.key)}
                onKeyDown={(e) => {
                  // The tab pattern: arrows move along the row, one stop in the tab order.
                  const step = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
                  if (step === 0) return;
                  e.preventDefault();
                  const next = tabs[(i + step + tabs.length) % tabs.length];
                  if (next === undefined) return;
                  setTab(next.key);
                  document.getElementById(`vc-tab-${next.key}`)?.focus();
                }}
              >
                {t.label}
              </button>
            ))}
          </div>
          <section
            className="vc-list"
            id="vc-tabpanel"
            role="tabpanel"
            aria-labelledby={`vc-tab-${tab}`}
          >
            {tab === "turns" && (
              <>
                {shown.map((r) => {
                  const key = groupKey(r.lead);
                  const open = unfolded.has(key);
                  return (
                    <div key={key} className="vc-run">
                      {card(r.lead)}
                      {r.rest.length > 0 && !open && (
                        <button
                          type="button"
                          className="vitals-more vc-fold"
                          onClick={() => setUnfolded((prev) => new Set(prev).add(key))}
                        >
                          <span>
                            {r.rest.length} more like this <Via via={r.lead.via} />
                          </span>
                          <span className="hint">each 1 call</span>
                        </button>
                      )}
                      {open && r.rest.map(card)}
                    </div>
                  );
                })}
                {runs.length > ROW_CAP && (
                  <More
                    hidden={runs.length - shown.length}
                    total={runs.length}
                    open={all}
                    onToggle={() => setAll((v) => !v)}
                  />
                )}
              </>
            )}
            {tab === "calls" && (
              <>
                {calls.calls.map((c) => (
                  <CallRow key={c.id} call={c} now={now} onOpen={onOpen} />
                ))}
                {calls.calls.length < total && (
                  <p className="vc-empty">
                    The newest {calls.calls.length} of {formatCount(total)}.
                  </p>
                )}
              </>
            )}
            {tab === "slow" &&
              (slowest.length === 0 ? (
                <p className="vitals-quiet">No on-box call in the last {rangeLabel} was timed.</p>
              ) : (
                <>
                  <p className="vc-empty">By decode speed, slowest first.</p>
                  {slowest.map((c) => (
                    <SlowRow key={c.id} call={c} top={top} onOpen={onOpen} />
                  ))}
                </>
              ))}
          </section>
        </>
      )}
    </>
  );
}

function Metric({ k, v }: { k: string; v: ReactNode }) {
  return (
    <div className="vc-metric">
      <span>{k}</span>
      <b>{v}</b>
    </div>
  );
}

/** Level 2: one call, whichever list it was opened from. */
export function CallDetail({
  call,
  now,
  onClose,
  turnAction,
}: {
  call: ModelCall;
  now: number;
  onClose: () => void;
  /** "Turn details" for a chat call whose turn is in the run log, or nothing. */
  turnAction: ReactNode;
}) {
  const running = call.ended_ms === null;
  const end = call.ended_ms ?? now;
  const first = call.first_token_ms;
  const prefillMs = first !== null ? first - call.started_ms : end - call.started_ms;
  const writeMs = first !== null ? end - first : 0;
  const where = callWhere(call);
  const fresh =
    call.input_tokens !== null ? Math.max(0, call.input_tokens - (call.cached_tokens ?? 0)) : null;
  const status = running
    ? "Running"
    : call.status === "ok"
      ? "Finished"
      : call.status.charAt(0).toUpperCase() + call.status.slice(1);
  return (
    <div className="subscreen vitals-level2">
      <header className="top-bar">
        <button type="button" className="back-btn" onClick={onClose} aria-label="Back">
          <ChevronLeftIcon size={22} />
          <span className="screen-title">{callTitle(call)}</span>
        </button>
      </header>
      <main className="screen-body vitals-detail">
        <section className="card vc-hero">
          <div className="vc-hero-top">
            <i
              className={`vitals-dot ${running ? "run" : call.status === "ok" ? "done" : "err"}`}
            />
            <span>
              {status} · {formatDuration(end - call.started_ms)} · started{" "}
              {new Date(call.started_ms).toLocaleTimeString([], {
                hour: "numeric",
                minute: "2-digit",
              })}
            </span>
            <span className="vc-badge" style={{ borderColor: activityColor(call.activity) }}>
              {ACTIVITIES.find((a) => a.key === call.activity)?.name ?? call.activity}
            </span>
          </div>
          <div className="vc-hero-title">{callTitle(call)}</div>
          {where !== "" && <div className="vc-where">{where}</div>}
          <Preview text={call.preview} />
          {call.purpose !== "" && <div className="vc-why">{call.purpose}</div>}
          {running && call.live_text && <LiveLine text={call.live_text} lines={4} />}
          {call.error !== "" && <div className="vc-error">{call.error}</div>}
        </section>

        <div className="vitals-sec-head">Where the time went</div>
        <section className="card vc-time">
          <div className="vc-phases" aria-hidden="true">
            <i className="prefill" style={{ flex: Math.max(prefillMs, 1) }} />
            {writeMs > 0 && <i className="write" style={{ flex: writeMs }} />}
          </div>
          <div className="vc-phase-labels">
            <span>
              {first === null && running ? "reading the prompt… " : "prefill "}
              {formatDuration(prefillMs)}
            </span>
            {writeMs > 0 && (
              <span>
                {running ? "writing " : "decode "}
                {formatDuration(writeMs)}
                {running ? "…" : ""}
              </span>
            )}
          </div>
          <div className="vc-metrics">
            <Metric
              k="Prompt in"
              v={call.input_tokens === null ? "—" : formatCount(call.input_tokens)}
            />
            <Metric
              k="From cache"
              v={
                call.input_tokens && call.cached_tokens !== null
                  ? `${Math.round((call.cached_tokens / call.input_tokens) * 100)}%`
                  : "—"
              }
            />
            <Metric k="Prefill speed" v={formatRate(call.prefill_tps)} />
            <Metric
              k={running ? "Written so far" : "Written"}
              v={formatCount(call.output_tokens ?? call.live_tokens ?? 0)}
            />
            <Metric k="Decode speed" v={formatRate(call.decode_tps)} />
            <Metric
              k="First word"
              v={first === null ? "—" : formatDuration(first - call.started_ms)}
            />
          </div>
          <CallSpeedGraph call={call} now={now} />
          <p className="vitals-note">
            {call.timed_by_engine
              ? `Timed by the engine. Prefill read ${fresh === null ? "the" : formatCount(fresh)} fresh prompt tokens.`
              : "Split at the first word, so a cold model load counts as prefill."}
          </p>
        </section>

        <div className="vitals-sec-head">Ran on</div>
        <section className="card vitals-kv">
          <Field k="model" v={`${call.model}${call.local ? " · on the GPU" : " · cloud"}`} />
          {call.task !== "" && <Field k="task" v={call.task} mono />}
          <Field k="caller" v={call.caller} />
          <Field k="process" v={call.source} />
          {call.via !== "" && <Field k="set going by" v={call.via} />}
          {call.ref !== "" && <Field k="belongs to" v={call.ref} mono />}
        </section>
        {turnAction}
      </main>
    </div>
  );
}

/** How often a running call's trace is re-read: the server narrates it every two seconds. */
const TRACE_POLL_MS = 2000;

/** A call's trace, re-read while it runs and read once when it has ended. */
function useCallTrace(id: string, running: boolean): CallTrace | null {
  const [trace, setTrace] = useState<{ id: string; value: CallTrace } | null>(null);
  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const load = async (): Promise<void> => {
      try {
        const value = await api.opsVitalsCallTrace(id);
        if (!cancelled) setTrace({ id, value });
      } catch {
        // No graph is survivable: the numbers above still say how fast it ran.
      }
      if (!cancelled && running) timer = setTimeout(() => void load(), TRACE_POLL_MS);
    };
    void load();
    return () => {
      cancelled = true;
      if (timer !== null) clearTimeout(timer);
    };
  }, [id, running]);
  return trace?.id === id ? trace.value : null;
}

/** Decode speed across the call, from its output count every couple of seconds, with the
 *  prefill stretch shaded and labeled by its average. Prefill is one number because the
 *  engine reports the prompt read only as a whole; drawing it on the decode axis would put
 *  two measures on one scale. */
export function CallSpeedGraph({ call, now }: { call: ModelCall; now: number }) {
  const running = call.ended_ms === null;
  const trace = useCallTrace(call.id, running);
  if (trace === null) return null;
  // A running call's end is now on the box's clock, which its stamps are on.
  const total = Math.max((trace.ended_ms ?? now - vitalsClockOffset()) - trace.started_ms, 1);
  const prefillEnd =
    trace.first_token_ms !== null
      ? trace.first_token_ms - trace.started_ms
      : running
        ? total
        : (trace.prompt_ms ?? 0);
  // Each stretch between two readings, at the rate it wrote; the first starts at the first
  // token, when writing began.
  const steps: { a: number; b: number; v: number }[] = [];
  let prevMs = prefillEnd;
  let prevN = 0;
  for (const [ms, n] of trace.points) {
    if (ms > prevMs && n >= prevN)
      steps.push({ a: prevMs, b: ms, v: ((n - prevN) / (ms - prevMs)) * 1000 });
    if (ms > prevMs) {
      prevMs = ms;
      prevN = n;
    }
  }
  const top = Math.max(...steps.map((x) => x.v), call.decode_tps ?? 0, 1) * 1.15;
  const x = (ms: number) => (Math.min(Math.max(ms, 0), total) / total) * 100;
  const y = (v: number) => 60 - (v / top) * 56;
  // One stepped line: each stretch begins where the last ended, so it never breaks apart.
  const line = steps
    .map((st, i) => `${i === 0 ? `M${x(st.a)},` : "V"}${y(st.v)}H${x(st.b)}`)
    .join("");
  const label = "Decode speed over the call";
  return (
    <div className="vc-call-graph">
      <div className="vc-call-graph-head">
        <span>{label}</span>
        {steps.length > 0 && <span>top {formatRate(Math.round(top / 1.15))}</span>}
      </div>
      <svg viewBox="0 0 100 60" preserveAspectRatio="none" role="img" aria-label={label}>
        {prefillEnd > 0 && (
          <rect x={0} y={0} width={x(prefillEnd)} height={60} className="prefill" />
        )}
        {line !== "" && <path d={line} className="ln" />}
        <line x1={0} x2={100} y1={60} y2={60} className="base" />
      </svg>
      <div className="vc-call-graph-axis">
        <span>
          {prefillEnd > 0
            ? `prefill ${formatDuration(prefillEnd)}${call.prefill_tps === null ? "" : ` · ${formatRate(call.prefill_tps)} avg`}`
            : "start"}
        </span>
        <span>{running ? "now" : formatDuration(total)}</span>
      </div>
      {steps.length === 0 && (
        <p className="vitals-note">
          {running && trace.first_token_ms === null
            ? "Still reading the prompt; the line starts with the first word."
            : "Too short to graph: it wrote its answer between two readings."}
        </p>
      )}
    </div>
  );
}

function Field({ k, v, mono = false }: { k: string; v: string; mono?: boolean }) {
  return (
    <div className="vitals-field">
      <span className="k">{k}</span>
      <span className={`v${mono ? " mono" : ""}`}>{v}</span>
    </div>
  );
}
