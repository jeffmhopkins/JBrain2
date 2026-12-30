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

  it("does not skip ahead when the thinking repeats itself", () => {
    const line = "Wait, let me re-check the numbers against the source article. ";
    const stream = `${line}${line}first fact. ${line}second fact. ${line}third fact. `;
    const cut = stream.indexOf("second");
    let acc = stream.slice(0, cut);
    acc = stitchTail(acc, stream.slice(cut - 120));
    expect(acc).toBe(stream);
  });

  it("keeps what it has on an empty tail", () => {
    expect(stitchTail("kept", "")).toBe("kept");
  });
});
