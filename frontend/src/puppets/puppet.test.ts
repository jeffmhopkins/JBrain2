import { afterEach, describe, expect, it } from "vitest";
import "./jb_puppet.js";

// The driver's painted style, run in the page: a painted puppet's mouth shapes and closed
// eyes are pictures it shows one at a time, never two blended.
const SHAPES = ["mm", "ee", "eh", "ah", "oh", "oo", "fv"];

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
    const want = [[], ["ee"], ["eh"], ["ah"], ["oh"], ["oo"], ["fv"], ["eh"], ["mm"]];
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
    // A B without "ee" takes the nearly shut f/v, never an open vowel.
    const noEe = mount(["ah", "fv"], [[0, 1, "B"]]);
    noEe.draw(0.5);
    expect(shown()).toEqual(["fv"]);
  });

  // The frame each swap is read at, after the driver's lead, on 2s at 30 fps.
  const F = 1 / 30;
  const at = (p: { draw(t: number): void }, frame: number) => {
    p.draw(frame * F - F + 0.001);
    return shown();
  };

  it("times swaps as replacement mouths: holds, closures, a short D, easing shut", () => {
    // A 1-frame C between two Es is held through; a 1-frame A is kept and lengthened.
    const p = mount(SHAPES, [
      [0, 10 * F, "E"],
      [10 * F, 11 * F, "C"],
      [11 * F, 20 * F, "E"],
      [20 * F, 21 * F, "A"],
      [21 * F, 23 * F, "D"],
      [23 * F, 40 * F, "B"],
    ]);
    expect(at(p, 10)).toEqual(["oh"]);
    // The closure, lengthened back to frame 19, shows a step early rather than a frame late.
    expect(at(p, 18)).toEqual(["mm"]);
    // A D under 3 frames is only a C: the wide mouth is kept for accents.
    expect(at(p, 20)).toEqual(["eh"]);
    expect(at(p, 30)).toEqual(["ee"]);
  });

  it("lands each swap on its sound or early, never late", () => {
    // A mouth starting just after a step's start used to wait for the next step.
    for (const start of [10.2, 10.6, 11.2, 11.6, 12.2, 12.6]) {
      document.body.innerHTML = rig(SHAPES);
      const p = mount(SHAPES, [
        [0, start * F, "E"],
        [start * F, 30 * F, "D"],
      ]);
      const first = [...Array(30).keys()].find((f) => {
        p.draw(f * F + 0.001);
        return shown().join() === "ah";
      });
      expect(first).toBeDefined();
      expect(first as number).toBeLessThanOrEqual(start);
      expect(first as number).toBeGreaterThanOrEqual(start - 2);
    }
  });

  it("opens a closure into a long vowel through the near-shut mouth, and eases a D shut", () => {
    const p = mount(SHAPES, [
      [0, 4 * F, "A"],
      [4 * F, 20 * F, "D"],
      [20 * F, 30 * F, "X"],
    ]);
    expect(at(p, 2)).toEqual(["mm"]);
    expect(at(p, 4)).toEqual(["ee"]);
    expect(at(p, 6)).toEqual(["ah"]);
    // The last two frames of the D are a C, so it shuts through a smaller mouth.
    expect(at(p, 18)).toEqual(["eh"]);
    expect(at(p, 24)).toEqual([]);
  });

  it("keeps a short syllable between closures, and holds every mouth two frames on the grid", () => {
    // "mama": a 1-frame vowel between two closures still opens the mouth.
    const p = mount(SHAPES, [
      [0, 6 * F, "A"],
      [6 * F, 7 * F, "C"],
      [7 * F, 13 * F, "A"],
    ]);
    const seen = [0, 2, 4, 6, 8, 10].map((f) => at(p, f).join());
    expect(seen).toContain("eh");
    // A line starting off the 2s grid still swaps every 2 frames, never 1 then 3.
    document.body.innerHTML = rig(SHAPES);
    const driver = (
      window as unknown as { JBPuppet: { mount: (...a: unknown[]) => { draw(t: number): void } } }
    ).JBPuppet;
    const cues: [number, number, string][] = [];
    for (let k = 0; k < 20; k++) cues.push([k * 4 * F, (k + 1) * 4 * F, k % 2 ? "C" : "B"]);
    const q = driver.mount(
      { duration: () => 1, fromTo: () => undefined },
      {
        key: "pk",
        mouth: { style: "painted" },
        motion: { bob: 0, blink: 0, brow: 0 },
        seed: 7,
        duration: 10,
        lines: [{ start: 37 / 30, dur: 3, cues }],
      },
    );
    const runs: number[] = [];
    let prev = "";
    let run = 0;
    for (let f = 40; f < 120; f++) {
      q.draw(f * F);
      const now = shown().join();
      if (now === prev) run++;
      else {
        if (prev) runs.push(run);
        prev = now;
        run = 1;
      }
    }
    expect(Math.min(...runs)).toBeGreaterThanOrEqual(2);
  });

  it("merges a blip of rest inside speech, and keeps a real pause", () => {
    const p = mount(SHAPES, [
      [0, 6 * F, "C"],
      [6 * F, 8 * F, "X"],
      [8 * F, 14 * F, "E"],
      [14 * F, 20 * F, "X"],
      [20 * F, 26 * F, "C"],
    ]);
    expect(at(p, 7)).toEqual(["eh"]);
    expect(at(p, 17)).toEqual([]);
  });

  it("merges a one-swap near-shut between vowels, and keeps a longer consonant", () => {
    const p = mount(SHAPES, [
      [0, 6 * F, "C"],
      [6 * F, 8 * F, "B"],
      [8 * F, 14 * F, "E"],
      [14 * F, 18 * F, "B"],
      [18 * F, 24 * F, "C"],
    ]);
    expect(at(p, 7)).toEqual(["eh"]);
    expect(at(p, 15)).toEqual(["ee"]);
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

describe("mountPuppet", () => {
  it("moves a waist-up puppet's arms where the said line's tags put them", async () => {
    const { mountPuppet } = await import("./puppet");
    document.body.innerHTML =
      `<svg id="pk"><g id="pk-head"><g id="pk-figure"></g><rect id="pk-mouth"/>` +
      `<image id="pk-pose-wave" opacity="0"/><rect id="pk-hole-wave" opacity="0"/></g></svg>`;
    const puppet = {
      mouth: { style: "lips" },
      motion: { bob: 0, blink: 0, brow: 0 },
      seed: 3,
    } as unknown as Parameters<typeof mountPuppet>[0];
    const said = {
      audio: "",
      media_type: "audio/wav",
      duration_s: 3,
      cues: [],
      gestures: [{ start: 1, gesture: "wave" }],
    };
    const draw = mountPuppet(puppet, "pk", said);
    const wave = () => document.getElementById("pk-pose-wave")?.getAttribute("opacity");
    draw?.(0.2);
    expect(wave()).toBe("0");
    draw?.(1.5);
    expect(wave()).toBe("1");
    expect(document.getElementById("pk-hole-wave")?.getAttribute("opacity")).toBe("1");
  });
});
