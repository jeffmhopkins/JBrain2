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
    its own 404, 409, 422 and 503 pass through, anything else unexpected is a 502."""

    def __init__(self, status: int, detail: str, code: str = "") -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail
        # The supervisor's own refusal code (`live_cap`, `model`, `runtime`, ...), when it gave one.
        self.code = code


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


def _code(resp: httpx.Response) -> str:
    try:
        body = resp.json()
    except ValueError:
        return ""
    code = body.get("code") if isinstance(body, dict) else None
    return code if isinstance(code, str) and len(code) <= 40 else ""


def _json(resp: httpx.Response, ok: int) -> dict[str, Any]:
    if resp.status_code == ok:
        body = resp.json()
        if isinstance(body, dict):
            return cast(dict[str, Any], body)
        raise CoderSupervisorError(502, "supervisor: unexpected reply")
    status = resp.status_code if resp.status_code in (404, 409, 422, 503) else 502
    raise CoderSupervisorError(status, f"supervisor: {_detail(resp)}", _code(resp))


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


async def _poll_until_done(
    fetch: Callable[[], Awaitable[dict[str, Any]]],
    what: str,
    poll_s: float,
    deadline_s: float,
    sleep: Callable[[float], Awaitable[None]],
    clock: Callable[[], float],
) -> dict[str, Any]:
    """Poll until the status leaves `running`; that final status. A dropped connection is
    retried until the deadline, since the supervisor answering slowly is not the probe
    failing."""
    end = clock() + deadline_s
    while True:
        try:
            status = await fetch()
            if status.get("state") != "running":
                return status
        except httpx.TransportError:
            pass
        if clock() >= end:
            raise CoderSupervisorError(504, f"{what} still running after {deadline_s / 60:g} min")
        await sleep(poll_s)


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
    """The probe's final status. The defaults are read at call time so a test can
    shorten them."""
    return await _poll_until_done(
        lambda: probe_status(client, token, probe_id),
        f"probe {probe_id}",
        POLL_INTERVAL_S if poll_s is None else poll_s,
        PROBE_DEADLINE_S if deadline_s is None else deadline_s,
        sleep,
        clock,
    )


# --- C6a: the desktop probe -------------------------------------------------------------

# The supervisor kills the probe's container at 6 minutes; this only bounds a supervisor
# that never answers "done".
DESKTOP_PROBE_DEADLINE_S = 15 * 60


async def start_desktop_probe(client: httpx.AsyncClient, token: str) -> str:
    """Start the desktop probe; its id. 409 while one runs, another coder create holds
    the lock or the memory budget has no room; 503 when gVisor, the host rule or slice,
    or the desktop image is missing (each with the supervisor's reason)."""
    body = _json(await client.post("/coder/desktop-probe", headers=_headers(token)), 202)
    probe_id = body.get("probe_id")
    if not isinstance(probe_id, str) or not _PROBE_ID_RE.fullmatch(probe_id):
        raise CoderSupervisorError(502, "supervisor: malformed probe id")
    return probe_id


async def desktop_probe_status(
    client: httpx.AsyncClient, token: str, probe_id: str
) -> dict[str, Any]:
    if not _PROBE_ID_RE.fullmatch(probe_id):
        raise CoderSupervisorError(404, "unknown probe")
    resp = await client.get(f"/coder/desktop-probe/{probe_id}", headers=_headers(token))
    if resp.status_code == 404:
        raise CoderSupervisorError(
            404, "the supervisor no longer knows this probe (it restarted); start another"
        )
    return _json(resp, 200)


async def wait_for_desktop_probe(
    client: httpx.AsyncClient,
    token: str,
    probe_id: str,
    *,
    poll_s: float | None = None,
    deadline_s: float | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    return await _poll_until_done(
        lambda: desktop_probe_status(client, token, probe_id),
        f"desktop probe {probe_id}",
        POLL_INTERVAL_S if poll_s is None else poll_s,
        DESKTOP_PROBE_DEADLINE_S if deadline_s is None else deadline_s,
        sleep,
        clock,
    )


# --- C1: the smoke, the read-only list and the egress ACL --------------------------------

_SID_RE = re.compile(r"^[a-z0-9]{11}$")
SMOKE_DEADLINE_S = 60 * 60
# Start builds a disk image, a network and two containers; delete unmounts and removes
# them. Both outlast the shared client's 30 s, and a timed-out start would be torn down
# while it was in fact coming up: above the supervisor's own step budgets (two 60 s helper
# runs, the 300 s disk step, the container creates).
SMOKE_CALL_TIMEOUT_S = 480.0


def _sid(sid: str) -> str:
    if not _SID_RE.fullmatch(sid):
        raise CoderSupervisorError(400, "malformed sid")
    return sid


async def start_smoke(
    client: httpx.AsyncClient, token: str, *, sid: str, model_token: str, model: str, variant: str
) -> None:
    """Returns once the disk, network, gateway and sandbox are running (the supervisor's 202).
    409 while a smoke runs, 503 with its reason when the runtime, slice, images or host rule
    are missing."""
    body = {"sid": _sid(sid), "model_token": model_token, "model": model, "variant": variant}
    try:
        resp = await client.post(
            "/coder/smoke", headers=_headers(token), json=body, timeout=SMOKE_CALL_TIMEOUT_S
        )
    except httpx.TransportError as exc:
        raise CoderSupervisorError(504, f"supervisor: {type(exc).__name__}") from None
    _json(resp, 202)


async def smoke_status(client: httpx.AsyncClient, token: str, sid: str) -> dict[str, Any]:
    resp = await client.get(f"/coder/smoke/{_sid(sid)}", headers=_headers(token))
    if resp.status_code == 404:
        raise CoderSupervisorError(
            404, "the supervisor no longer knows this smoke (it restarted); start another"
        )
    return _json(resp, 200)


async def delete_smoke(client: httpx.AsyncClient, token: str, sid: str) -> None:
    try:
        resp = await client.delete(
            f"/coder/smoke/{_sid(sid)}", headers=_headers(token), timeout=SMOKE_CALL_TIMEOUT_S
        )
    except httpx.TransportError as exc:
        raise CoderSupervisorError(504, f"supervisor: {type(exc).__name__}") from None
    if resp.status_code not in (200, 202, 204, 404):
        raise CoderSupervisorError(502, f"supervisor: {_detail(resp)}")


async def wait_for_smoke(
    client: httpx.AsyncClient,
    token: str,
    sid: str,
    *,
    poll_s: float | None = None,
    deadline_s: float | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Poll until the smoke is `done` or `failed`; its final status."""
    poll_s = POLL_INTERVAL_S if poll_s is None else poll_s
    deadline_s = SMOKE_DEADLINE_S if deadline_s is None else deadline_s
    end = clock() + deadline_s
    while True:
        try:
            status = await smoke_status(client, token, sid)
            if status.get("state") in ("done", "failed"):
                return status
        except httpx.TransportError:
            pass
        if clock() >= end:
            raise CoderSupervisorError(
                504, f"smoke {sid} still running after {deadline_s / 60:g} min"
            )
        await sleep(poll_s)


async def list_coder(client: httpx.AsyncClient, token: str) -> dict[str, Any]:
    """Every `jbrain.coder` labeled container, network and disk. Raises on any failure: a
    caller must tell a failed list (touch nothing) from an empty one. `disks` is None when
    the supervisor's disk helper failed: unknown, never to be read as "no disks"."""
    body = _json(await client.get("/coder/list", headers=_headers(token)), 200)
    if (
        not isinstance(body.get("containers"), list)
        or not isinstance(body.get("networks"), list)
        or not isinstance(body.get("disks"), list | None)
    ):
        raise CoderSupervisorError(502, "supervisor: malformed coder list")
    return body


async def update_running(client: httpx.AsyncClient, token: str) -> bool:
    """Whether an Ops -> Update is running now (the runner's `update` hold, C3). Raises on a
    failed read, so the caller keeps what it knew."""
    body = _json(
        await client.get("/update/status", params={"tail": 1}, headers=_headers(token)), 200
    )
    return body.get("state") == "running"


async def egress_acl(
    client: httpx.AsyncClient, token: str, *, public_ips: list[str], open_: bool
) -> None:
    body = {"public_ips": public_ips, "open": open_}
    resp = await client.post("/coder/egress_acl", headers=_headers(token), json=body)
    if resp.status_code not in (200, 202, 204):
        raise CoderSupervisorError(502, f"supervisor: {_detail(resp)}")


# --- C2: session lifecycle, limits and budget ----------------------------------------------

SESSION_CALL_TIMEOUT_S = SMOKE_CALL_TIMEOUT_S


async def _call(
    client: httpx.AsyncClient,
    method: str,
    path: str,
    token: str,
    *,
    json: dict[str, Any] | None = None,
    call_timeout: float | None = None,
) -> httpx.Response:
    try:
        if call_timeout is None:
            return await client.request(method, path, headers=_headers(token), json=json)
        return await client.request(
            method, path, headers=_headers(token), json=json, timeout=call_timeout
        )
    except httpx.TransportError as exc:
        raise CoderSupervisorError(504, f"supervisor: {type(exc).__name__}") from None


async def create_session(
    client: httpx.AsyncClient,
    token: str,
    *,
    sid: str,
    model_token: str,
    relay_secret: str,
    model: str,
    context: int,
    desktop: bool = False,
) -> dict[str, Any]:
    """`{sid, gateway_ip, sandbox_ip, created}` once the gateway and sandbox run; `context`
    is the window OpenCode compacts against (the jcode slot's cap); `desktop`
    runs the desktop image with its raised limits (C6b). 409 (live
    cap, a different model live, a sid clash) and 503 (runtime, images, limits, disk, host)
    pass through with the supervisor's `code`."""
    body = {
        "sid": _sid(sid),
        "model_token": model_token,
        "relay_secret": relay_secret,
        "model": model,
        "context": context,
        "desktop": desktop,
    }
    resp = await _call(
        client, "POST", "/coder/session", token, json=body, call_timeout=SESSION_CALL_TIMEOUT_S
    )
    return _json(resp, 201)


async def stop_session(client: httpx.AsyncClient, token: str, sid: str) -> bool:
    """Removes the sandbox, gateway and network; the disk stays."""
    path = f"/coder/session/{_sid(sid)}/stop"
    body = _json(await _call(client, "POST", path, token, call_timeout=SESSION_CALL_TIMEOUT_S), 200)
    return body.get("stopped") is True


async def delete_session(client: httpx.AsyncClient, token: str, sid: str) -> bool:
    """Stop, then unmount and remove the disk image."""
    path = f"/coder/session/{_sid(sid)}"
    resp = await _call(client, "DELETE", path, token, call_timeout=SESSION_CALL_TIMEOUT_S)
    return _json(resp, 200).get("deleted") is True


async def session_status(client: httpx.AsyncClient, token: str, sid: str) -> dict[str, Any]:
    """`{sid, state: running|exited|missing, exit_code, disk_used_bytes, disk_size_bytes,
    build_label_current}`; never 404 (a gone sandbox is `missing`)."""
    resp = await _call(client, "GET", f"/coder/session/{_sid(sid)}", token)
    body = _json(resp, 200)
    if body.get("state") not in ("running", "exited", "missing"):
        raise CoderSupervisorError(502, "supervisor: malformed session status")
    return body


async def set_budget(client: httpx.AsyncClient, token: str, memory_gb: int) -> None:
    """The `jbrain-coder.slice` MemoryMax; 409 below what live sessions hold."""
    _json(await _call(client, "POST", "/coder/budget", token, json={"memory_gb": memory_gb}), 200)


async def set_limits(
    client: httpx.AsyncClient, token: str, *, max_live: int, disk_gb: int, disk_total_gb: int
) -> None:
    """Held in the supervisor's memory, so pushed before every create and every sweep."""
    body = {"max_live": max_live, "disk_gb": disk_gb, "disk_total_gb": disk_total_gb}
    _json(await _call(client, "POST", "/coder/limits", token, json=body), 200)


async def delete_disk(client: httpx.AsyncClient, token: str, sid: str) -> None:
    """An orphan disk image (no row, no container); 409 while a container has that sid."""
    _json(await _call(client, "DELETE", f"/coder/disk/{_sid(sid)}", token), 200)


# --- C2b: per-session network modes ---------------------------------------------------------


async def egress_modes(
    client: httpx.AsyncClient, token: str, sessions: list[dict[str, object]]
) -> int:
    """Every live session's network mode (and a Code session's whole host list), which the
    supervisor renders into coder-egress's per-mode lists by gateway address; how many
    gateways the lists name. 422 for a malformed table, 503 when coder-egress refused."""
    resp = await _call(client, "POST", "/coder/egress_modes", token, json={"sessions": sessions})
    listed = _json(resp, 200).get("listed")
    return listed if isinstance(listed, int) else 0


# A screenshot is re-encoded in a container that starts, decodes and is removed: seconds,
# with room for a cold desktop image and the supervisor's two-slot queue (C6b).
REENCODE_TIMEOUT_S = 60.0


async def reencode(client: httpx.AsyncClient, token: str, png: bytes) -> bytes:
    """A desktop session's screenshot, decoded in a throwaway container and written anew
    by the supervisor: the only PNG llama-server sees. 422 when it is not a screenshot
    the decoder takes (with why), 503 while the decoder is busy or not built, 504 when
    the supervisor cannot be reached."""
    try:
        resp = await client.post(
            "/coder/reencode",
            content=png,
            headers={**_headers(token), "Content-Type": "application/octet-stream"},
            timeout=REENCODE_TIMEOUT_S,
        )
    except httpx.TransportError as exc:
        raise CoderSupervisorError(504, f"supervisor: {type(exc).__name__}") from None
    if resp.status_code == 200 and resp.headers.get("content-type") == "image/png":
        return resp.content
    if resp.status_code in (413, 422):
        raise CoderSupervisorError(422, f"supervisor: {_detail(resp)}")
    status = 503 if resp.status_code == 503 else 502
    raise CoderSupervisorError(status, f"supervisor: {_detail(resp)}")
