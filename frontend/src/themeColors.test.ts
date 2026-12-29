import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import {
  BUILTIN_THEMES,
  COLOR_INFO,
  COLOR_KEYS,
  type Colors,
  STYLESHEET_THEMES,
  asBackground,
  asColors,
  checks,
  contrast,
  hexToHsv,
  hsvToHex,
  isLightColors,
  mix,
  themeVars,
} from "./themeColors";

const tokens = readFileSync("src/styles/tokens.css", "utf8");

// The block of declarations one selector opens in tokens.css.
function block(selector: string): Record<string, string> {
  const start = tokens.indexOf(`${selector} {`);
  const body = tokens.slice(start, tokens.indexOf("\n}", start));
  const out: Record<string, string> = {};
  for (const m of body.matchAll(/--([a-z0-9-]+):\s*(#[0-9a-f]{6});/g))
    out[m[1] as string] = m[2] as string;
  return out;
}

const theme = (id: string) => BUILTIN_THEMES.find((t) => t.id === id)?.colors as Colors;

describe("built-in themes", () => {
  it("Dark, Dark+ and Light match tokens.css, which still paints them", () => {
    const dark = block(":root");
    const light = { ...dark, ...block('[data-theme="light"]') };
    const darkPlus = { ...dark, ...block('[data-theme="dark-bright"]') };
    for (const k of COLOR_KEYS) {
      expect(theme("dark")[k], `dark ${k}`).toBe(dark[k]);
      expect(theme("light")[k], `light ${k}`).toBe(light[k]);
      expect(theme("dark-bright")[k], `dark+ ${k}`).toBe(darkPlus[k]);
    }
    expect([...STYLESHEET_THEMES].sort()).toEqual(["dark", "dark-bright", "light"]);
  });

  it("every built-in clears its own readability checks", () => {
    for (const t of BUILTIN_THEMES) {
      for (const c of checks(t.colors)) {
        expect(c.ratio, `${t.name}: ${c.label}`).toBeGreaterThanOrEqual(c.min);
      }
    }
  });

  it("names each of the twelve once", () => {
    expect(COLOR_INFO.map((c) => c.key).sort()).toEqual([...COLOR_KEYS].sort());
  });
});

describe("color math", () => {
  it("contrast and mix agree with known values", () => {
    expect(contrast("#000000", "#ffffff")).toBeCloseTo(21, 5);
    expect(contrast("#777777", "#777777")).toBe(1);
    expect(mix("#000000", "#ffffff", 0.5)).toBe("#808080");
  });

  it("hsv round-trips a color", () => {
    for (const hex of ["#7fa7c9", "#000000", "#ffffff", "#c9a36a", "#ff0000"]) {
      expect(hsvToHex(...hexToHsv(hex))).toBe(hex);
    }
  });

  it("tells light from dark by the background", () => {
    expect(isLightColors(theme("paper"))).toBe(true);
    expect(isLightColors(theme("midnight"))).toBe(false);
  });

  it("a background keeps how its set varies, and drops a value it doesn't know", () => {
    const base = { dim: 55, idea: "dunes", count: 4, nightly: true, images: [] };
    expect(asBackground({ ...base, vary: "season", palette: "theme" })).toMatchObject({
      vary: "season",
      palette: "theme",
    });
    const odd = asBackground({ ...base, vary: "mood", palette: "rainbow" });
    expect(odd && "vary" in odd).toBe(false);
    expect(odd && "palette" in odd).toBe(false);
  });

  it("asColors wants all twelve, as hex", () => {
    const ok = { ...theme("dark"), bg: "#ABCDEF" };
    expect(asColors(ok)?.bg).toBe("#abcdef");
    const { violet: _gone, ...short } = theme("dark");
    expect(asColors(short)).toBeNull();
    expect(asColors({ ...theme("dark"), bg: "blue" })).toBeNull();
    expect(asColors(null)).toBeNull();
  });

  it("derives tints, words and the floor", () => {
    const v = themeVars(theme("dark"));
    expect(v["--green-tint"]).toBe("rgba(143, 188, 154, 0.13)");
    expect(v["--danger-tint"]).toBe(v["--rose-tint"]);
    expect(v["--ok-text"]).toBe("#8fbc9a");
    expect(v["--scrim"]).toBe("rgba(14, 15, 17, 0.6)");
    // Two-thirds of the way to --surface lands on tokens.css's own composer floor.
    expect(v["--surface-composer"]).toBe(block(":root")["surface-composer"]);
    expect(themeVars(theme("light"))["--steel-text"]).toBe(
      "color-mix(in srgb, #7fa7c9 52%, #1a1b1e)",
    );
  });
});
