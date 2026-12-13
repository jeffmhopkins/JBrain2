# Box vitals v2 — every model call says what it is

> **Status:** In progress · **Last verified:** 2026-12-13 · **Waves:** V1✅ V2◻️

The Box vitals screen (tap the top bar's GPU meter) exists so a busy GPU is never left
unexplained (`docs/reference/DESIGN.md` "Vitals detail"). It grew in layers — the graph, the
agent-turn roster, the box's own events, then every model call — and by 2026-12-13 it showed a
twelve-minute "assistant turn" under a GPU at 96% beside *No agent turns*. A dozen features
share the router's `agent.turn` task (the campaign GM, deep research, the daily briefing,
sub-agents, scheduled tasks...), so the label could not say which ran, no row said which chat,
campaign or Coder session it was for, Coder's own calls were not recorded at all, and the
graph stopped at 15 minutes. The owner asked for every call to say what it is and what it is
doing, with tokens and speed (prefill as well as decode), and for longer ranges.

GUI gate: `docs/mocks/vitals-v2/` — the owner chose **A "who's using the GPU" plus C's Speed
tab**.

## Wave V1 — the record ✅

Backend only; the current screen keeps working on the widened responses.

- **`app.model_calls` describes each call** (migration 0297): `activity` (chat / games /
  coder / jobs, the page's colors), `kind` ("Campaign GM"), `subject` (a chat's title, a
  campaign, a repo), `ref` (a link the page opens, `chat:<id>`, `campaign:<id>`,
  `coder:<sid>`...), `purpose` ("Narrating turn 14 of The Sunken Keep"), plus what the server
  reported — input, cached and output tokens, the first-token time, the engine's own
  `prompt_ms` / `predicted_ms` — and a running call's streamed output so far.
- **One ambient scope names the work** (`model_calls.about`, a ContextVar like
  `box_events.because`), set where each feature starts: chat turns, sub-agents, deep research,
  the briefing, scheduled tasks, campaigns (GM, referee, players, table talk), Minecraft Dave,
  the pet, drills, note reading, every worker job, wiki, inbox triage, intake. A call outside
  any scope falls back on its caller.
- **Usage is captured where every call passes**: the router's three entry points report the
  provider's usage and stream progress; the three proxies and the Coder route read the
  gateway's bytes with a passive tap (`model_calls.Tap`). Coder sessions are recorded for the
  first time, under their repo. Speeds come from the engine's timings when it sends them, and
  from the first-token split otherwise (which counts a cold load as reading, and says so).
- **Ranges to seven days.** The in-process ring grows to an hour (15m and 1h stay one-second
  samples); 6h, 24h and 7d read the 30-second host history Ops already keeps, peaks kept.
  Calls are kept 30 days instead of one. New reads: `/ops/vitals/attribution` (each feature's
  model-busy seconds per bucket, to color the graph; split by time held, never by GPU share,
  which cannot be divided between concurrent calls honestly) and `/ops/vitals/speed` (per
  model: median prefill and decode, cache reuse, time to first token, per-bucket medians with
  a 10–90% band, and the slowest calls).

## Wave V2 — the screen ◻️

`frontend/src/screens/VitalsScreen.tsx` rebuilt to mock A: the graph stacked by feature with
a scrub that names the calls in flight, ranges 15m / 1h / 6h / 24h / 7d, one list of calls
(running first, with live decode speed and phase; then the window grouped by thing), a pushed
page per call (where the time went: waited, prefill, writing; tokens; the model; the other
calls in its turn), and the Speed tab. The agent-turn roster and its *No agent turns* state go:
a turn is the chat-colored calls with its chat named. `DESIGN.md` "Vitals detail" is rewritten
in the same PR.

## Decided

- **Owner metadata, like the run log.** Chat titles, campaign names, task names and sub-task
  labels are stored on rows under the owner-only RLS policy (as `box_events` is), and the
  page is owner-only; this page's turn detail already shows the owner's own messages and
  answers from every domain. Text the owner did not write about their own work is kept off:
  a guest's or child's words, a gamertag in a sentence, intake guests' names, and wiki
  articles whose domain is unknown where the scope is set.
- **No rollup table.** A 7-day read aggregates in SQL over the started-at index; the page
  polls the wide ranges slowly instead of keeping a second copy of the data.
