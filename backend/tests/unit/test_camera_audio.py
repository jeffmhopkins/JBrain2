"""The camera audio seam (DOOR_TALK_PLAN.md §2) against a fake go2rtc and a fake microphone:
each camera's stream put once and again after go2rtc forgets it, a saying parked on the shelf
behind a one-time path with camaudio.token as its URL credentials, held for its length and
dropped after, the API's Basic auth and its refusals that never echo a source (which carries
the camera's password), and the timed grants that say which chat holds a camera."""

import asyncio
import base64
import math
from collections.abc import AsyncIterator

import httpx
import numpy as np
import pytest

from jbrain.audio.pcm import wav_bytes
from jbrain.cameras import audio as A
from jbrain.cameras.config import CameraConfig
from jbrain.cameras.talk_grants import CAMERA_TALK_KEY, CHAT_GRANT_S, TalkGrants
from jbrain.cameras.thingino import rtsp_url
from jbrain.db.session import SessionContext
from tests.unit.fakes import FakeSettingsStore

CAM = CameraConfig(
    id="a1b2c3d4e5f6", name="Porch", host="192.168.1.40", user="root", password="p@ss:w/rd"
)
CTX = SessionContext(principal_id="owner", principal_kind="owner")
TOKEN = "f" * 64


class FakeGo2rtc:
    def __init__(self) -> None:
        self.streams: dict[str, str] = {}
        self.puts = 0
        self.played: list[tuple[str, str]] = []
        self.forgot = False

    async def put_stream(self, name: str, src: str) -> None:
        self.streams[name] = src
        self.puts += 1
        self.forgot = False

    async def play(self, name: str, src: str) -> None:
        if self.forgot or name not in self.streams:
            raise A.CameraAudioError("no such stream")
        self.played.append((name, src))

    async def stream_names(self) -> set[str]:
        return set() if self.forgot else set(self.streams)


class FakeMic:
    def __init__(self, fail_first: int = 0, said: bytes = b"") -> None:
        self.reads: list[tuple[str, float]] = []
        self.fail_first = fail_first
        # What `stream` plays, in the 100 ms chunks ffmpeg hands over.
        self.said = said
        self.closed = False
        self.streamed = 0

    async def stream(self, url: str, seconds: float) -> AsyncIterator[bytes]:
        self.reads.append((url, seconds))
        try:
            for at in range(0, len(self.said), A.STREAM_CHUNK):
                self.streamed += 1
                yield self.said[at : at + A.STREAM_CHUNK]
        finally:
            self.closed = True

    async def read(self, url: str, seconds: float) -> bytes:
        self.reads.append((url, seconds))
        if self.fail_first:
            self.fail_first -= 1
            raise A.CameraAudioError("connection refused")
        return b"\x01\x00" * int(seconds * 16000)


def _rig(mic: FakeMic | None = None) -> tuple[A.CameraAudio, FakeGo2rtc, list[float]]:
    slept: list[float] = []

    async def sleep(s: float) -> None:
        slept.append(s)

    go = FakeGo2rtc()
    audio = A.CameraAudio(
        go,
        A.ClipShelf(),
        clip_base="http://api:8000/internal/camaudio/clip/",
        rtsp_base="rtsp://camaudio:8554/",
        token=lambda: TOKEN,
        pcm=mic or FakeMic(),
        sleep=sleep,
    )
    return audio, go, slept


def test_the_rtsp_url_quotes_the_credentials() -> None:
    assert rtsp_url("192.168.1.40", "root", "p@ss:w/rd") == (
        "rtsp://root:p%40ss%3Aw%2Frd@192.168.1.40:554/ch0"
    )
    assert rtsp_url("fd00::5", "u", "p") == "rtsp://u:p@[fd00::5]:554/ch0"


async def test_listening_puts_the_stream_once_and_reads_its_audio() -> None:
    mic = FakeMic()
    audio, go, _ = _rig(mic)
    pcm = await audio.listen(CAM, 2)
    await audio.listen(CAM, 999)
    assert go.streams == {"cam_a1b2c3d4e5f6": rtsp_url(CAM.host, CAM.user, CAM.password)}
    assert mic.reads[0] == (f"rtsp://jbrain:{TOKEN}@camaudio:8554/cam_a1b2c3d4e5f6?audio", 2)
    assert mic.reads[1][1] == A.MAX_LISTEN_S
    assert len(pcm) == 2 * 2 * 16000


