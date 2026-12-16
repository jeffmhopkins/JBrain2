import {
  type ReactNode,
  type PointerEvent as ReactPointerEvent,
  type WheelEvent as ReactWheelEvent,
  useEffect,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";
import { type AiImageCheck, api } from "../../api/client";

const MAX_SCALE = 5;
const DOUBLE_TAP_SCALE = 2.5;

type Transform = { scale: number; x: number; y: number };
const IDENTITY: Transform = { scale: 1, x: 0, y: 0 };
// A one-finger swipe at fit scale: past this many px along its dominant axis it pages
// (sideways) or closes (down); short of it, the image springs back.
const SWIPE_PX = 60;

/** One still in a gallery the viewer pages through. */
export interface LightboxItem {
  src: string;
  alt: string;
}

/** A full-screen image viewer with pinch/wheel zoom and drag-to-pan, rendered in a
 *  portal on `document.body` so it escapes the chat's stacking + overflow. Dismissed
 *  by the close button, a tap on the empty backdrop, Escape, or a swipe down at fit
 *  scale (it closes the viewer only, never the screen beneath). One finger pans (when
 *  zoomed), two fingers pinch, the wheel zooms toward the cursor, and a double-tap
 *  toggles between fit and a closer look.
 *
 *  Given `items` (a chat's Artifacts shelf, owner 2026-12-14), it is a gallery: a
 *  sideways swipe at fit scale, the arrow keys or the side buttons page to the
 *  neighbouring still, in the list's order and without wrapping, and a counter says
 *  where you are. Zoomed in, one finger pans instead, as before.
 *
 *  "Is this AI?" asks the box's two open AI-image detectors about the still on screen:
 *  the viewer fetches the bytes it is already showing and posts them, so every kind of
 *  picture it opens can be checked the same way. The answer is per still, and is worded
 *  as evidence, never proof. */
export function Lightbox({
  src,
  alt,
  onClose,
  items,
  startIndex = 0,
  footer,
}: {
  src: string;
  alt: string;
  onClose: () => void;
  items?: readonly LightboxItem[] | undefined;
  startIndex?: number;
  /** What the caller shows above "Is this AI?" for the still on screen (the Artifacts
   * shelf's name, note and Keep). Given the index into `items`, or 0 for a lone still. */
  footer?: ((index: number) => ReactNode) | undefined;
}): ReactNode {
  const gallery = items && items.length > 1 ? items : null;
  const [index, setIndex] = useState(() =>
    gallery ? Math.min(Math.max(0, startIndex), gallery.length - 1) : 0,
  );
  const shown = gallery ? (gallery[index] ?? { src, alt }) : { src, alt };
  const [check, setCheck] = useState<AiCheckState>({ kind: "idle" });
  // A check belongs to one run on one still: paging away (or a new src) forgets it, and
  // a late answer from any earlier run is dropped, even one for the same still.
  const checking = useRef(0);
  async function runCheck(): Promise<void> {
    checking.current += 1;
    const run = checking.current;
    const target = shown.src;
    setCheck({ kind: "running" });
    try {
      const response = await fetch(target, { credentials: "same-origin" });
      // An expired session or a missing blob answers with an error page, which the
      // detectors would score as if it were the picture.
      if (!response.ok) throw new Error("Couldn't load this image to check it.");
      const picture = await response.blob();
      const result = await api.checkAiImage(picture);
      if (checking.current === run) setCheck({ kind: "done", result });
    } catch (err) {
      if (checking.current === run) {
        setCheck({
          kind: "error",
          message: err instanceof Error ? err.message : "The check failed.",
        });
      }
    }
  }
  const [t, setT] = useState<Transform>(IDENTITY);
  // The one-finger swipe in progress at fit scale: where it began and how far it has
  // travelled, so the image follows the finger before it pages or closes.
  const swipe = useRef<{ x: number; y: number } | null>(null);
  const [drag, setDrag] = useState({ x: 0, y: 0 });
  // Eases the image home after a swipe that didn't page or close. Off for every other
  // move, so a pinch, a pan and the wheel still track 1:1.
  const [spring, setSpring] = useState(false);
  const go = (next: number): void => {
    if (!gallery || next < 0 || next >= gallery.length) return;
    setIndex(next);
  };
  // A new still always opens at fit.
  // biome-ignore lint/correctness/useExhaustiveDependencies: keyed on the still only.
  useEffect(() => {
    setT(IDENTITY);
    checking.current += 1;
    setCheck({ kind: "idle" });
  }, [index, shown.src]);
  // Active pointers (id → last client position): one pans, two pinch.
  const pointers = useRef<Map<number, { x: number; y: number }>>(new Map());
  const pinch = useRef<{ dist: number; scale: number } | null>(null);
  const moved = useRef(false); // a drag/pan must not also register as a backdrop tap
  const lastTap = useRef(0);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // Typing in the footer (a name, a note) is not paging or closing.
      const el = e.target as Element | null;
      if (el?.closest?.("input, textarea")) return;
      if (e.key === "Escape") onClose();
      else if (e.key === "ArrowRight") setIndexBy(1);
      else if (e.key === "ArrowLeft") setIndexBy(-1);
    };
    window.addEventListener("keydown", onKey);
    // Freeze the chat behind the viewer while it's open.
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", onKey);
      document.body.style.overflow = prevOverflow;
    };
  }, [onClose]);

  // The key handler is bound once; it reads the gallery's length through a ref.
  const count = useRef(gallery?.length ?? 0);
  count.current = gallery?.length ?? 0;
  function setIndexBy(step: number): void {
    setIndex((i) => {
      const next = i + step;
      return next < 0 || next >= count.current ? i : next;
    });
  }

  const clamp = (s: number): number => Math.min(MAX_SCALE, Math.max(1, s));

  // Zoom so the point under the cursor/fingers stays put. The image is flex-centered
  // in the full-viewport overlay with a center transform-origin, so at any transform
  // its on-screen center is the viewport center plus the current translate. Anchoring
  // off that — not the viewport origin — is what keeps the zoom focus under the touch.
  function zoomAround(cx: number, cy: number, nextScale: number): void {
    setT((cur) => {
      const scale = clamp(nextScale);
      if (scale === 1) return IDENTITY;
      const k = scale / cur.scale;
      const dx = cx - window.innerWidth / 2 - cur.x;
      const dy = cy - window.innerHeight / 2 - cur.y;
      return { scale, x: cur.x + dx * (1 - k), y: cur.y + dy * (1 - k) };
    });
  }

  function spread(): number {
    const pts = [...pointers.current.values()];
    const [a, b] = pts;
    return a && b ? Math.hypot(a.x - b.x, a.y - b.y) : 0;
  }
  function midpoint(): { x: number; y: number } {
    const pts = [...pointers.current.values()];
    const [a, b] = pts;
    return a && b ? { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 } : { x: 0, y: 0 };
  }

  function onPointerDown(e: ReactPointerEvent): void {
    // The close and paging buttons take their own click; a drag begun on one must not
    // also swipe, or a mouse would page twice (the swipe, then the click).
    if ((e.target as Element).closest?.("button, .fb-lightbox-ai")) return;
    setSpring(false);
    (e.target as Element).setPointerCapture?.(e.pointerId);
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    moved.current = false;
    if (pointers.current.size === 2) {
      pinch.current = { dist: spread(), scale: t.scale };
      swipe.current = null;
      setDrag({ x: 0, y: 0 });
      return;
    }
    swipe.current = t.scale === 1 ? { x: e.clientX, y: e.clientY } : null;
    // A double-tap (two quick single-finger downs at rest) toggles zoom at the point —
    // the touch equivalent of double-click, which is unreliable on mobile. Handling it
    // on the pointer stream keeps the image free of mouse-only click handlers.
    const now = Date.now();
    if (e.target instanceof HTMLImageElement && now - lastTap.current < 300) {
      // The second tap zooms; a drag on it is not a swipe.
      swipe.current = null;
      if (t.scale > 1) setT(IDENTITY);
      else zoomAround(e.clientX, e.clientY, DOUBLE_TAP_SCALE);
    }
    lastTap.current = now;
  }

  function onPointerMove(e: ReactPointerEvent): void {
    const prev = pointers.current.get(e.pointerId);
    if (!prev) return;
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pointers.current.size === 2 && pinch.current) {
      moved.current = true;
      zoomAround(
        midpoint().x,
        midpoint().y,
        pinch.current.scale * (spread() / (pinch.current.dist || 1)),
      );
    } else if (pointers.current.size === 1 && swipe.current) {
      const dx = e.clientX - swipe.current.x;
      const dy = e.clientY - swipe.current.y;
      if (Math.abs(dx) > 4 || Math.abs(dy) > 4) moved.current = true;
      // Follow the finger along the dominant axis only; upward travel has no meaning.
      setDrag(
        Math.abs(dx) >= Math.abs(dy) ? { x: gallery ? dx : 0, y: 0 } : { x: 0, y: Math.max(0, dy) },
      );
    } else if (pointers.current.size === 1 && t.scale > 1) {
      const dx = e.clientX - prev.x;
      const dy = e.clientY - prev.y;
      if (dx || dy) moved.current = true;
      setT((cur) => ({ ...cur, x: cur.x + dx, y: cur.y + dy }));
    }
  }

  function onPointerUp(e: ReactPointerEvent): void {
    pointers.current.delete(e.pointerId);
    if (pointers.current.size < 2) pinch.current = null;
    const start = swipe.current;
    swipe.current = null;
    if (drag.x || drag.y) setSpring(true);
    setDrag({ x: 0, y: 0 });
    if (!start || e.type === "pointercancel") return;
    const dx = e.clientX - start.x;
    const dy = e.clientY - start.y;
    if (Math.abs(dx) > Math.abs(dy)) {
      if (Math.abs(dx) >= SWIPE_PX) go(index + (dx < 0 ? 1 : -1));
    } else if (dy >= SWIPE_PX) {
      onClose();
    }
  }

  function onWheel(e: ReactWheelEvent): void {
    // A wheel over the footer (a long note) is not a zoom.
    if ((e.target as Element).closest?.(".fb-lightbox-ai")) return;
    zoomAround(e.clientX, e.clientY, t.scale * (e.deltaY < 0 ? 1.15 : 1 / 1.15));
  }

  return createPortal(
    // biome-ignore lint/a11y/useKeyWithClickEvents: Esc (window handler) + the close button cover keyboard; the backdrop click is a pointer-only convenience
    <div
      className="fb-lightbox"
      aria-label={shown.alt || "Image viewer"}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerUp}
      onWheel={onWheel}
      onClick={(e) => {
        if (e.target === e.currentTarget && !moved.current) onClose();
      }}
    >
      <button
        type="button"
        className="fb-lightbox-close"
        aria-label="Close image"
        onClick={onClose}
      >
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M6 6l12 12M18 6 6 18" />
        </svg>
      </button>
      {gallery && (
        <>
          <output className="fb-lightbox-count" aria-live="polite">
            {index + 1} / {gallery.length}
          </output>
          {index > 0 && (
            <button
              type="button"
              className="fb-lightbox-nav prev"
              aria-label="Previous image"
              onClick={() => go(index - 1)}
            >
              <svg viewBox="0 0 24 24" aria-hidden="true">
                <path d="m15 6-6 6 6 6" />
              </svg>
            </button>
          )}
          {index < gallery.length - 1 && (
            <button
              type="button"
              className="fb-lightbox-nav next"
              aria-label="Next image"
              onClick={() => go(index + 1)}
            >
              <svg viewBox="0 0 24 24" aria-hidden="true">
                <path d="m9 6 6 6-6 6" />
              </svg>
            </button>
          )}
        </>
      )}
      <div className="fb-lightbox-ai">
        {footer?.(gallery ? index : 0)}
        <div className="fb-lightbox-ai-live" aria-live="polite">
          {check.kind === "done" ? (
            <AiCheckResult result={check.result} onClose={() => setCheck({ kind: "idle" })} />
          ) : (
            <button
              type="button"
              className="fb-lightbox-ai-btn"
              disabled={check.kind === "running"}
              onClick={() => void runCheck()}
            >
              {check.kind === "running" ? "Checking… (about 20 s)" : "Is this AI?"}
            </button>
          )}
          {check.kind === "error" && <p className="fb-lightbox-ai-error">{check.message}</p>}
        </div>
      </div>
      <img
        // Keyed on the still, so paging swaps the element and no zoom carries over.
        key={shown.src}
        className={`fb-lightbox-img${spring ? " spring" : ""}`}
        src={shown.src}
        alt={shown.alt}
        draggable={false}
        style={{
          transform: `translate(${t.x + drag.x}px, ${t.y + drag.y}px) scale(${t.scale})`,
          opacity: drag.y ? Math.max(0.4, 1 - drag.y / 400) : undefined,
          cursor: t.scale > 1 ? "grab" : "zoom-in",
        }}
      />
    </div>,
    document.body,
  );
}

