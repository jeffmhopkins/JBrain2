"""The box's own copy of two public food tables, and the lookup the estimate and Jerv use
(docs/plans/FOOD_TRACKER_PLAN.md F8a).

USDA FoodData Central is strong on plain foods (an egg, black coffee, a chicken thigh) and US
brands; Open Food Facts on packaged products worldwide, with barcodes. They are references, not
rules: the model reads a match's per-100 g figures and decides what to do with them.

The download runs in the API process, one per source, not as a worker job: the worker runs one
job at a time, and an hour of import there would hold every meal estimate behind it. The slow
part, parsing, runs in a child process (`refs_parse`) so it never holds this process's GIL.
Each file is spooled into the blob store under its own namespace, read from there, and deleted
once its rows are in. Rows land in temp tables and are swapped in with one DELETE + INSERT per
source in one transaction, so lookups read the old copy until the new one commits.
"""

from __future__ import annotations

import asyncio
import contextlib
import sys
import time
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

import httpx
import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session
from jbrain.food import refs_parse
from jbrain.storage import BlobStore

log = structlog.get_logger()

Source = Literal["usda", "off"]
SOURCES: tuple[Source, ...] = ("usda", "off")
BLOB_NAMESPACE = "food-refs"


@dataclass(frozen=True)
class RefFile:
    url: str
    # USDA's files are dated releases, so each is pinned to its bytes. Open Food Facts is
    # rebuilt daily under one name, so it can only be capped.
    size: int
    sha256: str | None = None


@dataclass(frozen=True)
class RefSource:
    id: Source
    title: str
    licence: str
    release: str
    files: tuple[RefFile, ...]

    # Room the whole import takes at its peak, measured on the real files: the download, the
    # database's temp tables and sort spill, and the new rows beside the old until the swap
    # commits, with a margin.
    needs_free: int
    # What the download is expected to weigh, for progress: the pinned
    # sizes, or for a capped file the size it had when it was last checked.
    expected: int


_FDC = "https://fdc.nal.usda.gov/fdc-datasets/"
USDA = RefSource(
    id="usda",
    title="USDA FoodData Central",
    licence="Public domain (CC0)",
    release="Foundation 2026-10, SR Legacy 2018-04, FNDDS 2024-10, Branded 2026-10",
    expected=465564421,
    # 2026-12-27: 466 MB download, about 1.1 GB of sort spill, 205 MB of rows.
    needs_free=3_000_000_000,
    files=(
        RefFile(
            _FDC + "FoodData_Central_foundation_food_csv_2026-10-29.zip",
            4209875,
            "c3158a5d1b758f56ef20ec76d93603d2bf872e739d51f5f3079e3ef46181351a",
        ),
        RefFile(
            _FDC + "FoodData_Central_sr_legacy_food_csv_2018-04.zip",
            6074592,
            "b80817294b8850530aaedf2e515c02593b1824f763a0ff356e5c2081643e6fd0",
        ),
        RefFile(
            _FDC + "FoodData_Central_survey_food_csv_2024-10-31.zip",
            3325692,
            "5ccc25ec2777a8982fbb61378a42f415316173eb11e48c9a8ba4cb19f5a4f29c",
        ),
        RefFile(
            _FDC + "FoodData_Central_branded_food_csv_2026-10-29.zip",
            451954262,
            "17f1e52ea91854d8c6c266487597bf1dd6ce63441bfe27c9e61f64e2768440c7",
        ),
    ),
)
OFF = RefSource(
    id="off",
    title="Open Food Facts",
    licence="Open Database License (ODbL)",
    release="",
    expected=1_579_102_303,  # 2026-12-27
    # 2026-12-27: 1.6 GB download, its rows staged and then 1.35 GB in the table, and the old
    # copy's rows until an update's swap commits.
    needs_free=8_000_000_000,
    # The cap leaves the daily file room to grow for a few years.
    files=(
        RefFile(
            "https://static.openfoodfacts.org/data/en.openfoodfacts.org.products.csv.gz",
            4_000_000_000,
        ),
    ),
)
BY_ID: dict[str, RefSource] = {s.id: s for s in (USDA, OFF)}

