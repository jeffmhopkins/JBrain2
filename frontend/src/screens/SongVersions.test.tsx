import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { type GeneratedMusicOut, MUSIC_YUE2_MODEL_ID, api } from "../api/client";
import type { TrackPlayer } from "./MusicPlayer";
import { ExportTab, VersionsTab, describeVersions, songFileStem, wavOf } from "./SongVersions";

const getMidiFile = vi.fn(() => [new Uint8Array([0x4d, 0x54, 0x68, 0x64])]);
vi.mock("abcjs", () => ({ default: { renderAbc: vi.fn(), synth: { getMidiFile } } }));

function song(over: Partial<GeneratedMusicOut> = {}): GeneratedMusicOut {
  return {
    id: "s1",
    prompt: "warm synth pop, female vocal",
    durationS: 120,
    bpm: 96,
    keyscale: "A minor",
    timesignature: "4",
    seed: 4242,
    model: MUSIC_YUE2_MODEL_ID,
    renderSeconds: 300,
    createdAt: new Date().toISOString(),
    lyrics: "[verse]\nstars",
    language: "en",
    mediaType: "audio/mpeg",
    loopBars: null,
    title: "Hull Lights",
    starred: false,
    tags: [],
    inLibrary: true,
    cover: false,
    hasScore: true,
    sourceId: null,
    windowStartS: null,
    windowEndS: null,
    ...over,
  };
}

const FAMILY = [
  song(),
  song({ id: "s2", sourceId: "s1", seed: 7 }),
  song({ id: "s3", sourceId: "s2", seed: 7, windowStartS: 42, windowEndS: 70 }),
  song({ id: "s4", sourceId: "s1", prompt: "dark synth pop, male vocal" }),
  song({ id: "s5", sourceId: "s1", loopBars: 8, mediaType: "audio/flac", inLibrary: false }),
  song({ id: "s6", sourceId: "gone" }),
];

function player(over: Partial<TrackPlayer> = {}): TrackPlayer {
  return {
    now: { id: null, playing: false, t: 0, duration: null },
    audioRef: { current: null },
    toggle: vi.fn(),
    seek: vi.fn(),
    swap: vi.fn(),
    urlFor: vi.fn(() => Promise.resolve("blob:x")),
    forget: vi.fn(),
    audioHandlers: {
      onTimeUpdate: vi.fn(),
      onLoadedMetadata: vi.fn(),
      onPlay: vi.fn(),
      onPause: vi.fn(),
      onEnded: vi.fn(),
    },
    ...over,
  };
}

afterEach(() => vi.restoreAllMocks());

describe("describeVersions", () => {
  it("says what each take is and which one it came from", () => {
    const v = describeVersions(FAMILY);
    expect(v.map((x) => [x.tag, x.what, x.from, x.depth])).toEqual([
      ["v1", "Original", null, 0],
      ["v2", "New take", "v1", 1],
      ["v3", "Part redone · 0:42–1:10", "v2", 2],
      ["v4", "Style changed", "v1", 1],
      ["v5", "Loop · 8 bars", "v1", 1],
      ["v6", "Original", null, 0],
    ]);
  });

  it("reads a same-seed re-render as a score edit, and a words change by name", () => {
    const v = describeVersions([
      song(),
      song({ id: "b", sourceId: "s1" }),
      song({ id: "c", sourceId: "s1", lyrics: "[verse]\nhome", prompt: "x" }),
      song({ id: "d", sourceId: "s1", hasScore: false }),
      song({ id: "e", sourceId: "s1", renderSeconds: 0, title: "Hull Lights (no drums)" }),
      song({ id: "f", sourceId: "s1", renderSeconds: 0, title: "Karaoke", lyrics: "" }),
    ]);
    expect(v.map((x) => x.what)).toEqual([
      "Original",
      "Score edited",
      "Style and words changed",
      "Rendered again",
      "Mix · no drums",
      "Mix · karaoke",
    ]);
  });
});

