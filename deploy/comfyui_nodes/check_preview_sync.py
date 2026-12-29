"""Image-build check for jbrain_preview_sync: ComfyUI's previewers go through it.

Runs inside the ComfyUI image (Dockerfile.comfyui). The build has no GPU, so the race it closes
cannot happen here; this checks that the node took hold of the function ComfyUI's previewers
call and that a preview still comes out right through it.
"""

import sys

import comfy.cli_args

comfy.cli_args.args.cpu = True  # before anything asks for the GPU the build lacks

import comfy.latent_formats  # noqa: E402
import comfy.utils  # noqa: E402
import latent_preview  # noqa: E402
import numpy as np  # noqa: E402
import torch  # noqa: E402

sys.path.insert(0, "custom_nodes")
import jbrain_preview_sync as ps  # noqa: E402  (it installs itself once comfy.utils is loaded)

assert getattr(latent_preview.preview_to_image, ps._TAG, None) is not None, "not installed"
ps.install(latent_preview)
assert getattr(getattr(latent_preview.preview_to_image, ps._TAG), ps._TAG, None) is None, (
    "installed twice"
)

fmt = comfy.latent_formats.Flux2()
previewer = latent_preview.Latent2RGBPreviewer(
    fmt.latent_rgb_factors, fmt.latent_rgb_factors_bias, fmt.latent_rgb_factors_reshape
)
latent = torch.randn(1, 128, 8, 6, generator=torch.Generator().manual_seed(0))
want = ((torch.nn.functional.linear(
    fmt.latent_rgb_factors_reshape(latent)[0].movedim(0, -1),
    torch.tensor(fmt.latent_rgb_factors).transpose(0, 1),
    bias=torch.tensor(fmt.latent_rgb_factors_bias),
) + 1) / 2).clamp(0, 1).mul(255).to(torch.uint8).numpy()
got = np.asarray(previewer.decode_latent_to_preview(latent))
assert got.shape == want.shape and np.abs(got.astype(int) - want.astype(int)).max() <= 1, (
    "a preview through jbrain_preview_sync is not the latent's"
)
print("preview sync installed; a FLUX.2 preview decodes through it")
