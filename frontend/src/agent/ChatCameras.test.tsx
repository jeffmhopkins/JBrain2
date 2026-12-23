import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { ChatCameras } from "../api/client";
import { ChatCamerasSection } from "./ChatCameras";

const NOW = 1_000_000;

function cams(over: Partial<ChatCameras> = {}): ChatCameras {
  return {
    audio: true,
    cameras: [
      {
        id: "p",
        name: "Porch",
        on: true,
        until: null,
        talk_until: NOW + 38 * 60,
        talk_elsewhere: false,
      },
      {
        id: "l",
        name: "Living room",
        on: false,
        until: null,
        talk_until: null,
        talk_elsewhere: true,
      },
    ],
    ...over,
  };
}

function setup(state: ChatCameras = cams()) {
  const load = vi.fn(async () => state);
  const switchCamera = vi.fn(async () => undefined);
  const release = vi.fn(async () => undefined);
  render(
    <ChatCamerasSection
      chatId="chat-1"
      load={load}
      switchCamera={switchCamera}
      release={release}
      now={() => NOW}
    />,
  );
  return { load, switchCamera, release };
}

describe("a chat's cameras", () => {
  it("shows a switch per camera, by name, and who holds the mic", async () => {
    setup();
    const porch = await screen.findByRole("switch", { name: "Camera Porch in this chat" });
    expect(porch).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("switch", { name: "Camera Living room in this chat" })).toHaveAttribute(
      "aria-checked",
      "false",
    );
    expect(screen.getByText("this chat holds it · 38 min left")).toBeInTheDocument();
    expect(screen.getByText("another chat holds it")).toBeInTheDocument();
    expect(screen.getByText("asks you first")).toBeInTheDocument();
  });

  it("switches a camera and reloads", async () => {
    const { switchCamera, load } = setup();
    fireEvent.click(await screen.findByRole("switch", { name: "Camera Living room in this chat" }));
    await waitFor(() => expect(switchCamera).toHaveBeenCalledWith("chat-1", "l", true));
    await waitFor(() => expect(load).toHaveBeenCalledTimes(2));
  });

  it("stops this chat holding a camera's mic and speaker", async () => {
    const { release } = setup();
    fireEvent.click(
      await screen.findByRole("button", {
        name: "Stop this chat using camera Porch's mic and speaker",
      }),
    );
    await waitFor(() => expect(release).toHaveBeenCalledWith("p"));
  });

  it("hides the mic section without camera audio, and everything without cameras", async () => {
    const { unmount } = render(
      <ChatCamerasSection chatId="c" load={async () => cams({ audio: false })} />,
    );
    await screen.findByText("Cameras in this chat");
    expect(screen.queryByText("Mic and speaker")).toBeNull();
    unmount();
    render(<ChatCamerasSection chatId="c" load={async () => ({ audio: true, cameras: [] })} />);
    await waitFor(() => expect(screen.queryByText("Cameras in this chat")).toBeNull());
  });
});
