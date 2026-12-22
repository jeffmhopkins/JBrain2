import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { Omnibox } from "./Omnibox";

function box(onShelve?: (files: File[]) => void) {
  render(
    <Omnibox
      seg={{ row: "main", mode: "fullbrain" }}
      onSegChange={vi.fn()}
      onSend={vi.fn()}
      onConversation={vi.fn()}
      onOpenLauncher={vi.fn()}
      onShelve={onShelve}
    />,
  );
  return document.querySelector('input[type="file"]') as HTMLInputElement;
}

const film = () => new File(["x"], "beach.mp4", { type: "video/mp4" });

describe("Omnibox send-or-shelve", () => {
  it("asks for a video, shelves it by default, and stages a picture picked with it", () => {
    const onShelve = vi.fn();
    const input = box(onShelve);
    const video = film();
    const pic = new File(["p"], "pic.png", { type: "image/png" });
    fireEvent.change(input, { target: { files: [video, pic] } });
    expect(screen.getByRole("button", { name: "Remove pic.png" })).toBeInTheDocument();
    expect(screen.getByText("How should jerv get this?")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /Just add to Artifacts/ })).toBeChecked();
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    expect(onShelve).toHaveBeenCalledWith([video]);
    expect(screen.queryByText("How should jerv get this?")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remove beach.mp4" })).not.toBeInTheDocument();
  });

  it("sends it with the message when the owner picks that", () => {
    const onShelve = vi.fn();
    const input = box(onShelve);
    fireEvent.change(input, { target: { files: [film()] } });
    fireEvent.click(screen.getByRole("radio", { name: /Send with my message/ }));
    fireEvent.click(screen.getByRole("button", { name: "Attach" }));
    expect(onShelve).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Remove beach.mp4" })).toBeInTheDocument();
  });

  it("drops the pick on Cancel", () => {
    const onShelve = vi.fn();
    const input = box(onShelve);
    fireEvent.change(input, { target: { files: [film()] } });
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onShelve).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "Remove beach.mp4" })).not.toBeInTheDocument();
  });

  it("never asks where there is no shelf", () => {
    const input = box();
    fireEvent.change(input, { target: { files: [film()] } });
    expect(screen.queryByText("How should jerv get this?")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Remove beach.mp4" })).toBeInTheDocument();
  });

  it("drops the question when the chat changes under it", () => {
    const props = {
      seg: { row: "main", mode: "fullbrain" } as const,
      onSegChange: vi.fn(),
      onSend: vi.fn(),
      onConversation: vi.fn(),
      onOpenLauncher: vi.fn(),
      onShelve: vi.fn(),
    };
    const { rerender } = render(<Omnibox {...props} contextSessionId="a" />);
    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, { target: { files: [film()] } });
    expect(screen.getByText("How should jerv get this?")).toBeInTheDocument();
    rerender(<Omnibox {...props} contextSessionId="b" />);
    expect(screen.queryByText("How should jerv get this?")).not.toBeInTheDocument();
  });
});
