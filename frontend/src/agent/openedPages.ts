import type { WebSource } from "./types";

/** One page however a tool wrote its address: a search row and the fetch of the same page
 * differ by scheme, a leading www., the host's case, a trailing slash or a fragment. */
export function pageKey(url: string): string {
  try {
    const u = new URL(url);
    const host = u.host.toLowerCase().replace(/^www\./, "");
    return `${host}${u.pathname.replace(/\/+$/, "")}${u.search}`;
  } catch {
    return url.trim();
  }
}

interface Step {
  name?: string;
  ok?: boolean;
  args?: Record<string, unknown>;
  webSources?: WebSource[];
}

/** The pages the given tool steps opened and read: every source a tool marked read, and the
 * address a working web_fetch was sent to, since its source carries the page's address after
 * redirects and a citation may name the search hit that led there. */
export function openedPages(tools: readonly Step[]): Set<string> {
  const keys = tools.flatMap((t) => [
    ...(t.webSources ?? []).filter((w) => w.read).map((w) => pageKey(w.url)),
    ...(t.name === "web_fetch" && t.ok && typeof t.args?.url === "string"
      ? [pageKey(t.args.url)]
      : []),
  ]);
  return new Set(keys);
}
