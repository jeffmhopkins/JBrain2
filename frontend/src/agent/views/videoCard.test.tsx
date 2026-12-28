import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ApiError,
  type CastSendResult,
  type CastTv,
  type GeneratedVideoStatus,
  type ShareItem,
  api,
} from "../../api/client";
import { ShareModeContext } from "../shareMode";
import { ToolView } from "./registry";
import { LOST_POLL_MS, MAX_POLL_FAILURES, VIDEO_POLL_MS } from "./videoCard";

const ID = "0a1b2c3d-0000-4000-8000-0000000000aa";

function card(over: Partial<GeneratedVideoStatus> = {}): GeneratedVideoStatus {
  return {
    video_id: ID,
    title: "Starport at dusk",
    status: "ready",
    progress: 1,
    frames_done: 900,
    frames_total: 900,
    duration_s: 30,
    width: 1920,
    height: 1080,
    fps: 30,
    size_bytes: 12 * 1024 * 1024,
    source_size_bytes: null,
    quality: "standard",
    recipe: "slideshow",
    error: null,
    audio: null,
    ...over,
  };
}

function show(data: GeneratedVideoStatus) {
  return render(
    <ToolView
      payload={{
        view: "generated_video",
        surface: "inline",
        data: data as unknown as Record<string, unknown>,
        refs: [],
      }}
    />,
  );
}

const shareItem: ShareItem = {
  id: "s1",
  slug: "abc",
  title: "Starport at dusk",
  kind: "video",
  filename: "starport.mp4",
  media_type: "video/mp4",
  size_bytes: 1,
  url: "https://box.example/s/abc/",
  created_at: "",
  last_viewed_at: null,
  view_count: 0,
};

