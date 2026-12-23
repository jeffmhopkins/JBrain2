// The strip pinned under a chat's title while it has reminders waiting (owner's pick C of
// `docs/mocks/reminder-strip/`). Reminders belong to the chat, not to the message that set
// them, so they stay in view while the transcript scrolls: the soonest one with a live
// countdown and every one listed with a pencil to change it and cancel. A tap or a swipe right
// on the head folds it into a clock (the bell until the owner's pick of
// `docs/mocks/timer-icon/`, 2026-12-21).

import {
  type ReactNode,
  type TouchEvent,
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { type ChatReminder, type PhoneAlarm, api } from "../api/client";
import { ChevronRightIcon, ClockIcon, PencilIcon, RepeatIcon, XIcon } from "../components/icons";
import { ReminderEditSheet } from "./ReminderEditSheet";

interface Props {
  sessionId: string;
  /** Changes whenever a turn may have set, run or canceled a reminder, so the list re-reads. */
  refreshKey: string;
  /** After a move or cancel, so the Chats list's timer chip follows the strip. */
  onChanged?: () => void;
}

/** A due reminder whose turn has not started yet: read again this soon, since the turn starts
 *  as soon as the chat is free and the strip should let go of it then. */
const DUE_POLL_MS = 15_000;
/** After the soonest one's time, read again this long after so the server has stamped it. */
const AFTER_DUE_MS = 3_000;
/** A rightward drag past this share of the strip's width tucks it away; less springs back. */
const TUCK_SHARE = 1 / 3;
/** A drag counts as a swipe, not a tap, once it moves this far. */
const DRAG_SLOP_PX = 8;

// A new key: tucked is now the default (owner 2026-12-21: "default to collapsed unless
// expanded by me"), so only a strip the owner opened is stored.
const openKey = (sessionId: string) => `jb.reminders.open.${sessionId}`;

/** Whether this chat's strip sits tucked into its bell (owner's pick, 2026-12-20, mock
 *  `docs/mocks/timer-indicator/strip-collapse.html`): yes unless the owner expanded it.
 *  Kept per chat, on this device. */
export function readTucked(sessionId: string): boolean {
  try {
    return localStorage.getItem(openKey(sessionId)) !== "1";
  } catch {
    return true;
  }
}

function writeTucked(sessionId: string, tucked: boolean): void {
  try {
    if (tucked) localStorage.removeItem(openKey(sessionId));
    else localStorage.setItem(openKey(sessionId), "1");
  } catch {
    // Private mode or a full store: the choice still holds until the chat is left.
  }
}

/** Arcs of the tucked ring closer than this would merge, so bunched reminders are pushed
 *  apart to it; the ring's order stays true, its spacing only roughly. */
const RING_MIN_DEG = 30;
/** The notch each reminder cuts in the ring, in degrees: about 4 px on the 46 px bell. */
const RING_GAP_DEG = 12;

/** The tucked ring's layout, in degrees clockwise from 12 o'clock: a notch where each reminder
 *  still to come goes off (the last closing the circle at 12), and how far time has got. The
 *  ring runs from when they were set, so the amber creeps round and meets the next notch as it
 *  goes off (owner 2026-12-22, mock `docs/mocks/timer-bars/ring-progress.html`: "the bright
 *  color versus a gray color should indicate what the current progress is to that first
 *  time"). Null once none is still to come. */
export function ringStops(
  items: readonly ChatReminder[],
  now: number,
): { stops: number[]; now: number } | null {
  // One already going off is the bell's to show (it rings), not an arc's.
  const ahead = items.filter((r) => Date.parse(r.fire_at) > now);
  if (ahead.length === 0) return null;
  const end = Math.max(...ahead.map((r) => Date.parse(r.fire_at)));
  const start = Math.min(now, ...ahead.map((r) => (r.created_at ? Date.parse(r.created_at) : now)));
  const at = (ms: number) => ((ms - start) / (end - start)) * 360;
  const real = ahead.map((r) => at(Date.parse(r.fire_at)));
  const deg = [...real];
  const min = Math.min(RING_MIN_DEG, 360 / (ahead.length + 1));
  // Forward, so the next one's arc and every bunched one stay visible; then back from 12
  // o'clock, so the last one still lands there.
  let prev = 0;
  for (let n = 0; n < deg.length; n++) {
    prev = Math.max(deg[n] ?? 0, prev + min);
    deg[n] = prev;
  }
  let after = 360 + min;
  for (let n = deg.length - 1; n >= 0; n--) {
    after = n === deg.length - 1 ? 360 : Math.min(deg[n] ?? 0, after - min);
    deg[n] = after;
  }
  // Time is scaled into the first arc as drawn (pushed apart, inside its notches), so the amber
  // starts as the reminders are set and meets the next notch exactly as it goes off.
  const lo = RING_GAP_DEG / 2;
  const hi = (deg[0] ?? 360) - RING_GAP_DEG / 2;
  const frac = Math.min(1, Math.max(0, at(now) / (real[0] ?? 360)));
  return { stops: deg, now: lo + frac * (hi - lo) };
}

/** The tucked bell's ring: a notch per reminder still to come, amber up to where time has got
 *  and gray beyond; full amber once every one has gone off. */
function Ring({ layout }: { layout: { stops: number[]; now: number } | null }): ReactNode {
  const size = 46;
  const stroke = 3.5;
  const r = (size - stroke) / 2 - 1;
  const c = 2 * Math.PI * r;
  const mid = size / 2;
  const arc = (from: number, to: number, cls: string, key: string) => (
    <circle
      key={key}
      cx={mid}
      cy={mid}
      r={r}
      className={cls}
      strokeWidth={stroke}
      fill="none"
      strokeDasharray={`${((c * Math.max(0, to - from)) / 360).toFixed(1)} ${c.toFixed(1)}`}
      transform={`rotate(${(from - 90).toFixed(1)} ${mid} ${mid})`}
    />
  );
  if (!layout) {
    return (
      <svg
        className="rem-ring"
        width={size}
        height={size}
        viewBox={`0 0 ${size} ${size}`}
        aria-hidden="true"
      >
        {arc(0, 360, "rem-ring-fill", "all")}
      </svg>
    );
  }
  const { stops, now } = layout;
  return (
    <svg
      className="rem-ring"
      width={size}
      height={size}
      viewBox={`0 0 ${size} ${size}`}
      aria-hidden="true"
    >
      {stops.map((to, n) => {
        const lo = (n === 0 ? 0 : (stops[n - 1] ?? 0)) + RING_GAP_DEG / 2;
        const hi = to - RING_GAP_DEG / 2;
        const split = Math.min(hi, Math.max(lo, now));
        return [
          arc(lo, split, "rem-ring-fill", `f${n}`),
          arc(split, hi, "rem-ring-later", `l${n}`),
        ];
      })}
    </svg>
  );
}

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

/** "every 1 h · 3 of 8" for an occurrence of a repeating reminder; null for a one-off. */
export function repeatLine(r: ChatReminder): string | null {
  if (!r.every_minutes || !r.repeat_count || r.repeat_index == null) return null;
  const m = r.every_minutes;
  const h = Math.floor(m / 60);
  const every =
    m === 24 * 60
      ? "every day"
      : h
        ? m % 60
          ? `every ${h} h ${m % 60} min`
          : `every ${h} h`
        : `every ${m} min`;
  return `${every} · ${r.repeat_index + 1} of ${r.repeat_count}`;
}

/** The countdown cut down for a row's chip: *21m*, *1h 51m*, *3d*, and m:ss inside ten minutes. */
export function shortLeft(iso: string, now: number): string {
  return countdown(iso, now)
    .replace(/ days?$/, "d")
    .replace(/ h/, "h")
    .replace(/ min$/, "m");
}

/** The shared track the head's timeline draws: from now to when the last reminder goes off,
 *  as in the owner's mock, so one reminder set long ago can't squeeze the near ones together. */
export function timelineSpan(
  items: readonly ChatReminder[],
  now: number,
): { start: number; end: number } | null {
  if (items.length === 0) return null;
  const end = Math.max(...items.map((r) => Date.parse(r.fire_at)));
  return end > now ? { start: now, end } : null;
}

/** How many `reminder` and `alarm` calls the newest message has finished. The strip re-reads on this as
 *  well as on turns, so one jerv sets shows the moment its call lands, not when the reply ends
 *  (owner 2026-12-22: four set mid-turn only appeared once the answer was done). */
export function remindersSet(
  messages: readonly { tools?: readonly { name: string; ok?: boolean }[] }[],
): number {
  const tools = messages[messages.length - 1]?.tools ?? [];
  return tools.filter((t) => (t.name === "reminder" || t.name === "alarm") && t.ok !== undefined)
    .length;
}

/** A row of the strip: one of the chat's reminders, or a timer or one-off alarm jerv set on
 *  the owner's phone from it (the `alarm` tool), which the phone rings and the strip only shows. */
export type StripItem = ChatReminder & { phone?: true };

/** The chat's phone timers and one-off alarms still to ring, as strip rows. A repeating
 *  alarm is a standing one, which the Alarms screen keeps; here it would never leave. */
export function phoneRows(alarms: readonly PhoneAlarm[], sessionId: string): StripItem[] {
  return alarms
    .filter((a) => a.session_id === sessionId && a.next_ring && (a.kind === "timer" || !a.days))
    .map((a) => ({
      id: a.id,
      message: a.label || phoneName(a),
      fire_at: a.next_ring as string,
      created_at: null,
      notified: false,
      phone: true,
    }));
}

/** An unlabelled one by what it is: *2 min timer*, *1 min 30 s timer*, *6:30 AM alarm*. The
 *  time tells two unlabelled alarms apart, on screen and in their ✕'s name. */
export function phoneName(a: PhoneAlarm): string {
  if (a.kind !== "timer") {
    const at = a.next_ring ?? a.ring_at;
    const time = at
      ? new Date(at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })
      : "";
    return time ? `${time} alarm` : "Alarm";
  }
  const total = Math.round(a.duration_s ?? 0);
  if (total < 1) return "Timer";
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const sec = total % 60;
  const parts = [h ? `${h} h` : "", m ? `${m} min` : "", sec ? `${sec} s` : ""].filter(Boolean);
  return `${parts.join(" ")} timer`;
}

