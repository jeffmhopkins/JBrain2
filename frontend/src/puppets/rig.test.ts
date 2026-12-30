import { describe, expect, it } from "vitest";
import { lookOf, mouthBox, pictureAt, readPhoto } from "./rig";

describe("rig reads", () => {
  it("reads the mouth box in the picture's pixels, whatever the attribute order", () => {
    const svg = '<rect opacity="0" height="40" width="60" y="300" x="200" id="k-mouth"/>';
    expect(mouthBox(svg, "k")).toEqual([200, 212, 260, 252]);
    expect(mouthBox('<rect id="k-mouth" x="a"/>', "k")).toBeNull();
    expect(mouthBox('<rect id="other-mouth" x="1" y="1" width="1" height="1"/>', "k")).toBeNull();
  });

  it("calls a rig without a shut mouth felt", () => {
    expect(lookOf('<image id="k-mouth-ee"/><image id="k-mouth-eh"/>', "k")).toBe("felt");
    expect(lookOf('<image id="k-mouth-mm"/><image id="k-mouth-ee"/>', "k")).toBe("picture");
  });

  it("maps a point on a letterboxed stage into the picture, clamped to it", () => {
    const el = document.createElement("div");
    // Twice as wide as the rig's view: it sits centered, 256 pixels in from each side.
    el.getBoundingClientRect = () => DOMRect.fromRect({ x: 0, y: 0, width: 1024, height: 600 });
    expect(pictureAt(el, 256 + 100, 88 + 50)).toEqual([100, 50]);
    expect(pictureAt(el, 0, 0)).toEqual([0, 0]);
    expect(pictureAt(el, 2000, 2000)).toEqual([512, 512]);
    el.getBoundingClientRect = () => DOMRect.fromRect({ x: 0, y: 0, width: 0, height: 0 });
    expect(pictureAt(el, 10, 10)).toBeNull();
  });

  it("refuses a photo too big for the box", async () => {
    const big = new File([new Uint8Array(12 * 1024 * 1024 + 1)], "big.png");
    await expect(readPhoto(big)).rejects.toThrow("too big");
  });
});
