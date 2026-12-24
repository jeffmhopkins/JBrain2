// The commit + timestamp this bundle was built from, injected by Vite's `define`
// (see vite.config.ts). Surfaced in Device settings so a cached PWA can be traced to an exact
// build — the only reliable way to tell which code a device is actually running.

declare const __BUILD_SHA__: string;
declare const __BUILD_TIME__: string;

// Empty when the build had no revision to stamp: older vite configs wrote "unknown" there.
export const BUILD_SHA: string =
  typeof __BUILD_SHA__ === "string" && __BUILD_SHA__ !== "unknown" ? __BUILD_SHA__ : "";
export const BUILD_TIME: string = typeof __BUILD_TIME__ === "string" ? __BUILD_TIME__ : "";

/** What App build reads as: the commit, else when it was built, never a bare "unknown". */
export function buildLabel(sha: string, time: string): string {
  if (sha) return sha;
  const at = time ? new Date(time) : null;
  if (at && !Number.isNaN(at.getTime())) return `Built ${at.toLocaleDateString()}`;
  return "Not stamped";
}
