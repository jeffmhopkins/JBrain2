"""The image's build check for the analysis libraries: a snippet that uses each one for real
(pandas.read_csv, a soundfile round trip, Pillow, a scipy filter, an OpenCV video decode, an
SGP4 propagation of a real ISS element set, a sympy integral) run
through `server._execute`, so it meets the same rlimits, thread caps and guards a chat's run
does. Run as the serving user by the Dockerfile; exits non-zero with the run's error."""

from __future__ import annotations

import asyncio
import io
import sys
import wave

import server

SNIPPET = """
import io
import numpy as np, pandas as pd, scipy.signal, soundfile as sf, cv2
from PIL import Image
df = pd.read_csv("artifacts/att-1-data.csv")
x, sr = sf.read("audio/0a1b2c3d.wav")
sf.write("out.flac", x, sr)
y, _ = sf.read("out.flac")
im = Image.open("artifacts/img-1.png")
w = cv2.VideoWriter("v.mp4", cv2.VideoWriter_fourcc(*"mp4v"), 10, (64, 48))
for i in range(20):
    w.write(np.full((48, 64, 3), i * 10, np.uint8))
w.release()
cap = cv2.VideoCapture("v.mp4")
n = 0
while cap.read()[0]:
    n += 1
b, a = scipy.signal.butter(2, 0.1)
from sgp4.api import Satrec, jday
import sympy
iss = Satrec.twoline2rv(
    "1 25544U 98067A   26360.66968306  .00005637  00000+0  10664-3 0  9991",
    "2 25544  51.6322  67.3895 0006566 170.3643 189.7473 15.50007816601599",
)
err, r, _ = iss.sgp4(*jday(2026, 12, 27, 14, 7, 9))
s = sympy.symbols("s")
radius = round(sum(c * c for c in r) ** 0.5) if err == 0 else err
area = sympy.integrate(s**2, (s, 0, 3))
(int(df.b.sum()), len(y), im.size, n, len(scipy.signal.lfilter(b, a, x)), radius, area)
"""
EXPECTED = "(2, 8000, (4, 2), 20, 8000, 6787, 9)"


def _wav() -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\x00\x01" * 8000)
    return buf.getvalue()


def _png() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (4, 2), (255, 0, 0)).save(buf, "PNG")
    return buf.getvalue()


def main() -> int:
    inputs = {
        "audio": {"0a1b2c3d.wav": _wav()},
        "artifacts": {"att-1-data.csv": b"a,b\n1,2\n", "img-1.png": _png()},
    }
    ran = asyncio.run(server._execute(SNIPPET, 60.0, None, None, inputs))
    if not ran.ok or ran.result != EXPECTED:
        print(f"library check failed: {ran.error or ran.result}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
