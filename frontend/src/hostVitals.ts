// The box's live GPU reading, behind the top bar's vitals trace.
//
// ONE stream for the whole app, module-scoped. The TopBar renders on every screen and
// App.tsx keeps HomeScreen mounted behind an open card, so several TopBars are alive
// at once — a per-component hook opened a separate EventSource for each, and they
// then disagreed: whichever instance's stream had failed showed "no gpu" while
// another showed 94%. Worse, browsers cap concurrent connections per origin, so with
// a chat turn streaming and a log tail open, one of those duplicate streams simply
// never reconnected and stayed dead for the rest of the session. Same bus pattern as
// agent/tokenMeter.ts.
//
// Access is probed once with a normal fetch before any stream opens. EventSource
// cannot see a status code — a rejected stream surfaces only as an error, and it
// retries forever — so a family member (whom the owner-only ops router rejects) would
// otherwise sit in a silent reconnect loop for the whole session.
//
// The stream is torn down whenever the app is backgrounded, or when the last reader
// goes away. A phone in a pocket has no business holding a socket open to read a
// gauge nobody is looking at (see visibility.ts).

import { useEffect, useState } from "react";

import { currentTokenRate } from "./agent/tokenMeter";
import { ApiError, type ModelLoad, api } from "./api/client";
import { RESUME_EVENTS, isForeground } from "./visibility";

/** How long to wait before re-probing after a failure that might pass — a server
 *  mid-restart, a dropped network. A rejection is never retried; see `access`. */
const REPROBE_MS = 30_000;

/** How long to wait before reopening a stream that died fatally. Shorter than a
 *  re-probe because the case this exists for is a deploy: the box is a few seconds from
 *  answering again, and the meter should not stay blank for half a minute after it. */
const REOPEN_MS = 5_000;

/** `EventSource.CLOSED`, as a literal. The constant is read off a stream instance that
 *  is a test double as often as a real EventSource, and the global does not exist in
 *  every runtime this module is imported into. */
const SOURCE_CLOSED = 2;

/** How long a stream may go silent before we stop believing it.
 *
 *  The route sends a frame every second whether or not the reading moved, precisely so
 *  silence is diagnostic. A stream can stop delivering while the socket stays OPEN — a
 *  proxy buffering `text/event-stream`, a half-open connection after a network change, a
 *  server that stopped writing — and none of those raise an error event, so the fatal-
 *  close recovery never fires. That is the state the top bar was found in: EventSource
 *  reporting a perfectly healthy connection with no data behind it, while the detail
 *  screen (plain fetches) kept showing numbers. Six missed frames is well clear of
 *  ordinary jitter. */
const SILENCE_MS = 6_000;

/** Why there is or isn't a number.
 *  - `reading` — a live figure from the box.
 *  - `absent`  — the box answered, and it has no amdgpu gauge to report.
 *  - `unknown` — nobody has told us yet: connecting, reconnecting, or backgrounded.
 *
 *  `absent` and `unknown` were both `null` once, which made a dropped stream render
 *  as "no gpu" — claiming the hardware is missing when only the connection is. */
export type GaugeState = "reading" | "absent" | "unknown";

export interface GpuBusy {
  /** Busy percent, or null in both non-reading states. */
  percent: number | null;
  state: GaugeState;
}

const UNKNOWN: GpuBusy = { percent: null, state: "unknown" };

/** Seconds of history kept for the detail surface's one-second ranges (15m and 1h): an
 *  hour, matching the box's own ring that seeds it after a reload. Wider ranges read the
 *  box's host history instead of this ring. */
const HISTORY_SAMPLES = 3600;

/** One second of the box, as the detail graph plots it. Either channel is null
 *  wherever there was no reading — a gap, never a zero, which would read as an idle
 *  GPU or as a turn generating nothing. */
export interface VitalsSample {
  at: number;
  gpu: number | null;
  tps: number | null;
  /** Prefill speed in tokens/sec while the box is reading a prompt, measured on the box and
   *  kept in its one-second ring, so a seeded second carries it too. Optional because an
   *  older box sent it only on the live stream. */
  prefill?: number | null;
  /** Decode speed in tokens/sec of each model writing that second, read off the engine's
   *  slots and kept in the same ring; absent from an older box. */
  decode?: Record<string, number> | null;
  /** The whole box's decode speed that second, every writing slot of every model summed: the
   *  top bar's tokens/sec. Absent from an older box, which leaves the browser's own `tps`. */
  output?: number | null;
}

