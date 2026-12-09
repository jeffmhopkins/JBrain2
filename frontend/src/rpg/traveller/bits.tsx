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
