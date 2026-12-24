"""Voiceprints in the `tts-stt` speech service (deploy/tts-stt/voiceprint.py) and its /voiceprint
route on tts_server.py (docs/plans/VOICE_ID_PLAN.md).

The CAM++ graph lives only in the tts-stt image, so the model is faked; what is pinned here is
that the features fed to it are the ones it was trained on (torchaudio's Kaldi fbank, checked
cell by cell against values that function produced), that the print comes back unit length,
and the route's answers.
"""

import importlib.util
import io
import json
import sys
import types
import wave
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


@pytest.fixture
def vp() -> types.ModuleType:
    return _load("voiceprint")


def _chirp() -> np.ndarray:
    t = np.arange(16000) / 16000
    noise = 0.05 * np.random.default_rng(7).standard_normal(16000)
    return (0.3 * np.sin(2 * np.pi * (200 * t + 1500 * t * t)) + noise).astype(np.float32)


def test_the_features_are_kaldis_as_cam_plus_plus_was_trained_on(vp: types.ModuleType) -> None:
    """torchaudio.compliance.kaldi.fbank(x, num_mel_bins=80, sample_frequency=16000,
    dither=0.0), less each bin's mean (3D-Speaker's FBank), on this one-second chirp gave these
    cells; the hand-rolled numpy must agree, or every print drifts from the model's training."""
    feats = vp.fbank(_chirp())
    assert feats.shape == (98, 80)
    golden = {
        (0, 0): 0.5824,
        (10, 5): -0.4209,
        (50, 40): 3.418,
        (97, 79): -0.1391,
        (30, 20): -0.7897,
        (70, 60): -0.4381,
    }
    for (i, j), want in golden.items():
        assert feats[i, j] == pytest.approx(want, abs=2e-3), (i, j)
    assert np.abs(feats.mean(axis=0)).max() < 1e-4


class _Session:
    def __init__(self, out: np.ndarray) -> None:
        self.out = out
        self.fed: list[np.ndarray] = []

    def get_inputs(self) -> list[Any]:
        return [types.SimpleNamespace(name="x")]

    def run(self, _names: object, feeds: dict[str, np.ndarray]) -> list[np.ndarray]:
        self.fed.append(feeds["x"])
        return [self.out[None]]


