// The Tasks page's Upcoming section (docs/plans/FUTURE_TASKS_PLAN.md §7, layout A; mocks
// docs/mocks/future-tasks/ A and I): every chat's future tasks, one card per chat, above the
// standing tasks. The box holds every limit and every state; this shows them and sends the
// owner's taps. Organize mode never reaches here: these are ordered by time only.

import { type ReactNode, useState } from "react";
import { CalendarIcon, cadence } from "../agent/FutureTasks";
import {
  ApiError,
  type FutureTaskBoard,
  type FutureTaskChat,
  type FutureTaskRow,
  api,
} from "../api/client";
import { ChevronRightIcon } from "../components/icons";

const DAY_MS = 86_400_000;
// The budget bar shows on its own from this many set, before the cap is close.
export const BUDGET_SHOWS_AT = 40;

const DOMAIN_LABEL: Record<string, string> = {
  health: "Health",
  finance: "Finance",
  location: "Location",
};

const AGENT_LABEL: Record<string, string> = {
  jerv: "Jerv",
  curator: "Curator",
  teacher: "Teacher",
  archivist: "Archivist",
  jmolt_observer: "jmolt",
};

export function ftError(err: unknown): string {
  if (err instanceof ApiError && err.message) return err.message;
  return err instanceof Error ? err.message : String(err);
}

function timeOf(at: Date): string {
  return at.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

function sameDay(a: Date, b: Date): boolean {
  return a.toDateString() === b.toDateString();
}

function ordinal(n: number): string {
  const tail =
    n % 100 >= 11 && n % 100 <= 13 ? "th" : ({ 1: "st", 2: "nd", 3: "rd" }[n % 10] ?? "th");
  return `${n}${tail}`;
}

function ago(iso: string, now: number): string {
  const min = Math.max(0, Math.round((now - Date.parse(iso)) / 60_000));
  if (min < 60) return `${min} min ago`;
  const h = Math.round(min / 60);
  return h < 48 ? `${h} h ago` : `${Math.round(h / 24)} days ago`;
}

function until(iso: string, now: number): string {
  const min = Math.max(0, Math.round((Date.parse(iso) - now) / 60_000));
  if (min < 60) return `in ${min} min`;
  const h = Math.round(min / 60);
  return h < 48 ? `in ${h}h` : `in ${Math.round(h / 24)} days`;
}

/** The day block: TODAY over the time for today, the weekday over the date otherwise; amber
 * within a day, rose once it was missed or failed. */
export function RowDate({ row, now }: { row: FutureTaskRow; now: number }): ReactNode {
  const at = new Date(row.fire_at);
  const today = sameDay(at, new Date(now));
  const ended = row.state === "missed" || row.state === "failed";
  const soon = !ended && row.state !== "done" && at.getTime() - now < DAY_MS;
  const tone = ended ? " ended" : soon ? " soon" : "";
  return (
    <span className={`ft-date${tone}`} aria-hidden="true">
      <span className="ft-d1">
        {today ? "Today" : at.toLocaleDateString([], { weekday: "short" })}
      </span>
      <span className="ft-d2">
        {today
          ? at
              .toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })
              .replace(/\s?[AP]M$/i, "")
          : at.toLocaleDateString([], { month: "short", day: "numeric" })}
      </span>
    </span>
  );
}

/** "Every 2 weeks · 3 of 6 left", or for a run that's done, "Weekly · next Tue Dec 29 · 2 of 4 left". */
export function runsLine(row: FutureTaskRow): string | null {
  if (!row.every_minutes || !row.repeat_count) return null;
  const left = `${row.runs_left ?? 0} of ${row.repeat_count} left`;
  if (row.state === "done" && row.next_at) {
    const at = new Date(row.next_at);
    const day = at.toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
    return `${cadence(row.every_minutes)} · next ${day} · ${left}`;
  }
  return `${cadence(row.every_minutes)} · ${left}`;
}

function firstLine(note: string): string {
  return (
    note
      .split("\n")
      .find((l) => l.trim())
      ?.trim() ?? ""
  );
}

/** The line under the title: when, then the note's first line or the series' place. */
function subLine(row: FutureTaskRow, now: number): string {
  const at = new Date(row.fire_at);
  if (row.state === "waiting" || row.state === "queued") return `Due ${ago(row.fire_at, now)}`;
  if (row.state === "running") return `Started ${ago(row.fire_at, now)}`;
  if (row.state === "missed" && row.late_until) {
    return `${timeOf(at)} · couldn’t start by ${timeOf(new Date(row.late_until))}`;
  }
  const when = sameDay(at, new Date(now))
    ? `${timeOf(at)} today`
    : sameDay(at, new Date(now + DAY_MS))
      ? `${timeOf(at)} tomorrow`
      : timeOf(at);
  const note = firstLine(row.note);
  return note ? `${when} · ${note}` : when;
}

