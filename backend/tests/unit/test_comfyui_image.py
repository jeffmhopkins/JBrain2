"""The ComfyUI image (deploy/Dockerfile.comfyui): kyuz0's base with its ROCm runtime patched.

It builds on the box from Ops -> Update, which the owner runs with no terminal (CLAUDE.md
#10), and the base is 22 GB, too big to build in CI. These pin what makes the build
reproducible and safe to run beside Gufo; CI's `comfyui-patch` job applies the patch to
rocm-systems at the pinned commit and checks it still matches Gufo's copy.
"""

import re
from pathlib import Path

import yaml

_ROOT = Path(__file__).resolve().parents[3]
_DOCKERFILE = _ROOT / "deploy" / "Dockerfile.comfyui"
_REQUIREMENTS = _ROOT / "deploy" / "comfyui-requirements.txt"
_COMPOSE = _ROOT / "deploy" / "docker-compose.yml"
_UPDATE = _ROOT / "deploy" / "update-inner.sh"
_PATCH = _ROOT / "deploy" / "patches" / "comfyui-rocr" / "rocr-fixed-cwsr.patch"


def _arg(name: str) -> str:
    m = re.search(rf"^ARG {name}=(\S*)", _DOCKERFILE.read_text(), re.M)
    assert m, f"Dockerfile.comfyui no longer declares ARG {name}"
    return m.group(1)


def _comfyui_service() -> str:
    text = _COMPOSE.read_text()
    m = re.search(r"^  comfyui:\n(.*?)(?=^  \S|\Z)", text, re.M | re.S)
    assert m, "docker-compose.yml has no comfyui service"
    return m.group(1)


def test_base_and_its_inputs_are_pinned() -> None:
    base = _arg("COMFYUI_BASE")
    assert re.fullmatch(r"docker\.io/kyuz0/amd-strix-halo-comfyui@sha256:[0-9a-f]{64}", base)
    assert re.fullmatch(r"[0-9a-f]{64}", _arg("ROCM_SDK_DEVEL_SHA256"))
    assert re.fullmatch(r"[0-9a-f]{40}", _arg("ROCM_SYSTEMS_COMMIT"))
    assert re.fullmatch(r"[0-9a-f]{40}", _arg("COMFYUI_COMMIT"))


def test_the_newer_comfyui_cannot_replace_the_bases_torch() -> None:
    # PyPI's torch is a CUDA build: one pulled in as a dependency would leave no ROCm.
    text = _DOCKERFILE.read_text()
    assert "pip install --no-cache-dir --no-deps --require-hashes" in text
    pins = [ln for ln in _REQUIREMENTS.read_text().splitlines() if ln and ln[0] != "#"]
    assert [re.split("==", p)[0] for p in pins] == [
        "comfy-aimdo",
        "comfy-kitchen",
        "comfyui-frontend-package",
    ]
    for pin in pins:
        assert re.fullmatch(r"[a-z-]+==[0-9.]+ --hash=sha256:[0-9a-f]{64}", pin), pin


def test_the_build_refuses_a_comfyui_that_does_not_start_with_its_nodes() -> None:
    # A node that fails to import only logs, and klein 9B is unusable without ComfyUI-GGUF.
    text = _DOCKERFILE.read_text()
    assert "python main.py --cpu --quick-test-for-ci" in text
    assert "grep -q 'custom_nodes/ComfyUI-GGUF$' /tmp/boot.log" in text
    assert "! grep -E '(IMPORT|PRESTARTUP) FAILED' /tmp/boot.log" in text


def test_compose_builds_the_patched_image_on_the_same_base() -> None:
    svc = _comfyui_service()
    assert "image: jbrain2-comfyui:local" in svc
    assert "dockerfile: deploy/Dockerfile.comfyui" in svc
    # The base is the Dockerfile's alone: an override here could move it under a runtime
    # built for another ROCm.
    assert "COMFYUI_BASE" not in svc
    # ROCm still needs both device nodes and the gfx override.
    assert "/dev/kfd:/dev/kfd" in svc and "/dev/dri:/dev/dri" in svc
    assert 'HSA_OVERRIDE_GFX_VERSION: "11.5.1"' in svc


