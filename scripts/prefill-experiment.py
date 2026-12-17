#!/usr/bin/env python
"""Build and cost a MODE-(b) tool prefill for jerv, and emit a ready-to-POST
`/api/debug/tool-probe` body so the surface can be tested on the live box with no terminal.

Mode (b) (`docs/plans/TOOL_CATALOG_PLAN.md` §4) keeps every tool CALLABLE — its
`input_schema` stays in the turn's tool array — and defers only the verbose usage prose to
an on-demand `tool_explain(name)`. That is the safe half of the catalog design: nothing is
armed mid-turn, so there is no KV-prefix invalidation, no extra hop on the common path, and
none of the native-tool-calling contradiction that gates W2/W3 there.

A HOT CORE keeps its full description inline. The owner's call is `web_search` + `web_fetch`:
they are the tools jerv actually reaches for, and `web_fetch` carries the densest safety prose
in the surface (never guess a URL; a search FORM is not evidence of absence). Keeping both hot
costs ~4% of today's spend — see the accounting this script prints.

Two constraints the build honours, both discovered the hard way:

1. **Some prose IS the schema.** `analyze_stream`'s `mode`/`captions` allowed values live in
   the description because a JSON-Schema `enum` on that object deterministically segfaults the
   gpt-oss harmony/GBNF path (see its sidecar's NOTE, and the regression test in
   `tests/unit/test_agent_readtools.py`). Deferring that text would leave the model guessing at
   legal values, so a CONSTRAINT_CARRIER keeps its full description regardless of hotness.
2. **A model that doesn't know what it doesn't know won't ask.** The one-line summary has to
   carry the *when to use*, not the *what it is*. This script derives summaries mechanically
   from the first sentence, which is the WEAK version — an authored `summary:` field (the
   metadata half of catalog W0, and forward-compatible here: an authored field wins if present)
   will read better. So a probe result from this script is a LOWER BOUND on mode (b)'s accuracy,
   which is the right direction for an experiment to err.

MEASURED on the live box (2026-08-17, gpt-oss-120b, hot core = web_search + web_fetch). Raw
numbers in `scratchpad/prefill-probe-results.json`.

    mode                 mean input_tokens   vs today   16-case fixture
    today                           22,694       100%   14/16
    b (authored v2)                 11,567      51.0%   14/16
    b, no hot core                  10,451      46.1%   worse (see below)
    b-strict                        11,747      51.8%   —

**Selection parity at half the prefill.** Neither mode dominates: `today` misses the FL-licence
case (it picks `public_records`, which covers medical NPI licences) and the court-records case;
mode (b) misses the court-records case and one noisy science-search case. The single case both
miss is a baseline defect, not a mode effect. On a narrower 7-case fixture mode (b) scored 7/7
against today's 5/7 — that gap did not survive widening, which is the expected direction for a
fixture written alongside the thing it measures.

Five results to carry forward.

(1) **n=1 is noise, and the baseline is not exempt.** `today` scores 3/5 on the categorical-chart
case across repeats. An early pass read a 3-sample difference as a regression; it reversed on the
next run. Repeat any case n>=5 before believing a difference — this runner is single-shot by design.

(2) **Summary WORDING is high-leverage and counter-intuitive.** One line, three phrasings, n=5 on
the same prompt: "Render a categorical breakdown…" 1/5, "Graph numbers you already have BY
CATEGORY…" 2/5, "Show numbers you already have as a bar graph…" 4/5. The winner carries the noun
phrase the owner would type ("as a graph") where the request will match it. Author to the phrasing
the request arrives in, not the vocabulary the codebase uses — and probe each line rather than
trusting a style rule, this one included. A first authored pass made `render_bars` WORSE than
having no summary at all (0/5 vs the derived fallback's 4/5).

(3) **The hot core is justified on accuracy, not just preference.** Dropping it saves a further
~1,115 tokens and makes selection worse (`science_search` 3/3 -> 2/3, `weather_history` scattered
across three answers). The hypothesis that a hot tool's long description out-competes a one-line
summary regardless of fit was tested and REFUTED.

(4) **The b-strict prose gate does not work.** `tool_explain` was never called once, in any mode,
though every deferred summary in b-strict ended "Call tool_explain first." A mandatory
explain-before-use step must be enforced in the HANDLER (refuse-or-auto-explain on first call),
like the scout's search budget. Prose the model may skip is not a gate.

(5) **Watch the fixture as hard as the result.** Three of sixteen cases were wrong on first
writing, all the same way: when a probe contains a deictic ("here", "my", "that"), the tool that
RESOLVES it is a legitimate first step and belongs in `expect`. A fixture bug reads exactly like a
model failure.

Usage:
    scripts/prefill-experiment.py --report
    scripts/prefill-experiment.py --mode b --probe "what's the weather in titusville" > body.json
    scripts/prefill-experiment.py --mode b-strict --hot web_search,web_fetch --report

Then POST the emitted body to `/api/debug/tool-probe` from the owner debug console
(`docs/runbooks/DEBUG_ACCESS.md`) and compare `tool_calls` against the same prompt run with
`--mode today`. No handler ever runs; only schemas reach the model.

To SCORE a mode, use `POST /api/debug/tool-eval` instead: it runs the whole fixture
(`backend/src/jbrain/evals/tool_selection_cases/jerv.json`) on the box with jerv's real
system prompt and tool list, repeats every case, and returns passes and picks per case.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend" / "src"))

from jbrain.agent.agents import JERV_TOOLS  # noqa: E402
from jbrain.agent.toolfile import load_tool  # noqa: E402

TOOLS_DIR = ROOT / "backend" / "src" / "jbrain" / "agent" / "tools"

# The mode-(b) pieces and the case fixture live in the package now, where the box-side
# `POST /api/debug/tool-eval` scores them on the live model with repeats; this script keeps
# the offline token accounting and the one-off probe bodies.
from jbrain.evals.tool_selection import (  # noqa: E402
    AUTHORED,
    CONSTRAINT_CARRIERS,
    load_cases,
)
from jbrain.evals.tool_selection import EXPLAIN_TOOL as _EXPLAIN  # noqa: E402

DEFAULT_HOT = ("web_search", "web_fetch")

# Appended to a deferred tool's summary in `b-strict`. The gate is enforced at the HANDLER
# (refuse-or-auto-explain on first call), never by withholding the schema — withholding is
# mode (a), which cannot work under grammar-constrained native tool-calling because the model
# has no token to emit for a tool that is absent from the array.
STRICT_SUFFIX = " Call tool_explain first."

EXPLAIN_TOOL = {
    "name": _EXPLAIN.name,
    "description": _EXPLAIN.description,
    "input_schema": _EXPLAIN.input_schema,
}


def derive(toolfile, cap: int = 130) -> str:
    """The crude first-sentence fallback — i.e. exactly what a MISSING summary looks like. Kept
    as its own mode so the authored-vs-derived delta stays measurable on every re-probe."""
    flat = " ".join(toolfile.description.split())
    cut = flat.find(". ")
    if 0 < cut < cap:
        return flat[: cut + 1]
    return flat[:cap].rstrip() + ("…" if len(flat) > cap else "")


def summarize(toolfile, cap: int = 130) -> str:
    """The always-on one-liner. Prefers an authored `summary:` sidecar field when one exists
    (forward-compatible with catalog W0a); otherwise falls back to the description's first
    sentence, trimmed. The fallback is deliberately crude — see the module note."""
    authored = getattr(toolfile.spec, "summary", None) or AUTHORED.get(toolfile.spec.name)
    if isinstance(authored, str) and authored.strip():
        return authored.strip()
    flat = " ".join(toolfile.description.split())
    cut = flat.find(". ")
    if 0 < cut < cap:
        return flat[: cut + 1]
    return flat[:cap].rstrip() + ("…" if len(flat) > cap else "")


def build(mode: str, hot: frozenset[str]) -> list[dict]:
    """The tool array for a mode. `today` is the live shape (full description + params)."""
    out: list[dict] = []
    for name in sorted(JERV_TOOLS):
        path = TOOLS_DIR / f"{name}.tool"
        if not path.exists():  # config-gated tool with no sidecar on this box
            continue
        tf = load_tool(path)
        full = mode == "today" or name in hot or name in CONSTRAINT_CARRIERS
        if full:
            desc = tf.description
        else:
            desc = derive(tf) if mode == "b-derived" else summarize(tf)
            if mode == "b-strict":
                desc += STRICT_SUFFIX
        out.append({"name": name, "description": desc, "input_schema": tf.spec.params})
    if mode != "today":
        out.append(EXPLAIN_TOOL)
    return out


def cost(tools: list[dict]) -> tuple[int, int]:
    """(chars, approx tokens) of the serialized tool payload."""
    chars = sum(len(t["description"]) + len(json.dumps(t["input_schema"])) for t in tools)
    return chars, chars // 4


def report(hot: frozenset[str]) -> None:
    base = build("today", hot)
    base_chars, base_tok = cost(base)
    print(f"hot core: {', '.join(sorted(hot))}")
    print(f"constraint carriers (always full): {', '.join(sorted(CONSTRAINT_CARRIERS))}\n")
    print(f"{'mode':10s} {'tools':>6s} {'chars':>9s} {'~tokens':>9s} {'vs today':>9s}")
    for mode in ("today", "b-derived", "b", "b-strict"):
        tools = build(mode, hot)
        chars, tok = cost(tools)
        print(f"{mode:10s} {len(tools):6d} {chars:9,d} {tok:9,d} {100 * chars / base_chars:8.0f}%")

    # What mode (b) cannot reach: params must stay for a tool to remain callable.
    params = sum(len(json.dumps(t["input_schema"])) for t in base)
    print(
        f"\nparams floor: {params:,} chars (~{params // 4:,} tok) = {100 * params / base_chars:.0f}%"
        " of today — mode (b) cannot go below this without dynamic arming (mode (a), gated)."
    )
    fat = sorted(base, key=lambda t: -len(json.dumps(t["input_schema"])))[:5]
    print("fattest PARAMS (the next lever after prose, and a different list than fattest tools):")
    for t in fat:
        print(f"  {t['name']:18s} {len(json.dumps(t['input_schema'])):6,d}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=("today", "b", "b-derived", "b-strict"), default="b")
    ap.add_argument("--hot", default=",".join(DEFAULT_HOT), help="comma-separated hot-core tool names")
    ap.add_argument("--probe", help="user_text for a /api/debug/tool-probe body written to stdout")
    ap.add_argument("--report", action="store_true", help="print the token accounting and exit")
    ap.add_argument(
        "--suite",
        action="store_true",
        help="emit one /api/debug/tool-probe body per fixture case, as JSON lines "
        "(each line also carries `_expect`/`_tests` for scoring — strip before POSTing)",
    )
    args = ap.parse_args()

    hot = frozenset(n for n in args.hot.split(",") if n)
    unknown = hot - JERV_TOOLS
    if unknown:
        ap.error(f"unknown hot-core tool(s): {sorted(unknown)}")

    if args.suite:
        tools = build(args.mode, hot)
        for case in load_cases():
            json.dump(
                {
                    "user_text": case.probe,
                    "task": "agent.turn",
                    "tools": [],
                    "raw_tools": tools,
                    "_expect": list(case.expect),
                    "_tests": case.tests,
                },
                sys.stdout,
            )
            sys.stdout.write("\n")
        return

    if args.report or not args.probe:
        report(hot)
        return

    tools = build(args.mode, hot)
    json.dump(
        {"user_text": args.probe, "task": "agent.turn", "tools": [], "raw_tools": tools},
        sys.stdout,
        indent=2,
    )
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
