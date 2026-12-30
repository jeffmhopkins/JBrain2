import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { AttachmentChip } from "./AttachmentChip";

afterEach(() => vi.restoreAllMocks());

describe("AttachmentChip", () => {
  it("opens a photo in the viewer instead of linking to the download", () => {
    render(
      <AttachmentChip
        att={{ id: "a1", filename: "camera.jpg", media_type: "image/jpeg", size_bytes: 165888 }}
      />,
    );
    expect(document.querySelector("a.att-chip")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "open camera.jpg" }));
    const img = screen.getByAltText("camera.jpg") as HTMLImageElement;
    expect(img.getAttribute("src")).toBe("/api/chat-attachments/a1");
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByAltText("camera.jpg")).toBeNull();
  });

  it("keeps any other file as a link", () => {
    render(
      <AttachmentChip
        att={{ id: "t1", filename: "notes.md", media_type: "text/markdown", size_bytes: 2048 }}
      />,
    );
    const link = document.querySelector("a.att-chip") as HTMLAnchorElement;
    expect(link.getAttribute("href")).toBe("/api/chat-attachments/t1");
  });

  it("opens a PDF in the app's own viewer, since Android's browser only downloads one", async () => {
    vi.spyOn(api, "chatAttachmentPdfLayout").mockResolvedValue({ pages: 1, sizes: [[612, 792]] });
    render(
      <AttachmentChip
        att={{ id: "p1", filename: "panel.pdf", media_type: "application/pdf", size_bytes: 2048 }}
      />,
    );
    expect(document.querySelector("a.att-chip")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "open panel.pdf" }));
    const page = await screen.findByRole("img", { name: "Page 1 of 1" });
    expect(page.getAttribute("src")).toBe("/api/chat-attachments/p1/pdf/1/1280");
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("img", { name: "Page 1 of 1" })).toBeNull();
  });
});