def test_the_patch_keeps_queue_areas_resident_on_gfx1151() -> None:
    patch = _PATCH.read_text()
    for path in (
        "libhsakmt/src/queues.c",
        "runtime/hsa-runtime/core/runtime/amd_loader_context.cpp",
        "runtime/hsa-runtime/core/runtime/amd_memory_region.cpp",
    ):
        assert f"+++ b/{path}" in patch, path
    assert "node.EngineId.ui32.Minor == 5 && node.EngineId.ui32.Stepping == 1" in patch
    assert "AllocateNonPaged" in patch
    assert "mem_flag_.ui32.NonPaged = 1" in patch


def test_the_build_refuses_a_runtime_that_is_not_a_drop_in() -> None:
    text = _DOCKERFILE.read_text()
    # The manifest's commit must be the pinned one, the patch must apply whole, the new
    # library may need nothing the old did not and must export all it did, and torch must
    # map the patched file.
    assert '= "${ROCM_SYSTEMS_COMMIT}" ]' in text
    assert "git -C /src/projects/rocr-runtime apply" in text
    assert "comm -13 /tmp/needed.old /tmp/needed.new" in text
    assert "comm -23 /tmp/syms.old /tmp/syms.new" in text
    assert "torch loaded an unpatched runtime" in text


def test_update_builds_it_only_when_image_generation_is_on() -> None:
    text = _UPDATE.read_text()
    m = re.search(
        r"if grep -q '\^COMFYUI_ENABLED=true' \.env; then\n"
        r"  if run_bounded \"\$COMFYUI_BUILD_TIMEOUT_S\" "
        r"docker compose --profile comfyui build comfyui; then\n"
        r"    docker compose --profile comfyui up -d --no-start comfyui",
        text,
    )
    assert m, "update-inner.sh no longer builds comfyui behind COMFYUI_ENABLED"
    # Inside the quiesced window, so the build never runs beside a loaded model and the
    # restore starts the new container only if it was running.
    build = m.start()
    assert text.index("\nquiesce_stack\n") < build < text.index("\nunquiesce_stack\n")


def test_comfyui_caps_its_gpu_queues_and_gufo_has_no_memory_cap() -> None:
    # gfx1151 maps eight compute queues across every process; a HIP process takes its cap
    # plus one, so ComfyUI at 1 (2 queues) leaves room beside Gufo (3) and a third process.
    assert 'GPU_MAX_HW_QUEUES: "1"' in _comfyui_service()
    # A cgroup memory.max on Gufo makes it cap its budget at free GTT (gufo#2159).
    gufo = re.search(r"^  gufo:\n(.*?)(?=^  \S|\Z)", _COMPOSE.read_text(), re.M | re.S)
    assert gufo and "mem_limit" not in gufo.group(1) and "memory:" not in gufo.group(1)


def test_comfyui_runs_without_pinned_memory() -> None:
    # A partial unload into pinned host RAM faulted the GPU mid-track (2026-12-21); on an
    # integrated GPU pinning buys nothing, so the flag stays until the base turns it off itself.
    cmd = yaml.safe_load(_COMPOSE.read_text())["services"]["comfyui"]["command"]
    assert "--disable-pinned-memory" in cmd


def test_comfyui_keeps_one_copy_of_its_weights() -> None:
    # GPU and CPU memory are the same RAM on this box: offloading to the CPU copied the weights
    # there on every free, and only a restart gave them back (2026-12-21).
    cmd = yaml.safe_load(_COMPOSE.read_text())["services"]["comfyui"]["command"]
    assert "--gpu-only" in cmd
    # It also keeps ComfyUI's dynamic VRAM off, which ROCm 7.14 and later get by default and
    # which has open hang and wrong-output reports there (comfy-aimdo#131, #156).
    assert "--enable-dynamic-vram" not in cmd


def test_comfyui_never_pins_weights_to_copy_them() -> None:
    # This base's ROCm pins mmap-backed weights to copy them to the GPU, where later ROCm
    # stages them on gfx1151. The value is in MiB, so it must exceed any single weight to mean
    # "never".
    env = yaml.safe_load(_COMPOSE.read_text())["services"]["comfyui"]["environment"]
    assert int(env["GPU_PINNED_MIN_XFER_SIZE"]) >= 65536
