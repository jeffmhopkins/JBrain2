#!/usr/bin/env bash
# Provisions the Android SDK for building the JBrain app (android/) locally.
# Heavy (~1 GB of downloads) and never needed by a web/CI container, so it is NOT
# part of scripts/dev-setup.sh's auto-bootstrap — it is invoked on demand and
# mirrors the toolchain the CI `android` job sets up. Idempotent.
set -euo pipefail

ANDROID_HOME="${ANDROID_HOME:-$HOME/android-sdk}"
CMDLINE_VER="11076708"
log() { printf '[android-setup] %s\n' "$*"; }

if [ ! -x "$ANDROID_HOME/cmdline-tools/latest/bin/sdkmanager" ]; then
    log "installing command-line tools into $ANDROID_HOME"
    tmp="$(mktemp -d)"
    curl -sSL -o "$tmp/cmdline-tools.zip" \
        "https://dl.google.com/android/repository/commandlinetools-linux-${CMDLINE_VER}_latest.zip"
    mkdir -p "$ANDROID_HOME/cmdline-tools"
    unzip -q "$tmp/cmdline-tools.zip" -d "$ANDROID_HOME/cmdline-tools"
    mv "$ANDROID_HOME/cmdline-tools/cmdline-tools" "$ANDROID_HOME/cmdline-tools/latest"
    rm -rf "$tmp"
fi

export PATH="$ANDROID_HOME/cmdline-tools/latest/bin:$PATH"
log "accepting licenses + installing platform-37 / build-tools / platform-tools / NDK"
# `yes` dies of SIGPIPE once sdkmanager stops reading, which pipefail would call a failure.
yes 2>/dev/null | sdkmanager --licenses >/dev/null || true
# The NDK is for JBrain Keyboard (android/keyboard) alone, whose typing engine is C++; its FUTO Swipe
# build (android/keyboard/futo-swipe/build.sh) also needs cmake and python3-venv from the system.
sdkmanager "platform-tools" "platforms;android-37.0" "build-tools;37.0.0" "ndk;28.0.13004108" >/dev/null

log "done. Build with:"
log "  cd android && ANDROID_HOME=$ANDROID_HOME ./gradlew assembleDebug testDebugUnitTest lintDebug"
