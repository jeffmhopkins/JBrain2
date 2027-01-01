/* Hold-to-dictate's microphone: opens it, cuts what it hears into phrases (`dictation.ts`),
 * has the box transcribe each one, and hands the words back to the composer in the order
 * they were said.
 *
 * PAUSED HOLDS NO MIC. Pausing closes the stream and resuming opens a fresh one (owner,
 * 2026-12-25: dictation not active "should also release the microphone"), so the phone's
 * mic-in-use light means words are being written down, never a room merely overheard. Leaving
 * the app pauses it the same way, and coming back finds it still paused: nothing reopens the
 * mic but a tap.
 *
 * WHAT WAS CAPTURED IS STILL WRITTEN DOWN. A tap stops the mic's tracks at once: nothing said
 * after it is heard (owner, 2026-12-25: "I don't want you listening after I turn off the mic").
 * But audio already captured is still on its way through the page's audio graph, the last block
 * of it not yet handed to the cutter; closing the graph with the tracks threw that away, and the
 * last words with it (owner: tapped off "before the transcription comes in", they never
 * showed). So the graph runs on for `DRAIN_BLOCKS` more blocks with the mic already off, hearing only silence
 * after what was captured, and that is written down in the tap's place.
 *
 * IN ORDER, WHICH TAKES A QUEUE. Phrases are transcribed concurrently and a short one can come
 * back before a long one said earlier, so each result waits for every phrase before it.
 *
 * A ScriptProcessor rather than an AudioWorklet: a worklet is a separate module the bundle has
 * to serve and every browser has to load before the first sample, for a tap that needs one
 * 4096-sample chunk at a time and does a few multiplies on it.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api/client";
import {
  type DictationState,
  Downsampler,
  IDLE_OFF_MS,
  type Phrase,
  PhraseCutter,
  afterKept,
  heardLevel,
  recallRoom,
  rememberRoom,
} from "./dictation";
import { getDictationGate } from "./dictationGate";
import { LiveListening, type LiveStream, canStreamUploads } from "./liveDictation";
import { applySpoken } from "./spoken";

export interface Dictation {
  supported: boolean;
  state: DictationState;
  /** A start or resume is waiting on the mic: the button shows listening at once, since the
   *  mic can take a good part of a second to open (owner, 2026-12-29: *"this weird delay"*). */
  opening: boolean;
  /** The mic's level now, 0..1 over the voice's decibel span (`heardLevel`), for the mic's ring. */
  level: number;
  /** Phrases sent to the box and not yet back. */
  writing: number;
  error: string;
  start: () => void;
  stop: () => void;
  pause: () => void;
  resume: () => void;
  /** Resolves once every word said so far is in the box, the phrase still being spoken
   *  included, so a tapped Send carries the last words instead of leaving them for the next. */
  settle: () => Promise<void>;
  dismissError: () => void;
  /** A backspace kept these live words as typed text: their phrase's own words come back
   *  without them, so what was erased stays erased (`typedOverLive`). */
  keepLive: (words: string) => void;
}

interface Handlers {
  onText: (text: string) => void;
  /** The words of the phrase being said, so far, to show until its own words land; "" to show
   *  none. Only from a box whose live engine is chosen, in a browser that can stream. */
  onLive?: (text: string) => boolean | undefined;
}

interface Slot {
  text: string | null;
}

/** A phrase to transcribe, with the stream it went to the box on while it was said, if any. */
interface Heard {
  phrase: Phrase;
  stream?: LiveStream | undefined;
  live?: LiveListening | null | undefined;
}

// No audio for this long means the capture died under us; listening is turned off.
const STALL_MS = 5_000;

/** Blocks the audio graph hands over after the mic is off: the one being filled at the tap and
 *  the one queued behind it, whatever the block's length at this device's sample rate. */
export const DRAIN_BLOCKS = 2;

