"""The agents' image reader is blind to the retired NSFW klein's renders: no tool can show,
edit, analyze or compose one, whatever id it is handed. The owner's own reader still sees every
row, and no edit takes one as its source, so its content can't reach a row an agent sees."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from jbrain.api import images_render
from jbrain.image_gen import catalog
from jbrain.image_gen.render import EDIT_MODELS, GEN_MODELS
from jbrain.models.images import GeneratedImage, GeneratedImageRepo

_NSFW = "flux2-klein-9b-nsfw"
_NSFW_EDIT = "flux2-klein-9b-nsfw-edit"
RETIRED = frozenset({_NSFW, _NSFW_EDIT})


class _Result:
    def __init__(self, rows: list[GeneratedImage]) -> None:
        self._rows = rows

    def scalar_one_or_none(self) -> GeneratedImage | None:
        return self._rows[0] if self._rows else None

    def scalars(self) -> Any:
        return SimpleNamespace(all=lambda: self._rows)


class _Session:
    def __init__(self, rows: list[GeneratedImage]) -> None:
        self.rows = rows

    async def execute(self, _stmt: object) -> _Result:
        return _Result(self.rows)


def _row(model: str, kind: str = "generate", provenance: str | None = None) -> GeneratedImage:
    return GeneratedImage(
        id=uuid.uuid4(), blob_sha256="s", model=model, kind=kind, provenance=provenance
    )


def test_the_nsfw_models_are_retired_but_still_hidden() -> None:
    assert catalog.RETIRED_HIDDEN_IDS == RETIRED
    assert all(catalog.get(m) is None for m in catalog.RETIRED_HIDDEN_IDS)


@pytest.mark.parametrize("model", [_NSFW, _NSFW_EDIT, "flux2-klein-9b"])
async def test_the_agent_reader_hides_retired_rows_by_id_and_prefix(model: str) -> None:
    row = _row(model)
    agent = GeneratedImageRepo(hidden_models=catalog.RETIRED_HIDDEN_IDS)
    owner = GeneratedImageRepo()
    session: Any = _Session([row])
    hidden = model != "flux2-klein-9b"
    assert (await agent.get(session, str(row.id)) is None) is hidden
    assert (await agent.get_by_prefix(session, str(row.id)[:8]) is None) is hidden
    assert await owner.get(session, str(row.id)) is row


class _Scoped:
    def __init__(self, *_: object) -> None: ...

    async def __aenter__(self) -> object:
        return object()

    async def __aexit__(self, *_: object) -> None:
        return None


class _Blobs:
    async def get(self, _sha: str) -> bytes:
        return b"png"

    async def put(self, _data: bytes) -> str:
        raise AssertionError("a by-id source never stores an upload")


def _owner_route(monkeypatch: pytest.MonkeyPatch, row: GeneratedImage | None = None) -> None:
    class _Repo:
        async def get(self, _session: object, _id: str) -> GeneratedImage | None:
            return row

    monkeypatch.setattr(images_render, "_repo", lambda _r: _Repo())
    monkeypatch.setattr(images_render, "_blobs", lambda _r: _Blobs())
    monkeypatch.setattr(images_render, "_maker", lambda _r: None)
    monkeypatch.setattr(images_render, "ctx_for", lambda _o: None)
    monkeypatch.setattr(images_render, "scoped_session", _Scoped)


# (the source row, whether it may be the source)
_SOURCES = [
    (_row("flux2-klein-9b"), True),
    (_row("flux2-klein-4b"), True),
    (_row("flux2-klein-9b-edit", "edit"), True),
    (_row("flux2-klein-4b", provenance="video_frame"), True),
    (_row(_NSFW), False),
    (_row(_NSFW_EDIT, "edit"), False),
]


@pytest.mark.parametrize(("row", "allowed"), _SOURCES)
async def test_a_retired_nsfw_render_is_never_an_edit_source(
    monkeypatch: pytest.MonkeyPatch, row: GeneratedImage, allowed: bool
) -> None:
    """The owner still sees the old renders, but an edit of one would store its content under a
    plain model id the agents' reader shows."""
    _owner_route(monkeypatch, row)
    call = images_render._source_by_id(object(), object(), str(row.id))  # type: ignore[arg-type]
    if allowed:
        assert await call == (b"png", "s")
        return
    with pytest.raises(HTTPException) as exc:
        await call
    assert exc.value.status_code == 400 and "retired" in str(exc.value.detail)


def test_a_retired_model_id_names_no_graph() -> None:
    """With its catalog entry gone, a retired id is an unknown model to every route (the render
    service's allow-lists refuse it before any lookup), never the plain 9B."""
    assert not RETIRED & (GEN_MODELS | EDIT_MODELS)
    assert not RETIRED & {m.id for m in catalog.CATALOG}


def test_main_hands_the_agents_only_the_hidden_reader() -> None:
    """The owner's unfiltered repo reaches the render service alone; every agent tool builder
    takes `agent_image_repo`. A builder wired back to the owner's repo would show agents the
    retired NSFW renders, so this pins the wiring."""
    import inspect

    from jbrain import main

    src = inspect.getsource(main)
    # Its creation, the render service, and the theme pictures' rows (the owner's own chat
    # backgrounds, theme_backgrounds.py), which no agent reaches.
    assert src.count("app.state.generated_image_repo") == 3
    assert "SqlPictureRows(app.state.blob_store, app.state.generated_image_repo" in src
    assert "app.state.agent_image_repo = GeneratedImageRepo(" in src


def test_no_agent_module_builds_an_unfiltered_image_reader() -> None:
    """An agent tool that made its own bare `GeneratedImageRepo()` (the artifact finders once
    did) would resolve a retired NSFW render by id; every one must hide them."""
    from pathlib import Path

    import jbrain.agent

    root = Path(jbrain.agent.__file__).parent
    bare = [p.name for p in root.rglob("*.py") if "GeneratedImageRepo()" in p.read_text()]
    assert bare == []
