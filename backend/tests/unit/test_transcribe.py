"""WhisperCppClient: the verbose_json request shape and the tolerant parse into
words (text + ms span + confidence). A MockTransport answers offline.
"""

import json
from collections.abc import Callable

import httpx
import pytest

from jbrain.transcribe import (
    SttRoute,
    Transcript,
    WhisperCppClient,
    Word,
    install_stt_route,
    parse_transcript,
    tts_stt_parakeet_url,
)

WAV = b"RIFF....fake-audio-bytes"

Handler = Callable[[httpx.Request], httpx.Response]


def make_client(handler: Handler) -> WhisperCppClient:
    return WhisperCppClient(
        "http://gw/v1", "whisper-large-v3", transport=httpx.MockTransport(handler)
    )


VERBOSE = {
    "language": "en",
    "duration": 1.1,
    "text": "Hello world.",
    "segments": [
        {
            "avg_logprob": -0.2,
            "text": " Hello world.",
            "start": 0.0,
            "end": 1.1,
            "tokens": [
                {"text": " Hello", "start": 0.0, "end": 0.5, "p": 0.9},
                {"text": " world", "start": 0.5, "end": 1.0, "p": 0.4},
                {"text": ".", "start": 1.0, "end": 1.1, "p": 0.8},
            ],
        }
    ],
}


@pytest.mark.asyncio
async def test_posts_verbose_json_multipart_and_parses_words() -> None:
    seen: dict[str, object] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"] = str(req.url)
        seen["body"] = req.content
        return httpx.Response(200, json=VERBOSE)

    result = await make_client(handler).transcribe(WAV, filename="memo.wav", media_type="audio/wav")

    assert seen["url"] == "http://gw/v1/audio/transcriptions"
    assert b'name="model"' in bytes(seen["body"])  # type: ignore[arg-type]
    assert b"verbose_json" in bytes(seen["body"])  # type: ignore[arg-type]
    assert result.text == "Hello world." and result.language == "en"
    assert result.duration_ms == 1100
    # Sub-word tokens fold into words; punctuation attaches to its word; confidence
    # is the mean of a word's token probs; spans are milliseconds.
    assert [(w.text, w.start_ms, w.end_ms) for w in result.words] == [
        ("Hello", 0, 500),
        ("world.", 500, 1100),
    ]
    assert result.words[0].confidence == 0.9
    assert result.words[1].confidence == pytest.approx(0.6)  # mean(0.4, 0.8)


@pytest.mark.asyncio
async def test_the_encoder_window_is_sent_only_when_a_caller_asks() -> None:
    """`audio_ctx` is the one lever that touches whisper's real cost, and it is dangerous
    by default.

    Whisper's encoder always processes a fixed 30 seconds of mel, which is why the room panel
    measured 9,564 ms and 9,549 ms on utterances of very different length. Trimming the window
    is the fix — and trimming it for EVERY caller would truncate the agent's arbitrary-length
    recordings, so the absence of the field matters as much as its presence.
    """
    seen: dict[str, bytes] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["body"] = req.content
        return httpx.Response(200, json=VERBOSE)

    await make_client(handler).transcribe(WAV, filename="memo.wav", media_type="audio/wav")
    assert b'name="audio_ctx"' not in seen["body"], "a caller that did not ask gets the full window"
    assert b'name="language"' not in seen["body"], "and no language is forced on it either"

    await make_client(handler).transcribe(
        WAV, filename="panel.wav", media_type="audio/wav", audio_ctx=384, language="en"
    )
    body = seen["body"]
    assert b'name="audio_ctx"' in body and b"384" in body
    assert b'name="language"' in body and b"en" in body


def test_whisper_cpp_words_array_is_used_over_integer_tokens() -> None:
    # The real whisper.cpp verbose_json shape: integer token IDs PLUS a per-word
    # `words` array. The words array is the source of truth (the IDs carry no text).
    body = {
        "text": "Sammy talked",
        "segments": [
            {
                "avg_logprob": -0.04,
                "tokens": [2411, 50],
                "words": [
                    {"word": " Sammy", "start": 0.0, "end": 0.5, "probability": 0.9},
                    {"word": " talked", "start": 0.5, "end": 1.0, "probability": 0.4},
                ],
            }
        ],
    }
    tr = parse_transcript(json.dumps(body))
    assert tr.words == (Word("Sammy", 0, 500, 0.9), Word("talked", 500, 1000, 0.4))


