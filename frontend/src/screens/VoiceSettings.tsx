// Server settings → Voice (how jerv reads answers aloud: engine, voice, speed and pitch,
// effects, the respelling list) and → Wall display (the box's own screen). One hook holds
// both, held by the screen, because both closed rows read it and both save through the same
// `brain_*` settings patch.

import { type ReactNode, useEffect, useRef, useState } from "react";
import { type ReadAloudPatch, emitReadAloudSettings } from "../agent/readAloudBus";
import {
  type AppSettings,
  type BrainTtsHealth,
  type SettingsPatch,
  type VoiceSound,
  api,
} from "../api/client";
import { PickOne } from "../components/PickOne";
import { SettingHint, SettingSlider, SettingSwitch } from "../components/SettingsControls";
import { SettingLine } from "../components/SettingsList";
import { VoiceCloneList } from "../components/VoiceClones";
import { WordList } from "../components/WordList";
import {
  BOX_DEFAULT_VOICE,
  clonesReady,
  designReady,
  isCloneVoice,
  isNpuVoice,
  isQwenVoice,
  onChip,
  voiceLabel,
} from "../voices";
import { ReadTextScreen } from "./ReadTextScreen";

// A short, content-free phrase the "play sample" button renders so the owner can hear a
// voice before choosing it — never real answer text.
const VOICE_SAMPLE_TEXT = "This is how the assistant will sound when it reads your answers aloud.";

// Read-aloud surfaced as one Kokoro | Qwen3 | Native control. Both box engines are the opaque
// "piper" engine marker, told apart by the saved voice's id ("qwen3-…" is Qwen3-TTS, offered
// only while the box lists its voices); "native" is the device's own voice.
type ReadAloudModel = "kokoro" | "qwen3" | "native";

const MODEL_LABEL: Record<ReadAloudModel, string> = {
  kokoro: "Kokoro",
  qwen3: "Qwen3",
  native: "Native",
};

// The wall shows chats by its own switch; whether it speaks one is that chat's Read answers aloud,
// which is also the play button on its answers, so the two are never one pick.

export const WALL_CAUTION =
  "That screen has no login: it shows your real prompts and answers. Use it only on the box's own monitor, never a screen others on the network can open.";

const SAVE_FAILED = "Couldn't save that — check the connection to the box, then try again.";

