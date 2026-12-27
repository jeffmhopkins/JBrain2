"""The pieces of `food.refs` that need no database: barcode forms and the boot clean-up."""

from pathlib import Path

import pytest

from jbrain.food import refs
from jbrain.storage import FsBlobStore


def test_a_barcode_is_tried_in_every_form_the_tables_write() -> None:
    forms = refs._barcodes("012345678905")
    assert {"012345678905", "12345678905", "0012345678905", "00012345678905"} <= set(forms)
    assert refs._barcodes("3017620422003") == sorted({"3017620422003", "03017620422003"})


async def test_clear_spool_empties_only_its_namespace(tmp_path: Path) -> None:
    store = FsBlobStore(tmp_path)
    kept = await store.put(b"an attachment")
    spool = store.namespace(refs.BLOB_NAMESPACE)
    left = await spool.put(b"half a download")
    refs.clear_spool(store)
    assert await store.exists(kept)
    assert not await spool.exists(left)
    refs.clear_spool(store)  # nothing there: still fine
    with pytest.raises(ValueError):
        store.clear()
