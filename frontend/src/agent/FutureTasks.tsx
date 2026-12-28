// Future tasks in the chat (docs/plans/FUTURE_TASKS_PLAN.md §6, §8; mocks
// docs/mocks/future-tasks/ E, F, G, H): the `future_task` card jerv's tool leaves where it booked,
// asked or was refused, the Future tasks row of the chat's Settings tab (who may book them), and
// the list itself, which moved to the chat's Tasks tab (WIDGETS_PLAN.md §7, W4) beside its
// watches. The server holds every limit; these only show its answers and send the owner's.

import { type ReactNode, useCallback, useContext, useEffect, useState } from "react";
import { ApiError, type ChatReminder, type FutureTaskState, api } from "../api/client";
import { PickOne } from "../components/PickOne";
import { FutureTaskSheet } from "../tasks/FutureTaskSheet";
import { CoderAskContext } from "./CoderAskCard";
import { SettingRow, SettingSheet } from "./SettingRow";
import { OpenChatContext } from "./openChat";
import type { AgentSession, FutureTasksPolicy, SessionPolicy } from "./types";
import type { ViewProps } from "./views/registry";

/** The plan's per-chat cap, as the server counts it (futuretasktools.MAX_OPEN_PER_CHAT). */
const CHAT_MAX = 3;

/** Whether a chat's agent saves widgets and books future work: Research, and Brain since it
 * gained the widget and future-task tools (2026-12-28). */
export function booksWork(agent: string | undefined): boolean {
  return agent === "jerv" || agent === "curator";
}

export function CalendarIcon({ size = 15 }: { size?: number }): ReactNode {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <rect x="3" y="5" width="18" height="16" rx="3" />
      <path d="M3 10h18M8 3v4M16 3v4" />
      <path d="M12 13v3l2 1" />
    </svg>
  );
}

const DAY_MS = 86_400_000;

// A card's answer changes a booking its chat's Tasks tab and Settings row list, and all stay
// mounted side by side, so the card tells them to read the list again.
const changes = new EventTarget();

export function bookingChanged(sessionId: string): void {
  changes.dispatchEvent(new CustomEvent<string>("change", { detail: sessionId }));
}

function onBookingChanged(sessionId: string, handler: () => void): () => void {
  const listener = (e: Event) => {
    if ((e as CustomEvent<string>).detail === sessionId) handler();
  };
  changes.addEventListener("change", listener);
  return () => changes.removeEventListener("change", listener);
}

