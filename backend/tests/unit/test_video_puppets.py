"""`jbrain.video.puppets`: the rig fence, two puppets on one page, and the corner presenter."""

from __future__ import annotations

import asyncio
import io
import json
import re
import wave
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast

import pytest

from jbrain.video import puppets as pp
from jbrain.video.recipes import RecipeError, build_recipe

RIG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
    '<defs><linearGradient id="shade"><stop offset="0" stop-color="#fff"/></linearGradient>'
    "</defs>"
    '<g id="body"><rect width="10" height="10" fill="url(#shade)"/></g>'
    '<g id="head"><circle id="eye-l" cx="30" cy="30" r="5"/>'
    '<circle id="eye-r" cx="70" cy="30" r="5"/>'
    '<rect id="mouth" x="40" y="60" width="20" height="10" fill="none"/></g></svg>'
)


def _rig(extra: str = "", *, head: str = "") -> str:
    return RIG.replace('<g id="head">', f'<g id="head">{head}').replace("</svg>", f"{extra}</svg>")


# --- the fence ----------------------------------------------------------------------------


def test_the_locked_pair_pass_the_fence_with_every_part() -> None:
    names = pp.builtins()
    assert list(names) == ["tom", "scout"]
    for puppet in names.values():
        assert puppet.locked and puppet.mouth["style"] in pp.MOUTH_STYLES
        clean = pp.sanitize_rig(puppet.rig)
        for part in ("head", "mouth", "eye-l", "eye-r", "pupil-l", "brow-r", "body"):
            assert f'id="{part}"' in clean


def test_a_clean_rig_survives_a_second_pass_unchanged() -> None:
    once = pp.sanitize_rig(_rig())
    assert pp.sanitize_rig(once) == once
    assert once.startswith('<svg viewBox="0 0 100 100">')


@pytest.mark.parametrize(
    "evil",
    [
        "<script>alert(1)</script>",
        "<foreignObject><div>hi</div></foreignObject>",
        "<style>body{display:none}</style>",
        '<animate attributeName="href" to="javascript:alert(1)"/>',
        '<set attributeName="fill" to="red"/>',
        '<image href="x.png"/>',
        '<filter id="f"><feImage href="x.png"/><feTurbulence baseFrequency="9"/></filter>',
    ],
)
def test_dangerous_elements_are_dropped(evil: str) -> None:
    clean = pp.sanitize_rig(_rig(evil))
    for word in ("script", "foreignObject", "style", "animate", "<set", "image", "feImage", "Turb"):
        assert word not in clean


def test_event_attributes_classes_and_unknown_attributes_are_dropped() -> None:
    clean = pp.sanitize_rig(_rig('<rect onclick="x()" class="hero" data-x="1" onload="y"/>'))
    assert "onclick" not in clean and "class" not in clean and "data-x" not in clean
    assert "onload" not in clean


def test_inline_style_keeps_only_paint() -> None:
    clean = pp.sanitize_rig(
        _rig('<rect style="fill:red; position:fixed; stroke-width:3; top:0; nonsense"/>')
    )
    assert 'style="fill:red;stroke-width:3"' in clean
    assert "position" not in clean
    assert 'style="' not in pp.sanitize_rig(_rig('<rect style="position:fixed"/>'))


@pytest.mark.parametrize(
    "bad",
    [
        '<rect fill="url(http://evil.example/x.svg#a)"/>',
        '<rect fill="url(#ok) url(evil)"/>',
        '<rect fill="url(#a b)"/>',
        '<rect fill="javascript:alert(1)"/>',
        '<rect style="fill:url(https://evil.example/a)"/>',
        '<rect fill="data:text/html,hi"/>',
        '<rect fill="expression(alert(1))"/>',
        '<rect fill="url(evil"/>',
    ],
)
def test_a_reference_off_the_rig_is_refused(bad: str) -> None:
    with pytest.raises(pp.RigError):
        pp.sanitize_rig(_rig(bad))


def test_use_points_only_at_the_rigs_own_parts() -> None:
    kept = pp.sanitize_rig(
        _rig('<use xmlns:xlink="http://www.w3.org/1999/xlink" xlink:href="#body"/>')
    )
    assert '<use href="#body">' in kept
    for bad in ('<use href="http://evil.example/#x"/>', '<use href="#bad id"/>'):
        with pytest.raises(pp.RigError, match="own parts"):
            pp.sanitize_rig(_rig(bad))
    with pytest.raises(pp.RigError, match="own parts"):
        pp.sanitize_rig(_rig('<rect href="#body"/>'))


@pytest.mark.parametrize(
    ("svg", "why"),
    [
        ('<!DOCTYPE svg [<!ENTITY a "b">]>' + RIG, "declarations"),
        (RIG.replace("<defs>", "<!-- hi --><defs>"), "declarations"),
        (RIG.replace("<defs>", "<?pi x?><defs>"), "declarations"),
        ("<svg", "well-formed"),
        ('<g viewBox="0 0 1 1"/>', "outermost"),
        ("", "empty"),
        (RIG.replace(' viewBox="0 0 100 100"', ""), "viewBox"),
        (RIG.replace('id="mouth"', 'id="lips"'), "missing the part mouth"),
        (RIG.replace('id="eye-l"', 'id="x"').replace('id="eye-r"', 'id="y"'), "parts eye-l"),
        (RIG.replace('<rect id="mouth"', '<circle id="mouth"'), "must be a <rect>"),
        (RIG.replace('id="shade"', 'id="body2"').replace('id="body"', 'id="body2"'), "both"),
        (RIG.replace('id="shade"', 'id="9bad"'), "plain name"),
        (RIG.replace('<svg xmlns="http://www.w3.org/2000/svg"', '<svg xmlns="urn:x"'), "outside"),
    ],
)
def test_broken_rigs_are_refused_with_why(svg: str, why: str) -> None:
    with pytest.raises(pp.RigError, match=why):
        pp.sanitize_rig(svg)


def test_a_face_off_the_head_is_refused() -> None:
    off = RIG.replace('<g id="body">', '<g id="body"><rect id="brow-l" width="1" height="1"/>')
    with pytest.raises(pp.RigError, match="brow-l must sit inside its head"):
        pp.sanitize_rig(off)


def test_an_xml_declaration_is_allowed() -> None:
    assert pp.sanitize_rig('<?xml version="1.0"?>' + RIG).startswith("<svg")


