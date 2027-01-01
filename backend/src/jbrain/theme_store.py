"""The owner's own themes as stored (DESIGN.md "Theming"): the models, and every write to them.

A theme is twelve colors and, optionally, a chat background: a set of pictures with a
darkness, an idea to generate more from, and whether a fresh set is made every night. The
list rides one owner-only app.settings key. The phone edits a theme's colors and background
settings (api/themes.py); the pictures in a set are only ever added and removed here, by the
upload, the generator and the remove route, so a phone saving a stale copy of a theme can
never drop a picture the box just painted.

Every read-modify-write of the key goes through one lock: the api is one process, and a
painter appending a picture while a phone saves the theme's darkness must not lose either.
"""

from __future__ import annotations

import asyncio
import random
from collections.abc import Callable
from typing import Annotated, Any, Protocol, cast

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    field_validator,
)

from jbrain.db.session import SessionContext
from jbrain.settings_store import THEMES_KEY
from jbrain.theme_series import Palette, Vary

# Which picture each conversation wears under each theme ({"<theme id>/<session id>": image
# id}), so a chat keeps the picture it was given, on every phone. Stored as [key, id] pairs,
# oldest first, since a jsonb object sorts its keys and the cap must drop the oldest.
PICKS_KEY = "theme_bg_picks"
PICKS_MAX = 2000
# The last pictures each view was given under each theme, and the one it shows a chat not
# saved yet (`_Views`): a new pick skips the last three while the set has others (owner,
# 2027-01-01, "not one of the last three backgrounds we have used on that same view"). A view
# is a surface (Research, Brain, a note, the notes list), so switching chats there doesn't
# bring one straight back. Each view has its own stand-in, since the three it must skip are
# its own: one shared by all views could be one of another's and change on a first message.
RECENT_KEY = "theme_bg_recent"
RECENT_KEPT = 3
VIEW_PATTERN = r"^[a-z]{1,16}$"

# Mirrors COLOR_KEYS in frontend/src/themeColors.ts; the CSS token each one sets is `--<key>`.
COLOR_KEYS = frozenset(
    {
        "bg",
        "surface",
        "surface-2",
        "border",
        "text",
        "text-2",
        "text-3",
        "steel",
        "green",
        "amber",
        "rose",
        "violet",
    }
)
MAX_THEMES = 50
MAX_PICTURES = 30
COUNT_MAX = 10
IDEA_MAX = 300
# "mine-" keeps an own theme's id from ever shadowing a built-in one.
ID_PATTERN = r"^mine-[a-z0-9]{1,24}$"
IMAGE_ID_PATTERN = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"

Hex = Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")]
ImageId = Annotated[str, StringConstraints(pattern=IMAGE_ID_PATTERN)]


class Size(BaseModel):
    """The phone's screen in device pixels, portrait: what a picture is made to fill."""

    model_config = ConfigDict(extra="forbid")

    w: int = Field(ge=320, le=2160)
    h: int = Field(ge=480, le=4096)


class BackgroundSettings(BaseModel):
    """What a phone may set about a theme's background. The pictures are not among them."""

    model_config = ConfigDict(extra="forbid")

    # The theme's background color laid over the picture, in percent: 20 is mostly picture.
    dim: int = Field(default=55, ge=20, le=90)
    idea: str = Field(default="", max_length=IDEA_MAX)
    count: int = Field(default=4, ge=1, le=COUNT_MAX)
    nightly: bool = False
    size: Size | None = None
    # What changes from picture to picture in a set, and which colors (theme_series.py).
    vary: Vary = "color"
    palette: Palette = "wheel"

    @field_validator("idea")
    @classmethod
    def _idea(cls, v: str) -> str:
        return " ".join(v.split())


class Background(BackgroundSettings):
    images: list[ImageId] = Field(default_factory=list, max_length=MAX_PICTURES)
    # The next picture a new conversation gets, as an index into `images` (round robin).
    next: int = Field(default=0, ge=0)


class ThemeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=40)
    colors: dict[str, Hex]
    background: BackgroundSettings | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        name = " ".join(v.split())
        if not name:
            raise ValueError("a theme needs a name")
        return name

    @field_validator("colors")
    @classmethod
    def _colors(cls, v: dict[str, str]) -> dict[str, str]:
        # All twelve or nothing: a theme missing one would half-apply over the last theme.
        if set(v) != COLOR_KEYS:
            raise ValueError(f"colors must be exactly {sorted(COLOR_KEYS)}")
        return {k: c.lower() for k, c in v.items()}


class Theme(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=ID_PATTERN)
    name: str
    colors: dict[str, str]
    background: Background | None = None


class Themes(BaseModel):
    themes: list[Theme]


