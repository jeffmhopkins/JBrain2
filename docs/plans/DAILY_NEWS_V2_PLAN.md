# JBrain2 — Daily News v2 (Briefing Engine) Plan

> **Status:** In progress · **Last verified:** 2026-12-14 · **Waves:** V1✅ V2◻️ V3✅

A lean, deterministic-gather → single-writer engine for the daily-news briefing. It was built
side-by-side with the fan pipeline for a risk-free A/B (V1); the briefing engine won decisively
on a live run (2.3× the length, 100% of sources read, the pipeline's chronically-empty World
section filled), so V3 **promoted it to be `daily_news`** and retired the pipeline path for this
preset. What remains open is V2 — the one measured **selection** call — deferred below.

Peer to `NEWS_FEED_PLAN.md` (the curated feeds this reuses) and the deep-research pipeline
it forks from. Grounded in three independent clean-sheet design memos (simplicity, quality,
latency lenses) that — working blind to the current system — all reached the same
conclusion: **now that fetch/extract is reliable (the reader→byparr→Tavily recovery chain
un-walls a URL off-box), gathering no longer needs a fan of search-scout + fetch-reader
sub-agents.** Gathering is a *deterministic* step (feeds + news search + force-fetch) that
spends zero model tokens; the only unavoidable model work is *writing*.

## The problem with the pipeline for this shape

The fan pipeline (plan → scout-fan → reader-fan → analyst → synthesize → critique → revise)
was built to make a fetch-light local model rest on real article text despite bot-walls. It
works, but for the daily-news shape it is now over-engineered and slow: a live run spent a
~16-minute scout phase alone (scouts following leads into byparr dead-ends), then a reader
phase, and still produced a thin briefing. With Tavily un-walling any URL, the anti-bot-wall
machinery is solving a problem that no longer exists.

## The v2 design (what all three memos converged on)

**Deterministic gather → force-fetch → ONE tool-less writer → deterministic check → ≤1 repair.**

1. **Gather (deterministic, 0 model tokens, concurrent).** For each of six content beats
   (national, economy, world, space, ai_tech, local), pull the curated `news_feed` category
   (space/local carry full body) and `news_search` the beat, dedupe across sources.
2. **Force-fetch (deterministic, concurrent, bounded).** Open the picks via the reliable
   fetch/extract chain → clean full article text. A full-text feed item is used as-is (no
   re-fetch). Fetch failures are skipped best-effort; over-gather so a failure doesn't
   starve a section.
3. **Write (ONE model call).** A single tool-less writer — the *same* synthesizer prompt the
   pipeline uses — is handed the real article text grouped by section, plus the numbered
   SOURCES, and writes the full 8-section spoken briefing. It holds no search/fetch tool, so
   it **physically cannot write from a snippet** — the anti-hallucination guarantee is
   structural, not prompted.
4. **Validate + repair (deterministic + ≤1 model call).** A code check confirms every content
   section heading is present; a single targeted repair call re-adds any the writer dropped.
   The trailing `## Sources` block is rebuilt deterministically (`_finalize_sources`, reused).

