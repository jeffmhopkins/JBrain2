"""The api's client for the supervisor's fixed Coder commands (CODER_SESSIONS_PLAN C0).

The supervisor is the only holder of the docker socket, so the runtime check and the
build-speed probe are asked of it; this module sends no field but a probe id the
supervisor itself minted. The probe's results are untrusted text from a sandbox
(Invariant 11): they are passed back to the caller as data and nothing here acts on them.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any, cast

import httpx

# Polled, not held open: a probe runs two fixture builds of up to 20 minutes each, far
# past any proxy's request timeout.
POLL_INTERVAL_S = 5.0
PROBE_DEADLINE_S = 45 * 60
_PROBE_ID_RE = re.compile(r"^[0-9a-f]{32}$")


class CoderSupervisorError(Exception):
    """The supervisor refused or failed. `status` is the HTTP status to answer with:
    its own 409 and 503 pass through, anything else unexpected is a 502."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _detail(resp: httpx.Response) -> str:
    try:
        body = resp.json()
    except ValueError:
        return resp.text[:300]
    if isinstance(body, dict) and isinstance(body.get("detail"), str):
        return cast(str, body["detail"])[:300]
    return resp.text[:300]


def _json(resp: httpx.Response, ok: int) -> dict[str, Any]:
    if resp.status_code == ok:
        body = resp.json()
        if isinstance(body, dict):
            return cast(dict[str, Any], body)
        raise CoderSupervisorError(502, "supervisor: unexpected reply")
    status = resp.status_code if resp.status_code in (404, 409, 503) else 502
    raise CoderSupervisorError(status, f"supervisor: {_detail(resp)}")


async def runtime(client: httpx.AsyncClient, token: str) -> dict[str, Any]:
    """`{"runsc", "systemd_cgroup", "reason"}`, asked live of the daemon."""
    return _json(await client.get("/coder/runtime", headers=_headers(token)), 200)


async def start_probe(client: httpx.AsyncClient, token: str) -> str:
    """Start a probe; its id. 409 while one runs, 503 when gVisor or the image is
    missing (with the supervisor's reason)."""
    body = _json(await client.post("/coder/probe", headers=_headers(token)), 202)
    probe_id = body.get("probe_id")
    if not isinstance(probe_id, str) or not _PROBE_ID_RE.fullmatch(probe_id):
        raise CoderSupervisorError(502, "supervisor: malformed probe id")
    return probe_id


async def probe_status(client: httpx.AsyncClient, token: str, probe_id: str) -> dict[str, Any]:
    if not _PROBE_ID_RE.fullmatch(probe_id):
        raise CoderSupervisorError(404, "unknown probe")
    resp = await client.get(f"/coder/probe/{probe_id}", headers=_headers(token))
    if resp.status_code == 404:
        # Probes live in the supervisor's memory; a restart (an update) forgets them.
        raise CoderSupervisorError(
            404, "the supervisor no longer knows this probe (it restarted); start another"
        )
    return _json(resp, 200)


async def wait_for_probe(
    client: httpx.AsyncClient,
    token: str,
    probe_id: str,
    *,
    poll_s: float | None = None,
    deadline_s: float | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Poll until the probe leaves `running`; its final status. A dropped connection is
    retried until the deadline, since the supervisor answering slowly is not the probe
    failing. The defaults are read at call time so a test can shorten them."""
    poll_s = POLL_INTERVAL_S if poll_s is None else poll_s
    deadline_s = PROBE_DEADLINE_S if deadline_s is None else deadline_s
    end = clock() + deadline_s
    while True:
        try:
            status = await probe_status(client, token, probe_id)
            if status.get("state") != "running":
                return status
        except httpx.TransportError:
            pass
        if clock() >= end:
            raise CoderSupervisorError(
                504, f"probe {probe_id} still running after {deadline_s / 60:g} min"
            )
        await sleep(poll_s)
