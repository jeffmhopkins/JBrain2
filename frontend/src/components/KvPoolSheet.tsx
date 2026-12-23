// Gufo's KV pool, read-only: one shared pool whose sessions float between the roles. Its size is
// set from Ops → Engine, so the On-box row shows one quiet line in place of a window select, and
// this Sheet lists the roles sharing the sessions with each one's cap.
// GUI gate F3b, variant C — docs/mocks/kv-pool/c-slot-sheet.html, DESIGN.md "KV pool view".
// Live use is the Context sheet's (its Live tab), so the mock's in-use tile, lit ticks and filled
// bars stay out of this one.

import { useState } from "react";
import type { KvPool } from "../api/client";
import { Sheet } from "./Sheet";
import { ArrowRightIcon, InfoIcon, LockIcon } from "./icons";

// What each role serves — the tap-to-expand line. The API carries only a short label, and this
// sentence is the owner-facing explanation of the routing, so it lives here. A Map, so a role
// named like an Object.prototype key can never read an inherited value.
export const SLOT_SERVES: ReadonlyMap<string, string> = new Map([
  ["interactive", "Your chat turns and the omnibox."],
  ["ingest", "Note ingest and the analysis pipeline."],
  ["scheduled", "Workflow runs fired on a schedule."],
  ["research", "Deep research and the sub-agents it fans out."],
  ["jcode", "Coder sessions and External LLM endpoints."],
  ["workshop", "Wiki writing, note edits and guided intake."],
  ["pet", "The kid pet."],
  ["small", "Short one-off prompts."],
  ["browse", "The browser agent's steps, one run at a time."],
  ["growbot", "The GrowBot desk robot's creature."],
  ["voice", "jerv light, answering out loud on your watch."],
]);

// Not the screen's fmtTokens: that one goes decimal at M, and the pool and its caps are
// powers of two, so a decimal "1.4M" of caps beside a "1M" pool would misstate the
// overcommit (the caps add up to more than the pool). Binary throughout, and the k/M boundary
// is taken after rounding so a just-under-1M count can never print as "1024k".
export function fmtTokens(n: number): string {
  if (n < 1024) return `${n}`;
  const k = Math.round(n / 1024);
  if (k >= 1024) return `${+(n / 1_048_576).toFixed(2)}M`;
  return `${k}k`;
}

// The engine's session count; an older server sent none, and one row per role is all it had.
function sessionCount(pool: KvPool): number {
  return pool.n_slots ?? pool.slots.length;
}

export function KvPoolLine({ pool, title }: { pool: KvPool; title: string }) {
  const [open, setOpen] = useState(false);
  const n = sessionCount(pool);
  return (
    <div className="llm-local-ctx kvp-line">
      <span className="llm-local-ctx-label">KV pool</span>
      <span className="kvp-sum">
        <b>{fmtTokens(pool.n_ctx)}</b> shared · {n} sessions
      </span>
      {/* Unlit: a hint at the session count, not a reading. */}
      <span className="kvp-ticks" aria-hidden="true">
        {Array.from({ length: n }, (_, i) => `t${i}`).map((id) => (
          <i key={id} />
        ))}
      </span>
      <button
        type="button"
        className="kvp-open"
        aria-haspopup="dialog"
        onClick={() => setOpen(true)}
      >
        View roles
        <ArrowRightIcon size={12} />
      </button>
      {open && <KvPoolSheet pool={pool} title={title} onClose={() => setOpen(false)} />}
    </div>
  );
}

export function KvPoolSheet({
  pool,
  title,
  onClose,
}: {
  pool: KvPool;
  title: string;
  onClose: () => void;
}) {
  const [sel, setSel] = useState<number | null>(null);
  const maxCap = Math.max(1, ...pool.slots.map((s) => s.cap));
  const capSum = pool.slots.reduce((a, s) => a + s.cap, 0);
  const n = sessionCount(pool);

  return (
    <Sheet title={title} onClose={onClose}>
      <span className="kvp-lock">
        <LockIcon size={14} />
        set by the engine
      </span>
      <p className="kvp-lede">One shared memory pool; its {n} sessions float between these jobs.</p>
      <div className="kvp-stats">
        <div>
          <div className="kvp-k">Pool</div>
          <div className="kvp-v">
            {fmtTokens(pool.n_ctx)} <small>tokens</small>
          </div>
        </div>
        <div>
          <div className="kvp-k">Sessions</div>
          <div className="kvp-v">{n}</div>
        </div>
        <div>
          <div className="kvp-k">Caps total</div>
          <div className="kvp-v">{fmtTokens(capSum)}</div>
        </div>
      </div>
      <ul className="kvp-list">
        {pool.slots.map((s) => {
          const open = sel === s.slot;
          return (
            <li key={s.slot} className={`kvp-slot kvp-role-${s.role}${open ? " hl" : ""}`}>
              <button
                type="button"
                className="kvp-slot-btn"
                aria-expanded={open}
                onClick={() => setSel(open ? null : s.slot)}
              >
                <span className="kvp-mid">
                  <span className="kvp-top">
                    <span className="kvp-label">{s.label}</span>
                    <span className="llm-chip kvp-rchip">{s.role}</span>
                  </span>
                  <span className="kvp-capbar">
                    <i style={{ width: `${(s.cap / maxCap) * 100}%` }} />
                  </span>
                </span>
                <span className="kvp-val">
                  {fmtTokens(s.cap)}
                  <small>cap</small>
                </span>
              </button>
              {open && (
                <div className="kvp-exp">
                  {SLOT_SERVES.get(s.role) ?? `Serves the ${s.role} role.`}
                </div>
              )}
            </li>
          );
        })}
      </ul>
      <div className="kvp-foot">
        <InfoIcon size={15} />
        <span>
          {capSum > pool.n_ctx
            ? `Caps are per-call limits. Together they come to ${fmtTokens(capSum)}, more than the ${fmtTokens(pool.n_ctx)} pool, because not every job runs at once. When a request needs room, Gufo reclaims idle sessions first.`
            : `Caps are per-call limits within the ${fmtTokens(pool.n_ctx)} pool.`}
        </span>
      </div>
      <button type="button" className="kvp-done" onClick={onClose}>
        Done
      </button>
    </Sheet>
  );
}
