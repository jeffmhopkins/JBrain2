import { describe, expect, it } from "vitest";
import { stitchTail } from "./useStitchedTail";

describe("stitchTail", () => {
  const stream = Array.from({ length: 400 }, (_, i) => `word${i} `).join("");

  it("rebuilds the stream from overlapping sliding tails", () => {
    let acc = "";
    for (let end = 300; end <= stream.length; end += 37) {
      acc = stitchTail(acc, stream.slice(Math.max(0, end - 1200), end));
    }
    expect(stream.startsWith(acc)).toBe(true);
    expect(acc.length).toBeGreaterThan(stream.length - 40);
  });

  it("takes a growing prefix as is", () => {
    expect(stitchTail("abc", "abcdef")).toBe("abcdef");
  });

  it("starts over when a tail no longer overlaps", () => {
    expect(stitchTail(stream.slice(0, 500), "something new entirely")).toBe(
      "something new entirely",
    );
  });

  it("keeps what it has on an empty tail", () => {
    expect(stitchTail("kept", "")).toBe("kept");
  });
});
