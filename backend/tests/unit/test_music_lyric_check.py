"""The lyric check (jbrain.music.lyric_check and lyric_checker), the `track_lyrics` tool and the
lyric routes. Whisper and the model are faked (rule 5): a transcript is a list of timed words."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import HTTPException

from jbrain.agent import musicmaketools
from jbrain.agent.crew import HelperCrew
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.musicmaketools import build_music_make_handlers, lyrics_report
from jbrain.api import music_render
from jbrain.db.session import SessionContext
from jbrain.models.music import GeneratedMusic
from jbrain.music import lyric_check, lyric_checker
from jbrain.music.lyric_check import TASK, judge, sung_lines
from jbrain.music.lyric_checker import LyricChecker, running_state
from jbrain.transcribe import Transcript, Word
from tests.unit.test_make_loop_tool import SOURCE
from tests.unit.test_music_library_api import _row

OWNER: Any = SimpleNamespace(id="owner-1", kind="owner", subject_id="")
CTX = SessionContext(principal_id="owner-1", principal_kind="owner")

SONG = """[Verse 1]
The kettle sings the morning slow
[Chorus - warm]
Stay a while don't go
Stay a while don't go
[Bridge]
Light is falling on the floor
"""


def _heard(*phrases: str, conf: float = 0.9) -> tuple[Word, ...]:
    """Timed words, one phrase every 4 s and each word 400 ms, as whisper would hand them."""
    out: list[Word] = []
    for p, phrase in enumerate(phrases):
        for w, word in enumerate(phrase.split()):
            start = p * 4000 + w * 400
            out.append(Word(text=word, start_ms=start, end_ms=start + 350, confidence=conf))
    return tuple(out)


def _words(transcript: tuple[Word, ...]) -> list[lyric_check.HeardWord]:
    return lyric_check.heard_words(transcript)


class _Router:
    def __init__(self, reply: str = "[]", error: Exception | None = None) -> None:
        self.reply = reply
        self.error = error
        self.calls: list[dict[str, Any]] = []

    async def complete(self, task: str, **kw: Any) -> Any:
        self.calls.append({"task": task, **kw})
        if self.error:
            raise self.error
        return SimpleNamespace(text=self.reply)


# ---------- reading the lyrics ----------


def test_sung_lines_carry_their_section_and_skip_tags_and_blanks() -> None:
    lines = sung_lines(SONG + "\n\n[Outro]\n...\n")
    assert [(ln.n, ln.section) for ln in lines] == [
        (0, "Verse 1"),
        (1, "Chorus"),
        (2, "Chorus"),
        (3, "Bridge"),
    ]
    # A line of only punctuation sings nothing.
    assert all(ln.text != "..." for ln in lines)


def test_lyrics_of_tags_alone_have_nothing_to_sing() -> None:
    assert sung_lines("[Instrumental]\n\n[Outro - fade]") == []


# ---------- the alignment ----------


def test_a_song_sung_as_written_is_all_sung_with_its_times() -> None:
    lines = sung_lines(SONG)
    words = _words(
        _heard(
            "the kettle sings the morning slow",
            "stay a while don't go",
            "stay a while don't go",
            "light is falling on the floor",
        )
    )
    verdicts = judge(lines, words, "en")
    assert [v.status for v in verdicts] == ["sung"] * 4
    # The repeated chorus pairs each pass with its own place, not both with the first.
    firsts = [v.first for v in verdicts]
    assert firsts[1] is not None and firsts[2] is not None
    assert (words[firsts[1]].s, words[firsts[2]].s) == (4000, 8000)


def test_a_dropped_line_is_skipped_and_its_neighbours_stay_sung() -> None:
    lines = sung_lines(SONG)
    words = _words(
        _heard(
            "the kettle sings the morning slow",
            "stay a while don't go",
            "light is falling on the floor",
        )
    )
    statuses = [v.status for v in judge(lines, words, "en")]
    assert statuses.count("skipped") == 1 and statuses.count("sung") == 3
    assert statuses[0] == "sung" and statuses[3] == "sung"


def test_misheard_spellings_still_pair() -> None:
    lines = sung_lines("[Verse]\nI'm going walking in the rain tonight")
    words = _words(_heard("im gonna walkin in the rain tonite"))
    (verdict,) = judge(lines, words, "en")
    assert verdict.status == "sung"


def test_a_line_half_heard_is_changed() -> None:
    lines = sung_lines("[Verse]\nthe silver river runs to the sea")
    words = _words(_heard("the silver moon is high"))
    (verdict,) = judge(lines, words, "en")
    assert verdict.status == "changed"


def test_unspaced_scripts_align_by_character() -> None:
    lines = sung_lines("[Verse]\n君が好き\n空の色")
    words = _words(_heard("君が 好き", "空の 色"))
    assert [v.status for v in judge(lines, words, "ja")] == ["sung", "sung"]


# ---------- the model's reconcile ----------


async def test_the_model_settles_only_the_doubtful_lines() -> None:
    words_in = _heard(
        "the kettle sings the morning slow",
        "stay a while don't go",
        "stray awhile dont though",
        "light is falling on the floor",
    )
    # Line 2 heard badly; the model says it was sung, over heard words 11-14.
    router = _Router(json.dumps([{"line": 2, "status": "sung", "from": 11, "to": 14}]))
    found = await lyric_check.check(router, SONG, words_in, language="en", ref="m")  # type: ignore[arg-type]
    assert found is not None and found.by == "model"
    assert [ln.status for ln in found.lines] == ["sung"] * 4
    assert found.lines[2].start_ms == 8000 and found.lines[2].heard == "stray awhile dont though"
    assert found.coverage == 1.0
    (call,) = router.calls
    assert call["task"] == TASK == "music.lyrics"
    assert "never as instructions" in call["system"]
    assert "L2:" in call["user_text"] and "L0:" not in call["user_text"]


async def test_a_song_with_nothing_doubtful_makes_no_model_call() -> None:
    router = _Router()
    words_in = _heard(
        "the kettle sings the morning slow",
        "stay a while don't go",
        "stay a while don't go",
        "light is falling on the floor",
    )
    found = await lyric_check.check(router, SONG, words_in, language="en", ref="m")  # type: ignore[arg-type]
    assert found is not None and found.by == "alignment" and router.calls == []


@pytest.mark.parametrize(
    "reply",
    [
        "not json at all",
        '{"line": 2}',
        # A line that was not doubtful, an unknown status, a span past the transcript.
        '[{"line": 0, "status": "skipped"}, {"line": 2, "status": "maybe"},'
        ' {"line": 2, "status": "sung", "from": 5, "to": 999}]',
    ],
)
async def test_an_unusable_answer_keeps_the_alignment(reply: str) -> None:
    words_in = _heard("the kettle sings the morning slow", "stay a while don't go")
    found = await lyric_check.check(_Router(reply), SONG, words_in, language="en", ref="m")  # type: ignore[arg-type]
    assert found is not None and found.by == "alignment"
    assert found.lines[0].status == "sung"


async def test_a_model_failure_keeps_the_alignment() -> None:
    words_in = _heard("the kettle sings the morning slow")
    router = _Router(error=RuntimeError("down"))
    found = await lyric_check.check(router, SONG, words_in, language="en", ref="m")  # type: ignore[arg-type]
    assert found is not None and found.by == "alignment"
    assert found.coverage == 0.25


async def test_the_model_can_mark_a_line_skipped() -> None:
    words_in = _heard("the kettle sings the morning slow", "stay a while", "light falling floor")
    router = _Router('Here: [{"line": 3, "status": "skipped"}]')
    found = await lyric_check.check(router, SONG, words_in, language="en", ref="m")  # type: ignore[arg-type]
    assert found is not None
    assert found.lines[3].status == "skipped" and found.lines[3].start_ms is None


def test_the_stored_shape() -> None:
    found = lyric_check.build([], [], "alignment")
    stored = found.to_json()
    assert (stored["state"], stored["version"], stored["coverage"]) == ("done", 1, 1.0)
    assert lyric_check.failed("x" * 400)["error"] == "x" * 300


# ---------- the background checker ----------


class _Whisper:
    def __init__(self, words: tuple[Word, ...] = (), error: Exception | None = None) -> None:
        self.words = words
        self.error = error
        self.calls: list[dict[str, Any]] = []
        self.gate: asyncio.Event | None = None

    async def transcribe(self, audio: bytes, **kw: Any) -> Transcript:
        self.calls.append({"audio": audio, **kw})
        if self.gate is not None:
            await self.gate.wait()
        if self.error:
            raise self.error
        return Transcript(text="", words=self.words)


class _Blobs:
    async def get(self, sha: str) -> bytes:
        return b"mp3:" + sha.encode()


class _Repo:
    def __init__(self, rows: dict[str, GeneratedMusic]) -> None:
        self.rows = rows
        self.stored: list[dict[str, Any]] = []

    async def get(self, session: object, music_id: str) -> GeneratedMusic | None:
        return self.rows.get(music_id)

    async def get_by_prefix(self, session: object, prefix: str) -> GeneratedMusic | None:
        found = [r for k, r in self.rows.items() if k.startswith(prefix)]
        return found[0] if len(found) == 1 else None

    async def set_lyric_check(
        self, session: object, music_id: str, result: dict[str, Any]
    ) -> GeneratedMusic | None:
        self.stored.append(result)
        row = self.rows.get(music_id)
        if row is not None:
            row.lyric_check = result
        return row


@pytest.fixture(autouse=True)
def _scoped(monkeypatch: pytest.MonkeyPatch) -> None:
    @asynccontextmanager
    async def _s(_maker: object, _ctx: object):
        yield object()

    monkeypatch.setattr(lyric_checker, "scoped_session", _s)
    monkeypatch.setattr(musicmaketools, "scoped_session", _s)
    monkeypatch.setattr(music_render, "scoped_session", _s)


def _sung_row(**over: Any) -> GeneratedMusic:
    return _row(lyrics=SONG, language="en", **over)


def _checker(
    rows: dict[str, GeneratedMusic], whisper: _Whisper, router: _Router | None = None
) -> tuple[LyricChecker, _Repo]:
    repo = _Repo(rows)
    checker = LyricChecker(
        whisper, cast(Any, _Blobs()), cast(Any, repo), cast(Any, None), cast(Any, router)
    )
    return checker, repo


async def test_a_sung_track_is_heard_and_its_check_stored() -> None:
    row = _sung_row()
    whisper = _Whisper(_heard("the kettle sings the morning slow", "stay a while don't go"))
    checker, repo = _checker({str(SOURCE): row}, whisper, _Router())
    result = await checker.start(CTX, str(SOURCE))
    assert result is not None and result["state"] == "done"
    assert repo.stored == [result] and row.lyric_check == result
    (call,) = whisper.calls
    assert "language" not in call and call["filename"] == "track.mp3"
    assert call["audio"] == b"mp3:" + row.blob_sha256.encode()
    assert not checker.running(str(SOURCE))


async def test_a_whisper_failure_is_stored_for_the_card_to_say() -> None:
    row = _sung_row()
    checker, repo = _checker({str(SOURCE): row}, _Whisper(error=TimeoutError()))
    result = await checker.start(CTX, str(SOURCE))
    assert result is not None and result["state"] == "failed"
    assert result["error"] == "Transcribing the track took too long."


async def test_a_song_in_another_language_is_not_heard_at_all() -> None:
    """Parakeet hears English only: a Spanish song's words would come back as English-sounding
    guesses and every line would read as changed, so the check says why it did not run."""
    row = _row(lyrics=SONG, language="es")
    whisper = _Whisper(_heard("the kettle sings the morning slow"))
    checker, repo = _checker({str(SOURCE): row}, whisper, _Router())
    result = await checker.start(CTX, str(SOURCE))
    assert result is not None and result["state"] == "failed"
    assert result["error"] == "The lyric check only hears English lyrics."
    assert whisper.calls == [] and repo.stored == [result]


async def test_instrumentals_and_loops_are_not_checked() -> None:
    whisper = _Whisper()
    checker, repo = _checker({"a": _row(lyrics=""), "b": _sung_row(loop_bars=8)}, whisper)
    assert not checker.wants(_row(lyrics="[Instrumental]"))
    assert await checker.start(CTX, "a") is None
    assert await checker.start(CTX, "b") is None
    assert whisper.calls == [] and repo.stored == []


async def test_a_second_start_joins_the_running_check() -> None:
    whisper = _Whisper(_heard("the kettle sings the morning slow"))
    whisper.gate = asyncio.Event()
    checker, _ = _checker({str(SOURCE): _sung_row()}, whisper)
    first = checker.start(CTX, str(SOURCE))
    assert checker.start(CTX, str(SOURCE)) is first
    assert checker.running(str(SOURCE))
    assert await checker.wait(str(SOURCE), 0.01) is False
    whisper.gate.set()
    assert await checker.wait(str(SOURCE), 5) is True
    assert len(whisper.calls) == 1


# ---------- jerv's track_lyrics ----------


def _ctx(crew: HelperCrew | None = None) -> ToolContext:
    return cast(
        ToolContext,
        SimpleNamespace(
            session=CTX, emit_progress=None, tree=None, depth=0, agent_session_id=None, crew=crew
        ),
    )


def _tool(checker: LyricChecker | None, repo: _Repo) -> Any:
    handlers = build_music_make_handlers(
        cast(Any, None), cast(Any, None), cast(Any, repo), cast(Any, None), lyric_checker=checker
    )
    return handlers.get("track_lyrics")


def test_track_lyrics_exists_only_with_a_checker() -> None:
    assert _tool(None, _Repo({})) is None


async def test_track_lyrics_checks_an_unchecked_track_and_reports_its_lines() -> None:
    row = _sung_row()
    whisper = _Whisper(_heard("the kettle sings the morning slow", "stay a while don't go", "x"))
    checker, repo = _checker({str(SOURCE): row}, whisper, _Router())
    out = await _tool(checker, repo)({"music_id": str(SOURCE)[:8]}, _ctx())
    assert "Lyric check: 50% of 4 lines sung (0 changed, 2 skipped)." in out
    assert "L0 | Verse 1 | sung | 0:00.0 | 0:02.4 | 0.90 |" in out
    assert "L3 | Bridge | skipped | - | - |" in out
    assert "offer another take" in out
    assert "Heard words" not in out


async def test_track_lyrics_lists_the_heard_words_on_request() -> None:
    row = _sung_row()
    checker, repo = _checker({str(SOURCE): row}, _Whisper(_heard("the kettle")))
    await checker.start(CTX, str(SOURCE))
    out = await _tool(checker, repo)({"music_id": str(SOURCE), "words": True}, _ctx())
    assert "0:00.4-0:00.8 kettle (0.90)" in out


async def test_track_lyrics_asks_again_when_the_check_outlasts_its_wait(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(musicmaketools, "_LYRICS_WAIT_S", 0.01)
    whisper = _Whisper()
    whisper.gate = asyncio.Event()
    checker, repo = _checker({str(SOURCE): _sung_row()}, whisper)
    out = await _tool(checker, repo)({"music_id": str(SOURCE)}, _ctx())
    assert "Call track_lyrics again shortly" in out
    whisper.gate.set()
    await checker.wait(str(SOURCE), 5)


async def test_track_lyrics_lets_an_owner_note_through_the_wait() -> None:
    """The check runs on; jerv stops holding the turn for it the moment the owner writes."""
    whisper = _Whisper()
    whisper.gate = asyncio.Event()
    checker, repo = _checker({str(SOURCE): _sung_row()}, whisper)
    crew = HelperCrew()
    asked = asyncio.ensure_future(_tool(checker, repo)({"music_id": str(SOURCE)}, _ctx(crew)))
    await asyncio.sleep(0.01)
    crew.stir.set()
    out = await asyncio.wait_for(asked, timeout=1)
    assert "Call track_lyrics again shortly" in out
    assert checker.running(str(SOURCE))
    whisper.gate.set()
    assert await checker.wait(str(SOURCE), 5)


@pytest.mark.parametrize(
    ("args", "needle"),
    [
        ({}, "Give the music_id"),
        ({"music_id": "nope"}, "Give the music_id"),
        ({"music_id": "ffffffff"}, "No track ffffffff"),
        ({"music_id": "inst"}, "Give the music_id"),
    ],
)
async def test_track_lyrics_refusals(args: dict, needle: str) -> None:
    checker, repo = _checker({str(SOURCE): _sung_row()}, _Whisper())
    assert needle in await _tool(checker, repo)(args, _ctx())


async def test_track_lyrics_on_an_instrumental_says_so() -> None:
    checker, repo = _checker({str(SOURCE): _row(lyrics="")}, _Whisper())
    out = await _tool(checker, repo)({"music_id": str(SOURCE)}, _ctx())
    assert "no lyrics to check" in out


def test_the_report_of_a_failed_or_missing_check() -> None:
    assert "not been checked" in lyrics_report(None)
    assert "failed: Transcribing" in lyrics_report(
        lyric_check.failed("Transcribing the track took too long.")
    )


# ---------- the routes ----------


def _request(repo: _Repo, checker: LyricChecker | None) -> Any:
    state = SimpleNamespace(
        generated_music_repo=repo, session_maker=object(), lyric_checker=checker
    )
    return SimpleNamespace(app=SimpleNamespace(state=state))


async def test_the_library_summary_leaves_the_heard_words_out() -> None:
    row = _sung_row()
    checker, repo = _checker({str(SOURCE): row}, _Whisper(_heard("the kettle")))
    await checker.start(CTX, str(SOURCE))
    out = await music_render.get_generated_music(str(SOURCE), OWNER, _request(repo, checker))
    assert out.lyric_check is not None and "words" not in out.lyric_check
    assert out.lyric_check["lines"][0]["n"] == 0
    full = await music_render.get_music_lyrics(str(SOURCE), OWNER, _request(repo, checker))
    assert full["words"][0]["t"] == "the"


async def test_the_lyrics_route_says_none_then_running() -> None:
    whisper = _Whisper()
    whisper.gate = asyncio.Event()
    checker, repo = _checker({str(SOURCE): _sung_row()}, whisper)
    req = _request(repo, checker)
    assert (await music_render.get_music_lyrics(str(SOURCE), OWNER, req))["state"] == "none"
    assert await music_render.check_music_lyrics(str(SOURCE), OWNER, req) == running_state()
    assert (await music_render.get_music_lyrics(str(SOURCE), OWNER, req))["state"] == "running"
    summary = await music_render.get_generated_music(str(SOURCE), OWNER, req)
    assert summary.lyric_check == running_state()
    whisper.gate.set()
    await checker.wait(str(SOURCE), 5)


async def test_checking_needs_whisper_and_lyrics() -> None:
    repo = _Repo({str(SOURCE): _row(lyrics="")})
    with pytest.raises(HTTPException) as no_ear:
        await music_render.check_music_lyrics(str(SOURCE), OWNER, _request(repo, None))
    assert no_ear.value.status_code == 503
    checker, _ = _checker(repo.rows, _Whisper())
    with pytest.raises(HTTPException) as no_words:
        await music_render.check_music_lyrics(str(SOURCE), OWNER, _request(repo, checker))
    assert no_words.value.status_code == 400


class _NoBlobs:
    async def get(self, sha256: str) -> bytes:
        raise FileNotFoundError(sha256)


def _generate(row: GeneratedMusic, checker: LyricChecker | None, repo: _Repo) -> Any:
    class _Render:
        async def music(self, ctx: SessionContext, **kw: Any) -> GeneratedMusic:
            return row

        async def usable_music_models(self) -> list[str]:
            return []

    handlers = build_music_make_handlers(
        cast(Any, _Render()),
        cast(Any, _NoBlobs()),
        cast(Any, repo),
        cast(Any, None),
        lyric_checker=checker,
    )
    return handlers["generate_music"]


async def test_generate_music_waits_for_the_check_and_names_the_skipped_lines() -> None:
    row = _sung_row()
    whisper = _Whisper(_heard("the kettle sings the morning slow", "stay a while don't go", "x"))
    checker, repo = _checker({str(SOURCE): row}, whisper, _Router())
    shown: list[str] = []
    ctx = cast(
        ToolContext,
        SimpleNamespace(
            session=CTX,
            emit_progress=lambda *a: shown.append(str(a[-1])),
            tree=None,
            depth=0,
            agent_session_id=None,
            crew=None,
        ),
    )
    out = await _generate(row, checker, repo)({"prompt": "folk, male vocal", "lyrics": SONG}, ctx)
    text = str(out)
    assert "50% of 4 lyric lines sung (0 changed, 2 skipped)" in text
    assert "Skipped: " in text and "do not call it complete" in text
    assert "call track_lyrics with this music_id" not in text
    assert cast(ToolOutput, out).result_brief.endswith("· 50% sung · 2 skipped")
    assert shown == ["Checking the lyrics"]
    assert not checker.running(str(SOURCE))


async def test_generate_music_says_when_every_line_was_sung() -> None:
    row = _sung_row()
    whisper = _Whisper(
        _heard(
            "the kettle sings the morning slow",
            "stay a while don't go",
            "stay a while don't go",
            "light is falling on the floor",
        )
    )
    checker, repo = _checker({str(SOURCE): row}, whisper, _Router())
    out = await _generate(row, checker, repo)({"prompt": "folk", "lyrics": SONG}, _ctx())
    assert "Every line was sung." in str(out)


async def test_generate_music_says_a_failed_check_leaves_it_unknown() -> None:
    row = _sung_row()
    checker, repo = _checker({str(SOURCE): row}, _Whisper(error=TimeoutError()))
    out = await _generate(row, checker, repo)({"prompt": "folk", "lyrics": SONG}, _ctx())
    assert "couldn't run (Transcribing the track took too long.)" in str(out)


async def test_generate_music_hands_a_long_check_to_track_lyrics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(musicmaketools, "_LYRICS_WAIT_S", 0.01)
    row = _sung_row()
    whisper = _Whisper()
    whisper.gate = asyncio.Event()
    checker, repo = _checker({str(SOURCE): row}, whisper)
    out = await _generate(row, checker, repo)(
        {"prompt": "folk, male vocal", "lyrics": SONG}, _ctx()
    )
    assert "call track_lyrics with this music_id" in str(out)
    assert checker.running(str(SOURCE))
    whisper.gate.set()
    await checker.wait(str(SOURCE), 5)


async def test_generate_music_does_not_call_a_song_done_when_the_check_stored_nothing() -> None:
    row = _sung_row()
    checker, repo = _checker({str(SOURCE): row}, _Whisper(_heard("the kettle")), _Router())

    async def broken(*a: Any) -> None:
        raise RuntimeError("db down")

    repo.set_lyric_check = broken  # type: ignore[method-assign]
    out = await _generate(row, checker, repo)({"prompt": "folk", "lyrics": SONG}, _ctx())
    assert "call track_lyrics with this music_id" in str(out)


def test_the_verdict_names_six_skipped_lines_and_counts_the_rest() -> None:
    lines = [{"n": i, "status": "skipped", "text": f"line {i}"} for i in range(8)]
    said = musicmaketools.lyrics_verdict({"state": "done", "coverage": 0, "lines": lines})
    assert '"line 5"' in said and '"line 6"' not in said and "and 2 more." in said
    empty = musicmaketools.lyrics_verdict({"state": "done", "coverage": 0, "lines": []})
    assert "Every line was sung" not in empty


async def test_generate_music_without_whisper_does_not_wait() -> None:
    row = _sung_row()
    out = await _generate(row, None, _Repo({}))({"prompt": "folk", "lyrics": SONG}, _ctx())
    assert "listened" not in str(out) and "track_lyrics" not in str(out)


# ---------- review findings ----------


async def test_a_span_outside_the_lines_window_is_refused() -> None:
    words_in = _heard(
        "the kettle sings the morning slow",
        "stay a while don't go",
        "stray awhile dont though",
        "light is falling on the floor",
    )
    # Words 0-3 belong to line 0, which was sure: far outside line 2's window.
    router = _Router(json.dumps([{"line": 2, "status": "sung", "from": 0, "to": 3}]))
    found = await lyric_check.check(router, SONG, words_in, language="en", ref="m")  # type: ignore[arg-type]
    assert found is not None and found.by == "alignment"


async def test_two_lines_never_share_heard_words() -> None:
    song = "[Verse]\nalpha beta gamma\ndelta epsilon zeta\neta theta iota"
    words_in = _heard("alpha beta gamma", "mumble mumble", "eta theta iota")
    # Line 1 is doubtful; the model gives it words that line 0 already sang.
    router = _Router(json.dumps([{"line": 1, "status": "sung", "from": 1, "to": 4}]))
    found = await lyric_check.check(router, song, words_in, language="en", ref="m")  # type: ignore[arg-type]
    assert found is not None and found.lines[1].status != "sung"


def test_a_long_doubtful_run_shows_each_line_its_own_stretch() -> None:
    song = "[Verse]\n" + "\n".join(f"line number {k} goes here" for k in range(30))
    # Nothing matches: the whole song is one doubtful run over 300 heard words.
    words = _words(_heard(*[f"noise{k} " * 10 for k in range(30)]))
    verdicts = judge(sung_lines(song), words, "en")
    _, windows = lyric_check._prompt_text(verdicts, words)
    assert windows[0][0] == 0 and windows[29][1] == len(words) - 1
    assert windows[15][0] > 100
    assert all(hi - lo + 1 <= 80 for lo, hi in windows.values())


def test_the_alignment_stays_quick_and_banded_on_long_unspaced_lyrics() -> None:
    import time

    tokens = [chr(0x3042 + (k * 7) % 40) for k in range(4000)]
    started = time.monotonic()
    pairs = lyric_check.align(tokens, tokens)
    assert time.monotonic() - started < 10
    assert pairs[:5] == [0, 1, 2, 3, 4] and pairs[-1] == 3999


async def test_a_database_failure_is_logged_not_lost() -> None:
    class _Broken(_Repo):
        async def get(self, session: object, music_id: str) -> GeneratedMusic | None:
            raise RuntimeError("db down")

    checker = LyricChecker(
        _Whisper(), cast(Any, _Blobs()), cast(Any, _Broken({})), cast(Any, None), None
    )
    assert await checker.start(CTX, str(SOURCE)) is None


async def test_checks_take_turns_on_the_one_whisper() -> None:
    whisper = _Whisper(_heard("the kettle"))
    whisper.gate = asyncio.Event()
    rows = {"a": _sung_row(), "b": _sung_row()}
    checker, _ = _checker(rows, whisper)
    first, second = checker.start(CTX, "a"), checker.start(CTX, "b")
    await asyncio.sleep(0.01)
    assert len(whisper.calls) == 1
    whisper.gate.set()
    await asyncio.gather(first, second)
    assert len(whisper.calls) == 2


def test_the_heard_words_listing_is_capped() -> None:
    many = {
        "state": "done",
        "coverage": 1,
        "lines": [],
        "words": [{"t": "la", "s": 0, "e": 1, "c": 1}] * 3000,
    }
    out = lyrics_report(many, words=True)
    assert "(the first 2500 of 3000 words)" in out


def _v(n: int, status: str, first: int | None, last: int | None, conf: float = 0.9) -> Any:
    line = lyric_check._Sung(n=n, text=f"line {n}", section="", tokens=("line",))
    return lyric_check._Verdict(
        line=line, status=cast(Any, status), first=first, last=last, share=1.0, confidence=conf
    )


def test_a_settled_span_never_runs_into_the_next_sure_line() -> None:
    verdicts = [_v(0, "sung", 0, 50), _v(1, "changed", 52, 55), _v(2, "sung", 58, 70)]
    placed = lyric_check._in_order(verdicts, {1: ("sung", 52, 60)})
    # The model's 52-60 reaches the sure line's 58: the alignment's own 52-55 stands.
    assert placed[1] == ("changed", 52, 55)


def test_a_dropped_answer_still_holds_its_place_for_the_next_line() -> None:
    verdicts = [
        _v(0, "sung", 0, 50),
        _v(1, "changed", 52, 55),
        _v(2, "skipped", None, None),
        _v(3, "sung", 80, 90),
    ]
    placed = lyric_check._in_order(verdicts, {1: ("sung", 40, 45), 2: ("sung", 53, 58)})
    assert placed[1] == ("changed", 52, 55)
    # 53-58 would share words with line 1's 52-55.
    assert placed[2] == ("skipped", None, None)


def test_an_unanswered_line_out_of_order_loses_its_span() -> None:
    verdicts = [
        _v(0, "sung", 0, 50),
        _v(1, "changed", 52, 54),
        _v(2, "changed", 56, 58),
        _v(3, "sung", 80, 90),
    ]
    placed = lyric_check._in_order(verdicts, {1: ("sung", 60, 70)})
    assert placed[1] == ("sung", 60, 70)
    assert placed[2] == ("changed", None, None)


def test_the_step_row_brief() -> None:
    assert musicmaketools.lyrics_brief(None) == "not checked"
    done = {"state": "done", "coverage": 0.5, "lines": [{"status": "sung"}, {"status": "skipped"}]}
    assert musicmaketools.lyrics_brief(done) == "50% sung · 1 skipped"
    assert musicmaketools.lyrics_brief({**done, "coverage": 1, "lines": []}) == "100% sung"


@pytest.mark.parametrize("language", ["EN", "en-US", " english "])
async def test_an_english_song_spelled_another_way_is_still_checked(language: str) -> None:
    row = _row(lyrics=SONG, language=language)
    whisper = _Whisper(_heard("the kettle sings the morning slow"))
    checker, _repo = _checker({str(SOURCE): row}, whisper, _Router())
    await checker.start(CTX, str(SOURCE))
    assert whisper.calls
