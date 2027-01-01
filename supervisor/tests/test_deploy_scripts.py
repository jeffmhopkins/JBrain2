"""Deploy scripts reachable from a one-shot must be POSIX sh.

The export/import/reset/update one-shots run in the bash-less docker:cli
(Alpine) container (gateway.UPDATER_IMAGE). A script with a
`#!/usr/bin/env bash` shebang dies there with "env: can't execute 'bash'" —
exactly how the reset safety-backup failed when backup.sh was still bash. So
every script the one-shots invoke (the *-inner.sh entrypoints and backup.sh,
which import/reset call by path) must declare `#!/bin/sh` and parse under a
POSIX shell. Host-only scripts (restore.sh, install.sh) may stay bash.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"

# Reachable from a one-shot container: the entrypoints sh-exec'd by the
# gateway, plus backup.sh which import-inner/reset-inner call as ./backup.sh.
ONESHOT_SCRIPTS = [
    "export-inner.sh",
    "import-inner.sh",
    "reset-inner.sh",
    "update-inner.sh",
    # `rebuild` applies code already on the box and `refresh` pulls main first — both
    # run in the same bash-less docker:cli one-shot as the update.
    "rebuild-inner.sh",
    "refresh-inner.sh",
    "backup.sh",
    # Reached from update-inner.sh: the local-model provisioning sync and the
    # weight downloader it calls both run in the bash-less updater, so both must
    # parse under POSIX sh.
    "local-models-sync.sh",
    "download-local-weights.sh",
    # The (destructive) weight pruner the sync calls for uninstalled models — also
    # runs in the bash-less updater, so it gets the POSIX-shebang + sh -n checks.
    "prune-local-weights.sh",
    # Sourced by update-inner.sh and local-models-sync.sh (the one-engine helpers), so
    # it runs in the same bash-less updater.
    "local-engine.sh",
    # The privileged host helpers, sourced by update-inner.sh and coder-runtime.sh.
    "host-helpers.sh",
    # The Coder runtime step (gVisor, its slice and INPUT rule, the coder image), which
    # update-inner.sh runs by path on every update.
    "coder-runtime.sh",
    # The self-recovery step (reboot on panic or lockup, the hardware watchdog), which
    # update-inner.sh runs by path on every update.
    "recovery-watchdog.sh",
    # The image-weight sync, run by update-inner.sh and the image-provision one-shot.
    "image-models-sync.sh",
    # YuE2's music service step, run after that sync by the same two callers.
    "gufo-music-service.sh",
    # Read-aloud's Qwen3-TTS service step, run after it by the same two callers.
    "gufo-tts-service.sh",
]


@pytest.mark.parametrize("name", ONESHOT_SCRIPTS)
def test_oneshot_script_uses_posix_sh_shebang(name: str) -> None:
    first_line = (DEPLOY / name).read_text().splitlines()[0]
    assert first_line == "#!/bin/sh", (
        f"{name} is run inside the bash-less docker:cli one-shot; a bash "
        f"shebang fails with 'env: can't execute bash'. Got: {first_line!r}"
    )


@pytest.mark.skipif(shutil.which("sh") is None, reason="no POSIX sh available")
@pytest.mark.parametrize("name", ONESHOT_SCRIPTS)
def test_oneshot_script_parses_under_posix_sh(name: str) -> None:
    result = subprocess.run(
        ["sh", "-n", str(DEPLOY / name)],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, f"{name} is not POSIX sh:\n{result.stderr}"


# coder-egress's entrypoint and ACL command run under Debian's dash in the image
# (CODER_SESSIONS_PLAN.md §3 Egress), so they must be POSIX sh too.
CODER_EGRESS_SCRIPTS = ["coder-egress/entrypoint.sh", "coder-egress/coder-acl.sh"]


@pytest.mark.skipif(shutil.which("sh") is None, reason="no POSIX sh available")
@pytest.mark.parametrize("name", CODER_EGRESS_SCRIPTS)
def test_coder_egress_scripts_are_posix_sh(name: str) -> None:
    assert (DEPLOY / name).read_text().splitlines()[0] == "#!/bin/sh"
    result = subprocess.run(
        ["sh", "-n", str(DEPLOY / name)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, f"{name} is not POSIX sh:\n{result.stderr}"


# The deploy scripts that lay down host files for the stack. Each must copy the
# SearXNG settings host file the compose bind mount points at — without it the
# bind source is missing, Docker mounts an empty dir over /etc/searxng/settings.yml,
# SearXNG drops to its HTML-only defaults, and /search?format=json answers 403, so
# jerv reports web search as unavailable.
# `jbrain` is deliberately NOT here: its update case delegates to update-inner.sh
# rather than laying these down itself. Listing it would re-assert the duplication
# that let the two update paths drift apart — see
# test_the_host_cli_delegates_to_the_one_update_script.
DEPLOY_SCRIPTS_THAT_LAY_DOWN_FILES = ["install.sh", "update-inner.sh"]


@pytest.mark.parametrize("name", DEPLOY_SCRIPTS_THAT_LAY_DOWN_FILES)
def test_script_deploys_searxng_settings(name: str) -> None:
    text = (DEPLOY / name).read_text()
    assert "searxng/settings.yml" in text, (
        f"{name} must copy the SearXNG settings to the host bind path; a missing "
        f"file makes Docker mount an empty dir and SearXNG refuse the JSON API"
    )


@pytest.mark.parametrize("name", DEPLOY_SCRIPTS_THAT_LAY_DOWN_FILES)
def test_script_clears_stale_searxng_settings_path(name: str) -> None:
    # On a box already broken by the missing-file bug, the bind path is an empty
    # directory Docker created. `cp file dir/` would drop the file *inside* that
    # directory instead of replacing it, so the dir mount survives and SearXNG
    # still crash-loops. The path must be removed before the copy so the box heals.
    text = (DEPLOY / name).read_text()
    assert "rm -rf searxng/settings.yml" in text, (
        f"{name} must remove any stale searxng/settings.yml (a Docker-made "
        f"directory on an already-broken box) before copying the file in"
    )


@pytest.mark.parametrize("name", DEPLOY_SCRIPTS_THAT_LAY_DOWN_FILES)
def test_script_ensures_searxng_secret(name: str) -> None:
    # SearXNG refuses to start without a secret, so a stack that predates the
    # web-search service (no SEARXNG_SECRET in .env) must have one backfilled or
    # web search stays down. install.sh writes it for fresh .env files and
    # backfills existing ones; the update paths backfill when absent.
    text = (DEPLOY / name).read_text()
    assert "SEARXNG_SECRET" in text, f"{name} must ensure SEARXNG_SECRET is set"


# jcode is retired (CODER_SESSIONS_PLAN.md C5): no update path may build or start it
# again, and coder-runtime.sh is what clears what compose leaves behind.
def test_no_update_path_builds_or_starts_jcode() -> None:
    for name in ("update-inner.sh", "jbrain"):
        text = (DEPLOY / name).read_text()
        assert "--profile jcode" not in text and "JCODE_ENABLED" not in text, name
    compose = yaml.safe_load((DEPLOY / "docker-compose.yml").read_text())
    assert "jcode" not in compose["services"]
    assert "jcode_fenced" not in compose["networks"]
    assert "jcode_work" not in compose["volumes"]
    runtime = (DEPLOY / "coder-runtime.sh").read_text()
    run = runtime[runtime.index('if [ -z "${CODER_RUNTIME_SOURCED:-}" ]; then') :]
    # Before the runtime steps, which return early on a host without gVisor.
    assert run.index("jcode_retire") < run.index("coder_runtime_main")


def _jcode_retire(tmp_path: Path, marker: str | None, present: bool) -> str:
    state = tmp_path / "state"
    if marker is not None:
        state.mkdir()
        (state / "jcode-retired-at").write_text(marker)
    script = f"""
CODER_RUNTIME_SOURCED=1
CODER_STATE_DIR={state}
. {DEPLOY}/coder-runtime.sh
docker() {{
  echo "docker $*" >> {tmp_path}/calls
  case "$1 $2" in
    "volume inspect" | "image inspect") return {0 if present else 1} ;;
    "network inspect")
      [ -n "{"1" if present else ""}" ] && [ "$3" = jbrain_jcode_fenced ] ;;
  esac
}}
jcode_retire
"""
    out = subprocess.run(
        ["sh", "-c", script], cwd=tmp_path, capture_output=True, text=True, check=True
    )
    calls = tmp_path / "calls"
    return out.stdout + (calls.read_text() if calls.exists() else "")


def test_jcode_retire_keeps_the_volume_for_thirty_days(tmp_path: Path) -> None:
    out = _jcode_retire(tmp_path, None, present=True)
    # The first run dates the retirement and takes only what a revert rebuilds.
    assert (tmp_path / "state" / "jcode-retired-at").read_text().strip().isdigit()
    assert "docker network rm jbrain_jcode_fenced" in out
    assert "docker network rm jbrain_jcode\n" not in out
    assert "docker image rm jbrain2-jcode:local" in out
    assert "volume rm" not in out
    assert "kept 30 more day(s)" in out


def test_jcode_retire_removes_the_volume_after_thirty_days(tmp_path: Path) -> None:
    then = int(datetime.now(UTC).timestamp()) - 30 * 86400
    out = _jcode_retire(tmp_path, f"{then}\n", present=True)
    assert "docker volume rm jbrain_jcode_work" in out
    # The marker is never rewritten, so the clock cannot restart.
    assert (tmp_path / "state" / "jcode-retired-at").read_text() == f"{then}\n"


def test_jcode_retire_counts_down_inside_the_thirty_days(tmp_path: Path) -> None:
    then = int(datetime.now(UTC).timestamp()) - 12 * 86400
    out = _jcode_retire(tmp_path, f"{then}\n", present=True)
    assert "volume rm" not in out
    assert "kept 18 more day(s)" in out


# "08" is bad octal to the shell and a 20-digit number overflows it: each must read as
# unreadable, not abort the script.
@pytest.mark.parametrize(
    "marker", ["", "garbage\n", "08\n", "0\n", "99999999999999999999\n"]
)
def test_jcode_retire_keeps_the_volume_without_a_readable_date(
    tmp_path: Path, marker: str
) -> None:
    out = _jcode_retire(tmp_path, marker, present=True)
    assert "volume rm" not in out
    if marker == "":
        # An empty marker is rewritten with today, starting the 30 days now.
        assert "kept 30 more day(s)" in out
    else:
        assert "no readable retirement date" in out


# An epoch-era or future date is a bad clock or a corrupted file, never a reason to
# delete.
@pytest.mark.parametrize("offset_days", [None, 400])
def test_jcode_retire_keeps_the_volume_on_an_implausible_date(
    tmp_path: Path, offset_days: int | None
) -> None:
    now = int(datetime.now(UTC).timestamp())
    then = 86400 if offset_days is None else now + offset_days * 86400
    out = _jcode_retire(tmp_path, f"{then}\n", present=True)
    assert "volume rm" not in out
    assert "implausible" in out


def test_jcode_retire_is_quiet_once_everything_is_gone(tmp_path: Path) -> None:
    then = int(datetime.now(UTC).timestamp()) - 40 * 86400
    out = _jcode_retire(tmp_path, f"{then}\n", present=False)
    assert " rm " not in out


# The job launcher (jlaunch) is DEFAULT-ON (single-user box): a base-stack service, not
# profile-gated. Every path that provisions the stack must backfill its api<->jlaunch
# bearer (the fail-closed control server won't start without it), and NONE may hide it
# behind a JLAUNCH_ENABLED gate or a `--profile jlaunch`.
# Same: the host CLI delegates, so update-inner.sh carries this for both callers.
JLAUNCH_PROVISION_SCRIPTS = ["install.sh", "update-inner.sh"]


@pytest.mark.parametrize("name", JLAUNCH_PROVISION_SCRIPTS)
def test_provisions_jlaunch_token(name: str) -> None:
    text = (DEPLOY / name).read_text()
    assert "JLAUNCH_TOKEN" in text, (
        f"{name} must provision the api<->jlaunch bearer (jlaunch is default-on)"
    )


@pytest.mark.parametrize("name", JLAUNCH_PROVISION_SCRIPTS)
def test_jlaunch_is_not_profile_gated(name: str) -> None:
    text = (DEPLOY / name).read_text()
    assert "--profile jlaunch" not in text, (
        f"{name} must not profile-gate jlaunch — it's a default-on base-stack service"
    )
    assert "JLAUNCH_ENABLED=true" not in text, (
        f"{name} must not gate jlaunch on JLAUNCH_ENABLED — it's default-on"
    )


def test_compose_runs_jlaunch_by_default() -> None:
    # The service is in the base stack (no `profiles:` key), and the api default-wires
    # the in-network control server so /jlaunch + the Math tile are live out of the box.
    compose = (DEPLOY / "docker-compose.yml").read_text()
    assert "profiles: [jlaunch]" not in compose, (
        "the jlaunch service must not be profile-gated — it's default-on"
    )
    assert "JBRAIN_JLAUNCH_URL: ${JLAUNCH_URL:-http://jlaunch:9101}" in compose, (
        "the api must default-wire the jlaunch control server URL"
    )


def test_update_marks_worktree_safe_before_pull() -> None:
    # The pull runs as root inside the updater container against a bind-mounted
    # worktree owned by the host operator's UID; without a safe.directory entry
    # git aborts with "dubious ownership" and the PWA update fails. The guard
    # must precede the pull (a host-side config never reaches the container).
    lines = (DEPLOY / "update-inner.sh").read_text().splitlines()
    safe = next((i for i, ln in enumerate(lines) if "safe.directory" in ln), None)
    pull = next((i for i, ln in enumerate(lines) if "pull --ff-only" in ln), None)
    assert safe is not None, "update-inner.sh must mark the worktree safe.directory"
    assert pull is not None, "update-inner.sh must run the pull"
    assert safe < pull, "safe.directory must be set before the pull"


def test_update_drops_page_cache_before_restarting_the_engine() -> None:
    # The api's load guard counts page cache as used, and a build or pull leaves
    # tens of GB of it; nothing on an idle box reclaims it. Without a drop right
    # before the final engine start, a model needing ~88 GB was refused with 109 GB
    # really free (2026-10-04).
    lines = (DEPLOY / "update-inner.sh").read_text().splitlines()
    marker = 'local_engine_start "$_ready_final"'
    start = next((i for i, ln in enumerate(lines) if marker in ln), None)
    assert start is not None, "update-inner.sh must restart the engine"
    block = lines[max(0, start - 4) : start]
    assert any(ln.strip() == "drop_page_cache" for ln in block), (
        "drop_page_cache must run just before the final engine start"
    )


def test_update_frees_llm_gateway_memory_before_recreate() -> None:
    # The LLM gateway pins its resident model set (~91 GB) in unified memory and is
    # profile-gated, so the update's plain `up -d` never recreates it — it would sit
    # at full memory through the rebuild/migrate/recreate. On the Strix Halo box that
    # combined pressure drove a kernel reclaim livelock that hard-locked the host
    # (even keyboard/mouse), so the update must STOP the gateway before the churn and
    # restart it after the stack is up. Gated on hosting so a stock stack stays put.
    lines = (DEPLOY / "update-inner.sh").read_text().splitlines()
    text = "\n".join(lines)

    def idx(needle: str) -> int | None:
        return next((i for i, ln in enumerate(lines) if needle in ln), None)

    stop = idx("rm -sf gufo")
    build = idx("compose $TUNNEL_PROFILE $SDR_PROFILE build")
    up = idx("compose $TUNNEL_PROFILE $SDR_PROFILE up -d")
    assert "LOCAL_LLM_ENABLED=true" in text, (
        "the gateway stop/restart must be gated on LOCAL_LLM_ENABLED so a stock "
        "cloud stack (no local-llm) is never touched"
    )
    assert stop is not None, "update must stop the engine to free memory"
    assert build is not None and up is not None
    assert stop < build, "the gateway must be stopped before the rebuild/recreate"
    # An enabled engine must be running when the update finishes, started through
    # the helper (it starts nothing, and says so, when Gufo is not installed).
    restarts = [
        i for i, ln in enumerate(lines) if ln.strip().startswith("local_engine_start ")
    ]
    assert restarts, "update must restart the gateway"
    assert restarts[-1] > up, "the LAST engine start must follow the stack `up -d`"
    assert "local_engine_start" in lines[restarts[-1]], (
        "the final start must go through the engine-aware helper"
    )


def test_downloader_python_heredoc_delimiter_is_quoted() -> None:
    # download-local-weights.sh embeds a Python program as a heredoc inside a
    # single-quoted `bash -c '...'`. The heredoc delimiter MUST be quoted (<<'PY')
    # so the body is fed to Python verbatim. With an unquoted <<PY, the container's
    # bash command-substitutes any backtick in the body and expands $-expressions —
    # a backticked `hf download` in a comment actually ran the command and injected
    # its help text ("Download files from the Hub.") into the source, so Python died
    # with an IndentationError and the download silently never started.
    text = (DEPLOY / "download-local-weights.sh").read_text()
    # The quoted delimiter, escaped to survive the outer single-quoted bash -c string.
    quoted = "<<'\"'\"'PY'\"'\"'"
    assert quoted in text, "the Python heredoc delimiter must be quoted (<<'PY')"
    assert "<<PY" not in text, "a bare <<PY lets bash expand backticks/$ in the body"


def test_downloader_kills_a_stalled_transfer() -> None:
    # A silently hung connection (never errors, never returns) made the old blocking
    # `subprocess.check_call(args)` wait forever — the updater sat "running" with zero
    # bytes moving and a 120B pull never finished, needing a manual container kill. The
    # downloader must instead run hf under a stall watchdog that kills a transfer making
    # no progress and lets the existing progress-aware loop resume from the partials, so
    # a hung download self-heals on the next update with no operator action.
    text = (DEPLOY / "download-local-weights.sh").read_text()
    assert "subprocess.check_call(args)" not in text, (
        "the bare blocking check_call hangs forever on a stalled connection; the "
        "download must run under the stall watchdog instead"
    )
    assert "STALL_SECONDS" in text and "_run_until_stalled" in text, (
        "the downloader must bound a no-progress transfer with a stall watchdog"
    )
    # It must actually kill the hung process group (not just wait on it) to resume.
    assert "killpg" in text and "start_new_session=True" in text, (
        "the watchdog must kill the hf process group so a hung transfer can resume"
    )


def _logical_lines(text: str) -> list[str]:
    # Join backslash-continued shell lines into one logical command.
    out: list[str] = []
    buf = ""
    for raw in text.splitlines():
        line = raw.rstrip()
        if line.endswith("\\"):
            buf += line[:-1] + " "
        else:
            out.append(buf + line)
            buf = ""
    if buf:
        out.append(buf)
    return out


def test_config_write_runs_as_root() -> None:
    # The weights dir is bind-mounted root-owned (the sudo setup + the root download
    # container), but the api image runs as non-root appuser. The engine-config
    # write must run as root (--user 0) or it fails with PermissionError, which the
    # best-effort sync swallows — so the model downloads but never gets a gateway
    # config and never enables. Guard both the sync and the first-enable script.
    scripts = (
        DEPLOY / "local-models-sync.sh",
        DEPLOY.parent / "scripts" / "local-llm-setup.sh",
    )
    # Match the invocation, not a comment that merely mentions the module — and not the
    # `--check` PREFLIGHT, which only resolves globs to decide what still needs
    # downloading.
    # It writes nothing, so it correctly runs as the ordinary api user. This used to
    # take the
    # FIRST match, which silently became the preflight when that was added ahead of the
    # write
    # (PR #1141) — so the assertion moved off the line it exists to guard and started
    # failing
    # on a script that was, and is, correct.
    needle = "python -m jbrain.llm.llama_swap_config"
    for script in scripts:
        writes = [
            ln
            for ln in _logical_lines(script.read_text())
            if needle in ln and "--check" not in ln
        ]
        assert writes, f"{script.name}: no engine-config write invocation found"
        for cmd in writes:
            assert "--user 0" in cmd, (
                f"{script.name}: the engine-config write must run as root"
            )


def test_prune_script_guards_each_delete() -> None:
    # The ONE destructive `rm -rf` must sit behind all four hard guards (charset,
    # keep-set exclusion, realpath containment, directory type) and only ever name
    # the guarded $target_abs — never a raw, unvalidated catalog id.
    text = (DEPLOY / "prune-local-weights.sh").read_text()
    # Guard 1 — charset regex rejecting traversal/slashes/spaces.
    assert "[!a-z0-9._-]" in text, "prune must reject non-catalog-id charsets"
    # Guard 2 — keep-set exclusion (never delete a still-served model).
    assert "$KEEP" in text, "prune must exclude ids still in the final keep set"
    # Guard 3 — realpath containment against the models dir prefix.
    assert "realpath" in text and '"$dir_abs"/*' in text, (
        "prune must verify the resolved target stays under the models dir"
    )
    # The single rm -rf must reference the guarded variable, never a raw id, and
    # appear exactly once.
    rm_lines = [
        ln
        for ln in text.splitlines()
        if "rm -rf" in ln and not ln.lstrip().startswith("#")
    ]
    assert rm_lines == ['  rm -rf -- "$target_abs"'], (
        f"the destructive delete must be a single guarded rm; got: {rm_lines}"
    )


def test_sync_subtracts_the_remove_queue() -> None:
    # The sync must read the uninstall queue, subtract it from the union BEFORE the
    # manifest is built (so the removed model drops out of everything downstream),
    # and clear the queue at the end.
    lines = (DEPLOY / "local-models-sync.sh").read_text().splitlines()
    text = "\n".join(lines)
    assert "local-remove-ids" in text, "sync must read the uninstall queue"
    assert "local-remove-clear" in text, "sync must clear the uninstall queue"
    assert "prune-local-weights.sh" in text, "sync must invoke the guarded pruner"
    # The subtraction (grep -vxF on the remove ids) must precede the manifest build.
    subtract = next((i for i, ln in enumerate(lines) if "grep -vxF" in ln), None)
    manifest = next(
        (i for i, ln in enumerate(lines) if "jbrain.llm.local_catalog $ids" in ln), None
    )
    assert subtract is not None, "sync must subtract the remove set with grep -vxF"
    assert manifest is not None, "sync must build the manifest from $ids"
    assert subtract < manifest, "the remove subtraction must precede the manifest build"


def test_sync_applies_removals_when_the_roster_empties() -> None:
    # Regression: "uninstall every served model" leaves an empty post-subtraction
    # $ids, which is now a VALID terminal state — the removal must still be APPLIED
    # (LOCAL_MODELS=[], restart, prune, clear). A bare `[ -n "$ids" ] || exit 0`
    # would bail before any of that, wedging the uninstall forever. The early exit
    # must therefore also require an EMPTY remove queue, and the download/swap steps
    # (which `_manifest([])` would otherwise turn into a full-catalog pull) must be
    # gated on a non-empty $ids.
    text = (DEPLOY / "local-models-sync.sh").read_text()
    assert '[ -n "$ids" ] || { say "no models to sync"; exit 0; }' not in text, (
        "the unconditional empty-$ids exit drops queued removals — it must also "
        "require an empty remove queue"
    )
    assert '[ ! -s "$remove_file" ]' in text, (
        "the no-op early exit must also require the remove queue to be empty"
    )
    assert 'if [ -n "$ids" ]; then' in text, (
        "the download/llama-swap steps must be gated on a non-empty $ids so an "
        "empty roster does not re-pull the whole catalog via _manifest([])"
    )


def test_sync_sweeps_stale_cache_partials() -> None:
    # A killed/interrupted download leaves tens of GB of huggingface .cache/*.incomplete
    # staging in an otherwise-complete model dir, which nothing else reclaims. The sync
    # must sweep `<models>/*/.cache` from every model dir, guarded by a realpath
    # containment check so a symlinked-out cache is never followed.
    text = (DEPLOY / "local-models-sync.sh").read_text()
    assert "/.cache" in text and "clearing partials" in text, (
        "the sync must sweep stale huggingface .cache partials from each model dir"
    )
    assert "realpath" in text, "the .cache sweep must realpath-check containment"


def _sync_text() -> str:
    return (DEPLOY / "local-models-sync.sh").read_text()


def _prompt_cache_fn() -> str:
    text = _sync_text()
    start = text.index("retire_prompt_caches() {")
    return text[start : text.index("\n}\n", start)]


def test_sync_prunes_stale_prompt_caches_through_the_guarded_script() -> None:
    # Gufo keeps a disk-tier folder of up to 32 GiB per served model in its cache
    # volume, and nothing else removes one whose model is gone. The sync runs the same
    # guarded prune over every folder there, in a container that mounts only that
    # volume and the script, with no network, and never creates the volume when absent.
    fn = _prompt_cache_fn()
    assert 'docker volume inspect "$_vol"' in fn and "|| return 0" in fn
    assert "--network none" in fn and '-e KEEP="$ids"' in fn
    # The next build's caches follow the roster only while the image holds that build.
    assert '-e KEEP_NEXT="$_next_keep"' in fn
    assert '[ -f "$PWD/local-models/gufo-next.txt" ] && _next_keep="$ids"' in fn
    assert '-v "$_vol:/cache"' in fn
    assert "prune-local-weights.sh:/prune.sh:ro" in fn
    assert fn.count(" -v ") == 2, "only the cache volume and the script are mounted"


def test_the_prompt_cache_sweep_runs_on_the_no_change_sync_too() -> None:
    # A routine update takes the fast path, and a cache left by an earlier removal
    # must still go; the full path skips it when the catalog read failed, since
    # Gufo's config was then left serving whatever it served.
    text = _sync_text()
    fast = text[text.index("roster unchanged and weights present") :]
    fast = fast[: fast.index("exit 0")]
    assert "retire_prompt_caches" in fast
    assert 'case "$gufo_answer" in yes|no) retire_prompt_caches ;; esac' in text


def _run_prompt_cache_prune(
    prompt: Path, keep: str, keep_next: str = ""
) -> subprocess.CompletedProcess[str]:
    text = _sync_text()
    line = next(x for x in text.splitlines() if x.startswith("PROMPT_CACHE_PRUNE="))
    script = line.split("=", 1)[1].strip("'")
    script = script.replace("/cache/prompt", str(prompt)).replace(
        "/prune.sh", str(DEPLOY / "prune-local-weights.sh")
    )
    env = {
        "PATH": os.environ["PATH"],
        "KEEP": keep,
        "KEEP_NEXT": keep_next,
        "PRUNE_WHAT": "cache",
    }
    return subprocess.run(
        ["sh", "-c", script], env=env, capture_output=True, text=True, check=True
    )


@pytest.mark.skipif(shutil.which("sh") is None, reason="no POSIX sh available")
def test_the_prompt_cache_prune_keeps_only_the_kept_models(tmp_path: Path) -> None:
    # The container's own command, run here against a scratch folder: a cache whose
    # model is kept survives, one removed in an earlier run goes too, a link named
    # for nothing kept but pointing at a kept cache deletes nothing, and a missing
    # folder is not an error.
    prompt = tmp_path / "prompt"
    for name in ("kept-model", "gone-model", "older-gone"):
        (prompt / name).mkdir(parents=True)
        (prompt / name / "entry").write_text("x")
    (prompt / "sneaky").symlink_to(prompt / "kept-model")
    out = _run_prompt_cache_prune(prompt, "base kept-model")
    assert sorted(p.name for p in prompt.iterdir()) == ["kept-model", "sneaky"]
    assert (prompt / "kept-model" / "entry").exists()
    assert "pruning cache: gone-model" in out.stdout
    assert "skip (a link to another folder): sneaky" in out.stdout
    _run_prompt_cache_prune(tmp_path / "absent", "kept-model")


@pytest.mark.skipif(shutil.which("sh") is None, reason="no POSIX sh available")
def test_the_next_builds_prompt_caches_go_once_it_is_not_built(tmp_path: Path) -> None:
    # The next Gufo (GUFO_ENGINE_PLAN G8, G9) keeps its own disk tier beside the current
    # one's. While the image holds it, its caches follow the roster; once it does not,
    # the sync passes an empty keep set and every one goes, the current's untouched.
    prompt = tmp_path / "prompt"
    following = tmp_path / "prompt-next"
    for root in (prompt, following):
        for name in ("kept-model", "gone-model"):
            (root / name).mkdir(parents=True)
    _run_prompt_cache_prune(prompt, "kept-model", "kept-model")
    assert [p.name for p in following.iterdir()] == ["kept-model"]
    _run_prompt_cache_prune(prompt, "kept-model", "")
    assert list(following.iterdir()) == []
    assert [p.name for p in prompt.iterdir()] == ["kept-model"]


@pytest.mark.skipif(shutil.which("sh") is None, reason="no POSIX sh available")
def test_prune_deletes_only_guarded_targets(tmp_path: Path) -> None:
    # Behavioral coverage for the destructive deleter: run the real script against a
    # scratch models dir and assert each guard holds in practice — a removed id is
    # deleted, a kept id and a traversal/charset-violating id survive, and a symlink
    # escaping the models dir is never followed into a delete.
    models = tmp_path / "models"
    models.mkdir()
    (models / "removed").mkdir()
    (models / "kept").mkdir()
    (models / "also-kept").mkdir()

    # An escape target outside the models dir, reachable via a symlink inside it.
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "canary").write_text("do not delete me")
    (models / "escape").symlink_to(outside)

    script = DEPLOY / "prune-local-weights.sh"
    # removed: deletable; kept: in KEEP; ../escape & "bad id": charset; escape: a
    # symlink out of the dir (containment guard).
    argv = ["removed", "kept", "../escape", "bad id", "escape"]
    result = subprocess.run(
        ["sh", str(script), str(models), *argv],
        capture_output=True,
        text=True,
        env={"KEEP": "kept also-kept", "PATH": "/usr/bin:/bin"},
    )
    assert result.returncode == 0, result.stderr

    assert not (models / "removed").exists(), "a plain removed id must be deleted"
    assert (models / "kept").exists(), "an id still in KEEP must never be deleted"
    assert (models / "also-kept").exists(), "KEEP entries not on argv stay untouched"
    assert outside.exists() and (outside / "canary").exists(), (
        "a symlink escaping the models dir must not be followed into a delete"
    )


def test_update_persists_the_build_stamp_into_env() -> None:
    """Exporting alone scopes the revision stamp to one script's process, so any later
    compose build outside it bakes an image that reports its revision as "unknown" — the
    exact question /api/debug/version exists to answer."""
    text = (DEPLOY / "update-inner.sh").read_text()

    assert "JBRAIN_GIT_SHA=$JBRAIN_GIT_SHA" in text
    for key in ("JBRAIN_GIT_SHA", "JBRAIN_GIT_DESCRIBE", "JBRAIN_BUILD_TIME"):
        assert 'sed -i "s|^${_key}=.*|${_stamp}|" .env' in text or key in text
    # Rewrite-in-place, never append-a-duplicate: two lines for one key would leave the
    # winner decided by file ordering.
    assert 'grep -q "^${_key}=" .env' in text


def test_the_proxy_image_build_carries_the_revision_to_the_pwa() -> None:
    """The proxy image builds the PWA from frontend/ alone, with no .git and no git,
    so the bundle's App build stamp read "unknown" on every deployed phone. The
    revision has to come in as a build arg vite.config.ts reads."""
    dockerfile = (DEPLOY / "Dockerfile.proxy").read_text()
    stage = dockerfile[: dockerfile.index("npm run build")]
    assert "ARG JBRAIN_GIT_SHA" in stage, "the arg must be in scope before the build"

    compose = (DEPLOY / "docker-compose.yml").read_text()
    proxy = compose[compose.index("  proxy:") : compose.index("\n  api:")]
    assert "JBRAIN_GIT_SHA: ${JBRAIN_GIT_SHA:-unknown}" in proxy

    root = Path(__file__).resolve().parents[2]
    assert "JBRAIN_GIT_SHA" in (root / "frontend/vite.config.ts").read_text()


# --- one update, two callers -------------------------------------------------


def test_the_host_cli_delegates_to_the_one_update_script() -> None:
    """`jbrain update` must CALL update-inner.sh, not reimplement it.

    They were two copies and they drifted: the host one never rebuilt the gateway
    on the floating llama.cpp tag or smoke-tested it, the containerized one never
    re-applied the OOM hardening. So the PWA path did the memory-heavy work without
    the protection against exactly that, and hard-locked the box repeatedly. This
    test is what stops them diverging again."""
    text = (DEPLOY / "jbrain").read_text()
    case = text[text.index("  update)") : text.index("  enable-lan)")]

    assert "update-inner.sh" in case, "the host CLI must delegate to the shared script"
    assert "JBRAIN_HOST_UPDATE=1" in case, "host-only steps are gated on this flag"
    # No reimplementation: the moment this case grows its own build/migrate/recreate,
    # the
    # two paths have started drifting again.
    for step in ("docker compose build", "docker compose run", "docker compose up"):
        assert step not in case, f"host update must not reimplement `{step}`"


def test_host_only_steps_are_gated_not_duplicated() -> None:
    """The callers differ in CAPABILITY, not intent — mDNS and OOM hardening need
    systemd/sysctls/apt, which the updater container has no route to. They live in the
    shared script behind a flag, not a second copy."""
    text = (DEPLOY / "update-inner.sh").read_text()

    assert 'HOST_UPDATE="${JBRAIN_HOST_UPDATE:-}"' in text
    for host_only in ("lan-setup.sh", "oom-hardening.sh"):
        assert host_only in text, f"{host_only} must live in the shared script"
    assert text.count('[ -n "$HOST_UPDATE" ]') >= 2, "each host-only step must be gated"


def test_image_models_sync_runs_from_the_pwa_update_too() -> None:
    """The image-model sync is NOT host-only: it was, and a PWA update (the owner's
    only route, CLAUDE.md #10) then never pulled a new image model or pruned a retired
    one. It runs ungated, and it is the POSIX sync rather than the bash setup script,
    which the bash-less updater container cannot run."""
    text = (DEPLOY / "update-inner.sh").read_text()
    sync = text.index("src/deploy/image-models-sync.sh")
    block = text[text.rindex("\nif ", 0, sync) : sync]

    assert "HOST_UPDATE" not in block, "the image sync must run from the updater too"
    assert "comfyui-setup.sh" not in text, "the update must not call the bash setup"
    script = (DEPLOY / "image-models-sync.sh").read_text()
    assert script.startswith("#!/bin/sh"), "the updater container has no bash"
    host_side = script.split("docker run", 1)[0].splitlines()
    code = [ln for ln in host_side if not ln.lstrip().startswith("#")]
    assert not any("python3" in ln for ln in code), "the updater has no python3"


def test_image_models_sync_prunes_before_it_downloads() -> None:
    """Retiring a model is what frees the disk its replacement needs, so the prune must
    come first; and it walks every managed subdir, or a retired layout (the SDXL
    `checkpoints`) would never be reclaimed."""
    script = (DEPLOY / "image-models-sync.sh").read_text()

    assert script.index("os.remove(path)") < script.index('"hf", "download"')
    managed = script.split('MANAGED_SUBDIRS="', 1)[1].split('"', 1)[0].split()
    assert set(managed) == {
        "diffusion_models",
        "text_encoders",
        "vae",
        "loras",
        "checkpoints",
        "gufo",
    }, "keep in step with jbrain.image_gen.catalog.MODEL_SUBDIRS"
    assert 'NESTED_SUBDIR="gufo"' in script, "keep in step with catalog.NESTED_SUBDIR"


def test_image_models_sync_payload_holds_no_single_quote() -> None:
    """The sync's Python runs inside `sh -c '...'`: one apostrophe, even in a comment,
    ends the quoting early and the whole script stops parsing (a review finding)."""
    script = (DEPLOY / "image-models-sync.sh").read_text()
    body = script.split("sh -c '\n", 1)[1].rsplit("\n'", 1)[0]
    assert "'" not in body.replace("'\"'\"'PY'\"'\"'", "")


def _sync_payload(root: Path) -> str:
    """The python the sync runs in its container, pointed at a test dir."""
    script = (DEPLOY / "image-models-sync.sh").read_text()
    start = script.index("PY'\"'\"'\n") + len("PY'\"'\"'\n")
    body = script[start : script.rindex("\nPY\n")]
    return body.replace('root = "/models"', f"root = {str(root)!r}")


def _run_sync(
    root: Path,
    full: object,
    selected: object,
    *,
    auto: bool = False,
    remove: bool = False,
) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "FULL": json.dumps(full),
        "SELECTED": json.dumps(selected),
        "MANAGED": "diffusion_models text_encoders vae loras checkpoints gufo",
        "NESTED": "gufo",
        "AUTO": "1" if auto else "0",
        "REMOVE": "1" if remove else "0",
        # Offline, so a sync that decides to download fails at once, never reaching out.
        "PIP_NO_INDEX": "1",
        "HF_HUB_OFFLINE": "1",
    }
    return subprocess.run(
        [sys.executable, "-I", "-c", _sync_payload(root)],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


_KLEIN = {
    "id": "flux2-klein-4b",
    "size_gb": 16.2,
    "files": [
        {
            "hf_repo": "r",
            "repo_path": "split/vae/flux2-vae.safetensors",
            "dest_subdir": "vae",
        }
    ],
}


def test_image_models_sync_never_prunes_on_an_empty_manifest(tmp_path: Path) -> None:
    """A broken catalog read must never mean "retire everything" (a review finding)."""
    (tmp_path / "vae").mkdir()
    weight = tmp_path / "vae" / "flux2-vae.safetensors"
    weight.write_bytes(b"w")

    result = _run_sync(tmp_path, [], [_KLEIN])

    assert result.returncode == 1
    assert weight.exists()


def test_image_models_sync_prunes_only_retired_weights(tmp_path: Path) -> None:
    for sub in ("vae", "checkpoints"):
        (tmp_path / sub).mkdir()
    kept = tmp_path / "vae" / "flux2-vae.safetensors"
    retired = tmp_path / "checkpoints" / "dreamshaper.safetensors"
    note = tmp_path / "checkpoints" / "README.txt"
    for f in (kept, retired, note):
        f.write_bytes(b"w")

    result = _run_sync(tmp_path, [_KLEIN], [_KLEIN])

    assert result.returncode == 0, result.stdout + result.stderr
    assert kept.exists() and note.exists() and not retired.exists()
    assert "all weights present" in result.stdout


def test_image_models_sync_prunes_the_retired_nsfw_lora(tmp_path: Path) -> None:
    """The NSFW klein's LoRA left the catalog (2026-12-21): an update deletes it,
    spaces in its name and all, while the base weights a kept model lists stay."""
    for sub in ("vae", "loras"):
        (tmp_path / sub).mkdir()
    kept = tmp_path / "vae" / "flux2-vae.safetensors"
    lora = tmp_path / "loras" / "Flux Klein - NSFW v2.safetensors"
    for f in (kept, lora):
        f.write_bytes(b"w")

    result = _run_sync(tmp_path, [_KLEIN], [_KLEIN])

    assert result.returncode == 0, result.stdout + result.stderr
    assert kept.exists() and not lora.exists()


def test_image_models_sync_sizes_a_missing_lora_by_itself_not_its_base(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A base-plus-LoRA entry whose base is on disk needs room for the LoRA only. Sized
    by the whole entry, it asked for the base again and refused every update (a review
    finding)."""
    (tmp_path / "vae").mkdir()
    (tmp_path / "vae" / "flux2-vae.safetensors").write_bytes(b"w")
    lora = {
        "hf_repo": "r",
        "repo_path": "Some LoRA.safetensors",
        "dest_subdir": "loras",
    }
    huge = 10.0**9  # GB: no disk has it, so a whole-entry estimate must refuse
    lora_entry = {"id": "x-lora", "size_gb": huge, "files": [*_KLEIN["files"], lora]}
    # Offline, so a download after a passed check fails at once, never reaching out.
    monkeypatch.setenv("PIP_NO_INDEX", "1")
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")

    lora_only = _run_sync(tmp_path, [_KLEIN, lora_entry], [lora_entry])
    assert "NOT ENOUGH DISK" not in lora_only.stdout, lora_only.stdout

    (tmp_path / "vae" / "flux2-vae.safetensors").unlink()
    whole = _run_sync(tmp_path, [_KLEIN, lora_entry], [lora_entry])
    assert whole.returncode == 1 and "NOT ENOUGH DISK" in whole.stdout


_YUE2_PIN = "m-a-p/YuE2-3B@abc"


def _yue2(*, recommended: bool = False) -> dict[str, object]:
    def file(name: str, sub: str) -> dict[str, str]:
        return {
            "hf_repo": "m-a-p/YuE2-3B",
            "repo_path": name,
            "dest_subdir": sub,
            "revision": "abc",
        }

    return {
        "id": "yue2-3b",
        "size_gb": 7.3,
        "recommended": recommended,
        "files": [
            file("model.safetensors", "gufo/YuE2-3B"),
            file("config.json", "gufo/YuE2-3B"),
            file("model.safetensors", "gufo/YuE2-3B/vae"),
        ],
    }


def _install_yue2(root: Path, pin: str = _YUE2_PIN) -> None:
    for sub in ("gufo/YuE2-3B", "gufo/YuE2-3B/vae"):
        (root / sub).mkdir(parents=True, exist_ok=True)
        (root / sub / "model.safetensors").write_bytes(b"w")
        (root / sub / ".revision").write_text(pin + "\n")
    (root / "gufo/YuE2-3B/config.json").write_text("{}")


def test_image_models_sync_keeps_a_nested_model_and_its_same_named_decoder(
    tmp_path: Path,
) -> None:
    """YuE2's model and decoder share file names in their own folders: both are
    kept, and a pinned folder whose marker matches downloads nothing."""
    _install_yue2(tmp_path)

    result = _run_sync(tmp_path, [_KLEIN, _yue2()], [_yue2()])

    assert result.returncode == 0, result.stdout + result.stderr
    assert "all weights present" in result.stdout
    assert (tmp_path / "gufo/YuE2-3B/vae/model.safetensors").exists()
    assert (tmp_path / "gufo/YuE2-3B/config.json").exists()


def test_image_models_sync_prunes_a_retired_nested_folder_whole(tmp_path: Path) -> None:
    """Every file under the nested subdir that the catalog no longer names goes,
    configs and markers included, and its emptied folders with it."""
    _install_yue2(tmp_path)
    (tmp_path / "vae").mkdir()
    (tmp_path / "vae" / "flux2-vae.safetensors").write_bytes(b"w")

    result = _run_sync(tmp_path, [_KLEIN], [_KLEIN])

    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "gufo").is_dir()
    assert list((tmp_path / "gufo").iterdir()) == []


