import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, type Puppet, type PuppetJob, api } from "../api/client";
import { mountPuppet } from "../puppets/puppet";
import { PuppetsScreen, timeLeft } from "./PuppetsScreen";

// The recorder is Settings' own Add a voice sheet, tested there; here it saves one at a tap.
vi.mock("../components/VoiceClones", () => ({
  AddVoiceSheet: ({ onSaved }: { onSaved: (c: unknown) => void }) => (
    <button
      type="button"
      onClick={() =>
        onSaved({
          id: "c1",
          name: "Dana",
          transcript: "",
          seconds: 20,
          created_at: "",
          voice: "qwen3-clone-6f1c0e7a-1b2c-4d3e-8f90-a1b2c3d4e5f6",
          voice_npu: "qwen3-npu-clone-6f1c0e7a-1b2c-4d3e-8f90-a1b2c3d4e5f6",
        })
      }
    >
      Save the recording
    </button>
  ),
}));

const POLL = 1500;

function editTab() {
  fireEvent.click(screen.getByRole("tab", { name: "Edit puppet" }));
}

function rig(key: string): string {
  return [
    `<svg xmlns="http://www.w3.org/2000/svg" id="${key}" viewBox="-260 -250 520 610">`,
    `<g id="${key}-head"><circle r="170"/><circle id="${key}-eye-l" r="20"/>`,
    `<circle id="${key}-eye-r" r="20"/><g><rect id="${key}-mouth" x="-50" y="-30"`,
    ` width="100" height="60"/></g></g></svg>`,
  ].join("");
}

function puppet(id: string, name: string, over: Partial<Puppet> = {}): Puppet {
  const key = over.key ?? id;
  return {
    id,
    key,
    name,
    prompt: "",
    svg: rig(key),
    thumb: rig(`${key}t`),
    mouth: { style: "lips", line: "#3e2718", fill: "#4a1616", tongue: "#c9605a" },
    motion: { bob: 0.5, blink: 0.5, brow: 0.5 },
    voice: "kokoro-am_michael",
    speed: 1,
    seed: 7,
    kept: true,
    locked: false,
    ...over,
  };
}

const TOM = puppet("tom", "Tinker Tom", { locked: true });
const SCOUT = puppet("scout", "Scout", { locked: true });
const WALT = puppet("0b6a54f2-5d1e-4c8e-9f0a-3e2d1c4b5a69", "Grandpa Walt", {
  key: "p0b6a54f25d1e4c",
});

function job(over: Partial<PuppetJob> = {}): PuppetJob {
  return {
    job_id: "j1",
    words: "a sea captain",
    status: "drawing",
    puppet: null,
    error: "",
    ...over,
  };
}

beforeEach(() => {
  vi.spyOn(api, "puppets").mockResolvedValue({ puppets: [TOM, SCOUT, WALT], voices: [] });
  vi.spyOn(api, "puppetJobs").mockResolvedValue([]);
  // The live feed answers its snapshot from the job the test's poll would see.
  vi.spyOn(api, "puppetJobLive").mockImplementation(async function* () {
    yield { type: "end", status: "done" } as const;
  });
  vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => undefined);
});

