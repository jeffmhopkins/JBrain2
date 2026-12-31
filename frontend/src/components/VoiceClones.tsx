/** Settings → Voice → Your voices (binding mock docs/mocks/voice-cloning/vc-a-sheet.html): the
 *  owner's voices cloned from a recording, for Qwen3-TTS Base. Each is a row with play, Rename
 *  and a two-tap delete; Add a voice opens a sheet to record the script (or upload a clip), fix
 *  what the box heard, name it and save, or, with the voice designer installed, describe a voice
 *  and keep the sample VoiceDesign makes of it. The box keeps the clip and its words; a read-aloud in
 *  that voice sends both to the speech service. */
import { useEffect, useRef, useState } from "react";
import { type VoiceClone, api } from "../api/client";
import {
  CLONE_RATE,
  type LineRecorder,
  type StartLine,
  lineSupported,
  startCloneLine,
  takeToWav,
} from "../voiceLine";
import { designReady } from "../voices";
import { AddRow, ItemList, ItemRow } from "./SettingsControls";
import { Sheet } from "./Sheet";
import { MicIcon, StopIcon } from "./icons";

// About 20 seconds read aloud, with a question and an exclamation: Base copies a voice more
// closely from more of it, and from more than one tone of it.
export const CLONE_SCRIPT =
  "The morning was quiet, so I made coffee and read for a while. Then the phone rang, and the whole day changed. Was it good news? Honestly, I wasn't sure at first. But by lunch we were laughing about it, and I'm still smiling now!";

/** The box refuses a clip under this (jbrain.audio.voice_clones.MIN_SECONDS). */
export const MIN_CLIP_S = 3;
/** Gufo takes at most 30 s; stop a little short so the WAV's own length never tips over. */
export const MAX_CLIP_S = 29.5;
const BARS = 28;
const VOICED = 0.15;

function message(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

function toBase64(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).replace(/^data:[^,]*,/, ""));
    reader.onerror = () => reject(reader.error ?? new Error("couldn't read the recording"));
    reader.readAsDataURL(blob);
  });
}