def _theme(item: Any) -> Theme | None:
    try:
        raw = cast(dict[str, Any], item)
        body = ThemeBody.model_validate({k: raw[k] for k in ("name", "colors") if k in raw})
        return Theme(id=raw["id"], name=body.name, colors=body.colors, background=_background(raw))
    except (ValidationError, KeyError, TypeError, AttributeError):
        return None


def _background(raw: dict[str, Any]) -> Background | None:
    # A bad background drops alone: the next write must not take the whole theme with it.
    try:
        return Background.model_validate(raw["background"]) if raw.get("background") else None
    except ValidationError:
        return None


def parse(raw: Any) -> list[Theme]:
    """The stored list; one bad entry (an older shape, a hand edit) drops alone."""
    out: list[Theme] = []
    for item in cast(list[Any], raw) if isinstance(raw, list) else []:
        theme = _theme(item)
        if theme is not None and all(t.id != theme.id for t in out):
            out.append(theme)
    return out[:MAX_THEMES]


def dump(themes: list[Theme]) -> list[dict[str, Any]]:
    return [t.model_dump(exclude_none=True) for t in themes]


class TooManyThemes(Exception):
    pass


class NoSuchTheme(Exception):
    pass


class KeyValueStore(Protocol):
    async def get(self, ctx: SessionContext, key: str, default: Any = None) -> Any: ...

    async def upsert(self, ctx: SessionContext, key: str, value: Any) -> None: ...


