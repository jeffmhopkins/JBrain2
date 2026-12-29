// The color side of themes (DESIGN.md "Theming"): the twelve colors a theme is made of, the
// built-in themes, and the math that turns twelve colors into every token the app reads.
// Tints, the scrim, the composer floor and the deepened light-theme words are worked out here
// rather than stored, so a theme can never half-apply over the one before it.

export const COLOR_KEYS = [
  "bg",
  "surface",
  "surface-2",
  "border",
  "text",
  "text-2",
  "text-3",
  "steel",
  "green",
  "amber",
  "rose",
  "violet",
] as const;
export type ColorKey = (typeof COLOR_KEYS)[number];
export type Colors = Record<ColorKey, string>;

export interface ColorInfo {
  key: ColorKey;
  label: string;
  what: string;
  group: "Surfaces" | "Text" | "Accents";
}

export const COLOR_INFO: readonly ColorInfo[] = [
  { key: "bg", label: "Background", what: "Behind everything", group: "Surfaces" },
  { key: "surface", label: "Cards", what: "Cards, sheets, the composer", group: "Surfaces" },
  { key: "surface-2", label: "Raised", what: "Inputs, chips, pressed rows", group: "Surfaces" },
  { key: "border", label: "Lines", what: "Card edges and dividers", group: "Surfaces" },
  { key: "text", label: "Text", what: "Body and titles", group: "Text" },
  { key: "text-2", label: "Secondary text", what: "Values, captions", group: "Text" },
  { key: "text-3", label: "Faint text", what: "Section labels, hints", group: "Text" },
  { key: "steel", label: "Accent", what: "Links, selected, primary buttons", group: "Accents" },
  { key: "green", label: "Good", what: "Switches on, success", group: "Accents" },
  { key: "amber", label: "Warning", what: "Waiting, stale", group: "Accents" },
  { key: "rose", label: "Danger", what: "Delete, errors", group: "Accents" },
  { key: "violet", label: "jerv", what: "jerv's chips and marks", group: "Accents" },
];

/** A theme's chat background (api/themes.py). The phone sets everything but `images` and
 *  `next`, which only the box changes: it makes, adds and removes the pictures. */
export interface Background {
  /** The theme's background color laid over the picture, in percent (20 to 90). */
  dim: number;
  /** What to make pictures of. */
  idea: string;
  /** How many a set holds when made, by hand or each night (1 to 10). */
  count: number;
  nightly: boolean;
  /** The phone's screen in device pixels, which pictures are made to fill. */
  size?: { w: number; h: number };
  images: string[];
  /** The picture the box gives the next new chat, as an index into `images`. */
  next?: number;
  /** What changes from picture to picture in a set, by hand or each night. */
  vary?: Vary;
  /** Where a color series takes its colors: the full wheel or the theme's own accents. */
  palette?: Palette;
}

export const VARIES = ["color", "time", "season", "look", "none"] as const;
export type Vary = (typeof VARIES)[number];
export type Palette = "wheel" | "theme";

export interface Theme {
  id: string;
  name: string;
  colors: Colors;
  background?: Background;
}

export const DIM_MIN = 20;
export const DIM_MAX = 90;
export const COUNT_MAX = 10;
export const IDEA_MAX = 300;

/** A stored or synced background, checked; anything off shape is no background. */
export function asBackground(v: unknown): Background | undefined {
  if (!v || typeof v !== "object") return undefined;
  const r = v as Record<string, unknown>;
  const int = (x: unknown, lo: number, hi: number) =>
    typeof x === "number" && Number.isInteger(x) && x >= lo && x <= hi;
  if (!int(r.dim, DIM_MIN, DIM_MAX) || !int(r.count, 1, COUNT_MAX)) return undefined;
  const images = Array.isArray(r.images)
    ? (r.images as unknown[]).filter((i): i is string => typeof i === "string")
    : [];
  const size = r.size as Record<string, unknown> | undefined;
  return {
    dim: r.dim as number,
    idea: typeof r.idea === "string" ? r.idea.slice(0, IDEA_MAX) : "",
    count: r.count as number,
    nightly: r.nightly === true,
    ...(size && int(size.w, 320, 2160) && int(size.h, 480, 4096)
      ? { size: { w: size.w as number, h: size.h as number } }
      : {}),
    images,
    ...(int(r.next, 0, 10_000) ? { next: r.next as number } : {}),
    ...((VARIES as readonly unknown[]).includes(r.vary) ? { vary: r.vary as Vary } : {}),
    ...(r.palette === "wheel" || r.palette === "theme" ? { palette: r.palette } : {}),
  };
}

