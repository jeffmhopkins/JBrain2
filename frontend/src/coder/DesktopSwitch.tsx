// The desktop switch (CODER_SESSIONS_PLAN C6b), one control at create and at a start: Off /
// On in the sheet's segmented style, with what it costs said under it.
import { type ReactNode, useId } from "react";
import { DESKTOP_LINE } from "./format";

export function DesktopSwitch({
  on,
  onChange,
  disabled = false,
}: {
  on: boolean;
  onChange: (on: boolean) => void;
  disabled?: boolean;
}): ReactNode {
  const line = useId();
  return (
    <div className="coder-field">
      <span className="coder-k">Desktop</span>
      <div className="coder-seg" role="group" aria-label="Desktop" aria-describedby={line}>
        {([false, true] as const).map((value) => (
          <button
            key={String(value)}
            type="button"
            aria-pressed={on === value}
            className={on === value ? "on" : ""}
            disabled={disabled}
            onClick={() => onChange(value)}
          >
            {value ? "On" : "Off"}
          </button>
        ))}
      </div>
      <span className="coder-modeline" id={line}>
        {DESKTOP_LINE}
      </span>
    </div>
  );
}