/** The one pill under a row's title, or null for a task simply waiting for its time. */
export function StatePill({ row }: { row: FutureTaskRow }): ReactNode {
  switch (row.state) {
    case "waiting":
      return (
        <span className="ftu-pill amb">
          <span className="ftu-pulse" aria-hidden="true" />
          Waiting · you’re in this chat
        </span>
      );
    case "queued":
      return (
        <span className="ftu-pill">
          Queued · {row.place === 1 || row.place === null ? "next" : ordinal(row.place)} in line
        </span>
      );
    case "running":
      return (
        <span className="ftu-pill amb">
          <span className="ftu-pulse" aria-hidden="true" />
          Running now
        </span>
      );
    case "asking":
      return <span className="ftu-pill amb">Needs your OK</span>;
    case "missed":
      return <span className="ftu-pill rose">Missed · it couldn’t start in time</span>;
    case "failed":
      return (
        <span className="ftu-pill rose">Failed{row.last_error ? ` · ${row.last_error}` : ""}</span>
      );
    case "done": {
      const at = row.finished_at ? timeOf(new Date(row.finished_at)) : "";
      return (
        <span className="ftu-pill ok">
          {row.notify_done ? `Done · told you at ${at}` : `Done · ${at}`}
        </span>
      );
    }
    default:
      return null;
  }
}

function ChatChip({ chat }: { chat: { domain: string; agent: string } }): ReactNode {
  const domain = DOMAIN_LABEL[chat.domain];
  if (domain) return <span className={`ftu-chip dom-${chat.domain}`}>{domain}</span>;
  return <span className="ftu-chip">{AGENT_LABEL[chat.agent] ?? chat.agent}</span>;
}

interface Props {
  board: FutureTaskBoard;
  /** The Upcoming chip is on: the budget bar always shows. */
  only: boolean;
  onOpenChat: (sessionId: string, agent: string) => void;
  onOpenTask: (row: FutureTaskRow) => void;
  /** Re-read the board after a change. */
  onChanged: () => void;
  onToast: (text: string) => void;
}

