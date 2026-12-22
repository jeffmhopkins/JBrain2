#!/bin/sh
# Launch the tts-stt speech service: tts_server.py on :8801, in the foreground, answering
# Kokoro read-aloud (the wall forwards /tts* here; the api reaches TTS here), Parakeet
# speech-to-text at /v1/audio/transcriptions, and the CED sound tagger at /tag.
set -e

# Prefer the Python 3.12 TTS venv when it's present AND functional — it carries misaki's spaCy
# G2P (natural Kokoro pronunciation) that this image's system Python 3.14 can't install. Fall back
# to system python3 (Kokoro-on-espeak) when the venv was skipped or failed to build, so read-aloud
# always runs. The `import kokoro_onnx, misaki.en` probe rejects a half-built venv (misaki is the
# only thing the venv adds over system python).
TTS_PY=python3
if [ -x /opt/tts-venv/bin/python ] && /opt/tts-venv/bin/python -c "import kokoro_onnx, misaki.en" 2>/dev/null; then
  TTS_PY=/opt/tts-venv/bin/python
fi
exec "$TTS_PY" /tts/tts_server.py
