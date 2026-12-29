// Watched devices on the home Wi-Fi, the top of the Home network screen (docs/plans/
// LAN_DEVICES_PLAN.md L3; the owner's pick C, "Timeline lanes", binding mock
// docs/mocks/lan-devices/c-timeline-lanes.html). Every watched device is a lane on one
// 24-hour or 7-day clock with a now line, so who was home together reads at a glance; under
// it, the comings and goings. A device's page stacks its week as lanes with each day's share,
// its stretches that day, and its settings. Adding one is a sheet: who is on the Wi-Fi now (a
// sweep shown once, of which the box keeps no list) or a typed MAC.

import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  type LanDevice,
  type LanDevices,
  type LanDiscovery,
  type LanSpan,
  type LanWatchStatus,
  type Task,
  api,
} from "../api/client";
import { useBackLayer } from "../backLayers";
import { PickOne } from "../components/PickOne";
import { ConfirmButton } from "../components/SettingsControls";
import { Sheet } from "../components/Sheet";
import {
  ChevronLeftIcon,
  ChevronRightIcon,
  PencilIcon,
  PlusIcon,
  RefreshIcon,
} from "../components/icons";
import { usePlotGestures } from "../components/usePlotGestures";
import { AxisDays, AxisTicks, LaneGrid, Strip } from "./LanStrip";
import { KindIcon, deviceKind } from "./deviceKind";
import {
  DAY,
  type DeviceStatus,
  type LanEvent,
  MINUTE,
  type Tone,
  WAITS,
  clip,
  clock,
  daysBefore,
  deviceStatus,
  dur,
  durShort,
  gaps,
  liveWatch,
  midnights,
  normalMac,
  pct,
  privateMac,
  stretches,
  ticks,
  transitions,
  unknownFrom,
  uptime,
  watchedTime,
  weekday,
  when,
} from "./lanTime";
import {
  type GraphWindow,
  type LaneRange,
  dayBounds,
  dayWindow,
  daysAgo,
  laneWindow,
  lateNames,
  overviewBounds,
  overviewSpan,
  overviewWindow,
  shareHint,
  spansSince,
  tickStep,
} from "./lanWindow";
import "./lan.css";

/** The screens re-read this often while they are on screen and the box's event stream isn't
 *  open: the watch notices a device coming back within seconds, and its push should not beat
 *  the page (owner, 2026-12-29: the page still said "Offline since 9:28 AM" after the online
 *  push). */
export const POLL_MS = 5000;
/** With the stream open, each change arrives as an event; this read only backs it up. */
export const SLOW_POLL_MS = 60_000;
/** A stream that drops is opened again after this, doubling to the cap while it keeps
 *  failing (the box mid-update). */
const REOPEN_MIN_MS = 1000;
const REOPEN_MAX_MS = 60_000;
/** A page coming back that read this recently doesn't read again. */
const BACK_DEDUPE_MS = 1000;
/** Events this close together are one re-read. */
export const REREAD_MS = 250;
/** A stream up this long resets the reopening backoff. */
export const STEADY_MS = 30_000;
/** The feed's first page; the rest behind "Show N more". */
const FEED_FIRST = 7;

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

const TONE_TEXT: Record<Tone, string> = {
  ok: "lan-ok",
  bad: "lan-bad",
  warn: "lan-warn",
  unk: "lan-faint",
};

function Dot({ tone }: { tone: Tone }) {
  return <span className={`lan-dot ${tone}`} aria-hidden="true" />;
}

/** The watched devices over a range. While the page is visible it holds the box's event
 *  stream open (owner, 2026-12-29: "do this via push, at least for the pushing out to the UI
 *  aspect") and re-reads on each event, with a read a minute behind it; without the stream
 *  it re-reads every few seconds. It reads at once when the page comes back (a phone freezes
 *  a hidden page's timers and streams, so a screen opened from a push would otherwise show
 *  what it read before it was put away), and closes the stream while hidden. A failed
 *  re-read keeps the last answer on screen and says why. */
