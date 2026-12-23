import { afterEach, beforeEach, describe, expect, it } from "vitest";
import {
  MAX_CHATS,
  MAX_UNITS,
  cachedTranscript,
  clearTranscripts,
  createMemoryTranscripts,
  forgetTranscript,
  saveTranscript,
  setTranscriptOwner,
  takeTranscript,
} from "./transcriptCache";

const text = (content: string) => JSON.stringify([{ role: "user", content, tools: [] }]);

describe("saveTranscript", () => {
  it("keeps a chat's copy as its text and reads it back", async () => {
    const s = createMemoryTranscripts();
    await saveTranscript(s, "c1", text("hi"), 1);
    expect(await s.text("c1")).toBe(text("hi"));
    expect((await s.meta("c1"))?.units).toBe(text("hi").length);
  });

  it("an unchanged answer only marks the chat opened", async () => {
    const s = createMemoryTranscripts();
    await saveTranscript(s, "c1", text("hi"), 1);
    await saveTranscript(s, "c1", text("hi"), 9, true);
    expect((await s.meta("c1"))?.openedAt).toBe(9);
    expect(await s.text("c1")).toBe(text("hi"));
  });

  it("an unchanged answer still writes the text when a trim took the copy meanwhile", async () => {
    const s = createMemoryTranscripts();
    await saveTranscript(s, "c1", text("hi"), 9, true);
    expect(await s.text("c1")).toBe(text("hi"));
  });

  it("a full browser store makes room and keeps the new copy", async () => {
    const s = createMemoryTranscripts();
    await saveTranscript(s, "old", text("a"), 1);
    await saveTranscript(s, "older", text("b"), 0);
    const put = s.put;
    let refuse = true;
    s.put = async (m, t) => {
      if (refuse) {
        refuse = false;
        throw new Error("QuotaExceededError");
      }
      return put(m, t);
    };
    await saveTranscript(s, "new", text("c"), 2);
    expect(await s.text("new")).toBe(text("c"));
    expect(await s.meta("older")).toBeUndefined();
  });

  it("drops the least recently opened past the chat count", async () => {
    const s = createMemoryTranscripts();
    for (let i = 0; i <= MAX_CHATS; i++) await saveTranscript(s, `c${i}`, text("x"), i);
    const kept = (await s.metas()).map((c) => c.id);
    expect(kept).toHaveLength(MAX_CHATS);
    expect(kept).not.toContain("c0");
    expect(await s.text("c0")).toBeUndefined();
  });

  it("drops the oldest past the size budget, and never keeps one chat past half of it", async () => {
    const s = createMemoryTranscripts();
    const big = text("y".repeat(MAX_UNITS / 3));
    await saveTranscript(s, "a", big, 1);
    await saveTranscript(s, "b", big, 2);
    await saveTranscript(s, "c", big, 3);
    expect((await s.metas()).map((c) => c.id).sort()).toEqual(["b", "c"]);
    await saveTranscript(s, "huge", text("z".repeat(MAX_UNITS)), 4);
    expect(await s.meta("huge")).toBeUndefined();
  });
});

describe("the live copy (memory-backed under jsdom)", () => {
  beforeEach(() => setTranscriptOwner("p1"));
  afterEach(() => clearTranscripts());

  it("keeps each principal's copies apart, and reads none before one is known", async () => {
    takeTranscript("c1", text("mine"));
    await new Promise((r) => setTimeout(r, 0));
    setTranscriptOwner("p2");
    expect(await cachedTranscript("c1")).toBeNull();
    setTranscriptOwner(null);
    expect(await cachedTranscript("c1")).toBeNull();
    setTranscriptOwner("p1");
    expect((await cachedTranscript("c1"))?.[0]?.content).toBe("mine");
  });

  it("hands back the copy's own array when the box's answer is the same", async () => {
    takeTranscript("c1", text("hello"));
    await new Promise((r) => setTimeout(r, 0));
    const copy = await cachedTranscript("c1");
    expect(copy?.[0]?.content).toBe("hello");
    expect(takeTranscript("c1", text("hello"))).toBe(copy);
    expect(takeTranscript("c1", text("changed"))).not.toBe(copy);
  });

  it("a deleted chat and a sign-out leave no copy", async () => {
    takeTranscript("c1", text("a"));
    takeTranscript("c2", text("b"));
    await new Promise((r) => setTimeout(r, 0));
    await forgetTranscript("c1");
    expect(await cachedTranscript("c1")).toBeNull();
    await clearTranscripts();
    expect(await cachedTranscript("c2")).toBeNull();
  });

  it("a save still in flight at sign-out keeps nothing", async () => {
    takeTranscript("c3", text("late"));
    await clearTranscripts();
    await new Promise((r) => setTimeout(r, 0));
    expect(await cachedTranscript("c3")).toBeNull();
  });
});
