"""The Coder desktop viewer's page through the real Caddyfile in a real Caddy (the stack from
test_owner_site). The viewer parses a stream a hostile sandbox writes, so its page must run
with an opaque origin even when opened directly, and only its framing by the PWA itself is
allowed; the hash-named assets it loads from that opaque origin must be readable cross-origin,
and nothing else gains a CORS header."""

from __future__ import annotations

import socket

from tests.unit.test_owner_site import _Stack, key_dirs, stack  # noqa: F401


def _headers(s: _Stack, path: str) -> dict[str, list[str]]:
    raw = socket.create_connection(("127.0.0.1", s.ports["public"]), timeout=5)
    with raw:
        raw.sendall(f"GET {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n".encode())
        data = b""
        while chunk := raw.recv(65536):
            data += chunk
    head = data.partition(b"\r\n\r\n")[0].decode()
    out: dict[str, list[str]] = {}
    for line in head.split("\r\n")[1:]:
        name, _, value = line.partition(":")
        out.setdefault(name.strip().lower(), []).append(value.strip())
    return out


def test_the_viewer_page_is_sandboxed_and_framed_only_by_the_app(stack: _Stack) -> None:  # noqa: F811
    stack.start()
    headers = _headers(stack, "/coder-vnc.html")
    assert headers["content-security-policy"] == ["sandbox allow-scripts; frame-ancestors 'self'"]
    assert headers["x-frame-options"] == ["SAMEORIGIN"]
    assert headers["cache-control"] == ["no-cache"]
    assert "access-control-allow-origin" not in headers


def test_only_the_hashed_assets_are_readable_cross_origin(stack: _Stack) -> None:  # noqa: F811
    stack.start()
    assert _headers(stack, "/assets/coder-vnc-abc123.js")["access-control-allow-origin"] == ["*"]
    for path in ("/", "/index.html", "/api/coder/sessions"):
        assert "access-control-allow-origin" not in _headers(stack, path), path
    # The app's own pages keep the plain framing policy.
    assert _headers(stack, "/")["content-security-policy"] == ["frame-ancestors 'self'"]