def test_image_models_sync_downloads_again_when_the_revision_changes(
    tmp_path: Path,
) -> None:
    """A file that exists under an old revision is stale: the sync goes to download
    it, and fails here only because the test runs offline."""
    _install_yue2(tmp_path, pin="m-a-p/YuE2-3B@old")

    result = _run_sync(tmp_path, [_yue2()], [_yue2()])

    assert "all weights present" not in result.stdout
    assert result.returncode != 0


def test_update_keeps_an_installed_opt_in_model_and_skips_an_absent_one(
    tmp_path: Path,
) -> None:
    """With no ids (Ops → Update) the sync keeps the recommended set plus what is
    installed: an installed opt-in model is checked, one never installed is not
    fetched."""
    (tmp_path / "vae").mkdir()
    (tmp_path / "vae" / "flux2-vae.safetensors").write_bytes(b"w")
    klein = {**_KLEIN, "recommended": True}

    absent = _run_sync(tmp_path, [klein, _yue2()], [klein, _yue2()], auto=True)
    assert absent.returncode == 0, absent.stdout + absent.stderr
    assert "all weights present" in absent.stdout
    assert not (tmp_path / "gufo/YuE2-3B").exists()

    _install_yue2(tmp_path, pin="m-a-p/YuE2-3B@old")
    stale = _run_sync(tmp_path, [klein, _yue2()], [klein, _yue2()], auto=True)
    assert "all weights present" not in stale.stdout

    # A revision that adds a file: the model is still installed by its markers, so
    # Update fetches the new file rather than dropping the model.
    _install_yue2(tmp_path)
    (tmp_path / "gufo/YuE2-3B/config.json").unlink()
    grown = _run_sync(tmp_path, [klein, _yue2()], [klein, _yue2()], auto=True)
    assert "all weights present" not in grown.stdout


def test_image_models_sync_places_a_pinned_download_and_marks_each_folder(
    tmp_path: Path,
) -> None:
    """A stub `hf` on PATH stands in for the hub: the same-named model and decoder files
    pass through the one stage into their own folders, each folder is marked with its
    repo and revision, and a second run finds everything present."""
    models = tmp_path / "models"
    models.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    hf = bin_dir / "hf"
    # hf download <repo> <path> --local-dir <dir> [--revision <rev>]: write the file
    # with the repo and revision in it, so the test can tell which landed where.
    hf.write_text(
        "#!/bin/sh\n"
        'repo="$2"; path="$3"; dir="$5"; rev="$7"\n'
        'mkdir -p "$dir/$(dirname "$path")"\n'
        'printf "%s@%s" "$repo" "$rev" > "$dir/$path"\n'
    )
    hf.chmod(0o755)
    yue2 = _yue2()
    vae = {
        "hf_repo": "m-a-p/YuE2-Vae",
        "repo_path": "model.safetensors",
        "dest_subdir": "gufo/YuE2-3B/vae",
        "revision": "def",
    }
    yue2["files"] = [*yue2["files"][:2], vae]  # type: ignore[index]
    # pip is skipped: the payload's `pip install` would run from the test's interpreter,
    # so it becomes a print here (the real container installs huggingface_hub).
    payload = _sync_payload(models).replace(
        'subprocess.check_call([sys.executable, "-m", "pip"',
        'print([sys.executable, "-m", "pip"',
    )
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "FULL": json.dumps([yue2]),
        "SELECTED": json.dumps([yue2]),
        "MANAGED": "gufo",
        "NESTED": "gufo",
        "AUTO": "0",
    }

    def run() -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-I", "-c", payload],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    first = run()
    assert first.returncode == 0, first.stdout + first.stderr
    folder = models / "gufo/YuE2-3B"
    assert (folder / "model.safetensors").read_text() == "m-a-p/YuE2-3B@abc"
    assert (folder / "vae/model.safetensors").read_text() == "m-a-p/YuE2-Vae@def"
    assert (folder / ".revision").read_text() == "m-a-p/YuE2-3B@abc\n"
    assert (folder / "vae/.revision").read_text() == "m-a-p/YuE2-Vae@def\n"

    second = run()
    assert second.returncode == 0 and "all weights present" in second.stdout


def test_image_models_sync_removes_an_opt_in_model_whole_and_nothing_else(
    tmp_path: Path,
) -> None:
    _install_yue2(tmp_path)
    (tmp_path / "vae").mkdir()
    (tmp_path / "vae" / "flux2-vae.safetensors").write_bytes(b"w")

    result = _run_sync(tmp_path, [_KLEIN, _yue2()], [_yue2()], remove=True)

    assert result.returncode == 0, result.stdout + result.stderr
    assert not (tmp_path / "gufo/YuE2-3B").exists()
    assert (tmp_path / "vae" / "flux2-vae.safetensors").exists()


_KLEIN_EDIT = {**_KLEIN, "id": "flux2-klein-4b-edit", "recommended": True}


def _install_klein(root: Path) -> Path:
    (root / "vae").mkdir(exist_ok=True)
    weight = root / "vae" / "flux2-vae.safetensors"
    weight.write_bytes(b"w")
    return weight


def _owner_removed(root: Path) -> list[str]:
    return json.loads((root / ".owner-removed").read_text())


def test_image_models_sync_removes_a_recommended_model_and_update_leaves_it_out(
    tmp_path: Path,
) -> None:
    """Every model can be removed in Settings (owner, 2026-12-22). A recommended one is
    written down, so the next update does not download it straight back."""
    weight = _install_klein(tmp_path)
    klein = {**_KLEIN, "recommended": True}

    result = _run_sync(tmp_path, [klein], [klein], remove=True)

    assert result.returncode == 0, result.stdout + result.stderr
    assert not weight.exists()
    assert _owner_removed(tmp_path) == ["flux2-klein-4b"]
    # Offline, so a sync that still wanted the model would fail trying to fetch it.
    update = _run_sync(tmp_path, [klein], [klein], auto=True)
    assert update.returncode == 0, update.stdout + update.stderr
    assert "all weights present" in update.stdout


def test_image_models_sync_keeps_a_file_another_installed_model_reads(
    tmp_path: Path,
) -> None:
    """klein's generate and edit are the same files: removing one alone frees nothing,
    and both together free them."""
    weight = _install_klein(tmp_path)
    klein = {**_KLEIN, "recommended": True}

    one = _run_sync(tmp_path, [klein, _KLEIN_EDIT], [klein], remove=True)
    assert one.returncode == 0, one.stdout + one.stderr
    assert weight.exists()

    both = _run_sync(tmp_path, [klein, _KLEIN_EDIT], [klein, _KLEIN_EDIT], remove=True)
    assert both.returncode == 0, both.stdout + both.stderr
    assert not weight.exists()
    assert _owner_removed(tmp_path) == ["flux2-klein-4b", "flux2-klein-4b-edit"]


def test_image_models_sync_takes_a_model_named_for_download_off_the_removed_list(
    tmp_path: Path,
) -> None:
    removed = json.dumps(["flux2-klein-4b", "flux2-klein-4b-edit"])
    (tmp_path / ".owner-removed").write_text(removed)
    _install_klein(tmp_path)
    klein = {**_KLEIN, "recommended": True}

    result = _run_sync(tmp_path, [klein, _KLEIN_EDIT], [klein])

    assert result.returncode == 0, result.stdout + result.stderr
    assert _owner_removed(tmp_path) == ["flux2-klein-4b-edit"]


def test_image_models_sync_keeps_a_model_on_the_removed_list_until_it_is_in(
    tmp_path: Path,
) -> None:
    """A download that fails leaves Update leaving it out, as before the ask."""
    (tmp_path / ".owner-removed").write_text(json.dumps(["flux2-klein-4b"]))
    klein = {**_KLEIN, "recommended": True}

    result = _run_sync(tmp_path, [klein], [klein])

    assert result.returncode != 0
    assert _owner_removed(tmp_path) == ["flux2-klein-4b"]


def test_image_models_sync_reads_a_broken_removed_list_as_none_removed(
    tmp_path: Path,
) -> None:
    """The worst a garbled list may cost is a download, never a kept model."""
    (tmp_path / ".owner-removed").write_text("{not json")
    klein = {**_KLEIN, "recommended": True}

    result = _run_sync(tmp_path, [klein], [klein], auto=True)

    assert "all weights present" not in result.stdout
    assert result.returncode != 0


def test_image_models_sync_never_removes_outside_a_managed_folder(
    tmp_path: Path,
) -> None:
    weight = _install_klein(tmp_path)
    escaped = {**_KLEIN["files"][0], "dest_subdir": "../vae"}  # type: ignore[index]
    bad = {**_KLEIN, "files": [escaped]}

    result = _run_sync(tmp_path, [bad], [bad], remove=True)

    assert result.returncode == 1 and weight.exists()
    assert "not a managed folder" in result.stdout


def test_image_models_sync_never_removes_a_flat_file_through_a_linked_folder(
    tmp_path: Path,
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    weight = elsewhere / "flux2-vae.safetensors"
    weight.write_bytes(b"w")
    root = tmp_path / "models"
    root.mkdir()
    (root / "vae").symlink_to(elsewhere)

    result = _run_sync(root, [_KLEIN], [_KLEIN], remove=True)

    assert result.returncode == 1 and weight.exists()


@pytest.mark.parametrize("folder", ["..", ".", ""])
def test_image_models_sync_never_removes_outside_a_model_folder(
    tmp_path: Path, folder: str
) -> None:
    """A catalog slip (`gufo/..`) must not take the whole models dir with it."""
    _install_yue2(tmp_path)
    bad = _yue2()
    bad["files"] = [{**bad["files"][0], "dest_subdir": f"gufo/{folder}"}]  # type: ignore[index]

    result = _run_sync(tmp_path, [bad], [bad], remove=True)

    assert result.returncode == 1
    assert (tmp_path / "gufo/YuE2-3B").exists()


def test_image_models_sync_never_removes_through_a_linked_folder(
    tmp_path: Path,
) -> None:
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "YuE2-3B").mkdir(parents=True)
    (tmp_path / "gufo").symlink_to(elsewhere)

    result = _run_sync(tmp_path, [_yue2()], [_yue2()], remove=True)

    assert result.returncode == 1
    assert (elsewhere / "YuE2-3B").exists()


def test_image_models_sync_remove_with_no_ids_stops_before_docker(
    tmp_path: Path,
) -> None:
    """A bare --remove must never fall through to the whole-set sync."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text("#!/bin/sh\necho DOCKER-RAN\nexit 1\n")
    docker.chmod(0o755)
    result = subprocess.run(
        ["sh", str(DEPLOY / "image-models-sync.sh"), "--remove"],
        cwd=tmp_path,
        env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 1
    assert "--remove needs model ids" in result.stdout
    assert "DOCKER-RAN" not in result.stdout + result.stderr


def _run_music_service(root: Path, script: str = "gufo-music-service.sh") -> list[str]:
    """Run a gufo service script in `root` with docker stubbed; return its argvs."""
    bin_dir = root / "bin"
    bin_dir.mkdir(exist_ok=True)
    log = root / "docker.log"
    docker = bin_dir / "docker"
    docker.write_text(f'#!/bin/sh\necho "$*" >> {log}\n')
    docker.chmod(0o755)
    result = subprocess.run(
        ["sh", str(DEPLOY / script)],
        cwd=root,
        env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return log.read_text().splitlines() if log.exists() else []


def _mark(root: Path, folder: str) -> None:
    marker = root / "comfyui-models" / "gufo" / folder / ".revision"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("m-a-p/x@abc")


def test_the_music_service_is_built_and_up_once_a_model_is_whole(
    tmp_path: Path,
) -> None:
    _mark(tmp_path, "YuE2-3B")
    _mark(tmp_path, "YuE2-3B/vae")

    assert _run_music_service(tmp_path) == [
        "compose --profile gufo-music build gufo-music",
        "compose --profile gufo-music up -d gufo-music",
    ]


@pytest.mark.parametrize("whole", [[], ["YuE2-3B"], ["YuE2-3B/vae"]])
def test_the_music_service_stays_off_for_a_half_done_download(
    tmp_path: Path, whole: list[str]
) -> None:
    """A folder is marked only once its every file is in, and YuE2 needs its decoder
    too, so a model or decoder still downloading never starts a load that fails."""
    folder = tmp_path / "comfyui-models" / "gufo" / "YuE2-3B" / "vae"
    folder.mkdir(parents=True)
    (folder / "model.safetensors").write_bytes(b"w")
    for name in whole:
        _mark(tmp_path, name)

    assert _run_music_service(tmp_path) == [
        "compose --profile gufo-music rm -sf gufo-music"
    ]


def test_the_host_cli_reads_the_same_markers_for_the_music_profile() -> None:
    jbrain = (DEPLOY / "jbrain").read_text()
    assert 'compgen -G "comfyui-models/gufo/*/vae/.revision"' in jbrain
    assert 'compgen -G "comfyui-models/gufo/*/.revision"' in jbrain
    assert "PROFILE+=(--profile gufo-music)" in jbrain
    service = (DEPLOY / "gufo-music-service.sh").read_text()
    assert "comfyui-models/gufo/*/.revision" in service
    assert '"${marker%/.revision}/vae/.revision"' in service


_TTS = "Qwen3-TTS-12Hz-1.7B-CustomVoice"
_TTS_BASE = "Qwen3-TTS-12Hz-1.7B-Base"


@pytest.mark.parametrize("model", [_TTS, _TTS_BASE])
def test_the_speech_service_is_built_and_up_once_either_model_is_whole(
    tmp_path: Path, model: str
) -> None:
    _mark(tmp_path, model)
    _mark(tmp_path, f"{model}/speech_tokenizer")

    assert _run_music_service(tmp_path, "gufo-tts-service.sh") == [
        "compose --profile gufo-tts build gufo-tts",
        "compose --profile gufo-tts up -d gufo-tts",
    ]


@pytest.mark.parametrize(
    "whole",
    [
        [],
        [_TTS],
        [f"{_TTS}/speech_tokenizer"],
        [_TTS, f"{_TTS_BASE}/speech_tokenizer"],
    ],
)
def test_the_speech_service_stays_off_for_a_half_done_download(
    tmp_path: Path, whole: list[str]
) -> None:
    for name in whole:
        _mark(tmp_path, name)

    assert _run_music_service(tmp_path, "gufo-tts-service.sh") == [
        "compose --profile gufo-tts rm -sf gufo-tts"
    ]


def test_the_speech_model_never_starts_the_music_service(tmp_path: Path) -> None:
    """Both live under comfyui-models/gufo; only YuE2 has a `vae/` decoder."""
    _mark(tmp_path, _TTS)
    _mark(tmp_path, f"{_TTS}/speech_tokenizer")

    assert _run_music_service(tmp_path) == [
        "compose --profile gufo-music rm -sf gufo-music"
    ]


def test_the_host_cli_and_the_update_carry_the_speech_service() -> None:
    jbrain = (DEPLOY / "jbrain").read_text()
    for model in (_TTS, _TTS_BASE):
        assert f"comfyui-models/gufo/{model}/speech_tokenizer/.revision" in jbrain
    assert "PROFILE+=(--profile gufo-tts)" in jbrain
    text = (DEPLOY / "update-inner.sh").read_text()
    assert text.index("sh src/deploy/image-models-sync.sh") < text.index(
        "sh src/deploy/gufo-tts-service.sh"
    )


def test_the_music_service_step_runs_outside_the_comfyui_gate() -> None:
    """Installed YuE2 weights are its only switch, whatever ComfyUI's own setting."""
    text = (DEPLOY / "update-inner.sh").read_text()
    gate = text.index("if grep -q '^COMFYUI_ENABLED=true' .env; then")
    end = text.index("\nfi\n", gate)
    assert text.index("sh src/deploy/gufo-music-service.sh") > end


