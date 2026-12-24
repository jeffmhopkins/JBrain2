/** The record sheet of the Voices tab (binding mock docs/mocks/voice-id/a-record-sheet.html):
 *  three short lines read aloud into this phone, each with a live level meter while it
 *  listens, a tick once caught and Again to redo it, then Save. It teaches a new person
 *  (*Add a person*), adds three more lines to a voice, or starts a voice over.
 *
 *  The lines go up on Save, one sample each, not as they are caught: Again on a line already
 *  sent would leave its first take behind, and a box sample can't be taken back one at a
 *  time. A line the box refuses (too short, or no voiceprints just now) shows the box's words
 *  on that line and asks for it again; the lines it took stay saved. */
import { useEffect, useRef, useState } from "react";
import { ApiError, type GrowbotVoice, api } from "../api/client";
import {
  type LineRecorder,
  type LineTake,
  type StartLine,
  lineSupported,
  startLine,
} from "../voiceLine";
import { Sheet } from "./Sheet";
import { CheckIcon, LockIcon, MicIcon, StopIcon } from "./icons";

export type RecordMode = "add" | "more" | "redo";

export const plural = (n: number, w: string) => `${n} ${w}${n === 1 ? "" : "s"}`;

/** The privacy footnote under the list and in the record sheet (the mock's words). */
export function VoiceKeepNote() {
  return (
    <p className="gb-vo-keep">
      <LockIcon size={15} />
      <span>
        No recording is kept — only the voiceprint, a row of numbers made from it. Voiceprints name
        people, so they stay on the box and every persona shares them.
      </span>
    </p>
  );
}

// The mock's lines, but for the first one's name: every persona shares a voice, and a persona
// can be called anything.
export const LINES = [
  "Hello, it's me. I'm teaching you my voice.",
  "The little robot walked across the kitchen floor.",
  "Seven blue birds sat on the fence to sing.",
] as const;

