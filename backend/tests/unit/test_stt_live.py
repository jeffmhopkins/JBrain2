"""Dictation's live words in the `tts-stt` speech service (deploy/tts-stt/stt_live.py) and its
`/stt/live` route on tts_server.py.

The sherpa-onnx recognizer and its weights live only in the tts-stt image, so a scripted one
stands in: these tests pin the phrase lifecycle (open, feed, finish, drop, the idle reap), the
caps, the running make-up gain, the route's shapes, and that the image bakes what the module
reads.
"""

import importlib.util
import json
import sys
import types
from pathlib import Path
from typing import Any

import numpy as np
import pytest

_DIR = Path(__file__).resolve().parents[3] / "deploy" / "tts-stt"
_DOCKERFILE = _DIR.parent / "Dockerfile.tts-stt"


def _load(name: str) -> types.ModuleType:
    spec = importlib.util.spec_from_file_location(name, _DIR / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Stream:
    def __init__(self) -> None:
        self.samples: list[np.ndarray] = []
        self.ready = 0
        self.finished = False


class _Recognizer:
    """Hears a stream as how many samples it was given, and the loudest of them."""

    def __init__(self) -> None:
        self.decodes = 0

    def create_stream(self) -> _Stream:
        return _Stream()

    @staticmethod
    def accept(stream: _Stream, rate: int, wave: np.ndarray) -> None:
        assert rate == 16000
        stream.samples.append(np.asarray(wave, np.float32))
        stream.ready += 1

    def is_ready(self, stream: _Stream) -> bool:
        return stream.ready > 0

    def decode_stream(self, stream: _Stream) -> None:
        stream.ready -= 1
        self.decodes += 1

    def get_result(self, stream: _Stream) -> str:
        n = sum(len(s) for s in stream.samples)
        end = " end" if stream.finished else ""
        return f" heard {n}{end} "


@pytest.fixture
def live(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    mod = _load("stt_live")
    recognizer = _Recognizer()

    def stream() -> _Stream:
        s = _Stream()
        s.accept_waveform = lambda rate, wave: _Recognizer.accept(s, rate, wave)  # type: ignore[attr-defined]
        s.input_finished = lambda: setattr(s, "finished", True)  # type: ignore[attr-defined]
        return s

    recognizer.create_stream = stream  # type: ignore[method-assign]
    monkeypatch.setattr(mod, "available", lambda: True)
    monkeypatch.setattr(mod, "_load", lambda: recognizer)
    mod._reaper_started[0] = True  # no background thread in a test
    setattr(mod, "recognizer", recognizer)  # noqa: B010 — read back by the tests
    return mod


def _pcm(seconds: float, level: float = 0.1) -> bytes:
    n = int(seconds * 16000)
    wave = level * np.sin(np.arange(n) * 2 * np.pi * 220 / 16000)
    return (wave * 32767).astype("<i2").tobytes()


def test_a_phrase_is_opened_fed_and_finished(live: types.ModuleType) -> None:
    key = live.open_session()
    assert key and key.isalnum()
    assert live.feed(key, _pcm(0.5)) == "heard 8000"
    assert live.feed(key, _pcm(0.25) + b"\x00") == "heard 12000", "an odd byte is dropped"
    tail = int(live.TAIL_S * 16000)
    assert live.finish(key) == f"heard {12000 + tail} end"
    assert live.feed(key, _pcm(0.1)) is None, "a finished phrase is gone"
    assert live.health()["stt_live_sessions"] == 0


def test_an_unknown_phrase_is_none(live: types.ModuleType) -> None:
    assert live.feed("nope", _pcm(0.1)) is None
    assert live.finish("nope") is None


def test_a_phrase_past_its_length_hears_no_more(live: types.ModuleType) -> None:
    key = live.open_session()
    live.feed(key, _pcm(live.MAX_SESSION_S))
    assert live.feed(key, _pcm(1.0)) == f"heard {live.MAX_SESSION_S * 16000}"


def test_open_phrases_are_capped(live: types.ModuleType) -> None:
    keys = [live.open_session() for _ in range(live.MAX_SESSIONS)]
    assert all(keys)
    assert live.open_session() is None
    live.drop(keys[0])
    assert live.open_session() is not None


def test_no_model_means_no_phrase(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load("stt_live")
    mod._reaper_started[0] = True
    monkeypatch.setattr(mod, "available", lambda: False)
    assert mod.open_session() is None


def test_a_model_that_will_not_load_is_not_retried_every_phrase(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mod = _load("stt_live")
    mod._reaper_started[0] = True
    loads: list[int] = []

    def broken() -> Any:
        loads.append(1)
        raise RuntimeError("bad graph")

    monkeypatch.setattr(mod, "available", lambda: True)
    monkeypatch.setattr(mod, "_load", broken)
    assert mod.open_session() is None
    assert mod.open_session() is None
    assert loads == [1]


def test_a_decode_failure_is_that_phrases_none(live: types.ModuleType) -> None:
    key = live.open_session()

    def boom(stream: Any) -> None:
        raise RuntimeError("ort")

    live.recognizer.decode_stream = boom
    assert live.feed(key, _pcm(0.2)) is None
    assert live.finish(key) is None
    assert live.health()["stt_live_sessions"] == 0


def test_abandoned_phrases_then_the_model_are_let_go(live: types.ModuleType) -> None:
    key = live.open_session()
    now = live.time.monotonic()
    live.reap(now + live.SESSION_IDLE_S + 1)
    assert live.feed(key, _pcm(0.1)) is None
    assert live.health()["stt_live_loaded"]
    live.reap(now + live.IDLE_UNLOAD_S + 1)
    assert not live.health()["stt_live_loaded"]


def test_a_phrase_being_fed_is_not_reaped(live: types.ModuleType) -> None:
    key = live.open_session()
    session = live._take(key)
    live.reap(live.time.monotonic() + live.SESSION_IDLE_S + 1)
    live._give_back(session)
    assert live.feed(key, _pcm(0.1)) is not None


def test_quiet_speech_is_lifted_toward_the_batch_engines_level(live: types.ModuleType) -> None:
    lift = live.Lift()
    room = np.random.default_rng(1).normal(0, 0.0005, 3200).astype(np.float32)
    quiet = (0.005 * np.sin(np.arange(16000) * 2 * np.pi * 220 / 16000)).astype(np.float32)
    lift.apply(room)
    out = np.concatenate([lift.apply(quiet[i : i + 1600]) for i in range(0, 16000, 1600)])
    # -49 dBFS of speech, raised most of the way to -20 dBFS within the first second.
    assert 20 < lift.gain_db <= live.LEVEL_MAX_GAIN_DB
    assert np.max(np.abs(out)) <= live.LEVEL_PEAK + 1e-6


def test_loud_speech_is_left_alone(live: types.ModuleType) -> None:
    lift = live.Lift()
    loud = (0.5 * np.sin(np.arange(8000) * 2 * np.pi * 220 / 16000)).astype(np.float32)
    lift.apply(np.zeros(1600, np.float32) + 1e-4)
    out = lift.apply(loud)
    assert lift.gain_db == 0.0
    assert np.allclose(out, loud)


def test_silence_alone_gets_no_gain(live: types.ModuleType) -> None:
    lift = live.Lift()
    lift.apply(np.zeros(4800, np.float32))
    assert lift.gain_db == 0.0


def test_the_baked_weights_and_runtime_are_pinned(live: types.ModuleType) -> None:
    dockerfile = _DOCKERFILE.read_text()
    assert "sherpa-onnx-nemo-parakeet-unified-en-0.6b-int8-streaming-560ms" in dockerfile
    for name in live.FILES:
        assert f'"{name}": "' in dockerfile
    assert 'Path("/opt/parakeet-unified")' in dockerfile
    assert str(live.UNIFIED_DIR) == "/opt/parakeet-unified"
    assert "sherpa-onnx==2.0.4" in dockerfile
    assert "uv pip install --python /opt/tts-venv --no-cache sherpa-onnx==2.0.4" in dockerfile


# --- The route on tts_server.py ----------------------------------------------------------------


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    for name in ("kokoro_onnx", "misaki", "misaki.en", "misaki.espeak"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    return _load("tts_server")


def test_the_live_route_opens_feeds_and_ends_a_phrase(
    server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    import http.client
    from http.server import ThreadingHTTPServer
    from threading import Thread

    calls: list[tuple[str, str, int]] = []
    monkeypatch.setattr(server.stt_live, "open_session", lambda: "abc123")

    def feed(key: str, pcm: bytes) -> str | None:
        calls.append(("feed", key, len(pcm)))
        return "Hel" if key == "abc123" else None

    def finish(key: str, pcm: bytes = b"") -> str | None:
        calls.append(("finish", key, len(pcm)))
        return "Hello."

    monkeypatch.setattr(server.stt_live, "feed", feed)
    monkeypatch.setattr(server.stt_live, "finish", finish)
    monkeypatch.setattr(server.stt_live, "drop", lambda key: calls.append(("drop", key, 0)))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    Thread(target=httpd.serve_forever, daemon=True).start()

    def ask(method: str, path: str, body: bytes = b"") -> tuple[int, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1])
        conn.request(method, path, body=body)
        resp = conn.getresponse()
        out = (resp.status, resp.read())
        conn.close()
        return out

    try:
        assert ask("POST", "/stt/live") == (200, b'{"id": "abc123"}')
        status, body = ask("POST", "/stt/live/abc123", b"\x00" * 640)
        assert (status, json.loads(body)) == (200, {"text": "Hel"})
        status, body = ask("POST", "/stt/live/abc123/end", b"\x00" * 32)
        assert (status, json.loads(body)) == (200, {"text": "Hello."})
        assert ask("POST", "/stt/live/other")[0] == 503
        assert ask("POST", "/stt/live/abc123/more")[0] == 404
        assert ask("POST", "/stt/live/ab.c")[0] == 404
        assert ask("POST", "/stt/liveabc")[0] == 404
        assert ask("POST", "/stt/live/abc", b"\x00" * (server.LIVE_MAX_BYTES + 1))[0] == 413
        assert ask("DELETE", "/stt/live/abc123")[0] == 204
        assert ask("DELETE", "/elsewhere")[0] == 404
        assert calls == [
            ("feed", "abc123", 640),
            ("finish", "abc123", 32),
            ("feed", "other", 0),
            ("drop", "abc123", 0),
        ]
    finally:
        httpd.shutdown()


def test_a_box_without_the_live_model_says_503(
    server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    import http.client
    from http.server import ThreadingHTTPServer
    from threading import Thread

    monkeypatch.setattr(server.stt_live, "open_session", lambda: None)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1])
        conn.request("POST", "/stt/live")
        assert conn.getresponse().status == 503
        conn.close()
    finally:
        httpd.shutdown()


def test_health_says_whether_the_live_model_is_there(server: types.ModuleType) -> None:
    health = server.stt_live.health()
    assert set(health) == {
        "stt_live_available",
        "stt_live_loaded",
        "stt_live_model",
        "stt_live_sessions",
    }
