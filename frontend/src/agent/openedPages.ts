import type { WebSource } from "./types";

/** One page however a tool wrote its address: a search row and the fetch of the same page
 * differ by a trailing slash, the host's case or a fragment. */
export function pageKey(url: string): string {
  try {
    const u = new URL(url);
    return `${u.protocol}//${u.host.toLowerCase()}${u.pathname.replace(/\/+$/, "")}${u.search}`;
  } catch {
    return url.trim();
  }
}

/** The pages any tool of a turn opened and read, so a citation of the search hit for a page
 * the turn also fetched is not marked unopened. */
export function openedPages(tools: readonly { webSources?: WebSource[] }[]): Set<string> {
  return new Set(
    tools.flatMap((t) => (t.webSources ?? []).filter((w) => w.read).map((w) => pageKey(w.url))),
  );
}
