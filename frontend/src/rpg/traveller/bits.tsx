// Small pieces the Traveller screens share: the ⓘ for a rules-pack term, a characteristic's
// DM as the book bands it, and a lifepath log entry in words.

import { type ReactNode, useState } from "react";
import type { TravellerTerm } from "../../api/client";
import { RulesInfo } from "../RulesInfo";
import { errorText } from "../bits";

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
      given={{
        title: term.term,
        // A box this screen wrote itself has no page: it cites no book.
        body: term.pages ? [term.summary, `Rulebook, p${term.pages}`] : [term.summary],
      }}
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
    // 2D less a DM for each term served: show the sum so a low total isn't a mystery.
    const kept = Array.isArray(e.kept) ? (e.kept as number[]) : [];
    const dms = Array.isArray(e.dms) ? (e.dms as { source: string; value: number }[]) : [];
    const less = dms
      .filter((d) => d.value !== 0)
      .map((d) => ` ${d.value > 0 ? "+" : "−"}${Math.abs(d.value)} ${d.source}`)
      .join("");
    const sum = kept.length > 0 ? ` (${kept.join("+")}${less})` : "";
    return e.total >= 1
      ? `Ageing roll: ${e.total}${sum}. No effect this time.`
      : `Ageing roll: ${e.total}${sum}. Your body slips: you'll pick what you lose.`;
  }
  if (what === "aged") {
    const lost = [
      ...((e.by_two as string[] | undefined) ?? []).map((c) => `${c} −2`),
      ...((e.by_one as string[] | undefined) ?? []).map((c) => `${c} −1`),
      ...((e.mental as string[] | undefined) ?? []).map((c) => `${c} −1`),
    ];
    return lost.length > 0 ? `Ageing took ${lost.join(", ")}.` : "Ageing took nothing.";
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
    case "training":
      return `Began studying ${String(e.skill)} toward level ${String(e.level)}${
        e.dropped ? `, dropping ${String(e.dropped)}` : ""
      }.`;
    case "training stopped":
      return `Stopped studying ${String(e.skill)}.`;
    case "studied": {
      const n = Number(e.weeks ?? 0);
      return `Studied ${String(e.skill)} for ${n} week${n === 1 ? "" : "s"}.`;
    }
    case "trained":
      return `Training paid off: ${String(e.skill)} ${String(e.level)}.`;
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
  // The log the view carries is the whole life: a step that pushed the old tail out shows its last few.
  return after.slice(-3);
}

/** The option a "chose" entry took, in words: "Ship's Boat or two Ship Shares", option 1 is
 *  "two Ship Shares". A single-option entry is itself. */
function chosen(entry: string, option: unknown): string {
  // As the engine's parse_entry reads it: "Gain " dropped, split on commas and "or", never
  // inside brackets ("Pilot (small craft or spacecraft)" is one option).
  const body = entry.replace(/^Gain\s+/i, "");
  const parts: string[] = [];
  let depth = 0;
  let cur = "";
  for (let i = 0; i < body.length; i++) {
    const c = body[i];
    if (c === "(") depth++;
    if (c === ")") depth--;
    const or = depth === 0 && /^\s+or\s+/.test(body.slice(i));
    if (depth === 0 && (c === "," || or)) {
      parts.push(cur.trim());
      cur = "";
      i += or ? (body.slice(i).match(/^\s+or\s+/)?.[0].length ?? 1) - 1 : 0;
      continue;
    }
    cur += c;
  }
  parts.push(cur.trim());
  const i = typeof option === "number" ? option : 0;
  return parts.length > 1 && parts[i] ? parts[i] : entry;
}

function why(e: Record<string, unknown>): string {
  const src = e.why ?? e.source;
  return typeof src === "string" && src ? ` (from ${src.replaceAll("_", " ")})` : "";
}

/** A history line a person reads: plain sentences that say what was rolled, chosen or gained,
 *  and why, without dice notation. */
