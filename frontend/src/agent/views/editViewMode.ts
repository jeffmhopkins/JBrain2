// How every edit card in the chat shows its result: the before/after compare, or the edited
// picture alone. One setting, not one per card (owner, 2026-12-15): picking Edited on any
// edit switches every edit to it, now and in later chats, until Compare is picked on one.
// Kept on the device like the theme.
import { useSyncExternalStore } from "react";

export type EditViewMode = "compare" | "edited";

const STORAGE_KEY = "jbrain.editViewMode";
const listeners = new Set<() => void>();

// Without storage (private mode, a full quota) the choice still holds for this session.
let fallback: EditViewMode = "compare";

function read(): EditViewMode {
  try {
    return localStorage.getItem(STORAGE_KEY) === "edited" ? "edited" : "compare";
  } catch {
    return fallback;
  }
}

let current: EditViewMode = read();

export function setEditViewMode(mode: EditViewMode): void {
  current = mode;
  fallback = mode;
  try {
    localStorage.setItem(STORAGE_KEY, mode);
  } catch {
    // No storage: `fallback` carries it.
  }
  for (const l of listeners) l();
}

function subscribe(listener: () => void): () => void {
  // Re-read as a card mounts: another tab may have changed it while no card here listened.
  current = read();
  listeners.add(listener);
  // Another tab of the PWA picking a mode moves this one too.
  const onStorage = (e: StorageEvent): void => {
    if (e.key !== STORAGE_KEY && e.key !== null) return;
    current = read();
    listener();
  };
  window.addEventListener("storage", onStorage);
  return () => {
    listeners.delete(listener);
    window.removeEventListener("storage", onStorage);
  };
}

export function useEditViewMode(): EditViewMode {
  return useSyncExternalStore(subscribe, () => current);
}

/** Tests only: forget the stored choice. */
export function resetEditViewMode(): void {
  try {
    localStorage.removeItem(STORAGE_KEY);
  } catch {
    // ignore
  }
  fallback = "compare";
  current = "compare";
  for (const l of listeners) l();
}
