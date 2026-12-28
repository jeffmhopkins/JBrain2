// Add a watch, walked on the box's own page (docs/plans/ANDROID_APP_PLAN.md design change 11):
// the walk the phone app's native screen used to own (android AddWatch.kt), so its words and
// order now change with an Ops → Update. The phone does only the raw steps, through its bridge
// (android NativeBridge.kt, capability "watch.v1"); this page does everything the box answers
// itself: the pairing code, the list the watch joins, the words, the confirm, the hello.

export type Step = "developer" | "wireless" | "pair" | "install" | "join" | "words" | "hello";
export type Mode = "add" | "update";

export const STEPS: Record<Mode, Step[]> = {
  add: ["developer", "wireless", "pair", "install", "join", "words", "hello"],
  // Pairing is once, so an update usually goes straight from wireless debugging to installing;
  // the pairing step is there for a watch that has forgotten this phone.
  update: ["wireless", "pair", "install"],
};

/** Why a step did not pass: the phone's own names (android AddWatch.Fix), each a plain fix. */
export type Fix =
  | "NOT_ON_WIFI"
  | "NO_LOCAL_NETWORK"
  | "WATCH_NOT_FOUND"
  | "BAD_CODE"
  | "PAIRING_NOT_FOUND"
  | "PAIR_FAILED"
  | "NOT_PAIRED"
  | "WATCH_UNREACHABLE"
  | "NO_BUILD"
  | "BOX_UNREACHABLE"
  | "INSTALL_FAILED"
  | "OTHER_SIGNER"
  | "OLD_APP"
  | "PHONE_WAITING"
  | "NO_CODE"
  | "NOT_JOINED"
  | "HANDOVER_REFUSED"
  | "NOT_WAITING"
  | "CONFIRM_FAILED"
  | "NOT_HEARD"
  | "FAILED";

export interface Walk {
  mode: Mode;
  at: number;
  done: boolean;
  fix: Fix | null;
  /** The watch's own words, for the fixes that show them. */
  detail: string;
  busy: boolean;
  /** Opened again part of the way through. */
  welcomeBack: boolean;
  /** The watch that joined, from Device settings → Phones & watch's list. */
  watchId: string | null;
  /** Whether the watch holds the right to install its own builds, once it has been tried. */
  selfUpdate: boolean | null;
}

export const fresh = (mode: Mode = "add"): Walk => ({
  mode,
  at: 0,
  done: false,
  fix: null,
  detail: "",
  busy: false,
  welcomeBack: false,
  watchId: null,
  selfUpdate: null,
});

export const step = (w: Walk): Step => STEPS[w.mode][w.at] ?? "developer";
export const count = (w: Walk): number => STEPS[w.mode].length;

export const working = (w: Walk): Walk => ({ ...w, busy: true, fix: null, detail: "" });

export function passed(w: Walk): Walk {
  const base = { ...w, busy: false, fix: null, detail: "", welcomeBack: false };
  return w.at + 1 >= count(w) ? { ...base, done: true } : { ...base, at: w.at + 1 };
}

export const failed = (w: Walk, fix: Fix, detail = ""): Walk => ({
  ...w,
  busy: false,
  fix,
  detail,
  welcomeBack: false,
});

/** Back one step; nothing done is undone, it is only shown again. */
export function back(w: Walk): Walk {
  const base = { ...w, busy: false, fix: null, detail: "", welcomeBack: false };
  if (w.done) return { ...base, done: false, at: count(w) - 1 };
  if (w.at > 0) return { ...base, at: w.at - 1 };
  return w;
}

/** Wireless debugging found the watch, still knowing this phone: no pairing needed. */
export const alreadyPaired = (w: Walk): Walk => ({
  ...w,
  at: STEPS[w.mode].indexOf("install"),
  busy: false,
  fix: null,
  detail: "",
  welcomeBack: false,
});

export const joined = (w: Walk, id: string): Walk => passed({ ...w, watchId: id });
export const installed = (w: Walk, self: boolean): Walk => passed({ ...w, selfUpdate: self });

