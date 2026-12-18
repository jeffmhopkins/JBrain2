#!/bin/sh
# Bring YuE2's music service (`gufo-music`, docs/plans/YUE2_MUSIC_PLAN.md Y0) in line with the
# image-model weights: built and up while a gufo-backed model is installed, removed when none
# is. The PWA's no-shell path to it (CLAUDE.md #10): the supervisor's image-provision one-shot
# runs it after every sync (Settings' Download and Remove of an opt-in model, and the whole-set
# Download), and deploy/update-inner.sh after an update's own sync, so a new Dockerfile lands.
#
# Installed means a model whose folder AND decoder folder (`vae/`, where Gufo looks for it) both
# carry their `.revision` marker: image-models-sync.sh writes one only once that folder's every
# file is in, so a half-done download, of either, never starts a service whose load would fail.
# deploy/jbrain reads the same two markers for the host-side profile.
#
# Run from the install dir (cwd holds docker-compose.yml + .env).
set -eu

say() { printf '\n[gufo-music] %s\n' "$*"; }

installed=0
for marker in comfyui-models/gufo/*/.revision; do
  if [ -f "$marker" ] && [ -f "${marker%/.revision}/vae/.revision" ]; then
    installed=1
    break
  fi
done

if [ "$installed" -eq 1 ]; then
  say "a music model is installed: building and starting the service"
  # The first build pulls Gufo's runtime image (several GB) and compiles llama-swap; later
  # builds are cached. Bounded so a stalled registry never holds the one-shot forever.
  timeout 3600 docker compose --profile gufo-music build gufo-music
  timeout 300 docker compose --profile gufo-music up -d gufo-music
  say "service up"
else
  say "no music model installed: the service stays off"
  timeout 120 docker compose --profile gufo-music rm -sf gufo-music
fi
