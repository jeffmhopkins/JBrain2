import { describe, expect, it } from "vitest";
import { isQwenVoice, voiceLabel } from "./voices";

describe("voiceLabel", () => {
  it("names a Kokoro voice by its accent", () => {
    expect(voiceLabel("kokoro-af_heart")).toBe("Heart · American F");
    expect(voiceLabel("kokoro-narrator")).toBe("Kokoro · Narrator");
  });

  it("names a Qwen3 voice by its native language and its device", () => {
    expect(voiceLabel("qwen3-ryan")).toBe("Ryan · English · GPU");
    expect(voiceLabel("qwen3-npu-uncle_fu")).toBe("Uncle Fu · Chinese · NPU");
    expect(voiceLabel("qwen3-ono_anna")).toBe("Ono Anna · Japanese · GPU");
    expect(isQwenVoice("qwen3-npu-sohee")).toBe(true);
    expect(isQwenVoice("kokoro-af_heart")).toBe(false);
  });
});
