"""The api's way to the host-networked `lanwatch` sidecar (deploy/lanwatch/server.py).

The sidecar answers on the docker bridge gateway with `lanwatch.token` as its bearer, read
per call so a re-mint needs no restart. Every failure is a `LanwatchError` whose text says
what went wrong in words the owner's console can show as is.
"""

from __future__ import annotations

from typing import Any, cast

import httpx

from jbrain.api import internal_auth
from jbrain.storage import InternalSecrets

# The sidecar nudges the LAN and waits ~10 s for the kernel's probes to run out (a discover
# adds at most a few seconds of reverse lookups), after waiting up to 25 s for a check already
# running (its LOCK_WAIT_S).
PRESENCE_TIMEOUT_S = 45.0
# A look that doesn't queue takes its settle and a little more; past this the sidecar is stuck,
# and the fast lane must not hold the watch's lock waiting on it.
FAST_SLACK_S = 3.0
# The sidecar's answer when another check held it past its wait.
BUSY_STATUS = 429
MAX_RESPONSE_BYTES = 256 * 1024
# Tests swap in an httpx.MockTransport; None is the real network.
_transport: httpx.AsyncBaseTransport | None = None


class LanwatchError(RuntimeError):
    """The sidecar is missing or refused; `status` is its HTTP status when it answered."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class LanwatchSidecar:
    def __init__(self, secrets: InternalSecrets, base_url: str) -> None:
        self._secrets = secrets
        self._base = base_url.strip().rstrip("/")

    async def presence(
        self,
        macs: list[str],
        hints: list[str] | None = None,
        *,
        sweep: bool = True,
        settle: float | None = None,
        wait: bool = True,
    ) -> dict[str, Any]:
        """Whether each MAC answers on the home network now, and on which address.
        `sweep=False` asks only at `hints` (lanwatch's `presence`). `settle` shortens the
        sidecar's ~10 s wait, and `wait=False` is refused at once (429) rather than queued
        while another check holds the sidecar: the watch's fast look at offline devices."""
        body: dict[str, Any] = {"macs": macs, "hints": hints or [], "sweep": sweep}
        if settle is not None:
            body["settle"] = settle
        timeout = PRESENCE_TIMEOUT_S
        if not wait:
            body["wait"] = False
            timeout = (settle or 10.0) + FAST_SLACK_S
        return await self._post("/presence", body, limit_s=timeout)

    async def seen(self, macs: list[str], since: int, wait_s: float) -> dict[str, Any]:
        """A long poll of the sidecar's listener (lanwatch's `/seen`): the sightings of these
        MACs after cursor `since`, as soon as one is heard or `wait_s` runs out. 503 when
        the listener can't hear the LAN."""
        return await self._post(
            "/seen",
            {"macs": macs, "since": since, "timeout": wait_s},
            limit_s=wait_s + FAST_SLACK_S + 5.0,
        )

    async def discover(self) -> dict[str, Any]:
        """Every device answering on the home network now, with its address, MAC, whether
        that MAC is a private one, and a hostname where one resolves (lanwatch's `discover`).

        The one call that names devices the owner hasn't chosen: it fills the "On the
        network now" picker the owner opened, and the box keeps no list of it. Its reverse
        lookups go through the home DNS, so they may show in AdGuard's query log."""
        return await self._post("/discover", {})

    async def _post(
        self, path: str, body: dict[str, Any], *, limit_s: float = PRESENCE_TIMEOUT_S
    ) -> dict[str, Any]:
        if not self._base:
            raise LanwatchError("There is no lanwatch sidecar on this box.")
        token = self._secrets.read(internal_auth.LANWATCH)
        if not token:
            raise LanwatchError("lanwatch.token is not minted yet; the api mints it at start.")
        try:
            async with httpx.AsyncClient(
                base_url=self._base,
                timeout=limit_s,
                transport=_transport,
                headers={"Authorization": f"Bearer {token.decode()}"},
            ) as client:
                resp = await client.post(path, json=body)
        except httpx.TransportError as exc:
            raise LanwatchError(
                f"The lanwatch sidecar didn't answer ({type(exc).__name__}). Is it running?"
            ) from exc
        if len(resp.content) > MAX_RESPONSE_BYTES:
            raise LanwatchError("The lanwatch sidecar sent far more than a device list.")
        try:
            parsed = resp.json()
        except ValueError:
            parsed = {"error": resp.text[:300]}
        if not isinstance(parsed, dict):
            raise LanwatchError("The lanwatch sidecar answered with something other than JSON.")
        if resp.status_code == 401:
            # Not a 401 to the api's own caller: their credential was fine, the box's wasn't.
            raise LanwatchError("The lanwatch sidecar refused the api's token.", 502)
        if resp.status_code >= 400:
            raise LanwatchError(
                str(parsed.get("error") or f"HTTP {resp.status_code}"), resp.status_code
            )
        return cast(dict[str, Any], parsed)


def for_app(state: Any, settings: Any) -> LanwatchSidecar:
    return LanwatchSidecar(state.lanwatch_secrets, settings.lanwatch_url)
