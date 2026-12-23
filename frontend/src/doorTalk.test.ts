import { describe, expect, it } from "vitest";
import type { DoorTalk } from "./api/client";
import { notificationTarget } from "./cameraMotion";
import {
  clockLabel,
  doorTarget,
  lengthLabel,
  lineText,
  speaker,
  talkFacts,
  wavFromPcm16,
  whoTalked,
} from "./doorTalk";

const TALK = "0b6c1f0e-2a4d-4f7e-9c11-3d5e7a9b1c2d";

function talk(over: Partial<DoorTalk> = {}): DoorTalk {
  return {
    id: TALK,
    camera_id: "a1b2c3d4e5f6",
    camera_name: "Porch",
    event_id: null,
    started_by: "motion",
    live: false,
    taken_over: false,
    end_reason: "silence",
    summary: "",
    lines: [{ who: "jerv", text: "Hi" }],
    audio_s: 80,
    created_at: "2026-12-23T16:42:00Z",
    ended_at: "2026-12-23T16:43:20Z",
    ...over,
  };
}

describe("a door notification", () => {
  it("opens its camera's live view, and only for a ref the box made", () => {
    const door = { camera: "a1b2c3d4e5f6", talk: TALK };
    expect(doorTarget("door_talk", `a1b2c3d4e5f6:${TALK}`)).toEqual(door);
    expect(notificationTarget("door_talk", `a1b2c3d4e5f6:${TALK}`)).toEqual({ door });
    expect(doorTarget("camera_motion", `a1b2c3d4e5f6:${TALK}`)).toBeNull();
    expect(doorTarget("door_talk", "a1b2c3d4e5f6")).toBeNull();
    expect(doorTarget("door_talk", `../settings:${TALK}`)).toBeNull();
    expect(notificationTarget("door_talk", "e1")).toBeNull();
  });
});

describe("the held-to-talk clip", () => {
  it("is a 16-bit mono WAV at the rate it was recorded", async () => {
    const pcm = new Int16Array([1, -1, 300]).buffer;
    const wav = wavFromPcm16(pcm, 16000);
    expect(wav.type).toBe("audio/wav");
    // jsdom's Blob has no arrayBuffer(); a FileReader reads it the same.
    const buffer = await new Promise<ArrayBuffer>((resolve) => {
      const r = new FileReader();
      r.onload = () => resolve(r.result as ArrayBuffer);
      r.readAsArrayBuffer(wav);
    });
    const bytes = new DataView(buffer);
    const word = (at: number) =>
      String.fromCharCode(...[0, 1, 2, 3].map((i) => bytes.getUint8(at + i)));
    expect([word(0), word(8), word(12), word(36)]).toEqual(["RIFF", "WAVE", "fmt ", "data"]);
    expect(bytes.getUint32(4, true)).toBe(36 + 6);
    expect(bytes.getUint16(22, true)).toBe(1);
    expect(bytes.getUint32(24, true)).toBe(16000);
    expect(bytes.getUint32(28, true)).toBe(32000);
    expect(bytes.getUint16(34, true)).toBe(16);
    expect(bytes.getUint32(40, true)).toBe(6);
    expect(bytes.getInt16(48, true)).toBe(300);
  });
});

describe("the words", () => {
  it("names who spoke and says a clip was spoken", () => {
    expect([speaker("jerv"), speaker("owner"), speaker("visitor")]).toEqual([
      "Jerv",
      "You",
      "Visitor",
    ]);
    expect(lineText({ who: "owner", text: "(spoke)" })).toBe("Spoke aloud");
    expect(lineText({ who: "owner", text: "On my way" })).toBe("On my way");
    expect(lineText({ who: "visitor", text: "(spoke)" })).toBe("(spoke)");
  });

  it("times the recording and its length", () => {
    const from = "2026-12-23T16:42:00Z";
    expect(clockLabel(from, Date.parse(from) + 65_000)).toBe("1:05");
    expect(clockLabel(from, Date.parse(from) - 5_000)).toBe("0:00");
    expect([lengthLabel(9), lengthLabel(60), lengthLabel(80)]).toEqual([
      "9 s",
      "1 min",
      "1 min 20 s",
    ]);
  });

  it("says who talked, in order", () => {
    expect(whoTalked(talk())).toBe("jerv");
    expect(whoTalked(talk({ lines: [], taken_over: true }))).toBe("you");
    expect(
      whoTalked(
        talk({
          lines: [
            { who: "jerv", text: "Hi" },
            { who: "owner", text: "(spoke)" },
          ],
        }),
      ),
    ).toBe("jerv, then you");
    expect(
      whoTalked(
        talk({
          lines: [
            { who: "owner", text: "Hello" },
            { who: "jerv", text: "Hi" },
          ],
        }),
      ),
    ).toBe("you, then jerv");
  });

  it("gives a row its facts, and how it ended unless plainly", () => {
    const at = () => "16:42";
    expect(talkFacts(talk(), at)).toBe("16:42 · 1 min 20 s · jerv · the visitor went quiet");
    expect(talkFacts(talk({ end_reason: "ended", audio_s: null }), at)).toBe("16:42 · jerv");
    expect(talkFacts(talk({ live: true, end_reason: "" }), at)).toBe("16:42 · 1 min 20 s · jerv");
  });
});
