# MODEL_PROMPTING — what changed when, up to 2026-12-23

> **Status:** Superseded by git history · 2026-12 — this was the running log in the header of
> `../../reference/MODEL_PROMPTING.md`, moved here whole and in its order (newest first). It records
> past edits: where the two disagree, that doc is right.

On the engine every task runs at its one thinking level; the buckets no longer set it there

Prior: `entity.disambiguate` moves to medium reasoning, and the vision tasks are sent the `low` level the screen always showed (a thinking vision model, Qwen4, ran them at its own default).

Prior (2026-12-15): `agent.script_repair` (naming the word a stray foreign-script run in an answer meant) joins the low-reasoning one-shots.

Prior (2026-12-14): `music.title` (naming a Music launcher track) joins the low-reasoning one-shots.

Prior (2026-10-05): a `config: sampling:` block may set `reasoning_budget`, a per-request thinking cap for llama-server (`browse.prompt` uses it).

Prior (2026-09-11): R4 deleted the `note.extract` and
`integrate.note` tasks with their prompts; the note conversation runs on `agent.turn` under
the `note_ingest` persona.
