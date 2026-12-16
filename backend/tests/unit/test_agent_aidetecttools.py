"""jerv's `check_ai_image`: resolve one chat image source, score it on a fake aidetect client,
and report every detector's score beside the verdict, always with the evidence-not-proof
caveat. In-memory attachment repo and blob store; RLS is modeled by membership."""

from typing import Any

from jbrain.agent.aidetecttools import build_aidetect_handlers, describe
from jbrain.agent.attachments import AttachmentInfo
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.db.session import SessionContext
from jbrain.vision import AiDetectError, AiDetectResult, ModelScore

SESSION = "11111111-1111-1111-1111-111111111111"
OTHER_SESSION = "22222222-2222-2222-2222-222222222222"
ATT = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
CTX = ToolContext(
    session=SessionContext(principal_kind="owner"), scopes=(), agent_session_id=SESSION
)


class FakeBlobs:
    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}

    async def get(self, sha256: str) -> bytes:
        try:
            return self.data[sha256]
        except KeyError as exc:
            raise FileNotFoundError(sha256) from exc


class FakeAttachments:
    def __init__(self) -> None:
        self.rows: dict[str, AttachmentInfo] = {}

    def add(self, attachment_id: str, sha: str, session_id: str = SESSION) -> None:
        self.rows[attachment_id] = AttachmentInfo(
            id=attachment_id,
            filename="photo.jpg",
            media_type="image/jpeg",
            size_bytes=10,
            sha256=sha,
            domain_code="general",
            session_id=session_id,
        )

    async def session_read_context(
        self, ctx: SessionContext, agent_session_id: str
    ) -> SessionContext | None:
        return ctx if agent_session_id == SESSION else None

    async def get(self, ctx: SessionContext, attachment_id: str) -> AttachmentInfo | None:
        return self.rows.get(attachment_id)


class FakeDetect:
    def __init__(self, result: AiDetectResult | AiDetectError) -> None:
        self.result = result
        self.seen: list[bytes] = []

    async def detect_image(self, data: bytes, media_type: str = "") -> AiDetectResult:
        self.seen.append(data)
        if isinstance(self.result, AiDetectError):
            raise self.result
        return self.result


SPLIT = AiDetectResult(
    verdict="uncertain",
    models=(ModelScore("smaug", 0.0003, False), ModelScore("gpttrace", 0.7309, True)),
)


def _tool(detect: object, blobs: FakeBlobs, atts: FakeAttachments) -> Any:
    handlers = build_aidetect_handlers(detect, None, blobs, None, atts)  # type: ignore[arg-type]
    return handlers["check_ai_image"]


async def test_scores_an_attachment_and_reports_both_detectors() -> None:
    blobs, atts = FakeBlobs(), FakeAttachments()
    blobs.data["sha-1"] = b"jpeg-bytes"
    atts.add(ATT, "sha-1")
    detect = FakeDetect(SPLIT)
    out = await _tool(detect, blobs, atts)({"source_attachment_id": ATT}, CTX)
    assert detect.seen == [b"jpeg-bytes"]
    assert isinstance(out, ToolOutput)
    assert out.result_brief == "uncertain"
    assert out.startswith("Uncertain: the two detectors disagree.")
    assert "- Smaug: 0% likely AI (not flagged)" in out
    assert "- GPTTrace: 73% likely AI (flagged)" in out
    assert "evidence, not proof" in out


async def test_needs_exactly_one_source() -> None:
    tool = _tool(FakeDetect(SPLIT), FakeBlobs(), FakeAttachments())
    assert "exactly one" in await tool({}, CTX)
    both = {"source_attachment_id": ATT, "source_image_id": "bbbbbbbb"}
    assert "exactly one" in await tool(both, CTX)


async def test_another_chats_attachment_is_a_clean_miss() -> None:
    blobs, atts = FakeBlobs(), FakeAttachments()
    blobs.data["sha-1"] = b"x"
    atts.add(ATT, "sha-1", session_id=OTHER_SESSION)
    detect = FakeDetect(SPLIT)
    out = await _tool(detect, blobs, atts)({"source_attachment_id": ATT}, CTX)
    assert out == "No attached image with that id is in this chat."
    assert detect.seen == []


async def test_a_detector_failure_says_so_in_the_owners_words() -> None:
    blobs, atts = FakeBlobs(), FakeAttachments()
    blobs.data["sha-1"] = b"x"
    atts.add(ATT, "sha-1")
    detect = FakeDetect(AiDetectError("boom"))
    out = await _tool(detect, blobs, atts)({"source_attachment_id": ATT}, CTX)
    assert out == "The on-box AI detector isn't available right now."


def test_describe_words_each_verdict_and_keeps_caveats() -> None:
    ai = AiDetectResult("likely_ai", (ModelScore("smaug", 0.97, True),), ("small image",))
    assert describe(ai).splitlines() == [
        "Likely AI-generated: both detectors flagged it.",
        "- Smaug: 97% likely AI (flagged)",
        "small image",
    ]
    clean = AiDetectResult("likely_not_ai", (ModelScore("newmodel", 0.1, False),))
    assert describe(clean).startswith("Likely not AI-generated")
    assert "- newmodel: 10% likely AI (not flagged)" in describe(clean)
