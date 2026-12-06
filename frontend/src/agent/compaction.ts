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

export function compactLevels(window: number): CompactLevels {
  return {
    suggest: Math.min(Math.floor(window * 0.6), 384 * KB),
    force: Math.min(Math.floor(window * 0.8), 512 * KB),
    keep: Math.min(Math.floor(window * 0.5), 256 * KB),
  };
}
