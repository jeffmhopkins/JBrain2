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

/** The switches sit in the sheet the Cameras row opens. */
async function openRow() {
  fireEvent.click(await screen.findByRole("button", { name: /^Cameras/ }));
}

async function setup(state: ChatCameras = cams()) {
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
  await openRow();
  return { load, switchCamera, release };
}

describe("a chat's cameras", () => {
  it("says on its row how many cameras skip the ask", async () => {
    const quiet = cams();
    quiet.cameras = quiet.cameras.map((c) => ({ ...c, talk_until: null }));
    render(<ChatCamerasSection chatId="c" load={async () => quiet} />);
    expect(await screen.findByRole("button", { name: /^Cameras/ })).toHaveTextContent("1 of 2 on");
  });

  it("says on its row when this chat holds a camera's mic", async () => {
    render(<ChatCamerasSection chatId="c" load={async () => cams()} now={() => NOW} />);
    const row = await screen.findByRole("button", { name: /^Cameras/ });
    expect(row).toHaveTextContent("Mic on · 38 min left");
  });

  it("shows a switch per camera, by name, and who holds the mic", async () => {
    await setup();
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
    const { switchCamera, load } = await setup();
    fireEvent.click(await screen.findByRole("switch", { name: "Camera Living room in this chat" }));
    await waitFor(() => expect(switchCamera).toHaveBeenCalledWith("chat-1", "l", true));
    await waitFor(() => expect(load).toHaveBeenCalledTimes(2));
  });

  it("stops this chat holding a camera's mic and speaker", async () => {
    const { release } = await setup();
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
    await openRow();
    expect(screen.getByText("Cameras in this chat")).toBeInTheDocument();
    expect(screen.queryByText("Mic and speaker")).toBeNull();
    unmount();
    render(<ChatCamerasSection chatId="c" load={async () => ({ audio: true, cameras: [] })} />);
    await waitFor(() => expect(screen.queryByRole("button", { name: /^Cameras/ })).toBeNull());
  });
});
