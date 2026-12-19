import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  type GeneratedMusicOut,
  type LyricLine,
  MUSIC_YUE2_MODEL_ID,
  type MusicEditPlan,
  api,
} from "../api/client";
import {
  AskBar,
  ScoreTab,
  type Section,
  SketchPanel,
  movedKey,
  sectionLabel,
  sectionsOf,
} from "./SongTools";

vi.mock("abcjs", () => ({ default: { renderAbc: vi.fn() } }));

const SCORE = "X:1\nT:Hull\nM:4/4\nL:1/8\nQ:1/4=96\nK:Am\nA2 c2 e2 a2|";

function song(over: Partial<GeneratedMusicOut> = {}): GeneratedMusicOut {
  return {
    id: "s1",
    prompt: "warm synth pop, female vocal",
    durationS: 120,
    bpm: 96,
    keyscale: "A minor",
    timesignature: "4",
    seed: 4242,
    model: MUSIC_YUE2_MODEL_ID,
    renderSeconds: 300,
    createdAt: new Date().toISOString(),
    lyrics: "[verse]\nstars\n[chorus]\nhome",
    language: "en",
    mediaType: "audio/mpeg",
    loopBars: null,
    title: "",
    starred: false,
    tags: [],
    inLibrary: true,
    cover: false,
    hasScore: true,
    ...over,
  } as GeneratedMusicOut;
}

function line(n: number, section: string, start: number | null, end: number | null): LyricLine {
  return {
    n,
    text: `line ${n}`,
    section,
    status: "sung",
    start_ms: start,
    end_ms: end,
    confidence: 1,
    heard: "",
  };
}

function plan(over: Partial<MusicEditPlan> = {}): MusicEditPlan {
  return {
    steps: ["Take the drums out of the style."],
    refusal: null,
    prompt: "warm synth pop, female vocal, no drums",
    lyrics: "[verse]\nstars\n[chorus]\nhome",
    score: SCORE,
    windowStartS: null,
    windowEndS: null,
    section: null,
    extendFromS: null,
    ...over,
  };
}

afterEach(() => vi.restoreAllMocks());

describe("sectionsOf", () => {
  it("merges a run of lines into one section and counts repeats", () => {
    const s = sectionsOf([
      line(1, "Verse", 0, 4000),
      line(2, "Verse", 4000, 9000),
      line(3, "Chorus", 9000, 15000),
      line(4, "Verse", 15000, 20000),
      line(5, "Chorus", 20000, 26000),
      line(6, "Chorus", null, null),
    ]);
    expect(s.map((x) => [x.name, x.nth, x.start, x.end])).toEqual([
      ["Verse", 1, 0, 9],
      ["Chorus", 1, 9, 15],
      ["Verse", 2, 15, 20],
      ["Chorus", 2, 20, 26],
    ]);
    expect(sectionLabel(s[3] as Section, s)).toBe("Chorus 2");
  });

  it("keeps choruses apart across a verse that wasn't heard", () => {
    const s = sectionsOf([
      line(1, "Chorus", 0, 8000),
      line(2, "Verse", null, null),
      line(3, "Chorus", 20000, 28000),
    ]);
    expect(s.map((x) => [x.name, x.nth, x.start, x.end])).toEqual([
      ["Chorus", 1, 0, 8],
      ["Chorus", 2, 20, 28],
    ]);
  });

  it("names an untagged line Song and leaves a one-off name bare", () => {
    const s = sectionsOf([line(1, "", 0, 1000), line(2, "Bridge", 1000, 2000)]);
    expect(s.map((x) => sectionLabel(x, s))).toEqual(["Song", "Bridge"]);
  });
});

