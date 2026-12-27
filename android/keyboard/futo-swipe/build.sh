#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# JBrain Keyboard: builds FUTO Swipe (the swipe library and its models) into out/, which the
# keyboard's Gradle build packs into the APK (app/build.gradle.kts). The library is GPL-3.0 as this
# keyboard is, and is built here from a pinned commit so the APK's copy always has its source; the
# models are under the FUTO Model Weights License 1.0 (out/assets/futo_swipe/LICENSE.md), which asks
# for the "Powered by FUTO Swipe" line the keyboard's settings show.
#
# Idempotent: a finished out/ for these same pins is left alone, so Gradle can call it every build.
# Needs the NDK android/setup-android-sdk.sh installs, python3-venv, cmake, and about 3 minutes.
set -euo pipefail

SWIPE_LIBRARY=https://gitlab.futo.org/keyboard/swipe-library.git
SWIPE_COMMIT=e8ade0e03bc18e9609e1f56afbd4394049185a99
MODELS=https://huggingface.co/futo-org/futo-swipe/resolve/0a9a44bbe4d5b8aa8d1ff579ffc40d4861ae2467
NDK_VERSION=28.0.13004108
ABI=arm64-v8a

# Each model file the keyboard loads, with the sha256 it must have.
FILES="
LICENSE.md ef6b4f6437efa0a2929de351b10c16a8c870b32e1c23054ac76af61531f5db21
honorable_sturgeon/metadata.json af24e004ca7241aa31d0e97f5730b9e6daf7f388abd2e775bf80a2024b8f071f
honorable_sturgeon/model_fp32.pte 725242bab5d14345e96ff214e8de2bfbc1f962c232d320df9c24cb82ffd1fbaf
magic_macaw/metadata.json 65ffc8890de41782eb3322aa96f31df24463ea434a200d3ce84aad4fe7c28a11
magic_macaw/model_fp32.pte 01eaf16ac4bc0f1ed0698c240807f0e95e6d427bcf6de04983ffc50736744d85
hungry_jellyfish/metadata.json 3daee38ea94796b676e7f60c3e1cf22525d5ae4dbdfa2787979a99e4573d9495
hungry_jellyfish/context_lm.pte 74d29f56a513c0c60abcd43df3b16a6b68925cdf4e97e51b094a5275ec2810d7
hungry_jellyfish/vocab.txt a7db66376783b5a23ee3d4a2aaa8f2499fd9b35f975e92bcb248664c2cf6ebd1
"

here="$(cd "$(dirname "$0")" && pwd)"
out="$here/out"
work="${FUTO_SWIPE_WORK:-$here/work}"
log() { printf '[futo-swipe] %s\n' "$*"; }

# The stamp names everything that went into out/, so a change to any pin or to this folder's own
# sources rebuilds it.
stamp="$(cat "$0" "$here/jbrain_trie_jni.cpp" | sha256sum | cut -d' ' -f1)"
if [ -f "$out/.stamp" ] && [ "$(cat "$out/.stamp")" = "$stamp" ]; then
    exit 0
fi
rm -rf "$out"
mkdir -p "$out/assets/futo_swipe" "$out/jniLibs/$ABI"

log "fetching the models"
echo "$FILES" | while read -r name sum; do
    [ -n "$name" ] || continue
    dest="$out/assets/futo_swipe/$name"
    mkdir -p "$(dirname "$dest")"
    curl -sSfL --retry 4 -o "$dest" "$MODELS/$name"
    echo "$sum  $dest" | sha256sum -c --quiet -
done

ANDROID_HOME="${ANDROID_HOME:-$HOME/android-sdk}"
export ANDROID_NDK_HOME="$ANDROID_HOME/ndk/$NDK_VERSION"
[ -d "$ANDROID_NDK_HOME" ] || { log "no NDK at $ANDROID_NDK_HOME (android/setup-android-sdk.sh)"; exit 1; }

if [ "$(git -C "$work" rev-parse HEAD 2>/dev/null)" != "$SWIPE_COMMIT" ]; then
    log "fetching the swipe library at $SWIPE_COMMIT"
    rm -rf "$work"
    git init -q "$work"
    git -C "$work" remote add origin "$SWIPE_LIBRARY"
    git -C "$work" fetch -q --depth 1 origin "$SWIPE_COMMIT"
    git -C "$work" checkout -q FETCH_HEAD
    git -C "$work" submodule update -q --init --recursive --depth 1
fi

# Our one addition: a trie built from the keyboard's own dictionaries, which the library's Kotlin
# interface takes as native handles but offers no way to make.
cp "$here/jbrain_trie_jni.cpp" "$work/jni/"
grep -q jbrain_trie_jni "$work/CMakeLists.txt" || sed -i \
    's#add_library(swipe_jni SHARED jni/swipe_jni.cpp)#add_library(swipe_jni SHARED jni/swipe_jni.cpp jni/jbrain_trie_jni.cpp)#' \
    "$work/CMakeLists.txt"
grep -q jbrain_trie_jni "$work/CMakeLists.txt" || { log "could not add our JNI file to the library's build"; exit 1; }

log "building the swipe library for $ABI"
make -C "$work" "android-$ABI" JOBS="$(nproc)" >"$work/build.log" 2>&1 || { tail -50 "$work/build.log"; exit 1; }

cp "$work/build-android-$ABI/libswipe_jni.so" "$out/jniLibs/$ABI/"
# The library is linked against the shared C++ runtime; the keyboard's own engine links it statically.
cp "$ANDROID_NDK_HOME/toolchains/llvm/prebuilt/linux-x86_64/sysroot/usr/lib/aarch64-linux-android/libc++_shared.so" \
    "$out/jniLibs/$ABI/"
"$ANDROID_NDK_HOME/toolchains/llvm/prebuilt/linux-x86_64/bin/llvm-strip" --strip-all "$out/jniLibs/$ABI/"*.so
echo "$stamp" > "$out/.stamp"
log "done: $out"
