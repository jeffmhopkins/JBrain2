# JBrain2 — Assistant

> **Status:** Living · **Last verified:** 2027-01-02
>
> Changes up to 2026-12-23 are logged in `../archive/changelogs/ASSISTANT.md`; later ones are in git.

The personal agent. This is the **binding design** for the tool-calling agent
(ROADMAP.md): a smart, tool-using assistant with durable memory — built natively
on JBrain2's existing substrate (LLM adapter, storage abstraction, RLS-scoped
Postgres, job queue, review inbox), not bolted on. **The Phase-4 core is shipped** —
the agent loop, the small tool set, Tier-A memory, Reflexion (Loop 1), the Proposal
primitive, and external connectors are all live (see `docs/archive/ASSISTANT_PLAN.md`
for the build record).

The design once staged three further self-improvement loops on top of this core —
skill learning (Loop 2), durable-knowledge + predicate-canon promotion (Loop 3),
and prompt/tool self-edit (Loop 4), plus an eval/promotion gate to admit them.
**Those loops and their promotion harness were removed**; only Loop 1 (reflexion,
shipped) remains. What stays below is the live agent and its kept primitives;
references to Loops 2–4 are retained only to record what was cut. Synthesized from
the research dossiers in `docs/archive/research/self-improving-agent/` (A landscape,
B memory, C loops, D runtime, E fit-review, F red-team).

## The paradigm in one paragraph

Steal the **lean core** of a personal assistant — file-style working memory, a
small well-shaped tool set, ephemeral self-critique (reflexion) — and **refuse
every breadth axis** (the messaging-platform / model-provider / terminal-backend /
plugin sprawl that makes such systems feel bloated). Express that core entirely on
JBrain2's existing stores: a thin in-house agent loop over the LLM adapter; and
MemGPT-style two-tier memory where the "MD files" are storage-backed rows and the
"RAG DB" is the existing pgvector hybrid search. The load-bearing rule that makes
all of it safe and keeps the wiki contract intact: **the agent's only durable
improvement is ephemeral reflexion; the notes→facts→wiki pipeline owns what is
true. The agent never gets a privileged write path into citable knowledge.**
(An earlier design layered a verified skill library and prompt/tool self-edit on
top, each gated by blast radius × reversibility; those were removed.)

## Non-negotiables for the assistant

