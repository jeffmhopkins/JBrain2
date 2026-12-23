"""Image-build check for jbrain_stream_weights: a model loaded through it holds the file's bytes.

Runs inside the ComfyUI image (Dockerfile.comfyui), with ComfyUI's real loader and layer classes
and in inference mode, which is how ComfyUI runs its nodes.
"""

import importlib
import os
import sys

import comfy.cli_args

comfy.cli_args.args.cpu = True  # before anything asks for the GPU the build lacks

import comfy.ops  # noqa: E402
import comfy.utils  # noqa: E402
import gguf  # noqa: E402
import numpy as np  # noqa: E402
import torch  # noqa: E402
from safetensors.torch import save_file  # noqa: E402

slow_parts = gguf.GGUFReader._get_field_parts
sys.path.insert(0, "custom_nodes")
import jbrain_stream_weights as sw  # noqa: E402  (it installs itself once comfy.utils is loaded)

PATH = "/tmp/check.safetensors"
sw.copied_to_gpu = lambda param: True
reads = []
read_range = sw.read_range
sw.read_range = lambda *a: reads.append(a) or read_range(*a)


class Net(torch.nn.Module):
    def __init__(self):
        super().__init__()
        ops = comfy.ops.manual_cast
        self.big = ops.Linear(1024, 3000, dtype=torch.bfloat16)
        self.cast = ops.Linear(1024, 1500, bias=False, dtype=torch.float16)
        self.table = ops.Embedding(2000, 1024, dtype=torch.bfloat16)
        self.small = ops.Linear(8, 8, dtype=torch.bfloat16)


want = {k: torch.randn(v.shape).to(torch.bfloat16) for k, v in Net().state_dict().items()}
save_file(want, PATH)

with torch.inference_mode():
    net = Net()
    result = net.load_state_dict(comfy.utils.load_torch_file(PATH), strict=False)
    assert not result.missing_keys and not result.unexpected_keys, result
    for key, got in net.state_dict().items():
        assert torch.equal(got, want[key].to(got.dtype)), key
    # The three over a megabyte, one of them a dtype conversion.
    assert len(reads) == 3, reads

    # A tensor scaled after the file was opened keeps the change.
    sd = comfy.utils.load_torch_file(PATH)
    sd["big.weight"] *= 2
    net.load_state_dict(sd)
    assert torch.equal(net.big.weight, want["big.weight"] * 2)

    # A file replaced after it was opened is not read again.
    sd = comfy.utils.load_torch_file(PATH)
    save_file({k: v * 2 for k, v in want.items()}, PATH + ".new")
    os.replace(PATH + ".new", PATH)
    net.load_state_dict(sd)
    assert torch.equal(net.big.weight, want["big.weight"])
    save_file(want, PATH)

    # A failed read loads the old way.
    def fail(*_):
        raise OSError("disk")

    sw.read_range = fail
    net = Net()
    net.load_state_dict(comfy.utils.load_torch_file(PATH))
    assert torch.equal(net.big.weight, want["big.weight"])
os.unlink(PATH)
sw.read_range = read_range

# The same for GGUF, through ComfyUI-GGUF's own loader and layers.
gguf_nodes = importlib.import_module("ComfyUI-GGUF.ops")
gguf_loader = importlib.import_module("ComfyUI-GGUF.loader")
GGUF_PATH = "/tmp/check.gguf"
tokens = [f"tok{i}é" * (i % 5) for i in range(1000)]
writer = gguf.GGUFWriter(GGUF_PATH, "flux")
writer.add_array("tokenizer.ggml.tokens", tokens)
writer.add_array("tokenizer.ggml.scores", [0.5] * 10)
quantized = gguf.quants.quantize(
    np.random.randn(1500, 1024).astype(np.float32), gguf.GGMLQuantizationType.Q8_0
)
writer.add_tensor("big.weight", quantized, raw_dtype=gguf.GGMLQuantizationType.Q8_0)
writer.add_tensor("big.bias", np.random.randn(1500).astype(np.float32))
writer.write_header_to_file()
writer.write_kv_data_to_file()
writer.write_tensors_to_file()
writer.close()

fast = gguf.GGUFReader(GGUF_PATH).fields
sw_parts, gguf.GGUFReader._get_field_parts = gguf.GGUFReader._get_field_parts, slow_parts
slow = gguf.GGUFReader(GGUF_PATH).fields
gguf.GGUFReader._get_field_parts = sw_parts
assert list(fast) == list(slow)
for key, want_field in slow.items():
    got_field = fast[key]
    assert (got_field.data, got_field.types) == (want_field.data, want_field.types), key
    assert len(got_field.parts) == len(want_field.parts), key
    for a, b in zip(got_field.parts, want_field.parts, strict=True):
        assert a.dtype == b.dtype and np.array_equal(a, b), key
assert fast["tokenizer.ggml.tokens"].contents() == tokens


class GgufNet(torch.nn.Module):
    def __init__(self):
        super().__init__()
        self.big = gguf_nodes.GGMLOps.Linear(1024, 1500, dtype=torch.float32)


def load_gguf():
    net = GgufNet()
    net.load_state_dict(gguf_loader.gguf_sd_loader(GGUF_PATH, handle_prefix=None)[0])
    return net


with torch.inference_mode():
    x = torch.randn(4, 1024)
    mapped = load_gguf()  # no --gpu-only here, so nothing is streamed
    reads.clear()
    sw.read_range = lambda *a: reads.append(a) or read_range(*a)
    sw.gguf_device = lambda: torch.device("cpu")
    net = load_gguf()
    assert len(reads) == 1, reads
    assert net.big.weight.data_ptr() != mapped.big.weight.data_ptr()
    assert type(net.big.weight) is type(mapped.big.weight)
    for name in ("tensor_type", "tensor_shape", "compute_dtype", "shape", "dtype"):
        assert getattr(net.big.weight, name) == getattr(mapped.big.weight, name), name
    assert torch.equal(net.big(x), mapped.big(x))
os.unlink(GGUF_PATH)
print("streamed weights match the file")
