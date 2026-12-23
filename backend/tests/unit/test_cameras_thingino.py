"""The Thingino driver against a fake camera: login and its cookie, the re-login on each
way a lapsed session shows, the still, the motors, and every error the owner can act on."""

import httpx
import pytest

from jbrain.cameras.thingino import (
    MAX_SNAPSHOT_BYTES,
    CameraError,
    MotorRange,
    Position,
    ThinginoCamera,
    base_url,
)
from tests.unit.fake_thingino import HOME, STEPS_PAN, STEPS_TILT, FakeThingino


async def _no_sleep(_s: float) -> None:
    return None


def _cam(fake: FakeThingino, password: str = "hunter2") -> ThinginoCamera:
    return ThinginoCamera(
        "192.168.1.40", "root", password, transport=fake.transport(), sleep=_no_sleep
    )


def test_base_url_brackets_ipv6() -> None:
    assert base_url("192.168.1.40") == "http://192.168.1.40"
    assert base_url("fe80::1") == "http://[fe80::1]"
    assert base_url("cam.local") == "http://cam.local"


async def test_logs_in_once_with_a_base64_password_and_reuses_the_cookie() -> None:
    fake = FakeThingino()
    async with _cam(fake) as cam:
        assert (await cam.snapshot()).startswith(b"\xff\xd8")
        assert await cam.position() == Position(*HOME)
        await cam.motor_range()
    assert fake.logins == 1
    login = fake.requests[0]
    assert login.method == "POST" and login.url.path == "/x/login.cgi"
    assert b'"password":"aHVudGVyMg=="' in login.content.replace(b" ", b"")


@pytest.mark.parametrize("how", ["401", "redirect", "html"])
async def test_a_lapsed_session_logs_in_again_once(how: str) -> None:
    fake = FakeThingino(unauthorized=how)
    async with _cam(fake) as cam:
        await cam.position()
        fake.expire()
        assert await cam.position() == Position(*HOME)
    assert fake.logins == 2


async def test_a_camera_that_keeps_refusing_says_check_the_password() -> None:
    fake = FakeThingino(honour_sessions=False)
    async with _cam(fake) as cam:
        with pytest.raises(CameraError, match="keeps asking to log in"):
            await cam.position()
    assert fake.logins == 2


async def test_a_wrong_password_is_named() -> None:
    async with _cam(FakeThingino(), password="nope") as cam:
        with pytest.raises(CameraError, match="refused the user name or password"):
            await cam.snapshot()


async def test_a_login_server_error_is_reported() -> None:
    transport = httpx.MockTransport(lambda _r: httpx.Response(500))
    async with ThinginoCamera("192.168.1.40", "root", "x", transport=transport) as cam:
        with pytest.raises(CameraError, match="login answered HTTP 500"):
            await cam.login()


async def test_an_unreachable_camera_is_reported() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    async with ThinginoCamera(
        "192.168.1.40", "root", "x", transport=httpx.MockTransport(down)
    ) as cam:
        with pytest.raises(CameraError, match="did not answer"):
            await cam.login()


