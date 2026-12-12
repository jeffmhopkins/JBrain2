// Picking your own dice (docs/mocks/rpg/dice-picker.html, signed off 2026-12-08). A bottom sheet
// over the game: each die is a board of sections hiding a fresh shuffle of its faces, and the
// owner taps one. The faces come from the server only once tapped, so every face is equally
// likely whichever he picks. After each tap the die shows all its faces with his highlighted
// for half a second; the last tap is the roll, and its reveal holds a moment longer with the
// outcome coloured above the board, then the sheet closes into the game. Nothing to confirm.

import { type ReactNode, useEffect, useRef, useState } from "react";
import type {
  RpgOutcome,
  RpgPickResult,
  RpgRollEntry,
  TravellerOutcome,
  TravellerRollEntry,
} from "../api/client";
import { Sheet } from "../components/Sheet";
import { RulesInfo } from "./RulesInfo";
import {
  type Board,
  LAST_REVEAL_MS,
  OUTCOME_TONE,
  OUTCOME_WORD,
  REVEAL_MS,
  WHEEL_MAX,
  boardsFor,
  darkSquare,
  faceLabel,
  gridCols,
  labelAt,
  wedge,
} from "./dice";
import type { Rule, RuleTopic } from "./rules";
import { TRAVELLER_OUTCOME_TONE } from "./traveller/TravellerPlay";

interface Picked {
  face: number;
  /** Null for a die picked before a reload: its board is not sent again. */
  faces: number[] | null;
  section: number;
}

interface DiceSheetProps {
  title: string;
  note: string;
  /** The rule the note's ⓘ explains: how the dice read for this kind of roll. */
  info?: RuleTopic;
  /** A rule given whole, for a ruleset whose dice read differently (Traveller's 2D). */
  infoRule?: Rule;
  sides: number;
  /** Boards to pick (a d100 die is two). */
  picks: number;
  /** Taps already made, so a reloaded page resumes on the right die. */
  picked: number;
  onPick: (section: number) => Promise<RpgPickResult>;
  /** The last reveal has played: the roll is in the game. */
  onDone: (roll: RpgRollEntry | TravellerRollEntry | undefined) => void;
  onClose: () => void;
}

type Phase = "pick" | "busy" | "reveal" | "result";

export function DiceSheet({
  title,
  note,
  info = "roll",
  infoRule,
  sides,
  picks,
  picked,
  onPick,
  onDone,
  onClose,
}: DiceSheetProps) {
  const boards = boardsFor(sides, picks);
  const [got, setGot] = useState<Picked[]>(() =>
    Array.from({ length: Math.min(picked, picks) }, () => ({ face: 0, faces: null, section: -1 })),
  );
  const [phase, setPhase] = useState<Phase>("pick");
  const [roll, setRoll] = useState<RpgRollEntry | TravellerRollEntry | undefined>(undefined);
  const [error, setError] = useState("");
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  // Set before React commits "busy", so a key repeat or a double tap sends one pick, not two
  // (a second would open the next die's board).
  const busyRef = useRef(false);
  const alive = useRef(true);
  const doneRef = useRef(onDone);
  doneRef.current = onDone;

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      if (timer.current) clearTimeout(timer.current);
    };
  }, []);

  const showing = phase === "reveal" || phase === "result";
  const k = showing ? got.length - 1 : Math.min(got.length, boards.length - 1);
  const board = boards[k] as Board;
  const current = showing ? got[k] : undefined;

  async function tap(section: number) {
    if (phase !== "pick" || busyRef.current) return;
    busyRef.current = true;
    setPhase("busy");
    setError("");
    let res: RpgPickResult;
    try {
      res = await onPick(section);
    } catch (e) {
      busyRef.current = false;
      if (!alive.current) return;
      setError(e instanceof Error ? e.message : String(e));
      setPhase("pick");
      return;
    }
    busyRef.current = false;
    // Swiped away while the pick was in flight: the game reads the roll on its own.
    if (!alive.current) return;
    setGot((prev) => [...prev, { face: res.face, faces: res.faces, section }]);
    if (res.done) {
      setRoll(res.roll);
      setPhase("result");
      timer.current = setTimeout(() => doneRef.current(res.roll), LAST_REVEAL_MS);
    } else {
      setPhase("reveal");
      timer.current = setTimeout(() => setPhase("pick"), REVEAL_MS);
    }
  }

  const slots = boards.map((b, i) => {
    const g = got[i];
    const cls = g ? "got" : i === got.length ? "now" : "";
    const text = g ? (g.faces ? faceLabel(b, g.face) : "✓") : "?";
    return (
      // biome-ignore lint/suspicious/noArrayIndexKey: one slot per die, fixed for the roll
      <span key={i} className={`rpg-slot ${cls}`}>
        {text}
      </span>
    );
  });

  let prompt: ReactNode;
  if (phase === "result") {
    const read = roll ? outcomeOf(roll) : null;
    prompt = read ? (
      <output className={`rpg-outcome rpg-${read.tone}`}>{read.word}</output>
    ) : (
      <output className="rpg-outcome rpg-steel">
        You rolled {got.map((g) => g.face).join(" + ")}
      </output>
    );
  } else if (phase === "reveal" && current) {
    prompt = (
      <p className="rpg-dice-hint">
        You picked <b>{faceLabel(board, current.face)}</b>
      </p>
    );
  } else {
    const which = board.part
      ? `Pick the ${board.part}`
      : boards.length > 1
        ? `Die ${got.length + 1} of ${boards.length}`
        : "Your die";
    prompt = (
      <p className="rpg-dice-hint">
        {which}: tap any {board.sections > WHEEL_MAX ? "square" : "section"}.
      </p>
    );
  }

  const faces = current?.faces ?? null;
  const sel = current?.section ?? -1;
  const locked = phase !== "pick";

  return (
    <Sheet title={title} onClose={onClose}>
      <div className="rpg-dice">
        <p className="rpg-dice-note">
          {note} <RulesInfo topic={info} given={infoRule} />
        </p>
        <div className="rpg-slots">
          {slots.length > 6 && slots.length % 2 === 0
            ? // Many dice are pairs (six 2D rolls): grouped, so a row wraps between pairs and a
              // phone never scrolls them sideways.
              slots
                .filter((_, i) => i % 2 === 0)
                .map((first, i) => (
                  // biome-ignore lint/suspicious/noArrayIndexKey: one pair per two dice, fixed for the roll
                  <span key={i} className="rpg-slot-pair">
                    {first}
                    {slots[i * 2 + 1]}
                  </span>
                ))
            : slots}
        </div>
        {prompt}
        {board.sections > WHEEL_MAX ? (
          <Grid board={board} faces={faces} sel={sel} locked={locked} onTap={tap} />
        ) : (
          <Wheel
            board={board}
            faces={faces}
            sel={sel}
            locked={locked}
            onTap={tap}
            hub={hub(board, sides)}
          />
        )}
        {error && <p className="rpg-dice-error">{error}</p>}
        <p className="rpg-dice-fine">
          Each die is a fresh shuffle. Whichever you tap, every face is equally likely.
        </p>
      </div>
    </Sheet>
  );
}