/** Joining is about to wipe the watch app for the new code: the watch it last joined is gone
 *  from then, whether or not this join ends well. */
export const wiped = (w: Walk): Walk => ({ ...w, watchId: null });

/** The words to compare and the hello need the watch that joined; without it, join again. */
export function checked(w: Walk): Walk {
  const s = step(w);
  if (!w.done && (s === "words" || s === "hello") && w.watchId === null)
    return { ...w, at: STEPS[w.mode].indexOf("join") };
  return w;
}

/** An update that put the app on a watch this phone has no record of pairing with the box: the
 *  done screen offers only [toPair], whose hand-over wipes the watch app, and says so. */
export const unpaired = (w: Walk): boolean => w.mode === "update" && w.done && w.watchId === null;

/** On from an update to the pairing code, the install already done. */
export const toPair = (w: Walk): Walk => ({
  ...fresh("add"),
  at: STEPS.add.indexOf("join"),
  selfUpdate: w.selfUpdate,
});

export const toUpdate = (w: Walk): Walk => ({
  ...fresh("update"),
  selfUpdate: w.selfUpdate,
  watchId: w.watchId,
});

/** A new watch, from the top. Which watch this phone paired with is the phone's to keep. */
export const startOver = (): Walk => fresh("add");

export type Bar = "done" | "now" | "todo";

export function bar(w: Walk): Bar[] {
  return STEPS[w.mode].map((_, i) => (w.done || i < w.at ? "done" : i === w.at ? "now" : "todo"));
}

const KEY = "jbrain.watchWalk";
const WATCH_ID = /^[0-9a-fA-F-]{1,64}$/;

/** What survives the page being closed: where the walk stopped and what it learned. Not a busy
 *  or failed step, which is shown afresh. */
export function save(w: Walk, store: Storage = localStorage): void {
  try {
    store.setItem(
      KEY,
      JSON.stringify({
        mode: w.mode,
        at: w.at,
        done: w.done,
        watchId: w.watchId,
        selfUpdate: w.selfUpdate,
      }),
    );
  } catch {
    // Storage full or off: the walk still works, it only can't be picked up later.
  }
}

export function restore(store: Storage = localStorage): Walk {
  let o: Record<string, unknown>;
  try {
    o = JSON.parse(store.getItem(KEY) ?? "null") as Record<string, unknown>;
  } catch {
    return fresh();
  }
  if (!o || (o.mode !== "add" && o.mode !== "update")) return fresh();
  const mode = o.mode as Mode;
  const at = typeof o.at === "number" && Number.isInteger(o.at) ? o.at : -1;
  if (at < 0 || at >= STEPS[mode].length) return fresh();
  const done = o.done === true;
  return checked({
    ...fresh(mode),
    at,
    done,
    watchId: typeof o.watchId === "string" && WATCH_ID.test(o.watchId) ? o.watchId : null,
    selfUpdate: typeof o.selfUpdate === "boolean" ? o.selfUpdate : null,
    welcomeBack: at > 0 && !done,
  });
}

/** What the watch buttons open. Update the watch always updates. Add a watch picks up an add
 *  walk where it stopped, but never an update's or a finished one's, and keeps the watch it last
 *  joined, so a later update does not take an enrolled watch for an unpaired one. */
export function opened(saved: Walk, update: boolean): Walk {
  if (update) return toUpdate(saved);
  if (saved.mode === "update" || saved.done)
    return { ...fresh("add"), selfUpdate: saved.selfUpdate, watchId: saved.watchId };
  return saved;
}

/** "Steps 1–3 are still done." */
export function welcome(at: number): string {
  if (at <= 0) return "";
  if (at === 1) return "Welcome back. Step 1 is still done.";
  return `Welcome back. Steps 1–${at} are still done.`;
}

export interface Shown {
  where: string;
  title: string;
  body: string;
  button: string;
  /** A picture of the watch's own menu, with the item to tap outlined. */
  menu: string[];
  hit: number;
}