def test_size_count_depth_and_blur_are_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(pp.RigError, match="KB"):
        pp.sanitize_rig(_rig("<rect/>" * (pp.MAX_RIG_BYTES // 7 + 1)))
    monkeypatch.setattr(pp, "MAX_ELEMENTS", 8)
    with pytest.raises(pp.RigError, match="elements"):
        pp.sanitize_rig(_rig("<rect/>" * 5))
    monkeypatch.setattr(pp, "MAX_ELEMENTS", 4000)
    monkeypatch.setattr(pp, "MAX_DEPTH", 3)
    with pytest.raises(pp.RigError, match="nests"):
        pp.sanitize_rig(_rig("<g><g><g><rect/></g></g></g>"))
    monkeypatch.setattr(pp, "MAX_DEPTH", 40)
    with pytest.raises(pp.RigError, match="blur"):
        pp.sanitize_rig(_rig('<filter id="f"><feGaussianBlur stdDeviation="2 40"/></filter>'))
    with pytest.raises(pp.RigError, match="number"):
        pp.sanitize_rig(_rig('<filter id="f"><feGaussianBlur stdDeviation="lots"/></filter>'))
    soft = pp.sanitize_rig(_rig('<filter id="f"><feGaussianBlur stdDeviation="4"/></filter>'))
    assert 'stdDeviation="4"' in soft
    with pytest.raises(pp.RigError, match="too long"):
        pp.sanitize_rig(_rig(f'<path d="{"M0 0 " * 5000}"/>'))


def test_text_is_kept_short_and_escaped() -> None:
    clean = pp.sanitize_rig(
        _rig('<text x="1">Hi &amp; <tspan>there</tspan> &lt;b&gt;</text><title>Tom</title>')
    )
    assert '<text x="1">Hi &amp; <tspan>there</tspan> &lt;b&gt;</text>' in clean
    assert "<title>Tom</title>" in clean
    long = pp.sanitize_rig(_rig(f"<text>{'a' * 500}</text>"))
    assert "a" * pp.MAX_TEXT in long and "a" * (pp.MAX_TEXT + 1) not in long


# --- on a page ---------------------------------------------------------------------------


def test_a_rig_on_a_page_has_its_ids_and_references_prefixed() -> None:
    out = pp.rig_for_page(
        _rig('<use href="#body"/>').replace(
            'viewBox="0 0 100 100"', 'viewBox="0 0 100 100" width="5"'
        ),
        "pp1",
    )
    assert out.startswith(
        '<svg xmlns="http://www.w3.org/2000/svg" id="pp1" width="100%" height="100%"'
    )
    assert 'width="5"' not in out
    assert 'preserveAspectRatio="xMidYMax meet"' in out
    assert 'id="pp1-head"' in out and 'id="pp1-mouth"' in out and 'id="pp1-shade"' in out
    assert 'fill="url(#pp1-shade)"' in out and 'href="#pp1-body"' in out
    assert not re.search(r'id="(head|mouth|shade)"', out)
    with pytest.raises(pp.RigError, match="short lowercase name"):
        pp.rig_for_page(RIG, "a-b")


def _page(narration: int = 2) -> tuple[str, dict[str, object]]:
    manifest = {
        "pictures": [],
        "clips": [],
        "track": None,
        "narration": [
            {
                "name": f"n{i + 1}.wav",
                "sha256": "d" * 64,
                "text": f"line {i + 1}",
                "duration_s": 2.0,
                "suggested_start_s": 1.0 + 4 * i,
                **(
                    {"mouth": [{"start": 0.1, "end": 0.4, "value": "C"}, {"bad": 1}]}
                    if i == 0
                    else {}
                ),
            }
            for i in range(narration)
        ],
    }
    steps = [{"title": "Books", "labels": ["a", "b"], "values": [1, 2]}]
    page = build_recipe("chart_story", {"steps": steps}, manifest, width=640, height=360)
    return page.html, manifest


def test_spoken_lines_carry_their_starts_and_cues() -> None:
    page, manifest = _page()
    lines = pp.spoken_lines(page, manifest)
    assert [ln["dur"] for ln in lines] == [2.0, 2.0]
    assert lines[0]["cues"] == [[0.1, 0.4, "C"]] and lines[1]["cues"] == []
    assert lines[0]["start"] < lines[1]["start"]
    assert pp.spoken_lines('<audio data-scene="narration" data-start="x">', manifest) == []
    assert pp.spoken_lines('<audio src="assets/t.mp3" data-start="0">', None) == []
    odd = {"narration": ["text", {"name": 3}]}
    assert pp.spoken_lines(page, odd)[0]["cues"] == []


def test_spoken_lines_carry_their_scripted_gestures_in_order() -> None:
    page, manifest = _page()
    cast(Any, manifest["narration"])[1]["gestures"] = [
        {"start": 1.2, "gesture": "point"},
        {"start": 0.3, "gesture": "wave"},
        {"start": "soon", "gesture": "shrug"},
        {"start": 0.5},
        "wave",
    ]
    lines = pp.spoken_lines(page, manifest)
    assert "gestures" not in lines[0]
    assert lines[1]["gestures"] == [[0.3, "wave"], [1.2, "point"]]


def test_a_presenter_goes_on_in_its_corner_and_talks() -> None:
    page, manifest = _page()
    out = pp.with_presenter(page, {"puppet": "scout", "corner": "top_left", "size": 0.3}, manifest)
    assert out.count('<script src="vendor/jb-puppet.js"></script>') == 1
    assert out.index("vendor/jb-puppet.js") < out.index("</head>")
    assert "top:2%;left:2%;height:30.0%" in out
    assert out.index('class="pp"') < out.index('<div id="fin">')
    mount = out.index("JBPuppet.mount(tl,")
    assert mount < out.index("window.__timelines.main=tl;")
    spec = json.loads(out[mount + len("JBPuppet.mount(tl,") : out.index(");\n", mount)])
    assert spec["key"] == "pp1" and spec["mouth"]["style"] == "screen" and spec["seed"] == 217
    assert spec["lines"][0]["cues"] == [[0.1, 0.4, "C"]]
    assert pp.with_presenter(page, "tom", manifest).count("vendor/jb-puppet.js") == 1


def test_a_waist_up_presenter_stands_on_the_bottom_edge_and_gestures() -> None:
    page, manifest = _page()
    cast(Any, manifest["narration"])[0]["gestures"] = [{"start": 0.2, "gesture": "wave"}]
    scout = pp.builtins()["scout"]
    body = replace(
        scout,
        key="b0d1",
        rig=scout.rig.replace('<g id="head"', '<g id="figure"></g><g id="head"', 1),
    )
    crew = {"b0d1": body}
    out = pp.with_presenter(page, {"puppet": "b0d1", "corner": "top_left"}, manifest, crew)
    assert "bottom:0;left:2%;height:" in out
    mount = out.index("JBPuppet.mount(tl,")
    spec = json.loads(out[mount + len("JBPuppet.mount(tl,") : out.index(");\n", mount)])
    assert spec["lines"][0]["gestures"] == [[0.2, "wave"]]
    assert pp.is_body_rig(body.rig) and not pp.is_body_rig(scout.rig)


@pytest.mark.parametrize(
    ("raw", "why"),
    [
        (3, "object"),
        ({"puppet": "tom", "hat": 1}, "does not take hat"),
        ({"puppet": "bob"}, "tom or scout, or a saved"),
        ({"puppet": "tom", "corner": "middle"}, "corner"),
        ({"puppet": "tom", "size": 2}, "size"),
        ({"puppet": "tom", "size": True}, "size"),
    ],
)
def test_presenter_params_are_checked(raw: object, why: str) -> None:
    with pytest.raises(pp.PresenterError, match=why):
        pp.presenter_spec(raw)


def test_a_puppet_never_speaks_lines_in_another_voice() -> None:
    page, manifest = _page()
    tom = pp.builtins()["tom"]
    lines = cast(list[dict[str, Any]], manifest["narration"])
    for line in lines:
        line["voice"] = "kokoro-af_heart"
    with pytest.raises(pp.PresenterError, match="voice_of: 'tom'"):
        pp.with_presenter(page, "tom", manifest)
    for line in lines:
        line["voice"] = tom.voice
    assert "JBPuppet.mount" in pp.with_presenter(page, "tom", manifest)
    # Lines from before narration said its voice still play.
    for line in lines:
        del line["voice"]
    assert "JBPuppet.mount" in pp.with_presenter(page, "tom", manifest)


def test_a_presenter_needs_narration_and_a_recipe_page() -> None:
    page, manifest = _page(narration=0)
    with pytest.raises(pp.PresenterError, match="has none"):
        pp.with_presenter(page, "tom", manifest)
    with pytest.raises(pp.PresenterError, match="recipe's page"):
        pp.place("<html><body>hi</body></html>", "", "")


def test_the_helper_ships() -> None:
    js = pp.jb_puppet_js().decode()
    assert "window.JBPuppet" in js
    for banned in ("Math.random", "Date.now", "setTimeout", "requestAnimationFrame"):
        assert banned not in js


# --- recipes ------------------------------------------------------------------------------


def test_the_puppet_recipe_speaks_the_narration_full_frame() -> None:
    _, manifest = _page()
    page = build_recipe(
        "puppet",
        {"puppet": "scout", "title": "Hi <there>", "background": "#123456"},
        manifest,
        width=1280,
        height=720,
    )
    html = page.html
    assert 'data-recipe="puppet"' in html and 'id="pp1-mouth"' in html
    assert "Hi &lt;there&gt;" in html and "top:auto;bottom:0;height:78%" in html
    assert html.count("JBPuppet.mount(tl,") == 1 and '"style":"screen"' in html
    whats = [o["what"] for o in page.outline]
    assert "puppet" in whats and "title" in whats
    # No track: the video is as long as its narration plus the tail, not a silent minute.
    assert page.duration_s < 12
    bare = build_recipe("puppet", {}, manifest, width=640, height=360).html
    assert '"style":"lips"' in bare and "height:92%" in bare


def test_the_puppet_recipe_needs_narration_and_takes_no_presenter() -> None:
    _, manifest = _page()
    with pytest.raises(RecipeError, match="gather narration"):
        build_recipe("puppet", {}, _page(narration=0)[1], width=640, height=360)
    with pytest.raises(RecipeError, match="no presenter"):
        build_recipe("puppet", {"presenter": "tom"}, manifest, width=640, height=360)


def test_recipes_take_a_presenter_and_say_why_not() -> None:
    _, manifest = _page()
    steps = [{"title": "Books", "labels": ["a", "b"], "values": [1, 2]}]
    page = build_recipe(
        "chart_story",
        {"steps": steps, "presenter": {"puppet": "tom"}},
        manifest,
        width=640,
        height=360,
    )
    assert "JBPuppet.mount(tl," in page.html and 'data-scene="presenter"' in page.html
    assert "presenter" in [o["what"] for o in page.outline]
    with pytest.raises(RecipeError, match="corner"):
        build_recipe(
            "chart_story",
            {"steps": steps, "presenter": {"puppet": "tom", "corner": "x"}},
            manifest,
            width=640,
            height=360,
        )
    with pytest.raises(RecipeError, match="has none"):
        build_recipe(
            "title_card", {"title": "Hi", "presenter": "tom"}, manifest, width=640, height=360
        )


def test_a_saved_puppet_plays_in_the_recipes_by_its_id() -> None:
    _, manifest = _page()
    kelp = replace(pp.builtins()["scout"], key="9f1c", name="Captain Kelp", locked=False)
    cast = {"9f1c": kelp}
    full = build_recipe("puppet", {"puppet": "9f1c"}, manifest, width=640, height=360, cast=cast)
    assert 'data-text="Captain Kelp"' in full.html
    steps = [{"title": "Books", "labels": ["a", "b"], "values": [1, 2]}]
    corner = build_recipe(
        "chart_story",
        {"steps": steps, "presenter": {"puppet": "9f1c"}},
        manifest,
        width=640,
        height=360,
        cast=cast,
    )
    assert 'data-scene="presenter" data-text="Captain Kelp"' in corner.html
    # Without the lookup the id is no puppet, and the sentence says where ids come from.
    with pytest.raises(RecipeError, match="saved puppet's id from the puppets tool"):
        build_recipe("puppet", {"puppet": "9f1c"}, manifest, width=640, height=360)
    with pytest.raises(RecipeError, match="saved puppet's id"):
        build_recipe("puppet", {"puppet": 3}, manifest, width=640, height=360, cast=cast)
    gone = "0b6a54f2-5d1e-4c8e-9f0a-3e2d1c4b5a69"
    with pytest.raises(RecipeError, match=f"no saved puppet {gone} any more"):
        build_recipe("puppet", {"puppet": gone}, manifest, width=640, height=360)
    # An explicit null is the default, Tom.
    plain = build_recipe("puppet", {"puppet": None}, manifest, width=640, height=360)
    assert 'data-text="Tinker Tom"' in plain.html
    # A saved puppet can never stand in for Tom.
    fake_tom = {"tom": kelp}
    assert pp.presenter_spec("tom", fake_tom)[0].name == "Tinker Tom"


def test_only_the_tables_spelling_of_an_id_is_a_saved_id() -> None:
    good = "0b6a54f2-5d1e-4c8e-9f0a-3e2d1c4b5a69"
    assert pp.is_saved_id(good) and pp.is_saved_id(good.upper())
    for bad in (f"urn:uuid:{good}", "{" + good + "}", good.replace("-", ""), "tom", 7):
        assert not pp.is_saved_id(bad)


def test_wanted_reads_the_puppet_a_presenter_names() -> None:
    assert pp.wanted("tom") == "tom" and pp.wanted({"puppet": "9f1c"}) == "9f1c"
    assert pp.wanted({"puppet": 3}) is None and pp.wanted(None) is None


# --- the fence, against what a review found ---------------------------------------------------


def test_the_root_keeps_only_its_viewbox() -> None:
    rig = RIG.replace(
        'viewBox="0 0 100 100"',
        'viewBox="0 0 100 100" transform="scale(8)" filter="url(#shade)" style="fill:red"'
        ' mask="none" opacity="0.5"',
    )
    assert pp.sanitize_rig(rig).startswith('<svg viewBox="0 0 100 100"><defs>')


@pytest.mark.parametrize(
    "bad",
    [
        "<rect mask=\"image-set('http://evil.example/x.png' 1x)\"/>",
        '<rect mask="url(#shade), url(http://evil.example/x.png"/>',
        '<rect filter="url(#shade) url(//evil/x"/>',
        '<rect filter="blur(500px)"/>',
        '<rect filter="drop-shadow(-2000px -2000px 0 red)"/>',
        '<rect clip-path="circle(50%)"/>',
        '<rect fill="url(#shade) image-set(x)"/>',
        '<rect style="fill:image-set(x)"/>',
        '<rect transform="translate(1 2) url(#shade)"/>',
        '<rect transform="perspective(9)"/>',
        '<text font-family="a;b">x</text>',
        '<rect width="calc(1px)"/>',
        '<rect x="1:2"/>',
    ],
)
def test_values_follow_their_own_grammar(bad: str) -> None:
    with pytest.raises(pp.RigError):
        pp.sanitize_rig(_rig(bad))


def test_good_values_pass() -> None:
    clean = pp.sanitize_rig(
        _rig(
            '<rect fill="url(#shade) #fff" stroke="rgba(1, 2, 3, .5)" mask="none"'
            ' transform="translate(1 2) rotate(-3, 4, 5)" style="stroke:hsl(10 20% 30%)"/>'
            "<text font-family=\"'Noto Sans', serif\">x</text>"
        )
    )
    assert 'fill="url(#shade) #fff"' in clean and "rotate(-3, 4, 5)" in clean


def test_references_must_land_inside_the_rig() -> None:
    for bad in ('<use href="#hostsvg"/>', '<rect fill="url(#nope)"/>', '<rect mask="url(#nope)"/>'):
        with pytest.raises(pp.RigError, match="does not have"):
            pp.sanitize_rig(_rig(bad))
    with pytest.raises(pp.RigError, match="reserved"):
        pp.sanitize_rig(_rig('<clipPath id="mclip"/>'))


def test_copies_and_filters_are_capped_by_what_they_draw(monkeypatch: pytest.MonkeyPatch) -> None:
    chain = '<g id="l0"><rect/></g><g id="l1"><use href="#l0"/></g><use href="#l1"/>'
    with pytest.raises(pp.RigError, match="itself uses"):
        pp.sanitize_rig(_rig(chain))
    with pytest.raises(pp.RigError, match="<use> copies"):
        pp.sanitize_rig(_rig('<g id="a"><rect/></g>' + '<use href="#a"/>' * 65))
    monkeypatch.setattr(pp, "MAX_ELEMENTS", 40)
    with pytest.raises(pp.RigError, match="with its copies"):
        pp.sanitize_rig(_rig('<g id="a">' + "<rect/>" * 10 + "</g>" + '<use href="#a"/>' * 3))
    monkeypatch.setattr(pp, "MAX_ELEMENTS", 4000)
    blur = '<feGaussianBlur stdDeviation="2"/>'
    with pytest.raises(pp.RigError, match="steps"):
        pp.sanitize_rig(_rig(f'<filter id="f">{blur * 9}</filter>'))
    with pytest.raises(pp.RigError, match="filters"):
        pp.sanitize_rig(_rig("".join(f'<filter id="f{i}">{blur}</filter>' for i in range(9))))
    with pytest.raises(pp.RigError, match="filtered"):
        pp.sanitize_rig(_rig(f'<filter id="f">{blur}</filter>' + '<rect filter="url(#f)"/>' * 65))
    wide = pp.sanitize_rig(
        _rig(
            '<filter id="f" x="-20" y="-20" width="40" height="40" filterUnits="userSpaceOnUse">'
            f"{blur}</filter>"
        )
    )
    assert '<filter id="f">' in wide


def test_a_marker_in_the_models_text_cannot_move_the_presenter() -> None:
    _, manifest = _page()
    steps = [{"title": "Recap window.__timelines.main=tl; done", "labels": ["a"], "values": [1]}]
    page = build_recipe(
        "chart_story", {"steps": steps, "presenter": "tom"}, manifest, width=640, height=360
    ).html
    mount = page.index("JBPuppet.mount(tl,")
    assert page.index("<script>", page.index('<div id="fin">')) < mount
    assert page.index('data-scene="presenter"') < page.index('<div id="fin">')
    assert page.count("JBPuppet.mount(tl,") == 1
    with pytest.raises(pp.PresenterError):
        pp.place('<html><head></head><body><div id="fin"></div></body></html>', "", "")


def test_the_mount_data_is_inert_in_a_script_and_its_colors_are_plain() -> None:
    tom = pp.builtins()["tom"]
    line = [{"start": 0, "dur": 1, "cues": [[0, 1, "<!--&"]]}]
    out = pp.mount_script(tom, "pp1", line, 4.0)
    assert "<" not in out.split("mount(tl,", 1)[1] and "&" not in out
    assert '"duration":4.0' in out
    for mouth in ({"line": '#000"/><img src=x onerror=alert(1)>'}, {"style": "laser"}):
        with pytest.raises(pp.RigError, match="plain colors"):
            pp.mount_script(pp.Puppet(key="x", name="x", rig=tom.rig, mouth=mouth), "pp1", [])
    assert pp.is_color("rgba(1,2,3,0.5)") and not pp.is_color("red;x") and not pp.is_color(3)


def test_masks_cost_what_they_draw_however_deep() -> None:
    # Each mask holds ten shapes masked by the next: 10^6 draws in about seventy elements.
    chain = (
        "".join(
            f'<mask id="m{d}">' + f'<rect mask="url(#m{d + 1})"/>' * 10 + "</mask>"
            for d in range(6)
        )
        + '<mask id="m6"><rect/></mask><rect mask="url(#m0)"/>'
    )
    with pytest.raises(pp.RigError, match="copies and masks"):
        pp.sanitize_rig(_rig(chain))
    deep = "".join(f'<mask id="c{i}"><rect mask="url(#c{i + 1})"/></mask>' for i in range(600))
    with pytest.raises(pp.RigError, match="levels deep"):
        pp.sanitize_rig(_rig(deep + '<mask id="c600"/><rect mask="url(#c0)"/>'))
    with pytest.raises(pp.RigError, match="back at itself"):
        pp.sanitize_rig(_rig('<mask id="m"><rect mask="url(#m)"/></mask>'))
    blur = '<filter id="f"><feGaussianBlur stdDeviation="2"/></filter>'
    fanned = blur + '<mask id="m">' + '<rect filter="url(#f)"/>' * 10 + "</mask>"
    with pytest.raises(pp.RigError, match="filtered"):
        pp.sanitize_rig(_rig(fanned + '<rect mask="url(#m)"/>' * 7))
    copied = blur + '<g id="g">' + '<rect filter="url(#f)"/>' * 10 + "</g>"
    with pytest.raises(pp.RigError, match="filtered"):
        pp.sanitize_rig(_rig(copied + '<use href="#g"/>' * 7))
    assert pp.sanitize_rig(_rig(fanned + '<rect mask="url(#m)"/>' * 5))


def test_dashes_and_transforms_on_moving_parts_are_refused() -> None:
    dashed = pp.sanitize_rig(_rig('<circle r="3" stroke-dasharray="0.01 0.01"/>'))
    assert "dasharray" not in dashed
    with pytest.raises(pp.RigError, match="its own transform"):
        pp.sanitize_rig(RIG.replace('<g id="head">', '<g id="head" transform="scale(2)">'))
    assert pp.sanitize_rig(_rig('<g transform="scale(2)"><rect/></g>'))


def test_the_presenter_sits_under_the_fade_and_inside_the_frame() -> None:
    _, manifest = _page()
    steps = [{"title": "A", "labels": ["a"], "values": [1]}]
    page = build_recipe(
        "chart_story", {"steps": steps, "presenter": "tom"}, manifest, width=1080, height=1920
    ).html
    box = page[page.index('data-scene="presenter"') :]
    box = box[: box.index(">")]
    assert "z-index" not in box and "max-width:96%" in box


def test_text_is_plain_and_the_stored_rig_is_capped_too(monkeypatch: pytest.MonkeyPatch) -> None:
    assert pp.plain("Sir\x00 \u202eKettle\n  ") == "Sir Kettle"
    # Raw ">" in text is written back as "&gt;", so the written rig can outgrow its input.
    rig = _rig("<text>" + ">" * 150 + "</text>")
    monkeypatch.setattr(pp, "MAX_RIG_BYTES", len(rig.encode()) + 10)
    with pytest.raises(pp.RigError, match="KB"):
        pp.sanitize_rig(rig)


HAND = (
    "<!doctype html><html><head><title>News</title></head><body>"
    '<div id="root" data-composition-id="main" data-start="0" data-duration="12"'
    ' data-width="1920" data-height="1080">'
    '<div class="scene"><div>Top story</div></div>'
    "<!-- <div> left in a comment -->"
    '<audio src="assets/n1.wav" data-audio-group="voiceover" data-start="1" data-duration="2">'
    "</audio>"
    "<script>var tl = gsap.timeline({paused: true}); var s = '<div>';"
    " window.__timelines = {main: tl};</script>"
    "</div><footer>after</footer></body></html>"
)


def test_a_presenter_goes_on_a_hand_written_page() -> None:
    _, manifest = _page()
    out = pp.add_presenter(HAND, {"puppet": "scout", "corner": "top_left"}, manifest)
    box = out.index('data-scene="presenter"')
    # Last inside the root: after the page's own script, before the root's own </div>.
    assert out.index("window.__timelines = {main: tl}") < box < out.index("<footer>")
    assert out.rindex("</div>", 0, out.index("<footer>")) > box
    mount = out.index("JBPuppet.mount(tl,")
    assert out.index("<footer>") < mount < out.index("</body>")
    assert '"DOMContentLoaded"' in out and "z-index" not in out[box - 300 : box + 300]
    assert out.index(f'<script src="{pp.JB_PUPPET_PATH}">') < out.index("</head>")
    assert 'data-duration="12"' in out[box - 200 : box + 200] and "top:2%;left:2%" in out
    assert '"cues":[[0.1,0.4,"C"]]' in out and '"duration":12.0' in out
    with pytest.raises(pp.PresenterError, match="already has a presenter"):
        pp.add_presenter(out, "tom", manifest)


def test_a_recipe_page_takes_the_recipe_presenter() -> None:
    page, manifest = _page()
    assert pp.add_presenter(page, "tom", manifest) == pp.with_presenter(page, "tom", manifest)


@pytest.mark.parametrize(
    ("page", "says"),
    [
        (HAND.replace("data-audio-group", "data-group"), "voiceover lines"),
        (HAND.replace('<div id="root"', '<section id="root"', 1), "composition root"),
        (HAND.replace("</div><footer>", "<footer>"), "composition root"),
        (HAND.replace("data-composition-id", "data-x"), "composition root"),
        (HAND.replace("</body>", ""), "composition root"),
        (HAND.replace("<head><title>News</title></head>", ""), "composition root"),
        (HAND.replace("window.__timelines = {main: tl};", ""), "paused timeline"),
    ],
)
def test_a_hand_page_says_what_a_presenter_needs(page: str, says: str) -> None:
    _, manifest = _page()
    with pytest.raises(pp.PresenterError, match=says):
        pp.add_presenter(page, "tom", manifest)


def test_a_hand_page_is_read_as_the_browser_reads_it() -> None:
    _, manifest = _page()
    tricky = (
        HAND.replace('<div class="scene">', '<div class="scene" title="</div>">')
        .replace("<footer>", "<!-- </body> --><textarea></div></textarea><footer>")
        .replace('data-audio-group="voiceover"', "data-audio-group='voiceover'")
        .replace("<title>News</title>", "<title>News</title><!-- </head> -->")
    )
    tricky = tricky.replace(
        "</audio>",
        '</audio><!-- <audio data-audio-group="voiceover" data-start="9"'
        ' data-duration="1" src="x.wav"> -->',
        1,
    )
    out = pp.add_presenter(tricky, "tom", manifest)
    box = out.index('data-scene="presenter"')
    # The root's own </div>, not the one in a value or a textarea.
    assert out.index("</audio>") < box < out.index("<!-- </body> -->")
    assert out.index("<!-- </body> -->") < out.index("JBPuppet.mount(") < out.rindex("</body>")
    assert out.index(f'<script src="{pp.JB_PUPPET_PATH}">') > out.index("<!-- </head> -->")
    # One line: the commented-out one is not spoken.
    assert out.count('"start":') == 1
    assert pp.spoken_lines(
        '<audio data-audio-group="voiceover" data-start="1" data-duration="2" src="assets/n1.wav">',
        {"narration": [{"name": "n1.wav", "mouth": [{"start": "x", "end": 1, "value": "B"}]}]},
    ) == [{"start": 1.0, "dur": 2.0, "cues": []}]


def test_each_puppet_gets_its_own_key_on_the_screen() -> None:
    from jbrain.api.puppets import page_key

    assert page_key("tom") == "tom" and page_key("scout") == "scout"
    a = page_key("0b6a54f2-5d1e-4c8e-9f0a-3e2d1c4b5a69")
    assert a == "p0b6a54f25d1e4c" and pp.rig_for_page(pp.builtins()["tom"].rig, a + "t")


def test_a_rig_a_newer_fence_refuses_shows_blank_instead_of_failing_the_list() -> None:
    from dataclasses import replace

    from jbrain.api.puppets import _out

    tom = pp.builtins()["tom"]
    out = _out(replace(tom, rig='<svg xmlns="http://www.w3.org/2000/svg"><script/></svg>'))
    assert out["svg"] == "" and out["thumb"] == "" and out["name"] == tom.name


async def test_a_drawing_job_shows_the_thinking_as_it_streams_and_keeps_its_tail() -> None:
    from jbrain.api.puppets import THINKING_MAX, DrawJob
    from jbrain.llm import live
    from jbrain.llm.types import ReasoningChunk, TextChunk

    job = DrawJob(id="j", words="a captain")
    with live.watching(job.heard):
        await live.heard(ReasoningChunk("A captain needs "))
        await live.heard(ReasoningChunk("a beard."))
        await live.heard(TextChunk('{"name": "Cap'))
    out = job.out()
    assert out["thinking"] == "A captain needs a beard." and out["written"] == 13
    await job.heard(ReasoningChunk("x" * (THINKING_MAX + 50)))
    assert len(job.thinking) == THINKING_MAX + 1 and job.thinking.startswith("…")


def test_the_jobs_list_is_its_own_route_not_a_puppet_named_jobs() -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from jbrain.api import puppets as api
    from jbrain.api.deps import owner_only

    app = FastAPI()
    app.include_router(api.router, prefix="/api")
    app.dependency_overrides[owner_only] = lambda: None
    job = api.DrawJob(id="j1", words="a black lab", status="done")
    job.puppet = {"id": "x", "name": "Banjo", "svg": "<svg/>", "rig": "<svg/>"}
    app.state.puppet_jobs = {"j1": job}
    out = TestClient(app).get("/api/puppets/jobs")
    assert out.status_code == 200, out.text
    (listed,) = out.json()["jobs"]
    # The list names the puppet; its rig is the single job's to send.
    assert listed["puppet"] == {"id": "x", "name": "Banjo"} and listed["words"] == "a black lab"


def test_a_change_drawing_names_the_puppet_it_redraws() -> None:
    from jbrain.api.puppets import DrawJob

    # A screen picking a running change back up needs its base to try the change again.
    assert DrawJob(id="j", words="the collar", start_from="tom").out()["start_from"] == "tom"
    assert DrawJob(id="j", words="a black lab").out()["start_from"] == ""


async def test_the_live_feed_streams_each_piece_then_ends() -> None:
    import json as _json

    from jbrain.api.puppets import DrawJob, live_events
    from jbrain.llm.types import ReasoningChunk, TextChunk

    job = DrawJob(id="j", words="a fox")
    await job.heard(ReasoningChunk("A fox "))
    feed = live_events(job)
    got: list[dict] = []

    async def read() -> None:
        async for raw in feed:
            got.append(_json.loads(raw.decode().removeprefix("data: ")))

    reader = asyncio.create_task(read())
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    # Pieces heard after the snapshot arrive one by one, not as a later tail.
    await job.heard(ReasoningChunk("needs "))
    await job.heard(ReasoningChunk("a tail."))
    await job.heard(TextChunk('{"na'))
    job.status = "done"
    job.close()
    await asyncio.wait_for(reader, 2)
    assert got[0] == {
        "type": "snapshot",
        "thinking": "A fox ",
        "written": 0,
        "picture": "",
        "description": "",
        "progress": None,
    }
    assert [g.get("text") for g in got[1:3]] == ["needs ", "a tail."]
    assert got[3] == {"type": "written", "written": 4}
    assert got[-1] == {"type": "end", "status": "done"} and job.watchers == []


async def test_each_painted_picture_is_shown_live_and_kept_for_a_late_screen() -> None:
    import json as _json

    from jbrain.api.puppets import DrawJob, live_events

    job = DrawJob(id="j", words="a fox")
    await job.show(b"first")
    feed = live_events(job)
    got: list[dict] = []

    async def read() -> None:
        async for raw in feed:
            got.append(_json.loads(raw.decode().removeprefix("data: ")))

    reader = asyncio.create_task(read())
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    await job.show(b"second")
    job.status = "done"
    job.close()
    await asyncio.wait_for(reader, 2)
    # A screen that joins late gets the picture the painter is on in its snapshot.
    assert got[0]["picture"] == "data:image/jpeg;base64,Zmlyc3Q="
    assert got[1] == {"type": "picture", "picture": "data:image/jpeg;base64,c2Vjb25k"}
    assert job.picture == got[1]["picture"]


async def test_a_watcher_that_stops_reading_is_dropped_not_grown() -> None:
    from jbrain.api import puppets as api
    from jbrain.llm.types import ReasoningChunk

    job = api.DrawJob(id="j", words="a fox")
    queue = job.watch()
    for _ in range(api.LIVE_BACKLOG + 1):
        await job.heard(ReasoningChunk("x"))
    assert job.watchers == [] and queue.qsize() == api.LIVE_BACKLOG


def test_the_live_feed_of_a_gone_drawing_is_404() -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from jbrain.api import puppets as api
    from jbrain.api.deps import owner_only

    app = FastAPI()
    app.include_router(api.router, prefix="/api")
    app.dependency_overrides[owner_only] = lambda: None
    job = api.DrawJob(id="j1", words="a fox", status="done")
    app.state.puppet_jobs = {"j1": job}
    client = TestClient(app)
    assert client.get("/api/puppets/jobs/nope/live").status_code == 404
    # An ended drawing answers its snapshot and end at once.
    body = client.get("/api/puppets/jobs/j1/live").text
    assert '"type": "snapshot"' in body and '"type": "end"' in body


async def test_a_dropped_watcher_s_feed_ends_without_an_end_so_the_screen_reconnects() -> None:
    import json as _json

    from jbrain.api import puppets as api
    from jbrain.llm.types import ReasoningChunk

    job = api.DrawJob(id="j", words="a fox")
    feed = api.live_events(job)
    first = _json.loads((await feed.__anext__()).decode().removeprefix("data: "))
    assert first["type"] == "snapshot"
    for _ in range(api.LIVE_BACKLOG + 1):
        await job.heard(ReasoningChunk("x"))
    kinds = [_json.loads(raw.decode().removeprefix("data: "))["type"] async for raw in feed]
    assert kinds == ["thinking"] * api.LIVE_BACKLOG and job.watchers == []


# ------------------------------------------------------------------ Qwen3 voices


@pytest.mark.parametrize(
    ("voice", "ok"),
    [
        ("kokoro-am_michael", True),
        ("kokoro-nobody", False),
        ("qwen3-ryan", True),
        ("qwen3-npu-uncle_fu", True),
        ("qwen3-clone-0b9c2d4e-1111-4222-8333-444455556666", True),
        ("qwen3-npu-clone-0b9c2d4e-1111-4222-8333-444455556666", True),
        ("qwen3-clone-nope", False),
        ("qwen3-Ryan", False),
        ("elevenlabs-x", False),
        ("qwen3-ryan\n", False),
    ],
)
def test_a_puppet_can_take_kokoro_and_qwen3_voices(voice: str, ok: bool) -> None:
    from jbrain.video import puppets as pp_

    assert pp_.voice_ok(voice) is ok
    # A stored or drawn puppet keeps a voice it can take, and falls back from one it can't.
    kept = pp_.checked_fields({"name": "x", "voice": voice})["voice"]
    assert kept == (voice if ok else pp_.DEFAULT_VOICE)


async def test_the_voice_picker_lists_the_read_aloud_voices_or_kokoros_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import HTTPException

    from jbrain.api import puppets as api
    from jbrain.video import puppets as pp_

    clone = "qwen3-clone-0b9c2d4e-1111-4222-8333-444455556666"

    async def roster(*_a: object) -> dict[str, object]:
        return {
            "voices": ["kokoro-af_heart", "qwen3-ryan", clone, "piper-x", 7],
            "names": {clone: "Dad", "gone": "x"},
        }

    monkeypatch.setattr(api, "voice_roster", roster)
    got = await api._voices(None, None, None, None)  # type: ignore[arg-type]
    assert got == {"voices": ["kokoro-af_heart", "qwen3-ryan", clone], "names": {clone: "Dad"}}

    async def down(*_a: object) -> dict[str, object]:
        raise HTTPException(status_code=503)

    monkeypatch.setattr(api, "voice_roster", down)
    got = await api._voices(None, None, None, None)  # type: ignore[arg-type]
    assert got == {"voices": list(pp_.VOICES), "names": {}}


async def test_a_puppet_in_a_cloned_voice_speaks_through_the_clone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx

    from jbrain.api import puppets as api
    from jbrain.config import Settings
    from jbrain.video import narration
    from jbrain.video import puppets as pp_

    cid = "0b9c2d4e-1111-4222-8333-444455556666"
    sent: list[tuple[str, bool]] = []

    class _Clones:
        async def reference_for(self, _ctx: object, voice: str) -> tuple[bytes, str] | None:
            return (b"ref", "words") if voice.endswith(cid) else None

    wav = _wav(0.5)

    params_sent: list[Any] = []

    async def render(base: str, words: str, ref: object, *, npu: bool, params: object) -> Any:
        sent.append((words, npu))
        params_sent.append(params)
        return httpx.Response(200, content=wav, request=httpx.Request("POST", base))

    async def lips(got: bytes, words: str) -> list[dict[str, Any]]:
        assert got == wav
        return [{"start": 0.0, "end": 0.5, "value": "B"}]

    monkeypatch.setattr(narration.vc, "render_clone", render)
    monkeypatch.setattr(narration, "_mouth_fetcher", lambda url: lips)
    from tests.unit.fakes import FakeSettingsStore

    # The voice's own sound comes with it (Voice → the deck), on either chip.
    sounds = {f"qwen3-clone-{cid}": {"pitch": -3.0, "robot": True}}
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(settings_store=FakeSettingsStore(values={"voice_sounds": sounds}))
        )
    )
    say = api.puppet_speaker(
        request,  # type: ignore[arg-type]
        Settings(brain_tts_url="http://tts"),
        _Clones(),  # type: ignore[arg-type]
        SimpleNamespace(id="owner", kind="user"),  # type: ignore[arg-type]
    )
    assert say is not None
    puppet = pp_.Puppet(key="k", name="n", rig="", mouth={}, voice=f"qwen3-npu-clone-{cid}")
    got, seconds, cues, _ = await say(puppet, "Hello there")
    assert got == wav and seconds == pytest.approx(0.5) and cues and sent == [("Hello there", True)]
    assert params_sent[-1]["pitch"] == "-3.0" and params_sent[-1]["robot"] == "1"
    gone = pp_.Puppet(key="k", name="n", rig="", mouth={}, voice="qwen3-clone-" + "f" * 8 + cid[8:])
    with pytest.raises(narration.NarrationError, match="gone"):
        await say(gone, "Hi")


def _wav(seconds: float) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * int(16000 * seconds))
    return out.getvalue()


