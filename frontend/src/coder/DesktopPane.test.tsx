import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../api/client";
import { CONNECT_TIMEOUT_MS, DesktopPane } from "./DesktopPane";

const SID = "abcdefghijk";

afterEach(() => vi.restoreAllMocks());

function frameOf(): HTMLIFrameElement {
  return screen.getByTitle("Session desktop") as HTMLIFrameElement;
}

function fromFrame(data: unknown, source?: unknown) {
  act(() => {
    window.dispatchEvent(
      new MessageEvent("message", {
        data,
        source: (source ?? frameOf().contentWindow) as Window,
      }),
    );
  });
}

describe("DesktopPane", () => {
  it("frames the viewer sandboxed, with the ticket in the fragment", async () => {
    vi.spyOn(api, "coderVncTicket").mockResolvedValue("tkt");
    render(<DesktopPane sid={SID} onNotRunning={vi.fn()} />);
    const frame = await waitFor(frameOf);
    expect(frame.getAttribute("sandbox")).toBe("allow-scripts");
    expect(frame.getAttribute("src")).toBe(`/coder-vnc.html#sid=${SID}&t=tkt`);
    expect(screen.getByText("Connecting…")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Take control" })).toBeDisabled();
  });

  it("goes live, and hands control to the owner and back", async () => {
    vi.spyOn(api, "coderVncTicket").mockResolvedValue("tkt");
    render(<DesktopPane sid={SID} onNotRunning={vi.fn()} />);
    await waitFor(frameOf);
    const post = vi.spyOn(frameOf().contentWindow as Window, "postMessage");
    fromFrame({ kind: "connected" });
    expect(screen.getByText("Watching")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Take control" }));
    expect(post).toHaveBeenLastCalledWith({ control: true }, "*");
    expect(screen.getByText("You have control")).toBeInTheDocument();
    expect(screen.getByText(/Never type a password/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Give back control" }));
    expect(post).toHaveBeenLastCalledWith({ control: false }, "*");
  });

  it("believes nothing from another window or in another shape", async () => {
    vi.spyOn(api, "coderVncTicket").mockResolvedValue("tkt");
    render(<DesktopPane sid={SID} onNotRunning={vi.fn()} />);
    await waitFor(frameOf);
    fromFrame({ kind: "connected" }, window);
    fromFrame({ kind: "closed", code: "<img>" });
    expect(screen.getByText("Connecting…")).toBeInTheDocument();
  });

  it.each([
    [4429, "already open in two places"],
    [4401, "could not sign in"],
    [1006, "The desktop view closed."],
  ])("words close %i itself and reconnects with a new ticket", async (code, words) => {
    const ticket = vi.spyOn(api, "coderVncTicket").mockResolvedValue("tkt");
    render(<DesktopPane sid={SID} onNotRunning={vi.fn()} />);
    await waitFor(frameOf);
    fromFrame({ kind: "closed", code });
    expect(screen.getByText(new RegExp(words))).toBeInTheDocument();
    expect(screen.queryByTitle("Session desktop")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Reconnect" }));
    await waitFor(frameOf);
    expect(ticket).toHaveBeenCalledTimes(2);
  });

  it("re-reads the session when the api says it is not running", async () => {
    vi.spyOn(api, "coderVncTicket").mockResolvedValue("tkt");
    const onNotRunning = vi.fn();
    render(<DesktopPane sid={SID} onNotRunning={onNotRunning} />);
    await waitFor(frameOf);
    fromFrame({ kind: "closed", code: 4404 });
    expect(onNotRunning).toHaveBeenCalled();
    expect(screen.getByText(/not running with the desktop/)).toBeInTheDocument();
  });

  it("shows a refused ticket as the api said it", async () => {
    vi.spyOn(api, "coderVncTicket").mockRejectedValue(
      new ApiError(409, "the session is not running a desktop"),
    );
    render(<DesktopPane sid={SID} onNotRunning={vi.fn()} />);
    expect(await screen.findByText("the session is not running a desktop")).toBeInTheDocument();
  });

  it("gives up on a frame that never reports", async () => {
    vi.useFakeTimers();
    try {
      vi.spyOn(api, "coderVncTicket").mockResolvedValue("tkt");
      render(<DesktopPane sid={SID} onNotRunning={vi.fn()} />);
      await act(async () => {});
      expect(frameOf()).toBeInTheDocument();
      act(() => {
        vi.advanceTimersByTime(CONNECT_TIMEOUT_MS);
      });
      expect(screen.getByText(/did not answer/)).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Reconnect" })).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("drops a ticket that lands after it unmounts", async () => {
    let resolve: (t: string) => void = () => {};
    vi.spyOn(api, "coderVncTicket").mockReturnValue(
      new Promise((r) => {
        resolve = r;
      }),
    );
    const { unmount } = render(<DesktopPane sid={SID} onNotRunning={vi.fn()} />);
    unmount();
    await act(async () => resolve("late"));
  });
});
