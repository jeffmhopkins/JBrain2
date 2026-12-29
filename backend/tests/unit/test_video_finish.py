"""The api's half of a page's finish (jbrain.video.finish): check_video and make_video refuse
a `data-finish` the renderer would, and every recipe takes one as its `finish` param. The
sidecar's half, and the contract between them, is tests/unit/test_videorender_finish.py."""

from __future__ import annotations

import json

import pytest

from jbrain.video import finish, page_root, recipes, render
from jbrain.video.render import VideoProjectError
from tests.unit.test_video_project import MemBlobs
from tests.unit.test_video_recipes import _manifest, _track


def test_a_good_finish_passes() -> None:
    finish.check({"grade": "teal-orange", "grain": 0.3, "vignette": 0.4})
    finish.check({"grade": {"preset": "vintage", "lift": [0, 0.02, 0.05], "contrast": 1.1}})
    finish.check({"grade": None, "grain": 7})  # out of range is the sidecar's to clamp
    finish.check({"grade": {"preset": "warm", "strength": 0.4}, "vignette": 0.2})


@pytest.mark.parametrize(
    ("look", "says"),
    [
        ({"grade": "sepia"}, "preset 'sepia' is unknown; the presets are neutral, warm"),
        ({"bloom": 1}, "does not take bloom; it takes grade, grain, vignette"),
        ({"grade": {"hue": 1}}, "does not take hue"),
        ({"grade": {"gain": [1, 1]}}, "one number or three"),
        ({"grade": {"warmth": [1, 1, 1]}}, "warmth must be a number"),
        ({"grade": {"preset": "warm", "strength": [1]}}, "grade strength must be a number"),
        ({"grade": {"glow": 1}}, "it takes preset, strength, contrast"),
        ({"grain": "0.3"}, "grain must be a number"),
        ({"grain": 10**400}, "grain must be a number"),
        ({"vignette": float("inf")}, "vignette must be a number"),
        ("warm", "must be a JSON object"),
    ],
)
def test_a_bad_finish_says_what_to_write(look: object, says: str) -> None:
    with pytest.raises(finish.FinishError, match=says):
        finish.check(look)


async def test_check_video_refuses_a_page_whose_finish_the_renderer_would() -> None:
    page = "<div data-composition-id='m' data-duration='5' data-finish='{\"grade\":\"sepia\"}'>"
    with pytest.raises(VideoProjectError, match="preset 'sepia' is unknown"):
        await render.check_project(page, None, MemBlobs())
    with pytest.raises(VideoProjectError, match="data-finish is not JSON"):
        await render.check_project(page.replace('"sepia"}', ""), None, MemBlobs())
    await render.check_project(page.replace("sepia", "warm"), None, MemBlobs())


def test_the_attribute_survives_quotes_in_its_json() -> None:
    attr = finish.attribute({"grade": "warm"})
    assert attr == ' data-finish=\'{"grade":"warm"}\''
    with pytest.raises(finish.FinishError):
        finish.attribute({"grade": "it's"})


@pytest.mark.parametrize("recipe", recipes.RECIPES)
def test_every_recipe_takes_a_finish_on_its_root(recipe: str) -> None:
    params: dict[str, object] = {
        "title_card": {"title": "Hi"},
        "lyrics": {"lines": ["one", "two"]},
        "chart_story": {"steps": [{"title": "A", "labels": ["x"], "values": [1]}]},
    }.get(recipe, {})
    look = {"grade": "warm", "grain": 0.2, "vignette": 0.3}
    assets = _manifest(track=_track(), narration=2 if recipe == "puppet" else 0)
    page = recipes.build_recipe(
        recipe, {**params, "finish": look}, assets, width=1920, height=1080
    ).html
    root = page_root.find_root(page)
    assert root is not None and json.loads(root.attrs["data-finish"]) == look
    finish.check_page(page)
    # The packed page carries it double-quoted, as the sidecar reads it.
    assert 'data-finish="{&quot;grade&quot;:&quot;warm&quot;' in page_root.canonical_root(page)
    plain = recipes.build_recipe(recipe, params, assets, width=1920, height=1080).html
    assert "data-finish" not in plain


@pytest.mark.parametrize(
    ("look", "says"),
    [("warm", "finish must be an object"), ({"grade": "sepia"}, "preset 'sepia' is unknown")],
)
def test_a_recipe_refuses_a_bad_finish(look: object, says: str) -> None:
    with pytest.raises(recipes.RecipeError, match=says):
        recipes.build_recipe(
            "title_card", {"title": "Hi", "finish": look}, None, width=1920, height=1080
        )


def test_a_finish_nested_past_the_parser_is_refused_not_crashed() -> None:
    deep = "[" * 100_000 + "]" * 100_000
    page = f"<div data-composition-id='v' data-finish='{deep}'></div>"
    with pytest.raises(finish.FinishError, match="not JSON"):
        finish.check_page(page)
