"""The chat's artifacts as `run_python` files (jbrain.agent.sandbox_inputs): each kind of key
resolves to its stored bytes under a short name, and an upload only from its own chat."""

from __future__ import annotations

import io
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, cast

import pytest

from jbrain.agent import sandbox_inputs
from jbrain.agent.loop import ToolContext
from jbrain.db.session import SessionContext

IMG = uuid.UUID("11111111-0000-4000-8000-000000000001")
SONG = uuid.UUID("22222222-0000-4000-8000-000000000002")
VID = uuid.UUID("33333333-0000-4000-8000-000000000003")
RENDERING = uuid.UUID("44444444-0000-4000-8000-000000000004")
MANIFEST = uuid.UUID("55555555-0000-4000-8000-000000000005")
CHAT = "66666666-0000-4000-8000-000000000006"
OTHER_CHAT = "77777777-0000-4000-8000-000000000007"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8


class _ByPrefix:
    def __init__(self, *rows: Any) -> None:
        self.rows = rows

    async def get(self, _s: object, ref: object) -> Any:
        return next((r for r in self.rows if str(r.id) == str(ref)), None)

    async def get_by_prefix(self, _s: object, prefix: str) -> Any:
        hits = [r for r in self.rows if str(r.id).startswith(prefix)]
        return hits[0] if len(hits) == 1 else None


class _Blobs:
    """Blobs by sha, sized through `path_for` like the store on disk."""

    def __init__(self, root: Any = None) -> None:
        self.root = root
        self.data = {
            "img": PNG,
            "song": b"ID3 song",
            "vid": b"mp4 bytes",
            "n1": b"RIFF n1",
            "n2": b"RIFF n2",
            "csv": b"a,b\n1,2\n",
        }

    async def get(self, sha: str) -> bytes:
        if sha not in self.data:
            raise FileNotFoundError(sha)
        return self.data[sha]

    def path_for(self, sha: str) -> Any:
        size = len(self.data[sha]) if sha in self.data else None
        return SimpleNamespace(
            stat=lambda: _stat(size), open=lambda _mode: io.BytesIO(self.data[sha])
        )


def _stat(size: int | None) -> Any:
    if size is None:
        raise FileNotFoundError
    return SimpleNamespace(st_size=size)


@dataclass
class _Att:
    id: str
    filename: str
    media_type: str
    sha256: str
    session_id: str


class _Attachments:
    def __init__(self) -> None:
        self.rows = [
            _Att("88888888-0000-4000-8000-000000000008", "Sales Q4.csv", "text/csv", "csv", CHAT),
            _Att("99999999-0000-4000-8000-000000000009", "x.csv", "text/csv", "csv", OTHER_CHAT),
        ]

    async def session_read_context(self, ctx: SessionContext, sid: str) -> SessionContext:
        return ctx

    async def get(self, _ctx: object, aid: str) -> _Att | None:
        return next((a for a in self.rows if a.id == aid), None)

    async def get_by_prefix(self, _ctx: object, sid: str, prefix: str) -> _Att | None:
        hits = [a for a in self.rows if a.session_id == sid and a.id.startswith(prefix)]
        return hits[0] if len(hits) == 1 else None


@pytest.fixture(autouse=True)
def _no_rls(monkeypatch: pytest.MonkeyPatch) -> None:
    @asynccontextmanager
    async def scoped(_maker: object, _ctx: object):
        yield None

    monkeypatch.setattr(sandbox_inputs, "scoped_session", scoped)


def _fetch(blobs: _Blobs | None = None) -> sandbox_inputs.ArtifactFetch:
    return sandbox_inputs.artifact_inputs(**_repos(blobs))


