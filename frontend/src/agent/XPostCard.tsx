// The card under an X post a reply chose to show: the account and the post's words at rest,
// X's own embedded post in place once tapped, its video playing there (docs/reference/
// ASSISTANT.md "The chat's X post cards"). At rest everything comes from our own API, so the
// chat never calls X; only a tap loads X's embed.

import { type ReactNode, useEffect, useRef, useState } from "react";
import { type XPostMeta, xPostMeta } from "../api/client";
import { usePlayOne } from "./playOne";

const EMBED_ORIGIN = "https://platform.twitter.com";
// Until X's embed reports its height, room for a post with a 16:9 video.
const START_HEIGHT = 520;
const MIN_HEIGHT = 120;
const MAX_HEIGHT = 2000;

/** The height X's embed asks for in its resize message, or null for any other message. */
export function embedHeight(data: unknown): number | null {
  const payload = typeof data === "string" ? safeJson(data) : data;
  if (!payload || typeof payload !== "object") return null;
  const call = (payload as Record<string, unknown>)["twttr.embed"];
  if (!call || typeof call !== "object") return null;
  const { method, params } = call as { method?: unknown; params?: unknown };
  if (method !== "twttr.private.resize" || !Array.isArray(params)) return null;
  const h = (params[0] as { height?: unknown } | undefined)?.height;
  return typeof h === "number" && Number.isFinite(h)
    ? Math.min(MAX_HEIGHT, Math.max(MIN_HEIGHT, Math.ceil(h)))
    : null;
}

function safeJson(raw: string): unknown {
  try {
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

export function XPostCard({ id, url }: { id: string; url: string }): ReactNode {
  const [meta, setMeta] = useState<XPostMeta | null>(null);
  const [playing, setPlaying] = useState(false);
  const [height, setHeight] = useState(START_HEIGHT);
  const frame = useRef<HTMLIFrameElement>(null);

  useEffect(() => {
    let live = true;
    xPostMeta(id).then((m) => {
      if (live) setMeta(m);
    });
    return () => {
      live = false;
    };
  }, [id]);

  usePlayOne(playing, () => setPlaying(false));

  useEffect(() => {
    if (!playing) return;
    const onMessage = (e: MessageEvent) => {
      // Only this card's own frame sizes it; every X embed on the page posts the same shape.
      if (e.origin !== EMBED_ORIGIN || e.source !== frame.current?.contentWindow) return;
      const h = embedHeight(e.data);
      if (h !== null) setHeight(h);
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [playing]);

  const who = meta ? (meta.handle ? `@${meta.handle}` : meta.author) : "Post on X";
  const theme = document.documentElement.dataset.theme === "light" ? "light" : "dark";
  const params = new URLSearchParams({ id, dnt: "true", theme });

  return (
    <div className="md-xp" data-playing={playing ? "" : undefined}>
      {playing ? (
        <iframe
          ref={frame}
          className="md-xp-frame"
          src={`${EMBED_ORIGIN}/embed/Tweet.html?${params}`}
          title={`${who} on X`}
          style={{ height }}
          allow="autoplay; encrypted-media; picture-in-picture; fullscreen"
          allowFullScreen
          // X's embed needs its scripts and its own origin, and opens links in a new tab; it
          // never needs to navigate the app itself.
          sandbox="allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox"
        />
      ) : (
        <button
          type="button"
          className="md-xp-rest"
          aria-label={meta ? `Show ${who}'s post` : "Show the post on X"}
          onClick={() => setPlaying(true)}
        >
          <span className="md-xp-who">
            {meta && meta.author !== meta.handle && (
              <span className="md-xp-name">{meta.author}</span>
            )}
            <span className="md-xp-handle">{who}</span>
          </span>
          {meta?.text && <span className="md-xp-text">{meta.text}</span>}
          <span className="md-xp-cue">
            {meta?.media && <span className="md-xp-play" aria-hidden="true" />}
            {meta?.media ? "Photo or video. Tap to show the post" : "Tap to show the post"}
          </span>
        </button>
      )}
      <div className="md-xp-sub">
        <a href={url} target="_blank" rel="noreferrer noopener">
          X ↗
        </a>
      </div>
    </div>
  );
}
