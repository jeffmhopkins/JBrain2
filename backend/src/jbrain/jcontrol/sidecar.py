"""The api's way to the host-networked `jcontrol` sidecar (deploy/jcontrol/server.py).

The sidecar runs JControl's headless agent, one process per PC JBrain pairs with, and
answers on the docker bridge gateway with `jcontrol.token` as its bearer. The token is
read per call, so a re-mint needs no restart. Every failure is a `JControlError` whose
text is said to the model as is: the sidecar's own words name what to do.
"""

from __future__ import annotations

from typing import Any, cast

import httpx

from jbrain.api import internal_auth
from jbrain.storage import InternalSecrets

# A screenshot of a 4K monitor is a PNG of several MB, base64 in JSON, over a LAN link the
# PC may have to set up first; pairing waits on the MCP handshake (up to 20 s there).
CALL_TIMEOUT_S = 120.0
STATE_TIMEOUT_S = 15.0
# `--list` listens for adverts for a few seconds.
DISCOVER_TIMEOUT_S = 45.0
# The largest body the sidecar may send: one screenshot (JControl caps one at 64 MiB of
# PNG) as base64, with room for its text.
MAX_RESPONSE_BYTES = 96 * 1024 * 1024
# Tests swap in an httpx.MockTransport; None is the real network.
_transport: httpx.AsyncBaseTransport | None = None


class JControlError(RuntimeError):
    """The sidecar is missing or refused; `status` is its HTTP status when it answered."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class JControlSidecar:
    """The sidecar at `base_url`, authenticated with the token `secrets` holds."""

    def __init__(self, secrets: InternalSecrets, base_url: str) -> None:
        self._secrets = secrets
        self._base = base_url.strip().rstrip("/")

    @property
    def configured(self) -> bool:
        return bool(self._base)

    async def _request(
        self, method: str, path: str, body: dict[str, Any] | None, limit_s: float
    ) -> dict[str, Any]:
        if not self._base:
            raise JControlError("There is no jcontrol sidecar on this box.")
        token = self._secrets.read(internal_auth.JCONTROL)
        if not token:
            raise JControlError("jcontrol.token is not minted yet; the api mints it at start.")
        try:
            async with (
                httpx.AsyncClient(
                    base_url=self._base,
                    timeout=limit_s,
                    transport=_transport,
                    headers={"Authorization": f"Bearer {token.decode()}"},
                ) as client,
                client.stream(method, path, json=body) as resp,
            ):
                raw = bytearray()
                async for chunk in resp.aiter_bytes():
                    raw.extend(chunk)
                    if len(raw) > MAX_RESPONSE_BYTES:
                        raise JControlError("The jcontrol sidecar sent more than a screenshot.")
                status = resp.status_code
        except httpx.TransportError as exc:
            raise JControlError(
                f"The jcontrol sidecar didn't answer ({type(exc).__name__}). Is it running?"
            ) from exc
        try:
            parsed = httpx.Response(status, content=bytes(raw)).json()
        except ValueError:
            parsed = {"error": bytes(raw[:300]).decode("utf-8", "replace")}
        if not isinstance(parsed, dict):
            raise JControlError("The jcontrol sidecar answered with something other than JSON.")
        if status == 401:
            raise JControlError("The jcontrol sidecar refused the api's token.", status)
        if status >= 400:
            raise JControlError(str(parsed.get("error") or f"HTTP {status}"), status)
        return cast(dict[str, Any], parsed)

    async def state(self) -> dict[str, Any]:
        return await self._request("GET", "/state", None, STATE_TIMEOUT_S)

    async def discover(self) -> dict[str, Any]:
        return await self._request("POST", "/discover", {}, DISCOVER_TIMEOUT_S)

    async def pair(self, pc: str) -> dict[str, Any]:
        return await self._request("POST", "/pair", {"pc": pc}, CALL_TIMEOUT_S)

    async def forget(self, pc: str) -> dict[str, Any]:
        return await self._request("POST", "/forget", {"pc": pc}, STATE_TIMEOUT_S)

    async def update(self) -> dict[str, Any]:
        # A release check: one GitHub read, and a download when there is a newer one.
        return await self._request("POST", "/update", {}, CALL_TIMEOUT_S)

    async def call(self, pc: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return await self._request(
            "POST", "/call", {"pc": pc, "tool": tool, "arguments": arguments}, CALL_TIMEOUT_S
        )
