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

  it("puts the touch controls under the desktop only while the owner has control", async () => {
    vi.spyOn(api, "coderVncTicket").mockResolvedValue("tkt");
    render(<DesktopPane sid={SID} onNotRunning={vi.fn()} />);
    await waitFor(frameOf);
    const post = vi.spyOn(frameOf().contentWindow as Window, "postMessage");
    fromFrame({ kind: "connected" });
    expect(screen.queryByRole("button", { name: "Left" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Take control" }));
    fireEvent.click(screen.getByRole("button", { name: "Left" }));
    expect(post).toHaveBeenLastCalledWith({ click: "left" }, "*");
    fireEvent.click(screen.getByRole("button", { name: "Right" }));
    expect(post).toHaveBeenLastCalledWith({ click: "right" }, "*");
    fireEvent.click(screen.getByRole("button", { name: "Hold · drag" }));
    expect(post).toHaveBeenLastCalledWith({ hold: true }, "*");
    const letGo = screen.getByRole("button", { name: "Let go" });
    expect(letGo).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(letGo);
    expect(post).toHaveBeenLastCalledWith({ hold: false }, "*");
    fireEvent.click(screen.getByRole("button", { name: "Pointer: trackpad" }));
    expect(post).toHaveBeenLastCalledWith({ mode: "tap" }, "*");
    expect(screen.getByRole("button", { name: "Pointer: tap to click" })).toHaveTextContent("Tap");
    fireEvent.click(screen.getByRole("button", { name: "Give back control" }));
    expect(screen.queryByRole("button", { name: "Left" })).toBeNull();
  });

  it("shows how far the owner pinched in and fits back on a tap", async () => {
    vi.spyOn(api, "coderVncTicket").mockResolvedValue("tkt");
    render(<DesktopPane sid={SID} onNotRunning={vi.fn()} />);
    await waitFor(frameOf);
    const post = vi.spyOn(frameOf().contentWindow as Window, "postMessage");
    fromFrame({ kind: "connected" });
    fromFrame({ kind: "zoom", level: 2.5 });
    fromFrame({ kind: "zoom", level: 99 });
    const fit = screen.getByRole("button", { name: "Zoom to fit" });
    expect(fit).toHaveTextContent("2.5× · Fit");
    fireEvent.click(fit);
    expect(post).toHaveBeenLastCalledWith({ fit: true }, "*");
    fromFrame({ kind: "zoom", level: 1 });
    expect(screen.queryByRole("button", { name: "Zoom to fit" })).toBeNull();
  });

  it("tells a new frame the pointer mode the owner picked", async () => {
    vi.spyOn(api, "coderVncTicket").mockResolvedValue("tkt");
    render(<DesktopPane sid={SID} onNotRunning={vi.fn()} startInControl />);
    await waitFor(frameOf);
    fromFrame({ kind: "connected" });
    fireEvent.click(screen.getByRole("button", { name: "Pointer: trackpad" }));
    fromFrame({ kind: "closed", code: 1006 });
    fireEvent.click(screen.getByRole("button", { name: "Reconnect" }));
    await waitFor(frameOf);
    const post = vi.spyOn(frameOf().contentWindow as Window, "postMessage");
    fromFrame({ kind: "connected" });
    expect(post).toHaveBeenCalledWith({ mode: "tap" }, "*");
    expect(post).toHaveBeenLastCalledWith({ control: true }, "*");
  });

  it("types what the keyboard box gains, and undoes what it loses", async () => {
    vi.spyOn(api, "coderVncTicket").mockResolvedValue("tkt");
    render(<DesktopPane sid={SID} onNotRunning={vi.fn()} startInControl />);
    await waitFor(frameOf);
    const post = vi.spyOn(frameOf().contentWindow as Window, "postMessage");
    fromFrame({ kind: "connected" });
    fireEvent.click(screen.getByRole("button", { name: "Keyboard" }));
    const box = screen.getByLabelText("Type on the desktop");
    expect(box).toHaveFocus();
    const keys = () => post.mock.calls.map((c) => (c[0] as { key?: number }).key).filter(Boolean);
    fireEvent.change(box, { target: { value: "hé" } });
    // A correction: the phone swaps the word's end.
    fireEvent.change(box, { target: { value: "hi" } });
    fireEvent.change(box, { target: { value: "hi✓" } });
    expect(keys()).toEqual([0x68, 0xe9, 0xff08, 0x69, 0x01000000 + 0x2713]);
    post.mockClear();
    fireEvent.keyDown(box, { key: "Enter" });
    expect(keys()).toEqual([0xff0d]);
    expect((box as HTMLTextAreaElement).value).toBe("");
    post.mockClear();
    fireEvent.keyDown(box, { key: "Backspace" });
    fireEvent.keyDown(box, { key: "a" });
    fireEvent.keyDown(box, { key: "Escape" });
    expect(keys()).toEqual([0xff08, 0xff1b]);
    fireEvent.change(box, { target: { value: "x" } });
    fireEvent.blur(box);
    post.mockClear();
    fireEvent.change(box, { target: { value: "y" } });
    expect(keys()).toEqual([0x79]);
    post.mockClear();
    fireEvent.change(box, { target: { value: "y😀" } });
    fireEvent.change(box, { target: { value: "y😃" } });
    fireEvent.change(box, { target: { value: "y" } });
    expect(keys()).toEqual([0x0101f600, 0xff08, 0x0101f603, 0xff08]);
  });

  it("starts the keyboard box afresh after control comes back", async () => {
    vi.spyOn(api, "coderVncTicket").mockResolvedValue("tkt");
    render(<DesktopPane sid={SID} onNotRunning={vi.fn()} startInControl />);
    await waitFor(frameOf);
    const post = vi.spyOn(frameOf().contentWindow as Window, "postMessage");
    fromFrame({ kind: "connected" });
    fireEvent.change(screen.getByLabelText("Type on the desktop"), { target: { value: "abc" } });
    fireEvent.click(screen.getByRole("button", { name: "Give back control" }));
    fireEvent.click(screen.getByRole("button", { name: "Take control" }));
    post.mockClear();
    fireEvent.change(screen.getByLabelText("Type on the desktop"), { target: { value: "d" } });
    const keys = post.mock.calls.map((c) => (c[0] as { key?: number }).key).filter(Boolean);
    expect(keys).toEqual([0x64]);
  });
});
