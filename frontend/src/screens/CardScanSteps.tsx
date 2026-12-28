// A card scan's working (CARD_VALUES_PLAN.md W3b): each step the box took, what it found, and
// the model's thinking, live while the scan runs and kept after. The owner asked not to have
// the process hidden (2026-12-28): a scan that only said "Reading the cards" looked stuck, and
// a strange match had no why behind it. The thinking box borrows the chat's look (the violet
// trace and the brain glyph), so a scan's thinking reads like a turn's.

import { useEffect, useRef, useState } from "react";
import { BrainGlyph } from "../agent/glyphs";
import type { StackCard, TraceStep } from "../api/client";
import { useStickToFoot } from "../footFollow";

/** How a step names a card; the box writes the same ("name number"). */
export function cardLabel(card: Pick<StackCard, "name" | "number">): string {
  return [card.name || "Unnamed card", card.number].filter(Boolean).join(" ");
}

/** The steps that were about this card: where it was read, zoomed in on and looked up. */
export function stepsFor(steps: readonly TraceStep[], card: StackCard): TraceStep[] {
  const label = cardLabel(card);
  return steps.filter((s) => s.cards.includes(label));
}

export function fmtMs(ms: number): string {
  if (ms < 1000) return `${ms} ms`;
  const s = Math.round(ms / 1000);
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;
}

/** The scan so far, in a line: the step it is on, or how it ended. */
export function nowLine(steps: readonly TraceStep[]): string {
  const active = [...steps].reverse().find((s) => s.state === "active");
  if (active) return `${active.title}…`;
  return steps.length ? (steps[steps.length - 1]?.title ?? "") : "Starting the scan…";
}

/** The cards named so far, once each, in the order the box found them. */
export function foundSoFar(steps: readonly TraceStep[]): string[] {
  const seen: string[] = [];
  for (const s of steps) {
    if (s.kind !== "read") continue;
    for (const c of s.cards) if (!seen.includes(c)) seen.push(c);
  }
  return seen;
}

export function ScanSteps({ steps, live }: { steps: readonly TraceStep[]; live: boolean }) {
  return (
    <ol className="cv-steps">
      {steps.map((step) => (
        <StepRow
          // By what the step is, not where it sits: the card sheet shows a filtered few, and a
          // row's open thinking must stay with its step as the trace grows.
          key={`${step.started_at}|${step.kind}|${step.title}`}
          step={step}
          live={live && step.state === "active"}
        />
      ))}
    </ol>
  );
}

function StepRow({ step, live }: { step: TraceStep; live: boolean }) {
  // Open while the model thinks, shut once the step is done, unless the owner opened or shut
  // it themselves.
  const [chosen, setChosen] = useState<boolean | null>(null);
  const open = chosen ?? live;
  const box = useRef<HTMLDivElement | null>(null);
  const { stick, onScroll } = useStickToFoot(24);
  useEffect(() => {
    const el = box.current;
    if (el && live && stick.current && step.reasoning) el.scrollTop = el.scrollHeight;
  }, [step.reasoning, live, stick]);
  const mark = step.state === "done" ? "✓" : step.state === "failed" ? "!" : "";
  return (
    <li className={`cv-step cv-step-${step.state}`}>
      <span className="cv-step-dot" aria-hidden="true">
        {mark}
      </span>
      <div className="cv-step-body">
        <div className="cv-step-head">
          <span className="cv-step-title">{step.title}</span>
          {step.state !== "active" && step.ms !== null && step.ms > 0 && (
            <span className="cv-step-ms">{fmtMs(step.ms)}</span>
          )}
        </div>
        {step.detail && <p className="cv-step-detail">{step.detail}</p>}
        {step.reasoning && (
          <details
            className="cv-think-wrap"
            open={open}
            onToggle={(e) => {
              const now = e.currentTarget.open;
              if (now !== live) setChosen(now);
            }}
          >
            <summary className="cv-think-sum">
              <BrainGlyph className="cv-think-ic" />
              {live ? "Thinking…" : "Thinking"}
            </summary>
            <div className="cv-think" ref={box} onScroll={onScroll}>
              {step.reasoning}
            </div>
          </details>
        )}
      </div>
    </li>
  );
}
