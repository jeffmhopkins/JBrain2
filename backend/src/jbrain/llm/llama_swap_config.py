"""Generate the llama-swap gateway config (llama-swap.yaml).

The single source of truth for the gateway's per-model `llama-server` command —
crucially the `-c` context window, which must equal what the router reports to the
PWA's context meter (jbrain.llm.router.context_window). Two callers share it so the
two never drift:

  - scripts/local-llm-setup.sh + the deploy re-stamp (deploy/local-models-sync.sh),
    via `python -m jbrain.llm.llama_swap_config <models_dir>` reading the MANIFEST env.
    Its `_main` also loads the operator's SAVED per-model window/slot overrides from the
    settings store (`_saved_overrides`) and applies them — so an update never resets a raised
    `-c` back to the catalog default (the bug that let a 128k-configured model overflow at 32k);
  - the settings API, at runtime, to re-stamp a model's `-c` after the operator
    edits its context window — written atomically into the mounted models dir,
    which the gateway (run with `--watch-config`) hot-reloads. A `-c` change takes
    effect on the model's next (re)load, so the API unloads a resident model after
    rewriting so its next request reloads at the new window.

Both non-test callers now pass the saved overrides (the settings API directly, the deploy CLI
via `_saved_overrides`), so the served `-c` matches the meter without depending on the boot
reconcile (`api.llm_settings.reconcile_gateway_windows_on_boot`), which stays as a backstop.

Every model joins a single non-swapping group (`swap: false`), so llama-swap never
evicts one to load another — the app (jbrain.llm.residency) is the sole evictor,
freeing the fewest models to hold a free-RAM floor before each load. `exclusive:
false` lets an on-demand request still load a member.

Each manifest entry is a catalog dict (jbrain.llm.local_catalog.LocalModel
asdict): id, served_model, gguf_include, mmproj_include, context_window,
recommended. `windows` overrides a model's `-c` by catalog id.

ONE FILE PER ENGINE (jbrain.llm.engine, FLASH_NEXT_ENGINE_PLAN §4). The standard `local-llm`
gateway reads `llama-swap.yaml` and the Flash-Next container `llama-swap.flash-next.yaml`; each
renders only its own engine's catalog entries, so neither gateway ever tries to load a model
its build cannot serve. Every reader takes the engine explicitly — the caller resolves the
active one from the settings store — so "which file" has one answer per call.
"""

from __future__ import annotations

import contextlib
import glob
import json
import os
import pathlib
import re
import sys
from collections.abc import Mapping, Sequence
from typing import cast

import yaml

from jbrain.llm import engine as engines
from jbrain.llm import launch_flags, local_catalog, slot_roles

# Concrete, distinct upstream ports — llama-swap's ${PORT} macro isn't substituted
# by every build, and the non-swapping group runs models concurrently so they can't
# share a port. 127.0.0.1: llama-swap and llama-server share the container.
UPSTREAM_PORT_BASE = 9100


def resolve_weight(root: str, model_id: str, pattern: str, *, external_shards: int = 0) -> str:
    """The weight path (RELATIVE to the model dir) for a model's glob — the first
    shard for a multi-part GGUF (llama.cpp follows it to the rest). Raises if
    nothing matches or a shard set is incomplete, so a partial download fails here,
    not cryptically at gateway load.

    Searches recursively: some repos (Unsloth's UD-Q* quants) nest the shards in a
    quant subdirectory, so `hf download` saves them under `<id>/<quant>/`. The
    return value is relative to `<root>/<id>` (a bare filename at the top level, or
    `<quant>/<file>` when nested) so the gateway's `-m /models/<id>/<rel>` resolves
    either way. hf's `.cache/` download-staging dir is skipped.

    `external_shards` counts shards served from another file (an engram swapped in with
    `--ple`), which the set is complete without."""
    base = os.path.join(root, model_id)
    matches = sorted(
        m
        for m in glob.glob(os.path.join(base, "**", pattern), recursive=True)
        # `exists` follows a link: a shard linked from a `weights_from` base whose target is
        # gone is a missing shard, not a resolved one.
        if ".cache" not in os.path.relpath(m, base).split(os.sep) and os.path.exists(m)
    )
    if not matches:
        raise FileNotFoundError(
            f"no file matching {pattern!r} for {model_id} under {root} — download incomplete?"
        )
    rels = [os.path.relpath(m, base) for m in matches]
    shards = [r for r in rels if "-00001-of-" in os.path.basename(r)]
    if shards:
        first = shards[0]
        total = int(os.path.basename(first).split("-of-")[1].split(".gguf")[0])
        if len(matches) + external_shards != total:
            raise FileNotFoundError(
                f"{model_id}: expected {total} shards for {pattern!r}, found {len(matches)}"
            )
        return first
    return rels[0]


def _external_shards(m: Mapping[str, object]) -> int:
    return 1 if m.get("ple_include") else 0


def _base_of(m: Mapping[str, object]) -> local_catalog.LocalModel | None:
    """The catalog entry whose files `m` serves too (`weights_from`), or None."""
    base_id = m.get("weights_from")
    return local_catalog.get(str(base_id)) if base_id else None


def _gufo_files(m: Mapping[str, object]) -> dict[str, tuple[str, str, int]]:
    """A Gufo entry's served files by role — `model` (shard 1, whose folder holds the rest of
    the split set), `ngram` (an `--ngram-table`), `mtp` (`--mtp-model`), `mmproj` — each as
    (folder id, glob, external shard count).

    Three layouts (GUFO_ENGINE_PLAN §2, G7): a standalone entry holds every file itself; a
    `weights_from` entry holds a link to its base's shard 1 beside its own remaining shard and
    reads the base's engram file; an overlay (`ngram_table_include`) holds only its engram table
    and serves every other file from the base's folder, as is."""
    model_id = str(m["id"])
    base = _base_of(m)
    out: dict[str, tuple[str, str, int]] = {}
    if base is not None and m.get("ngram_table_include"):
        out["model"] = (base.id, base.gguf_include, 0)
        out["ngram"] = (model_id, str(m["ngram_table_include"]), 0)
        home = base.id
    elif base is not None:
        # The link is named like the base's shard 1, and this entry's own shard completes it.
        out["model"] = (model_id, base.gguf_include, 1)
        out["own"] = (model_id, str(m["gguf_include"]), 0)
        if base.ple_include:
            out["ngram"] = (base.id, base.ple_include, 0)
        home = model_id
    else:
        out["model"] = (model_id, str(m["gguf_include"]), _external_shards(m))
        home = model_id
    if m.get("mtp_include"):
        out["mtp"] = (home, str(m["mtp_include"]), 0)
    if m.get("mmproj_include"):
        out["mmproj"] = (home, str(m["mmproj_include"]), 0)
    return out


def _required_files(m: Mapping[str, object]) -> list[tuple[str, str, int]]:
    """Every (folder id, glob, external shard count) that must resolve for `m` to serve."""
    if m.get("engine") == engines.GUFO:
        return list(_gufo_files(m).values())
    model_id = str(m["id"])
    out = [(model_id, str(m["gguf_include"]), _external_shards(m))]
    if m.get("ple_include"):
        out.append((model_id, str(m["ple_include"]), _external_shards(m)))
    if m.get("mmproj_include"):
        out.append((model_id, str(m["mmproj_include"]), 0))
    return out


def unresolved_ids(root: str, models: Sequence[Mapping[str, object]]) -> tuple[str, ...]:
    """Catalog ids whose REQUIRED weight files don't all resolve under `root`, in manifest
    order — the set a provisioning run still has to download.

    Why the provisioning scripts must not use a bare `*.gguf` presence check instead: a model's
    required file set is a property of the CATALOG, and it changes between releases. When an
    entry gains a file it didn't need before — a vision projector added to a variant that was
    text-only — a directory holding the previous release's weights still matches `*.gguf` and
    reads as complete, so the download is skipped. `render` then resolves every glob for the
    WHOLE roster in one pass and raises on the one that's missing, which takes every other
    model's config down with it: the deploy re-stamp aborts, and the boot reconcile
    (`api.llm_settings.reconcile_gateway_config`, which swallows render failures so a bad glob
    can never block startup) silently applies nothing. Resolving exactly the globs `render`
    will is the only check that cannot drift from what the config generator demands."""
    missing: list[str] = []
    for m in models:
        for folder, pattern, external in _required_files(m):
            try:
                resolve_weight(root, folder, pattern, external_shards=external)
            except FileNotFoundError:
                missing.append(str(m["id"]))
                break
    return tuple(missing)


