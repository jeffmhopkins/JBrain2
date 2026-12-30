# Real streaming everywhere: no chunked path for model text

> **Status:** Shipped 2026-12 · **Superseded-by:** — (Living successors: `../reference/DEVELOPMENT.md` rule 4, `../reference/DESIGN.md`)

The owner, 2026-12-30, watching the Puppets *Thinking* box fill in lumps: *"Reasoning traces
need real streaming"* and *"I thought we make it a rule to always use real streaming. Can we
disallow the chunked path."* The 2026-12-16 ruling (DESIGN.md "Every model call streams")
closed the unstreamed path between the box and the engine. This plan closes it between the box
and the screen.

## 1. The rule

Model text that a screen shows while it is being written (an answer, a thinking trace, a tool's
draft) reaches that screen as the model's own deltas, in order, over a stream the screen holds
open: the turn's SSE, or the shared live hub (S2) for work that runs in the worker. Three
things are the chunked path and are not allowed:

- **A snapshot read on a clock.** The backend accumulates the text into a row or an in-memory
  job, and the screen re-reads it every second or two (Puppets, the card scan trace, a note's
  first pass, the vitals peek of a helper or a task).
- **Snapshots paced out on the client.** The backend sends the whole draft or its tail every
  half second, and the screen stitches the tails and lets the words out over the gap to fake a
  stream (the briefing writer's preview, `useStitchedTail`).
- **A poll fallback beside a stream.** A screen that loses its stream goes back to re-reading
  the stored text (the meal sheet today). A dropped stream reconnects and resumes from its
  offset instead; the stored row is the record, read once when the screen opens and once when
  the work ends, never as the live view.

Text shown only once it is whole is not the chunked path: it is not streaming at all, and is
allowed where nobody watches it being written. Logs (Ops → Update's tail) are not model text.

The rule is the architectural constitution's fourth rule (DEVELOPMENT.md) and CLAUDE.md's
fourteenth non-negotiable. `backend/tests/unit/test_real_streaming.py` enforces it: every
backend module that reads a model's stream parts outside `llm/` must stream them straight to a
client or through the hub, and the frontend's tail-stitching, pacing and gliding helpers,
and the screens that re-read model text on a clock, are fenced to the files that do it today. The pending lists hold the surfaces
this plan still has to move: a moved surface fails the test until its entry is removed, and a
new entry is a review question, never a way to land a new chunked surface. The guard sees
imports and named helpers, so a review still asks the rule's question of any new live view.

## 2. Where the chunked path lives today

| Surface | How it reaches the screen now | Wave |
|---|---|---|
| Puppets *Thinking* (`api/puppets.py`, `PuppetsScreen.tsx`) | SSE since PR 3199 (the Puppets thread); polled every 1.5 s before | done |
| Card scan trace (`cards/trace.py`) | written to the stack row and polled, until S4 | S4 ✅ |
| Briefing writer preview (`agent/daily_briefing.py`, `DeepResearchProgress.tsx`) | thinking tail every 0.5 s on `tool_progress`, stitched, until S3 | S3 ✅ |
| Meal estimate (`live_hub.py`, `food/mealLive.ts`) | real stream; the stored account polled every 2 s under it until S2 | S2 ✅ |
| A note's pass (`useNoteSession.ts`) and the vitals peek of a helper or task (`vitalsTurnPeek.tsx`) | worker-run turn, transcript re-read every 2 to 5 s, until S5 | S5 ✅ |
| Vitals' writing line for a running call (`model_calls.live_text`, `vitalsCalls.tsx` `LiveLine`) | the router's two-second narration, polled and glided over the gap, until S5 | S5 ✅ |

Already real: chat turns (`agent/loop.py` deltas on the turn SSE, followed from any device by
`GET /api/chat/runs/{run}/stream?after=`), panels (`api/panel_stream.py`), and the debug stream
probe (`api/debug.py`) and the debug puppet probe (`api/debug_puppets.py`), which show no
screen.

## 3. Waves

- **S1 ✅ The rule and its guard.** This doc, the constitution rule, the CLAUDE.md line, and
  `test_real_streaming.py`, with every surface above that is still chunked on a pending list.
- **S2 ✅ The meal sheet's poll fallback goes.** The sheet shows the stored account as it
  stood when the stream opened, carried on by the stream alone; a poll that brings a longer
  account mid-estimate is not shown, and a dropped stream reconnects and is replayed the
  snapshot and the hub's recent slices. The stored account shows again once the estimate ends.
- **S3 ✅ The briefing writer streams its deltas.** `tool_progress` carries `preview_delta`
  and `reasoning_delta`, what the writer added since the last frame (batched for at most
  `DELTA_S`, 50 ms), and `restart` for the repair pass; the transcript appends them in order.
  The whole-draft and thinking-tail snapshots, `PreviewClock`, and the pane's tail stitching
  are gone. A reload mid-write seeds the pane from the live turn's snapshot, which now folds
  each running tool's progress the same way, so the deltas after its offset add onto it;
  text the 50 ms window holds goes out when the window closes, not with the next chunk. `useStitchedTail` stays for Ops → Update's log tail alone, and the thinking box's
  window moved to `agent/tailWindow.ts`.
- **S4 ✅ The card scan trace on the hub.** The hub (then `food/live.py`) now serves any key: a
  subscription ending in `:` hears every key under it, `recent_under` replays them, and it
  remembers 64 keys. `ScanTrace` publishes each step's thinking under `cards:<stack>:<scan>:<step>`
  (`cards/live.py`, a run per scan), `GET /api/cards/stacks/{id}/live` streams it after
  reading the stack under the caller's scope, and the screen shows a running step's thinking
  from the stream alone. Moving the hub to its own module waits for S5, its third user.
  The stack row keeps the finished trace.
- **S5 ✅ Worker turns on the hub.** The hub moved to `live_hub.py` (its third user), with
  taps that see every slice, an end mark for a key whose text is whole, and per-kind memory
  (a call keeps a 2,000-character tail, a turn none). A turn with no live handle in the api (a
  note's pass in the worker, a task, a helper) publishes its chat events under `turn:<run>`
  (`agent/turn_feed.py`): the frames its SSE would carry, between a header naming its chat and
  an end mark. The api taps the hub and mirrors each turn it heard from its start as a
  `_LiveTurn` with an accumulator, announces it on the run bus, and serves it from
  `GET /chat/runs/{run}/stream` and the session's `live-run` once the chat reads under the
  caller's scope, so the note's open conversation attaches as to any chat turn; the note's
  feed ends only once its transcript and state are written. A quiet feed says it is alive
  every 20 s and a mirror silent for 90 s ends (its process died), and the end mark names
  the chat again, so an api that restarted midway still tells an open chat the turn is over. `useNoteSession` reads the
  thread's state on those announcements, and on a clock only while the note has no thread.
  The router streams each call's words under `call:<turn>:<id>` every 100 ms, and Box vitals
  follows them on one stream (`GET /api/ops/vitals/calls/live`, `vitalsCallsLive.ts`): the
  list's line, a call's page, and a peek of a turn with no stream of its own, which is read
  again when one of its calls starts or ends. The glide and the two-second reads are gone. The
  row no longer keeps a tail of the words. A call inside a firewalled chat, a chat let read
  health statistics or location, a task granted those tools, a worker job or an intake streams
  none of them (`model_calls.About.walled`) and says so on its row (`model_calls.walled`,
  which also hides the turn's transcript and mirror from its peek), and the route sends a
  call only once its row reads under the caller's scope, is not walled, its ref is not a
  job's or an intake's, and no chat it spoke for reads health, finance or location or has
  health statistics or location on (`vitals_turns.call_shown`). A note pass runs under its
  job's wall, so Box vitals shows its numbers alone; the note screen still streams it. Each helper and each call publishes on its
  own small transaction, so a fan of six helpers is on the order of 180 NOTIFYs a second
  whether or not a screen watches: a cap is the follow-up if the box feels it.
