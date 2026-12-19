import random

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
    prose = " ".join(f"Panel {i} shows the diver at depth {i * 13} meters." for i in range(400))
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
    assert not repetition.periodic(text[-(WINDOW_CHARS + repetition.MAX_PERIOD) :])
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
        f"They talk about the harbor and the boats that left in {month}.\n"
        for i, (name, month) in enumerate(
            (n, m) for n in ("Ada", "Bo", "Cy", "Di", "Ed") for m in ("May", "June", "July")
        )
    ]
    chorus = "Oh the tide comes in and the tide goes out.\nAnd we sing the same old song tonight.\n"
    assert not _fed("".join(v + chorus for v in verses))


def test_a_task_list_whose_items_share_their_lines_is_not_a_near_loop() -> None:
    items = "".join(
        f"**{task}**\n- Owner: not assigned yet.\n- Status: not started yet.\n"
        "- Due: no date set yet.\n\n"
        for task in (f"Task {i}: tidy the {room}" for i in range(60) for room in ("shed",))
    )
    assert not _fed(items)


def test_a_plan_whose_days_have_the_same_bullets_is_not_a_near_loop() -> None:
    days = "".join(
        f"### Week {w} day {d}\n"
        "- Warm up for ten minutes at an easy pace.\n"
        "- Do three sets of squats with a full rest.\n"
        "- Stretch your legs and back for five minutes.\n"
        "* Drink water before and after the session.\n\n"
        for w in range(1, 9)
        for d in range(1, 8)
    )
    assert not _fed(days)


def test_numbered_steps_that_read_alike_are_not_a_near_loop() -> None:
    steps = "".join(f"{i}. Open the settings page and click save.\n" for i in range(1, 400))
    assert not _fed(steps)


def test_an_faq_whose_answers_share_lines_is_not_a_near_loop() -> None:
    faq = "".join(
        f"Can I change the {thing} on my account later?\n"
        "Yes, you can change it from the settings page at any time.\n"
        "Changes take effect the next time you sign in.\n\n"
        for thing in (
            f"{a} {b}"
            for a in ("billing", "display", "contact", "backup")
            for b in ("name", "email", "plan", "region", "photo", "language")
        )
    )
    assert not _fed(faq)


def test_a_short_answer_is_never_judged_for_near_loops() -> None:
    text = " ".join(_RECONSIDER) + " "
    assert len(text * 20) < repetition.NEAR_MIN_CHARS
    assert not _fed(text * 20)


def test_one_long_looping_line_with_no_newlines_is_still_caught() -> None:
    pick = random.Random(7)
    text = " ".join(pick.choice(_RECONSIDER) for _ in range(400))
    assert "\n" not in text
    assert not repetition.periodic(text[-(WINDOW_CHARS + repetition.MAX_PERIOD) :])
    assert _fed(text)


def test_a_dropped_streams_prompt_estimate_leaves_out_image_bytes() -> None:
    payload = {
        "system": "abcd",
        "messages": [
            {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "x" * 9_000}}]},
            {"role": "user", "content": [{"type": "text", "text": "hello"}]},
        ],
    }
    # Every string but the picture: the system, the roles, the part types and the text.
    assert repetition.prompt_chars(payload) == len(
        "abcd" + "user" * 2 + "image_url" + "text" + "hello"
    )