afterEach(() => {
  // Unmount first: the screen pauses its audio as it goes, under the stubbed pause.
  cleanup();
  localStorage.clear();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("PuppetsScreen", () => {
  it("opens on Tom, locked, with every saved puppet in the strip on top", async () => {
    render(<PuppetsScreen />);
    expect(await screen.findByText("On stage: Tinker Tom")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "New puppet" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    editTab();
    expect(screen.getByText("Tinker Tom", { selector: ".pup-name" })).toBeInTheDocument();
    expect(screen.getByText("Locked")).toBeInTheDocument();
    for (const name of ["Tinker Tom", "Scout", "Grandpa Walt"]) {
      expect(screen.getByText(name, { selector: ".pup-th span" })).toBeInTheDocument();
    }
    // The preview and its thumbnail are both on screen, each under its own key.
    expect(document.querySelectorAll("#tom-mouth")).toHaveLength(1);
    expect(document.querySelectorAll("#tomt-mouth")).toHaveLength(1);
  });

  it("draws a new puppet from the words, then keeps it", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const fresh = puppet("5e1f0c2a-0000-4000-8000-000000000001", "Captain Bill", {
      key: "p5e1f0c2a000040",
      kept: false,
    });
    const generate = vi.spyOn(api, "puppetGenerate").mockResolvedValue(job());
    const poll = vi
      .spyOn(api, "puppetJob")
      .mockResolvedValueOnce(job())
      .mockResolvedValueOnce(job({ status: "done", puppet: fresh }));
    const update = vi.spyOn(api, "puppetUpdate").mockResolvedValue({ ...fresh, kept: true });
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");

    fireEvent.change(screen.getByLabelText("Describe a new puppet"), {
      target: { value: "  a sea captain " },
    });
    fireEvent.click(screen.getByRole("button", { name: /Generate/ }));
    expect(await screen.findByText("Making a new puppet…")).toBeInTheDocument();
    expect(generate).toHaveBeenCalledWith("a sea captain", undefined, "drawing", {});
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3200);
    });

    expect(poll).toHaveBeenCalledTimes(2);
    expect(await screen.findByText("Captain Bill", { selector: ".pup-name" })).toBeInTheDocument();
    expect(screen.getByText("New")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Keep/ }));
    await waitFor(() => expect(update).toHaveBeenCalledWith(fresh.id, { kept: true }));
    editTab();
    expect(await screen.findByText("Captain Bill", { selector: ".pup-th span" })).toBeVisible();
    expect(screen.queryByText("New")).toBeNull();
  });

  it("redraws the shown puppet with a change, keeping the first version", async () => {
    const first = puppet("5e1f0c2a-0000-4000-8000-000000000001", "Baylor", {
      key: "pone",
      kept: false,
    });
    const second = puppet("5e1f0c2a-0000-4000-8000-000000000002", "Baylor", {
      key: "ptwo",
      kept: false,
      prompt: "the collar looks funny",
    });
    const third = puppet("5e1f0c2a-0000-4000-8000-000000000003", "Baylor", {
      key: "pthree",
      kept: false,
      prompt: "the collar looks funny",
    });
    const generate = vi
      .spyOn(api, "puppetGenerate")
      .mockResolvedValueOnce(job({ status: "done", puppet: first }))
      .mockResolvedValueOnce(job({ status: "done", puppet: second }))
      .mockResolvedValueOnce(job({ status: "done", puppet: third }));
    const del = vi.spyOn(api, "puppetDelete").mockResolvedValue(undefined);
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    fireEvent.change(screen.getByLabelText("Describe a new puppet"), {
      target: { value: "a black lab" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Generate/ }));
    await screen.findByText("Baylor", { selector: ".pup-name" });

    editTab();
    const box = screen.getByLabelText("What should change about Baylor");
    fireEvent.change(box, { target: { value: " the collar looks funny " } });
    fireEvent.click(screen.getByRole("button", { name: /^Change$/ }));
    await waitFor(() => expect(document.querySelector("#ptwo-mouth")).not.toBeNull());
    expect(generate).toHaveBeenLastCalledWith("the collar looks funny", first.id, "drawing", {});
    // The first version stays a draft to go back to; the box clears for the next change.
    expect(del).not.toHaveBeenCalled();
    expect(screen.getByLabelText("What should change about Baylor")).toHaveValue("");

    // Try again on the second version redoes the change on the first, not a fresh drawing.
    fireEvent.click(screen.getByRole("button", { name: /Try again/ }));
    await waitFor(() => expect(document.querySelector("#pthree-mouth")).not.toBeNull());
    expect(generate).toHaveBeenLastCalledWith("the collar looks funny", first.id, "drawing", {});
    expect(del).toHaveBeenCalledWith(second.id);
  });

  it("a refused or failed change keeps the words to try again", async () => {
    vi.spyOn(api, "puppetGenerate")
      .mockRejectedValueOnce(new ApiError(409, "a puppet is already being drawn"))
      .mockResolvedValueOnce(job({ status: "failed", error: "The answer was not JSON." }));
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    editTab();
    const box = () => screen.getByLabelText("What should change about Tinker Tom");
    fireEvent.change(box(), { target: { value: "a red bow tie" } });
    fireEvent.click(screen.getByRole("button", { name: /^Change$/ }));
    expect(await screen.findByText("A puppet is already being drawn.")).toBeInTheDocument();
    expect(box()).toHaveValue("a red bow tie");
    fireEvent.click(screen.getByRole("button", { name: /^Change$/ }));
    expect(await screen.findByText(/The drawing failed/)).toBeInTheDocument();
    expect(box()).toHaveValue("a red bow tie");
  });

  it("Try again still redoes the change after the version is picked from the drafts", async () => {
    const v2 = puppet("5e1f0c2a-0000-4000-8000-000000000002", "Tom two", {
      key: "ptwo",
      kept: false,
      prompt: "a red bow tie",
    });
    const generate = vi
      .spyOn(api, "puppetGenerate")
      .mockResolvedValueOnce(job({ status: "done", puppet: v2 }))
      .mockResolvedValueOnce(job());
    vi.spyOn(api, "puppetJob").mockResolvedValue(job());
    const first = render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    editTab();
    fireEvent.change(screen.getByLabelText("What should change about Tinker Tom"), {
      target: { value: "a red bow tie" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^Change$/ }));
    await screen.findByText("Tom two", { selector: ".pup-name" });
    first.unmount();

    // The screen reopens with the version in the drafts strip; the base comes back with it.
    vi.spyOn(api, "puppets").mockResolvedValue({ puppets: [TOM, SCOUT, v2], voices: [] });
    render(<PuppetsScreen />);
    fireEvent.click(await screen.findByText("Tom two", { selector: ".pup-th span" }));
    fireEvent.click(screen.getByRole("button", { name: /Try again/ }));
    await waitFor(() =>
      expect(generate).toHaveBeenLastCalledWith("a red bow tie", "tom", "drawing", {}),
    );
  });

  it("a change that finished while the screen was closed keeps its base", async () => {
    const v2 = puppet("5e1f0c2a-0000-4000-8000-000000000002", "Tom two", {
      key: "ptwo",
      kept: false,
      prompt: "a red bow tie",
    });
    vi.spyOn(api, "puppets").mockResolvedValue({ puppets: [TOM, SCOUT, v2], voices: [] });
    vi.spyOn(api, "puppetJobs").mockResolvedValue([
      job({ words: "a red bow tie", status: "done", puppet: v2, start_from: "tom" }),
    ]);
    const generate = vi.spyOn(api, "puppetGenerate").mockResolvedValue(job());
    vi.spyOn(api, "puppetJob").mockResolvedValue(job());
    render(<PuppetsScreen />);
    await screen.findByText(/^Recent tries/);
    fireEvent.click(screen.getByText("Tom two", { selector: ".pup-th span" }));
    fireEvent.click(screen.getByRole("button", { name: /Try again/ }));
    await waitFor(() =>
      expect(generate).toHaveBeenCalledWith("a red bow tie", "tom", "drawing", {}),
    );
  });

  it("a change drawing picked back up on opening keeps its base", async () => {
    const v2 = puppet("5e1f0c2a-0000-4000-8000-000000000002", "Tom two", {
      key: "ptwo",
      kept: false,
      prompt: "a red bow tie",
    });
    vi.spyOn(api, "puppetJobs").mockResolvedValue([
      job({ words: "a red bow tie", status: "done", puppet: v2, start_from: "tom" }),
      job({ job_id: "j2", words: "a red bow tie", start_from: "tom" }),
    ]);
    vi.spyOn(api, "puppetJob").mockResolvedValue(
      job({ job_id: "j2", status: "done", puppet: v2, start_from: "tom" }),
    );
    const generate = vi.spyOn(api, "puppetGenerate").mockResolvedValue(job());
    render(<PuppetsScreen />);
    // One poll away: the box answers the running job done.
    await screen.findByText("Tom two", { selector: ".pup-name" }, { timeout: POLL * 3 });
    fireEvent.click(screen.getByRole("button", { name: /Try again/ }));
    await waitFor(() =>
      expect(generate).toHaveBeenCalledWith("a red bow tie", "tom", "drawing", {}),
    );
  });

  it("a change to a saved puppet starts from it", async () => {
    const generate = vi.spyOn(api, "puppetGenerate").mockResolvedValue(job());
    vi.spyOn(api, "puppetJob").mockResolvedValue(job());
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    editTab();
    fireEvent.change(screen.getByLabelText("What should change about Tinker Tom"), {
      target: { value: "a red bow tie" },
    });
    fireEvent.submit(screen.getByLabelText("What should change about Tinker Tom"));
    await waitFor(() =>
      expect(generate).toHaveBeenCalledWith("a red bow tie", "tom", "drawing", {}),
    );
    // Busy while it draws: no second change can start.
    expect(screen.getByRole("button", { name: /^Change$/ })).toBeDisabled();
  });

  it("streams the thinking piece by piece while it draws, not a poll's tail", async () => {
    let release: () => void = () => undefined;
    const held = new Promise<void>((r) => {
      release = r;
    });
    vi.spyOn(api, "puppetJobLive").mockImplementation(async function* () {
      yield { type: "snapshot", thinking: "A fox ", written: 0 } as const;
      yield { type: "thinking", text: "needs a " } as const;
      yield { type: "thinking", text: "bushy tail." } as const;
      yield { type: "written", written: 42 } as const;
      await held;
      yield { type: "end", status: "done" } as const;
    });
    vi.spyOn(api, "puppetGenerate").mockResolvedValue(job());
    // The poll's tail lags the feed; it must not overwrite what streamed.
    vi.spyOn(api, "puppetJob").mockResolvedValue(job({ thinking: "A fox" }));
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    fireEvent.change(screen.getByLabelText("Describe a new puppet"), {
      target: { value: "a fox" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Generate/ }));
    expect(await screen.findByText("A fox needs a bushy tail.")).toBeInTheDocument();
    expect(await screen.findByText("Drawing: 42 characters written")).toBeInTheDocument();
    await new Promise((r) => setTimeout(r, POLL + 300));
    expect(screen.getByText("A fox needs a bushy tail.")).toBeInTheDocument();
    release();
  });

  it("shows each picture on the stage as the box paints it", async () => {
    let release: () => void = () => undefined;
    const held = new Promise<void>((r) => {
      release = r;
    });
    vi.spyOn(api, "puppetJobLive").mockImplementation(async function* () {
      yield {
        type: "snapshot",
        thinking: "",
        written: 0,
        picture: "data:image/jpeg;base64,AA==",
      } as const;
      yield { type: "picture", picture: "data:image/jpeg;base64,BB==" } as const;
      await held;
      yield { type: "end", status: "done" } as const;
    });
    vi.spyOn(api, "puppetGenerate").mockResolvedValue(job());
    vi.spyOn(api, "puppetJob").mockResolvedValue(job());
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    fireEvent.change(screen.getByLabelText("Describe a new puppet"), {
      target: { value: "a fox" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Generate/ }));
    const img = await screen.findByAltText("The puppet as it is painted");
    await waitFor(() => expect(img).toHaveAttribute("src", "data:image/jpeg;base64,BB=="));
    // The note shrinks to a chip so the painting is never hidden under it.
    expect(screen.getByText("Painting the new puppet…")).toBeInTheDocument();
    expect(screen.queryByText("Making a new puppet…")).toBeNull();
    release();
  });

  it("shows how far the whole puppet and the picture being painted are", async () => {
    let release: () => void = () => undefined;
    const held = new Promise<void>((r) => {
      release = r;
    });
    vi.spyOn(api, "puppetJobLive").mockImplementation(async function* () {
      yield {
        type: "snapshot",
        thinking: "",
        written: 0,
        progress: { done: 0, total: 10, step: 0, steps: 0 },
      } as const;
      await new Promise((r) => setTimeout(r, 20));
      yield { type: "progress", done: 1, total: 10, step: 2, steps: 4 } as const;
      await held;
      yield { type: "end", status: "done" } as const;
    });
    vi.spyOn(api, "puppetGenerate").mockResolvedValue(job());
    vi.spyOn(api, "puppetJob").mockResolvedValue(job());
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    fireEvent.change(screen.getByLabelText("Describe a new puppet"), {
      target: { value: "a fox" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Generate/ }));
    await screen.findByText("Picture 2 of 10");
    expect(screen.getByRole("progressbar", { name: "The whole puppet" })).toHaveAttribute(
      "aria-valuenow",
      "15",
    );
    expect(screen.getByText("This picture: step 2 of 4")).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "This picture" })).toHaveAttribute(
      "aria-valuenow",
      "50",
    );
    expect(screen.getByText("under a minute left")).toBeInTheDocument();
    release();
  });

  it("gives the time left at the pace of the pictures it watched finish", () => {
    const seen = { done: 2, part: 0, at: 0 };
    expect(timeLeft({ done: 2, total: 10, step: 0, steps: 0 }, seen, 60_000)).toBe("");
    // Two and a half pictures in two minutes, 48 s each; six and a half to go.
    expect(timeLeft({ done: 4, total: 11, step: 2, steps: 4 }, seen, 120_000)).toBe(
      "about 5 minutes left",
    );
    expect(timeLeft({ done: 10, total: 10, step: 0, steps: 0 }, seen, 120_000)).toBe("");
    // Joined nine-tenths into a picture: its last tenth took 4 s, so each takes 40 s, not 4.
    const late = { done: 2, part: 0.9, at: 0 };
    expect(timeLeft({ done: 3, total: 10, step: 0, steps: 0 }, late, 4_000)).toBe(
      "about 5 minutes left",
    );
  });

  it("Stop ends the drawing on the box and puts the stage back", async () => {
    vi.spyOn(api, "puppetJobLive").mockImplementation(async function* () {
      await new Promise(() => undefined);
    });
    vi.spyOn(api, "puppetGenerate").mockResolvedValue(job());
    let stopped = false;
    vi.spyOn(api, "puppetJob").mockImplementation(async () =>
      job(stopped ? { status: "stopped" } : {}),
    );
    const stop = vi.spyOn(api, "puppetStop").mockImplementation(async () => {
      stopped = true;
      return job({ status: "stopped" });
    });
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    fireEvent.change(screen.getByLabelText("Describe a new puppet"), {
      target: { value: "a fox" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Generate/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Stop" }));
    await waitFor(() => expect(stop).toHaveBeenCalledWith(job().job_id));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Stop" })).toBeNull(), {
      timeout: 3000,
    });
    expect(await screen.findByText("On stage: Tinker Tom")).toBeInTheDocument();
    expect(screen.queryByText(/The drawing failed/)).toBeNull();
    // The try is kept in the history as stopped, never as one that drew.
    expect(screen.getByText("Stopped")).toBeInTheDocument();
  });

  it("a live feed that drops reconnects and picks up from its snapshot", async () => {
    let calls = 0;
    vi.spyOn(api, "puppetJobLive").mockImplementation(async function* () {
      calls += 1;
      if (calls === 1) throw new Error("the phone lost the line");
      yield { type: "snapshot", thinking: "Back where it was.", written: 0 } as const;
      await new Promise(() => undefined);
    });
    vi.spyOn(api, "puppetGenerate").mockResolvedValue(job());
    vi.spyOn(api, "puppetJob").mockResolvedValue(job());
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    fireEvent.change(screen.getByLabelText("Describe a new puppet"), {
      target: { value: "a fox" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Generate/ }));
    expect(
      await screen.findByText("Back where it was.", undefined, { timeout: 3000 }),
    ).toBeInTheDocument();
    expect(calls).toBe(2);
  });

  it("Clay paints the puppet with the image model, and Try again paints again", async () => {
    const painted = puppet("5e1f0c2a-0000-4000-8000-000000000009", "Grumpy wizard", {
      key: "ppaint",
      kept: false,
      prompt: "a grumpy wizard",
    });
    painted.svg = painted.svg.replace("<g id", '<image href="data:image/jpeg;base64,AA=="/><g id');
    const generate = vi
      .spyOn(api, "puppetGenerate")
      .mockResolvedValueOnce(job({ status: "done", puppet: painted }))
      .mockResolvedValueOnce(job());
    vi.spyOn(api, "puppetJob").mockResolvedValue(job());
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    fireEvent.click(screen.getByRole("radio", { name: "Clay" }));
    expect(screen.getByRole("radio", { name: "Clay" })).toHaveAttribute("aria-checked", "true");
    const box = screen.getByLabelText("Describe a new puppet");
    expect(box).toHaveAttribute("placeholder", expect.stringContaining("my uncle"));
    fireEvent.change(box, { target: { value: "a grumpy wizard" } });
    fireEvent.click(screen.getByRole("button", { name: /Generate/ }));
    await screen.findByText("Grumpy wizard", { selector: ".pup-name" });
    expect(generate).toHaveBeenCalledWith("a grumpy wizard", undefined, "picture", {});
    // Even with the switch back on Drawing, Try again paints the painted one again.
    fireEvent.click(screen.getByRole("radio", { name: "Drawing" }));
    fireEvent.click(screen.getByRole("button", { name: /Try again/ }));
    await waitFor(() =>
      expect(generate).toHaveBeenLastCalledWith("a grumpy wizard", undefined, "picture", {}),
    );
  });

  it("Try again throws away the drawing it was showing", async () => {
    const first = puppet("5e1f0c2a-0000-4000-8000-000000000001", "One", {
      key: "pone",
      kept: false,
    });
    const second = puppet("5e1f0c2a-0000-4000-8000-000000000002", "Two", {
      key: "ptwo",
      kept: false,
    });
    vi.spyOn(api, "puppetGenerate")
      .mockResolvedValueOnce(job({ status: "done", puppet: first }))
      .mockResolvedValueOnce(job({ status: "done", puppet: second }));
    const del = vi.spyOn(api, "puppetDelete").mockResolvedValue(undefined);
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    fireEvent.change(screen.getByLabelText("Describe a new puppet"), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: /Generate/ }));
    await screen.findByText("One", { selector: ".pup-name" });
    expect(del).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /Try again/ }));
    await screen.findByText("Two", { selector: ".pup-name" });
    expect(del).toHaveBeenCalledWith(first.id);
  });

  it("says why when a drawing fails", async () => {
    vi.spyOn(api, "puppetGenerate").mockResolvedValue(
      job({ status: "failed", error: "The model drew no mouth." }),
    );
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    fireEvent.change(screen.getByLabelText("Describe a new puppet"), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: /Generate/ }));
    expect(await screen.findByText("The model drew no mouth.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Keep/ })).toBeNull();
  });

  it("says a typed line in the shown puppet's voice and plays it", async () => {
    const say = vi.spyOn(api, "puppetSay").mockResolvedValue({
      audio: "UklGRg==",
      media_type: "audio/wav",
      duration_s: 1.2,
      cues: [{ start: 0, end: 0.4, value: "D" }],
    });
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    editTab();
    fireEvent.change(screen.getByLabelText("Say something"), {
      target: { value: "Hello there" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Say" }));
    await waitFor(() => expect(say).toHaveBeenCalledWith("tom", "Hello there"));
    await waitFor(() => expect(HTMLMediaElement.prototype.play).toHaveBeenCalled());
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();
    // The one button stops the line it started; there is no second play button.
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(screen.getByRole("button", { name: "Say" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Play" })).toBeNull();
  });

  it("Say with nothing typed has the puppet introduce itself", async () => {
    const say = vi.spyOn(api, "puppetSay").mockResolvedValue({
      audio: "UklGRg==",
      media_type: "audio/wav",
      duration_s: 1,
      cues: [],
    });
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    editTab();
    fireEvent.click(screen.getByRole("button", { name: "Say" }));
    await waitFor(() => expect(say).toHaveBeenCalledWith("tom", "Hi, I'm Tinker Tom."));
  });

  it("the Edit tab renames or deletes the owner's own puppet, never Tom", async () => {
    const update = vi
      .spyOn(api, "puppetUpdate")
      .mockResolvedValue({ ...WALT, name: "Grandpa Joe" });
    const del = vi.spyOn(api, "puppetDelete").mockResolvedValue(undefined);
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    editTab();
    expect(screen.queryByLabelText("Name")).toBeNull();
    expect(screen.getByText(/Tinker Tom is locked/)).toBeInTheDocument();

    fireEvent.click(screen.getByText("Grandpa Walt", { selector: ".pup-th span" }));
    expect(screen.getByLabelText("Name")).toHaveValue("Grandpa Walt");
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Grandpa Joe" } });
    // The name saves as it is left, or on Enter.
    fireEvent.blur(screen.getByLabelText("Name"));
    await waitFor(() => expect(update).toHaveBeenCalledWith(WALT.id, { name: "Grandpa Joe" }));
    expect(await screen.findByText("Grandpa Joe", { selector: ".pup-th span" })).toBeVisible();

    // Delete asks once more, naming the puppet.
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(del).not.toHaveBeenCalled();
    const ask = screen.getByRole("dialog", { name: "Delete Grandpa Joe?" });
    fireEvent.click(within(ask).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith(WALT.id));
    await waitFor(() =>
      expect(screen.queryByText("Grandpa Joe", { selector: ".pup-th span" })).toBeNull(),
    );
    expect(screen.getByText("Tinker Tom", { selector: ".pup-name" })).toBeInTheDocument();
  });

  it("makes a voice for a puppet: the description streams in, can be changed, then is made", async () => {
    let release: () => void = () => undefined;
    const held = new Promise<void>((r) => {
      release = r;
    });
    let feeds = 0;
    vi.spyOn(api, "puppetJobLive").mockImplementation(async function* () {
      feeds += 1;
      if (feeds === 1) {
        yield { type: "snapshot", thinking: "", written: 0, description: "" } as const;
        yield { type: "description", text: "A gravelly " } as const;
        yield { type: "description", text: "old voice" } as const;
        await held;
      } else {
        yield {
          type: "thinking",
          text: "Making the voice: the voice designer loads first\n",
        } as const;
        await new Promise(() => undefined);
      }
      yield { type: "end", status: "done" } as const;
    });
    const describe = vi
      .spyOn(api, "puppetVoiceDescribe")
      .mockResolvedValue(job({ job_id: "v1", kind: "describe" }));
    let described = false;
    let made = false;
    const voiced = { ...WALT, voice: "qwen3-clone-6f1c0e7a-1b2c-4d3e-8f90-a1b2c3d4e5f6" };
    vi.spyOn(api, "puppetJob").mockImplementation(async (id) => {
      if (id === "v1")
        return job(
          described
            ? {
                job_id: "v1",
                kind: "describe",
                status: "done",
                description: "A gravelly old voice",
              }
            : { job_id: "v1", kind: "describe" },
        );
      return job(
        made ? { job_id: "v2", kind: "voice", status: "done", puppet: voiced } : { job_id: "v2" },
      );
    });
    const design = vi
      .spyOn(api, "puppetVoiceDesign")
      .mockResolvedValue(job({ job_id: "v2", kind: "voice" }));
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    editTab();
    fireEvent.click(screen.getByText("Grandpa Walt", { selector: ".pup-th span" }));
    fireEvent.click(screen.getByRole("button", { name: "Make a voice for it" }));
    fireEvent.click(screen.getByRole("button", { name: "Write it for me" }));
    await waitFor(() => expect(describe).toHaveBeenCalledWith(WALT.id));
    const words = screen.getByLabelText("How it sounds");
    await waitFor(() => expect(words).toHaveValue("A gravelly old voice"));
    described = true;
    release();
    await waitFor(
      () => expect(screen.getByRole("button", { name: "Make this voice" })).toBeEnabled(),
      {
        timeout: 3000,
      },
    );
    fireEvent.change(words, { target: { value: "A gravelly old sea voice" } });
    fireEvent.click(screen.getByRole("button", { name: "Make this voice" }));
    await waitFor(() => expect(design).toHaveBeenCalledWith(WALT.id, "A gravelly old sea voice"));
    expect(await screen.findByText(/the voice designer loads first/)).toBeInTheDocument();
    made = true;
    await waitFor(() => expect(screen.getByLabelText("Voice")).toHaveValue(voiced.voice), {
      timeout: 3000,
    });
    expect(screen.queryByLabelText("How it sounds")).toBeNull();
  });

  it("a voice recorded from the form waits for the next puppet, not the draft on stage", async () => {
    const clone = "qwen3-clone-6f1c0e7a-1b2c-4d3e-8f90-a1b2c3d4e5f6";
    const first = puppet("0c7a5e21-6d2f-4b8a-9e1c-2f3a4b5c6d7e", "Dana", { kept: false });
    vi.spyOn(api, "puppetGenerate").mockResolvedValue(job());
    vi.spyOn(api, "puppetJob").mockResolvedValue(job({ status: "done", puppet: first }));
    const update = vi.spyOn(api, "puppetUpdate").mockResolvedValue({ ...first, voice: clone });
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    fireEvent.change(screen.getByLabelText("Describe a new puppet"), {
      target: { value: "my friend" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Generate/ }));
    await screen.findByRole("button", { name: /Keep/ }, { timeout: 3000 });
    fireEvent.click(screen.getByRole("button", { name: "Record its voice" }));
    fireEvent.click(screen.getByRole("button", { name: "Save the recording" }));
    expect(screen.getByText("Dana", { selector: ".pup-chip span" })).toBeInTheDocument();
    expect(update).not.toHaveBeenCalled();
  });

  it("records a voice for the shown puppet and gives it to it", async () => {
    const clone = "qwen3-clone-6f1c0e7a-1b2c-4d3e-8f90-a1b2c3d4e5f6";
    const update = vi.spyOn(api, "puppetUpdate").mockResolvedValue({ ...WALT, voice: clone });
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    editTab();
    fireEvent.click(screen.getByText("Grandpa Walt", { selector: ".pup-th span" }));
    fireEvent.click(screen.getByRole("button", { name: "Record a voice" }));
    fireEvent.click(screen.getByRole("button", { name: "Save the recording" }));
    await waitFor(() => expect(update).toHaveBeenCalledWith(WALT.id, { voice: clone }));
    expect(screen.queryByRole("button", { name: "Save the recording" })).toBeNull();
  });

  it("a voice recorded while the puppet paints is given to it once it lands", async () => {
    const clone = "qwen3-clone-6f1c0e7a-1b2c-4d3e-8f90-a1b2c3d4e5f6";
    const made = puppet("0c7a5e21-6d2f-4b8a-9e1c-2f3a4b5c6d7e", "Dana", { kept: false });
    let done = false;
    vi.spyOn(api, "puppetGenerate").mockResolvedValue(job());
    vi.spyOn(api, "puppetJob").mockImplementation(async () =>
      job(done ? { status: "done", puppet: made } : {}),
    );
    const update = vi.spyOn(api, "puppetUpdate").mockResolvedValue({ ...made, voice: clone });
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    fireEvent.change(screen.getByLabelText("Describe a new puppet"), {
      target: { value: "my friend" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Generate/ }));
    // Recorded while it paints: held, and shown by its name.
    fireEvent.click(screen.getByRole("button", { name: "Record its voice" }));
    fireEvent.click(screen.getByRole("button", { name: "Save the recording" }));
    expect(screen.getByText("Dana", { selector: ".pup-chip span" })).toBeInTheDocument();
    expect(update).not.toHaveBeenCalled();
    done = true;
    await waitFor(() => expect(update).toHaveBeenCalledWith(made.id, { voice: clone }), {
      timeout: 3000,
    });
    expect(screen.queryByText("Dana", { selector: ".pup-chip span" })).toBeNull();
  });

  it("a voice the box couldn't make says why and keeps the words", async () => {
    vi.spyOn(api, "puppetVoiceDesign").mockResolvedValue(job({ job_id: "v2", kind: "voice" }));
    vi.spyOn(api, "puppetJob").mockResolvedValue(
      job({
        job_id: "v2",
        kind: "voice",
        status: "failed",
        error: "The voice designer couldn't make it.",
      }),
    );
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    editTab();
    fireEvent.click(screen.getByText("Grandpa Walt", { selector: ".pup-th span" }));
    fireEvent.click(screen.getByRole("button", { name: "Make a voice for it" }));
    fireEvent.change(screen.getByLabelText("How it sounds"), { target: { value: "squeaky" } });
    fireEvent.click(screen.getByRole("button", { name: "Make this voice" }));
    expect(
      await screen.findByText("The voice designer couldn't make it.", undefined, { timeout: 3000 }),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("How it sounds")).toHaveValue("squeaky");
  });

  it("a voice being made is never listed as a drawing's try", async () => {
    vi.mocked(api.puppetJobs).mockResolvedValue([
      job({ job_id: "v9", kind: "voice", status: "drawing" }),
      job({ job_id: "v8", kind: "describe", status: "done" }),
    ]);
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.queryByText(/Recent tries/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
  });

  it("a tap on a thumbnail switches the preview", async () => {
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    editTab();
    fireEvent.click(screen.getByText("Scout", { selector: ".pup-th span" }));
    expect(screen.getByText("Scout", { selector: ".pup-name" })).toBeInTheDocument();
  });
});

describe("PuppetsScreen and drawings it was not open for", () => {
  it("lists today's drafts apart from the kept ones, and a tap offers Keep", async () => {
    const banjo = puppet("6afd471c-d75c-461c-b8d5-0f54473269fe", "Banjo", {
      key: "p6afd471cd75c46",
      kept: false,
      prompt: "a black lab",
    });
    vi.mocked(api.puppets).mockResolvedValue({ puppets: [TOM, SCOUT, banjo], voices: [] });
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    expect(api.puppets).toHaveBeenCalledWith(true);
    expect(screen.getByText("Today's drafts, not kept yet")).toBeInTheDocument();
    fireEvent.click(screen.getByText("Banjo", { selector: ".pup-th span" }));
    expect(screen.getByText("Banjo", { selector: ".pup-name" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Keep/ })).toBeInTheDocument();
  });

  it("picks a running drawing back up, with its thinking, and shows it when done", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const fresh = puppet("5e1f0c2a-0000-4000-8000-000000000003", "Banjo", {
      key: "pbanjo",
      kept: false,
    });
    vi.mocked(api.puppetJobs).mockResolvedValue([
      job({ status: "drawing", thinking: "A black lab needs floppy ears.", written: 0 }),
    ]);
    vi.spyOn(api, "puppetJob")
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValueOnce(
        job({ status: "drawing", thinking: "Ears, then a nose.", written: 900 }),
      )
      .mockResolvedValue(job({ status: "done", puppet: fresh }));
    render(<PuppetsScreen />);
    expect(await screen.findByText("A black lab needs floppy ears.")).toBeInTheDocument();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL * 2);
    });
    // A poll carries the result only: its thinking and count are the live feed's to show.
    expect(screen.queryByText("Drawing: 900 characters written")).toBeNull();
    expect(screen.queryByText("Ears, then a nose.")).toBeNull();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL);
    });
    expect(await screen.findByText("Banjo", { selector: ".pup-name" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Keep/ })).toBeInTheDocument();
  });

  it("a failed try says why, and its thinking stays to read", async () => {
    vi.spyOn(api, "puppetGenerate").mockResolvedValue(
      job({ status: "failed", error: "The drawing failed twice", thinking: "Hmm, a dog." }),
    );
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    fireEvent.change(screen.getByLabelText("Describe a new puppet"), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: /Generate/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The drawing failed: The drawing failed twice.",
    );
    expect(screen.getByText(/^Recent tries/)).toBeInTheDocument();
    expect(screen.getAllByText("Hmm, a dog.").length).toBeGreaterThan(0);
  });
});

