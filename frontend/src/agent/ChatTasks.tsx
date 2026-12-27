// The chat panel's Tasks tab (docs/plans/WIDGETS_PLAN.md §7, W4; owner's pick: layout A of
// docs/mocks/widgets/tasks-tab.html): everything this chat runs on its own, grouped. Watching is
// one row per watch with its cadence, end, last run, today's pushes and wakes and last error, a
// Pause switch and a tap-twice Stop; Upcoming is the chat's future tasks with Cancel (the list
// that used to sit in the Settings row's sheet); Widgets is each widget's picture with Run (one
// run, no Dave turn) and its controls in the card's own bottom sheet. Every action goes through
// the routes the receipt and the card use, so the tab, the cards and the Tasks page never
// disagree, and the server holds every rule.

import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import {
  ApiError,
  type ChatReminder,
  type WatchState,
  type WidgetCardState,
  api,
  generatedImageSmallUrl,
} from "../api/client";
import { ARM_MS, UpcomingRows, useChatFutureTasks } from "./FutureTasks";
import { ControlsSheet, type WidgetAsk, WidgetAskContext, dataTime, useLive } from "./WidgetCard";
import { loadLiveWidget, putLiveWidget, runLiveWidget } from "./views/liveWidget";

/** While a watch runs, the tab reads its rows again about this often, so the last run and
 * today's counts move while the owner looks. */
export const TASKS_POLL_MS = 30_000;

export interface ChatTasksData {
  watches: WatchState[];
  widgets: WidgetCardState[];
  /** The chat's widget cap, as the box counts it; null until read. */
  widgetsMax: number | null;
  upcoming: ChatReminder[];
  /** Watches and future tasks: what runs on its own, the tab's count. */
  count: number;
  reload: () => void;
}

/** The chat's watches, widgets and future tasks, read when the panel opens, after each turn
 * (a turn may set a watch or book a task), and every so often while a watch runs. Only a jerv
 * chat has any: no other agent saves widgets or books work. */
export function useChatTasks(
  chatId: string | null,
  agent: string | undefined,
  shown: boolean,
  busy: boolean,
): ChatTasksData {
  const jerv = agent === "jerv" && chatId !== null;
  const [got, setGot] = useState<{
    chat: string;
    watches: WatchState[];
    widgets: WidgetCardState[];
    max: number;
  } | null>(null);
  const { rows, reload: reloadUpcoming } = useChatFutureTasks(chatId ?? "", jerv);
  const [ask, setAsk] = useState(0);
  const mine = got && got.chat === chatId ? got : null;
  const watching = mine?.watches.some((w) => w.state === "watching") ?? false;
  // biome-ignore lint/correctness/useExhaustiveDependencies: busy and ask are re-read triggers
  useEffect(() => {
    if (!jerv || !shown || chatId === null) return;
    let live = true;
    const read = () =>
      Promise.all([api.chatWatches(chatId), api.chatWidgets(chatId)]).then(
        ([watches, { widgets, max }]) => {
          if (!live) return;
          for (const w of widgets) putLiveWidget(w);
          setGot({ chat: chatId, watches, widgets, max });
        },
        () => undefined,
      );
    void read();
    const every = watching ? setInterval(read, TASKS_POLL_MS) : null;
    return () => {
      live = false;
      if (every) clearInterval(every);
    };
  }, [chatId, jerv, shown, busy, ask, watching]);
  // The hook reads the list on mount itself; this is only for a turn ending (it may have booked
  // one) or the panel opening again, so the first run is skipped.
  const seen = useRef(false);
  // biome-ignore lint/correctness/useExhaustiveDependencies: busy is the re-read trigger
  useEffect(() => {
    if (!seen.current) {
      seen.current = true;
      return;
    }
    if (shown) void reloadUpcoming();
  }, [busy, shown, reloadUpcoming]);
  const watches = mine?.watches ?? [];
  const upcoming = jerv ? (rows ?? []) : [];
  const reload = useCallback(() => setAsk((n) => n + 1), []);
  return {
    watches,
    widgets: mine?.widgets ?? [],
    widgetsMax: mine?.max ?? null,
    upcoming,
    count: watches.length + upcoming.length,
    reload,
  };
}

