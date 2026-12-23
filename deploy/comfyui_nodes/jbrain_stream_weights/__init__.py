"""Read model weights from disk as each layer loads, instead of through safetensors' mmap.

safetensors maps a file private and writable, and ROCm appears to pin the source of a CPU-to-GPU
copy for writing, which makes the kernel fault in and duplicate each page, 4 KB at a time. On
the box klein 4B's text encoder loaded at about 330 MB/s that way, and free memory fell by its
8 GB a second time (2026-12-23). Here each tensor is read into a buffer of its own just before
its copy and let go after it, so a load holds one layer beside the GPU's copy.

Only the bytes' route changes, and a tensor this can't read loads the way it always did. One that
was edited between opening the file and loading it is caught by samples, so an edit to a few rows
could be missed; no loader here makes one. VAEs (built on the CPU, then moved) keep their own route.

GGUF files (klein 9B) are mapped by the gguf package and ComfyUI-GGUF gives a layer the mapping
itself as its weight, to be moved to the GPU later. The render's watchdog drops their page cache
meanwhile, and one cold load read the diffusion file about twice (2026-12-23). Here each such weight
goes from disk to the GPU as the model is assembled. The gguf reader is also quicker: it walked
the 300,000 tokenizer strings of klein 9B's text encoder one numpy call at a time, about 5 s an open
on a 4-core machine, and ComfyUI-GGUF opens each file twice.
"""

import json
import logging
import mmap
import os
import struct
import sys
import time
import weakref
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


def gguf_device():
    """Where GGUF weights go as they load, or None to leave them mapped. Only when models live on
    the GPU outright: else ComfyUI may mean to keep some of one in CPU memory."""
    import comfy.cli_args
    import comfy.model_management

    if comfy.cli_args.args.gpu_only:
        return comfy.model_management.get_torch_device()
    return None


class GgufMaps:
    """The GGUF files mapped now, to find the file range under a tensor by its address."""

    def __init__(self):
        self._maps = []

    def add(self, path, data):
        # The mmap object, not the array: views of the array keep only the mmap alive.
        self._maps = [m for m in self._maps if m[0]() is not None]
        self._maps.append(
            (weakref.ref(data._mmap), data.ctypes.data, data.nbytes, path, file_id(path))
        )

    def find(self, address, size):
        for ref, base, length, path, opened in self._maps:
            if ref() is not None and base <= address and address + size <= base + length:
                return path, opened, address - base, size
        return None


def install_fast_gguf_strings(reader_class):
    """Read an array of strings in one pass. The fields come out as the reader's own would."""
    import numpy as np
    from gguf import GGUFValueType

    slow = reader_class._get_field_parts

    def _get_field_parts(self, orig_offs, raw_type):
        if raw_type != GGUFValueType.ARRAY or self.byte_order != "I" or sys.byteorder != "little":
            return slow(self, orig_offs, raw_type)
        kind, count = self._get(orig_offs, np.uint32), self._get(orig_offs + 4, np.uint64)
        if kind[0] != GGUFValueType.STRING or count[0] == 0:
            return slow(self, orig_offs, raw_type)
        data, parts, at = self.data.view(np.ndarray), [kind, count], orig_offs + 12
        length_at, end = struct.Struct("<Q").unpack_from, len(data)
        for _ in range(int(count[0])):
            text = at + 8
            stop = text + length_at(data, at)[0]
            if stop > end:
                raise ValueError("a GGUF string runs past the end of the file")
            parts.append(data[at:text].view(np.uint64))
            parts.append(data[text:stop])
            at = stop
        types = [GGUFValueType.ARRAY, GGUFValueType.STRING]
        return at - orig_offs, parts, list(range(3, len(parts), 2)), types

    reader_class._get_field_parts = _get_field_parts


def install():
    import comfy.memory_management
    import comfy.utils
    import torch

    load_file = comfy.utils.load_torch_file
    load_own = torch.nn.Module._load_from_state_dict
    load_all = torch.nn.Module.load_state_dict
    streamed = {"bytes": 0, "seconds": 0.0}
    gguf_maps = GgufMaps()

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

    def from_file(t, tag):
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
            fresh = from_file(state_dict[key], getattr(state_dict[key], _TAG, None))
            if fresh is not None:
                mapped[key] = state_dict[key]
                state_dict[key] = fresh
                del fresh
        try:
            return load_own(self, state_dict, prefix, *args, **kwargs)
        finally:
            state_dict.update(mapped)

    def gguf_on_device(t, device):
        """A mapped GGUF weight as the same tensor on `device`, or the weight as it came."""
        # ComfyUI-GGUF's tensor class reports the shape and dtype the weight dequantizes to.
        raw = t.as_subclass(torch.Tensor)
        if raw.device.type != "cpu" or raw.nbytes < MIN_TENSOR_BYTES:
            return t
        fresh = from_file(raw, gguf_maps.find(raw.data_ptr(), raw.nbytes))
        if fresh is None:
            return t
        moved = fresh.to(device).as_subclass(type(t))
        moved.__dict__.update(t.__dict__)
        return moved

    def load_state_dict(self, state_dict, *args, **kwargs):
        before, started = dict(streamed), time.perf_counter()
        device = None if comfy.memory_management.aimdo_enabled else gguf_device()
        # Rebuilt only for a GGUF model: any other keeps its own dict, metadata included.
        if device is not None and any(hasattr(v, "tensor_type") for v in state_dict.values()):
            state_dict = {
                k: gguf_on_device(v, device) if hasattr(v, "tensor_type") else v
                for k, v in state_dict.items()
            }
        result = load_all(self, state_dict, *args, **kwargs)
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

    try:
        from gguf import GGUFReader
    except ImportError:
        return
    open_reader = GGUFReader.__init__

    def __init__(self, path, *args, **kwargs):
        open_reader(self, path, *args, **kwargs)
        try:
            gguf_maps.add(str(path), self.data)
        except Exception:
            logging.exception("stream-weights: %s loads through its mmap", path)

    GGUFReader.__init__ = __init__
    install_fast_gguf_strings(GGUFReader)


# The unit tests import this without ComfyUI or torch.
if "comfy.utils" in sys.modules:
    install()

NODE_CLASS_MAPPINGS = {}
