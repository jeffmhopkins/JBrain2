"""The agents' image reader is blind to the owner's launcher-only renders (the NSFW klein):
no tool can show, edit, analyze or compose one, whatever id it is handed. The owner's own
reader still sees every row."""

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


def _row(model: str) -> GeneratedImage:
    return GeneratedImage(id=uuid.uuid4(), blob_sha256="s", model=model, kind="generate")


def test_the_nsfw_model_is_the_only_launcher_only_one() -> None:
    assert catalog.launcher_only_ids() == frozenset({_NSFW})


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


async def test_an_nsfw_render_is_refused_as_an_edit_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Its own renders with a face as a reference would undo having no NSFW edit graph."""
    row = _row(_NSFW)

    class _Repo:
        async def get(self, _session: object, _id: str) -> GeneratedImage:
            return row

    class _Scoped:
        def __init__(self, *_: object) -> None: ...

        async def __aenter__(self) -> object:
            return object()

        async def __aexit__(self, *_: object) -> None:
            return None

    monkeypatch.setattr(images_render, "_repo", lambda _r: _Repo())
    monkeypatch.setattr(images_render, "_maker", lambda _r: None)
    monkeypatch.setattr(images_render, "ctx_for", lambda _o: None)
    monkeypatch.setattr(images_render, "scoped_session", _Scoped)
    with pytest.raises(HTTPException) as exc:
        await images_render._source_by_id(object(), object(), str(row.id))  # type: ignore[arg-type]
    assert exc.value.status_code == 400 and "NSFW" in str(exc.value.detail)


def test_main_hands_the_agents_only_the_hidden_reader() -> None:
    """The owner's unfiltered repo reaches the render service alone; every agent tool builder
    takes `agent_image_repo`. A builder wired back to the owner's repo would show agents the
    NSFW renders, so this pins the wiring."""
    import inspect

    from jbrain import main

    src = inspect.getsource(main)
    assert src.count("app.state.generated_image_repo") == 2  # its creation + the render service
    assert "app.state.agent_image_repo = GeneratedImageRepo(" in src
