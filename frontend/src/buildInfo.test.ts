// The box builds the PWA with no .git, so a missing revision must read as something true.

import { describe, expect, it } from "vitest";
import { buildLabel } from "./buildInfo";

describe("buildLabel", () => {
  it("is the commit when the build was stamped", () => {
    expect(buildLabel("b69df7fee", "2026-12-24T10:00:00Z")).toBe("b69df7fee");
  });

  it("falls back to the build date, then to Not stamped, never unknown", () => {
    expect(buildLabel("", "2026-12-24T10:00:00Z")).toBe(
      `Built ${new Date("2026-12-24T10:00:00Z").toLocaleDateString()}`,
    );
    expect(buildLabel("", "")).toBe("Not stamped");
    expect(buildLabel("", "not a date")).toBe("Not stamped");
  });
});
