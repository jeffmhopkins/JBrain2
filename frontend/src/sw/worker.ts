// Built on its own into dist/media-cache-sw.js (vite.sw.config.ts) and pulled into the generated
// service worker with Workbox's `importScripts` (vite.config.ts), as panel-share-sw.js is. It runs
// first, so its fetch listener answers the media routes before Workbox's own.
//
// Nothing here may throw at load: Workbox runs importScripts inside its own setup, and a throw
// there installs a worker with no precache at all, so the installed app stops opening offline.

import { type Deps, createIdbIndex, handle } from "./mediaCache";

interface FetchEventLike extends Event {
  request: Request;
  clientId: string;
  respondWith(r: Promise<Response>): void;
  waitUntil(p: Promise<unknown>): void;
}

const scope = self as unknown as {
  addEventListener(type: "fetch", fn: (e: FetchEventLike) => void): void;
  location: Location;
  caches: CacheStorage;
  clients: { get(id: string): Promise<{ url: string } | undefined> };
};

try {
  const deps: Deps = {
    caches: scope.caches,
    index: createIdbIndex(),
    fetch: (req) => fetch(req),
    quota: async () => (await navigator.storage?.estimate?.())?.quota,
    now: () => Date.now(),
    origin: scope.location.origin,
  };
  scope.addEventListener("fetch", (event) => {
    try {
      // Only the app's own pages are answered from the phone: a shared /s/ page is someone's
      // site on this origin, and must reach the box (which refuses it) like any stranger.
      const page = event.clientId
        ? scope.clients.get(event.clientId).then((c) => c?.url ?? "")
        : Promise.resolve("");
      const answer = handle(deps, event.request, (p) => event.waitUntil(p), page);
      if (answer) event.respondWith(answer);
    } catch {
      // Left to the network.
    }
  });
} catch {
  // No media cache on this device; the app and its precache are unaffected.
}
