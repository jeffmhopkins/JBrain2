"""Video recipes (jbrain.video.recipes): pages that need no HTML from the model. Pure, so
these check the page text: HyperFrames' required attributes, the cut grid, durations,
escaping, and the outline read back from the page."""

import json
import re
from typing import Any, cast

import pytest

from jbrain.video.recipes import (
    RECIPES,
    RecipeError,
    build_recipe,
    nearest_recipe,
    outline_from_html,
    with_track,
)
from jbrain.videorender import remote_references

SIZES = [(1920, 1080), (1080, 1920), (1080, 1080)]
BAR = 2.5


def _track(duration: float = 40.0, *, confidence: float = 0.9) -> dict[str, object]:
    beats = [round(0.4 + i * BAR / 4, 3) for i in range(int(duration / (BAR / 4)))]
    return {
        "name": "track.mp3",
        "sha256": "a" * 64,
        "media_type": "audio/mpeg",
        "duration_s": duration,
        "bpm": 96.0,
        "beats": beats,
        "downbeats": beats[::4],
        "downbeat_confidence": confidence,
        "audio_data_sha256": "b" * 64,
    }


def _manifest(
    pictures: int = 4, *, track: dict[str, object] | None = None, narration: int = 0
) -> dict[str, object]:
    return {
        "pictures": [
            {
                "name": f"p{i + 1}.jpg",
                "sha256": "c" * 64,
                "media_type": "image/jpeg",
                "width": 3024 if i % 2 else 4032,
                "height": 4032 if i % 2 else 3024,
            }
            for i in range(pictures)
        ],
        "clips": [],
        "track": track,
        "narration": [
            {
                "name": f"n{i + 1}.wav",
                "sha256": "d" * 64,
                "text": f"line {i + 1}",
                "duration_s": 2.0,
                "suggested_start_s": 4.0 + 8 * i,
            }
            for i in range(narration)
        ],
    }


STEPS = [
    {"title": "Books", "labels": ["2023", "2024"], "values": [12, 19], "unit": "books"},
    {"title": "Share", "labels": ["a", "b", "c"], "values": [50.5, 40, 9.5], "unit": "%"},
]

PARAMS: dict[str, dict[str, object]] = {
    "slideshow": {"title": "Summer", "captions": ["First swim"]},
    "title_card": {"title": "The Long Summer", "subtitle": "A film"},
    "lyrics": {"lines": ["one", "two", "three"]},
    "spectrum": {"title": "Night Drive"},
    "parallax": {},
    "chart_story": {"steps": STEPS},
    "puppet": {"puppet": "tom", "title": "Workshop"},
}


def _starts(html: str, scene: str) -> list[float]:
    return [float(m) for m in re.findall(rf'data-scene="{scene}"[^>]*?data-start="([\d.]+)"', html)]


@pytest.mark.parametrize("recipe", RECIPES)
@pytest.mark.parametrize(("width", "height"), SIZES)
def test_every_recipe_builds_a_hyperframes_page(recipe: str, width: int, height: int) -> None:
    narration = 2 if recipe == "puppet" else 0
    page = build_recipe(
        recipe,
        PARAMS[recipe],
        _manifest(track=_track(), narration=narration),
        width=width,
        height=height,
    )
    html = page.html
    assert re.search(
        rf'<div id="root" data-composition-id="main" data-recipe="{recipe}" data-start="0"\s+'
        rf'data-duration="{page.duration_s:g}" data-width="{width}" data-height="{height}">',
        html,
    )
    assert '<script src="vendor/gsap.min.js"></script>' in html
    assert "gsap.timeline({paused:true})" in html
    assert "window.__timelines.main=tl;" in html
    assert 'class="clip"' in html
    assert '<audio id="track" src="assets/track.mp3"' in html
    assert remote_references(html) == []
    for banned in ("Math.random", "Date", "setTimeout", "setInterval", "requestAnimationFrame"):
        assert banned not in html
    assert len(html.encode()) < 100_000
    assert page.outline == outline_from_html(html)
    assert page.outline
    for asset in re.findall(r'(?:src|url\()"?(assets/[^"\)]+)', html):
        assert re.fullmatch(r"assets/[A-Za-z0-9][A-Za-z0-9._-]*", asset)


def test_unknown_recipe_and_bad_size_are_sentences() -> None:
    with pytest.raises(RecipeError, match="recipes are slideshow"):
        build_recipe("collage", {}, _manifest(), width=1920, height=1080)
    with pytest.raises(RecipeError, match="64 and 4096"):
        build_recipe("slideshow", {}, _manifest(), width=10, height=1080)


def test_unknown_params_are_refused_listing_the_valid_ones() -> None:
    with pytest.raises(RecipeError) as err:
        build_recipe("slideshow", {"speed": 2}, _manifest(), width=1920, height=1080)
    assert "does not take speed" in str(err.value)
    assert "cut_on" in str(err.value) and "transition" in str(err.value)
    with pytest.raises(RecipeError, match="does not take fit"):
        build_recipe("parallax", {"fit": "contain"}, _manifest(), width=1920, height=1080)
    with pytest.raises(RecipeError, match="must be an object"):
        build_recipe("slideshow", "x", _manifest(), width=1920, height=1080)  # type: ignore[arg-type]


