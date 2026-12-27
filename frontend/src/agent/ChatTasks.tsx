// The chat panel's Tasks tab (docs/plans/WIDGETS_PLAN.md §7, W4; owner's pick: layout A of
// docs/mocks/widgets/tasks-tab.html; its watch rows are Rows A of watch-layouts.html): everything
// this chat runs on its own, grouped. Watching is one card per watch like its receipt in the chat
// (title, cadence, what it watches, its newest news, a labeled time bar, Pause or Resume and a
// tap-twice Stop), and a tap on it opens the chat at the turn that set it; Upcoming is the chat's
// future tasks with Cancel; Widgets lists only the widgets no watch runs (a watched one shows once,
// as its watch), each picture with Run (one run, no Dave turn) and its controls in the card's own
// bottom sheet. Every action goes through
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
import { LibrarySheet } from "./WidgetLibrary";
import { loadLiveWidget, putLiveWidget, runLiveWidget } from "./views/liveWidget";
import {
  type WatchLike,
  cadencePill,
  clockOf,
  leftFraction,
  newsLine,
  timeLeft,
  useMinute,
  watchTitle,
  watchTone,
} from "./watchWords";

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
  /** A Dave chat, the only kind that holds widgets (and so can add one from the library). */
  jerv: boolean;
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
    jerv,
    reload,
  };
}

