import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ShareModeContext } from "../agent/shareMode";
import { api } from "../api/client";
import { closeTopModalLayer } from "../backLayers";
import { TakeControlButton } from "./JervDesktopSheet";
import type { CoderSession } from "./types";

const SID = "abcdefghijk";

afterEach(() => vi.restoreAllMocks());

function session(over: Partial<CoderSession>): CoderSession {
  return { sid: SID, state: "running", desktop: true, ...over } as CoderSession;
}

describe("TakeControlButton", () => {
  it("opens Jerv's desktop and hands the owner control once it connects", async () => {
    vi.spyOn(api, "coderJervDesktop").mockResolvedValue({ sid: SID, session: session({}) });
    vi.spyOn(api, "coderVncTicket").mockResolvedValue("tkt");
    render(<TakeControlButton />);
    fireEvent.click(screen.getByRole("button", { name: "Take control" }));
    const frame = (await waitFor(() => screen.getByTitle("Session desktop"))) as HTMLIFrameElement;
    expect(frame.getAttribute("src")).toBe(`/coder-vnc.html#sid=${SID}&t=tkt`);
    const post = vi.spyOn(frame.contentWindow as Window, "postMessage");
    act(() => {
      window.dispatchEvent(
        new MessageEvent("message", {
          data: { kind: "connected" },
          source: frame.contentWindow as Window,
        }),
      );
    });
    expect(post).toHaveBeenLastCalledWith({ control: true }, "*");
    expect(screen.getByText("You have control")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it.each([
    [{ sid: null, session: null }, "Jerv has no desktop yet"],
    [{ sid: SID, session: session({ state: "stopped" }) }, "isn't running"],
    [{ sid: SID, session: session({ state: "creating" }) }, "still starting"],
  ])("says why there is nothing to take (%#)", async (state, words) => {
    vi.spyOn(api, "coderJervDesktop").mockResolvedValue(state);
    const ticket = vi.spyOn(api, "coderVncTicket");
    render(<TakeControlButton />);
    fireEvent.click(screen.getByRole("button", { name: "Take control" }));
    expect(await screen.findByText(new RegExp(words))).toBeInTheDocument();
    expect(ticket).not.toHaveBeenCalled();
  });

  it("closes on Escape", async () => {
    vi.spyOn(api, "coderJervDesktop").mockResolvedValue({ sid: null, session: null });
    render(<TakeControlButton />);
    fireEvent.click(screen.getByRole("button", { name: "Take control" }));
    await screen.findByRole("dialog");
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("takes one Escape for itself, not the layer under it", async () => {
    vi.spyOn(api, "coderJervDesktop").mockResolvedValue({ sid: null, session: null });
    const under = vi.fn();
    window.addEventListener("keydown", under);
    try {
      render(<TakeControlButton />);
      fireEvent.click(screen.getByRole("button", { name: "Take control" }));
      await screen.findByRole("dialog");
      fireEvent.keyDown(window, { key: "Escape" });
      expect(under).not.toHaveBeenCalled();
    } finally {
      window.removeEventListener("keydown", under);
    }
  });

  it("is the top layer for the back gesture while open", async () => {
    vi.spyOn(api, "coderJervDesktop").mockResolvedValue({ sid: null, session: null });
    render(<TakeControlButton />);
    fireEvent.click(screen.getByRole("button", { name: "Take control" }));
    await screen.findByRole("dialog");
    act(() => {
      expect(closeTopModalLayer()).toBe(true);
    });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("is not offered on a shared chat", () => {
    render(
      <ShareModeContext.Provider value={true}>
        <TakeControlButton />
      </ShareModeContext.Provider>,
    );
    expect(screen.queryByRole("button", { name: "Take control" })).toBeNull();
  });
});
