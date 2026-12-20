// jerv's `pronunciation` cards (owner 2026-12-20; binding mock docs/mocks/pronunciation-picker/).
//
// `pronunciation_picker`: how the voice says a word today, then two to four respellings, each
// played alone or in the agent's sentence, with Use and a field to type one's own. The tap is
// the save, through the settings route, so nothing is written that the owner didn't pick.
// While the turn is the chat's last, chips send "More like B" as the owner's next message for
// another round. Once a pick lands the card reads as a receipt with Undo.
//
// `pronunciation_saved`: the receipt for a word jerv saved from a spoken pick, with Undo.
// `pronunciation_removed`: the receipt for a word jerv forgot, with Put back.
//
// Both read the list fresh on mount, so a card reopened later shows what is saved now, not
// what was saved when it was made. Samples play in the voice the owner reads aloud with: the
// box voice, or the phone's own when read-aloud is Native.

import { type ReactNode, useCallback, useContext, useEffect, useRef, useState } from "react";
import { api } from "../../api/client";
import { CheckIcon, PauseSolidIcon, PlaySolidIcon, SpeakerIcon } from "../../components/icons";
import { CoderAskContext } from "../CoderAskCard";
import {
  type SampleVoice,
  applyPronunciation,
  sampleVoice,
  savedKey,
  setPronunciation,
} from "../pronounce";
import { claimPlayer, releasePlayer } from "./chatPlayers";

export const WHERE_IT_APPLIES = ["Chat read-aloud", "Video narration", "Panel", "Notices"];

interface PickOption {
  say: string;
  hint: string;
}

interface Picker {
  word: string;
  current: string | null;
  options: PickOption[];
  recommended: number;
  sentence: string;
}

export function parsePicker(data: Record<string, unknown>): Picker | null {
  const word = typeof data.word === "string" ? data.word.trim() : "";
  if (!word || !Array.isArray(data.options)) return null;
  const options = data.options.slice(0, 4).flatMap((o): PickOption[] => {
    if (!o || typeof o !== "object") return [];
    const { say, hint } = o as Record<string, unknown>;
    if (typeof say !== "string" || !say.trim()) return [];
    return [{ say: say.trim(), hint: typeof hint === "string" ? hint : "" }];
  });
  if (options.length === 0) return null;
  const rec = typeof data.recommended === "number" ? data.recommended : -1;
  return {
    word,
    current: typeof data.current === "string" && data.current ? data.current : null,
    options,
    recommended: rec >= 0 && rec < options.length ? rec : -1,
    sentence: typeof data.sentence === "string" ? data.sentence.trim() : "",
  };
}

const letter = (i: number) => String.fromCharCode(65 + i);

/** The agent's sentence with the word swapped for `say`, or "" when it doesn't hold the word. */
export function inSentence(sentence: string, word: string, say: string): string {
  if (!sentence) return "";
  const swapped = applyPronunciation(sentence, { [word]: say });
  return swapped === sentence ? "" : swapped;
}

