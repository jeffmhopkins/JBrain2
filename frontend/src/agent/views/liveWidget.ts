// A shared store so every `widget_card` in the transcript shows the widget's NEWEST run, not
// the picture baked into the tool result that drew it (the liveList.ts pattern). Cards key on
// the widget id: the first to mount seeds the store from its payload and fetches the live
// state; a refresh from any card lands in the one store, so two cards of one widget never
// drift. A tap while a run is in flight joins that run rather than starting another: the box
// runs one at a time and would answer a second with 409.

import { ApiError, type WidgetCardState, type WidgetValue, api } from "../../api/client";

export interface LiveWidget {
  state: WidgetCardState;
  /** A run this device started is in flight. */
  running: boolean;
  /** The last tap's failure that the server didn't record (busy, unreachable). */
  error: string;
}

type Listener = () => void;

const store = new Map<string, LiveWidget>();
const listeners = new Set<Listener>();
const loading = new Set<string>();
const runs = new Map<string, Promise<void>>();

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

/** Fetch the widget's current state for every card of it. Deduped per id. */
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

/** Run the widget (the chip, or a button's `action`), coalescing taps: while one run is in
 * flight, another tap waits on that one. */
export function runLiveWidget(id: string, action: string | null = null): Promise<void> {
  const inflight = runs.get(id);
  if (inflight) return inflight;
  put(id, { running: true, error: "" });
  const run = api
    .runWidget(id, action)
    .then(
      (state) => put(id, { state, running: false }),
      (err: unknown) => put(id, { running: false, error: why(err) }),
    )
    .finally(() => runs.delete(id));
  runs.set(id, run);
  return run;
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

/** Tests only: drop the shared cache so cases don't leak into each other. */
export function resetLiveWidgets(): void {
  store.clear();
  listeners.clear();
  loading.clear();
  runs.clear();
}