/** One stored theme, checked: a bad entry is null, a bad background is dropped alone. */
export function asTheme(v: unknown, id?: string): Theme | null {
  if (!v || typeof v !== "object") return null;
  const r = v as Record<string, unknown>;
  const tid = id ?? r.id;
  const colors = asColors(r.colors);
  if (typeof tid !== "string" || typeof r.name !== "string" || !colors) return null;
  const background = asBackground(r.background);
  return { id: tid, name: r.name, colors, ...(background ? { background } : {}) };
}

const ACCENTS = {
  steel: "#7fa7c9",
  green: "#8fbc9a",
  amber: "#c9a36a",
  rose: "#cf8a8f",
  violet: "#a493c9",
};
// Dark, Dark+ and Light must equal tokens.css: those three still paint from the stylesheet
// (their [data-theme] rules), and these values feed only previews and copies of them.
const DARK: Colors = {
  bg: "#0e0f11",
  surface: "#17181b",
  "surface-2": "#1e2024",
  border: "#26282c",
  text: "#e6e7e9",
  "text-2": "#9a9da3",
  "text-3": "#5c5f66",
  ...ACCENTS,
};

export const BUILTIN_THEMES: readonly Theme[] = [
  { id: "dark", name: "Dark", colors: DARK },
  { id: "dark-bright", name: "Dark+", colors: { ...DARK, border: "#464a52" } },
  {
    id: "light",
    name: "Light",
    colors: {
      bg: "#f7f7f5",
      surface: "#ffffff",
      "surface-2": "#f0f0ee",
      border: "#e2e2df",
      text: "#1a1b1e",
      "text-2": "#5c5f66",
      "text-3": "#9a9da3",
      ...ACCENTS,
    },
  },
  {
    id: "black",
    name: "Black",
    colors: {
      ...DARK,
      bg: "#000000",
      surface: "#0b0b0c",
      "surface-2": "#151618",
      border: "#2a2c30",
    },
  },
  {
    id: "midnight",
    name: "Midnight",
    colors: {
      bg: "#0b1018",
      surface: "#121a26",
      "surface-2": "#18222f",
      border: "#26334a",
      text: "#e3e8f0",
      "text-2": "#93a0b4",
      "text-3": "#56637a",
      steel: "#7fb0e0",
      green: "#86c4a2",
      amber: "#d2a865",
      rose: "#d78893",
      violet: "#a99ad8",
    },
  },
  {
    id: "paper",
    name: "Paper",
    colors: {
      bg: "#f4efe6",
      surface: "#fbf8f2",
      "surface-2": "#ece5d8",
      border: "#ddd3c2",
      text: "#2a241c",
      "text-2": "#6b6152",
      "text-3": "#8f8473",
      steel: "#6f93b3",
      green: "#7fa889",
      amber: "#c0934f",
      rose: "#c27a7f",
      violet: "#957fb8",
    },
  },
];

/** The built-ins tokens.css paints by itself, through `[data-theme]`. */
export const STYLESHEET_THEMES: ReadonlySet<string> = new Set(["dark", "dark-bright", "light"]);

const HEX = /^#[0-9a-f]{6}$/;
export const isHex = (v: unknown): v is string => typeof v === "string" && HEX.test(v);

/** A stored or typed value as twelve lower-case colors, or null if any one is missing. */
export function asColors(v: unknown): Colors | null {
  if (!v || typeof v !== "object") return null;
  const out: Partial<Colors> = {};
  for (const k of COLOR_KEYS) {
    const c = (v as Record<string, unknown>)[k];
    const lower = typeof c === "string" ? c.toLowerCase() : c;
    if (!isHex(lower)) return null;
    out[k] = lower;
  }
  return out as Colors;
}

// ---- color math ----

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v));

