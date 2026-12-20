import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../../api/client";
import { CoderAskContext, type CoderAskState } from "../CoderAskCard";
import { ShareModeContext } from "../shareMode";
import { inSentence, parsePicker } from "./pronunciationCard";
import { ToolView } from "./registry";

vi.mock("../../api/client", async (orig) => {
  const real = await orig<typeof import("../../api/client")>();
  return {
    ...real,
    api: { getSettings: vi.fn(), updateSettings: vi.fn(), brainTts: vi.fn() },
  };
});
const getSettings = api.getSettings as unknown as ReturnType<typeof vi.fn>;
const updateSettings = api.updateSettings as unknown as ReturnType<typeof vi.fn>;
const brainTts = api.brainTts as unknown as ReturnType<typeof vi.fn>;

let lexicon: Record<string, string> = {};
let engine: "piper" | "native" = "piper";

const PICKER = {
  word: "Titusville",
  current: null,
  options: [
    { say: "Tight us ville", hint: "TYT-us-vil" },
    { say: "Tytus vil", hint: "TY-tus-vil" },
    { say: "Tie tuss ville", hint: "" },
  ],
  recommended: 1,
  sentence: "I'm driving to Titusville tomorrow.",
};

function show(
  view: string,
  data: Record<string, unknown>,
  ask: CoderAskState | null = null,
  shared = false,
) {
  return render(
    <ShareModeContext.Provider value={shared}>
      <CoderAskContext.Provider value={ask}>
        <ToolView payload={{ view, surface: "inline", data, refs: [] }} />
      </CoderAskContext.Provider>
    </ShareModeContext.Provider>,
  );
}

