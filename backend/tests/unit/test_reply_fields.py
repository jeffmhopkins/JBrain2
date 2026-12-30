"""jerv light's reply fields: the box's clock, `calculate`'s grammar, the reminder tool's set."""

from datetime import UTC, datetime, timedelta

import pytest

from jbrain.agent import reply_fields
from jbrain.agent.remindertools import MAX_PENDING_PER_CHAT, MAX_TURNS_PER_DAY, set_reminder
from jbrain.agent.reply_fields import fill, strip_tags, when_arguments, when_words
from tests.unit.test_remindertools import FakeRepo, _ctx

TZ = "America/New_York"
# 16:00 UTC is 11:00 in New York (EST).
NOW = datetime(2026, 12, 19, 16, 0, tzinfo=UTC)
HEARD = "remind me at 6 to call Mum"


def _setter(repo: FakeRepo) -> reply_fields.Setter:
    async def setter(arguments: dict):
        return await set_reminder(repo, arguments, _ctx(), now=NOW)  # type: ignore[arg-type]

    return setter


async def _fill(text: str, repo: FakeRepo | None = None, **kw) -> reply_fields.Filled:
    return await fill(
        text,
        tz=TZ,
        set_reminder=_setter(repo) if repo is not None else None,
        owner_words=kw.pop("owner_words", HEARD),
        now=NOW,
        **kw,
    )


@pytest.mark.asyncio
async def test_a_reply_with_no_tags_is_left_alone() -> None:
    got = await _fill("Paris is the capital of France.")
    assert (got.text, got.tags, got.reminders) == ("Paris is the capital of France.", 0, [])


@pytest.mark.asyncio
async def test_the_time_is_the_box_clock_in_the_owners_zone() -> None:
    assert (await _fill("It's [[time]].")).text == "It's 11 AM."
    later = await fill(
        "It's [[ TIME ]].", tz=TZ, set_reminder=None, now=NOW + timedelta(minutes=42)
    )
    assert later.text == "It's 11:42 AM."


@pytest.mark.asyncio
async def test_a_sum_is_worked_out_by_calculate() -> None:
    assert (await _fill("That's [[calc: 17*23]].")).text == "That's 391."
    assert (await _fill("That's [[calc: 9999999]].")).text == "That's 9,999,999."
    assert (await _fill("That's [[calc: 1/3]].")).text == "That's 0.333333."
    assert (await _fill("Roughly [[calc: sqrt(2)]].")).text == "Roughly 1.41421."


@pytest.mark.asyncio
async def test_a_date_span_is_counted_by_the_calendar() -> None:
    # The two watch answers of 2026-12-24 that were worked out by hand, leap days and all.
    assert (await _fill("It's been [[days: 1980-03-19 | 2026-12-24]] days.")).text == (
        "It's been 17,081 days."
    )
    # No second date: today, in the owner's zone (Dec 19 at NOW).
    got = await _fill("That's [[days: 1990-03-19]] days.")
    assert got.text == "That's 13,424 days."
    assert got.steps[0].name == "calculate"
    bad = await _fill("Ages ago. It's been [[days: March 19th]] days.")
    assert bad.text == f"Ages ago. {reply_fields.COULD_NOT_SUM}"


@pytest.mark.asyncio
async def test_a_big_or_tiny_sum_is_said_about_and_never_fails() -> None:
    # A whole number past what a listener holds, and a rounded one that would sound exact.
    assert (await _fill("It's [[calc: 2**70]].")).text == "It's about 1.18 times 10 to the 21."
    assert (await _fill("It's [[calc: 10**20/3]].")).text == "It's about 3.33 times 10 to the 19."
    assert (await _fill("It's [[calc: -(10**16)]].")).text == (
        "It's about minus 1 times 10 to the 16."
    )
    # An exact whole answer, eight digits or fifteen, is said as it is.
    assert (await _fill("It's [[calc: 12345678*2]].")).text == "It's 24,691,356."
    assert (await _fill("It's [[calc: 10**15-1]].")).text == "It's 999,999,999,999,999."
    assert (await _fill("It's [[calc: 10**15]].")).text == "It's about 1 times 10 to the 15."
    assert (await _fill("It's [[calc: 1/30000]].")).text == (
        "It's about 3.33 times 10 to the minus 5."
    )
    assert (await _fill("It's [[calc: 2-2]].")).text == "It's 0."