describe("PuppetsScreen while a drawing starts", () => {
  it("a second tap on Generate while the first is sent starts nothing more", async () => {
    let answer: (j: PuppetJob) => void = () => undefined;
    const generate = vi.spyOn(api, "puppetGenerate").mockReturnValue(
      new Promise((r) => {
        answer = r;
      }),
    );
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    fireEvent.change(screen.getByLabelText("Describe a new puppet"), { target: { value: "x" } });
    const button = screen.getByRole("button", { name: /Generate/ });
    fireEvent.click(button);
    fireEvent.click(button);
    expect(generate).toHaveBeenCalledTimes(1);
    await act(async () => answer(job({ status: "failed", error: "No." })));
  });

  it("a box that restarted mid-drawing says the drawing was lost", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.spyOn(api, "puppetGenerate").mockResolvedValue(job());
    vi.spyOn(api, "puppetJob").mockRejectedValue(new ApiError(404, "no such drawing"));
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    fireEvent.change(screen.getByLabelText("Describe a new puppet"), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: /Generate/ }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL * 2);
    });
    expect(await screen.findByRole("alert")).toHaveTextContent("The box restarted");
  });
});

describe("PuppetsScreen when things go sideways", () => {
  const SAID = { audio: "UklGRg==", media_type: "audio/wav", duration_s: 1, cues: [] };

  it("a phone that holds the sound back leaves the puppet idle with a way to retry", async () => {
    const say = vi.spyOn(api, "puppetSay").mockResolvedValue(SAID);
    vi.mocked(HTMLMediaElement.prototype.play).mockRejectedValueOnce(
      new DOMException("refused", "NotAllowedError"),
    );
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    editTab();
    fireEvent.click(screen.getByRole("button", { name: "Say" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Tap Say to hear it.");
    // The retry plays the held line inside the tap instead of asking the box again.
    fireEvent.click(screen.getByRole("button", { name: "Say" }));
    expect(say).toHaveBeenCalledTimes(1);
    expect(HTMLMediaElement.prototype.play).toHaveBeenCalledTimes(2);
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();
  });

  it("a new line typed after the phone held one back is voiced, not the held one", async () => {
    const say = vi.spyOn(api, "puppetSay").mockResolvedValue(SAID);
    vi.mocked(HTMLMediaElement.prototype.play).mockRejectedValueOnce(
      new DOMException("refused", "NotAllowedError"),
    );
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    editTab();
    fireEvent.click(screen.getByRole("button", { name: "Say" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Tap Say to hear it.");
    fireEvent.change(screen.getByLabelText("Say something"), {
      target: { value: "Something else" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Say" }));
    await waitFor(() => expect(say).toHaveBeenLastCalledWith("tom", "Something else"));
  });

  it("a line the phone can't play says so instead of ending silently", async () => {
    vi.spyOn(api, "puppetSay").mockResolvedValue(SAID);
    vi.mocked(HTMLMediaElement.prototype.play).mockRejectedValueOnce(
      new DOMException("bad clip", "NotSupportedError"),
    );
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    editTab();
    fireEvent.click(screen.getByRole("button", { name: "Say" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("couldn't play that line");
  });

  it("a line stopped before it starts is no fault of the phone's", async () => {
    vi.spyOn(api, "puppetSay").mockResolvedValue(SAID);
    vi.mocked(HTMLMediaElement.prototype.play).mockRejectedValueOnce(
      new DOMException("paused", "AbortError"),
    );
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    editTab();
    fireEvent.click(screen.getByRole("button", { name: "Say" }));
    await waitFor(() => expect(HTMLMediaElement.prototype.play).toHaveBeenCalled());
    await waitFor(() => expect(screen.getByRole("button", { name: "Say" })).toBeEnabled());
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("a line voiced for one puppet never plays on the next", async () => {
    let answer: (v: typeof SAID) => void = () => undefined;
    vi.spyOn(api, "puppetSay").mockReturnValue(
      new Promise((r) => {
        answer = r;
      }),
    );
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    editTab();
    fireEvent.click(screen.getByRole("button", { name: "Say" }));
    fireEvent.click(screen.getByText("Scout", { selector: ".pup-th span" }));
    await act(async () => answer(SAID));
    expect(HTMLMediaElement.prototype.play).not.toHaveBeenCalled();
  });

  it("Keep tapped twice saves the puppet once", async () => {
    const fresh = puppet("5e1f0c2a-0000-4000-8000-000000000001", "Captain Bill", {
      key: "pcap",
      kept: false,
    });
    vi.spyOn(api, "puppetGenerate").mockResolvedValue(job({ status: "done", puppet: fresh }));
    const update = vi.spyOn(api, "puppetUpdate").mockResolvedValue({ ...fresh, kept: true });
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    fireEvent.change(screen.getByLabelText("Describe a new puppet"), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: /Generate/ }));
    const keep = await screen.findByRole("button", { name: /Keep/ });
    fireEvent.click(keep);
    fireEvent.click(keep);
    editTab();
    await screen.findByText("Captain Bill", { selector: ".pup-th span" });
    expect(update).toHaveBeenCalledTimes(1);
    // Kept puppets sit after Tom and Scout, newest first, as the box lists them.
    const names = [...document.querySelectorAll(".pup-th span")].map((e) => e.textContent);
    expect(names).toEqual(["Tinker Tom", "Scout", "Captain Bill", "Grandpa Walt"]);
    const ids = [...document.querySelectorAll("[id]")].map((e) => e.id);
    expect(new Set(ids).size).toBe(ids.length);
  });

  it("a puppet whose drawing the box now refuses says so instead of a blank stage", async () => {
    vi.mocked(api.puppets).mockResolvedValue({
      puppets: [{ ...WALT, svg: "", thumb: "" }],
      voices: [],
    });
    render(<PuppetsScreen />);
    expect(
      await screen.findAllByText("This puppet's drawing no longer passes the box's checks."),
    ).not.toHaveLength(0);
  });
});

/** A painted rig the way the box writes one: the face, a patch for each mouth, the box. */
function paintedRig(key: string, mouths: string[]): string {
  const img = 'href="data:image/jpeg;base64,AA=="';
  return [
    `<svg xmlns="http://www.w3.org/2000/svg" id="${key}" viewBox="0 0 512 600">`,
    `<g id="${key}-head"><image ${img} x="0" y="88" width="512" height="512"/>`,
    ...mouths.map(
      (m) =>
        `<image id="${key}-mouth-${m}" ${img} x="180" y="368" width="150" height="120" opacity="0"/>`,
    ),
    `<rect id="${key}-mouth" x="180" y="368" width="150" height="120" opacity="0"/></g></svg>`,
  ].join("");
}

const CLAY_MOUTHS = ["mm", "ee", "eh", "ah", "oh", "oo", "fv"];

describe("PuppetsScreen's looks and photos", () => {
  it("offers five looks, and Felt paints in its own", async () => {
    const generate = vi.spyOn(api, "puppetGenerate").mockResolvedValue(job());
    vi.spyOn(api, "puppetJob").mockResolvedValue(job());
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    const looks = screen.getByRole("radiogroup", { name: "Look" });
    expect(
      [...looks.querySelectorAll("[role=radio]")].map((t) => t.getAttribute("aria-label")),
    ).toEqual(["Drawing", "Clay", "Felt", "Cartoon", "Comic"]);
    fireEvent.change(screen.getByLabelText("Describe a new puppet"), {
      target: { value: "a frog" },
    });
    fireEvent.click(screen.getByRole("radio", { name: "Felt" }));
    fireEvent.click(screen.getByRole("button", { name: /Generate/ }));
    await waitFor(() => expect(generate).toHaveBeenCalledWith("a frog", undefined, "felt", {}));
  });

  it("paints a puppet from the waist up when asked, never a drawing or a photo", async () => {
    const generate = vi.spyOn(api, "puppetGenerate").mockResolvedValue(job());
    vi.spyOn(api, "puppetJob").mockResolvedValue(job());
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    // A drawing has no framing to pick.
    expect(screen.queryByRole("radiogroup", { name: "Framing" })).toBeNull();
    fireEvent.click(screen.getByRole("radio", { name: "Clay" }));
    const framing = screen.getByRole("radiogroup", { name: "Framing" });
    expect(within(framing).getByRole("radio", { name: "Head" })).toHaveAttribute(
      "aria-checked",
      "true",
    );
    fireEvent.click(within(framing).getByRole("radio", { name: "Waist up" }));
    fireEvent.change(screen.getByLabelText("Describe a new puppet"), {
      target: { value: "a baker" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Generate/ }));
    await waitFor(() =>
      expect(generate).toHaveBeenCalledWith("a baker", undefined, "picture", { framing: "waist" }),
    );
  });

  it("paints a comic-book puppet in its look", async () => {
    const generate = vi.spyOn(api, "puppetGenerate").mockResolvedValue(job());
    vi.spyOn(api, "puppetJob").mockResolvedValue(job());
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    fireEvent.click(screen.getByRole("radio", { name: "Comic" }));
    fireEvent.change(screen.getByLabelText("Describe a new puppet"), {
      target: { value: "a hero" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Generate/ }));
    await waitFor(() => expect(generate).toHaveBeenCalledWith("a hero", undefined, "comic", {}));
  });

  it("a photo is painted, with or without words, and never drawn", async () => {
    const generate = vi.spyOn(api, "puppetGenerate").mockResolvedValue(job());
    vi.spyOn(api, "puppetJob").mockResolvedValue(job());
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    const file = new File([new Uint8Array([1, 2, 3])], "dog.jpg", { type: "image/jpeg" });
    fireEvent.change(screen.getByLabelText("Add a photo"), { target: { files: [file] } });
    expect(await screen.findByText("dog.jpg")).toBeInTheDocument();
    // Drawing can't start from a photo: the look moves to Clay and Drawing stays off.
    expect(screen.getByRole("radio", { name: "Clay" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("radio", { name: "Drawing" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: /Generate/ }));
    await waitFor(() =>
      expect(generate).toHaveBeenCalledWith("", undefined, "picture", { photo: "AQID" }),
    );
  });

  it("a photo taken away leaves the words to draw", async () => {
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    const file = new File([new Uint8Array([1])], "dog.jpg", { type: "image/jpeg" });
    fireEvent.change(screen.getByLabelText("Add a photo"), { target: { files: [file] } });
    fireEvent.click(await screen.findByRole("button", { name: "Remove the photo" }));
    expect(screen.queryByText("dog.jpg")).toBeNull();
    expect(screen.getByRole("radio", { name: "Drawing" })).not.toBeDisabled();
    expect(screen.getByRole("button", { name: /Generate/ })).toBeDisabled();
  });

  it("Something off? opens the draft in the Edit tab", async () => {
    const fresh = puppet("5e1f0c2a-0000-4000-8000-000000000001", "Captain Bill", {
      key: "pcap",
      kept: false,
    });
    vi.spyOn(api, "puppetGenerate").mockResolvedValue(job({ status: "done", puppet: fresh }));
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Tinker Tom");
    fireEvent.change(screen.getByLabelText("Describe a new puppet"), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: /Generate/ }));
    fireEvent.click(await screen.findByRole("button", { name: /Edit this draft/ }));
    expect(screen.getByRole("tab", { name: "Edit puppet" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(screen.getByLabelText("What should change about Captain Bill")).toBeInTheDocument();
  });
});

describe("PuppetsScreen editing a painted puppet", () => {
  const CLAY = puppet("5e1f0c2a-0000-4000-8000-0000000000c1", "Clay Pete", {
    key: "pclay",
    svg: paintedRig("pclay", CLAY_MOUTHS),
    thumb: paintedRig("pclayt", CLAY_MOUTHS),
    voice: "kokoro-am_michael",
  });

  beforeEach(() => {
    vi.mocked(api.puppets).mockResolvedValue({
      puppets: [CLAY],
      voices: [
        "kokoro-am_michael",
        "kokoro-af_heart",
        "qwen3-ryan",
        "kokoro-bm_george",
        "qwen3-clone-0b9c2d4e-1111-4222-8333-444455556666",
      ],
      names: { "qwen3-clone-0b9c2d4e-1111-4222-8333-444455556666": "My voice" },
    });
  });

  it("gives a head-only painted puppet arms, as a change to it", async () => {
    const generate = vi.spyOn(api, "puppetGenerate").mockResolvedValue(job());
    vi.spyOn(api, "puppetJob").mockResolvedValue(job());
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Clay Pete");
    editTab();
    fireEvent.click(screen.getByRole("button", { name: "Give it arms" }));
    await waitFor(() =>
      expect(generate).toHaveBeenCalledWith("", CLAY.id, "picture", { framing: "waist" }),
    );
  });

  it("a waist-up puppet says it has arms and offers no face or mouth repaint", async () => {
    const body = paintedRig("pclay", CLAY_MOUTHS).replace(
      '<g id="pclay-head">',
      '<g id="pclay-head"><g id="pclay-figure"></g>',
    );
    vi.mocked(api.puppets).mockResolvedValue({ puppets: [{ ...CLAY, svg: body }], voices: [] });
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Clay Pete");
    editTab();
    expect(screen.getByText(/Painted from the waist up/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Give it arms" })).toBeNull();
    expect(screen.queryByText("What should change?")).toBeNull();
    expect(document.querySelector(".pup-mouths")).toBeNull();
  });

  it("shows a tapped mouth on the stage and repaints it", async () => {
    const generate = vi.spyOn(api, "puppetGenerate").mockResolvedValue(job());
    vi.spyOn(api, "puppetJob").mockResolvedValue(job());
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Clay Pete");
    editTab();
    const tiles = [...document.querySelectorAll(".pup-mouths button")].map((e) => e.textContent);
    expect(tiles).toEqual(["Rest", "Shut", "Ee", "Eh", "Ah", "Oh", "Oo", "F/V"]);
    fireEvent.click(screen.getByRole("button", { name: "Ah" }));
    expect(screen.getByText("“Ah” mouth, shown on stage")).toBeInTheDocument();
    // The stage holds still on that mouth alone.
    const ah = document.querySelector('[id="pclaymah-mouth-ah"]');
    expect(ah).toHaveAttribute("opacity", "1");
    expect(document.querySelector('[id="pclaymah-mouth-oh"]')).toHaveAttribute("opacity", "0");
    expect(ah?.closest(".pup-stage")).not.toBeNull();

    fireEvent.change(screen.getByLabelText("What should change about the Ah mouth"), {
      target: { value: "open it wider" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Repaint/ }));
    await waitFor(() =>
      expect(generate).toHaveBeenCalledWith("open it wider", CLAY.id, "picture", { mouth: "ah" }),
    );
  });

  it("a mouth the check never passed shows as missing and is painted without words", async () => {
    const generate = vi.spyOn(api, "puppetGenerate").mockResolvedValue(job());
    vi.spyOn(api, "puppetJob").mockResolvedValue(job());
    const gap = { ...CLAY, svg: paintedRig("pclay", ["mm", "ee", "eh", "oh", "oo", "fv"]) };
    vi.mocked(api.puppets).mockResolvedValue({ puppets: [gap], voices: [] });
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Clay Pete");
    editTab();
    const ah = screen.getByRole("button", { name: /Ah\s*missing/ });
    expect(ah).toHaveClass("missing");
    fireEvent.click(ah);
    expect(screen.getByText(/has no “Ah” mouth/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Paint it" }));
    await waitFor(() =>
      expect(generate).toHaveBeenCalledWith("", CLAY.id, "picture", { mouth: "ah" }),
    );
  });

  it("felt shows only the mouths it has", async () => {
    const felt = { ...CLAY, svg: paintedRig("pclay", ["ee", "eh"]) };
    vi.mocked(api.puppets).mockResolvedValue({ puppets: [felt], voices: [] });
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Clay Pete");
    editTab();
    const tiles = [...document.querySelectorAll(".pup-mouths button")].map((e) => e.textContent);
    expect(tiles).toEqual(["Rest", "Ee", "Eh"]);
  });

  it("moves the mouth to a box dragged on the stage", async () => {
    const generate = vi.spyOn(api, "puppetGenerate").mockResolvedValue(job());
    vi.spyOn(api, "puppetJob").mockResolvedValue(job());
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Clay Pete");
    editTab();
    fireEvent.click(screen.getByRole("button", { name: /Move the mouth/ }));
    const layer = screen.getByLabelText("Drag a box where the mouth should be");
    // Shown at the stage's own size: half the rig's, so each pixel on screen is two.
    vi.spyOn(layer, "getBoundingClientRect").mockReturnValue(
      DOMRect.fromRect({ x: 0, y: 0, width: 256, height: 300 }),
    );
    expect(screen.getByRole("button", { name: "Repaint here" })).toBeDisabled();
    // A tap is no box.
    fireEvent.pointerDown(layer, { clientX: 100, clientY: 200 });
    fireEvent.pointerUp(layer, { clientX: 102, clientY: 201 });
    expect(screen.getByRole("button", { name: "Repaint here" })).toBeDisabled();

    fireEvent.pointerDown(layer, { clientX: 165, clientY: 244 });
    fireEvent.pointerMove(layer, { clientX: 120, clientY: 200 });
    fireEvent.pointerUp(layer, { clientX: 90, clientY: 184 });
    expect(layer.querySelector("rect")).toHaveAttribute("y", String(280 + 88));
    fireEvent.click(screen.getByRole("button", { name: "Repaint here" }));
    await waitFor(() =>
      expect(generate).toHaveBeenCalledWith("", CLAY.id, "picture", { area: [180, 280, 330, 400] }),
    );
  });

  it("a painted puppet's change in words repaints it", async () => {
    const generate = vi.spyOn(api, "puppetGenerate").mockResolvedValue(job());
    vi.spyOn(api, "puppetJob").mockResolvedValue(job());
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Clay Pete");
    editTab();
    fireEvent.change(screen.getByLabelText("What should change about Clay Pete"), {
      target: { value: "add a red hat" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^Change$/ }));
    await waitFor(() =>
      expect(generate).toHaveBeenCalledWith("add a red hat", CLAY.id, "picture", {}),
    );
  });

  it("picks a voice of its own, Kokoro's, Qwen3's or the owner's, or a random one", async () => {
    const update = vi
      .spyOn(api, "puppetUpdate")
      .mockImplementation(async (_id, change) => ({ ...CLAY, voice: change.voice ?? CLAY.voice }));
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Clay Pete");
    editTab();
    const voice = screen.getByLabelText("Voice");
    expect([...voice.querySelectorAll("option")].map((o) => o.textContent)).toEqual([
      "Michael · American M",
      "Heart · American F",
      "Ryan · English",
      "George · British M",
      "My voice",
    ]);
    fireEvent.change(voice, { target: { value: "kokoro-af_heart" } });
    await waitFor(() => expect(update).toHaveBeenCalledWith(CLAY.id, { voice: "kokoro-af_heart" }));
    await waitFor(() => expect(screen.getByLabelText("Voice")).toHaveValue("kokoro-af_heart"));

    // Randomize never lands on the voice it has.
    vi.spyOn(Math, "random").mockReturnValue(0);
    fireEvent.click(screen.getByRole("button", { name: /Randomize/ }));
    await waitFor(() =>
      expect(update).toHaveBeenLastCalledWith(CLAY.id, { voice: "kokoro-am_michael" }),
    );
  });

  it("Try again on a moved mouth moves it again, even after the screen reopens", async () => {
    const v2 = puppet("5e1f0c2a-0000-4000-8000-0000000000c2", "Clay Pete", {
      key: "pclay2",
      kept: false,
      prompt: "Clay Pete",
      svg: paintedRig("pclay2", CLAY_MOUTHS),
      thumb: paintedRig("pclay2t", CLAY_MOUTHS),
    });
    const generate = vi
      .spyOn(api, "puppetGenerate")
      .mockResolvedValueOnce(job({ status: "done", puppet: v2, start_from: CLAY.id }))
      .mockResolvedValue(job());
    vi.spyOn(api, "puppetJob").mockResolvedValue(job());
    const first = render(<PuppetsScreen />);
    await screen.findByText("On stage: Clay Pete");
    editTab();
    fireEvent.click(screen.getByRole("button", { name: /Move the mouth/ }));
    const layer = screen.getByLabelText("Drag a box where the mouth should be");
    vi.spyOn(layer, "getBoundingClientRect").mockReturnValue(
      DOMRect.fromRect({ x: 0, y: 0, width: 256, height: 300 }),
    );
    fireEvent.pointerDown(layer, { clientX: 90, clientY: 184 });
    fireEvent.pointerUp(layer, { clientX: 165, clientY: 244 });
    fireEvent.click(screen.getByRole("button", { name: "Repaint here" }));
    await screen.findByText("New");
    first.unmount();

    vi.mocked(api.puppets).mockResolvedValue({ puppets: [CLAY, v2], voices: [] });
    render(<PuppetsScreen />);
    fireEvent.click(
      (await screen.findAllByText("Clay Pete", { selector: ".pup-th span" })).at(-1) as HTMLElement,
    );
    fireEvent.click(screen.getByRole("button", { name: /Try again/ }));
    await waitFor(() =>
      expect(generate).toHaveBeenLastCalledWith("", CLAY.id, "picture", {
        area: [180, 280, 330, 400],
      }),
    );
  });

  it("a painted change it holds no ask for offers no Try again rather than guess", async () => {
    const v2 = puppet("5e1f0c2a-0000-4000-8000-0000000000c2", "Clay Pete", {
      key: "pclay2",
      kept: false,
      prompt: "Clay Pete",
      svg: paintedRig("pclay2", CLAY_MOUTHS),
      thumb: paintedRig("pclay2t", CLAY_MOUTHS),
    });
    vi.mocked(api.puppets).mockResolvedValue({ puppets: [CLAY, v2], voices: [] });
    vi.mocked(api.puppetJobs).mockResolvedValue([
      job({ words: "", status: "done", puppet: v2, start_from: CLAY.id }),
    ]);
    render(<PuppetsScreen />);
    await screen.findByText(/^Recent tries/);
    fireEvent.click(
      screen.getAllByText("Clay Pete", { selector: ".pup-th span" }).at(-1) as HTMLElement,
    );
    expect(screen.getByRole("button", { name: /Try again/ })).toBeDisabled();
    expect(screen.getByRole("button", { name: /Keep/ })).not.toBeDisabled();
  });

  it("a box too big for a mouth is not taken", async () => {
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Clay Pete");
    editTab();
    fireEvent.click(screen.getByRole("button", { name: /Move the mouth/ }));
    const layer = screen.getByLabelText("Drag a box where the mouth should be");
    vi.spyOn(layer, "getBoundingClientRect").mockReturnValue(
      DOMRect.fromRect({ x: 0, y: 0, width: 256, height: 300 }),
    );
    fireEvent.pointerDown(layer, { clientX: 0, clientY: 44 });
    fireEvent.pointerMove(layer, { clientX: 256, clientY: 300 });
    expect(layer.querySelector("rect")).toHaveClass("off");
    fireEvent.pointerUp(layer, { clientX: 256, clientY: 300 });
    expect(screen.getByRole("button", { name: "Repaint here" })).toBeDisabled();
  });

  const V2 = puppet("5e1f0c2a-0000-4000-8000-0000000000c2", "Clay Pete", {
    key: "pclay2",
    kept: false,
    prompt: "add a red hat",
    change_of: "5e1f0c2a-0000-4000-8000-0000000000c1",
    svg: paintedRig("pclay2", CLAY_MOUTHS),
    thumb: paintedRig("pclay2t", CLAY_MOUTHS),
  });

  async function changed() {
    vi.spyOn(api, "puppetGenerate").mockResolvedValue(
      job({ status: "done", puppet: V2, start_from: CLAY.id }),
    );
    render(<PuppetsScreen />);
    await screen.findByText("On stage: Clay Pete");
    editTab();
    fireEvent.change(screen.getByLabelText("What should change about Clay Pete"), {
      target: { value: "add a red hat" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^Change$/ }));
    expect(await screen.findByText("Modified")).toBeInTheDocument();
  }

  it("shows a change as the puppet modified, with no versions to pick", async () => {
    await changed();
    expect(screen.getByLabelText("modified")).toBeInTheDocument();
    expect(screen.queryByText(/^v1/)).toBeNull();
    expect(screen.queryByText("New")).toBeNull();
    // Only one tile: the change is the puppet modified, not a puppet of its own.
    expect(screen.getAllByText("Clay Pete", { selector: ".pup-th span" })).toHaveLength(1);
    expect(screen.getByText("Save overwrites Clay Pete with this change.")).toBeInTheDocument();
  });

  it("Save writes the change over the puppet, which keeps its id", async () => {
    const saved = { ...CLAY, key: "pclay", prompt: "add a red hat" };
    const save = vi.spyOn(api, "puppetSave").mockResolvedValue(saved);
    await changed();
    fireEvent.click(screen.getByRole("button", { name: /^Save$/ }));
    await waitFor(() => expect(save).toHaveBeenCalledWith(V2.id));
    await waitFor(() => expect(screen.queryByText("Modified")).toBeNull());
    expect(screen.queryByLabelText("modified")).toBeNull();
    expect(screen.getAllByText("Clay Pete", { selector: ".pup-th span" })).toHaveLength(1);
  });

  it("Save as new makes a second puppet under its own name", async () => {
    const own = { ...V2, kept: true, change_of: null, name: "Hat Pete" };
    const update = vi.spyOn(api, "puppetUpdate").mockResolvedValue(own);
    await changed();
    fireEvent.click(screen.getByRole("button", { name: /Save as new/ }));
    const name = screen.getByLabelText("The new puppet's name");
    expect(name).toHaveValue("Clay Pete 2");
    fireEvent.change(name, { target: { value: " Hat Pete " } });
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(update).toHaveBeenCalledWith(V2.id, { kept: true, detach: true, name: "Hat Pete" }),
    );
    expect(await screen.findByText("Hat Pete", { selector: ".pup-th span" })).toBeInTheDocument();
    expect(screen.getByText("Clay Pete", { selector: ".pup-th span" })).toBeInTheDocument();
  });

  it("Discard throws the change away and shows the puppet as saved", async () => {
    const del = vi.spyOn(api, "puppetDelete").mockResolvedValue();
    await changed();
    fireEvent.click(screen.getByRole("button", { name: "Discard" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith(V2.id));
    await waitFor(() => expect(screen.queryByText("Modified")).toBeNull());
    expect(screen.queryByLabelText("modified")).toBeNull();
  });

  it("Delete on a modified puppet deletes the puppet, not only its change", async () => {
    const del = vi.spyOn(api, "puppetDelete").mockResolvedValue();
    await changed();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith(CLAY.id));
    await waitFor(() => expect(screen.queryByText("Modified")).toBeNull());
    // The stage moves to a puppet that is still there.
    expect(screen.queryByText("Clay Pete", { selector: ".pup-name" })).toBeNull();
  });

  it("renames the puppet a change is to, and its change with it", async () => {
    const update = vi
      .spyOn(api, "puppetUpdate")
      .mockImplementation(async (id, change) => ({ ...(id === CLAY.id ? CLAY : V2), ...change }));
    await changed();
    const name = screen.getByLabelText("Name");
    fireEvent.change(name, { target: { value: "Hat Pete" } });
    fireEvent.blur(name);
    await waitFor(() => expect(update).toHaveBeenCalledWith(CLAY.id, { name: "Hat Pete" }));
    await waitFor(() => expect(update).toHaveBeenCalledWith(V2.id, { name: "Hat Pete" }));
  });

  it("opens a puppet with a change not saved yet as modified", async () => {
    vi.mocked(api.puppets).mockResolvedValue({ puppets: [CLAY, V2], voices: [] });
    render(<PuppetsScreen />);
    fireEvent.click(await screen.findByText("Clay Pete", { selector: ".pup-th span" }));
    expect(await screen.findByText("Modified")).toBeInTheDocument();
    // A change is not one of today's new drafts.
    expect(screen.queryByText("Today's drafts, not kept yet")).toBeNull();
  });
});

describe("mountPuppet", () => {
  it("runs the renderer's driver on the inlined rig and draws its mouth", () => {
    const host = document.createElement("div");
    host.innerHTML = TOM.svg;
    document.body.append(host);
    const draw = mountPuppet(TOM, "tom", {
      audio: "",
      media_type: "audio/wav",
      duration_s: 1,
      cues: [{ start: 0, end: 1, value: "D" }],
    });
    expect(draw).toBeTypeOf("function");
    draw?.(0.5);
    const rect = host.querySelector("#tom-mouth");
    expect(rect?.getAttribute("visibility")).toBe("hidden");
    // The drawn mouth sits beside its marker and has something in it.
    expect(rect?.nextElementSibling?.innerHTML).not.toBe("");
    host.remove();
  });
});
