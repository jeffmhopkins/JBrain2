"""`jbrain.video.page_root`: the one reader of a page's composition root. Every quoting HTML
allows, a root in a comment skipped, text inside a value never taken for an attribute, and the
canonical rewrite that lets the sidecar's double-quote-only reader agree."""

from __future__ import annotations

import time
from collections.abc import Callable

import pytest

from jbrain.video import page_root


@pytest.mark.parametrize(
    "tag",
    [
        '<div data-composition-id="v" data-duration="42.5" data-width="1080" data-height="1920">',
        "<div data-composition-id='v' data-duration='42.5' data-width='1080' data-height='1920'>",
        "<div data-composition-id=v data-duration=42.5 data-width=1080 data-height=1920>",
        '<div data-width=1080 data-height="1920" data-duration=\'42.5\' data-composition-id="v">',
        "<section data-composition-id=v data-duration = 42.5 data-width=1080 data-height=1920/>",
    ],
)
def test_every_quoting_reads_the_same(tag: str) -> None:
    page = f"<html><body>{tag}</div></body></html>"
    assert page_root.declared_seconds(page) == 42.5
    assert page_root.declared_size(page) == (1080, 1920)


def test_a_root_in_a_comment_or_template_is_not_the_pages() -> None:
    page = (
        '<!-- <div data-composition-id="old" data-duration="5"> -->'
        '<template><div data-composition-id="t" data-duration="6"></div></template>'
        '<div data-composition-id="main" data-duration="30"></div>'
    )
    root = page_root.find_root(page)
    assert root is not None and root.attrs["data-composition-id"] == "main"
    assert root.seconds() == 30.0
    assert page[root.start : root.end] == root.tag


def test_text_inside_a_value_is_never_an_attribute() -> None:
    page = (
        '<div title="a > data-duration=9 data-width=2" data-composition-id="v"'
        ' data-duration="12"></div>'
    )
    root = page_root.find_root(page)
    assert root is not None
    assert root.seconds() == 12.0 and "data-width" not in root.attrs


@pytest.mark.parametrize(
    ("page", "seconds", "size"),
    [
        ("<div>", None, None),
        ('<div data-composition-id="v">', None, None),
        ('<div data-composition-id="v" data-duration="soon" data-width="1.5e3">', None, None),
        ('<div data-composition-id="v" data-duration="inf" data-width="10">', None, None),
    ],
)
def test_what_is_not_declared_reads_as_none(
    page: str, seconds: float | None, size: tuple[int, int] | None
) -> None:
    assert page_root.declared_seconds(page) == seconds
    assert page_root.declared_size(page) == size


def test_the_canonical_root_is_double_quoted_and_keeps_the_rest() -> None:
    page = (
        "<body><div id=r data-composition-id='v' class=\"a b\" data-duration='600'"
        " data-width=1920 data-height='1080' title='x > y'><p>hi</p></div></body>"
    )
    out = page_root.canonical_root(page)
    assert out.startswith(
        '<body><div data-composition-id="v" data-duration="600" data-width="1920"'
        ' data-height="1080" id=r class="a b" title=\'x > y\'><p>hi</p></div></body>'
    )
    # Read as the sidecar reads a page's length (deploy/videorender/server.py video_seconds).
    assert 'data-composition-id="v" data-duration="600"' in out
    root = page_root.find_root(out)
    assert root is not None and (root.seconds(), root.size()) == (600.0, (1920, 1080))
    assert page_root.canonical_root("<div>no root</div>") == "<div>no root</div>"


