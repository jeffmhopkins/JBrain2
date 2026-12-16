// The Artifacts panel (left swipe in a chat; it took the Proposals panel's place, owner
// 2026-12-14): everything this conversation made or was given — jerv's images, canvases
// and rendered pages, music, research reports, Markdown documents and video analyses, and the
// files the owner attached. Per conversation by construction: it is folded from the open chat's own
// transcript (`collectArtifacts`). A tap opens or plays the thing where it stands: a still
// in the full-screen viewer, a track or report on its own card here in the panel (a document
// in full, with Share, Download and Copy), an
// uploaded recording in the browser's player, any other file in a new tab. A video's tile
// is a still from it under a play badge (owner, 2026-12-15), not a glyph card.

import { type ReactNode, useEffect, useMemo, useState } from "react";
import {
  api,
  chatAttachmentThumbUrl,
  chatAttachmentUrl,
  generatedImageUrl,
  generatedVideoPosterUrl,
} from "../api/client";
import {
  FileIcon,
  ImageIcon,
  MusicIcon,
  NoteIcon,
  PersonSolidIcon,
  PlaySolidIcon,
  SpeakerIcon,
  VideoIcon,
} from "../components/icons";
import { type Artifact, collectArtifacts, isMine } from "./artifacts";
import type { TranscriptMessage } from "./transcript";
import { Lightbox } from "./views/Lightbox";
import { DocumentCard } from "./views/documentCard";
import { ToolView } from "./views/registry";
import { MAX_WAVE_BYTES, loadPeaks } from "./waveform";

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

// A video's length as the payload states it, in seconds: a render's once it finished (a
// card stored while it was still rendering has none), an analysis's always.
function knownDuration(a: Artifact): number {
  if (a.kind !== "video" || !("view" in a)) return 0;
  const { duration_s: s, duration_ms: ms } = a.view.data;
  if (typeof s === "number" && s > 0) return s;
  return typeof ms === "number" && ms > 0 ? ms / 1000 : 0;
}

// The player's way of writing a length: 0:07, 4:32, 1:02:09.
export function fmtLength(seconds: number): string {
  const t = Math.max(0, Math.round(seconds));
  const h = Math.floor(t / 3600);
  const m = Math.floor((t % 3600) / 60);
  const ss = String(t % 60).padStart(2, "0");
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${ss}` : `${m}:${ss}`;
}

// A video tile's picture: a rendered video's poster, an analysis's first sampled frame, or
// for a bare upload (which has no served still) the clip itself, paused on an early frame.
type VideoThumb = { img: string } | { clip: string };

const thumbSrc = (t: VideoThumb): string => ("img" in t ? t.img : t.clip);

// How often a tile asks after a render still running (the chat card polls faster).
const RENDER_POLL_MS = 5000;

/** `ready`: a render's poster exists only once it finished (the route 404s before). */
function videoThumb(a: Artifact, ready: boolean): VideoThumb | null {
  if (a.kind !== "video") return null;
  if (!("view" in a)) return { clip: `${chatAttachmentUrl(a.attachmentId)}#t=0.1` };
  const d = a.view.data;
  if (a.view.view === "generated_video")
    return ready && typeof d.video_id === "string"
      ? { img: generatedVideoPosterUrl(d.video_id) }
      : null;
  if (a.view.view === "video_analysis" && Array.isArray(d.frames)) {
    const attachmentId = typeof d.attachment_id === "string" ? d.attachment_id : "";
    for (const f of d.frames) {
      if (typeof f !== "object" || f === null) continue;
      const o = f as Record<string, unknown>;
      // A stream's frames carry their own small inline still; only a chat attachment's
      // stored frames have a served route (a note attachment's have none).
      if (typeof o.thumb_data_uri === "string" && o.thumb_data_uri)
        return { img: o.thumb_data_uri };
      if (d.source === "chat" && attachmentId && typeof o.thumb_id === "string")
        return { img: chatAttachmentThumbUrl(attachmentId, o.thumb_id) };
    }
  }
  return null;
}