export function useVoiceSettings() {
  const [stream, setStream] = useState<boolean | null>(null);
  const [answerVoice, setAnswerVoice] = useState<string | null>(null);
  const [engine, setEngine] = useState<"piper" | "native" | null>(null);
  const [speed, setSpeed] = useState<number | null>(null);
  const [pitch, setPitch] = useState<number | null>(null);
  const [chorus, setChorus] = useState<boolean | null>(null);
  const [robot, setRobot] = useState<boolean | null>(null);
  const [lexicon, setLexicon] = useState<Record<string, string> | null>(null);
  const [voiceSounds, setVoiceSounds] = useState<Record<string, VoiceSound>>({});
  const [ttsHealth, setTtsHealth] = useState<BrainTtsHealth | null>(null);
  const [voices, setVoices] = useState<string[] | null>(null);
  // The fire-and-forget save used to swallow failures, so a change silently reverted on the
  // next load; a failed save now says so and re-reads the box's truth.
  const [syncError, setSyncError] = useState<string | null>(null);

  const voicesSeq = useRef(0);
  // The latest save that can change read-aloud's sound: an older answer must not undo a newer pick.
  const seq = useRef(0);
  const queue = useRef<Promise<void>>(Promise.resolve());
  const inFlight = useRef(0);
  // The voice whose sound is being shaped right now (a save is still to go), if any.
  const held = useRef<string | null>(null);
  function loadVoices() {
    const seq = ++voicesSeq.current;
    api
      .brainVoices()
      .then((v) => {
        if (seq === voicesSeq.current) setVoices(v);
      })
      .catch(() => {
        if (seq === voicesSeq.current) setVoices([]);
      });
  }

  // biome-ignore lint/correctness/useExhaustiveDependencies: once, on mount; loadVoices reads only refs and setters
  useEffect(() => {
    let stale = false;
    // Its own defensive parse resolves to the all-off shape on a 503, so this never rejects.
    void api.brainTtsHealth().then((h) => {
      if (!stale) setTtsHealth(h);
    });
    loadVoices();
    return () => {
      stale = true;
      voicesSeq.current++;
    };
  }, []);

  function applyReadAloud(s: AppSettings) {
    setAnswerVoice(s.brain_answer_voice);
    setEngine(s.brain_read_aloud_engine);
    setSpeed(s.brain_answer_speed);
    setPitch(s.brain_answer_pitch);
    setChorus(s.brain_answer_chorus);
    setRobot(s.brain_answer_robot);
    setVoiceSounds(s.voice_sounds ?? {});
  }

  function apply(s: AppSettings) {
    setStream(s.brain_llm_stream);
    applyReadAloud(s);
    setLexicon(s.pronunciation_lexicon ?? {});
  }

  // An unreachable box: defaults, so the controls still work and a tap still saves (left null,
  // every read-aloud control would stay disabled).
  function applyDefaults() {
    setStream(false);
    setAnswerVoice("kokoro-af_heart");
    setEngine("piper");
    setSpeed(1);
    setPitch(0);
    setChorus(false);
    setRobot(false);
    setLexicon({});
  }

  // Broadcast to the always-mounted chat hook (HomeScreen), then save; the caller has already
  // set the optimistic value.
  function commit(
    patch: ReadAloudPatch & Pick<SettingsPatch, "voice_sounds"> & { brain_llm_stream?: boolean },
  ) {
    setSyncError(null);
    const { brain_llm_stream: _stream, voice_sounds: sounds, ...readPatch } = patch;
    if (Object.keys(readPatch).length) emitReadAloudSettings(readPatch);
    // Picking a voice, an engine or a voice's sound can change read-aloud's live sound on the
    // box (it is the reading voice's), so the answer's sound is taken and passed on. A legacy
    // slider tunes the reading voice: its answer refreshes the map alone, mid-drag safe.
    const resound =
      sounds !== undefined ||
      patch.brain_answer_voice !== undefined ||
      patch.brain_read_aloud_engine !== undefined;
    const retune = Object.keys(patch).some(
      (k) => k.startsWith("brain_answer_") && k !== "brain_answer_voice",
    );
    if (resound) seq.current++;
    const mine = seq.current;
    // One save at a time, in order: the box reads the map, changes it and writes it back, so
    // two at once could each undo the other.
    const save =
      inFlight.current > 0
        ? queue.current.then(() => api.updateSettings(patch))
        : api.updateSettings(patch);
    inFlight.current++;
    queue.current = save.then(
      () => {
        inFlight.current--;
      },
      () => {
        inFlight.current--;
      },
    );
    void save
      .then((s) => {
        if (mine !== seq.current || !(resound || retune)) return;
        const live = held.current;
        if (!resound || live) {
          // A voice still being shaped keeps what is on screen, so its slider never snaps back.
          setVoiceSounds((prev) => {
            const next = { ...(s.voice_sounds ?? {}) };
            if (live) {
              const mineNow = prev[live];
              if (mineNow) next[live] = mineNow;
              else delete next[live];
            }
            return next;
          });
          return;
        }
        applyReadAloud(s);
        emitReadAloudSettings({
          brain_answer_speed: s.brain_answer_speed,
          brain_answer_pitch: s.brain_answer_pitch,
          brain_answer_chorus: s.brain_answer_chorus,
          brain_answer_robot: s.brain_answer_robot,
        });
      })
      .catch(() => {
        setSyncError(SAVE_FAILED);
        void api
          .getSettings()
          .then((s) => {
            setStream(s.brain_llm_stream);
            applyReadAloud(s);
          })
          .catch(() => {});
      });
  }

  const kokoroVoices = (voices ?? []).filter((v) => v.startsWith("kokoro-"));
  const qwenVoices = (voices ?? []).filter(isQwenVoice);
  const model: ReadAloudModel | null =
    engine === null
      ? null
      : engine === "native"
        ? "native"
        : isQwenVoice(answerVoice ?? "")
          ? "qwen3"
          : "kokoro";

  return {
    stream,
    answerVoice,
    engine,
    speed,
    pitch,
    chorus,
    robot,
    lexicon,
    voiceSounds,
    heldSound: held,
    ttsHealth,
    voices,
    kokoroVoices,
    qwenVoices,
    model,
    syncError,
    apply,
    applyDefaults,
    commit,
    setAnswerVoice,
    setEngine,
    setSpeed,
    setPitch,
    setChorus,
    setRobot,
    setLexicon,
    setVoiceSounds,
    setStream,
    loadVoices,
  };
}

