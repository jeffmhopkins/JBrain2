import {
  type ReactNode,
  type PointerEvent as ReactPointerEvent,
  type WheelEvent as ReactWheelEvent,
  useEffect,
  useRef,
  useState,
} from "react";

const MAX_SCALE = 5;
const DOUBLE_TAP_SCALE = 2.5;
const DOUBLE_TAP_MS = 300;
// A real finger drifts a pixel or two on a tap; past this it is a pan, not a tap.
const TAP_SLOP_PX = 8;

type Transform = { scale: number; x: number; y: number };
const IDENTITY: Transform = { scale: 1, x: 0, y: 0 };

/** An image that pinch-zooms, pans and double-tap-zooms in place, inside a pop-up that is
 *  not the full-screen Lightbox (the Image gallery's detail card). The app's
 *  viewport stays unzoomable on purpose, and the page's own pinch would only scale the whole
 *  UI, so the gesture is read off the pointer stream here instead (touch-action: none on the
 *  frame). `onTap` fires for a lone tap that neither moved nor started a double-tap, so a
 *  caller can still close on a tap without a pinch's lift closing it. */
export function ZoomableImage({
  src,
  alt,
  className,
  onTap,
}: {
  src: string;
  alt: string;
  className?: string | undefined;
  onTap?: (() => void) | undefined;
}): ReactNode {
  const frame = useRef<HTMLDivElement>(null);
  const [t, setT] = useState<Transform>(IDENTITY);
  const pointers = useRef<Map<number, { x: number; y: number }>>(new Map());
  // Where a pinch began: the fingers' spread and midpoint, and the transform then.
  const pinch = useRef<{ dist: number; mid: { x: number; y: number }; from: Transform } | null>(
    null,
  );
  // Where the gesture's first finger went down, and whether it has stopped being a tap.
  const downAt = useRef<{ x: number; y: number } | null>(null);
  const moved = useRef(false);
  // When the last clean tap lifted: a second tap inside the window is a double-tap.
  const lastTap = useRef(0);
  const tapTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  // biome-ignore lint/correctness/useExhaustiveDependencies: a new picture opens at fit.
  useEffect(() => {
    setT(IDENTITY);
  }, [src]);
  // A close still pending when the pop-up goes must not fire into it.
  useEffect(() => cancelTap, []);

  const clamp = (s: number): number => Math.min(MAX_SCALE, Math.max(1, s));

  // Keep the point under the fingers still. The frame is not transformed, so its center is
  // the image's untransformed center; the current translate moves it from there.
  // `next` maps the scale as it stands to the target, so wheel ticks landing before a
  // re-render each compound instead of all aiming at the same stale target.
  function zoomAround(cx: number, cy: number, next: (scale: number) => number): void {
    const r = frame.current?.getBoundingClientRect();
    if (!r) return;
    setT((cur) => {
      const scale = clamp(next(cur.scale));
      if (scale === 1) return IDENTITY;
      const k = scale / cur.scale;
      const dx = cx - (r.left + r.width / 2) - cur.x;
      const dy = cy - (r.top + r.height / 2) - cur.y;
      return { scale, x: cur.x + dx * (1 - k), y: cur.y + dy * (1 - k) };
    });
  }

  // Measured from where the pinch began, not step by step, so the picture point that was
  // under the fingers stays under them as they spread and drift (a two-finger pan too).
  function pinchTo(
    p: [{ x: number; y: number }, { x: number; y: number }],
    start: { dist: number; mid: { x: number; y: number }; from: Transform },
  ): void {
    const r = frame.current?.getBoundingClientRect();
    if (!r) return;
    const dist = Math.hypot(p[0].x - p[1].x, p[0].y - p[1].y);
    const scale = clamp(start.from.scale * (dist / (start.dist || 1)));
    if (scale === 1) {
      setT(IDENTITY);
      return;
    }
    const cx = r.left + r.width / 2;
    const cy = r.top + r.height / 2;
    const k = scale / start.from.scale;
    const mx = (p[0].x + p[1].x) / 2;
    const my = (p[0].y + p[1].y) / 2;
    setT({
      scale,
      x: mx - cx - (start.mid.x - cx - start.from.x) * k,
      y: my - cy - (start.mid.y - cy - start.from.y) * k,
    });
  }

  function two(): [{ x: number; y: number }, { x: number; y: number }] | null {
    const [a, b] = [...pointers.current.values()];
    return a && b ? [a, b] : null;
  }

  function cancelTap(): void {
    if (tapTimer.current) clearTimeout(tapTimer.current);
    tapTimer.current = null;
  }

  // The pop-up behind closes on its own taps; a gesture on the picture is not one of them.
  function onPointerDown(e: ReactPointerEvent): void {
    e.stopPropagation();
    // Any new touch means the last tap was not the close.
    cancelTap();
    e.currentTarget.setPointerCapture?.(e.pointerId);
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const p = two();
    if (p) {
      moved.current = true;
      lastTap.current = 0;
      pinch.current = {
        dist: Math.hypot(p[0].x - p[1].x, p[0].y - p[1].y),
        mid: { x: (p[0].x + p[1].x) / 2, y: (p[0].y + p[1].y) / 2 },
        from: t,
      };
      return;
    }
    if (pointers.current.size !== 1) return;
    downAt.current = { x: e.clientX, y: e.clientY };
    moved.current = false;
    // A double-tap toggles zoom at the point: the touch stand-in for double-click.
    if (Date.now() - lastTap.current < DOUBLE_TAP_MS) {
      lastTap.current = 0;
      moved.current = true; // the second tap is the zoom, never a close
      zoomAround(e.clientX, e.clientY, (s) => (s > 1 ? 1 : DOUBLE_TAP_SCALE));
    }
  }

  function onPointerMove(e: ReactPointerEvent): void {
    const prev = pointers.current.get(e.pointerId);
    if (!prev) return;
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const p = two();
    if (p && pinch.current) {
      pinchTo(p, pinch.current);
    } else if (pointers.current.size === 1) {
      const start = downAt.current;
      if (start && Math.hypot(e.clientX - start.x, e.clientY - start.y) > TAP_SLOP_PX) {
        moved.current = true;
      }
      const dx = e.clientX - prev.x;
      const dy = e.clientY - prev.y;
      setT((cur) => (cur.scale > 1 ? { ...cur, x: cur.x + dx, y: cur.y + dy } : cur));
    }
  }

  function onPointerUp(e: ReactPointerEvent): void {
    e.stopPropagation();
    pointers.current.delete(e.pointerId);
    if (pointers.current.size < 2) pinch.current = null;
    if (pointers.current.size > 0) return;
    downAt.current = null;
    if (moved.current || e.type === "pointercancel") {
      lastTap.current = 0;
      return;
    }
    lastTap.current = Date.now();
    // Wait out the double-tap window, so the first of two taps doesn't close the pop-up.
    if (onTap && t.scale === 1) {
      tapTimer.current = setTimeout(() => {
        tapTimer.current = null;
        onTap();
      }, DOUBLE_TAP_MS);
    }
  }

  function onWheel(e: ReactWheelEvent): void {
    const f = e.deltaY < 0 ? 1.15 : 1 / 1.15;
    zoomAround(e.clientX, e.clientY, (s) => s * f);
  }

  return (
    <div
      ref={frame}
      className={`zoomimg${className ? ` ${className}` : ""}`}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerUp}
      onWheel={onWheel}
    >
      <img
        src={src}
        alt={alt}
        draggable={false}
        style={{
          transform: `translate(${t.x}px, ${t.y}px) scale(${t.scale})`,
          cursor: t.scale > 1 ? "grab" : "zoom-in",
        }}
      />
    </div>
  );
}