def test_owner_text_is_escaped_everywhere() -> None:
    evil = '</script><script>alert(1)</script> & "q"'
    pages = [
        build_recipe(
            "slideshow", {"title": evil, "captions": [evil]}, _manifest(), width=640, height=360
        ),
        build_recipe("title_card", {"title": evil, "subtitle": evil}, None, width=640, height=360),
        build_recipe("lyrics", {"lines": [evil, "b"]}, None, width=640, height=360),
        build_recipe("spectrum", {"title": evil}, _manifest(track=_track()), width=640, height=360),
        build_recipe(
            "chart_story",
            {
                "steps": [
                    {"title": evil, "labels": [evil], "values": [1], "unit": "<i>&", "note": evil}
                ]
            },
            None,
            width=640,
            height=360,
        ),
    ]
    for page in pages:
        assert "<script>alert" not in page.html
        assert page.html.count("</script>") == 2  # gsap's tag and the page's own
        assert "&lt;/script&gt;" in page.html
        assert any(evil == s.get("text") for s in page.outline)


# --- duration -------------------------------------------------------------------------------


def test_length_follows_seconds_then_track_then_default() -> None:
    def length(recipe: str, params: dict[str, object], track: object = None) -> float:
        manifest = _manifest(track=track)  # type: ignore[arg-type]
        return build_recipe(recipe, params, manifest, width=640, height=360).duration_s

    assert length("slideshow", {"seconds": 30}) == 30
    assert length("slideshow", {"seconds": 30}, _track(90)) == 30
    assert length("slideshow", {}, _track(42.5)) == 42.5
    assert length("slideshow", {}) == 60
    assert length("parallax", {}) == 60
    assert length("lyrics", {"lines": ["a"]}) == 60
    assert length("title_card", {"title": "t"}) == 8
    assert length("chart_story", {"steps": STEPS}) == 12
    assert length("spectrum", {}, _track(30)) == 30
    # A long track is capped at three minutes unless seconds asks for more.
    assert length("slideshow", {}, _track(400)) == 180
    assert length("slideshow", {"seconds": 400}, _track(400)) == 400


def test_capped_track_fades_out_and_a_full_track_does_not() -> None:
    capped = build_recipe("slideshow", {}, _manifest(track=_track(400)), width=640, height=360)
    assert 'data-duration="180" data-volume="1" data-fade-out="2"' in capped.html
    full = build_recipe("slideshow", {}, _manifest(track=_track(40)), width=640, height=360)
    assert "data-fade-out" not in full.html


def test_a_video_longer_than_its_track_plays_it_again_back_to_back() -> None:
    page = build_recipe(
        "slideshow", {"seconds": 100}, _manifest(track=_track(40)), width=640, height=360
    )
    tags = re.findall(
        r'<audio id="(track\d*)"[^>]*data-start="([^"]*)" data-duration="([^"]*)"'
        r"([^>]*)>",
        page.html,
    )
    assert [(t, float(a), float(d)) for t, a, d, _ in tags] == [
        ("track", 0, 40),
        ("track2", 40, 40),
        ("track3", 80, 20),
    ]
    # Only the last play, cut short by the video's end, fades out; the joins are the mix's.
    assert [("data-fade-out" in rest) for *_, rest in tags] == [False, False, True]


def test_with_track_repeats_the_track_under_a_longer_page() -> None:
    page = (
        '<html><body><div id="root" data-composition-id="v" data-start="0"'
        ' data-duration="50" data-width="640" data-height="360"></div></body></html>'
    )
    out, added = with_track(page, {"track": {"name": "track.mp3", "duration_s": 30}})
    assert added
    assert re.findall(r'id="(track\d*)"', out) == ["track", "track2"]
    assert 'id="track2" src="assets/track.mp3" data-scene="track" data-asset="track.mp3"' in out
    assert 'data-start="30" data-duration="20"' in out


@pytest.mark.parametrize("bad", [4, 901, "60", True])
def test_seconds_out_of_range_is_a_sentence(bad: object) -> None:
    with pytest.raises(RecipeError, match="seconds must be"):
        build_recipe("slideshow", {"seconds": bad}, _manifest(), width=640, height=360)


def test_too_many_pictures_stretch_an_unasked_length_but_refuse_an_asked_one() -> None:
    page = build_recipe("slideshow", {}, _manifest(40, track=_track(30)), width=640, height=360)
    assert page.duration_s == 60
    with pytest.raises(RecipeError, match="need at least 60 s"):
        build_recipe("slideshow", {"seconds": 20}, _manifest(40), width=640, height=360)


def test_more_lyric_backgrounds_than_the_length_holds_is_a_sentence() -> None:
    # 41 backgrounds at 1.5 s each overrun the 60 s default; the cuts once went negative.
    def lyrics(n: int) -> str:
        params: dict[str, object] = {
            "lines": ["a", "b"],
            "background": [f"p{i + 1}.jpg" for i in range(n)],
        }
        return build_recipe("lyrics", params, _manifest(n), width=640, height=360).html

    with pytest.raises(RecipeError, match="41 backgrounds need at least 61.5 s"):
        lyrics(41)
    html = lyrics(40)
    assert 'data-asset="p40.jpg"' in html
    assert "-" not in "".join(re.findall(r'data-(?:start|duration)="([^"]*)"', html))


# --- cutting --------------------------------------------------------------------------------


def _cut_points(html: str, xf: float) -> list[float]:
    return [round(s + xf / 2, 3) for s in _starts(html, "picture")[1:]]


def test_slideshow_cuts_on_the_bar_with_a_confident_track() -> None:
    track = _track(40)
    page = build_recipe(
        "slideshow", {"transition": "cut"}, _manifest(4, track=track), width=640, height=360
    )
    starts = _starts(page.html, "picture")
    assert starts[0] == 0
    downbeats = track["downbeats"]
    assert isinstance(downbeats, list)
    assert all(s in downbeats for s in starts[1:])
    # Even shares of 40 s are 10, 20, 30; the nearest bars are 10.4, 20.4, 30.4.
    assert starts[1:] == [10.4, 20.4, 30.4]