/** One sample at a time for the whole card: a tap on the playing row stops it. */
function useSampler() {
  const [voice, setVoice] = useState<SampleVoice | null>(null);
  const [saved, setSaved] = useState<Record<string, string> | null>(null);
  const [playing, setPlaying] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const urlRef = useRef<string | null>(null);
  // Bumped by every stop, so a sample still rendering on the box is dropped when it lands.
  const reqRef = useRef(0);
  // Whether the phone's voice is speaking one of this card's samples, so closing stops it.
  const nativeRef = useRef(false);

  useEffect(() => {
    let stale = false;
    api
      .getSettings()
      .then((s) => {
        if (stale) return;
        const v = sampleVoice(s);
        setVoice(v);
        setSaved(v.lexicon);
      })
      .catch(() => {
        if (!stale) setError("Couldn't read your saved words.");
      });
    return () => {
      stale = true;
    };
  }, []);

  // Refs only, so one stable function serves the unmount cleanup and every tap.
  const stopAudio = useCallback(() => {
    reqRef.current += 1;
    if (nativeRef.current && "speechSynthesis" in window) window.speechSynthesis.cancel();
    nativeRef.current = false;
    const a = audioRef.current;
    if (a) {
      a.pause();
      releasePlayer(a);
    }
    audioRef.current = null;
    if (urlRef.current) URL.revokeObjectURL(urlRef.current);
    urlRef.current = null;
  }, []);
  useEffect(() => stopAudio, [stopAudio]);

  const play = (key: string, text: string) => {
    if (playing === key) {
      stopAudio();
      setPlaying(null);
      return;
    }
    stopAudio();
    setError(null);
    if (!voice) return;
    setPlaying(key);
    const req = reqRef.current;
    const done = () => setPlaying((p) => (p === key ? null : p));
    if (voice.native) {
      if (!("speechSynthesis" in window)) {
        done();
        setError("This device has no voice of its own.");
        return;
      }
      window.speechSynthesis.cancel();
      nativeRef.current = true;
      // The box respells what it renders itself; the phone's voice needs it done here.
      const utt = new SpeechSynthesisUtterance(applyPronunciation(text, saved ?? {}));
      utt.rate = Math.max(0.1, Math.min(10, voice.speed));
      utt.pitch = Math.max(0, Math.min(2, 2 ** (voice.pitch / 12)));
      // Finished on its own: closing the card later must not cancel someone else's speech.
      const end = () => {
        if (reqRef.current === req) nativeRef.current = false;
        done();
      };
      utt.onend = end;
      utt.onerror = end;
      window.speechSynthesis.speak(utt);
      return;
    }
    void api
      .brainTts(voice.voice, text, undefined, voice.speed, undefined, {
        pitch: voice.pitch,
        chorus: voice.chorus,
        robot: voice.robot,
      })
      .then((blob) => {
        // Stopped, switched or closed while the box rendered it.
        if (reqRef.current !== req) return;
        const url = URL.createObjectURL(blob);
        const audio = new Audio(url);
        audioRef.current = audio;
        urlRef.current = url;
        audio.onplay = () => claimPlayer(audio);
        audio.onpause = () => {
          releasePlayer(audio);
          done();
        };
        audio.onended = () => {
          releasePlayer(audio);
          done();
        };
        audio.play().catch(() => {
          done();
          setError("Couldn't play the sample.");
        });
      })
      .catch(() => {
        if (reqRef.current !== req) return;
        done();
        setError("Couldn't reach the box to say it.");
      });
  };

  // One write at a time: the list is read then written whole, so a double tap or a quick Undo
  // must not land out of order.
  const write = (word: string, say: string | null) => {
    if (saving) return;
    setError(null);
    setSaving(true);
    setPronunciation(word, say)
      .then(setSaved)
      .catch(() => setError("Couldn't save. Is the box reachable?"))
      .finally(() => setSaving(false));
  };

  return { voice, saved, playing, error, saving, play, write };
}

function PlayButton({
  on,
  label,
  disabled,
  onClick,
}: {
  on: boolean;
  label: string;
  disabled: boolean;
  onClick: () => void;
}): ReactNode {
  return (
    <button
      type="button"
      className={`tv-pron-play${on ? " on" : ""}`}
      aria-label={`${on ? "Stop" : "Play"} ${label}`}
      aria-pressed={on}
      disabled={disabled}
      onClick={onClick}
    >
      {on ? <PauseSolidIcon size={12} /> : <PlaySolidIcon size={12} />}
    </button>
  );
}

function Receipt({
  word,
  say,
  note,
  playing,
  ready,
  busy,
  onPlay,
  onUndo,
}: {
  word: string;
  say: string;
  note: string;
  playing: boolean;
  ready: boolean;
  busy: boolean;
  onPlay: () => void;
  onUndo: () => void;
}): ReactNode {
  return (
    <>
      <div className="tv-pron-saved">
        <span className="tv-pron-ck" aria-hidden="true">
          <CheckIcon size={14} />
        </span>
        <span className="tv-pron-say">
          <span className="tv-pron-w">{say}</span>
          <span className="tv-pron-hint">{note}</span>
        </span>
        <PlayButton on={playing} label={`${word} as ${say}`} disabled={!ready} onClick={onPlay} />
        <button type="button" className="tv-pron-undo" disabled={busy} onClick={onUndo}>
          Undo
        </button>
      </div>
      <div className="tv-pron-where" aria-label="Where it applies">
        {WHERE_IT_APPLIES.map((w) => (
          <span key={w} className="tv-pron-tag">
            {w}
          </span>
        ))}
      </div>
    </>
  );
}

