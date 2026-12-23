// The phone's own copy of the box's pictures, artifacts and music (docs/archive/MEDIA_CACHE_PLAN.md
// C3). The service worker answers a GET for a file whose URL names its bytes forever from Cache
// Storage, so reopening a chat, the Artifacts dock or a track fetches nothing. The Android app is
// this same PWA in a WebView, so one cache covers both.
//
// Workbox's expiration plugin counts entries, not bytes, so the budget is kept here: an index in
// IndexedDB of each entry's size and when it was last opened. Past the limit the least recently
// OPENED full files go first, and small versions (what every list and chat shows, a few tens of KB
// each) only once no full file is left. Pure of the worker's globals so it runs under vitest.

export const SMALL_CACHE = "jbrain-small-v1";
export const MEDIA_CACHE = "jbrain-media-v1";
export const INDEX_DB = "jbrain-media-cache";

/** The owner's default, per device (owner, 2026-12-23); Settings changes it (C4). */
export const DEFAULT_LIMIT_BYTES = 2 * 1024 ** 3;
/** One file past this would push out hundreds of photos, so it is never kept. */
export const MAX_ENTRY_BYTES = 100 * 1024 ** 2;
/** Trimming stops this far under the limit, so the next few saves don't trim again. */
export const TRIM_TO = 0.9;
/** Never more than this share of what the browser says the origin may hold. */
export const QUOTA_SHARE = 0.5;
/** A hit refreshes its last-opened time at most this often: a dock of 60 tiles is not 60 writes. */
const TOUCH_EVERY_MS = 60_000;

export type Tier = "small" | "full";

const ID = "[^/]+";
// Only URLs whose id names one set of bytes forever (the routes `blob_cache.IMMUTABLE` marks, and
// the small versions). A cover, stems, a video's stream or poster can change under their id, so
// they stay with the HTTP cache's 304s.
const ROUTES: [RegExp, Tier][] = [
  [new RegExp(`^/api/chat-attachments/${ID}/small/\\d+$`), "small"],
  [new RegExp(`^/api/chat-attachments/${ID}/thumb/${ID}$`), "small"],
  [new RegExp(`^/api/kept/${ID}/small/\\d+$`), "small"],
  [new RegExp(`^/api/images/generated/${ID}/small/\\d+$`), "small"],
  [new RegExp(`^/api/images/generated/${ID}/thumb$`), "small"],
  [new RegExp(`^/api/chat-attachments/${ID}$`), "full"],
  [new RegExp(`^/api/kept/${ID}/file$`), "full"],
  [new RegExp(`^/api/images/generated/${ID}$`), "full"],
  [new RegExp(`^/api/images/generated/${ID}/source$`), "full"],
  [new RegExp(`^/api/music/generated/${ID}/audio$`), "full"],
];

/** Which cache a same-origin GET belongs in, or null when the worker leaves it alone. */
export function tierOf(url: URL, origin: string): Tier | null {
  if (url.origin !== origin || url.search !== "") return null;
  for (const [re, tier] of ROUTES) if (re.test(url.pathname)) return tier;
  return null;
}

/** Whether a request from the page at this URL may be answered from the cache: the app's own
 * pages only, never a JShare page (`/s/…`) served from the same origin (sandboxed, so its
 * referrer is cut to the bare origin: the page's own URL is the one to ask). An unknown page
 * ("": a request with no client) is the app's own worker or a navigation, and is served. */
export function servesPage(pageUrl: string, origin: string): boolean {
  if (pageUrl === "") return true;
  try {
    const from = new URL(pageUrl);
    return from.origin === origin && !from.pathname.startsWith("/s/");
  } catch {
    return false;
  }
}

export interface Entry {
  url: string;
  tier: Tier;
  bytes: number;
  lastOpened: number;
}

export interface MediaIndex {
  get(url: string): Promise<Entry | undefined>;
  put(entry: Entry): Promise<void>;
  remove(url: string): Promise<void>;
  all(): Promise<Entry[]>;
  /** The owner's limit for this device, when they set one (C4). */
  limit(): Promise<number | undefined>;
  setLimit(bytes: number): Promise<void>;
  /** A small value kept beside the index: the clear generation, who it was filled for. */
  setting(key: string): Promise<string | number | undefined>;
  setSetting(key: string, value: string | number): Promise<void>;
  clear(): Promise<void>;
}

