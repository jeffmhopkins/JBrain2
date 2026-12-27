// The drawings behind FoodIcon: one outline glyph per kind of food, shown on a meal that has no
// photo. Most are Lucide's own food icons, so they sit in the app's one icon set (DESIGN.md
// "Iconography"); taco, wrap, hot dog, fries, pasta, toast, pancakes, cereal, yogurt, tea,
// shake and chips have no Lucide glyph and are drawn here in the same idiom: 24x24, no fill,
// round caps. Data, not markup (like `components/aprsGlyphs.ts`), so a bad shape is a type
// error and nothing needs `dangerouslySetInnerHTML`.
//
// Lucide glyphs (none of those used here are among the Feather-derived ones), ISC License:
//
// Copyright (c) 2026 Lucide Icons and Contributors
//
// Permission to use, copy, modify, and/or distribute this software for any
// purpose with or without fee is hereby granted, provided that the above
// copyright notice and this permission notice appear in all copies.
//
// THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES
// WITH REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF
// MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR
// ANY SPECIAL, DIRECT, INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES
// WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN AN
// ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF
// OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THIS SOFTWARE.

/** Which colour family the tile takes: it tells a drink from a meal before the name is read. */
export type FoodIconCategory = "drink" | "breakfast" | "meal" | "sweet" | "produce";

/** The SVG attributes a glyph uses, named as React wants them (so no `stroke-width`). */
type GlyphAttr =
  | "d"
  | "x"
  | "y"
  | "x1"
  | "x2"
  | "y1"
  | "y2"
  | "width"
  | "height"
  | "rx"
  | "ry"
  | "cx"
  | "cy"
  | "r"
  | "transform";

export interface FoodGlyphNode {
  t: "path" | "circle" | "rect" | "ellipse" | "line";
  a: Partial<Record<GlyphAttr, string>>;
}

export interface FoodGlyph {
  cat: FoodIconCategory;
  nodes: FoodGlyphNode[];
}

