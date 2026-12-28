// Today's meals in one card (FOOD_TRACKER_PLAN.md "Today, direction A"; binding mock
// docs/mocks/food-tracker/today/dir-a.html): a strip of the waking day with a dot per meal, then
// the meals grouped by slot under one heading each (its time range, and its total when it holds
// more than one). A meal with no photo shows a food icon picked from its words in the photo's
// place (FoodIcon); the second line is always the protein, "fixed by you" a pencil mark on it
// and a favorite a star.
//
// What just happened to a meal is said on its row, not in a toast over the page (owner,
// 2026-12-28: "Food need to find a better way for these notifications"): the row is lit and
// carries a Logged · Undo chip for as long as the toast stayed, scrolled clear of the docked bar.

import { type ReactNode, useEffect, useRef } from "react";
import { CheckIcon, PencilIcon } from "../components/icons";
import { FoodIcon } from "./FoodIcon";
import { iconForMeal } from "./foodIcons";
import { clockTime, kcalText, mealLabel, mealTitle } from "./format";
import type { Meal, MealLabel } from "./types";

/** A meal just logged or changed here: its row says so, with Undo when it can be taken back.
 *  `kind` names what Undo takes back, for its label. */
export interface DoneNote {
  id: string;
  kind: "log" | "favorite";
  text: string;
  undo?: () => Promise<void>;
}

/** How long a press must last to count as held (Make a favorite). */
export const LONG_PRESS_MS = 550;

const STRIP_W = 346;
const STRIP_FROM = 6 * 60;
const DAY_MIN = 24 * 60;

function minuteOf(iso: string): number {
  const d = new Date(iso);
  return d.getHours() * 60 + d.getMinutes();
}

/** When he ate, at a glance: 6a to midnight, a dot per counted meal sized by its kcal, and now
 *  on a live day. A meal before 6a sits at the strip's start. */
function DayStrip({ meals, now }: { meals: Meal[]; now: number | null }) {
  const x = (m: number) =>
    6 + (Math.max(0, Math.min(DAY_MIN, m) - STRIP_FROM) / (DAY_MIN - STRIP_FROM)) * (STRIP_W - 12);
  const dots = meals.filter((m) => m.status === "ready" && m.kcal !== null);
  return (
    <svg
      className="fm-strip"
      viewBox={`0 0 ${STRIP_W} 34`}
      role="img"
      aria-label={`Meals at ${dots.map((m) => clockTime(m.eaten_at)).join(", ")}`}
    >
      <line className="fm-strip-day" x1={6} x2={STRIP_W - 6} y1={13} y2={13} />
      {now !== null && (
        <>
          <line className="fm-strip-gone" x1={6} x2={x(now)} y1={13} y2={13} />
          <circle className="fm-strip-now" cx={x(now)} cy={13} r={3} />
        </>
      )}
      {dots.map((m) => (
        <circle
          key={m.id}
          className="fm-strip-dot"
          cx={x(minuteOf(m.eaten_at))}
          cy={13}
          r={3 + Math.sqrt(m.kcal ?? 0) / 4}
        />
      ))}
      {["6a", "noon", "6p", "mid"].map((t, i) => (
        <text
          key={t}
          x={6 + i * ((STRIP_W - 12) / 3)}
          y={32}
          textAnchor={i === 0 ? "start" : i === 3 ? "end" : "middle"}
        >
          {t}
        </text>
      ))}
    </svg>
  );
}

interface Slot {
  label: MealLabel;
  meals: Meal[];
}

/** Meals by slot, newest first: the owner looks for what he just ate (owner, 2026-12-27), so a
 * slot sits by its latest meal and its own meals run newest first, as the Log tab does. */
export function slots(meals: Meal[]): Slot[] {
  const out: Slot[] = [];
  for (const m of [...meals].sort((a, b) => b.eaten_at.localeCompare(a.eaten_at))) {
    const slot = out.find((s) => s.label === m.meal_label);
    if (slot) slot.meals.push(m);
    else out.push({ label: m.meal_label, meals: [m] });
  }
  return out;
}