def _repos(blobs: _Blobs | None = None) -> dict[str, Any]:
    return dict(
        maker=cast(Any, None),
        blobs=cast(Any, blobs or _Blobs()),
        images=cast(Any, _ByPrefix(SimpleNamespace(id=IMG, blob_sha256="img"))),
        music=cast(
            Any, _ByPrefix(SimpleNamespace(id=SONG, blob_sha256="song", media_type="audio/mpeg"))
        ),
        videos=cast(
            Any,
            _ByPrefix(
                SimpleNamespace(id=VID, blob_sha256="vid", status="done"),
                SimpleNamespace(id=RENDERING, blob_sha256=None, status="rendering"),
            ),
        ),
        assets=cast(
            Any,
            _ByPrefix(
                SimpleNamespace(
                    id=MANIFEST,
                    agent_session_id=uuid.UUID(CHAT),
                    manifest={
                        "narration": [
                            {"name": "n1.wav", "sha256": "n1"},
                            {"name": "n2.wav", "sha256": "n2"},
                        ]
                    },
                )
            ),
        ),
        attachments=cast(Any, _Attachments()),
    )


ALL = frozenset({"find_artifacts", "video_assets", "track_levels"})


def _ctx(chat: str | None = CHAT, tools: frozenset[str] = ALL) -> ToolContext:
    return ToolContext(
        session=SessionContext(principal_id="owner", principal_kind="owner"),
        scopes=(),
        agent_session_id=chat,
        agent_tools=tools,
    )


BIG = 64_000_000


@pytest.mark.parametrize(
    ("ref", "files"),
    [
        (f"img:{IMG}", [("img-11111111.png", PNG)]),
        ("11111111", [("img-11111111.png", PNG)]),
        ("music:22222222", [("music-22222222.mp3", b"ID3 song")]),
        ("22222222", [("music-22222222.mp3", b"ID3 song")]),
        ("genvideo:33333333", [("video-33333333.mp4", b"mp4 bytes")]),
        ("video:33333333", [("video-33333333.mp4", b"mp4 bytes")]),
        (
            f"narr:{MANIFEST}",
            [("narr-55555555-n1.wav", b"RIFF n1"), ("narr-55555555-n2.wav", b"RIFF n2")],
        ),
        ("att:88888888", [("att-88888888-Sales-Q4.csv", b"a,b\n1,2\n")]),
        ("88888888", [("att-88888888-Sales-Q4.csv", b"a,b\n1,2\n")]),
    ],
)
async def test_each_kind_of_key_is_its_stored_file(ref: str, files: list) -> None:
    assert await _fetch()(_ctx(), ref, BIG) == files


@pytest.mark.parametrize(
    ("ref", "said"),
    [
        ("doc:My notes", "is not an artifact key or id"),
        ("../etc", "is not an artifact key or id"),
        ("genvideo:44444444", "has no finished file yet (rendering)"),
        ("narr:55555555", "by its whole key"),
        ("narr:aaaaaaaa-0000-4000-8000-00000000000a", "no narration"),
        ("att:99999999", "no artifact att:99999999 found"),
        ("99999999-0000-4000-8000-000000000009", "no artifact"),
        ("abcdef12", "no artifact abcdef12"),
        ("att:888888880000-4000-8000-0000000000088", "is not an id"),
    ],
)
async def test_what_is_not_this_chats_artifact_is_refused(ref: str, said: str) -> None:
    assert said in str(await _fetch()(_ctx(), ref, BIG))


async def test_an_upload_needs_a_chat() -> None:
    fetch = _fetch()
    assert "no artifact" in str(await fetch(_ctx(chat=None), "att:88888888", BIG))
    assert "no narration" in str(await fetch(_ctx(chat=OTHER_CHAT), f"narr:{MANIFEST}", BIG))


async def test_each_kind_needs_a_tool_that_works_with_it() -> None:
    fetch = _fetch()
    music_only = _ctx(tools=frozenset({"generate_music"}))
    assert "no tool that works with img: artifacts" in str(
        await fetch(music_only, "img:11111111", BIG)
    )
    # A bare id skips the kinds the turn has no tool for.
    assert await fetch(music_only, "22222222", BIG) == [("music-22222222.mp3", b"ID3 song")]
    assert "no artifact 11111111" in str(await fetch(music_only, "11111111", BIG))


