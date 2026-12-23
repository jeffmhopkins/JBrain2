import { describe, expect, it } from "vitest";
import {
  DEFAULT_LIMIT_BYTES,
  type Deps,
  MAX_ENTRY_BYTES,
  MEDIA_CACHE,
  SMALL_CACHE,
  clearAll,
  createMemoryIndex,
  forget,
  handle,
  parseRange,
  servesPage,
  signedInAs,
  tierOf,
  trim,
  usage,
} from "./mediaCache";

const ORIGIN = "https://box.test";

class FakeCache {
  rows = new Map<string, Response>();
  async match(key: string) {
    return this.rows.get(key)?.clone();
  }
  async put(key: string, res: Response) {
    this.rows.set(key, res);
  }
  async delete(key: string) {
    return this.rows.delete(key);
  }
}

class FakeCaches {
  named = new Map<string, FakeCache>();
  async open(name: string) {
    let c = this.named.get(name);
    if (!c) {
      c = new FakeCache();
      this.named.set(name, c);
    }
    return c;
  }
  async delete(name: string) {
    return this.named.delete(name);
  }
}

function rig(opts: { quota?: number; body?: (url: string) => Response } = {}) {
  const caches = new FakeCaches();
  const index = createMemoryIndex();
  const fetched: string[] = [];
  let clock = 1_000_000;
  const deps: Deps = {
    caches: caches as unknown as CacheStorage,
    index,
    fetch: async (req) => {
      fetched.push(new URL(req.url).pathname);
      return opts.body
        ? opts.body(req.url)
        : new Response("bytes-of-it", { status: 200, headers: { "Content-Type": "image/webp" } });
    },
    quota: async () => opts.quota,
    now: () => clock,
    origin: ORIGIN,
  };
  const pending: Promise<unknown>[] = [];
  const get = async (path: string, headers: Record<string, string> = {}) => {
    const answer = handle(deps, new Request(`${ORIGIN}${path}`, { headers }), (p) => {
      pending.push(p);
    });
    if (answer === null) return null;
    const res = await answer;
    await Promise.all(pending.splice(0));
    return res;
  };
  return {
    deps,
    caches,
    index,
    fetched,
    get,
    tick: (ms: number) => {
      clock += ms;
    },
  };
}

describe("tierOf", () => {
  const t = (path: string) => tierOf(new URL(`${ORIGIN}${path}`), ORIGIN);

  it("keeps small versions apart from full files", () => {
    expect(t("/api/chat-attachments/a1/small/640")).toBe("small");
    expect(t("/api/kept/k1/small/1280")).toBe("small");
    expect(t("/api/images/generated/g1/small/640")).toBe("small");
    expect(t("/api/images/generated/g1/thumb")).toBe("small");
    expect(t("/api/chat-attachments/a1/thumb/abc")).toBe("small");
    expect(t("/api/chat-attachments/a1")).toBe("full");
    expect(t("/api/kept/k1/file")).toBe("full");
    expect(t("/api/images/generated/g1")).toBe("full");
    expect(t("/api/music/generated/m1/audio")).toBe("full");
  });

  it("leaves alone what can change under its id, other sites and anything else", () => {
    expect(t("/api/music/generated/m1/cover")).toBeNull();
    expect(t("/api/videos/v1/video")).toBeNull();
    expect(t("/api/sessions/s1/transcript")).toBeNull();
    expect(t("/api/chat-attachments/a1?x=1")).toBeNull();
    expect(tierOf(new URL("https://elsewhere.test/api/kept/k1/file"), ORIGIN)).toBeNull();
  });
});

describe("handle", () => {
  it("fetches once, then answers from the phone", async () => {
    const r = rig();
    const first = await r.get("/api/chat-attachments/a1/small/640");
    expect(await first?.text()).toBe("bytes-of-it");
    const again = await r.get("/api/chat-attachments/a1/small/640");
    expect(await again?.text()).toBe("bytes-of-it");
    expect(r.fetched).toEqual(["/api/chat-attachments/a1/small/640"]);
    expect((await r.index.all()).map((e) => [e.tier, e.bytes])).toEqual([["small", 11]]);
  });

  it("is not asked about a route it doesn't keep", async () => {
    const r = rig();
    expect(await r.get("/api/sessions/s1/transcript")).toBeNull();
    const post = handle(
      r.deps,
      new Request(`${ORIGIN}/api/kept/k1/file`, { method: "POST" }),
      () => {},
    );
    expect(post).toBeNull();
  });

  it("never keeps an error, a no-store reply, a ranged part or an oversize file", async () => {
    const replies: Record<string, Response> = {
      "/api/kept/k404/file": new Response("gone", { status: 404 }),
      "/api/kept/knos/file": new Response("x", { headers: { "Cache-Control": "no-store" } }),
      "/api/kept/kbig/file": new Response("x", {
        headers: { "Content-Length": String(MAX_ENTRY_BYTES + 1) },
      }),
      "/api/kept/kpart/file": new Response("x", { status: 206 }),
    };
    const r = rig({ body: (url) => replies[new URL(url).pathname] ?? new Response("ok") });
    for (const p of Object.keys(replies)) await r.get(p);
    await r.get("/api/music/generated/m1/audio", { Range: "bytes=0-" });
    expect(await r.index.all()).toEqual([]);
  });

  it("answers a player's range from the whole cached file", async () => {
    const r = rig({ body: () => new Response("0123456789") });
    await r.get("/api/music/generated/m1/audio");
    const part = await r.get("/api/music/generated/m1/audio", { Range: "bytes=2-4" });
    expect(part?.status).toBe(206);
    expect(await part?.text()).toBe("234");
    expect(part?.headers.get("Content-Range")).toBe("bytes 2-4/10");
    const bad = await r.get("/api/music/generated/m1/audio", { Range: "bytes=50-60" });
    expect(bad?.status).toBe(416);
    expect(r.fetched).toHaveLength(1);
  });

  it("a hit refreshes when it was last opened, at most once a minute", async () => {
    const r = rig();
    await r.get("/api/kept/k1/file");
    const at = (await r.index.all())[0]?.lastOpened;
    r.tick(10_000);
    await r.get("/api/kept/k1/file");
    expect((await r.index.all())[0]?.lastOpened).toBe(at);
    r.tick(60_000);
    await r.get("/api/kept/k1/file");
    expect((await r.index.all())[0]?.lastOpened).toBe((at ?? 0) + 70_000);
  });
});