async def test_a_failed_listen_puts_the_stream_again_once() -> None:
    audio, go, _ = _rig(FakeMic(fail_first=1))
    await audio.listen(CAM, 1)
    with pytest.raises(A.CameraAudioError):
        await _rig(FakeMic(fail_first=2))[0].listen(CAM, 1)
    assert "cam_a1b2c3d4e5f6" in go.streams


async def test_a_saying_is_parked_played_held_and_dropped() -> None:
    audio, go, slept = _rig()
    wav = wav_bytes(b"\x00\x00" * 16000)
    seen: list[bytes | None] = []
    real_play = go.play

    async def play(name: str, src: str) -> None:
        clip = src.split("/clip/", 1)[1].split(".wav", 1)[0]
        seen.append(audio.shelf.get(clip))
        await real_play(name, src)

    go.play = play  # type: ignore[method-assign]
    said = await audio.say(CAM, wav)
    assert said.seconds == pytest.approx(1.0)
    name, src = go.played[0]
    assert name == "cam_a1b2c3d4e5f6"
    assert src.startswith(f"ffmpeg:http://jbrain:{TOKEN}@api:8000/internal/camaudio/clip/")
    assert src.endswith(".wav#audio=pcmu#input=file")
    assert seen == [wav]
    assert slept == [pytest.approx(1.0 + A.PLAY_TAIL_S)]
    token = src.split("/clip/", 1)[1].split(".wav", 1)[0]
    assert audio.shelf.get(token) is None


async def test_a_forgotten_stream_is_put_again_before_playing() -> None:
    audio, go, _ = _rig()
    await audio.listen(CAM, 1)
    go.forgot = True
    await audio.say(CAM, wav_bytes(b"\x00\x00" * 160))
    assert len(go.played) == 1


async def test_two_sayings_on_one_camera_never_overlap() -> None:
    audio, go, _ = _rig()
    order: list[str] = []
    gate = asyncio.Event()

    async def sleep(s: float) -> None:
        order.append("hold")
        await gate.wait()

    audio._sleep = sleep  # noqa: SLF001 — the hold is what this test is about
    wav = wav_bytes(b"\x00\x00" * 160)
    first = asyncio.create_task(audio.say(CAM, wav))
    second = asyncio.create_task(audio.say(CAM, wav))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert len(go.played) == 1
    gate.set()
    await asyncio.gather(first, second)
    assert len(go.played) == 2


async def test_a_clip_that_is_not_a_wav_or_too_long_is_refused() -> None:
    audio, _, _ = _rig()
    with pytest.raises(A.CameraAudioError, match="not a WAV"):
        await audio.say(CAM, b"mp3")
    with pytest.raises(A.CameraAudioError, match="too long"):
        await audio.say(CAM, b"\x00" * (A.MAX_CLIP_BYTES + 1))


def test_the_shelf_sweeps_clips_nobody_fetched() -> None:
    now = [0.0]
    shelf = A.ClipShelf(clock=lambda: now[0])
    token = shelf.put(b"wav")
    assert len(token) >= 40 and shelf.get(token) == b"wav"
    now[0] = A.CLIP_TTL_S + 1
    assert shelf.get(token) is None


async def test_sync_puts_every_camera_and_survives_a_failure() -> None:
    audio, go, _ = _rig()
    other = CameraConfig(
        id="0000000000aa", name="Yard", host="192.168.1.41", user="u", password="p"
    )

    async def put(name: str, src: str) -> None:
        if name == "cam_0000000000aa":
            raise A.CameraAudioError("refused")
        go.streams[name] = src

    go.put_stream = put  # type: ignore[method-assign]
    await audio.sync([other, CAM])
    assert list(go.streams) == ["cam_a1b2c3d4e5f6"]


