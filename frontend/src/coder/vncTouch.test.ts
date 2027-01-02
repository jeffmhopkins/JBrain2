import { describe, expect, it } from "vitest";
import { type DeskLayout, type DeskSurface, type Pt, TouchDesk } from "./vncTouch";

// A 1280×800 desktop fit into a 320-wide pane: 4 desktop pixels per frame pixel.
const LAYOUT: DeskLayout = {
  boxW: 320,
  boxH: 200,
  canvasX: 0,
  canvasY: 0,
  canvasW: 320,
  canvasH: 200,
  fbW: 1280,
  fbH: 800,
};

function rig(initial: DeskLayout | null = LAYOUT) {
  let layout = initial;
  let t = 0;
  const timers: { at: number; fn: () => void; live: boolean }[] = [];
  const mouse: [string, number, number, number, number][] = [];
  const wheels: number[] = [];
  const views: [number, number, number][] = [];
  const levels: number[] = [];
  let pointer: { x: number; y: number } | null = null;
  const s: DeskSurface = {
    layout: () => layout,
    setView: (z, tx, ty) => views.push([z, tx, ty]),
    mouse: (k, x, y, b, btn) => mouse.push([k, Math.round(x), Math.round(y), b, btn]),
    wheel: (_x, _y, dy, buttons) => wheels.push(buttons ? -dy : dy),
    pointer: (at) => {
      pointer = at;
    },
    zoomed: (l) => levels.push(l),
    now: () => t,
    after: (ms, fn) => {
      const timer = { at: t + ms, fn, live: true };
      timers.push(timer);
      return () => {
        timer.live = false;
      };
    },
  };
  const desk = new TouchDesk(s);
  const tick = (ms: number) => {
    t += ms;
    for (const timer of timers) {
      if (timer.live && timer.at <= t) {
        timer.live = false;
        timer.fn();
      }
    }
  };
  const p = (x: number, y: number, id = 1): Pt => ({ id, x, y });
  return {
    setLayout: (l: DeskLayout) => {
      layout = l;
    },
    desk,
    mouse,
    wheels,
    views,
    levels,
    tick,
    p,
    pointer: () => pointer,
    kinds: () => mouse.map((m) => m[0]),
  };
}

describe("TouchDesk, trackpad", () => {
  it("clicks where the pointer is on a tap, not where the finger lands", () => {
    const r = rig();
    r.desk.setControl(true);
    r.desk.down([r.p(10, 10)]);
    r.tick(80);
    r.desk.up([]);
    expect(r.mouse).toEqual([
      ["mousedown", 640, 400, 1, 0],
      ["mouseup", 640, 400, 0, 0],
    ]);
    expect(r.pointer()).toEqual({ x: 160, y: 100 });
  });

  it("steers slowly under a slow finger and keeps the pointer on the desktop", () => {
    const r = rig();
    r.desk.setControl(true);
    r.desk.down([r.p(100, 100)]);
    r.tick(100);
    r.desk.move([r.p(112, 100)]);
    r.tick(100);
    r.desk.move([r.p(124, 100)]);
    r.desk.up([]);
    const moves = r.mouse.filter((m) => m[0] === "mousemove");
    // 12 frame px at 0.12 px/ms: gain under 1, so under 48 desktop px a step.
    expect(moves.length).toBe(2);
    const step = (moves[1]?.[1] ?? 0) - (moves[0]?.[1] ?? 0);
    expect(step).toBeGreaterThan(0);
    expect(step).toBeLessThan(48);
    expect(r.kinds()).not.toContain("mousedown");
    r.desk.down([r.p(0, 0)]);
    r.tick(1);
    r.desk.move([r.p(-5000, -5000)]);
    expect(r.mouse.at(-1)?.slice(1, 3)).toEqual([0, 0]);
  });

  it("holds the left button across slides until let go, and a tap does not drop it", () => {
    const r = rig();
    r.desk.setControl(true);
    r.desk.hold(true);
    r.desk.hold(true);
    r.desk.down([r.p(50, 50)]);
    r.tick(50);
    r.desk.move([r.p(80, 50)]);
    r.desk.up([]);
    r.desk.down([r.p(50, 50)]);
    r.tick(50);
    r.desk.up([]);
    r.desk.hold(false);
    expect(r.kinds()).toEqual(["mousedown", "mousemove", "mouseup"]);
    expect(r.mouse[1]?.[3]).toBe(1);
  });

  it("right-clicks on a two-finger tap, at the pointer", () => {
    const r = rig();
    r.desk.setControl(true);
    r.desk.down([r.p(10, 10, 1)]);
    r.desk.down([r.p(10, 10, 1), r.p(60, 10, 2)]);
    r.tick(100);
    r.desk.up([r.p(10, 10, 1)]);
    r.desk.up([]);
    expect(r.mouse).toEqual([
      ["mousedown", 640, 400, 2, 2],
      ["mouseup", 640, 400, 0, 2],
    ]);
  });

  it("sends nothing while only watching, but still zooms", () => {
    const r = rig();
    r.desk.down([r.p(10, 10)]);
    r.tick(50);
    r.desk.up([]);
    r.desk.down([r.p(100, 100, 1), r.p(140, 100, 2)]);
    r.desk.move([r.p(80, 100, 1), r.p(160, 100, 2)]);
    r.desk.up([]);
    r.desk.click("left");
    expect(r.mouse).toEqual([]);
    expect(r.levels.at(-1)).toBe(2);
    expect(r.pointer()).toBeNull();
  });

  it("does nothing before the desktop has drawn", () => {
    const r = rig(null);
    r.desk.setControl(true);
    r.desk.click("left");
    r.desk.hold(true);
    r.desk.down([r.p(10, 10)]);
    r.tick(50);
    r.desk.move([r.p(40, 10)]);
    r.desk.up([]);
    r.desk.centerOn(10, 10);
    expect(r.mouse).toEqual([]);
  });
});

