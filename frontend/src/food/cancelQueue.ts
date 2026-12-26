// Meals the owner deleted before the box confirmed them (a photo still uploading, or one that
// never got through). Only their client_id is known, so the delete goes by client_id, and it is
// kept on the phone until the box answers: an upload that lands later is then refused (409)
// rather than coming back as a ghost meal.

import { ApiError, api } from "../api/client";

const KEY = "jbrain.food.cancelled";

export function queuedCancels(): string[] {
  try {
    const raw = JSON.parse(localStorage.getItem(KEY) ?? "[]") as unknown;
    return Array.isArray(raw) ? raw.filter((x): x is string => typeof x === "string") : [];
  } catch {
    return [];
  }
}

function store(ids: string[]): void {
  try {
    if (ids.length) localStorage.setItem(KEY, JSON.stringify(ids));
    else localStorage.removeItem(KEY);
  } catch {
    // a phone with no storage still sends the delete once
  }
}

export function queueCancel(clientId: string): void {
  const ids = queuedCancels();
  if (!ids.includes(clientId)) store([...ids, clientId]);
}

let running: Promise<number> | null = null;

/** Whether the box has answered for good: any 4xx but those a later try could get past
 *  (signed out, forbidden for now, timed out, rate-limited). */
function settled(e: unknown): boolean {
  return (
    e instanceof ApiError &&
    e.status >= 400 &&
    e.status < 500 &&
    ![401, 403, 408, 429].includes(e.status)
  );
}

/** Send every queued delete, including any queued while this runs; each leaves the queue on a
 *  2xx or a settled refusal. Resolves to how many the box deleted (2xx), so a screen showing
 *  a meal that turns out to be one of them can read its day again. */
export function flushCancels(): Promise<number> {
  if (running) return running;
  if (queuedCancels().length === 0) return Promise.resolve(0);
  running = (async () => {
    const tried = new Set<string>();
    let deleted = 0;
    for (;;) {
      const id = queuedCancels().find((x) => !tried.has(x));
      if (id === undefined) return deleted;
      tried.add(id);
      try {
        await api.foodDeleteMealByClient(id);
        deleted += 1;
      } catch (e) {
        if (!settled(e)) continue;
      }
      store(queuedCancels().filter((x) => x !== id));
    }
  })().finally(() => {
    running = null;
  });
  return running;
}
