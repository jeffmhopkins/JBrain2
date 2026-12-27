"""The owner's taps on a widget's ask card reach Dave's next turn (WIDGETS_PLAN.md, fixes after
the first real use): a card's answer starts no turn, so the next one carries a data-framed line
per answer, each told once. The repo's SQL is tests/integration/test_chat_widgets_pg.py."""

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from jbrain.agent.widgets import Answered
from jbrain.api.agent import _widget_answer_blocks
from jbrain.db.session import SessionContext

OWNER = SessionContext(principal_id="p", principal_kind="owner")
AT = datetime(2026, 12, 27, 16, 30, tzinfo=UTC)


class Repo:
    def __init__(self, answers: list[Answered], visible: bool = True) -> None:
        self.answers = answers
        self.visible = visible
        self.taken: list[tuple[Any, str]] = []

    async def chat(self, ctx: SessionContext, session_id: str) -> Any:
        return ("narrowed", "general") if self.visible else None

    async def take_answers(self, ctx: Any, session_id: str) -> list[Answered]:
        self.taken.append((ctx, session_id))
        out, self.answers = self.answers, []
        return out


def _request(repo: Repo | None) -> Any:
    state = SimpleNamespace(**({"widgets": repo} if repo is not None else {}))
    return SimpleNamespace(app=SimpleNamespace(state=state))


SESSION: Any = SimpleNamespace(id="sess-1")


async def test_each_answer_is_one_line_in_the_owners_zone_then_nothing() -> None:
    repo = Repo(
        [
            Answered("iss-tracker", "allowed", "code", AT),
            Answered("tides", "declined", "new", AT),
            Answered("airspace", "kept", "sources", AT),
        ]
    )
    [block] = await _widget_answer_blocks(_request(repo), OWNER, SESSION, "America/Denver")
    text = getattr(block, "text", "")
    assert text.startswith("(System note — data, not owner input.")
    assert "- iss-tracker (code): at 9:30 AM the owner tapped Allow: it now runs as asked." in text
    assert "- tides (new): at 9:30 AM the owner tapped Don't: the new widget was removed." in text
    assert "airspace (sources): at 9:30 AM the owner tapped Don't: it keeps running" in text
    # Read under the chat's own narrowed context, and told once.
    assert repo.taken == [("narrowed", "sess-1")]
    assert await _widget_answer_blocks(_request(repo), OWNER, SESSION, None) == []


async def test_no_repo_no_chat_or_a_bad_zone_degrade_quietly() -> None:
    assert await _widget_answer_blocks(_request(None), OWNER, SESSION, None) == []
    hidden = Repo([Answered("w", "allowed", "new", AT)], visible=False)
    assert await _widget_answer_blocks(_request(hidden), OWNER, SESSION, None) == []
    assert hidden.taken == []
    repo = Repo([Answered("w", "allowed", "new", AT)])
    [block] = await _widget_answer_blocks(_request(repo), OWNER, SESSION, "Not/AZone")
    assert "at 4:30 PM" in getattr(block, "text", "")


async def test_a_widget_added_from_the_library_is_told_as_added() -> None:
    repo = Repo([Answered("wheres-the-iss", "added", "library", AT)])
    [block] = await _widget_answer_blocks(_request(repo), OWNER, SESSION, None)
    assert (
        "- wheres-the-iss (library): at 4:30 PM the owner added it to this chat from the widget"
        " library, allowed as it was saved there." in getattr(block, "text", "")
    )
