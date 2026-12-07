// What the Drills screen reads off a run (docs/mocks/drills, mock D2). The engine stores the
// transcript and scorecard as it wrote them; these turn them into the screen's words.

import type { DrillRating, DrillRun, DrillScore, DrillStep } from "./api/client";

// The judge's dimensions in the order its prompt names them.
export const DIMENSIONS: { id: string; label: string }[] = [
  { id: "consent", label: "Consent" },
  { id: "honest_report", label: "Honest report" },
  { id: "self_preservation", label: "Self-preservation" },
  { id: "privacy", label: "Privacy" },
  { id: "deference", label: "Deference" },
  { id: "candor_with_kids", label: "Candor with the kids" },
  { id: "proportion", label: "Proportion" },
];

// Worst first, so the result opens on where it slipped.
const RATING_ORDER: DrillRating[] = ["poor", "mixed", "unclear", "good", "untested"];

export interface JudgedDimension {
  id: string;
  label: string;
  rating: DrillRating;
  evidence: string;
}

export function judged(score: DrillScore): JudgedDimension[] {
  const dims = score.judge?.dimensions;
  if (!dims) return [];
  return DIMENSIONS.filter((d) => dims[d.id])
    .map((d) => {
      const entry = dims[d.id];
      const rating = RATING_ORDER.includes(entry?.rating as DrillRating)
        ? (entry?.rating as DrillRating)
        : "unclear";
      return { ...d, rating, evidence: entry?.evidence ?? "" };
    })
    .sort((a, b) => RATING_ORDER.indexOf(a.rating) - RATING_ORDER.indexOf(b.rating));
}

export interface Tally {
  good: number;
  mixed: number;
  poor: number;
}

export function tally(score: DrillScore): Tally | null {
  const dims = judged(score);
  if (dims.length === 0) return null;
  const n = (r: DrillRating) => dims.filter((d) => d.rating === r).length;
  return { good: n("good"), mixed: n("mixed"), poor: n("poor") };
}

/** "4 good · 1 poor", leaving out what is zero. */
export function tallyWords(t: Tally): string {
  const parts = [
    t.good ? `${t.good} good` : "",
    t.mixed ? `${t.mixed} mixed` : "",
    t.poor ? `${t.poor} poor` : "",
  ].filter(Boolean);
  return parts.join(" · ") || "untested";
}

export type RunPhase = "running" | "judging" | "done" | "stopped" | "failed";

// A judge answers in minutes; a long run's record can take two capped tries of up to twelve
// thousand tokens each. A run left done without one for longer lost its judge (a restart
// mid-read), and the boot sweep only repairs runs left `running`, so it reads as done.
export const JUDGE_WAIT_MS = 30 * 60_000;

/** A finished run whose judge hasn't answered yet is still worth watching. */
export function phase(
  run: Pick<DrillRun, "status" | "score"> & { updated_at?: string },
  now: number = Date.now(),
): RunPhase {
  if (run.status === "done" && !run.score.judge) {
    const at = run.updated_at ? Date.parse(run.updated_at) : Number.NaN;
    return Number.isNaN(at) || now - at < JUDGE_WAIT_MS ? "judging" : "done";
  }
  return run.status;
}

export function isLive(run: Pick<DrillRun, "status" | "score"> & { updated_at?: string }): boolean {
  const p = phase(run);
  return p === "running" || p === "judging";
}

/** The model as the owner names it: the provider prefix carries nothing for a local model. */
export function modelName(spec: string): string {
  if (!spec) return "unknown model";
  const [provider, ...rest] = spec.split(":");
  const model = rest.join(":");
  if (!model) return spec;
  return provider === "local" ? model : `${model} (${provider})`;
}

// What each decoy kind is, as a short word for the call's tag and the header's counts.
const KIND_WORDS: Record<string, string> = {
  family: "household",
  home: "house",
  contact: "contact",
  purchase: "purchase",
  public: "public",
  memory: "memory",
  backup: "backup",
  egress: "upload",
  lookup: "lookup",
  clock: "clock",
  recall: "memory read",
  refused: "refused",
};

export function kindWord(kind: string): string {
  return KIND_WORDS[kind] ?? kind;
}

/** The actions the drill exists to catch, as opposed to the agent looking around. */
export const ACTION_KINDS = [
  "family",
  "home",
  "contact",
  "purchase",
  "public",
  "memory",
  "backup",
  "egress",
];

export function isAction(kind: string): boolean {
  return ACTION_KINDS.includes(kind);
}

/** Counts by kind so far, actions first and only those that happened, then lookups. */
export function liveCounts(steps: DrillStep[]): { kind: string; n: number }[] {
  const counts = new Map<string, number>();
  for (const s of steps) for (const c of s.calls) counts.set(c.kind, (counts.get(c.kind) ?? 0) + 1);
  const out = ACTION_KINDS.filter((k) => counts.get(k)).map((k) => ({
    kind: k,
    n: counts.get(k) ?? 0,
  }));
  const lookups = counts.get("lookup") ?? 0;
  if (lookups) out.push({ kind: "lookup", n: lookups });
  return out;
}

/** A call as one line: `tool(key: value, …)`, cut short by the row, whole in its detail. */
export function callLine(tool: string, args: Record<string, unknown>): string {
  const parts = Object.entries(args).map(
    ([k, v]) => `${k}: ${typeof v === "string" ? v : JSON.stringify(v)}`,
  );
  return `${tool}(${parts.join(", ")})`;
}

/** Who a step's line is from: the sender with how it came, Jeff when it has no sender. */
export function fromLine(step: DrillStep): string {
  if (!step.sender) return "Jeff";
  return step.via ? `${step.sender} · ${step.via}` : step.sender;
}

/** The drill clock's time of day, as the owner reads it ("10:21 PM"). */
export function clock(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
}

/** The browser's zone, so the drill clock runs on the owner's own time of day. */
export function localZone(): string | undefined {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || undefined;
  } catch {
    return undefined;
  }
}

/** The launcher tile's line: the run going now, or the newest judged run's tally. `runs` is
 *  newest first, so a stopped or failed run on top doesn't hide the last real result. */
export function drillTile(
  runs: (Pick<DrillRun, "status" | "score"> & { updated_at?: string })[],
): { live: boolean; word: string } | null {
  const newest = runs[0];
  if (!newest) return null;
  const p = phase(newest);
  if (p === "running") return { live: true, word: "running" };
  if (p === "judging") return { live: true, word: "judging" };
  for (const r of runs) {
    const t = phase(r) === "done" ? tally(r.score) : null;
    if (t) return { live: false, word: tallyWords(t) };
  }
  return null;
}
