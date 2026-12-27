import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  currentThemeId,
  getOwnThemes,
  getSystemPair,
  getThemePref,
  initTheme,
  previewColors,
  repaint,
  resolveTheme,
  setOwnThemes,
  setSystemPair,
  setThemePref,
} from "./theme";
import { BUILTIN_THEMES, type Colors } from "./themeColors";

type ChangeListener = (event: { matches: boolean }) => void;

function stubMatchMedia(initial: boolean) {
  const listeners: ChangeListener[] = [];
  let dark = initial;
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: query.includes("dark") ? dark : false,
    media: query,
    addEventListener: (_type: string, listener: ChangeListener) => listeners.push(listener),
    removeEventListener: () => {},
  }));
  return {
    fireChange: (matches: boolean) => {
      dark = matches;
      for (const listener of listeners) listener({ matches });
    },
  };
}

describe("theme manager", () => {
  beforeEach(() => {
    localStorage.clear();
    document.documentElement.removeAttribute("data-theme");
    document.documentElement.removeAttribute("style");
    document.head.querySelector('meta[name="theme-color"]')?.remove();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("resolves system preference when no override is stored", () => {
    expect(resolveTheme("system", true)).toBe("dark");
    expect(resolveTheme("system", false)).toBe("light");
    expect(resolveTheme("dark", false)).toBe("dark");
    expect(resolveTheme("light", true)).toBe("light");
    expect(resolveTheme("dark-bright", false)).toBe("dark-bright");
  });

  it("defaults to system and persists explicit picks", () => {
    stubMatchMedia(true);
    expect(getThemePref()).toBe("system");

    setThemePref("light");
    expect(getThemePref()).toBe("light");
    expect(localStorage.getItem("jbrain.theme")).toBe("light");

    // Back to system clears the override entirely.
    setThemePref("system");
    expect(localStorage.getItem("jbrain.theme")).toBeNull();
  });

  it("applies data-theme and the theme-color meta", () => {
    stubMatchMedia(true);
    setThemePref("light");
    expect(document.documentElement.dataset.theme).toBe("light");
    const meta = document.head.querySelector<HTMLMetaElement>('meta[name="theme-color"]');
    expect(meta?.content).toBe("#f7f7f5");

    setThemePref("dark");
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(meta?.content).toBe("#0e0f11");

    // Dark+ shares the dark background but is its own data-theme.
    setThemePref("dark-bright");
    expect(document.documentElement.dataset.theme).toBe("dark-bright");
    expect(meta?.content).toBe("#0e0f11");
    expect(localStorage.getItem("jbrain.theme")).toBe("dark-bright");
  });

  it("follows OS changes only while the pref is system", () => {
    const media = stubMatchMedia(false);
    initTheme();
    expect(document.documentElement.dataset.theme).toBe("light");

    media.fireChange(true);
    expect(document.documentElement.dataset.theme).toBe("dark");

    setThemePref("light");
    media.fireChange(false);
    media.fireChange(true);
    expect(document.documentElement.dataset.theme).toBe("light");
  });

  it("uses an unpersisted fallback only while nothing is stored", () => {
    const media = stubMatchMedia(false);
    initTheme("dark-bright");
    expect(document.documentElement.dataset.theme).toBe("dark-bright");
    expect(localStorage.getItem("jbrain.theme")).toBeNull();
    media.fireChange(true);
    expect(document.documentElement.dataset.theme).toBe("dark-bright");

    localStorage.setItem("jbrain.theme", "light");
    initTheme("dark-bright");
    expect(document.documentElement.dataset.theme).toBe("light");
  });

  const WARM: Colors = {
    ...(BUILTIN_THEMES[0]?.colors as Colors),
    bg: "#100d0b",
    steel: "#d0a070",
  };
  const PAPERISH: Colors = { ...(BUILTIN_THEMES[2]?.colors as Colors), bg: "#f4efe6" };
  const root = () => document.documentElement;

  it("paints an own theme inline over the dark or light rules, and clears it again", () => {
    stubMatchMedia(true);
    setOwnThemes([{ id: "mine-a", name: "Warm", colors: WARM }]);
    setThemePref("mine-a");
    expect(root().dataset.theme).toBe("dark");
    expect(root().style.getPropertyValue("--bg")).toBe("#100d0b");
    expect(root().style.getPropertyValue("--steel-tint")).toBe("rgba(208, 160, 112, 0.13)");
    expect(root().style.getPropertyValue("--steel-text")).toBe("#d0a070");
    expect(document.head.querySelector<HTMLMetaElement>('meta[name="theme-color"]')?.content).toBe(
      "#100d0b",
    );

    // Back on a stylesheet theme, nothing inline is left to shadow tokens.css.
    setThemePref("dark-bright");
    expect(root().dataset.theme).toBe("dark-bright");
    expect(root().getAttribute("style") ?? "").not.toContain("--");
  });

  it("puts a light own theme under the light rules and deepens its accent words", () => {
    stubMatchMedia(true);
    setOwnThemes([{ id: "mine-p", name: "Paperish", colors: PAPERISH }]);
    setThemePref("mine-p");
    expect(root().dataset.theme).toBe("light");
    expect(root().style.getPropertyValue("--ok-text")).toContain("color-mix");
    expect(root().style.getPropertyValue("--surface-composer")).toBe(PAPERISH.surface);
  });

  it("the new built-ins paint inline too", () => {
    stubMatchMedia(true);
    setThemePref("midnight");
    expect(root().dataset.theme).toBe("dark");
    expect(root().style.getPropertyValue("--bg")).toBe("#0b1018");
    setThemePref("paper");
    expect(root().dataset.theme).toBe("light");
  });

  it("follows the phone between the dark and light picks", () => {
    const media = stubMatchMedia(true);
    initTheme();
    setSystemPair({ dark: "midnight", light: "paper" });
    expect(currentThemeId()).toBe("midnight");
    media.fireChange(false);
    expect(currentThemeId()).toBe("paper");
    expect(root().style.getPropertyValue("--bg")).toBe("#f4efe6");
    expect(getSystemPair()).toEqual({ dark: "midnight", light: "paper" });
  });

  it("falls back when a picked theme is gone or the cache is junk", () => {
    stubMatchMedia(true);
    localStorage.setItem("jbrain.theme", "mine-gone");
    expect(getThemePref()).toBe("mine-gone");
    expect(resolveTheme("mine-gone", false)).toBe("dark");
    expect(currentThemeId()).toBe("dark");
    localStorage.setItem("jbrain.theme.system", JSON.stringify({ dark: "mine-gone", light: 4 }));
    expect(getSystemPair()).toEqual({ dark: "dark", light: "light" });
    localStorage.setItem("jbrain.theme.system", "{not json");
    expect(getSystemPair()).toEqual({ dark: "dark", light: "light" });

    localStorage.setItem(
      "jbrain.themes",
      JSON.stringify([
        { id: "mine-a", name: "A", colors: WARM },
        { id: "mine-b", name: "B", colors: { ...WARM, bg: "red" } },
        null,
        "x",
      ]),
    );
    expect(getOwnThemes().map((t) => t.id)).toEqual(["mine-a"]);
    localStorage.setItem("jbrain.themes", "{}");
    expect(getOwnThemes()).toEqual([]);
  });

  it("previews unsaved colors until repaint puts the saved theme back", () => {
    stubMatchMedia(true);
    setThemePref("dark");
    previewColors(WARM);
    expect(root().style.getPropertyValue("--bg")).toBe("#100d0b");
    repaint();
    expect(root().dataset.theme).toBe("dark");
    expect(root().style.getPropertyValue("--bg")).toBe("");
  });
});
