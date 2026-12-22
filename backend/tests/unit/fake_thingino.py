"""A fake Thingino camera for the camera driver, tools and settings API tests.

It answers the endpoints `jbrain.cameras.thingino` assumes (login, the still, the motor
params and the motor CGI) as an httpx MockTransport, keeps a real session cookie, and
moves its motors like the camera would, so the tests exercise the same wire the driver
will speak to a Pan v3 — and need changing alongside the driver when the first real
install corrects it."""

import base64
import io
import json
from dataclasses import dataclass, field

import httpx
from PIL import Image

STEPS_PAN = 4000
STEPS_TILT = 1000
HOME = (2000, 500)


def jpeg(w: int = 64, h: int = 36) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (40, 90, 120)).save(buf, format="JPEG")
    return buf.getvalue()


@dataclass
class FakeThingino:
    user: str = "root"
    password: str = "hunter2"
    x: int = HOME[0]
    y: int = HOME[1]
    # The session the camera issued; a request without it is sent to the login page.
    session: str = ""
    logins: int = 0
    # How a missing session is answered: "401", "redirect" or "html".
    unauthorized: str = "401"
    # A camera that issues sessions and then honours none of them.
    honour_sessions: bool = True
    # Knobs for the error paths.
    snapshot_body: bytes | None = None
    motor_error: str = ""
    params_body: dict | None = None
    # Reads of d=j left before a move lands, so settle() has to poll.
    lag_reads: int = 0
    pending: tuple[int, int] | None = None
    requests: list[httpx.Request] = field(default_factory=list)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def expire(self) -> None:
        self.session = ""

    def _refuse(self) -> httpx.Response:
        if self.unauthorized == "redirect":
            return httpx.Response(302, headers={"location": "/login.html"})
        if self.unauthorized == "html":
            return httpx.Response(
                200, headers={"content-type": "text/html"}, content=b"<html>login</html>"
            )
        return httpx.Response(401)

    def _land(self, x: int, y: int) -> None:
        x, y = max(0, min(STEPS_PAN, x)), max(0, min(STEPS_TILT, y))
        if self.lag_reads:
            self.pending = (x, y)
        else:
            self.x, self.y = x, y

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == "/x/login.cgi" and request.method == "POST":
            body = json.loads(request.content)
            given = base64.b64decode(body.get("password", "")).decode()
            if body.get("username") != self.user or given != self.password:
                return httpx.Response(403, json={"code": 403, "result": "error"})
            self.logins += 1
            self.session = f"s{self.logins}"
            return httpx.Response(
                200,
                json={"code": 200, "result": "success"},
                headers={"set-cookie": f"session={self.session}; Path=/"},
            )
        cookie = request.headers.get("cookie")
        if not (self.honour_sessions and self.session and cookie == f"session={self.session}"):
            return self._refuse()
        if path == "/x/dl0.jpg":
            body = jpeg() if self.snapshot_body is None else self.snapshot_body
            return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=body)
        if path == "/x/json-motor-params.cgi":
            params = self.params_body or {
                "steps_pan": STEPS_PAN,
                "steps_tilt": STEPS_TILT,
                "pos_0_x": HOME[0],
                "pos_0_y": HOME[1],
                "preview_control_mode": "step",
            }
            return httpx.Response(200, json=params)
        if path == "/x/json-motor.cgi":
            if self.motor_error:
                return httpx.Response(
                    200, json={"code": 500, "result": "error", "message": self.motor_error}
                )
            q = request.url.params
            op = q.get("d")
            if op == "j":
                if self.pending is not None:
                    if self.lag_reads:
                        self.lag_reads -= 1
                    else:
                        self.x, self.y = self.pending
                        self.pending = None
                return httpx.Response(
                    200,
                    json={
                        "code": 200,
                        "result": "success",
                        "message": {"status": "idle", "xpos": self.x, "ypos": self.y},
                    },
                )
            if op == "g":
                self._land(self.x + int(q["x"]), self.y + int(q["y"]))
            elif op == "x":
                self._land(int(q["x"]), int(q["y"]))
            elif op == "r":
                self._land(0, 0)
            else:
                return httpx.Response(200, json={"code": 400, "result": "error"})
            return httpx.Response(200, json={"code": 200, "result": "success", "message": ""})
        return httpx.Response(404)

    def motor_calls(self) -> list[dict[str, str]]:
        return [
            dict(r.url.params)
            for r in self.requests
            if r.url.path == "/x/json-motor.cgi" and r.url.params.get("d") != "j"
        ]