# Where llama-server may save/restore KV-slot files, under the models volume — one
# subdirectory per model, so `kv_prefix`'s pruning can never reach past its own model.
KVSLOT_DIR = ".kvslots"

# Where the local-llm image ships vendored chat-template overrides (Dockerfile.local-llm
# COPY target). A catalog `chat_template_file` basename is resolved against this to the
# `--chat-template-file` path llama-server reads; the two MUST agree.
CHAT_TEMPLATE_DIR = "/opt/jbrain/chat-templates"

# Flags an operator flag SUPERSEDES rather than duplicates. `--load-mode` is llama.cpp's
# replacement for the deprecated `--mmap`/`--no-mmap`/`--mlock` family, and it warns when both
# appear ("only the last flag on the command line will take effect"). Resting on argv order is
# exactly what #1152 refused to do for `--image-min-tokens`, so setting the new flag removes the
# old ones instead. Same reasoning generalized: a command line carrying two flags that contradict
# each other is unreadable as a record of what is actually served.
_SUPERSEDES: dict[str, tuple[str, ...]] = {
    "-lm": ("--mmap", "--no-mmap", "--mlock"),
    "--load-mode": ("--mmap", "--no-mmap", "--mlock"),
    # Two spellings of one flag: setting either replaces the other's copy rather than adding a
    # second placement rule beside it. An operator `-ot` therefore REPLACES the catalog's
    # (Flash-Next's `per_layer_token_embd=CPU`), so an experiment must restate that rule.
    "-ot": ("--override-tensor",),
    "--override-tensor": ("-ot",),
}


# A token that could change the SHAPE of the rendered YAML or of the command llama-swap splits:
# whitespace (a smuggled extra flag), any control character (a newline starts a new YAML
# entry — a second model with its own `cmd:`), quotes and backslash-escapes the command
# splitter would interpret, and `#`. The settings API validates operator values against a
# per-flag pattern; this is the second wall, so an override stored before that validation
# existed — or arriving by any other path — can never render.
_UNSAFE_TOKEN = re.compile(r"[\s\x00-\x1f\x7f\"'`#]|^$")


class UnsafeArgument(ValueError):
    """A command token that would break out of its place in the rendered config."""


def _rejected_operator_args(
    model_id: str, args: Sequence[str], *, gufo: bool = False
) -> str | None:
    """Why `model_id`'s STORED operator flags may not be served, or None when they may.

    The settings API's allowlist and value shapes, re-applied to what is stored (a row that
    bypassed the API — or one saved before a flag left the list, like the retired
    `--cache-ram` — must not become an argv the gateway executes), plus `_UNSAFE_TOKEN`.
    The reason names the no-shell fix, because the owner reads it on the settings screen."""
    problem: str | None = None
    try:
        launch_flags.validate(args, gufo=gufo)
    except launch_flags.LaunchFlagError as exc:
        problem = str(exc)
    else:
        bad = next((a for a in args if _UNSAFE_TOKEN.search(a)), None)
        if bad is not None:
            problem = (
                f"{bad!r} cannot appear in a llama-server argument (whitespace, control "
                "characters, quotes and '#' are refused)"
            )
    if problem is None:
        return None
    return (
        f"{model_id}: its saved launch flags were NOT applied — {problem}. The model is served "
        "with its catalog flags only. Clear them from the debug console: PUT "
        f'/api/debug/llm/local-models/{model_id}/extra-args with {{"args": []}}, or set '
        "allowlisted ones the same way"
    )


def _refuse_unsafe(model_id: str, cmd: Sequence[str]) -> None:
    for token in cmd:
        if _UNSAFE_TOKEN.search(token):
            raise UnsafeArgument(
                f"{model_id}: refusing to render the launch argument {token!r} — whitespace, "
                "control characters, quotes and '#' cannot appear in a llama-server argument"
            )


def _drop_operator_overridden(args: Sequence[str], operator_args: Sequence[str]) -> list[str]:
    """Strip from a base command every flag the operator has also set (and its value), so the
    operator's copy appended afterwards is the ONLY occurrence.

    Also applied to a catalog entry's own `extra_server_args` against the shared command, for
    the same invariant one layer down: Flash-Next's `--load-mode none` must REMOVE the shared
    `--no-mmap`, not sit beside it relying on argv order. No standard entry's flags overlap
    the shared command, so for them this is a no-op and their lines are unchanged.

    The invariant is #1152's, generalized: a command line carrying the same flag twice is
    unreadable as a record of what is actually served, on a box whose only window into the
    engine is that string. #1152 established that for `--image-min-tokens` alone, by making it
    a field. But `-ub` and `-cram` are BOTH hardcoded in the shared command and on
    `EXTRA_ARG_FLAGS`, so overriding either already emitted it twice and left the result
    resting on llama.cpp taking the last one — true today, undocumented, and exactly what
    #1152 refused to rely on. Doing it here instead of per-flag means the next flag added to
    the allowlist inherits the guarantee rather than the bug.

    A value is a following token that does not start with `-`, matching how the settings API
    validates these args (every allowlisted flag takes one except the boolean `--swa-full`)."""
    overridden = {a for a in operator_args if a.startswith("-")}
    for flag in tuple(overridden):
        overridden.update(_SUPERSEDES.get(flag, ()))
    out: list[str] = []
    skip_value = False
    for token in args:
        if token in overridden:
            skip_value = True
            continue
        if skip_value:
            # Consume the dropped flag's value, but never swallow the next flag: a boolean
            # like `--swa-full` has no value to eat.
            skip_value = False
            if not token.startswith("-"):
                continue
        out.append(token)
    return out


_SPEC_FLAGS = ("--spec-type", "--spec-draft-n-max", "--spec-draft-n-min", "--spec-draft-p-min")


def _drop_speculative(args: Sequence[str]) -> list[str]:
    """Remove every speculative-decoding flag (and its value) from a command.

    Used when an operator asks for a second slot: the two cannot coexist, so the flags come out
    rather than the request being ignored. Dropping the whole family — not just `--spec-type` —
    because llama-server rejects a `--spec-draft-*` tuning flag with no mode to tune."""
    out: list[str] = []
    skip = False
    for token in args:
        if token in _SPEC_FLAGS:
            skip = True
            continue
        if skip:
            skip = False
            if not token.startswith("-"):
                continue
        out.append(token)
    return out


def _is_speculative(extra_server_args: Sequence[str]) -> bool:
    """Whether a model's serving flags turn on speculative decoding (`--spec-type <mode>`),
    which constrains it to a single sequence. Read off the flags rather than a catalog boolean
    so the constraint can't drift from the thing that causes it."""
    return any(a == "--spec-type" for a in extra_server_args)


def _is_mtp_speculative(extra_server_args: Sequence[str]) -> bool:
    """`--spec-type draft-mtp` — the self-drafting shape whose draft has no KV of its own,
    so KV-slot save/restore stays sound (local_catalog.is_mtp_speculative is the same test
    on the catalog object)."""
    args = list(extra_server_args)
    try:
        return args[args.index("--spec-type") + 1] == "draft-mtp"
    except (ValueError, IndexError):
        return False


def _flash_roster(
    models: Sequence[Mapping[str, object]], selection: str | None
) -> list[Mapping[str, object]]:
    # The same decision the remap makes (`served_flash_model`), so the config always names the
    # model every local call is routed to.
    served = local_catalog.served_flash_model(selection, {str(m.get("id")) for m in models})
    return [m for m in models if served is not None and m.get("id") == served.id][:1]