export function useLanDevices(range: LaneRange): {
  data: LanDevices | null;
  error: string;
  reload: () => Promise<void>;
} {
  const [data, setData] = useState<LanDevices | null>(null);
  const [error, setError] = useState("");
  const asked = useRef(0);
  const askedAt = useRef(0);
  const load = useCallback(async () => {
    const mine = ++asked.current;
    askedAt.current = Date.now();
    try {
      const d = await api.lanDevices(range);
      if (mine !== asked.current) return;
      setData(d);
      setError("");
    } catch (e) {
      if (mine === asked.current) setError(errorText(e));
    }
  }, [range]);
  // The stream outlives a change of range: it reads through this, always the latest load.
  const loadRef = useRef(load);
  useEffect(() => {
    loadRef.current = load;
    void load();
  }, [load]);
  useEffect(() => {
    const read = () => loadRef.current();
    const visible = () => document.visibilityState === "visible";
    let source: EventSource | null = null;
    let live = false;
    let reopen: number | null = null;
    let steady: number | null = null;
    let backoff = REOPEN_MIN_MS;
    let dropped = false;
    // A burst of events (a round applying several changes) is one read, and an event during
    // a read is one more read after it, not one each.
    let soon: number | null = null;
    let reading = false;
    let again = false;
    const reread = () => {
      if (soon !== null) return;
      soon = window.setTimeout(() => {
        soon = null;
        if (reading) {
          again = true;
          return;
        }
        reading = true;
        void read().finally(() => {
          reading = false;
          if (again) {
            again = false;
            reread();
          }
        });
      }, REREAD_MS);
    };
    const close = () => {
      if (reopen !== null) window.clearTimeout(reopen);
      if (steady !== null) window.clearTimeout(steady);
      reopen = steady = null;
      source?.close();
      source = null;
      live = false;
    };
    const open = () => {
      if (source !== null || reopen !== null || !visible()) return;
      if (typeof EventSource === "undefined") return;
      const s = new EventSource("/api/lan-devices/events");
      source = s;
      s.onopen = () => {
        live = true;
        // Only a stream that stays up earns a quick reopen next time: a proxy that accepts
        // and then cuts every stream would otherwise be reopened every second.
        if (steady !== null) window.clearTimeout(steady);
        steady = window.setTimeout(() => {
          steady = null;
          backoff = REOPEN_MIN_MS;
        }, STEADY_MS);
        // Whatever happened while it was down was never sent: read it.
        if (dropped) void read();
        dropped = false;
      };
      s.onmessage = reread;
      // EventSource would retry on its own at its own pace, forever: closed here and opened
      // again on a backoff, and the fast poll covers the gap.
      s.onerror = () => {
        s.close();
        if (source !== s) return;
        if (steady !== null) window.clearTimeout(steady);
        steady = null;
        source = null;
        live = false;
        dropped = true;
        reopen = window.setTimeout(() => {
          reopen = null;
          open();
        }, backoff);
        backoff = Math.min(REOPEN_MAX_MS, backoff * 2);
      };
    };
    open();
    const t = window.setInterval(() => {
      if (!visible()) return;
      if (!live || Date.now() - askedAt.current >= SLOW_POLL_MS) void read();
    }, POLL_MS);
    // Coming back fires both visibilitychange and focus: one read answers them.
    const back = () => {
      if (!visible()) {
        close();
        return;
      }
      open();
      if (Date.now() - askedAt.current > BACK_DEDUPE_MS) void read();
    };
    document.addEventListener("visibilitychange", back);
    window.addEventListener("focus", back);
    return () => {
      close();
      if (soon !== null) window.clearTimeout(soon);
      window.clearInterval(t);
      document.removeEventListener("visibilitychange", back);
      window.removeEventListener("focus", back);
    };
  }, []);
  return { data, error, reload: load };
}

/** The watch's own trouble, above the lanes: a box that can't look, or isn't allowed to. */
export function WatchBanner({
  watch: reported,
  now,
}: {
  watch: LanWatchStatus | null;
  now: number;
}) {
  const watch = liveWatch(reported, now);
  if (watch?.state === "failed") {
    const since = watch.checked_at ? Date.parse(watch.checked_at) : null;
    return (
      <div className="hn-banner warn">
        <div className="hn-banner-t">The box can't see the Wi-Fi right now</div>
        <p>
          {since === null
            ? "The device watcher hasn't answered yet"
            : `The device watcher stopped answering after ${when(since, now)}`}
          , so nothing is checked and no device task runs until it's back. Restart it from Ops.
        </p>
      </div>
    );
  }
  if (watch?.state === "paused") {
    return (
      <div className="hn-banner steel">
        <div className="hn-banner-t">Location sharing is off</div>
        <p>
          Who is home is location data, so while sharing is off the box doesn't check the Wi-Fi and
          no device task runs.
        </p>
      </div>
    );
  }
  return null;
}

interface Lane {
  device: LanDevice;
  st: ReturnType<typeof stretches>;
  created: number;
  status: DeviceStatus;
}

function lanesOf(data: LanDevices, now: number): Lane[] {
  return data.devices.map((device) => ({
    device,
    st: stretches(device.spans),
    created: Date.parse(device.created_at),
    status: deviceStatus(device, now, data.watch),
  }));
}

/** A lane's share over the time shown, and the watched time of it spent offline. */
function LaneShare({ t }: { t: ReturnType<typeof watchedTime> }) {
  const share = t === null ? null : t.online / (t.online + t.offline);
  return (
    <span className="lan-r lan-faint">
      · {pct(share)}
      {t !== null && t.offline >= MINUTE ? ` · ${durShort(t.offline)} off` : ""}
    </span>
  );
}

/** A day's share, the main figure, with its offline time small under it (a dash when none
 *  of the day was watched). */
function DayShare({ t }: { t: ReturnType<typeof watchedTime> }) {
  const share = t === null ? null : t.online / (t.online + t.offline);
  return (
    <span className="lan-pc">
      {pct(share)}
      <span className="lan-off">{t === null ? "—" : durShort(t.offline)}</span>
    </span>
  );
}

