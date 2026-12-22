import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../../api/client";
import { setSongOpener } from "../../musicSongNav";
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

// Everything but play and the scrubber lives in the card's ⋯ sheet.
function actions(): void {
  fireEvent.click(screen.getByRole("button", { name: "Track actions" }));
}

const urlApi = URL as unknown as Record<string, unknown>;

const NO_STAGE = { stage_done: 0, stage_total: 0, stage_s: 0, loaded_gb: 0, load_gb: 0 };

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

  it("follows a background render, then becomes the player", async () => {
    const poll = vi
      .spyOn(api, "getMusicRender")
      .mockResolvedValueOnce({
        state: "rendering",
        done: 12,
        total: 100,
        label: "",
        ...NO_STAGE,
        error: "",
        track: null,
      })
      .mockResolvedValue({
        state: "done",
        done: 0,
        total: 0,
        label: "",
        ...NO_STAGE,
        error: "",
        track: card(),
      });
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      show({ music_id: card().music_id, status: "rendering", prompt: "ambient, sci-fi" });
      expect(await screen.findByText("Composing · 12% done")).toBeInTheDocument();
      expect(screen.getByText("ambient")).toBeInTheDocument();
      await vi.advanceTimersByTimeAsync(2100);
      expect(await screen.findByText("1:30", { selector: "b" })).toBeInTheDocument();
      expect(poll).toHaveBeenCalledWith(card().music_id);
    } finally {
      vi.useRealTimers();
    }
  });

  it("stops a background render from its card", async () => {
    const rendering = {
      state: "rendering" as const,
      done: 3,
      total: 8,
      label: "",
      ...NO_STAGE,
      error: "",
      track: null,
    };
    vi.spyOn(api, "getMusicRender")
      .mockResolvedValueOnce(rendering)
      .mockResolvedValue({ ...rendering, state: "stopped", error: "stopped" });
    const stop = vi.spyOn(api, "stopMusicRender").mockResolvedValue({ stopped: true });
    show({ music_id: card().music_id, status: "rendering", title: "Starport" });
    expect(await screen.findByText("Composing · step 3 of 8")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(await screen.findByText("Stopped before it finished")).toBeInTheDocument();
    expect(stop).toHaveBeenCalledWith(card().music_id);
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
  });

  it("says what a render does before its first step, and for how long", async () => {
    vi.spyOn(api, "getMusicRender")
      .mockResolvedValueOnce({
        state: "rendering",
        done: 0,
        total: 0,
        label: "Loading the model",
        ...NO_STAGE,
        stage_s: 83,
        error: "",
        track: null,
      })
      .mockResolvedValue({
        state: "rendering",
        done: 0,
        total: 0,
        label: "Planning the track",
        ...NO_STAGE,
        stage_done: 824,
        stage_total: 2400,
        error: "",
        track: null,
      });
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      show({ music_id: card().music_id, status: "rendering" });
      expect(await screen.findByText("Loading the model · 1m 23s")).toBeInTheDocument();
      await vi.advanceTimersByTimeAsync(2100);
      expect(await screen.findByText("Planning the track · 34%")).toBeInTheDocument();
      expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "34");
    } finally {
      vi.useRealTimers();
    }
  });

  it("says a render the box forgot didn't finish", async () => {
    vi.spyOn(api, "getMusicRender").mockRejectedValue(new ApiError(404, "no such render"));
    show({ music_id: card().music_id, status: "rendering" });
    expect(await screen.findByText(/didn't finish/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
  });

  it("shows the length and tempo, and keeps the frame and prompt in the sheet", () => {
    show(card({ timesignature: "6" }));
    expect(screen.getByText("1:30", { selector: "b" })).toBeInTheDocument();
    expect(screen.getByText("84 BPM")).toBeInTheDocument();
    expect(screen.queryByText("D minor")).toBeNull();
    expect(screen.queryByText(/warm analog pads/)).toBeNull();
    actions();
    expect(screen.getByText("D minor")).toBeInTheDocument();
    expect(screen.getByText("6/8")).toBeInTheDocument();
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
    actions();
    const loop = screen.getByRole("button", { name: /Loop/ });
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
    actions();
    fireEvent.click(screen.getByRole("button", { name: "Download" }));
    await waitFor(() => expect(click).toHaveBeenCalled());
    expect(name).toBe("ambient-418230.mp3");
  });

  it("shows a song's words in the sheet", () => {
    show(
      card({ lyrics: "[Verse]\nThe kettle sings", language: "en", model: "ace-step-1.5-xl-turbo" }),
    );
    actions();
    expect(screen.getByText("sung · en")).toBeInTheDocument();
    expect(screen.getByText(/The kettle sings/)).toBeInTheDocument();
    expect(screen.getByText("ACE-Step 1.5 XL")).toBeInTheDocument();
  });

  it("says so when the download cannot be fetched", async () => {
    vi.mocked(api.fetchMusicAudio).mockRejectedValue(new Error("offline"));
    show(card());
    actions();
    fireEvent.click(screen.getByRole("button", { name: "Download" }));
    expect(await screen.findByRole("button", { name: "Download failed, retry" })).toBeEnabled();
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
    actions();
    expect(screen.getByRole("button", { name: /Loop/ })).toHaveAttribute("aria-pressed", "true");
    expect((container.querySelector("audio") as HTMLAudioElement).loop).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Download" }));
    await waitFor(() => expect(name).toBe("ambient-418230-loop.flac"));
  });

  it("says a YuE2 song ended early, and nothing for one that finished", () => {
    show(card({ model: "yue2-3b", finish: "truncated" }));
    expect(screen.getByText("ended early")).toBeInTheDocument();
  });

  it("shows no ended-early mark on a song that finished", () => {
    show(card({ model: "yue2-3b", finish: "complete" }));
    expect(screen.queryByText("ended early")).toBeNull();
  });

  it("adds a chat track to the library, which it is not in by itself", async () => {
    const id = "0a1b2c3d-0000-4000-8000-0000000000dd";
    vi.mocked(api.getGeneratedMusic).mockResolvedValue({ inLibrary: false } as never);
    const file = vi
      .spyOn(api, "fileGeneratedMusic")
      .mockResolvedValue({ inLibrary: true } as never);
    show(card());
    await waitFor(() => expect(api.getGeneratedMusic).toHaveBeenCalledWith(id));
    actions();
    fireEvent.click(screen.getByRole("button", { name: "Add to library" }));
    expect(await screen.findByText("In library")).toBeInTheDocument();
    expect(file).toHaveBeenCalledWith(id, { inLibrary: true });
    expect(screen.queryByRole("button", { name: "Add to library" })).toBeNull();
  });

  it("opens the song page with no add to the library first", () => {
    // Owner, 2026-12-19: "I shouldn't have to add and view in library to get that page".
    const opened: string[] = [];
    const file = vi.spyOn(api, "fileGeneratedMusic");
    setSongOpener((id) => opened.push(id));
    try {
      show(card());
      actions();
      fireEvent.click(screen.getByRole("button", { name: "Song page" }));
      expect(opened).toEqual(["0a1b2c3d-0000-4000-8000-0000000000dd"]);
      expect(file).not.toHaveBeenCalled();
      expect(screen.queryByRole("dialog")).toBeNull();
    } finally {
      setSongOpener(null);
    }
  });

  it("offers no song page where nothing can open one", () => {
    show(card());
    actions();
    expect(screen.queryByRole("button", { name: "Song page" })).toBeNull();
  });

  it("shows a track already added as in the library", async () => {
    vi.mocked(api.getGeneratedMusic).mockResolvedValue({ inLibrary: true } as never);
    show(card());
    await waitFor(() => expect(api.getGeneratedMusic).toHaveBeenCalled());
    actions();
    expect(await screen.findByText("In library")).toBeInTheDocument();
  });

  it("says so when the add fails, and lets it be tried again", async () => {
    vi.spyOn(api, "fileGeneratedMusic").mockRejectedValue(new Error("offline"));
    show(card());
    actions();
    fireEvent.click(screen.getByRole("button", { name: "Add to library" }));
    expect(await screen.findByRole("button", { name: "Add failed, retry" })).toBeEnabled();
  });

  it("draws a cover on demand and puts it on the play button", async () => {
    const id = "0a1b2c3d-0000-4000-8000-0000000000dd";
    const make = vi.spyOn(api, "makeMusicCover").mockResolvedValue({ cover: true } as never);
    vi.spyOn(api, "fetchMusicCover").mockResolvedValue(new Blob(["png"]));
    show(card());
    expect(screen.getByRole("button", { name: "Play" })).not.toHaveClass("mucovered");
    actions();
    fireEvent.click(screen.getByRole("button", { name: /Make cover/ }));
    expect(screen.getByRole("button", { name: /Drawing…/ })).toBeDisabled();
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Play" })).toHaveClass("mucovered"),
    );
    expect(make).toHaveBeenCalledWith(id);
    expect(screen.getByRole("button", { name: /New cover/ })).toBeInTheDocument();
  });

  it("shows a cover the track already has", async () => {
    vi.mocked(api.getGeneratedMusic).mockResolvedValue({ inLibrary: true, cover: true } as never);
    vi.spyOn(api, "fetchMusicCover").mockResolvedValue(new Blob(["png"]));
    show(card({ music_id: "0a1b2c3d-0000-4000-8000-0000000000ee" }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Play" })).toHaveClass("mucovered"),
    );
  });

  it("says why when the cover can't be drawn now", async () => {
    vi.spyOn(api, "makeMusicCover").mockRejectedValue(
      new ApiError(409, "The box is rendering something else; make the cover once that's done."),
    );
    show(card());
    actions();
    fireEvent.click(screen.getByRole("button", { name: /Make cover/ }));
    expect((await screen.findAllByRole("alert"))[0]).toHaveTextContent(/rendering something else/);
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

  it("an older card without a name is headed by its first style tag", () => {
    const { container } = show(card());
    expect(container.querySelector(".tv-music-title")).toHaveTextContent("ambient");
  });

  it("shows a sung track's lyric check as a badge and a lyric window", async () => {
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
    expect(await screen.findByLabelText("Lyrics 50% sung, 1 skipped")).toBeInTheDocument();
    // The window holds only lines that sounded, and opens the sheet with its lyric sheet open.
    const window = screen.getByRole("button", { name: "Open the lyric sheet" });
    expect(window).toHaveTextContent("Stay a while");
    expect(window).not.toHaveTextContent("Don't go");
    fireEvent.click(window);
    expect(screen.getByRole("button", { name: /Lyrics 50% · 1 skipped/ })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
    expect(screen.getByText("1 line wasn't sung. Ask jerv for another take.")).toBeInTheDocument();
    expect(api.getMusicLyrics).toHaveBeenCalledTimes(1);
  });

  it("badges a check still listening, and one that failed", async () => {
    vi.spyOn(api, "getMusicLyrics").mockResolvedValue({ version: 1, state: "running" });
    show(card({ lyrics: "[Chorus]\nStay a while" }));
    expect(await screen.findByText("Checking")).toBeInTheDocument();
    cleanup();
    vi.spyOn(api, "getMusicLyrics").mockResolvedValue({
      version: 1,
      state: "failed",
      error: "The box was busy.",
    });
    show(card({ lyrics: "[Chorus]\nStay a while" }));
    expect(await screen.findByText("Not checked")).toBeInTheDocument();
    actions();
    expect(screen.getByText("The box was busy.")).toBeInTheDocument();
  });

  it("closes the sheet on Escape", () => {
    show(card());
    actions();
    expect(screen.getByRole("dialog", { name: "ambient" })).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