async def test_a_file_too_big_for_the_run_is_refused_before_it_is_read() -> None:
    class _Counting(_Blobs):
        reads = 0

        async def get(self, sha: str) -> bytes:
            type(self).reads += 1
            return await super().get(sha)

    blobs = _Counting()
    out = await _fetch(blobs)(_ctx(), "genvideo:33333333", 3)
    assert out == "artifacts: genvideo:33333333 is 9 bytes, over the 3 bytes this call can take."
    assert _Counting.reads == 0


def test_a_refusal_names_the_callers_own_cap() -> None:
    """The Parents TV, 2026-12-27: every refusal said "64 MB in all", run_python's budget, so
    jerv told the owner a cast takes 64 MB. The cap named is the one the caller asked for."""
    big = sandbox_inputs._TooBig(542_378_101, 512 * 2**20)
    assert big.words("genvideo:e851193a") == (
        "artifacts: genvideo:e851193a is 518 MB, over the 512 MB this call can take."
    )


async def test_a_file_is_found_where_the_store_keeps_it_and_never_read() -> None:
    class _Counting(_Blobs):
        reads = 0

        async def get(self, sha: str) -> bytes:
            type(self).reads += 1
            return await super().get(sha)

    blobs = _Counting()
    files = sandbox_inputs.artifact_files(**_repos(blobs))
    got = await files(_ctx(), "genvideo:33333333", BIG)
    assert not isinstance(got, str)
    ((name, path),) = got
    assert name == "video-33333333.mp4" and path.stat().st_size == len(b"mp4 bytes")
    assert _Counting.reads == 0
    assert "over the 3 bytes" in str(await files(_ctx(), "genvideo:33333333", 3))


async def test_a_missing_file_says_so() -> None:
    blobs = _Blobs()
    blobs.data.pop("song")
    fetch = sandbox_inputs.artifact_inputs(
        maker=cast(Any, None),
        blobs=cast(Any, blobs),
        images=cast(Any, _ByPrefix()),
        music=cast(
            Any, _ByPrefix(SimpleNamespace(id=SONG, blob_sha256="song", media_type="audio/flac"))
        ),
        videos=cast(Any, _ByPrefix()),
        assets=cast(Any, _ByPrefix()),
        attachments=cast(Any, _Attachments()),
    )
    assert "missing from the box" in str(await fetch(_ctx(), "music:22222222", BIG))


def test_names_keep_to_what_the_sandbox_takes() -> None:
    assert sandbox_inputs._ext("application/x-thing", "report.final.XLSX") == "xlsx"
    assert sandbox_inputs._ext("application/x-thing", "noext") == "bin"
    assert sandbox_inputs._stem("../../etc/pass wd.txt") == "etc-pass-wd"


# --- a crew member's reach (BUILDER_AGENTS_PLAN.md §4.3) --------------------------------------

CREW_IMG = uuid.UUID("aaaaaaaa-0000-4000-8000-00000000000a")
ATT = "88888888-0000-4000-8000-000000000008"


class _CrewImages(_ByPrefix):
    """`get_in_crew`: the crew's own picture, or one handed over; anything else is a miss."""

    def __init__(self) -> None:
        super().__init__(
            SimpleNamespace(id=IMG, blob_sha256="img"),
            SimpleNamespace(id=CREW_IMG, blob_sha256="img"),
        )
        self.asked: list[tuple[str, uuid.UUID, frozenset[uuid.UUID]]] = []

    async def get_in_crew(
        self, _s: object, ref: str, *, chat: uuid.UUID, granted: frozenset[uuid.UUID]
    ) -> Any:
        self.asked.append((ref, chat, granted))
        hit = next((r for r in self.rows if str(r.id).startswith(ref)), None)
        return hit if hit is not None and (hit.id == CREW_IMG or hit.id in granted) else None


CREW_SONG = uuid.UUID("bbbbbbbb-0000-4000-8000-00000000000b")


