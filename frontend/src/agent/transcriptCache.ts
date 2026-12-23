// The phone's copy of the chats it opened (docs/plans/MEDIA_CACHE_PLAN.md C5), so reopening a
// long chat draws it at once from the last copy, then swaps in the box's answer (an empty 304
// when nothing changed: the route tags its reply). Bounded by count and bytes, least recently
// opened first; cleared with the media cache at sign-out (mediaCacheClient.ts).

import type { TranscriptTurn } from "./types";

const DB = "jbrain-transcripts";
const STORE = "chats";
/** A chat kept, and the most kept: enough for the chats the owner actually goes back to. */
export const MAX_CHATS = 40;
export const MAX_BYTES = 50 * 1024 ** 2;

export interface SavedChat {
  id: string;
  turns: TranscriptTurn[];
  bytes: number;
  openedAt: number;
}

export interface TranscriptStore {
  get(id: string): Promise<SavedChat | undefined>;
  put(chat: SavedChat): Promise<void>;
  remove(id: string): Promise<void>;
  all(): Promise<SavedChat[]>;
  clear(): Promise<void>;
}

export function createMemoryTranscripts(): TranscriptStore {
  const rows = new Map<string, SavedChat>();
  return {
    get: async (id) => rows.get(id),
    put: async (c) => {
      rows.set(c.id, c);
    },
    remove: async (id) => {
      rows.delete(id);
    },
    all: async () => [...rows.values()],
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

export function createIdbTranscripts(
  idb: IDBFactory | undefined = globalThis.indexedDB,
): TranscriptStore {
  if (idb === undefined) return createMemoryTranscripts();
  const open = idb.open(DB, 1);
  open.onupgradeneeded = () => {
    open.result.createObjectStore(STORE, { keyPath: "id" });
  };
  const db = promisify(open).then((d) => {
    d.onversionchange = () => d.close();
    return d;
  });
  const store = async (mode: IDBTransactionMode) =>
    (await db).transaction(STORE, mode).objectStore(STORE);
  return {
    get: async (id) =>
      (await promisify((await store("readonly")).get(id))) as SavedChat | undefined,
    put: async (c) => {
      await promisify((await store("readwrite")).put(c));
    },
    remove: async (id) => {
      await promisify((await store("readwrite")).delete(id));
    },
    // Only the sizes are needed to trim, but a getAll of 40 rows is cheap enough.
    all: async () => (await promisify((await store("readonly")).getAll())) as SavedChat[],
    clear: async () => {
      await promisify((await store("readwrite")).clear());
    },
  };
}

/** Keep `turns` as chat `id`'s copy, then drop the least recently opened past the bounds. */
export async function saveTranscript(
  store: TranscriptStore,
  id: string,
  turns: TranscriptTurn[],
  now: number,
): Promise<void> {
  const bytes = JSON.stringify(turns).length;
  // One chat past the whole budget would push out every other: it is simply fetched each time.
  if (bytes > MAX_BYTES / 2) return;
  await store.put({ id, turns, bytes, openedAt: now });
  const all = (await store.all()).sort((a, b) => b.openedAt - a.openedAt);
  let total = 0;
  for (const [i, c] of all.entries()) {
    total += c.bytes;
    if (i >= MAX_CHATS || total > MAX_BYTES) await store.remove(c.id);
  }
}

let shared: TranscriptStore | null = null;
function live(): TranscriptStore | null {
  try {
    shared ??= createIdbTranscripts();
    return shared;
  } catch {
    return null;
  }
}

/** The last copy of chat `id`, or null. Never throws: a missing copy just means a slower open. */
export async function cachedTranscript(id: string): Promise<TranscriptTurn[] | null> {
  const s = live();
  return s ? ((await s.get(id).catch(() => undefined))?.turns ?? null) : null;
}

export async function rememberTranscript(id: string, turns: TranscriptTurn[]): Promise<void> {
  const s = live();
  if (s) await saveTranscript(s, id, turns, Date.now()).catch(() => {});
}

export async function forgetTranscript(id: string): Promise<void> {
  await live()
    ?.remove(id)
    .catch(() => {});
}

export async function clearTranscripts(): Promise<void> {
  await live()
    ?.clear()
    .catch(() => {});
}
