import { describe, expect, it } from "vitest";
import { fillLevel } from "../components/Omnibox";
import { compactLevels } from "./compaction";

describe("compactLevels", () => {
  // The same values backend/tests/unit/test_history_replay.py pins for `compact_levels`.
  it("is fractions of a 262k window and capped on a 1M one", () => {
    expect(compactLevels(262_144)).toEqual({ suggest: 157_286, force: 209_715, keep: 131_072 });
    expect(compactLevels(1_048_576)).toEqual({ suggest: 393_216, force: 524_288, keep: 262_144 });
  });

  it("tints the meter at the suggest and force levels, not at a share of the window", () => {
    expect(fillLevel(380_000, 1_048_576)).toBe("");
    expect(fillLevel(400_000, 1_048_576)).toBe("mid");
    expect(fillLevel(530_000, 1_048_576)).toBe("high");
    expect(fillLevel(10, 0)).toBe("");
  });
});