def test_crossfades_are_centred_on_the_bar() -> None:
    page = build_recipe("slideshow", {}, _manifest(4, track=_track(40)), width=640, height=360)
    xf = float(re.search(r"const X=([\d.]+)", page.html).group(1))  # type: ignore[union-attr]
    assert 0 < xf <= 1.0
    assert _cut_points(page.html, xf) == [10.4, 20.4, 30.4]


def test_weak_downbeats_still_cut_on_the_bar_grid_and_no_track_cuts_evenly() -> None:
    # A four-on-the-floor track hides which beat opens the bar, but every bar line is a beat.
    track = _track(40, confidence=0.2)
    weak = build_recipe(
        "slideshow", {"transition": "cut"}, _manifest(4, track=track), width=640, height=360
    )
    starts = _starts(weak.html, "picture")
    assert starts[0] == 0
    bars = cast("list[float]", track["downbeats"])
    assert all(any(abs(s - d) < 0.01 for d in bars) for s in starts[1:])
    none = build_recipe("slideshow", {"transition": "cut"}, _manifest(3), width=640, height=360)
    assert _starts(none.html, "picture") == [0, 20, 40]


def test_cut_on_beat_and_four_bars() -> None:
    track = _track(40)
    beat = build_recipe(
        "slideshow",
        {"transition": "cut", "cut_on": "beat"},
        _manifest(4, track=track),
        width=640,
        height=360,
    )
    beats = track["beats"]
    assert isinstance(beats, list)
    assert all(s in beats for s in _starts(beat.html, "picture")[1:])
    four = build_recipe(
        "slideshow",
        {"transition": "cut", "cut_on": "4bars"},
        _manifest(3, track=track),
        width=640,
        height=360,
    )
    assert _starts(four.html, "picture")[1:] == [10.4, 20.4]


def test_cut_on_bar_without_a_track_is_a_sentence() -> None:
    with pytest.raises(RecipeError, match="cut_on bar needs a track"):
        build_recipe("slideshow", {"cut_on": "bar"}, _manifest(), width=640, height=360)


def test_shots_stay_at_least_a_second_and_a_half_on_a_sparse_grid() -> None:
    page = build_recipe(
        "slideshow",
        {"transition": "cut", "cut_on": "4bars"},
        _manifest(12, track=_track(30)),
        width=640,
        height=360,
    )
    starts = _starts(page.html, "picture") + [30.0]
    assert all(b - a >= 1.5 - 1e-6 for a, b in zip(starts, starts[1:], strict=False))


def test_order_and_captions() -> None:
    page = build_recipe(
        "slideshow",
        {"order": ["p3.jpg", "p1.jpg"], "captions": {"p1.jpg": "Quorra"}},
        _manifest(4),
        width=640,
        height=360,
    )
    shots = [s for s in page.outline if s["what"] == "picture"]
    assert [s["asset"] for s in shots] == ["p3.jpg", "p1.jpg"]
    assert "text" not in shots[0] and shots[1]["text"] == "Quorra"


@pytest.mark.parametrize(
    ("params", "message"),
    [
        ({"order": ["p9.jpg"]}, "does not have"),
        ({"order": "p1.jpg"}, "list of manifest names"),
        ({"order": ["p1.jpg", "p1.jpg"]}, "twice"),
        ({"captions": ["a"] * 9}, "one per shot"),
        ({"captions": {"p9.jpg": "x"}}, "not in the order"),
        ({"captions": [3]}, "text or null"),
        ({"captions": {"p1.jpg": 3}}, "text or null"),
        ({"captions": "x"}, "aligned with order"),
        ({"captions": ["x" * 400]}, "over 300"),
        ({"transition": "wipe"}, "transition must be one of"),
        ({"beat_pulse": "yes"}, "true or false"),
        ({"title": 5}, "title must be text"),
        ({"title": "x" * 200}, "shorten it"),
        ({"narration": True}, "no narration lines"),
    ],
)
def test_slideshow_param_errors(params: dict[str, object], message: str) -> None:
    with pytest.raises(RecipeError, match=message):
        build_recipe("slideshow", params, _manifest(4), width=640, height=360)


def test_slideshow_needs_pictures() -> None:
    with pytest.raises(RecipeError, match="video_assets"):
        build_recipe("slideshow", {}, None, width=640, height=360)


@pytest.mark.parametrize("transition", ["crossfade", "cut", "push", "zoom"])
@pytest.mark.parametrize("motion", ["none", "gentle", "strong", "pan"])
def test_transitions_and_motion_build(transition: str, motion: str) -> None:
    for recipe in ("slideshow", "parallax"):
        page = build_recipe(
            recipe,
            {"transition": transition, "motion": motion, "beat_pulse": True},
            _manifest(3, track=_track()),
            width=640,
            height=360,
        )
        assert f"T='{transition}'" in page.html
        assert "beatPhase" in page.html


def test_slideshow_fit_contain_and_clips() -> None:
    manifest = _manifest(2)
    manifest["clips"] = [{"name": "c1.mp4", "sha256": "e" * 64, "duration_s": 5.0}]
    page = build_recipe("slideshow", {"fit": "contain"}, manifest, width=640, height=360)
    assert 'class="c"' in page.html and "background-image:url(assets/p1.jpg)" in page.html
    assert '<video id="v2" src="assets/c1.mp4" muted' in page.html
    assert [s["what"] for s in page.outline] == ["picture", "picture", "clip"]
    assert page.outline[-1]["asset"] == "c1.mp4"