async def test_a_narration_in_a_voice_that_is_gone_says_so() -> None:
    from jbrain.api.panel_agent import Voice
    from jbrain.video import narration

    gone = Voice(params={"voice": "qwen3-clone-0b9c2d4e-1111-4222-8333-444455556666"}, lexicon={})
    with pytest.raises(narration.NarrationError, match="gone"):
        await narration.synthesize(["Hi."], voice=gone, tts_url="http://tts")


# ------------------------------------------------------------------ a voice made for a puppet


@pytest.mark.parametrize(
    ("raw", "said"),
    [
        ("", ""),
        ('{"descr', ""),
        ('{"description": "A gravelly', "A gravelly"),
        ('{"description": "An old \\"sea\\" dog\\nwho', 'An old "sea" dog who'),
        ('{"description": "caf\\u00e9 sing', "café sing"),
        ('{"description": "half an escape \\', "half an escape "),
        ('{"description": "done."}', "done."),
        ('{"description": "a grin \\ud83d\\ude00 then', "a grin \U0001f600 then"),
        # An emoji's first half waits for its second rather than going out alone.
        ('{"description": "a grin \\ud83d', "a grin "),
        ('{"description": "a grin \\ud83d\\ude', "a grin "),
        ('{"description": "lone \\ude00 half', "lone \ufffd half"),
        ('{"description": "a \\u-123 b', "a \ufffd b"),
        # The router's second ask starts over in the same feed: the last answer is read.
        ('{"description": "first try {"description": "second', "second"),
    ],
)
def test_a_voice_description_is_read_from_its_json_as_it_streams(raw: str, said: str) -> None:
    from jbrain.api.puppets import partial_description

    assert partial_description(raw) == said
    # Whatever it reads goes out as UTF-8 on the feed.
    said.encode()


