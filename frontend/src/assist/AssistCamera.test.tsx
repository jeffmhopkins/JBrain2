import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { AssistCamera } from "./AssistCamera";

describe("AssistCamera", () => {
  it("keeps the viewfinder hidden until its first frame plays", async () => {
    const camera = vi.fn(async () => ({ stream: null, stop: vi.fn(), grab: vi.fn() }));
    render(
      <AssistCamera
        grab={{ current: null }}
        onClose={() => undefined}
        onFail={() => undefined}
        camera={camera as never}
      />,
    );
    await act(async () => undefined);
    const video = screen.getByLabelText("Viewfinder");
    expect(video.classList.contains("on")).toBe(false);
    fireEvent.playing(video);
    expect(video.classList.contains("on")).toBe(true);
  });
});
