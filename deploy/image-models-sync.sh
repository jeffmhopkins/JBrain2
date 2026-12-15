#!/bin/sh
# Sync the on-box image models with the catalog (jbrain.image_gen.catalog): prune every managed
# weight file the catalog no longer names, then download whatever the selected models are
# missing. The PWA's no-shell path to image models (CLAUDE.md #10): deploy/update-inner.sh runs
# it on every update, from the updater container or from `jbrain update` on the host, and
# scripts/comfyui-setup.sh runs it for a first-time enable.
#
#   sh image-models-sync.sh [catalog ids...]   # no ids = the recommended set
#
# PRUNE FIRST, then download. Retiring a model (Qwen-Image's ~106 GB, 2026-12-13) is what frees
# the disk the new one needs, and the prune is safe on its own: a file the catalog no longer
# names is one no graph can load. Every managed subdir is walked, not only the ones the catalog
# still uses, so a retired layout (the SDXL `checkpoints`, the Lightning `loras`) is reclaimed
# too. Only weight files are touched; a stray note in those folders stays.
#
# POSIX sh with no host python3 (the updater has neither bash nor python): the manifest comes
# from the api image, and the prune + download run in a throwaway python:3.11-slim container.
# Idempotent: an unchanged catalog prunes nothing and downloads nothing. Best-effort by
# contract — callers tolerate a non-zero exit so a hiccup never aborts an update.
#
# Run from the install dir (cwd holds docker-compose.yml + .env).
set -eu

say() { printf '\n[image-models] %s\n' "$*"; }

# Absolute: `docker run -v` resolves its source on the daemon, which knows nothing of this cwd.
MODELS_DIR="$PWD/comfyui-models"
CONTAINER="jbrain-image-models-sync"
# The ComfyUI model subdirs the catalog manages (catalog.MODEL_SUBDIRS; a unit test holds the
# two lists together).
MANAGED_SUBDIRS="diffusion_models text_encoders vae loras checkpoints"

# Every docker step outside the download container is bounded too: the update no longer wraps
# this script in a timeout (it could not stop the container), so a stalled registry or api
# start must not hold the PWA's Update open forever.
catalog() {
  rc=0
  timeout 300 docker compose run --rm --no-deps -T api python "$@" || rc=$?
  if [ "$rc" -eq 124 ] || [ "$rc" -eq 143 ]; then
    # A killed `compose run` leaves its daemon-owned container behind (`--rm` never fires),
    # and the next one queues behind it: the same sweep update-inner.sh's run_bounded does.
    docker ps -aq --filter "name=jbrain-api-run-" | xargs -r docker rm -f >/dev/null 2>&1 || true
  fi
  return "$rc"
}

if [ "$#" -eq 0 ]; then
  ids="$(catalog -c "from jbrain.image_gen import catalog; print(' '.join(catalog.recommended_ids()))")"
else
  ids="$*"
fi
[ -n "$(printf '%s' "$ids" | tr -d '[:space:]')" ] || { say "no models selected — nothing to sync"; exit 0; }
say "models: $ids"

# shellcheck disable=SC2086  # $ids is a deliberately word-split id list.
selected="$(catalog -m jbrain.image_gen.catalog $ids)"
full="$(catalog -m jbrain.image_gen.catalog)"
[ -n "$selected" ] && [ -n "$full" ] || { say "empty catalog manifest — aborting"; exit 1; }

mkdir -p "$MODELS_DIR"
# Refreshed when the registry answers, but a cached image is enough: a Docker Hub outage must
# not skip a sync that has everything it needs.
timeout 900 docker pull -q python:3.11-slim >/dev/null 2>&1 \
  || docker image inspect python:3.11-slim >/dev/null 2>&1 \
  || { say "could not pull python:3.11-slim and none is cached — skipping"; exit 1; }
docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
trap 'docker rm -f "$CONTAINER" >/dev/null 2>&1 || true' EXIT INT TERM

TTY_FLAG=""
[ -t 1 ] && TTY_FLAG="-t"
# shellcheck disable=SC2086  # TTY_FLAG is an intentional optional word.
docker run --rm --pull never $TTY_FLAG --name "$CONTAINER" \
  -e SELECTED="$selected" -e FULL="$full" -e MANAGED="$MANAGED_SUBDIRS" \
  -v "$MODELS_DIR:/models" python:3.11-slim sh -c '
