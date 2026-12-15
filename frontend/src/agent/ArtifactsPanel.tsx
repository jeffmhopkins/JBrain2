// The Artifacts panel (left swipe in a chat; it took the Proposals panel's place, owner
// 2026-12-14): everything this conversation made or was given — jerv's images, canvases
// and rendered pages, music, research reports and video analyses, and the files the owner
// attached. Per conversation by construction: it is folded from the open chat's own
// transcript (`collectArtifacts`). A tap opens or plays the thing where it stands: a still
// in the full-screen viewer, a track or report on its own card here in the panel, an
// uploaded recording in the browser's player, any other file in a new tab.

import { type ReactNode, useEffect, useMemo, useState } from "react";
import { chatAttachmentUrl, generatedImageUrl } from "../api/client";
import {
  FileIcon,
  ImageIcon,
  MusicIcon,
  NoteIcon,
  SpeakerIcon,
  VideoIcon,
} from "../components/icons";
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
  if (a.kind === "image") return <ImageIcon size={18} />;
  return <FileIcon size={18} />;
}

export function ArtifactsPanel({ messages, onClose, shown = true }: Props): ReactNode {
  const artifacts = useMemo(() => collectArtifacts(messages), [messages]);
  const [open, setOpen] = useState<Artifact | null>(null);
  // Uploads' shapes, learned as their pictures load (the payload carries none).
  const [ratios, setRatios] = useState<Record<string, number>>({});
  // The stills as they stood when one was opened full screen, and which: the viewer pages
  // through them in the panel's order. A snapshot, so a still the chat makes while the
  // viewer is open can't shift the newest-first list under the picture being looked at.
  const [lightbox, setLightbox] = useState<{
    items: { key: string; src: string; alt: string }[];
    at: number;
  } | null>(null);
  useEffect(() => {
    if (!shown) setLightbox(null);
  }, [shown]);

  const stills = useMemo(() => artifacts.filter((a) => a.kind === "image"), [artifacts]);
  // The stills the viewer can show (a crop set opens on its card instead).
  const gallery = useMemo(
    () =>
      stills.flatMap((a) => {
        const src = stillSrc(a);
        return src ? [{ key: a.key, src, alt: a.title }] : [];
      }),
    [stills],
  );

  const tap = (a: Artifact) => {
    const at = gallery.findIndex((g) => g.key === a.key);
    if (at >= 0) setLightbox({ items: gallery, at });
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
        {artifacts.length > 0 && (
          // One shelf in the chat's own order, newest first and read row by row: a track
          // made between two pictures sits between them (owner, 2026-12-15).
          <div className="art-grid">
            {artifacts.map((a) => (
              <ArtifactTile
                key={a.key}
                a={a}
                ratio={ratios[a.key] ?? knownRatio(a)}
                onTap={tap}
                onRatio={(r) =>
                  setRatios((cur) => (cur[a.key] === r ? cur : { ...cur, [a.key]: r }))
                }
              />
            ))}
            {/* Soaks up the last row's slack, so its tiles keep their row height. */}
            <span className="art-grid-end" aria-hidden="true" />
          </div>
        )}
      </div>
      {lightbox && shown && lightbox.items[lightbox.at] && (
        <Lightbox
          src={lightbox.items[lightbox.at]?.src ?? ""}
          alt={lightbox.items[lightbox.at]?.alt ?? ""}
          items={lightbox.items}
          startIndex={lightbox.at}
          onClose={() => setLightbox(null)}
        />
      )}
    </section>
  );
}

// A still's width over its height, when the payload says it; an upload's is learned
// when its picture loads. Everything that isn't a picture is a square.
function knownRatio(a: Artifact): number {
  if (a.kind !== "image" || "view" in a) return 1;
  return "width" in a && a.width && a.height ? a.width / a.height : 1;
}

function ArtifactTile({
  a,
  ratio,
  onTap,
  onRatio,
}: {
  a: Artifact;
  ratio: number;
  onTap: (a: Artifact) => void;
  onRatio: (ratio: number) => void;
}): ReactNode {
  const src = stillSrc(a);
  const made = "made" in a && a.made ? a.made : "";
  const tag = a.origin === "upload" ? "yours" : made;
  // A card's kind is visible text the label would otherwise hide from a screen reader.
  const kind = src ? made : KIND_LABEL[a.kind];
  const label = `${a.title} · ${kind ? `${kind} · ` : ""}${origin(a)}`;
  // Justified rows: a tile grows in proportion to its shape, so every tile in a row
  // shares one height and each keeps its own aspect ratio, uncropped.
  // The basis carries the 2px border too, so every picture's height comes out equal.
  const style = { flexGrow: ratio, flexBasis: `calc(${ratio} * var(--art-row-h) + 2px)` };
  const inner = src ? (
    <img
      src={src}
      alt=""
      loading="lazy"
      style={{ aspectRatio: `${ratio}` }}
      onLoad={(e) => {
        const { naturalWidth: w, naturalHeight: h } = e.currentTarget;
        if (w > 0 && h > 0) onRatio(w / h);
      }}
    />
  ) : (
    <span className={`art-card art-${a.kind}`}>
      <span className="art-card-ic" aria-hidden="true">
        <RowIcon a={a} />
      </span>
      <span className="art-card-title">{a.title}</span>
      <span className="art-card-kind">{KIND_LABEL[a.kind]}</span>
    </span>
  );
  // Pictures only: on a card the pill would sit over its glyph, and the label says it.
  const tagEl = src && tag ? <span className="art-tile-tag">{tag}</span> : null;
  // A file the browser can't show in the panel opens in a new tab, as its chat chip does.
  if (a.kind === "file" && !("view" in a)) {
    return (
      <a
        className="art-tile"
        style={style}
        aria-label={label}
        href={chatAttachmentUrl(a.attachmentId)}
        target="_blank"
        rel="noreferrer"
      >
        {inner}
        {tagEl}
      </a>
    );
  }
  return (
    <button
      type="button"
      className="art-tile"
      style={style}
      aria-label={label}
      onClick={() => onTap(a)}
    >
      {inner}
      {tagEl}
    </button>
  );
}

const KIND_LABEL: Record<Artifact["kind"], string> = {
  image: "crops",
  audio: "audio",
  video: "video",
  report: "report",
  file: "file",
};
