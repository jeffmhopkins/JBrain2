"""A synthetic video project, for measuring the `videorender` sidecar on the box.

HTML_VIDEO_PLAN.md V0 asks for numbers before any tool is built on the renderer: minutes per
minute of 1080p30, peak memory, and what a render costs the box's chat model. This builds a
project with the shape a real one will have (photographs with slow pans and crossfades, a
title, a spectrum strip, a music track) from nothing but code, so a measurement needs no owner
data and leaves none behind.
"""

from __future__ import annotations

import io
import math

import numpy as np
from PIL import Image, ImageDraw

SLIDE_SECONDS = 6.0
CROSSFADE_SECONDS = 1.0
PALETTES = (
    ((18, 32, 64), (220, 120, 60)),
    ((10, 50, 40), (200, 210, 120)),
    ((48, 16, 56), (90, 180, 230)),
    ((60, 40, 20), (240, 200, 150)),
)
_RATE = 22_050


def _picture(width: int, height: int, palette: tuple[tuple[int, ...], ...], seed: int) -> bytes:
    """A photograph-sized JPEG with real detail to encode: a gradient sky and shapes."""
    top, bottom = (np.array(c, dtype=np.float32) for c in palette)
    ramp = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
    rows = (top * (1 - ramp) + bottom * ramp).astype(np.uint8)
    img = Image.fromarray(np.repeat(rows[:, None, :], width, axis=1), "RGB")
    draw = ImageDraw.Draw(img)
    rng = np.random.default_rng(seed)
    for _ in range(40):
        x, y = int(rng.integers(0, width)), int(rng.integers(0, height))
        r = int(rng.integers(height // 40, height // 6))
        shade = tuple(int(v) for v in rng.integers(0, 255, 3))
        draw.ellipse((x - r, y - r, x + r, y + r), outline=shade, width=max(2, r // 12))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=88)
    return out.getvalue()


def _track(seconds: float) -> bytes:
    """A mono WAV: a slow chord with a pulse on every beat at 96 BPM, so the spectrum strip
    and any beat-driven motion have something to follow."""
    n = int(seconds * _RATE)
    t = np.arange(n, dtype=np.float32) / _RATE
    chord = sum(np.sin(2 * math.pi * f * t) for f in (110.0, 164.8, 220.0, 277.2))
    beat = np.exp(-((t % 0.625) * 12.0)) * np.sin(2 * math.pi * 55.0 * t)
    wave = 0.18 * chord + 0.5 * beat
    fade = np.minimum(1.0, np.minimum(t, seconds - t) / 1.5).clip(0, 1)
    pcm = (wave * fade * 0.6 * 32767).astype("<i2")
    header = io.BytesIO()
    data = pcm.tobytes()
    header.write(b"RIFF" + (36 + len(data)).to_bytes(4, "little") + b"WAVE")
    header.write(b"fmt " + (16).to_bytes(4, "little") + (1).to_bytes(2, "little"))
    header.write((1).to_bytes(2, "little") + _RATE.to_bytes(4, "little"))
    header.write((_RATE * 2).to_bytes(4, "little") + (2).to_bytes(2, "little"))
    header.write((16).to_bytes(2, "little") + b"data" + len(data).to_bytes(4, "little"))
    return header.getvalue() + data


def slide_starts(seconds: float) -> list[float]:
    """When each slide starts: one every SLIDE_SECONDS, each overlapping the next by the
    crossfade, the last one running to the end."""
    step = SLIDE_SECONDS - CROSSFADE_SECONDS
    count = max(1, math.ceil((seconds - CROSSFADE_SECONDS) / step))
    return [round(i * step, 3) for i in range(count)]


def build_project(
    seconds: float, *, width: int = 1920, height: int = 1080, title: str = "Probe"
) -> dict[str, bytes]:
    """`index.html` plus its pictures and track, ready for `videorender.pack_project`."""
    starts = slide_starts(seconds)
    files: dict[str, bytes] = {
        f"assets/p{i}.jpg": _picture(width, height, palette, seed=i)
        for i, palette in enumerate(PALETTES)
    }
    files["assets/track.wav"] = _track(seconds)
    shots, tweens = [], []
    for i, start in enumerate(starts):
        length = round(min(SLIDE_SECONDS, seconds - start), 3)
        shots.append(
            f'<div id="s{i}" class="shot clip" data-start="{start}" data-duration="{length}">'
            f'<img src="assets/p{i % len(PALETTES)}.jpg"></div>'
        )
        pan = "{scale:1.0}, {scale:1.08" if i % 2 == 0 else "{xPercent:-3}, {xPercent:3"
        tweens.append(
            f"tl.fromTo('#s{i}',{{opacity:0}},{{opacity:1,duration:{CROSSFADE_SECONDS}}},{start});"
            f"tl.fromTo('#s{i} img',{pan},duration:{length},ease:'sine.inOut'}},{start});"
        )
    files["index.html"] = _PAGE.format(
        seconds=seconds,
        width=width,
        height=height,
        title=title,
        shots="\n  ".join(shots),
        tweens="\n  ".join(tweens),
        title_out=max(0.0, seconds - 0.5),
    ).encode()
    return files


_PAGE = """<!doctype html>
<html><head><meta charset="utf-8">
<style>
  html,body{{margin:0;background:#000}}
  #root{{position:relative;width:{width}px;height:{height}px;overflow:hidden;
    font-family:"Noto Sans","DejaVu Sans",sans-serif}}
  .shot{{position:absolute;inset:0;overflow:hidden;opacity:0}}
  .shot img{{position:absolute;inset:-6%;width:112%;height:112%;object-fit:cover}}
  #title{{position:absolute;left:6%;bottom:16%;color:#fff;font-size:9vh;font-weight:700;
    opacity:0;text-shadow:0 4px 24px rgba(0,0,0,.6)}}
  #bars{{position:absolute;left:6%;right:6%;bottom:5%;height:8%;display:flex;gap:6px;
    align-items:flex-end}}
  #bars i{{flex:1;background:rgba(255,255,255,.8);height:4px;border-radius:3px 3px 0 0}}
</style>
<script src="vendor/gsap.min.js"></script>
</head><body>
<div id="root" data-composition-id="main" data-start="0" data-duration="{seconds}"
  data-width="{width}" data-height="{height}">
  {shots}
  <div id="title" class="clip" data-start="0" data-duration="{seconds}">{title}</div>
  <div id="bars" class="clip" data-start="0" data-duration="{seconds}"></div>
  <audio id="music" src="assets/track.wav" data-start="0" data-duration="{seconds}"
    data-volume="0.8"></audio>
</div>
<script>
  const bars = document.getElementById('bars');
  for (let i = 0; i < 24; i++) bars.appendChild(document.createElement('i'));
  const bs = [...bars.children];
  const tl = gsap.timeline({{paused: true}});
  {tweens}
  tl.fromTo('#title', {{opacity: 0, y: 40}}, {{opacity: 1, y: 0, duration: 1}}, 0.5);
  tl.to('#title', {{opacity: 0, duration: 0.5}}, {title_out});
  tl.eventCallback('onUpdate', () => {{
    const t = tl.time(), pulse = Math.exp(-((t % 0.625) * 6));
    bs.forEach((b, i) => {{
      b.style.height = (6 + 70 * pulse * (0.4 + 0.6 * Math.abs(Math.sin(t * 2 + i * 0.5)))) + '%';
    }});
  }});
  tl.to({{}}, {{duration: {seconds}}}, 0);
  window.__timelines = window.__timelines || {{}};
  window.__timelines.main = tl;
</script>
</body></html>
"""