def test_an_update_brings_the_music_service_in_line_after_the_image_sync() -> None:
    text = (DEPLOY / "update-inner.sh").read_text()
    assert text.index("sh src/deploy/image-models-sync.sh") < text.index(
        "sh src/deploy/gufo-music-service.sh"
    )


def test_image_models_sync_runs_after_the_engine_is_back_and_is_bounded() -> None:
    """A first ~16 GB download must never hold the LLM offline, nor hang forever."""
    text = (DEPLOY / "update-inner.sh").read_text()
    sync = text.index("src/deploy/image-models-sync.sh")
    assert text.index('local_engine_start "$_ready_final"') < sync
    # Bounded INSIDE the container: sh is its PID 1 and ignores SIGTERM, so a timeout
    # around the caller would wait out a hung download anyway.
    script = (DEPLOY / "image-models-sync.sh").read_text()
    assert "timeout 3600 python -I -" in script
    # ...and every docker step outside it is bounded on the caller's side.
    assert "timeout 300 docker compose run" in script
    assert "timeout 900 docker pull" in script and "--pull never" in script


def test_update_releases_models_and_removes_the_gateway_before_building() -> None:
    """Stopping the container alone leaves the kernel to reclaim tens of gigabytes
    exactly as the build starts allocating — the race that hard-locked this box,
    keyboard included. The models are released first, the container is REMOVED (not
    just stopped) so nothing can bring it back mid-update, and the script waits for
    it to actually be gone."""
    text = (DEPLOY / "update-inner.sh").read_text()
    lines = text.splitlines()

    def idx(needle: str) -> int:
        return next(
            i
            for i, ln in enumerate(lines)
            if needle in ln and not ln.lstrip().startswith("#")
        )

    unload = idx("local_engine_unload_for_update")
    remove = idx("rm -sf gufo")
    build = idx("docker compose $TUNNEL_PROFILE $SDR_PROFILE build")

    assert unload < remove < build, "release models, then remove the engine, then build"
    # `stop` is not enough: a stopped container is one stray `up -d` away from
    # reloading.
    assert "ps -q gufo" in text, "must wait for the engine to actually be gone"


def test_nothing_restarts_the_gateway_mid_update() -> None:
    """local-models-sync's own `up -d` landed squarely in the build/recreate
    window — the one window this whole dance exists to keep clear."""
    update = (DEPLOY / "update-inner.sh").read_text()
    sync = (DEPLOY / "local-models-sync.sh").read_text()

    assert "JBRAIN_SKIP_GATEWAY_START=1" in update
    assert "export JBRAIN_SKIP_GATEWAY_START" in update
    assert 'if [ -n "${JBRAIN_SKIP_GATEWAY_START:-}" ]; then' in sync, (
        "the sync must honor the flag, not start the gateway during an update"
    )


# --- the one-off compose runs are bounded ------------------------------------


def test_the_toggle_read_is_bounded() -> None:
    """These are the calls that have actually wedged this box.

    An update stalled twice at `jbrain-api-run-... Created` — a container compose
    created and never started — and `set -e` plus an unbounded wait means the update
    stops there forever with the stack half recreated. The bound has to be outside it.
    """
    text = (DEPLOY / "update-inner.sh").read_text()

    assert "run_bounded()" in text
    # Join shell line-continuations first: the CLI name and the runner that bounds it
    # sit on different physical lines.
    joined = text.replace("\\\n", " ")
    line = next(
        ln
        for ln in joined.splitlines()
        if "base-image-refresh" in ln and not ln.lstrip().startswith("#")
    )
    assert "run_bounded" in line, "the toggle read must run under the ceiling"
    assert "TOGGLE_TIMEOUT_S=" in text


def test_a_timeout_reads_as_failure_not_success() -> None:
    """A hung smoke test must take the SAME path as a failed one — roll the gateway
    back to
    the pinned base — rather than stopping the update dead or, worse, being mistaken
    for a
    pass and keeping an unverified build."""
    text = (DEPLOY / "update-inner.sh").read_text()

    # Captured in the `else`: after a completed `if ...; fi`, `$?` is the status of the
    # IF
    # STATEMENT, which is 0 when the condition merely failed. Reading it below the `fi`
    # turns every failure into a success — it did exactly that when first written.
    assert "else\n" in text
    body = text[text.index("run_bounded()") : text.index("run_bounded()") + 1200]
    assert body.index("else") < body.index("_rc=$?"), (
        "the status must be captured inside the else, not after the fi"
    )
    # busybox has historically exited 143 rather than GNU's 124.
    assert '"$_rc" -eq 124' in text and '"$_rc" -eq 143' in text


def test_a_killed_run_cleans_up_its_orphaned_container() -> None:
    """`timeout` kills `docker compose run`, but the container is the DAEMON's child
    — so
    --rm never fires and it is left behind, one per attempt."""
    text = (DEPLOY / "update-inner.sh").read_text()

    assert 'docker ps -aq --filter "name=jbrain-api-run-"' in text
    assert "docker rm -f" in text


# --- the update does not compete with itself for memory ----------------------
#
# This box hard-locked, repeatedly, part-way through a PWA update. The kernel trace was
# unambiguous: llama-server failing an order:0 (single 4 KB page) allocation inside
# amdgpu_ttm_tt_populate, with __GFP_RETRY_MAYFAIL — the kernel reclaims hard and then
# FAILS rather than OOM-killing, so nothing died, nothing was logged, and the host
# livelocked in reclaim down to the USB keyboard. earlyoom and the reclaim sysctls were
# already applied at the time, so hardening alone does not cover this. The fix is
# structural: the update stops doing several memory-heavy things at once.


def _update_lines() -> list[str]:
    return (DEPLOY / "update-inner.sh").read_text().splitlines()


def _cmd_idx(lines: list[str], needle: str) -> int | None:
    """Index of the first COMMAND (not comment) containing `needle`."""
    return next(
        (
            i
            for i, ln in enumerate(lines)
            if needle in ln and not ln.lstrip().startswith("#")
        ),
        None,
    )


def _call_idx(lines: list[str], name: str) -> int | None:
    """Index of the TOP-LEVEL call of a shell function — a bare, unindented `name`.

    Unindented matters: the same call also appears indented inside the signal handler,
    and matching that instead would compare the handler's position to the phase order.
    """
    return next((i for i, ln in enumerate(lines) if ln.rstrip("\n") == name), None)


def test_update_quiesces_the_stack_around_the_build_and_the_model_load() -> None:
    lines = _update_lines()

    quiesce = _call_idx(lines, "quiesce_stack")
    build = _cmd_idx(lines, "compose $TUNNEL_PROFILE $SDR_PROFILE build")
    engine = _cmd_idx(lines, "local_engine_select")
    up = _cmd_idx(lines, "compose $TUNNEL_PROFILE $SDR_PROFILE up -d")
    unquiesce = _call_idx(lines, "unquiesce_stack")

    assert quiesce is not None, "the update must quiesce the stack for the heavy phase"
    assert build is not None and engine is not None and up is not None
    assert quiesce < build < engine < up, (
        "order must be: quiesce -> image builds -> engine build -> recreate, the heavy "
        "work at the emptiest moment, not on top of a freshly-recreated stack."
    )
    assert unquiesce is not None and unquiesce > up, (
        "profile-gated services stopped by the quiesce must be put back after "
        "`up -d` — it does not name them, so they would stay down for good"
    )


def test_the_quiesce_keeps_the_control_plane_so_the_pwa_can_watch() -> None:
    """Going fully dark would free about a gigabyte and cost the owner any way to
    tell a slow build from a wedged one — on the operation that has repeatedly
    frozen the box."""
    text = (DEPLOY / "update-inner.sh").read_text()

    line = next(ln for ln in text.splitlines() if ln.startswith("QUIESCE_KEEP="))
    kept = line.split("=", 1)[1].strip().strip('"').split()
    for service in ("db", "api", "supervisor", "proxy"):
        assert service in kept, f"{service} must stay up through a quiesce"
    # Running Coder sandboxes outlive the update; their only way out must too.
    assert "coder-egress" in kept


def test_a_dead_updater_does_not_leave_the_box_half_stopped() -> None:
    """Without the trap, an updater killed mid-quiesce leaves the box silently missing
    its worker, embedder and speech services until somebody happens to notice."""
    text = (DEPLOY / "update-inner.sh").read_text()

    assert "trap on_exit EXIT" in text, (
        "the un-quiesce must run on abnormal exit, not only on the happy path"
    )
    on_exit = text[text.index("on_exit() {") : text.index("trap on_exit EXIT")]
    assert "unquiesce_stack" in on_exit


def _use_idx(lines: list[str], name: str) -> int | None:
    """Index of the first USE of a shell function — never its `name() {` definition.

    Matching the definition instead is worse than useless: the definition necessarily
    precedes everything, so an ordering assertion against it can never fail, and the
    call site could be deleted outright with the test still green. This one did exactly
    that before a reviewer caught it.
    """
    return next(
        (
            i
            for i, ln in enumerate(lines)
            if name in ln
            and not ln.lstrip().startswith("#")
            and not ln.strip().startswith(f"{name}()")
        ),
        None,
    )


def test_the_page_cache_is_dropped_before_the_engine_load() -> None:
    """MemAvailable counts reclaimable page cache as free, and reclaiming it under
    pressure is exactly what livelocks this hardware. After a build that just wrote tens
    of GB of layers, the number reads fine and cannot be realized in time."""
    lines = _update_lines()

    drop = _use_idx(lines, "drop_page_cache")
    start = _cmd_idx(lines, 'local_engine_start "$_ready_final"')
    assert drop is not None, "the update must drop the page cache before a load"
    assert start is not None and drop < start, "drop the cache BEFORE the load"
    assert "drop_caches" in "\n".join(lines)


def test_a_failed_cache_drop_is_reported_not_assumed() -> None:
    """Both drop paths are best-effort and silenced, so an unconditional "page cache
    dropped" would claim something that did not happen — and the headroom gate below
    would then be counting cache it cannot reclaim. The before/after numbers are the
    only evidence either way."""
    text = (DEPLOY / "update-inner.sh").read_text()

    for probe in ('_before="$(mem_available_gb)"', '_after="$(mem_available_gb)"'):
        assert probe in text, "sample memory on both sides of the drop"
    assert '[ "$_after" = "$_before" ]' in text, "compare the two, don't assume"


def test_a_killed_quiesce_is_recoverable_without_a_terminal() -> None:
    """The EXIT trap cannot cover the kills that actually happen here: the supervisor
    reaps a hung one-shot with remove(force=True) (SIGKILL) and a power cut runs
    nothing.
    Every service is `restart: unless-stopped`, which by definition does NOT restart
    something explicitly stopped — so without a durable record the box comes back
    missing
    its worker, embedder and speech services, and `comfyui`/`mqtt` (which no `up -d`
    names) would stay down forever. The owner has no terminal to fix that with."""
    lines = _update_lines()
    text = "\n".join(lines)

    assert "QUIESCE_STATE=" in text, "the quiesced set must be recorded on disk"
    write = _cmd_idx(lines, '> "$QUIESCE_STATE"')
    stop = _cmd_idx(lines, 'stop -t 30 "$_svc"')
    assert write is not None and stop is not None and write < stop, (
        "record the set BEFORE stopping, so a kill between the two still leaves a trail"
    )
    heal = _use_idx(lines, "restore_stale_quiesce")
    quiesce = _call_idx(lines, "quiesce_stack")
    assert heal is not None and quiesce is not None and heal < quiesce, (
        "heal a previous update's quiesce before taking this update's census, or the "
        "still-stopped services are invisible to it"
    )


def test_a_signal_trap_exits_instead_of_resuming() -> None:
    """A POSIX signal trap RESUMES at the next statement. A handler that only restores
    the stack would therefore un-quiesce and then carry straight on into the build and
    the ~60 GB load with everything resident — the pre-fix condition, and with QUIESCED
    now empty it could never re-quiesce. It would also exit 0, so the PWA would report a
    signaled update as a success."""
    text = (DEPLOY / "update-inner.sh").read_text()

    assert "trap on_signal INT TERM" in text, "signals need a handler that exits"
    start = text.index("on_signal() {")
    handler = text[start : text.index("trap on_exit EXIT")]
    assert "exit" in handler, "the signal handler must exit, not fall through"


def _run_update_traps(tmp_path: Path, body: str) -> subprocess.CompletedProcess[str]:
    """Run update-inner.sh's own trap functions under stubbed docker and engine helpers,
    then `body`, so what a dying update brings back is observed rather than grepped."""
    text = (DEPLOY / "update-inner.sh").read_text()
    start = text.index("unquiesce_stack() {")
    traps = text[start : text.index("trap on_signal INT TERM")]
    traps = traps.replace("trap on_exit EXIT", "")
    script = f"""
set -eu
QUIESCE_STATE={tmp_path / "quiesced"}
ALL_PROFILES=
QUIESCED=" worker"
docker() {{ echo "docker $*"; }}
drop_page_cache() {{ echo dropped; }}
local_engine_ready() {{ echo 1; }}
local_engine_start() {{ echo "engine-start $1"; }}
{traps}
trap on_exit EXIT
{body}
"""
    return subprocess.run(
        ["sh", "-c", script], capture_output=True, text=True, check=False
    )


def test_a_failed_update_brings_the_removed_engine_back(tmp_path: Path) -> None:
    """2026-12-16: an Ubuntu mirror mid-sync failed the tts-stt build after the engines
    were removed, and the EXIT trap restored every other service but not the engine, so
    the box sat with Engine "not up" until the owner ran another update."""
    result = _run_update_traps(tmp_path, "ENGINE_REMOVED=1\nfalse")

    assert result.returncode == 1, "the update must still read as failed"
    assert "restoring quiesced services: worker" in result.stdout
    assert "engine-start 1" in result.stdout, result.stdout + result.stderr


def test_an_update_that_never_removed_the_engine_leaves_it_alone(
    tmp_path: Path,
) -> None:
    result = _run_update_traps(tmp_path, "false")

    assert "engine-start" not in result.stdout


def test_the_normal_restart_disarms_the_engine_restore() -> None:
    lines = _update_lines()
    removed = _cmd_idx(lines, "ENGINE_REMOVED=1")
    rm = _cmd_idx(lines, "rm -sf gufo")
    assert removed is not None and rm is not None and rm < removed
    disarm = next(
        (
            i
            for i, ln in enumerate(lines)
            if i > rm and ln.strip() == 'ENGINE_REMOVED=""'
        ),
        None,
    )
    final = _cmd_idx(lines, 'local_engine_start "$_ready_final"')
    assert disarm is not None and final is not None and disarm < final, (
        "clear the flag where the normal path restarts the engine, or a late failure "
        "would start it twice"
    )


def test_the_image_build_is_retried_once(tmp_path: Path) -> None:
    """A mirror caught mid-sync fails a build that passes a minute later."""
    calls, _ = _run_refresh(tmp_path, plain_build_fails=1)

    assert [c for c in calls if c == "compose build"] == ["compose build"] * 2


def test_the_quiesce_stops_services_one_at_a_time() -> None:
    """`docker compose stop a b c` validates every name against the CURRENT compose file
    and refuses the whole command if one is unknown. The set here comes from Docker's
    labels, so a container left by a renamed service (server-brain, whisper) puts an
    unknown name in the list — the batch fails, `|| true` swallows it, and the log still
    says "quiesced" over a stack that never stopped. That silently restores the exact
    pre-fix behavior, on the class of update most likely to be big."""
    text = (DEPLOY / "update-inner.sh").read_text()

    quiesce = text[text.index("quiesce_stack() {") : text.index("unquiesce_stack() {")]
    assert 'stop -t 30 "$_svc"' in quiesce, "stop per service, not one batched command"
    assert "stop -t 30 $QUIESCED" not in quiesce, (
        "a batched stop can be vetoed by one name"
    )


def test_a_service_that_does_not_come_back_is_reported() -> None:
    """This function is the only thing between a failed update and a box silently
    missing
    its worker, embedder and speech services — and the owner reads this log because they
    have no terminal. Swallowing the failure defeats the purpose."""
    text = (DEPLOY / "update-inner.sh").read_text()

    restore = text[text.index("unquiesce_stack() {") :]
    restore = restore[: restore.index("\n}")]
    assert "WARNING" in restore, "a restore that fails must say so in the update log"


def test_migrations_run_next_to_the_recreate_not_before_the_engine_work() -> None:
    """The api is deliberately kept up, so migrating early leaves the OLD image serving
    the owner's PWA against a NEW schema for the whole length of the builds."""
    lines = _update_lines()

    migrate = _cmd_idx(lines, "run --rm migrate")
    engine = _cmd_idx(lines, "local_engine_select")
    up = _cmd_idx(lines, "compose $TUNNEL_PROFILE $SDR_PROFILE up -d")

    assert migrate is not None and engine is not None and up is not None
    assert engine < migrate < up, (
        "migrate after the engine work, immediately before `up -d`"
    )


def test_reclaim_hardening_runs_before_the_memory_heavy_phase_on_both_paths() -> None:
    """Hardening applied after the thing it protects against has already run is
    decoration — it sat below the build and the model load, which is where the
    freeze happened. And the containerized (PWA) caller is the one that rebuilds the
    gateway and loads a model, so it must not be the path with no protection: the
    vm.* knobs are not namespaced, so a privileged one-shot applies the same values
    the host would."""
    lines = _update_lines()
    text = "\n".join(lines)

    harden = _cmd_idx(lines, "oom-hardening.sh")
    knobs = _cmd_idx(lines, "host_kernel_write vm/min_free_kbytes")
    build = _cmd_idx(lines, "compose $TUNNEL_PROFILE $SDR_PROFILE build")
    engine = _cmd_idx(lines, "local_engine_select")

    assert harden is not None and knobs is not None and build is not None
    assert harden < build and knobs < build, "harden before the build, not after it"
    assert engine is not None and knobs < engine
    assert "--privileged" in text, "the container path needs a privileged one-shot"


def test_container_applied_sysctls_match_the_host_hardening_script() -> None:
    """Two places write the same kernel knobs — the host script (persistent, in
    /etc/sysctl.d) and the update's per-boot fallback for the containerized caller.
    If they drift, a PWA-updated box is tuned differently from a terminal-updated
    one — the exact class of bug that made these two scripts one in the first
    place."""
    import re

    hardening = (DEPLOY / "oom-hardening.sh").read_text()
    update = (DEPLOY / "update-inner.sh").read_text()

    for knob in ("min_free_kbytes", "watermark_scale_factor", "swappiness"):
        host = re.search(rf"^vm\.{knob}\s*=\s*(\d+)", hardening, re.M)
        container = re.search(rf"host_kernel_write vm/{knob} (\d+)", update)
        assert host is not None, f"oom-hardening.sh must set vm.{knob}"
        assert container is not None, f"the update must apply vm/{knob} in-container"
        assert host.group(1) == container.group(1), (
            f"vm.{knob} differs: host {host.group(1)} vs container {container.group(1)}"
        )


# --- SDR: the DVB blacklist (docs/plans/SDR_RADIO_PLAN.md, S0b) ---------------
#
# The owner runs this box from the PWA with no terminal (CLAUDE.md #10), so both
# halves of freeing an RTL-SDR — the modprobe drop-in and evicting the module
# already bound to it — have to survive the containerized update path.

UPDATE = DEPLOY / "update-inner.sh"


def _sdr_claimed(tmp_path: Path, entries: list[str] | None) -> int:
    """Run update-inner.sh's sdr_dvb_claimed against a fake driver directory.

    `entries` None = the driver isn't loaded at all (no directory). A list builds
    the directory with those names; sysfs names a BOUND interface `1-1:1.0` and
    the driver's own control files `bind`/`unbind`/`uevent`.
    """
    body = UPDATE.read_text()
    start = body.index("sdr_dvb_claimed() {")
    end = body.index("\n}", start) + 2
    fn = body[start:end]

    drv = tmp_path / "dvb_usb_rtl28xxu"
    if entries is not None:
        drv.mkdir()
        for name in entries:
            (drv / name).write_text("")

    script = f"{fn}\nSDR_DRIVER_DIR={drv} sdr_dvb_claimed\n"
    return subprocess.run(["sh", "-c", script], check=False).returncode


def test_sdr_claim_detected_when_an_interface_is_bound(tmp_path: Path) -> None:
    # A bound interface is a symlink named bus-port:config.interface.
    assert _sdr_claimed(tmp_path, ["bind", "unbind", "uevent", "1-1:1.0"]) == 0


def test_sdr_claim_not_detected_when_only_control_files_exist(tmp_path: Path) -> None:
    # The module is loaded but holds nothing — blacklisting would be a no-op.
    assert _sdr_claimed(tmp_path, ["bind", "unbind", "uevent", "module"]) != 0


def test_sdr_claim_not_detected_when_the_driver_is_absent(tmp_path: Path) -> None:
    # The common case: no dongle, or already blacklisted. Must leave the box alone.
    assert _sdr_claimed(tmp_path, None) != 0


def test_sdr_claim_not_detected_on_an_empty_driver_dir(tmp_path: Path) -> None:
    # The unexpanded-glob case: `for x in dir/*` yields the literal pattern.
    assert _sdr_claimed(tmp_path, []) != 0


def test_blacklist_names_every_driver_that_claims_an_rtl_sdr() -> None:
    body = UPDATE.read_text()
    start = body.index('RTLSDR_BLACKLIST="')
    blob = body[start : body.index('"', start + len('RTLSDR_BLACKLIST="'))]
    for module in ("dvb_usb_rtl28xxu", "rtl2832", "rtl2830"):
        assert f"blacklist {module}" in blob


def test_blacklist_is_written_through_the_host_helper_not_a_bare_redirect() -> None:
    # A plain `>` inside the updater container writes the CONTAINER's /etc and the
    # dongle stays claimed — the exact way earlyoom's thresholds sat unapplied.
    body = UPDATE.read_text()
    assert 'host_file_write "$RTLSDR_BLACKLIST_PATH" "$RTLSDR_BLACKLIST"' in body
    assert "> /etc/modprobe.d" not in body


def test_blacklist_is_conditional_on_a_live_claim() -> None:
    # Never blacklist a driver on a box with no SDR in it.
    body = UPDATE.read_text()
    assert "if sdr_dvb_claimed; then" in body


def test_module_unload_reaches_the_host_from_the_container_path() -> None:
    # modprobe -r inside the updater container is a no-op on the host's modules;
    # it has to go through PID 1's namespaces, like the systemctl restart above it.
    # The helper lives in host-helpers.sh, which update-inner.sh sources after the pull.
    body = (DEPLOY / "host-helpers.sh").read_text()
    start = body.index("host_module_unload() {")
    fn = body[start : body.index("\n}", start)]
    assert "nsenter -t 1" in fn
    assert "--privileged" in fn and "--pid=host" in fn
    assert 'modprobe -r "$1"' in fn


def _unbind(tmp_path: Path, entries: list[str]) -> str:
    """Run host_driver_unbind's host branch against a fake driver directory.

    Returns what landed in the driver's `unbind` file — the kernel's documented
    detach is writing an interface name into it.
    """
    body = UPDATE.read_text()
    start = body.index("host_driver_unbind() {")
    fn = body[start : body.index("\n}", start) + 2]

    drv = tmp_path / "dvb_usb_rtl28xxu"
    drv.mkdir()
    for name in entries:
        (drv / name).write_text("")

    call = f"HOST_UPDATE=1 SDR_DRIVER_DIR={drv} host_driver_unbind dvb_usb_rtl28xxu"
    subprocess.run(["sh", "-c", f"{fn}\n{call}\n"], check=True)
    return (drv / "unbind").read_text()


def test_unbind_walks_past_the_first_interface(tmp_path: Path) -> None:
    # Each write to sysfs `unbind` is its own detach ACTION, so `>` per write is
    # correct; a plain file in a fake tree therefore only retains the last one.
    # Seeing the SECOND interface there is what proves the loop did not stop at
    # the first — which is the property that matters for a multi-interface device.
    written = _unbind(tmp_path, ["bind", "unbind", "uevent", "1-1:1.0", "1-1:1.1"])

    assert written.strip() == "1-1:1.1"


def test_unbind_ignores_the_drivers_own_control_files(tmp_path: Path) -> None:
    # Writing "bind" or "uevent" into unbind would be nonsense; only names that
    # look like an interface (bus-port:config.interface) are devices.
    written = _unbind(tmp_path, ["bind", "unbind", "uevent", "module", "1-1:1.0"])

    assert written.strip() == "1-1:1.0"


def test_unbind_is_a_no_op_when_the_driver_is_absent(tmp_path: Path) -> None:
    body = UPDATE.read_text()
    start = body.index("host_driver_unbind() {")
    fn = body[start : body.index("\n}", start) + 2]
    missing = tmp_path / "not-loaded"
    script = f"{fn}\nHOST_UPDATE=1 SDR_DRIVER_DIR={missing} host_driver_unbind x\n"

    assert subprocess.run(["sh", "-c", script], check=False).returncode == 0


def test_unbind_runs_before_the_module_unload() -> None:
    # modprobe -r REFUSES an in-use module and a bound device is use — which is
    # exactly why the first on-box run left the dongle claimed after the drop-in
    # had already been written. Order is the fix, so pin it.
    body = UPDATE.read_text()
    unbind_at = body.index("host_driver_unbind dvb_usb_rtl28xxu")
    unload_at = body.index("host_module_unload dvb_usb_rtl28xxu")
    assert unbind_at < unload_at


def test_unbind_uses_a_privileged_container_for_the_sysfs_write() -> None:
    # An ordinary container gets sysfs read-only; the write needs --privileged,
    # the same property host_kernel_write relies on for /proc/sys.
    body = UPDATE.read_text()
    start = body.index("host_driver_unbind() {")
    fn = body[start : body.index("\n}", start)]
    assert "--privileged" in fn


def test_the_stuck_message_says_reboot_not_replug() -> None:
    # A blacklist stops a module being LOADED, not one already resident, so
    # re-inserting the device just lets the loaded driver re-bind it. Telling a
    # remote owner to re-plug is advice that both fails and needs hands on the box.
    body = UPDATE.read_text()
    stuck = [ln for ln in body.splitlines() if "still holding the dongle" in ln]
    assert stuck, "the still-claimed branch should report what to do"
    assert "reboot" in stuck[0].lower()
    assert "re-plug" not in stuck[0].lower()


# --- SDR: the sidecar's compose wiring (SDR_RADIO_PLAN.md, S0b-ii) -------------

COMPOSE = DEPLOY / "docker-compose.yml"


def test_sdr_service_is_profile_gated() -> None:
    # A stock deploy has no radio; the service must never start on one.
    assert "profiles: [sdr]" in COMPOSE.read_text()


def test_sdr_passes_through_the_whole_usb_tree_not_one_node() -> None:
    # devnum increments on every re-plug, so pinning /dev/bus/usb/001/005 breaks the
    # first time the dongle moves. The radio is selected by serial instead.
    # Comments legitimately NAME a pinned node to explain why it is wrong, so look at
    # the mapping lines only.
    mappings = [
        ln
        for ln in COMPOSE.read_text().splitlines()
        if "/dev/bus/usb" in ln and "#" not in ln
    ]
    assert mappings == ["      - /dev/bus/usb:/dev/bus/usb"], mappings


