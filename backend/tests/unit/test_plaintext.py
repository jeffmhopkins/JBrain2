from jbrain.plaintext import speakable


def test_citation_markers_go_even_with_words_after_the_number() -> None:
    # The chat draws `[^2 source list]` as source 2's chip; the panel and its voice drop it.
    assert speakable("Denied[^1], then endorsed[^2 source list].") == "Denied, then endorsed."
