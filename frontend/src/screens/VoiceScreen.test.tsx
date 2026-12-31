import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { type AppSettings, type VoiceClone, api } from "../api/client";
import { rememberVoiceNames } from "../voices";
import { SAMPLE_TEXT, VoiceScreen } from "./VoiceScreen";

const ID = "0b7e1f4a-3c2d-4e5f-8a9b-1c2d3e4f5a6b";
const GRANDPA: VoiceClone = {
  id: ID,
  name: "Grandpa storyteller",
  transcript: "Well now.",
  seconds: 20,
  created_at: "2026-12-30T12:00:00Z",
  voice: `qwen3-clone-${ID}`,
  voice_npu: `qwen3-npu-clone-${ID}`,
};

function settings(over: Partial<AppSettings> = {}): AppSettings {
  return {
    brain_llm_stream: false,
    brain_read_aloud: true,
    brain_answer_voice: GRANDPA.voice,
    brain_read_aloud_engine: "piper",
    brain_answer_speed: 1.25,
    brain_answer_pitch: -2,
    brain_answer_chorus: false,
    brain_answer_robot: false,
    pronunciation_lexicon: {},
    ...over,
  } as AppSettings;
}

const SOUND = { speed: 1, pitch: -2, chorus: true, robot: false };

let update: ReturnType<typeof vi.fn>;

/** The voice picker open over the card. */
const picker = (name: string) => within(screen.getByRole("dialog", { name }));

function setUp(s: AppSettings, voices = ["kokoro-af_heart", "qwen3-ryan", "qwen3-npu-ryan"]) {
  vi.spyOn(api, "getSettings").mockResolvedValue(s);
  update = vi.fn().mockResolvedValue(s);
  vi.spyOn(api, "updateSettings").mockImplementation(update);
  vi.spyOn(api, "brainVoices").mockResolvedValue([...voices, GRANDPA.voice, GRANDPA.voice_npu]);
  vi.spyOn(api, "brainTtsHealth").mockResolvedValue({
    kokoro_available: true,
    g2p: "misaki",
    lexicon_entries: 0,
    voice_count: 3,
  } as Awaited<ReturnType<typeof api.brainTtsHealth>>);
  vi.spyOn(api, "voiceClones").mockResolvedValue([GRANDPA]);
}

beforeEach(() => {
  rememberVoiceNames({ [GRANDPA.voice]: GRANDPA.name }, true, true);
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  rememberVoiceNames({}, false, false);
});

