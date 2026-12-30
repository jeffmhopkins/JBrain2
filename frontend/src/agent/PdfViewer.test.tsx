import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../api/client";
import {
  PdfViewer,
  clampZoom,
  currentPage,
  pageWidthFor,
  pdfFilename,
  stepZoom,
} from "./PdfViewer";
import { PdfCard, pdfCardData } from "./views/pdfCard";

afterEach(() => vi.restoreAllMocks());

describe("PdfViewer helpers", () => {
  it("steps through fit, 1.5x, 2x and 3x, and clamps a pinch to 1..4", () => {
    expect(stepZoom(1, 1)).toBe(1.5);
    expect(stepZoom(1.7, 1)).toBe(2);
    expect(stepZoom(3, 1)).toBe(4);
    expect(stepZoom(1.7, -1)).toBe(1.5);
    expect(stepZoom(1, -1)).toBe(1);
    expect(clampZoom(0.4)).toBe(1);
    expect(clampZoom(9)).toBe(4);
  });

  it("asks for the box's wider drawing only once zoomed past fit", () => {
    expect(pageWidthFor(1)).toBe(1280);
    expect(pageWidthFor(1.2)).toBe(1280);
    expect(pageWidthFor(1.5)).toBe(2560);
  });

  it("counts the page whose top is above the middle of the view", () => {
    const tops = [0, 1000, 2000];
    expect(currentPage(tops, 0, 800)).toBe(1);
    expect(currentPage(tops, 700, 800)).toBe(2);
    expect(currentPage(tops, 5000, 800)).toBe(3);
  });

  it("names the download after the title, once with .pdf", () => {
    expect(pdfFilename("FOXO3 report")).toBe("FOXO3 report.pdf");
    expect(pdfFilename("lab.PDF")).toBe("lab.PDF");
    expect(pdfFilename("  ")).toBe("document.pdf");
  });
});

describe("PdfViewer", () => {
  it("lays every page out at its own shape and zooms with the buttons", async () => {
    vi.spyOn(api, "chatAttachmentPdfLayout").mockResolvedValue({
      pages: 2,
      sizes: [
        [612, 792],
        [792, 612],
      ],
    });
    render(<PdfViewer attachmentId="p1" title="Report" />);
    const pages = await screen.findAllByRole("img", { name: /Page \d of 2/ });
    expect(pages).toHaveLength(2);
    expect((pages[1]?.parentElement as HTMLElement).style.aspectRatio).toBe("792 / 612");
    expect(screen.getByText("1 / 2")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Zoom out" })).toBeDisabled();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Zoom in" })));
    expect(screen.getByRole("button", { name: "Fit to width" }).textContent).toBe("150%");
    expect(pages[0]?.getAttribute("src")).toBe("/api/chat-attachments/p1/pdf/1/2560");
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Fit to width" })));
    expect(pages[0]?.getAttribute("src")).toBe("/api/chat-attachments/p1/pdf/1/1280");
  });

  it("zooms on a still double tap, but not on two quick scroll flicks", async () => {
    vi.spyOn(api, "chatAttachmentPdfLayout").mockResolvedValue({ pages: 1, sizes: [[612, 792]] });
    render(<PdfViewer attachmentId="p1" title="Report" />);
    await screen.findByRole("img", { name: "Page 1 of 1" });
    const scroller = document.querySelector(".pdfv-scroll") as HTMLElement;
    const at = (x: number, y: number) => ({ touches: [{ clientX: x, clientY: y }] });
    const flick = () => {
      fireEvent.touchStart(scroller, at(100, 300));
      fireEvent.touchMove(scroller, at(100, 200));
      fireEvent.touchEnd(scroller, { touches: [] });
    };
    flick();
    flick();
    const fit = screen.getByRole("button", { name: "Fit to width" });
    expect(fit.querySelector("svg")).not.toBeNull();
    const tap = () => {
      fireEvent.touchStart(scroller, at(100, 300));
      fireEvent.touchEnd(scroller, { touches: [] });
    };
    await act(async () => {
      tap();
      tap();
    });
    expect(fit.textContent).toBe("200%");
  });

  it("says so when a PDF has no pages", async () => {
    vi.spyOn(api, "chatAttachmentPdfLayout").mockResolvedValue({ pages: 0, sizes: [] });
    render(<PdfViewer attachmentId="p1" title="Empty" />);
    expect(await screen.findByText("This PDF has no pages to show.")).toBeInTheDocument();
    expect(screen.queryByText("Opening…")).toBeNull();
  });

  it("says when only the first pages are listed", async () => {
    vi.spyOn(api, "chatAttachmentPdfLayout").mockResolvedValue({
      pages: 900,
      sizes: [[612, 792]],
    });
    render(<PdfViewer attachmentId="p1" title="Big" />);
    expect(await screen.findByText(/Showing the first 1 of 900 pages/)).toBeInTheDocument();
  });

  it("offers the file outside the app when the box can't read it", async () => {
    vi.spyOn(api, "chatAttachmentPdfLayout").mockRejectedValue(
      new ApiError(422, "the PDF is password-protected"),
    );
    render(<PdfViewer attachmentId="p1" title="Locked" />);
    expect(await screen.findByText("the PDF is password-protected")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Open it outside the app/ }).getAttribute("href")).toBe(
      "/api/chat-attachments/p1",
    );
  });
});

describe("PdfCard", () => {
  it("reads make_pdf's payload, and a saved PDF's file name as its title", () => {
    expect(
      pdfCardData({ attachment_id: "p1", title: "FOXO3", filename: "FOXO3.pdf", pages: 3 }),
    ).toMatchObject({ id: "p1", title: "FOXO3", pages: 3 });
    expect(pdfCardData({ attachment_id: "p2", filename: "paper.pdf" })?.title).toBe("paper");
    expect(pdfCardData({ filename: "x.pdf" })).toBeNull();
  });

  it("shows the first page and opens the viewer over the chat", async () => {
    vi.spyOn(api, "chatAttachmentPdfLayout").mockResolvedValue({ pages: 3, sizes: [[612, 792]] });
    render(
      <PdfCard
        data={{
          attachment_id: "p1",
          title: "FOXO3",
          filename: "FOXO3.pdf",
          pages: 3,
          size_bytes: 204800,
        }}
      />,
    );
    expect(screen.getByText("PDF · 3 pages · 200 KB")).toBeInTheDocument();
    const open = screen.getByRole("button", { name: "Open FOXO3" });
    expect(open.querySelector("img")?.getAttribute("src")).toBe(
      "/api/chat-attachments/p1/small/1280",
    );
    await act(async () => fireEvent.click(open));
    expect(await screen.findByRole("region", { name: "FOXO3" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("region", { name: "FOXO3" })).toBeNull();
  });
});
