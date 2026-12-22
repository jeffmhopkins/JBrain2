// Box vitals: what the box is doing, and who is doing it.
//
// Binding mocks: docs/mocks/vitals-v2/a-timeline.html (mock A, "who's using the GPU") and
// docs/mocks/vitals-speed-lines/ (mock C, the speed lines). Level 1 is the GPU graph stacked
// by the feature that held the box's models, over ranges from 15 minutes to 7 days, with the
// busiest on-box model's prefill and decode speed drawn over it as two lines, then one list
// of model calls, each saying what it is, where it came from, why it ran, and how fast it
// read (prefill) and wrote (decode). Tapping a call pushes level 2, that call alone; the run log's agent runs and the box's own events
// (loads, renders) stay below as the detail behind a turn and the work no call explains.
//
// The graph is one timeline (vitalsWindow.ts): its last hour plots the 1 Hz stream the top
// bar already holds (hostVitals.ts, seeded from the box's hour-long ring), and the rest reads
// the box's host history.

import { useEffect, useRef, useState } from "react";

import {
  type BoxEvent,
  type CallAttribution,
  type CallSpeed,
  type CapturedPrompt,
  type LiveTurn,
  type LiveTurns,
  type ModelCall,
  type ModelCalls,
  type ModelSpeed,
  type SpeedPoint,
  type TurnDetail as TurnDetailPayload,
  type VitalsRangeHistory,
  api,
} from "../api/client";
import { type PlotLine, type StackedColumn, StackedGpuPlot } from "../components/StackedGpuPlot";
import { ChevronLeftIcon, ChevronRightIcon } from "../components/icons";
import {
  type VitalsSample,
  perSecond,
  seedVitalsHistory,
  vitalsClockOffset,
  vitalsDiagnostics,
  vitalsHistory,
} from "../hostVitals";
import { useForeground } from "../visibility";
import {
  ACTIVITIES,
  CallDetail,
  CallsSection,
  ROW_CAP,
  callTitle,
  formatDuration,
  formatRate,
} from "./vitalsCalls";
import { type SpeedLine, buildSpeedLines, speedDuring } from "./vitalsSpeedLines";
import {
  type GraphWindow,
  type Grid,
  fromView,
  gridColumns,
  gridCovers,
  gridEnd,
  gridKey,
  planGrid,
  pollFor,
  spanLabel,
  toView,
  viewBounds,
} from "./vitalsWindow";

/** The ranges, each with how many columns the graph draws and how often its slower reads
 *  poll. `live` ranges plot the browser's own 1 Hz ring; the rest read the box's history. */
const RANGES = [
  { key: "15m", seconds: 900, buckets: 90, live: true, pollMs: 1000 },
  { key: "1h", seconds: 3600, buckets: 120, live: true, pollMs: 2000 },
  { key: "6h", seconds: 6 * 3600, buckets: 144, live: false, pollMs: 15_000 },
  { key: "24h", seconds: 86_400, buckets: 144, live: false, pollMs: 30_000 },
  { key: "7d", seconds: 7 * 86_400, buckets: 168, live: false, pollMs: 60_000 },
] as const;

type Range = (typeof RANGES)[number];
type RangeKey = Range["key"];

/** ONE clock for the live part of this surface, matching the vitals stream's own 1 Hz.
 *
 *  A page that claims to be live is live throughout: the running calls, their speeds and
 *  the graph all move together. The wide ranges' aggregates poll slower (`pollMs`), since
 *  a week does not change in a second and its read walks the week's rows. Affordable
 *  because it is bounded: owner-only, only while this screen is open, foreground only. */
const TICK_MS = 1000;

/** How often the browser's view of the stream is reported to the box. Slow on purpose: it
 *  is read back after the fact through the debug token, not watched live, and it must not
 *  add a request a second to a box that may already be unwell. */
const BEACON_MS = 15_000;

/** How often the call list is re-read on a range wider than the live ones. */
const WIDE_CALLS_MS = 5000;

/** The box's own ring: an hour of one-second samples, the widest live range. */
const HISTORY_SECONDS = 3600;

/** The run log's and the box events' widest window: they answer for the moment, not the
 *  week, so past 15 minutes those two lists say "last 15m" rather than pretend. */
const MOMENT_SECONDS = 900;

/** How often the box's record is re-read, and how much of it is asked for.
 *
 *  The live stream is the graph's source, and while it is down — a reconnect, a deploy —
 *  nothing records those seconds in the browser. The box recorded them anyway, and the
 *  seeding merge only fills seconds this session lacks, so re-reading a short window
 *  turns a reconnect from a hole in the trace into a hole for a few seconds. */
const RESEED_MS = 30_000;
const RESEED_SECONDS = 120;

const KIND_LABEL: Record<string, string> = {
  agent: "agent",
  subagent: "sub-agent",
  pipeline: "workflow",
  integration: "integration",
  job: "job",
};

/** The selected level-2 layer, held by App: a run id, or `call:<id>` for a model call. */
const CALL_PREFIX = "call:";
/** Joins a call's layer to the turn opened from it; App's back strips from here. */
export const TURN_FROM_CALL = "|";

interface VitalsScreenProps {
  /** The layer whose detail is open, held by App so the back gesture and the platform
   *  back button climb one level at a time like every other stacked layer. */
  selectedTurnId: string | null;
  onSelectTurn: (id: string | null) => void;
}

export function VitalsScreen({ selectedTurnId, onSelectTurn }: VitalsScreenProps) {
  const [rangeKey, setRangeKey] = useState<RangeKey>("15m");
  const range = RANGES.find((r) => r.key === rangeKey) ?? RANGES[0];
  const moment = Math.min(range.seconds, MOMENT_SECONDS);
  const momentLabel = range.seconds > MOMENT_SECONDS ? "15m" : range.key;
  useSeededHistory();
  // A week's grouping is not re-read every second; the running calls it carries then move at
  // the wide range's slower pace, which the live ranges are for.
  const calls = useWindowPoll<ModelCalls | null>(
    range.seconds,
    api.opsVitalsCalls,
    null,
    range.live ? TICK_MS : WIDE_CALLS_MS,
  );
  // The preset's own read, for the medians row and the slowest calls in the list below; the
  // graph reads the speeds of whatever window it was dragged to itself.
  const speed = useWindowPoll<CallSpeed | null>(
    range.seconds,
    (s) => api.opsVitalsSpeed(s, range.buckets),
    null,
    Math.max(range.pollMs, 5000),
  );
  const roster = useLiveTurns(moment);
  const events = useWindowPoll<BoxEvent[]>(moment, api.opsVitalsEvents, [], TICK_MS);
  const now = useNow();

  // The open call is kept as last seen, so it stays readable after it leaves the newest
  // rows; while it is still in a poll, the poll's copy (live speeds) wins.
  const [openCall, setOpenCall] = useState<ModelCall | null>(null);
  // `call:<id>` is a call's page; `call:<id>|<run>` is a turn opened from that page, so the
  // back gesture climbs to the call before level 1 (App strips the last part).
  const [callPart, turnFromCall] = selectedTurnId?.startsWith(CALL_PREFIX)
    ? (selectedTurnId.split(TURN_FROM_CALL) as [string, string | undefined])
    : [null, undefined];
  const callId = callPart === null ? null : callPart.slice(CALL_PREFIX.length);
  const fresh =
    callId === null
      ? null
      : ([...(calls?.running ?? []), ...(calls?.calls ?? []), ...(speed?.slowest ?? [])].find(
          (c) => c.id === callId,
        ) ?? null);
  const shownCall = callId === null ? null : (fresh ?? (openCall?.id === callId ? openCall : null));
  const turnId = callId === null ? selectedTurnId : (turnFromCall ?? null);
  const selectedTurn = roster?.turns.find((t) => t.id === turnId) ?? null;
  const open = (call: ModelCall): void => {
    setOpenCall(call);
    onSelectTurn(`${CALL_PREFIX}${call.id}`);
  };
  // A chat call whose turn is in the run log opens that turn's step trail and raw output:
  // the turn of that chat that was running when the call started, not just the chat's first.
  const chatSession = shownCall?.ref.startsWith("chat:") ? shownCall.ref.slice(5) : null;
  const turnForCall =
    chatSession === null || shownCall === null
      ? null
      : (roster?.turns.find(
          (t) =>
            t.session_id === chatSession &&
            Date.parse(t.started_at) <= shownCall.started_ms + 1000 &&
            (t.ended_at == null || Date.parse(t.ended_at) >= shownCall.started_ms),
        ) ?? null);

  return (
    <>
      <main className="screen-body vitals-detail">
        <VitalsPlot
          range={range}
          onRange={setRangeKey}
          calls={calls}
          speed={speed}
          gpuNow={roster?.gpu_busy_percent ?? null}
        />
        <CallsSection
          calls={calls}
          slowest={speed?.slowest ?? []}
          rangeLabel={range.key}
          now={now}
          onOpen={open}
        />
        <BoxEvents events={events} range={momentLabel} />
        <Roster roster={roster} range={momentLabel} onSelect={onSelectTurn} />
        <StreamHealth />
      </main>
      {shownCall !== null && (
        <CallDetail
          call={shownCall}
          now={now}
          onClose={() => onSelectTurn(null)}
          turnAction={
            turnForCall !== null && (
              <button
                type="button"
                className="vitals-more vc-turn-link"
                onClick={() => onSelectTurn(`${callPart}${TURN_FROM_CALL}${turnForCall.id}`)}
              >
                <span>Turn details: steps, prompt and raw output</span>
                <ChevronRightIcon size={16} />
              </button>
            )
          }
        />
      )}
      {selectedTurn !== null && (
        <TurnDetail
          turn={selectedTurn}
          kids={roster?.turns.filter((t) => t.parent_run_id === selectedTurn.id) ?? []}
          onSelect={onSelectTurn}
          onClose={() => onSelectTurn(callPart)}
        />
      )}
    </>
  );
}

