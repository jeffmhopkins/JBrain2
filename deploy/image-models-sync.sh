#!/bin/sh
# Sync the on-box image models with the catalog (jbrain.image_gen.catalog): prune every managed
# weight file the catalog no longer names, then download whatever the selected models are
# missing. The PWA's no-shell path to image models (CLAUDE.md #10): deploy/update-inner.sh runs
# it on every update, from the updater container or from `jbrain update` on the host, and
# scripts/comfyui-setup.sh runs it for a first-time enable.
#
#   sh image-models-sync.sh [catalog ids...]   # no ids = the recommended set (less what the
#                                              # owner removed) plus every entry installed
#   sh image-models-sync.sh --remove ids...    # delete these models' files, keeping any file
#                                              # another installed model still reads
#
# A recommended model the owner removes is written to OWNER_REMOVED in the models dir, so the
# next update leaves it out instead of downloading it again; naming it in a download takes it
# off that list (Settings → Models → Catalog, owner 2026-12-22).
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
MANAGED_SUBDIRS="diffusion_models text_encoders vae loras checkpoints gufo"
# The managed subdir whose models nest a folder each (catalog.NESTED_SUBDIR), walked recursively.
NESTED_SUBDIR="gufo"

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

remove=0
if [ "${1:-}" = "--remove" ]; then
  shift
  remove=1
  [ "$#" -gt 0 ] || { say "--remove needs model ids"; exit 1; }
fi
# No ids (Ops → Update) keeps what the box has: the recommended set, plus every opt-in entry
# already installed, which the download container finds on disk. Named ids fetch exactly those
# (the only way to install an opt-in model such as YuE2: its own Download in Settings).
full="$(catalog -m jbrain.image_gen.catalog)"
[ -n "$full" ] || { say "empty catalog manifest — aborting"; exit 1; }
if [ "$#" -eq 0 ]; then
  selected="$full"
  auto=1
  say "models: the recommended set and whatever else is installed"
else
  selected="$(catalog -m jbrain.image_gen.catalog "$@")"
  auto=0
  say "models: $*"
  [ -n "$selected" ] && [ "$selected" != "[]" ] || { say "no known models named — nothing to sync"; exit 0; }
fi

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
  -e NESTED="$NESTED_SUBDIR" -e AUTO="$auto" -e REMOVE="$remove" \
  -v "$MODELS_DIR:/models" python:3.11-slim sh -c '
set -eu
# The bound lives HERE, on python, not around the caller: sh is PID 1 in this container and
# ignores SIGTERM, so a timeout outside never stops a hung download (review, 2026-12-13).
# Python exiting ends sh, which stops the container and every process left in it.
timeout 3600 python -I - <<'"'"'PY'"'"'
import json, os, shutil, subprocess, sys

root = "/models"
weight_exts = (".safetensors", ".gguf", ".ckpt", ".pt", ".pth", ".bin")
nested = os.environ.get("NESTED", "")
# A pinned folder records the repo and revision its files came from, so a new revision in the
# catalog downloads them again rather than keeping the old files because they exist.
marker_name = ".revision"
# The recommended models the owner removed (jbrain.image_gen.weights.OWNER_REMOVED reads it).
removed_path = os.path.join(root, ".owner-removed")


def read_removed():
    # Unreadable or malformed reads as none removed: the worst case is one download too many,
    # never a model the owner kept going missing.
    try:
        with open(removed_path) as fh:
            ids = json.load(fh)
    except (OSError, ValueError):
        return set()
    return {i for i in ids if isinstance(i, str)} if isinstance(ids, list) else set()


def write_removed(ids):
    # A fresh file, never one already there: a planted link at the temp name is not followed.
    tmp = removed_path + ".tmp"
    try:
        os.remove(tmp)
    except FileNotFoundError:
        pass
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "w") as fh:
        json.dump(sorted(ids), fh)
    os.replace(tmp, removed_path)


def dest_of(f):
    return os.path.join(root, f["dest_subdir"], os.path.basename(f["repo_path"]))


def pin_of(f):
    return "%s@%s" % (f["hf_repo"], f["revision"]) if f.get("revision") else None


def current(f):
    if not os.path.exists(dest_of(f)):
        return False
    pin = pin_of(f)
    if pin is None:
        return True
    try:
        with open(os.path.join(root, f["dest_subdir"], marker_name)) as fh:
            return fh.read().strip() == pin
    except OSError:
        return False


# A pinned entry counts as installed by its markers (written only once a folder is whole), so a
# revision that adds a file is still fetched; an unpinned one by all its files.
def installed(m):
    pinned = [f for f in m["files"] if f.get("revision")]
    if pinned:
        return any(
            os.path.exists(os.path.join(root, f["dest_subdir"], marker_name)) for f in pinned
        )
    return all(os.path.exists(dest_of(f)) for f in m["files"])


full = json.loads(os.environ["FULL"])
keep = {}
for model in full:
    for f in model["files"]:
        keep.setdefault(f["dest_subdir"], set()).add(os.path.basename(f["repo_path"]))
selected = json.loads(os.environ["SELECTED"])
removed = read_removed()
if os.environ.get("AUTO") == "1":
    # Update keeps the box as it is: the recommended set less what the owner removed, and any
    # other entry the box has.
    selected = [
        m for m in selected if (m.get("recommended") and m["id"] not in removed) or installed(m)
    ]
# Asked for by name: the owner wants it back, so once it is in, the updates keep it. Cleared
# only on success, so a download that fails leaves Update leaving it out, as it was.
wanted_back = set()
if os.environ.get("AUTO") != "1" and os.environ.get("REMOVE") != "1":
    wanted_back = removed & {m["id"] for m in selected}


