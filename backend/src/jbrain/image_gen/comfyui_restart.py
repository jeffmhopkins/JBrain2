"""ComfyUI's process as the render core sees it when its own `/free` falls short: how much
memory it still holds, and a restart through the supervisor (the only holder of the Docker
socket).

A `/free` has not always given the memory back. ComfyUI's container sat at 0.7 GB fresh and at
8-9 GB after every unload on 2026-12-21 (the Ops memory samples), and a picture was refused
0.6 GB short beside Gufo with 8.8 GB held and nothing loaded (the 8 GB refusal of 2026-12-19 was
the same). ComfyUI then offloaded models to the CPU, so what it kept was its container's own RAM.
Since `--gpu-only` its models stay in GPU memory, which the container's figure leaves out (1.5 GB
with a warm klein 4B, 2026-12-23), so its torch pool is read too."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Protocol

import httpx
import structlog

from jbrain import ops_metrics
from jbrain.image_gen.gateway import ComfyUiGatewayClient

log = structlog.get_logger()

COMFYUI_SERVICE = "comfyui"
_GB = 1e9
# A cold ComfyUI imports torch and its custom nodes before it answers: well under a minute on
# this box, so two give a slow start room without holding a render for ever.
_READY_TIMEOUT_S = 120.0
_READY_POLL_S = 1.0


class ComfyUiProcess(Protocol):
    async def held_gb(self) -> float | None:
        """The memory ComfyUI holds, in its container's RAM or its GPU pool, or
        None when neither can be read (or there is no container)."""
        ...

    async def restart(self) -> bool:
        """Restart ComfyUI and wait for it to answer. True once it does."""
        ...


class SupervisorComfyUi:
    """`ComfyUiProcess` over the supervisor's `/metrics` and `/restart`. The supervisor client
    is fetched per call because main.py builds it after the render core."""

    def __init__(
        self,
        client: Callable[[], httpx.AsyncClient | None],
        token: str,
        gateway: ComfyUiGatewayClient,
        *,
        ready_timeout_s: float = _READY_TIMEOUT_S,
        ready_poll_s: float = _READY_POLL_S,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._client = client
        self._token = token
        self._gateway = gateway
        self._ready_timeout_s = ready_timeout_s
        self._ready_poll_s = ready_poll_s
        self._sleep = sleep

    async def held_gb(self) -> float | None:
        client = self._client()
        if client is None or not self._token:
            return None
        payload = await ops_metrics.fetch_supervisor_metrics(client, self._token)
        if payload is None:
            return None
        for row in payload.get("containers") or []:
            if isinstance(row, dict) and row.get("service") == COMFYUI_SERVICE:
                try:
                    ram: float | None = float(row["mem_bytes"]) / _GB
                except (KeyError, TypeError, ValueError):
                    ram = None
                # The larger, not the sum: an idle ComfyUI keeps a little of each, and adding
                # them up would restart one that has let its models go.
                pool = (await self._gateway.status()).process_gb
                return max((gb for gb in (ram, pool) if gb is not None), default=None)
        return None

    async def restart(self) -> bool:
        client = self._client()
        if client is None or not self._token:
            return False
        try:
            resp = await client.post(
                "/restart",
                # Refused for a stopped ComfyUI: the owner's Stop must never be undone by this.
                json={"service": COMFYUI_SERVICE, "only_if_running": True},
                headers={"Authorization": f"Bearer {self._token}"},
            )
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            log.warning("image_gen.comfyui_restart_refused", status=exc.response.status_code)
            return False
        except (httpx.ReadTimeout, httpx.WriteTimeout) as exc:
            # A timed-out answer may still be a restart under way on the supervisor: wait it
            # out like one, or the next render meets a ComfyUI still coming back up.
            log.warning("image_gen.comfyui_restart_unanswered", error=str(exc))
        except httpx.HTTPError as exc:
            # Never sent (the supervisor unreachable): there is no restart to wait for.
            log.warning("image_gen.comfyui_restart_failed", error=str(exc))
            return False
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._ready_timeout_s
        while loop.time() < deadline:
            if (await self._gateway.status()).reachable:
                return True
            await self._sleep(self._ready_poll_s)
        log.warning("image_gen.comfyui_restart_not_ready", waited_s=self._ready_timeout_s)
        return False
