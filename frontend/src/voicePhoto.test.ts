import { describe, expect, it } from "vitest";
import { PHOTO_MAX, photoSize } from "./voicePhoto";

describe("photoSize", () => {
  it("shrinks the long side to the cap, keeps the shape, and never grows a small photo", () => {
    expect(photoSize(4032, 3024)).toEqual({ w: PHOTO_MAX, h: 384 });
    expect(photoSize(3024, 4032)).toEqual({ w: 384, h: PHOTO_MAX });
    expect(photoSize(300, 200)).toEqual({ w: 300, h: 200 });
    expect(photoSize(10000, 1)).toEqual({ w: PHOTO_MAX, h: 1 });
  });
});