function Head({ word, badge, ok }: { word: string; badge: string; ok?: boolean }): ReactNode {
  return (
    <div className="tv-pron-head">
      <span className="tv-pron-ic" aria-hidden="true">
        <SpeakerIcon size={15} />
      </span>
      <span className="tv-pron-title">{word}</span>
      <span className={`tv-pron-badge${ok ? " ok" : ""}`}>{badge}</span>
    </div>
  );
}

export function PronunciationPickerCard({ data }: { data: Record<string, unknown> }): ReactNode {
  const pick = parsePicker(data);
  const ask = useContext(CoderAskContext);
  const s = useSampler();
  const [typed, setTyped] = useState("");
  if (!pick) return null;
  const { word, options } = pick;
  const key = s.saved ? savedKey(s.saved, word) : undefined;
  const now = key && s.saved ? s.saved[key] : null;
  // Saved since the card was made: the word now says something other than it did then.
  const picked = now !== null && now !== undefined && now !== pick.current ? now : null;
  const ready = s.voice !== null;
  const live = ask?.live === true && ask.answer === undefined && picked === null;
  const typedSay = typed.trim();

  if (picked !== null) {
    const i = options.findIndex((o) => o.say === picked);
    return (
      <section className="tv-pron" aria-label={`Pronunciation of ${word}`}>
        <Head word={word} badge="Saved" ok />
        <Receipt
          word={word}
          say={picked}
          note={i >= 0 ? `picked ${letter(i)}` : "saved"}
          playing={s.playing === "saved"}
          ready={ready}
          onPlay={() => s.play("saved", picked)}
          busy={s.saving}
          onUndo={() => s.write(word, pick.current)}
        />
        {s.error ? <p className="tv-pron-err">{s.error}</p> : null}
      </section>
    );
  }

  return (
    <section className="tv-pron" aria-label={`Pronunciation of ${word}`}>
      <Head word={`How should I say “${word}”?`} badge={`${options.length} tries`} />
      <div className="tv-pron-row now">
        <span className="tv-pron-lt" aria-hidden="true">
          ·
        </span>
        <span className="tv-pron-say">
          <span className="tv-pron-w">{word}</span>
          <span className="tv-pron-hint">how I say it today</span>
        </span>
        <PlayButton
          on={s.playing === "now"}
          label={`${word} as it is said today`}
          disabled={!ready}
          onClick={() => s.play("now", word)}
        />
      </div>
      {options.map((o, i) => {
        const line = inSentence(pick.sentence, word, o.say);
        const k = `o${i}`;
        return (
          <div key={o.say} className={`tv-pron-row${i === pick.recommended ? " best" : ""}`}>
            <span className="tv-pron-lt" aria-hidden="true">
              {letter(i)}
            </span>
            <span className="tv-pron-say">
              <span className="tv-pron-w">{o.say}</span>
              {o.hint ? <span className="tv-pron-hint">{o.hint}</span> : null}
            </span>
            {line ? (
              <button
                type="button"
                className={`tv-pron-ctx${s.playing === `${k}s` ? " on" : ""}`}
                disabled={!ready}
                aria-label={`Play ${letter(i)} in a sentence`}
                onClick={() => s.play(`${k}s`, line)}
              >
                in a sentence
              </button>
            ) : null}
            <PlayButton
              on={s.playing === k}
              label={`${letter(i)}: ${o.say}`}
              disabled={!ready}
              onClick={() => s.play(k, o.say)}
            />
            <button
              type="button"
              className="tv-pron-use"
              disabled={s.saved === null || s.saving}
              aria-label={`Use ${letter(i)}: ${o.say}`}
              onClick={() => s.write(word, o.say)}
            >
              Use
            </button>
          </div>
        );
      })}
      <div className="tv-pron-typed">
        <input
          value={typed}
          placeholder="Or type how it sounds…"
          aria-label="Type how it sounds"
          maxLength={128}
          onChange={(e) => setTyped(e.target.value)}
        />
        <PlayButton
          on={s.playing === "typed"}
          label="what you typed"
          disabled={!ready || !typedSay}
          onClick={() => s.play("typed", typedSay)}
        />
        <button
          type="button"
          className="tv-pron-use"
          disabled={s.saved === null || s.saving || !typedSay}
          aria-label="Use what you typed"
          onClick={() => s.write(word, typedSay)}
        >
          Use
        </button>
      </div>
      {live ? (
        <div className="tv-pron-more">
          {options.map((o, i) => (
            <button
              key={o.say}
              type="button"
              className="tv-pron-chip"
              // A fixed sentence: model-written text never goes out as the owner's words.
              onClick={() => ask?.send(`More like option ${letter(i)}.`)}
            >
              More like {letter(i)}
            </button>
          ))}
          <button
            type="button"
            className="tv-pron-chip"
            onClick={() => ask?.send("None of these sound right. Try others.")}
          >
            None of these
          </button>
        </div>
      ) : null}
      {s.error ? <p className="tv-pron-err">{s.error}</p> : null}
    </section>
  );
}

