"""An in-memory chat pad for unit tests: the repo's contract over a dict, per chat, with the
real limit checks (`check_put`), so a refusal is the sentence the model would get."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from jbrain.models.pad import MAX_VERSIONS, PadEntry, PadError, check_name, check_put, line_count


class FakePad:
    def __init__(self) -> None:
        self.files: dict[uuid.UUID, dict[str, str]] = {}
        self.versions: dict[tuple[uuid.UUID, str], dict[int, str]] = {}
        self.notes: dict[tuple[uuid.UUID, str, int], str] = {}

    async def list(self, _s: object, chat: uuid.UUID) -> list[PadEntry]:
        now = datetime.now(UTC)
        return [
            PadEntry(
                n, len(t.encode()), line_count(t), now, max(self.versions.get((chat, n), {1: ""}))
            )
            for n, t in sorted(self.files.get(chat, {}).items())
        ]

    async def get(
        self, _s: object, chat: uuid.UUID, name: str, *, lock: bool = False
    ) -> str | None:
        return self.files.get(chat, {}).get(name)

    async def snapshot(self, _s: object, chat: uuid.UUID) -> dict[str, tuple[str, int]]:
        return {
            n: (t, max(self.versions.get((chat, n), {1: ""})))
            for n, t in self.files.get(chat, {}).items()
        }

    async def all(self, _s: object, chat: uuid.UUID) -> dict[str, str]:
        return dict(self.files.get(chat, {}))

    async def get_version(self, _s: object, chat: uuid.UUID, name: str, version: int) -> str | None:
        return self.versions.get((chat, name), {}).get(version)

    async def history(self, _s: object, chat: uuid.UUID, name: str) -> list[PadEntry]:
        now = datetime.now(UTC)
        kept = self.versions.get((chat, name), {})
        return [
            PadEntry(
                name, len(t.encode()), line_count(t), now, v, self.notes.get((chat, name, v), "")
            )
            for v, t in sorted(kept.items(), reverse=True)
        ]

    async def put(
        self,
        _s: object,
        chat: uuid.UUID,
        name: str,
        content: str,
        note: str = "",
        *,
        expect: int | None = None,
    ) -> int:
        check_name(name)
        mine = self.files.setdefault(chat, {})
        if expect is not None:
            now = max(self.versions.get((chat, name), {1: ""})) if name in mine else 0
            if now != expect:
                raise PadError(f"{name} moved on since this run read it, so it was not saved.")
        check_put(name, content, {n: len(t.encode()) for n, t in mine.items()})
        kept = self.versions.setdefault((chat, name), {})
        latest = max(kept, default=0)
        if mine.get(name) == content:
            return latest
        mine[name] = content
        kept[latest + 1] = content
        self.notes[(chat, name, latest + 1)] = note
        for old in [v for v in kept if v <= latest + 1 - MAX_VERSIONS]:
            del kept[old]
        return latest + 1

    async def delete(self, _s: object, chat: uuid.UUID, name: str) -> bool:
        self.versions.pop((chat, name), None)
        return self.files.get(chat, {}).pop(name, None) is not None