class _CrewMusic(_ByPrefix):
    """`get_in_crew` for tracks: the crew's own, or one handed over (B4b)."""

    def __init__(self) -> None:
        super().__init__(
            SimpleNamespace(id=SONG, blob_sha256="song", media_type="audio/mpeg"),
            SimpleNamespace(id=CREW_SONG, blob_sha256="song", media_type="audio/mpeg"),
        )

    async def get_in_crew(
        self, _s: object, ref: str, *, chat: uuid.UUID, granted: frozenset[uuid.UUID]
    ) -> Any:
        hit = next((r for r in self.rows if str(r.id).startswith(ref)), None)
        return hit if hit is not None and (hit.id == CREW_SONG or hit.id in granted) else None


def _crew_fetch(images: _CrewImages) -> sandbox_inputs.ArtifactFetch:
    return sandbox_inputs.artifact_inputs(
        maker=cast(Any, None),
        blobs=cast(Any, _Blobs()),
        images=cast(Any, images),
        music=cast(Any, _CrewMusic()),
        videos=cast(Any, _CrewVideos()),
        assets=cast(Any, _ByPrefix()),
        attachments=cast(Any, _Attachments()),
    )


def _child(handover: set[str] | None = None, chat: str | None = CHAT) -> ToolContext:
    from dataclasses import replace

    from jbrain.agent.tree import TreeState

    tree = TreeState()
    tree.handover |= handover or set()
    link = SimpleNamespace(chat=chat) if chat else None
    child = replace(
        _ctx("child-session", frozenset({"view_images", "find_artifacts"})),
        depth=1,
        tree=tree,
    )
    return replace(child, helper=cast(Any, link))


async def test_a_crew_member_loads_its_crews_pictures_and_what_jerv_handed_it() -> None:
    images = _CrewImages()
    fetch = _crew_fetch(images)
    assert await fetch(_child(), "img:aaaaaaaa", BIG) == [("img-aaaaaaaa.png", PNG)]
    assert images.asked[-1] == ("aaaaaaaa", uuid.UUID(CHAT), frozenset())
    # jerv's own picture is a miss until it is handed over.
    assert "crew made or jerv handed over" in str(await fetch(_child(), f"img:{IMG}", BIG))
    granted = _child({f"img:{IMG}"})
    assert await fetch(granted, f"img:{IMG}", BIG) == [("img-11111111.png", PNG)]


async def test_a_crew_member_loads_an_upload_only_by_hand_over_from_jervs_chat() -> None:
    fetch = _crew_fetch(_CrewImages())
    assert "crew made or jerv handed over" in str(await fetch(_child(), f"att:{ATT}", BIG))
    got = await fetch(_child({f"att:{ATT}"}), f"att:{ATT}", BIG)
    assert got == [("att-88888888-Sales-Q4.csv", b"a,b\n1,2\n")]
    # A shortened id is no grant's: hand-overs name the whole id.
    assert "crew made or jerv handed over" in str(
        await fetch(_child({f"att:{ATT}"}), "att:88888888", BIG)
    )
    # A bare whole id falls back to a handed-over upload.
    assert await fetch(_child({f"att:{ATT}"}), ATT, BIG) == got
    other = "99999999-0000-4000-8000-000000000009"
    # Granted, but not an upload of jerv's chat: still a miss.
    assert "crew made or jerv handed over" in str(
        await fetch(_child({f"att:{other}"}), f"att:{other}", BIG)
    )


async def test_a_crew_member_loads_its_crews_tracks_and_what_jerv_handed_it() -> None:
    fetch = _crew_fetch(_CrewImages())
    assert await fetch(_child(), "music:bbbbbbbb", BIG) == [("music-bbbbbbbb.mp3", b"ID3 song")]
    # The owner's track is a miss until jerv hands it over.
    assert "crew made or jerv handed over" in str(await fetch(_child(), f"music:{SONG}", BIG))
    got = await fetch(_child({f"music:{SONG}"}), f"music:{SONG}", BIG)
    assert got == [("music-22222222.mp3", b"ID3 song")]


