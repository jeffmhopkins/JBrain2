import { afterEach, describe, expect, it } from "vitest";
import "./jb_puppet.js";

// The driver's painted style, run in the page: a painted puppet's mouth shapes and closed
// eyes are pictures it shows one at a time, never two blended.
const SHAPES = ["ee", "eh", "ah", "oh", "oo", "fv"];

function rig(shapes: string[]): string {
  const parts = shapes.map((s) => `<image id="pk-mouth-${s}" opacity="0"/>`).join("");
  const eyes = `<image id="pk-eye-l" opacity="0"/><image id="pk-eye-r" opacity="0"/>`;
  const rect = `<rect id="pk-mouth" x="10" y="10" width="40" height="20"/>`;
  return `<svg id="pk"><g id="pk-head"><image/>${eyes}${parts}${rect}</g></svg>`;
}

function mount(shapes: string[], cues: [number, number, string][], style = "painted") {
  document.body.innerHTML = rig(shapes);
  const driver = (
    window as unknown as { JBPuppet: { mount: (...a: unknown[]) => { draw(t: number): void } } }
  ).JBPuppet;
  return driver.mount(
    { duration: () => 1, fromTo: () => undefined },
    {
      key: "pk",
      mouth: { style },
      motion: { bob: 0, blink: 0.5, brow: 0 },
      seed: 7,
      duration: 10,
      lines: [{ start: 0, dur: 10, cues }],
    },
  );
}

const shown = () =>
  SHAPES.filter((s) => document.getElementById(`pk-mouth-${s}`)?.getAttribute("opacity") === "1");

afterEach(() => {
  document.body.innerHTML = "";
});

describe("jb_puppet painted style", () => {
  it("shows exactly the shape each cue calls for, and none at rest", () => {
    const cues: [number, number, string][] = [
      [0, 1, "X"],
      [1, 2, "B"],
      [2, 3, "C"],
      [3, 4, "D"],
      [4, 5, "E"],
      [5, 6, "F"],
      [6, 7, "G"],
      [7, 8, "H"],
      [8, 9, "A"],
    ];
    const p = mount(SHAPES, cues);
    const want = [[], ["ee"], ["eh"], ["ah"], ["oh"], ["oo"], ["fv"], ["eh"], []];
    want.forEach((w, i) => {
      p.draw(i + 0.5);
      expect(shown()).toEqual(w);
    });
    // The marker rect is left alone: no drawn mouth is added beside it.
    expect(document.querySelectorAll("#pk-head > g")).toHaveLength(0);
  });

  it("covers a shape the image model didn't paint with the next nearest", () => {
    const p = mount(
      ["eh", "oh"],
      [
        [0, 1, "F"],
        [1, 2, "B"],
        [2, 3, "D"],
        [3, 4, "G"],
      ],
    );
    p.draw(0.5);
    expect(shown()).toEqual(["oh"]);
    // A consonant without its own shape rests shut, never a vowel's open mouth.
    p.draw(1.5);
    expect(shown()).toEqual([]);
    p.draw(2.5);
    expect(shown()).toEqual(["eh"]);
    p.draw(3.5);
    expect(shown()).toEqual([]);
    // With none of a vowel's own fallbacks painted, any open mouth beats a shut one.
    const sparse = mount(["oo", "fv"], [[0, 1, "C"]]);
    sparse.draw(0.5);
    expect(shown()).toEqual(["oo"]);
  });

  it("blinks by showing the closed eyes whole, and talks with lips when no shapes came", () => {
    const p = mount(SHAPES, [[0, 10, "X"]]);
    const eye = () => document.getElementById("pk-eye-l")?.getAttribute("opacity");
    const seen = new Set<string | null | undefined>();
    for (let t = 0; t < 10; t += 1 / 60) {
      p.draw(t);
      seen.add(eye());
    }
    expect([...seen].sort()).toEqual(["0", "1"]);
    mount([], [[0, 10, "D"]]).draw(0.5);
    expect(document.querySelectorAll("#pk-head > g")).toHaveLength(1);
  });
});