const history: VitalsSample[] = [];

/** How far the box's clock is from this browser's, in ms, so a sample stamped ON THE BOX
 *  can be placed on the browser's timeline.
 *
 *  Samples are bucketed by the second they were READ, not the instant they arrived —
 *  that is what stopped the trace showing dropouts, because a few tens of milliseconds of
 *  arrival jitter was putting two readings in one second's slot and none in the next.
 *  Placing them needs the two clocks reconciled: a box running a second ahead would
 *  otherwise push every sample past "now" and the newest slot would never fill. */
let clockOffset = 0;

/** The lowest `arrival − stamp` seen in the current window, and how many frames into it we
 *  are. The MINIMUM is the estimate worth keeping: it is the offset plus the fastest trip
 *  the network managed, so it moves when the clocks move and not when the wifi hiccups. */
let offsetFloor = Number.POSITIVE_INFINITY;
let offsetFrames = 0;
let offsetKnown = false;

/** Frames per re-estimate of the offset — two minutes of stream. */
const OFFSET_WINDOW_FRAMES = 120;

/** How far the estimate must move before it is applied. Re-basing on every wobble would
 *  shift the whole grid by a few milliseconds every couple of minutes, which is its own
 *  way of dropping a sample across a slot boundary — the exact artifact this all exists to
 *  remove. A clock STEP (an ntp correction, a phone resuming on a new network) is far
 *  larger than that and does deserve to move the grid, once. */
const OFFSET_STEP_MS = 250;

/** How far this device's clock runs ahead of the box's, in ms (0 until a frame has said).
 *  The vitals screen places the box's own stamps (call times, the attribution grid) next to
 *  this ring's samples, which are on the device's clock. */
export function vitalsClockOffset(): number {
  return clockOffset;
}

/** Note what a frame says about the two clocks. */
function trackClockOffset(stampedAt: number, arrivedAt: number): void {
  offsetFloor = Math.min(offsetFloor, arrivedAt - stampedAt);
  offsetFrames += 1;
  if (offsetFrames < OFFSET_WINDOW_FRAMES && offsetKnown) return;
  if (!offsetKnown || Math.abs(offsetFloor - clockOffset) > OFFSET_STEP_MS) {
    clockOffset = offsetFloor;
    offsetKnown = true;
  }
  offsetFloor = Number.POSITIVE_INFINITY;
  offsetFrames = 0;
}

/** One `{at_ms, gpu}` the box recorded, as the stream sends them. */
interface BoxSample {
  at_ms: number;
  gpu: number | null;
  /** The box-wide prefill speed that second, kept beside the reading by the box; absent
   *  from a box that does not keep it. */
  prefill?: number | null;
  /** Each writing model's decode speed that second; absent from a box that does not keep it. */
  decode?: Record<string, number> | null;
  /** The box-wide decode speed that second; absent from a box that does not keep it. */
  output?: number | null;
}

/** The samples in a frame, or an empty list for anything that isn't one. A box that
 *  predates the stamped frame sends none, and the caller falls back to the arrival
 *  instant — a slightly jittery trace beats no trace. */
function frameSamples(raw: unknown): BoxSample[] {
  if (!Array.isArray(raw)) return [];
  return raw.flatMap((entry) => {
    const at = (entry as { at_ms?: unknown })?.at_ms;
    if (typeof at !== "number" || !Number.isFinite(at)) return [];
    const gpu = (entry as { gpu?: unknown })?.gpu;
    const sample: BoxSample = {
      at_ms: at,
      gpu: typeof gpu === "number" && Number.isFinite(gpu) ? gpu : null,
    };
    if (entry !== null && typeof entry === "object" && "prefill" in entry) {
      sample.prefill = rate((entry as { prefill?: unknown }).prefill);
    }
    if (entry !== null && typeof entry === "object" && "decode" in entry) {
      sample.decode = speeds((entry as { decode?: unknown }).decode);
    }
    if (entry !== null && typeof entry === "object" && "output" in entry) {
      sample.output = rate((entry as { output?: unknown }).output);
    }
    return [sample];
  });
}

type Listener = (busy: GpuBusy) => void;
type LoadListener = (load: ModelLoad | null) => void;
type Access = "unknown" | "allowed" | "denied";

