// When a chat compacts, as prompt sizes in tokens for one context window. Mirrors
// `compact_levels` in backend/src/jbrain/agent/history_replay.py, which decides; this copy
// only tints the composer's meter, and both sides pin the same values in their tests.
// Past `suggest` the Context sheet offers Compact now, past `force` the next turn compacts by
// itself, and either trims the chat to `keep`.

export interface CompactLevels {
  suggest: number;
  force: number;
  keep: number;
}

const KB = 1024;

/** The owner's own levels, set in Server settings → Engine & models (settings
 * `llm_compact_*_tokens`);
 * null keeps that level's default. */
export interface CompactOverride {
  suggest?: number | null;
  force?: number | null;
}

// The fixed prompt overhead the backend's override never trims under (EXACT_OVERHEAD_TOKENS).
const OVERHEAD = 48 * KB;

export function compactLevels(window: number, override?: CompactOverride): CompactLevels {
  const base = {
    suggest: Math.min(Math.floor(window * 0.6), 384 * KB),
    force: Math.min(Math.floor(window * 0.8), 512 * KB),
    keep: Math.min(Math.floor(window * 0.5), 192 * KB),
  };
  if (!override?.suggest && !override?.force) return base;
  let { force, keep } = base;
  if (override.force) {
    force = Math.min(override.force, Math.floor(window * 0.95));
    keep = Math.min(base.keep, Math.max(Math.floor(force / 2), OVERHEAD));
  }
  const suggest = override.suggest || base.suggest;
  return { suggest: Math.max(Math.min(suggest, force), keep), force, keep };
}
