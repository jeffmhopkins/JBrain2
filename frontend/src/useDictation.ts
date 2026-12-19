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
}

interface Slot {
  phrase: Phrase;
  text: string | null;
  /** Heard while listening was on; a phrase finished by Stop is text only. */
  live: boolean;
}

// A command is cancelled by speech that lasts at least this long, not by a cough or a bump.
const CANCEL_VOICED_MS = 200;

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
    teardown.current?.();
    teardown.current = null;
    cutter.current = null;
    clearPending();
    setState("off");
    setLevel(0);
    // The words said just before Stop are still wanted; only their commands are not.
    const last = c?.flush();
    if (last) hear(last, false);
  }, [clearPending, setState]);

  function drain() {
    while (queue.current.length > 0 && queue.current[0]?.text !== null) {
      const slot = queue.current.shift() as Slot;
      const text = slot.text ?? "";
      const heard = interpret(text, slot.phrase, slot.live ? stateRef.current : "listening");
      if (heard.kind === "text") hand.current.onText(heard.text);
      else if (heard.kind === "command" && slot.live && cutter.current) act(heard.command, slot);
    }
  }

  function act(command: Command, slot: Slot) {
    if (command === "pause") {
      clearPending();
      setState("paused");
    } else if (command === "resume") {
      setState("listening");
    } else if (command === "stop") {
      stop();
    } else {
      const c = cutter.current;
      // Already talking again since the word: that was not a command after all.
      if (!c || c.lastVoiceMs > slot.phrase.endMs + 40) return;
      const fireAt = slot.phrase.endMs + COMMAND_QUIET_MS;
      armId.current += 1;
      pendingRef.current = { command, after: slot.phrase.endMs, fireAt };
      setPendingRaw({ command, id: armId.current, ms: Math.max(0, fireAt - c.nowMs) });
    }
  }

  function hear(phrase: Phrase, live: boolean) {
    if (!worthHearing(phrase, live ? stateRef.current : "listening")) return;
    const slot: Slot = { phrase, text: null, live };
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

  function tick() {
    const c = cutter.current;
    if (!c) return;
    const p = pendingRef.current;
    if (p) {
      if (c.speakingForMs >= CANCEL_VOICED_MS || c.lastVoiceMs > p.after + 40) {
        clearPending();
      } else if (c.nowMs >= p.fireAt) {
        clearPending();
        hand.current.onCommand(p.command);
      }
    }
    if (c.nowMs - c.lastVoiceMs > IDLE_OFF_MS) stop();
  }

  // biome-ignore lint/correctness/useExhaustiveDependencies: hear and tick read only refs
  const start = useCallback(() => {
    if (!supported || cutter.current) return;
    setError("");
    const Ctx = audioCtor() as Ctor;
    void navigator.mediaDevices
      .getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      })
      .then((stream) => {
        const ctx = new Ctx();
        const source = ctx.createMediaStreamSource(stream);
        const tap = ctx.createScriptProcessor(4096, 1, 1);
        const down = new Downsampler(ctx.sampleRate);
        const c = new PhraseCutter(0);
        cutter.current = c;
        tap.onaudioprocess = (ev) => {
          if (cutter.current !== c) return;
          for (const phrase of c.push(down.push(ev.inputBuffer.getChannelData(0)))) {
            hear(phrase, true);
          }
          setLevel(Math.round(c.level * 20) / 20);
          tick();
        };
        source.connect(tap);
        // A processor that reaches no destination is never run by Chrome; its output is silence.
        tap.connect(ctx.destination);
        teardown.current = () => {
          tap.onaudioprocess = null;
          source.disconnect();
          tap.disconnect();
          for (const t of stream.getTracks()) t.stop();
          void ctx.close();
        };
        setState("listening");
      })
      .catch(() => {
        setError("Microphone blocked — allow it in the browser to dictate");
        setState("off");
      });
  }, [supported, setState]);

  const resume = useCallback(() => {
    if (stateRef.current === "paused") setState("listening");
  }, [setState]);

  // Unmounting the composer must never leave the microphone on.
  useEffect(
    () => () => {
      teardown.current?.();
      teardown.current = null;
      cutter.current = null;
    },
    [],
  );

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