const listeners = new Set<Listener>();
/** Readers of the in-flight model load. A SECOND set on the SAME stream, not a second
 *  stream: the chat status line wants only the load, the top bar wants only the gauge, and
 *  giving either its own connection would re-create exactly the duplication this module was
 *  written to end. Both sets feed the stream's lifecycle — the first reader of EITHER kind
 *  starts it, and it stops only when both are empty. */
const loadListeners = new Set<LoadListener>();
let source: EventSource | null = null;
let access: Access = "unknown";
let published: GpuBusy = UNKNOWN;
let publishedLoad: ModelLoad | null = null;
let reprobe: ReturnType<typeof setTimeout> | null = null;
/** A probe is awaiting the server. Guards against a SECOND attempt starting while the
 *  first is still in flight — which is what happens when two readers mount together (the
 *  TopBar and the vitals card), since each one now asks for a health check. Without this
 *  they raced into two probes and, from there, two streams: the exact duplication the whole
 *  module-scoped-singleton design exists to prevent. */
let probing = false;
let silence: ReturnType<typeof setTimeout> | null = null;

/** What the stream has actually been doing, for the vitals screen's diagnostic row and
 *  the beacon behind it.
 *
 *  This exists because the top bar showed no reading while the detail screen — reading the
 *  server's ring over plain fetches — showed 97%, and no amount of server-side logging
 *  could distinguish "frames are not being sent", "frames are sent but never arrive", and
 *  "frames arrive but the meter drops them". Those need different fixes, and a connection
 *  the BROWSER declines to open leaves no trace on the box at all. So the browser reports
 *  what it saw. */
const diag = {
  opens: 0,
  frames: 0,
  errors: 0,
  reopensAfterClose: 0,
  reopensAfterSilence: 0,
  lastFrameAt: 0,
  lastErrorAt: 0,
  openFailed: "",
  /** When the current stream was opened. Lets "has delivered nothing yet" be told apart
   *  from "opened a minute ago and has delivered nothing", which is a dead stream. */
  openedAt: 0,
};

/** A snapshot of the stream's own health. `sinceLastFrameMs` is the number that matters:
 *  the route sends one a second, so anything above a few thousand means the meter is blind
 *  however healthy the socket claims to be. */
export function vitalsDiagnostics(): Record<string, unknown> {
  return {
    ...diag,
    access,
    listeners: listeners.size + loadListeners.size,
    hasSource: source !== null,
    // 0 CONNECTING, 1 OPEN, 2 CLOSED, -1 when there is no stream to ask.
    readyState: source?.readyState ?? -1,
    sinceLastFrameMs: diag.lastFrameAt === 0 ? -1 : Date.now() - diag.lastFrameAt,
    // Browser clock minus box clock, as estimated from the frames. A large figure here is
    // not a fault — it says the two clocks disagree, and that samples are being placed
    // with that disagreement taken out.
    clockOffsetMs: offsetKnown ? Math.round(clockOffset) : null,
    samples: history.length,
    published: published.state,
    foreground: isForeground(),
  };
}

/** Publish one frame's worth of reading. Both channels go out TOGETHER, always, so they
 *  cannot desync — and in particular so every path that gives up on the gauge (a fatal
 *  close, a silent socket, backgrounding) also drops the load. A status line still saying
 *  "loading gpt-oss-120b…" off a frame from four minutes ago is the failure mode this
 *  coupling exists to make unreachable: the load it names probably finished long ago. */
function publish(busy: GpuBusy, load: ModelLoad | null): void {
  published = busy;
  publishedLoad = load;
  for (const listener of listeners) listener(busy);
  for (const listener of loadListeners) listener(load);
}

/** Append what a frame carried to the shared ring.
 *
 *  Each sample is placed at the second the BOX read it, not the second the frame landed
 *  here. That distinction is the whole fix for the dropouts on the detail graph: the plot
 *  gives each whole second one slot, the box now emits exactly one sample per whole
 *  second, and arrival jitter used to be enough to drop two of them into one slot and
 *  leave the next empty — drawn as a gap in a history nothing had failed to record.
 *
 *  A frame carrying no samples is a box that doesn't stamp them; the arrival instant is
 *  then all there is, which is what this did for every frame before. */