def _gufo_roster(
    models: Sequence[Mapping[str, object]], selection: str | None
) -> list[Mapping[str, object]]:
    # The same decision the remap makes (`served_gufo_model`): the selection (else this
    # process's) when installed, else the first installed Gufo entry.
    served = local_catalog.served_gufo_model(selection, {str(m.get("id")) for m in models})
    return [m for m in models if served is not None and m.get("id") == served.id][:1]


def render(
    models: Sequence[Mapping[str, object]],
    root: str,
    *,
    windows: Mapping[str, int] | None = None,
    slots: Mapping[str, int] | None = None,
    extra_args: Mapping[str, Sequence[str]] | None = None,
    image_min_tokens: Mapping[str, int] | None = None,
    engine: engines.Engine = engines.STANDARD,
    rejected: dict[str, str] | None = None,
    flash_model: str | None = None,
    gufo_model: str | None = None,
    kv_types: Mapping[str, str] | None = None,
) -> str:
    """The full llama-swap.yaml text for `models` (catalog manifest dicts). `root`
    is the host path to the weights (globbed to resolve filenames); `windows` maps
    catalog id → context-window override (absent = the model's catalog default);
    `slots` maps catalog id → llama-server `-np` parallel slot count (absent/1 = a
    single slot, today's behaviour). A model with 2 slots serves its `window` on EACH
    slot — so `-c` is set to `window * slots` (llama-server divides `-c` evenly across
    `-np`) to keep the per-slot window at the value the router reports to the meter.
    The second slot is the interactive keep-warm slot: the jerv prefix lives there,
    isolated from background/title traffic on the other slot (docs/runbooks/STRIX_HALO_SETUP.md).
    `extra_args` maps catalog id → EXTRA llama-server flags, appended after the model's
    static catalog `extra_server_args`. It is the operator's remote escape hatch for trying a
    launch flag on a live box with no terminal (CLAUDE.md #10); the API allowlists which flags
    may be set, because a bad one stops llama-server booting.
    Every model joins one `swap: false` group so the gateway never auto-evicts — the
    app is the sole evictor (jbrain.llm.residency).

    Only `engine`'s entries are rendered (engine.models_for): callers pass the whole installed
    manifest, and the other engine's models are left to that engine's own file.

    A model whose stored operator flags fail validation is rendered WITHOUT them (catalog flags
    only) rather than failing the whole file: one bad row must not stop every other model's
    window and slot overrides from reaching the gateway. Each such model's reason is added to
    `rejected` (catalog id -> reason) when the caller passes a dict to collect them.

    The Pooled engine's file names ONE model — the selected one (`flash_model`, else this
    process's selection, `local_catalog.flash_model`) when it is installed, else the first
    installed flash-engine entry — because the engine holds one model at a time and the remap
    sends every local call to it (FLASH_ENGINE_QWEN4_MTP_PLAN §3.2). The Gufo engine's file
    likewise names one model (`gufo_model`, by the same rule), with Gufo's own command
    (`_render_gufo`); `kv_types` (catalog id -> K/V cache type) defaults to this process's
    selection (`local_catalog.kv_type`)."""
    models = engines.models_for(engine, models)
    if engine == engines.FLASH_NEXT:
        models = _flash_roster(models, flash_model)
    if engine == engines.GUFO:
        return _render_gufo(
            _gufo_roster(models, gufo_model),
            root,
            windows=windows or {},
            slots=slots or {},
            extra_args=extra_args or {},
            rejected=rejected,
            kv_types=kv_types,
        )
    windows = windows or {}
    slots = slots or {}
    extra_args = extra_args or {}
    image_min_tokens = image_min_tokens or {}
    # An empty roster renders `models: {}`: a bare `models:` parses as null, which is not the
    # mapping llama-swap (or `served_shape_from_config`) expects.
    header = "models:" if models else "models: {}"
    lines = ["# Generated by jbrain.llm.llama_swap_config — do not edit by hand.", header]
    for i, m in enumerate(models):
        port = UPSTREAM_PORT_BASE + i
        model_id = str(m["id"])
        gguf = resolve_weight(
            root, model_id, str(m["gguf_include"]), external_shards=_external_shards(m)
        )
        # A pooled entry's shape is the pool, whatever window or slot count is saved for it:
        # an override from before the pool (F2 stored some for Flash-Next) would otherwise
        # re-split the cells and break the role-to-slot pinning the router relies on. The one
        # saved value it honors is a pool size from the entry's own choices (`KvPool.resized`).
        pool = slot_roles.pool_shape(m, windows.get(model_id), slots.get(model_id))
        window = windows.get(model_id, int(cast(int, m["context_window"])))
        catalog_args = tuple(
            str(a) for a in cast("Sequence[str]", m.get("extra_server_args") or ())
        )
        # The floor is a catalog FIELD, so an operator override simply wins — there is no flag
        # to rewrite and the command line carries exactly one --image-min-tokens.
        floor = image_min_tokens.get(model_id, cast("int | None", m.get("image_min_tokens")))
        operator_args = tuple(str(a) for a in extra_args.get(model_id, ()))
        # Re-apply the settings API's allowlist to what is STORED, and serve the model without
        # its operator flags when they fail (see the docstring). `_refuse_unsafe` below stays
        # the hard wall for the rest of the line, which comes from code and the catalog.
        reason = _rejected_operator_args(model_id, operator_args)
        if reason is not None:
            operator_args = ()
            if rejected is not None:
                rejected[model_id] = reason
        # Absent an operator count, the catalog's `default_slots` (1 on every standard entry).
        n_slots = max(1, slots.get(model_id, int(cast(int, m.get("default_slots") or 1))))
        cells = window * n_slots
        if pool is not None:
            cells, n_slots = pool
        # Either source can turn speculation on: the catalog's static flags, or an operator
        # trying `--spec-type` remotely via the extra-args route. Both must pin the model to
        # one slot, so the test reads the flags actually going on the command line.
        # Speculation and parallel slots are MUTUALLY EXCLUSIVE: llama.cpp's speculative paths
        # serve ONE sequence — MTP takes no second parallel slot, and draft acceptance collapses
        # as concurrent sequences rise (reported on this exact gfx1151 SoC).
        #
        # This used to resolve the conflict by pinning n_slots to 1 and ignoring the operator.
        # It now resolves the other way: an explicit request for a second slot DROPS speculation.
        # Silently ignoring the request was the worse failure — a second slot is the only thing
        # that keeps a background task following the interactive model (`research.title`) out of
        # the slot holding a 32k primed prefix, and losing that prefix costs a ~100 s cold
        # prefill. The chat titler (`session.title`) is one such task again: it runs in the
        # small slot, which a second slot keeps apart from the interactive one.
        # Whichever the operator picks, they get the one they asked for.
        speculative = _is_speculative(catalog_args + operator_args)
        if speculative and n_slots > 1:
            catalog_args = tuple(_drop_speculative(catalog_args))
            if pool is None or not _is_speculative(operator_args):
                # (A tuning flag left with no mode is one llama-server rejects.)
                operator_args = tuple(_drop_speculative(operator_args))
            # A pool's slot count is not the operator's to trade (it is the pool's), so the
            # reasoning above does not apply: an operator who sets `--spec-*` on a pooled model
            # is asking for speculation across the pool, the Q4 spike of
            # FLASH_ENGINE_QWEN4_MTP_PLAN §3.3, set and cleared through the extra-args route
            # (no terminal). The catalog's own flags still come out until an entry adopts it.
            speculative = _is_speculative(operator_args)
        cmd = [
            "llama-server",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            # Total KV cells: llama-server splits `-c` evenly across `-np` slots, so
            # `window * n_slots` keeps each slot at `window` — the value the router reports
            # to the meter. n_slots==1 leaves this exactly `window` (unchanged behavior). A
            # pooled entry serves its pool's cells, shared by every slot (`--kv-unified` below).
            "-c",
            str(cells),
            # Tool calling needs the model's own chat template: --jinja makes
            # llama-server render the embedded (Hermes-style for Qwen) tool-use
            # template and parse `<tool_call>` blocks back into structured
            # `tool_calls`. Without it the OpenAI `tools` we send have no grammar
            # behind them and the model free-forms text (a narrated, never-called
            # image) — so the on-box image tools never fire.
            "--jinja",
            # gfx1151 stability/perf flags: flash attention + --no-mmap; -ngl 999
            # offloads every layer to the iGPU.
            "-fa",
            "1",
            "--no-mmap",
            # Prompt cache OFF. llama.cpp defaults `--cache-ram` to 8192 MiB, so every resident
            # model silently reserves 8 GiB of HOST memory for conversation state that survives
            # slot eviction — and on Strix Halo host and device draw on one physical pool, so
            # that is 8 GiB out of the same budget the weights come from.
            #
            # The goal it loses to is CO-RESIDENCY: gpt-oss-120b + a Qwen3.8 27B held together
            # with no swapping. MEASURED 2026-08-21, at the served windows, against a 124.0 GB
            # GTT cap with the guard holding 6 GB back:
            #
            #   with the default   109.3 GB resident   ->   8.7 GB headroom
            #   with `-cram 0`      93.3 GB resident   ->  24.7 GB headroom
            #
            # 8.7 GB is one wrong estimate away from the freeze this box has taken three times.
            # 16 GB is the whole difference between "marginal" and "comfortable", and it buys
            # the pair without shortening either model's context.
            #
            # The cost is real and accepted: an evicted conversation now re-prefills instead of
            # being restored from host RAM. Co-residency is what pays for it — a model that is
            # never swapped out is a model whose slots are not being fought over in the first
            # place.
            #
            # That last sentence was written for the single-slot world and does NOT hold for
            # slot contention, which is a different fight: `-np 2` exists precisely because the
            # slots ARE contended, and `--cache-ram` is what upstream uses to make an evicted
            # slot cheap to recover (it copies the outgoing prompt to host RAM before
            # overwriting). At 0 there is no copy, so a slot taken by a background prompt is a
            # total loss, recoverable only from this repo's own disk store — ~100 ms warm, so
            # the trade still comes out ahead, but the two decisions pull against each other
            # and neither comment said so. See PROMPT_CACHE_HARDENING_PLAN.md P2.
            #
            # `local_catalog.CACHE_RAM_GB` MOVES WITH THIS. Serving `-cram 0` while budgeting
            # 8 GiB over-reserves every model and evicts pairs that fit; the inverse
            # under-reserves on the box's freeze path.
            "-cram",
            "0",
            # Prompt-prefix KV reuse (docs/reference/PROMPT_CACHE.md): keep the KV of a
            # matching
            # leading prefix and salvage it via KV-shifting even after a later divergence. 256 is
            # the min
            # chunk worth reusing. Pairs with W1's cache-stable message layout.
            #
            # REAL on an attention model (gpt-oss). On a HYBRID it is worse than useless: you cannot
            # KV-shift a recurrent state, and the partial-range `seq_rm` this path calls returns
            # false for
            # recurrent memory, which reaches GGML_ABORT — the server dies. We have not hit it
            # because on
            # an identical prompt the reuse loop never executes (n_past already equals the prompt
            # length),
            # so it is a latent crash rather than a live one. It should be dropped for hybrid
            # entries;
            # that needs a per-model field and is not done here.
            # OBSERVABILITY, and it is not optional here. llama-server exposes whether a model
            # is actually speculating in exactly two places: `/slots[].speculative` (a real
            # bool from `can_speculate()`) and the `/metrics` spec-decode counters. Neither
            # endpoint exists unless these flags are passed. Without them the only readable
            # signal is `/props`'s `speculative.types`, which is a DEAD FIELD — the server
            # builds it from a fresh task_params it never populates, so it reads "none" on
            # every build whether or not speculation is running. This box spent a whole
            # investigation concluding MTP was off from that field. Never again: if a serving
            # mode can't be observed, it can't be tuned, and it will be misdiagnosed instead.
            "--slots",
            "--metrics",
            # Physical batch. NOT llama-server's default of 512: llama.cpp #27237 reports the
            # qwen35 hybrid (Gated DeltaNet) emitting GARBAGE OUTPUT at ubatch 512 on Vulkan
            # while 1024 and 4096 are clean — and this deployment serves exactly that arch on
            # exactly that backend. That is the WHOLE justification. An earlier version of this
            # comment also credited 1024 with trimming the big-vocab graph reserve (#23527) by
            # ~3 GiB, which was wrong twice over: on an unfixed build a LARGER ubatch grows that
            # buffer rather than shrinking it, and the issue is fixed anyway (PR #24086 clamps
            # the reserve to `n_outputs_max`), so ubatch does not touch it on any build we run.
            # At Qwen3.8's 248k vocab the reserve now costs ~11 MiB, not gigabytes.
            "-ub",
            "1024",
            # Per-slot context checkpoints, down from llama-server's default of 32. Each is a full
            # copy
            # of the recurrent state on a HYBRID model — ~150 MiB for Qwen3.8 (upstream #27211
            # measures
            # 149.6 MiB for this exact arch), device-resident, so 32 is ~4.7 GiB per slot.
            #
            # Checkpoints are the prefix-reuse mechanism, and on a hybrid they are the ONLY one: a
            # recurrent model's pos_min is always ~the end of the sequence, so llama.cpp takes the
            # checkpoint branch every request and, finding no match, logs `forcing full prompt
            # re-processing due to lack of cache data` and reprocesses from zero (discussion #19264,
            # closed 'It's already implemented'; PR #20288).
            #
            # MEASURED on this box 2026-08-18, and it is not what an earlier version of this comment
            # predicted: with a checkpoint hit a warm prime is 0.99 s reusing 32,485 of 32,489
            # tokens.
            # Caching WORKS here. Sweeping this value 2 -> 8 moved a cold prime by 0.2% (101.26 ->
            # 101.08 s)
            # — which measures nothing, because if no checkpoint MATCHES the count is irrelevant. Do
            # not
            # read that as evidence the flag is inert.
            #
            # Left at 2 pending a trace-level diagnosis (`-lv 4`: `created context checkpoint` /
            # `restored context checkpoint`) that shows whether checkpoints are being created and
            # matched
            # at all. Raising the count without that only spends memory. It is on the extra-args
            # allowlist
            # so the question is answerable without a release (docs/runbooks/STRIX_HALO_SETUP.md).
            "--ctx-checkpoints",
            str(
                local_catalog.ctx_checkpoints(
                    cast("float | None", m.get("checkpoint_gb")),
                    cast("int | None", m.get("served_ctx_checkpoints")),
                )
            ),
            # Without this llama.cpp uses 8192, which makes the count above nearly useless: the
            # checkpoints bunch at the end of the conversation and none covers an earlier
            # divergence. The two are one setting (local_catalog.CHECKPOINT_MIN_STEP).
            "--checkpoint-min-step",
            str(local_catalog.CHECKPOINT_MIN_STEP),
            "-m",
            f"/models/{model_id}/{gguf}",
            "-ngl",
            "999",
        ]
        # ALWAYS explicit, even at 1. llama-server's `-np` default is `auto`, which current
        # builds resolve to a multi-slot value — so omitting the flag does NOT mean one slot,
        # and a single-slot serving mode would be silently violated.
        #
        # Above 1 this is the second slot the interactive prefix is MEANT to survive in, and
        # this comment used to claim it as isolation: "neither can evict the other's cache".
        # It is not, and nothing here makes it so. There is no pinning anywhere — no
        # `--slot-prompt-similarity`, no `id_slot` on any request the gateway sends, no
        # reservation. llama-server picks the slot with the longest matching prefix and,
        # for a prompt that matches none, falls back to the LEAST RECENTLY USED slot — which
        # is precisely the idle slot holding the primed prefix whenever the owner is not
        # mid-turn. A background prompt with a different system header matches nothing.
        #
        # So a second slot buys ONE dissimilar request of headroom, not immunity: it makes the
        # prefix outlive a single interloper, and over a stream of heterogeneous background
        # traffic it is still taken. The durable protection is the disk store, which puts the
        # prefix back in ~100 ms (jbrain.llm.kv_prefix), and `-cram 0` below means there is no
        # in-RAM prompt cache to fall back on when a slot IS taken. Sized and described in
        # docs/plans/PROMPT_CACHE_HARDENING_PLAN.md P2; the owner-facing text says the same.
        cmd += ["-np", str(n_slots)]
        if pool is not None:
            # One shared pool: each slot grows into whatever cells are free (up to n_ctx_train)
            # instead of a fixed `-c / -np` share. The save path is not for kv_prefix (which
            # gates on the catalog and still rejects this entry): `POST /slots/{id}?action=erase`
            # answers 501 without it, and erasing idle slots in OUR order is how the router keeps
            # the pool from filling (jbrain.llm.slot_roles).
            cmd += ["--kv-unified", "--slot-save-path", f"/models/{KVSLOT_DIR}/{model_id}"]
        # KV-slot save/restore target (jbrain.llm.kv_prefix). Attention models get the flag;
        # a plain recurrent model's slot cannot be restored (the path clears the context
        # checkpoints that are its only prefix-reuse mechanism), and an EXTERNAL-draft
        # speculative entry carries draft state no slot file captures — neither gets the
        # flag, so a misdirected save fails loudly at the server instead of writing a file
        # that can only restore garbage. Two overrides: `kv_slot_restorable` (per-entry,
        # shapes reasoned through and verified live), and recurrent+MTP self-drafting —
        # the qwen3.8 hybrids whose restore the Fast-Qwen-loads patched engine makes
        # reusable. The FLAG alone causes no saves (KvPrefixStore._eligible gates those on
        # the owner's patch setting); without it the store's _resolve finds no save dir and
        # silently declines, which is how the toggle shipped inert on 2026-08-24.
        if pool is None and (
            m.get("kv_slot_restorable")
            or (not m.get("recurrent") and not speculative)
            or (m.get("recurrent") and _is_mtp_speculative(catalog_args + operator_args))
        ):
            cmd += ["--slot-save-path", f"/models/{KVSLOT_DIR}/{model_id}"]
        # Prompt-prefix KV reuse — for an ATTENTION model only. On a recurrent/hybrid stack you
        # cannot KV-shift the state, and the partial-range `seq_rm` this path calls returns false
        # for recurrent memory, which reaches GGML_ABORT: the server dies. It has never fired
        # here only because on an identical prompt the reuse loop never executes (n_past already
        # equals the prompt length) — a latent crash, not a no-op. Prefix reuse on these models
        # is mediated entirely by context checkpoints instead (see --ctx-checkpoints).
        if not m.get("recurrent"):
            cmd += ["--cache-reuse", "256"]
        # A thinking model emits its reasoning inline as `<think>…</think>`;
        # `--reasoning-format deepseek` (paired with --jinja above) makes llama.cpp parse
        # those tags out of `content` into the `reasoning_content` channel OpenAI-compatible
        # clients read as the reasoning trace. Empty (the common case) leaves llama.cpp's `auto`.
        reasoning_format = str(m.get("reasoning_format") or "")
        if reasoning_format:
            cmd += ["--reasoning-format", reasoning_format]
        ple = m.get("ple_include")
        if ple:
            cmd += ["--ple", f"/models/{model_id}/{resolve_weight(root, model_id, str(ple))}"]
        mmproj = m.get("mmproj_include")
        if mmproj:
            cmd += ["--mmproj", f"/models/{model_id}/{resolve_weight(root, model_id, str(mmproj))}"]
        # Full history on the sliding-window layers. Without it a slot restore on an SWA model
        # succeeds and is then thrown away (see LocalModel.kv_full_history).
        if m.get("kv_full_history"):
            cmd.append("--swa-full")
        # Override the GGUF's embedded chat template with a vendored one when the catalog asks
        # (deploy/chat-templates/). Composes with --jinja above: llama-server renders THIS
        # template and still detects the tool-call format from its `<|channel|>` markers. Used
        # to move gpt-oss's harmony `Current date` off the prompt head so a daily rollover
        # stops re-prefilling the whole persona+tools prefix.
        chat_template = str(m.get("chat_template_file") or "")
        if chat_template:
            cmd += ["--chat-template-file", f"{CHAT_TEMPLATE_DIR}/{chat_template}"]
        # Model-specific serving flags (e.g. the MTP variant's `--spec-type draft-mtp …`
        # self-speculative-decoding config), appended verbatim after the shared flags.
        # Emitted from the field so exactly one occurrence reaches the command line, whether
        # the value came from the catalog or from an operator override.
        if floor is not None:
            cmd += ["--image-min-tokens", str(floor)]
        # The Flash engine's llama.cpp (from 882b189, #33377) caps a Qwen-VL image at the
        # 2116-token warmup unless told otherwise, which would also clamp any floor above it.
        if mmproj and engine == engines.FLASH_NEXT:
            cmd += ["--image-max-tokens", str(local_catalog.VISION_MAX_IMAGE_TOKENS)]
        cmd = _drop_operator_overridden(cmd, catalog_args)
        cmd += catalog_args
        # Operator overrides last, so they append to (never reorder) the catalog's own flags —
        # and anything they override is stripped from what came before, so each flag appears
        # exactly once whether its value came from this module, the catalog, or the operator.
        cmd = _drop_operator_overridden(cmd, operator_args)
        cmd += operator_args
        _refuse_unsafe(model_id, [*cmd, str(m["served_model"])])
        lines.append(f"  {m['served_model']}:")
        lines.append(f"    proxy: http://127.0.0.1:{port}")
        lines.append("    cmd: >")
        lines.append("      " + " ".join(cmd))

    # One non-swapping group with EVERY model as a member: `swap: false` means llama-swap
    # never evicts a member to load another, and `exclusive: false` lets an on-demand request
    # still load one. So the gateway never auto-evicts — the app (jbrain.llm.residency) is the
    # sole evictor, freeing the fewest models to hold the free-RAM floor before each load. This
    # replaced the old all-or-nothing pin (recommended pair ≈ 91 GB, no headroom) that
    # hard-locked the host; the app's budget is what keeps it safe.
    resident = [str(m["served_model"]) for m in models]
    if resident:
        lines.append("groups:")
        lines.append("  resident:")
        lines.append("    swap: false")
        lines.append("    exclusive: false")
        lines.append("    members:")
        lines += [f"      - {name}" for name in resident]

    return "\n".join(lines) + "\n"


