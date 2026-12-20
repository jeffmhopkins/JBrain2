import { beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { applyPronunciation, savedKey, setPronunciation } from "./pronounce";
import { onReadAloudSettings } from "./readAloudBus";

vi.mock("../api/client", () => ({
  api: { getSettings: vi.fn(), updateSettings: vi.fn() },
}));
const getSettings = api.getSettings as unknown as ReturnType<typeof vi.fn>;
const updateSettings = api.updateSettings as unknown as ReturnType<typeof vi.fn>;

describe("applyPronunciation", () => {
  it("respells whole words in any case and leaves the rest", () => {
    const lex = { Titusville: "Tytus vil" };
    expect(applyPronunciation("TITUSVILLE, then titusville.", lex)).toBe(
      "Tytus vil, then Tytus vil.",
    );
    expect(applyPronunciation("Titusvilles", lex)).toBe("Titusvilles");
    expect(applyPronunciation("nothing here", {})).toBe("nothing here");
  });

  it("takes the longest name first, as the box does", () => {
    const lex = { Merritt: "Mair it", "Merritt Island": "Mair it Eye land" };
    expect(applyPronunciation("Merritt Island and Merritt", lex)).toBe(
      "Mair it Eye land and Mair it",
    );
  });

  it("treats a word's regex characters as plain text", () => {
    expect(applyPronunciation("U.S.A or USA", { "U.S.A": "you ess ay" })).toBe("you ess ay or USA");
    expect(applyPronunciation("C++ and C", { "C++": "see plus plus" })).toBe("see plus plus and C");
  });

  it("matches accented words as the box does", () => {
    const lex = { Zoë: "Zo ee", Évry: "Ev ree" };
    expect(applyPronunciation("zoë went to Évry, not Zoëville", lex)).toBe(
      "Zo ee went to Ev ree, not Zoëville",
    );
  });
});

describe("setPronunciation", () => {
  beforeEach(() => {
    getSettings.mockReset();
    updateSettings.mockReset().mockImplementation(async (patch) => patch);
  });

  it("replaces the word in its saved spelling and announces the new list", async () => {
    getSettings.mockResolvedValue({
      pronunciation_lexicon: { Titusville: "Tight us ville", Ybor: "Ee bore" },
    });
    const heard: unknown[] = [];
    const off = onReadAloudSettings((p) => heard.push(p.pronunciation_lexicon));
    const out = await setPronunciation("titusville", "Tytus vil");
    off();
    expect(updateSettings).toHaveBeenCalledWith({
      pronunciation_lexicon: { Ybor: "Ee bore", Titusville: "Tytus vil" },
    });
    expect(out).toEqual({ Ybor: "Ee bore", Titusville: "Tytus vil" });
    expect(heard).toEqual([out]);
  });

  it("drops the word for null", async () => {
    getSettings.mockResolvedValue({ pronunciation_lexicon: { Titusville: "Tytus vil" } });
    await setPronunciation("Titusville", null);
    expect(updateSettings).toHaveBeenCalledWith({ pronunciation_lexicon: {} });
  });

  it("finds a saved word in any case", () => {
    expect(savedKey({ Titusville: "x" }, "TITUSVILLE")).toBe("Titusville");
    expect(savedKey({ Titusville: "x" }, "Orlando")).toBeUndefined();
  });
});
