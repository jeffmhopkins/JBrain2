import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ShareModeContext } from "../shareMode";
import { claimPlayer, releasePlayer } from "./chatPlayers";
import { NarrationCard, narrationLines } from "./narrationCard";
import { ToolView } from "./registry";

const M = "0a1b2c3d-0000-4000-8000-0000000000bb";

function show(data: Record<string, unknown>, shared = false) {
  return render(
    <ShareModeContext.Provider value={shared}>
      <ToolView payload={{ view: "narration_lines", surface: "inline", data, refs: [] }} />
    </ShareModeContext.Provider>,
  );
}

const DATA = {
  manifest_id: M,
  lines: [
    { name: "n1.wav", text: "Once upon a time.", duration_s: 2.2 },
    { name: "n2.wav", text: "The end.", duration_s: 1.4 },
  ],
};

describe("narration_lines", () => {
  beforeEach(() => {
    // jsdom has no media playback: a pause says so, as a browser's does.
    vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
    vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(function (
      this: HTMLMediaElement,
    ) {
      this.dispatchEvent(new Event("pause"));
    });
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("shows one recording as one card of its lines", () => {
    show(DATA);
    expect(screen.getByText("Narration · 2 lines")).toBeTruthy();
    expect(screen.getByText("0:04")).toBeTruthy();
    expect(screen.getByText("Once upon a time.")).toBeTruthy();
    expect(screen.getByText("The end.")).toBeTruthy();
  });

  it("plays a line from the owner-only route by manifest and name, one at a time", () => {
    const { container } = show(DATA);
    const audio = container.querySelector("audio") as HTMLAudioElement;
    fireEvent.click(screen.getByRole("button", { name: "Play line: Once upon a time." }));
    expect(audio.getAttribute("src")).toBe(`/api/videos/assets/${M}/narration/n1.wav`);
    expect(screen.getByRole("button", { name: "Pause line: Once upon a time." })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Play line: The end." }));
    expect(audio.getAttribute("src")).toBe(`/api/videos/assets/${M}/narration/n2.wav`);
    expect(screen.getByRole("button", { name: "Play line: Once upon a time." })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Pause line: The end." }));
    expect(screen.getByRole("button", { name: "Play line: The end." })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Play line: The end." }));
    fireEvent.ended(audio);
    expect(screen.getByRole("button", { name: "Play line: The end." })).toBeTruthy();
  });

  it("resumes a paused line, and an aborted load of the last line leaves the new row on", async () => {
    let abort: (e: unknown) => void = () => {};
    vi.mocked(HTMLMediaElement.prototype.play).mockImplementationOnce(
      () =>
        new Promise((_ok, no) => {
          abort = no;
        }),
    );
    const { container } = show(DATA);
    const audio = container.querySelector("audio") as HTMLAudioElement;
    fireEvent.click(screen.getByRole("button", { name: "Play line: Once upon a time." }));
    fireEvent.click(screen.getByRole("button", { name: "Play line: The end." }));
    await act(async () => abort(new DOMException("switched", "AbortError")));
    expect(screen.getByRole("button", { name: "Pause line: The end." })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Pause line: The end." }));
    const set = vi.spyOn(audio, "src", "set");
    fireEvent.click(screen.getByRole("button", { name: "Play line: The end." }));
    expect(set).not.toHaveBeenCalled();
  });

  it("clears only its own row when a line fails to play", async () => {
    vi.mocked(HTMLMediaElement.prototype.play).mockRejectedValueOnce(new Error("gone"));
    show(DATA);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Play line: Once upon a time." }));
    });
    expect(screen.getByRole("button", { name: "Play line: Once upon a time." })).toBeTruthy();
  });

  it("pauses a music card's track when a line starts, and the other way round", () => {
    const { container } = show(DATA);
    const line = container.querySelector("audio") as HTMLAudioElement;
    const track = document.createElement("audio");
    claimPlayer(track);
    fireEvent.play(line);
    expect(HTMLMediaElement.prototype.pause).toHaveBeenCalled();
    vi.mocked(HTMLMediaElement.prototype.pause).mockClear();
    claimPlayer(track);
    expect(HTMLMediaElement.prototype.pause).toHaveBeenCalledTimes(1);
    releasePlayer(track);
  });

  it("renders nothing without a manifest or lines, and a placeholder in a share", () => {
    expect(show({ lines: DATA.lines }).container.textContent).toBe("");
    cleanup();
    expect(show({ manifest_id: M, lines: [] }).container.textContent).toBe("");
    cleanup();
    expect(show(DATA, true).container.textContent).toContain("Narration not included");
  });

  it("drops a line with no name and reads a bad length as none", () => {
    expect(
      narrationLines({ lines: [null, { text: "x" }, { name: "n1.wav", duration_s: -1 }] }),
    ).toEqual([{ name: "n1.wav", text: "", durationS: 0 }]);
    expect(narrationLines({ lines: "nope" })).toEqual([]);
  });

  const LONG = {
    manifest_id: M,
    lines: Array.from({ length: 6 }, (_, i) => ({
      name: `n${i + 1}.wav`,
      text: `Line ${i + 1}.`,
      duration_s: 1,
    })),
  };

  it("folds a long recording behind a toggle, and stops a line folded away while playing", () => {
    show(LONG);
    expect(screen.getByText("Narration · 6 lines")).toBeTruthy();
    expect(screen.getByText("Line 2.")).toBeTruthy();
    expect(screen.queryByText("Line 3.")).toBeNull();
    const more = screen.getByRole("button", { name: "Show all 6 lines" });
    expect(more.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(more);
    expect(screen.getByText("Line 6.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Play line: Line 5." }));
    vi.mocked(HTMLMediaElement.prototype.pause).mockClear();
    fireEvent.click(screen.getByRole("button", { name: "Show less" }));
    expect(screen.queryByText("Line 5.")).toBeNull();
    expect(HTMLMediaElement.prototype.pause).toHaveBeenCalled();
  });

  it("keeps a visible playing line going when it folds", () => {
    show(LONG);
    fireEvent.click(screen.getByRole("button", { name: "Show all 6 lines" }));
    fireEvent.click(screen.getByRole("button", { name: "Play line: Line 1." }));
    vi.mocked(HTMLMediaElement.prototype.pause).mockClear();
    fireEvent.click(screen.getByRole("button", { name: "Show less" }));
    expect(HTMLMediaElement.prototype.pause).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Pause line: Line 1." })).toBeTruthy();
  });

  it("shows every line with no toggle when short or opened from Artifacts", () => {
    show({ ...LONG, lines: LONG.lines.slice(0, 4) });
    expect(screen.getByText("Line 4.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Show all/ })).toBeNull();
    cleanup();
    render(<NarrationCard data={LONG} full />);
    expect(screen.getByText("Line 6.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Show all/ })).toBeNull();
  });
});
