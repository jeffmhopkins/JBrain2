import { type ReactNode, useState } from "react";
import { chatAttachmentUrl } from "../api/client";
import { FileIcon, ImageIcon } from "../components/icons";
import { PdfOverlay } from "./PdfViewer";
import { attachmentKind } from "./attachmentKind";
import type { ChatAttachment } from "./types";
import { Lightbox } from "./views/Lightbox";

// A compact attachment chip inside a user bubble (mock B): a type-tinted icon, the
// filename (ellipsized), and a size meta. The accent class matches the composer's
// staged chips so the two read identically. A photo opens in the viewer: the file
// route sends it as a download (it names the file), so a plain link saved it to the
// phone instead of showing it (owner, 2026-12-24). A PDF opens in the app's own viewer, since
// Android's browser only downloads one (owner, 2026-12-30). Other files stay links.
export function AttachmentChip({ att }: { att: ChatAttachment }): ReactNode {
  const kind = attachmentKind(att.media_type);
  const [open, setOpen] = useState(false);
  const body = (
    <>
      {kind === "img" ? <ImageIcon size={13} /> : <FileIcon size={13} />}
      <span className="att-name">{att.filename}</span>
      <span className="att-meta">{prettySize(att.size_bytes)}</span>
    </>
  );
  if (kind === "pdf") {
    return (
      <>
        <button
          type="button"
          className={`att-chip att-${kind}`}
          title={att.filename}
          aria-label={`open ${att.filename}`}
          onClick={() => setOpen(true)}
        >
          {body}
        </button>
        {open && (
          <PdfOverlay attachmentId={att.id} title={att.filename} onClose={() => setOpen(false)} />
        )}
      </>
    );
  }
  if (kind === "img") {
    return (
      <>
        <button
          type="button"
          className={`att-chip att-${kind}`}
          title={att.filename}
          aria-label={`open ${att.filename}`}
          onClick={() => setOpen(true)}
        >
          {body}
        </button>
        {open && (
          <Lightbox
            src={chatAttachmentUrl(att.id)}
            alt={att.filename}
            onClose={() => setOpen(false)}
          />
        )}
      </>
    );
  }
  return (
    <a
      className={`att-chip att-${kind}`}
      href={chatAttachmentUrl(att.id)}
      target="_blank"
      rel="noreferrer"
      title={att.filename}
    >
      {body}
    </a>
  );
}

// A terse human size for a chip's meta (the mock's "·3p" page hint isn't on the
// wire; the byte size is the calm stand-in).
function prettySize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}
