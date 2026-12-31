// The box's voices (deploy/tts-stt/tts_server.py), named for people: shared by the read-aloud
// picker in Settings and each GrowBot persona's voice picker. Kokoro's are "kokoro-<voice>";
// Qwen3-TTS's (the opt-in engine) are "qwen3-<speaker>". A "qwen3-npu-<speaker>" id is one saved
// while the NPU was offered (owner, 2026-12-31: it slowed the chat model); the box speaks it on
// the GPU.
// A voice the owner cloned from a recording is "qwen3-clone-<uuid>" / "qwen3-npu-clone-<uuid>",
// named by the owner: its name comes with the box's voice list (rememberVoiceNames).

/** What tts-stt renders when it is given no voice (its CURATED_KOKORO_VOICES[0]). */
export const BOX_DEFAULT_VOICE = "kokoro-af_heart";

// Accent and gender from the voice id's prefix (af_ = American female, and so on).
const KOKORO_ACCENT: Record<string, string> = {
  af: "American F",
  am: "American M",
  bf: "British F",
  bm: "British M",
};

export const QWEN_PREFIX = "qwen3-";

/** Each Qwen3-TTS speaker's native language: all of them speak English, the rest with an accent. */
const QWEN_NATIVE: Record<string, string> = {
  ryan: "English",
  aiden: "English",
  vivian: "Chinese",
  serena: "Chinese",
  uncle_fu: "Chinese",
  dylan: "Chinese",
  eric: "Chinese",
  ono_anna: "Japanese",
  sohee: "Korean",
};

export function isQwenVoice(id: string): boolean {
  return id.startsWith(QWEN_PREFIX);
}

const CLONE = /^qwen3-(npu-)?clone-[0-9a-f-]{36}$/;

export function isCloneVoice(id: string): boolean {
  return CLONE.test(id);
}

export function isNpuVoice(id: string): boolean {
  return id.startsWith(`${QWEN_PREFIX}npu-`);
}

/** The same Qwen3 voice on the other chip: "qwen3-ryan" <-> "qwen3-npu-ryan". */
export function onChip(id: string, npu: boolean): string {
  if (!isQwenVoice(id) || isNpuVoice(id) === npu) return id;
  const rest = id.slice(QWEN_PREFIX.length + (npu ? 0 : "npu-".length));
  return `${QWEN_PREFIX}${npu ? "npu-" : ""}${rest}`;
}

// The owner's names for their cloned voices, and whether the box can clone (Qwen3-TTS Base
// installed), from the last voice list the box sent.
const cloneNames = new Map<string, string>();
let canClone = false;
let canDesign = false;

/** The box's latest word: it replaces the names, so a deleted voice's name goes with it. */
export function rememberVoiceNames(
  names: Record<string, string>,
  clones = canClone,
  design = canDesign,
): void {
  cloneNames.clear();
  for (const [id, name] of Object.entries(names)) cloneNames.set(id, name);
  canClone = clones;
  canDesign = clones && design;
}

/** Whether the box has the voice designer (VoiceDesign, beside Base), for Add a voice's Describe. */
export function designReady(): boolean {
  return canDesign;
}

export function clonesReady(): boolean {
  return canClone;
}

/** "qwen3-uncle_fu" -> "Uncle Fu · Chinese". A voice saved while the NPU was offered,
 *  "qwen3-npu-ryan", reads as its GPU twin, which is what speaks it now. */
function qwenLabel(id: string): string {
  let code = id.slice(QWEN_PREFIX.length);
  if (code.startsWith("npu-")) code = code.slice("npu-".length);
  const name = code
    .split("_")
    .map((w) => (w ? w.charAt(0).toUpperCase() + w.slice(1) : w))
    .join(" ");
  const native = QWEN_NATIVE[code];
  return [name || id, native].filter(Boolean).join(" · ");
}

/** "kokoro-af_heart" -> "Heart · American F". An id without the accent prefix (a blend such
 *  as "kokoro-narrator") reads as "Kokoro · Narrator". */
export function voiceLabel(id: string): string {
  if (isCloneVoice(id)) {
    return cloneNames.get(id) ?? cloneNames.get(onChip(id, false)) ?? "Your voice";
  }
  if (isQwenVoice(id)) return qwenLabel(id);
  const code = id.startsWith("kokoro-") ? id.slice("kokoro-".length) : id;
  const m = /^([ab][fm])_(.+)$/.exec(code);
  const raw = (m?.[2] ?? code).replace(/_/g, " ");
  const name = raw ? raw.charAt(0).toUpperCase() + raw.slice(1) : id;
  const prefix = m?.[1];
  const accent = prefix ? KOKORO_ACCENT[prefix] : undefined;
  return accent ? `${name} · ${accent}` : `Kokoro · ${name}`;
}