def test_a_runaway_description_is_cut_at_the_longest_a_voice_takes() -> None:
    from jbrain.api.puppets import partial_description
    from jbrain.audio.voice_clones import DESCRIPTION_MAX

    assert len(partial_description('{"description": "' + "la " * 400)) == DESCRIPTION_MAX


async def test_a_described_voice_streams_word_by_word() -> None:
    from jbrain.api.puppets import DrawJob
    from jbrain.llm.types import TextChunk

    job = DrawJob(id="j", words="a voice", kind="describe")
    queue = job.watch()
    for piece in ('{"descrip', 'tion": "A warm', " old", ' voice"}'):
        await job.heard(TextChunk(piece))
    told = []
    while not queue.empty():
        told.append(queue.get_nowait())
    assert [t["text"] for t in told if t and t["type"] == "description"] == [
        "A warm",
        " old",
        " voice",
    ]
    assert job.description == "A warm old voice"
    # A second answer, after one that didn't parse, starts the screen over.
    await job.heard(TextChunk('{"description": "A thin'))
    told = []
    while not queue.empty():
        told.append(queue.get_nowait())
    assert [t for t in told if t and t["type"] == "description"] == [
        {"type": "description", "text": "A thin", "reset": True}
    ]
    assert job.description == "A thin"
    # A drawing's answer is a rig, never read as a description.
    drawing = DrawJob(id="d", words="a fox")
    await drawing.heard(TextChunk('{"description": "x"}'))
    assert drawing.description == ""


