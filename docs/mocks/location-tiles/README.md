# Tiles on the Location screen: three directions

> **Status:** Owner picked A, as filters (2026-12-27) · **Last verified:** 2026-12-27

Mock-ups for showing the owner's own Tile trackers on the Location screen, built on the shipped
screen and the `../location-redesign/` chrome (tokens, `loc.css`, the map stand-in). All Tiles,
places and times are made up; only the owner's Tiles ever appear, never the family's.

The owner picked **A**, with one change: "instead of a radio tab, it's more like a filter. So it
can show my location or the tiles or both." So You and Tiles shipped as two filters that switch
on and off on their own (DESIGN.md, the location screen's *Your Tiles*).

## Pages
- `a-you-tiles.html` — **A · You / Tiles** in the header; Tiles mode reuses the map and fold. (Picked.)
- `b-on-your-map.html` — **B · On your map**: Tile markers on the day's map, a chip row under it.
- `c-tiles-card.html` — **C · Tiles card**: a one-line card in the fold opens a separate Tiles screen.

## Files
- `tiles.js`, `tiles.css` — the made-up Tile data and pieces. `loc.js` is `../location-redesign/loc.js`
  with a hook for Tile markers, reading that folder's map tiles.
