"""The audio toolkit (DOOR_TALK_PLAN.md §3): WAV in and out, 16 kHz mono, levels, the
endpointer that takes turns at the door, the CED tagger's client and the door's sounds, and
Kokoro to a WAV. Pure, or against an httpx MockTransport."""

import base64
import io
import json
import math
import wave

import httpx
import numpy as np
import pytest

from jbrain.audio import pcm, tagger, tts, vad
from jbrain.audio.hearing import hear
from jbrain.transcribe import Transcript


def _tone(seconds: float, dbfs: float, rate: int = pcm.RATE) -> bytes:
    n = int(seconds * rate)
    amp = 32767 * 10 ** (dbfs / 20) * math.sqrt(2)
    t = np.arange(n) / rate
    return (amp * np.sin(2 * np.pi * 440 * t)).astype("<i2").tobytes()


def _silence(seconds: float) -> bytes:
    return b"\x00\x00" * int(seconds * pcm.RATE)


def test_a_wav_round_trips_and_reads_its_length() -> None:
    raw = _tone(0.5, -20)
    wav = pcm.wav_bytes(raw)
    samples, rate = pcm.read_wav(wav)
    assert rate == pcm.RATE and samples.tobytes() == raw
    assert pcm.wav_duration_s(wav) == pytest.approx(0.5)


def test_stereo_44k_is_mixed_down_and_resampled() -> None:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes(np.full(44100 * 2, 1000, "<i2").tobytes())
    mono = pcm.to_pcm16k(out.getvalue())
    assert len(mono) == 2 * pcm.RATE
    assert set(pcm.samples_of(mono).tolist()) == {1000}


def test_a_clip_that_is_not_16_bit_pcm_wav_is_refused() -> None:
    with pytest.raises(pcm.AudioError):
        pcm.read_wav(b"RIFF nonsense")
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(1)
        w.setframerate(8000)
        w.writeframes(b"\x80" * 80)
    with pytest.raises(pcm.AudioError):
        pcm.read_wav(out.getvalue())


def test_levels_in_dbfs() -> None:
    assert pcm.rms_dbfs(_tone(0.2, -20)) == pytest.approx(-20, abs=0.2)
    assert pcm.peak_dbfs(_tone(0.2, -20)) == pytest.approx(-17, abs=0.3)
    assert pcm.rms_dbfs(_silence(0.1)) == pcm.FLOOR_DBFS
    assert pcm.rms_dbfs(b"") == pcm.FLOOR_DBFS
    assert pcm.duration_s(_silence(1.5)) == pytest.approx(1.5)


def test_the_endpointer_hears_a_turn_start_and_end() -> None:
    ep = vad.Endpointer(start_ms=100, end_ms=400)
    events = ep.feed(_silence(0.5) + _tone(1.0, -25) + _silence(0.6))
    assert [e.kind for e in events] == ["start", "end"]
    start, end = events
    assert start.at_ms == pytest.approx(500, abs=40)
    assert end.at_ms == pytest.approx(1500 + 400, abs=60)
    assert ep.done and ep.feed(_tone(1.0, -10)) == []


def test_a_short_click_is_not_a_turn() -> None:
    ep = vad.Endpointer(start_ms=120)
    assert ep.feed(_silence(0.3) + _tone(0.06, -10) + _silence(0.5)) == []


def test_a_quiet_hum_is_never_a_voice() -> None:
    ep = vad.Endpointer()
    assert ep.feed(_tone(2.0, -55)) == []


def test_a_noisy_street_raises_the_floor() -> None:
    ep = vad.Endpointer(start_ms=100)
    ep.feed(_tone(3.0, -54))
    assert ep.floor == pytest.approx(-54, abs=1)
    # A voice just over the street's noise is no longer a turn; a clear one still is.
    assert ep.feed(_tone(0.5, -47)) == []
    assert [e.kind for e in ep.feed(_tone(0.5, -20))] == ["start"]