function clock(at: Date): string {
  return at.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

/** "until 6:15 PM", or with its weekday when it ends on another day. */
function until(iso: string): string {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return iso;
  const sameDay = at.toDateString() === new Date().toDateString();
  return sameDay ? clock(at) : `${at.toLocaleDateString([], { weekday: "short" })} ${clock(at)}`;
}

function every(seconds: number): string {
  if (seconds % 60 !== 0) return `Every ${seconds} s`;
  const min = seconds / 60;
  return min === 1 ? "Every minute" : `Every ${min} min`;
}

/** The row's line: how often, until when, and when it last ran; or why it isn't running. */
export function watchRowLine(w: WatchState): string {
  if (w.state === "paused")
    return `Paused · until ${until(w.expires_at)} · tap the switch to resume`;
  if (w.state === "asking") return "Waits for your OK on its card in the chat";
  const ran = w.last_run_at ? ` · ran ${clock(new Date(w.last_run_at))}` : " · not run yet";
  return `${every(w.every_seconds)} · until ${until(w.expires_at)}${ran}`;
}

/** "1 push · 1 wake today", or that none went out. */
export function todayLine(w: WatchState): string {
  const parts: string[] = [];
  if (w.pushes_today) parts.push(`${w.pushes_today} push${w.pushes_today > 1 ? "es" : ""}`);
  if (w.wakes_today) parts.push(`${w.wakes_today} wake${w.wakes_today > 1 ? "s" : ""}`);
  return parts.length ? `${parts.join(" · ")} today` : "Nothing pushed today";
}

/** How far through its time it is, 0-100, for the bar under the row. */
function elapsed(w: WatchState, now: number): number {
  const start = w.started_at ? Date.parse(w.started_at) : Number.NaN;
  const end = Date.parse(w.expires_at);
  if (Number.isNaN(start) || Number.isNaN(end) || end <= start) return 0;
  return Math.round(Math.min(1, Math.max(0, (now - start) / (end - start))) * 100);
}

function why(err: unknown): string {
  return err instanceof ApiError ? err.message : "Couldn’t reach the box. Try again.";
}

function WatchRow({ watch, onChanged }: { watch: WatchState; onChanged: () => void }): ReactNode {
  const [busy, setBusy] = useState(false);
  const [armed, setArmed] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!armed) return;
    const t = window.setTimeout(() => setArmed(false), ARM_MS);
    return () => window.clearTimeout(t);
  }, [armed]);
  const on = watch.state === "watching";
  const canSwitch = on || watch.state === "paused";

  async function act(verb: "pause" | "resume" | "stop"): Promise<void> {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await api.changeWatch(watch.id, verb);
    } catch (err) {
      setError(why(err));
    }
    setBusy(false);
    // The widget's cards carry its watch line too.
    void loadLiveWidget(watch.widget_id);
    onChanged();
  }

  const name = watch.name || "Widget";
  return (
    <div className="ct-row">
      <div className="ct-main">
        <div className="ct-title">
          <span className={`wg-dot ${watch.state}`} aria-hidden="true" />
          {name}
        </div>
        <div className="ct-sub">{watchRowLine(watch)}</div>
        <div className={`ct-stat${watch.pushes_today || watch.wakes_today ? " amb" : ""}`}>
          {todayLine(watch)}
        </div>
        {watch.last_error && (
          <div className="ct-err">
            {watch.failing ? "Failing, still trying: " : "Last run: "}
            {watch.last_error}
          </div>
        )}
        {on && (
          <div className="ct-bar" aria-hidden="true">
            <i style={{ width: `${elapsed(watch, Date.now())}%` }} />
          </div>
        )}
        {error && (
          <p className="pc-error" role="alert">
            {error}
          </p>
        )}
      </div>
      <div className="ct-side">
        {canSwitch && (
          <button
            type="button"
            role="switch"
            aria-label={`Watch ${name}`}
            aria-checked={on}
            disabled={busy}
            className={`settings-switch${on ? " on" : ""}`}
            onClick={() => void act(on ? "pause" : "resume")}
          >
            <span className="knob" />
          </button>
        )}
        <button
          type="button"
          className={`plan-mini ct-stop${armed ? " armed" : ""}`}
          aria-label={armed ? `Tap again to stop ${name}` : `Stop ${name}`}
          disabled={busy}
          onClick={() => {
            if (!armed) {
              setArmed(true);
              return;
            }
            setArmed(false);
            void act("stop");
          }}
        >
          {armed ? "Tap again" : "Stop"}
        </button>
      </div>
    </div>
  );
}

