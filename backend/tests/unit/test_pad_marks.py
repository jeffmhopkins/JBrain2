"""Source blocks follow their lines through every change (models/pad_marks.py), and an undo
takes back one change alone (models/shared_pads.unpatch)."""

from __future__ import annotations

from datetime import date

import pytest

from jbrain.models import pad_marks
from jbrain.models.shared_pads import SharedPadError, unpatch

DAY = date(2026, 12, 22)
OLD = "2026-12-01"


def _marked(marks: list) -> set[int]:
    return set(pad_marks.marked_lines(marks))


def test_a_clean_chat_keeps_marks_on_kept_lines_and_adds_none() -> None:
    before = "a\nb\nc\nd\n"
    marks = [{"from": 2, "to": 3, "at": OLD}]
    after = "z\na\nb\nc\nd\ne\n"
    out = pad_marks.carry([(before, marks)], after, outside=False, today=DAY)
    assert out == [{"from": 3, "to": 4, "at": OLD}]


def test_a_rewrite_of_marked_lines_stays_marked_and_an_insert_inside_joins() -> None:
    before = "a\nb\nc\nd\n"
    marks = [{"from": 2, "to": 3, "at": OLD}]
    rewritten = pad_marks.carry([(before, marks)], "a\nB!\nc\nd\n", outside=False, today=DAY)
    assert _marked(rewritten) == {2, 3}
    inserted = pad_marks.carry([(before, marks)], "a\nb\nnew\nc\nd\n", outside=False, today=DAY)
    assert _marked(inserted) == {2, 3, 4}
    # Beside a block but not inside it, a clean line stays plain.
    after_block = pad_marks.carry([(before, marks)], "a\nb\nc\nnew\nd\n", outside=False, today=DAY)
    assert _marked(after_block) == {2, 3}


def test_a_marked_chat_marks_every_line_it_adds_or_rewrites() -> None:
    before = "plain\nkept\n"
    out = pad_marks.carry([(before, [])], "plain\nkept\nfrom the web\n", outside=True, today=DAY)
    assert out == [{"from": 3, "to": 3, "at": "2026-12-22"}]
    tidy = pad_marks.carry([(before, [])], "kept\nplain!\n", outside=True, today=DAY)
    assert _marked(tidy) == {2}


def test_a_merge_brings_each_pads_marks() -> None:
    mine = ("a\nb\n", [])
    theirs = ("x\ny\n", [{"from": 2, "to": 2, "at": OLD}])
    out = pad_marks.carry([mine, theirs], "a\nb\nx\ny\n", outside=False, today=DAY)
    assert out == [{"from": 4, "to": 4, "at": OLD}]


def test_neighbouring_marks_join_with_the_earliest_day() -> None:
    assert pad_marks.spans({1: "2026-12-05", 2: "2026-12-02", 4: OLD}) == [
        {"from": 1, "to": 2, "at": "2026-12-02"},
        {"from": 4, "to": 4, "at": OLD},
    ]
    assert pad_marks.marked_lines([{"from": "x"}, {"from": 3, "to": 2, "at": OLD}]) == {}


def test_a_top_hides_each_marked_run_behind_one_placeholder() -> None:
    body = "head\nweb 1\nweb 2\nmine\nweb 3\n"
    marks = [{"from": 2, "to": 3, "at": OLD}, {"from": 5, "to": 5, "at": OLD}]
    shown = pad_marks.top(body, marks, 5).splitlines()
    assert shown == ["head", pad_marks.PLACEHOLDER, "mine", pad_marks.PLACEHOLDER]
    assert "web" not in pad_marks.top(body, marks, 3)


def test_a_read_fences_each_marked_run() -> None:
    rows = [(n, f"{n}| line") for n in range(1, 6)]
    out = pad_marks.fenced(rows, [{"from": 2, "to": 3, "at": OLD}, {"from": 5, "to": 5, "at": OLD}])
    assert out == [
        "1| line",
        ":::from outside the chat · Dec 1",
        "2| line",
        "3| line",
        ":::",
        "4| line",
        ":::from outside the chat · Dec 1",
        "5| line",
        ":::",
    ]
    assert pad_marks.any_marked([{"from": 2, "to": 3, "at": OLD}], 3, 9)
    assert not pad_marks.any_marked([{"from": 2, "to": 3, "at": OLD}], 4, 9)
    assert pad_marks.label("not a day") == ":::from outside the chat"


def test_a_written_fence_is_found() -> None:
    assert pad_marks.fence_line("ok\n  :::fake\n") == 2
    assert pad_marks.fence_line("ok\nfine ::: here\n") is None


def test_undo_takes_back_one_change_and_keeps_later_ones() -> None:
    before = "a\nb\nc\nd\ne\n"
    after = "a\nB\nc\nd\ne\n"
    later = "a\nB\nc\nd\nE\n"
    assert unpatch(after, before, later, 2) == "a\nb\nc\nd\nE\n"
    # An insertion is taken back by its neighbours.
    assert unpatch("a\nnew\nb\n", "a\nb\n", "a\nnew\nb\nz\n", 2) == "a\nb\nz\n"


def test_undo_refuses_when_a_later_change_touched_the_same_lines() -> None:
    with pytest.raises(SharedPadError, match="later change"):
        unpatch("a\nB\nc\n", "a\nb\nc\n", "a\nBB\nc\n", 2)


def test_lines_split_on_newline_alone_as_the_database_does() -> None:
    assert pad_marks.lines("a\u2028b\rc\n") == ["a\u2028b\rc"]
    assert pad_marks.lines("a\n\n") == ["a", ""]
    assert pad_marks.lines("") == []


def test_a_marked_line_that_moves_keeps_its_mark() -> None:
    marks = [{"from": 2, "to": 2, "at": OLD}]
    out = pad_marks.carry([("a\nM\nb\nc\n", marks)], "a\nb\nc\nM\n", outside=False, today=DAY)
    assert _marked(out) == {4}


def test_undo_matches_whole_lines_and_keeps_a_last_line_without_newline() -> None:
    with pytest.raises(SharedPadError):
        unpatch("B\nY\nC\n", "B\nY0\nC\n", "AB\nY\nC\nZ\n", 2)
    assert unpatch("A\nX\nmore", "A\nX0\nmore", "A\nX\nmore", 2) == "A\nX0\nmore"


def test_every_break_but_a_newline_becomes_a_space() -> None:
    assert pad_marks.one_line_breaks("a\r\nb\u2028c\rd\x85e\n") == "a\nb c d e\n"