Cost: ~1–2 model calls over pre-fetched text (vs. the pipeline's ~13 sub-agents), so the run
is bounded by one writer pass, not a fan.

## How the engine is selected (and the V3 promotion)

- A preset field **`engine`** (`pipeline` default, or `briefing`), on `Preset`/`RenderedPreset`.
  Every non-briefing preset is `pipeline` and byte-unchanged.
- `deep_research._run_preset` branches on `rp.engine`: `briefing` → `_run_briefing` (the new
  builder), else the pipeline. Persist + frame + tool-view are shared, so a briefing report renders
  in the library and the PWA identically to a pipeline report.
- **V1 (A/B):** a `daily_news_v2` preset carried the same 8 sections + spoken objective as
  `daily_news` with `engine: briefing`, running side-by-side while the shipped `daily_news` stayed
  on the pipeline — both triggerable independently.
- **V3 (promotion):** the briefing engine won the A/B, so `daily_news` itself was rewritten to
  `engine: briefing` (dropping the pipeline-only `news_feeds`/`min_reads` knobs — the builder
  gathers itself) and the `daily_news_v2` twin was deleted. The scheduled daily task points at the
  `daily_news` preset name, so it picked up the briefing engine with no scheduler change. The
  pipeline's two-phase scout→read gather + feed pre-pull is now unused by any shipped preset
  (still present for any future `min_reads` preset; the fetch-first tests exercise it via a
  synthetic pipeline twin).

## V1 surface (shipped this plan)

- `agent/daily_briefing.py` (new) — `DailyBriefingBuilder` (deterministic per-beat gather +
  concurrent force-fetch + one writer via the LLM adapter + completeness check + ≤1 repair),
  the fixed `_BRIEFING_BEATS`, `_Article`/`BriefingResult`.
- `agent/research_presets.py` — the `engine` field.
- `agent/deep_research.py` — `_PRESET_ENGINES`, the `_run_preset` branch, `_run_briefing`
  (frames + persists like `_run`); `DeepResearchService` gains `searxng`/`fetcher` handles.
- `agent/readtools.py` + `main.py` — thread the same `SearxngClient`/`WebFetcher` in.
- `agent/presets/daily_news_v2.preset` (new in V1; deleted in V3 — see below).
- Tests: `test_daily_briefing.py` (gather/fetch/write/repair/degrade/routing), preset
  engine-field tests in `test_research_presets.py`.

## V3 surface (shipped this plan)

- `agent/daily_briefing.py` — the builder now drives its OWN progress timeline (`BRIEFING_PHASES`
  = Gather / Read / Write): the gather and the force-fetch are split into two distinct
  deterministic, zero-token phases (each fired with a status line via a `progress` callback), and
  the writer is **streamed** (`converse_stream`, previewed on a half-second clock that also waits for 64 new characters, `PreviewClock`, since 2026-12-14; the PWA paces each frame and stitches the overlapping thinking tails into one stream)
  so the PWA renders the briefing being written live.
- `agent/contracts.py` — `ToolProgressEvent.phases` carries the run's own ordered stage names, so
  the progress UI draws the engine's real phases instead of a hardcoded list (None = the pipeline's
  fixed timeline, unchanged).
- `agent/deep_research.py` — `_run_briefing` passes the `progress` callback and emits each phase as
  a `ToolProgressEvent` carrying `phases=BRIEFING_PHASES` (via `_briefing_phase`).
- `frontend/src/agent/{DeepResearchProgress.tsx,transcript.ts,types.ts}` — the progress rail draws
  `p?.phases ?? DR_PHASES`, so a briefing shows its three real stages and the pipeline falls back
  to its canonical eight.
- `agent/presets/daily_news.preset` — rewritten to `engine: briefing`; `daily_news_v2.preset`
  deleted.

## Deferred

- **V2 — measured tuning + selection.** After A/B on the box: add the one **triage/selection
  call** the synthesis flagged (deterministic outlet-count salience mis-ranks the day's
  biggest story — the "missed the eclipse / empty World" failures were selection failures),
  tune per-beat quotas / body caps, and decide ledes-vs-full-body.
- ~~**V3 — streaming + promotion.**~~ **Shipped.** The writer is streamed so the PWA shows the
  briefing being written; the engine sends its own dynamic phase list (Gather / Read / Write) so
  the two deterministic, zero-token steps are visible; and, the A/B won, `daily_news` was rewritten
  to the briefing engine (the scheduled task follows the preset name) with the pipeline twin
  deleted.

## Moved to its own tool (2026-12-13)

`JERV_PLANS_AND_TASKS_PLAN.md` P3 moves research onto Jerv's plans, and P4 will delete
`deep_research.py`, so the briefing's run, save, framing and phase events now live in
`agent/news_briefing.py` behind the `news_briefing` tool. The engine is unchanged.
`deep_research(preset=daily_news)` delegates to the same code and still saves under tool
`deep_research`; a `news_briefing` run saves under `news_briefing`. The owner's scheduled news
Task should call `news_briefing`.

## Hardened after adversarial review

