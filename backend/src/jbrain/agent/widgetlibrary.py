"""The box-wide widget library (WIDGETS_PLAN.md, "Widget library").

A widget that works in one chat can be saved here and added to others. A library item is a
self-contained copy: the widget's code, its approved sources (never an ask still open), its
controls with their defaults (never the owner's current values), its alert words and hold, its
card's width and theme, and its files and newest picture as blobs the library holds itself, so
deleting the chat it came from takes nothing away. The pad is never copied: it is the chat's
working state, and may hold anything the owner said there. A copy saved from a widget that
reads the pad reads none, and the save card says so.

**Saving is always the owner's tap.** The library is box-wide, so even the owner's own clean
turn only puts a save card in the chat (`widget library_save`); the item is written by his Save
on it (`api/widget_library.py`), bound to the widget as the card showed it (`library_digest`).

**Dave adds; the owner asks him to** (owner, 2026-12-27: "Agent should be the one to add"). The
sources were allowed in the chat the widget was saved from and again by the owner's Save, so the
owner's own clean turn asking Dave makes an approved copy outright; any other turn gets the
usual ask card. `library_find` takes the owner's loose words ("the space station map"), not a
name, and ranks the library against them (`rank`).

**The firewall holds.** An item carries the domain of the chat it was saved from, under the
`has_domain_scope` policy `chat_widgets` uses. Each chat reads the library under its own narrowed
context, so a health chat's widget is never found by, or added to, a general chat.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from difflib import SequenceMatcher
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import urlsplit

import structlog
from sqlalchemy import Text, cast, delete, func, select
from sqlalchemy.exc import IntegrityError

from jbrain.agent import url_provenance
from jbrain.agent.chat_images import ImageTooLarge, UndecodableImage, persist_chat_image
from jbrain.agent.contracts import ViewPayload
from jbrain.agent.widgetcontrols import Control, actions_of, inputs_of
from jbrain.agent.widgets import (
    MAX_WIDGETS_PER_CHAT,
    NAME_RE,
    Source,
    StaleProposal,
    Widget,
    WidgetFile,
    WidgetRefused,
    WidgetRepo,
    _controls,
    _printable,
    _sources,
    check_title,
    library_digest,
    utcnow,
)
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.agent import AgentSession, ChatWidget, WidgetLibraryItem
from jbrain.models.pad import JERV_SCOPE, PadRepo

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from jbrain.agent.attachments import TurnAttachmentRepo
    from jbrain.models.images import GeneratedImageRepo
    from jbrain.storage import BlobStore

log = structlog.get_logger()

SAVE_VIEW: Final = "widget_library_save"
# The box's library is the owner's shelf, not an archive: past this he removes one first.
MAX_ITEMS: Final = 200
MAX_DESCRIPTION_CHARS: Final = 200
MAX_TOPIC_CHARS: Final = 16
FIND_LIMIT: Final = 5
# An empty `library_find` lists the whole library up to this; a description narrows it.
LIST_LIMIT: Final = 40
_TOPIC_RE: Final = re.compile(r"[A-Za-z][A-Za-z0-9 &-]*")


class LibraryRefused(WidgetRefused):
    """A library save or add a rule refused; `str(exc)` says why."""


class NameTaken(LibraryRefused):
    """A save under a name the library already holds in this domain: the card offers Replace."""

    def __init__(self, existing: LibraryItem) -> None:
        super().__init__(f"The library already has a widget named {existing.title!r}.")
        self.existing = existing


@dataclass(frozen=True)
class LibraryFile:
    """One of a library item's files: the name its code opens under artifacts/, and the
    library's own copy of the bytes."""

    name: str
    sha256: str
    filename: str
    size: int
    media_type: str

    def as_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "sha256": self.sha256,
            "filename": self.filename,
            "size": self.size,
            "media_type": self.media_type,
        }