describe("AskBar", () => {
  it("plans first and renders only on Apply, from the plan's fields", async () => {
    // The api sends empty stems lists on every render plan; they must draw nothing.
    const ask = vi.spyOn(api, "askMusicEdit").mockResolvedValue(plan({ remove: [], keep: [] }));
    const onRender = vi.fn();
    render(<AskBar track={song()} busy={false} onRender={onRender} />);
    fireEvent.change(screen.getByRole("textbox", { name: "Change something" }), {
      target: { value: "remove the drums" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Plan" }));
    expect(await screen.findByText("Take the drums out of the style.")).toBeInTheDocument();
    expect(ask).toHaveBeenCalledWith("s1", "remove the drums");
    expect(onRender).not.toHaveBeenCalled();
    const stray = Array.from(screen.getByRole("region", { name: "The plan" }).childNodes);
    expect(stray.some((n) => n.nodeType === Node.TEXT_NODE && n.textContent === "0")).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    expect(onRender).toHaveBeenCalledWith(
      expect.objectContaining({
        prompt: "warm synth pop, female vocal, no drums",
        score: SCORE,
        sourceId: "s1",
        seed: 4242,
        model: MUSIC_YUE2_MODEL_ID,
        windowStartS: null,
        windowEndS: null,
      }),
    );
  });

  it("hands a stems edit to the Stems tab instead of rendering", async () => {
    vi.spyOn(api, "askMusicEdit").mockResolvedValue(
      plan({ steps: ["Take the drums out of this take."], remove: ["drums"] }),
    );
    const onRender = vi.fn();
    const onStems = vi.fn();
    render(<AskBar track={song()} busy={false} onRender={onRender} onStems={onStems} />);
    fireEvent.change(screen.getByRole("textbox", { name: "Change something" }), {
      target: { value: "remove the drums" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Plan" }));
    expect(await screen.findByText(/nothing is rendered/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    expect(onStems).toHaveBeenCalledWith(expect.objectContaining({ remove: ["drums"] }));
    expect(onRender).not.toHaveBeenCalled();
  });

  it("carries a section's window and says only it is redone", async () => {
    vi.spyOn(api, "askMusicEdit").mockResolvedValue(
      plan({ windowStartS: 30, windowEndS: 50, section: "Chorus 2" }),
    );
    const onRender = vi.fn();
    render(<AskBar track={song()} busy={false} onRender={onRender} />);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "redo the second chorus" } });
    fireEvent.click(screen.getByRole("button", { name: "Plan" }));
    expect(await screen.findByText(/Only 0:30–0:50 is rendered again/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    expect(onRender).toHaveBeenCalledWith(
      expect.objectContaining({ windowStartS: 30, windowEndS: 50 }),
    );
  });

  it("shows a refusal with nothing to apply", async () => {
    vi.spyOn(api, "askMusicEdit").mockResolvedValue(
      plan({ refusal: "Taking one instrument out needs stems, which come later." }),
    );
    render(<AskBar track={song()} busy={false} onRender={vi.fn()} />);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "solo the bass" } });
    fireEvent.click(screen.getByRole("button", { name: "Plan" }));
    expect(await screen.findByText(/needs stems/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Apply" })).not.toBeInTheDocument();
  });
});

describe("ScoreTab", () => {
  it("renders the edited score over the picked section's window", async () => {
    vi.spyOn(api, "getMusicScore").mockResolvedValue(SCORE);
    const onRender = vi.fn();
    const chorus: Section = { name: "Chorus", nth: 1, start: 30, end: 50 };
    render(
      <ScoreTab
        track={song()}
        section={chorus}
        sections={[chorus]}
        busy={false}
        onRender={onRender}
      />,
    );
    const text = await screen.findByRole("textbox", { name: "ABC text" });
    fireEvent.change(text, { target: { value: `${SCORE}\nB2 d2|` } });
    fireEvent.click(screen.getByRole("button", { name: "Redo Chorus · 0:30–0:50" }));
    expect(onRender).toHaveBeenCalledWith(
      expect.objectContaining({
        score: `${SCORE}\nB2 d2|`,
        windowStartS: 30,
        windowEndS: 50,
        sourceId: "s1",
      }),
    );
  });

  it("offers Undo all once something changed", async () => {
    vi.spyOn(api, "getMusicScore").mockResolvedValue(SCORE);
    render(
      <ScoreTab track={song()} section={null} sections={[]} busy={false} onRender={vi.fn()} />,
    );
    const text = await screen.findByRole("textbox", { name: "ABC text" });
    expect(screen.queryByRole("button", { name: "Undo all" })).not.toBeInTheDocument();
    fireEvent.change(text, { target: { value: "X:1" } });
    fireEvent.click(screen.getByRole("button", { name: "Undo all" }));
    expect(text).toHaveValue(SCORE);
  });
});

describe("Reshape", () => {
  async function opened(onRender = vi.fn()): Promise<void> {
    vi.spyOn(api, "getMusicScore").mockResolvedValue(SCORE);
    render(
      <ScoreTab track={song()} section={null} sections={[]} busy={false} onRender={onRender} />,
    );
    await screen.findByRole("textbox", { name: "ABC text" });
  }

  it("plans a key and a tempo in code and renders the whole song from that score", async () => {
    const shaped = `${SCORE.replace("K:Am", "K:Bm")}`;
    const reshape = vi
      .spyOn(api, "reshapeMusic")
      .mockResolvedValue(plan({ steps: ["Move it up 2 semitones"], score: shaped }));
    const onRender = vi.fn();
    await opened(onRender);
    const plan_ = screen.getByRole("button", { name: "Plan" });
    expect(plan_).toBeDisabled();
    fireEvent.change(screen.getByRole("combobox", { name: "Key" }), { target: { value: "2" } });
    fireEvent.change(screen.getByRole("spinbutton", { name: "BPM" }), {
      target: { value: "104" },
    });
    // Longer keeps the take, so it can't come with a key or tempo change.
    expect(screen.getByRole("combobox", { name: "Longer" })).toBeDisabled();
    fireEvent.click(plan_);
    expect(await screen.findByText("Move it up 2 semitones")).toBeInTheDocument();
    expect(reshape).toHaveBeenCalledWith("s1", { key: "+2", tempo: 104, longer: null });
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    expect(onRender).toHaveBeenCalledWith(
      expect.objectContaining({ score: shaped, extendFromS: null, windowStartS: null }),
    );
  });

  it("makes it longer from the old end and says the take is kept", async () => {
    vi.spyOn(api, "reshapeMusic").mockResolvedValue(
      plan({ steps: ["Add 8 bars at the end"], extendFromS: 118 }),
    );
    const onRender = vi.fn();
    await opened(onRender);
    fireEvent.change(screen.getByRole("combobox", { name: "Longer" }), { target: { value: "8" } });
    expect(screen.getByRole("combobox", { name: "Key" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Plan" }));
    expect(await screen.findByText(/Up to 1:58 stays the take you have/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    expect(onRender).toHaveBeenCalledWith(expect.objectContaining({ extendFromS: 118 }));
  });

  it("drops a plan once the controls change under it", async () => {
    vi.spyOn(api, "reshapeMusic").mockResolvedValue(plan({ steps: ["Move it up 2 semitones"] }));
    await opened();
    fireEvent.change(screen.getByRole("combobox", { name: "Key" }), { target: { value: "2" } });
    fireEvent.click(screen.getByRole("button", { name: "Plan" }));
    expect(await screen.findByText("Move it up 2 semitones")).toBeInTheDocument();
    fireEvent.change(screen.getByRole("combobox", { name: "Key" }), { target: { value: "3" } });
    expect(screen.queryByRole("button", { name: "Apply" })).not.toBeInTheDocument();
  });

  it("shows why a change can't be made yet, with nothing to apply", async () => {
    vi.spyOn(api, "reshapeMusic").mockResolvedValue(
      plan({ refusal: "Making a song longer waits until YuE2's beat is checked on the box." }),
    );
    await opened();
    fireEvent.change(screen.getByRole("combobox", { name: "Longer" }), { target: { value: "4" } });
    fireEvent.click(screen.getByRole("button", { name: "Plan" }));
    expect(await screen.findByText(/beat is checked/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Apply" })).not.toBeInTheDocument();
  });

  it("names the key each move lands on", () => {
    expect(movedKey("A minor", 2)).toBe("B minor");
    expect(movedKey("A minor", 4)).toBe("C# minor");
    expect(movedKey("Bb major", -1)).toBe("A major");
    expect(movedKey("C major", 1)).toBe("Db major");
    expect(movedKey("odd", 1)).toBeNull();
  });
});

describe("SketchPanel", () => {
  it("sketches the score and renders exactly that score with the sketch's seed", async () => {
    const sketch = vi.spyOn(api, "sketchMusic").mockResolvedValue({
      score: SCORE,
      seed: 777,
      bpm: 96,
      keyscale: "A minor",
      timesignature: "4/4",
    });
    const onRender = vi.fn();
    const req = {
      prompt: "warm synth pop",
      durationS: null,
      seed: null,
      lyrics: "[verse]\nstars",
      language: "en",
      model: MUSIC_YUE2_MODEL_ID,
    };
    render(<SketchPanel request={req} busy={false} onRender={onRender} />);
    fireEvent.click(screen.getByRole("button", { name: "Sketch the score" }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Render this score" })).toBeInTheDocument(),
    );
    expect(sketch).toHaveBeenCalledWith(
      expect.objectContaining({ prompt: "warm synth pop", lyrics: "[verse]\nstars", seed: null }),
      expect.any(AbortSignal),
    );
    fireEvent.click(screen.getByRole("button", { name: "Render this score" }));
    expect(onRender).toHaveBeenCalledWith({ ...req, score: SCORE, seed: 777 });
  });

  it("drops a sketch once the style changes under it", async () => {
    vi.spyOn(api, "sketchMusic").mockResolvedValue({
      score: SCORE,
      seed: 1,
      bpm: null,
      keyscale: null,
      timesignature: null,
    });
    const req = { prompt: "pop", durationS: null, model: MUSIC_YUE2_MODEL_ID };
    const { rerender } = render(<SketchPanel request={req} busy={false} onRender={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Sketch the score" }));
    await screen.findByRole("button", { name: "Render this score" });
    rerender(<SketchPanel request={{ ...req, prompt: "rock" }} busy={false} onRender={vi.fn()} />);
    expect(screen.queryByRole("button", { name: "Render this score" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sketch the score" })).toBeInTheDocument();
  });
});
