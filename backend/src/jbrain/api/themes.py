"""The owner's own themes (Device settings → Theme; DESIGN.md "Theming").

A theme is twelve colors; the app derives every tint, scrim and light-theme word color from
them, so the server stores and checks only the twelve. The list rides one app.settings key
(owner-only RLS) so a theme made on one phone shows on the others. The built-in themes live
in the frontend and are never stored. Which theme a phone wears stays on that phone.

PUT replaces the whole list: the phone holds the list it edited, and a partial patch would
need per-theme merge rules for no gain at this size.
"""

from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    field_validator,
)

from jbrain.api.deps import PrincipalDep, owner_only
from jbrain.api.notes import ctx_for
from jbrain.api.settings import SettingsStoreDep
from jbrain.settings_store import THEMES_KEY

router = APIRouter(dependencies=[Depends(owner_only)])

# Mirrors COLOR_KEYS in frontend/src/theme.ts; the CSS token each one sets is `--<key>`.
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

Hex = Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")]


class Theme(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # "mine-" keeps an own theme's id from ever shadowing a built-in one.
    id: str = Field(pattern=r"^mine-[a-z0-9]{1,24}$")
    name: str = Field(min_length=1, max_length=40)
    colors: dict[str, Hex]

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


class Themes(BaseModel):
    model_config = ConfigDict(extra="forbid")

    themes: list[Theme] = Field(max_length=MAX_THEMES)

    @field_validator("themes")
    @classmethod
    def _unique(cls, v: list[Theme]) -> list[Theme]:
        if len({t.id for t in v}) != len(v):
            raise ValueError("theme ids must be unique")
        return v


def _stored(raw: Any) -> list[Theme]:
    # One bad entry (an older shape, a hand edit) drops alone rather than hiding every theme.
    out: list[Theme] = []
    for item in cast(list[Any], raw) if isinstance(raw, list) else []:
        try:
            theme = Theme.model_validate(item)
        except ValidationError:
            continue
        if all(t.id != theme.id for t in out):
            out.append(theme)
    return out[:MAX_THEMES]


@router.get("/themes")
async def read_themes(principal: PrincipalDep, store: SettingsStoreDep) -> Themes:
    return Themes(themes=_stored(await store.get(ctx_for(principal), THEMES_KEY, [])))


@router.put("/themes")
async def write_themes(body: Themes, principal: PrincipalDep, store: SettingsStoreDep) -> Themes:
    await store.upsert(ctx_for(principal), THEMES_KEY, [t.model_dump() for t in body.themes])
    return body