def test_integer_tokens_without_words_fall_back_to_one_word_per_segment() -> None:
    # A build that emits only integer token IDs (no `words`) must not yield nothing:
    # the segment becomes one word so color + coarse sync still work.
    body = {
        "segments": [
            {
                "text": " hello world",
                "start": 0.0,
                "end": 2.0,
                "avg_logprob": -0.7,
                "tokens": [1, 2],
            }
        ]
    }
    tr = parse_transcript(json.dumps(body))
    assert len(tr.words) == 1
    assert tr.words[0].text == "hello world" and tr.words[0].end_ms == 2000


def test_token_centiseconds_t0_t1_are_normalized() -> None:
    body = {
        "segments": [
            {
                "avg_logprob": -0.1,
                "tokens": [
                    {"text": " hi", "t0": 0, "t1": 30, "p": 0.95},
                    {"text": " there", "t0": 30, "t1": 80, "p": 0.7},
                ],
            }
        ]
    }
    tr = parse_transcript(json.dumps(body))
    assert tr.text == "hi there"
    assert tr.words[0] == Word("hi", 0, 300, 0.95)  # 30 cs -> 300 ms
    assert tr.words[1] == Word("there", 300, 800, 0.7)


def test_segment_without_tokens_uses_avg_logprob_as_one_word() -> None:
    body = {"segments": [{"text": " whole line", "start": 0.0, "end": 2.0, "avg_logprob": -0.7}]}
    tr = parse_transcript(json.dumps(body))
    assert len(tr.words) == 1
    w = tr.words[0]
    assert w.text == "whole line" and w.start_ms == 0 and w.end_ms == 2000
    assert w.confidence == pytest.approx(0.4966, abs=1e-3)  # exp(-0.7)


def test_missing_token_prob_falls_back_to_segment_confidence() -> None:
    body = {
        "segments": [{"avg_logprob": -0.2, "tokens": [{"text": " hi", "start": 0, "end": 0.4}]}]
    }
    tr = parse_transcript(json.dumps(body))
    assert tr.words[0].confidence == pytest.approx(0.8187, abs=1e-3)  # exp(-0.2)


def test_special_and_timestamp_tokens_are_dropped() -> None:
    body = {
        "segments": [
            {
                "avg_logprob": -0.1,
                "tokens": [
                    {"text": "[_BEG_]", "start": 0, "end": 0},
                    {"text": "<|0.00|>", "start": 0, "end": 0},
                    {"text": " word", "start": 0.0, "end": 0.5, "p": 0.9},
                ],
            }
        ]
    }
    tr = parse_transcript(json.dumps(body))
    assert [w.text for w in tr.words] == ["word"]


def test_plain_text_body_degrades_to_text_only() -> None:
    assert parse_transcript("  just text  ") == Transcript(text="just text")


def test_bare_json_string_is_accepted() -> None:
    assert parse_transcript('"hello"') == Transcript(text="hello")


@pytest.mark.asyncio
async def test_http_error_propagates() -> None:
    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="model loading")

    with pytest.raises(httpx.HTTPStatusError):
        await make_client(handler).transcribe(WAV, filename="a.wav", media_type="audio/wav")


# --- The Settings engine switch: Parakeet first, whisper behind it -------------------------

PARAKEET_BODY = {
    "task": "transcribe",
    "language": "en",
    "duration": 1.2,
    "text": "Hello world.",
    "segments": [
        {
            "id": 0,
            "start": 0.0,
            "end": 1.2,
            "text": "Hello world.",
            "avg_logprob": -0.05,
            "words": [
                {"word": " Hello", "start": 0.08, "end": 0.48, "probability": 0.99},
                {"word": " world.", "start": 0.48, "end": 1.04, "probability": 0.7},
            ],
        }
    ],
}


def _route(engine: str, url: str = "http://tts:8801/v1") -> SttRoute:
    async def load() -> object:
        return engine

    return SttRoute(load, url)


def _routed(handler: Handler, route: SttRoute | None) -> WhisperCppClient:
    return WhisperCppClient(
        "http://gw/v1", "whisper", transport=httpx.MockTransport(handler), route=route
    )


