"""`jb_fx.js`, the helper library every video project ships (HTML_VIDEO_PLAN.md, V4).

A page renders by seeking its paused timeline frame by frame, in parallel and in any order,
so the checks that matter are that a drawer's output is a pure function of t (same t, same
canvas calls, whatever was drawn before), that nothing reads a clock or an unseeded random,
and that beat helpers land on JBAudio's own times. The browser parts run under node against
a stub 2D context that records every call."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from jbrain.video import audio_data as ad

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

# A recording 2D context and just enough of a document for the drawers, grain's tile and the
# text helpers. Numbers are rounded so the log compares exactly.
HARNESS = r"""
global.window = global;
const log = [];
const r = (v) => (typeof v === "number" ? Math.round(v * 1000) / 1000 : v);
function grad(kind, args) {
  return { kind, args: args.map(r), addColorStop(o, c) { log.push(["stop", r(o), c]); } };
}
function makeCtx(canvas) {
  const target = {
    canvas,
    fillRect() {},
    createLinearGradient: (...a) => grad("linear", a),
    createRadialGradient: (...a) => grad("radial", a),
    createPattern: () => ({ pattern: true }),
    createImageData: (w, h) => ({ width: w, height: h, data: new Uint8ClampedArray(w * h * 4) }),
    putImageData(img) {
      let s = 0;
      for (const v of img.data) s = (s * 31 + v) % 1000003;
      log.push(["tile", s]);
    },
  };
  return new Proxy(target, {
    get(t, k) {
      if (k in t) {
        const v = t[k];
        if (k === "fillRect") return (...a) => log.push(["fillRect", ...a.map(r)]);
        return v;
      }
      return (...a) => { log.push([k, ...a.map(r)]); };
    },
    set(t, k, v) {
      log.push(["set", k, typeof v === "object" ? v && (v.kind || "pattern") : r(v)]);
      return true;
    },
  });
}
function makeCanvas(w, h) {
  const c = { width: w, height: h, style: {} };
  c.getContext = () => makeCtx(c);
  return c;
}
function makeEl(text) {
  return {
    textContent: text, style: {}, children: [],
    appendChild(c) { this.children.push(c); },
  };
}
global.document = {
  createElement: (tag) => (tag === "canvas" ? makeCanvas(0, 0) : makeEl("")),
  querySelector: () => null,
};
// A paused GSAP timeline as far as the helpers use one: callbacks and placed tweens.
function makeTl(duration) {
  const tl = {
    t: 0, cbs: {}, added: [], tweens: [], vars: {},
    duration: () => duration, time() { return this.t; },
    eventCallback(name, fn) {
      if (fn === undefined) return this.cbs[name];
      this.cbs[name] = fn;
      return this;
    },
    add(x, at) { this.added.push([x.name, at]); return this; },
    fromTo(el, a, b, at) { this.tweens.push([a, b, at]); return this; },
    seek(t) { this.t = t; if (this.cbs.onUpdate) this.cbs.onUpdate(); return this; },
  };
  return tl;
}
function draws(name, t, opts) {
  log.length = 0;
  const ctx = makeCanvas(640, 360).getContext();
  JBFX[name](ctx, t, opts || {});
  return JSON.stringify(log);
}
"""


def _run(tmp_path: Path, body: str, *, with_track: bool) -> Any:
    fx = tmp_path / "jb-fx.js"
    fx.write_bytes(ad.jb_fx_js())
    loads = ""
    if with_track:
        data = tmp_path / "audio-data.js"
        data.write_bytes(ad.to_js(ad.analyze_samples(_kicks(120.0, 8.0))))
        helper = tmp_path / "jb-audio.js"
        helper.write_bytes(ad.jb_audio_js())
        loads = f"require({json.dumps(str(data))});\nrequire({json.dumps(str(helper))});\n"
    probe = tmp_path / "probe.js"
    probe.write_text(HARNESS + loads + f"require({json.dumps(str(fx))});\n" + body)
    out = subprocess.run(
        ["node", str(probe)], capture_output=True, text=True, check=True, timeout=60
    )
    return json.loads(out.stdout)


def _kicks(bpm: float, secs: float) -> np.ndarray:
    """A decaying 60 Hz kick on every beat over a little noise: something with a tempo."""
    x = np.random.default_rng(3).standard_normal(int(secs * ad.RATE)).astype(np.float32) * 0.01
    t = np.arange(int(0.25 * ad.RATE)) / ad.RATE
    kick = (np.sin(2 * np.pi * 60 * t) * np.exp(-t * 18)).astype(np.float32)
    for start in np.arange(0.5, secs - 0.3, 60.0 / bpm):
        i = int(start * ad.RATE)
        x[i : i + len(kick)] += kick[: len(x) - i]
    return x


def test_the_library_ships_in_the_package() -> None:
    js = ad.jb_fx_js()
    assert b"root.JBFX" in js
    assert (Path(ad.__file__).parent / "jb_fx.js").read_bytes() == js


def test_the_library_reads_no_clock_and_no_unseeded_random() -> None:
    src = ad.jb_fx_js().decode()
    for banned in (
        "Math.random",
        "Date",
        "performance",
        "setTimeout",
        "setInterval",
        "requestAnimationFrame",
    ):
        assert banned not in src, banned
    # ES2017 for a bare <script> tag: no module syntax.
    assert not re.search(r"^\s*(import|export)\b", src, re.M)


def test_the_library_stays_small() -> None:
    assert len(ad.jb_fx_js()) < 30_000


DRAWERS = """
const cases = [
  ["spectrum", {style: "bars"}], ["spectrum", {style: "ring"}], ["spectrum", {style: "wave"}],
  ["oscilloscope", {}], ["oscilloscope", {mode: "lissajous"}], ["waveform", {}], ["meter", {}],
  ["grain", {}],
];
const out = {};
for (const [name, o] of cases) {
  const key = name + ":" + (o.style || o.mode || "");
  const first = draws(name, 3.0, o);
  // Other frames in between, in a scrambled order, as parallel seeking would visit them.
  for (const t of [7.1, 0.2, 5.5, 3.0 - 1 / 30, 1.0]) draws(name, t, o);
  out[key] = {same: draws(name, 3.0, o) === first, moves: draws(name, 0.2, o) !== first,
              calls: JSON.parse(first).length};
}
console.log(JSON.stringify(out));
"""


@needs_node
@pytest.mark.parametrize("with_track", [True, False])
def test_every_drawer_is_a_pure_function_of_t(tmp_path: Path, with_track: bool) -> None:
    got = _run(tmp_path, DRAWERS, with_track=with_track)
    assert len(got) == 8
    for key, result in got.items():
        assert result["same"], f"{key} drew differently at the same t"
        assert result["moves"], f"{key} drew the same at two different times"
        assert result["calls"] > 3, key


@needs_node
def test_rng_and_noise_are_seeded_and_in_range(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        """
const a = JBFX.rng(42), b = JBFX.rng(42), c = JBFX.rng(43);
const xs = Array.from({length: 2000}, () => a());
const n1 = [], n2 = [], steps = [];
for (let i = 0; i < 2000; i++) {
  n1.push(JBFX.noise1(i * 0.037, 7));
  n2.push(JBFX.noise2(i * 0.031, i * 0.017, 7));
  steps.push(Math.abs(JBFX.noise1(i * 0.037 + 0.001, 7) - JBFX.noise1(i * 0.037, 7)));
}
console.log(JSON.stringify({
  same: xs.slice(0, 5).join() === Array.from({length: 5}, () => b()).join(),
  differs: xs[0] !== c(), min: Math.min(...xs), max: Math.max(...xs),
  mean: xs.reduce((s, v) => s + v, 0) / xs.length,
  n1: [Math.min(...n1), Math.max(...n1)], n2: [Math.min(...n2), Math.max(...n2)],
  again: JBFX.noise2(1.5, 2.5, 3) === JBFX.noise2(1.5, 2.5, 3),
  seeds: JBFX.noise1(1.5, 1) !== JBFX.noise1(1.5, 2), step: Math.max(...steps),
}));
""",
        with_track=False,
    )
    assert got["same"] and got["differs"] and got["again"] and got["seeds"]
    assert got["min"] >= 0 and got["max"] < 1 and abs(got["mean"] - 0.5) < 0.03
    for lo, hi in (got["n1"], got["n2"]):
        assert -1 <= lo < -0.5 and 0.5 < hi <= 1
    assert got["step"] < 0.01  # smooth: a tiny step in x moves it a tiny amount


@needs_node
def test_beat_helpers_land_on_the_tracks_beats(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        """
const tl = makeTl(8), seen = [];
const every2 = JBFX.onBeats(tl, (time, i) => { seen.push([time, i]); return {name: "tw" + i,
  totalDuration: () => 0.2}; }, {every: 2, from: 1});
