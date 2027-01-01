// The theme's picture behind a chat (chatBackdrop.ts), cross-faded whenever it changes: a new
// chat taking its own picture, switching chats or themes, or a new set landing. The incoming
// picture is loaded in full before it starts to show, so there is never a flash of the bare
// background between the two; with reduced motion on it simply replaces the old one.

import {
  type CSSProperties,
  type ReactNode,
  type PointerEvent as ReactPointerEvent,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
import type { Backdrop } from "../chatBackdrop";

export const FADE_MS = 900;
// How long a finger must hold still on the background before it gets another picture.
const BG_PRESS_MS = 500;

interface Layer {
  key: number;
  url: string;
  dim: number;
  shown: boolean;
}

function reducedMotion(): boolean {
  return (
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches
  );
}

/** Resolves once the picture is decoded (or failed: then it shows as whatever loaded). */
function preload(url: string): Promise<void> {
  return new Promise((resolve) => {
    const img = new Image();
    img.onload = () => resolve();
    img.onerror = () => resolve();
    img.src = url;
    if (img.complete) resolve();
  });
}

// The picture the last layer on screen showed. A view mounts its own layer (Entry's notes
// list and a note's chat are other screens than Research and Brain's), so a new layer starts
// from this and fades to its own, just as switching between Research and Brain does.
let lastShown: { url: string; dim: number } | null = null;

/** Tests only: start as if no picture had been shown yet. */
export function forgetLastBackdrop(): void {
  lastShown = null;
}

export function ChatBackdropLayer({ backdrop }: { backdrop: Backdrop }): ReactNode {
  const [layers, setLayers] = useState<Layer[]>(() => {
    const from = lastShown ?? backdrop;
    return [{ key: 0, url: from.url, dim: from.dim, shown: true }];
  });
  useEffect(() => {
    const top = layers.findLast((l) => l.shown);
    if (top) lastShown = { url: top.url, dim: top.dim };
  }, [layers]);
  // A view swapping for another does it in one commit: the new layer has read this during
  // render before the old one's cleanup runs. So a layer going with none after it (a theme
  // without pictures, a screen without a chat) forgets it, and a later layer never starts on
  // a picture from another theme, or one since deleted.
  useEffect(
    () => () => {
      lastShown = null;
    },
    [],
  );
  const next = useRef(1);
  const want = useRef(backdrop.url);

  const { url, dim } = backdrop;

  // The darkness changing (the slider) applies to the picture in place.
  useEffect(() => {
    setLayers((ls) => ls.map((l) => (l.url === url && l.dim !== dim ? { ...l, dim } : l)));
  }, [url, dim]);

  const dimRef = useRef(dim);
  dimRef.current = dim;
  useEffect(() => {
    want.current = url;
    let live = true;
    let timer: ReturnType<typeof setTimeout> | null = null;
    void preload(url).then(() => {
      if (!live || want.current !== url) return;
      setLayers((ls) => {
        if (ls.at(-1)?.url === url) return ls;
        // Added hidden, then shown a frame later so the opacity transition runs. A picture
        // coming back mid-fade is taken out from under first, so it never shows twice.
        const rest = ls.filter((l) => l.url !== url);
        return [...rest, { key: next.current++, url, dim: dimRef.current, shown: false }];
      });
      requestAnimationFrame(() =>
        requestAnimationFrame(() => {
          if (!live) return;
          setLayers((ls) => ls.map((l) => (l.url === url ? { ...l, shown: true } : l)));
          // Once it covers the old ones, they go.
          timer = setTimeout(
            () => {
              if (live) setLayers((ls) => ls.filter((l) => l.url === url));
            },
            reducedMotion() ? 0 : FADE_MS,
          );
        }),
      );
    });
    return () => {
      live = false;
      if (timer) clearTimeout(timer);
    };
  }, [url]);

  return (
    <div className="fb-bgl" aria-hidden="true">
      {layers.map((l) => (
        <div
          key={l.key}
          className={`fb-bgl-pic${l.shown ? " shown" : ""}`}
          style={
            {
              "--bg-dim": `${l.dim}%`,
              backgroundImage: `linear-gradient(var(--bg-veil), var(--bg-veil)), url("${l.url}")`,
            } as CSSProperties
          }
        />
      ))}
    </div>
  );
}

// How far a held finger may drift before the press is a scroll, not a long-press.
const BG_PRESS_SLOP_PX = 10;

// A press on the bare background: a chat's or the notes list's scroller, or the shell around
// them. Anything inside a bubble, a card, or a panel is its own.
// An empty line is text: a long-press there selects a word, so it is left to do that.
const BARE = [".fb-shell", ".fullbrain", ".fb-chat", ".bg-shell", ".stream", ".stream-inner"].join(
  ", ",
);

function onBareBackground(target: EventTarget | null): boolean {
  if (!(target instanceof Element)) return false;
  return target.matches(BARE) && target.closest(".panel") === null;
}

/** Holding a finger on the background gives it another picture (owner, 2027-01-01). */
export function useBackgroundLongPress(shuffle: (() => void) | undefined) {
  const press = useRef<{ x: number; y: number; timer: ReturnType<typeof setTimeout> } | null>(null);
  const cancel = useCallback(() => {
    if (press.current) clearTimeout(press.current.timer);
    press.current = null;
  }, []);
  useEffect(() => cancel, [cancel]);
  if (!shuffle) return {};
  return {
    onPointerDown: (e: ReactPointerEvent) => {
      cancel();
      // A second finger (a pinch) or a mouse's other buttons are not a press on the picture.
      if (e.isPrimary === false || e.button > 0 || !onBareBackground(e.target)) return;
      press.current = {
        x: e.clientX,
        y: e.clientY,
        timer: setTimeout(() => {
          press.current = null;
          navigator.vibrate?.(10);
          shuffle();
        }, BG_PRESS_MS),
      };
    },
    onPointerMove: (e: ReactPointerEvent) => {
      const p = press.current;
      if (
        p &&
        (Math.abs(e.clientX - p.x) > BG_PRESS_SLOP_PX ||
          Math.abs(e.clientY - p.y) > BG_PRESS_SLOP_PX)
      )
        cancel();
    },
    onPointerUp: cancel,
    onPointerCancel: cancel,
    onPointerLeave: cancel,
  };
}
