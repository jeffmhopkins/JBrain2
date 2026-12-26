"""Read one US state's places out of the latest Overture Maps release.

Overture publishes its places as public parquet files on S3. DuckDB reads only the row groups
whose bounding boxes touch the state, so a state costs a few hundred megabytes of ranged reads,
not the 13 GB release. The listing goes over plain HTTPS (httpx, so `external_calls` counts
it); DuckDB's own reads are counted by hand, one row per state.

What leaves the box is which public files were read and which byte ranges: the state's
bounding box, never a point the owner was at.
"""

import asyncio
import re
import time
import xml.etree.ElementTree as ET
from collections.abc import AsyncGenerator, Callable, Generator
from typing import Any, Literal

import httpx

from jbrain import external_calls
from jbrain.mapplaces import SKIPPED_KINDS, PlaceRow, State

HOST = "overturemaps-us-west-2.s3.us-west-2.amazonaws.com"
BASE = f"https://{HOST}"
SERVICE = "overture-maps"
# Below this Overture's own score says the place may be closed or not there at all.
MIN_CONFIDENCE = 0.5
BATCH = 5_000
_RELEASE = re.compile(r"^release/(\d{4}-\d{2}-\d{2}\.\d+)/$")
_NS = "{http://s3.amazonaws.com/doc/2006-03-01/}"
_TIMEOUT = 30.0


class OvertureError(Exception):
    """The release could not be listed or read; the message is shown to the owner."""


Step = Literal["release", "reading", "saving"]


class Progress:
    """How far a download has got, as far as the box can know it: the step, the places read
    so far, and DuckDB's own measure of the scan done. Overture says nothing of a state's size
    up front, so the share is DuckDB's count of the row groups it has worked through, and it
    is None until DuckDB reports one (it can't for the first second or so)."""

    def __init__(self) -> None:
        self.step: Step = "release"
        self.places = 0
        self._probe: Callable[[], float] | None = None
        self._best: float | None = None

    def watch(self, probe: Callable[[], float] | None) -> None:
        self._probe = probe

    @property
    def percent(self) -> float | None:
        if self.step == "release":
            return None
        # Through the save the bar holds where the read left it rather than restart a sweep.
        probe = self._probe if self.step == "reading" else None
        if probe is not None:
            try:
                now = probe()
            except Exception:  # the read closed its connection between the check and the call
                now = -1.0
            # DuckDB's figure can step back as a new pipeline starts; the bar never does.
            if now >= 0:
                self._best = max(self._best or 0.0, min(now, 99.0))
        return self._best


async def _list(client: httpx.AsyncClient, prefix: str, *, folders: bool) -> list[str]:
    keys: list[str] = []
    token = ""
    while True:
        params = {"list-type": "2", "prefix": prefix}
        if folders:
            params["delimiter"] = "/"
        if token:
            params["continuation-token"] = token
        try:
            response = await client.get(f"{BASE}/", params=params, timeout=_TIMEOUT)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise OvertureError(f"Could not list the Overture release ({exc}).") from exc
        root = ET.fromstring(response.content)
        path = f"{_NS}CommonPrefixes/{_NS}Prefix" if folders else f"{_NS}Contents/{_NS}Key"
        keys += [e.text or "" for e in root.iterfind(path)]
        token = root.findtext(_NS + "NextContinuationToken") or ""
        if not token:
            return keys


async def latest_release(client: httpx.AsyncClient) -> str:
    folders = await _list(client, "release/", folders=True)
    releases = sorted(m.group(1) for f in folders if (m := _RELEASE.match(f)))
    if not releases:
        raise OvertureError("The Overture bucket listed no releases.")
    return releases[-1]


async def place_files(client: httpx.AsyncClient, release: str) -> list[str]:
    prefix = f"release/{release}/theme=places/type=place/"
    keys = await _list(client, prefix, folders=False)
    # Only plain file names under the prefix become URLs DuckDB opens.
    shape = re.compile(re.escape(prefix) + r"[\w.=-]+\.parquet")
    urls = [f"{BASE}/{k}" for k in keys if shape.fullmatch(k)]
    if not urls:
        raise OvertureError(f"Overture release {release} has no place files.")
    return urls


def _short(code: str) -> str:
    return code.split("-", 1)[-1]