async def test_sync_leaves_a_live_stream_alone() -> None:
    # A PUT replaces the stream, cutting off its readers: only a missing one is put again.
    audio, go, _ = _rig()
    await audio.sync([CAM])
    await audio.sync([CAM])
    assert go.puts == 1
    go.forgot = True
    await audio.sync([CAM])
    assert go.puts == 2


async def test_a_camera_whose_host_is_not_a_bare_address_is_refused() -> None:
    audio, go, _ = _rig()
    odd = CameraConfig(id="0000000000bb", name="X", host="fe80::1%a#raw=-i x", user="u",
                       password="p")  # fmt: skip
    with pytest.raises(A.CameraAudioError, match="bare address"):
        await audio.listen(odd, 1)
    assert go.streams == {}
    with pytest.raises(ValueError):
        rtsp_url("fe80::1%eth0", "u", "p")


async def test_a_failed_ffmpeg_never_logs_the_url_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    logged: list[dict[str, object]] = []

    class Proc:
        returncode = 1

        async def communicate(self) -> tuple[bytes, bytes]:
            line = b"rtsp://jbrain:SECRETSECRET@camaudio:8554/cam_x?audio: 401 Unauthorized\n"
            # Long enough that the last 400 bytes start inside a URL's credentials.
            return b"", line * 3 + b"x" * (400 - len(line) + 20)

    async def spawn(*_a: object, **_k: object) -> Proc:
        return Proc()

    monkeypatch.setattr(A.asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(A.log, "warning", lambda _e, **kw: logged.append(kw))
    with pytest.raises(A.CameraAudioError):
        await A.FfmpegPcm().read("rtsp://jbrain:SECRET@camaudio:8554/cam_x?audio", 1)
    err = logged[0]["err"]
    assert isinstance(err, bytes) and b"SECRET" not in err and b"CRET" not in err


def _api(handler: object, token: str = TOKEN) -> A.Go2rtcApi:
    return A.Go2rtcApi(
        "http://camaudio:1984/",
        token=lambda: token,
        transport=httpx.MockTransport(handler),  # type: ignore[arg-type]
    )


async def test_the_api_sends_basic_auth_and_the_stream_params() -> None:
    seen: list[httpx.Request] = []

    def answer(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200)

    api = _api(answer)
    await api.put_stream("cam_x", "rtsp://u:p@h/ch0")
    await api.play("cam_x", "ffmpeg:http://c")
    put, post = seen
    assert await _api(lambda _r: httpx.Response(200, json={"cam_x": {}})).stream_names() == {
        "cam_x"
    }
    assert put.method == "PUT" and put.url.path == "/api/streams"
    assert put.url.params["name"] == "cam_x" and put.url.params["src"] == "rtsp://u:p@h/ch0"
    assert post.method == "POST" and post.url.params["dst"] == "cam_x"
    expected = "Basic " + base64.b64encode(f"jbrain:{TOKEN}".encode()).decode()
    assert put.headers["authorization"] == expected


async def test_an_api_refusal_never_echoes_the_source() -> None:
    api = _api(lambda _r: httpx.Response(400, text="bad source rtsp://u:SECRET@h"))
    with pytest.raises(A.CameraAudioError) as err:
        await api.put_stream("cam_x", "rtsp://u:SECRET@h")
    assert "SECRET" not in str(err.value) and "400" in str(err.value)


async def test_the_api_refuses_to_call_without_a_url_or_a_token() -> None:
    with pytest.raises(A.CameraAudioError, match="no camera audio"):
        await A.Go2rtcApi("", token=lambda: TOKEN).play("x", "y")
    with pytest.raises(A.CameraAudioError, match="not minted"):
        await _api(lambda _r: httpx.Response(200), token="").play("x", "y")

    def down(_r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(A.CameraAudioError, match="did not answer"):
        await _api(down).play("x", "y")


async def test_grants_hold_one_chat_per_camera_for_a_set_time() -> None:
    now = [1000.0]
    store = FakeSettingsStore()
    grants = TalkGrants(clock=lambda: now[0])
    assert await grants.holder(store, CTX, CAM.id) is None
    made = await grants.grant(store, CTX, CAM.id, "chat-1", 15)
    assert made.until == 1000 + 15 * 60
    assert await grants.held_by(store, CTX, CAM.id, "chat-1")
    assert not await grants.held_by(store, CTX, CAM.id, "chat-2")
    assert not await grants.held_by(store, CTX, CAM.id, None)
    # Approving another chat takes the camera from the first.
    await grants.grant(store, CTX, CAM.id, "chat-2", 60)
    assert not await grants.held_by(store, CTX, CAM.id, "chat-1")
    assert await grants.held_by(store, CTX, CAM.id, "chat-2")
    now[0] += 61 * 60
    assert await grants.holder(store, CTX, CAM.id) is None


async def test_this_chat_is_capped_and_odd_minutes_are_refused() -> None:
    store = FakeSettingsStore()
    grants = TalkGrants(clock=lambda: 0.0)
    assert (await grants.grant(store, CTX, CAM.id, "c", None)).until == CHAT_GRANT_S
    with pytest.raises(ValueError):
        await grants.grant(store, CTX, CAM.id, "c", 5)


async def test_release_and_junk_rows() -> None:
    store = FakeSettingsStore()
    store.values[CAMERA_TALK_KEY] = {
        "x": "junk",
        "y": {"chat": "", "until": 9e12},
        "z": {"chat": "c", "until": True},
        "w": {"chat": "c", "until": 9e12},
    }
    grants = TalkGrants()
    assert list(await grants.all(store, CTX)) == ["w"]
    assert await grants.release(store, CTX, "w")
    assert not await grants.release(store, CTX, "w")
    assert store.values[CAMERA_TALK_KEY] == {}


def _tone(seconds: float, dbfs: float = -20) -> bytes:
    t = np.arange(int(seconds * 16000)) / 16000
    amp = 32767 * 10 ** (dbfs / 20) * math.sqrt(2)
    return (amp * np.sin(2 * np.pi * 440 * t)).astype("<i2").tobytes()


def _quiet(seconds: float) -> bytes:
    return b"\x00\x00" * int(seconds * 16000)


async def test_a_turn_is_taken_from_the_first_word_until_they_stop() -> None:
    mic = FakeMic(said=_quiet(1.0) + _tone(1.5) + _quiet(1.5) + _tone(3.0))
    audio, _, _ = _rig(mic)
    turn = await audio.listen_turn(CAM, wait_s=5, max_s=10)
    assert turn is not None
    # The words, a little from before them, and the quiet that ended the turn; not what
    # came after, and the stream is let go of as soon as the turn ends.
    assert 1.5 <= len(turn) / 32000 <= 1.5 + 0.3 + 1.0
    assert mic.closed and mic.streamed < len(mic.said) // A.STREAM_CHUNK
    assert mic.reads[0] == (f"rtsp://jbrain:{TOKEN}@camaudio:8554/cam_a1b2c3d4e5f6?audio", 15)


async def test_nobody_speaking_by_the_wait_is_no_turn() -> None:
    mic = FakeMic(said=_quiet(10.0))
    audio, _, _ = _rig(mic)
    assert await audio.listen_turn(CAM, wait_s=2, max_s=10) is None
    assert mic.closed and mic.streamed <= 21


async def test_a_turn_cut_off_by_the_stream_keeps_what_was_said() -> None:
    audio, _, _ = _rig(FakeMic(said=_quiet(0.3) + _tone(1.0)))
    turn = await audio.listen_turn(CAM, wait_s=5)
    assert turn is not None and len(turn) >= 32000


async def test_the_motion_detector_reads_the_substream_through_the_relay() -> None:
    audio, go, _ = _rig()
    url = await audio.video_url(CAM)
    assert url == f"rtsp://jbrain:{TOKEN}@camaudio:8554/cam_a1b2c3d4e5f6_sub?video"
    assert go.streams == {"cam_a1b2c3d4e5f6_sub": rtsp_url(CAM.host, CAM.user, CAM.password, "ch1")}
    assert go.streams["cam_a1b2c3d4e5f6_sub"].endswith(":554/ch1")
    await audio.video_url(CAM)
    assert go.puts == 1
    await audio.video_url(CAM, again=True)
    assert go.puts == 2
    with pytest.raises(ValueError):
        rtsp_url(CAM.host, CAM.user, CAM.password, "ch2")
