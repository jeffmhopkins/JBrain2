from jbrain.llm.repetition import WINDOW_CHARS, RepetitionWatch


def _fed(text: str, slice_chars: int = 50) -> bool:
    watch = RepetitionWatch()
    for i in range(0, len(text), slice_chars):
        watch.feed(text[i : i + slice_chars])
    return watch.looping


def test_a_block_repeated_past_the_window_is_a_loop() -> None:
    block = "Let me place caption 1 top-left. Wait, the ring is there. "
    assert _fed("Some real thinking first. " * 3 + block * 200)


def test_a_long_block_repeated_is_a_loop_too() -> None:
    block = "".join(f"step {i}: reconsider the layout of panel {i % 7}. " for i in range(30))
    assert len(block) < WINDOW_CHARS // 3
    assert _fed(block * 10)


def test_repetitive_markup_with_changing_numbers_is_not() -> None:
    svg = "".join(
        f'<circle cx="{(i * 37) % 997}" cy="{(i * 53) % 1499}" r="1.2"/>' for i in range(600)
    )
    assert not _fed(svg)


def test_prose_is_not() -> None:
    prose = " ".join(f"Panel {i} shows the diver at depth {i * 13} metres." for i in range(400))
    assert not _fed(prose)


def test_a_short_repeat_under_the_window_is_not() -> None:
    assert not _fed("ok " * 100 + "and then something else entirely " * 3)
