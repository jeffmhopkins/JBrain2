// The Voice card as a studio (owner's pick 2026-12-31, /mnt/project-files/voice-unified/
// c-studio.html): one voice sits on the deck, where it plays, takes its own speed, pitch and
// effects, and plugs into the parts of the app it speaks for. Below, every voice is a pad that
// puts it on the deck, then who speaks where, then how to say a word. Each voice keeps its own
// sound on the box (voice_sounds); the voice reading to you drives read-aloud's live sound.

import { type ReactNode, useEffect, useRef, useState } from "react";
import type { ReadAloudPatch } from "../agent/readAloudBus";
import { emitReadAloudSettings } from "../agent/readAloudBus";
import { type VoiceClone, type VoiceSound, api } from "../api/client";
import { PageLayer } from "../components/PageLayer";
import { PickOne } from "../components/PickOne";
import { SettingSlider } from "../components/SettingsControls";
import { type AddMode, AddVoiceSheet, VoiceCloneList } from "../components/VoiceClones";
import { WordList } from "../components/WordList";
import {
  ChatIcon,
  CheckIcon,
  InfoIcon,
  MicIcon,
  PersonIcon,
  PlayIcon,
  PlusIcon,
  SlidersIcon,
  SmartphoneIcon,
  StarIcon,
  StopIcon,
  UndoIcon,
  UploadIcon,
  VideoIcon,
} from "../components/icons";
import type { StartLine } from "../voiceLine";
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
import { useVoiceSettings } from "./VoiceSettings";
import "./voice.css";

// Content-free: what a voice sounds like reading to you.
export const SAMPLE_TEXT = "Here's what I found in your notes today.";

const SAMPLE_FAILED = "Couldn't play that voice. Is the box reachable?";

/** The phone's own voice: it has no box id, so its pad and its sound go by this one. */
const PHONE = "native";

const DEFAULT_SOUND: VoiceSound = { speed: 1, pitch: 0, chorus: false, robot: false };

// Built-in fast voices shown before "more": the list runs past twenty.
const FAST_SHOWN = 8;

type Filter = "all" | "yours" | "best" | "fast" | "phone";

function initials(name: string): string {
  const words = name.split(/[\s,·()]+/).filter(Boolean);
  return words
    .slice(0, 2)
    .map((w) => w[0]?.toUpperCase() ?? "")
    .join("");
}

/** A voice's own name: "Ryan" of "Ryan · English · GPU", "Narrator" of "Kokoro · Narrator". */
function shortName(id: string): string {
  const parts = voiceLabel(id).split(" · ");
  return (parts[0] === "Kokoro" ? parts[parts.length - 1] : parts[0]) ?? id;
}

/** Where a voice's sound is kept: a Qwen3 voice by its GPU id, the same on either chip. */
function soundKey(id: string): string {
  return isQwenVoice(id) ? onChip(id, false) : id;
}

function signed(n: number): string {
  return n === 0 ? "0" : `${n > 0 ? "+" : "−"}${Math.abs(n)}`;
}

function sameSound(a: VoiceSound, b: VoiceSound): boolean {
  return a.speed === b.speed && a.pitch === b.pitch && a.chorus === b.chorus && a.robot === b.robot;
}

function effectsOf(s: VoiceSound): string {
  return [s.chorus && "Chorus", s.robot && "Robot"].filter(Boolean).join(", ");
}

/** "1.10× · pitch −1 · Chorus", or "Default sound". Qwen3 sets its own pace, so no speed. */
function summary(id: string, s: VoiceSound): string {
  const parts = [
    !isQwenVoice(id) && s.speed !== 1 && `${s.speed.toFixed(2)}×`,
    s.pitch !== 0 && `pitch ${signed(s.pitch)}`,
    s.chorus && "Chorus",
    s.robot && "Robot",
  ].filter(Boolean);
  return parts.length ? parts.join(" · ") : "Default sound";
}

// A fixed, decorative level line on the deck: it moves while the deck plays, nothing more.
const SCOPE = Array.from({ length: 44 }, (_, i) =>
  Math.round(8 + Math.abs(Math.sin(i * 0.55) * Math.cos(i * 0.21)) * 30),
);

