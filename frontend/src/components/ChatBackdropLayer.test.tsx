import { act, cleanup, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ChatBackdropLayer, FADE_MS, forgetLastBackdrop } from "./ChatBackdropLayer";

// Pictures "load" when the test says so.
const pending = new Map<string, () => void>();
class FakeImage {
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  complete = false;
  set src(url: string) {
    pending.set(url, () => this.onload?.());
  }
}

function load(url: string) {
  act(() => pending.get(url)?.());
}

async function frames() {
  // The preload's promise settles, then the two animation frames run.
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
    vi.advanceTimersByTime(40);
  });
}

const pics = () =>
  [...document.querySelectorAll<HTMLElement>(".fb-bgl-pic")].map((el) => ({
    url: el.style.backgroundImage.match(/url\("([^"]+)"\)/)?.[1],
    shown: el.classList.contains("shown"),
  }));

let reduced = false;
beforeEach(() => {
  forgetLastBackdrop();
  pending.clear();
  reduced = false;
  vi.useFakeTimers({ toFake: ["setTimeout"] });
  vi.stubGlobal("requestAnimationFrame", (cb: () => void) => setTimeout(cb, 16));
  vi.stubGlobal("Image", FakeImage);
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: reduced && q.includes("reduce") }));
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("ChatBackdropLayer", () => {
  it("fades in from the last view's picture when another view mounts its own", async () => {
    // Entry's notes list takes over from Research in one commit: it starts on Research's
    // picture.
    const { rerender } = render(
      <ChatBackdropLayer key="research" backdrop={{ url: "/a", dim: 40 }} />,
    );
    rerender(<ChatBackdropLayer key="notes" backdrop={{ url: "/n", dim: 40 }} />);
    expect(pics()).toEqual([{ url: "/a", shown: true }]);
    load("/n");
    await frames();
    expect(pics()).toEqual([
      { url: "/a", shown: true },
      { url: "/n", shown: true },
    ]);
    await act(async () => {
      vi.advanceTimersByTime(FADE_MS);
    });
    expect(pics()).toEqual([{ url: "/n", shown: true }]);
  });

  it("forgets the last picture once no layer is left", () => {
    render(<ChatBackdropLayer backdrop={{ url: "/a", dim: 40 }} />);
    cleanup();
    // A theme without pictures came between: the next layer starts on its own.
    render(<ChatBackdropLayer backdrop={{ url: "/z", dim: 40 }} />);
    expect(pics()).toEqual([{ url: "/z", shown: true }]);
  });

  it("fades a new picture in over the old one only once it has loaded", async () => {
    const { rerender } = render(<ChatBackdropLayer backdrop={{ url: "/a", dim: 40 }} />);
    expect(pics()).toEqual([{ url: "/a", shown: true }]);
    rerender(<ChatBackdropLayer backdrop={{ url: "/b", dim: 40 }} />);
    // Not loaded yet: the old picture stays, alone.
    expect(pics()).toEqual([{ url: "/a", shown: true }]);
    load("/b");
    await frames();
    expect(pics()).toEqual([
      { url: "/a", shown: true },
      { url: "/b", shown: true },
    ]);
    await act(async () => {
      vi.advanceTimersByTime(FADE_MS);
    });
    expect(pics()).toEqual([{ url: "/b", shown: true }]);
  });

  it("skips a picture passed over before it loaded", async () => {
    const { rerender } = render(<ChatBackdropLayer backdrop={{ url: "/a", dim: 40 }} />);
    rerender(<ChatBackdropLayer backdrop={{ url: "/b", dim: 40 }} />);
    rerender(<ChatBackdropLayer backdrop={{ url: "/c", dim: 40 }} />);
    load("/b");
    await frames();
    expect(pics().map((p) => p.url)).toEqual(["/a"]);
    load("/c");
    await frames();
    await act(async () => {
      vi.advanceTimersByTime(FADE_MS);
    });
    expect(pics()).toEqual([{ url: "/c", shown: true }]);
  });

  it("changes the darkness in place, and swaps at once with reduced motion", async () => {
    reduced = true;
    const { rerender } = render(<ChatBackdropLayer backdrop={{ url: "/a", dim: 40 }} />);
    rerender(<ChatBackdropLayer backdrop={{ url: "/a", dim: 70 }} />);
    const el = document.querySelector<HTMLElement>(".fb-bgl-pic");
    expect(el?.style.getPropertyValue("--bg-dim")).toBe("70%");
    rerender(<ChatBackdropLayer backdrop={{ url: "/b", dim: 70 }} />);
    load("/b");
    await frames();
    await act(async () => {
      vi.advanceTimersByTime(0);
    });
    expect(pics()).toEqual([{ url: "/b", shown: true }]);
  });

  it("shows a picture coming back mid-fade once, and stops cleanly when unmounted", async () => {
    const { rerender, unmount } = render(<ChatBackdropLayer backdrop={{ url: "/a", dim: 40 }} />);
    rerender(<ChatBackdropLayer backdrop={{ url: "/b", dim: 40 }} />);
    load("/b");
    await frames();
    rerender(<ChatBackdropLayer backdrop={{ url: "/a", dim: 40 }} />);
    load("/a");
    await frames();
    expect(pics().map((p) => p.url)).toEqual(["/b", "/a"]);
    await act(async () => {
      vi.advanceTimersByTime(FADE_MS);
    });
    expect(pics()).toEqual([{ url: "/a", shown: true }]);
    rerender(<ChatBackdropLayer backdrop={{ url: "/c", dim: 40 }} />);
    unmount();
    load("/c");
    await frames();
    expect(vi.getTimerCount()).toBe(0);
  });
});