export function PronunciationSavedCard({ data }: { data: Record<string, unknown> }): ReactNode {
  const word = typeof data.word === "string" ? data.word.trim() : "";
  const say = typeof data.say === "string" ? data.say.trim() : "";
  const previous = typeof data.previous === "string" && data.previous ? data.previous : null;
  const s = useSampler();
  if (!word || !say) return null;
  const key = s.saved ? savedKey(s.saved, word) : undefined;
  const now = key && s.saved ? s.saved[key] : null;
  // Undone (or changed since): offer the save again rather than an Undo that does nothing.
  if (s.saved !== null && now !== say) {
    return (
      <section className="tv-pron" aria-label={`Pronunciation of ${word}`}>
        <Head word={word} badge="Not in use" />
        <div className="tv-pron-row now">
          <span className="tv-pron-say">
            <span className="tv-pron-w">{say}</span>
            <span className="tv-pron-hint">{now ? `now said as ${now}` : "undone"}</span>
          </span>
          <button
            type="button"
            className="tv-pron-use"
            disabled={s.saving}
            onClick={() => s.write(word, say)}
          >
            Use again
          </button>
        </div>
        {s.error ? <p className="tv-pron-err">{s.error}</p> : null}
      </section>
    );
  }
  return (
    <section className="tv-pron" aria-label={`Pronunciation of ${word}`}>
      <Head word={word} badge="Saved" ok />
      <Receipt
        word={word}
        say={say}
        note={previous ? `was ${previous}` : "saved by voice"}
        playing={s.playing === "saved"}
        ready={s.voice !== null}
        onPlay={() => s.play("saved", say)}
        busy={s.saving}
        onUndo={() => s.write(word, previous)}
      />
      {s.error ? <p className="tv-pron-err">{s.error}</p> : null}
    </section>
  );
}

export function PronunciationRemovedCard({ data }: { data: Record<string, unknown> }): ReactNode {
  const word = typeof data.word === "string" ? data.word.trim() : "";
  const previous = typeof data.previous === "string" ? data.previous.trim() : "";
  const s = useSampler();
  if (!word || !previous) return null;
  const key = s.saved ? savedKey(s.saved, word) : undefined;
  const now = key !== undefined ? s.saved?.[key] : undefined;
  const back = now === previous;
  // Saved again with another respelling since: say so, and don't offer to overwrite it.
  const moved = now !== undefined && !back;
  return (
    <section className="tv-pron" aria-label={`Pronunciation of ${word}`}>
      <Head word={word} badge={back ? "Saved" : "Removed"} ok={back} />
      <div className="tv-pron-row now">
        <span className="tv-pron-say">
          <span className="tv-pron-w">{previous}</span>
          <span className="tv-pron-hint">
            {back ? "back in use" : moved ? `now said as ${now}` : "no longer used"}
          </span>
        </span>
        {back || moved ? null : (
          <button
            type="button"
            className="tv-pron-use"
            disabled={s.saved === null || s.saving}
            onClick={() => s.write(word, previous)}
          >
            Put back
          </button>
        )}
      </div>
      {s.error ? <p className="tv-pron-err">{s.error}</p> : null}
    </section>
  );
}
