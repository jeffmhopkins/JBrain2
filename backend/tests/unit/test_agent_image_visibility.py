"""The agents' image reader is blind to the owner's launcher-only renders (the NSFW klein):
no tool can show, edit, analyze or compose one, whatever id it is handed. The owner's own
reader still sees every row, and the owner's NSFW edit takes only what the box generated."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from jbrain.api import images_render
from jbrain.image_gen import catalog
from jbrain.models.images import GeneratedImage, GeneratedImageRepo

_NSFW = "flux2-klein-9b-nsfw"
_NSFW_EDIT = "flux2-klein-9b-nsfw-edit"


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


def test_the_nsfw_models_are_the_only_launcher_only_ones() -> None:
    assert catalog.launcher_only_ids() == frozenset({_NSFW, _NSFW_EDIT})


@pytest.mark.parametrize("model", [_NSFW, "flux2-klein-9b"])
async def test_the_agent_reader_hides_launcher_only_rows_by_id_and_prefix(model: str) -> None:
    row = _row(model)
    agent = GeneratedImageRepo(hidden_models=catalog.launcher_only_ids())
    owner = GeneratedImageRepo()
    session: Any = _Session([row])
    hidden = model == _NSFW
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
        raise AssertionError("an NSFW edit never stores an upload")


def _owner_route(monkeypatch: pytest.MonkeyPatch, row: GeneratedImage | None = None) -> None:
    class _Repo:
        async def get(self, _session: object, _id: str) -> GeneratedImage | None:
            return row

    monkeypatch.setattr(images_render, "_repo", lambda _r: _Repo())
    monkeypatch.setattr(images_render, "_blobs", lambda _r: _Blobs())
    monkeypatch.setattr(images_render, "_maker", lambda _r: None)
    monkeypatch.setattr(images_render, "ctx_for", lambda _o: None)
    monkeypatch.setattr(images_render, "scoped_session", _Scoped)


# (the source row, whether the edit is NSFW, whether it may be the source)
_SOURCES = [
    (_row("flux2-klein-9b"), True, True),
    (_row("flux2-klein-4b"), True, True),
    (_row(_NSFW), True, True),
    (_row(_NSFW_EDIT, "edit"), True, True),
    # A plain edit may have started from an uploaded photo.
    (_row("flux2-klein-9b-edit", "edit"), True, False),
    # A row that names no text-to-image model is not trusted on a missing provenance alone.
    (_row("some-future-writer"), True, False),
    # A video frame or a fetched web image.
    (_row("flux2-klein-4b", provenance="video_frame"), True, False),
    (_row(_NSFW), False, False),
    (_row(_NSFW_EDIT, "edit"), False, False),
    (_row("flux2-klein-9b-edit", "edit"), False, True),
]


@pytest.mark.parametrize(("row", "nsfw", "allowed"), _SOURCES)
async def test_an_nsfw_edit_starts_only_from_what_the_box_generated(
    monkeypatch: pytest.MonkeyPatch, row: GeneratedImage, nsfw: bool, allowed: bool
) -> None:
    """A photo of a real person never reaches the LoRA, by upload or by an edit's chain; and
    an NSFW render is edited only with NSFW on."""
    _owner_route(monkeypatch, row)
    call = images_render._source_by_id(object(), object(), str(row.id), nsfw=nsfw)  # type: ignore[arg-type]
    if allowed:
        assert await call == (b"png", "s")
        return
    with pytest.raises(HTTPException) as exc:
        await call
    assert exc.value.status_code == 400 and "NSFW" in str(exc.value.detail)


class _Upload:
    filename = "photo.png"

    async def read(self) -> bytes:
        raise AssertionError("an NSFW edit never reads an upload")


@pytest.mark.parametrize("shape", ["source", "reference"])
async def test_an_nsfw_edit_refuses_an_upload_before_reading_it(
    monkeypatch: pytest.MonkeyPatch, shape: str
) -> None:
    _owner_route(monkeypatch, _row("flux2-klein-9b"))
    spec: dict[str, Any] = {"prompt": "x", "model": _NSFW_EDIT}
    if shape == "reference":
        spec["source_image_id"] = str(uuid.uuid4())
    kwargs: dict[str, Any] = {
        "source": _Upload() if shape == "source" else None,
        "references": [_Upload()] if shape == "reference" else None,
    }
    import json

    with pytest.raises(HTTPException) as exc:
        await images_render.edit_image(object(), object(), json.dumps(spec), **kwargs)  # type: ignore[arg-type]
    assert exc.value.status_code == 400 and "no uploads" in str(exc.value.detail)


def test_main_hands_the_agents_only_the_hidden_reader() -> None:
    """The owner's unfiltered repo reaches the render service alone; every agent tool builder
    takes `agent_image_repo`. A builder wired back to the owner's repo would show agents the
    NSFW renders, so this pins the wiring."""
    import inspect

    from jbrain import main

    src = inspect.getsource(main)
    assert src.count("app.state.generated_image_repo") == 2  # its creation + the render service
    assert "app.state.agent_image_repo = GeneratedImageRepo(" in src