def test_the_floor_falls_back_once_the_noise_has_passed() -> None:
    ep = vad.Endpointer()
    ep.feed(_tone(3.0, -54))
    ep.feed(_tone(1.0, -75))
    assert ep.floor < -70


def test_a_turn_that_talks_past_the_cap_ends() -> None:
    ep = vad.Endpointer(start_ms=100, max_ms=1000)
    assert [e.kind for e in ep.feed(_tone(2.0, -20))] == ["start", "end"]


def test_tags_parse_tolerantly_and_the_door_floors_apply() -> None:
    tags = tagger.parse_tags([["Speech", 0.8], ["Knock", 0.1], ["Music", 0.9], "junk", [1, 2]])
    assert [t.label for t in tags] == ["Speech", "Knock", "Music"]
    assert [t.label for t in tagger.door_sounds(tags)] == ["Speech"]
    assert tagger.heard_speech(tags)
    assert not tagger.heard_speech(tagger.parse_tags([["Speech", 0.1]]))
    assert tagger.parse_tags({"tags": []}) == []


async def test_the_tagger_posts_the_wav_and_reads_its_tags() -> None:
    seen: list[httpx.Request] = []

    def answer(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json={"tags": [["Knock", 0.6]]})

    client = tagger.SoundTagger("http://tts:8801/", transport=httpx.MockTransport(answer))
    tags = await client.tag(b"RIFFwav")
    assert tags == [tagger.Tag("Knock", 0.6)]
    assert str(seen[0].url) == "http://tts:8801/tag" and seen[0].content == b"RIFFwav"


@pytest.mark.parametrize(
    "response", [httpx.Response(503, text="tagger unavailable"), httpx.Response(200, text="{")]
)
async def test_a_failed_tagger_is_unavailable_not_a_crash(response: httpx.Response) -> None:
    client = tagger.SoundTagger("http://tts", transport=httpx.MockTransport(lambda _r: response))
    with pytest.raises(tagger.TaggerUnavailable):
        await client.tag(b"x")
    with pytest.raises(tagger.TaggerUnavailable):
        await tagger.SoundTagger("").tag(b"x")


async def test_kokoro_speaks_to_a_wav() -> None:
    def answer(req: httpx.Request) -> httpx.Response:
        assert req.url.params["text"] == "hello" and req.url.params["voice"] == "af"
        return httpx.Response(200, content=b"RIFF")

    wav = await tts.speak_wav(
        "http://tts", {"text": "hello", "voice": "af"}, transport=httpx.MockTransport(answer)
    )
    assert wav == b"RIFF"
    with pytest.raises(tts.SpeechUnavailable):
        await tts.speak_wav("", {"text": "x"})
    with pytest.raises(tts.SpeechUnavailable):
        await tts.speak_wav(
            "http://tts",
            {"text": "x"},
            transport=httpx.MockTransport(lambda _r: httpx.Response(500)),
        )


class _Tagger:
    def __init__(self, tags: list[tagger.Tag] | None) -> None:
        self.tags = tags

    async def tag(self, wav: bytes) -> list[tagger.Tag]:
        if self.tags is None:
            raise tagger.TaggerUnavailable("down")
        return self.tags


class _Stt:
    def __init__(self, text: str = "", fail: bool = False) -> None:
        self.text, self.fail, self.calls = text, fail, 0

    async def transcribe(self, audio: bytes, *, filename: str, media_type: str) -> Transcript:
        self.calls += 1
        if self.fail:
            raise RuntimeError("parakeet down")
        assert media_type == "audio/wav" and audio[:4] == b"RIFF"
        return Transcript(text=f"  {self.text} ")


