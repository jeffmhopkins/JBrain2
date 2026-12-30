import { renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { GLIDE_MS, growthEasing, stepGrowth, useHeightGlide } from "./heightGlide";

/** A box jsdom can't lay out: its height is stood in, and its animations recorded. */
function box() {
  const el = document.createElement("div");
  let height = 0;
  const glides: { frames: Keyframe[]; cancel: ReturnType<typeof vi.fn> }[] = [];
  el.getBoundingClientRect = () => ({ height }) as DOMRect;
  el.animate = ((frames: Keyframe[]) => {
    const g = { frames, cancel: vi.fn(), onfinish: null };
    glides.push(g);
    return g as unknown as Animation;
  }) as typeof el.animate;
  return {
    ref: { current: el },
    glides,
    setHeight: (h: number) => {
      height = h;
    },
  };
}

describe("useHeightGlide", () => {
  it("glides from the painted height to the new one when the key changes", () => {
    const b = box();
    b.setHeight(200);
    const { rerender } = renderHook(({ k }) => useHeightGlide(b.ref, k), {
      initialProps: { k: "think" },
    });
    expect(b.glides).toHaveLength(0);
    b.setHeight(60);
    rerender({ k: "work" });
    expect(b.glides).toHaveLength(1);
    expect(b.glides[0]?.frames).toEqual([
      { height: "200px", gridTemplateRows: "1fr" },
      { height: "60px", gridTemplateRows: "1fr" },
    ]);
    expect(GLIDE_MS).toBeGreaterThan(200);
  });

  it("starts a switch made mid-glide from where the glide had got to", () => {
    const b = box();
    b.setHeight(200);
    const { rerender } = renderHook(({ k }) => useHeightGlide(b.ref, k), {
      initialProps: { k: "think" },
    });
    b.setHeight(0);
    rerender({ k: "none" });
    b.setHeight(120); // the box reads at its animated height mid-glide
    b.glides[0]?.cancel.mockImplementation(() => b.setHeight(60)); // then at its new one
    rerender({ k: "work" });
    expect(b.glides[0]?.cancel).toHaveBeenCalled();
    expect(b.glides[1]?.frames).toEqual([
      { height: "120px", gridTemplateRows: "1fr" },
      { height: "60px", gridTemplateRows: "1fr" },
    ]);
  });

  it("leaves an unchanged height alone", () => {
    const b = box();
    b.setHeight(80);
    const { rerender } = renderHook(({ k }) => useHeightGlide(b.ref, k), {
      initialProps: { k: "a" },
    });
    rerender({ k: "b" });
    expect(b.glides).toHaveLength(0);
  });

  it("watches a box that mounts after its host", () => {
    const b = box();
    const late: { current: HTMLElement | null } = { current: null };
    const { rerender } = renderHook(({ k }) => useHeightGlide(late, k), {
      initialProps: { k: "none" },
    });
    late.current = b.ref.current;
    b.setHeight(200);
    rerender({ k: "think" }); // mounts open: nothing to glide from yet
    b.setHeight(0);
    rerender({ k: "none" });
    expect(b.glides.at(-1)?.frames[0]).toEqual({ height: "200px", gridTemplateRows: "1fr" });
  });
});

describe("useHeightGlide growth while live", () => {
  let frames: FrameRequestCallback[] = [];
  let clock = 0;
  const tick = () => {
    clock += 16;
    const due = frames;
    frames = [];
    for (const f of due) f(clock);
  };
  beforeEach(() => {
    frames = [];
    vi.stubGlobal("requestAnimationFrame", (f: FrameRequestCallback) => {
      frames.push(f);
      return frames.length;
    });
    vi.stubGlobal("cancelAnimationFrame", () => {});
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  function grown(natural: () => number, live = true) {
    const b = box();
    document.body.append(b.ref.current);
    const hook = renderHook(
      ({ k, n, on }) => useHeightGlide(b.ref, k, { live: on, natural: () => n }),
      { initialProps: { k: "think", n: natural(), on: live } },
    );
    return { b, hook };
  }

  it("holds what it painted when its content grows, then eases to the new height", () => {
    const { b, hook } = grown(() => 100);
    const el = b.ref.current;
    hook.rerender({ k: "think", n: 140, on: true });
    expect(el.style.height).toBe("100px");
    expect(growthEasing()).toBe(true);
    let last = 100;
    for (let i = 0; i < 100 && el.style.height !== ""; i++) {
      tick();
      const h = el.style.height === "" ? 140 : Number.parseFloat(el.style.height);
      expect(h).toBeGreaterThanOrEqual(last);
      expect(h - last).toBeLessThan(12);
      last = h;
    }
    expect(el.style.height).toBe("");
    expect(growthEasing()).toBe(false);
  });

  it("is stepped once a frame, whoever asks first", () => {
    const { b, hook } = grown(() => 100);
    hook.rerender({ k: "think", n: 140, on: true });
    stepGrowth(500);
    const once = b.ref.current.style.height;
    stepGrowth(500);
    expect(b.ref.current.style.height).toBe(once);
  });

  it("takes its height at once when the turn is not live", () => {
    const { b, hook } = grown(() => 100, false);
    hook.rerender({ k: "think", n: 140, on: false });
    expect(b.ref.current.style.height).toBe("");
  });

  it("reads a switch's new height off its content, never off the box", () => {
    const b = box();
    b.setHeight(200);
    const hook = renderHook(
      ({ k, n }) => useHeightGlide(b.ref, k, { live: false, natural: () => n }),
      { initialProps: { k: "think", n: 200 } },
    );
    // Shut, the box would read 0 for the moment it is laid out so: read, it clamped the chat.
    const read = vi.fn(() => ({ height: 0 }) as DOMRect);
    b.ref.current.getBoundingClientRect = read;
    hook.rerender({ k: "none", n: 0 });
    expect(read).not.toHaveBeenCalled();
    expect(b.glides.at(-1)?.frames).toEqual([
      { height: "200px", gridTemplateRows: "1fr" },
      { height: "0px", gridTemplateRows: "1fr" },
    ]);
  });
});