def _lib_files(raw: object) -> tuple[LibraryFile, ...]:
    if not isinstance(raw, list):
        return ()
    return tuple(
        LibraryFile(
            str(f.get("name", "")),
            str(f.get("sha256", "")),
            str(f.get("filename", "")),
            int(f.get("size") or 0),
            str(f.get("media_type") or "text/plain"),
        )
        for f in raw
        if isinstance(f, dict)
    )


@dataclass(frozen=True)
class LibraryItem:
    id: str
    domain_code: str
    name: str
    title: str
    description: str
    topic: str
    code: str
    sources: tuple[Source, ...]
    controls: tuple[Control, ...]
    width: int
    theme: str
    alert_template: str | None
    alert_hold: int
    files: tuple[LibraryFile, ...]
    preview_sha256: str | None
    source_session_id: str | None
    source_widget_id: str | None
    source_digest: str | None
    created_at: datetime
    updated_at: datetime

    @property
    def hosts(self) -> list[str]:
        return list(dict.fromkeys(urlsplit(s.url).hostname or "?" for s in self.sources))


def _item(row: WidgetLibraryItem) -> LibraryItem:
    return LibraryItem(
        id=str(row.id),
        domain_code=row.domain_code,
        name=row.name,
        title=row.title,
        description=row.description,
        topic=row.topic,
        code=row.code,
        sources=_sources(row.sources),
        controls=_controls(row.controls),
        width=row.width,
        theme=row.theme,
        alert_template=row.alert_template,
        alert_hold=row.alert_hold,
        files=_lib_files(row.files),
        preview_sha256=row.preview_sha256,
        source_session_id=str(row.source_session_id) if row.source_session_id else None,
        source_widget_id=str(row.source_widget_id) if row.source_widget_id else None,
        source_digest=row.source_digest,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def check_description(raw: object) -> str:
    """A library item's line of description: one line, at most 200 characters, naming no site.
    Dave wrote it and the owner kept it on the card, and other chats' Dave reads it in
    `library_find`, so it can carry no address to fetch."""
    if raw is None:
        return ""
    text = " ".join(_printable(str(raw)).split())
    if len(text) > MAX_DESCRIPTION_CHARS:
        raise LibraryRefused(f"description must be at most {MAX_DESCRIPTION_CHARS} characters.")
    if url_provenance.names_a_site(text):
        raise LibraryRefused("description must not name a site or address.")
    return text


def check_topic(raw: object) -> str:
    """One short word the library groups by (Space, Weather, Flights), first letter upper."""
    if raw is None:
        return ""
    text = " ".join(_printable(str(raw)).split())
    if not text:
        return ""
    if len(text) > MAX_TOPIC_CHARS or not _TOPIC_RE.fullmatch(text):
        raise LibraryRefused(
            f"topic is one short word like Space or Weather (letters, at most {MAX_TOPIC_CHARS})."
        )
    return text[:1].upper() + text[1:]


def slug(title: str, fallback: str) -> str:
    """The library name a title files under: "Where's the ISS" as wheres-the-iss."""
    words = re.sub(r"[^a-z0-9]+", "-", title.lower().replace("'", "")).strip("-")[:40].strip("-")
    return words if NAME_RE.fullmatch(words) else fallback


# Words that say nothing about which widget is meant ("show me the widget for ...").
_STOP: Final = frozenset(
    [
        "a",
        "an",
        "the",
        "of",
        "to",
        "in",
        "on",
        "at",
        "for",
        "and",
        "or",
        "my",
        "our",
        "me",
        "is",
        "it",
        "its",
        "this",
        "that",
        "with",
        "from",
        "by",
        "show",
        "widget",
        "widgets",
        "one",
        "some",
        "please",
        "can",
        "you",
        "find",
        "add",
        "put",
        "use",
        "here",
        "thing",
        "things",
        "chat",
    ]
)
# Where a word matched, weighed: the title is what the owner named it.
_FIELDS: Final = (("title", 3.0), ("name", 2.0), ("topic", 2.0), ("description", 1.0))
# Past this share of the best item's score an item is noise, not a second candidate; under the
# floor a match is one weak word, not the widget meant.
_KEEP_SHARE: Final = 0.34
_MIN_SCORE: Final = 0.15


@dataclass(frozen=True)
class Match:
    item: LibraryItem
    used_in: int
    score: float
    # What matched, for Dave to say why he picked it: "space, station (description)".
    reason: str


def _words(text: str) -> list[str]:
    return re.sub(r"[^a-z0-9]+", " ", text.lower().replace("'", "")).split()


def _stem(word: str) -> str:
    """Plurals and the commonest endings off, so "planes" meets "plane" and "tracking"
    meets "tracker" at their shared start."""
    for end, put in (("ies", "y"), ("ing", ""), ("ers", ""), ("er", ""), ("ed", "")):
        if word.endswith(end) and len(word) - len(end) >= 3:
            return word[: -len(end)] + put
    if re.search(r"(ss|x|z|ch|sh)es$", word):
        return word[:-2]
    if word.endswith("s") and not word.endswith("ss") and len(word) > 3:
        return word[:-1]
    return word


def _fit(term: str, word: str) -> float:
    """How well one query word fits one of an item's words: the same stem, a start of it
    (cut short), inside it, or a near miss (a typo)."""
    if term == word:
        return 1.0
    short, long_ = sorted((term, word), key=len)
    if len(short) >= 3 and long_.startswith(short):
        return 0.75
    if len(short) >= 5 and short in long_:
        return 0.5
    if len(short) >= 4 and SequenceMatcher(None, term, word).ratio() >= 0.8:
        return 0.6
    return 0.0


def rank(
    rows: Sequence[tuple[LibraryItem, int]], query: str, *, limit: int = FIND_LIMIT
) -> list[Match]:
    """The library is small (at most `MAX_ITEMS`), so it is ranked here rather than in SQL: each
    query word's best fit across the title, name, topic and description, weighed by where it
    fit. Case, punctuation, word endings and a typo don't stop a match."""
    terms = [_stem(w) for w in _words(query) if w not in _STOP][:8]
    if not terms:
        return [Match(item, used, 0.0, "") for item, used in rows][:limit]
    scored: list[Match] = []
    for item, used in rows:
        fields = {
            "title": item.title,
            "name": item.name.replace("-", " "),
            "topic": item.topic,
            "description": item.description,
        }
        stems = {f: [_stem(w) for w in _words(fields[f])] for f, _ in _FIELDS}
        total = 0.0
        hits: dict[str, list[str]] = {}
        for term in terms:
            best, where = 0.0, ""
            for field, weight in _FIELDS:
                fit = max((_fit(term, w) for w in stems[field]), default=0.0) * weight
                if fit > best:
                    best, where = fit, field
            if best:
                total += best
                hits.setdefault(where, []).append(term)
        if total:
            reason = "; ".join(f"{', '.join(t)} ({f})" for f, t in hits.items())
            scored.append(Match(item, used, total / (3.0 * len(terms)), reason))
    scored.sort(key=lambda m: (-m.score, -m.item.created_at.timestamp()))
    if not scored:
        return []
    floor = max(scored[0].score * _KEEP_SHARE, _MIN_SCORE)
    return [m for m in scored if m.score >= floor][:limit]


class LibraryRepo:
    """The library's rows, read and written under the caller's context: the owner's whole one
    for the library page, a chat's narrowed one wherever a chat reads or adds."""

    def __init__(self, maker: async_sessionmaker[AsyncSession]) -> None:
        self._maker = maker

    async def list(self, ctx: SessionContext, *, topic: str = "") -> list[tuple[LibraryItem, int]]:
        """Items `ctx` can see, newest first, each with how many chats it sees use it."""
        used = (
            select(func.count())
            .select_from(ChatWidget)
            .where(ChatWidget.library_id == WidgetLibraryItem.id)
            .scalar_subquery()
        )
        stmt = select(WidgetLibraryItem, used)
        if topic:
            stmt = stmt.where(func.lower(WidgetLibraryItem.topic) == topic.lower())
        stmt = stmt.order_by(WidgetLibraryItem.created_at.desc()).limit(MAX_ITEMS)
        async with scoped_session(self._maker, ctx) as session:
            rows = (await session.execute(stmt)).all()
            return [(_item(r), int(n or 0)) for r, n in rows]

    async def search(
        self, ctx: SessionContext, query: str, *, topic: str = "", limit: int = FIND_LIMIT
    ) -> list[Match]:
        """The items `ctx` sees that best fit a loose description, best first; every item,
        newest first, for an empty one."""
        rows = await self.list(ctx, topic=topic)
        return rank(rows, query, limit=limit)

    async def get(self, ctx: SessionContext, item_id: str) -> LibraryItem | None:
        try:
            key = uuid.UUID(item_id)
        except ValueError:
            return None
        async with scoped_session(self._maker, ctx) as session:
            row = await session.get(WidgetLibraryItem, key)
            return _item(row) if row is not None else None

    async def find(self, ctx: SessionContext, ref: str) -> LibraryItem | None:
        """An item by its whole id or the 8-character start `library_find` shows, when only one
        item `ctx` sees starts so."""
        ref = ref.strip().lower()
        if len(ref) == 36:
            return await self.get(ctx, ref)
        if not re.fullmatch(r"[0-9a-f]{8,35}", ref):
            return None
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.scalars(
                    select(WidgetLibraryItem)
                    .where(cast(WidgetLibraryItem.id, Text).like(ref + "%"))
                    .limit(2)
                )
            ).all()
            return _item(rows[0]) if len(rows) == 1 else None

    async def named(self, ctx: SessionContext, domain_code: str, name: str) -> LibraryItem | None:
        async with scoped_session(self._maker, ctx) as session:
            row = await session.scalar(
                select(WidgetLibraryItem).where(
                    WidgetLibraryItem.domain_code == domain_code, WidgetLibraryItem.name == name
                )
            )
            return _item(row) if row is not None else None

    async def from_widget(self, ctx: SessionContext, widget_id: str) -> LibraryItem | None:
        """The newest item saved from this chat widget, for its save card's state."""
        async with scoped_session(self._maker, ctx) as session:
            row = await session.scalar(
                select(WidgetLibraryItem)
                .where(WidgetLibraryItem.source_widget_id == uuid.UUID(widget_id))
                .order_by(WidgetLibraryItem.updated_at.desc())
                .limit(1)
            )
            return _item(row) if row is not None else None

    async def chats(self, ctx: SessionContext, item_id: str) -> list[tuple[str, str]]:
        """(chat id, title) of each chat `ctx` sees whose widget was added from the item."""
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    select(AgentSession.id, AgentSession.title)
                    .where(
                        AgentSession.id.in_(
                            select(ChatWidget.session_id).where(
                                ChatWidget.library_id == uuid.UUID(item_id)
                            )
                        )
                    )
                    .order_by(AgentSession.last_active_at.desc())
                )
            ).all()
            return [(str(i), t or "") for i, t in rows]

    async def chat_title(self, ctx: SessionContext, session_id: str) -> str | None:
        async with scoped_session(self._maker, ctx) as session:
            row = await session.get(AgentSession, uuid.UUID(session_id))
            return (row.title or "") if row is not None else None

    async def save(
        self,
        ctx: SessionContext,
        *,
        domain_code: str,
        name: str,
        title: str,
        description: str,
        topic: str,
        widget: Widget,
        files: tuple[LibraryFile, ...],
        preview_sha256: str | None,
        replace_id: str | None,
        now: datetime,
    ) -> LibraryItem:
        """Write the copy: a new item, or over `replace_id` (one `ctx` sees). NameTaken when a
        new item's name is held in this domain already."""
        values: dict[str, Any] = {
            "name": name,
            "title": title,
            "description": description,
            "topic": topic,
            "code": widget.code,
            "sources": [s.as_json() for s in widget.sources],
            "controls": list(widget.controls),
            "width": widget.width,
            "theme": widget.theme,
            "alert_template": widget.alert_template,
            "alert_hold": widget.alert_hold,
            "files": [f.as_json() for f in files],
            "preview_sha256": preview_sha256,
            "source_session_id": uuid.UUID(widget.session_id),
            "source_widget_id": uuid.UUID(widget.id),
            "source_digest": library_digest(widget),
            "updated_at": now,
        }
        async with scoped_session(self._maker, ctx) as session:
            if replace_id is not None:
                row = await session.get(
                    WidgetLibraryItem, uuid.UUID(replace_id), with_for_update=True
                )
                if row is None:
                    raise LibraryRefused("That library widget is gone; save it as a new one.")
                for key, value in values.items():
                    setattr(row, key, value)
                try:
                    await session.flush()
                except IntegrityError as exc:
                    raise LibraryRefused(
                        "Another library widget already has that name; pick another."
                    ) from exc
                return _item(row)
            count = await session.scalar(select(func.count()).select_from(WidgetLibraryItem))
            if int(count or 0) >= MAX_ITEMS:
                raise LibraryRefused(
                    f"The library holds {MAX_ITEMS} widgets; remove one before saving another."
                )
            existing = await session.scalar(
                select(WidgetLibraryItem).where(
                    WidgetLibraryItem.domain_code == domain_code, WidgetLibraryItem.name == name
                )
            )
            if existing is not None:
                raise NameTaken(_item(existing))
            row = WidgetLibraryItem(
                id=uuid.uuid4(), domain_code=domain_code, created_at=now, **values
            )
            session.add(row)
            try:
                await session.flush()
            except IntegrityError as exc:
                raise LibraryRefused(
                    "A widget of that name was saved at the same moment; save again."
                ) from exc
            return _item(row)

    async def remove(self, ctx: SessionContext, item_id: str) -> bool:
        """Take it out of the library. The chats' copies stay; their link to it clears."""
        try:
            key = uuid.UUID(item_id)
        except ValueError:
            return False
        async with scoped_session(self._maker, ctx) as session:
            done = await session.execute(
                delete(WidgetLibraryItem).where(WidgetLibraryItem.id == key)
            )
            return bool(done.rowcount)  # type: ignore[attr-defined]


