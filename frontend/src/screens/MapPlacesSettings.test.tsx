import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { type MapPlaces, type MapRegion, api } from "../api/client";
import {
  MapPlacesLines,
  mapPlacesSummary,
  progressMeta,
  regionMeta,
  useMapPlaces,
} from "./MapPlacesSettings";

const READY: MapRegion = {
  code: "US-FL",
  name: "Florida",
  status: "ready",
  release: "2026-12-16.0",
  place_count: 1_458_309,
  error: "",
  started_at: "2026-12-25T15:00:00Z",
  finished_at: "2026-12-25T15:04:00Z",
};

const STATES = [
  { code: "US-AL", name: "Alabama" },
  { code: "US-FL", name: "Florida" },
  { code: "US-GA", name: "Georgia" },
];

function places(regions: MapRegion[], busy = ""): MapPlaces {
  return { regions, states: STATES, busy };
}

function Harness(): React.ReactNode {
  const m = useMapPlaces();
  return (
    <>
      <p data-testid="summary">{mapPlacesSummary(m)}</p>
      <MapPlacesLines m={m} />
    </>
  );
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

// The owner asked for Florida on the box and a way to add other states with no terminal.
describe("Map places", () => {
  it("lists a state on the box and offers only the others to download", async () => {
    vi.spyOn(api, "mapPlaces").mockResolvedValue(places([READY]));
    render(<Harness />);
    const list = await screen.findByRole("list", { name: "States on the box" });
    expect(within(list).getByText("Florida")).toBeInTheDocument();
    expect(within(list).getByText(/1\.5M places/)).toBeInTheDocument();
    expect(screen.getByTestId("summary")).toHaveTextContent("Florida");
    const picker = screen.getByRole("combobox", { name: "State to download" });
    const offered = within(picker)
      .getAllByRole("option")
      .map((o) => o.textContent);
    expect(offered).toEqual(["Alabama", "Georgia"]);
  });

  it("downloads the picked state and polls while it loads", async () => {
    const loading = { ...READY, code: "US-GA", name: "Georgia", status: "loading" as const };
    const list = vi
      .spyOn(api, "mapPlaces")
      .mockResolvedValueOnce(places([]))
      .mockResolvedValue(places([{ ...loading, status: "ready", place_count: 900 }]));
    const download = vi
      .spyOn(api, "mapPlacesDownload")
      .mockResolvedValue(places([loading], "US-GA"));
    render(<Harness />);
    const picker = await screen.findByRole("combobox", { name: "State to download" });
    fireEvent.change(picker, { target: { value: "US-GA" } });
    fireEvent.click(screen.getByRole("button", { name: "Download" }));
    expect(download).toHaveBeenCalledWith("US-GA");
    await waitFor(() =>
      expect(screen.getByTestId("summary")).toHaveTextContent("Downloading Georgia…"),
    );
    expect(screen.getByRole("button", { name: "Download" })).toBeDisabled();
    await waitFor(() => expect(list).toHaveBeenCalledTimes(2), { timeout: 5000 });
    await waitFor(() => expect(screen.getByTestId("summary")).toHaveTextContent("Georgia"));
  });

  // The owner asked for a progress bar, drawn from what the box reports rather than a timer.
  it("draws the box's own progress as a bar, and sweeps while it has no figure", async () => {
    const loading = { ...READY, status: "loading" as const, place_count: 0 };
    vi.spyOn(api, "mapPlaces").mockResolvedValue({
      ...places([loading], "US-FL"),
      progress: { step: "reading", places: 240_000, percent: 37.6 },
    });
    render(<Harness />);
    const bar = await screen.findByRole("progressbar", { name: "Downloading Florida" });
    expect(bar).toHaveAttribute("aria-valuenow", "37");
    expect(screen.getByText("240K places so far · 37%")).toBeInTheDocument();
    expect(screen.getByTestId("summary")).toHaveTextContent("Downloading Florida · 37%");

    expect(progressMeta({ step: "release", places: 0, percent: null })).toBe(
      "Finding the newest Overture release…",
    );
    expect(progressMeta({ step: "reading", places: 0, percent: null })).toBe("Starting the read…");
    expect(progressMeta({ step: "saving", places: 1_458_309, percent: null })).toBe(
      "Saving 1.5M places…",
    );
  });

  it("sweeps the bar for a box older than the progress report", async () => {
    const loading = { ...READY, status: "loading" as const, place_count: 0 };
    vi.spyOn(api, "mapPlaces").mockResolvedValue(places([loading], "US-FL"));
    render(<Harness />);
    const bar = await screen.findByRole("progressbar", { name: "Downloading Florida" });
    expect(bar).not.toHaveAttribute("aria-valuenow");
    expect(bar).toHaveClass("sweep");
    expect(screen.getByText(/a big state takes a few minutes/)).toBeInTheDocument();
  });

  it("removes a state only on a second tap", async () => {
    vi.spyOn(api, "mapPlaces").mockResolvedValue(places([READY]));
    const remove = vi.spyOn(api, "mapPlacesRemove").mockResolvedValue(places([]));
    render(<Harness />);
    fireEvent.click(await screen.findByRole("button", { name: "Remove" }));
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Tap to remove" }));
    expect(remove).toHaveBeenCalledWith("US-FL");
    await waitFor(() => expect(screen.getByTestId("summary")).toHaveTextContent("None"));
  });

  it("says a failed refresh kept the old places, and shows a refused download", async () => {
    const failed = { ...READY, status: "failed" as const, error: "Could not list it." };
    expect(regionMeta(failed)).toMatch(/^Kept 1\.5M places · .* · Could not list it\.$/);
    expect(regionMeta({ ...failed, place_count: 0 })).toBe("Could not list it.");
    vi.spyOn(api, "mapPlaces").mockResolvedValue(places([failed]));
    vi.spyOn(api, "mapPlacesDownload").mockRejectedValue(new Error("US-GA is still downloading"));
    render(<Harness />);
    fireEvent.click(await screen.findByRole("button", { name: "Refresh" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("US-GA is still downloading");
  });
});
