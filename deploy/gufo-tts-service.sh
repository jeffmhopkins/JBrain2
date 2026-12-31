#!/bin/sh
# Bring the read-aloud speech service (`gufo-tts`, Qwen3-TTS on Gufo) in line with its weights:
# built and up while the model is installed, removed when it is not. The PWA's no-shell path to it
# (CLAUDE.md #10): the supervisor's image-provision one-shot runs it after every sync (Settings'
# Download and Remove of the model, and the whole-set Download), and deploy/update-inner.sh after
# an update's own sync, so a new Dockerfile or llama-swap config lands.
#
# Two models share the service (CustomVoice's nine speakers, Base's cloned voices); it runs while
# either is installed. Installed means the model folder AND its speech-tokenizer folder both carry
# their `.revision` marker: image-models-sync.sh writes one only once that folder's every file is in, so a half-done
# download never starts a service whose load would fail. deploy/jbrain reads the same markers.
#
# Run from the install dir (cwd holds docker-compose.yml + .env).
set -eu

say() { printf '\n[gufo-tts] %s\n' "$*"; }

installed() {
  [ -f "comfyui-models/gufo/$1/.revision" ] && [ -f "comfyui-models/gufo/$1/speech_tokenizer/.revision" ]
}

if installed Qwen3-TTS-12Hz-1.7B-CustomVoice || installed Qwen3-TTS-12Hz-1.7B-Base; then
  say "Qwen3-TTS is installed: building and starting the speech service"
  # The music service's recipe on its own Gufo runtime (docker-compose.yml); later builds are cached.
  # /dev/accel is bound for the NPU entries, which nothing calls since the NPU voices were
  # dropped; on a box without the NPU driver Docker makes the empty directory.
  timeout 3600 docker compose --profile gufo-tts build gufo-tts
  timeout 300 docker compose --profile gufo-tts up -d gufo-tts
  say "service up"
else
  say "Qwen3-TTS is not installed: the service stays off"
  timeout 120 docker compose --profile gufo-tts rm -sf gufo-tts
fi