describe("TouchDesk, zoom", () => {
  it("pinches around the fingers' midpoint, stays inside the desktop, and fits back", () => {
    const r = rig();
    r.desk.down([r.p(100, 100, 1), r.p(140, 100, 2)]);
    r.desk.move([r.p(80, 100, 1), r.p(160, 100, 2)]);
    // 2× about (120, 100): the spot under the midpoint stays put.
    expect(r.views.at(-1)).toEqual([2, -120, -100]);
    r.desk.move([r.p(0, 100, 1), r.p(1000, 100, 2)]);
    expect(r.views.at(-1)?.[0]).toBe(5);
    r.desk.up([]);
    expect(r.desk.view().zoom).toBe(5);
    r.desk.fit();
    expect(r.views.at(-1)).toEqual([1, 0, 0]);
    expect(r.levels.at(-1)).toBe(1);
  });

  it("scrolls the desktop when two fingers travel together", () => {
    const r = rig();
    r.desk.setControl(true);
    r.desk.down([r.p(100, 100, 1), r.p(140, 100, 2)]);
    r.desk.move([r.p(100, 80, 1), r.p(140, 80, 2)]);
    r.desk.move([r.p(100, 70, 1), r.p(140, 70, 2)]);
    r.desk.up([r.p(100, 70, 1)]);
    // The leftover finger is spent: it neither clicks nor steers.
    r.desk.move([r.p(150, 70, 1)]);
    r.desk.up([]);
    expect(r.wheels).toEqual([40, 20]);
    expect(r.mouse).toEqual([]);
  });

  it("follows the steered pointer to the pane's edge when zoomed", () => {
    const r = rig();
    r.desk.setControl(true);
    r.desk.down([r.p(100, 100, 1), r.p(140, 100, 2)]);
    r.desk.move([r.p(80, 100, 1), r.p(160, 100, 2)]);
    r.desk.up([]);
    const before = r.desk.view().tx;
    r.desk.down([r.p(100, 100)]);
    for (let i = 1; i <= 20; i++) {
      r.tick(16);
      r.desk.move([r.p(100 + i * 20, 100)]);
    }
    expect(r.desk.view().tx).toBeLessThan(before);
    expect(r.pointer()?.x).toBeLessThanOrEqual(320);
  });

  it("centers on a spot the minimap asks for and refits on a resize", () => {
    const r = rig();
    r.desk.down([r.p(100, 100, 1), r.p(140, 100, 2)]);
    r.desk.move([r.p(80, 100, 1), r.p(160, 100, 2)]);
    r.desk.up([]);
    r.desk.centerOn(300, 190);
    // Clamped: the desktop's corner meets the pane's.
    expect(r.views.at(-1)).toEqual([2, -320, -200]);
    // The strip appearing shrinks the pane: the zoom stays, re-clamped to the new box.
    r.setLayout({ ...LAYOUT, boxH: 160 });
    r.desk.resized();
    expect(r.views.at(-1)).toEqual([2, -320, -160]);
    // A desktop of a new size starts over.
    r.setLayout({ ...LAYOUT, fbW: 1920, fbH: 1080 });
    r.desk.resized();
    expect(r.views.at(-1)).toEqual([1, 0, 0]);
  });

  it("snaps a pinch that barely moved back to fit", () => {
    const r = rig();
    r.desk.down([r.p(100, 100, 1), r.p(200, 100, 2)]);
    r.desk.move([r.p(93, 100, 1), r.p(207, 100, 2)]);
    r.desk.move([r.p(98, 100, 1), r.p(202, 100, 2)]);
    expect(r.views.at(-1)).toEqual([1, 0, 0]);
    expect(r.levels.at(-1)).toBe(1);
  });

  it("pans the zoomed view under one finger while only watching", () => {
    const r = rig();
    r.desk.down([r.p(100, 100, 1), r.p(140, 100, 2)]);
    r.desk.move([r.p(80, 100, 1), r.p(160, 100, 2)]);
    r.desk.up([]);
    r.desk.down([r.p(100, 100)]);
    r.tick(20);
    r.desk.move([r.p(130, 110)]);
    r.desk.move([r.p(150, 120)]);
    r.desk.up([]);
    expect(r.views.at(-1)).toEqual([2, -70, -80]);
    expect(r.mouse).toEqual([]);
  });

  it("keeps a held button down through a scroll", () => {
    const r = rig();
    r.desk.setControl(true);
    r.desk.hold(true);
    r.desk.down([r.p(100, 100, 1), r.p(140, 100, 2)]);
    r.desk.move([r.p(100, 80, 1), r.p(140, 80, 2)]);
    // The rig negates a wheel that carried buttons.
    expect(r.wheels).toEqual([-40]);
  });

  it("never clicks for touches the system canceled", () => {
    const r = rig();
    r.desk.setControl(true);
    r.desk.down([r.p(10, 10)]);
    r.desk.up([], true);
    r.desk.down([r.p(10, 10, 1), r.p(60, 10, 2)]);
    r.desk.up([], true);
    r.desk.setMode("tap");
    r.desk.down([r.p(20, 30)]);
    r.tick(30);
    r.desk.move([r.p(40, 30)]);
    r.desk.up([], true);
    // Only the drag's own press and its let-go: no click of either button.
    expect(r.kinds()).toEqual(["mousemove", "mousedown", "mousemove", "mouseup"]);
    r.desk.down([r.p(20, 30)]);
    r.tick(50);
    r.desk.up([]);
    expect(r.kinds().slice(-2)).toEqual(["mousedown", "mouseup"]);
  });
});

