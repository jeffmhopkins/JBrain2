// jerv's `write_document` card (owner, 2026-12-16): a Markdown document the owner keeps. In the
// chat it previews its opening lines under its title; opened from the Artifacts panel it reads
// in full, with Share, Download and Copy as labelled buttons (the panel is where the owner goes
// to do something with it). The body renders through the reply's own <Markdown>, so it fetches
// nothing an answer couldn't (DESIGN.md "Agent tool views").

import { type ReactNode, useEffect, useRef, useState } from "react";
import { CopyIcon, DownloadIcon, NoteIcon, ShareIcon } from "../../components/icons";
import { Markdown } from "../markdown";

export interface DocumentData {
  title: string;
  markdown: string;
  words: number;
  /** Who else wrote this version: the chat that edited it here, or, on the card in the chat
   * that edited it, the chat it lives in (cross-chat X5b). */
  tag?: string;
}

function chatTitle(v: unknown): string | null {
  if (typeof v !== "object" || v === null) return null;
  const t = (v as { title?: unknown }).title;
  return typeof t === "string" && t.trim() ? t.trim() : "another chat";
}

export function documentData(data: Record<string, unknown>): DocumentData | null {
  const markdown = typeof data.markdown === "string" ? data.markdown : "";
  if (!markdown) return null;
  const title = typeof data.title === "string" && data.title.trim() ? data.title : "Document";
  const words =
    typeof data.words === "number" && data.words > 0
      ? data.words
      : markdown.split(/\s+/).filter(Boolean).length;
  const by = chatTitle(data.edited_by);
  const home = chatTitle(data.maker);
  const tag = by ? `edited by ${by}` : home ? `new version, in ${home}` : undefined;
  return tag ? { title, markdown, words, tag } : { title, markdown, words };
}

/** The download's name: the title in lowercase words joined by dashes, never empty. */
export function documentFilename(title: string): string {
  const slug = title
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 60);
  return `${slug || "document"}.md`;
}

function download(doc: DocumentData): void {
  const blob = new Blob([doc.markdown], { type: "text/markdown" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = documentFilename(doc.title);
  document.body.appendChild(a);
  a.click();
  a.remove();
  // Revoked at once, some WebKit builds (an iOS home-screen app) cancel the save.
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function copy(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

type Shared = "shared" | "copied" | "fallback" | "failed" | "canceled";

/** The phone's share sheet: the .md file where the browser shares files of that kind (iOS
 * does; Android's Chrome takes no .md), else the text itself, else the clipboard. */
export async function shareDocument(doc: DocumentData): Promise<Shared> {
  const sheet = typeof navigator.share === "function";
  if (sheet) {
    const file = new File([doc.markdown], documentFilename(doc.title), { type: "text/markdown" });
    const asFile =
      typeof navigator.canShare === "function" && navigator.canShare({ files: [file] });
    try {
      await navigator.share(
        asFile ? { title: doc.title, files: [file] } : { title: doc.title, text: doc.markdown },
      );
      return "shared";
    } catch (err) {
      // Closing the sheet is the owner's choice, not a failure to fall back from.
      if (err instanceof DOMException && err.name === "AbortError") return "canceled";
    }
  }
  if (!(await copy(doc.markdown))) return "failed";
  return sheet ? "fallback" : "copied";
}

const NOTE: Record<Shared, string> = {
  shared: "",
  canceled: "",
  copied: "No share sheet here, so it's copied instead",
  fallback: "The share sheet couldn't take it, so it's copied instead",
  failed: "Couldn't share or copy it",
};

// A chat preview stops after this many lines; the rest opens on tap or in Artifacts.
const PREVIEW_LINES = 14;

export function DocumentCard({
  data,
  full = false,
}: {
  data: Record<string, unknown>;
  /** Opened from the Artifacts panel: the whole document, with labelled actions. */
  full?: boolean;
}): ReactNode {
  const doc = documentData(data);
  const [open, setOpen] = useState(false);
  const [copied, setCopied] = useState(false);
  const [note, setNote] = useState("");
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => clearTimeout(timer.current ?? undefined), []);
  if (!doc) return null;

  const flash = (text: string) => {
    setNote(text);
    clearTimeout(timer.current ?? undefined);
    timer.current = setTimeout(() => {
      setNote("");
      setCopied(false);
    }, 2500);
  };
  const onCopy = async () => {
    const ok = await copy(doc.markdown);
    setCopied(ok);
    flash(ok ? "" : "Couldn't copy it");
  };
  const onShare = async () => flash(NOTE[await shareDocument(doc)]);

  const lines = doc.markdown.split("\n");
  const long = !full && lines.length > PREVIEW_LINES;
  const shown = long && !open ? lines.slice(0, PREVIEW_LINES).join("\n") : doc.markdown;
  const words = `${doc.words.toLocaleString()} word${doc.words === 1 ? "" : "s"}`;
  const actions = [
    { key: "share", label: "Share", icon: <ShareIcon size={15} />, run: onShare, aria: "Share" },
    {
      key: "download",
      label: "Download",
      icon: <DownloadIcon size={15} />,
      run: () => download(doc),
      aria: "Download as Markdown",
    },
    {
      key: "copy",
      label: copied ? "Copied" : "Copy",
      icon: <CopyIcon size={15} />,
      run: onCopy,
      aria: copied ? "Copied" : "Copy Markdown",
    },
  ];

  return (
    <div className={`tv-doc${full ? " tv-doc-full" : ""}`}>
      <div className="tv-doc-head">
        <span className="tv-doc-ic" aria-hidden="true">
          <NoteIcon size={16} />
        </span>
        <span className="tv-doc-titles">
          {/* Opened from Artifacts, the panel's own bar already names it. */}
          {!full && <span className="tv-doc-title">{doc.title}</span>}
          <span className="tv-doc-meta">
            Markdown · {words}
            {doc.tag ? ` · ${doc.tag}` : ""}
          </span>
        </span>
        {!full && (
          <span className="tv-doc-actions">
            {actions.map((a) => (
              <button
                type="button"
                key={a.key}
                className={`tv-doc-act${a.key === "copy" && copied ? " done" : ""}`}
                onClick={() => void a.run()}
                aria-label={a.aria}
                title={a.label}
              >
                {a.icon}
              </button>
            ))}
          </span>
        )}
      </div>
      {full && (
        <div className="tv-doc-bar">
          {actions.map((a) => (
            <button
              type="button"
              key={a.key}
              className={`tv-doc-btn${a.key === "copy" && copied ? " done" : ""}`}
              onClick={() => void a.run()}
              aria-label={a.aria}
            >
              {a.icon}
              <span>{a.label}</span>
            </button>
          ))}
        </div>
      )}
      {note && <output className="tv-doc-note">{note}</output>}
      <div className={`tv-doc-body${long && !open ? " tv-doc-clipped" : ""}`}>
        <Markdown text={shown} />
      </div>
      {long && (
        <button
          type="button"
          className="tv-doc-more"
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
        >
          {open ? "Show less" : `Show all ${lines.length} lines`}
        </button>
      )}
    </div>
  );
}
