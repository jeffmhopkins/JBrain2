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
    assert (await _fill("About [[calc: 2**40]].")).text == "About 1,099,511,627,776."
    assert (await _fill("That's [[calc: 1/3]].")).text == "That's 0.333333."
    assert (await _fill("Roughly [[calc: sqrt(2)]].")).text == "Roughly 1.41421."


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
    for _ in range(MAX_PENDING_PER_CHAT):
        await _fill("Okay [[remind: in 5 min | x]].", repo)
        await _fill("Okay [[remind: in 6 min | y]].", repo)
    assert len(repo.rows) == MAX_PENDING_PER_CHAT
    assert "20 reminders waiting" in (await _fill("Okay [[remind: in 5 min | x]].", repo)).text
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
    assert when_arguments("in 20 min") == {"in_minutes": 20.0}
    assert when_arguments("in 2 hours") == {"in_minutes": 120.0}
    assert when_arguments("in 1h and 15 minutes") == {"in_minutes": 75.0}
    assert when_arguments(" 6:30pm ") == {"at": "6:30pm"}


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