// ---- level 1: the plot ----------------------------------------------------

/** A range's grid on the box's clock: whole steps, the last column holding now. Anchored, so
 *  a sample keeps its column from one poll to the next (the attribution read is stamped to
 *  the millisecond and would otherwise move every edge each second); on the box's clock, so
 *  the colors and the call times line up with the ring's samples whatever the phone's clock
 *  says. */
export function columnGrid(
  range: { seconds: number; buckets: number },
  boxNow: number,
): { startMs: number; stepMs: number; endMs: number } {
  const stepMs = (range.seconds * 1000) / range.buckets;
  const startMs = (Math.floor(boxNow / stepMs) - range.buckets + 1) * stepMs;
  return { startMs, stepMs, endMs: startMs + range.buckets * stepMs };
}

/** A range's columns ending now: the live ranges from the ring, the rest from the box. */
export function buildColumns(
  range: { seconds: number; buckets: number; live: boolean },
  samples: VitalsSample[],
  wide: VitalsRangeHistory | null,
  attribution: CallAttribution | null,
  now: number,
  offsetMs = 0,
): { columns: StackedColumn[]; startMs: number; stepMs: number } {
  const { startMs, stepMs } = columnGrid(range, now - offsetMs);
  const columns = columnsOn(
    { startMs, stepMs, n: range.buckets },
    range.live ? samples : [],
    range.live ? null : wide,
    attribution,
    now,
    offsetMs,
  );
  return { columns, startMs, stepMs };
}

/** Each column's GPU reading, split by the features' share of model-busy time. The reading
 *  is the browser's one-second ring where it holds the column (the last hour) and the box's
 *  history elsewhere, so a window reaching back past the hour joins the two. */
export function columnsOn(
  grid: { startMs: number; stepMs: number; n: number },
  samples: VitalsSample[],
  wide: VitalsRangeHistory | null,
  attribution: CallAttribution | null,
  now: number,
  offsetMs = 0,
): StackedColumn[] {
  const { startMs, stepMs, n } = grid;
  const boxNow = now - offsetMs;
  // An attribution read for another grid (still in flight after a switch) is not drawn.
  const att =
    attribution !== null && Math.abs(attribution.step_ms - stepMs) < 1 ? attribution : null;
  const shift = att === null ? 0 : Math.round((att.start_ms - startMs) / stepMs);
  const tally = () => ({
    sum: new Array<number>(n).fill(0),
    count: new Array<number>(n).fill(0),
    peak: new Array<number | null>(n).fill(null),
  });
  const ring = tally();
  const box = tally();
  const add = (
    t: ReturnType<typeof tally>,
    at: number,
    gpu: number | null,
    max: number | null,
  ): void => {
    if (gpu === null) return;
    const i = Math.floor((at - startMs) / stepMs);
    if (i < 0 || i >= n) return;
    t.sum[i] = (t.sum[i] ?? 0) + gpu;
    t.count[i] = (t.count[i] ?? 0) + 1;
    t.peak[i] = Math.max(t.peak[i] ?? 0, max ?? gpu);
  };
  if (samples.length > 0 && startMs + n * stepMs > boxNow - HISTORY_SECONDS * 1000) {
    // Bucketed by whole second through perSecond, so a reconnect's duplicate second counts
    // once, at its higher reading; the ring is on the phone's clock, the grid on the box's.
    const perSec = perSecond(samples, HISTORY_SECONDS, (x) => x.gpu, now);
    const first = (Math.floor(now / 1000) - HISTORY_SECONDS + 1) * 1000 - offsetMs;
    perSec.forEach((v, k) => add(ring, first + k * 1000, v, null));
  }
  for (const x of wide?.samples ?? []) add(box, x.at_ms, x.gpu, x.gpu_max ?? null);
  const stepS = stepMs / 1000;
  return ring.sum.map((_, i): StackedColumn => {
    const src = (ring.count[i] ?? 0) > 0 ? ring : box;
    const c = src.count[i] ?? 0;
    const gpu = c === 0 ? null : (src.sum[i] ?? 0) / c;
    const busy = ACTIVITIES.map((a) => att?.busy_s[a.key]?.[i - shift] ?? 0);
    const held = busy.reduce((x, y) => x + y, 0);
    // The colored part is the GPU reading times how much of the bucket some call held a
    // model or ran a render; what is left (a load) stays neutral. The column holding now
    // has only lived its elapsed part, so it is measured against that, not a whole step.
    const lived = Math.min(stepS, Math.max((boxNow - (startMs + i * stepMs)) / 1000, 1));
    const covered = gpu === null || held === 0 ? 0 : gpu * Math.min(1, held / lived);
    return {
      gpu,
      peak: src.peak[i] ?? null,
      parts: busy.map((x) => (held === 0 ? 0 : (covered * x) / held)),
    };
  });
}

function clock(ms: number, withDay: boolean): string {
  const d = new Date(ms);
  const time = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  return withDay ? `${d.toLocaleDateString([], { weekday: "short" })} ${time}` : time;
}

/** How long a moved window must sit still before its columns are re-read for it. */
const REGRID_MS = 250;

/** The graph's speeds are re-read at most this often: the heaviest of its reads. */
const SPEED_POLL_MS = 5000;

interface GridData {
  key: string;
  grid: Grid;
  attribution: CallAttribution | null;
  wide: VitalsRangeHistory | null;
  speed: CallSpeed | null;
}

/** The graph's reads for one grid, together, so the columns on screen and their colors,
 *  history and speeds always belong to one grid: a new grid takes over the plot when its
 *  reads land, and until then the last one stays drawn (the window over it already moved). */
function useGridData(grid: Grid): GridData | null {
  const foreground = useForeground();
  const [held, setHeld] = useState<GridData | null>(null);
  const key = gridKey(grid);
  const every = pollFor(grid);
  const current = useRef(grid);
  current.current = grid;

  useEffect(() => {
    if (!foreground) return;
    const g = current.current;
    let cancelled = false;
    let speed: { at: number; value: CallSpeed | null } | null = null;
    const load = async (): Promise<void> => {
      const boxNow = Date.now() - vitalsClockOffset();
      const end = gridEnd(g, boxNow);
      const n = gridColumns(g, boxNow);
      const seconds = (n * g.stepMs) / 1000;
      // A grid ending in the past asks for that end; one following now leaves it to the box.
      const until = g.endMs === null ? null : end - 1;
      const stale = speed === null || Date.now() - speed.at >= SPEED_POLL_MS;
      try {
        const [attribution, wide, fresh] = await Promise.all([
          api.opsVitalsAttribution(seconds, n, until),
          g.ring ? null : api.opsVitalsRangeHistory(seconds, n, g.endMs === null ? null : end),
          stale ? api.opsVitalsSpeed(seconds, n, until) : (speed?.value ?? null),
        ]);
        if (stale) speed = { at: Date.now(), value: fresh };
        if (!cancelled) setHeld({ key, grid: g, attribution, wide, speed: fresh });
      } catch {
        // A failed read leaves what is on screen; the next tick retries.
      }
    };
    // Chained from completion, NOT setInterval: a read slower than the period would stack
    // requests on exactly the busy box this screen exists to watch.
    let timer: ReturnType<typeof setTimeout> | null = null;
    const loop = async (): Promise<void> => {
      await load();
      if (!cancelled) timer = setTimeout(() => void loop(), every);
    };
    void loop();
    return () => {
      cancelled = true;
      if (timer !== null) clearTimeout(timer);
    };
  }, [foreground, key, every]);

  return held;
}

