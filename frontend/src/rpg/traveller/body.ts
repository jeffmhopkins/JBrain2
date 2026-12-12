// A Traveller seat's body as the engine keeps it, read for the seat strip and the fight
// tracker: pure, so the game's shared helpers (game.ts) can use it without the screens.

import type { RpgSeat, TravellerBody, TravellerLifepath } from "../../api/client";

export const PHYSICAL = ["STR", "DEX", "END"] as const;

/** A Traveller seat's sheet: its lifepath (the engine's record) and the pack it was made on. */
export function travellerSheet(
  seat: RpgSeat | undefined,
): { pack?: string; lifepath: TravellerLifepath; dead?: boolean; awake?: boolean } | null {
  const sheet = seat?.sheet as unknown as Record<string, unknown> | undefined;
  if (!sheet || typeof sheet.lifepath !== "object" || sheet.lifepath === null) return null;
  return sheet as unknown as {
    pack?: string;
    lifepath: TravellerLifepath;
    dead?: boolean;
    awake?: boolean;
  };
}

export function bodyOf(seat: RpgSeat | undefined): TravellerBody | null {
  const chars = travellerSheet(seat)?.lifepath.chars as TravellerBody | null | undefined;
  return chars?.full ? chars : null;
}

export function current(body: TravellerBody, k: string): number {
  return Math.max(0, (body.full[k] ?? 0) - (body.lost?.[k] ?? 0));
}

/** The engine's reading (`combat.unconscious` and `combat.dead`, p74): STR or DEX at 0 is out
 *  cold, unless they came round (`awake`, p79); dead takes STR, DEX and END's wounds all at 0,
 *  since stun alone never kills. */
export function bodyState(body: TravellerBody | null, dead = false, awake = false): string {
  if (dead) return "dead";
  if (!body) return "";
  const stun = body.stunned ?? 0;
  const woundedEnd = (body.full.END ?? 0) - ((body.lost?.END ?? 0) - stun);
  if (current(body, "STR") === 0 && current(body, "DEX") === 0 && woundedEnd <= 0) return "dead";
  if (current(body, "STR") === 0 || current(body, "DEX") === 0)
    return awake ? "awake, badly hurt" : "unconscious";
  if (stun > 0 && current(body, "END") === 0) return "stunned";
  return PHYSICAL.some((k) => current(body, k) < (body.full[k] ?? 0)) ? "wounded" : "fit";
}

/** The second line under a Traveller's name in the seat strip. */
export function travellerSeatLine(seat: RpgSeat): string {
  const sheet = travellerSheet(seat);
  if (!sheet) return "";
  return bodyState(bodyOf(seat), Boolean(sheet.dead), Boolean(sheet.awake));
}
