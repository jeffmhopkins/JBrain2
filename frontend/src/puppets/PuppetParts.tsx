// The Edit tab's pieces of a painted puppet: a close-up of one of its mouths, and the box
// dragged on the stage to say where the mouth should sit.

import { useLayoutEffect, useRef, useState } from "react";
import type { Puppet } from "../api/client";
import { rekey } from "./puppet";
import { type Box, SIDE, TOP, VIEW_H, boxFits, pictureAt } from "./rig";

// How much face shows around the mouth in its close-up, in the picture's pixels.
const CLOSE_PAD = 36;

/** One mouth of a painted puppet, cropped to its box: the rig drawn still, under a key of
 *  its own, with that mouth's patch shown. `name` null is the face at rest; `box` null shows
 *  the whole rig, as the stage does with a picked mouth. */
export function MouthTile({
  puppet,
  name,
  box,
}: {
  puppet: Puppet;
  name: string | null;
  box: Box | null;
}) {
  // By value: a box read afresh on each render must not redraw the close-up each time.
  const [x1, y1, x2, y2] = box ?? [0, 0, 0, 0];
  const crop = box !== null;
  const host = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const el = host.current;
    if (!el) return;
    const key = `${puppet.key}m${name ?? "rest"}`;
    el.innerHTML = rekey(puppet.svg, puppet.key, key);
    const svg = el.querySelector("svg");
    if (crop)
      svg?.setAttribute(
        "viewBox",
        `${x1 - CLOSE_PAD} ${y1 + TOP - CLOSE_PAD} ${x2 - x1 + 2 * CLOSE_PAD} ${y2 - y1 + 2 * CLOSE_PAD}`,
      );
    if (name) el.querySelector(`[id="${key}-mouth-${name}"]`)?.setAttribute("opacity", "1");
  }, [puppet, name, crop, x1, y1, x2, y2]);
  return <div className="pup-svg" ref={host} />;
}

/** A layer over the stage to drag a new mouth box on; it shows the box it has, starting at
 *  the rig's own. */
export function MoveBox({ box, onBox }: { box: Box; onBox: (box: Box) => void }) {
  const layer = useRef<SVGSVGElement>(null);
  const from = useRef<[number, number] | null>(null);
  const [drag, setDrag] = useState<Box | null>(null);
  const shown = drag ?? box;
  const at = (e: React.PointerEvent) =>
    layer.current ? pictureAt(layer.current, e.clientX, e.clientY) : null;
  const span = (a: [number, number], b: [number, number]): Box => [
    Math.min(a[0], b[0]),
    Math.min(a[1], b[1]),
    Math.max(a[0], b[0]),
    Math.max(a[1], b[1]),
  ];
  const [x1, y1, x2, y2] = shown;
  const off = !boxFits(shown);
  return (
    <svg
      ref={layer}
      className="pup-move"
      viewBox={`0 0 ${SIDE} ${VIEW_H}`}
      role="application"
      aria-label="Drag a box where the mouth should be"
      onPointerDown={(e) => {
        const p = at(e);
        if (!p) return;
        from.current = p;
        e.currentTarget.setPointerCapture?.(e.pointerId);
        setDrag([p[0], p[1], p[0], p[1]]);
      }}
      onPointerMove={(e) => {
        const a = from.current;
        const p = at(e);
        if (a && p) setDrag(span(a, p));
      }}
      onPointerUp={(e) => {
        const a = from.current;
        const p = at(e);
        from.current = null;
        setDrag(null);
        // A tap is not a box: the one there stays.
        if (a && p) {
          const next = span(a, p);
          if (boxFits(next)) onBox(next);
        }
      }}
      onPointerCancel={() => {
        from.current = null;
        setDrag(null);
      }}
    >
      <rect
        className={off ? "pup-move-box off" : "pup-move-box"}
        x={x1}
        y={y1 + TOP}
        width={x2 - x1}
        height={y2 - y1}
      />
    </svg>
  );
}
