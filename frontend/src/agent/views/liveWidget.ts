// A shared store so every `widget_card` in the transcript shows the widget's NEWEST run, not
// the picture baked into the tool result that drew it (the liveList.ts pattern). Cards key on
// the widget id: the first to mount seeds the store from its payload and fetches the live
// state; a refresh from any card lands in the one store, so two cards of one widget never
// drift. A tap while a run is in flight joins that run when it asks for the same thing (the
// box runs one at a time and would answer a second with 409); a tap that asks for something
// else (another button, values stored since) waits, and runs once that one ends. Only the
// newest such tap waits: two queued refreshes are one.

import { ApiError, type WidgetCardState, type WidgetValue, api } from "../../api/client";

export interface LiveWidget {
  state: WidgetCardState;
  /** A run this device started is in flight. */
  running: boolean;
  /** The last tap's failure that the server didn't record (busy, unreachable). */
  error: string;
  /** Why the refresh's research didn't rerun (paused, inside 15 minutes), in the box's words;
   * its sources were still refreshed, so this is a note beside the picture, not a failure. */
  note?: string;
}

type Listener = () => void;

const store = new Map<string, LiveWidget>();
const listeners = new Set<Listener>();
const loading = new Set<string>();
interface Next {
  key: string;
  action: string | null;
  done: Promise<void>;
  go: () => void;
}

interface Run {
  key: string;
  done: Promise<void>;
  /** The tap that asked for something else, run once this one ends. */
  next: Next | null;
}

const runs = new Map<string, Run>();
/** Widgets whose refresh is asking the box to start their helper. */
const researching = new Set<string>();

function emit(): void {
  for (const l of listeners) l();
}

function put(id: string, patch: Partial<LiveWidget>): void {
  const cur = store.get(id);
  if (!cur && !patch.state) return;
  store.set(id, { running: false, error: "", ...cur, ...patch } as LiveWidget);
  emit();
}

export function subscribeLiveWidgets(l: Listener): () => void {
  listeners.add(l);
  return () => {
    listeners.delete(l);
  };
}

export function getLiveWidget(id: string): LiveWidget | undefined {
  return store.get(id);
}

/** Seed from a card's payload when nothing is there yet; no emit, like liveList's seed. */
export function seedLiveWidget(id: string, state: WidgetCardState): void {
  if (!store.has(id)) store.set(id, { state, running: false, error: "" });
}

/** A state read some other way (the chat's Tasks tab reads all its widgets at once), shown on
 * every card of it. Kept out while this device's own run is in flight: that run's answer is
 * newer. */
export function putLiveWidget(state: WidgetCardState): void {
  if (store.get(state.id)?.running) return;
  put(state.id, { state });
}

/** Fetch the widget's current state for every card of it. Deduped per id. Every answer is a
 * new entry, so a card polling a run it didn't start schedules its next ask off it. */
export async function loadLiveWidget(id: string): Promise<void> {
  if (!id || loading.has(id)) return;
  loading.add(id);
  try {
    put(id, { state: await api.widgetCard(id) });
  } catch {
    // A deleted widget 404s: the card keeps the picture it was drawn with.
  } finally {
    loading.delete(id);
  }
}

function why(err: unknown): string {
  return err instanceof ApiError ? err.message : "Couldn’t reach the box. Try again.";
}

/** What a run is asked for: its button and the values the box held when it was tapped. */
function keyOf(id: string, action: string | null): string {
  return JSON.stringify([action, store.get(id)?.state.values ?? {}]);
}

function start(id: string, action: string | null, key: string): Promise<void> {
  put(id, { running: true, error: "" });
  const run: Run = { key, done: Promise.resolve(), next: null };
  run.done = api
    .runWidget(id, action)
    .then(
      (state) => put(id, { state, running: false }),
      (err: unknown) => put(id, { running: false, error: why(err) }),
    )
    .finally(() => {
      runs.delete(id);
      run.next?.go();
    });
  runs.set(id, run);
  return run.done;
}

