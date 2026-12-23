"""The media cache's worker script (frontend/src/sw/worker.ts, MEDIA_CACHE_PLAN C3) through the
real Caddyfile in a real Caddy (the stack from test_owner_site). The service worker pulls it in
with importScripts, which reads through the HTTP cache: cached for long, a deploy's fix to the
cache would never reach a phone."""

from __future__ import annotations

from tests.unit.test_coder_vnc_caddy import _headers
from tests.unit.test_owner_site import _Stack, key_dirs, stack  # noqa: F401


def test_the_media_cache_worker_always_revalidates(stack: _Stack) -> None:  # noqa: F811
    stack.start()
    assert _headers(stack, "/media-cache-sw.js")["cache-control"] == ["no-cache"]
    assert _headers(stack, "/panel-share-sw.js")["cache-control"] == ["no-cache"]