function WidgetRow({
  first,
  watched,
  onOpen,
}: {
  first: WidgetCardState;
  watched: boolean;
  onOpen: (id: string) => void;
}): ReactNode {
  const live = useLive(first.id);
  const state = live?.state ?? first;
  const running = (live?.running ?? false) || state.running;
  const at = dataTime(state);
  const sub = !state.approved
    ? "Waits for your OK on its card"
    : running
      ? "Running…"
      : at
        ? `Data as of ${clock(at)}`
        : "Not run yet";
  const error = live?.error || state.error;
  return (
    <div className="ct-row">
      <button
        type="button"
        className="ct-open"
        aria-label={`Open ${state.name}’s controls`}
        onClick={() => onOpen(state.id)}
      >
        <span className="ct-thumb">
          {state.image_id ? (
            <img src={generatedImageSmallUrl(state.image_id, 640)} alt="" />
          ) : (
            <span className="ct-nothumb" aria-hidden="true">
              ↻
            </span>
          )}
        </span>
        <span className="ct-main">
          <span className="ct-title">{state.name}</span>
          <span className="ct-sub">
            {sub}
            {watched ? " · watched" : ""}
          </span>
          {error && <span className="ct-err">{error}</span>}
        </span>
      </button>
      <div className="ct-side">
        <button
          type="button"
          className="plan-mini ct-run"
          aria-label={`Run ${state.name}`}
          aria-busy={running}
          disabled={!state.approved || running}
          onClick={() => void runLiveWidget(state.id)}
        >
          <span aria-hidden="true">↻</span> Run
        </button>
      </div>
    </div>
  );
}

function Header({ name, count }: { name: string; count: string }): ReactNode {
  return (
    <div className="ct-hdr">
      <p className="ct-gname">{name}</p>
      <span className="ct-gcount">{count}</span>
    </div>
  );
}

/** The Tasks tab's pane. */
export function ChatTasks({
  chatId,
  data,
  ask,
}: {
  chatId: string | null;
  data: ChatTasksData;
  ask: WidgetAsk | null;
}): ReactNode {
  const [open, setOpen] = useState<string | null>(null);
  const live = useLive(open);
  const { watches, widgets, upcoming } = data;
  if (!chatId || (watches.length === 0 && upcoming.length === 0 && widgets.length === 0)) {
    return (
      <div className="panel-body">
        <div className="panel-empty">
          Nothing runs on its own here yet. When Dave sets a watch, books a future task or saves a
          widget in this chat, it shows here.
        </div>
      </div>
    );
  }
  const watchedIds = new Set(watches.map((w) => w.widget_id));
  return (
    <WidgetAskContext.Provider value={ask}>
      <div className="panel-body cp-settings ct-tab">
        {watches.length > 0 && (
          <>
            <Header name="Watching" count={String(watches.length)} />
            <div className="cp-group">
              {watches.map((w) => (
                <WatchRow key={w.id} watch={w} onChanged={data.reload} />
              ))}
            </div>
          </>
        )}
        {upcoming.length > 0 && (
          <>
            <Header name="Upcoming" count={String(upcoming.length)} />
            <div className="cp-group">
              <UpcomingRows chatId={chatId} rows={upcoming} />
            </div>
          </>
        )}
        {widgets.length > 0 && (
          <>
            <Header
              name="Widgets"
              count={
                data.widgetsMax !== null
                  ? `${widgets.length} of ${data.widgetsMax}`
                  : String(widgets.length)
              }
            />
            <div className="cp-group">
              {widgets.map((w) => (
                <WidgetRow
                  key={w.id}
                  first={w}
                  watched={watchedIds.has(w.id)}
                  onOpen={(id) => setOpen(id)}
                />
              ))}
            </div>
          </>
        )}
        <p className="cp-note">
          Everything this chat runs on its own. The Tasks page lists watches from every chat.
        </p>
        {open !== null && live && <ControlsSheet live={live} onClose={() => setOpen(null)} />}
      </div>
    </WidgetAskContext.Provider>
  );
}
