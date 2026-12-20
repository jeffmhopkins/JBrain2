/* Hold-to-dictate's microphone: opens it, cuts what it hears into phrases (`dictation.ts`),
 * has the box transcribe each one, and hands the words and the spoken commands back to the
 * composer in the order they were said.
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
  COMMAND_QUIET_MS,
  type Command,
  type DictationState,
  Downsampler,
  IDLE_OFF_MS,
  type Phrase,
  PhraseCutter,
  interpret,
  worthHearing,
} from "./dictation";

export interface PendingCommand {
  command: "send" | "clear";
  /** Distinct per arm, so a re-armed bar restarts its countdown. */
  id: number;
  /** How long until it fires, from when it armed. */
  ms: number;
}

export interface Dictation {
  supported: boolean;
  state: DictationState;
  /** The mic's level now, 0..1, for the meter. */
  level: number;
  /** Phrases sent to the box and not yet back. */
  writing: number;
  pending: PendingCommand | null;
  error: string;
  start: () => void;
  stop: () => void;
  resume: () => void;
  cancelPending: () => void;
  dismissError: () => void;
}

interface Handlers {
  onText: (text: string) => void;
  onCommand: (command: Command) => void;
  /** False when a spoken "send" would send nothing, so it is not counted down at all. */
  canSend?: () => boolean;
}

interface Slot {
  phrase: Phrase;
  text: string | null;
  /** Heard while listening was on; a phrase finished by Stop is text only. */
  live: boolean;
  /** The listening session it was heard in. */
  cutter: PhraseCutter;
  pausedWhenHeard: boolean;
  /** Short enough to be "resume" (see `worthHearing`). */
  couldResume: boolean;
}

// An armed command is called off by speech that lasts at least this long, or by any phrase
// that closes (120 ms of voice, `PhraseCutter`'s floor for a word): a bump does not cancel
// it, but a word, or a cough long enough to pass for one, does.
const CANCEL_VOICED_MS = 200;

