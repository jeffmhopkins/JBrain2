"""A Coder chat's attached files: resolved under the session's firewall, uploaded into
the sandbox in order, noted for the agent, and bound to the owner's recorded message."""

from __future__ import annotations

from typing import Any

import pytest

from jbrain.agent.attachments import AttachmentInfo
from jbrain.coder import attachments as ca
from jbrain.coder.sessions import CoderRefused
from jbrain.db.session import SessionContext

CTX = SessionContext(principal_id="o", domain_scopes=("general",))
ROW: Any = object()


CHAT = "chat-1"


def _info(
    n: int,
    name: str,
    media: str = "text/plain",
    size: int = 10,
    session_id: str = CHAT,
    turn_id: str | None = None,
) -> AttachmentInfo:
    return AttachmentInfo(
        f"00000000-0000-0000-0000-{n:012d}",
        name,
        media,
        size,
        f"sha{n}",
        "g",
        session_id=session_id,
        turn_id=turn_id,
    )


class Repo:
    def __init__(self, *infos: AttachmentInfo) -> None:
        self.rows = {i.id: i for i in infos}
        self.bound: list[tuple[list[str], str]] = []

    async def get(self, _ctx: SessionContext, attachment_id: str) -> AttachmentInfo | None:
        return self.rows.get(attachment_id)

    async def bind_to_turn(self, _ctx: SessionContext, ids: list[str], turn_id: str) -> None:
        self.bound.append((ids, turn_id))


class Blobs:
    async def get(self, sha: str) -> bytes:
        if sha == "gone":
            raise FileNotFoundError(sha)
        return sha.encode()


async def _resolve(repo: Repo, ids: list[str]) -> ca.CoderAttachments:
    return await ca.CoderAttachments.resolve(
        Any,  # type: ignore[arg-type]
        repo,  # type: ignore[arg-type]
        Blobs(),  # type: ignore[arg-type]
        CTX,
        CHAT,
        ids,
    )


async def test_files_go_up_in_order_and_the_agent_is_told_where(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a, b = _info(1, "crash.log", size=2048), _info(2, "shot.png", "image/png", 3 * 1024 * 1024)
    repo = Repo(a, b)
    sent: list[tuple[str, bytes]] = []

    async def upload(_deps: Any, _row: Any, name: str, data: bytes) -> str:
        sent.append((name, data))
        return f"/home/coder/uploads/{name}"

    monkeypatch.setattr(ca, "upload_file", upload)
    attach = await _resolve(repo, [a.id, b.id, a.id])
    note = await attach.upload(ROW)
    assert sent == [("crash.log", b"sha1"), ("shot.png", b"sha2")]
    assert note == (
        "\n\nThe owner attached these files; they are in the sandbox at:\n"
        "- /home/coder/uploads/crash.log (text/plain, 2 KB)\n"
        "- /home/coder/uploads/shot.png (image/png, 3.0 MB)"
    )
    await attach.bind("turn-1")
    assert repo.bound == [([a.id, b.id], "turn-1")]


def test_sizes_read_plainly() -> None:
    assert ca._size(12) == "12 B"


async def test_nothing_to_upload_is_no_note() -> None:
    assert await (await _resolve(Repo(), [])).upload(ROW) == ""


@pytest.mark.parametrize(
    ("ids", "status"),
    [
        (["not-a-uuid"], 404),
        (["00000000-0000-0000-0000-0000000000ff"], 404),
        ([f"00000000-0000-0000-0000-{n:012d}" for n in range(11)], 400),
    ],
)
async def test_unknown_or_too_many_files_are_refused(ids: list[str], status: int) -> None:
    with pytest.raises(CoderRefused) as exc:
        await _resolve(Repo(), ids)
    assert exc.value.status == status


async def test_a_file_from_another_chat_or_an_earlier_message_is_refused() -> None:
    # RLS scopes by domain, not by chat: the chat and the binding are checked here.
    other = _info(1, "theirs.txt", session_id="chat-2")
    bound = _info(2, "old.txt", turn_id="t0")
    for info in (other, bound):
        with pytest.raises(CoderRefused) as exc:
            await _resolve(Repo(info), [info.id])
        assert exc.value.status == 404


async def test_a_file_no_longer_stored_refuses_the_turn() -> None:
    info = AttachmentInfo(
        "00000000-0000-0000-0000-000000000001",
        "a.txt",
        "text/plain",
        1,
        "gone",
        "g",
        session_id=CHAT,
    )
    attach = await _resolve(Repo(info), [info.id])
    with pytest.raises(CoderRefused) as exc:
        await attach.upload(ROW)
    assert exc.value.status == 410 and "a.txt is no longer stored" in exc.value.detail


async def test_a_file_the_sandbox_refuses_refuses_the_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def refuse(*_a: Any) -> str:
        raise CoderRefused(502, "the sandbox did not take a.txt: full")

    monkeypatch.setattr(ca, "upload_file", refuse)
    attach = await _resolve(Repo(_info(1, "a.txt")), [_info(1, "a.txt").id])
    with pytest.raises(CoderRefused, match="full"):
        await attach.upload(ROW)
