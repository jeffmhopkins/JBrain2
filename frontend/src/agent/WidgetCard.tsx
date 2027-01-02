// The widget card (docs/plans/WIDGETS_PLAN.md §5, §5b; owner's picks: card B,
// docs/mocks/widgets/card-b-corner.png and card-stale.png, and controls C, controls-c-sheet.png).
// The picture a widget run drew, with a time chip at its bottom-right that is also its refresh,
// and, when the widget declares controls, a Controls chip that opens them in a bottom sheet. The
// chips sit in one row under the picture with the watch line between them, card B's corner kept
// but off the picture, so they never cover what it shows (owner, 2026-12-27); on a narrow phone
// the watch line gives way with an ellipsis and the chips keep their size. A failed run says so in one plain
// line, with the error behind *Details*. Every
// card of a widget shows its newest run (liveWidget.ts), so an old turn's card is never a stale
// copy pretending to be current. The server holds every rule: values are checked there, and the
// Ask Dave message is the one it filled. A card on screen pings the box (`viewed`) so a watch
// run draws its picture while someone is looking (§5, W3), and a watched card shows its watch
// line and goes stale after twice the watch's cadence.

import {
  type ReactNode,
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import {
  type WidgetCardState,
  type WidgetControl,
  type WidgetValue,
  type WidgetWatchLine,
  api,
  generatedImageSmallUrl,
  generatedImageUrl,
} from "../api/client";
import { PickOne } from "../components/PickOne";
import { Sheet } from "../components/Sheet";
import { RefreshIcon } from "../components/icons";
import { HelperTab, ScheduleRow, helperChip, helperFailed } from "./WidgetHelperTab";
import { OpenChatContext } from "./openChat";
import { Lightbox } from "./views/Lightbox";
import {
  type LiveWidget,
  VIEW_PING_MS,
  changeLiveWidget,
  getLiveWidget,
  loadLiveWidget,
  refreshLiveWidget,
  runLiveWidget,
  seedLiveWidget,
  setLiveValues,
  subscribeLiveWidgets,
  viewedLiveWidget,
} from "./views/liveWidget";
import type { ViewProps } from "./views/registry";
import { watchTitle } from "./watchWords";

/** Posts an Ask Dave message into this chat as the owner's, marked so the turn it starts counts
 * as having read outside text (`widget_ask`). Resolves false when the chat refused it (busy). */
export type WidgetAsk = (text: string, widgetId: string) => Promise<boolean>;
export const WidgetAskContext = createContext<WidgetAsk | null>(null);

/** Starts the owner's *Ask Dave to fix it* turn for a failed widget, by its slug: the box writes
 * the words from the widget's own failure. Absent, a failed card offers no fix. */
export type WidgetFix = (name: string) => Promise<boolean>;
export const WidgetFixContext = createContext<WidgetFix | null>(null);

/** With no watch, a card older than this reads as stale (§5); a watched one, after twice its
 * cadence. */
export const STALE_MS = 15 * 60_000;

function staleAfter(watch: WidgetWatchLine | null | undefined): number {
  return watch && watch.state === "watching" ? 2 * watch.every_seconds * 1000 : STALE_MS;
}

function cadence(seconds: number): string {
  if (seconds % 60 !== 0) return `${seconds} s`;
  const min = seconds / 60;
  return min === 1 ? "minute" : `${min} min`;
}

/** "Watching every 2 min until 6:15 PM · 1 push, 1 wake today", or the paused/asking line. */
export function watchLine(watch: WidgetWatchLine): string {
  const until = clock(new Date(watch.expires_at));
  if (watch.state === "paused") return `Watch paused · until ${until}`;
  if (watch.state === "asking")
    return `Watch waits for your OK · every ${cadence(watch.every_seconds)}`;
  const counts: string[] = [];
  if (watch.pushes_today)
    counts.push(`${watch.pushes_today} push${watch.pushes_today > 1 ? "es" : ""}`);
  if (watch.wakes_today)
    counts.push(`${watch.wakes_today} wake${watch.wakes_today > 1 ? "s" : ""}`);
  const tail = counts.length ? ` · ${counts.join(", ")} today` : "";
  return `Watching every ${cadence(watch.every_seconds)} until ${until}${tail}`;
}

/** Ping the box while the card is on screen, so a watch run draws its picture (§5), and while
 * it is watched fetch the card again on the watch's cadence, so the new picture shows as it
 * lands rather than on the next ping. A hidden tab (screen off, another app) is not seen.
 * Without IntersectionObserver (an old browser, the tests' DOM) the card never pings, and a
 * watch run draws on the next tap instead. */
function useSeen(
  id: string | null,
  ready: boolean,
  everyMs: number | null,
): (el: HTMLDivElement | null) => void {
  const node = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    if (!id || !ready || typeof IntersectionObserver === "undefined" || !node.current) return;
    let visible = false;
    const looking = () => visible && document.visibilityState !== "hidden";
    const ping = () => {
      if (looking()) void viewedLiveWidget(id);
    };
    const seen = new IntersectionObserver((entries) => {
      visible = entries.some((e) => e.isIntersecting);
      ping();
    });
    seen.observe(node.current);
    const t = window.setInterval(ping, VIEW_PING_MS);
    const fresh =
      everyMs !== null
        ? window.setInterval(() => {
            if (looking()) void loadLiveWidget(id);
          }, everyMs)
        : undefined;
    document.addEventListener("visibilitychange", ping);
    return () => {
      seen.disconnect();
      window.clearInterval(t);
      if (fresh !== undefined) window.clearInterval(fresh);
      document.removeEventListener("visibilitychange", ping);
    };
  }, [id, ready, everyMs]);
  return (el) => {
    node.current = el;
  };
}
const TICK_MS = 30_000;
/** How often a card asks again while the box says a run it didn't start is going. */
export const POLL_MS = 2_000;