/** Run the widget (the chip, or a button's `action`), coalescing taps: a tap that asks for
 * what the run in flight is doing joins it; one that asks for something else runs next, and a
 * newer different tap takes that place (both callers then wait on the one run). */
export function runLiveWidget(id: string, action: string | null = null): Promise<void> {
  const key = keyOf(id, action);
  const inflight = runs.get(id);
  if (!inflight) return start(id, action, key);
  if (inflight.key === key) return inflight.done;
  if (inflight.next) {
    inflight.next.key = key;
    inflight.next.action = action;
    return inflight.next.done;
  }
  const next: Next = { key, action, done: Promise.resolve(), go: () => {} };
  next.done = new Promise<void>((resolve) => {
    next.go = () => void start(id, next.action, next.key).then(resolve);
  });
  inflight.next = next;
  return next.done;
}

/** The owner's refresh (the time chip, the sheet's Refresh): redraw from the sources now, then,
 * on a widget with a research helper, start the helper, whose own run redraws it again when it
 * finishes (the card polls while it researches). The owner expected refresh to rerun the helper
 * (2027-01-02); jerv's `widget run` and a widget's own buttons stay sources-only. */
export async function refreshLiveWidget(id: string): Promise<void> {
  if (store.get(id)?.state.helper?.running) {
    // The helper's own run redraws it when it ends; a sources run now could hold the lock that
    // run needs and leave the picture without the new research.
    await loadLiveWidget(id);
    return;
  }
  put(id, { note: "" });
  await runLiveWidget(id);
  const live = store.get(id);
  const helper = live?.state.helper;
  // A failed run already says why on the card; a second tap's research joins the first one's.
  if (!helper || helper.running || live?.error || researching.has(id)) return;
  researching.add(id);
  try {
    put(id, { state: await api.updateWidgetResearch(id), note: "" });
  } catch (err) {
    put(id, { note: why(err).replace(/\.$/, "") });
  } finally {
    researching.delete(id);
  }
}

/** Store the owner's values; resolves to the new state, or null with the error on the card. */
export async function setLiveValues(
  id: string,
  values: Record<string, WidgetValue>,
): Promise<WidgetCardState | null> {
  try {
    const state = await api.setWidgetControls(id, values);
    put(id, { state, error: "" });
    return state;
  } catch (err) {
    put(id, { error: why(err) });
    return null;
  }
}

/** One of the Helper tab's owner actions (Update now, Remove helper, the schedule): the new
 * state on every card, or the box's reason on the card. Whether it took. */
export async function changeLiveWidget(
  id: string,
  call: () => Promise<WidgetCardState>,
): Promise<boolean> {
  try {
    put(id, { state: await call(), error: "" });
    return true;
  } catch (err) {
    put(id, { error: why(err) });
    return false;
  }
}

/** The box draws a watch run's picture for 10 minutes after a card was seen (§5): one ping
 * every few minutes while any card of the widget is on screen keeps that window open. */
export const VIEW_PING_MS = 4 * 60_000;
const pinged = new Map<string, number>();

/** Tell the box a card of this widget is on screen, about once a `VIEW_PING_MS`. The answer
 * carries a picture a watch run left undrawn, which the box draws on this ping. */
export async function viewedLiveWidget(id: string, now: number = Date.now()): Promise<void> {
  const last = pinged.get(id);
  // A little under the card's own interval, so its next tick is never skipped by a few ms.
  if (last !== undefined && now - last < VIEW_PING_MS - 30_000) return;
  pinged.set(id, now);
  try {
    put(id, { state: await api.widgetViewed(id) });
  } catch {
    // A missed ping costs only a picture drawn on the next tap instead.
  }
}

/** Tests only: drop the shared cache so cases don't leak into each other. */
export function resetLiveWidgets(): void {
  store.clear();
  listeners.clear();
  loading.clear();
  runs.clear();
  pinged.clear();
}
