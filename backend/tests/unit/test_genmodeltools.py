"""jerv's `generation_models` report (jbrain.agent.genmodeltools): names the box's real image
and music models with the settings the driver renders them at, so prompt research targets them."""

from __future__ import annotations

import dataclasses
from typing import Any, cast

import pytest

from jbrain.agent.genmodeltools import NOTES, build_generation_model_handlers, report
from jbrain.agent.loop import ToolContext
from jbrain.image_gen import catalog
from jbrain.image_gen.render import ImageRenderService


class _Render:
    def __init__(self, installed: set[str]) -> None:
        self._installed = installed

    def installed(self, model_id: str) -> bool:
        return model_id in self._installed


def _report(installed: set[str]) -> str:
    return report(cast(ImageRenderService, _Render(installed)))


def test_every_catalog_model_has_prompting_notes() -> None:
    # A probe-only model (YuE2) has its notes ready for the day it is offered.
    assert set(NOTES) == {m.id for m in catalog.CATALOG if not m.launcher_only}


def test_a_launcher_only_model_is_never_named_to_jerv() -> None:
    text = _report({m.id for m in catalog.CATALOG})
    assert "nsfw" not in text.lower()


def test_a_probe_only_model_is_never_named_to_jerv(monkeypatch: pytest.MonkeyPatch) -> None:
    """A model renders only through the debug probe until the box has measured it (YuE2 was,
    before Y1)."""
    monkeypatch.setattr(
        catalog,
        "CATALOG",
        tuple(
            dataclasses.replace(m, probe_only=True) if m.id == "yue2-3b" else m
            for m in catalog.CATALOG
        ),
    )
    assert catalog.probe_only_ids() == frozenset({"yue2-3b"})
    text = _report({m.id for m in catalog.CATALOG})
    assert "yue2-3b" not in text


def test_yue2_is_named_to_jerv_once_offered() -> None:
    text = _report({m.id for m in catalog.CATALOG})
    assert "(id yue2-3b; installed)" in text and "model=yue2." in text


def test_report_names_each_model_with_its_rendered_settings() -> None:
    text = _report({m.id for m in catalog.CATALOG})
    for m in catalog.CATALOG:
        if not m.launcher_only and not m.probe_only:
            assert f"{m.label} (id {m.id}; installed)" in text
    # From the workflow templates, not hand-kept: klein's guider and ACE's sampler and planner.
    assert "4 steps, CFG 1, euler sampler" in text
    music = "8 steps, CFG 1, euler sampler, simple scheduler, planner CFG 2, temperature 0.85"
    assert music in text
    assert "model=xl." in text
    assert "model=standard (the default)." in text
    assert "FLUX.2 klein prompt guide" in text
    assert "NOT installed" not in text


def test_report_flags_a_model_missing_from_the_box() -> None:
    text = _report({"flux2-klein-4b", "flux2-klein-4b-edit", "ace-step-1.5-turbo"})
    assert "(id ace-step-1.5-xl-turbo; NOT installed on this box)" in text


def test_report_is_stable_across_calls() -> None:
    assert _report({"flux2-klein-4b"}) == _report({"flux2-klein-4b"})


async def test_handler_returns_the_report() -> None:
    render = cast(ImageRenderService, _Render({"flux2-klein-4b"}))
    handler = build_generation_model_handlers(render)["generation_models"]
    out: Any = await handler({}, cast(ToolContext, None))
    assert out == report(render)
    assert out.result_brief == "FLUX.2 klein, ACE-Step 1.5, YuE2"


def test_music_arguments_match_the_tool() -> None:
    from jbrain.agent import genmodeltools, musicmaketools

    named = {k: v.split(" ")[0] for k, v in genmodeltools._MUSIC_ARG.items()}
    assert named == {v: k for k, v in musicmaketools._MODELS.items()}


def test_image_arguments_match_the_tool() -> None:
    """Each image model's `model=` is what imagemaketools._model maps back to it."""
    from jbrain.agent import genmodeltools, imagemaketools
    from jbrain.image_gen.render import EDIT_HD_MODEL, GEN_HD_MODEL

    for model_id, arg in genmodeltools._IMAGE_ARG.items():
        hd = EDIT_HD_MODEL if model_id.endswith("-edit") else GEN_HD_MODEL
        assert imagemaketools._model({"model": arg.split(" ")[0]}, hd) == (
            None if arg.startswith("standard") else model_id
        )
    images = {
        m.id for m in catalog.CATALOG if m.kind in ("generate", "edit") and not m.launcher_only
    }
    assert set(genmodeltools._IMAGE_ARG) == images
