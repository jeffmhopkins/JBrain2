import { readFileSync } from "node:fs";
import { afterEach, describe, expect, it, vi } from "vitest";
import { followPaddingEase } from "./FullBrainSurface";

// jsdom lays nothing out, so the room rule is read from the stylesheet.
const CSS = readFileSync("src/styles.css", "utf8");

function pad(el: HTMLElement, type: string, propertyName = "padding-bottom"): void {
  const e = new Event(type) as TransitionEvent;
  Object.defineProperty(e, "propertyName", { value: propertyName });
  el.dispatchEvent(e);
}

describe("status line room", () => {
  it("is reserved only while the status line is up", () => {
    // Reserved for good, it left an empty band over the box once the line faded.
    expect(CSS).not.toMatch(/:has\(> \.dock-float\) \{\s*--status-room/);
    expect(CSS).toMatch(/:has\(> \.dock-float\):has\(\.fb-status\) \{\s*--status-room/);
  });

  it("eases the chat's foot padding", () => {
    const at = CSS.indexOf(".fb-shell .fb-chat {");
    expect(CSS.slice(at, CSS.indexOf("}", at))).toMatch(/transition: padding-bottom/);
  });
});

describe("followPaddingEase", () => {
  afterEach(() => vi.useRealTimers());

  it("re-pins every frame of the ease while the reader is at the foot", () => {
    vi.useFakeTimers({ toFake: ["requestAnimationFrame", "cancelAnimationFrame"] });
    const el = document.createElement("div");
    const follow = vi.fn();
    const dispose = followPaddingEase(el, () => true, follow);
    pad(el, "transitionrun");
    vi.advanceTimersByTime(16 * 3);
    expect(follow.mock.calls.length).toBeGreaterThanOrEqual(3);
    pad(el, "transitionend");
    const settled = follow.mock.calls.length;
    vi.advanceTimersByTime(16 * 3);
    expect(follow.mock.calls.length).toBe(settled);
    dispose();
  });

  it("leaves a reader who scrolled up where they are", () => {
    vi.useFakeTimers({ toFake: ["requestAnimationFrame", "cancelAnimationFrame"] });
    const el = document.createElement("div");
    const follow = vi.fn();
    followPaddingEase(el, () => false, follow);
    pad(el, "transitionrun");
    vi.advanceTimersByTime(16 * 3);
    pad(el, "transitionend");
    expect(follow).not.toHaveBeenCalled();
  });

  it("ignores other transitions and stops listening once disposed", () => {
    vi.useFakeTimers({ toFake: ["requestAnimationFrame", "cancelAnimationFrame"] });
    const el = document.createElement("div");
    const follow = vi.fn();
    const dispose = followPaddingEase(el, () => true, follow);
    pad(el, "transitionrun", "opacity");
    vi.advanceTimersByTime(16 * 3);
    expect(follow).not.toHaveBeenCalled();
    dispose();
    pad(el, "transitionrun");
    vi.advanceTimersByTime(16 * 3);
    expect(follow).not.toHaveBeenCalled();
  });
});
