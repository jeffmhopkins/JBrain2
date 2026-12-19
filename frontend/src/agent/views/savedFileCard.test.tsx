import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { ToolView } from "./registry";
import { fileSize, savedFile } from "./savedFileCard";

function show(data: Record<string, unknown>) {
  return render(<ToolView payload={{ view: "saved_file", surface: "inline", data, refs: [] }} />);
}

afterEach(cleanup);

const SONG = {
  attachment_id: "a1",
  filename: "roar.mp3",
  media_type: "audio/mpeg",
  size_bytes: 2_500_000,
  source_url: "https://www.cdn.example/media/roar.mp3",
};

describe("saved_file card", () => {
  it("names the file, its size and where it came from, and plays a song in place", () => {
    const { container } = show(SONG);
    expect(screen.getByText("roar.mp3")).toBeInTheDocument();
    expect(screen.getByText("MP3 · 2.4 MB · from cdn.example")).toBeInTheDocument();
    const audio = container.querySelector("audio");
    expect(audio?.getAttribute("src")).toContain("/chat-attachments/a1");
    const download = screen.getByRole("link", { name: "Download roar.mp3" });
    expect(download.getAttribute("download")).toBe("roar.mp3");
  });

  it("plays a clip and only downloads a PDF", () => {
    const clip = show({ ...SONG, filename: "run.mp4", media_type: "video/mp4" });
    expect(clip.container.querySelector("video")).not.toBeNull();
    cleanup();
    const pdf = show({ ...SONG, filename: "r.pdf", media_type: "application/pdf" });
    expect(pdf.container.querySelector("audio, video")).toBeNull();
    expect(screen.getByRole("link", { name: "Download r.pdf" })).toBeInTheDocument();
  });

  it("renders nothing without an id, and shrugs off a bad source URL", () => {
    const { container } = show({ filename: "x.pdf" });
    expect(container.textContent).toBe("");
    expect(savedFile({ attachment_id: "a", source_url: "not a url" })?.host).toBe("");
    expect(fileSize(500)).toBe("1 KB");
  });
});
