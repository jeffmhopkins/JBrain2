import { renderHook } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { parseOpenTarget, useNativeOpen, useNativeViewing } from "./nativeOpen";

const SID = "0b8f4a2e-1c3d-4e5f-8a9b-0c1d2e3f4a5b";

describe("parseOpenTarget", () => {
  it("reads every target the box mints", () => {
    expect(parseOpenTarget(`chat:${SID}`)).toEqual({ kind: "chat", id: SID });
    expect(parseOpenTarget("task:radio-42")).toEqual({ kind: "task", id: "radio-42" });
    expect(parseOpenTarget("camera:a1b2c3d4e5f6")).toEqual({
      kind: "camera",
      camera: "a1b2c3d4e5f6",
      event: null,
    });
    expect(parseOpenTarget(`camera:a1b2c3d4e5f6:${SID}`)).toEqual({
      kind: "camera",
      camera: "a1b2c3d4e5f6",
      event: SID,
    });
    expect(parseOpenTarget("screen:ops")).toEqual({ kind: "screen", screen: "ops" });
    expect(parseOpenTarget("screen:alarms")).toBeNull();
  });

  it("refuses anything the box would not mint", () => {
    for (const bad of [
      "",
      "chat:",
      `chat:${SID}x`,
      `chat:${SID.toUpperCase()}`,
      "task:",
      `task:${"a".repeat(65)}`,
      "task:a/b",
      "camera:A1B2C3D4E5F6",
      "camera:a1b2c3",
      "screen:settings",
      "javascript:alert(1)",
      `x chat:${SID}`,
      42,
      null,
    ]) {
      expect(parseOpenTarget(bad)).toBeNull();
    }
  });
});

describe("useNativeOpen", () => {
  it("publishes the bridge, hands it parsed targets and withdraws it on unmount", () => {
    const onOpen = vi.fn();
    const { unmount } = renderHook(() => useNativeOpen(true, onOpen));
    expect(window.__jbrainOpen?.(`chat:${SID}`)).toBe(true);
    expect(onOpen).toHaveBeenCalledWith({ kind: "chat", id: SID });
    expect(window.__jbrainOpen?.("screen:nowhere")).toBe(false);
    expect(onOpen).toHaveBeenCalledTimes(1);
    unmount();
    expect(window.__jbrainOpen).toBeUndefined();
  });

  it("always reaches the latest handler", () => {
    const first = vi.fn();
    const second = vi.fn();
    const { rerender } = renderHook(({ h }) => useNativeOpen(true, h), {
      initialProps: { h: first },
    });
    rerender({ h: second });
    window.__jbrainOpen?.("screen:ops");
    expect(first).not.toHaveBeenCalled();
    expect(second).toHaveBeenCalledWith({ kind: "screen", screen: "ops" });
  });

  it("acts on a cold-start target in the URL once signed in, and clears it", () => {
    window.history.replaceState(null, "", `/#open=${encodeURIComponent(`chat:${SID}`)}`);
    const onOpen = vi.fn();
    const { rerender } = renderHook(({ ready }) => useNativeOpen(ready, onOpen), {
      initialProps: { ready: false },
    });
    expect(onOpen).not.toHaveBeenCalled();
    rerender({ ready: true });
    expect(onOpen).toHaveBeenCalledWith({ kind: "chat", id: SID });
    expect(window.location.hash).toBe("");
  });

  it("drops a malformed URL target", () => {
    window.history.replaceState(null, "", "/#open=%E0%A4%A");
    const onOpen = vi.fn();
    renderHook(() => useNativeOpen(true, onOpen));
    expect(onOpen).not.toHaveBeenCalled();
    expect(window.location.hash).toBe("");
  });

  it("holds a tap that lands before sign-in and acts on it once signed in", () => {
    const onOpen = vi.fn();
    const { rerender } = renderHook(({ ready }) => useNativeOpen(ready, onOpen), {
      initialProps: { ready: false },
    });
    expect(window.__jbrainOpen?.("screen:ops")).toBe(true);
    expect(onOpen).not.toHaveBeenCalled();
    rerender({ ready: true });
    expect(onOpen).toHaveBeenCalledExactlyOnceWith({ kind: "screen", screen: "ops" });
  });
});

describe("useNativeViewing", () => {
  it("tells the app the chat on screen, and none once it leaves", () => {
    const told = vi.fn();
    window.__jbrainViewing = told;
    const { rerender, unmount } = renderHook(({ id }) => useNativeViewing(id), {
      initialProps: { id: SID as string | null },
    });
    expect(told).toHaveBeenLastCalledWith(SID);
    rerender({ id: null });
    expect(told).toHaveBeenLastCalledWith("");
    rerender({ id: SID });
    unmount();
    expect(told).toHaveBeenLastCalledWith("");
    window.__jbrainViewing = undefined;
  });

  it("is a no-op outside the app", () => {
    window.__jbrainViewing = undefined;
    expect(() => renderHook(() => useNativeViewing(SID)).unmount()).not.toThrow();
  });
});
