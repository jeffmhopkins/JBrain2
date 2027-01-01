"""`jbrain.video.gesture_tags`: arm gestures scripted into a line as `[wave]` tags."""

from __future__ import annotations

from jbrain.video import gesture_tags as gt


def test_tags_come_out_of_the_line_with_the_word_they_land_on() -> None:
    line = gt.split("[wave] Hello there, [POINT]  look over   there. [sic] [shrug]")
    assert line.text == "Hello there, look over there. [sic]"
    # A tag after the last word lands on it; an unknown one stays in the words.
    assert line.marks == ((0, "wave"), (2, "point"), (5, "shrug"))
    assert gt.split("Hi [ explain ] you").marks == ((1, "explain"),)
    assert gt.split("Hello[wave]there") == gt.Scripted("Hello there", ((1, "wave"),))
    assert gt.split("Hello[wave].") == gt.Scripted("Hello.", ((0, "wave"),))
    assert gt.split("[wave]") == gt.Scripted("", ((0, "wave"),))


def test_a_gesture_takes_its_words_heard_start() -> None:
    line = gt.split("Well, [wave] hello there [point] friend.")
    heard = [("well", 0.1), ("hello", 0.5), ("there", 0.9), ("friend", 1.3)]
    assert gt.timed(line, 2.0, heard) == [
        {"start": 0.5, "gesture": "wave"},
        {"start": 1.3, "gesture": "point"},
    ]


def test_a_misheard_word_takes_the_next_one_heard_then_the_letters() -> None:
    line = gt.split("Ahoy [wave] Quorra and Tamsin")
    # "Quorra" was heard as "Laura": the gesture lands on "and", the next word heard right.
    assert gt.timed(line, 2.0, [("ahoy", 0.0), ("laura", 0.4), ("and", 0.8), ("tamsin", 1.0)]) == [
        {"start": 0.8, "gesture": "wave"}
    ]
    # Nothing near it heard right: how far into the letters the word falls.
    far = gt.timed(line, 2.0, [("ahoy", 0.0)])
    assert far == [{"start": round(2.0 * 5 / len(line.text), 3), "gesture": "wave"}]
    assert gt.timed(line, 2.0, None) == far


def test_two_tags_on_a_word_keep_the_later_and_times_stay_in_the_line() -> None:
    line = gt.split("[wave] [shrug] Hi there")
    assert gt.timed(line, 1.0, [("hi", -0.2), ("there", 0.5)]) == [
        {"start": 0.0, "gesture": "shrug"}
    ]
    assert gt.timed(gt.split("No tags."), 1.0, None) == []
    assert gt.timed(gt.split("Hi [wave] you"), 0.5, [("hi", 0.0), ("you", 9.0)]) == [
        {"start": 0.5, "gesture": "wave"}
    ]
    assert gt.timed(gt.Scripted("", ((0, "wave"),)), 1.0, None) == [
        {"start": 0.0, "gesture": "wave"}
    ]


def test_gestures_keep_the_scripts_order_when_heard_and_guessed_times_cross() -> None:
    line = gt.split("[wave] Hello there [point] friend")
    # "hello" heard late, "friend" early: point may not come before wave.
    out = gt.timed(line, 2.0, [("hello", 1.5), ("xyz", 1.6), ("abc", 1.7), ("q", 1.8)])
    # point can't come first, so it waits for wave's word and, landing on the same moment,
    # takes it: the script's last word on the arms is the one that shows.
    assert out == [{"start": 1.5, "gesture": "point"}]
