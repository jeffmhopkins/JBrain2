import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { AttachmentChip } from "./AttachmentChip";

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

  it("keeps a non-image file as a link", () => {
    render(
      <AttachmentChip
        att={{ id: "p1", filename: "panel.pdf", media_type: "application/pdf", size_bytes: 2048 }}
      />,
    );
    const link = document.querySelector("a.att-chip") as HTMLAnchorElement;
    expect(link.getAttribute("href")).toBe("/api/chat-attachments/p1");
  });
});
