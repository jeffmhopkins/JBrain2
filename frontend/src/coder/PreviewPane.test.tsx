import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../api/client";
import { PreviewPane } from "./PreviewPane";
import type { CoderPreviewState } from "./types";

const SID = "abcdefghijk";
const HOST = "0123456789abcdef-coder.box.example";
const ENTER = `https://${HOST}/.jbrain-preview/enter?t=tok`;

afterEach(() => vi.restoreAllMocks());

function state(over: Partial<CoderPreviewState> = {}): CoderPreviewState {
  return { on: false, port: null, available: true, listening: [5173, 5174], ...over };
}

function on(port = 5173) {
  return { on: true as const, port, host: HOST, enter_url: ENTER };
}

function frameOf(): HTMLIFrameElement {
  return screen.getByTitle("Session preview") as HTMLIFrameElement;
}

describe("PreviewPane", () => {
  it("is off until turned on, then frames the one-time address, sandboxed", async () => {
    vi.spyOn(api, "coderPreview").mockResolvedValue(state());
    const turnOn = vi.spyOn(api, "coderPreviewOn").mockResolvedValue(on(5174));
    render(<PreviewPane sid={SID} full={false} onFull={vi.fn()} />);
    expect(await screen.findByText("Preview is off")).toBeInTheDocument();
    expect(screen.queryByTitle("Session preview")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Serving on 5174/ }));
    fireEvent.click(screen.getByRole("button", { name: "Turn on preview" }));
    const frame = await waitFor(frameOf);
    expect(turnOn).toHaveBeenCalledWith(SID, 5174);
    expect(frame.getAttribute("src")).toBe(ENTER);
    expect(frame.getAttribute("sandbox")).toBe("allow-scripts allow-same-origin allow-forms");
    expect(frame.getAttribute("referrerpolicy")).toBe("no-referrer");
    expect(screen.getByText(/Untrusted page from the sandbox/)).toBeInTheDocument();
  });

  it("signs in afresh when it was left on, and reloads the host's own root", async () => {
    vi.spyOn(api, "coderPreview").mockResolvedValue(state({ on: true, port: 5173 }));
    vi.spyOn(api, "coderPreviewOn").mockResolvedValue(on());
    render(<PreviewPane sid={SID} full={false} onFull={vi.fn()} />);
    expect((await waitFor(frameOf)).getAttribute("src")).toBe(ENTER);
    fireEvent.click(screen.getByRole("button", { name: "Reload" }));
    expect(frameOf().getAttribute("src")).toBe(`https://${HOST}/`);
  });

  it("moves to another port, and turns off", async () => {
    vi.spyOn(api, "coderPreview").mockResolvedValue(state({ on: true, port: 5173 }));
    const turnOn = vi.spyOn(api, "coderPreviewOn").mockImplementation(async (_s, p) => on(p));
    const off = vi.spyOn(api, "coderPreviewOff").mockResolvedValue();
    const onFull = vi.fn();
    render(<PreviewPane sid={SID} full={true} onFull={onFull} />);
    await waitFor(frameOf);
    fireEvent.change(screen.getByLabelText("Port"), { target: { value: "5174" } });
    await waitFor(() => expect(turnOn).toHaveBeenLastCalledWith(SID, 5174));
    vi.mocked(api.coderPreview).mockResolvedValue(state());
    fireEvent.click(screen.getByRole("button", { name: "Turn off" }));
    expect(await screen.findByText("Preview is off")).toBeInTheDocument();
    expect(off).toHaveBeenCalledWith(SID);
    expect(onFull).toHaveBeenLastCalledWith(false);
  });

  it("says when nothing serves yet, and when the box has no preview address", async () => {
    const read = vi.spyOn(api, "coderPreview").mockResolvedValue(state({ listening: [] }));
    const { unmount } = render(<PreviewPane sid={SID} full={false} onFull={vi.fn()} />);
    expect(await screen.findByText(/Nothing is serving on ports 5173–5199/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Turn on preview" })).toBeDisabled();
    read.mockResolvedValue(state({ listening: [5173] }));
    fireEvent.click(screen.getByRole("button", { name: "Check again" }));
    expect(await screen.findByRole("button", { name: /Serving on 5173/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Turn on preview" })).toBeEnabled();
    unmount();
    read.mockResolvedValue(state({ available: false }));
    render(<PreviewPane sid={SID} full={false} onFull={vi.fn()} />);
    expect(await screen.findByText(/no preview address yet/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Turn on preview" })).toBeNull();
  });

  it("shows the api's refusal as it said it", async () => {
    vi.spyOn(api, "coderPreview").mockResolvedValue(state());
    vi.spyOn(api, "coderPreviewOn").mockRejectedValue(
      new ApiError(409, "the session is not running"),
    );
    render(<PreviewPane sid={SID} full={false} onFull={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Turn on preview" }));
    expect(await screen.findByText("the session is not running")).toBeInTheDocument();
  });

  it("keeps the frame and says why when turning off fails", async () => {
    vi.spyOn(api, "coderPreview").mockResolvedValue(state({ on: true, port: 5173 }));
    const turnOn = vi.spyOn(api, "coderPreviewOn").mockResolvedValue(on());
    vi.spyOn(api, "coderPreviewOff").mockRejectedValue(new ApiError(502, "the box did not answer"));
    render(<PreviewPane sid={SID} full={false} onFull={vi.fn()} />);
    await waitFor(frameOf);
    fireEvent.click(screen.getByRole("button", { name: "Turn off" }));
    expect(await screen.findByText("the box did not answer")).toBeInTheDocument();
    expect(frameOf()).toBeInTheDocument();
    expect(turnOn).toHaveBeenCalledTimes(1);
  });

  it("never leaves full height on without a frame to undo it", async () => {
    vi.spyOn(api, "coderPreview").mockResolvedValue(state());
    const onFull = vi.fn();
    render(<PreviewPane sid={SID} full={true} onFull={onFull} />);
    await screen.findByText("Preview is off");
    expect(onFull).toHaveBeenCalledWith(false);
  });

  it("toggles full height", async () => {
    vi.spyOn(api, "coderPreview").mockResolvedValue(state({ on: true, port: 5173 }));
    vi.spyOn(api, "coderPreviewOn").mockResolvedValue(on());
    const onFull = vi.fn();
    render(<PreviewPane sid={SID} full={false} onFull={onFull} />);
    await waitFor(frameOf);
    fireEvent.click(screen.getByRole("button", { name: "Full height" }));
    expect(onFull).toHaveBeenCalledWith(true);
  });
});
