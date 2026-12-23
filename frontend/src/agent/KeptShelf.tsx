// The Kept shelf (docs/archive/CHAT_PANEL_TABS_PLAN.md W3): what the owner tagged Keep, saved
// when its chat was deleted. Deleting a chat deletes its artifacts (owner 2026-12-22), so this
// is the one place a kept picture, track, video, document or report lives on, each labelled
// with the chat it came from. It reads `/api/kept`, which knows nothing about where the shelf
// is drawn: it opens from the top of the Chats list today and could move without a server change.

import { type ReactNode, useEffect, useState } from "react";
import {
  type KeptArtifact,
  api,
  generatedImageSmallUrl,
  generatedImageUrl,
  keptFileUrl,
  keptSmallUrl,
} from "../api/client";
import { PinIcon } from "../components/icons";
import { Lightbox } from "./views/Lightbox";
import { DocumentCard } from "./views/documentCard";
import { ToolView } from "./views/registry";

const KIND: Record<KeptArtifact["kind"], string> = {
  image: "picture",
  audio: "audio",
  video: "video",
  report: "report",
  document: "doc",
  plan: "plan",
  file: "file",
};

const GLYPH: Record<KeptArtifact["kind"], string> = {
  image: "▧",
  audio: "♪",
  video: "▶\uFE0E",
  report: "⌕",
  document: "¶",
  plan: "☰",
  file: "▤",
};

const DAY = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" });

/** The still a tile shows: a render by its own id (its row outlives the chat), or a kept
 * picture file from the shelf. */
// The full file a tile falls back to when its small version fails (a GIF, kept whole).
function fullStillOf(k: KeptArtifact): string | null {
  const id = k.view?.data?.image_id;
  if (k.view?.view === "generated_image" && typeof id === "string" && id) {
    return generatedImageUrl(id);
  }
  if (k.has_file && k.media_type.startsWith("image/")) return keptFileUrl(k.id);
  return null;
}

function stillOf(k: KeptArtifact): string | null {
  const id = k.view?.data?.image_id;
  if (k.view?.view === "generated_image" && typeof id === "string" && id) {
    return generatedImageSmallUrl(id);
  }
  if (k.has_file && k.media_type.startsWith("image/")) return keptSmallUrl(k.id);
  return null;
}

const nameOf = (k: KeptArtifact) => k.name || k.title || k.filename || "Kept artifact";

/** The shelf's items, read when `on` and again whenever `stamp` changes; null until read. */
export function useKept(
  on: boolean,
  stamp: number | string = 0,
): [KeptArtifact[] | null, (id: string) => Promise<void>] {
  const [items, setItems] = useState<KeptArtifact[] | null>(null);
  // biome-ignore lint/correctness/useExhaustiveDependencies: `stamp` asks for a fresh read.
  useEffect(() => {
    if (!on) return;
    let live = true;
    api
      .keptArtifacts()
      .then((k) => live && setItems(k))
      .catch(() => live && setItems([]));
    return () => {
      live = false;
    };
  }, [on, stamp]);
  const remove = async (id: string) => {
    await api.removeKept(id);
    setItems((cur) => (cur ? cur.filter((k) => k.id !== id) : cur));
  };
  return [items, remove];
}

