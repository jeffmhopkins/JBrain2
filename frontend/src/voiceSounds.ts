// Each voice's own sound (Voice → the deck; backend jbrain/voice_sounds.py), for the places that
// preview a voice outside the Voice screen, so a sample sounds like the voice will.

import { type VoiceSound, api } from "./api/client";
import { isQwenVoice, onChip } from "./voices";

export const DEFAULT_SOUND: VoiceSound = { speed: 1, pitch: 0, chorus: false, robot: false };

// One read serves a burst of samples; a minute later a change on the Voice screen shows.
const FRESH_MS = 60_000;
let cached: { at: number; sounds: Promise<Record<string, VoiceSound>> } | null = null;

export function loadVoiceSounds(): Promise<Record<string, VoiceSound>> {
  if (cached && Date.now() - cached.at < FRESH_MS) return cached.sounds;
  const sounds = api.getSettings().then(
    (s) => s.voice_sounds ?? {},
    () => ({}),
  );
  cached = { at: Date.now(), sounds };
  return sounds;
}

/** Drop the cached read (a test, or after a change). */
export function forgetVoiceSounds(): void {
  cached = null;
}

/** A voice's sound: a Qwen3 voice by its GPU id, one sound on either chip. */
export function soundOf(sounds: Record<string, VoiceSound>, voice: string): VoiceSound {
  return sounds[isQwenVoice(voice) ? onChip(voice, false) : voice] ?? DEFAULT_SOUND;
}