def test_sixty_shots_stay_compact() -> None:
    manifest = _manifest(60)
    page = build_recipe(
        "slideshow",
        {"captions": [f"shot {i}" for i in range(60)], "title": "A year"},
        manifest,
        width=1920,
        height=1080,
    )
    assert len(page.html.encode()) < 60_000
    assert len([s for s in page.outline if s["what"] == "picture"]) == 60


def test_the_same_params_build_the_same_page() -> None:
    a = build_recipe("parallax", {}, _manifest(5, track=_track()), width=640, height=360)
    b = build_recipe("parallax", {}, _manifest(5, track=_track()), width=640, height=360)
    assert a.html == b.html


# --- narration ------------------------------------------------------------------------------


def test_narration_plays_at_its_suggested_start_and_leaves_the_duck_to_the_mix() -> None:
    # The video runs the track's 40 s, the length video_assets placed the lines over.
    page = build_recipe(
        "slideshow",
        {},
        _manifest(4, track=_track(), narration=3),
        width=640,
        height=360,
    )
    assert _starts(page.html, "narration") == [4.0, 12.0, 20.0]
    assert 'data-audio-group="voiceover"' in page.html
    # The duck is measured and written at build time (video.mix), not guessed here.
    assert "data-automation=" not in page.html
    off = build_recipe(
        "slideshow",
        {"narration": False},
        _manifest(4, track=_track(), narration=2),
        width=640,
        height=360,
    )
    assert "n1.wav" not in off.html and "data-automation" not in off.html


def test_narration_past_asked_seconds_is_refused_never_dropped() -> None:
    # Three 2 s lines need 6.5 s one after another: seconds=5 would cut one off.
    with pytest.raises(RecipeError, match=r"needs 6.5 s.*seconds=5; give at least 8"):
        build_recipe(
            "slideshow",
            {"seconds": 5},
            _manifest(4, track=_track(), narration=3),
            width=640,
            height=360,
        )
    # The third line runs to 22 s, but seconds=20 holds all three placed again.
    page = build_recipe(
        "slideshow",
        {"seconds": 20},
        _manifest(4, track=_track(), narration=3),
        width=640,
        height=360,
    )
    lines = [s for s in page.outline if s["what"] == "narration"]
    assert len(lines) == 3 and all(float(str(s["end_s"])) <= 20.0 for s in lines)
    long_lines = _manifest(0, narration=2)
    for line in long_lines["narration"]:  # type: ignore[union-attr]
        line["duration_s"] = 5.0
    with pytest.raises(RecipeError, match="seconds=10"):
        build_recipe(
            "chart_story", {"steps": STEPS, "seconds": 10}, long_lines, width=640, height=360
        )


def test_an_untold_length_covers_the_narration_with_or_without_a_track() -> None:
    # Ten lines end at 78 s: past the 60 s default with no track, and past a 40 s track.
    for track in (None, _track(40.0)):
        page = build_recipe(
            "slideshow", {}, _manifest(4, track=track, narration=10), width=640, height=360
        )
        assert page.duration_s == 79.0
        assert len(_starts(page.html, "narration")) == 10
    short = build_recipe("slideshow", {}, _manifest(4, narration=1), width=640, height=360)
    assert short.duration_s == 60.0


def test_chart_story_takes_narration() -> None:
    page = build_recipe(
        "chart_story", {"steps": STEPS}, _manifest(0, narration=1), width=640, height=360
    )
    assert [s["what"] for s in page.outline].count("narration") == 1


# --- title_card -----------------------------------------------------------------------------


@pytest.mark.parametrize("style", ["clean", "bold", "cinematic"])
@pytest.mark.parametrize("background", [None, "p1.jpg", "#203040", "rgb(10, 20, 30)"])
def test_title_card_styles_and_backgrounds(style: str, background: str | None) -> None:
    params: dict[str, object] = {"title": "Hello there", "style": style}
    if background:
        params["background"] = background
    page = build_recipe("title_card", params, _manifest(2), width=640, height=360)
    assert page.outline[-1]["text"] == "Hello there"
    if background == "p1.jpg":
        assert page.outline[0] == {
            "start_s": 0.0,
            "end_s": 8.0,
            "what": "background",
            "asset": "p1.jpg",
        }


@pytest.mark.parametrize(
    ("params", "message"),
    [
        ({}, "needs title"),
        ({"title": "   "}, "needs title"),
        ({"title": "t", "background": "url(x)"}, "picture in the manifest"),
        ({"title": "t", "background": "p9.jpg"}, "picture in the manifest"),
        ({"title": "t", "style": "loud"}, "style must be one of"),
    ],
)
def test_title_card_errors(params: dict[str, object], message: str) -> None:
    with pytest.raises(RecipeError, match=message):
        build_recipe("title_card", params, _manifest(1), width=640, height=360)


# --- lyrics ---------------------------------------------------------------------------------


def test_untimed_lyrics_land_on_bars() -> None:
    track = _track(40)
    page = build_recipe(
        "lyrics",
        {"lines": ["a", "b", "c", "d"]},
        _manifest(0, track=track),
        width=640,
        height=360,
    )
    starts = _starts(page.html, "line")
    downbeats = track["downbeats"]
    assert isinstance(downbeats, list)
    assert starts == sorted(starts)
    assert all(s in downbeats for s in starts)


