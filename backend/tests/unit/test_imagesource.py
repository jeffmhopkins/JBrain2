"""Where a picture on a social site lives (`web.imagesource`) and the preview picture a page
names for link previews (`htmltext.preview_picture`): the two ways fetch_image gets a picture
from an address that answers with a web page."""

import pytest

from jbrain.htmltext import preview_picture
from jbrain.web.imagesource import picture_address

_MEDIA = "https://www.instagram.com/p/DhQN_swFOLw/media/?size=l"


@pytest.mark.parametrize(
    "url",
    [
        "https://www.instagram.com/p/DhQN_swFOLw/",
        "https://instagram.com/p/DhQN_swFOLw",
        "https://www.instagram.com/spacex/p/DhQN_swFOLw/?img_index=1",
        "https://www.instagram.com/reel/DhQN_swFOLw/",
        # The crawler link names the post by number; its code is that number in base 64.
        "https://lookaside.instagram.com/seo/google_widget/crawler/?media_id=4057804816243811056",
        "https://lookaside.instagram.com/seo/google_widget/crawler/?media_id=4057804816243811056_25025320",
    ],
)
def test_an_instagram_post_or_crawler_link_becomes_its_public_picture(url: str) -> None:
    assert picture_address(url) == _MEDIA


@pytest.mark.parametrize(
    "url",
    [
        _MEDIA,
        "https://www.instagram.com/spacex/",
        "https://lookaside.instagram.com/seo/google_widget/crawler/?media_id=abc",
        "https://lookaside.fbsbx.com/lookaside/crawler/media/?media_id=123456789",
        "https://i.pinimg.com/originals/aa/bb/cc.jpg",
        "https://evil.example/p/DhQN_swFOLw/",
        "http://[::1",
    ],
)
def test_every_other_address_is_left_alone(url: str) -> None:
    assert picture_address(url) == url


def test_preview_picture_prefers_open_graph_and_resolves_relative() -> None:
    html = (
        '<head><meta name="twitter:image" content="https://x.example/tw.jpg">'
        '<meta property="og:image" content="/img/og.jpg"></head>'
    )
    assert preview_picture(html, base="https://x.example/post/1") == "https://x.example/img/og.jpg"


def test_preview_picture_falls_back_to_twitter_then_image_src() -> None:
    twitter = '<meta name="twitter:image:src" content="https://x.example/tw.jpg">'
    assert preview_picture(twitter, base="https://x.example/") == "https://x.example/tw.jpg"
    link = '<link rel="image_src" href="https://x.example/s.png">'
    assert preview_picture(link, base="https://x.example/") == "https://x.example/s.png"


@pytest.mark.parametrize(
    "html",
    [
        "<html><title>Log in</title></html>",
        '<meta property="og:image" content="javascript:alert(1)">',
        '<meta property="og:image" content="https://x.example/a b.jpg">',
        '<meta property="og:image" content="">',
    ],
)
def test_preview_picture_is_none_without_a_usable_address(html: str) -> None:
    assert preview_picture(html, base="https://x.example/") is None