export const FOOD_GLYPHS = {
  coffee: {
    cat: "drink",
    nodes: [
      { t: "path", a: { d: "M10 2v2" } },
      { t: "path", a: { d: "M14 2v2" } },
      {
        t: "path",
        a: {
          d: "M16 8a1 1 0 0 1 1 1v8a4 4 0 0 1-4 4H7a4 4 0 0 1-4-4V9a1 1 0 0 1 1-1h14a4 4 0 1 1 0 8h-1",
        },
      },
      { t: "path", a: { d: "M6 2v2" } },
    ],
  },
  tea: {
    cat: "drink",
    nodes: [
      { t: "path", a: { d: "M4 10h13v5a5 5 0 0 1-5 5H9a5 5 0 0 1-5-5z" } },
      { t: "path", a: { d: "M17 12h1a2.5 2.5 0 0 1 0 5h-1.3" } },
      { t: "path", a: { d: "M9 13V4h5v2.5" } },
      { t: "rect", a: { x: "12.5", y: "6.5", width: "3", height: "2.5", rx: "0.5" } },
      { t: "path", a: { d: "M3 22h15" } },
    ],
  },
  soda: {
    cat: "drink",
    nodes: [
      { t: "path", a: { d: "m6 8 1.75 12.28a2 2 0 0 0 2 1.72h4.54a2 2 0 0 0 2-1.72L18 8" } },
      { t: "path", a: { d: "M5 8h14" } },
      { t: "path", a: { d: "M7 15a6.47 6.47 0 0 1 5 0 6.47 6.47 0 0 0 5 0" } },
      { t: "path", a: { d: "m12 8 1-6h2" } },
    ],
  },
  water: {
    cat: "drink",
    nodes: [
      {
        t: "path",
        a: {
          d: "M5.116 4.104A1 1 0 0 1 6.11 3h11.78a1 1 0 0 1 .994 1.105L17.19 20.21A2 2 0 0 1 15.2 22H8.8a2 2 0 0 1-2-1.79z",
        },
      },
      { t: "path", a: { d: "M6 12a5 5 0 0 1 6 0 5 5 0 0 0 6 0" } },
    ],
  },
  milk: {
    cat: "drink",
    nodes: [
      { t: "path", a: { d: "M8 2h8" } },
      {
        t: "path",
        a: {
          d: "M9 2v2.789a4 4 0 0 1-.672 2.219l-.656.984A4 4 0 0 0 7 10.212V20a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2v-9.789a4 4 0 0 0-.672-2.219l-.656-.984A4 4 0 0 1 15 4.788V2",
        },
      },
      { t: "path", a: { d: "M7 15a6.47 6.47 0 0 1 5 0 6.47 6.47 0 0 0 5 0" } },
    ],
  },
  shake: {
    cat: "drink",
    nodes: [
      { t: "rect", a: { x: "7", y: "2", width: "10", height: "4", rx: "1" } },
      { t: "path", a: { d: "M7.5 6l1 14a1 1 0 0 0 1 1h5a1 1 0 0 0 1-1l1-14" } },
      { t: "path", a: { d: "M10 10h2" } },
      { t: "path", a: { d: "M10 13h2" } },
      { t: "path", a: { d: "M10 16h2" } },
    ],
  },
  beer: {
    cat: "drink",
    nodes: [
      { t: "path", a: { d: "M17 11h1a3 3 0 0 1 0 6h-1" } },
      { t: "path", a: { d: "M9 12v6" } },
      { t: "path", a: { d: "M13 12v6" } },
      {
        t: "path",
        a: {
          d: "M14 7.5c-1 0-1.44.5-3 .5s-2-.5-3-.5-1.72.5-2.5.5a2.5 2.5 0 0 1 0-5c.78 0 1.57.5 2.5.5S9.44 2 11 2s2 1.5 3 1.5 1.72-.5 2.5-.5a2.5 2.5 0 0 1 0 5c-.78 0-1.5-.5-2.5-.5",
        },
      },
      { t: "path", a: { d: "M5 8v12a2 2 0 0 0 2 2h8a2 2 0 0 0 2-2V8" } },
    ],
  },
  wine: {
    cat: "drink",
    nodes: [
      { t: "path", a: { d: "M8 22h8" } },
      { t: "path", a: { d: "M7 10h10" } },
      { t: "path", a: { d: "M12 15v7" } },
      { t: "path", a: { d: "M12 15a5 5 0 0 0 5-5c0-2-.5-4-2-8H9c-1.5 4-2 6-2 8a5 5 0 0 0 5 5" } },
    ],
  },
  cocktail: {
    cat: "drink",
    nodes: [
      {
        t: "path",
        a: { d: "M12 12 4.207 4.207A.707.707 0 0 1 4.707 3h14.586a.707.707 0 0 1 .5 1.207z" },
      },
      { t: "path", a: { d: "M12 12v10" } },
      { t: "path", a: { d: "M7 22h10" } },
    ],
  },
  egg: {
    cat: "breakfast",
    nodes: [
      { t: "circle", a: { cx: "11.5", cy: "12.5", r: "3.5" } },
      {
        t: "path",
        a: {
          d: "M3 8c0-3.5 2.5-6 6.5-6 5 0 4.83 3 7.5 5s5 2 5 6c0 4.5-2.5 6.5-7 6.5-2.5 0-2.5 2.5-6 2.5s-7-2-7-5.5c0-3 1.5-3 1.5-5C3.5 10 3 9 3 8",
        },
      },
    ],
  },
  toast: {
    cat: "breakfast",
    nodes: [
      {
        t: "path",
        a: {
          d: "M5 21h14V11a4 4 0 0 0 2-3.5A4.5 4.5 0 0 0 16.5 3h-9A4.5 4.5 0 0 0 3 7.5 4 4 0 0 0 5 11z",
        },
      },
      { t: "rect", a: { x: "9.5", y: "12", width: "5", height: "4", rx: "1" } },
    ],
  },
  pancakes: {
    cat: "breakfast",
    nodes: [
      { t: "rect", a: { x: "4", y: "16", width: "16", height: "3", rx: "1.5" } },
      { t: "rect", a: { x: "5", y: "12.5", width: "14", height: "3", rx: "1.5" } },
      { t: "rect", a: { x: "4", y: "9", width: "16", height: "3", rx: "1.5" } },
      { t: "rect", a: { x: "10", y: "5.5", width: "4", height: "3", rx: "0.5" } },
      { t: "path", a: { d: "M3 22h18" } },
    ],
  },
  cereal: {
    cat: "breakfast",
    nodes: [
      { t: "path", a: { d: "M3 11h18a9 9 0 0 1-18 0z" } },
      { t: "path", a: { d: "M14 11l6-8" } },
      { t: "circle", a: { cx: "7.5", cy: "8.5", r: "1" } },
      { t: "circle", a: { cx: "10.5", cy: "7", r: "1" } },
    ],
  },
  yogurt: {
    cat: "breakfast",
    nodes: [
      { t: "rect", a: { x: "4", y: "4", width: "16", height: "3", rx: "1" } },
      { t: "path", a: { d: "M5 7h14l-1.5 12.3a2 2 0 0 1-2 1.7h-7a2 2 0 0 1-2-1.7z" } },
      { t: "path", a: { d: "M8.5 12h7" } },
    ],
  },
  croissant: {
    cat: "breakfast",
    nodes: [
      { t: "path", a: { d: "M10.2 18H4.774a1.5 1.5 0 0 1-1.352-.97 11 11 0 0 1 .132-6.487" } },
      { t: "path", a: { d: "M18 10.2V4.774a1.5 1.5 0 0 0-.97-1.352 11 11 0 0 0-6.486.132" } },
      { t: "path", a: { d: "M18 5a4 3 0 0 1 4 3 2 2 0 0 1-2 2 10 10 0 0 0-5.139 1.42" } },
      { t: "path", a: { d: "M5 18a3 4 0 0 0 3 4 2 2 0 0 0 2-2 10 10 0 0 1 1.42-5.14" } },
      {
        t: "path",
        a: {
          d: "M8.709 2.554a10 10 0 0 0-6.155 6.155 1.5 1.5 0 0 0 .676 1.626l9.807 5.42a2 2 0 0 0 2.718-2.718l-5.42-9.807a1.5 1.5 0 0 0-1.626-.676",
        },
      },
    ],
  },
  cheese: {
    cat: "breakfast",
    nodes: [
      { t: "path", a: { d: "M14 11a3 3 0 0 1-6 0 5 5 0 0 1 6 0" } },
      {
        t: "path",
        a: {
          d: "M14.292 2.436a1.55 1.55 0 0 1 1.463-.088l.278.13A10.33 10.33 0 0 1 22 11v8a2 2 0 0 1-2 2h-1.75a.28.28 0 0 1-.265-.25 2 2 0 0 0-3.97 0 .28.28 0 0 1-.265.25H4a2 2 0 0 1-2-2v-.75a.28.28 0 0 1 .25-.265 2 2 0 0 0-.046-3.975.21.21 0 0 1-.204-.214v-2.678a2 2 0 0 1 .952-1.703l6.062-3.732a.3.3 0 0 1 .27-.002A2.5 2.5 0 0 0 13 3.5l-.002-.104a.3.3 0 0 1 .122-.24z",
        },
      },
      { t: "path", a: { d: "M22 11h-8" } },
      { t: "path", a: { d: "M8 11H2" } },
    ],
  },
  meal: {
    cat: "meal",
    nodes: [
      { t: "path", a: { d: "M3 2v7c0 1.1.9 2 2 2h4a2 2 0 0 0 2-2V2" } },
      { t: "path", a: { d: "M7 2v20" } },
      { t: "path", a: { d: "M21 15V2a5 5 0 0 0-5 5v6c0 1.1.9 2 2 2zm0 0v7" } },
    ],
  },
  burger: {
    cat: "meal",
    nodes: [
      { t: "path", a: { d: "M12 16H4a2 2 0 1 1 0-4h16a2 2 0 1 1 0 4h-4.25" } },
      { t: "path", a: { d: "M5 12a2 2 0 0 1-2-2 9 7 0 0 1 18 0 2 2 0 0 1-2 2" } },
      { t: "path", a: { d: "M5 16a2 2 0 0 0-2 2 3 3 0 0 0 3 3h12a3 3 0 0 0 3-3 2 2 0 0 0-2-2" } },
      { t: "path", a: { d: "m6.67 12 6.13 4.6a2 2 0 0 0 2.8-.4l3.15-4.2" } },
    ],
  },
  pizza: {
    cat: "meal",
    nodes: [
      { t: "path", a: { d: "m12 14-1 1" } },
      { t: "path", a: { d: "m13.75 18.25-1.25 1.42" } },
      { t: "path", a: { d: "M17.775 5.654a15.68 15.68 0 0 0-12.121 12.12" } },
      { t: "path", a: { d: "M18.8 9.3a1 1 0 0 0 2.1 7.7" } },
      {
        t: "path",
        a: {
          d: "M21.964 20.732a1 1 0 0 1-1.232 1.232l-18-5a1 1 0 0 1-.695-1.232A19.68 19.68 0 0 1 15.732 2.037a1 1 0 0 1 1.232.695z",
        },
      },
    ],
  },
  sandwich: {
    cat: "meal",
    nodes: [
      { t: "path", a: { d: "m2.37 11.223 8.372-6.777a2 2 0 0 1 2.516 0l8.371 6.777" } },
      { t: "path", a: { d: "M21 15a1 1 0 0 1 1 1v2a1 1 0 0 1-1 1h-5.25" } },
      { t: "path", a: { d: "M3 15a1 1 0 0 0-1 1v2a1 1 0 0 0 1 1h9" } },
      { t: "path", a: { d: "m6.67 15 6.13 4.6a2 2 0 0 0 2.8-.4l3.15-4.2" } },
      { t: "rect", a: { width: "20", height: "4", x: "2", y: "11", rx: "1" } },
    ],
  },
  taco: {
    cat: "meal",
    nodes: [
      { t: "path", a: { d: "M2 10a10 10 0 0 0 20 0" } },
      { t: "path", a: { d: "M6 10a6 6 0 0 0 12 0" } },
      { t: "path", a: { d: "M3 10q1.5-3 3 0q1.5-3 3 0q1.5-3 3 0q1.5-3 3 0q1.5-3 3 0q1.5-3 3 0" } },
    ],
  },
  wrap: {
    cat: "meal",
    nodes: [
      { t: "path", a: { d: "M17 7.5H6a4.5 4.5 0 0 0 0 9h11", transform: "rotate(-35 12 12)" } },
      {
        t: "ellipse",
        a: { cx: "17", cy: "12", rx: "3", ry: "4.5", transform: "rotate(-35 12 12)" },
      },
      { t: "path", a: { d: "M9 7.5l-2 9", transform: "rotate(-35 12 12)" } },
      { t: "path", a: { d: "M13 7.5l-2 9", transform: "rotate(-35 12 12)" } },
      { t: "path", a: { d: "M16.5 10.5v.01", transform: "rotate(-35 12 12)" } },
      { t: "path", a: { d: "M17.5 13.5v.01", transform: "rotate(-35 12 12)" } },
    ],
  },
  hotdog: {
    cat: "meal",
    nodes: [
      { t: "path", a: { d: "M4 9.5h16a2.5 2.5 0 0 1 0 5H4a2.5 2.5 0 0 1 0-5z" } },
      { t: "path", a: { d: "M3 14v1a4 4 0 0 0 4 4h10a4 4 0 0 0 4-4v-1" } },
      { t: "path", a: { d: "M6 12q1.5-1.5 3 0t3 0 3 0 3 0" } },
    ],
  },
  fries: {
    cat: "meal",
    nodes: [
      { t: "path", a: { d: "M5 11h14l-1.8 9.2a1 1 0 0 1-1 .8H7.8a1 1 0 0 1-1-.8z" } },
      { t: "path", a: { d: "M8 11V5" } },
      { t: "path", a: { d: "M11 11V3" } },
      { t: "path", a: { d: "M14 11V4" } },
      { t: "path", a: { d: "M16.5 11V6" } },
    ],
  },
  pasta: {
    cat: "meal",
    nodes: [
      { t: "path", a: { d: "M3 13h18a9 9 0 0 1-18 0z" } },
      { t: "path", a: { d: "M5 13q1.5-2.5 3 0t3 0 3 0 3 0" } },
      { t: "path", a: { d: "M6.5 9.5q1.5-2.5 3 0t3 0" } },
      { t: "path", a: { d: "M15 2v3a2 2 0 0 0 2 2h1a2 2 0 0 0 2-2V2" } },
      { t: "path", a: { d: "M17.5 2v9" } },
    ],
  },
  bowl: {
    cat: "meal",
    nodes: [
      { t: "path", a: { d: "m14 12 4-9" } },
      { t: "path", a: { d: "m22 5-4 7" } },
      {
        t: "path",
        a: { d: "M4 12a1 1 0 0 0-.99 1.133A9 9 0 0 0 12 21a9 9 0 0 0 8.99-7.867A1 1 0 0 0 20 12z" },
      },
      { t: "path", a: { d: "M5 11.95a3.5 3.5 0 1 1 5 0" } },
      { t: "path", a: { d: "M7 21h10" } },
    ],
  },
  soup: {
    cat: "meal",
    nodes: [
      {
        t: "path",
        a: {
          d: "M11.248 3c.273.1.808.53.747 1.36-.05.83-.938 1.2-.989 2.02-.06.78.333 1.24.727 1.62",
        },
      },
      {
        t: "path",
        a: {
          d: "M16.252 3c.268.1.794.53.745 1.36-.06.83-.923 1.2-.993 2.02-.05.78.338 1.24.725 1.62",
        },
      },
      { t: "path", a: { d: "M19.5 12 22 6" } },
      {
        t: "path",
        a: { d: "M4 12a1 1 0 0 0-.99 1.133A9 9 0 0 0 12 21a9 9 0 0 0 8.99-7.867A1 1 0 0 0 20 12z" },
      },
      {
        t: "path",
        a: {
          d: "M6.252 3c.268.1.794.53.745 1.36-.06.83-.923 1.2-.993 2.02-.05.78.338 1.24.735 1.62",
        },
      },
      { t: "path", a: { d: "M7 21h10" } },
    ],
  },
  salad: {
    cat: "meal",
    nodes: [
      {
        t: "path",
        a: {
          d: "M19.496 12a2.5 2.5 0 0 0 .399-2.214A2 2 0 0 0 20.32 6.5 2 2 0 0 0 19 3a2 2 0 0 0-1.5.68 2 2 0 0 0-3.287.424 2.5 2.5 0 0 0-3.189 2.06A3 3 0 0 0 12 12l4-4",
        },
      },
      {
        t: "path",
        a: { d: "M4 12a1 1 0 0 0-.99 1.133A9 9 0 0 0 12 21a9 9 0 0 0 8.99-7.867A1 1 0 0 0 20 12z" },
      },
      { t: "path", a: { d: "M7 21h10" } },
      { t: "path", a: { d: "M9.85 6.907A3.5 3.5 0 0 0 5.05 12" } },
    ],
  },
  steak: {
    cat: "meal",
    nodes: [
      {
        t: "path",
        a: {
          d: "M16.4 13.7A6.5 6.5 0 1 0 6.28 6.6c-1.1 3.13-.78 3.9-3.18 6.08A3 3 0 0 0 5 18c4 0 8.4-1.8 11.4-4.3",
        },
      },
      {
        t: "path",
        a: {
          d: "m18.5 6 1.754 3.5a6.48 6.48 0 0 1-1.854 8.2C15.4 20.2 11 22 7 22a3 3 0 0 1-2.68-1.66L2.4 16.5",
        },
      },
      { t: "circle", a: { cx: "12.5", cy: "8.5", r: "2.5" } },
    ],
  },
  chicken: {
    cat: "meal",
    nodes: [
      { t: "path", a: { d: "M15.4 15.63a7.875 6 135 1 1 6.23-6.23 4.5 3.43 135 0 0-6.23 6.23" } },
      {
        t: "path",
        a: { d: "m8.29 12.71-2.6 2.6a2.5 2.5 0 1 0-1.65 4.65A2.5 2.5 0 1 0 8.7 18.3l2.59-2.59" },
      },
    ],
  },
  fish: {
    cat: "meal",
    nodes: [
      {
        t: "path",
        a: {
          d: "M6.5 12c.94-3.46 4.94-6 8.5-6s6.06 2.54 7 6c-.94 3.47-3.44 6-7 6s-7.56-2.53-8.5-6",
        },
      },
      { t: "path", a: { d: "M18 12v.5" } },
      { t: "path", a: { d: "M16 17.93a9.77 9.77 0 0 1 0-11.86" } },
      {
        t: "path",
        a: {
          d: "M7 10.67C7 8 5.58 5.97 2.73 5.5c-1 1.5-1 5 .23 6.5-1.24 1.5-1.24 5-.23 6.5C5.58 18.03 7 16 7 13.33",
        },
      },
      {
        t: "path",
        a: { d: "M10.46 7.26C10.2 5.88 9.17 4.24 8 3h5.8a2 2 0 0 1 1.98 1.67l.23 1.4" },
      },
      {
        t: "path",
        a: { d: "m16.01 17.93-.23 1.4A2 2 0 0 1 13.8 21H9.5a5.96 5.96 0 0 0 1.49-3.98" },
      },
    ],
  },
  shrimp: {
    cat: "meal",
    nodes: [
      {
        t: "path",
        a: {
          d: "M10 2a3.28 3.28 0 0 0 3.227 1.798l6.17-.561A1 1 0 1 1 19.614 8H8.5a6.44 6.44 0 0 0-5.63 9.75A6.5 6.5 0 0 0 8.5 21c1.38 0 2-.5 2.5-1",
        },
      },
      { t: "path", a: { d: "M10 8a8.5 8.5 0 0 0 0 8" } },
      { t: "path", a: { d: "M11 22c-.5-.5-1.12-1-2.5-1a1 1 0 0 1 0-5H12a7 7 0 0 0 7-7V8" } },
      { t: "path", a: { d: "M13 12h.01" } },
      { t: "path", a: { d: "M8 16c-2 0-4.5-4-4-6" } },
    ],
  },
  beans: {
    cat: "meal",
    nodes: [
      {
        t: "path",
        a: {
          d: "M10.165 6.598C9.954 7.478 9.64 8.36 9 9s-1.521.954-2.402 1.165A6 6 0 0 0 8 22c7.732 0 14-6.268 14-14a6 6 0 0 0-11.835-1.402",
        },
      },
      { t: "path", a: { d: "M5.341 10.62a4 4 0 1 0 5.279-5.28" } },
    ],
  },
  cookie: {
    cat: "sweet",
    nodes: [
      { t: "path", a: { d: "M11 17h.01" } },
      {
        t: "path",
        a: {
          d: "M11.496 2c.324-.016.558.292.529.615a4 4 0 0 0 4.235 4.368.713.713 0 0 1 .758.757 4 4 0 0 0 4.366 4.237c.323-.03.63.204.614.527a10 10 0 0 1-2.915 6.566A1 1 0 1 1 4.93 4.918 10 10 0 0 1 11.496 2",
        },
      },
      { t: "path", a: { d: "M12 12h.01" } },
      { t: "path", a: { d: "M16 16h.01" } },
      { t: "path", a: { d: "M16 3h.01" } },
      { t: "path", a: { d: "M21 4h.01" } },
      { t: "path", a: { d: "M21 8h.01" } },
      { t: "path", a: { d: "M7 14h.01" } },
      { t: "path", a: { d: "M9 8h.01" } },
    ],
  },
  cake: {
    cat: "sweet",
    nodes: [
      { t: "path", a: { d: "M16 13H3" } },
      { t: "path", a: { d: "M16 17H3" } },
      {
        t: "path",
        a: {
          d: "m7.2 7.9-3.388 2.5A2 2 0 0 0 3 12.01V20a1 1 0 0 0 1 1h16a1 1 0 0 0 1-1v-8.654c0-2-2.44-6.026-6.44-8.026a1 1 0 0 0-1.082.057L10.4 5.6",
        },
      },
      { t: "circle", a: { cx: "9", cy: "7", r: "2" } },
    ],
  },
  cupcake: {
    cat: "sweet",
    nodes: [
      { t: "path", a: { d: "M12 22v-9" } },
      { t: "path", a: { d: "M14 4h1a3 3 0 0 1 3 3l-.004.125A4 4 0 0 1 21 11v2" } },
      { t: "path", a: { d: "m15.5 22 1.5-9" } },
      {
        t: "path",
        a: {
          d: "M21 13a1 1 0 0 1 .919 1.394l-2.74 6.394A2 2 0 0 1 17.34 22H6.659a2 2 0 0 1-1.838-1.212l-2.74-6.394A1 1 0 0 1 3 13z",
        },
      },
      { t: "path", a: { d: "M3 13v-2a4 4 0 0 1 3.003-3.875L6 7a3 3 0 0 1 3-3h1" } },
      { t: "path", a: { d: "M8.5 22 7 13" } },
      { t: "circle", a: { cx: "12", cy: "4", r: "2" } },
    ],
  },
  donut: {
    cat: "sweet",
    nodes: [
      {
        t: "path",
        a: {
          d: "M20.5 10a2.5 2.5 0 0 1-2.4-3H18a2.95 2.95 0 0 1-2.6-4.4 10 10 0 1 0 6.3 7.1c-.3.2-.8.3-1.2.3",
        },
      },
      { t: "circle", a: { cx: "12", cy: "12", r: "3" } },
    ],
  },
  icecream: {
    cat: "sweet",
    nodes: [
      { t: "path", a: { d: "m7 11 4.08 10.35a1 1 0 0 0 1.84 0L17 11" } },
      { t: "path", a: { d: "M17 7A5 5 0 0 0 7 7" } },
      { t: "path", a: { d: "M17 7a2 2 0 0 1 0 4H7a2 2 0 0 1 0-4" } },
    ],
  },
  candy: {
    cat: "sweet",
    nodes: [
      { t: "path", a: { d: "M10 7v10.9" } },
      { t: "path", a: { d: "M14 6.1V17" } },
      {
        t: "path",
        a: {
          d: "M16 7V3a1 1 0 0 1 1.707-.707 2.5 2.5 0 0 0 2.152.717 1 1 0 0 1 1.131 1.131 2.5 2.5 0 0 0 .717 2.152A1 1 0 0 1 21 8h-4",
        },
      },
      {
        t: "path",
        a: {
          d: "M16.536 7.465a5 5 0 0 0-7.072 0l-2 2a5 5 0 0 0 0 7.07 5 5 0 0 0 7.072 0l2-2a5 5 0 0 0 0-7.07",
        },
      },
      {
        t: "path",
        a: {
          d: "M8 17v4a1 1 0 0 1-1.707.707 2.5 2.5 0 0 0-2.152-.717 1 1 0 0 1-1.131-1.131 2.5 2.5 0 0 0-.717-2.152A1 1 0 0 1 3 16h4",
        },
      },
    ],
  },
  chips: {
    cat: "sweet",
    nodes: [
      { t: "path", a: { d: "M6 3h12l-1 3 1 3v6l-1 3 1 3H6l1-3-1-3V9l1-3z" } },
      { t: "circle", a: { cx: "12", cy: "12", r: "2.5" } },
    ],
  },
  popcorn: {
    cat: "sweet",
    nodes: [
      {
        t: "path",
        a: { d: "M18 8a2 2 0 0 0 0-4 2 2 0 0 0-4 0 2 2 0 0 0-4 0 2 2 0 0 0-4 0 2 2 0 0 0 0 4" },
      },
      { t: "path", a: { d: "M10 22 9 8" } },
      { t: "path", a: { d: "m14 22 1-14" } },
      {
        t: "path",
        a: {
          d: "M20 8c.5 0 .9.4.8 1l-2.6 12c-.1.5-.7 1-1.2 1H7c-.6 0-1.1-.4-1.2-1L3.2 9c-.1-.6.3-1 .8-1Z",
        },
      },
    ],
  },
  nuts: {
    cat: "sweet",
    nodes: [
      {
        t: "path",
        a: {
          d: "M16.847 5.847 20 9a7.23 7.23 0 0 1 1.551 7.516C21.241 17.352 21 17.932 21 19v1a1 1 0 0 1-1 1h-1c-1.069 0-1.648.242-2.485.552A7.2 7.2 0 0 1 9.002 20l-3.155-3.153",
        },
      },
      {
        t: "path",
        a: {
          d: "M18.21 5.43c-1.71.69-5.07 1.07-6.71 1.07.46 1.38.91 2.74.61 4.88a.88.88 0 0 1-.73.74c-1.78.28-3.54-.17-4.88-.62 0 1.64-.38 5-1.07 6.71-.21.52-.82.55-1.17.12A10 10 0 0 1 18.33 4.26c.43.35.4.97-.12 1.17",
        },
      },
      { t: "path", a: { d: "M4.93 4.93 3 3a.7.7 0 0 1 0-1" } },
    ],
  },
  apple: {
    cat: "produce",
    nodes: [
      { t: "path", a: { d: "M12 6.528V3a1 1 0 0 1 1-1" } },
      {
        t: "path",
        a: {
          d: "M18.237 21A15 15 0 0 0 22 11a6 6 0 0 0-10-4.472A6 6 0 0 0 2 11a15.1 15.1 0 0 0 3.763 10 3 3 0 0 0 3.648.648 5.5 5.5 0 0 1 5.178 0A3 3 0 0 0 18.237 21",
        },
      },
    ],
  },
  banana: {
    cat: "produce",
    nodes: [
      { t: "path", a: { d: "M4 13c3.5-2 8-2 10 2a5.5 5.5 0 0 1 8 5" } },
      {
        t: "path",
        a: {
          d: "M5.15 17.89c5.52-1.52 8.65-6.89 7-12C11.55 4 11.5 2 13 2c3.22 0 5 5.5 5 8 0 6.5-4.2 12-10.49 12C5.11 22 2 22 2 20c0-1.5 1.14-1.55 3.15-2.11",
        },
      },
    ],
  },
  orange: {
    cat: "produce",
    nodes: [
      {
        t: "path",
        a: {
          d: "M21.66 17.67a1.08 1.08 0 0 1-.04 1.6A12 12 0 0 1 4.73 2.38a1.1 1.1 0 0 1 1.61-.04z",
        },
      },
      { t: "path", a: { d: "M19.65 15.66A8 8 0 0 1 8.35 4.34" } },
      { t: "path", a: { d: "m14 10-5.5 5.5" } },
      { t: "path", a: { d: "M14 17.85V10H6.15" } },
    ],
  },
  grapes: {
    cat: "produce",
    nodes: [
      { t: "path", a: { d: "M22 5V2l-5.89 5.89" } },
      { t: "circle", a: { cx: "16.6", cy: "15.89", r: "3" } },
      { t: "circle", a: { cx: "8.11", cy: "7.4", r: "3" } },
      { t: "circle", a: { cx: "12.35", cy: "11.65", r: "3" } },
      { t: "circle", a: { cx: "13.91", cy: "5.85", r: "3" } },
      { t: "circle", a: { cx: "18.15", cy: "10.09", r: "3" } },
      { t: "circle", a: { cx: "6.56", cy: "13.2", r: "3" } },
      { t: "circle", a: { cx: "10.8", cy: "17.44", r: "3" } },
      { t: "circle", a: { cx: "5", cy: "19", r: "3" } },
    ],
  },
  berries: {
    cat: "produce",
    nodes: [
      { t: "path", a: { d: "M2 17a5 5 0 0 0 10 0c0-2.76-2.5-5-5-3-2.5-2-5 .24-5 3" } },
      { t: "path", a: { d: "M12 17a5 5 0 0 0 10 0c0-2.76-2.5-5-5-3-2.5-2-5 .24-5 3" } },
      { t: "path", a: { d: "M7 14c3.22-2.91 4.29-8.75 5-12 1.66 2.38 4.94 9 5 12" } },
      { t: "path", a: { d: "M22 9c-4.29 0-7.14-2.33-10-7 5.71 0 10 4.67 10 7" } },
    ],
  },
  carrot: {
    cat: "produce",
    nodes: [
      {
        t: "path",
        a: { d: "M15 16a1 1 0 0 0-7-7q-4 4-5.987 12.385a.5.5 0 0 0 .602.602Q11 20 15 16l-3-3" },
      },
      { t: "path", a: { d: "M15 9q4 4 7 0-3-4-7 0 4-4 0-7-4 3 0 7" } },
      { t: "path", a: { d: "m8 15-2.58-2.58" } },
    ],
  },
  greens: {
    cat: "produce",
    nodes: [
      {
        t: "path",
        a: {
          d: "M2 22c1.25-.987 2.27-1.975 3.9-2.2a5.56 5.56 0 0 1 3.8 1.5 4 4 0 0 0 6.187-2.353 3.5 3.5 0 0 0 3.69-5.116A3.5 3.5 0 0 0 20.95 8 3.5 3.5 0 1 0 16 3.05a3.5 3.5 0 0 0-5.831 1.373 3.5 3.5 0 0 0-5.116 3.69 4 4 0 0 0-2.348 6.155C3.499 15.42 4.409 16.712 4.2 18.1 3.926 19.743 3.014 20.732 2 22",
        },
      },
      { t: "path", a: { d: "M2 22 17 7" } },
    ],
  },
} satisfies Record<string, FoodGlyph>;

export type FoodIconId = keyof typeof FOOD_GLYPHS;
