// A character's portrait, and the dice-pool game's attributes a seat still reads. Only
// Traveller shows in the GUI (owner, 2026-12-12), so the dice-pool sheet itself is gone.

import type { RpgCharacter } from "../api/client";

export const ATTRIBUTES: Record<string, string[]> = {
  insight: ["scan", "hack", "patch", "fix"],
  prowess: ["fly", "sneak", "fight", "wreck"],
  resolve: ["sense", "lead", "bargain", "charm"],
};

export function Portrait({
  c,
  size = "md",
}: { c: Pick<RpgCharacter, "name" | "portrait_url">; size?: "sm" | "md" | "lg" }) {
  return c.portrait_url ? (
    <img className={`rpg-portrait ${size}`} src={c.portrait_url} alt={`${c.name}'s portrait`} />
  ) : (
    <span className={`rpg-portrait ${size} rpg-av`} aria-hidden="true">
      {c.name.charAt(0).toUpperCase()}
    </span>
  );
}
