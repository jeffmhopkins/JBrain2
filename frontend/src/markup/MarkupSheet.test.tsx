import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MarkupSheet } from "./MarkupSheet";

// The picture is 1000×2000 in a 400×800 stage, so it is drawn at 0.372 a pixel, 14px in from
// the canvas's corner; `px` turns a picture pixel into where a finger lands.
const px = (v: number) => 14 + v * 0.372;

function fakeContext() {
  return new Proxy(
    { measureText: (t: string) => ({ width: t.length * 10 }) },
    {
      get: (target, key) => (key in target ? target[key as keyof typeof target] : () => undefined),
      set: () => true,
    },
  );
}

beforeEach(() => {
  vi.stubGlobal(
    "URL",
    Object.assign(URL, { createObjectURL: vi.fn(() => "blob:x"), revokeObjectURL: vi.fn() }),
  );
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      disconnect() {}
    },
  );
  vi.stubGlobal(
    "Image",
    class {
      width = 1000;
      height = 2000;
      onload: (() => void) | null = null;
      set src(_: string) {
        setTimeout(() => this.onload?.(), 0);
      }
    },
  );
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(400);
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(800);
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(
    () => fakeContext() as unknown as CanvasRenderingContext2D,
  );
  // jsdom has no pointer capture.
  HTMLElement.prototype.setPointerCapture = () => {};
  vi.spyOn(HTMLCanvasElement.prototype, "toBlob").mockImplementation((done) =>
    done(new Blob(["j"], { type: "image/jpeg" })),
  );
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

async function open(extra: { onDelete?: () => void } = {}) {
  const onDone = vi.fn();
  const onCancel = vi.fn();
  const file = new File(["p"], "screen.png", { type: "image/png" });
  render(<MarkupSheet file={file} onDone={onDone} onCancel={onCancel} {...extra} />);
  await act(() => new Promise((r) => setTimeout(r, 1)));
  const canvas = document.querySelector("canvas") as HTMLCanvasElement;
  return { onDone, onCancel, file, canvas };
}

function stroke(canvas: HTMLCanvasElement, from: [number, number], to: [number, number]) {
  fireEvent.pointerDown(canvas, { clientX: px(from[0]), clientY: px(from[1]), pointerId: 1 });
  fireEvent.pointerMove(canvas, {
    clientX: px((from[0] + to[0]) / 2),
    clientY: px((from[1] + to[1]) / 2),
    pointerId: 1,
  });
  fireEvent.pointerMove(canvas, { clientX: px(to[0]), clientY: px(to[1]), pointerId: 1 });
  fireEvent.pointerUp(canvas, { clientX: px(to[0]), clientY: px(to[1]), pointerId: 1 });
}

const tool = (name: string) => fireEvent.click(screen.getByRole("button", { name }));
const button = (name: string) => screen.getByRole("button", { name });