def query(state: State) -> tuple[str, list[Any]]:
    """The read for one state: inside its box, tagged with it (or untagged), confident enough.

    The region test keeps a neighbour's border towns out of the state's rows; Overture writes
    the region both as "US-FL" and "FL", and leaves it empty on many addressless places.
    """
    west, south, east, north = state.bbox
    sql = (
        "SELECT id, names.primary AS name, coalesce(basic_category, '') AS kind,"
        " coalesce(addresses[1].freeform, '') AS street,"
        " coalesce(addresses[1].locality, '') AS city,"
        " coalesce(addresses[1].postcode, '') AS postcode, confidence,"
        " (bbox.xmin + bbox.xmax) / 2 AS lon, (bbox.ymin + bbox.ymax) / 2 AS lat"
        " FROM read_parquet(?)"
        " WHERE bbox.xmin >= ? AND bbox.xmax <= ? AND bbox.ymin >= ? AND bbox.ymax <= ?"
        " AND confidence >= ? AND names.primary IS NOT NULL"
        " AND (addresses[1].region IS NULL OR addresses[1].region IN (?, ?))"
        # A closed shop would name a stop after somewhere that is gone.
        " AND operating_status IS DISTINCT FROM 'permanently_closed'"
        # Kinds naming never uses are not worth storing.
        " AND NOT list_contains(?, coalesce(basic_category, ''))"
    )
    return sql, [
        west,
        east,
        south,
        north,
        MIN_CONFIDENCE,
        state.code,
        _short(state.code),
        sorted(SKIPPED_KINDS),
    ]


# Crowd-sourced text: no control character (a newline could forge a line where it is shown).
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")


def _clean(value: object, limit: int) -> str:
    return _CONTROL.sub(" ", str(value or "")).strip()[:limit]


def _rows(
    files: list[str], state: State, progress: Progress | None = None
) -> Generator[list[PlaceRow]]:
    import duckdb  # a 60 MB native module, loaded only when a download runs

    con = duckdb.connect()
    try:
        # The api process shares the box with Postgres and the models: cap what one read takes.
        con.execute("SET memory_limit = '1GB'")
        con.execute("SET threads = 2")
        # query_progress() answers -1 unless the progress bar is on; its printing stays off.
        con.execute("SET enable_progress_bar = true")
        con.execute("SET enable_progress_bar_print = false")
        if any(f.startswith("https://") for f in files):
            # Baked into the image; INSTALL is a no-op there and fetches it on a dev box.
            con.execute("INSTALL httpfs")
            con.execute("LOAD httpfs")
        sql, params = query(state)
        if progress is not None:
            progress.watch(con.query_progress)
        cursor = con.execute(sql, [files, *params])
        while batch := cursor.fetchmany(BATCH):
            yield [
                (
                    str(r[0])[:64],
                    _clean(r[1], 200),
                    _clean(r[2], 64),
                    _clean(r[3], 200),
                    _clean(r[4], 100),
                    _clean(r[5], 20),
                    *r[6:],
                )
                for r in batch
            ]
    finally:
        if progress is not None:
            progress.watch(None)
        con.close()


async def read_state(
    files: list[str],
    state: State,
    progress: Progress | None = None,
    *,
    rows: Callable[..., Generator[list[PlaceRow]]] = _rows,
) -> AsyncGenerator[list[PlaceRow]]:
    """A state's places in batches. DuckDB blocks, so each batch is fetched on a worker thread
    and the event loop keeps serving while a state streams in."""
    started = time.monotonic()
    error = ""
    if progress is not None:
        progress.step = "reading"
    iterator = rows(files, state, progress)
    # A cancel (shutdown) lands while a worker thread is inside the generator; closing it
    # then would raise "generator already executing", so that thread is left to finish and
    # the generator closes when it is collected.
    fetching = False
    try:
        while True:
            fetching = True
            batch = await asyncio.to_thread(next, iterator, None)
            fetching = False
            if batch is None:
                # What is left is the insert's commit, which says nothing of how far it is.
                if progress is not None:
                    progress.step = "saving"
                return
            if progress is not None:
                progress.places += len(batch)
            yield batch
    except asyncio.CancelledError:
        error = "CancelledError"
        raise
    except Exception as exc:
        error = type(exc).__name__
        raise OvertureError(f"Reading {state.name} from Overture failed ({exc}).") from exc
    finally:
        if not fetching:
            iterator.close()
        external_calls.record_call(
            SERVICE,
            HOST,
            "/release/places",
            ok=error == "",
            duration_ms=round((time.monotonic() - started) * 1000),
            error=error,
        )
