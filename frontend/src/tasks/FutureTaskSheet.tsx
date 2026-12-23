// The future task's detail sheet (docs/plans/FUTURE_TASKS_PLAN.md §7; mock
// docs/mocks/future-tasks/d-detail-sheet.png): its title, when it runs with quick nudges, a
// repeat's runs, jerv's note (an edit makes it the owner's words), the late rule, the done ping,
// and Cancel · Run now · Save. The box checks every change against the booking limits again and
// answers a refusal in the owner's words, which show here as they come.

import { type ReactNode, useEffect, useState } from "react";
import { CalendarIcon, cadence } from "../agent/FutureTasks";
import { localInput } from "../agent/ReminderEditSheet";
import { type FutureTaskEdit, type FutureTaskRow, api } from "../api/client";
import { Sheet } from "../components/Sheet";
import { ftError } from "./Upcoming";

const HOUR = 3_600_000;
const NUDGES: { label: string; ms: number }[] = [
  { label: "+1 hour", ms: HOUR },
  { label: "+1 day", ms: 24 * HOUR },
  { label: "+1 week", ms: 7 * 24 * HOUR },
];
const DEFAULT_LATE = 6;

function whenWords(ms: number): string {
  const at = new Date(ms);
  const day = at.toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
  return `${day} · ${at.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}`;
}

function inWords(ms: number, now: number): string {
  const min = Math.round((ms - now) / 60_000);
  if (min <= 0) return "due now";
  if (min < 60) return `in ${min} min`;
  const h = Math.round(min / 60);
  if (h < 48) return `in ${h} h`;
  return `in ${Math.round(h / 24)} days`;
}

function setByWords(row: FutureTaskRow): string {
  const on = row.created_at
    ? `, ${new Date(row.created_at).toLocaleDateString([], { month: "short", day: "numeric" })}`
    : "";
  if (row.set_by === "owner_ui") return `note edited by you${on}`;
  if (row.set_by === "owner_turn") return `set by jerv when you asked${on}`;
  return `set by jerv, approved by you${on}`;
}

interface Props {
  /** The row to open on, when the caller has it (the Tasks page). */
  row?: FutureTaskRow;
  /** Its id or its series' id, when it doesn't (a chat's card): read from the box. */
  taskId?: string;
  onClose: () => void;
  /** After a save, a cancel or a run: the caller reads its list again. */
  onChanged?: () => void;
  /** Opens the chat that booked it; absent inside that chat. */
  onOpenChat?: (sessionId: string, agent: string) => void;
}

export function FutureTaskSheet({ row: given, taskId, onClose, onChanged, onOpenChat }: Props) {
  const [row, setRow] = useState<FutureTaskRow | null>(given ?? null);
  const [loadError, setLoadError] = useState("");
  useEffect(() => {
    if (given || !taskId) return;
    api
      .futureTaskRow(taskId)
      .then(setRow)
      .catch((err) => setLoadError(ftError(err)));
  }, [given, taskId]);

  return (
    <Sheet title="Future task" onClose={onClose}>
      {row ? (
        <SheetBody row={row} onClose={onClose} onChanged={onChanged} onOpenChat={onOpenChat} />
      ) : (
        <p className={loadError ? "pc-error" : "muted"} role={loadError ? "alert" : undefined}>
          {loadError || "Loading…"}
        </p>
      )}
    </Sheet>
  );
}

