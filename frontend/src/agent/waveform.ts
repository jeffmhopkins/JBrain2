// An audio tile's waveform (owner, 2026-12-15: "thumbnails of audio … a waveform … of the
// actual audio"). Nothing on the box stores a track's or upload's peaks, so the browser
// decodes the sound once and keeps the bars for the page's life.

/** Bars a tile draws: dense enough to read as the sound's shape at a tile's width. */
export const WAVE_BARS = 48;

// Decoded PCM is what costs, and some engines decode at the file's own rate before
// resampling, so the peak is the full-rate PCM: ~20 min of a 64 kbps memo is a few
// hundred MB for a moment. Past this a file keeps its plain glyph card. Checked before
// the fetch where the size is known (an upload's), and again on the bytes.
export const MAX_WAVE_BYTES = 10 * 1024 * 1024;

// A stalled tunnel must not hold the queue (and every tile behind it) for the page's life.
const FETCH_MS = 20_000;

// 48 bars need nothing like 48 kHz: the buffer kept after a low-rate decode is small.
// Older WebKit refuses offline rates under 22.05 kHz, hence the second try.
const DECODE_RATES = [8000, 22050];

/** Each bar the loudest sample in its slice, across channels, scaled so the loudest bar
 * is 1 — a quiet voice memo fills its tile as a loud track does. */
export function peaksOf(channels: readonly Float32Array[], bars = WAVE_BARS): number[] {
  const len = channels[0]?.length ?? 0;
  if (len === 0 || bars <= 0) return [];
  const out = new Array<number>(bars).fill(0);
  for (let b = 0; b < bars; b++) {
    const from = Math.floor((b * len) / bars);
    const to = Math.max(from + 1, Math.floor(((b + 1) * len) / bars));
    let peak = 0;
    for (const ch of channels) {
      for (let i = from; i < to && i < ch.length; i++) {
        const v = Math.abs(ch[i] ?? 0);
        if (v > peak) peak = v;
      }
    }
    out[b] = peak;
  }
  const top = Math.max(...out);
  return top > 0 ? out.map((v) => v / top) : out;
}

// An offline context never claims the audio hardware, so there is nothing to close and
// no per-page context limit (iOS) to run into.
function offlineContext(): OfflineAudioContext | null {
  const Ctor =
    window.OfflineAudioContext ??
    (window as unknown as { webkitOfflineAudioContext?: typeof OfflineAudioContext })
      .webkitOfflineAudioContext;
  if (!Ctor) return null;
  for (const rate of DECODE_RATES) {
    try {
      return new Ctor(1, 1, rate);
    } catch {
      // This engine won't run that rate; try the next.
    }
  }
  return null;
}

async function decodePeaks(blob: Blob): Promise<number[] | null> {
  if (blob.size === 0 || blob.size > MAX_WAVE_BYTES) return null;
  const ctx = offlineContext();
  if (!ctx) return null;
  const buf = await ctx.decodeAudioData(await blob.arrayBuffer());
  const channels = Array.from({ length: buf.numberOfChannels }, (_, i) => buf.getChannelData(i));
  return peaksOf(channels);
}

// Outcomes of one job: bars, a sound that can't be drawn (kept, so it isn't refetched),
// or a fetch that failed or stalled (forgotten, so the next look tries again).
type Outcome = number[] | "undrawable" | "retry";

const cache = new Map<string, Promise<number[] | null>>();
// One decode at a time: a chat with a dozen tracks would otherwise hold every one's PCM
// at once the moment the panel opens.
let queue: Promise<unknown> = Promise.resolve();

// The fetch alone is timed: a slow but moving decode is not a stall. A fetch that lands
// after its deadline is dropped, never decoded, so it can't run beside the next job.
function withDeadline<T>(p: Promise<T>): Promise<T | null> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const late = new Promise<null>((resolve) => {
    timer = setTimeout(() => resolve(null), FETCH_MS);
  });
  return Promise.race([p, late]).finally(() => clearTimeout(timer));
}

async function job(fetchBlob: () => Promise<Blob>): Promise<Outcome> {
  let blob: Blob | null;
  try {
    blob = await withDeadline(fetchBlob());
  } catch {
    return "retry";
  }
  if (!blob) return "retry";
  try {
    return (await decodePeaks(blob)) ?? "undrawable";
  } catch {
    return "undrawable";
  }
}

/** The sound's bars, or null when it can't be had (too big, undecodable, offline). Each
 * key is decoded once; a sound that can't be drawn is remembered, so a tile doesn't
 * refetch it on every render, while a failed or stalled fetch is retried on the next ask. */
export function loadPeaks(key: string, fetchBlob: () => Promise<Blob>): Promise<number[] | null> {
  const hit = cache.get(key);
  if (hit) return hit;
  const run = queue.then(() => job(fetchBlob));
  queue = run;
  const result = run.then((o) => {
    if (o === "retry") cache.delete(key);
    return Array.isArray(o) ? o : null;
  });
  cache.set(key, result);
  return result;
}
