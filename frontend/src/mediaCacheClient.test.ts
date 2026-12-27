import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// The page's side over a memory index and a fake Cache Storage: what Settings reads, a lowered
// limit trimming files then chats, and Clear taking both.
const index = vi.hoisted(() => ({ current: null as unknown }));
vi.mock("./sw/mediaCache", async (orig) => {
  const real = await orig<typeof import("./sw/mediaCache")>();
  // The client keeps the index it first opened: hand it one that forwards to each test's own.
  const forward = new Proxy(
    {},
    { get: (_t, k) => (index.current as Record<string | symbol, unknown>)[k] },
  );
  return { ...real, createIdbIndex: () => forward };
});

import { setTranscriptOwner, takeTranscript } from "./agent/transcriptCache";
import { readLastValue, setLastValueOwner, writeLastValue } from "./lastValue";
import { clearDevice, clearMediaCache, deviceStorage, setDeviceLimit } from "./mediaCacheClient";
import { DEFAULT_LIMIT_BYTES, createMemoryIndex } from "./sw/mediaCache";

function fakeCaches(): CacheStorage {
  const stores = new Map<string, Map<string, Response>>();
  const open = async (name: string) => {
    const m = stores.get(name) ?? new Map<string, Response>();
    stores.set(name, m);
    return {
      delete: async (k: string) => m.delete(k),
      put: async (k: string, r: Response) => void m.set(k, r),
      match: async (k: string) => m.get(k),
    } as unknown as Cache;
  };
  return { open, delete: async (n: string) => stores.delete(n) } as unknown as CacheStorage;
}

const tick = () => new Promise((r) => setTimeout(r, 0));

describe("mediaCacheClient's Settings side", () => {
  beforeEach(() => {
    index.current = createMemoryIndex();
    vi.stubGlobal("caches", fakeCaches());
    vi.stubGlobal("navigator", { storage: { estimate: async () => ({ quota: 100e9 }) } });
    setTranscriptOwner("p1");
  });
  afterEach(async () => {
    await clearDevice();
    vi.unstubAllGlobals();
  });

  it("reads files and saved chats against the default limit", async () => {
    const ix = index.current as ReturnType<typeof createMemoryIndex>;
    await ix.put({ url: "/a", tier: "full", bytes: 300e6, lastOpened: 1 });
    await ix.put({ url: "/b", tier: "small", bytes: 100e6, lastOpened: 2 });
    takeTranscript("c1", JSON.stringify([{ role: "user", content: "hi", tools: [] }]));
    await tick();
    const s = await deviceStorage();
    expect(s?.chosen).toBe(DEFAULT_LIMIT_BYTES);
    expect(s?.limit).toBe(DEFAULT_LIMIT_BYTES);
    expect(s?.used).toBeGreaterThan(400e6);
  });

  it("sign-out takes the last values screens open on", async () => {
    setLastValueOwner("p1");
    writeLastValue("ops.metrics", { n: 1 });

    await clearMediaCache();
    setLastValueOwner("p1");

    expect(readLastValue("ops.metrics")).toBeNull();
    setLastValueOwner(null);
  });

  it("the browser's quota caps the limit in force", async () => {
    vi.stubGlobal("navigator", { storage: { estimate: async () => ({ quota: 1e9 }) } });
    const s = await deviceStorage();
    expect(s?.chosen).toBe(DEFAULT_LIMIT_BYTES);
    expect(s?.limit).toBe(0.5e9);
  });

  it("a lowered limit is kept and trims files first, then chats into what is left", async () => {
    const ix = index.current as ReturnType<typeof createMemoryIndex>;
    await ix.put({ url: "/old", tier: "full", bytes: 400e6, lastOpened: 1 });
    await ix.put({ url: "/thumb", tier: "small", bytes: 450e6, lastOpened: 2 });
    takeTranscript("c1", JSON.stringify([{ role: "user", content: "x".repeat(60e6), tools: [] }]));
    await tick();
    await setDeviceLimit(500e6);
    expect(await ix.limit()).toBe(500e6);
    expect(await ix.get("/old")).toBeUndefined();
    expect(await ix.get("/thumb")).toBeDefined();
    const s = await deviceStorage();
    expect(s?.used).toBeLessThanOrEqual(500e6);
  });

  it("Clear takes files and chats and keeps the limit", async () => {
    const ix = index.current as ReturnType<typeof createMemoryIndex>;
    await ix.setLimit(1e9);
    await ix.put({ url: "/a", tier: "full", bytes: 10e6, lastOpened: 1 });
    takeTranscript("c1", JSON.stringify([{ role: "user", content: "hi", tools: [] }]));
    await tick();
    await clearDevice();
    const s = await deviceStorage();
    expect(s?.used).toBe(0);
    expect(s?.chosen).toBe(1e9);
  });
});
