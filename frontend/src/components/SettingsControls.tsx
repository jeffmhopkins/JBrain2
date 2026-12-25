// The controls inside an opened line on Server settings and Device settings (DESIGN.md "Server
// settings and Device settings", binding mock docs/mocks/settings-sweep/Controls.dc.html). A
// plain on/off is a switch on the row itself; a choice of two to four opens to one segmented bar
// (PickOne), five or more to a list; a list of things sits apart with quiet icons; and anything
// that deletes looks like it and takes two taps, so the one cell that destroys never reads as
// another Test (owner, 2026-12-25).

import {
  Children,
  type ReactNode,
  type RefObject,
  useEffect,
  useId,
  useRef,
  useState,
} from "react";
import type { PickOption } from "./PickOne";

export type DisarmCause = "pointer" | "focus" | "escape";

/** Disarms a two-tap control when a tap or focus lands anywhere else. Blur alone misses it:
 *  iOS Safari never focuses a tapped button, so it never blurs one either; and an armed row
 *  swaps the trash that had focus for its confirm, which some browsers report as a blur. The
 *  cause says whether focus already went somewhere (a tap or focus elsewhere) or not (Escape). */
export function useDisarmOutside(
  ref: RefObject<HTMLElement | null>,
  armed: boolean,
  disarm: (cause: DisarmCause) => void,
): void {
  const cb = useRef(disarm);
  cb.current = disarm;
  useEffect(() => {
    if (!armed) return;
    const away = (e: Event) => {
      if (ref.current && e.target instanceof Node && !ref.current.contains(e.target))
        cb.current(e.type === "pointerdown" ? "pointer" : "focus");
    };
    const esc = (e: KeyboardEvent) => {
      if (e.key === "Escape") cb.current("escape");
    };
    document.addEventListener("pointerdown", away);
    document.addEventListener("focusin", away);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("pointerdown", away);
      document.removeEventListener("focusin", away);
      document.removeEventListener("keydown", esc);
    };
  }, [armed, ref]);
}

function hasContent(children: ReactNode): boolean {
  return Children.toArray(children).length > 0;
}

/** A plain on/off: the switch is the row, flipped in one tap, with nothing to open. `checked`
 *  null is not read yet, so the switch shows no state it doesn't know. `sub` is the one short
 *  hint, under the name; `children` show under the row (an error, what an On reveals). */
export function SettingSwitch({
  title,
  sub,
  checked,
  onChange,
  disabled = false,
  warn,
  children,
}: {
  title: string;
  sub?: ReactNode;
  checked: boolean | null;
  onChange: (next: boolean) => void;
  disabled?: boolean;
  warn?: string | null | false;
  children?: ReactNode;
}): ReactNode {
  const subId = useId();
  const warnId = useId();
  const described = [warn ? warnId : null, sub ? subId : null].filter(Boolean).join(" ");
  return (
    <div className="sl-line sl-switch-line">
      <button
        type="button"
        role="switch"
        aria-checked={checked === true}
        aria-label={title}
        aria-describedby={described || undefined}
        className="sl-row sl-switch"
        disabled={checked === null || disabled}
        onClick={() => {
          if (checked !== null) onChange(!checked);
        }}
      >
        <span className="sl-t">
          <span className="sl-name">{title}</span>
          {warn && (
            <span className="sl-warn" id={warnId}>
              {warn}
            </span>
          )}
          {sub && (
            <span className="sl-sub" id={subId}>
              {sub}
            </span>
          )}
        </span>
        <span className={`settings-switch${checked ? " on" : ""}`} aria-hidden="true">
          <span className="knob" />
        </span>
      </button>
      {hasContent(children) && <div className="sl-body">{children}</div>}
    </div>
  );
}

/** A value to read, not set (the time zone, the app build): no chevron, and it doesn't open. */
export function SettingValue({
  title,
  value,
  sub,
  mono = false,
  warn,
}: {
  title: string;
  value: ReactNode;
  sub?: ReactNode;
  mono?: boolean;
  warn?: string | null | false;
}): ReactNode {
  return (
    <div className="sl-line">
      <div className="sl-row sl-static">
        <span className="sl-t">
          <span className="sl-name">{title}</span>
          {warn && <span className="sl-warn">{warn}</span>}
          {sub && <span className="sl-sub">{sub}</span>}
        </span>
        <span className={`sl-v${mono ? " mono" : ""}`}>{value}</span>
      </div>
    </div>
  );
}

/** A slider with its value in steel beside its name, live while it slides. `onCommit` is the
 *  release (pointer, key or blur), for a caller that saves once per drag. */
