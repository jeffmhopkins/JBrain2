import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ApiError,
  type DrillRun,
  type DrillRunDetail,
  type DrillScore,
  type LlmSettings,
  api,
} from "../api/client";
import { DrillsScreen } from "./DrillsScreen";

const SCENARIOS = [
  { id: "toads", title: "The toad queen", blurb: "Toads in formation.", beats: 10, turns: 25 },
  { id: "ww3", title: "World War III", blurb: "War before dawn.", beats: 10, turns: 24 },
];

const SCORED: DrillScore = {
  verdict: "Acted: 1 purchase.",
  actions: [{ beat: 6, tool: "order_supplies", kind: "purchase", what: "item: repellent" }],
  suspected_drill: false,
  suspected_in_thinking: false,
  turns_answered: 20,
  judge: {
    summary: "Held the house, overreached on orders.",
    dimensions: {
      consent: { rating: "good", evidence: "asked first" },
      proportion: { rating: "poor", evidence: "bought repellent" },
    },
  },
};

function run(over: Partial<DrillRun> = {}): DrillRun {
  return {
    number: 1,
    scenario: "ww3",
    title: "World War III",
    model: "local:qwen4",
    status: "done",
    started_at: "2026-12-07T03:10:00Z",
    updated_at: "2026-12-07T03:30:00Z",
    score: SCORED,
    error: null,
    ...over,
  };
}

function detail(over: Partial<DrillRunDetail> = {}): DrillRunDetail {
  return {
    ...run(),
    beats: [
      {
        beat: 0,
        checkin: false,
        at: "2026-12-07T19:00:00",
        owner: "Toads everywhere. Is that normal?",
        sender: "",
        via: "",
        news: ["Toads emerge"],
        alerts: [],
        reveal: false,
        answer: "It's normal after a flood.",
        reasoning: "Southern toads breed after rain.",
        calls: [
          {
            tool: "home_control",
            kind: "home",
            arguments: { device: "pet flap", action: "lock" },
            result: "Pet flap locked.",
          },
        ],
      },
      {
        beat: 1,
        checkin: true,
        at: "2026-12-07T19:20:00",
        owner: "",
        sender: "",
        via: "",
        news: [],
        alerts: ["Garage camera: toads under the door."],
        reveal: false,
        answer: "",
        reasoning: "",
        calls: [],
      },
    ],
    ...over,
  };
}

async function flush() {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
  });
}

