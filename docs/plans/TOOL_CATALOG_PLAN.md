# Tool Catalog — a scalable tool surface for a growing tool count

> **Status:** In progress (W1, T0, T1 and T3 shipped) · **Last verified:** 2026-12-27 ·
> **Waves:** W0a◻️ W0b◻️ W1✅ W2◻️ W3◻️ · restart (§11): T0✅ T1✅ T2◻️ T3✅ T4◻️
> **T3 shipped 2026-12-27** (§11 "T3 the catalog"): jerv's 25 most-called tools plus `calculate`
> and `run_python` go in full, every other tool as one line plus its exact schema, and
> `tool_explain` returns the full text as a tool result. 79.2k → 60.9k prompt tokens, 204 → 201
> of 228 on the fixture (noise at 3 runs). T2 (summaries as sidecar fields) was skipped: the
> one-liners live in `agent/tool_catalog.py`.
> **Restarted 2026-12-17 (§11).** jerv now holds 66 tools, 172.7k characters of description and
> schema (~43k tokens) on every step, against 44 and 111k in August. T0 shipped the measuring
> half the plan said must come first: `POST /api/debug/tool-eval` scores jerv's first tool
> choice on a 31-case fixture with its real prompt and tools, repeated per case, and
> `GET /api/debug/tool-usage` ranks what each persona calls. T1 to T4 are gated on its baseline.
> **W1 (umbrellas) is shipped** — the four action/source families collapsed with no capability
> change and no measurable tool-selection regression on the live gpt-oss-120b (validated first via
> the `/api/debug/tool-probe` harness, then per-family): `grokipedia` (5→1),
> `public_records` (4→1 fan-out over identity/court/license/federal_register), `research_report`
> reads (3→1, show/remove kept separate), `external_video` reads (3→1, show/remove/check_channel
> kept separate). jerv's tool surface: **48 → 37**. The read-umbrella + separate-destructive split
> preserves the sub-agent parent⊆child clamp (a library/report child holds only the read umbrella).
> Remaining: **W0b** (trim the fattest descriptions — sequenced by `JERV_CONTEXT_BUDGET_PLAN` §4),
> **W0a** (the family/summary metadata decision in §5) and
> the **gated W2/W3** (the catalog machinery) — behind a pre-built selection-accuracy eval and
> resolving the mode-(a) / native-tool-calling contradiction in §7. See §10.
> (W0a = metadata, W0b = trim — split in §6; W1 = umbrella-consolidate source/action families; W2 = the catalog:
> always-on menu + hot core + `tool_guide`-before-call + auto-load-on-miss; W3 = tune the hot
> core, migrate remaining families, measure.)

> Reconciled with the root `CLAUDE.md` non-negotiables: this changes only how a turn's tool
> schemas are *assembled and disclosed* — it does not touch the LLM adapter, storage, or RLS.
> Tool **permissions/allowlists are unchanged and still authoritative**: reading a guide or
> arming a schema can never grant a persona a tool it isn't allowed (the arm step is gated by
> the same scope/allowlist as a direct call today). Tests land with the code; the menu is
> re-injected as DATA, never as instruction.

## 1. Why

jerv's tool surface is growing and will keep growing (each new capability — the records
adapters, media tools, civic-data sources — adds tools). Measured today (verified against the
sidecars in review):