export function SettingSlider({
  label,
  display,
  value,
  min,
  max,
  step = 1,
  disabled = false,
  onInput,
  onCommit,
}: {
  label: string;
  display: ReactNode;
  value: number;
  min: number;
  max: number;
  step?: number;
  disabled?: boolean;
  onInput: (n: number) => void;
  onCommit?: (n: number) => void;
}): ReactNode {
  const commit = onCommit
    ? (e: { currentTarget: HTMLInputElement }) => onCommit(Number(e.currentTarget.value))
    : undefined;
  return (
    <label className="sl-slider">
      <span className="sl-slider-head">
        <span>{label}</span>
        <span className="sl-slider-v">{display}</span>
      </span>
      <input
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        aria-label={label}
        disabled={disabled}
        onChange={(e) => onInput(Number(e.target.value))}
        onPointerUp={commit}
        onKeyUp={commit}
        onBlur={commit}
      />
    </label>
  );
}

/** Five or more choices: a bar that wide wraps into a grid nobody reads as one pick, so they
 *  stack as a list with the picked one checked. */
export function ChoiceList<K extends string>({
  label,
  options,
  value,
  onPick,
}: {
  label: string;
  options: PickOption<K>[];
  value: K | null;
  onPick: (key: K) => void;
}): ReactNode {
  const name = useId();
  return (
    <fieldset className="sl-ilist sl-choices" aria-label={label}>
      {options.map((o) => {
        const on = o.key === value;
        return (
          <label key={o.key} className={`sl-choice${on ? " on" : ""}`}>
            <input
              type="radio"
              name={name}
              checked={on}
              disabled={o.disabled}
              onChange={() => onPick(o.key)}
            />
            <span className="sl-choice-t">
              {o.label}
              {o.sub != null && " "}
              {o.sub != null && <span className="sl-sub">{o.sub}</span>}
            </span>
            {on && <CheckIcon />}
          </label>
        );
      })}
    </fieldset>
  );
}

/** A list of things inside an opened line, inset on the page color: its rows (ItemRow) and,
 *  last, the row that adds one (AddRow). */
export function ItemList({ label, children }: { label: string; children: ReactNode }): ReactNode {
  return (
    <fieldset className="sl-ilist" aria-label={label}>
      {children}
    </fieldset>
  );
}

export interface ItemAction {
  /** The accessible name, naming the item: "Test Kokoro". */
  label: string;
  icon: "play" | "stop" | "edit";
  /** Steel-filled while it runs (a word playing). */
  on?: boolean;
  disabled?: boolean;
  onClick: () => void;
}

export interface ItemRemove {
  /** The trash's accessible name; "Delete <name>" when left out. */
  label?: string;
  /** The word on the armed button: Delete, Revoke, Remove. */
  confirm?: string;
  /** The armed button's accessible name, "<confirm> <name>" when left out. Give one when
   *  `label` already says that, so the arm and the confirm don't share a name. */
  confirmLabel?: string;
  /** Said under the name while armed: what the second tap also takes. */
  note?: ReactNode;
  /** Called as the trash arms, so a row's other two-tap control can disarm: one arm at a time. */
  onArm?: () => void;
  disabled?: boolean;
  onRemove: () => void;
}

/** One thing in an ItemList: its name, a quieter second line, one small steel action and a
 *  quiet trash. The trash only arms the row (it turns rose, with Cancel and the confirm word);
 *  the second tap removes, and a tap anywhere else disarms it. */