function remember(
  busy: GpuBusy,
  raw: unknown,
  arrivedAt: number,
  prefill: number | null = null,
): void {
  const samples = frameSamples(raw);
  if (samples.length === 0) {
    append({ at: arrivedAt, gpu: busy.percent, tps: currentTokenRate(), prefill });
    return;
  }
  const newest = samples[samples.length - 1];
  if (newest !== undefined) trackClockOffset(newest.at_ms, arrivedAt);
  for (const sample of samples) {
    // The token rate rides the same sample as the GPU reading, on the stream's own 1 Hz
    // tick, so the detail graph plots both channels against ONE time axis rather than two
    // timers drifting against each other. It is a rolling browser-side measure with no
    // history to look up, so a sample the box is only now catching us up on carries the
    // rate as it is — true within a second or two, and closer than a hole would be.
    // The prefill speed is the box's own for that second when it keeps one, so a sample it
    // is catching us up on carries what was read then; an older box only has the frame's.
    append({
      at: sample.at_ms + clockOffset,
      gpu: sample.gpu,
      tps: currentTokenRate(),
      prefill: sample.prefill !== undefined ? sample.prefill : prefill,
      decode: sample.decode ?? null,
      ...(sample.output !== undefined ? { output: sample.output } : {}),
    });
  }
}

/** Add one sample, folding it into the head when it repeats a second already held — a
 *  reconnecting stream re-offers its newest sample, and a box that stamps nothing can land
 *  two frames inside one second. A second entry for one second buys nothing (the plot has
 *  one slot for it) and evicts a real second from the far end of the ring.
 *
 *  The higher reading wins the fold, as it does in the plot's own bucketing: this is a load
 *  gauge, and under-reporting a spike is the worse lie. */
function append(sample: VitalsSample): void {
  const head = history[history.length - 1];
  if (head !== undefined && Math.floor(head.at / 1000) === Math.floor(sample.at / 1000)) {
    if ((sample.gpu ?? -1) > (head.gpu ?? -1)) history[history.length - 1] = sample;
    return;
  }
  history.push(sample);
  if (history.length > HISTORY_SAMPLES) history.splice(0, history.length - HISTORY_SAMPLES);
}

/** Seed the ring with history recorded server-side, so the detail graph opens with a
 *  past instead of filling from empty after a reload.
 *
 *  Only samples OLDER than what this session already holds are taken: the live stream
 *  is the authority for anything it has seen, and its samples carry the token rate,
 *  which the server never sees (that is measured in the browser off the chat stream). */
export function seedVitalsHistory(
  seeds: {
    at_ms: number;
    gpu: number | null;
    prefill?: number | null;
    decode?: Record<string, number> | null;
    output?: number | null;
  }[],
): void {
  const now = Date.now();
  // Seeds are stamped by the SERVER's clock and bucketed against the browser's, so they
  // go through the same offset the live frames do — otherwise the two halves of one trace
  // sit on two grids, and the seam between them is a gap. A box running ahead would place
  // a several-seconds-old peak in the newest column and draw it as the current reading,
  // which the `<= now` filter is here to refuse.
  const usable = seeds
    .map((s) => ({
      at: s.at_ms + clockOffset,
      gpu: s.gpu,
      prefill: s.prefill ?? null,
      decode: s.decode ?? null,
      ...(s.output !== undefined ? { output: s.output } : {}),
    }))
    .filter((s) => s.at <= now);
  if (usable.length === 0) return;

  // Merge by second rather than only prepending what predates the ring. Backgrounding
  // closes the stream but keeps the samples already held, so the gap the server DID
  // record sits in the MIDDLE of this session's history — the exact case the ring was
  // added for, and one an "older than the earliest" rule filters out entirely.
  const held = new Map(history.map((sample) => [Math.floor(sample.at / 1000), sample]));
  for (const seed of usable) {
    const second = Math.floor(seed.at / 1000);
    // A sample this session saw wins: it carries the token rate, which the server
    // never sees, and its timestamp is on the clock the plot buckets against.
    if (!held.has(second)) {
      held.set(second, {
        at: seed.at,
        gpu: seed.gpu,
        tps: null,
        prefill: seed.prefill,
        decode: seed.decode,
        ...(seed.output !== undefined ? { output: seed.output } : {}),
      });
    }
  }
  const merged = [...held.values()].sort((a, b) => a.at - b.at);
  history.length = 0;
  history.push(...merged.slice(-HISTORY_SAMPLES));
}

/** The samples inside the trailing `seconds`, oldest first. */
export function vitalsHistory(seconds: number): VitalsSample[] {
  const cutoff = Date.now() - seconds * 1000;
  return history.filter((sample) => sample.at >= cutoff);
}

