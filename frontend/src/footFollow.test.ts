import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { renderHook } from "@testing-library/react";

import {
  FootFollower,
  Glide,
  LiveRunway,
  ShrinkCushion,
  followTarget,
  shiftBySubpixel,
  useStickToFoot,
} from "./footFollow";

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
    const asked: (number | null)[] = [];
    const f = new FootFollower(
      el,
      () => null,
      undefined,
      undefined,
      (now) => {
        asked.push(now);
        return { deficit: 0, moving: false };
      },
    );
    el.scrollTop = 700;
    // The runway grew the box a few pixels: on the foot in the same frame, with no trail to
    // hide the card's bottom.
    height = 1008;
    f.request();
    step();
    expect(el.scrollTop).toBe(708);
    expect(asked).toEqual([16]);
    // A card landing mid-answer is still eased, not jumped.
    height = 1300;
    f.request();
    step();
    expect(el.scrollTop).toBeGreaterThan(708);
    expect(el.scrollTop).toBeLessThan(1000);
    for (let i = 0; i < 200 && frames.length; i++) step();
    expect(el.scrollTop).toBe(1000);
  });

  it("sits short of the foot by what the runway has yet to ease, and never backs up", () => {
    let height = 1000;
    let deficit = 0;
    const el = box(() => height);
    const f = new FootFollower(
      el,
      () => null,
      undefined,
      undefined,
      () => ({ deficit, moving: deficit > 0 }),
    );
    el.scrollTop = 700;
    // A line of text landed past the eased height: the box stays where it is.
    height = 1020;
    deficit = 20;
    f.request();
    step();
    expect(el.scrollTop).toBe(700);
    // It keeps running while the ease moves, and closes as the deficit does.
    deficit = 8;
    step();
    expect(el.scrollTop).toBe(712);
    // A deficit larger than the growth would put the target above the box: it waits.
    deficit = 40;
    step();
    expect(el.scrollTop).toBe(712);
    deficit = 0;
    step();
    expect(el.scrollTop).toBe(720);
    expect(frames.length).toBe(0);
  });

  it("hands the host the part of a pixel the scroll rounded away, and zero at rest", () => {
    let height = 1000;
    let moving = true;
    const el = box(() => height);
    // A browser's scroll lands on whole pixels.
    let top = 0;
    Object.defineProperty(el, "scrollTop", {
      get: () => top,
      set: (v: number) => {
        top = Math.round(Math.max(0, Math.min(v, height - 300)));
      },
      configurable: true,
    });
    // The last thing laid out ends 0.25px short of the whole pixel the scroll range ends on.
    const end = document.createElement("div");
    el.append(end);
    end.getBoundingClientRect = () => ({ bottom: height - 0.25 - top }) as DOMRect;
    const fine: (number | null)[] = [];
    const f = new FootFollower(
      el,
      () => null,
      undefined,
      undefined,
      () => ({ deficit: 0, moving }),
      (px) => fine.push(px),
    );
    el.scrollTop = 700;
    height = 1002;
    f.request();
    step();
    expect(el.scrollTop).toBe(702);
    expect(fine.at(-1)).toBeCloseTo(0.25);
    moving = false;
    step();
    expect(fine.at(-1)).toBeNull();
    expect(frames.length).toBe(0);
  });

  it("still hands over the part of a pixel when the scroll range ends a fixed way past the foot", () => {
    // A turn with a Thinking line: its scroll range ends 4.5px past its last bubble.
    let height = 1000;
    const el = box(() => height);
    let top = 0;
    Object.defineProperty(el, "scrollTop", {
      get: () => top,
      set: (v: number) => {
        top = Math.round(Math.max(0, Math.min(v, height - 300)));
      },
      configurable: true,
    });
    let true_ = 1000.2;
    const end = document.createElement("div");
    el.append(end);
    end.getBoundingClientRect = () => ({ bottom: true_ - 4.5 - top }) as DOMRect;
    const fine: (number | null)[] = [];
    const f = new FootFollower(
      el,
      () => null,
      undefined,
      undefined,
      () => ({ deficit: 0, moving: true }),
      (px) => fine.push(px),
    );
    el.scrollTop = 700;
    f.request();
    step();
    const first = fine.at(-1) as number;
    expect(first).not.toBeNull();
    // The true foot climbs 0.4px with the scroll range unchanged, then 0.4px more as the
    // range ticks a pixel: what is shown (scroll less the shift) climbs 0.4px each time.
    const shown = () => el.scrollTop - (fine.at(-1) as number);
    const at = shown();
    true_ = 1000.6;
    step();
    expect(shown() - at).toBeCloseTo(0.4);
    true_ = 1001.0;
    height = 1001;
    step();
    expect(shown() - at).toBeCloseTo(0.8);
    // The fixed part is no whole number, so it is found over the first pixel of growth. From
    // then on the shift stays within half a pixel (past a whole one the host would drop it for
    // the frame) and every frame shows the same rise.
    const climb = () => {
      true_ += 0.1;
      height = Math.round(true_);
      step();
    };
    for (let i = 0; i < 15; i++) climb();
    for (let i = 0; i < 30; i++) {
      const was = shown();
      climb();
      expect(shown() - was).toBeCloseTo(0.1);
      expect(Math.abs(fine.at(-1) as number)).toBeLessThanOrEqual(0.5 + 1e-6);
    }
  });

  it("keeps the part of a pixel between frames, so a slow ease still arrives", () => {
    const el = box(1000);
    let top = 0;
    Object.defineProperty(el, "scrollTop", {
      get: () => top,
      set: (v: number) => {
        top = Math.round(Math.max(0, Math.min(v, 700)));
      },
      configurable: true,
    });
    el.scrollTop = 697;
    const f = new FootFollower(el, () => null);
    f.request();
    // At 120 Hz each step this close is under half a pixel: read back off the box, none took.
    for (let i = 0; i < 200 && frames.length; i++) step(8);
    expect(el.scrollTop).toBe(700);
    expect(frames.length).toBe(0);
  });

  it("carries its speed across requests, so lines landing one by one read as one rise", () => {
    let height = 1000;
    const el = box(() => height);
    el.scrollTop = 700;
    const f = new FootFollower(el, () => null);
    const moves: number[] = [];
    let last = 700;
    // A 20px line every 10 frames, the host asking with each.
    for (let i = 0; i < 80; i++) {
      if (i % 10 === 0) {
        height += 20;
        f.request();
      }
      step();
      if (i >= 40) moves.push(el.scrollTop - last);
      last = el.scrollTop;
    }
    // 2px a frame on average: once under way no frame stands still or takes a line's jolt.
    expect(Math.min(...moves)).toBeGreaterThan(0.8);
    expect(Math.max(...moves)).toBeLessThan(3.5);
  });

  it("shifts by the part of a pixel while easing with no runway, and clears on arrival", () => {
    const el = box(1000);
    let top = 0;
    Object.defineProperty(el, "scrollTop", {
      get: () => top,
      set: (v: number) => {
        top = Math.round(Math.max(0, Math.min(v, 700)));
      },
      configurable: true,
    });
    const fine: (number | null)[] = [];
    const f = new FootFollower(
      el,
      () => null,
      undefined,
      undefined,
      undefined,
      (px) => fine.push(px),
    );
    f.request();
    step();
    step();
    expect(fine.at(-1)).not.toBeNull();
    expect(Math.abs(fine.at(-1) as number)).toBeLessThanOrEqual(0.5);
    for (let i = 0; i < 300 && frames.length; i++) step();
    expect(fine.at(-1)).toBeNull();
  });

  it("keeps easing the runway when the reader lets go mid-ease, without moving the box", () => {
    let stuck = true;
    const asked: (number | null)[] = [];
    const fine: (number | null)[] = [];
    const el = box(1000);
    const f = new FootFollower(
      el,
      () => null,
      undefined,
      () => stuck,
      (now) => {
        asked.push(now);
        return { deficit: 0, moving: true };
      },
      (px) => fine.push(px),
    );
    f.request();
    step();
    stuck = false;
    el.scrollTop = 200;
    step();
    // What grows under the reader still eases by the pixel; the reader's place is theirs.
    expect(asked.at(-1)).toBe(32);
    expect(fine.at(-1)).toBeNull();
    expect(el.scrollTop).toBe(200);
    expect(frames.length).toBe(1);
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

  it("leaves a reader scrolled up where they are when motion is reduced", () => {
    vi.stubGlobal("matchMedia", () => ({ matches: true }));
    const el = box(1000);
    el.scrollTop = 120;
    const text = document.createElement("p");
    new FootFollower(
      el,
      () => text,
      undefined,
      () => false,
    ).request();
    expect(el.scrollTop).toBe(120);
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

  it("with the follow's writes reported, lets go on any move up the reader makes", () => {
    const el = box(1000);
    const { result } = renderHook(() => useStickToFoot(16));
    const scroll = (top: number) => {
      el.scrollTop = top;
      result.current.onScroll({ currentTarget: el });
    };
    const follow = (top: number) => {
      el.scrollTop = top;
      result.current.followed(el, el.scrollTop);
      result.current.onScroll({ currentTarget: el });
    };
    follow(700);
    follow(690); // the follow itself stepping up under a line
    expect(result.current.stick.current).toBe(true);
    scroll(684); // a finger's first few pixels up, well inside a line of the foot
    expect(result.current.stick.current).toBe(false);
    scroll(695); // back down to the foot: held again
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

describe("Glide", () => {
  it("turns a target that climbs in steps into an even rise that never passes it", () => {
    const g = new Glide();
    g.set(0);
    let target = 0;
    const moves: number[] = [];
    let at = 0;
    for (let frame = 0; frame < 240; frame++) {
      // 8px lands every sixth frame: 80px a second, in steps.
      if (frame % 6 === 0) target += 8;
      const next = g.step(target, 1000 / 120, 40);
      expect(next).toBeLessThanOrEqual(target);
      moves.push(next - at);
      at = next;
    }
    // Once under way every frame moves, by close to the average 1.33px, where following the
    // steps moved 8px in one frame and nothing in the next five.
    const steady = moves.slice(60);
    expect(Math.min(...steady)).toBeGreaterThan(0.9);
    expect(Math.max(...steady)).toBeLessThan(1.8);
  });

  it("moves the same distance in the same time at 60 Hz and 120 Hz", () => {
    const run = (hz: number) => {
      const g = new Glide();
      g.set(0);
      for (let i = 0; i < hz / 10; i++) g.step(100, 1000 / hz, 40);
      return g.value ?? 0;
    };
    expect(run(120)).toBeCloseTo(run(60), 6);
  });

  it("arrives and stops", () => {
    const g = new Glide();
    g.set(0);
    for (let i = 0; i < 200; i++) g.step(50, 16, 40);
    expect(g.value).toBe(50);
    expect(g.moving).toBe(false);
  });
});

describe("LiveRunway", () => {
  /** Streaming text jsdom can't lay out: as tall as its text plus the runway written to it. */
  function text(height: () => number): HTMLElement {
    const el = document.createElement("div");
    document.body.append(el);
    const runway = () =>
      el.hasAttribute("data-live-runway")
        ? Number.parseFloat(el.style.getPropertyValue("--live-runway")) || 0
        : 0;
    el.getBoundingClientRect = () => ({ height: height() + runway(), width: 300 }) as DOMRect;
    return el;
  }
  const total = (el: HTMLElement, h: number) =>
    h + (Number.parseFloat(el.style.getPropertyValue("--live-runway")) || 0);

  it("takes a delta's new text out of the runway, so the frame it lands in moves nothing", () => {
    let h = 100;
    const el = text(() => h);
    const r = new LiveRunway();
    r.jump(el);
    const before = total(el, h);
    expect(before).toBeGreaterThan(100);
    // A wrapped line lands.
    h = 110;
    r.hold(el);
    expect(total(el, h)).toBeCloseTo(before);
  });

  it("then grows back by the pixel, frame by frame, up to the room the newest line needs", () => {
    let h = 100;
    const el = text(() => h);
    const r = new LiveRunway();
    r.jump(el);
    const settled = total(el, h) - h;
    h = 110;
    r.hold(el);
    let last = total(el, h);
    let now = 0;
    let growth = r.step(el, now);
    for (let i = 0; i < 300 && growth?.moving; i++) {
      now += 8;
      growth = r.step(el, now);
      const t = total(el, h);
      expect(t).toBeGreaterThanOrEqual(last);
      expect(t - last).toBeLessThan(2);
      last = t;
    }
    expect(growth).toEqual({ deficit: 0, moving: false });
    expect(last - h).toBeCloseTo(settled);
  });

  it("reports text that outran the eased height as a deficit instead of a negative runway", () => {
    let h = 100;
    const el = text(() => h);
    const r = new LiveRunway();
    r.jump(el);
    // Three lines at once: more than the runway held.
    h = 160;
    r.hold(el);
    expect(el.style.getPropertyValue("--live-runway")).toBe("0px");
    const growth = r.step(el, 16);
    expect(growth?.deficit).toBeGreaterThan(20);
    expect(growth?.moving).toBe(true);
  });

  it("eases text seen for the first time up from nothing", () => {
    const el = text(() => 24);
    const r = new LiveRunway();
    r.hold(el);
    expect(r.step(el, 16)?.deficit).toBeGreaterThan(15);
  });

  it("starts text that took something's place from that height, so the swap moves nothing", () => {
    // The ghost lines a thinking turn holds for its answer were 46px; its first line is 24.
    const el = text(() => 24);
    const r = new LiveRunway();
    r.hold(el, 46);
    expect(total(el, 24)).toBeCloseTo(46);
    expect(r.step(el, 16)?.deficit).toBe(0);
  });

  it("eases shut when the stream ends, then takes its mark off the text", () => {
    const el = text(() => 100);
    const r = new LiveRunway();
    r.jump(el);
    let now = 0;
    let last = total(el, 100);
    let growth = r.step(null, now);
    expect(el.hasAttribute("data-live-runway")).toBe(true);
    while (growth) {
      now += 16;
      growth = r.step(null, now);
      const t = total(el, 100);
      expect(t).toBeLessThanOrEqual(last);
      last = t;
    }
    expect(el.hasAttribute("data-live-runway")).toBe(false);
    expect(el.style.getPropertyValue("--live-runway")).toBe("");
  });

  it("takes text up again from where it stands once its runway eased shut mid-turn", () => {
    const el = text(() => 200);
    const r = new LiveRunway();
    r.jump(el);
    // A tool call: the answer is let go and its runway eases shut.
    let now = 0;
    while (r.step(null, now)) now += 16;
    expect(el.hasAttribute("data-live-runway")).toBe(false);
    // Its words resume: the text already on screen isn't growth, so nothing is held back.
    r.hold(el);
    expect(r.step(el, now + 16)?.deficit).toBe(0);
  });

  it("lands at once on jump, and clears a settled text's runway", () => {
    const el = text(() => 100);
    const r = new LiveRunway();
    r.jump(el);
    expect(el.hasAttribute("data-live-runway")).toBe(true);
    r.jump(null);
    expect(el.hasAttribute("data-live-runway")).toBe(false);
  });

  it("drops the runway of text another answer took over from", () => {
    const first = text(() => 100);
    const second = text(() => 40);
    const r = new LiveRunway();
    r.jump(first);
    r.hold(second);
    expect(first.hasAttribute("data-live-runway")).toBe(false);
    expect(second.hasAttribute("data-live-runway")).toBe(true);
  });

  it("does nothing in a DOM with no layout", () => {
    const el = document.createElement("div");
    document.body.append(el);
    const r = new LiveRunway();
    r.hold(el);
    expect(r.step(el, 16)).toBeNull();
    expect(el.hasAttribute("data-live-runway")).toBe(false);
  });
});

describe("shiftBySubpixel", () => {
  it("shifts by whole device pixels and clears at rest", () => {
    vi.stubGlobal("devicePixelRatio", 2);
    const el = document.createElement("div");
    shiftBySubpixel(el, 0.3);
    expect(el.style.translate).toBe("0 0.5px");
    // Nothing to shift mid-follow keeps the transform, so the box is not re-layered per frame.
    shiftBySubpixel(el, 0.1);
    expect(el.style.translate).toBe("0 0px");
    shiftBySubpixel(el, -0.6);
    expect(el.style.translate).toBe("0 -0.5px");
    shiftBySubpixel(el, null);
    expect(el.style.translate).toBe("");
  });
});

describe("LiveRunway clipping a burst", () => {
  /** Streaming text whose content is laid out: as tall as its text plus its runway, or its
   *  clip while clipped, with its content's own reach read through a Range. */
  function laidOut(height: () => number): HTMLElement {
    const el = document.createElement("div");
    el.append(document.createTextNode("words"));
    document.body.append(el);
    const num = (name: string) => Number.parseFloat(el.style.getPropertyValue(name)) || 0;
    el.getBoundingClientRect = () =>
      ({
        top: 0,
        width: 300,
        height: el.hasAttribute("data-live-clip")
          ? num("--live-clip")
          : height() + (el.hasAttribute("data-live-runway") ? num("--live-runway") : 0),
      }) as DOMRect;
    return el;
  }
  let restore: (() => void) | null = null;
  beforeEach(() => {
    const proto = Range.prototype as Range & { getBoundingClientRect?: () => DOMRect };
    const had = proto.getBoundingClientRect;
    proto.getBoundingClientRect = function (this: Range) {
      const el = this.startContainer as HTMLElement & { textHeight?: () => number };
      const h = el.textHeight?.() ?? 0;
      return { top: 0, bottom: h, height: h } as DOMRect;
    };
    restore = () => {
      proto.getBoundingClientRect = had as () => DOMRect;
    };
  });
  afterEach(() => restore?.());

  function text(h: () => number) {
    const el = laidOut(h) as HTMLElement & { textHeight?: () => number };
    el.textHeight = h;
    return el;
  }

  it("clips lines that land faster than the ease, instead of letting the box jump", () => {
    let h = 100;
    const el = text(() => h);
    const r = new LiveRunway();
    r.jump(el);
    const before = el.getBoundingClientRect().height;
    // Four lines at once: far more than the runway holds.
    h = 200;
    r.hold(el);
    expect(el.hasAttribute("data-live-clip")).toBe(true);
    expect(el.getBoundingClientRect().height).toBeCloseTo(before);
    // Nothing is left short of the foot: the box itself is what grows.
    expect(r.step(el, 16)?.deficit).toBe(0);
  });

  it("grows the clipped box by the pixel until the text shows whole, then lets go of the clip", () => {
    let h = 100;
    const el = text(() => h);
    const r = new LiveRunway();
    r.jump(el);
    h = 200;
    r.hold(el);
    let last = el.getBoundingClientRect().height;
    let now = 0;
    for (let i = 0; i < 400 && el.hasAttribute("data-live-clip"); i++) {
      now += 8;
      r.step(el, now);
      const t = el.getBoundingClientRect().height;
      expect(t).toBeGreaterThanOrEqual(last);
      expect(t - last).toBeLessThan(12);
      last = t;
    }
    expect(el.hasAttribute("data-live-clip")).toBe(false);
    expect(el.style.getPropertyValue("--live-clip")).toBe("");
  });

  it("fades the clipped edge by what is hidden, at most a line", () => {
    let h = 100;
    const el = text(() => h);
    const r = new LiveRunway();
    r.jump(el);
    h = 300;
    r.hold(el);
    const fade = Number.parseFloat(el.style.getPropertyValue("--live-clip-fade"));
    expect(fade).toBeGreaterThan(0);
    expect(fade).toBeLessThanOrEqual(19.2);
  });

  it("takes text up again from where it was let go, so its first burst back is eased", () => {
    let h = 100;
    const el = text(() => h);
    const r = new LiveRunway();
    r.jump(el);
    let now = 0;
    // A tool call: the answer is let go and its runway eases shut.
    while (r.step(null, now)) now += 16;
    // A slice lands as the words resume.
    h = 200;
    r.hold(el);
    expect(el.hasAttribute("data-live-clip")).toBe(true);
    expect(el.getBoundingClientRect().height).toBeCloseTo(100);
  });
});

describe("ShrinkCushion", () => {
  /** A chat whose scroll clamps as its content shrinks, the way a browser's does at layout. */
  function chat(content: () => number, client = 300) {
    const el = document.createElement("div");
    const room = () => Number.parseFloat(el.style.getPropertyValue("--settle-room")) || 0;
    const max = () => Math.max(0, content() + room() - client);
    let top = 0;
    Object.defineProperty(el, "scrollHeight", { get: () => content() + room() });
    Object.defineProperty(el, "clientHeight", { value: client });
    Object.defineProperty(el, "scrollTop", {
      get: () => {
        top = Math.min(top, max());
        return top;
      },
      set: (v: number) => {
        top = Math.max(0, Math.min(v, max()));
      },
    });
    el.getBoundingClientRect = () => ({ top: 0 }) as DOMRect;
    return { el, room };
  }

  it("gives a shrink at the foot back as room and puts the view back where it was", () => {
    let content = 1000;
    const { el, room } = chat(() => content);
    const c = new ShrinkCushion(el);
    el.scrollTop = 700;
    c.hold(700, true);
    // The lanes under the answer stand down: the box clamps.
    content = 800;
    expect(el.scrollTop).toBe(500);
    c.hold(700, true);
    expect(el.scrollTop).toBe(700);
    expect(room()).toBe(200);
  });

  it("eases the room shut frame by frame", () => {
    let content = 1000;
    const { el, room } = chat(() => content);
    const c = new ShrinkCushion(el);
    el.scrollTop = 700;
    c.hold(700, true);
    content = 800;
    c.hold(700, true);
    let last = room();
    let now = 0;
    let g = c.step(now);
    while (g?.moving) {
      now += 16;
      g = c.step(now);
      expect(room()).toBeLessThanOrEqual(last);
      expect(last - room()).toBeLessThan(40);
      last = room();
    }
    expect(room()).toBe(0);
    expect(el.style.getPropertyValue("--settle-room")).toBe("");
  });

  it("takes what went above the line on screen out of the view's place: nothing on it moves", () => {
    let content = 1000;
    let at = 800;
    const line = document.createElement("div");
    const { el, room } = chat(() => content);
    line.getBoundingClientRect = () => ({ top: at - el.scrollTop }) as DOMRect;
    const c = new ShrinkCushion(el, () => line);
    el.scrollTop = 700;
    c.hold(700, true);
    // A 60px marker above the answer stands down.
    content = 940;
    at = 740;
    c.hold(700, true);
    expect(el.scrollTop).toBe(640);
    expect(room()).toBe(0);
    expect(line.getBoundingClientRect().top).toBe(100);
  });

  it("leaves a shrink alone that is not the turn's own", () => {
    let content = 1000;
    const { el, room } = chat(() => content);
    const c = new ShrinkCushion(el);
    el.scrollTop = 700;
    c.hold(700, false);
    content = 800;
    c.hold(700, false);
    expect(el.scrollTop).toBe(500);
    expect(room()).toBe(0);
  });

  it("drops its room at once on reset", () => {
    let content = 1000;
    const { el, room } = chat(() => content);
    const c = new ShrinkCushion(el);
    el.scrollTop = 700;
    c.hold(700, true);
    content = 800;
    c.hold(700, true);
    c.reset();
    expect(room()).toBe(0);
    expect(c.step(16)).toBeNull();
  });
});