def test_lyrics_without_a_track_spread_evenly_and_keep_timed_lines() -> None:
    page = build_recipe(
        "lyrics",
        {"lines": ["a", "b", {"text": "c", "at": 30}, "d"], "seconds": 40},
        None,
        width=640,
        height=360,
    )
    assert _starts(page.html, "line") == [1.0, 15.5, 30.0, 35.0]


@pytest.mark.parametrize("style", ["clean", "bold", "cinematic"])
def test_lyrics_styles_and_picture_backgrounds(style: str) -> None:
    page = build_recipe(
        "lyrics",
        {"lines": ["a b c"], "style": style, "background": ["p1.jpg", "p2.jpg"]},
        _manifest(2, track=_track()),
        width=640,
        height=360,
    )
    assert [s["asset"] for s in page.outline if s["what"] == "background"] == [
        "p1.jpg",
        "p2.jpg",
    ]
    single = build_recipe(
        "lyrics", {"lines": ["a"], "background": "p1.jpg"}, _manifest(1), width=640, height=360
    )
    assert "assets/p1.jpg" in single.html


@pytest.mark.parametrize(
    ("params", "message"),
    [
        ({}, "needs lines"),
        ({"lines": []}, "needs lines"),
        ({"lines": ["a"] * 301}, "at most 300"),
        ({"lines": [""]}, "has no text"),
        ({"lines": [{"text": "a", "at": "x"}]}, "number of seconds"),
        ({"lines": [{"text": "a", "at": 70}]}, "past the video's end"),
        ({"lines": [{"text": "a", "at": 9}, {"text": "b", "at": 3}]}, "not after"),
        ({"lines": ["x" * 301]}, "split it"),
        ({"lines": ["a"] * 120}, "under a second"),
        ({"lines": ["a"], "background": "p9.jpg"}, "name pictures"),
    ],
)
def test_lyrics_errors(params: dict[str, object], message: str) -> None:
    with pytest.raises(RecipeError, match=message):
        build_recipe("lyrics", params, _manifest(1), width=640, height=360)


# --- spectrum -------------------------------------------------------------------------------


@pytest.mark.parametrize("style", ["bars", "ring", "wave"])
def test_spectrum_reads_jbaudio_bands(style: str) -> None:
    page = build_recipe(
        "spectrum",
        {"style": style, "color": "teal", "background": "p1.jpg"},
        _manifest(1, track=_track()),
        width=640,
        height=360,
    )
    assert "A.bandsAt(" in page.html and "window.JBAudio" in page.html
    assert "tl.eventCallback('onUpdate'" in page.html
    assert f"ST='{style}'" in page.html and '"teal"' in page.html


def test_spectrum_errors() -> None:
    with pytest.raises(RecipeError, match="needs a track"):
        build_recipe("spectrum", {}, _manifest(1), width=640, height=360)
    with pytest.raises(RecipeError, match="CSS color"):
        build_recipe(
            "spectrum", {"color": "red;}"}, _manifest(track=_track()), width=640, height=360
        )


# --- chart_story ----------------------------------------------------------------------------


def test_chart_story_steps_and_units() -> None:
    page = build_recipe("chart_story", {"steps": STEPS}, None, width=640, height=360)
    charts = [s for s in page.outline if s["what"] == "chart"]
    assert [c["text"] for c in charts] == ["Books", "Share"]
    assert charts[0]["start_s"] == 0
    assert 'data-unit=" books"' in page.html and 'data-unit="%"' in page.html
    assert page.html.count("<rect ") == 5


@pytest.mark.parametrize(
    ("steps", "message"),
    [
        (None, "needs steps"),
        (["x"], "must be an object"),
        (
            [{"title": "t", "labels": ["a"], "values": [1], "colour": "red"}],
            "has colour",  # spelling-ok
        ),
        ([{"labels": "a", "values": [1]}], "labels must be a list"),
        ([{"labels": ["a"], "values": ["1"]}], "list of numbers"),
        ([{"labels": ["a", "b"], "values": [1]}], "one value per label"),
        ([{"labels": ["a"] * 13, "values": [1] * 13}], "over 12 bars"),
        ([{"labels": ["a"], "values": [-1]}], "zero or more"),
        ([{"labels": ["a"], "values": [1], "note": 5}], "note must be text"),
        ([{"labels": ["a"], "values": [1]}] * 21, "at most 20"),
    ],
)
def test_chart_story_errors(steps: object, message: str) -> None:
    with pytest.raises(RecipeError, match=message):
        build_recipe("chart_story", {"steps": steps}, None, width=640, height=360)


def test_chart_story_length_floor() -> None:
    with pytest.raises(RecipeError, match="give more seconds"):
        build_recipe("chart_story", {"steps": STEPS * 2, "seconds": 6}, None, width=640, height=360)
    page = build_recipe(
        "chart_story", {"steps": STEPS * 2}, _manifest(0, track=_track(8)), width=640, height=360
    )
    assert page.duration_s == 12


# --- outline and nearest recipe for free-form pages -----------------------------------------

FREE = """<!doctype html><html><head><script src="vendor/gsap.min.js"></script></head><body>
<div id="root" data-composition-id="main" data-start="0" data-duration="12" data-width="640"
 data-height="360">
 <section id="a" class="clip" data-start="0" data-duration="4"><img src="assets/p1.jpg">
   <h1>Hello <b>world</b></h1></section>
 <section id="b" class="clip" data-start="4" data-duration="8"><img src="assets/p2.jpg"></section>
 <audio src="assets/track.mp3" data-start="0"></audio>
 <br><p>loose text</p>
</div><script>const tl = gsap.timeline({paused: true});</script></body></html>"""


