import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DocumentCard, documentFilename, shareDocument } from "./documentCard";
import { ToolView } from "./registry";

const DOC = { title: "Lisbon packing list", markdown: "# Packing\n\n- socks\n- hat", words: 5 };
const nav = navigator as unknown as Record<string, unknown>;

function show(data: Record<string, unknown>) {
  return render(
    <ToolView payload={{ view: "markdown_document", surface: "inline", data, refs: [] }} />,
  );
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  nav.share = undefined;
  nav.canShare = undefined;
});

describe("markdown_document card", () => {
  it("renders the title, its size and the Markdown body", () => {
    show(DOC);
    expect(screen.getByText("Lisbon packing list")).toBeInTheDocument();
    expect(screen.getByText("Markdown · 5 words")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Packing" })).toBeInTheDocument();
    expect(screen.getByText("socks")).toBeInTheDocument();
  });

  it("names the chat that wrote a version, here and where it was written", () => {
    show({ ...DOC, edited_by: { id: "s2", title: "Launch card" } });
    expect(screen.getByText("Markdown · 5 words · edited by Launch card")).toBeInTheDocument();
    cleanup();
    render(
      <ToolView
        payload={{
          view: "linked_document_edit",
          surface: "inline",
          data: { ...DOC, maker: { id: "s1", title: "Pre-trade" } },
          refs: [],
        }}
      />,
    );
    expect(screen.getByText("Markdown · 5 words · new version, in Pre-trade")).toBeInTheDocument();
  });

  it("renders nothing without a body", () => {
    const { container } = show({ title: "Empty", markdown: "" });
    expect(container.querySelector(".tv-doc")).toBeNull();
  });

  it("previews a long document in the chat and opens the rest on tap", () => {
    const lines = Array.from({ length: 30 }, (_, i) => `line ${i + 1}`).join("\n\n");
    show({ title: "Long", markdown: lines });
    expect(screen.queryByText("line 30")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Show all/ }));
    expect(screen.getByText("line 30")).toBeInTheDocument();
  });

  it("shows the whole document with labelled actions when opened from Artifacts", () => {
    const lines = Array.from({ length: 30 }, (_, i) => `line ${i + 1}`).join("\n\n");
    render(<DocumentCard data={{ title: "Long", markdown: lines }} full />);
    expect(screen.getByText("line 30")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Show all/ })).toBeNull();
    expect(screen.getByText("Download")).toBeInTheDocument();
  });

  it("downloads the Markdown as a .md named from the title", () => {
    const urlApi = URL as unknown as Record<string, unknown>;
    const made: Blob[] = [];
    urlApi.createObjectURL = vi.fn((b: Blob) => {
      made.push(b);
      return "blob:doc";
    });
    urlApi.revokeObjectURL = vi.fn();
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    show(DOC);
    fireEvent.click(screen.getByRole("button", { name: "Download as Markdown" }));
    expect(click).toHaveBeenCalledOnce();
    expect(made[0]?.type).toBe("text/markdown");
    const anchor = click.mock.instances[0] as unknown as HTMLAnchorElement;
    expect(anchor.download).toBe("lisbon-packing-list.md");
  });

  it("copies the Markdown", async () => {
    const writeText = vi.fn(() => Promise.resolve());
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    show(DOC);
    fireEvent.click(screen.getByRole("button", { name: "Copy Markdown" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Copied" })).toBeInTheDocument());
    expect(writeText).toHaveBeenCalledWith(DOC.markdown);
  });

  it("names a download even when the title has no letters", () => {
    expect(documentFilename("!!!")).toBe("document.md");
    expect(documentFilename("東京 メモ")).toBe("東京-メモ.md");
  });
});

describe("shareDocument", () => {
  it("shares the file where the browser takes it", async () => {
    const share = vi.fn((_data: ShareData) => Promise.resolve());
    nav.share = share;
    nav.canShare = () => true;
    expect(await shareDocument(DOC)).toBe("shared");
    const arg = share.mock.calls[0]?.[0] as { files: File[] };
    expect(arg.files[0]?.name).toBe("lisbon-packing-list.md");
  });

  it("shares the text where files of this kind aren't taken", async () => {
    const share = vi.fn((_data: ShareData) => Promise.resolve());
    nav.share = share;
    nav.canShare = () => false;
    expect(await shareDocument(DOC)).toBe("shared");
    expect(share).toHaveBeenCalledWith({ title: DOC.title, text: DOC.markdown });
  });

  it("leaves a closed share sheet alone", async () => {
    const writeText = vi.fn(() => Promise.resolve());
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    nav.share = vi.fn(() => Promise.reject(new DOMException("closed", "AbortError")));
    expect(await shareDocument(DOC)).toBe("canceled");
    expect(writeText).not.toHaveBeenCalled();
  });

  it("copies instead when the share sheet refuses it, and says which", async () => {
    const writeText = vi.fn(() => Promise.resolve());
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    nav.share = vi.fn(() => Promise.reject(new DOMException("no", "NotAllowedError")));
    expect(await shareDocument(DOC)).toBe("fallback");
    expect(writeText).toHaveBeenCalledWith(DOC.markdown);
  });

  it("copies instead where there is no share sheet", async () => {
    const writeText = vi.fn(() => Promise.resolve());
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    expect(await shareDocument(DOC)).toBe("copied");
    expect(writeText).toHaveBeenCalledWith(DOC.markdown);
  });

  it("says so when the card's share falls back to copying", async () => {
    const writeText = vi.fn(() => Promise.resolve());
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    show(DOC);
    fireEvent.click(screen.getByRole("button", { name: "Share" }));
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent(/copied instead/));
  });
});
