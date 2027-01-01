// The picture behind an open chat (DESIGN.md "Theming", "Chat background"). The theme this
// phone wears may carry a set of pictures; each conversation is given one of them by the box
// the first time it opens, and keeps it for good, on every phone. Picks are cached here so a
// chat opens with its picture already painted.

import { useCallback, useEffect, useRef, useState } from "react";
import { type BackdropView, api, generatedImageUrl } from "./api/client";
import { THEME_EVENT, currentThemeId, themeById } from "./theme";
import type { Theme } from "./themeColors";
import { syncOwnThemes } from "./themeSync";

const PICKS_KEY = "jbrain.theme.picks";
const PICKS_KEPT = 500;
// Picks the box has answered this run, so an older set's picture isn't asked about again.
const confirmed = new Set<string>();

export interface Backdrop {
  url: string;
  /** The theme's background laid over the picture, in percent. */
  dim: number;
  /** Another picture from the set at random (long-press on the chat's background). */
  shuffle?: () => void;
}

function readPicks(): Record<string, string> {
  try {
    const raw = JSON.parse(localStorage.getItem(PICKS_KEY) ?? "{}") as unknown;
    return raw && typeof raw === "object" && !Array.isArray(raw)
      ? (raw as Record<string, string>)
      : {};
  } catch {
    return {};
  }
}

function keepPick(key: string, imageId: string | null): void {
  const picks = readPicks();
  delete picks[key];
  if (imageId) picks[key] = imageId;
  const keys = Object.keys(picks);
  for (const k of keys.slice(0, Math.max(0, keys.length - PICKS_KEPT))) delete picks[k];
  localStorage.setItem(PICKS_KEY, JSON.stringify(picks));
}

function wornTheme(): Theme | undefined {
  return themeById(currentThemeId());
}

/** The phone's screen in device pixels, portrait: what a picture is made to fill. */
export function phoneSize(): { w: number; h: number } {
  const dpr = window.devicePixelRatio || 1;
  const a = Math.round(window.screen.width * dpr);
  const b = Math.round(window.screen.height * dpr);
  const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v));
  return { w: clamp(Math.min(a, b), 320, 2160), h: clamp(Math.max(a, b), 480, 4096) };
}

/**
 * The picture for `sessionId` under the theme this phone wears, or null when that theme has
 * none. A chat not saved yet shows the set's next picture, the one the box will most likely
 * give it, so a first message rarely changes it.
 */
export function useChatBackdrop(sessionId: string | null, view?: BackdropView): Backdrop | null {
  const [theme, setTheme] = useState(wornTheme);
  const [, bump] = useState(0);
  // Counts this chat's asks: an answer is kept only if no later ask went out, so a first pick
  // landing after a shuffle, or the first of two quick shuffles, can't undo the newer one.
  const asks = useRef(0);
  useEffect(() => {
    const on = () => setTheme(wornTheme());
    window.addEventListener(THEME_EVENT, on);
    return () => window.removeEventListener(THEME_EVENT, on);
  }, []);

  const bg = theme?.background;
  const images = bg?.images ?? [];
  const key = theme && sessionId ? `${theme.id}/${sessionId}` : null;
  const cached = key ? readPicks()[key] : undefined;
  // A cached pick outside the set is asked about once more: a removed picture moves the chat
  // on, while one from an older nightly set it still wears comes back the same, and is then
  // trusted for as long as the app is open.
  const stale = !cached || (!images.includes(cached) && !confirmed.has(`${key}:${cached}`));

  useEffect(() => {
    if (!theme || !key || !sessionId || images.length === 0 || !stale) return;
    let live = true;
    const fresh = cached === undefined;
    const ask = ++asks.current;
    api
      .pickThemePicture(theme.id, sessionId, view)
      .then((imageId) => {
        if (ask !== asks.current) return;
        keepPick(key, imageId);
        if (imageId) confirmed.add(`${key}:${imageId}`);
        if (live) bump((n) => n + 1);
        // A first pick moved the set's next on the box; read it so the next new chat's
        // stand-in is the picture it will really get.
        if (fresh) void syncOwnThemes();
      })
      .catch(() => {
        // Offline or the box is down: the cached pick, or the set's next, stands.
      });
    return () => {
      live = false;
    };
  }, [theme, key, sessionId, images.length, stale, cached, view]);

  const themeId = theme?.id;
  // Before the box answers (or for a chat not saved yet), the one it will most likely give.
  const imageId =
    bg && images.length > 0 ? (cached ?? images[(bg.next ?? 0) % images.length]) : undefined;
  const shuffle = useCallback(() => {
    if (!themeId) return;
    const ask = ++asks.current;
    api
      .shuffleThemePicture(themeId, sessionId, imageId, view)
      .then((imageId) => {
        if (!imageId || ask !== asks.current) return;
        if (sessionId) {
          keepPick(`${themeId}/${sessionId}`, imageId);
          confirmed.add(`${themeId}/${sessionId}:${imageId}`);
          bump((n) => n + 1);
        } else {
          // The set's next moved on the box; reading it back paints the stand-in.
          void syncOwnThemes();
        }
      })
      .catch(() => {
        // Offline or the box is down: the picture stays.
      });
  }, [themeId, sessionId, imageId, view]);

  return bg && imageId ? { url: generatedImageUrl(imageId), dim: bg.dim, shuffle } : null;
}
