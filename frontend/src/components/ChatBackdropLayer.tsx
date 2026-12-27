// The theme's picture behind a chat (chatBackdrop.ts), cross-faded whenever it changes: a new
// chat taking its own picture, switching chats or themes, or a new set landing. The incoming
// picture is loaded in full before it starts to show, so there is never a flash of the bare
// background between the two; with reduced motion on it simply replaces the old one.

import { type CSSProperties, type ReactNode, useEffect, useRef, useState } from "react";
import type { Backdrop } from "../chatBackdrop";

export const FADE_MS = 900;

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

export function ChatBackdropLayer({ backdrop }: { backdrop: Backdrop }): ReactNode {
  const [layers, setLayers] = useState<Layer[]>(() => [
    { key: 0, url: backdrop.url, dim: backdrop.dim, shown: true },
  ]);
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