beforeEach(() => {
  lexicon = {};
  engine = "piper";
  getSettings.mockReset().mockImplementation(async () => ({
    brain_read_aloud_engine: engine,
    brain_answer_voice: "kokoro-am_adam",
    brain_answer_speed: 1.1,
    brain_answer_pitch: 0,
    brain_answer_chorus: false,
    brain_answer_robot: true,
    pronunciation_lexicon: { ...lexicon },
  }));
  updateSettings.mockReset().mockImplementation(async (patch) => {
    lexicon = { ...(patch.pronunciation_lexicon as Record<string, string>) };
    return { pronunciation_lexicon: { ...lexicon } };
  });
  brainTts.mockReset().mockResolvedValue(new Blob(["wav"], { type: "audio/wav" }));
  vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  Object.defineProperty(URL, "createObjectURL", { configurable: true, value: () => "blob:x" });
  Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: () => {} });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("pronunciation_picker", () => {
  it("lists today's way and each option, the agent's pick marked", async () => {
    const { container } = show("pronunciation_picker", PICKER);
    expect(screen.getByText("How should I say “Titusville”?")).toBeTruthy();
    expect(screen.getByText("how I say it today")).toBeTruthy();
    expect(screen.getByText("Tight us ville")).toBeTruthy();
    expect(screen.getByText("TY-tus-vil")).toBeTruthy();
    expect(container.querySelector(".tv-pron-row.best")?.textContent).toContain("Tytus vil");
    await waitFor(() =>
      expect(
        (screen.getByRole("button", { name: "Use B: Tytus vil" }) as HTMLButtonElement).disabled,
      ).toBe(false),
    );
  });

  it("plays an option in the owner's box voice, and in the agent's sentence", async () => {
    show("pronunciation_picker", PICKER);
    const play = screen.getByRole("button", { name: "Play B: Tytus vil" }) as HTMLButtonElement;
    await waitFor(() => expect(play.disabled).toBe(false));
    await act(async () => fireEvent.click(play));
    expect(brainTts).toHaveBeenCalledWith(
      "kokoro-am_adam",
      "Tytus vil",
      undefined,
      1.1,
      undefined,
      {
        pitch: 0,
        chorus: false,
        robot: true,
      },
    );
    await act(async () =>
      fireEvent.click(screen.getByRole("button", { name: "Play B in a sentence" })),
    );
    expect(brainTts.mock.calls.at(-1)?.[1]).toBe("I'm driving to Tytus vil tomorrow.");
  });

  it("Use saves the pick and the card becomes a receipt; Undo puts it back", async () => {
    lexicon = { Ybor: "Ee bore" };
    show("pronunciation_picker", PICKER);
    const use = screen.getByRole("button", { name: "Use B: Tytus vil" }) as HTMLButtonElement;
    await waitFor(() => expect(use.disabled).toBe(false));
    await act(async () => fireEvent.click(use));
    expect(updateSettings).toHaveBeenCalledWith({
      pronunciation_lexicon: { Ybor: "Ee bore", Titusville: "Tytus vil" },
    });
    expect(await screen.findByText("Saved")).toBeTruthy();
    expect(screen.getByText("picked B")).toBeTruthy();
    expect(screen.getByText("Video narration")).toBeTruthy();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Undo" })));
    expect(lexicon).toEqual({ Ybor: "Ee bore" });
    expect(await screen.findByText("How should I say “Titusville”?")).toBeTruthy();
  });

  it("saves what the owner typed", async () => {
    show("pronunciation_picker", PICKER);
    fireEvent.change(screen.getByLabelText("Type how it sounds"), {
      target: { value: "  Tightus vil " },
    });
    const use = screen.getByRole("button", { name: "Use what you typed" }) as HTMLButtonElement;
    await waitFor(() => expect(use.disabled).toBe(false));
    await act(async () => fireEvent.click(use));
    expect(lexicon).toEqual({ Titusville: "Tightus vil" });
  });

  it("opens as a receipt when the list already holds one of its options", async () => {
    lexicon = { titusville: "Tie tuss ville" };
    show("pronunciation_picker", PICKER);
    expect(await screen.findByText("picked C")).toBeTruthy();
  });

  it("stays a picker when today's saving is one of its options", async () => {
    lexicon = { Titusville: "Tytus vil" };
    show("pronunciation_picker", { ...PICKER, current: "Tytus vil" });
    const use = screen.getByRole("button", { name: "Use A: Tight us ville" }) as HTMLButtonElement;
    await waitFor(() => expect(use.disabled).toBe(false));
    expect(screen.queryByText("Saved")).toBeNull();
    await act(async () => fireEvent.click(use));
    expect(await screen.findByText("picked A")).toBeTruthy();
  });

  it("drops a sample the owner stopped while the box was still rendering it", async () => {
    let land: (b: Blob) => void = () => {};
    brainTts.mockImplementation(
      () =>
        new Promise<Blob>((r) => {
          land = r;
        }),
    );
    const play = vi.spyOn(HTMLMediaElement.prototype, "play");
    show("pronunciation_picker", PICKER);
    const b = screen.getByRole("button", { name: "Play B: Tytus vil" }) as HTMLButtonElement;
    await waitFor(() => expect(b.disabled).toBe(false));
    fireEvent.click(b);
    fireEvent.click(screen.getByRole("button", { name: "Stop B: Tytus vil" }));
    await act(async () => land(new Blob(["wav"])));
    expect(play).not.toHaveBeenCalled();
  });

  it("offers the next round only while its turn is the chat's last", async () => {
    const send = vi.fn();
    show("pronunciation_picker", PICKER, { live: true, answer: undefined, send });
    fireEvent.click(screen.getByRole("button", { name: "More like B" }));
    // A fixed sentence: none of the model's text goes out as the owner's words.
    expect(send).toHaveBeenCalledWith("More like option B.");
    fireEvent.click(screen.getByRole("button", { name: "None of these" }));
    expect(send.mock.calls.at(-1)?.[0]).toContain("None of these");
    cleanup();
    show("pronunciation_picker", PICKER, { live: true, answer: "ok", send });
    expect(screen.queryByRole("button", { name: "More like B" })).toBeNull();
  });

  it("speaks on the phone's own voice, respelled, when read-aloud is Native", async () => {
    engine = "native";
    lexicon = { Titusville: "Titus ville" };
    const synth = { speak: vi.fn(), cancel: vi.fn() };
    Object.defineProperty(window, "speechSynthesis", { configurable: true, value: synth });
    Object.defineProperty(window, "SpeechSynthesisUtterance", {
      configurable: true,
      value: class {
        text: string;
        constructor(t: string) {
          this.text = t;
        }
      },
    });
    show("pronunciation_picker", { ...PICKER, current: "Titus ville" });
    const now = screen.getByRole("button", { name: "Play Titusville as it is said today" });
    await waitFor(() => expect((now as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(now);
    expect(synth.speak.mock.calls[0]?.[0].text).toBe("Titus ville");
    expect(brainTts).not.toHaveBeenCalled();
  });

  it("is withheld on a shared chat", () => {
    show("pronunciation_picker", PICKER, null, true);
    expect(screen.getByText("Pronunciation not included in shared chats")).toBeTruthy();
    expect(getSettings).not.toHaveBeenCalled();
  });
});

describe("pronunciation_saved", () => {
  it("shows the receipt with Undo back to the old respelling", async () => {
    lexicon = { Titusville: "Tytus vil" };
    show("pronunciation_saved", {
      word: "Titusville",
      say: "Tytus vil",
      previous: "Tight us ville",
    });
    expect(await screen.findByText("was Tight us ville")).toBeTruthy();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Undo" })));
    expect(lexicon).toEqual({ Titusville: "Tight us ville" });
    expect(await screen.findByText("Not in use")).toBeTruthy();
    expect(screen.getByText("now said as Tight us ville")).toBeTruthy();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Use again" })));
    expect(lexicon).toEqual({ Titusville: "Tytus vil" });
  });
});

describe("pronunciation_removed", () => {
  it("puts a forgotten word back", async () => {
    lexicon = { Ybor: "Ee bore" };
    show("pronunciation_removed", { word: "Titusville", previous: "Tytus vil" });
    const put = (await screen.findByRole("button", { name: "Put back" })) as HTMLButtonElement;
    await waitFor(() => expect(put.disabled).toBe(false));
    await act(async () => fireEvent.click(put));
    expect(lexicon).toEqual({ Ybor: "Ee bore", Titusville: "Tytus vil" });
    expect(await screen.findByText("back in use")).toBeTruthy();
  });

  it("doesn't offer to overwrite a word saved again since", async () => {
    lexicon = { Titusville: "Tightus vil" };
    show("pronunciation_removed", { word: "Titusville", previous: "Tytus vil" });
    expect(await screen.findByText("now said as Tightus vil")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Put back" })).toBeNull();
  });
});

describe("phone voice on close", () => {
  function stubSynth() {
    const utts: { onend?: () => void }[] = [];
    const synth = { speak: vi.fn((u) => utts.push(u)), cancel: vi.fn() };
    Object.defineProperty(window, "speechSynthesis", { configurable: true, value: synth });
    Object.defineProperty(window, "SpeechSynthesisUtterance", {
      configurable: true,
      value: class {
        text: string;
        constructor(t: string) {
          this.text = t;
        }
      },
    });
    return { synth, utts };
  }

  it("stops its own sample on close, but not speech after it finished", async () => {
    engine = "native";
    const { synth, utts } = stubSynth();
    const first = show("pronunciation_picker", PICKER);
    const play = screen.getByRole("button", { name: "Play B: Tytus vil" }) as HTMLButtonElement;
    await waitFor(() => expect(play.disabled).toBe(false));
    fireEvent.click(play);
    const before = synth.cancel.mock.calls.length;
    first.unmount();
    expect(synth.cancel.mock.calls.length).toBe(before + 1);

    show("pronunciation_picker", PICKER);
    const again = screen.getByRole("button", { name: "Play B: Tytus vil" }) as HTMLButtonElement;
    await waitFor(() => expect(again.disabled).toBe(false));
    fireEvent.click(again);
    act(() => utts.at(-1)?.onend?.());
    const after = synth.cancel.mock.calls.length;
    cleanup();
    expect(synth.cancel.mock.calls.length).toBe(after);
  });
});

describe("parsing", () => {
  it("drops a picker with no word or options", () => {
    expect(parsePicker({ word: "", options: PICKER.options })).toBeNull();
    expect(parsePicker({ word: "x", options: [] })).toBeNull();
    expect(parsePicker({ ...PICKER, recommended: 9 })?.recommended).toBe(-1);
  });

  it("only offers a sentence that holds the word", () => {
    expect(inSentence("Go to titusville.", "Titusville", "Tytus vil")).toBe("Go to Tytus vil.");
    expect(inSentence("Go home.", "Titusville", "Tytus vil")).toBe("");
    expect(inSentence("", "Titusville", "Tytus vil")).toBe("");
  });
});
