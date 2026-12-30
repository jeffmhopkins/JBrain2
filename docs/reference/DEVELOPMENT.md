# JBrain2 — Development Standards

> **Status:** Living · **Last verified:** 2026-12-30

These standards bind human and AI contributors equally. CI is the gatekeeper:
lint, typecheck, and tests must be green before merge — no exceptions.

## The architectural constitution

Four rules with no carve-outs:

1. **Every LLM call goes through the adapter.** No direct provider SDK usage
   outside the adapter package.
2. **Every file read/write goes through the storage abstraction.** No direct
   filesystem paths in application code. The one standing exception is the models volume's
   engine-owned files: the weights' page-cache drop (`llm/local_weights.py`) works on the
   weights' own files with plain path I/O, confined to that tree. It is owner-only box state,
   never note content routed around the blob store.
3. **Every database query runs on an RLS-scoped session.** No raw connections
   that bypass the domain-scope GUC.
4. **Model text reaches a screen only as a real stream** (owner, 2026-12-30). An answer,
   a thinking trace or a draft that a screen shows while it is written arrives as the
   model's own deltas over a stream the screen holds open: the turn's SSE, or the live hub
   for work in the worker. Never a snapshot re-read on a clock, never tails paced out on the
   client, never a poll fallback beside a stream (a dropped stream resumes from its offset).
   `backend/tests/unit/test_real_streaming.py` enforces it; `docs/archive/REAL_STREAMING_PLAN.md`
   records how every surface was moved onto a stream.

Layering: routes → services → repositories. No SQL in route handlers. Schema
changes only via Alembic migrations, written reversible unless impossible.