/** An uploaded clip as the box's WAV: mono, CLONE_RATE Hz, 16-bit, its first MAX_CLIP_S seconds. */
export async function clipFromFile(file: Blob): Promise<{ wav: Blob; seconds: number }> {
  const Ctx =
    window.AudioContext ??
    (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  if (!Ctx) throw new Error("This browser can't read audio files");
  const ctx = new Ctx();
  try {
    const decoded = await ctx.decodeAudioData(await file.arrayBuffer());
    const seconds = Math.min(decoded.duration, MAX_CLIP_S);
    const frames = Math.max(1, Math.round(seconds * CLONE_RATE));
    const offline = new OfflineAudioContext(1, frames, CLONE_RATE);
    const src = offline.createBufferSource();
    src.buffer = decoded;
    src.connect(offline.destination);
    src.start();
    const rendered = await offline.startRendering();
    return { wav: takeToWav([rendered.getChannelData(0)], CLONE_RATE), seconds };
  } finally {
    void ctx.close();
  }
}

/** What Describe offers before the owner types: the voice that made the box grow a designer. */
export const DESIGN_HINT = "An old man in his seventies with a deep, slow, gravelly voice";

function fromBase64(b64: string): Blob {
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return new Blob([bytes], { type: "audio/wav" });
}

export type AddMode = "rec" | "up" | "describe";

interface AddProps {
  record?: StartLine | undefined;
  readFile?: typeof clipFromFile;
  /** Whether Describe is offered: the box has the voice designer. */
  canDescribe?: boolean;
  design?: typeof api.designVoice;
  describe?: typeof api.describeVoice;
  /** Which way in the sheet opens on: the Voice card has a button for each. */
  initialMode?: AddMode;
  /** Describe's words to start from, such as an RPG character's sheet. */
  initialDescription?: string;
  /** The name it is kept under, such as the character it is for. */
  initialName?: string;
  title?: string;
  onClose: () => void;
  onSaved: (c: VoiceClone) => void;
}

/** The Add a voice sheet. */
export function AddVoiceSheet({
  record = startCloneLine,
  readFile = clipFromFile,
  canDescribe = designReady(),
  design = api.designVoice,
  describe = api.describeVoice,
  initialMode = "rec",
  initialDescription = "",
  initialName = "",
  title = "Add a voice",
  onClose,
  onSaved,
}: AddProps) {
  const [mode, setMode] = useState<AddMode>(
    initialMode === "describe" && !canDescribe ? "rec" : initialMode,
  );
  const [description, setDescription] = useState(initialDescription);
  const [designing, setDesigning] = useState(false);
  const [writing, setWriting] = useState<"random" | "expand" | null>(null);
  const [sample, setSample] = useState<string | null>(null);
  const [on, setOn] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [bars, setBars] = useState<number[]>(() => Array(BARS).fill(0));
  const [loud, setLoud] = useState(0);
  const [take, setTake] = useState<{ wav: Blob; seconds: number; file?: string } | null>(null);
  const [text, setText] = useState("");
  const [hearing, setHearing] = useState(false);
  const [name, setName] = useState(initialName);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const rec = useRef<LineRecorder | null>(null);
  // Set while the mic is being asked for, so a second tap can't start a second recorder.
  const starting = useRef(false);
  // Each take's number, so a late transcript of an old one never lands on a newer one.
  const takeSeq = useRef(0);
  const started = useRef(0);
  const cap = useRef<ReturnType<typeof setTimeout> | null>(null);
  const mounted = useRef(true);
  const sampleAudio = useRef<HTMLAudioElement | null>(null);
  // The sample's object URL, revoked however the sheet closes.
  const sampleUrl = useRef<string | null>(null);

  // However the sheet closes, the mic goes off.
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      sampleAudio.current?.pause();
      if (sampleUrl.current) URL.revokeObjectURL(sampleUrl.current);
      if (cap.current) clearTimeout(cap.current);
      rec.current?.cancel();
      rec.current = null;
    };
  }, []);

  async function heard(wav: Blob, fallback: string) {
    const seq = ++takeSeq.current;
    const current = () => mounted.current && seq === takeSeq.current;
    setText(fallback);
    setHearing(true);
    try {
      const said = await api.transcribeVoiceClone(await toBase64(wav));
      if (current() && said) setText(said);
    } catch {
      // The owner can type the words; the script is already there for a recording.
    } finally {
      if (current()) setHearing(false);
    }
  }

  function clearTake() {
    takeSeq.current++;
    setTake(null);
    setHearing(false);
    setText("");
    sampleAudio.current?.pause();
    if (sampleUrl.current) URL.revokeObjectURL(sampleUrl.current);
    sampleUrl.current = null;
    setSample(null);
  }

  async function makeSample() {
    const words = description.trim();
    if (!words) return;
    setError("");
    clearTake();
    const seq = takeSeq.current;
    setDesigning(true);
    try {
      const made = await design(words);
      if (!mounted.current || seq !== takeSeq.current) return;
      const wav = fromBase64(made.audio);
      setTake({ wav, seconds: made.seconds });
      setText(made.transcript);
      sampleUrl.current = URL.createObjectURL(wav);
      setSample(sampleUrl.current);
      if (!name) setName("Designed voice");
    } catch (e) {
      if (mounted.current) setError(`The box couldn't make that voice: ${message(e)}`);
    } finally {
      if (mounted.current) setDesigning(false);
    }
  }

  /** Surprise me (no idea) or Expand (the words in the box), written by the box's model. */
  async function write(kind: "random" | "expand") {
    setError("");
    setWriting(kind);
    try {
      const text = await describe(kind === "expand" ? description.trim() : "");
      if (mounted.current) setDescription(text);
    } catch (e) {
      if (mounted.current) setError(`The box couldn't write one: ${message(e)}`);
    } finally {
      if (mounted.current) setWriting(null);
    }
  }

  function hearSample() {
    if (!sample) return;
    sampleAudio.current?.pause();
    const a = new Audio(sample);
    sampleAudio.current = a;
    void a.play().catch(() => setError("This browser wouldn't play the sample."));
  }

  function finish() {
    const r = rec.current;
    if (!r) return;
    rec.current = null;
    if (cap.current) clearTimeout(cap.current);
    cap.current = null;
    const got = r.stop();
    // The take's own length: a 44-byte header, then 16-bit mono at CLONE_RATE.
    const seconds = Math.max(0, (got.wav.size - 44) / (2 * CLONE_RATE));
    setOn(false);
    setBars(Array(BARS).fill(0));
    if (got.speech < MIN_CLIP_S) {
      setError(
        `Only ${got.speech.toFixed(1)} s of speech came through. Read the whole line, close to the phone.`,
      );
      return;
    }
    setTake({ wav: got.wav, seconds });
    if (!name) setName("Me");
    void heard(got.wav, CLONE_SCRIPT);
  }

  async function mic() {
    if (rec.current) {
      finish();
      return;
    }
    if (starting.current) return;
    starting.current = true;
    setError("");
    clearTake();
    try {
      const r = await record(
        (level) => {
          if (!mounted.current) return;
          const s = (performance.now() - started.current) / 1000;
          // The timer below is throttled in a hidden tab; the audio keeps coming, so cap here too.
          if (s >= MAX_CLIP_S) {
            finish();
            return;
          }
          setLoud(level);
          setBars((b) => [...b.slice(1), level * 3]);
          setElapsed(s);
        },
        () => {
          if (mounted.current) finish();
        },
      );
      if (!mounted.current) {
        r.cancel();
        return;
      }
      rec.current = r;
      started.current = performance.now();
      setElapsed(0);
      setOn(true);
      cap.current = setTimeout(finish, MAX_CLIP_S * 1000);
    } catch (e) {
      setError(`The microphone didn't start: ${message(e)}`);
    } finally {
      starting.current = false;
    }
  }

  async function pick(file: File | undefined) {
    if (!file) return;
    setError("");
    clearTake();
    try {
      const clip = await readFile(file);
      if (clip.seconds < MIN_CLIP_S) {
        setError(
          `That clip is ${clip.seconds.toFixed(1)} s. It needs at least ${MIN_CLIP_S} s of one person talking.`,
        );
        return;
      }
      setTake({ ...clip, file: file.name });
      if (!name) setName(file.name.replace(/\.[^.]+$/, "").slice(0, 40));
      void heard(clip.wav, "");
    } catch (e) {
      setError(`Couldn't read that file: ${message(e)}`);
    }
  }

  async function save() {
    if (!take) return;
    setBusy(true);
    setError("");
    try {
      const made = await api.addVoiceClone(name.trim(), text.trim(), await toBase64(take.wav));
      onSaved(made);
    } catch (e) {
      setError(`The box didn't keep it: ${message(e)}`);
    } finally {
      if (mounted.current) setBusy(false);
    }
  }

  const ready =
    !!take && !on && !busy && !hearing && !designing && name.trim() !== "" && text.trim() !== "";
  const modes: AddMode[] = canDescribe ? ["rec", "up", "describe"] : ["rec", "up"];
  const modeLabel = { rec: "Record", up: "Upload a clip", describe: "Describe" } as const;
  const clock = `0:${String(Math.floor(take && !on ? take.seconds : elapsed)).padStart(2, "0")}`;
  const canRecord = record !== startCloneLine || lineSupported();

  return (
    <Sheet title={title} onClose={onClose}>
      <div className="seg-row" aria-label="How to add it">
        {modes.map((m) => (
          <button
            key={m}
            type="button"
            aria-pressed={mode === m}
            className={`seg${mode === m ? " seg-on" : ""}`}
            disabled={on || busy || designing || writing !== null}
            onClick={() => {
              setMode(m);
              clearTake();
              setName("");
              setError("");
            }}
          >
            {modeLabel[m]}
          </button>
        ))}
      </div>
      {mode === "rec" ? (
        <>
          <p className="vc-lab">Read this out loud</p>
          <p className="vc-script">{CLONE_SCRIPT}</p>
          <p className="settings-meta">
            Somewhere quiet, close to the phone, at your normal pace. About 20 seconds.
          </p>
          {canRecord ? (
            <div className="vc-rec">
              <output className="vc-clock" aria-live="polite">
                {clock}
              </output>
              <span
                className={`vc-meter${on ? (loud > VOICED ? " live" : " quiet") : ""}`}
                aria-hidden="true"
              >
                {bars.map((b, i) => (
                  // biome-ignore lint/suspicious/noArrayIndexKey: the bars are positions, not items
                  <i key={i} style={{ height: `${Math.round(4 + Math.min(1, b) * 26)}px` }} />
                ))}
              </span>
              <button
                type="button"
                className={`vc-mic${on ? " on" : ""}`}
                aria-label={on ? "Stop" : take ? "Record it again" : "Start recording"}
                disabled={busy}
                onClick={() => void mic()}
              >
                {on ? <StopIcon size={26} /> : <MicIcon size={26} />}
              </button>
              <span className="settings-meta">
                {on ? "Tap to stop" : take ? "Tap to record it again" : "Tap to start"}
              </span>
            </div>
          ) : (
            <p className="settings-meta settings-error">
              This browser can't record. Upload a clip instead.
            </p>
          )}
        </>
      ) : mode === "describe" ? (
        <>
          <label className="settings-field">
            What should it sound like?
            <textarea
              aria-label="What should it sound like?"
              rows={3}
              maxLength={500}
              value={description}
              placeholder={DESIGN_HINT}
              disabled={designing || busy || writing !== null}
              onChange={(e) => setDescription(e.target.value)}
            />
          </label>
          <div className="settings-actions">
            <button
              type="button"
              className="seg"
              disabled={designing || busy || writing !== null}
              onClick={() => void write("random")}
            >
              {writing === "random" ? "Thinking…" : "Surprise me"}
            </button>
            <button
              type="button"
              className="seg"
              disabled={designing || busy || writing !== null || description.trim() === ""}
              onClick={() => void write("expand")}
            >
              {writing === "expand" ? "Expanding…" : "Expand"}
            </button>
          </div>
          <p className="settings-meta">
            Age, pitch, pace, accent, mood. Surprise me writes one; Expand fills out a few words.
            Each sample is a new voice: keep the one you like.
          </p>
          <div className="settings-actions">
            <button
              type="button"
              className="seg"
              disabled={designing || busy || writing !== null || description.trim() === ""}
              onClick={() => void makeSample()}
            >
              {designing ? "Making a sample…" : take ? "Try again" : "Make a sample"}
            </button>
            {sample && (
              <button type="button" className="seg" onClick={hearSample} disabled={designing}>
                Play sample
              </button>
            )}
          </div>
        </>
      ) : (
        <>
          <label className="seg vc-file">
            {take?.file
              ? `${take.file} · 0:${String(Math.round(take.seconds)).padStart(2, "0")}`
              : "Choose an audio file"}
            <input
              type="file"
              accept="audio/*"
              aria-label="Audio file"
              onChange={(e) => void pick(e.target.files?.[0])}
            />
          </label>
          <p className="settings-meta">
            One speaker, no music. Anything past 30 seconds is trimmed.
          </p>
        </>
      )}
      {take && mode === "describe" && (
        <label className="settings-field">
          Name
          <input
            aria-label="Name"
            maxLength={40}
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
        </label>
      )}
      {take && mode !== "describe" && (
        <>
          <label className="settings-field">
            What it heard
            <textarea
              aria-label="What it heard"
              rows={3}
              maxLength={1000}
              value={text}
              placeholder={hearing ? "Listening…" : "Type what is said in the clip"}
              onChange={(e) => setText(e.target.value)}
            />
          </label>
          <p className="settings-meta">
            {hearing
              ? "The box is writing down what it heard…"
              : "Fix any words it got wrong. The clone copies the voice better when this matches."}
          </p>
          <label className="settings-field">
            Name
            <input
              aria-label="Name"
              maxLength={40}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </label>
        </>
      )}
      {error && (
        <p className="settings-meta settings-error" role="alert">
          {error}
        </p>
      )}
      <div className="settings-actions">
        <button type="button" className="seg" onClick={onClose} disabled={busy}>
          Cancel
        </button>
        <button type="button" className="seg seg-on" disabled={!ready} onClick={() => void save()}>
          {busy ? "Saving…" : "Save voice"}
        </button>
      </div>
    </Sheet>
  );
}

