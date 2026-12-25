/* The speech gate's setting (`Gate` in `dictation.ts`), kept on this phone: how loud a sound
 * must be before dictation sends it to the box. Each phone's mic and room differ, so it is a
 * device setting, not the owner's.
 *
 * The phone app's voice keyboard cuts phrases with its own copy of the gate (`dictate/Ear.kt`),
 * so a pick here is handed to the app too, and handed again at every start, so a keyboard that
 * was installed after the pick still hears it. A browser with no app has no bridge and skips it. */

import { DEFAULT_GATE, type Gate, isGate } from "./dictation";

const STORAGE_KEY = "jbrain.dictationGate";

declare global {
  interface Window {
    /** Set only inside the Android app. `open` is its own Keyboard setup screen (HeliBoard,
     *  voice typing), which needs the phone's system settings a page can't reach; `gate` hands
     *  it this setting, and is missing from an app older than the setting. */
    __jbrainKeyboard?: { open: () => void; gate?: (level: Gate) => void } | undefined;
  }
}

export function getDictationGate(): Gate {
  const stored = localStorage.getItem(STORAGE_KEY);
  return isGate(stored) ? stored : DEFAULT_GATE;
}

export function setDictationGate(gate: Gate): void {
  localStorage.setItem(STORAGE_KEY, gate);
  tellApp(gate);
}

export function initDictationGate(): void {
  tellApp(getDictationGate());
}

function tellApp(gate: Gate): void {
  window.__jbrainKeyboard?.gate?.(gate);
}
