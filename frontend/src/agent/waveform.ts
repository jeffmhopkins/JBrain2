// An audio tile's waveform (owner, 2026-12-15: "thumbnails of audio … a waveform … of the
// actual audio"). Nothing on the box stores a track's or upload's peaks, so the browser
// decodes the sound once and keeps the bars for the page's life.

/** Bars a tile draws: dense enough to read as the sound's shape at a tile's width. */
export const WAVE_BARS = 48;

// Past this the decode would hold hundreds of MB of PCM for a 120px picture: such a file
// keeps its plain glyph card.
const MAX_BYTES = 40 * 1024 * 1024;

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

type AudioCtor = typeof AudioContext;

async function decodePeaks(blob: Blob): Promise<number[] | null> {
  if (blob.size === 0 || blob.size > MAX_BYTES) return null;
  const ctor =
    window.AudioContext ??
    (window as unknown as { webkitAudioContext?: AudioCtor }).webkitAudioContext;
  if (!ctor) return null;
  const ctx = new ctor();
  try {
    const buf = await ctx.decodeAudioData(await blob.arrayBuffer());
    const channels = Array.from({ length: buf.numberOfChannels }, (_, i) => buf.getChannelData(i));
    return peaksOf(channels);
  } finally {
    // An AudioContext left open holds the audio hardware; on iOS a few stop the next.
    void ctx.close();
  }
}

const cache = new Map<string, Promise<number[] | null>>();
// One decode at a time: a chat with a dozen tracks would otherwise hold every one's PCM
// at once the moment the panel opens.
let queue: Promise<unknown> = Promise.resolve();

/** The sound's bars, or null when it can't be had (too big, undecodable, offline). Each
 * key is fetched and decoded once; a failure is remembered too, so a tile doesn't retry
 * on every render. */
export function loadPeaks(key: string, fetchBlob: () => Promise<Blob>): Promise<number[] | null> {
  const hit = cache.get(key);
  if (hit) return hit;
  const run = queue.then(() => fetchBlob().then(decodePeaks)).catch(() => null);
  queue = run;
  cache.set(key, run);
  return run;
}