/** Both lists, soonest first. */
export function mergeRows(reminders: readonly ChatReminder[], phone: readonly StripItem[]) {
  return [...reminders, ...phone].sort((a, b) => Date.parse(a.fire_at) - Date.parse(b.fire_at));
}

export function ReminderStrip({ sessionId, refreshKey, onChanged }: Props): ReactNode {
  const [reminders, setReminders] = useState<ChatReminder[]>([]);
  const [phone, setPhone] = useState<StripItem[]>([]);
  const items: StripItem[] = mergeRows(reminders, phone);
  const [now, setNow] = useState(() => Date.now());
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<ReadonlySet<string>>(() => new Set());
  const [tucked, setTucked] = useState(() => readTucked(sessionId));
  // The strip's rightward drag in px while a finger is on it; null when none is.
  const [drag, setDrag] = useState<number | null>(null);
  // `dx` is the drag as last seen: a fast flick can end before React re-renders the state.
  const start = useRef<{ x: number; y: number; dx: number; swiping: boolean | null } | null>(null);
  const [editing, setEditing] = useState<StripItem | null>(null);
  // Tucking or untucking swaps the focused control for the other one; focus follows it.
  const bellRef = useRef<HTMLButtonElement | null>(null);
  const headRef = useRef<HTMLButtonElement | null>(null);
  const tuckedByHand = useRef(false);
  // Tucking adds the strip's row to the transcript (and untucking takes it back); the
  // transcript scrolls by the same amount so what was on screen stays put (owner 2026-12-21).
  const keepScroll = useRef<{ chat: HTMLElement; top: number } | null>(null);
  // biome-ignore lint/correctness/useExhaustiveDependencies: runs once the tuck has rendered
  useLayoutEffect(() => {
    const kept = keepScroll.current;
    keepScroll.current = null;
    if (!kept) return;
    kept.chat.scrollTop += kept.chat.getBoundingClientRect().top - kept.top;
  }, [tucked]);
  useEffect(() => {
    if (!tuckedByHand.current) return;
    tuckedByHand.current = false;
    (tucked ? bellRef : headRef).current?.focus();
  }, [tucked]);
  // A drag that moved ends in a click on the head; that click must not tuck it a second time.
  const dragged = useRef(false);
  const stripRef = useRef<HTMLElement | null>(null);
  // The host keys the strip on its chat, so a reply landing after it unmounts is dropped.
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);

  // Each read on its own: a failed one keeps what the strip showed of it, and the next turn or
  // tick reads again. The phone's list is the owner's alone, so anyone else's read fails.
  // Reads overlap (a turn, the tab coming back, a cancel's re-read): an answer from an older
  // read landing last would bring a canceled one back, so only the newest applies. A phone
  // timer leaving here has rung or gone, which starts no turn: the Chats chip hears of it.
  const onChangedRef = useRef(onChanged);
  onChangedRef.current = onChanged;
  const readSeq = useRef(0);
  const appliedSeq = useRef({ reminders: 0, phone: 0 });
  const shownPhone = useRef<ReadonlySet<string>>(new Set());
  const load = useCallback(async () => {
    const seq = ++readSeq.current;
    const fresh = (part: "reminders" | "phone") => {
      if (!live.current || seq <= appliedSeq.current[part]) return false;
      appliedSeq.current[part] = seq;
      return true;
    };
    await Promise.all([
      api
        .listReminders(sessionId)
        .then((got) => {
          if (fresh("reminders")) setReminders(got);
        })
        .catch(() => undefined),
      api
        .phoneAlarms()
        .then((got) => {
          if (!fresh("phone")) return;
          const rows = phoneRows(got, sessionId);
          const ids = new Set(rows.map((r) => r.id));
          const left = [...shownPhone.current].some((id) => !ids.has(id));
          shownPhone.current = ids;
          setPhone(rows);
          if (left) onChangedRef.current?.();
        })
        .catch(() => undefined),
    ]);
    if (live.current) setNow(Date.now());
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
  // Flips when the soonest comes due while the strip is up, so the poll below starts then too.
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

  const settle = async (id: string) => {
    setBusy((b) => {
      const next = new Set(b);
      next.delete(id);
      return next;
    });
    await load();
    onChanged?.();
  };

  const cancel = async (r: StripItem) => {
    setBusy((b) => new Set(b).add(r.id));
    setError(null);
    try {
      if (r.phone) await api.deletePhoneAlarm(r.id);
      else await api.cancelReminder(sessionId, r.id);
    } catch {
      setError(r.phone ? "Couldn't cancel that timer." : "Couldn't cancel that reminder.");
    } finally {
      await settle(r.id);
    }
  };

  // The sheet shows its own error and stays open on a failure, so this one rethrows.
  const move = async (r: ChatReminder, fireAt: string) => {
    setBusy((b) => new Set(b).add(r.id));
    setError(null);
    try {
      await api.moveReminder(sessionId, r.id, fireAt);
    } finally {
      await settle(r.id);
    }
  };

  // The sheet follows the live list: a reminder that went off or was canceled meanwhile
  // takes its sheet with it, rather than leaving it to reopen on the next one.
  const editTarget = editing ? (items.find((r) => r.id === editing.id) ?? null) : null;
  const due = (r: StripItem) => Date.parse(r.fire_at) <= now;

  const tuck = (next: boolean) => {
    const chat = (stripRef.current ?? bellRef.current)
      ?.closest(".fb-shell")
      ?.querySelector<HTMLElement>(".fb-chat");
    // A transcript at its foot is following the reply: the chat keeps it pinned there, and a
    // scroll from here would read to it as the owner scrolling up (FullBrainSurface's 64 px).
    const atFoot = chat ? chat.scrollHeight - chat.scrollTop - chat.clientHeight <= 64 : false;
    keepScroll.current = chat && !atFoot ? { chat, top: chat.getBoundingClientRect().top } : null;
    // Only a tuck from a focused control moves focus; a swipe must not steal the composer's.
    const el = document.activeElement;
    tuckedByHand.current =
      el !== null && (stripRef.current?.contains(el) === true || bellRef.current === el);
    setTucked(next);
    writeTucked(sessionId, next);
  };

  if (tucked) {
    const left = due(soonest) ? "going off now" : `next in ${countdown(soonest.fire_at, now)}`;
    return (
      <button
        ref={bellRef}
        type="button"
        className={`rem-tuck${due(soonest) ? " ringing" : ""}`}
        aria-label={`Show reminders: ${items.length} set, ${left}`}
        onClick={() => tuck(false)}
      >
        <Ring layout={ringStops(items, now)} />
        <span className={`rem-bell${due(soonest) ? " ringing" : ""}`}>
          <ClockIcon size={18} />
        </span>
        <span className="rem-badge" aria-hidden="true">
          {items.length}
        </span>
        {due(soonest) ? (
          <span className="rem-tip" aria-hidden="true">
            {soonest.message} · going off
          </span>
        ) : null}
      </button>
    );
  }

  // Only a mostly sideways, rightward drag is the tuck; anything else is a tap or a scroll.
  const onTouchStart = (e: TouchEvent) => {
    // The edit sheet renders inside the strip, so its touches would drive the swipe.
    if (editing) return;
    const t = e.touches[0];
    if (!t) return;
    start.current = { x: t.clientX, y: t.clientY, dx: 0, swiping: null };
    dragged.current = false;
  };
  const onTouchMove = (e: TouchEvent) => {
    const s0 = start.current;
    const t = e.touches[0];
    if (!s0 || !t) return;
    const dx = t.clientX - s0.x;
    const dy = t.clientY - s0.y;
    if (s0.swiping === null) {
      if (Math.abs(dx) < DRAG_SLOP_PX && Math.abs(dy) < DRAG_SLOP_PX) return;
      s0.swiping = dx > 0 && Math.abs(dx) > Math.abs(dy);
    }
    if (!s0.swiping) return;
    dragged.current = true;
    s0.dx = Math.max(0, dx);
    setDrag(s0.dx);
  };
  const onTouchEnd = () => {
    const width = stripRef.current?.offsetWidth ?? 0;
    const moved = start.current?.swiping ? start.current.dx : 0;
    const far = width > 0 && moved > width * TUCK_SHARE;
    start.current = null;
    setDrag(null);
    if (far) tuck(true);
  };
  const dragStyle =
    drag === null
      ? undefined
      : {
          transform: `translateX(${drag}px)`,
          opacity: Math.max(0.3, 1 - drag / Math.max(1, stripRef.current?.offsetWidth ?? 1)),
          transition: "none",
        };

  return (
    <section
      ref={stripRef}
      className="rem-strip"
      aria-label="Reminders in this chat"
      style={dragStyle}
      onTouchStart={onTouchStart}
      onTouchMove={onTouchMove}
      onTouchEnd={onTouchEnd}
      onTouchCancel={onTouchEnd}
    >
      <button
        ref={headRef}
        type="button"
        className="rem-head"
        // Two states only (owner 2026-12-21): the bell, or the strip with every reminder
        // listed. The head folds it back into the bell, by tap or by a swipe right.
        aria-label={`Tuck reminders away: ${soonest.message}, ${due(soonest) ? "going off" : `in ${countdown(soonest.fire_at, now)}`}`}
        onClick={() => {
          if (dragged.current) {
            dragged.current = false;
            return;
          }
          tuck(true);
        }}
      >
        <span className={`rem-bell${due(soonest) ? " ringing" : ""}`}>
          <ClockIcon size={16} />
        </span>
        <span className="rem-main">
          <span className="rem-line">
            <span className="rem-msg">{soonest.message}</span>
            <span className="rem-at"> · {clock(soonest.fire_at, now)}</span>
          </span>
          <Timeline items={items} now={now} />
        </span>
        <span className="rem-count">
          {due(soonest) ? "Going off" : countdown(soonest.fire_at, now)}
        </span>
        <span className="rem-chev" aria-hidden="true">
          <ChevronRightIcon size={14} />
        </span>
      </button>
      <ul className="rem-list">
        {items.map((r) => (
          <li key={r.id} className="rem-row">
            <span className={`rem-bell${due(r) ? " ringing" : ""}`}>
              <ClockIcon size={15} />
            </span>
            <span className="rem-main">
              <span className="rem-msg">{r.message}</span>
              <span className="rem-sub">
                {clock(r.fire_at, now)}
                {due(r) ? " · going off" : null}
              </span>
              {repeatLine(r) ? (
                <span className="rem-sub rem-repeat">
                  <RepeatIcon size={11} /> {repeatLine(r)}
                </span>
              ) : null}
            </span>
            <span
              className={`rem-left${r.id === soonest.id ? " next" : ""}`}
              // A named span needs a role to be read; a due row already says "going off".
              role={due(r) ? undefined : "img"}
              aria-hidden={due(r) ? true : undefined}
              aria-label={due(r) ? undefined : `in ${countdown(r.fire_at, now)}`}
            >
              {due(r) ? "now" : shortLeft(r.fire_at, now)}
            </span>
            {/* A phone timer's end is fixed; a phone alarm changes on the Alarms screen. */}
            {r.phone ? null : (
              <button
                type="button"
                className="rem-edit-btn"
                disabled={busy.has(r.id)}
                onClick={() => setEditing(r)}
                aria-label={`Change the time of ${r.message}`}
              >
                <PencilIcon size={16} />
              </button>
            )}
            <button
              type="button"
              className="rem-cancel"
              disabled={busy.has(r.id)}
              onClick={() => void cancel(r)}
              // The open occurrence is the whole rest of a series: canceling it stops the repeat.
              aria-label={repeatLine(r) ? `Stop repeating ${r.message}` : `Cancel ${r.message}`}
            >
              <XIcon size={16} />
            </button>
          </li>
        ))}
        <li className="rem-foot">
          <span>{error ?? `${items.length} set in this chat`}</span>
          {error ? null : (
            <button type="button" className="rem-tuck-link" onClick={() => tuck(true)}>
              Tuck away
            </button>
          )}
        </li>
      </ul>
      {editTarget ? (
        <ReminderEditSheet
          reminder={editTarget}
          onMove={(fireAt) => move(editTarget, fireAt)}
          onClose={() => setEditing(null)}
        />
      ) : null}
    </section>
  );
}

/** Only the next and the last reminder are labelled, and the last only this far along from
 *  the next, so two clock times never print over each other on a narrow strip. */
const LABEL_GAP = 1 / 3;

/** Every reminder on one track (owner's pick B of `docs/mocks/timer-bars/`, 2026-12-21: per-row
 *  bars each counted from their own start, so a 51 min and a 1 h 51 min wait read alike). Its
 *  left end is now, a dot marks each reminder, the next one amber, with its clock time under it. */
function Timeline({ items, now }: { items: readonly ChatReminder[]; now: number }): ReactNode {
  const span = timelineSpan(items, now);
  if (!span) return null;
  const at = (ms: number) => Math.min(1, Math.max(0, (ms - span.start) / (span.end - span.start)));
  const xs = items.map((r) => at(Date.parse(r.fire_at)));
  const last = items.length - 1;
  const labelled = (n: number) =>
    n === 0 || (n === last && (xs[last] ?? 0) - (xs[0] ?? 0) >= LABEL_GAP);
  return (
    <span className="rem-tl" aria-hidden="true">
      <span className="rem-tl-track" />
      {items.map((r, n) => {
        const x = xs[n] ?? 0;
        const edge = x < 0.12 ? " start" : x > 0.88 ? " end" : "";
        const next = n === 0 ? " next" : "";
        return (
          <span key={r.id}>
            <span className={`rem-tl-dot${next}`} style={{ left: `${x * 100}%` }} />
            {labelled(n) ? (
              <span className={`rem-tl-tick${edge}${next}`} style={{ left: `${x * 100}%` }}>
                {clock(r.fire_at, now)}
              </span>
            ) : null}
          </span>
        );
      })}
    </span>
  );
}