def test_outline_of_a_free_form_page() -> None:
    assert outline_from_html(FREE) == [
        {
            "start_s": 0.0,
            "end_s": 4.0,
            "what": "section#a",
            "asset": "p1.jpg",
        },
        {"start_s": 0.0, "end_s": 12.0, "what": "audio", "asset": "track.mp3"},
        {"start_s": 4.0, "end_s": 12.0, "what": "section#b", "asset": "p2.jpg"},
    ]
    assert "Hello" not in str(outline_from_html(FREE))
    labelled = outline_from_html(
        f'<div data-start="0" data-duration="2" data-text="{"word " * 60}">body text</div>'
    )
    assert labelled[0]["text"] == ("word " * 16).strip()
    assert "body" not in str(labelled)
    assert outline_from_html("<p>nothing timed</p>") == []
    assert outline_from_html('<div data-start="x"></div><div data-start="2"></div>') == [
        {"start_s": 2.0, "end_s": 2.0, "what": "div"}
    ]


@pytest.mark.parametrize("recipe", RECIPES)
def test_nearest_recipe_of_a_recipe_page_is_itself(recipe: str) -> None:
    manifest = _manifest(track=_track(), narration=2 if recipe == "puppet" else 0)
    page = build_recipe(recipe, PARAMS[recipe], manifest, width=640, height=360)
    assert nearest_recipe(page.html) == recipe


def test_nearest_recipe_of_free_form_pages() -> None:
    assert nearest_recipe(FREE) == "slideshow"
    assert nearest_recipe(FREE.replace("<img", "<i").replace("blur(", "")) in RECIPES
    assert nearest_recipe("<svg><rect/><rect/><rect/></svg>") == "chart_story"
    assert nearest_recipe("<script>JBAudio.bandsAt(t)</script>") == "spectrum"
    para = FREE.replace("<h1>", '<h1 style="filter:blur(4px)" class="parallax">')
    assert nearest_recipe(para) == "parallax"
    lines = "".join(
        f'<div class="clip" data-start="{i}" data-duration="1">line {i}</div>' for i in range(4)
    )
    assert nearest_recipe(lines) == "lyrics"
    assert nearest_recipe("<h1>Title</h1>") == "title_card"


def _clip_manifest(clip_s: float, pictures: int = 2) -> dict[str, object]:
    manifest = _manifest(pictures)
    manifest["clips"] = [
        {"name": "c1.mp4", "sha256": "e" * 64, "media_type": "video/mp4", "duration_s": clip_s}
    ]
    return manifest


@pytest.mark.parametrize("order", [["p1.jpg", "p2.jpg", "c1.mp4"], ["c1.mp4", "p1.jpg", "p2.jpg"]])
def test_a_clip_is_timed_itself_inside_an_untimed_wrapper(order: list[str]) -> None:
    page = build_recipe(
        "slideshow",
        {"order": order, "captions": {"c1.mp4": "Splash"}},
        _clip_manifest(5.0),
        width=640,
        height=360,
    )
    i = order.index("c1.mp4")
    wrapper = re.search(rf'<div id="s{i}"[^>]*>', page.html)
    assert wrapper is not None and "data-start" not in wrapper.group(0)
    video = re.search(rf'<video id="v{i}"[^>]*>', page.html)
    assert video is not None and 'data-start="' in video.group(0)
    assert 'data-scene="clip"' in video.group(0) and 'data-text="Splash"' in video.group(0)
    (clip,) = [s for s in page.outline if s["what"] == "clip"]
    assert clip["asset"] == "c1.mp4" and clip["text"] == "Splash"


def test_a_clips_shot_is_no_longer_than_the_clip() -> None:
    page = build_recipe("slideshow", {}, _clip_manifest(5.0), width=640, height=360)
    (clip,) = [s for s in page.outline if s["what"] == "clip"]
    assert float(str(clip["end_s"])) - float(str(clip["start_s"])) <= 5.0
    pictures = [s for s in page.outline if s["what"] == "picture"]
    # The 60 s the clip does not fill goes to the two pictures.
    assert all(float(str(s["end_s"])) - float(str(s["start_s"])) > 25 for s in pictures)
    assert page.duration_s == 60.0
    only = _clip_manifest(5.0, pictures=0)
    alone = build_recipe("slideshow", {}, only, width=640, height=360)
    assert alone.duration_s == 5.0
    with pytest.raises(RecipeError, match="clips run 5.0 s in all"):
        build_recipe("slideshow", {"seconds": 30}, only, width=640, height=360)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -float("inf")])
def test_non_finite_numbers_are_refused(bad: float) -> None:
    with pytest.raises(RecipeError, match="line 1's at must be a number"):
        build_recipe(
            "lyrics", {"lines": [{"text": "a", "at": bad}]}, _manifest(0), width=640, height=360
        )
    with pytest.raises(RecipeError, match="seconds must be a number"):
        build_recipe("slideshow", {"seconds": bad}, _manifest(2), width=640, height=360)


def _clip_only(clip_s: float, line_s: float, line_at: float) -> dict[str, object]:
    manifest = _clip_manifest(clip_s, pictures=0)
    manifest["narration"] = [
        {
            "name": "n1.wav",
            "sha256": "d" * 64,
            "text": "a line",
            "duration_s": line_s,
            "suggested_start_s": line_at,
        }
    ]
    return manifest


