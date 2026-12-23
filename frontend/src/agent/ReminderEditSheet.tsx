// The reminder strip's edit sheet (owner 2026-12-20: "a little edit icon pencil, that when
// clicked pops up a little model I can change the reminder time"). Quick nudges for the common
// case, and a date-time field for any other time; it replaced the row's bare +5 min. Stopping
// one lives here too, behind a second tap, since the row's one-tap X lost a reminder by
// accident (owner, 2026-12-23).

import { type ReactNode, useState } from "react";
import { ApiError, type ChatReminder } from "../api/client";
import { Sheet } from "../components/Sheet";

const NUDGES: { label: string; minutes: number }[] = [
  { label: "+5 min", minutes: 5 },
  { label: "+15 min", minutes: 15 },
  { label: "+1 hour", minutes: 60 },
];

/** The server's words for a refused move ("a reminder can be at most 30 days ahead"). */
function reason(exc: unknown): string | null {
  if (!(exc instanceof ApiError) || exc.status !== 409 || !exc.message) return null;
  return `${exc.message.charAt(0).toUpperCase()}${exc.message.slice(1)}.`;
}

const pad = (n: number) => String(n).padStart(2, "0");

/** A time as a `datetime-local` value, in this device's zone, to the minute. */
export function localInput(ms: number): string {
  const d = new Date(ms);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** How many stopping it ends: the open occurrence of a series is the whole rest of it. */
export function stopsLeft(r: ChatReminder): number {
  return r.repeat_count && r.repeat_index != null
    ? Math.max(1, r.repeat_count - r.repeat_index)
    : 1;
}

interface Props {
  reminder: ChatReminder;
  /** Set the reminder to go off at this ISO time; rejects with the server's reason. */
  onMove: (fireAt: string) => Promise<void>;
  /** Cancel it (and the rest of its series); rejects when the box refused. */
  onStop: () => Promise<void>;
  onClose: () => void;
}

export function ReminderEditSheet({ reminder, onMove, onStop, onClose }: Props): ReactNode {
  const [value, setValue] = useState(() => localInput(Date.parse(reminder.fire_at)));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  const left = stopsLeft(reminder);

  const stop = async () => {
    setSaving(true);
    setError(null);
    try {
      await onStop();
      onClose();
    } catch {
      setError("Couldn't stop that reminder.");
      setSaving(false);
      setConfirming(false);
    }
  };

  const save = async (ms: number) => {
    if (Number.isNaN(ms)) {
      setError("Pick a date and time.");
      return;
    }
    if (ms <= Date.now()) {
      setError("Pick a time later than now.");
      return;
    }
    setSaving(true);
    setError(null);
    try {
      await onMove(new Date(ms).toISOString());
      onClose();
    } catch (exc) {
      setError(reason(exc) ?? "Couldn't change that reminder.");
      setSaving(false);
    }
  };

  // A nudge counts from the reminder's own time, or from now once that has passed, the way
  // the old +5 snooze did.
  const base = Math.max(Date.parse(reminder.fire_at), Date.now());

  return (
    <Sheet title="Change reminder" onClose={onClose}>
      <div className="rem-edit">
        <p className="rem-edit-msg">{reminder.message}</p>
        <div className="rem-edit-nudges">
          {NUDGES.map((n) => (
            <button
              key={n.minutes}
              type="button"
              className="rem-edit-nudge"
              disabled={saving}
              onClick={() => void save(base + n.minutes * 60_000)}
            >
              {n.label}
            </button>
          ))}
        </div>
        <label className="rem-edit-field">
          <span>Go off at</span>
          <input
            type="datetime-local"
            value={value}
            min={localInput(Date.now())}
            onChange={(e) => setValue(e.target.value)}
          />
        </label>
        {error ? (
          <p className="rem-edit-error" role="alert">
            {error}
          </p>
        ) : null}
        {confirming ? (
          <div className="rem-edit-stop-ask" role="group" aria-label="Stop it?">
            <p className="rem-edit-stop-q">
              {left > 1
                ? `Stop all ${left} still to come? None of them will go off.`
                : "Stop it? It won't go off, and jerv won't get its turn."}
            </p>
            <div className="rem-edit-actions">
              <button
                type="button"
                className="rem-edit-cancel"
                onClick={() => setConfirming(false)}
              >
                Keep it
              </button>
              <button
                type="button"
                className="rem-edit-stop-yes"
                disabled={saving}
                onClick={() => void stop()}
              >
                Stop it
              </button>
            </div>
          </div>
        ) : null}
        <div className="rem-edit-actions">
          <button
            type="button"
            className="rem-edit-stop"
            disabled={saving || confirming}
            onClick={() => setConfirming(true)}
          >
            {left > 1 ? `Stop all ${left} left` : "Stop this reminder"}
          </button>
          <button type="button" className="rem-edit-cancel" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="rem-edit-save"
            disabled={saving || !value}
            onClick={() => void save(new Date(value).getTime())}
          >
            Save
          </button>
        </div>
      </div>
    </Sheet>
  );
}