# A ref is shown to the model per 100 g; these are what a lookup returns at most.
GENERIC_LIMIT = 4
BRANDED_LIMIT = 4
# Below this many AND matches a lookup widens to OR, so "scrambled eggs with chives" still finds
# scrambled eggs when no row mentions chives.
WIDEN_BELOW = 3
_PROGRESS_WRITE_S = 2.0
FETCH_TIMEOUT_S = 2 * 60 * 60


# USDA's download host is several servers behind one name, and on 2026-12-27 one of them still
# served older files under the current names (the foundation zip at 1,127,612 bytes instead of
# 4,209,875; reproduced off the box, the same wrong digest the box got). A fresh connection
# usually lands on a current server, so a file that comes back wrong is fetched again.
FILE_ATTEMPTS = 5
RETRY_WAIT_S = 3.0


class Mismatch(Exception):
    """A downloaded file is not the one pinned (or larger than its cap): it is thrown away."""


# --- lookup -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class FoodRef:
    source: Source
    source_id: str
    kind: str
    name: str
    brand: str
    barcode: str | None
    kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float
    portions: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "id": self.source_id,
            "kind": self.kind,
            "name": self.name,
            "brand": self.brand,
            "barcode": self.barcode,
            "per_100g": {
                "kcal": round(self.kcal, 1),
                "protein_g": round(self.protein_g, 1),
                "carbs_g": round(self.carbs_g, 1),
                "fat_g": round(self.fat_g, 1),
            },
            "portions": self.portions,
        }


SOURCE_NAMES = {"usda": "USDA", "off": "Open Food Facts"}


def describe(ref: FoodRef) -> str:
    """One match as a line the model reads."""
    who = f"{SOURCE_NAMES[ref.source]} {ref.source_id}"
    brand = f" ({ref.brand})" if ref.brand else ""
    line = (
        f"[{who}] {ref.name}{brand}: per 100 g {ref.kcal:.0f} kcal, protein {ref.protein_g:.1f} g,"
        f" carbs {ref.carbs_g:.1f} g, fat {ref.fat_g:.1f} g"
    )
    return f"{line}; {ref.portions}" if ref.portions else line


_COLUMNS = (
    "source, source_id, kind, name, brand, barcode, kcal, protein_g, carbs_g, fat_g, portions"
)


def _ref(row: Any) -> FoodRef:
    return FoodRef(
        source=row.source,
        source_id=row.source_id,
        kind=row.kind,
        name=row.name,
        brand=row.brand,
        barcode=row.barcode,
        kcal=float(row.kcal),
        protein_g=float(row.protein_g),
        carbs_g=float(row.carbs_g),
        fat_g=float(row.fat_g),
        portions=row.portions,
    )


# Ranking reads every candidate's vector, so a common word over millions of products ("milk")
# is capped to this many before it is ranked. Plain foods are few enough to rank them all.
_BRANDED_CANDIDATES = 4000


async def _ranked(
    session: AsyncSession,
    strict: str,
    kind: Literal["generic", "branded"],
    limit: int,
    widen: bool,
) -> list[FoodRef]:
    # `strict` is `plainto_tsquery`'s text, so it is already safe tsquery syntax; widening
    # rewrites its ANDs as ORs. A row whose head is a query word comes first, then more words
    # matched, then the shorter name, so "milk" finds "Milk, whole" before "Milk dessert bar".
    # The queries arrive as values, not a join, so the planner sees constants and uses the index.
    loose = strict.replace("&", "|")
    cap = f" LIMIT {_BRANDED_CANDIDATES}" if kind == "branded" else ""
    rows = await session.execute(
        text(
            f"SELECT {_COLUMNS} FROM ("
            "  SELECT * FROM app.food_refs"
            # The kind is a literal so the planner can use that kind's own index.
            f"  WHERE kind = '{kind}' AND search @@ CAST(:tq AS tsquery){cap}"
            ") c"
            " ORDER BY (head @@ CAST(:loose AS tsquery)) DESC,"
            " ts_rank(search, CAST(:loose AS tsquery)) DESC, length(name), source, source_id"
            " LIMIT :limit"
        ),
        {"tq": loose if widen else strict, "loose": loose, "limit": limit * 3},
    )
    # The same product is often listed more than once (a reformulation, a second retailer):
    # one of each is enough for the model to read.
    found: list[FoodRef] = []
    seen: set[tuple[str, str, int]] = set()
    for r in rows:
        ref = _ref(r)
        key = (ref.name.lower(), ref.brand.lower(), round(ref.kcal))
        if key not in seen:
            seen.add(key)
            found.append(ref)
    return found[:limit]


