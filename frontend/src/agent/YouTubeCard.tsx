// The card under a YouTube link in a reply: thumbnail, title and channel at rest, YouTube's
// own player in place once tapped (docs/reference/ASSISTANT.md "The chat's YouTube link
// cards"). At rest everything comes from our own API, so a chat full of links never calls
// YouTube; only a tap loads the player, from the cookieless embed host.

import { type ReactNode, useEffect, useState } from "react";
import { type YouTubeMeta, youtubeMeta, youtubeThumbUrl } from "../api/client";
import type { YouTubeRef } from "./youtube";

const EMBED_ORIGIN = "https://www.youtube-nocookie.com";

// One video plays at a time: starting a card stops whichever one was playing, so two live
// streams never talk over each other.
let stopPlaying: (() => void) | null = null;

export function YouTubeCard({ video }: { video: YouTubeRef }): ReactNode {
  const { id, start } = video;
  const [meta, setMeta] = useState<YouTubeMeta | null>(null);
  const [thumbFailed, setThumbFailed] = useState(false);
  const [playing, setPlaying] = useState(false);

  useEffect(() => {
    let live = true;
    youtubeMeta(id).then((m) => {
      if (live) setMeta(m);
    });
    return () => {
      live = false;
    };
  }, [id]);

  useEffect(() => {
    if (!playing) return;
    const stop = () => setPlaying(false);
    stopPlaying?.();
    stopPlaying = stop;
    return () => {
      if (stopPlaying === stop) stopPlaying = null;
    };
  }, [playing]);

  const thumb = thumbFailed ? null : youtubeThumbUrl(id);
  const watchUrl = `https://www.youtube.com/watch?v=${id}${start ? `&t=${start}s` : ""}`;
  const title = meta?.title ?? "YouTube video";
  const params = new URLSearchParams({ autoplay: "1", playsinline: "1", rel: "0" });
  if (start) params.set("start", String(start));

  return (
    <div className="md-yt" data-playing={playing ? "" : undefined}>
      {playing ? (
        <div className="md-yt-frame">
          <iframe
            src={`${EMBED_ORIGIN}/embed/${encodeURIComponent(id)}?${params}`}
            title={title}
            allow="autoplay; encrypted-media; picture-in-picture; fullscreen"
            allowFullScreen
            // YouTube refuses to play an embed that sends no referrer.
            referrerPolicy="strict-origin-when-cross-origin"
          />
        </div>
      ) : (
        <button
          type="button"
          className="md-yt-thumb"
          aria-label={`Play ${title}`}
          onClick={() => setPlaying(true)}
        >
          {thumb && <img src={thumb} alt="" loading="lazy" onError={() => setThumbFailed(true)} />}
          <span className="md-yt-play" aria-hidden="true" />
        </button>
      )}
      <div className="md-yt-meta">
        <span className={meta ? "md-yt-title" : "md-yt-title md-yt-untitled"}>{title}</span>
        <span className="md-yt-sub">
          <span className="md-yt-author">{meta?.author || `youtu.be/${id}`}</span>
          <a href={watchUrl} target="_blank" rel="noreferrer noopener">
            YouTube ↗
          </a>
        </span>
      </div>
    </div>
  );
}