describe("VersionsTab", () => {
  it("says so when a song has one version", async () => {
    vi.spyOn(api, "getMusicVersions").mockResolvedValue([song()]);
    render(<VersionsTab track={song()} player={player()} onOpen={vi.fn()} onFiled={vi.fn()} />);
    expect(await screen.findByText(/This is the only version/)).toBeTruthy();
  });

  it("compares two takes at the same spot, keeps the better one and opens it", async () => {
    vi.spyOn(api, "getMusicVersions").mockResolvedValue(FAMILY);
    const kept = { ...FAMILY[4], starred: true, inLibrary: true } as GeneratedMusicOut;
    const file = vi.spyOn(api, "fileGeneratedMusic").mockResolvedValue(kept);
    const p = player({ now: { id: "s1", playing: true, t: 33, duration: 120 } });
    const onOpen = vi.fn();
    const onFiled = vi.fn();
    const { rerender } = render(
      <VersionsTab track={song()} player={p} onOpen={onOpen} onFiled={onFiled} />,
    );
    const row = await screen.findByRole("button", { name: /v5.*Loop · 8 bars/ });
    fireEvent.click(row);
    expect(p.urlFor).toHaveBeenCalledWith("s5");
    fireEvent.click(screen.getByRole("button", { name: /^B v5/ }));
    expect(p.swap).toHaveBeenCalledWith(FAMILY[4], 33);

    const onB = { ...p, now: { id: "s5", playing: true, t: 34, duration: 30 } };
    rerender(<VersionsTab track={song()} player={onB} onOpen={onOpen} onFiled={onFiled} />);
    expect(screen.getByRole("button", { name: /^B v5/ }).getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: /Keep v5/ }));
    await waitFor(() =>
      expect(file).toHaveBeenCalledWith("s5", { starred: true, inLibrary: true }),
    );
    expect(onFiled).toHaveBeenCalledWith(kept);
    expect(await screen.findByText("v5 is starred and in your songs.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Open v5" }));
    expect(onOpen).toHaveBeenCalledWith(kept);
  });

  it("starts the first version played from silence rather than swapping", async () => {
    vi.spyOn(api, "getMusicVersions").mockResolvedValue(FAMILY.slice(0, 2));
    const p = player();
    render(<VersionsTab track={song()} player={p} onOpen={vi.fn()} onFiled={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: /v2.*New take/ }));
    fireEvent.click(screen.getByRole("button", { name: /^B v2/ }));
    expect(p.toggle).toHaveBeenCalledWith(FAMILY[1]);
    expect(p.swap).not.toHaveBeenCalled();
  });

  it("starts a take from the top when another song was playing", async () => {
    vi.spyOn(api, "getMusicVersions").mockResolvedValue(FAMILY.slice(0, 2));
    const p = player({ now: { id: "elsewhere", playing: true, t: 90, duration: 200 } });
    render(<VersionsTab track={song()} player={p} onOpen={vi.fn()} onFiled={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: /v2.*New take/ }));
    fireEvent.click(screen.getByRole("button", { name: /^B v2/ }));
    expect(p.toggle).toHaveBeenCalledWith(FAMILY[1]);
    expect(p.swap).not.toHaveBeenCalled();
  });

  it("says when the versions didn't load", async () => {
    vi.spyOn(api, "getMusicVersions").mockRejectedValue(new Error("x"));
    render(<VersionsTab track={song()} player={player()} onOpen={vi.fn()} onFiled={vi.fn()} />);
    expect(await screen.findByText("The versions didn't load.")).toBeTruthy();
  });
});

describe("exports", () => {
  it("names files from the track's name and seed", () => {
    expect(songFileStem(song())).toBe("hull-lights-4242");
    expect(songFileStem(song({ title: "", prompt: "!!!" }))).toBe("track-4242");
  });

  it("writes a 16-bit PCM WAV, channels interleaved", () => {
    const left = new Float32Array([0, 1, -1]);
    const right = new Float32Array([0.5, -0.5, 2]);
    const audio = {
      numberOfChannels: 2,
      length: 3,
      sampleRate: 48000,
      getChannelData: (c: number) => (c === 0 ? left : right),
    } as unknown as AudioBuffer;
    const wav = wavOf(audio);
    const view = new DataView(wav);
    expect(wav.byteLength).toBe(44 + 3 * 2 * 2);
    expect(String.fromCharCode(view.getUint8(0), view.getUint8(1))).toBe("RI");
    expect(view.getUint16(22, true)).toBe(2);
    expect(view.getUint32(24, true)).toBe(48000);
    const samples = [0, 1, 2, 3, 4, 5].map((i) => view.getInt16(44 + i * 2, true));
    expect(samples).toEqual([0, 16383, 32767, -16384, -32768, 32767]);
  });

  it("makes MIDI from the score and hands the stored audio to Download", async () => {
    vi.spyOn(api, "getMusicScore").mockResolvedValue("X:1\nK:C\nCDEF|");
    const created = vi.fn(() => "blob:mid");
    Object.assign(URL, { createObjectURL: created, revokeObjectURL: vi.fn() });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    const onDownload = vi.fn();
    render(<ExportTab track={song()} player={player()} onDownload={onDownload} />);
    fireEvent.click(screen.getByRole("button", { name: "MIDI" }));
    await waitFor(() => expect(click).toHaveBeenCalled());
    expect(getMidiFile).toHaveBeenCalledWith("X:1\nK:C\nCDEF|", { midiOutputType: "binary" });
    const anchor = click.mock.contexts[0] as HTMLAnchorElement;
    expect(anchor.download).toBe("hull-lights-4242.mid");
    fireEvent.click(screen.getByRole("button", { name: "MP3" }));
    expect(onDownload).toHaveBeenCalled();
  });

  it("prints only the notation sheet, then puts the page back", async () => {
    vi.spyOn(api, "getMusicScore").mockResolvedValue("X:1\nK:C\nCDEF|");
    const print = vi.fn();
    Object.assign(window, { print });
    render(<ExportTab track={song()} player={player()} onDownload={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Print or PDF" }));
    await waitFor(() => expect(print).toHaveBeenCalled());
    expect(document.body.classList.contains("muprinting")).toBe(true);
    expect(document.querySelector(".muprintsheet h1")?.textContent).toBe("Hull Lights");
    window.dispatchEvent(new Event("afterprint"));
    expect(document.body.classList.contains("muprinting")).toBe(false);
    expect(document.querySelector(".muprintsheet")).toBeNull();
  });

  it("offers no score exports for a track without a score", () => {
    render(
      <ExportTab
        track={song({ hasScore: false, mediaType: "audio/flac" })}
        player={player()}
        onDownload={vi.fn()}
      />,
    );
    expect(screen.queryByRole("button", { name: "MIDI" })).toBeNull();
    expect(screen.getByRole("button", { name: "FLAC" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "WAV" })).toBeTruthy();
  });
});