/** A time the chip can show: an ISO stamp from the feed, else when the box fetched it, else
 * when it last ran (a widget with no sources), so every card can go stale. */
export function dataTime(state: WidgetCardState): Date | null {
  for (const raw of [state.as_of, state.fetched_at, state.ran_at]) {
    if (raw && /^\d{4}-\d{2}-\d{2}T/.test(raw)) {
      const at = new Date(raw);
      if (!Number.isNaN(at.getTime())) return at;
    }
  }
  return null;
}

/** When the picture still shown was made: its data's own time, else when its run succeeded.
 * Never `ran_at`, which after a failure is the failed run's time. */
export function goodTime(state: WidgetCardState): Date | null {
  for (const raw of [state.as_of, state.fetched_at, state.ok_at]) {
    if (raw && /^\d{4}-\d{2}-\d{2}T/.test(raw)) {
      const at = new Date(raw);
      if (!Number.isNaN(at.getTime())) return at;
    }
  }
  return null;
}

function clock(at: Date): string {
  return at.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

function seed(data: Record<string, unknown>): WidgetCardState | null {
  const str = (v: unknown): string | null => (typeof v === "string" && v ? v : null);
  const id = str(data.widget_id);
  if (!id) return null;
  return {
    id,
    session_id: str(data.session_id) ?? "",
    name: str(data.name) ?? "widget",
    title: str(data.title) ?? "",
    approved: true,
    running: false,
    image_id: str(data.image_id),
    as_of: str(data.as_of),
    fetched_at: str(data.fetched_at),
    ran_at: str(data.ran_at),
    ok_at: null,
    error: str(data.error),
    // The controls themselves come with the live state, a moment after the card mounts.
    controls: [],
    values: {},
    ask: null,
  };
}

function useNow(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now()), TICK_MS);
    return () => window.clearInterval(t);
  }, []);
  return now;
}

export function useLive(id: string | null): LiveWidget | undefined {
  return useSyncExternalStore(subscribeLiveWidgets, () => (id ? getLiveWidget(id) : undefined));
}

/** What a failed run says on the card: a plain line, and the error itself behind Details. With
 * a good picture still shown, the line says how old it is. */
export function FailedLine({ error, shownAt }: { error: string; shownAt: Date | null }): ReactNode {
  const [open, setOpen] = useState(false);
  const line = shownAt
    ? `This version didn’t run. Showing the last good picture, from ${clock(shownAt)}.`
    : "The widget didn’t run.";
  return (
    <div className="wg-err" role="alert">
      <p className="wg-err-line">
        {line}{" "}
        <button
          type="button"
          className="wg-err-more"
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
        >
          {open ? "Hide details" : "Details"}
        </button>
      </p>
      {open && <pre className="wg-err-text">{error}</pre>}
    </div>
  );
}