const bars = JBFX.onBars(makeTl(8), () => {});
const pulsed = makeTl(8);
const pt = JBFX.pulse({}, pulsed, {on: "beat", scale: 1.1});
console.log(JSON.stringify({beats: JBAudio.beats, downbeats: JBAudio.downbeats, every2, seen,
  added: tl.added, bars, pulse: pt, tweens: pulsed.tweens.map((x) => [x[0].scale, x[2]])}));
""",
        with_track=True,
    )
    beats = got["beats"]
    assert len(beats) >= 10
    want = [b for i, b in enumerate(beats) if i % 2 == 0 and b >= 1]
    assert got["every2"] == want
    assert got["seen"] == [[b, i] for i, b in enumerate(want)]
    assert got["added"] == [[f"tw{i}", b] for i, b in enumerate(want)]
    assert got["bars"] == got["downbeats"] and got["bars"]
    assert got["pulse"] == beats
    assert got["tweens"] == [[1.1, b] for b in beats]


@needs_node
def test_without_a_track_beats_fall_on_a_steady_grid(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        "console.log(JSON.stringify({beats: JBFX.onBeats(makeTl(4), () => {}),"
        " bars: JBFX.onBars(makeTl(8), () => {}), level: JBFX.level(2.3),"
        " bands: JBFX.bands(2.3, 8)}));\n",
        with_track=False,
    )
    assert got["beats"] == [0, 0.5, 1, 1.5, 2, 2.5, 3, 3.5]
    assert got["bars"] == [0, 2, 4, 6]
    assert got["level"] > 0 and len(got["bands"]) == 8
    assert all(0 <= v <= 1 for v in got["bands"])


@needs_node
def test_draw_loop_composes_with_the_timelines_own_update(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        """
const tl = makeTl(10), calls = [];
tl.eventCallback("onUpdate", () => calls.push("page"));
JBFX.drawLoop(tl, (t) => calls.push("a" + t));
JBFX.drawLoop(tl, (t) => calls.push("b" + t));
tl.seek(2.5);
tl.seek(1);
const box = makeEl("Hello there");
JBFX.typewriter(box, tl, {start: 1, cps: 4});
const typed = (t) => { tl.seek(t); return [box.children[0].textContent,
  box.children[2].textContent]; };