set -eu
# The bound lives HERE, on python, not around the caller: sh is PID 1 in this container and
# ignores SIGTERM, so a timeout outside never stops a hung download (review, 2026-12-13).
# Python exiting ends sh, which stops the container and every process left in it.
timeout 3600 python -I - <<'"'"'PY'"'"'
import json, os, shutil, subprocess, sys

root = "/models"
weight_exts = (".safetensors", ".gguf", ".ckpt", ".pt", ".pth", ".bin")
keep = {}
for model in json.loads(os.environ["FULL"]):
    for f in model["files"]:
        keep.setdefault(f["dest_subdir"], set()).add(os.path.basename(f["repo_path"]))
selected = json.loads(os.environ["SELECTED"])
# A manifest that names nothing, or a selection outside it, is a broken catalog read, never
# "retire everything": refuse before the prune can touch a file.
if not keep or not all(
    os.path.basename(f["repo_path"]) in keep.get(f["dest_subdir"], set())
    for m in selected
    for f in m["files"]
):
    print("[image-models] catalog manifest looks wrong; not pruning or downloading", flush=True)
    sys.exit(1)

freed = 0
for subdir in os.environ["MANAGED"].split():
    directory = os.path.join(root, subdir)
    if not os.path.isdir(directory):
        continue
    for entry in sorted(os.listdir(directory)):
        path = os.path.join(directory, entry)
        if entry in keep.get(subdir, set()) or not entry.endswith(weight_exts):
            continue
        if not os.path.isfile(path) or os.path.islink(path):
            continue
        freed += os.path.getsize(path)
        print(f"[image-models] removing retired weight {subdir}/{entry}", flush=True)
        os.remove(path)
if freed:
    print(f"[image-models] pruned {freed / 1024**3:.1f} GB", flush=True)

wanted = []
missing_models = []
for model in selected:
    for f in model["files"]:
        dest = os.path.join(root, f["dest_subdir"], os.path.basename(f["repo_path"]))
        if not os.path.exists(dest):
            if model not in missing_models:
                missing_models.append(model)
            if dest not in [w[2] for w in wanted]:
                wanted.append((f["hf_repo"], f["repo_path"], dest))
if not wanted:
    print("[image-models] all weights present", flush=True)
    sys.exit(0)

# Refuse rather than fill the disk the database and the backups share: the next update
# retries once there is room. Sized from the catalog estimate plus a margin for hf staging.
# Counted once per distinct base file set: generate and edit share the same three klein files,
# and an entry that is a base plus a LoRA shares the base, so summing them would ask twice the
# disk and refuse forever on a box that has room. A missing LoRA (well under 1 GB) adds 1 GB.
sets = {}
loras = set()
for m in missing_models:
    base = frozenset((f["dest_subdir"], f["repo_path"]) for f in m["files"] if f["dest_subdir"] != "loras")
    have_base = all(
        os.path.exists(os.path.join(root, d, os.path.basename(r))) for d, r in base
    )
    if base and not have_base:
        sets.setdefault(base, m["size_gb"])
    for f in m["files"]:
        dest = os.path.join(root, f["dest_subdir"], os.path.basename(f["repo_path"]))
        if f["dest_subdir"] == "loras" and not os.path.exists(dest):
            loras.add(dest)
need_gb = sum(sets.values()) + len(loras) + 5
free_gb = shutil.disk_usage(root).free / 1024**3
if free_gb < need_gb:
    print(f"[image-models] NOT ENOUGH DISK: need ~{need_gb:.0f} GB, {free_gb:.0f} GB free", flush=True)
    sys.exit(1)

subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet", "-U", "huggingface_hub[cli]"])
stage = "/models/.cache/hf_stage"
for repo, repo_path, dest in wanted:
    print("[image-models] ==>", repo, repo_path, flush=True)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    subprocess.check_call(["hf", "download", repo, repo_path, "--local-dir", stage])
    # A rename, not a copy: the stage is on the same disk, and the file only appears under its
    # real name once whole, so a half download is never taken for an installed model.
    os.replace(os.path.join(stage, repo_path), dest)
shutil.rmtree(stage, ignore_errors=True)
print("[image-models] download complete", flush=True)
PY
'
