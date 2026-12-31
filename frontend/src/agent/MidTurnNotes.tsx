// The owner's mid-turn messages under jerv's live turn (docs/mocks/midturn-message/, the
// owner's pick 2026-12-21): dashed with a clock while they wait for jerv's next step, solid
// with a check once that step read them (one check, not two: owner 2026-12-21). The check
// line is news, not a record: it shows for READ_LINE_MS after the read, fades, and the bubble
// glides down to its text (owner, 2026-12-29), so a chat opened later never shows it.

import { type ReactNode, useEffect, useRef, useState } from "react";
import { CheckIcon, ClockIcon } from "../components/icons";
import { useHeightGlide } from "../heightGlide";
import { AttachmentChip } from "./AttachmentChip";
import { RelayReadNote } from "./ChatMessage";
import { RefHooks } from "./MessageMenu";
import { type NoteTargets, wordedRefs } from "./messageRefs";
import type { MidTurnNote } from "./transcript";

function clock(ms: number): string {
  return new Date(ms).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

export const READ_LINE_MS = 15_000;
export const READ_FADE_MS = 400;

type ReadPhase = "shown" | "fading" | "gone";

function phaseAt(readAt: number | undefined, now: number): ReadPhase {
  if (readAt === undefined) return "shown";
  const since = now - readAt;
  if (since >= READ_LINE_MS + READ_FADE_MS) return "gone";
  return since >= READ_LINE_MS ? "fading" : "shown";
}

/** Where the read line is in its showing, from jerv's read and the time now. */
function useReadPhase(readAt: number | undefined): ReadPhase {
  const [phase, setPhase] = useState(() => phaseAt(readAt, Date.now()));
  useEffect(() => {
    const now = Date.now();
    const at = phaseAt(readAt, now);
    setPhase(at);
    // A line already gone stays gone: a timer stepping it back through "fading" would bring
    // it back for a frame and glide the bubble open and shut.
    if (readAt === undefined || at === "gone") return;
    // The box's clock and the phone's can disagree: a read stamped ahead of the phone still
    // shows for no longer than the window.
    const since = Math.max(0, now - readAt);
    const timers = [setTimeout(() => setPhase("gone"), READ_LINE_MS + READ_FADE_MS - since)];
    if (at === "shown") timers.push(setTimeout(() => setPhase("fading"), READ_LINE_MS - since));
    return () => {
      for (const t of timers) clearTimeout(t);
    };
  }, [readAt]);
  return phase;
}

const NOWHERE = (_: number) => {};

export function MidTurnNotes({
  notes,
  targets,
  onJump = NOWHERE,
}: {
  notes: readonly MidTurnNote[];
  /** Where each note's quote or correction points (`messageLinks`), by note id. */
  targets?: NoteTargets | undefined;
  onJump?: (index: number) => void;
}): ReactNode {
  return notes.map((n) =>
    n.relay ? (
      <RelayReadNote key={n.id} note={n.relay} text={n.text} />
    ) : (
      <OwnNote key={n.id} n={n} targets={targets?.[n.id]} onJump={onJump} />
    ),
  );
}

function OwnNote({
  n,
  targets,
  onJump,
}: {
  n: MidTurnNote;
  targets: readonly number[] | undefined;
  onJump: (index: number) => void;
}): ReactNode {
  // A note rides a tool result, so a correction or quote goes in as words for the model; the
  // owner sees it as the hook a send draws, over just what he wrote (owner, 2026-12-31).
  const { refs, body } = wordedRefs(n.text);
  const box = useRef<HTMLDivElement | null>(null);
  const phase = useReadPhase(n.readAt);
  // Glides only for the line going, so the chat follows the bubble down by the pixel.
  useHeightGlide(box, phase === "gone");
  return (
    <div
      ref={box}
      className={`bubble me midturn${n.readAt === undefined ? " waiting" : ""}`}
      data-note={n.id}
    >
      {refs.length > 0 && <RefHooks refs={refs} targets={targets} onJump={onJump} inBubble />}
      {n.files && n.files.length > 0 && (
        <div className="att-chips">
          {n.files.map((att) => (
            <AttachmentChip key={att.id} att={att} />
          ))}
        </div>
      )}
      {body}
      {phase !== "gone" && (
        <output className={`midturn-state${phase === "fading" ? " fading" : ""}`}>
          {n.readAt === undefined ? (
            <>
              <ClockIcon size={13} />
              <span>Sent · jerv reads it after this step</span>
            </>
          ) : (
            <>
              <CheckIcon size={13} />
              <span>Read by jerv · {clock(n.readAt)}</span>
            </>
          )}
        </output>
      )}
    </div>
  );
}

/** The line under a message that was sent mid-turn but reached jerv after that turn ended. */
export function LateNoteLine(): ReactNode {
  return (
    <output className="midturn-state">
      <CheckIcon size={13} />
      <span>jerv had finished · sent as your next message</span>
    </output>
  );
}