def finish():
    if wanted_back:
        write_removed(removed - wanted_back)
    sys.exit(0)
# A manifest that names nothing, or a selection outside it, is a broken catalog read, never
# "retire everything": refuse before the prune can touch a file.
if not keep or not all(
    os.path.basename(f["repo_path"]) in keep.get(f["dest_subdir"], set())
    for m in selected
    for f in m["files"]
):
    print("[image-models] catalog manifest looks wrong; not pruning or downloading", flush=True)
    sys.exit(1)

if os.environ.get("REMOVE") == "1":
    # The Remove in Settings. A nested model (a folder per model, ours alone) goes whole. A flat
    # ComfyUI file goes only when no installed model left behind reads it: the klein generate and
    # edit share every file, so removing one of them alone frees nothing.
    gone = {m["id"] for m in selected}
    shared = set()
    for m in full:
        if m["id"] not in gone and installed(m):
            shared.update((f["dest_subdir"], os.path.basename(f["repo_path"])) for f in m["files"])
    folders = set()
    files = set()
    real_root = os.path.realpath(root)
    for m in selected:
        for f in m["files"]:
            parts = f["dest_subdir"].split("/")
            if parts[0] == nested:
                if len(parts) < 2 or parts[1] in ("", ".", ".."):
                    print("[image-models] refusing to remove", m["id"], "(outside a model folder)", flush=True)
                    sys.exit(1)
                folders.add(os.path.join(root, parts[0], parts[1]))
                continue
            if len(parts) != 1 or parts[0] in ("", ".", "..") or parts[0] not in os.environ["MANAGED"].split():
                print("[image-models] refusing to remove", m["id"], "(not a managed folder)", flush=True)
                sys.exit(1)
            if (f["dest_subdir"], os.path.basename(f["repo_path"])) in shared:
                continue
            files.add(dest_of(f))
    # Resolved, so a linked parent folder can never carry the removal outside the models dir.
    base = os.path.join(real_root, nested)
    for folder in sorted(folders):
        if os.path.dirname(os.path.realpath(folder)) != base:
            print("[image-models] refusing to remove", os.path.relpath(folder, root), flush=True)
            sys.exit(1)
    for path in sorted(files):
        if os.path.dirname(os.path.realpath(path)) != os.path.join(real_root, os.path.basename(os.path.dirname(path))):
            print("[image-models] refusing to remove", os.path.relpath(path, root), flush=True)
            sys.exit(1)
    for folder in sorted(folders):
        if os.path.isdir(folder) and not os.path.islink(folder):
            print("[image-models] removing", os.path.relpath(folder, root), flush=True)
            shutil.rmtree(folder)
    for path in sorted(files):
        if os.path.isfile(path) and not os.path.islink(path):
            print("[image-models] removing", os.path.relpath(path, root), flush=True)
            os.remove(path)
    recommended = {m["id"] for m in selected if m.get("recommended")}
    if recommended - removed:
        write_removed(removed | recommended)
    print("[image-models] removed", flush=True)
    sys.exit(0)

freed = 0
for subdir in os.environ["MANAGED"].split():
    directory = os.path.join(root, subdir)
    if not os.path.isdir(directory):
        continue
    if subdir == nested:
        # A folder per model, ours alone: any file the catalog no longer names goes (its
        # configs too, not only weights), and so does a folder left empty.
        for here, dirs, files in os.walk(directory, topdown=False):
            rel = os.path.relpath(here, root)
            for entry in sorted(files):
                path = os.path.join(here, entry)
                if entry in keep.get(rel, set()) or os.path.islink(path):
                    continue
                if entry == marker_name and rel in keep:
                    continue
                freed += os.path.getsize(path)
                print(f"[image-models] removing retired file {rel}/{entry}", flush=True)
                os.remove(path)
            if here != directory and not os.listdir(here):
                os.rmdir(here)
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
        dest = dest_of(f)
        if not current(f):
            if model not in missing_models:
                missing_models.append(model)
            if dest not in [w[2] for w in wanted]:
                wanted.append((f["hf_repo"], f["repo_path"], dest, f.get("revision"), f["dest_subdir"]))
if not wanted:
    print("[image-models] all weights present", flush=True)
    finish()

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
        current(f) for f in m["files"] if f["dest_subdir"] != "loras"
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
stage = os.path.join(root, ".cache", "hf_stage")
pinned = {}
# A folder is marked as soon as its last wanted file is in, so a failure in a later folder never
# costs a finished one a full download again.
remaining = {}
for _, _, _, revision, subdir in wanted:
    if revision:
        remaining[subdir] = remaining.get(subdir, 0) + 1
for repo, repo_path, dest, revision, subdir in wanted:
    print("[image-models] ==>", repo, repo_path, revision or "", flush=True)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if revision:
        # A folder whose revision is changing loses its marker first, so a download that stops
        # half way leaves it marked stale, never as the new revision with old files in it.
        try:
            os.remove(os.path.join(root, subdir, marker_name))
        except OSError:
            pass
        pinned[subdir] = f"{repo}@{revision}"
    cmd = ["hf", "download", repo, repo_path, "--local-dir", stage]
    if revision:
        cmd += ["--revision", revision]
    subprocess.check_call(cmd)
    # A rename, not a copy: the stage is on the same disk, and the file only appears under its
    # real name once whole, so a half download is never taken for an installed model.
    os.replace(os.path.join(stage, repo_path), dest)
    if revision:
        remaining[subdir] -= 1
        if remaining[subdir] == 0:
            with open(os.path.join(root, subdir, marker_name), "w") as fh:
                fh.write(pinned[subdir] + "\n")
shutil.rmtree(stage, ignore_errors=True)
print("[image-models] download complete", flush=True)
finish()
PY
'