export function createMemoryIndex(): MediaIndex {
  const rows = new Map<string, Entry>();
  const settings = new Map<string, string | number>();
  return {
    get: async (url) => rows.get(url),
    put: async (e) => {
      rows.set(e.url, e);
    },
    remove: async (url) => {
      rows.delete(url);
    },
    all: async () => [...rows.values()],
    limit: async () => {
      const v = settings.get("limit");
      return typeof v === "number" ? v : undefined;
    },
    setLimit: async (bytes) => {
      settings.set("limit", bytes);
    },
    setting: async (key) => settings.get(key),
    setSetting: async (key, value) => {
      settings.set(key, value);
    },
    clear: async () => {
      rows.clear();
    },
  };
}

function promisify<T>(req: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

export function createIdbIndex(idb: IDBFactory | undefined = globalThis.indexedDB): MediaIndex {
  if (idb === undefined) return createMemoryIndex();
  const open = idb.open(INDEX_DB, 1);
  open.onupgradeneeded = () => {
    open.result.createObjectStore("entries", { keyPath: "url" });
    open.result.createObjectStore("settings");
  };
  const db = promisify(open).then((d) => {
    // A newer version opened elsewhere (the page or the next worker) must not wait on this one.
    d.onversionchange = () => d.close();
    return d;
  });
  const store = async (name: string, mode: IDBTransactionMode) =>
    (await db).transaction(name, mode).objectStore(name);
  return {
    get: async (url) =>
      (await promisify((await store("entries", "readonly")).get(url))) as Entry | undefined,
    put: async (e) => {
      await promisify((await store("entries", "readwrite")).put(e));
    },
    remove: async (url) => {
      await promisify((await store("entries", "readwrite")).delete(url));
    },
    all: async () => (await promisify((await store("entries", "readonly")).getAll())) as Entry[],
    limit: async () => {
      const v = await promisify((await store("settings", "readonly")).get("limit"));
      return typeof v === "number" ? v : undefined;
    },
    setLimit: async (bytes) => {
      await promisify((await store("settings", "readwrite")).put(bytes, "limit"));
    },
    setting: async (key) =>
      (await promisify((await store("settings", "readonly")).get(key))) as
        | string
        | number
        | undefined,
    setSetting: async (key, value) => {
      await promisify((await store("settings", "readwrite")).put(value, key));
    },
    clear: async () => {
      await promisify((await store("entries", "readwrite")).clear());
    },
  };
}

export interface Deps {
  caches: CacheStorage;
  index: MediaIndex;
  fetch: (req: Request) => Promise<Response>;
  /** What the browser says the origin may hold, or undefined where it won't say. */
  quota: () => Promise<number | undefined>;
  now: () => number;
  origin: string;
  /** The worker's running byte total, so a save doesn't read the whole index; re-read by each
   * trim and whenever the page cleared the cache. */
  total?: { bytes: number; gen: number } | undefined;
}

/** The byte budget now: the owner's limit, but never more than a share of the browser's quota. */
export async function budget(deps: Deps): Promise<number> {
  const limit = (await deps.index.limit()) ?? DEFAULT_LIMIT_BYTES;
  const quota = await deps.quota().catch(() => undefined);
  return quota && quota > 0 ? Math.min(limit, quota * QUOTA_SHARE) : limit;
}

const cacheName = (tier: Tier) => (tier === "small" ? SMALL_CACHE : MEDIA_CACHE);

/** Drop the least recently opened entries, full files before any small version, until the
 * total is back under `TRIM_TO` of the budget. Returns what it dropped. */
export async function trim(deps: Deps): Promise<string[]> {
  const limit = await budget(deps);
  const entries = await deps.index.all();
  let total = entries.reduce((n, e) => n + e.bytes, 0);
  const gen = await generation(deps);
  deps.total = { bytes: total, gen };
  if (total <= limit) return [];
  const order = entries.sort(
    (a, b) => (a.tier === b.tier ? 0 : a.tier === "full" ? -1 : 1) || a.lastOpened - b.lastOpened,
  );
  const dropped: string[] = [];
  for (const e of order) {
    if (total <= limit * TRIM_TO) break;
    await (await deps.caches.open(cacheName(e.tier))).delete(e.url);
    await deps.index.remove(e.url);
    total -= e.bytes;
    dropped.push(e.url);
  }
  deps.total = { bytes: total, gen };
  return dropped;
}

const generation = async (deps: Pick<Deps, "index">): Promise<number> => {
  const g = await deps.index.setting("gen").catch(() => undefined);
  return typeof g === "number" ? g : 0;
};

/** `bytes=a-b`, `bytes=a-`, `bytes=-n` over a body of `size`, or null for anything else. */
export function parseRange(header: string, size: number): [number, number] | null {
  const m = /^bytes=(\d*)-(\d*)$/.exec(header.trim());
  if (!m || (m[1] === "" && m[2] === "")) return null;
  let start: number;
  let end: number;
  if (m[1] === "") {
    start = Math.max(0, size - Number(m[2]));
    end = size - 1;
  } else {
    start = Number(m[1]);
    end = m[2] === "" ? size - 1 : Math.min(Number(m[2]), size - 1);
  }
  return start > end || start >= size ? null : [start, end];
}

/** A cached whole file answered as the 206 an audio or video element asked for. */
async function sliced(cached: Response, range: string): Promise<Response> {
  const body = await cached.blob();
  // Not a range this reads (several, or malformed): the whole file, as RFC 9110 allows.
  if (!/^bytes=\d*-\d*$/.test(range.trim()) || range.trim() === "bytes=-") {
    return new Response(body, { status: 200, headers: cached.headers });
  }
  const span = parseRange(range, body.size);
  const headers = new Headers(cached.headers);
  if (span === null) {
    headers.set("Content-Range", `bytes */${body.size}`);
    headers.delete("Content-Length");
    return new Response(null, { status: 416, headers });
  }
  const [start, end] = span;
  headers.set("Content-Range", `bytes ${start}-${end}/${body.size}`);
  headers.set("Content-Length", String(end - start + 1));
  return new Response(body.slice(start, end + 1), { status: 206, headers });
}

function keepable(res: Response): boolean {
  if (res.status !== 200 || res.type === "opaque" || res.redirected) return false;
  if (/no-store/i.test(res.headers.get("Cache-Control") ?? "")) return false;
  const length = Number(res.headers.get("Content-Length") ?? "0");
  return !(length > MAX_ENTRY_BYTES);
}

/** Store a fetched file and its index row, then trim. Errors are swallowed: a full disk or an
 * evicted origin costs only the copy, never the response the page is waiting on. */
// What a stored copy keeps of the reply: its own type and the headers that change how the file
// is taken (a download's name, nosniff, its tag). Never how it travelled (chunked, an encoding the
// body no longer has once read).
const KEPT_HEADERS = [
  "Content-Type",
  "Content-Disposition",
  "X-Content-Type-Options",
  "ETag",
  "Cache-Control",
  "Last-Modified",
];

function storedHeaders(res: Response, size: number): Headers {
  const out = new Headers();
  for (const name of KEPT_HEADERS) {
    const v = res.headers.get(name);
    if (v !== null) out.set(name, v);
  }
  out.set("Content-Length", String(size));
  out.set("Accept-Ranges", "bytes");
  return out;
}

async function keep(
  deps: Deps,
  url: string,
  tier: Tier,
  res: Response,
  gen: number,
): Promise<void> {
  try {
    const body = await res.blob();
    // A file too big for its share of the budget would push out everything else.
    if (body.size > Math.min(MAX_ENTRY_BYTES, (await budget(deps)) * 0.1)) return;
    // A thumb the box couldn't shrink comes back as the original: a full file, and counted so.
    const kept: Tier =
      tier === "small" && !(res.headers.get("Content-Type") ?? "").startsWith("image/webp")
        ? "full"
        : tier;
    // Signed out (or cleared) while this was in flight: keep nothing of the old session.
    if ((await generation(deps)) !== gen) return;
    const stored = new Response(body, { status: 200, headers: storedHeaders(res, body.size) });
    await (await deps.caches.open(cacheName(kept))).put(url, stored);
    await deps.index.put({ url, tier: kept, bytes: body.size, lastOpened: deps.now() });
    if (deps.total === undefined || deps.total.gen !== gen) await trim(deps);
    else {
      deps.total.bytes += body.size;
      if (deps.total.bytes > (await budget(deps))) await trim(deps);
    }
  } catch {
    // Nothing to do: the next open fetches again.
  }
}

/**
 * Answer `req` from the phone when it can, else fetch and keep a copy. Returns null for a request
 * this cache doesn't handle, so the worker leaves it to the network. `waitUntil` lets the save
 * finish after the page has its response.
 */
export function handle(
  deps: Deps,
  req: Request,
  waitUntil: (p: Promise<unknown>) => void,
  page: Promise<string> = Promise.resolve(""),
): Promise<Response> | null {
  if (req.method !== "GET") return null;
  const url = new URL(req.url);
  const tier = tierOf(url, deps.origin);
  if (tier === null) return null;
  const key = url.href;
  const range = req.headers.get("Range");
  return (async () => {
    if (!servesPage(await page.catch(() => "x"), deps.origin)) return deps.fetch(req);
    try {
      // A thumb the box couldn't shrink is kept as a full file (`keep`), so look in both.
      const cached =
        (await (await deps.caches.open(cacheName(tier))).match(key)) ??
        (tier === "small" ? await (await deps.caches.open(MEDIA_CACHE)).match(key) : undefined);
      if (cached) {
        waitUntil(touch(deps, key, tier, cached).catch(() => {}));
        return range ? await sliced(cached, range) : cached;
      }
    } catch {
      // A broken cache costs only speed: the box answers.
      return deps.fetch(req);
    }
    const gen = await generation(deps);
    const res = await deps.fetch(req);
    // A ranged fetch is part of a file, never a copy of it: only a whole 200 is kept.
    if (!range && keepable(res)) waitUntil(keep(deps, key, tier, res.clone(), gen));
    return res;
  })();
}

/** Mark a hit as opened now. A hit with no row (a save cut off between the cache and the index)
 * gets its row back, so it is counted and can be cleared. */
async function touch(deps: Deps, url: string, tier: Tier, cached: Response): Promise<void> {
  const e = await deps.index.get(url);
  const now = deps.now();
  if (e === undefined) {
    const bytes = Number(cached.headers.get("Content-Length") ?? "0");
    await deps.index.put({ url, tier, bytes, lastOpened: now });
  } else if (now - e.lastOpened >= TOUCH_EVERY_MS) {
    await deps.index.put({ ...e, lastOpened: now });
  }
}

/** Forget files the owner deleted, by URL path prefix (`/api/chat-attachments/<id>` takes its
 * small versions and thumbs too). */
export async function forget(deps: Pick<Deps, "caches" | "index">, prefixes: string[]) {
  for (const e of await deps.index.all()) {
    const path = new URL(e.url).pathname;
    if (!prefixes.some((p) => path === p || path.startsWith(`${p}/`))) continue;
    await (await deps.caches.open(cacheName(e.tier))).delete(e.url);
    await deps.index.remove(e.url);
  }
}

/** Everything this device holds, for sign-out. */
export async function clearAll(deps: Pick<Deps, "caches" | "index">): Promise<void> {
  // The generation first: a save already in flight sees it and keeps nothing.
  await deps.index.setSetting("gen", (await generation(deps)) + 1);
  await deps.caches.delete(SMALL_CACHE);
  await deps.caches.delete(MEDIA_CACHE);
  await deps.index.clear();
}

/** Who the cache was filled for: a different principal on this browser starts from nothing,
 * so no one is answered with another's copies without the box's own check. */
export async function signedInAs(deps: Pick<Deps, "caches" | "index">, who: string) {
  const was = await deps.index.setting("who");
  if (was !== undefined && was !== who) await clearAll(deps);
  if (was !== who) await deps.index.setSetting("who", who);
}

/** What Settings shows (C4): bytes held per tier and the budget in force. */
export async function usage(deps: Deps): Promise<{ small: number; full: number; limit: number }> {
  let small = 0;
  let full = 0;
  for (const e of await deps.index.all()) {
    if (e.tier === "small") small += e.bytes;
    else full += e.bytes;
  }
  return { small, full, limit: await budget(deps) };
}
