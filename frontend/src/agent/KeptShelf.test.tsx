import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { type KeptArtifact, api } from "../api/client";
import { KeptShelf, useKept } from "./KeptShelf";

function kept(over: Partial<KeptArtifact>): KeptArtifact {
  return {
    id: "k1",
    key: "doc:Go-bag",
    kind: "document",
    title: "Go-bag",
    name: "",
    note: "",
    role: "",
    chat_title: "Storm prep",
    view: {
      view: "markdown_document",
      surface: "inline",
      refs: [],
      data: { title: "Go-bag", markdown: "# Go-bag\n\n- water" },
    },
    has_file: false,
    filename: "",
    media_type: "",
    size_bytes: 0,
    kept_at: "2026-12-21T12:00:00Z",
    ...over,
  };
}

function Harness({ onClose = vi.fn() }: { onClose?: () => void }) {
  const [items, remove] = useKept(true);
  return <KeptShelf items={items} onRemove={remove} onClose={onClose} />;
}

describe("KeptShelf", () => {
  afterEach(() => vi.restoreAllMocks());

  it("lists what was kept with the chat it came from, and opens a document whole", async () => {
    vi.spyOn(api, "keptArtifacts").mockResolvedValue([
      kept({}),
      kept({
        id: "k2",
        key: "att:f1",
        kind: "file",
        title: "routes.pdf",
        view: null,
        has_file: true,
        filename: "routes.pdf",
        media_type: "application/pdf",
        chat_title: "Evac",
      }),
    ]);
    render(<Harness />);
    expect(await screen.findByRole("button", { name: "Go-bag · from Storm prep" })).toBeVisible();
    expect(screen.getByRole("button", { name: "routes.pdf · from Evac" })).toBeVisible();

    fireEvent.click(screen.getByRole("button", { name: "routes.pdf · from Evac" }));
    expect(screen.getByRole("link", { name: "Open routes.pdf" })).toHaveAttribute(
      "href",
      "/api/kept/k2/file",
    );
    fireEvent.click(screen.getByRole("button", { name: "Back to Kept" }));
    fireEvent.click(screen.getByRole("button", { name: "Go-bag · from Storm prep" }));
    expect(screen.getByText(/Kept from/)).toHaveTextContent("Storm prep");
    expect(screen.getByText("water")).toBeInTheDocument();
  });

  it("shows a kept video's analysis, playing the shelf's own copy", async () => {
    vi.spyOn(api, "keptArtifacts").mockResolvedValue([
      kept({
        id: "k3",
        key: "video:v1",
        kind: "video",
        title: "Drill",
        view: {
          view: "video_analysis",
          surface: "inline",
          refs: [],
          data: {
            attachment_id: "a1",
            source: "chat",
            media: "video",
            filename: "drill.mp4",
            summary: "Everyone was out in four minutes.",
            frames: [],
            transcript: null,
          },
        },
        has_file: true,
        filename: "drill.mp4",
        media_type: "video/mp4",
      }),
    ]);
    const { container } = render(<Harness />);
    fireEvent.click(await screen.findByRole("button", { name: "Drill · from Storm prep" }));
    expect(screen.getByText("Everyone was out in four minutes.")).toBeInTheDocument();
    expect(container.querySelector("video")).toHaveAttribute("src", "/api/kept/k3/file");
  });

  it("removes from the shelf only on a second tap", async () => {
    vi.spyOn(api, "keptArtifacts").mockResolvedValue([kept({})]);
    const removeKept = vi.spyOn(api, "removeKept").mockResolvedValue();
    render(<Harness />);
    fireEvent.click(await screen.findByRole("button", { name: "Go-bag · from Storm prep" }));
    fireEvent.click(screen.getByRole("button", { name: "Remove from Kept" }));
    expect(removeKept).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Tap again to remove" }));
    await waitFor(() => expect(removeKept).toHaveBeenCalledWith("k1"));
    expect(await screen.findByText(/Nothing kept yet/)).toBeInTheDocument();
  });

  it("shows a kept photo or render by its small version", async () => {
    vi.spyOn(api, "keptArtifacts").mockResolvedValue([
      kept({
        id: "k4",
        key: "att:p1",
        kind: "image",
        title: "beach.jpg",
        view: null,
        has_file: true,
        filename: "beach.jpg",
        media_type: "image/jpeg",
      }),
      kept({
        id: "k5",
        key: "img:g9",
        kind: "image",
        title: "a fox",
        view: { view: "generated_image", surface: "inline", refs: [], data: { image_id: "g9" } },
      }),
    ]);
    const { container } = render(<Harness />);
    await screen.findByRole("button", { name: "beach.jpg · from Storm prep" });
    const srcs = [...container.querySelectorAll("img.kept-pic")].map((i) => i.getAttribute("src"));
    expect(srcs).toEqual(["/api/kept/k4/small/640", "/api/images/generated/g9/small/640"]);
    fireEvent.error(container.querySelector("img.kept-pic") as HTMLImageElement);
    expect(container.querySelector("img.kept-pic")).toHaveAttribute("src", "/api/kept/k4/file");
  });

  it("opens a kept picture in the full-screen zoomable viewer", async () => {
    vi.spyOn(api, "keptArtifacts").mockResolvedValue([
      kept({
        id: "k4",
        key: "att:p1",
        kind: "file",
        title: "cabin.png",
        view: null,
        has_file: true,
        filename: "cabin.png",
        media_type: "image/png",
      }),
    ]);
    render(<Harness />);
    fireEvent.click(await screen.findByRole("button", { name: "cabin.png · from Storm prep" }));
    fireEvent.click(screen.getByRole("button", { name: "Zoom cabin.png" }));
    const viewer = document.querySelector(".fb-lightbox-img") as HTMLImageElement;
    expect(viewer).toHaveAttribute("src", "/api/kept/k4/file");
    fireEvent.click(screen.getByRole("button", { name: "Close image" }));
    expect(document.querySelector(".fb-lightbox")).toBeNull();
  });
});
