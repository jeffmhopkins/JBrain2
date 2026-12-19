import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { type GeneratedMusicOut, api } from "../api/client";
import type { TrackPlayer } from "./MusicPlayer";
import { songTabs } from "./SongTools";
import { FRESH_MIX, StemsTab, gainsFor, gainsOf, mixLabel, presetOf } from "./StemsTab";

function song(over: Partial<GeneratedMusicOut> = {}): GeneratedMusicOut {
  return {
    id: "s1",
    prompt: "warm synth pop",
    durationS: 120,
    bpm: 96,
    keyscale: "A minor",
    timesignature: "4",
    seed: 4242,
    model: "ace-step-1.5-turbo",
    renderSeconds: 30,
    createdAt: new Date().toISOString(),
    lyrics: "",
    language: "en",
    mediaType: "audio/mpeg",
    loopBars: null,
    title: "Hull",
    starred: false,
    tags: [],
    inLibrary: true,
    cover: false,
    ...over,
  } as GeneratedMusicOut;
}

function player(): TrackPlayer {
  return {
    now: { id: null, playing: false, t: 0, duration: null },
    audioRef: { current: null },
    toggle: vi.fn(),
    seek: vi.fn(),
    swap: vi.fn(),
    urlFor: vi.fn(),
    forget: vi.fn(),
    audioHandlers: {
      onTimeUpdate: vi.fn(),
      onLoadedMetadata: vi.fn(),
      onPlay: vi.fn(),
      onPause: vi.fn(),
      onEnded: vi.fn(),
    },
  };
}

function mount(track: GeneratedMusicOut, over: Partial<Parameters<typeof StemsTab>[0]> = {}) {
  const props = {
    track,
    player: player(),
    onFiled: vi.fn(),
    onMade: vi.fn(),
    ask: null,
    onAsked: vi.fn(),
    ...over,
  };
  render(<StemsTab {...props} />);
  return props;
}

beforeEach(() => {
  URL.createObjectURL = vi.fn(() => "blob:stem");
  URL.revokeObjectURL = vi.fn();
});

afterEach(() => vi.restoreAllMocks());

describe("the mix's gains and words", () => {
  it("applies mute and solo over the levels", () => {
    const levels = { vocals: 1, drums: 1, bass: 0.7, other: 1 };
    expect(gainsOf({ levels, muted: new Set(["drums"]), solo: null })).toEqual({
      vocals: 1,
      drums: 0,
      bass: 0.7,
      other: 1,
    });
    expect(gainsOf({ levels, muted: new Set(), solo: "bass" })).toEqual({
      vocals: 0,
      drums: 0,
      bass: 0.7,
      other: 0,
    });
  });

  it("names presets and custom mixes as the box does", () => {
    expect(presetOf(gainsOf(FRESH_MIX))).toBe("full");
    expect(mixLabel(gainsFor(["vocals"]))).toBe("karaoke");
    expect(mixLabel(gainsFor([], ["vocals"]))).toBe("vocals only");
    expect(mixLabel({ vocals: 1, drums: 0, bass: 0.7, other: 1 })).toBe("no drums, bass 70%");
    expect(gainsFor(["drums", "kazoo"])).toEqual({ vocals: 1, drums: 0, bass: 1, other: 1 });
  });

  it("offers Stems on any track but a loop", () => {
    expect(songTabs(song())).toContain("stems");
    expect(songTabs(song({ loopBars: 8 }))).not.toContain("stems");
  });
});

describe("StemsTab", () => {
  it("splits a take on request and hands back the split track", async () => {
    const split = song({ stems: true });
    const spy = vi.spyOn(api, "splitMusicStems").mockResolvedValue(split);
    const props = mount(song());
    fireEvent.click(screen.getByRole("button", { name: "Split into stems" }));
    await waitFor(() => expect(props.onFiled).toHaveBeenCalledWith(split));
    expect(spy).toHaveBeenCalledWith("s1", expect.anything());
  });

  it("says why a split failed", async () => {
    vi.spyOn(api, "splitMusicStems").mockRejectedValue(new Error("boom"));
    mount(song());
    fireEvent.click(screen.getByRole("button", { name: "Split into stems" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("couldn't be split");
  });

  it("mutes a stem and saves the mix as a new version", async () => {
    vi.spyOn(api, "fetchMusicStem").mockResolvedValue(new Blob(["x"]));
    const made = song({ id: "s2", title: "Hull (no drums)" });
    const mix = vi.spyOn(api, "mixMusicStems").mockResolvedValue(made);
    const props = mount(song({ stems: true }));
    const save = screen.getByRole("button", { name: /Save as a new version/ });
    expect(save).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Mute Drums" }));
    expect(save).toHaveTextContent("no drums");
    fireEvent.click(save);
    await waitFor(() => expect(props.onMade).toHaveBeenCalledWith(made));
    expect(mix).toHaveBeenCalledWith("s1", { vocals: 1, drums: 0, bass: 1, other: 1 });
  });

  it("picks a preset and resets to the take", () => {
    vi.spyOn(api, "fetchMusicStem").mockResolvedValue(new Blob(["x"]));
    mount(song({ stems: true }));
    fireEvent.click(screen.getByRole("button", { name: "Karaoke" }));
    expect(screen.getByRole("button", { name: "Karaoke" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.change(screen.getByLabelText("Bass level"), { target: { value: "40" } });
    expect(screen.getByRole("button", { name: "Custom" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "Reset" }));
    expect(screen.getByRole("button", { name: "Full song" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("carries out the ask bar's stems edit: split, then save", async () => {
    vi.spyOn(api, "fetchMusicStem").mockResolvedValue(new Blob(["x"]));
    vi.spyOn(api, "splitMusicStems").mockResolvedValue(song({ stems: true }));
    const mix = vi.spyOn(api, "mixMusicStems").mockResolvedValue(song({ id: "s3" }));
    const props = mount(song(), { ask: gainsFor(["drums"]) });
    await waitFor(() => expect(mix).toHaveBeenCalledWith("s1", gainsFor(["drums"])));
    expect(props.onAsked).toHaveBeenCalled();
    await waitFor(() => expect(props.onMade).toHaveBeenCalled());
  });
});