def test_sdr_network_is_egress_free_and_declared() -> None:
    # A receiver has no business reaching the internet; topology, not policy.
    compose = COMPOSE.read_text()
    radio = compose.index("\n  radio:\n")
    assert "internal: true" in compose[radio : radio + 200]


def test_only_the_api_and_the_sdr_join_the_radio_network() -> None:
    services = yaml.safe_load(COMPOSE.read_text())["services"]
    joiners = {
        name for name, svc in services.items() if "radio" in (svc.get("networks") or [])
    }
    assert joiners == {"api", "sdr"}, f"unexpected radio network members: {joiners}"
    assert services["sdr"]["networks"] == ["radio"]


def test_the_sdr_image_installs_the_radio_tools() -> None:
    # A sidecar that starts without rtl_fm fails three layers from the cause, so the
    # Dockerfile proves the tool exists at BUILD time.
    dockerfile = (DEPLOY / "Dockerfile.sdr").read_text()
    assert "rtl-sdr" in dockerfile
    assert "command -v rtl_fm" in dockerfile


def test_every_sidecar_module_is_copied_into_the_sdr_image() -> None:
    """A sibling module left out of the COPY list is invisible until the build.

    `deploy/sdr/` is one WORKDIR whose modules import each other by bare name, and the
    Dockerfile copies them one line at a time. Adding a module and forgetting the line
    breaks `import server` at the build gate — on the ONE image the owner builds on
    their own box during Ops -> Update, with no terminal to read the failure with
    (CLAUDE.md #10). Cheaper to assert here."""
    dockerfile = (DEPLOY / "Dockerfile.sdr").read_text()

    for module in sorted((DEPLOY / "sdr").glob("*.py")):
        assert f"COPY deploy/sdr/{module.name} " in dockerfile, module.name


def test_every_sidecar_module_is_copied_into_the_endpoint_image() -> None:
    """Same trap as the sdr image, same cost: `deploy/endpoint/` is one WORKDIR whose
    modules import each other by bare name, and a module missing from the COPY list
    fails
    `import server` at the build gate — during the owner's Ops -> Update, with no
    terminal
    to read the failure with (CLAUDE.md #10)."""
    dockerfile = (DEPLOY / "Dockerfile.endpoint").read_text()

    for module in sorted((DEPLOY / "endpoint").glob("*.py")):
        assert f"COPY deploy/endpoint/{module.name} " in dockerfile, module.name


def test_the_endpoint_image_can_see_a_hotplugged_tty() -> None:
    """The one compose detail that decides whether any of this works.

    The ESP32-S3 enumerates as a kernel CDC-ACM tty (/dev/ttyACM0), not as a libusb
    device, so the `devices: /dev/bus/usb` mapping the sdr sidecar uses cannot reach it
    —
    and the node does not exist until the owner plugs a panel in, so a static `devices:`
    entry would fail at container start on a box with nothing attached. A /dev mount
    plus
    cgroup rules for the tty character majors is what admits a hotplugged tty without
    granting `privileged`."""
    compose = yaml.safe_load((DEPLOY / "docker-compose.yml").read_text())
    endpoint = compose["services"]["endpoint"]

    assert "/dev:/dev" in endpoint["volumes"]
    rules = endpoint["device_cgroup_rules"]
    assert any(r.startswith("c 166:") for r in rules), "166 is USB CDC-ACM — the panel"
    assert any(r.startswith("c 188:") for r in rules), (
        "188 is USB serial — bridge boards"
    )
    assert not endpoint.get("privileged"), (
        "a /dev mount plus majors is the narrower grant"
    )


def test_the_panel_flasher_has_no_route_off_the_box() -> None:
    """It writes a bootloader to a device the owner cannot recover without a cable, and
    it never fetches firmware — the api hands over the images. Saying so with the
    network
    rather than with policy is what keeps a GitHub credential off this box."""
    compose = yaml.safe_load((DEPLOY / "docker-compose.yml").read_text())

    assert compose["networks"]["panel"]["internal"] is True
    assert compose["services"]["endpoint"]["networks"] == ["panel"]
    joined = [
        name
        for name, svc in compose["services"].items()
        if "panel" in (svc.get("networks") or [])
    ]
    assert sorted(joined) == ["api", "endpoint"], joined


def test_the_panel_flasher_needs_no_profile_and_no_env_edit() -> None:
    """It is stock stack on purpose, and this pins the reason.

    `sdr` is profile-gated because most boxes have no dongle; this box has panels.
    A profile plus an empty `endpoint_url` would have meant editing /opt/jbrain2/.env
    on the host to turn on a feature reachable only through the PWA — a terminal step
    to remove a terminal step, which is CLAUDE.md #10 read backwards. The default URL
    pointing at the running service is the `pysandbox` pattern; together they mean
    Ops -> Update is the whole install."""
    compose = yaml.safe_load((DEPLOY / "docker-compose.yml").read_text())
    assert "profiles" not in compose["services"]["endpoint"]

    config = (
        Path(__file__).resolve().parents[2] / "backend/src/jbrain/config.py"
    ).read_text()
    assert 'endpoint_url: str = "http://endpoint:8000"' in config


def test_the_api_can_reach_the_panel_firmware_without_leaving_the_box() -> None:
    """The mount IS the distribution, so its absence is a silent loss of the feature.

    The firmware used to arrive as a GitHub release: api.github.com, github.com and a
    signed CDN host standing between a board plugged into this box's own USB socket and
    the button next to it. The first real flash died on a DNS lookup in that chain. The
    box already pulls this whole repo from main on every Ops -> Update and rebuilds
    itself from the result, so the images ride in with everything else and the api reads
    them off `src`.

    Read-only because reading three files is the entire need, and because `src` is a
    git checkout that `update-inner.sh` hard-resets: anything writing there would be
    silently reverted by the next update.
    """
    compose = yaml.safe_load((DEPLOY / "docker-compose.yml").read_text())
    assert "./src/firmware:/firmware:ro" in compose["services"]["api"]["volumes"]
    # The C6 panel's firmware is a sibling project, mounted the same way.
    assert "./src/firmware-c6:/firmware-c6:ro" in compose["services"]["api"]["volumes"]

    config = (
        Path(__file__).resolve().parents[2] / "backend/src/jbrain/config.py"
    ).read_text()
    assert 'firmware_dir: str = "/firmware"' in config
    assert 'firmware_c6_dir: str = "/firmware-c6"' in config
    # The release path is gone, not merely unused: a lingering repo setting is how a
    # second distribution channel grows back.
    assert "endpoint_firmware_repo" not in config


def test_the_committed_firmware_images_are_what_the_box_would_flash() -> None:
    """`firmware/dist/` is shipped state, so it has to be internally consistent.

    CI proves the images match the SOURCE (it rebuilds them); nothing but this proves
    the checksum file beside them matches the images, and that file is what the api
    verifies against before writing a bootloader to a panel that has no cable attached
    to it once it is in a bedroom.
    """
    dist = Path(__file__).resolve().parents[2] / "firmware/dist"
    sums = (dist / "SHA256SUMS").read_text().split("\n")
    digests = {
        line.split()[1]: line.split()[0] for line in sums if len(line.split()) == 2
    }
    # Spelled out rather than globbed, because the failure this catches is an image
    # QUIETLY MISSING from the set the api refuses to flash without. It went stale once:
    # `srmodels.bin` joined `dist/` in 0.2.31 and this list did not, and the job never
    # ran to say so — a firmware-only PR did not match the `supervisor` path filter,
    # which now includes `firmware/dist/**` for exactly that reason.
    assert set(digests) == {
        "bootloader.bin",
        "partition-table.bin",
        "ota_data_initial.bin",
        "jbrain-endpoint.bin",
        "srmodels.bin",
    }
    for name, want in digests.items():
        assert hashlib.sha256((dist / name).read_bytes()).hexdigest() == want, name


def test_the_proxy_publishes_its_ca_root_where_the_api_can_read_it() -> None:
    """The api cannot read Caddy's root, and the failure is SILENT.

    Caddy mints its internal CA as root into a directory that also holds the CA private
    key, so it is not world-traversable — correctly. The api runs as uid 1000 and gets
    `[Errno 13] Permission denied`, which `_lan_ca` collapses to "" — the same answer a
    box with no LAN site gives. So every panel was handed the PUBLIC hostname and routed
    its traffic out through Cloudflare and back from three meters away, with nothing
    anywhere saying so.

    Three things have to hold together and none of them fails loudly on its own: the
    script ships in the image, the entrypoint starts it, and it runs in the BACKGROUND —
    Caddy mints the CA lazily when it first serves the LAN site, which is after the
    entrypoint has exec'd, so a one-shot copy would find nothing and a foreground loop
    would never start Caddy at all.
    """
    entrypoint = (DEPLOY / "proxy-entrypoint.sh").read_text()
    runs_it = "/usr/local/bin/proxy-publish-ca.sh &"
    assert runs_it in entrypoint, "must run in the background"
    assert entrypoint.index("proxy-publish-ca.sh") < entrypoint.index("exec caddy run")

    dockerfile = (DEPLOY / "Dockerfile.proxy").read_text()
    assert "deploy/proxy-publish-ca.sh" in dockerfile
    assert "/usr/local/bin/proxy-publish-ca.sh" in dockerfile, "must be chmod +x"

    script = (DEPLOY / "proxy-publish-ca.sh").read_text()
    # The ROOT, never the key: copying a public certificate is safe by definition,
    # and the alternative considered — loosening the mode on the directory — would
    # have exposed a real secret to buy a convenience.
    assert "root.crt" in script
    assert "root.key" not in script, "the private key must never be copied out"
    # Atomic: the api may read this at any moment, and half a PEM validates nothing.
    assert ".tmp" in script and "mv " in script

    root = Path(__file__).resolve().parents[2]
    api_path = root / "backend/src/jbrain/api/endpoint.py"
    assert 'CADDY_ROOT_PUBLISHED = "/data/caddy/lan-root.crt"' in api_path.read_text()


def test_the_sdr_image_starts_with_the_interpreter_debian_actually_ships() -> None:
    """The one thing `docker build` cannot catch, on the one image the owner builds.

    A build runs the RUN layers and never runs `CMD` or `HEALTHCHECK`, so the whole
    import gate can pass on an image that exits the instant it starts: `debian:trixie`
    ships no unversioned `python`, and this file used to sit on `python:3.12-slim`,
    where `python` worked. There is no CI job that starts this container — it is built
    on the box during Ops -> Update — so a regression of that one word surfaces as a
    failed update to an owner with no terminal (CLAUDE.md #10). Asserted as text
    because text is all that exists to assert.
    """
    dockerfile = (DEPLOY / "Dockerfile.sdr").read_text()

    assert 'CMD ["python3", "server.py"]' in dockerfile
    healthcheck = dockerfile[dockerfile.index("\nHEALTHCHECK") :]
    assert '"python3"' in healthcheck
    assert "/healthz" in healthcheck  # the endpoint compose waits on
    # `python` alone, wherever the image would RUN one: the exact regression this
    # guards, and it is invisible until the container is started.
    for line in dockerfile.splitlines():
        if line.startswith(("CMD", "ENTRYPOINT", "HEALTHCHECK")) or '"python' in line:
            assert '"python"' not in line, line


def _sdr_present(tmp_path: Path, devices: list[tuple[str, str]]) -> int:
    """Run update-inner.sh's sdr_present against a fake /sys/bus/usb/devices tree."""
    body = UPDATE.read_text()
    ids_line = next(ln for ln in body.splitlines() if ln.startswith("RTLSDR_USB_IDS="))
    start = body.index("sdr_present() {")
    fn = body[start : body.index("\n}", start) + 2]

    root = tmp_path / "devices"
    for i, (vendor, product) in enumerate(devices):
        entry = root / f"1-{i}"
        entry.mkdir(parents=True, exist_ok=True)
        (entry / "idVendor").write_text(vendor + "\n")
        (entry / "idProduct").write_text(product + "\n")

    script = f"{ids_line}\n{fn}\nSDR_USB_ROOT={root} sdr_present\n"
    return subprocess.run(["sh", "-c", script], check=False).returncode


def test_sdr_present_finds_the_nooelec_dongle(tmp_path: Path) -> None:
    # The real box: a root hub, a wireless receiver, and the NESDR SMArt v5.
    assert (
        _sdr_present(tmp_path, [("1d6b", "0002"), ("046d", "c52b"), ("0bda", "2838")])
        == 0
    )


def test_sdr_present_is_false_with_no_radio(tmp_path: Path) -> None:
    assert _sdr_present(tmp_path, [("1d6b", "0002"), ("046d", "c52b")]) != 0


def test_sdr_present_is_false_on_a_box_without_sysfs(tmp_path: Path) -> None:
    body = UPDATE.read_text()
    ids_line = next(ln for ln in body.splitlines() if ln.startswith("RTLSDR_USB_IDS="))
    start = body.index("sdr_present() {")
    fn = body[start : body.index("\n}", start) + 2]
    script = f"{ids_line}\n{fn}\nSDR_USB_ROOT={tmp_path / 'absent'} sdr_present\n"

    assert subprocess.run(["sh", "-c", script], check=False).returncode != 0


def test_the_shell_usb_id_list_matches_the_python_table() -> None:
    # Two copies of the same fact, in languages that cannot import each other. This is
    # the pin that makes drift fail CI instead of silently disabling the radio.
    shell = next(
        ln for ln in UPDATE.read_text().splitlines() if ln.startswith("RTLSDR_USB_IDS=")
    )
    shell_ids = set(shell.split("=", 1)[1].strip('"').split())

    usb_devices = (
        DEPLOY.parent / "supervisor/src/supervisor/usb_devices.py"
    ).read_text()
    python_ids = set(re.findall(r'"([0-9a-f]{4}:[0-9a-f]{4})":', usb_devices))

    assert shell_ids == python_ids, "the updater's id list drifted from KNOWN_SDR_IDS"


def test_the_sdr_profile_is_enabled_by_hardware_not_by_a_flag_the_owner_must_set() -> (
    None
):
    # The owner has no terminal, so "edit .env" is not an instruction they can follow.
    body = UPDATE.read_text()
    assert 'if sdr_present; then\n  SDR_PROFILE="--profile sdr"' in body


def test_the_sdr_profile_reaches_both_the_build_and_the_recreate() -> None:
    # A profile in `build` but not `up -d` builds an image nothing starts.
    body = UPDATE.read_text()
    # Order among profiles is meaningless to compose; what matters is that the radio
    # reaches BOTH commands. A profile in `build` but not `up -d` builds an image
    # nothing starts.
    assert "compose $TUNNEL_PROFILE $SDR_PROFILE build" in body
    assert "compose $TUNNEL_PROFILE $SDR_PROFILE up -d" in body


def test_the_host_cli_activates_the_same_profile() -> None:
    # Host/PWA parity: an SSH `jbrain restart` must not drop the radio.
    jbrain = (DEPLOY / "jbrain").read_text()
    assert "^SDR_ENABLED=true" in jbrain
    assert "--profile sdr" in jbrain


def test_the_api_is_wired_to_the_sdr_sidecar() -> None:
    # The gap this catches: update-inner.sh wrote SDR_URL into .env, but without this
    # mapping the api never saw it and every capture answered "No SDR on this box"
    # while the sidecar sat there healthy.
    assert "JBRAIN_SDR_URL: ${SDR_URL:-}" in COMPOSE.read_text()


def test_the_sdr_url_default_is_empty_not_a_hostname() -> None:
    # A hardcoded http://sdr:8000 default would turn "this box has no radio" into a DNS
    # failure on first capture. Empty keeps the clean 503 that names the real reason.
    compose = COMPOSE.read_text()
    assert "JBRAIN_SDR_URL: ${SDR_URL:-http" not in compose


def _refresh_lines() -> list[str]:
    return (DEPLOY / "refresh-inner.sh").read_text().splitlines()


def test_the_refresh_pulls_before_it_builds() -> None:
    """The whole point: `rebuild` applies code already on the box, so a fast path that
    did not pull first would rebuild the same source and answer the same question."""
    lines = _refresh_lines()
    fetch = next(i for i, ln in enumerate(lines) if "git -C src fetch" in ln)
    build = next(i for i, ln in enumerate(lines) if "docker compose build" in ln)
    up = next(i for i, ln in enumerate(lines) if "docker compose up -d" in ln)

    assert fetch < build < up


def test_the_refresh_takes_no_ref_only_the_tracked_upstream() -> None:
    """The security property `update` has and this must not lose: a token can ask for
    what a merged PR already put on `main`, and for nothing else. A ref parameter here
    would turn a capability token into remote code execution on the box."""
    assert 'git -C src reset --hard "@{u}"' in (DEPLOY / "refresh-inner.sh").read_text()
    # $1 is the SERVICE and nothing else — it must never reach a git command.
    for line in _refresh_lines():
        if line.strip().startswith("git "):
            assert "$SERVICE" not in line and "$1" not in line


def test_the_refresh_rebuilds_only_the_service_it_was_given() -> None:
    """PARTIAL by design. Refreshing the host helper files or a second service would
    make this a slow update wearing a fast update's name."""
    # Code only: the header comment names what it deliberately does NOT do, and a
    # substring search over prose would match the promise instead of the behavior.
    code = "\n".join(
        line for line in _refresh_lines() if not line.lstrip().startswith("#")
    )

    assert code.count("docker compose build") == 1
    assert code.count("docker compose up -d") == 1
    assert "backup.sh" not in code


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=False
    )


def _fetch_lines(script: str) -> list[str]:
    """The git commands the script uses to bring `src` up to date, in order.

    Read out of the script rather than copied, so this test tracks the deploy path
    instead of a snapshot of it that can quietly diverge."""
    lines = [
        ln.strip()
        for ln in (DEPLOY / script).read_text().splitlines()
        if ln.strip().startswith("git -C src ")
        and ("fetch" in ln or "remote prune" in ln or "reset --hard" in ln)
    ]
    assert lines, script
    return lines


def _stale_directory_ref(tmp_path: Path) -> Path:
    """A box in the state the owner's actually reached: a remote-tracking ref left
    behind under `wave1/`, and a branch named `wave1` now upstream.

    Returns the directory holding `src`, so the script's own `git -C src …` lines run
    against it unmodified."""
    up = tmp_path / "up.git"
    subprocess.run(["git", "init", "-q", "--bare", str(up)], check=True)
    _git(tmp_path, "-C", str(up), "symbolic-ref", "HEAD", "refs/heads/main")

    work = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(up), str(work)], check=True)
    _git(work, "config", "user.email", "t@e.st")
    _git(work, "config", "user.name", "t")
    (work / "f").write_text("v1\n")
    _git(work, "add", "f")
    _git(work, "commit", "-qm", "v1")
    _git(work, "branch", "-M", "main")
    _git(work, "push", "-q", "-u", "origin", "main")
    # The shape that does the damage: a branch UNDER `wave1/`, which makes
    # `refs/remotes/origin/wave1` a DIRECTORY on anything that fetches it.
    _git(work, "push", "-q", "origin", "main:refs/heads/wave1/old-task")

    box = tmp_path / "box"
    box.mkdir()
    subprocess.run(["git", "clone", "-q", str(up), str(box / "src")], check=True)

    # Upstream drops that branch and grows one named `wave1` — the collision. The box
    # never pruned, so it still holds the directory.
    _git(work, "push", "-q", "origin", "--delete", "wave1/old-task")
    (work / "f").write_text("v2\n")
    _git(work, "commit", "-qam", "v2")
    _git(work, "push", "-q", "origin", "main")
    _git(work, "push", "-q", "origin", "main:refs/heads/wave1")
    return box


def test_a_stale_branch_ref_cannot_strand_the_box_on_old_source(tmp_path: Path) -> None:
    """The failure the owner hit: `! [new branch] wave1 -> origin/wave1 (unable to
    update local ref)`, exit 1, and under `set -eu` the update aborts BEFORE the reset —
    so the stack stays on stale source while `origin/main` fetched fine in the same
    command. There is no terminal on that box to run the `git remote prune origin` git
    suggests (CLAUDE.md #10), so the deploy path has to survive it unaided.

    Run against a real repo in that exact state rather than asserting on the text of the
    script, because what matters is the exit code and where `src` ends up."""
    box = _stale_directory_ref(tmp_path)

    # What the box used to run, proving the repo really is in the broken state — the
    # test would pass vacuously against a shape that never collided.
    broken = _git(box, "-C", "src", "fetch", "origin")
    assert broken.returncode != 0
    assert "unable to update local ref" in broken.stderr
    assert (box / "src" / "f").read_text() == "v1\n", "the worktree must still be stale"

    for line in _fetch_lines("update-inner.sh"):
        # `|| true` is the script's own; strip it and demand success from the command
        # itself, except where the script deliberately tolerates a failure.
        tolerant = line.endswith("|| true")
        done = subprocess.run(
            line.removesuffix("|| true").strip(),
            cwd=box,
            shell=True,
            capture_output=True,
            text=True,
            check=False,
        )
        if not tolerant:
            assert done.returncode == 0, f"{line}\n{done.stderr}"

    # ...and the point of all of it: the source actually moved.
    assert (box / "src" / "f").read_text() == "v2\n"
    # The stranded ref is gone too, not merely stepped around. Restricting the refspec
    # alone would have got the update through while leaving the box carrying a tracking
    # ref for a branch deleted upstream long ago — inert, but it is exactly the litter
    # that collided in the first place, and a mirror should hold only what it mirrors.
    left = _git(box, "-C", "src", "for-each-ref", "--format=%(refname)", "refs/remotes")
    assert "wave1" not in left.stdout, left.stdout


def test_the_refresh_survives_the_same_stale_ref(tmp_path: Path) -> None:
    """`refresh` pulls main the same way `update` does, so it strands the box the same
    way. Both were fixed; this is what keeps them fixed together."""
    box = _stale_directory_ref(tmp_path)

    for line in _fetch_lines("refresh-inner.sh"):
        tolerant = line.endswith("|| true")
        done = subprocess.run(
            line.removesuffix("|| true").strip(),
            cwd=box,
            shell=True,
            capture_output=True,
            text=True,
            check=False,
        )
        if not tolerant:
            assert done.returncode == 0, f"{line}\n{done.stderr}"

    assert (box / "src" / "f").read_text() == "v2\n"


def test_the_update_fetches_main_and_nothing_else(tmp_path: Path) -> None:
    """The refspec is pinned to `main` by name.

    Two things ride on it. A box that fetches every branch collects a tracking ref for
    each, which is what made the collision above possible at all — and the security
    property the refresh test names, that a capability token can ask for what a merged
    PR put on `main` and nothing else, is stronger when no other ref is even fetched."""
    for script in ("update-inner.sh", "refresh-inner.sh"):
        want = (
            "git -C src fetch --prune origin "
            '"+refs/heads/main:refs/remotes/origin/main"'
        )
        assert [ln for ln in _fetch_lines(script) if "fetch" in ln] == [want], script


def test_the_restricted_fetch_still_brings_tags(tmp_path: Path) -> None:
    """`update-inner.sh` stamps the image with `git describe --tags`, and the refspec
    was narrowed to `main` — which would be a silent way to lose every tag and turn
    `JBRAIN_GIT_DESCRIBE` into a bare sha for good.

    Git auto-follows tags that point into the objects it just downloaded even under an
    explicit refspec, so this holds; it is pinned because nothing else would notice it
    stopping."""
    up = tmp_path / "up.git"
    subprocess.run(["git", "init", "-q", "--bare", str(up)], check=True)
    _git(tmp_path, "-C", str(up), "symbolic-ref", "HEAD", "refs/heads/main")
    work = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(up), str(work)], check=True)
    _git(work, "config", "user.email", "t@e.st")
    _git(work, "config", "user.name", "t")
    (work / "f").write_text("1\n")
    _git(work, "add", "f")
    _git(work, "commit", "-qm", "v1")
    _git(work, "branch", "-M", "main")
    _git(work, "push", "-q", "-u", "origin", "main")

    box = tmp_path / "box"
    box.mkdir()
    subprocess.run(["git", "clone", "-q", str(up), str(box / "src")], check=True)

    (work / "f").write_text("2\n")
    _git(work, "commit", "-qam", "v2")
    _git(work, "tag", "-a", "v1.2.3", "-m", "rel")
    _git(work, "push", "-q", "origin", "main")
    _git(work, "push", "-q", "origin", "v1.2.3")

    for line in _fetch_lines("update-inner.sh"):
        subprocess.run(
            line.removesuffix("|| true").strip(),
            cwd=box,
            shell=True,
            capture_output=True,
            check=False,
        )

    described = _git(box / "src", "describe", "--tags", "--always", "--dirty")
    assert described.stdout.strip() == "v1.2.3", described.stdout + described.stderr


def test_debug_connect_help_is_not_executable() -> None:
    """The owner's one no-terminal lifeline must not execute its own help text.

    `debug-connect.sh` prints its usage by dumping its leading comment block —
    `awk 'NR > 1 && !/^#/ { exit }'` — which is a nice trick with a sharp edge:
    a help line added WITHOUT a `#` is not documentation, it is executable bash
    at the top of the script. Two such lines shipped in 0.2.50, each of them a
    `scripts/debug-connect.sh panel-settings ...` example, so every invocation
    re-ran the script: infinite recursion, "shell level (1000) too high", and a
    hang. It also silently truncated the help at the first offending line, and
    it broke a deploy before anyone noticed.

    That script is how the owner updates a box they cannot open a terminal on
    (CLAUDE.md #10), so breaking it breaks the recovery path as well as the
    thing being recovered.

    THE FIRST VERSION OF THIS TEST PASSED WITH THE BUG PUT BACK. It asserted
    the help block was "long enough" rather than that nothing in it runs, which
    the offending line satisfied. So this one runs the script and requires it to
    terminate — a recursion is perfectly valid bash, and only behavior catches
    it — with a lexical check beside it to name the cause rather than just time
    out.
    """
    script = Path(__file__).resolve().parents[2] / "scripts" / "debug-connect.sh"

    for i, line in enumerate(script.read_text().splitlines(), start=1):
        bare = line.lstrip()
        assert not bare.startswith("scripts/debug-connect.sh"), (
            f"{script.name} line {i} invokes the script from the script: {line!r}. "
            "A usage example needs a leading '#', or it recurses forever."
        )

    subprocess.run(["bash", "-n", str(script)], check=True)

    # No arguments prints usage and exits, before any token or network work. If
    # anything above `usage()` runs the script again this never returns.
    done = subprocess.run(
        ["bash", str(script)],
        capture_output=True,
        text=True,
        timeout=20,
        stdin=subprocess.DEVNULL,
        env={"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")},
    )
    assert "debug-connect.sh" in done.stdout + done.stderr, (
        "the script produced no usage at all"
    )


# Whisper was retired for Parakeet (docs/plans/PARAKEET_STT_PLAN.md). Its model
# directory and its .env lines are removed by the update itself, because the owner
# has no terminal to do it.


def _whisper_cleanup() -> str:
    text = (DEPLOY / "update-inner.sh").read_text()
    start = text.index("if [ -d whisper-models ]; then")
    end = text.index("\n\n", text.index("WHISPER_(", start))
    return text[start:end] + "\n"


