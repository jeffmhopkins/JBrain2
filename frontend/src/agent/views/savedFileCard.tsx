// jerv's `save_file` card (owner, 2026-12-19: "save images or files from the Web to artifacts
// to use"): a file kept from the web as a chat attachment. A song or clip plays in place; any
// file downloads. The bytes come from the chat-attachment route by id, never from the site's
// URL, which is shown as its host only (DESIGN.md "Agent tool views").

import type { ReactNode } from "react";
import { chatAttachmentUrl } from "../../api/client";
import { DownloadIcon, FileIcon, SpeakerIcon, VideoIcon } from "../../components/icons";
import { PdfCard } from "./pdfCard";

export interface SavedFile {
  id: string;
  filename: string;
  mediaType: string;
  sizeBytes: number;
  host: string;
}

export function savedFile(data: Record<string, unknown>): SavedFile | null {
  const id = typeof data.attachment_id === "string" ? data.attachment_id : "";
  if (!id) return null;
  const str = (v: unknown) => (typeof v === "string" ? v : "");
  let host = "";
  try {
    host = new URL(str(data.source_url)).hostname.replace(/^www\./, "");
  } catch {
    host = "";
  }
  const size = typeof data.size_bytes === "number" && data.size_bytes > 0 ? data.size_bytes : 0;
  return {
    id,
    filename: str(data.filename) || "File",
    mediaType: str(data.media_type),
    sizeBytes: size,
    host,
  };
}

export function fileSize(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

/** What the file is, in a word the owner reads: its extension, else its kind. */
function typeWord(f: SavedFile): string {
  const ext = f.filename.includes(".") ? f.filename.split(".").pop() : "";
  if (ext && ext.length <= 5) return ext.toUpperCase();
  return f.mediaType.split("/")[0] || "File";
}

export function SavedFileCard({ data }: { data: Record<string, unknown> }): ReactNode {
  const f = savedFile(data);
  if (!f) return null;
  // A PDF from the web reads in the app's viewer, as one jerv made does.
  if (f.mediaType === "application/pdf") return <PdfCard data={data} />;
  const src = chatAttachmentUrl(f.id);
  const audio = f.mediaType.startsWith("audio/");
  const video = f.mediaType.startsWith("video/");
  const icon = audio ? (
    <SpeakerIcon size={16} />
  ) : video ? (
    <VideoIcon size={16} />
  ) : (
    <FileIcon size={16} />
  );
  const meta = [typeWord(f), f.sizeBytes ? fileSize(f.sizeBytes) : "", f.host && `from ${f.host}`]
    .filter(Boolean)
    .join(" · ");
  return (
    <div className="tv-doc tv-saved">
      <div className="tv-doc-head">
        <span className="tv-doc-ic tv-saved-ic" aria-hidden="true">
          {icon}
        </span>
        <span className="tv-doc-titles">
          <span className="tv-doc-title">{f.filename}</span>
          <span className="tv-doc-meta">{meta}</span>
        </span>
        <span className="tv-doc-actions">
          <a
            className="tv-doc-act"
            href={src}
            download={f.filename}
            aria-label={`Download ${f.filename}`}
            title="Download"
          >
            <DownloadIcon size={15} />
          </a>
        </span>
      </div>
      {audio && (
        // biome-ignore lint/a11y/useMediaCaption: a song from the web carries no captions
        <audio className="tv-saved-media" controls preload="metadata" src={src} />
      )}
      {video && (
        // biome-ignore lint/a11y/useMediaCaption: a clip from the web carries no captions
        <video className="tv-saved-media" controls playsInline preload="metadata" src={src} />
      )}
    </div>
  );
}