def _barcodes(code: str) -> list[str]:
    """Every way the two tables write one code: USDA pads a UPC to a 14-digit GTIN, Open Food
    Facts mostly to a 13-digit EAN, and a scanner reads it at its own length."""
    bare = code.lstrip("0") or "0"
    return sorted({code, bare, *(bare.zfill(n) for n in (12, 13, 14))})


async def lookup(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    query: str,
    *,
    generic_limit: int = GENERIC_LIMIT,
    branded_limit: int = BRANDED_LIMIT,
) -> list[FoodRef]:
    """The closest reference foods to `query`: generic USDA rows first, then branded rows from
    either source. A query of digits alone is a barcode and matches exactly."""
    query = query.strip()[:200]
    if not query:
        return []
    async with scoped_session(maker, ctx) as session:
        if query.isdigit() and len(query) >= 8:
            rows = await session.execute(
                text(
                    f"SELECT {_COLUMNS} FROM app.food_refs WHERE barcode = ANY(:codes)"
                    " ORDER BY source DESC LIMIT :limit"
                ),
                # USDA pads a UPC to 14 digits (a GTIN); a scanner reads 12 or 13.
                {"codes": _barcodes(query), "limit": branded_limit},
            )
            return [_ref(r) for r in rows]
        strict = (
            await session.execute(text("SELECT plainto_tsquery('english', :q)::text"), {"q": query})
        ).scalar()
        if not strict:
            return []  # only stopwords ("the", "a")
        found: list[FoodRef] = []
        kinds: tuple[tuple[Literal["generic", "branded"], int], ...] = (
            ("generic", generic_limit),
            ("branded", branded_limit),
        )
        for kind, limit in kinds:
            if limit <= 0:
                continue
            hits = await _ranked(session, strict, kind, limit, widen=False)
            if len(hits) < min(WIDEN_BELOW, limit):
                seen = {(h.source, h.source_id) for h in hits}
                more = await _ranked(session, strict, kind, limit, widen=True)
                hits += [h for h in more if (h.source, h.source_id) not in seen][
                    : limit - len(hits)
                ]
            found += hits
        return found


async def installed(maker: async_sessionmaker[AsyncSession], ctx: SessionContext) -> bool:
    async with scoped_session(maker, ctx) as session:
        return bool(
            (await session.execute(text("SELECT EXISTS (SELECT 1 FROM app.food_refs)"))).scalar()
        )


# --- state --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class SourceState:
    source: Source
    state: str
    bytes_done: int
    bytes_total: int
    rows: int
    release: str
    error: str
    finished_at: str | None


async def states(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext
) -> dict[str, SourceState]:
    async with scoped_session(maker, ctx) as session:
        rows = await session.execute(
            text(
                "SELECT source, state, bytes_done, bytes_total, rows, release, error, finished_at"
                " FROM app.food_ref_sources"
            )
        )
        found = {
            r.source: SourceState(
                source=r.source,
                state=r.state,
                bytes_done=int(r.bytes_done),
                bytes_total=int(r.bytes_total),
                rows=int(r.rows),
                release=r.release,
                error=r.error,
                finished_at=r.finished_at.isoformat() if r.finished_at else None,
            )
            for r in rows
        }
    return {s: found.get(s, SourceState(s, "idle", 0, 0, 0, "", "", None)) for s in SOURCES}


async def _set_state(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext, source: Source, **values: Any
) -> None:
    cols = ", ".join(values)
    params = ", ".join(f":{k}" for k in values)
    updates = ", ".join(f"{k} = EXCLUDED.{k}" for k in values)
    async with scoped_session(maker, ctx) as session:
        await session.execute(
            text(
                f"INSERT INTO app.food_ref_sources (source, {cols}, updated_at)"
                f" VALUES (:source, {params}, now())"
                f" ON CONFLICT (source) DO UPDATE SET {updates}, updated_at = now()"
            ),
            {"source": source, **values},
        )