describe("VoiceScreen", () => {
  it("is its own scroller, so a phone reaches the voices below the deck", async () => {
    setUp(settings());
    const { container } = render(<VoiceScreen />);
    await screen.findByText("Grandpa storyteller", { selector: ".vo-big" });
    // The shell clips each card at the screen's height; screen-body is what scrolls it.
    expect(container.firstElementChild).toHaveClass("screen-body");
  });

  it("puts the voice reading to you on the deck, with its own sound", async () => {
    setUp(settings({ voice_sounds: { [GRANDPA.voice]: SOUND } }));
    render(<VoiceScreen />);
    expect(await screen.findByText("Grandpa storyteller", { selector: ".vo-big" })).toBeVisible();
    // Qwen3 sets its own pace, so the player names only its pitch and effects.
    expect(screen.getByText("pitch −2 · Chorus", { selector: ".vo-player .vo-sub" })).toBeVisible();
    expect(
      screen.getByRole("button", { name: "Reading to you: Grandpa storyteller" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Video narrator: Grandpa storyteller, same as reading" }),
    ).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Shape Grandpa storyteller's sound" }));
    expect(screen.getByText("Your voice · Qwen3")).toBeInTheDocument();
    // Who a voice speaks for is picked from the roles, not in its sound.
    expect(screen.queryByText(/Use Grandpa storyteller for/)).toBeNull();
  });

  it("a role opens a picker; a voice saved on the NPU, and what replaces it, speak on the GPU", async () => {
    setUp(settings({ brain_answer_voice: GRANDPA.voice_npu }));
    render(<VoiceScreen />);
    fireEvent.click(
      await screen.findByRole("button", { name: "Reading to you: Grandpa storyteller" }),
    );
    const list = picker("Reading to you");
    expect(
      list.getByRole("button", { name: /^Grandpa storyteller,/, pressed: true }),
    ).toBeVisible();
    const tts = vi.spyOn(api, "brainTts").mockReturnValue(new Promise(() => {}));
    fireEvent.click(list.getByRole("button", { name: "Hear Ryan" }));
    expect(tts.mock.calls[0]?.[0]).toBe("qwen3-ryan");
    expect(tts.mock.calls[0]?.[1]).toBe(SAMPLE_TEXT);
    // The box still lists "qwen3-npu-ryan" here; the NPU is not offered, so Ryan is one pad.
    fireEvent.click(list.getByRole("button", { name: /^Ryan,/ }));
    expect(update).toHaveBeenCalledWith({ brain_answer_voice: "qwen3-ryan" });
    expect(screen.queryByRole("dialog", { name: "Reading to you" })).toBeNull();
  });

  it("picking a box voice over the phone's brings the box back", async () => {
    setUp(settings({ brain_read_aloud_engine: "native", brain_answer_voice: "kokoro-af_heart" }));
    render(<VoiceScreen />);
    fireEvent.click(await screen.findByRole("button", { name: "Reading to you: Phone voice" }));
    const list = picker("Reading to you");
    expect(list.getByRole("button", { name: /^Phone voice,/, pressed: true })).toBeVisible();
    expect(list.queryByRole("button", { name: "Hear Phone voice" })).toBeNull();
    fireEvent.click(list.getByRole("button", { name: /^Grandpa storyteller,/ }));
    expect(update).toHaveBeenCalledWith({
      brain_answer_voice: GRANDPA.voice,
      brain_read_aloud_engine: "piper",
    });
  });

  it("picks the video narrator, and Same as reading follows read-aloud again", async () => {
    setUp(settings({ video_narrator_voice: "" }));
    render(<VoiceScreen />);
    expect(await screen.findByText("Tells a video's story · same as reading")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^Video narrator:/ }));
    const list = picker("Video narrator");
    expect(
      list.getByRole("button", { name: /^Same as reading to you,/, pressed: true }),
    ).toBeVisible();
    // The phone can't narrate, so it is no choice here.
    expect(list.queryByRole("button", { name: /^Phone voice,/ })).toBeNull();
    fireEvent.click(list.getByRole("button", { name: /^Ryan,/ }));
    expect(update).toHaveBeenCalledWith({ video_narrator_voice: "qwen3-ryan" });
    fireEvent.click(await screen.findByRole("button", { name: "Video narrator: Ryan" }));
    fireEvent.click(
      picker("Video narrator").getByRole("button", { name: /^Same as reading to you,/ }),
    );
    expect(update).toHaveBeenCalledWith({ video_narrator_voice: "" });
  });
  it("shapes the deck voice's own sound and saves it with that voice", async () => {
    setUp(settings({ brain_answer_voice: "qwen3-ryan" }));
    render(<VoiceScreen />);
    fireEvent.click(await screen.findByRole("button", { name: /^Heart,/ }));
    fireEvent.click(screen.getByRole("button", { name: "Robot" }));
    expect(update).toHaveBeenCalledWith({
      voice_sounds: { "kokoro-af_heart": { speed: 1, pitch: 0, chorus: false, robot: true } },
    });
    expect(screen.getByRole("button", { name: "Robot" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "Reset to default" }));
    // One save at a time: the reset goes once the first answers.
    await waitFor(() =>
      expect(update).toHaveBeenCalledWith({ voice_sounds: { "kokoro-af_heart": null } }),
    );
  });

  it("a Qwen3 voice on the deck takes no speed, and says why", async () => {
    setUp(settings({ brain_answer_voice: "qwen3-ryan" }));
    render(<VoiceScreen />);
    fireEvent.click(await screen.findByRole("button", { name: "Shape Ryan's sound" }));
    expect(screen.getByText(/Qwen3 voices don't take a speed/)).toBeInTheDocument();
    expect(screen.getByRole("slider", { name: "Speed" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "AI chip" })).toBeNull();
  });

  it("a save the box refuses says so", async () => {
    setUp(settings());
    update.mockRejectedValue(new Error("offline"));
    render(<VoiceScreen />);
    fireEvent.click(
      await screen.findByRole("button", { name: "Reading to you: Grandpa storyteller" }),
    );
    fireEvent.click(picker("Reading to you").getByRole("button", { name: /^Ryan,/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't save that");
  });

  it("a card that picks its own voice opens from the lineup", async () => {
    setUp(settings());
    const onOpen = vi.fn();
    render(<VoiceScreen onOpen={onOpen} />);
    fireEvent.click(await screen.findByRole("button", { name: /^Puppets/ }));
    expect(onOpen).toHaveBeenCalledWith("puppets");
  });

  it("tries a voice on words of the owner's own, here and in the picker", async () => {
    setUp(settings({ brain_answer_voice: "kokoro-af_heart" }));
    const tts = vi.spyOn(api, "brainTts").mockReturnValue(new Promise(() => {}));
    render(<VoiceScreen />);
    fireEvent.click(await screen.findByRole("button", { name: "Shape Heart's sound" }));
    fireEvent.change(screen.getByRole("textbox", { name: "What it says" }), {
      target: { value: "Dinner is at six." },
    });
    fireEvent.click(screen.getByRole("button", { name: "Hear Heart" }));
    expect(tts.mock.calls[0]?.[1]).toBe("Dinner is at six.");
    fireEvent.click(screen.getByRole("button", { name: "Sample line" }));
    expect(screen.getByRole("textbox", { name: "What it says" })).toHaveValue(SAMPLE_TEXT);
    fireEvent.change(screen.getByRole("textbox", { name: "What it says" }), {
      target: { value: "Dinner is at six." },
    });
    fireEvent.keyDown(window, { key: "Escape" });
    fireEvent.click(screen.getByRole("button", { name: "Reading to you: Heart" }));
    const list = picker("Reading to you");
    // The same words, editable right in the picker.
    expect(list.getByRole("textbox", { name: "What it says" })).toHaveValue("Dinner is at six.");
    fireEvent.change(list.getByRole("textbox", { name: "What it says" }), {
      target: { value: "Bedtime in ten." },
    });
    fireEvent.click(list.getByRole("button", { name: "Hear Ryan" }));
    expect(tts.mock.calls.at(-1)?.[1]).toBe("Bedtime in ten.");
  });

  it("closing the picker stops the sample it was playing", async () => {
    setUp(settings({ brain_answer_voice: "kokoro-af_heart" }));
    vi.spyOn(api, "brainTts").mockResolvedValue(new Blob(["RIFF"]));
    const pause = vi.fn();
    vi.stubGlobal("URL", { ...URL, createObjectURL: () => "blob:x", revokeObjectURL: () => {} });
    vi.stubGlobal(
      "Audio",
      vi.fn(() => ({ play: vi.fn().mockResolvedValue(undefined), pause })),
    );
    render(<VoiceScreen />);
    fireEvent.click(await screen.findByRole("button", { name: "Reading to you: Heart" }));
    fireEvent.click(picker("Reading to you").getByRole("button", { name: "Hear Ryan" }));
    await screen.findByRole("button", { name: "Stop Ryan" });
    fireEvent.keyDown(window, { key: "Escape" });
    expect(pause).toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Hear Heart" })).toBeInTheDocument();
  });
  it("with the phone reading, the narrator row names the box voice that narrates", async () => {
    setUp(settings({ brain_read_aloud_engine: "native", brain_answer_voice: "kokoro-af_heart" }));
    render(<VoiceScreen />);
    expect(
      await screen.findByRole("button", { name: "Video narrator: Heart, same as reading" }),
    ).toBeEnabled();
    expect(screen.getByRole("button", { name: "Reading to you: Phone voice" })).toBeEnabled();
  });

  it("the roles name no voice until the box answers", async () => {
    setUp(settings());
    vi.spyOn(api, "getSettings").mockReturnValue(new Promise(() => {}));
    render(<VoiceScreen />);
    expect(await screen.findByRole("button", { name: "Reading to you" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Video narrator" })).toBeDisabled();
  });

  it("leaves Read answers aloud to each chat's own Settings", async () => {
    setUp(settings());
    render(<VoiceScreen />);
    expect(await screen.findByRole("button", { name: /^Ryan,/ })).toBeInTheDocument();
    expect(screen.queryByRole("switch")).toBeNull();
  });

  it("plays the deck voice reading the sample line with that voice's own sound", async () => {
    setUp(
      settings({
        brain_answer_voice: "kokoro-af_heart",
        voice_sounds: { "kokoro-af_heart": { speed: 1.1, pitch: 3, chorus: false, robot: true } },
      }),
    );
    const tts = vi.spyOn(api, "brainTts").mockResolvedValue(new Blob(["RIFF"]));
    const play = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("URL", { ...URL, createObjectURL: () => "blob:x", revokeObjectURL: () => {} });
    vi.stubGlobal(
      "Audio",
      vi.fn(() => ({ play, pause: () => {} })),
    );
    const { unmount } = render(<VoiceScreen />);
    fireEvent.click(await screen.findByRole("button", { name: "Hear Heart" }));
    expect(tts).toHaveBeenCalledWith("kokoro-af_heart", SAMPLE_TEXT, undefined, 1.1, undefined, {
      pitch: 3,
      chorus: false,
      robot: true,
    });
    await waitFor(() => expect(play).toHaveBeenCalled());
    tts.mockClear();
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(tts).not.toHaveBeenCalled();
    unmount();
  });

  it("Make a voice opens each way in", async () => {
    setUp(settings());
    render(<VoiceScreen />);
    fireEvent.click(await screen.findByRole("button", { name: /Make a voice/ }));
    fireEvent.click(screen.getByRole("button", { name: "Describe" }));
    expect(await screen.findByLabelText("What should it sound like?")).toBeInTheDocument();
  });

  it("hides Make a voice when the box can't clone", async () => {
    rememberVoiceNames({}, false, false);
    setUp(settings({ brain_answer_voice: "qwen3-ryan" }));
    vi.spyOn(api, "voiceClones").mockResolvedValue([]);
    render(<VoiceScreen />);
    expect(await screen.findByText("Ryan", { selector: ".vo-big" })).toBeVisible();
    expect(screen.queryByRole("button", { name: /Make a voice/ })).toBeNull();
  });

  it("keeps how to say a word for every voice on the same screen", async () => {
    setUp(settings({ pronunciation_lexicon: { GIF: "jiff" } }));
    render(<VoiceScreen />);
    expect(await screen.findByText("GIF")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add a pronunciation" })).toBeInTheDocument();
  });
});

describe("VoiceScreen saves", () => {
  it("a slider's save that answers mid-drag never snaps the voice back", async () => {
    setUp(settings({ brain_answer_voice: "kokoro-af_heart" }));
    let answer: (s: AppSettings) => void = () => {};
    update.mockImplementation(
      () =>
        new Promise<AppSettings>((r) => {
          answer = r;
        }),
    );
    render(<VoiceScreen />);
    fireEvent.click(await screen.findByRole("button", { name: "Shape Heart's sound" }));
    fireEvent.click(screen.getByRole("button", { name: "Robot" }));
    const pitch = screen.getByRole("slider", { name: "Pitch" });
    fireEvent.input(pitch, { target: { value: "4" } });
    // The Robot save answers with the box's older pitch while the drag is still going.
    answer(settings({ voice_sounds: { "kokoro-af_heart": { ...SOUND, pitch: 0, robot: true } } }));
    await waitFor(() => expect(screen.getByText("+4 semitones")).toBeInTheDocument());
  });
});