function Entry({
  meal,
  photo,
  unsaved,
  stale,
  onOpen,
  onHold,
}: {
  meal: Meal;
  photo: string | null;
  unsaved: boolean;
  stale: boolean;
  onOpen: () => void;
  /** A held press: Make a favorite, offered on a logged meal only. */
  onHold?: (() => void) | undefined;
}) {
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const held = useRef(false);
  const release = () => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
  };
  // A press still held when the row goes must not open Make a favorite later.
  // biome-ignore lint/correctness/useExhaustiveDependencies: unmount only; it reads a ref
  useEffect(() => release, []);
  const press = onHold
    ? {
        onPointerDown: () => {
          held.current = false;
          release();
          timer.current = setTimeout(() => {
            held.current = true;
            onHold();
          }, LONG_PRESS_MS);
        },
        onPointerUp: release,
        onPointerLeave: release,
        onPointerCancel: release,
        // Android's own long press and a desktop right-click arrive as this.
        onContextMenu: (e: { preventDefault: () => void }) => {
          e.preventDefault();
          release();
          held.current = true;
          onHold();
        },
      }
    : {};
  const waiting = meal.approved_at === null;
  let name: string;
  let sub: ReactNode;
  let kcal: string | null = null;
  if (unsaved) {
    name = "Not saved yet";
    sub = "Couldn't reach the box — tap to try again";
  } else if (meal.status === "estimating") {
    name = meal.note_text?.trim() || mealLabel(meal.meal_label);
    sub = stale ? "Taking longer than usual — tap to try again" : "Estimating…";
  } else if (meal.status === "failed") {
    name = meal.note_text?.trim() || "Couldn't estimate";
    sub = "Tap to try again";
  } else {
    name = mealTitle(meal);
    kcal = kcalText(meal.kcal);
    const fixed = meal.items.some((i) => i.source === "owner");
    sub = waiting ? (
      <span className="food-review">Needs review · tap to approve</span>
    ) : (
      <>
        {meal.protein_g !== null ? `${Math.round(meal.protein_g)} g protein` : "–"}
        {fixed && (
          <>
            {" · "}
            <span className="fm-fixed">
              <PencilIcon size={11} />
              fixed
            </span>
          </>
        )}
        {meal.favourite && (
          <>
            {" · "}
            <span className="fm-fav" role="img" aria-label="favorite">
              ★
            </span>
          </>
        )}
      </>
    );
  }
  return (
    <button
      type="button"
      className={`fm-entry${waiting ? " fm-waiting" : ""}`}
      onClick={() => {
        // The click that ends a held press is not a tap on the row.
        if (held.current) {
          held.current = false;
          return;
        }
        onOpen();
      }}
      data-meal={meal.id}
      {...press}
    >
      <span className="fm-t">{clockTime(meal.eaten_at)}</span>
      {photo ? (
        <img className="fm-thumb" src={photo} alt="" />
      ) : (
        <FoodIcon id={iconForMeal(meal)} className="fm-thumb" />
      )}
      <span className="fm-nm">
        {meal.status === "estimating" && !unsaved ? (
          <span className="food-pending" aria-hidden="true" />
        ) : (
          <span className="food-ell">{name}</span>
        )}
        <small>{sub}</small>
      </span>
      {kcal !== null && (
        <span className="fm-k">
          {kcal}
          <small> kcal</small>
        </span>
      )}
    </button>
  );
}

