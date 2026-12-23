// The phone's own alarms and timers (docs/mocks/phone-alarms/alarms-a-list, the owner's pick):
// the next alarm on top, Alarm and Timer buttons, running timers with a countdown and a
// cancel, then every alarm as a row with its switch. A tap opens the edit sheet. The phone
// rings them from its own clock (docs/plans/OWNER_NOTIFICATIONS_PLAN.md wave N5); the desk
// panel keeps its own alarms, apart from these (owner, 2026-12-22).

import { useCallback, useEffect, useState } from "react";

import {
  ApiError,
  PHONE_ALARM_SOUNDS,
  type PhoneAlarm,
  type PhoneAlarmIn,
  type PhoneAlarmSound,
  api,
} from "../api/client";
import { Sheet } from "../components/Sheet";
import { MinusIcon, PlusIcon, TrashIcon, XIcon } from "../components/icons";
import "./alarms.css";

/** jerv or another phone may change them meanwhile; the phone itself is told at once. */
const REFRESH_MS = 30_000;
/** The second tap on Delete must come within this; walking away is a cancel. */
const ARMED_MS = 3_000;
const LABEL_MAX = 80;
const TIMER_PRESETS = [1, 3, 5, 10, 15, 30, 60];

const CHIPS = ["M", "T", "W", "T", "F", "S", "S"];
const DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const FULL_DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const SOUND_NAMES: Record<PhoneAlarmSound, string> = {
  beacon: "Beacon",
  chime: "Chime",
  rise: "Rise",
};
const WEEKDAYS = 0x1f;
const EVERY_DAY = 0x7f;

/** "Once", "Weekdays", "Weekends", "Every day", or the days Monday-first. */
export function repeatText(days: number): string {
  const d = days & EVERY_DAY;
  if (d === 0) return "Once";
  if (d === EVERY_DAY) return "Every day";
  if (d === WEEKDAYS) return "Weekdays";
  if (d === 0x60) return "Weekends";
  return DAY_NAMES.filter((_, k) => d & (1 << k)).join(", ");
}

/** 12-hour, as the phone's own clock shows it. */
export function clock(minute: number): { time: string; half: "AM" | "PM" } {
  const h = Math.floor(minute / 60);
  return {
    time: `${h % 12 || 12}:${String(minute % 60).padStart(2, "0")}`,
    half: h < 12 ? "AM" : "PM",
  };
}

/** "7 h 12 min", "12 min", "under a minute". */
export function inWords(ms: number): string {
  const total = Math.max(0, Math.round(ms / 60_000));
  if (total === 0) return "under a minute";
  const h = Math.floor(total / 60);
  const m = total % 60;
  return h === 0 ? `${m} min` : m === 0 ? `${h} h` : `${h} h ${m} min`;
}

/** "Today", "Tomorrow", or the weekday, for when a ring falls. */
export function dayWord(at: Date, now: Date): string {
  // Calendar dates, not 24-hour steps: a day across a clock change is 23 or 25 hours long.
  const days = Math.round(
    (Date.UTC(at.getFullYear(), at.getMonth(), at.getDate()) -
      Date.UTC(now.getFullYear(), now.getMonth(), now.getDate())) /
      86_400_000,
  );
  if (days <= 0) return "Today";
  if (days === 1) return "Tomorrow";
  return at.toLocaleDateString(undefined, { weekday: "long" });
}

/** Where a one-off or repeating alarm next rings, from this device's clock, for the sheet's
 *  "Rings …" line while the owner is still choosing (the box answers for saved ones). */
export function nextLocal(minute: number, days: number, now: Date): Date {
  for (let ahead = 0; ahead < 8; ahead++) {
    const at = new Date(
      now.getFullYear(),
      now.getMonth(),
      now.getDate() + ahead,
      Math.floor(minute / 60),
      minute % 60,
    );
    const bit = 1 << ((at.getDay() + 6) % 7);
    if ((days === 0 || days & bit) && at > now) return at;
  }
  return new Date(now.getTime() + 86_400_000);
}

function countdown(ms: number): string {
  const s = Math.max(0, Math.ceil(ms / 1000));
  const h = Math.floor(s / 3600);
  const mm = String(Math.floor((s % 3600) / 60)).padStart(h ? 2 : 1, "0");
  const ss = String(s % 60).padStart(2, "0");
  return h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}