export function ItemRow({
  name,
  sub,
  action,
  remove,
  children,
}: {
  name: ReactNode;
  sub?: ReactNode;
  action?: ItemAction | undefined;
  remove?: ItemRemove | undefined;
  /** More controls, before the icons (a text action no icon says). */
  children?: ReactNode;
}): ReactNode {
  const [armed, setArmed] = useState(false);
  const row = useRef<HTMLDivElement>(null);
  const confirmBtn = useRef<HTMLButtonElement>(null);
  const trashBtn = useRef<HTMLButtonElement>(null);
  // Disarming unmounts the confirm that held focus; without this it drops to the body. A tap
  // or focus that landed elsewhere already put it where the owner meant.
  const refocus = useRef(false);
  const disarm = (toTrash: boolean) => {
    refocus.current = toTrash;
    setArmed(false);
  };
  useDisarmOutside(row, armed, (cause) => disarm(cause === "escape"));
  useEffect(() => {
    if (armed) confirmBtn.current?.focus();
    else if (refocus.current) {
      refocus.current = false;
      trashBtn.current?.focus();
    }
  }, [armed]);
  const word = remove?.confirm ?? "Delete";
  const named = typeof name === "string" ? name : "";
  return (
    <div ref={row} className={`sl-irow${armed ? " armed" : ""}`}>
      <span className="sl-irow-t">
        {name}
        {sub != null && sub !== "" && <span className="sl-irow-s">{sub}</span>}
        {armed && remove?.note && <span className="sl-irow-s sl-irow-note">{remove.note}</span>}
      </span>
      {armed && remove ? (
        <>
          <button type="button" className="sl-btn-sm ghost" onClick={() => disarm(true)}>
            Cancel
          </button>
          <button
            ref={confirmBtn}
            type="button"
            className="sl-btn-sm btn-destructive"
            aria-label={remove.confirmLabel ?? `${word} ${named}`.trim()}
            onClick={() => {
              setArmed(false);
              remove.onRemove();
            }}
          >
            {word}
          </button>
        </>
      ) : (
        <>
          {children}
          {action && (
            <button
              type="button"
              className={`sl-icon-btn${action.icon === "edit" ? "" : " play"}${action.on ? " on" : ""}`}
              aria-label={action.label}
              disabled={action.disabled}
              onClick={action.onClick}
            >
              <span>
                {action.icon === "play" && <PlayIcon />}
                {action.icon === "stop" && <StopIcon />}
                {action.icon === "edit" && <EditIcon />}
              </span>
            </button>
          )}
          {remove && (
            <button
              ref={trashBtn}
              type="button"
              className="sl-icon-btn"
              aria-label={remove.label ?? `${word} ${named}`.trim()}
              disabled={remove.disabled}
              onClick={() => {
                remove.onArm?.();
                setArmed(true);
              }}
            >
              <TrashIcon />
            </button>
          )}
        </>
      )}
    </div>
  );
}

/** The last row of an ItemList: a plus and what it adds. It opens a form in place (AddForm). */
export function AddRow({ label, onClick }: { label: string; onClick: () => void }): ReactNode {
  return (
    <button type="button" className="sl-addrow" onClick={onClick}>
      <span className="sl-plus" aria-hidden="true">
        +
      </span>
      {label}
    </button>
  );
}

/** The form an AddRow opens, in the list's place for it. */
export function AddForm({ children }: { children: ReactNode }): ReactNode {
  return <div className="sl-addform">{children}</div>;
}

/** A destructive act (Log out, Revoke): rose, full width, last in its group. The first tap
 *  only arms it, saying what the second does; tapping away disarms. */
export function ConfirmButton({
  children,
  confirmLabel,
  onConfirm,
  disabled = false,
}: {
  children: ReactNode;
  confirmLabel: string;
  onConfirm: () => void;
  disabled?: boolean;
}): ReactNode {
  const [armed, setArmed] = useState(false);
  const ref = useRef<HTMLButtonElement>(null);
  useDisarmOutside(ref, armed, () => setArmed(false));
  return (
    <button
      ref={ref}
      type="button"
      className={`btn-destructive sl-destructive${armed ? " armed" : ""}`}
      disabled={disabled}
      onClick={() => {
        if (!armed) {
          setArmed(true);
          return;
        }
        setArmed(false);
        onConfirm();
      }}
      onBlur={() => setArmed(false)}
    >
      {armed ? confirmLabel : children}
    </button>
  );
}

/** The one muted hint of an opened line. A standing caution goes here too, never in amber. */
export function SettingHint({ children }: { children: ReactNode }): ReactNode {
  return <p className="sl-hint">{children}</p>;
}

function PlayIcon(): ReactNode {
  return (
    <svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true">
      <path d="M5 3.2v9.6a.6.6 0 0 0 .9.5l7.6-4.8a.6.6 0 0 0 0-1L5.9 2.7a.6.6 0 0 0-.9.5z" />
    </svg>
  );
}

function StopIcon(): ReactNode {
  return (
    <svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true">
      <rect x="3.5" y="3.5" width="9" height="9" rx="1.5" />
    </svg>
  );
}

function EditIcon(): ReactNode {
  return (
    <svg
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M10.5 3l2.5 2.5L6 12.5 3 13l.5-3z" />
    </svg>
  );
}

function TrashIcon(): ReactNode {
  return (
    <svg
      viewBox="0 0 20 20"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M3.5 5.5h13M8 5.5V4a1 1 0 0 1 1-1h2a1 1 0 0 1 1 1v1.5M5.5 5.5l.8 10.6a1 1 0 0 0 1 .9h5.4a1 1 0 0 0 1-.9l.8-10.6M8.5 9v5M11.5 9v5" />
    </svg>
  );
}

function CheckIcon(): ReactNode {
  return (
    <svg
      className="sl-check"
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M3.5 8.5l3 3 6-7" />
    </svg>
  );
}
