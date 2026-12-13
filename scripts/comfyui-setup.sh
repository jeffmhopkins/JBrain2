#!/usr/bin/env bash
# OPT-IN: provision on-box image generation (ComfyUI + FLUX.2 klein 4B) and enable it.
#
#   sudo bash scripts/comfyui-setup.sh                  # recommended set
#   sudo bash scripts/comfyui-setup.sh flux2-klein-4b   # explicit ids
#
# The sibling of scripts/local-llm-setup.sh, tuned for an AMD Strix Halo box
# (gfx1151). NEVER run by the default install or dev-setup.sh — it downloads ~16 GB
# of weights and starts a GPU service, so enabling it is a deliberate, separate step.
# This first enable is the one host step; after it every update (the PWA's included)
# keeps the weights in step with the catalog through deploy/image-models-sync.sh.
# It:
#   1. resolves the chosen catalog models (jbrain.image_gen.catalog),
#   2. runs deploy/image-models-sync.sh: prunes retired weights, downloads the rest
#      into ./comfyui-models/<subdir>,
#   3. flips JBRAIN_COMFYUI_* on in .env and starts the `comfyui` compose profile.
#
# Run from the install dir (/opt/jbrain2) where docker-compose.yml + .env live.
set -euo pipefail
# Resolved before the cd below, which would break a relative $0.
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

INSTALL_DIR="${JBRAIN_INSTALL_DIR:-/opt/jbrain2}"
MODELS_DIR="$INSTALL_DIR/comfyui-models"
cd "$INSTALL_DIR"

say() { printf '\n[comfyui] %s\n' "$*"; }

# Serialize runs — two concurrent provisions race on the same download dir + HF
# lock. Hold an exclusive lock for the life of the script; fail fast otherwise.
exec 9>"$INSTALL_DIR/.comfyui-setup.lock"
if ! flock -n 9; then
  echo "[comfyui] another comfyui-setup run is already in progress — aborting." >&2
  exit 1
fi


[ -f .env ] || { echo "No .env in $INSTALL_DIR — run deploy/install.sh first." >&2; exit 1; }

if ! command -v python3 >/dev/null 2>&1; then
  say "Installing python3"
  apt-get update -qq && apt-get install -y -qq python3
fi

# ComfyUI's ROCm stack needs BOTH compute (/dev/kfd) and render (/dev/dri) nodes —
# unlike the Vulkan local-llm path, which needs only /dev/dri. Warn, don't block.
for dev in /dev/kfd /dev/dri; do
  [ -e "$dev" ] || say "WARNING: $dev not found — ROCm ComfyUI needs an AMD GPU. Continuing anyway."
done

# gfx1151 needs kernel >= 6.18.4 (older has a known stability bug). Warn only.
KREL="$(uname -r)"
if [ "$(printf '6.18.4\n%s\n' "${KREL%%-*}" | sort -V | head -1)" != "6.18.4" ]; then
  say "WARNING: kernel $KREL is older than 6.18.4 — gfx1151 has a stability bug below that."
fi

# Read from the catalog via the api image. --no-deps so a pure-Python dump doesn't
# wait on the database. Fail LOUDLY if the image isn't built — otherwise an empty
# result would silently fall through to "all models" instead of the requested set.
catalog() {
  if ! docker compose run --rm --no-deps -T api python "$@"; then
    echo "[comfyui] catalog read failed — is the api image built? run 'jbrain update' first." >&2
    exit 1
  fi
}

IDS=("$@")
if [ ${#IDS[@]} -eq 0 ]; then
  say "No models named; using the recommended set"
  RECO="$(catalog -c "from jbrain.image_gen import catalog; print('\n'.join(catalog.recommended_ids()))")"
  mapfile -t IDS <<<"$RECO"
fi
mapfile -t IDS < <(printf '%s\n' "${IDS[@]}" | grep -v '^[[:space:]]*$')
[ ${#IDS[@]} -gt 0 ] || { echo "[comfyui] no models to provision — aborting." >&2; exit 1; }
say "Selected models: ${IDS[*]}"

# Prune retired weights and download the selected models: the same sync `jbrain update` and
# the PWA's Update run, so first enable and every later update cannot disagree about it.
say "Syncing image model weights into $MODELS_DIR (this can take a while)"
sh "$SCRIPT_DIR/../deploy/image-models-sync.sh" "${IDS[@]}"

# The ComfyUI container must join the HOST's video/render group GIDs to open
# /dev/dri/renderD128. Prefer the device's actual owning GID (authoritative); fall
# back to the named groups. Warn if we can't resolve any.
RENDER_GID="$(stat -c %g /dev/dri/renderD128 2>/dev/null || getent group render | cut -d: -f3 || true)"
VIDEO_GID="$(getent group video | cut -d: -f3 || true)"
if [ -z "$RENDER_GID" ] && [ -z "$VIDEO_GID" ]; then
  say "WARNING: could not resolve a render/video GID — ComfyUI may be denied /dev/dri."
fi

# Flip the feature on in .env (idempotent): enabled flag, gateway URL, and the GPU GIDs
# (shared with the local-llm gateway). No model list: the app reads what is installed from
# the weights on disk, and a stale COMFYUI_MODELS line from an older setup is removed.
# We do NOT persist COMPOSE_PROFILES — the `jbrain` helper activates the comfyui
# profile from COMFYUI_ENABLED so the service isn't dragged into unrelated commands.
say "Enabling image generation in .env"
sed -i '/^COMFYUI_ENABLED=/d; /^COMFYUI_URL=/d; /^COMFYUI_MODELS=/d; /^VIDEO_GID=/d; /^RENDER_GID=/d' .env
{
  echo "COMFYUI_ENABLED=true"
  echo "COMFYUI_URL=http://comfyui:8188"
  [ -n "$VIDEO_GID" ] && echo "VIDEO_GID=$VIDEO_GID"
  [ -n "$RENDER_GID" ] && echo "RENDER_GID=$RENDER_GID"
} >> .env

say "Starting the ComfyUI service"
docker compose --profile comfyui up -d comfyui

say "Done. Image generation is available in the Images launcher. A render runs beside the"
say "loaded language model (never unloading it) and is refused when the box has no room."
