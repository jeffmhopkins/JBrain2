// jerv's `navigate` card: where it is sending the owner, and a Start button that opens Google
// Maps turn-by-turn. In the owner's Android app the card opens Maps by itself the moment it
// arrives (owner, 2027-01-01: "just auto pull up the address ... and start a Google navigation
// request"): the app hands any off-box page to the phone, and Google Maps claims its own links.
// It does so once, and only while fresh, so reopening the chat later never re-launches Maps.

import { type ReactNode, useEffect, useState } from "react";
import { MapPinIcon } from "../../components/icons";

/** A card older than this was issued in an earlier visit: it shows, it never launches. */
export const AUTO_OPEN_MS = 2 * 60 * 1000;
const OPENED_KEY = "jbrain.navOpened";
const MAPS_PREFIX = "https://www.google.com/maps/dir/?";

export interface NavigationData {
  name: string;
  address: string;
  url: string;
  meta: string;
  issuedAt: number;
}

function distance(m: number): string {
  const miles = m / 1609.344;
  return miles < 0.1 ? "here" : `${miles < 10 ? miles.toFixed(1) : Math.round(miles)} mi`;
}

export function navigationData(data: Record<string, unknown>): NavigationData | null {
  const url = typeof data.url === "string" ? data.url : "";
  // The box writes the link itself; anything else is not a Maps link and never opens.
  if (!url.startsWith(MAPS_PREFIX)) return null;
  const str = (v: unknown) => (typeof v === "string" ? v.trim() : "");
  const name = str(data.name) || "Destination";
  const address = str(data.address);
  const away = typeof data.distance_m === "number" ? distance(data.distance_m) : "";
  const heading = str(data.bearing);
  const mode = str(data.mode);
  const meta = [
    away && heading && away !== "here" ? `${away} ${heading}` : away,
    mode !== "driving" ? mode : "",
  ]
    .filter(Boolean)
    .join(" · ");
  const issuedAt = Date.parse(str(data.issued_at));
  return {
    name,
    address: address === name ? "" : address,
    url,
    meta,
    issuedAt: Number.isNaN(issuedAt) ? 0 : issuedAt,
  };
}

/** The owner's Android app: it opens an off-box page in the app that claims it. */
export function inOwnerApp(): boolean {
  return / JBrainOwner\/\d+/.test(navigator.userAgent);
}

// Every card that opened in the window, not only the last: "take me to X", then "no, Y", then
// a reload must not send the owner back to X.
function openedKeys(): string[] {
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(OPENED_KEY) ?? "[]");
    return Array.isArray(raw) ? raw.filter((k): k is string => typeof k === "string") : [];
  } catch {
    return [];
  }
}

function markOpened(key: string, now: number): void {
  // A key starts with its card's issue time, so one past the window can never open again anyway.
  const live = openedKeys().filter((k) => Math.abs(now - Number(k.split("|")[0])) <= AUTO_OPEN_MS);
  try {
    localStorage.setItem(OPENED_KEY, JSON.stringify([...live, key]));
  } catch {
    // Private mode: the freshness window still keeps a reopen from launching again.
  }
}

export function NavigationCard({ data }: { data: Record<string, unknown> }): ReactNode {
  const nav = navigationData(data);
  const [opened, setOpened] = useState(false);
  const url = nav?.url ?? "";
  const issuedAt = nav?.issuedAt ?? 0;
  useEffect(() => {
    if (!url || !inOwnerApp()) return;
    const now = Date.now();
    const age = now - issuedAt;
    // Either side: the phone's clock and the box's can disagree by a little.
    if (Math.abs(age) > AUTO_OPEN_MS) return;
    const key = `${issuedAt}|${url}`;
    if (openedKeys().includes(key)) return;
    markOpened(key, now);
    setOpened(true);
    window.location.assign(url);
  }, [url, issuedAt]);
  if (!nav) return null;
  return (
    <div className="tv-doc tv-nav">
      <div className="tv-doc-head">
        <span className="tv-doc-ic tv-nav-ic" aria-hidden="true">
          <MapPinIcon size={16} />
        </span>
        <span className="tv-doc-titles">
          <span className="tv-doc-title">{nav.name}</span>
          {nav.address ? <span className="tv-doc-meta">{nav.address}</span> : null}
          {nav.meta ? <span className="tv-doc-meta">{nav.meta}</span> : null}
        </span>
      </div>
      <div className="tv-doc-bar">
        <a
          className="tv-doc-btn tv-nav-go"
          href={nav.url}
          target="_blank"
          rel="noopener noreferrer"
        >
          {opened ? "Open Google Maps again" : "Start navigation"}
        </a>
      </div>
    </div>
  );
}
