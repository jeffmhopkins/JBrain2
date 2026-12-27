import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { closeTopModalLayer } from "../backLayers";
import { Omnibox } from "./Omnibox";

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
});
afterEach(() => vi.unstubAllGlobals());

function stage(...files: File[]) {
  stageIn(true, ...files);
}

function stageIn(markupChips: boolean, ...files: File[]) {
  render(
    <Omnibox
      markupChips={markupChips}
      seg={{ row: "main", mode: "fullbrain" }}
      onSegChange={vi.fn()}
      onSend={vi.fn()}
      onConversation={vi.fn()}
      onOpenLauncher={vi.fn()}
    />,
  );
  const input = document.querySelector('input[type="file"]') as HTMLInputElement;
  fireEvent.change(input, { target: { files } });
}

describe("Omnibox Mark up", () => {
  it("offers no Mark up in the app's own box, only the phone assistant's", () => {
    stageIn(false, new File(["p"], "pic.png", { type: "image/png" }));
    expect(screen.getByRole("button", { name: "Remove pic.png" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Mark up pic.png" })).not.toBeInTheDocument();
  });

  it("offers Mark up on a staged picture only, and Escape leaves the picture staged", () => {
    stage(
      new File(["p"], "pic.png", { type: "image/png" }),
      new File(["d"], "a.pdf", { type: "application/pdf" }),
    );
    expect(screen.queryByRole("button", { name: "Mark up a.pdf" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Mark up pic.png" }));
    expect(screen.getByRole("region", { name: "Mark up" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Crop" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "Pen" }));
    expect(screen.getByRole("button", { name: "Pen" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Undo" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Redo" })).toBeDisabled();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("region", { name: "Mark up" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Remove pic.png" })).toBeInTheDocument();
  });

  it("Delete takes the picture out of the message", () => {
    stage(new File(["p"], "pic.png", { type: "image/png" }));
    fireEvent.click(screen.getByRole("button", { name: "Mark up pic.png" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(screen.queryByRole("region", { name: "Mark up" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remove pic.png" })).not.toBeInTheDocument();
  });

  it("closes on back, before anything under it", () => {
    stage(new File(["p"], "pic.png", { type: "image/png" }));
    fireEvent.click(screen.getByRole("button", { name: "Mark up pic.png" }));
    act(() => {
      expect(closeTopModalLayer()).toBe(true);
    });
    expect(screen.queryByRole("region", { name: "Mark up" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Remove pic.png" })).toBeInTheDocument();
    expect(closeTopModalLayer()).toBe(false);
  });
});