/** The trailing `seconds` the ring KNOWS ABOUT, anchored at the newest sample rather
 *  than the wall clock. The top bar's strip draws from this: a wall-clock window drains
 *  to blanks the moment frames stop arriving — a resume, an unreachable server — and a
 *  run of blanks reads as "the box went idle" when it means "we stopped being told".
 *  Anchored here, the strip freezes instead, and the readout ("—") and sync word are
 *  what carry the staleness. */
export function latestVitals(seconds: number): VitalsSample[] {
  const newest = history[history.length - 1];
  if (newest === undefined) return [];
  const start = (Math.floor(newest.at / 1000) - seconds + 1) * 1000;
  return history.filter((sample) => sample.at >= start);
}

/** One slot per SECOND across a window ending at `now`, oldest first — how both the
 *  detail plot and the top bar's strip bucket the ring.
 *
 *  This replaced a 60-column bucketer, which had two problems visible on screen. It threw
 *  away resolution the ring already held (900 samples squeezed into 60 columns), and its
 *  bucket edges were derived from `Date.now()` on every tick, so the whole partition slid
 *  a fraction of a bucket each second and samples visibly hopped between columns — the
 *  line reshaped itself once a second while the data behind it had not changed.
 *
 *  The grid here is anchored to ABSOLUTE whole seconds, so a sample's slot is a property
 *  of the sample, not of when the plot was drawn. The window still scrolls, but it
 *  scrolls exactly one slot per second instead of re-partitioning.
 *
 *  A slot with no reading stays null — a gap, never a zero, which would read as an idle
 *  GPU or as a turn generating nothing. */
export function perSecond(
  samples: VitalsSample[],
  seconds: number,
  channel: (s: VitalsSample) => number | null = (s) => s.gpu,
  now: number = Date.now(),
): (number | null)[] {
  const slots = new Array<number | null>(seconds).fill(null);
  const end = Math.floor(now / 1000);
  const start = end - seconds + 1;
  for (const sample of samples) {
    const second = Math.floor(sample.at / 1000);
    if (second < start || second > end) continue;
    const value = channel(sample);
    if (value === null) continue;
    const slot = second - start;
    const held = slots[slot];
    // More than one sample inside a second (a reconnect overlapping the live stream):
    // keep the higher. This is a load gauge — under-reporting a spike is the worse lie.
    slots[slot] = held === null || held === undefined ? value : Math.max(held, value);
  }
  return slots;
}

/** A frame's reading as one of the three states. A missing or non-finite field is
 *  `absent` — the route sends an explicit null when the box exposes no gauge, and
 *  letting `undefined` through a bare null-check once rendered a literal NaN. */
function fromFrame(value: unknown): GpuBusy {
  return typeof value === "number" && Number.isFinite(value)
    ? { percent: value, state: "reading" }
    : { percent: null, state: "absent" };
}

/** A prefill's token counts off the wire: all three or none, since each is read against the
 *  others. */
function counts(
  row: Record<string, unknown>,
): Pick<ModelLoad, "prompt_tokens" | "cached_tokens" | "read_tokens"> {
  const { prompt_tokens, cached_tokens, read_tokens } = row;
  const real = (n: unknown): n is number => typeof n === "number" && Number.isFinite(n) && n >= 0;
  return real(prompt_tokens) && real(cached_tokens) && real(read_tokens)
    ? { prompt_tokens, cached_tokens, read_tokens }
    : {};
}

/** A frame's in-flight load, or null. Validated field by field rather than trusted: an
 *  older box sends no `loading` key at all, and a half-populated one must read as "nothing
 *  loading" rather than put an empty name on the status line. `percent` is optional in a
 *  way the others are not — nothing reports a fraction until its first sample lands, and
 *  a box with no page-cache reading reports none at all, and it still has a model and a
 *  start time worth showing. `kind` is absent on an older box and reads as a load. */
function loadFromFrame(value: unknown): ModelLoad | null {
  if (typeof value !== "object" || value === null) return null;
  const { model, at_ms: at, percent, kind, reading, tps, ref } = value as Record<string, unknown>;
  if (typeof model !== "string" || model === "") return null;
  if (typeof at !== "number" || !Number.isFinite(at)) return null;
  const { others } = value as Record<string, unknown>;
  return {
    model,
    at_ms: at,
    percent: typeof percent === "number" && Number.isFinite(percent) ? percent : null,
    kind: kind === "prefill" ? "prefill" : "model_load",
    // Same treatment as `model`: an empty string would put a blank where a phrase goes.
    reading: typeof reading === "string" && reading !== "" ? reading : null,
    tps: rate(tps),
    // Absent stays absent: an older box names no owner, and its prefill keeps showing.
    ...("ref" in (value as object)
      ? { ref: typeof ref === "string" && ref !== "" ? ref : null }
      : {}),
    ...counts(value as Record<string, unknown>),
    ...(Array.isArray(others)
      ? { others: others.map(loadFromFrame).filter((l): l is ModelLoad => l !== null) }
      : {}),
  };
}

