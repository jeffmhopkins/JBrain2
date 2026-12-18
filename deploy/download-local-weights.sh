#!/bin/sh
# Shared GGUF weight downloader for the two local-model provisioning paths:
# scripts/local-llm-setup.sh (first enable, on the host) and
# deploy/local-models-sync.sh (the update one-shot's sync, in the bash-less
# docker:cli container). POSIX sh so it runs in BOTH.
#
# Reads the catalog MANIFEST (a JSON array of LocalModel dicts) from $MANIFEST
# and pulls each model's --include globs into <models_dir>/<id>/ with the
# official huggingface_hub CLI in a throwaway python:3.11-slim container.
# Idempotent: huggingface skips files already present, so an unchanged set is a
# cheap no-op and a partial download resumes.
#
#   MANIFEST="$json" sh download-local-weights.sh <models_dir>
set -eu

MODELS_DIR="${1:?usage: download-local-weights.sh <models_dir>}"
: "${MANIFEST:?MANIFEST env (catalog JSON) is required}"
# Stable container name so we can force-remove it on any exit; the caller may
# override to share its own cleanup name.
CONTAINER="${DOWNLOAD_CONTAINER:-jbrain-local-llm-download}"

# Force-remove the named downloader on ANY exit so a Ctrl+C can't strand it
# still holding the HF download lock for the next run.
trap 'docker rm -f "$CONTAINER" >/dev/null 2>&1 || true' EXIT INT TERM

# Allocate a TTY when we have one so huggingface_hub renders live per-file
# percentage bars (size, speed, ETA); without a TTY it collapses to a terse
# file counter — still followable in the update log.
TTY_FLAG=""
[ -t 1 ] && TTY_FLAG="-t"

mkdir -p "$MODELS_DIR"
# Remove any stale container of this name FIRST. A previous run that was killed
# uncleanly (the update one-shot dying mid-download) leaves the named container
# behind despite --rm and the trap, and then every retry fails instantly with
# "container name already in use" — no network, no progress. Pre-clean so a resume
# is never blocked by the corpse of the run it's resuming.
docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
# shellcheck disable=SC2086  # TTY_FLAG is an intentional optional word.
docker run --rm $TTY_FLAG --name "$CONTAINER" \
  -e MANIFEST="$MANIFEST" -v "$MODELS_DIR:/models" python:3.11-slim bash -c '
  set -euo pipefail
  pip install --quiet -U huggingface_hub
  # The heredoc delimiter is QUOTED so the Python below is fed verbatim. With an
  # unquoted delimiter bash would command-substitute backticks in the body (a
  # backticked hf-download mention in a comment actually ran the command and
  # injected its help text into the source, breaking the parse) and expand any
  # dollar sign. Python reads MANIFEST from the environment at runtime, so it needs
  # no shell expansion here. The quoted delimiter is written '"'"'PY'"'"' to survive
  # this outer single-quoted bash -c string.
  python - <<'"'"'PY'"'"'
import glob, json, os, re, signal, subprocess, time
import huggingface_hub

# The container mounts the weights here; a test points it elsewhere.
ROOT = os.environ.get("MODELS_ROOT", "/models")

# Kill and resume a transfer that writes NOTHING for this long. A silently hung
# connection (never errors, never returns) would make a plain check_call block
# forever — the exact stall that stranded a 120B pull with the updater stuck
# "running" and zero bytes moving. A live download writes continuously, so this
# only ever trips on a genuine hang, not a slow link.
STALL_SECONDS = 180

def _bytes(p):
    total = 0
    for dp, _d, fs in os.walk(p):
        for f in fs:
            try:
                total += os.path.getsize(os.path.join(dp, f))
            except OSError:
                pass
    return total

def _run_until_stalled(args, dest):
    # Run `hf download`, but kill it (and its process group) if the on-disk size
    # stops growing for STALL_SECONDS, returning a nonzero code so the retry loop
    # resumes from the .incomplete partials. Output inherits our stdout, so the hf
    # progress still streams to the provision log. start_new_session puts hf in its
    # own group so a hung child is killed with it.
    proc = subprocess.Popen(args, start_new_session=True)
    last_size = _bytes(dest)
    last_change = time.monotonic()
    while True:
        try:
            return proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            pass
        size = _bytes(dest)
        if size > last_size:
            last_size = size
            last_change = time.monotonic()
        elif time.monotonic() - last_change >= STALL_SECONDS:
            print(f"== no bytes for {STALL_SECONDS}s — killing stalled transfer to resume ==", flush=True)
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(proc.pid, sig)
                except OSError:
                    proc.kill()
                try:
                    return proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    continue
            return proc.wait()

# Name the tool + version up front — a chat-template / arch mismatch or a resume bug
# is often a stale hub, so the reader wants this pinned in the log.
print(f"== huggingface_hub {huggingface_hub.__version__} ==", flush=True)

_SHARD = re.compile(r"^(.*)-(\d{5})-of-(\d{5})\.gguf$")