@dataclass(frozen=True)
class Added:
    widget: Widget
    files: tuple[WidgetFile, ...]


class WidgetLibrary:
    """Saving a chat's widget into the library and adding a library item to a chat: the
    copies of files and pictures in both directions, through the storage abstraction."""

    def __init__(
        self,
        repo: LibraryRepo,
        widgets: WidgetRepo,
        maker: async_sessionmaker[AsyncSession],
        blobs: BlobStore,
        images: GeneratedImageRepo,
        attachments: TurnAttachmentRepo | None,
        pads: PadRepo | None = None,
    ) -> None:
        self.repo = repo
        self._widgets = widgets
        self._maker = maker
        self._blobs = blobs
        self._images = images
        self._attachments = attachments
        self._pads = pads or PadRepo()

    async def pad_names(self, ctx: SessionContext, session_id: str) -> list[str]:
        """The chat's pad files by name, for the save card's "left out" line."""
        async with scoped_session(self._maker, ctx) as session:
            entries = await self._pads.list(session, uuid.UUID(session_id), scope=JERV_SCOPE)
            return [e.name for e in entries]

    async def _pack_files(self, owner: SessionContext, widget: Widget) -> tuple[LibraryFile, ...]:
        """The widget's files as the library's own copies: read under the chat's attachment
        context, written back through the store, so the item never names a chat attachment."""
        if not widget.files:
            return ()
        if self._attachments is None:
            raise LibraryRefused("this box can't copy a widget's files.")
        att_ctx = await self._attachments.session_read_context(owner, widget.session_id)
        if att_ctx is None:
            raise LibraryRefused("this chat's files can't be reached from here.")
        out: list[LibraryFile] = []
        for f in widget.files:
            info = await self._attachments.get(att_ctx, f.attachment_id)
            if info is None or info.session_id != widget.session_id:
                raise LibraryRefused(
                    f"its file {f.filename or f.name} is no longer in this chat; save the widget"
                    " again without it first."
                )
            try:
                data = await self._blobs.get(info.sha256)
            except FileNotFoundError as exc:
                raise LibraryRefused(f"its file {f.filename or f.name} is missing.") from exc
            sha = await self._blobs.put(data)
            out.append(LibraryFile(f.name, sha, info.filename, len(data), info.media_type))
        return tuple(out)

    async def _pack_preview(self, scoped: SessionContext, widget: Widget) -> str | None:
        if widget.last_image_id is None:
            return None
        async with scoped_session(self._maker, scoped) as session:
            row = await self._images.get(session, widget.last_image_id)
            sha = row.blob_sha256 if row is not None else None
        if sha is None:
            return None
        try:
            return await self._blobs.put(await self._blobs.get(sha))
        except FileNotFoundError:
            return None

    async def save(
        self,
        owner: SessionContext,
        widget_id: str,
        *,
        digest: str,
        title: object,
        description: object,
        topic: object,
        replace_id: str | None,
        now: datetime | None = None,
    ) -> LibraryItem:
        """The save card's Save: the widget as the card showed it, copied into the library under
        its chat's own context and domain. StaleProposal (from `widgets`) when it changed."""
        session_id = await self._widgets.locate(owner, widget_id)
        resolved = await self._widgets.chat(owner, session_id) if session_id else None
        if session_id is None or resolved is None:
            raise LookupError("no such widget")
        scoped, domain = resolved
        widget = await self._widgets.get(scoped, session_id, widget_id)
        if widget is None:
            raise LookupError("no such widget")
        if not widget.approved:
            raise LibraryRefused("It waits for your OK in its chat; allow it there first.")
        if library_digest(widget) != digest:
            raise StaleProposal("This widget changed since this card. Ask Dave for a new one.")
        shown = check_title(title)
        if shown is None:
            raise LibraryRefused("Give it a name.")
        files = await self._pack_files(owner, widget)
        preview = await self._pack_preview(scoped, widget)
        return await self.repo.save(
            scoped,
            domain_code=domain,
            name=slug(shown, widget.name),
            title=shown,
            description=check_description(description),
            topic=check_topic(topic),
            widget=widget,
            files=files,
            preview_sha256=preview,
            replace_id=replace_id,
            now=now or utcnow(),
        )

    async def add(
        self,
        owner: SessionContext,
        item: LibraryItem,
        session_id: str,
        scoped: SessionContext,
        domain: str,
        *,
        approved_by: str | None,
        now: datetime | None = None,
    ) -> Added:
        """A new widget in the chat copied from `item` (already read under the chat's own
        context): its files copied in as the chat's own attachments, so `files` reads them as
        any widget's, and its newest picture as the chat's, so its card has one before it runs."""
        # Checked before any file is copied in, and again under the chat's lock by the write.
        existing = await self._widgets.list(scoped, session_id)
        if len(existing) >= MAX_WIDGETS_PER_CHAT:
            raise LibraryRefused(
                f"this chat already holds {MAX_WIDGETS_PER_CHAT} widgets; delete one first."
            )
        files = await self._unpack_files(owner, session_id, item)
        image_id = await self._unpack_preview(scoped, session_id, item)
        widget = await self._widgets.add_copy(
            scoped,
            session_id,
            domain_code=domain,
            base_name=item.name,
            title=item.title,
            sources=item.sources,
            code=item.code,
            controls=item.controls,
            width=item.width,
            theme=item.theme,
            alert_template=item.alert_template,
            alert_hold=item.alert_hold,
            files=files,
            library_id=item.id,
            approved_by=approved_by,
            now=now or utcnow(),
            last_image_id=image_id,
        )
        return Added(widget, files)

    async def _unpack_files(
        self, owner: SessionContext, session_id: str, item: LibraryItem
    ) -> tuple[WidgetFile, ...]:
        if not item.files:
            return ()
        if self._attachments is None:
            raise LibraryRefused("this box can't copy a widget's files into a chat.")
        write = await self._attachments.session_write_context(owner, session_id)
        if write is None:
            raise LibraryRefused("this chat's files can't be reached from here.")
        att_ctx, att_domain = write
        out: list[WidgetFile] = []
        for f in item.files:
            try:
                data = await self._blobs.get(f.sha256)
            except FileNotFoundError as exc:
                raise LibraryRefused(f"its file {f.filename or f.name} is missing.") from exc
            sha = await self._blobs.put(data)
            # Shelved: in the chat's Artifacts, never loaded into the conversation unasked.
            info = await self._attachments.add(
                att_ctx,
                session_id,
                sha256=sha,
                filename=f.filename or f.name,
                media_type=f.media_type,
                size_bytes=len(data),
                domain_code=att_domain,
                shelved=True,
            )
            out.append(WidgetFile(f.name, info.id, info.filename, info.size_bytes))
        return tuple(out)

    async def _unpack_preview(
        self, scoped: SessionContext, session_id: str, item: LibraryItem
    ) -> str | None:
        if item.preview_sha256 is None:
            return None
        try:
            data = await self._blobs.get(item.preview_sha256)
            row = await persist_chat_image(
                self._maker,
                scoped,
                self._blobs,
                self._images,
                data=data,
                provenance="widget",
                model="htmlrender",
                prompt=f"widget {item.name}",
                agent_session_id=session_id,
            )
        except (FileNotFoundError, UndecodableImage, ImageTooLarge):
            return None
        return str(row.id)

    async def preview(self, ctx: SessionContext, item_id: str) -> bytes | None:
        item = await self.repo.get(ctx, item_id)
        if item is None or item.preview_sha256 is None:
            return None
        try:
            return await self._blobs.get(item.preview_sha256)
        except FileNotFoundError:
            return None


