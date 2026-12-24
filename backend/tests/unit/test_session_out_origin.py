from datetime import UTC, datetime

from jbrain.agent.session import TASK_ORIGIN, AgentSessionInfo
from jbrain.api.sessions import session_out

NOW = datetime(2026, 12, 24, tzinfo=UTC)


def test_session_out_carries_who_started_the_chat() -> None:
    # The Chats row pills a chat the box began; it can only do so if the list says who.
    info = AgentSessionInfo("s", "News", "active", (), (), NOW, NOW, origin=TASK_ORIGIN)
    assert session_out(info).origin == "task"


def test_session_out_origin_is_null_for_old_rows() -> None:
    assert session_out(AgentSessionInfo("s", "t", "active", (), (), NOW, NOW)).origin is None


def test_session_out_carries_the_power_button_mark() -> None:
    info = AgentSessionInfo("s", "t", "active", (), (), NOW, NOW, origin="pwa", from_assistant=True)
    assert session_out(info).from_assistant is True
