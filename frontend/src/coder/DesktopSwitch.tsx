// The desktop switch (CODER_SESSIONS_PLAN C6b), one control at create and at a start: Off /
// On in the sheet's segmented style, with what it costs said under it.
import { type ReactNode, useId } from "react";
import { PickOne } from "../components/PickOne";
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
      <PickOne
        label="Desktop"
        describedBy={line}
        options={[
          { key: "off", label: "Off", disabled },
          { key: "on", label: "On", disabled },
        ]}
        value={on ? "on" : "off"}
        onPick={(k) => onChange(k === "on")}
      />
      <span className="coder-modeline" id={line}>
        {DESKTOP_LINE}
      </span>
    </div>
  );
}
