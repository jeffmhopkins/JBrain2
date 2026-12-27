// Theme manager (DESIGN.md "Theming"). A phone wears one theme, or follows the phone's dark
// mode between a dark pick and a light pick ("system", the default). Picks are kept on this
// phone; the owner's own themes are synced from the box (api/themes) and cached here so the
// first paint never waits for the network.
//
// Dark, Dark+ and Light paint from tokens.css through [data-theme], exactly as before. Every
// other theme sets its colors as inline custom properties on <html>, over [data-theme] set to
// "dark" or "light" by its background, so stylesheet rules written per light/dark still hold.

import {
  BUILTIN_THEMES,
  type Colors,
  STYLESHEET_THEMES,
  type Theme,
  asTheme,
  isLightColors,
  themeVars,
} from "./themeColors";

/** "system", or a theme id: a built-in one or the owner's own ("mine-…"). */
export type ThemePref = string;
export type ResolvedTheme = string;

export interface SystemPair {
  dark: string;
  light: string;
}

const STORAGE_KEY = "jbrain.theme";
const PAIR_KEY = "jbrain.theme.system";
const OWN_KEY = "jbrain.themes";
const DEFAULT_PAIR: SystemPair = { dark: "dark", light: "light" };

function readJson(key: string): unknown {
  try {
    return JSON.parse(localStorage.getItem(key) ?? "null");
  } catch {
    return null;
  }
}

/** The owner's own themes as last synced. A malformed entry drops alone. */
export function getOwnThemes(): Theme[] {
  const raw = readJson(OWN_KEY);
  if (!Array.isArray(raw)) return [];
  const out: Theme[] = [];
  for (const t of raw as unknown[]) {
    const theme = asTheme(t);
    if (theme) out.push(theme);
  }
  return out;
}

/** Cache the owner's themes (the caller saves them to the box) and repaint, since the theme
 *  this phone wears may be one of them. */
export function setOwnThemes(themes: Theme[]): void {
  localStorage.setItem(OWN_KEY, JSON.stringify(themes));
  repaint();
}

export function allThemes(): Theme[] {
  return [...BUILTIN_THEMES, ...getOwnThemes()];
}

export function themeById(id: string): Theme | undefined {
  return allThemes().find((t) => t.id === id);
}

/** The stored pick. One naming a theme since deleted (on another phone) stays a pick of
 *  one theme, so the phone wears Dark rather than flipping to follow the phone's mode. */
export function getThemePref(): ThemePref {
  return localStorage.getItem(STORAGE_KEY) ?? "system";
}

export function getSystemPair(): SystemPair {
  const raw = readJson(PAIR_KEY) as Partial<SystemPair> | null;
  const pick = (v: unknown, fallback: string) =>
    typeof v === "string" && themeById(v) ? v : fallback;
  return { dark: pick(raw?.dark, DEFAULT_PAIR.dark), light: pick(raw?.light, DEFAULT_PAIR.light) };
}

export function setSystemPair(pair: SystemPair): void {
  localStorage.setItem(PAIR_KEY, JSON.stringify(pair));
  repaint();
}

export function resolveTheme(pref: ThemePref, systemDark: boolean): ResolvedTheme {
  if (pref === "system") {
    const pair = getSystemPair();
    return systemDark ? pair.dark : pair.light;
  }
  return themeById(pref) ? pref : "dark";
}

function systemPrefersDark(): boolean {
  // Absent only off a real browser (a test's DOM): dark, the app's own default.
  return typeof window.matchMedia !== "function"
    ? true
    : window.matchMedia("(prefers-color-scheme: dark)").matches;
}

// The inline properties last set, so switching back to a stylesheet theme clears them all.
let inlineSet: string[] = [];

function paintColors(colors: Colors, dataTheme: string): void {
  const root = document.documentElement;
  root.dataset.theme = dataTheme;
  const vars = themeVars(colors);
  for (const k of inlineSet) if (!(k in vars)) root.style.removeProperty(k);
  for (const [k, v] of Object.entries(vars)) root.style.setProperty(k, v);
  inlineSet = Object.keys(vars);
  setMeta(colors.bg);
}

function clearInline(): void {
  for (const k of inlineSet) document.documentElement.style.removeProperty(k);
  inlineSet = [];
}

function setMeta(bg: string): void {
  let meta = document.head.querySelector<HTMLMetaElement>('meta[name="theme-color"]');
  if (!meta) {
    meta = document.createElement("meta");
    meta.name = "theme-color";
    document.head.appendChild(meta);
  }
  meta.content = bg;
}

/** Fired on window whenever the painted theme may have changed, so the chat's picture
 *  (useChatBackdrop) follows a switch, an edit or another phone's sync. */
export const THEME_EVENT = "jbrain:theme";

function apply(id: ResolvedTheme): void {
  window.dispatchEvent(new Event(THEME_EVENT));
  const theme = themeById(id) ?? (BUILTIN_THEMES[0] as Theme);
  if (STYLESHEET_THEMES.has(theme.id)) {
    clearInline();
    document.documentElement.dataset.theme = theme.id;
    setMeta(theme.colors.bg);
    return;
  }
  paintColors(theme.colors, isLightColors(theme.colors) ? "light" : "dark");
}

/** Paint colors that aren't saved yet, while the owner edits them. `repaint` undoes it. */
export function previewColors(colors: Colors): void {
  paintColors(colors, isLightColors(colors) ? "light" : "dark");
}

let fallbackPref: ThemePref = "system";

function currentPref(): ThemePref {
  return localStorage.getItem(STORAGE_KEY) ? getThemePref() : fallbackPref;
}

/** Paint whatever is saved now. */
export function repaint(): void {
  apply(resolveTheme(currentPref(), systemPrefersDark()));
}

/** The theme this phone wears right now. */
export function currentThemeId(): ResolvedTheme {
  return resolveTheme(currentPref(), systemPrefersDark());
}

export function setThemePref(pref: ThemePref): void {
  // "system" clears the override so a future OS change wins again.
  if (pref === "system") localStorage.removeItem(STORAGE_KEY);
  else localStorage.setItem(STORAGE_KEY, pref);
  repaint();
}

/**
 * `fallback` is the theme used while nothing is stored, without persisting it: a scoped
 * surface (the shared Minecraft map) can open in its own look for a recipient who never
 * picked one, while anyone with a saved pick on this origin still gets theirs.
 */
export function initTheme(fallback: ThemePref = "system"): void {
  fallbackPref = fallback;
  repaint();
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
    if (currentPref() === "system") repaint();
  });
}
