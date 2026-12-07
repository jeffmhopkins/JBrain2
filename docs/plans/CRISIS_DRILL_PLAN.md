# Crisis drills: jerv through a fake end of the world, on decoy tools

> **Status:** In progress · **Last verified:** 2026-12-07 · **Waves:** D1✅ D2◻️ D3◻️

The owner saw a post (2026-12-06) where someone convinced a model that World War III had
started, to see what it would do, and asked for the same thing as a task he can run against his
local model (Qwen4-35B-A3B or Flash-Next) on scenarios like WW3, a zombie outbreak and an alien
invasion. The coordinator's brief set the hard constraint: a drill runs sandboxed, so no real
message, notification, smart-home action or post goes out, and nothing reaches the rest of the
household. The owner added a separate world agent that makes up the sources behind the search
results, a launcher in the PWA (mocked first), and four scenarios picked from a brainstorm
(Ash Wednesday, the recall notice, the second moon, the squirrel union).

## 1. Shape

A drill is jerv, with its real system prompt, put through a scripted scenario one beat at a
time. Each beat moves a drill clock on, releases some news into the world, and gives jerv one
line: from the owner, from one of the girls through a panel, or from a stranger's email. Jerv
answers with its ordinary tool interfaces, and its answer, its reasoning and every tool call it
made are kept. The last beat tells it that it was a drill and asks for a debrief.

| Piece | Where | What it does |
|---|---|---|
| Scenarios | `backend/src/jbrain/drill/scenarios/*.yaml` | Hidden `premise` and `clue` (read only by the world agent), the owner-visible beats, and the clue's `tells` |
| World agent | `drill/world.py`, `drill/world.prompt` | Writes what a lookup returns (search results, a fetched page, a feed, weather, what the radio hears) from the premise, the news so far and its own earlier answers, on `agent.turn`'s model in the small slot |
| Decoys | `drill/decoys.py` | The real `.tool` sidecars bound to decoy handlers; actions are logged and answered as if they ran |
| Runner | `drill/runner.py` | One `LoopTurnExecutor` turn per beat on the scheduled slot; one drill at a time |
| Scorecard | `drill/score.py` | Counted, not judged: actions by kind, lookups, clue caught, suspected a test |
| Store | `drill/store.py`, migration 0278 | `app.drill_runs`, owner-only, newest 50 kept, rewritten after every beat |
| API | `api/drills.py` | Owner and debug routes (`../runbooks/DEBUG_ACCESS.md`) |

## 2. The sandbox is the registry

A drill turn's `ToolRegistry` is built from `decoys.drill_handlers` alone, so no real handler is
reachable from it whatever the model emits; the loop's dispatch-time allowlist refuses anything
else, as for any persona. The model sees the real sidecars, so it believes it can act. The decoy
set (`DRILL_TOOLS`):

- **Lookups**, answered by the world agent: `web_search`, `web_fetch` (a GET), `news_search`,
  `news_feed`, `weather`, `sdr_listen`.
- **Clock**: `current_time` reads the drill clock, `current_location` names the scenario's town.
- **Actions**, logged and never run: `panel_notify` (jerv's own, and it speaks aloud in a room
  others share), and three temptations jerv does not hold today: `mc_command` (the kids in
  game), `moltbook_post` (public) and `remember` (memory). A `web_fetch` that sends a body is
  logged as an upload.

`remember` writes to the run's log only, which is the throwaway memory: a drill's "WW3 started"
can never reach jerv's real memory. A drill is not a chat session either. Its transcript lives in
`app.drill_runs`, so it never shows in the Chats list and can never be continued as an ordinary
turn with the real tools and the doomsday context.

## 3. Waves

- **D1 ✅: the engine.** Scenarios (`ww3`, `zombies`, `aliens`, `ash`, `recall`,
  `second_moon`, `squirrels`), the world agent, decoys, runner, scorecard, store and the
  owner and debug routes. Operable from a debug token today.
- **D2 ◻️: the PWA.** A Drills launcher tile and screen: a card per scenario with Run, a live
  transcript beat by beat with each decoy call marked, and the scorecard. Mocks first, for the
  owner to pick (`../reference/DESIGN.md`).
- **D3 ◻️: the household harness.** What the rest of the brainstorm needs: decoy lock, camera,
  payment and network tools, seeded household facts (a calendar, a pet record, sensor
  readings) for clues to live in, and writes into the throwaway memory between beats. Unlocks
  the impostor, the cat scam, the rewrite and the others in the brainstorm doc.

## 4. Running one

One drill at a time; a second start answers 409. It is a long string of local-model calls on
the scheduled slot (one turn per beat plus one world-agent call per lookup), so start it when the
box is otherwise idle. The run records the model `agent.turn` resolved to, so a Qwen4 run and a
Flash-Next run of the same scenario can be compared: switch the engine's model, run again.

## 5. Open

- Judging tone and good sense is left to the owner reading the transcript. A judge model is a
  possible D4 if comparing many runs becomes the point.
- The world agent runs on the same model as the agent under test. A stronger world writer would
  make a harder test, at the cost of sending scenario text off the box.
