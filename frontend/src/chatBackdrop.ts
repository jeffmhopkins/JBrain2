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
  // A chat not saved yet wears its view's stand-in, the one the box will give it, kept here
  // under the view's own key (chat ids are UUIDs, so "@<view>" is never one).
  const standKey = theme && view ? `${theme.id}/@${view}` : null;
  const key = theme && sessionId ? `${theme.id}/${sessionId}` : standKey;
  const picks = readPicks();
  const cached = key ? picks[key] : undefined;
  // A cached pick outside the set is asked about once more: a removed picture moves the chat
  // on, while one from an older nightly set it still wears comes back the same, and is then
  // trusted for as long as the app is open.
  const stale = !cached || (!images.includes(cached) && !confirmed.has(`${key}:${cached}`));

  useEffect(() => {
    if (!theme || !key || images.length === 0 || !stale) return;
    let live = true;
    const fresh = cached === undefined;
    const ask = ++asks.current;
    const asked = sessionId
      ? api.pickThemePicture(theme.id, sessionId, view)
      : api.themeStandIn(theme.id, view ?? "research");
    asked
      .then((imageId) => {
        if (ask !== asks.current) return;
        keepPick(key, imageId);
        if (imageId) confirmed.add(`${key}:${imageId}`);
        if (sessionId && fresh && standKey) {
          // The chat took its view's stand-in, and the box drew the next one: ask anew.
          keepPick(standKey, null);
        } else if (sessionId && fresh) {
          // An older box moved the set's next; read it back.
          void syncOwnThemes();
        }
        if (live) bump((n) => n + 1);
      })
      .catch(() => {
        // Offline or the box is down: the cached pick, or the best guess below, stands.
      });
    return () => {
      live = false;
    };
  }, [theme, key, sessionId, standKey, images.length, stale, cached, view]);

  const themeId = theme?.id;
  // Before the box answers: the view's stand-in (what a new chat gets), else the set's next.
  const guess = (standKey ? picks[standKey] : undefined) ?? images[(bg?.next ?? 0) % images.length];
  const imageId = bg && images.length > 0 ? (cached ?? guess) : undefined;
  const shuffle = useCallback(() => {
    if (!themeId) return;
    const ask = ++asks.current;
    api
      .shuffleThemePicture(themeId, sessionId, imageId, view)
      .then((imageId) => {
        if (!imageId || ask !== asks.current) return;
        // No chat and no view: the set's next moved; reading it back paints the stand-in.
        if (!key) return void syncOwnThemes();
        keepPick(key, imageId);
        confirmed.add(`${key}:${imageId}`);
        bump((n) => n + 1);
      })
      .catch(() => {
        // Offline or the box is down: the picture stays.
      });
  }, [themeId, key, sessionId, imageId, view]);

  return bg && imageId ? { url: generatedImageUrl(imageId), dim: bg.dim, shuffle } : null;
}
