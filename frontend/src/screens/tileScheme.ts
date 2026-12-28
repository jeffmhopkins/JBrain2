// Basemap scheme + URL helpers, kept side-effect free (no Leaflet import) so the
// interactive maps (leafletMap.ts), the inline tool-view maps and the basemap layer
// (basemap.ts) share one source of truth — including the cache-busting version token.

export type TileScheme = "dark" | "light";

/** The map's credit: OpenStreetMap's and OpenMapTiles' licenses require theirs, and
 * OpenFreeMap, which serves the tiles for free, asks for its name beside them. */
export const MAP_CREDIT = "© OpenFreeMap © OpenMapTiles © OpenStreetMap contributors";

const TILE_SCHEME_KEY = "jbrain.map.tileScheme";
const DEFAULT_TILE_SCHEME: TileScheme = "dark";

// Bump to force every client to reread the style. The token is part of the request
// URL (the browser/WebView's cache key), so a new value sidesteps the day-long style
// cache with no UI and no app update — clients pick it up on the next load of the new
// frontend bundle.
export const TILE_CACHE_VERSION = "2";

/** The box's style for a scheme: MapLibre draws the map from it, and every tile, font
 * and icon it names is on the box too. */
export function styleUrl(scheme: TileScheme): string {
  return `/api/tiles/style/${scheme}.json?v=${TILE_CACHE_VERSION}`;
}

/** How far in the maps zoom. The vector tiles stop at 14 and MapLibre draws closer zooms
 * from them, still sharp: past street level, where the old picture tiles ran out. */
export const MAP_MAX_ZOOM = 20;

/** The owner's last basemap choice, persisted so a reload (or a tab/app switch)
 * keeps it. Defaults to dark — matching the app UI — and tolerates a missing or
 * blocked localStorage (private mode / WebView). */
export function readTileScheme(): TileScheme {
  try {
    return localStorage.getItem(TILE_SCHEME_KEY) === "light" ? "light" : DEFAULT_TILE_SCHEME;
  } catch {
    return DEFAULT_TILE_SCHEME;
  }
}

export function writeTileScheme(scheme: TileScheme): void {
  try {
    localStorage.setItem(TILE_SCHEME_KEY, scheme);
  } catch {
    // A blocked store just means the choice isn't remembered — never a crash.
  }
}
