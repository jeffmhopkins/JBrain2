// Spotting YouTube videos in reply text, for the link card under them (YouTubeCard.tsx).

/** One video a link points at: its id, and where to start when the link carried a time. */
export interface YouTubeRef {
  id: string;
  start?: number;
}

const ID = /^[A-Za-z0-9_-]{11}$/;
const HOSTS = new Set([
  "youtube.com",
  "www.youtube.com",
  "m.youtube.com",
  "youtube-nocookie.com",
  "www.youtube-nocookie.com",
]);
const PATH_ID = /^\/(?:shorts|live|embed)\/([A-Za-z0-9_-]{11})(?:\/|$)/;

/** `t=` as YouTube writes it: plain seconds (`90`, `90s`) or `1h2m3s`. */
function startSeconds(raw: string | null): number | undefined {
  if (!raw) return undefined;
  const m = /^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s?)?$/.exec(raw);
  if (!m || !(m[1] || m[2] || m[3])) return undefined;
  const s = Number(m[1] ?? 0) * 3600 + Number(m[2] ?? 0) * 60 + Number(m[3] ?? 0);
  return s > 0 ? s : undefined;
}

/** The video a URL plays, or null when it isn't a single YouTube video (a channel, a
 * playlist page, a search, another site). */
export function youtubeRef(url: string): YouTubeRef | null {
  let u: URL;
  try {
    u = new URL(url);
  } catch {
    return null;
  }
  if (u.protocol !== "https:" && u.protocol !== "http:") return null;
  const host = u.hostname.toLowerCase();
  let id: string | null = null;
  if (host === "youtu.be") {
    id = u.pathname.slice(1).split("/")[0] ?? null;
  } else if (HOSTS.has(host)) {
    id =
      u.pathname === "/watch" ? u.searchParams.get("v") : (PATH_ID.exec(u.pathname)?.[1] ?? null);
  }
  if (!id || !ID.test(id)) return null;
  const start = startSeconds(u.searchParams.get("t") ?? u.searchParams.get("start"));
  return start ? { id, start } : { id };
}

// A bare http(s) URL in prose. Trailing punctuation is trimmed by `trimUrl`, not here, so a
// URL that really ends in `)` (a Wikipedia title) can keep it. Square brackets end it: a
// model glues `[^1]` and `[=1]` straight onto a URL, and those must stay markers.
export const BARE_URL_SRC = String.raw`https?:\/\/[^\s<>"'\x60【】[\]]+`;

/** A bare URL's real extent: drop sentence punctuation that followed it, and a closing
 * bracket it never opened ("(see https://x.com/a)" must not swallow the ")"). */
export function trimUrl(raw: string): string {
  let url = raw;
  for (;;) {
    const last = url.at(-1) ?? "";
    if (/[.,;:!?*_'"]/.test(last)) {
      url = url.slice(0, -1);
      continue;
    }
    const pair = last === ")" ? "(" : null;
    if (pair && url.split(pair).length <= url.split(last).length - 1) {
      url = url.slice(0, -1);
      continue;
    }
    return url;
  }
}

const LINKS = new RegExp(String.raw`\[[^\]\n]*\]\(([^)\s]+)\)|(${BARE_URL_SRC})`, "g");

/** The videos a run of markdown links to, in order, each once. Code spans are skipped: a
 * URL quoted as code is being talked about, not shared. */
export function youtubeRefs(text: string): YouTubeRef[] {
  const prose = text.replace(/`[^`\n]*`/g, " ");
  const out: YouTubeRef[] = [];
  const seen = new Set<string>();
  for (const m of prose.matchAll(LINKS)) {
    const url = m[1] ?? trimUrl(m[2] ?? "");
    const ref = youtubeRef(url);
    if (ref && !seen.has(ref.id)) {
      seen.add(ref.id);
      out.push(ref);
    }
  }
  return out;
}