/** Seconds of speech a line needs before it is caught on its own. */
export const NEED_S = 3.2;
/** Under this the box refuses a line (`SAMPLE_MIN_S`), so it isn't sent. */
export const MIN_S = 1.5;
/** A take stops here whatever it heard, so a mic left listening goes off. */
export const MAX_LINE_MS = 15_000;
const BARS = 28;
// The meter's bars turn steel above this level: a voice, not the room.
const VOICED = 0.15;
const NAME_OK = /^[\p{L}\p{N} '.-]*$/u;

interface Line {
  take: LineTake | null;
  /** On the box already. */
  kept: boolean;
  /** The box's words for a line it refused. */
  error: string;
}

const EMPTY: Line = { take: null, kept: false, error: "" };

/** iOS's smart punctuation types a curly apostrophe for the straight one a name allows. */
export function straightQuotes(s: string): string {
  return s.replace(/[\u2018\u2019]/g, "'");
}

function message(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

interface Props {
  mode: RecordMode;
  /** The voice recorded into; null when adding a person. */
  voice: GrowbotVoice | null;
  record?: StartLine | undefined;
  onClose: () => void;
  onSaved: (v: GrowbotVoice, said: string) => void;
}

export function GrowbotVoiceRecord({ mode, voice, record = startLine, onClose, onSaved }: Props) {
  const [name, setName] = useState(voice?.name ?? "");
  const [nameError, setNameError] = useState("");
  const [lines, setLines] = useState<Line[]>([EMPTY, EMPTY, EMPTY]);
  const [cur, setCur] = useState(0);
  const [on, setOn] = useState(false);
  const [speech, setSpeech] = useState(0);
  const [bars, setBars] = useState<number[]>(() => Array(BARS).fill(0));
  const [micError, setMicError] = useState("");
  const [busy, setBusy] = useState(false);
  const [made, setMade] = useState<string | null>(null);
  const cleared = useRef(false);

  // The audio callback outlives the render it was made in, so it reads these.
  const rec = useRef<LineRecorder | null>(null);
  const starting = useRef<object | null>(null);
  const startedAt = useRef(0);
  // The cap's own clock: a suspended AudioContext sends no chunks for `tick` to check it on.
  const capTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const stopCap = () => {
    if (capTimer.current) clearTimeout(capTimer.current);
    capTimer.current = null;
  };
  const linesRef = useRef(lines);
  linesRef.current = lines;
  const curRef = useRef(cur);
  curRef.current = cur;
  const mounted = useRef(true);

  // Closing the sheet, however it closes, never leaves the mic on.
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      starting.current = null;
      if (capTimer.current) clearTimeout(capTimer.current);
      rec.current?.cancel();
      rec.current = null;
    };
  }, []);

  const canRecord = record !== startLine || lineSupported();
  const nDone = lines.filter((l) => l.take || l.kept).length;
  const nameBad = mode === "add" && !NAME_OK.test(name);
  const ready = nDone === 3 && !on && !busy && (mode !== "add" || (name.trim() && !nameBad));
  const who = voice?.name ?? name.trim();

  function finish() {
    const r = rec.current;
    if (!r) return;
    rec.current = null;
    stopCap();
    const take = r.stop();
    setOn(false);
    setSpeech(0);
    setBars(Array(BARS).fill(0));
    if (take.speech < MIN_S) {
      setMicError(
        `Only ${take.speech.toFixed(1)} s of speech came through — read the whole line, close to the phone.`,
      );
      return;
    }
    const at = curRef.current;
    const next = linesRef.current.map((l, i) => (i === at ? { take, kept: false, error: "" } : l));
    setLines(next);
    const todo = next.findIndex((l) => !l.take && !l.kept);
    if (todo >= 0) setCur(todo);
  }

  function tick(level: number, heard: number) {
    if (!mounted.current) return;
    setBars((b) => [...b.slice(1), level]);
    setSpeech(heard);
    if (heard >= NEED_S || Date.now() - startedAt.current > MAX_LINE_MS) finish();
  }

  function mic() {
    if (rec.current) {
      finish();
      return;
    }
    if (starting.current) return;
    setMicError("");
    const token = {};
    starting.current = token;
    record(tick, () => {
      stopCap();
      rec.current = null;
      setOn(false);
      setMicError("The microphone stopped — tap it to read the line again.");
    })
      .then((r) => {
        // Closed, or tapped again, while the permission prompt was up.
        if (starting.current !== token || !mounted.current) {
          r.cancel();
          return;
        }
        starting.current = null;
        rec.current = r;
        startedAt.current = Date.now();
        capTimer.current = setTimeout(finish, MAX_LINE_MS);
        setSpeech(0);
        setOn(true);
      })
      .catch(() => {
        if (starting.current !== token) return;
        starting.current = null;
        setMicError("Microphone blocked — allow it in the browser to record a voice.");
      });
  }

  function again(i: number) {
    if (rec.current) return;
    setLines((ls) => ls.map((l, j) => (j === i ? EMPTY : l)));
    setCur(i);
    setMicError("");
  }

  async function save() {
    setBusy(true);
    setMicError("");
    setNameError("");
    let id = voice?.id ?? made;
    if (!id) {
      try {
        id = (await api.addGrowbotVoice(name.trim())).id;
        setMade(id);
      } catch (e) {
        setNameError(`${message(e)} Nothing was saved.`);
        setBusy(false);
        return;
      }
    }
    const next = [...linesRef.current];
    let last: GrowbotVoice | null = null;
    for (let i = 0; i < next.length; i++) {
      const l = next[i];
      if (!l?.take || l.kept) continue;
      try {
        last = await api.addGrowbotVoiceSample(id, l.take.wav);
        next[i] = { ...l, kept: true };
      } catch (e) {
        const short = e instanceof ApiError && e.status === 422;
        // A too-short line is read again; any other failure keeps the take for Save to retry,
        // and would refuse the rest too.
        next[i] = { take: short ? null : l.take, kept: false, error: message(e) };
        if (!short) break;
      }
    }
    // A re-record clears the old prints only once all three new lines are kept, so a failed
    // one loses nothing.
    if (mode === "redo" && !cleared.current && next.every((l) => l.kept)) {
      try {
        last = await api.clearGrowbotVoiceSamples(id, next.length);
        cleared.current = true;
      } catch (e) {
        if (mounted.current) {
          setMicError(`The new lines are kept, but the old ones weren't cleared — ${message(e)}`);
          setLines(next);
          setBusy(false);
        }
        return;
      }
    }
    if (!mounted.current) return;
    setLines(next);
    setBusy(false);
    const todo = next.findIndex((l) => !l.kept);
    if (todo < 0 && last) {
      onSaved(last, savedWords(mode, last));
      return;
    }
    const refused = next.findIndex((l) => !l.take && !l.kept);
    if (refused >= 0) setCur(refused);
  }

  function close() {
    // Mid-save the uploads can't be called back, so the sheet stays until they're done.
    if (busy) return;
    // A person added whose lines were all refused is not left behind as an empty voice.
    if (made && !linesRef.current.some((l) => l.kept)) {
      void api.deleteGrowbotVoice(made).catch(() => undefined);
    }
    onClose();
  }

  const title =
    mode === "add"
      ? "Add a person"
      : mode === "more"
        ? `More of ${voice?.name}'s voice`
        : `Re-record ${voice?.name}`;
  const loud = bars[BARS - 1] ?? 0;
  const status = on
    ? speech > 0
      ? `Listening — ${Math.min(speech, NEED_S).toFixed(1)} of ${NEED_S} s`
      : `Listening — read line ${cur + 1}`
    : nDone === 3
      ? "All three lines caught."
      : `Tap the mic, then read line ${cur + 1}`;

  return (
    <Sheet title={title} onClose={close}>
      {mode === "add" && (
        <>
          <label className="gb-field">
            Their name
            <input
              className="input"
              value={name}
              placeholder="e.g. Tamsin"
              maxLength={40}
              autoComplete="off"
              disabled={!!made}
              onChange={(e) => {
                setName(straightQuotes(e.target.value));
                setNameError("");
              }}
            />
          </label>
          {(nameError || nameBad) && (
            <p className="gb-msg bad" role="alert">
              {nameError || "A name can have letters, digits, spaces and ' - . only."}
            </p>
          )}
        </>
      )}
      {mode === "redo" && voice && (
        <p className="gb-hint">
          Three new lines replace the {plural(voice.samples, "sample")} of {voice.name}. Until you
          save, the old ones stay.
        </p>
      )}
      {mode === "more" && voice && (
        <p className="gb-hint">
          Three more lines go with the {plural(voice.samples, "sample")} already kept.
        </p>
      )}
      <p className="gb-vo-lab">
        Hand {mode === "add" ? "them" : who} the phone. Read each line out loud, in an ordinary
        voice.
      </p>
      {LINES.map((text, i) => {
        const l = lines[i] ?? EMPTY;
        const done = !!l.take || l.kept;
        const state = done ? " done" : i === cur && nDone < 3 ? " cur" : "";
        return (
          <div key={text} className={`gb-vo-line${state}`}>
            <span className="gb-vo-n" aria-hidden="true">
              {done ? <CheckIcon size={15} /> : i + 1}
            </span>
            <span className="gb-vo-tx">
              <span className="gb-vo-s">
                <span className="gb-sr-only">
                  {done ? `Line ${i + 1}, caught: ` : `Line ${i + 1}: `}
                </span>
                {text}
              </span>
              {l.take && (
                <span className="gb-vo-m">
                  {l.kept ? "Saved" : "Caught"} · {l.take.speech.toFixed(1)} s of speech
                </span>
              )}
              {l.error && <span className="gb-vo-m bad">{l.error}</span>}
            </span>
            {l.take && !l.kept && !on && !busy && (
              <button
                type="button"
                className="gb-linkbtn inline gb-vo-again"
                aria-label={`Read line ${i + 1} again`}
                onClick={() => again(i)}
              >
                Again
              </button>
            )}
          </div>
        );
      })}
      {canRecord ? (
        <div className="gb-vo-rec">
          <button
            type="button"
            className={`gb-vo-mic${on ? " on" : ""}`}
            aria-label={on ? "Stop" : `Record line ${cur + 1}`}
            disabled={(nDone === 3 && !on) || busy}
            onClick={mic}
          >
            {on ? <StopIcon size={26} /> : <MicIcon size={26} />}
          </button>
          <span className="gb-tx">
            <span
              className={`gb-vo-meter${on ? (loud > VOICED ? " live" : " quiet") : ""}`}
              aria-hidden="true"
            >
              {bars.map((v, i) => (
                // biome-ignore lint/suspicious/noArrayIndexKey: the bars are positions, not items
                <i key={i} style={{ height: `${Math.round(4 + Math.min(1, v) * 30)}px` }} />
              ))}
            </span>
            <output className="gb-t2" aria-live="polite">
              {status}
            </output>
          </span>
        </div>
      ) : (
        <p className="gb-msg bad">
          This browser can't record a voice. Open the app in Chrome or Safari.
        </p>
      )}
      {micError && (
        <p className="gb-msg bad" role="alert">
          {micError}
        </p>
      )}
      <VoiceKeepNote />
      <div className="gb-acts two">
        <button type="button" className="gb-btn" onClick={close} disabled={busy}>
          Cancel
        </button>
        <button
          type="button"
          className="gb-btn primary"
          disabled={!ready}
          onClick={() => void save()}
        >
          {busy ? "Saving…" : "Save voice"}
        </button>
      </div>
    </Sheet>
  );
}

function savedWords(mode: RecordMode, v: GrowbotVoice): string {
  if (mode === "add") {
    return `Every persona knows ${v.name}'s voice now — ${plural(v.samples, "sample")}. The recordings are gone; only the voiceprint stays.`;
  }
  if (mode === "more") return `${v.name}: ${plural(v.samples, "sample")} now.`;
  return `${v.name}'s voice is re-recorded — ${plural(v.samples, "fresh sample")}.`;
}
