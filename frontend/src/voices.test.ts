import { describe, expect, it } from "vitest";
import { isCloneVoice, isQwenVoice, onChip, rememberVoiceNames, voiceLabel } from "./voices";

describe("voiceLabel", () => {
  it("names a Kokoro voice by its accent", () => {
    expect(voiceLabel("kokoro-af_heart")).toBe("Heart · American F");
    expect(voiceLabel("kokoro-narrator")).toBe("Kokoro · Narrator");
  });

  it("names a Qwen3 voice by its native language", () => {
    expect(voiceLabel("qwen3-ryan")).toBe("Ryan · English");
    // Saved while the NPU was offered: it speaks, and reads, as its GPU twin.
    expect(voiceLabel("qwen3-npu-uncle_fu")).toBe("Uncle Fu · Chinese");
    expect(voiceLabel("qwen3-ono_anna")).toBe("Ono Anna · Japanese");
    expect(isQwenVoice("qwen3-npu-sohee")).toBe(true);
    expect(isQwenVoice("kokoro-af_heart")).toBe(false);
  });
});

describe("cloned voices", () => {
  const id = "0b7e1f4a-3c2d-4e5f-8a9b-1c2d3e4f5a6b";

  it("are Qwen3 voices named by the owner", () => {
    expect(isCloneVoice(`qwen3-clone-${id}`)).toBe(true);
    expect(isCloneVoice(`qwen3-npu-clone-${id}`)).toBe(true);
    expect(isCloneVoice("qwen3-ryan")).toBe(false);
    expect(isQwenVoice(`qwen3-clone-${id}`)).toBe(true);
    expect(voiceLabel(`qwen3-clone-${id}`)).toBe("Your voice");
    // The box names only the GPU id now; a clone saved on the NPU takes the same name.
    rememberVoiceNames({ [`qwen3-clone-${id}`]: "Dad" });
    expect(voiceLabel(`qwen3-npu-clone-${id}`)).toBe("Dad");
  });

  it("move between the chips and leave a Kokoro voice alone", () => {
    expect(onChip("qwen3-ryan", true)).toBe("qwen3-npu-ryan");
    expect(onChip("qwen3-npu-ryan", false)).toBe("qwen3-ryan");
    expect(onChip("qwen3-npu-ryan", true)).toBe("qwen3-npu-ryan");
    expect(onChip(`qwen3-clone-${id}`, true)).toBe(`qwen3-npu-clone-${id}`);
    expect(onChip("kokoro-af_heart", true)).toBe("kokoro-af_heart");
  });
});