function VitalsPlot({
  range,
  onRange,
  calls,
  speed: preset,
  gpuNow,
}: {
  range: Range;
  onRange: (r: RangeKey) => void;
  calls: ModelCalls | null;
  /** The preset's trailing read: the medians row under the graph. */
  speed: CallSpeed | null;
  gpuNow: number | null;
}) {
  const samples = useTickingHistory(HISTORY_SECONDS);
  const now = Date.now();
  const offset = vitalsClockOffset();
  const boxNow = now - offset;
  const [win, setWin] = useState<GraphWindow>(() => ({
    spanMs: range.seconds * 1000,
    endMs: null,
  }));
  const [want, setWant] = useState<Grid>(() => planGrid(win, boxNow));
  const [moving, setMoving] = useState(false);
  // A window that moved, or a grid that following now has outgrown, is re-cut once the
  // fingers are off it: re-reading mid-gesture would move the columns under them.
  const tick = Math.floor(now / 5000);
  // biome-ignore lint/correctness/useExhaustiveDependencies: `tick` re-checks a grid following now every few seconds, as now moves without any other dependency changing.
  useEffect(() => {
    if (moving) return;
    const t = setTimeout(() => {
      const bn = Date.now() - vitalsClockOffset();
      if (!gridCovers(want, win, bn)) setWant(planGrid(win, bn));
    }, REGRID_MS);
    return () => clearTimeout(t);
  }, [win, want, moving, tick]);
  const read = useGridData(want);
  // Under a finger the plot keeps the grid it started on: a new one landing mid-gesture would
  // re-read the gesture's start in other columns and throw the window elsewhere.
  const shown = useRef<GridData | null>(null);
  if (!moving || read?.key === shown.current?.key || shown.current === null) shown.current = read;
  const data = shown.current;
  const grid = data?.grid ?? want;
  const n = gridColumns(grid, boxNow);
  const { startMs, stepMs } = grid;
  const columns = columnsOn(
    { startMs, stepMs, n },
    samples,
    data?.wide ?? null,
    data?.attribution ?? null,
    now,
    offset,
  );
  const following = win.endMs === null;
  const view = toView(win, grid, boxNow);
  const bounds = viewBounds(grid, boxNow);
  const visEnd = win.endMs ?? boxNow;
  const visStart = visEnd - win.spanMs;
  const visible = columns.slice(
    Math.max(0, Math.floor(view.from)),
    Math.max(0, Math.ceil(view.to)),
  );
  const readings = visible.filter((c) => c.gpu !== null);
  const avg =
    readings.length === 0 ? null : readings.reduce((x, c) => x + (c.gpu ?? 0), 0) / readings.length;
  const top = readings.reduce((x, c) => Math.max(x, c.peak ?? c.gpu ?? 0), 0);
  const busyMs = (calls?.activities ?? []).reduce((x, a) => x + a.busy_ms, 0);
  const withDay = win.spanMs > 86_400_000 || visStart < boxNow - 20 * 3_600_000;
  const span = spanLabel(win.spanMs);
  const listed = [...(calls?.running ?? []), ...(calls?.calls ?? [])];
  const speed = data?.speed ?? null;
  // The lines follow one model, the busiest on the GPU: two models' speeds on one line
  // would read as the box speeding up and slowing down when it only switched models.
  // A call writing now leads over one that finished: it is what the owner is watching.
  const writing = following ? (calls?.running ?? []).find((c) => c.local) : undefined;
  const lead =
    speed?.models.find((m) => m.local && m.model === writing?.model) ??
    speed?.models.find((m) => m.local) ??
    null;
  // The calls list is the newest calls: they join the lines only while the window is on now.
  const running = following
    ? (calls?.running ?? []).filter((c) => c.local && c.model === lead?.model)
    : [];
  const points = following
    ? withFreshCalls(lead?.points ?? [], calls?.calls ?? [], lead?.model ?? null)
    : (lead?.points ?? []);
  const traced =
    speed !== null && lead?.decode_cols != null
      ? { startMs: speed.grid_start_ms, stepMs: speed.step_ms, values: lead.decode_cols }
      : null;
  // A window away from now has no reading "now" for the meters to lead its newest column.
  const meterNow = following ? now : Number.POSITIVE_INFINITY;
  const speedLines = buildSpeedLines(points, running, { startMs, stepMs, n }, boxNow, {
    // The ring keeps the box's own meters for its hour, one reading a second; past it the
    // calls' per-column output and their own averages draw the lines.
    decode: decodeColumns(
      samples,
      lead?.model ?? null,
      startMs,
      stepMs,
      n,
      offset,
      meterNow,
      traced,
    ),
    prefill: prefillColumns(samples, startMs, stepMs, n, offset, meterNow),
  });
  // The tip names the calls the line drew, a running call included, by their own averages:
  // up to eighteen hours of loaded columns the decode line itself reads the box's per-column output instead.
  const tipPoints = [
    ...points,
    ...running.map((c) => ({
      at_ms: c.started_ms,
      first_token_ms: c.first_token_ms,
      end_ms: boxNow,
      prefill_tps: c.prefill_tps,
      decode_tps: c.decode_tps,
    })),
  ];
  const lines: PlotLine[] = [
    { key: "prefill", className: "speed-prefill", ...plotLine(speedLines.prefill) },
    { key: "decode", className: "speed-decode", ...plotLine(speedLines.decode) },
  ];
  const hasLines = lines.some((l) => l.d !== "" || l.live !== "");
  const fine = stepMs <= 30_000;

  const tip = (i: number) => {
    const col = columns[i];
    if (col === undefined) return null;
    const t0 = startMs + i * stepMs;
    const t1 = t0 + stepMs;
    // Fine columns name the calls in flight; a wide column holds too many, so it gives each
    // feature's share instead. Never a split of the GPU between calls.
    const inFlight = fine
      ? listed.filter((c) => c.local && c.started_ms < t1 && (c.ended_ms ?? boxNow) >= t0)
      : [];
    // Only the newest calls are on hand, so an older column may match none: it then reads
    // as feature shares, like a wide column's.
    const names = [...new Map(inFlight.map((c) => [callTitle(c) + c.subject, c])).values()];
    const held = col.parts.reduce((x, y) => x + y, 0);
    return (
      <>
        <p>
          <b>{clock(t0 + offset, withDay)}</b> ·{" "}
          {col.gpu === null ? "no reading" : `${Math.round(col.gpu)}% busy`}
          {!fine && col.peak !== null && ` · peak ${Math.round(col.peak)}%`}
        </p>
        {names.length > 0
          ? names.slice(0, 4).map((c) => (
              <div key={c.id}>
                <i style={{ background: ACTIVITIES.find((a) => a.key === c.activity)?.color }} />
                {callTitle(c)}
                {c.subject !== "" && ` · ${c.subject}`}
              </div>
            ))
          : ACTIVITIES.map((a, k) =>
              (col.parts[k] ?? 0) >= 0.5 && held > 0 ? (
                <div key={a.key}>
                  <i style={{ background: a.color }} />
                  {a.name}
                  <b>{Math.round(((col.parts[k] ?? 0) / held) * 100)}%</b>
                </div>
              ) : null,
            )}
        {lead !== null && <TipSpeed at={speedDuring(tipPoints, t0, t1)} />}
        {col.gpu !== null && col.gpu >= 20 && held < col.gpu / 2 && (
          <div className="dim">mostly not a model call or a render (a load)</div>
        )}
      </>
    );
  };

  const goTo = (w: GraphWindow): void => {
    setWin(w);
    setWant(planGrid(w, Date.now() - vitalsClockOffset()));
  };
  const toPreset = (r: Range): void => {
    goTo({ spanMs: r.seconds * 1000, endMs: null });
    onRange(r.key);
  };
  // The medians are of finished calls: the followed model's in the preset, else the busiest
  // model that has them.
  const medians =
    preset?.models.find((m) => m.local && m.calls > 0 && m.model === lead?.model) ??
    preset?.models.find((m) => m.local && m.calls > 0) ??
    null;

  return (
    <section className="card vitals-plot-card">
      <div className="vitals-headline">
        <span className="big">{gpuNow === null ? "—" : `${Math.round(gpuNow)}%`}</span>
        <span className="lbl">GPU busy now</span>
        <span className="rt">
          {avg === null ? "" : `${span} avg ${Math.round(avg)}% · peak ${Math.round(top)}%`}
          <br />
          {/* Held time is the preset's: it says nothing of a window dragged into the past. */}
          {following && busyMs > 0 && `models held ${formatHeld(busyMs)}`}
        </span>
      </div>
      <StackedGpuPlot
        columns={columns}
        layers={ACTIVITIES.map((a) => ({ key: a.key, color: a.color }))}
        showPeak={stepMs >= 60_000}
        renderTip={tip}
        label={`GPU busy over ${span}${following ? " to now" : ""}, colored by the feature using it`}
        lines={lines}
        view={view}
        bounds={bounds}
        onView={(v) => {
          setMoving(true);
          setWin(fromView(v, grid, Date.now() - vitalsClockOffset()));
        }}
        onSettle={() => setMoving(false)}
        onReset={() => toPreset(range)}
        showChips={following}
      />
      {readings.length === 0 && <p className="vitals-quiet">no readings for this window yet</p>}
      <div className={`vitals-axis${hasLines ? " with-chips" : ""}`}>
        <span>{following ? `−${span}` : clock(visStart + offset, withDay)}</span>
        {!following && (
          <button
            type="button"
            className="vitals-zoom-reset"
            onClick={() => goTo({ ...win, endMs: null })}
          >
            Back to now
          </button>
        )}
        <span>{following ? "now" : clock(visEnd + offset, withDay)}</span>
      </div>
      <Legend calls={calls} />
      {lead !== null && (
        <div className="vitals-lines">
          <span className="speed-prefill">
            <i />
            Prefill t/s
          </span>
          <span className="speed-decode">
            <i />
            Decode t/s
          </span>
          <span className="model">{lead.model}</span>
        </div>
      )}
      {/* biome-ignore lint/a11y/useSemanticElements: a segmented range picker, not a form group — a fieldset/legend would announce it as one. */}
      <div className="vitals-ranges" role="group" aria-label="Range">
        {RANGES.map((r) => {
          const on = following && Math.abs(win.spanMs - r.seconds * 1000) < 1000;
          return (
            <button
              key={r.key}
              type="button"
              className={on ? "on" : ""}
              aria-pressed={on}
              onClick={() => toPreset(r)}
            >
              {r.key}
            </button>
          );
        })}
      </div>
      {following && medians !== null && <SpeedRow model={medians} />}
      <p className="vitals-note">
        Pinch to zoom and drag to move back through the last 30 days; the buttons set the window's
        width and bring it back to now, as does a double tap. A finer window reads finer columns:
        one-second samples over the last hour, the box's history before it, where the dotted line is
        each column's peak. Colors split the reading by how long each feature held a model or a
        render; gray is GPU work none accounts for, like a model loading.
        {lead !== null &&
          " The lines are the speed of prefill (reading the prompt, drawn while a call reads) and decode (writing the answer, drawn while it writes), each on its own scale and each the model's whole speed, calls running at once added together; over the last hour both are the box's own meters. A chip is the newest, dashed while a call writes. The row holds the range's medians."}
      </p>
    </section>
  );
}