describe("generated_video card", () => {
  beforeEach(() => {
    vi.spyOn(api, "getGeneratedVideo").mockRejectedValue(new Error("not asked in this test"));
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.restoreAllMocks();
    Reflect.deleteProperty(navigator, "share");
    Reflect.deleteProperty(navigator, "clipboard");
  });

  it("plays a ready video from the owner routes, with its poster and frame", () => {
    const { container } = show(card());
    const video = container.querySelector("video");
    expect(video).not.toBeNull();
    expect(video?.getAttribute("src")).toBe(`/api/videos/${ID}/video`);
    expect(video?.getAttribute("poster")).toBe(`/api/videos/${ID}/poster`);
    expect(video?.hasAttribute("controls")).toBe(true);
    expect(video?.hasAttribute("playsinline")).toBe(true);
    expect(screen.getByText("Starport at dusk")).toBeInTheDocument();
    expect(screen.getByText("0:30", { selector: "b" })).toBeInTheDocument();
    expect(screen.getByText("1920×1080")).toBeInTheDocument();
    expect(screen.getByText("12.0 MB")).toBeInTheDocument();
    expect(screen.getByText("full quality")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Render full quality/ })).toBeNull();
    expect(api.getGeneratedVideo).not.toHaveBeenCalled();
  });

  it("downloads through the download route, one file when the stream is the render", () => {
    show(card());
    const link = screen.getByRole("link", { name: "Download" });
    expect(link.getAttribute("href")).toBe(`/api/videos/${ID}/download`);
    expect(link.getAttribute("download")).toBe("starport-at-dusk.mp4");
    expect(screen.getByText("12.0 MB")).toBeInTheDocument();
  });

  it("streams the lighter file and offers the full-quality original by its size", () => {
    const { container } = show(card({ source_size_bytes: 371 * 1024 * 1024 }));
    expect(container.querySelector("video")?.getAttribute("src")).toBe(`/api/videos/${ID}/video`);
    const link = screen.getByRole("link", { name: "Download original · 371 MB" });
    expect(link.getAttribute("href")).toBe(`/api/videos/${ID}/download`);
    expect(screen.getByText("12.0 MB stream")).toBeInTheDocument();
  });

  it("shows the render's loudness, and what was off about its sound", () => {
    const fine = { lufs: -16.2, true_peak_dbtp: -1.3, ok: true, notes: [] };
    show(card({ audio: fine }));
    expect(screen.getByText("-16.2 LUFS")).toBeInTheDocument();
    expect(screen.queryByText(/^Sound:/)).toBeNull();
    cleanup();
    const notes = ["loud at 1:42 (-9.0 LUFS)", "peaks at 0.2 dBTP, over -1"];
    show(card({ audio: { lufs: -15.1, true_peak_dbtp: 0.2, ok: false, notes } }));
    expect(
      screen.getByText("Sound: loud at 1:42 (-9.0 LUFS); peaks at 0.2 dBTP, over -1"),
    ).toBeInTheDocument();
  });

  it("follows a render in flight live until it is ready, then swaps the player in", async () => {
    vi.useFakeTimers();
    const get = vi
      .spyOn(api, "getGeneratedVideo")
      .mockResolvedValueOnce(card({ status: "rendering", progress: 0.5, frames_done: 450 }))
      .mockResolvedValueOnce(card());
    const strip = vi
      .spyOn(api, "getGeneratedVideoStrip")
      .mockResolvedValue({ fps: 30, stills: [{ t: 3, src: "data:image/jpeg;base64,AAA" }] });
    const { container } = show(
      card({ status: "rendering", progress: 0.1, frames_done: 90, duration_s: null }),
    );
    const fill = () => container.querySelector<HTMLElement>(".fb-vrender-fill")?.style.width;
    expect(container.querySelector("video")).toBeNull();
    expect(fill()).toBe("10%");
    expect(screen.getByText("0:03 of 0:30")).toBeInTheDocument();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(VIDEO_POLL_MS);
    });
    expect(fill()).toBe("50%");
    expect(container.querySelector(".fb-vrender-thumb img")).toHaveAttribute(
      "src",
      "data:image/jpeg;base64,AAA",
    );

    await act(async () => {
      await vi.advanceTimersByTimeAsync(VIDEO_POLL_MS);
    });
    expect(container.querySelector("video")).not.toBeNull();
    expect(container.querySelector(".fb-vrender")).toBeNull();
    expect(get).toHaveBeenCalledTimes(2);
    expect(get).toHaveBeenCalledWith(ID);
    // The stills came on the first ask, so the strip is not asked for again.
    expect(strip).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(VIDEO_POLL_MS * 3);
    });
    expect(get).toHaveBeenCalledTimes(2);
  });

  it("keeps asking after it loses a render, and finds it again", async () => {
    vi.useFakeTimers();
    const get = vi.spyOn(api, "getGeneratedVideo");
    for (let i = 0; i < MAX_POLL_FAILURES; i++) get.mockRejectedValueOnce(new TypeError("offline"));
    get.mockResolvedValueOnce(card({ status: "rendering", progress: 0.8, frames_done: 720 }));
    vi.spyOn(api, "getGeneratedVideoStrip").mockResolvedValue({ fps: 30, stills: [] });
    const { container } = show(card({ status: "rendering", progress: 0.1, frames_done: 90 }));

    await act(async () => {
      await vi.advanceTimersByTimeAsync(VIDEO_POLL_MS * MAX_POLL_FAILURES);
    });
    expect(screen.getByText("Lost track of the render")).toBeInTheDocument();

    // Lost, it asks on the slow beat, not the 2 s one.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(LOST_POLL_MS - 1);
    });
    expect(get).toHaveBeenCalledTimes(MAX_POLL_FAILURES);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(screen.queryByText("Lost track of the render")).toBeNull();
    expect(container.querySelector<HTMLElement>(".fb-vrender-fill")?.style.width).toBe("80%");
  });

  it("asks at once when the app comes back, without waiting out the slow poll", async () => {
    vi.useFakeTimers();
    const get = vi.spyOn(api, "getGeneratedVideo");
    for (let i = 0; i < MAX_POLL_FAILURES; i++) get.mockRejectedValueOnce(new TypeError("offline"));
    get.mockResolvedValueOnce(card());
    const { container } = show(card({ status: "rendering", progress: 0.1, frames_done: 90 }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(VIDEO_POLL_MS * MAX_POLL_FAILURES);
    });
    expect(screen.getByText("Lost track of the render")).toBeInTheDocument();

    await act(async () => {
      window.dispatchEvent(new Event("pageshow"));
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(container.querySelector("video")).not.toBeNull();
    expect(get).toHaveBeenCalledTimes(MAX_POLL_FAILURES + 1);
  });

  it("asks again at once when the app returns during a request that then fails", async () => {
    vi.useFakeTimers();
    let fail: (e: unknown) => void = () => {};
    const get = vi
      .spyOn(api, "getGeneratedVideo")
      .mockImplementationOnce(
        () =>
          new Promise<GeneratedVideoStatus>((_, reject) => {
            fail = reject;
          }),
      )
      .mockResolvedValueOnce(card());
    const { container } = show(card({ status: "rendering", progress: 0.1, frames_done: 90 }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(VIDEO_POLL_MS);
    });
    expect(get).toHaveBeenCalledTimes(1);
    await act(async () => {
      window.dispatchEvent(new Event("pageshow"));
      fail(new DOMException("aborted", "AbortError"));
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(get).toHaveBeenCalledTimes(2);
    expect(container.querySelector("video")).not.toBeNull();
  });

  it("stops asking once the row is gone", async () => {
    vi.useFakeTimers();
    const get = vi.spyOn(api, "getGeneratedVideo").mockRejectedValue(new ApiError(404, "gone"));
    show(card({ status: "rendering", progress: 0.1, frames_done: 90 }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(VIDEO_POLL_MS);
    });
    expect(screen.getByText("Lost track of the render")).toBeInTheDocument();
    await act(async () => {
      window.dispatchEvent(new Event("focus"));
      await vi.advanceTimersByTimeAsync(LOST_POLL_MS * 3);
    });
    expect(get).toHaveBeenCalledTimes(1);
  });

  it("asks nothing while the app is hidden, and picks up on return", async () => {
    vi.useFakeTimers();
    const get = vi.spyOn(api, "getGeneratedVideo").mockResolvedValue(card());
    const state = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    const { container } = show(card({ status: "rendering", progress: 0.1, frames_done: 90 }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(VIDEO_POLL_MS * 5);
    });
    expect(get).not.toHaveBeenCalled();
    state.mockReturnValue("visible");
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(get).toHaveBeenCalledTimes(1);
    expect(container.querySelector("video")).not.toBeNull();
  });

  it("says why a render failed, and offers no player or actions", () => {
    const { container } = show(
      card({ status: "failed", error: "the box restarted mid-render", size_bytes: null }),
    );
    expect(screen.getByRole("alert")).toHaveTextContent("the box restarted mid-render");
    expect(container.querySelector("video")).toBeNull();
    expect(screen.queryByRole("link", { name: /Download/ })).toBeNull();
  });

  it("shows a deliberate stop as stopped, not as a failure", () => {
    const { container } = show(
      card({
        status: "failed",
        error: "the render was stopped before it finished",
        size_bytes: null,
      }),
    );
    expect(screen.getByText("Stopped")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(container.querySelector(".bad")).toBeNull();
  });

  it("re-renders a draft at full quality and follows the new render in place", async () => {
    const NEW = "0a1b2c3d-0000-4000-8000-0000000000bb";
    const full = vi.spyOn(api, "renderVideoFullQuality").mockResolvedValue(
      card({
        video_id: NEW,
        status: "rendering",
        progress: 0,
        frames_done: 0,
        quality: "standard",
      }),
    );
    const { container } = show(card({ quality: "draft", width: 960, height: 540 }));
    expect(screen.getByText("draft")).toBeInTheDocument();
    // The file is a third the page's size; the row keeps the page's for the full render.
    expect(screen.getByText("320×180")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Render full quality/ }));
    await waitFor(() => expect(container.querySelector(".fb-vrender")).not.toBeNull());
    expect(full).toHaveBeenCalledWith(ID);
    expect(container.querySelector("video")).toBeNull();
  });

  it("says why a full render couldn't start", async () => {
    vi.spyOn(api, "renderVideoFullQuality").mockRejectedValue(
      new ApiError(409, "Another render is running."),
    );
    show(card({ quality: "draft" }));
    fireEvent.click(screen.getByRole("button", { name: /Render full quality/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Another render is running.");
  });

  it("shares by a JShare link, copied when there is no share sheet", async () => {
    const share = vi.spyOn(api, "shareGeneratedVideo").mockResolvedValue(shareItem);
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    show(card());
    fireEvent.click(screen.getByRole("button", { name: /Share/ }));
    expect(await screen.findByText("Link copied")).toBeInTheDocument();
    expect(share).toHaveBeenCalledWith(ID);
    expect(writeText).toHaveBeenCalledWith("https://box.example/s/abc/");
  });

  it("hands the link to the phone's share sheet when there is one", async () => {
    vi.spyOn(api, "shareGeneratedVideo").mockResolvedValue(shareItem);
    const sheet = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "share", { value: sheet, configurable: true });
    show(card());
    fireEvent.click(screen.getByRole("button", { name: /Share/ }));
    await waitFor(() =>
      expect(sheet).toHaveBeenCalledWith({
        title: "Starport at dusk",
        url: "https://box.example/s/abc/",
      }),
    );
  });

  it("says when the link couldn't be made", async () => {
    vi.spyOn(api, "shareGeneratedVideo").mockRejectedValue(new Error("down"));
    show(card());
    fireEvent.click(screen.getByRole("button", { name: /Share/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't make the link.");
  });

  const TVS: CastTv[] = [
    {
      id: "tv-big",
      name: "Big TV",
      model: null,
      state: "idle",
      why: "",
      castable: true,
      reading: { app_id: null, display_name: null, connected: true },
    },
    {
      id: "tv-parents",
      name: "Parents",
      model: null,
      state: "standby",
      why: "",
      castable: true,
      reading: { app_id: null, display_name: null, connected: true },
    },
  ]; // fmt: skip

  function sent(outcome: string): CastSendResult {
    return {
      sent: {
        id: "n1",
        sender: "owner",
        title: "Starport at dusk",
        body: "",
        seconds: 40,
        created_at: "",
        stopped_at: null,
        tvs: [{ tv_id: "tv-parents", name: "Parents", outcome, why: "" }],
      },
    } as CastSendResult;
  }

  it("casts a ready video to the TV picked, with none picked to start", async () => {
    vi.spyOn(api, "castTvs").mockResolvedValue({ tvs: TVS } as Awaited<
      ReturnType<typeof api.castTvs>
    >);
    const castVideo = vi.spyOn(api, "castVideo").mockResolvedValue(sent("woke"));
    show(card());
    fireEvent.click(screen.getByRole("button", { name: /Cast/ }));
    const go = await screen.findByRole("button", { name: "Pick a TV" });
    expect(go).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: /Parents/ }));
    fireEvent.click(screen.getByRole("button", { name: "Cast to Parents" }));
    expect(await screen.findByText("Cast to 1 of 1")).toBeInTheDocument();
    expect(castVideo).toHaveBeenCalledWith(ID, ["tv-parents"]);
    expect(screen.queryByRole("button", { name: "Cast to Parents" })).toBeNull();
  });

  it("keeps the pick open and says why when the box refuses", async () => {
    vi.spyOn(api, "castTvs").mockResolvedValue({ tvs: TVS } as Awaited<
      ReturnType<typeof api.castTvs>
    >);
    vi.spyOn(api, "castVideo").mockResolvedValue({
      refused: { status: 422, reason: "bad_video" },
    });
    show(card());
    fireEvent.click(screen.getByRole("button", { name: /Cast/ }));
    fireEvent.click(await screen.findByRole("button", { name: /Big TV/ }));
    fireEvent.click(screen.getByRole("button", { name: "Cast to Big TV" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("That video can't be sent to a TV.");
    expect(screen.getByRole("button", { name: "Cast to Big TV" })).toBeInTheDocument();
  });

  it("offers no Cast on a render still running", () => {
    show(card({ status: "rendering", progress: 0.4 }));
    expect(screen.queryByRole("button", { name: /^Cast$/ })).toBeNull();
  });

  it("is withheld from a shared chat", () => {
    render(
      <ShareModeContext.Provider value={true}>
        <ToolView
          payload={{
            view: "generated_video",
            surface: "inline",
            data: card() as unknown as Record<string, unknown>,
            refs: [],
          }}
        />
      </ShareModeContext.Provider>,
    );
    expect(screen.getByText("Video not included in shared chats")).toBeInTheDocument();
    expect(document.querySelector("video")).toBeNull();
  });
});