/** The top of Home network: the lanes, Watch a device, and the comings and goings. */
export function WatchedSection({
  data,
  error,
  range,
  onRange,
  win,
  onWin,
  onOpen,
  onAdd,
}: {
  data: LanDevices | null;
  error: string;
  range: LaneRange;
  onRange: (r: LaneRange) => void;
  /** A window pinched or dragged away from the preset, or null for the preset. */
  win: GraphWindow | null;
  onWin: (w: GraphWindow | null) => void;
  onOpen: (id: string) => void;
  onAdd: () => void;
}) {
  const [more, setMore] = useState(false);
  const now = data ? Date.parse(data.now) : Date.now();
  const { from, to, shareFrom, following } = overviewSpan(win, range, now);
  const lanes = data ? lanesOf(data, now) : [];
  const events = useMemo(
    () =>
      lanes.flatMap((l) => transitions(l.device, l.st, now - DAY, now)).sort((a, b) => b.at - a.at),
    [lanes, now],
  );
  const shown = more ? events : events.slice(0, FEED_FIRST);
  const gone = unknownFrom(data?.watch ?? null, now);
  // What the box couldn't see is left out of the share, not counted as away.
  const upTo = gone ?? now;
  const step = win === null ? (range === "24h" ? 360 : null) : tickStep(to - from);
  const marks = step === null ? midnights(from, to) : ticks(from, to, step);
  const late = lateNames(
    lanes.map((l) => ({ name: l.device.name, created: l.created })),
    shareFrom,
    now,
  );
  const g = usePlotGestures({
    view: { from, to },
    bounds: overviewBounds(now),
    onView: (v) => onWin(overviewWindow(v, now)),
    onReset: () => onWin(null),
  });
  return (
    <>
      {data && <WatchBanner watch={data.watch} now={now} />}
      <div className="lan-hrow">
        <h2 className="hn-h">Watched devices</h2>
        <PickOne
          label="Lanes cover"
          className="lan-range"
          options={[
            { key: "24h", label: "24 h" },
            { key: "7d", label: "7 days" },
          ]}
          value={win === null ? range : null}
          onPick={(r) => {
            onWin(null);
            onRange(r);
          }}
        />
      </div>
      {error && <p className="hn-error">{error}</p>}
      {data === null ? (
        !error && <p className="hn-empty">Loading…</p>
      ) : lanes.length ? (
        <section className="hn-card lan-pad lan-lanes-card">
          <div
            ref={g.ref}
            className="lan-zoom"
            onPointerDown={g.down}
            onPointerMove={g.move}
            onPointerUp={(e) => g.up(e, false)}
            onPointerCancel={(e) => g.up(e, true)}
            onPointerLeave={g.leave}
            onLostPointerCapture={g.leave}
            onClickCapture={g.clickCapture}
          >
            {step === null ? (
              <AxisDays from={from} to={to} now={now} />
            ) : (
              <AxisTicks from={from} to={to} now={now} stepMin={step} />
            )}
            <div className="lan-lanes">
              {lanes.map((l) => (
                <button
                  key={l.device.id}
                  type="button"
                  className="lan-lane"
                  onClick={() => onOpen(l.device.id)}
                >
                  <span className="lan-lh">
                    <Dot tone={l.status.tone} />
                    <span className="lan-n">{l.device.name}</span>
                    <span className={`lan-r ${TONE_TEXT[l.status.tone]}`}>{l.status.short}</span>
                    <LaneShare t={watchedTime(l.st, l.created, shareFrom, to, upTo)} />
                  </span>
                  <span className="lan-bar">
                    <Strip
                      st={l.st}
                      created={l.created}
                      from={from}
                      to={to}
                      now={now}
                      height={18}
                      missedFrom={l.status.missedFrom}
                      unknownFrom={gone}
                    />
                    <LaneGrid from={from} to={to} now={now} marks={marks} />
                  </span>
                </button>
              ))}
            </div>
          </div>
          {!following && (
            <div className="lan-ends">
              <span>{when(from, now)}</span>
              <button
                type="button"
                className="lan-back"
                onClick={() => onWin(win && { ...win, endMs: null })}
              >
                Back to now
              </button>
              <span>{when(to, now)}</span>
            </div>
          )}
          <p className="lan-hint">
            Green: answered. Blue line: now. {shareHint(range, win !== null, late)} Pinch or drag
            the lanes to look closer or further back.
          </p>
        </section>
      ) : (
        <section className="hn-card lan-list">
          <div className="lan-empty">
            <div>No devices watched yet.</div>
            <p className="lan-hint">
              Pick a device on the Wi-Fi and it gets a lane here: every 30 s the box checks it and
              keeps when it comes and goes.
            </p>
          </div>
        </section>
      )}
      <button type="button" className="hn-btn lan-dashed" onClick={onAdd}>
        <PlusIcon size={18} />
        Watch a device
      </button>
      {lanes.length > 0 && (
        <>
          <h2 className="hn-h">Comings and goings</h2>
          <section className="hn-card lan-list">
            {shown.length ? (
              shown.map((e) => (
                <EventRow key={`${e.id}-${e.edge}-${e.at}`} e={e} now={now} onOpen={onOpen} />
              ))
            ) : (
              <p className="hn-empty">Nothing came or went in the last 24 hours.</p>
            )}
            {events.length > FEED_FIRST && !more && (
              <button type="button" className="hn-row lan-more" onClick={() => setMore(true)}>
                Show {events.length - FEED_FIRST} more
              </button>
            )}
          </section>
        </>
      )}
    </>
  );
}

