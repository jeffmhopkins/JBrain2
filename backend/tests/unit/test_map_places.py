"""The map-places download path with no network: the Overture listing (S3 XML), the state's
read query, the batch stream and its outside-call row, the loader's one-at-a-time rule, and
the owner-only settings routes."""

from collections.abc import AsyncGenerator, Generator, Iterator
from datetime import UTC, datetime
from typing import Any

import duckdb
import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jbrain import external_calls
from jbrain.api import map_places as api
from jbrain.api.deps import current_principal
from jbrain.auth.service import PrincipalInfo
from jbrain.db.session import SessionContext
from jbrain.mapplaces import PlaceRow, Region, State, state, states
from jbrain.mapplaces import overture as ov
from jbrain.mapplaces.loader import Busy, PlaceLoader, UnknownState, _Source

_S3 = '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'


def _listing(request: httpx.Request) -> httpx.Response:
    params = request.url.params
    if params.get("delimiter") == "/":
        body = "".join(
            f"<CommonPrefixes><Prefix>release/{r}/</Prefix></CommonPrefixes>"
            for r in ("2026-11-12.0", "2026-12-16.0", "2026-12-16.1-beta")
        )
        return httpx.Response(200, text=f"{_S3}{body}</ListBucketResult>")
    if not params.get("continuation-token"):
        body = (
            "<Contents><Key>release/R/theme=places/type=place/a.parquet</Key></Contents>"
            "<Contents><Key>release/R/theme=places/type=place/_SUCCESS</Key></Contents>"
            "<NextContinuationToken>more</NextContinuationToken>"
        )
    else:
        body = "<Contents><Key>release/R/theme=places/type=place/b.parquet</Key></Contents>"
    return httpx.Response(200, text=f"{_S3}{body}</ListBucketResult>")


async def test_the_listing_finds_the_newest_release_and_every_page_of_files() -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(_listing)) as client:
        assert await ov.latest_release(client) == "2026-12-16.0"
        files = await ov.place_files(client, "R")
    assert files == [
        f"{ov.BASE}/release/R/theme=places/type=place/a.parquet",
        f"{ov.BASE}/release/R/theme=places/type=place/b.parquet",
    ]


async def test_a_listing_error_is_told_plainly() -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(503))
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(ov.OvertureError, match="Could not list"):
            await ov.latest_release(client)
    empty = httpx.MockTransport(lambda _: httpx.Response(200, text=f"{_S3}</ListBucketResult>"))
    async with httpx.AsyncClient(transport=empty) as client:
        with pytest.raises(ov.OvertureError, match="no releases"):
            await ov.latest_release(client)
        with pytest.raises(ov.OvertureError, match="no place files"):
            await ov.place_files(client, "R")


def test_every_state_and_dc_is_downloadable() -> None:
    codes = {s.code for s in states()}
    assert len(codes) == 51 and "US-FL" in codes and "US-DC" in codes
    assert all(w < e and s < n for w, s, e, n in (st.bbox for st in states()))
    assert state("US-ZZ") is None


def test_the_state_query_keeps_its_own_region_and_drops_weak_places(tmp_path: Any) -> None:
    # Run the real SQL over a local parquet shaped like Overture's: a place tagged with the
    # neighbouring state, a low-confidence one, a nameless one, and one outside the box are
    # all left out; both spellings of the region and an untagged place stay.
    path = str(tmp_path / "p.parquet")
    con = duckdb.connect()
    con.execute(
        "CREATE TABLE p AS SELECT * FROM (VALUES"
        " ('a', 'Shop A', 'cafe', 'US-FL', 0.9, 1.0, 'open'),"
        " ('b', E'Shop\\nB', 'bakery', 'FL', 0.9, 1.0, NULL),"
        " ('c', 'Shop C', 'cafe', NULL, 0.9, 1.0, 'open'),"
        " ('d', 'Border', 'cafe', 'GA', 0.9, 1.0, 'open'),"
        " ('e', 'Weak', 'cafe', 'US-FL', 0.2, 1.0, 'open'),"
        " ('f', NULL, 'cafe', 'US-FL', 0.9, 1.0, 'open'),"
        " ('g', 'Outside', 'cafe', 'US-FL', 0.9, 50.0, 'open'),"
        " ('h', 'Gone', 'cafe', 'US-FL', 0.9, 1.0, 'permanently_closed'),"
        " ('i', 'Plumber', 'home_service', 'US-FL', 0.9, 1.0, 'open'),"
        " ('j', 'Untyped', NULL, 'US-FL', 0.9, 1.0, 'open')"
        ") t(id, nm, cat, region, confidence, x, operating_status)"
    )
    con.execute(
        f"COPY (SELECT id, {{'primary': nm}} AS names, cat AS basic_category,"
        " [{'freeform': '1 Way', 'locality': 'Town', 'region': region, 'postcode': '1'}]"
        " AS addresses, confidence, operating_status,"
        " {'xmin': x, 'xmax': x, 'ymin': 1.0, 'ymax': 1.0} AS bbox FROM p)"
        f" TO '{path}' (FORMAT parquet)"
    )
    florida = State("US-FL", "Florida", (0.0, 0.0, 2.0, 2.0))
    sql, params = ov.query(florida)
    rows = con.execute(sql, [[path], *params]).fetchall()
    assert sorted((r[0], r[2]) for r in rows) == [("a", "cafe"), ("b", "bakery"), ("c", "cafe")]
    assert rows[0][3:6] == ("1 Way", "Town", "1")
    # The real reader, over the same file: control characters in a name become a space.
    progress = ov.Progress()
    streamed = [row for batch in ov._rows([path], florida, progress) for row in batch]
    assert sorted(r[1] for r in streamed) == ["Shop A", "Shop B", "Shop C"]
    # The read let go of its connection, so the bar no longer asks a closed one.
    assert progress._probe is None