async def mark_interrupted(maker: async_sessionmaker[AsyncSession], ctx: SessionContext) -> None:
    """At boot: an import that was running when the process stopped will never finish. Its old
    rows, if any, are still there (the swap is one transaction), so it says so and waits."""
    async with scoped_session(maker, ctx) as session:
        await session.execute(
            text(
                "UPDATE app.food_ref_sources SET state = CASE WHEN rows > 0 THEN 'ready'"
                " ELSE 'failed' END,"
                " error = 'The box restarted during the download. Tap Update to try again.',"
                " bytes_done = 0, bytes_total = 0, updated_at = now()"
                " WHERE state IN ('downloading', 'importing')"
            )
        )


def clear_spool(blobs: Any) -> None:
    """At boot: a download is spooled only while it is read in, so whatever the namespace holds
    now is left from an import the process never finished (a restart, a kill). Left there, a few
    of those would fill the room the next Download checks for."""
    with contextlib.suppress(Exception):
        blobs.namespace(BLOB_NAMESPACE).clear()


async def remove(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext, source: Source
) -> None:
    async with scoped_session(maker, ctx) as session:
        await session.execute(text("DELETE FROM app.food_refs WHERE source = :s"), {"s": source})
        await session.execute(
            text("DELETE FROM app.food_ref_sources WHERE source = :s"), {"s": source}
        )


# --- download -----------------------------------------------------------------------------------

Getter = Callable[[str], AsyncGenerator[bytes]]


def _pinned_sizes() -> dict[str, int]:
    return {f.url: f.size for s in BY_ID.values() for f in s.files if f.sha256 is not None}


async def _http_get(url: str) -> AsyncGenerator[bytes]:
    async with (
        httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(60.0)) as client,
        client.stream("GET", url) as reply,
    ):
        reply.raise_for_status()
        # A pinned file of the wrong length is the wrong file: refused before its body is read,
        # so an older copy costs one request, not a 450 MB download.
        pinned = _pinned_sizes().get(url)
        # A compressed answer's length is not the file's; the digest still checks it.
        length = (
            None if reply.headers.get("content-encoding") else reply.headers.get("content-length")
        )
        if pinned is not None and length is not None and length.isdigit() and int(length) != pinned:
            raise Mismatch(f"{url}: {length} bytes, pinned {pinned}")
        async for chunk in reply.aiter_bytes(1 << 20):
            yield chunk


