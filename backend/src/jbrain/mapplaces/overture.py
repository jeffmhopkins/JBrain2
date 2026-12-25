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
from typing import Any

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


def _rows(files: list[str], state: State) -> Generator[list[PlaceRow]]:
    import duckdb  # a 60 MB native module, loaded only when a download runs

    con = duckdb.connect()
    try:
        # The api process shares the box with Postgres and the models: cap what one read takes.
        con.execute("SET memory_limit = '1GB'")
        con.execute("SET threads = 2")
        if any(f.startswith("https://") for f in files):
            # Baked into the image; INSTALL is a no-op there and fetches it on a dev box.
            con.execute("INSTALL httpfs")
            con.execute("LOAD httpfs")
        sql, params = query(state)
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
        con.close()


async def read_state(
    files: list[str], state: State, *, rows: Callable[..., Generator[list[PlaceRow]]] = _rows
) -> AsyncGenerator[list[PlaceRow]]:
    """A state's places in batches. DuckDB blocks, so each batch is fetched on a worker thread
    and the event loop keeps serving while a state streams in."""
    started = time.monotonic()
    error = ""
    iterator = rows(files, state)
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
                return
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
