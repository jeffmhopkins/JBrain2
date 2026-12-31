import { afterEach, describe, expect, it, vi } from "vitest";
import { type AppSettings, api } from "./api/client";
import { sample } from "./rpg/VoicesSheet";
import { DEFAULT_SOUND, forgetVoiceSounds, loadVoiceSounds, soundOf } from "./voiceSounds";

const RYAN = { speed: 1.2, pitch: 10, chorus: false, robot: true };

function withSounds() {
  return vi
    .spyOn(api, "getSettings")
    .mockResolvedValue({ voice_sounds: { "qwen3-ryan": RYAN } } as unknown as AppSettings);
}

afterEach(() => {
  vi.restoreAllMocks();
  forgetVoiceSounds();
});

describe("a voice's own sound outside the Voice screen", () => {
  it("is one sound on either chip, and the default for a voice with none", async () => {
    withSounds();
    const sounds = await loadVoiceSounds();
    expect(soundOf(sounds, "qwen3-npu-ryan")).toEqual(RYAN);
    expect(soundOf(sounds, "kokoro-af_heart")).toEqual(DEFAULT_SOUND);
  });

  it("is read once for a burst of samples, and a failed read is no sound", async () => {
    const read = withSounds();
    await loadVoiceSounds();
    await loadVoiceSounds();
    expect(read).toHaveBeenCalledTimes(1);
    forgetVoiceSounds();
    read.mockRejectedValue(new Error("offline"));
    expect(await loadVoiceSounds()).toEqual({});
  });

  it("a table sample stacks the game's pitch on the voice's, held to the box's range", async () => {
    withSounds();
    const tts = vi.spyOn(api, "brainTts").mockRejectedValue(new Error("no box"));
    await sample("qwen3-ryan", "Hi.", 4);
    expect(tts).toHaveBeenCalledWith("qwen3-ryan", "Hi.", undefined, 1.2, undefined, {
      pitch: 12,
      chorus: false,
      robot: true,
    });
    // The game's own speed wins over the voice's.
    await sample("qwen3-ryan", "Hi.", -30, 0.8);
    expect(tts).toHaveBeenLastCalledWith("qwen3-ryan", "Hi.", undefined, 0.8, undefined, {
      pitch: -12,
      chorus: false,
      robot: true,
    });
  });
});