// Where an audio tile's sound is fetched from, for its waveform: an upload by its
// attachment id, jerv's track by its music id. A loop or report has none.
function waveSource(a: Artifact): { kind: "att" | "music"; id: string } | null {
  if (a.kind !== "audio") return null;
  if (!("view" in a))
    return (a.sizeBytes ?? 0) > MAX_WAVE_BYTES ? null : { kind: "att", id: a.attachmentId };
  const id = a.view.data.music_id;
  return a.view.view === "generated_music" && typeof id === "string" && id
    ? { kind: "music", id }
    : null;
}

/** The sound's shape as bars, centred on a midline, in the card's own tint. */
function Waveform({ peaks }: { peaks: readonly number[] }): ReactNode {
  const h = 20;
  return (
    <svg
      className="art-card-wave"
      viewBox={`0 0 ${peaks.length} ${h}`}
      preserveAspectRatio="none"
      aria-hidden="true"
    >
      {peaks.map((p, i) => {
        // A floor, so a silent stretch still draws a line rather than a gap.
        const bar = Math.max(0.08, p) * h;
        return (
          // biome-ignore lint/suspicious/noArrayIndexKey: the bars are positional and fixed
          <rect key={i} x={i + 0.2} y={(h - bar) / 2} width={0.6} height={bar} rx={0.3} />
        );
      })}
    </svg>
  );
}

/** Whether `el` has come on screen (and stays true once it has). With no observer (an
 * old engine, a test DOM) everything counts as seen. */
function useSeen(el: Element | null): boolean {
  const [seen, setSeen] = useState(false);
  useEffect(() => {
    if (!el || seen) return;
    if (typeof IntersectionObserver === "undefined") {
      setSeen(true);
      return;
    }
    const io = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) setSeen(true);
    });
    io.observe(el);
    return () => io.disconnect();
  }, [el, seen]);
  return seen;
}

function origin(a: Artifact): string {
  return isMine(a) ? "you attached" : "made in this chat";
}

