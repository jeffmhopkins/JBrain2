// The app's own PDF viewer (owner, 2026-12-30: "We need to allow it, along with a native In app
// view"). A PDF used to open in a browser tab, which on Android only downloads it. Here each
// page is a picture the box draws (`/chat-attachments/{id}/pdf/{page}/{width}`, PyMuPDF), laid
// out at its own shape before it loads, so a long report scrolls like any page in the app with
// no PDF engine shipped to the phone. Zoom is the − / + buttons, a pinch, or a double tap; past
// fit width the box's wider drawing is asked for, so text stays sharp.

import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  type PdfLayout,
  type PdfPageWidth,
  api,
  chatAttachmentPdfPageUrl,
  chatAttachmentUrl,
} from "../api/client";
import { useBackLayer } from "../backLayers";
import {
  DownloadIcon,
  ExternalLinkIcon,
  FitIcon,
  MinusIcon,
  PlusIcon,
  ShareIcon,
  XIcon,
} from "../components/icons";

const ZOOMS = [1, 1.5, 2, 3] as const;
const MIN_ZOOM = 1;
const MAX_ZOOM = 4;
// Past this the 1280px drawing is upscaled enough to blur on a phone, so the 2560 one loads.
const SHARP_ZOOM = 1.25;
// A double tap's two taps land within this long of each other.
const DOUBLE_TAP_MS = 300;
// A US Letter sheet, for a page the layout didn't list (a file past the box's page cap).
const LETTER: [number, number] = [612, 792];

export function clampZoom(z: number): number {
  return Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, Math.round(z * 100) / 100));
}

/** The next preset up or down from `z`, so − and + step through fit, 1.5×, 2×, 3×. */
export function stepZoom(z: number, dir: 1 | -1): number {
  if (dir > 0) return ZOOMS.find((p) => p > z + 0.01) ?? MAX_ZOOM;
  return [...ZOOMS].reverse().find((p) => p < z - 0.01) ?? MIN_ZOOM;
}

export function pageWidthFor(zoom: number): PdfPageWidth {
  return zoom > SHARP_ZOOM ? 2560 : 1280;
}

/** The page whose top is nearest above the viewport's middle, from 1. */
export function currentPage(tops: readonly number[], scrollTop: number, height: number): number {
  const mid = scrollTop + height / 2;
  let at = 0;
  for (let i = 0; i < tops.length; i++) {
    if ((tops[i] ?? 0) <= mid) at = i;
    else break;
  }
  return at + 1;
}

/** The download's name: the title, ending in .pdf. */
export function pdfFilename(title: string): string {
  const base = title.trim() || "document";
  return /\.pdf$/i.test(base) ? base : `${base}.pdf`;
}

type ShareNote = "" | "copied" | "failed";

async function sharePdf(id: string, name: string, title: string): Promise<ShareNote> {
  const href = new URL(chatAttachmentUrl(id), window.location.href).href;
  if (typeof navigator.share === "function") {
    try {
      const blob = await api.fetchChatAttachment(id);
      const file = new File([blob], name, { type: "application/pdf" });
      if (typeof navigator.canShare === "function" && navigator.canShare({ files: [file] })) {
        await navigator.share({ title, files: [file] });
        return "";
      }
    } catch (err) {
      // Closing the sheet is the owner's choice, not a failure to fall back from.
      if (err instanceof DOMException && err.name === "AbortError") return "";
    }
  }
  try {
    await navigator.clipboard.writeText(href);
    return "copied";
  } catch {
    return "failed";
  }
}

