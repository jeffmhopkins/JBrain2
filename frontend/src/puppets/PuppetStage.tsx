// One puppet on a page, drawn by the renderer's own driver (jb_puppet.js): the Puppets
// screen's stage and strip, and the chat's puppet cards.

import { useLayoutEffect, useRef } from "react";
import type { Puppet, PuppetSaid } from "../api/client";
import { mountPuppet, rekey } from "./puppet";

const REDUCED =
  typeof window !== "undefined" && typeof window.matchMedia === "function"
    ? () => window.matchMedia("(prefers-reduced-motion: reduce)").matches
    : () => false;

/** One puppet, inlined and driven by the renderer's own driver. While `said` plays, its mouth
 *  follows the line's cues off the audio's clock; otherwise it idles, blinking. */
export function PuppetStage({
  puppet,
  said,
  audio,
  pageKey,
}: {
  puppet: Puppet;
  said: PuppetSaid | null;
  audio: HTMLAudioElement | null;
  /** A key of this stage's own, for a stage that can share the page with another drawing of
   *  the same puppet (a chat holds many cards). */
  pageKey?: string;
}) {
  const host = useRef<HTMLDivElement>(null);

  useLayoutEffect(() => {
    const el = host.current;
    if (!el) return;
    // A fresh copy on every mount: the driver rewrites the mouth's insides as it draws.
    const key = pageKey ?? puppet.key;
    el.innerHTML = pageKey ? rekey(puppet.svg, puppet.key, pageKey) : puppet.svg;
    if (!puppet.svg) return;
    const draw = mountPuppet(puppet, key, said);
    if (!draw) return;
    // Reduced motion keeps the puppet still while idle; talking is the point, so it stays.
    if (!said && REDUCED()) {
      draw(0);
      return;
    }
    const begun = performance.now();
    let frame = 0;
    const tick = () => {
      // The idle clock wraps where the driver's blink schedule ends.
      const t = said && audio ? audio.currentTime : ((performance.now() - begun) / 1000) % 900;
      draw(t);
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [puppet, said, audio, pageKey]);

  if (!puppet.svg) {
    return (
      <p className="muted pup-empty">This puppet's drawing no longer passes the box's checks.</p>
    );
  }
  return <div className="pup-svg" ref={host} role="img" aria-label={puppet.name} />;
}

/** A still of a puppet for the Saved strip, under its own key so it never shares an id with
 *  the preview above it. */
export function Thumb({ puppet, pageKey }: { puppet: Puppet; pageKey?: string }) {
  const host = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const el = host.current;
    if (!el) return;
    const key = pageKey ?? `${puppet.key}t`;
    el.innerHTML = pageKey ? rekey(puppet.svg, puppet.key, pageKey) : puppet.thumb;
    mountPuppet(puppet, key, null)?.(0);
  }, [puppet, pageKey]);
  return <div className="pup-svg" ref={host} />;
}
