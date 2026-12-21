"""An in-memory chat pad for unit tests: the repo's contract over a dict, per chat, with the
real limit and scope checks (`check_put`, `PadScope`), so a refusal is the sentence the model
would get."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from jbrain.models.pad import (
    JERV,
    MAX_VERSIONS,
    PadEntry,
    PadError,
    PadScope,
    check_name,
    check_put,
    is_desk,
    line_count,
)


class FakePad:
    def __init__(self) -> None:
        self.files: dict[uuid.UUID, dict[str, str]] = {}
        self.versions: dict[tuple[uuid.UUID, str], dict[int, str]] = {}
        self.notes: dict[tuple[uuid.UUID, str, int], str] = {}
        self.authors: dict[tuple[uuid.UUID, str], str] = {}
        self.version_authors: dict[tuple[uuid.UUID, str, int], str] = {}

    def _latest(self, chat: uuid.UUID, name: str) -> int:
        return max(self.versions.get((chat, name), {1: ""}))

    async def list(self, _s: object, chat: uuid.UUID, *, scope: PadScope) -> list[PadEntry]:
        now = datetime.now(UTC)
        return [
            PadEntry(
                n,
                len(t.encode()),
                line_count(t),
                now,
                self._latest(chat, n),
                "",
                self.authors.get((chat, n), JERV),
            )
            for n, t in sorted(self.files.get(chat, {}).items())
            if scope.sees(n)
        ]

    async def get(
        self, _s: object, chat: uuid.UUID, name: str, *, scope: PadScope, lock: bool = False
    ) -> str | None:
        return self.files.get(chat, {}).get(name) if scope.sees(name) else None

    async def snapshot(
        self, _s: object, chat: uuid.UUID, *, scope: PadScope
    ) -> dict[str, tuple[str, int]]:
        return {
            n: (t, self._latest(chat, n))
            for n, t in self.files.get(chat, {}).items()
            if scope.sees(n)
        }

    async def all(self, _s: object, chat: uuid.UUID, *, scope: PadScope) -> dict[str, str]:
        return {n: t for n, t in self.files.get(chat, {}).items() if scope.sees(n)}

    async def get_version(
        self, _s: object, chat: uuid.UUID, name: str, version: int, *, scope: PadScope
    ) -> str | None:
        author = self.version_authors.get((chat, name, version), JERV)
        if not scope.sees(name) or not scope.sees_version_by(author):
            return None
        return self.versions.get((chat, name), {}).get(version)

    async def history(
        self, _s: object, chat: uuid.UUID, name: str, *, scope: PadScope
    ) -> list[PadEntry]:
        if not scope.sees(name):
            return []
        now = datetime.now(UTC)
        kept = self.versions.get((chat, name), {})
        rows = []
        for v, t in sorted(kept.items(), reverse=True):
            author = self.version_authors.get((chat, name, v), JERV)
            if scope.sees_version_by(author):
                note = self.notes.get((chat, name, v), "")
                rows.append(PadEntry(name, len(t.encode()), line_count(t), now, v, note, author))
        return rows

    async def put(
        self,
        _s: object,
        chat: uuid.UUID,
        name: str,
        content: str,
        note: str = "",
        *,
        scope: PadScope,
        expect: int | None = None,
    ) -> int:
        check_name(name)
        mine = self.files.setdefault(chat, {})
        check_put(
            name,
            content,
            {n: len(t.encode()) for n, t in mine.items()},
            scope=scope,
            authors={n: self.authors.get((chat, n), JERV) for n in mine},
        )
        if expect is not None:
            now = self._latest(chat, name) if name in mine else 0
            if now != expect:
                raise PadError(f"{name} moved on since this run read it, so it was not saved.")
        kept = self.versions.setdefault((chat, name), {})
        latest = max(kept, default=0)
        if mine.get(name) == content:
            return latest
        self.authors.setdefault((chat, name), scope.writer)
        mine[name] = content
        kept[latest + 1] = content
        self.notes[(chat, name, latest + 1)] = note
        self.version_authors[(chat, name, latest + 1)] = scope.writer
        for old in [v for v in kept if v <= latest + 1 - MAX_VERSIONS]:
            del kept[old]
        return latest + 1

    async def writers(self, _s: object, chat: uuid.UUID, name: str, *, scope: PadScope) -> set[str]:
        if not scope.sees(name) or name not in self.files.get(chat, {}):
            return set()
        kept = self.versions.get((chat, name), {})
        return {self.version_authors.get((chat, name, v), JERV) for v in kept} | {
            self.authors.get((chat, name), JERV)
        }

    async def set_author(
        self, _s: object, chat: uuid.UUID, name: str, author: str, *, scope: PadScope
    ) -> bool:
        if scope.desk_only or not is_desk(name) or name not in self.files.get(chat, {}):
            return False
        self.authors[(chat, name)] = author
        return True

    async def delete(self, _s: object, chat: uuid.UUID, name: str, *, scope: PadScope) -> bool:
        if not scope.sees(name):
            return False
        if scope.desk_only and self.authors.get((chat, name), JERV) != scope.writer:
            return False
        kept = self.versions.get((chat, name), {})
        if scope.desk_only and any(
            self.version_authors.get((chat, name, v), JERV) != scope.writer for v in kept
        ):
            return False
        self.versions.pop((chat, name), None)
        self.authors.pop((chat, name), None)
        return self.files.get(chat, {}).pop(name, None) is not None