/** jerv's `widget_card` view. */
export function WidgetCardView({ data }: ViewProps): ReactNode {
  const first = seed(data);
  const id = first?.id ?? null;
  if (first && id) seedLiveWidget(id, first);
  useEffect(() => {
    if (id) void loadLiveWidget(id);
  }, [id]);
  const live = useLive(id);
  const now = useNow();
  // A run another tab or Dave started: ask again until it lands, so this card swaps too.
  // A helper researching reads the same way: its result lands on the card when it ends.
  const elsewhere =
    (live?.state.running === true && !live.running) || live?.state.helper?.running === true;
  useEffect(() => {
    if (!id || !elsewhere) return;
    const t = window.setInterval(() => void loadLiveWidget(id), POLL_MS);
    return () => window.clearInterval(t);
  }, [id, elsewhere]);
  const [sheet, setSheet] = useState<SheetTab | null>(null);
  const [zoom, setZoom] = useState(false);
  const [big, setBig] = useState(false);
  const fix = useContext(WidgetFixContext);
  const chat = useContext(OpenChatContext);
  const watching = live?.state.watch?.state === "watching";
  const everyMs =
    watching && live ? Math.max(60, live.state.watch?.every_seconds ?? 0) * 1000 : null;
  const seenRef = useSeen(id, live !== undefined, everyMs);
  if (!id || !live) return null;
  const { state } = live;
  const at = dataTime(state);
  const stale = at !== null && now - at.getTime() > staleAfter(state.watch);
  const running = live.running || state.running;
  const refresh = () => void refreshLiveWidget(id);
  // While the helper researches, its chat streams its steps and thinking as the model writes
  // them: the card offers it in one tap, not only from the Helper tab (owner, 2027-01-02).
  // A fixed helper runs the box's own searches, no model: nothing streams, so no link.
  const helperChat =
    state.helper?.running && state.helper.mode === "agent" ? state.helper.session_id : null;
  const watchLive = helperChat && chat ? () => chat.open(helperChat) : null;
  const time = at ? clock(at) : "now";
  const chipText = running ? "…" : stale ? "stale" : time;
  // A refused tap is the box's own words; a failed run is the code's, shown behind Details.
  const refused = live.error;
  const failed = refused ? null : state.error;
  const shown = watchTitle(state);
  const alt = `${shown}, data as of ${time}`;
  return (
    <div className={`wg-card${stale ? " stale" : ""}`} ref={seenRef}>
      <div className="wg-pic">
        {state.image_id ? (
          <button
            type="button"
            className="wg-open"
            aria-label={`Open ${shown}`}
            onClick={() => setZoom(true)}
          >
            <img src={generatedImageSmallUrl(state.image_id, 1280)} alt={alt} />
          </button>
        ) : (
          <div className="wg-none">No picture yet</div>
        )}
      </div>
      <div className="wg-bar">
        {state.controls.length > 0 && (
          <button type="button" className="wg-chip" onClick={() => setSheet("controls")}>
            <span aria-hidden="true">⚙</span> Controls
          </button>
        )}
        {state.helper && (
          <button
            type="button"
            className={`wg-chip wg-hchip${state.helper.running ? " busy" : state.helper.stale ? " stale" : ""}`}
            aria-label={`Its research helper: ${helperChip(state.helper)}`}
            onClick={() => setSheet("helper")}
          >
            {state.helper.running && <span className="wg-hdot" aria-hidden="true" />}
            {helperChip(state.helper)}
          </button>
        )}
        {state.watch && (
          <p className="wg-watch" title={watchLine(state.watch)}>
            <span className={`wg-dot ${state.watch.state}`} aria-hidden="true" />
            <span className="wg-watch-text">{watchLine(state.watch)}</span>
          </p>
        )}
        <button
          type="button"
          className={`wg-chip wg-time${stale && !running ? " stale" : ""}${running ? " wg-busy" : ""}`}
          aria-label={
            running
              ? `Refreshing ${shown}`
              : `Refresh ${shown}, data as of ${time}${stale ? ", stale" : ""}`
          }
          aria-busy={running}
          onClick={refresh}
        >
          <RefreshIcon size={15} /> {chipText}
        </button>
      </div>
      {stale && at && <p className="wg-foot">Stale · data as of {time}</p>}
      {watchLive && (
        <p className="wg-foot wg-hlive">
          <span className="wg-hdot" aria-hidden="true" /> Researching now ·{" "}
          <button type="button" className="wg-fix-btn" onClick={watchLive}>
            Watch it live
          </button>
        </p>
      )}
      {live.note && !state.helper?.running && (
        <p className="wg-foot">Research not rerun: {live.note}.</p>
      )}
      {state.helper?.error && !state.helper.running && (
        <p className="wg-foot wg-hfail">{helperFailed(state.helper)}</p>
      )}
      {failed && <FailedLine error={failed} shownAt={state.image_id ? goodTime(state) : null} />}
      {failed && fix && !running && (
        <p className="wg-foot wg-fix">
          <button type="button" className="wg-fix-btn" onClick={() => void fix(state.name)}>
            Ask Dave to fix it
          </button>
        </p>
      )}
      {state.big_view_id && (
        <p className="wg-foot wg-big">
          <button type="button" className="wg-fix-btn" onClick={() => setBig(true)}>
            Open the big view
          </button>
        </p>
      )}
      {state.undo_at && !running && (
        <p className="wg-foot wg-undo">
          Dave changed the code ·{" "}
          <button
            type="button"
            className="wg-fix-btn"
            onClick={() =>
              void changeLiveWidget(id, () => api.undoWidgetCode(id)).then(
                (ok) => ok && void runLiveWidget(id),
              )
            }
          >
            Undo
          </button>
        </p>
      )}
      {refused && (
        <p className="wg-err" role="alert">
          {refused}
        </p>
      )}
      {sheet && <ControlsSheet live={live} tab={sheet} onClose={() => setSheet(null)} />}
      {zoom && state.image_id && (
        <Lightbox
          src={generatedImageUrl(state.image_id)}
          alt={alt}
          onClose={() => setZoom(false)}
        />
      )}
      {big && state.big_view_id && (
        <Lightbox
          src={generatedImageUrl(state.big_view_id)}
          alt={`${shown}, the big view`}
          onClose={() => setBig(false)}
        />
      )}
    </div>
  );
}