function plotLine(line: SpeedLine): Pick<PlotLine, "d" | "live" | "chip" | "chipY"> {
  return {
    d: line.d,
    live: line.live,
    chip: line.last === null ? null : formatChip(line.last),
    chipY: line.lastY,
  };
}

/** How recent the newest one-second sample must be for its meter reading to count as now. */
const PREFILL_NOW_MS = 3000;

type Columns = { startMs: number; stepMs: number; values: (number | null)[]; now: number | null };

/** The box's prefill meter, averaged per column over the seconds it was reading, from the
 *  one-second samples the live ranges plot (box clock: a sample's `at` less the offset).
 *  Box-wide like the meter: every slot of every model on the box. */
export function prefillColumns(
  samples: VitalsSample[],
  startMs: number,
  stepMs: number,
  n: number,
  offsetMs: number,
  phoneNow: number,
): Columns {
  return meterColumns(samples, (s) => s.prefill, startMs, stepMs, n, offsetMs, phoneNow);
}

/** The box's decode meter the same way: the engine's own count of what the followed model's
 *  slots wrote, read each second, so the decode line does not hang on which calls the box
 *  has finished or narrated (owner, 2026-12-17: a long answer drew a prefill line and no
 *  decode). Per model, as the lines follow one: with no model to follow, only a second with
 *  one model writing counts. A column the meter has no reading for (a ring from before a
 *  restart) takes the calls' per-column output, `traced`, when the box sent it. */
export function decodeColumns(
  samples: VitalsSample[],
  model: string | null,
  startMs: number,
  stepMs: number,
  n: number,
  offsetMs: number,
  phoneNow: number,
  traced: { startMs: number; stepMs: number; values: (number | null)[] } | null,
): Columns {
  const pick = (s: VitalsSample): number | null => {
    if (s.decode == null) return null;
    if (model !== null) return s.decode[model] ?? null;
    const only = Object.values(s.decode);
    return only.length === 1 ? (only[0] ?? null) : null;
  };
  const metered = meterColumns(samples, pick, startMs, stepMs, n, offsetMs, phoneNow);
  if (traced === null || Math.abs(traced.stepMs - stepMs) >= 1) return metered;
  const shift = Math.round((traced.startMs - startMs) / stepMs);
  return {
    ...metered,
    values: metered.values.map((v, i) => v ?? traced.values[i - shift] ?? null),
  };
}

function meterColumns(
  samples: VitalsSample[],
  pick: (s: VitalsSample) => number | null | undefined,
  startMs: number,
  stepMs: number,
  n: number,
  offsetMs: number,
  phoneNow: number,
): Columns {
  const sum = new Array<number>(n).fill(0);
  const count = new Array<number>(n).fill(0);
  // One reading a second: a second offered twice (a reconnect) is not counted twice.
  const seen = new Set<number>();
  for (const s of samples) {
    const v = pick(s);
    if (v == null) continue;
    const second = Math.floor(s.at / 1000);
    if (seen.has(second)) continue;
    seen.add(second);
    const i = Math.floor((s.at - offsetMs - startMs) / stepMs);
    if (i < 0 || i >= n) continue;
    sum[i] = (sum[i] ?? 0) + v;
    count[i] = (count[i] ?? 0) + 1;
  }
  const newest = samples[samples.length - 1];
  const reading = newest === undefined ? null : (pick(newest) ?? null);
  const now =
    newest !== undefined && reading !== null && phoneNow - newest.at <= PREFILL_NOW_MS
      ? reading
      : null;
  const values = count.map((c, i) => (c > 0 ? (sum[i] ?? 0) / c : null));
  // A read still going when a new column has just opened (its last second landed in the
  // column before) is drawn in the newest column, where the chip says it is.
  if (now !== null && n > 0 && values[n - 1] == null) values[n - 1] = now;
  return { startMs, stepMs, values, now };
}

/** A chip holds four characters at most, so a thousands-fast prefill reads in k. */
export function formatChip(tps: number): string {
  if (Math.round(tps) < 1000) return `${Math.round(tps)}`;
  return tps >= 9950 ? `${Math.round(tps / 1000)}k` : `${(tps / 1000).toFixed(1)}k`;
}

/** The speed read polls every few seconds and the call list every second, so a call that
 *  just finished has left the running list before the speed read has it: without this it
 *  would drop out of the line for a poll. Only calls newer than the read's newest point
 *  are added, so the read's thinning is not undone. */
export function withFreshCalls(
  points: SpeedPoint[],
  listed: ModelCall[],
  model: string | null,
): SpeedPoint[] {
  if (model === null) return points;
  const newest = points[points.length - 1]?.at_ms ?? Number.NEGATIVE_INFINITY;
  const fresh: SpeedPoint[] = [];
  for (const c of listed) {
    if (!c.local || c.model !== model || c.ended_ms === null || c.started_ms <= newest) continue;
    // The speed read's own bar for timing a call, so a call joins here only if the next
    // read will keep it: a failed call or a few tokens' noisy rate would flicker in and out.
    if (c.status !== "ok") continue;
    const fresh_in = (c.input_tokens ?? 0) - (c.cached_tokens ?? 0);
    const prefill = fresh_in >= 32 ? c.prefill_tps : null;
    const decode = (c.output_tokens ?? 0) >= 16 ? c.decode_tps : null;
    if (prefill === null && decode === null) continue;
    fresh.push({
      at_ms: c.started_ms,
      first_token_ms: c.first_token_ms,
      end_ms: c.ended_ms,
      prefill_tps: prefill,
      decode_tps: decode,
    });
  }
  return fresh.length === 0 ? points : [...points, ...fresh.sort((a, b) => a.at_ms - b.at_ms)];
}

function TipSpeed({
  at,
}: {
  at: { prefill_tps: number | null; decode_tps: number | null } | null;
}) {
  if (at === null || (at.prefill_tps === null && at.decode_tps === null)) return null;
  return (
    <div>
      {at.prefill_tps !== null && (
        <span className="speed-prefill">prefill {formatRate(at.prefill_tps)}</span>
      )}
      {at.prefill_tps !== null && at.decode_tps !== null && " · "}
      {at.decode_tps !== null && (
        <span className="speed-decode">decode {formatRate(at.decode_tps)}</span>
      )}
    </div>
  );
}

