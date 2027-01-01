// In-chat read-aloud for the chat surface: when the open chat's Read answers aloud is on
// (its Settings tab, migration 0441; the same switch decides whether the wall speaks it),
// each assistant turn gets a play control next to its copy button. The control
// has three states:
//   • play  — tap to speak this turn; long-press to arm auto-play
//   • pause — this turn is speaking; tap to stop
//   • auto  — auto-play is armed (long-press again to disarm)
// With auto-play armed, each new turn speaks itself as it streams in — fed sentence by
// sentence (`feed`) so it starts talking without waiting for the whole answer.
//
// Two engines, chosen by the brain_read_aloud_engine setting:
//   • "piper" (default): the box renders each sentence in the chosen voice
//     (brain_answer_voice) and the audio streams back over the owner's authenticated api
//     session (GET /api/brain/tts) — the same voice the wall uses — played back-to-back.
//     If the box can't render, it falls back to the device's native voice.
//   • "native": the browser's own Web Speech voice — no box needed.
// The engine is swapped under the same queue, so the three-state control, auto-play, and
// streaming behave identically either way.

import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import { useForeground } from "../visibility";
import { isQwenVoice } from "../voices";
import { applyPronunciation } from "./pronounce";
import { onReadAloudSettings } from "./readAloudBus";
import { chunkStream, engineForVoice, readingProfile, speakable } from "./speakable.js";
import { type ClipPlayer, StreamedClip, primeStream, streamReady } from "./streamedClip";

type ReadAloudEngine = "piper" | "native";

const AUTOPLAY_KEY = "readAloudAutoPlay";
// The chat's auto-play control and Device settings → This phone → Read answers out loud are one
// switch on this phone: a change from either is announced so the other, if mounted, follows it.
const AUTOPLAY_EVENT = "jb-readaloud-autoplay";

/** Whether answers start reading themselves on this phone. */
export function readAutoPlay(): boolean {
  try {
    return localStorage.getItem(AUTOPLAY_KEY) === "1";
  } catch {
    return false;
  }
}

export function writeAutoPlay(on: boolean): void {
  try {
    localStorage.setItem(AUTOPLAY_KEY, on ? "1" : "0");
  } catch {
    /* private mode — the mode just won't persist */
  }
  // The value rides on the event: with storage blocked, reading it back would say "off".
  window.dispatchEvent(new CustomEvent<boolean>(AUTOPLAY_EVENT, { detail: on }));
}

// Automatic audiobook pacing (no user mode): a prose/story turn reads a touch slower with a beat
// between sentences; a markup answer sends no override, so the box's env default (snappy) applies.
// Classified per turn from the Markdown. Values tunable by feel. Kokoro honors both; piper honors
// only the trail (it ignores speed) — the box gates the rest.
const PROSE_SPEED = 0.9;
const PROSE_TRAIL_MS = 220;
const paceFor = (md: string): { speed?: number; trail?: number } =>
  readingProfile(md) === "prose" ? { speed: PROSE_SPEED, trail: PROSE_TRAIL_MS } : {};

/** Where a story-by-story playback (`playSections`) is: the story speaking now and how
 * much of it has been spoken (0–1, by rendered clip). Kept after playback stops, so a
 * paused player still shows its place. */
export interface ReadAloudProgress {
  key: string;
  section: number;
  fraction: number;
}

