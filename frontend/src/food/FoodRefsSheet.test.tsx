import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { FoodRefsSheet } from "./FoodRefsSheet";
import type { FoodRefSource } from "./types";

function source(over: Partial<FoodRefSource>): FoodRefSource {
  return {
    id: "usda",
    title: "USDA FoodData Central",
    licence: "Public domain (CC0)",
    size_bytes: 465564421,
    state: "idle",
    bytes_done: 0,
    bytes_total: 0,
    rows: 0,
    release: "",
    error: "",
    finished_at: null,
    ...over,
  };
}

describe("FoodRefsSheet", () => {
  beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("offers a download, then shows its progress until it is ready", async () => {
    const usda = source({});
    const off = source({
      id: "off",
      title: "Open Food Facts",
      licence: "ODbL",
      size_bytes: 1.58e9,
    });
    const list = vi
      .spyOn(api, "foodRefs")
      .mockResolvedValueOnce([usda, off])
      .mockResolvedValueOnce([
        source({ state: "importing", bytes_done: 50, bytes_total: 100 }),
        off,
      ])
      .mockResolvedValue([
        source({ state: "ready", rows: 1972114, release: "Branded 2026-10" }),
        off,
      ]);
    const install = vi
      .spyOn(api, "foodInstallRef")
      .mockResolvedValue([source({ state: "downloading", bytes_done: 10, bytes_total: 100 }), off]);
    render(<FoodRefsSheet onClose={() => {}} />);

    fireEvent.click(await screen.findByRole("button", { name: "Download 466 MB" }));
    expect(install).toHaveBeenCalledWith("usda");
    expect(await screen.findByText("Downloading… 10%")).toBeTruthy();
    expect(screen.getByLabelText("USDA FoodData Central progress")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Download 1.6 GB" })).toBeTruthy();

    await act(async () => {
      vi.advanceTimersByTime(2100);
    });
    expect(await screen.findByText("Reading it in…")).toBeTruthy();
    await act(async () => {
      vi.advanceTimersByTime(2100);
    });
    expect(await screen.findByText("2.0 million foods · Branded 2026-10")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Update" })).toBeTruthy();
    expect(list).toHaveBeenCalledTimes(3);
  });

  it("removes a table only on the second tap", async () => {
    vi.spyOn(api, "foodRefs").mockResolvedValue([source({ state: "ready", rows: 5 })]);
    const remove = vi.spyOn(api, "foodRemoveRef").mockResolvedValue();
    render(<FoodRefsSheet onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Remove" }));
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Tap again to remove" }));
    await act(async () => {});
    expect(remove).toHaveBeenCalledWith("usda");
  });

  it("shows why a download failed and offers it again", async () => {
    vi.spyOn(api, "foodRefs").mockResolvedValue([
      source({ state: "failed", error: "Needs 4 GB free on the box, has 1 GB." }),
    ]);
    render(<FoodRefsSheet onClose={() => {}} />);
    expect(await screen.findByText("Needs 4 GB free on the box, has 1 GB.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Remove" })).toBeTruthy();
  });

  it("keeps an unfinished update's reason under a copy that still answers", async () => {
    vi.spyOn(api, "foodRefs").mockResolvedValue([
      source({ state: "ready", rows: 5, error: "The box restarted during the download." }),
    ]);
    render(<FoodRefsSheet onClose={() => {}} />);
    expect(await screen.findByText("The box restarted during the download.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Update" })).toBeTruthy();
  });

  it("words an older box's raw URL-and-digest failure as a sentence", async () => {
    const raw =
      "https://fdc.nal.usda.gov/fdc-datasets/FoodData_Central_branded_food_csv_2026-10-29.zip:" +
      " got 8083c1ee3d64d34b2ce5339bfca691b5c46cc675e51a938a64cb7c7eb9eab5e5";
    vi.spyOn(api, "foodRefs").mockResolvedValue([source({ state: "failed", error: raw })]);
    render(<FoodRefsSheet onClose={() => {}} />);
    expect(
      await screen.findByText("The download didn't match what was expected. Try again later."),
    ).toBeTruthy();
    expect(screen.queryByText(/https:/)).toBeNull();
    const again = screen.getByRole("button", { name: "Try again" });
    const remove = screen.getByRole("button", { name: "Remove" });
    // One pair of equal buttons: the same class, side by side.
    expect(again.className).toContain("food-btn");
    expect(remove.className).toBe("food-btn food-btn-danger");
    fireEvent.click(remove);
    expect(screen.getByRole("button", { name: "Tap again to remove" }).className).toContain(
      "armed",
    );
  });

  it("shows the box's own sentence as it is", async () => {
    const plain = "USDA FoodData Central kept sending a different copy of its files.";
    vi.spyOn(api, "foodRefs").mockResolvedValue([source({ state: "failed", error: plain })]);
    render(<FoodRefsSheet onClose={() => {}} />);
    expect(await screen.findByText(plain)).toBeTruthy();
  });
});
