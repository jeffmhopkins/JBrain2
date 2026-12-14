// Cards that own their vertical drags, so the shell's swipe-down never closes them: the graph
// and location maps pan and pinch, and the RPG's game and chat scroll inside their own stream
// (the screen itself never scrolls, so the shell's at-the-top guard can't tell a scroll up the
// story from a dismiss; owner, 2026-12-08). Music too: a drag on its scrubber or its long form
// closed the screen mid-listen (owner, 2026-12-13). They leave by the back arrow or the back
// gesture.
export const NO_SWIPE_DISMISS: ReadonlySet<string> = new Set(["graph", "location", "rpg", "music"]);

export function swipeDismisses(card: string | null): boolean {
  return card !== null && !NO_SWIPE_DISMISS.has(card);
}