const first = calls.slice();
console.log(JSON.stringify({calls: first, at2: typed(2), at0: typed(0), end: typed(9),
  mid: typed(2)}));
""",
        with_track=False,
    )
    assert got["calls"] == ["a0", "b0", "page", "a2.5", "b2.5", "page", "a1", "b1"]
    assert got["at2"] == ["Hell", "o there"]
    assert got["at0"] == ["", "Hello there"]
    assert got["end"] == ["Hello there", ""]
    assert got["mid"] == got["at2"]  # seeking back types the same text again


@needs_node
def test_a_fresh_timeline_takes_its_length_from_the_root(tmp_path: Path) -> None:
    # Pages call the helpers before padding the timeline out, so its own length is still 0.
    got = _run(
        tmp_path,
        """
document.querySelector = () => ({getAttribute: (k) => (k === "data-duration" ? "4" : null)});
let refused = "";
try { const tl = makeTl(0); JBFX.onBeats(tl, () => tl); } catch (e) { refused = e.message; }
log.length = 0;
const ctx = makeCanvas(640, 360).getContext();
JBFX.waveform(ctx, 0, {window_s: 0});
console.log(JSON.stringify({beats: JBFX.onBeats(makeTl(0), () => {}), refused,
  nan: JSON.stringify(log).includes("null")}));
""",
        with_track=False,
    )
    assert got["beats"] == [0, 0.5, 1, 1.5, 2, 2.5, 3, 3.5]
    assert "gsap.to" in got["refused"]
    assert not got["nan"]


@needs_node
def test_a_tracks_bands_stand_off_the_floor_most_of_the_time(tmp_path: Path) -> None:
    # The owner's song video showed bands at zero most of the time: linear amplitudes squared
    # drop a typical frame to a few percent. Read as a meter reads them, they stand up.
    got = _run(
        tmp_path,
        "const xs = [];\n"
        "for (let i = 0; i < 160; i++) xs.push(...JBFX.bands(0.5 + i * 0.045, 16));\n"
        "xs.sort((a, b) => a - b);\n"
        "const g = JBFX.bands(3.1, 16, 0.8, 2), g1 = JBFX.bands(3.1, 16, 0.8);\n"
        "const floored = JBFX.bands(3.1, 16, 0.8, 1, 0.3);\n"
        "// A typical music frame: every band a tenth of its loud end, about -20 dB.\n"
        "const real = JBAudio.bandsAt; JBAudio.bandsAt = () => new Array(16).fill(0.1);\n"
        "const tenth = JBFX.bands(3.1, 16, 0); JBAudio.bandsAt = real;\n"
        "console.log(JSON.stringify({median: xs[xs.length >> 1], top: xs[xs.length - 1],"
        " louder: g.every((v, i) => v >= g1[i]), low: Math.min(...floored), tenth: tenth[8]}));\n",
        with_track=True,
    )
    assert got["median"] > 0.2
    assert got["top"] <= 1.0
    assert got["louder"]
    assert got["low"] >= 0.3
    # Squared, a -20 dB band drew at 4% of full height; read in decibels it stands near a third.
    assert 0.25 < got["tenth"] < 0.45
