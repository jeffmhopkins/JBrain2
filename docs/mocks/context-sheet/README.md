# Context sheet: GUI gate

Built (2026-12-05): `components/ContextSheet.tsx`, opened by tapping the composer's context
meter, and `GET /api/sessions/{id}/context` (`agent/context_view.py`). The owner approved v4
(2026-12-05) after four rounds. `v4-live.png` and `v4-disk.png` are the binding screenshots, and
`mock-v4.tsx.txt` is the throwaway page that drew them (renamed so no toolchain picks it up).

**Gufo-only (2026-12-22):** the sheet has no tabs now. The *Disk cache* tab and the pooled
engine's release queue went with the llama.cpp engines (`../../plans/GUFO_ONLY_ENGINE_PLAN.md`
W2); the sheet is the Live view as `../../reference/DESIGN.md` "Conversation-surface foot"
describes it for Gufo. What follows, and `v4-disk.png`, are the approved record.

**Live slots.** On the pooled engine this tab's slot list was redesigned as the release queue
by the warm slot pool's S2 (2026-12-07; `../warm-slot-pool/`, the owner's pick C). What follows
is the v4 design, which the tiles, model line and non-pooled path still follow.
- **Model line:** the chat's model, its engine and reasoning level.
- **Two tiles:** *This chat* shows the share of the shared KV pool held by the slots that hold this chat.
  *Whole KV pool* shows the share in use by everything.
- **Pool bar** in three parts: this chat, other work, and free.
- **Every slot** with its live used/cap. This chat's slots come first and are tagged *this chat*.
  The chat pair slots say what they hold (*latest chat*, *warm, ready*).
- **Slot state:** a green dot marks a slot that is working now, and an empty slot is dimmed.
- **Disk checkpoint:** a slot's last trip to the SSD reads *⤓ Restored from disk* or *⤒ Checkpoint
  saved to disk*, with its size and time.

**Disk cache.** Shows how much of the SSD budget the cache uses, with a bar for conversations
against prompt prefixes. Saved conversations list the chat's title, agent, turns, tokens, size
and save time, and the open chat is tagged. Prompt prefixes list the slot each one serves, its
tokens, size and when it was last used.

Every list scrolls inside itself after about five rows. The sheet has no footnote (the owner
removed it). The mock's *restored N×* tag was not built: nothing on the box counts restores per
conversation yet.
