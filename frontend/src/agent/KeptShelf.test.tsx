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
});
