// The page's side of the phone's media cache (sw/mediaCache.ts): Cache Storage and IndexedDB
// are shared by the page and its service worker, so the page clears and trims them directly,
// with no message to a worker that may not be running. Every call is best-effort and bounded:
// none may hold up a sign-out.

import { clearTranscripts } from "./agent/transcriptCache";
import { type MediaIndex, clearAll, createIdbIndex, forget, signedInAs } from "./sw/mediaCache";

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

/** Sign-out or an expired session: nothing the owner opened stays on this device, files or
 * chats. */
export async function clearMediaCache(): Promise<void> {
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