def _link_base_shards(mid, dest, base):
    # A `weights_from` entry (the Gufo Qwen4 q8e) downloads only the shards that differ from its
    # base and serves the rest from the base folder: each missing shard of a split set it
    # holds becomes a RELATIVE link, named exactly like the base file and sitting beside its
    # own shard, because the Gufo split reader looks for the set beside the path it is given
    # and the link must resolve inside the engine container, which mounts the same root.
    # Never replaces a real file (a dangling link is redone), skips anything reached through
    # a planted link out of the folder, and a base shard that is missing is a failed install.
    real_dest = os.path.realpath(dest)
    for own in glob.glob(os.path.join(dest, "**", "*.gguf"), recursive=True):
        if "/.cache/" in own or os.path.islink(own):
            continue
        if not os.path.realpath(own).startswith(real_dest + os.sep):
            continue
        hit = _SHARD.match(os.path.basename(own))
        if not hit:
            continue
        stem, total = hit.group(1), int(hit.group(3))
        rel_dir = os.path.relpath(os.path.dirname(own), dest)
        for n in range(1, total + 1):
            name = f"{stem}-{n:05d}-of-{total:05d}.gguf"
            link = os.path.join(os.path.dirname(own), name)
            if os.path.islink(link) and not os.path.exists(link):
                os.unlink(link)
            if os.path.lexists(link):
                continue
            target = os.path.normpath(os.path.join(ROOT, base, rel_dir, name))
            if not os.path.isfile(target):
                print(f"== MODEL {mid} FAILED: its base {base} has no {rel_dir}/{name} ==", flush=True)
                raise SystemExit(1)
            os.symlink(os.path.relpath(target, os.path.dirname(link)), link)
            print(f"== {mid}: linked {rel_dir}/{name} to the copy in {base} ==", flush=True)

def _download(mid, repo, local_dir, includes, revision):
    args = ["hf", "download", repo, "--local-dir", local_dir]
    for inc in includes:
        args += ["--include", inc]
    # A fresh release gets re-quantized in place; pinning the revision keeps the
    # weights the box was qualified on.
    if revision:
        args += ["--revision", revision]
    print("==>", " ".join(args), flush=True)
    dest = local_dir
    # Progress-aware resume. A 100 GB pull over a flaky link can reset its
    # connection every few hundred MB; `hf download` resumes from the .incomplete
    # partials each attempt. A FIXED retry count gives up mid-download (5 retries
    # buys only ~3 GB if it drops every ~0.6 GB), so instead keep going as long as
    # each attempt grows the on-disk size, and bail only after several attempts
    # that make NO progress — a genuinely stuck failure, not a slow one.
    stuck = 0
    while True:
        before = _bytes(dest)
        rc = _run_until_stalled(args, dest)
        if rc == 0:
            break
        # hf exited nonzero, OR the watchdog killed a hung transfer. Same recovery
        # either way: resume from the .incomplete partials. Distinguish a slow-but-
        # moving link (progress this pass) from a genuinely stuck one (none) so the
        # retry budget bounds only real failures, not a flaky 100 GB pull.
        gained = _bytes(dest) - before
        if gained > 0:
            stuck = 0
            print(f"== transfer interrupted; resuming (+{gained // (1024 * 1024)} MB this pass) ==", flush=True)
        else:
            stuck += 1
            print(f"== download failed with no progress ({stuck}/5) ==", flush=True)
            if stuck >= 5:
                # A loud, greppable terminal marker: the reason (hf stderr) is
                # already streamed above; this pins WHICH model died, the hf exit
                # code, and what (if anything) landed on disk, for the log tail the
                # PWA and /api/debug/provision/status read.
                listing = sorted(os.listdir(dest)) if os.path.isdir(dest) else "MISSING"
                print(f"== MODEL {mid} FAILED: {repo} — hf exited {rc} after {stuck} attempts with no progress ==", flush=True)
                print(f"== {mid} dest {dest} contains: {listing} ==", flush=True)
                raise SystemExit(1)
            time.sleep(min(15, 3 * (stuck + 1)))

# A base first, so a `weights_from` entry finds the files it links.
manifest = sorted(json.loads(os.environ["MANIFEST"]), key=lambda m: bool(m.get("weights_from")))
for m in manifest:
    mid = m["id"]
    dest = f"{ROOT}/{mid}"
    base = m.get("weights_from") or ""
    gufo = m.get("engine") == "gufo"
    if base and m.get("ngram_table_include"):
        # An overlay (the Flash-Next Q8 engram on Gufo): only the table; every other file it
        # serves belongs to the base and is read from the base folder as is.
        _download(mid, m["hf_repo"], dest, [m["ngram_table_include"]], m.get("hf_revision"))
        continue
    if not base:
        includes = [m["gguf_include"]] + [
            m[k] for k in ("ple_include", "mtp_include") if m.get(k)
        ]
        if m.get("mmproj_include") and not gufo:
            includes.append(m["mmproj_include"])
        _download(mid, m["hf_repo"], dest, includes, m.get("hf_revision"))
    else:
        # Its own shards only; its engram table is read from the base folder.
        _download(mid, m["hf_repo"], dest, [m["gguf_include"]], m.get("hf_revision"))
    # A Gufo entry keeps its projector in its own subfolder, never beside the shards or in their parent,
    # where Gufo would find and load it on its own (GUFO_ENGINE_PLAN §2 "Model and weights").
    if gufo and m.get("mmproj_include"):
        _download(mid, m["hf_repo"], f"{dest}/mmproj", [m["mmproj_include"]], m.get("hf_revision"))
    if base:
        _link_base_shards(mid, dest, base)
PY
'
