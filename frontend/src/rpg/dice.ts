// The dice sheet's pure parts (docs/mocks/rpg/dice-picker.html, signed off 2026-12-08): how a
// die is drawn, what its faces read as, and the outcome words. The faces themselves are the
// server's secret until a tap (engine.HiddenRoll); nothing here invents one.

import type { RpgOutcome } from "../api/client";

/** Up to a d12 a die is a wheel; bigger ones are a checkerboard of touching squares. */
export const WHEEL_MAX = 12;

/** How long a tapped die shows all its faces before the next one comes up. */
export const REVEAL_MS = 550;
/** The last die's reveal is the result: it holds this long with the outcome above it, then
 *  the sheet closes into the game with nothing to confirm. */
export const LAST_REVEAL_MS = 1300;

export interface Board {
  /** Sections on this board, each hiding one face. */
  sections: number;
  /** A d100 is two d10 boards, tens then ones, the way percentile dice work at a table. */
  part: "tens" | "ones" | null;
}

/** The boards a roll is picked on. A d100 die is two boards, so `picks` counts boards. */
export function boardsFor(sides: number, picks: number): Board[] {
  if (sides === 100) {
    return Array.from({ length: picks }, (_, i) => ({
      sections: 10,
      part: i % 2 === 0 ? "tens" : "ones",
    }));
  }
  return Array.from({ length: picks }, () => ({ sections: sides, part: null }));
}

/** A face as the board shows it: tens read "00".."90", everything else as itself. */
export function faceLabel(board: Board, face: number): string {
  return board.part === "tens" ? String(face).padStart(2, "0") : String(face);
}

/** Columns of a checkerboard: a d20 is 4 × 5. */
export function gridCols(sections: number): number {
  return sections === 20 ? 5 : 6;
}

/** A square's shade: rows alternate so the squares read as a board, not a keypad. */
export function darkSquare(index: number, cols: number): boolean {
  return (Math.floor(index / cols) + (index % cols)) % 2 === 1;
}

const C = 118;

function pt(r: number, a: number): string {
  return `${(C + r * Math.cos(a)).toFixed(2)} ${(C + r * Math.sin(a)).toFixed(2)}`;
}

/** The SVG path of wheel section `i` of `n`, an annulus wedge from the top, clockwise. */
export function wedge(i: number, n: number, r0 = 34, r1 = 114): string {
  const a0 = (2 * Math.PI * i) / n - Math.PI / 2;
  const a1 = (2 * Math.PI * (i + 1)) / n - Math.PI / 2;
  return `M${pt(r0, a0)} L${pt(r1, a0)} A${r1} ${r1} 0 0 1 ${pt(r1, a1)} L${pt(r0, a1)} A${r0} ${r0} 0 0 0 ${pt(r0, a0)}Z`;
}

/** Where a section's label sits. */
export function labelAt(i: number, n: number, r = 76): { x: number; y: number } {
  const a = (2 * Math.PI * (i + 0.5)) / n - Math.PI / 2;
  return { x: C + r * Math.cos(a), y: C + r * Math.sin(a) };
}

export const OUTCOME_WORD: Record<RpgOutcome, string> = {
  critical: "Critical",
  success: "Success",
  partial: "Success, with a cost",
  bad: "Bad outcome",
};

/** §11: critical and success green, partial yellow, bad red. */
export const OUTCOME_TONE: Record<RpgOutcome, "ok" | "warn" | "bad"> = {
  critical: "ok",
  success: "ok",
  partial: "warn",
  bad: "bad",
};

/** A d6 face's tone on a roll card: a 6 succeeds, 4–5 costs, 1–3 goes badly. */
export function faceTone(face: number): "hi" | "mid" | "lo" {
  return face === 6 ? "hi" : face >= 4 ? "mid" : "lo";
}