export type VoiceSettings = ReturnType<typeof useVoiceSettings>;

/** The closed category's value: the engine and, on a box engine, the voice's first name. */
export function voiceSummary(v: VoiceSettings): string {
  if (v.model === null) return "";
  if (v.model === "native") return "Native";
  const name = v.answerVoice ? voiceLabel(v.answerVoice).split(" · ")[0] : "";
  const engine = MODEL_LABEL[v.model];
  return name ? `${engine} · ${name}` : engine;
}

/** The closed Wall display row's value. */
export function wallSummary(v: VoiceSettings): string {
  return v.stream === null ? "" : v.stream ? "Showing chats" : "Off";
}

function SyncError({ error }: { error: string | null }): ReactNode {
  if (!error) return null;
  return (
    <div className="sl-nest-block">
      <p className="settings-meta settings-error" role="alert">
        {error}
      </p>
    </div>
  );
}

/** Server settings → Wall display. */
export function WallLines({ v }: { v: VoiceSettings }): ReactNode {
  function pickStream(on: boolean) {
    v.setStream(on);
    v.commit({ brain_llm_stream: on });
  }
  return (
    <>
      <SyncError error={v.syncError} />
      <SettingSwitch
        title="Show chats on the wall"
        sub="On the box's own neural-brain screen (:8800). The box also speaks the turns of a chat whose Read answers aloud is on (in its Settings)."
        checked={v.stream}
        onChange={pickStream}
      >
        <SettingHint>{WALL_CAUTION}</SettingHint>
      </SettingSwitch>
    </>
  );
}

function signed(n: number): string {
  return `${n > 0 ? "+" : ""}${n.toFixed(2)}`;
}

