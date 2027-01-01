"""The warm-model Kokoro TTS server for the `tts-stt` speech service
(deploy/tts-stt/tts_server.py).

Kokoro + misaki are imported lazily inside _new_kokoro / _load_g2p (the real packages live
only in the tts-stt image), so these tests stub them before loading the module. They cover the
warm model load (loads ONCE across many renders), the misaki-vs-espeak phonemizer path + the
KOKORO_LEXICON overrides, the /tts/health readiness signal, the audiobook pacing (speed +
trailing silence), and the engine-agnostic _speakable_text normalizer. Piper was removed —
Kokoro is the sole on-box engine, with the caller's device voice as the only fallback.
"""

import http.client
import importlib.util
import io
import json
import re
import subprocess
import sys
import types
import wave
from collections.abc import Iterator
from pathlib import Path

import pytest

_DEPLOY = Path(__file__).resolve().parents[3] / "deploy"
_SERVER_PATH = _DEPLOY / "tts-stt" / "tts_server.py"
_DOCKERFILE = _DEPLOY / "Dockerfile.tts-stt"


class _FakeStyle:
    """Minimal Kokoro voice-style-matrix stand-in: supports the weighted-average blending the
    server does (scalar `*` then `+`), so a blend's math is checkable without numpy."""

    def __init__(self, data: list[float]) -> None:
        self.data = list(data)

    def __mul__(self, w: float) -> "_FakeStyle":
        return _FakeStyle([x * w for x in self.data])

    __rmul__ = __mul__

    def __add__(self, other: "_FakeStyle") -> "_FakeStyle":
        return _FakeStyle([a + b for a, b in zip(self.data, other.data, strict=True)])


class _FakeKokoro:
    """Stand-in for kokoro_onnx.Kokoro: records loads + the last create() call, returns a
    numpy-free (list, rate) so the stdlib float->PCM path is exercised without pulling numpy into
    the backend venv."""

    loads: list[str] = []
    last_create: dict = {}
    session: "_FakeSession | None" = None
    tokenizer: "_FakeTokenizer"
    # Deterministic per-voice style vectors so a blend's weighted average is exactly checkable.
    _STYLES = {"am_michael": [10.0, 20.0], "af_nicole": [30.0, 40.0]}

    def __init__(self, model_path: str, voices_path: str) -> None:
        type(self).loads.append(str(model_path))

    @classmethod
    def from_session(cls, session: "_FakeSession", voices_path: str) -> "_FakeKokoro":
        cls.loads.append(session.path)
        engine = cls.__new__(cls)
        engine.session = session
        engine.tokenizer = _FakeTokenizer()
        return engine

    def get_voice_style(self, name: str) -> "_FakeStyle":
        return _FakeStyle(_FakeKokoro._STYLES.get(name, [0.0, 0.0]))

    def create(  # type: ignore[no-untyped-def]
        self, text, voice, speed=1.0, lang="en-us", is_phonemes=False, trim=True
    ):
        type(self).last_create = {
            "session": self.session,
            "text": text,
            "voice": voice,
            "is_phonemes": is_phonemes,
            "speed": speed,
        }
        return [0.0, 0.5, -0.5, 1.0, -1.0] * 20, 24000  # 100 samples, the real engine's 24 kHz


class _FakeTokenizer:
    """kokoro-onnx's espeak phonemizer, which the server now calls itself under its lock."""

    def phonemize(self, text: str, lang: str = "en-us") -> str:
        return f"ESPEAK[{text}]"


class _FakeSession:
    def __init__(self, path: str, threads: int, config: dict[str, str]) -> None:
        self.path = path
        self.threads = threads
        self.config = config


class _KokoroOrt(types.ModuleType):
    """onnxruntime as the Kokoro pool sees it: a session records its path and thread count."""

    sessions: list[_FakeSession] = []

    class SessionOptions:
        def __init__(self) -> None:
            self.intra_op_num_threads = 0
            self.inter_op_num_threads = 0
            self.config: dict[str, str] = {}

        def add_session_config_entry(self, key: str, value: str) -> None:
            self.config[key] = value

    def __init__(self) -> None:
        super().__init__("onnxruntime")
        _KokoroOrt.sessions = []

    @staticmethod
    def InferenceSession(path: str, opts: object, providers: list[str]) -> _FakeSession:  # noqa: N802
        assert providers == ["CPUExecutionProvider"]
        session = _FakeSession(path, opts.intra_op_num_threads, opts.config)  # type: ignore[attr-defined]
        _KokoroOrt.sessions.append(session)
        return session


class _FakeG2P:
    """Stand-in for misaki.en.G2P: records the text it phonemized, returns (phonemes, tokens)."""

    calls: list[str] = []

    def __init__(self, trf: bool = False, british: bool = False, fallback: object = None) -> None:
        pass

    def __call__(self, text: str):  # type: ignore[no-untyped-def]
        type(self).calls.append(text)
        return (f"PH[{text}]", [])


class _FakeEspeakFallback:
    def __init__(self, british: bool = False) -> None:
        pass


