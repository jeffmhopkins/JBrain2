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


async def test_an_older_copy_is_refused_on_its_length_before_its_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx

    url = refs.USDA.files[0].url
    pinned = refs.USDA.files[0].size
    read: list[int] = []

    def answer(request: httpx.Request) -> httpx.Response:
        size = 10 if "stale" in request.headers.get("x-test", "") else pinned
        body = httpx.ByteStream(b"x" * min(size, 10))
        read.append(size)
        return httpx.Response(200, headers={"content-length": str(size)}, stream=body)

    real = httpx.AsyncClient

    def client(**kw: object) -> httpx.AsyncClient:
        return real(transport=httpx.MockTransport(answer), headers={"x-test": "stale"})

    monkeypatch.setattr(refs.httpx, "AsyncClient", client)
    with pytest.raises(refs.Mismatch):
        async for _ in refs._http_get(url):
            raise AssertionError("an older copy's body is never read")
    # Unpinned URLs (Open Food Facts rebuilds daily) are never held to a length.
    chunks = [c async for c in refs._http_get("https://example.test/unpinned")]
    assert b"".join(chunks) == b"x" * 10


def test_a_failure_reads_as_a_sentence() -> None:
    import httpx

    wrong = refs._plain(refs.USDA, refs.Mismatch("https://x/y.zip: got abc"))
    assert "https://" not in wrong and "abc" not in wrong
    assert wrong.startswith("USDA FoodData Central kept sending a different copy")
    req = httpx.Request("GET", "https://x")
    gone = httpx.HTTPStatusError("x", request=req, response=httpx.Response(503, request=req))
    assert refs._plain(refs.USDA, gone) == (
        "USDA FoodData Central's download site answered 503. Try again later."
    )
    assert "Couldn't reach" in refs._plain(refs.OFF, httpx.ConnectError("x"))
    assert "two hours" in refs._plain(refs.OFF, TimeoutError())
