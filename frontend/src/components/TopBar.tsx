import { type PointerEvent, useCallback, useEffect, useRef } from "react";
import type { SyncStatus } from "../notes/useNotes";
import { usePublishHeight } from "../publishHeight";
import { EngineBanner } from "./EngineBanner";
import { TopBarVitals } from "./TopBarVitals";
import { ChevronLeftIcon, NoteIcon, RadioIcon, StarIcon } from "./icons";

interface TopBarProps {
  /** Sub-screen title; omitted on home, where the wordmark (or session) shows. */
  title?: string;
  onBack?: () => void;
  syncStatus: SyncStatus;
  /** Opens the vitals detail surface. Absent on screens that have no route to it. */
  onOpenVitals?: (() => void) | undefined;
  /** On home, the active Full Brain session: its name takes the wordmark's slot
   *  so the conversation doesn't spend a second row on a title, and a tap reopens
   *  the Sessions list. Absent in the other home modes, where the wordmark shows. */
  session?:
    | {
        title: string;
        onOpen: () => void;
        /** Starred: a star by the name. */
        favorite?: boolean | undefined;
        /** A long press on the name stars or unstars the chat (owner, 2027-01-02). */
        onToggleFavorite?: (() => void) | undefined;
      }
    | undefined;
  /** On Entry's open note conversation: the note the conversation is ABOUT, one tap away.
   *  A control in the readout cluster for the same reason the radio icon is one — it
   *  exists only while that note is open, so it grows the row rather than shoving the
   *  chart sideways, and the left slot is spent on the back arrow out to the notes list. */
  note?: { onOpen: () => void } | undefined;
  /** A radio this session is holding, if any: present ONLY while the lease is held,
   *  because the icon IS the lease — its presence and the radio being held are one
   *  fact rather than two that can disagree. Undefined the rest of the time. */
  radio?: { onOpen: () => void } | undefined;
  /** Float the bar (and the engine banner under it) over the content below as frosted glass,
   * at the spot it held in the flow, publishing its height as `--top-h` on its parent. Home
   * only, the twin of the floating omnibox (owner 2026-12-23: "the same transparency to the
   * very top bar too"). */
  floating?: boolean;
}

// The background's own long press holds the same time, so the two feel like one gesture.
const TITLE_PRESS_MS = 500;
// How far a held finger may drift before the press is a scroll, not a long press.
const TITLE_PRESS_SLOP_PX = 10;

/** A long press on the open chat's name, apart from its tap: the tap that ends a long press
 * would otherwise open the Chats list as well. */
function useTitleLongPress(onLongPress: (() => void) | undefined) {
  const press = useRef<{ x: number; y: number; timer: ReturnType<typeof setTimeout> } | null>(null);
  const fired = useRef(false);
  const cancel = useCallback(() => {
    if (press.current) clearTimeout(press.current.timer);
    press.current = null;
  }, []);
  useEffect(() => cancel, [cancel]);
  if (!onLongPress) return { handlers: {}, swallowClick: () => false };
  return {
    handlers: {
      onPointerDown: (e: PointerEvent) => {
        cancel();
        fired.current = false;
        if (e.isPrimary === false || e.button > 0) return;
        press.current = {
          x: e.clientX,
          y: e.clientY,
          timer: setTimeout(() => {
            press.current = null;
            fired.current = true;
            navigator.vibrate?.(10);
            onLongPress();
          }, TITLE_PRESS_MS),
        };
      },
      onPointerMove: (e: PointerEvent) => {
        const p = press.current;
        if (
          p &&
          (Math.abs(e.clientX - p.x) > TITLE_PRESS_SLOP_PX ||
            Math.abs(e.clientY - p.y) > TITLE_PRESS_SLOP_PX)
        )
          cancel();
      },
      onPointerUp: cancel,
      onPointerCancel: cancel,
      onPointerLeave: cancel,
      // Android raises its context menu on the same hold.
      onContextMenu: (e: { preventDefault: () => void }) => e.preventDefault(),
    },
    swallowClick: () => {
      const was = fired.current;
      fired.current = false;
      return was;
    },
  };
}

export function TopBar({
  title,
  onBack,
  syncStatus,
  session,
  note,
  onOpenVitals,
  radio,
  floating = false,
}: TopBarProps) {
  const barRef = useRef<HTMLDivElement>(null);
  usePublishHeight(barRef, "--top-h", floating);
  const titlePress = useTitleLongPress(session?.onToggleFavorite);
  return (
    <div className={floating ? "top-float" : "top-flow"} ref={barRef}>
      <header className="top-bar">
        {title ? (
          <button type="button" className="back-btn" onClick={onBack} aria-label="Back">
            <ChevronLeftIcon size={22} />
            <span className="screen-title">{title}</span>
          </button>
        ) : session ? (
          <button
            type="button"
            className="session-title"
            {...titlePress.handlers}
            onClick={() => {
              if (!titlePress.swallowClick()) session.onOpen();
            }}
          >
            {session.favorite ? (
              <span className="session-title-text">{session.title}</span>
            ) : (
              session.title
            )}
            {session.favorite ? (
              <span className="title-star" title="Favorite" role="img" aria-label="favorite">
                <StarIcon size={15} filled />
              </span>
            ) : null}
          </button>
        ) : (
          <span className="wordmark">
            JBrain<i>.</i>
          </span>
        )}
        {/* The right cluster is a readout now, not a control: the sync dot and the
          launcher bolt both gave up their slot to the vitals chart. The launcher is
          reached by swiping up on the omnibox, and a sub-screen climbs a level via
          the back chevron or the back gesture — see docs/reference/DESIGN.md. */}
        <div className="top-bar-right">
          {/* Beside the vitals rather than in the composer's icon row, where it sat next
            to Attach. Attach is a control you reach for; this is a READOUT of what the
            box is doing, which is what the rest of this cluster already is.
            Outermost, because it comes and goes: a slot that appears and disappears
            between the wordmark and the chart would shove the chart sideways every time
            a lease starts or ends. On the edge it only ever grows the row. */}
          {note && (
            <button
              type="button"
              className="icon-btn note-btn"
              aria-label="Open the note"
              onClick={note.onOpen}
            >
              <NoteIcon size={22} />
            </button>
          )}
          <TopBarVitals syncStatus={syncStatus} onOpen={onOpenVitals} />
          {radio && (
            <button
              type="button"
              className="icon-btn sdr-btn"
              aria-label="Tuned radio"
              onClick={radio.onOpen}
            >
              <RadioIcon size={22} />
            </button>
          )}
        </div>
      </header>
      {/* The engine banner rides every top bar, so what local answers run on is never a
        thing the owner has to open Ops to learn (DESIGN.md "Status banner"). */}
      <EngineBanner />
    </div>
  );
}