@pytest.mark.asyncio
async def test_a_sum_that_is_not_real_is_not_said() -> None:
    got = await _fill("It's [[calc: sqrt(-4)]].")
    assert (got.text, got.failed) == (reply_fields.COULD_NOT_SUM, ["calc"])


@pytest.mark.asyncio
async def test_a_half_tag_is_never_filed_or_said() -> None:
    nested = await _fill("Sure. That's [[calc: (2+3)*[4]]]. Bye.")
    assert (nested.text, nested.failed) == ("Sure. Bye.", ["malformed"])
    assert (await _fill("Sure. [[time")).text == "Sure."
    assert (await _fill("Okay. [[remind 18:00 | x]] Done.")).text == "Okay."
    assert (await _fill("It's [[time]]. Stray ]] here.")).text == "It's 11 AM."
    assert strip_tags("Hi. Oops [[time") == "Hi."


@pytest.mark.asyncio
async def test_a_reminder_set_in_a_half_tagged_sentence_is_still_said() -> None:
    repo = FakeRepo()
    said = await _fill("I'll remind you [[remind: in 5 min | tea]] and ]] oops.", repo)
    assert len(repo.rows) == 1
    assert said.text == "I'll remind you at 11:05 AM."


@pytest.mark.asyncio
async def test_a_reply_left_with_nothing_says_so() -> None:
    assert (await _fill("It's [[date]].")).text == reply_fields.NOTHING_LEFT
    assert (await _fill("[[time")).text == reply_fields.NOTHING_LEFT


@pytest.mark.asyncio
async def test_a_reminder_set_beside_a_failed_sum_is_still_said() -> None:
    repo = FakeRepo()
    got = await _fill("I'll remind you [[remind: 18:00 | tea]], that's [[calc: 1/0]].", repo)
    assert got.text == f"I'll remind you at 6 PM. {reply_fields.COULD_NOT_SUM}"
    assert len(repo.rows) == 1
    unknown = await _fill("Set [[remind: in 5 min | x]] for [[date]].", repo)
    assert unknown.text == "I'll remind you at 11:05 AM."


@pytest.mark.asyncio
async def test_a_reminder_on_a_named_day_or_in_spoken_words() -> None:
    repo = FakeRepo()
    tomorrow = await _fill("I'll remind you [[remind: tomorrow 9:00 | dentist]].", repo)
    assert tomorrow.text == "I'll remind you tomorrow at 9 AM."
    assert repo.rows[-1].fire_at == datetime(2026, 12, 20, 14, 0, tzinfo=UTC)
    today = await _fill("I'll remind you [[remind: today at 5pm | tea]].", repo)
    assert today.text == "I'll remind you at 5 PM."
    half = await _fill("I'll remind you [[remind: in half an hour | oven]].", repo)
    assert half.text == "I'll remind you at 11:30 AM."
    gone = await _fill("I'll remind you [[remind: today 9:00 | x]].", repo)
    assert "already passed" in gone.text


@pytest.mark.asyncio
async def test_a_sum_the_grammar_refuses_takes_its_sentence_with_it() -> None:
    got = await _fill("Sure. That's [[calc: __import__('os')]]. Anything else?")
    assert got.text == f"Sure. {reply_fields.COULD_NOT_SUM} Anything else?"
    assert got.failed == ["calc"]
    assert (await _fill("That's [[calc: 1/0]].")).text == reply_fields.COULD_NOT_SUM


@pytest.mark.asyncio
async def test_an_unknown_tag_is_dropped_with_its_sentence() -> None:
    assert (await _fill("Hi. Run [[shell: rm -rf]] now.")).text == "Hi."