async def test_hearing_transcribes_only_what_the_tagger_calls_speech() -> None:
    clip = _tone(1.0, -30)
    stt = _Stt("hello there")
    heard = await hear(clip, tagger=_Tagger([tagger.Tag("Speech", 0.9)]), stt=stt)  # type: ignore[arg-type]
    assert heard.tagged and heard.speech and heard.transcript == "hello there"
    assert heard.seconds == pytest.approx(1.0)
    dog = await hear(clip, tagger=_Tagger([tagger.Tag("Dog", 0.9)]), stt=stt)  # type: ignore[arg-type]
    assert not dog.speech and dog.transcript is None and stt.calls == 1


async def test_with_no_tagger_a_loud_clip_is_tried_and_a_quiet_one_is_not() -> None:
    stt = _Stt("hi")
    loud = await hear(_tone(1.0, -30), tagger=_Tagger(None), stt=stt)  # type: ignore[arg-type]
    assert not loud.tagged and loud.speech and loud.transcript == "hi"
    quiet = await hear(_tone(1.0, -60), tagger=None, stt=stt)
    assert not quiet.speech and quiet.transcript is None


async def test_a_failed_transcript_still_reports_the_sounds() -> None:
    heard = await hear(
        _tone(1.0, -30),
        tagger=_Tagger([tagger.Tag("Speech", 0.9)]),  # type: ignore[arg-type]
        stt=_Stt(fail=True),
    )
    assert heard.stt_failed and heard.transcript is None and heard.tags


CLONE_ID = "0b9c2d4e-1111-4222-8333-444455556666"


async def test_speak_sends_a_cloned_voice_with_its_recording() -> None:
    from jbrain.api.panel_agent import Voice

    seen: list[httpx.Request] = []

    def answer(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, content=b"RIFF-clone")

    voice = Voice(
        params={"voice": f"qwen3-npu-clone-{CLONE_ID}", "pitch": "-2.0", "speed": "1.2"},
        lexicon={"Titusville": "Tight us ville"},
        reference=(b"WAVE", "hello there"),
    )
    wav = await tts.speak(
        "http://tts", voice, "Off to Titusville.", transport=httpx.MockTransport(answer)
    )
    assert wav == b"RIFF-clone"
    (req,) = seen
    assert req.method == "POST" and req.url.path == "/tts/clone"
    body = json.loads(req.content)
    assert body["text"] == "Off to Tight us ville." and body["npu"] is True
    assert body["reference_text"] == "hello there" and body["pitch"] == -2.0
    assert base64.b64decode(body["reference_audio"]) == b"WAVE" and "speed" not in body


async def test_speak_renders_every_other_voice_on_tts() -> None:
    from jbrain.api.panel_agent import Voice

    seen: list[httpx.Request] = []

    def answer(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, content=b"RIFF")

    mock = httpx.MockTransport(answer)
    named = Voice(params={"voice": "qwen3-ryan"}, lexicon={})
    gone = Voice(params={"voice": f"qwen3-clone-{CLONE_ID}"}, lexicon={})
    assert await tts.speak("http://tts", named, "hi", transport=mock) == b"RIFF"
    assert await tts.speak("http://tts", gone, "hi", transport=mock) == b"RIFF"
    assert await tts.speak("http://tts", None, "hi", transport=mock) == b"RIFF"
    assert [(r.method, r.url.path, r.url.params.get("voice")) for r in seen] == [
        ("GET", "/tts", "qwen3-ryan"),
        ("GET", "/tts", f"qwen3-clone-{CLONE_ID}"),
        ("GET", "/tts", None),
    ]


async def test_speak_reports_a_failed_clone_render() -> None:
    from jbrain.api.panel_agent import Voice

    voice = Voice(
        params={"voice": f"qwen3-clone-{CLONE_ID}"}, lexicon={}, reference=(b"WAVE", "hi")
    )
    with pytest.raises(tts.SpeechUnavailable):
        await tts.speak(
            "http://tts", voice, "x", transport=httpx.MockTransport(lambda _r: httpx.Response(502))
        )
    with pytest.raises(tts.SpeechUnavailable):
        await tts.speak("", voice, "x")