type Input = Extract<WidgetControl, { name: string }>;

function isInput(c: WidgetControl): c is Input {
  return c.type !== "button" && c.type !== "ask";
}

function shownNumber(value: number, unit: string): string {
  return unit ? `${value} ${unit}` : String(value);
}

function NumberRow({
  control,
  value,
  onChange,
}: {
  control: Extract<WidgetControl, { type: "number" }>;
  value: number;
  onChange: (v: number) => void;
}): ReactNode {
  // Stepped from the minimum, so a float step never drifts off the grid the server checks.
  const at = (n: number): number => Number((control.min + n * control.step).toFixed(6));
  const n = Math.round((value - control.min) / control.step);
  const last = Math.floor((control.max - control.min) / control.step + 1e-9);
  return (
    <span className="wg-step">
      <button
        type="button"
        aria-label={`Less ${control.label}`}
        disabled={n <= 0}
        onClick={() => onChange(at(Math.max(0, n - 1)))}
      >
        −
      </button>
      <output aria-label={control.label}>{shownNumber(value, control.unit)}</output>
      <button
        type="button"
        aria-label={`More ${control.label}`}
        disabled={n >= last}
        onClick={() => onChange(at(Math.min(last, n + 1)))}
      >
        ＋
      </button>
    </span>
  );
}

function InputRow({
  control,
  value,
  onChange,
}: {
  control: Input;
  value: WidgetValue;
  onChange: (v: WidgetValue) => void;
}): ReactNode {
  if (control.type === "number")
    return (
      <div className="wg-row">
        <span className="wg-lab">{control.label}</span>
        <NumberRow control={control} value={Number(value)} onChange={onChange} />
      </div>
    );
  if (control.type === "choice")
    return (
      <div className="wg-row wg-pick">
        <span className="wg-lab">{control.label}</span>
        <PickOne
          label={control.label}
          options={control.options.map((o) => ({ key: o, label: o }))}
          value={typeof value === "string" ? value : null}
          onPick={onChange}
        />
      </div>
    );
  if (control.type === "toggle")
    return (
      <div className="wg-row">
        <span className="wg-lab">{control.label}</span>
        <button
          type="button"
          role="switch"
          aria-label={control.label}
          aria-checked={value === true}
          className={`settings-switch${value === true ? " on" : ""}`}
          onClick={() => onChange(value !== true)}
        >
          <span className="knob" />
        </button>
      </div>
    );
  return (
    <label className="wg-row wg-text">
      <span className="wg-lab">{control.label}</span>
      <input
        type="text"
        maxLength={60}
        value={String(value)}
        onChange={(e) => onChange(e.target.value)}
      />
    </label>
  );
}

function changed(
  draft: Record<string, WidgetValue>,
  saved: Record<string, WidgetValue>,
): Record<string, WidgetValue> {
  return Object.fromEntries(Object.entries(draft).filter(([k, v]) => saved[k] !== v));
}

/** Controls C: the inputs and buttons in a bottom sheet. A button press stores the values that
 * changed, then runs the widget with its action; Ask Dave stores them, then shows the message
 * the server filled, word for word, before anything posts. */
export type SheetTab = "controls" | "helper";