def _load_server() -> types.ModuleType:
    _FakeKokoro.loads = []
    _FakeKokoro.last_create = {}
    _FakeG2P.calls = []
    # Kokoro + misaki are imported lazily inside _new_kokoro / _load_g2p, so these fakes only
    # matter once a voice actually renders.
    fake_kokoro = types.ModuleType("kokoro_onnx")
    fake_kokoro.Kokoro = _FakeKokoro  # type: ignore[attr-defined]
    sys.modules["kokoro_onnx"] = fake_kokoro
    fake_misaki = types.ModuleType("misaki")
    fake_en = types.ModuleType("misaki.en")
    fake_en.G2P = _FakeG2P  # type: ignore[attr-defined]
    fake_espeak = types.ModuleType("misaki.espeak")
    fake_espeak.EspeakFallback = _FakeEspeakFallback  # type: ignore[attr-defined]
    fake_misaki.en = fake_en  # type: ignore[attr-defined]
    fake_misaki.espeak = fake_espeak  # type: ignore[attr-defined]
    sys.modules["misaki"] = fake_misaki
    sys.modules["misaki.en"] = fake_en
    sys.modules["misaki.espeak"] = fake_espeak
    spec = importlib.util.spec_from_file_location("tts_server", _SERVER_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """A server with Kokoro NOT provisioned (weights absent) — the module + the pure
    _speakable_text normalizer are usable, and voice listing is empty (device-voice fallback)."""
    mod = _load_server()
    monkeypatch.setattr(mod, "KOKORO_DIR", tmp_path / "kokoro_absent")
    monkeypatch.setattr(mod, "ALIGNER_DIR", tmp_path / "aligner_absent")
    return mod


@pytest.fixture
def kokoro_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """A server with the Kokoro weights present (fake files), so the engine lists + renders."""
    mod = _load_server()
    kdir = tmp_path / "kokoro"
    kdir.mkdir()
    (kdir / mod.KOKORO_MODEL).write_bytes(b"onnx")
    (kdir / mod.KOKORO_VOICES_FILE).write_bytes(b"bin")
    monkeypatch.setattr(mod, "KOKORO_DIR", kdir)
    monkeypatch.setitem(sys.modules, "onnxruntime", _KokoroOrt())
    return mod


def _wav_frames(data: bytes) -> int:
    with wave.open(io.BytesIO(data), "rb") as w:
        return w.getnframes()


# --- Kokoro engine -------------------------------------------------------------------------


def test_kokoro_voices_listed_when_baked(kokoro_server: types.ModuleType) -> None:
    voices = kokoro_server.tts_voices()
    assert voices[0] == "kokoro-af_heart"  # the default/highest-quality voice leads
    assert "kokoro-am_michael" in voices
    assert all(v.startswith("kokoro-") for v in voices)  # Kokoro-only; no piper ids


def test_kokoro_voices_absent_without_weights(server: types.ModuleType) -> None:
    # The fixture points KOKORO_DIR at a missing dir — nothing is listed, so read-aloud falls
    # back to the caller's device voice (there is no other on-box engine).
    assert server.kokoro_voices() == []
    assert server.tts_voices() == []


def test_kokoro_renders_a_24khz_mono_wav(kokoro_server: types.ModuleType) -> None:
    out = kokoro_server.tts_wav("hello there", "kokoro-af_heart", lead_ms=0)
    assert out is not None
    with wave.open(io.BytesIO(out), "rb") as w:
        assert w.getframerate() == 24000  # Kokoro's native 24 kHz rate
        assert w.getnchannels() == 1
        assert w.getsampwidth() == 2
        assert w.getnframes() == 100  # the fake engine returns 100 samples


def test_kokoro_warm_load_once(kokoro_server: types.ModuleType) -> None:
    for _ in range(3):
        assert kokoro_server.tts_wav("hi", "kokoro-am_michael", lead_ms=0) is not None
    assert len(_FakeKokoro.loads) == 1  # the ~310 MB model loads once across renders


def test_concurrent_renders_each_take_their_own_session(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A video's narration sends lines together: each must render on its own session at the
    # same time, not queue behind one, and no more sessions load than the cap.
    import threading

    monkeypatch.setattr(kokoro_server, "KOKORO_SESSIONS", 2)
    monkeypatch.setattr(kokoro_server, "KOKORO_THREADS", 3)
    gate = threading.Barrier(2, timeout=5)
    real_create = _FakeKokoro.create

    def create(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        gate.wait()  # both renders must be inside the engine at once to pass
        return real_create(self, *args, **kwargs)

    monkeypatch.setattr(_FakeKokoro, "create", create)
    results: list[bytes | None] = []
    threads = [
        threading.Thread(target=lambda: results.append(kokoro_server.tts_wav("hi", "", lead_ms=0)))
        for _ in range(2)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert len(results) == 2 and all(results)
    # The first keeps onnxruntime's default threads and spinning, as read-aloud had; the
    # second shares the cores and doesn't spin. The two load in either order.
    first = next(s for s in _KokoroOrt.sessions if s.threads == 0)
    second = next(s for s in _KokoroOrt.sessions if s is not first)
    assert (first.threads, first.config) == (0, {})
    assert second.threads == 3
    assert second.config == {"session.intra_op.allow_spinning": "0"}
    # A later lone render reuses an idle session rather than loading another, and always the
    # first, full-thread one, whichever the burst returned last.
    monkeypatch.setattr(_FakeKokoro, "create", real_create)
    for _ in range(2):
        assert kokoro_server.tts_wav("again", "", lead_ms=0) is not None
        assert _FakeKokoro.last_create["session"] is first
    assert len(_KokoroOrt.sessions) == 2
    assert kokoro_server.tts_health()["kokoro_sessions"] == {
        "loaded": 2,
        "max": 2,
        "extra_threads": 3,
    }


def test_a_render_waits_for_a_session_at_the_cap(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    monkeypatch.setattr(kokoro_server, "KOKORO_SESSIONS", 1)
    pool = kokoro_server._kokoro_pool
    held = pool.acquire()
    got: list[object] = []
    waiter = threading.Thread(target=lambda: got.append(pool.acquire()))
    waiter.start()
    waiter.join(0.2)
    assert waiter.is_alive() and got == []  # at the cap: no second load, it waits
    pool.release(held)
    waiter.join(5)
    assert got == [held] and len(_KokoroOrt.sessions) == 1


def test_a_failed_session_load_frees_its_place(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(kokoro_server, "KOKORO_SESSIONS", 1)

    def broken(*_a, **_k):  # type: ignore[no-untyped-def]
        raise RuntimeError("no memory")

    monkeypatch.setattr(_KokoroOrt, "InferenceSession", staticmethod(broken))
    assert kokoro_server.tts_wav("hi", "", lead_ms=0) is None
    assert kokoro_server._kokoro_pool.loaded == 0  # the next render may try again


def test_a_failed_load_gives_its_index_back(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Session 1 failing while 2 loads must not hand out 2 again (two engines at one index), and
    # the next load is session 1, the full-thread one.
    monkeypatch.setattr(kokoro_server, "KOKORO_SESSIONS", 3)
    indices: list[int] = []

    def new(index: int) -> object:
        indices.append(index)
        if index == 1 and indices.count(1) == 1:
            raise RuntimeError("no memory")
        return object()

    monkeypatch.setattr(kokoro_server, "_new_kokoro", new)
    pool = kokoro_server._kokoro_pool
    with pytest.raises(RuntimeError):
        pool.acquire()
    held = [pool.acquire(), pool.acquire(), pool.acquire()]
    assert sorted(i for i, _ in held) == [1, 2, 3] and indices == [1, 1, 2, 3]
    for h in held:
        pool.release(h)
    assert pool.acquire()[0] == 1


def test_every_render_logs_its_timing(
    kokoro_server: types.ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    kokoro_server._g2p_holder.clear()
    assert kokoro_server.tts_wav("hello", "kokoro-af_heart", lead_ms=0, pitch=2.0) is not None
    line = next(x for x in capsys.readouterr().err.splitlines() if "[tts] timing" in x)
    for key in ("normalize_ms=", "g2p_ms=", "wait_ms=", "synth_ms=", "audio_s=", "kokoro_ms="):
        assert key in line
    assert "fx_ms=" in line  # the pitch shift ran an ffmpeg pass
    assert kokoro_server._timing_header() in line


def test_the_threads_default_shares_the_cores_between_sessions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("BRAIN_KOKORO_SESSIONS", "3")
    monkeypatch.delenv("BRAIN_KOKORO_THREADS", raising=False)
    monkeypatch.setattr("os.cpu_count", lambda: 32)
    assert _load_server().KOKORO_THREADS == 5  # 16 cores (SMT) over 3 sessions
    monkeypatch.setenv("BRAIN_KOKORO_THREADS", "4")
    monkeypatch.setenv("BRAIN_KOKORO_SESSIONS", "junk")
    mod = _load_server()
    assert (mod.KOKORO_SESSIONS, mod.KOKORO_THREADS) == (3, 4)


def test_stale_or_unknown_voice_id_falls_back_to_default(kokoro_server: types.ModuleType) -> None:
    # A blank, unprefixed (e.g. an old piper id still stored on a client), or unknown-name id must
    # render in the DEFAULT voice, never error out — the exposed roster is the finite valid set.
    default = f"{kokoro_server.KOKORO_ID_PREFIX}{kokoro_server.CURATED_KOKORO_VOICES[0]}"
    assert kokoro_server._resolve_kokoro_voice("en_US-amy-medium") == default  # stale piper id
    assert kokoro_server._resolve_kokoro_voice("") == default
    assert kokoro_server._resolve_kokoro_voice("kokoro-does_not_exist") == default
    assert kokoro_server._resolve_kokoro_voice("kokoro-am_michael") == "kokoro-am_michael"  # kept
    # And a render through a stale id still produces audio (in the default voice).
    kokoro_server._g2p_holder.clear()
    assert kokoro_server.tts_wav("hi", "en_US-amy-medium", lead_ms=0) is not None
    assert _FakeKokoro.last_create["voice"] == kokoro_server.CURATED_KOKORO_VOICES[0]


def test_render_none_when_kokoro_not_installed(
    server: types.ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    # Kokoro NOT baked (fixture). A render must return None (→ device native voice), logged — the
    # only fallback now that piper is gone.
    assert server.tts_wav("hi", "kokoro-af_heart", lead_ms=0) is None
    assert "kokoro not installed" in capsys.readouterr().err


def test_kokoro_render_failure_is_logged_not_silent(
    kokoro_server: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def boom(_self, _text, voice, speed=1.0, lang="en-us", is_phonemes=False, trim=True):  # type: ignore[no-untyped-def]
        raise RuntimeError("kokoro exploded")

    monkeypatch.setattr(_FakeKokoro, "create", boom)
    assert kokoro_server.tts_wav("hi", "kokoro-af_heart", lead_ms=0) is None
    err = capsys.readouterr().err
    assert "render failed" in err
    assert "kokoro exploded" in err


def test_dockerfile_bakes_kokoro_weights(server: types.ModuleType) -> None:
    # A curated Kokoro voice only reaches the picker if the weights are baked into the image —
    # guard that the Dockerfile bake block stays in step with the module's filenames + that the
    # curated list is non-empty (so the id scheme can't silently ship with nothing behind it).
    dockerfile = _DOCKERFILE.read_text()
    assert server.KOKORO_MODEL in dockerfile
    assert server.KOKORO_VOICES_FILE in dockerfile
    assert server.CURATED_KOKORO_VOICES


# --- W1: misaki G2P pronunciation ----------------------------------------------------------


def test_kokoro_phonemizes_with_misaki_when_available(kokoro_server: types.ModuleType) -> None:
    kokoro_server._g2p_holder.clear()
    assert kokoro_server.tts_wav("hello there", "kokoro-af_heart", lead_ms=0) is not None
    assert _FakeG2P.calls == ["hello there"]  # misaki phonemized the text...
    assert _FakeKokoro.last_create["is_phonemes"] is True  # ...and phonemes were fed as phonemes
    assert _FakeKokoro.last_create["text"] == "PH[hello there]"  # not the raw text


def test_kokoro_falls_back_to_espeak_when_misaki_absent(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    # misaki not importable → the Kokoro path lets kokoro-onnx phonemize with its own espeak.
    for name in ("misaki", "misaki.en", "misaki.espeak"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    kokoro_server._g2p_holder.clear()
    assert kokoro_server.tts_wav("hello", "kokoro-af_heart", lead_ms=0) is not None
    # Kokoro's own espeak, phonemized by the server under the shared lock.
    assert _FakeKokoro.last_create["is_phonemes"] is True
    assert _FakeKokoro.last_create["text"] == "ESPEAK[hello]"
    assert _FakeG2P.calls == []  # misaki never ran


def test_kokoro_degrades_to_espeak_when_misaki_call_throws(
    kokoro_server: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # misaki loads but throws at phonemize time → render must fall back to espeak, not go silent.
    def boom(_self, _text):  # type: ignore[no-untyped-def]
        raise RuntimeError("g2p exploded")

    monkeypatch.setattr(_FakeG2P, "__call__", boom)
    kokoro_server._g2p_holder.clear()
    assert kokoro_server.tts_wav("hello", "kokoro-af_heart", lead_ms=0) is not None
    assert _FakeKokoro.last_create["text"] == "ESPEAK[hello]"  # espeak path used
    assert "misaki phonemize failed" in capsys.readouterr().err


def test_kokoro_lexicon_emits_misaki_override(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A lexicon entry becomes a misaki inline override "[word](/phonemes/)" before phonemizing.
    monkeypatch.setitem(kokoro_server.KOKORO_LEXICON, "kokoro", "kˈOkəɹO")
    kokoro_server._g2p_holder.clear()
    kokoro_server.tts_wav("say Kokoro now", "kokoro-af_heart", lead_ms=0)
    assert _FakeG2P.calls[-1] == "say [Kokoro](/kˈOkəɹO/) now"


def test_tts_health_reports_misaki_when_loaded(kokoro_server: types.ModuleType) -> None:
    # misaki is stubbed importable in these tests, so a baked-Kokoro box reports the misaki path —
    # the one where the KOKORO_LEXICON phoneme overrides (e.g. "Titusville") actually apply.
    kokoro_server._g2p_holder.clear()
    health = kokoro_server.tts_health()
    assert health["kokoro_available"] is True
    assert health["g2p"] == "misaki"
    assert health["lexicon_entries"] == len(kokoro_server.KOKORO_LEXICON)
    assert health["voice_count"] >= 1


def test_tts_health_reports_espeak_when_misaki_absent(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The silent-fallback case the endpoint exists to surface: Kokoro baked but misaki missing →
    # g2p "espeak", meaning the phoneme lexicon overrides are inert and seeded words regress.
    for name in ("misaki", "misaki.en", "misaki.espeak"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    kokoro_server._g2p_holder.clear()
    health = kokoro_server.tts_health()
    assert health["kokoro_available"] is True
    assert health["g2p"] == "espeak"


def test_tts_health_says_why_misaki_and_nemo_are_off(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The box's espeak fallback was a stderr line nobody reads; health now names the cause."""

    def broken(**_kw: object) -> object:
        raise AttributeError("module 'torch.jit' has no attribute 'script'")

    monkeypatch.setattr(sys.modules["misaki"].en, "G2P", broken)
    monkeypatch.setattr(kokoro_server, "TN_CACHE_DIR", tmp_path / "absent")
    kokoro_server._g2p_holder.clear()
    kokoro_server._tn_holder.clear()
    health = kokoro_server.tts_health()
    assert health["g2p"] == "espeak" and health["text_normalizer"] == "regex"
    assert "torch.jit" in health["load_errors"]["g2p"]
    assert "no compiled grammars" in health["load_errors"]["text_normalizer"]


def test_tts_health_g2p_unavailable_without_kokoro(server: types.ModuleType) -> None:
    # No Kokoro weights baked → g2p is "unavailable" (never misaki/espeak); no load is attempted.
    health = server.tts_health()
    assert health["kokoro_available"] is False
    assert health["g2p"] == "unavailable"


# --- Speakable-text normalization (°F / mph / compass / "City, ST") ------------------------


def test_speakable_text_expands_the_weather_sentence(server: types.ModuleType) -> None:
    # The reported sentence: state code, degree units, wind speed, and compass point all spoken.
    said = server._speakable_text(
        "Tomorrow in Cocoa, FL will be warm, with a high near 94 °F and a low around 75 °F. "
        "Expect light breezes (about 4 mph from the SSW)."
    )
    assert "Cocoa, Florida" in said
    assert "94 degrees Fahrenheit" in said and "75 degrees Fahrenheit" in said
    assert "4 miles per hour" in said
    assert "from the south southwest" in said
    assert "°" not in said and " FL " not in said and " mph" not in said


def test_speakable_text_normalizes_curly_quotes(server: types.ModuleType) -> None:
    # A curly apostrophe makes misaki read a contraction's clitic as the LETTER "ess" ("Here’s" →
    # "here ess"); folding smart quotes to ASCII before phonemizing fixes it (and covers doubles).
    said = server._speakable_text("Here’s today’s headline")
    assert said == "Here's today's headline"
    assert "’" not in said
    assert server._speakable_text("“quoted”") == '"quoted"'


def test_speakable_text_degree_units_and_bare_degree(server: types.ModuleType) -> None:
    assert server._speakable_text("20 °C to 30°C") == "20 degrees Celsius to 30 degrees Celsius"
    assert server._speakable_text("0 °K is absolute zero") == "0 degrees Kelvin is absolute zero"
    assert server._speakable_text("tilt it 45° back") == "tilt it 45 degrees back"


def test_speakable_text_wind_speed_units(server: types.ModuleType) -> None:
    assert server._speakable_text("gusts to 30 mph") == "gusts to 30 miles per hour"
    assert server._speakable_text("60 kph or 60 km/h") == (
        "60 kilometers per hour or 60 kilometers per hour"
    )


def test_speakable_text_all_compass_points(server: types.ModuleType) -> None:
    # Every 2- and 3-letter code expands standalone; the 3-letter ones must not split ("SSW" is
    # NOT "S" + "SW").
    assert server._speakable_text("winds NNE then ESE then SW") == (
        "winds north northeast then east southeast then southwest"
    )
    # Bare cardinals expand only after from/the, and are left alone elsewhere.
    assert server._speakable_text("from the W and out of N") == "from the west and out of N"
    assert server._speakable_text("grade W on the exam") == "grade W on the exam"


def test_speakable_text_state_only_in_city_shape(server: types.ModuleType) -> None:
    # "City, ST" expands; a bare English-word code (IN/OR/ME) outside that shape does not.
    assert server._speakable_text("headed to Reno, NV now") == "headed to Reno, Nevada now"
    assert server._speakable_text("interested IN or ME") == "interested IN or ME"
    # A state code that is also a compass code ("NE") resolves as the state in the City shape,
    # because state expansion runs before the compass pass.
    assert server._speakable_text("out near Omaha, NE now") == "out near Omaha, Nebraska now"


def test_speakable_text_dates(server: types.ModuleType) -> None:
    # Day spoken as an ordinal, year in speech style — with or without the comma, and with a
    # trailing ordinal suffix already present.
    assert server._speakable_text("July 10, 2026") == "July tenth, twenty twenty six"
    assert server._speakable_text("July 10 2026") == "July tenth, twenty twenty six"
    assert server._speakable_text("due July 10th tonight") == "due July tenth tonight"
    assert server._speakable_text("April 21, 2010") == "April twenty first, twenty ten"


def test_speakable_text_short_month_dates(server: types.ModuleType) -> None:
    # A model reply writes "Dec 31" as often as "December 31"; read as letters it is "deck thirty
    # one". The short month reads as the full one, with or without its period.
    assert server._speakable_text("out today, Dec 31, though") == (
        "out today, December thirty first, though"
    )
    assert server._speakable_text("Sept. 5, 2026") == "September fifth, twenty twenty six"
    assert server._speakable_text("Sep 9 and Jan 2nd") == "September ninth and January second"
    assert server._speakable_text("Feb. 30 or Mar 3 2027") == (
        "February thirtieth or March third, twenty twenty seven"
    )
    # A day range keeps its "to" and reads both days as ordinals.
    assert server._speakable_text("Oct 15–20") == "October fifteenth to twentieth"
    assert server._speakable_text("Dec 15-20, 2026") == (
        "December fifteenth to twentieth, twenty twenty six"
    )
    # Not before a day: left alone, and a lowercase word is never a month. Bare "Jan" is a name
    # unless a date's shape follows the day.
    assert server._speakable_text("Dec shipped it") == "Dec shipped it"
    assert server._speakable_text("I met Jan 3 times") == "I met Jan 3 times"
    assert server._speakable_text("Due Jan 5.") == "Due January fifth."
    assert server._speakable_text("a mar 3 time") == "a mar 3 time"


def test_speakable_text_number_ranges_say_to(server: types.ModuleType) -> None:
    # The dash in a range goes silent in both voices ("twenty five forty percent").
    assert server._speakable_text("about 25–40% faster") == "about 25 to 40 percent faster"
    assert server._speakable_text("25-40% and 25%–40%") == "25 to 40 percent and 25 to 40 percent"
    assert server._speakable_text("3–5 days") == "3 to 5 days"
    assert server._speakable_text("$12k–15k") == "12 to 15 thousand dollars"
    assert server._speakable_text("$5–10 million") == "5 to 10 million dollars"
    assert server._speakable_text("$20-30% off") == "20 to 30 percent off"
    assert server._speakable_text("£5–10 million") == "5 to 10 million pounds"
    assert server._speakable_text("$3.99-$4.99 each") == "$3.99 to $4.99 each"
    assert server._speakable_text("$5 - 10 people came") == "$5 - 10 people came"
    # A closed-up hyphen with no unit is a date, a phone number or a score, not a range.
    for text in ("2026-08-10", "555-123-4567", "won 3-4", "-5%"):
        assert server._speakable_text(text) == text


def test_speakable_text_year_reading_styles(server: types.ModuleType) -> None:
    # The year-reading conventions that differ by era.
    assert server._year_words(2026) == "twenty twenty six"
    assert server._year_words(1999) == "nineteen ninety nine"
    assert server._year_words(2000) == "two thousand"
    assert server._year_words(2005) == "two thousand five"
    assert server._year_words(1905) == "nineteen oh five"
    assert server._year_words(1900) == "nineteen hundred"
    assert server._year_words(2010) == "twenty ten"


def test_speakable_text_acronyms(server: types.ModuleType) -> None:
    # A 3-5 letter all-caps run is spelled as letters ("ORFS" -> "O R F S"); 2-letter runs and
    # stoplisted said-as-word acronyms / roman numerals / emphasis words are left alone.
    assert server._speakable_text("the ORFS crate, an AI core") == "the O R F S crate, an AI core"
    assert server._speakable_text("call the FBI now") == "call the F B I now"
    assert server._speakable_text("NASA and NATO agreed") == "NASA and NATO agreed"
    assert server._speakable_text("in World War VII") == "in World War VII"
    # A city/state code (2-letter) is untouched by the acronym rule.
    assert server._speakable_text("interested IN or ME") == "interested IN or ME"


def test_speakable_text_name_initial(server: types.ModuleType) -> None:
    # A single-letter initial before a capitalized word loses its period (so espeak doesn't pause);
    # a lowercase-led sentence end ("Grade A. then") is left alone.
    assert server._speakable_text("by Dennis E. Taylor") == "by Dennis E Taylor"
    assert server._speakable_text("J. R. R. Tolkien") == "J R R Tolkien"
    assert server._speakable_text("Grade A. then rest") == "Grade A. then rest"


def test_speakable_text_dotted_initialism(server: types.ModuleType) -> None:
    # A dotted initialism collapses to spaced letters (no interior period to pause/split on) — the
    # wall path's mirror of the PWA fix.
    assert server._speakable_text("the U.S. economy") == "the U S economy"
    assert server._speakable_text("met in Washington, D.C. today") == "met in Washington, D C today"


def test_speakable_text_relations(server: types.ModuleType) -> None:
    # Inequality glyphs are spoken (dropping them inverts meaning); operands stay digits for misaki.
    assert server._speakable_text("5 < 10 and 10 > 5") == "5 less than 10 and 10 greater than 5"
    assert server._speakable_text("x <= 3, y != 0") == "x less than or equal to 3, y not equal to 0"
    assert server._speakable_text("a ≥ b ± c") == "a greater than or equal to b plus or minus c"


def test_speakable_text_distance_mi(server: types.ModuleType) -> None:
    # "mi" -> "miles", but only after a number (so a stray "mi" never invents the word). The wall
    # path reaches the box with digits intact; the PWA already expands this in speakable.js.
    assert server._speakable_text("40 mi south of here") == "40 miles south of here"
    assert server._speakable_text("about 3.5 mi") == "about 3.5 miles"
    assert server._speakable_text("40 min drive") == "40 min drive"  # "min" is not "mi"


def test_speakable_text_non_dates_untouched(server: types.ModuleType) -> None:
    # A day out of range is not a date; a following non-year number isn't swallowed.
    assert server._speakable_text("July 45 items") == "July 45 items"
    assert server._speakable_text("July 10 with 12 people") == "July tenth with 12 people"


def test_kokoro_lexicon_titusville_seeded(kokoro_server: types.ModuleType) -> None:
    # The seeded proper-noun override reaches the misaki path (case-insensitive, even after the
    # "City, ST" expansion turns "Titusville, FL" into "Titusville, Florida").
    kokoro_server._g2p_holder.clear()
    kokoro_server.tts_wav("visiting Titusville, FL", "kokoro-af_heart", lead_ms=0)
    assert _FakeG2P.calls[-1] == "visiting [Titusville](/tˈItəsvɪl/), Florida"


def test_tts_wav_normalizes_before_kokoro(kokoro_server: types.ModuleType) -> None:
    # The Kokoro/misaki path phonemizes the spoken text too (G2P records what it received).
    kokoro_server._g2p_holder.clear()
    kokoro_server.tts_wav("winds 4 mph from the SSW", "kokoro-af_heart", lead_ms=0)
    assert _FakeG2P.calls[-1] == "winds 4 miles per hour from the south southwest"


def test_dockerfile_builds_misaki_in_a_py312_venv(server: types.ModuleType) -> None:
    # The G2P upgrade rides the image build — keep the Dockerfile in step with _load_g2p's import.
    # spaCy (misaki's dep) has no Python-3.14 wheels and this base image's system Python is 3.14,
    # so misaki MUST build into a dedicated 3.12 venv that the entrypoint prefers — never back on
    # system python, where it silently degrades to espeak. Guard both halves so a refactor can't
    # quietly revert the fix.
    dockerfile = _DOCKERFILE.read_text()
    assert "misaki" in dockerfile
    assert "/opt/tts-venv" in dockerfile and "3.12" in dockerfile, (
        "misaki must install into a Python 3.12 venv (spaCy has no 3.14 wheels)"
    )
    entrypoint = (_DEPLOY / "tts-stt" / "entrypoint.sh").read_text()
    assert "/opt/tts-venv/bin/python" in entrypoint, (
        "the entrypoint must prefer the 3.12 TTS venv so misaki's G2P is actually used"
    )
    # misaki[en] pulls torch via spaCy; its DEFAULT wheels drag in ~2-3 GB of NVIDIA CUDA wheels
    # that fail the venv build on this AMD box (non-fatally → silent espeak). The CPU torch index
    # keeps it to one +cpu wheel — guard it so the CUDA bulk can't creep back and break the build.
    assert "download.pytorch.org/whl/cpu" in dockerfile, (
        "pin torch to the CPU index so the misaki venv build doesn't fetch the NVIDIA CUDA stack"
    )
    # PyTorch 2.16 removed torch.jit.script, which spaCy calls: the newest torch loaded misaki's
    # module but not its G2P, and the box spoke on espeak. torch stays pinned below it, in both
    # installs, and the build's checks construct the G2P so such a break fails the build.
    pins = re.findall(r'"torch==(\d+)\.(\d+)\.\d+"', dockerfile)
    assert len(pins) == 2 and all((int(a), int(b)) < (2, 16) for a, b in pins), pins
    assert dockerfile.count("en.G2P(trf=False") == 2


# --- W2: audiobook pacing (speed + trailing silence) ---------------------------------------


def test_kokoro_speed_defaults_to_env(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert kokoro_server.tts_wav("hi", "kokoro-af_heart", lead_ms=0) is not None
    assert _FakeKokoro.last_create["speed"] == 1.0  # default env is no-op
    monkeypatch.setattr(kokoro_server, "KOKORO_SPEED", 0.85)
    kokoro_server.tts_wav("hi", "kokoro-af_heart", lead_ms=0)
    assert _FakeKokoro.last_create["speed"] == 0.85  # env slows the read


def test_kokoro_speed_param_overrides_and_clamps(kokoro_server: types.ModuleType) -> None:
    kokoro_server.tts_wav("hi", "kokoro-af_heart", lead_ms=0, speed=0.8)
    assert _FakeKokoro.last_create["speed"] == 0.8  # explicit request wins over the env default
    kokoro_server.tts_wav("hi", "kokoro-af_heart", lead_ms=0, speed=5.0)
    assert _FakeKokoro.last_create["speed"] == 2.0  # clamped high
    kokoro_server.tts_wav("hi", "kokoro-af_heart", lead_ms=0, speed=0.1)
    assert _FakeKokoro.last_create["speed"] == 0.5  # clamped low


def test_kokoro_trail_appends_silence(kokoro_server: types.ModuleType) -> None:
    plain = kokoro_server.tts_wav("hi", "kokoro-af_heart", lead_ms=0)
    padded = kokoro_server.tts_wav("hi", "kokoro-af_heart", lead_ms=0, trail_ms=200)
    assert plain and padded
    # 100 base samples @ 24 kHz + 200 ms of trailing silence (0.2 * 24000 = 4800 frames).
    assert _wav_frames(plain) == 100
    assert _wav_frames(padded) == 100 + 4800


def test_kokoro_trail_defaults_to_env(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(kokoro_server, "KOKORO_TRAIL_MS", 100)
    out = kokoro_server.tts_wav("hi", "kokoro-af_heart", lead_ms=0)
    assert out is not None
    assert _wav_frames(out) == 100 + 2400  # 100 ms env trail = 2400 frames @ 24 kHz


# --- post-render audio effects: pitch + chorus (one ffmpeg pass) ----------------------------


class _FakeProc:
    def __init__(self, stdout: bytes | None) -> None:
        self.stdout = stdout


def _capture_ffmpeg(mod: types.ModuleType, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Patch the server's subprocess.run to record each ffmpeg `-af` filter string and echo the
    input WAV back (so downstream _pad still sees a valid WAV). Returns the collecting list."""
    filters: list[str] = []

    def fake_run(cmd, input=None, capture_output=False, timeout=None, check=False):  # type: ignore[no-untyped-def]
        assert cmd[0] == "ffmpeg"
        filters.append(cmd[cmd.index("-af") + 1])
        return _FakeProc(input)

    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    return filters


def test_dry_render_never_spawns_ffmpeg(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    # No pitch, no chorus → the finished clip is returned as-is; ffmpeg must not run.
    called: list[int] = []
    monkeypatch.setattr(kokoro_server.subprocess, "run", lambda *a, **k: called.append(1))
    out = kokoro_server.tts_wav("hi", "kokoro-af_heart", lead_ms=0)
    assert out is not None and not called


def test_pitch_builds_the_ffmpeg_shift_chain(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    filters = _capture_ffmpeg(kokoro_server, monkeypatch)
    kokoro_server.tts_wav("hi", "kokoro-af_heart", lead_ms=0, pitch=5.0)
    assert len(filters) == 1
    af = filters[0]
    # Pitch WITHOUT tempo change: asetrate up, resample back to 24 kHz, atempo compensates.
    assert "asetrate=" in af and "aresample=24000" in af and "atempo=" in af
    assert "chorus=" not in af


def test_pitch_clamps_to_twelve_semitones(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    filters = _capture_ffmpeg(kokoro_server, monkeypatch)
    kokoro_server.tts_wav("hi", "kokoro-af_heart", lead_ms=0, pitch=99.0)
    assert "asetrate=48000" in filters[0]  # +12 st doubles the 24 kHz rate


def test_chorus_adds_only_the_chorus_filter(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    filters = _capture_ffmpeg(kokoro_server, monkeypatch)
    kokoro_server.tts_wav("hi", "kokoro-af_heart", lead_ms=0, chorus=True)
    assert "chorus=" in filters[0] and "asetrate=" not in filters[0]


def test_pitch_and_chorus_share_one_ffmpeg_pass(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    filters = _capture_ffmpeg(kokoro_server, monkeypatch)
    kokoro_server.tts_wav("hi", "kokoro-af_heart", lead_ms=0, pitch=-3.0, chorus=True)
    assert len(filters) == 1  # both effects in ONE pass
    assert "asetrate=" in filters[0] and "chorus=" in filters[0]


def test_robot_mode_builds_the_character_chain(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    filters = _capture_ffmpeg(kokoro_server, monkeypatch)
    kokoro_server.tts_wav("hi", "kokoro-af_heart", lead_ms=0, robot=True)
    af = filters[0]
    # The robot preset: a pitch-up + echo + band-pass + formant EQ + gain, one pass.
    assert "aecho=" in af and "highpass=f=200" in af and "lowpass=f=3500" in af
    assert "equalizer=" in af and "volume=1.8" in af and "asetrate=" in af


def test_effects_default_to_env(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(kokoro_server, "KOKORO_PITCH", 2.0)
    monkeypatch.setattr(kokoro_server, "KOKORO_CHORUS", True)
    filters = _capture_ffmpeg(kokoro_server, monkeypatch)
    kokoro_server.tts_wav("hi", "kokoro-af_heart", lead_ms=0)  # no per-request → env defaults
    assert "asetrate=" in filters[0] and "chorus=" in filters[0]


def test_audio_fx_failure_falls_back_to_dry_audio(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*a, **k):  # type: ignore[no-untyped-def]
        raise OSError("ffmpeg missing")

    monkeypatch.setattr(kokoro_server.subprocess, "run", boom)
    out = kokoro_server.tts_wav("hi", "kokoro-af_heart", lead_ms=0, pitch=4.0)
    assert out is not None
    assert _wav_frames(out) == 100  # the dry Kokoro render survives an fx failure


def test_pad_survives_a_streaming_wav_with_placeholder_sizes(
    kokoro_server: types.ModuleType,
) -> None:
    # Regression: ffmpeg streams to a pipe and can't backfill the WAV chunk sizes, leaving
    # placeholder 0xFFFFFFFF lengths. _pad must NOT copy that bogus frame count into the output
    # header — doing so overflowed the 32-bit WAV size field and 500'd every effect render.
    good = kokoro_server._floats_to_wav([0.0, 0.1, -0.1] * 10, 24000)  # 30 real frames
    b = bytearray(good)
    b[4:8] = (0xFFFFFFFF).to_bytes(4, "little")  # RIFF chunk size → placeholder
    b[40:44] = (0xFFFFFFFF).to_bytes(4, "little")  # data chunk size → placeholder
    out = kokoro_server._pad(bytes(b), 5, 5)  # 5 ms lead + trail @ 24 kHz = 120 frames each
    with wave.open(io.BytesIO(out), "rb") as w:  # must parse, not raise
        assert w.getnframes() == 30 + 120 + 120


def test_effect_render_rewraps_ffmpeg_pcm_into_a_valid_wav(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    # _apply_fx asks ffmpeg for RAW PCM (-f s16le) and re-wraps it with correct sizes, so the
    # finished clip is always a valid WAV. Simulate ffmpeg returning 40 frames of PCM.
    def fake_run(cmd, input=None, capture_output=False, timeout=None, check=False):  # type: ignore[no-untyped-def]
        assert "s16le" in cmd  # raw PCM out, not a pipe-broken WAV
        return _FakeProc(b"\x00\x01" * 40)  # 40 mono 16-bit frames

    monkeypatch.setattr(kokoro_server.subprocess, "run", fake_run)
    out = kokoro_server.tts_wav("hi", "kokoro-af_heart", lead_ms=0, pitch=4.0)
    assert out is not None
    with wave.open(io.BytesIO(out), "rb") as w:
        assert w.getframerate() == 24000
        assert w.getnframes() == 40


# --- narrator voice blending ---------------------------------------------------------------


def test_kokoro_blend_listed_after_the_plain_voices(kokoro_server: types.ModuleType) -> None:
    voices = kokoro_server.tts_voices()
    assert "kokoro-narrator" in voices
    assert voices.index("kokoro-narrator") > voices.index("kokoro-af_heart")  # blends come last


def test_kokoro_blend_weighted_averages_the_voice_styles(kokoro_server: types.ModuleType) -> None:
    kokoro_server._g2p_holder.clear()
    assert kokoro_server.tts_wav("hi", "kokoro-narrator", lead_ms=0) is not None
    voice = _FakeKokoro.last_create["voice"]
    # narrator = am_michael*0.6 + af_nicole*0.4 = [10,20]*0.6 + [30,40]*0.4 = [18, 28].
    assert isinstance(voice, _FakeStyle)
    assert voice.data == pytest.approx([18.0, 28.0])
    assert _FakeKokoro.last_create["is_phonemes"] is True  # blends still ride the misaki path


def test_kokoro_plain_voice_passes_its_name_not_a_blend(kokoro_server: types.ModuleType) -> None:
    kokoro_server._g2p_holder.clear()
    kokoro_server.tts_wav("hi", "kokoro-af_heart", lead_ms=0)
    assert _FakeKokoro.last_create["voice"] == "af_heart"  # a plain voice is a name string


def test_kokoro_blends_are_well_formed(server: types.ModuleType) -> None:
    # Guard the blend registry: non-empty (an empty blend renders None), keys don't collide with a
    # real voice name (which would shadow it), and every referenced voice is actually baked in the
    # bin (a typo would otherwise render None).
    for key, blend in server.KOKORO_BLENDS.items():
        assert blend, f"blend {key!r} is empty"
        assert key not in server.CURATED_KOKORO_VOICES, f"blend {key!r} collides with a real voice"
        for vname, _weight in blend:
            assert vname in server.CURATED_KOKORO_VOICES


# --- CED-tiny sound tagger -----------------------------------------------------------------


def _pcm_wav(samples: list[int], rate: int = 16000, channels: int = 1) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(int(x).to_bytes(2, "little", signed=True) for x in samples))
    return buf.getvalue()


class _FakeOrt(types.ModuleType):
    """onnxruntime stand-in: records the session it was asked for. The run itself is
    `_ced_run`, faked per test, so numpy never enters the backend venv."""

    loads: list[str] = []

    class SessionOptions:
        intra_op_num_threads = 0

    def __init__(self) -> None:
        super().__init__("onnxruntime")
        _FakeOrt.loads = []

    @staticmethod
    def InferenceSession(path: str, opts: object, providers: list[str]) -> object:  # noqa: N802
        _FakeOrt.loads.append(path)
        return object()


@pytest.fixture
def tag_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[types.ModuleType, list[list[float]]]:
    """A server with fake CED weights: labels a/b/c, and a model that scores each window by
    its loudest sample, so window pooling is checkable. Returns the windows it was handed."""
    mod = _load_server()
    cdir = tmp_path / "ced"
    cdir.mkdir()
    (cdir / mod.CED_MODEL).write_bytes(b"onnx")
    labels = {"id2label": {"0": "Speech", "1": "Dog", "2": "Piano"}}
    (cdir / mod.CED_LABELS).write_text(json.dumps(labels))
    monkeypatch.setattr(mod, "CED_DIR", cdir)
    monkeypatch.setitem(sys.modules, "onnxruntime", _FakeOrt())
    seen: list[list[float]] = []

    def run(session: object, window: list[float]) -> list[float]:
        seen.append(window)
        loud = max(abs(x) for x in window)
        return [0.9, loud, 0.01]

    monkeypatch.setattr(mod, "_ced_run", run)
    return mod, seen


def test_a_clip_is_tagged_best_first_and_loaded_once(
    tag_server: tuple[types.ModuleType, list[list[float]]],
) -> None:
    mod, seen = tag_server
    clip = _pcm_wav([16384] * 8000)
    assert mod.tag_wav(clip) == [("Speech", 0.9), ("Dog", 0.5)]
    assert mod.tag_wav(clip) == [("Speech", 0.9), ("Dog", 0.5)]
    # The 0.01 piano is under the floor; the model loaded once for both clips.
    assert len(_FakeOrt.loads) == 1 and len(seen) == 2 and len(seen[0]) == 8000
    assert mod.tts_health()["tagger_available"] is True


def test_a_long_clip_is_tagged_in_windows_and_keeps_each_sounds_best(
    tag_server: tuple[types.ModuleType, list[list[float]]],
) -> None:
    """The exported graph refuses much over 10 s, so a long clip goes in 10 s windows; a dog
    in the last window still counts, and a sliver of a window too short to run is dropped."""
    mod, seen = tag_server
    win = mod.CED_WINDOW
    samples = [0] * win + [8192] * win + [32767] * 100
    tags = dict(mod.tag_wav(_pcm_wav(samples)))
    assert [len(w) for w in seen] == [win, win]
    assert tags["Dog"] == 0.25


def test_a_very_short_clip_is_padded_to_what_the_model_takes(
    tag_server: tuple[types.ModuleType, list[list[float]]],
) -> None:
    mod, seen = tag_server
    assert dict(mod.tag_wav(_pcm_wav([16384] * 100)))["Dog"] == 0.5
    assert len(seen[0]) == mod.CED_MIN and seen[0][100:] == [0.0] * (mod.CED_MIN - 100)


def test_the_tagger_reads_only_16_bit_wavs_and_resamples_to_16k(server: types.ModuleType) -> None:
    same = server._wav_samples(_pcm_wav([16384, -16384]))
    assert same == [0.5, -0.5]
    # Stereo is folded to mono, and 8 kHz is stretched to 16 kHz.
    stereo = server._wav_samples(_pcm_wav([16384, 0] * 800, rate=8000, channels=2))
    assert stereo is not None and len(stereo) == 1600 and stereo[0] == 0.25
    eight_bit = io.BytesIO()
    with wave.open(eight_bit, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(1)
        w.setframerate(16000)
        w.writeframes(b"\x80" * 100)
    assert server._wav_samples(eight_bit.getvalue()) is None
    assert server._wav_samples(b"not a wav") is None
    assert server._wav_samples(_pcm_wav([])) == []


def test_no_tagger_baked_tags_nothing(
    server: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "CED_DIR", tmp_path / "ced_absent")
    assert server.tag_wav(_pcm_wav([1] * 4000)) is None
    assert server.tts_health()["tagger_available"] is False


def test_a_tagger_that_will_not_load_is_not_retried(
    tag_server: tuple[types.ModuleType, list[list[float]]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mod, _ = tag_server

    def broken(*args: object, **kwargs: object) -> object:
        _FakeOrt.loads.append("broken")
        raise RuntimeError("bad model")

    monkeypatch.setattr(_FakeOrt, "InferenceSession", staticmethod(broken))
    assert mod.tag_wav(_pcm_wav([1] * 4000)) is None
    assert mod.tag_wav(_pcm_wav([1] * 4000)) is None
    assert _FakeOrt.loads == ["broken"]
    assert "sound tagger failed to load" in capsys.readouterr().err


def test_the_tag_route_answers_tags_or_503(
    tag_server: tuple[types.ModuleType, list[list[float]]],
) -> None:
    from http.server import ThreadingHTTPServer
    from threading import Thread
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen

    mod, _ = tag_server
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), mod.Handler)
    Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}/tag"
    try:
        with urlopen(Request(url, data=_pcm_wav([16384] * 4000), method="POST")) as resp:
            assert json.loads(resp.read()) == {"tags": [["Speech", 0.9], ["Dog", 0.5]]}
        for body, status in ((b"not a wav", 503), (b"", 400)):
            with pytest.raises(HTTPError) as err:
                urlopen(Request(url, data=body, method="POST"))
            assert err.value.code == status
    finally:
        httpd.shutdown()


def test_dockerfile_bakes_the_pinned_tagger(server: types.ModuleType) -> None:
    """The weights reach /tag only if the image bakes them under the names the server reads,
    from one pinned revision checked by hash."""
    dockerfile = _DOCKERFILE.read_text()
    assert "mispeech/ced-tiny/resolve/{rev}/{name}" in dockerfile
    assert f'"{server.CED_MODEL}": "' in dockerfile and f'"{server.CED_LABELS}": "' in dockerfile
    assert 'Path("/opt/ced")' in dockerfile and str(server.CED_DIR) == "/opt/ced"
    assert "hashlib.sha256(data).hexdigest() != sha" in dockerfile


# --- Mouth cues: Rhubarb Lip Sync for talking puppets --------------------------------------


def _fake_rhubarb(tmp_path: Path, *, code: int = 0) -> Path:
    """A stand-in binary that records its argv and the dialog it was given, then prints
    Rhubarb's JSON (one cue with a shape Rhubarb never emits, to be dropped)."""
    seen = tmp_path / "argv.txt"
    out = json.dumps(
        {
            "metadata": {"duration": 0.5},
            "mouthCues": [
                {"start": 0.0, "end": 0.12, "value": "X"},
                {"start": 0.12, "end": 0.31, "value": "C"},
                {"start": 0.31, "end": 0.4, "value": "Q"},
                {"start": 0.4, "end": 0.5, "value": "A"},
            ],
        }
    )
    script = tmp_path / "rhubarb"
    script.write_text(
        "#!/bin/sh\n"
        f'echo "$@" > {seen}\n'
        'for a; do case "$prev" in -d) cat "$a" >> ' + str(seen) + ";; esac; prev=$a; done\n"
        f"cat <<'JSON'\n{out}\nJSON\n"
        f"exit {code}\n"
    )
    script.chmod(0o755)
    return script


def test_mouth_cues_come_from_rhubarb_with_the_words(
    server: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "RHUBARB", _fake_rhubarb(tmp_path))
    cues = server.mouth_cues(_pcm_wav([0] * 800), "Hello there")
    assert cues == [
        {"start": 0.0, "end": 0.12, "value": "X"},
        {"start": 0.12, "end": 0.31, "value": "C"},
        {"start": 0.4, "end": 0.5, "value": "A"},
    ]
    argv = (tmp_path / "argv.txt").read_text()
    assert "-f json --extendedShapes GHX --threads 2 -d " in argv
    assert argv.rstrip().endswith("Hello there")


def _tone(n: int, level: int = 8000) -> list[int]:
    # An 800 Hz square wave: voiced by its zero crossings, as a vowel is.
    return [level if i % 20 < 10 else -level for i in range(n)]


def test_a_cue_on_silence_rests_and_speech_keeps_its_shape(server: types.ModuleType) -> None:
    # 0.1 s of silence, then 0.1 s of a loud tone, at 16 kHz.
    levels = server._levels(_pcm_wav([0] * 1600 + _tone(1600)))
    cues = [
        {"start": 0.0, "end": 0.1, "value": "C"},
        {"start": 0.1, "end": 0.2, "value": "D"},
        {"start": 0.0, "end": 0.1, "value": "A"},
        {"start": 0.15, "end": 0.15, "value": "E"},
        {"start": 0.2, "end": 0.4, "value": "C"},
        {"start": 0.0, "end": 0.13, "value": "B"},
    ]
    rested = server._rest_on_silence(cues, levels)
    assert [c["value"] for c in rested] == ["X", "D", "A", "E", "C", "X", "B"]
    # The B ran from the pause into the tone: it rests only until the tone starts.
    assert rested[-2:] == [
        {"start": 0.0, "end": 0.09, "value": "X"},
        {"start": 0.09, "end": 0.13, "value": "B"},
    ]
    unread_levels = server._levels(b"nope")
    unread = server._rest_on_silence([{"start": 0, "end": 1, "value": "C"}], unread_levels)
    assert unread[0]["value"] == "C"


def test_a_word_running_into_a_pause_rests_for_the_pause(server: types.ModuleType) -> None:
    levels = server._levels(_pcm_wav(_tone(3200) + [0] * 4800))
    rested = server._rest_on_silence([{"start": 0.0, "end": 0.5, "value": "C"}], levels)
    # To the end of the last window the tone still reaches into.
    assert rested == [
        {"start": 0.0, "end": 0.21, "value": "C"},
        {"start": 0.21, "end": 0.5, "value": "X"},
    ]


def test_a_quiet_voice_keeps_its_words(server: types.ModuleType) -> None:
    """A cloned voice about 6 dB under Kokoro: its softer words sat under the old fixed
    threshold, and the mouth rested on them. The line's own loud level sets the bar."""
    loud, soft = _tone(8000, 1600), _tone(3200, 250)  # RMS about 0.05 and 0.008
    levels = server._levels(_pcm_wav(loud + soft + [0] * 3200))
    cues = [
        {"start": 0.0, "end": 0.5, "value": "D"},
        {"start": 0.5, "end": 0.7, "value": "C"},
        {"start": 0.7, "end": 0.9, "value": "C"},
    ]
    assert [c["value"] for c in server._rest_on_silence(cues, levels)] == ["D", "C", "X"]


def _syllables(count: int, *, hiss: bool = False) -> list[int]:
    # Syllables 0.3 s apart, each swelling to its peak and falling away, over a quiet floor.
    out: list[int] = []
    for _ in range(count):
        for i in range(4800):
            level = 200 + int(7800 * max(0.0, 1 - abs(i - 2400) / 1600))
            out.append(level if (i % 2 if hiss else i % 20 < 10) else -level)
    return out


def test_syllable_peaks_are_the_voiced_swells(server: types.ModuleType) -> None:
    peaks = server._syllable_peaks(server._levels(_pcm_wav(_syllables(3))))
    assert [round(p, 2) for p in peaks] == pytest.approx([0.15, 0.45, 0.75], abs=0.02)
    assert server._syllable_peaks(server._levels(_pcm_wav(_syllables(3, hiss=True)))) == []
    assert server._syllable_peaks([]) == []


def test_a_held_b_or_a_rest_opens_on_each_syllable(server: types.ModuleType) -> None:
    """On a cloned voice Rhubarb held B, the near-shut consonant, through loud vowels: the
    mouth looked shut while the voice was loudest (2027-01-01)."""
    levels = server._levels(_pcm_wav(_syllables(4)))
    cues = [
        {"start": 0.0, "end": 0.6, "value": "B"},
        {"start": 0.6, "end": 0.9, "value": "X"},
        {"start": 0.9, "end": 1.2, "value": "A"},
    ]
    opened = server._open_syllables(cues, levels)
    values = [c["value"] for c in opened]
    assert values == ["B", "C", "B", "C", "B", "X", "C", "X", "A"]
    first = opened[1]
    assert first["end"] - first["start"] == pytest.approx(server.MOUTH_OPEN_S, abs=0.011)
    assert first["start"] < 0.15 < first["end"]
    # One span each, no gaps, no overlaps.
    assert all(a["end"] == b["start"] for a, b in zip(opened, opened[1:], strict=False))
    assert cues[0] == {"start": 0.0, "end": 0.6, "value": "B"}


def test_a_short_b_and_the_other_shapes_stay(server: types.ModuleType) -> None:
    levels = server._levels(_pcm_wav(_syllables(2)))
    cues = [
        {"start": 0.0, "end": 0.1, "value": "B"},
        {"start": 0.1, "end": 0.2, "value": "B"},
        {"start": 0.2, "end": 0.4, "value": "G"},
        {"start": 0.4, "end": 0.6, "value": "D"},
    ]
    assert server._open_syllables(cues, levels) == cues


def test_a_c_near_the_edge_of_a_cue_takes_the_sliver(server: types.ModuleType) -> None:
    levels = server._levels(_pcm_wav(_syllables(1)))
    opened = server._open_syllables([{"start": 0.1, "end": 0.35, "value": "X"}], levels)
    assert [c["value"] for c in opened] == ["C", "X"]
    assert opened[0]["start"] == 0.1


def test_a_vowel_held_over_a_pause_between_two_words_rests_for_the_pause(
    server: types.ModuleType,
) -> None:
    levels = server._levels(_pcm_wav(_tone(1600) + [0] * 4800 + _tone(1600)))
    rested = server._rest_on_silence([{"start": 0.05, "end": 0.45, "value": "C"}], levels)
    assert [c["value"] for c in rested] == ["C", "X", "C"]
    assert rested[1]["start"] == pytest.approx(0.11) and rested[1]["end"] == pytest.approx(0.39)


def test_each_peak_in_a_held_b_opens_though_the_first_split_it(server: types.ModuleType) -> None:
    # Two peaks 0.12 s apart: the second must not see the short B the first one left.
    levels = [(0.001, 0.05)] * 40
    for k, rms in ((4, 0.1), (16, 0.1)):
        levels[k] = (rms, 0.05)
    opened = server._open_syllables([{"start": 0.0, "end": 0.3, "value": "B"}], levels)
    assert [c["value"] for c in opened] == ["C", "B"]
    assert opened == [
        {"start": 0.0, "end": 0.23, "value": "C"},
        {"start": 0.23, "end": 0.3, "value": "B"},
    ]


def test_room_tone_on_a_mostly_silent_line_is_no_syllable(server: types.ModuleType) -> None:
    hum = _tone(30000, 30)  # RMS about 0.001, under the quiet floor
    levels = server._levels(_pcm_wav(hum + _tone(1300)))
    assert server._loud_level(levels) < server.MOUTH_QUIET_FLOOR
    assert all(p > 1.8 for p in server._syllable_peaks(levels))


def _two_syllables(dip: float) -> list[tuple[float, float]]:
    # Peaks at windows 10 and 30 (0.11 s and 0.31 s), the voice falling to `dip` of them at 20.
    levels = [(0.001, 0.05)] * 45
    for k in range(5, 36):
        levels[k] = (0.1 * (1 - (1 - dip) * max(0.0, 1 - abs(k - 20) / 10)), 0.05)
    levels[10] = levels[30] = (0.11, 0.05)
    return levels


def test_two_syllables_under_one_open_shape_are_parted(server: types.ModuleType) -> None:
    """Two syllables under one open mouth read as one (owner, 2027-01-01: "some syllables
    could be more distinct")."""
    parted = server._part_syllables(
        [{"start": 0.0, "end": 0.45, "value": "C"}], _two_syllables(0.3)
    )
    assert [c["value"] for c in parted] == ["C", "B", "C"]
    b = parted[1]
    assert b["end"] - b["start"] == pytest.approx(server.MOUTH_PART_S, abs=0.002)
    assert b["start"] < 0.21 < b["end"]


def test_a_shallow_dip_or_a_changing_mouth_is_not_parted(server: types.ModuleType) -> None:
    one = [{"start": 0.0, "end": 0.45, "value": "C"}]
    assert server._part_syllables(one, _two_syllables(0.9)) == one
    # C then E already changes the mouth between the peaks.
    two = [{"start": 0.0, "end": 0.22, "value": "C"}, {"start": 0.22, "end": 0.45, "value": "E"}]
    assert server._part_syllables(two, _two_syllables(0.3)) == two
    # H looks like C, so H then C is one mouth and is parted.
    alike = [{"start": 0.0, "end": 0.35, "value": "H"}, {"start": 0.35, "end": 0.45, "value": "C"}]
    assert "B" in [c["value"] for c in server._part_syllables(alike, _two_syllables(0.3))]
    assert server._part_syllables(one, []) == one


def test_rhubarbs_short_b_near_the_dip_grows_to_a_parting(server: types.ModuleType) -> None:
    """Rhubarb's own B between syllables, a frame or two long, was merged away by the driver
    as a blip."""
    cues = [
        {"start": 0.0, "end": 0.2, "value": "C"},
        {"start": 0.2, "end": 0.25, "value": "B"},
        {"start": 0.25, "end": 0.45, "value": "D"},
    ]
    parted = server._part_syllables(cues, _two_syllables(0.3))
    assert [c["value"] for c in parted] == ["C", "B", "D"]
    assert parted[1]["end"] - parted[1]["start"] == pytest.approx(server.MOUTH_PART_S, abs=0.002)
    assert parted[0]["end"] == parted[1]["start"] and parted[1]["end"] == parted[2]["start"]
    # Between neighbors with no spare, it stays as it was.
    tight = [
        {"start": 0.13, "end": 0.2, "value": "C"},
        {"start": 0.2, "end": 0.25, "value": "B"},
        {"start": 0.25, "end": 0.32, "value": "D"},
    ]
    assert server._part_syllables(tight, _two_syllables(0.3)) == tight


def test_rhubarbs_b_on_a_peak_is_not_grown_over_it(server: types.ModuleType) -> None:
    cues = [
        {"start": 0.0, "end": 0.26, "value": "C"},
        {"start": 0.26, "end": 0.32, "value": "B"},
        {"start": 0.32, "end": 0.45, "value": "D"},
    ]
    parted = server._part_syllables(cues, _two_syllables(0.3))
    assert {"start": 0.26, "end": 0.32, "value": "B"} in parted
    peak = server._syllable_peaks(_two_syllables(0.3))[1]
    grown = [c for c in parted if c["value"] == "B" and c["start"] <= peak < c["end"]]
    assert grown == [{"start": 0.26, "end": 0.32, "value": "B"}]


def test_a_parting_never_covers_a_syllables_peak(server: types.ModuleType) -> None:
    import random  # noqa: PLC0415 - this test alone

    rng = random.Random(7)
    for _ in range(1500):
        # Syllables: swells at random spacing, each falling off over a few windows.
        centers = sorted(rng.sample(range(3, 58), rng.randint(2, 6)))
        levels = [
            (0.002 + max(0.1 * max(0.0, 1 - abs(k - c) / rng.randint(3, 8)) for c in centers), 0.05)
            for k in range(60)
        ]
        cues, t = [], 0.0
        while t < 0.6:
            step = round(rng.choice([0.03, 0.05, 0.07, 0.12, 0.2]), 3)
            cues.append(
                {"start": round(t, 3), "end": round(t + step, 3), "value": rng.choice("BCDEH")}
            )
            t += step
        peaks = server._syllable_peaks(levels)
        before = {(c["start"], c["end"]) for c in cues if c["value"] == "B"}
        parted = server._part_syllables(cues, levels)
        assert all(a["end"] == b["start"] for a, b in zip(parted, parted[1:], strict=False))
        for c in parted:
            if c["value"] != "B" or (c["start"], c["end"]) in before:
                continue
            assert not any(c["start"] <= p < c["end"] for p in peaks), (c, peaks)


def _phrase(*peaks: float) -> list[tuple[float, float]]:
    # One window each at the given loudness, 0.2 s apart from 0.2 s, over a quiet floor.
    levels = [(0.001, 0.05)] * (20 * len(peaks) + 40)
    for i, rms in enumerate(peaks):
        levels[20 + 20 * i] = (rms, 0.05)
    return levels


def test_a_phrases_loudest_syllable_opens_wider_and_its_quietest_less(
    server: types.ModuleType,
) -> None:
    """Every syllable opened the same, where the stressed one should open widest."""
    levels = _phrase(0.05, 0.1, 0.06, 0.04, 0.05)
    peaks = server._syllable_peaks(levels)
    cues = [{"start": round(p - 0.1, 3), "end": round(p + 0.1, 3), "value": "C"} for p in peaks]
    cues[3]["value"] = "D"
    sized = server._size_syllables(cues, levels)
    values = [c["value"] for c in sized]
    # The loud one pops to D for MOUTH_WIDE_S around its peak; the rest of its cue stays C.
    assert values[:4] == ["C", "C", "D", "C"]
    wide = sized[2]
    assert wide["end"] - wide["start"] == pytest.approx(server.MOUTH_WIDE_S, abs=0.002)
    assert wide["start"] < peaks[1] < wide["end"]
    # The two quietest (0.04, then a 0.05): the D drops to C.
    assert "D" not in values[4:]
    assert all(a["end"] == b["start"] for a, b in zip(sized, sized[1:], strict=False))


def test_a_short_cue_or_a_closure_keeps_its_size(server: types.ModuleType) -> None:
    levels = _phrase(0.05, 0.1)
    peaks = server._syllable_peaks(levels)
    short = [{"start": peaks[1] - 0.03, "end": peaks[1] + 0.03, "value": "C"}]
    assert server._size_syllables(short, levels) == short
    closure = [{"start": peaks[1] - 0.1, "end": peaks[1] + 0.1, "value": "A"}]
    assert server._size_syllables(closure, levels) == closure
    assert server._size_syllables(short, []) == short


def test_a_closure_is_held_three_frames_from_the_sound_before(server: types.ModuleType) -> None:
    cues = [
        {"start": 0.0, "end": 0.3, "value": "C"},
        {"start": 0.3, "end": 0.34, "value": "A"},
        {"start": 0.34, "end": 0.6, "value": "D"},
        {"start": 0.6, "end": 0.67, "value": "B"},
        {"start": 0.67, "end": 0.72, "value": "G"},
        {"start": 0.72, "end": 0.9, "value": "X"},
        {"start": 0.9, "end": 1.0, "value": "C"},
        {"start": 1.0, "end": 1.02, "value": "A"},
        {"start": 1.02, "end": 1.3, "value": "E"},
    ]
    held = server._hold_closures(cues, [])
    assert held[1] == {"start": 0.24, "end": 0.34, "value": "A"}
    # The B before the f/v has no spare, so the f/v takes its time from the rest after it.
    assert held[3] == {"start": 0.6, "end": 0.67, "value": "B"}
    assert held[4] == {"start": 0.67, "end": 0.77, "value": "G"}
    # Never from the vowel after: the release stays on its sound.
    assert held[7] == {"start": 0.97, "end": 1.02, "value": "A"}
    assert held[8]["start"] == 1.02
    assert all(a["end"] == b["start"] for a, b in zip(held, held[1:], strict=False))
    assert cues[1]["start"] == 0.3


def test_a_held_closure_leaves_the_vowel_peak_and_the_accent_open(
    server: types.ModuleType,
) -> None:
    """A closure grown back over a vowel's loudest moment shut the syllable it followed."""
    levels = _phrase(0.05, 0.1)  # peaks at 0.2 and 0.4
    cues = [
        {"start": 0.1, "end": 0.43, "value": "C"},
        {"start": 0.43, "end": 0.45, "value": "A"},
        {"start": 0.45, "end": 0.7, "value": "C"},
    ]
    # The peak at 0.41 is too near for the A to grow back, and the E after keeps its release.
    assert server._hold_closures(cues, levels) == cues
    wide = [
        {"start": 0.0, "end": 0.1, "value": "D"},
        {"start": 0.1, "end": 0.12, "value": "A"},
        {"start": 0.12, "end": 0.4, "value": "E"},
    ]
    assert server._hold_closures(wide, []) == wide


def test_sizing_keeps_the_partings_around_the_accent(server: types.ModuleType) -> None:
    levels = _phrase(0.05, 0.1, 0.06, 0.04, 0.05)
    cues = [{"start": 0.1, "end": 1.11, "value": "C"}]
    shaped = server._shape_line(cues, levels)
    assert [c["value"] for c in shaped].count("B") == 4
    assert "D" in [c["value"] for c in shaped]


def _held_rhubarb(tmp_path: Path, *, phonetic_moves: bool) -> Path:
    """A stand-in that holds one "B" over the line, as Rhubarb's word recognizer did on one of
    the owner's cloned voices, and with `-r phonetic` moves only when told to."""
    held = json.dumps(
        {
            "mouthCues": [
                {"start": 0.0, "end": 0.41, "value": "X"},
                {"start": 0.41, "end": 1.89, "value": "B"},
                {"start": 1.89, "end": 1.92, "value": "X"},
            ]
        }
    )
    moving = json.dumps(
        {
            "mouthCues": [
                {"start": 0.0, "end": 0.4, "value": "X"},
                *(
                    {"start": 0.4 + i * 0.15, "end": 0.55 + i * 0.15, "value": "CEDB"[i % 4]}
                    for i in range(10)
                ),
            ]
        }
    )
    phonetic = moving if phonetic_moves else held
    script = tmp_path / "rhubarb"
    script.write_text(
        "#!/bin/sh\n"
        f'echo "$@" >> {tmp_path / "argv.txt"}\n'
        'case "$*" in *"-r phonetic"*)\n'
        f"cat <<'JSON'\n{phonetic}\nJSON\n;;\n"
        f"*) cat <<'JSON'\n{held}\nJSON\n;;\nesac\n"
    )
    script.chmod(0o755)
    return script


def test_a_line_read_as_one_held_shape_is_read_again_phonetically(
    server: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "RHUBARB", _held_rhubarb(tmp_path, phonetic_moves=True))
    cues = server.mouth_cues(_pcm_wav([0] * 800), "Hello how are you today")
    assert cues is not None and len({c["value"] for c in cues}) > 2
    runs = (tmp_path / "argv.txt").read_text().splitlines()
    assert " -d " in runs[0] and "-r phonetic" in runs[1] and " -d " not in runs[1]


def test_a_line_that_never_moves_either_way_has_no_cues(
    server: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # None, so the puppet babbles in time with it rather than holding its mouth shut.
    monkeypatch.setattr(server, "RHUBARB", _held_rhubarb(tmp_path, phonetic_moves=False))
    assert server.mouth_cues(_pcm_wav([0] * 800), "Hello how are you today") is None


def test_a_vowel_laid_over_a_pause_is_rested_before_the_read_is_judged(
    server: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Speech, 1.5 s of quiet that Rhubarb painted "D", then speech: one read, not a retry.
    loud = [8000 if i % 20 < 10 else -8000 for i in range(3200)]
    wav = _pcm_wav(loud + [0] * 24000 + loud)
    body = json.dumps(
        {
            "mouthCues": [
                {"start": 0.0, "end": 0.2, "value": "C"},
                {"start": 0.2, "end": 1.7, "value": "D"},
                {"start": 1.7, "end": 1.9, "value": "E"},
            ]
        }
    )
    script = tmp_path / "rhubarb"
    script.write_text(
        f"#!/bin/sh\necho \"$@\" >> {tmp_path / 'argv.txt'}\ncat <<'JSON'\n{body}\nJSON\n"
    )
    script.chmod(0o755)
    monkeypatch.setattr(server, "RHUBARB", script)
    cues = server.mouth_cues(wav, "Hi ... there")
    # The pause rests; the first word, the louder peak of its phrase, pops wide at its start.
    assert cues is not None and [c["value"] for c in cues] == ["D", "C", "X", "E"]
    assert len((tmp_path / "argv.txt").read_text().splitlines()) == 1


def test_a_held_read_with_no_time_left_is_not_read_again(
    server: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Both reads share one budget, so a retry that would outlast the caller is skipped.
    monkeypatch.setattr(server, "RHUBARB", _held_rhubarb(tmp_path, phonetic_moves=True))
    monkeypatch.setattr(server, "RHUBARB_TIMEOUT_S", 0)
    assert server.mouth_cues(_pcm_wav([0] * 800), "Hello how are you today") is None
    assert len((tmp_path / "argv.txt").read_text().splitlines()) == 1


def test_a_read_that_runs_out_of_time_has_no_cues(
    server: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "rhubarb"
    script.write_text("#!/bin/sh\nsleep 5\n")
    script.chmod(0o755)
    monkeypatch.setattr(server, "RHUBARB", script)
    monkeypatch.setattr(server, "RHUBARB_TIMEOUT_S", 0)
    assert server.mouth_cues(_pcm_wav([0] * 800), "Hello") is None
    assert server._rhubarb_lock.acquire(blocking=False)
    server._rhubarb_lock.release()


def test_a_held_read_is_one_long_shape_or_too_few_for_the_speech(
    server: types.ModuleType,
) -> None:
    def cue(start: float, end: float, value: str = "C") -> dict[str, object]:
        return {"start": start, "end": end, "value": value}

    assert server._held([cue(0, 1.2)])
    assert server._held([cue(0, 0.9), cue(0.9, 1.8, "D")])
    # Real speech: a shape every 0.15 s; a short line; a long pause.
    assert not server._held([cue(i * 0.15, (i + 1) * 0.15) for i in range(12)])
    assert not server._held([cue(0, 0.5)])
    assert not server._held([cue(0, 0.2), cue(0.2, 3.0, "X"), cue(3.0, 3.2, "D")])


def test_mouth_cues_skip_the_dialog_without_words(
    server: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "RHUBARB", _fake_rhubarb(tmp_path))
    assert server.mouth_cues(_pcm_wav([0] * 800), "  ")
    assert " -d " not in (tmp_path / "argv.txt").read_text()


def test_mouth_cues_are_none_without_rhubarb_or_when_it_fails(
    server: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "RHUBARB", tmp_path / "missing")
    assert server.mouth_cues(b"wav", "hi") is None
    monkeypatch.setattr(server, "RHUBARB", _fake_rhubarb(tmp_path, code=1))
    assert server.mouth_cues(b"wav", "hi") is None


def test_mouth_cues_are_none_when_rhubarb_prints_no_cue_list(
    server: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "rhubarb"
    script.write_text("#!/bin/sh\necho '{\"mouthCues\": null}'\n")
    script.chmod(0o755)
    monkeypatch.setattr(server, "RHUBARB", script)
    assert server.mouth_cues(b"wav", "hi") is None


def test_a_backlog_of_lip_reads_is_refused(
    server: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "RHUBARB", _fake_rhubarb(tmp_path))
    monkeypatch.setattr(server, "RHUBARB_LOCK_WAIT_S", 0.05)
    server._rhubarb_lock.acquire()
    try:
        assert server.mouth_cues(_pcm_wav([0] * 800), "hi") is None
    finally:
        server._rhubarb_lock.release()
    assert server.mouth_cues(_pcm_wav([0] * 800), "hi")


def test_the_mouth_route_answers_cues_422_or_503(
    server: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from http.server import ThreadingHTTPServer
    from threading import Thread
    from urllib.error import HTTPError
    from urllib.parse import quote
    from urllib.request import Request, urlopen

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}/mouth"
    wav = _pcm_wav([0] * 800)

    def status(body: bytes, query: str = "") -> int:
        with pytest.raises(HTTPError) as err:
            urlopen(Request(url + query, data=body, method="POST"))
        return err.value.code

    try:
        monkeypatch.setattr(server, "RHUBARB", tmp_path / "missing")
        assert status(wav) == 503
        assert status(b"") == 400
        monkeypatch.setattr(server, "RHUBARB", _fake_rhubarb(tmp_path))
        req = Request(f"{url}?text={quote('Tom here')}", data=wav, method="POST")
        with urlopen(req) as resp:
            assert [c["value"] for c in json.loads(resp.read())["cues"]] == ["X", "C", "A"]
        assert (tmp_path / "argv.txt").read_text().rstrip().endswith("Tom here")
        monkeypatch.setattr(server, "mouth_cues", lambda *_: (_ for _ in ()).throw(OSError()))
        assert status(wav) == 422
        monkeypatch.setattr(server, "MOUTH_MAX_BYTES", 10)
        assert status(wav) == 413
    finally:
        httpd.shutdown()


_REAL_RHUBARB = Path.home() / ".cache/jbrain/rhubarb/rhubarb"


@pytest.mark.skipif(not _REAL_RHUBARB.is_file(), reason="scripts/dev-setup.sh fetches Rhubarb")
def test_the_real_rhubarb_reads_a_clip(
    server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "RHUBARB", _REAL_RHUBARB)
    cues = server.mouth_cues(_pcm_wav([0] * 8000), "Hello")
    assert cues and cues[0]["start"] == 0.0 and {c["value"] for c in cues} <= set("ABCDEFGHX")


def test_dockerfile_bakes_the_pinned_rhubarb(server: types.ModuleType) -> None:
    """/mouth works only if the image unpacks the binary and its model where the server looks,
    from the pinned release checked by hash."""
    dockerfile = _DOCKERFILE.read_text()
    assert 'version = "1.14.0"' in dockerfile
    assert "rhubarb-lip-sync/releases/download/" in dockerfile
    assert 'Path("/opt/rhubarb")' in dockerfile and str(server.RHUBARB) == "/opt/rhubarb/rhubarb"
    assert 'rel == "rhubarb" or rel.startswith("res/")' in dockerfile
    assert "hashlib.sha256(data).hexdigest() != sha" in dockerfile


# --- The speech-sound aligner ----------------------------------------------------------------


def _spiky(frames: int, spikes: dict[int, int], n: int) -> list[list[float]]:
    """CTC log-probabilities over `frames`: blank everywhere but phone j at frame `spikes[f]`."""
    rows = []
    for t in range(frames):
        row = [-9.0] * (n + 1)
        row[1 + spikes[t] if t in spikes else 0] = -0.01
        rows.append(row)
    return rows


def test_ctc_places_each_phone_at_its_frames(server: types.ModuleType) -> None:
    logp = _spiky(20, {3: 0, 4: 0, 9: 1, 15: 2}, 3)
    assert server._ctc_align(logp, [7, 8, 9]) == [(3, 5), (9, 10), (15, 16)]
    # The same phone twice needs a blank between: its two touching frames are one phone held,
    # and the second finds its own frame after the blank.
    twice = _spiky(12, {3: 0, 4: 0, 8: 0}, 2)
    for t in (3, 4, 8):
        twice[t][2] = twice[t][1]
    assert server._ctc_align(twice, [5, 5]) == [(3, 5), (8, 9)]
    assert server._ctc_align(_spiky(2, {}, 3), [1, 2, 3]) is None
    assert server._ctc_align(_spiky(5, {}, 0), []) is None


def test_aligned_phones_become_mouths_that_rest_in_pauses(server: types.ModuleType) -> None:
    """h takes its vowel's shape, a short i shows eh, and a long gap holds then rests."""
    lead = server.ALIGNER_LEAD_S
    phones = ["h", "ɪ", "m", "oʊ"]
    spans = [(10, 11), (14, 15), (20, 21), (60, 61)]
    cues = server._phone_cues(phones, spans, 2.0)
    assert [c["value"] for c in cues] == ["X", "C", "A", "X", "E", "X"]
    assert cues[1] == {"start": round(0.2 - lead, 3), "end": round(0.4 - lead, 3), "value": "C"}
    assert cues[2]["end"] == round(0.4 - lead + server.ALIGNER_HOLD_S, 3)
    assert cues[4]["start"] == round(1.2 - lead, 3) and cues[-1]["end"] == 2.0
    assert all(a["end"] == b["start"] for a, b in zip(cues, cues[1:], strict=False))


def test_espeak_phones_drop_stress_and_unknown_phones(
    server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[list[str]] = []

    def run(argv: list[str], **kw: object) -> object:
        seen.append(argv)
        assert kw["input"] == "Hello"
        return types.SimpleNamespace(stdout="h ə l ˈoʊ ʔ\n")

    monkeypatch.setattr(server.subprocess, "run", run)
    assert server._espeak_phones("Hello", {"h": 1, "ə": 2, "l": 3, "oʊ": 4}) == [
        "h",
        "ə",
        "l",
        "oʊ",
    ]
    assert seen[0][:2] == ["espeak-ng", "-q"] and "en-us" in seen[0]

    def fail(argv: list[str], **kw: object) -> object:
        raise server.subprocess.TimeoutExpired(argv, 1)

    monkeypatch.setattr(server.subprocess, "run", fail)
    assert server._espeak_phones("Hello", {"h": 1}) is None


class _AlignerOrt(_FakeOrt):
    """onnxruntime stand-in for the aligner: `_aligner_run` is faked, so the session is a token."""


@pytest.fixture
def aligner_server(
    server: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[types.ModuleType]:
    adir = tmp_path / "aligner"
    adir.mkdir()
    (adir / server.ALIGNER_MODEL).write_bytes(b"onnx")
    (adir / (server.ALIGNER_MODEL + ".data")).write_bytes(b"weights")
    (adir / server.ALIGNER_VOCAB).write_text(json.dumps({"<pad>": 0, "h": 1, "ɛ": 2, "l": 3}))
    monkeypatch.setattr(server, "ALIGNER_DIR", adir)
    monkeypatch.setitem(sys.modules, "onnxruntime", _AlignerOrt())
    monkeypatch.setattr(server, "_espeak_phones", lambda text, vocab: ["h", "ɛ", "l"])
    monkeypatch.setattr(server, "RHUBARB", tmp_path / "missing")
    runs: list[list[int]] = []

    def run(session: object, samples: list[float], ids: list[int]) -> list[list[float]]:
        runs.append(ids)
        return _spiky(len(samples) // 320, {5: 0, 10: 1, 15: 2}, 3)

    monkeypatch.setattr(server, "_aligner_run", run)
    server.runs = runs  # type: ignore[attr-defined]
    yield server
    for timer in server._aligner_release:
        timer.cancel()
    server._aligner_holder.clear()


def test_a_line_with_words_is_timed_by_the_aligner_without_rhubarb(
    aligner_server: types.ModuleType,
) -> None:
    server = aligner_server
    loud = _pcm_wav([8000 if (i // 40) % 2 else -8000 for i in range(8000)])
    cues = server.mouth_cues(loud, "Hell")
    assert cues and {c["value"] for c in cues} >= {"C", "H"}
    assert server.runs == [[1, 2, 3]]
    assert server.mouth_cues(loud, "Hell")
    # Loaded once for both lines, and let go after the idle spell.
    assert len(_FakeOrt.loads) == 1 and server._aligner_release
    assert server.tts_health()["aligner_available"] is True
    server._aligner_used[0] -= server.ALIGNER_IDLE_S
    server._drop_aligner()
    assert server._aligner_holder == []


def test_a_line_the_aligner_cannot_place_goes_to_rhubarb(
    aligner_server: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = aligner_server
    monkeypatch.setattr(server, "RHUBARB", _fake_rhubarb(tmp_path))
    wav = _pcm_wav([0] * 800)
    monkeypatch.setattr(server, "_aligner_run", lambda *_: _spiky(1, {}, 3))
    assert [c["value"] for c in server.mouth_cues(wav, "Hello there")] == ["X", "C", "A"]

    def broken(*_: object) -> list[list[float]]:
        raise RuntimeError("bad graph")

    monkeypatch.setattr(server, "_aligner_run", broken)
    assert [c["value"] for c in server.mouth_cues(wav, "Hello there")] == ["X", "C", "A"]
    # Without words there is nothing to align.
    assert server._aligned_cues(wav, "  ") is None
    server._aligner_lock.acquire()
    try:
        monkeypatch.setattr(server, "ALIGNER_LOCK_WAIT_S", 0.01)
        assert server._aligned_cues(wav, "Hello") is None
    finally:
        server._aligner_lock.release()


def test_a_line_longer_than_the_aligner_reads_goes_to_rhubarb(
    aligner_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(aligner_server, "ALIGNER_MAX_S", 1)
    assert aligner_server._aligned_cues(_pcm_wav([0] * 16001), "Hello") is None
    assert aligner_server._aligned_cues(_pcm_wav([0] * 15000), "Hello")


def test_an_aligner_that_failed_to_load_reports_itself_off(
    aligner_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Broken(_AlignerOrt):
        @staticmethod
        def InferenceSession(path: str, opts: object, providers: list[str]) -> object:  # noqa: N802
            raise RuntimeError("out of memory")

    monkeypatch.setitem(sys.modules, "onnxruntime", Broken())
    assert aligner_server._aligned_cues(_pcm_wav([0] * 8000), "Hello") is None
    assert aligner_server.tts_health()["aligner_available"] is False


def test_dockerfile_bakes_the_pinned_aligner_upcast() -> None:
    server = _load_server()
    dockerfile = _DOCKERFILE.read_text()
    assert "sadda-speech/wav2vec2-espeak-ctc/resolve/{rev}/{name}" in dockerfile
    assert 'Path("/opt/aligner")' in dockerfile and str(server.ALIGNER_DIR) == "/opt/aligner"
    assert f'"{server.ALIGNER_VOCAB}": "' in dockerfile
    assert f'str(d / "{server.ALIGNER_MODEL}"), save_as_external_data=True' in dockerfile
    assert "digest.hexdigest() != sha" in dockerfile


# --- Text normalization: links, money shorthand, numeric dates, and the NeMo normalizer --------


def test_speakable_text_speaks_only_the_host_of_a_link(server: types.ModuleType) -> None:
    said = server._speakable_text(
        "See https://www.example.com/a/long-page.html?utm_source=x&id=12345 for details."
    )
    assert said == "See example dot com for details."
    said = server._speakable_text(
        "Or www.floridatoday.com/story/news/2026/12/13/port-st-john/123456/ and example.org/abc."
    )
    assert said == "Or floridatoday dot com and example dot org."


def test_speakable_text_reads_email_and_leaves_file_names(server: types.ModuleType) -> None:
    said = server._speakable_text("Email jbrain@example.com about speakable.js.")
    assert said == "Email jbrain at example dot com about speakable.js."


def test_speakable_text_expands_money_shorthand(server: types.ModuleType) -> None:
    said = server._speakable_text("It costs $12k, $2.5M or $3bn.")
    assert said == "It costs 12 thousand dollars, 2.5 million dollars or 3 billion dollars."


def test_speakable_text_reads_a_numeric_date_with_a_year(server: types.ModuleType) -> None:
    assert server._speakable_text("Sold on 3/14/2025.") == (
        "Sold on March fourteenth, twenty twenty five."
    )
    # Not a real month/day, so it is left as written rather than guessed at.
    assert server._speakable_text("Code 13/40/2025") == "Code 13/40/2025"


class _FakeNormalizer:
    """Stand-in for NeMo's Normalizer: records its construction and the sentences it saw."""

    inits: list[dict] = []
    seen: list[str] = []

    def __init__(self, **kwargs: object) -> None:
        type(self).inits.append(dict(kwargs))

    def split_text_into_sentences(self, text: str) -> list[str]:
        # Like NeMo's, it doesn't end a sentence at an abbreviation ("St.").
        return re.findall(r".+?(?:\b[a-z]{3,}\.|$)\s*", text.strip())

    def normalize(self, text: str, punct_post_process: bool = False) -> str:
        text = text.strip()
        type(self).seen.append(text)
        return text.replace("St.", "Saint")


@pytest.fixture
def nemo(
    kokoro_server: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> types.ModuleType:
    """The kokoro server with NeMo importable and its compiled grammar cache present."""
    _FakeNormalizer.inits = []
    _FakeNormalizer.seen = []
    names = (
        "nemo_text_processing",
        "nemo_text_processing.text_normalization",
        "nemo_text_processing.text_normalization.normalize",
    )
    for name in names:
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    sys.modules[names[-1]].Normalizer = _FakeNormalizer  # type: ignore[attr-defined]
    cache = tmp_path / "nemo-tn"
    cache.mkdir()
    (cache / "en_tn_tokenize.far").write_bytes(b"far")
    monkeypatch.setattr(kokoro_server, "TN_CACHE_DIR", cache)
    kokoro_server._tn_holder.clear()
    return kokoro_server


def test_nemo_normalizes_each_sentence_before_the_voice(nemo: types.ModuleType) -> None:
    assert nemo.tts_wav("Port St. John is near. It was great.", "kokoro-af_heart", lead_ms=0)
    assert _FakeNormalizer.seen == ["Port St. John is near.", "It was great."]
    assert _FakeG2P.calls[-1] == "Port Saint John is near. It was great."
    # Built with the arguments the image's precompiled cache was made for, from that cache.
    assert _FakeNormalizer.inits == [
        {"input_case": "cased", "lang": "en", "cache_dir": str(nemo.TN_CACHE_DIR)}
    ]
    nemo.tts_wav("Again.", "kokoro-af_heart", lead_ms=0)
    assert len(_FakeNormalizer.inits) == 1  # loaded once, held resident
    assert nemo.tts_health()["text_normalizer"] == "nemo"


def test_nemo_is_skipped_without_its_precompiled_cache(
    nemo: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # No compiled grammars → never construct it (a runtime compile would stall the clip ~40 s).
    monkeypatch.setattr(nemo, "TN_CACHE_DIR", tmp_path / "absent")
    nemo._tn_holder.clear()
    assert nemo._normalize_text("Port St. John.") == "Port St. John."
    assert _FakeNormalizer.inits == []
    assert nemo.tts_health()["text_normalizer"] == "regex"


def test_nemo_import_failure_degrades_to_the_regex_passes(
    nemo: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delitem(sys.modules, "nemo_text_processing.text_normalization.normalize")
    monkeypatch.setitem(sys.modules, "nemo_text_processing.text_normalization.normalize", None)
    nemo._tn_holder.clear()
    assert nemo._normalize_text("Port St. John.") == "Port St. John."
    assert "NeMo text normalizer unavailable" in capsys.readouterr().err


def test_nemo_failure_mid_render_keeps_the_text(
    nemo: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def boom(_self, _text, punct_post_process=False):  # type: ignore[no-untyped-def]
        raise RuntimeError("fst exploded")

    monkeypatch.setattr(_FakeNormalizer, "normalize", boom)
    assert nemo.tts_wav("Port St. John.", "kokoro-af_heart", lead_ms=0) is not None
    assert _FakeG2P.calls[-1] == "Port St. John."
    assert "text normalize failed" in capsys.readouterr().err


def test_dockerfile_precompiles_nemo_where_the_server_looks(server: types.ModuleType) -> None:
    dockerfile = _DOCKERFILE.read_text()
    assert "nemo-text-processing==" in dockerfile
    assert f"cache_dir='{server.TN_CACHE_DIR}'" in dockerfile
    assert "input_case='cased', lang='en'" in dockerfile
    # The venv carries the current kokoro-onnx, and upstream phonemizer is reinstalled last so the
    # module misaki and kokoro-onnx both import is deterministic.
    assert "kokoro-onnx==0.6.1" in dockerfile
    assert "--reinstall-package phonemizer" in dockerfile
    # cdifflib (a NeMo dependency) ships no wheels: without a compiler in that step, NeMo never
    # installed and read-aloud ran on the regex passes. The compiler leaves with the step.
    step = dockerfile[
        dockerfile.index("gcc libc6-dev;") : dockerfile.index("rm -f /tmp/tts-venv.before")
    ]
    assert "nemo-text-processing==" in step
    assert "apt-get purge -y --auto-remove gcc libc6-dev" in dockerfile


def test_link_punctuation_is_read_once(server: types.ModuleType) -> None:
    assert server._speakable_text("Visit https://example.com, then go.") == (
        "Visit example dot com, then go."
    )
    assert server._speakable_text("Is it www.google.com?") == "Is it google dot com?"


def test_versions_streets_and_literals_are_words_before_nemo(server: types.ModuleType) -> None:
    said = server._speakable_text("Upgrade to 0.6.1 or Kokoro v1.0 now.")
    assert said == "Upgrade to zero point six point one or Kokoro version one point zero now."
    # A street suffix becomes the street word; "St. John" / "Dr. Smith" are left for NeMo.
    said = server._speakable_text("Meet on Baker St. at noon, Elm Dr. too, near Port St. John.")
    assert said == "Meet on Baker Street at noon, Elm Drive too, near Port St. John."
    said = server._speakable_text("Fine, e.g. order #42 from Bleepbloop_City.")
    assert said == "Fine, for example, order number 42 from Bleepbloop City."


def test_nemo_keeps_line_breaks(nemo: types.ModuleType) -> None:
    assert nemo._normalize_text("Port St. John\n\nIt was great.") == (
        "Port Saint John\n\nIt was great."
    )


# --- Qwen3-TTS (the opt-in `gufo-tts` service) ---------------------------------------------


def _qwen_wav_bytes(frames: int = 2400, rate: int = 24000) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x01\x00" * frames)
    return out.getvalue()


# 0.1 s of what a streamed Qwen3 render sends: raw 16-bit mono PCM at 24 kHz, no header.
_QWEN_PCM = b"\x01\x00" * 2400


class _FakeResp(io.BytesIO):
    status = 200

    def __enter__(self) -> "_FakeResp":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def _fake_gufo_tts(
    mod: types.ModuleType, monkeypatch: pytest.MonkeyPatch, *, up: bool = True, fail: bool = False
) -> list[dict]:
    """Point the server at a stand-in `gufo-tts`: /health answers `up`, and a speech request is
    recorded and answered with a WAV, or refused when `fail`."""
    calls: list[dict] = []

    def urlopen(req, timeout=None):  # type: ignore[no-untyped-def]
        if isinstance(req, str):
            if not up:
                raise OSError("connection refused")
            assert req.endswith("/health")
            return _FakeResp(b"OK")
        calls.append({"url": req.full_url, "body": json.loads(req.data), "timeout": timeout})
        if fail:
            # Not an OSError: llama-swap cutting the body short on a swap.
            raise http.client.IncompleteRead(b"RIFF")
        if calls[-1]["body"]["response_format"] == "pcm":
            return _FakeResp(_QWEN_PCM)
        return _FakeResp(_qwen_wav_bytes())

    monkeypatch.setattr(mod, "QWEN_TTS_URL", "http://gufo-tts:8080")
    monkeypatch.setattr(mod.urllib.request, "urlopen", urlopen)
    mod._qwen_probe.update(at=0.0, up=False)
    return calls


def test_qwen_voices_are_listed_only_while_the_service_answers(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert not any(v.startswith("qwen3-") for v in kokoro_server.tts_voices())
    _fake_gufo_tts(kokoro_server, monkeypatch, up=False)
    assert kokoro_server.qwen_voices() == []
    _fake_gufo_tts(kokoro_server, monkeypatch, up=True)
    voices = kokoro_server.tts_voices()
    assert voices[0] == "kokoro-af_heart", "Kokoro stays first, so the default never moves"
    # The NPU is no longer offered (it needs the IOMMU on, which slows the chat model).
    assert "qwen3-ryan" in voices and not any(v.startswith("qwen3-npu-") for v in voices)
    assert len([v for v in voices if v.startswith("qwen3-")]) == 9


@pytest.mark.parametrize(
    ("voice", "model", "speaker"),
    [("qwen3-ryan", "qwen3-tts", "ryan"), ("qwen3-npu-ono_anna", "qwen3-tts", "ono_anna")],
)
def test_a_qwen_voice_renders_through_gufo_tts_with_the_cleaned_text(
    kokoro_server: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    voice: str,
    model: str,
    speaker: str,
) -> None:
    calls = _fake_gufo_tts(kokoro_server, monkeypatch)
    wav = kokoro_server.tts_wav("It is 94 °F in Cocoa, FL.", voice, lead_ms=0, trail_ms=0)
    assert wav is not None and _wav_frames(wav) == 2400
    (call,) = calls
    assert call["url"] == f"http://gufo-tts:8080/upstream/{model}/v1/audio/speech"
    assert call["body"]["model"] == model and call["body"]["voice"] == speaker
    assert call["body"]["response_format"] == "wav"
    assert "Florida" in call["body"]["input"] and "°" not in call["body"]["input"]
    assert _FakeKokoro.last_create == {}, "Kokoro never ran"
    assert f"engine={model}" in kokoro_server._timing_header()


def test_a_failed_qwen_render_speaks_with_kokoro_instead(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _fake_gufo_tts(kokoro_server, monkeypatch, fail=True)
    wav = kokoro_server.tts_wav("Hello there.", "qwen3-aiden")
    assert wav is not None and len(calls) == 1
    assert _FakeKokoro.last_create["voice"] == "af_heart"
    header = kokoro_server._timing_header()
    assert "engine=kokoro" in header and "fallback=qwen3-aiden" in header


def test_a_streamed_qwen_voice_answers_gufos_pcm_as_it_comes(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _fake_gufo_tts(kokoro_server, monkeypatch)
    out = kokoro_server.tts_render("Hello there.", "qwen3-ryan", stream=True)
    assert not isinstance(out, bytes) and out is not None
    (call,) = calls  # the request is open before the first frame is handed back
    assert call["body"]["response_format"] == "pcm" and call["body"]["voice"] == "ryan"
    assert b"".join(out) == _QWEN_PCM
    header = kokoro_server._timing_header()
    assert "stream=1" in header and "first_ms=" in header and "audio_s=0.1" in header
    assert _FakeKokoro.last_create == {}, "Kokoro never ran"


def test_a_stream_never_read_still_frees_the_gufo_request(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A listener gone before the first write: close() alone must end Gufo's render."""
    _fake_gufo_tts(kokoro_server, monkeypatch)
    out = kokoro_server.tts_render("Hello there.", "qwen3-ryan", stream=True)
    resp = out._resp
    out.close()
    assert resp.closed
    out.close()  # twice is harmless


def test_an_effect_or_a_kokoro_voice_never_streams(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _fake_gufo_tts(kokoro_server, monkeypatch)
    # Pitch needs the whole clip, so the render is one WAV as before.
    out = kokoro_server.tts_render("Hi.", "qwen3-ryan", pitch=2.0, stream=True)
    assert isinstance(out, bytes) and calls[-1]["body"]["response_format"] == "wav"
    assert isinstance(kokoro_server.tts_render("Hi.", "kokoro-af_heart", stream=True), bytes)


def test_a_streamed_qwen_voice_that_cannot_start_speaks_with_kokoro(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _fake_gufo_tts(kokoro_server, monkeypatch, fail=True)
    out = kokoro_server.tts_render("Hello there.", "qwen3-aiden", stream=True)
    assert isinstance(out, bytes) and len(calls) == 1, "one Qwen3 try, then Kokoro"
    assert _FakeKokoro.last_create["voice"] == "af_heart"
    assert "fallback=qwen3-aiden" in kokoro_server._timing_header()


def test_a_streamed_clone_sends_its_recording_and_answers_pcm(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _fake_gufo_tts(kokoro_server, monkeypatch)
    req = kokoro_server.parse_clone_request(_clone_body(stream=True))
    assert req["stream"] is True
    out = kokoro_server.clone_wav(**req)
    assert not isinstance(out, bytes) and out is not None and b"".join(out) == _QWEN_PCM
    body = calls[-1]["body"]
    assert body["response_format"] == "pcm" and "voice" not in body
    assert body["reference_text"] == "The morning was quiet."
    assert kokoro_server.parse_clone_request(_clone_body())["stream"] is False


def test_the_tts_route_streams_a_chunked_wav_with_its_padding(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    from http.server import ThreadingHTTPServer
    from threading import Thread
    from urllib.request import urlopen

    # Bound before the stand-in gufo-tts replaces urllib's urlopen: this request is a real one.
    real_urlopen = urlopen
    _fake_gufo_tts(kokoro_server, monkeypatch)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), kokoro_server.Handler)
    Thread(target=httpd.serve_forever, daemon=True).start()
    query = "voice=qwen3-ryan&text=Hi&lead=10&trail=20&stream=1"
    try:
        with real_urlopen(f"http://127.0.0.1:{httpd.server_address[1]}/tts?{query}") as resp:
            assert resp.headers["Transfer-Encoding"] == "chunked"
            assert "stream=1" in resp.headers["X-TTS-Timing"]
            body = resp.read()
    finally:
        httpd.shutdown()
    assert body[:44] == kokoro_server.stream_wav_header(24000)
    lead, trail = b"\x00\x00" * 240, b"\x00\x00" * 480
    assert body[44:] == lead + _QWEN_PCM + trail


def test_an_unknown_qwen_speaker_never_reaches_the_service(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _fake_gufo_tts(kokoro_server, monkeypatch)
    assert kokoro_server.tts_wav("Hello.", "qwen3-nobody") is not None
    assert calls == [] and _FakeKokoro.last_create["voice"] == "af_heart"


def test_health_reports_whether_qwen_tts_answers(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_gufo_tts(kokoro_server, monkeypatch, up=True)
    assert kokoro_server.tts_health()["qwen_tts"] == {"configured": True, "reachable": True}


def _clone_body(**over: object) -> bytes:
    body: dict[str, object] = {
        "text": "Your two o'clock moved to three.",
        "reference_audio": "UklGRg==",
        "reference_text": "The morning was quiet.",
    }
    body.update(over)
    return json.dumps(body).encode()


@pytest.mark.parametrize(("npu", "model"), [(False, "qwen3-tts-base"), (True, "qwen3-tts-base")])
def test_a_cloned_voice_renders_on_base_with_its_recording_and_no_speaker(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch, npu: bool, model: str
) -> None:
    calls = _fake_gufo_tts(kokoro_server, monkeypatch)
    req = kokoro_server.parse_clone_request(_clone_body(npu=npu, lead=0, trail=0))
    wav = kokoro_server.clone_wav(**req)
    assert wav is not None and _wav_frames(wav) == 2400
    (call,) = calls
    assert call["url"] == f"http://gufo-tts:8080/upstream/{model}/v1/audio/speech"
    body = call["body"]
    assert body["model"] == model and "voice" not in body
    assert body["reference_audio"] == "UklGRg=="
    assert body["reference_text"] == "The morning was quiet."
    assert _FakeKokoro.last_create == {}, "Kokoro never ran"


def test_a_failed_clone_speaks_with_kokoro_instead(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _fake_gufo_tts(kokoro_server, monkeypatch, fail=True)
    wav = kokoro_server.clone_wav(**kokoro_server.parse_clone_request(_clone_body()))
    assert wav is not None and len(calls) == 1
    assert _FakeKokoro.last_create["voice"] == "af_heart"
    header = kokoro_server._timing_header()
    assert "engine=kokoro" in header and "fallback=qwen3-tts-base" in header


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"[]",
        _clone_body(text="   "),
        _clone_body(reference_text=""),
        _clone_body(reference_audio=""),
        _clone_body(reference_audio=7),
        _clone_body(reference_audio="A" * (2 * 1024 * 1024 + 1)),
    ],
)
def test_a_bad_clone_request_is_refused(server: types.ModuleType, body: bytes) -> None:
    assert server.parse_clone_request(body) is None


def test_clone_request_numbers_are_clamped_and_typed(server: types.ModuleType) -> None:
    req = server.parse_clone_request(
        _clone_body(lead=99999, trail=-5, pitch=True, chorus=1, robot=True, npu="yes")
    )
    assert req is not None
    assert req["lead_ms"] == 2000 and req["trail_ms"] == 0
    assert req["pitch"] is None and req["chorus"] is None and req["robot"] is True
    assert req["npu"] is False


# --- Cutout: BiRefNet-lite for painted puppets --------------------------------------------


@pytest.fixture
def matte_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """A server with a baked model file and a cutout script that inverts the red channel, so
    the bytes that come back are checkably the picture's own, run as the real process is."""
    mod = _load_server()
    model = tmp_path / "birefnet" / "model.onnx"
    model.parent.mkdir()
    model.write_bytes(b"onnx")
    script = tmp_path / "matte_run.py"
    script.write_text(
        "import sys\n"
        "assert sys.argv[1].endswith('model.onnx') and sys.argv[2] == '4'\n"
        "rgb = sys.stdin.buffer.read()\n"
        "sys.stdout.buffer.write(bytes(255 - b for b in rgb[::3]))\n"
    )
    monkeypatch.setattr(mod, "BIREFNET", model)
    monkeypatch.setattr(mod, "MATTE_SCRIPT", script)
    monkeypatch.setattr(mod, "MATTE_SIDE", 4)
    return mod


def test_a_face_is_cut_out_in_its_own_process(matte_server: types.ModuleType) -> None:
    assert matte_server.matte(bytes([10, 0, 0] * 16)) == bytes([245] * 16)
    assert matte_server.tts_health()["matte_available"] is True
    # The wrong size is refused before any process starts.
    assert matte_server.matte(bytes(47)) is None


def test_no_cutout_without_the_model_or_when_the_process_fails(
    matte_server: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "broken.py"
    script.write_text("import sys\nsys.stderr.write('bad graph')\nsys.exit(1)\n")
    monkeypatch.setattr(matte_server, "MATTE_SCRIPT", script)
    assert matte_server.matte(bytes(48)) is None
    # A process that answers the wrong size is no cutout either.
    script.write_text("import sys\nsys.stdout.buffer.write(b'short')\n")
    assert matte_server.matte(bytes(48)) is None

    def hung(_rgb: bytes) -> bytes:
        raise subprocess.TimeoutExpired("matte_run.py", 60)

    monkeypatch.setattr(matte_server, "_matte_run", hung)
    assert matte_server.matte(bytes(48)) is None
    # The lock is let go after a failure, so the next face still runs.
    monkeypatch.setattr(matte_server, "_matte_run", lambda rgb: bytes(16))
    assert matte_server.matte(bytes(48)) == bytes(16)
    monkeypatch.setattr(matte_server, "BIREFNET", tmp_path / "gone.onnx")
    assert matte_server.matte(bytes(48)) is None
    assert matte_server.tts_health()["matte_available"] is False


def test_a_busy_cutout_is_refused_not_queued(
    matte_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(matte_server, "MATTE_LOCK_WAIT_S", 0.01)
    with matte_server._matte_lock:
        assert matte_server.matte(bytes(48)) is None


def test_the_matte_route_answers_coverage_or_an_error(
    matte_server: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from http.server import ThreadingHTTPServer
    from threading import Thread
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), matte_server.Handler)
    Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}/matte"
    try:
        with urlopen(Request(url, data=bytes([0, 9, 9] * 16), method="POST")) as resp:
            assert resp.read() == bytes([255] * 16)
        with pytest.raises(HTTPError) as err:
            urlopen(Request(url, data=bytes(47), method="POST"))
        assert err.value.code == 400
        monkeypatch.setattr(matte_server, "BIREFNET", tmp_path / "gone.onnx")
        with pytest.raises(HTTPError) as err:
            urlopen(Request(url, data=bytes(48), method="POST"))
        assert err.value.code == 503
    finally:
        httpd.shutdown()


def test_the_cutout_script_sits_beside_the_server(server: types.ModuleType) -> None:
    """The container bind-mounts the folder, so the script the server runs ships with it."""
    assert server.MATTE_SCRIPT.name == "matte_run.py" and server.MATTE_SCRIPT.is_file()


def test_dockerfile_bakes_the_pinned_cutout_model(server: types.ModuleType) -> None:
    """The model reaches /matte only if the image bakes it where the server reads it, from one
    pinned revision checked by hash."""
    dockerfile = _DOCKERFILE.read_text()
    assert "onnx-community/BiRefNet_lite-ONNX/resolve/{rev}/onnx/model.onnx" in dockerfile
    assert 'd = Path("/opt/birefnet")' in dockerfile and 'd / "model.onnx"' in dockerfile
    assert str(server.BIREFNET) == "/opt/birefnet/model.onnx"
    assert "digest.hexdigest() != sha" in dockerfile


def test_a_design_is_rendered_on_voicedesign_from_its_description_as_a_pcm16_wav(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _fake_gufo_tts(kokoro_server, monkeypatch)
    req = kokoro_server.parse_design_request(
        json.dumps({"description": " an old man ", "text": "Hello there."}).encode()
    )
    assert req == ("an old man", "Hello there.")
    wav = kokoro_server.design_wav(*req)
    assert wav is not None
    with wave.open(io.BytesIO(wav), "rb") as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, 24000)
        assert w.getnframes() == len(_QWEN_PCM) // 2, "no padding: the clone is saved from it"
    (call,) = calls
    assert call["url"] == "http://gufo-tts:8080/upstream/qwen3-tts-design/v1/audio/speech"
    assert call["body"]["instructions"] == "an old man" and "voice" not in call["body"]
    assert _FakeKokoro.last_create == {}, "a design never falls back to another voice"


def test_a_failed_design_is_none_not_kokoro(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_gufo_tts(kokoro_server, monkeypatch, fail=True)
    assert kokoro_server.design_wav("an old man", "Hello there.") is None
    assert _FakeKokoro.last_create == {}


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"[]",
        json.dumps({"description": "  ", "text": "Hi."}).encode(),
        json.dumps({"description": "x", "text": ""}).encode(),
        json.dumps({"description": "x" * 501, "text": "Hi."}).encode(),
        json.dumps({"description": 7, "text": "Hi."}).encode(),
    ],
)
def test_a_bad_design_request_is_refused(server: types.ModuleType, body: bytes) -> None:
    assert server.parse_design_request(body) is None


def test_the_design_route_answers_a_wav_or_says_it_cannot(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    from http.server import ThreadingHTTPServer
    from threading import Thread
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen

    real_urlopen = urlopen
    _fake_gufo_tts(kokoro_server, monkeypatch)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), kokoro_server.Handler)
    Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}/tts/design"
    good = json.dumps({"description": "an old man", "text": "Hello there."}).encode()
    try:
        with real_urlopen(Request(url, data=good, method="POST")) as resp:
            assert resp.headers["Content-Type"] == "audio/wav" and resp.read()[:4] == b"RIFF"
        with pytest.raises(HTTPError) as err:
            real_urlopen(Request(url, data=b"[]", method="POST"))
        assert err.value.code == 400
        _fake_gufo_tts(kokoro_server, monkeypatch, fail=True)
        with pytest.raises(HTTPError) as err:
            real_urlopen(Request(url, data=good, method="POST"))
        assert err.value.code == 503
    finally:
        httpd.shutdown()


def test_a_design_that_runs_past_a_clones_length_is_cut_off(
    kokoro_server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Greedy decoding can fail to stop; the request is dropped rather than read to the end.
    _fake_gufo_tts(kokoro_server, monkeypatch)
    monkeypatch.setattr(kokoro_server, "DESIGN_MAX_PCM", len(_QWEN_PCM) - 2)
    assert kokoro_server.design_wav("an old man", "Hello there.") is None
