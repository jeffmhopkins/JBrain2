// Seat-link URL helpers (SCIFI_RPG_PLAN.md §3b), apart from the page so the parse is
// unit-testable. The token rides the URL FRAGMENT (#t=…), which the browser never sends to the
// server, and the page sends it only in a header. Once read it leaves the address bar (as the
// jcode share does) so it is not left in history or copied on by accident; the tab keeps it in
// sessionStorage so a reload still plays the seat.

import { publicOrigin } from "../../publicOrigin";

const SEAT_PATH = /^\/rpg\/seat\/?$/;
const KEY = "rpg-seat-token";

/** The link a guest opens to play one seat. */
export function seatUrl(token: string): string {
  return `${publicOrigin()}/rpg/seat#t=${encodeURIComponent(token)}`;
}

/** The page mounts on the path alone, so a reload after the fragment is stripped still lands
 *  here rather than on the owner's login. */
export function parseSeatPath(pathname: string = window.location.pathname): boolean {
  return SEAT_PATH.test(pathname);
}

/** The token in a `#t=…` fragment, if any. */
export function tokenFromHash(hash: string): string | null {
  return new URLSearchParams(hash.replace(/^#/, "")).get("t") || null;
}

/** Reads the token once: from the fragment (then strips it) or, after a reload, the tab's
 *  own copy. */
export function takeSeatToken(): string | null {
  const fresh = tokenFromHash(window.location.hash);
  if (fresh) {
    window.history.replaceState(null, "", "/rpg/seat");
    try {
      window.sessionStorage.setItem(KEY, fresh);
    } catch {
      // storage refused (a private window): this load still has the token
    }
    return fresh;
  }
  try {
    return window.sessionStorage.getItem(KEY);
  } catch {
    return null;
  }
}

export function forgetSeatToken(): void {
  try {
    window.sessionStorage.removeItem(KEY);
  } catch {
    // nothing kept
  }
}

/** `no-referrer` so nothing the page loads learns its address, and `noindex` so a crawler
 *  handed the link keeps nothing. The box sets the same on its responses. */
export function guardSeatPage(doc: Document = document): void {
  const metas: [string, string][] = [
    ["referrer", "no-referrer"],
    ["robots", "noindex, nofollow"],
  ];
  for (const [name, content] of metas) {
    let tag = doc.head.querySelector<HTMLMetaElement>(`meta[name="${name}"]`);
    if (!tag) {
      tag = doc.createElement("meta");
      tag.name = name;
      doc.head.appendChild(tag);
    }
    tag.content = content;
  }
}