export function ControlsSheet({
  live,
  onClose,
  tab: first = "controls",
  onOpen,
}: {
  live: LiveWidget;
  onClose: () => void;
  tab?: SheetTab;
  /** Opens the widget itself, where the sheet is reached from somewhere other than its card. */
  onOpen?: (() => void) | undefined;
}): ReactNode {
  const { state } = live;
  const [tab, setTab] = useState<SheetTab>(state.helper ? first : "controls");
  const ask = useContext(WidgetAskContext);
  const [draft, setDraft] = useState<Record<string, WidgetValue>>(() => ({ ...state.values }));
  const [confirm, setConfirm] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const inputs = state.controls.filter(isInput);
  const buttons = state.controls.filter(
    (c): c is Extract<WidgetControl, { type: "button" }> => c.type === "button",
  );
  const askButton = state.controls.find(
    (c): c is Extract<WidgetControl, { type: "ask" }> => c.type === "ask",
  );
  const dirty = Object.keys(changed(draft, state.values)).length > 0;

  const store = useCallback(async (): Promise<WidgetCardState | null> => {
    const delta = changed(draft, state.values);
    if (Object.keys(delta).length === 0) return state;
    return setLiveValues(state.id, delta);
  }, [draft, state]);

  const press = useCallback(
    async (action: string | null) => {
      if (!(await store())) return;
      onClose();
      await (action === null ? refreshLiveWidget(state.id) : runLiveWidget(state.id, action));
    },
    [onClose, state.id, store],
  );

  const askDave = useCallback(async () => {
    const fresh = await store();
    if (fresh?.ask) setConfirm(fresh.ask);
  }, [store]);

  const send = useCallback(async () => {
    if (confirm === null || !ask) return;
    if (await ask(confirm, state.id)) {
      setConfirm(null);
      onClose();
    } else {
      setNote("Dave is answering; send it once he’s done.");
    }
  }, [ask, confirm, onClose, state.id]);

  if (confirm !== null)
    return (
      <Sheet title="Send this to Dave?" onClose={() => setConfirm(null)}>
        <p className="wg-fine">Written when the widget was saved, filled with your settings:</p>
        <blockquote className="wg-askmsg">{confirm}</blockquote>
        {note && (
          <p className="wg-err" role="alert">
            {note}
          </p>
        )}
        <div className="wg-btns">
          <button type="button" className="wg-btn" onClick={() => setConfirm(null)}>
            Cancel
          </button>
          <button type="button" className="wg-btn go" disabled={!ask} onClick={() => void send()}>
            Send
          </button>
        </div>
      </Sheet>
    );

  return (
    <Sheet title={watchTitle(state)} onClose={onClose}>
      {onOpen && (
        <button type="button" className="wg-btn wg-openw" onClick={onOpen}>
          Open the widget
        </button>
      )}
      {state.helper && (
        <div className="seg-row wg-tabs" role="tablist" aria-label="Widget">
          {(["controls", "helper"] as const).map((t) => (
            <button
              key={t}
              type="button"
              role="tab"
              aria-selected={tab === t}
              className={`seg${tab === t ? " seg-on" : ""}`}
              onClick={() => setTab(t)}
            >
              {t === "controls" ? "Controls" : "✦ Helper"}
            </button>
          ))}
        </div>
      )}
      {tab === "helper" && state.helper ? (
        <>
          <HelperTab state={state} />
          {live.error && (
            <p className="wg-err" role="alert">
              {live.error}
            </p>
          )}
        </>
      ) : (
        <div className="wg-ctl">
          {state.watch && <p className="wg-fine wg-watchline">{watchLine(state.watch)}</p>}
          {inputs.map((c) => (
            <InputRow
              key={c.name}
              control={c}
              value={draft[c.name] ?? c.default}
              onChange={(v) => setDraft((d) => ({ ...d, [c.name]: v }))}
            />
          ))}
          <div className="wg-btns">
            <button type="button" className="wg-btn go" onClick={() => void press(null)}>
              <span aria-hidden="true">↻</span> {dirty ? "Apply and refresh" : "Refresh"}
            </button>
            {buttons.map((b) => (
              <button
                key={b.action}
                type="button"
                className="wg-btn"
                onClick={() => void press(b.action)}
              >
                {b.label}
              </button>
            ))}
            {askButton && (
              <button type="button" className="wg-btn ask" onClick={() => void askDave()}>
                {askButton.label}
              </button>
            )}
          </div>
          {state.approved && <ScheduleRow state={state} />}
          {live.error && (
            <p className="wg-err" role="alert">
              {live.error}
            </p>
          )}
        </div>
      )}
    </Sheet>
  );
}