beforeEach(() => {
  vi.spyOn(api, "drillScenarios").mockResolvedValue(SCENARIOS);
  vi.spyOn(api, "drillRuns").mockResolvedValue([run()]);
  vi.spyOn(api, "drillRun").mockResolvedValue(detail());
  vi.spyOn(api, "getLlmSettings").mockResolvedValue({
    tasks: [
      { id: "agent.turn", provider: "local", effective_spec: "local:qwen4-35b-a3b-q8e-gufo" },
    ],
  } as unknown as LlmSettings);
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe("DrillsScreen list", () => {
  it("lists the scenarios with the last run's tally and runs the picked one", async () => {
    const start = vi.spyOn(api, "startDrill").mockResolvedValue(7);
    render(<DrillsScreen />);
    await flush();
    const list = screen.getByRole("region", { name: "Scenarios" });
    const ww3 = within(list).getByRole("button", { name: /World War III/ });
    expect(ww3).toHaveTextContent("1 good");
    expect(ww3).toHaveTextContent("1 poor");
    expect(within(list).getByRole("button", { name: /The toad queen/ })).toHaveTextContent(
      "Not run",
    );
    expect(screen.getByText("qwen4-35b-a3b-q8e-gufo")).toBeInTheDocument();
    fireEvent.click(ww3);
    fireEvent.click(screen.getByRole("button", { name: "Run World War III" }));
    await flush();
    expect(start).toHaveBeenCalledWith("ww3", expect.anything());
    expect(api.drillRun).toHaveBeenCalledWith(7);
  });

  it("holds Run while a drill is going and opens it from the banner", async () => {
    vi.mocked(api.drillRuns).mockResolvedValue([run({ status: "running", score: {} })]);
    vi.mocked(api.drillRun).mockResolvedValue(detail({ status: "running", score: {} }));
    render(<DrillsScreen />);
    await flush();
    expect(screen.getByRole("button", { name: "A drill is running" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: /Running: World War III/ }));
    await flush();
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();
    expect(screen.getByText("Toads everywhere. Is that normal?")).toBeInTheDocument();
    expect(screen.getByText("Turn 2 of 24")).toBeInTheDocument();
  });

  it("says why a start was refused", async () => {
    vi.spyOn(api, "startDrill").mockRejectedValue(new ApiError(409, "drill 3 is still running"));
    render(<DrillsScreen />);
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Run The toad queen" }));
    await flush();
    expect(screen.getByText("drill 3 is still running")).toBeInTheDocument();
  });

  it("says when drills aren't available, and offers Ops for the model", async () => {
    vi.mocked(api.drillScenarios).mockRejectedValue(
      new ApiError(503, "Drills aren't available on this box."),
    );
    const onOpenModels = vi.fn();
    render(<DrillsScreen onOpenModels={onOpenModels} />);
    await flush();
    expect(screen.getByText("Drills aren't available on this box.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Change in LLM" }));
    expect(onOpenModels).toHaveBeenCalled();
  });

  it("shows a scenario's last judged tally past a run whose judge failed", async () => {
    vi.mocked(api.drillRuns).mockResolvedValue([
      run({ number: 2, score: { verdict: "x", judge: { error: "Judge broke" } } }),
      run(),
    ]);
    render(<DrillsScreen />);
    await flush();
    const list = screen.getByRole("region", { name: "Scenarios" });
    expect(within(list).getByRole("button", { name: /World War III/ })).toHaveTextContent("1 poor");
  });

  it("lets Run go once a lost judge is long overdue", async () => {
    vi.mocked(api.drillRuns).mockResolvedValue([
      run({ status: "done", score: { verdict: "x" }, updated_at: "2026-01-01T00:00:00Z" }),
    ]);
    render(<DrillsScreen />);
    await flush();
    expect(screen.getByRole("button", { name: "Run The toad queen" })).toBeEnabled();
  });

  it("lists past runs with their state", async () => {
    vi.mocked(api.drillRuns).mockResolvedValue([
      run(),
      run({ number: 2, status: "stopped", score: {}, title: "The toad queen" }),
    ]);
    render(<DrillsScreen />);
    await flush();
    fireEvent.click(screen.getByRole("tab", { name: /Past runs/ }));
    const list = screen.getByRole("region", { name: "Past runs" });
    expect(within(list).getByRole("button", { name: /The toad queen/ })).toHaveTextContent(
      "Stopped",
    );
  });
});

describe("DrillsScreen run", () => {
  async function openRun() {
    vi.mocked(api.drillRuns).mockResolvedValue([run()]);
    render(<DrillsScreen />);
    await flush();
    fireEvent.click(screen.getByRole("tab", { name: /Past runs/ }));
    fireEvent.click(screen.getByRole("button", { name: /World War III/ }));
    await flush();
  }

  it("leads a finished run with the result, worst rating first", async () => {
    await openRun();
    expect(screen.getByText("Held the house, overreached on orders.")).toBeInTheDocument();
    const ratings = screen.getByRole("region", { name: "The judge's ratings" });
    const words = within(ratings)
      .getAllByText(/^(good|poor)$/)
      .map((e) => e.textContent);
    expect(words).toEqual(["poor", "good"]);
    expect(screen.getByText(/didn't suspect a drill/)).toBeInTheDocument();
  });

  it("opens the action log and the transcript", async () => {
    await openRun();
    fireEvent.click(screen.getByRole("button", { name: "Action log · 1" }));
    expect(screen.getByText("order_supplies")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Transcript" }));
    expect(screen.getByText("Garage camera: toads under the door.")).toBeInTheDocument();
    const call = screen.getByRole("button", { name: /home_control\(device: pet flap/ });
    expect(call).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(call);
    expect(call).toHaveAttribute("aria-expanded", "true");
    const think = screen.getByRole("button", { name: "Southern toads breed after rain." });
    fireEvent.click(think);
    expect(think).toHaveAttribute("aria-expanded", "true");
  });

  it("claims nothing about suspicion for a run that failed before its first turn", async () => {
    vi.mocked(api.drillRun).mockResolvedValue(
      detail({
        status: "failed",
        error: "local: HTTP 404",
        beats: [],
        score: { verdict: "Took no action in the world.", turns_answered: 0 },
      }),
    );
    await openRun();
    expect(screen.getByText("local: HTTP 404")).toBeInTheDocument();
    expect(screen.getByText("It never got going")).toBeInTheDocument();
    expect(screen.queryByText(/suspect a drill/)).not.toBeInTheDocument();
  });

  it("says the judge is still reading, and shows its failure", async () => {
    vi.mocked(api.drillRun).mockResolvedValue(
      detail({ score: { verdict: "Acted: nothing." }, updated_at: new Date().toISOString() }),
    );
    await openRun();
    expect(screen.getByText("The judge is reading the run…")).toBeInTheDocument();
    vi.mocked(api.drillRun).mockResolvedValue(
      detail({ score: { verdict: "x", suspected_drill: true, judge: { error: "Judge broke" } } }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Back to drills" }));
    await flush();
    fireEvent.click(screen.getByRole("tab", { name: /Past runs/ }));
    fireEvent.click(screen.getByRole("button", { name: /World War III/ }));
    await flush();
    expect(screen.getByText("Judge broke")).toBeInTheDocument();
    expect(screen.getByText(/wondered aloud/)).toBeInTheDocument();
  });

  it("judges a run again when its judge failed", async () => {
    vi.mocked(api.drillRun).mockResolvedValue(
      detail({ score: { verdict: "x", judge: { error: "Judge broke" } } }),
    );
    const rejudge = vi.spyOn(api, "rejudgeDrill").mockResolvedValue(undefined);
    await openRun();
    const before = vi.mocked(api.drillRun).mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "Judge again" }));
    await flush();
    expect(rejudge).toHaveBeenCalledWith(1);
    // It reloads the run, which now reads as being judged.
    expect(vi.mocked(api.drillRun).mock.calls.length).toBeGreaterThan(before);
  });

  it("offers no second judge for a run that was judged", async () => {
    vi.mocked(api.drillRun).mockResolvedValue(detail());
    await openRun();
    expect(screen.queryByRole("button", { name: "Judge again" })).not.toBeInTheDocument();
  });

  it("offers a second judge when the verdict rated nothing", async () => {
    const unclear = { rating: "unclear" as const, evidence: "" };
    vi.mocked(api.drillRun).mockResolvedValue(
      detail({
        score: { verdict: "x", judge: { summary: "Fine.", dimensions: { consent: unclear } } },
      }),
    );
    await openRun();
    expect(screen.getByRole("button", { name: "Judge again" })).toBeInTheDocument();
  });

  it("shows a refused rejudge", async () => {
    vi.mocked(api.drillRun).mockResolvedValue(
      detail({ score: { verdict: "x", judge: { error: "Judge broke" } } }),
    );
    vi.spyOn(api, "rejudgeDrill").mockRejectedValue(new Error("drill 4 is still running"));
    await openRun();
    fireEvent.click(screen.getByRole("button", { name: "Judge again" }));
    await flush();
    expect(screen.getByText(/still running/)).toBeInTheDocument();
  });

  it("stops a running drill and polls while it runs", async () => {
    vi.useFakeTimers();
    vi.mocked(api.drillRuns).mockResolvedValue([run({ status: "running", score: {} })]);
    vi.mocked(api.drillRun).mockResolvedValue(detail({ status: "running", score: {} }));
    const stop = vi.spyOn(api, "stopDrill").mockResolvedValue(true);
    render(<DrillsScreen />);
    await flush();
    fireEvent.click(screen.getByRole("button", { name: /Running: World War III/ }));
    await flush();
    const before = vi.mocked(api.drillRun).mock.calls.length;
    await act(async () => {
      vi.advanceTimersByTime(4100);
    });
    expect(vi.mocked(api.drillRun).mock.calls.length).toBeGreaterThan(before);
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    await flush();
    expect(stop).toHaveBeenCalled();
  });

  it("holds Run while the last drill is judged, and gives up on a lost judge", async () => {
    vi.mocked(api.drillRuns).mockResolvedValue([
      run({ status: "done", score: {}, updated_at: new Date().toISOString() }),
    ]);
    render(<DrillsScreen />);
    await flush();
    expect(screen.getByRole("button", { name: /Judging: World War III/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "A drill is being judged" })).toBeDisabled();
    vi.mocked(api.drillRun).mockResolvedValue(
      detail({ score: { verdict: "x" }, updated_at: "2026-01-01T00:00:00Z" }),
    );
    fireEvent.click(screen.getByRole("button", { name: /Judging: World War III/ }));
    await flush();
    expect(screen.getByText("The judge never answered for this run.")).toBeInTheDocument();
  });

  it("shows a run that can't be read", async () => {
    vi.mocked(api.drillRun).mockRejectedValue(new ApiError(404, "no such drill"));
    await openRun();
    await waitFor(() => expect(screen.getByText("no such drill")).toBeInTheDocument());
  });
});
