"""Run one state's download at a time, in the api process, while the owner watches.

A download is a few minutes of ranged reads and a million-row insert. It runs as an asyncio
task so the request that starts it returns at once; `map_regions.status` is what the settings
screen polls. One at a time: two states streaming together would double the memory DuckDB and
the insert hold, for no faster finish.
"""

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable

import httpx
import structlog

from jbrain.db.session import SessionContext
from jbrain.mapplaces import PlaceRow, SqlMapPlaces, State, state
from jbrain.mapplaces import overture as default_overture
from jbrain.mapplaces.overture import Progress

log = structlog.get_logger()


class Busy(Exception):
    """Another state is downloading; carries its code."""


class UnknownState(Exception):
    pass


class _Source:
    """The three Overture steps a download takes, swappable in tests."""

    def __init__(
        self,
        latest_release: Callable[[httpx.AsyncClient], Awaitable[str]],
        place_files: Callable[[httpx.AsyncClient, str], Awaitable[list[str]]],
        read_state: Callable[[list[str], State, Progress], AsyncGenerator[list[PlaceRow]]],
    ) -> None:
        self.latest_release = latest_release
        self.place_files = place_files
        self.read_state = read_state


OVERTURE = _Source(
    default_overture.latest_release, default_overture.place_files, default_overture.read_state
)


class PlaceLoader:
    def __init__(
        self,
        repo: SqlMapPlaces,
        *,
        source: _Source = OVERTURE,
        client: Callable[[], httpx.AsyncClient] = httpx.AsyncClient,
    ) -> None:
        self._repo = repo
        self._source = source
        self._client = client
        self._task: asyncio.Task[None] | None = None
        self._code = ""
        self._claimed = False
        self._progress: Progress | None = None

    @property
    def busy(self) -> str:
        """The state downloading (or starting to) now, or ""."""
        running = self._task is not None and not self._task.done()
        return self._code if running or self._claimed else ""

    @property
    def progress(self) -> Progress | None:
        """How far the running download has got; None when none runs."""
        return self._progress if self.busy else None

    async def start(self, ctx: SessionContext, code: str) -> None:
        target = state(code)
        if target is None:
            raise UnknownState(code)
        if self.busy:
            raise Busy(self.busy)
        # Claimed before the first await: a double tap must not slip in while `begin` runs.
        self._claimed = True
        self._code = target.code
        self._progress = Progress()
        try:
            await self._repo.begin(ctx, target.code, target.name)
            self._task = asyncio.create_task(self._run(ctx, target), name=f"map-places-{code}")
        finally:
            self._claimed = False

    async def wait(self) -> None:
        """Let the running download finish (tests, and a clean shutdown)."""
        if self._task is not None:
            await asyncio.gather(self._task, return_exceptions=True)

    async def stop(self) -> None:
        # A download cut off here stays 'loading' until the next start marks it interrupted.
        if self._task is not None and not self._task.done():
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _run(self, ctx: SessionContext, target: State) -> None:
        progress = self._progress or Progress()
        try:
            async with self._client() as client:
                release = await self._source.latest_release(client)
                files = await self._source.place_files(client, release)
            count = await self._repo.replace(
                ctx, target.code, self._source.read_state(files, target, progress)
            )
        except Exception as exc:
            log.warning("map_places.download_failed", region=target.code, error=str(exc))
            message = (
                str(exc)
                if isinstance(exc, default_overture.OvertureError)
                else f"The download failed ({type(exc).__name__}). Try again."
            )
            await self._repo.fail(ctx, target.code, message)
            return
        await self._repo.finish(ctx, target.code, release, count)
        log.info("map_places.downloaded", region=target.code, release=release, places=count)
