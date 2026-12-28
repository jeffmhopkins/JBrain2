import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ReportPlayer, type ReportReadAloud } from "./ReportPlayer";
import { reportSections } from "./reportSections";

const MD = "## Headlines\nCongress passed a bill.\n## Space\nA launch is set.\n## Weather\nSunny.";
const MDS = reportSections(MD).map((s) => s.md);

function ra(over: Partial<ReportReadAloud> = {}): ReportReadAloud {
  return { playing: null, onToggle: vi.fn(), playSections: vi.fn(), progress: null, ...over };
}

describe("ReportPlayer", () => {
  it("starts folded to one big Play button that plays from the first story", () => {
    const readAloud = ra();
    render(<ReportPlayer playKey="k" reportMd={MD} readAloud={readAloud} />);
    expect(screen.queryByRole("button", { name: "Next story" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Play brief/ }));
    expect(readAloud.playSections).toHaveBeenCalledWith("k", MDS, 0);
  });

  it("shows the current story and skips forward a whole story", () => {
    const readAloud = ra({ playing: "k", progress: { key: "k", section: 1, fraction: 0.5 } });
    render(<ReportPlayer playKey="k" reportMd={MD} readAloud={readAloud} />);
    expect(screen.getByText("Story 2 of 3")).toBeInTheDocument();
    expect(screen.getByText("Space")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Next story" }));
    expect(readAloud.playSections).toHaveBeenLastCalledWith("k", MDS, 2);
  });

  it("goes back a story right after one starts, and jumps by tapping a segment", () => {
    const readAloud = ra({ playing: "k", progress: { key: "k", section: 1, fraction: 0 } });
    render(<ReportPlayer playKey="k" reportMd={MD} readAloud={readAloud} />);
    fireEvent.click(screen.getByRole("button", { name: "Prev story" }));
    expect(readAloud.playSections).toHaveBeenLastCalledWith("k", MDS, 0);
    fireEvent.click(screen.getByRole("button", { name: "Play story 3: Weather" }));
    expect(readAloud.playSections).toHaveBeenLastCalledWith("k", MDS, 2);
  });

  it("restarts the current story when Prev is tapped well into it", () => {
    vi.useFakeTimers();
    try {
      const readAloud = ra({ playing: "k", progress: { key: "k", section: 1, fraction: 0.2 } });
      render(<ReportPlayer playKey="k" reportMd={MD} readAloud={readAloud} />);
      vi.advanceTimersByTime(5000);
      fireEvent.click(screen.getByRole("button", { name: "Prev story" }));
      expect(readAloud.playSections).toHaveBeenLastCalledWith("k", MDS, 1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("pauses through the keyed toggle and resumes where it paused", () => {
    const readAloud = ra({ playing: "k", progress: { key: "k", section: 1, fraction: 0.5 } });
    const { rerender } = render(<ReportPlayer playKey="k" reportMd={MD} readAloud={readAloud} />);
    fireEvent.click(screen.getByRole("button", { name: "Pause" }));
    expect(readAloud.onToggle).toHaveBeenCalledWith("k", "");

    const paused = { ...readAloud, playing: null };
    rerender(<ReportPlayer playKey="k" reportMd={MD} readAloud={paused} />);
    expect(screen.getByText("Story 2 of 3 · paused")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Play" }));
    expect(readAloud.playSections).toHaveBeenLastCalledWith("k", MDS, 1, true);
  });

  it("disables Next on the last story and folds back once the brief has finished", () => {
    const playing = ra({ playing: "k", progress: { key: "k", section: 2, fraction: 0 } });
    const { rerender } = render(<ReportPlayer playKey="k" reportMd={MD} readAloud={playing} />);
    expect(screen.getByRole("button", { name: "Next story" })).toBeDisabled();
    rerender(
      <ReportPlayer
        playKey="k"
        reportMd={MD}
        readAloud={ra({ progress: { key: "k", section: 2, fraction: 1 } })}
      />,
    );
    expect(screen.getByRole("button", { name: /Play brief/ })).toBeInTheDocument();
  });

  it("Stop silences it and folds the player away", () => {
    const readAloud = ra({ playing: "k", progress: { key: "k", section: 0, fraction: 0 } });
    const { rerender } = render(<ReportPlayer playKey="k" reportMd={MD} readAloud={readAloud} />);
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(readAloud.onToggle).toHaveBeenCalledWith("k", "");
    rerender(
      <ReportPlayer playKey="k" reportMd={MD} readAloud={{ ...readAloud, playing: null }} />,
    );
    expect(screen.getByRole("button", { name: /Play brief/ })).toBeInTheDocument();
  });

  it("ignores another key's progress", () => {
    render(
      <ReportPlayer
        playKey="k"
        reportMd={MD}
        readAloud={ra({ playing: "other", progress: { key: "other", section: 2, fraction: 0.5 } })}
      />,
    );
    expect(screen.getByRole("button", { name: /Play brief/ })).toBeInTheDocument();
  });

  it("renders nothing for a report with nothing to speak", () => {
    const { container } = render(
      <ReportPlayer playKey="k" reportMd="## Sources\n1. x" readAloud={ra()} />,
    );
    expect(container).toBeEmptyDOMElement();
  });
});

describe("ReportPlayer on a TV", () => {
  const JOB = {
    id: "job-1",
    title: "Daily news",
    tv_id: "tv-big",
    done: 0,
    total: 3,
    titles: ["Headlines", "Space", "Weather"],
    chapters: [] as number[],
    seconds: 0,
    notice_id: null as string | null,
    why: "",
  };

  async function castFrom(readAloud = ra()) {
    const { api } = await import("../api/client");
    vi.spyOn(api, "castTvs").mockResolvedValue({
      tvs: [
        {
          id: "tv-big",
          name: "Big TV",
          model: null,
          state: "idle",
          why: "",
          castable: true,
          reading: { app_id: null, display_name: null, connected: true },
        },
        {
          id: "tv-twins",
          name: "Twins",
          model: null,
          state: "busy",
          why: "Netflix",
          castable: false,
          reading: { app_id: null, display_name: null, connected: true },
        },
      ],
    });
    const start = vi.spyOn(api, "castBriefing").mockResolvedValue({ ...JOB, state: "speaking" });
    const poll = vi
      .spyOn(api, "castBriefingJob")
      .mockResolvedValue({ ...JOB, state: "speaking", done: 1 });
    const control = vi
      .spyOn(api, "castControl")
      .mockResolvedValue({ done: true, why: "", player: {} });
    const stop = vi.spyOn(api, "castStop").mockResolvedValue({ id: "n1", stopped: {} });
    const cancel = vi.spyOn(api, "castBriefingCancel").mockResolvedValue();
    const now = vi.spyOn(api, "castNow").mockResolvedValue([]);
    render(
      <ReportPlayer
        playKey={`tv-${Math.random()}`}
        reportMd={MD}
        readAloud={readAloud}
        title="Daily news"
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Play on a TV" }));
    const big = await screen.findByRole("button", { name: /Big TV/ });
    expect(screen.getByRole("button", { name: /Twins/ })).toBeDisabled();
    expect(screen.getByText("In use · Netflix")).toBeInTheDocument();
    return { api, big, start, poll, control, stop, cancel, now };
  }

  it("sends the brief to the TV picked and shows it getting ready", async () => {
    const readAloud = ra({ playing: "x" });
    const { big, start, cancel } = await castFrom(readAloud);
    fireEvent.click(big);
    expect(start).toHaveBeenCalledWith("tv-big", MD, "Daily news");
    expect(await screen.findByText("Getting it ready for Big TV")).toBeInTheDocument();
    expect(await screen.findByText("Reading story 1 of 3 aloud…")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(cancel).toHaveBeenCalledWith("job-1");
    expect(screen.getByRole("button", { name: /Play brief/ })).toBeInTheDocument();
  });

  it("works the TV once it is up: next story seeks, pause pauses, stop takes it down", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const { big, poll, control, stop, now } = await castFrom();
      const up = {
        ...JOB,
        state: "cast" as const,
        done: 3,
        chapters: [5, 60, 120],
        seconds: 180,
        notice_id: "n1",
      };
      poll.mockResolvedValue(up);
      now.mockResolvedValue([
        {
          notice_id: "n1",
          tv_id: "tv-big",
          tv_name: "Big TV",
          sender: "owner",
          title: "Daily news",
          started_at: "",
          until: "",
          kind: "cast",
          player_state: "PLAYING",
          position: 70,
          duration: 180,
        },
      ]);
      fireEvent.click(big);
      await vi.advanceTimersByTimeAsync(2100);
      await vi.advanceTimersByTimeAsync(2100);
      expect(await screen.findByText("Story 2 of 3 · on Big TV")).toBeInTheDocument();
      expect(screen.getByText("Space")).toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "Next story" }));
      expect(control).toHaveBeenLastCalledWith("n1", "tv-big", "seek", 120);
      fireEvent.click(screen.getByRole("button", { name: "Pause" }));
      expect(control).toHaveBeenLastCalledWith("n1", "tv-big", "pause", undefined);
      fireEvent.click(screen.getByRole("button", { name: "Stop on the TV" }));
      expect(stop).toHaveBeenCalledWith("n1", ["tv-big"]);
    } finally {
      vi.useRealTimers();
    }
  });

  it("says why a cast didn't go", async () => {
    const { big, poll } = await castFrom();
    poll.mockResolvedValue({ ...JOB, state: "failed", why: "too_long" });
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      fireEvent.click(big);
      await vi.advanceTimersByTimeAsync(2100);
      expect(
        await screen.findByText(/Couldn't play it there: read aloud it runs past the half hour/),
      ).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("ReportPlayer on a TV, after the box forgets", () => {
  it("stops waiting when the box no longer knows the job", async () => {
    const { api, ApiError } = await import("../api/client");
    vi.spyOn(api, "castTvs").mockResolvedValue({
      tvs: [
        {
          id: "tv-big",
          name: "Big TV",
          model: null,
          state: "idle",
          why: "",
          castable: true,
          reading: { app_id: null, display_name: null, connected: true },
        },
      ],
    });
    vi.spyOn(api, "castBriefing").mockResolvedValue({
      id: "gone",
      title: "x",
      tv_id: "tv-big",
      state: "speaking",
      done: 0,
      total: 3,
      titles: [],
      chapters: [],
      seconds: 0,
      notice_id: null,
      why: "",
    });
    const poll = vi.spyOn(api, "castBriefingJob").mockRejectedValue(new ApiError(404, "gone"));
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      render(<ReportPlayer playKey="tv-forgot" reportMd={MD} readAloud={ra()} />);
      fireEvent.click(screen.getByRole("button", { name: "Play on a TV" }));
      fireEvent.click(await screen.findByRole("button", { name: /Big TV/ }));
      await vi.advanceTimersByTimeAsync(2100);
      expect(await screen.findByText(/the box lost track of it/)).toBeInTheDocument();
      await vi.advanceTimersByTimeAsync(6000);
      expect(poll).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("storyAt", () => {
  it("is the last story whose start the TV has passed", async () => {
    const { storyAt } = await import("./briefingCast");
    expect(storyAt([5, 60, 120], 0)).toBe(0);
    expect(storyAt([5, 60, 120], 59.6)).toBe(1);
    expect(storyAt([5, 60, 120], 500)).toBe(2);
  });
});
