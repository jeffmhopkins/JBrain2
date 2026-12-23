import { describe, expect, it } from "vitest";
import { MAX_BYTES, MAX_CHATS, createMemoryTranscripts, saveTranscript } from "./transcriptCache";
import type { TranscriptTurn } from "./types";

const turn = (content: string) => ({ role: "user", content }) as unknown as TranscriptTurn;

describe("saveTranscript", () => {
  it("keeps a chat's copy and reads it back", async () => {
    const s = createMemoryTranscripts();
    await saveTranscript(s, "c1", [turn("hi")], 1);
    expect((await s.get("c1"))?.turns).toEqual([turn("hi")]);
  });

  it("drops the least recently opened past the chat count", async () => {
    const s = createMemoryTranscripts();
    for (let i = 0; i <= MAX_CHATS; i++) await saveTranscript(s, `c${i}`, [turn("x")], i);
    const kept = (await s.all()).map((c) => c.id);
    expect(kept).toHaveLength(MAX_CHATS);
    expect(kept).not.toContain("c0");
    // Opening it again makes it the newest.
    await saveTranscript(s, "c1", [turn("x")], 1000);
    await saveTranscript(s, "new", [turn("x")], 1001);
    expect((await s.all()).map((c) => c.id)).toContain("c1");
  });

  it("drops the oldest past the byte budget, and never keeps one chat that alone is half of it", async () => {
    const s = createMemoryTranscripts();
    const big = [turn("y".repeat(MAX_BYTES / 3))];
    await saveTranscript(s, "a", big, 1);
    await saveTranscript(s, "b", big, 2);
    await saveTranscript(s, "c", big, 3);
    expect((await s.all()).map((c) => c.id).sort()).toEqual(["b", "c"]);
    await saveTranscript(s, "huge", [turn("z".repeat(MAX_BYTES))], 4);
    expect(await s.get("huge")).toBeUndefined();
  });
});