describe("trim", () => {
  async function seed(r: ReturnType<typeof rig>, rows: [string, "small" | "full", number][]) {
    for (const [url, tier, opened] of rows) {
      const full = `${ORIGIN}${url}`;
      await (await r.caches.open(tier === "small" ? SMALL_CACHE : MEDIA_CACHE)).put(
        full,
        new Response("x"),
      );
      await r.index.put({ url: full, tier, bytes: 400, lastOpened: opened });
    }
  }

  it("clears the least recently opened full files first, and small versions last", async () => {
    const r = rig();
    await r.index.setLimit(1000);
    await seed(r, [
      ["/api/kept/old/small/640", "small", 1],
      ["/api/kept/a/file", "full", 5],
      ["/api/kept/b/file", "full", 2],
      ["/api/kept/c/file", "full", 9],
    ]);
    // 1,600 bytes against 1,000: back to 900 or under takes two, the oldest full files first.
    expect(await trim(r.deps)).toEqual([`${ORIGIN}/api/kept/b/file`, `${ORIGIN}/api/kept/a/file`]);
    expect((await r.index.all()).map((e) => new URL(e.url).pathname).sort()).toEqual([
      "/api/kept/c/file",
      "/api/kept/old/small/640",
    ]);
    expect((await r.caches.open(MEDIA_CACHE)).rows.has(`${ORIGIN}/api/kept/b/file`)).toBe(false);
  });

  it("does nothing under the limit", async () => {
    const r = rig();
    await seed(r, [["/api/kept/a/file", "full", 1]]);
    expect(await trim(r.deps)).toEqual([]);
  });

  it("takes small versions once no full file is left", async () => {
    const r = rig();
    await r.index.setLimit(500);
    await seed(r, [
      ["/api/kept/a/small/640", "small", 3],
      ["/api/kept/b/small/640", "small", 1],
    ]);
    expect(await trim(r.deps)).toEqual([`${ORIGIN}/api/kept/b/small/640`]);
  });

  it("uses 2 GB by default and never more than half the browser's quota", async () => {
    expect((await usage(rig().deps)).limit).toBe(DEFAULT_LIMIT_BYTES);
    expect((await usage(rig({ quota: 1_000_000 }).deps)).limit).toBe(500_000);
    expect((await usage(rig({ quota: 100 * DEFAULT_LIMIT_BYTES }).deps)).limit).toBe(
      DEFAULT_LIMIT_BYTES,
    );
  });
});

describe("forget and clearAll", () => {
  it("forgets a deleted thing and everything under it, and nothing else", async () => {
    const r = rig();
    await r.get("/api/chat-attachments/a1");
    await r.get("/api/chat-attachments/a1/small/640");
    await r.get("/api/chat-attachments/a10");
    await forget(r.deps, ["/api/chat-attachments/a1"]);
    expect((await r.index.all()).map((e) => new URL(e.url).pathname)).toEqual([
      "/api/chat-attachments/a10",
    ]);
    expect(
      await (await r.caches.open(SMALL_CACHE)).match(`${ORIGIN}/api/chat-attachments/a1/small/640`),
    ).toBeUndefined();
  });

  it("signing out leaves nothing", async () => {
    const r = rig();
    await r.get("/api/kept/k1/file");
    await r.get("/api/kept/k1/small/640");
    await clearAll(r.deps);
    expect(await r.index.all()).toEqual([]);
    expect(r.caches.named.size).toBe(0);
  });
});