/** A model → speed map off the wire, keeping only real speeds; null when none is left. */
function speeds(value: unknown): Record<string, number> | null {
  if (value === null || typeof value !== "object" || Array.isArray(value)) return null;
  const kept: Record<string, number> = {};
  for (const [model, v] of Object.entries(value)) {
    const r = rate(v);
    if (r !== null) kept[model] = r;
  }
  return Object.keys(kept).length > 0 ? kept : null;
}

/** A tokens/sec figure, or null for anything that is not a positive finite number. */
function rate(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value > 0 ? value : null;
}

/** Extra seconds asked for around a backfill's hole, absorbing clock skew and the
 *  second-boundary alignment either side of it. */
const BACKFILL_MARGIN_S = 5;

/** Patch the ring from the box's own record, sized to the hole a dead stream left.
 *
 *  Runs on every stream (re)open: the first open of a session asks for the whole ring, so
 *  the charts open with a past instead of filling from empty; a reopen after a resume asks
 *  for the time away, so the seconds the box recorded while this app was suspended stop
 *  rendering as gaps. This repair used to run only while the vitals screen was open (its
 *  seeding poll) — which is exactly why the detail graph healed after a background round
 *  trip while the top bar's strip kept its holes. */
async function backfill(): Promise<void> {
  const hole =
    diag.lastFrameAt === 0
      ? HISTORY_SAMPLES
      : Math.ceil((Date.now() - diag.lastFrameAt) / 1000) + BACKFILL_MARGIN_S;
  const seconds = Math.min(HISTORY_SAMPLES, Math.max(hole, BACKFILL_MARGIN_S * 2));
  try {
    const seeds = await api.opsVitalsHistory(seconds);
    if (readerCount() > 0) seedVitalsHistory(seeds);
  } catch {
    // The record is a repair, not a dependency — the stream fills forward without it.
  }
}

function openStream(): void {
  if (source !== null) return;
  let stream: EventSource;
  try {
    stream = api.opsVitalsStream();
  } catch (error) {
    // No EventSource in this runtime. This runs inside a React effect, so throwing
    // would unmount the whole top bar over a gauge — leave the reading unknown and
    // let everything else render.
    diag.openFailed = String(error).slice(0, 200);
    publish(UNKNOWN, null);
    return;
  }
  // Before the first frame moves lastFrameAt, while the hole still measures the outage.
  void backfill();
  source = stream;
  diag.opens += 1;
  diag.openedAt = Date.now();
  armSilenceWatchdog(stream);
  stream.onmessage = (event: MessageEvent<string>) => {
    armSilenceWatchdog(stream); // a frame arrived: the stream is alive, restart the clock
    diag.frames += 1;
    diag.lastFrameAt = Date.now();
    try {
      const frame = JSON.parse(event.data) as {
        gpu_busy_percent?: unknown;
        samples?: unknown;
        loading?: unknown;
        prefill_tps?: unknown;
      };
      const busy = fromFrame(frame.gpu_busy_percent);
      const load = loadFromFrame(frame.loading);
      // The box-wide reading (every route, read off the engine's slots) when the box sends
      // one; an older box only had the narrated prefill row's.
      const prefill = "prefill_tps" in frame ? rate(frame.prefill_tps) : (load?.tps ?? null);
      remember(busy, frame.samples, Date.now(), prefill);
      publish(busy, load);
    } catch {
      // A malformed frame must not kill the stream — the next tick is a second away.
    }
  };
  // While a prompt is being read the box re-sends `loading` four times a second between the
  // whole-second frames, as its own event so the graph's per-second history never sees it.
  // The gauge keeps the frame's reading; only the load moves.
  stream.addEventListener("loading", (event: MessageEvent<string>) => {
    armSilenceWatchdog(stream);
    try {
      const frame = JSON.parse(event.data) as { loading?: unknown };
      publish(published, loadFromFrame(frame.loading));
    } catch {
      // As a malformed frame: the next one is a quarter-second away.
    }
  });
  // Drop to `unknown`, NOT `absent`: the reading has stopped being current, but nothing
  // has said the gauge went away.
  stream.onerror = () => {
    diag.errors += 1;
    diag.lastErrorAt = Date.now();
    publish(UNKNOWN, null);
    // EventSource retries a DROPPED connection by itself, but a FATAL one — the box
    // answering 502 mid-deploy, a proxy closing with the wrong content type — leaves it
    // CLOSED, where it never retries again. `source` stayed set through that, so
    // `start()` short-circuited on `source !== null` and the meter was dead for the rest
    // of the session: a deploy blanked the top bar until the app was reloaded, while the
    // detail screen kept showing numbers because it reads the server's ring over plain
    // fetches. Treat CLOSED as "reopen it myself".
    if (stream.readyState === SOURCE_CLOSED) {
      diag.reopensAfterClose += 1;
      reopenLater(stream);
    }
  };
}