/** The range's medians for the model the lines follow. */
function SpeedRow({ model }: { model: ModelSpeed }) {
  return (
    <div className="vitals-speed-row">
      <div>
        Decode
        <b className="speed-decode">{formatRate(model.decode_tps)}</b>
      </div>
      <div>
        Prefill
        <b className="speed-prefill">{formatRate(model.prefill_tps)}</b>
      </div>
      <div>
        From cache
        <b>{model.cache_reuse === null ? "—" : `${Math.round(model.cache_reuse * 100)}%`}</b>
      </div>
      <div>
        First word
        <b>{model.ttft_ms === null ? "—" : formatDuration(model.ttft_ms)}</b>
      </div>
    </div>
  );
}

function formatHeld(ms: number): string {
  const m = Math.round(ms / 60_000);
  if (m < 60) return `${m} min`;
  return `${(m / 60).toFixed(m < 600 ? 1 : 0)} h`;
}

/** The legend doubles as each feature's share of model time, so the colors are never the
 *  only thing saying who used the box. */
function Legend({ calls }: { calls: ModelCalls | null }) {
  const total = (calls?.activities ?? []).reduce((x, a) => x + a.busy_ms, 0);
  return (
    <div className="vitals-legend">
      {ACTIVITIES.map((a) => {
        const mine = calls?.activities.find((x) => x.activity === a.key);
        const share =
          total > 0 && mine !== undefined ? Math.round((mine.busy_ms / total) * 100) : 0;
        return (
          <span key={a.key}>
            <i style={{ background: a.color }} />
            {a.name}
            {share > 0 && <b>{share}%</b>}
          </span>
        );
      })}
    </div>
  );
}

/** A wall clock for the running rows' elapsed times, ticking once a second. */
function useNow(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), TICK_MS);
    return () => clearInterval(timer);
  }, []);
  return now;
}

/** What the vitals stream itself has been doing.
 *
 *  Here because the meter failing is invisible from the box: the top bar sat blank while
 *  the server served 97% quite happily, and a connection the browser declines to open
 *  leaves no server-side trace at all. Three states need different fixes — frames not
 *  sent, sent but not arriving, arriving but dropped — and only the browser can tell them
 *  apart. Collapsed by default; it is a diagnostic, not part of the reading.
 *
 *  Also beaconed to the box (best-effort) so it can be read back through the debug token
 *  rather than requiring someone to be holding the phone. */
function StreamHealth() {
  const [open, setOpen] = useState(false);
  const [snapshot, setSnapshot] = useState<Record<string, unknown>>(() => vitalsDiagnostics());

  useEffect(() => {
    const tick = (): void => setSnapshot(vitalsDiagnostics());
    tick();
    const timer = setInterval(tick, TICK_MS);
    return () => clearInterval(timer);
  }, []);

  // Slower than the display: this is for reading back later, not for watching live, and it
  // must not add a request per second to a box that may already be struggling.
  useEffect(() => {
    const beacon = (): void => {
      void api.opsReportClientVitals(vitalsDiagnostics()).catch(() => {
        // A diagnostic that breaks the screen it is diagnosing is worse than none.
      });
    };
    beacon();
    const timer = setInterval(beacon, BEACON_MS);
    return () => clearInterval(timer);
  }, []);

  const since = snapshot.sinceLastFrameMs;
  const blind = typeof since === "number" && (since < 0 || since > 5000);

  return (
    <section className="card vitals-prompt">
      <button
        type="button"
        className="vitals-prompt-toggle"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        <span>{open ? "Hide" : "Show"} stream health</span>
        <span className="vitals-prompt-meta">
          {blind ? "no frames" : `${String(snapshot.frames)} frames`}
        </span>
      </button>
      {open && (
        <>
          <p className="vitals-note">
            The route sends a frame every second, so <b>sinceLastFrameMs</b> above a few thousand
            means the meter is blind however healthy the socket claims to be.
          </p>
          <pre>{JSON.stringify(snapshot, null, 2)}</pre>
        </>
      )}
    </section>
  );
}

// ---- level 1: what the box was doing --------------------------------------

/** The other half of the reading.
 *
 *  The plot and the roster together could not explain the box's most common busy minute:
 *  GPU pinned at 94%, roster empty. The heaviest work this box does is not a turn —
 *  loading gpt-oss-120b reads tens of GB into unified memory, the eviction that made room
 *  for it frees whatever was resident, an image render takes the whole pool — and none of
 *  it had a row anywhere. The screen could only say "the box is doing something else" and
 *  leave the owner guessing which something.
 *
 *  These events are recorded server-side as they START (jbrain.box_events), which is what
 *  makes this "loading gpt-oss-120b…" while the trace is pinned rather than a note about
 *  it a minute later. They also cross processes: a load the WORKER did — a deferred
 *  transcription, an ingest — is exactly the one nothing on screen asked for, so it is
 *  the one that most needed saying.
 *
 *  Hidden entirely when there is nothing to report. A permanently empty card teaches the
 *  eye to skip the place the answer appears. */
function BoxEvents({ events, range }: { events: BoxEvent[]; range: string }) {
  const [open, setOpen] = useState(false);
  if (events.length === 0) return null;
  // Still-running first, then newest-first. A load in flight is the reading — it is what
  // the GPU is doing THIS second — while everything below it is history, and history reads
  // newest-first.
  const ordered = [...events].sort((a, b) => {
    const live = Number(b.ended_ms === null) - Number(a.ended_ms === null);
    return live !== 0 ? live : b.at_ms - a.at_ms;
  });
  const live = ordered.filter((e) => e.ended_ms === null).length;
  // The sort puts a load in flight first, so the cap can never hide the row the screen was
  // opened for — what it hides is the tail of settled history.
  const shown = open ? ordered : ordered.slice(0, ROW_CAP);

  return (
    <>
      <div className="vitals-sec-head">
        On the box, last {range}
        <span className={`count${live > 0 ? " live" : ""}`}>{events.length}</span>
      </div>
      <section className="card vitals-events">
        {shown.map((event) => (
          <EventRow key={`${event.at_ms}-${event.kind}-${event.subject}`} event={event} />
        ))}
        {ordered.length > ROW_CAP && (
          <MoreRow
            total={ordered.length}
            hidden={ordered.length - shown.length}
            open={open}
            onToggle={() => setOpen((v) => !v)}
          />
        )}
      </section>
      <p className="vitals-note">The work behind the trace that no turn accounts for.</p>
    </>
  );
}

function EventRow({ event }: { event: BoxEvent }) {
  const running = event.ended_ms === null && event.status === "running";
  const took = (event.ended_ms ?? Date.now()) - event.at_ms;

  return (
    <div className="vitals-row">
      <span className="vr-name">
        <i className={`vitals-dot ${eventDot(event)}`} />
        <span className="n">{eventLabel(event)}</span>
        {/* Only the worker is called out. An "api" badge on every row would be noise —
            the point of the badge is that NOTHING on screen asked for this one. */}
        {event.source === "worker" && <span className="kind">background</span>}
      </span>
      {/* A prefill's detail is already the subject of its label ("reading what web_fetch
          returned…"); repeating it in the meta column would say it twice on one row. */}
      {event.detail !== "" && event.kind !== "prefill" && (
        <span className="vr-meta">{event.detail}</span>
      )}
      <span className="vr-right">
        {/* Never on a settled row: "loaded gpt-oss-120b 100%" would put a progress figure
            on a row whose whole point is that it is over. */}
        {running && event.percent != null && (
          <span className="vr-pct">{Math.round(event.percent * 100)}%</span>
        )}
        <Elapsed sinceMs={took} ticking={running} />
        <span className="vr-tok">{ago(event.at_ms)}</span>
      </span>
    </div>
  );
}

/** The row's state dot, on the same three-state vocabulary as a turn's: in flight,
 *  finished, failed. A stale event — one whose process died mid-load — is drawn as failed,
 *  because from the box's point of view that is what happened to it. */
function eventDot(event: BoxEvent): string {
  if (event.status === "failed" || event.status === "stale") return "err";
  return event.ended_ms === null ? "run" : "done";
}

// An ACE-Step model: its renders share the image core's event kind (`image_gen/catalog.py`).
function isMusicModel(subject: string): boolean {
  return subject.startsWith("ace-step");
}

/** One event as a sentence. Present tense while it is happening — "loading gpt-oss-120b…"
 *  is the line the owner needs during the spike, and it has to read as NOW.
 *
 *  The fraction is deliberately NOT in here. It used to be appended to this string, which
 *  this row truncates with an ellipsis (`.vr-name .n`) — so on a phone "loading
 *  gpt-oss-120b… 12%" clipped to "loading gpt-oss-120b…" and the one number worth reading
 *  was the one that got cut. It is its own element beside the elapsed count now, which
 *  cannot be clipped by a long model name. */
