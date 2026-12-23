"""Read model weights from disk as each layer loads, instead of through safetensors' mmap.

safetensors maps a file private and writable, and ROCm appears to pin the source of a CPU-to-GPU
copy for writing, which makes the kernel fault in and duplicate each page, 4 KB at a time. On
the box klein 4B's text encoder loaded at about 330 MB/s that way, and free memory fell by its
8 GB a second time (2026-12-23). Here each tensor is read into a buffer of its own just before
its copy and let go after it, so a load holds one layer beside the GPU's copy.

Only the bytes' route changes, and a tensor this can't read loads the way it always did. One that
was edited between opening the file and loading it is caught by samples, so an edit to a few rows
could be missed; no loader here makes one. GGUF files and VAEs (built on the CPU, then moved) keep
their own route.
"""

import json
import logging
import mmap
import os
import struct
import sys
import time
from concurrent.futures import ThreadPoolExecutor

# Below this a tensor's page faults cost less than a buffer of its own.
MIN_TENSOR_BYTES = 1 << 20
CHUNK_BYTES = 4 << 20
SAMPLES = 16
READERS = 4
_TAG = "_jbrain_file_range"
_pool = ThreadPoolExecutor(READERS, thread_name_prefix="stream-weights")


def tensor_ranges(path):
    """{tensor name: (offset in the file, bytes)} from a safetensors header."""
    with open(path, "rb") as f:
        size = struct.unpack("<Q", f.read(8))[0]
        header = json.loads(f.read(size))
    header.pop("__metadata__", None)
    return {
        name: (
            8 + size + info["data_offsets"][0],
            info["data_offsets"][1] - info["data_offsets"][0],
        )
        for name, info in header.items()
    }


def file_id(path):
    st = os.stat(path)
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def drop_cache(path, offset, size):
    """The render counts page cache as used memory, and nothing reads these bytes again."""
    try:
        fd = os.open(path, os.O_RDONLY)
        try:
            os.posix_fadvise(fd, offset, size, os.POSIX_FADV_DONTNEED)
        finally:
            os.close(fd)
    except OSError:
        pass


def read_range(path, offset, size):
    """The bytes as an anonymous mapping, which goes back to the system with its last reference
    (a malloc'd buffer may not). Private, because Python's default is shared memory, which fills
    at about half the speed. Raises OSError when any part can't be read."""
    buf = mmap.mmap(-1, size, flags=mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS)
    fd = os.open(path, os.O_RDONLY)
    try:

        def read(start):
            with memoryview(buf) as whole, whole[start : start + CHUNK_BYTES] as part:
                done = 0
                while done < len(part):
                    with part[done:] as rest:
                        got = os.preadv(fd, [rest], offset + start + done)
                    if got == 0:
                        raise OSError(f"{path} ends inside a tensor")
                    done += got

        # Every read has to finish before the descriptor closes, even when one fails.
        reads = [_pool.submit(read, start) for start in range(0, size, CHUNK_BYTES)]
        # As text: a kept exception holds this frame, and so the buffer, until a GC run.
        errors = [str(e) for e in [r.exception() for r in reads] if e is not None]
        if errors:
            raise OSError(errors[0])
    finally:
        os.close(fd)
    return buf


def copied_to_gpu(param):
    """Only a copy onto the GPU pins its source."""
    return param.device.type == "cuda"


def install():
    import comfy.memory_management
    import comfy.utils
    import torch

    load_file = comfy.utils.load_torch_file
    load_own = torch.nn.Module._load_from_state_dict
    load_all = torch.nn.Module.load_state_dict
    streamed = {"bytes": 0, "seconds": 0.0}

    def load_torch_file(ckpt, *args, **kwargs):
        result = load_file(ckpt, *args, **kwargs)
        # Dynamic VRAM (aimdo) has a file reader of its own.
        if comfy.memory_management.aimdo_enabled or not str(ckpt).lower().endswith(
            (".safetensors", ".sft")
        ):
            return result
        sd = result[0] if isinstance(result, tuple) else result
        try:
            opened = file_id(ckpt)
            for name, (offset, size) in tensor_ranges(ckpt).items():
                t = sd.get(name)
                if t is None or size < MIN_TENSOR_BYTES or t.device.type != "cpu":
                    continue
                if t.nbytes == size:
                    setattr(t, _TAG, (str(ckpt), opened, offset, size))
        except Exception:
            logging.exception("stream-weights: %s loads through its mmap", ckpt)
        return result

    def same_samples(a, b):
        # A tensor written to since the file was opened (a scale applied in place) no longer
        # holds what the file does. ComfyUI's inference mode keeps no version counter to ask, and
        # comparing all of it would bring back the page faults this avoids.
        a, b = (x.reshape(-1).view(torch.uint8) for x in (a, b))
        last = a.numel() - 64
        starts = [last * i // (SAMPLES - 1) for i in range(SAMPLES)]
        return all(torch.equal(a[s : s + 64], b[s : s + 64]) for s in starts)

    def from_file(t):
        tag = getattr(t, _TAG, None)
        if tag is None or not t.is_contiguous():
            return None
        path, opened, offset, size = tag
        started = time.perf_counter()
        try:
            if file_id(path) != opened:
                return None
            buf = read_range(path, offset, size)
            fresh = torch.frombuffer(buf, dtype=t.dtype).view(t.shape)
            if not same_samples(t, fresh):
                return None
        except Exception:
            logging.exception("stream-weights: a tensor of %s loads through its mmap", path)
            return None
        drop_cache(path, offset, size)
        streamed["bytes"] += size
        streamed["seconds"] += time.perf_counter() - started
        return fresh

    def _load_from_state_dict(self, state_dict, prefix, *args, **kwargs):
        mapped = {}
        for name, param in self._parameters.items():
            key = prefix + name
            if param is None or not copied_to_gpu(param) or key not in state_dict:
                continue
            fresh = from_file(state_dict[key])
            if fresh is not None:
                mapped[key] = state_dict[key]
                state_dict[key] = fresh
                del fresh
        try:
            return load_own(self, state_dict, prefix, *args, **kwargs)
        finally:
            state_dict.update(mapped)

    def load_state_dict(self, *args, **kwargs):
        before, started = dict(streamed), time.perf_counter()
        result = load_all(self, *args, **kwargs)
        size = streamed["bytes"] - before["bytes"]
        if size:
            logging.info(
                "stream-weights: %s, %.2f GB in %.1f s (%.1f s reading)",
                type(self).__name__,
                size / 1e9,
                time.perf_counter() - started,
                streamed["seconds"] - before["seconds"],
            )
        return result

    comfy.utils.load_torch_file = load_torch_file
    torch.nn.Module._load_from_state_dict = _load_from_state_dict
    torch.nn.Module.load_state_dict = load_state_dict


# The unit tests import this without ComfyUI or torch.
if "comfy.utils" in sys.modules:
    install()

NODE_CLASS_MAPPINGS = {}
