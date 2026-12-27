// The owner's own themes between this phone and the box. Kept apart from theme.ts so the
// screens that paint a theme without a session (the debug console, a shared map) never pull
// in the API client.
//
// A change is kept on the phone at once and queued as a pending write for that one theme
// (a save or a delete), stored so it outlives a closed app or a box that was down. Every
// read of the box's list lays the pending writes over it, so a sync can never take back a
// change the box hasn't heard about yet; each write leaves the queue only once the box has
// taken it, or refused it for good.

import { ApiError, api } from "./api/client";
import { getOwnThemes, setOwnThemes } from "./theme";
import { type Theme, asTheme } from "./themeColors";

const PENDING_KEY = "jbrain.themes.pending";

/** Theme id → the theme to save, or null to delete it. */
type Pending = Record<string, Theme | null>;

// Bumped by every local change and every write the box takes, so a read that left before
// either can't paint an older list.
let generation = 0;
let flushing: Promise<FlushResult> | null = null;

/** `ok`: the box has every write. `refused`: what it turned down for good (dropped). */
export interface FlushResult {
  ok: boolean;
  refused: string | null;
}

// A refusal that sending again can't change (a 51st theme, a bad shape). Anything else, the
// box being down or the phone offline, stays queued for the next try.
const final = (e: unknown) =>
  e instanceof ApiError && e.status >= 400 && e.status < 500 && ![401, 408, 429].includes(e.status);

function readPending(): Pending {
  try {
    const raw = JSON.parse(localStorage.getItem(PENDING_KEY) ?? "{}") as unknown;
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return {};
    const out: Pending = {};
    for (const [id, t] of Object.entries(raw as Record<string, unknown>)) {
      if (t === null) out[id] = null;
      else {
        const theme = asTheme(t, id);
        if (theme) out[id] = theme;
      }
    }
    return out;
  } catch {
    return {};
  }
}

function writePending(p: Pending): void {
  if (Object.keys(p).length === 0) localStorage.removeItem(PENDING_KEY);
  else localStorage.setItem(PENDING_KEY, JSON.stringify(p));
}

/** Whether a change is still waiting for the box. */
export function hasUnsavedThemes(): boolean {
  return Object.keys(readPending()).length > 0;
}

function fromBox(list: unknown[]): Theme[] {
  const out: Theme[] = [];
  for (const t of list) {
    const theme = asTheme(t);
    if (theme) out.push(theme);
  }
  return out;
}

// A pending save carries the phone's copy of the pictures, which may be stale: the box alone
// adds and removes them, so its set wins.
function withBoxPictures(p: Theme, box: Theme): Theme {
  if (!p.background) return box.background ? { ...p, background: box.background } : p;
  const { next: _stale, ...settings } = p.background;
  const next = box.background?.next;
  return {
    ...p,
    background: {
      ...settings,
      images: box.background?.images ?? [],
      ...(next !== undefined ? { next } : {}),
    },
  };
}

function overlay(box: Theme[], pending: Pending): Theme[] {
  const out: Theme[] = [];
  for (const t of box) {
    const p = pending[t.id];
    if (p === undefined) out.push(t);
    else if (p) out.push(withBoxPictures(p, t));
  }
  for (const [id, p] of Object.entries(pending)) {
    if (p && !box.some((t) => t.id === id)) out.push(p);
  }
  return out;
}

/** Send every pending write, one theme at a time. */
export function flushThemes(): Promise<FlushResult> {
  if (flushing) return flushing;
  flushing = (async () => {
    let refused: string | null = null;
    for (;;) {
      const next = Object.entries(readPending())[0];
      if (!next) return { ok: true, refused };
      const [id, theme] = next;
      try {
        if (theme) await api.putTheme(theme);
        else await api.deleteTheme(id);
      } catch (e) {
        if (!final(e)) return { ok: false, refused };
        // Dropped, so it can't hold up every later write; the next sync shows the box's list.
        refused = e instanceof Error ? e.message : "refused";
      }
      // Only clear it if it wasn't changed again while the write was out.
      const now = readPending();
      if (JSON.stringify(now[id]) === JSON.stringify(theme)) {
        delete now[id];
        writePending(now);
      }
      generation += 1;
    }
  })();
  // Cleared after the assignment above: with nothing to send the body finishes before it.
  const run = flushing;
  void run.then(() => {
    if (flushing === run) flushing = null;
  });
  return run;
}

/** Try again whenever the phone may have its box back: online again, or the app reopened. */
export function retryThemesWhenBack(): () => void {
  const retry = () => {
    if (document.visibilityState === "visible" && hasUnsavedThemes()) void flushThemes();
  };
  window.addEventListener("online", retry);
  document.addEventListener("visibilitychange", retry);
  return () => {
    window.removeEventListener("online", retry);
    document.removeEventListener("visibilitychange", retry);
  };
}

/** Read the box's list into the cache, under any writes it hasn't taken, then send those. */
export async function syncOwnThemes(): Promise<Theme[]> {
  const at = generation;
  try {
    const box = fromBox(await api.getThemes());
    if (at === generation) {
      const themes = overlay(box, readPending());
      if (JSON.stringify(themes) !== JSON.stringify(getOwnThemes())) setOwnThemes(themes);
    }
  } catch {
    // Offline or the box is down: the cache stands.
  }
  if (hasUnsavedThemes()) void flushThemes();
  return getOwnThemes();
}

/** Keep one theme's change on this phone (painted at once) and queue it for the box. */
export function keepTheme(id: string, theme: Theme | null): void {
  generation += 1;
  const list = getOwnThemes();
  const next = theme
    ? list.some((t) => t.id === id)
      ? list.map((t) => (t.id === id ? theme : t))
      : [...list, theme]
    : list.filter((t) => t.id !== id);
  setOwnThemes(next);
  writePending({ ...readPending(), [id]: theme });
}
