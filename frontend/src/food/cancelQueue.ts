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

let running: Promise<void> | null = null;

/** Send every queued delete; each leaves the queue on a 2xx or a 409 (the box's final word). */
export function flushCancels(): Promise<void> {
  if (running) return running;
  const ids = queuedCancels();
  if (ids.length === 0) return Promise.resolve();
  running = (async () => {
    for (const id of ids) {
      try {
        await api.foodDeleteMealByClient(id);
      } catch (e) {
        if (!(e instanceof ApiError && e.status === 409)) continue;
      }
      store(queuedCancels().filter((x) => x !== id));
    }
  })().finally(() => {
    running = null;
  });
  return running;
}