function hub(board: Board, sides: number): string {
  return board.part ?? `d${sides}`;
}

interface BoardProps {
  board: Board;
  /** All the faces, once this board is tapped; null while they are hidden. */
  faces: number[] | null;
  sel: number;
  locked: boolean;
  onTap: (section: number) => void;
}

function Wheel({ board, faces, sel, locked, onTap, hub: hubText }: BoardProps & { hub: string }) {
  const n = board.sections;
  return (
    <svg className="rpg-wheel" viewBox="0 0 236 236">
      <title>Die</title>
      {Array.from({ length: n }, (_, i) => {
        const at = labelAt(i, n);
        const mine = faces !== null && i === sel;
        const cls = faces === null ? "hidden" : mine ? "mine" : "shown";
        const face = faces?.[i];
        return (
          // biome-ignore lint/suspicious/noArrayIndexKey: a section is its position on the board
          <g key={i}>
            <path
              className={cls}
              d={wedge(i, n)}
              role="button"
              tabIndex={locked ? -1 : 0}
              aria-label={faces === null ? `Section ${i + 1}` : `Face ${face}`}
              aria-disabled={locked}
              onClick={() => !locked && onTap(i)}
              onKeyDown={(e) => {
                if (locked || (e.key !== "Enter" && e.key !== " ")) return;
                e.preventDefault();
                onTap(i);
              }}
            />
            <text x={at.x} y={at.y} className={faces === null ? "q" : mine ? "" : "dim"}>
              {face === undefined ? "?" : faceLabel(board, face)}
            </text>
          </g>
        );
      })}
      <circle className="hub" cx="118" cy="118" r="32" />
      <text className="hubt" x="118" y="118">
        {hubText}
      </text>
    </svg>
  );
}

function Grid({ board, faces, sel, locked, onTap }: BoardProps) {
  const cols = gridCols(board.sections);
  return (
    <div className="rpg-tiles" style={{ gridTemplateColumns: `repeat(${cols}, 50px)` }}>
      {Array.from({ length: board.sections }, (_, i) => {
        const face = faces?.[i];
        const cls = [
          faces !== null && i === sel ? "mine" : faces !== null ? "shown" : "",
          darkSquare(i, cols) ? "dk" : "",
        ]
          .filter(Boolean)
          .join(" ");
        return (
          <button
            // biome-ignore lint/suspicious/noArrayIndexKey: a square is its position on the board
            key={i}
            type="button"
            className={cls}
            disabled={locked}
            aria-label={face === undefined ? `Square ${i + 1}` : `Face ${face}`}
            onClick={() => onTap(i)}
          >
            {face === undefined ? "?" : faceLabel(board, face)}
          </button>
        );
      })}
    </div>
  );
}

/** A roll's outcome as the sheet shows it: the dice-pool word, or a Traveller's Effect. */
function outcomeOf(roll: RpgRollEntry | TravellerRollEntry): { tone: string; word: string } {
  if (roll.roll === "damage") return { tone: "steel", word: `${roll.points} damage` };
  if (roll.roll === "reaction")
    return { tone: "steel", word: roll.result ?? `Total ${roll.total}` };
  if ("effect" in roll && typeof roll.effect === "number") {
    const o = roll.outcome as TravellerOutcome;
    const sign = roll.effect > 0 ? "+" : roll.effect < 0 ? "−" : "+";
    const word = o.charAt(0).toUpperCase() + o.slice(1);
    return {
      tone: TRAVELLER_OUTCOME_TONE[o] ?? "steel",
      word: `${word} · Effect ${sign}${Math.abs(roll.effect)}`,
    };
  }
  const o = roll.outcome as RpgOutcome;
  return { tone: OUTCOME_TONE[o], word: OUTCOME_WORD[o] };
}