def test_progress_reports_the_scan_share_only_while_reading_and_never_steps_back() -> None:
    progress = ov.Progress()
    readings = iter([-1.0, 40.0, 25.0, 100.0])
    progress.watch(lambda: next(readings))
    assert progress.percent is None  # still finding the release
    progress.step = "reading"
    assert progress.percent is None  # DuckDB has no figure yet
    assert progress.percent == 40.0
    assert progress.percent == 40.0  # a new pipeline's lower figure is not shown
    assert progress.percent == 99.0  # done only once the insert is in

    def closed() -> float:
        raise RuntimeError("connection already closed")

    progress.watch(closed)
    assert progress.percent == 99.0
    progress.step = "saving"
    assert progress.percent == 99.0  # held through the commit, not back to a sweep


async def test_a_state_streams_in_batches_and_is_counted_as_one_outside_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    told: list[dict[str, Any]] = []
    monkeypatch.setattr(external_calls, "record_call", lambda *a, **kw: told.append(kw))
    row: PlaceRow = ("a", "A", "cafe", "", "", "", 0.9, 0.0, 0.0)

    def rows(files: list[str], st: State, *_: Any) -> Generator[list[PlaceRow]]:
        yield [row]
        yield [row, row]

    progress = ov.Progress()
    got = [b async for b in ov.read_state(["f"], state("US-DC"), progress, rows=rows)]  # type: ignore[arg-type]
    assert [len(b) for b in got] == [1, 2]
    assert (progress.step, progress.places) == ("saving", 3)
    assert told[0]["ok"] is True

    def broken(files: list[str], st: State, *_: Any) -> Generator[list[PlaceRow]]:
        yield [row]
        raise OSError("connection reset")

    with pytest.raises(ov.OvertureError, match="Reading District of Columbia"):
        async for _ in ov.read_state(["f"], state("US-DC"), rows=broken):  # type: ignore[arg-type]
            pass
    assert told[1]["ok"] is False and told[1]["error"] == "OSError"


class _Repo:
    def __init__(self) -> None:
        self.begun: list[str] = []
        self.removed: list[str] = []
        self.on_box: list[Region] = []

    async def begin(self, ctx: SessionContext, code: str, name: str) -> None:
        self.begun.append(code)

    async def regions(self, ctx: SessionContext) -> list[Region]:
        return self.on_box

    async def remove(self, ctx: SessionContext, code: str) -> bool:
        self.removed.append(code)
        return code == "US-FL"

    async def interrupted(self, ctx: SessionContext) -> int:
        self.on_box = [
            Region(
                r.code,
                r.name,
                "failed",
                r.release,
                r.place_count,
                "restarted",
                r.started_at,
                r.finished_at,
            )
            if r.status == "loading"
            else r
            for r in self.on_box
        ]
        return 1

    async def replace(self, ctx: SessionContext, code: str, batches: Any) -> int:
        return 0

    async def finish(self, *a: Any) -> None:
        pass

    async def fail(self, *a: Any) -> None:
        pass


def _hanging_source() -> _Source:
    async def release(_: httpx.AsyncClient) -> str:
        import asyncio

        await asyncio.Event().wait()
        return ""

    async def files(_: httpx.AsyncClient, __: str) -> list[str]:
        return []

    async def read(_: list[str], __: State, *___: Any) -> AsyncGenerator[list[PlaceRow]]:
        yield []

    return _Source(release, files, read)


async def test_one_state_downloads_at_a_time() -> None:
    repo = _Repo()
    loader = PlaceLoader(repo, source=_hanging_source())  # type: ignore[arg-type]
    owner = SessionContext(principal_kind="owner")
    with pytest.raises(UnknownState):
        await loader.start(owner, "US-ZZ")
    await loader.start(owner, "US-FL")
    assert loader.busy == "US-FL"
    with pytest.raises(Busy):
        await loader.start(owner, "US-GA")
    assert repo.begun == ["US-FL"]
    await loader.stop()
    assert loader.busy == ""