// No audio for this long means the capture died under us; listening is turned off.
const STALL_MS = 5_000;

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
  const [pending, setPendingRaw] = useState<PendingCommand | null>(null);
  const [error, setError] = useState("");

  const hand = useRef(handlers);
  hand.current = handlers;
  const stateRef = useRef<DictationState>("off");
  const pendingRef = useRef<{ command: "send" | "clear"; after: number; fireAt: number } | null>(
    null,
  );
  const armId = useRef(0);
  const queue = useRef<Slot[]>([]);
  const cutter = useRef<PhraseCutter | null>(null);
  const teardown = useRef<(() => void) | null>(null);
  // The start in flight (a token), so a second hold or an unmount during the permission
  // prompt cannot open a second stream or leave one open.
  const starting = useRef<object | null>(null);
  const mounted = useRef(true);
  // Audio time of the last resume, for `stateFor`, and of the last pause, for idle-off.
  const resumedAt = useRef(0);
  const pausedAt = useRef(0);
  // Wall-clock time of the last audio chunk, for the stall watch.
  const lastTick = useRef(0);

  const setState = useCallback((s: DictationState) => {
    stateRef.current = s;
    setStateRaw(s);
  }, []);

  const clearPending = useCallback(() => {
    pendingRef.current = null;
    setPendingRaw(null);
  }, []);

  // `hear`, `tick` and `act` read only refs and stable setters, so a hook closing over an
  // earlier render's copy behaves the same as the current one.
  const stop = useCallback(() => {
    const c = cutter.current;
    // A start still waiting on the permission prompt is called off too (`start` checks it).
    starting.current = null;
    teardown.current?.();
    teardown.current = null;
    cutter.current = null;
    clearPending();
    setState("off");
    setLevel(0);
    // The words said just before Stop are still wanted; only their commands are not.
    const last = c?.flush();
    if (last && c) hear(last, c, false);
  }, [clearPending, setState]);

  /** The state a phrase is read in. Paused if listening is paused now, or the phrase was heard
   *  while paused and began before the resume: a room phrase in flight across a tapped Resume
   *  stays out, while words begun after a spoken "resume" are kept. */
  function stateFor(slot: Slot): DictationState {
    if (!slot.live) return "listening";
    if (stateRef.current === "paused") return "paused";
    return slot.pausedWhenHeard && slot.phrase.startMs < resumedAt.current ? "paused" : "listening";
  }

  function drain() {
    while (queue.current.length > 0 && queue.current[0]?.text !== null) {
      const slot = queue.current.shift() as Slot;
      const heard = interpret(slot.text ?? "", slot.phrase, stateFor(slot));
      if (heard.kind === "text") hand.current.onText(heard.text);
      // Only a command from THIS listening session: a slot outlives a Stop, and a stale
      // "send" from the last one must not act on the clock of a new one.
      else if (heard.kind === "command" && slot.live && cutter.current === slot.cutter) {
        act(heard.command, slot);
      }
    }
  }

  function act(command: Command, slot: Slot) {
    const c = slot.cutter;
    if (command === "pause") {
      clearPending();
      pausedAt.current = c.nowMs;
      setState("paused");
    } else if (command === "resume") {
      resumedAt.current = slot.phrase.endMs;
      setState("listening");
    } else if (command === "stop") {
      stop();
    } else {
      if (command === "send" && hand.current.canSend?.() === false) return;
      // Already talking again since the word: that was not a command after all.
      if (c.speakingForMs >= CANCEL_VOICED_MS || c.lastEndMs > slot.phrase.endMs) return;
      const fireAt = slot.phrase.endMs + COMMAND_QUIET_MS;
      armId.current += 1;
      pendingRef.current = { command, after: slot.phrase.endMs, fireAt };
      setPendingRaw({ command, id: armId.current, ms: Math.max(0, fireAt - c.nowMs) });
    }
  }

  function hear(phrase: Phrase, c: PhraseCutter, live: boolean) {
    // While a phrase heard paused is still out at the box it may be "resume", and the long
    // phrase after it is then wanted: it is sent, and `stateFor` drops it if it was not.
    // Only a SHORT paused phrase can be "resume", so only one of those opens the door; else
    // each bypassed phrase would open it for the next, and a talking room would all be sent.
    const maybeResuming = queue.current.some((q) => q.pausedWhenHeard && q.couldResume);
    const worth = worthHearing(phrase, live ? stateRef.current : "listening");
    if (!maybeResuming && !worth) return;
    const slot: Slot = {
      phrase,
      text: null,
      live,
      cutter: c,
      pausedWhenHeard: live && stateRef.current === "paused",
      couldResume: worth,
    };
    queue.current.push(slot);
    setWriting((n) => n + 1);
    api
      .dictate(phrase.pcm.buffer as ArrayBuffer)
      .then((text) => {
        slot.text = text;
      })
      .catch((e: unknown) => {
        slot.text = "";
        const status = (e as { status?: number }).status;
        setError(status === 503 ? "The box can't hear right now" : "A phrase didn't come through");
        if (status === 503) stop();
      })
      .finally(() => {
        setWriting((n) => Math.max(0, n - 1));
        drain();
      });
  }

  function tick(c: PhraseCutter) {
    lastTick.current = Date.now();
    const p = pendingRef.current;
    if (p) {
      if (c.speakingForMs >= CANCEL_VOICED_MS || c.lastEndMs > p.after) {
        clearPending();
      } else if (c.nowMs >= p.fireAt) {
        clearPending();
        hand.current.onCommand(p.command);
      }
    }
    // Paused counts from the pause, not the last voice: a room that keeps talking would
    // otherwise keep a paused mic on for ever.
    const since = stateRef.current === "paused" ? pausedAt.current : c.lastVoiceMs;
    if (c.nowMs - since > IDLE_OFF_MS) stop();
  }

  // biome-ignore lint/correctness/useExhaustiveDependencies: hear and tick read only refs
  const start = useCallback(() => {
    if (!supported || cutter.current || starting.current || !mounted.current) return;
    setError("");
    const Ctx = audioCtor() as Ctor;
    const token = {};
    starting.current = token;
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
          setError("The microphone couldn't start");
          setState("off");
          return;
        }
        const down = new Downsampler(ctx.sampleRate);
        const c = new PhraseCutter(0);
        cutter.current = c;
        resumedAt.current = 0;
        lastTick.current = Date.now();
        tap.onaudioprocess = (ev) => {
          if (cutter.current !== c) return;
          for (const phrase of c.push(down.push(ev.inputBuffer.getChannelData(0)))) {
            hear(phrase, c, true);
          }
          setLevel(Math.round(c.level * 20) / 20);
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
        teardown.current = () => {
          clearInterval(watch);
          tap.onaudioprocess = null;
          source.disconnect();
          tap.disconnect();
          for (const t of stream.getTracks()) t.stop();
          void ctx?.close();
        };
        setState("listening");
      })
      .catch(() => {
        if (starting.current !== token) return;
        starting.current = null;
        setError("Microphone blocked — allow it in the browser to dictate");
        setState("off");
      });
  }, [supported, setState]);

  const resume = useCallback(() => {
    if (stateRef.current !== "paused") return;
    pausedAt.current = 0;
    resumedAt.current = cutter.current?.nowMs ?? 0;
    setState("listening");
  }, [setState]);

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
      starting.current = null;
      teardown.current?.();
      teardown.current = null;
      cutter.current = null;
    };
  }, []);

  return {
    supported,
    state,
    level,
    writing,
    pending,
    error,
    start,
    stop,
    resume,
    cancelPending: clearPending,
    dismissError: () => setError(""),
  };
}