export interface ReadAloud {
  /** Read-aloud is on AND an engine can speak (the device's native voice, or piper
   * voices on the box) — gates whether the bubbles show a play control at all. */
  available: boolean;
  /** Key of the turn currently being spoken aloud, or null when silent — a bubble is
   * "playing" (shows pause) only when its key matches. */
  playing: string | null;
  /** Auto-play mode: new turns speak themselves as they stream in. Toggled by a
   * long-press on any play control; persisted across sessions (device-local). */
  autoPlay: boolean;
  /** Tap a turn's control: play it (markdown in; stripped to prose), or pause it if
   * it's the turn already playing. Starting a turn stops any other in flight. A turn still
   * streaming passes `live` (its `sealedLength`): it speaks what is written so far and then
   * follows the stream like auto-play, which the host keeps feeding while it is `playing`. */
  toggle: (key: string, markdown: string, live?: number) => void;
  /** Long-press a control: flip auto-play mode. */
  toggleAutoPlay: () => void;
  /** Feed the live text of a streaming turn (auto-play path): speaks any newly-complete
   * sentences and marks the turn playing. Call as text grows, then once with
   * done=true on settle to flush the tail. A no-op unless auto-play armed (the caller
   * gates on that). Never auto-starts an already-settled turn. When a NEW turn starts
   * streaming it cuts off whatever's speaking (a prior turn or a manual playback) and
   * takes over — the next turn always wins. `sealed` is how much of the text is a finished
   * stretch even mid-turn: the model called a tool or went back to thinking there, so the
   * sentence it ended on is spoken now, not held until the next stretch. */
  feed: (key: string, textSoFar: string, done: boolean, sealed?: number) => void;
  /** Stop any in-flight speech at once. */
  stop: () => void;
  /** Play a report story by story (the drive-mode player): `sections` are Markdown
   * stories spoken back-to-back from index `start`, so skipping is just playing again
   * from another index. Pause it with `toggle(key, …)` like any other key; pass
   * `resume` to pick a paused run back up where it stopped (mid-clip on piper, from the
   * unfinished sentence on native) instead of from the top of story `start`. */
  playSections: (key: string, sections: string[], start: number, resume?: boolean) => void;
  /** The last `playSections` run's place, or null before any has started. */
  progress: ReadAloudProgress | null;
}

/** How much of a streaming turn's answer is a finished stretch (`feed`'s `sealed`): up to the
 * last tool call, or all of it while the model is back to thinking. Models that interleave
 * (Qwen writes, calls a tool, thinks, writes again) leave a stretch that may end on no sentence
 * boundary at all, and nothing more arrives in the answer until the tools and thinking finish. */
export function sealedLength(turn: {
  text: string;
  thinking: boolean;
  tools: readonly { textOffset?: number }[];
}): number {
  if (turn.thinking) return turn.text.length;
  let sealed = 0;
  for (const t of turn.tools) {
    if (t.textOffset !== undefined && t.textOffset <= turn.text.length)
      sealed = Math.max(sealed, t.textOffset);
  }
  return sealed;
}

const canPlayPiper = (): boolean => typeof window !== "undefined" && "Audio" in window;
const READ_RETRIES = 5;
const READ_RETRY_MS = 5_000;
// Far past a sentence's render on the box, cold model load included.
export const RENDER_TIMEOUT_MS = 45_000;

const canSpeakNative = (): boolean => typeof window !== "undefined" && "speechSynthesis" in window;

// A queued clip dropped before it played: a prefetched stream still reading would keep the box
// rendering for nobody.
function dropClips(items: PiperClip[]): void {
  for (const it of items) {
    it.blobP?.then((c) => c instanceof StreamedClip && c.stop()).catch(() => {});
  }
}

interface PiperClip {
  key: string;
  text: string;
  first: boolean;
  // The in-flight (or resolved) render, memoized so a prefetch and the later playback share
  // one /tts request rather than fetching the clip twice.
  blobP?: Promise<Blob | StreamedClip>;
}