export function PdfViewer({
  attachmentId,
  title,
}: {
  attachmentId: string;
  title: string;
}): ReactNode {
  const [layout, setLayout] = useState<PdfLayout | null>(null);
  const [error, setError] = useState("");
  const [zoom, setZoom] = useState(1);
  const [page, setPage] = useState(1);
  const [note, setNote] = useState<ShareNote>("");
  const scroller = useRef<HTMLDivElement | null>(null);
  const pages = useRef<(HTMLElement | null)[]>([]);
  const zoomRef = useRef(zoom);
  zoomRef.current = zoom;

  useEffect(() => {
    let live = true;
    setLayout(null);
    setError("");
    api.chatAttachmentPdfLayout(attachmentId).then(
      (l) => {
        if (live) setLayout(l);
      },
      (err: unknown) => {
        if (live) setError(err instanceof Error ? err.message : "This PDF couldn't be opened.");
      },
    );
    return () => {
      live = false;
    };
  }, [attachmentId]);

  const onScroll = useCallback(() => {
    const el = scroller.current;
    if (!el) return;
    const tops = pages.current.map((p) => (p ? p.offsetTop - el.offsetTop : 0));
    setPage(currentPage(tops, el.scrollTop, el.clientHeight));
  }, []);

  // Zoom about a point of the viewport (a pinch's middle, a double tap), so what is under
  // the fingers stays there instead of the page jumping back to its left edge.
  const zoomAt = useCallback((next: number, cx?: number, cy?: number) => {
    const el = scroller.current;
    const before = zoomRef.current;
    const z = clampZoom(next);
    if (!el || z === before) {
      setZoom(z);
      return;
    }
    const x = cx ?? el.clientWidth / 2;
    const y = cy ?? el.clientHeight / 2;
    const fx = (el.scrollLeft + x) / before;
    const fy = (el.scrollTop + y) / before;
    zoomRef.current = z;
    setZoom(z);
    requestAnimationFrame(() => {
      el.scrollLeft = fx * z - x;
      el.scrollTop = fy * z - y;
    });
  }, []);

  // A two-finger pinch zooms; one finger scrolls natively. Touch events, not pointer events,
  // and not passive: the browser's own pinch must be stopped to read ours.
  useEffect(() => {
    const el = scroller.current;
    if (!el) return;
    let start: { d: number; z: number; cx: number; cy: number } | null = null;
    let lastTap = 0;
    const spread = (t: TouchList) => {
      const a = t[0];
      const b = t[1];
      if (!a || !b) return null;
      const r = el.getBoundingClientRect();
      return {
        d: Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY) || 1,
        cx: (a.clientX + b.clientX) / 2 - r.left,
        cy: (a.clientY + b.clientY) / 2 - r.top,
      };
    };
    const onStart = (e: TouchEvent) => {
      if (e.touches.length === 2) {
        const s = spread(e.touches);
        if (s) start = { ...s, z: zoomRef.current };
        return;
      }
      if (e.touches.length === 1) {
        const now = Date.now();
        const t = e.touches[0];
        if (now - lastTap < DOUBLE_TAP_MS && t) {
          e.preventDefault();
          const r = el.getBoundingClientRect();
          const next = zoomRef.current > 1.05 ? 1 : 2;
          zoomAt(next, t.clientX - r.left, t.clientY - r.top);
          lastTap = 0;
        } else lastTap = now;
      }
    };
    const onMove = (e: TouchEvent) => {
      if (!start || e.touches.length !== 2) return;
      e.preventDefault();
      const s = spread(e.touches);
      if (s) zoomAt((start.z * s.d) / start.d, start.cx, start.cy);
    };
    const onEnd = (e: TouchEvent) => {
      if (e.touches.length < 2) start = null;
    };
    el.addEventListener("touchstart", onStart, { passive: false });
    el.addEventListener("touchmove", onMove, { passive: false });
    el.addEventListener("touchend", onEnd);
    el.addEventListener("touchcancel", onEnd);
    return () => {
      el.removeEventListener("touchstart", onStart);
      el.removeEventListener("touchmove", onMove);
      el.removeEventListener("touchend", onEnd);
      el.removeEventListener("touchcancel", onEnd);
    };
  }, [zoomAt]);

  const name = pdfFilename(title);
  const href = chatAttachmentUrl(attachmentId);
  const width = pageWidthFor(zoom);
  const total = layout?.pages ?? 0;
  const listed = layout?.sizes.length ?? 0;
  const share = async () => {
    const out = await sharePdf(attachmentId, name, title);
    setNote(out);
    if (out) setTimeout(() => setNote(""), 2500);
  };

  return (
    <div className="pdfv">
      <div className="pdfv-bar">
        <span className="pdfv-count" aria-live="polite">
          {total > 0 ? `${page} / ${total}` : error ? "" : "Opening…"}
        </span>
        <span className="pdfv-zoom">
          <button
            type="button"
            className="pdfv-btn"
            aria-label="Zoom out"
            disabled={zoom <= MIN_ZOOM}
            onClick={() => zoomAt(stepZoom(zoom, -1))}
          >
            <MinusIcon size={15} />
          </button>
          <button
            type="button"
            className="pdfv-btn pdfv-pct"
            aria-label="Fit to width"
            onClick={() => zoomAt(1)}
          >
            {zoom === 1 ? <FitIcon size={15} /> : `${Math.round(zoom * 100)}%`}
          </button>
          <button
            type="button"
            className="pdfv-btn"
            aria-label="Zoom in"
            disabled={zoom >= MAX_ZOOM}
            onClick={() => zoomAt(stepZoom(zoom, 1))}
          >
            <PlusIcon size={15} />
          </button>
        </span>
        <span className="pdfv-acts">
          <button
            type="button"
            className="pdfv-btn"
            aria-label="Share"
            onClick={() => void share()}
          >
            <ShareIcon size={15} />
          </button>
          <a className="pdfv-btn" href={href} download={name} aria-label={`Download ${name}`}>
            <DownloadIcon size={15} />
          </a>
        </span>
      </div>
      {note && (
        <output className="pdfv-note">
          {note === "copied" ? "No share sheet here, so its link is copied" : "Couldn't share it"}
        </output>
      )}
      {error ? (
        <div className="pdfv-error">
          <p>{error}</p>
          <a className="pdfv-open" href={href} target="_blank" rel="noreferrer">
            <ExternalLinkIcon size={14} /> Open it outside the app
          </a>
        </div>
      ) : (
        <div className="pdfv-scroll" ref={scroller} onScroll={onScroll}>
          <div className="pdfv-pages" style={{ width: `${zoom * 100}%` }}>
            {Array.from({ length: listed }, (_, i) => {
              const [w, h] = layout?.sizes[i] ?? LETTER;
              const n = i + 1;
              return (
                <figure
                  key={n}
                  className="pdfv-page"
                  ref={(el) => {
                    pages.current[i] = el;
                  }}
                  style={{ aspectRatio: `${w} / ${h}` }}
                >
                  <img
                    src={chatAttachmentPdfPageUrl(attachmentId, n, width)}
                    alt={`Page ${n} of ${total}`}
                    loading={n <= 2 ? "eager" : "lazy"}
                    decoding="async"
                    draggable={false}
                  />
                </figure>
              );
            })}
            {total > listed && (
              <p className="pdfv-more">
                Showing the first {listed} of {total} pages.{" "}
                <a href={href} download={name}>
                  Download it
                </a>{" "}
                to read the rest.
              </p>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

/** The viewer full screen over the chat, for a PDF opened from its card or its chip rather
 * than from the Artifacts panel. Back, Escape and the close button dismiss it, as the photo
 * viewer does. */
export function PdfOverlay({
  attachmentId,
  title,
  onClose,
}: {
  attachmentId: string;
  title: string;
  onClose: () => void;
}): ReactNode {
  useBackLayer(onClose);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      // The top layer: Escape closes it alone, not a sheet beneath it.
      e.stopImmediatePropagation();
      onClose();
    };
    window.addEventListener("keydown", onKey, true);
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", onKey, true);
      document.body.style.overflow = prevOverflow;
    };
  }, [onClose]);
  return createPortal(
    <section className="pdfv-overlay" aria-label={title}>
      <div className="pdfv-overlay-bar">
        <span className="pdfv-overlay-title">{title}</span>
        <button type="button" className="pdfv-btn" aria-label="Close" onClick={onClose}>
          <XIcon size={16} />
        </button>
      </div>
      <PdfViewer attachmentId={attachmentId} title={title} />
    </section>,
    document.body,
  );
}