/** (Re)start the silence timer for a stream. A stream that goes quiet is replaced, not
 *  waited on: the reading is already stale by then, and nothing else will notice. */
function armSilenceWatchdog(stream: EventSource): void {
  if (silence !== null) clearTimeout(silence);
  silence = setTimeout(() => {
    silence = null;
    if (source !== stream) return;
    publish(UNKNOWN, null); // stale is not a reading — say so before trying again
    diag.reopensAfterSilence += 1;
    reopenLater(stream);
  }, SILENCE_MS);
}

/** Tear a stream down and try again shortly. Guarded against reopening a stream that has
 *  already been replaced or stopped, so a late error from a torn-down EventSource cannot
 *  resurrect one nobody is listening to.
 *
 *  Callers decide WHEN: the error path only acts on a CLOSED socket, because EventSource
 *  handles a dropped one itself. The silence path acts on a socket still claiming to be
 *  OPEN — which is exactly the failure a readyState check would wave through. */
function reopenLater(stream: EventSource): void {
  if (source !== stream) return;
  stream.close();
  source = null;
  if (reprobe !== null) return; // a genuine retry is already pending
  armRetry(start, REOPEN_MS);
}

async function probe(): Promise<void> {
  probing = true;
  try {
    const vitals = await api.opsVitals();
    if (readerCount() === 0 || !isForeground()) return; // gave up while awaiting
    access = "allowed";
    publish(fromFrame(vitals.gpu_busy_percent), loadFromFrame(vitals.loading));
    openStream();
  } catch (error) {
    if (readerCount() === 0) return;
    // 401/403 is this principal's standing answer — stop asking. Anything else
    // (offline, server restarting) may pass later, so try again on a slow timer.
    if (isRejection(error)) {
      access = "denied";
      return;
    }
    armRetry(() => void probe(), REPROBE_MS);
  } finally {
    probing = false;
  }
}

/** Schedule the next attempt, clearing the handle when it fires.
 *
 *  Every retry goes through here because the handle is not just a timer — `reopenLater`
 *  reads it as "an attempt is already scheduled, don't add another". A callback that
 *  forgot to clear it therefore did not merely leak a handle: it left `reprobe` non-null
 *  forever, and from that moment the silence watchdog could tear a dead stream down but
 *  never reopen it. The meter stayed blind for the rest of the session, with no reconnect
 *  attempts reaching the box at all — which is precisely what the api log showed while the
 *  server was serving 97% perfectly well. One probe failure was enough to arm it, and a
 *  probe fails on every deploy, when /ops/vitals is briefly gone. */
function armRetry(attempt: () => void, delay: number): void {
  if (reprobe !== null) clearTimeout(reprobe);
  reprobe = setTimeout(() => {
    reprobe = null;
    attempt();
  }, delay);
}

/** Is the stream demonstrably DELIVERING? Deliberately not "does the socket claim to be
 *  open" — that is the question that has been wrong every single time this meter has gone
 *  blind. A suspended app's EventSource comes back reporting OPEN with nothing behind it. */
function streamIsLive(): boolean {
  if (source === null) return false;
  const last = diag.lastFrameAt === 0 ? diag.openedAt : diag.lastFrameAt;
  return Date.now() - last < SILENCE_MS;
}

/** Make sure a reading is actually flowing, recycling the stream if it isn't.
 *
 *  This is the recovery path that does not depend on a timer, which matters because the
 *  silence watchdog is a `setTimeout` and a backgrounded app's timers are frozen with it —
 *  so the one mechanism meant to catch a dead-but-OPEN socket is asleep at precisely the
 *  moment the socket dies. Safe to call as often as we like: it returns immediately when
 *  frames are arriving. */