function eventLabel(event: BoxEvent): string {
  const running = event.ended_ms === null && event.status === "running";
  const failed = event.status === "failed";
  // Never a guess at how it ended. A stale row is one whose process died under it, so we
  // know only that we stopped watching — said the same way for every kind, because a
  // render aged out as stale reading "rendered an image" would claim a success that may
  // never have happened.
  if (event.status === "stale") {
    return `${event.subject} — ${event.kind === "image_render" ? "render" : "load"} stopped reporting`;
  }
  if (event.kind === "model_load") {
    if (failed) return `${event.subject} failed to load`;
    if (!running) return `loaded ${event.subject}`;
    return `loading ${event.subject}…`;
  }
  if (event.kind === "prefill") {
    // A turn eating a long prompt. Named by the work, not the model: the weights are
    // already on the box by now, so the model's name explains nothing about the wait. WHAT
    // it is eating comes off the row (`llm.router._reading`) — "your prompt" only on the
    // first round, "what web_fetch returned" once a tool loop is running, which is the whole
    // difference between a wait that looks unexplained and one that reads as obvious. An
    // older row carries no phrase and keeps the words it had.
    const what = event.detail === "" ? "the prompt" : event.detail;
    return running ? `reading ${what}…` : `read ${what}`;
  }
  if (event.kind === "model_unload") {
    return failed ? `could not unload ${event.subject}` : `unloaded ${event.subject}`;
  }
  if (event.kind === "ledger_shadow_refusal") {
    // The reservation ledger disagreeing with the gate that actually decided. Named as a
    // QUESTION rather than a fault, because that is what it is: either the box really was too
    // full and the live gate let a load through, or the declaration over-predicts and the
    // ledger would have refused something safe. Which one it is decides whether the ledger is
    // allowed to start deciding (backend: docs/plans/LOCAL_MODEL_LEDGER_PLAN.md L2b).
    return `the memory ledger would have refused ${event.subject}`;
  }
  if (event.kind === "ledger_refusal") {
    // The shadow kind's authoritative twin — no longer a question. Once the ledger decides,
    // a refusal is an action taken, and it must not read softer than what it did.
    return `the memory ledger refused ${event.subject}`;
  }
  if (event.kind === "kv_prefix_saved") {
    // The jerv prompt cache written to disk after a prime — rare, and worth a row because
    // it is the artifact every fast restore below draws on.
    return `saved ${event.subject}'s prompt cache to disk`;
  }
  if (event.kind === "kv_prefix_restored") {
    // The ~2 s that replaced a ~60 s prefill. The detail carries the token count and
    // elapsed ms; the label says why the owner's turn was NOT slow.
    return `restored ${event.subject}'s prompt cache from disk`;
  }
  if (event.kind === "job_refused_no_room") {
    // A background job the box gave up on because the model it needs cannot fit. The subject
    // is the job kind, not a model: this row is the only trace the owner has of the job.
    return `gave up on the ${event.subject.replace(/_/g, " ")} job — its model cannot fit`;
  }
  if (event.kind === "image_render") {
    // Music renders through the same core and the same event kind, so the model names the
    // work: an ACE-Step row is a track, not a picture (owner, 2026-12-14).
    if (isMusicModel(event.subject)) {
      if (failed) return `track failed (${event.subject})`;
      return `${running ? "composing" : "composed"} a track (${event.subject})${running ? "…" : ""}`;
    }
    if (failed) return `image render failed (${event.subject})`;
    return `render${running ? "ing" : "ed"} an image (${event.subject})${running ? "…" : ""}`;
  }
  // An event kind this build has never heard of still renders — the kinds are free text
  // server-side on purpose, so a new one must not need a frontend release to be visible.
  return `${event.kind.replace(/_/g, " ")} ${event.subject}`.trim();
}

/** How long ago it started, at the coarseness the eye needs to line a row up with the
 *  plot above it. */
function ago(atMs: number, now: number = Date.now()): string {
  const s = Math.max(0, Math.round((now - atMs) / 1000));
  if (s < 60) return `${s}s ago`;
  return `${Math.floor(s / 60)}m ago`;
}

// ---- level 1: the roster --------------------------------------------------

function Roster({
  roster,
  range,
  onSelect,
}: {
  roster: LiveTurns | null;
  range: string;
  onSelect: (id: string) => void;
}) {
  // No empty state, and nothing while loading. This list used to answer "what is the GPU
  // doing" and said "No agent turns" under running model calls; the calls above answer
  // that now, and this is only the run log's detail behind a turn (its steps, children and
  // raw output), so an empty one has nothing to say.
  if (roster === null || roster.turns.length === 0) return null;
  // Two lists, because "running" and "ran" are different claims. Merging them behind one
  // heading would put a turn that finished eleven minutes ago next to one still
  // streaming, with only a dot color between them.
  // Loose null, deliberately: a payload that omits the field entirely must read as
  // "still running", not as a finished turn with no end time. Strict `=== null` let an
  // absent field fall through to the settled group and badged every live turn as done.
  const running = roster.turns.filter((t) => t.ended_at == null);
  const settled = roster.turns.filter((t) => t.ended_at != null);

  return (
    <>
      {running.length > 0 && (
        <RosterGroup
          heading="Agent runs, running"
          turns={running}
          all={roster.turns}
          onSelect={onSelect}
        />
      )}
      {settled.length > 0 && (
        <RosterGroup
          heading={`Agent runs, last ${range}`}
          turns={settled}
          all={roster.turns}
          onSelect={onSelect}
        />
      )}
    </>
  );
}

/** One heading plus its parent rows, each with its children nested underneath. Children
 *  are drawn under their parent wherever that parent is, so a settled parent carries its
 *  settled fan rather than scattering it across both groups. */
