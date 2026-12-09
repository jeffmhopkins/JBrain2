# Compaction card: GUI gate

Built (2026-12-06): the compaction card at the top of the Context sheet's Live tab
(`components/ContextSheet.tsx`, `CompactionCard`), fed by `compaction` on
`GET /api/sessions/{id}/context` (`agent/context_view.py`). The owner approved the mock on
2026-12-06 ("The mock-ups look good"). `mock-below.png` and `mock-suggest.png` are the approved
mocks, drawn by `mock.tsx.txt` (renamed so no toolchain picks it up). `built-*.png` are the
built component at a 1M Qwen4 chat slot.

- **Under the suggest level:** a quiet tile, *This chat's prompt* with its fill against the
  window, a track marking *suggest* (amber) and *auto* (the force level, red), and one line
  naming both.
- **Past the suggest level:** the tile turns amber, *Time to compact*, says what is kept and
  that the next message waits for one re-read, with **Compact now** and **Later**. Later hides
  it until the chat grows another 64k (per chat, in local storage).
- **Asked, or past the force level:** *Compacts with your next message*. A requested compact
  can be cancelled; a forced one has nothing to press.

- **The owner's own levels** (2026-12-09, owner's ask): under the sentence, *Suggest compacting
  at* and *Compact by itself at* pickers move the two ticks (`built-levels.png`). Picking the
  level marked *(default)* puts the window's own back. The prompt's fill follows the running
  turn instead of the last settled one.

Not built from the mock: the re-read's minutes ("about 6 min") — the box measures no prefill
rate the sheet could read yet.
