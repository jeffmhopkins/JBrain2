import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LINGER_MS, SCROLLING_ATTR, initScrollActivity } from "./scrollActivity";

describe("initScrollActivity", () => {
  let uninstall: () => void;

  beforeEach(() => {
    vi.useFakeTimers();
    uninstall = initScrollActivity();
  });

  afterEach(() => {
    uninstall();
    vi.useRealTimers();
    document.body.innerHTML = "";
    document.documentElement.removeAttribute(SCROLLING_ATTR);
  });

  it("marks an inner scroller while it scrolls and clears it after the linger", () => {
    const list = document.createElement("div");
    document.body.append(list);
    list.dispatchEvent(new Event("scroll"));
    expect(list.hasAttribute(SCROLLING_ATTR)).toBe(true);
    vi.advanceTimersByTime(LINGER_MS);
    expect(list.hasAttribute(SCROLLING_ATTR)).toBe(false);
  });

  it("keeps the mark through a continuing scroll", () => {
    const list = document.createElement("div");
    document.body.append(list);
    list.dispatchEvent(new Event("scroll"));
    vi.advanceTimersByTime(LINGER_MS - 100);
    list.dispatchEvent(new Event("scroll"));
    vi.advanceTimersByTime(LINGER_MS - 100);
    expect(list.hasAttribute(SCROLLING_ATTR)).toBe(true);
    vi.advanceTimersByTime(100);
    expect(list.hasAttribute(SCROLLING_ATTR)).toBe(false);
  });

  it("marks the root element for a scroll of the page itself", () => {
    document.dispatchEvent(new Event("scroll"));
    expect(document.documentElement.hasAttribute(SCROLLING_ATTR)).toBe(true);
  });

  it("times each scroller on its own", () => {
    const a = document.createElement("div");
    const b = document.createElement("div");
    document.body.append(a, b);
    a.dispatchEvent(new Event("scroll"));
    vi.advanceTimersByTime(LINGER_MS - 100);
    b.dispatchEvent(new Event("scroll"));
    vi.advanceTimersByTime(100);
    expect(a.hasAttribute(SCROLLING_ATTR)).toBe(false);
    expect(b.hasAttribute(SCROLLING_ATTR)).toBe(true);
  });

  it("stops listening once uninstalled", () => {
    uninstall();
    const list = document.createElement("div");
    document.body.append(list);
    list.dispatchEvent(new Event("scroll"));
    expect(list.hasAttribute(SCROLLING_ATTR)).toBe(false);
    uninstall = initScrollActivity();
  });
});