def test_a_voice_is_grown_from_the_puppet_or_the_owners_words() -> None:
    from jbrain.api.puppets import puppet_idea

    tom = pp.Puppet(key="k", name="Captain Kettle", rig="", mouth={})
    assert puppet_idea(tom, "a grumpy sea captain", "") == (
        "The voice of a puppet named Captain Kettle. a grumpy sea captain"
    )
    assert puppet_idea(tom, "Captain Kettle", "") == "The voice of a puppet named Captain Kettle."
    assert puppet_idea(tom, "a grumpy sea captain", "squeaky") == "squeaky"


@pytest.mark.parametrize(
    ("who", "voice"),
    [
        ("a young woman with a buzz cut", pp.WOMANS_VOICE),
        ("My Grandma", pp.WOMANS_VOICE),
        ("a little girl", pp.WOMANS_VOICE),
        ("a bald older man", pp.DEFAULT_VOICE),
        ("a small brown dog", pp.DEFAULT_VOICE),
        # Whole words: "manhattan" and "shepherd" are not "man" and "her".
        ("a German shepherd from Manhattan", pp.DEFAULT_VOICE),
        ("a cowgirl", pp.WOMANS_VOICE),
        ("two sisters", pp.WOMANS_VOICE),
        ("a businesswoman", pp.WOMANS_VOICE),
        ("a German woman", pp.WOMANS_VOICE),
        ("the actress", pp.WOMANS_VOICE),
        # The first one said wins.
        ("a boy and his sister", pp.DEFAULT_VOICE),
        ("a man walking her dog", pp.DEFAULT_VOICE),
        ("grandma and grandpa", pp.WOMANS_VOICE),
        # Words that only end like one.
        ("a press photographer in a dress", pp.DEFAULT_VOICE),
        ("a Roman soldier", pp.DEFAULT_VOICE),
        ("", pp.DEFAULT_VOICE),
    ],
)
def test_a_painted_puppet_s_voice_is_of_who_it_is(who: str, voice: str) -> None:
    assert pp.kokoro_for(who) == voice
    # And its Qwen3 speaker is of the same kind.
    roster = ["qwen3-ryan", "qwen3-vivian"]
    assert pp.qwen_voice(pp.kokoro_for(who), 0, roster) == (
        "qwen3-vivian" if voice == pp.WOMANS_VOICE else "qwen3-ryan"
    )


