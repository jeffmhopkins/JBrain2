import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ApiError,
  type GeneratedMusicOut,
  type LyricCheck,
  type LyricLine,
  api,
} from "../api/client";
import { LyricCheckPanel, LyricWindow, lineAt, singsWords } from "./LyricSheet";
import type { TrackPlayer } from "./MusicPlayer";

const TRACK: GeneratedMusicOut = {
  id: "0a1b2c3d-0000-4000-8000-0000000000aa",
  prompt: "indie folk, male vocal",
  durationS: 96,
  bpm: 92,
  keyscale: "G major",
  timesignature: "4",
  seed: 7,
  model: "ace-step-1.5-turbo",
  renderSeconds: 40,
  createdAt: "",
  lyrics: "[Verse 1]\nThe kettle sings\n[Chorus]\nStay a while\nDon't go",
  language: "en",
  mediaType: "audio/mpeg",
  loopBars: null,
  title: "Stay a While",
  starred: false,
  tags: [],
  inLibrary: true,
  cover: false,
};

function line(over: Partial<LyricLine>): LyricLine {
  return {
    n: 0,
    text: "",
    section: "",
    status: "sung",
    start_ms: null,
    end_ms: null,
    confidence: 0.9,
    heard: "",
    ...over,
  };
}

const LINES: LyricLine[] = [
  line({ n: 0, text: "The kettle sings", section: "Verse 1", start_ms: 6200, end_ms: 9800 }),
  line({
    n: 1,
    text: "Stay a while",
    section: "Chorus",
    status: "changed",
    start_ms: 27000,
    end_ms: 30000,
    heard: "stray awhile",
  }),
  line({ n: 2, text: "Don't go", section: "Chorus", status: "skipped", confidence: 0 }),
];

const DONE: LyricCheck = { version: 1, state: "done", coverage: 2 / 3, by: "model", lines: LINES };

function player(over: Partial<TrackPlayer["now"]> = {}) {
  const seek = vi.fn();
  const p = {
    now: { id: null, playing: false, t: 0, duration: null, ...over },
    seek,
  } as unknown as TrackPlayer;
  return { p, seek };
}

