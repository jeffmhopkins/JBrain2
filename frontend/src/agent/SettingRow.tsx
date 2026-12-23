// One line of a chat's Settings tab (owner's pick A of docs/mocks/chat-settings/, 2026-12-23:
// the page was "dense and hard to look at"): the setting's name and its current value, a tap
// opening a sheet that holds the choices and the explanation. A value that differs from the
// default reads in the accent, so what was changed stands out without reading every row.

import type { ReactNode } from "react";
import { Sheet } from "../components/Sheet";

export function SettingRow({
  title,
  value,
  changed = false,
  onOpen,
}: {
  title: string;
  value: ReactNode;
  changed?: boolean;
  onOpen: () => void;
}): ReactNode {
  return (
    <button type="button" className="cp-row cp-line" onClick={onOpen}>
      <span className="cp-line-t">{title}</span>
      <span className={`cp-line-v${changed ? " changed" : ""}`}>{value}</span>
      <span className="cp-chev" aria-hidden="true">
        ›
      </span>
    </button>
  );
}

/** The sheet a row opens: the controls, then what the current choice means. */
export function SettingSheet({
  title,
  hint,
  onClose,
  children,
}: {
  title: string;
  hint?: ReactNode;
  onClose: () => void;
  children: ReactNode;
}): ReactNode {
  return (
    <Sheet title={title} onClose={onClose}>
      <div className="cp-sheet">
        {children}
        {hint && <p className="cp-sheet-hint">{hint}</p>}
      </div>
    </Sheet>
  );
}
