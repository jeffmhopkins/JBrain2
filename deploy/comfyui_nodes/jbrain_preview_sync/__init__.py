"""Bring each live preview to the CPU before reading it, so it is that step's picture.

ComfyUI's `latent_preview.preview_to_image` copies the preview off the GPU with
`non_blocking=True` and reads the copy with `.numpy()` on the next line. A non-blocking
GPU-to-CPU copy lands in pinned memory and returns before the bytes arrive, so the read can win
the race. On the box it won every time: a fresh pinned buffer reads as zeros, which was the black
first preview, and torch's pinned allocator hands a freed buffer of the same size back, which
held the last render's preview, so every later render showed the one before it (owner,
2026-12-29). Moving the tensor to the CPU first makes the copy a blocking one; the preview is a
few hundred kilobytes, so waiting for it costs nothing next to a sampler step.

ComfyUI's own code is left as it is: its previewers call the module's `preview_to_image` by name,
so replacing that one function covers latent2rgb and TAESD alike.
"""

import logging
import sys

_TAG = "_jbrain_preview_sync"


def synced(original):
    def preview_to_image(latent_image, *args, **kwargs):
        return original(latent_image.to("cpu"), *args, **kwargs)

    setattr(preview_to_image, _TAG, original)
    return preview_to_image


def install(module):
    if getattr(module.preview_to_image, _TAG, None) is not None:
        return
    module.preview_to_image = synced(module.preview_to_image)
    logging.info("preview-sync: live previews are copied off the GPU before they are read")


# The unit tests import this without ComfyUI or torch.
if "comfy.utils" in sys.modules:
    import latent_preview

    install(latent_preview)

NODE_CLASS_MAPPINGS = {}