function RosterGroup({
  heading,
  turns,
  all,
  onSelect,
}: {
  heading: string;
  turns: LiveTurn[];
  all: LiveTurn[];
  onSelect: (id: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const ids = new Set(turns.map((t) => t.id));
  // A child whose parent is in this group is drawn nested under it. One whose parent
  // fell outside the window is promoted to a top-level row instead of vanishing.
  const parents = turns.filter((t) => t.parent_run_id === null || !ids.has(t.parent_run_id));
  const fans = parents.map((parent) => ({
    parent,
    kids: all.filter((t) => t.parent_run_id === parent.id && ids.has(t.id)),
  }));
  const shown = open ? fans : capFans(fans);
  const hidden = turns.length - shown.reduce((n, f) => n + 1 + f.kids.length, 0);

  return (
    <>
      <div className="vitals-sec-head">
        {heading} <span className="count">{turns.length}</span>
      </div>
      <section className="card vitals-roster">
        {shown.map(({ parent, kids }) => (
          <div key={parent.id}>
            <TurnRow turn={parent} childCount={kids.length} onSelect={onSelect} />
            {kids.map((kid) => (
              <TurnRow key={kid.id} turn={kid} childCount={0} isChild onSelect={onSelect} />
            ))}
          </div>
        ))}
        {(hidden > 0 || open) && (
          <MoreRow
            total={turns.length}
            hidden={hidden}
            open={open}
            onToggle={() => setOpen((v) => !v)}
          />
        )}
      </section>
    </>
  );
}

/** The cap, applied to a roster rather than a flat list.
 *
 *  A parent is never split from the fan it spawned — half a research fan reads as a fan
 *  that lost children, not as a list that was trimmed — so the cap counts ROWS and stops
 *  at the fan that would cross it. One fan always survives, however wide: a group whose
 *  first parent brought nine sub-agents shows all ten rather than showing nothing. */
function capFans<T extends { kids: unknown[] }>(fans: T[]): T[] {
  const out: T[] = [];
  let rows = 0;
  for (const fan of fans) {
    if (out.length > 0 && rows + 1 + fan.kids.length > ROW_CAP) break;
    out.push(fan);
    rows += 1 + fan.kids.length;
  }
  return out;
}

/** The footer row a capped list carries.
 *
 *  A row in the same column of rows rather than a link under the card: the list's own
 *  bottom edge is the affordance, and it keeps the ≥44px target the design system asks
 *  for without adding a control that floats outside the thing it acts on. */
function MoreRow({
  total,
  hidden,
  open,
  onToggle,
}: {
  total: number;
  hidden: number;
  open: boolean;
  onToggle: () => void;
}) {
  return (
    <button type="button" className="vitals-more" aria-expanded={open} onClick={onToggle}>
      <span>{open ? "Show fewer" : `Show all ${total}`}</span>
      <span className="hint">{open ? `first ${ROW_CAP}` : `${hidden} more`}</span>
    </button>
  );
}

function TurnRow({
  turn,
  childCount,
  isChild = false,
  onSelect,
}: {
  turn: LiveTurn;
  childCount: number;
  isChild?: boolean;
  onSelect: (id: string) => void;
}) {
  return (
    <button
      type="button"
      className={`vitals-row${isChild ? " child" : ""}`}
      onClick={() => onSelect(turn.id)}
    >
      <span className="vr-name">
        <i className={`vitals-dot ${dotClass(turn)}`} />
        <span className="n">{turn.name}</span>
        <span className="kind">{KIND_LABEL[turn.kind] ?? turn.kind}</span>
      </span>
      <span className="vr-meta">
        {turn.progress_note ?? `${turn.step_count} steps`}
        {childCount > 0 && (
          <span className="sep">
            · {childCount} {childCount === 1 ? "child" : "children"}
          </span>
        )}
      </span>
      <span className="vr-right">
        <Elapsed sinceMs={turn.elapsed_ms} ticking={turn.ended_at == null} />
        <span className="vr-tok">{formatTokens(turn.cost_tokens)}</span>
      </span>
    </button>
  );
}

// ---- level 2: one turn ----------------------------------------------------

function TurnDetail({
  turn,
  kids,
  onSelect,
  onClose,
}: {
  turn: LiveTurn;
  kids: LiveTurn[];
  onSelect: (id: string) => void;
  onClose: () => void;
}) {
  const call = turn.call;
  return (
    <div className="subscreen vitals-level2">
      <header className="top-bar">
        <button type="button" className="back-btn" onClick={onClose} aria-label="Back">
          <ChevronLeftIcon size={22} />
          <span className="screen-title">{turn.name}</span>
        </button>
      </header>
      <main className="screen-body vitals-detail">
        <section className="card vitals-hero">
          <div className="vh-top">
            <i className={`vitals-dot ${dotClass(turn)}`} />
            <span className="vh-status">{turn.status === "error" ? "failed" : turn.status}</span>
            <span className="kind">{KIND_LABEL[turn.kind] ?? turn.kind}</span>
          </div>
          <div className="vh-grid">
            <div>
              <div className="k">{turn.ended_at == null ? "elapsed" : "took"}</div>
              <div className="v">
                <Elapsed sinceMs={turn.elapsed_ms} ticking={turn.ended_at == null} />
              </div>
            </div>
            <div>
              <div className="k">steps</div>
              <div className="v">{turn.step_count}</div>
            </div>
            <div>
              <div className="k">cost</div>
              <div className="v">{formatTokens(turn.cost_tokens)}</div>
            </div>
          </div>
          {turn.progress_note !== null && <p className="vh-note">{turn.progress_note}</p>}
        </section>

        {kids.length > 0 && (
          <>
            <div className="vitals-sec-head">
              Children <span className="count">{kids.length}</span>
            </div>
            <section className="card">
              {kids.map((kid) => (
                <button
                  key={kid.id}
                  type="button"
                  className="vitals-child-row"
                  onClick={() => onSelect(kid.id)}
                >
                  <i className={`vitals-dot ${kid.status === "error" ? "err" : "run"}`} />
                  <span className="cn">{kid.name}</span>
                  <ChevronRightIcon size={16} />
                </button>
              ))}
            </section>
          </>
        )}

        <div className="vitals-sec-head">The call</div>
        <section className="card vitals-kv">
          {call?.model != null && (
            <Field k="model" v={`${call.model}${call.provider ? ` · ${call.provider}` : ""}`} />
          )}
          {call?.reasoning_effort != null && <Field k="reasoning" v={call.reasoning_effort} />}
          {call?.context_window != null && (
            <Field k="context" v={`${call.context_window.toLocaleString("en-US")} tokens`} />
          )}
          {call?.vision != null && <Field k="vision" v={call.vision ? "yes" : "text only"} />}
          {call?.persona != null && (
            <Field
              k="agent"
              v={`${call.persona}${turn.prompt_version ? ` · ${turn.prompt_version}` : ""}`}
            />
          )}
          {call !== null && (
            <Field
              k="tools"
              v={
                call.tools === null || call.tools === undefined
                  ? "every in-scope tool"
                  : call.tools.length === 0
                    ? "none"
                    : call.tools.join(", ")
              }
            />
          )}
          {call === null && (
            <p className="vitals-quiet">
              This run was started before its call was recorded, so there is nothing to show here.
            </p>
          )}
        </section>

        <div className="vitals-sec-head">The run</div>
        <section className="card vitals-kv">
          <Field k="run id" v={turn.id} mono />
          {turn.parent_run_id !== null && <Field k="parent" v={turn.parent_run_id} mono />}
          <Field k="started" v={new Date(turn.started_at).toLocaleTimeString()} />
          <Field k="trigger" v={turn.trigger_pipeline ?? "you, from this session"} />
          {turn.session_id !== null && <Field k="session" v={turn.session_id} mono />}
          <Field k="domain" v={`${turn.domain_code ?? "general"} · ran as ${turn.ran_as}`} />
        </section>

        {call?.user_message != null && (
          <>
            <div className="vitals-sec-head">Triggering message</div>
            <section className="card">
              <p className="vitals-quote">
                {call.user_message}
                {call.user_message_truncated === true && <span className="vitals-quiet"> …</span>}
              </p>
            </section>
          </>
        )}

        {/* Trail then raw output, last so the output can run as long as it likes. */}
        <TurnTrailAndOutput runId={turn.id} running={turn.status === "running"} />
      </main>
    </div>
  );
}

/** A turn's step trail and its raw output. Polled while the turn runs so a streaming
 *  answer grows on screen; fetched once for a settled one. Separate from the roster
 *  fetch because it is per-turn and only wanted while level 2 is open. */
function TurnTrailAndOutput({ runId, running }: { runId: string; running: boolean }) {
  const detail = useTurnDetail(runId, running);
  if (detail === null) return <p className="vitals-quiet">reading the turn…</p>;

  const output = detail.output;
  const empty = output === null || (output.answer === "" && output.reasoning === "");
  return (
    <>
      {detail.steps.length > 0 && (
        <>
          <div className="vitals-sec-head">
            Steps <span className="count">{detail.steps.length}</span>
          </div>
          <section className="card vitals-trail">
            {detail.steps.map((step) => (
              <div
                key={`${step.idx}-${step.name}`}
                className={`vitals-step${step.ok === null ? " now" : ""}${
                  step.ok === false ? " bad" : ""
                }`}
              >
                <span className="i">{step.idx + 1}</span>
                <span className="t">
                  <b>{step.kind}</b> {step.name}
                </span>
                <span className="d">
                  {step.ok === null
                    ? "live"
                    : step.error !== null
                      ? "failed"
                      : formatTokens(step.cost_tokens)}
                </span>
              </div>
            ))}
          </section>
        </>
      )}

      {detail.prompt != null ? (
        <PromptCard prompt={detail.prompt} />
      ) : (
        <>
          <div className="vitals-sec-head">Prompt sent</div>
          <section className="card">
            <p className="vitals-quiet">
              Not recorded for this turn. Prompts are kept in the server's memory for the life of
              the process, so a run from before a restart — or an older one since evicted — has
              none.
            </p>
          </section>
        </>
      )}

      <div className="vitals-sec-head">
        Raw output
        {output?.live === true && <span className="count live">streaming</span>}
      </div>
      <section className="card vitals-raw">
        {empty ? (
          <p className="vitals-raw-empty">
            {running
              ? "not visible yet — this turn has no live handle, so its output appears once it settles"
              : "this turn produced no output"}
          </p>
        ) : (
          <pre>
            {output !== null && output.reasoning !== "" && (
              <>
                <span className="marker">» reasoning</span>
                {`\n${output.reasoning}\n\n`}
              </>
            )}
            {output !== null && output.answer !== "" && (
              <>
                <span className="marker">» answer</span>
                {`\n${output.answer}`}
              </>
            )}
          </pre>
        )}
        {output !== null && !output.live && !empty && (
          <p className="vitals-note">
            Read from the stored transcript — this turn has no live handle (a sub-agent, or one that
            has already settled).
          </p>
        )}
      </section>
    </>
  );
}

/** The assembled prompt the model actually received. Collapsed by default: it is the
 *  largest thing on the screen and is wanted only when a turn is behaving oddly. */
function PromptCard({ prompt }: { prompt: CapturedPrompt }) {
  const [open, setOpen] = useState(false);
  const total = prompt.system_chars + prompt.message_chars;

  return (
    <>
      <div className="vitals-sec-head">
        Prompt sent <span className="count">round {prompt.round_index}</span>
      </div>
      <section className="card vitals-prompt">
        <button
          type="button"
          className="vitals-prompt-toggle"
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
        >
          <span>
            {open ? "Hide" : "Show"} the {formatChars(total)} actually sent
          </span>
          <span className="vitals-prompt-meta">
            {prompt.messages.length} messages · {prompt.tools.length} tools
          </span>
        </button>
        {open && (
          <>
            {prompt.truncated && (
              <p className="vitals-note">
                Clipped for display — the turn sent {formatChars(total)}, of which the head is
                shown.
              </p>
            )}
            <p className="vitals-note">
              Verbatim, as the model received it. Held in memory only, so it does not survive a
              restart.
            </p>
            <pre>
              <span className="marker">» system</span>
              {`\n${prompt.system}\n\n`}
              {prompt.messages.map((m, i) => (
                // biome-ignore lint/suspicious/noArrayIndexKey: a prompt's messages are an ordered transcript, not a keyed set.
                <span key={`m-${i}`}>
                  <span className="marker">{`» ${m.role}`}</span>
                  {`\n${m.content}\n\n`}
                </span>
              ))}
            </pre>
          </>
        )}
      </section>
    </>
  );
}

export function formatChars(n: number): string {
  if (n < 1000) return `${n} chars`;
  return `${Math.round(n / 1000).toLocaleString("en-US")}k chars`;
}

/** The per-turn detail, refetched while the turn is still running. */
function useTurnDetail(runId: string, running: boolean): TurnDetailPayload | null {
  const foreground = useForeground();
  const [detail, setDetail] = useState<TurnDetailPayload | null>(null);

  useEffect(() => {
    setDetail(null); // a different turn: never show the previous one's output
    if (!foreground) return;
    let cancelled = false;
    const load = async (): Promise<void> => {
      try {
        const next = await api.opsTurnDetail(runId);
        if (!cancelled) setDetail(next);
      } catch {
        // A failed poll leaves what is on screen; the next tick retries.
      }
    };
    // A settled turn's output cannot change, so it is fetched once — but the cleanup
    // still has to run. Returning early left `cancelled` unset, so tapping a child row
    // (which changes runId WITHOUT unmounting) could let the previous turn's in-flight
    // response resolve last and render under the new turn's header.
    //
    // Chained from completion rather than on an interval, for the same reason as the
    // roster: this is the heavier of the two reads (steps plus output), so at 1 Hz an
    // interval is the one most likely to stack.
    let timer: ReturnType<typeof setTimeout> | null = null;
    const loop = async (): Promise<void> => {
      await load();
      if (!cancelled && running) timer = setTimeout(() => void loop(), TICK_MS);
    };
    void loop();
    return () => {
      cancelled = true;
      if (timer !== null) clearTimeout(timer);
    };
  }, [runId, running, foreground]);

  return detail;
}

function Field({ k, v, mono = false }: { k: string; v: string; mono?: boolean }) {
  return (
    <div className="vitals-field">
      <span className="k">{k}</span>
      <span className={`v${mono ? " mono" : ""}`}>{v}</span>
    </div>
  );
}

// ---- data + helpers -------------------------------------------------------

/** Pull the box's recorded GPU history into the shared ring: on arrival, so the graph has
 *  a past on a device that has only just loaded the app, and on a slow timer after that,
 *  so the seconds a dropped stream cost are filled from the record that still has them. */
function useSeededHistory(): void {
  const foreground = useForeground();

  useEffect(() => {
    if (!foreground) return;
    let cancelled = false;
    const seed = async (seconds: number): Promise<void> => {
      try {
        const samples = await api.opsVitalsHistory(seconds);
        if (!cancelled) seedVitalsHistory(samples);
      } catch {
        // No history is survivable — the graph fills from the live stream as before.
      }
    };
    // The whole ring on arrival, and again on coming back to the app, where the hole may
    // be as wide as the time away. The timer asks only for the recent past: it is there to
    // patch the seconds a reconnect dropped, and the box's record is the one place those
    // seconds still exist.
    void seed(HISTORY_SECONDS);
    const timer = setInterval(() => void seed(RESEED_SECONDS), RESEED_MS);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [foreground]);
}

/** The roster for the selected window, refetched while the surface is open and the app
 *  is in the foreground. Changing the range refetches at once rather than waiting out a
 *  poll, so the list and the graph never disagree about which window is on screen. */
function useLiveTurns(seconds: number): LiveTurns | null {
  const foreground = useForeground();
  const [roster, setRoster] = useState<LiveTurns | null>(null);

  useEffect(() => {
    if (!foreground) return;
    let cancelled = false;
    const load = async (): Promise<void> => {
      try {
        const next = await api.opsTurns(seconds);
        if (!cancelled) setRoster(next);
      } catch {
        // A failed poll leaves the last roster on screen; the next tick retries.
      }
    };
    // Self-scheduling, NOT setInterval. At 1 Hz a roster read that takes longer than the
    // period would have intervals stacking requests on a slow box — the moment the box is
    // busiest is exactly when this screen is being watched. Chaining from completion keeps
    // at most one in flight and degrades to "as fast as the box can answer".
    let timer: ReturnType<typeof setTimeout> | null = null;
    const loop = async (): Promise<void> => {
      await load();
      if (!cancelled) timer = setTimeout(() => void loop(), TICK_MS);
    };
    void loop();
    return () => {
      cancelled = true;
      if (timer !== null) clearTimeout(timer);
    };
  }, [foreground, seconds]);

  return roster;
}

/** A window read polled while the screen is open and in front of the owner, every
 *  `everyMs` (the live ranges at the page's 1 Hz, the wide ones slower). A `seconds` of 0
 *  means "not wanted now" (a tab not showing, a range that reads elsewhere) and polls
 *  nothing. A failed poll leaves what is on screen; the next one retries.
 *
 *  The read is held in a ref, so a caller may pass a fresh closure each render without
 *  restarting the poll; changing the window does restart it, at once, so a list and the
 *  graph never disagree about which window is on screen. */
function useWindowPoll<T>(
  seconds: number,
  read: (seconds: number) => Promise<T>,
  initial: T,
  everyMs: number,
): T {
  const foreground = useForeground();
  // Held with the window it was read for, so a switch never shows the last range's answer
  // under the new range's label while the new read is in flight.
  const [held, setHeld] = useState<{ seconds: number; value: T } | null>(null);
  const reader = useRef(read);
  reader.current = read;

  useEffect(() => {
    if (!foreground || seconds <= 0) return;
    let cancelled = false;
    const load = async (): Promise<void> => {
      try {
        const next = await reader.current(seconds);
        if (!cancelled) setHeld({ seconds, value: next });
      } catch {
        // A failed poll leaves what is on screen; the next tick retries.
      }
    };
    // Chained from completion, NOT setInterval: a read slower than the period would stack
    // requests on exactly the busy box this screen exists to watch.
    let timer: ReturnType<typeof setTimeout> | null = null;
    const loop = async (): Promise<void> => {
      await load();
      if (!cancelled) timer = setTimeout(() => void loop(), everyMs);
    };
    void loop();
    return () => {
      cancelled = true;
      if (timer !== null) clearTimeout(timer);
    };
  }, [foreground, seconds, everyMs]);

  return held !== null && held.seconds === seconds ? held.value : initial;
}

/** The shared history, re-read once a second so the plot advances while open. */
function useTickingHistory(seconds: number): VitalsSample[] {
  const [samples, setSamples] = useState<VitalsSample[]>(() =>
    seconds > 0 ? vitalsHistory(seconds) : [],
  );

  useEffect(() => {
    if (seconds <= 0) return;
    const read = (): void => setSamples(vitalsHistory(seconds));
    read(); // re-window at once when the range changes, not a second later
    const timer = setInterval(read, 1000);
    return () => clearInterval(timer);
  }, [seconds]);

  return samples;
}

/** Elapsed, ticking locally so a RUNNING turn's age advances between roster polls.
 *
 *  A settled turn is shown as a fixed duration: its elapsed time stopped when it did, and
 *  advancing it would have a finished turn appear to still be aging — the wider windows
 *  are full of those, so the distinction has to hold. */
function Elapsed({ sinceMs, ticking = true }: { sinceMs: number; ticking?: boolean }) {
  const mountedAt = useRef(Date.now());
  const base = useRef(sinceMs);
  base.current = sinceMs;
  mountedAt.current = Date.now();
  const [, force] = useState(0);

  useEffect(() => {
    if (!ticking) return;
    const timer = setInterval(() => force((n) => n + 1), 1000);
    return () => clearInterval(timer);
  }, [ticking]);

  const total = ticking ? base.current + (Date.now() - mountedAt.current) : base.current;
  return <span className="vr-elapsed">{formatElapsed(total)}</span>;
}

/** The row's state dot. A settled turn is neither "running" nor "failed" — without a
 *  third class every finished turn in a 15-minute window rendered as still running. */
function dotClass(turn: LiveTurn): string {
  if (turn.status === "error") return "err";
  return turn.ended_at == null ? "run" : "done";
}

export function formatElapsed(ms: number): string {
  const s = Math.max(0, Math.round(ms / 1000));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${String(s % 60).padStart(2, "0")}s`;
  return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m`;
}

export function formatTokens(n: number): string {
  if (n < 1000) return `${n} tok`;
  return `${(n / 1000).toFixed(n < 10_000 ? 1 : 0)}k tok`;
}