function RowIcon({ a }: { a: Artifact }): ReactNode {
  if (a.kind === "audio") return "view" in a ? <MusicIcon size={18} /> : <SpeakerIcon size={18} />;
  if (a.kind === "video") return <VideoIcon size={18} />;
  if (a.kind === "report" || a.kind === "document") return <NoteIcon size={18} />;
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
          {"view" in open && open.view.view === "markdown_document" ? (
            <DocumentCard data={open.view.data} full />
          ) : "view" in open ? (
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
            Nothing here yet. Images, music, reports, documents and the files you attach in this
            chat collect here.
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
  if (a.kind === "video" && "view" in a && a.view.view === "generated_video") {
    const { width: w, height: h } = a.view.data;
    return typeof w === "number" && typeof h === "number" && w > 0 && h > 0 ? w / h : 1;
  }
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
  // A render's card is stored when the render starts, so its payload may say "rendering"
  // with no length long after the video finished: ask the video's status, and keep asking
  // while it renders, so the tile gains its poster and length when the render lands.
  const renderId =
    "view" in a && a.view.view === "generated_video" ? String(a.view.data.video_id ?? "") : "";
  const payloadReady = "view" in a && a.view.data.status === "ready";
  const [rendered, setRendered] = useState(false);
  // A length learned after the payload: a render's status, or an upload clip's header.
  const [learned, setLearned] = useState(0);
  const seconds = learned || knownDuration(a);
  const settled =
    (payloadReady && knownDuration(a) > 0) || ("view" in a && a.view.data.status === "failed");
  useEffect(() => {
    if (!renderId || settled) return;
    let live = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let misses = 0;
    const check = () => {
      api
        .getGeneratedVideo(renderId)
        .then((v) => {
          if (!live) return;
          if (v.duration_s) setLearned(v.duration_s);
          if (v.status === "ready") setRendered(true);
          else if (v.status === "rendering") timer = setTimeout(check, RENDER_POLL_MS);
        })
        .catch(() => {
          // A blip mid-render is not the end: try again, a few times.
          misses += 1;
          if (live && misses < 5) timer = setTimeout(check, RENDER_POLL_MS);
        });
    };
    check();
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [renderId, settled]);
  const wave = waveSource(a);
  const waveKind = wave?.kind ?? "";
  const waveId = wave?.id ?? "";
  const [peaks, setPeaks] = useState<number[] | null>(null);
  const [tileEl, setTileEl] = useState<HTMLElement | null>(null);
  // Fetched only once the tile scrolls into view: a waveform costs the whole file, and a
  // long chat's tracks below the fold shouldn't download the moment the panel opens.
  const seen = useSeen(waveId ? tileEl : null);
  useEffect(() => {
    setPeaks(null);
    if (!waveId || !seen) return;
    let live = true;
    const fetchBlob = () =>
      waveKind === "music" ? api.fetchMusicAudio(waveId) : api.fetchChatAttachment(waveId);
    loadPeaks(`${waveKind}:${waveId}`, fetchBlob).then((p) => {
      if (live && p && p.length > 0) setPeaks(p);
    });
    return () => {
      live = false;
    };
  }, [waveKind, waveId, seen]);
  // A still that won't load (an old frame pruned, a clip the browser can't open) falls
  // back to the glyph card rather than an empty box; keyed by its src, so a new src tries.
  const [badSrc, setBadSrc] = useState("");
  const wanted = videoThumb(a, payloadReady || rendered);
  const thumb = wanted && thumbSrc(wanted) !== badSrc ? wanted : null;
  const readLength = (d: number) => {
    if (Number.isFinite(d) && d > 0) setLearned(d);
  };
  const made = "made" in a && a.made ? a.made : "";
  const mine = isMine(a);
  // A card's kind is visible text the label would otherwise hide from a screen reader.
  const kind = src ? made : KIND_LABEL[a.kind];
  const length = thumb && seconds > 0 ? ` · ${fmtLength(seconds)}` : "";
  const label = `${a.title} · ${kind ? `${kind} · ` : ""}${origin(a)}${length}`;
  // Justified rows: a tile grows in proportion to its shape, so every tile in a row
  // shares one height and each keeps its own aspect ratio, uncropped.
  // The basis carries the 2px border too, so every picture's height comes out equal.
  const style = { flexGrow: ratio, flexBasis: `calc(${ratio} * var(--art-row-h) + 2px)` };
  const learn = (w: number, h: number) => {
    if (w > 0 && h > 0) onRatio(w / h);
  };
  const inner = thumb ? (
    <span className="art-video-thumb">
      {"img" in thumb ? (
        <img
          src={thumb.img}
          alt=""
          loading="lazy"
          style={{ aspectRatio: `${ratio}` }}
          onLoad={(e) => learn(e.currentTarget.naturalWidth, e.currentTarget.naturalHeight)}
          onError={() => setBadSrc(thumb.img)}
        />
      ) : (
        <video
          src={thumb.clip}
          muted
          playsInline
          preload="metadata"
          tabIndex={-1}
          style={{ aspectRatio: `${ratio}` }}
          onLoadedMetadata={(e) => {
            learn(e.currentTarget.videoWidth, e.currentTarget.videoHeight);
            readLength(e.currentTarget.duration);
          }}
          onError={() => setBadSrc(thumb.clip)}
        />
      )}
      <span className="art-video-play" aria-hidden="true">
        <PlaySolidIcon />
      </span>
      {seconds > 0 && <span className="art-video-length">{fmtLength(seconds)}</span>}
      <span className="art-video-title">{a.title}</span>
    </span>
  ) : src ? (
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
      <span className={`art-card-title${peaks ? " art-card-title-short" : ""}`}>{a.title}</span>
      {peaks && <Waveform peaks={peaks} />}
      <span className="art-card-kind">{KIND_LABEL[a.kind]}</span>
    </span>
  );
  // What the owner sent wears a person mark on every kind (owner, 2026-12-15: "a little
  // emoji of a generic person … to signify it's mine", picked over a "yours" pill for its
  // width). A glyph card's sits top-right, clear of its glyph; a picture's and a video's
  // top-left, clear of a caption or a length.
  const end = !src && !thumb ? " art-tile-tag-end" : "";
  const tagEl = mine ? (
    <span className={`art-tile-tag art-tile-mark${end}`}>
      <PersonSolidIcon size={12} />
    </span>
  ) : made ? (
    <span className={`art-tile-tag${end}`}>{made}</span>
  ) : null;
  const cls = `art-tile${mine ? " art-tile-mine" : ""}`;
  // A file the browser can't show in the panel opens in a new tab, as its chat chip does.
  if (a.kind === "file" && !("view" in a)) {
    return (
      <a
        ref={setTileEl}
        className={cls}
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
      ref={setTileEl}
      className={cls}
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
  document: "doc",
  file: "file",
};