class ThemeStore:
    def __init__(self, settings: Callable[[], KeyValueStore]) -> None:
        # Read through a getter: tests (and app start-up) swap the settings store in place.
        self._settings = settings
        self._lock = asyncio.Lock()

    async def themes(self, ctx: SessionContext) -> list[Theme]:
        return parse(await self._settings().get(ctx, THEMES_KEY, []))

    async def _save(self, ctx: SessionContext, themes: list[Theme]) -> None:
        await self._settings().upsert(ctx, THEMES_KEY, dump(themes))

    async def put(self, ctx: SessionContext, theme_id: str, body: ThemeBody) -> list[Theme]:
        """Add or replace one theme's name, colors and background settings. A theme already
        stored keeps its pictures; a new one (a copy) starts with none of its own."""
        async with self._lock:
            themes = await self.themes(ctx)
            at = next((i for i, t in enumerate(themes) if t.id == theme_id), None)
            old = themes[at] if at is not None else None
            background = None
            if body.background is not None:
                kept = old.background if old and old.background else Background()
                background = Background(
                    **body.background.model_dump(), images=kept.images, next=kept.next
                )
            elif old and old.background and old.background.images:
                # A phone that never knew of a background must not drop a set it can't see.
                background = old.background
            theme = Theme(id=theme_id, name=body.name, colors=body.colors, background=background)
            if at is not None:
                themes[at] = theme
            elif len(themes) >= MAX_THEMES:
                raise TooManyThemes
            else:
                themes.append(theme)
            await self._save(ctx, themes)
            return themes

    async def delete(self, ctx: SessionContext, theme_id: str) -> tuple[list[Theme], list[str]]:
        """Remove one theme; returns the list and the pictures it held (to clean up)."""
        async with self._lock:
            themes = await self.themes(ctx)
            gone = [t for t in themes if t.id == theme_id]
            kept = [t for t in themes if t.id != theme_id]
            await self._save(ctx, kept)
            await self._drop_theme_picks(ctx, theme_id)
            held = gone[0].background.images if gone and gone[0].background else []
            return kept, list(held)

    async def _drop_theme_picks(self, ctx: SessionContext, theme_id: str) -> None:
        # Held under the caller's lock. A chat's pick under a theme that lost its pictures
        # would otherwise keep them from ever being cleaned up.
        picks = await self.picks(ctx)
        kept = {k: v for k, v in picks.items() if not k.startswith(f"{theme_id}/")}
        if len(kept) != len(picks):
            await self._save_picks(ctx, kept)
        state = await self._views(ctx)
        if state.drop_theme(theme_id):
            await self._save_views(ctx, state)

    async def clear_background(self, ctx: SessionContext, theme_id: str) -> list[str]:
        """Take the theme's background away, settings and pictures; returns the pictures."""
        async with self._lock:
            themes = await self.themes(ctx)
            theme = next((t for t in themes if t.id == theme_id), None)
            if theme is None or theme.background is None:
                return []
            held = list(theme.background.images)
            theme.background = None
            await self._save(ctx, themes)
            await self._drop_theme_picks(ctx, theme_id)
            return held

    async def change_pictures(
        self,
        ctx: SessionContext,
        theme_id: str,
        change: Callable[[list[str]], list[str]],
        *,
        create: bool = True,
    ) -> tuple[list[Theme], list[str]]:
        """Apply `change` to one theme's set of pictures. Returns the list and the pictures
        that left the set. A theme gone meanwhile raises NoSuchTheme; so does one whose
        background was removed, unless `create` (a photo starts one): a set still being made
        must not bring back a background the owner just took away."""
        async with self._lock:
            themes = await self.themes(ctx)
            theme = next((t for t in themes if t.id == theme_id), None)
            if theme is None or (theme.background is None and not create):
                raise NoSuchTheme
            bg = theme.background or Background()
            before = list(bg.images)
            after = change(before)[-MAX_PICTURES:]
            theme.background = bg.model_copy(update={"images": after, "next": bg.next})
            await self._save(ctx, themes)
            return themes, [i for i in before if i not in after]

    async def pick(
        self, ctx: SessionContext, theme_id: str, session_id: str, view: str | None = None
    ) -> str | None:
        """The picture a conversation wears: the one it already has, or else the one its view
        shows a chat not saved yet (`stand_in`), so a first message never changes it. Without
        a view (an older phone), the theme's next. None when the theme has no pictures."""
        key = f"{theme_id}/{session_id}"
        async with self._lock:
            picks = await self.picks(ctx)
            if key in picks:
                return picks[key]
            themes = await self.themes(ctx)
            theme = next((t for t in themes if t.id == theme_id), None)
            if theme is None or theme.background is None or not theme.background.images:
                return None
            bg = theme.background
            if view:
                state = await self._views(ctx)
                image = state.stand_in(theme_id, view, bg.images)
                state.given(theme_id, view, image, bg.images)
                await self._save_views(ctx, state)
            else:
                image = bg.images[bg.next % len(bg.images)]
                after = _choose(bg.images, {image}, [])
                theme.background = bg.model_copy(update={"next": bg.images.index(after)})
                await self._save(ctx, themes)
            picks[key] = image
            await self._save_picks(ctx, picks)
            return image

    async def stand_in(self, ctx: SessionContext, theme_id: str, view: str) -> str | None:
        """The picture a chat not saved yet shows on `view`, and will get when its first
        message saves it: drawn at random, off the view's last three. None when the theme has
        no pictures."""
        async with self._lock:
            themes = await self.themes(ctx)
            theme = next((t for t in themes if t.id == theme_id), None)
            if theme is None or theme.background is None or not theme.background.images:
                return None
            state = await self._views(ctx)
            image = state.stand_in(theme_id, view, theme.background.images)
            await self._save_views(ctx, state)
            return image

    async def shuffle(
        self,
        ctx: SessionContext,
        theme_id: str,
        session_id: str | None,
        showing: str | None = None,
        view: str | None = None,
    ) -> str | None:
        """A new picture at random from the set, never the one showing, nor one of the view's
        last three while the set has others (long-press on the chat's background). A saved
        chat keeps it as its own; a chat not saved yet takes it as its view's stand-in (or,
        from an older phone, the set's next), so its first message keeps it. None when the
        theme has no pictures."""
        async with self._lock:
            themes = await self.themes(ctx)
            theme = next((t for t in themes if t.id == theme_id), None)
            if theme is None or theme.background is None or not theme.background.images:
                return None
            bg = theme.background
            picks = await self.picks(ctx)
            state = await self._views(ctx)
            key = f"{theme_id}/{session_id}" if session_id else None
            if key:
                held = picks.get(key)
            elif view:
                held = state.stand_in(theme_id, view, bg.images)
            else:
                held = bg.images[bg.next % len(bg.images)]
            # Nor what the phone shows, which may not be the box's yet (a first pick still in
            # flight, or another phone's shuffle), while the set has a third to give.
            avoid = {i for i in (held, showing) if i}
            if not [i for i in bg.images if i not in avoid]:
                avoid = {held} if held else set()
            image = _choose(bg.images, avoid, state.lately(theme_id, view, bg.images))
            if key:
                if view:
                    state.given(theme_id, view, image, bg.images)
                    await self._save_views(ctx, state)
                picks.pop(key, None)
                picks[key] = image
                await self._save_picks(ctx, picks)
            elif view:
                # Noted as given when the first message picks it, not now, or the view's
                # three would count it twice.
                state.nexts[f"{theme_id}/{view}"] = image
                await self._save_views(ctx, state)
            else:
                theme.background = bg.model_copy(update={"next": bg.images.index(image)})
                await self._save(ctx, themes)
            return image

    async def _views(self, ctx: SessionContext) -> _Views:
        raw = await self._settings().get(ctx, RECENT_KEY, {})
        return _Views.parse(raw)

    async def _save_views(self, ctx: SessionContext, state: _Views) -> None:
        # Held under the caller's lock.
        await self._settings().upsert(ctx, RECENT_KEY, state.dump())

    async def drop_picks(self, ctx: SessionContext, image_id: str) -> None:
        """Take a picture off every conversation wearing it; each gets the set's next."""
        async with self._lock:
            picks = await self.picks(ctx)
            kept = {k: v for k, v in picks.items() if v != image_id}
            if len(kept) != len(picks):
                await self._save_picks(ctx, kept)

    async def _save_picks(self, ctx: SessionContext, picks: dict[str, str]) -> None:
        pairs = [[k, v] for k, v in picks.items()][-PICKS_MAX:]
        await self._settings().upsert(ctx, PICKS_KEY, pairs)

    async def picks(self, ctx: SessionContext) -> dict[str, str]:
        """{"<theme id>/<session id>": image id}, oldest first."""
        raw = await self._settings().get(ctx, PICKS_KEY, [])
        out: dict[str, str] = {}
        for pair in cast(list[Any], raw) if isinstance(raw, list) else []:
            if isinstance(pair, list) and len(cast(list[Any], pair)) == 2:
                k, v = cast(list[Any], pair)
                if isinstance(k, str) and isinstance(v, str):
                    out[k] = v
        return out

    async def in_use(self, ctx: SessionContext) -> set[str]:
        """Every picture a theme's set or a conversation still holds: never deleted."""
        used = set((await self.picks(ctx)).values())
        for t in await self.themes(ctx):
            if t.background:
                used.update(t.background.images)
        return used


