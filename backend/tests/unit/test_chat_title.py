"""A chat's title, named by the server from its first message (agent/chat_title.py).

Naming stays a ONE-WAY door, as it was when jerv named the chat with a tool: the rename lands
only on a chat that is still unnamed when the title comes back, so an owner who named it
meanwhile, or a message that asks for some other name, never overwrites the owner's title.
"""

import asyncio
from dataclasses import dataclass
from types import SimpleNamespace

from jbrain.agent.agents import AGENTS
from jbrain.agent.chat_title import TASK, clean_title, start_title_job, title_chat
from jbrain.agent.session import is_unnamed
from jbrain.db.session import SessionContext

_CTX = SessionContext(principal_id="owner", principal_kind="owner")


@dataclass
class _Session:
    title: str
    origin: str | None = None
    agent: str = "jerv"


class _FakeRepo:
    def __init__(self, title: str = "", *, missing: bool = False, origin: str | None = None):
        self.session = None if missing else _Session(title, origin)
        self.renamed: list[tuple[str, str]] = []

    async def get(self, ctx, session_id):  # noqa: ANN001, ARG002
        return self.session

    async def rename_if_unnamed(self, ctx, session_id, title):  # noqa: ANN001, ARG002
        if self.session is None or not is_unnamed(self.session):
            return False
        self.renamed.append((session_id, title))
        self.session.title = title
        return True


class _Router:
    def __init__(self, text: str = "Roof Quote Comparison", *, fail: bool = False) -> None:
        self.text, self.fail = text, fail
        self.calls: list[dict] = []

    async def complete(self, task, **kwargs):  # noqa: ANN001, ANN003
        self.calls.append({"task": task, **kwargs})
        if self.fail:
            raise RuntimeError("model down")
        return SimpleNamespace(text=self.text)


async def _title(repo: _FakeRepo, router: _Router, message: str = "compare roof quotes") -> str:
    return await title_chat(router, repo, _CTX, "s-1", message)  # type: ignore[arg-type]


async def test_it_names_an_unnamed_chat_from_its_first_message() -> None:
    repo, router = _FakeRepo(), _Router()
    assert await _title(repo, router) == "Roof Quote Comparison"
    assert repo.renamed == [("s-1", "Roof Quote Comparison")]
    assert router.calls[0]["task"] == TASK == "session.title"
    assert router.calls[0]["user_text"] == "compare roof quotes"
    assert router.calls[0]["spec_override"] is None


async def test_a_chat_pinned_to_a_model_is_titled_by_that_model() -> None:
    router = _Router()
    await title_chat(
        router,  # type: ignore[arg-type]
        _FakeRepo(),  # type: ignore[arg-type]
        _CTX,
        "s-1",
        "hi",
        spec_override="local:qwen4",
    )
    assert router.calls[0]["spec_override"] == "local:qwen4"


async def test_an_owner_named_chat_is_never_renamed() -> None:
    repo = _FakeRepo(title="Owner's Own Title")
    assert await _title(repo, _Router()) == ""
    assert repo.renamed == []


async def test_a_whitespace_title_counts_as_unnamed() -> None:
    repo = _FakeRepo(title="   ")
    await _title(repo, _Router())
    assert repo.renamed == [("s-1", "Roof Quote Comparison")]


async def test_the_desk_panel_placeholder_is_named_only_on_a_panel_chat() -> None:
    panel = _FakeRepo(title="Desk panel", origin="panel")
    await _title(panel, _Router())
    assert panel.renamed == [("s-1", "Roof Quote Comparison")]
    chosen = _FakeRepo(title="Desk panel", origin="pwa")
    await _title(chosen, _Router())
    assert chosen.renamed == []


async def test_nothing_usable_or_no_chat_renames_nothing() -> None:
    empty = _FakeRepo()
    assert await _title(empty, _Router(text="  \n")) == ""
    assert await _title(empty, _Router(), message="   ") == ""
    assert empty.renamed == []
    assert await _title(_FakeRepo(missing=True), _Router()) == ""


async def test_a_long_message_is_capped_before_the_model_reads_it() -> None:
    router = _Router()
    await _title(_FakeRepo(), router, message="word " * 2000)
    assert len(router.calls[0]["user_text"]) <= 1500


def test_the_title_is_cleaned() -> None:
    assert clean_title('"Roof Quotes".') == "Roof Quotes"  # quote outside the period
    assert clean_title("Roof Quotes\nand some rambling after") == "Roof Quotes"
    assert clean_title("Title: Roof Quotes") == "Roof Quotes"
    assert clean_title("**Roof Quotes**") == "Roof Quotes"
    assert clean_title("x" * 200) == "x" * 60
    assert clean_title("“Smart Quotes”") == "Smart Quotes"


async def test_the_job_reports_a_title_and_swallows_a_failure() -> None:
    heard: list[str] = []
    ok = start_title_job(_title(_FakeRepo(), _Router()), heard.append)
    bad = start_title_job(_title(_FakeRepo(), _Router(fail=True)), heard.append)
    await asyncio.gather(ok, bad)
    assert heard == ["Roof Quote Comparison"]


def test_the_personas_whose_chats_are_named() -> None:
    named = {name for name, profile in AGENTS.items() if profile.names_chats}
    assert named == {"curator", "jerv"}
    assert "name_session" not in (AGENTS["jerv"].tools or ())


async def test_a_firewalled_chat_is_named_on_the_box() -> None:
    # A Brain chat holding health is named where its turns run (owner, 2026-12-28).
    from typing import Any

    from jbrain.agent.chat_title import suggest_title

    seen: list[dict[str, Any]] = []

    class _Router:
        async def complete(self, task: str, **kw: Any) -> Any:
            seen.append(kw)
            return SimpleNamespace(text="Resting heart rate")

    for held in (True, False):
        assert await suggest_title(_Router(), "my heart rate", ref="s", local_only=held)  # type: ignore[arg-type]
    assert [kw["local_only"] for kw in seen] == [True, False]
