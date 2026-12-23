"""`jbrain.video.page_root`: the one reader of a page's composition root. Every quoting HTML
allows, a root in a comment skipped, text inside a value never taken for an attribute, and the
canonical rewrite that lets the sidecar's double-quote-only reader agree."""

from __future__ import annotations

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