def test_a_slideshow_too_short_for_its_narration_is_refused_never_trimmed() -> None:
    # One 5 s clip cannot hold a 6 s line: the video is not stretched past the clip, and the
    # line is not cut to fit.
    with pytest.raises(RecipeError, match=r"add pictures.*narration=false"):
        build_recipe("slideshow", {}, _clip_only(5.0, 6.0, 1.0), width=640, height=360)
    # A line that fits the clip's length plays whole, placed again inside it.
    page = build_recipe("slideshow", {}, _clip_only(5.0, 3.0, 4.0), width=640, height=360)
    assert page.duration_s == 5.0
    (line,) = [s for s in page.outline if s["what"] == "narration"]
    assert float(str(line["end_s"])) - float(str(line["start_s"])) == 3.0
    assert float(str(line["end_s"])) <= 5.0


def _spread(track_s: float, durations: list[float]) -> dict[str, object]:
    """A manifest as video_assets leaves it: the lines spread over min(track, 180 s)."""
    from jbrain.video import narration

    track = _track(track_s)
    manifest = _manifest(4, track=track)
    starts = narration.suggest_starts(
        durations,
        total_s=min(track_s, 180.0),
        beats=track["beats"],  # type: ignore[arg-type]
        downbeats=track["downbeats"],  # type: ignore[arg-type]
        confidence=0.9,
    )
    manifest["narration"] = [
        {
            "name": f"n{i + 1}.wav",
            "sha256": "d" * 64,
            "text": f"line {i + 1}",
            "duration_s": d,
            "suggested_start_s": s,
        }
        for i, (d, s) in enumerate(zip(durations, starts, strict=True))
    ]
    return manifest


def test_asked_seconds_places_the_narration_again_inside_them() -> None:
    # A 3-minute song spreads two lines to about 43 s and 133 s; a 30 s slideshow speaks both.
    page = build_recipe(
        "slideshow", {"seconds": 30}, _spread(180.0, [2.5, 3.0]), width=640, height=360
    )
    assert page.duration_s == 30.0
    lines = [s for s in page.outline if s["what"] == "narration"]
    assert [float(str(s["end_s"])) - float(str(s["start_s"])) for s in lines] == [2.5, 3.0]
    assert all(float(str(s["end_s"])) <= 30.0 for s in lines)
    bars = [round(0.4 + i * BAR, 3) for i in range(80)]
    assert all(float(str(s["start_s"])) in bars for s in lines)
    # Only lines that cannot fit together are refused.
    with pytest.raises(RecipeError, match=r"needs 8.8 s.*seconds=8; give at least 10"):
        build_recipe("slideshow", {"seconds": 8}, _spread(180.0, [4.5, 4.0]), width=640, height=360)


def test_a_lone_clip_runs_its_whole_length() -> None:
    alone = build_recipe("slideshow", {}, _clip_manifest(5.0, pictures=0), width=640, height=360)
    assert alone.duration_s == 5.0
    with pytest.raises(RecipeError, match=r"clips run 3.0 s in all.*at least 5 s"):
        build_recipe("slideshow", {}, _clip_manifest(3.0, pictures=0), width=640, height=360)


@pytest.mark.parametrize("transition", ["cut", "crossfade", "push", "zoom"])
def test_a_clip_shot_shows_only_inside_its_own_time(transition: str) -> None:
    page = build_recipe(
        "slideshow",
        {
            "order": ["p1.jpg", "c1.mp4", "p2.jpg"],
            "transition": transition,
            "captions": {"c1.mp4": "Splash"},
        },
        _clip_manifest(5.0),
        width=640,
        height=360,
    )
    (clip,) = [s for s in page.outline if s["what"] == "clip"]
    shots = re.search(r"S=(\[\[.*?\]\]),", page.html)
    assert shots is not None
    data = __import__("json").loads(shots.group(1))
    # The untimed wrapper is hidden from 0, shown at the clip's start, hidden at its end.
    assert data[1][4] == pytest.approx(float(str(clip["end_s"])))
    assert data[0][4] == -1 and data[2][4] == -1
    assert "if(s[0]>0){gsap.set(q,{autoAlpha:0});tl.set(q,{autoAlpha:1},s[0]);}" in page.html
    assert "tl.set(q,{autoAlpha:0},s[4])" in page.html


@pytest.mark.parametrize(
    ("color", "pair"),
    [
        ("purple and cyan", ("purple", "cyan")),
        ("#a855f7 to #22d3ee", ("#a855f7", "#22d3ee")),
        ("rgb(1, 2, 3), teal", ("rgb(1, 2, 3)", "teal")),
        (["red", "blue"], ("red", "blue")),
        ("teal", ("teal", "teal")),
    ],
)
def test_spectrum_blends_two_colors_the_owner_names(color: object, pair: tuple[str, str]) -> None:
    # On the box Jerv was refused twice for "purple and cyan" before settling on one.
    page = build_recipe(
        "spectrum", {"color": color}, _manifest(track=_track()), width=640, height=360
    )
    assert f'"{pair[0]}"' in page.html and f'"{pair[1]}"' in page.html


@pytest.mark.parametrize("color", ["red, green, blue", "linear-gradient(red, blue)", ""])
def test_spectrum_refuses_what_is_not_one_or_two_colors(color: str) -> None:
    with pytest.raises(RecipeError, match="one or two CSS colors"):
        build_recipe("spectrum", {"color": color}, _manifest(track=_track()), width=640, height=360)


def _shot_data(html: str) -> list[list[object]]:
    return json.loads(html.split("S=", 1)[1].split(",Z=", 1)[0])