function ensureLive(): void {
  if (!isForeground() || access === "denied") return;
  if (streamIsLive()) return;
  if (source !== null) {
    source.close();
    source = null;
  }
  // Drop any pending slow retry: we know NOW that the stream is dead and the app is in
  // front of the owner, so waiting out a 30s re-probe timer is just dashes on screen.
  if (reprobe !== null) {
    clearTimeout(reprobe);
    reprobe = null;
  }
  start();
}

function start(): void {
  if (!isForeground() || access === "denied" || source !== null || probing) return;
  if (access === "allowed") openStream();
  else void probe();
}

function stop(): void {
  source?.close();
  source = null;
  if (silence !== null) {
    clearTimeout(silence);
    silence = null;
  }
  if (reprobe !== null) {
    clearTimeout(reprobe);
    reprobe = null;
  }
  publish(UNKNOWN, null);
}

function onVisibilityChange(): void {
  if (isForeground()) ensureLive();
  else stop();
}

/** How many readers the stream has, of either channel. The lifecycle counts them
 *  together: a chat status line watching only the load is every bit as much a reason to
 *  hold the socket open as a top bar watching only the gauge. */
function readerCount(): number {
  return listeners.size + loadListeners.size;
}

/** The half of subscribing that is the same whichever channel you wanted: the first
 *  reader of either kind arms the stream, a later one re-checks it. Factored out so the
 *  two subscribe functions cannot drift — a second copy of this that forgot `ensureLive`
 *  would leave one channel silently reading a dead socket. */
function attach(wasFirst: boolean): void {
  if (wasFirst) {
    document.addEventListener("visibilitychange", onVisibilityChange);
    for (const event of RESUME_EVENTS) window.addEventListener(event, ensureLive);
    start();
    return;
  }
  // A NEW READER APPEARING is itself evidence the app is in use. Opening the vitals card
  // used to show live numbers (it polls) while the top bar behind it stayed on dashes,
  // since nothing about mounting a second reader ever questioned the shared stream.
  // Mounting one is now a reason to re-check it.
  ensureLive();
}

/** …and the half that is the same on the way out: the last reader of either kind, and
 *  only the last, tears the stream down. */
function detach(): void {
  if (readerCount() > 0) return;
  document.removeEventListener("visibilitychange", onVisibilityChange);
  for (const event of RESUME_EVENTS) window.removeEventListener(event, ensureLive);
  stop();
}

/** Subscribe to the shared reading; returns an unsubscribe. The first subscriber
 *  starts the stream, the last one to leave stops it. */
export function subscribeGpuBusy(listener: Listener): () => void {
  listeners.add(listener);
  const first = readerCount() === 1;
  if (!first) listener(published); // a late joiner gets the current reading, not a blank
  attach(first);
  return () => {
    listeners.delete(listener);
    detach();
  };
}

/** Subscribe to the in-flight model load on that same stream; returns an unsubscribe.
 *  Null means nothing is loading — or that the stream has stopped delivering, which is
 *  deliberately the same answer: a load we can no longer see is one we must stop
 *  claiming (see `publish`). */
export function subscribeModelLoad(listener: LoadListener): () => void {
  loadListeners.add(listener);
  const first = readerCount() === 1;
  if (!first) listener(publishedLoad);
  attach(first);
  return () => {
    loadListeners.delete(listener);
    detach();
  };
}

/** The host's GPU busy percent and why it is or isn't there, refreshed once a second.
 *  Every caller shares one stream and therefore one answer — two top bars can never
 *  again disagree about whether the box has a GPU. */
export function useGpuBusy(): GpuBusy {
  const [busy, setBusy] = useState<GpuBusy>(() => published);
  useEffect(() => subscribeGpuBusy(setBusy), []);
  return busy;
}

/** The model coming onto the box right now, or null — off the same one stream as the
 *  gauge, so the chat status line and the vitals event list can never disagree about what
 *  is loading or how far in it is. */
export function useModelLoad(): ModelLoad | null {
  const [load, setLoad] = useState<ModelLoad | null>(() => publishedLoad);
  useEffect(() => subscribeModelLoad(setLoad), []);
  return load;
}

/** True when the failure means "not for you" rather than "not right now". Anything
 *  that isn't an outright rejection is treated as retryable, so a transport quirk can
 *  never permanently blind the meter. */
function isRejection(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 401 || error.status === 403);
}