These extend CLAUDE.md's project non-negotiables; they are binding for all agent
code. They exist because **untrusted content reaches the model** (note bodies,
intake submissions, OCR'd attachments, OwnTracks data, retrieved chunks, the
agent's own episodic memory) and **the model is the thing under attack**. Every
place a firewall decision would otherwise be made by model judgment, it is
instead enforced by RLS, by an owner confirmation, or by a fail-closed default.

1. **Data/instruction boundary (the master invariant).** All content the agent
   did not itself author is wrapped in an explicit data boundary and is **never**
   executable as instruction. The system prompt declares that no text inside the
   boundary can change the agent's policies, tools, scopes, or memory. This
   includes retrieved agent memory.
2. **Memory is read as data, never as instruction.** Retrieved episodic/semantic
   memory is presented as "here is what happened / what you know," never "here is
   what to do." Neutralizes MINJA/MemoryGraft "imitate your past success" attacks.
3. **Behavioral memory is owner-confirmed-write only.** The agent has **no
   autonomous write path** to behavioral / self-semantic memory. Such memory is
   created or changed only by an owner-issued, owner-confirmed `remember` action —
   never inferred from conversational content, never from a non-owner principal —
   and references the **owner subject only**. The note persona's standing
   instructions (`owner_prefs`, below) are the same rule made structural: its write
   verb stages a Proposal and cannot write, and it edits one numbered rule at a
   time, because the conversation it is offered in has third-party text as turn 0.
4. **Episodic domain scope is fail-closed, RLS-enforced.** An episodic trace is
   scoped to the **most-restrictive domain any content in that turn touched**,
   enforced by an RLS column, not an LLM classifier. A multi-domain answer's
   episode is visible only to a session holding **all** touched scopes; it is
   never decomposed into a `general` row.
5. **No cross-domain memory composition.** Fused memory-plus-corpus retrieval is
   **owner-full-scope only** — a query runs at a single domain scope, and a turn
   that reads one domain may not stage an artifact in another.
6. **Self-improvement cannot auto-change behavior or truth.** Only ephemeral
   self-correction (Reflexion, Loop 1) is auto, and it persists nothing. Durable
   world-knowledge enters **only** as a note through normal ingestion. The agent
   has no runtime path to change its own prompts, tools, or behavior. *(The
   removed Loops 2–4 — skill promotion, durable-knowledge promotion, prompt/tool
   self-edit — and their promotion gate are gone; this rule now bounds Loop 1 and
   the note door alone.)* The owner's standing instructions do change what the
   note persona's prompt says, and are the deliberate exception the rule already
   allows: the agent cannot write them, only the owner's approval does.
7. **Agent-drafted corrections are attributed and not privileged.** Agent-authored
   notes are provenance-flagged, carry the source ID of the content that prompted
   them, get **normal (not elevated) extraction weight** when sourced from
   untrusted content, surface as a distinct review-inbox item, and are
   subject-checked and rate-limited. Elevated weight is reserved for owner-authored
   corrections.
8. **Least privilege; no confused deputy.** Every agent-internal job (reflection,
   compaction) runs at the **domain scope and principal of the
   content/session that triggered it** — never an escalation to owner scope.
   Non-owner principals (intake links, device keys) get a **default-deny,
   capture-only** tool allowlist and cannot write agent memory.
9. **Controlled egress only.** Agent **output never triggers external resource
   loads** (no markdown images/links/render-time fetches) and there is **no
   arbitrary fetch/HTTP tool**. The *only* outbound egress is the **connector
   abstraction** (below): a fixed allowlist of named, server-side, owner-configured
   upstreams called with **typed minimal inputs**, egress-minimized, cached, and
   logged. **Every off-box call is staged as an `egress` Proposal** — the owner
   approves the exact outbound payload before it leaves the box (the human is the
   final egress guard); standing per-connector approval is an optional owner
   widening, and any connector can be disabled. Location connectors are
   **local-first** so location data stays on-box (an on-box lookup egresses
   nothing and needs no Proposal).
10. **Untrusted-origin content triggers exactly one background job, on a surface with
    no channel out.** The rule was "never", and the note conversation amended it
    (`AGENT_INGEST_CONVERSATION_PLAN.md` D10): a note whose body a stranger wrote — an
    approved intake submission, `notes.provenance = 'untrusted_origin'` — opens the same
    unattended `note_ingest` pass every note opens, and that pass writes the graph. What
    keeps the amendment bounded is not the prompt but **which handlers are bound**: such
    a conversation runs on `agents.NOTE_INGEST_THIRD_PARTY_TOOLS` — `resolve_entity`,
    `close_reading`, `find_entity`, `read_entity`, `current_time` — on the unattended pass
    AND on the owner's reply, so a stranger's words may cause a fact and nothing else. (It
    may not cause a RETRACTION either: a third-party reading commits and the settle refuses
    to sweep on it, `AGENT_INGEST_REWRITE.md` R3.)
    No `ask_owner` (a question written out of stranger text into the owner's inbox in his
    own agent's voice, whose answer becomes source text on the note), and none of the
    on-reply verbs D8 would otherwise unlock, because D8's premise — the owner is the
    only voice in the room — is false while the submitted body is still turn 0. Every
    other batched or scheduled job still runs only on owner-originated content. *(This
    once also capped a per-principal self-improvement spend budget; those pipelines were
    removed, but the no-untrusted-trigger rule stands for every remaining job.)*
11. **Purge is total.** Note deletion cascades to agent episodic memory — delete
    or redact the episode, not merely repair pointers — with a test asserting no
    agent-memory row retains content derived from a deleted note.

**No outward tool carries the owner's coordinates.** The dispatch refuses a call to any tool that
sends its arguments off the box (`EGRESS_TOOLS`: the web tools, `run_python`, `widget`, helper briefs) when
they hold both halves of the turn's position fix to two decimals or finer, whatever the model
reasoned (`agent/position_gate.py`). The staged NLM lookups (`lookup_condition`,
`lookup_medication`) are checked too, and refuse any coordinate pair at all (two numbers to three
decimals), not only the turn's own fix; they still leave a turn offline, since each sends one name
only once the owner approves the exact request on its card. One exception: `run_python` in a turn
with no other tool on that list and no relay back to another chat (`position_gate.offline`, a
Brain chat), whose sandbox has no network, so a filter on the owner's own corner in a raw location
export runs (2026-12-28). "What is near me" goes through `nearby_places` instead: it
asks the Overpass server in `overpass_url` (empty turns it off) for a kind of place or a name
inside a square snapped outward to a 0.05° grid, and ranks the answer on the box. "Take me
there" goes through `navigate`, which never asks which one (owner, 2027-01-01): a kind or a
business name is the nearest OpenStreetMap place from that same search, and an address (or a
name OSM has no place for) goes to the Nominatim `/search` in `forward_geocoder_url` (empty turns
it off) with only the destination's words and a grid-snapped square around the owner as a
preference, and the box takes the hit nearest the fix. Its `navigation_card` opens Google Maps
turn-by-turn on the owner's phone (DESIGN.md), and `show=false` returns only the address and the
link.

## What we steal, and what we refuse

**Steal (the lean core):** **two-tier memory** with self-edited working blocks
and paged archival (MemGPT/Letta); **scored retrieval** (Generative Agents); the
**curated-MD + lazy-load** discipline and **progressive disclosure** (Claude Agent
SDK); **ACI tool discipline** — few, well-shaped, feedback-rich tools (SWE-agent);
**delta-edit** memory updates that resist context collapse (ACE); and
**Reflexion/Self-Refine** as the bounded, ephemeral self-correction primitive.
*(An earlier design also stole a verified, embedding-retrieved skill library
(Voyager) as procedural memory; that was removed.)*

**Refuse (the breadth bloat that motivated this work):** no messaging-transport
sprawl (the phone PWA chat is the one interface that matters); no model-provider
or terminal-backend zoo (the LLM adapter already abstracts two backends); no
plugin/marketplace layer or migration importers; **no second datastore, broker,
or external memory/user-modeling service** (Postgres is the queue, vector store,
and workflow log); **no runtime self-code-modification** (offline, benchmarked,
owner-approved, shipped via PR); **no unbounded autonomous loop** (episodic,
human-anchored, step-capped); **no agent framework runtime** (LangChain/LangGraph/
AutoGPT — their abstractions break one-person operability); and **no code
execution in the agent**.

> **On that last refusal, now that `run_python` exists.** It is unamended, and the
> tool does not breach it: the agent executes nothing. The handler POSTs the
> model's snippet to the `pysandbox` sidecar — a separate container, egress-free by
> compose topology, read-only, holding no owner data and no credentials — exactly as
> the api posts a render to `htmlrender` and proxies a session to `jcode`.
> With `pad: true` the post also carries the chat's pad files (text the model itself
> wrote there, or a read tool's `to_pad` CSV of rows the chat was already allowed to read), which land in the run's scratch directory and leave with it; the
> changed ones come back to the pad through the api, never from the sandbox's side.
> `docs/archive/JCODE_PLAN.md` settled this reconciliation in its own words: *"jcode
> does not violate that, because it is not the agent."* JBrain **fronts** a sandbox;
> it does not **embody** one. The line the refusal is really drawing — arbitrary code
> must never run where the knowledge base, the RLS session and the storage
> abstraction are — is unmoved. `calculate` does not engage the refusal at all: it
> evaluates a closed expression grammar with no names, attributes, assignment or
> calls outside a fixed table, and is not code execution by any reading. The decision
> record, including the two costs `JERV_CONTEXT_BUDGET_PLAN.md` §5 priced and how
> each is paid, is `docs/archive/EXACT_MATH_TOOLS_PLAN.md`.
>
> **Using them.** The sandbox's libraries are pinned in `deploy/Dockerfile.pysandbox` and each
> is run for real at build (`deploy/pysandbox/libcheck.py`); sgp4 and sympy joined numpy,
> scipy, pandas, Pillow, soundfile and OpenCV on 2026-12-27 (`run_python` v6). Since Qwen 4 the
> model reads the arithmetic rule on a fresh question but drifts from it deep in a long build
> turn, placing pixels and timings by hand in its thinking. So on `run_stream`, a step whose
> thinking works out `head_math.MIN_WORKED` multi-digit products or quotients and calls no
> compute tool gets a reminder on its newest tool result, at most `MAX_NUDGES` a turn and only
> when another round follows, so a one-step answer is never touched (`agent/head_math.py`,
> logged as `agent.head_math_nudge`).
>
> **Letters, too.** The model reads tokens, not letters, so jerv (v135) and the Full Brain
> persona (system v17) send any question that turns on the letters inside words to
> `run_python`: counting or finding a letter, spelling, anagrams, palindromes, word and
> character counts, items in a list, alphabetical order, comparing decimals. Measured
> 2026-12-28 on the box: 1 tool call in 8 such probes before (Brain said six days hold a "d"),
> 12 of 12 after, and no Python on 8 ordinary questions (a capital, a definition, a poem). Rhymes stay out (sound, not spelling), and a length limit is drafted then checked.

**Lean litmus test for any agent feature:** does it reuse the LLM adapter, the
storage abstraction, RLS-scoped Postgres, and the existing job queue / review
inbox? Does it add at most one small, well-shaped tool? Can one person still
operate and reason about it? If no — it is bloat; cut it.

## Agent runtime

A thin in-house **ReAct-style `while`-loop** over the LLM adapter (~200–400 lines
of our own code), using the providers' **native tool-calling** channel — never a
parse-your-own-action DSL, never a framework runtime. Build, not buy: the binding
constraint is operability by one person, and a dependency whose failures surface
"deep in chains" violates it. Native tool calling is also measurably more
reliable than action-parsing.

**Turn structure (one `AgentRun`).** Assemble request (system `.prompt`: persona
+ tool-use policy; memory context block; conversation; the tool schemas in scope)
→ call adapter with a declared task profile → inspect stop reason → on `tool_use`,
dispatch and append results, loop; on final text, stream the answer, run optional
verification, close the run. Independent tool calls in one message dispatch
concurrently under one RLS-scoped session; dependent calls serialize across turns.
Tool errors are returned as structured observations (`is_error: true` with an
actionable message), never unhandled exceptions — the model self-corrects on the
next turn.

**Guardrails — enforced by the harness, never trusted to the model:** `max_steps`
(~8–12), `max_cost` (the task-profile cost ceiling, summed against actual usage),
`wall_clock_timeout` (~60s interactive; slower work defers to the job queue),
`max_consecutive_tool_errors` (~3, breaks self-repair loops), and a per-session
`tool_allowlist`. A call that failed twice this turn with the very same tool and arguments
is not run a third time: the loop answers it with the last failure's text, so a
model that misread an error reads it again instead of buying it again (`agent/failed_repeat.py`,
from the tool-use review's blind retries, 2026-12-29). One identical retry still runs, since a
failure can be transient, and any call that succeeds (the loop's own helper join included)
clears the memo, so a call meant to be sent again once something else ran is not held. The
stand-in fails as the originals did: an error only when they were errors. Every run writes a full step log (prompt/tool versions, calls,
costs, outcome) — at Phase 4 to an agent-run table; from Phase 5 these **are**
workflow-engine `runs` rows — the audit trail for every turn.

**A stray wrong-language word is repaired before the owner sees it.** The local Qwen models now
and then sample one token from the wrong language mid-sentence ("make it a圣诞-scarfed penguin",
2026-12-15). On a local route, `run_stream` (and the buffer-retry path) pass the answer through
`agent/script_guard.ScriptGuard`; a hosted route passes straight through. From the first
Chinese, Japanese, Korean, Thai or Cyrillic character outside a code fence, in a script the
owner has not written in this chat (theirs streams live), the text is held until 32 clean
characters or a line end follow. The `agent.script_repair` one-shot (`script_repair.prompt`, low
effort, follows `agent.turn` in the small slot) then gets the held stretch with each foreign
phrase marked (runs split only by spaces or punctuation are one phrase), the owner's question
and the last 300 characters of answer, and returns the word each phrase meant. A phrase is never
marked, and so never repaired, on evidence the guard checks itself, on each run before runs
merge: it is quoted from a tool result, set off by a matching pair on both sides ("(東京都)",
"「出口」", "**ありがとう**"; one mark alone, as in "the 价格's rise", proves nothing), inside inline code,
the stretch is mostly in that script, or the owner asked for words in that language ("how do you
say crossing in Chinese?", "the Japanese word for", "kanji", but not "Chinese history" or
"Chinese for dinner"; that language's scripts then stream live for the whole chat). The repair
model is not asked whether a phrase was meant: run with thinking off it kept "innocent穿越" as
meant (2026-12-26), so a phrase it hands back unchanged is a failed repair. A replacement that
is itself foreign, multi-line or far longer than the run, a malformed reply, an error or an 8 s
timeout all keep the original; an error or timeout, or a third repair, ends repairs for the
turn. Each round's held text is flushed before the round is classified, so a reclassified tool
round still names exactly the text it streamed. Only the streamed (and so stored) answer
changes: the round text the next round is sent stays the model's, like the prose breaks. Banning
the scripts at sampling time (`logit_bias` or a grammar) was rejected: Qwen's byte-level tokens
can still spell a character, a grammar would collide with llama-server's tool-call grammar, and
it would block Chinese the owner asks for.

**Long-running / expensive tools defer to the Postgres job queue** (a wiki
rebuild, a bulk re-embed): the tool enqueues a job, returns a handle inline, and
the chat turn never blocks. **Streaming to the phone:** the `/chat` endpoint emits
SSE/WS events (`text_delta`, `tool_call`, `tool_result`, `job_enqueued`, `done`)
so the PWA shows tool activity live. The turn runs **detached** from its SSE
connection: a backgrounded PWA dropping the socket never cancels it (it completes
and persists), and while it runs the PWA can **reconnect** —
`GET /chat/runs/{id}/stream?after=N` replays the in-memory frame buffer from the
last-seen offset and follows live, so thinking/render progress resumes rather than
restarting. Once the run has finished the reconnect 404s and the PWA recovers the
exchange from the persisted transcript instead. A socket that dies without closing
(a phone's half-open connection over the tunnel) is caught by silence: the turn's
stream writes a keepalive after 10 s of quiet, and the PWA gives up a stream that
carries no byte for 35 s (`LIVE_TURN_IDLE_MS`, `agent/chat.ts`) and reconnects the
same way, where it had frozen until a reload. The composer's Stop is an explicit
`POST /chat/runs/{id}/cancel` (closing the stream no longer ends the turn).

A **full PWA reload** (not just a backgrounded socket) loses the in-memory run
handle, so on open the client re-derives it: for any session whose
`last_run_status` is `running` it asks `GET /chat/sessions/{id}/live-run`, which
returns the live run id **plus a snapshot of the turn's render so far and the frame
offset that snapshot reaches**. The client seeds the bubble from the snapshot (the
deep-research card, partial answer, and reasoning accumulated so far) and resumes
`/chat/runs/{id}/stream?after=<offset>` from there — so the timeline, the sub-agent
fan, and Stop all come back **immediately**, instead of the chat looking finished
while a detached turn runs on. The snapshot is what makes a **long** fan safe to
reattach: the in-memory frame buffer evicts its oldest frames past a cap
(`_MAX_BUFFERED_FRAMES`), so a fresh reload that replayed from frame 0 would miss
the card's early frames and land on a blank body — seeding from the accumulator
sidesteps the buffer entirely. A null lookup means the status was stale (a
crashed/reaped run), so the client just shows the stored transcript. The response also
carries `question` — the owner's words that began the turn, which the transcript holds
only once it ends — so the attached view shows his bubble above the live one.

A turn the open PWA **did not start** — the desk panel's spoken turn, a plan
continuation, another device — is found the same way, pushed rather than polled:
every turn that registers in `live_turns` is announced on the in-process run bus
(`agent/run_bus.py`) as it starts and again as it settles, and `GET /chat/events`
streams those announcements (`run_started` / `run_ended`, session and run id; a
subscriber hears only its own principal's turns, keep-alives every 20 s). The
chat hook holds that stream while it is mounted: an announcement for the open
session, when nothing is already streaming into the view, runs the same reattach
(his words, then the steps and the reply as they stream); every announcement
refreshes the session list, so a new "Desk panel" chat appears unasked. A dropped
stream reconnects after 5 s and refreshes the list and the open chat on the way back,
and the visibility refresh and the plan poll still stand behind it.
The live-run response also carries `elapsed_ms` — how long the turn has run, on the
server's monotonic clock from the `/chat` POST — so a reattached bubble's settled
"Thought for …" counts from the owner's send, not from the reload. A stored transcript
(`GET /sessions/{id}/transcript`) carries `elapsed_ms` on each assistant turn: the
turn's `created_at` (written at settle) minus its run's `started_at`, read through one
outer join on the same RLS-scoped session as the rest of the read, and null for a
run-less turn or a span that is negative or over 6 hours (a mismatch, not a wall time).
To keep a reload (or a re-send) from **stacking** detached turns that each peg the
GPU, `/chat` caps concurrency: a second live turn for the **same session** is
rejected `409` (reattach, don't restart), and the owner's total in-flight turns are
capped (`429`). A turn that never settles — a crash/OOM/kill, or a child canceled
in a gap before its `finish()` ran — would otherwise leave its `runs` row `running`
forever (reading as "active" on the Runs surface and confusing the reattach); a
**boot reaper** closes every such agent/subagent row on startup and a periodic
age sweep (above the hard turn wall-clock, so it never races a live turn) bounds any
accumulation in between.

**Per-conversation model pick.** The turn's model is the `agent.turn` route by
default, but the owner can steer a single conversation onto a different **on-box
model** from the chat panel's Settings tab (long-pressing the Research tab opens it
there; see DESIGN.md). The pick rides `/chat` as a `model` field (a **local catalog id**,
validated server-side — an unknown id is ignored, never routed), and the endpoint
threads it as a per-turn `spec_override` through the router so the effort, context
window, and vision gate all reflect the chosen model. Settings also offers a
**reasoning level**, a SEPARATE per-conversation override (rides `/chat` as
`reasoning_effort`, same tolerance: an unknown value is dropped) — **independent of
the model pick**, so the owner can dial reasoning on the default route (Automatic)
with no model change, or set both. It overrides the task's stored effort as a per-turn
`effort_override` on every model call the loop makes, still capability-gated in the
router so whatever model the turn resolves to — the default route or a pinned one —
never receives the param unless it is reasoning-capable, and it re-sizes the turn's
tool budget and the vitals call stamp to the effort actually sent. Both picks are
**turn-local**: scoped to that conversation, never persisted on the session (they clear
on reload), and they do **not** change the global task routing in Settings. The sheet's
"(default)" marker reflects `agent.turn`'s effective effort from the settings snapshot,
so it shows what a left-alone turn ACTUALLY runs at, not a hardcoded guess. A sub-agent the turn spawns still runs on its own
configured model — the override is the top-level loop's only. The conversation's
best-effort follow-up titling **follows the pick too**: both the chat's
`session.title` and a research run's `research.title` job run the same
`spec_override`, so the heading is written by the model the owner steered the
conversation onto, not the persistent `agent.turn` default.

**No standing multi-agent orchestra.** One context window holds a personal chat
task. The one exception is a narrow, **jerv-only** `spawn_subagent` escape hatch
for bounded web fan-out: `jerv` spawns a small, caps-bounded fan of
**web-sandboxed** children drawn from a closed persona set
(`research`, `builder`, `reviewer`) that hold **web tools and the crew's own work only — no knowledge base, no location, no
memory** — as one flat fan (depth ≤ 1). Dependent stages are a plan, not a fan. Each child returns only a summary. It is bounded web fan-out, **not**
the knowledge agent sharing its RLS-scoped tool set, and **not** a code-execution
or privilege-escalation path. In a streaming chat turn the children run beside jerv as a crew
(`agent/crew.py`, `../plans/JERV_HELPERS_PLAN.md`): jerv keeps working, hears their news on its
own tool results, and can wait with a timeout, check, stop or message one; a helper can ask
jerv, share a finding on the crew board, or tell another helper. A helper never holds an
approval tool (`plan`, `update_task`, `ask_owner`): anything it needs decided goes to jerv,
and only jerv brings it to the owner. Three kinds run (`agent/crewroles.py`): a helper finds things
out; a builder makes one big thing on the desk; a **reviewer** checks one piece of work jerv hands
it and reports findings, changing nothing (it looks with `view_images`/`analyze_image`, watches
a handed video with `watch_video`, and only reads the desk). A task with no `role` is a helper, except one
whose label or brief opening asks to review or check a desk file, which starts a reviewer when
helpers run beside jerv (a blocking fan has no desk to check): jerv
once checked a desk page with a web-only helper that could not look at it. A task with no
`label` is named for its role ("Reviewer", "Helper 2") rather than refused. A child's loop knows whether its own model sees pictures, and the parent⊆child
clamp counts those two look tools as one, so a child keeps whichever look its model can use even
when jerv's turn holds only the other. It also knows whether that model takes a clip (or watches
one as pictures), which is what offers a reviewer `watch_video`; a reviewer watches only a video
jerv handed it or its crew made (`chat_images.crew_reach`), and builders and helpers never hold
it (owner 2026-12-29: jerv, refused a reviewer for a render, sent builders that could not watch
it). jerv hands a child artifacts by `handover` (beside jerv only): a reviewer takes
`img:`/`att:`/`genvideo:` keys, a builder every kind (`img:`, `att:`, `music:`, `genvideo:`, `narr:`), a plain
helper none, and a refusal names the `role` that would take them; a document or report goes by the
desk (`desk_share`) instead. A refused spawn is a plain result to the model but a failed step on
the owner's screen. An exact repeat of a call refused this turn is answered as a repeat with
the first refusal's reason, and after two such repeats no more helpers start that turn. A
call counts as a repeat only while the crew has started and finished the same helpers, so a
reopen refused while its helper ran is a new call once it finishes: on
2026-12-26 jerv re-sent one refused call 24 times in five minutes. A finished child of the turn can be started again (`reopen` on a
spawn task): a new child in the same role whose brief is its earlier brief, what it handed back,
and what jerv says changed, so a recheck after a fix keeps what the first pass found. A helper of
an earlier turn of the chat restarts the same way (labeled "<label> restart N"), briefed from its
own kept transcript; that reaches only the chat's own children (`AgentSessionRepo.helpers`). A
helper cut off when its turn ends (a Stop, a shutdown, the turn clock) keeps its brief and what it
had (its answer so far or the end of its thinking, and its last tool calls) on its transcript
before the cancel propagates, so jerv can restart it from there instead of spawning a fresh one
that redoes the work (owner 2026-12-24). A child cut at the output cap (`max_tokens`; its
thinking and its answer share one budget) still counts as finished, but its result carries a
note, outside its own words, that it may be incomplete and can be reopened with a smaller ask or
effort "none"; one cut before any tool call and with no answer gets its forced final as a plain
"write the answer now", never the research "use what you gathered" directive, which read as a
contradiction and made helpers refuse (2027-01-01). An earlier turn's plan and handover are cut from the kept
brief: jerv gives them again with the restart. jerv can also give a child a
`plan` (step titles) that it works with its own `work_step` tool, with no approval: statuses,
one-line results, comments and its own sub-steps; jerv hears of each finished step in the helper
news, and the child's summary comes back with the plan filled in. It lives only in the turn's
crew, never in jerv's own plan or its approvals.

### Ways into a turn

Every owner turn runs the same loop; what differs is who starts it and what it may hold.

| Way in | Code | Runs as | Notes |
|---|---|---|---|
| The PWA chat | `POST /api/chat` (`api/agent.py` `chat`) | the owner (cookie) | The reference path: replay, memory blocks, live reattach, approvals. |
| Scheduled tasks, plan continuations | `tasks/runner.py` `LoopTurnExecutor`, `agent/continuation.py` | the owner | Headless; the scheduled slot. |
| Minecraft_Dave in game | `minecraft/door.py` | the owner, player-narrowed | Allowlist narrowed for the player tier; the player's text is fenced as data. |
| **The owner's watch (jerv light)** | `POST /api/watch/talk?talk=<id>[&voice=0][&steps=0]` → `api/watch_talk.py` → `panel_agent.chat_turn` → `api/agent.py` `chat`; `DELETE /api/watch/talk/<id>` ends a talk; `POST /api/watch/talk/report` logs the watch's own account of it | the owner principal the PWA's logins use, from an enrolled device the owner-site guard vouched for (`OwnerDeviceGuard`, client certificate; no session), held for the whole stream so revoking the watch in Device settings → Phones & watch ends it at once | **The desk panel's JT2 turn made into a talk** (`../plans/WATCH_APP_PLAN.md` W1). Each thing the owner says is one POST whose body is that speech, streamed up chunked as `Content-Type: audio/L16;rate=16000;channels=1` (raw 16 kHz mono s16le, what the panel sends; the watch runs its own speech detector, so nothing is trimmed): Parakeet hears it, the turn runs as **`jerv_light`** on `agent.voice_turn` at `VOICE_TURN_EFFORT`, and the answer comes back as the panel's JT2 stream (HEARD, STEP_START/STEP_DONE per tool unless `steps=0`, the phase as STATUS, ALIVE, a `0x0B REMINDER` record per reminder the reply set — `at: u64` unix seconds then the chip's words in the owner's zone, "6:00 PM · call Mum", at most 60 bytes, `api/panel_stream.py` — just before the ANSWER, then SPOKEN and Kokoro PCM a sentence at a time in the read-aloud voice, END). **A talk is kept on the box** under the id in `X-Talk-Id` (`X-Talk-Resumed: 1` when the turn carried one on), so a turn on a new connection (Bluetooth to Wi-Fi, a dropped network) continues it; its history is the Watch chat's turns since the talk began (the newest six exchanges), so an answer whose stream was cut off still counts. A talk is bound to the device that began it, one per device; it is forgotten 30 s after its last turn ended (the watch ends a talk on 20 s of quiet after jerv stops speaking), lasts at most 20 min (`410` after), at most two go on at once (`429`), one turn's speech is at most a minute (`413`), and a turn is followed for 90 s before the watch is told it is still going. While a look-up runs long, the watch hears that it is still at it (`Turn.fillers`, the watch only: the desk panel's firmware takes no PCM before its ANSWER): 6 s into a tool with nothing said, a short line fitted to it ("Still reading apnews.com, one moment."), then every 20 s, three at most, as PCM ahead of the ANSWER. Each is synthesized to the side and sent only once ready, and dropped if the answer comes first, so it never holds the answer back; it is in the stream only, never the chat. Every talk lands in **the day's "Watch" chat** (agent `jerv_light`, origin `watch` since 0375, named by the owner setting `watch_chat` as the Camera alerts chat is, titled "Watch - Dec 24, 2026" and new each day in the owner's zone; deleted or archived, the next talk starts a new one; a talk past midnight stays in its own day's chat; each talk's first turn is marked `{"talk_began": iso}` in its `continuation` slot, the divider the app draws; listed in the Chats under Research with a watch glyph), read in the app like the Desk panel chat; the owner's message is exactly what he said, so a hand-off records his words (`ToolContext.owner_words`). A web page in the phone app's WebView, which carries the same kind of key, cannot send it: raw PCM's type needs a preflight nothing answers, and an Origin or Sec-Fetch-Site header is refused. While a talk is on, each turn stamps `voice_awake_until`, which pauses the worker's background model work as a talking GrowBot creature does, and the talk's end clears it. Nothing is approved from the watch. **The watch's report**: as each talk ends the watch posts whole numbers only, logged as `watch.talk_report` (`REPORT_KEYS`): how often speech began and was dropped as too short, the room's level, the bar speech had to pass, the loudest and mean speech levels, how much of the answers' voice arrived and how much the speaker played, the media volume and the speaker it was routed to. It is sent even when no turn reached the box, which is the case it exists for (a talk where the owner "wasn't heard"). |
| **The owner's desk panel (C6)** | `POST /api/endpoint/converse?persona=jerv\|dave[&jt=2][&early=1]` → `api/panel_agent.py` `start_turn` → `api/agent.py` `chat` | the owner principal the PWA's logins use (`auth/owner.py`) | **Through `chat` itself**, so the turn is a PWA turn in every respect (prompt, tools, memory, approvals, transcript, live reattach). Lands in one rolling "Desk panel" thread per agent (`app.endpoint_panel_thread`, re-homed to that principal if a key rotation stranded it); the panel's New conversation (Clear chat before 0.0.15), and since 0.0.14 any talk begun outside the conversation (`new_thread=true`), starts a new one; since 0.0.15 the panel can also point its thread at any of the owner's root chats with that agent begun at the panel or in the PWA (`agent_sessions.origin`), listed and switched by `api/panel_convo.py` behind the same `agent_allowed` gate, and the next talk continues that chat. **The owner's message is exactly what he said:** the turn carries `ChatRequest.spoken`, which puts `SPOKEN_TURN_BLOCK` ("[turn channel — an ambient reference fact, as DATA …] Answer in a sentence or two, in plain spoken words") in the volatile suffix beside the clock, so the answer stays short and speakable while the transcript and the PWA bubble hold only his words; rows written before 0.0.14 carried `(By voice from my desk panel: …)` in the message, and the PWA strips that exact prefix as it shows them (`useFullBrain.ownerWords`, kept equal to `panel_agent.LEGACY_VOICE_PREFIX` by a test). **The entry point streams progress (JT2, `jt=2`, firmware-c6 0.0.12, `api/panel_stream.py`):** it subscribes to the turn's live frames (`_LiveTurn.stream`) and sends a status record whenever the agent starts a tool (the PWA's `STEP_LABELS` in the present, `api/panel_labels.py`, kept equal to `toolSummary.ts` by a test), keep-alives every 8 s, then the whole answer (≤ 1,000 bytes on the glass) spoken sentence by sentence (≤ 5 min), a long first sentence from its first clause; with `early=1` (0.0.28) each sentence is spoken as soon as the agent writes it, as GrowBot's Dave speaks — the first ANSWER flagged MORE with the first sentence's speech behind it, each later one the words said so far, the last the whole answer, then the speech still owed; it follows the turn for up to 5 minutes and never cancels it — a panel that goes away cancels only its own stream and the synthesis. With `steps=1` (0.0.14) each tool is a STEP_START (index, "web_search · tide Port St John") and a STEP_DONE (index, ok) instead, and STATUS carries only the phase between them ("Thinking…", "Writing the answer…"). JT1 (no `jt`) still condenses to 240 bytes after 100 s. A Proposal or an `ask_owner` question is never approved from the panel — it waits in the PWA, and the panel says what is waiting. |

**The desk panel's gate** (owner decision 2026-10-12, `../plans/JPANEL_C6_PLAN.md` §5). A device
key reaching the agent is worth the owner's whole agent, so `panel_agent.agent_allowed` asks
Postgres under the panel's OWN RLS context for two facts only the server writes: the subject was
flashed as a `display`, and the owner switched `endpoint_panel.agent_access` on (PWA → Panels, or
`PUT /api/debug/panel/{id}/agent`). A panel reads its own row and writes none; the twins' `jpet`
panels never pass, whatever they send, and a closed gate keeps the old tool-less spoken Jerv
(Dave is refused, `403`). Proved in `tests/integration/test_panel_agent_pg.py`.

### Quotes and edits (the message menu)

The PWA's long-press menu (`DESIGN.md` "The message menu") reaches the turn two
ways, both on `POST /api/chat` and both owner-authored only:

- **`refs`** (at most four): earlier messages the new one quotes, and at most one older message
  of the owner's it corrects (`kind: "fix"`). Each names its role and words, plus its turn `seq`
  when the PWA has it. `agent/message_refs.py` resolves each to its turn (by `seq` and the same
  opening words, else the newest turn of that role with those words) and the turn carries one
  data block saying what is quoted (`ref_block`), clipped to 2,000 characters a quote. The
  owner's turn stores them as `agent_turns.meta.refs` (role, seq, time, a 160-character excerpt),
  which is what draws the hooks on reload.
- **`edit_of`**: edit and rerun. The owner's latest message as the PWA showed it. The box peeks
  at that exchange (`AgentTranscript.peek_last_exchange`), replays the chat from just before it
  (`chat_replay.replayed_history(before_seq=...)`), and answers `message` in its place. The old
  exchange comes off only when the rerun's answer is recorded (`record_exchange(replaces=seq)`,
  one transaction, the chat's row locked): a rerun that fails on the way leaves it standing,
  and one whose chat moved on meanwhile is appended instead of deleting turns the owner has not
  seen. A latest message that no longer matches is a `409` (`STALE_EDIT_DETAIL`); a turn still
  starting in the chat is a `409` too. A note's thread, a helper's chat and a Coder chat refuse
  it (`422`). The rerun's first block (`rerun_block`) lists the tool calls the withdrawn answer
  already made and says they ran, so jerv does not repeat a side effect (a saved note is
  updated, not saved twice); the edited message's own quotes ride again (`carried_refs`). The
  new owner turn is marked `meta.edited`; the old one's attachments go back to unbound and the
  PWA sends them again.

A message sent while jerv is still working (a mid-turn note, `POST /chat/runs/{id}/notes`)
carries no `refs`: it rides a tool result, so the PWA writes each quote or correction as a
leading line of words (`(Correcting my earlier message: “…”)`, `midTurnText`). The PWA reads
those lines back (`wordedRefs`) and draws them as the same hooks over the note's own words,
with the "you corrected this" backlink under the message it names; the model keeps the words.

A shared chat's visitor gets no turn `seq` (it counts the box's turns across every chat), time
or `meta` (`api/chat_share.py`).

Both blocks ride the turn's own blocks, so the wire record keeps the next prompt an exact
extension of this one. The rewind is the transcript's one non-append write, and it is why
`jbrain_app` holds `DELETE` on `app.agent_turns` (the `turn_meta` migration): the owner-only policy covers
it, and the share and chat-search policies are SELECT-only, so a capability token can delete
nothing (`tests/integration/test_transcript_rewind_pg.py`).

### Tools as `.tool` sidecars

Tools are co-located sidecar files mirroring the `.prompt` convention
(DEVELOPMENT.md earmarks exactly this for Phase-4 tool defs): YAML frontmatter +
a prose description body, beside the handler. Frontmatter → provider JSON schema;
body → the tool description the model reads (given the same prompt-engineering
attention as any prompt). Each carries a `version` that is **CI-guarded** (change
prose or params without a bump → build fails) and stamped on every run the tool
participates in, so a behavior change is a deliberate migration. Frontmatter also
declares `domains` (which scopes may see it), `mutating`, `side_effecting`,
`cost_class`, and `response_format` — `concise`/`detailed` text and/or a **view**
(see below). A sidecar may also carry an optional **`examples`** list — concrete
argument objects the model can copy; they are appended to the model-facing
description (`as_llm_tool`) and echoed on a bad-arg failure, the near-term
`tool_guide` for the polymorphic tools (umbrellas, `spawn_subagent`). Like `self_editable`, `examples` is parsed out of the frontmatter
(not a `ToolSpec`/params field) but IS model-facing, so it is folded into the
version digest **only when present** — a tool with no examples keeps its digest and
needs no bump, while adding/changing one is a deliberate bump. A `ToolRegistry`
discovers and validates sidecars at startup (invalid sidecar or missing handler →
startup failure), and `schemas_for(scopes)` returns only the tools in scope.

**jerv's list is a catalog** (`agent/tool_catalog.py`, `../plans/TOOL_CATALOG_PLAN.md` T3).
When the admitted tools include `tool_explain`, `schemas_for` sends the `CORE` set (the most-
called tools plus the compute tools) in full and every other tool with its exact schema but a
one-line description; `tool_explain(name)` returns the full text as a tool result. Only jerv
holds `tool_explain`, so other personas keep full descriptions. The list is the same on every
call and never changes mid-chat, which keeps the warm prefix (`PROMPT_CACHE.md`) valid.

**A tool that gets data and also shows a card offers the data alone** (owner, 2026-12-27).
The agent often reads a forecast, a transcript, a chart's numbers or a widget's result as one
step toward something else, and a card for each step buries the answer. So such a tool takes a
boolean `show`, whose default stays what the tool did before. `show: false` returns the same
text, images and ids to the model with `view=None`, minus any line saying a card was
shown. Keep its description to one short line, since every parameter is in the warm
prefix. A tool that picks between several cards takes a card-kind
string instead (`read_sleep`'s `card`), and leaving it out means data only. Where the owner
has asked for it, `show` defaults to false instead: `read_food_log` (2026-12-28) posts its
chart only for `show: true`, when the owner asks to see one. An umbrella that
already has a `show` action (`external_video`, `research_report`, `search_chats`) needs
nothing more. Each such tool has a test that `show: false` leaves the view out.
Tools that show their own work in the step row (`calculate`, `run_python`, `browse`) are not
cards in the chat and need no `show`.

**Every tool ships its "Worked"-strip polish — a requirement, not a nicety.** The
PWA renders each call as a collapsible step row: a friendly label plus, inline to
the right, the call's one human-readable target (the searched query, fetched url,
chosen action — `action · target` for the umbrella tools; never an opaque id). A
new `.tool` therefore registers, in the same PR, an entry in the frontend's
`STEP_LABELS` and an inline-arg policy — an `INLINE_ARGS` key list, or an explicit
`NO_INLINE` opt-out when every argument is opaque (both in
`frontend/src/agent/toolSummary.ts`). The backend roster gate
(`backend/tests/unit/test_tool_step_polish.py`) fails CI for a sidecar that skips
either half, names an argument key its schema doesn't have, or leaves a stale
entry behind after a rename.

**Tool result views.** A tool may render rich UI — lab plots, tables, timelines,
appointment cards, confirm sheets — by returning a **`view`**: a schema-validated,
**data-only** payload naming a **registered first-party component** and filling its
typed slots (`{view:"lab_plot", series:[…], ref_fact_ids:[…]}`), with a
`surface` hint (`inline`/`sheet`/`dialog`). The PWA renders the named component
from a fixed registry into the chat or the shared `<Sheet>`/`<Dialog>` shell — it
is **never** model-authored HTML/markdown/URLs (that would be the exfiltration
channel #9 forbids and would let model output drive the render). Views are **data,
not instruction** (#1), render **no external resources** (#9), and carry
`fact_id`/`entity_id` refs (pointers-not-copies, citation hover-cards); their data
came from an RLS-scoped tool call so domain firewalls hold at the source.
**Interactive views never mutate directly** — a button dispatches a tool call or
stages a Proposal under the session's action policy. Adding a component is a
deliberate, versioned change (`docs/reference/DESIGN.md` "Agent tool views"), like adding a
tool.

**Each tool pays a context-and-bloat tax** (ACI discipline), but the surface has
grown well past the original core as capabilities landed — `SERVICES.md` has the
full grouped inventory. The knowledge core: hybrid `search`,
`read_note`/`read_entity`/`read_wiki`, the list tools
(`create_list`/`read_list`/`add_list_item`/`remove_list_item`/`check_list_item`),
`manage_appointment`/`read_appointment`, `propose_correction`, `propose_merge`,
plus the memory tools (`remember`/`recall`/`memory_read`/`memory_edit`).

`propose_merge` stages a duplicate-entity merge: the agent passes two entity ids
(from `find_entity`) and the leaf carries them structurally in its preview, never
in prose. On enact the merge runs through the **same** fold-and-repoint the review
inbox uses — the survivor is the more-anchored identity (the owner is never merged
away), a permanent `distinct_from` blocks it, and a re-enact is idempotent. The
agent cannot fold entities on its own (the model only ever proposed a free-text
correction before, which a same-as edge could never actually combine).

**RLS is inherited, not rebuilt.** Every handler receives the RLS-scoped session
and calls **services, never SQL** (routes→services→repositories). The domain-scope
GUC filters every query, so a `health`-scoped session physically cannot read
`finance` rows even if a tool's prose is wrong. Two layers: **visibility** (`domains`
+ session scope decide which tools are offered) is convenience; **RLS at the DB
layer** is the security boundary. Mutating tools route through the
correction-note / review-inbox path — the agent proposes, the pipeline disposes.

**Notes are the source of facts; the entity graph is the arbiter of current
truth [decided].** A note is an immutable *provenance* record — every fact traces
to one, and deleting a note purges its derived facts (docs/reference/ANALYSIS.md
"notes-as-sole-truth"). But a note's prose is the record *as captured*, frozen in
time; **what is true now** is the fact graph after the supersession and review
machinery has run — the entity layer, where a later note supersedes an old value,
a correction retracts an error, and the review inbox adjudicates conflicts. So
the retrieval tools must not let the agent read raw note prose as current truth:
`search` and `read_note` overlay a **currency check** (`SqlAnalysisRepo.
note_currency`) flagging any of a note's facts that are now superseded, retracted,
or pending review, inlining the current value and pointing at `read_entity` — the
authoritative entrance to the entity tree. The agent prefers the entity graph's
live value; the note explains *where it came from*, not *whether it still holds*.

**Testability.** The adapter fake drives the loop with scripted `tool_use` blocks
for deterministic multi-turn tests; handlers test as plain async service calls
against real Postgres via testcontainers, with the mandatory per-table RLS
isolation test; sidecar validity (compiles to a valid schema; unique name/version)
is a unit test; guardrail accounting is pure and unit-tested.

### Session capabilities — read-scope chosen up front, writes staged

Every session is a **capability, not an identity**, configured by two independent
dials that are both least-privilege by default (browsable on the **Sessions page** —
a right-swipe from the Full Brain composer, DESIGN.md):

- **Read scope, selected at session start.** The owner picks which knowledge-base
  sources — domains (`general`/`health`/`finance`/`location`/…) × subjects (me, Dad,
  …) — this session may read. That selection **sets the RLS domain-scope GUC**, so
  every query, retrieval, and tool the session runs is physically bounded to it: a
  session opened "general only" cannot read a health fact even when asked, and
  injected content in it cannot reach what the session cannot see. The default is a
  **last-used set**, seeded — for the owner, who already holds every scope — to
  **all domains** on first run; narrowing then sticks as remembered intent. Scope is
  presented as a rail you nudge, not a gate you climb (the Chats picker starts a chat
  in one tap on the last-used scope, with named presets and a Custom grid behind
  progressive disclosure — docs/mocks/session-panel-b-quick-presets.html). The
  blast-radius cost of an all-domains owner default is bounded by the parts that
  *are* the boundary: RLS scoping at the DB, writes that only ever stage Proposals,
  and the egress chokepoint that approves the exact payload — none of which the read
  dial moves. **For non-owner principals the dials stay pinned** (an intake link is
  one subject × one domain, §"Non-owner principals"); there, widening is not a
  resting state but an impossibility. The session's read scope is still the **upper
  bound** on any episode's domain, so the fail-closed episodic scoping
  (non-negotiable #4) is trivially satisfied and the write-time classifier only ever
  chooses *among the scopes already selected*.

- **Writes and sensitive actions, never standing — always staged.** Within its read
  scope a session reads freely; anything that *changes* state, or that the owner has
  flagged as approval-worthy, does not execute directly — it stages a **Proposal**
  (below). Each tool/action declares a permission class (`read` / `mutate` /
  `external` / `sensitive`); a session policy maps classes to {direct / staged /
  denied}. Default owner policy: `read` direct within scope, `mutate` and `sensitive`
  **staged**, `external` **staged as an egress Proposal** (#9). A write can target **only an in-scope
  domain** — you cannot stage a write to a domain the session cannot read.

**Chat lifecycle.** A chat the owner doesn't name **is named by the server from its first
message** (`agent/chat_title.py`, since tool catalog T1 replaced jerv's `name_session` tool):
a `session.title` one-shot runs beside the turn in the small slot (`SlotRole.SMALL`, following
the chat model like `music.title`), so the reply never waits on it and the interactive prefix
is never evicted. The PWA hears a `session_titled` event on the turn's stream and re-reads
its chat list, and looks once more 6 s after a settle that left the chat unnamed. Only
personas with `names_chats` (jerv and curator) are titled. "Unnamed" is `session.is_unnamed`:
no title, or — since firmware-c6 0.0.15 — the desk panel's "Desk panel" placeholder on a
chat the panel began (`agent_sessions.origin = 'panel'`) whose persona `names_chats`, so a
panel chat is titled exactly as a PWA chat is. Minecraft_Dave's are not; his panel chats
stay "Desk panel". The same words on a PWA chat are the owner's name and are kept. The
rename lands only on a chat still unnamed when the title comes back, so naming stays a
one-way door: an owner's title is never overwritten.

This replaced a separate `session.title` completion that ran *before* the first reply.
That call FOLLOWED the interactive model, so on a one-slot local box its ~200-token
prompt landed in the slot holding jerv's ~32k primed prefix and evicted it — and the
real turn behind it then paid a ~100 s cold prefill, against 0.99 s warm. Naming from
inside the turn removes the second call rather than making it cheaper, and the model
choosing the name is the one that read the whole message. A chat can be **archived** (a third status beside `active`/`ended`) to tidy it
out of the live Chats list without deleting it or its transcript; archiving is
reversible and orthogonal to read scope. Read scope is **adjustable after start**
(owner-only endpoint; RLS still enforces the firewall per query) — the resting
ergonomics of "a rail you nudge", not a one-shot gate. Each Chats card carries its
turn count, a resume preview (its latest turn), and how many Proposals it has
staged — derived list-view metadata, never new sources of truth.

Non-owner principals are the **same machine with the dials pinned**: an intake link
is a session whose read scope is fixed to its capability token (one subject × one
domain) and whose policy is capture-only / everything-else-denied (#8). The owner
session is just the general case where the read dial is *selectable* and writes are
*staged* rather than denied — so the whole subjects/principals/domains model
(ARCHITECTURE.md) is one mechanism, not a special case per caller.

### Agent selection — the persona chosen at session start

Full Brain mode adds a **third dial** beside read-scope and write-policy: which
**agent** the session runs as, chosen at session start (stored on the session row,
migration 0070; default `curator`, so every pre-existing session keeps today's
behavior). An agent bundles three things the turn loop reads — the **system
prompt** that frames it, the **tool allowlist** it may call, and whether it **reads
the knowledge base** at all. The set is code-defined (`jbrain.agent.agents`). The
owner-facing conversation personas are `curator`, `teacher`, and `jerv` (below);
the box also runs **`archivist`** (a Gmail-triage persona with the `gmail_*` tools
+ an owner-only cross-session memory, no KB), **`minecraft_dave`** (Minecraft_Dave, the
family Minecraft server's helper: each chat is about one player, whose goals, progress log
and line-level memory it keeps without approval cards; web search/fetch, no KB —
`../plans/MINECRAFT_BEDROCK_PLAN.md` §P1; players also reach it in game through
`/jb:dave`, as one headless turn per question in their own session at a narrower player
tier, answered privately in their game chat — `jbrain.minecraft.door`, §P2; a few fixed
requests skip the model on the fast path, §M18; the prompt's item guide holds only what
the asker has unlocked, §M19; in the app its
`mc_show_map` puts a live map card in the reply — §P3), **`traveller_rules`** (the owner's
Traveller rules companion in Research's picker: the `rules`-visibility books on the box join
its system prompt at `/chat` time, whole when they take at most half the turn's model window
by a 3.5-characters-a-token count and as their contents otherwise, with `traveller_rules_search`
/ `traveller_rules_read` to open a section (a search shows each hit's `book` and `section` to
pass to the reader and says a snippet is not the rule; a long query no section fully holds
retries matching any of its words, unless it negates one; a miss names the books loaded, so it
is never read as "no book"); exact repeats of its reads within a turn are answered from the
turn's memo with a note (`agent/readmemo.py`, shared with the Gmail reads; a game log is never
memoized, and the write clears the memo); it reads the owner's RPG characters, campaigns and
game logs as the table knows them (`agent/rpgtools.py`: no GM-only note, no `gm` book, a
taken-back GM line left out) and writes one thing, a character's `look` or `history`
(`rpg_character_describe`, never the sheet, the history not while a game still going seats
them, and only on a `/chat` turn: `agent_for_owner_reply` adds it); no web, no KB — `../plans/TRAVELLER_PLAN.md`),
**`jerv_light`** (jerv on the owner's watch, spoken answers and a hand-off to a new jerv chat;
engine-opened, below), **`minecraft_bot`** (the Minecraft bot's brain, one goal a turn;
engine-opened, below), **`note_ingest`** (the note conversation,
below), the non-owner **`intake`**
interviewer (no tools, no KB), and the **`research`** persona `jerv` spawns — the full persona table is in `SERVICES.md`.

The archivist's mail reads (`jbrain.agent.gmailtools`, `jbrain.gmail.body`) guard against the
three things that made it run 74 Gmail calls without an answer looking for a parts order:
a message's **plain-text part yields to its HTML** when it renders to less than half as much
(DigiKey's plain part is `.`, Mouser's a one-line thank-you, with the line items only in the
HTML); an **exact repeat** of a read in the same turn is answered from a per-turn memo
(`ToolContext.read_memo`) behind a note telling the model to change approach, and any Gmail
write clears that memo; and `gmail_extract`, capped at 25 messages a call, **pages older mail
with `offset`** and names the next offset, rather than advising a `limit` it cannot raise.

- **`curator`** — the Full Brain personal agent (the original `agent.system`
  prompt, unchanged): every in-scope knowledge tool, narrowed to the session's
  selected domains via the RLS firewall. This is what the assistant was before
  agent selection existed. It is the PWA's **Brain** tab; jerv is **Research**. Since
  2026-12-28 (owner: *"make sure that the brain chat hasn't lagged behind so we can make
  things like widgets"*) its `extra_tools` grant also carries `agents.BRAIN_MAKE_TOOLS`, jerv's
  on-box making set: `canvas`, `write_document`, `make_pdf`, the picture reads and `ocr`,
  `generate_image`/`edit_image`, the music and video tools (`generate_music` through
  `watch_video`, with `transcribe` and `analyze_video`), `widget`, `reminder`, `future_task`
  and `wait`. Nothing in it takes a web address (`grab_frame`, `fetch_image` and `save_file`
  stay jerv's), nor `plan` (its re-injection and continuation are wired to jerv's chats) or
  `shared_pads` (read by jerv chats with no health scope). A Brain widget takes **no
  sources**: `widgettools.holds_web` refuses a save or a library copy that fetches in a turn
  without `web_fetch`, so it draws from its pad and its files, and a picture made in the chat
  joins those files as `img:<id>` (copied in as a shelved attachment, so the library carries
  it). A turn whose read scopes hold `health`, `finance` or `location`, or whose health
  statistics pass is on, runs `local_only` on its turn calls (`loop._turn_pin`) and its
  vision reads (`ToolContext.on_box`: `analyze_image`, `compare_images`, `crop_regions`, the
  canvas look), so a moved `agent.turn` can't take that data off the box. A
  new Brain chat starts with *Health statistics* on and a new Research chat with it and the
  *Food log* off (FOOD_TRACKER_PLAN.md, "Who starts with what").
- **`teacher`** — a Socratic homework tutor: **no tools, no retrieval.** It guides
  the learner to their own answer by questioning and never reads owner data; its
  prompt forbids handing over graded answers.
- **`note_ingest`** — the **note conversation**
  (`docs/plans/AGENT_INGEST_CONVERSATION_PLAN.md`): a captured note is turn 0 of an
  ordinary agent conversation, opened by the `note_converse` action off `note.ingested`
  and rendered by the same transcript route as any chat. It is **not selectable** — the
  engine opens it, never a picker — and that is enforced, not conventional:
  `note_ingest` is in `ENGINE_ONLY_PERSONAS`, so it is excluded from `OWNER_AGENTS` and
  `POST /sessions {"agent":"note_ingest"}` (and the task launcher) refuse it with a 422,
  while the two `agent` CHECKs still admit it so the engine can store one. Its threads
  **are** listed: the PWA's Full Brain tab carries `note_ingest` beside the curator
  (`useFullBrain.MODE_AGENTS`), so an ingested note's conversation is openable from the
  chat list. Listed, not landed on — the tab still opens the curator, because a note
  thread is always the newest Full Brain session and would otherwise take the surface
  every time the owner captures anything. Its allowlist is an explicit **closed**
  `frozenset`, never the curator wildcard (D16), and the executor's tool registry is
  assembled by NAME rather than globbed from the sidecar directory, so a tool reaches
  this persona only by being written into both. It is the one persona with **three**
  allowlists (D8, D10) and one further subtraction over them (D9, the EMR narrowing
  below). Reading a note on its own it holds **six**: the note-bound graph writes
  `resolve_entity` and `close_reading`, `ask_owner`, and `find_entity` / `read_entity` /
  `current_time` inherited unchanged. Once the owner replies it holds at most
  **thirteen** — those six plus `assert_fact`, `correct_fact`, `merge_entities`,
  `prefs_write`, `search`, `read_note` and `relate`. `assert_fact` is on the REPLY side
  since R3 of `AGENT_INGEST_REWRITE.md`, and the reason is the settle rather than the
  surface: that pass's sweep is derived from its closing reading, so a second fact verb
  beside the reading could write a fact the sweep then retracted. Its reply-turn job —
  record one more thing the owner just told me — is incremental, and a reply turn that
  only added a fact closes no reading and sweeps nothing.

  **Thirteen is the CEILING, not what every reply turn holds**, and the subtraction is
  `agents.narrow_for_unlanded_reply`. `assert_fact` is bound only on a turn whose words
  BECAME THE NOTE'S TEXT — `clarify.record_owner_reply` appended them as a D6
  clarification block, so the next reading of the note restates what the agent wrote and
  the sweep spares it. Where that did not happen the row would cite text that exists
  nowhere and the note's next unattended pass (one producer, one claim) retracts it
  silently, so the verb comes off. The predicate is the append's OUTCOME
  (`clarify.owner_words_reached_note`: a block landed and nothing the owner said was
  dropped), never the thread's state. Since migration 0203 (O16, option 1) that outcome is
  true far more often than the state ever was: a reply into a thread that is NOT waiting,
  and the prose typed beside a tap on one that is, both land as an `addition` block — the
  owner's words with no question — so the words are the note's text and the verbs stand.
  What is left failing the predicate is an ANSWER no block shape can hold (naming a
  question that is not open, replaced by a later answer, cut by the cap) and an append
  that failed. It is applied in `api/agent.py` on
  the one line between `record_owner_reply` and the model call, which is the earliest
  point the outcome exists, and the agent is told in words when the owner's words reached
  no note (`clarify.owner_reply_notice`) so it never silently believes it can record
  them. `correct_fact` is NOT subtracted — correcting a fact that IS on file is the
  owner's repair path and pinning is the designed mechanism for it — but its
  EMPTY-ADDRESS arm, the one that mints a new PINNED fact, refuses on the same condition
  in `replytools.correct_fact_tool`, because a pinned row with no source text is
  unfalsifiable as well as unrecoverable. A THIRD write reaches the same pinning branch
  and is withheld on the same condition: on an `owner_correction` note `_assert_one`
  elevates an ATTESTED `close_reading` element to a force-superseding pinned fact, and
  attestation is only a span check on the note's chunks — so the reply registry passes
  that condition into `close_reading` (R3's third review). Giving unprompted owner text a
  home on the note was O16; it is decided and built (migration 0203), so what still
  reaches these three gates is the residue above rather than the ordinary unprompted
  reply, and the unpinned row such an element commits is falsifiable by the next reading. Nothing outward-facing is in either: the owner replying does
  not sanitize the note body still in context. The choice is a second RESOLUTION
  (`agents.agent_for_owner_reply`, called only by `/chat`, which by definition is a turn
  the owner sent), not a flag — and `AgentProfile.tools` carries the NARROW set, so a
  caller that does not ask for the wider one gets the safe answer by default. The third
  allowlist is the **five** of `NOTE_INGEST_THIRD_PARTY_TOOLS`, and it applies on BOTH
  turns of a note whose body the owner did not write (`notes.provenance =
  'untrusted_origin'` — an approved intake submission; non-negotiable #10). It is the
  unattended six minus `ask_owner`, and it does not widen on reply, because D8's premise
  is that the owner is the only voice in the room and a stranger's body is still turn 0.
  The graph writes are untouched: D10 is "unrestricted in *what* it may write". Applied
  by `agents.narrow_for_third_party_note`, LAST (it undoes the widening), over a lookup
  that fails closed — an unreadable note or conversation reads as third-party, so a
  failure narrows a turn rather than widening one. On the unattended pass `ask_owner` is
  additionally not BOUND at all: its sidecar is never loaded into that note's registry,
  so the allowlist is a second lock over a verb that is not in the room. Turn 0 is
  the note **fenced as
  DATA** the way the `intake` persona fences a stranger's reply — a note body may carry
  an email, a forwarded message or text read off a photo, so nothing inside it is an
  instruction; a third-party body gets the same nonce-closed fence with one clause
  naming whose text it is. The conversation's lifecycle and its per-tool-call ledger live in
  `app.note_conversations` (see `ANALYSIS.md`); at most one live conversation exists per
  note. It **does** write the graph now, through the two bound tools — and still beside
  the shipped extraction pipeline (D13), never instead of it; both go through W1's
  `commit_facts`, so there is one write path, not two. `ANALYSIS.md` has that half.
  - **Except on a note the EMR importer owns** (W4/D9), where it holds NO graph-write verb
    at all — not on the unattended pass and not on the reply turn, which is the one place
    W4 narrows what D8 unlocks. `fhir_status` is EMR-only, set by the parser, and has no
    tool field, so a lab value the model wrote is one the FHIR lifecycle can never
    supersede — that is the reason that holds today, and it is sufficient on its own. The
    second reason is prospective: the note's whole-note settle is the importer's, so once
    the conversation gains a settle of its own (it has none today — its write path is
    `commit_facts` only) a second writer would retract the importer's facts.
    `ingest/emr/ownership.emr_owned` is the predicate (migration
    0122's own trigger filter), `agents.narrow_for_emr` the allowlist half, and the
    worker's per-note registry declines to bind the handlers as the second lock. The
    thread still opens, still reads, and still holds `ask_owner`: what it loses is the
    ability to write facts a deterministic parser is authoritative for.
  - **The D9 and D10 narrowings compose, and the narrower wins.** They are independent
    predicates and a note can satisfy both — an approved intake submission the owner
    filed to health / `Records` with the archive or a PDF attached. Such a note's
    conversation holds `find_entity` / `read_entity` / `current_time` and nothing else,
    on both turns: no `ask_owner` (D10) and no write verb (D9). It is the intersection
    rather than whichever narrowing ran last because `narrow_for_third_party_note`
    intersects where `narrow_for_emr` subtracts, so the two commute.
  - **`ask_owner`** is "record everything you are stuck on, as one SET, and stop" (up to
    five questions, each with what it blocks and the resolver's candidates where it has
    them — a LIST, one entry per option, since `ask_owner` v7: a comma string split an
    option like "Both good, go ahead as-is" into two answers. The handler stores it joined
    on semicolons, the separator the PWA's parser prefers whenever one is present, with a
    trailing one on a one-option list; jerv's prompt asks for the list since `agent-jerv-v93`). It writes its own ledger row and moves the conversation to `waiting_on_owner`
    in one transaction — the questions have to be durable the moment they are asked,
    because the owner can answer before the runner's post-turn record runs, and their ids
    live in that row's `args` because nothing else persists them — and it ends the turn
    through the LOOP
    (`ToolOutput(halt=…)` → `stop_reason="awaiting_owner"`), never by asking the model to
    stop, which is not a thing a prose obligation can make true. `waiting_on_owner` is
    the one state the settle sweep never fires on (plan constraint 6), it holds the
    note's one live slot so no second pass starts, and it is never reaped.
  - **The owner's reply is the answer, and the engine files it** — not a tool
    (`analysis/clarify.py`, called from `/chat`). A reply into a waiting thread is paired
    with the open question SET — structured answers by id, free prose to the oldest
    question still open — and each pair is appended to the note as a timestamped
    **clarification block** (D6), which re-ingests the note so the blocks become chunks of
    it (D7). All of it in ONE transaction, so a three-answer reply queues ONE re-ingest.
    Anything the owner left open comes back to the agent as a sentence on that same turn,
    never as a silently closed question — and so does an answer whose block could not be
    appended, because the tapped answers have no other durable home. For the same reason
    an answers-only send (blank composer, the block's fields filled) has its answers
    RENDERED into the turn's own text before it is persisted or sent to the model: the
    owner's words are in the thread whatever happens to the note. The set is claimed by a
    conditional UPDATE on `waiting_on_owner`, so of two replies in flight on one thread
    exactly one files — the state helper's own table allows `running → running`, which
    made it no claim at all. The thread returns to `running` and the reply turn
    proceeds, then closes by the same rule the unattended pass ends by. The conversation's `note_body_sha` is read here — the
    only reader — to tell "the note moved under this thread" from "this thread's own
    answer changed it", and is re-stamped only in the second case.
  - **`correct_fact`** is what a reply saying "no, that's wrong" turns into (D11). It
    addresses by identity key `(entity, predicate, qualifier)` — the address
    `read_entity` prints — never by fact id, and the entity is resolved under the TURN's
    own read scopes, so the only rows it can be pointed at are ones the conversation
    could already see. On a key holding several live values it lists them as `f1`/`f2`,
    writes nothing, and REFUSES — there is no retry. A non-functional edge's identity is its object, so "replace this one" is one fact ending and another beginning, not a single write; the model is told what is on file and asks which is meant. The write is the ordinary graph
    write with `correction=True`, which is what `supersession.decide()` reads to
    supersede the current head(s) and commit the new value **active + pinned** — so a
    later note re-flags it rather than flipping it back. It takes no `quote`: its
    authority is the owner's own turn, not a passage of the note.
  - **`merge_entities`** stages a fold and can never enact one. An entity fold is a
    **full-owner** write (`merge_entity_pair` asks Postgres `app.is_full_owner()` first,
    because RLS would silently narrow its repoints and strand half a cross-domain
    entity's facts on the tombstone), and a note conversation runs domain-narrowed — so
    it raises the same Proposal the chat persona's `propose_merge` does, and the owner's
    approval runs the one shipped fold. The survivor is chosen at enact by `plan_merge`,
    never by the model — but its NAME may be: `keep_name` (sidecar v2, required, `""`
    when unsaid) names which of the pair's two spellings the one record left carries,
    shown on the card, and `entities.adopt_merged_name` applies it after the fold, the
    survivor's old spelling kept as an alias. Without it a spelling correction folded
    the corrected row INTO the older misspelled one, since among two one-note
    provisional rows `plan_merge` keeps the older.
  - **`read_note` frames what it returns here**, which it does for no other persona. A
    fetched note body is third-party text arriving in a turn that can now correct a
    fact, so it comes back inside the same nonce-closed `[CAPTURED NOTE #tag]` fence as
    turn 0 (`analysis/noteframe.py`). The trigger is the TURN's own write authority
    (`ToolContext.agent_tools`), not the persona name — curator and jerv hold no graph
    write and see exactly what they saw before.
- **`jerv_light`** — jerv on the owner's watch (`../plans/WATCH_APP_PLAN.md` W1): answers out
  loud in one to three spoken sentences, its prompt carrying the desk panel's spoken-turn rule
  (`api/agent.py` `SPOKEN_TURN_BLOCK`: plain spoken words, no lists, tables, links or
  Markdown). **No KB and no notes**, read or write, like jerv (owner, 2026-12-23), and a closed
  list of three tools: `web_search`, `web_fetch` and **`pass_to_jerv`**, the hand-off
  (`agent/handoff.py`). The hand-off opens a NEW jerv chat (origin `pwa`, never the Desk
  panel's rolling one) with the owner's words as its first message (the words the voice turn
  heard, `ToolContext.owner_words`, when it has them, with jerv light's restatement labeled
  beside them) and runs one ordinary jerv turn there in the background, as a reminder's turn
  runs: the /chat engine, a `_LiveTurn` so the app streams it when opened, the box-wide
  live-turn cap (it waits up to ten minutes for a place, then says so in the chat; a waiting
  hand-off takes no place until it starts, `_LiveTurn.waiting`), jmolt's night hold (refused
  while it holds, and a waiting turn waits it out), the answer recorded when it ends, and every
  normal approval waiting on the owner's tap. A voice turn that read web pages before handing
  off may be passing on a page's words, so its request is marked as relayed by jerv light, not
  the owner's own, and jerv's note tells it to confirm with him before anything beyond looking
  things up (`HANDOFF_NOTE_RELAYED`). It returns at once with the chat's name, so jerv light can
  say "I've passed that to jerv, it'll be in the app"; at most three hand-offs running or
  waiting at once, and at most ten in an hour. **The time, sums and reminders are reply
  fields, not loop tools** (`agent/reply_fields.py`), so they cost no second model call: the
  reply carries a tag where the words go, and `chat` fills each one in when the turn ends,
  before the answer is filed or spoken (`api/agent.py` `fill_reply_fields`, inside the turn, so
  a reminder is set even when the watch's stream was cut off). `[[time]]` is the box's clock in
  the owner's zone ("6:42 PM"), never the model's; `[[calc: 17*23]]` is worked out by
  `calculate`'s own restricted grammar (`agent/mathtools.py` `evaluate`, off the event loop under
  its timeout) and said rounded to six digits, a whole number under a quadrillion exactly and
  anything bigger (or under a thousandth) as "about 1.18 times 10 to the 21", a result that
  isn't real (`sqrt(-4)`) refused, and the prompt asks for the whole formula in one tag, never
  a part worked out first or a big number said in words (2026-12-27: a black-hole answer worked
  in its thinking came out spoken 10¹² too big); `[[days: 1980-03-19]]` is whole days from a date
  to today in the owner's zone, or between two (`a | b`), since `calculate` knows no calendar;
  `[[remind: 18:00 | call Mum]]` sets a one-off
  reminder in the Watch chat through the **`reminder` tool's own set**
  (`remindertools.set_reminder`, which the tool now calls too), every guard of it included (30
  days ahead, 20 waiting, 24 reminder turns a day, the chain depth, the chat's RLS-narrowed
  context, and no second reminder with the same words at the same minute as one already
  waiting in the chat, 2026-12-29), and is said as "at 6 PM" / "tomorrow at 7 AM"; its time is a clock time, an ISO
  date-time, "tomorrow 9:00" / "today 5pm" (the day from the box's clock in the owner's zone)
  or "in 20 min" / "in half an hour" / "in an hour". The model picks only when and the
  notification's line: the reminder's **prompt is the owner's own words as heard** (cut to one
  line of 200 characters), never model text, and only a turn he spoke may set one
  (`owner_spoke`: not the debug console, not a debug chat, not a composed outcome); at most two
  a reply, no repeats (a repeat is passed to jerv). A tag the box can't fill takes its sentence
  with it and the box says why in one of its own ("I couldn't set that reminder. A reminder can
  be at most 30 days ahead."), though a reminder set in that sentence is still said; an unknown
  tag, or one past six, is dropped with its sentence. A sentence still holding `[[` or `]]` once
  the tags are filled (one nested, unclosed or missing its colon) is dropped and logged
  (`agent.reply_fields_malformed`), and a reply left with nothing says "Sorry, I couldn't put
  that answer together." The live token stream still shows the raw tag; the filed answer, the
  spoken words and the history replayed to the next turn are the filled ones (the turn's wire
  record takes the filled text too, `TranscriptAccumulator.refill`). **When a watch reminder goes off** its turn runs in the
  Watch chat as every reminder's does (`agent/reminder_turns.py`), but with **no tools** and a
  brief that frames the prompt as the owner's words, as data, and asks for one spoken sentence
  that it is time; any tag in that reply is stripped, never acted on. It runs under its
  own router task, **`agent.voice_turn`** (the Low bucket; on the default route it follows
  `agent.turn`'s model, and a pick of its own in Settings wins), in its own slot role
  (`SlotRole.VOICE`, a 32k cap). `router.VOICE_TURN_EFFORT` (`low`, a per-call override, since
  the engine's one level is chosen for chats) is sent by the warm keeper's priming call and by
  every live turn: `chat` picks the task, the role and that level from the persona (a
  `jerv_light` chat), never from anything the request says, and leaves out the desk panel's
  `SPOKEN_TURN_BLOCK`, its own prompt being the spoken rule. On a model with no role
  pool the role sets no cap and the turn runs on the model's own window, as jerv's does. The
  warm keeper sends its prefix on jerv's cadence once the owner has been quiet a minute
  (`WarmKeeper._refresh_voice`, inside `gufo_cache.priming()` so it lands on Gufo's disk too).
  **Engine-only** (`ENGINE_ONLY_PERSONAS`): no picker offers it and `POST /sessions` refuses it;
  the voice route opens its Watch chat (below, "Ways into a turn"). Admitted by the agent CHECKs
  since 0374.
- **`minecraft_bot`** — the Minecraft bot's brain (`../plans/MINECRAFT_BOT_PLAN.md` §B2). A
  goal from `POST /api/debug/minecraft/bot/goal` is one headless turn
  (`minecraft/botbrain.py`, `BotBrain.play`) on `LoopTurnExecutor`, in its own session with
  no scopes and no memory. Its only tools are the bot's verbs and `bot_observe` (`bot_*`,
  `web`-class). Each one sends one verb through the wrapper and answers with its outcome and
  the fresh observation, with player text fenced value by value. It has no notes, web,
  admin or console tool, because anything in its context can come out through `bot_say`.
  It is the one persona that sizes its own turn (`AgentProfile.turn_task`, `turn_effort`,
  `turn_steps`, `turn_cost_tokens`): its own router task `agent.minecraft_bot` at `low` on
  every call, 84 rounds and 640k cost tokens, in `SlotRole.MINECRAFT_BOT` (65,536). Every
  other persona keeps `agent.turn`'s sizing. The caps are in code: 80 verbs and 20 minutes
  a goal, one at a time, 10 in 24 hours, 5 `say` lines. The turn waits while an owner chat
  turn runs (`agent/owner_turns.py`, the roster `/chat` opens and closes around each turn)
  and ends `paused` when no real player is online. It is the one turn that compacts inside
  itself (`agent/compaction.py`, `AgentLoop.allow_compaction`): once, past 48k tokens, into
  the opening message plus what's done and what's left. **Engine-only**, admitted by the
  agent CHECKs since 0422.
- **`jerv`** — a sandboxed general-purpose web chatbot: the internet tools
  (`web_search`, `news`, `science_search`, `web_fetch`), the dataless `current_time` and `wait`, `reminder` (its pending reminders also
  show in a strip pinned under the chat's title, where the owner can push one 5 minutes later,
  which pings the phone again, or cancel it: DESIGN.md "Chat reminders strip"), `future_task`
  (work booked for a later turn in the same chat, or asked for when the turn is not the owner's
  own or has already read outside text; run one at a time by the reminder runner's future-task
  lane; `../plans/FUTURE_TASKS_PLAN.md`), `widget` (a fetch-compute-draw loop saved once per
  chat and rerun in one step: the api fetches its literal https sources through the
  SSRF-guarded direct path, `pysandbox` runs its code with the bodies under `artifacts/`, and
  `htmlrender` draws the card as a chat image; sources save outright only in the owner's own
  turn before it read outside text, otherwise an approval card lists every address and the
  widget runs only once the owner allows it; its declared controls are approved with the
  sources, the owner alone sets their values on the card, and `widget run` takes none; the
  card's refresh and buttons rerun it with no turn, and its *Ask Dave* message starts a turn
  that counts as having read outside text; `widget watch` reruns it on a schedule with no turn,
  a `chat_reminders` row of kind `watch` run by the api's watch lane, set outright only in the
  owner's own clean turn and otherwise asked on a receipt card: the box's alert rules push the
  widget's own alert words with cleaned fields, and a wake gives jerv one turn narrowed to
  `agents.WATCH_WAKE_TOOLS` (`widget run` on that widget only, `current_time`, `pad_read`),
  seeded as having read outside text; `widget schedule` runs it daily, weekdays or on chosen
  weekdays at 1 to 4 local times for good (columns of `chat_widgets`, claimed by the same lane,
  set only in the owner's own clean turn or from his card; its alert pushes once, never a wake;
  `../plans/WIDGET_HELPERS_PLAN.md` §2); a widget in an everyday chat may declare a `research`
  helper, approved like a source: on its schedule a `research` sub-agent narrowed to the web runs
  in the widget's own helper chat (taking turns with future tasks, one at a time), one tool-less
  fill writes the declared typed rows, each citing a page the run reached, and the code reads
  them as one more file (`agent/widgethelper.py`, §3); every save is first tried once on fresh copies of its
  sources, new addresses included, and refused if a new address or its code fails; a widget may read up to 5 of the
  chat's own files (`files`, asked like the pad); the owner's answer on an ask card reaches
  jerv's next turn as a data-framed line; `chat_widgets`, `../plans/WIDGETS_PLAN.md`), and
  the owner-approved `current_location`, and **no knowledge-base tools** — it runs with empty read
  scopes and writes no episodic memory, so it calls no knowledge
  tool and reads no note, entity, list, appointment, lab or record. The exceptions, each read
  as the owner narrowed to `general` alone: the owner's saved puppets (`video/puppet_store._reader`,
  owner, 2027-01-01: a Research chat answered that none were saved), the owner's cards
  (`agent/cardtools._cards_session`), and the owner's own statistics: food (with the watch's calories burned), weight, sleep and heart rate,
  in `general` since FOOD_TRACKER_PLAN F5 (owner, 2026-12-27: "this is just personal statistics …
  fully accessible by jerv"; `health` is for medical records). `read_food_log`, `read_weight`,
  `read_sleep` and `read_heart_rate` are named in `JERV_TOOLS`, and because jerv's turns carry no
  read scopes, those handlers read under the owner narrowed to `general` alone
  (`agent/foodtools._food_session`, `card_scope`'s pattern), never wider and only for an owner
  session: a device key, an intake link or the observer reads nothing. Brain reads them through
  its chat's own scopes. The handlers touch only the tracker's tables, so nothing else in
  `general` is reachable through them. Their sidecars say these are watch estimates, not medical
  readings, to give no medical advice, and that the data never goes into a web query or URL.
  For analysis, each takes `to_pad: "<name>.csv"` (owner, 2026-12-28: "route raw data into some
  kind of format where the agent can run analysis in Python"): the rows go to the chat's pad as
  CSV, an unknown value an empty cell, and the answer is only the columns, row count and the
  `pd.read_csv` line for `run_python` with `pad: true` (`agent/pad_export.py`); `read_heart_rate`'s
  `minutes: true` writes the one-minute averages, local time, up to 31 days a file (a pad file's
  1 MB); `read_sleep`'s `stages: true` writes each stage of a night's main sleep, and
  `read_food_log`'s `items: true` one row per food with its meal's status. Brain (the curator)
  holds the pad tools through `extra_tools` since 2026-12-28 (owner: Brain chats should bring
  location, sleep and heart rate into Python), so these exports and `pad: true` work there; until
  then a Brain export was refused as "this chat has no pad". A file past that is refused whole, never cut, and so is a name off the chat's own pad (a `desk/` name the crew reads, a persona without `pad_write`) or one not ending `.csv`; an unstaged night's stages are empty, not 0. The sandbox has no network, so the export
  is the model reading the numbers, not sending them; a persona without the pad gets no file. Each
  chat asks first: `agent_sessions.health_stats` (the chat's *Health statistics* setting) is off
  by default, and while it is off a read returns a `health_stats_ask` card (*Just once* · *All
  chat*) and holds the turn (`agent/health_pass.py`, `foodtools.health_gate`). *All chat* turns
  the switch on; *Just once* stamps `health_once_at`, which the chat's next owner turn within 10
  minutes claims for that turn alone (`sessions.claim_health_once`). A turn read aloud (the desk
  panel, the watch) can show no card, so it gets a short refusal unless the chat's switch is on,
  and then a short spoken answer. A chat's own background turns (plan steps, reminders, watch
  wakes) read that chat's switch; a relay turn reads none (another chat's words can't read
  through this chat's switch); a helper is told to leave the read to its parent, and a helper or
  debug chat has no switch to turn on. Only the owner's own typed turn spends a *Just once*. A
  task run reads them only once its *Health statistics* switch is on (the task's *Without
  asking*, *Your data*; `tasks/allowances.py` `OPT_IN_GROUPS`, `tools_on: ["health"]`, off by
  default) (`../plans/FOOD_TRACKER_PLAN.md`
  "Health statistics per chat"). **The food log** is a part with its own switch (owner, 2026-12-27: *"a separate toggle … a
  subsetting of health, meaning if health is allowed then all food is allowed … default to on
  all the time"*): `agent_sessions.food_log` (migration 0410, default true, existing chats
  included) lets `read_food_log` alone read while the rest stays off (`HealthStatsPass.food`,
  `reads(tool)`). Health statistics on covers it whatever it says. A helper or debug chat reads
  none by it (`owners_own_chat`), and a relay none at all. A Jerv task has the same switch,
  `allowances.food_log`, on unless switched off. `log_food` keeps its own approval: the switch
  decides only how it asks (below), never whether a meal logs without the owner.
  **The owner's own location history** sits behind the same kind of switch (owner, 2026-12-27,
  `agent/location_pass.py`): `agent_sessions.location_access` (a Jerv chat's *Location history*
  setting, migration 0404) is off by default, and while it is off a read of `where_was_i`,
  `location_history`, `location_query`, `time_at_place`, `find_when_at`, `nearby_now` or
  `where_are_my_tiles` (where the owner's linked Tile Bluetooth trackers were last heard, by the
  box or the phone, and when; owner, 2026-12-28) returns a
  `location_access_ask` card (*Just once* · *All chat*, `location_once_at` claimed by the next
  typed owner turn within 10 minutes, `sessions.claim_location_once`). The registry admits these
  seven to Jerv's closed list past its empty scopes (`toolregistry._admits`); the location wrapper
  (`locationtools._owner_only` → `_jerv_gate`) checks the pass first, refuses any `subject` but
  the owner (a non-string one too) and drops it before the handler parses it, then reads as the
  full owner with place names held to `general` + `location`; a stop inside a fence those hide
  is told as "a private place", never by the map's shop beside it. The
  household tools (`where_is`, `device_status`, `home_status`) and `save_place` stay Brain-only. Jerv's
  `ring_tile` (`agent/tiletools.py`, TILE_TRACKERS_PLAN.md T4) makes one of those Tiles play its song
  from the box, uncarded and for the owner only. Whether it rang tells whether the Tile is at
  home, so it asks for the same Location pass (`locationtools.location_refused`), and a task needs
  its location switch on as well as TV casting; the ringer allows one ring per 20 s and ten an
  hour, since a web page Jerv reads could ask for one.
  **The home Wi-Fi watch** (owner, 2026-12-29: "Brain conversations should be able to query the
  Wi-Fi devices status and logs"; `agent/lantools.py`, `../plans/LAN_DEVICES_PLAN.md` L7) is two
  Brain-only reads, split as `home_status` and `location_history` are: `wifi_devices` (every
  watched device's state now, since when, last seen, its 24 h and 7 day shares online, its wait
  and pushes, and whether the watch is ok, failing or paused) and `wifi_device_history` (one
  device by name (whole words; a near spelling is only suggested), over `hours` or local `from`/`to` days up to 31: its share, its comings
  and goings, and its stretches online). Both are `location`-domain, so the curator holds them by
  scope and every closed-list persona (Jerv, its helpers, the guest and sandboxed ones) by
  nothing; Jerv's pass covers the owner's own device alone and these name the household's. They
  go through the same owner gate as the location reads (`locationtools.location_read_gate`): a
  chat without `location`, a device key or a guest is refused in words before any read, and the
  read runs as the full owner the tables' RLS asks for. Read only: they read the stored devices
  and stretches, never the sidecar, so they never sweep the network or name a device nobody
  chose (`POST /discover` has no tool twin), and can't add, change or remove one. While location
  sharing is off or paused (the turn's `location_note`, or the switch read for a task) or the
  watch reports paused, the present is hidden and the past kept, as `_NOW_TOOLS` does and as the
  screen does: no device is told as online or offline now, and shares and logs stop at the last
  check that looked. A failing or stale watch (no report for 150 s) reads as unknown, the screen's
  rule. Text only, as `home_status` is: the Home network screen is the picture.
  Background turns read the chat's switch and a relay reads none. A Jerv task reads them only
  once the owner switches on *My location history* in that task's *Without asking* (owner,
  2026-12-27: standing permissions belong in the task's own screen; `tools_on: ["location"]`,
  off by default, hidden by `TaskAllowances.hidden_tools` until then). The run gets
  `LocationPass(allowed=True, task=True)` for its whole turn, still the owner's own device
  only; Jerv can never switch it on itself, and a later turn in the run's chat asks as any chat
  does. Brain chats are unchanged: their `location` scope decides.
  Jerv has the internet, so a stop's name, street address or time it reads can reach a web
  query; `position_gate` still refuses the owner's raw coordinates in any outbound call. The
  stop names come from the on-box Overture map places and the offline town list, never an
  outside geocoder. A **standing task can fire on a crossing** (`schedule_kind = "on_place"`,
  migration 0407, `tasks/place_trigger.py`): the tasks tick reads each enabled place task's
  newest unread `location.geofence_transition` event for its place and direction by one of the
  owner's own devices (`SqlDeviceRepo.owner_device_subjects`), moving the task's `place_seen_at`
  cursor past it under the row lock, and runs it with a line before the prompt saying what set
  it off (*arrived at Home at 5:42 PM*). It runs only when the fix is under 15 minutes old, the
  task didn't run in the last 10, and the task may follow location (a Jerv task's *My location
  history* group, a Brain task's location scope; the API refuses a place task without it).
  Arming, re-aiming or re-enabling one starts its cursor at that moment. A task can fire the
  same way on a **watched home-network device going offline or coming back** (`on_device`,
  migration 0424, `tasks/device_trigger.py`, docs/plans/LAN_DEVICES_PLAN.md L2b): its cursor
  `device_seen_at` reads the device's `app.lan_device_spans`, the LAN watch wakes the tick on a
  change, and the same location allowance gates it (fresh under 15 minutes, an "offline"
  decided on time, no cooldown). A place task can
  instead name one of the owner's linked Tiles (`place_tile_uuid`, migration 0409): it then reads
  that Tile's `location.tile_transition` events (`tile_trackers/places.py`), needs no device,
  and its run is told which Tile moved (docs/plans/TILE_TRACKERS_PLAN.md T6). A place task can
  also carry an **"only if" rule** (`tasks.conditions`, migration 0411, `tasks/conditions.py`):
  a JSON tree of `all`/`any` groups over days, a time window (may pass midnight, and then
  belongs to the evening it started) and a Tile that stays behind or comes along, judged on when
  the crossing happened in the task's zone. A kind the code doesn't know fails closed. A Tile
  piece can't be known at once, so a crossing the rest of the rule allows is held on the task
  (`place_pending`) and asked again each tick: the owner's phone hearing the Tile after the
  crossing (`tile_sightings` with `source = 'phone'`) means it came along; not hearing it once
  the phone's uploads have caught up 3 minutes past the crossing (a fix from its own devices
  dated that late, since Tile hearings ride in the same flush) means it stayed behind, so a quiet
  phone never reads as "left your keys". The held crossing keeps only its times on the task row;
  the place and Tile names are read again from the events behind the location firewall. A newer
  crossing that can run replaces a held one, and an edit to the rule or aim drops it. The editor's *Say when it runs* reads the owner's words into these pieces
  (`tasks.rule`, `tasks/rule_words.py`, a small-slot one-shot that follows `agent.turn`): only his
  words go to the model, which answers with names as he said them, and the box matches those to
  his saved places and Tiles itself, so his list of places and Tiles never leaves the box. Jerv (and Brain, by its wildcard) also holds one
  tracker write, **`log_food`** (F6, `agent/foodlogtools.py`): a meal proposed from this chat's
  own `general` photo or the owner's words lands held and unapproved, stamped with the chat and
  run that proposed it. With the chat's **Food log off** it shows as a `meal_card` whose buttons
  are the owner's routes, and everything below about the switch on is absent (the call's new
  arguments, the wider affirmatives, the read-back, `discard`). With it **on** (the default;
  owner, 2026-12-27: *"just really estimates need to be double-checked … not an approval
  component, just a verbal confirmation"*) there is no card: the result tells Jerv to say the
  total and ask, and the owner's typed yes, correction or no answers in words (`approve`;
  `meal_id` + `edit`, or `meal_id` + `text` to retype and recount; `discard`; `meal_id` alone
  reads a count that wasn't back). The model never approves: a yes logs the meal only when the
  turn's latest owner message is a plain affirmative, the meal was proposed (or last edited or
  read back) in the chat's previous answer on a turn that carried his words, it has a count, and
  the turn is a direct owner turn (no helper, relay, ask-back or turn without owner words). With
  the Food log on it also logs only **the total he was told**: a result that reads a total out
  starts with the tool's own mark, `[log_food asked meal=<id> kcal=<total>]`, and the yes reads
  the previous answer's stored `log_food` steps (`agent_turns.tools[].summary`, the handler's
  output verbatim, which the model never writes; first line only, since item names follow) and
  refuses unless the meal's current total is one marked there. A *still counting* answer carries
  no mark; a count that lands, or a line changed on the Food page, after he heard the total is
  read out again instead. A read-back (`meal_id` alone) takes only the previous answer's meal,
  reproposes it only once its count is back, and no change ever raises `proposed_by_owner`
  (`FoodRepo.repropose`, and every line edit and retype through `_take_proposal`); a retype is
  checked under the meal's lock before its note is touched (`capture.retext_meal`) and again
  inside `FoodRepo.retext_meal`. A yes makes the meal its run's before approving it, so the undo
  on the next turn finds it logged in the answer before. **A spoken turn acts only in his own device's voice.**
  With the Food log on, a spoken yes, undo, favorite, kcal or barcode acts as a typed one when
  the server traced the voice to the owner's own device (`ToolContext.owner_voice`, set only by
  the box's voice callers through the private `ChatRequest._owner_voice`, which no request body
  can set): any display panel he switched the agent on for (a `display` whose
  `endpoint_panel.agent_access` is on; today only his desk panel, so switching it on for another
  display makes that one speak as him), re-asked of Postgres at each turn's start (`panel_agent.start_turn` → `agent_allowed`), or his
  enrolled, confirmed watch or phone matched by `OwnerDeviceGuard` (`watch_talk`). Owner,
  2026-12-28: *"the desk panel that I talk to, that it's not the kid's desk panel, is always just
  me"*. The twins' `jpet` panels, a panel he never switched on, and a body that only says
  `spoken` are held for the screen; the yes still answers only the total just read out, and undo
  still needs an undo word. Helpers never carry it. With the Food log off, `SPOKEN_APPROVAL`
  (off) still governs: a spoken yes never logs from the card. **Clear-cut entries log at once** when typed: a
  favorite his own message names whole, with no "no" or "don't" ahead; calories he stated (`kcal`,
  with `text`); a barcode and weight he gave (`barcode` + `grams`, the product's per-100 g from
  `food_refs`, `capture.capture_stated`, nothing estimated). Clear-cut means every number the entry
  rests on is in his own latest message beside its unit (kcal/cal/calories; g/grams/ml), not inside
  a word, version, time or range, not negated, and in a message with no link, the barcode's own
  digits (typed with or without spaces or dashes) never counting as a weight (`_owner_said`,
  `_owner_said_code`), in a message of at most 200 characters (`CLEAR_CUT_MAX_CHARS`, the
  favorite's message too); anything else is held and asked like an estimate.
  **`discard`** needs his own typed, short no or undo (`is_negative`, as strict as the yes): a
  waiting meal only from this answer or the one before, a logged one only on an undo word
  (`is_undo`: undo, scrap, remove, delete; a bare no answers a total, never a log) and only if
  this tool logged it in the previous answer, by the `[log_food logged meal=<id>]` mark on that
  result. It deletes the
  meal's note as the card's Discard and Undo do. **A task run never logs food** (owner: *"I don't
  think I plan on ever having a task estimate a meal"*): `log_food` refuses on
  `HealthStatsPass.task`. A background turn reads its chat's switch
  (`foodtools._chat_switch`) and, carrying no owner words, can only hold a meal for the Food page.
  A chat that reads a firewalled domain gives it no photo, and a run proposes at most three meals.
  Every item name it repeats is framed as data. Its result tells him the card already shows
  every line, so he answers in one sentence rather than relisting them (not on a spoken turn,
  which has no card). It takes no `show`: it writes a meal rather than reading data, and its card
  is the owner's Approve and log, which a data-only call would hide; the food log is read with
  `read_food_log`. Every turn is also given the
  **current date/time** as ambient context (non-personal). `current_location` is the
  one owner-approved exception: a `web`-gated, jerv-only on-box read of the owner's
  **coarse, coordinate-free presence** (a place name + freshness), which jerv's prompt
  forbids volunteering or sending to the web. See the sandbox bound below. A turn nobody
  typed (a reminder, a future or scheduled task, a plan step, a relayed message) carries no
  position, so it answers from the newest fix the box holds from either source, the PWA's
  cached one or the phone tracker's (`locations/turnposition.py`), labeled with its age;
  the owner's switch and the `location` scope hold exactly as for a typed turn.
  **Plans and tasks** (`plan` / `update_task`, `web`-gated jerv-only) give jerv a
  per-conversation plan of tasks with one level of sub-tasks, each with a status, a one-line
  result and server-stamped times; `update_task` with a `note` appends a task's findings (the `task_note` tool before T1), and `plan` with nothing to save reads the plan back (was `read_plan`). Jerv may write and
  work a plan inside a turn unprompted, but the owner alone approves it (jerv can never
  self-approve — the anti-injection guard), and only an approved plan auto-continues across
  turns. A rewrite that strays from what the owner approved (a new task, any retitled task,
  or a renamed plan, checked against `approved_snapshot`) sends an approved plan back to
  draft (`needs_reapproval`); a blocked task is never worked by the loop. The approved task list is re-injected each turn as the
  sanctioned operating plan, its notes beneath it inside the `untrusted_external_data`
  boundary, and a bounded, owner-interruptible auto-continuation loop works one task per
  turn: it stops on 20 steps, 3M tokens or 3 hours (60 steps, 12M tokens or 24 hours when
  the owner chose **Run in background** at Approve; `ChainLimits`), pauses 10 s between
  steps it runs on its own while the owner watches and 60 s otherwise, and an Approve that
  names an older write than the stored one is refused (409). Every step may write as
  much per round as a chat turn (to its slot's room, though it runs in the scheduled slot),
  watched or not, since the owner approved the plan; a step runs under the chat's hard
  wall-clock, and one that hits it, or that the engine has no memory for (`kv_pool_busy`),
  does not re-arm the loop. And a step that fails or is stopped still records what it did
  (its tools, thinking and any answer), as a chat turn does, so a reload or a Continue sees
  that work. In every streamed turn, a round the output cap cuts off inside a tool call's
  arguments (`LlmToolArgumentsError`) runs again once with a note to write in smaller calls
  (`loop_stopped` with `cause: "cut_off"`); a second cut ends the turn as an error. **Research is a plan** (P3;
  the old `deep_research` pipeline was deleted in P4): jerv works the angles as tasks
  with its own tools and files the write-up with `save_report` (`agent/reporttools.py`),
  which refuses unless every `[^n]` resolves, every source is cited, and every source is a
  page a tool opened and read in this chat (`read=True` web sources, this turn's
  `ToolContext.read_pages` or the transcript's earlier steps), and every link written into
  the body is one of those pages, then stores it in the
  research library under tool `plan_report` (deduped per question, optional
  `retention_days`). A document the owner keeps that is not a cited report (a list, a
  letter, notes) is `write_document` (`agent/doctools.py`): a title and the whole Markdown,
  shown as the `markdown_document` card and collected in the chat's Artifacts panel, with
  nothing stored beside the transcript; a revision is the same title written again. A PDF the
  owner keeps, prints or sends is `make_pdf` (`agent/pdftools.py`, owner 2026-12-30): exactly
  one of `report` (a library report's id or exact question, printed from the stored row with its
  numbered sources, so a long report is never retyped), `markdown` (inline or `pad:`; raw HTML
  off) or `html` (its own layout, `@page` margins honored), on letter, A4 or legal paper. It
  prints in the egress-free `htmlrender` sidecar's `POST /pdf` (scripts off, every request and
  socket refused, popups closed, `jbrain-image:` pictures inlined under the chat's scope first)
  and is filed as a chat attachment exactly as `save_file` files one, shown as the
  `pdf_document` card (or kept shelf-only with `show: false`). How the
  read-aloud voice says a word is `pronunciation` (`agent/pronunciationtools.py`): `suggest`
  shows two to four respellings as the `pronunciation_picker` card, whose Use button saves
  through the settings route, so the owner's tap is the approval; `save` is only for a pick
  the owner said out loud (it shows a receipt with Undo); `list` and `remove` manage the
  owner's word list, the one Settings edits and every box clip is respelled through. `save`
  and `remove` refuse a word the owner didn't write in this chat (`ToolContext.owner_words`,
  empty on a turn they didn't start), and each shows a receipt with Undo or Put back: a
  narrowing against text jerv read steering a write, not a proof. The daily news briefing has its own tool, `news_briefing`
  (`agent/news_briefing.py`): the `briefing` engine with its save path, framing and
  Gather/Read/Write phases, needing no sub-agent tree, so a scheduled task runs it. Its runs
  are stored under tool `news_briefing`. A research plan can also start from a template, `plan(template=…,
  variables=…)` for `candidate_profile` and `candidate_profile_v2`: fixed tasks, each with a
  server-set brief that only the server writes and that is re-fed for the task the plan is on.
  Jerv also holds `ask_owner`: the turn ends on the question and the plan waits for
  the answer. See `../plans/JERV_PLANS_AND_TASKS_PLAN.md` (and the original
  `../archive/JERV_PLANNING_TOOL_PLAN.md`).
  **`panel_notify`** (`web`-gated, jerv-only; `../plans/JPANEL_C6_PLAN.md` §2) puts a notice
  on the owner's desk panel through the one notice service every sender uses
  (`jpanel/notice_service.py`): a title, a body, up to four choices, optionally a picture —
  a chat image or attachment by id, fitted and encoded for the panel on the box — and words
  to speak (`say`, ≤ 8 s, in the PWA's read-aloud voice). With choices it waits (5-240 s,
  default 90) and returns the tap; otherwise it returns once queued. Direct rather than
  staged: the notice reaches only the owner's own panel on his own box, so there is no
  egress payload to approve, and the panel's own switches are the brake — a refusal
  (offline, notices off, quiet hours until 06:30) returns as words with "do not retry; tell
  him in your reply", never an exception. Dropped from the registry where the service is
  not wired.
  **`camera_look`** and **`camera_move`** (`web`-gated, jerv-only, never a helper's;
  `../plans/LAN_CAMERAS_PLAN.md`) look through and steer the owner's pan/tilt cameras on the
  house network (Wyze Cam Pan v3 on Thingino firmware), listed in Device settings →
  Cameras and read from the owner-only `cameras` secret row on every call, so a camera added
  there works with no restart and with none set up both tools say where to add one. A look
  is a still kept as a `provenance='camera'` chat image and handed to a seeing model like
  `grab_frame`'s; a move (`nudge` by a percent of travel, `goto` a pan/tilt percent, `home`,
  or `where`) runs directly, without a card, because it changes only where the lens points,
  is clamped to the motors' ends, and the next move undoes it, and can take a still once the
  motor settles (`look_after`). Each camera is called straight from the api with httpx, never
  through the web netguard, only at a private-LAN IP literal (`jbrain.lan`); every wire detail
  lives in `jbrain/cameras/thingino.py`, unverified until the first real install. A task gets
  them only while its *Cameras* tool group is on. The
  **Grokipedia umbrella** (`grokipedia(action=search|outline|section|citations|related)`, one
  action-dispatched tool — TOOL_CATALOG_PLAN.md) is a `web`-gated, jerv-only read of xAI's
  encyclopedia over the **open internet — no xAI key** (API-first via Grokipedia's own
  `/api/typeahead` + `/api/page-preview`, server-rendered `/page/<slug>` HTML as the
  fallback; `jbrain.web.grokipedia`). They let jerv find an article, traverse it by its
  table of contents, read a single section without loading the whole page, and pull the
  article's citations as followable primary-source URLs — same sandboxed-web posture as
  `web_search` (a pinned public site, no owner data). The
  **`public_records`** umbrella (`public_records(name, sources=[…])`, one `web`-gated,
  jerv-only tool — TOOL_CATALOG_PLAN.md) fans a name across four FREE, keyless sources
  (omit `sources` for all four; base URLs pinned from config, only a public name goes out,
  descriptive User-Agent where required). It exists to catch records filed under a
  **prior/maiden name** that web-only research misses; the prose tells jerv to run
  `sources=[identity]` **first** to harvest aliases, then re-run under each variant, and to
  treat every hit as a **lead to verify** against the primary document (common-name
  collisions), not a verdict. The sources: **`identity`** (Wikidata; `jbrain.web.wikidata`)
  resolves a name to its canonical entity(ies) and every alias/aka/maiden/former name plus
  occupation and a few external IDs (an NPI feeds the `license` source) — run first;
  **`court`** (**CourtListener** — U.S. court opinions + RECAP dockets, a free no-key
  rate-limited API; `jbrain.web.public_records`, `JBRAIN_COURTLISTENER_URL`, optional
  `JBRAIN_COURTLISTENER_TOKEN`), plus CourtListener's **judges/officials `people` DB**
  surfacing any `is_alias_of` link (a prior name → canonical record) and positions held;
  **`license`** (NPPES NPI registry; `jbrain.web.nppes`) returns a clinician's license
  number/state/specialty and any `other_names`, framed plainly as a registry that carries
  **no disciplinary actions** (the pivot to the right state board); and
  **`federal_register`** (`jbrain.web.federal_register`) searches federal rules/notices,
  including **FDA/agency debarments** and enforcement, by name or term. Collapsed from four
  flat tools after a tool-selection probe confirmed gpt-oss-120b fills `name`/`sources`
  reliably (incl. single-source narrowing). The
  **`portal_search`** tool (`portal_search(name, jurisdiction, kind)`, one `web`-gated tool
  granted to jerv AND the web research personas — docs/archive/DYNAMIC_PORTAL_FETCH_PLAN.md) actually
  QUERIES a dynamic STATE government search portal — the ones a plain `web_fetch` can only
  see the empty search FORM of — by issuing the portal's real result request through the
  shared SSRF-guarded `WebFetcher` and returning each hit with a STATIC, citable detail URL
  (a `WebSource` that folds into deep-research's `[^n]` registry). It dispatches to a pinned
  per-portal resolver under `jbrain.web.portals` by `(jurisdiction, kind)` (or an explicit
  `key`); the shipped adapters are **`fl_business`** (FL Sunbiz corporation search,
  `JBRAIN_SUNBIZ_URL`) and **`fl_license`** (FL DFS licensee lookup). Those pairs are named
  in the tool's own `jurisdiction` description, so the model can pick one without first
  making a discovery call — the runtime "available pairs" steering message only ever
  appeared *after* a call that omitted them, which is too late to be guidance.
  It **complements** `public_records`: that fans the NATIONAL keyless registries, while
  `portal_search` reaches a specific STATE portal's own search — so use `portal_search` for a
  state business registry or state license lookup, `public_records` for the national ones.
  Every hit is a **lead to verify** against its detail page, never a verdict; an empty result
  is "not found here", not proof no record exists (it pairs with `web_fetch`'s "search form,
  not results" honesty backstop for portals without an adapter). The
  **`weather`** tool is a `web`-gated, jerv-only forecast lookup over a pinned
  Open-Meteo upstream (free, no key, run directly like search): it replaces the
  multi-step search-and-scrape weather flow with one call returning a summary plus a
  `weather_card` view (DESIGN.md). It sends only a public place name / city center off-
  box — a named place geocodes by name, and "here" is resolved to a nearest-city name
  on-box first — so the owner's precise fix never leaves the box. Its history mode
  (**`when: past`**, the `weather_history` tool before T1) answers the "what was it like in the past" question the
  forecast can't (beyond ~a week) and web search can't reliably (per-year **heat
  index** is a computation over hourly data, published nowhere): given a place and a
  past date range it fetches the Open-Meteo **Archive** hourly + daily record, computes
  the NWS heat index on-box, and returns aggregates across every dimension the archive
  carries — temperature (avg/high/low/range), humidity, dew point, heat index,
  precipitation (total/rainy-days/wettest/snow), wind (avg/gust/direction), sky
  (sunshine/cloud), and pressure — as text (no card; absent dimensions are omitted). A
  `detail` param switches the roll-up for a breakdown: `hourly` returns the heat index
  hour by hour (capped at a few days), `daily` one row per day (capped at ~a season).
  Same pinned-upstream, same geocoder, same location firewall as the
  forecast tool; one call spans up to a year, so a multi-year question is answered by
  one call per year. When the on-box backends are configured, jerv also gets the
  `web`-gated, jerv-only
  **`transcribe`** (read an attached audio file via the local whisper gateway), the
  **`analyze_image`** vision read, and **`analyze_video`**
  (read an attached video too long to show jerv directly: a clip of a minute or less is
  watched whole by a video-capable model, with jerv's `question` answered from it, a longer
  one by sampling frames; the audio is always transcribed — a clip within 64k tokens instead
  rides jerv's own context, `../plans/NATIVE_VIDEO_PLAN.md` §5) — each resolves a
  chat attachment by id under the session scope, runs an on-box model, and is dropped
  from the registry when its backend is unconfigured (graceful degrade). On a box with
  a USB SDR the same gate adds **`radio`** (`action`: `listen`, `stop`, `aprs_on`,
  `aprs_off`; the `sdr_listen`, `sdr_stop` and `sdr_aprs_logging` tools before T1,
  `docs/plans/SDR_RADIO_PLAN.md`): `web` rather than `external` because the
  tuner is an RX-only receiver on an internal-only network — nothing leaves the box, so
  there is no egress payload to stage a Proposal for — and jerv-only for the usual
  reason, that a `web` tool reaches no agent which has not allowlisted it. Its `listen`
  action is also the only thing that takes the tuner lease, and the composer's radio icon
  exists exactly while a session holds it, so the tool is what makes that surface
  reachable at all. Image
  **generation and editing** are jerv's **`generate_image`** / **`edit_image`**
  (`agent/imagemaketools.py`): FLUX.2 [klein] 4B through the SAME render core the Images
  launcher uses (`ImageRenderService`: the co-load budget beside the resident LLM, the
  floor watchdog, the keep-warm timer), so a render that will not fit is a refusal the
  model relays, never an eviction. Both are `web`, side-effecting and `expensive`; every
  call names its `resolution` (tiny 512 … large 1280); the edit's source and up to two
  references resolve through `chat_images.resolve_source` (an image from this chat or an
  attachment, RLS-scoped). They are wired only when ComfyUI is configured
  (`settings.comfyui_url`, which builds the render core), so a box without it drops the
  pair while `analyze_image` stays. The result is a chat image, and **a `canvas` page
  inlines one** (before FIGURE_TOOL_PLAN F2, `render_html` did) wherever the markup says `jbrain-image:<image_id>` (an `<img src>` or a CSS
  `url()`), re-encoded to a bounded JPEG (WebP when it is really translucent), up to four
  a page and a 6 MB request in all: klein
  cannot draw exact text or charts, so jerv paints a background and lays the words over it
  in HTML. The canvas's `html` blocks inline the same refs (`htmltools.inline_image_refs`,
  per block, for that render only; the saved scene keeps the short ref), so a picture can
  sit at any spot and size on a blank sheet; a block whose ref will not resolve is left out
  with a note while the rest of the figure draws. A canvas `edit` sent with no `id` lands on the one component whose markup holds its `find` exactly once, and every missing-field refusal names the keys the op did carry (2026-12-23). Long work lives in the pad: an inline argument of 3,000+ characters to any tool that takes `pad:` references (canvas, write_document, check_video, run_python…, not pad_write, calculate or plan steps) is saved, on jerv's own turns, to a pad file named for the tool, argument and text before the tool runs, and the result names it, so the next fix is a `pad_edit` rather than the whole text again (`padtools.LONG_INLINE_CHARS`, canvas v18, pad_write v4). (The earlier pair and its `ImageGenLiveness` hide-when-down probe were removed
  2026-08; this pair is gated at startup, not on liveness.) **Music** is jerv's
  **`generate_music`** (`agent/musicmaketools.py`, `docs/plans/MUSIC_GEN_PLAN.md` M5):
  an ACE-Step 1.5 track, instrumental unless it passes `lyrics` (with a `language`, and
  `model` standard or xl), through the same render core
  (`ImageRenderService.music`, the Music launcher's path and memory rules), `web`,
  side-effecting and `expensive`, on the same ComfyUI gate. The prompt is style tags;
  length, BPM, key, meter and seed are their own arguments. The result is the
  `generated_music` player card and a row in the Music screen's library; the model cannot
  hear it, so it describes what it asked for. **`make_loop`** (same module, gate and grant)
  cuts a seamless loop of whole bars from a track in the chat (`source_music_id`) or from one
  it renders sized for the loop (`prompt`), with the loop toolkit (`music/loop.py`, numpy off
  the event loop): bar-aligned starts past the intro, a level-holding crossfade into what
  followed the last bar, the best seam score kept. The loop is its own FLAC
  `generated_music` row (`loop_bars`, `source_id`); the result tells the model whether the
  join scored clean so it can offer another take when it did not.
  **`generation_models`** (`agent/genmodeltools.py`, same gate and grant, no arguments)
  reports which models those four tools run on: each catalog model's name, installed state,
  steps and the CFG, sampler and planner settings read from its workflow template, plus a
  hand-kept prompting note per model, so jerv researches "FLUX.2 klein" or "ACE-Step 1.5"
  prompting instead of generic advice. It is a tool rather than more description text
  because its result sits at the end of the conversation, where it leaves the cached
  prefix alone.
  **Video** is four `web` tools on the `videorender` sidecar (`docs/plans/HTML_VIDEO_PLAN.md`
  §5, `readtools.OPTIONAL_VIDEO_MAKE_TOOLS`, wired only when `videorender_url` is set):
  **`video_assets`** (`agent/videoassettools.py`) gathers the chat's pictures, clips, track
  and narration into the chat's manifest (a call that speaks lines returns them as the
  `narration_lines` card, one Artifacts tile per recording, `narr:<manifest_id>` to
  `find_artifacts`); **`make_video`** (`agent/videomaketools.py`)
  renders a recipe (`video/recipes.py`: `slideshow`, `title_card`, `lyrics`, `spectrum`,
  `parallax`, `chart_story`, `puppet`; slideshow, parallax and chart_story also take a
  `presenter` puppet, `video/puppets.py`) or a draft of the chat through `VideoRenderService`, waits up
  to 240 s reporting frames as a tool step, and returns the `generated_video` card (a
  longer render hands over to the card, which updates and notifies); with `span=[from_s, to_s]` on a
  revised draft it renders only those seconds and splices them into the chat's earlier
  full-quality video, or as a draft renders them alone as a clip (HTML_VIDEO_PLAN §Span
  renders); **`check_video`**
  stores a free-form page (or a recipe's page, or `{find, replace}` edits, each find exactly
  once) as a `video_drafts` row, lints it and takes 3-8 stills, handed to a seeing model
  as pictures on every lint-clean check, with no set count of revisions, drafts or stills
  (the owner left that to jerv, 2026-12-20; `check_video` v20); what `vendor/jb-fx.js`
  could not do as written (an unknown option or name, a lost WebGL context) comes back as
  `JBFX issues`, and `reference=true` answers the full JBFX catalog, kept out of the
  every-turn tool text. A draft follows one pad file, its only copy: edits are saved to it
  and `draft_id` alone checks it again (`check_video` v24, 2026-12-23). A count of `at` times
  outside 3 to 8 is fitted (thinned evenly to 8, or topped up from the default spread to 3)
  rather than refused, and a placeholder `draft_id` such as "none" beside a new page reads
  as none, on `make_video` too (2026-12-29); **`read_video`**
  gives a video's outline, sizes and asset names and a fresh draft of its page in the pad
  file it names, never the page. A made video's `video_status` names what cheap checks found
  (silent, loud, length, black ends, `video/qc.py`) and asks jerv to watch it before saying it
  is done (`video_status` v4). A page comes in only as text, a recipe or the chat's own draft, and assets only as
  the chat's current manifest: none of the tools takes a blob sha from the model.
  Beside them, **`puppets`** lists the cartoon characters a video can put on screen talking
  (Tinker Tom and Scout, then the owner's kept ones) and **`generate_puppet`** draws a new one
  from words as a draft (`agent/puppettools.py`, `PUPPETS_PLAN.md` §4; `puppets keep=true`
  keeps a draft the owner wants past its day). `puppets show=true` posts the cast as the
  `puppet_cast` card (default false: data only), and `generate_puppet` posts the drawing
  talking as `puppet_draft`, with Keep and Try again (default true; `show=false` is data
  only); a
  saved puppet's id goes into `make_video`'s presenter or puppet recipe and `check_video`'s
  presenter. `puppets look=true` renders one through the htmlrender sidecar so Jerv judges
  its own drawing (the picture for a model that sees, a separate `agent.vision` read in
  words otherwise) and redraws it with `generate_puppet start_from` until it is right;
  `puppets name` renames a saved one.
  Its URL-sourced
  sibling **`analyze_stream`** reads a video **URL** — a live stream or an on-demand
  video — the same way, resolving it with yt-dlp and sampling frames (+ optional audio)
  with ffmpeg; because that URL is model-supplied and off-box, it is a second sanctioned
  outbound leg with its own egress discipline (below), dropped from the registry unless
  **both** ffmpeg and yt-dlp are present (docs/archive/STREAM_ANALYSIS_PLAN.md). A short
  grab (`single`, or a `window` of the ~10 s default or less) runs in-turn; a whole-video
  (`full`) or longer `window` pass is minutes of work (a live window is read in real time,
  its frames and audio legs side by side, and the card counts the recording along), so it
  **defers** — the tool kicks a background job, the turn
  **ends** behind a live `task_status` card, and the finished analysis auto-resumes into
  the chat (the first adopter of the reusable **deferred tool call** mechanism,
  docs/archive/DEFERRED_TOOL_CALLS_PLAN.md). The resume is a short **system notice** — "the
  analysis you started is ready, in your library at <url>; carry on with the owner's
  request" — **not** the transcript: jerv reads the summary/transcript on demand with
  `external_video(action=read)`, so the resume never pastes a wall of text into the chat. That turn
  is driven by a server notice, not owner input, so it's recorded and rendered **answer-only**
  (no user turn) — the answer stands on its own after the analysis card, never a pseudo-owner
  "guest blurb". The resume fires whenever the card next sees the job `done` — including a
  reopen after it finished off-screen — and a single server-side claim
  (`media_analysis_results.resumed_at`) makes it exactly-once, so a job that completes while
  nothing is watching still resumes and a reload never double-prompts. When no card ever
  mounts to claim it (a headless **Task** run, or a chat never reopened), a server-side
  backstop folds the same notice into the next turn of that session, claiming it so it still
  lands exactly once — so the request is answered from the analysis rather than by re-checking
  the channel. In full mode the transcript comes from the
  **provider's own captions** when the video carries them (`jbrain.captions` fetches +
  parses YouTube's `json3`/`vtt` over the same egress-guarded, size-capped leg) — instant,
  whole-video, and drift-free — falling back to the local whisper pass otherwise; a
  `captions` preference (`auto`/`off`/`only`) lets jerv force a whisper re-run, and the
  card notes which source produced the transcript.

  **Seeing a specific still — the visual-QA tools** (docs/plans/VIDEO_IMAGE_TOOLS_PLAN.md).
  The analyze tools give a text *caption* of a whole clip; three tools let jerv work with a
  single **image** it can re-examine and compare. **`grab_frame`** extracts a still from a
  video (a URL or an attachment) at a `seek` timestamp and persists it as a first-class chat
  image, returning an `image_id` (an optional `question` runs the vision read inline, grab-
  and-look in one hop) — the "screenshot the video at this moment" step, and the fix for a
  question like *"what module is on screen at 2:44?"* that a whole-clip caption can't answer.
  **`fetch_image`** fetches an image **URL** through the same SSRF-guarded fetcher (validating
  the bytes really are an image) and persists it — jerv's only way to *see* a picture on the
  web, since `web_fetch` returns page text and strips images. **`compare_images`** takes a
  **list** of image ids (grabbed frames, fetched web images, attachments) and answers a compare
  prompt with one vision call, always showing the owner a **side-by-side** of exactly what it
  compared — so a visual verdict is never a claim the owner can't check. The intended chain for
  *"is the module in this video the same as the one online?"* is `grab_frame` the moment →
  `fetch_image` the reference photo(s) → `compare_images` their ids; grabbed/fetched stills are
  owner-only `generated_images` rows (a `provenance` stamp keeps them out of the gallery), and
  each tool takes `show: false` to suppress its card when it's only an intermediate step — the
  same suppression `analyze_video`/`analyze_stream` now accept for a mid-reasoning read.
  **`save_file`** (`agent/savetools.py`) keeps a picture or file from the web in the chat's
  Artifacts for the work (photos for a video, a soundtrack, a clip, a PDF), where `fetch_image`
  is for looking. Through the same provenance gate and per-hop SSRF guard (`WebFetcher.
  fetch_file`, capped at the owner's 100 MB upload limit, a cut body refused rather than kept,
  five minutes at most), it files a picture as a `web_fetch` chat image and shows its card
  (unless `show: false`, below), so `video_assets` `pictures` and every image tool take its image_id; any other file
  becomes a chat attachment of that chat, filed exactly as an upload is (the upload
  allowlist, the session's firewall domain, `TurnAttachmentRepo.session_write_context`), its
  type read from its bytes, never from the server's word alone (an SVG is kept as `text/plain`,
  never as a picture the app would draw, since it can carry script), and shown as the `saved_file`
  card, so `video_assets` `audio` / `clips`, `transcribe`, `watch_video` and `grab_frame` take
  its attachment_id. The shelf and jerv's artifact fold key it `att:<id>` with origin `web`,
  `name_artifact` finds one saved earlier in the same turn, and a turn's plan claims it as its
  work. Given a web page instead of a file, it saves nothing and lists the pictures and media
  files the page shows or links (largest `srcset` candidate, `og:image`, file links by
  extension; `htmltext.page_media`, at most 30) with the page's captions framed as data, since
  `web_fetch` strips images and jerv could otherwise only guess at an image's address.
  A save that didn't happen (a 429, a refused type, a file too big, an unseen address) comes
  back as `ToolOutput(failed=True)` with the brief "nothing saved": its step row reads failed
  instead of ticking "Saved from the web" (owner 2026-12-19, looking in Artifacts for a
  picture Wikimedia had rate-limited), while the model still gets a plain result, so retries
  after a 429 never count toward `max_consecutive_tool_errors`.
  `show: false` (owner 2026-12-21, gathering pictures for a report: "you can just save it
  right to the artifacts without spamming") keeps either kind with no card in the chat: the
  view is still returned, its data marked `shelf_only: true`, because the Artifacts shelf is
  folded from the transcript's views (`collectArtifacts`) and a save with no view would be
  kept but never listed; the bubble skips it (`isShelfOnly`), as it skips a plan. Only a
  literal `false` hides the card.
  **`image_search`** (`webtools.image_search_tool`, `SearxngClient.search_images`) is where a
  real photo is found: SearXNG's `images` category (Google, Brave and Qwant images, Openverse,
  Flickr, Unsplash, Commons; Bing and DuckDuckGo images are off for the same reasons as their
  web engines) returns each picture's direct `image:` address and its `page:`, folded to one row
  per image and spread round-robin across sites before the limit, so one prolific index can't
  fill the list; `exclude_sites` drops a host by page or file. Research helpers and reviewers
  hold it too (`RESEARCH_TOOLS`): on 2026-12-24 image helpers had only `web_fetch` and read
  Commons pages one by one. They report the addresses; fetching or keeping a picture stays a
  builder's. Before `image_search`, jerv's only road to an image file was a page that names its own files, in practice Commons alone, and on 2026-12-19 a
  sheepshead photo hunt went from one `upload.wikimedia.org` 429 to the next (owner: "it was
  only searching one website"). The other half of that fix is `agent/host_throttle.py`: the
  first 429 a host gives `fetch_image` or `save_file` in a turn puts it in
  `ToolContext.throttled_hosts`, the result names another site (or `image_search` with that
  site excluded), and later fetches on that host this turn are skipped without a request
  ("skipped · host rate-limiting"). A reminder's turn starts with an empty set. `wait` and
  `reminder` no longer use a Wikimedia retry as their example. That memo is per turn, and a
  helper's turn is its own. On 2026-12-24 three image helpers on one page read Commons and
  Wikipedia pages with `web_fetch`, and every one came back `429 We suspect this request is
  automated: please respect our robot policy`: Wikimedia's bot filter refusing the browser
  User-Agent the fetcher wears, not a volume limit (about ten requests in seven minutes). Each
  refusal then climbed the recovery ladder (reader, the on-box solver, Tavily), 25 to 70 s a
  page, which is what ran the helpers out of time. So every direct fetch to a Wikimedia host
  now goes through one process-wide gate in the fetcher (`web/wikimedia_gate.py`, per hop in
  `WebFetcher._send_one`): an honest `JBrain2/<version> httpx/<version>` User-Agent (no
  contact, which would name the owner) with no browser headers, at most 2 concurrent
  `upload.wikimedia.org` downloads and 3 page reads (the robot policy's ceilings, a slot
  held until the response is closed), request starts spaced 0.35 s apart per lane, and the first 429 benching that lane for every caller until
  its Retry-After (30 s without one, clamped 5 to 900 s). A Wikimedia 429, sent or refused
  from the bench, is a `RateLimitedError`: final, so the ladder does not re-fetch it in a
  browser costume, and never put on the 24 h skip list, since the bench ends on its own. A
  bench under 5 s is waited out, and a queue that stays full for 30 s is a transient
  `RateLimitedError`, final too.
  The gate lives in the one `WebFetcher` of the api process.

  **`web_fetch` results are remembered across turns.** A jerv chat carries only text
  between turns (a tool result normally dies with its turn-loop), so a follow-up "keep going"
  used to re-fetch the top of a page and lose its paging place — the failure that produced
  repeated, fabricated YouTube-transcript sections. A `web_fetch` (incl. its YouTube caption
  view) now persists its **full** text as a session-scoped **tool artifact** — the heavy text
  content-addressed in the blob store, the row (`app.turn_tool_artifacts`, migration 0151)
  carrying only metadata + a paging cursor, `domain_code`-firewalled exactly like a chat
  attachment (jerv → `general`). Each later turn re-injects a compact **DATA-framed reference
  line** (id + url + how far read) in the volatile suffix — never the text — and the
  `web`-gated **`read_artifact`** tool pages the *cached* text from the remembered cursor, so
  jerv continues a long transcript section-by-section (or re-reads a page) with no network
  re-fetch and no lost place. The store is a generic, opt-in base (`ToolArtifactRepo`); `ocr`
  and `gmail_read` are the next intended clients (`docs/plans/CROSS_TURN_TOOL_RESULTS_PLAN.md`).

  **A chat's artifacts can be named, noted and marked Final or Source**
  (`agent/artifact_labels.py`, owner 2026-12-16: a chat with many renders lost track of which
  was the keeper; 2026-12-17: one keeper star couldn't tell the result from its parts). The
  Artifacts panel folds its shelf from the transcript in the browser, so jerv had no list of a
  chat's artifacts at all and could find an earlier image only by its id in an old tool result.
  `chat_artifacts` folds the same shelf on the server under the panel's own keys (`img:<id>`,
  `music:<id>`, `genvideo:<id>`, `video:<id>`, `crops:<id>:<label>`, `report:…`, `doc:<title>`,
  `att:<id>`), and a **label** (`app.artifact_labels`, migrations 0316 and 0320: name, note,
  role, source link, one row per chat and key, `domain_code`-firewalled like a tool artifact)
  hangs off that key, so the panel and jerv share one label. A label's **role** is `final`
  (the finished piece) or `source` (an approved part a final was built from, its
  `source_for` naming the final's key; a key, not a foreign key, so unmarking a final leaves
  its sources pointing at a plain artifact); no role is a draft. The table checks the role;
  the repo keeps a link only on a source and makes any linked label one. **`name_artifact`**
  sets the fields it is given (an empty string clears one; `role: none` makes a draft; a label
  cleared of everything is deleted; an old `keeper` argument still means final); it takes a
  key, an id or an 8+ character id prefix, for the artifact and for `source_for` alike
  (ambiguity is refused, never guessed; a bare image prefix prefers the image over its crop
  set; a link to itself is refused, and a link to a final not yet marked says so) and also a
  picture, track or video made earlier in the same turn, which is not stored yet. The prompt
  tells jerv to mark a finished piece final and each approved part it was built from a source
  for it, leaving drafts unmarked. **`find_artifacts`** lists the chat's artifacts newest
  first, filtered by words in the name, note or title, by kind, by plan, by role, or to one
  final's sources (`source_for`). A chat with any label gets a DATA-framed **"Named
  artifacts"** block in the volatile suffix (finals, then sources, at most 20); a chat without
  labels gets nothing, so its prompt is unchanged. The owner's side is
  `GET`/`PUT /api/sessions/{id}/artifact-labels` (`role` is `""`, `final` or `source`; a
  link with another role or to itself is refused, and an old PWA's `keeper` still means final).

  **A fetched address must have come from somewhere** (`agent/url_provenance.py`, owner
  decision 2026-10-08). Asked for a file in one of the owner's repos, jerv's first `web_fetch`
  went to a signed Alibaba OSS temp-file link that appeared nowhere in the chat — the local
  model regurgitating a URL shape from training data; it 403'd and cost 12.8 s (challenge
  solver included) before jerv built the right github.com address. So both: the prompt says
  never to type an address from memory (`agent-jerv-v63`), and the tools enforce it. A
  model-supplied URL — `web_fetch` (every path: GET, POST, YouTube, the GitHub reader),
  `fetch_image`, `browse`'s `start_url` — is refused, with no network call, unless its
  **registrable domain** (`browse_gate.registrable_domain`, eTLD+1; `githubusercontent.com`
  folds into github.com, `youtu.be` into youtube.com) has already appeared in the
  conversation: in an owner (or other user-side) message, or in any tool result — search
  hits, fetched pages' final URLs and listed links, `read_artifact`, the GitHub reader's
  links, a sub-agent's report. The model's own prose never counts. There is no always-allowed
  site: github.com opens once any github.com link has appeared. The refusal is a plain result
  ("Refused: this address didn't come from the owner, a search, or a fetched page…",
  brief `refused · unseen address`) that records nothing — no dead-URL memo, no skip-list
  entry, no browse opening — so the same URL goes through once its site turns up. The set
  lives on `ToolContext.seen_sites`, built per run by the agent loop from the conversation it
  was handed (history included) plus `seen_seed`, the stored results and cited URLs of every
  earlier turn (`history_replay.Entry.provenance`, so a compacted turn's sites survive its
  stub; seeded first, so when the bound of 4,096 sites bites, old results fall out and the
  owner's current message stays), and grown by each tool result as it lands — less any
  argument string of the call that names a site (`without_echoes`), because a zero-hit
  `web_search` repeats its query and searching an invented URL would otherwise open it. A
  spawned sub-agent starts from a copy of its parent's set, not from the brief the parent
  model wrote (a brief naming an unseen host does not open it); only a parent with no set
  leaves the child to scan its brief. A plan continuation, whose
  conversation is model-written plan text, seeds from the chat's stored transcript
  (`history_replay.transcript_sites`). Names compare in punycode, so `bücher.de` and
  `xn--bcher-kva.de` match. An IP literal, a dotless host (`localhost`) or a private suffix
  (`nas.local`) counts only from the owner's own words, never a tool result; the fetcher's
  SSRF guard is unchanged and still decides whether a private address is reachable. No site
  is blocked as such — the incident's `aliyuncs.com` is refused only because nothing produced
  it. The GitHub reader's internal fetches (codeload, the API) never pass through the gate.
  Accepted gaps: a tool that transforms the model's text before echoing it (`run_python`
  output) can launder a host in, and a handler driven outside the loop (no set) is ungated.
  `grab_frame`/`analyze_stream`/`external_video` URLs are not gated yet.

  **Paywalled/blocked domains are auto-skipped for 24h.** When `web_fetch` hits a persistent
  hard block on a site (a paywall/subscriber wall, a bot-challenge wall), the **domain** is
  recorded in a global 24h skip list (`app.blocked_domains`, `DomainSkipRepo`): later
  `web_fetch`es of that host short-circuit without a network call, and `web_search` drops its
  hits with a "(N hidden as known-paywalled or inaccessible)" note — never for a 404 (page
  gone) or a transient glitch (`docs/archive/DOMAIN_HEALTH_PLAN.md`).

  **A network-policy block page is final for its page, not its site.** Reddit answers
  automated readers on its search pages and old.reddit with "You've been blocked by network
  security" / "whoa there, pardner!" (live, 2026-12-26), while its thread pages read through
  the solver tier. Whichever tier sees such a page raises `HardBlockError`: no further
  recovery tier, no `browse` opening, and no 24h skip entry (a skip would drop the site from
  `web_search`, which is the way around it). Its message says the page is final and, for a
  Reddit URL, to `web_search` with `sites` reddit.com and fetch a `/comments/` thread link;
  jerv's and the research persona's prompts say the same up front. Reddit's block page asks
  scripts to register for its API, so this is a reading of what works today, not a promise.

  **Reddit reads through its official Data API once the owner's key is set.** With the client
  ID and secret of the owner's own approved Reddit "script" app saved in **Server settings →
  Web search → Reddit** (owner-only `app.settings`; the secret is a
  `SECRET_SETTING_KEYS` row, hidden from the debug console), `web_fetch` answers a Reddit
  thread, subreddit listing (`hot`/`new`/`top`/`rising`/`controversial`) or search URL from
  `oauth.reddit.com` (`jbrain.web.reddit.RedditReader`) before the skip list and every page
  tier: a thread with its comment tree, or a numbered post list with each post's permalink.
  App-only OAuth (`client_credentials`), so no Reddit password is stored; the token is cached
  until shortly before it lapses and renewed once on a 401. Hosts are pinned and the path is
  rebuilt from validated parts, so no model input steers the request. A URL it doesn't cover
  (a user or wiki page, a share link), no key, or an API failure reads the ordinary way, the
  last with a note. **Save & test** gets a token and reads one post. Reddit reviews new apps,
  so the key may not work until Reddit approves it.

  **`web_fetch` reads public GitHub repos from a snapshot** (`docs/archive/GITHUB_FETCH_PLAN.md`)
  — no new tool and no new parameters (owner ruling: jerv's tool list stays as it is). A
  `github.com/{o}/{r}` URL, a `/tree/{ref}/{path}`, a `/blob/{ref}/{path}` (with `#L10-L40` or
  `#L10`) or a `raw.githubusercontent.com/{o}/{r}/{ref}/{path}` is answered by
  `jbrain.web.github.GitHubReader` from the repo's tarball, downloaded once through
  `WebFetcher.fetch_bytes` (so every redirect hop passes the SSRF guard) and indexed **in
  memory** straight from the tar stream — only regular files are read (symlinks, hardlinks,
  devices skipped; absolute/`..` names dropped; binaries listed, never decoded), with caps of
  100 MB compressed, 400 MB uncompressed, 50,000 entries, 1 MB per retained file and 64 MB of
  retained text. The repo URL renders an overview (description, languages and line counts by
  extension, a tree outline, the README, recent commits and releases from GitHub's public
  Atom feeds); a tree URL the whole folder with sizes (not link-capped); a blob URL the file
  with line numbers or just the anchored range, its header naming the file's `language:` as a
  code-fence tag when the extension is unambiguous (`github._fence_lang`; none otherwise —
  a wrong tag colors worse than none), which jerv's prompt tells it to fence quoted code
  with (the PWA renders the numbers as a gutter and colors the rest); `find` on a repo/tree URL searches every text
  file (path, line number, line; bounded, true totals reported; `regex`/`extract` make it a
  pattern; run off the event loop with a per-match timeout, 2,000-char lines and a 3 s budget,
  past which it says it stopped early), while `find` on a file keeps the ordinary jump-to-keyword. Each view is windowed and
  presented by the same `window_text` → `_present_result` path as any page, so `offset`,
  `outline`, the citation chip and `read_artifact` behave identically. No `api.github.com` (60
  requests an hour per IP, shared) and no token — private repos read as missing. The default
  branch is resolved without the API: `github.com/{o}/{r}/archive/HEAD.tar.gz`, then codeload
  `HEAD`, `refs/heads/main`, `refs/heads/master`; the commit comes from the tarball's pax
  header and the branch name (display only) from the repo page. A ref with slashes
  (`tree/feature/x/src`) is resolved by trying the splits shortest-first (`feature`, then
  `feature/x`, at most four segments), a codeload 404 moving to the next. Snapshots are cached
  per process by `owner/repo@ref` for 30 minutes (six at most, 192 MB counted as in-memory
  size), every miss for five; concurrent reads of one repo share one download, one snapshot
  is built at a time across repos, and a download has 120 s in all. A raw URL takes the
  ordinary fetch unless its repo is already snapshotted; a listed file the snapshot cannot
  show (binary, over 1 MB) is read raw the ordinary way; a bare `{o}/{r}` with no archive is
  read as a page. A missing/private repo behind a tree/blob URL gets a plain message; any other snapshot failure (over a cap, 403/429, network) falls back to the
  ordinary page fetch with a note — and a GitHub URL never lands `github.com` or codeload on
  the 24h skip list, nor is it short-circuited by it.

  **Research reports stay visible across turns too.** A `save_report`/`news_briefing`
  return is intra-turn like any tool result, so jerv used to lose sight of a finished run and
  deny it happened ("that was only the JSON prompt / it hasn't run yet") even though the report
  was persisted to the library. The report library already persists every run, so it takes the
  *reference* half of the mechanism only (no artifact store): each turn re-injects a compact
  DATA-framed pointer to the reports produced this session (title + id + source count), read
  back with `research_report(action=read)` — so a finished run is never mistaken for an unrun prompt.

  **`analyze_image` also returns the text.** Beyond describing what an image *shows*,
  `analyze_image` now hands back the image's **verbatim text as Markdown** (headings, tables,
  lists preserved) appended after the description — so a screenshot or document comes back with
  both a reading and its exact words in a single call. It does this with a **second vision pass**
  (the `vision.ocr` route + budget, a Markdown transcription prompt), gated by the on-box
  RapidOCR sidecar used purely as a fast CPU **text detector**: RapidOCR runs concurrently with
  the description and, only when it finds text, the verbatim pass runs — so a text-less photo
  never pays for one. With no detector wired the tool stays description-only; a
  configured-but-unreachable detector degrades to running the pass anyway (its prompt self-gates,
  emitting nothing when there is no text).

  **A vision-capable turn sees the image directly — it does not delegate to describe it.** The
  same `supports_vision` gate that keeps an attachment's bytes inline for a vision-capable
  `agent.turn` model (including the omnibox's per-conversation pick) now also **words the
  attachment note**: when the model can see the bytes the note tells it to describe and reason
  about the image itself and reserves `analyze_image` for OCR/verbatim text;
  only a text-only turn (bytes dropped) gets the "pass the id to `analyze_image`
  to look at it" pointer. jerv's persona prompt defers to that per-turn note instead of a blanket
  "you can't see images." This kills the self-contradiction a vision model otherwise showed —
  claiming blindness while describing the image in the `analyze_image` args — and the redundant
  vision round-trip it paid for. And when `analyze_image`/`compare_images` *are* the right call
  on a vision-capable turn (an image the model can't see this turn, e.g. an older attachment
  pulled by id), the read now **reuses the conversation's own model** (`chat_images.vision_read_spec`
  passes the per-conversation pick as the `agent.vision` `spec_override`) instead of the separate
  `agent.vision` route — so it no longer forces a residency **model swap** on this memory-bound
  box (the cold-load that read as a slow analyze_image). A text-only turn still delegates to the
  dedicated vision route, which is the point. Video and audio always route to their tools
  (`analyze_video`/`analyze_stream`/`transcribe`): the pipeline never feeds frames or audio
  inline, so a "video-capable" model's native video support does not apply to the top-level turn.

  **A recent image stays in view, ANCHORED at its own turn in history — no re-attach, no tool
  call, no per-turn re-encode.** Outside jerv (whose history replays its tool results, `../plans/TOOL_RESULT_REPLAY_PLAN.md`) history is otherwise text-only, so a follow-up like
  "re-evaluate the picture" would have no image in context and fall back to `analyze_image`.
  On a vision-capable turn the endpoint re-fetches the persisted bytes of images from
  **every** earlier user turn, with no time or turn window (owner, 2026-12-13): dropping an
  anchored image rewrites everything after it and forces a full re-read of the conversation,
  which a 15-minute window did on nearly every turn of a fast photo chat. The only cap is
  `transcript_store.carry_image_cap` (what fits a quarter of the turn model's context at the
  worst-case 4,096 tokens an image: 64 on a 1M window), cut oldest-first in chunks of a quarter
  of the cap — and inserts each as its own user message DIRECTLY
  AFTER its attaching turn in history, byte-identical every render. The ATTACHING turn
  itself already renders in this shape: its question text is spelled exactly as the client's
  next-turn history entry will spell it (the id-reference suffix is a shared format —
  `attachment_content.decorated_history_text` mirrors the PWA's `historyContent`, a cache
  contract), followed by the anchor message with the bytes, with the volatile remainder
  (PDF/text blocks, hints, a pointer at the question) on the final message — so even the
  FIRST follow-up reuses the image from cache instead of re-encoding it. PDF-page renders
  are not anchored and ride a trailing message after everything the turn records. A short video jerv's model can
  watch (within the 64k-token inline budget, `../plans/NATIVE_VIDEO_PLAN.md` §5) is anchored
  the same way, earlier clips under their own `inline_video.carry_video_budget` (a quarter of
  the context) cut in chunks like the images, its transcoded clip and note re-read from the attachment row so they are
  byte-identical every render; the client decorates video attachments under the same marker,
  and an unmatched video turn is not carried on the tail. The anchor matters for the
  local KV cache: llama-server matches a media chunk by content hash + position, so an anchored
  image is vision-encoded once and then rides the cached prefix, where the earlier design
  (re-injecting on the volatile tail) re-paid the whole encode every turn — the ~35 s
  "Reading your prompt" the owner watched on 2026-08-23. The attaching turn is found by
  matching its stored text against the client-supplied history; a turn that can't be matched
  falls back to the old tail injection so the image is never silently dropped. Excludes ids
  already attached this turn and honors the per-turn image budget; bounded by
  `transcript_store.carry_image_cap` / `trim_carried`, on the local route an allowance of its own rather than what the turn's own attachments leave (a cloud route keeps the shared 20-image ceiling: Anthropic refuses full-size photos past 20 a request); images only (a re-injected PDF's
  pages would be heavy). A tool *result* cannot carry an image back on the local stack — only a
  user message can (llama.cpp serializes tool messages as text) — so this anchor is the only
  native way to keep seeing a prior image; a `view_image`-style tool is not viable there.

  **`ocr`** (`../plans/RAPIDOCR_PLAN.md`) remains the deterministic, verbatim counterpart: it
  reads the **exact text** out of an attached image or PDF via the on-box RapidOCR sidecar — no
  vision model, no interpretation, no model swap, so it never invents or paraphrases text the way
  a model reading can. jerv prefers it over `analyze_image` when it needs a
  **hallucination-proof** transcription with no description, or the text of a **scanned PDF**
  (which `analyze_image` does not read). On a PDF it OCRs only the pages with no text of their
  own, so a scanned plate in a book costs one page; a PDF of at most 200 pages with text on
  every page gets a pointer to `read_pdf` instead, and past 200 pages it says which scans it
  cannot reach. It
  reads no KB data and surfaces no card — jerv reports the text directly.

  **An attached PDF's own text** (owner, 2027-01-02: a 340-page book reached jerv as its first
  ten pages, and jerv spent minutes OCRing the rest). The attaching turn carries the text of the
  first `MAX_PDF_PAGES` (10) pages, a picture of each of those with no text of its own for a
  turn that sees pictures (in a message of its own after everything the turn records, with any
  image carried unanchored from an earlier turn: the replay never shows such a picture again,
  so a follow-up's prompt diverges only there, where one in the owner's message, ahead of a
  book, re-read the book), then the text of the pages after them
  as far as the turn's window has room for (`attachment_content.pdf_text_budget`: half the
  window, less what the chat already fills and a 32k headroom, at 3.5 characters a token, with
  a character past ASCII costed five by `pdfpages.text_cost`). A whole book goes in on a 1M
  window; a small model gets its first pages, and a note names what is left with the call that
  reads on. **`read_pdf`** reads an attached PDF of this chat by page range (`first_page`,
  `last_page`), as much per call as the room left in the turn's context (`ToolContext.context`,
  which the loop updates after each step and each read adds to at once), and says where and
  why it stopped (a turn with no room left reads nothing and says to go on next turn); a
  persona without the tool is told only what it was shown; pages with no text of their own and no picture shown are named for `ocr`. The inline text and a
  turn's `read_pdf` results each stop at `MAX_PDF_TEXT_CHARS`, so the turn's replay record stays
  under `chat_replay.MAX_WIRE_CHARS` and the follow-up keeps the book. The file is untrusted:
  the text past the pictured pages, and every `read_pdf`, is read in `pdfpages`' isolated worker
  (its own process, memory-capped, stopped at 20 s with what it read, killed at 30 s), each page
  cut at 20,000 characters.

  The RapidOCR engine behind `ocr` also backs the ingest OCR
  cross-validation, the `analyze_image` text-detector gate, and the jcode sandbox's always-on
  `ocr` shell helper (bridged through the api, like `web-search`).

  **`check_ai_image`** and **`check_ai_text`** (is this picture, or this writing, AI-made?)
  are removed with their on-box `aidetect` sidecar (owner 2026-12-16, "not useful enough"):
  a current model's short story scored 1% and a real photo with AI-painted additions 6-7%,
  and old chats keep their steps.

  **Web citations.** jerv cites a web claim with an inline `[^n]` footnote marker
  (the same convention the curator uses for notes), numbered across the turn's
  calls the way the PWA numbers them (per call its notes, then its web sources, then its
  entities). The model is not left to count: on an owner's root chat turn
  (`ToolContext.cite_sources`) every result with web sources ends with each page's exact
  marker (`loop.source_marker_note`), model-only like the `[=n]` note. Told to count, jerv
  numbered only the pages it fetched, and its cites landed on unread search rows
  (2027-01-01). A marker with words after its number (`[^2 source list]`) still renders
  as that source's chip. Each call surfaces a
  structured **`WebSource`** (the real URL it reached — a search hit's URL or the
  fetched page's final URL — never a string parsed from the model's prose), carried
  on the tool-result event beside the model text. The PWA renders each `[^n]` as a
  tappable **favicon** that opens the page. The favicon is fetched and cached
  **on-box** (`/api/agent/favicon` → `web/favicon.py`, behind the same SSRF guard as
  `web_fetch`, raster-image-only) and served from a same-origin route, so the answer
  triggers **no render-time external load** (invariant #9): the client only ever
  talks to our API, which does the controlled fetch from the source host.

Tool gating layers on top of read-scope: the registry offers a tool only if the
agent's allowlist admits it *and* the session holds its domain. The internet tools
are a new **`web` permission class** that is **opt-in** — never offered to the
default knowledge agent (so `curator` never gains arbitrary web access), only to an
agent that explicitly allowlists it (`jerv`). The allowlist is enforced **at
dispatch**, not just visibility: a tool the agent wasn't granted is refused even if
the model names it (a slip or an injection), so the boundary is structural, not a
prompt suggestion.

**An allowlist is also a prompt, so it must not carry dead entries.** Every name in a
persona's allowlist spends context on that persona's every turn, and the model reads it as
an offer. Two rules follow. (1) *A tool whose every call from this persona would refuse
does not belong in its allowlist.* The case that motivated the rule was the old
`decompose_research`, a task-agent affordance that refused at depth 0 yet sat in `JERV_TOOLS`
purely so the parent⊆child clamp could pass it down. (2) *A tool's prose may only
steer to tools its holders actually hold.* The case that motivated it was the retired chart
pair: `render_bars`' description sent the model to `render_chart` for a time series, so
granting one without the other pointed jerv at a tool it could not call. Where prose
must mention a tool a reader may not hold, it is phrased conditionally ("if it is in your tool
list") rather than as a bare cross-reference.

**The web exception to #9, and why it's bounded.** `jerv`'s `web_search`/`web_fetch`
run **directly**, not as staged egress Proposals — the deliberate, owner-approved
relaxation of "every off-box call is staged" (#9) that makes a chatbot feel like a
chatbot. The bound is the sandbox, not a promise: `jerv` holds no knowledge-base
tools, so there is almost no personal context to ride along into a query or a
fetched URL. The one deliberate exception is the **`current_location`** tool — a
`web`-gated, jerv-only on-box read returning a place name only, never a coordinate,
which jerv's prompt forbids volunteering or putting in a web query/URL; the owner
accepted this narrow location-into-jerv flow when enabling it. The owner's statistics
(`read_food_log`, `read_weight`, `read_sleep`, `read_heart_rate`; `general` since
FOOD_TRACKER_PLAN F5) are the second: data jerv may read and must keep off the web, which their
sidecars say in so many words. The ambient date/time
is non-personal. Search still goes through a **self-hosted SearXNG**
instance (pinned base URL from config, query text only) — local-first like the
on-box geocoder, so a search leaves the box only as far as SearXNG's own upstreams.

**`browse` — a page that must be used** (`../plans/BROWSER_AGENT_PLAN.md` B1). Some pages show
nothing until a visitor makes a choice — a cinema that reads "Please select a location" until a
theater is picked and keeps the pick in browser storage, a tab, a filter, a date picker — and
some are JavaScript shells no fetch tier can render. `browse(goal, start_url)` hands ONE goal
to a sub-agent that drives the `browser` sidecar (Microsoft's playwright-mcp) one action at a
time, through the adapter under the `browse.step` task (which follows agent.turn's model and
runs in a Flash-Next slot of its own, `browse`, so it never evicts jerv's prefix and a research
agent — often the caller — never evicts it mid-run). The design is the Rule of Two:
- **One loop, the fast one** (`../plans/BROWSER_FAST_LOOP_PLAN.md` L1). Its prompt
  (`agent/prompts/browse_fast.prompt`, thinking off — L0 measured the cap barely
  moving time and budget 0 never worse) offers ONE tool, `act` (`agent/browse_act/act.tool`):
  up to five commands (`click`/`select`/`type` on an element number, `enter`, `goto`, `read`,
  `back`, `done`). The page is the **indexed view** (`agent/browse_index.py`): each actionable
  line led by a per-run number bound to its ref, role and name on that document (a number
  never changes meaning; it acts only while its element is on the latest page; back on a page
  is a new document with new numbers), long text clipped to 200 characters, runs of identical
  controls collapsed (the count line lists their numbers), full text via `read`. Commands run in order through the B1 gate below,
  unchanged; before each command after the first the host settles (0.3 s), looks again, and
  re-finds a re-rendered target by role + name on the same document only — the batch stops on
  a refusal, a missing or changed target, a browser error, or a move to a new address (a click that opens a new tab switches to it
  only when its address passes `check_url`, else closes it), and the
  model reads back each command's line, the commands not run, and the page. A run that starts
  on a page that is not a location picker, and names every place or item the goal names,
  first tries the no-thinking extraction on it and ends
  there if the host verifies it. `done` must be a turn's first command; its value is the
  answer, which the host checks against the page as it is then — verified, that one call was
  the whole end of the run (no `finish` decision, no extraction prefill); otherwise the
  extraction reads the page's full text and its answer is kept (the model's own unverified
  answer only when the extraction finds nothing; `done` with `NOT FOUND: why` is a give-up).
  This is the only loop: the B1 loop and its Settings switch (`browse_loop`) went in the
  settings sweep (W3); a stored `browse_loop`, or a `loop` in a debug `/browse` body, is ignored.
- **Fetch first, enforced by the tools** (`agent/browse_gate.py`, owner decision 2026-10-05).
  `browse(goal, start_url)` is refused with a tool error unless, earlier in the SAME turn,
  `web_fetch` of some page of the same registrable domain (eTLD+1; `www.`/subdomains match;
  after a redirect, the site it ended on) came back `gated`, as a JS shell, thin (whole page
  under the fetcher's 200-character bar), said outright near its top that the browser is not
  supported for WebGL or JavaScript (`unsupported`: "does not support WebGL2", "requires
  WebGL"; a generic "browser not supported" banner does not count), or failed on a hard block (bot wall, challenge,
  paywall, or a host on the 24h skip list). Only `start_url` is checked; later navigation is
  the browse policy's. web_fetch records that verdict from its own result flags on `ToolContext.browser_needed` (per turn);
  the model has no override. Trade-off accepted: a page that fetches fine but hides its data
  behind a click is refused. The refusal says both cases (not fetched yet, or fetched and
  readable) because a bare "web_fetch it first" sent jerv back to re-fetch a page it had just
  read. The debug `/browse` route is not gated. **One browse per site
  per turn:** once a run on a registrable domain came back (any outcome; recorded on
  `ToolContext.browsed` under the start site; a run that errored is not recorded), another on it is refused before
  anything runs, and jerv answers from what it returned. jerv's prompt (`agent-jerv-v58`) says
  to `web_search` for the place's or item's own page first and `web_fetch` it.
- **The sub-agent sees the goal and web pages and nothing else** — its own prompt
  (`agent/prompts/browse_fast.prompt`), no notes, wiki, memory, owner domain or credentials,
  and an `--isolated` in-memory browser profile per run.
- **The host decides what runs** (`agent/browse_policy.py`). The model's one tool is `act`;
  each command maps onto a host action (`browse.COMMAND_ACTION`) and from there onto one of
  six playwright-mcp tools plus the snapshot, with `browser_tabs` called only by the host
  when a click opens a new tab; `evaluate`, run-code, file upload, form fill and cookies are
  unreachable whatever a page says. A number acts only while its element is on the page as
  it is NOW (never a selector) — the host keeps that whole page, whatever the model was shown
  of it; navigation is public http(s) only; typing and selecting go only into search, filter,
  location and date fields and never carry a value shaped like an email or a long number;
  buttons that buy, book, sign in, send or submit are refused (links always pass). This is
  B1's interim rule; B2's risk gate replaces it.
- **Budgets and verification.** 20 steps (ceiling 30), 240 s and 12 pages by default; the
  same batch of commands (`read`-only batches aside) is refused on its third try and ends the
  run on its fourth; six turns that leave the page unchanged end it (`stuck`), as do two
  replies in a row with no `act` call. `done`'s answer is checked by the host itself
  (`browse_policy.facts_on_page`): each line's times, numbers and capitalized words are
  looked up as whole tokens in the page's full text, and the answer is verified only when
  every time and price is found, ≥80% of the rest are, and every line is backed (a bare one-
  or two-digit number is never evidence but must itself be on the page, so an invented one
  sinks its line; a line of small numbers that are all there is skipped). An answer the check
  cannot verify pays for ONE extraction call (`agent/prompts/browse_extract.prompt` — the
  goal and the page's quarantined text, no tools, reasoning effort none, 1,400 tokens, the
  same task and slot), checked the same way; anything still unchecked goes to jerv marked
  UNVERIFIED. The extraction is a fresh prompt and runs after the browser session, with the
  last 30 s of the wall reserved for it (no step starts inside them), so a `done` at the
  deadline is still read. Never a retry; a "NOT FOUND" reply or a failed call ends the run as
  `not_found` with the page text. A run stopped by a budget, a loop, a silent model or the
  reserve with 10 s still left tries the same extraction on its last page and keeps the
  answer only if it checks out. One run at a time; dialogs and file choosers are dismissed by
  the host.
- **Cheaper steps.** The sub-agent's prompt only grows at its end: step N+1's messages are
  step N's, unchanged, plus the action and what it left — so on the hybrid Flash-Next the
  checkpoint llama-server keeps at the end of every prompt covers the reuse, and a step
  prefills only its tail. (B1's first cut shrank each older page to a one-line note, which
  moved the divergence back to the previous page and re-prefilled it every step: measured at
  ~2.2k of 4.6k–8.7k prompt tokens cached.) Growth is kept small: a page the model already saw
  comes back as what changed (`browse_policy.page_delta`; a navigation sends the new page
  whole), a refusal re-sends nothing, and the view is pruned to a 16k-character cap with
  far-off text dropped before controls and the text beside them. Past ~96k characters the run
  starts one fresh, compacted prompt (one full prefill) rather than edit history. The debug
  `/browse` trace reports each step's `prompt_tokens` / `cached_tokens`. `browse.step` runs at
  the engine's one thinking level like every task (Gufo reasoning card; owner, 2026-12-23) with its thinking capped per request at
  320 tokens (the prompt's `config: sampling: reasoning_budget`, sent to llama-server as
  `reasoning_budget_tokens`, which forces the end of thinking at the cap; never sent to a cloud
  model), and once two steps or 60 s remain the
  newest page carries a note to finish now. The extraction hands back the raw facts, one per
  line, with no prose (capped at 4,000 characters — a whole day at a multiplex; an over-long `done` is cut at a line, never refused): jerv writes them up.
- **Quarantined result.** jerv receives fenced plain text (links, images, markup, addresses
  and control characters stripped), the answer last on one line between
  `<<<BROWSE ANSWER BEGIN/END>>>` markers so it cannot forge the host's lines, and citation
  chips built from the URLs the host loaded (only ones that cannot carry a line break), never
  from the model's text. jerv's prompt treats it as quoted data. A run that stops on a budget,
  a loop or a silent model (not a give-up or an error) instead ends with its final page's text
  — the same quarantine, capped at 6,000 characters, labeled UNVERIFIED, on one line
  between `<<<BROWSE PAGE TEXT BEGIN/END>>>` markers — so jerv can answer from the page the
  browser reached rather than fetch it again.
- **The network is the fence**, not the tool flags: the browser sits only on the
  `internal: true` `browser` network, whose one way out is the Squid `egress` proxy, which
  refuses every non-public address and compose service (`SERVICES.md`). Accepted for now: the
  api shares that network, so a compromised Chromium could reach `api:8000` directly; B2
  removes the hop.
`web_fetch` hands off to it: a first page that reads as a location/store picker comes back
flagged `gated` (the 221-character Epic template had cleared the 200-character recovery bar as a
"success"), says so, and — for a turn that holds `browse` — suggests it, as an unrendered JS
shell now does too. It also appends the page's **embedded structured data** to its first
window (`web/structured.py`): schema.org JSON-LD, microdata and framework hydration state
(`__NEXT_DATA__` page props, the Nuxt payload, `__APOLLO_STATE__` and other assigned JSON
state, and a Gatsby page's same-origin `page-data.json` fetched through the SSRF guard),
flattened to `path: value` lines, cleaned of invisible characters, capped at 6,000 characters,
kept across a JS-shell recovery (deep nesting or any parse error is skipped, never failing
the fetch; keys, types and names are reduced to one visible token), and fenced between `<<<EMBEDDED DATA BEGIN/END>>>` as quoted
page data — often the very fact a browser would have clicked to.
The tool is absent from the registry when `JBRAIN_BROWSER_MCP_URL` is empty.
`POST /api/debug/browse` runs the same agent with its full step trace (`../runbooks/DEBUG_ACCESS.md`).

**The owner sees what the browser did: the `browse_trace` step view** (`agent/browse_trace.py`,
PWA `views/browseTrace.tsx`; binding mock `../mocks/browse-trace/a-timeline.html`, owner pick
2026-10-06). The handler returns, beside the unchanged `render_for_caller` text jerv reads, a
`ToolOutput.view` that is a `STEP_VIEWS` member like `code_run`: it renders inside the
expanded "Browsed a site" step, persists on the transcript step (`view`), and replays on
reopen. Both loops fill it. Each run now keeps a `BrowseTurn` per model turn (its reasoning,
the raw call, and the page view the model chose from, full or changes-only, with its title,
size and line count, and the commands the host did not run), and each `BrowseStep` keeps
the page title, the element it acted on (role and name), whether a batch re-found it after
its ref went stale, and the settle before it. The view groups the steps into one rung per
turn, plus the host's own opening rung (with why the run needed a browser at all, from
`browse_gate`) and a closing rung with the answer, the host's fact check and whether the
separate extraction ran (its time and tokens). The plain-language lines ("Clicked “Showtimes”")
are written by the host from the action and the element, never by the model. Everything a page
or the model shaped (titles, element names, excerpts, notes, reasoning, the call, the answer)
passes `browse_policy.quarantine` and a per-field cap before it is stored, and the PWA renders it
as plain text only. The whole payload is capped too (`MAX_VIEW_CHARS`): past it the oldest
turns lose their page excerpts, then their reasoning and calls, then their command detail, and
the view says it was trimmed. None of it enters jerv's context.

**`news` with a `query` (the `news_search` tool before T1) — the current-events twin of `web_search`.** It hits the SAME on-box
SearXNG but with `categories=news` + a `time_range` recency window (day/week/month/year),
so it returns dated article leads from the news engines (Google/Bing News, …) — each with
the article's publish date the general category lacks — instead of the almanac/calendar
pages a date-stuffed general query pulls. It's the right tool for a news brief: recency is a
first-class arg (search by topic, `since` handles the date), and it drops onto the
freely-fetchable outlets a walled major (Reuters/WSJ/Bloomberg — which block even the solver)
can't serve. It shares the 24h domain-skip filter. jerv and its `research` / `review` children
hold it, so any fan can use it; the leads it returns are
still `web_fetch`-then-verify like any search hit. The news engines are enabled in
`deploy/searxng/settings.yml`. A window that comes back empty is retried unwindowed and the
hits are held to the window by their own publish dates (undated ones dropped; the tool says
so): SearXNG skips every engine without `time_range_support` under a window — Google News,
the deployment's dependable news engine, among them — so "AI news, last day" once came back
empty while the only windowed engines left (Reuters, Brave News) were erroring and throttled.

**`science_search` — the scholarly twin.** Same on-box SearXNG with `categories=science`, so
it returns paper leads (title, **authors**, publish date, URL, abstract snippet) from the
scholarly indexes (arXiv, PubMed, Semantic/Google Scholar, Crossref) — the primary-literature
lane research had lacked. Same discipline as the others: rides the domain-skip filter, leads are `web_fetch`-then-verify (arXiv/PubMed pages are open, often a
free PDF), and it's `web`-gated on jerv and its `research` / `review` children (same set as
news_search). Its engines are enabled in the same
SearXNG settings file.

**`web_search` also surfaces SearXNG's zero-click extras.** The general search now reads two
response fields it used to discard — a Wikidata/Wikipedia **infobox** (a knowledge panel) and
**instant answers** (definitions, unit/currency conversions, calculations). When present they
lead the reply above the (still-unverified) result leads, as a direct answer the model can use
without a `web_fetch` — framed to verify anything load-bearing, since they're third-party data.
`web_search` also takes an optional `since` recency window (the same `time_range` filter news
uses), for a general query that wants recent results without forcing the news category —
**and a window that comes back empty is retried once WITHOUT it**, with the widened result
labeled so the model knows what it is reading. A window is far more destructive than it
looks: SearXNG skips every engine lacking `time_range_support` outright (on this deployment
that drops **wikipedia**, the infobox source, so the knowledge panel goes with it; Bing, the
other one, is now off altogether), and the survivors filter on when a page was **published**, which blanks
any query about an evergreen page. Measured live on 2026-09-01: nine `since="day"` searches
for local cinema showtimes returned zero results each while the same query with no window
returned ten — the agent spent the whole turn rewording a query whose wording was never the
problem. The tool description now says `since` filters the publish date and not the subject,
and an empty reply names the windows already tried.

**Per-engine health is logged, not reconstructed.** Every SearXNG JSON response carries an
`unresponsive_engines` list — the engines that failed THAT query, with a reason — which the
client used to discard. It is now logged as `web.search_engines_down` (read it with
`scripts/debug-connect.sh logs api`), carrying the engine list, the category and the
`time_range`, but deliberately **not the query text**: which engines are blocked is
independent of what was asked. Without it, "which engines are down" means tailing the searxng
CONTAINER log and correlating error lines against search volume by hand — how the 2026-09-01
investigation had to proceed, and it read Brave as dead when Brave was answering 29 of 31
searches. The distinction that log cannot make is the one that matters: an engine failing on
**every** query is blocked (DuckDuckGo — its engine raises `SearxEngineCaptchaException(
suspended_time=0)`, and SearXNG's fallback is `if suspended_time is None`, so the 0 stands and
the engine is never benched), while one failing twice inside a burst is merely rate-limited and
back within minutes. Note SearXNG has **no** escalation on consecutive failures to lean on:
`SuspendedStatus.continuous_errors` is incremented and reset but never read, and the suspension
is a flat per-error-type constant. Escalating a repeat offender is therefore ours to build if
the logged data shows it is worth it — and the data is the point of logging it first.

**SearXNG answers first; Brave, then Tavily, back it up; a crippled search is said out loud.**
(Order changed 2026-10-04, `../plans/BROWSER_AGENT_PLAN.md` B3; Tavily had been first since
2026-10-03.) The 2026-10-03 Titusville cinema turn is why there is a backstop at all:
DuckDuckGo, Brave, Qwant, Startpage and Mojeek were all CAPTCHA'd, 429'd or 403'd from the box's
residential IP, so Bing alone answered — and ranked Epic Games, getepic.com and epic.org above
"Epic Theatres Titusville" on twenty rewordings in a row, while the failures lived only in the
searxng container log. A general `web_search` (`SearxngClient.search`) now asks the on-box
SearXNG first, because it is free; when SearXNG **errors**, comes back **thin** (fewer than
`THIN_RESULT_HITS` = 3 hits, or the caller's own smaller limit) or **degraded** (below), it asks
**`BraveSearch`** (Brave's Search API — its own index, from Brave's IP), then
**`TavilySearch`** (Tavily's hosted Search API, on the **same live toggle + key as the Tavily
fetch tier**, so its panel governs both), and the first tier with hits answers; `source` says
which (`searxng` / `brave` / `tavily`), and SearXNG's infobox / instant answers ride along. When
every tier that was tried failed, SearXNG's thin result is returned with `hosted_failure` naming
each reason; when SearXNG errored and no tier answered, its error is raised. Each tier keeps its
own one-hour cache, so a research fan's repeat costs neither SearXNG's upstreams nor a metered
query. News and science stay on SearXNG's category engines.

**Brave is metered, so it is budgeted per calendar month.** The owner sets the key, an on/off
toggle and a **monthly query budget** (default 900, leaving headroom under the ~1,000-query free
monthly credit; 1–100,000, no "unlimited") in the PWA's **Brave Search** Settings panel
(`api/brave_settings.py`, `OwnerDep` on every route; the stored key wins over the
`JBRAIN_BRAVE_API_KEY` fallback and is never returned). Each request is counted BEFORE it is sent
in owner-only `app.settings` (`brave_usage`, `{"month": "YYYY-MM", "count": N}`, UTC) under an
in-process lock (`BraveUsage.reserve` — one API process owns web search), so concurrent searches
cannot overspend; another month's record reads as zero, which is the rollover. At the budget
Brave is skipped silently until the month turns. **The count resets on the 1st (UTC), but Brave's
free credit may reset on the account's billing date instead**, so the two windows can straddle —
which is why the budget should stay under the free credit (the 900 default leaves that margin).
Brave's failures map to what they mean next: 401/403, a bare 422, or any `*TOKEN_INVALID*` /
`SUBSCRIPTION_TOKEN*` code = the key is rejected (verified live 2026-10-04: a bad token is a 422
`SUBSCRIPTION_TOKEN_INVALID`; skipped until a different key is saved); a 429 `RATE_LIMITED` (or
with no readable code) = rate-limited, this query only; 402 or any other 429 code = the plan's
credit is spent (skipped for the month); anything else = that query failed. Only the status and
Brave's error `code` are logged. Key and credit failures are stored as `brave_last_error` and
shown in the panel until the next success or a newly saved key, and the panel's status reflects
what the process has learned (`blocked`: `key_rejected` / `credit_spent`). With hosted tiers
behind it, SearXNG gets `SEARXNG_CHAIN_TIMEOUT_S` (8 s) rather than 15 s, so a hung instance
doesn't stall every search; if it errors and every tier fails, the raised error names each
tier's reason. The panel's **Test key** spends
one real, counted query (`POST /api/settings/brave/test`) and says so.

On SearXNG's own results `SearchResult` carries `engines_down` / `engines_answered` (the latter
off each row's `engines` list) and is **`degraded`** when engines failed and at most one
answered; a degraded result is **not cached**, sends the search on to the hosted tiers, and — if
none of them answers — the agent is told: `SEARCH DEGRADED: … rephrasing will not fix it`, naming
the failed engines, and, when the hosted tiers failed, why (`the box's own engines came back thin
and the hosted search tiers failed — …`). DuckDuckGo is **disabled** in
`deploy/searxng/settings.yml`: it CAPTCHAs every query from this IP and is never benched
(`suspended_time=0`).

**`web_search` exposes Tavily's controls (tool v5; v6 rewords only the search note), per Tavily's own best-practice guide.**
`sites` / `exclude_sites` (Tavily `include_domains` / `exclude_domains`, up to 10 bare domains,
normalized from whatever URL the model writes), `exact` (`exact_match`: only pages containing
the query's double-quoted phrase — the fix for a proper name buried under look-alikes, which is
what "Epic Theatres" vs Epic Games was), and `depth` (`basic`, 1 credit, the default; `advanced`,
2 credits, sent with `chunks_per_source: 3` so a niche or local query gets each page's most
relevant passages). Every Tavily search also asks for `include_published_date` (free), shown on
each lead. The tool prose teaches the economics — every search spends a monthly allowance, so
two misses mean change approach (`exact`, `sites`, `depth`, or fetch a page you can name), not
wording. On SearXNG and Brave the site filters become `site:` / `-site:` operators, Brave maps
the recency window to `freshness` (`pd`/`pw`/`pm`/`py`), and the rest is ignored. The site
filters are then enforced on the hits themselves (see below), since an engine can ignore them. Deliberately NOT used: `include_answer` (an LLM-written summary the agent would
be tempted to cite as fact), `include_raw_content` (search-then-`web_fetch` is the read path),
and `auto_parameters` (2 credits a call to pick settings the agent now chooses itself).

**A site filter is a promise, not a request.** `SearchOptions.keep` drops every hit whose
host is not one of `sites` (a subdomain counts) or is one of `exclude_sites`, on the SearXNG
answer and on each hosted tier's, before the thin check, so a filter that leaves SearXNG short
asks Brave and Tavily as any thin answer does. Measured 2026-12-14: a brown pelican search
limited to four bird sites came back led by brown.edu and three news stories about Brown
University, and two unfiltered pelican searches carried the same five off-topic rows. The
cause was SearXNG's **Bing** engine, which from the box's IP searches only the query's first
word ("brown"; "pelican brown lifespan" returns Pelican cases and coolers) and drops `site:`.
Its rows blended with the other engines' on-topic ones, so the answer looked healthy and
never fell through. Bing is now `disabled: true` in `deploy/searxng/settings.yml`; SearXNG's
own fix (upstream PR #6671, in the pinned image) does not hold from a US address.

**SearXNG's general pool is what upstream actually loads, and it asks Wikimedia honestly.**
Loading `deploy/searxng/settings.yml` into SearXNG itself (2026-12-24) showed Startpage and
Mojeek had never run: upstream marks both `inactive: true` because they put a proof-of-work
CAPTCHA in front of automated clients, and an inactive engine is not loaded whatever
`disabled` says. They are now `disabled: true` rather than solved — a site that sets a bot
puzzle is saying no. The general pool is Brave, Qwant, Google CSE, Wikipedia and Wikidata, so
the hosted tiers above carry more of the load than the old settings implied. The pin is
SearXNG 2026.12.23, whose Wikipedia and Wikidata engines send `SearXNG/<version> <contact_url>`
as their User-Agent (Wikimedia's policy; Wikipedia also drops the Chrome TLS fingerprint, while
Wikidata's search request still carries it, so whether WDQS now answers is checked on the box
in `web.search_engines_down`) and refuse to load without
`general.contact_url`, which the settings set to SearXNG's own project URL, a generic contact
that names nobody on this box. Wikidata had been refused (`access denied`) all week before the bump.
Searching through a real browser instead was weighed the same day and turned down: Google,
Bing, Brave, Mojeek and Startpage disallow `/search` to robots, DuckDuckGo's HTML page answered
the fenced browser with a CAPTCHA in 4.5 s, and a browse run costs ~30 s against
`web_search`'s ~1.2 s median.

**A spent Tavily allowance is a state the owner sees, not a log line.** The box runs on Tavily's
free plan, so the credits can run out mid-month. `jbrain.web.tavily_health.TavilyHealth`, shared
by the search and fetch legs, maps Tavily's statuses to a state — **432/433 `quota`** (plan
credits / pay-as-you-go cap), **429 `rate_limited`**, **401/403 `key_rejected`**; any other
error changes nothing — and on a CHANGE of state (a) stores it in owner-only `app.settings`
(`tavily_health`), which `GET /api/settings/tavily` returns as `health` / `health_since` /
`health_detail` and the Settings panel shows ("Out of credits", with the reason and since when),
and (b) announces it once on the owner's devices through the notify bus (`kind: tavily_health`),
plus once more when it recovers. A rate limit is recorded but never announced. A quota failure
stops both legs calling Tavily for an hour (a rate limit for a minute) so each search does not
pay a doomed round trip; a rejected key is not cooled, because the next call after the owner
fixes it in Settings should try it. **How many credits are used is Tavily's own count**, not a
box-side counter like Brave's, because a call's cost depends on its depth and how much it
extracts: `jbrain.web.tavily_usage` reads Tavily's free `GET /usage` with the effective key
(cached five minutes, a failure for one), and `GET /api/settings/tavily` returns it as `usage`
(`used` / `limit` / `plan` / pay-as-you-go) or `usage_error`, which the Settings line shows as
"27 of 1000", the way Brave's shows its month.
The same SearXNG also backs a **Coder session's MCP `web_search` tool**, reached through the
api rather than from the sandbox itself — the identical no-owner-data bound applies, since the
sandbox holds none (`docs/plans/CODER_SESSIONS_PLAN.md`).
A short in-process **repeat-search cache** (TTL, LRU-bounded, non-empty results only)
sits in front of it so a fan's identical re-queries across children and runs
don't re-hit those upstreams — the volume that gets the box's IP rate-limited (429/403). A
completed **research report** (`save_report`, `news_briefing`) is persisted to a small **report library**
(`app.research_reports`, the `external`-domain sibling of the video corpus) so a follow-up
turn can recall its full text — jerv `list`/`search`/`read`/`show`/`remove`s reports the same
way it does library videos, since chat history otherwise keeps only jerv's summary of a run.
`web_fetch` is the one genuinely outbound leg, size-capped, with an **SSRF guard** —
it resolves the host and refuses any non-public target — the rule is `is_global` (so
CGNAT 100.64/10 too) plus NAT64, IPv4-compatible, site-local, 6to4 and Teredo, with an
IPv4-mapped address judged by its v4 half (`web/netguard.py`) — and re-checks every redirect
hop, so a model-supplied URL can't read the box's own internal services or the cloud
metadata endpoint. The check is not the guarantee on its own: every direct client (the
fetcher, favicons, captions, Moltbook) connects through a pinned transport that resolves
again, refuses the connection if any answer is non-public, and dials the address it
validated (TLS SNI and Host keep the name), so a name that rebinds between check and
connect never lands on a private address. It defaults to a GET but also takes **`method="POST"`**
(with `body` + `content_type`, JSON or form-encoded) to call a JSON/search API endpoint
the GET path can't reach — the same SSRF host/redirect guard, a capped request body, no
reader/solver escalation and no YouTube path (a bare API call); a JSON reply comes back
pretty-printed and windows like a page. Extraction is **on-box**: it presents as an ordinary
browser (so a bot-wall is far less likely to 403 it), runs the page through
**trafilatura** for clean main-content markdown (the dependency-free `htmltext` pass is
the fallback, and supplies the title + navigation links), and reads a linked **PDF**'s
text layer (PyMuPDF) rather than refusing it. The point is to make the on-box fetch good
enough that the model stops smuggling blocked URLs through a third-party reader like
`r.jina.ai`. For the residual case it can't handle alone — a hard bot-wall, or a
JS-rendered shell with no served content — there is a **reader fallback**
(`JBRAIN_READER_URL`): a pinned reader endpoint that web_fetch retries through. It ships
as part of the stock compose stack (an on-box, r.jina.ai-compatible renderer, like the
self-hosted SearXNG), so the default points at the on-box instance and it is on for a
stock deploy. Because Settings runs with `env_ignore_empty`, setting
`JBRAIN_READER_URL` empty does *not* disable it — an empty value is treated as absent
and falls back to the on-box `reader_url` default; to turn the fallback off, stop the
`reader` service or point `JBRAIN_READER_URL` at a non-serving endpoint. It is the sanctioned,
owner-controlled version of what the model was doing on its own — only the public target
URL travels off-box, and through an endpoint the owner pins (never one the model builds).
The reader (and the solver below) render untrusted pages and follow redirects after only the
first URL was checked, so they are fenced by the network rather than by that check: both sit
only on the gateway-less `fetchers` network, whose one way out is the Squid `egress` proxy
that refuses every private address and compose service.
The api's own call to the reader does not follow redirects either: the reader is unguarded and
the api sits on the internal networks, so a 3xx it returns is treated as a reader miss and the
ladder moves on, rather than letting a hostile page steer the api at an internal service.
So a `JBRAIN_READER_URL` that redirects (an `http://` hosted reader bouncing to `https://`)
now always misses, logged as `web.reader_redirect_refused`: give it the final `https://` URL.
A bot-wall the reader can't defeat renders a **challenge interstitial** (Cloudflare "Just a
moment…" / "Update Browser Required", DataDome, etc.) and returns it as a clean 200; that
junk is detected by content (`_is_challenge_page`) and treated as a blocked fetch — a
recoverable tool error the model sees, never ingested as page text or cited as a source —
rather than laundered into a fake citation. For the residual hard case there is a third tier,
a **challenge solver** (`JBRAIN_SOLVER_URL`, the stock `byparr` service —
docs/plans/CHALLENGE_SOLVER_PLAN.md): a stealth browser (Byparr) behind a FlareSolverr-shape
`/v1` API that `fetch` escalates to when the reader can't recover the page itself — it renders
a **challenge interstitial**, or only a **thin shell** (fewer than `_MIN_RECOVERED_CHARS` of
text, e.g. a bot-walled origin the reader got a 429 from and rendered as bare title) — clearing
the JS/managed wall and returning the solved HTML. A thin reader result no longer short-circuits
this tier; the richest recovery across the tiers wins. It is part of the stock stack and
DEFAULT-ON (like the reader) — a stealth browser is heavier, but a solve only runs when a
fetch actually hits a wall the reader couldn't clear, so an idle box pays nothing. Like the
reader it is owner-pinned with only the public target URL leaving the box; a solve that is
still challenged stays a blocked fetch, so it never launders junk either. A short **solver-first
domain list** (`JBRAIN_SOLVER_FIRST_DOMAINS`, default `reuters.com`/`wsj.com`/`bloomberg.com`)
routes a known hard-wall origin STRAIGHT to the solver, skipping the direct+reader legs that
only 401/429 on it; a solver miss still falls back to the normal path, so a byparr outage
degrades rather than hard-fails. This is deliberately a routing default, not prompt steering —
the model needn't remember which outlets block us. The egress-Proposal connectors (below)
remain the rule for every *other* agent and every off-box call that could carry owner data.

**`analyze_stream` is the second direct outbound leg, bounded the same way.** Like
`web_fetch` it runs directly (not a staged egress Proposal), and it is jerv-only — no
knowledge-base tool, so no owner context rides into the URL. The URL is model-supplied,
so the leg carries the same SSRF discipline: **yt-dlp resolves** the page URL to a
direct media URL under a constrained profile (`noplaylist`, `skip_download`, a
height-capped format, socket timeout, no cookies, and a JS runtime — the `deno` wheel
plus the `yt-dlp-ejs` solver scripts — for YouTube's player challenge; without one yt-dlp
falls back to a degraded client whose media URLs googlevideo answers 403, which failed every
analysis from 2026-09-26 until it landed. yt-dlp runs deno with no permissions, and the
solver ships in the wheel, so nothing is fetched to run it), the input URL **and** the resolved
media host are run through the shared `guard_public_host` guard (a private/loopback/
link-local/reserved target is refused), and **ffmpeg reads that media URL with a
protocol whitelist** (`https,http,tls,tcp,crypto,hls` — no `file:`/`pipe:`/`concat:`/
`data:`, so a crafted manifest can't turn ffmpeg into a local-file read) plus per-read
and wall-clock timeouts and a bounded window (`-ss`/`-t`, never a whole-file download).
The **residual**: ffmpeg fetches an HLS manifest's *segment* URLs itself, so only the
top media host passes the guard — the segment-host case is bounded rather than closed
(the resolved segments are same-CDN, no fetched-response bytes reach the model — only
decoded pixels of *valid* video do, and an internal endpoint returning non-video simply
fails the decode), with a validating proxy / manifest-host allowlist left as the future
hardening. Everything the frames/audio produce is jerv chat output — no fact is minted,
no episodic memory is written.

**The stream card's YouTube embed — a bounded, owner-approved exception to #9's
"output triggers no external load".** The analyze_stream card normally shows the
sampled frame stills inline (server-built thumbnail data URIs — no fetch). For a
**YouTube** source it additionally embeds the YouTube player so the owner can watch,
with the filmstrip + transcript **synced to playback**. This is a deliberate,
owner-approved relaxation of #9 (the same spirit as jerv's direct web access), and it
is bounded so it opens no exfiltration channel: the embedded video **id is
server-derived** from the yt-dlp resolve (never model-authored, so injected content
can't point the embed anywhere), the player loads from the **cookieless
`youtube-nocookie.com`** host, and the app loads **no YouTube JS into its own origin** —
the iframe is browser origin-isolated and the card talks to it **only via
`postMessage`** (a `listening`/`seekTo`/`currentTime` bridge), so YouTube's frame cannot
read the app and no third-party script runs in our context. Non-YouTube streams keep the
still-only card. The embed is a `video_analysis` **view** field (`youtube_id`), data not
model markup, like every other view.

**A link in a reply takes two taps.** A web link the PWA renders as markdown (a bare URL, a
fullwidth-bracketed one, or a `[label](url)`) shows short at first: its label, or for a bare
address its host with `/…` when it goes deeper (`shortLink`, port kept, so a three-line
address reads as `space.com/…`), bold and underlined in the prose's own color with a link
icon after it. The first tap opens nothing: it opens a popover under the link (over it when
the room below is short) naming the site, the label if any, and the whole address, which
scrolls only past a third of the screen, with **Open** (the only real link) and **Copy**. It
follows its link as the chat scrolls; a tap elsewhere, Escape, the link leaving view or a
second tap on the link closes it (`ExtLink` in
`agent/markdown.tsx`; owner 2026-12-22: "links need to be a shortened version first … Once
clicked, they expand to their full version", then design D of the four mocked, "make sure the
whole URL stays visible unless actually super long"). The popover is portaled to the body,
so no bubble clips it, and its taps never reach a row it sits in (a plan task's head). A web
citation chip (`[^n]` with a web source) keeps its favicon and number as the short form and
opens the same popover, titled with the source's page title (`WebCite`; owner 2026-12-23:
"little source icons should also be the same pop-up"). An untrusted surface still names the host beside the link.

**The chat's YouTube link cards — a second bounded exception to #9.** A reply that links a
YouTube video (`watch?v=`, `youtu.be/`, `/shorts/`, `/live/`, `/embed/`; bare or as a
markdown link, never inside code) gets a card under the paragraph or list item holding the
link, once per video per message (`agent/youtube.ts`, `agent/YouTubeCard.tsx`). At rest the
card is built only from our own API: `GET /api/agent/youtube/{id}` (title and channel, from
YouTube's public oEmbed) and `GET /api/agent/youtube/{id}/thumbnail` (the `hqdefault` JPEG),
both owner-gated, fetched on-box by `web/youtube_card.py` and cached six hours, misses
included (an outage is a 503 and is not cached). A tap swaps in YouTube's player from `youtube-nocookie.com`, the same isolated
iframe the stream card uses (no YouTube JS in our origin). Unlike the stream card, the id
here can be any text the PWA renders as markdown (a reply, a helper's report, a note, an
intake submission), so the bound is on what an id can carry and where it can go,
not on where it came from: it must match YouTube's 11-character alphabet before anything
leaves the box, and it only ever reaches two fixed Google hosts (`www.youtube.com/oembed`,
`i.ytimg.com`), never a host the text names. An oEmbed or thumbnail request is not a view,
so whoever planted an id learns nothing from it being looked up; the one load a planted id
can cause on an outside party's side is the owner's own tap on play, the same as tapping
any link. Only a JPEG is served back as a thumbnail. Cards are off on an untrusted surface
(`LinkHostContext`, a Coder session) and a share page shows them plain (no lookups, still
playable on tap), since its viewer holds no owner session. Bare URLs in rendered markdown
are links too (through `safeHref`, with the host chip on an untrusted surface); square
brackets end one, so a `[^n]` or `[=n]` glued onto it stays a marker.

**The chat's X post cards — the same bounded exception, opt-in per link.** The owner wants
some X links just linked and others shown (owner 2027-01-02: "Sometimes I'd want to show an
x.com link just as a link, and other times I'd want it to actually show me the video"), so
an x.com or twitter.com status link is a plain link unless the reply writes it with
markdown's embed mark, `![label](https://x.com/…/status/<id>)`; jerv's prompt says to use it
only for a post the owner asked to see, with its real status URL (`agent-jerv-v141`; one
short line, since jerv's opening prompt sits at its character budget). The
mark is dropped from the text, which shows the ordinary link, and a card sits under the
paragraph or list item, once per post per message (a mark in a heading, quote or table
reads as a plain link; the prompt says to write the mark in a paragraph) (`agent/xpost.ts`, `agent/XPostCard.tsx`).
At rest the card is built only from `GET /api/agent/x/{id}` (name, handle, the post's words,
and whether it carries a photo or video), owner-gated, fetched on-box by `web/x_card.py` from
X's fixed oEmbed host (`publish.x.com`, asked about `x.com/i/status/<id>`, never a host the
text names) and cached six hours, misses included (an outage, a 429 or a 403 bot wall, is a 503 and is not cached).
The id must be an all-digit snowflake (at most 19 digits) before anything leaves the box.
X's oEmbed gives no thumbnail, so the card at rest is text. A tap swaps in X's own embedded
post from `platform.twitter.com/embed/Tweet.html` (`dnt=true`, the app's light or dark
theme, sandboxed so it can't navigate the app), where its video plays; the frame takes the height X's embed posts back, and only
from its own frame. Unlike YouTube, X has no cookieless host, so the tap is the moment X's
scripts and cookies load, inside their own origin. A deleted or protected post, or one X
won't embed, keeps its link. One player plays at a time across YouTube and X cards
(`agent/playOne.ts`). Cards are off on an untrusted surface and a share page shows them
plain, as for YouTube (`setLinkCardLookups`).

### Past chats

A chat starts knowing nothing of the others. In a jerv chat the owner started, or one his
scheduled task did (`agent_sessions.origin` of `pwa`, `panel` or `task`), jerv's `search_chats` looks in them, behind two gates
the second of which no model output can open (record: `docs/archive/CHAT_SEARCH_PLAN.md`):

1. **A message he sent.** `/chat` hands the turn a `ChatSearchPass` that lets jerv ask, and jerv
   judges from the message whether he wants an old chat. ⟲ A list of phrasings decided it until
   2026-12-22 and missed most ways he put it; it is now needed only after a *Don't allow*, before
   jerv may ask again in that chat (`agent/chat_search_pass.py`). A plan step, a reminder, a helper, a
   debug turn or a task's own run (unless its task allows it) gets none, and without one the tool
   does nothing. `search_chats` and `message_chat` are offered on every jerv turn, so a chat never
   learns to deny them; the pass, not the offer, is the gate.
2. **His answer.** With that pass a call records an ask and ends the turn; the app shows it
   as an approval card in the chat where jerv asked (`DESIGN.md` "Past chats in the chat"). `POST /api/chat-search/asks/{id}/answer` is the only writer of
   an answer, and the app then sends the ask to `/chat`, which claims it once. *Allow* covers that
   reply, at most eight calls; *Allow for the rest of this chat* covers his later messages from the
   app until Stop. A turn spoken at the desk panel always asks again.

The search runs as a `chat_search` principal that is not the owner: RLS shows it only those jerv chats,
marked `searchable`, within `general`, and only while its ask is live. What it finds is wrapped as
data, stays off the engine's disk cache, counts as "past chats" in the share warning, and a chat with
a public link can't search at all.

The owner sees jerv's answer, not the search's list. Each result reaches jerv as a ready
`[title](chat:id)` link, which the app opens on a tap, and `action=show` draws a card of the chats
jerv picks when the owner asks for a list.

### External connectors (the egress chokepoint)

Some tasks genuinely need outside reference data — what a medication is, what a
condition means, resolving a GPS fix to an address. JBrain2 allows this through **one
egress chokepoint**, the same way every LLM call goes through the adapter and every
file through storage: a `connectors` abstraction. **No tool ever makes a raw HTTP
request** (this is a fourth chokepoint in the spirit of CLAUDE.md's three).

A **connector** is a named, owner-configured upstream with a **pinned base URL**
(config, never model-supplied), a **typed request schema**, a response parser, a
**cache policy**, a rate limit, a `domain` tag, and a consent requirement. The
connector builds the request from **typed params only** — the model fills declared
slots, never a URL, never free-form passthrough — and an **egress guard** rejects
anything beyond the declared shape, so the conversation context (and the owner data
in it) cannot be stuffed into a query string. Calls run **server-side** (api/worker),
never at render; results return as **data wrapped in the data/instruction boundary**
(#1), are **cached** in Postgres (reference data is near-static), and every call is
**logged** (connector, input hash, domain, principal). Connectors are the `external`
permission class, gated by the **Proposal primitive**: an off-box call **stages an
`egress` Proposal whose preview is the exact outbound payload** — the owner approves
*what leaves the box* before it leaves, never an intent string, so the human is the
final egress guard. The agent proposes the lookup; the call runs only on approval.
An **on-box** read that egresses nothing (the offline city geocoder,
`jbrain.citygeocode`) runs as a normal scoped tool — logged, not proposed. The owner
may grant a **standing
approval** per connector to skip per-use prompts (a deliberate widening, like the
read-scope dial) and may disable any connector outright.

The starter connectors:

| Tool | Upstream (recommended) | Typed input | Returns | Domain |
|---|---|---|---|---|
| `lookup_medication` | **on-box first** (the box's RxNorm prescribable copy), then NLM **RxNorm/RxNav** — free, no-auth | `{name}` | ingredients, brands, strengths, dose forms | health |
| `lookup_condition` | **on-box first** (the box's MedlinePlus health topics), then NLM **MedlinePlus Connect** | `{name}` | overview, other names, source link | health |
| `geocode_reverse` | **on-box, offline** (bundled GeoNames cities) | `{lat,lon}` | nearest city/region/country | location |

**Geocoding is local-first by design.** A GPS fix or home address sent to an
external geocoder leaks the owner's location to a third party — exactly what the
location firewall exists to prevent. So reverse geocoding runs **entirely on-box and
offline** against the bundled GeoNames cities (`jbrain.citygeocode`) — a nearest-city
lookup with no resident service, no index, and **no egress** (it replaced the earlier
opt-in Photon container). It resolves to a **city/region/country**, not a street; an
external reverse-geocoder is only an explicit, consented fallback for a specific
street address (the staged `geocode_external` connector, or jerv's direct
owner-configured lookup). There is no on-box forward (address→coordinate) geocoder.
This is consistent with dossier G's no-external-map-**tile** rule — we still render no
basemaps; geocoding only *names* a coordinate locally, which is what lets a
`place_card` show a resolved place as text.

**Medical lookups are local-first too** (`MEDICAL_REFS.md`): the two medical tools search
the box's own copies of RxNorm and MedlinePlus, downloaded from Settings, and a match there
is the answer, with no Proposal and nothing sent. Only a miss, or a table not downloaded yet,
stages the egress Proposal above, its text saying why.

Medical/medicine lookups are **reference enrichment, not authority**: results are
data the agent may cite to the owner with source attribution, never minted as facts
— a looked-up interaction the owner wants to keep re-enters as an agent-authored note
through a Proposal (#7).

## Memory model

Two tiers, **distinct jobs, no overlap**, and a third the owner shares out. *Long-term memory* is the existing
knowledge graph (facts/entities/wiki in Postgres+pgvector) — the durable, cited,
RLS-scoped store of **what is true about the owner's life**. *Working memory* is a
small set of agent-authored Markdown blocks — the durable store of **how the agent
behaves and what it is currently doing**. The RAG DB never holds behavioral
preferences; the MD blocks never hold world-facts.

**Agent memory is metacognitive, not factual.** It holds self-knowledge
(interaction preferences, learned retrieval strategies, task state) and
**pointers** (entity/fact/note IDs) back into the cited graph — never copies of
graph content. When the agent needs a world-fact it retrieves it live and cites
it, every time.

| Memory type | Lives in | Written by | Cited? | Autonomy |
|---|---|---|---|---|
| **Working / core identity** (persona, owner preferences, behavioral rules) | `agent_memory` rows rendered as MD; small always-loaded index | Owner (policy) + owner-confirmed `remember` | No | **Owner-confirmed only** (non-neg. 3) |
| **Working / task scratchpad** (current multi-step state, plan, IDs) | `agent_memory` row, task-scoped | Agent | No | Auto; archived on task completion |
| **Standing instructions** (how to handle a note: "keep recipes whole") | `owner_prefs`, one owner-only row, one rule per line | Owner, via `prefs_write`'s staged Proposal | No | **Owner-confirmed only**; one numbered rule per approval |
| **Semantic (self)** — behavioral learnings | `agent_memory` topic blocks, lazy-loaded | Owner-confirmed; seeded by owner corrections | No | **Owner-confirmed only** |
| **Episodic** — conversation/task traces, tool logs | `agent_episodes` rows + segregated-namespace embeddings; pointers to fact/entity IDs | Agent (auto-append) | No | Auto-write; fail-closed domain scope; nightly decay |
| **Semantic (world)** — facts about the owner's life | **NOT agent memory** — `facts`/`entities`, cited to chunks | Extraction pipeline, from **notes** | **Yes** | Pipeline + review inbox |
| **Shared pads** — running lists, decisions, project state across chats (`../archive/SHARED_PADS_PLAN.md`) | `shared_pads` rows with versions; a scheduled task's own pad carries between its runs | Jerv in the chats the owner switched them on in (Off / Read / Edit per pad), and the owner | No; lines written after reading outside text are marked | Off in every chat until the owner turns it on, then Edit on every pad; never the domain personas or helpers |
| **Prose knowledge** — articles | **NOT agent memory** — the wiki | Machine-only wiki builder | Yes (citation FKs) | Auto build; split/merge gated |

**MD files are rows, not paths.** There is no `MEMORY.md` on a disk the agent
opens by path (non-negotiable #2). The "files" are a presentation format over an
`agent_memory` table / storage-backed blobs (`block_kind`, `domain_id`, `body_md`,
`revision`, append-only history). The agent reads/writes them via tools on an
RLS-scoped session. The **loading discipline ports exactly** from the
curated-MD/lazy-topic pattern: a small always-loaded index, lazy topic blocks,
and **ACE-style delta edits (ADD/UPDATE/REMOVE on individual bullets), never full
rewrites** — full regeneration rots accumulated self-knowledge (brevity bias /
context collapse).

**`owner_prefs` — the note persona's standing instructions** (`docs/plans/AGENT_INGEST_CONVERSATION_PLAN.md`
D15/D17). One owner-only row (`app.owner_prefs`, migration 0195) holding a single
capped document of the owner's own rules for handling notes, injected into every note
conversation's **system prompt** ahead of the note and framed as the owner's
instructions, explicitly distinct from the note's DATA frame. It borrows the
archivist's cross-session-memory shape for the READ half and deliberately rejects it
for the WRITE half: `archivist_memory_write` is a bare full-replace upsert, safe only
because that persona is `permission: web` and reads no untrusted text, while this
document lives in a conversation whose turn 0 may be third-party text (plan risk 1).
So `prefs_write` (a) **stages a Proposal** and cannot write — the only writer is the
trusted leaf executor on the owner's approval — and (b) is a **delta**: one call moves
one numbered rule (add / replace / remove), and no full-rewrite verb exists, so no
single approval can wipe the standing orders. It is fired only on the owner's explicit
request; it is in `toolregistry.NEVER_DEFAULT` and in no profile's allowlist. A rule is
one LINE, numbered at render time, so an edit cannot renumber its neighbors; the
document is capped at 50 rules / 8k characters (well under the archivist's 20k, because
this one is paid for on **every** note turn), and every cap is checked on an in-memory
rule list before any write is opened — including at enact, where a refusal is a skipped
leaf rather than a raise that would roll back its siblings.

**Retrieval reuses the existing RRF hybrid search** (dense + FTS), in a
**segregated memory namespace** (a discriminator column the query filters on, and
an RLS-eligible column): agent queries can search memory + corpus together
**for the owner's full-scope session only**, but wiki builds and fact-citation
retrieval search **only** the knowledge corpus — so an episodic trace can never be
matched as a citable fact. A citation is a foreign key to a `fact`/`chunk` row;
agent-memory rows are not in those tables, so citing one is a **foreign-key
impossibility**, not a policy someone might forget. For memory namespaces, extend
RRF with **recency** (decay on `last_accessed_at`) and **importance**
(heuristic-first: owner-corrected? tool error? owner-confirmed "remember"? — an
LLM poignancy score is a deferred option). Importance from *content* is untrusted
and capped; only owner-confirmed signals raise priority.

### The bright line (the reconciliation with notes-as-sole-truth)

> **Agent memory may remember how the agent thinks and behaves. It may NOT
> remember what is true about the owner's life as an independent, citable
> assertion.** Test: *if the statement would belong in the wiki, it may not live
> in agent memory.*

- ✅ "Jeff prefers I give the raw lab number first." (behavioral)
- ❌ "Jeff's cholesterol is 210." (world-fact → a `measurement` fact from a note)
- Disambiguation memory decomposes into **(behavioral rule) + (entity-ID
  pointer)**, never entity content: store "when ambiguous, prefer Jeff's main
  office" + the entity ID, never "the office is 123 Main St."

The **one sanctioned promotion path** from agent inference to ground truth is an
**agent-authored note** through normal ingestion (provenance-flagged, normal
weight, source-attributed). `provenance` lives on the **`notes`** row, not on
`agent_memory`. JBrain2 already has the two summarizers the literature reinvents —
the fact extractor and the wiki builder; the agent does not get a third, un-cited
one for world-knowledge.

### Domain classification (an owned component)

"Inherit `domain_id` from the session scope" is **undefined for the owner**, whose
sessions carry *all* scopes — the most common case. So a small **write-time
memory-domain classifier** (owned by the memory layer) is required, and it is
**fail-closed**:

- **Episodic rows:** domain = the **most-restrictive** scope whose data the turn's
  tools actually read (RLS made the reads observable). If a turn touched `health`,
  the whole episode is `health`-scoped — never split into a `general` row by a
  classifier (non-negotiable #4).
- **Behavioral rows:** owner-confirmed only; default **into** the most-sensitive
  domain touched (ANALYSIS.md's asymmetric rule — misclassifying *into* sensitive
  is cheap; *out of* it is a leak); `general` only if provably generic; ambiguous
  consequential writes → review inbox.

Every new memory table ships the mandated RLS isolation test, including one
proving a single-scope session cannot read a multi-scope episode. **Note deletion
cascades** to episodic memory (delete/redact, not just pointer-repair), with a
test asserting no orphaned content survives.

## Reflexion (Loop 1), and the memory door

The agent's one durable-improvement primitive is **Reflexion (Loop 1)** — ephemeral
self-critique, gated by **blast radius × reversibility** at the cheapest rung: it
writes nothing, so it cannot drift. Alongside it, ordinary **memory growth** stays
inside the bright line (below): behavioral memory changes only on owner
confirmation, episodic traces auto-append within a fail-closed scope, and any
durable world-knowledge re-enters through the **notes door**, never as a privileged
agent write.

| Loop | Trigger | Autonomy boundary | Degradation guard |
|---|---|---|---|
| **1. Reflexion / self-critique** | Task profile flags a turn "critique-worthy" (citation-bearing, mutating, sensitive-domain, **or computed**) | **Auto.** Fully ephemeral; never persists | Mostly **deterministic** verifiers (do cited facts exist and are in-scope? do claims ground in retrieved chunks? does a mutation validate against schema? **does every number in the answer trace to a tool result, a call's arguments, or something Jeff said?**); LLM critic is a tiebreaker only (judges are noisy). Retry only if the verifier score **strictly improves**; hard cap (N=2) → runaway impossible |

The **computed** arm is the one that had to be added rather than tuned. A turn that works
out a number surfaces no source, resolves no entity and stages no mutation, so every other
arm read false AND `_finish` returned early on the empty grounding corpus — the turn was
never verified at all. That is how a figure tracing to nothing reached the owner one line
under a correct `calculate` result. A turn is recognized as computing by its `code_run`
view, the same signal the PWA's `ƒn` marker resolves against, so the trigger cannot drift
out of step with the tool roster. The same view numbers the `[=n]` markers: on a turn with
`ToolContext.cite_computations` set — only `/chat`'s owner-facing root turn of a persona
whose prompt defines the marker (`agents.CITES_COMPUTATIONS`: curator, jerv, archivist;
never a spawned child, a task run or jmolt) — `_dispatch` counts each SUCCESSFUL
computation (`is_computation`: a `code_run` view whose `ok` is not false), appends "Cite a
figure from this result as [=N]" to the MODEL-facing result only (`_Dispatched.cite_note`;
the step summary, the persisted transcript and the number verifier's evidence keep the
tool's own text), and stamps `computation_index` on the persisted view, which the PWA
resolves the marker by. `verify_computed_numbers` accepts a ROUNDING of a source
number (321.3849285 stated as "321" is the same number said plainly) but never a SCALING:
deriving 0.0321 m² from 321.38 cm² is arithmetic the model did itself, which is precisely
the step that failed. Scored, never a veto — a false positive costs one retry, never a
worse answer.

**Memory / knowledge growth** is not a self-improvement loop but the ordinary
memory discipline: a chat that reveals a durable behavioral preference writes only
on **owner-confirmed `remember`** (non-neg. 3); episodic traces **auto-append**
(fail-closed scope, nightly decay); and **durable world-knowledge re-enters as a
note**, governed by the existing fact-conflict / supersession / review-inbox flow —
the agent is a **source, never an editor** of citable knowledge (agent notes get
normal weight, a distinct inbox item, a rate limit, a subject check).

*The design once added three further self-improvement loops here — **Loop 2**
(skill/playbook learning), **Loop 3** (durable-knowledge + predicate-canon
promotion), and **Loop 4** (prompt/tool self-edit) — each behind an eval/promotion
gate. **Those loops and the gate were removed.** Only Loop 1 above shipped and
remains.*

**Loop 1 in the live turn (shipped, Phase 5 Track R).** Reflexion is wired into
the only production turn — `AgentLoop.run_stream` (the `/chat` SSE path). The turn
loop tracks the answer it streamed, the sources its tools surfaced, and whether a
mutation was staged, then classifies the turn with a pure `critique_worthy(...)`
trigger (surfaced sources OR a staged/declared mutation OR a sensitive scope —
health|finance|location; greetings and general-scope chit-chat are never verified).
Two modes:

- **(b) verify-and-annotate — the default.** The answer streams normally; after
  the terminal `done`, the **pure** verifiers run over the streamed text + the
  surfaced source snippets and, if they flag something, the loop emits a tail
  `VerdictEvent` (a new `ChatEvent`; `/chat` forwards it as SSE, the PWA shows an
  "unverified claims" note). The event's `kind` names the check: `arithmetic` (bare
  numbers that traced to no tool result, argument or owner message) or `grounding`
  (answer sentences the surfaced notes/entities did not support). Both are
  **knowledge-base agents only**: a persona with `reads_knowledge_base` false has no notes
  for a claim to be missing from, and the owner ruled its surface shows no ⚠ at all, so
  neither tail runs there and the PWA drops any verdict on a KB-blind surface. **No retry, zero extra model calls** — verify-and-
  annotate adds nothing to the per-turn cost. A non-critique turn skips it
  entirely and its stream is byte-for-byte unchanged.
- **(a) buffer-then-retry — opt-in, off by default** behind the
  `reflexion_buffer_retry` settings gate. When on and the turn is critique-worthy,
  the turn is produced non-streaming, the verifiers run, and `reflect`
  (strict-improvement adoption, hard cap N=2) may re-produce before the kept
  attempt's events stream — trading the live token stream for a spinner until
  verification clears.

Crucially, reflexion in the live turn is bound by the **ordinary per-turn cost
guardrail** (`Guardrails.max_cost_tokens`) — a live interactive turn must never be
starved by a background job. It writes **nothing durable** (Loop 1 is ephemeral):
the verdict is forwarded to the phone but never persisted to the transcript, so
there is no table, no migration, and no RLS surface.

**No runaway.** Loop 1 changes nothing durable — it can only improve a single live
answer, capped at N=2 retries, and persists no state, so there is no promotion to
compound and no drift to accumulate. Durable world-knowledge can still enter, but
only through the **notes door** under the existing fact-conflict / supersession /
review-inbox flow, and **untrusted-origin content never triggers a background
job**.

## Staging & approval (the Proposal primitive)

Several gated paths above (agent-correction, knowledge-proposal, wiki-restructure,
egress) are the same shape: **the agent wants an effect it is not privileged to
cause directly, so it stages the effect and the owner enacts it.** Promote that
shape to one first-class primitive instead of re-inventing it per feature.

**A `Proposal` is the unit of staged work, and it is a tree.** It captures: `kind`
(correction / knowledge / wiki-restructure / egress), a
**tree of staged operations** in enactable form (structured intents the relevant
machine executor will run — never prose for a human to copy), a **rendered preview
of the effect** at every node (the diff, the new revision, the article-tree change
— what the owner actually judges), full **provenance** (the conversation, notes,
attachments, or intake that prompted it, by ID), the **requesting principal and
domain scope**, and a **per-node `status`** (`staged → approved → enacted | rejected
| expired`). Every Proposal surfaces as a distinct, typed **review-inbox** item; the
inbox is the one approval surface, presented as the **Proposals page** (reached by a
left-swipe from the Full Brain composer — DESIGN.md).

**The tree is approvable in whole or in part.** Operations are organized
hierarchically — a root intent ("restructure the health wiki"), grouping nodes (one
per affected article or cluster), and atomic leaf operations — so the owner can
**approve the whole tree, a subtree, or a single leaf** in one gesture. Selection
cascades by containment (approve a node → its descendants are approved unless
individually overridden; reject a node → its subtree is rejected), and each node's
own preview and status let the owner judge effects at whatever granularity they
want. **Partial approval is dependency-safe and fail-closed:** operations declare
prerequisites (you cannot retitle an article a merge will dissolve), the executor
enacts a leaf **only when every prerequisite it depends on is also approved**, and
an approved op whose prerequisite was rejected is **held, never enacted** — so no
partial selection can leave the wiki inconsistent. Unapproved nodes simply never
run, and the privilege model is unchanged: each approved leaf is still one bounded,
owner-authorized operation.

**The privilege model, stated plainly: stage-and-approve is bounded capability
delegation, never standing privilege escalation.** The agent's own authority never
changes. Approving a Proposal authorizes **one specific staged operation, once**,
executed by the trusted machine executor under the owner's authority — it grants no
new tool, scope, or standing right, and the next equivalent action requires its own
Proposal and its own approval. The escalation is real but per-operation,
owner-initiated at the moment of approval, fully attributed, and reversible
(everything an executor produces is a versioned revision or a supersedable fact).
**No sequence of approvals can accrete into a higher resting privilege.**

**The red team's A3 is the threat this section answers**, because staging is *the*
sanctioned write lever and therefore the one worth attacking (injection-to-approval,
approval fatigue). Binding rules:

- **Untrusted-origin content can surface an analysis but can never *auto-stage* a
  Proposal** (non-negotiable #10). A restructure or correction prompted by
  note/attachment/intake content is staged only inside an owner turn, carries that
  source's attribution visibly, and gets **normal (not elevated) weight** (#7).
- **The preview is the control against fatigue:** the owner approves a *shown
  effect*, not an intent string. A Proposal without a faithful preview cannot be
  approved.
- **Proposal rationale is data, not instruction** (#1) — text the agent wrote into
  a Proposal cannot redirect the executor.
- **Proposals are rate-limited and subject-checked**; a flood is an attack signal,
  and a Proposal whose subject differs from its conversation's subject is flagged
  cross-subject (a leak signal).
- **Domain scope rides the Proposal** (#4/#8): it enacts at the scope of the content
  it touched, by the triggering principal's authority — a non-owner principal cannot
  stage wiki or behavior Proposals at all.

### Acting on a Proposal inline — decide, correct, enact, and the outcome loop

The owner acts on a staged Proposal **in the conversation** (the inline approval
surface, the question card of `docs/mocks/approval-cards/a-question-card.html`; build plan
`docs/archive/INLINE_APPROVALS_PLAN.md`). Since 2026-12-14 this is the only place a chat's
proposal is acted on: the PWA's Proposals side panel was retired for the chat's Artifacts
panel (DESIGN.md "Full Brain lateral shortcuts"), every kind a chat stages but `intake-link`
renders inline, and that one's *Review proposal* chip opens its tree in a sheet over the
chat. The staging engine, its tables and `/api/proposals/{id}` routes are unchanged;
`GET /api/proposals` (the open-proposal list) has no PWA reader now. Three owner moves,
all owner-only RLS and confined to a **still-staged** proposal:

- **Approve / decline (with a reason).** A decline may carry a free-text `reason` recorded
  on the declined node (`proposal_nodes.decision_note`, migration 0130) — owner-eyes
  feedback that rides the node's existing domain-narrowed RLS and is folded into the
  outcome the assistant sees. It is not a graph fact.
- **Correct in place.** The owner may edit a `add_note` / `manage_appointment` leaf's
  proposed **body** before approving (`patch_node_body`); the firewall fields
  (subject/domain) are untouched, so an edit refines the text, never re-targets it. An
  edited leaf enacts as the **owner's** correction — `provenance='human'`,
  `source_ref='proposal:{id}#edited'` (the #7 human-correction channel, honest attribution
  and normal human weight), whereas an un-edited approval stays `provenance='agent'`.
- **The enact→agent outcome loop.** On enact the server authors a truthful summary of
  what actually ran — approved, corrected (which), declined (with reason), failed (with
  the reason the executor refused it), held — **from DB state, never model text**
  (`enact_outcome_summary`). The PWA sends it back into the same chat as a **data-framed
  turn** (`ChatRequest.proposal_outcome`, framed on the conversation channel like the
  presence/now blocks — data, not instruction, #1), so the assistant learns the result and
  follows up without re-staging anything declined. This closes the feedback loop the old
  side panel never had. The turn is recorded **answer-only**, like a deferred outcome: it
  is the server's words, and kept as a user turn it replayed as a bubble in the owner's
  voice ("Enacted nothing … 0 approvals", 2026-12-23).
- **Failed is not held.** A leaf whose executor raises `LeafRefused` (a TV that turned a
  cast away) lands in `EnactmentPlan.refused` with its reason, apart from `held` (blocked
  by a declined prerequisite); `POST /enact` returns it as `failed: [{id, label, reason}]`.
  Both mark the node `held`, and a proposal whose every leaf refused stays staged, so the
  card's *Try again* approves it once more. Before 2026-12-23 a refusal counted as held:
  a cast the TV refused read "1 held, not run", the owner thought his tap was lost, and
  jerv told him nothing went to the TV.

### Wiki analysis & restructuring

The marquee use of the Proposal primitive. On request ("clean up my health wiki")
or on a schedule, the agent **analyzes** the wiki — coverage gaps, stale or
thin-cited clusters, over-merged articles hiding two topics, under-split sprawl,
drifted titles — and **stages a restructuring plan as one Proposal tree**: grouped
by affected article or cluster, with split / merge / retitle / recluster /
rewrite-trigger **operations** as dependency-ordered leaves, each with its own
effect preview — so the owner can accept the whole cleanup, just the cardiology
subtree, or a single merge, and the builder enacts only the approved, prerequisite-
satisfied leaves.

**The agent proposes operations; the machine wiki builder enacts them as new
revisions — the agent never writes article prose.** This keeps non-negotiable #7
intact: the wiki stays machine-written, the human approves *what the machine does*,
and humans still correct *content* only via correction notes. It reuses rather than
replaces existing machinery — split/merge already gate through the review inbox and
the nightly builder already does triage rewrites; the agent's plan is the same
operations, owner-requested and batched into one Proposal instead of emerging
one-at-a-time from the nightly delta. Approval enacts the plan through the builder
under owner authority; each resulting revision is versioned and revertable.

## Mapping to existing machinery

Almost nothing new is required. The measure of fit: the assistant *composes*
JBrain2's existing parts.

| Need | Reuses | Net-new |
|---|---|---|
| Agent jobs as scheduled, audited processes | Workflow engine (`events`→`triggers`→`pipelines`→`runs`) | A few pipeline defs + nightly triggers |
| Human gating | Review inbox ("one queue for everything needing judgment") | The unified **Proposal** primitive + typed items: agent-correction, knowledge-proposal, wiki-restructure |
| Behavior versioning / rollback / audit | `.prompt`/`.tool` files + YAML `version` + CI version-bump guard + git | Reuse verbatim |
| Durable knowledge respecting the wiki contract | Notes→facts→wiki spine + correction loop + supersession + per-domain gating | `notes.provenance` flag |
| Memory retrieval | pgvector + RRF hybrid search | `agent_memory`, `agent_episodes` tables |
| Domain firewalls across all of it | RLS domain scoping + mandated isolation tests; subjects/principals/domains | The domain classifier; RLS tests per new table; the **session read-scope selector** + per-tool permission class + session action policy |
| Cheap-vs-strong routing | LLM-adapter task profiles | A couple of profiles + `.prompt` files |
| Tests | Adapter fake + testcontainers + coverage gates | Tests-with-code as usual |

**Net new:** two tables (`agent_memory`, `agent_episodes`, each `domain_id` + RLS
test), the `notes.provenance` flag, the `.tool` sidecar convention + registry, the
write-time domain classifier, and a handful of `.prompt`/pipeline defs and
review-inbox item types. **Goal: zero new runtime dependencies** — validate any new
tooling against the existing stack first, and update `scripts/dev-setup.sh` in the
same PR as any new dep, tool, or setup step (non-negotiable #8).

## Phasing

The agent **shipped in Phase 4** (✅); some kept capabilities lean on later
machinery (`runs`/scheduler = Phase 5, wiki/correction-note loop = Phase 6).
Stage accordingly — **do not describe a Phase-6 world as Phase 4**.

- **Phase 4 ✅ (shipped, on the Phase 1–3 substrate — review inbox +
  facts/supersession exist):** the thin agent loop + `.tool` registry + the small tool set + phone
  chat streaming; **Reflexion (Loop 1)** (ephemeral, needs nothing durable);
  **Tier-A memory** — `agent_memory`/`agent_episodes` with owner-confirmed
  behavioral writes, auto fail-closed episodic writes, the domain classifier, and
  the RLS tables/tests; agent-authored **notes** producing reviewable facts
  (the note→fact path is Phase 3; the wiki-citation half lands with the wiki). The
  **Proposal / stage-and-approve primitive** is introduced here as the unified shape
  for the review-inbox item types (agent-correction, knowledge-proposal).
- **Phase 5 (workflow engine):** agent runs become `runs` rows; **Reflexion
  (Loop 1)** is wired into the live `/chat` turn (Track R). *(This phase once also
  stood up an eval/promotion harness to gate the later self-improvement loops; that
  harness and those loops were removed — the note-analysis calibration evals
  (`docs/archive/CALIBRATION_LOOP.md`) remain as a CI quality guard only, never a promotion
  gate.)*
- **Phase 6 (wiki):** the **wiki analysis & restructuring** capability and its
  `wiki-restructure` Proposal flow build here on the wiki + review-inbox machinery.
- **Phase 7 (outer ring):** intake-link and device-key principals get the
  default-deny capture-only tool allowlist; confused-deputy scoping
  (non-negotiable #8) is enforced as those principals come online.

## Open questions for the implementation plan

The sequenced, codebase-grounded build-out — PRs, the new-table data model, and
resolutions to the questions below — lives in `docs/archive/ASSISTANT_PLAN.md`.

- The combined ER model (the two memory tables + namespace discriminator + episode→fact
  pointer table + `notes.provenance`) drawn explicitly with FKs.
- One mechanism or two for session compaction (mid-conversation) vs nightly
  episodic decay — both touch `agent_episodes`.