function EventRow({
  e,
  now,
  onOpen,
}: {
  e: LanEvent;
  now: number;
  onOpen: (id: string) => void;
}) {
  return (
    <button type="button" className="lan-ev" onClick={() => onOpen(e.id)}>
      <span className="lan-tm">{when(e.at, now)}</span>
      <Dot tone={e.edge === "online" ? "ok" : "bad"} />
      <span className="hn-main">
        <span>
          {e.name} {e.edge === "online" ? "came back online" : "went offline"}
        </span>
        {e.edge === "offline" && e.noticed !== undefined && (
          <span className="hn-s">
            Last seen {clock(e.at)} · noticed {clock(e.noticed)}
          </span>
        )}
      </span>
    </button>
  );
}

function isPhone(d: { name: string; private: boolean }): boolean {
  return d.private || deviceKind(d.name) === "phone";
}

function waitHint(phone: boolean): string {
  return phone
    ? "A phone asleep or on the edge of the Wi-Fi can miss a check or two, so give it a few minutes."
    : "An always-on device answers every check, so a minute is enough.";
}

function WaitPick({
  seconds,
  onPick,
  label = "Wait before offline",
}: {
  seconds: number;
  onPick: (s: number) => void;
  label?: string;
}) {
  const mins = seconds / 60;
  return (
    <PickOne
      label={label}
      options={WAITS.map((w) => ({ key: String(w), label: `${w} min` }))}
      value={(WAITS as readonly number[]).includes(mins) ? String(mins) : null}
      onPick={(k) => onPick(Number(k) * 60)}
    />
  );
}

function SwitchRow({
  title,
  sub,
  checked,
  onChange,
  disabled = false,
}: {
  title: string;
  sub?: string;
  checked: boolean;
  onChange: (next: boolean) => void;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={title}
      className="lan-setrow"
      disabled={disabled}
      onClick={() => onChange(!checked)}
    >
      <span className="hn-main">
        <span className="lan-t">{title}</span>
        {sub && <span className="hn-s">{sub}</span>}
      </span>
      <span className={`settings-switch${checked ? " on" : ""}`} aria-hidden="true">
        <span className="knob" />
      </span>
    </button>
  );
}

function dayLabel(k: number, start: number): string {
  if (k === 0) return "Today";
  if (k === 1) return "Yest.";
  return `${weekday(start + 12 * 3_600_000)} ${new Date(start + 12 * 3_600_000).getDate()}`;
}

function dayName(k: number, start: number): string {
  if (k === 0) return "Today";
  if (k === 1) return "Yesterday";
  return dayLabel(k, start);
}

/** A device's page shows its last seven days, a lane each. */
const DAY_LANES = 7;

