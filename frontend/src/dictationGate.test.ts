import { afterEach, describe, expect, it, vi } from "vitest";
import { getDictationGate, initDictationGate, setDictationGate } from "./dictationGate";

afterEach(() => {
  localStorage.clear();
  window.__jbrainKeyboard = undefined;
});

describe("dictation gate setting", () => {
  it("is medium until picked, and ignores a stored value it doesn't know", () => {
    expect(getDictationGate()).toBe("medium");
    localStorage.setItem("jbrain.dictationGate", "loud");
    expect(getDictationGate()).toBe("medium");
  });

  it("keeps a pick on this phone", () => {
    setDictationGate("high");
    expect(getDictationGate()).toBe("high");
  });

  it("hands each pick, and the kept one at start, to the phone app's keyboard", () => {
    const gate = vi.fn();
    window.__jbrainKeyboard = { open: () => {}, gate };
    setDictationGate("low");
    expect(gate).toHaveBeenLastCalledWith("low");
    gate.mockClear();
    initDictationGate();
    expect(gate).toHaveBeenCalledWith("low");
  });

  it("works with no app, and with an app older than the setting", () => {
    expect(() => setDictationGate("high")).not.toThrow();
    window.__jbrainKeyboard = { open: () => {} };
    expect(() => initDictationGate()).not.toThrow();
  });
});
