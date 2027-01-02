// Spotting X (Twitter) posts a reply asks to show, for the card under them (XPostCard.tsx).
//
// Unlike a YouTube link, an X link stays a plain link unless the reply writes it with
// markdown's embed mark, `![label](https://x.com/…/status/…)`: the owner wants some X links
// just linked and others shown (owner 2027-01-02), so the writer chooses per link.

const POST_ID = /^[1-9][0-9]{0,18}$/;
const HOSTS = new Set([
  "x.com",
  "www.x.com",
  "mobile.x.com",
  "twitter.com",
  "www.twitter.com",
  "mobile.twitter.com",
]);

/** The post a URL points at (`/<handle>/status/<id>`, `/i/status/<id>`, `/i/web/status/<id>`,
 * a trailing `/video/1` too), or null for a profile, a search or another site. */
export function xPostId(url: string): string | null {
  let u: URL;
  try {
    u = new URL(url);
  } catch {
    return null;
  }
  if (u.protocol !== "https:" && u.protocol !== "http:") return null;
  if (!HOSTS.has(u.hostname.toLowerCase())) return null;
  let parts = u.pathname.split("/").filter(Boolean);
  if (parts[0] === "i" && parts[1] === "web" && parts[2] === "status") parts = parts.slice(1);
  const id =
    parts.length >= 3 && (parts[1] === "status" || parts[1] === "statuses") ? parts[2] : null;
  return id && POST_ID.test(id) ? id : null;
}

// A code span is matched first (the same shape markdown.tsx's tokenizer reads as code) and
// kept as it is, so an embed mark quoted as code is left alone. The mark must start a word:
// "this![clip](…)" is an exclamation before a plain link, not a request for a card.
const EMBED = /(`[^`]+`)|(?<![^\s(])!\[([^\]\n]*)\]\(([^)\s]+)\)/g;

/** `text` with the embed mark dropped from every X post link, leaving `[label](url)` for the
 * inline renderer to draw as the ordinary link the card sits under. Any other `![…](…)` is
 * left as written. */
export function unmarkXEmbeds(text: string): string {
  if (!text.includes("![")) return text;
  return text.replace(EMBED, (whole, code: string | undefined, label: string, url: string) =>
    // The tokenizer's links need a label, so an empty one reads as the post's own address.
    code === undefined && xPostId(url) ? `[${label || url}](${url})` : whole,
  );
}

/** One post a reply asks to show: its id, and the link as written. */
export interface XPostRef {
  id: string;
  url: string;
}

/** The posts a run of markdown asks to show, in order, each once. */
export function xEmbeds(text: string): XPostRef[] {
  if (!text.includes("![")) return [];
  const out: XPostRef[] = [];
  for (const m of text.matchAll(EMBED)) {
    if (m[1] !== undefined) continue;
    const url = m[3] ?? "";
    const id = xPostId(url);
    if (id && !out.some((p) => p.id === id)) out.push({ id, url });
  }
  return out;
}