def test_crossfade_s_sets_the_blend_length() -> None:
    page = build_recipe(
        "slideshow",
        {"crossfade_s": 4, "cut_on": "even", "seconds": 40},
        _manifest(4, track=_track()),
        width=640,
        height=360,
    )
    assert "const X=4," in page.html
    starts = [s[0] for s in _shot_data(page.html)]
    # The blend is centered on each 10 s cut, so the next shot starts 2 s before it.
    assert starts == [0.0, 8.0, 18.0, 28.0]


@pytest.mark.parametrize(
    ("params", "message"),
    [
        ({"crossfade_s": 9}, "between 0.2 and 8"),
        ({"crossfade_s": "long"}, "crossfade_s must be a number"),
        ({"crossfade_s": 2, "transition": "cut"}, "leave it out for transition cut"),
        ({"crossfade_s": 8, "seconds": 20, "cut_on": "even"}, "over half the shortest shot"),
    ],
)
def test_crossfade_s_errors(params: dict[str, object], message: str) -> None:
    with pytest.raises(RecipeError, match=message):
        build_recipe("slideshow", params, _manifest(4), width=640, height=360)


def test_motion_pan_slides_without_zooming() -> None:
    page = build_recipe(
        "slideshow", {"motion": "pan"}, _manifest(4, track=_track()), width=640, height=360
    )
    moves = [s[2] for s in _shot_data(page.html)]
    for m in moves:
        assert isinstance(m, list)
        assert m[0] == m[3] == 1.14
        # One direction throughout, and no further than the scale leaves room for.
        assert m[4] > 0 > m[1]
        assert abs(m[4]) <= (1.14 - 1) / 2 * 100
    assert "Z=0," in page.html
    parallax = build_recipe(
        "parallax", {"motion": "pan"}, _manifest(4, track=_track()), width=640, height=360
    )
    assert "Z=0," in parallax.html and "scale:1+.07*Z" in parallax.html
    gentle = build_recipe("slideshow", {}, _manifest(4), width=640, height=360)
    assert "Z=1," in gentle.html


def test_crossfade_s_with_push_and_clips() -> None:
    manifest = _manifest(1)
    manifest["clips"] = [
        {"name": f"c{i}.mp4", "sha256": "e" * 64, "duration_s": 6.0} for i in range(3)
    ]
    page = build_recipe(
        "slideshow",
        {"crossfade_s": 2, "transition": "push", "cut_on": "even"},
        manifest,
        width=640,
        height=360,
    )
    assert "const X=2," in page.html and "T='push'" in page.html
    # No clip's shot outlasts the clip, with half a blend counted on each blended side.
    for shot in _shot_data(page.html)[1:]:
        assert cast(float, shot[1]) <= 6.0


def _song(name: str, duration: float, body: tuple[float, float] | None = None) -> dict[str, object]:
    song = {**_track(duration), "name": name}
    song.pop("audio_data_sha256")
    if body is not None:
        song["body_s"] = list(body)
    return song


def test_songs_after_the_track_play_in_turn_then_round_again() -> None:
    manifest = _manifest(track=_track(40))
    manifest["more_tracks"] = [_song("track2.flac", 30)]
    page = build_recipe("slideshow", {"seconds": 120}, manifest, width=640, height=360)
    plays = re.findall(r'<audio id="track\d*" src="assets/([^"]*)"', page.html)
    assert plays == ["track.mp3", "track2.flac", "track.mp3", "track2.flac"]


def test_an_untold_length_runs_through_every_song_less_their_fades() -> None:
    manifest = _manifest(track={**_track(100), "body_s": [5.0, 90.0]})
    manifest["more_tracks"] = [_song("track2.flac", 80, (6.0, 70.0))]
    page = build_recipe("slideshow", {}, manifest, width=640, height=360)
    # The first song up to its fade-out, the second from its fade-in to its end, less the
    # crossfade between them, a bar of each and a second for the mix moving it onto the bar.
    assert page.duration_s == pytest.approx(90 + (80 - 6) - (4 + 2 * 240 / 96 + 1))


def test_a_title_card_stays_on_the_first_song() -> None:
    manifest = _manifest(track=_track(100))
    manifest["more_tracks"] = [_song("track2.flac", 200)]
    card = build_recipe("title_card", {"title": "Hi"}, manifest, width=640, height=360)
    assert card.duration_s == 100


def test_a_visualizer_plays_through_every_song() -> None:
    """Its bars read the master out of every song now (`video.master`), so two takes asked for
    back to back both play (owner, 2026-12-29), not only the first."""
    manifest = _manifest(track=_track(100))
    manifest["more_tracks"] = [_song("track2.flac", 200)]
    page = build_recipe("spectrum", {}, manifest, width=640, height=360)
    plays = re.findall(r'<audio id="track\d*" src="assets/([^"]*)"', page.html)
    assert plays == ["track.mp3", "track2.flac"] and page.duration_s > 200


def test_an_unplayable_song_is_left_out_and_the_track_still_plays_first() -> None:
    manifest = _manifest(track=_track(40))
    manifest["more_tracks"] = [{"name": "track2.mp3"}, _song("track3.flac", 30)]
    page = build_recipe("slideshow", {"seconds": 70}, manifest, width=640, height=360)
    plays = re.findall(r'<audio id="track\d*" src="assets/([^"]*)"', page.html)
    assert plays == ["track.mp3", "track3.flac"]


def test_the_puppet_recipe_refuses_lines_spoken_in_another_voice() -> None:
    manifest = _manifest(narration=2)
    for line in cast(list[dict[str, Any]], manifest["narration"]):
        line["voice"] = "kokoro-af_heart"
    with pytest.raises(RecipeError, match="voice_of"):
        build_recipe("puppet", PARAMS["puppet"], manifest, width=1280, height=720)
