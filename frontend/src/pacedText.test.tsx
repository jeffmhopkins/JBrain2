import { act, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { paceArrive, paceCut, usePacedText } from "./pacedText";

describe("the pace", () => {
  it("drains a read's new text over the span", () => {
    const p = paceArrive({ shown: 100, rate: 0 }, 400, 3000);
    expect(p.shown).toBe(100);
    expect(p.rate).toBeCloseTo(0.1);
  });

  it("folds what is still owed into the next read's rate", () => {
    const p = paceArrive({ shown: 250, rate: 0.1 }, 550, 3000);
    expect(p.rate).toBeCloseTo(0.1);
  });

  it("shows all but the last stretch of a huge backlog at once", () => {
    const p = paceArrive({ shown: 0, rate: 0 }, 100_000, 3000);
    expect(p.shown).toBe(96_000);
  });

  it("cuts at the end of the word reached, never mid-word", () => {
    const text = "Compiling tokio v1.0\nFinished";
    expect(paceCut(text, 0)).toBe(0);
    expect(paceCut(text, 3.6)).toBe(9);
    expect(paceCut(text, 9)).toBe(9);
    expect(paceCut(text, 22)).toBe(text.length);
    expect(paceCut(text, 999)).toBe(text.length);
  });
});

describe("usePacedText", () => {
  let clock = 1000;
  let frames = new Map<number, FrameRequestCallback>();
  let nextId = 0;
  function step(ms: number) {
    clock += ms;
    const due = [...frames.values()];
    frames = new Map();
    act(() => {
      for (const f of due) f(clock);
    });
  }
  function Probe({ text }: { text: string }) {
    return <pre data-testid="out">{usePacedText(text, 1000)}</pre>;
  }
  const out = (c: HTMLElement) => c.querySelector("pre")?.textContent ?? "";

  beforeEach(() => {
    clock = 1000;
    frames = new Map();
    // The pace runs only where the fade does.
    vi.stubGlobal("Highlight", class extends Set {});
    vi.stubGlobal("CSS", { highlights: new Map() });
    vi.spyOn(performance, "now").mockImplementation(() => clock);
    vi.stubGlobal("requestAnimationFrame", (f: FrameRequestCallback) => {
      nextId += 1;
      frames.set(nextId, f);
      return nextId;
    });
    vi.stubGlobal("cancelAnimationFrame", (id: number) => frames.delete(id));
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("shows the first text whole, then lets growth out over the span", () => {
    const first = "line one\n";
    const more = "aaaa bbbb cccc dddd eeee ffff gggg hhhh iiii jjjj\n";
    const { container, rerender } = render(<Probe text={first} />);
    expect(out(container)).toBe(first);
    rerender(<Probe text={first + more} />);
    expect(out(container)).toBe(first);
    // Stepped by frames, as the browser does.
    for (let t = 0; t < 500; t += 50) step(50);
    const half = out(container);
    expect(half.length).toBeGreaterThan(first.length);
    expect(half.length).toBeLessThan((first + more).length);
    // Cut where a word ends, never inside one.
    const full = first + more;
    expect(/\s/.test(full.charAt(half.length - 1)) || /\s/.test(full.charAt(half.length))).toBe(
      true,
    );
    for (let t = 0; t < 600; t += 50) step(50);
    expect(out(container)).toBe(first + more);
  });

  it("shows a text that starts over whole", () => {
    const { container, rerender } = render(<Probe text="old run output" />);
    rerender(<Probe text="new run" />);
    expect(out(container)).toBe("new run");
  });

  it("shows everything as it lands where the fade does not run", () => {
    vi.unstubAllGlobals();
    const { container, rerender } = render(<Probe text="a" />);
    rerender(<Probe text="a b c d" />);
    expect(out(container)).toBe("a b c d");
  });
});
