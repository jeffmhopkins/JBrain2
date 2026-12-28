// generated_video — jerv's generate_video card (docs/plans/HTML_VIDEO_PLAN.md §6): a player
// card in generated_music's mold, with no mock gate (owner: no UI design work here). The
// player with its poster, then the title, length, size and quality, and Download, Share, Cast
// (to the house's TVs, at the render's own quality) and, on a draft, Render full quality. A
// render too heavy to stream plays a lighter re-encode; then the meta line marks its size as the stream's and Download names the original's. A render still
// running shows the live render view (the frame it has reached, a filmstrip once its stills are
// taken), polling the status route until it lands, then swaps the player in. Data-only slots, the V1 contract's
// status dict: the MP4 and poster come from the owner-only routes by id (invariant #9).

import { type ReactNode, useEffect, useRef, useState } from "react";
import {
  ApiError,
  type GeneratedVideoAudio,
  type GeneratedVideoStatus,
  api,
  generatedVideoDownloadUrl,
  generatedVideoPosterUrl,
  generatedVideoUrl,
  shareLink,
} from "../../api/client";
import { CastIcon, DownloadIcon, ShareIcon, ZapIcon } from "../../components/icons";
import { fmtTime } from "../../screens/MusicPlayer";
import { isForeground, onForegroundSignals } from "../../visibility";
import { VideoRenderStatus } from "../VideoRenderStatus";
import type { StripStill } from "../types";
import { CastVideoSheet } from "./CastVideoSheet";

export const VIDEO_POLL_MS = 2000;
// A blip is not a failure: the render runs on the box regardless. A run of misses marks the
// card lost, but it keeps asking, slower, and asks at once when the app comes back: a phone
// resuming the PWA drops its first requests while the network wakes, and a card that gave up
// on those showed "lost" over a render that was still running (2026-12-21). Only a 404 (the
// row deleted) ends the asking.
export const MAX_POLL_FAILURES = 5;
export const LOST_POLL_MS = 15000;
// A draft renders at a third of its page's size each way, sides rounded to even; mirrors
// jbrain.videorender.draft_size. The row keeps the page's size for its full render.
const draftSide = (side: number): number => Math.max(2, Math.round(side / 3 / 2) * 2);

function statusOf(data: Record<string, unknown>): GeneratedVideoStatus | null {
  const id = typeof data.video_id === "string" ? data.video_id : "";
  if (!id) return null;
  const num = (v: unknown): number => (typeof v === "number" && Number.isFinite(v) ? v : 0);
  const opt = (v: unknown): number | null =>
    typeof v === "number" && Number.isFinite(v) ? v : null;
  const str = (v: unknown): string | null => (typeof v === "string" && v ? v : null);
  const status = data.status === "ready" || data.status === "failed" ? data.status : "rendering";
  return {
    video_id: id,
    title: str(data.title) ?? "",
    status,
    progress: Math.min(1, Math.max(0, num(data.progress))),
    frames_done: num(data.frames_done),
    frames_total: num(data.frames_total),
    duration_s: opt(data.duration_s),
    width: num(data.width),
    height: num(data.height),
    fps: num(data.fps),
    size_bytes: opt(data.size_bytes),
    source_size_bytes: opt(data.source_size_bytes),
    quality: data.quality === "draft" ? "draft" : "standard",
    recipe: str(data.recipe),
    error: str(data.error),
    audio: audioOf(data.audio),
  };
}

// A stop the agent or owner asked for keeps its row failed with this exact sentence
// (backend jbrain.video.render STOPPED): a choice, not a failure to alarm anyone with.
const STOPPED = "the render was stopped before it finished";

function audioOf(raw: unknown): GeneratedVideoAudio | null {
  if (!raw || typeof raw !== "object") return null;
  const a = raw as Record<string, unknown>;
  if (typeof a.lufs !== "number" || !Number.isFinite(a.lufs)) return null;
  const peak = a.true_peak_dbtp;
  return {
    lufs: a.lufs,
    true_peak_dbtp: typeof peak === "number" && Number.isFinite(peak) ? peak : null,
    ok: a.ok !== false,
    notes: Array.isArray(a.notes) ? a.notes.filter((n): n is string => typeof n === "string") : [],
  };
}

