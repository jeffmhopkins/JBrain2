"""Real on-disk footprint of provisioned image-model weights.

The image sibling of jbrain.llm.local_weights: report each model's measured size
from the files an operator actually downloaded, rather than the catalog estimate.
These are host/infra files on the read-only weights mount — not application blobs
— so (like host_metrics' /proc read) this sits OUTSIDE the storage abstraction.

Best-effort: returns None when nothing for the model is on this box, and the
caller falls back to the catalog's nominal size. Files shared between models (the
text encoder + VAE) are counted toward each model's own footprint — this is "what
this model needs on disk", not a deduplicated total.
"""

from __future__ import annotations

import json
import os

from jbrain.image_gen.catalog import ImageFile, ImageModel

# Weights are GiB-scale; report in GiB to match the catalog's size_gb units.
_BYTES_PER_GIB = 1024**3


def weights_size_gb(models_dir: str, model: ImageModel) -> float | None:
    """Summed size of `model`'s present weight files, in GiB — or None when none of
    them are on this box. scripts/comfyui-setup.sh places each file at
    `<models_dir>/<dest_subdir>/<basename>`."""
    total = 0
    found = False
    for f in model.files:
        path = os.path.join(models_dir, f.dest_subdir, os.path.basename(f.repo_path))
        try:
            total += os.stat(path).st_size
            found = True
        except OSError:
            continue
    return round(total / _BYTES_PER_GIB, 1) if found else None


# The recommended models the owner removed in Settings, which the update's sync then leaves out
# (deploy/image-models-sync.sh keeps the list, a JSON array of catalog ids).
OWNER_REMOVED = ".owner-removed"


def owner_removed(models_dir: str) -> frozenset[str]:
    """The ids on the owner's removed list; none when it is missing or unreadable, as the sync
    reads it."""
    if not models_dir:
        return frozenset()
    try:
        with open(os.path.join(models_dir, OWNER_REMOVED)) as fh:
            ids = json.load(fh)
    except (OSError, ValueError):
        return frozenset()
    return frozenset(i for i in ids if isinstance(i, str)) if isinstance(ids, list) else frozenset()


# The sync's per-folder record of the repo revision a pinned folder holds
# (deploy/image-models-sync.sh writes it only once the folder is whole).
REVISION_MARKER = ".revision"


def _pin_current(models_dir: str, f: ImageFile) -> bool:
    if f.revision is None:
        return True
    try:
        with open(os.path.join(models_dir, f.dest_subdir, REVISION_MARKER)) as fh:
            return fh.read().strip() == f"{f.hf_repo}@{f.revision}"
    except OSError:
        return False


def is_provisioned(models_dir: str, model: ImageModel) -> bool:
    """Whether EVERY weight file `model` needs is on this box — the installed gate. Read from
    the disk rather than a list in `.env`, so a model the update's sync downloaded is usable
    without a restart, and one it pruned stops being offered at once. A pinned file counts only
    under its folder's current revision marker, so a folder mid-way through a revision change
    (old and new files mixed) is not rendered from."""
    if not models_dir:
        return False
    return all(
        os.path.isfile(os.path.join(models_dir, f.dest_subdir, os.path.basename(f.repo_path)))
        and _pin_current(models_dir, f)
        for f in model.files
    )