export function hexToRgb(hex: string): [number, number, number] {
  const n = Number.parseInt(hex.slice(1), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

export function rgbToHex(r: number, g: number, b: number): string {
  return `#${[r, g, b]
    .map((v) =>
      Math.round(clamp(v, 0, 255))
        .toString(16)
        .padStart(2, "0"),
    )
    .join("")}`;
}

function luminance(hex: string): number {
  const [r, g, b] = hexToRgb(hex).map((v) => {
    const c = v / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  }) as [number, number, number];
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** WCAG contrast ratio, 1 to 21. */
export function contrast(a: string, b: string): number {
  const x = luminance(a);
  const y = luminance(b);
  return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
}

/** `t` of `a` and the rest `b`, in sRGB like CSS color-mix. */
export function mix(a: string, b: string, t: number): string {
  const A = hexToRgb(a);
  const B = hexToRgb(b);
  return rgbToHex(A[0] * t + B[0] * (1 - t), A[1] * t + B[1] * (1 - t), A[2] * t + B[2] * (1 - t));
}

const rgba = (hex: string, a: number) => {
  const [r, g, b] = hexToRgb(hex);
  return `rgba(${r}, ${g}, ${b}, ${a})`;
};

export const isLightColors = (c: Colors): boolean => luminance(c.bg) > 0.4;

export function hsvToHex(h: number, s: number, v: number): string {
  const f = (n: number) => {
    const k = (n + h / 60) % 6;
    return v - v * s * Math.max(0, Math.min(k, 4 - k, 1));
  };
  return rgbToHex(f(5) * 255, f(3) * 255, f(1) * 255);
}

export function hexToHsv(hex: string): [number, number, number] {
  const [r, g, b] = hexToRgb(hex).map((x) => x / 255) as [number, number, number];
  const max = Math.max(r, g, b);
  const d = max - Math.min(r, g, b);
  let h = 0;
  if (d) {
    if (max === r) h = ((g - b) / d) % 6;
    else if (max === g) h = (b - r) / d + 2;
    else h = (r - g) / d + 4;
    h *= 60;
    if (h < 0) h += 360;
  }
  return [h, max ? d / max : 0, max];
}

// Light deepens accent-colored words toward --text by these shares, as tokens.css does.
const LIGHT_WORDS: [string, ColorKey, number][] = [
  ["--ok-text", "green", 46],
  ["--warn-text", "amber", 50],
  ["--danger-text", "rose", 54],
  ["--steel-text", "steel", 52],
  ["--violet-text", "violet", 52],
];

/** Every custom property a theme sets, from its twelve colors. */
export function themeVars(c: Colors): Record<string, string> {
  const light = isLightColors(c);
  const vars: Record<string, string> = {};
  for (const k of COLOR_KEYS) vars[`--${k}`] = c[k];
  for (const a of ["steel", "green", "amber", "rose", "violet"] as const) {
    vars[`--${a}-tint`] = rgba(c[a], 0.13);
  }
  vars["--accent-tint"] = vars["--steel-tint"] as string;
  vars["--danger-tint"] = vars["--rose-tint"] as string;
  for (const [name, key, share] of LIGHT_WORDS) {
    vars[name] = light ? `color-mix(in srgb, ${c[key]} ${share}%, ${c.text})` : c[key];
  }
  vars["--scrim"] = rgba(c.bg, 0.6);
  // Dark's composer sits two-thirds of the way from --bg to --surface; light's is the card.
  vars["--surface-composer"] = light ? c.surface : mix(c.surface, c.bg, 0.67);
  return vars;
}

export interface Check {
  label: string;
  ratio: number;
  min: number;
  keys: ColorKey[];
}

/** The readability checks shown beside the colors. Words aim at WCAG AA (4.5:1); the faint
 *  hint text and the accent, which are rarely read at length, at lower bars. */
export function checks(c: Colors): Check[] {
  // Light themes deepen accent words toward --text (LIGHT_WORDS), so check what is read.
  const accentWords = isLightColors(c) ? mix(c.steel, c.text, 0.52) : c.steel;
  return [
    { label: "Text on background", ratio: contrast(c.text, c.bg), min: 4.5, keys: ["text", "bg"] },
    {
      label: "Secondary text on cards",
      ratio: contrast(c["text-2"], c.surface),
      min: 4.5,
      keys: ["text-2", "surface"],
    },
    {
      label: "Faint text on cards",
      ratio: contrast(c["text-3"], c.surface),
      min: 2.2,
      keys: ["text-3", "surface"],
    },
    {
      label: "Accent words on cards",
      ratio: contrast(accentWords, c.surface),
      min: 3,
      keys: ["steel", "surface"],
    },
    {
      label: "Lines against cards",
      ratio: contrast(c.border, c.surface),
      min: 1.15,
      keys: ["border", "surface"],
    },
  ];
}