describe("MarkupSheet", () => {
  it("opens on Crop like the Pixel, and Save with nothing marked hands back the same picture", async () => {
    const { onDone, file } = await open();
    expect(button("Crop")).toHaveAttribute("aria-pressed", "true");
    expect(button("Cancel")).toBeInTheDocument();
    tool("Save");
    expect(onDone).toHaveBeenCalledWith(file);
  });

  it("draws with the pen, undoes and redoes it, and saves a marked copy", async () => {
    const { canvas, onDone } = await open();
    tool("Pen");
    stroke(canvas, [100, 100], [600, 400]);
    expect(button("Undo")).toBeEnabled();
    tool("Undo");
    expect(button("Undo")).toBeDisabled();
    expect(button("Redo")).toBeEnabled();
    tool("Redo");
    expect(button("Redo")).toBeDisabled();
    tool("Save");
    await act(() => Promise.resolve());
    expect(onDone.mock.calls[0]?.[0].name).toBe("screen-marked.jpg");
  });

  it("gives the pen, highlighter and text each a colour and size card", async () => {
    await open();
    tool("Highlighter");
    expect(screen.getByRole("group", { name: "highlighter colour and size" })).toBeInTheDocument();
    tool("Blue");
    expect(button("Blue")).toHaveAttribute("aria-pressed", "true");
    tool("Extra large");
    expect(button("Extra large")).toHaveAttribute("aria-pressed", "true");
    tool("Highlighter");
    expect(screen.queryByRole("group")).not.toBeInTheDocument();
    tool("Highlighter");
    expect(screen.getByRole("group")).toBeInTheDocument();
    tool("Pen");
    expect(button("Red")).toHaveAttribute("aria-pressed", "true");
    tool("Eraser");
    expect(screen.queryByRole("group")).not.toBeInTheDocument();
  });

  it("erases a whole stroke it touches, as one undoable step", async () => {
    const { canvas, onDone, file } = await open();
    tool("Highlighter");
    stroke(canvas, [100, 500], [900, 500]);
    tool("Eraser");
    stroke(canvas, [500, 300], [500, 700]);
    tool("Save");
    expect(onDone).toHaveBeenCalledWith(file);
    tool("Undo");
    expect(button("Redo")).toBeEnabled();
  });

  it("places text with a tap, edits it with another, and drags it somewhere else", async () => {
    const { canvas } = await open();
    tool("Text");
    fireEvent.pointerDown(canvas, { clientX: px(200), clientY: px(300), pointerId: 1 });
    fireEvent.pointerUp(canvas, { clientX: px(200), clientY: px(300), pointerId: 1 });
    const input = screen.getByRole("textbox", { name: "Text" });
    fireEvent.change(input, { target: { value: "look" } });
    tool("Yellow");
    fireEvent.keyDown(input, { key: "Enter" });
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(button("Undo")).toBeEnabled();

    fireEvent.pointerDown(canvas, { clientX: px(210), clientY: px(290), pointerId: 1 });
    fireEvent.pointerUp(canvas, { clientX: px(210), clientY: px(290), pointerId: 1 });
    const again = screen.getByRole("textbox", { name: "Text" });
    expect(again).toHaveValue("look");
    fireEvent.change(again, { target: { value: "" } });
    fireEvent.blur(again);
    tool("Undo");

    stroke(canvas, [210, 290], [600, 900]);
    tool("Undo");
    expect(button("Redo")).toBeEnabled();
  });

  it("keeps the words a touch tap opened, and Save keeps them too", async () => {
    const { canvas, onDone } = await open();
    tool("Text");
    const tap = fireEvent.pointerDown(canvas, { clientX: px(200), clientY: px(300), pointerId: 1 });
    // Cancelled, so the browser sends no mousedown to take focus from the words after it.
    expect(tap).toBe(false);
    fireEvent.pointerUp(canvas, { clientX: px(200), clientY: px(300), pointerId: 1 });
    fireEvent.change(screen.getByRole("textbox", { name: "Text" }), { target: { value: "here" } });
    tool("Save");
    await act(() => Promise.resolve());
    expect(onDone.mock.calls[0]?.[0].name).toBe("screen-marked.jpg");
  });

  it("drops typing on Escape, and ends it with a tap elsewhere", async () => {
    const { canvas, onCancel } = await open();
    tool("Text");
    fireEvent.pointerDown(canvas, { clientX: px(200), clientY: px(300), pointerId: 1 });
    fireEvent.pointerUp(canvas, { clientX: px(200), clientY: px(300), pointerId: 1 });
    const input = screen.getByRole("textbox", { name: "Text" });
    fireEvent.change(input, { target: { value: "gone" } });
    const under = vi.fn();
    window.addEventListener("keydown", under);
    fireEvent.keyDown(input, { key: "Escape" });
    window.removeEventListener("keydown", under);
    expect(under).not.toHaveBeenCalled();
    fireEvent.blur(input);
    expect(onCancel).not.toHaveBeenCalled();
    expect(button("Undo")).toBeDisabled();
    fireEvent.pointerDown(canvas, { clientX: px(200), clientY: px(300), pointerId: 1 });
    fireEvent.pointerUp(canvas, { clientX: px(200), clientY: px(300), pointerId: 1 });
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "kept" } });
    fireEvent.pointerDown(canvas, { clientX: px(600), clientY: px(900), pointerId: 1 });
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(button("Undo")).toBeEnabled();
  });

  it("draws with one finger at a time, and keeps nothing from a cancelled gesture", async () => {
    const { canvas } = await open();
    tool("Pen");
    fireEvent.pointerDown(canvas, { clientX: px(100), clientY: px(100), pointerId: 1 });
    fireEvent.pointerDown(canvas, { clientX: px(500), clientY: px(500), pointerId: 2 });
    fireEvent.pointerMove(canvas, { clientX: px(500), clientY: px(600), pointerId: 2 });
    fireEvent.pointerUp(canvas, { clientX: px(500), clientY: px(600), pointerId: 2 });
    expect(button("Undo")).toBeDisabled();
    fireEvent.pointerCancel(canvas, { pointerId: 1 });
    expect(button("Undo")).toBeDisabled();
    fireEvent.pointerDown(canvas, {
      clientX: px(100),
      clientY: px(100),
      pointerId: 1,
      button: 2,
      pointerType: "mouse",
    });
    fireEvent.pointerUp(canvas, { clientX: px(100), clientY: px(100), pointerId: 1 });
    expect(button("Undo")).toBeDisabled();
  });

  it("zooms with two fingers on any tool, dropping the first finger's stroke", async () => {
    const { canvas } = await open();
    const view = document.querySelector(".markup-view") as HTMLElement;
    const touch = (
      type: "pointerDown" | "pointerMove" | "pointerUp",
      id: number,
      x: number,
      y: number,
    ) => fireEvent[type](canvas, { clientX: x, clientY: y, pointerId: id, pointerType: "touch" });
    tool("Pen");
    touch("pointerDown", 1, 150, 300);
    touch("pointerMove", 1, 160, 310);
    touch("pointerDown", 2, 260, 310);
    touch("pointerMove", 1, 110, 310);
    touch("pointerMove", 2, 310, 310);
    expect(view.style.transform).toMatch(/scale\(2\)/);
    touch("pointerUp", 2, 310, 310);
    // The finger left behind draws nothing until it lifts.
    touch("pointerMove", 1, 120, 340);
    touch("pointerUp", 1, 120, 340);
    expect(button("Undo")).toBeDisabled();
    // One finger draws again, on the zoomed picture.
    touch("pointerDown", 3, 150, 300);
    touch("pointerMove", 3, 180, 330);
    touch("pointerUp", 3, 180, 330);
    expect(button("Undo")).toBeEnabled();
    // On Crop too: its corners stay put while two fingers zoom.
    tool("Crop");
    expect(view.style.transform).toMatch(/scale\(1\)/);
    touch("pointerDown", 4, 14, 14);
    touch("pointerDown", 5, 114, 14);
    touch("pointerMove", 5, 164, 14);
    touch("pointerUp", 4, 14, 14);
    touch("pointerUp", 5, 164, 14);
    expect(view.style.transform).toMatch(/scale\(1\.5\)/);
    tool("Save");
  });

  it("starts no mark beside the picture, where only Crop's handles take a finger", async () => {
    const { canvas } = await open();
    tool("Text");
    // The picture is 372px wide from x=14; x=395 is the stage beside it.
    fireEvent.pointerDown(canvas, { clientX: 395, clientY: px(100), pointerId: 1 });
    fireEvent.pointerUp(canvas, { clientX: 395, clientY: px(100), pointerId: 1 });
    expect(screen.queryByRole("textbox", { name: "Text" })).not.toBeInTheDocument();
  });

  it("crops from a corner, then marks only the cropped part", async () => {
    const { canvas, onDone } = await open();
    stroke(canvas, [0, 0], [300, 400]);
    expect(button("Undo")).toBeEnabled();
    tool("Pen");
    stroke(canvas, [10, 10], [200, 200]);
    tool("Save");
    await act(() => Promise.resolve());
    expect(onDone.mock.calls[0]?.[0].name).toBe("screen-marked.jpg");
  });

  it("leaves on Escape, takes desktop undo keys, and deletes when asked", async () => {
    const onDelete = vi.fn();
    const { canvas, onCancel } = await open({ onDelete });
    tool("Pen");
    stroke(canvas, [100, 100], [600, 400]);
    fireEvent.keyDown(window, { key: "z", ctrlKey: true });
    expect(button("Undo")).toBeDisabled();
    fireEvent.keyDown(window, { key: "z", ctrlKey: true, shiftKey: true });
    expect(button("Undo")).toBeEnabled();
    fireEvent.keyDown(window, { key: "z", metaKey: true });
    fireEvent.keyDown(window, { key: "y", ctrlKey: true });
    expect(button("Undo")).toBeEnabled();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onCancel).toHaveBeenCalled();
    tool("Delete");
    expect(onDelete).toHaveBeenCalled();
  });
});
