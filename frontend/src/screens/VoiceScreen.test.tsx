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

let update: ReturnType<typeof vi.fn>;

function setUp(s: AppSettings, voices = ["kokoro-af_heart", "qwen3-ryan", "qwen3-npu-ryan"]) {
  vi.spyOn(api, "getSettings").mockResolvedValue(s);
  update = vi.fn().mockResolvedValue({});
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
  it("says who reads to you and lists your voices beside the built-in ones", async () => {
    setUp(settings());
    render(<VoiceScreen />);
    expect(await screen.findByText("Grandpa storyteller", { selector: ".vo-big" })).toBeVisible();
    expect(screen.getByText("Qwen3 · graphics chip")).toBeInTheDocument();
    expect(
      await screen.findByRole("button", { name: "Grandpa storyteller, reading to you" }),
    ).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: /^Use Ryan/ })).toBeInTheDocument();
    expect(screen.getByText("1.25× · pitch -2")).toBeInTheDocument();
  });

  it("a tap on a voice reads in it, on the chip Qwen3 is on", async () => {
    setUp(settings({ brain_answer_voice: GRANDPA.voice_npu }));
    render(<VoiceScreen />);
    expect(await screen.findByText("Qwen3 · AI chip")).toBeInTheDocument();
    const tts = vi.spyOn(api, "brainTts").mockReturnValue(new Promise(() => {}));
    fireEvent.click(await screen.findByRole("button", { name: "Hear Ryan" }));
    expect(tts.mock.calls[0]?.[0]).toBe("qwen3-npu-ryan");
    fireEvent.click(screen.getByRole("button", { name: /^Use Ryan/ }));
    expect(update).toHaveBeenCalledWith({ brain_answer_voice: "qwen3-npu-ryan" });
  });

  it("with the phone's voice reading, a tap moves read-aloud back to the box", async () => {
    setUp(settings({ brain_read_aloud_engine: "native", brain_answer_voice: "kokoro-af_heart" }));
    render(<VoiceScreen />);
    expect(await screen.findByText("Phone voice")).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: "Use Grandpa storyteller" }));
    expect(update).toHaveBeenCalledWith({
      brain_answer_voice: GRANDPA.voice,
      brain_read_aloud_engine: "piper",
    });
  });

  it("picks a video narrator apart from read-aloud, and blank follows read-aloud", async () => {
    setUp(settings({ video_narrator_voice: "" }));
    render(<VoiceScreen />);
    const pick = await screen.findByLabelText(/Video narrator/);
    await waitFor(() => expect(pick).toBeEnabled());
    expect(pick).toHaveValue("");
    // Every box voice is there, on the graphics chip only, and the owner's own by name.
    const options = within(pick)
      .getAllByRole("option")
      .map((o) => o.getAttribute("value"));
    expect(options).toContain("qwen3-ryan");
    expect(options).not.toContain("qwen3-npu-ryan");
    expect(options).toContain(GRANDPA.voice);
    fireEvent.change(pick, { target: { value: "qwen3-ryan" } });
    expect(update).toHaveBeenCalledWith({ video_narrator_voice: "qwen3-ryan" });
    expect(pick).toHaveValue("qwen3-ryan");
  });

  it("a save the box refuses says so on the card", async () => {
    setUp(settings());
    update.mockRejectedValue(new Error("offline"));
    render(<VoiceScreen />);
    fireEvent.click(await screen.findByRole("button", { name: /^Use Ryan/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't save that");
  });

  it("leaves Read answers aloud to each chat's own Settings", async () => {
    setUp(settings());
    render(<VoiceScreen />);
    expect(await screen.findByRole("button", { name: /^Use Ryan/ })).toBeInTheDocument();
    expect(screen.queryByRole("switch")).toBeNull();
  });

  it("plays a voice reading the sample line at the owner's speed and pitch", async () => {
    setUp(settings());
    const tts = vi.spyOn(api, "brainTts").mockResolvedValue(new Blob(["RIFF"]));
    const play = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("URL", { ...URL, createObjectURL: () => "blob:x", revokeObjectURL: () => {} });
    vi.stubGlobal(
      "Audio",
      vi.fn(() => ({ play, pause: () => {} })),
    );
    const { unmount } = render(<VoiceScreen />);
    fireEvent.click(await screen.findByRole("button", { name: "Hear Ryan" }));
    expect(tts).toHaveBeenCalledWith("qwen3-ryan", SAMPLE_TEXT, undefined, 1.25, undefined, {
      pitch: -2,
      chorus: false,
      robot: false,
    });
    await waitFor(() => expect(play).toHaveBeenCalled());
    expect(screen.getByRole("button", { name: "Stop Ryan" })).toBeInTheDocument();
    tts.mockClear();
    fireEvent.click(screen.getByRole("button", { name: "Stop Ryan" }));
    expect(tts).not.toHaveBeenCalled();
    unmount();
  });

  it("each Add button opens the sheet on its own way in", async () => {
    setUp(settings());
    render(<VoiceScreen />);
    fireEvent.click(await screen.findByRole("button", { name: "Describe" }));
    expect(await screen.findByLabelText("What should it sound like?")).toBeInTheDocument();
  });

  it("hides Describe and Add when the box can't clone", async () => {
    rememberVoiceNames({}, false, false);
    setUp(settings({ brain_answer_voice: "qwen3-ryan" }));
    vi.spyOn(api, "voiceClones").mockResolvedValue([]);
    render(<VoiceScreen />);
    expect(await screen.findByRole("button", { name: /Ryan, reading to you/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Describe" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Record" })).toBeNull();
  });

  it("How it sounds opens every other read-aloud setting", async () => {
    setUp(settings());
    render(<VoiceScreen />);
    fireEvent.click(await screen.findByRole("button", { name: /How it sounds/ }));
    expect(await screen.findByText("Speed and pitch")).toBeInTheDocument();
    expect(screen.getByText("How to say a word")).toBeInTheDocument();
  });
});
