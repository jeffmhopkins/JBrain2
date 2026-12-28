"""The box's own copy of two public NLM tables, and the lookups `lookup_medication` and
`lookup_condition` answer from first (docs/reference/MEDICAL_REFS.md).

- RxNorm Current Prescribable Content: every US prescribable drug's ingredients, brands,
  strengths and dose forms. The same data the online RxNav lookup returns, monthly, and the one
  RxNorm release that needs no UMLS license.
- MedlinePlus health topics: a plain-language summary of about a thousand conditions, tests and
  wellness topics, rebuilt Tuesday to Saturday. Public domain, credited as MedlinePlus asks.

Built the way the food tables are (`jbrain.food.refs`), and on its pieces: the download runs in
the API process, one per source, its file spooled in the blob store and parsed in a child
process, its rows swapped in with one DELETE + INSERT in one transaction, so a lookup reads the
old copy until the new one commits. Both are small (75 MB and 5 MB), so neither is pinned to a
digest: RxNorm publishes one name for the current release and MedlinePlus a new file each day,
and each is capped by size instead.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import time
import zipfile
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

import httpx
import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session
from jbrain.food.refs import (
    Getter,
    Mismatch,
    RefFile,
    _copy_from_child,
    _download_pinned,
)
from jbrain.storage import BlobStore

log = structlog.get_logger()

Source = Literal["rxnorm", "medlineplus"]
SOURCES: tuple[Source, ...] = ("rxnorm", "medlineplus")
BLOB_NAMESPACE = "medical-refs"


@dataclass(frozen=True)
class MedSource:
    id: Source
    title: str
    license: str
    # A fixed URL, or the page the current file's dated link is read from.
    url: str
    cap: int
    expected: int
    needs_free: int


RXNORM = MedSource(
    id="rxnorm",
    title="RxNorm (prescribable drugs)",
    license="Public, no license needed (NLM)",
    url="https://download.nlm.nih.gov/rxnorm/RxNorm_full_prescribe_current.zip",
    cap=400_000_000,
    expected=75_153_777,  # 2026-12-07 release
    # 2026-12-28: 75 MB download, 33,250 rows, 17 MB in the table with its index.
    needs_free=1_000_000_000,
)
MEDLINEPLUS = MedSource(
    id="medlineplus",
    title="MedlinePlus health topics",
    license="Public domain, courtesy of MedlinePlus (NLM)",
    url="https://medlineplus.gov/xml.html",
    cap=60_000_000,
    expected=4_820_866,  # 2026-12-26
    needs_free=300_000_000,
)
BY_ID: dict[str, MedSource] = {s.id: s for s in (RXNORM, MEDLINEPLUS)}

# Only a link on MedlinePlus' own host is followed, whatever else the page holds.
_MEDLINEPLUS_FILE = re.compile(
    r"https://medlineplus\.gov/xml/mplus_topics_compressed_(\d{4}-\d{2}-\d{2})\.zip"
)
_PAGE_CAP = 2_000_000
# Every hop of a download, redirects included, stays on NLM's own hosts over HTTPS.
_NLM_HOSTS = frozenset({"download.nlm.nih.gov", "medlineplus.gov", "www.nlm.nih.gov"})
# What a drug query may carry besides the drug's name: a strength, a unit, a form. Widening
# drops these and keeps every name word, so "zorblax tablet" stays a miss instead of
# answering with some other tablet.
_DOSE_WORDS = frozenset(
    {
        "mg",
        "mcg",
        "g",
        "ml",
        "unt",
        "unit",
        "units",
        "iu",
        "hr",
        "tablet",
        "tablets",
        "tab",
        "capsule",
        "capsules",
        "cap",
        "oral",
        "solution",
        "suspension",
        "injection",
        "cream",
        "ointment",
        "patch",
        "spray",
        "drops",
        "er",
        "xr",
        "sr",
        "dr",
        "extended",
        "release",
        "chewable",
        "pill",
        "pills",
        "dose",
        "daily",
    }
)
_RXNORM_README = re.compile(r"Readme_Full_Prescribe_(\d{2})(\d{2})(\d{4})\.txt$")
FETCH_TIMEOUT_S = 30 * 60
_PROGRESS_WRITE_S = 2.0

MEDICINE_LIMIT = 5
CONDITION_LIMIT = 3

KIND_NAMES = {
    "IN": "ingredient",
    "PIN": "ingredient form",
    "MIN": "combination",
    "BN": "brand",
    "SCD": "generic product",
    "SBD": "brand product",
}


# --- lookup -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class MedicineRef:
    rxcui: str
    tty: str
    name: str
    synonyms: str
    ingredients: str
    brands: str
    products: str


@dataclass(frozen=True)
class ConditionRef:
    topic_id: str
    title: str
    also_called: str
    summary: str
    groups: str
    url: str


def describe_medicine(ref: MedicineRef) -> str:
    """One match as the lines the model reads."""
    out = [f"- {ref.name} ({KIND_NAMES.get(ref.tty, ref.tty)}, rxcui {ref.rxcui})"]
    if ref.synonyms:
        out.append(f"  Also called: {ref.synonyms}")
    if ref.ingredients and ref.tty != "IN":
        out.append(f"  Ingredients: {ref.ingredients}")
    if ref.brands:
        out.append(f"  Brands: {ref.brands}")
    if ref.products:
        out.append(f"  Products: {ref.products}")
    return "\n".join(out)


def describe_condition(ref: ConditionRef, *, full: bool) -> str:
    head = f"{ref.title} ({ref.url})" if ref.url else ref.title
    out = [head]
    if ref.also_called:
        out.append(f"Also called: {ref.also_called}")
    if ref.groups:
        out.append(f"Topic groups: {ref.groups}")
    if full and ref.summary:
        out.append(ref.summary)
    return "\n".join(out)


async def _strict(session: AsyncSession, query: str) -> str | None:
    found = (
        await session.execute(text("SELECT plainto_tsquery('english', :q)::text"), {"q": query})
    ).scalar()
    return str(found) if found else None


async def lookup_medicines(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    query: str,
    *,
    limit: int = MEDICINE_LIMIT,
) -> list[MedicineRef]:
    """The closest RxNorm concepts to `query`: an exact name first, then ingredients and
    brands before the products that carry them, so "metformin" answers with metformin and its
    brands, and "metformin 500" with the 500 mg tablets."""
    query = query.strip()[:200]
    if not query:
        return []
    async with scoped_session(maker, ctx) as session:
        strict = await _strict(session, query)
        if not strict:
            return []
        # Widened once, to the name words alone, when the strength or form finds nothing.
        name_only = " ".join(
            w
            for w in re.split(r"\s+", query)
            if w and w.lower() not in _DOSE_WORDS and not any(c.isdigit() for c in w)
        )
        wider = await _strict(session, name_only) if name_only != query else None
        for tq in (strict, wider):
            if not tq:
                continue
            rows = await session.execute(
                text(
                    "SELECT rxcui, tty, name, synonyms, ingredients, brands, products"
                    " FROM app.medicine_refs WHERE search @@ CAST(:tq AS tsquery)"
                    " ORDER BY lower(name) = lower(:q) DESC,"
                    " CASE tty WHEN 'IN' THEN 0 WHEN 'BN' THEN 0 WHEN 'MIN' THEN 1"
                    " WHEN 'PIN' THEN 1 ELSE 2 END,"
                    " ts_rank(search, CAST(:tq AS tsquery)) DESC, length(name), rxcui"
                    " LIMIT :limit"
                ),
                {"tq": tq, "q": query, "limit": limit},
            )
            found = [MedicineRef(*r) for r in rows]
            if found:
                return found
        return []


async def lookup_conditions(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    query: str,
    *,
    limit: int = CONDITION_LIMIT,
) -> list[ConditionRef]:
    """The closest MedlinePlus topics to `query`: a title or other name that is the query
    itself first, then the topics whose title and other names match best. Every word must
    match: an OR over the summaries would answer "my strange skin thing" with Skin Aging, and
    a wrong topic is worse than the online lookup a miss stages."""
    query = query.strip()[:200]
    if not query:
        return []
    async with scoped_session(maker, ctx) as session:
        strict = await _strict(session, query)
        if not strict:
            return []
        rows = await session.execute(
            text(
                "SELECT topic_id, title, also_called, summary, groups, url"
                " FROM app.condition_refs WHERE search @@ CAST(:tq AS tsquery)"
                " ORDER BY (lower(title) = lower(:q)"
                "   OR lower(:q) = ANY(string_to_array(lower(also_called), '; '))) DESC,"
                " ts_rank(search, CAST(:tq AS tsquery)) DESC, length(title), topic_id"
                " LIMIT :limit"
            ),
            {"tq": strict, "q": query, "limit": limit},
        )
        return [ConditionRef(*r) for r in rows]


async def release(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext, source: Source
) -> str | None:
    """The release a source holds, or None when it isn't downloaded. The state table is
    owner-only, so a session that isn't the owner's reads None, and its lookup then finds no
    rows to name a release for either way."""
    async with scoped_session(maker, ctx) as session:
        found = (
            await session.execute(
                text("SELECT release FROM app.medical_ref_sources WHERE source = :s AND rows > 0"),
                {"s": source},
            )
        ).scalar()
    return str(found) if found is not None else None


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
                " FROM app.medical_ref_sources"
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
                f"INSERT INTO app.medical_ref_sources (source, {cols}, updated_at)"
                f" VALUES (:source, {params}, now())"
                f" ON CONFLICT (source) DO UPDATE SET {updates}, updated_at = now()"
            ),
            {"source": source, **values},
        )


async def mark_interrupted(maker: async_sessionmaker[AsyncSession], ctx: SessionContext) -> None:
    """At boot: an import that was running when the process stopped will never finish."""
    async with scoped_session(maker, ctx) as session:
        await session.execute(
            text(
                "UPDATE app.medical_ref_sources SET state = CASE WHEN rows > 0 THEN 'ready'"
                " ELSE 'failed' END,"
                " error = 'The box restarted during the download. Tap Update to try again.',"
                " bytes_done = 0, bytes_total = 0, updated_at = now()"
                " WHERE state IN ('downloading', 'importing')"
            )
        )


def clear_spool(blobs: Any) -> None:
    """At boot: whatever the spool holds is left from an import that never finished."""
    with contextlib.suppress(Exception):
        blobs.namespace(BLOB_NAMESPACE).clear()


_TABLES: dict[Source, str] = {"rxnorm": "medicine_refs", "medlineplus": "condition_refs"}


async def remove(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext, source: Source
) -> None:
    async with scoped_session(maker, ctx) as session:
        await session.execute(text(f"DELETE FROM app.{_TABLES[source]}"))
        await session.execute(
            text("DELETE FROM app.medical_ref_sources WHERE source = :s"), {"s": source}
        )


# --- download -----------------------------------------------------------------------------------


async def _page(url: str, get: Getter) -> str:
    body = bytearray()
    async with contextlib.aclosing(get(url)) as chunks:
        async for chunk in chunks:
            body += chunk
            if len(body) > _PAGE_CAP:
                raise Mismatch(f"{url}: longer than {_PAGE_CAP} bytes")
    return body.decode("utf-8", "replace")


async def _current_file(src: MedSource, get: Getter) -> tuple[RefFile, str]:
    """The file to fetch and the release it holds, when the name says ("" when only the
    download itself does)."""
    if src.id == "rxnorm":
        return RefFile(src.url, src.cap), ""
    dated = _MEDLINEPLUS_FILE.findall(await _page(src.url, get))
    if not dated:
        raise Mismatch(f"{src.url}: no topics file linked")
    newest = max(dated)
    return (
        RefFile(f"https://medlineplus.gov/xml/mplus_topics_compressed_{newest}.zip", src.cap),
        newest,
    )


def _rxnorm_release(path: str) -> str:
    """The release date from the zip's readme name, as YYYY-MM-DD."""
    with zipfile.ZipFile(path) as zf:
        for name in zf.namelist():
            if found := _RXNORM_README.search(name):
                month, day, year = found.groups()
                return f"{year}-{month}-{day}"
    return ""