def test_a_new_puppet_takes_a_qwen_speaker_of_its_kind_while_the_box_has_them() -> None:
    roster = ["kokoro-am_michael", "qwen3-ryan", "qwen3-aiden", "qwen3-vivian", "qwen3-sohee"]
    assert pp.qwen_voice("kokoro-am_michael", 0, roster) == "qwen3-ryan"
    assert pp.qwen_voice("kokoro-bm_george", 1, roster) == "qwen3-aiden"
    assert pp.qwen_voice("kokoro-af_heart", 3, roster) == "qwen3-vivian"
    assert pp.qwen_voice("kokoro-af_heart", 0, ["qwen3-sohee"]) == "qwen3-sohee"
    assert pp.qwen_voice("kokoro-am_adam", 0, ["kokoro-am_adam"]) is None


def test_a_blink_painted_over_the_mouth_is_emptied_and_the_rig_still_holds() -> None:
    from tests.unit.test_puppet_picture import _jpeg_uri

    def painted(eye_y: int) -> str:
        eyes = "".join(
            f'<image id="eye-{s}" href="{_jpeg_uri()}" x="{x}" y="{eye_y}" width="100"'
            ' height="80" opacity="0"/>'
            for s, x in (("l", 150), ("r", 260))
        )
        return pp.sanitize_rig(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 600"><g id="head">'
            f'<image href="{_jpeg_uri()}" x="0" y="88" width="512" height="512"/>{eyes}'
            '<rect id="mouth" x="220" y="334" width="74" height="76" fill="none"/></g></svg>'
        )

    good = painted(250)
    # A rig with no mouth rect or no eyes has nothing to mend.
    assert pp.mend_rig("<svg/>") == "<svg/>"
    # An eye patch whose bottom reaches just under the mouth rect's top is still above the mouth.
    assert pp.mend_rig(painted(270)) == painted(270)
    assert pp.mend_rig(good) == good
    bad = painted(326)
    mended = pp.mend_rig(bad)
    assert mended != bad and _jpeg_uri() not in mended.split('id="eye-l"')[1].split(">")[0]
    # Still a rig: sanitized again it stands, and mending it twice changes nothing.
    assert pp.mend_rig(pp.sanitize_rig(mended)) == pp.sanitize_rig(mended)


