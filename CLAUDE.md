# JBrain2

Personal knowledge system: notes in → RAG indexing → LLM-maintained wiki with
notes as the sole sources of truth. See `docs/reference/ARCHITECTURE.md` for the full
design, `docs/ROADMAP.md` for phases, `docs/reference/DEVELOPMENT.md` for binding
standards, `docs/reference/PROCESS.md` for the binding multi-wave execution process,
`docs/reference/DESIGN.md` for the binding GUI design system,
`docs/reference/ANALYSIS.md` for the note-analysis pipeline (Phases 2-3),
`docs/reference/ASSISTANT.md` for the agent design,
`docs/reference/PREDICATE_CANONICALIZATION.md` for the embedding-assisted predicate
registry + typed value shapes (largely superseded by the refocus plan), and
`docs/reference/ENTITY_GRAPH_REFOCUS_PLAN.md` for the two-tier predicate model and the
entity-graph refocus (spine, not encyclopedia): the registry is tier-1,
long-tail predicates commit raw with no review card. Phases 0–5 are shipped —
the Phase 5 workflow engine (engine + scheduler + run-log + the
ingest/integration cutover) is complete. The next frontier is Phase 6 (the wiki);
see `docs/ROADMAP.md` for current status. Completed build plans and design
research live under `docs/archive/` (see `docs/README.md` for the full map). How
those docs are kept true — the two doc kinds, the freshness header, and the
archive-on-merge rule — is `docs/DOC_LIFECYCLE.md`, enforced by the `docs` CI gate.
The Minecraft world's story (the Old Makers, Dave the satellite AI, the crew, the
Tricorder, and Dave's in-game words) is canon in the Bleepbloop_City repo's
`notes/lore.md`. That page is the source of truth; jbrain2 only implements it, and when
they disagree the code and docs here are fixed to match it.

## Non-negotiables for all code in this repo

1. All LLM calls go through the LLM adapter — never a provider SDK directly.
2. All file I/O goes through the storage abstraction — never raw paths.
3. All DB queries run on an RLS-scoped session — domain firewalls (health,
   finance, location) are enforced in Postgres, and every new table needs an
   RLS isolation test.
4. Comments explain why, not what. Lean density. No commented-out code.
5. Tests land in the same PR as the code: 80% backend coverage gate,
   security paths at 100%, real Postgres via testcontainers, LLM calls faked.
6. Conventional Commits; branch + PR always; CI green before merge. A PR that adds or
   changes a migration merges through `python3 scripts/premerge-migrations.py --merge <PR>`,
   which checks it against main as it is that second (two PRs, each green alone, keep
   landing the same revision number; `docs/reference/PROCESS.md` "Review").
7. The wiki is machine-written only; humans correct it via correction notes,
   never direct edits.
8. `scripts/dev-setup.sh` bootstraps the dev environment (it auto-runs at
   session start on the web) and must be updated in the same PR as any new
   dependency, tool, or setup step.
9. Docs travel with the code (`docs/DOC_LIFECYCLE.md`): every PR reconciles the
   docs it touches — a plan's status flipped or archived when its waves land,
   Living docs corrected when behavior changes, `Last verified` bumped, and a
   new doc filed by kind (`reference/` / `runbooks/` / `plans/`). Never hardcode
   a volatile counter (e.g. a migration head) in prose. The `docs` CI gate
   (`scripts/docs-freshness.sh`) enforces it.
10. **The owner runs their live box REMOTELY, with no terminal.** They operate and
    maintain the deployment through the PWA — and, when they hand over a token, the
    owner debug console/API (`docs/runbooks/DEBUG_ACCESS.md`). Do NOT answer an
    operational request ("it won't load", "how do I turn on X") with manual shell
    steps (`sudo jbrain …`, `docker compose …`, editing `/opt/jbrain2/.env`) as the
    way to get it done — they cannot run them, and being told to is the recurring
    frustration this rule exists to stop. Reach for the no-terminal paths first: the
    PWA (Settings, **Ops → Update**, On-box models install/uninstall) and the debug
    API. If something genuinely requires host access (a new `.env` flag, a first-time
    host step), say so plainly and treat the terminal dependency as a **gap to design
    out** — new operator features must be PWA- or debug-operable, never shell-only.
11. **Verify with the checks CI runs, from the directory CI runs them in.** This repo
    is four separately-configured packages (`backend`, `supervisor`, `jlaunch`,
    `frontend`), each with its own toolchain config and its own CI job. `backend` is 100
    columns; every other Python package is ruff's default 88. **`deploy/sdr/` is LINTED
    by nothing but TYPECHECKED by `supervisor`'s pyright** (`supervisor/pyproject.toml`
    puts `../deploy/sdr` in pyright's `include`), and tested by `supervisor`'s pytest,
    which loads it by path. So running bare `ruff` over it reformats hand-kept files to
    the wrong width — while an edit there that typechecks nowhere locally still fails
    CI, and the only way to see it first is `(cd supervisor && uv run pyright)`. Run a
    package's WHOLE gate set, not the subset you think your change touched: `supervisor`
    is `ruff check .`, `ruff format --check .`, `pyright`, `pytest`, and a sidecar edit
    that skipped the third one is exactly how a green local run turned CI red. And `cd`
    persists between commands here: prefer `(cd pkg && …)` or absolute paths. See
    `docs/reference/DEVELOPMENT.md` "Verifying a change".
12. **Review your own PRs with agents you spawn, before merging.** The PR's session spawns a
    fresh reviewer agent (and a second, security-only one for security-relevant changes) on
    the PR's current head, fixes what it finds in the same PR (or answers why not), and
    merges only once CI is green and that review is clean. Don't wait on the remote reviewer
    agent (owner, 2026-10-17). Read the PR's comments anyway, and work any GitHub issue that
    names a PR you opened ("Introduced in #N") as a new PR: failing test first, `Fixes #N`,
    merge, deploy, verify. See `docs/reference/PROCESS.md` "Review".
13. **American English spelling everywhere people read** — UI, what the panels, watch and
    phone say, prompts, tool text, docs, comments (*color*, *favorite*, *canceled*, *-ize*).
    Stored values and outside contracts keep theirs (a `cancelled` status in the database,
    `CancelledError`, a merged migration). `python3 scripts/american_spelling.py` runs in
    the `docs` CI job and fails on a British spelling; `--fix` rewrites them. See
    `docs/reference/DEVELOPMENT.md` "Spelling".
14. **Model text streams for real, end to end.** What a screen shows of an answer or a thinking
    trace while it is written comes as deltas over a held-open stream, never a polled snapshot,
    client-paced tails, or a poll fallback (owner, 2026-12-30). `test_real_streaming.py`
    enforces it. See `docs/reference/DEVELOPMENT.md` rule 4.