describe("lyric check panel", () => {
  beforeEach(() => {
    vi.spyOn(api, "getMusicLyrics").mockResolvedValue(DONE);
  });
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("knows a tag-only text sings nothing", () => {
    expect(singsWords("[Instrumental]\n\n[Outro - fade]")).toBe(false);
    expect(singsWords("[Verse]\nla la")).toBe(true);
    expect(singsWords("...")).toBe(false);
  });

  it("finds the line playing, a little early and a little late", () => {
    expect(lineAt(LINES, 6000)?.n).toBe(0);
    expect(lineAt(LINES, 10300)?.n).toBe(0);
    expect(lineAt(LINES, 20000)).toBeUndefined();
  });

  it("hands over to the next line at its real start, not after the last one's tail", () => {
    const back: LyricLine[] = [
      line({ n: 0, start_ms: 1000, end_ms: 4000 }),
      line({ n: 1, start_ms: 4000, end_ms: 7000 }),
    ];
    expect(lineAt(back, 3900)?.n).toBe(0);
    expect(lineAt(back, 4200)?.n).toBe(1);
    expect(lineAt(back, 7400)?.n).toBe(1);
  });

  it("says how many lines were sung and opens the timed sheet", async () => {
    const { p, seek } = player();
    render(<LyricCheckPanel track={TRACK} player={p} onNewSeed={() => undefined} />);
    const chip = await screen.findByRole("button", { name: /Lyrics 67% · 1 skipped/ });
    expect(screen.queryByText("The kettle sings")).toBeNull();
    fireEvent.click(chip);
    expect(chip).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("Verse 1")).toBeInTheDocument();
    expect(screen.getByText("heard: “stray awhile”")).toBeInTheDocument();
    expect(screen.getByText("skipped")).toBeInTheDocument();
    fireEvent.click(screen.getByText("The kettle sings"));
    expect(seek).toHaveBeenCalledWith(TRACK, 6.2);
    // A skipped line has no time to seek to.
    expect(screen.getByText("Don't go").closest("button")).toBeDisabled();
    expect(screen.getByText("1 line wasn't sung")).toBeInTheDocument();
  });

  it("highlights the line being played", async () => {
    const { p } = player({ id: TRACK.id, playing: true, t: 28 });
    render(<LyricCheckPanel track={TRACK} player={p} />);
    fireEvent.click(await screen.findByRole("button", { name: /Lyrics/ }));
    expect(screen.getByText("Stay a while").closest("button")).toHaveAttribute(
      "aria-current",
      "true",
    );
  });

  it("offers a new seed in the launcher when lines were skipped", async () => {
    const onNewSeed = vi.fn();
    render(<LyricCheckPanel track={TRACK} player={player().p} onNewSeed={onNewSeed} />);
    fireEvent.click(await screen.findByRole("button", { name: /Lyrics/ }));
    fireEvent.click(screen.getByRole("button", { name: /New seed/ }));
    expect(onNewSeed).toHaveBeenCalled();
  });

  it("is teal with no skipped lines", async () => {
    vi.spyOn(api, "getMusicLyrics").mockResolvedValue({
      ...DONE,
      lines: LINES.slice(0, 1),
    });
    render(<LyricCheckPanel track={TRACK} player={player().p} />);
    expect(await screen.findByRole("button", { name: "Lyrics 100%" })).toHaveClass("ok");
  });

  it("polls while the box is still listening", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const get = vi
      .spyOn(api, "getMusicLyrics")
      .mockResolvedValueOnce({ version: 1, state: "running" })
      .mockResolvedValue(DONE);
    render(<LyricCheckPanel track={TRACK} player={player().p} />);
    expect(await screen.findByText("Checking lyrics")).toBeInTheDocument();
    await act(async () => {
      vi.advanceTimersByTime(3100);
    });
    expect(await screen.findByRole("button", { name: /Lyrics 67%/ })).toBeInTheDocument();
    expect(get).toHaveBeenCalledTimes(2);
  });

  it("says why a check failed and checks again on request", async () => {
    vi.spyOn(api, "getMusicLyrics")
      .mockResolvedValueOnce({ version: 1, state: "failed", error: "Transcribing took too long." })
      .mockResolvedValue(DONE);
    const again = vi
      .spyOn(api, "checkMusicLyrics")
      .mockResolvedValue({ version: 1, state: "running" });
    render(<LyricCheckPanel track={TRACK} player={player().p} />);
    expect(await screen.findByText("Transcribing took too long.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Check again/ }));
    await waitFor(() => expect(again).toHaveBeenCalledWith(TRACK.id));
    expect(await screen.findByRole("button", { name: /Lyrics 67%/ })).toBeInTheDocument();
  });

  it("shows nothing for an instrumental, a loop, or a track never checked", async () => {
    const get = vi.spyOn(api, "getMusicLyrics").mockResolvedValue({ version: 1, state: "none" });
    const { container, rerender } = render(
      <LyricCheckPanel track={{ ...TRACK, lyrics: "[Instrumental]" }} player={player().p} />,
    );
    rerender(<LyricCheckPanel track={{ ...TRACK, loopBars: 8 }} player={player().p} />);
    expect(get).not.toHaveBeenCalled();
    rerender(<LyricCheckPanel track={TRACK} player={player().p} />);
    await waitFor(() => expect(get).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });

  it("highlights nothing while another track plays", async () => {
    const { p } = player({ id: "another-track", playing: true, t: 28 });
    render(<LyricCheckPanel track={TRACK} player={p} />);
    fireEvent.click(await screen.findByRole("button", { name: /Lyrics/ }));
    expect(screen.getByText("Stay a while").closest("button")).not.toHaveAttribute("aria-current");
  });

  it("keeps polling through a failed read while the box listens", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.spyOn(api, "getMusicLyrics")
      .mockResolvedValueOnce({ version: 1, state: "running" })
      .mockRejectedValueOnce(new ApiError(502, "bad gateway"))
      .mockResolvedValue(DONE);
    render(<LyricCheckPanel track={TRACK} player={player().p} />);
    expect(await screen.findByText("Checking lyrics")).toBeInTheDocument();
    await act(async () => {
      vi.advanceTimersByTime(3100);
    });
    expect(screen.getByText("Checking lyrics")).toBeInTheDocument();
    await act(async () => {
      vi.advanceTimersByTime(3100);
    });
    expect(await screen.findByRole("button", { name: /Lyrics 67%/ })).toBeInTheDocument();
  });

  it("asks again when the very first read fails", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.spyOn(api, "getMusicLyrics")
      .mockRejectedValueOnce(new ApiError(502, "bad gateway"))
      .mockResolvedValue({ version: 1, state: "running" });
    render(<LyricCheckPanel track={TRACK} player={player().p} />);
    await waitFor(() => expect(api.getMusicLyrics).toHaveBeenCalledTimes(1));
    await act(async () => {
      await Promise.resolve();
    });
    await act(async () => {
      vi.advanceTimersByTime(3100);
    });
    expect(await screen.findByText("Checking lyrics")).toBeInTheDocument();
  });

  it("stops polling once done and on unmount", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const get = vi
      .spyOn(api, "getMusicLyrics")
      .mockResolvedValueOnce({ version: 1, state: "running" })
      .mockResolvedValue(DONE);
    const { unmount } = render(<LyricCheckPanel track={TRACK} player={player().p} />);
    await screen.findByText("Checking lyrics");
    unmount();
    await act(async () => {
      vi.advanceTimersByTime(10_000);
    });
    expect(get).toHaveBeenCalledTimes(1);
  });

  it("names why a check couldn't start", async () => {
    vi.spyOn(api, "getMusicLyrics").mockResolvedValueOnce({
      version: 1,
      state: "failed",
      error: "Transcribing took too long.",
    });
    vi.spyOn(api, "checkMusicLyrics").mockRejectedValue(
      new ApiError(503, "the box has no speech recognizer to hear the track with"),
    );
    render(<LyricCheckPanel track={TRACK} player={player().p} />);
    fireEvent.click(await screen.findByRole("button", { name: /Check again/ }));
    expect(
      await screen.findByText("the box has no speech recognizer to hear the track with"),
    ).toBeInTheDocument();
  });

  it("keeps the chip showing while a check runs again", async () => {
    let finish: (v: LyricCheck) => void = () => undefined;
    vi.spyOn(api, "getMusicLyrics")
      .mockResolvedValueOnce({ version: 1, state: "failed", error: "x" })
      .mockImplementation(
        () =>
          new Promise<LyricCheck>((r) => {
            finish = r;
          }),
      );
    vi.spyOn(api, "checkMusicLyrics").mockResolvedValue({ version: 1, state: "running" });
    render(<LyricCheckPanel track={TRACK} player={player().p} />);
    fireEvent.click(await screen.findByRole("button", { name: /Check again/ }));
    await waitFor(() => expect(api.getMusicLyrics).toHaveBeenCalledTimes(2));
    expect(screen.getByText("Checking lyrics")).toBeInTheDocument();
    await act(async () => finish(DONE));
    expect(await screen.findByRole("button", { name: /Lyrics 67%/ })).toBeInTheDocument();
  });

  it("takes a check it is handed instead of fetching its own", () => {
    render(
      <LyricCheckPanel
        track={TRACK}
        player={player().p}
        lyric={{ check: DONE, recheck: () => undefined }}
        startOpen
      />,
    );
    expect(screen.getByRole("button", { name: /Lyrics 67%/ })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
    expect(api.getMusicLyrics).not.toHaveBeenCalled();
  });
});