type AiCheckState =
  | { kind: "idle" }
  | { kind: "running" }
  | { kind: "done"; result: AiImageCheck }
  | { kind: "error"; message: string };

const VERDICT_LABEL: Record<AiImageCheck["verdict"], string> = {
  likely_ai: "Likely AI",
  likely_not_ai: "Likely not AI",
  uncertain: "Uncertain",
};
const MODEL_LABEL: Record<string, string> = { smaug: "Smaug", gpttrace: "GPTTrace" };

function AiCheckResult({
  result,
  onClose,
}: {
  result: AiImageCheck;
  onClose: () => void;
}): ReactNode {
  return (
    <section className={`fb-lightbox-ai-card ${result.verdict}`} aria-label="AI check result">
      <header>
        <strong>{VERDICT_LABEL[result.verdict]}</strong>
        <button type="button" aria-label="Dismiss AI check" onClick={onClose}>
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="M6 6l12 12M18 6 6 18" />
          </svg>
        </button>
      </header>
      <ul>
        {result.models.map((m) => (
          <li key={m.name}>
            <span>{MODEL_LABEL[m.name] ?? m.name}</span>
            <span className="fb-lightbox-ai-score">
              {Math.round(m.probability * 100)}% AI{m.flagged ? " · flagged" : ""}
            </span>
          </li>
        ))}
      </ul>
      {result.caveats.map((c) => (
        <p key={c}>{c}</p>
      ))}
      <p className="fb-lightbox-ai-note">
        Evidence, not proof: open detectors miss many images from the newest generators.
      </p>
    </section>
  );
}