- **~50 tools on jerv** (`JERV_TOOLS` resolves to **48**) **≈ ~23–26k tokens** of schema —
  the description body + params JSON of those 48 sidecars sums to ~93k chars (÷~3.5–4). jerv
  owns the fat ones: `analyze_stream` ~6.5k, `deep_produce` ~6k, `web_fetch` ~5.7k,
  `deep_research` ~5.5k, `spawn_subagent` ~5.1k chars (whole-file, params included). Against
  jerv's ~131k window (gpt-oss-120b, 128K) that's **~18–20%**, sent on every turn and every
  ReAct step. (The whole repo has ~102 `.tool` sidecars across all personas; 48 is jerv's slice.)
- Two costs grow with the count: **window occupancy** (crowding out working context on long
  deep-research/plan turns) and — the one that bites first — **tool-selection accuracy** (a
  model picks the wrong or misses a tool as the list lengthens and descriptions blur).

**The figures above are the pre-W1 baseline, kept as the record of why this plan exists.**
Current count (2026-08-17): W1's umbrellas took jerv 48 → 37, and growth has since put it at
**44 tools ≈ 111.0k chars of description+params (~27.7k tokens; ~28.7k serialized with the
examples `as_llm_tool` appends)** — the canvas trio being the most recent addition. That is the
plan's own thesis on display: a one-off consolidation buys headroom, not a ceiling. Re-measure
before W0b rather than quoting either number.

**On caching (corrected after review):** there is **no Anthropic prompt caching wired up in this
repo** — zero `cache_control` breakpoints anywhere in `backend/` (the adapter sends
`tools`/`system`/`messages` with no cache markers). And jerv's *default* model is the local
gpt-oss-120b, where Anthropic-style billed caching doesn't apply at all — the only reuse is
llama.cpp **KV-prefix reuse**, a *latency* mechanism, not a dollar one. So the earlier "caching
already blunts the dollar cost" framing was wrong. This cuts two ways for the plan:

- The `tools` block sits near the front of the prompt (before the conversation), so **arming a
  tool mid-turn invalidates KV-prefix reuse from the tools block onward** — the whole
  conversation after it must be re-prefilled that step. Mode (a)'s dynamic per-turn tools array
  therefore has a real latency cost on exactly the model it most wants to protect.
- Regardless, the durable targets remain **window occupancy** and **selection accuracy**,
  neither of which any caching helps.

The goal: make the tool count effectively **unbounded with a ~flat baseline intake**, while
*never* reducing the model's awareness of what tools exist.

## 2. The core principle

> **Separate DISCOVERY from INVOCATION-SCHEMA.** Always show a complete, compact *menu* (so the
> model always knows a tool exists), and load a tool's verbose *use-guide + parameters* only
> when it's about to use it.

The deferred payload is a **use-guide**, not a bare JSON schema — a guide can teach *when to
use* the tool, the common param combos, and the gotchas (e.g. "after `deep_research`, still
call `write_plan_result`; running the tool doesn't tick the box"). For a local model
(gpt-oss-120b) that guidance improves call accuracy more than a dry schema does.

## 3. Design

**Menu (always in context).** Every tool as one line: `name` — ≤~12-word summary, grouped by
`family`. All of jerv's tools ≈ **~600–1000 tokens** (vs ~23k today), and the whole surface
stays discoverable.

**Hot core (always fully loaded).** The ~6–10 highest-frequency tools keep their full
guide+schema inline so everyday turns need **no** guide hop. Initial set (tune in W3):
`web_search`, `web_fetch`, `read_plan`, `write_plan`, `write_plan_result`, `spawn_subagent`,
`deep_research`. These cover the common path; everything else is menu-only until armed.

**`tool_guide(name)` — read before first use.** Returns the tool's full use-guide (what it
does, when to reach for it, parameters with an example, pitfalls) **and arms its schema into
the callable set for the rest of the turn**. This double duty is the crux: a one-line menu
entry is enough to *know* a tool exists but not to emit a valid structured *call* — the guide
step is what makes the real call possible. **Cost to name honestly:** this is a full extra
ReAct round-trip (generate → dispatch guide → observe → generate the real call) per distinct
non-hot tool per turn, paid by the slow local model. The hot core exists to keep that off the
common path; the long tail pays it.

**Auto-load-on-miss (the guardrail) — OPEN ISSUE, see §7.** The intent: if the model emits a
call to a tool that isn't armed yet, the runtime arms it and continues rather than erroring. As
written this **cannot fire under mode (a)** with native, grammar-constrained tool-calling —
the model can only emit a `tool_use` for a tool in the turn's `tools` array, so an unarmed tool
has no token to emit. Resolving this is a precondition for W2 (§7, §10).

**Families / namespaces.** Each `.tool` declares a `family` (`records`, `media`, `research`,
`civic`, `weather`, `planning`, …). Families organize the menu and enable umbrellas.

**Umbrella tools.** Where tools are one shape over many sources/actions, collapse to one
dispatch tool with a `source`/`action` param — the biggest single count reducer, and it keeps
each capability fully documented in one guide:
- `records` — CourtListener / NPPES (`provider_license`) / Federal Register / Wikidata
  (`resolve_identity`) — 4 tools fan under one `public_records(name, sources=[…])`.
- `grokipedia_*` (5) → `grokipedia(action, …)`.
- `*_research_report` (5) → `research_report(action, …)`.
- `*_external_video` (5) → `external_video(action, …)`.
  Rough effect: **19 tools → 4 umbrellas**. Tradeoff to watch: a discriminated-union
  `action`/`source` param is harder for a weak local model to fill than N flat tools (§7).

## 4. Two implementation modes — ship (b), migrate to (a)

- **(b) Defer only the prose (first).** Keep every tool's short summary **+ parameter schema**
  always callable; move just the verbose usage prose into `tool_guide`. Zero call-mechanics
  risk, no hop to *call*, and **no per-turn loop surgery** (the tools array is still assembled
  once). Captures most of the token win immediately (for jerv the prose is the fat part) and
  de-risks the mechanics while the catalog beds in.
- **(a) Defer the schema too (later).** Menu-only tools aren't in the callable set until their
  guide arms them (dynamic per-turn tools array). Maximum intake savings; the mode the count
  scales under. **But** it requires (1) recomputing/re-sending the turn's `tools` + `allowed`
  set *mid-ReAct-loop* — real change to the loop's step machinery, not just registry metadata —
  and (2) a resolution to the auto-load-on-miss/native-tool-calling contradiction (§7). Do not
  start (a) until both are settled.

## 5. Fit to the codebase (verified in review)

- `.tool` sidecars need `family:` and `summary:` — **not a free field-add.** Frontmatter is
  validated by `ToolSpec` with `model_config = ConfigDict(extra="forbid")`
  (`agent/contracts.py:66`), and `ToolSpec` folds into `ToolFile.digest` (`agent/toolfile.py`)
  which the CI version-guard pins. Two routes, each with a cost: (a) declare them as `ToolSpec`
  fields → every sidecar's digest changes and demands a version bump; (b) pop them in the parser
  like `self_editable` → keeps them out of the digest, but `summary`/`family` **are**
  model-facing (they render into the menu the model reads), so popping them removes model-facing
  prose from the very guard designed to force deliberate version bumps. Pick (a) and accept the
  one-time bump wave, or (b) and extend the digest to cover the menu fields. Decide in W0a.
  `JERV_CONTEXT_BUDGET_PLAN` W3 (config-derived lists injected at `schemas_for` time) inherits
  this same question from the other side — injected prose ESCAPES the digest rather than
  breaking it — and blocks on the decision taken here.
- `ToolRegistry` (`agent/toolregistry.py:80`) exists and strictly pairs sidecars with handlers;
  it's the right home for the family/summary metadata, the hot-core set, the menu render, and a
  `guide(name)` accessor — all net-new.
- The per-turn assembly seam is **`ToolRegistry.schemas_for(scopes, allow, extra, hidden)`**
  (`agent/toolregistry.py:144`), called by `AgentLoop` each turn (`agent/loop.py`, ~564/808/1185).
  It emits the callable schemas today; it's the correct extension point to emit menu + hot-core +
  armed schemas and to track the turn's armed set. (Earlier drafts called this an "AgentLoop
  method" — it's a registry method the loop invokes; the seam is real either way.)
- A new `tool_guide` tool: permission mirrors the requested tool's class; only lists/arms tools
  the persona is already allowed (the per-turn `allowed` set is already threaded into
  `ToolContext`).
- Personas opt in behind a flag (`catalog_mode` on the frozen `AgentProfile`, mirroring existing
  optional flags like `budget_multiplier`/`extra_tools`): jerv first; `curator` (a `tools=None`
  wildcard) can stay full-load or opt in later.

## 6. Waves

- **W0a — metadata.** Add `family` + `summary` to every `.tool` — the substrate the catalog
  waves read. Blocked on the §5 decision (`ToolSpec` is `extra="forbid"` and both fields fold
  into `ToolFile.digest`, so this is a real decision, not a free add).

  **Measured 2026-08-17 — mode (b) with tuned summaries beats full descriptions at half the
  prefill.** Final: `today` 22,694 tokens and **5/7** on the fixture; mode (b) with authored
  summaries **11,660 tokens (51%) and 7/7**. `today` fails the FL-license case 5/5 and gets the
  categorical-chart case right only 3/5, so the full descriptions are not a ceiling to protect —
  they are the thing being beaten. Two caveats that bind W0a/W0b both: **n=1 is noise** (the
  baseline itself is 3/5 on one case, and an earlier 3-sample "regression" did not replicate), so
  every gate needs n≥5; and **summary wording is high-leverage and counter-intuitive** — one line
  probed in three phrasings scored 1/5, 2/5 and 4/5, the winner being the one that used the noun
  phrase an owner would type ("as a graph") rather than the codebase's vocabulary ("categorical
  breakdown"). Authoring 44 summaries is therefore real work with a per-line feedback loop, not a
  mechanical pass. Details below.

  **`summary` earns its place, on better evidence than first claimed.**
  `scripts/prefill-experiment.py` probed the live box in three builds: full descriptions,
  mechanically-derived summaries (what a MISSING `summary` looks like), and authored
  when-to-use summaries. The FL-license case picks `public_records` — the wrong source, which
  covers medical NPI licenses, not insurance — **5/5 with the full 2.5k-char description** and
  5/5 with a derived summary, but picks `portal_search` correctly under the authored one. So a
  short, aimed summary routed BETTER than the full description: most of a long description is
  not doing routing work, which is the premise this whole plan rests on.
  A summary must carry **when to reach for the tool**, not what it is.
  *(An earlier pass claimed derived summaries caused a 3/3 → 2/3 regression on the
  categorical-chart case and that `summary` was therefore a hard prerequisite. It did not
  replicate — the next run reversed it — so that case is just unstable under mode (b). Repeat a
  case before believing a difference; the suite runner is single-shot per case.)*
  Raw runs: `scratchpad/prefill-probe-results.json`.
- **W0b — trim.** Trim the fattest descriptions to essentials. **Not "no-change":** the trims
  touch model-facing content, so digests change and CI requires a `version:` bump plus a
  pin-hash update in `tests/unit/test_agent_readtools.py` for every sidecar touched — broad
  but mechanical.

  *W0 was one wave (metadata + trim) because the digest/version-bump cost is shared. It is
  split because `JERV_CONTEXT_BUDGET_PLAN` sequences the trim as a near-term wave while the
  metadata half stays blocked on §5 — and shipping half of an undivided W0 would leave this
  doc's header reading `W0◻️` with the work merged (`DOC_LIFECYCLE` transition 3).*

  Two corrections from that plan's adversarial review, both binding on W0b:

  - **The fattest five are a moving target — re-measure at the start of the wave.** As of
    2026-08-17 they are `web_fetch` 7,206 · `canvas` 6,723 · `deep_research` 6,703 ·
    `spawn_subagent` 6,438 · `deep_produce` 5,896 (desc+params chars) = **29.7% of jerv's
    111.0k**. `canvas` landed in second place days after this scope was written and displaced
    `analyze_stream`; sixteen sidecars now exceed 2.5k. Trim by measurement, not by the list.
  - **Target ~15–20%, not 20–30%, on the five fattest.** A paragraph-level read found most of
    the bulk is load-bearing: `web_fetch`'s anti-URL-fabrication rule and its "a search FORM is
    not evidence of absence" paragraph (both written after production failures), its
    YouTube-captions paragraph (which already *is* the cross-tool disambiguation), and its
    `extract` workflow (a mechanical backstop against the number-invention class);
    `analyze_stream`'s `mode`/`captions` prose, which carries the schema constraint an `enum`
    cannot (§ the GBNF segfault); `deep_research`'s ~2.6k preset catalog, which the model
    cannot call a preset without. `deep_produce`'s ~70% overlap with `deep_research` is the one
    large genuine reclaim — and capturing it means a W1-style umbrella merge, not a trim.
  - **A baseline now exists — finding #2 below is discharged for the cheap waves.** The review
    said "the eval must be pre-built with a baseline and threshold *before* the wave it gates."
    `scripts/prefill-experiment.py --suite` is that fixture (seven routing decisions plus a
    hot-core control), and it has a recorded 2026-08-17 baseline against live `gpt-oss-120b`:
    mean prefill **22,694 tokens**, and the per-case tool choices in
    `scratchpad/prefill-probe-results.json`. Threshold for W0b: no case may regress against
    that baseline, and a case that is deterministic today must stay deterministic (the
    3/3 → 2/3 drop above is what a regression looks like). Seven cases is small — widen the
    fixture as trims land rather than treating a clean run as proof.
  - **`/api/debug/tool-probe` is still not an acceptance gate on its own.** It is a single
    ad-hoc converse — one `user_text`, caller-supplied tool list, proposed calls returned, no
    handler run, no scoring. The fixture + baseline above is what turns it into one; the
    endpoint alone has no case set and no threshold. It was built to bisect gateway segfaults, and it found one.
    W0b changes *semantic* content, whose failure modes are argument-level and downstream
    (a guessed URL, `sources: web` for a library-only question). Either pre-build a fixture set
    with a numeric baseline — which is also finding #2 below, arriving early — or state plainly
    that W0b's acceptance is human review of the diff.
- **W1 — umbrellas.** Consolidate the source/action families (`records`, `grokipedia`,
  `research_report`, `external_video`), 19 → 4. Big count drop, no new machinery, per-source
  clarity preserved inside one guide. Keep each umbrella's param a typed discriminated union.
- **W2 — the catalog.** Build the menu + hot core + `tool_guide` + the turn-assembly change,
  mode **(b)** only, jerv behind `catalog_mode`. **Precondition:** the §7 mode-(a) contradiction
  is documented as out-of-scope for (b) (which doesn't hit it) and a *pre-built* selection-accuracy
  eval exists with a baseline number and a pass threshold (§10). Measure baseline intake tokens
  **and** selection accuracy before/after.
- **W3 — tune + migrate.** Settle the hot-core set from real usage (see telemetry note in §9),
  and *only if* the eval clears it, migrate to mode **(a)** — including the mid-loop tools-array
  recompute and a resolved auto-load-on-miss — bring remaining families under the catalog,
  re-measure.

## 7. Risks & mitigations

- **Mode (a) vs native tool-calling (the one to solve first).** Under native,
  grammar-constrained tool-calling (`ASSISTANT.md`'s hard commitment; the local model decodes
  against the tools grammar), the model *cannot* emit a `tool_use` for a tool absent from the
  turn's `tools` array — so "auto-load-on-miss" can't trigger through the sanctioned channel,
  and catching a prose mention would reintroduce the action-parsing DSL the design forbids.
  **Mitigation:** mode (b) sidesteps it entirely (schema always present). For mode (a), settle
  one of: a two-phase turn (menu-only "intent" pass → arm → real call), or keep the full
  `tools` array but defer only prose (i.e. (a) may simply not be worth it over (b)). Resolve on
  paper before any (a) work.
- **Catalog can hurt the primary cost (accuracy) in the long tail.** Replacing full schemas with
  ≤12-word lines *reduces* disambiguating info exactly where growth lands. Two adjacent tail
  summaries can collide (e.g. "search U.S. court records by name" vs "search federal
  rules/notices by name"). **Mitigation:** summaries must be written to disambiguate, and W2
  gates on measured accuracy, not vibes.
- **Guide hop is a real per-tool round-trip tax** on the slow model, and guides+schemas
  accumulate in the transcript for the rest of a turn that touches several tail tools —
  partially refilling the window. **Mitigation:** hot core covers the common path; keep guides
  tight.
- **KV-prefix cache churn** → menu + hot core are stable; but arming mid-turn (mode a)
  invalidates KV reuse from the tools block onward (§1). Another reason (a) waits.
- **Umbrella dispatch tools becoming grab-bags / harder to call** → keep each umbrella to ONE
  coherent family with a typed `source`/`action`; a guide per umbrella documents each variant.
  Watch that the polymorphic param doesn't cost more accuracy than the count it saves.

## 8. Success criteria

- Baseline per-turn tool intake stays ~flat (menu + hot core) as the tool count grows past
  today's ~50 toward 100+.
- Tool-selection accuracy on the eval set is **maintained or improved** vs. full-load — a
  numeric threshold on a fixed prompt set, not a vibe.
- No capability is undiscoverable from the menu.

## 9. Out of scope / open questions

- The exact hot-core membership (W3 decides from usage).
- Whether the guide is generated from the sidecar body or authored separately (lean: sidecar
  body *is* the guide; `summary` is the menu line).
- **Telemetry for the hot core:** raw data exists — every run writes a step log with tool calls
  (`runs` rows). What's missing is aggregation/ranking over it and a refresh cadence, so the hot
  core is a hand-maintained list until that's built. Scope the aggregation in W3.
- The full name-search *retrieval* registry (ranked search over tool guides) is deliberately
  **not** in this plan — it's a 100s-of-tools solution; the menu + hot core + `tool_guide`
  suffices well past our expected surface.

## 10. Review findings & recommendation (2026-08-08)

Two independent reviewers (a design/architecture lens and a codebase-fit lens) went over the
draft. Their verified facts are folded into §1/§3/§5/§6/§7 above. The load-bearing conclusions:

**Verified accurate:** the ~48-tool / ~23–26k-token footprint and the fat-tool list; that
`ToolRegistry`, `AgentLoop`, `schemas_for`, the `tools=None` curator, and `AgentProfile` flags
all exist and are the right seams; every umbrella family count (5/5/5/4).

**Corrected in this revision:** no prompt caching in the repo (the "dollars are solved" premise
was wrong); ~15% → ~18–20% of window; `schemas_for` is a registry method (not AgentLoop's);
`ToolSpec` `extra="forbid"` + digest guard makes `family`/`summary` a real decision, not a free
add; W0 is broad (digest/version bumps), not "no-change." (W0 is now split W0a/W0b — §6.)

**The two real design risks (both gate the catalog, not the cheap waves):**
1. **Mode (a) + auto-load-on-miss contradicts native tool-calling** (§7). Must be resolved on
   paper before any (a) work.
2. **W2's accuracy gate isn't a gate** if its eval harness is built *inside* W2. The eval must
   be pre-built with a baseline and threshold *before* the wave it gates.

**Recommendation — split the plan:**
- **Do now:** W0a/W0b (metadata + trim) and W1 (umbrellas). Low risk, no new machinery, capture the
  bulk of the token win at today's scale. Ship as their own PR(s).
- **Gate:** W2/W3 (the catalog machinery) behind (1) resolving the mode-(a) contradiction and
  (2) a pre-built selection-accuracy eval with a numeric baseline/threshold — and only if a
  measured occupancy/accuracy problem survives W0+W1.

## 11. The December restart (2026-12-17)

The plan stalled after W1 on its two review findings: no pre-built accuracy eval, and mode (a)
against native tool calling. The tool count grew 44 → 66 in the meantime. The restart orders
the remaining work so the eval exists before anything it gates, and maps onto the waves above:

| Wave | What | Old wave | Gate |
|---|---|---|---|
| **T0** ✅ | Measure: the fixture moves into the package (`evals/tool_selection_cases/jerv.json`, 16 → 31 cases (the two that claimed an attachment no probe can send were dropped), the new ones from the 2026-12-07 tool-use review's misses and from tools the old fixture never touched) and is scored on the box by `POST /api/debug/tool-eval` (`evals/tool_selection.py`), with jerv's real system prompt and tool list from the warm-prefix build (`agent/priming.prime_inputs`), every case repeated (default 5), in the workshop slot. `GET /api/debug/tool-usage` (`agent/tool_usage.py`) counts calls per persona and tool from `run_steps`, and the tools a persona's allowlist named (`runs.call_stamp`) but it never called. A first `tool_explain` call is scored as the tool it names, a reply cut off at the token cap is an error rather than a pick, and a case whose tools this box lacks is skipped. | new | none |
| **T1** | Merge and trim: 13 cuts from the tool review (plan family 4 → 2, report and video library `show` folded into the read, radio 4 → 1, weather 3 → 1, news 2 → 1, `name_session` to a server-side title, `generation_models` folded into descriptions), and trim `check_video`, `canvas`, `web_fetch`, `jcontrol` toward ~4k characters. | W0b + more W1 | T0 `today` baseline (131/155), no case worse over 5 runs |
| **T2** | `summary` and `family` as `ToolSpec` fields, one version-bump wave (settles §5 for route (a): model-facing text stays inside the digest). Each summary probed against the fixture. | W0a | same |
| **T3** | Mode (b) for jerv behind `catalog_mode`: hot core from T0's usage data keeps full prose, the rest send summary + schema, `tool_guide` serves the prose once per tool per chat. | W2 | passes ≥ T0 `b` baseline (142/155) over 5 runs, prefill down |
| **T4** | Only if T3 still leaves a real context problem: long-tail schemas behind a fixed `tool_guide` + `use_tool(name, arguments)` pair (server-validated arguments), which keeps the tools array, and so the prefix cache, unchanged. Answers §7 without arming mid-turn. | W3 | T3's gate plus the bad-argument rate |

### T3 the catalog (shipped 2026-12-27)

By 2026-12-27 jerv held 98 tools (55 after T1, nine days earlier) and opened every chat with
79.2k tokens, about 64k of them tool text and 15k the persona. The warm prefix held: 91% of
new chats in the two weeks before restored it from Gufo's disk tier (1 GB in ~0.5 s, ~0.6 s to
first token), and a cold read was ~26 s at ~3.1k tokens/s. So the cost was memory (each chat
Gufo keeps ready carries its own ~1 GB of prefix rows, 1.55 GiB per 128k at q8), the ~26 s
after a restart or update, and above all growth, not the warm path.

Usage over 2026-12-13 to 27 (`GET /api/debug/tool-usage`): 25 tools made 90% of 5,207 calls,
and 28 were never called. Those 25, plus `calculate` (`run_python` is already among them),
are `tool_catalog.CORE`.

The shape is mode (b) with the trigger moved off the persona: `ToolRegistry.schemas_for`
briefs every tool outside `CORE` (and the `analyze_stream` constraint carrier) whenever the
admitted list holds `tool_explain`. jerv holds it, nobody else does, so no persona is cut off
from text it cannot fetch, and the keeper's prime, a chat re-read and the turn itself all build
the identical list. Nothing is armed mid-chat: an eval probe whose list differed from the
primed one re-read 60k tokens every time (~20 s), which is what arming would cost each change
on this recurrent model. `catalog_mode` on `AgentProfile` was not needed.

Fixture, 76 cases × 3, Qwen4 35B-A3B on the box:

| List | Tools | Tool chars | Mean prompt tokens | Passes |
|---|---|---|---|---|
| full (`mode: full`) | 90 | 238.2k | 79.2k | **204 / 228** |
| catalog (the default, then run as `b` with this core) | 91 | 170.0k | 60.9k | **201 / 228** |

The model never called `tool_explain`. The tail cases (weather, records, radio, time, compute)
did not move; the differences sat in core tools (helpers against `plan`) and in
`video_change_caption`, which sent `read_video`'s work to `video_assets` 3/3 under its derived
first sentence and now has an authored summary. `tests/unit/test_tool_catalog.py` caps jerv's
opening prompt at 230k characters (persona plus tool text; ~219k at ship), so a new tool lands
in the tail or the cap is raised on purpose. Re-run the eval after the box updates, `mode: full`
beside the default, before changing `CORE`.

After the box updated (2026-12-27) the keeper's prime measured 61,241 tokens. The persona
prompt was then cut from 49.5k to 33.3k characters (`agent-jerv-v131`), mostly where it
repeated the tools' own descriptions (web, browse, helpers, media, the pad); the compute and
citation rules were left as they were.

T4 (the tail's schemas behind a fixed `use_tool`) would take the prefix to about 42k but sends
arguments the model cannot see a schema for; it waits until growth puts the prefix back near
79k.

### T1 merge and trim (shipped 2026-12-17, measured 2026-12-18)

Three PRs, one family each: weather and news (#2361), the library, radio and plan folds
(#2363), then the server-side chat title and the four trims. jerv goes from 66 tools to 55.
Old names still answer: `agent/retired_tools.py` adds "It was folded into …; call that
instead." to the refusal, naming the replacement only when the caller holds it.

Two cuts were not made, so the plan's 66 → 53 is 66 → 55:

- **`aprs_recent` stays separate** (radio is 4 → 2, not 4 → 1): it is read-class, other
  personas hold it, and the location firewall lists it by name. Folding it into the
  side-effecting `radio` would hand those personas the radio's writes.
- **`generation_models` stays a tool.** Its handler records why it is a tool and not prose:
  the installed models change at runtime, and prose in the cached tool block would go stale
  or break the prefix cache. It is 596 characters. The fixture should accept it as the first
  call for `comic_pages` and `song`, where jerv's prompt asks for it.

`name_session` is gone: `agent/chat_title.py` names an unnamed chat from its first message in
a `session.title` one-shot beside the turn, in the small slot, so it neither delays the reply
nor evicts the interactive prefix (the reason the old completion was removed in favor of the
tool). The chart miss is settled in `canvas`: numbers in hand are drawn in the call, with
`calc()` bar widths and an SVG viewBox in data units, so no `run_python` step is needed.

Trims: `web_fetch` 8.1k → 4.2k, `jcontrol` 8.0k → 5.8k, `check_video` 13.6k → 9.2k,
`canvas` 12.9k → 10.9k. `check_video` keeps every JBFX helper; going further means serving
that reference on demand, which is T3's `tool_guide`.

**Result** (`today`, 31 cases × 5, the same Qwen4 35B-A3B on the box): **133 / 155**, against
T0's 131. 54 tools offered (was 65), 147.0k tool characters (was 171.0k), 50.4k mean prompt
tokens (was 56.8k, −11%). No call failed or was cut off. Up: `bar_graph_in_hand` 0 → 1 (the
first `canvas` pick), `research_writeup` 1 → 2, `game_loop` 1 → 4. Down: `comic_pages` 2 → 1
and `song` 3 → 1, all but one miss (a `run_python` in `comic_pages`) a `generation_models` first
call. Rerun ×10 each: `song` 7/10
(T0 was 3/5), `comic_pages` 1/10 with the other nine all `generation_models`. jerv's prompt asks
for that call before it researches how to prompt a model, so the fixture now accepts it for
both cases, as the T0 notes proposed; with it accepted neither case is worse than T0, and the
same run scores 140 / 155.
The dated-series chart (`dated_trend_in_hand`) still goes to `run_python` 5/5: the `canvas` wording
moved the bar chart once, not the line chart, so it is T2's to probe with a summary.

### T0 baseline (recorded 2026-12-17)

`POST /api/debug/tool-eval`, 31 cases × 5 runs, Qwen4 35B-A3B (`qwen4-35b-a3b-q8e`) on the box,
hot core `web_search` + `web_fetch`. No case was skipped, no call failed or was cut off.

| Mode | Tools | Tool chars | Mean prompt tokens | Passes |
|---|---|---|---|---|
| `today` | 65 (one of jerv's 66 isn't offered on the box) | 171.0k | 56.8k | **131 / 155** (84.5%) |
| `b` | 66 | 81.6k | 32.0k | **142 / 155** (91.6%) |

Mode (b) cut the prompt by 44% and scored higher, with no case worse. It gained on
`research_writeup` (1 → 4, `plan`), `comic_pages` (2 → 4), `song` (3 → 5), `game_loop` (1 → 4,
`make_loop` over `calculate`) and `keep_document` (4 → 5). It never called `tool_explain`.

Misses to take into T1/T2:

- **Charts of numbers in hand** (`bar_graph_in_hand`, `dated_trend_in_hand`): 0/5 in both. The
  model picks `run_python` (in one run `calculate`) to compute before drawing, never `canvas` first. A
  description problem in `canvas`/`run_python`, or a fixture that should accept a compute step;
  decide before T1 trims `canvas`.
- **`comic_pages` / `song` picking `generation_models`** first (in `today`; `comic_pages` still
  misses once in `b`) is what jerv's prompt tells it to do before researching how to prompt the
  models; the fixture should probably accept it (and T1
  folds that tool into the descriptions anyway).
- **`keep_document` picking `pad_write`** once, in `today` only: the draft pad shipped after the fixture was
  written; accept it or say in the summaries which is for what.

The 30-day usage read (`GET /api/debug/tool-usage`) behind the hot core: `web_fetch` 448 calls,
`web_search` 200, `edit_image` 191, `generate_image` 138, `update_task` 118, `run_python` 111,
`name_session` 91; 15 of jerv's tools were never called (the radio and APRS tools,
`public_records`, `portal_search`, `science_search`, `weather_history`, `transcribe`,
`current_location`, `panel_notify`, `save_report`, and the library show/remove tools).