class _Progress:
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


async def _nlm_get(url: str) -> AsyncGenerator[bytes]:
    """`food.refs._http_get` for NLM: the same streaming, but a redirect is followed only to
    HTTPS on NLM's own hosts, so neither download can be sent somewhere the owner didn't pick."""

    async def check(request: httpx.Request) -> None:
        if request.url.scheme != "https" or request.url.host not in _NLM_HOSTS:
            raise Mismatch(f"{request.url}: not an NLM download host")

    async with (
        httpx.AsyncClient(
            follow_redirects=True,
            timeout=httpx.Timeout(60.0),
            event_hooks={"request": [check]},
        ) as client,
        client.stream("GET", url) as reply,
    ):
        reply.raise_for_status()
        async for chunk in reply.aiter_bytes(1 << 20):
            yield chunk


# --- import -------------------------------------------------------------------------------------

_MEDICINE_COLUMNS = ["rxcui", "tty", "name", "synonyms", "ingredients", "brands", "products"]
_CONDITION_COLUMNS = ["topic_id", "title", "also_called", "summary", "groups", "url"]
_STAGE = {
    "rxnorm": (
        "CREATE TEMP TABLE stage_medicine (rxcui text, tty text, name text, synonyms text,"
        " ingredients text, brands text, products text) ON COMMIT DROP",
        "stage_medicine",
        _MEDICINE_COLUMNS,
    ),
    "medlineplus": (
        "CREATE TEMP TABLE stage_condition (topic_id text, title text, also_called text,"
        " summary text, groups text, url text) ON COMMIT DROP",
        "stage_condition",
        _CONDITION_COLUMNS,
    ),
}