/** The drain's limit, for a graph that hands over nothing more (a suspended context). */
export const DRAIN_MS = 800;

type Ctor = typeof AudioContext;

function audioCtor(): Ctor | undefined {
  const w = window as unknown as { AudioContext?: Ctor; webkitAudioContext?: Ctor };
  return w.AudioContext ?? w.webkitAudioContext;
}

export function useDictation(handlers: Handlers): Dictation {
  const supported =
    typeof navigator !== "undefined" &&
    !!navigator.mediaDevices?.getUserMedia &&
    typeof window !== "undefined" &&
    !!audioCtor();
  const [state, setStateRaw] = useState<DictationState>("off");
  const [level, setLevel] = useState(0);
  const [writing, setWriting] = useState(0);
  const [error, setError] = useState("");
  const [opening, setOpening] = useState(false);

  const hand = useRef(handlers);
  hand.current = handlers;
  const stateRef = useRef<DictationState>("off");
  const queue = useRef<Slot[]>([]);
  const cutter = useRef<PhraseCutter | null>(null);
  const teardown = useRef<(() => void) | null>(null);
  // Stops the mic and drains what it captured (see the header); set while listening.
  const windDown = useRef<(() => void) | null>(null);
  // Drains still running, cut short (without a word written) only by an unmount.
  const drains = useRef(new Set<() => void>());
  // The start in flight (a token), so a second hold or an unmount during the permission
  // prompt cannot open a second stream or leave one open.
  const starting = useRef<object | null>(null);
  const mounted = useRef(true);
  // Paused has no audio clock to count idle-off on, so a wall-clock timer does.
  const pausedIdle = useRef<ReturnType<typeof setTimeout> | null>(null);
  // `settle` callers, released when the queue next runs dry.
  const settlers = useRef<(() => void)[]>([]);
  // Wall-clock time of the last audio chunk, for the stall watch.
  const lastTick = useRef(0);
  // This listening's phrase streams, taken by their phrase once it ends (`settle` too).
  const takeStream = useRef<(n: number) => Heard["stream"]>(() => undefined);
  const liveNow = useRef<LiveListening | null>(null);
  // The listening whose live words show now.
  const liveShower = useRef<LiveListening | null>(null);
  // Live words a backspace kept in the composer, with the phrase they were the words of.
  const kept = useRef<{ live: LiveListening; n: number; words: string } | null>(null);
  // The phrase whose live words the composer last put up.
  const shownLive = useRef<{ live: LiveListening; n: number | null } | null>(null);

  const setState = useCallback((s: DictationState) => {
    stateRef.current = s;
    setStateRaw(s);
  }, []);

  const clearPausedIdle = useCallback(() => {
    if (pausedIdle.current) clearTimeout(pausedIdle.current);
    pausedIdle.current = null;
  }, []);

  // Releases the microphone, whatever state is shown. An open still waiting on the permission
  // prompt is called off too (`openMic` checks the token).
  const closeMic = useCallback(() => {
    starting.current = null;
    setOpening(false);
    teardown.current?.();
    teardown.current = null;
    windDown.current = null;
    cutter.current = null;
    setLevel(0);
  }, []);

  // Leaves listening: the mic stops now, and what it captured is still written down.
  const letGo = useCallback(() => {
    const wind = windDown.current;
    windDown.current = null;
    teardown.current = null;
    cutter.current = null;
    if (wind) wind();
    else closeMic();
    setLevel(0);
  }, [closeMic]);

  // `hear` and `tick` read only refs and stable setters, so a hook closing over an
  // earlier render's copy behaves the same as the current one.
  const stop = useCallback(() => {
    clearPausedIdle();
    // The words said just before Stop are still wanted.
    if (stateRef.current === "listening") letGo();
    else closeMic();
    setState("off");
  }, [setState, clearPausedIdle, closeMic, letGo]);

  function drain() {
    while (queue.current.length > 0 && queue.current[0]?.text !== null) {
      // Said punctuation ("question mark") becomes the mark, as on JBrain Keyboard.
      const words = applySpoken((queue.current.shift() as Slot).text ?? "");
      if (words) hand.current.onText(words);
    }
    if (queue.current.length === 0) for (const done of settlers.current.splice(0)) done();
  }

  // A place in line for words not yet back, so they land in the order they were said.
  function reserve(): Slot {
    const slot: Slot = { text: null };
    queue.current.push(slot);
    setWriting((n) => n + 1);
    return slot;
  }

  function transcribe({ phrase, stream, live }: Heard): Promise<string> {
    const whole = () =>
      api.dictate(phrase.pcm.buffer as ArrayBuffer).catch((e: unknown) => {
        const status = (e as { status?: number }).status;
        setError(status === 503 ? "The box can't hear right now" : "A phrase didn't come through");
        if (status === 503) stop();
        return "";
      });
    // Streamed while it was said: its words come back on that stream, or, if it failed, the
    // phrase goes again whole. Either way its live words go before its own words land.
    const words = stream ? stream.end().then((t) => (t === null ? whole() : t)) : whole();
    return words
      .then((t) => {
        const k = kept.current;
        if (!k || k.live !== live || k.n !== phrase.n) return t;
        kept.current = null;
        return afterKept(k.words, t);
      })
      .finally(() => live?.landed(phrase.n));
  }

  function fill(slot: Slot, phrases: Heard[]): Promise<void> {
    return Promise.all(phrases.map(transcribe)).then((texts) => {
      slot.text = texts
        .map((t) => t.trim())
        .filter(Boolean)
        .join(" ");
      setWriting((n) => Math.max(0, n - 1));
      drain();
    });
  }

  function hear(phrase: Phrase) {
    void fill(reserve(), [heard(phrase)]);
  }

  function heard(phrase: Phrase): Heard {
    return { phrase, stream: takeStream.current(phrase.n), live: liveNow.current };
  }

  function tick(c: PhraseCutter) {
    lastTick.current = Date.now();
    // Kept as it goes, not at stop: a listening ends by many ways (pause, send, idle, unmount).
    rememberRoom(c.room, lastTick.current);
    if (c.nowMs - c.lastVoiceMs > IDLE_OFF_MS) stop();
  }

  // Paused, with the mic let go. Idle-off is counted from here: a dictation left paused and
  // forgotten still ends by itself.
  // biome-ignore lint/correctness/useExhaustiveDependencies: stop reads only refs
  const goPaused = useCallback(() => {
    letGo();
    setState("paused");
    clearPausedIdle();
    pausedIdle.current = setTimeout(stop, IDLE_OFF_MS);
  }, [setState, letGo, clearPausedIdle]);

  // Opens the mic and goes to listening: the first start, and every resume after a pause.
  // biome-ignore lint/correctness/useExhaustiveDependencies: hear and tick read only refs
  const openMic = useCallback(() => {
    if (!supported || cutter.current || starting.current || !mounted.current) return;
    const Ctx = audioCtor() as Ctor;
    const token = {};
    starting.current = token;
    setOpening(true);
    void navigator.mediaDevices
      .getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      })
      .then((stream) => {
        // Stopped, unmounted or superseded while the permission prompt was up: the stream
        // that arrived anyway is closed at once, never left capturing with no UI over it.
        if (starting.current !== token || !mounted.current) {
          for (const t of stream.getTracks()) t.stop();
          return;
        }
        starting.current = null;
        setOpening(false);
        // The app left the foreground while the prompt was up: a mic opened now would be
        // listening behind the owner's back, so it is let go and dictation waits paused.
        if (document.visibilityState === "hidden") {
          for (const t of stream.getTracks()) t.stop();
          goPaused();
          return;
        }
        let ctx: AudioContext | null = null;
        let source: MediaStreamAudioSourceNode;
        let tap: ScriptProcessorNode;
        try {
          ctx = new Ctx();
          source = ctx.createMediaStreamSource(stream);
          tap = ctx.createScriptProcessor(4096, 1, 1);
        } catch {
          // A browser out of audio contexts (iOS caps them) must not keep the mic it granted.
          for (const t of stream.getTracks()) t.stop();
          void ctx?.close();
          clearPausedIdle();
          setError("The microphone couldn't start");
          setState("off");
          return;
        }
        const down = new Downsampler(ctx.sampleRate);
        const c = new PhraseCutter(0, getDictationGate(), recallRoom());
        cutter.current = c;
        // A listening just stopped keeps its last phrase's words up until they land; by then a new
        // one may be showing its own, which that late "" must not take away.
        const live = canStreamUploads()
          ? new LiveListening((t) => {
              if (t) liveShower.current = live;
              else if (liveShower.current !== live) return;
              // Which phrase the composer shows, for a backspace on it (`keepLive`): not one
              // it passed over (paused, or a keyboard composing).
              if (hand.current.onLive?.(t) && t && live)
                shownLive.current = { live, n: live.shownPhrase };
            })
          : null;
        const open = new Map<number, LiveStream>();
        const take = (n: number) => {
          const s = open.get(n);
          open.delete(n);
          return s;
        };
        if (live) {
          c.live = {
            began: (n) => open.set(n, live.open(n)),
            audio: (n, pcm) => open.get(n)?.push(pcm),
            ended: (n, kept) => {
              if (!kept) take(n)?.cancel();
            },
          };
        }
        takeStream.current = take;
        liveNow.current = live;
        const cancelOpen = () => {
          for (const s of open.values()) s.cancel();
          open.clear();
        };
        // Taken with this listening's streams, for a phrase this listening heard.
        const mine = (phrase: Phrase): Heard => ({ phrase, stream: take(phrase.n), live });
        lastTick.current = Date.now();
        // Set once the mic is off and the graph drains: what it hands over is kept for the tap.
        let draining: Heard[] | null = null;
        let drainedBlocks = 0;
        let drainDone: (() => void) | null = null;
        tap.onaudioprocess = (ev) => {
          const phrases = c.push(down.push(ev.inputBuffer.getChannelData(0)));
          if (draining) {
            draining.push(...phrases.map(mine));
            if (++drainedBlocks >= DRAIN_BLOCKS) drainDone?.();
            return;
          }
          if (cutter.current !== c) return;
          for (const phrase of phrases) void fill(reserve(), [mine(phrase)]);
          setLevel(Math.round(heardLevel(c.level) * 20) / 20);
          tick(c);
        };
        source.connect(tap);
        // A processor that reaches no destination is never run by Chrome; its output is silence.
        tap.connect(ctx.destination);
        // The context is made after the gesture, past a promise, so a browser may start it
        // suspended; and a mic another app takes, or a permission revoked, ends the track.
        void ctx.resume?.();
        for (const t of stream.getTracks()) {
          t.addEventListener?.("ended", () => {
            // A track ending while it drains is past listening already; stopping now would end
            // a resume, or turn a pause off.
            if (draining) return;
            setError("The microphone stopped");
            stop();
          });
        }
        // The audio clock drives every timer here, so if it stops (a suspended context, a
        // dead track) nothing would ever turn the mic off: this wall-clock check does.
        const watch = setInterval(() => {
          if (Date.now() - lastTick.current > STALL_MS) {
            setError("The microphone stopped");
            stop();
          }
        }, 1_000);
        const close = () => {
          clearInterval(watch);
          tap.onaudioprocess = null;
          source.disconnect();
          tap.disconnect();
          for (const t of stream.getTracks()) t.stop();
          void ctx?.close();
          live?.close();
          if (liveNow.current === live) {
            liveNow.current = null;
            takeStream.current = () => undefined;
          }
        };
        teardown.current = () => {
          close();
          cancelOpen();
        };
        windDown.current = () => {
          const caught: Heard[] = [];
          draining = caught;
          clearInterval(watch);
          for (const t of stream.getTracks()) t.stop();
          const slot = reserve();
          const kill = () => {
            clearTimeout(timer);
            close();
            cancelOpen();
            // Taken by the drain already, so not among the open ones: let go of them too.
            for (const h of caught) h.stream?.cancel();
          };
          const done = () => {
            drainDone = null;
            clearTimeout(timer);
            drains.current.delete(kill);
            const last = c.flush();
            if (last) caught.push(mine(last));
            close();
            void fill(slot, caught);
          };
          // Counted in blocks, not time: a 4096-sample block is 256 ms at a headset's 16 kHz.
          drainDone = done;
          const timer = setTimeout(done, DRAIN_MS);
          drains.current.add(kill);
        };
        clearPausedIdle();
        setState("listening");
      })
      .catch(() => {
        if (starting.current !== token) return;
        starting.current = null;
        setOpening(false);
        clearPausedIdle();
        setError("Microphone blocked — allow it in the browser to dictate");
        setState("off");
      });
  }, [supported, setState, clearPausedIdle, goPaused]);

  const start = useCallback(() => {
    if (stateRef.current !== "off") return;
    setError("");
    openMic();
  }, [openMic]);

  const pause = useCallback(() => {
    // A tap on the mic while it is still opening calls the open off; nothing was heard yet.
    if (starting.current) {
      closeMic();
      return;
    }
    if (stateRef.current !== "listening") return;
    // The words said just before the tap are still wanted, though their phrase has not
    // closed yet: the drain writes them down.
    goPaused();
  }, [goPaused, closeMic]);

  // Stays paused until the fresh stream arrives, so the strip never claims to listen early.
  const resume = useCallback(() => {
    if (stateRef.current !== "paused") return;
    openMic();
  }, [openMic]);

  // Leaving the app (another app in front, the screen locked) pauses dictation, which lets the
  // mic go; a resume still at the permission prompt is caught in `openMic` when it lands.
  // Nothing happens on the way back, so the mic never reopens by itself.
  useEffect(() => {
    const onVisibility = () => {
      if (document.visibilityState === "hidden" && stateRef.current === "listening") goPaused();
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => document.removeEventListener("visibilitychange", onVisibility);
  }, [goPaused]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: hear reads only refs
  const settle = useCallback(() => {
    const c = cutter.current;
    const last = stateRef.current === "listening" ? c?.flush() : null;
    if (last) hear(last);
    if (queue.current.length === 0) return Promise.resolve();
    return new Promise<void>((done) => {
      settlers.current.push(done);
    });
  }, []);

  // An error shown while listening goes after a few seconds; with the mic off it stays until
  // dismissed or the next start, since nothing else would say why listening ended.
  useEffect(() => {
    if (!error || state === "off") return;
    const t = setTimeout(() => setError(""), 6_000);
    return () => clearTimeout(t);
  }, [error, state]);

  // Unmounting the composer must never leave the microphone on.
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      if (pausedIdle.current) clearTimeout(pausedIdle.current);
      starting.current = null;
      teardown.current?.();
      teardown.current = null;
      windDown.current = null;
      cutter.current = null;
      for (const kill of drains.current) kill();
      drains.current.clear();
      // A drain cut short never fills its slot, so a Send waiting on it is let go.
      for (const done of settlers.current.splice(0)) done();
    };
  }, []);

  return {
    supported,
    state,
    opening,
    level,
    writing,
    error,
    start,
    stop,
    pause,
    resume,
    settle,
    dismissError: () => setError(""),
    keepLive: (words) => {
      const shown = shownLive.current;
      if (shown && shown.n !== null) kept.current = { live: shown.live, n: shown.n, words };
    },
  };
}
