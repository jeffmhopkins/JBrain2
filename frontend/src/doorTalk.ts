// The front-door conversation's plain parts (docs/plans/DOOR_TALK_PLAN.md A4): what a tapped
// door notification opens, the WAV the owner's held-to-talk clip goes up as, and the words the
// takeover screen and the Visitors list show. Apart from the screen so each is tested alone.

import type { DoorLine, DoorTalk } from "./api/client";

/** A door notification's ref is `<camera id>:<talk id>` (backend doortalk/engine.py `_note`). */
const DOOR_REF = /^([0-9a-f]{12}):([0-9a-f-]{36})$/;

export function doorTarget(kind: string, ref: string): { camera: string; talk: string } | null {
  if (kind !== "door_talk") return null;
  const m = DOOR_REF.exec(ref);
  return m?.[1] && m[2] ? { camera: m[1], talk: m[2] } : null;
}

/** Signed 16-bit mono PCM (what `voiceMessage.startRecording` hands back) in a WAV file. */
export function wavFromPcm16(pcm: ArrayBuffer, rate: number): Blob {
  const head = new DataView(new ArrayBuffer(44));
  const tag = (at: number, word: string) => {
    for (let i = 0; i < 4; i++) head.setUint8(at + i, word.charCodeAt(i));
  };
  tag(0, "RIFF");
  head.setUint32(4, 36 + pcm.byteLength, true);
  tag(8, "WAVE");
  tag(12, "fmt ");
  head.setUint32(16, 16, true);
  head.setUint16(20, 1, true);
  head.setUint16(22, 1, true);
  head.setUint32(24, rate, true);
  head.setUint32(28, rate * 2, true);
  head.setUint16(32, 2, true);
  head.setUint16(34, 16, true);
  tag(36, "data");
  head.setUint32(40, pcm.byteLength, true);
  return new Blob([head.buffer, pcm], { type: "audio/wav" });
}

export function speaker(who: string): string {
  if (who === "jerv") return "Jerv";
  if (who === "owner") return "You";
  return "Visitor";
}

/** The owner's held-to-talk clip has no words of its own on the record. */
export function lineText(line: DoorLine): string {
  return line.who === "owner" && line.text === "(spoke)" ? "Spoke aloud" : line.text;
}

/** m:ss since `from`, for the recording badge. */
export function clockLabel(fromIso: string, now: number): string {
  const s = Math.max(0, Math.floor((now - Date.parse(fromIso)) / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

export function lengthLabel(seconds: number): string {
  const s = Math.round(seconds);
  if (s < 60) return `${s} s`;
  const rest = s % 60;
  return rest ? `${Math.floor(s / 60)} min ${rest} s` : `${Math.floor(s / 60)} min`;
}

const ENDED: Record<string, string> = {
  silence: "the visitor went quiet",
  ended: "ended",
  stopped: "stopped",
  camera: "the camera stopped answering",
  error: "something went wrong",
  exchanges: "jerv wrapped up",
  time: "ran out of time",
};

/** Who talked, as the Visitors list says it: "jerv", "you", or "jerv, then you". */
export function whoTalked(talk: DoorTalk): string {
  const jerv = talk.lines.some((l) => l.who === "jerv");
  const owner = talk.lines.some((l) => l.who === "owner") || talk.taken_over;
  if (jerv && owner) {
    const first = talk.lines.find((l) => l.who === "jerv" || l.who === "owner");
    return first?.who === "owner" ? "you, then jerv" : "jerv, then you";
  }
  return owner ? "you" : "jerv";
}

/** The Visitors row's small line: when, how long, who, and how it ended. */
export function talkFacts(talk: DoorTalk, time: (iso: string) => string): string {
  const parts = [time(talk.created_at)];
  if (talk.audio_s) parts.push(lengthLabel(talk.audio_s));
  parts.push(whoTalked(talk));
  const end = ENDED[talk.end_reason];
  if (!talk.live && end && talk.end_reason !== "ended") parts.push(end);
  return parts.join(" · ");
}