describe("parseRange", () => {
  it("reads the three forms and refuses the rest", () => {
    expect(parseRange("bytes=0-", 10)).toEqual([0, 9]);
    expect(parseRange("bytes=3-100", 10)).toEqual([3, 9]);
    expect(parseRange("bytes=-4", 10)).toEqual([6, 9]);
    expect(parseRange("bytes=-", 10)).toBeNull();
    expect(parseRange("bytes=8-2", 10)).toBeNull();
    expect(parseRange("bytes=0-1,4-5", 10)).toBeNull();
    expect(parseRange("items=0-1", 10)).toBeNull();
  });
});

describe("the review's edges", () => {
  it("keeps a thumb the box couldn't shrink as a full file", async () => {
    const r = rig({
      body: () => new Response("png", { headers: { "Content-Type": "image/png" } }),
    });
    await r.get("/api/images/generated/g1/thumb");
    expect((await r.index.all())[0]?.tier).toBe("full");
    await r.get("/api/images/generated/g1/thumb");
    expect(r.fetched).toHaveLength(1);
  });

  it("keeps nothing of a save still in flight when the cache is cleared", async () => {
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const r = rig();
    const slow = {
      ...r.deps,
      fetch: async () => {
        await gate;
        return new Response("late");
      },
    };
    const pending: Promise<unknown>[] = [];
    const answer = handle(slow, new Request(`${ORIGIN}/api/kept/k1/file`), (p) => {
      pending.push(p);
    });
    await new Promise((resolve) => setTimeout(resolve, 0));
    await clearAll(r.deps);
    release();
    await answer;
    await Promise.all(pending);
    expect(await r.index.all()).toEqual([]);
  });

  it("a broken cache costs only speed", async () => {
    const r = rig();
    const broken = {
      ...r.deps,
      caches: {
        open: async () => {
          throw new Error("quota");
        },
      } as unknown as CacheStorage,
    };
    const res = await handle(broken, new Request(`${ORIGIN}/api/kept/k1/file`), () => {});
    expect(await res?.text()).toBe("bytes-of-it");
  });

  it("never keeps a redirected reply under the file's name", async () => {
    const r = rig({
      body: () => {
        const res = new Response("login page");
        Object.defineProperty(res, "redirected", { value: true });
        return res;
      },
    });
    await r.get("/api/kept/k1/file");
    expect(await r.index.all()).toEqual([]);
  });

  it("never keeps a file past a tenth of the budget", async () => {
    const r = rig({ body: () => new Response("x".repeat(200)) });
    await r.index.setLimit(1000);
    await r.get("/api/kept/k1/file");
    expect(await r.index.all()).toEqual([]);
  });

  it("stores a copy with honest headers and answers a malformed range whole", async () => {
    const r = rig({
      body: () =>
        new Response("0123456789", {
          headers: {
            "Content-Type": "audio/mpeg",
            "Content-Encoding": "gzip",
            "Transfer-Encoding": "chunked",
            "X-Content-Type-Options": "nosniff",
          },
        }),
    });
    await r.get("/api/music/generated/m1/audio");
    const hit = await r.get("/api/music/generated/m1/audio");
    expect(hit?.headers.get("Content-Encoding")).toBeNull();
    expect(hit?.headers.get("Content-Length")).toBe("10");
    expect(hit?.headers.get("X-Content-Type-Options")).toBe("nosniff");
    const odd = await r.get("/api/music/generated/m1/audio", { Range: "bytes=0-1,4-5" });
    expect(odd?.status).toBe(200);
    const past = await r.get("/api/music/generated/m1/audio", { Range: "bytes=50-" });
    expect(past?.status).toBe(416);
    expect(past?.headers.get("Content-Length")).toBeNull();
  });

  it("gives a hit with no index row its row back", async () => {
    const r = rig();
    await r.get("/api/kept/k1/file");
    await r.index.clear();
    await r.get("/api/kept/k1/file");
    expect((await r.index.all()).map((e) => e.bytes)).toEqual([11]);
  });

  it("starts empty for someone other than who it was filled for", async () => {
    const r = rig();
    await signedInAs(r.deps, "owner-1");
    await r.get("/api/kept/k1/file");
    await signedInAs(r.deps, "owner-1");
    expect(await r.index.all()).toHaveLength(1);
    await signedInAs(r.deps, "member-7");
    expect(await r.index.all()).toEqual([]);
  });

  it("a shared /s/ page on this origin always reaches the box", async () => {
    const r = rig();
    await r.get("/api/kept/k1/file");
    const fromShare = await handle(
      r.deps,
      new Request(`${ORIGIN}/api/kept/k1/file`),
      () => {},
      Promise.resolve(`${ORIGIN}/s/abc/index.html`),
    );
    expect(await fromShare?.text()).toBe("bytes-of-it");
    expect(r.fetched).toHaveLength(2);
  });

  it("answers only the app's own pages, never a shared /s/ page", () => {
    expect(servesPage("", ORIGIN)).toBe(true);
    expect(servesPage(`${ORIGIN}/`, ORIGIN)).toBe(true);
    expect(servesPage(`${ORIGIN}/s/abc/index.html`, ORIGIN)).toBe(false);
    expect(servesPage("https://elsewhere.test/", ORIGIN)).toBe(false);
    expect(servesPage("not a url", ORIGIN)).toBe(false);
  });
});
