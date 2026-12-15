import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../../api/client";
import { replaceCover } from "../../screens/musicCover";
import { ShareModeContext } from "../shareMode";
import { ToolView } from "./registry";

function card(over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    music_id: "0a1b2c3d-0000-4000-8000-0000000000dd",
    prompt: "ambient, sci-fi, starport, warm analog pads",
    duration_s: 90,
    bpm: 84,
    keyscale: "D minor",
    timesignature: "4",
    seed: 418230,
    model: "ace-step-1.5-turbo",
    render_seconds: 47.2,
    lyrics: "",
    language: "en",
    ...over,
  };
}

function show(data: Record<string, unknown>) {
  return render(
    <ToolView payload={{ view: "generated_music", surface: "inline", data, refs: [] }} />,
  );
}

const urlApi = URL as unknown as Record<string, unknown>;

describe("generated_music card", () => {
  let play: ReturnType<typeof vi.spyOn>;
  let pause: ReturnType<typeof vi.spyOn>;
  let n = 0;

  beforeEach(() => {
    // jsdom has no object URLs or media playback; lend them for these tests.
    urlApi.createObjectURL = vi.fn(() => `blob:mock-${++n}`);
    urlApi.revokeObjectURL = vi.fn();
    play = vi.spyOn(HTMLMediaElement.prototype, "play").mockImplementation(function (
      this: HTMLMediaElement,
    ) {
      this.dispatchEvent(new Event("play"));
      return Promise.resolve();
    });
    pause = vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(function (
      this: HTMLMediaElement,
    ) {
      this.dispatchEvent(new Event("pause"));
    });
    vi.spyOn(api, "fetchMusicAudio").mockResolvedValue(new Blob(["mp3"]));
    vi.spyOn(api, "getGeneratedMusic").mockRejectedValue(new Error("not asked in this test"));
    vi.spyOn(api, "getMusicLyrics").mockResolvedValue({ version: 1, state: "none" });
  });

  afterEach(() => {
    cleanup();
    // The cover cache outlives a test; forget what this file put in it.
    replaceCover("0a1b2c3d-0000-4000-8000-0000000000dd");
    replaceCover("0a1b2c3d-0000-4000-8000-0000000000ee");
    vi.restoreAllMocks();
    Reflect.deleteProperty(urlApi, "createObjectURL");
    Reflect.deleteProperty(urlApi, "revokeObjectURL");
  });

  it("shows the track's frame and keeps the prompt behind details", () => {
    show(card({ timesignature: "6" }));
    expect(screen.getByText("1:30", { selector: "b" })).toBeInTheDocument();
    expect(screen.getByText("84 BPM")).toBeInTheDocument();
    expect(screen.getByText("D minor")).toBeInTheDocument();
    expect(screen.getByText("6/8")).toBeInTheDocument();
    expect(screen.queryByText(/warm analog pads/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Show details" }));
    expect(screen.getByText(/warm analog pads/)).toBeInTheDocument();
    expect(screen.getByText("seed 418230")).toBeInTheDocument();
    expect(screen.getByText("ACE-Step 1.5")).toBeInTheDocument();
    expect(screen.getByText("rendered in 47 s")).toBeInTheDocument();
  });

  it("plays the track's own bytes, fetched by id", async () => {
    const { container } = show(card());
    fireEvent.click(screen.getByRole("button", { name: "Play" }));
    await waitFor(() => expect(play).toHaveBeenCalled());
    expect(api.fetchMusicAudio).toHaveBeenCalledWith("0a1b2c3d-0000-4000-8000-0000000000dd");
    expect(container.querySelector("audio")?.getAttribute("src")).toMatch(/^blob:mock-/);
    expect(await screen.findByRole("button", { name: "Pause" })).toBeInTheDocument();
  });

  it("loops when Loop is on", () => {
    const { container } = show(card());
    const audio = container.querySelector("audio") as HTMLAudioElement;
    const loop = screen.getByRole("button", { name: "Loop" });
    expect(audio.loop).toBe(false);
    fireEvent.click(loop);
    expect(loop).toHaveAttribute("aria-pressed", "true");
    expect(audio.loop).toBe(true);
  });

  it("starting one track pauses another card's", async () => {
    show(card({ music_id: "a" }));
    show(card({ music_id: "b" }));
    const [first, second] = screen.getAllByRole("button", { name: "Play" });
    fireEvent.click(first as HTMLElement);
    await waitFor(() => expect(play).toHaveBeenCalledTimes(1));
    fireEvent.click(second as HTMLElement);
    await waitFor(() => expect(play).toHaveBeenCalledTimes(2));
    expect(pause).toHaveBeenCalled();
    expect(screen.getAllByRole("button", { name: "Play" })).toHaveLength(1);
  });

  it("downloads under a name from the first tag and the seed", async () => {
    let name = "";
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      name = this.download;
    });
    show(card());
    fireEvent.click(screen.getByRole("button", { name: "Download" }));
    await waitFor(() => expect(click).toHaveBeenCalled());
    expect(name).toBe("ambient-418230.mp3");
  });

  it("shows a song's words behind details", () => {
    show(
      card({ lyrics: "[Verse]\nThe kettle sings", language: "en", model: "ace-step-1.5-xl-turbo" }),
    );
    expect(screen.getByText("sung · en")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Show details" }));
    expect(screen.getByText(/The kettle sings/)).toBeInTheDocument();
    expect(screen.getByText("ACE-Step 1.5 XL")).toBeInTheDocument();
  });

  it("says so when the download cannot be fetched", async () => {
    vi.mocked(api.fetchMusicAudio).mockRejectedValue(new Error("offline"));
    show(card());
    fireEvent.click(screen.getByRole("button", { name: "Download" }));
    expect(await screen.findByRole("button", { name: /Download failed/ })).toHaveTextContent(
      "Retry",
    );
  });

  it("opens a seamless loop with Loop on and downloads it as FLAC", async () => {
    let name = "";
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      name = this.download;
    });
    const { container } = show(card({ loop_bars: 8, media_type: "audio/flac", duration_s: 16 }));
    expect(screen.getByText("seamless loop · 8 bars")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Loop" })).toHaveAttribute("aria-pressed", "true");
    expect((container.querySelector("audio") as HTMLAudioElement).loop).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Download" }));
    await waitFor(() => expect(name).toBe("ambient-418230-loop.flac"));
  });

  it("adds a chat track to the library, which it is not in by itself", async () => {
    const id = "0a1b2c3d-0000-4000-8000-0000000000dd";
    vi.mocked(api.getGeneratedMusic).mockResolvedValue({ inLibrary: false } as never);
    const file = vi
      .spyOn(api, "fileGeneratedMusic")
      .mockResolvedValue({ inLibrary: true } as never);
    show(card());
    await waitFor(() => expect(api.getGeneratedMusic).toHaveBeenCalledWith(id));
    fireEvent.click(screen.getByRole("button", { name: "Add to library" }));
    expect(await screen.findByLabelText("In library")).toBeInTheDocument();
    expect(file).toHaveBeenCalledWith(id, { inLibrary: true });
    expect(screen.queryByRole("button", { name: "Add to library" })).toBeNull();
  });

  it("shows a track already added as in the library", async () => {
    vi.mocked(api.getGeneratedMusic).mockResolvedValue({ inLibrary: true } as never);
    show(card());
    expect(await screen.findByLabelText("In library")).toBeInTheDocument();
  });

  it("says so when the add fails, and lets it be tried again", async () => {
    vi.spyOn(api, "fileGeneratedMusic").mockRejectedValue(new Error("offline"));
    show(card());
    fireEvent.click(screen.getByRole("button", { name: "Add to library" }));
    expect(await screen.findByRole("button", { name: /Add failed, retry/ })).toHaveTextContent(
      "Retry",
    );
  });

  it("draws a cover on demand and shows it on the card", async () => {
    const id = "0a1b2c3d-0000-4000-8000-0000000000dd";
    const make = vi.spyOn(api, "makeMusicCover").mockResolvedValue({ cover: true } as never);
    vi.spyOn(api, "fetchMusicCover").mockResolvedValue(new Blob(["png"]));
    show(card());
    expect(screen.queryByRole("img", { name: "Cover art" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Make cover/ }));
    expect(screen.getByRole("button", { name: /Drawing…/ })).toBeDisabled();
    expect(await screen.findByRole("img", { name: "Cover art" })).toBeInTheDocument();
    expect(make).toHaveBeenCalledWith(id);
    expect(screen.getByRole("button", { name: /New cover/ })).toBeInTheDocument();
  });

  it("shows a cover the track already has", async () => {
    vi.mocked(api.getGeneratedMusic).mockResolvedValue({ inLibrary: true, cover: true } as never);
    vi.spyOn(api, "fetchMusicCover").mockResolvedValue(new Blob(["png"]));
    show(card({ music_id: "0a1b2c3d-0000-4000-8000-0000000000ee" }));
    expect(await screen.findByRole("img", { name: "Cover art" })).toBeInTheDocument();
  });

  it("says why when the cover can't be drawn now", async () => {
    vi.spyOn(api, "makeMusicCover").mockRejectedValue(
      new ApiError(409, "The box is rendering something else; make the cover once that's done."),
    );
    show(card());
    fireEvent.click(screen.getByRole("button", { name: /Make cover/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/rendering something else/);
    expect(screen.getByRole("button", { name: /Make cover/ })).not.toBeDisabled();
  });

  it("renders nothing without a track id", () => {
    const { container } = show(card({ music_id: undefined }));
    expect(container.querySelector(".tv-music")).toBeNull();
  });

  it("is withheld from a shared chat", () => {
    render(
      <ShareModeContext.Provider value={true}>
        <ToolView
          payload={{ view: "generated_music", surface: "inline", data: card(), refs: [] }}
        />
      </ShareModeContext.Provider>,
    );
    expect(screen.getByText("Track not included in shared chats")).toBeInTheDocument();
    expect(api.fetchMusicAudio).not.toHaveBeenCalled();
  });
  it("heads the card with the name jerv gave the track", () => {
    show(card({ title: "Last Shuttle Out" }));
    expect(screen.getByText("Last Shuttle Out")).toBeInTheDocument();
  });

  it("an older card without a name shows no heading", () => {
    const { container } = show(card());
    expect(container.querySelector(".tv-music-title")).toBeNull();
  });

  it("shows a sung track's lyric check under its actions", async () => {
    vi.spyOn(api, "getMusicLyrics").mockResolvedValue({
      version: 1,
      state: "done",
      coverage: 0.5,
      lines: [
        {
          n: 0,
          text: "Stay a while",
          section: "Chorus",
          status: "sung",
          start_ms: 4000,
          end_ms: 6000,
          confidence: 0.9,
          heard: "stay a while",
        },
        {
          n: 1,
          text: "Don't go",
          section: "Chorus",
          status: "skipped",
          start_ms: null,
          end_ms: null,
          confidence: 0,
          heard: "",
        },
      ],
    });
    show(card({ lyrics: "[Chorus]\nStay a while\nDon't go" }));
    fireEvent.click(await screen.findByRole("button", { name: /Lyrics 50% · 1 skipped/ }));
    expect(screen.getByText("1 line wasn't sung. Ask jerv for another take.")).toBeInTheDocument();
  });
});