async def _import(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    src: MedSource,
    path: str,
    progress: _Progress,
) -> int:
    create, stage, columns = _STAGE[src.id]
    table = _TABLES[src.id]
    cols = ", ".join(columns)
    async with scoped_session(maker, ctx) as session:
        await session.execute(text(create))
        await _copy_from_child(
            session, stage, columns, [src.id, path], progress, module="jbrain.medical.refs_parse"
        )
        staged = int((await session.execute(text(f"SELECT count(*) FROM {stage}"))).scalar() or 0)
        if staged == 0:
            # An empty parse is a broken file, not an empty table: the old copy stays.
            raise RuntimeError(f"{src.title}'s download held nothing to read in.")
        await session.execute(text(f"DELETE FROM app.{table}"))
        # The key's first copy wins, should a file ever list one twice.
        await session.execute(
            text(
                f"INSERT INTO app.{table} ({cols}) SELECT DISTINCT ON ({columns[0]}) {cols}"
                f" FROM {stage} WHERE {columns[0]} <> '' AND {columns[1]} <> ''"
                f" ORDER BY {columns[0]} ON CONFLICT DO NOTHING"
            )
        )
        return int((await session.execute(text(f"SELECT count(*) FROM app.{table}"))).scalar() or 0)


@dataclass
class Imports:
    """One download at a time for each source, in this process."""

    running: dict[str, asyncio.Task[None]] = field(default_factory=dict)
    get: Getter = _nlm_get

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
    src: MedSource,
    get: Getter = _nlm_get,
) -> None:
    """Download `src`, parse it, swap its rows in. Every failure ends in the source's row as
    `failed` with a reason the PWA shows, the old rows still in place."""
    progress = _Progress(maker, ctx, src.id)
    digest: str | None = None
    await _set_state(
        maker,
        ctx,
        src.id,
        state="downloading",
        bytes_done=0,
        bytes_total=src.expected,
        error="",
        started_at=_now(),
    )
    try:
        async with asyncio.timeout(FETCH_TIMEOUT_S):
            free = blobs.free_bytes()
            if free < src.needs_free:
                raise OSError(
                    f"Needs {src.needs_free / 1e9:.1f} GB free on the box and it has"
                    f" {free / 1e9:.1f} GB. Free some space and try again."
                )
            f, named = await _current_file(src, get)
            done = 0

            async def on_bytes(n: int) -> None:
                nonlocal done
                done += n
                await progress(done, max(src.expected, done))

            digest = await _download_pinned(blobs, f, get, on_bytes)
            path = str(blobs.path_for(digest))
            await _set_state(maker, ctx, src.id, state="importing", bytes_done=0, bytes_total=0)
            stamp = named or await asyncio.to_thread(_rxnorm_release, path)
            rows = await _import(maker, ctx, src, path, progress)
        await _set_state(
            maker,
            ctx,
            src.id,
            state="ready",
            rows=rows,
            release=stamp or time.strftime("%Y-%m-%d"),
            error="",
            bytes_done=0,
            bytes_total=0,
            finished_at=_now(),
        )
        log.info("medical.refs_imported", source=src.id, rows=rows)
    except Exception as exc:  # noqa: BLE001 — every failure is shown, and the old rows stay
        log.warning("medical.refs_import_failed", source=src.id, error=repr(exc))
        with contextlib.suppress(Exception):
            await _set_state(
                maker,
                ctx,
                src.id,
                state="failed",
                error=_plain(src, exc)[:500],
                bytes_done=0,
                bytes_total=0,
            )
    finally:
        if digest is not None:
            with contextlib.suppress(Exception):
                await blobs.delete(digest)


def _plain(src: MedSource, exc: Exception) -> str:
    """A failure as a sentence for the owner, never a URL (that goes to the log above)."""
    if isinstance(exc, TimeoutError):
        return "The download took over half an hour and was stopped. Try again later."
    if isinstance(exc, Mismatch):
        return (
            f"{src.title}'s download wasn't what this version of JBrain expects. Try again"
            " later, and if it keeps failing, the site may have changed."
        )
    if isinstance(exc, httpx.HTTPStatusError):
        return f"{src.title}'s download site answered {exc.response.status_code}. Try again later."
    if isinstance(exc, httpx.HTTPError):
        return f"Couldn't reach {src.title}'s download site. Try again later."
    return str(exc) or type(exc).__name__


def _now() -> datetime:
    return datetime.now(UTC)