**Prompts live in co-located `.prompt` files, not in code.** An LLM prompt is one
artifact — prose, output JSON schema, token budget, capability tier (`strength:`
— high/low/vision/embedding, resolved to a concrete model by the adapter, never a
model id), and a `version` — in YAML frontmatter + a templated body, loaded by
`jbrain.llm.promptfile` beside the module that uses it (e.g.
`agent/prompts/note_ingest.prompt`, `analysis/prompts/entity_disambiguate.prompt`).
The version is stamped on every record the prompt produces, so a CI guard fails if the
prose changes without a version bump (a re-run is then a deliberate migration) —
`facts.prompt_version` carries the note-conversation persona's version for exactly
that reason. Every prompt lives this way (e.g. `agent.turn`'s personas,
`entity.disambiguate`, `vision.ocr`, `vision.caption`, and the wiki/intake prompts); a new prompt is a new `.prompt` file,
never an in-code string, and tool definitions adopt the same sidecar pattern
(`.tool` files, with a matching version-bump CI guard). A new `.tool` also ships
its PWA step polish in the same PR — a friendly label and an inline-arg policy in
`frontend/src/agent/toolSummary.ts` (docs/reference/ASSISTANT.md "Tools as `.tool`
sidecars"), enforced by `backend/tests/unit/test_tool_step_polish.py`. A tool that gets data and
also shows a card takes a `show` option that returns the data alone (ASSISTANT.md, same
section).

## Comment standards

Comments explain **why**, never **what** — names and types carry the what.
Density is deliberately lean: AI agents and humans both navigate typed code
better than narrated code, and stale comments are worse than none.

- **Python**: type hints required on all function signatures. Google-style
  docstrings on public modules, classes, and functions — one summary line
  always; Args/Returns/Raises only when non-obvious. Trivial private helpers
  need none.
- **TypeScript**: TSDoc on exported functions, hooks, and components only
  where behavior isn't evident from the signature.
- **Inline comments** are reserved for: non-obvious constraints (e.g. "RLS
  requires this GUC set before any query"), workarounds (with a link to the
  upstream issue), and domain rules (e.g. "superseded facts stay queryable
  for citation integrity").
- `TODO(topic): description` — every TODO references a tracked issue or is
  resolved within the PR.
- **No commented-out code in commits.** Git is the archive.

## Code standards

### Python
- **Ruff** for linting and formatting (replaces black/isort/flake8).
- **Pyright** for type checking; public APIs fully typed.
- **pydantic-settings** for config; env vars only; no secrets in the repo.
- Typed exception hierarchy; no bare `except`; structured logging
  (structlog) with request/job IDs.

### TypeScript
- **Biome** for linting and formatting.
- `strict: true`; no `any` without an inline justification comment.
- The API client is a single hand-written fetch wrapper
  (`frontend/src/api/client.ts`) with hand-kept types; OpenAPI-generated types
  are a future step, not yet in place — until then, a backend schema change must
  update the client types in the same PR.

## Git workflow

- **Branch + PR always**, even solo: short-lived branches, merged only with
  CI green. This buys CI gating, AI review passes, and clean revert points.
- **Conventional Commits**: `feat:`, `fix:`, `refactor:`, `docs:`, `test:`,
  `chore:`.
- No force-pushes to `main`.
- **`main` branch protection requires branches to be up to date before merging.**
  Required status checks alone are not enough: they run against a PR's *merge
  base*, which goes stale the moment another PR lands on `main`. Two branches cut
  from the same commit can each pass CI in isolation and both merge — that is how
  two migrations claimed the same revision (`0136`) and broke `alembic upgrade
  head` on the box, since the collision only exists once both are on `main`. The
  `test_migrations.py` single-head guard *does* catch it, but only when both files
  are present in one tree. "Up to date before merging" is what forces the
  second-merging PR to re-sync `main` and re-run that guard against the combined
  tree, so the conflict surfaces at PR time instead of on the box. Enable it in
  the `main` protection rule alongside the required `backend` / `frontend` /
  `docs` checks.
- **Docs reconciled in the same PR** (per `docs/DOC_LIFECYCLE.md`): plan status
  flipped or archived when its waves land, Living docs corrected when behavior
  changes, and `Last verified` bumped. Run `scripts/docs-freshness.sh` first.

## Documentation

`docs/DOC_LIFECYCLE.md` is **binding** — the same standing as this file. It
defines the two doc kinds (Living reference/runbook vs Plan), where each lives
(`reference/` · `runbooks/` · `plans/` · `proposed/` · `archive/`), the freshness
header every doc carries, and the transitions that keep them true. The one rule:
**docs ship with the code** — a feature isn't done until its plan is archived,
and a Living doc is corrected in the PR that changes what it asserts. The `docs`
CI gate (`scripts/docs-freshness.sh`, run it locally first) enforces the
mechanical failure modes; the definition-of-done bullet above and the PR template
carry the rest.

## Spelling

Everything is written in **American English** (owner, 2026-12-28): UI text, what the
panels, watch and phone say, prompts and tool text, docs and comments — *color*,
*center*, *favorite*, *behavior*, *canceled*, *-ize*. The `docs` CI job runs
`python3 scripts/american_spelling.py`, which fails on a British spelling in prose and
fixes it with `--fix`. It reads only prose (docs, prompts, comments, strings with
spaces, JSX text), never identifiers or single-word values, because a stored value or
an outside contract keeps its spelling: a `cancelled` status already in the database,
`CancelledError`, `aria-labelledby`, a tool parameter, a merged migration. A line that
must keep a British spelling (a brand, text matched against a British site) carries
`spelling-ok`. Read a `--fix` diff before committing it: a list of phrases matched
against outside text reads as prose to the gate, and respelling it stops the match.

## Dependency security updates

Dependabot runs **security updates only** for the uv, npm, Gradle and GitHub Actions
dependencies (`.github/dependabot.yml`: each entry has `open-pull-requests-limit: 0`, which
switches routine version bumps off). Its PRs mean an advisory hit a package we ship; they are
reviewed and merged like any other PR, and a lockfile bump still runs the package's whole
gate set. It needs, in the repo's Settings → Code security: the dependency graph, "Automatic
dependency submission" (the only way Gradle reaches the graph), "Dependabot alerts" and
"Dependabot security updates".

Container base images are outside it: Dependabot has no security updates for Docker. The
pinned bases are bumped by hand, and the weekly base-image refresh rebuilds on them.

Dependabot cannot read the Chrome for Testing pin (`deploy/chrome/`), so
`.github/workflows/chrome-pin.yml` compares it with Chrome Stable every Monday and opens one
issue when Stable has moved past it. The bump procedure is `SERVICES.md` *Pinned Chrome*.

## Releases

- Two channels: **stable** (images built on release tags, semver) and
  **edge** (images built on every green `main` commit).
- A release tag is cut deliberately, never automated from merge.
- Every release must be reachable by the supervisor's update sequence:
  schema migrations ship in the same release as the code that needs them,
  and migrations must tolerate the previous release's running code during
  the rolling restart window.

## Development environment

`scripts/dev-setup.sh` is the **single source of truth** for bootstrapping a
dev environment from a fresh checkout: Python deps via `uv sync`, frontend
deps via `npm install`, and a Docker availability check. It is idempotent
and phase-aware (skips parts of the project that don't exist yet).

- **Any PR that adds a dependency, tool, or setup step must update
  `scripts/dev-setup.sh` in the same PR** — the same rule as tests-with-code.
- Environments without a Docker daemon (e.g. Claude Code web sessions) can
  run linters and unit tests but not testcontainers integration tests; the
  test suite must skip those cleanly (pytest marker + docker availability
  check), never fail or hang.

## Verifying a change — run what CI runs, from where CI runs it

**This repo is four separately-configured packages, not one.** Each has its own
toolchain config and its own CI job with its own `working-directory`. Running `ruff` or
`pyright` from the wrong directory silently checks the wrong thing — or nothing — and
the failure surfaces in CI rather than locally.

| Package | CI runs, from that directory | ruff line length |
|---|---|---|
| `backend/` | `ruff check .` · `ruff format --check .` · `pyright` · `pytest` | **100** |
| `supervisor/` | `ruff check .` · `ruff format --check .` · `pyright` · `pytest` | 88 (ruff default) |
| `jlaunch/` | `ruff check .` · `ruff format --check .` · `pyright` · `pytest` | 88 (ruff default) |
| `frontend/` | `npm run lint` · `npm run typecheck` · `npm run test` | — |

Consequences that have each cost a session real time:

1. **`backend/` is 100 columns and every other Python package is 88.** Formatting a
   supervisor file with the backend's config, or vice versa, reformats lines CI will
   then reject — and the diff buries the actual change.
2. **`deploy/sdr/` is LINTED by nothing but TYPECHECKED by `supervisor`'s pyright.**
   It is *tested* by `supervisor`'s pytest, which loads `deploy/sdr/*.py` by path (that
   is why `deploy/sdr/**` is in the `changes` filter for the supervisor job). No job
   runs ruff over it — so run ruff there only with an explicit `--line-length` matching
   the file's existing style, or not at all; running it bare applies ruff's 88-column
   default to files hand-kept near 96 and produces a large unrelated reformat.

   But `supervisor/pyproject.toml` puts `../deploy/sdr` in pyright's `include`, together
   with the `extraPaths` that make the sidecar's bare-name imports resolve. **A sidecar
   edit that no local check covers can still fail CI on types**, and the only way to see
   it first is `(cd supervisor && uv run pyright)`.

   ⟲ This entry said pyright's `include` was `["src", "tests"]` and that the sidecar was
   typechecked by nothing. It has not been true since that line was added, and believing
   it cost a red CI run on PR #1372: an `int()` on a value that is `object` until
   something narrows it, in a file the author had "verified" with ruff and pytest alone.

3. **Every package's gate set is wider than the obvious command.** `frontend` CI is
   `npm run lint`, `npm run typecheck`, `npm run test`, `npm run build` — four, and the
   lint script covers more than `src/`, so `npx biome check src` passes while CI fails.
   Run the package's own npm scripts, not a tool invocation you composed yourself.

   ⟲ Two red CI runs in one session came from exactly this: a `deploy/sdr/` edit checked
   with ruff and pytest but never pyright, and a frontend edit checked with
   `biome check src` rather than `npm run lint`. Both had passed "locally".

4. **CI's Python is newer than the box's.** CI runs the backend on 3.13; the api image
   is `python:3.12-slim`. A 3.13-only stdlib name imports fine in CI and crash-loops the
   live api (`typing.TypeIs`, #3178, fixed in #3185). `backend/pyproject.toml` therefore
   pins pyright's `pythonVersion` to the image's, so `pyright` flags it, and
   `tests/unit/test_image_python_version.py` fails if the two drift apart. Bumping the
   Dockerfile's base means bumping that pin with it.

**Read every exit code.** Chaining checks into one command and piping each to `tail`
hides the one that failed — the second of those two red runs was visible locally and
scrolled past. One command per gate, or `echo $?` after each.

**A change to `deploy/sdr/` is verified by `supervisor`'s WHOLE gate set** — `ruff check
.`, `ruff format --check .`, `pyright`, `pytest` — not the subset that looks relevant.
Run all four from `supervisor/`; the pyright config already knows how to read the
sidecar's tree, so no extra pointing is needed.

### Shell discipline

`cd` inside a compound command persists into later commands in this environment. A
sequence that ends `cd backend && …` leaves the next command in `backend/`, where a
relative path silently resolves somewhere else or fails. **Prefer an absolute path or a
subshell** — `(cd supervisor && uv run pytest)` — over a bare `cd`. A session lost real
work to this: relative-path edits during a mutation-testing run landed in the wrong
place, several mutations stayed live in the file, and the "clean" backup was then taken
*from the already-mutated file*.

## Testing requirements

### Tooling
- Backend: **pytest + pytest-asyncio**. Integration tests run against **real
  Postgres via testcontainers** — never SQLite, never mocked sessions.
- Frontend: **Vitest + React Testing Library**. Later: a thin Playwright
  smoke suite (login → create note → search finds it).

### Coverage gate
- Backend: CI fails below **80% combined line coverage** — the one mechanical
  coverage gate.
- **Security-critical paths require 100%**: RLS policies, auth, capability
  tokens, device keys, domain scoping. This is a review-enforced standard, not
  a separate CI gate. Every new table ships with an RLS test proving a scoped
  session cannot read other domains' rows.

### Rules
- **Tests land in the same PR as the code they cover.** A PR without tests
  for its new behavior does not merge.
- **Every bugfix includes a regression test** that fails before the fix.
- **LLM calls never run in tests.** Use the adapter's fake implementation
  with canned responses. Prompt-quality evaluation is a separate,
  deliberately-run eval suite outside CI.
- Tests are deterministic: no network, no real clock (inject time), no
  ordering dependence. The suite stays fast enough to run on every commit.
- **A test file must pass when it is the only file in the run.** Sharing an
  interpreter hides real defects: `test_lists_pg.py` failed alone for months and
  was green in CI only because `--dist loadscope` happened to seat, in the same
  xdist worker, a sibling that imported the model `jbrain.models.lists` needed and
  did not import itself — SQLAlchemy resolves a ForeignKey's target by string, at
  flush, so the missing mapping raised on the first INSERT and never at import.
  A failure only a solo run can see is invisible to the suite that is supposed to
  catch it, so pinning it takes a test that reconstructs the isolation
  (`tests/unit/test_model_module_isolation.py` re-imports each model module in a
  subprocess with a purged `sys.modules`) — checking the fix by running the file
  alone once proves nothing about tomorrow.

### CI runtime budget
- **Every workflow job declares `timeout-minutes`.** A job that omits it inherits
  GitHub's 360-minute default, which is not a timeout so much as an invitation:
  two runs on `main` burned a full six hours each on a hung `apt-get` before that
  default killed them. Size the budget from the job's observed duration with
  headroom, not from a round number. `backend/tests/unit/test_ci_budgets.py`
  fails the build if a job ships without one, or with one loose enough to be
  meaningless.
- **Superseded pull-request runs are canceled** (`concurrency` + a `github.ref`
  group). Pushes to `main` and tags are exempt — that run publishes images and
  must be allowed to finish.
- **Runner slots are shared by every open pull request**, so a job with nothing to do is
  skipped with a job-level `if:`, never started with its steps gated off. A skipped job
  counts as passed: a job that sums up others (`backend`) must run anyway and check their
  results itself.
- **The two backend test halves are dealt across shards by file**, and within a shard
  `--dist loadscope` gives a module to one worker. A module that mostly WAITS (real timers
  in a subprocess) is listed in `_SPLIT_MODULES` (`backend/tests/conftest.py`) and dealt
  test by test; prefer a fake clock, and make a node script exit once it has answered.
- **App routes are built once per test process** (`backend/tests/route_cache.py`), because
  `create_app` was the suite's largest cost. Keep per-test setup out of app start-up.
- **Network installs are capped and cached, never left to a mirror.** ffmpeg
  comes from `.github/actions/setup-ffmpeg`: one composite action, shared by both
  backend test jobs, with the `.deb`s cached and the download wall-clock-capped.
  `Acquire::*::Timeout` is an *inactivity* timeout and does not catch a slow
  mirror — a backend dribbling 50 kB/s never trips it.

### What gets unit tests vs integration tests
- Pure logic (chunking, RRF fusion, supersession resolution, triage parsing):
  unit tests, no I/O.
- Anything touching Postgres, RLS, the queue, or storage: integration tests
  via testcontainers.
- API surface: httpx against the FastAPI app.