async def test_a_double_tap_starts_one_download() -> None:
    import asyncio

    class _SlowRepo(_Repo):
        async def begin(self, ctx: SessionContext, code: str, name: str) -> None:
            await asyncio.sleep(0.01)
            await super().begin(ctx, code, name)

    repo = _SlowRepo()
    loader = PlaceLoader(repo, source=_hanging_source())  # type: ignore[arg-type]
    owner = SessionContext(principal_kind="owner")
    results = await asyncio.gather(
        loader.start(owner, "US-FL"), loader.start(owner, "US-FL"), return_exceptions=True
    )
    assert sum(isinstance(r, Busy) for r in results) == 1
    assert repo.begun == ["US-FL"] and loader.busy == "US-FL"
    await loader.stop()


async def test_a_cancelled_read_leaves_its_thread_and_counts_as_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    import threading

    told: list[dict[str, Any]] = []
    monkeypatch.setattr(external_calls, "record_call", lambda *a, **kw: told.append(kw))
    inside, release = threading.Event(), threading.Event()

    def slow(files: list[str], st: State, *_: Any) -> Generator[list[PlaceRow]]:
        inside.set()
        release.wait(5)
        yield []

    async def consume() -> None:
        async for _ in ov.read_state(["f"], state("US-DC"), rows=slow):  # type: ignore[arg-type]
            pass

    task = asyncio.create_task(consume())
    await asyncio.to_thread(inside.wait, 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    release.set()
    assert told == [told[0]] and told[0]["ok"] is False
    assert told[0]["error"] == "CancelledError"


def test_only_plain_parquet_keys_become_urls() -> None:
    def odd(request: httpx.Request) -> httpx.Response:
        keys = ["a.parquet", "../x.parquet", "b c.parquet", "sub/d.parquet"]
        body = "".join(
            f"<Contents><Key>release/R/theme=places/type=place/{k}</Key></Contents>" for k in keys
        )
        return httpx.Response(200, text=f"{_S3}{body}</ListBucketResult>")

    async def run() -> list[str]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(odd)) as client:
            return await ov.place_files(client, "R")

    import asyncio

    assert asyncio.run(run()) == [f"{ov.BASE}/release/R/theme=places/type=place/a.parquet"]


@pytest.fixture
def wired() -> Iterator[tuple[TestClient, _Repo, PlaceLoader]]:
    app = FastAPI()
    app.include_router(api.router, prefix="/api")
    repo = _Repo()
    loader = PlaceLoader(repo, source=_hanging_source())  # type: ignore[arg-type]
    app.state.map_places = repo
    app.state.map_places_loader = loader
    app.dependency_overrides[current_principal] = lambda: PrincipalInfo(
        id="o", kind="owner", label="owner"
    )
    with TestClient(app) as client:
        yield client, repo, loader
    app.dependency_overrides.clear()


def test_the_routes_list_download_and_remove(
    wired: tuple[TestClient, _Repo, PlaceLoader],
) -> None:
    client, repo, _ = wired
    at = datetime(2026, 1, 1, tzinfo=UTC)
    repo.on_box = [Region("US-FL", "Florida", "ready", "R", 3, "", at, at)]
    listed = client.get("/api/map-places").json()
    assert listed["regions"][0]["place_count"] == 3 and listed["busy"] == ""
    assert {"code": "US-FL", "name": "Florida"} in listed["states"]
    assert client.post("/api/map-places/US-ZZ").status_code == 404
    started = client.post("/api/map-places/US-GA")
    assert started.status_code == 202 and started.json()["busy"] == "US-GA"
    assert client.post("/api/map-places/US-FL").status_code == 409
    assert client.delete("/api/map-places/US-GA").status_code == 409
    assert client.delete("/api/map-places/US-FL").status_code == 200
    assert client.delete("/api/map-places/US-TX").status_code == 404


def test_the_list_carries_the_running_download_s_progress(
    wired: tuple[TestClient, _Repo, PlaceLoader],
) -> None:
    client, _, loader = wired
    assert client.get("/api/map-places").json()["progress"] is None
    client.post("/api/map-places/US-GA")
    assert loader.progress is not None
    loader.progress.step, loader.progress.places = "reading", 12_000
    loader.progress.watch(lambda: 37.25)
    assert client.get("/api/map-places").json()["progress"] == {
        "step": "reading",
        "places": 12_000,
        "percent": 37.2,
    }


def test_a_download_a_restart_cut_off_reads_as_failed(
    wired: tuple[TestClient, _Repo, PlaceLoader],
) -> None:
    client, repo, _ = wired
    at = datetime(2026, 1, 1, tzinfo=UTC)
    repo.on_box = [Region("US-FL", "Florida", "loading", "", 0, "", at, None)]
    [region] = client.get("/api/map-places").json()["regions"]
    assert (region["status"], region["error"]) == ("failed", "restarted")


def test_the_routes_refuse_a_non_owner(wired: tuple[TestClient, _Repo, PlaceLoader]) -> None:
    client, repo, _ = wired
    client.app.dependency_overrides[current_principal] = lambda: PrincipalInfo(  # type: ignore[attr-defined]
        id="t", kind="capability_token", label="t"
    )
    assert client.get("/api/map-places").status_code == 403
    assert client.post("/api/map-places/US-FL").status_code == 403
    assert client.delete("/api/map-places/US-FL").status_code == 403
    assert repo.begun == [] and repo.removed == []
