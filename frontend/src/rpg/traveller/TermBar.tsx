// The term at a glance: which four years these are, in which career, and where in the term's
// fixed run of rolls the Traveller stands. Every career term walks the same seven beats.

import type { TravellerLifepath } from "../../api/client";

const BEATS = [
  { id: "join", label: "Join", hint: "Qualify for the career (only when starting one)" },
  { id: "train", label: "Train", hint: "Basic training, or a skill roll" },
  { id: "survive", label: "Survive", hint: "Roll to get through the four years" },
  { id: "event", label: "Event", hint: "Something that happened in these four years" },
  { id: "promote", label: "Promote", hint: "Commission and advancement rolls" },
  { id: "age", label: "Age", hint: "From the fourth term, the body starts to slip" },
  { id: "next", label: "Next", hint: "Stay another term, or leave and muster out" },
] as const;

/** Where each lifepath step sits in the term's run of beats. */
function beatOf(step: string, path: TravellerLifepath): number {
  const term = path.term;
  switch (step) {
    case "term":
      return 0;
    case "basic training":
    case "academy skills":
    case "early commission":
      return 1;
    case "skill roll":
      // The skill roll a promotion earns comes after it; the term's own roll is training.
      return term.after_roll === "ageing" ||
        path.log.some((e) => e.term === path.terms + 1 && /advancement|commission/.test(e.what))
        ? 4
        : 1;
    case "survival":
      return 2;
    case "mishap":
    case "event":
      return 3;
    case "commission":
    case "advancement":
      return 4;
    case "ageing":
      return 5;
    case "term end":
      return 6;
    default:
      return -1;
  }
}

function title(id: string): string {
  return id.replaceAll("_", " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

export function TermBar({ step, path }: { step: string; path: TravellerLifepath }) {
  const at = beatOf(step, path);
  if (at < 0) return null;
  // The term is counted as served once it ends, so its last beat still names it.
  const n = step === "term end" ? path.terms : path.terms + 1;
  const from = 18 + (n - 1) * 4;
  const record = path.current === null ? null : path.careers[path.current];
  const career = record && !record.mustered ? record : null;
  const mishap = Boolean(path.term.mishap);
  // Another term in a career held skips joining; ageing starts with the fourth term.
  const skipped = (i: number) =>
    (i === 0 && at > 0 && !path.term.first_in_career) || (i === 5 && n < 4);
  return (
    <section className="tv-termbar" aria-label={`Term ${n}`}>
      <div className="tv-termbar-head">
        <b>Term {n}</b>
        <span>
          Age {from}–{from + 4}
          {career ? ` · ${title(career.career)} (${title(career.assignment)})` : ""}
          {career ? ` · rank ${career.officer_rank ?? career.rank}` : ""}
        </span>
      </div>
      <ol className="tv-beats">
        {BEATS.map((b, i) => {
          // Survival failed when the term holds a mishap: its beat shows the miss, not a tick.
          const failed = i === 2 && mishap && i < at;
          const state = skipped(i)
            ? "skip"
            : failed
              ? "fail"
              : i < at
                ? "done"
                : i === at
                  ? "now"
                  : "next";
          const label = b.id === "event" && mishap ? "Mishap" : b.label;
          return (
            <li key={b.id} className={`tv-beat ${state}`} title={b.hint}>
              <span className="tv-beat-dot">
                {state === "done" ? "✓" : state === "fail" ? "✗" : i + 1}
              </span>
              <span className="tv-beat-label">{label}</span>
            </li>
          );
        })}
      </ol>
      <p className="tv-beat-now">
        {BEATS[at]?.id === "event" && mishap
          ? "Survival failed: roll what went wrong."
          : BEATS[at]?.hint}
      </p>
    </section>
  );
}