@pytest.fixture
def baked(vp: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Session:
    (tmp_path / vp.CAMPP_MODEL).write_bytes(b"onnx")
    monkeypatch.setattr(vp, "CAMPP_DIR", tmp_path)
    session = _Session(np.arange(512, dtype=np.float32) - 100.0)
    vp._holder[:] = [session]
    return session


def test_a_print_is_unit_length_and_read_from_the_clip(
    vp: types.ModuleType, baked: _Session
) -> None:
    got = vp.voiceprint(list(_chirp()) * 2)
    assert got is not None and len(got) == 512
    assert sum(x * x for x in got) == pytest.approx(1.0, abs=1e-4)
    (fed,) = baked.fed
    assert fed.shape == (1, 198, 80) and fed.dtype == np.float32


def test_a_long_clip_is_read_only_so_far_and_a_short_one_not_at_all(
    vp: types.ModuleType, baked: _Session
) -> None:
    assert vp.voiceprint([0.1] * int(vp.MIN_S * vp.RATE - 1)) is None
    assert baked.fed == []
    vp.voiceprint([0.1] * int((vp.MAX_S + 5) * vp.RATE))
    assert baked.fed[0].shape[1] == 1 + (int(vp.MAX_S * vp.RATE) - 400) // 160


def test_a_model_answering_nothing_usable_is_no_print(
    vp: types.ModuleType, baked: _Session
) -> None:
    baked.out = np.zeros(512, dtype=np.float32)
    assert vp.voiceprint(list(_chirp())) is None
    baked.out = np.ones(3, dtype=np.float32)
    assert vp.voiceprint(list(_chirp())) is None


def test_no_model_baked_is_no_print_and_a_bad_one_is_not_retried(
    vp: types.ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(vp, "CAMPP_DIR", tmp_path / "absent")
    assert not vp.available() and vp.voiceprint(list(_chirp())) is None
    vp._holder.clear()
    (tmp_path / vp.CAMPP_MODEL).write_bytes(b"not onnx")
    monkeypatch.setattr(vp, "CAMPP_DIR", tmp_path)
    loads: list[str] = []

    class _Ort(types.ModuleType):
        class SessionOptions:
            intra_op_num_threads = 0

        @staticmethod
        def InferenceSession(path: str, opts: object, providers: list[str]) -> object:  # noqa: N802
            loads.append(path)
            raise RuntimeError("bad graph")

    monkeypatch.setitem(sys.modules, "onnxruntime", _Ort("onnxruntime"))
    assert vp.voiceprint(list(_chirp())) is None
    assert vp.voiceprint(list(_chirp())) is None
    assert len(loads) == 1 and not vp.ready()
    assert "voiceprint model failed to load" in capsys.readouterr().err


def test_dockerfile_bakes_the_pinned_voiceprint_model(vp: types.ModuleType) -> None:
    dockerfile = _DOCKERFILE.read_text()
    assert "csukuangfj/speaker-embedding-models/resolve/{rev}/{src}" in dockerfile
    assert f'(d / "{vp.CAMPP_MODEL}")' in dockerfile
    assert 'Path("/opt/campp")' in dockerfile and str(vp.CAMPP_DIR) == "/opt/campp"
    assert "hashlib.sha256(data).hexdigest() != sha" in dockerfile


# --- the /voiceprint route -----------------------------------------------------------------


def _pcm_wav(samples: list[int], rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(np.asarray(samples, dtype="<i2").tobytes())
    return buf.getvalue()


@pytest.fixture
def route(monkeypatch: pytest.MonkeyPatch) -> Any:
    from http.server import ThreadingHTTPServer
    from threading import Thread

    # tts_server imports Kokoro and misaki only when a voice renders; nothing here renders.
    monkeypatch.syspath_prepend(str(_DIR))
    server = _load("tts_server")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    Thread(target=httpd.serve_forever, daemon=True).start()
    yield server, f"http://127.0.0.1:{httpd.server_address[1]}/voiceprint"
    httpd.shutdown()


def _post(url: str, body: bytes) -> tuple[int, bytes]:
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen

    try:
        with urlopen(Request(url, data=body, method="POST")) as resp:
            return resp.status, resp.read()
    except HTTPError as err:
        return err.code, err.read()


def test_the_route_answers_a_print_or_says_why_not(
    route: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, url = route
    mod = server.voiceprint
    monkeypatch.setattr(mod, "CAMPP_DIR", tmp_path)
    assert _post(url, _pcm_wav([1000] * 32000))[0] == 503
    assert server.tts_health()["voiceprint_available"] is False
    (tmp_path / mod.CAMPP_MODEL).write_bytes(b"onnx")
    mod._holder[:] = [_Session(np.ones(512, dtype=np.float32))]
    assert server.tts_health()["voiceprint_available"] is True

    status, body = _post(url, _pcm_wav((np.sin(np.arange(32000) / 9) * 8000).astype(int).tolist()))
    assert status == 200
    got = json.loads(body)
    assert got["seconds"] == 2.0 and len(got["voiceprint"]) == 512
    assert got["voiceprint"][0] == pytest.approx(512**-0.5, abs=1e-4)
    # Under a second, or not a WAV it can read: nothing to know a voice by.
    assert _post(url, _pcm_wav([1000] * 8000))[0] == 422
    assert _post(url, b"RIFF not a wav")[0] == 422
    assert _post(url, b"")[0] == 400
    monkeypatch.setattr(server, "TAG_MAX_BYTES", 10)
    assert _post(url, _pcm_wav([1000] * 100))[0] == 413


# --- who spoke when (docs/plans/VOICE_ID_PLAN.md "Voices taking turns") ---------------------


def _axis(i: int) -> np.ndarray:
    v = np.zeros(512, dtype=np.float32)
    v[i] = 1.0
    return v


class _ByPitch(_Session):
    """A model that tells two voices apart by pitch. The features it is fed are swapped (by
    `_pitched`) for the clip's zero-crossing rate, as Kaldi's mean-normalised fbank of a steady
    tone is all but flat."""

    def __init__(self) -> None:
        super().__init__(np.zeros(512, dtype=np.float32))

    def run(self, _names: object, feeds: dict[str, np.ndarray]) -> list[np.ndarray]:
        self.fed.append(feeds["x"])
        high = float(feeds["x"][0].mean()) > 0.2
        return [_axis(1 if high else 0)[None]]


def _pitched(vp: types.ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    def zcr(clip: np.ndarray) -> np.ndarray:
        rate = float(np.mean(np.abs(np.diff(np.sign(clip))) > 0))
        return np.full((max(1, len(clip) // 160), 80), rate, dtype=np.float32)

    monkeypatch.setattr(vp, "fbank", zcr)
    vp._holder[:] = [_ByPitch()]


def _talk(*parts: tuple[float, float]) -> list[float]:
    """Seconds of tone at each pitch, one after the other with a breath between, as two people
    taking turns."""
    out: list[np.ndarray] = []
    rng = np.random.default_rng(3)
    for n, (hz, secs) in enumerate(parts):
        t = np.arange(int(secs * 16000)) / 16000
        tone = 0.3 * np.sin(2 * np.pi * hz * t)
        if n:
            tone[:3200] = 0.0
        out.append(tone + 0.01 * rng.standard_normal(len(t)))
    return list(np.concatenate(out).astype(np.float32))


def test_a_change_is_where_the_windows_either_side_disagree(vp: types.ModuleType) -> None:
    hop, window = 8000, 24000
    prints = np.array([_axis(0)] * 6 + [_axis(1)] * 6)
    # Window i covers [i, i + 3) hops; the one ending at hop 6 and the one starting there differ.
    assert vp.changes(prints, hop=hop, window=window) == [6 * hop]
    assert vp.changes(np.array([_axis(0)] * 12), hop=hop, window=window) == []
    assert vp.changes(np.array([_axis(0)] * 2), hop=hop, window=window) == []


def test_stretches_that_agree_are_one_voice(vp: types.ModuleType) -> None:
    a, b = _axis(0), _axis(1)
    assert vp.group([a, b, a, None, b]) == [0, 1, 0, 0, 1]
    # A stretch too short to print, first: it goes with the voice that follows it.
    assert vp.group([None, b, a]) == [0, 0, 1]
    # Two stretches of one voice close enough on their own: one voice, numbered in order.
    near = vp._unit(a + 0.6 * b)
    assert vp.group([b, a, near]) == [0, 1, 1]


def test_a_long_clip_is_split_where_the_voice_changes(
    vp: types.ModuleType, baked: _Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    _pitched(vp, monkeypatch)
    got = vp.turns(_talk((200, 4.0), (3000, 3.0), (200, 3.0)))
    assert got is not None
    assert [t["voice"] for t in got["turns"]] == [0, 1, 0]
    starts = [t["start"] for t in got["turns"]]
    assert starts[0] == 0.0 and abs(starts[1] - 4.0) <= 0.5 and abs(starts[2] - 7.0) <= 0.5
    assert got["turns"][-1]["end"] == 10.0
    assert len(got["voices"]) == 2
    assert got["voices"][0][0] == pytest.approx(1.0) and got["voices"][1][1] == pytest.approx(1.0)


def test_a_short_clip_is_one_voice_and_a_crowd_is_read_as_one(
    vp: types.ModuleType, baked: _Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    got = vp.turns(list(_chirp()) * 3)
    assert got is not None and got["turns"] == [{"start": 0.0, "end": 3.0, "voice": 0}]
    assert len(got["voices"]) == 1
    assert vp.turns([0.1] * 8000) is None
    # A stretch print the model botches (not finite) is left out, never a voice of its own.
    assert vp._checked(np.full(512, np.nan, dtype=np.float32)) is None
    assert vp._checked(np.zeros(512, dtype=np.float32)) is None
    assert vp._checked(np.ones(3, dtype=np.float32)) is None
    assert float(np.linalg.norm(vp._checked(np.ones(512, dtype=np.float32)))) == pytest.approx(1.0)
    monkeypatch.setattr(vp, "MAX_VOICES", 1)
    _pitched(vp, monkeypatch)
    crowd = vp.turns(_talk((200, 4.0), (3000, 3.0), (200, 3.0)))
    assert crowd is not None and {t["voice"] for t in crowd["turns"]} == {0}
    assert len(crowd["voices"]) == 1


def test_the_turns_route_answers_each_voice_with_its_kind(
    route: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, url = route
    url = url.replace("/voiceprint", "/voiceturns")
    mod = server.voiceprint
    monkeypatch.setattr(mod, "CAMPP_DIR", tmp_path)
    assert _post(url, _pcm_wav([1000] * 32000))[0] == 503
    (tmp_path / mod.CAMPP_MODEL).write_bytes(b"onnx")
    _pitched(mod, monkeypatch)
    labels = ["Speech", "Male speech", "Female speech", "Child speech"]

    class _Tagger:
        def get_inputs(self) -> list[Any]:
            return [types.SimpleNamespace(name="x")]

        def run(self, _n: object, feeds: dict[str, np.ndarray]) -> list[np.ndarray]:
            x = feeds["x"][0]
            # The low voice sounds like a man, the high one like a child.
            high = float(np.abs(np.diff(x)).mean()) > 0.05
            return [np.array([[0.9, 0.0 if high else 0.4, 0.1, 0.5 if high else 0.0]])]

    monkeypatch.setattr(server, "_load_tagger", lambda: (_Tagger(), labels))
    pcm = (np.asarray(_talk((200, 4.0), (3000, 3.0), (200, 3.0))) * 32767).astype(int).tolist()
    status, body = _post(url, _pcm_wav(pcm))
    assert status == 200
    got = json.loads(body)
    assert [v["kind"] for v in got["voices"]] == ["a man", "a child"]
    assert [t["voice"] for t in got["turns"]] == [0, 1, 0] and got["seconds"] == 10.0
    monkeypatch.setattr(server, "_load_tagger", lambda: None)
    assert [v["kind"] for v in json.loads(_post(url, _pcm_wav(pcm))[1])["voices"]] == ["", ""]
    assert _post(url, _pcm_wav([1000] * 8000))[0] == 422
    assert _post(url, b"")[0] == 400