_SHAPES: dict[str, Callable[[int], str]] = {
    "open-tag": lambda n: "<" + "a" * (2 * n),
    "comments": lambda n: "<!--" * (n // 2),
    "templates": lambda n: "<template" * (n // 5),
    "tags": lambda n: "<a" * n,
    "dquotes": lambda n: '<a "' * (n // 2),
    "squotes": lambda n: "<a '" * (n // 2),
    "names": lambda n: " data-composition-id" * (n // 10),
    "refs": lambda n: "<a data-composition-id-x " * (n // 12),
    "attrs": lambda n: "<div " + "x=1 " * (n // 2),
    "root": lambda n: "<div data-composition-id " + "x='>' " * (n // 7) + ">",
    "repeats": lambda n: "<div data-composition-id " + "data-width=1 " * (n // 10) + ">",
}


def _seconds(read: Callable[[str], object], page: str) -> float:
    """The best of three reads: a busy runner (pytest -n 8) only ever adds time, so the
    fastest read is the nearest to the scan's own cost."""
    best = float("inf")
    for _ in range(3):
        started = time.perf_counter()
        read(page)
        best = min(best, time.perf_counter() - started)
    return best


@pytest.mark.parametrize("shape", list(_SHAPES))
def test_a_pathological_page_reads_in_linear_time(shape: str) -> None:
    # Pages run to 2 MB and are read on the api's event loop: a backtracking scan took 4.9 s
    # over 16 000 openers and grew fourfold per doubling. Judged by growth rather than a
    # wall-clock limit a slow runner would trip: four times the page is ~4x the time when
    # linear and ~16x when quadratic, so 10x leaves noise room and still catches the latter.
    build = _SHAPES[shape]
    small_page, large_page = build(250_000), build(1_000_000)
    for read in (page_root.find_root, page_root.canonical_root):
        small, large = _seconds(read, small_page), _seconds(read, large_page)
        assert large < 10 * small + 0.05, (shape, small, large)


def test_a_root_after_a_quote_that_never_closes_is_still_found() -> None:
    page = "<img alt=don't><div data-composition-id=v data-duration=3></div>"
    assert page_root.declared_seconds(page) == 3.0


def test_an_unclosed_comment_hides_the_rest() -> None:
    assert page_root.find_root('<!-- <div data-composition-id="v">') is None


def test_a_longer_name_is_not_the_root() -> None:
    page = '<i data-composition-id-ref="x"></i><div data-composition-id="v" data-duration="4">'
    root = page_root.find_root(page)
    assert root is not None and root.attrs["data-composition-id"] == "v"
    assert root.seconds() == 4.0
    assert page_root.find_root('<i data-composition-id-ref="x">') is None
    assert page_root.canonical_root('<i data-composition-id-ref="x">') == (
        '<i data-composition-id-ref="x">'
    )


def test_a_value_that_does_not_parse_is_requoted_not_dropped() -> None:
    page = "<div data-composition-id=v data-duration=10s data-width=1080.0 data-height='1920'>"
    out = page_root.canonical_root(page)
    assert out == (
        '<div data-composition-id="v" data-duration="10s" data-width="1080.0" data-height="1920">'
    )


@pytest.mark.parametrize(
    "before",
    [
        "<script>if (a<b) s = 'don\\'t';</script>",
        '<script>// don\'t <div data-composition-id="fake"></script>',
        "<div class=it's>hi</div>",
        "<p>x <y 'quoted</p>",
        '<style>a[title="<b"] { color: red }</style>',
    ],
)
def test_a_stray_quote_before_the_root_does_not_hide_it(before: str) -> None:
    root = page_root.find_root(before + "<div data-composition-id='main' data-duration='5'>")
    assert root is not None
    assert (root.attrs["data-composition-id"], root.seconds()) == ("main", 5.0)


@pytest.mark.parametrize(
    "page",
    [
        '<script>var s="<!--";</script><div data-composition-id="x" data-duration="7">',
        '<div title="<!--" data-composition-id="x" data-duration="7">',
        "<!--><div data-composition-id=x data-duration=7>",
        "<!-- a --!><div data-composition-id=x data-duration=7>",
        "<!DOCTYPE html><?xml x?><div data-composition-id=x data-duration=7>",
    ],
)
def test_comment_openers_count_only_where_markup_starts(page: str) -> None:
    assert page_root.declared_seconds(page) == 7.0


@pytest.mark.parametrize(
    "page",
    [
        '</p title="<div data-composition-id=hid>"><div data-composition-id=x data-duration=7>',
        "<template><template></template><div data-composition-id=hid></template>"
        "<div data-composition-id=x data-duration=7>",
    ],
)
def test_end_tags_and_nested_templates_hide_what_the_browser_hides(page: str) -> None:
    root = page_root.find_root(page)
    assert root is not None and root.attrs["data-composition-id"] == "x"


@pytest.mark.parametrize(
    "tag",
    [
        '<div data-duration="5"a=1 data-composition-id=x>',
        '<div a=1 data-duration="5"b=2 data-composition-id=x>',
        '<div data-composition-id="x"data-duration="5"class="c">',
        "<my:el data-composition-id=x data-duration=5 a=1>",
    ],
)
def test_the_canonical_rewrite_keeps_every_other_attribute_apart(tag: str) -> None:
    before = page_root.attrs(tag)
    after = page_root.canonical_root(tag)
    assert page_root.attrs(after) == {**before, "data-duration": "5"}
    assert after.startswith(tag[: tag.index(" ") if " " in tag else 5])
