import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, type DoorTalk, api } from "../api/client";
import { DoorVisitors } from "./DoorVisitors";

function talk(over: Partial<DoorTalk> = {}): DoorTalk {
  return {
    id: "t1",
    camera_id: "a1b2c3d4e5f6",
    camera_name: "Porch",
    event_id: null,
    started_by: "motion",
    live: false,
    taken_over: true,
    end_reason: "silence",
    summary: "From the door: water company, side gate",
    lines: [
      { who: "jerv", text: "Hi, I'm the house assistant." },
      { who: "owner", text: "(spoke)" },
    ],
    audio_s: 80,
    created_at: new Date().toISOString(),
    ended_at: new Date().toISOString(),
    ...over,
  };
}

beforeEach(() => {
  URL.createObjectURL = vi.fn(() => "blob:talk");
  URL.revokeObjectURL = vi.fn();
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("Visitors", () => {
  it("lists each talk with its summary, plays it and opens its transcript", async () => {
    vi.spyOn(api, "doorTalks").mockResolvedValue([talk()]);
    vi.spyOn(api, "doorTalkAudio").mockResolvedValue(new Blob(["wav"], { type: "audio/wav" }));
    render(<DoorVisitors onOpenLive={vi.fn()} />);
    expect(await screen.findByText(/water company, side gate/)).toBeTruthy();
    expect(screen.getByText(/1 min 20 s · jerv, then you · the visitor went quiet/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Transcript" }));
    expect(screen.getByText("Spoke aloud")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Play/ }));
    await waitFor(() => expect(api.doorTalkAudio).toHaveBeenCalledWith("t1"));
    await waitFor(() =>
      expect(document.querySelector("audio")?.getAttribute("src")).toBe("blob:talk"),
    );
  });

  it("sends a talk still running to the live view, and says when a recording is gone", async () => {
    vi.spyOn(api, "doorTalks").mockResolvedValue([
      talk({ id: "t2", live: true, summary: "" }),
      talk({ id: "t3", camera_name: "Gate" }),
    ]);
    vi.spyOn(api, "doorTalkAudio").mockRejectedValue(new ApiError(404, "no recording"));
    const open = vi.fn();
    render(<DoorVisitors onOpenLive={open} />);
    fireEvent.click(await screen.findByRole("button", { name: "Open the live view" }));
    expect(open).toHaveBeenCalledWith("a1b2c3d4e5f6");
    expect(screen.getByText(/Talking now/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Play/ }));
    expect(await screen.findByText("No recording kept")).toBeTruthy();
  });

  it("says when there are none, and when they can't be read", async () => {
    vi.spyOn(api, "doorTalks").mockResolvedValue([]);
    const { unmount } = render(<DoorVisitors onOpenLive={vi.fn()} />);
    expect(await screen.findByText(/No one has talked at a door yet/)).toBeTruthy();
    unmount();
    vi.mocked(api.doorTalks).mockRejectedValue(new ApiError(500, "the box is busy"));
    render(<DoorVisitors onOpenLive={vi.fn()} />);
    expect(await screen.findByText("the box is busy")).toBeTruthy();
  });
});