@pytest.mark.asyncio
async def test_a_reminder_goes_through_the_tool_with_the_owners_words() -> None:
    repo = FakeRepo()
    got = await _fill("Okay, I'll remind you [[remind: 18:00 | call Mum]].", repo)
    assert got.text == "Okay, I'll remind you at 6 PM."
    (row,) = repo.rows
    # The model picked the time and the line; what the turn acts on is what he said.
    assert row.message == "call Mum" and row.prompt == HEARD and row.depth == 0
    assert row.fire_at == datetime(2026, 12, 19, 23, 0, tzinfo=UTC)
    (chip,) = got.reminders
    assert (chip.chip, chip.fire_at, chip.id) == ("6:00 PM · call Mum", row.fire_at, row.id)


@pytest.mark.asyncio
async def test_a_reminder_in_minutes_and_on_another_day() -> None:
    repo = FakeRepo()
    soon = await _fill("I'll remind you [[remind: in 1 h 30 min | the oven]].", repo)
    assert soon.text == "I'll remind you at 12:30 PM."
    tomorrow = await _fill("I'll remind you [[remind: 7am | walk]].", repo)
    assert tomorrow.text == "I'll remind you tomorrow at 7 AM."
    assert tomorrow.reminders[0].chip == "Sun 7:00 AM · walk"
    week = await _fill("I'll remind you [[remind: 2027-01-05T09:00 | dentist]].", repo)
    assert week.text == "I'll remind you on 5 January at 9 AM."


@pytest.mark.asyncio
async def test_the_owners_words_are_cut_to_one_line() -> None:
    repo = FakeRepo()
    await _fill("Okay [[remind: in 5 min | tea]].", repo, owner_words="tea\n" + "x" * 400)
    assert "\n" not in repo.rows[0].prompt and len(repo.rows[0].prompt) == 200


@pytest.mark.asyncio
async def test_every_guard_of_the_tool_holds() -> None:
    repo = FakeRepo()
    # Past the 30 days the tool allows, and a time already gone.
    far = await _fill("Sure. I'll remind you [[remind: 2027-03-01T10:00 | x]].", repo)
    assert (
        far.text == "Sure. I couldn't set that reminder. A reminder can be at most 30 days ahead."
    )
    assert (await _fill("I'll remind you [[remind: whenever | x]].", repo)).text.startswith(
        "I couldn't set that reminder. Couldn't read"
    )
    repo.turns_today = MAX_TURNS_PER_DAY
    assert "24 reminder turns" in (await _fill("Okay [[remind: in 5 min | x]].", repo)).text
    repo.turns_today = 0
    for n in range(MAX_PENDING_PER_CHAT):
        await _fill(f"Okay [[remind: in 5 min | x{n}]].", repo)
        await _fill(f"Okay [[remind: in 6 min | y{n}]].", repo)
    assert len(repo.rows) == MAX_PENDING_PER_CHAT
    assert "20 reminders waiting" in (await _fill("Okay [[remind: in 5 min | z]].", repo)).text
    # The same words at the same minute as one already set is refused as the tool refuses it.
    twin = FakeRepo()
    await _fill("Okay [[remind: in 5 min | x]].", twin)
    said = (await _fill("Okay [[remind: in 5 min | x]].", twin)).text
    assert said == (
        "I couldn't set that reminder. The same reminder is already set for 11:05, so this one"
        " was not set."
    )
    assert len(twin.rows) == 1
    # A chat out of reach is refused as the tool refuses it.
    blind = FakeRepo()
    blind.visible = False
    assert "can't be reached" in (await _fill("Okay [[remind: in 5 min | x]].", blind)).text
    assert blind.rows == []


@pytest.mark.asyncio
async def test_one_reply_sets_at_most_two() -> None:
    repo = FakeRepo()
    got = await _fill(
        "Okay [[remind: in 5 min | a]]. And [[remind: in 6 min | b]]."
        " And [[remind: in 7 min | c]].",
        repo,
    )
    assert len(repo.rows) == 2 and len(got.reminders) == 2
    assert got.text.endswith(reply_fields.TOO_MANY)