# How long llama-swap waits for `/ready`. Gufo may hash every weight file in full at its first
# start (~58 GB) before it loads, so the usual few minutes would give up on a cold first start
# and the switch would roll back.
GUFO_HEALTH_CHECK_TIMEOUT_S = 1800
_GIB = 1024**3


def _gufo_kv_type(m: Mapping[str, object], kv_types: Mapping[str, str] | None) -> str:
    model = local_catalog.get(str(m["id"]))
    if model is not None:
        return local_catalog.kv_type(model, kv_types)
    return str(m.get("default_kv_type") or local_catalog.GUFO_KV_F16)


def _gufo_cache_ram_gb(m: Mapping[str, object]) -> float:
    model = local_catalog.get(str(m["id"]))
    if model is not None:
        return local_catalog.served_cache_ram_gb(model)
    return float(cast(float, m.get("cache_ram_gb") or 0.0))


_GUFO_MAX_REQUEST_BYTES = 128 * 1024 * 1024


# Gufo's disk prompt cache, on the `gufo_cache` volume beside its weight-digest cache: the one
# writable, gufo-owned place in its read-only container (deploy/docker-compose.yml).
GUFO_PROMPT_CACHE_DIR = "/home/gufo/.cache/prompt"


def _render_gufo(
    models: Sequence[Mapping[str, object]],
    root: str,
    *,
    windows: Mapping[str, int],
    slots: Mapping[str, int],
    extra_args: Mapping[str, Sequence[str]],
    rejected: dict[str, str] | None,
    kv_types: Mapping[str, str] | None,
) -> str:
    """The Gufo engine's llama-swap config: one model, launched as `gufo serve … llm`.

    Its sessions are the pool's slots and its shared state cap is the pool's size (patch P1's
    `--shared-state-tokens`), while `--context` stays the per-request window; the two are kept
    apart (`LocalModel.default_window`). `--enable-yarn` only when the context is above the
    GGUF's own (Gufo refuses either mismatch). Images by `--mmproj`, always passed explicitly so
    Gufo's own lookup beside the shard never decides. Gufo answers `/health` while still
    loading, so llama-swap checks `/ready`."""
    lines = ["# Generated by jbrain.llm.llama_swap_config — do not edit by hand."]
    lines.append(f"healthCheckTimeout: {GUFO_HEALTH_CHECK_TIMEOUT_S}")
    lines.append("models:" if models else "models: {}")
    for i, m in enumerate(models):
        port = UPSTREAM_PORT_BASE + i
        model_id = str(m["id"])
        files = {
            role: f"/models/{folder}/{resolve_weight(root, folder, glob_, external_shards=ext)}"
            for role, (folder, glob_, ext) in _gufo_files(m).items()
        }
        pool = slot_roles.pool_shape(m, windows.get(model_id), slots.get(model_id))
        context = int(cast(int, m["context_window"]))
        cells, sessions = pool if pool is not None else (context, 1)
        native = int(cast(int, m.get("gguf_context_length") or 0))
        catalog_args = tuple(
            str(a) for a in cast("Sequence[str]", m.get("extra_server_args") or ())
        )
        operator_args = tuple(str(a) for a in extra_args.get(model_id, ()))
        reason = _rejected_operator_args(model_id, operator_args, gufo=True)
        if reason is not None:
            operator_args = ()
            if rejected is not None:
                rejected[model_id] = reason
        # Gufo's default body cap is far below a 1M-token prompt (4-5 MB of text) plus inline
        # images; G1's probe serves at 128 MiB, so the engine does too.
        cmd = ["gufo", "serve", "--host", "127.0.0.1", "--port", str(port)]
        cmd += ["--max-request-bytes", str(_GUFO_MAX_REQUEST_BYTES), "llm"]
        cmd += ["--model", files["model"]]
        if "ngram" in files:
            cmd += ["--ngram-table", files["ngram"]]
        cmd += [
            "--served-model-name",
            str(m["served_model"]),
            "--sessions",
            str(sessions),
            "--context",
            str(context),
        ]
        if native and context > native:
            cmd.append("--enable-yarn")
        cmd += ["--shared-state-tokens", str(cells)]
        # Only an entry with a K/V type choice takes the flag: patch 0004 declares it for Qwen4
        # alone, and Flash-Next's cache is F16 (Gufo's default).
        if m.get("kv_gb_per_128k_by_type"):
            cmd += ["--kv-type", _gufo_kv_type(m, kv_types)]
        if "mtp" in files:
            cmd += ["--mtp-model", files["mtp"]]
        if "mmproj" in files:
            cmd += ["--mmproj", files["mmproj"]]
        cache_ram = _gufo_cache_ram_gb(m)
        # Gufo reads 0 as "automatic" (up to 32 GiB, never booked here), so none is `off`.
        cmd += ["--cache-ram-bytes", str(int(cache_ram * _GIB)) if cache_ram else "off"]
        cache_disk = float(cast(float, m.get("cache_disk_gb") or 0.0))
        if cache_disk:
            # Primed prefixes only: every other request says `cache_persist: false`
            # (`gufo_cache.apply`, `openai_slot_fit`'s relays), so no conversation lands here.
            # One directory per model, since one Gufo server owns a directory and refuses one
            # another server's checkpoints are in.
            cmd += ["--cache-disk", f"{GUFO_PROMPT_CACHE_DIR}/{model_id}"]
            cmd += ["--cache-disk-bytes", str(int(cache_disk * _GIB))]
        cmd = _drop_operator_overridden(cmd, catalog_args)
        cmd += catalog_args
        cmd = _drop_operator_overridden(cmd, operator_args)
        cmd += operator_args
        _refuse_unsafe(model_id, [*cmd, str(m["served_model"])])
        lines.append(f"  {m['served_model']}:")
        lines.append(f"    proxy: http://127.0.0.1:{port}")
        lines.append("    checkEndpoint: /ready")
        lines.append("    cmd: >")
        lines.append("      " + " ".join(cmd))
    return "\n".join(lines) + "\n"


