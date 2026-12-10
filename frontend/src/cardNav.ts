// Where back goes from a card (docs/reference/DESIGN.md "Navigation"). A card picked from
// the launcher sits ABOVE the launcher, which stays open beneath it, so leaving the card
// lands on the grid (owner, 2026-12-10). A card opened from inside another card (Ops →
// Minecraft, Drills → LLM Settings, a card's vitals chart) remembers that card on a trail,
// and back walks the trail before it closes the card. Pure, so the shell's three pieces of
// state move together and the rules are testable without mounting the whole app.

export interface CardNav<C> {
  card: C | null;
  /** The cards this one was opened from, oldest first. */
  trail: C[];
  /** Whether the launcher is open (beneath the card, when one is up). */
  launcher: boolean;
}

/** A launcher tile: the card opens over the launcher with a fresh trail. */
export function pickTile<C>(nav: CardNav<C>, target: C): CardNav<C> {
  return { card: target, trail: [], launcher: nav.launcher };
}

/** A card opened from inside another: back returns to the one it came from. Opening the
 * card already on screen adds nothing to the trail, and opening from home starts it fresh. */
export function openFrom<C>(nav: CardNav<C>, next: C): CardNav<C> {
  if (nav.card === null) return { card: next, trail: [], launcher: nav.launcher };
  const trail = nav.card !== next ? [...nav.trail, nav.card] : nav.trail;
  return { card: next, trail, launcher: nav.launcher };
}

/** One level up: the previous card on the trail, else close the card to what lies beneath
 * (the launcher, or home), else close the launcher. */
export function climb<C>(nav: CardNav<C>): CardNav<C> {
  const previous = nav.trail[nav.trail.length - 1];
  if (previous !== undefined) {
    return { card: previous, trail: nav.trail.slice(0, -1), launcher: nav.launcher };
  }
  if (nav.card !== null) return { card: null, trail: [], launcher: nav.launcher };
  return { card: null, trail: [], launcher: false };
}
