// The owner's word list on the device side. The box applies it to every clip it renders
// (api/brain.py `apply_pronunciation`); the phone's own voice never reaches the box, so Native
// read-aloud and the pronunciation card respell here with the same rule: whole word, any case,
// the longest entry first so "Merritt Island" wins over "Merritt".

import { api } from "../api/client";
import type { AppSettings } from "../api/client";
import { emitReadAloudSettings } from "./readAloudBus";

function escapeRe(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

export function applyPronunciation(text: string, lexicon: Record<string, string>): string {
  const words = Object.keys(lexicon).filter((w) => w.trim() !== "");
  if (words.length === 0) return text;
  words.sort((a, b) => b.length - a.length);
  const lower = new Map(words.map((w) => [w.toLowerCase(), lexicon[w] ?? w]));
  // Python's \b knows every letter; JS's knows only ASCII, so "Zoë" would never match. The
  // lookarounds are the box's word boundary in Unicode, so "Titusvilles" is still left alone.
  const re = new RegExp(
    `(?<![\\p{L}\\p{N}_])(?:${words.map(escapeRe).join("|")})(?![\\p{L}\\p{N}_])`,
    "giu",
  );
  return text.replace(re, (m) => lower.get(m.toLowerCase()) ?? m);
}

/** The saved spelling of `word`: the list matches in any case, so one word is one entry. */
export function savedKey(lexicon: Record<string, string>, word: string): string | undefined {
  const low = word.toLowerCase();
  return Object.keys(lexicon).find((k) => k.toLowerCase() === low);
}

/** Replace `word` with `say` in the owner's list (or drop it when `say` is null), write the
 *  whole map (PUT /api/settings replaces it), and tell the mounted read-aloud hook. Reads the
 *  list fresh first so an edit made elsewhere since the card loaded is kept. */
export async function setPronunciation(
  word: string,
  say: string | null,
): Promise<Record<string, string>> {
  const current = (await api.getSettings()).pronunciation_lexicon ?? {};
  const next: Record<string, string> = {};
  const key = savedKey(current, word) ?? word;
  for (const [w, s] of Object.entries(current)) if (w !== key) next[w] = s;
  if (say !== null) next[key] = say;
  const saved = await api.updateSettings({ pronunciation_lexicon: next });
  const lexicon = saved.pronunciation_lexicon ?? next;
  emitReadAloudSettings({ pronunciation_lexicon: lexicon });
  return lexicon;
}

/** How a card speaks a sample: the box voice the owner reads aloud with, or the phone's own
 *  voice when read-aloud is set to Native, so what they pick is what they will hear. */
export interface SampleVoice {
  native: boolean;
  voice: string;
  speed: number;
  pitch: number;
  chorus: boolean;
  robot: boolean;
  lexicon: Record<string, string>;
}

export function sampleVoice(s: AppSettings): SampleVoice {
  return {
    native: s.brain_read_aloud_engine === "native",
    voice: s.brain_answer_voice || "kokoro-af_heart",
    speed: s.brain_answer_speed ?? 1,
    pitch: s.brain_answer_pitch ?? 0,
    chorus: s.brain_answer_chorus ?? false,
    robot: s.brain_answer_robot ?? false,
    lexicon: s.pronunciation_lexicon ?? {},
  };
}
