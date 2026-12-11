from jbrain.llm import repetition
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


_RECONSIDER = (
    "Wait, maybe the caption should go on the left side of the panel.",
    "Actually, let me reconsider where the ring sits in the frame.",
    "The diver needs to face the camera for this to read clearly.",
    "Hmm, but then the bubbles would cover the title text.",
)


def test_the_same_few_sentences_shuffled_and_restyled_are_a_near_loop() -> None:
    # Never periodic: the order changes, commas come and go, case changes, short asides are
    # wedged between. The thinking-trace loop the exact check let run to the end of the slot.
    parts: list[str] = []
    for i in range(300):
        sentence = _RECONSIDER[(i * 7 + i // 3) % len(_RECONSIDER)]
        if i % 3 == 0:
            sentence = sentence.replace(",", "")
        if i % 5 == 0:
            sentence = sentence.lower()
        parts.append(sentence + ("\n" if i % 4 == 0 else " "))
        if i % 6 == 0:
            parts.append("Hmm. ")
    text = "".join(parts)
    assert not repetition._periodic(text[-(WINDOW_CHARS + repetition.MAX_PERIOD) :])
    assert _fed(text)


def test_varied_prose_is_not_a_near_loop() -> None:
    sentences = [
        f"The {noun} in panel {i} {verb} while the light turns {colour}."
        for i, (noun, verb, colour) in enumerate(
            (n, v, c)
            for n in ("diver", "ring", "caption", "camera", "reef", "boat")
            for v in ("drifts left", "rises", "waits", "turns away", "sinks slowly")
            for c in ("blue", "green", "grey", "gold")
        )
    ]
    assert not _fed(" ".join(sentences))


def test_code_that_repeats_its_lines_is_not_a_near_loop() -> None:
    code = "\n".join(
        f"def test_item_{i}() -> None:\n"
        f"    resp = client.get('/api/item/{i}')\n"
        "    assert resp.status_code == 200\n"
        f"    assert resp.json()['id'] == {i}\n"
        for i in range(300)
    )
    assert not _fed(code)


def test_a_refrain_among_new_lines_is_not_a_near_loop() -> None:
    # A song's chorus comes round, but most lines are new each time.
    verses = [
        f"Verse {i} walks a different street and meets a stranger named {name}.\n"
        f"They talk about the harbour and the boats that left in {month}.\n"
        for i, (name, month) in enumerate(
            (n, m) for n in ("Ada", "Bo", "Cy", "Di", "Ed") for m in ("May", "June", "July")
        )
    ]
    chorus = "Oh the tide comes in and the tide goes out.\nAnd we sing the same old song tonight.\n"
    assert not _fed("".join(v + chorus for v in verses))
