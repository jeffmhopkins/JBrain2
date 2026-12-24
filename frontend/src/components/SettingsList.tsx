// The rows of Server settings and Device settings (DESIGN.md "Server settings and Device
// settings", binding mock docs/mocks/settings-sweep/Main.dc.html). They read as a chat's
// Settings tab (agent/SettingRow.tsx: a name, its value, a chevron) but open IN PLACE: the
// owner wanted every setting reachable from the one screen, never a page or a sheet per
// category (2026-12-24). A category opens to its settings; a setting opens to its controls
// and one short hint. One of each is open at a time, so the screen never grows into the long
// scroll of cards it replaced.

import {
  type ReactNode,
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from "react";

/** Which one of a set of rows is open; picking the open one closes it. */
export function useOpenOne(initial: string | null = null): [string | null, (id: string) => void] {
  const [open, setOpen] = useState<string | null>(initial);
  const toggle = useCallback((id: string) => setOpen((o) => (o === id ? null : id)), []);
  return [open, toggle];
}

/** Calls `onClosed` with the row that just folded. A closed row's summary is read once, so
 *  what changed inside it (a phone let in, a key revoked) re-reads as the owner folds it. */
export function useOnClosed(open: string | null, onClosed: (id: string) => void): void {
  const last = useRef(open);
  const cb = useRef(onClosed);
  cb.current = onClosed;
  useEffect(() => {
    const was = last.current;
    last.current = open;
    if (was !== null && was !== open) cb.current(was);
  }, [open]);
}

interface LineSlot {
  open: string | null;
  toggle: (id: string) => void;
}

// A category hands its lines one shared "which is open", so opening a second closes the first.
const LineContext = createContext<LineSlot | null>(null);

/** A heading over one card of rows. */
export function SettingsSection({
  title,
  sub,
  children,
}: {
  title: string;
  sub?: string;
  children: ReactNode;
}): ReactNode {
  return (
    <>
      <h2 className="sl-sec">
        {title}
        {sub && <span className="sl-sec-sub">{sub}</span>}
      </h2>
      <div className="sl-group">{children}</div>
    </>
  );
}

/** The amber line under a row's name: the first warning that is in force. */
function firstWarning(warnings: readonly (string | null | undefined | false)[]): string | null {
  for (const w of warnings) if (w) return w;
  return null;
}

/** A category: its name and a summary value, opening in place to its settings. Closed, it
 *  carries the first privacy warning in force among them, so a risky choice is never hidden
 *  behind a folded row. */
export function SettingsCategory({
  title,
  value,
  warnings = [],
  open,
  onToggle,
  initialLine,
  children,
}: {
  title: string;
  value?: ReactNode;
  warnings?: readonly (string | null | undefined | false)[];
  open: boolean;
  onToggle: () => void;
  /** The setting to show open on arrival, as a return from an outside flow (Gmail's OAuth)
   *  does, so its outcome isn't hidden behind a folded line. */
  initialLine?: string | undefined;
  children: ReactNode;
}): ReactNode {
  const [line, setLine] = useState<string | null>(open ? (initialLine ?? null) : null);
  const slot = useMemo(
    () => ({ open: line, toggle: (id: string) => setLine((o) => (o === id ? null : id)) }),
    [line],
  );
  // Reopened, a category starts folded again rather than where it was left.
  useEffect(() => {
    if (!open) setLine(null);
  }, [open]);
  const bodyId = useId();
  const warn = open ? null : firstWarning(warnings);
  return (
    <div className={`sl-cat${open ? " open" : ""}`}>
      <button
        type="button"
        className="sl-row"
        aria-expanded={open}
        aria-controls={open ? bodyId : undefined}
        onClick={onToggle}
      >
        <span className="sl-t">
          <span className="sl-name">{title}</span>
          {warn && <span className="sl-warn">{warn}</span>}
        </span>
        {value != null && value !== "" && <span className="sl-v">{value}</span>}
        <span className={`sl-chev${open ? " open" : ""}`} aria-hidden="true">
          ›
        </span>
      </button>
      {open && (
        <div className="sl-nest" id={bodyId}>
          <LineContext.Provider value={slot}>{children}</LineContext.Provider>
        </div>
      )}
    </div>
  );
}

/** A small heading between the settings of one category. */
export function SettingsSub({ title, sub }: { title: string; sub?: string }): ReactNode {
  return (
    <h3 className="sl-nsec">
      {title}
      {sub && <span className="sl-sec-sub">{sub}</span>}
    </h3>
  );
}

/** One setting: its name and value, opening in place to its controls and a one-line hint.
 *  `warn` shows on the line while the risky choice is on, open or closed. Outside a category
 *  (a card rendered alone) a line keeps its own open state. */
export function SettingLine({
  id,
  title,
  value,
  changed = false,
  warn,
  hint,
  children,
}: {
  id: string;
  title: ReactNode;
  value?: ReactNode;
  /** The value differs from the default: it reads in the accent, as a chat's rows do. */
  changed?: boolean;
  warn?: string | null | false;
  hint?: ReactNode;
  children?: ReactNode;
}): ReactNode {
  const slot = useContext(LineContext);
  const [alone, toggleAlone] = useOpenOne();
  const open = slot ? slot.open === id : alone === id;
  const toggle = () => (slot ? slot.toggle(id) : toggleAlone(id));
  const bodyId = useId();
  return (
    <div className={`sl-line${open ? " open" : ""}`}>
      <button
        type="button"
        className="sl-row"
        aria-expanded={open}
        aria-controls={open ? bodyId : undefined}
        onClick={toggle}
      >
        <span className="sl-t">
          <span className="sl-name">{title}</span>
          {warn && <span className="sl-warn">{warn}</span>}
        </span>
        {value != null && value !== "" && (
          <span className={`sl-v${changed ? " changed" : ""}`}>{value}</span>
        )}
        <span className={`sl-chev${open ? " open" : ""}`} aria-hidden="true">
          ›
        </span>
      </button>
      {open && (
        <div className="sl-body" id={bodyId}>
          {children}
          {hint && <p className="sl-hint">{hint}</p>}
        </div>
      )}
    </div>
  );
}

/** The boxed amber warning inside an opened setting. */
export function SettingWarn({ children }: { children: ReactNode }): ReactNode {
  return <p className="sl-warnbox">{children}</p>;
}