async def test_a_puppet_s_own_speed_wins_over_its_voice_s_and_a_failed_read_is_plain() -> None:
    from jbrain.api.puppets import puppet_params
    from jbrain.video import puppets as pp_
    from tests.unit.fakes import FakeSettingsStore

    store = FakeSettingsStore(
        values={"voice_sounds": {"kokoro-af_bella": {"speed": 1.3, "pitch": 2.0}}}
    )
    ctx = SimpleNamespace()
    plain = pp_.Puppet(key="k", name="n", rig="", mouth={}, voice="kokoro-af_bella")
    assert await puppet_params(store, ctx, plain) == {  # type: ignore[arg-type]
        "voice": "kokoro-af_bella",
        "speed": "1.3",
        "pitch": "2.0",
    }
    quick = pp_.Puppet(key="k", name="n", rig="", mouth={}, voice="kokoro-af_bella", speed=1.6)
    assert (await puppet_params(store, ctx, quick))["speed"] == "1.6"  # type: ignore[arg-type]

    class _Broken(FakeSettingsStore):
        async def get(self, ctx: object, key: str, default: object = None) -> object:
            raise RuntimeError("db down")

    assert await puppet_params(_Broken(), ctx, plain) == {"voice": "kokoro-af_bella"}  # type: ignore[arg-type]
    assert await puppet_params(None, ctx, plain) == {"voice": "kokoro-af_bella"}  # type: ignore[arg-type]


async def test_how_far_a_painting_is_streams_live_and_is_kept_for_a_late_screen() -> None:
    import json as _json

    from jbrain.api.puppets import DrawJob, live_events

    job = DrawJob(id="j", words="a fox")
    job.painted(2, 10, 0, 0)
    feed = live_events(job)
    got: list[dict] = []

    async def read() -> None:
        async for raw in feed:
            got.append(_json.loads(raw.decode().removeprefix("data: ")))

    reader = asyncio.create_task(read())
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    job.painted(2, 10, 3, 4)
    job.status = "done"
    job.close()
    await asyncio.wait_for(reader, 2)
    assert got[0]["progress"] == {"done": 2, "total": 10, "step": 0, "steps": 0}
    assert got[1] == {"type": "progress", "done": 2, "total": 10, "step": 3, "steps": 4}
    assert job.out()["progress"] == {"done": 2, "total": 10, "step": 3, "steps": 4}
