import { describe, expect, it } from "vitest";
import {
  alreadyPaired,
  asFix,
  back,
  bar,
  failed,
  fresh,
  heardSinceConfirmed,
  installed,
  joined,
  joinedDevice,
  opened,
  passed,
  restore,
  save,
  step,
  toPair,
  toUpdate,
  unpaired,
  validCode,
  watchBridge,
  welcome,
  wiped,
} from "./watchWalk";

// The walk the phone's native screen owned (android AddWatchTest.kt), now on the box's page:
// the same order, fixes and pick-up-where-it-stopped, and the bridge only where the app has one.

function memory(): Storage {
  const m = new Map<string, string>();
  return {
    get length() {
      return m.size;
    },
    clear: () => m.clear(),
    getItem: (k) => m.get(k) ?? null,
    key: (i) => [...m.keys()][i] ?? null,
    removeItem: (k) => void m.delete(k),
    setItem: (k, v) => void m.set(k, v),
  };
}

describe("watchWalk", () => {
  it("walks an add from the top to done", () => {
    let w = fresh();
    const seen = [step(w)];
    while (!w.done) {
      w = passed(w);
      if (!w.done) seen.push(step(w));
    }
    expect(seen).toEqual(["developer", "wireless", "pair", "install", "join", "words", "hello"]);
  });

  it("skips pairing for a watch that still knows this phone", () => {
    const w = alreadyPaired(passed(fresh()));
    expect(step(w)).toBe("install");
    expect(step(alreadyPaired(fresh("update")))).toBe("install");
  });

  it("keeps a fix until the step passes, and Back clears it", () => {
    const w = failed(passed(fresh()), "NOT_ON_WIFI");
    expect(w.fix).toBe("NOT_ON_WIFI");
    expect(w.busy).toBe(false);
    expect(back(w)).toMatchObject({ at: 0, fix: null });
    expect(passed(w).fix).toBeNull();
  });

  it("goes back from done to the last step", () => {
    let w = fresh("update");
    for (let i = 0; i < 3; i++) w = passed(w);
    expect(w.done).toBe(true);
    expect(back(w)).toMatchObject({ done: false, at: 2 });
  });

  it("draws the bar of steps", () => {
    expect(bar(passed(fresh("update")))).toEqual(["done", "now", "todo"]);
  });

  it("picks up where it stopped, but not mid-step", () => {
    const store = memory();
    const w = { ...joined(passed(passed(passed(passed(fresh())))), "abc-1"), busy: true };
    save(w, store);
    const back = restore(store);
    expect(step(back)).toBe("words");
    expect(back).toMatchObject({ watchId: "abc-1", busy: false, welcomeBack: true });
    expect(welcome(back.at)).toBe("Welcome back. Steps 1–5 are still done.");
  });

  it("sends the words step back to joining without the watch that joined", () => {
    const store = memory();
    store.setItem("jbrain.watchWalk", JSON.stringify({ mode: "add", at: 5, done: false }));
    expect(step(restore(store))).toBe("join");
  });

  it("starts afresh from a record it can't read", () => {
    const store = memory();
    for (const bad of ["{", '{"mode":"x","at":0}', '{"mode":"add","at":9}', "null"]) {
      store.setItem("jbrain.watchWalk", bad);
      expect(restore(store)).toEqual(fresh());
    }
    store.setItem("jbrain.watchWalk", JSON.stringify({ mode: "add", at: 1, watchId: "<x>" }));
    expect(restore(store).watchId).toBeNull();
  });

  it("opens Add a watch on an add, and Update the watch on an update", () => {
    const done = { ...installed(fresh("update"), true), done: true, watchId: "w1" };
    expect(opened(done, false)).toMatchObject({
      mode: "add",
      at: 0,
      watchId: "w1",
      selfUpdate: true,
    });
    const midway = passed(passed(fresh()));
    expect(opened(midway, false)).toBe(midway);
    expect(opened(midway, true)).toMatchObject({ mode: "update", at: 0 });
  });

  it("offers pairing after an update to a watch it has no record of", () => {
    let w = toUpdate(wiped(fresh()));
    for (let i = 0; i < 3; i++) w = passed(w);
    expect(unpaired(w)).toBe(true);
    expect(step(toPair(w))).toBe("join");
    expect(unpaired({ ...w, watchId: "w1" })).toBe(false);
  });

  it("takes a newer phone's fix it doesn't know as a plain failure", () => {
    expect(asFix("PAIR_FAILED")).toBe("PAIR_FAILED");
    expect(asFix("SOMETHING_NEW")).toBe("FAILED");
    expect(asFix(undefined)).toBe("FAILED");
  });

  it("finds the one watch that joined, never one of two", () => {
    const d = (id: string, over = {}) => ({
      id,
      revoked: false,
      confirmed: false,
      lapsed: false,
      ...over,
    });
    expect(joinedDevice([d("old"), d("new")], new Set(["old"]))?.id).toBe("new");
    expect(joinedDevice([d("a"), d("b")], new Set())).toBeNull();
    expect(joinedDevice([d("a", { revoked: true })], new Set())).toBeNull();
  });

  it("hears a watch only after it was let in", () => {
    expect(
      heardSinceConfirmed({
        last_seen_at: "2026-12-24T10:01:00Z",
        confirmed_at: "2026-12-24T10:00:00Z",
      }),
    ).toBe(true);
    expect(
      heardSinceConfirmed({
        last_seen_at: "2026-12-24T09:59:00Z",
        confirmed_at: "2026-12-24T10:00:00Z",
      }),
    ).toBe(false);
    expect(heardSinceConfirmed({ last_seen_at: "2026-12-24T10:01:00Z" })).toBe(false);
  });

  it("checks the code's six digits", () => {
    expect(validCode(" 123456 ")).toBe(true);
    expect(validCode("12345")).toBe(false);
    expect(validCode("12a456")).toBe(false);
  });

  it("uses the bridge only when the app says it can walk a watch", () => {
    const call = async () => ({ ok: true });
    window.__jbrainNative = { version: 1, capabilities: () => ["watch.v1"], call };
    expect(watchBridge()).not.toBeNull();
    window.__jbrainNative = { version: 1, capabilities: () => ["other.v1"], call };
    expect(watchBridge()).toBeNull();
    window.__jbrainNative = undefined;
    expect(watchBridge()).toBeNull();
  });
});
