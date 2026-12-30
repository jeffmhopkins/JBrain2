import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, type Puppet, type PuppetJob, api } from "../api/client";
import { mountPuppet } from "../puppets/puppet";
import { PuppetsScreen } from "./PuppetsScreen";

const POLL = 1500;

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
  it("opens on Tom, locked, with every saved puppet in the strip", async () => {
    render(<PuppetsScreen />);
    expect(await screen.findByText("Tinker Tom", { selector: ".pup-name" })).toBeInTheDocument();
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
    await screen.findByText("Tinker Tom", { selector: ".pup-name" });

    fireEvent.change(screen.getByLabelText("Describe a new puppet"), {
      target: { value: "  a sea captain " },
    });
    fireEvent.click(screen.getByRole("button", { name: /Generate/ }));
    expect(await screen.findByText("Making a new puppet…")).toBeInTheDocument();
    expect(generate).toHaveBeenCalledWith("a sea captain");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3200);
    });

    expect(poll).toHaveBeenCalledTimes(2);
    expect(await screen.findByText("Captain Bill", { selector: ".pup-name" })).toBeInTheDocument();
    expect(screen.getByText("New")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Keep/ }));
    await waitFor(() => expect(update).toHaveBeenCalledWith(fresh.id, { kept: true }));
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
    await screen.findByText("Tinker Tom", { selector: ".pup-name" });
    fireEvent.change(screen.getByLabelText("Describe a new puppet"), {
      target: { value: "a black lab" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Generate/ }));
    await screen.findByText("Baylor", { selector: ".pup-name" });

    const box = screen.getByLabelText("What should change about Baylor");
    fireEvent.change(box, { target: { value: " the collar looks funny " } });
    fireEvent.click(screen.getByRole("button", { name: /^Change$/ }));
    await waitFor(() => expect(document.querySelector("#ptwo-mouth")).not.toBeNull());
    expect(generate).toHaveBeenLastCalledWith("the collar looks funny", first.id);
    // The first version stays a draft to go back to; the box clears for the next change.
    expect(del).not.toHaveBeenCalled();
    expect(screen.getByLabelText("What should change about Baylor")).toHaveValue("");

    // Try again on the second version redoes the change on the first, not a fresh drawing.
    fireEvent.click(screen.getByRole("button", { name: /Try again/ }));
    await waitFor(() => expect(document.querySelector("#pthree-mouth")).not.toBeNull());
    expect(generate).toHaveBeenLastCalledWith("the collar looks funny", first.id);
    expect(del).toHaveBeenCalledWith(second.id);
  });

  it("a refused or failed change keeps the words to try again", async () => {
    vi.spyOn(api, "puppetGenerate")
      .mockRejectedValueOnce(new ApiError(409, "a puppet is already being drawn"))
      .mockResolvedValueOnce(job({ status: "failed", error: "The answer was not JSON." }));
    render(<PuppetsScreen />);
    await screen.findByText("Tinker Tom", { selector: ".pup-name" });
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
    await screen.findByText("Tinker Tom", { selector: ".pup-name" });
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
    await waitFor(() => expect(generate).toHaveBeenLastCalledWith("a red bow tie", "tom"));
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
    await screen.findByText("Recent tries");
    fireEvent.click(screen.getByText("Tom two", { selector: ".pup-th span" }));
    fireEvent.click(screen.getByRole("button", { name: /Try again/ }));
    await waitFor(() => expect(generate).toHaveBeenCalledWith("a red bow tie", "tom"));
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
    await waitFor(() => expect(generate).toHaveBeenCalledWith("a red bow tie", "tom"));
  });

  it("a change to a saved puppet starts from it", async () => {
    const generate = vi.spyOn(api, "puppetGenerate").mockResolvedValue(job());
    vi.spyOn(api, "puppetJob").mockResolvedValue(job());
    render(<PuppetsScreen />);
    await screen.findByText("Tinker Tom", { selector: ".pup-name" });
    fireEvent.change(screen.getByLabelText("What should change about Tinker Tom"), {
      target: { value: "a red bow tie" },
    });
    fireEvent.submit(screen.getByLabelText("What should change about Tinker Tom"));
    await waitFor(() => expect(generate).toHaveBeenCalledWith("a red bow tie", "tom"));
    // Busy while it draws: no second change can start.
    expect(screen.queryByLabelText("What should change about Tinker Tom")).toBeNull();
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
    await screen.findByText("Tinker Tom", { selector: ".pup-name" });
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
    await screen.findByText("Tinker Tom", { selector: ".pup-name" });
    fireEvent.change(screen.getByLabelText("Describe a new puppet"), {
      target: { value: "a fox" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Generate/ }));
    expect(
      await screen.findByText("Back where it was.", undefined, { timeout: 3000 }),
    ).toBeInTheDocument();
    expect(calls).toBe(2);
  });

  it("Picture paints the puppet with the image model, and Try again paints again", async () => {
    const painted = puppet("5e1f0c2a-0000-4000-8000-000000000009", "Fox in watercolor", {
      key: "ppaint",
      kept: false,
      prompt: "a fox in watercolor",
    });
    painted.svg = painted.svg.replace("<g id", '<image href="data:image/jpeg;base64,AA=="/><g id');
    const generate = vi
      .spyOn(api, "puppetGenerate")
      .mockResolvedValueOnce(job({ status: "done", puppet: painted }))
      .mockResolvedValueOnce(job());
    vi.spyOn(api, "puppetJob").mockResolvedValue(job());
    render(<PuppetsScreen />);
    await screen.findByText("Tinker Tom", { selector: ".pup-name" });
    fireEvent.click(screen.getByRole("tab", { name: "Picture" }));
    expect(screen.getByRole("tab", { name: "Picture" })).toHaveAttribute("aria-selected", "true");
    const box = screen.getByLabelText("Describe a new puppet");
    expect(box).toHaveAttribute("placeholder", expect.stringContaining("watercolor"));
    fireEvent.change(box, { target: { value: "a fox in watercolor" } });
    fireEvent.click(screen.getByRole("button", { name: /Generate/ }));
    await screen.findByText("Fox in watercolor", { selector: ".pup-name" });
    expect(generate).toHaveBeenCalledWith("a fox in watercolor", undefined, "picture");
    // The language model can't redraw a painting: no change line under it.
    expect(screen.queryByLabelText(/What should change/)).toBeNull();
    // Even with the switch back on Drawing, Try again paints the painted one again.
    fireEvent.click(screen.getByRole("tab", { name: "Drawing" }));
    fireEvent.click(screen.getByRole("button", { name: /Try again/ }));
    await waitFor(() =>
      expect(generate).toHaveBeenLastCalledWith("a fox in watercolor", undefined, "picture"),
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
    await screen.findByText("Tinker Tom", { selector: ".pup-name" });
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
    await screen.findByText("Tinker Tom", { selector: ".pup-name" });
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
    await screen.findByText("Tinker Tom", { selector: ".pup-name" });
    fireEvent.change(screen.getByLabelText("Say something"), {
      target: { value: "Hello there" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Say" }));
    await waitFor(() => expect(say).toHaveBeenCalledWith("tom", "Hello there"));
    await waitFor(() => expect(HTMLMediaElement.prototype.play).toHaveBeenCalled());
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();
  });

  it("play with nothing typed has the puppet introduce itself", async () => {
    const say = vi.spyOn(api, "puppetSay").mockResolvedValue({
      audio: "UklGRg==",
      media_type: "audio/wav",
      duration_s: 1,
      cues: [],
    });
    render(<PuppetsScreen />);
    await screen.findByText("Tinker Tom", { selector: ".pup-name" });
    fireEvent.click(screen.getByRole("button", { name: "Play" }));
    await waitFor(() => expect(say).toHaveBeenCalledWith("tom", "Hi, I'm Tinker Tom."));
  });

  it("a long press renames or deletes the owner's own puppet, never Tom", async () => {
    const update = vi
      .spyOn(api, "puppetUpdate")
      .mockResolvedValue({ ...WALT, name: "Grandpa Joe" });
    const del = vi.spyOn(api, "puppetDelete").mockResolvedValue(undefined);
    render(<PuppetsScreen />);
    await screen.findByText("Tinker Tom", { selector: ".pup-name" });

    fireEvent.contextMenu(screen.getByText("Tinker Tom", { selector: ".pup-th span" }));
    expect(screen.queryByRole("button", { name: "Rename" })).toBeNull();

    fireEvent.contextMenu(screen.getByText("Grandpa Walt", { selector: ".pup-th span" }));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Grandpa Joe" } });
    fireEvent.click(screen.getByRole("button", { name: "Rename" }));
    await waitFor(() => expect(update).toHaveBeenCalledWith(WALT.id, { name: "Grandpa Joe" }));
    expect(await screen.findByText("Grandpa Joe", { selector: ".pup-th span" })).toBeVisible();

    fireEvent.contextMenu(screen.getByText("Grandpa Joe", { selector: ".pup-th span" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith(WALT.id));
    await waitFor(() =>
      expect(screen.queryByText("Grandpa Joe", { selector: ".pup-th span" })).toBeNull(),
    );
  });

  it("a tap on a thumbnail switches the preview", async () => {
    render(<PuppetsScreen />);
    await screen.findByText("Tinker Tom", { selector: ".pup-name" });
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
    await screen.findByText("Tinker Tom", { selector: ".pup-name" });
    expect(api.puppets).toHaveBeenCalledWith(true);
    expect(screen.getByText("Today's drawings, not kept yet")).toBeInTheDocument();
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
    await screen.findByText("Tinker Tom", { selector: ".pup-name" });
    fireEvent.change(screen.getByLabelText("Describe a new puppet"), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: /Generate/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The drawing failed: The drawing failed twice.",
    );
    expect(screen.getByText("Recent tries")).toBeInTheDocument();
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
    await screen.findByText("Tinker Tom", { selector: ".pup-name" });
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
    await screen.findByText("Tinker Tom", { selector: ".pup-name" });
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
    await screen.findByText("Tinker Tom", { selector: ".pup-name" });
    fireEvent.click(screen.getByRole("button", { name: "Play" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Tap play to hear it.");
    // The retry plays the held line inside the tap instead of asking the box again.
    fireEvent.click(screen.getByRole("button", { name: "Play" }));
    expect(say).toHaveBeenCalledTimes(1);
    expect(HTMLMediaElement.prototype.play).toHaveBeenCalledTimes(2);
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();
  });

  it("a line voiced for one puppet never plays on the next", async () => {
    let answer: (v: typeof SAID) => void = () => undefined;
    vi.spyOn(api, "puppetSay").mockReturnValue(
      new Promise((r) => {
        answer = r;
      }),
    );
    render(<PuppetsScreen />);
    await screen.findByText("Tinker Tom", { selector: ".pup-name" });
    fireEvent.click(screen.getByRole("button", { name: "Play" }));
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
    await screen.findByText("Tinker Tom", { selector: ".pup-name" });
    fireEvent.change(screen.getByLabelText("Describe a new puppet"), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: /Generate/ }));
    const keep = await screen.findByRole("button", { name: /Keep/ });
    fireEvent.click(keep);
    fireEvent.click(keep);
    await screen.findByText("Captain Bill", { selector: ".pup-th span" });
    expect(update).toHaveBeenCalledTimes(1);
    // Kept puppets sit after Tom and Scout, newest first, as the box lists them.
    const names = [...document.querySelectorAll(".pup-th span")].map((e) => e.textContent);
    expect(names).toEqual(["Tinker Tom", "Scout", "Captain Bill", "Grandpa Walt"]);
    const ids = [...document.querySelectorAll("[id]")].map((e) => e.id);
    expect(new Set(ids).size).toBe(ids.length);
  });

  it("a swipe along the strip is a scroll, not a long press", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    render(<PuppetsScreen />);
    await screen.findByText("Tinker Tom", { selector: ".pup-name" });
    const tile = screen.getByText("Grandpa Walt", { selector: ".pup-th span" });
    fireEvent.pointerDown(tile, { clientX: 100, clientY: 10 });
    fireEvent.pointerMove(tile, { clientX: 140, clientY: 10 });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(800);
    });
    expect(screen.queryByRole("button", { name: "Rename" })).toBeNull();

    fireEvent.pointerDown(tile, { clientX: 100, clientY: 10 });
    fireEvent.pointerCancel(tile);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(800);
    });
    expect(screen.queryByRole("button", { name: "Rename" })).toBeNull();

    fireEvent.pointerDown(tile, { clientX: 100, clientY: 10 });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(800);
    });
    expect(screen.getByRole("button", { name: "Rename" })).toBeInTheDocument();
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
