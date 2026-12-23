"""Image-build check for jbrain_stream_weights: a model loaded through it holds the file's bytes.

Runs inside the ComfyUI image (Dockerfile.comfyui), with ComfyUI's real loader and layer classes
and in inference mode, which is how ComfyUI runs its nodes.
"""

import os
import sys

import comfy.cli_args

comfy.cli_args.args.cpu = True  # before anything asks for the GPU the build lacks

import comfy.ops  # noqa: E402
import comfy.utils  # noqa: E402
import torch  # noqa: E402
from safetensors.torch import save_file  # noqa: E402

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
print("streamed weights match the file")