export function UpcomingSection({
  board,
  only,
  onOpenChat,
  onOpenTask,
  onChanged,
  onToast,
}: Props): ReactNode {
  const [showHidden, setShowHidden] = useState(false);
  const [ranOpen, setRanOpen] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const now = Date.now();

  const chats = board.upcoming.filter((c) => c.listed || showHidden);
  // Hidden chats count too: nothing that wakes the box is ever left out of the number.
  const count = upcomingCount(board);
  const shown = chats.reduce((n, c) => n + c.rows.length, 0);
  const firstDue = chats
    .flatMap((c) => c.rows)
    .filter((r) => r.state === "scheduled")
    .map((r) => r.fire_at)
    .sort()[0];

  async function act(row: FutureTaskRow, work: () => Promise<unknown>, done: string) {
    if (busy) return;
    setBusy(row.id);
    try {
      await work();
      onToast(done);
    } catch (err) {
      onToast(ftError(err));
    } finally {
      setBusy(null);
      onChanged();
    }
  }

  const repeat = (r: FutureTaskRow) => Boolean(r.every_minutes && r.repeat_count);

  function renderRow(chat: FutureTaskChat, row: FutureTaskRow): ReactNode {
    const runs = runsLine(row);
    const ended = row.state === "missed" || row.state === "failed";
    const canCancel = row.state !== "running" && !ended;
    const name = row.title || "future task";
    return (
      <div key={row.id} className={`ftu-row${ended ? " ended" : ""}`}>
        <button
          type="button"
          className="ftu-rowbtn"
          onClick={() =>
            row.state === "asking" ? onOpenChat(chat.session_id, chat.agent) : onOpenTask(row)
          }
          aria-label={`${name}: ${row.state === "asking" ? "open its chat" : "details"}`}
        >
          <RowDate row={row} now={now} />
          <span className="ftu-m">
            <span className="ftu-t">{name}</span>
            <span className="ftu-sub">
              {runs && row.state !== "missed" ? (
                <>
                  <span className="ft-rg" aria-label="Repeats">
                    ↻
                  </span>
                  {runs}
                </>
              ) : (
                subLine(row, now)
              )}
            </span>
            <StatePill row={row} />
          </span>
        </button>
        {canCancel && (
          <button
            type="button"
            className="ftu-x"
            aria-label={`${repeat(row) ? "Cancel series" : "Cancel"} ${name}`}
            disabled={busy !== null}
            onClick={() =>
              void act(
                row,
                () => api.removeFutureTask(row.id),
                repeat(row) ? `Canceled the series “${name}”.` : `Canceled “${name}”.`,
              )
            }
          >
            ✕
          </button>
        )}
        {ended && (
          <div className="ftu-acts">
            <button
              type="button"
              className="ftu-act amb"
              disabled={busy !== null}
              onClick={() =>
                void act(row, () => api.runFutureTaskNow(row.id), `“${name}” is in line to run.`)
              }
            >
              Run now
            </button>
            {!repeat(row) && (
              <button type="button" className="ftu-act" onClick={() => onOpenTask(row)}>
                Reschedule
              </button>
            )}
            <button
              type="button"
              className="ftu-act rose"
              disabled={busy !== null}
              onClick={() =>
                void act(row, () => api.removeFutureTask(row.id), `Dropped “${name}”.`)
              }
            >
              Drop
            </button>
          </div>
        )}
      </div>
    );
  }

  const budget = only || board.open >= BUDGET_SHOWS_AT;
  const left = Math.max(0, board.max - board.open);
  return (
    <div className="ftu" aria-label="Upcoming future tasks">
      {budget && (
        <div className={`ftu-budget${left <= 10 ? " tight" : ""}`}>
          <span className="ftu-bn">
            <b>{board.open}</b> of {board.max} set
          </span>
          <span
            className="ftu-bar"
            role="meter"
            aria-label="Future tasks set"
            aria-valuemin={0}
            aria-valuemax={board.max}
            aria-valuenow={board.open}
          >
            <span style={{ width: `${Math.min(100, (board.open / board.max) * 100)}%` }} />
          </span>
          <span className="ftu-left">{left} left</span>
        </div>
      )}
      {(count > 0 || only) && (
        <div className="task-grouphdr ftu-hdr">
          <h3 className="task-gname">Upcoming</h3>
          <span className="task-gcount">{count}</span>
          {firstDue && <span className="ftu-next">next {until(firstDue, now)}</span>}
        </div>
      )}
      {only && shown === 0 && board.hidden === 0 && (
        <p className="muted ftu-empty">
          Nothing booked. Ask jerv in a chat to pick something up later, and it shows here.
        </p>
      )}
      {chats.map((chat) => (
        <div key={chat.session_id} className={`ftu-card${chat.listed ? "" : " hid"}`}>
          <button
            type="button"
            className="ftu-head"
            onClick={() => onOpenChat(chat.session_id, chat.agent)}
            aria-label={`Open the chat ${chat.title || "Untitled chat"}`}
          >
            <span className="ft-ic" aria-hidden="true">
              <CalendarIcon size={15} />
            </span>
            <span className="ftu-cname">{chat.title || "Untitled chat"}</span>
            <ChatChip chat={chat} />
            <ChevronRightIcon size={15} />
          </button>
          {chat.rows.map((row) => renderRow(chat, row))}
        </div>
      ))}
      {board.hidden > 0 && !showHidden && (
        <p className="ftu-hidden">
          +{board.hidden} in a chat you hid from Tasks ·{" "}
          <button type="button" className="ftu-link" onClick={() => setShowHidden(true)}>
            Show
          </button>
        </p>
      )}
      {board.ran.length > 0 && (
        <div className="ftu-ran">
          <button
            type="button"
            className="task-gtoggle ftu-ranhdr"
            aria-expanded={ranOpen}
            onClick={() => setRanOpen((o) => !o)}
          >
            <span className={`task-gchev${ranOpen ? " open" : ""}`}>
              <ChevronRightIcon size={14} />
            </span>
            <h3 className="task-gname">Ran this week</h3>
            <span className="task-gcount">{board.ran.length}</span>
          </button>
          {ranOpen &&
            board.ran.map((row) => (
              <button
                type="button"
                key={row.id}
                className="ftu-card ftu-ranrow"
                onClick={() => onOpenChat(row.session_id, row.agent)}
                aria-label={`${row.title}: open its chat`}
              >
                <RowDate row={row} now={now} />
                <span className="ftu-m">
                  <span className="ftu-t">{row.title}</span>
                  <span className="ftu-sub">
                    {runsLine(row) ? (
                      <>
                        <span className="ft-rg" aria-hidden="true">
                          ↻
                        </span>
                        {runsLine(row)}
                      </>
                    ) : (
                      row.chat_title
                    )}
                  </span>
                  <StatePill row={row} />
                </span>
              </button>
            ))}
        </div>
      )}
    </div>
  );
}

/** How many rows the Upcoming chip counts: everything to come, hidden chats' rows included. */
export function upcomingCount(board: FutureTaskBoard | null): number {
  if (board === null) return 0;
  return board.upcoming.reduce((n, c) => n + c.rows.length, 0);
}
