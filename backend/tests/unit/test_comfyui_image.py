"""The ComfyUI image (deploy/Dockerfile.comfyui): kyuz0's base with its ROCm runtime patched.

It builds on the box from Ops -> Update, which the owner runs with no terminal (CLAUDE.md
#10), and the base is 22 GB, too big to build in CI. These pin what makes the build
reproducible and safe to run beside Gufo; CI's `comfyui-patch` job applies the patch to
rocm-systems at the pinned commit and checks it still matches Gufo's copy.
"""

import importlib.util
import json
import os
import re
import struct
from pathlib import Path
from types import ModuleType

import pytest
import yaml

_ROOT = Path(__file__).resolve().parents[3]
_DOCKERFILE = _ROOT / "deploy" / "Dockerfile.comfyui"
_REQUIREMENTS = _ROOT / "deploy" / "comfyui-requirements.txt"
_COMPOSE = _ROOT / "deploy" / "docker-compose.yml"
_UPDATE = _ROOT / "deploy" / "update-inner.sh"
_NODES = _ROOT / "deploy" / "comfyui_nodes"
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


def _stream_weights() -> ModuleType:
    path = _NODES / "jbrain_stream_weights" / "__init__.py"
    spec = importlib.util.spec_from_file_location("jbrain_stream_weights", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_streamed_weights_are_the_files_own_bytes(tmp_path: Path) -> None:
    sw = _stream_weights()
    # Not a whole number of chunks, and not where a chunk starts.
    a, b = os.urandom(24), os.urandom(2 * sw.CHUNK_BYTES + 12345)
    header = json.dumps(
        {
            "__metadata__": {"format": "pt"},
            "a": {"dtype": "U8", "shape": [len(a)], "data_offsets": [0, len(a)]},
            "b": {"dtype": "U8", "shape": [len(b)], "data_offsets": [len(a), len(a) + len(b)]},
        }
    ).encode()
    path = tmp_path / "w.safetensors"
    path.write_bytes(struct.pack("<Q", len(header)) + header + a + b)

    ranges = sw.tensor_ranges(str(path))
    assert set(ranges) == {"a", "b"}
    assert sw.read_range(str(path), *ranges["a"])[:] == a
    assert sw.read_range(str(path), *ranges["b"])[:] == b


def test_a_cut_off_weights_file_raises_instead_of_loading_zeros(tmp_path: Path) -> None:
    sw = _stream_weights()
    path = tmp_path / "w.safetensors"
    path.write_bytes(b"x" * 100)
    with pytest.raises(OSError, match="ends inside a tensor"):
        sw.read_range(str(path), 50, 51)


def test_the_build_checks_the_streamed_weights_against_the_file() -> None:
    text = _DOCKERFILE.read_text()
    assert "COPY deploy/comfyui_nodes/jbrain_stream_weights /opt/ComfyUI/custom_nodes/" in text
    assert "grep -q 'custom_nodes/jbrain_stream_weights$' /tmp/boot.log" in text
    assert "python /tmp/check_stream_weights.py" in text


def _preview_sync() -> ModuleType:
    path = _NODES / "jbrain_preview_sync" / "__init__.py"
    spec = importlib.util.spec_from_file_location("jbrain_preview_sync", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _GpuTensor:
    """Stands in for a preview on the GPU: says whether it was brought to the CPU first."""

    def __init__(self, device: str = "cuda") -> None:
        self.device = device
        self.moves: list[tuple[tuple[object, ...], dict[str, object]]] = []

    def to(self, *args: object, **kwargs: object) -> "_GpuTensor":
        self.moves.append((args, kwargs))
        return _GpuTensor("cpu")


def test_a_preview_is_on_the_cpu_before_comfyui_reads_it() -> None:
    # ComfyUI copies with non_blocking=True and reads the bytes before they land: a black
    # first preview, then the last render's picture in every later one (owner, 2026-12-29).
    ps = _preview_sync()
    seen: list[tuple[str, tuple[object, ...]]] = []
    module = ModuleType("latent_preview")
    module.preview_to_image = lambda t, *a: seen.append((t.device, a)) or "img"  # type: ignore[attr-defined]
    ps.install(module)
    gpu = _GpuTensor()
    assert module.preview_to_image(gpu, False) == "img"  # type: ignore[attr-defined]
    assert gpu.moves == [(("cpu",), {})]  # blocking: no non_blocking flag
    assert seen == [("cpu", (False,))]


def test_the_preview_sync_installs_once() -> None:
    ps = _preview_sync()
    module = ModuleType("latent_preview")
    module.preview_to_image = lambda t: t  # type: ignore[attr-defined]
    ps.install(module)
    wrapped = module.preview_to_image  # type: ignore[attr-defined]
    ps.install(module)
    assert module.preview_to_image is wrapped  # type: ignore[attr-defined]


def test_the_build_loads_and_checks_the_preview_sync() -> None:
    text = _DOCKERFILE.read_text()
    assert "COPY deploy/comfyui_nodes/jbrain_preview_sync /opt/ComfyUI/custom_nodes/" in text
    assert "grep -q 'custom_nodes/jbrain_preview_sync$' /tmp/boot.log" in text
    assert "python /tmp/check_preview_sync.py" in text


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


def test_comfyui_keeps_rocms_pinned_copies() -> None:
    # With them off, a cold klein 4B picture took 109 s on the box instead of 44-45 (one run,
    # 2026-12-23).
    env = yaml.safe_load(_COMPOSE.read_text())["services"]["comfyui"]["environment"]
    assert "GPU_PINNED_MIN_XFER_SIZE" not in env