def _choose(images: list[str], avoid: set[str], lately: list[str]) -> str:
    """A picture at random from `images`, never one in `avoid`, and none of the view's last
    RECENT_KEPT while the set has others; a small set lets the oldest of those back first."""
    pool = [i for i in images if i not in avoid] or images
    for kept in range(min(RECENT_KEPT, len(lately)), -1, -1):
        fresh = [i for i in pool if i not in lately[:kept]]
        if fresh:
            return random.choice(fresh)  # noqa: S311 - a picture, not a secret
    return random.choice(pool)  # noqa: S311


class _Views:
    """Each theme+view's last pictures (newest first) and its stand-in for a chat not saved
    yet, as one settings value: {"last": {key: [ids]}, "next": {key: id}}."""

    def __init__(self, last: dict[str, list[str]], nexts: dict[str, str]) -> None:
        self.last = last
        self.nexts = nexts

    @classmethod
    def parse(cls, raw: object) -> _Views:
        last: dict[str, list[str]] = {}
        nexts: dict[str, str] = {}
        if isinstance(raw, dict):
            body = cast(dict[str, Any], raw)
            for k, v in cast(dict[Any, Any], body.get("last") or {}).items():
                if isinstance(k, str) and isinstance(v, list):
                    last[k] = [i for i in cast(list[Any], v) if isinstance(i, str)][:RECENT_KEPT]
            for k, v in cast(dict[Any, Any], body.get("next") or {}).items():
                if isinstance(k, str) and isinstance(v, str):
                    nexts[k] = v
        return cls(last, nexts)

    def dump(self) -> dict[str, Any]:
        return {"last": self.last, "next": self.nexts}

    def lately(self, theme_id: str, view: str | None, images: list[str]) -> list[str]:
        # A picture since taken out of the set holds none of the three places.
        if not view:
            return []
        return [i for i in self.last.get(f"{theme_id}/{view}", []) if i in images]

    def stand_in(self, theme_id: str, view: str, images: list[str]) -> str:
        key = f"{theme_id}/{view}"
        held = self.nexts.get(key)
        if held not in images:
            held = _choose(images, set(), self.lately(theme_id, view, images))
            self.nexts[key] = held
        return held

    def given(self, theme_id: str, view: str, image: str, images: list[str]) -> None:
        """`image` went to a chat on `view`: it joins the three, and a stand-in it now
        clashes with is drawn again."""
        key = f"{theme_id}/{view}"
        self.last[key] = [image, *(i for i in self.lately(theme_id, view, images) if i != image)][
            :RECENT_KEPT
        ]
        if self.nexts.get(key) in self.last[key] or self.nexts.get(key) not in images:
            self.nexts[key] = _choose(images, set(), self.last[key])

    def drop_theme(self, theme_id: str) -> bool:
        keep = {k: v for k, v in self.last.items() if not k.startswith(f"{theme_id}/")}
        nexts = {k: v for k, v in self.nexts.items() if not k.startswith(f"{theme_id}/")}
        changed = len(keep) != len(self.last) or len(nexts) != len(self.nexts)
        self.last, self.nexts = keep, nexts
        return changed