export function VoiceLines({ v: hook }: { v: VoiceSettings }): ReactNode {
  const [samplePlaying, setSamplePlaying] = useState(false);
  const [sampleError, setSampleError] = useState<string | null>(null);
  // A change of voice, speed or effect makes an old "couldn't play a sample" stale.
  const v = {
    ...hook,
    commit: (patch: Parameters<VoiceSettings["commit"]>[0]) => {
      setSampleError(null);
      hook.commit(patch);
    },
  };
  const sampleAudio = useRef<HTMLAudioElement | null>(null);
  const playSeq = useRef(0);
  const [readTextOpen, setReadTextOpen] = useState(false);
  // Which row is auditioning (a word, or "" for the add form), so only its Test shows playing.
  const [playingKey, setPlayingKey] = useState<string | null>(null);
  // Sliders save on a trailing debounce: a drag's flood of values coalesces to one PUT, and a
  // release the browser doesn't deliver still saves. A release or blur flushes it at once.
  const speedTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pitchTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(
    () => () => {
      sampleAudio.current?.pause();
      sampleAudio.current = null;
      if (speedTimer.current) clearTimeout(speedTimer.current);
      if (pitchTimer.current) clearTimeout(pitchTimer.current);
    },
    [],
  );

  function pickModel(model: ReadAloudModel) {
    setSampleError(null);
    if (model === "native") {
      v.setEngine("native");
      v.commit({ brain_read_aloud_engine: "native" });
      return;
    }
    // The engine and a voice of that engine in ONE save, so the two can't half-fail.
    const patch: ReadAloudPatch = {};
    if (v.engine !== "piper") {
      v.setEngine("piper");
      patch.brain_read_aloud_engine = "piper";
    }
    const qwen = model === "qwen3";
    const first = (qwen ? v.qwenVoices : v.kokoroVoices)[0];
    if (isQwenVoice(v.answerVoice ?? "") !== qwen && first) {
      v.setAnswerVoice(first);
      patch.brain_answer_voice = first;
    }
    if (Object.keys(patch).length) v.commit(patch);
  }

  function pickVoice(id: string) {
    setSampleError(null);
    v.setAnswerVoice(id);
    v.commit({ brain_answer_voice: id });
  }

  function saveSpeed(n: number) {
    if (speedTimer.current) clearTimeout(speedTimer.current);
    speedTimer.current = null;
    v.setSpeed(n);
    v.commit({ brain_answer_speed: n });
  }
  function savePitch(n: number) {
    if (pitchTimer.current) clearTimeout(pitchTimer.current);
    pitchTimer.current = null;
    v.setPitch(n);
    v.commit({ brain_answer_pitch: n });
  }
  function onSpeedInput(n: number) {
    v.setSpeed(n);
    if (speedTimer.current) clearTimeout(speedTimer.current);
    speedTimer.current = setTimeout(() => saveSpeed(n), 350);
  }
  function onPitchInput(n: number) {
    v.setPitch(n);
    if (pitchTimer.current) clearTimeout(pitchTimer.current);
    pitchTimer.current = setTimeout(() => savePitch(n), 350);
  }

  // Every preview carries the owner's effects, so it sounds like the real read-aloud will.
  const fx = () => ({ pitch: v.pitch ?? 0, chorus: v.chorus ?? false, robot: v.robot ?? false });

  /** Render `text` on the box and play it; a new play stops the previous one. */
  function play(voice: string, text: string, onStart: () => void, onDone: () => void) {
    setSampleError(null);
    sampleAudio.current?.pause();
    sampleAudio.current = null;
    const seq = ++playSeq.current;
    onStart();
    void api
      .brainTts(voice, text, undefined, v.speed ?? 1, undefined, fx())
      .then((blob) => {
        // Stopped, or another play began, while this one was rendering.
        if (seq !== playSeq.current) {
          onDone();
          return;
        }
        const url = URL.createObjectURL(blob);
        const audio = new Audio(url);
        sampleAudio.current = audio;
        const done = () => {
          URL.revokeObjectURL(url);
          onDone();
          if (sampleAudio.current === audio) sampleAudio.current = null;
        };
        audio.onended = done;
        audio.onerror = () => {
          done();
          setSampleError("Couldn't play a sample — is the box reachable?");
        };
        void audio.play().catch(() => {
          done();
          setSampleError("Couldn't play a sample.");
        });
      })
      .catch(() => {
        onDone();
        setSampleError("Couldn't reach the box to render a sample.");
      });
  }

  function playSample() {
    if (!v.answerVoice) return;
    play(
      v.answerVoice,
      VOICE_SAMPLE_TEXT,
      () => setSamplePlaying(true),
      () => setSamplePlaying(false),
    );
  }

  function stopPlaying() {
    playSeq.current++;
    sampleAudio.current?.pause();
    sampleAudio.current = null;
    setPlayingKey(null);
  }

  function playWord(text: string, key: string) {
    const value = text.trim();
    if (!value) return;
    play(
      v.answerVoice ?? v.kokoroVoices[0] ?? "kokoro-af_heart",
      value,
      () => setPlayingKey(key),
      () => setPlayingKey((k) => (k === key ? null : k)),
    );
  }

  // PUT /api/settings REPLACES pronunciation_lexicon, so every change sends the whole map.
  function saveLexicon(next: Record<string, string>) {
    v.setLexicon(next);
    emitReadAloudSettings({ pronunciation_lexicon: next });
    void api.updateSettings({ pronunciation_lexicon: next }).catch(() => {});
  }

  // Either box engine: both render on the box, so the voice picker and the effects apply.
  const kokoro = v.model === "kokoro" || v.model === "qwen3";
  const qwen = v.model === "qwen3";
  const models: ReadAloudModel[] =
    v.qwenVoices.length > 0 || qwen ? ["kokoro", "qwen3", "native"] : ["kokoro", "native"];
  // Qwen3 voices are listed once, by their GPU id; "Runs on" moves the pick between the chips.
  const npu = qwen && isNpuVoice(v.answerVoice ?? "");
  const gpuQwen = v.qwenVoices.filter((id) => !isNpuVoice(id));
  const builtIn = gpuQwen.filter((id) => !isCloneVoice(id));
  const clones = gpuQwen.filter(isCloneVoice);
  const engineVoices = qwen ? builtIn : v.kokoroVoices;
  const shown = qwen && v.answerVoice ? onChip(v.answerVoice, false) : (v.answerVoice ?? "");
  const listed = qwen ? gpuQwen : (v.voices ?? []);
  // In the Qwen3 picker the chip is "Runs on"'s, so the label leaves it out.
  const label = (id: string) => (qwen ? voiceLabel(id).replace(/ · GPU$/, "") : voiceLabel(id));
  const words = v.lexicon ? Object.keys(v.lexicon).length : 0;
  const effects =
    v.chorus && v.robot ? "Chorus + robot" : v.chorus ? "Chorus" : v.robot ? "Robot" : "None";

  return (
    <>
      <SyncError error={v.syncError} />
      <SettingLine
        id="engine"
        title="Voice engine"
        value={v.model === null ? "…" : MODEL_LABEL[v.model]}
        hint={
          qwen
            ? "Qwen3-TTS, a larger voice model on the box, to try beside Kokoro. On the GPU it shares the graphics chip with the chat model; on the NPU it uses the AI engine instead. If it can't speak, Kokoro reads."
            : kokoro
              ? "Kokoro makes natural voices on the box. If the box can't be reached, the phone's own voice reads instead."
              : "This phone's built-in voice. Works with no box, sounds flatter."
        }
      >
        <PickOne
          label="Voice engine"
          repick
          value={v.model}
          onPick={pickModel}
          options={models.map((m) => ({
            key: m,
            label: MODEL_LABEL[m],
            disabled: v.engine === null,
          }))}
        />
      </SettingLine>
      <SettingLine
        id="voice"
        title="Voice"
        value={kokoro ? (v.answerVoice ? voiceLabel(v.answerVoice) : "…") : "Phone voice"}
      >
        {!kokoro ? (
          <p className="sl-hint">
            The phone's own voice reads. Pick a box engine above to choose one.
          </p>
        ) : v.voices === null ? (
          <p className="sl-hint">…</p>
        ) : v.voices.length === 0 ? (
          <p className="sl-hint">
            No voices on the box, or the display can't be reached. The phone's own voice reads until
            then.
          </p>
        ) : (
          <>
            <label className="settings-field">
              {qwen ? "Qwen3 voice" : "Kokoro voice"}
              <select
                aria-label={qwen ? "Qwen3 voice" : "Kokoro voice"}
                value={shown}
                onChange={(e) => pickVoice(qwen ? onChip(e.target.value, npu) : e.target.value)}
              >
                {/* The saved voice, when this box doesn't list it, so the pick isn't blank. */}
                {shown && !listed.includes(shown) && <option value={shown}>{label(shown)}</option>}
                {qwen && clones.length > 0 ? (
                  <>
                    <optgroup label="Built in">
                      {builtIn.map((id) => (
                        <option key={id} value={id}>
                          {label(id)}
                        </option>
                      ))}
                    </optgroup>
                    <optgroup label="Your voices">
                      {clones.map((id) => (
                        <option key={id} value={id}>
                          {label(id)}
                        </option>
                      ))}
                    </optgroup>
                  </>
                ) : (
                  engineVoices.map((id) => (
                    <option key={id} value={id}>
                      {label(id)}
                    </option>
                  ))
                )}
              </select>
            </label>
            {qwen && (
              <PickOne
                label="Runs on"
                value={npu ? "npu" : "gpu"}
                onPick={(chip) => pickVoice(onChip(v.answerVoice ?? "", chip === "npu"))}
                options={[
                  { key: "gpu", label: "GPU" },
                  { key: "npu", label: "NPU" },
                ]}
              />
            )}
            <div className="settings-actions">
              <button
                type="button"
                className="seg"
                disabled={!v.answerVoice || samplePlaying}
                onClick={playSample}
              >
                {samplePlaying ? "Playing…" : "Play sample"}
              </button>
              <button
                type="button"
                className="seg"
                disabled={!v.answerVoice}
                onClick={() => setReadTextOpen(true)}
              >
                Read custom text
              </button>
            </div>
            {sampleError && <p className="settings-meta settings-error">{sampleError}</p>}
          </>
        )}
      </SettingLine>
      {(clonesReady() || isCloneVoice(v.answerVoice ?? "")) && (
        <SettingLine
          id="clones"
          title="Your voices"
          value={clones.length === 0 ? "None yet" : `${clones.length}`}
          hint={
            designReady()
              ? "Qwen3 can speak in a voice cloned from 10 to 30 seconds of someone talking, or in one you describe."
              : "Qwen3 can speak in a voice cloned from 10 to 30 seconds of someone talking."
          }
        >
          <VoiceCloneList
            current={v.answerVoice}
            onChanged={v.loadVoices}
            onCurrentDeleted={() => {
              // A built-in Qwen3 voice on the same chip, else Kokoro's default.
              const next = builtIn[0] ? onChip(builtIn[0], npu) : BOX_DEFAULT_VOICE;
              setSampleError(null);
              v.setAnswerVoice(next);
              v.commit({ brain_answer_voice: next });
            }}
            onUse={(c) => {
              const id = npu ? c.voice_npu : c.voice;
              const patch: ReadAloudPatch = { brain_answer_voice: id };
              if (v.engine !== "piper") {
                v.setEngine("piper");
                patch.brain_read_aloud_engine = "piper";
              }
              setSampleError(null);
              v.setAnswerVoice(id);
              v.commit(patch);
            }}
          />
        </SettingLine>
      )}
      <SettingLine
        id="speed"
        title="Speed and pitch"
        value={`${(v.speed ?? 1).toFixed(2)}× · ${signed(v.pitch ?? 0)}`}
        changed={(v.speed ?? 1) !== 1 || (v.pitch ?? 0) !== 0}
        hint={
          qwen
            ? "Qwen3 speaks at its own pace, so only pitch applies to it. Applies to chat read-aloud and the wall display."
            : "Both engines. Applies to chat read-aloud and the wall display."
        }
      >
        <SettingSlider
          label="Reading speed"
          display={`${(v.speed ?? 1).toFixed(2)}×`}
          min={0.5}
          max={2}
          step={0.05}
          value={v.speed ?? 1}
          disabled={v.speed === null}
          onInput={onSpeedInput}
          onCommit={saveSpeed}
        />
        {/* Quarter-semitone steps: a whole semitone was too coarse to tune a voice by ear. */}
        <SettingSlider
          label="Pitch"
          display={`${signed(v.pitch ?? 0)} semitones`}
          min={-12}
          max={12}
          step={0.25}
          value={v.pitch ?? 0}
          disabled={v.pitch === null}
          onInput={onPitchInput}
          onCommit={savePitch}
        />
      </SettingLine>
      <SettingLine
        id="fx"
        title="Voice effects"
        value={kokoro ? effects : "Box voices only"}
        changed={kokoro && effects !== "None"}
        hint="Box voices only. Chorus and robot can be on together."
      >
        {/* On-box ffmpeg effects, so only on a box engine; the native voice can't do them. */}
        {kokoro && (
          <div className="seg-row" aria-label="Voice character effects">
            <button
              type="button"
              aria-pressed={v.chorus === true}
              className={`seg${v.chorus ? " seg-on" : ""}`}
              disabled={v.chorus === null}
              onClick={() => {
                v.setChorus(!v.chorus);
                v.commit({ brain_answer_chorus: !v.chorus });
              }}
            >
              Chorus
            </button>
            <button
              type="button"
              aria-pressed={v.robot === true}
              className={`seg${v.robot ? " seg-on" : ""}`}
              disabled={v.robot === null}
              onClick={() => {
                v.setRobot(!v.robot);
                v.commit({ brain_answer_robot: !v.robot });
              }}
            >
              Robot
            </button>
          </div>
        )}
      </SettingLine>
      <SettingLine
        id="pron"
        title="How to say a word"
        value={v.lexicon === null ? "…" : words === 1 ? "1 word" : `${words} words`}
        hint={
          v.ttsHealth && v.ttsHealth.g2p !== "unavailable"
            ? // The box's word-to-sound step, not the Voice engine above: named apart so
              // "espeak" under a Kokoro pick doesn't read as the wrong voice.
              v.ttsHealth.g2p === "misaki"
              ? "Pronunciation engine: misaki (full) ✓"
              : "Pronunciation engine: espeak (basic). Your spellings still apply."
            : undefined
        }
      >
        <SettingHint>Spell it how it sounds, with spaces between chunks: “GIF → jiff”.</SettingHint>
        <WordList
          lexicon={v.lexicon}
          onSave={saveLexicon}
          playingKey={playingKey}
          onPlay={playWord}
          onStop={stopPlaying}
        />
        {sampleError && <p className="settings-meta settings-error">{sampleError}</p>}
      </SettingLine>

      {readTextOpen && v.answerVoice && (
        <ReadTextScreen
          voice={v.answerVoice}
          fx={{
            speed: v.speed ?? 1,
            pitch: v.pitch ?? 0,
            chorus: v.chorus ?? false,
            robot: v.robot ?? false,
          }}
          onClose={() => setReadTextOpen(false)}
        />
      )}
    </>
  );
}