export function VoiceScreen({ record }: { record?: StartLine } = {}): ReactNode {
  const v = useVoiceSettings();
  const [clones, setClones] = useState<VoiceClone[] | null>(null);
  const [narrator, setNarrator] = useState<string | null>(null);
  // The voice on the deck; null follows whichever voice reads to you.
  const [deckId, setDeckId] = useState<string | null>(null);
  const [shaping, setShaping] = useState(false);
  const [filter, setFilter] = useState<Filter>("all");
  const [moreFast, setMoreFast] = useState(false);
  const [making, setMaking] = useState(false);
  const [adding, setAdding] = useState<AddMode | null>(null);
  const [managing, setManaging] = useState(false);
  const [playing, setPlaying] = useState<string | null>(null);
  const [playingWord, setPlayingWord] = useState<string | null>(null);
  const [error, setError] = useState("");
  const audio = useRef<HTMLAudioElement | null>(null);
  const url = useRef<string | null>(null);
  const playSeq = useRef(0);
  // A slider's drag coalesces into one save, per voice; a release saves at once.
  const soundTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pendingSound = useRef<{ id: string; sound: VoiceSound } | null>(null);

  // biome-ignore lint/correctness/useExhaustiveDependencies: once, on open; apply is setters
  useEffect(() => {
    let stale = false;
    api
      .getSettings()
      .then((s) => {
        if (stale) return;
        v.apply(s);
        setNarrator(s.video_narrator_voice ?? "");
      })
      .catch(() => {
        if (stale) return;
        v.applyDefaults();
        setNarrator("");
      });
    loadClones();
    return () => {
      stale = true;
      flushSound();
      stop();
    };
  }, []);

  const clonesSeq = useRef(0);
  function loadClones() {
    const seq = ++clonesSeq.current;
    api
      .voiceClones()
      .then((c) => {
        if (seq === clonesSeq.current) setClones(c);
      })
      .catch(() => {
        if (seq === clonesSeq.current) setClones([]);
      });
  }

  const native = v.model === "native";
  const qwenReading = v.model === "qwen3";
  const npu = qwenReading && isNpuVoice(v.answerVoice ?? "");
  const readingId = native ? PHONE : soundKey(v.answerVoice ?? BOX_DEFAULT_VOICE);
  const mine = (clones ?? []).map((c) => c.voice);
  // A voice of yours deleted while on the deck leaves it to the reading voice.
  const deck =
    deckId && (!isCloneVoice(deckId) || clones === null || mine.includes(deckId))
      ? deckId
      : readingId;
  const narratorId = narrator ? soundKey(narrator) : readingId;
  const sound = (id: string): VoiceSound => v.voiceSounds[id] ?? DEFAULT_SOUND;
  const deckSound = sound(deck);

  const cloneOf = (id: string) => (clones ?? []).find((c) => c.voice === id || c.voice_npu === id);
  const nameOf = (id: string) =>
    id === PHONE ? "Phone voice" : (cloneOf(id)?.name ?? shortName(id));
  const kindOf = (id: string) => {
    if (id === PHONE) return "This phone's own voice";
    if (isCloneVoice(id)) return "Your voice · Qwen3";
    const rest = voiceLabel(id).split(" · ").slice(1, 2).join("");
    if (isQwenVoice(id)) return ["Qwen3 box voice", rest].filter(Boolean).join(" · ");
    return ["Kokoro box voice", rest].filter(Boolean).join(" · ");
  };
  const tone = (id: string) =>
    id === PHONE ? "amber" : isCloneVoice(id) ? "green" : isQwenVoice(id) ? "violet" : "steel";

  function stop() {
    playSeq.current++;
    audio.current?.pause();
    audio.current = null;
    if (url.current) URL.revokeObjectURL(url.current);
    url.current = null;
    setPlaying(null);
    setPlayingWord(null);
  }

  /** Render `text` in `id` with that voice's own sound and play it; a new play stops the last. */
  function render(id: string, text: string, onStart: () => void) {
    stop();
    setError("");
    const seq = playSeq.current;
    onStart();
    const s = sound(id);
    api
      .brainTts(isQwenVoice(id) ? onChip(id, npu) : id, text, undefined, s.speed, undefined, {
        pitch: s.pitch,
        chorus: s.chorus,
        robot: s.robot,
      })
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
        a.onerror = () => {
          done();
          setError(SAMPLE_FAILED);
        };
        void a.play().catch(() => {
          done();
          setError(SAMPLE_FAILED);
        });
      })
      .catch(() => {
        if (seq !== playSeq.current) return;
        stop();
        setError(SAMPLE_FAILED);
      });
  }

  function playDeck() {
    if (playing === deck) {
      stop();
      return;
    }
    render(deck, SAMPLE_TEXT, () => setPlaying(deck));
  }

  function playWord(text: string, key: string) {
    const value = text.trim();
    if (!value) return;
    render(deck === PHONE ? readingId : deck, value, () => setPlayingWord(key));
  }

  function saveLexicon(next: Record<string, string>) {
    v.setLexicon(next);
    emitReadAloudSettings({ pronunciation_lexicon: next });
    void api.updateSettings({ pronunciation_lexicon: next }).catch(() => {
      setError("That word list didn't save.");
    });
  }

  function flushSound() {
    if (soundTimer.current) clearTimeout(soundTimer.current);
    soundTimer.current = null;
    const pending = pendingSound.current;
    pendingSound.current = null;
    v.heldSound.current = null;
    if (pending) v.commit({ voice_sounds: { [pending.id]: pending.sound } });
  }

  /** Change the deck voice's sound now on screen, and save it soon (or at once). */
  function shape(change: Partial<VoiceSound>, now = true) {
    const id = deck;
    const next = { ...sound(id), ...change };
    v.setVoiceSounds((all) => ({ ...all, [id]: next }));
    if (id === readingId) {
      // The chat that reads aloud hears it on its next line, before the box answers.
      emitReadAloudSettings({
        brain_answer_speed: next.speed,
        brain_answer_pitch: next.pitch,
        brain_answer_chorus: next.chorus,
        brain_answer_robot: next.robot,
      });
    }
    if (pendingSound.current && pendingSound.current.id !== id) flushSound();
    pendingSound.current = { id, sound: next };
    if (soundTimer.current) clearTimeout(soundTimer.current);
    if (now) flushSound();
    else {
      v.heldSound.current = id;
      soundTimer.current = setTimeout(flushSound, 350);
    }
  }

  function resetSound() {
    const id = deck;
    if (soundTimer.current) clearTimeout(soundTimer.current);
    soundTimer.current = null;
    pendingSound.current = null;
    v.heldSound.current = null;
    v.setVoiceSounds((all) => {
      const { [id]: _gone, ...rest } = all;
      return rest;
    });
    v.commit({ voice_sounds: { [id]: null } });
  }

  /** Let `id` read to you: a box voice on the chip Qwen3 is on now, or the phone's own. */
  function readWith(id: string) {
    flushSound();
    setError("");
    if (id === PHONE) {
      v.setEngine("native");
      v.commit({ brain_read_aloud_engine: "native" });
      return;
    }
    const target = isQwenVoice(id) ? onChip(id, npu) : id;
    const patch: ReadAloudPatch = { brain_answer_voice: target };
    if (v.engine !== "piper") {
      v.setEngine("piper");
      patch.brain_read_aloud_engine = "piper";
    }
    v.setAnswerVoice(target);
    v.commit(patch);
  }

  function narrateWith(id: string) {
    const before = narrator;
    setNarrator(id);
    setError("");
    api.updateSettings({ video_narrator_voice: id }).catch(() => {
      setNarrator(before);
      setError("That narrator didn't save.");
    });
  }

  function moveChip(toNpu: boolean) {
    if (!v.answerVoice) return;
    const target = onChip(v.answerVoice, toNpu);
    v.setAnswerVoice(target);
    v.commit({ brain_answer_voice: target });
  }

  function putOnDeck(id: string) {
    flushSound();
    if (playing && playing !== id) stop();
    setDeckId(id);
    setShaping(false);
  }

  // The pads: your voices, Qwen3's built-ins, Kokoro's, the phone's. Qwen3 by its GPU id.
  const best = v.qwenVoices.filter((id) => !isCloneVoice(id) && !isNpuVoice(id));
  const fast = v.kokoroVoices;
  const keep = new Set([deck, readingId, narratorId]);
  const fastShown =
    moreFast || filter === "fast" ? fast : fast.filter((id, i) => i < FAST_SHOWN || keep.has(id));
  const hiddenFast = fast.length - fastShown.length;
  const canAdd = clonesReady();
  const pads = [
    ...(filter === "all" || filter === "yours" ? mine : []),
    ...(filter === "all" || filter === "best" ? best : []),
    ...(filter === "all" || filter === "fast" ? fastShown : []),
    ...(filter === "all" || filter === "phone" ? [PHONE] : []),
  ];
  const filters: { key: Filter; label: string }[] = [
    { key: "all", label: "All" },
    ...(mine.length > 0 || canAdd ? [{ key: "yours" as const, label: "Yours" }] : []),
    ...(best.length > 0 ? [{ key: "best" as const, label: "Best" }] : []),
    { key: "fast", label: "Fast" },
    { key: "phone", label: "Phone" },
  ];

  const deckName = nameOf(deck);
  const deckQwen = isQwenVoice(deck);
  const deckPhone = deck === PHONE;
  const deckPlaying = playing === deck;
  const reads = deck === readingId;
  const narrates = !deckPhone && deck === narratorId;

  const pad = (id: string) => {
    const roles = [id === readingId, id === narratorId && id !== PHONE].filter(Boolean).length;
    const name = nameOf(id);
    return (
      <button
        key={id}
        type="button"
        className={`vo-card vo-pad${id === deck ? " sel" : ""}`}
        aria-pressed={id === deck}
        aria-label={`${name}, ${summary(id, sound(id))}`}
        onClick={() => putOnDeck(id)}
      >
        <span className={`vo-avatar xs ${tone(id)}`} aria-hidden="true">
          {id === PHONE ? <SmartphoneIcon size={16} /> : initials(name)}
        </span>
        {roles > 0 && (
          <span className="vo-dots" aria-hidden="true">
            {Array.from({ length: roles }, (_, i) => (
              // biome-ignore lint/suspicious/noArrayIndexKey: one dot per role, no identity
              <i key={i} />
            ))}
          </span>
        )}
        <span className="vo-pad-name">{name}</span>
        <span className="vo-pad-meta">{summary(id, sound(id))}</span>
      </button>
    );
  };

  // screen-body is the card's own scroller: without it the page is clipped at the screen's
  // foot once the deck and pads outgrow a phone.
  return (
    <main className="screen-body vo">
      <p className="vo-intro">
        Tune a voice, then plug it into the parts of the app it speaks for.
      </p>

      <section className="vo-card vo-deck" aria-label={`${deckName} on the deck`}>
        <div className="vo-who">
          <span className={`vo-avatar ${tone(deck)}`} aria-hidden="true">
            {deckPhone ? <SmartphoneIcon size={24} /> : initials(deckName)}
          </span>
          <div className="vo-who-t">
            <span className="vo-lab">On the deck</span>
            <span className="vo-big">{deckName}</span>
            <span className="vo-sub">{kindOf(deck)}</span>
          </div>
          <button
            type="button"
            className={`vo-playbig${deckPlaying ? " on" : ""}`}
            aria-label={deckPlaying ? "Stop" : `Hear ${deckName}`}
            disabled={deckPhone}
            onClick={playDeck}
          >
            {deckPlaying ? <StopIcon size={22} /> : <PlayIcon size={22} />}
          </button>
        </div>
        <div className={`vo-scope${deckPlaying ? " live" : ""}`} aria-hidden="true">
          {SCOPE.map((h, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: a fixed decorative row
            <i key={i} style={{ height: h, animationDelay: `${(i % 11) * 70}ms` }} />
          ))}
        </div>
        <span className="vo-line">
          {deckPhone
            ? "The phone speaks it itself, so it can't be heard here."
            : `“${SAMPLE_TEXT}”`}
        </span>

        {shaping ? (
          <>
            <div className="vo-divider" />
            <div className="vo-shape">
              <div>
                <SettingSlider
                  label="Speed"
                  display={deckQwen ? "Its own pace" : `${deckSound.speed.toFixed(2)}×`}
                  min={0.5}
                  max={2}
                  step={0.05}
                  value={deckQwen ? 1 : deckSound.speed}
                  disabled={deckQwen}
                  onInput={(n) => shape({ speed: n }, false)}
                  onCommit={(n) => shape({ speed: n })}
                />
                {deckQwen && (
                  <p className="vo-note">
                    <InfoIcon size={16} />
                    <span>{deckName} sets its own pace. Qwen3 voices don't take a speed.</span>
                  </p>
                )}
              </div>
              {/* Quarter-semitone steps: a whole semitone was too coarse to tune by ear. */}
              <SettingSlider
                label="Pitch"
                display={`${signed(deckSound.pitch)} semitones`}
                min={-12}
                max={12}
                step={0.25}
                value={deckSound.pitch}
                onInput={(n) => shape({ pitch: n }, false)}
                onCommit={(n) => shape({ pitch: n })}
              />
              <div>
                <div className="vo-shape-lab">
                  <span>Effects</span>
                  {!deckPhone && <span className="vo-aside">Mix any</span>}
                </div>
                {deckPhone ? (
                  <p className="vo-note">
                    <SmartphoneIcon size={16} />
                    <span>
                      The phone's voice can't take effects. Speed and pitch go straight to it.
                    </span>
                  </p>
                ) : (
                  <div className="vo-fxs">
                    {(["chorus", "robot"] as const).map((fx) => (
                      <button
                        key={fx}
                        type="button"
                        className={`vo-fx${deckSound[fx] ? " on" : ""}`}
                        aria-pressed={deckSound[fx]}
                        onClick={() => shape({ [fx]: !deckSound[fx] })}
                      >
                        {deckSound[fx] && <CheckIcon size={14} />}
                        {fx === "chorus" ? "Chorus" : "Robot"}
                      </button>
                    ))}
                  </div>
                )}
              </div>
              {deckQwen && reads && (
                <div>
                  <div className="vo-shape-lab">
                    <span>Runs on</span>
                  </div>
                  <PickOne
                    label="Runs on"
                    value={npu ? "npu" : "gpu"}
                    options={[
                      { key: "gpu", label: "Graphics card" },
                      { key: "npu", label: "AI chip" },
                    ]}
                    onPick={(k) => moveChip(k === "npu")}
                  />
                </div>
              )}
              <div className="vo-shape-foot">
                <button
                  type="button"
                  className="vo-btn ghost"
                  disabled={sameSound(deckSound, DEFAULT_SOUND)}
                  onClick={resetSound}
                >
                  <UndoIcon size={16} />
                  Reset to default
                </button>
                <button type="button" className="vo-link" onClick={() => setShaping(false)}>
                  Done
                </button>
              </div>
            </div>
          </>
        ) : (
          <>
            <div className="vo-knobs">
              <div className="vo-knob">
                <span className="vo-knob-k">Speed</span>
                <span className="vo-knob-v">
                  {deckQwen ? "Own pace" : `${deckSound.speed.toFixed(2)}×`}
                </span>
              </div>
              <div className="vo-knob">
                <span className="vo-knob-k">Pitch</span>
                <span className="vo-knob-v">{signed(deckSound.pitch)}</span>
              </div>
              <div className="vo-knob wide">
                <span className="vo-knob-k">Effects</span>
                <span className="vo-knob-v">
                  {deckPhone ? "None" : effectsOf(deckSound) || "None"}
                </span>
              </div>
            </div>
            <button type="button" className="vo-btn tune" onClick={() => setShaping(true)}>
              <SlidersIcon size={16} />
              Shape {deckName}'s sound
            </button>
          </>
        )}

        <div className="vo-divider" />
        <div className="vo-shape-lab">
          <span>{deckName} speaks for</span>
          <span className="vo-aside">Tap to plug in</span>
        </div>
        <div className="vo-routes">
          <button
            type="button"
            className={`vo-route${reads ? " on" : ""}`}
            aria-pressed={reads}
            onClick={() => !reads && readWith(deck)}
          >
            <span className="vo-route-dot">{reads && <CheckIcon size={12} />}</span>
            <span className="vo-route-l">Reading to you</span>
          </button>
          <button
            type="button"
            className={`vo-route${narrates ? " on" : ""}`}
            aria-pressed={narrates}
            disabled={deckPhone || narrator === null}
            onClick={() => {
              // On: back to following read-aloud, unless that is already how it got here.
              if (!narrates) narrateWith(deck);
              else if (narrator) narrateWith("");
            }}
          >
            <span className="vo-route-dot">{narrates && <CheckIcon size={12} />}</span>
            <span className="vo-route-l">Video narrator</span>
          </button>
        </div>
        <p className="vo-note">
          <PersonIcon size={16} />
          <span>
            Puppets, tabletop games and GrowBot personas pick a voice on their own pages, and each
            speaks with its voice's sound from here.
          </span>
        </p>
      </section>
      {(error || v.syncError) && (
        <p className="settings-meta settings-error" role="alert">
          {v.syncError ?? error}
        </p>
      )}

      <div className="vo-sec">
        <span className="vo-lab">Voices</span>
        {mine.length > 0 ? (
          <button type="button" className="vo-link" onClick={() => setManaging(true)}>
            Manage yours
          </button>
        ) : (
          <span className="vo-aside">Tap one to put it on the deck</span>
        )}
      </div>
      <PickOne label="Show voices" value={filter} options={filters} onPick={setFilter} />
      <div className="vo-pads">
        {canAdd && (filter === "all" || filter === "yours") && (
          <button
            type="button"
            className="vo-card vo-pad new"
            aria-expanded={making}
            onClick={() => setMaking((m) => !m)}
          >
            <PlusIcon size={20} />
            <span className="vo-pad-name">Make a voice</span>
            <span className="vo-pad-meta">
              {designReady() ? "Describe · Record · Upload" : "Record · Upload"}
            </span>
          </button>
        )}
        {pads.map(pad)}
        {filter === "all" && hiddenFast > 0 && (
          <button
            type="button"
            className="vo-card vo-pad new more"
            onClick={() => setMoreFast(true)}
          >
            <span className="vo-pad-name">+{hiddenFast} more</span>
            <span className="vo-pad-meta">fast voices</span>
          </button>
        )}
      </div>
      {making && canAdd && (
        <div className="vo-make">
          {designReady() && (
            <button type="button" className="vo-btn" onClick={() => setAdding("describe")}>
              <StarIcon size={16} />
              Describe
            </button>
          )}
          <button type="button" className="vo-btn" onClick={() => setAdding("rec")}>
            <MicIcon size={16} />
            Record
          </button>
          <button type="button" className="vo-btn" onClick={() => setAdding("up")}>
            <UploadIcon size={16} />
            Upload
          </button>
        </div>
      )}
      {v.voices !== null && v.voices.length === 0 && (
        <p className="sl-hint">No voices on the box right now, so the phone's own voice reads.</p>
      )}
      <div className="vo-legend" aria-hidden="true">
        <i /> Speaks for a part of the app
      </div>

      <div className="vo-sec">
        <span className="vo-lab">Who's plugged in where</span>
      </div>
      <div className="vo-card vo-list">
        <button type="button" className="vo-lrow" onClick={() => putOnDeck(readingId)}>
          <ChatIcon size={18} />
          <span className="vo-lrow-t">Reading to you</span>
          <span className="vo-lrow-v">{nameOf(readingId)}</span>
        </button>
        <button
          type="button"
          className="vo-lrow"
          disabled={narrator === null}
          onClick={() => putOnDeck(narratorId)}
        >
          <VideoIcon size={18} />
          <span className="vo-lrow-t">Video narrator</span>
          <span className="vo-lrow-v">
            {narrator ? nameOf(narratorId) : "Same as reading to you"}
          </span>
        </button>
      </div>

      <div className="vo-sec">
        <span className="vo-lab">How to say a word</span>
        <span className="vo-aside">Every voice</span>
      </div>
      <p className="sl-hint vo-empty">
        Spell it how it sounds, with spaces between chunks: “GIF → jiff”.
      </p>
      <WordList
        lexicon={v.lexicon}
        onSave={saveLexicon}
        playingKey={playingWord}
        onPlay={playWord}
        onStop={stop}
      />

      {adding !== null && (
        <AddVoiceSheet
          record={record}
          initialMode={adding}
          onClose={() => setAdding(null)}
          onSaved={(c) => {
            setAdding(null);
            setMaking(false);
            setClones((list) => [...(list ?? []), c]);
            loadClones();
            v.loadVoices();
            putOnDeck(c.voice);
          }}
        />
      )}
      {managing && (
        <PageLayer title="Your voices" onBack={() => setManaging(false)}>
          <VoiceCloneList
            current={v.answerVoice}
            record={record}
            onChanged={() => {
              loadClones();
              v.loadVoices();
            }}
            onUse={(c) => {
              readWith(c.voice);
              putOnDeck(c.voice);
            }}
            onCurrentDeleted={() => {
              setDeckId(null);
              readWith(fast[0] ?? BOX_DEFAULT_VOICE);
            }}
          />
        </PageLayer>
      )}
    </main>
  );
}