function zone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "America/New_York";
  } catch {
    return "America/New_York";
  }
}

type Editing = { alarm: PhoneAlarm | null; form: PhoneAlarmIn };

function formOf(a: PhoneAlarm): PhoneAlarmIn {
  return {
    minute: a.minute ?? 0,
    days: a.days,
    zone: a.zone,
    label: a.label,
    sound: a.sound,
    snooze_min: a.snooze_min,
  };
}

export interface AlarmsScreenProps {
  onOpenSession: (sessionId: string) => void;
}

export function AlarmsScreen({ onOpenSession }: AlarmsScreenProps) {
  const [rows, setRows] = useState<PhoneAlarm[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<Editing | null>(null);
  const [timerOpen, setTimerOpen] = useState(false);
  const [now, setNow] = useState(() => new Date());

  const load = useCallback(async (): Promise<void> => {
    try {
      setRows(await api.phoneAlarms());
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not read the alarms.");
    }
  }, []);

  useEffect(() => {
    void load();
    const t = setInterval(() => void load(), REFRESH_MS);
    return () => clearInterval(t);
  }, [load]);

  const timers = (rows ?? []).filter(
    (r) =>
      r.kind === "timer" &&
      r.enabled &&
      r.fire_at !== null &&
      Date.parse(r.fire_at) > now.getTime(),
  );
  const alarms = (rows ?? [])
    .filter((r) => r.kind === "alarm")
    .sort((a, b) => (a.minute ?? 0) - (b.minute ?? 0));

  // A second's tick only while a countdown is on screen; otherwise once a minute is enough.
  useEffect(() => {
    const t = setInterval(() => setNow(new Date()), timers.length ? 1_000 : 30_000);
    return () => clearInterval(t);
  }, [timers.length]);

  async function act(run: () => Promise<unknown>, failed: string): Promise<boolean> {
    setBusy(true);
    setError(null);
    try {
      await run();
      await load();
      return true;
    } catch (err) {
      setError(err instanceof ApiError ? err.message : failed);
      return false;
    } finally {
      setBusy(false);
    }
  }

  const soonest = alarms
    .filter((a) => a.enabled && a.next_ring)
    .map((a) => ({ a, at: new Date(a.next_ring as string) }))
    .sort((x, y) => x.at.getTime() - y.at.getTime())[0];

  return (
    <div className="al-screen">
      <div className="al-next">
        {rows === null ? (
          <div className="al-next-big">{error ? "Alarms are out of reach" : "Loading…"}</div>
        ) : soonest ? (
          <>
            <div className="al-next-big">
              Next alarm in {inWords(soonest.at.getTime() - now.getTime())}
            </div>
            <div className="al-next-sub">
              {dayWord(soonest.at, now)} {clock(soonest.a.minute ?? 0).time}{" "}
              {clock(soonest.a.minute ?? 0).half} · {soonest.a.label || "Alarm"}
            </div>
          </>
        ) : (
          <>
            <div className="al-next-big">No alarm set</div>
            <div className="al-next-sub">Turn one on, or add one below</div>
          </>
        )}
      </div>

      <div className="al-adds">
        <button
          type="button"
          className="al-btn primary"
          disabled={rows === null}
          onClick={() =>
            setEditing({
              alarm: null,
              form: {
                minute: 7 * 60,
                days: 0,
                zone: zone(),
                label: "",
                sound: "beacon",
                snooze_min: 10,
              },
            })
          }
        >
          <PlusIcon size={18} />
          Alarm
        </button>
        <button
          type="button"
          className="al-btn ghost"
          disabled={rows === null}
          onClick={() => setTimerOpen(true)}
        >
          <PlusIcon size={18} />
          Timer
        </button>
      </div>

      {timers.length > 0 && (
        <>
          <div className="al-sect">Timers · {timers.length} running</div>
          <div className="al-card">
            {timers.map((t) => {
              const total = (t.duration_s ?? 0) * 1000;
              const left = Date.parse(t.fire_at as string) - now.getTime();
              const frac = total > 0 ? Math.min(1, Math.max(0, 1 - left / total)) : 0;
              return (
                <div key={t.id} className="al-trow">
                  <div className="al-grow">
                    <div className="al-line">
                      <span className="al-ell">{t.label || "Timer"}</span>
                      {t.session_id && <span className="al-chip">jerv</span>}
                    </div>
                    <div className="al-line">
                      <span className="al-count">{countdown(left)}</span>
                      <span className="al-of">of {Math.round((t.duration_s ?? 0) / 60)} min</span>
                    </div>
                    <div className="al-bar">
                      <i style={{ width: `${frac * 100}%` }} />
                    </div>
                  </div>
                  <button
                    type="button"
                    className="al-ibtn"
                    aria-label={`Cancel ${t.label || "timer"}`}
                    disabled={busy}
                    onClick={() =>
                      void act(() => api.deletePhoneAlarm(t.id), "Could not cancel it.")
                    }
                  >
                    <XIcon size={20} />
                  </button>
                </div>
              );
            })}
          </div>
        </>
      )}

      <div className="al-sect">Alarms · {alarms.filter((a) => a.enabled).length} on</div>
      <div className="al-card al-list">
        {rows !== null && alarms.length === 0 && (
          <p className="al-empty">No alarms yet. Add one, or ask jerv.</p>
        )}
        {alarms.map((a) => {
          const c = clock(a.minute ?? 0);
          const when =
            a.days === 0 && a.enabled && a.next_ring
              ? ` · ${dayWord(new Date(a.next_ring), now).toLowerCase()}`
              : "";
          return (
            <div key={a.id} className={`al-arow${a.enabled ? "" : " off"}`}>
              <button
                type="button"
                className="al-arow-open"
                aria-label={`Edit alarm ${c.time} ${c.half}`}
                onClick={() => setEditing({ alarm: a, form: formOf(a) })}
              >
                <span className="al-tm">
                  {c.time}
                  <small>{c.half}</small>
                </span>
                <span className="al-meta">
                  <span className="al-ell">
                    {a.label || "Alarm"} · {repeatText(a.days)}
                    {when}
                  </span>
                  {a.session_id && <span className="al-chip">jerv</span>}
                </span>
              </button>
              <button
                type="button"
                role="switch"
                aria-checked={a.enabled}
                aria-label={`Alarm ${c.time} ${c.half}, ${a.enabled ? "on" : "off"}`}
                className={`al-sw${a.enabled ? " on" : ""}`}
                disabled={busy}
                onClick={() =>
                  void act(
                    () => api.setPhoneAlarm(a.id, { enabled: !a.enabled }),
                    "Could not switch it.",
                  )
                }
              />
            </div>
          );
        })}
      </div>

      {error !== null && rows !== null && <p className="al-error">{error}</p>}
      <p className="al-note">The desk panel keeps its own alarms, apart from these.</p>

      {editing && (
        <AlarmSheet
          editing={editing}
          busy={busy}
          now={now}
          onClose={() => setEditing(null)}
          onSave={async (form) => {
            const ok = await act(
              () =>
                editing.alarm === null
                  ? api.addPhoneAlarm(form)
                  : api.setPhoneAlarm(editing.alarm.id, { ...form, enabled: true }),
              "Could not save it.",
            );
            if (ok) setEditing(null);
          }}
          onDelete={async () => {
            const alarm = editing.alarm;
            if (alarm === null) return;
            const ok = await act(() => api.deletePhoneAlarm(alarm.id), "Could not delete it.");
            if (ok) setEditing(null);
          }}
          onOpenChat={(id) => {
            setEditing(null);
            onOpenSession(id);
          }}
        />
      )}
      {timerOpen && (
        <TimerSheet
          busy={busy}
          onClose={() => setTimerOpen(false)}
          onStart={async (minutes, label) => {
            const ok = await act(
              () => api.addPhoneTimer(minutes * 60, label),
              "Could not start it.",
            );
            if (ok) setTimerOpen(false);
          }}
        />
      )}
    </div>
  );
}

interface AlarmSheetProps {
  editing: Editing;
  busy: boolean;
  now: Date;
  onClose: () => void;
  onSave: (form: PhoneAlarmIn) => Promise<void>;
  onDelete: () => Promise<void>;
  onOpenChat: (sessionId: string) => void;
}

function AlarmSheet({
  editing,
  busy,
  now,
  onClose,
  onSave,
  onDelete,
  onOpenChat,
}: AlarmSheetProps) {
  const [form, setForm] = useState(editing.form);
  const [armed, setArmed] = useState(false);
  useEffect(() => {
    if (!armed) return;
    const t = setTimeout(() => setArmed(false), ARMED_MS);
    return () => clearTimeout(t);
  }, [armed]);

  const h = Math.floor(form.minute / 60);
  const m = form.minute % 60;
  const pm = h >= 12;
  const set = (minute: number) => setForm({ ...form, minute: ((minute % 1440) + 1440) % 1440 });
  const rings = nextLocal(form.minute, form.days, now);
  const preset =
    form.days === 0
      ? "once"
      : form.days === WEEKDAYS
        ? "weekdays"
        : form.days === EVERY_DAY
          ? "every"
          : null;

  return (
    <Sheet title={editing.alarm === null ? "New alarm" : "Edit alarm"} onClose={onClose}>
      <div className="al-sheet">
        <div className="al-tpick">
          <div className="al-tcol">
            <button
              type="button"
              className="al-ibtn"
              aria-label="Hour up"
              onClick={() => set(form.minute + 60)}
            >
              <PlusIcon size={20} />
            </button>
            <span className="al-tv" aria-label="Hour">
              {h % 12 || 12}
            </span>
            <button
              type="button"
              className="al-ibtn"
              aria-label="Hour down"
              onClick={() => set(form.minute - 60)}
            >
              <MinusIcon size={20} />
            </button>
          </div>
          <span className="al-colon">:</span>
          <div className="al-tcol">
            <button
              type="button"
              className="al-ibtn"
              aria-label="Minute up"
              onClick={() => set(h * 60 + (((Math.floor(m / 5) + 1) * 5) % 60))}
            >
              <PlusIcon size={20} />
            </button>
            <span className="al-tv" aria-label="Minute">
              {String(m).padStart(2, "0")}
            </span>
            <button
              type="button"
              className="al-ibtn"
              aria-label="Minute down"
              onClick={() => set(h * 60 + (m % 5 ? m - (m % 5) : (m + 55) % 60))}
            >
              <MinusIcon size={20} />
            </button>
          </div>
          <div className="al-ampm">
            <button
              type="button"
              aria-pressed={!pm}
              className={pm ? "" : "on"}
              onClick={() => pm && set(form.minute - 720)}
            >
              AM
            </button>
            <button
              type="button"
              aria-pressed={pm}
              className={pm ? "on" : ""}
              onClick={() => !pm && set(form.minute + 720)}
            >
              PM
            </button>
          </div>
        </div>
        <p className="al-rings">
          Rings {dayWord(rings, now).toLowerCase()} — in {inWords(rings.getTime() - now.getTime())}
        </p>

        <div className="al-field">
          <span className="al-lab">Repeat</span>
          <div className="al-seg">
            {(
              [
                ["once", "Once", 0],
                ["weekdays", "Weekdays", WEEKDAYS],
                ["every", "Every day", EVERY_DAY],
              ] as const
            ).map(([key, name, days]) => (
              <button
                key={key}
                type="button"
                aria-pressed={preset === key}
                className={preset === key ? "on" : ""}
                onClick={() => setForm({ ...form, days })}
              >
                {name}
              </button>
            ))}
          </div>
          <div className="al-days">
            {CHIPS.map((chip, k) => {
              const on = (form.days & (1 << k)) !== 0;
              return (
                <button
                  // biome-ignore lint/suspicious/noArrayIndexKey: seven fixed days, never reordered
                  key={k}
                  type="button"
                  aria-pressed={on}
                  aria-label={FULL_DAYS[k]}
                  className={on ? "on" : ""}
                  onClick={() => setForm({ ...form, days: form.days ^ (1 << k) })}
                >
                  {chip}
                </button>
              );
            })}
          </div>
        </div>

        <label className="al-field">
          <span className="al-lab">Label</span>
          <input
            className="al-input"
            type="text"
            value={form.label}
            maxLength={LABEL_MAX}
            placeholder="Alarm"
            onChange={(e) => setForm({ ...form, label: e.target.value })}
          />
        </label>

        <div className="al-field">
          <span className="al-lab">Sound</span>
          <div className="al-seg">
            {PHONE_ALARM_SOUNDS.map((s) => (
              <button
                key={s}
                type="button"
                aria-pressed={form.sound === s}
                className={form.sound === s ? "on" : ""}
                onClick={() => setForm({ ...form, sound: s })}
              >
                {SOUND_NAMES[s]}
              </button>
            ))}
          </div>
        </div>

        <div className="al-field al-snooze">
          <span className="al-lab">Snooze</span>
          <div className="al-stepper">
            <button
              type="button"
              className="al-ibtn"
              aria-label="Shorter snooze"
              disabled={form.snooze_min <= 1}
              onClick={() => setForm({ ...form, snooze_min: Math.max(1, form.snooze_min - 1) })}
            >
              <MinusIcon size={18} />
            </button>
            <span className="al-stepper-v">{form.snooze_min} min</span>
            <button
              type="button"
              className="al-ibtn"
              aria-label="Longer snooze"
              disabled={form.snooze_min >= 30}
              onClick={() => setForm({ ...form, snooze_min: Math.min(30, form.snooze_min + 1) })}
            >
              <PlusIcon size={18} />
            </button>
          </div>
        </div>
        <p className="al-hint">
          1 to 30 minutes. It rings for 10 minutes before it counts as missed.
        </p>

        {editing.alarm?.session_id && (
          <div className="al-byline">
            <span>jerv set this in a chat</span>
            <button
              type="button"
              className="al-link"
              onClick={() => onOpenChat(editing.alarm?.session_id as string)}
            >
              Open chat
            </button>
          </div>
        )}

        <div className="al-foot">
          {editing.alarm !== null && (
            <button
              type="button"
              className={`al-btn danger${armed ? " armed" : ""}`}
              disabled={busy}
              onClick={() => (armed ? void onDelete() : setArmed(true))}
            >
              <TrashIcon size={18} />
              {armed ? "Tap again to delete" : "Delete"}
            </button>
          )}
          <button
            type="button"
            className="al-btn primary"
            disabled={busy}
            onClick={() => void onSave({ ...form, label: form.label.trim() })}
          >
            {busy ? "Saving…" : "Save"}
          </button>
        </div>
      </div>
    </Sheet>
  );
}

interface TimerSheetProps {
  busy: boolean;
  onClose: () => void;
  onStart: (minutes: number, label: string) => Promise<void>;
}

function TimerSheet({ busy, onClose, onStart }: TimerSheetProps) {
  const [minutes, setMinutes] = useState(10);
  const [label, setLabel] = useState("");
  return (
    <Sheet title="New timer" onClose={onClose}>
      <div className="al-sheet">
        <div className="al-presets">
          {TIMER_PRESETS.map((p) => (
            <button
              key={p}
              type="button"
              aria-pressed={minutes === p}
              className={minutes === p ? "on" : ""}
              onClick={() => setMinutes(p)}
            >
              {p < 60 ? `${p} min` : "1 hour"}
            </button>
          ))}
        </div>
        <div className="al-field al-snooze">
          <span className="al-lab">Length</span>
          <div className="al-stepper">
            <button
              type="button"
              className="al-ibtn"
              aria-label="Shorter"
              disabled={minutes <= 1}
              onClick={() => setMinutes(Math.max(1, minutes - 1))}
            >
              <MinusIcon size={18} />
            </button>
            <span className="al-stepper-v">{minutes} min</span>
            <button
              type="button"
              className="al-ibtn"
              aria-label="Longer"
              disabled={minutes >= 1440}
              onClick={() => setMinutes(Math.min(1440, minutes + 1))}
            >
              <PlusIcon size={18} />
            </button>
          </div>
        </div>
        <label className="al-field">
          <span className="al-lab">Label</span>
          <input
            className="al-input"
            type="text"
            value={label}
            maxLength={LABEL_MAX}
            placeholder="Timer"
            onChange={(e) => setLabel(e.target.value)}
          />
        </label>
        <div className="al-foot">
          <button
            type="button"
            className="al-btn primary"
            disabled={busy}
            onClick={() => void onStart(minutes, label.trim())}
          >
            {busy ? "Starting…" : "Start"}
          </button>
        </div>
      </div>
    </Sheet>
  );
}
