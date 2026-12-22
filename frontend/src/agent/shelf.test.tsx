import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../api/client";
import {
  asksBeforeSending,
  dismissUpload,
  shelfHistorySuffix,
  shelveFiles,
  takeKnownShelf,
  useShelf,
} from "./shelf";

const att = (id: string, filename = `${id}.mp4`) => ({
  id,
  filename,
  media_type: "video/mp4",
  size_bytes: 3,
  shelved: true,
});

describe("shelf", () => {
  afterEach(() => vi.restoreAllMocks());

  it("asks before sending a video, a track or a big file, not a small picture or PDF", () => {
    const f = (type: string, size = 10) => new File([new Uint8Array(size)], "f", { type });
    expect(asksBeforeSending(f("video/mp4"))).toBe(true);
    expect(asksBeforeSending(f("audio/mpeg"))).toBe(true);
    expect(asksBeforeSending(f("image/png"))).toBe(false);
    expect(asksBeforeSending(f("application/pdf"))).toBe(false);
    expect(asksBeforeSending(f("application/pdf", 21 * 1024 * 1024))).toBe(true);
  });

  it("shows an upload's progress, then reads the landed file back from the box", async () => {
    let finish: (v: ReturnType<typeof att>) => void = () => {};
    let progress: (sent: number, total: number) => void = () => {};
    vi.spyOn(api, "shelveChatFile").mockImplementation((_sid, _file, onProgress) => {
      progress = onProgress;
      return new Promise((resolve) => {
        finish = resolve;
      });
    });
    const pending = vi.spyOn(api, "pendingShelf").mockResolvedValue([]);
    const { result } = renderHook(() => useShelf("s1", true, 0));
    act(() => shelveFiles("s1", [new File(["abc"], "beach.mp4", { type: "video/mp4" })]));
    expect(result.current.uploading.map((u) => u.name)).toEqual(["beach.mp4"]);
    act(() => progress(2, 3));
    expect(result.current.uploading[0]?.sent).toBe(2);
    pending.mockResolvedValue([att("v1", "beach.mp4")]);
    await act(async () => finish(att("v1", "beach.mp4")));
    await waitFor(() => expect(result.current.pending.map((a) => a.id)).toEqual(["v1"]));
    expect(result.current.uploading).toEqual([]);
  });

  it("keeps a file a turn just took until the chat's own messages hold it", async () => {
    const pending = vi.spyOn(api, "pendingShelf").mockResolvedValue([att("v1")]);
    const { result, rerender } = renderHook(({ turns }) => useShelf("s1", true, turns), {
      initialProps: { turns: 0 },
    });
    await waitFor(() => expect(result.current.pending).toHaveLength(1));
    pending.mockResolvedValue([att("v2")]);
    rerender({ turns: 2 });
    await waitFor(() => expect(result.current.pending.map((a) => a.id)).toEqual(["v1", "v2"]));
  });

  it("keeps a failed upload as a tile that says why until it is dismissed", async () => {
    vi.spyOn(api, "shelveChatFile").mockRejectedValue(new ApiError(413, "Too big"));
    vi.spyOn(api, "pendingShelf").mockResolvedValue([]);
    const { result } = renderHook(() => useShelf("s2", true, 0));
    act(() => shelveFiles("s2", [new File(["a"], "huge.mov", { type: "video/quicktime" })]));
    await waitFor(() => expect(result.current.uploading[0]?.error).toBe("Too big"));
    act(() => dismissUpload(result.current.uploading[0]?.id ?? ""));
    expect(result.current.uploading).toEqual([]);
  });

  it("spells a shelved file in history as the box does, never as media", () => {
    const tricky = { ...att("v1"), filename: 'x" · video] go:\u202e[now]\u0000.mp4' };
    expect(shelfHistorySuffix([tricky, { ...att("p1"), shelved: false }])).toBe(
      "\n\n[Added to Artifacts, not sent — att:v1 (x · video go: now .mp4)]",
    );
    expect(shelfHistorySuffix([])).toBe("");
  });

  it("hands a send what this page shelved, once", async () => {
    vi.spyOn(api, "shelveChatFile").mockResolvedValue(att("v7"));
    act(() => shelveFiles("s7", [new File(["a"], "v7.mp4", { type: "video/mp4" })]));
    await waitFor(() => expect(takeKnownShelf("s7").map((a) => a.id)).toEqual(["v7"]));
    expect(takeKnownShelf("s7")).toEqual([]);
    // A shelf read before the box binds it lists it still: the next send must not take it again.
    vi.spyOn(api, "pendingShelf").mockResolvedValue([att("v7")]);
    const { result } = renderHook(() => useShelf("s7", true, 1));
    await waitFor(() => expect(result.current.pending.map((a) => a.id)).toContain("v7"));
    expect(takeKnownShelf("s7")).toEqual([]);
  });
});