function timeOf(at: Date): string {
  return at.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

function dayOf(at: Date): string {
  return at.toLocaleDateString([], { month: "short", day: "numeric" });
}

/** The day block every future-task row leads with: weekday over the date, amber within a day. */
export function DateBlock({ iso, now = Date.now() }: { iso: string; now?: number }): ReactNode {
  const at = new Date(iso);
  const soon = at.getTime() - now < DAY_MS;
  return (
    <span className={`ft-date${soon ? " soon" : ""}`} aria-hidden="true">
      <span className="ft-d1">{at.toLocaleDateString([], { weekday: "short" })}</span>
      <span className="ft-d2">{dayOf(at)}</span>
    </span>
  );
}

/** "Every week", "Every 2 days", "Every hour": a repeat's gap as the owner would say it. */
export function cadence(minutes: number): string {
  const units: [number, string][] = [
    [7 * 24 * 60, "week"],
    [24 * 60, "day"],
    [60, "hour"],
  ];
  for (const [size, name] of units) {
    if (minutes % size === 0) {
      const n = minutes / size;
      return n === 1 ? `Every ${name}` : `Every ${n} ${name}s`;
    }
  }
  return `Every ${minutes} min`;
}

interface CardData {
  state: "scheduled" | "asking" | "refused";
  sessionId: string;
  taskId: string | null;
  title: string;
  fireAt: string;
  everyMinutes: number | null;
  times: number | null;
  lastAt: string | null;
  note: string;
  reason: string;
  limit: string;
  chatOpen: number;
}

function parse(data: Record<string, unknown>): CardData | null {
  const str = (v: unknown): string => (typeof v === "string" ? v : "");
  const num = (v: unknown): number | null => (typeof v === "number" ? v : null);
  const state = data.state;
  if (state !== "scheduled" && state !== "asking" && state !== "refused") return null;
  if (!str(data.title) || !str(data.fire_at) || !str(data.session_id)) return null;
  return {
    state,
    sessionId: str(data.session_id),
    taskId: str(data.task_id) || null,
    title: str(data.title),
    fireAt: str(data.fire_at),
    everyMinutes: num(data.every_minutes),
    times: num(data.times),
    lastAt: str(data.last_at) || null,
    note: str(data.note),
    reason: str(data.reason),
    limit: str(data.limit),
    chatOpen: num(data.chat_open) ?? 0,
  };
}

/** The line under the title: its time and where it runs, or a repeat's cadence and end. */
function WhenLine({
  fireAt,
  everyMinutes,
  times,
  lastAt,
  verb,
}: {
  fireAt: string;
  everyMinutes: number | null;
  times: number | null;
  lastAt: string | null;
  verb: string;
}): ReactNode {
  const at = new Date(fireAt);
  if (everyMinutes && times) {
    const last = lastAt ? `, last ${dayOf(new Date(lastAt))}` : "";
    return (
      <span className="ft-sub">
        <span className="ft-rg" aria-label="Repeats">
          ↻
        </span>
        {cadence(everyMinutes)} · {timeOf(at)} · {times} runs{last}
      </span>
    );
  }
  return (
    <span className="ft-sub">
      {timeOf(at)} · {verb} this chat · one turn
    </span>
  );
}

function ftError(err: unknown): string {
  return err instanceof ApiError ? err.message : "Couldn’t reach the box. Try again.";
}

/** A refusal's chip and words, by the limit that held (the server names it, the card words it). */
function refusal(limit: string): { chip: string; words: string } {
  switch (limit) {
    case "chat":
      return {
        chip: `${CHAT_MAX} of ${CHAT_MAX} in this chat`,
        words:
          "A chat holds three future tasks, and a repeat counts as one. Cancel one to make room, or get a plain reminder.",
      };
    case "box":
      return {
        chip: "50 of 50 set",
        words:
          "Your chats hold 50 future tasks in all. Cancel one on Tasks to make room, or get a plain reminder.",
      };
    case "ask":
      return {
        chip: "One waits for you",
        words: "This chat already has one waiting for your OK. Answer that one first.",
      };
    case "soon":
      return {
        chip: "Under 15 min",
        words: "A future task starts at least 15 minutes ahead. Sooner is a reminder’s job.",
      };
    case "ask_lead":
      return {
        chip: "Under an hour",
        words:
          "This one would need your OK, and an ask needs at least an hour for you to answer it.",
      };
    case "far":
      return {
        chip: "Past a year",
        words: "Every run of a future task has to fall within a year from now.",
      };
    default:
      return { chip: "Not booked", words: "Jerv couldn’t book this one." };
  }
}

function askWhy(reason: string): string {
  const tail = "If you don’t answer by then, it’s dropped.";
  if (reason === "ask_first") return `This chat asks first, so it waits for you. ${tail}`;
  if (reason === "outside")
    return `Jerv asked after reading outside text (a page, mail or file), so it waits for you. ${tail}`;
  return `Jerv asked this from a turn you didn’t start, so it waits for you. ${tail}`;
}

/** A local `datetime-local` value for an ISO time, so the picker opens on the asked time. */
function localInput(iso: string): string {
  const at = new Date(iso);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${at.getFullYear()}-${pad(at.getMonth() + 1)}-${pad(at.getDate())}T${pad(at.getHours())}:${pad(at.getMinutes())}`;
}

/** The booking as it stands now, read once the card mounts and after each answer. */
function useBooking(card: CardData | null): {
  now: FutureTaskState | null;
  set: (s: FutureTaskState) => void;
} {
  const [now, set] = useState<FutureTaskState | null>(null);
  const sid = card?.sessionId;
  const tid = card?.taskId;
  useEffect(() => {
    if (!sid || !tid) return;
    let live = true;
    api.futureTask(sid, tid).then(
      (s) => {
        if (live) set(s);
      },
      // Offline, or a page that can't ask: the card shows what the tool said.
      () => {},
    );
    return () => {
      live = false;
    };
  }, [sid, tid]);
  return { now, set };
}

function Head({
  title,
  chip,
  flag,
  muted = false,
}: {
  title: string;
  chip: string;
  flag: string;
  muted?: boolean;
}): ReactNode {
  return (
    <div className="plan-head">
      <span className={`ft-ic${muted ? " muted" : ""}`}>
        <CalendarIcon />
      </span>
      <span className="plan-title ft-title">{title}</span>
      <output className={`ft-chip ${flag}`}>{chip}</output>
    </div>
  );
}

function Fold({ text, action }: { text: ReactNode; action?: ReactNode }): ReactNode {
  return (
    <div className="pc-receipt ft-receipt">
      <span className="pc-receipt-ic" aria-hidden="true">
        <CalendarIcon size={13} />
      </span>
      <span className="pc-receipt-txt">{text}</span>
      {action}
    </div>
  );
}

/** jerv's `future_task` card: a receipt (mock E, a repeat's in H), an ask (F), or a refusal (H). */
export function FutureTaskCard({ data }: ViewProps): ReactNode {
  const card = parse(data);
  // Absent (a share page, a note thread), the card only reads.
  const chat = useContext(OpenChatContext);
  const openList = chat?.tasks ?? chat?.settings;
  const ask = useContext(CoderAskContext);
  const { now, set } = useBooking(card);
  const [busy, setBusy] = useState(false);
  // *Edit* opens the Tasks page's detail sheet over the chat (F4); absent where it only reads.
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState("");
  const [picking, setPicking] = useState(false);
  const [picked, setPicked] = useState("");

  const run = useCallback(
    async (work: () => Promise<FutureTaskState | null>) => {
      if (busy) return;
      setBusy(true);
      setError("");
      try {
        const next = await work();
        if (next) set(next);
        setPicking(false);
      } catch (err) {
        if (err instanceof ApiError && err.status === 410 && card?.taskId) {
          // Its time passed: the card reads Expired from the box's own answer.
          const gone = await api.futureTask(card.sessionId, card.taskId).catch(() => null);
          if (gone) set(gone);
        }
        setError(ftError(err));
      } finally {
        setBusy(false);
        // Even a refusal may mean the box moved on (it expired, it was taken back).
        if (card) bookingChanged(card.sessionId);
      }
    },
    [busy, card, set],
  );

  if (!card) return null;
  const { sessionId, taskId } = card;
  const title = now?.title ?? card.title;

  if (card.state === "refused") {
    const { chip, words } = refusal(card.limit);
    const when = new Date(card.fireAt);
    const remind =
      ask?.live && ["chat", "box", "ask", "soon", "ask_lead"].includes(card.limit)
        ? `Just remind me ${when.toLocaleDateString([], { weekday: "short" })}`
        : null;
    return (
      <div className="plan-card ft-card ft-refused">
        <Head title="Not scheduled" chip={chip} flag="amb" muted />
        <p className="ft-words">{words}</p>
        {(openList || remind) && (
          <div className="ft-acts">
            {openList && (card.limit === "chat" || card.limit === "ask") && (
              <button type="button" className="plan-mini" onClick={openList}>
                {card.limit === "chat" ? `See this chat’s ${CHAT_MAX}` : "See this chat’s tasks"}
              </button>
            )}
            {remind && (
              <button
                type="button"
                className="plan-mini ft-amb"
                onClick={() =>
                  ask?.send(
                    `Just set a plain reminder for ${when.toLocaleString([], { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })} instead: ${card.title}`,
                  )
                }
              >
                {remind}
              </button>
            )}
          </div>
        )}
      </div>
    );
  }

  const state = now?.state ?? card.state;
  const fireAt = now?.fire_at ?? card.fireAt;
  const repeat = card.everyMinutes && card.times ? card : null;

  if (state === "expired" || (state === "asking" && Date.parse(fireAt) <= Date.now())) {
    return (
      <Fold
        text={
          <>
            <b>Expired</b> · its time passed before you answered · {title}
          </>
        }
      />
    );
  }
  if (state === "declined") {
    return (
      <Fold
        text={
          <>
            <b>Not scheduled</b> · you said Don’t · {title}
          </>
        }
      />
    );
  }
  if (state === "canceled") {
    return (
      <Fold
        text={
          <>
            <b>Canceled</b> · {title}
          </>
        }
      />
    );
  }
  if (state === "ran") {
    return (
      <Fold
        text={
          <>
            <b>{repeat ? "All runs done" : "Ran"}</b> · {title}
          </>
        }
      />
    );
  }

  const cancel =
    taskId && state === "scheduled" ? (
      <button
        type="button"
        className="plan-mini ft-rose"
        disabled={busy}
        onClick={() =>
          void run(async () => {
            await api.cancelFutureTask(sessionId, taskId);
            return api.futureTask(sessionId, taskId);
          })
        }
      >
        {repeat ? "Cancel series" : "Cancel"}
      </button>
    ) : null;

  // An ask the owner answered folds to one line, with Cancel while it is still to run.
  if (state === "scheduled" && card.state === "asking") {
    const at = new Date(fireAt);
    return (
      <>
        <Fold
          text={
            <>
              <b>Scheduled</b> · {at.toLocaleDateString([], { weekday: "short" })} {dayOf(at)},{" "}
              {timeOf(at)} · {title}
            </>
          }
          action={cancel}
        />
        {error && (
          <p className="pc-error" role="alert">
            {error}
          </p>
        )}
      </>
    );
  }

  if (state === "asking") {
    const at = new Date(fireAt);
    return (
      <div className="plan-card ft-card ft-ask">
        <Head title="Schedule this for later?" chip="Needs your OK" flag="amb" />
        <div className="ft-when">
          <DateBlock iso={fireAt} />
          <span className="ft-m">
            <span className="ft-t">{title}</span>
            <WhenLine
              fireAt={fireAt}
              everyMinutes={card.everyMinutes}
              times={card.times}
              lastAt={card.lastAt}
              verb="in"
            />
          </span>
        </div>
        {(now?.note || card.note) && (
          <blockquote className="ft-note" aria-label="Jerv’s note">
            {now?.note || card.note}
          </blockquote>
        )}
        <p className="ft-fine">{askWhy(card.reason)}</p>
        {taskId && (
          <div className="ft-ask-acts">
            {picking ? (
              <>
                <label className="ft-pick">
                  <span>New time</span>
                  <input
                    type="datetime-local"
                    value={picked}
                    onChange={(e) => setPicked(e.target.value)}
                  />
                </label>
                <button
                  type="button"
                  className="ft-act ft-yes"
                  disabled={busy || !picked}
                  onClick={() =>
                    void run(() =>
                      api.approveFutureTask(sessionId, taskId, new Date(picked).toISOString()),
                    )
                  }
                >
                  Schedule it
                  {picked && (
                    <small>
                      {new Date(picked).toLocaleDateString([], { weekday: "short" })}{" "}
                      {timeOf(new Date(picked))}
                    </small>
                  )}
                </button>
                <button
                  type="button"
                  className="ft-act"
                  disabled={busy}
                  onClick={() => setPicking(false)}
                >
                  Back
                </button>
              </>
            ) : (
              <>
                <button
                  type="button"
                  className="ft-act ft-yes"
                  disabled={busy}
                  onClick={() => void run(() => api.approveFutureTask(sessionId, taskId))}
                >
                  Schedule it
                  <small>
                    {at.toLocaleDateString([], { weekday: "short" })} {timeOf(at)}
                  </small>
                </button>
                <button
                  type="button"
                  className="ft-act"
                  disabled={busy}
                  onClick={() => {
                    setPicked(localInput(fireAt));
                    setPicking(true);
                  }}
                >
                  Pick another time
                </button>
                <button
                  type="button"
                  className="ft-act ft-no"
                  disabled={busy}
                  onClick={() => void run(() => api.declineFutureTask(sessionId, taskId))}
                >
                  Don’t
                </button>
              </>
            )}
          </div>
        )}
        {error && (
          <p className="pc-error" role="alert">
            {error}
          </p>
        )}
      </div>
    );
  }

  const listed = now?.listed ?? true;
  const fine = repeat
    ? `Each run is one turn in this chat. The series counts as one: ${card.chatOpen || 1} of ${CHAT_MAX} here.`
    : listed
      ? "Shows on Tasks under Upcoming."
      : "Hidden from Tasks by this chat’s Settings. It still runs.";
  return (
    <div className="plan-card ft-card">
      <Head title={repeat ? "Repeating task set" : "Future task set"} chip="Scheduled" flag="ok" />
      <div className="ft-when">
        <DateBlock iso={fireAt} />
        <span className="ft-m">
          <span className="ft-t">{title}</span>
          <WhenLine
            fireAt={fireAt}
            everyMinutes={card.everyMinutes}
            times={card.times}
            lastAt={card.lastAt}
            verb="runs in"
          />
        </span>
      </div>
      <p className="ft-fine">{fine}</p>
      <div className="ft-acts">
        {chat && taskId && (
          <button type="button" className="plan-mini" onClick={() => setEditing(true)}>
            Edit
          </button>
        )}
        {cancel}
      </div>
      {editing && taskId && (
        <FutureTaskSheet
          taskId={taskId}
          onClose={() => setEditing(false)}
          onChanged={() => {
            void api.futureTask(sessionId, taskId).then(set, () => {});
            bookingChanged(sessionId);
          }}
        />
      )}
      {error && (
        <p className="pc-error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}

// --- the chat's Tasks tab and Settings row ---------------------------------------------------

const POLICY_HINT: Record<FutureTasksPolicy, string> = {
  yes: "Yes: when you ask in this chat. A turn you didn’t start always asks first.",
  ask: "Ask first: jerv asks you on a card before it books anything here.",
  never: "Never: jerv can’t book work in this chat. What is booked still runs.",
};

const POLICY_VALUE: Record<FutureTasksPolicy, string> = {
  yes: "When you ask",
  ask: "Asks first",
  never: "Never",
};

/** The row's value: how many are set, any still waiting on the owner, then the pick. */
function rowValue(list: ChatReminder[], policy: FutureTasksPolicy): string {
  const waiting = list.filter((r) => r.awaiting_approval).length;
  return [
    list.length ? `${list.length} set` : "",
    waiting ? `${waiting} ${waiting === 1 ? "needs" : "need"} your OK` : "",
    POLICY_VALUE[policy],
  ]
    .filter(Boolean)
    .join(" · ");
}

/** This chat's open future tasks, read on mount and again whenever a card or a cancel in the
 * same chat changes one. Null until the first read. Jerv chats only: no other agent books. */
export function useChatFutureTasks(
  chatId: string,
  jerv: boolean,
): { rows: ChatReminder[] | null; reload: () => Promise<void> } {
  const [rows, setRows] = useState<ChatReminder[] | null>(null);
  const reload = useCallback(async () => {
    if (!jerv) return;
    try {
      setRows(await api.listFutureTasks(chatId));
    } catch {
      setRows((r) => r ?? []);
    }
  }, [chatId, jerv]);
  useEffect(() => {
    void reload();
  }, [reload]);
  useEffect(() => onBookingChanged(chatId, () => void reload()), [chatId, reload]);
  return { rows, reload };
}

/** How long a first tap on Cancel stays armed before it disarms (the mock's tap-again). */
export const ARM_MS = 2500;

/** The Tasks tab's Upcoming rows: each future task with its day block and a Cancel that asks
 * for a second tap, since a canceled repeat can't be put back from here. */
export function UpcomingRows({
  chatId,
  rows,
}: {
  chatId: string;
  rows: ChatReminder[];
}): ReactNode {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [armed, setArmed] = useState<string | null>(null);
  useEffect(() => {
    if (armed === null) return;
    const t = window.setTimeout(() => setArmed(null), ARM_MS);
    return () => window.clearTimeout(t);
  }, [armed]);
  const now = Date.now();

  async function cancel(id: string): Promise<void> {
    if (busy) return;
    if (armed !== id) {
      setArmed(id);
      return;
    }
    setArmed(null);
    setBusy(true);
    setError("");
    try {
      await api.cancelFutureTask(chatId, id);
    } catch (err) {
      setError(ftError(err));
    }
    // The Settings row's count and any card of it read again too.
    bookingChanged(chatId);
    setBusy(false);
  }

  return (
    <>
      {rows.map((r) => {
        const at = new Date(r.fire_at);
        const runs =
          r.every_minutes && r.repeat_count
            ? `${cadence(r.every_minutes)} · ${r.repeat_count - (r.repeat_index ?? 0)} of ${r.repeat_count} left`
            : null;
        const name = r.title || r.message;
        return (
          <div key={r.id} className="ft-row">
            <DateBlock iso={r.fire_at} now={now} />
            <span className="ft-m">
              <span className="ft-t">{name}</span>
              <span className="ft-sub">
                {runs && (
                  <span className="ft-rg" aria-label="Repeats">
                    ↻
                  </span>
                )}
                {runs ? `${runs} · ${timeOf(at)}` : `${timeOf(at)} · one Dave turn in this chat`}
                {r.awaiting_approval ? " · needs your OK" : ""}
              </span>
            </span>
            <button
              type="button"
              className={`plan-mini ct-cancel${armed === r.id ? " armed" : ""}`}
              aria-label={armed === r.id ? `Tap again to cancel ${name}` : `Cancel ${name}`}
              disabled={busy}
              onClick={() => void cancel(r.id)}
            >
              {armed === r.id ? "Tap again" : "Cancel"}
            </button>
          </div>
        );
      })}
      {error && (
        <p className="pc-error" role="alert">
          {error}
        </p>
      )}
    </>
  );
}

/** The Settings tab's *Future tasks* row (mock G): its sheet holds who may book them here and
 * whether they show on Tasks; the list itself is on the chat's Tasks tab. Jerv chats only. */
export function FutureTasksSection({
  chat,
  setPolicy,
}: {
  chat: AgentSession;
  setPolicy: ((id: string, policy: SessionPolicy) => void) | null;
}): ReactNode {
  const [open, setOpen] = useState(false);
  const chatId = chat.id;
  const jerv = booksWork(chat.agent);
  const { rows } = useChatFutureTasks(chatId, jerv);
  if (!jerv) return null;

  const policy = chat.future_tasks_policy ?? "yes";
  const listed = chat.future_tasks_listed ?? true;
  const list = rows ?? [];

  return (
    <>
      <SettingRow
        title="Future tasks"
        value={rowValue(list, policy)}
        changed={policy !== "yes"}
        onOpen={() => setOpen(true)}
      />
      {open && (
        <SettingSheet
          title="Future tasks"
          hint={`${list.length} of ${CHAT_MAX} this chat can hold. Each run is one turn, in this chat. A repeat counts as one. They’re listed, with Cancel, on this chat’s Tasks tab.`}
          onClose={() => setOpen(false)}
        >
          <p className="cp-sheet-label">Jerv can schedule work here</p>
          <PickOne<FutureTasksPolicy>
            label="Jerv can schedule work here"
            options={(
              [
                ["ask", "Ask first"],
                ["yes", "Yes"],
                ["never", "Never"],
              ] as const
            ).map(([key, label]) => ({ key, label, disabled: !setPolicy }))}
            value={policy}
            onPick={(key) => setPolicy?.(chatId, { future_tasks_policy: key })}
          />
          <p className="cp-sheet-hint">{POLICY_HINT[policy]}</p>
          <div className="settings-switch-row cp-switch">
            <span className="settings-meta">
              <b>Show on the Tasks page</b>
              <br />
              {listed
                ? "On: its future tasks show under Upcoming on Tasks."
                : "Off: they still run and still count. Tasks says one is hidden, with Show."}
            </span>
            <button
              type="button"
              role="switch"
              aria-label="Show on the Tasks page"
              aria-checked={listed}
              disabled={!setPolicy}
              className={`settings-switch${listed ? " on" : ""}`}
              onClick={() => setPolicy?.(chatId, { future_tasks_listed: !listed })}
            >
              <span className="knob" />
            </button>
          </div>
        </SettingSheet>
      )}
    </>
  );
}
