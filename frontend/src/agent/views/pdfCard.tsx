// jerv's `make_pdf` card, and the card of a PDF kept with `save_file`: the PDF's first page
// as the box drew it, its title and size, and Download. A tap opens the app's own viewer
// (PdfViewer) over the chat; the same PDF on the Artifacts shelf opens there in the panel.
// Every picture comes from the chat-attachment routes by id (DESIGN.md "Agent tool views").

import { type ReactNode, useState } from "react";
import { chatAttachmentSmallUrl, chatAttachmentUrl } from "../../api/client";
import { DownloadIcon, FileIcon } from "../../components/icons";
import { PdfOverlay, pdfFilename } from "../PdfViewer";
import { fileSize } from "./savedFileCard";

export interface PdfCardData {
  id: string;
  title: string;
  filename: string;
  pages: number;
  sizeBytes: number;
  host: string;
}

export function pdfCardData(data: Record<string, unknown>): PdfCardData | null {
  const id = typeof data.attachment_id === "string" ? data.attachment_id : "";
  if (!id) return null;
  const str = (v: unknown) => (typeof v === "string" ? v : "");
  const pos = (v: unknown) => (typeof v === "number" && v > 0 ? v : 0);
  let host = "";
  try {
    host = new URL(str(data.source_url)).hostname.replace(/^www\./, "");
  } catch {
    host = "";
  }
  const filename = str(data.filename) || "document.pdf";
  return {
    id,
    title: str(data.title).trim() || filename.replace(/\.pdf$/i, ""),
    filename,
    pages: pos(data.pages),
    sizeBytes: pos(data.size_bytes),
    host,
  };
}

export function PdfCard({ data }: { data: Record<string, unknown> }): ReactNode {
  const pdf = pdfCardData(data);
  const [open, setOpen] = useState(false);
  const [noPreview, setNoPreview] = useState(false);
  if (!pdf) return null;
  const meta = [
    "PDF",
    pdf.pages ? `${pdf.pages} page${pdf.pages === 1 ? "" : "s"}` : "",
    pdf.sizeBytes ? fileSize(pdf.sizeBytes) : "",
    pdf.host && `from ${pdf.host}`,
  ]
    .filter(Boolean)
    .join(" · ");
  const name = pdfFilename(pdf.filename);
  return (
    <div className="tv-doc tv-pdf">
      <div className="tv-doc-head">
        <span className="tv-doc-ic tv-pdf-ic" aria-hidden="true">
          <FileIcon size={16} />
        </span>
        <span className="tv-doc-titles">
          <span className="tv-doc-title">{pdf.title}</span>
          <span className="tv-doc-meta">{meta}</span>
        </span>
        <span className="tv-doc-actions">
          <a
            className="tv-doc-act"
            href={chatAttachmentUrl(pdf.id)}
            download={name}
            aria-label={`Download ${name}`}
            title="Download"
          >
            <DownloadIcon size={15} />
          </a>
        </span>
      </div>
      <button
        type="button"
        className="tv-pdf-open"
        aria-label={`Open ${pdf.title}`}
        onClick={() => setOpen(true)}
      >
        {noPreview ? (
          <span className="tv-pdf-blank">Open the PDF</span>
        ) : (
          <img
            className="tv-pdf-page"
            src={chatAttachmentSmallUrl(pdf.id, 1280)}
            alt=""
            loading="lazy"
            onError={() => setNoPreview(true)}
          />
        )}
      </button>
      {open && (
        <PdfOverlay attachmentId={pdf.id} title={pdf.title} onClose={() => setOpen(false)} />
      )}
    </div>
  );
}
