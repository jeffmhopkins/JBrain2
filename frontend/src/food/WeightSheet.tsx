// The weigh-in (mock B frame 3): one number, already holding the last weigh-in, nudged in
// 0.2 lb (0.1 kg) steps or typed, so most mornings it is two taps. No target is shown: the
// owner set none. From the Log tab it fixes a weigh-in instead (F4): the same number, its
// Save rewrites that entry, and Delete sits behind the house second tap.

import { useRef, useState } from "react";
import { Sheet } from "../components/Sheet";
import { MinusIcon, PlusIcon } from "../components/icons";
import {
  WEIGHT_STEP,
  clockTime,
  convertWeight,
  dayTitle,
  localDate,
  roundWeight,
  stepWeight,
  weightText,
} from "./format";
import type { WeightEntry, WeightUnit } from "./types";

export const DEFAULT_WEIGHT = { value: 180, unit: "lb" as WeightUnit };

function lastWhen(iso: string): string {
  const today = localDate();
  const date = localDate(new Date(iso));
  if (date === today) return clockTime(iso);
  return dayTitle(date, today).replace("Yesterday", "yesterday");
}

interface WeightSheetProps {
  last: WeightEntry | null;
  /** "now", or the past day a weigh-in is being added to. */
  when: string;
  onClose: () => void;
  /** `clientId` is made once per opening, so a Save retried after a failure is one weigh-in. */
  onSave: (value: number, unit: WeightUnit, clientId: string) => Promise<void>;
  /** Fixing this weigh-in rather than adding one. */
  editing?: WeightEntry | undefined;
  onDelete?: (() => Promise<void>) | undefined;
}

export function WeightSheet({ last, when, onClose, onSave, editing, onDelete }: WeightSheetProps) {
  const start = editing ?? last;
  const [unit, setUnit] = useState<WeightUnit>(start?.unit ?? DEFAULT_WEIGHT.unit);
  const [value, setValue] = useState(roundWeight(start?.value ?? DEFAULT_WEIGHT.value));
  const [armed, setArmed] = useState(false);
  const [typing, setTyping] = useState<string | null>(null);
  const clientId = useRef<string | null>(null);
  // What the last failed Save sent: a retry of the same number keeps its client_id (one
  // weigh-in), an edited one gets a new id so the box doesn't take it for the old one. If the
  // failed save had in fact landed, the edited retry makes a second weigh-in; that is by
  // design, since dropping the owner's correction would be worse and the extra can be deleted.
  const tried = useRef<{ value: number; unit: WeightUnit } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function commitTyped(): number {
    if (typing === null) return value;
    const n = Number(typing.replace(",", "."));
    const next = Number.isFinite(n) && n > 0 ? roundWeight(n) : value;
    setValue(next);
    setTyping(null);
    return next;
  }

  function pickUnit(next: WeightUnit) {
    const v = commitTyped();
    setValue(convertWeight(v, unit, next));
    setUnit(next);
  }

  async function save() {
    const v = commitTyped();
    if (tried.current && (tried.current.value !== v || tried.current.unit !== unit)) {
      clientId.current = null;
    }
    clientId.current ??= crypto.randomUUID();
    tried.current = { value: v, unit };
    setBusy(true);
    setError(null);
    try {
      await onSave(v, unit, clientId.current);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  }

  const lastText = editing
    ? `Weighed ${lastWhen(editing.measured_at)}`
    : last === null
      ? null
      : `Last weighed ${lastWhen(last.measured_at)}`;

  return (
    <Sheet title={editing ? "Fix weigh-in" : "Weigh-in"} onClose={onClose}>
      <div className="food-wsheet">
        <div className="food-w-head">
          <span className="food-lab">Weight · {when}</span>
          <fieldset className="seg-row food-unit" aria-label="Unit">
            {(["lb", "kg"] as const).map((u) => (
              <button
                key={u}
                type="button"
                aria-pressed={unit === u}
                className={`seg${unit === u ? " seg-on" : ""}`}
                onClick={() => pickUnit(u)}
              >
                {u}
              </button>
            ))}
          </fieldset>
        </div>
        <div className="food-w-row">
          <button
            type="button"
            className="food-step-btn"
            aria-label="Less"
            onClick={() => setValue(stepWeight(commitTyped(), unit, -1))}
          >
            <MinusIcon />
          </button>
          {typing === null ? (
            <button
              type="button"
              className="food-w-num"
              aria-label={`${weightText(value)} ${unit}, tap to type`}
              onClick={() => setTyping(weightText(value))}
            >
              {weightText(value)}
            </button>
          ) : (
            <input
              className="food-w-num food-w-input"
              inputMode="decimal"
              aria-label={`Weight in ${unit}`}
              // biome-ignore lint/a11y/noAutofocus: the owner tapped the number to type it.
              autoFocus
              value={typing}
              onChange={(e) => setTyping(e.target.value)}
              onBlur={commitTyped}
              onKeyDown={(e) => {
                if (e.key === "Enter") commitTyped();
              }}
            />
          )}
          <button
            type="button"
            className="food-step-btn"
            aria-label="More"
            onClick={() => setValue(stepWeight(commitTyped(), unit, 1))}
          >
            <PlusIcon />
          </button>
        </div>
        <p className="food-hint">
          {lastText ? `${lastText} · ` : ""}each tap is {WEIGHT_STEP[unit]} {unit} · tap the number
          to type it
        </p>
        {error && (
          <p className="food-error-line" role="alert">
            {error}
          </p>
        )}
        <button
          type="button"
          className="food-btn food-btn-primary food-btn-block"
          disabled={busy}
          onClick={() => void save()}
        >
          Save weight
        </button>
        {onDelete && (
          <button
            type="button"
            className={`sheet-action sheet-action-danger${armed ? " armed" : ""}`}
            disabled={busy}
            onBlur={() => setArmed(false)}
            onClick={() => {
              if (!armed) {
                setArmed(true);
                return;
              }
              setBusy(true);
              onDelete().catch((e: unknown) => {
                setError(e instanceof Error ? e.message : String(e));
                setBusy(false);
              });
            }}
          >
            {armed ? "Tap again — deletes this weigh-in and its note" : "Delete weigh-in"}
          </button>
        )}
      </div>
    </Sheet>
  );
}