@pytest.mark.asyncio
async def test_no_reminder_without_the_owner_speaking() -> None:
    repo = FakeRepo()
    # A turn the owner didn't speak gets no setter; a turn with no words sets nothing either.
    assert (await _fill("Okay [[remind: in 5 min | x]].")).text == reply_fields.NO_REMINDERS
    assert (
        await _fill("Okay [[remind: in 5 min | x]].", repo, owner_words="  ")
    ).text == reply_fields.NO_REMINDERS
    assert repo.rows == []


@pytest.mark.asyncio
async def test_a_reminder_with_no_line_or_no_time_is_refused() -> None:
    repo = FakeRepo()
    assert "didn't catch" in (await _fill("Okay [[remind: 18:00]].", repo)).text
    assert "didn't catch" in (await _fill("Okay [[remind: | tea]].", repo)).text
    assert repo.rows == []


@pytest.mark.asyncio
async def test_a_reply_with_too_many_tags_drops_the_rest() -> None:
    text = " ".join(f"N{i} [[calc: {i}+1]]." for i in range(8))
    got = await _fill(text)
    assert got.tags == 8 and got.failed == ["calc", "calc"]
    assert got.text == " ".join(f"N{i} {i + 1}." for i in range(6))


def test_when_arguments() -> None:
    def args(raw: str) -> dict[str, object]:
        return when_arguments(raw, tz=TZ, now=NOW)

    assert args("in 20 min") == {"in_minutes": 20.0}
    assert args("in 2 hours") == {"in_minutes": 120.0}
    assert args("in 1h and 15 minutes") == {"in_minutes": 75.0}
    assert args("in half an hour") == {"in_minutes": 30.0}
    assert args("in an hour") == {"in_minutes": 60.0}
    assert args("in an hour and a half") == {"in_minutes": 90.0}
    assert args(" 6:30pm ") == {"at": "6:30pm"}
    assert args("Tomorrow 09:00") == {"at": "2026-12-20T09:00"}
    assert args("today 6:30pm") == {"at": "2026-12-19T18:30"}
    # Not a time of day: left for the tool to refuse in words.
    assert args("tomorrow morning") == {"at": "tomorrow morning"}


def test_when_words_days_ahead() -> None:
    assert when_words(NOW + timedelta(days=3), TZ, NOW) == "on Tuesday at 11 AM"


def test_strip_tags_takes_each_tagged_sentence() -> None:
    assert strip_tags("Time to call Mum. It's [[time]].") == "Time to call Mum."
    assert strip_tags("No tags here.") == "No tags here."


@pytest.mark.asyncio
async def test_a_full_stop_inside_a_tag_keeps_it_whole() -> None:
    repo = FakeRepo()
    got = await _fill("Okay. I'll remind you [[remind: 18:00 | call Dr. Lee]]. Bye.", repo)
    assert got.text == "Okay. I'll remind you at 6 PM. Bye."
    assert repo.rows[0].message == "call Dr. Lee"
    assert strip_tags("Hi. Call [[remind: 18:00 | Dr. Lee]] then. Bye.") == "Hi. Bye."


@pytest.mark.asyncio
async def test_each_tag_is_a_step_named_for_its_tool() -> None:
    repo = FakeRepo()
    got = await _fill(
        "It's [[time]]. That's [[calc: 17*23]]. Okay [[remind: 18:00 | call Mum]]. [[calc: 1/0]].",
        repo,
    )
    assert [(s.name, s.ok) for s in got.steps] == [
        ("current_time", True),
        ("calculate", True),
        ("reminder", True),
        ("calculate", False),
    ]
    assert got.steps[0].summary == "11 AM" and got.steps[1].args == {"expression": "17*23"}
    assert got.steps[2].args == {"action": "set", "message": "call Mum", "when": "18:00"}
    assert got.steps[2].summary == got.reminders[0].chip
    assert got.steps[3].summary == reply_fields.COULD_NOT_SUM


@pytest.mark.asyncio
async def test_a_refused_reminder_is_a_failed_step_saying_why() -> None:
    got = await _fill("Okay [[remind: in 15 min | timer's up]].")
    (step,) = got.steps
    assert (step.name, step.ok, step.summary) == ("reminder", False, reply_fields.NO_REMINDERS)
