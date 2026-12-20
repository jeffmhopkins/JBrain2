// The music launcher's player: one shared <audio> element for the whole screen (only one
// track plays at a time) and the decorative waveform strip that doubles as its scrubber.
// The audio route serves no byte ranges, so each track is fetched once as a Blob and
// played from an object URL — a local blob is seekable where a streamed response is not.
// Every URL this hook mints is revoked when the screen unmounts.

import {
  type KeyboardEvent,
  type PointerEvent,
  type ReactNode,
  type RefObject,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
import { type GeneratedMusicOut, api } from "../api/client";
import { PauseSolidIcon, PlaySolidIcon } from "../components/icons";

export interface NowPlaying {
  id: string | null;
  playing: boolean;
  /** Playhead, seconds. */
  t: number;
  /** The loaded file's own length once known; the track's requested length until then. */
  duration: number | null;
}

export interface TrackPlayer {
  now: NowPlaying;
  audioRef: RefObject<HTMLAudioElement>;
  toggle: (track: GeneratedMusicOut) => void;
  seek: (track: GeneratedMusicOut, seconds: number) => void;
  /** Change to another version at the same spot, still playing if it was (the Versions
   * tab's A/B): the owner hears the same bar in the other take. */
  swap: (track: GeneratedMusicOut, seconds: number) => void;
  /** The track's object URL, fetching it on first use (Download reuses it). */
  urlFor: (id: string) => Promise<string>;
  /** Drop a deleted track: stop it if it is playing and revoke its URL. */
  forget: (id: string) => void;
  /** Wire these onto the screen's one <audio> element. */
  audioHandlers: {
    onTimeUpdate: () => void;
    onLoadedMetadata: () => void;
    onPlay: () => void;
    onPause: () => void;
    onEnded: () => void;
  };
}

const IDLE: NowPlaying = { id: null, playing: false, t: 0, duration: null };

// Only a playing element needs stopping; skipping the rest also keeps the call off
// media stacks that don't implement it (jsdom).
function pauseSafely(audio: HTMLAudioElement | null | undefined): void {
  if (!audio || audio.paused) return;
  try {
    audio.pause();
  } catch {
    // already stopped
  }
}

export function useTrackPlayer(): TrackPlayer {
  const audioRef = useRef<HTMLAudioElement>(null);
  const urls = useRef(new Map<string, string>());
  // One fetch per track at a time: a second tap while the first is loading shares it, so no
  // URL is minted twice and leaked.
  const inflight = useRef(new Map<string, Promise<string>>());
  const mounted = useRef(true);
  const forgotten = useRef(new Set<string>());
  const pendingSeek = useRef<number | null>(null);
  const [now, setNow] = useState<NowPlaying>(IDLE);

  useEffect(() => {
    const minted = urls.current;
    mounted.current = true;
    return () => {
      mounted.current = false;
      pauseSafely(audioRef.current);
      for (const url of minted.values()) URL.revokeObjectURL(url);
      minted.clear();
    };
  }, []);

  const urlFor = useCallback((id: string): Promise<string> => {
    const cached = urls.current.get(id);
    if (cached) return Promise.resolve(cached);
    const pending = inflight.current.get(id);
    if (pending) return pending;
    const fetching = api
      .fetchMusicAudio(id)
      .then((blob) => {
        const url = URL.createObjectURL(blob);
        // Landed after the screen closed, or after its track was deleted: nothing will ever
        // revoke it, so do it now.
        if (!mounted.current || forgotten.current.has(id)) {
          URL.revokeObjectURL(url);
          throw new Error("unmounted");
        }
        urls.current.set(id, url);
        return url;
      })
      .finally(() => inflight.current.delete(id));
    inflight.current.set(id, fetching);
    return fetching;
  }, []);

  // Point the element at a track (fetching its bytes first). Returns false when the
  // fetch failed, so the caller leaves the player where it was.
  const load = useCallback(
    async (track: GeneratedMusicOut): Promise<boolean> => {
      const audio = audioRef.current;
      if (!audio) return false;
      let url: string;
      try {
        url = await urlFor(track.id);
      } catch {
        return false;
      }
      audio.src = url;
      setNow({ id: track.id, playing: false, t: 0, duration: null });
      return true;
    },
    [urlFor],
  );

  const play = useCallback((): void => {
    // jsdom and a refused autoplay both reject or return nothing; the pause/play
    // events keep `now.playing` honest either way.
    try {
      void audioRef.current?.play()?.catch(() => {});
    } catch {
      // not playable here
    }
  }, []);

  const toggle = useCallback(
    (track: GeneratedMusicOut): void => {
      const audio = audioRef.current;
      if (!audio) return;
      if (now.id === track.id) {
        if (now.playing) pauseSafely(audio);
        else play();
        return;
      }
      pauseSafely(audio);
      void load(track).then((ok) => ok && play());
    },
    [now.id, now.playing, load, play],
  );

  const seek = useCallback(
    (track: GeneratedMusicOut, seconds: number): void => {
      const audio = audioRef.current;
      if (!audio) return;
      const at = Math.max(0, Math.min(seconds, now.duration ?? track.durationS));
      if (now.id === track.id) {
        audio.currentTime = at;
        setNow((n) => ({ ...n, t: at }));
        return;
      }
      // A scrub on a track that isn't loaded loads it, parked at that spot.
      pauseSafely(audio);
      pendingSeek.current = at;
      void load(track).then((ok) => ok && setNow((n) => ({ ...n, t: at })));
    },
    [now.id, now.duration, load],
  );

  const swap = useCallback(
    (track: GeneratedMusicOut, seconds: number): void => {
      const audio = audioRef.current;
      if (!audio || now.id === track.id) return;
      const resume = now.playing;
      const at = Math.max(0, Math.min(seconds, track.durationS));
      pauseSafely(audio);
      pendingSeek.current = at;
      void load(track).then((ok) => {
        if (!ok) return;
        setNow((n) => ({ ...n, t: at }));
        if (resume) play();
      });
    },
    [now.id, now.playing, load, play],
  );

  const forget = useCallback(
    (id: string): void => {
      if (audioRef.current && now.id === id) {
        pauseSafely(audioRef.current);
        audioRef.current.removeAttribute("src");
        setNow(IDLE);
      }
      const url = urls.current.get(id);
      if (url) URL.revokeObjectURL(url);
      urls.current.delete(id);
      if (inflight.current.has(id)) forgotten.current.add(id);
    },
    [now.id],
  );

  const audioHandlers = {
    onTimeUpdate: () => {
      const t = audioRef.current?.currentTime ?? 0;
      setNow((n) => ({ ...n, t }));
    },
    onLoadedMetadata: () => {
      const audio = audioRef.current;
      if (!audio) return;
      if (pendingSeek.current !== null) {
        audio.currentTime = pendingSeek.current;
        pendingSeek.current = null;
      }
      const d = audio.duration;
      setNow((n) => ({ ...n, duration: Number.isFinite(d) && d > 0 ? d : null }));
    },
    onPlay: () => setNow((n) => ({ ...n, playing: true })),
    onPause: () => setNow((n) => ({ ...n, playing: false })),
    onEnded: () => setNow((n) => ({ ...n, playing: false, t: 0 })),
  };

  return { now, audioRef, toggle, seek, swap, urlFor, forget, audioHandlers };
}

export function fmtTime(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

// The strip is decorative, not an analysis of the audio: a seeded walk off the track id,
// so a track always draws the same shape on every device and render.
function waveOf(id: string, bars: number): number[] {
  let h = 2166136261;
  for (let i = 0; i < id.length; i++) h = Math.imul(h ^ id.charCodeAt(i), 16777619) >>> 0;
  let s = h % 2147483647 || 7;
  const rnd = () => {
    s = (s * 16807) % 2147483647;
    return s / 2147483647;
  };
  const out: number[] = [];
  let drift = 0.5;
  for (let i = 0; i < bars; i++) {
    const x = i / (bars - 1);
    const env = Math.min(1, x * 6) * Math.min(1, (1 - x) * 5);
    drift = Math.max(0.25, Math.min(1, drift + (rnd() - 0.5) * 0.18));
    out.push(0.12 + 0.88 * env * drift * (0.65 + 0.35 * rnd()));
  }
  return out;
}

const SEEK_STEP_S = 5;

/** Play/pause plus the waveform scrubber: tap or drag the strip, or arrow keys ±5 s. */
export function TrackPlayerView({
  track,
  player,
  bars = 56,
  small = false,
  children,
}: {
  track: GeneratedMusicOut;
  player: TrackPlayer;
  bars?: number;
  small?: boolean;
  /** Drawn under the waveform in its own column, so a strip timed to the song (its section
   * bands) spans exactly the bars it marks, not the play button too. */
  children?: ReactNode;
}): ReactNode {
  return (
    <div className={`muplayer${children ? " mubanded" : ""}`}>
      <TrackPlayButton track={track} player={player} small={small} />
      <TrackWave track={track} player={player} bars={bars}>
        {children}
      </TrackWave>
    </div>
  );
}

/** The round play/pause button; with `coverUrl` it wears the track's cover under a scrim. */
export function TrackPlayButton({
  track,
  player,
  small = false,
  coverUrl = null,
}: {
  track: GeneratedMusicOut;
  player: TrackPlayer;
  small?: boolean;
  coverUrl?: string | null;
}): ReactNode {
  const playing = player.now.id === track.id && player.now.playing;
  return (
    <button
      type="button"
      className={`mupp${small ? " sm" : ""}${coverUrl ? " mucovered" : ""}`}
      style={coverUrl ? { backgroundImage: `url(${coverUrl})` } : undefined}
      onClick={() => player.toggle(track)}
      aria-label={playing ? "Pause" : "Play"}
    >
      {playing ? (
        <PauseSolidIcon size={small ? 18 : 22} />
      ) : (
        <PlaySolidIcon size={small ? 18 : 22} />
      )}
    </button>
  );
}

/** The waveform scrubber, with the playhead and length under it unless `times` is off. */
export function TrackWave({
  track,
  player,
  bars = 56,
  times = true,
  children,
}: {
  track: GeneratedMusicOut;
  player: TrackPlayer;
  bars?: number;
  times?: boolean;
  children?: ReactNode;
}): ReactNode {
  const { now } = player;
  const mine = now.id === track.id;
  const length = (mine ? now.duration : null) ?? track.durationS;
  const t = mine ? now.t : 0;
  const frac = length > 0 ? Math.min(1, t / length) : 0;
  const wave = waveOf(track.id, bars);
  const cut = frac * bars;
  const dragging = useRef(false);

  function at(event: PointerEvent<HTMLDivElement>): void {
    const box = event.currentTarget.getBoundingClientRect();
    if (box.width <= 0) return;
    player.seek(track, ((event.clientX - box.left) / box.width) * length);
  }
  function onKey(event: KeyboardEvent<HTMLDivElement>): void {
    if (event.key === "ArrowRight") player.seek(track, t + SEEK_STEP_S);
    else if (event.key === "ArrowLeft") player.seek(track, t - SEEK_STEP_S);
    else if (event.key === " " || event.key === "Enter") player.toggle(track);
    else return;
    event.preventDefault();
  }

  return (
    <div className="mupw">
      <div
        className="muwave"
        role="slider"
        tabIndex={0}
        aria-label="Seek"
        aria-valuemin={0}
        aria-valuemax={Math.round(length)}
        aria-valuenow={Math.round(t)}
        aria-valuetext={`${fmtTime(t)} of ${fmtTime(length)}`}
        onPointerDown={(e) => {
          dragging.current = true;
          e.currentTarget.setPointerCapture?.(e.pointerId);
          at(e);
        }}
        onPointerMove={(e) => dragging.current && at(e)}
        onPointerUp={() => {
          dragging.current = false;
        }}
        onPointerCancel={() => {
          dragging.current = false;
        }}
        onKeyDown={onKey}
      >
        <svg
          viewBox={`0 0 ${bars * 4} 48`}
          preserveAspectRatio="none"
          aria-hidden="true"
          focusable="false"
        >
          {wave.map((v, i) => {
            const h = Math.max(3, v * 48);
            return (
              <rect
                // biome-ignore lint/suspicious/noArrayIndexKey: a fixed-length decorative strip; the index IS the bar
                key={i}
                className={i < cut ? "on" : undefined}
                x={i * 4 + 0.5}
                y={(48 - h) / 2}
                width={2.6}
                height={h}
                rx={1.3}
              />
            );
          })}
        </svg>
        {mine && <span className="muhead" style={{ left: `calc(${frac * 100}% - 1px)` }} />}
      </div>
      {times && (
        <div className="mutime">
          <span>{fmtTime(t)}</span>
          <span>{fmtTime(length)}</span>
        </div>
      )}
      {children}
    </div>
  );
}
