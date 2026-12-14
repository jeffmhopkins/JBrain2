// The Artifacts panel (left swipe in a chat; it took the Proposals panel's place, owner
// 2026-12-14): everything this conversation made or was given — jerv's images, canvases
// and rendered pages, music, research reports and video analyses, and the files the owner
// attached. Per conversation by construction: it is folded from the open chat's own
// transcript (`collectArtifacts`). A tap opens or plays the thing where it stands: a still
// in the full-screen viewer, a track or report on its own card here in the panel, an
// uploaded recording in the browser's player, any other file in a new tab.

import { type ReactNode, useEffect, useMemo, useState } from "react";
import { chatAttachmentUrl, generatedImageUrl } from "../api/client";
import { FileIcon, MusicIcon, NoteIcon, SpeakerIcon, VideoIcon } from "../components/icons";
import { type Artifact, collectArtifacts } from "./artifacts";
import type { TranscriptMessage } from "./transcript";
import { Lightbox } from "./views/Lightbox";
import { ToolView } from "./views/registry";

interface Props {
  messages: readonly TranscriptMessage[];
  onClose: () => void;
  /** The panel is on screen. The full-screen viewer is portaled out of the panel, so
   * when the panel closes (back gesture, swipe) the viewer is dropped with it rather
   * than left over the bare chat. */
  shown?: boolean;
}

function stillSrc(a: Artifact): string | null {
  if (a.kind !== "image" || "view" in a) return null;
  if (a.imageId) return generatedImageUrl(a.imageId);
  if (a.attachmentId) return chatAttachmentUrl(a.attachmentId);
  return null;
}

function origin(a: Artifact): string {
  return a.origin === "made" ? "made in this chat" : "you attached";
}

function RowIcon({ a }: { a: Artifact }): ReactNode {
  if (a.kind === "audio") return "view" in a ? <MusicIcon size={18} /> : <SpeakerIcon size={18} />;
  if (a.kind === "video") return <VideoIcon size={18} />;
  if (a.kind === "report") return <NoteIcon size={18} />;
  return <FileIcon size={18} />;
}

export function ArtifactsPanel({ messages, onClose, shown = true }: Props): ReactNode {
  const artifacts = useMemo(() => collectArtifacts(messages), [messages]);
  const [open, setOpen] = useState<Artifact | null>(null);
  const [lightbox, setLightbox] = useState<{ src: string; alt: string } | null>(null);
  useEffect(() => {
    if (!shown) setLightbox(null);
  }, [shown]);

  const stills = artifacts.filter((a) => a.kind === "image");
  const media = artifacts.filter((a) => a.kind === "audio" || a.kind === "video");
  const docs = artifacts.filter((a) => a.kind === "report" || a.kind === "file");

  const tap = (a: Artifact) => {
    const src = stillSrc(a);
    if (src) setLightbox({ src, alt: a.title });
    else setOpen(a);
  };

  if (open) {
    return (
      <section className="panel-content" aria-label={open.title}>
        <div className="panel-bar">
          <button
            type="button"
            className="back"
            aria-label="Back to artifacts"
            onClick={() => setOpen(null)}
          >
            ‹
          </button>
          <span className="ttl">{open.title}</span>
        </div>
        <div className="panel-body art-viewer">
          {"view" in open ? (
            <ToolView payload={open.view} />
          ) : open.kind === "audio" ? (
            // biome-ignore lint/a11y/useMediaCaption: the owner's own recording has no captions
            <audio controls autoPlay src={chatAttachmentUrl(open.attachmentId)} />
          ) : open.kind === "video" ? (
            // biome-ignore lint/a11y/useMediaCaption: the owner's own recording has no captions
            <video controls autoPlay playsInline src={chatAttachmentUrl(open.attachmentId)} />
          ) : null}
        </div>
      </section>
    );
  }

  return (
    <section className="panel-content" aria-label="Artifacts">
      <div className="panel-bar">
        <button type="button" className="back" aria-label="Back to chat" onClick={onClose}>
          ‹
        </button>
        <span className="ttl">Artifacts</span>
        <span className="sub">this chat{artifacts.length > 0 ? ` · ${artifacts.length}` : ""}</span>
      </div>
      <div className="panel-body">
        {artifacts.length === 0 && (
          <div className="panel-empty">
            Nothing here yet. Images, music, reports and the files you attach in this chat collect
            here.
          </div>
        )}
        {stills.length > 0 && (
          <>
            <div className="art-sect">Images</div>
            <div className="art-grid">
              {stills.map((a) => {
                const src = stillSrc(a);
                return (
                  <button
                    type="button"
                    key={a.key}
                    className="art-tile"
                    aria-label={`${a.title} · ${origin(a)}`}
                    onClick={() => tap(a)}
                  >
                    {src ? (
                      <img src={src} alt="" loading="lazy" />
                    ) : (
                      <span className="art-tile-set">{a.title}</span>
                    )}
                    {a.origin === "upload" && <span className="art-tile-tag">yours</span>}
                  </button>
                );
              })}
            </div>
          </>
        )}
        {media.length > 0 && (
          <>
            <div className="art-sect">Audio &amp; video</div>
            {media.map((a) => (
              <ArtifactRow key={a.key} a={a} onTap={tap} />
            ))}
          </>
        )}
        {docs.length > 0 && (
          <>
            <div className="art-sect">Reports &amp; files</div>
            {docs.map((a) => (
              <ArtifactRow key={a.key} a={a} onTap={tap} />
            ))}
          </>
        )}
      </div>
      {lightbox && shown && (
        <Lightbox src={lightbox.src} alt={lightbox.alt} onClose={() => setLightbox(null)} />
      )}
    </section>
  );
}

function ArtifactRow({ a, onTap }: { a: Artifact; onTap: (a: Artifact) => void }): ReactNode {
  const inner = (
    <>
      <span className={`art-ic art-${a.kind}`} aria-hidden="true">
        <RowIcon a={a} />
      </span>
      <span className="art-text">
        <span className="art-title">{a.title}</span>
        <span className="art-meta">{origin(a)}</span>
      </span>
    </>
  );
  // A file the browser can't show in the panel opens in a new tab, as its chat chip does.
  if (a.kind === "file" && !("view" in a)) {
    return (
      <a
        className="art-row"
        href={chatAttachmentUrl(a.attachmentId)}
        target="_blank"
        rel="noreferrer"
      >
        {inner}
      </a>
    );
  }
  return (
    <button type="button" className="art-row" onClick={() => onTap(a)}>
      {inner}
    </button>
  );
}
