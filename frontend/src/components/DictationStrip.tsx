// The composer's dictation chrome (docs/mocks/hold-to-dictate/): the strip at the head of the
// box that says the mic is on (and what it heard), the queued-send and cleared pills, and the
// hold gesture that starts it all from the send or Stop button.

import { type PointerEvent, useEffect, useRef, useState } from "react";
import type { Dictation } from "../useDictation";

/** How long send (or Stop) is held before it latches listening on. Long enough that a firm
 *  tap is still a tap. */
export const HOLD_MS = 500;

export interface Hold {
  holding: boolean;
  /** True (once) for the click that ends a hold. Every button that can sit under the finger
   *  when listening latches on checks it: React reuses the send button's node for the mic,
   *  and Stop keeps its node, so the release lands on a button whose tap would undo the hold
   *  (stop listening, or abort the turn). */
  swallow: () => boolean;
  /** Spread onto the button; `onTap` is what a short press still does. */
  props: (onTap: () => void) => {
    onPointerDown: (e: PointerEvent) => void;
    onPointerUp: () => void;
    onPointerLeave: () => void;
    onPointerCancel: () => void;
    onContextMenu: (e: { preventDefault: () => void }) => void;
    onClick: () => void;
  };
}

/** A press-and-hold that starts dictation, leaving the button's tap untouched. */
export function useHoldToDictate(dictation: Dictation): Hold {
  const [holding, setHolding] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const fired = useRef(false);
  const holdId = useRef(0);

  // A hold in progress when the composer goes away must not start the mic afterwards.
  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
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
    timer.current = null;
    setHolding(false);
  };

  return {
    holding,
    swallow,
    props: (onTap) => ({
      onPointerDown: (e) => {
        if (!dictation.supported || dictation.state !== "off" || e.button > 0) return;
        fired.current = false;
        holdId.current += 1;
        setHolding(true);
        timer.current = setTimeout(() => {
          timer.current = null;
          fired.current = true;
          // The swallow lasts until just after the finger lifts, however long it stays down.
          // Listened for on the window: the send button's node is gone by then (the mic
          // replaced it), so its own pointerup never runs. The click follows the pointerup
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
          dictation.start();
        }, HOLD_MS);
      },
      onPointerUp: release,
      onPointerLeave: release,
      onPointerCancel: release,
      // Android's long-press menu would otherwise open over the button.
      onContextMenu: (e) => e.preventDefault(),
      onClick: () => {
        // The click that ends a hold is not a tap.
        if (!swallow()) onTap();
      },
    }),
  };
}

const BARS = [0.35, 0.7, 1, 0.6, 0.85, 0.4, 0.25];

export function DictationStrip({ dictation }: { dictation: Dictation }) {
  const { state, pending, level, writing, error } = dictation;
  // aria-live off: the meter and "writing…" change many times a second, and a screen reader
  // re-reading the strip on each would drown everything else out.
  if (state === "off") {
    return error ? (
      <output aria-live="off" className="dictate-strip dictate-error">
        <span className="dictate-sp">{error}</span>
        <button type="button" className="dictate-link" onClick={dictation.dismissError}>
          Dismiss
        </button>
      </output>
    ) : null;
  }
  if (state === "paused") {
    return (
      <output aria-live="off" className="dictate-strip dictate-paused">
        <span className="dictate-dot" aria-hidden="true" />
        <span className="dictate-sp">Paused · not writing anything down</span>
        {error ? (
          <span className="dictate-hint dictate-error-t">{error}</span>
        ) : (
          <span className="dictate-hint">
            say <q>resume</q>
          </span>
        )}
        <button type="button" className="dictate-link" onClick={dictation.stop}>
          Stop
        </button>
      </output>
    );
  }
  const bars = (
    <span className="dictate-level" aria-hidden="true">
      {BARS.map((w, i) => (
        <i
          // biome-ignore lint/suspicious/noArrayIndexKey: a fixed row of bars
          key={i}
          style={{ height: `${Math.max(3, Math.round(16 * Math.min(1, level * w * 1.6)))}px` }}
        />
      ))}
    </span>
  );
  if (pending) {
    const word = pending.command;
    return (
      <>
        <output aria-live="off" className="dictate-strip">
          {bars}
          <span className="dictate-sp">
            Heard <q>{word}</q>, {word === "send" ? "sending" : "clearing"}…
          </span>
          <button type="button" className="dictate-link" onClick={dictation.cancelPending}>
            Cancel
          </button>
        </output>
        <span className="dictate-countdown" aria-hidden="true">
          <i key={pending.id} style={{ animationDuration: `${pending.ms}ms` }} />
        </span>
      </>
    );
  }
  return (
    <output aria-live="off" className="dictate-strip">
      {bars}
      <span className="dictate-sp">Listening{writing > 0 ? " · writing…" : ""}</span>
      {error ? (
        <span className="dictate-hint dictate-error-t">{error}</span>
      ) : (
        <span className="dictate-hint">send · pause · clear · stop</span>
      )}
    </output>
  );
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
