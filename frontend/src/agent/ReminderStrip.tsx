// The strip pinned under a chat's title while it has reminders waiting (owner's pick C of
// `docs/mocks/reminder-strip/`). Reminders belong to the chat, not to the message that set
// them, so they stay in view while the transcript scrolls: the soonest one with a live
// countdown, and a tap opens every one this chat holds with +5 min and cancel.

import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { type ChatReminder, api } from "../api/client";
import { BellIcon, ChevronRightIcon, XIcon } from "../components/icons";

interface Props {
  sessionId: string;
  /** Changes whenever a turn may have set, run or canceled a reminder, so the list re-reads. */
  refreshKey: string;
  /** After a snooze or cancel, so the Chats list's timer chip follows the strip. */
  onChanged?: () => void;
}

/** A due reminder whose turn has not started yet: read again this soon, since the turn starts
 *  as soon as the chat is free and the strip should let go of it then. */
const DUE_POLL_MS = 15_000;
/** After the soonest one's time, read again this long after so the server has stamped it. */
const AFTER_DUE_MS = 3_000;

export function clock(iso: string, now: number): string {
  const at = new Date(iso);
  const time = at.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  if (new Date(now).toDateString() === at.toDateString()) return time;
  const day = at.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" });
  return `${day}, ${time}`;
}

/** How long until `iso`: a ticking m:ss inside ten minutes (a kitchen timer), then minutes,
 *  hours and days; "now" once it has passed. */
export function countdown(iso: string, now: number): string {
  const s = Math.ceil((Date.parse(iso) - now) / 1000);
  if (s <= 0) return "now";
  if (s < 600) return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  const min = Math.round(s / 60);
  if (min < 60) return `${min} min`;
  if (min < 24 * 60) {
    const h = Math.floor(min / 60);
    const m = min % 60;
    return m ? `${h} h ${m} min` : `${h} h`;
  }
  const days = Math.round(min / (24 * 60));
  return days === 1 ? "1 day" : `${days} days`;
}

/** How far along a reminder is, 0 to 1, from when it was set to when it goes off. */
export function progress(r: ChatReminder, now: number): number {
  const end = Date.parse(r.fire_at);
  const start = r.created_at ? Date.parse(r.created_at) : end;
  if (end <= start) return now >= end ? 1 : 0;
  return Math.min(1, Math.max(0, (now - start) / (end - start)));
}

export function ReminderStrip({ sessionId, refreshKey, onChanged }: Props): ReactNode {
  const [items, setItems] = useState<ChatReminder[]>([]);
  const [open, setOpen] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<ReadonlySet<string>>(() => new Set());
  // The host keys the strip on its chat, so a reply landing after it unmounts is dropped.
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);

  const load = useCallback(async () => {
    try {
      const got = await api.listReminders(sessionId);
      if (live.current) {
        setNow(Date.now());
        setItems(got);
      }
    } catch {
      // A failed read keeps what the strip showed; the next turn or tick reads again.
    }
  }, [sessionId]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: refreshKey is the re-read trigger
  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  useEffect(() => {
    const onVisible = () => {
      if (document.visibilityState === "visible") void load();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => document.removeEventListener("visibilitychange", onVisible);
  }, [load]);

  const has = items.length > 0;
  useEffect(() => {
    if (!has) return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [has]);

  const soonest = items[0];
  const soonestAt = soonest ? Date.parse(soonest.fire_at) : null;
  // Flips when the soonest comes due while the strip is open, so the poll below starts then too.
  const soonestDue = soonestAt !== null && now >= soonestAt;
  useEffect(() => {
    if (soonestAt === null) return;
    // Once due: a first read soon after (the server stamps it within a tick), then a steady poll.
    const first = window.setTimeout(
      () => void load(),
      soonestDue ? AFTER_DUE_MS : Math.min(soonestAt - Date.now() + AFTER_DUE_MS, 2 ** 31 - 1),
    );
    const poll = soonestDue ? window.setInterval(() => void load(), DUE_POLL_MS) : undefined;
    return () => {
      window.clearTimeout(first);
      window.clearInterval(poll);
    };
  }, [soonestAt, soonestDue, load]);

  if (!soonest) return null;

  const act = async (r: ChatReminder, kind: "snooze" | "cancel") => {
    setBusy((b) => new Set(b).add(r.id));
    setError(null);
    try {
      if (kind === "snooze") await api.snoozeReminder(sessionId, r.id, 5);
      else await api.cancelReminder(sessionId, r.id);
    } catch {
      setError(
        kind === "snooze" ? "Couldn't move that reminder." : "Couldn't cancel that reminder.",
      );
    } finally {
      setBusy((b) => {
        const next = new Set(b);
        next.delete(r.id);
        return next;
      });
      await load();
      onChanged?.();
    }
  };

  const due = (r: ChatReminder) => Date.parse(r.fire_at) <= now;
  const more = items.length - 1;

  return (
    <section className={`rem-strip${open ? " open" : ""}`} aria-label="Reminders in this chat">
      <button
        type="button"
        className="rem-head"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        <span className={`rem-bell${due(soonest) ? " ringing" : ""}`}>
          <BellIcon size={16} />
        </span>
        <span className="rem-main">
          <span className="rem-line">
            <span className="rem-msg">{soonest.message}</span>
            <span className="rem-at"> · {clock(soonest.fire_at, now)}</span>
          </span>
          <span className="rem-bar" aria-hidden="true">
            <i style={{ width: `${progress(soonest, now) * 100}%` }} />
          </span>
        </span>
        {more > 0 && !open ? <span className="rem-more">+{more}</span> : null}
        <span className="rem-count">
          {due(soonest) ? "Going off" : countdown(soonest.fire_at, now)}
        </span>
        <span className="rem-chev" aria-hidden="true">
          <ChevronRightIcon size={14} />
        </span>
      </button>
      {open ? (
        <ul className="rem-list">
          {items.map((r) => (
            <li key={r.id} className="rem-row">
              <span className={`rem-bell${due(r) ? " ringing" : ""}`}>
                <BellIcon size={15} />
              </span>
              <span className="rem-main">
                <span className="rem-msg">{r.message}</span>
                <span className="rem-sub">
                  {clock(r.fire_at, now)} ·{" "}
                  {due(r) ? "going off" : `in ${countdown(r.fire_at, now)}`}
                </span>
              </span>
              <button
                type="button"
                className="rem-snooze"
                disabled={busy.has(r.id)}
                onClick={() => void act(r, "snooze")}
                aria-label={`Snooze ${r.message} five minutes`}
              >
                +5 min
              </button>
              <button
                type="button"
                className="rem-cancel"
                disabled={busy.has(r.id)}
                onClick={() => void act(r, "cancel")}
                aria-label={`Cancel ${r.message}`}
              >
                <XIcon size={16} />
              </button>
            </li>
          ))}
          <li className="rem-foot">{error ?? `${items.length} set in this chat`}</li>
        </ul>
      ) : null}
    </section>
  );
}