def write(
    root: str,
    models: Sequence[Mapping[str, object]],
    *,
    windows: Mapping[str, int] | None = None,
    slots: Mapping[str, int] | None = None,
    extra_args: Mapping[str, Sequence[str]] | None = None,
    image_min_tokens: Mapping[str, int] | None = None,
    engine: engines.Engine = engines.STANDARD,
    rejected: dict[str, str] | None = None,
    flash_model: str | None = None,
    gufo_model: str | None = None,
    kv_types: Mapping[str, str] | None = None,
) -> str:
    """Render and atomically write `engine`'s config ({root}/llama-swap.yaml for the standard
    gateway; engine.CONFIG_FILE) — temp + rename so the gateway's --watch-config never sees a
    half-written file. Returns the path.

    NO-OPS WHEN THE RENDERED CONFIG IS UNCHANGED, and that is the whole point of the
    comparison rather than a micro-optimization: rewriting this file KILLS EVERY RESIDENT
    MODEL.

    DIAGNOSED on the box 2026-08-20, after the owner reported — repeatedly, and was
    repeatedly told it was a display artifact — that staging a model in the PWA unloaded
    gpt-oss-120b. The chain:

      a settings PUT (context window / image floor / slots / extra args)
        -> `api.llm_settings._try_regenerate` calls this
        -> `os.replace` lands a file with a fresh mtime, even byte-identical
        -> llama-swap's `--watch-config` poller compares MTIME + SIZE, so it fires
        -> llama-swap `reload()` builds a new server and calls `old.Shutdown()`
        -> every running llama-server process dies

    Two things made it invisible for so long. The unload happens inside llama-swap, so no
    `box_events` row is written and the vitals surface stays silent — the app genuinely does
    not know it happened. And `_unload_if_loaded`, right beside the regen call, unloads only
    the model named in the PUT, which makes the code read as if a settings edit touches one
    model. It touches all of them. Confirmed in llama-swap's own log, where `reloading
    configuration` sits between every one of three consecutive manual loads of gpt-oss.

    A PUT that genuinely changes a served command still writes, still reloads, and still
    costs the resident set — correctly, since the model must relaunch to pick it up."""
    text = render(
        models,
        root,
        windows=windows,
        slots=slots,
        extra_args=extra_args,
        image_min_tokens=image_min_tokens,
        engine=engine,
        rejected=rejected,
        flash_model=flash_model,
        gufo_model=gufo_model,
        kv_types=kv_types,
    )
    path = engines.config_path(root, engine)
    # llama-server does not create its --slot-save-path, and a save into a missing
    # directory fails exactly once — on the first prime after a fresh volume, where
    # nobody is watching. Best-effort: a read-only mount (the smoketest's) just skips.
    for m in engines.models_for(engine, models):
        static_args = tuple(str(a) for a in cast("Sequence[str]", m.get("extra_server_args") or ()))
        if m.get("pins_slots") is False:
            continue  # no slot files on an engine without slot save/restore (Gufo)
        if (
            m.get("kv_slot_restorable")
            or slot_roles.pool_shape(m) is not None
            or not m.get("recurrent")
            or _is_mtp_speculative(
                static_args + tuple((extra_args or {}).get(str(m.get("id")), ()))
            )
        ):
            with contextlib.suppress(OSError):
                os.makedirs(os.path.join(root, KVSLOT_DIR, str(m.get("id"))), exist_ok=True)
    # Compare CONTENT, not mtime: the caller re-stamps on every settings PUT and the common
    # case is that nothing about the served commands changed. A read failure (absent file,
    # first boot) falls through to the write, which is the safe direction.
    with contextlib.suppress(OSError):
        if pathlib.Path(path).read_text() == text:
            return path
    # Per-process temp name: the api and the deploy CLI (a separate process in the same
    # container) both write here, and two writers sharing one temp path could rename the
    # other's half-written file into place.
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        # A failed write (disk full, permissions) must not leave a stray temp file beside the
        # config for every later attempt to trip over.
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    return path


