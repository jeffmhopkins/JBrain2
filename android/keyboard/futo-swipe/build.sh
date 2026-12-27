#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# JBrain Keyboard: builds FUTO Swipe (the swipe library and its models), and fetches CleverKeys'
# swipe model, into out/, which the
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

# CleverKeys' swipe model, the third engine (JBrainCleverSwipe): GPL-3.0, from its repo at a pinned commit.
log "fetching CleverKeys' swipe model"
mkdir -p "$out/assets/cleverkeys_swipe"
curl -sSfL --retry 4 -o "$out/assets/cleverkeys_swipe/ctc_swipe_encoder.onnx" \
    "https://raw.githubusercontent.com/tribixbite/CleverKeys/3714ec9b86f2212692f1e8aa30874349904ce7c4/src/main/assets/models/ctc_swipe_encoder.onnx"
echo "84718e6ebc8020176f27b9668e50922a765c96838307b640a8db9ab0549e88e5  $out/assets/cleverkeys_swipe/ctc_swipe_encoder.onnx" \
    | sha256sum -c --quiet -
# Its licence and notice (crediting the MIT swipe data it was trained on), and ONNX Runtime's (MIT),
# which runs it, packed beside it.
for f in "LICENSE 3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986 https://raw.githubusercontent.com/tribixbite/CleverKeys/3714ec9b86f2212692f1e8aa30874349904ce7c4/LICENSE" \
    "NOTICE 797e391de7b687625a87b85f24cd527057e1de561d894067c74aa07b206417ab https://raw.githubusercontent.com/tribixbite/CleverKeys/3714ec9b86f2212692f1e8aa30874349904ce7c4/NOTICE" \
    "LICENSE-onnxruntime 2f07c72751aed99790b8a4869cf2311df85a860b22ded05fa22803587a48922c https://raw.githubusercontent.com/microsoft/onnxruntime/v1.21.1/LICENSE"; do
    set -- $f
    curl -sSfL --retry 4 -o "$out/assets/cleverkeys_swipe/$1" "$3"
    echo "$2  $out/assets/cleverkeys_swipe/$1" | sha256sum -c --quiet -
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

# ExecuTorch generates its kernels with Python (torchgen and its helpers); the library's Makefile would
# make that venv from whatever PyPI serves today. This makes it first from pinned, checksummed files,
# since what it runs ends up in the published APK; the Makefile then leaves it be.
venv="$work/.venv"
py="$(python3 -c 'import sys; print(f"cp{sys.version_info[0]}{sys.version_info[1]}")')"
# Names the pins (this script) and the Python, so a change to either makes the venv again.
pinned="$(cat "$0" | sha256sum | cut -d' ' -f1)-$py"
if [ "$(cat "$venv/.pinned" 2>/dev/null)" != "$pinned" ]; then
    log "making the codegen venv from pinned wheels"
    rm -rf "$venv"
    case "$py" in
        cp312) pyyaml="04/ab/fceba584a2f90d2a598200c932c94f1c2ce6f01290a0b0a4971097e46004/pyyaml-6.0.5-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl 16aa9de7f6e3f71936a4bd131b00fe968a35c5964ae7a2af6395c69686860426" ;;
        cp313) pyyaml="6d/02/123fb71a562339d0d384f474ebd0020cf4abb4520716ba5e68b52aa69a43/pyyaml-6.0.5-cp313-cp313-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl 7ff4001d34d9ff63ad938638843db68848258d6c7f5d3590b2fd95ace847002e" ;;
        *) log "needs Python 3.12 or 3.13 (found $py)"; exit 1 ;;
    esac
    wheels="$work/wheels"
    mkdir -p "$wheels"
    printf '%s\n' \
        "5c/ca/22ec0453672516eea31f2fc245505b7aef435e5b4b9d76a08b846fafc0c9/cmake-4.5.1-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl 05f9049726eea26e73392069898c454035e0e27b81a0b17bbaab92250e38fe08" \
        "49/d3/b8441a820a491ddfc024b0b0cf0393375b75ea13866d9c66727e54c2fc80/typing_extensions-4.16.0-py3-none-any.whl 481caa481374e813c1b176ada14e97f1f67a4539ce9cfeb3f350d78d6370c2e8" \
        "$pyyaml" | while read -r path sum; do
        f="$wheels/${path##*/}"
        curl -sSfL --retry 4 -o "$f" "https://files.pythonhosted.org/packages/$path"
        echo "$sum  $f" | sha256sum -c --quiet -
    done
    python3 -m venv "$venv"
    "$venv/bin/python3" -m pip install -q --no-index --no-deps "$wheels"/*.whl
    # torchgen alone, out of the torch release ExecuTorch v1.2.0 pins (pure Python, so any of its
    # wheels carries the same files).
    torch="$wheels/torch.whl"
    curl -sSfL --retry 4 -o "$torch" \
        "https://download.pytorch.org/whl/cpu/torch-2.10.0%2Bcpu-cp312-cp312-manylinux_2_28_x86_64.whl"
    echo "ee40b8a4b4b2cf0670c6fd4f35a7ef23871af956fecb238fbf5da15a72650b1d  $torch" | sha256sum -c --quiet -
    "$venv/bin/python3" -c "import sys, sysconfig, zipfile; z = zipfile.ZipFile(sys.argv[1]); \
        [z.extract(n, sysconfig.get_path('purelib')) for n in z.namelist() if n.startswith('torchgen/')]" "$torch"
    rm -rf "$wheels"
    echo "$pinned" > "$venv/.pinned"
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
