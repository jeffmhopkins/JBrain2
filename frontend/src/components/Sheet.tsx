// The shared bottom sheet (docs/reference/DESIGN.md "Modal system"): scrim, body-scroll
// lock, Escape + swipe-down + scrim-tap dismiss, drag handle, one title.
// Every bottom-sheet flow composes this shell — bespoke modals are a
// design-doc violation. It also self-registers in the back-layer stack so the
// platform Back gesture closes the sheet (not the screen beneath it), matching
// swipe-down; see backLayers.ts.

import { type ReactNode, type TouchEvent, useEffect, useRef } from "react";
import { useBackLayer } from "../backLayers";
import { Settle } from "./Settle";
import { useOverlayRoot } from "./overlayRoot";

const SWIPE_DOWN_PX = 96;

// Sheets open now, newest last: a sheet opened from inside another (Add a voice over an RPG
// character's Voices) stacks, so Escape closes only the top one and the page stays locked
// until the last one closes, however React orders their cleanups.
const open: symbol[] = [];
let lockedOverflow: string | null = null;

function lockBody(me: symbol): void {
  if (open.length === 0) {
    lockedOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
  }
  open.push(me);
}

function unlockBody(me: symbol): void {
  const at = open.indexOf(me);
  if (at >= 0) open.splice(at, 1);
  if (open.length === 0 && lockedOverflow !== null) {
    document.body.style.overflow = lockedOverflow;
    lockedOverflow = null;
  }
}

interface SheetProps {
  title: string;
  onClose: () => void;
  children: ReactNode;
}

export function Sheet({ title, onClose, children }: SheetProps) {
  const panelRef = useRef<HTMLDialogElement>(null);
  const touchStartY = useRef<number | null>(null);
  const inRoot = useOverlayRoot();
  const me = useRef(Symbol("sheet")).current;
  const closeRef = useRef(onClose);
  closeRef.current = onClose;

  // Back gesture pops this sheet before the screen under it (App reads the stack).
  useBackLayer(onClose);

  // Focus the panel when the sheet OPENS — once, and never again.
  //
  // This used to live in the effect below, keyed on `onClose`. Callers pass an inline
  // arrow (`onClose={() => setSheet(false)}`), which is a new identity on every render
  // of the screen, so the effect re-ran on every render and stole focus back from
  // whatever the owner was typing into. On a screen that repaints on a timer — the
  // tuner repaints every second off the radio poll — that yanked the caret out of the
  // frequency field about a second after it opened and dismissed the phone's keypad,
  // which reads exactly like the field closing by itself. Any sheet with an input has
  // the same exposure.
  useEffect(() => {
    panelRef.current?.focus();
  }, []);

  // Once per open, so a caller's inline onClose (a new identity each render) never re-runs it.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape" && open[open.length - 1] === me) closeRef.current();
    };
    window.addEventListener("keydown", onKey);
    lockBody(me);
    return () => {
      window.removeEventListener("keydown", onKey);
      unlockBody(me);
    };
  }, [me]);

  function onTouchStart(event: TouchEvent) {
    // Arm swipe-to-dismiss ONLY when the gesture starts in the sheet's top grab area (the
    // handle + title) — never in the scrollable body. Otherwise scrolling down through long
    // content (a plan's step reports) past the threshold would dismiss the sheet mid-read.
    const target = event.target as Element | null;
    // A sheet stacked on this one arms only its own swipe: React bubbles its touches here too.
    const fromGrabArea =
      target?.closest(".sheet") === panelRef.current &&
      target?.closest(".sheet-grab, .sheet-title") != null;
    touchStartY.current = fromGrabArea ? (event.touches[0]?.clientY ?? null) : null;
  }

  function onTouchMove(event: TouchEvent) {
    const startY = touchStartY.current;
    const y = event.touches[0]?.clientY;
    if (startY !== null && y !== undefined && y - startY > SWIPE_DOWN_PX) {
      touchStartY.current = null;
      onClose();
    }
  }

  return inRoot(
    // biome-ignore lint/a11y/useKeyWithClickEvents: scrim tap is a pointer enhancement; Escape is the keyboard path.
    <div
      className="sheet-scrim"
      role="presentation"
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <dialog
        className="sheet"
        open
        aria-modal="true"
        aria-label={title}
        ref={panelRef}
        tabIndex={-1}
        onTouchStart={onTouchStart}
        onTouchMove={onTouchMove}
      >
        <button type="button" className="sheet-grab" onClick={onClose} aria-label="Close">
          <span className="sheet-handle" aria-hidden="true" />
        </button>
        <h2 className="sheet-title">{title}</h2>
        {/* The title rises with the sheet; its body shows once what it reads has answered. */}
        <Settle>{children}</Settle>
      </dialog>
    </div>,
  );
}