async def test_a_dropped_connection_mid_call_is_reported() -> None:
    fake = FakeThingino()

    def flaky(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/x/dl0.jpg":
            raise httpx.ReadTimeout("slow", request=request)
        return fake.handle(request)

    async with ThinginoCamera(
        "192.168.1.40", "root", "hunter2", transport=httpx.MockTransport(flaky)
    ) as cam:
        with pytest.raises(CameraError, match="ReadTimeout"):
            await cam.snapshot()


async def test_an_http_error_names_the_path() -> None:
    fake = FakeThingino()

    def broken(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/x/dl0.jpg":
            return httpx.Response(500)
        return fake.handle(request)

    async with ThinginoCamera(
        "192.168.1.40", "root", "hunter2", transport=httpx.MockTransport(broken)
    ) as cam:
        with pytest.raises(CameraError, match="HTTP 500 for /x/dl0.jpg"):
            await cam.snapshot()


@pytest.mark.parametrize(
    ("body", "match"),
    [(b"not a jpeg", "not a JPEG"), (b"\xff\xd8" + b"0" * MAX_SNAPSHOT_BYTES, "too large")],
)
async def test_a_bad_still_is_refused(body: bytes, match: str) -> None:
    async with _cam(FakeThingino(snapshot_body=body)) as cam:
        with pytest.raises(CameraError, match=match):
            await cam.snapshot()


async def test_motor_range_reads_travel_and_home() -> None:
    async with _cam(FakeThingino()) as cam:
        assert await cam.motor_range() == MotorRange(STEPS_PAN, STEPS_TILT, *HOME)


@pytest.mark.parametrize(
    ("params", "match"),
    [
        ({"steps_pan": 0, "steps_tilt": 10, "pos_0_x": 0, "pos_0_y": 0}, "no pan/tilt travel"),
        ({"steps_tilt": 10, "pos_0_x": 0, "pos_0_y": 0}, "did not report steps_pan"),
        ({"steps_pan": True, "steps_tilt": 1, "pos_0_x": 0, "pos_0_y": 0}, "not a number"),
    ],
)
async def test_bad_motor_params_are_refused(params: dict, match: str) -> None:
    async with _cam(FakeThingino(params_body=params)) as cam:
        with pytest.raises(CameraError, match=match):
            await cam.motor_range()


async def test_numbers_are_found_at_the_top_level_too() -> None:
    fake = FakeThingino()

    def flat(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/x/json-motor.cgi":
            fake.handle(request)
            return httpx.Response(200, json={"xpos": "12", "ypos": 34.0})
        return fake.handle(request)

    async with ThinginoCamera(
        "192.168.1.40", "root", "hunter2", transport=httpx.MockTransport(flat)
    ) as cam:
        assert await cam.position() == Position(12, 34)


@pytest.mark.parametrize(
    ("answer", "match"),
    [
        (httpx.Response(200, content=b"nope"), "did not answer JSON"),
        (httpx.Response(200, json=[1, 2]), "other than an object"),
        (httpx.Response(200, json={"code": 500, "result": "error"}), "reported an error"),
    ],
)
async def test_bad_motor_answers_are_refused(answer: httpx.Response, match: str) -> None:
    fake = FakeThingino()

    def odd(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/x/json-motor.cgi":
            return answer
        return fake.handle(request)

    async with ThinginoCamera(
        "192.168.1.40", "root", "hunter2", transport=httpx.MockTransport(odd)
    ) as cam:
        with pytest.raises(CameraError, match=match):
            await cam.position()


async def test_a_motor_error_carries_the_cameras_message() -> None:
    async with _cam(FakeThingino(motor_error="motor busy")) as cam:
        with pytest.raises(CameraError, match="the camera said: motor busy"):
            await cam.move_by(10, 0)


async def test_moves_send_steps_and_settle_waits_for_the_motor() -> None:
    fake = FakeThingino(lag_reads=2)
    async with _cam(fake) as cam:
        await cam.move_by(100, -50)
        target = Position(HOME[0] + 100, HOME[1] - 50)
        assert await cam.settle(target) == target
        await cam.move_to(10, 20)
        assert await cam.settle() == Position(10, 20)
    assert fake.motor_calls() == [
        {"d": "g", "x": "100", "y": "-50"},
        {"d": "x", "x": "10", "y": "20"},
    ]


async def test_settle_gives_up_at_the_cap() -> None:
    fake = FakeThingino(lag_reads=10_000)
    async with _cam(fake) as cam:
        await cam.move_to(0, 0)
        # The motor never lands within the cap; the last read is reported.
        assert await cam.settle(Position(0, 0)) == Position(*HOME)


async def test_settle_reports_a_moving_motor_where_it_had_got_to() -> None:
    reads = iter(range(1000))

    fake = FakeThingino()

    def drifting(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/x/json-motor.cgi" and request.url.params.get("d") == "j":
            fake.handle(request)
            return httpx.Response(200, json={"xpos": next(reads), "ypos": 0})
        return fake.handle(request)

    async with ThinginoCamera(
        "192.168.1.40",
        "root",
        "hunter2",
        transport=httpx.MockTransport(drifting),
        sleep=_no_sleep,
    ) as cam:
        last = await cam.settle()
    assert last.x > 1


async def test_home_recalibrates_then_goes_to_pos_0() -> None:
    fake = FakeThingino(x=0, y=0)
    async with _cam(fake) as cam:
        motors = await cam.motor_range()
        assert await cam.home(motors) == Position(*HOME)
    assert fake.motor_calls() == [
        {"d": "r"},
        {"d": "x", "x": str(HOME[0]), "y": str(HOME[1])},
    ]


async def test_a_move_is_timed_from_its_command_to_its_stop() -> None:
    fake = FakeThingino(lag_reads=2)
    now = [0.0]

    async def sleep(s: float) -> None:
        now[0] += s

    async with ThinginoCamera(
        "192.168.1.40",
        "root",
        "hunter2",
        transport=fake.transport(),
        sleep=sleep,
        clock=lambda: now[0],
    ) as cam:
        assert cam.last_move_s is None
        await cam.settle()
        assert cam.last_move_s is None  # no move to time
        await cam.move_to(100, 100)
        await cam.settle(Position(100, 100))
        assert cam.last_move_s is not None and cam.last_move_s >= 0.8
