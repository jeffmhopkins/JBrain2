// The phone's copy of the chats it opened (docs/plans/MEDIA_CACHE_PLAN.md C5), so reopening a
// long chat draws it at once from the last copy, then swaps in the box's answer (an empty 304
// when nothing changed: the route tags its reply). Bounded by count and size, least recently
// opened first; cleared with the media cache at sign-out (mediaCacheClient.ts).
//
// A copy is kept as the reply's own text, not as parsed turns: storing a string is a cheap
// copy, where an object graph of a long chat is a deep clone, and the text's length is its
// size for free. Sizes and open times live in a separate small store, so trimming never
// reads a chat's body.

import type { TranscriptTurn } from "./types";

const DB = "jbrain-transcripts";
/** A chat kept, and the most kept: enough for the chats the owner actually goes back to. */
export const MAX_CHATS = 40;
/** In UTF-16 units (a string's length), which is how the browser holds it. */
export const MAX_UNITS = 50 * 1024 ** 2;

export interface ChatMeta {
  id: string;
  units: number;
  openedAt: number;
}

export interface TranscriptStore {
  text(id: string): Promise<string | undefined>;
  meta(id: string): Promise<ChatMeta | undefined>;
  put(meta: ChatMeta, text: string | null): Promise<void>;
  remove(id: string): Promise<void>;
  metas(): Promise<ChatMeta[]>;
  clear(): Promise<void>;
}

export function createMemoryTranscripts(): TranscriptStore {
  const texts = new Map<string, string>();
  const metas = new Map<string, ChatMeta>();
  return {
    text: async (id) => texts.get(id),
    meta: async (id) => metas.get(id),
    put: async (m, text) => {
      metas.set(m.id, m);
      if (text !== null) texts.set(m.id, text);
    },
    remove: async (id) => {
      metas.delete(id);
      texts.delete(id);
    },
    metas: async () => [...metas.values()],
    clear: async () => {
      metas.clear();
      texts.clear();
    },
  };
}

function done(tx: IDBTransaction): Promise<void> {
  // A write is kept when its transaction completes, not when its request succeeds: a quota
  // abort comes after the request's success.
  return new Promise((resolve, reject) => {
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
    tx.onabort = () => reject(tx.error);
  });
}

function read<T>(req: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

export function createIdbTranscripts(
  idb: IDBFactory | undefined = globalThis.indexedDB,
  onClosed: () => void = () => {},
): TranscriptStore {
  if (idb === undefined) return createMemoryTranscripts();
  const open = idb.open(DB, 1);
  open.onupgradeneeded = () => {
    open.result.createObjectStore("text");
    open.result.createObjectStore("meta", { keyPath: "id" });
  };
  const db = read(open).then((d) => {
    // A newer version opened elsewhere must not wait on this one; the next call opens anew.
    d.onversionchange = () => {
      d.close();
      onClosed();
    };
    d.onclose = onClosed;
    return d;
  });
  const tx = async (stores: string[], mode: IDBTransactionMode) =>
    (await db).transaction(stores, mode);
  return {
    text: async (id) =>
      (await read((await tx(["text"], "readonly")).objectStore("text").get(id))) as
        | string
        | undefined,
    meta: async (id) =>
      (await read((await tx(["meta"], "readonly")).objectStore("meta").get(id))) as
        | ChatMeta
        | undefined,
    put: async (m, text) => {
      const t = await tx(["meta", "text"], "readwrite");
      t.objectStore("meta").put(m);
      if (text !== null) t.objectStore("text").put(text, m.id);
      await done(t);
    },
    remove: async (id) => {
      const t = await tx(["meta", "text"], "readwrite");
      t.objectStore("meta").delete(id);
      t.objectStore("text").delete(id);
      await done(t);
    },
    metas: async () =>
      (await read((await tx(["meta"], "readonly")).objectStore("meta").getAll())) as ChatMeta[],
    clear: async () => {
      const t = await tx(["meta", "text"], "readwrite");
      t.objectStore("meta").clear();
      t.objectStore("text").clear();
      await done(t);
    },
  };
}

/** Keep `text` as chat `id`'s copy (or only mark it opened, when `unchanged`), then drop the
 * least recently opened past the bounds. */
export async function saveTranscript(
  store: TranscriptStore,
  id: string,
  text: string,
  now: number,
  unchanged = false,
): Promise<void> {
  // One chat past half the budget would push out every other: it is simply fetched each time.
  if (text.length > MAX_UNITS / 2) {
    await store.remove(id);
    return;
  }
  await store.put({ id, units: text.length, openedAt: now }, unchanged ? null : text);
  const all = (await store.metas()).sort((a, b) => b.openedAt - a.openedAt);
  let total = 0;
  for (const [i, c] of all.entries()) {
    total += c.units;
    if (i >= MAX_CHATS || total > MAX_UNITS) await store.remove(c.id);
  }
}

let shared: TranscriptStore | null = null;
// Bumped by every clear: a save that began before it keeps nothing (sign-out, a 401).
let generation = 0;

function live(): TranscriptStore | null {
  try {
    shared ??= createIdbTranscripts(globalThis.indexedDB, () => {
      shared = null;
    });
    return shared;
  } catch {
    return null;
  }
}

// The copy last handed to the chat, by id: when the box's answer is the same text, the very
// same array goes back, so the chat knows not to draw a long chat twice.
const lastCopy = new Map<string, { text: string; turns: TranscriptTurn[] }>();

/** The last copy of chat `id`, or null. Never throws: a missing copy just means a slower open. */
export async function cachedTranscript(id: string): Promise<TranscriptTurn[] | null> {
  const s = live();
  if (!s) return null;
  try {
    const text = await s.text(id);
    if (text === undefined) return null;
    const turns = JSON.parse(text) as TranscriptTurn[];
    lastCopy.set(id, { text, turns });
    return turns;
  } catch {
    return null;
  }
}

/** The box's answer for chat `id`, as text: parsed (or the copy's own array, when it is the
 * same), and kept as the next open's copy. */
export function takeTranscript(id: string, text: string): TranscriptTurn[] {
  const prev = lastCopy.get(id);
  const unchanged = prev !== undefined && prev.text === text;
  const turns = unchanged ? prev.turns : (JSON.parse(text) as TranscriptTurn[]);
  const s = live();
  if (s) {
    const gen = generation;
    void (async () => {
      if (gen !== generation) return;
      await saveTranscript(s, id, text, Date.now(), unchanged);
      // Cleared while this was being written: take it back out.
      if (gen !== generation) await s.remove(id);
    })().catch(() => {});
  }
  return turns;
}

export async function forgetTranscript(id: string): Promise<void> {
  lastCopy.delete(id);
  await live()
    ?.remove(id)
    .catch(() => {});
}

export async function clearTranscripts(): Promise<void> {
  generation += 1;
  lastCopy.clear();
  await live()
    ?.clear()
    .catch(() => {});
}