/** Rename a voice or fix its words. */
function EditVoiceSheet({
  clone,
  onClose,
  onSaved,
}: {
  clone: VoiceClone;
  onClose: () => void;
  onSaved: (c: VoiceClone) => void;
}) {
  const [name, setName] = useState(clone.name);
  const [text, setText] = useState(clone.transcript);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function save() {
    setBusy(true);
    setError("");
    try {
      onSaved(await api.updateVoiceClone(clone.id, { name: name.trim(), transcript: text.trim() }));
    } catch (e) {
      setError(`Couldn't save that: ${message(e)}`);
      setBusy(false);
    }
  }

  return (
    <Sheet title={clone.name} onClose={onClose}>
      <label className="settings-field">
        Name
        <input
          aria-label="Name"
          maxLength={40}
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
      </label>
      <label className="settings-field">
        What is said in the clip
        <textarea
          aria-label="What is said in the clip"
          rows={3}
          maxLength={1000}
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
      </label>
      {error && (
        <p className="settings-meta settings-error" role="alert">
          {error}
        </p>
      )}
      <div className="settings-actions">
        <button type="button" className="seg" onClick={onClose} disabled={busy}>
          Cancel
        </button>
        <button
          type="button"
          className="seg seg-on"
          disabled={busy || !name.trim() || !text.trim()}
          onClick={() => void save()}
        >
          Save
        </button>
      </div>
    </Sheet>
  );
}