/** `on`: the open chat's Read answers aloud; a surface with no chat (a research report) reads. */
export function useReadAloud(on = true): ReadAloud {
  const [hasVoices, setHasVoices] = useState(false);
  const [engine, setEngine] = useState<ReadAloudEngine>("piper");
  const [playing, setPlaying] = useState<string | null>(null);
  const [progress, setProgress] = useState<ReadAloudProgress | null>(null);
  const [autoPlay, setAutoPlay] = useState<boolean>(readAutoPlay);
  useEffect(() => {
    const follow = (e: Event) => setAutoPlay((e as CustomEvent<boolean>).detail === true);
    window.addEventListener(AUTOPLAY_EVENT, follow);
    return () => window.removeEventListener(AUTOPLAY_EVENT, follow);
  }, []);

  // Live copies read by the callbacks (which close over these without re-creating).
  const engineRef = useRef<ReadAloudEngine>("piper");
  const hasVoicesRef = useRef(false);
  const answerVoiceRef = useRef("kokoro-af_heart");
  // The current turn's pacing (from the markup-vs-prose classifier), read by fetchClip per clip.
  const paceRef = useRef<{ speed?: number; trail?: number }>({});
  // The owner's read-aloud voice effects (Settings). `speed` is authoritative (the slider IS the
  // rate); pitch/chorus/robot are the box's post-render ffmpeg effects (native maps speed+pitch
  // onto the utterance, and can't do chorus/robot). Live-updated from getSettings + the bus.
  const fxRef = useRef<{ speed: number; pitch: number; chorus: boolean; robot: boolean }>({
    speed: 1.0,
    pitch: 0,
    chorus: false,
    robot: false,
  });

  // The owner's word list. The box respells its own clips; the phone's voice never reaches
  // it, so a Native utterance (or a fallback to it) respells here (pronounce.ts).
  const lexiconRef = useRef<Record<string, string>>({});

  const playingRef = useRef<string | null>(null);
  // The turn currently being streamed to the engine, and how far (in stripped chars)
  // it has been dispatched — the cursor a `feed` advances so it only speaks new text.
  const feedKeyRef = useRef<string | null>(null);
  const spokenLenRef = useRef(0);
  // The queue for the active turn: chunks enqueued but not yet finished, and whether the
  // turn is finalized (its last chunk finishing drains the queue and clears `playing`).
  const queueRef = useRef<{ key: string; pending: number; finalized: boolean }>({
    key: "",
    pending: 0,
    finalized: false,
  });
  // Turns the owner has paused — auto-play won't resume them mid-stream.
  const suppressedRef = useRef<Set<string>>(new Set());
  // A manual play is in flight — auto-play's `feed` defers so the two don't overlap.
  const manualRef = useRef(false);
  // The active story-by-story run: which story each enqueued chunk belongs to, and how
  // many chunks have finished — settle() turns that into `progress`. Null for a plain turn.
  const playlistRef = useRef<{ key: string; unitSection: number[]; done: number } | null>(null);
  // A story run paused in place on piper: its clip is held paused and the pump waits on
  // `wait` before starting another, so resuming carries on mid-sentence. Tied to the gen
  // it paused, so any teardown invalidates it.
  const pausedRef = useRef<{
    key: string;
    gen: number;
    wait: Promise<void>;
    release: () => void;
  } | null>(null);

  // --- piper engine state ---------------------------------------------------------
  // A generation token bumped by every stop()/beginQueue so an in-flight piper fetch or
  // clip from a superseded turn bails without touching state. The FIFO of clips for the
  // active turn, the <audio> playing now (so stop can pause it), a resolver that unsticks
  // the play await on stop, whether a pump owns the current gen, a per-turn clip counter
  // (only the first clip carries the silence lead), and whether the box failed (so the
  // turn degrades to the native voice).
  const genRef = useRef(0);
  const piperFifoRef = useRef<PiperClip[]>([]);
  const audioRef = useRef<ClipPlayer | null>(null);
  const piperResolveRef = useRef<(() => void) | null>(null);
  const piperRunningGenRef = useRef<number | null>(null);
  const piperClipCountRef = useRef(0);
  const piperFailedRef = useRef(false);

  // Stable (ref-only reads) so the callbacks that depend on them don't churn each render.
  const usePiper = useCallback(
    (): boolean =>
      engineRef.current === "piper" &&
      hasVoicesRef.current &&
      canPlayPiper() &&
      !piperFailedRef.current,
    [],
  );
  const canVoice = useCallback((): boolean => usePiper() || canSpeakNative(), [usePiper]);

  // Re-read the box on every return to the foreground, and retry a failed read a few times:
  // reading once on mount meant one dropped request (an update, a tunnel blip) hid the play
  // control until the app was reopened.
  const foreground = useForeground();
  const [settingsTry, setSettingsTry] = useState(0);
  const [voicesTry, setVoicesTry] = useState(0);

  // Whether read-aloud is on, which voice answers speak in, and which engine to use.
  useEffect(() => {
    if (!foreground) return;
    let stale = false;
    let retry: ReturnType<typeof setTimeout> | undefined;
    api
      .getSettings()
      .then((s) => {
        if (stale) return;
        if (s.brain_answer_voice) answerVoiceRef.current = s.brain_answer_voice;
        fxRef.current = {
          speed: s.brain_answer_speed ?? 1.0,
          pitch: s.brain_answer_pitch ?? 0,
          chorus: s.brain_answer_chorus ?? false,
          robot: s.brain_answer_robot ?? false,
        };
        lexiconRef.current = s.pronunciation_lexicon ?? {};
        const eng: ReadAloudEngine = s.brain_read_aloud_engine === "native" ? "native" : "piper";
        engineRef.current = eng;
        setEngine(eng);
      })
      .catch(() => {
        if (!stale && settingsTry < READ_RETRIES) {
          retry = setTimeout(() => setSettingsTry((n) => n + 1), READ_RETRY_MS);
        }
      });
    return () => {
      stale = true;
      clearTimeout(retry);
    };
  }, [foreground, settingsTry]);

  // Settings live in the always-mounted HomeScreen, so a read-aloud change made in the Settings
  // overlay would never reach this hook via a re-fetch. Apply saved changes as they happen so the
  // next turn speaks in the newly chosen voice/engine and the on/off toggle takes effect live.
  useEffect(
    () =>
      onReadAloudSettings((patch) => {
        if (patch.brain_answer_voice) answerVoiceRef.current = patch.brain_answer_voice;
        if (patch.brain_read_aloud_engine) {
          engineRef.current = patch.brain_read_aloud_engine;
          setEngine(patch.brain_read_aloud_engine);
        }
        if (typeof patch.brain_answer_speed === "number")
          fxRef.current.speed = patch.brain_answer_speed;
        if (typeof patch.brain_answer_pitch === "number")
          fxRef.current.pitch = patch.brain_answer_pitch;
        if (typeof patch.brain_answer_chorus === "boolean")
          fxRef.current.chorus = patch.brain_answer_chorus;
        if (typeof patch.brain_answer_robot === "boolean")
          fxRef.current.robot = patch.brain_answer_robot;
        if (patch.pronunciation_lexicon) lexiconRef.current = patch.pronunciation_lexicon;
      }),
    [],
  );

  // Which piper voices the box has — piper mode needs at least one; without any (box
  // unreachable / no models) piper mode falls back to the device's native voice.
  useEffect(() => {
    if (!foreground) return;
    let stale = false;
    let retry: ReturnType<typeof setTimeout> | undefined;
    api
      .brainVoices()
      .then((voices) => {
        if (stale) return;
        hasVoicesRef.current = voices.length > 0;
        setHasVoices(voices.length > 0);
      })
      .catch(() => {
        if (stale) return;
        hasVoicesRef.current = false;
        setHasVoices(false);
        if (voicesTry < READ_RETRIES) {
          retry = setTimeout(() => setVoicesTry((n) => n + 1), READ_RETRY_MS);
        }
      });
    return () => {
      stale = true;
      clearTimeout(retry);
    };
  }, [foreground, voicesTry]);

  const setPlay = useCallback((key: string | null) => {
    playingRef.current = key;
    setPlaying(key);
  }, []);

  // One chunk of the active turn finished (a native utterance ended, or a piper clip
  // played): drop the pending count and, when the last chunk of a finalized turn is done,
  // clear playback — but only while it's still the active turn.
  const settle = useCallback(
    (key: string) => {
      const q = queueRef.current;
      if (q.key !== key) return;
      q.pending = Math.max(0, q.pending - 1);
      const pl = playlistRef.current;
      if (pl && pl.key === key) {
        pl.done += 1;
        setProgress(playlistProgress(pl));
      }
      if (q.pending === 0 && q.finalized && playingRef.current === key) {
        manualRef.current = false;
        feedKeyRef.current = null;
        setPlay(null);
      }
    },
    [setPlay],
  );

  // A native utterance's end, counted only for the gen that queued it: Chrome fires the
  // end/error of canceled utterances after cancel() returns, by which time a restart of the
  // same key may own a fresh queue that those stale events would otherwise advance.
  const settleGen = useCallback(
    (gen: number, key: string) => {
      if (genRef.current === gen) settle(key);
    },
    [settle],
  );

  // Play one rendered piper clip, resolving when it ends / errors / is stopped.
  const playAudio = useCallback((clip: Blob | StreamedClip): Promise<void> => {
    return new Promise<void>((resolve) => {
      let url = "";
      let audio: ClipPlayer | null = null;
      const finish = () => {
        // A finished clip mustn't stay current: a pause between clips would otherwise hold
        // it, and resuming would replay it.
        if (audio && audioRef.current === audio) audioRef.current = null;
        if (clip instanceof StreamedClip) clip.stop();
        if (url) {
          try {
            URL.revokeObjectURL(url);
          } catch {
            /* nothing to revoke */
          }
        }
        if (piperResolveRef.current === wrapped) piperResolveRef.current = null;
        resolve();
      };
      const wrapped = () => {
        const current = audioRef.current;
        if (current) {
          try {
            // A stream ends outright (finish stops it): pausing would hold the page's context.
            if (!(current instanceof StreamedClip)) current.pause();
          } catch {
            /* already torn down */
          }
        }
        finish();
      };
      try {
        let el: ClipPlayer;
        if (clip instanceof StreamedClip) {
          clip.onended = finish;
          el = clip;
        } else {
          url = URL.createObjectURL(clip);
          const tag = new Audio(url);
          tag.onended = finish;
          tag.onerror = finish;
          el = tag;
        }
        audio = el;
        audioRef.current = el;
        piperResolveRef.current = wrapped;
        // Pausing before play() settles rejects it; that clip is held, not finished.
        void el.play().catch(() => {
          if (!(pausedRef.current && audioRef.current === el)) finish();
        });
      } catch {
        finish();
      }
    });
  }, []);

  // A Web Speech utterance carrying the owner's speed + pitch (native can't do chorus/robot). Web
  // Speech pitch is a 0–2 multiplier (1 = normal), so map the semitone setting to a frequency ratio.
  const newUtterance = useCallback((text: string): SpeechSynthesisUtterance => {
    const utt = new SpeechSynthesisUtterance(applyPronunciation(text, lexiconRef.current));
    const fx = fxRef.current;
    utt.rate = Math.max(0.1, Math.min(10, fx.speed));
    utt.pitch = Math.max(0, Math.min(2, 2 ** (fx.pitch / 12)));
    return utt;
  }, []);

  // The box failed mid-turn: re-voice everything still queued (and mark the turn degraded
  // so later chunks go native too), so a reachable device voice finishes the reply.
  const piperFallback = useCallback(() => {
    piperFailedRef.current = true;
    const items = piperFifoRef.current.splice(0);
    dropClips(items);
    if (canSpeakNative()) {
      for (const it of items) {
        const utt = newUtterance(it.text);
        const g = genRef.current;
        utt.onend = () => settleGen(g, it.key);
        utt.onerror = () => settleGen(g, it.key);
        window.speechSynthesis.speak(utt);
      }
    } else {
      for (const it of items) settle(it.key);
    }
  }, [settle, settleGen, newUtterance]);

  // Drain the piper FIFO one clip at a time (fetch → play → next), tied to the gen that
  // started it so a stop()/switch abandons it. Only one pump runs per gen.
  // Render a clip on the box, memoizing the in-flight request on the item so a prefetch and
  // the later consume share ONE render (the first clip carries the silence lead; the rest
  // ask for lead=0 so a multi-clip reply plays gaplessly).
  const fetchClip = useCallback((item: PiperClip): Promise<Blob | StreamedClip> => {
    if (!item.blobP) {
      // Speed is the owner's setting × the prose classifier's nudge (so a story still reads a
      // touch slower than a markup answer, relative to the chosen base). Pitch/chorus/robot ride
      // as fx; the trail beat comes from the classifier.
      const fx = fxRef.current;
      const voice = answerVoiceRef.current;
      // A Qwen3 voice plays as it renders, so the first words don't wait out the whole clip;
      // the deadline below then bounds the wait for the first audio, not the whole render.
      const streams = streamReady() && isQwenVoice(voice) && !fx.pitch && !fx.chorus && !fx.robot;
      let streamed: StreamedClip | null = null;
      const render: Promise<Blob | StreamedClip> = streams
        ? (() => {
            // The owner's settings ride along as on the whole-clip path, so the box's defaults
            // never stand in for them, and a Kokoro stand-in still reads at their speed.
            const clip = api.brainTtsStream(
              voice,
              item.text,
              item.first ? undefined : 0,
              fx.speed * (paceRef.current.speed ?? 1),
              paceRef.current.trail,
              { pitch: fx.pitch, chorus: fx.chorus, robot: fx.robot },
            );
            streamed = clip;
            return clip.ready.then(
              () => clip,
              (e: unknown) => {
                clip.stop();
                throw e;
              },
            );
          })()
        : api.brainTts(
            voice,
            item.text,
            item.first ? undefined : 0,
            fx.speed * (paceRef.current.speed ?? 1),
            paceRef.current.trail,
            { pitch: fx.pitch, chorus: fx.chorus, robot: fx.robot },
          );
      // A render that never answers (the box busy, a dropped tunnel) held the whole queue:
      // every later sentence waited behind it in silence. Past the deadline it counts as a
      // failed render, so the turn carries on in the device's voice.
      let timer: ReturnType<typeof setTimeout> | undefined;
      const deadline = new Promise<never>((_, reject) => {
        timer = setTimeout(() => reject(new Error("tts render timed out")), RENDER_TIMEOUT_MS);
      });
      item.blobP = Promise.race([render, deadline])
        .catch((e: unknown) => {
          streamed?.stop();
          throw e;
        })
        .finally(() => clearTimeout(timer));
    }
    return item.blobP;
  }, []);

  // Drain the piper FIFO with a small PREFETCH window: while the head clip plays, the next
  // clip is already rendering, so playback is gapless (render overlaps playback instead of
  // the old fetch→play→fetch serial gap). Tied to the gen that started it, so a stop()/switch
  // abandons it; only one pump runs per gen.
  const PREFETCH = 2;
  const pumpPiper = useCallback(() => {
    const myGen = genRef.current;
    if (piperRunningGenRef.current === myGen) return;
    piperRunningGenRef.current = myGen;
    const run = async () => {
      while (genRef.current === myGen && piperFifoRef.current.length) {
        const item = piperFifoRef.current[0] as PiperClip;
        let blob: Blob | StreamedClip;
        try {
          blob = await fetchClip(item); // usually already resolving — prefetched last round
        } catch {
          const held = pausedRef.current;
          if (held?.gen === myGen) {
            // The box failed while paused: don't start talking natively behind a paused
            // player. Drop the run so Play resumes it from this unit instead.
            pausedRef.current = null;
            held.release();
            dropClips(piperFifoRef.current.splice(0));
            queueRef.current = { key: "", pending: 0, finalized: false };
          } else if (genRef.current === myGen) piperFallback();
          break;
        }
        while (pausedRef.current?.gen === myGen) await pausedRef.current.wait;
        if (genRef.current !== myGen) break;
        // Start playback, then — WHILE it plays — kick off renders for the next PREFETCH-1
        // clips (now enqueued), so the next clip is ready the instant this one ends (gapless).
        // Rejections on the look-ahead are swallowed; the head's await handles the real one.
        const playing = playAudio(blob);
        for (const it of piperFifoRef.current.slice(1, PREFETCH)) fetchClip(it).catch(() => {});
        await playing;
        if (genRef.current !== myGen) break;
        piperFifoRef.current.shift();
        settle(item.key);
      }
      if (piperRunningGenRef.current === myGen) piperRunningGenRef.current = null;
    };
    void run();
  }, [playAudio, piperFallback, settle, fetchClip]);

  // Enqueue one chunk for `key` on the active engine: a piper clip (fetched + played in
  // order) or a native utterance (the browser serializes these). Either way its end
  // settles the queue.
  const speakChunk = useCallback(
    (key: string, text: string) => {
      queueRef.current.pending += 1;
      if (usePiper()) {
        piperFifoRef.current.push({ key, text, first: piperClipCountRef.current === 0 });
        piperClipCountRef.current += 1;
        pumpPiper();
      } else if (canSpeakNative()) {
        const utt = newUtterance(text);
        const g = genRef.current;
        utt.onend = () => settleGen(g, key);
        utt.onerror = () => settleGen(g, key);
        window.speechSynthesis.speak(utt);
      } else {
        settle(key); // nothing can voice — keep the accounting balanced
      }
    },
    [pumpPiper, settle, settleGen, usePiper, newUtterance],
  );

  // Tear down whatever's playing (both engines) and reset the piper state.
  const teardown = useCallback(() => {
    genRef.current += 1; // supersede any in-flight piper fetch/clip
    pausedRef.current?.release();
    pausedRef.current = null;
    piperResolveRef.current?.(); // unstick the current clip's await
    const audio = audioRef.current;
    audioRef.current = null;
    if (audio) {
      try {
        audio.pause();
      } catch {
        /* already torn down */
      }
    }
    dropClips(piperFifoRef.current.splice(0));
    piperClipCountRef.current = 0;
    piperFailedRef.current = false;
    manualRef.current = false;
    if (canSpeakNative()) {
      try {
        window.speechSynthesis.cancel();
      } catch {
        /* speech engine unavailable — nothing to cancel */
      }
    }
  }, []);

  const stop = useCallback(() => {
    // Detach the queue first: an engine that fires end/error synchronously inside cancel()
    // mustn't count the canceled units as spoken (a resume skips by that count).
    queueRef.current = { key: "", pending: 0, finalized: false };
    teardown();
    feedKeyRef.current = null;
    spokenLenRef.current = 0;
    setPlay(null);
  }, [teardown, setPlay]);

  // Start a fresh queue for `key`: cut off whatever's playing (any prior turn — manual or
  // auto), reset the cursor, and mark the turn playing.
  const beginQueue = useCallback(
    (key: string) => {
      queueRef.current = { key: "", pending: 0, finalized: false };
      teardown();
      queueRef.current = { key, pending: 0, finalized: false };
      playlistRef.current = null;
      spokenLenRef.current = 0;
      feedKeyRef.current = key;
      setPlay(key);
    },
    [teardown, setPlay],
  );

  // `toggle` hands a live turn to `feed`, which is declared after it.
  const feedRef = useRef<ReadAloud["feed"]>(() => {});
  const toggle = useCallback(
    (key: string, markdown: string, live?: number) => {
      if (!canVoice()) return;
      // A tap: the one moment a phone lets Web Audio start. Only a voice that streams needs it.
      if (isQwenVoice(answerVoiceRef.current)) primeStream();
      // Tapping the turn already playing pauses it — and suppresses it so auto-play
      // won't pick it back up if it's still streaming.
      if (playingRef.current === key) {
        suppressedRef.current.add(key);
        // A story run still on piper pauses in place so it can resume mid-clip; anything
        // else stops, and a story run resumes from its last unfinished unit.
        const pl = playlistRef.current;
        if (pl?.key === key && piperFifoRef.current.length) {
          let release = () => {};
          const wait = new Promise<void>((r) => {
            release = r;
          });
          pausedRef.current = { key, gen: genRef.current, wait, release };
          audioRef.current?.pause();
          setPlay(null);
          return;
        }
        stop();
        return;
      }
      // A tap on a turn still being written: take it over as a fed stream, so it reads what
      // is there now and the host's `feed` carries on with each sentence that lands.
      if (live !== undefined) {
        suppressedRef.current.delete(key);
        beginQueue(key);
        feedRef.current(key, markdown, false, live);
        return;
      }
      // The whole turn is known — normalize + split it into speakable clips (flush), for the
      // engine that renders the chosen voice (a Kokoro voice normalizes on Kokoro's profile).
      const speakEngine = engineForVoice(answerVoiceRef.current);
      const { chunks } = chunkStream(markdown, true, speakEngine);
      if (!chunks.length) return;
      paceRef.current = paceFor(markdown); // whole turn known — classify it
      suppressedRef.current.delete(key);
      try {
        beginQueue(key); // clears manualRef, so set it after
        manualRef.current = true;
        queueRef.current.finalized = true; // the whole turn is known — done when it drains
        // Native speaks the whole turn as one utterance; piper renders sentence-sized
        // clips (bounded < the server's /tts cap) and plays them back-to-back.
        if (usePiper()) {
          for (const c of chunks) speakChunk(key, c);
        } else {
          speakChunk(key, speakable(markdown, speakEngine));
        }
      } catch {
        stop();
      }
    },
    [beginQueue, speakChunk, stop, usePiper, canVoice, setPlay],
  );

  const playSections = useCallback(
    (key: string, sections: string[], start: number, resume = false) => {
      if (!canVoice()) return;
      if (isQwenVoice(answerVoiceRef.current)) primeStream();
      const prev = playlistRef.current?.key === key ? playlistRef.current : null;
      const atStart = prev !== null && playlistProgress(prev).section === start;
      const paused = pausedRef.current;
      if (resume && atStart && paused?.key === key && paused.gen === genRef.current) {
        pausedRef.current = null;
        paused.release();
        suppressedRef.current.delete(key);
        setPlay(key);
        const audio = audioRef.current;
        if (audio) void audio.play().catch(() => piperResolveRef.current?.());
        return;
      }
      // Both engines speak sentence-sized units, so a resume from the unit level (native, or
      // a piper run whose held clip was torn down) loses at most the sentence it paused in.
      const speakEngine = engineForVoice(answerVoiceRef.current);
      const units: { section: number; text: string }[] = [];
      for (let i = Math.max(0, start); i < sections.length; i++) {
        for (const c of chunkStream(sections[i] ?? "", true, speakEngine).chunks)
          units.push({ section: i, text: c });
      }
      if (!units.length) return;
      const skip =
        resume && atStart && prev
          ? Math.min(
              units.length - 1,
              prev.unitSection.slice(0, prev.done).filter((s) => s === start).length,
            )
          : 0;
      paceRef.current = paceFor(sections.join("\n\n"));
      suppressedRef.current.delete(key);
      try {
        beginQueue(key);
        manualRef.current = true;
        queueRef.current.finalized = true;
        const pl = { key, unitSection: units.map((u) => u.section), done: skip };
        playlistRef.current = pl;
        setProgress(playlistProgress(pl));
        for (const u of units.slice(skip)) speakChunk(key, u.text);
      } catch {
        stop();
      }
    },
    [beginQueue, speakChunk, stop, canVoice, setPlay],
  );

  const feed = useCallback(
    (key: string, textSoFar: string, done: boolean, sealed = 0) => {
      if (!canVoice()) return;
      if (suppressedRef.current.has(key)) return;
      if (feedKeyRef.current !== key) {
        if (done) return; // never auto-start an already-settled turn
        // A new agent turn is streaming — cut off whatever's speaking (a prior auto turn
        // OR a manual playback) and take it over. beginQueue cancels + clears manualRef,
        // so the next turn always wins over the old stream.
        beginQueue(key);
      } else if (manualRef.current) {
        return; // this turn is under manual playback — don't double-feed it
      }
      // Reclassify on the text so far — the profile stabilizes as the answer streams in, and any
      // not-yet-rendered clip picks up the settled pace.
      paceRef.current = paceFor(textSoFar);
      // chunkStream works on the RAW markdown from a raw-space cursor: it extracts only
      // COMPLETE units (a whole sentence / table / code block), normalizes each with
      // speakable(), and reports how many raw chars it consumed — stable across deltas, so
      // a half-received table or a mid-token "." never speaks early.
      // The answer can shrink under the cursor (a tool round's leaked analysis moved back into
      // the thinking): never let the cursor sit past it, or the next stretch would be skipped.
      spokenLenRef.current = Math.min(spokenLenRef.current, textSoFar.length);
      const engine = engineForVoice(answerVoiceRef.current);
      // A stretch the model has stopped writing (a tool call or more thinking came next) is
      // complete even if it ends on "…a while):" or a bare full stop with nothing after it:
      // flush it now. Otherwise it would wait out every tool run until the next stretch, then
      // glue onto that stretch's first sentence.
      const seal = Math.min(sealed, textSoFar.length);
      const units: string[] = [];
      if (seal > spokenLenRef.current) {
        units.push(
          ...chunkStream(textSoFar.slice(spokenLenRef.current, seal), true, engine).chunks,
        );
        spokenLenRef.current = seal;
      }
      const { chunks, consumed } = chunkStream(textSoFar.slice(spokenLenRef.current), done, engine);
      units.push(...chunks);
      try {
        for (const c of units) speakChunk(key, c);
      } catch {
        stop();
        return;
      }
      spokenLenRef.current += consumed;
      if (done) {
        queueRef.current.finalized = true;
        // Nothing left in the queue (e.g. a done with no new text) — clear now.
        if (queueRef.current.pending === 0 && playingRef.current === key) {
          feedKeyRef.current = null;
          setPlay(null);
        }
      }
    },
    [beginQueue, speakChunk, stop, setPlay, canVoice],
  );

  feedRef.current = feed;

  const autoPlayRef = useRef(autoPlay);
  autoPlayRef.current = autoPlay;
  const toggleAutoPlay = useCallback(() => {
    writeAutoPlay(!autoPlayRef.current);
  }, []);

  // Native covers any device that can speak; piper covers a device that can play audio
  // and a box that has voices. Either path being possible makes read-aloud available.
  const available = on && (canSpeakNative() || (engine === "piper" && hasVoices && canPlayPiper()));
  // Disabling the whole feature stops any in-flight speech immediately.
  useEffect(() => {
    if (!available) stop();
  }, [available, stop]);
  // Leaving the surface (unmount) stops speech too — "off mid-stream stops it".
  useEffect(() => stop, [stop]);

  return {
    available,
    playing,
    autoPlay,
    toggle,
    toggleAutoPlay,
    feed,
    stop,
    playSections,
    progress,
  };
}

// The story the next unfinished chunk belongs to, and the share of that story's chunks
// already spoken. Once everything has played it pins to the last story, fully done.
function playlistProgress(pl: {
  key: string;
  unitSection: number[];
  done: number;
}): ReadAloudProgress {
  const total = pl.unitSection.length;
  const at = Math.min(pl.done, total - 1);
  const section = pl.unitSection[at] ?? 0;
  const inSection = pl.unitSection.filter((s) => s === section).length;
  const doneInSection = pl.unitSection.slice(0, pl.done).filter((s) => s === section).length;
  return { key: pl.key, section, fraction: inSection ? doneInSection / inSection : 1 };
}
