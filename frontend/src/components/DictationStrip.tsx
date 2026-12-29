// The composer's dictation chrome (docs/mocks/hold-to-dictate/): the listening mic's look, the
// strip at the head of the box that carries a dictation error, and the hold on the send or Stop
// button that shows the mic beside it and, held again, hides it. The hold only shows the mic and
// never starts listening (owner, 2026-12-29: *"I don't want the dictation button automatically
// enabled"*).

import { type CSSProperties, type PointerEvent, useEffect, useRef, useState } from "react";
import type { Dictation } from "../useDictation";

/** How long send (or Stop) is held before its ring shows at all: a normal send, however
 *  slow the thumb, never flashes it (owner, 2026-12-29: *"at least a second after I press"*). */
export const RING_DELAY_MS = 1000;
/** How long the ring takes to close, after it shows (`dictate-hold` in styles.css). */
export const RING_MS = 400;
/** How long send (or Stop) is held before the hold fires. */
export const HOLD_MS = RING_DELAY_MS + RING_MS;

export interface Hold {
  holding: boolean;
  /** True (once) for the click that ends a hold. Send and Stop keep their nodes when the
   *  hold fires, so the release lands on the held button, whose tap would undo the hold
   *  (send a half-written turn, or abort the turn). */
  swallow: () => boolean;
  /** Spread onto the button; `onTap` is what a short press still does. */
  props: (onTap: () => void) => {
    onPointerDown: (e: PointerEvent) => void;
    onPointerUp: () => void;
    onPointerLeave: () => void;
    onPointerCancel: () => void;
    onContextMenu: (e: { preventDefault: () => void }) => void;
    onMouseDown: (e: { preventDefault: () => void }) => void;
    onClick: () => void;
  };
}

/** Spread onto a composer button so pressing it leaves focus in the text box: a button that
 *  took it would close the phone's keyboard just as dictation starts (owner, 2026-12-28:
 *  *"When the dictation turns on in the Omni box, it shouldn't hide the keyboard"*). A touch
 *  moves focus on its mousedown, so canceling that keeps it; the click still fires. */
export const keepsFocus = {
  onMouseDown: (e: { preventDefault: () => void }) => e.preventDefault(),
};

/** A press-and-hold that runs `onHold`, leaving the button's tap untouched. Off when
 *  `enabled` is false: the press is a plain tap then. */
export function useHold(enabled: boolean, onHold: () => void): Hold {
  const [holding, setHolding] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const ringTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const fired = useRef(false);
  const holdId = useRef(0);

  // A hold in progress when the composer goes away must not fire afterwards.
  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
      if (ringTimer.current) clearTimeout(ringTimer.current);
    },
    [],
  );

  const swallow = () => {
    if (!fired.current) return false;
    fired.current = false;
    return true;
  };

  const release = () => {
    if (timer.current) clearTimeout(timer.current);
    if (ringTimer.current) clearTimeout(ringTimer.current);
    timer.current = null;
    ringTimer.current = null;
    setHolding(false);
  };

  return {
    holding,
    swallow,
    props: (onTap) => ({
      onPointerDown: (e) => {
        if (!enabled || e.button > 0) return;
        // A second finger mid-hold starts over, so one hold can never fire twice.
        release();
        fired.current = false;
        holdId.current += 1;
        ringTimer.current = setTimeout(() => {
          ringTimer.current = null;
          setHolding(true);
        }, RING_DELAY_MS);
        timer.current = setTimeout(() => {
          timer.current = null;
          fired.current = true;
          // The swallow lasts until just after the finger lifts, however long it stays down.
          // Listened for on the window, so a finger that slid off the button still ends it
          // (the button's own pointerleave already ran). The click follows the pointerup
          // within a frame or two. No fallback timer: a release that never arrives leaves
          // only `fired`, which the next press resets, and the hold token stops this hold's
          // timer clearing a later hold's flag.
          const mine = holdId.current;
          const done = () => {
            window.removeEventListener("pointerup", done, true);
            window.removeEventListener("pointercancel", done, true);
            setTimeout(() => {
              if (holdId.current === mine) fired.current = false;
            }, 400);
          };
          window.addEventListener("pointerup", done, true);
          window.addEventListener("pointercancel", done, true);
          setHolding(false);
          navigator.vibrate?.(15);
          onHold();
        }, HOLD_MS);
      },
      onPointerUp: release,
      onPointerLeave: release,
      onPointerCancel: release,
      // Android's long-press menu would otherwise open over the button.
      onContextMenu: (e) => e.preventDefault(),
      ...keepsFocus,
      onClick: () => {
        // The click that ends a hold is not a tap.
        if (!swallow()) onTap();
      },
    }),
  };
}

/** The strip at the head of the box, now only for an error: the mic itself says it is on,
 *  its ring growing with the voice like the keyboard's (owner, 2026-12-27: *"remove that line
 *  that's above it"*). An error still needs words, and a way to dismiss them. */
export function DictationStrip({ dictation }: { dictation: Dictation }) {
  const { error } = dictation;
  // aria-live off, as the strip always was: it sits inside the composer being typed in.
  return error ? (
    <output aria-live="off" className="dictate-strip dictate-error">
      <span className="dictate-sp">{error}</span>
      <button type="button" className="dictate-link" onClick={dictation.dismissError}>
        Dismiss
      </button>
    </output>
  ) : null;
}

/** The listening mic's look, the keyboard's (`JBrainBar.lit`): a filled disc whose ring
 *  grows inward with the voice, thin in silence and wide when talking, and amber while a
 *  phrase is still out at the box being heard. Paused is the plain icon. */
export function micLook(dictation: Dictation): {
  className: string;
  style: CSSProperties;
} {
  const { state, level, writing, opening } = dictation;
  const cls = ["icon-btn", "mic-btn"];
  // Opening shows the listening disc straight away, as the mic's own answer can lag the tap.
  if (state === "paused" && !opening) cls.push("paused");
  else if (writing > 0) cls.push("writing");
  const heard = state === "listening" ? Math.max(0, Math.min(1, level)) : 0;
  return { className: cls.join(" "), style: { "--mic-level": String(heard) } as CSSProperties };
}

export function DictatePill({
  text,
  action,
  onAction,
  onDismiss,
}: {
  text: string;
  action?: string | undefined;
  onAction?: (() => void) | undefined;
  onDismiss?: (() => void) | undefined;
}) {
  return (
    <output className="dictate-pill">
      <span className="dictate-sp">{text}</span>
      {action && onAction && (
        <button type="button" className="dictate-link" onClick={onAction}>
          {action}
        </button>
      )}
      {onDismiss && (
        <button type="button" className="dictate-link" aria-label="Unqueue" onClick={onDismiss}>
          ✕
        </button>
      )}
    </output>
  );
}