/** One watched device: its week as lanes, the day's stretches, and its settings. */
export function LanDevicePage({
  device: d,
  watch,
  now,
  onBack,
  onChanged,
  onRemoved,
  onNotice,
  onOpenTask,
}: {
  device: LanDevice;
  watch: LanWatchStatus | null;
  now: number;
  onBack: () => void;
  onChanged: () => Promise<void>;
  onRemoved: (name: string) => void;
  onNotice: (text: string) => void;
  onOpenTask?: ((taskId: string) => void) | undefined;
}) {
  useBackLayer(onBack);
  // The week's share is the last 7 days, as the box counts online_s_7d; it reaches further
  // back than the day lanes do.
  const shareFrom = now - 7 * DAY;
  // The day lanes' window, pinched or dragged; null is today midnight to midnight.
  const [win, setWin] = useState<{ from: number; to: number } | null>(null);
  const top = dayWindow(win, now);
  const since = spansSince(top, now, DAY_LANES);
  const axis = useRef<HTMLDivElement>(null);
  const g = usePlotGestures({
    view: top,
    bounds: dayBounds(now, DAY_LANES),
    onView: setWin,
    onReset: () => setWin(null),
    measure: axis,
  });
  const [spans, setSpans] = useState<LanSpan[] | null>(null);
  const [error, setError] = useState("");
  const [sel, setSel] = useState(0);
  const [renaming, setRenaming] = useState(false);
  const [tasks, setTasks] = useState<Task[]>([]);

  useEffect(() => {
    let live = true;
    // Each check of the list moves `now`; the week re-reads with it.
    void now;
    api
      .lanDeviceSpans(d.id, new Date(since).toISOString())
      .then((s) => {
        if (!live) return;
        setSpans(s);
        setError("");
      })
      .catch((e: unknown) => live && setError(errorText(e)));
    return () => {
      live = false;
    };
  }, [d.id, since, now]);

  useEffect(() => {
    let live = true;
    api
      .tasks()
      .then((all) => {
        if (live)
          setTasks(all.filter((t) => t.schedule_kind === "on_device" && t.device_id === d.id));
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [d.id]);

  const st = stretches(spans ?? d.spans);
  const created = Date.parse(d.created_at);
  const status = deviceStatus(d, now, watch);
  const gone = unknownFrom(watch, now);
  const upTo = gone ?? now;
  const phone = isPhone(d);
  const days = Array.from({ length: DAY_LANES }, (_, k) => {
    const w = laneWindow(top, k);
    const ago = daysAgo(w, now);
    return { k, ago, start: daysBefore(now, ago), from: w.from, to: w.to };
  });
  const day = days[sel] ?? days[0];
  // The stretches listed are the picked lane's whole day, however far the lanes are zoomed.
  const dayStart = day?.start ?? daysBefore(now, 0);
  const dayAgo = day?.ago ?? 0;
  const dayEnd = daysBefore(now, dayAgo - 1);
  const onToday = clip(st, dayStart, dayEnd, now).reverse();
  const total = onToday.reduce((t, [a, b]) => t + b - a, 0);
  // The day's offline time is the watched time it wasn't online, as its share counts it.
  const dayTime = watchedTime(st, created, dayStart, dayEnd, upTo);
  // Each gap as a row between the stretches; under a minute (the first check after adding
  // it, a blip between two rounds) is no row.
  const away = gaps(st, created, dayStart, dayEnd, upTo).filter(([a, b]) => b - a >= MINUTE);
  const rows = [
    ...onToday.map(([a, b]) => ({ a, b, on: true })),
    ...away.map(([a, b]) => ({ a, b, on: false })),
  ].sort((x, y) => y.a - x.a);

  async function change(patch: Parameters<typeof api.changeLanDevice>[1], done?: string) {
    try {
      await api.changeLanDevice(d.id, patch);
      await onChanged();
      if (done) onNotice(done);
    } catch (e) {
      onNotice(`Couldn't change ${d.name}: ${errorText(e)}`);
    }
  }

  async function stop() {
    try {
      await api.removeLanDevice(d.id);
      onRemoved(d.name);
    } catch (e) {
      onNotice(`Couldn't stop watching ${d.name}: ${errorText(e)}`);
    }
  }

  return (
    <>
      <div className="hn-back">
        <button
          type="button"
          className="hn-iconbtn"
          aria-label="Back to Home network"
          onClick={onBack}
        >
          <ChevronLeftIcon size={20} />
        </button>
        <h2 className="hn-title lan-grow">{d.name}</h2>
        <button
          type="button"
          className="hn-iconbtn"
          aria-label="Rename"
          onClick={() => setRenaming(true)}
        >
          <PencilIcon size={18} />
        </button>
      </div>
      <WatchBanner watch={watch} now={now} />
      <section className="hn-card lan-pad lan-head">
        <KindIcon name={d.name} phone={d.private} />
        <div className="hn-grow">
          <div className={`lan-word ${TONE_TEXT[status.tone]}`}>{status.word}</div>
          <div className="hn-faint">{status.line}</div>
        </div>
        <div className="lan-week">
          <div className="lan-big">{pct(uptime(st, created, shareFrom, now, upTo))}</div>
          <div className="hn-faint">
            {created > shareFrom ? "since you started watching it" : "this week"}
          </div>
        </div>
      </section>
      {error && <p className="hn-error">{error}</p>}
      <h2 className="hn-h">Each day</h2>
      <section
        ref={g.ref}
        className="hn-card lan-pad lan-days lan-zoom"
        onPointerDown={g.down}
        onPointerMove={g.move}
        onPointerUp={(e) => g.up(e, false)}
        onPointerCancel={(e) => g.up(e, true)}
        onPointerLeave={g.leave}
        onLostPointerCapture={g.leave}
        onClickCapture={g.clickCapture}
      >
        <div className="lan-dayrow lan-dayaxis">
          <span />
          <div ref={axis}>
            <AxisTicks
              from={top.from}
              to={top.to}
              now={now}
              showNow={false}
              stepMin={tickStep(top.to - top.from) ?? 360}
            />
          </div>
          <span />
        </div>
        {days.map((x) => (
          <button
            key={x.k}
            type="button"
            className="lan-dayrow"
            aria-pressed={x.k === sel}
            onClick={() => setSel(x.k)}
          >
            <span className="lan-dn">{dayLabel(x.ago, x.start)}</span>
            <Strip
              st={st}
              created={created}
              from={x.from}
              to={x.to}
              now={now}
              height={14}
              missedFrom={x.ago === 0 ? status.missedFrom : null}
              unknownFrom={x.ago === 0 ? gone : null}
            />
            <DayShare t={watchedTime(st, created, x.from, x.to, upTo)} />
          </button>
        ))}
        {win !== null && (
          <div className="lan-dayrow lan-dayaxis">
            <span />
            <div className="lan-ends">
              <span>{clock(top.from)}</span>
              <button type="button" className="lan-back" onClick={() => setWin(null)}>
                Back to now
              </button>
              <span>{clock(top.to)}</span>
            </div>
            <span />
          </div>
        )}
        <p className="lan-hint">
          {win === null
            ? "Each day midnight to midnight; the share it answered on the right, the time offline under it."
            : `Each day ${clock(top.from)} to ${clock(top.to)}; the share it answered then on the right, the time offline under it.`}
          {created > (days[DAY_LANES - 1]?.from ?? top.from)
            ? " A day you started watching it on counts from then."
            : ""}{" "}
          Tap a day; pinch or drag to zoom every day together.
        </p>
      </section>
      <div className="lan-hrow">
        <h2 className="hn-h">{dayName(dayAgo, dayStart)}</h2>
        <span className="hn-faint lan-daytotal">
          {dur(total)} online
          {dayTime && dayTime.offline >= MINUTE ? ` · ${dur(dayTime.offline)} offline` : ""}
        </span>
      </div>
      <section className="hn-card lan-list">
        {rows.length ? (
          rows.map((r) =>
            r.on ? (
              <div key={`on-${r.a}`} className="lan-away">
                <Dot tone="ok" />
                {clock(r.a)} →{" "}
                {r.b === now && d.online ? <span className="lan-ok">now</span> : clock(r.b)}
                <span className="lan-onw">online</span>
                <span className="lan-d">{dur(r.b - r.a)}</span>
              </div>
            ) : (
              <div key={`off-${r.a}`} className="lan-away lan-gap">
                <Dot tone="bad" />
                <span>
                  {clock(r.a)} → {r.b === upTo && upTo === now ? "now" : clock(r.b)}
                </span>
                <span className="lan-gapw">offline</span>
                <span className="lan-d">{dur(r.b - r.a)}</span>
              </div>
            ),
          )
        ) : (
          <p className="hn-empty">Not online that day.</p>
        )}
      </section>
      <h2 className="hn-h">Settings</h2>
      <section className="hn-card lan-list">
        <div className="lan-setcol">
          <div className="lan-setcol-head">
            <span className="lan-t">Wait before offline</span>
            <span className="hn-faint">checked every 30 s</span>
          </div>
          <WaitPick
            seconds={d.offline_after_s}
            onPick={(s) => void change({ offline_after_s: s }, `${d.name} waits ${s / 60} min`)}
          />
          <p className="lan-hint">
            {waitHint(phone)} Offline is counted from when it was last seen.
          </p>
        </div>
        <SwitchRow
          title="Left the Wi-Fi"
          sub={d.notify_offline ? "A push to this phone" : "No push · history is still kept"}
          checked={d.notify_offline}
          onChange={(on) => void change({ notify_offline: on })}
        />
        <SwitchRow
          title="Back on the Wi-Fi"
          sub={d.notify_online ? "A push to this phone" : "No push · history is still kept"}
          checked={d.notify_online}
          onChange={(on) => void change({ notify_online: on })}
        />
        <button type="button" className="hn-row" onClick={() => setRenaming(true)}>
          <span className="hn-main">
            <span className="lan-t">Name</span>
            <span className="hn-s">{d.name}</span>
          </span>
          <PencilIcon size={18} />
        </button>
        {tasks.map((t) => (
          <button
            key={t.id}
            type="button"
            className="hn-row"
            disabled={!onOpenTask}
            onClick={() => onOpenTask?.(t.id)}
          >
            <span className="hn-main">
              <span className="lan-t">{t.name}</span>
              <span className="hn-s">
                Task · when it{" "}
                {t.device_transition === "online" ? "comes back online" : "goes offline"}
              </span>
            </span>
            <ChevronRightIcon size={18} />
          </button>
        ))}
        <div className="lan-setcol">
          <span className="hn-faint hn-mono">
            {d.mac}
            {d.private ? " · private address" : ""}
            {d.last_ip ? ` · last at ${d.last_ip}` : ""}
          </span>
        </div>
      </section>
      <ConfirmButton
        confirmLabel="Tap again: stop and delete its history"
        onConfirm={() => void stop()}
      >
        Stop watching
      </ConfirmButton>
      <p className="lan-hint lan-center">
        Stops checking it and deletes its history
        {tasks.length
          ? `. ${tasks.length === 1 ? "Its task stays" : `Its ${tasks.length} tasks stay`}, but won't run until you give ${tasks.length === 1 ? "it" : "them"} another device`
          : ""}
        .
      </p>
      {renaming && (
        <RenameSheet
          current={d.name}
          onClose={() => setRenaming(false)}
          onSave={async (name) => {
            await api.changeLanDevice(d.id, { name });
            setRenaming(false);
            await onChanged();
            onNotice("Renamed");
          }}
        />
      )}
    </>
  );
}

function RenameSheet({
  current,
  onClose,
  onSave,
}: {
  current: string;
  onClose: () => void;
  onSave: (name: string) => Promise<void>;
}) {
  const [value, setValue] = useState(current);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const trimmed = value.trim();
  return (
    <Sheet title="Name this device" onClose={onClose}>
      <div className="hn-sheet">
        <input
          className="hn-input"
          aria-label="Device name"
          value={value}
          maxLength={60}
          onChange={(e) => setValue(e.target.value)}
        />
        <p className="lan-hint">The name is what tasks, pushes and Jerv call it.</p>
        {error && <p className="hn-error">{error}</p>}
        <div className="hn-acts">
          <button
            type="button"
            className="hn-btn primary"
            disabled={!trimmed || busy}
            onClick={() => {
              setBusy(true);
              onSave(trimmed).catch((e: unknown) => {
                setError(errorText(e));
                setBusy(false);
              });
            }}
          >
            Save
          </button>
          <button type="button" className="hn-btn" onClick={onClose}>
            Cancel
          </button>
        </div>
      </div>
    </Sheet>
  );
}

/** A device picked from the sweep or typed by hand, to be named and watched. */
interface Pick {
  mac: string;
  ip: string | null;
  hostname: string | null;
  private: boolean;
}

/** Watch a device: who is on the Wi-Fi now, or a MAC typed by hand; then its name, wait and
 *  push. The sweep's answer lives only in this sheet. */
export function WatchSheet({
  names,
  onClose,
  onAdded,
}: {
  /** The watched devices' names by id, for the rows that already are one. */
  names: Record<string, string>;
  onClose: () => void;
  onAdded: (d: LanDevice) => void;
}) {
  const [tab, setTab] = useState<"net" | "mac">("net");
  const [pick, setPick] = useState<Pick | null>(null);
  const [found, setFound] = useState<LanDiscovery | null>(null);
  const [looking, setLooking] = useState(false);
  const [lookError, setLookError] = useState("");
  const [mac, setMac] = useState("");
  const [macError, setMacError] = useState(false);
  const asked = useRef(0);

  const look = useCallback(async () => {
    const mine = ++asked.current;
    setLooking(true);
    setLookError("");
    try {
      const r = await api.discoverLanDevices();
      if (mine === asked.current) setFound(r);
    } catch (e) {
      if (mine === asked.current) setLookError(errorText(e));
    } finally {
      if (mine === asked.current) setLooking(false);
    }
  }, []);

  // Once per sheet: StrictMode's second mount would start a second sweep, which waits behind
  // the first on the sidecar and doubles what the picker waits for.
  const looked = useRef(false);
  useEffect(() => {
    if (looked.current) return;
    looked.current = true;
    void look();
  }, [look]);

  if (pick) {
    return (
      <NameStep pick={pick} onClose={onClose} onBack={() => setPick(null)} onAdded={onAdded} />
    );
  }

  function typed() {
    const m = normalMac(mac.trim());
    if (m === null) {
      setMacError(true);
      return;
    }
    setMacError(false);
    setPick({ mac: m, ip: null, hostname: null, private: privateMac(m) });
  }

  return (
    <Sheet title="Watch a device" onClose={onClose}>
      <div className="hn-sheet">
        <div className="seg-row lan-tabs" role="tablist" aria-label="How to find it">
          {(
            [
              ["net", "On the network now"],
              ["mac", "Type a MAC"],
            ] as const
          ).map(([k, label]) => (
            <button
              key={k}
              type="button"
              role="tab"
              aria-selected={tab === k}
              className={`seg${tab === k ? " seg-on" : ""}`}
              onClick={() => setTab(k)}
            >
              {label}
            </button>
          ))}
        </div>
        {tab === "net" ? (
          <>
            <div className="lan-hrow">
              <span className="hn-faint">
                {looking ? "Looking…" : found ? `${found.devices.length} answered` : ""}
              </span>
              <button
                type="button"
                className="lan-link"
                disabled={looking}
                onClick={() => void look()}
              >
                <RefreshIcon size={16} />
                Look again
              </button>
            </div>
            {lookError && <p className="hn-error">{lookError}</p>}
            <section className="hn-card lan-list">
              {looking ? (
                <p className="hn-empty">Asking every address on the Wi-Fi… about 10 s</p>
              ) : found ? (
                <NetworkRows found={found} names={names} onPick={setPick} />
              ) : (
                <p className="hn-empty">Nothing to show. Type its MAC instead.</p>
              )}
            </section>
            <p className="lan-hint">
              Its address and, when the device gave one, its hostname.{" "}
              <span className="lan-steel">Private address</span>: a randomized MAC, most often a
              phone or tablet. A phone asleep or away may be missing: type its MAC instead. Nothing
              about this list is kept.
            </p>
          </>
        ) : (
          <section className="hn-card lan-pad lan-col">
            <label className="lan-field">
              <span>Wi-Fi address (MAC)</span>
              <input
                className="hn-input hn-mono"
                value={mac}
                placeholder="aa:bb:cc:dd:ee:ff"
                autoCapitalize="off"
                autoCorrect="off"
                spellCheck={false}
                onChange={(e) => setMac(e.target.value)}
              />
            </label>
            {macError && (
              <p className="hn-error">
                That isn't a MAC. It is six pairs of 0-9 and a-f, like aa:bb:cc:00:00:20.
              </p>
            )}
            <p className="lan-hint">
              For a phone that's asleep or away: its Wi-Fi settings for this network show the
              address it uses here (on a Pixel, the network's details, under Privacy).
            </p>
            <button type="button" className="hn-btn primary" onClick={typed}>
              Next
            </button>
          </section>
        )}
      </div>
    </Sheet>
  );
}

function NetworkRows({
  found,
  names,
  onPick,
}: {
  found: LanDiscovery;
  names: Record<string, string>;
  onPick: (p: Pick) => void;
}) {
  const rows: ReactNode[] = [];
  if (found.address) {
    rows.push(
      <div key="box" className="hn-row lan-off">
        <span className="hn-main">
          <span className="hn-t">This box</span>
          <span className="hn-s hn-mono">{found.address}</span>
        </span>
      </div>,
    );
  }
  for (const n of found.devices) {
    const router = n.ip === found.gateway;
    const fixed = router || n.watched !== null;
    const title = router
      ? "The router"
      : n.watched !== null
        ? (names[n.watched] ?? "Watched")
        : (n.hostname ?? n.ip);
    const sub = [
      n.hostname && title !== n.hostname ? n.hostname : null,
      n.hostname || fixed ? n.ip : "no hostname",
    ]
      .filter(Boolean)
      .join(" · ");
    const bare = !n.hostname && !fixed;
    rows.push(
      <button
        key={n.mac}
        type="button"
        className={`hn-row${fixed ? " lan-off" : ""}`}
        disabled={fixed}
        onClick={() =>
          onPick({
            mac: n.mac,
            ip: n.ip,
            hostname: n.hostname,
            private: n.private,
          })
        }
      >
        <span className="hn-main">
          <span className={`hn-t${bare ? " hn-mono" : ""}`}>{title}</span>
          <span className="hn-s hn-mono">{sub}</span>
        </span>
        {n.private && <span className="hn-pill steel">private address</span>}
        {n.watched !== null ? (
          <span className="hn-pill ok">watching</span>
        ) : (
          !router && <PlusIcon size={18} />
        )}
      </button>,
    );
  }
  if (!found.devices.length)
    rows.push(
      <p key="none" className="hn-empty">
        Nobody answered.
      </p>,
    );
  return <>{rows}</>;
}

function NameStep({
  pick,
  onClose,
  onBack,
  onAdded,
}: {
  pick: Pick;
  onClose: () => void;
  onBack: () => void;
  onAdded: (d: LanDevice) => void;
}) {
  const phone = pick.private;
  const [name, setName] = useState("");
  const [wait, setWait] = useState((phone ? 5 : 1) * 60);
  // Both ways on, as the box adds a device; either can be turned off here or later.
  const [pushOffline, setPushOffline] = useState(true);
  const [pushOnline, setPushOnline] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const trimmed = name.trim();

  async function watch() {
    if (!trimmed) {
      setError("Give it a name first.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      onAdded(
        await api.addLanDevice({
          name: trimmed,
          mac: pick.mac,
          offline_after_s: wait,
          notify_offline: pushOffline,
          notify_online: pushOnline,
        }),
      );
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
    }
  }

  return (
    <Sheet title="Watch this device" onClose={onClose}>
      <div className="hn-sheet">
        <p className="hn-faint hn-mono">
          {pick.ip ?? "typed by hand"}
          {pick.hostname ? ` · ${pick.hostname}` : ""} · {pick.mac}
          {pick.private ? " · private address" : ""}
        </p>
        <label className="lan-field">
          <span>Name</span>
          <input
            className="hn-input"
            value={name}
            maxLength={60}
            placeholder={phone ? "Quorra's tablet" : (pick.hostname ?? "Kitchen speaker")}
            onChange={(e) => setName(e.target.value)}
          />
        </label>
        <div className="lan-field">
          <span>Wait before offline</span>
          <WaitPick seconds={wait} onPick={setWait} />
          <p className="lan-hint">
            {phone
              ? "A private address is most often a phone or tablet, which can miss a check while asleep."
              : "Most always-on devices answer every check, so a minute is enough."}
          </p>
        </div>
        <SwitchRow
          title="Left the Wi-Fi"
          sub={pushOffline ? "A push to this phone" : "No push"}
          checked={pushOffline}
          onChange={setPushOffline}
        />
        <SwitchRow
          title="Back on the Wi-Fi"
          sub={pushOnline ? "A push to this phone" : "No push"}
          checked={pushOnline}
          onChange={setPushOnline}
        />
        {error && <p className="hn-error">{error}</p>}
        <div className="hn-acts">
          <button
            type="button"
            className="hn-btn primary"
            disabled={busy}
            onClick={() => void watch()}
          >
            Start watching
          </button>
          <button type="button" className="hn-btn" onClick={onBack}>
            Back
          </button>
        </div>
        <p className="lan-hint">
          Its history starts now. Nothing is kept about the devices you don't pick.
        </p>
      </div>
    </Sheet>
  );
}