function clock(at: Date): string {
  return at.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

/** What a watch row needs: the chat's own rows and the box's list both carry it. */
export type RowWatch = WatchLike & {
  id: string;
  session_id: string;
  widget_id?: string | undefined;
  push_when?: string | undefined;
};

function why(err: unknown): string {
  return err instanceof ApiError ? err.message : "Couldn’t reach the box. Try again.";
}

/** One watch as a small copy of its in-chat card (Rows A of watch-layouts.html, the owner's
 *  pick): what it watches, its newest news, a labeled bar of its time, and Pause or Resume with
 *  a tap-twice Stop. A tap anywhere but the buttons opens the chat at the turn that set it. */
export function WatchRow<W extends RowWatch>({
  watch,
  onChanged,
  onJump,
  chatTitle,
}: {
  watch: W;
  onChanged: () => void;
  onJump?: ((watch: W) => void) | undefined;
  /** Its chat's title, where the rows come from every chat (the Tasks page). */
  chatTitle?: string | undefined;
}): ReactNode {
  const [busy, setBusy] = useState(false);
  const [armed, setArmed] = useState(false);
  const [error, setError] = useState("");
  const now = useMinute();
  useEffect(() => {
    if (!armed) return;
    const t = window.setTimeout(() => setArmed(false), ARM_MS);
    return () => window.clearTimeout(t);
  }, [armed]);
  const canSwitch = watch.state === "watching" || watch.state === "paused";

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
    if (watch.widget_id) void loadLiveWidget(watch.widget_id);
    onChanged();
  }

  const name = watchTitle(watch);
  const tone = watchTone(watch);
  const pill = cadencePill(watch);
  const news = newsLine(watch);
  const left = Math.round(leftFraction(watch, now) * 100);
  const started = clockOf(watch.started_at);
  const jump = onJump ? () => onJump(watch) : undefined;
  return (
    // biome-ignore lint/a11y/useKeyWithClickEvents: the title is the keyboard path to the jump; the card's tap is a pointer shortcut.
    <div className={`ct-wa ${watch.state}${jump ? " jumps" : ""}`} onClick={jump}>
      <div className="ct-wa-h">
        <span className={`ct-ldot ${tone}`} aria-hidden="true" />
        {jump ? (
          <button
            type="button"
            className="ct-wa-t"
            aria-label={`${name}: open the chat where you set this watch`}
            onClick={(e) => {
              e.stopPropagation();
              jump();
            }}
          >
            {name}
          </button>
        ) : (
          <b className="ct-wa-t">{name}</b>
        )}
        <span className={`ct-pill ${pill.tone}`}>{pill.text}</span>
      </div>
      {chatTitle !== undefined && (
        <div className="ct-wa-chat">in {chatTitle || "Untitled chat"}</div>
      )}
      {watch.push_when && <div className="ct-wa-c">{watch.push_when}</div>}
      <div className={`ct-wa-l ${news.tone}`}>{news.text}</div>
      {watch.state !== "asking" && (
        <>
          <div className="ct-wa-bar" aria-hidden="true">
            <i className={tone} style={{ width: `${left}%` }} />
          </div>
          <div className="ct-wa-bl">
            <span>{started ? `Started ${started}` : ""}</span>
            <span>
              {watch.state === "paused"
                ? `ends ${clockOf(watch.expires_at)}`
                : timeLeft(watch.expires_at, now)}
            </span>
          </div>
        </>
      )}
      {error && (
        <p className="pc-error" role="alert">
          {error}
        </p>
      )}
      {/* biome-ignore lint/a11y/useKeyWithClickEvents: only keeps the buttons' taps from also jumping. */}
      <div className="ct-wa-b" onClick={(e) => e.stopPropagation()}>
        {canSwitch && (
          <button
            type="button"
            className="wr-btn"
            disabled={busy}
            aria-label={`${watch.state === "paused" ? "Resume" : "Pause"} ${name}`}
            onClick={() => void act(watch.state === "paused" ? "resume" : "pause")}
          >
            {watch.state === "paused" ? "Resume" : "Pause"}
          </button>
        )}
        <button
          type="button"
          className={`wr-btn stop${armed ? " armed" : ""}`}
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
  onOpen,
}: {
  first: WidgetCardState;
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
  const name = watchTitle(state);
  return (
    <div className="ct-row">
      <button
        type="button"
        className="ct-open"
        aria-label={`Open ${name}’s controls`}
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
          <span className="ct-title">{name}</span>
          <span className="ct-sub">{sub}</span>
          {error && <span className="ct-err">{error}</span>}
        </span>
      </button>
      <div className="ct-side">
        <button
          type="button"
          className="plan-mini ct-run"
          aria-label={`Run ${name}`}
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
  onJump,
  onAdded,
}: {
  chatId: string | null;
  data: ChatTasksData;
  ask: WidgetAsk | null;
  /** Opens the chat at the turn that set a watch. */
  onJump?: ((watch: WatchState) => void) | undefined;
  /** A widget came in from the library: its card is in the chat now. */
  onAdded?: (() => void) | undefined;
}): ReactNode {
  const [open, setOpen] = useState<string | null>(null);
  const [library, setLibrary] = useState(false);
  const [added, setAdded] = useState("");
  const live = useLive(open);
  const { watches, widgets, upcoming } = data;
  const sheet =
    library && chatId ? (
      <LibrarySheet
        chatId={chatId}
        onClose={() => setLibrary(false)}
        onAdded={(title) => {
          setLibrary(false);
          setAdded(title);
          data.reload();
          onAdded?.();
        }}
      />
    ) : null;
  const fromLibrary =
    data.jerv && chatId ? (
      <div className="ct-lib">
        <button type="button" className="plan-mini ct-libbtn" onClick={() => setLibrary(true)}>
          Add from library
        </button>
        {added && <span className="ct-sub">Added {added}. Its card is in the chat.</span>}
      </div>
    ) : null;
  if (!chatId || (watches.length === 0 && upcoming.length === 0 && widgets.length === 0)) {
    return (
      <div className="panel-body">
        <div className="panel-empty">
          Nothing runs on its own here yet. When Dave sets a watch, books a future task or saves a
          widget in this chat, it shows here.
        </div>
        {fromLibrary}
        {sheet}
      </div>
    );
  }
  // A watched widget shows once, as its watch: the Widgets group is only the unwatched ones.
  const watchedIds = new Set(watches.map((w) => w.widget_id));
  const unwatched = widgets.filter((w) => !watchedIds.has(w.id));
  return (
    <WidgetAskContext.Provider value={ask}>
      <div className="panel-body cp-settings ct-tab">
        {watches.length > 0 && (
          <>
            <Header name="Watching" count={String(watches.length)} />
            <div className="ct-was">
              {watches.map((w) => (
                <WatchRow key={w.id} watch={w} onChanged={data.reload} onJump={onJump} />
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
        {unwatched.length > 0 && (
          <>
            <Header
              name={watches.length > 0 ? "Widgets not watched" : "Widgets"}
              count={
                data.widgetsMax !== null && watches.length === 0
                  ? `${widgets.length} of ${data.widgetsMax}`
                  : String(unwatched.length)
              }
            />
            <div className="cp-group">
              {unwatched.map((w) => (
                <WidgetRow key={w.id} first={w} onOpen={(id) => setOpen(id)} />
              ))}
            </div>
          </>
        )}
        {fromLibrary}
        <p className="cp-note">
          {watches.length > 0 ? "Tap a watch to jump to where you set it up in the chat. " : ""}
          Everything this chat runs on its own. The Tasks page lists watches from every chat.
        </p>
        {open !== null && live && <ControlsSheet live={live} onClose={() => setOpen(null)} />}
        {sheet}
      </div>
    </WidgetAskContext.Provider>
  );
}
