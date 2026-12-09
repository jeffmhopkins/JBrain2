// Small pieces the Traveller screens share: the ⓘ for a rules-pack term, a characteristic's
// DM as the book bands it, and a lifepath log entry in words.

import type { ReactNode } from "react";
import type { TravellerTerm } from "../../api/client";
import { RulesInfo } from "../RulesInfo";

export function TermInfo({
  term,
  lead,
}: {
  term?: TravellerTerm | undefined;
  lead?: ReactNode;
}) {
  if (!term) return null;
  return (
    <RulesInfo
      given={{ title: term.term, body: [term.summary, `Rulebook, p${term.pages}`] }}
      lead={lead}
      label={term.term}
    />
  );
}

/** A skill's box by the name a sheet or table shows ("Pilot (small craft)", "Vacc Suit 0"). */
export function skillTerm(
  skills: Record<string, TravellerTerm> | undefined,
  name: string,
): TravellerTerm | undefined {
  const base = name
    .replace(/\s+\d+$/, "")
    .split(" (")[0]
    ?.trim()
    .toLowerCase()
    // As the engine folds a name: "Jack-of-all-Trades" is "jack of all trades".
    .replace(/[-_]/g, " ")
    .replace(/\s+/g, " ");
  return base ? skills?.[base] : undefined;
}

/** p8's bands, to show a DM as a total is placed; the engine's own reading is the record. */
export function characteristicDm(v: number): number {
  if (v <= 0) return -3;
  if (v <= 2) return -2;
  if (v <= 5) return -1;
  if (v <= 8) return 0;
  if (v <= 11) return 1;
  if (v <= 14) return 2;
  return 3;
}

export function logLine(e: Record<string, unknown>): string {
  const what = String(e.what ?? "");
  const dice = Array.isArray(e.dice) ? ` (${(e.dice as number[]).join(", ")})` : "";
  if (typeof e.target === "number" && typeof e.total === "number") {
    const outcome = typeof e.outcome === "string" ? ` · ${e.outcome.replaceAll("_", " ")}` : "";
    return `${what}: ${e.total} against ${e.target}+${dice}${outcome}`;
  }
  const value = e.result ?? e.value;
  const shown = value !== undefined && typeof value !== "object" ? ` ${String(value)}` : "";
  const text = typeof e.text === "string" ? `: ${e.text}` : "";
  return `${what}${shown}${dice}${text}`;
}

function words(id: string): string {
  const s = id.replaceAll("_", " ");
  return s[0]?.toUpperCase() + s.slice(1);
}

const ROLL_WORDS: Record<string, string> = {
  survival: "Survival roll",
  advancement: "Promotion roll",
  commission: "Commission roll",
  "early commission": "Commission roll",
};

/** A log entry as a newcomer reads it: what was rolled, the total against the target, and
 *  whether it worked; what was gained or lost. Null for one the screen already shows (an
 *  event's own text). */
export function resultLine(e: Record<string, unknown>): string | null {
  const what = String(e.what ?? "");
  if (what === "ageing" && typeof e.total === "number") {
    return e.total >= 1
      ? `Ageing roll: ${e.total}. No effect this time.`
      : `Ageing roll: ${e.total}. Your body slips: you'll pick what you lose.`;
  }
  if (typeof e.target === "number" && typeof e.total === "number") {
    const name = ROLL_WORDS[what] ?? (what.startsWith("check for") ? "Check" : words(what));
    const outcome = String(e.outcome ?? "");
    const ok = outcome.includes("success");
    // The sum as it was made: the dice, then each DM by name ("-3 unskilled").
    const kept = Array.isArray(e.kept) ? (e.kept as number[]) : [];
    const dms = Array.isArray(e.dms) ? (e.dms as { source: string; value: number }[]) : [];
    const parts = dms
      .filter((d) => d.value !== 0)
      .map((d) => {
        const sign = `${d.value > 0 ? "+" : "−"}${Math.abs(d.value)}`;
        // A skill's DM of -3 is the unskilled penalty: say so, not just the skill's name.
        const unskilled = d.value === -3 && !/^[A-Z]{3}$/.test(d.source);
        return ` ${sign} ${d.source}${unskilled ? " (unskilled)" : ""}`;
      })
      .join("");
    const sum = kept.length > 0 && parts ? ` (${kept.join("+")}${parts})` : "";
    return `${name}: rolled ${e.total}${sum} against ${e.target}+, ${ok ? outcome.replaceAll("_", " ") : "failed"}.`;
  }
  const entry = String(e.entry ?? e.result ?? "");
  switch (what) {
    case "event":
    case "event roll":
    case "characteristics rolled":
      return null;
    case "skill roll":
      return `Skill roll on ${words(String(e.table ?? "")).toLowerCase()}: ${entry}.`;
    case "gained":
      return `Gained ${entry}${e.source ? ` (${String(e.source).replaceAll("_", " ")})` : ""}.`;
    case "chose":
      return `Took ${entry}${e.speciality ? ` (${String(e.speciality)})` : ""}.`;
    case "benefits":
    case "cash":
      return `Mustering out, ${what}: ${entry}.`;
    case "injury":
      return `Injury: ${String(e.characteristic)} -${String(e.lost)}.`;
    case "adjusted": {
      const a = (e.args ?? {}) as Record<string, unknown>;
      const k = String(e.kind);
      if (k === "skill")
        return `Skill: ${String(a.skill)}${a.speciality ? ` (${String(a.speciality)})` : ""}${a.level != null ? ` ${String(a.level)}` : " +1"}.`;
      if (k === "characteristic")
        return `${String(a.characteristic)} ${Number(a.change) > 0 ? "+" : ""}${String(a.change)}.`;
      if (["contact", "ally", "rival", "enemy"].includes(k))
        return `Gained ${k === "ally" || k === "enemy" ? "an" : "a"} ${words(k)}.`;
      if (k === "dm")
        return `DM${Number(a.value) > 0 ? "+" : ""}${String(a.value)} on your next ${String(a.which)} roll.`;
      if (k === "table") return null;
      return `${words(k)}.`;
    }
  }
  if (what.startsWith("entered "))
    return `Joined ${what.slice(8)}${e.assignment ? ` as ${words(String(e.assignment)).toLowerCase()}` : ""}.`;
  if (what.startsWith("left "))
    return `Left ${what.slice(5)}${typeof e.benefit_rolls === "number" ? `: ${e.benefit_rolls} Benefit rolls to take` : ""}.`;
  return logLine(e);
}

/** The log entries a step added: what came after the last one seen before it. */
export function freshEntries<T>(before: readonly T[], after: readonly T[]): T[] {
  const last = before.at(-1);
  if (last === undefined) return [...after];
  const key = JSON.stringify(last);
  for (let i = after.length - 1; i >= 0; i--) {
    if (JSON.stringify(after[i]) === key) return after.slice(i + 1);
  }
  // The log the view carries is capped: a step that pushed the old tail out shows its last few.
  return after.slice(-3);
}
