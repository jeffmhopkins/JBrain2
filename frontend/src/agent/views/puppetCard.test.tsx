import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, type Puppet, api } from "../../api/client";
import { rekey } from "../../puppets/puppet";
import { CoderAskContext, type CoderAskState } from "../CoderAskCard";
import { ToolView } from "./registry";

function rig(key: string): string {
  return [
    `<svg xmlns="http://www.w3.org/2000/svg" id="${key}" viewBox="-260 -250 520 610">`,
    `<defs><clipPath id="${key}-c"><circle r="9"/></clipPath></defs>`,
    `<g id="${key}-head" clip-path="url(#${key}-c)"><circle r="170"/>`,
    `<circle id="${key}-eye-l" r="20"/><circle id="${key}-eye-r" r="20"/>`,
    `<use href="#${key}-eye-l"/><g><rect id="${key}-mouth" x="-50" y="-30"`,
    ` width="100" height="60"/></g></g></svg>`,
  ].join("");
}

function puppet(id: string, name: string, over: Partial<Puppet> = {}): Puppet {
  return {
    id,
    key: id,
    name,
    prompt: "",
    svg: rig(id),
    thumb: rig(`${id}t`),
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
const DRAFT = puppet("5e1f0c2a-0000-4000-8000-000000000001", "Captain Bill", { kept: false });

function show(view: string, data: Record<string, unknown>, ask: CoderAskState | null = null) {
  return render(
    <CoderAskContext.Provider value={ask}>
      <ToolView payload={{ view, surface: "inline", data, refs: [] }} />
    </CoderAskContext.Provider>,
  );
}

beforeEach(() => {
  vi.spyOn(api, "puppets").mockResolvedValue({ puppets: [TOM, SCOUT, DRAFT], voices: [] });
  vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => undefined);
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("rekey", () => {
  it("moves every id and reference to the new key and nothing else", () => {
    const out = rekey(rig("tom"), "tom", "k9");
    expect(out).not.toMatch(/tom/);
    expect(out).toContain('id="k9"');
    expect(out).toContain('clip-path="url(#k9-c)"');
    expect(out).toContain('href="#k9-eye-l"');
  });
});

describe("puppet_cast", () => {
  it("shows the listed puppets, in their order, and a tap switches the stage", async () => {
    show("puppet_cast", { ids: ["scout", "tom"], focus: null });
    expect(await screen.findByText("Scout", { selector: ".pup-name" })).toBeInTheDocument();
    expect([...document.querySelectorAll(".pup-th span")].map((e) => e.textContent)).toEqual([
      "Scout",
      "Tinker Tom",
    ]);
    fireEvent.click(screen.getByText("Tinker Tom", { selector: ".pup-th span" }));
    expect(screen.getByText("Tinker Tom", { selector: ".pup-name" })).toBeInTheDocument();
  });

  it("two cards with Tom on one page never share an id", async () => {
    show("puppet_cast", { ids: ["tom", "scout"], focus: "tom" });
    vi.spyOn(api, "puppet").mockResolvedValue(TOM);
    show("puppet_cast", { ids: ["tom"], focus: "tom" });
    await waitFor(() => expect(document.querySelectorAll(".pup-name")).toHaveLength(2));
    const ids = [...document.querySelectorAll("[id]")].map((e) => e.id);
    expect(ids.length).toBeGreaterThan(10);
    expect(new Set(ids).size).toBe(ids.length);
  });

  it("play has the puppet say its name", async () => {
    const say = vi
      .spyOn(api, "puppetSay")
      .mockResolvedValue({ audio: "UklGRg==", media_type: "audio/wav", duration_s: 1, cues: [] });
    vi.spyOn(api, "puppet").mockResolvedValue(TOM);
    show("puppet_cast", { ids: ["tom"], focus: "tom" });
    fireEvent.click(await screen.findByRole("button", { name: "Hear Tinker Tom" }));
    await waitFor(() => expect(say).toHaveBeenCalledWith("tom", "Hi, I'm Tinker Tom."));
    expect(await screen.findByRole("button", { name: "Stop" })).toBeInTheDocument();
  });

  it("says so when every puppet it listed is gone", async () => {
    vi.spyOn(api, "puppet").mockRejectedValue(new ApiError(404, "no such puppet"));
    show("puppet_cast", { ids: ["5e1f0c2a-0000-4000-8000-00000000dead"] });
    expect(await screen.findByText(/These puppets are gone/)).toBeInTheDocument();
  });
});

describe("puppet_draft", () => {
  it("Try again on a refined drawing asks to start from the same base", async () => {
    vi.spyOn(api, "puppet").mockResolvedValue(DRAFT);
    const send = vi.fn();
    show(
      "puppet_draft",
      { id: DRAFT.id, words: "green beard", start_from: "tom" },
      { live: true, answer: undefined, send },
    );
    fireEvent.click(await screen.findByRole("button", { name: /Try again/ }));
    expect(send).toHaveBeenCalledWith(
      'Try again: draw another puppet from "green beard", starting from tom.',
    );
  });

  it("Keep on a draft swept since the card was made says it is gone", async () => {
    vi.spyOn(api, "puppet").mockResolvedValue(DRAFT);
    vi.spyOn(api, "puppetUpdate").mockRejectedValue(new ApiError(404, "no such puppet"));
    show("puppet_draft", { id: DRAFT.id, words: "x" });
    fireEvent.click(await screen.findByRole("button", { name: /Keep/ }));
    expect(await screen.findByText(/This drawing is gone/)).toBeInTheDocument();
  });

  it("another card taking the player quiets this one without an error", async () => {
    vi.spyOn(api, "puppet").mockResolvedValue(DRAFT);
    vi.spyOn(api, "puppetSay").mockResolvedValue({
      audio: "UklGRg==",
      media_type: "audio/wav",
      duration_s: 1,
      cues: [],
    });
    vi.mocked(HTMLMediaElement.prototype.play).mockRejectedValue(
      new DOMException("paused", "AbortError"),
    );
    show("puppet_draft", { id: DRAFT.id, words: "x" });
    fireEvent.click(await screen.findByRole("button", { name: "Hear Captain Bill" }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Hear Captain Bill" })).toBeEnabled(),
    );
    expect(screen.queryByRole("alert")).toBeNull();
  });

  const live = (send = vi.fn()): CoderAskState => ({ live: true, answer: undefined, send });

  it("shows the drawing with Keep, which keeps it", async () => {
    vi.spyOn(api, "puppet").mockResolvedValue(DRAFT);
    const update = vi.spyOn(api, "puppetUpdate").mockResolvedValue({ ...DRAFT, kept: true });
    show("puppet_draft", { id: DRAFT.id, words: "a sea captain" });
    expect(await screen.findByText("Captain Bill", { selector: ".pup-name" })).toBeInTheDocument();
    expect(screen.getByText("New")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Keep/ }));
    await waitFor(() => expect(update).toHaveBeenCalledWith(DRAFT.id, { kept: true }));
    expect(await screen.findByText("Kept")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Keep/ })).toBeNull();
  });

  it("Keep on a change to a puppet saves it over that puppet", async () => {
    const change = { ...DRAFT, change_of: "0b6a54f2-5d1e-4c8e-9f0a-3e2d1c4b5a69" };
    vi.spyOn(api, "puppet").mockResolvedValue(change);
    const save = vi.spyOn(api, "puppetSave").mockResolvedValue({ ...DRAFT, kept: true });
    show("puppet_draft", { id: DRAFT.id, words: "a red hat" });
    fireEvent.click(await screen.findByRole("button", { name: /Keep/ }));
    await waitFor(() => expect(save).toHaveBeenCalledWith(DRAFT.id));
    expect(await screen.findByText("Kept")).toBeInTheDocument();
  });

  it("Try again asks jerv for another, only while the turn is the chat's last", async () => {
    vi.spyOn(api, "puppet").mockResolvedValue(DRAFT);
    const send = vi.fn();
    const { unmount } = show("puppet_draft", { id: DRAFT.id, words: "a sea captain" }, live(send));
    fireEvent.click(await screen.findByRole("button", { name: /Try again/ }));
    expect(send).toHaveBeenCalledWith('Try again: draw another puppet from "a sea captain".');
    unmount();
    show("puppet_draft", { id: DRAFT.id, words: "a sea captain" }, null);
    await screen.findByText("Captain Bill", { selector: ".pup-name" });
    expect(screen.queryByRole("button", { name: /Try again/ })).toBeNull();
  });

  it("a swept draft says it is gone", async () => {
    vi.spyOn(api, "puppet").mockRejectedValue(new ApiError(404, "no such puppet"));
    show("puppet_draft", { id: DRAFT.id, words: "x" });
    expect(await screen.findByText(/This drawing is gone/)).toBeInTheDocument();
  });

  it("a refused sound says to tap again instead of freezing", async () => {
    vi.spyOn(api, "puppet").mockResolvedValue(DRAFT);
    vi.spyOn(api, "puppetSay").mockResolvedValue({
      audio: "UklGRg==",
      media_type: "audio/wav",
      duration_s: 1,
      cues: [],
    });
    vi.mocked(HTMLMediaElement.prototype.play).mockRejectedValue(
      new DOMException("no", "NotAllowedError"),
    );
    show("puppet_draft", { id: DRAFT.id, words: "x" });
    fireEvent.click(await screen.findByRole("button", { name: "Hear Captain Bill" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Tap play again.");
    expect(screen.getByRole("button", { name: "Hear Captain Bill" })).toBeEnabled();
  });
});
