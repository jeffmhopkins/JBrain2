import type { ReactNode } from "react";
import { chatAttachmentUrl } from "../api/client";
import { FileIcon, ImageIcon } from "../components/icons";
import { attachmentKind } from "./attachmentKind";
import type { ChatAttachment } from "./types";

// A compact attachment chip inside a user bubble (mock B): a type-tinted icon, the
// filename (ellipsized), and a size meta. Tapping it downloads the file. The accent
// class matches the composer's staged chips so the two read identically.
export function AttachmentChip({ att }: { att: ChatAttachment }): ReactNode {
  const kind = attachmentKind(att.media_type);
  const Icon = kind === "img" ? ImageIcon : FileIcon;
  return (
    <a
      className={`att-chip att-${kind}`}
      href={chatAttachmentUrl(att.id)}
      target="_blank"
      rel="noreferrer"
      title={att.filename}
    >
      <Icon size={13} />
      <span className="att-name">{att.filename}</span>
      <span className="att-meta">{prettySize(att.size_bytes)}</span>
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