CREW_VID = uuid.UUID("cccccccc-0000-4000-8000-00000000000c")


class _CrewVideos(_ByPrefix):
    """`get_in_crew` for made videos: the crew's own, or one handed over."""

    def __init__(self) -> None:
        super().__init__(
            SimpleNamespace(id=VID, blob_sha256="vid", status="done"),
            SimpleNamespace(id=CREW_VID, blob_sha256="vid", status="done"),
            SimpleNamespace(id=RENDERING, blob_sha256=None, status="rendering"),
        )

    async def get_in_crew(
        self, _s: object, ref: str, *, chat: uuid.UUID, granted: frozenset[uuid.UUID]
    ) -> Any:
        hit = next((r for r in self.rows if str(r.id).startswith(ref)), None)
        mine = hit is not None and (hit.id == CREW_VID or hit.id in granted)
        return hit if mine else None


def _crew_fetch_all() -> sandbox_inputs.ArtifactFetch:
    return sandbox_inputs.artifact_inputs(
        maker=cast(Any, None),
        blobs=cast(Any, _Blobs()),
        images=cast(Any, _CrewImages()),
        music=cast(Any, _CrewMusic()),
        videos=cast(Any, _CrewVideos()),
        assets=cast(
            Any,
            _ByPrefix(
                SimpleNamespace(
                    id=MANIFEST,
                    agent_session_id=uuid.UUID(CHAT),
                    manifest={"narration": [{"name": "n1.wav", "sha256": "n1"}]},
                )
            ),
        ),
        attachments=cast(Any, _Attachments()),
    )


async def test_a_crew_member_loads_its_crews_videos_and_what_jerv_handed_it() -> None:
    """owner 2026-12-23: "Builders should be able to take all artifacts"."""
    fetch = _crew_fetch_all()
    assert await fetch(_child(), "genvideo:cccccccc", BIG) == [("video-cccccccc.mp4", b"mp4 bytes")]
    assert "crew made or jerv handed over" in str(await fetch(_child(), f"genvideo:{VID}", BIG))
    got = await fetch(_child({f"genvideo:{VID}"}), f"video:{VID}", BIG)
    assert got == [(f"video-{str(VID)[:8]}.mp4", b"mp4 bytes")]
    unready = await fetch(_child({f"genvideo:{RENDERING}"}), f"genvideo:{RENDERING}", BIG)
    assert "has no finished file yet (rendering)" in str(unready)


async def test_a_reviewer_loads_no_video_or_narration_however_the_turn_handed_them() -> None:
    """The handover set is the turn's: a reviewer's view_images must not open a builder's
    handed video or narration to its run_python."""
    from dataclasses import replace

    handed = _child({f"genvideo:{VID}", f"narr:{MANIFEST}"})
    reviewer = replace(handed, agent_tools=frozenset({"view_images", "run_python"}))
    fetch = _crew_fetch_all()
    for ref in (f"video:{VID}", f"genvideo:{VID}", str(VID), "genvideo:cccccccc"):
        out = str(await fetch(reviewer, ref, BIG))
        assert out.startswith("artifacts:") and "mp4" not in out
    assert "no tool that works with narr" in str(await fetch(reviewer, f"narr:{MANIFEST}", BIG))


async def test_a_crew_member_loads_jervs_narration_only_by_hand_over() -> None:
    fetch = _crew_fetch_all()
    assert "crew made or jerv handed over" in str(await fetch(_child(), f"narr:{MANIFEST}", BIG))
    got = await fetch(_child({f"narr:{MANIFEST}"}), f"narr:{MANIFEST}", BIG)
    assert got == [("narr-55555555-n1.wav", b"RIFF n1")]


async def test_a_crew_member_with_no_crew_link_loads_nothing() -> None:
    out = str(await _crew_fetch(_CrewImages())(_child(chat=None), "img:aaaaaaaa", BIG))
    assert "crew made or jerv handed over" in out
