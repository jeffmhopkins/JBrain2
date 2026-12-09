// The ⓘ beside a rule (owner, 2026-12-09): a tap floats the rule's plain-words box over the
// screen, under the ⓘ, the way a computed number's working floats (ComputationPopover). Not a
// Sheet: these sit inside the dice sheet, downtime and advancement, and a sheet over a sheet
// is the one thing the modal system forbids. A tap outside, Escape, Back or ✕ closes it.

import {
  type ReactNode,
  type RefObject,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";
import { useBackLayer } from "../backLayers";
import { InfoIcon, XIcon } from "../components/icons";
import { type Rule, type RuleTopic, rule } from "./rules";

const MARGIN = 8;
const MAX_WIDTH = 340;

interface Placement {
  left: number;
  top: number;
  width: number;
}

function place(anchor: DOMRect, height: number): Placement {
  const width = Math.min(MAX_WIDTH, window.innerWidth - MARGIN * 2);
  const left = Math.min(
    Math.max(MARGIN, anchor.left + anchor.width / 2 - width / 2),
    Math.max(MARGIN, window.innerWidth - width - MARGIN),
  );
  const below = anchor.bottom + 6;
  const top =
    below + height > window.innerHeight - MARGIN
      ? Math.max(MARGIN, anchor.top - 6 - height)
      : below;
  return { left, top, width };
}

/** An ⓘ that explains `topic`, or a rule given whole (a Traveller glossary entry from the
 *  owner's rules pack). `lead` puts something specific first, such as what this roll's own
 *  dice mean, above the general rule. */
export function RulesInfo({
  topic,
  given,
  lead,
  label,
}: {
  topic?: RuleTopic;
  given?: Rule | undefined;
  lead?: ReactNode;
  /** What the ⓘ is about, for a screen reader; the rule's title when left out. */
  label?: string;
}) {
  const [open, setOpen] = useState(false);
  const btn = useRef<HTMLButtonElement>(null);
  const r = given ?? rule(topic ?? "roll");
  return (
    <>
      <button
        ref={btn}
        type="button"
        className={`rpg-info-btn${open ? " on" : ""}`}
        aria-label={`About ${label ?? r.title.toLowerCase()}`}
        aria-expanded={open}
        onClick={(e) => {
          // A ⓘ inside a tappable row explains the row; it must not also press it.
          e.stopPropagation();
          setOpen((o) => !o);
        }}
      >
        <InfoIcon size={14} />
      </button>
      {open && <RulesBox r={r} lead={lead} anchor={btn} onClose={() => setOpen(false)} />}
    </>
  );
}

function RulesBox({
  r,
  lead,
  anchor,
  onClose,
}: {
  r: Rule;
  lead?: ReactNode;
  anchor: RefObject<HTMLButtonElement | null>;
  onClose: () => void;
}) {
  const panel = useRef<HTMLDialogElement>(null);
  const closeBtn = useRef<HTMLButtonElement>(null);
  const [at, setAt] = useState<Placement | null>(null);
  const titleId = useId();
  useBackLayer(onClose);

  // Follows the ⓘ when something under it scrolls (the stream's follow-to-bottom), and
  // re-places when the box's own height changes; its own scroll is the owner reading.
  useLayoutEffect(() => {
    const el = panel.current;
    if (!el) return;
    let frame = 0;
    const measure = () => {
      const a = anchor.current;
      if (a?.isConnected) setAt(place(a.getBoundingClientRect(), el.offsetHeight));
    };
    const onScroll = (e: Event) => {
      if (e.target instanceof Node && el.contains(e.target)) return;
      if (frame) return;
      frame = requestAnimationFrame(() => {
        frame = 0;
        measure();
      });
    };
    measure();
    const ro = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
    ro?.observe(el);
    window.addEventListener("scroll", onScroll, true);
    window.addEventListener("resize", measure);
    return () => {
      ro?.disconnect();
      window.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", measure);
      if (frame) cancelAnimationFrame(frame);
    };
  }, [anchor]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: open/close only
  useEffect(() => {
    closeBtn.current?.focus({ preventScroll: true });
    return () => {
      const a = anchor.current;
      if (a?.isConnected) a.focus({ preventScroll: true });
    };
  }, []);

  // Escape closes the box and nothing under it: caught on the way down, before the Sheet the
  // ⓘ may sit in hears it on the way up.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.stopPropagation();
      onClose();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [onClose]);

  return createPortal(
    <>
      <button
        type="button"
        className="rpg-info-scrim"
        aria-label="Close"
        tabIndex={-1}
        onClick={(e) => {
          e.stopPropagation();
          onClose();
        }}
      />
      <dialog
        ref={panel}
        open
        className="rpg-info-pop"
        aria-labelledby={titleId}
        style={
          at
            ? { left: `${at.left}px`, top: `${at.top}px`, width: `${at.width}px` }
            : { left: "-9999px", top: "0", width: `${MAX_WIDTH}px` }
        }
        // A tap inside must not reach a row or a sheet scrim it was opened from.
        onClick={(e) => e.stopPropagation()}
        onKeyDown={(e) => e.stopPropagation()}
      >
        <div className="rpg-info-hd">
          <span id={titleId} className="rpg-info-t">
            {r.title}
          </span>
          <button
            ref={closeBtn}
            type="button"
            className="rpg-info-x"
            aria-label="Close"
            onClick={onClose}
          >
            <XIcon size={14} />
          </button>
        </div>
        <div className="rpg-info-body">
          {lead && <p className="rpg-info-lead">{lead}</p>}
          {r.body.map((p) => (
            <p key={p}>{p}</p>
          ))}
          {r.list && (
            <dl className="rpg-info-list">
              {r.list.map(([t, d]) => (
                <div key={t}>
                  <dt>{t}</dt>
                  <dd>{d}</dd>
                </div>
              ))}
            </dl>
          )}
        </div>
      </dialog>
    </>,
    document.body,
  );
}