def test_an_update_removes_whisper_leftovers_and_nothing_else(tmp_path: Path) -> None:
    models = tmp_path / "whisper-models"
    models.mkdir()
    (models / "ggml-large-v3-turbo.bin").write_bytes(b"\0" * 64)
    (models / "llama-swap.yaml").write_text("models: {}\n")
    (tmp_path / "local-models").mkdir()
    (tmp_path / ".env").write_text(
        "WHISPER_URL=http://tts-stt:8080/v1\nWHISPER_ENABLED=true\nWHISPER_MODEL=whisper\n"
        "WHISPER_GPU=false\nLOCAL_LLM_ENABLED=true\nBRAIN_TTS_URL=http://tts-stt:8801\n"
    )
    script = tmp_path / "cleanup.sh"
    script.write_text("set -eu\n" + _whisper_cleanup())
    for _ in range(2):  # a no-op the second time, on every later update
        done = subprocess.run(
            ["sh", str(script)],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert done.returncode == 0, done.stderr
    assert not models.exists()
    assert (tmp_path / "local-models").is_dir()
    assert (tmp_path / ".env").read_text() == (
        "LOCAL_LLM_ENABLED=true\nBRAIN_TTS_URL=http://tts-stt:8801\n"
    )


def test_nothing_still_provisions_or_launches_whisper() -> None:
    assert not (DEPLOY / "whisper-config.sh").exists()
    assert not (DEPLOY.parent / "scripts" / "whisper-setup.sh").exists()
    assert "enable-whisper" not in (DEPLOY / "jbrain").read_text()
    entrypoint = (DEPLOY / "tts-stt" / "entrypoint.sh").read_text()
    assert "llama-swap" not in entrypoint
    assert "whisper-server" not in (DEPLOY / "Dockerfile.tts-stt").read_text()
    compose = (DEPLOY / "docker-compose.yml").read_text()
    assert "WHISPER_" not in compose and "whisper-models" not in compose


def test_tts_stt_health_is_its_own_server_not_the_base_images_llama_swap() -> None:
    """2026-12-22: once whisper's llama-swap stopped running, the base image's own
    HEALTHCHECK (curl :8080) failed, and Ops showed "tts-stt down" while it served."""
    tts = yaml.safe_load(COMPOSE.read_text())["services"]["tts-stt"]
    test = tts["healthcheck"]["test"]
    probe = " ".join(test)
    assert test[1] == "python3" and "http://localhost:8801/healthz" in probe
    assert ":8080" not in probe
    assert '"/healthz"' in (DEPLOY / "tts-stt" / "tts_server.py").read_text()


# --- the on-box engine: Gufo, the only one (deploy/local-engine.sh) -----------------
#
# The standard `local-llm` gateway and the Pooled `flash-next` engine are retired. Every
# path that starts the engine goes through deploy/local-engine.sh, which these exercise
# against a fake `docker` that records every call.

LOCAL_ENGINE = DEPLOY / "local-engine.sh"
GUFO_ID = "qwen4-35b-a3b-v35-gufo"
_GUFO_INSTALLED = {
    "gufo_catalog": "yes",
    "env_file": f'LOCAL_LLM_ENABLED=true\nLOCAL_MODELS=["{GUFO_ID}"]\n',
}


def _fake_docker(tmp_path: Path) -> Path:
    """A `docker` that logs its argv and answers from the environment: any call
    containing $DOCKER_FAIL fails; `ps` (compose's, or a label lookup) lists a container
    for each service in $DOCKER_RUNNING; `container inspect` finds the names in
    $DOCKER_CONTAINERS; `image inspect -f` sizes the images in $DOCKER_IMAGES (2 GiB
    each); the Gufo catalog read prints $DOCKER_GUFO_CATALOG (`no` by default), and the
    queue reads $DOCKER_QUEUED / $DOCKER_REMOVING; the image's next Gufo is
    $DOCKER_NEXT."""
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    fake = bindir / "docker"
    fake.write_text(
        "#!/bin/sh\n"
        'echo "$*" >> "$DOCKER_LOG"\n'
        'if [ -n "$DOCKER_FAIL" ]; then\n'
        '  case "$*" in *"$DOCKER_FAIL"*) exit "${DOCKER_FAIL_CODE:-1}" ;; esac\n'
        "fi\n"
        'case "$*" in "ps "*|*" ps "*)\n'
        "  for s in $DOCKER_RUNNING; do\n"
        '    case "$*" in *" $s"|*"service=$s") echo "id-$s" ;; esac\n'
        "  done ;;\n"
        "esac\n"
        'case "$*" in "container inspect "*)\n'
        '  case " $DOCKER_CONTAINERS " in *" $3 "*) exit 0 ;; esac\n'
        "  exit 1 ;;\n"
        "esac\n"
        'case "$*" in "image inspect -f "*)\n'
        '  case " $DOCKER_IMAGES " in *" $5 "*) echo 2147483648; exit 0 ;; esac\n'
        "  exit 1 ;;\n"
        "esac\n"
        'case "$*" in *"ENGINE=gufo"*"python -c"*)\n'
        '  echo "${DOCKER_GUFO_CATALOG-no}" ;;\n'
        "esac\n"
        'case "$*" in "run "*"gufo-next-source.txt") echo "$DOCKER_NEXT" ;; esac\n'
        'case "$*" in *"local-provision-ids"*) echo "$DOCKER_QUEUED" ;; esac\n'
        'case "$*" in *"local-remove-ids"*) echo "$DOCKER_REMOVING" ;; esac\n'
        "exit 0\n"
    )
    fake.chmod(0o755)
    return bindir


def _run_engine(
    tmp_path: Path,
    body: str,
    *,
    fail: str = "",
    fail_code: str = "1",
    gufo_catalog: str = "no",
    running: str = "",
    containers: str = "",
    images: str = "",
    queued: str = "",
    removing: str = "",
    next_build: str = "",
    env_file: str = "LOCAL_LLM_ENABLED=true\n",
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    bindir = _fake_docker(tmp_path)
    log = tmp_path / "docker.log"
    log.write_text("")
    (tmp_path / ".env").write_text(env_file)
    env = {
        **os.environ,
        "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}",
        "DOCKER_LOG": str(log),
        "DOCKER_FAIL": fail,
        "DOCKER_FAIL_CODE": fail_code,
        "DOCKER_GUFO_CATALOG": gufo_catalog,
        "DOCKER_RUNNING": running,
        "DOCKER_CONTAINERS": containers,
        "DOCKER_IMAGES": images,
        "DOCKER_NEXT": next_build,
        "DOCKER_QUEUED": queued,
        "DOCKER_REMOVING": removing,
        # The release's memory-settle wait, collapsed for a test.
        "LOCAL_ENGINE_SETTLE_S": "3",
        "LOCAL_ENGINE_POLL_S": "0",
    }
    proc = subprocess.run(
        ["sh", "-c", f"set -eu\n. {LOCAL_ENGINE}\n{body}"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return proc, [ln for ln in log.read_text().splitlines() if ln]


def _idx(calls: list[str], needle: str) -> int:
    return next(i for i, c in enumerate(calls) if needle in c)


def _ups(calls: list[str]) -> list[str]:
    return [c for c in calls if c.startswith("compose") and " up " in f" {c} "]


def _assert_never_starts_a_retired_engine(calls: list[str]) -> None:
    for c in calls:
        if c.startswith("compose"):
            assert "local-llm" not in c and "flash-next" not in c, c


def test_the_engine_read_is_always_gufo(tmp_path: Path) -> None:
    """The CLI normalizes a stored `standard` or `flash-next`; an old api image or a DB
    blip answering anything else still means Gufo — there is no other engine."""
    proc, calls = _run_engine(tmp_path, "local_engine_read")
    assert proc.stdout.strip() == "gufo"
    assert any("python -m jbrain.cli local-engine" in c for c in calls)


def test_a_ready_gufo_starts_and_is_recorded_as_effective(tmp_path: Path) -> None:
    proc, calls = _run_engine(
        tmp_path, 'local_engine_start 1\necho "STARTED=$LOCAL_ENGINE_STARTED"'
    )
    assert proc.returncode == 0, proc.stderr
    assert "STARTED=gufo" in proc.stdout
    started = _idx(calls, "compose --profile gufo up -d --no-build gufo")
    recorded = _idx(calls, "jbrain.cli set-local-engine-effective gufo")
    assert started < recorded and "--reason" not in calls[recorded]
    assert all("--no-build" in c for c in _ups(calls)), _ups(calls)
    _assert_never_starts_a_retired_engine(calls)


def test_no_gufo_starts_nothing_and_says_so(tmp_path: Path) -> None:
    """No fallback: a box without a Gufo model runs no local engine, and the log the
    owner reads in the PWA says why."""
    proc, calls = _run_engine(
        tmp_path, 'local_engine_start ""\necho "STARTED=[$LOCAL_ENGINE_STARTED]"'
    )
    assert proc.returncode == 0, proc.stderr
    assert "STARTED=[]" in proc.stdout
    assert "no on-box engine started" in proc.stdout
    assert "Settings -> On-box models" in proc.stdout
    assert _ups(calls) == []
    recorded = calls[_idx(calls, "set-local-engine-effective gufo")]
    assert "--reason" in recorded and "not installed or has no image" in recorded


def test_a_gufo_that_fails_to_start_is_reported_with_no_fallback(
    tmp_path: Path,
) -> None:
    proc, calls = _run_engine(
        tmp_path, "local_engine_start 1", fail="up -d --no-build gufo"
    )
    assert proc.returncode != 0
    assert "did not start" in proc.stdout
    recorded = calls[_idx(calls, "set-local-engine-effective gufo")]
    assert "did not start" in recorded
    assert len(_ups(calls)) == 1
    _assert_never_starts_a_retired_engine(calls)


def test_a_failed_effective_write_does_not_fail_the_start(tmp_path: Path) -> None:
    proc, _ = _run_engine(
        tmp_path,
        'local_engine_start 1\necho "STARTED=$LOCAL_ENGINE_STARTED"',
        fail="set-local-engine-effective",
    )
    assert proc.returncode == 0, proc.stderr
    assert "STARTED=gufo" in proc.stdout
    assert "could not record gufo" in proc.stdout


@pytest.mark.parametrize("retired", ["local-llm", "flash-next"])
def test_a_running_retired_engine_is_released_and_removed_before_gufo_starts(
    tmp_path: Path, retired: str
) -> None:
    """The first update after the retirement finds the old engine serving. Its models
    are released through the `local-llm` alias, it is stopped and left to settle, and
    only then removed — by its compose labels, since the file no longer names it."""
    proc, calls = _run_engine(tmp_path, "local_engine_start 1", running=retired)
    assert proc.returncode == 0, proc.stderr
    unload = _idx(calls, "jbrain.cli local-llm-unload")
    stop = _idx(calls, f"stop -t 30 id-{retired}")
    rm = _idx(calls, f"rm -f id-{retired}")
    start = _idx(calls, "up -d --no-build gufo")
    assert unload < stop < rm < start
    lookups = [c for c in calls if c.startswith("ps -aq")]
    assert lookups and all(
        "label=com.docker.compose.project=jbrain" in c for c in lookups
    )
    # The fake keeps reporting it running, so the bounded wait must give up — loudly.
    assert "not settled" in proc.stdout
    assert f"removed a retired engine's container (id-{retired})" in proc.stdout


def test_retiring_removes_the_old_images_job_containers_and_config(
    tmp_path: Path,
) -> None:
    models = tmp_path / "local-models"
    models.mkdir()
    (models / "llama-swap.flash-next.yaml").write_text("models: {}\n")
    (models / "llama-swap.gufo.yaml").write_text("models: {}\n")
    proc, calls = _run_engine(
        tmp_path,
        "local_engine_retire",
        containers="jbrain-flash-next-perplexity",
        images="jbrain2-local-llm:local jbrain2-flash-next:local",
    )
    assert proc.returncode == 0, proc.stderr
    assert "rm -f jbrain-flash-next-perplexity" in calls
    assert "rm -f jbrain-gufo-probe-llama" not in calls
    for image in ("jbrain2-local-llm:local", "jbrain2-flash-next:local"):
        assert f"image rm -f {image}" in calls
        assert f"removed the retired engine image {image} (freed 2 GB)" in proc.stdout
    assert not (models / "llama-swap.flash-next.yaml").exists()
    assert (models / "llama-swap.gufo.yaml").exists()
    assert not any("gufo" in c and "rm" in c for c in calls)


def test_retiring_is_a_quiet_no_op_on_a_clean_box(tmp_path: Path) -> None:
    proc, calls = _run_engine(tmp_path, "local_engine_retire")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == ""
    assert not any(c.startswith(("rm ", "stop ", "image rm")) for c in calls), calls
    assert not any("local-llm-unload" in c for c in calls)


def test_a_failed_retire_step_never_fails_the_caller(tmp_path: Path) -> None:
    proc, _ = _run_engine(
        tmp_path,
        "local_engine_retire\necho survived",
        running="local-llm",
        images="jbrain2-local-llm:local",
        fail="rm",
    )
    assert proc.returncode == 0, proc.stderr
    assert "survived" in proc.stdout
    assert "could not remove the retired engine image" in proc.stdout


def test_the_update_unload_waits_for_coder_inside_the_running_api(
    tmp_path: Path,
) -> None:
    """The in-flight count answers on loopback only, so the waiting unload runs in the
    api itself (`exec`), and nothing else runs when it succeeds."""
    proc, calls = _run_engine(tmp_path, "local_engine_unload_for_update")
    assert proc.returncode == 0, proc.stderr
    assert calls[0] == (
        "compose exec -T api python -m jbrain.cli local-llm-unload --wait-for-coder"
    )
    assert not any("compose run" in c for c in calls)


@pytest.mark.parametrize(
    ("fail", "code"),
    [("--wait-for-coder", "2"), ("exec -T api", "1")],
    ids=["old-image-argparse", "api-down"],
)
def test_the_update_unload_falls_back_to_the_plain_unload(
    tmp_path: Path, fail: str, code: str
) -> None:
    """Phase 2 runs the OLD api image, whose CLI exits 2 on --wait-for-coder; a down api
    fails the exec. Either way the models are still released, without the wait."""
    proc, calls = _run_engine(
        tmp_path, "local_engine_unload_for_update", fail=fail, fail_code=code
    )
    assert proc.returncode == 0, proc.stderr
    plain = "compose run --rm --no-deps -T api python -m jbrain.cli local-llm-unload"
    assert plain in calls
    assert f"exit {code}" in proc.stdout


def test_a_failed_update_unload_is_reported(tmp_path: Path) -> None:
    """The caller logs "unload skipped" on a non-zero return."""
    proc, calls = _run_engine(
        tmp_path,
        'local_engine_unload_for_update || echo "UNLOAD-FAILED"',
        fail="local-llm-unload",
    )
    assert proc.returncode == 0, proc.stderr
    assert "UNLOAD-FAILED" in proc.stdout
    assert not any("rm -sf" in c for c in calls)


def test_an_engine_name_alone_is_not_readiness(tmp_path: Path) -> None:
    proc, calls = _run_engine(
        tmp_path, 'local_engine_start gufo\necho "STARTED=[$LOCAL_ENGINE_STARTED]"'
    )
    assert "STARTED=[]" in proc.stdout
    assert _ups(calls) == []


@pytest.mark.parametrize(
    ("catalog", "answer"),
    [("yes", "yes"), ("no", "no"), ("", "unknown"), ("Traceback ...", "unknown")],
)
def test_gufo_detection_is_tri_state(tmp_path: Path, catalog: str, answer: str) -> None:
    """A failed catalog read is `unknown`, never `no` — callers delete on `no`."""
    proc, calls = _run_engine(
        tmp_path, 'local_engine_answer "a b"', gufo_catalog=catalog
    )
    assert proc.stdout.strip() == answer
    # The program is multi-line, so its argv spans several log lines.
    logged = "\n".join(calls)
    assert "IDS=a b" in logged and "ENGINE=gufo" in logged
    # Only an entry whose engine IS gufo counts: q8e, the weights base Gufo reads, keeps
    # `engine: "flash-next"` in the catalog, and must never read as a Gufo install.
    assert '"engine", "") == engine' in logged


def test_an_empty_roster_is_a_clean_no_without_a_container_run(tmp_path: Path) -> None:
    proc, calls = _run_engine(tmp_path, 'local_engine_answer ""')
    assert proc.stdout.strip() == "no"
    assert calls == []


def test_gufo_is_ready_only_with_a_model_and_an_image(tmp_path: Path) -> None:
    ready, _ = _run_engine(tmp_path, "local_engine_ready", **_GUFO_INSTALLED)
    assert ready.stdout.strip() == "1"
    no_image, _ = _run_engine(
        tmp_path, "local_engine_ready", fail="image inspect", **_GUFO_INSTALLED
    )
    assert no_image.stdout.strip() == ""
    no_model, _ = _run_engine(tmp_path, "local_engine_ready", gufo_catalog="no")
    assert no_model.stdout.strip() == ""


def test_installed_ids_come_from_the_automation_written_roster(tmp_path: Path) -> None:
    proc, _ = _run_engine(
        tmp_path,
        "local_engine_installed_ids",
        env_file=f'LOCAL_MODELS=["qwen4-35b-a3b-q8e","{GUFO_ID}"]\n',
    )
    assert proc.stdout.split() == ["qwen4-35b-a3b-q8e", GUFO_ID]


def test_no_helper_up_can_build_an_image() -> None:
    """Pinned on the text as well as the behavior: a later `up` added without
    --no-build would reintroduce the unbounded build on the install path."""
    text = LOCAL_ENGINE.read_text()
    ups = [
        ln
        for ln in text.splitlines()
        if "docker compose" in ln and " up " in ln and not ln.lstrip().startswith("#")
    ]
    assert ups and all("--no-build" in ln for ln in ups), ups


def test_the_library_names_no_retired_engine_service_to_compose() -> None:
    """`docker compose ... local-llm` fails outright now the service is gone (and an
    `|| true` would swallow it): the retired engines are reached by label only."""
    commands = [
        ln
        for ln in LOCAL_ENGINE.read_text().splitlines()
        if "docker compose" in ln and not ln.lstrip().startswith("#")
    ]
    assert commands
    for ln in commands:
        assert "local-llm " not in f"{ln} ".replace("local-llm-unload", "")
        assert "flash-next" not in ln


# local_engine_select: the update's engine decision, run against the fake docker.

_SELECT = 'local_engine_select\necho "E=$ENGINE S=$SELECTED_ENGINE G=$GUFO_READY"'


def test_select_builds_gufo_when_installed(tmp_path: Path) -> None:
    proc, calls = _run_engine(tmp_path, _SELECT, **_GUFO_INSTALLED)
    assert proc.returncode == 0, proc.stderr
    assert "E=gufo S=gufo G=1" in proc.stdout
    assert any("compose --profile gufo build gufo" in c for c in calls)
    assert not any("image rm" in c or "volume rm" in c for c in calls)


def test_select_builds_for_a_queued_install_and_says_it_cannot_serve_yet(
    tmp_path: Path,
) -> None:
    """Queued (weights not yet downloaded): build now so the image is ready when the
    sync lands them."""
    proc, calls = _run_engine(
        tmp_path, _SELECT, gufo_catalog="yes", queued=GUFO_ID, fail="image inspect"
    )
    assert proc.returncode == 0, proc.stderr
    assert any("build gufo" in c for c in calls)
    assert "G=" in proc.stdout and "G=1" not in proc.stdout
    assert "no on-box engine runs until it is" in proc.stdout


def test_select_never_builds_for_a_model_queued_for_removal(tmp_path: Path) -> None:
    proc, calls = _run_engine(tmp_path, _SELECT, removing=GUFO_ID, **_GUFO_INSTALLED)
    assert proc.returncode == 0, proc.stderr
    assert not any("build gufo" in c for c in calls)


def test_select_on_a_box_without_gufo_drops_its_image_and_cache(tmp_path: Path) -> None:
    proc, calls = _run_engine(
        tmp_path, _SELECT, env_file='LOCAL_MODELS=["gpt-oss-120b"]\n'
    )
    assert proc.returncode == 0, proc.stderr
    assert "E=gufo S=gufo G=" in proc.stdout
    assert not any("build" in c for c in calls)
    assert any("image rm jbrain2-gufo:local" in c for c in calls)
    assert any("volume rm jbrain_gufo_cache" in c for c in calls)
    assert "Gufo is not installed" in proc.stdout


def test_select_leaves_the_image_alone_when_the_catalog_read_fails(
    tmp_path: Path,
) -> None:
    proc, calls = _run_engine(
        tmp_path, _SELECT, gufo_catalog="", env_file=f"LOCAL_MODELS={GUFO_ID}\n"
    )
    assert proc.returncode == 0, proc.stderr
    assert not any("image rm" in c or "volume rm" in c for c in calls), "unknown != no"
    assert not any("build gufo" in c for c in calls)


def test_select_survives_a_failed_build(tmp_path: Path) -> None:
    proc, _ = _run_engine(tmp_path, _SELECT, fail="build gufo", **_GUFO_INSTALLED)
    assert proc.returncode == 0, proc.stderr
    assert "did not build" in proc.stdout


# The next Gufo, built beside the current one (GUFO_ENGINE_PLAN G8).

_NEXT_SOURCE = "c887aed9 perf: upstream's own commit"
_NEXT_BUILD = "build --target with-next -t jbrain2-gufo:local"


def _marker(tmp_path: Path, text: str | None = None) -> Path:
    marker = tmp_path / "local-models" / "gufo-next.txt"
    marker.parent.mkdir(exist_ok=True)
    if text is not None:
        marker.write_text(text)
    return marker


def test_the_next_gufo_is_built_after_the_current_one_and_offered(
    tmp_path: Path,
) -> None:
    marker = _marker(tmp_path)
    proc, calls = _run_engine(
        tmp_path,
        _SELECT + '\necho "built:$GUFO_BUILT."',
        next_build=_NEXT_SOURCE,
        **_GUFO_INSTALLED,
    )
    assert proc.returncode == 0, proc.stderr
    assert _idx(calls, "compose --profile gufo build gufo") < _idx(calls, _NEXT_BUILD)
    assert marker.read_text() == f"{_NEXT_SOURCE}\n"
    assert "built:1." in proc.stdout


def test_a_next_gufo_that_does_not_build_leaves_the_current_one(tmp_path: Path) -> None:
    """The engine every box runs is ready all the same, the api is told there is no
    other to choose, and the next update can keep this engine up."""
    marker = _marker(tmp_path, "an older next build\n")
    proc, _ = _run_engine(
        tmp_path,
        _SELECT + '\necho "built:$GUFO_BUILT."',
        fail="with-next",
        **_GUFO_INSTALLED,
    )
    assert proc.returncode == 0, proc.stderr
    assert "G=1" in proc.stdout and "built:1." in proc.stdout
    assert "the next Gufo did not build" in proc.stdout
    assert not marker.exists()


def test_a_failed_current_build_keeps_whatever_its_old_image_holds(
    tmp_path: Path,
) -> None:
    marker = _marker(tmp_path)
    proc, calls = _run_engine(
        tmp_path,
        _SELECT,
        fail="compose --profile gufo build",
        next_build=_NEXT_SOURCE,
        **_GUFO_INSTALLED,
    )
    assert proc.returncode == 0, proc.stderr
    assert not any(_NEXT_BUILD in c for c in calls), "it would replace the old image"
    assert marker.exists()


def test_no_next_gufo_is_offered_while_the_image_is_being_built(tmp_path: Path) -> None:
    """An updater that dies mid-build has moved the tag off the image that had it."""
    _marker(tmp_path, _NEXT_SOURCE)
    proc, _ = _run_engine(
        tmp_path,
        "LOCAL_ENGINE_BUILD_RUNNER=seen\nseen() { ls local-models; }\n_le_build_images",
    )
    assert proc.returncode == 0, proc.stderr
    assert "gufo-next.txt" not in proc.stdout


def test_uninstalling_gufo_drops_the_next_builds_marker(tmp_path: Path) -> None:
    marker = _marker(tmp_path, _NEXT_SOURCE)
    proc, _ = _run_engine(tmp_path, _SELECT)
    assert proc.returncode == 0, proc.stderr
    assert not marker.exists()


@pytest.mark.parametrize(
    ("next_build", "restarts"), [("", True), (_NEXT_SOURCE, False)]
)
def test_a_rebuild_that_lost_the_next_gufo_has_the_api_go_back(
    tmp_path: Path, next_build: str, restarts: bool
) -> None:
    """Otherwise the gateway would start a program the image no longer has."""
    _marker(tmp_path, _NEXT_SOURCE)
    config = tmp_path / "local-models" / "llama-swap.gufo.yaml"
    config.write_text("cmd: gufo-next serve\n")
    _, calls = _run_engine(
        tmp_path,
        "local_engine_rebuild",
        running="gufo",
        next_build=next_build,
        **_GUFO_INSTALLED,
    )
    assert any(c == "compose restart api" for c in calls) is restarts
    if restarts:
        assert _idx(calls, "compose restart api") < _idx(calls, "up -d --no-build")


def test_a_refresh_whose_next_gufo_failed_alone_still_succeeds(tmp_path: Path) -> None:
    """The current engine rebuilt and serves, as the update counts it; only the WARNING
    says the next one can not be chosen."""
    _marker(tmp_path, _NEXT_SOURCE)
    proc, _ = _run_engine(
        tmp_path,
        'local_engine_rebuild && echo "rc:0." || echo "rc:$?."',
        fail="with-next",
        running="gufo",
        **_GUFO_INSTALLED,
    )
    assert "rc:0." in proc.stdout, proc.stdout + proc.stderr
    assert "the next Gufo did not build" in proc.stdout


def test_the_marker_is_the_file_the_api_reads() -> None:
    engine = (DEPLOY.parent / "backend/src/jbrain/llm/engine.py").read_text()
    assert 'GUFO_NEXT_MARKER = "gufo-next.txt"' in engine
    assert "local-models/gufo-next.txt" in LOCAL_ENGINE.read_text()


# update-inner.sh's wiring of the helpers.


def test_the_update_releases_and_removes_the_engine_before_the_build() -> None:
    lines = _update_lines()
    unload = _cmd_idx(lines, "local_engine_unload_for_update")
    remove = _cmd_idx(lines, "docker compose --profile gufo rm -sf gufo")
    wait = _cmd_idx(lines, "docker compose --profile gufo ps -q gufo")
    retire = _call_idx(lines, "local_engine_retire")
    build = _cmd_idx(lines, "compose $TUNNEL_PROFILE $SDR_PROFILE build")
    assert None not in (unload, remove, wait, retire, build)
    assert unload < remove < wait < retire < build  # type: ignore[operator]


def test_every_update_cleans_up_the_retired_engines_whether_or_not_hosting_is_on() -> (
    None
):
    """The owner has no terminal: the update itself removes the old engines."""
    lines = _update_lines()
    retire = _call_idx(lines, "local_engine_retire")
    assert retire is not None
    gate = next(
        i
        for i, ln in enumerate(lines)
        if ln.startswith("if grep -q '^LOCAL_LLM_ENABLED")
    )
    end = next(i for i in range(gate, len(lines)) if lines[i] == "fi")
    assert retire > end, "outside the hosting gate"
    orphans = _cmd_idx(lines, "sh src/deploy/prune-orphans.sh")
    assert orphans is not None and retire < orphans, (
        "release and remove them before the orphan sweep force-removes them unreleased"
    )


def test_the_update_has_no_standard_gateway_work_left() -> None:
    """The floating rebuild, smoke test, rollback, auto-update and Fast-Qwen-loads patch
    were all the standard gateway's; their CLI subcommands are gone from the api."""
    text = (DEPLOY / "update-inner.sh").read_text()
    commands = "\n".join(
        ln for ln in text.splitlines() if not ln.lstrip().startswith("#")
    )
    for gone in (
        "local-llm-smoketest",
        "local-llm-auto-update",
        "local-llm-patch-restore-checkpoint",
        "LOCAL_LLM_PATCH_RESTORE_CHECKPOINT",
        "AUTO_UPDATE_ON",
        "SMOKE_TIMEOUT_S",
        "pause_api",
        "release_models",
        "flash-next",
        "--profile local-llm",
        "up -d local-llm",
        "build local-llm",
        '"$ENGINE" = standard',
    ):
        assert gone not in commands, gone


def test_the_update_bounds_every_helper_call() -> None:
    text = (DEPLOY / "update-inner.sh").read_text()
    assert 'LOCAL_ENGINE_RUNNER="run_bounded $TOGGLE_TIMEOUT_S"' in text
    assert 'LOCAL_ENGINE_UNLOAD_RUNNER="run_bounded $UNLOAD_TIMEOUT_S"' in text
    assert 'LOCAL_ENGINE_BUILD_RUNNER="run_bounded $PULL_TIMEOUT_S"' in text


def test_the_update_selects_after_the_image_build_and_before_the_recreate() -> None:
    lines = _update_lines()
    select = next(
        i for i, ln in enumerate(lines) if ln.strip() == "local_engine_select"
    )
    build = _cmd_idx(lines, "compose $TUNNEL_PROFILE $SDR_PROFILE build")
    up = _cmd_idx(lines, "compose $TUNNEL_PROFILE $SDR_PROFILE up -d")
    assert build is not None and up is not None
    assert build < select < up, (
        "select after the api image is rebuilt (it answers the catalog reads), inside "
        "the quiesced window"
    )
    assert 'if [ -n "$LOCAL_LLM_RUNNING" ]' in lines[select - 1]


def test_the_update_builds_the_engine_nowhere_but_the_helper() -> None:
    text = (DEPLOY / "update-inner.sh").read_text()
    commands = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]
    assert not any("gufo" in ln and " build" in ln for ln in commands)
    assert not any("up -d gufo" in ln for ln in commands)


def test_the_update_brings_the_engine_back_after_the_sync() -> None:
    lines = _update_lines()
    sync = _cmd_idx(lines, "sh src/deploy/local-models-sync.sh")
    start = next(
        i
        for i, ln in enumerate(lines)
        if ln.strip().startswith('local_engine_start "$_ready_final"')
    )
    ready = next(
        i
        for i, ln in enumerate(lines)
        if ln.strip() == '_ready_final="$(local_engine_ready)"'
    )
    assert sync is not None and sync < ready < start, (
        "readiness is re-read after the sync, so weights it just landed start now"
    )


def test_the_profile_set_is_rederived_from_the_new_compose_file() -> None:
    lines = _update_lines()
    copy = _cmd_idx(lines, 'cp "src/deploy/$f" "$f.new"')
    derives = [
        i
        for i, ln in enumerate(lines)
        if ln.startswith('ALL_PROFILES="$(docker compose')
    ]
    quiesce = _call_idx(lines, "quiesce_stack")
    assert copy is not None and quiesce is not None
    assert any(copy < i < quiesce for i in derives)


def test_the_sync_starts_the_engine_through_the_helper_outside_an_update() -> None:
    text = (DEPLOY / "local-models-sync.sh").read_text()
    commands = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]
    assert not any("--profile local-llm" in ln for ln in commands)
    assert ". src/deploy/local-engine.sh" in text
    assert 'local_engine_start "$(local_engine_ready)"' in text


def test_the_sync_renders_and_removes_gufo_s_own_config_by_its_own_answer() -> None:
    lines = _logical_lines((DEPLOY / "local-models-sync.sh").read_text())
    render = [ln for ln in lines if "llama_swap_config --engine gufo" in ln]
    assert render and all("--user 0" in ln for ln in render)
    assert not any("--engine flash-next" in ln for ln in lines)
    text = (DEPLOY / "local-models-sync.sh").read_text()
    assert 'gufo_answer="$(local_engine_answer "$ids")"' in text
    assert text.index('if [ "$gufo_answer" = yes ]; then') < text.index(
        "llama_swap_config --engine gufo"
    )
    assert text.index('if [ "$gufo_answer" = no ]') < text.index(
        'rm -f -- "$PWD/local-models/llama-swap.gufo.yaml"'
    )


def test_the_sync_no_longer_repoints_the_chat_model() -> None:
    """Every served model is Gufo's now, which the engine routes; the old activation
    only ever applied to a standard-engine model."""
    text = (DEPLOY / "local-models-sync.sh").read_text()
    assert "local-activate" not in text
    assert "LOCAL_ENGINE_ALTERNATIVES" not in text


def test_the_sync_finds_a_retired_model_s_weights_in_a_quant_folder(
    tmp_path: Path,
) -> None:
    """A download keeps the repo's layout, so a retired model's .gguf can sit a folder
    down (`<id>/UD-Q4_K_XL/`): it still counts as present and is pruned."""
    text = (DEPLOY / "local-models-sync.sh").read_text()
    block = text[
        text.index("retire_present=''") : text.index('[ -n "$retire_present" ]')
    ]
    nested = tmp_path / "local-models" / "qwen4-35b-a3b" / "UD-Q4_K_XL"
    nested.mkdir(parents=True)
    (nested / "a-00001-of-00002.gguf").write_bytes(b"x")
    (tmp_path / "local-models" / "qwen3.5-4b").mkdir()
    proc = subprocess.run(
        [
            "sh",
            "-c",
            f'set -eu\nretired="qwen4-35b-a3b qwen3.5-4b qwen3.8-flash-next"\n'
            f'current=""\n{block}\necho "P=$retire_present"',
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout.strip() == "P= qwen4-35b-a3b"


def _run_orphan_subtraction(
    tmp_path: Path,
    *,
    current: str,
    requested: str = "",
    removing: str = "",
    orphans: str = "orphaned-bases:qwen4-35b-a3b-q8e",
    on_disk: tuple[str, ...] = (),
    queues_read: str = "1",
) -> tuple[list[str], str, str]:
    """The sync from the hidden-base check through the set difference, with a fake
    catalog that prints `orphans` for any reader set. Returns the final ids, the remove
    set and the argv the catalog was asked with."""
    text = (DEPLOY / "local-models-sync.sh").read_text()
    start = text.index('requested="$(drop_ids "$requested" "$retired")"')
    end = text.index("\nfi\n", text.index('if [ -s "$remove_file" ]', start)) + 4
    for d in on_disk:
        folder = tmp_path / "local-models" / d / "UD-Q4_K_XL"
        folder.mkdir(parents=True)
        (folder / "w.gguf").write_bytes(b"x")
    script = (
        _sync_fns("drop_ids")
        + 'say() { echo "SAY $*"; }\n'
        + 'catalog() { echo "$*" > catalog.args; printf \'%s\\n\' "$ORPHANS"; }\n'
        + f"requested='{requested}'\nremoving='{removing}'\ncurrent='{current}'\n"
        + f"queues_read='{queues_read}'\n"
        + "reco=''\nretired='qwen4-35b-a3b'\nretire_present=''\ndeclined_file=none\n"
        + _sync_fns("read_declined")
        + text[start:end]
        + '\necho "IDS=$ids"\necho "REMOVE=$(tr \'\\n\' \' \' < "$remove_file")"\n'
    )
    out = subprocess.run(
        ["sh", "-eu", "-c", script],
        cwd=tmp_path,
        env={**os.environ, "ORPHANS": orphans},
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    lines = out.splitlines()
    ids = next(ln for ln in lines if ln.startswith("IDS=")).removeprefix("IDS=").split()
    remove = next(ln for ln in lines if ln.startswith("REMOVE=")).removeprefix(
        "REMOVE="
    )
    args_file = tmp_path / "catalog.args"
    return ids, remove.strip(), args_file.read_text() if args_file.exists() else ""


@pytest.mark.skipif(shutil.which("sh") is None, reason="no POSIX sh available")
def test_an_orphaned_hidden_base_is_subtracted_and_pruned(tmp_path: Path) -> None:
    """A box that ran q8e as the Pooled model and never installed the Gufo Qwen4: ~44
    GiB nothing serves, hidden from the PWA: the sync retires it like a retired
    id."""
    ids, remove, args = _run_orphan_subtraction(
        tmp_path, current="qwen4-35b-a3b-q8e\nqwen3.8-flash-next-gufo"
    )
    assert ids == ["qwen3.8-flash-next-gufo"]
    assert remove == "qwen4-35b-a3b-q8e"
    assert args.split()[:3] == ["-m", "jbrain.llm.local_catalog", "--orphaned-bases"]
    assert sorted(args.split()[3:]) == ["qwen3.8-flash-next-gufo", "qwen4-35b-a3b-q8e"]


@pytest.mark.skipif(shutil.which("sh") is None, reason="no POSIX sh available")
def test_an_orphaned_base_only_on_disk_is_still_pruned(tmp_path: Path) -> None:
    _, remove, _ = _run_orphan_subtraction(
        tmp_path, current="", on_disk=("qwen4-35b-a3b-q8e",)
    )
    assert remove == "qwen4-35b-a3b-q8e"


@pytest.mark.skipif(shutil.which("sh") is None, reason="no POSIX sh available")
@pytest.mark.parametrize(
    ("current", "requested"),
    [("qwen4-35b-a3b-q8e\nqwen4-35b-a3b-v35-gufo", ""), ("qwen4-35b-a3b-q8e", GUFO_ID)],
    ids=["reader-installed", "reader-queued"],
)
def test_a_base_with_a_reader_installed_or_queued_stays(
    tmp_path: Path, current: str, requested: str
) -> None:
    """The catalog answers by the readers it is handed: with the Gufo Qwen4 installed or
    queued it names no orphan, and the sync must ask with that reader."""
    ids, remove, args = _run_orphan_subtraction(
        tmp_path, current=current, requested=requested, orphans="orphaned-bases:"
    )
    assert "qwen4-35b-a3b-q8e" in ids and remove == ""
    assert GUFO_ID in args.split()


@pytest.mark.skipif(shutil.which("sh") is None, reason="no POSIX sh available")
def test_a_reader_queued_for_removal_does_not_keep_its_base(tmp_path: Path) -> None:
    _, _, args = _run_orphan_subtraction(
        tmp_path, current=f"qwen4-35b-a3b-q8e\n{GUFO_ID}", removing=GUFO_ID
    )
    assert GUFO_ID not in args.split()


@pytest.mark.skipif(shutil.which("sh") is None, reason="no POSIX sh available")
@pytest.mark.parametrize(
    "answer", ["", "Traceback (most recent call last):", "qwen4-35b-a3b-q8e", "]"]
)
def test_a_failed_orphan_read_retires_nothing(tmp_path: Path, answer: str) -> None:
    ids, remove, _ = _run_orphan_subtraction(
        tmp_path, current="qwen4-35b-a3b-q8e", orphans=answer
    )
    assert ids == ["qwen4-35b-a3b-q8e"] and remove == ""


@pytest.mark.skipif(shutil.which("sh") is None, reason="no POSIX sh available")
def test_a_failed_queue_read_retires_no_base(tmp_path: Path) -> None:
    """A failed install-queue read can hide a queued Gufo Qwen4, the reader that keeps
    the base: pruning then would cost a 44 GiB download, so the check waits for a good
    read."""
    ids, remove, args = _run_orphan_subtraction(
        tmp_path, current="qwen4-35b-a3b-q8e", queues_read=""
    )
    assert ids == ["qwen4-35b-a3b-q8e"] and remove == "" and args == ""


@pytest.mark.skipif(shutil.which("sh") is None, reason="no POSIX sh available")
def test_a_failed_queue_read_is_told_apart_from_an_empty_queue() -> None:
    text = (DEPLOY / "local-models-sync.sh").read_text()
    for cli in ("local-provision-ids", "local-remove-ids"):
        line = next(ln for ln in text.splitlines() if f"jbrain.cli {cli}" in ln)
        assert "|| true" not in line, cli
    assert "queues_read=''" in text and 'if [ -n "$queues_read" ]; then' in text


@pytest.mark.skipif(shutil.which("sh") is None, reason="no POSIX sh available")
@pytest.mark.parametrize("rc", [0, 1])
def test_the_queue_reads_run_under_set_eu_and_flag_a_failure(
    tmp_path: Path, rc: int
) -> None:
    """The real step-1 lines, against a docker that prints an id and exits `rc`: a clean
    read keeps the id, a failed one keeps nothing and clears `queues_read`, and neither
    aborts the script."""
    text = (DEPLOY / "local-models-sync.sh").read_text()
    start = text.index("queues_read=1\n")
    end = text.index("\n", text.index("|| { removing=''; queues_read=''; }")) + 1
    script = (
        f"docker() {{ echo qwen4-35b-a3b-v35-gufo; return {rc}; }}\n"
        + text[start:end]
        + 'echo "R=$requested Q=$queues_read"\n'
    )
    out = subprocess.run(
        ["sh", "-eu", "-c", script], capture_output=True, text=True, check=True
    ).stdout
    want = "R=qwen4-35b-a3b-v35-gufo Q=1" if rc == 0 else "R= Q="
    assert out.strip().splitlines()[-1] == want


def test_a_queue_that_was_not_read_is_not_cleared() -> None:
    text = (DEPLOY / "local-models-sync.sh").read_text()
    gate = text.index("# 8b.")
    clears = text.index("local-provision-clear", gate)
    assert 'if [ -n "$queues_read" ]; then' in text[gate:clears]


@pytest.mark.skipif(shutil.which("sh") is None, reason="no POSIX sh available")
def test_stray_output_before_the_orphan_answer_is_ignored(tmp_path: Path) -> None:
    _, remove, _ = _run_orphan_subtraction(
        tmp_path,
        current="qwen4-35b-a3b-q8e",
        orphans="warning: something\norphaned-bases:qwen4-35b-a3b-q8e",
    )
    assert remove == "qwen4-35b-a3b-q8e"


@pytest.mark.skipif(shutil.which("sh") is None, reason="no POSIX sh available")
def test_an_orphan_the_box_never_had_is_not_retired(tmp_path: Path) -> None:
    """Keeps the routine fast path: an empty remove set on a box without the base."""
    _, remove, _ = _run_orphan_subtraction(tmp_path, current=GUFO_ID)
    assert remove == ""


def test_the_first_enable_script_builds_and_starts_only_gufo() -> None:
    text = (DEPLOY.parent / "scripts" / "local-llm-setup.sh").read_text()
    commands = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]
    assert not any("--profile local-llm" in ln for ln in commands)
    assert 'local_engine_start "$(local_engine_ready)"' in text
    gate = text.index('if local_engine_any "${IDS[*]}"; then')
    assert gate < text.index("docker compose --profile gufo build gufo")


def _run_first_enable(
    tmp_path: Path, *args: str, gufo: str = "yes"
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """scripts/local-llm-setup.sh against a fake docker whose catalog adds the Gufo
    Qwen4's base on --with-bases, recommends nothing, and answers the Gufo check with
    `gufo`."""
    install = tmp_path / "opt"
    (install / "src" / "deploy").mkdir(parents=True)
    (install / ".env").write_text("JBRAIN_FOO=1\n")
    (install / "src" / "deploy" / "local-engine.sh").symlink_to(LOCAL_ENGINE)
    for stub in ("oom-hardening.sh", "download-local-weights.sh"):
        (install / "src" / "deploy" / stub).write_text("exit 0\n")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    log = tmp_path / "docker.log"
    (bindir / "docker").write_text(
        "#!/bin/sh\n"
        'echo "$*" >> "$DOCKER_LOG"\n'
        'case "$*" in\n'
        '  *"ENGINE=gufo"*"python -c"*) echo "$GUFO" ;;\n'
        '  *"recommended_ids"*) echo "" ;;\n'
        f'  *"--with-bases {GUFO_ID}"*) echo "qwen4-35b-a3b-q8e {GUFO_ID}" ;;\n'
        '  *"--with-bases "*) shift 10; echo "$*" ;;\n'
        '  *"-m jbrain.llm.local_catalog "*) echo \'[{"id": "x"}]\' ;;\n'
        "esac\n"
        "exit 0\n"
    )
    (bindir / "chown").write_text("#!/bin/sh\nexit 0\n")
    for tool in ("docker", "chown"):
        (bindir / tool).chmod(0o755)
    log.write_text("")
    proc = subprocess.run(
        ["bash", str(DEPLOY.parent / "scripts" / "local-llm-setup.sh"), *args],
        env={
            **os.environ,
            "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}",
            "JBRAIN_INSTALL_DIR": str(install),
            "DOCKER_LOG": str(log),
            "GUFO": gufo,
        },
        capture_output=True,
        text=True,
        check=False,
    )
    return proc, [ln for ln in log.read_text().splitlines() if ln]


_NEEDS_SETUP_TOOLS = pytest.mark.skipif(
    shutil.which("bash") is None or shutil.which("flock") is None,
    reason="needs bash and flock",
)


@_NEEDS_SETUP_TOOLS
def test_the_first_enable_installs_the_base_and_renders_gufo_s_config(
    tmp_path: Path,
) -> None:
    proc, calls = _run_first_enable(tmp_path, GUFO_ID)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    manifest = _idx(calls, f"-m jbrain.llm.local_catalog qwen4-35b-a3b-q8e {GUFO_ID}")
    assert _idx(calls, f"--with-bases {GUFO_ID}") < manifest
    assert not any(c.endswith("llama_swap_config /data/local-models") for c in calls)
    gufo = _idx(calls, "llama_swap_config --engine gufo /data/local-models")
    assert manifest < gufo < _idx(calls, "compose --profile gufo build gufo")
    env = (tmp_path / "opt" / ".env").read_text()
    assert f'LOCAL_MODELS=["qwen4-35b-a3b-q8e", "{GUFO_ID}"]' in env


@_NEEDS_SETUP_TOOLS
def test_the_first_enable_renders_no_gufo_config_without_a_gufo_model(
    tmp_path: Path,
) -> None:
    proc, calls = _run_first_enable(tmp_path, "some-model", gufo="no")
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert 'LOCAL_MODELS=["some-model"]' in (tmp_path / "opt" / ".env").read_text()
    assert not any("llama_swap_config" in c or "build gufo" in c for c in calls)


@_NEEDS_SETUP_TOOLS
def test_the_first_enable_with_nothing_recommended_asks_for_an_id(
    tmp_path: Path,
) -> None:
    proc, calls = _run_first_enable(tmp_path)
    assert proc.returncode == 1
    assert "recommends no model" in proc.stderr and GUFO_ID in proc.stderr
    assert not any("local_catalog --with-bases" in c for c in calls)


def test_the_setup_scripts_name_no_retired_model() -> None:
    for name in ("local-llm-setup.sh",):
        text = (DEPLOY.parent / "scripts" / name).read_text()
        for retired in (
            "qwen3.5-0.8b",
            "qwen3.5-4b",
            "qwen3-vl-30b",
            "qwen3.8-flash-next ",
        ):
            assert retired not in text, (name, retired)


def test_every_coder_model_default_is_the_backend_s() -> None:
    """A box whose .env lacks JCODE_MODEL falls back to this. A retired id there is a
    model no install path brings back, so the External LLM endpoint would ask for
    nothing it serves."""
    root = DEPLOY.parent
    want = re.search(
        r'^JCODE_DEFAULT_MODEL = "([^"]+)"',
        (root / "backend" / "src" / "jbrain" / "config.py").read_text(),
        re.M,
    )
    assert want is not None
    defaults = re.findall(r"\$\{JCODE_MODEL:-([^}]+)\}", COMPOSE.read_text())
    assert defaults == [want[1]], defaults


def test_the_host_cli_never_names_a_retired_engine_profile() -> None:
    text = (DEPLOY / "jbrain").read_text()
    commands = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]
    assert not any("local-llm" in ln and "--profile" in ln for ln in commands)
    # `up` would build the engine on the spot: it joins only status/logs/restart/down.
    up = next(ln for ln in commands if "up -d" in ln and "docker compose" in ln)
    assert "ENGINE_PROFILE" not in up


def test_the_mtp_graft_waits_for_any_engine_still_running() -> None:
    # Gufo maps q8e's shard 1 through its link; a leftover retired engine maps it too.
    text = (DEPLOY / "local-models-sync.sh").read_text()
    assert "for svc in gufo local-llm flash-next; do" in text


def test_the_compose_file_has_only_the_gufo_engine() -> None:
    doc = yaml.safe_load((DEPLOY / "docker-compose.yml").read_text())
    services = doc["services"]
    for gone in ("local-llm", "flash-next", "gufo-probe-llama"):
        assert gone not in services
    for svc in services.values():
        assert "jbrain2-local-llm" not in str(svc.get("image", ""))
        assert "jbrain2-flash-next" not in str(svc.get("image", ""))
    # The api still reaches the engine by the old hostname.
    assert services["gufo"]["networks"]["internal"]["aliases"] == ["local-llm"]
    assert (
        "http://local-llm:8080/v1"
        in services["api"]["environment"]["JBRAIN_LOCAL_LLM_URL"]
    )


def test_the_retired_engines_build_inputs_are_gone() -> None:
    for name in (
        "Dockerfile.local-llm",
        "Dockerfile.flash-next",
        "apply-llama-patches.sh",
        "apply-llama-image-floor.sh",
        "ensure-build-tools.sh",
        "chat-templates",
    ):
        assert not (DEPLOY / name).exists(), name
    assert not list((DEPLOY / "patches").glob("0001-*.patch"))
    assert (DEPLOY / "patches" / "gufo").is_dir()


# --- refresh / rebuild of the ENGINE service ----------------------------------------


def _run_oneservice(
    tmp_path: Path, script: str, service: str, **kw: str
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Run a one-service deploy script against the fake docker, from an install dir
    whose `src` is this checkout (it sources src/deploy/local-engine.sh)."""
    (tmp_path / "src").symlink_to(DEPLOY.parent)
    return _run_engine(tmp_path, f"exec sh {DEPLOY / script} {service}", **kw)


def test_rebuilding_the_serving_engine_brings_it_back(tmp_path: Path) -> None:
    proc, calls = _run_oneservice(
        tmp_path, "rebuild-inner.sh", "gufo", running="gufo", **_GUFO_INSTALLED
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    unload = _idx(calls, "local-llm-unload")
    stop = _idx(calls, "stop gufo")
    build = _idx(calls, "--profile gufo build gufo")
    create = _idx(calls, "up --no-start --no-build gufo")
    back = _idx(calls, "up -d --no-build gufo")
    assert unload < stop < build < create < back
    assert all("--no-build" in c for c in _ups(calls)), _ups(calls)


def test_the_up_check_counts_a_crash_looping_engine(tmp_path: Path) -> None:
    """`--status running` alone missed a restarting (crash-looping) engine, which then
    re-took its memory under the build. It is released and stopped like a running one,
    and a retired engine's lookup uses the same states."""
    proc, calls = _run_oneservice(
        tmp_path, "rebuild-inner.sh", "gufo", running="gufo", **_GUFO_INSTALLED
    )
    assert proc.returncode == 0, proc.stderr
    checks = [c for c in calls if " ps -q " in f" {c} " or "status=running" in c]
    assert checks
    for c in checks:
        for state in ("running", "paused", "restarting"):
            assert f"status {state}" in c or f"status={state}" in c, c


def test_rebuilding_a_stopped_engine_never_starts_it(tmp_path: Path) -> None:
    proc, calls = _run_oneservice(tmp_path, "rebuild-inner.sh", "gufo")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert any("--profile gufo build gufo" in c for c in calls)
    assert any("up --no-start --no-build gufo" in c for c in calls)
    assert not any(" up -d " in f" {c} " for c in calls)
    assert "left created and stopped" in proc.stdout


def test_a_failed_engine_build_still_brings_the_engine_back(tmp_path: Path) -> None:
    proc, calls = _run_oneservice(
        tmp_path,
        "rebuild-inner.sh",
        "gufo",
        running="gufo",
        fail="build gufo",
        **_GUFO_INSTALLED,
    )
    assert proc.returncode != 0
    assert any("up -d --no-build gufo" in c for c in calls)
    assert "keeping its previous image" in proc.stdout


@pytest.mark.parametrize("script", ["refresh-inner.sh", "rebuild-inner.sh"])
@pytest.mark.parametrize("retired", ["local-llm", "flash-next"])
def test_a_retired_engine_is_refused_before_any_docker_call(
    tmp_path: Path, script: str, retired: str
) -> None:
    if script == "refresh-inner.sh":
        lines = (DEPLOY / script).read_text().splitlines()
        refuse = next(
            i for i, ln in enumerate(lines) if ln.strip() == "local-llm|flash-next)"
        )
        fetch = next(i for i, ln in enumerate(lines) if "docker compose build" in ln)
        assert refuse < fetch
        return
    proc, calls = _run_oneservice(tmp_path, script, retired)
    assert proc.returncode != 0
    assert "retired engine" in proc.stdout
    assert calls == []


def test_a_non_engine_rebuild_is_unchanged(tmp_path: Path) -> None:
    proc, calls = _run_oneservice(tmp_path, "rebuild-inner.sh", "api")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "compose build api" in calls
    assert "compose up -d api" in calls


@pytest.mark.parametrize("script", ["refresh-inner.sh", "rebuild-inner.sh"])
def test_the_engine_takes_the_quiesced_path_before_any_plain_up(script: str) -> None:
    lines = [
        ln
        for ln in (DEPLOY / script).read_text().splitlines()
        if not ln.lstrip().startswith("#")
    ]
    branch = next(i for i, ln in enumerate(lines) if ln.strip() == "gufo)")
    engine = next(i for i, ln in enumerate(lines) if "local_engine_rebuild" in ln)
    plain = next(i for i, ln in enumerate(lines) if "docker compose up -d" in ln)
    assert branch < engine < plain
    if script == "refresh-inner.sh":
        reset = next(i for i, ln in enumerate(lines) if "reset --hard" in ln)
        assert reset < branch, "the pulled local-engine.sh is the one sourced"


def test_rebuild_refuses_comfyui(tmp_path: Path) -> None:
    # Its image compiles a ROCm runtime with every core, and `up -d` would start it
    # even if the owner switched it off: only the quiesced update builds it.
    proc, calls = _run_oneservice(tmp_path, "rebuild-inner.sh", "comfyui")
    assert proc.returncode != 0
    assert "Ops → Update" in proc.stdout
    assert not any("compose build" in c or "compose up" in c for c in calls), calls


def test_refresh_refuses_comfyui_before_any_build() -> None:
    lines = (DEPLOY / "refresh-inner.sh").read_text().splitlines()
    refuse = next(i for i, ln in enumerate(lines) if ln.strip() == "comfyui)")
    leave = next(
        i for i, ln in enumerate(lines) if i > refuse and ln.strip() == "exit 1"
    )
    build = next(i for i, ln in enumerate(lines) if "docker compose build" in ln)
    assert refuse < leave < build


# --- the periodic base-image refresh -----------------------------------------


def _refresh_due(tmp_path: Path, stamp: str | None) -> bool:
    """Run the script's own refresh-due block under sh, against a fake deploy dir."""
    text = (DEPLOY / "update-inner.sh").read_text()
    block = text[
        text.index('BASE_REFRESH_STATE="') : text.index("base_refresh_enabled() {")
    ]
    state = tmp_path / ".jbrain-base-refresh"
    state.unlink(missing_ok=True)
    if stamp is not None:
        state.write_text(stamp)
    run = subprocess.run(
        ["sh", "-c", f"set -eu\n{block}\nbase_refresh_due"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert run.returncode in (0, 1), run.stderr
    return run.returncode == 0


def test_base_refresh_runs_weekly(tmp_path: Path) -> None:
    """Without it, OS security fixes in the Docker bases never reach the box: a plain
    build reuses the first-pulled base forever, and the owner has no shell to pull."""
    now = int(datetime.now(UTC).timestamp())
    assert _refresh_due(tmp_path, None), "a box that never refreshed is due"
    assert not _refresh_due(tmp_path, str(now - 86400))
    assert _refresh_due(tmp_path, str(now - 8 * 86400))
    assert _refresh_due(tmp_path, "garbage"), "an unreadable stamp must not block it"


def test_base_refresh_has_no_env_switch() -> None:
    """The owner runs the box with no terminal (CLAUDE.md #10): the off switch is the
    PWA setting, read through the api image, never a `.env` key."""
    text = (DEPLOY / "update-inner.sh").read_text()
    assert "BASE_IMAGE_REFRESH" not in text
    assert "python -m jbrain.cli base-image-refresh" in text


def _run_refresh(
    tmp_path: Path,
    build_pull_rc: int = 0,
    toggle_rc: int = 0,
    plain_build_fails: int = 0,
) -> tuple[list[str], int | None]:
    """Run the real refresh-and-build block with a fake `docker` that logs its argv."""
    text = (DEPLOY / "update-inner.sh").read_text()
    rules = text[text.index('BASE_REFRESH_STATE="') :]
    rules = rules[: rules.index("# Free the on-box LLM engine's memory")]
    start = text.index('echo "[update] building images')
    build = text.index("$SDR_PROFILE build; then", text.index("# Always:"))
    end = text.index("\nfi\n", build) + 3
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    fake = bin_dir / "docker"
    fake.write_text(
        "#!/bin/sh\n"
        'echo "$*" >> "$DOCKER_LOG"\n'
        'case "$*" in\n'
        '  *"base-image-refresh"*) exit "$TOGGLE_RC" ;;\n'
        '  *"config --services"*) printf "api\\nworker\\ndb\\ntts-stt\\nproxy\\n" ;;\n'
        '  *"build --pull"*) exit "$BUILD_PULL_RC" ;;\n'
        '  "compose build")\n'
        '    n=$(cat "$DOCKER_LOG.fails" 2>/dev/null || echo 0)\n'
        '    if [ "$n" -lt "$PLAIN_BUILD_FAILS" ]; then\n'
        '      echo $((n + 1)) > "$DOCKER_LOG.fails"; exit 100\n'
        "    fi ;;\n"
        "esac\n"
    )
    fake.chmod(0o755)
    log = tmp_path / "docker.log"
    log.unlink(missing_ok=True)
    (tmp_path / "docker.log.fails").unlink(missing_ok=True)
    state = tmp_path / ".jbrain-base-refresh"
    state.unlink(missing_ok=True)
    script = (
        "set -eu\nTUNNEL_PROFILE= SDR_PROFILE= JBRAIN_GIT_DESCRIBE=t\n"
        "BASE_REFRESH_TIMEOUT_S=1 TOGGLE_TIMEOUT_S=1 BUILD_RETRY_WAIT_S=0\n"
        'run_bounded() { shift; "$@"; }\n'
        f"{rules + text[start:end]}\n"
    )
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "DOCKER_LOG": str(log),
        "BUILD_PULL_RC": str(build_pull_rc),
        "TOGGLE_RC": str(toggle_rc),
        "PLAIN_BUILD_FAILS": str(plain_build_fails),
    }
    run = subprocess.run(
        ["sh", "-c", script], cwd=tmp_path, env=env, capture_output=True, text=True
    )
    assert run.returncode == 0, run.stdout + run.stderr
    stamp = int(state.read_text()) if state.exists() else None
    return log.read_text().splitlines(), stamp


def test_base_refresh_rebuilds_our_images_only_and_always_builds(
    tmp_path: Path,
) -> None:
    """Image-only services (db, cloudflared, the embedder) must not move on a floating
    tag with no smoke test and no rollback, and tts-stt's base is a floating llama-swap
    stack; a plain build must still follow, for tts-stt and as the fallback."""
    calls, stamp = _run_refresh(tmp_path)

    (pull,) = [c for c in calls if "build --pull" in c]
    # `build` on an image-only service is a no-op; tts-stt is what must be absent.
    assert pull.split()[3:] == ["api", "worker", "db", "proxy"]
    assert not any(c.startswith("compose pull") or " pull " in f" {c} " for c in calls)
    assert calls[-1].split() == ["compose", "build"]
    assert stamp is not None and stamp >= int(datetime.now(UTC).timestamp()) - 60


def test_a_failed_refresh_still_deploys_and_backs_off_a_day(tmp_path: Path) -> None:
    """A registry outage must cost a skipped refresh, not a failed deploy — and a base
    that now breaks a Dockerfile must not cost every update a failed rebuild."""
    calls, stamp = _run_refresh(tmp_path, build_pull_rc=1)

    assert calls[-1].split() == ["compose", "build"]
    now = int(datetime.now(UTC).timestamp())
    # Due again in about a day (weekly interval → stamped six days back).
    assert stamp is not None and abs((now - stamp) - 6 * 86400) < 60


def test_the_owner_turns_the_refresh_off_in_settings(tmp_path: Path) -> None:
    """Exit 3 from the api's setting read is the owner's "off": no fresh-base rebuild,
    no stamp (so turning it back on refreshes at the next update), still a build."""
    calls, stamp = _run_refresh(tmp_path, toggle_rc=3)

    assert not any("build --pull" in c for c in calls)
    assert calls[-1].split() == ["compose", "build"]
    assert stamp is None


@pytest.mark.parametrize("rc", [1, 2, 124, 143])
def test_an_unreadable_setting_reads_as_on(tmp_path: Path, rc: int) -> None:
    """A crash or compose error (1), an api image older than the command (argparse's 2)
    or a timed-out read (124, busybox's 143) must not freeze the bases again — that is
    the problem the refresh exists to fix."""
    calls, _stamp = _run_refresh(tmp_path, toggle_rc=rc)

    assert any("build --pull" in c for c in calls)


def test_cloudflared_is_pinned_at_or_above_the_emsign_fix() -> None:
    """cloudflared before 2026.10.2 trusts eight eMudhra intermediates whose keys are
    compromised (Cloudflare, 2026-10-20). The tunnel carries every remote request the
    owner makes, so the pin must never drop back below the fix."""
    compose = yaml.safe_load((DEPLOY / "docker-compose.yml").read_text())
    image = compose["services"]["cloudflared"]["image"]
    tag = image.rsplit(":", 1)[1]
    assert re.fullmatch(r"\d{4}\.\d+\.\d+", tag), f"pin a release, not {tag!r}"
    assert tuple(int(p) for p in tag.split(".")) >= (2026, 10, 2)


def _retire_kvslots_fn() -> str:
    text = (DEPLOY / "local-models-sync.sh").read_text()
    start = text.index("retire_kvslots() {")
    return text[start : text.index("\n}\n", start) + 3]


def test_sync_retires_the_kvslot_folder_on_every_path() -> None:
    # Gufo reads no slot file, so the folder is disk nothing reads. The no-change fast
    # path exits early, so it must clear it too, or an Update never frees the box.
    lines = (DEPLOY / "local-models-sync.sh").read_text().splitlines()
    calls = [i for i, ln in enumerate(lines) if ln.strip() == "retire_kvslots"]
    fast_exit = next(i for i, ln in enumerate(lines) if "skipping re-download" in ln)
    render = max(
        i
        for i, ln in enumerate(lines)
        if "llama_swap_config" in ln and "--check" not in ln
    )
    assert any(fast_exit < c < fast_exit + 3 for c in calls), "fast path must clear it"
    assert any(c > render for c in calls), (
        "the full sync must clear it after its render"
    )
    # Root never follows an api-controlled link (the api owns these paths).
    fn = _retire_kvslots_fn()
    assert '[ ! -L "$kv" ]' in fn and '[ ! -L "$models" ]' in fn


def _say() -> str:
    return "say() { printf '%s\\n' \"$*\"; }\n"


def test_retire_kvslots_removes_the_folder_and_is_quiet_without_one(
    tmp_path: Path,
) -> None:
    script = _say() + _retire_kvslots_fn() + "retire_kvslots\necho done\n"
    (tmp_path / "local-models").mkdir()
    kv = tmp_path / "local-models" / ".kvslots" / "qwen4-35b-a3b"
    kv.mkdir(parents=True)
    (kv / "abc.kvslot").write_bytes(b"x")
    for _ in range(2):
        got = subprocess.run(
            ["sh", "-eu", "-c", script], cwd=tmp_path, capture_output=True, text=True
        )
        assert got.returncode == 0 and got.stdout.strip().endswith("done"), got.stderr
        assert not (tmp_path / "local-models" / ".kvslots").exists()


def test_retire_kvslots_never_follows_a_link(tmp_path: Path) -> None:
    script = _say() + _retire_kvslots_fn() + "retire_kvslots\n"
    (tmp_path / "local-models").mkdir()
    target = tmp_path / "elsewhere"
    target.mkdir()
    (target / "keep").write_bytes(b"x")
    (tmp_path / "local-models" / ".kvslots").symlink_to(target)
    got = subprocess.run(
        ["sh", "-eu", "-c", script], cwd=tmp_path, capture_output=True, text=True
    )
    assert got.returncode == 0, got.stderr
    assert (target / "keep").exists()


# --- an uninstalled recommended model stays uninstalled -----------------------


def _sync_fns(*names: str) -> str:
    text = (DEPLOY / "local-models-sync.sh").read_text()
    out = []
    for name in names:
        start = text.index(f"{name}() {{")
        out.append(text[start : text.index("\n}\n", start) + 3])
    return "".join(out)


def _sh(script: str, cwd: Path) -> str:
    got = subprocess.run(
        ["sh", "-eu", "-c", script], cwd=cwd, capture_output=True, text=True
    )
    assert got.returncode == 0, got.stderr
    return got.stdout


def test_the_recommended_set_skips_a_model_the_owner_uninstalled(
    tmp_path: Path,
) -> None:
    # 2026-12-05: gpt-oss-120b and Qwen3-VL were uninstalled, the queue cleared, and the
    # next sync re-added both from the recommended set and re-downloaded ~95 GB.
    fns = _sync_fns("drop_ids", "read_declined", "write_declined")
    declined = tmp_path / ".local-models-uninstalled"
    script = (
        fns
        + 'write_declined "$F" "gpt-oss-120b qwen3-vl-30b"\n'
        + 'drop_ids "qwen3-vl-30b gpt-oss-120b new-reco" "$(read_declined "$F")"\n'
    ).replace("$F", str(declined))
    assert _sh(script, tmp_path).split() == ["new-reco"]
    assert declined.read_text().split() == ["gpt-oss-120b", "qwen3-vl-30b"]


def test_installing_a_declined_model_again_takes_it_off_the_list(
    tmp_path: Path,
) -> None:
    fns = _sync_fns("drop_ids", "read_declined", "write_declined")
    declined = tmp_path / ".local-models-uninstalled"
    declined.write_text("gpt-oss-120b\nqwen3-vl-30b\n")
    script = (
        fns
        + 'kept="$(drop_ids "$(read_declined "$F") coder" "gpt-oss-120b")"\n'
        + 'write_declined "$F" "$kept"\n'
    ).replace("$F", str(declined))
    _sh(script, tmp_path)
    assert declined.read_text().split() == ["coder", "qwen3-vl-30b"]


def test_the_declined_file_lives_where_only_root_writes() -> None:
    # Root runs the sync and the api owns local-models: a file (or its temp file) there
    # could be swapped for a link that root then writes through, e.g. onto .env.
    text = (DEPLOY / "local-models-sync.sh").read_text()
    assert 'declined_file="$PWD/.local-models-uninstalled"' in text
    assert "local-models/.uninstalled" not in text


def test_a_declined_write_keeps_only_catalog_ids(tmp_path: Path) -> None:
    fns = _sync_fns("drop_ids", "read_declined", "write_declined")
    declined = tmp_path / ".local-models-uninstalled"
    script = (fns + 'write_declined "$F" "ok-id ../bad Bad x;y"\n').replace(
        "$F", str(declined)
    )
    _sh(script, tmp_path)
    assert declined.read_text().split() == ["ok-id"]
    assert [p.name for p in tmp_path.iterdir()] == [declined.name]


def test_the_sync_filters_reco_and_records_removals_before_clearing() -> None:
    lines = (DEPLOY / "local-models-sync.sh").read_text().splitlines()

    def at(needle: str) -> int:
        return next(i for i, ln in enumerate(lines) if needle in ln)

    assert at('reco="$(drop_ids "$reco" "$declined")"') < at('union="$(printf')
    # A retired id still queued for install is not "present", so only this keeps it out.
    drop_retired = 'requested="$(drop_ids "$requested" "$retired")"'
    assert at('retired="$(catalog') < at(drop_retired) < at('union="$(printf')
    assert at('write_declined "$declined_file"') < at("local-remove-clear")


@pytest.mark.skipif(shutil.which("sh") is None, reason="no POSIX sh available")
def test_a_retired_model_reaches_the_remove_set_one_id_per_line(tmp_path: Path) -> None:
    # `retire_present` is " a b"; written as one line it matched no id, so a retired
    # model still in LOCAL_MODELS was neither subtracted nor pruned (qwen3.8-27b-mtp).
    text = (DEPLOY / "local-models-sync.sh").read_text()
    start = text.index("{ printf '%s\\n' \"$removing\"")
    block = text[start : text.index("\n", text.index('> "$remove_file"', start))]
    script = (
        "removing='coder'\nretire_present=' a b'\nremove_file=out\n"
        + block
        + "\ncat out\n"
    )
    assert _sh(script, tmp_path).split() == ["a", "b", "coder"]


# --- coder-probe (deploy/coder/coder_probe.py, CODER_SESSIONS_PLAN.md C0) -----------
#
# The supervisor parses ONLY the probe's last stdout line, as untrusted JSON, so that
# line's shape is a contract between the image and the supervisor. These run the real
# script with a fake `npm` that lays down a fake `vite`: no network, no Node.

CODER_PROBE = DEPLOY / "coder" / "coder_probe.py"
PROBE_KEYS = {
    "ok",
    "npm_ci_s",
    "build_s",
    "dmesg_head",
    "cgroup",
    "pids_limit_held",
    "error",
}


def _probe(
    tmp_path: Path, npm_rc: int = 0, vite_rc: int = 0, pids: str = "0"
) -> list[str]:
    fixture, cache, fakes = tmp_path / "fixture", tmp_path / "cache", tmp_path / "fakes"
    for d in (fixture, cache, fakes):
        d.mkdir()
    (fixture / "package.json").write_text("{}")
    (cache / "index").write_text("x")
    npm = fakes / "npm"
    # Proves the offline flag and the copied cache reach npm, then lays down vite.
    npm.write_text(
        "#!/bin/sh\n"
        'echo "npm noise" >&2\n'
        '[ "$1 $2" = "ci --offline" ] || exit 9\n'
        '[ -f "$npm_config_cache/index" ] || exit 8\n'
        "mkdir -p node_modules/.bin\n"
        f"printf '#!/bin/sh\\necho built\\nexit {vite_rc}\\n' "
        "> node_modules/.bin/vite\n"
        "chmod +x node_modules/.bin/vite\n"
        f"exit {npm_rc}\n"
    )
    npm.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{fakes}:{os.environ['PATH']}",
        "CODER_PROBE_FIXTURE": str(fixture),
        "CODER_PROBE_NPM_CACHE": str(cache),
        "CODER_PROBE_PIDS": pids,
    }
    result = subprocess.run(
        ["python3", "-I", str(CODER_PROBE)],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert "npm noise" in result.stderr and "npm noise" not in result.stdout
    return result.stdout.splitlines()


def test_coder_probe_prints_exactly_one_json_line(tmp_path: Path) -> None:
    import json

    lines = _probe(tmp_path)
    assert len(lines) == 1, "anything but the result belongs on stderr"
    result = json.loads(lines[0])
    assert set(result) == PROBE_KEYS
    assert result["ok"] is True and result["error"] is None
    assert isinstance(result["npm_ci_s"], float) and isinstance(
        result["build_s"], float
    )
    assert result["pids_limit_held"] is None, "CODER_PROBE_PIDS=0 skips the check"


def test_coder_probe_reports_a_failed_step(tmp_path: Path) -> None:
    import json

    result = json.loads(_probe(tmp_path, npm_rc=1)[-1])
    assert result["ok"] is False and result["error"] == "npm exited 1"
    assert result["npm_ci_s"] is None and result["build_s"] is None


def test_coder_probe_reports_a_failed_build(tmp_path: Path) -> None:
    import json

    result = json.loads(_probe(tmp_path, vite_rc=2)[-1])
    assert result["ok"] is False and result["error"] == "vite exited 2"
    assert isinstance(result["npm_ci_s"], float) and result["build_s"] is None


def test_coder_probe_with_no_pids_limit_says_it_did_not_hold(tmp_path: Path) -> None:
    import json

    # Unlimited here, so all eight spawn: the probe must say the limit did NOT hold
    # rather than claim a containment it never saw.
    result = json.loads(_probe(tmp_path, pids="8")[-1])
    assert result["pids_limit_held"] is False


def test_coder_image_installs_the_probe_where_the_supervisor_runs_it() -> None:
    dockerfile = (DEPLOY / "Dockerfile.coder").read_text()
    assert "COPY deploy/coder/coder_probe.py /usr/local/bin/coder-probe" in dockerfile
    assert "/opt/coder/fixture" in dockerfile
    # Every base and copied image is pinned by digest, and OpenCode by checksum.
    refs = re.findall(r"^(?:ARG BASE=|COPY --from=)(\S+)", dockerfile, re.M)
    images = [r for r in refs if ":" in r]  # `--from=opencode` is a build stage
    assert len(images) >= 2
    for ref in images:
        assert "@sha256:" in ref, f"{ref} is not pinned by digest"
    assert re.search(r"^ARG OPENCODE_SHA256=[0-9a-f]{64}$", dockerfile, re.M)
    assert "sha256sum -c" in dockerfile
    lock = (DEPLOY / "coder" / "fixture" / "package-lock.json").read_text()
    assert '"lockfileVersion": 3' in lock, "npm ci needs the lockfile it was built from"


# --- reset-inner.sh: Coder sandboxes (CODER_SESSIONS_PLAN.md §3, wave C2) -------------
#
# The REAL script end to end in a temporary install dir, with `docker` faked. The
# fake runs the privileged helper's command (everything after nsenter's flags) for
# real, so the disk step acts on a temporary coder folder, with the loop and mount
# tools faked as marker files.

_RESET_FAKE_DOCKER = """#!/bin/sh
echo "docker $*" >> "$FAKE_LOG"
case "$1" in
  ps) printf 'sbx1\\ngw1\\n' ;;
  network)
    [ "$2" = ls ] && printf '%s\\n' bridge jbrain_coder_core jbcabc123def45 jbcshort ;;
  run)
    case "$*" in
      *nsenter*)
        while [ "$1" != -p ]; do shift; done
        shift
        exec "$@" ;;
    esac ;;
esac
exit 0
"""

_RESET_FAKE_MOUNTPOINT = """#!/bin/sh
[ "$1" = -q ] && shift
[ -e "$FAKE_MOUNTS/$(basename "$1")" ]
"""

_RESET_FAKE_UMOUNT = """#!/bin/sh
echo "umount $*" >> "$FAKE_LOG"
case " $FAKE_STUCK " in *" $(basename "$1") "*) exit 32 ;; esac
rm -f "$FAKE_MOUNTS/$(basename "$1")"
"""

_RESET_FAKE_LOSETUP = """#!/bin/sh
echo "losetup $*" >> "$FAKE_LOG"
case "$*" in *-j*) echo /dev/loop7 ;; esac
exit 0
"""


def _reset(
    tmp_path: Path, stuck: str = ""
) -> tuple[subprocess.CompletedProcess[str], str]:
    install = tmp_path / "install"
    fakes = tmp_path / "fakes"
    mounts = tmp_path / "mounts"
    base = tmp_path / "coder"
    for d in (install, fakes, mounts, base / "img", base / "mnt"):
        d.mkdir(parents=True)
    (install / "src").symlink_to(DEPLOY.parent)
    (install / "backup.sh").write_text("#!/bin/sh\nexit 0\n")
    (install / "backup.sh").chmod(0o755)
    for name, text in (
        ("docker", _RESET_FAKE_DOCKER),
        ("mountpoint", _RESET_FAKE_MOUNTPOINT),
        ("umount", _RESET_FAKE_UMOUNT),
        ("losetup", _RESET_FAKE_LOSETUP),
    ):
        (fakes / name).write_text(text)
        (fakes / name).chmod(0o755)
    for sid in ("aaaaaaaaaaa", "bbbbbbbbbbb"):
        (base / "img" / f"{sid}.img").write_text("disk")
        (base / "mnt" / sid).mkdir()
        (mounts / sid).write_text("")
    (base / "img" / "ccccccccccc.img.part").write_text("half")
    (base / "keep.txt").write_text("not a disk")
    log = tmp_path / "calls.log"
    log.write_text("")
    env = {
        **os.environ,
        "PATH": f"{fakes}:{os.environ['PATH']}",
        "FAKE_LOG": str(log),
        "FAKE_MOUNTS": str(mounts),
        "FAKE_STUCK": stuck,
        "CODER_DISK_BASE": str(base),
        "JBRAIN_HELPER_IMAGE_RESOLVED": "helper:test",
    }
    env.pop("JBRAIN_HOST_UPDATE", None)
    result = subprocess.run(
        ["sh", str(DEPLOY / "reset-inner.sh")],
        cwd=install,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    return result, log.read_text()


def test_reset_removes_every_coder_sandbox_network_and_disk(tmp_path: Path) -> None:
    result, calls = _reset(tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "[reset] coder disks removed" in result.stdout
    assert "[reset] complete" in result.stdout
    assert "docker ps -aq --filter label=jbrain.coder\n" in calls
    assert "docker rm -f sbx1 gw1" in calls
    # Only a `jbc<sid>` network: never compose's coder_core, never a near-miss name.
    removed = [ln for ln in calls.splitlines() if ln.startswith("docker network rm")]
    assert removed == ["docker network rm jbcabc123def45"]
    # Through the privileged helper, on the host's own tools.
    assert "--privileged --pid=host --network none helper:test nsenter -t 1" in calls
    base = tmp_path / "coder"
    assert list((base / "img").iterdir()) == []
    assert list((base / "mnt").iterdir()) == []
    assert (base / "keep.txt").exists()
    assert "losetup -d /dev/loop7" in calls
    # Before the schema goes, and with the api already stopped: nothing re-creates one.
    lines = calls.splitlines()
    stop = lines.index("docker compose stop api worker")
    rm = next(i for i, ln in enumerate(lines) if ln.startswith("docker rm -f"))
    drop = next(i for i, ln in enumerate(lines) if "DROP SCHEMA" in ln)
    assert stop < rm < drop


def test_reset_keeps_a_disk_whose_mount_will_not_come_off(tmp_path: Path) -> None:
    result, _ = _reset(tmp_path, stuck="bbbbbbbbbbb")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "[reset] some coder disks were not removed" in result.stdout
    assert "[reset] complete" in result.stdout
    img = tmp_path / "coder" / "img"
    assert sorted(p.name for p in img.iterdir()) == ["bbbbbbbbbbb.img"]


def test_runsc_is_registered_with_the_flags_the_supervisor_looks_for() -> None:
    # The supervisor gives a session a writable root only when the daemon lists exactly
    # these runsc args; a drift between the two would keep every root read-only.
    from supervisor.coder_host import CODER_ALLOW_SUID_FLAG, CODER_ROOT_OVERLAY_FLAG

    text = (DEPLOY / "coder-runtime.sh").read_text()
    flags = re.search(r'^RUNSC_SESSION_FLAGS="([^"]*)"$', text, re.M)
    assert flags is not None
    assert flags.group(1).split() == [CODER_ALLOW_SUID_FLAG, CODER_ROOT_OVERLAY_FLAG]
    assert text.count("$RUNSC_SESSION_FLAGS)") == 2


# --- the downloader, run for real against a fake `hf` (GUFO_ENGINE_PLAN G2) ---------


def _downloader_program() -> str:
    text = (DEPLOY / "download-local-weights.sh").read_text()
    start = text.index("<<'\"'\"'PY'\"'\"'\n") + len("<<'\"'\"'PY'\"'\"'\n")
    return text[start : text.index("\nPY\n", start)].replace("'\"'\"'", "'")


def test_the_downloader_program_carries_no_bare_quote() -> None:
    # The program sits inside a single-quoted `bash -c '...'`: one apostrophe in a
    # comment ends that string and the whole download fails to parse.
    text = (DEPLOY / "download-local-weights.sh").read_text()
    start = text.index("bash -c '")
    body = text[start + len("bash -c '") : text.index("\nPY\n", start)]
    assert "'" not in body.replace("'\"'\"'", "")


_REPO_FILES = [
    "UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf",
    "UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00002-of-00002.gguf",
    "mmproj-BF16.gguf",
    "engram/Qwen4-35B-A3B-engram-Q8_0.gguf_file",
    *(
        f"UD-Q4_K_XL/Qwen3.8-Flash-Next-UD-Q4_K_XL-0000{n}-of-00004.gguf"
        for n in "1234"
    ),
    "MTP/mtp-Qwen3.8-Flash-Next-shared-Q8_0.gguf",
    "engram/Qwen3.8-Flash-Next-engram-Q8_0.gguf_file",
]


def _run_downloader(
    tmp_path: Path, manifest: list[dict[str, str]]
) -> tuple[subprocess.CompletedProcess[str], list[list[str]]]:
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    calls = tmp_path / "hf.log"
    (bindir / "hf").write_text(
        f"#!{sys.executable}\n"
        "import fnmatch, json, os, sys\n"
        "a = sys.argv[1:]\n"
        f"open({str(calls)!r}, 'a').write(json.dumps(a) + '\\n')\n"
        "dest = a[a.index('--local-dir') + 1]\n"
        "incs = [a[i + 1] for i, x in enumerate(a) if x == '--include']\n"
        "for f in json.loads(os.environ['REPO_FILES']):\n"
        "    if any(fnmatch.fnmatch(f, g) for g in incs):\n"
        "        p = os.path.join(dest, f)\n"
        "        os.makedirs(os.path.dirname(p), exist_ok=True)\n"
        "        open(p, 'w').write(f)\n"
    )
    (bindir / "hf").chmod(0o755)
    hub = tmp_path / "pylib" / "huggingface_hub"
    hub.mkdir(parents=True, exist_ok=True)
    (hub / "__init__.py").write_text("__version__ = 'fake'\n")
    root = tmp_path / "models"
    root.mkdir(exist_ok=True)
    proc = subprocess.run(
        [sys.executable, "-c", _downloader_program()],
        env={
            **os.environ,
            "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}",
            "PYTHONPATH": str(tmp_path / "pylib"),
            "MANIFEST": json.dumps(manifest),
            "MODELS_ROOT": str(root),
            "REPO_FILES": json.dumps(_REPO_FILES),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    logged = calls.read_text().splitlines() if calls.exists() else []
    return proc, [json.loads(ln) for ln in logged]


_BASE = {
    "id": "q8e",
    "hf_repo": "unsloth/Qwen4",
    "gguf_include": "*UD-Q4_K_XL*-00001-of-00002.gguf",
    "ple_include": "engram/*Q8_0*",
    "mmproj_include": "mmproj-BF16.gguf",
    "weights_from": "",
}
_LINKED = {
    "id": "q8e-gufo",
    "engine": "gufo",
    "hf_repo": "unsloth/Qwen4",
    "gguf_include": "*UD-Q4_K_XL*-00002-of-00002.gguf",
    "ple_include": "",
    "mmproj_include": "mmproj-BF16.gguf",
    "weights_from": "q8e",
}


def test_a_linked_install_holds_its_own_shard_a_relative_link_and_a_tucked_projector(
    tmp_path: Path,
) -> None:
    # The linked entry is listed first: the base still downloads before it.
    proc, calls = _run_downloader(tmp_path, [_LINKED, _BASE])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    own = tmp_path / "models" / "q8e-gufo"
    shard1 = own / "UD-Q4_K_XL" / "Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf"
    assert shard1.is_symlink()
    assert os.readlink(shard1) == os.path.join(
        "..", "..", "q8e", "UD-Q4_K_XL", shard1.name
    )
    assert shard1.read_text().endswith("00001-of-00002.gguf"), "the link resolves"
    assert (own / "UD-Q4_K_XL" / shard1.name.replace("00001", "00002")).is_file()
    # The projector only in `mmproj/`: Gufo loads one it finds beside the shard or
    # above it.
    assert (own / "mmproj" / "mmproj-BF16.gguf").is_file()
    assert not (own / "mmproj-BF16.gguf").exists()
    assert not (own / "UD-Q4_K_XL" / "mmproj-BF16.gguf").exists()
    assert not (own / "engram").exists(), "the engram is read from the base folder"
    # The base first; the linked entry asks only for its own files.
    assert calls[0][calls[0].index("--local-dir") + 1].endswith("/q8e")
    own_calls = [c for c in calls if "/q8e-gufo" in c[c.index("--local-dir") + 1]]
    includes = [
        c[i + 1] for c in own_calls for i, x in enumerate(c) if x == "--include"
    ]
    assert sorted(includes) == sorted([_LINKED["gguf_include"], "mmproj-BF16.gguf"])


_FN_GUFO = {
    "id": "fn-gufo",
    "engine": "gufo",
    "hf_repo": "unsloth/Flash-Next",
    "gguf_include": "*Flash-Next-UD-Q4_K_XL*.gguf",
    "mtp_include": "MTP/mtp-Qwen3.8-Flash-Next-shared-Q8_0.gguf",
    "mmproj_include": "mmproj-BF16.gguf",
    "weights_from": "",
}
_FN_Q8E = {
    **_FN_GUFO,
    "id": "fn-q8e-gufo",
    "ngram_table_include": "*Flash-Next-engram-Q8_0.gguf_file",
    "weights_from": "fn-gufo",
}


def test_a_standalone_gufo_entry_gets_its_mtp_head_and_a_tucked_projector(
    tmp_path: Path,
) -> None:
    proc, _ = _run_downloader(tmp_path, [_FN_GUFO])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    own = tmp_path / "models" / "fn-gufo"
    shards = sorted(p.name for p in (own / "UD-Q4_K_XL").iterdir())
    assert len(shards) == 4
    assert (own / "MTP" / "mtp-Qwen3.8-Flash-Next-shared-Q8_0.gguf").is_file()
    assert (own / "mmproj" / "mmproj-BF16.gguf").is_file()
    assert not (own / "mmproj-BF16.gguf").exists()
    assert not (own / "engram").exists()


def test_an_overlay_downloads_only_its_table_and_links_nothing(tmp_path: Path) -> None:
    # Listed first: its base still downloads before it.
    proc, calls = _run_downloader(tmp_path, [_FN_Q8E, _FN_GUFO])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    own = tmp_path / "models" / "fn-q8e-gufo"
    files = sorted(
        str(p.relative_to(own)) for p in own.rglob("*") if p.is_file() or p.is_symlink()
    )
    assert files == ["engram/Qwen3.8-Flash-Next-engram-Q8_0.gguf_file"]
    own_calls = [
        c for c in calls if c[c.index("--local-dir") + 1].endswith("/fn-q8e-gufo")
    ]
    includes = [
        c[i + 1] for c in own_calls for i, x in enumerate(c) if x == "--include"
    ]
    assert includes == ["*Flash-Next-engram-Q8_0.gguf_file"]


def test_a_second_run_leaves_the_link_alone(tmp_path: Path) -> None:
    proc, _ = _run_downloader(tmp_path, [_BASE, _LINKED])
    assert proc.returncode == 0
    shard1 = (
        tmp_path
        / "models"
        / "q8e-gufo"
        / "UD-Q4_K_XL"
        / "Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf"
    )
    before = shard1.lstat().st_ino
    proc, _ = _run_downloader(tmp_path, [_LINKED])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert shard1.is_symlink()
    assert shard1.lstat().st_ino == before


def test_a_dangling_link_is_redone(tmp_path: Path) -> None:
    # A link left pointing at nothing (the base pruned after a failed install) would
    # otherwise be kept forever while the engine treats the shard as missing.
    proc, _ = _run_downloader(tmp_path, [_BASE, _LINKED])
    assert proc.returncode == 0
    shard1 = (
        tmp_path
        / "models"
        / "q8e-gufo"
        / "UD-Q4_K_XL"
        / "Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf"
    )
    shard1.unlink()
    shard1.symlink_to("../../nowhere/missing.gguf")
    proc, _ = _run_downloader(tmp_path, [_LINKED])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert shard1.is_symlink() and shard1.exists()


def test_the_sync_sweeps_a_linked_entry_s_projector_partials() -> None:
    text = (DEPLOY / "local-models-sync.sh").read_text()
    assert '"$PWD"/local-models/*/mmproj/.cache; do' in text


def test_a_linked_install_without_its_base_fails_loudly(tmp_path: Path) -> None:
    proc, _ = _run_downloader(tmp_path, [_LINKED])
    assert proc.returncode != 0
    assert "MODEL q8e-gufo FAILED: its base q8e has no" in proc.stdout


def test_the_sync_adds_each_linked_entry_s_base_after_the_subtraction() -> None:
    # Added after the uninstall set is subtracted, so a base queued for removal still
    # stays (and is kept from the prune) while an entry that serves its files is in.
    text = (DEPLOY / "local-models-sync.sh").read_text()
    subtract = text.index('grep -vxF -f "$remove_file"')
    expand = text.index("jbrain.llm.local_catalog --with-bases $ids")
    assert (
        subtract
        < expand
        < text.index('manifest="$(catalog -m jbrain.llm.local_catalog')
    )
    assert expand < text.index('KEEP="$ids" sh src/deploy/prune-local-weights.sh')


def test_the_sync_disk_check_counts_only_what_a_linked_entry_downloads() -> None:
    text = (DEPLOY / "local-models-sync.sh").read_text()
    assert 'm.get("own_size_gb") or m.get("size_gb")' in text


def test_the_quiesce_stops_services_side_by_side_not_one_after_another() -> None:
    """Serial stops spent each SIGTERM-deaf service's whole 30 s grace in turn: five
    minutes of every update (measured 2026-12-21). One command per service still, so an
    orphaned name fails only itself, but all of them run at once."""
    text = (DEPLOY / "update-inner.sh").read_text()
    body = text[text.index("quiesce_stack() {") : text.index("unquiesce_stack() {")]
    assert '"$_svc" >/dev/null 2>&1 \\' in body
    assert "\n    wait\n" in body, "the stops run in the background and are awaited"
    assert "} &\n" in body


def test_the_updates_backup_is_the_database_alone() -> None:
    """Re-archiving every attachment cost 11-15 minutes per update; an update never
    touches them and the nightly backup keeps them."""
    text = (DEPLOY / "update-inner.sh").read_text()
    assert "BACKUP_DB_ONLY=1 ./backup.sh" in text


def test_the_build_cache_survives_between_updates() -> None:
    """A 10 GB cap evicted the Flash-Next and Gufo compiles every update."""
    text = (DEPLOY / "update-inner.sh").read_text()
    assert "--keep-storage 10GB" not in text
    assert "docker builder prune -f --filter until=336h" in text


# --- an update leaves Gufo loaded when nothing it runs changed ----------------
#
# Every open chat lives in the engine's memory, and a long one takes minutes to read
# again. The scripts run here with a fake `docker` and `git`; only the memory reading
# and the page-cache drop are replaced.


def _keep_box(tmp_path: Path, **env: str) -> dict[str, str]:
    """An install dir whose running Gufo is the image on disk, and the fakes' knobs."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "docker").write_text(
        "#!/bin/sh\n"
        'echo "$*" >> "$DOCKER_LOG"\n'
        'case "$*" in\n'
        '  *"--profile gufo config gufo") echo "$SERVICE" ;;\n'
        '  *"ps -q --status running gufo") printf "%s" "$RUNNING" ;;\n'
        '  *"ps -q gufo") : ;;\n'
        '  "image inspect -f {{.Id}} jbrain2-gufo:local") echo "$IMAGE" ;;\n'
        '  "inspect -f {{.Image}} "*) echo "$CONTAINER_IMAGE" ;;\n'
        '  *"local-llm-keep") exit "$KEEP_RC" ;;\n'
        '  *" build gufo") exit "$BUILD_RC" ;;\n'
        "esac\n"
    )
    (bin_dir / "git").write_text(
        "#!/bin/sh\n"
        'case "$*" in *"HEAD:$GONE") exit 1 ;; esac\n'
        'echo "$SOURCE $*" | cksum\n'
    )
    for fake in ("docker", "git"):
        (bin_dir / fake).chmod(0o755)
    (tmp_path / ".env").write_text("LOCAL_LLM_ENABLED=true\n")
    return {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "DOCKER_LOG": str(tmp_path / "docker.log"),
        "LOCAL_ENGINE_POLL_S": "0",
        "SERVICE": "abc",
        "SOURCE": "main",
        "GONE": "nothing",
        "RUNNING": "cid",
        "IMAGE": "sha256:1",
        "CONTAINER_IMAGE": "sha256:1",
        "KEEP_RC": "0",
        "BUILD_RC": "0",
        **env,
    }


def _run_keep(
    tmp_path: Path, body: str, env: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    script = f'set -eu\n. "{DEPLOY}/local-engine.sh"\n{body}\n'
    return subprocess.run(
        ["sh", "-c", script],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


_STAMP = "local_engine_record"


@pytest.mark.parametrize(
    ("changed", "kept"),
    [
        ({}, True),
        ({"SOURCE": "newer"}, False),
        ({"SERVICE": "def"}, False),
        ({"GONE": "deploy/patches/gufo"}, False),
        ({"RUNNING": ""}, False),
        ({"CONTAINER_IMAGE": "sha256:0"}, False),
        # An engine refresh from the PWA or the console, then a revert on main.
        ({"CONTAINER_IMAGE": "sha256:2", "IMAGE": "sha256:2"}, False),
        ({"KEEP_RC": "3"}, False),
        ({"KEEP_RC": "2"}, False),  # an api image from before the command
    ],
)
def test_gufo_is_kept_only_when_nothing_it_runs_changed(
    tmp_path: Path, changed: dict[str, str], kept: bool
) -> None:
    env = _keep_box(tmp_path)
    assert _run_keep(tmp_path, _STAMP, env).returncode == 0

    result = _run_keep(tmp_path, "local_engine_keepable", {**env, **changed})

    assert (result.returncode == 0) is kept, result.stdout + result.stderr
    # Consumed either way: an update that dies from here on must be followed by one that
    # starts clean, or a bad state could never be fixed by updating again.
    assert not (tmp_path / ".jbrain-gufo-built").exists()


def test_gufo_is_not_kept_without_a_record_of_its_build(tmp_path: Path) -> None:
    assert (
        _run_keep(tmp_path, "local_engine_keepable", _keep_box(tmp_path)).returncode
        != 0
    )


def test_the_kept_engines_inputs_all_exist_in_the_tree() -> None:
    """A path that moved would make every update take the engine down, silently."""
    text = (DEPLOY / "local-engine.sh").read_text()
    value = text.split('LOCAL_ENGINE_INPUTS="', 1)[1].split('"', 1)[0]
    assert len(value.split()) >= 8
    for path in value.split():
        assert (DEPLOY.parent / path).exists(), path


def test_an_engine_with_a_graft_owed_is_not_kept(tmp_path: Path) -> None:
    env = _keep_box(tmp_path)
    _run_keep(tmp_path, _STAMP, env)
    (tmp_path / ".jbrain-gufo-graft-owed").touch()

    assert _run_keep(tmp_path, "local_engine_keepable", env).returncode != 0


def _final_start(
    tmp_path: Path, env: dict[str, str], setup: str
) -> tuple[str, list[str], bool]:
    """The update's last engine step: its log, the docker calls, and whether it left a
    record for the next update."""
    text = (DEPLOY / "update-inner.sh").read_text()
    step = text[text.index('  _ready_final="$(local_engine_ready)"') :]
    step = step[: step.index("\nfi\n")]
    body = f"""
JBRAIN_ENGINE_KEPT= MODEL_SYNC_FAILED= GUFO_BUILT=1
drop_page_cache() {{ :; }}
take_engine_down() {{ echo down; }}
local_engine_retire() {{ :; }}
local_engine_ready() {{ echo 1; }}
{setup}
{step}
"""
    result = _run_keep(tmp_path, body, env)
    assert result.returncode == 0, result.stdout + result.stderr
    calls = (tmp_path / "docker.log").read_text().splitlines()
    return result.stdout, calls, (tmp_path / ".jbrain-gufo-built").exists()


@pytest.mark.parametrize(
    ("setup", "recorded"),
    [
        ("", True),
        ("GUFO_BUILT= JBRAIN_ENGINE_KEPT=1", True),
        ("GUFO_BUILT=", False),
        ("MODEL_SYNC_FAILED=1", False),
        ("local_engine_ready() { :; }", False),
    ],
)
def test_only_an_update_that_finished_the_engine_records_it(
    tmp_path: Path, setup: str, recorded: bool
) -> None:
    _, _, stamped = _final_start(tmp_path, _keep_box(tmp_path), setup)
    assert stamped is recorded


@pytest.mark.parametrize(("answer", "down"), [("no", True), ("unknown", False)])
def test_a_kept_model_uninstalled_mid_update_is_unloaded(
    tmp_path: Path, answer: str, down: bool
) -> None:
    out, calls, _ = _final_start(
        tmp_path,
        _keep_box(tmp_path),
        "JBRAIN_ENGINE_KEPT=1\nlocal_engine_ready() { :; }\n"
        f"local_engine_answer() {{ echo {answer}; }}",
    )
    assert ("down\n" in out) is down
    # A catalog read that failed must not stop a working engine or call it uninstalled.
    assert any("up -d --no-build gufo" in c for c in calls) is not down


@pytest.mark.parametrize(
    ("answer", "build_rc", "built"),
    [("yes", "0", "1"), ("yes", "1", ""), ("unknown", "0", "")],
)
def test_only_an_image_built_from_this_source_counts_as_built(
    tmp_path: Path, answer: str, build_rc: str, built: str
) -> None:
    """A catalog read that times out skips the build and keeps the old image; recording
    that as current would keep the old engine on every later update."""
    body = f"local_engine_answer() {{ echo {answer}; }}\nlocal_engine_select\n"
    body += 'echo "built:$GUFO_BUILT."'
    out = _run_keep(tmp_path, body, _keep_box(tmp_path, BUILD_RC=build_rc)).stdout
    assert f"built:{built}." in out


def _engine_phase(
    tmp_path: Path, env: dict[str, str], room: str, refresh_due: bool = False
) -> tuple[str, list[str]]:
    """The update's own engine section, then its two memory checks, printing what it
    decided. `room` is the free GB each check finds, in order."""
    text = (DEPLOY / "update-inner.sh").read_text()
    section = text[text.index('JBRAIN_ENGINE_KEPT=""') :]
    section = section[: section.index("# The retired engines (standard")]
    (tmp_path / "room").write_text(room)
    body = f"""
QUIESCE_KEEP="db api"
run_bounded() {{ shift; "$@"; }}
BASE_REFRESH={"yes" if refresh_due else "no"}
mem_available_gb() {{ echo "?"; }}
LOCAL_ENGINE_MEMINFO={tmp_path / "meminfo"}
# MemAvailable counts the weights Gufo has mapped, which it holds on to.
set_room() {{
  read -r gb rest < room || true
  echo "$rest" > room
  printf 'MemFree: %d kB\nMemAvailable: 99999999 kB\nSReclaimable: %d kB\n' \
    $(((gb - 2) * 1048576)) 2097152 > "$LOCAL_ENGINE_MEMINFO"
}}
drop_page_cache() {{ echo dropped; set_room; }}
sleep() {{ :; }}
{section}
echo "first:$JBRAIN_ENGINE_KEPT keep:$QUIESCE_KEEP"
keep_engine_or_take_it_down
echo "quiesced:$JBRAIN_ENGINE_KEPT"
keep_engine_or_take_it_down
echo "built:$JBRAIN_ENGINE_KEPT"
"""
    result = _run_keep(tmp_path, body, env)
    assert result.returncode == 0, result.stdout + result.stderr
    calls = (tmp_path / "docker.log").read_text().splitlines()
    return result.stdout, [c for c in calls if "rm -sf gufo" in c]


def test_an_unchanged_gufo_stays_up_through_the_whole_update(tmp_path: Path) -> None:
    env = _keep_box(tmp_path)
    _run_keep(tmp_path, _STAMP, env)

    out, removals = _engine_phase(tmp_path, env, "45 40")

    assert "first:1 keep:db api gufo" in out, "the quiesce must not stop it either"
    assert "quiesced:1" in out and "built:1" in out
    assert removals == []


@pytest.mark.parametrize(
    ("room", "states"),
    [("29 80", ("quiesced:\n", "built:\n")), ("45 29", ("quiesced:1\n", "built:\n"))],
)
def test_too_little_memory_beside_gufo_takes_it_down(
    tmp_path: Path, room: str, states: tuple[str, str]
) -> None:
    env = _keep_box(tmp_path)
    _run_keep(tmp_path, _STAMP, env)

    out, removals = _engine_phase(tmp_path, env, room)

    assert all(state in out for state in states), out
    assert len(removals) == 1
    assert "dropped" in out, "cache counts as available until it is really dropped"


def test_the_weekly_rebuild_on_fresh_bases_takes_gufo_down(tmp_path: Path) -> None:
    env = _keep_box(tmp_path)
    _run_keep(tmp_path, _STAMP, env)

    out, removals = _engine_phase(tmp_path, env, "90 90", refresh_due=True)

    assert "first: keep:db api\n" in out and len(removals) == 1


def test_a_kept_engine_is_checked_after_the_quiesce_and_never_rebuilt() -> None:
    lines = _update_lines()
    checks = [
        i for i, ln in enumerate(lines) if ln.strip() == "keep_engine_or_take_it_down"
    ]
    quiesce = _call_idx(lines, "quiesce_stack")
    build = _cmd_idx(lines, "compose $TUNNEL_PROFILE $SDR_PROFILE build")
    select = _cmd_idx(lines, "  local_engine_select")
    assert quiesce is not None and build is not None and select is not None
    comfy = _cmd_idx(lines, "--profile comfyui build comfyui")
    assert comfy is not None and len(checks) == 4
    assert quiesce < checks[0] < build < checks[1] < comfy < checks[2] < select
    assert '[ -z "$JBRAIN_ENGINE_KEPT" ]' in lines[select - 1]
    # The Coder images build with the whole stack back up, outside the quiesced checks.
    coder = _cmd_idx(lines, "sh src/deploy/coder-runtime.sh ||")
    assert coder is not None and checks[2] < checks[3] < coder
    assert "coder-runtime.sh --images-due" in lines[checks[3] - 1]


@pytest.mark.parametrize(("present", "kept"), [("0", "1"), ("1", "")])
def test_a_new_comfyui_base_is_never_pulled_beside_gufo(
    tmp_path: Path, present: str, kept: str
) -> None:
    text = (DEPLOY / "update-inner.sh").read_text()
    block = text[text.index("if grep -q '^COMFYUI_ENABLED=true' .env; then") :]
    block = block[: block.index("\nfi\n") + 4]
    assert "docker pull" in block
    deploy = tmp_path / "src" / "deploy"
    deploy.mkdir(parents=True)
    (deploy / "Dockerfile.comfyui").write_text("ARG COMFYUI_BASE=base@sha256:1\n")
    env = _keep_box(tmp_path)
    (tmp_path / ".env").write_text("COMFYUI_ENABLED=true\n")
    out = _run_keep(
        tmp_path,
        "docker() {\n"
        f'  case "$1" in image) return {present} ;; pull) echo pulled ;;\n'
        '  tag) echo "tag $3" ;; esac\n'
        "}\n"
        "take_engine_down() { echo down; }\n"
        f'JBRAIN_ENGINE_KEPT=1\n{block}\necho "kept:$JBRAIN_ENGINE_KEPT."',
        env,
    )
    assert out.returncode == 0, out.stderr
    assert f"kept:{kept}." in out.stdout
    assert ("down\n" in out.stdout) is (not kept)
    # Untagged, the update's own prune deletes it and every update finds a "new" base.
    assert "tag jbrain2-comfyui-base:local" in out.stdout


@pytest.mark.parametrize("stale", ["", "coder:", "coder-gw:", "coder-desktop:"])
def test_coder_images_are_due_when_any_label_is_not_the_trees(
    tmp_path: Path, stale: str
) -> None:
    script = f"""
CODER_RUNTIME_SOURCED=1
CODER_SRC={DEPLOY.parent}
. {DEPLOY}/coder-runtime.sh
plain="$(coder_build_hash)"
desktop="$(coder_desktop_build_hash)"
docker() {{
  for tag in "$@"; do :; done
  case "$tag" in
    *"-{stale or "none"}"*) echo old ;;
    *-desktop:*) echo "$desktop" ;;
    *) echo "$plain" ;;
  esac
}}
if coder_images_due; then echo due; else echo current; fi
"""
    out = subprocess.run(
        ["sh", "-c", script], cwd=tmp_path, capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == ("due" if stale else "current")


@pytest.mark.parametrize(
    ("kept", "running", "graft_rc", "wanted", "owed"),
    [
        ("1", "cid", "0", "0a", False),
        ("", "cid", "0", "0a", True),
        ("", "", "1", "0a", True),
        ("", "", "0", "0a", False),
        ("", "", "0", "", False),  # the catalog no longer asks for one
    ],
)
def test_an_mtp_graft_still_owed_takes_the_engine_down_next_time(
    tmp_path: Path, kept: str, running: str, graft_rc: str, wanted: str, owed: bool
) -> None:
    """The graft only runs with no engine up, so an update that kept leaving Gufo loaded
    would put it off for good."""
    sync = (DEPLOY / "local-models-sync.sh").read_text()
    graft = sync[sync.index("graft_mtp() {") :]
    graft = graft[: graft.index("\n}\n") + 3]
    body = f"""
say() {{ echo "$*"; }}
docker() {{
  case "$*" in
    "ps -q"*) printf '%s' "{running}" ;;
    "run --rm --name jbrain-mtp-graft"*) return {graft_rc} ;;
  esac
}}
manifest='{{"mtp_graft_from": "{wanted}"}}'
[ -n "{kept}" ] || touch .jbrain-gufo-graft-owed
JBRAIN_ENGINE_KEPT="{kept}"
{graft}
graft_mtp
"""
    result = _run_keep(tmp_path, body, dict(os.environ))

    assert result.returncode == 0, result.stderr
    assert (tmp_path / ".jbrain-gufo-graft-owed").exists() is owed


# A command that does what `docker compose` did under `sudo jbrain update`: touch the
# terminal, then touch it again when the ceiling's SIGTERM lands. Under plain `timeout`
# it is in a background process group: the kernel stops it, the ceiling's SIGCONT
# wakes it to its trap, the trap's terminal touch stops it for good, and the ceiling
# never ends it (2026-12-30: the update sat stopped at the model release).
_TTY_TOUCHER = (
    'trap "stty sane </dev/tty; exit 1" TERM; stty -echo </dev/tty; sleep 30 & wait'
)

_BOUNDED_RUNNERS = {
    "local-engine": '. deploy/local-engine.sh; $(_le_timeout 2) sh -c "$CMD"',
    "update-inner": (
        'eval "$(sed -n \'/^TIMEOUT_FG=""/,/^}$/p\' deploy/update-inner.sh)"; '
        'run_bounded 2 sh -c "$CMD"'
    ),
}


@pytest.mark.skipif(
    shutil.which("script") is None or shutil.which("timeout") is None,
    reason="needs util-linux script(1) for a real terminal, and timeout(1)",
)
@pytest.mark.parametrize("runner", sorted(_BOUNDED_RUNNERS))
def test_bounded_runner_times_out_under_a_terminal(runner: str) -> None:
    # script(1) gives the run a real pty, and the interactive bash runs the POSIX sh as
    # its foreground job, as `sudo jbrain update` execs update-inner.sh; a pipe would
    # never stop the command and so would pass the broken runner too.
    inner = f"{_BOUNDED_RUNNERS[runner]}; echo rc=$?"
    result = subprocess.run(
        ["script", "-qec", 'bash -i -c "sh -c \\"\\$INNER\\""', "/dev/null"],
        cwd=DEPLOY.parent,
        env={**os.environ, "CMD": _TTY_TOUCHER, "INNER": inner},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert "rc=124" in result.stdout


def test_update_runs_each_deploy_script_with_the_shell_it_is_written_for() -> None:
    """`sh lan-setup.sh` ran a bash script under dash: its BASH_SOURCE was a "Bad
    substitution", SCRIPT_DIR fell back to the cwd, and every terminal update logged
    "LAN setup skipped". A bash script must be invoked with bash."""
    text = (DEPLOY / "update-inner.sh").read_text()
    calls = set(re.findall(r"\b(sh|bash) src/deploy/([\w-]+\.sh)", text))
    assert calls, "update-inner.sh no longer runs scripts by path"
    for shell, name in sorted(calls):
        shebang = (DEPLOY / name).read_text().splitlines()[0]
        wants = "bash" if "bash" in shebang else "sh"
        assert shell == wants, f"{name} ({shebang}) is run with {shell}"


@pytest.mark.skipif(shutil.which("timeout") is None, reason="needs timeout(1)")
def test_ctrl_c_ends_a_bounded_step_under_a_terminal() -> None:
    """Ctrl+C at a frozen `sudo jbrain update` did nothing: plain `timeout` had put the
    step outside the terminal's foreground group, so SIGINT never reached it."""
    import contextlib
    import pty
    import select
    import time

    inner = '. deploy/local-engine.sh; $(_le_timeout 60) sh -c "$CMD"; echo rc=$?'
    pid, fd = pty.fork()
    if pid == 0:  # pragma: no cover - the child execs
        os.chdir(DEPLOY.parent)
        os.environ["CMD"] = "echo READY; stty -echo </dev/tty; sleep 50 & wait"
        os.environ["INNER"] = inner
        os.execvp("bash", ["bash", "-i", "-c", 'sh -c "$INNER"'])

    def reaped() -> bool:
        return os.waitpid(pid, os.WNOHANG)[0] == pid

    ended = False
    try:
        # Ctrl+C only once the step is running, or a pass would prove nothing.
        seen, deadline = b"", time.monotonic() + 10
        while b"READY" not in seen and time.monotonic() < deadline:
            if select.select([fd], [], [], 0.2)[0]:
                with contextlib.suppress(OSError):
                    seen += os.read(fd, 4096)
        assert b"READY" in seen, "the bounded step never started"
        assert not reaped(), "the step ended before Ctrl+C; the test proves nothing"
        os.write(fd, b"\x03")
        deadline = time.monotonic() + 10
        while not ended and time.monotonic() < deadline:
            # Drain the pty so the step never blocks on it; read only when ready.
            if select.select([fd], [], [], 0.2)[0]:
                with contextlib.suppress(OSError):
                    os.read(fd, 4096)
            ended = reaped()
    finally:
        if not ended:
            with contextlib.suppress(ProcessLookupError, ChildProcessError):
                os.kill(pid, 9)
                os.waitpid(pid, 0)
        os.close(fd)
    assert ended, "Ctrl+C did not end the bounded step"


def test_update_gates_a_broken_api_before_migrating_and_after_recreating() -> None:
    """2026-12-29: an api that crash-looped at import was recreated and the update said
    "complete", leaving the box reachable only from a terminal. The previous image is
    kept before anything rebuilds it, the new one must import before the migrations, and
    the recreated api must answer before the update goes on."""
    lines = (DEPLOY / "update-inner.sh").read_text().splitlines()
    keep = _cmd_idx(
        lines, 'docker image tag "$_api_running_image" "$API_PREVIOUS_IMAGE"'
    )
    refresh = _cmd_idx(lines, "build --pull")
    build = _cmd_idx(lines, "if ! docker compose $TUNNEL_PROFILE $SDR_PROFILE build;")
    gate = _cmd_idx(lines, 'python -c "import jbrain.main"')
    migrate = _cmd_idx(lines, "docker compose run --rm migrate")
    up = _cmd_idx(lines, "docker compose $TUNNEL_PROFILE $SDR_PROFILE up -d")
    wait = _cmd_idx(lines, "if ! wait_for_api; then")
    done = _cmd_idx(lines, 'echo "[update] complete"')
    found = (keep, refresh, build, gate, migrate, up, wait, done)
    assert None not in found, found
    assert keep < refresh < build < gate < migrate < up < wait < done  # type: ignore[operator]


def _run_health_gate(
    tmp_path: Path, answers_after_rollback: bool
) -> tuple[int, str, str]:
    """Run update-inner.sh's gate-2 block against a fake docker whose api answers only
    once the image has been rolled back (or never)."""
    text = (DEPLOY / "update-inner.sh").read_text()
    helpers = text[text.index("run_bounded() {") : text.index("# --- memory:")]
    gate = text[text.index("# Gate 2:") : text.index('echo "[update] the api answers"')]
    log = tmp_path / "docker.log"
    rolled = tmp_path / "rolled"
    fake = tmp_path / "bin"
    fake.mkdir()
    answer = f'[ -f "{rolled}" ] && exit 0' if answers_after_rollback else ":"
    (fake / "docker").write_text(
        "#!/bin/sh\n"
        f'echo "$*" >> "{log}"\n'
        'case "$*" in\n'
        f'  "image tag jbrain2-api:previous jbrain2-api:local") touch "{rolled}" ;;\n'
        f'  *"exec -T api"*) {answer}; exit 1 ;;\n'
        "esac\n"
        "exit 0\n"
    )
    (fake / "sleep").write_text("#!/bin/sh\nexec /bin/sleep 0.05\n")
    for f in fake.iterdir():
        f.chmod(0o755)
    script = (
        'TIMEOUT_FG=""; TUNNEL_PROFILE=""; SDR_PROFILE=""\n'
        + helpers
        + "API_HEALTH_TIMEOUT_S=2\n"
        + gate
        + 'echo "[update] the api answers"\n'
    )
    result = subprocess.run(
        ["sh", "-c", script],
        env={**os.environ, "PATH": f"{fake}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        timeout=30,
    )
    return result.returncode, result.stdout, log.read_text()


def test_health_gate_rolls_a_dead_api_back_and_fails_the_update(tmp_path: Path) -> None:
    rc, out, calls = _run_health_gate(tmp_path, answers_after_rollback=True)
    assert rc == 1, "an update whose api never answered must not report success"
    assert "image tag jbrain2-api:previous jbrain2-api:local" in calls
    assert "compose up -d --no-build" in calls
    assert "rolled back to the" in out
    assert "the api answers" not in out


def test_health_gate_says_so_when_the_rollback_does_not_answer_either(
    tmp_path: Path,
) -> None:
    rc, out, _ = _run_health_gate(tmp_path, answers_after_rollback=False)
    assert rc == 1
    assert "after the rollback either" in out
