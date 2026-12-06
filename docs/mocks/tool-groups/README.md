# Tool groups — a run of one tool folds into one Worked row

> **Status:** GUI gate — **A** (`a-grouped-run.html`) is the binding mock, built in
> `frontend/src/agent/stepGroups.ts` and `FullBrainSurface.tsx` (`StepGroup`). Owner request
> 2026-12-06.

## The problem

One "hello world" JStream scene took Jerv 20 calls, each its own "Worked in JStream" row whose
inline text said only the tool and action (`source · call`). The owner read the Worked list as
spam.

## The design

Three or more consecutive calls to one tool fold into one row: label once, call count, error
count. Opened, each call is listed by what it did (the JStream operation), schema look-ups
dimmed, failures tinted. The backend half (one `describe` for many operations, batched
`calls`) cuts the count itself; see `docs/runbooks/JSTREAM.md`.