export function MealsCard({
  meals,
  isToday,
  photoOf,
  unsaved,
  stale,
  onOpen,
  onHold,
  done = null,
  onUndo,
  onDonePause,
}: {
  meals: Meal[];
  isToday: boolean;
  photoOf: (m: Meal) => string | null;
  unsaved: ReadonlySet<string>;
  stale: ReadonlySet<string>;
  onOpen: (m: Meal) => void;
  /** Offered for a logged meal that can be a favorite. */
  onHold: (m: Meal) => (() => void) | undefined;
  done?: DoneNote | null;
  onUndo?: (d: DoneNote) => void;
  /** The chip has the pointer or focus (true) or lost both: its time stops while he is on it. */
  onDonePause?: (paused: boolean) => void;
}) {
  const card = useRef<HTMLElement>(null);
  const doneMeal = done === null ? undefined : meals.find((m) => m.id === done.id);
  const shownDone = doneMeal ? done : null;
  // Where focus was when the chip went: on it (an Undo press, or Tab), it goes back to the row
  // rather than falling to the page.
  const chipFocused = useRef(false);
  const chipHovered = useRef(false);
  const lastDone = useRef<DoneNote | null>(null);
  useEffect(() => {
    const gone = lastDone.current;
    lastDone.current = shownDone;
    if (!gone || gone === shownDone) return;
    chipHovered.current = false;
    if (!chipFocused.current) return;
    chipFocused.current = false;
    const active = document.activeElement;
    if (active && active !== document.body && document.contains(active)) return;
    card.current?.querySelector<HTMLElement>(`[data-meal="${CSS.escape(gone.id)}"]`)?.focus();
  }, [shownDone]);
  // Brought into view once its row is there: a favorite's row arrives with the day's reload.
  useEffect(() => {
    if (!shownDone) return;
    const row = card.current?.querySelector(`[data-done="${CSS.escape(shownDone.id)}"]`);
    const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
    row?.scrollIntoView?.({ block: "nearest", behavior: still ? "auto" : "smooth" });
  }, [shownDone]);
  // Only what the owner approved counts; the rest is waiting for him, not eaten yet.
  const logged = meals.filter((m) => m.approved_at !== null);
  const ready = logged.filter((m) => m.status === "ready");
  const total = ready.reduce((s, m) => s + (m.kcal ?? 0), 0);
  const estimating = logged.filter((m) => m.status === "estimating").length;
  const failed = logged.filter((m) => m.status === "failed").length;
  const waiting = meals.length - logged.length;
  const parts = [`${ready.length} ${ready.length === 1 ? "entry" : "entries"}`];
  if (estimating > 0) parts.push(`${estimating} estimating`);
  if (failed > 0) parts.push(`${failed} not estimated`);
  if (waiting > 0) parts.push(`${waiting} to review`);
  if (ready.length > 0) parts.push(`${kcalText(total)} kcal`);
  return (
    <section className="food-card fm-card" aria-label="Meals" ref={card}>
      {/* Always in the page, so a reader hears each change rather than meeting a new region. */}
      <p className="fm-live" aria-live="polite">
        {shownDone && doneMeal ? `${mealTitle(doneMeal)}: ${shownDone.text}` : ""}
      </p>
      <div className="fe-head">
        <span className="food-lab">Meals</span>
        {meals.length > 0 && <span className="fe-src">{parts.join(" · ")}</span>}
      </div>
      {meals.length === 0 ? (
        <p className="fm-empty">
          {isToday ? "Nothing logged yet. Photo or Type below." : "Nothing was logged this day."}
        </p>
      ) : (
        <>
          <DayStrip meals={logged} now={isToday ? minuteOf(new Date().toISOString()) : null} />
          {slots(meals).map((slot) => {
            // The heading's range still reads earliest to latest.
            const first = slot.meals.at(-1);
            const last = slot.meals[0];
            const sum = slot.meals.reduce(
              (s, m) => s + (m.approved_at !== null && m.status === "ready" ? (m.kcal ?? 0) : 0),
              0,
            );
            return (
              <div className="fm-slot" key={slot.label}>
                <div className="fm-slot-h">
                  <b>{mealLabel(slot.label)}</b>
                  <span>
                    {first && clockTime(first.eaten_at)}
                    {last && last !== first && ` – ${clockTime(last.eaten_at)}`}
                  </span>
                  {slot.meals.length > 1 && <em>{kcalText(sum)} kcal</em>}
                </div>
                {slot.meals.map((m) => {
                  const lit = shownDone?.id === m.id ? shownDone : null;
                  // Every row has the same wrapper, so lighting one never remounts its Entry
                  // (its focus and any press in progress stay).
                  return (
                    <div
                      className={`fm-row${lit ? " fm-done" : ""}`}
                      data-done={lit ? m.id : undefined}
                      key={m.id}
                    >
                      <Entry
                        meal={m}
                        photo={photoOf(m)}
                        unsaved={unsaved.has(m.id)}
                        stale={stale.has(m.id)}
                        onOpen={() => onOpen(m)}
                        onHold={onHold(m)}
                      />
                      {lit && (
                        <div
                          className="fm-done-chip"
                          onPointerEnter={() => {
                            chipHovered.current = true;
                            onDonePause?.(true);
                          }}
                          onPointerLeave={() => {
                            chipHovered.current = false;
                            onDonePause?.(chipFocused.current);
                          }}
                          onFocus={() => {
                            chipFocused.current = true;
                            onDonePause?.(true);
                          }}
                          onBlur={() => {
                            chipFocused.current = false;
                            onDonePause?.(chipHovered.current);
                          }}
                        >
                          <CheckIcon size={14} />
                          <span aria-hidden="true">{lit.text}</span>
                          {lit.undo && (
                            <button
                              type="button"
                              className="fm-done-undo"
                              aria-label={lit.kind === "favorite" ? "Undo favorite" : "Undo log"}
                              onClick={() => onUndo?.(lit)}
                            >
                              Undo
                            </button>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            );
          })}
        </>
      )}
    </section>
  );
}