export function storyLine(e: Record<string, unknown>): string {
  const what = String(e.what ?? "");
  const entry = String(e.entry ?? e.result ?? "");
  const list = (v: unknown) => (Array.isArray(v) ? v.map(String).join(", ") : "");
  switch (what) {
    case "characteristics rolled":
      return `Rolled characteristics: ${list(e.totals)}.`;
    case "characteristics assigned":
      return `Placed them: UPP ${String(e.upp ?? "")}.`;
    case "background skills":
      return `Background skills from home: ${list(e.skills)}.`;
    case "drafted":
      return `Drafted into ${String(e.result ?? "a service")}.`;
    case "basic training":
      return `Basic training in ${words(String(e.career ?? ""))}.`;
    case "event":
      return `Event: ${String(e.text ?? "")}`;
    case "mishap":
      return `Mishap: ${String(e.text ?? "")}`;
    case "chose":
      return `Chose ${chosen(entry, e.option)}${e.speciality ? ` (${String(e.speciality)})` : ""}${
        chosen(entry, e.option) !== entry ? `, from "${entry}"` : ""
      }.`;
    case "gained":
      return `Gained ${entry}${why(e)}.`;
    case "benefits":
      return `Mustering-out benefit: ${entry}.`;
    case "cash":
      return `Mustering-out cash: ${entry}.`;
    case "item chosen":
      return e.item
        ? `${String(e.benefit)} benefit: took ${String(e.item)}.`
        : `${String(e.benefit)} benefit: took a level in ${String(e.skill)}${e.speciality ? ` (${String(e.speciality)})` : ""} instead.`;
    case "ship shares":
      return `Ship shares: ${String(e.count)}.`;
    case "medical care":
      return `Medical care: cost Cr${Number(e.cost ?? 0).toLocaleString("en-US")}, ${String(e.covered ?? 0)}% paid by the employer.`;
    case "applied by hand":
      return `Applied by hand: ${String(e.text ?? "")}`;
  }
  if (what === "adjusted") {
    const line = resultLine(e);
    return line
      ? `${line.replace(/\.$/, "")}${why(e)}.`
      : `${words(String(e.kind ?? ""))}${why(e)}.`;
  }
  return resultLine(e) ?? logLine(e);
}

/** Asks the box's model for a draft of a text box (a term's note, the appearance, the
 *  history) and puts it in the box to edit; nothing is saved until the owner saves. An empty
 *  box offers one draft from the life alone; words in it offer two: rewrite them in full,
 *  fuller and richer ("Expand my idea"), or a fresh draft that replaces them. */
export function DraftButton({
  draft,
  text,
  onDraft,
  disabled,
  what,
  onBusy,
}: {
  /** `idea` is the box's words to rewrite, or "" for a draft from the life alone. */
  draft: (idea: string) => Promise<string>;
  text: string;
  onDraft: (text: string) => void;
  disabled?: boolean;
  /** Names the box for a screen reader when a screen has several ("the note on term 2"). */
  what?: string;
  /** While the model writes, the box and anything that would save or move on are held, so a
   *  draft never lands over text already saved or after the screen has moved past it. */
  onBusy?: (busy: boolean) => void;
}) {
  const [working, setWorking] = useState<"" | "fresh" | "expand">("");
  const [error, setError] = useState("");
  const go = async (mode: "fresh" | "expand") => {
    setWorking(mode);
    onBusy?.(true);
    setError("");
    try {
      onDraft(await draft(mode === "expand" ? text : ""));
    } catch (e) {
      setError(errorText(e));
    } finally {
      setWorking("");
      onBusy?.(false);
    }
  };
  const named = (label: string) => (what ? `${label}: ${what}` : undefined);
  const button = (mode: "fresh" | "expand", label: string) => (
    <button
      type="button"
      className="rpg-btn"
      aria-label={named(working === mode ? "Writing…" : label)}
      disabled={disabled || working !== ""}
      onClick={() => void go(mode)}
    >
      {working === mode ? "Writing…" : label}
    </button>
  );
  return (
    <>
      {error && <p className="rpg-msg bad">{error}</p>}
      {text.trim() ? (
        <div className="tv-draft-row">
          {button("expand", "Expand my idea")}
          {button("fresh", "Write it all for me")}
        </div>
      ) : (
        button("fresh", "Write it for me")
      )}
    </>
  );
}
