// The page's side of the phone's media cache (sw/mediaCache.ts): Cache Storage and IndexedDB
// are shared by the page and its service worker, so the page clears and trims them directly,
// with no message to a worker that may not be running. Every call is best-effort and bounded:
// none may hold up a sign-out.

import { clearTranscripts, transcriptBytes, trimTranscripts } from "./agent/transcriptCache";
import { clearLastValues } from "./lastValue";
import {
  DEFAULT_LIMIT_BYTES,
  type Deps,
  type MediaIndex,
  clearAll,
  createIdbIndex,
  forget,
  signedInAs,
  trim,
  usage,
} from "./sw/mediaCache";

let index: MediaIndex | null = null;
function deps(): { caches: CacheStorage; index: MediaIndex } | null {
  try {
    if (typeof caches === "undefined") return null;
    index ??= createIdbIndex();
    return { caches, index };
  } catch {
    // Site data blocked: there is no cache to clear.
    return null;
  }
}

const WITHIN_MS = 2000;

async function bounded(work: (d: NonNullable<ReturnType<typeof deps>>) => Promise<void>) {
  const d = deps();
  if (!d) return;
  await Promise.race([
    work(d).catch(() => {}),
    new Promise((resolve) => setTimeout(resolve, WITHIN_MS)),
  ]);
}

/** Sign-out or an expired session: nothing the owner opened stays on this device, files,
 * chats or the last values screens open on. */
export async function clearMediaCache(): Promise<void> {
  clearLastValues();
  await Promise.all([
    bounded(clearAll),
    Promise.race([clearTranscripts(), new Promise((r) => setTimeout(r, WITHIN_MS))]),
  ]);
}

/** The owner deleted these: drop this device's copies (each path and everything under it). */
export function forgetCached(...paths: string[]): Promise<void> {
  return bounded((d) => forget(d, paths));
}

/** A session began: a different principal than the cache was filled for starts it empty. */
export function mediaCacheSignedIn(principalId: string): Promise<void> {
  return bounded(async (d) => {
    // signedInAs clears the files on a change of principal; the chats go with them.
    const was = await d.index.setting("who");
    await signedInAs(d, principalId);
    if (was !== undefined && was !== principalId) await clearTranscripts();
  });
}

function fullDeps(d: { caches: CacheStorage; index: MediaIndex }): Deps {
  return {
    ...d,
    // Settings only reads and trims; nothing here fetches.
    fetch: (req) => fetch(req),
    quota: async () => (await navigator.storage?.estimate?.())?.quota,
    now: () => Date.now(),
    origin: location.origin,
  };
}

/** `work`, or `fallback` if it fails or takes past the bound: a blocked IndexedDB must not
 * leave Settings waiting forever. */
function within<T>(work: Promise<T>, fallback: T): Promise<T> {
  return Promise.race([
    work.catch(() => fallback),
    new Promise<T>((resolve) => setTimeout(() => resolve(fallback), WITHIN_MS)),
  ]);
}

export interface DeviceStorage {
  /** Files and saved chats this device holds now. */
  used: number;
  /** The owner's pick (the default until they make one). */
  chosen: number;
  /** What is in force: the pick, or less when the browser allows this site less. */
  limit: number;
}

async function readStorage(full: Deps): Promise<DeviceStorage> {
  const [u, chats, chosen] = await Promise.all([
    usage(full),
    transcriptBytes(),
    full.index.limit(),
  ]);
  return { used: u.small + u.full + chats, chosen: chosen ?? DEFAULT_LIMIT_BYTES, limit: u.limit };
}

/** What Device settings → This phone → Storage shows, or null where there is no cache here. */
export function deviceStorage(): Promise<DeviceStorage | null> {
  const d = deps();
  return d ? within<DeviceStorage | null>(readStorage(fullDeps(d)), null) : Promise.resolve(null);
}

/** The owner picked a new limit: keep it, and make room now if this device is over it. The
 * limit covers files and saved chats together: the files are trimmed first, then the chats to
 * whatever room the files leave. */
export async function setDeviceLimit(bytes: number): Promise<void> {
  const d = deps();
  if (!d) return;
  const full = fullDeps(d);
  await d.index.setLimit(bytes);
  await trim(full);
  const u = await usage(full);
  await trimTranscripts(Math.max(0, u.limit - u.small - u.full));
}

/** The owner's Clear: everything this device kept, files and chats; all of it is still on the
 * box. */
export async function clearDevice(): Promise<void> {
  const d = deps();
  await Promise.all([d ? clearAll(d) : Promise.resolve(), clearTranscripts()]);
}