interface ListProps {
  /** The voice read-aloud uses now, so its row says so. */
  current: string | null;
  onUse: (c: VoiceClone) => void;
  /** After any add, rename or delete, so the voice picker's list and names follow. */
  onChanged: () => void;
  /** The voice read-aloud uses was deleted: pick another before it points at nothing. */
  onCurrentDeleted: () => void;
  record?: StartLine | undefined;
}

/** The Your voices list: rows, then Add a voice. */
export function VoiceCloneList({ current, onUse, onChanged, onCurrentDeleted, record }: ListProps) {
  const [clones, setClones] = useState<VoiceClone[] | null>(null);
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<VoiceClone | null>(null);
  const [playing, setPlaying] = useState<string | null>(null);
  const [error, setError] = useState("");
  const audio = useRef<HTMLAudioElement | null>(null);
  const playingRef = useRef(playing);
  playingRef.current = playing;
  const currentRef = useRef(current);
  currentRef.current = current;

  useEffect(() => {
    let stale = false;
    api
      .voiceClones()
      .then((c) => {
        if (!stale) setClones(c);
      })
      .catch(() => {
        if (!stale) setClones([]);
      });
    return () => {
      stale = true;
      playSeq.current++;
      audio.current?.pause();
      if (url.current) URL.revokeObjectURL(url.current);
    };
  }, []);

  // Each play's number: a fetch that lands after Stop, another play or leaving plays nothing.
  const playSeq = useRef(0);
  const url = useRef<string | null>(null);

  function stop() {
    playSeq.current++;
    audio.current?.pause();
    audio.current = null;
    if (url.current) URL.revokeObjectURL(url.current);
    url.current = null;
    setPlaying(null);
  }

  function play(c: VoiceClone) {
    if (playing === c.id) {
      stop();
      return;
    }
    stop();
    const seq = playSeq.current;
    setPlaying(c.id);
    api
      .voiceCloneAudio(c.id)
      .then((blob) => {
        if (seq !== playSeq.current) return;
        const u = URL.createObjectURL(blob);
        url.current = u;
        const a = new Audio(u);
        audio.current = a;
        const done = () => {
          if (audio.current === a) stop();
        };
        a.onended = done;
        a.onerror = done;
        void a.play().catch(done);
      })
      .catch(() => {
        if (seq !== playSeq.current) return;
        setPlaying(null);
        setError("Couldn't fetch that recording from the box.");
      });
  }

  async function remove(c: VoiceClone) {
    setError("");
    try {
      await api.deleteVoiceClone(c.id);
      // Read now, not from the tap's render: Use or Play may have come while it was deleting.
      if (playingRef.current === c.id) stop();
      setClones((list) => (list ?? []).filter((x) => x.id !== c.id));
      if (currentRef.current === c.voice || currentRef.current === c.voice_npu) {
        onCurrentDeleted();
      }
      onChanged();
    } catch (e) {
      setError(`Couldn't delete it: ${message(e)}`);
    }
  }

  const mine = (c: VoiceClone) => current === c.voice || current === c.voice_npu;

  return (
    <>
      {clones === null ? (
        <p className="sl-hint">…</p>
      ) : (
        <ItemList label="Your voices">
          {clones.length === 0 && (
            <p className="sl-hint sl-ilist-empty">
              No voices yet. Record someone, upload a clip
              {designReady() ? ", or describe a voice" : ""}.
            </p>
          )}
          {clones.map((c) => (
            <ItemRow
              key={c.id}
              name={c.name}
              sub={`0:${String(Math.round(c.seconds)).padStart(2, "0")} clip${mine(c) ? " · reading aloud now" : ""}`}
              action={
                playing === c.id
                  ? { icon: "stop", on: true, label: `Stop ${c.name}`, onClick: stop }
                  : { icon: "play", label: `Play ${c.name}`, onClick: () => play(c) }
              }
              remove={{ onRemove: () => void remove(c) }}
            >
              {!mine(c) && (
                <button type="button" className="sl-btn-sm ghost" onClick={() => onUse(c)}>
                  Use
                </button>
              )}
              <button type="button" className="sl-btn-sm ghost" onClick={() => setEditing(c)}>
                Rename
              </button>
            </ItemRow>
          ))}
          <AddRow label="Add a voice" onClick={() => setAdding(true)} />
        </ItemList>
      )}
      {error && <p className="settings-meta settings-error">{error}</p>}
      <p className="sl-hint">
        Clips and their words stay on the box. Only clone voices of people who said yes.
      </p>
      {adding && (
        <AddVoiceSheet
          record={record}
          onClose={() => setAdding(false)}
          onSaved={(c) => {
            setAdding(false);
            setClones((list) => [...(list ?? []), c]);
            onChanged();
            onUse(c);
          }}
        />
      )}
      {editing && (
        <EditVoiceSheet
          clone={editing}
          onClose={() => setEditing(null)}
          onSaved={(c) => {
            setEditing(null);
            setClones((list) => (list ?? []).map((x) => (x.id === c.id ? c : x)));
            onChanged();
          }}
        />
      )}
    </>
  );
}