@pytest.mark.asyncio
async def test_parakeet_route_posts_to_tts_stt_without_whisper_fields() -> None:
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json=PARAKEET_BODY)

    result = await _routed(handler, _route("parakeet")).transcribe(
        WAV, filename="a.wav", media_type="audio/wav", audio_ctx=300, language="en"
    )

    assert [str(r.url) for r in seen] == ["http://tts:8801/v1/audio/transcriptions"]
    body = seen[0].content
    assert b'name="audio_ctx"' not in body and b'name="language"' not in body
    assert result.text == "Hello world."
    assert result.words == (
        Word(text="Hello", start_ms=80, end_ms=480, confidence=0.99),
        Word(text="world.", start_ms=480, end_ms=1040, confidence=0.7),
    )


@pytest.mark.asyncio
async def test_whisper_route_goes_straight_to_the_gateway() -> None:
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        return httpx.Response(200, json=VERBOSE)

    await _routed(handler, _route("whisper")).transcribe(
        WAV, filename="a.wav", media_type="audio/wav"
    )

    assert seen == ["http://gw/v1/audio/transcriptions"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        lambda req: httpx.Response(503, text="stt unavailable"),
        lambda req: (_ for _ in ()).throw(httpx.ConnectError("refused", request=req)),
    ],
    ids=["503", "unreachable"],
)
async def test_parakeet_failure_falls_back_to_whisper_on_the_same_call(
    failure: Handler,
) -> None:
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.url.host)
        if req.url.host == "tts":
            return failure(req)
        assert b'name="audio_ctx"' in req.content  # whisper still gets its window trim
        return httpx.Response(200, json=VERBOSE)

    result = await _routed(handler, _route("parakeet")).transcribe(
        WAV, filename="a.wav", media_type="audio/wav", audio_ctx=300
    )

    assert seen == ["tts", "gw"]
    assert result.text == "Hello world."


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("route", "language"),
    [
        (None, None),  # no route installed: a box without tts-stt
        (_route("parakeet", url=""), None),  # TTS server not configured
        (_route("parakeet"), "es"),  # Parakeet v2 is English only
    ],
    ids=["no-route", "no-url", "non-english"],
)
async def test_whisper_serves_when_parakeet_cannot(
    route: SttRoute | None, language: str | None
) -> None:
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.url.host)
        return httpx.Response(200, json=VERBOSE)

    await _routed(handler, route).transcribe(
        WAV, filename="a.wav", media_type="audio/wav", language=language
    )

    assert seen == ["gw"]


@pytest.mark.asyncio
async def test_installed_route_is_used_when_the_client_has_none() -> None:
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.url.host)
        return httpx.Response(200, json=PARAKEET_BODY)

    install_stt_route(_route("parakeet"))
    try:
        await _routed(handler, None).transcribe(WAV, filename="a.wav", media_type="audio/wav")
    finally:
        install_stt_route(None)

    assert seen == ["tts"]


@pytest.mark.asyncio
async def test_route_caches_for_its_ttl_and_keeps_the_last_value_on_a_failed_read() -> None:
    now = [0.0]
    answers: list[object] = ["whisper", RuntimeError("db down"), "parakeet"]

    async def load() -> object:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    route = SttRoute(load, "http://tts/v1", ttl_s=5.0, clock=lambda: now[0])
    assert await route.engine() == "whisper"
    now[0] = 4.0
    assert await route.engine() == "whisper" and len(answers) == 2  # cached, no read
    now[0] = 6.0
    assert await route.engine() == "whisper"  # the read failed: last known value stands
    route.invalidate()
    assert await route.engine() == "parakeet"


@pytest.mark.asyncio
async def test_route_reads_anything_but_whisper_as_parakeet() -> None:
    async def load() -> object:
        return "garbage"

    assert await SttRoute(load, "u").engine() == "parakeet"


def test_parakeet_url_is_the_tts_server_plus_v1() -> None:
    assert tts_stt_parakeet_url("http://tts-stt:8801") == "http://tts-stt:8801/v1"
    assert tts_stt_parakeet_url("http://tts-stt:8801/") == "http://tts-stt:8801/v1"
    assert tts_stt_parakeet_url("") == ""