function SheetBody({
  row,
  onClose,
  onChanged,
  onOpenChat,
}: {
  row: FutureTaskRow;
  onClose: () => void;
  onChanged: (() => void) | undefined;
  onOpenChat: ((sessionId: string, agent: string) => void) | undefined;
}): ReactNode {
  const now = Date.now();
  const repeat = Boolean(row.every_minutes && row.repeat_count);
  const ended = row.state === "missed" || row.state === "failed";
  const locked = row.state === "running" || row.state === "done" || row.state === "asking";
  // A missed run of a repeat only runs now or drops: its next run is already booked.
  const fixed = locked || (ended && repeat);
  // A missed one-off needs a new time to go back on the books, so it starts from an hour on.
  const startAt = ended ? Math.max(Date.parse(row.fire_at), now) + HOUR : Date.parse(row.fire_at);
  const [title, setTitle] = useState(row.title);
  const [at, setAt] = useState(startAt);
  const [picking, setPicking] = useState(false);
  const [note, setNote] = useState(row.note);
  const lateOf = row.late_hours || DEFAULT_LATE;
  const [late, setLate] = useState(row.late_hours);
  const [ping, setPing] = useState(row.notify_done);
  const runsLeft = row.runs_left ?? 0;
  const [left, setLeft] = useState(runsLeft);
  const [runsOpen, setRunsOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const changes: FutureTaskEdit = {};
  if (at !== Date.parse(row.fire_at) || (ended && !repeat))
    changes.fire_at = new Date(at).toISOString();
  if (title.trim() !== row.title) changes.title = title.trim();
  if (note !== row.note) changes.note = note;
  if (late !== row.late_hours) changes.late_hours = late;
  if (ping !== row.notify_done) changes.notify_done = ping;
  if (repeat && left !== runsLeft) changes.repeat_count = (row.repeat_index ?? 0) + left;
  const dirty = Object.keys(changes).length > 0;

  async function run(work: () => Promise<unknown>): Promise<void> {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await work();
      onChanged?.();
      onClose();
    } catch (err) {
      setError(ftError(err));
      setBusy(false);
    }
  }

  const lastAt = row.last_at ? new Date(row.last_at) : null;
  // The last run moves with the series when Runs at does, and comes sooner as runs are dropped.
  const lastShown =
    lastAt && row.every_minutes
      ? new Date(
          lastAt.getTime() +
            (at - Date.parse(row.fire_at)) -
            (runsLeft - left) * row.every_minutes * 60_000,
        )
      : null;

  return (
    <div className="fts">
      <div className="fts-head">
        <span className="ft-ic" aria-hidden="true">
          <CalendarIcon size={15} />
        </span>
        <span className="fts-from">
          From{" "}
          {onOpenChat ? (
            <button
              type="button"
              className="ftu-link"
              onClick={() => {
                onClose();
                onOpenChat(row.session_id, row.agent);
              }}
            >
              {row.chat_title || "its chat"} ›
            </button>
          ) : (
            <b>{row.chat_title || "this chat"}</b>
          )}{" "}
          · {setByWords(row)}
        </span>
        <span className="ft-chip amb">{inWords(at, now)}</span>
      </div>

      <label className="fts-field">
        <span>Title</span>
        <input
          value={title}
          maxLength={80}
          disabled={locked}
          onChange={(e) => setTitle(e.target.value)}
        />
      </label>

      <div className="fts-field">
        <span>{repeat ? "Next run" : "Runs at"}</span>
        {picking ? (
          <input
            type="datetime-local"
            aria-label={repeat ? "Next run" : "Runs at"}
            value={localInput(at)}
            onChange={(e) => {
              const ms = Date.parse(e.target.value);
              if (!Number.isNaN(ms)) setAt(ms);
            }}
          />
        ) : (
          <output className="fts-when">{whenWords(at)}</output>
        )}
        {!fixed && (
          <div className="fts-nudges">
            {NUDGES.map((n) => (
              <button
                key={n.label}
                type="button"
                className="fts-nudge"
                onClick={() => setAt((v) => v + n.ms)}
              >
                {n.label}
              </button>
            ))}
            <button type="button" className="fts-nudge" onClick={() => setPicking((p) => !p)}>
              Pick…
            </button>
          </div>
        )}
      </div>

      {repeat && row.every_minutes && row.repeat_count && (
        <div className="fts-repeat">
          <button
            type="button"
            className="fts-reprow"
            aria-expanded={runsOpen}
            disabled={locked}
            onClick={() => setRunsOpen((o) => !o)}
          >
            <span>
              <b>Repeat</b>
              <small>
                <span className="ft-rg" aria-hidden="true">
                  ↻
                </span>
                {cadence(row.every_minutes)} · {left} of {row.repeat_count} left
                {lastShown
                  ? ` · last run ${lastShown.toLocaleDateString([], { month: "short", day: "numeric" })}`
                  : ""}
              </small>
            </span>
            <span className="fts-chev" aria-hidden="true">
              ›
            </span>
          </button>
          {runsOpen && (
            <div className="fts-runs">
              <span>Runs left, this one included. It can end sooner, never run longer.</span>
              <span className="fts-step">
                <button
                  type="button"
                  aria-label="One run fewer"
                  disabled={left <= 1}
                  onClick={() => setLeft((n) => n - 1)}
                >
                  −
                </button>
                <b>{left}</b>
                <button
                  type="button"
                  aria-label="One run more"
                  disabled={left >= runsLeft}
                  onClick={() => setLeft((n) => n + 1)}
                >
                  +
                </button>
              </span>
            </div>
          )}
        </div>
      )}

      <label className="fts-field">
        <span>What jerv will do</span>
        <textarea
          value={note}
          rows={4}
          maxLength={2000}
          disabled={locked}
          onChange={(e) => setNote(e.target.value)}
        />
        {note !== row.note && (
          <small className="fts-hint">
            Saved as your words: jerv reads it as what you asked for.
          </small>
        )}
      </label>

      <fieldset className="fts-field fts-late" aria-label="If it can’t start on time">
        <legend>If it can’t start on time</legend>
        <span className="fts-opts">
          <button
            type="button"
            className="fts-opt"
            aria-pressed={late !== 0}
            disabled={locked}
            onClick={() => setLate(lateOf)}
          >
            Run up to {lateOf} h late
          </button>
          <button
            type="button"
            className="fts-opt"
            aria-pressed={late === 0}
            disabled={locked}
            onClick={() => setLate(0)}
          >
            Skip it
          </button>
        </span>
      </fieldset>

      <div className="settings-switch-row fts-ping">
        <span className="settings-meta">
          <b>Tell my phone when it’s done</b>
          <br />
          <small>{repeat ? "After each run." : "When the work is done."}</small>
        </span>
        <button
          type="button"
          role="switch"
          aria-label="Tell my phone when it’s done"
          aria-checked={ping}
          disabled={locked}
          className={`settings-switch ftu-switch${ping ? " on" : ""}`}
          onClick={() => setPing((p) => !p)}
        >
          <span className="knob" />
        </button>
      </div>

      {error && (
        <p className="pc-error" role="alert">
          {error}
        </p>
      )}

      <div className="fts-foot">
        <button
          type="button"
          className="fts-btn rose"
          disabled={busy || row.state === "running" || row.state === "done"}
          onClick={() => void run(() => api.removeFutureTask(row.id))}
        >
          {ended ? "Drop" : repeat ? "Cancel series" : "Cancel task"}
        </button>
        <button
          type="button"
          className="fts-btn"
          disabled={busy || locked}
          onClick={() => void run(() => api.runFutureTaskNow(row.id))}
        >
          Run now
        </button>
        <button
          type="button"
          className="fts-btn amb"
          disabled={busy || fixed || !dirty || !title.trim()}
          onClick={() => void run(() => api.editFutureTask(row.id, changes))}
        >
          Save
        </button>
      </div>
    </div>
  );
}
