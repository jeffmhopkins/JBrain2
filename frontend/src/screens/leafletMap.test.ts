import { afterEach, describe, expect, it, vi } from "vitest";
import { CREDIT_SHOW_MS, createLocationMap } from "./leafletMap";
import { MAP_CREDIT } from "./tileScheme";

describe("the location map's credit", () => {
  afterEach(() => {
    vi.useRealTimers();
    document.body.innerHTML = "";
  });

  it("shows on load, folds to an i, and opens again on a tap", () => {
    vi.useFakeTimers();
    if (!("ResizeObserver" in globalThis)) {
      vi.stubGlobal(
        "ResizeObserver",
        class {
          observe() {}
          disconnect() {}
        },
      );
    }
    const el = document.createElement("div");
    document.body.append(el);
    const map = createLocationMap(el);
    const credit = el.querySelector<HTMLElement>(".lr-credit");
    expect(credit?.textContent).toBe(MAP_CREDIT);
    // Leaflet's own "Leaflet" prefix and white bar are gone.
    expect(el.querySelectorAll(".leaflet-control-attribution")).toHaveLength(1);
    expect(credit?.classList.contains("lr-credit-folded")).toBe(false);
    vi.advanceTimersByTime(CREDIT_SHOW_MS);
    expect(credit?.classList.contains("lr-credit-folded")).toBe(true);
    expect(credit?.getAttribute("aria-expanded")).toBe("false");
    credit?.click();
    expect(credit?.classList.contains("lr-credit-folded")).toBe(false);
    map.destroy();
  });
});