export function KeptShelf({
  items,
  onRemove,
  onClose,
}: {
  items: KeptArtifact[] | null;
  onRemove: (id: string) => Promise<void>;
  onClose: () => void;
}): ReactNode {
  const [open, setOpen] = useState<KeptArtifact | null>(null);
  if (open) {
    return <KeptViewer k={open} onBack={() => setOpen(null)} onRemove={onRemove} />;
  }
  return (
    <section className="panel-content" aria-label="Kept">
      <div className="panel-bar">
        <button type="button" className="back" aria-label="Back to chats" onClick={onClose}>
          ‹
        </button>
        <span className="ttl">Kept</span>
        <span className="sub">outlives its chat</span>
      </div>
      <div className="panel-body kept-body">
        {items === null ? (
          <p className="panel-empty">Loading…</p>
        ) : items.length === 0 ? (
          <p className="panel-empty">
            Nothing kept yet. Tag an artifact Keep and it stays here when its chat is deleted.
          </p>
        ) : (
          <div className="art-grid kept-grid">
            {items.map((k) => {
              const src = stillOf(k);
              return (
                <button
                  type="button"
                  key={k.id}
                  className="art-tile kept-tile"
                  aria-label={`${nameOf(k)}${k.role === "final" ? " · final" : ""} · from ${
                    k.chat_title || "a deleted chat"
                  }`}
                  onClick={() => setOpen(k)}
                >
                  {src ? (
                    <img
                      className="kept-pic"
                      src={src}
                      alt=""
                      loading="lazy"
                      onError={(e) => {
                        const full = fullStillOf(k);
                        if (full && e.currentTarget.getAttribute("src") !== full)
                          e.currentTarget.src = full;
                      }}
                    />
                  ) : (
                    <span className={`art-card art-${k.kind}`}>
                      <span className="art-card-ic" aria-hidden="true">
                        {GLYPH[k.kind]}
                      </span>
                      <span className="art-card-title">{nameOf(k)}</span>
                      <span className="art-card-kind">{KIND[k.kind]}</span>
                    </span>
                  )}
                  <span className={`kept-from${src ? "" : " kept-from-card"}`}>
                    {k.chat_title || "a deleted chat"}
                  </span>
                  {k.role === "final" && (
                    <span className="art-tile-star" aria-hidden="true">
                      ★
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        )}
      </div>
    </section>
  );
}

function KeptViewer({
  k,
  onBack,
  onRemove,
}: {
  k: KeptArtifact;
  onBack: () => void;
  onRemove: (id: string) => Promise<void>;
}): ReactNode {
  const [armed, setArmed] = useState(false);
  const [failed, setFailed] = useState(false);
  const [zoom, setZoom] = useState(false);
  const file = k.has_file ? keptFileUrl(k.id) : null;
  return (
    <section className="panel-content" aria-label={nameOf(k)}>
      <div className="panel-bar">
        <button type="button" className="back" aria-label="Back to Kept" onClick={onBack}>
          ‹
        </button>
        <span className="ttl">{nameOf(k)}</span>
        <span className="sub">kept</span>
      </div>
      <div className="panel-body art-viewer">
        <p className="kept-meta">
          <span className="ico-inline">
            <PinIcon />
          </span>
          Kept from <b>{k.chat_title || "a deleted chat"}</b> · {DAY.format(new Date(k.kept_at))}
        </p>
        {k.note && <p className="art-label-text">{k.note}</p>}
        {/* A kept file plays from the shelf's own copy; its card would read the chat's. */}
        {file && k.view?.view === "video_analysis" ? (
          // The analysis is what was kept; its video plays from the shelf's copy.
          <ToolView
            payload={{ ...k.view, data: { ...k.view.data, source: "kept", kept_id: k.id } }}
          />
        ) : !file && k.view?.view === "markdown_document" ? (
          <DocumentCard data={k.view.data} full />
        ) : !file && k.view ? (
          <ToolView payload={k.view} />
        ) : file && k.media_type.startsWith("image/") ? (
          // The panel scrolls, so the still zooms in the full-screen viewer, not in place.
          <button
            type="button"
            className="kept-full-open"
            aria-label={`Zoom ${nameOf(k)}`}
            onClick={() => setZoom(true)}
          >
            <img className="kept-full" src={file} alt={nameOf(k)} />
          </button>
        ) : file && k.media_type.startsWith("audio/") ? (
          // biome-ignore lint/a11y/useMediaCaption: the owner's own recording has no captions
          <audio controls src={file} />
        ) : file && k.media_type.startsWith("video/") ? (
          // biome-ignore lint/a11y/useMediaCaption: the owner's own video has no captions
          <video controls playsInline src={file} />
        ) : file ? (
          <a className="plan-mini" href={file} target="_blank" rel="noreferrer">
            Open {k.filename || "file"}
          </a>
        ) : null}
        {zoom && file && <Lightbox src={file} alt={nameOf(k)} onClose={() => setZoom(false)} />}
        <div className="cp-danger">
          <button
            type="button"
            className={`plan-mini cp-delete${armed ? " armed" : ""}`}
            onClick={() => {
              if (!armed) {
                setArmed(true);
                return;
              }
              onRemove(k.id).then(onBack, () => setFailed(true));
            }}
          >
            {armed ? "Tap again to remove" : "Remove from Kept"}
          </button>
          <span className="fb-sr-only" aria-live="polite">
            {armed ? "Tap again to remove it from Kept" : ""}
          </span>
        </div>
        {failed && (
          <p className="pc-error" role="alert">
            Couldn’t remove it. Try again.
          </p>
        )}
      </div>
    </section>
  );
}