describe("lyric window", () => {
  afterEach(cleanup);

  function shown(t: number | null) {
    const p = t === null ? player().p : player({ id: TRACK.id, playing: true, t }).p;
    const onOpen = vi.fn();
    render(<LyricWindow track={TRACK} player={p} lines={LINES} onOpen={onOpen} />);
    return onOpen;
  }

  it("rests on the first line, unlit, before the song reaches it", () => {
    shown(null);
    const box = screen.getByRole("button", { name: "Open the lyric sheet" });
    expect(box.querySelector(".lyw-line.now")).toBeNull();
    expect(box.querySelector<HTMLElement>(".lyw-track")?.style.transform).toBe("translateY(-0px)");
  });

  it("rolls up to the line being sung and keeps it lit between lines", () => {
    shown(20);
    const box = screen.getByRole("button", {
      name: "Lyrics: The kettle sings. Open the lyric sheet",
    });
    expect(box.querySelector(".lyw-line.now")).toHaveTextContent("The kettle sings");
    cleanup();
    shown(28);
    const later = screen.getByRole("button", { name: /Stay a while/ });
    expect(later.querySelector<HTMLElement>(".lyw-track")?.style.transform).toBe(
      "translateY(-30px)",
    );
  });

  it("leaves out a skipped line and opens the sheet on a tap", () => {
    const onOpen = shown(null);
    const box = screen.getByRole("button", { name: "Open the lyric sheet" });
    expect(box).not.toHaveTextContent("Don't go");
    fireEvent.click(box);
    expect(onOpen).toHaveBeenCalled();
  });

  it("draws nothing when no line was heard", () => {
    const { container } = render(
      <LyricWindow
        track={TRACK}
        player={player().p}
        lines={[LINES[2] as LyricLine]}
        onOpen={() => undefined}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });
});
