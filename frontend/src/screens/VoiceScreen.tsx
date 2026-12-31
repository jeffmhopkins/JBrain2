// The Voice card (docs/mocks/voice-studio/voice-a-one-page.html, owner's pick 2026-12-31):
// read-aloud as one friendly page instead of a stack of settings lines. Who reads to you and
// a play button on top, your voices and the built-in ones as cards to tap, a button for each
// way to add a voice, and one row into everything else (Server settings → Voice's lines). Whether
// a chat reads aloud is that chat's own switch, in its Settings tab (migration 0441).

import { type ReactNode, useEffect, useRef, useState } from "react";
import type { ReadAloudPatch } from "../agent/readAloudBus";
import { type VoiceClone, api } from "../api/client";
import { PageLayer } from "../components/PageLayer";
import { type AddMode, AddVoiceSheet, VoiceCloneList } from "../components/VoiceClones";
import {
  MicIcon,
  PlayIcon,
  SlidersIcon,
  StarIcon,
  StopIcon,
  UploadIcon,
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
import { VoiceLines, useVoiceSettings } from "./VoiceSettings";
import "./voice.css";

// Content-free, like Voice settings' sample: what a voice sounds like reading to you.
export const SAMPLE_TEXT = "Here's what I found in your notes today.";

const SAMPLE_FAILED = "Couldn't play that voice. Is the box reachable?";

function initials(name: string): string {
  const words = name.split(/[\s,·()]+/).filter(Boolean);
  return words
    .slice(0, 2)
    .map((w) => w[0]?.toUpperCase() ?? "")
    .join("");
}

// A fixed, decorative level line under the current voice: the mock's look, no meaning.
const WAVE = Array.from(
  { length: 40 },
  (_, i) => 5 + Math.round(18 * Math.abs(Math.sin(i * 0.9 + 2))),
);

/** A voice's own name: "Ryan" of "Ryan · GPU", "Narrator" of the blend "Kokoro · Narrator". */
function shortName(id: string): string {
  const parts = voiceLabel(id).split(" · ");
  return (parts[0] === "Kokoro" ? parts[parts.length - 1] : parts[0]) ?? id;
}

interface Card {
  /** The voice id read-aloud saves (the GPU id for Qwen3; the chip is applied on use). */
  id: string;
  name: string;
  clone: boolean;
}

export function VoiceScreen({ record }: { record?: StartLine } = {}): ReactNode {
  const v = useVoiceSettings();
  const [clones, setClones] = useState<VoiceClone[] | null>(null);
  const [adding, setAdding] = useState<AddMode | null>(null);
  const [page, setPage] = useState<"sound" | "mine" | null>(null);
  const [playing, setPlaying] = useState<string | null>(null);
  const [error, setError] = useState("");
  const audio = useRef<HTMLAudioElement | null>(null);
  const url = useRef<string | null>(null);
  const playSeq = useRef(0);

  // biome-ignore lint/correctness/useExhaustiveDependencies: once, on open; apply is setters
  useEffect(() => {
    let stale = false;
    api
      .getSettings()
      .then((s) => {
        if (!stale) v.apply(s);
      })
      .catch(() => {
        if (!stale) v.applyDefaults();
      });
    loadClones();
    return () => {
      stale = true;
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

  // Each pushed page has its own player: the card's sample stops before one opens.
  function openPage(p: "sound" | "mine") {
    stop();
    setPage(p);
  }

  function changed() {
    loadClones();
    v.loadVoices();
  }

  function stop() {
    playSeq.current++;
    audio.current?.pause();
    audio.current = null;
    if (url.current) URL.revokeObjectURL(url.current);
    url.current = null;
    setPlaying(null);
  }

  // Each voice reads the same line with the owner's speed and effects, so a tap here is what
  // read-aloud will sound like.
  function play(id: string) {
    const key = isQwenVoice(id) ? onChip(id, false) : id;
    if (playing === key) {
      stop();
      return;
    }
    stop();
    setError("");
    const seq = playSeq.current;
    setPlaying(key);
    const fx = { pitch: v.pitch ?? 0, chorus: v.chorus ?? false, robot: v.robot ?? false };
    api
      .brainTts(
        isQwenVoice(id) ? onChip(id, npu) : id,
        SAMPLE_TEXT,
        undefined,
        v.speed ?? 1,
        undefined,
        fx,
      )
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
        setPlaying(null);
        setError(SAMPLE_FAILED);
      });
  }

  const qwen = v.model === "qwen3";
  const npu = qwen && isNpuVoice(v.answerVoice ?? "");

  /** Read aloud in `id`: a box voice, on the chip Qwen3 is on now. */
  function use(id: string) {
    const target = isQwenVoice(id) ? onChip(id, npu) : id;
    const patch: ReadAloudPatch = { brain_answer_voice: target };
    if (v.engine !== "piper") {
      v.setEngine("piper");
      patch.brain_read_aloud_engine = "piper";
    }
    setError("");
    v.setAnswerVoice(target);
    v.commit(patch);
  }

  const current = v.answerVoice ?? "";
  const gpuCurrent = isQwenVoice(current) ? onChip(current, false) : current;
  const cloneOf = (id: string) => (clones ?? []).find((c) => c.voice === id || c.voice_npu === id);
  const mine: Card[] = (clones ?? []).map((c) => ({ id: c.voice, name: c.name, clone: true }));
  // The built-ins of the engine in use; Kokoro's when the phone's own voice reads.
  const builtIns: Card[] = (qwen ? v.qwenVoices : v.kokoroVoices)
    .filter((id) => !isCloneVoice(id) && !isNpuVoice(id))
    .map((id) => ({ id, name: shortName(id), clone: false }));

  const native = v.model === "native";
  const currentName = native
    ? "Phone voice"
    : (cloneOf(current)?.name ?? (current ? shortName(current) : "…"));
  const currentSub = native
    ? "This phone's own voice. Pick a voice below to read on the box."
    : qwen
      ? `Qwen3 · ${npu ? "AI chip" : "graphics chip"}`
      : v.model === "kokoro"
        ? "Kokoro"
        : "";
  const canAdd = clonesReady();
  const showMine = canAdd || mine.length > 0;
  const effects = [v.chorus && "chorus", v.robot && "robot"].filter(Boolean).join(" + ");
  const soundSummary = [
    `${(v.speed ?? 1).toFixed(2)}×`,
    `pitch ${(v.pitch ?? 0) > 0 ? "+" : ""}${v.pitch ?? 0}`,
    effects,
  ]
    .filter(Boolean)
    .join(" · ");

  const card = (c: Card) => {
    const on = !native && gpuCurrent === c.id;
    const isPlaying = playing === c.id;
    return (
      <div key={c.id} className={`vo-card vo-vcard${on ? " on" : ""}`}>
        <button
          type="button"
          className="vo-vcard-use"
          aria-pressed={on}
          aria-label={on ? `${c.name}, reading to you` : `Use ${c.name}`}
          onClick={() => use(c.id)}
        >
          <span className={`vo-avatar sm ${c.clone ? "violet" : "steel"}`} aria-hidden="true">
            {initials(c.name)}
          </span>
          <span className="vo-vcard-name">{c.name}</span>
          <span className={`vo-chip${c.clone ? " violet" : ""}`}>
            {c.clone ? "Yours" : "Built in"}
          </span>
        </button>
        <button
          type="button"
          className={`vo-pbtn${isPlaying ? " on" : ""}`}
          aria-label={isPlaying ? `Stop ${c.name}` : `Hear ${c.name}`}
          onClick={() => play(c.id)}
        >
          {isPlaying ? <StopIcon size={14} /> : <PlayIcon size={14} />}
        </button>
      </div>
    );
  };

  const heroPlaying = playing !== null && playing === gpuCurrent;
  return (
    <div className="vo">
      <section className="vo-card vo-hero" aria-label="Reading to you">
        <div className="vo-who">
          <span
            className={`vo-avatar ${isCloneVoice(current) ? "violet" : "steel"}`}
            aria-hidden="true"
          >
            {native ? <MicIcon size={22} /> : initials(currentName)}
          </span>
          <div className="vo-who-t">
            <span className="vo-lab">Reading to you</span>
            <span className="vo-big">{currentName}</span>
            {currentSub && <span className="vo-sub">{currentSub}</span>}
          </div>
          <button
            type="button"
            className={`vo-playbig${heroPlaying ? " on" : ""}`}
            aria-label={heroPlaying ? "Stop" : "Hear it"}
            disabled={native || !current}
            onClick={() => play(current)}
          >
            {heroPlaying ? <StopIcon size={20} /> : <PlayIcon size={20} />}
          </button>
        </div>
        <div className="vo-wave" aria-hidden="true">
          {WAVE.map((h, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: a fixed decorative row
            <i key={i} style={{ height: h }} />
          ))}
        </div>
      </section>
      {(error || v.syncError) && (
        <p className="settings-meta settings-error" role="alert">
          {v.syncError ?? error}
        </p>
      )}

      {showMine && (
        <>
          <div className="vo-sec">
            <span className="vo-lab">Your voices</span>
            {mine.length > 0 && (
              <button
                type="button"
                className="vo-link"
                aria-label="Edit your voices"
                onClick={() => openPage("mine")}
              >
                Edit
              </button>
            )}
          </div>
          {clones === null ? (
            <p className="sl-hint">…</p>
          ) : mine.length === 0 ? (
            <p className="sl-hint vo-empty">
              None yet. Make one below: it reads to you like any other voice.
            </p>
          ) : (
            <div className="vo-rail">{mine.map(card)}</div>
          )}
        </>
      )}
      {canAdd && (
        <>
          <div className="vo-sec">
            <span className="vo-lab">Add a voice</span>
          </div>
          <div className="vo-tiles">
            {designReady() && (
              <button
                type="button"
                className="vo-card vo-tile amber"
                onClick={() => setAdding("describe")}
              >
                <StarIcon size={24} />
                <span>Describe</span>
              </button>
            )}
            <button
              type="button"
              className="vo-card vo-tile violet"
              onClick={() => setAdding("rec")}
            >
              <MicIcon size={24} />
              <span>Record</span>
            </button>
            <button type="button" className="vo-card vo-tile steel" onClick={() => setAdding("up")}>
              <UploadIcon size={24} />
              <span>Upload</span>
            </button>
          </div>
        </>
      )}

      {builtIns.length > 0 && (
        <>
          <div className="vo-sec">
            <span className="vo-lab">Built in</span>
          </div>
          <div className="vo-rail">{builtIns.map(card)}</div>
        </>
      )}
      {v.voices !== null && v.voices.length === 0 && (
        <p className="sl-hint">No voices on the box right now, so the phone's own voice reads.</p>
      )}

      <NarratorRow
        voices={[
          ...v.kokoroVoices,
          ...v.qwenVoices.filter((id) => !isCloneVoice(id) && !isNpuVoice(id)),
          ...mine.map((c) => c.id),
        ]}
      />

      <button type="button" className="vo-card vo-row" onClick={() => openPage("sound")}>
        <SlidersIcon size={20} />
        <span className="vo-row-t">
          <span>How it sounds</span>
          <span className="vo-sub">Speed, pitch, effects, engine, how to say a word</span>
        </span>
        <span className="vo-row-v">{soundSummary}</span>
      </button>

      {adding !== null && (
        <AddVoiceSheet
          record={record}
          initialMode={adding}
          onClose={() => setAdding(null)}
          onSaved={(c) => {
            setAdding(null);
            setClones((list) => [...(list ?? []), c]);
            changed();
            use(c.voice);
          }}
        />
      )}
      {page === "sound" && (
        <PageLayer title="How it sounds" onBack={() => setPage(null)}>
          <VoiceLines v={v} />
        </PageLayer>
      )}
      {page === "mine" && (
        <PageLayer title="Your voices" onBack={() => setPage(null)}>
          <VoiceCloneList
            current={v.answerVoice}
            record={record}
            onChanged={changed}
            onUse={(c) => use(c.voice)}
            onCurrentDeleted={() => {
              const first = builtIns[0]?.id;
              use(first ?? BOX_DEFAULT_VOICE);
            }}
          />
        </PageLayer>
      )}
    </div>
  );
}

/** The voice a video's narration speaks in, apart from read-aloud (owner, 2026-12-31:
 *  "things like puppets and narrators, we might have go through the new TTS engine").
 *  A puppet in a video always speaks in its own voice, whatever this says. */
function NarratorRow({ voices }: { voices: string[] }) {
  const [narrator, setNarrator] = useState<string | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    api.getSettings().then(
      (s) => live && setNarrator(s.video_narrator_voice ?? ""),
      () => live && setNarrator(""),
    );
    return () => {
      live = false;
    };
  }, []);
  function pick(id: string) {
    const before = narrator;
    setNarrator(id);
    setError("");
    api.updateSettings({ video_narrator_voice: id }).catch(() => {
      setNarrator(before);
      setError("That narrator didn't save.");
    });
  }
  const listed = narrator && !voices.includes(narrator) ? [narrator, ...voices] : voices;
  return (
    <div className="vo-card vo-row vo-narrator">
      <MicIcon size={20} />
      <label className="vo-row-t" htmlFor="vo-narrator">
        <span>Video narrator</span>
        <span className="vo-sub">
          {error || "Who tells a video's story. Puppets use their own."}
        </span>
      </label>
      <select
        id="vo-narrator"
        value={narrator ?? ""}
        disabled={narrator === null}
        onChange={(e) => pick(e.target.value)}
      >
        <option value="">Same as read-aloud</option>
        {listed.map((id) => (
          <option key={id} value={id}>
            {voiceLabel(id)}
          </option>
        ))}
      </select>
    </div>
  );
}