def what_goes(widget: Widget, pad_files: Sequence[str]) -> dict[str, Any]:
    """The save card's "What goes with it", in data: the code's size, each address's host,
    each file by name and size, the pad left out (and what it holds), the controls by count."""
    inputs = inputs_of(widget.controls)
    return {
        "code_bytes": len(widget.code.encode()),
        "sources": [
            {"name": s.name, "host": urlsplit(s.url).hostname or "?"} for s in widget.sources
        ],
        "files": [{"name": f.name, "filename": f.filename, "size": f.size} for f in widget.files],
        "pad": widget.pad,
        "pad_files": list(pad_files),
        "inputs": len(inputs),
        "buttons": len(actions_of(widget.controls)),
        "alert": widget.alert_template is not None,
    }


def save_card(
    widget: Widget,
    *,
    title: str,
    description: str,
    topic: str,
    pad_files: Sequence[str],
    existing: LibraryItem | None,
) -> ViewPayload:
    """The save card (docs/mocks/widgets/library.html, "Saving one"): the name, description and
    topic Dave suggests, which the owner may change, what goes with the copy, and the digest his
    Save is bound to. Data only; the component words it."""
    return ViewPayload(
        view=SAVE_VIEW,
        data={
            "session_id": widget.session_id,
            "widget_id": widget.id,
            "name": widget.name,
            "image_id": widget.last_image_id,
            "title": title,
            "description": description,
            "topic": topic,
            "digest": library_digest(widget),
            "goes": what_goes(widget, pad_files),
            "existing": {"id": existing.id, "title": existing.title} if existing else None,
        },
    )