function fmtSize(bytes: number): string {
  if (bytes >= 1024 * 1024 * 1024) return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
  // A tenth of a megabyte is noise past a hundred: "371 MB", not "371.0 MB".
  if (bytes >= 1024 * 1024) {
    const mb = bytes / 1024 ** 2;
    return `${mb >= 100 ? mb.toFixed(0) : mb.toFixed(1)} MB`;
  }
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

function fileStem(title: string): string {
  return (
    title
      .toLowerCase()
      .replace(/[^\p{L}\p{N}]+/gu, "-")
      .replace(/^-|-$/g, "") || "video"
  );
}

async function copyText(value: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(value);
    return true;
  } catch {
    return false;
  }
}

export function GeneratedVideoCard({ data }: { data: Record<string, unknown> }): ReactNode {
  const initial = statusOf(data);
  const [video, setVideo] = useState<GeneratedVideoStatus | null>(initial);
  const [lost, setLost] = useState(false);
  const [upgrading, setUpgrading] = useState<"idle" | "busy">("idle");
  const [sharing, setSharing] = useState(false);
  const [casting, setCasting] = useState(false);
  const [note, setNote] = useState<{ text: string; bad: boolean } | null>(null);
  const [strip, setStrip] = useState<StripStill[]>([]);
  const failures = useRef(0);

  const id = video?.video_id ?? "";
  const rendering = video?.status === "rendering";

  useEffect(() => {
    if (!id || !rendering) return;
    let alive = true;
    let busy = false;
    // Set by a 404 or a finished render: nothing more to ask.
    let gone = false;
    // A resume that lands while a request is out (the one the suspend left hanging, say) is
    // kept, not dropped: that request's end asks again at once instead of waiting out a poll.
    let resumed = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    failures.current = 0;
    // A full-quality re-render is a new id: its own stills, not the last render's.
    setStrip([]);
    // The stills are taken once, a few seconds in: asked for until they come, never after.
    let stills = false;
    const schedule = (ms: number) => {
      if (timer) clearTimeout(timer);
      timer = setTimeout(tick, ms);
    };
    // A backgrounded app asks nothing; the resume signal below picks the poll back up.
    async function tick(): Promise<void> {
      timer = undefined;
      if (!alive || busy || gone || !isForeground()) return;
      busy = true;
      resumed = false;
      try {
        const next = await api.getGeneratedVideo(id);
        if (!alive) return;
        failures.current = 0;
        setLost(false);
        setVideo(next);
        if (next.status !== "rendering") {
          gone = true;
          return;
        }
        if (!stills) {
          const got = await api.getGeneratedVideoStrip(id).catch(() => null);
          if (!alive) return;
          if (got && got.stills.length > 0) {
            stills = true;
            setStrip(got.stills);
          }
        }
        schedule(VIDEO_POLL_MS);
      } catch (err) {
        if (!alive) return;
        // A miss while the app was going away is the suspend, not the box.
        if (isForeground() && !resumed) failures.current += 1;
        gone = err instanceof ApiError && err.status === 404;
        if (gone || failures.current >= MAX_POLL_FAILURES) {
          setLost(true);
          if (gone) return;
          schedule(LOST_POLL_MS);
        } else {
          schedule(VIDEO_POLL_MS);
        }
      } finally {
        busy = false;
        if (resumed && alive && !gone) schedule(0);
      }
    }
    schedule(VIDEO_POLL_MS);
    const stopResume = onForegroundSignals(() => {
      if (!alive || gone || !isForeground()) return;
      if (busy) resumed = true;
      else schedule(0);
    });
    return () => {
      alive = false;
      stopResume();
      if (timer) clearTimeout(timer);
    };
  }, [id, rendering]);

  if (!video) return null;

  async function renderFull(v: GeneratedVideoStatus): Promise<void> {
    setUpgrading("busy");
    setNote(null);
    try {
      const next = await api.renderVideoFullQuality(v.video_id);
      setLost(false);
      setVideo(next);
    } catch (err) {
      setNote({
        text:
          err instanceof ApiError && err.message ? err.message : "The full render couldn't start.",
        bad: true,
      });
    }
    setUpgrading("idle");
  }

  async function share(v: GeneratedVideoStatus): Promise<void> {
    setSharing(true);
    setNote(null);
    let url: string;
    try {
      url = shareLink(await api.shareGeneratedVideo(v.video_id));
    } catch {
      setSharing(false);
      setNote({ text: "Couldn't make the link.", bad: true });
      return;
    }
    setSharing(false);
    if (typeof navigator.share === "function") {
      try {
        await navigator.share({ title: v.title || "Video", url });
        return;
      } catch {
        // A canceled share sheet is not an error; fall back to the clipboard.
      }
    }
    setNote(
      (await copyText(url)) ? { text: "Link copied", bad: false } : { text: url, bad: false },
    );
  }

  const draft = video.quality === "draft";
  const meta = [
    video.duration_s != null && video.duration_s > 0 ? fmtTime(video.duration_s) : "",
    video.width && video.height
      ? draft
        ? `${draftSide(video.width)}×${draftSide(video.height)}`
        : `${video.width}×${video.height}`
      : "",
    video.size_bytes
      ? `${fmtSize(video.size_bytes)}${video.source_size_bytes ? " stream" : ""}`
      : "",
    draft ? "draft" : "full quality",
    video.status === "ready" && video.audio ? `${video.audio.lufs.toFixed(1)} LUFS` : "",
  ].filter(Boolean);

  const pct = Math.round(video.progress * 100);

  return (
    <div className="tv-video">
      {video.status === "ready" && (
        // biome-ignore lint/a11y/useMediaCaption: a rendered piece has no caption track to offer
        <video
          key={video.video_id}
          className="tv-video-player"
          src={generatedVideoUrl(video.video_id)}
          poster={generatedVideoPosterUrl(video.video_id)}
          controls
          playsInline
          preload="metadata"
        />
      )}
      {video.status === "rendering" && !lost && (
        <VideoRenderStatus
          step={video.frames_done}
          total={video.frames_total}
          fps={video.fps}
          strip={strip}
        />
      )}
      {video.status === "rendering" && lost && (
        <div className="tv-video-render">
          {/* biome-ignore lint/a11y/useFocusableInteractive: a progressbar is a live status
              region, not a focus target — it announces progress, it isn't operated. */}
          <div
            className="tv-task-bar"
            role="progressbar"
            aria-label="Rendering"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={pct}
          >
            <div className="tv-task-fill" style={{ width: `${pct}%` }} />
          </div>
          <div className="tv-video-meta">
            <span>Lost track of the render</span>
          </div>
        </div>
      )}
      {video.title && <div className="tv-video-title">{video.title}</div>}
      {video.status === "failed" &&
        (video.error === STOPPED ? (
          <p className="tv-video-note">Stopped</p>
        ) : (
          <p className="tv-video-note bad" role="alert">
            {video.error || "The render failed."}
          </p>
        ))}
      <div className="tv-video-meta">
        {meta.map((m, i) => (i === 0 ? <b key={m}>{m}</b> : <span key={m}>{m}</span>))}
      </div>
      {video.status === "ready" && video.audio && !video.audio.ok && (
        <p className="tv-video-note">Sound: {video.audio.notes.join("; ")}</p>
      )}
      {video.status === "ready" && (
        <div className="tv-video-acts">
          <a
            className="tv-music-chip"
            href={generatedVideoDownloadUrl(video.video_id)}
            download={`${fileStem(video.title)}.mp4`}
          >
            <DownloadIcon size={16} />{" "}
            {video.source_size_bytes
              ? `Download original · ${fmtSize(video.source_size_bytes)}`
              : "Download"}
          </a>
          <button
            type="button"
            className="tv-music-chip"
            disabled={sharing}
            onClick={() => void share(video)}
          >
            <ShareIcon size={16} /> {sharing ? "Sharing…" : "Share"}
          </button>
          <button type="button" className="tv-music-chip" onClick={() => setCasting(true)}>
            <CastIcon size={16} /> Cast
          </button>
          {video.quality === "draft" && (
            <button
              type="button"
              className="tv-music-chip"
              disabled={upgrading === "busy"}
              onClick={() => void renderFull(video)}
            >
              <ZapIcon size={16} /> {upgrading === "busy" ? "Starting…" : "Render full quality"}
            </button>
          )}
        </div>
      )}
      {casting && video.status === "ready" && (
        <CastVideoSheet
          videoId={video.video_id}
          title={video.title}
          onDone={(words) => {
            setCasting(false);
            if (words) setNote(words);
          }}
        />
      )}
      {note && (
        <p
          className={`tv-video-note${note.bad ? " bad" : ""}`}
          role={note.bad ? "alert" : "status"}
        >
          {note.text}
        </p>
      )}
    </div>
  );
}
