"""Generate the Gufo engine's llama-swap config (llama-swap.gufo.yaml).

The single source of truth for the per-model `gufo serve` command — crucially the context and
the shared pool size, which must equal what the router reports to the PWA's context meter
(jbrain.llm.router.context_window). Two callers share it so the two never drift:

  - scripts/local-llm-setup.sh + the deploy re-stamp (deploy/local-models-sync.sh),
    via `python -m jbrain.llm.llama_swap_config --engine gufo <models_dir>` reading the
    MANIFEST env. Its `_main` also loads the operator's SAVED per-model window/slot overrides
    from the settings store (`_saved_overrides`) and applies them, so an update never resets a
    chosen pool size back to the catalog default;
  - the settings API, at runtime, to re-stamp after the operator edits a model's pool, K/V
    type, RAM cache or launch flags — written atomically into the mounted models dir, which
    llama-swap (run with `--watch-config`) hot-reloads. A change takes effect on the model's
    next (re)load, so the API unloads a resident model after rewriting.

The file names ONE model, the one the engine serves (`local_catalog.served_gufo_model`): the
engine holds one at a time and every local call is remapped to it. Each manifest entry is a
catalog dict (jbrain.llm.local_catalog.LocalModel asdict).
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
# share a port. 127.0.0.1: llama-swap and the engine share the container.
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
    return list(_gufo_files(m).values())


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
                f"{bad!r} cannot appear in a launch argument (whitespace, control "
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
                "control characters, quotes and '#' cannot appear in a launch argument"
            )


def _drop_operator_overridden(args: Sequence[str], operator_args: Sequence[str]) -> list[str]:
    """Strip from a base command every flag the operator has also set (and its value), so the
    operator's copy appended afterwards is the ONLY occurrence. Also applied to a catalog
    entry's own `extra_server_args` against the shared command, for the same invariant one
    layer down: a command line carrying the same flag twice is unreadable as a record of what
    is actually served, on a box whose only window into the engine is that string (#1152).

    A value is a following token that does not start with `-`, matching how the settings API
    validates these args."""
    overridden = {a for a in operator_args if a.startswith("-")}
    out: list[str] = []
    skip_value = False
    for token in args:
        if token in overridden:
            skip_value = True
            continue
        if skip_value:
            # Consume the dropped flag's value, but never swallow the next flag: a boolean
            # flag has no value to eat.
            skip_value = False
            if not token.startswith("-"):
                continue
        out.append(token)
    return out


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
    engine: engines.Engine = engines.GUFO,
    rejected: dict[str, str] | None = None,
    gufo_model: str | None = None,
    gufo_build: engines.GufoBuild | None = None,
    kv_types: Mapping[str, str] | None = None,
) -> str:
    """The full llama-swap config text for `models` (catalog manifest dicts). `root` is the
    host path to the weights (globbed to resolve filenames); `windows` maps catalog id -> pool
    size override and `slots` catalog id -> session count (absent = the catalog's pool).
    `extra_args` maps catalog id -> EXTRA `gufo serve` flags, appended after the model's catalog
    `extra_server_args`: the operator's remote escape hatch for trying a launch flag on a live
    box with no terminal (CLAUDE.md #10), allowlisted by the API because a bad one stops the
    engine booting.

    Only the engine's own serving entries are rendered (engine.models_for), and of those the one
    it serves (`gufo_model`, else this process's selection) when installed, else the first
    installed. A model whose stored operator flags fail validation is rendered WITHOUT them
    (catalog flags only) rather than failing the whole file, its reason added to `rejected`
    (catalog id -> reason) when the caller passes a dict to collect them. `gufo_build` (this
    process's selection when None) names the program launched, unless the image lacks it
    (`engines.served_gufo_build`). `kv_types` (catalog id
    -> K/V cache type) defaults to this process's selection (`local_catalog.kv_type`)."""
    return _render_gufo(
        _gufo_roster(engines.models_for(engine, models), gufo_model),
        root,
        windows=windows or {},
        slots=slots or {},
        extra_args=extra_args or {},
        rejected=rejected,
        build=engines.served_gufo_build(root, gufo_build or local_catalog.gufo_build()),
        kv_types=kv_types,
    )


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
# Requests let through at once, by llama-swap and by Gufo's HTTP server. Unset, llama-swap
# answers 429 past 10 (measured 2026-12-23) and Gufo 503 past 16 connections, status reads
# included in both, so a fourteen-session engine never filled. At 64 the limit that applies is
# the scheduler's own: its sessions plus the queue (`--max-pending`, 16 by default).
_GUFO_MAX_REQUESTS = 64


# Gufo's disk prompt cache, on the `gufo_cache` volume beside its weight-digest cache: the one
# writable, gufo-owned place in its read-only container (deploy/docker-compose.yml).
GUFO_PROMPT_CACHE_DIR = "/home/gufo/.cache/prompt"
# The next build keeps its own, so neither engine reads (or evicts) the other's checkpoints.
GUFO_NEXT_PROMPT_CACHE_DIR = "/home/gufo/.cache/prompt-next"


def _render_gufo(
    models: Sequence[Mapping[str, object]],
    root: str,
    *,
    windows: Mapping[str, int],
    slots: Mapping[str, int],
    extra_args: Mapping[str, Sequence[str]],
    rejected: dict[str, str] | None,
    build: engines.GufoBuild,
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
    prompt_cache = GUFO_NEXT_PROMPT_CACHE_DIR if build == "next" else GUFO_PROMPT_CACHE_DIR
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
        cmd = [engines.GUFO_BINARY[build], "serve", "--host", "127.0.0.1", "--port", str(port)]
        cmd += ["--max-connections", str(_GUFO_MAX_REQUESTS)]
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
            # Starting prompts only: every request says `cache_persist: false`, and only a chat's
            # turn and its prime add patch 0014's `cache_persist_prefix` (`gufo_cache.apply`), so
            # no conversation's turns land here.
            # One directory per model, since one Gufo server owns a directory and refuses one
            # another server's checkpoints are in.
            cmd += ["--cache-disk", f"{prompt_cache}/{model_id}"]
            cmd += ["--cache-disk-bytes", str(int(cache_disk * _GIB))]
            # Gufo's read-only listing of what it holds, so the owner's screens can show the
            # disk tier (`llm/gufo_disk.py`). It names no prompt text, and the engine sits on the
            # internal network only, as its completions do.
            cmd += ["--cache-events"]
        cmd = _drop_operator_overridden(cmd, catalog_args)
        cmd += catalog_args
        cmd = _drop_operator_overridden(cmd, operator_args)
        cmd += operator_args
        _refuse_unsafe(model_id, [*cmd, str(m["served_model"])])
        lines.append(f"  {m['served_model']}:")
        lines.append(f"    proxy: http://127.0.0.1:{port}")
        lines.append("    checkEndpoint: /ready")
        lines.append(f"    concurrencyLimit: {_GUFO_MAX_REQUESTS}")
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
    engine: engines.Engine = engines.GUFO,
    rejected: dict[str, str] | None = None,
    gufo_model: str | None = None,
    gufo_build: engines.GufoBuild | None = None,
    kv_types: Mapping[str, str] | None = None,
) -> str:
    """Render and atomically write `engine`'s config (engine.CONFIG_FILE) — temp + rename so
    llama-swap's --watch-config never sees a half-written file. Returns the path.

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
        -> every running engine process dies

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
        engine=engine,
        rejected=rejected,
        gufo_model=gufo_model,
        gufo_build=gufo_build,
        kv_types=kv_types,
    )
    path = engines.config_path(root, engine)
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


def served_shape_from_config(
    root: str, engine: engines.Engine = engines.GUFO
) -> dict[str, tuple[int, int]]:
    """The `(window, sessions)` each model is ACTUALLY served at, read back out of the config
    we already wrote. Keyed by served model name.

    So a caller with no database can still size a load correctly: the update smoketest runs
    under `docker compose run --rm --no-deps`, cannot read the operator's overrides out of the
    settings table, and projecting the catalog window instead once made a routine load look
    like a runaway and rolled the engine back (2026-08-19). The config is the right source
    precisely because it is what llama-swap executes. Every session may grow to `--context`
    inside the shared cap. Best-effort: unreadable -> empty, and the caller falls back to
    catalog defaults."""
    shapes: dict[str, tuple[int, int]] = {}
    for name, flags in _served_commands(root, engine).items():
        context = _int_flag(flags, "--context")
        if context is not None and context > 0:
            shapes[str(name)] = (context, max(1, _int_flag(flags, "--sessions") or 1))
    return shapes


def served_pool_cells_from_config(
    root: str, engine: engines.Engine = engines.GUFO
) -> dict[str, int]:
    """The shared pool (`--shared-state-tokens`) of every model in `engine`'s rendered config,
    keyed by served name — the pool size actually served, which `served_shape_from_config`
    cannot carry because a session's window is capped at its training length. For a caller
    with no database (the update smoketest) to size the load at the pool the operator chose
    rather than the catalog default. Best-effort: unreadable -> empty."""
    cells: dict[str, int] = {}
    for name, flags in _served_commands(root, engine).items():
        shared = _int_flag(flags, "--shared-state-tokens")
        if shared is not None and shared > 0:
            cells[name] = shared
    return cells


def served_gufo_build_from_config(root: str) -> engines.GufoBuild | None:
    """The Gufo build the rendered config launches, or None when it names no model."""
    for tokens in _served_commands(root, engines.GUFO).values():
        for build, binary in engines.GUFO_BINARY.items():
            if tokens[:1] == [binary]:
                return build
    return None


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
    reload calls `old.Shutdown()` and kills EVERY running engine. So a config written
    without the overrides is a config the api will rewrite on the very next load, and that
    rewrite takes the whole resident set with it: 59 GB of pinned gpt-oss-120b evicted because
    a settings read blinked during a model download. Nothing reports it, because the kill
    happens inside llama-swap.

    `docker compose run --no-deps` is what makes this reachable rather than theoretical — the
    one-off container this runs in is started with no guarantee the database is up."""


def _saved_overrides() -> tuple[dict[str, int], dict[str, int], dict[str, list[str]]]:
    """The operator's SAVED per-model pool-size, session and extra-flag overrides from the
    settings store (owner-scoped), so the DEPLOY re-stamp preserves them — the settings API
    caller already passes overrides, and the deploy caller does too. Load every kind here, or
    the next one added inherits the bug of an update reverting it to the catalog value.

    Without this the deploy regenerates the config from catalog defaults on every update, so a
    raised pool size or a saved flag silently reverts while the settings still report it. `up -d`
    doesn't restart the api on a model-only sync, so the boot reconcile (the backstop) may not
    fire; applying the overrides here fixes the config at write time.

    Best-effort: a DB hiccup returns empty maps (catalog defaults, the prior behavior) rather than
    failing config generation and wedging the gateway."""
    try:
        import asyncio

        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        from jbrain.config import get_settings
        from jbrain.queue import SYSTEM_CTX
        from jbrain.settings_store import SqlSettingsStore

        async def _load() -> tuple[dict[str, int], dict[str, int], dict[str, list[str]]]:
            engine = create_async_engine(get_settings().database_url)
            try:
                store = SqlSettingsStore(async_sessionmaker(engine, expire_on_commit=False))
                # Sets this process's model selection too, so the render below names the model
                # the engine serves (`render`'s default) — the deploy re-stamp would otherwise
                # put Qwen4 back under a box serving Flash-Next. And the K/V types and RAM
                # cache sizes, which Gufo's command carries (`--kv-type`, `--cache-ram-bytes`).
                local_catalog.set_gufo_selection(await store.llm_local_gufo_model(SYSTEM_CTX))
                local_catalog.set_gufo_build(await store.llm_local_gufo_build(SYSTEM_CTX))
                local_catalog.set_kv_type_selection(await store.llm_local_kv_types(SYSTEM_CTX))
                local_catalog.set_cache_ram_selection(await store.llm_local_cache_ram(SYSTEM_CTX))
                return (
                    await store.llm_local_context_windows(SYSTEM_CTX),
                    await store.llm_local_parallel_slots(SYSTEM_CTX),
                    await store.llm_local_extra_args(SYSTEM_CTX),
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

    `--engine gufo` names the engine whose file is written; Gufo is the only one, so the flag is
    optional and is kept for the deploy sync that passes it."""
    engine: engines.Engine = engines.GUFO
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
        windows, slots, extra = _saved_overrides()
    except OverridesUnavailable as exc:
        # REFUSE TO WRITE over a config that is already correct. Leaving the existing file
        # alone costs nothing — it was written with the overrides applied and llama-swap is
        # already serving it — while replacing it with catalog defaults costs the operator
        # their settings AND the whole resident set on the next load (see OverridesUnavailable).
        if os.path.exists(path):
            print(
                f"[llama-swap] could not load saved window/slot/flag overrides "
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
            f"[llama-swap] could not load saved window/slot/flag overrides ({exc}); "
            f"no {path} exists yet, so writing catalog defaults to give the gateway something "
            "to serve — re-run this once the settings store is reachable",
            file=sys.stderr,
        )
        windows, slots, extra = {}, {}, {}
    rejected: dict[str, str] = {}
    try:
        path = write(
            root,
            models,
            windows=windows,
            slots=slots,
            extra_args=extra,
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
        if str(m["id"]) in windows or str(m["id"]) in slots or str(m["id"]) in extra
    )
    print(
        f"wrote {path}: {len(served)} model(s), {applied} with a saved override; "
        "the app evicts to make room per load"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
