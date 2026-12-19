// The composer's dictation chrome (docs/mocks/hold-to-dictate/): the strip at the head of the
// box that says the mic is on (and what it heard), the queued-send and cleared pills, and the
// hold gesture that starts it all from the send or Stop button.

import { type PointerEvent, useRef, useState } from "react";
import type { Dictation } from "../useDictation";

/** How long send (or Stop) is held before it latches listening on. Long enough that a firm
 *  tap is still a tap. */
export const HOLD_MS = 500;

export interface Hold {
  holding: boolean;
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

  const release = () => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    setHolding(false);
  };

  return {
    holding,
    props: (onTap) => ({
      onPointerDown: (e) => {
        if (!dictation.supported || dictation.state !== "off" || e.button > 0) return;
        fired.current = false;
        setHolding(true);
        timer.current = setTimeout(() => {
          timer.current = null;
          fired.current = true;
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
        if (fired.current) {
          fired.current = false;
          return;
        }
        onTap();
      },
    }),
  };
}

const BARS = [0.35, 0.7, 1, 0.6, 0.85, 0.4, 0.25];

export function DictationStrip({ dictation }: { dictation: Dictation }) {
  const { state, pending, level, writing, error } = dictation;
  if (state === "off") {
    return error ? (
      <output className="dictate-strip dictate-error">
        <span className="dictate-sp">{error}</span>
        <button type="button" className="dictate-link" onClick={dictation.dismissError}>
          Dismiss
        </button>
      </output>
    ) : null;
  }
  if (state === "paused") {
    return (
      <output className="dictate-strip dictate-paused">
        <span className="dictate-dot" aria-hidden="true" />
        <span className="dictate-sp">Paused · not writing anything down</span>
        <span className="dictate-hint">
          say <q>resume</q>
        </span>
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
        <output className="dictate-strip">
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
    <output className="dictate-strip">
      {bars}
      <span className="dictate-sp">Listening{writing > 0 ? " · writing…" : ""}</span>
      <span className="dictate-hint">send · pause · clear · stop</span>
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