export function shown(w: Walk): Shown {
  switch (step(w)) {
    case "developer":
      return {
        where: "On the watch",
        title: "Turn on developer options",
        body: "Open Settings → System → About → Versions and tap Build number 7 times.",
        button: "It says I'm a developer",
        menu: ["About", "Versions", "Build number"],
        hit: 2,
      };
    case "wireless":
      return {
        where: "On the watch",
        title: "Turn on wireless debugging",
        body:
          w.mode === "update"
            ? "On the watch, turn Wireless debugging on again (Settings → Developer options) and leave that screen open. This phone then finds it on your Wi-Fi."
            : "In Settings → Developer options turn on ADB debugging, then Wireless debugging, and leave that screen open. The watch and this phone need the same Wi-Fi.",
        button: "Both are on",
        menu: ["ADB debugging", "Wireless debugging", "Debug over Bluetooth"],
        hit: 1,
      };
    case "pair":
      return {
        where: "On the watch, then here",
        title: "Pair with the code",
        body: "In Wireless debugging tap Pair new device and type the six numbers it shows. This phone finds the watch by itself.",
        button: "Pair",
        menu: ["Pair new device", "Paired devices"],
        hit: 0,
      };
    case "install":
      return {
        where: "Here",
        title: "Install JBrain",
        body: "Back out of Pair new device, but leave Wireless debugging open. Then tap Install. This phone gets the watch app from your box and puts it on the watch.",
        button: "Install",
        menu: [],
        hit: -1,
      };
    case "join":
      return {
        where: "On home Wi-Fi",
        title: "Join the box",
        body: "Tap Send the code. The JBrain app opens on the watch: tap Join there. The watch joins only on home Wi-Fi.",
        button: "Send the code",
        menu: ["Join your box", "Join"],
        hit: 1,
      };
    case "words":
      return {
        where: "On the watch, then here",
        title: "Check the words",
        body: "Confirm only if your watch shows these exact words. If it shows other words, or none, don't tap They match: tap Back and remove it in Device settings → Phones & watch. These words, not anything before them, are what keep another device from joining as your watch.",
        button: "They match",
        menu: [],
        hit: -1,
      };
    case "hello":
      return {
        where: "On the watch",
        title: "Say hello",
        body: 'On the watch, tap They match, then ask JBrain "what time is it". You can add the JBrain tile or a watch face complication to start a talk in one tap.',
        button: "I heard it",
        menu: [],
        hit: -1,
      };
  }
}

export function fixText(fix: Fix, detail: string): string {
  switch (fix) {
    case "NOT_ON_WIFI":
      return "This phone isn't on Wi-Fi. Join the same Wi-Fi as the watch, then try again.";
    case "NO_LOCAL_NETWORK":
      return "This phone needs the nearby-devices permission to find the watch. Allow it for JBrain in Android's settings, or type the address the watch shows.";
    case "WATCH_NOT_FOUND":
      return "I can't find your watch on this Wi-Fi. Make sure both show the same network name and the Wireless debugging screen is open on the watch.";
    case "BAD_CODE":
      return "The code is the six digits under Pair new device.";
    case "PAIRING_NOT_FOUND":
      return "I can't see Pair new device on this Wi-Fi. Open it on the watch, or type the address under the code.";
    case "PAIR_FAILED":
      return "That code didn't work. It changes every time Pair new device opens; type the new one.";
    case "NOT_PAIRED":
      return "The watch doesn't know this phone any more. Pair it again with the code.";
    case "WATCH_UNREACHABLE":
      return "The watch didn't answer. Wake it, keep Wireless debugging open, and tap Try again; it picks up where it stopped.";
    case "NO_BUILD":
      return "Your box has no watch app yet. Run Ops → Update on the box, then try again.";
    case "BOX_UNREACHABLE":
      return "I couldn't reach your box. Check this phone can open JBrain, then try again.";
    case "INSTALL_FAILED":
      return `The watch didn't take the app (${detail}). Wake it and tap Try again.`;
    case "OLD_APP":
      return "An older JBrain watch app is in the way. On the watch, open Settings → Apps, uninstall JBrain, then tap Try again.";
    case "OTHER_SIGNER":
      return "The watch has a JBrain app from somewhere else. Uninstall it on the watch (Settings → Apps), then try again.";
    case "PHONE_WAITING":
      return "A phone was just added. Confirm it or turn it away in Device settings → Phones & watch, then try again.";
    case "NO_CODE":
      return "The box couldn't make a code just now. Try again in a minute.";
    case "HANDOVER_REFUSED":
      return `The watch didn't take the pairing code (${detail}). Wake it and tap Try again.`;
    case "NOT_JOINED":
      return "The watch didn't join. It must be on home Wi-Fi; check what the watch says, then try again for a new code.";
    case "NOT_WAITING":
      return "The box isn't waiting for this watch any more: it waited too long, or it was removed. Tap Back and send a new code.";
    case "CONFIRM_FAILED":
      return "I couldn't tell the box. Try again.";
    case "NOT_HEARD":
      return "The box hasn't heard from the watch yet. Tap the JBrain tile on the watch and talk, then try again.";
    case "FAILED":
      return "Something went wrong on this phone. Try again.";
  }
}

