// The owner's mid-turn messages under jerv's live turn (docs/mocks/midturn-message/, the
// owner's pick 2026-12-21): dashed with a clock while they wait for jerv's next step, solid
// with a check once that step read them (one check, not two: owner 2026-12-21).

import type { ReactNode } from "react";
import { CheckIcon, ClockIcon } from "../components/icons";
import { AttachmentChip } from "./AttachmentChip";
import { RelayReadNote } from "./ChatMessage";
import type { MidTurnNote } from "./transcript";

function clock(ms: number): string {
  return new Date(ms).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

export function MidTurnNotes({ notes }: { notes: readonly MidTurnNote[] }): ReactNode {
  return notes.map((n) =>
    n.relay ? (
      <RelayReadNote key={n.id} note={n.relay} text={n.text} />
    ) : (
      <div
        key={n.id}
        className={`bubble me midturn${n.readAt === undefined ? " waiting" : ""}`}
        data-note={n.id}
      >
        {n.files && n.files.length > 0 && (
          <div className="att-chips">
            {n.files.map((att) => (
              <AttachmentChip key={att.id} att={att} />
            ))}
          </div>
        )}
        {n.text}
        <output className="midturn-state">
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
      </div>
    ),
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
