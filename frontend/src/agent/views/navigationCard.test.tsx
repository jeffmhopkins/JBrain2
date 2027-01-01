import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ShareModeContext } from "../shareMode";
import { AUTO_OPEN_MS, navigationData } from "./navigationCard";
import { ToolView } from "./registry";

const URL_ =
  "https://www.google.com/maps/dir/?api=1&destination=6+Elm+Street%2C+Charlotte&travelmode=driving&dir_action=navigate";

function data(over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    name: "6 Elm Street",
    address: "6 Elm Street, Charlotte, North Carolina 28202",
    distance_m: 4023,
    bearing: "NE",
    mode: "driving",
    url: URL_,
    issued_at: new Date().toISOString(),
    ...over,
  };
}

function show(d: Record<string, unknown>, shared = false) {
  return render(
    <ShareModeContext.Provider value={shared}>
      <ToolView payload={{ view: "navigation_card", surface: "inline", data: d, refs: [] }} />
    </ShareModeContext.Provider>,
  );
}

const ua = navigator.userAgent;

function asApp(on: boolean) {
  Object.defineProperty(navigator, "userAgent", {
    value: on ? `${ua} JBrainOwner/412` : ua,
    configurable: true,
  });
}

describe("navigation_card", () => {
  let assign: ReturnType<typeof vi.fn>;
  beforeEach(() => {
    localStorage.clear();
    assign = vi.fn();
    Object.defineProperty(window, "location", {
      value: { ...window.location, assign },
      configurable: true,
      writable: true,
    });
  });
  afterEach(() => {
    cleanup();
    asApp(false);
  });

  it("names the place and links Start to Google Maps", () => {
    show(data());
    expect(screen.getByText("6 Elm Street")).toBeTruthy();
    expect(screen.getByText("2.5 mi NE")).toBeTruthy();
    const go = screen.getByRole("link", { name: "Start navigation" });
    expect(go.getAttribute("href")).toBe(URL_);
    expect(go.getAttribute("target")).toBe("_blank");
  });

  it("opens Maps by itself in the owner's app, once", () => {
    asApp(true);
    const d = data();
    show(d);
    expect(assign).toHaveBeenCalledWith(URL_);
    expect(screen.getByRole("link", { name: "Open Google Maps again" })).toBeTruthy();
    cleanup();
    show(d);
    expect(assign).toHaveBeenCalledTimes(1);
  });

  it("a reload after a second card opens neither again", () => {
    asApp(true);
    const first = data();
    const second = data({ url: `${URL_}&x=2`, issued_at: new Date(Date.now() + 1).toISOString() });
    show(first);
    cleanup();
    show(second);
    expect(assign).toHaveBeenCalledTimes(2);
    cleanup();
    show(first);
    show(second);
    expect(assign).toHaveBeenCalledTimes(2);
  });

  it("never launches from a reopened chat or outside the app", () => {
    asApp(true);
    show(data({ issued_at: new Date(Date.now() - AUTO_OPEN_MS - 1000).toISOString() }));
    cleanup();
    asApp(false);
    show(data());
    expect(assign).not.toHaveBeenCalled();
  });

  it("refuses a link that isn't Google Maps directions", () => {
    asApp(true);
    const { container } = show(data({ url: "https://evil.example/maps" }));
    expect(container.querySelector(".tv-nav")).toBeNull();
    expect(assign).not.toHaveBeenCalled();
    expect(navigationData(data({ url: "javascript:alert(1)" }))).toBeNull();
  });

  it("is withheld from a shared chat and never launches there", () => {
    asApp(true);
    show(data(), true);
    expect(screen.getByText("Directions not included in shared chats")).toBeTruthy();
    expect(assign).not.toHaveBeenCalled();
  });
});
