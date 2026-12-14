// A track's cover art as an object URL: fetched once through the authenticated client, shared
// by every place that shows it (a library row, Playback), and dropped when a new cover replaces
// it. The owner makes covers on demand, so most tracks have none and cost nothing here; the
// cache is not evicted, which is bounded by how many covers exist (each a few hundred KB).

import { useEffect, useState } from "react";
import { type GeneratedMusicOut, api } from "../api/client";

const urls = new Map<string, Promise<string>>();
const listeners = new Set<() => void>();

function urlFor(id: string): Promise<string> {
  let url = urls.get(id);
  if (!url) {
    url = api.fetchMusicCover(id).then((blob) => URL.createObjectURL(blob));
    const mine = url;
    // A failed fetch is forgotten, so the next look tries again (unless a newer one replaced it).
    mine.catch(() => {
      if (urls.get(id) === mine) urls.delete(id);
    });
    urls.set(id, mine);
  }
  return url;
}

/** Forget a track's cover (a new one was drawn, or the track is gone) and free its URL, so
 *  every view fetches the new picture. */
export function replaceCover(id: string): void {
  const old = urls.get(id);
  urls.delete(id);
  old?.then((u) => URL.revokeObjectURL(u)).catch(() => undefined);
  for (const tell of listeners) tell();
}

/** The cover's URL once loaded; null while loading, on failure, or with no cover. */
export function useCoverUrl(track: Pick<GeneratedMusicOut, "id" | "cover">): string | null {
  const [url, setUrl] = useState<string | null>(null);
  const [round, setRound] = useState(0);
  useEffect(() => {
    const tell = () => setRound((n) => n + 1);
    listeners.add(tell);
    return () => {
      listeners.delete(tell);
    };
  }, []);
  // biome-ignore lint/correctness/useExhaustiveDependencies: round re-reads a replaced cover
  useEffect(() => {
    setUrl(null);
    if (!track.cover) return;
    let stale = false;
    urlFor(track.id).then(
      (u) => !stale && setUrl(u),
      () => undefined,
    );
    return () => {
      stale = true;
    };
  }, [track.id, track.cover, round]);
  return url;
}