def launch_line(
    root: str, served_model: str, engine: engines.Engine = engines.STANDARD
) -> str | None:
    """The exact cmd llama-swap executes for one served model, read back out of the rendered
    config — the same source `served_shape_from_config` trusts, for the same reason: it cannot
    disagree with what the server actually runs. `jbrain.llm.kv_prefix` fingerprints THIS
    string, so anything that could invalidate a saved KV-slot file (a window or slot change,
    new extra args, a new build's flag set) moves the fingerprint with it. Best-effort:
    an absent or unparseable config returns None and callers skip disk save/restore.

    Reads `engine`'s config: a model of the engine that is not running has no launch line."""
    path = engines.config_path(root, engine)
    try:
        with open(path) as handle:
            parsed = yaml.safe_load(handle)
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(parsed, dict):
        return None
    spec = (parsed.get("models") or {}).get(served_model)
    cmd = spec.get("cmd") if isinstance(spec, dict) else None
    if isinstance(cmd, list):
        cmd = " ".join(str(token) for token in cmd)
    return cmd if isinstance(cmd, str) and cmd.strip() else None


def served_shape_from_config(
    root: str, engine: engines.Engine = engines.STANDARD
) -> dict[str, tuple[int, int]]:
    """The `(window, slots)` each model is ACTUALLY served at, read back out of the
    llama-swap.yaml we already wrote. Keyed by served model name.

    This exists so a caller with no database can still size a load correctly. The
    smoketest is the one that matters: it runs under `docker compose run --rm --no-deps`
    during an update, so it cannot read the operator's `-c` override out of the settings
    table, and it therefore projected the CATALOG window while llama-swap served the
    operator's. On 2026-08-19 that made a routine load look like a runaway:

        window used to project   projected   ceiling   observed   verdict
        32768  (catalog)              1.57      3.57       3.78   ABORT
        262144 (actually served)      2.45      4.45       3.78   pass

    Same model, same build, same memory — and the abort rolled llama.cpp back to its
    pinned base. The config file is the right source precisely because it is what
    llama-swap executes; it needs no DB, and it cannot disagree with the served command
    the way a re-derivation from the catalog can.

    `-c` is total KV cells across all slots (llama-server divides it evenly by `-np`), so
    the per-slot window this returns is `-c // -np`, matching what the router reports to
    the meter. Best-effort: an unreadable or unparseable config returns an empty map and
    the caller falls back to catalog defaults, which is the prior behavior. Reads `engine`'s
    config file."""
    shapes: dict[str, tuple[int, int]] = {}
    for name, flags in _served_commands(root, engine).items():
        if "--shared-state-tokens" in flags:
            # Gufo: every session may grow to `--context` inside the shared cap.
            context = _int_flag(flags, "--context")
            if context is not None and context > 0:
                shapes[str(name)] = (context, max(1, _int_flag(flags, "--sessions") or 1))
            continue
        cells = _int_flag(flags, "-c")
        if cells is None or cells <= 0:
            continue
        slots = _int_flag(flags, "-np") or 1
        slots = max(1, slots)
        if "--kv-unified" in flags:
            # Any one slot may grow to the whole pool, capped by what the model was trained on
            # — the per-sequence window llama-server itself reports on /props. A unified model
            # outside the catalog has no known training length, so the pool is its bound.
            pool = local_catalog.pool_of(str(name))
            ctx_train = pool.ctx_train if pool is not None else cells
            shapes[str(name)] = (min(cells, ctx_train), slots)
            continue
        shapes[str(name)] = (max(1, cells // slots), slots)
    return shapes


def served_pool_cells_from_config(
    root: str, engine: engines.Engine = engines.STANDARD
) -> dict[str, int]:
    """The `-c` of every `--kv-unified` (pooled) model in `engine`'s rendered config (Gufo's
    `--shared-state-tokens`), keyed by
    served name — the pool size actually served, which `served_shape_from_config` cannot carry
    because a pooled model's per-sequence window is capped at its training length. For a
    caller with no database (the update smoketest) to size a pooled load at the pool the
    operator chose rather than the catalog default. Best-effort: unreadable -> empty."""
    cells: dict[str, int] = {}
    for name, flags in _served_commands(root, engine).items():
        shared = _int_flag(flags, "--shared-state-tokens")
        if shared is not None and shared > 0:
            cells[name] = shared
            continue
        c = _int_flag(flags, "-c")
        if "--kv-unified" in flags and c is not None and c > 0:
            cells[name] = c
    return cells


def served_kv_types_from_config(root: str, engine: engines.Engine) -> dict[str, str]:
    """The `--kv-type` each model in `engine`'s rendered config is served with, keyed by served
    name — for a caller with no database (the update smoketest) to price the pool at the type
    actually served rather than the catalog default, which at f16 is ~20 GiB light on Gufo's
    2M pool. Best-effort: unreadable -> empty."""
    out: dict[str, str] = {}
    for name, flags in _served_commands(root, engine).items():
        if "--kv-type" in flags and flags.index("--kv-type") + 1 < len(flags):
            out[name] = flags[flags.index("--kv-type") + 1]
    return out


def served_cache_ram_from_config(root: str, engine: engines.Engine) -> dict[str, int]:
    """The RAM prompt cache (whole GiB, 0 for `off`) each model in `engine`'s rendered config is
    served with, keyed by served name: `served_kv_types_from_config`'s reason, for the booking."""
    out: dict[str, int] = {}
    for name, flags in _served_commands(root, engine).items():
        if "--cache-ram-bytes" not in flags[:-1]:
            continue
        value = flags[flags.index("--cache-ram-bytes") + 1]
        if value == "off":
            out[name] = 0
        elif value.isdigit():
            out[name] = int(value) // _GIB
    return out


def _served_commands(root: str, engine: engines.Engine) -> dict[str, list[str]]:
    """Each served model's command tokens from `engine`'s rendered config; empty on any read
    or parse failure."""
    out: dict[str, list[str]] = {}
    try:
        with open(engines.config_path(root, engine)) as handle:
            parsed = yaml.safe_load(handle)
    except (OSError, yaml.YAMLError):
        return out
    if not isinstance(parsed, dict):
        return out
    for name, spec in (parsed.get("models") or {}).items():
        cmd = spec.get("cmd") if isinstance(spec, dict) else None
        if isinstance(cmd, str):
            cmd = cmd.split()
        if isinstance(cmd, list):
            out[str(name)] = [str(token) for token in cmd]
    return out


def _int_flag(tokens: list[str], flag: str) -> int | None:
    try:
        return int(tokens[tokens.index(flag) + 1])
    except (ValueError, IndexError):
        return None


class OverridesUnavailable(RuntimeError):
    """The saved per-model overrides could not be read, so a render here would be WRONG.

    Worth its own type because the only safe response is to write nothing, and that is the
    opposite of what this used to do. It returned empty maps on any failure and wrote the
    catalog defaults, on the stated grounds that "the boot reconcile will correct it" — and
    `_saved_overrides` itself documents why that does not hold: `up -d` does not restart the
    api on a model-only sync, so the backstop may never fire. The two halves of the bug were
    in adjacent comments.

    What it costs is not just a wrong window. The config is written by two processes — this
    CLI and the api's load-time re-stamp — and llama-swap runs with `--watch-config`, whose
    reload calls `old.Shutdown()` and kills EVERY running llama-server. So a config written
    without the overrides is a config the api will rewrite on the very next load, and that
    rewrite takes the whole resident set with it: 59 GB of pinned gpt-oss-120b evicted because
    a settings read blinked during a model download. Nothing reports it, because the kill
    happens inside llama-swap.

    `docker compose run --no-deps` is what makes this reachable rather than theoretical — the
    one-off container this runs in is started with no guarantee the database is up."""


def _saved_overrides() -> tuple[
    dict[str, int], dict[str, int], dict[str, list[str]], dict[str, int]
]:
    """The operator's SAVED per-model context-window, `-np` slot, extra-flag and image-floor
    overrides from the settings store (owner-scoped), so the DEPLOY re-stamp preserves them —
    the settings API caller already passes overrides, and now the deploy caller does too.

    The image floor was missing from this tuple, so every Ops → Update reverted it to the catalog
    value — the exact failure this function was written to stop, reproduced for the override kind
    added after it. Load every kind here or the next one inherits the bug again.

    Without this the deploy regenerates the config from base catalog defaults on every update, so a
    raised window (e.g. qwen3.8-27b-q4 lifted to 128k) silently drops back to its 32k catalog `-c`
    while the meter still reports the saved 128k — the model then overflows its real window at a
    displayed ~25%. `up -d` doesn't restart the api on a model-only sync, so the boot reconcile
    (the backstop) may not fire; applying the overrides here fixes the config at write time.

    Best-effort: a DB hiccup returns empty maps (catalog defaults, the prior behavior) rather than
    failing config generation and wedging the gateway."""
    try:
        import asyncio

        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        from jbrain.config import get_settings
        from jbrain.queue import SYSTEM_CTX
        from jbrain.settings_store import SqlSettingsStore

        async def _load() -> tuple[
            dict[str, int], dict[str, int], dict[str, list[str]], dict[str, int]
        ]:
            engine = create_async_engine(get_settings().database_url)
            try:
                store = SqlSettingsStore(async_sessionmaker(engine, expire_on_commit=False))
                # Sets this process's Flash-model selection too, so the render below names
                # the model the engine serves (`render`'s default) — the deploy re-stamp would
                # otherwise put Flash-Next back under a box serving Qwen4. And the K/V types,
                # and RAM cache sizes, which Gufo's command carries (`--kv-type`,
                # `--cache-ram-bytes`).
                local_catalog.set_flash_selection(await store.llm_local_flash_model(SYSTEM_CTX))
                local_catalog.set_gufo_selection(await store.llm_local_gufo_model(SYSTEM_CTX))
                local_catalog.set_kv_type_selection(await store.llm_local_kv_types(SYSTEM_CTX))
                local_catalog.set_cache_ram_selection(await store.llm_local_cache_ram(SYSTEM_CTX))
                return (
                    await store.llm_local_context_windows(SYSTEM_CTX),
                    await store.llm_local_parallel_slots(SYSTEM_CTX),
                    await store.llm_local_extra_args(SYSTEM_CTX),
                    await store.llm_local_image_min_tokens(SYSTEM_CTX),
                )
            finally:
                await engine.dispose()

        return asyncio.run(_load())
    except Exception as exc:  # noqa: BLE001 — the caller decides; see OverridesUnavailable
        raise OverridesUnavailable(str(exc)) from exc


def _main(argv: list[str]) -> int:
    """CLI for the deploy re-stamp (`deploy/local-models-sync.sh`) and scripts/local-llm-setup.sh:
    `... <models_dir>` reads the MANIFEST env (catalog JSON) and writes the config, applying the
    operator's saved context-window / slot overrides so an update never resets a raised `-c`.

    `--check <models_dir>` instead PRINTS the ids whose required weights are incomplete (one per
    line, empty when all resolve) and exits 0 — the provisioning scripts' download filter. It
    reads the same globs the write path will, so a model that needs a NEWLY-required file is
    re-downloaded rather than passing a `*.gguf` presence check and failing the re-stamp.

    `--engine <standard|flash-next|gufo>` picks which engine's file is written (default standard,
    so the long-standing no-flag call keeps writing `llama-swap.yaml` with standard models
    only). The deploy sync calls it once per engine it provisions."""
    engine: engines.Engine = engines.STANDARD
    if "--engine" in argv:
        at = argv.index("--engine")
        if at + 1 >= len(argv) or argv[at + 1] not in engines.ENGINES:
            print(f"--engine takes one of {', '.join(engines.ENGINES)}", file=sys.stderr)
            return 2
        engine = engines.parse(argv[at + 1])
        argv = argv[:at] + argv[at + 2 :]
    if argv[:1] == ["--check"]:
        if len(argv) != 2:
            print("usage: ... --check <models_dir>", file=sys.stderr)
            return 2
        for model_id in unresolved_ids(argv[1], json.loads(os.environ["MANIFEST"])):
            print(model_id)
        return 0
    if len(argv) != 1:
        print(
            "usage: python -m jbrain.llm.llama_swap_config [--engine E] [--check] <models_dir>",
            file=sys.stderr,
        )
        return 2
    root = argv[0]
    models = json.loads(os.environ["MANIFEST"])
    path = engines.config_path(root, engine)
    try:
        windows, slots, extra, floors = _saved_overrides()
    except OverridesUnavailable as exc:
        # REFUSE TO WRITE over a config that is already correct. Leaving the existing file
        # alone costs nothing — it was written with the overrides applied and llama-swap is
        # already serving it — while replacing it with catalog defaults costs the operator
        # their settings AND the whole resident set on the next load (see OverridesUnavailable).
        if os.path.exists(path):
            print(
                f"[llama-swap] could not load saved window/slot/flag/image-floor overrides "
                f"({exc}); LEAVING {path} as it is rather than re-stamping it without them — "
                "overwriting would drop the overrides and the api's next load would re-stamp "
                "them back, and that reload kills every resident model",
                file=sys.stderr,
            )
            # 0, not a failure: this runs under `set -eu` inside the sync, and a settings-read
            # blink must not abort a download the owner started from the PWA half way through.
            return 0
        # No config at all is the one case where catalog defaults beat the alternative: the
        # gateway cannot start without one, and a first install has no overrides to lose.
        print(
            f"[llama-swap] could not load saved window/slot/flag/image-floor overrides ({exc}); "
            f"no {path} exists yet, so writing catalog defaults to give the gateway something "
            "to serve — re-run this once the settings store is reachable",
            file=sys.stderr,
        )
        windows, slots, extra, floors = {}, {}, {}, {}
    rejected: dict[str, str] = {}
    try:
        path = write(
            root,
            models,
            windows=windows,
            slots=slots,
            extra_args=extra,
            image_min_tokens=floors,
            engine=engine,
            rejected=rejected,
        )
    except UnsafeArgument as exc:
        # Same contract as OverridesUnavailable: leave the config that is serving and exit 0,
        # because this runs under `set -eu` in the model sync and a non-zero exit would skip
        # every step after it. Operator flags no longer reach here (they are dropped per model
        # above); what does is a catalog or generated token, i.e. a code bug, not a setting.
        print(
            f"[llama-swap] refusing to render {path} ({exc}); LEAVING the existing file as it is",
            file=sys.stderr,
        )
        return 0
    for reason in rejected.values():
        print(f"[llama-swap] {reason}", file=sys.stderr)
    served = engines.models_for(engine, models)
    applied = sum(
        1
        for m in served
        if str(m["id"]) in windows
        or str(m["id"]) in slots
        or str(m["id"]) in extra
        or str(m["id"]) in floors
    )
    print(
        f"wrote {path}: {len(served)} model(s), {applied} with a saved override; "
        "the app evicts to make room per load"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