V1 was adversarially reviewed; the confirmed defects are fixed: a totally-empty gather now
**refuses** rather than shipping a hollow "nothing happened anywhere" briefing (empty-gather
parity with the pipeline), and a partial blank flags **coverage_limited**; the
section-completeness check is **heading-line based and `&`≡"and" normalized** (a whole-body
substring test both missed dropped headings whose topic appears in prose and needlessly fired
the repair when the writer spelled `&` as "and"); the fetch semaphore is now **global** (was
6× per-beat); `_canon` strips **tracking params** so a feed's `?utm_medium=rss` copy folds
with the bare search URL; gather is **exception-isolated** (an off-contract raise skips one
lead, never crashes the run); dangling `[^n]` markers are neutralized before the Sources block
is rebuilt; and the progress phase moves to "Writing" at the right moment.

## Hardened for hybrid reasoners (live-ops fix)

A live run on a **hybrid reasoner** (`agent.turn` routed to Nemotron 3.5 Lightning) exposed three
gaps — the writer spent its whole output budget in the `<think>` channel, hit `max_tokens`, and
emitted no visible briefing, so a **chars=0 report** was persisted while the PWA showed a frozen
"Writing…" for minutes. Fixed:

- **Budget sized for reasoning headroom.** `_WRITER_MAX_TOKENS` 12k → **32k**, so a reasoner has
  room to finish thinking *and* write. A non-thinking model still stops far under it, so the larger
  ceiling costs nothing there. The initial write and the one repair both use it.
- **Loud failure instead of a hollow report.** If the gather succeeded but the writer returns an
  empty body — or **no** content heading even after the repair — the builder no longer ships the
  silent chars=0 report: it sets **`writer_failed`** with a `failure_detail` (stop reason, how the
  budget split between reasoning and the briefing, the remedy), **error-logs**
  `daily_briefing.writer_produced_no_briefing`, and the caller **refuses** with that diagnosis
  (distinct from the empty-gather refusal). The runaway-reasoning shape is named explicitly.
- **Reasoning is streamed.** The writer's `<think>` tail now streams to the Write phase
  (`ToolProgressEvent.reasoning`, rendered as a collapsible "Thinking…" disclosure) so a long think
  shows the model working, not a blank pane. Only the tail is sent (the trace can run to megabytes).

Note: the writer rides the shared `agent.turn` task, so swapping the agent chat model silently
swaps the news writer too. Giving the writer its own routable task (or a forced non-thinking
config) is a natural follow-up, called out in the failure_detail remedy.

## Tuned for the local Qwen writer (no absence commentary)

After the switch to the local Qwen models (Qwen4 35B-A3B on the Pooled engine), a week of
briefings (December 8–13) read aloud a running list of what they *didn't* have: "the sources
gathered did not include a launch window", "one gap to flag: no new SpaceX reporting", "one note
on sourcing", and a spoken Scope note at the end. Qwen was following the shared synthesizer's
research-report rules (name every gap, close on a Scope note) and the objective's topic lists
literally, as a checklist to account for. Fixed in the writer prompt, without touching the
pipeline:

- **Empty beats leave the outline.** A beat that gathered nothing is dropped from the headings
  the writer is given and from the article block, and is not a repair case. Only sections with
  articles are required; the repair note asks for their stories, never a "nothing new" line.
- **Spoken briefing rules override the system prompt.** The writer prompt says to report only
  what the articles contain, never what is missing; that the objective's topics are what to
  include, not a checklist; no sourcing commentary; and no Scope or production note. A short
  reminder repeats it after the SOURCES list, where Qwen weighs a long prompt most.
- **A `## Scope` section is stripped** from the briefing as a backstop.
- The preset objective drops "always surface SpaceX", "say so in one short sentence" for an empty
  section, and spells out that a missing launch or weather alert is simply not mentioned.

## Tradeoffs / open risks

- **No live judgment in selection yet (V1).** Selection is deterministic (feed + search
  order); the biggest-story-per-section guarantee is V2. Mitigated short-term by over-gathering
  and heavier quotas on the space/AI beats.
- **Writer calls aren't tree-budget/deadline governed (V2).** The builder makes 1–2 direct
  adapter calls (usage is still recorded at the router for cost); a per-run wall-clock/token
  ceiling is a V2 item, low-risk for a 1–2 call engine.
- ~~**Non-streaming writer (V1).**~~ Resolved in V3 — the writer streams into the progress preview.
- **Leans entirely on reliable fetch/extract.** If Tavily/the fetch chain degrades, the
  summary beats thin out (the builder skips failed fetches; a total failure now refuses).
