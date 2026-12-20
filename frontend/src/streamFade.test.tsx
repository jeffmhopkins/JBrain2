import { render } from "@testing-library/react";
import { useRef } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { FADE_MS, SPREAD_MS, fadeAlpha, scheduleWords } from "./streamFade";

// jsdom has no Custom Highlight API: a Highlight is a set of Ranges in a named registry.
class FakeHighlight extends Set<Range> {}
let registry: Map<string, FakeHighlight>;
let clock = 1000;
let frames: FrameRequestCallback[] = [];

async function load() {
  vi.resetModules();
  return import("./streamFade");
}

/** Every range now painted, as text, by highlight name. */
function painted(): Record<string, string[]> {
  const out: Record<string, string[]> = {};
  for (const [name, h] of registry) {
    const words = [...h].map((r) => r.toString());
    if (words.length) out[name] = words;
  }
  return out;
}
const fading = () => Object.values(painted()).flat();

function step(ms: number) {
  clock += ms;
  const due = frames;
  frames = [];
  for (const f of due) f(clock);
}

beforeEach(() => {
  registry = new Map();
  clock = 1000;
  frames = [];
  vi.stubGlobal("Highlight", FakeHighlight);
  vi.stubGlobal("CSS", { highlights: registry });
  vi.spyOn(performance, "now").mockImplementation(() => clock);
  vi.stubGlobal("requestAnimationFrame", (f: FrameRequestCallback) => {
    frames.push(f);
    return frames.length;
  });
  vi.stubGlobal("cancelAnimationFrame", () => {});
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("the fade's timing", () => {
  it("eases each word up from transparent over FADE_MS", () => {
    expect(fadeAlpha(-5)).toBe(0);
    expect(fadeAlpha(0)).toBe(0);
    expect(fadeAlpha(FADE_MS / 2)).toBeGreaterThan(0.5);
    expect(fadeAlpha(FADE_MS)).toBe(1);
  });

  it("ripples a burst's words across the spread, its first word at once", () => {
    const w = scheduleWords("one two three four", 10, 100, SPREAD_MS);
    expect(w.map((x) => [x.start, x.end])).toEqual([
      [10, 13],
      [13, 17],
      [17, 23],
      [23, 28],
    ]);
    expect(w[0]?.t0).toBe(100);
    expect(w[3]?.t0).toBe(100 + (SPREAD_MS * 3) / 4);
  });
});

describe("useStreamFade", () => {
  it("shows text at once and fades only the words that just arrived", async () => {
    const { useStreamFade } = await load();
    function Box({ text, live }: { text: string; live: boolean }) {
      const ref = useRef<HTMLParagraphElement>(null);
      useStreamFade(ref, live, text);
      return <p ref={ref}>{text}</p>;
    }
    const { container, rerender } = render(<Box text="Hello there" live />);
    expect(container.textContent).toBe("Hello there");
    expect(fading()).toEqual(["Hello", " there"]);
    step(FADE_MS + SPREAD_MS);
    expect(fading()).toEqual([]);

    rerender(<Box text="Hello there, friend" live />);
    // Nothing held back: every character is in the DOM, only its colour eases.
    expect(container.textContent).toBe("Hello there, friend");
    expect(fading()).toEqual([",", " friend"]);

    // The stream settling ends the fade at once.
    rerender(<Box text="Hello there, friend" live={false} />);
    expect(fading()).toEqual([]);
  });

  it("paints a word in more opaque steps as it ages, under its own text colour", async () => {
    const { useStreamFade } = await load();
    function Box({ text }: { text: string }) {
      const ref = useRef<HTMLDivElement>(null);
      useStreamFade(ref, true, text, { fadeExisting: false });
      return <div ref={ref}>{text}</div>;
    }
    const { rerender } = render(<Box text="a" />);
    rerender(<Box text="a b" />);
    const first = Object.keys(painted());
    expect(first).toEqual(["sf-0-0"]);
    step(FADE_MS / 2);
    const later = Object.keys(painted())[0] ?? "";
    expect(Number(later.split("-")[2])).toBeGreaterThan(3);
  });

  it("brings a tool's writing up in half the reply's time", async () => {
    const { useStreamFade, TOOL_FADE_MS } = await load();
    expect(TOOL_FADE_MS).toBe(FADE_MS / 2);
    function ToolText({ text }: { text: string }) {
      const ref = useRef<HTMLDivElement>(null);
      useStreamFade(ref, true, text, { fadeExisting: false, fadeMs: TOOL_FADE_MS });
      return <div ref={ref}>{text}</div>;
    }
    const { rerender } = render(<ToolText text="a" />);
    rerender(<ToolText text="a b" />);
    expect(fading()).toEqual([" b"]);
    step(TOOL_FADE_MS + 1);
    expect(fading()).toEqual([]);
  });

  it("counts a trimmed text by its running total, fading its newest end", async () => {
    const { useStreamFade } = await load();
    function Tail({ text, total }: { text: string; total: number }) {
      const ref = useRef<HTMLSpanElement>(null);
      useStreamFade(ref, true, text, { total, fadeExisting: false });
      return <span ref={ref}>{text}</span>;
    }
    const { rerender } = render(<Tail text="look at the" total={11} />);
    expect(fading()).toEqual([]);
    // The front was trimmed as the end grew: eight new characters, fewer than the length grew.
    rerender(<Tail text="at the gateway" total={19} />);
    expect(fading().join("")).toBe(" gateway");
  });

  it("starts over, fading nothing, when the text is replaced rather than grown", async () => {
    const { useStreamFade } = await load();
    function Box({ text }: { text: string }) {
      const ref = useRef<HTMLDivElement>(null);
      useStreamFade(ref, true, text, { fadeExisting: false });
      return <div ref={ref}>{text}</div>;
    }
    const { rerender } = render(<Box text="a long first draft" />);
    rerender(<Box text="revised" />);
    expect(fading()).toEqual([]);
    rerender(<Box text="revised again" />);
    expect(fading()).toEqual([" again"]);
  });

  it("leaves the text alone when motion is reduced", async () => {
    vi.stubGlobal("matchMedia", () => ({ matches: true }));
    const { useStreamFade } = await load();
    function Box({ text }: { text: string }) {
      const ref = useRef<HTMLDivElement>(null);
      useStreamFade(ref, true, text);
      return <div ref={ref}>{text}</div>;
    }
    const { container } = render(<Box text="no fade here" />);
    expect(container.textContent).toBe("no fade here");
    expect(fading()).toEqual([]);
  });
});