/** An answer from the phone, for a name this page doesn't know (a newer phone's) too. */
export function asFix(name: unknown): Fix {
  const known: Fix[] = [
    "NOT_ON_WIFI",
    "NO_LOCAL_NETWORK",
    "WATCH_NOT_FOUND",
    "BAD_CODE",
    "PAIRING_NOT_FOUND",
    "PAIR_FAILED",
    "NOT_PAIRED",
    "WATCH_UNREACHABLE",
    "NO_BUILD",
    "BOX_UNREACHABLE",
    "INSTALL_FAILED",
    "OTHER_SIGNER",
    "OLD_APP",
    "PHONE_WAITING",
    "NO_CODE",
    "NOT_JOINED",
    "HANDOVER_REFUSED",
    "NOT_WAITING",
    "CONFIRM_FAILED",
    "NOT_HEARD",
  ];
  return known.includes(name as Fix) ? (name as Fix) : "FAILED";
}

/** The device that joined since [before] was read: new, still waiting for the owner, not
 *  removed. Two at once is not this watch alone, so neither is offered for confirming. */
export function joinedDevice<
  D extends { id: string; revoked: boolean; confirmed: boolean; lapsed: boolean },
>(devices: D[], before: Set<string>): D | null {
  const fresh = devices.filter((d) => !before.has(d.id) && !d.revoked && !d.confirmed && !d.lapsed);
  return fresh.length === 1 ? (fresh[0] ?? null) : null;
}

/** Heard from since it was let in: a waiting device's own requests stamp `last_seen_at` too. */
export function heardSinceConfirmed(d: {
  last_seen_at: string | null;
  confirmed_at?: string | null;
}): boolean {
  if (!d.last_seen_at || !d.confirmed_at) return false;
  return Date.parse(d.last_seen_at) > Date.parse(d.confirmed_at);
}

/** The six digits the watch shows under Pair new device. */
export const validCode = (code: string): boolean => /^\d{6}$/.test(code.trim());

// ----- The phone's bridge -----

export interface NativeAnswer {
  ok: boolean;
  fix?: string;
  detail?: string;
  [key: string]: unknown;
}

export interface NativeBridge {
  version: number;
  capabilities: () => string[];
  call: (
    name: string,
    args?: Record<string, unknown>,
    progress?: (p: Record<string, unknown>) => void,
  ) => Promise<NativeAnswer>;
}

declare global {
  interface Window {
    /** Set by the Android app (android NativeBridge.kt): its versioned bridge. */
    __jbrainNative?: NativeBridge | undefined;
  }
}

export const WATCH_CAPABILITY = "watch.v1";

/** The phone's bridge, when it can walk a watch; otherwise its own native screen does. */
export function watchBridge(): NativeBridge | null {
  if (typeof window === "undefined") return null;
  const b = window.__jbrainNative;
  try {
    return b && b.version >= 1 && b.capabilities().includes(WATCH_CAPABILITY) ? b : null;
  } catch {
    return null;
  }
}