describe("TouchDesk, tap", () => {
  it("clicks where the finger lands", () => {
    const r = rig();
    r.desk.setControl(true);
    r.desk.setMode("tap");
    r.desk.down([r.p(20, 30)]);
    r.tick(60);
    r.desk.up([]);
    expect(r.mouse).toEqual([
      ["mousedown", 80, 120, 1, 0],
      ["mouseup", 80, 120, 0, 0],
    ]);
  });

  it("drags from where the finger pressed to where it lifts", () => {
    const r = rig();
    r.desk.setControl(true);
    r.desk.setMode("tap");
    r.desk.down([r.p(20, 30)]);
    r.tick(30);
    r.desk.move([r.p(40, 30)]);
    r.desk.up([]);
    expect(r.mouse).toEqual([
      ["mousemove", 80, 120, 0, 0],
      ["mousedown", 80, 120, 1, 0],
      ["mousemove", 160, 120, 1, 0],
      ["mouseup", 160, 120, 0, 0],
    ]);
  });

  it("right-clicks on a long press, and between the fingers on a two-finger tap", () => {
    const r = rig();
    r.desk.setControl(true);
    r.desk.setMode("tap");
    r.desk.down([r.p(20, 30)]);
    r.tick(600);
    r.desk.up([]);
    r.desk.down([r.p(100, 100, 1), r.p(120, 100, 2)]);
    r.tick(50);
    r.desk.up([]);
    expect(r.mouse).toEqual([
      ["mousedown", 80, 120, 2, 2],
      ["mouseup", 80, 120, 0, 2],
      ["mousedown", 440, 400, 2, 2],
      ["mouseup", 440, 400, 0, 2],
    ]);
  });

  it("lets go of a drag when a second finger lands or control is given back", () => {
    const r = rig();
    r.desk.setControl(true);
    r.desk.setMode("tap");
    r.desk.down([r.p(20, 30)]);
    r.tick(30);
    r.desk.move([r.p(40, 30)]);
    r.desk.down([r.p(40, 30, 1), r.p(80, 30, 2)]);
    expect(r.kinds().at(-1)).toBe("mouseup");
    r.tick(400);
    r.desk.up([]);
    r.desk.hold(true);
    r.desk.setControl(false);
    expect(r.mouse.at(-1)).toEqual(["mouseup", 160, 120, 0, 0]);
    expect(r.pointer()).toBeNull();
  });

  it("drops a drag in progress on a switch of mode", () => {
    const r = rig();
    r.desk.setControl(true);
    r.desk.setMode("tap");
    r.desk.down([r.p(20, 30)]);
    r.tick(30);
    r.desk.move([r.p(40, 30)]);
    r.desk.setMode("trackpad");
    expect(r.kinds().at(-1)).toBe("mouseup");
  });
});