class _Progress:
    """Writes progress to the source's row at most every couple of seconds."""

    def __init__(
        self, maker: async_sessionmaker[AsyncSession], ctx: SessionContext, source: Source
    ) -> None:
        self._maker = maker
        self._ctx = ctx
        self._source: Source = source
        self._last = 0.0

    async def __call__(self, done: int, total: int, *, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last < _PROGRESS_WRITE_S:
            return
        self._last = now
        with contextlib.suppress(Exception):  # progress is a courtesy, never the import's end
            await _set_state(
                self._maker, self._ctx, self._source, bytes_done=done, bytes_total=total
            )


async def _download(
    blobs: BlobStore, f: RefFile, get: Getter, on_bytes: Callable[[int], Any]
) -> str:
    async def capped(chunks: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
        total = 0
        async for chunk in chunks:
            total += len(chunk)
            if total > f.size:
                raise Mismatch(f"{f.url}: longer than {f.size} bytes")
            await on_bytes(len(chunk))
            yield chunk

    async with contextlib.aclosing(get(f.url)) as source:
        digest = await blobs.put_stream(capped(source))
    if f.sha256 is not None and digest != f.sha256:
        await blobs.delete(digest)
        raise Mismatch(f"{f.url}: got {digest}")
    return digest


async def _download_pinned(
    blobs: BlobStore, f: RefFile, get: Getter, on_bytes: Callable[[int], Any]
) -> str:
    """`_download`, again on a wrong copy (see FILE_ATTEMPTS). The bytes a wrong copy counted
    come back off the progress bar, so it never reads past the whole."""
    for attempt in range(1, FILE_ATTEMPTS + 1):
        counted = 0

        async def tally(n: int) -> None:
            nonlocal counted
            counted += n
            await on_bytes(n)

        try:
            return await _download(blobs, f, get, tally)
        except Mismatch as exc:
            await on_bytes(-counted)
            log.warning("food.refs_wrong_copy", url=f.url, attempt=attempt, detail=str(exc))
            # An unpinned file (Open Food Facts) fails here only by outgrowing its cap, which
            # another fetch would only repeat, gigabytes at a time.
            if f.sha256 is None or attempt == FILE_ATTEMPTS:
                raise
            await asyncio.sleep(RETRY_WAIT_S * attempt)
    raise AssertionError("unreachable")


# --- import -------------------------------------------------------------------------------------

# Temp tables die with the transaction's connection; nothing outside this import sees them, and
# they sit outside `app`, so they carry no RLS of their own. The INSERT into `food_refs` is
# where RLS applies.
_STAGE_USDA = {
    "food": "CREATE TEMP TABLE stage_food (fdc_id bigint, data_type text, name text)"
    " ON COMMIT DROP",
    "nutrient": "CREATE TEMP TABLE stage_nutrient (fdc_id bigint, nutrient_id int, amount real)"
    " ON COMMIT DROP",
    "branded": "CREATE TEMP TABLE stage_branded"
    " (fdc_id bigint, brand text, gtin text, serving text) ON COMMIT DROP",
    "portion": "CREATE TEMP TABLE stage_portion"
    " (fdc_id bigint, seq int, label text, grams real) ON COMMIT DROP",
}
_STAGE_COLUMNS = {
    "food": ["fdc_id", "data_type", "name"],
    "nutrient": ["fdc_id", "nutrient_id", "amount"],
    "branded": ["fdc_id", "brand", "gtin", "serving"],
    "portion": ["fdc_id", "seq", "label", "grams"],
}
_STAGE_OFF = (
    "CREATE TEMP TABLE stage_off (code text, name text, brand text, kcal real, protein_g real,"
    " carbs_g real, fat_g real, serving text) ON COMMIT DROP"
)
_OFF_COLUMNS = ["code", "name", "brand", "kcal", "protein_g", "carbs_g", "fat_g", "serving"]

# USDA lists one product under a new FDC id each time its label is resubmitted; the newest id
# for a barcode is the current label.
_INSERT_USDA = f"""
INSERT INTO app.food_refs ({_COLUMNS})
SELECT DISTINCT ON (coalesce(b.gtin, f.fdc_id::text)) 'usda', f.fdc_id::text,
       CASE WHEN f.data_type = 'branded_food' THEN 'branded' ELSE 'generic' END,
       f.name, coalesce(b.brand, ''), b.gtin,
       round(n.kcal::numeric, 1), round(coalesce(n.protein_g, 0)::numeric, 1),
       round(coalesce(n.carbs_g, 0)::numeric, 1), round(coalesce(n.fat_g, 0)::numeric, 1),
       coalesce(p.portions, b.serving, '')
FROM (SELECT DISTINCT ON (fdc_id) * FROM stage_food ORDER BY fdc_id) f
JOIN (
    SELECT fdc_id,
           coalesce(max(amount) FILTER (WHERE nutrient_id = 1008),
                    max(amount) FILTER (WHERE nutrient_id = 2048),
                    max(amount) FILTER (WHERE nutrient_id = 2047)) AS kcal,
           max(amount) FILTER (WHERE nutrient_id = 1003) AS protein_g,
           max(amount) FILTER (WHERE nutrient_id = 1005) AS carbs_g,
           max(amount) FILTER (WHERE nutrient_id = 1004) AS fat_g
    FROM stage_nutrient GROUP BY fdc_id
) n USING (fdc_id)
LEFT JOIN (SELECT DISTINCT ON (fdc_id) * FROM stage_branded ORDER BY fdc_id) b USING (fdc_id)
LEFT JOIN (
    SELECT fdc_id, array_to_string((array_agg(label || ' = ' || grams || ' g'
                                              ORDER BY seq, label))[1:3], '; ') AS portions
    FROM stage_portion GROUP BY fdc_id
) p USING (fdc_id)
WHERE n.kcal BETWEEN 0 AND {refs_parse.MAX_KCAL_100G}
  AND coalesce(n.protein_g, 0) + coalesce(n.carbs_g, 0) + coalesce(n.fat_g, 0)
      <= {refs_parse.MAX_MACROS_100G}
ORDER BY coalesce(b.gtin, f.fdc_id::text), f.fdc_id DESC
ON CONFLICT (source, source_id) DO NOTHING
"""

_INSERT_OFF = f"""
INSERT INTO app.food_refs ({_COLUMNS})
SELECT 'off', code, 'branded', name, brand, code, kcal,
       coalesce(protein_g, 0), coalesce(carbs_g, 0), coalesce(fat_g, 0), serving
FROM stage_off
ON CONFLICT (source, source_id) DO NOTHING
"""


async def _copy_from_child(
    session: AsyncSession,
    stage: str,
    columns: list[str],
    args: list[str],
    on_progress: Callable[[int, int], Any],
    module: str = "jbrain.food.refs_parse",
) -> None:
    """Run one parser child (`refs_parse` unless `module` names another, as the medical
    tables' does) and copy its stdout into the temp table `stage`."""
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        # Not the working directory on the child's path: only the installed package runs.
        "-P",
        "-m",
        module,
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    assert proc.stdout is not None and proc.stderr is not None
    stderr = proc.stderr
    tail: list[str] = []

    async def read_progress() -> None:
        async for raw in stderr:
            msg = raw.decode("utf-8", "replace").strip()
            parts = msg.split()
            if len(parts) == 3 and parts[0] == "P" and parts[1].isdigit() and parts[2].isdigit():
                await on_progress(int(parts[1]), int(parts[2]))
            elif msg:
                tail[:] = [*tail, msg][-5:]

    async def chunks() -> AsyncIterator[bytes]:
        assert proc.stdout is not None
        while chunk := await proc.stdout.read(1 << 16):
            yield chunk

    progress_task = asyncio.create_task(read_progress())
    try:
        raw = await (await session.connection()).get_raw_connection()
        driver = raw.driver_connection
        assert driver is not None
        await driver.copy_to_table(stage, source=chunks(), columns=columns, format="text")
        code = await proc.wait()
        await progress_task
    except BaseException as exc:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        failed = await proc.wait()
        with contextlib.suppress(BaseException):
            await progress_task
        # A child that died mid-row tears the COPY's last line, which is what raised here; the
        # child's own last words say why it died, which is what the owner needs to see.
        if failed not in (0, -9) and tail and isinstance(exc, Exception):
            raise RuntimeError(f"Reading the download failed: {' | '.join(tail)}") from exc
        raise
    if code != 0:
        raise RuntimeError(f"Reading the download failed: {' | '.join(tail) or code}")


@dataclass
class Imports:
    """One download at a time for each source, in this process."""

    running: dict[str, asyncio.Task[None]] = field(default_factory=dict)
    get: Getter = _http_get

    def busy(self, source: str) -> bool:
        task = self.running.get(source)
        return task is not None and not task.done()

    def start(
        self,
        maker: async_sessionmaker[AsyncSession],
        ctx: SessionContext,
        blobs: BlobStore,
        source: Source,
    ) -> bool:
        if self.busy(source):
            return False
        self.running[source] = asyncio.create_task(
            run_import(maker, ctx, blobs, BY_ID[source], self.get)
        )
        return True


async def run_import(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    blobs: BlobStore,
    src: RefSource,
    get: Getter = _http_get,
) -> None:
    """Download `src`, parse it, swap its rows in. Every failure ends in the source's row as
    `failed` with a reason the PWA shows, the old rows still in place."""
    progress = _Progress(maker, ctx, src.id)
    digests: list[str] = []
    total = src.expected
    await _set_state(
        maker,
        ctx,
        src.id,
        state="downloading",
        bytes_done=0,
        bytes_total=total,
        error="",
        started_at=_now(),
    )
    try:
        async with asyncio.timeout(FETCH_TIMEOUT_S):
            # A full disk would fail every other write on the box too, so the import refuses
            # before it starts rather than part way in.
            free = blobs.free_bytes()
            if free < src.needs_free:
                raise OSError(
                    f"Needs {src.needs_free / 1e9:.0f} GB free on the box and it has"
                    f" {free / 1e9:.1f} GB. Free some space and try again."
                )
            done = 0

            async def on_bytes(n: int) -> None:
                nonlocal done
                done += n
                await progress(done, max(total, done))

            for f in src.files:
                digests.append(await _download_pinned(blobs, f, get, on_bytes))
            await _set_state(maker, ctx, src.id, state="importing", bytes_done=0, bytes_total=0)
            rows = await _import(maker, ctx, blobs, src, digests, progress)
        await _set_state(
            maker,
            ctx,
            src.id,
            state="ready",
            rows=rows,
            release=src.release or time.strftime("%Y-%m-%d"),
            error="",
            bytes_done=0,
            bytes_total=0,
            finished_at=_now(),
        )
        log.info("food.refs_imported", source=src.id, rows=rows)
    except Exception as exc:  # noqa: BLE001 — every failure is shown, and the old rows stay
        log.warning("food.refs_import_failed", source=src.id, error=repr(exc))
        reason = _plain(src, exc)
        with contextlib.suppress(Exception):
            await _set_state(
                maker,
                ctx,
                src.id,
                state="failed",
                error=reason[:500],
                bytes_done=0,
                bytes_total=0,
            )
    finally:
        for digest in digests:
            with contextlib.suppress(Exception):
                await blobs.delete(digest)


def _plain(src: RefSource, exc: Exception) -> str:
    """What the sheet says about a failed import: a sentence for the owner, never a URL or a
    digest (those go to the log above)."""
    if isinstance(exc, TimeoutError):
        return "The download took over two hours and was stopped. Try again later."
    if isinstance(exc, Mismatch):
        return (
            f"{src.title} kept sending a different copy of its files than this version of"
            f" JBrain expects ({FILE_ATTEMPTS} tries). Its servers are usually back in step"
            " within a day: try again later."
        )
    if isinstance(exc, httpx.HTTPStatusError):
        return f"{src.title}'s download site answered {exc.response.status_code}. Try again later."
    if isinstance(exc, httpx.HTTPError):
        return f"Couldn't reach {src.title}'s download site. Try again later."
    return str(exc) or type(exc).__name__


def _now() -> datetime:
    return datetime.now(UTC)


async def _import(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    blobs: BlobStore,
    src: RefSource,
    digests: list[str],
    progress: _Progress,
) -> int:
    paths = [str(blobs.path_for(d)) for d in digests]
    async with scoped_session(maker, ctx) as session:
        if src.id == "off":
            await session.execute(text(_STAGE_OFF))
            await _copy_from_child(session, "stage_off", _OFF_COLUMNS, ["off", paths[0]], progress)
            await session.execute(text("ANALYZE stage_off"))
            await session.execute(text("DELETE FROM app.food_refs WHERE source = 'off'"))
            result = await session.execute(text(_INSERT_OFF))
            return int(getattr(result, "rowcount", 0) or 0)
        for ddl in _STAGE_USDA.values():
            await session.execute(text(ddl))
        plan = [(p, table) for p in paths for table in refs_parse.usda_members(p)]
        sizes = {(p, t): s for p in paths for t, s in refs_parse.usda_members(p).items()}
        total = sum(sizes.values())
        before = 0
        for path, table in plan:

            async def member_progress(done: int, _total: int, base: int = before) -> None:
                await progress(base + done, total)

            await _copy_from_child(
                session,
                f"stage_{table}",
                _STAGE_COLUMNS[table],
                ["usda", path, table],
                member_progress,
            )
            before += sizes[(path, table)]
        # Temp tables are never analyzed on their own; without statistics the planner guesses
        # a few rows each and picks joins that take minutes over millions.
        for table in _STAGE_USDA:
            await session.execute(text(f"ANALYZE stage_{table}"))
        await session.execute(text("DELETE FROM app.food_refs WHERE source = 'usda'"))
        result = await session.execute(text(_INSERT_USDA))
        return int(getattr(result, "rowcount", 0) or 0)


class Tables:
    """The food tables as the meal estimate reads them (`food.analyze.Library`)."""

    def __init__(self, maker: async_sessionmaker[AsyncSession]) -> None:
        self._maker = maker

    async def installed(self, ctx: SessionContext) -> bool:
        return await installed(self._maker, ctx)

    async def lookup(self, ctx: SessionContext, query: str) -> list[FoodRef]:
        return await lookup(self._maker, ctx, query)
