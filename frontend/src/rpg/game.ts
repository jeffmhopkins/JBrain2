// The game screen's pure parts: who sits where, what the badge says, and what a pending
// decision asks of the owner. Every number shown comes from the state the engine wrote,
// never from the model's text (SCIFI_RPG_PLAN.md §2).

import type { RpgGame, RpgPending, RpgPersona, RpgSeat } from "../api/client";
import { travellerSeatLine, travellerSheet } from "./traveller/body";

export const STRESS_MAX = 9;

export function crewSeats(game: RpgGame): RpgSeat[] {
  return game.state.seats.filter((s) => s.seat !== "gm" && s.kind !== "empty");
}

export function gmSeat(game: RpgGame): RpgSeat | undefined {
  return game.state.seats.find((s) => s.seat === "gm");
}

export function ownerSeat(game: RpgGame): RpgSeat | undefined {
  return game.state.seats.find((s) => s.kind === "owner");
}

export function personaName(id: string | undefined, personas: RpgPersona[]): string {
  if (!id) return "";
  return personas.find((p) => p.name === id)?.label ?? id;
}

/** Who plays a seat the owner gives back: the persona it was taken from, unless that one may
 *  no longer play (a game from before the table's allow-list), when the character plays
 *  itself. */
export function playsOn(name: string | undefined, personas: RpgPersona[]): string {
  return name && personas.some((p) => p.name === name && p.roles.includes("player"))
    ? name
    : "crew";
}

/** What a seat is called: its character, or for the GM seat its persona. */
export function seatName(seat: RpgSeat | undefined, personas: RpgPersona[]): string {
  if (!seat) return "";
  if (seat.seat === "gm") return personaName(seat.persona, personas) || "GM";
  return seat.sheet?.name ?? seat.seat;
}

/** The second line under a seat's name in the strip. */
export function seatLine(seat: RpgSeat): string {
  if (seat.seat === "gm") return "GM";
  if (!seat.sheet) return "";
  // A Traveller has no stress: the line is how its body is (fit, wounded, unconscious).
  if (travellerSheet(seat)) return travellerSeatLine(seat);
  if (seat.sheet.dead) return "dead";
  return `stress ${seat.sheet.stress}/${STRESS_MAX}`;
}

/** Who wrote a transcript line: "Jerv · GM", "Dave · Minecraft_Dave", "Sable · you". */
export function speaker(seatId: string, game: RpgGame, personas: RpgPersona[]): string {
  const seat = game.state.seats.find((s) => s.seat === seatId);
  const name = seatName(seat, personas) || seatId;
  if (!seat) return name;
  if (seat.seat === "gm") return `${name} · GM`;
  if (seat.kind === "owner") return `${name} · you`;
  if (seat.kind === "guest") return `${name} · guest`;
  return seat.persona ? `${name} · ${personaName(seat.persona, personas)}` : name;
}

export type Badge = { text: string; tone: "steel" | "amber" | "ok" | "dim" };

export function gameBadge(game: RpgGame, personas: RpgPersona[]): Badge {
  if (game.status === "done") return { text: "Ended", tone: "dim" };
  if (game.status === "paused") return { text: "Paused", tone: "dim" };
  if (game.status === "setup") return { text: "Not started", tone: "amber" };
  if (game.state.queued) return { text: "Waiting for the box", tone: "amber" };
  const mine = ownerSeat(game);
  if (mine) return { text: `You: ${seatName(mine, personas)}`, tone: "steel" };
  return { text: "AI only", tone: "ok" };
}

/** The pending decision, when it is the owner's to make. */
export function ownerPending(game: RpgGame): RpgPending | null {
  const p = game.state.pending;
  if (!p) return null;
  const seat = game.state.seats.find((s) => s.seat === p.seat);
  return seat?.kind === "owner" ? p : null;
}

/** A persona seat is mid-turn: the spotlight is on it and nothing waits on the owner. */
/** Who the table is waiting on while no person is: an AI seat with a decision of its own
 *  pending, else the GM, whose turn it is whenever nothing is pending. The spotlight stays on a
 *  seat after it moves, so reading it alone left "Mesa · thinking" up while the GM answered. */
export function thinkingSeat(game: RpgGame): RpgSeat | null {
  if (game.status !== "playing" || game.state.queued) return null;
  const pending = game.state.pending;
  if (!pending) return gmSeat(game) ?? null;
  const seat = game.state.seats.find((s) => s.seat === pending.seat);
  return seat?.kind === "persona" ? seat : null;
}

/** The roll pending is at its pick stage, so the dice sheet should be up. */
export function pickPending(game: RpgGame) {
  const p = ownerPending(game);
  return p && p.type === "roll" && p.stage === "pick" && p.picks ? p : null;
}

/** "Say" is speech in character; the GM reads quoted text as a line, the rest as an act. */
export function moveText(mode: "do" | "say", text: string): string {
  const t = text.trim();
  return mode === "say" ? `“${t.replace(/^["“]|["”]$/g, "")}”` : t;
}

/** A clock as a pie, the filled share of the circle as an SVG path (r 7 around 8,8). */
export function clockPie(filled: number, segments: number): string {
  if (filled <= 0 || segments <= 0) return "";
  if (filled >= segments) return "M8 1a7 7 0 1 1 0 14a7 7 0 1 1 0-14Z";
  const a = (2 * Math.PI * filled) / segments - Math.PI / 2;
  const x = (8 + 7 * Math.cos(a)).toFixed(2);
  const y = (8 + 7 * Math.sin(a)).toFixed(2);
  return `M8 8L8 1A7 7 0 ${filled / segments > 0.5 ? 1 : 0} 1 ${x} ${y}Z`;
}

/** "fly" → "Fly". */
export function title(word: string): string {
  return word.charAt(0).toUpperCase() + word.slice(1);
}
