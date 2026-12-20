import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { renderHook } from "@testing-library/react";

import { FootFollower, followTarget, useStickToFoot } from "./footFollow";

let frames: FrameRequestCallback[] = [];
let clock = 0;
function step(ms = 16) {
  clock += ms;
  const due = frames;
  frames = [];
  for (const f of due) f(clock);
}

/** A box jsdom can't lay out: its heights are stood in, and its scrollTop is clamped. */
function box(height: number | (() => number), client = 300): HTMLElement {
  const el = document.createElement("div");
  let top = 0;
  const h = typeof height === "number" ? () => height : height;
  Object.defineProperty(el, "scrollHeight", { get: h, configurable: true });
  Object.defineProperty(el, "clientHeight", { value: client, configurable: true });
  Object.defineProperty(el, "scrollTop", {
    get: () => top,
    set: (v: number) => {
      top = Math.max(0, Math.min(v, h() - client));
    },
    configurable: true,
  });
  return el;
}

beforeEach(() => {
  frames = [];
  clock = 0;
  vi.stubGlobal("requestAnimationFrame", (f: FrameRequestCallback) => {
    frames.push(f);
    return frames.length;
  });
  vi.stubGlobal("cancelAnimationFrame", () => {});
});
afterEach(() => vi.unstubAllGlobals());

describe("following by the pixel", () => {
  it("rises with how far the newest line is written, so a wrap adds nothing", () => {
    const lh = 24;
    // A full line just before the wrap and an empty one just after land on the same spot.
    expect(followTarget(1000, 1, lh)).toBe(1000);
    expect(followTarget(1000 + lh, 0, lh)).toBe(1000);
    expect(followTarget(1000, 0.5, lh)).toBe(988);
    expect(followTarget(10, 0, lh)).toBe(0);
  });

  it("eases to the foot too when nothing is streaming (a tool call starting, a card)", () => {
    const el = box(1000);
    new FootFollower(el, () => null).request();
    expect(el.scrollTop).toBe(0);
    step();
    expect(el.scrollTop).toBeGreaterThan(0);
    for (let i = 0; i < 200 && frames.length; i++) step();
    expect(el.scrollTop).toBe(700);
  });

  it("holds a box that grows by the pixel on its foot, easing only what lands far below", () => {
    let height = 1000;
    const el = box(() => height);
    let sized = 0;
    const f = new FootFollower(
      el,
      () => null,
      undefined,
      undefined,
      () => {
        sized++;
        return true;
      },
    );
    el.scrollTop = 700;
    // A word's worth of growth, the runway already holding the rest of its line: on the foot
    // in the same frame, with no trail to hide the card's bottom.
    height = 1008;
    f.request();
    step();
    expect(el.scrollTop).toBe(708);
    expect(sized).toBe(1);
    // A card landing mid-answer is still eased, not jumped.
    height = 1300;
    f.request();
    step();
    expect(el.scrollTop).toBeGreaterThan(708);
    expect(el.scrollTop).toBeLessThan(1000);
    for (let i = 0; i < 200 && frames.length; i++) step();
    expect(el.scrollTop).toBe(1000);
  });

  it("lands at once on snap: a chat just opened", () => {
    const el = box(1000);
    new FootFollower(el, () => null).snap();
    expect(el.scrollTop).toBe(700);
  });

  it("eases toward streaming text over frames instead of jumping, and stops on arrival", () => {
    const el = box(1000);
    const text = document.createElement("p");
    el.append(text);
    const seen: number[] = [];
    const f = new FootFollower(
      el,
      () => text,
      (top) => seen.push(top),
    );
    f.request();
    step();
    // Moved, but nowhere near a whole jump in one frame.
    expect(el.scrollTop).toBeGreaterThan(0);
    expect(el.scrollTop).toBeLessThan(700);
    for (let i = 0; i < 200 && frames.length; i++) step();
    expect(frames).toHaveLength(0);
    // jsdom lays nothing out, so the line reads full: the target is the foot.
    expect(el.scrollTop).toBe(700);
    expect(seen[seen.length - 1]).toBe(700);
  });

  it("lets go at once when the reader scrolls up mid-follow", () => {
    const el = box(1000);
    const text = document.createElement("p");
    let stuck = true;
    const f = new FootFollower(
      el,
      () => text,
      undefined,
      () => stuck,
    );
    f.request();
    step();
    step();
    // The reader drags up: the next frame must not pull them back down.
    el.scrollTop = 50;
    step();
    expect(el.scrollTop).toBe(50);
    expect(frames).toHaveLength(0);
    // Let go by the host too: a later request does nothing while they read back.
    stuck = false;
    f.request();
    step();
    expect(el.scrollTop).toBe(50);
  });

  it("jumps when motion is reduced", () => {
    vi.stubGlobal("matchMedia", () => ({ matches: true }));
    const el = box(1000);
    const text = document.createElement("p");
    new FootFollower(el, () => text).request();
    expect(el.scrollTop).toBe(700);
  });
});

describe("useStickToFoot", () => {
  it("keeps hold through the follow's own short-of-foot steps, lets go when the reader goes up", () => {
    const el = box(1000);
    const { result } = renderHook(() => useStickToFoot(16));
    const scroll = (top: number) => {
      el.scrollTop = top;
      result.current.onScroll({ currentTarget: el });
    };
    scroll(300); // an ease step, 400px short of the foot
    expect(result.current.stick.current).toBe(true);
    scroll(600);
    expect(result.current.stick.current).toBe(true);
    scroll(500); // the reader scrolls up
    expect(result.current.stick.current).toBe(false);
    scroll(600); // back down, still short of the foot
    expect(result.current.stick.current).toBe(false);
    scroll(690); // within the slack: hold again
    expect(result.current.stick.current).toBe(true);
    scroll(670); // the follow itself stepping up under a line
    expect(result.current.stick.current).toBe(true);
  });

  it("starts a remounted pane's count afresh", () => {
    const old = box(1000);
    const { result } = renderHook(() => useStickToFoot(16));
    old.scrollTop = 700;
    result.current.onScroll({ currentTarget: old });
    const pane = box(1000);
    pane.scrollTop = 200; // a new phase's pane, its follow still easing down
    result.current.onScroll({ currentTarget: pane });
    expect(result.current.stick.current).toBe(true);
  });
});
