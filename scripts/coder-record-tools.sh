#!/usr/bin/env bash
# coder-record-tools.sh — record the tool set the pinned OpenCode sends, for the Coder
# route's allowlist (docs/plans/CODER_SESSIONS_PLAN.md §3 step 8, C1).
#
# Fetches the OpenCode release pinned in deploy/Dockerfile.coder, checks it against the
# pinned SHA-256, runs it against a fake model and the stub MCP server on loopback
# (deploy/coder/record_tools.py), and rewrites backend/src/jbrain/coder/opencode_tools.json,
# then the desktop session's extra tools into opencode_desktop_tools.json (C6b; after
# editing deploy/coder/desktop/opencode-desktop.json or desktop_mcp.py, too).
# Run it after bumping the pin (or editing deploy/coder/opencode.json, the image's
# OPENCODE_* switches or backend/src/jbrain/coder/mcp_tools.json), review the diff, and
# commit it with the bump: the backend test test_coder_opencode_tools.py fails until you do.
#
# Usage: scripts/coder-record-tools.sh [path/to/opencode]   (x86_64 Linux; needs curl, git,
# python3). Pass a binary to skip the download; its --version must still match the pin.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DOCKERFILE="$ROOT/deploy/Dockerfile.coder"

if [ "$#" -ge 1 ]; then
  python3 "$ROOT/deploy/coder/record_tools.py" "$1"
  exec python3 "$ROOT/deploy/coder/record_tools.py" "$1" --desktop
fi

version="$(sed -n 's/^ARG OPENCODE_VERSION=//p' "$DOCKERFILE")"
sha="$(sed -n 's/^ARG OPENCODE_SHA256=//p' "$DOCKERFILE")"
[ -n "$version" ] && [ -n "$sha" ] || { echo "no OpenCode pin in $DOCKERFILE" >&2; exit 1; }
[ "$(uname -m)" = x86_64 ] || { echo "the pin is the linux x64 build; run on x86_64" >&2; exit 1; }

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/dl"
curl -fsSL -o "$tmp/dl/opencode.tar.gz" \
  "https://github.com/anomalyco/opencode/releases/download/v${version}/opencode-linux-x64.tar.gz"
echo "${sha}  $tmp/dl/opencode.tar.gz" | sha256sum -c - >/dev/null
tar -xzf "$tmp/dl/opencode.tar.gz" -C "$tmp/dl" opencode

python3 "$ROOT/deploy/coder/record_tools.py" "$tmp/dl/opencode"
python3 "$ROOT/deploy/coder/record_tools.py" "$tmp/dl/opencode" --desktop
