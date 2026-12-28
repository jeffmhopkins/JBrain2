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
      canvas.sum = s;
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
  c.toDataURL = () => "data:tile/" + c.sum;
  return c;
}
function makeEl(text, id) {
  return {
    id, textContent: text, style: {}, children: [], attrs: {},
    appendChild(c) { this.children.push(c); c.parentNode = this; },
    setAttribute(k, v) { this.attrs[k] = String(v); },
    querySelector() { return null; },
  };
}
global.document = {
  body: makeEl(""),
  createElement: (tag) => (tag === "canvas" ? makeCanvas(0, 0) : makeEl("", tag)),
  createElementNS: (ns, tag) => makeEl("", tag),
  createTextNode: (text) => ({ textContent: text }),
  querySelector: () => null,
};
// Every attribute of every SVG node the page holds, so a filter's per-frame state compares.
function svgState(node, out = []) {
  out.push([node.id, node.attrs]);
  for (const c of node.children || []) svgState(c, out);
  return JSON.stringify(out);
}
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
    // Like GSAP's, every placing call returns the timeline itself.
    fromTo(el, a, b, at) { this.tweens.push([a, b, at, el && el.id]); return this; },
    to(el, b, at) { this.tweens.push([null, b, at, el && el.id]); return this; },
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


def _run(tmp_path: Path, body: str, *, with_track: bool, issues: bool = False) -> Any:
    """Runs `body` after the library and answers what it logs. Every page here is meant to be
    valid unless `issues` says otherwise, so any JBFX issue it raised fails the test: that is
    what keeps the option-key table free of false alarms."""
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
    said = (
        'process.on("exit", () =>\n'
        '  process.stderr.write("\\n@issues " + JSON.stringify(JBFX.issues)));\n'
    )
    probe.write_text(HARNESS + loads + f"require({json.dumps(str(fx))});\n" + said + body)
    out = subprocess.run(
        ["node", str(probe)], capture_output=True, text=True, check=True, timeout=60
    )
    if not issues:
        raised = json.loads(out.stderr.rsplit("@issues ", 1)[1])
        assert raised == [], raised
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
    assert js.startswith((Path(ad.__file__).parent / "jb_fx.js").read_bytes())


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
    # Raised from 30 KB when scenes, captions, backgrounds and the shared utilities moved in,
    # then from 60 KB for the finish, camera, cut and kinetic-text helpers of v3, then from
    # 90 KB for the lyric presets, then from 100 KB for the cold review's fixes (grain's blend
    # layer, color lists, cut names), then from 105 KB for the option-key table and issues
    # list, then from 112 KB for the looks on one layer (an element's vignette and grain): one
    # file a page loads with one tag beats a family of them Jerv must remember.
    assert len((Path(ad.__file__).parent / "jb_fx.js").read_bytes()) < 117_000


DRAWERS = """
const cases = [
  ["spectrum", {style: "bars"}], ["spectrum", {style: "ring"}], ["spectrum", {style: "wave"}],
  ["oscilloscope", {}], ["oscilloscope", {mode: "lissajous"}], ["waveform", {}], ["meter", {}],
  ["grain", {}], ["particles", {kind: "embers"}], ["particles", {kind: "snow"}],
  ["particles", {kind: "stars"}], ["particles", {kind: "bokeh"}], ["particles", {kind: "dust"}],
  ["synthGrid", {}], ["beams", {}], ["noiseWash", {}], ["lightLeak", {}], ["filmLook", {}],
  ["beatFlash", {on: "beat", decay: 0.6}],
];
const out = {};
for (const [name, o] of cases) {
  const key = name + ":" + (o.style || o.mode || o.kind || "");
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
    assert len(got) == 19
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


@needs_node
def test_cut_times_land_on_the_bar_grid_and_spread_evenly_without_a_track(
    tmp_path: Path,
) -> None:
    body = (
        "console.log(JSON.stringify({cuts: JBFX.cutTimes(4, {from: 0, to: 8}),"
        " beats: JBFX.cutTimes(6, {on: 'beat', to: 8}),"
        " grid: typeof JBAudio === 'undefined' ? [] : JBAudio.downbeats,"
        " beatGrid: typeof JBAudio === 'undefined' ? [] : JBAudio.beats}));\n"
    )
    got = _run(tmp_path, body, with_track=True)
    assert got["cuts"][0] == 0 and len(got["cuts"]) == 4
    assert all(c in got["grid"] for c in got["cuts"][1:]), got
    assert got["cuts"] == sorted(set(got["cuts"]))
    assert all(c in got["beatGrid"] for c in got["beats"][1:])
    bare = _run(tmp_path, body, with_track=False)
    assert bare["cuts"] == [0, 2, 4, 6]
    assert bare["beats"] == [round(i * 8 / 6, 3) for i in range(6)]


SCENES = """
const tl = makeTl(12), shots = ["a", "b", "c"].map((id) => makeEl("", id));
const placed = JBFX.slides(tl, shots, {to: 12, transition: "%s", duration: 0.6});
const caps = makeTl(12);
const lines = JBFX.captions(caps, [{text: "one", start: 1, dur: 3}, {text: "two", start: 5,
  dur: 2}, {text: "three", start: 6.5, dur: 2}]);
document.querySelector = (s) => s === "[data-composition-id]" ? Object.assign(makeEl("", "root"),
  {getAttribute: (k) => (k === "data-duration" ? "12" : null)}) : null;
const fade = makeTl(12);
JBFX.fadeOut(fade, {duration: 1.5});
console.log(JSON.stringify({placed: placed.map((s) => [s.el.id, s.start, s.dur]),
  tweens: tl.tweens, caps: caps.tweens.map((x) => [x[1].autoAlpha, x[2]]),
  texts: lines.map((l) => l.el.children[0].textContent),
  bodyKids: document.body.children.length, fade: fade.tweens.map((x) => [x[1].opacity, x[2],
  x[1].duration])}));
"""


@needs_node
@pytest.mark.parametrize(
    "kind", ["crossfade", "push", "wipe", "zoom", "flash", "whip", "glitch", "dissolve", "iris"]
)
def test_slides_captions_and_fade_out_place_their_tweens(tmp_path: Path, kind: str) -> None:
    got = _run(tmp_path, SCENES % kind, with_track=False)
    assert got["placed"] == [["a", 0, 4], ["b", 4, 4], ["c", 8, 4]]
    tweens = got["tweens"]
    # Each shot drifts from its start, alternating push-in and pull-back.
    drift = [t for t in tweens if "transformOrigin" in (t[0] or {})]
    assert [(t[3], t[2]) for t in drift] == [("a", 0), ("b", 4), ("c", 8)]
    assert drift[0][1]["scale"] > drift[0][0]["scale"]
    assert drift[1][1]["scale"] < drift[1][0]["scale"]
    # Every incoming shot shows from its cut, every outgoing one hides by cut + 0.6.
    for incoming, outgoing, cut in (("b", "a", 4), ("c", "b", 8)):
        shown = [t for t in tweens if t[3] == incoming and t[1].get("autoAlpha") == 1]
        hidden = [t for t in tweens if t[3] == outgoing and t[1].get("autoAlpha") == 0]
        assert shown and all(t[2] == cut for t in shown), (kind, tweens)
        assert hidden and all(cut <= t[2] and t[2] + t[1]["duration"] <= cut + 0.61 for t in hidden)
        assert all(t[1].get("immediateRender") is False for t in hidden)
    if kind == "flash":
        flashes = [t for t in tweens if t[3] == "div"]
        assert [t[1]["opacity"] for t in flashes] == [0.92, 0, 0.92, 0]
        assert flashes[1][2] == 4 and flashes[3][2] == 8
    # The second line gives way to the third instead of stacking under it.
    assert got["caps"] == [[1, 1], [0, 3.7], [1, 5], [0, 6.2], [1, 6.5], [0, 8.2]]
    assert got["texts"] == ["one", "two", "three"]
    assert got["fade"] == [[1, 10.5, 1.5]]


@needs_node
def test_shots_without_times_take_them_from_the_bar_grid(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        "const tl = makeTl(8), cuts = JBFX.cutTimes(3, {to: 8});\n"
        "const p = JBFX.slides(tl, [makeEl('', 'a'), {el: makeEl('', 'b')}, makeEl('', 'c')],"
        " {to: 8});\n"
        "console.log(JSON.stringify({cuts, starts: p.map((s) => s.start),"
        " ends: p.map((s) => s.start + s.dur)}));\n",
        with_track=True,
    )
    assert got["starts"] == got["cuts"]
    assert got["ends"][-1] == 8


@needs_node
def test_cover_scale_keeps_a_turned_frame_covered(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        """
const W = 1920, H = 1080, a = Math.PI / 6;
const s = JBFX.coverScale(W, H, a, 1);
// Every corner of the frame must sit inside the layer turned by a and scaled by s.
const inside = [[1, 1], [1, -1], [-1, 1], [-1, -1]].every(([sx, sy]) => {
  const x = sx * W / 2, y = sy * H / 2;
  const u = x * Math.cos(-a) - y * Math.sin(-a), v = x * Math.sin(-a) + y * Math.cos(-a);
  return Math.abs(u) <= s * W / 2 + 1e-6 && Math.abs(v) <= s * H / 2 + 1e-6;
});
const el = makeEl("", "layer"), tl = makeTl(10);
JBFX.spin(el, tl, {turns: 1, duration: 10});
tl.seek(2.5);
console.log(JSON.stringify({s, inside, flat: JBFX.coverScale(W, H, 0, 1),
  zoomed: JBFX.coverScale(W, H, 0, 1.3), quarter: el.style.transform}));
""",
        with_track=False,
    )
    # The frame's long side, turned 30 degrees, must fit the layer's short side.
    analytic = (1920 / 1080) * 0.5 + 3**0.5 / 2
    assert got["s"] >= analytic - 1e-9 and got["inside"]
    assert got["flat"] == 1 and got["zoomed"] == 1.3
    assert got["quarter"].startswith("rotate(90deg)")


@needs_node
def test_count_up_and_scramble_read_their_text_from_t(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        """
const tl = makeTl(10), n = makeEl("0"), w = makeEl("HELLO WORLD");
JBFX.countUp(tl, n, {from: 0, to: 12000, start: 1, dur: 2, ease: "linear", prefix: "$"});
JBFX.scramble(tl, w, {start: 1, dur: 2});
const at = (t) => { tl.seek(t); return [n.textContent, w.textContent]; };
const mid = at(2), late = at(9), early = at(0), again = at(2);
const lerps = [JBFX.lerp(2, 4, 0.25), JBFX.clamp(3), JBFX.ease(2, "out"), JBFX.mix("#000",
  "#ffffff", 0.5), JBFX.fbm(1.3, 2.1, 4) === JBFX.fbm(1.3, 2.1, 4), JBFX.fbm(0.4) !== 0];
console.log(JSON.stringify({mid, late, early, again, lerps}));
""",
        with_track=False,
    )
    assert got["mid"][0] == "$6,000"
    assert got["late"] == ["$12,000", "HELLO WORLD"]
    assert got["early"] == ["$0", ""]
    assert got["again"] == got["mid"]  # a seek back shows the same frame again
    assert got["mid"][1] != "HELLO WORLD" and len(got["mid"][1]) <= len("HELLO WORLD")
    assert got["lerps"] == [2.5, 1, 1, "rgba(128,128,128,1)", True, True]


@needs_node
def test_timeline_helpers_place_their_tweens(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        """
const box = makeTl(12), bars = JBFX.letterbox(box, {at: 1, until: 5, dur: 0.8});
const par = makeTl(12), layers = [makeEl("", "back"), {el: makeEl("", "front"), depth: 1}];
JBFX.parallax(layers, par, {start: 2, duration: 6});
const kin = makeTl(12), title = makeEl("Hello big world", "title");
const parts = JBFX.kinetic(title, kin, {style: "pop", start: 1, dur: 4});
const kar = makeTl(12), lyric = makeEl("sing it loud", "lyric");
const words = JBFX.karaoke(lyric, kar, {times: [1, 1.5, {start: 2}]});
const line = title.children[0].children;
console.log(JSON.stringify({
  bars: bars.map((b) => [b.style.height, b.style.transformOrigin]),
  box: box.tweens.map((x) => [x[0].scaleY, x[1].scaleY, x[2], x[1].duration]),
  par: par.tweens.map((x) => [x[3], x[0].x, x[1].x, x[0].scale, x[1].scale, x[2]]),
  parts: parts.map((p) => p.textContent).join(""), words: line.length,
  spaces: line.filter((n) => n.textContent === " ").length,
  kin: kin.tweens.map((x) => [x[2], x[1].stagger, x[1].autoAlpha, x[3]]),
  kar: kar.tweens.map((x) => [x[3], x[2], x[1].color || null]),
  dim: words.map((w) => w.style.opacity),
}));
""",
        with_track=False,
    )
    # 2.39:1 inside 16:9 leaves (1080 - 1920 / 2.39) / 2 px top and bottom.
    assert got["bars"] == [["138.3px", "50% 0%"], ["138.3px", "50% 100%"]]
    assert got["box"] == [[0, 1, 1, 0.8], [1, 0, 5, 0.8]]
    (back, front) = got["par"]
    assert [back[0], front[0]] == ["back", "front"]
    assert back[5] == front[5] == 2
    # The nearer layer travels further, and both are scaled to keep their edges off screen.
    assert front[2] - front[1] > back[2] - back[1] > 0
    assert front[3] >= 1 + (front[2] - front[1]) / 1920 and back[3] > 1
    assert front[4] > front[3]
    assert got["parts"] == "Hellobigworld"
    assert got["words"] == 5 and got["spaces"] == 2  # three words, the spaces kept between
    assert got["kin"] == [[1, 0.035, 1, None], [4.5, None, 0, "title"]]
    lit = [x for x in got["kar"] if x[2]]
    assert [x[1] for x in lit] == [1, 1.5, 2]
    assert all(x[2] == "#ffd84a" for x in lit)
    assert got["dim"] == ["0.6", "0.6", "0.6"]


SHAKE = """
const tl = makeTl(8), a = makeEl("", "a"), b = makeEl("", "b"), c = makeEl("", "c");
JBFX.shake(a, tl, {at: [1, 3], seed: 1});
JBFX.shake(b, tl, {at: [1, 3], seed: 1});
JBFX.shake(c, tl, {at: [1, 3], seed: 2});
const seen = (t) => { tl.seek(t); return [a, b, c].map((e) => e.style.translate + " " +
  e.style.rotate); };
const first = seen(1.1), mid = [seen(3.05), seen(0.5), seen(2.9)], again = seen(1.1);
console.log(JSON.stringify({first, again, mid}));
"""


@needs_node
def test_shake_is_seeded_and_dies_away(tmp_path: Path) -> None:
    got = _run(tmp_path, SHAKE, with_track=False)
    a, b, c = got["first"]
    assert a == b and a != c  # the same seed shakes the same, another seed differently
    assert got["again"] == got["first"]  # a seek back lands on the same offset
    assert a != "0.00px 0.00px 0.000deg"
    still = "0.00px 0.00px 0.000deg"
    assert got["mid"][1] == [still] * 3  # before the first hit
    assert got["mid"][2] == [still] * 3  # the first hit has died away


GLITCH = r"""
const run = (seed) => {
  const tl = makeTl(12), shots = ["a", "b", "c"].map((id) => makeEl("", id));
  JBFX.slides(tl, shots, {to: 12, transition: "glitch", duration: 0.6, seed});
  // The state of the filters the shots use now: an unused one may hold any old values.
  const at = (t) => {
    tl.seek(t);
    const used = shots.map((s) => s.style.filter).join("|"), defs = document.body.children[0];
    const live = defs.children[0].children.filter((f) => used.includes("#" + f.attrs.id + ")"));
    return (used + live.map((f) => svgState(f)).join("")).replace(/jbfx-f\d+/g, "#");
  };
  const first = at(4.1), other = [at(8.2), at(1), at(3.9)], again = at(4.1);
  const hit = shots.map((s) => s.style.filter);
  at(6);
  return {first, again, hit, calm: shots.map((s) => s.style.filter)};
};
const one = run(1), two = run(2);
console.log(JSON.stringify({same: one.first === one.again, seeded: one.first !== two.first,
  calm: one.calm, hit: one.hit}));
"""


@needs_node
def test_glitch_cuts_are_seeded_and_pure_in_t(tmp_path: Path) -> None:
    got = _run(tmp_path, GLITCH, with_track=False)
    assert got["same"] and got["seeded"]
    assert got["calm"] == ["none", "none", "none"]  # between cuts nothing is filtered
    # Just after the cut at 4 s the incoming shot glitches; the others are left alone.
    assert got["hit"][0] == "none" and got["hit"][1].startswith("url(#jbfx-f")
    assert got["hit"][2] == "none"


@needs_node
def test_transitions_take_turns_from_a_list(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        "const tl = makeTl(12), shots = ['a', 'b', 'c', 'd'].map((id) => makeEl('', id));\n"
        "const p = JBFX.slides(tl, shots, {to: 12, transition: ['whip', 'iris']});\n"
        "tl.seek(3.3);\n"
        "const whip = shots.map((s) => s.style.filter);\n"
        "tl.seek(6.2);\n"
        "console.log(JSON.stringify({kinds: p.slice(1).map((s) => s.kind), whip,"
        " mask: shots[2].style.maskImage, x: tl.tweens.filter((t) => 'x' in t[1] &&"
        " t[1].ease === 'expo.inOut').map((t) => [t[3], t[2]])}));\n",
        with_track=False,
    )
    assert got["kinds"] == ["whip", "iris", "whip"]
    assert got["x"] == [["b", 3], ["a", 3], ["d", 9], ["c", 9]]
    assert got["whip"][0].startswith("url(") and got["whip"][1].startswith("url(")
    assert got["mask"].startswith("radial-gradient(")


@needs_node
def test_react_follows_the_tracks_level_at_the_seeked_time(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        """
const tl = makeTl(8), s = makeEl("", "s"), g = makeEl("", "g"), o = makeEl("", "o");
JBFX.react(s, tl, {prop: "scale", band: "bass", amount: 0.1});
JBFX.react(g, tl, {prop: "brightness", band: "high"});
JBFX.react(o, tl, {prop: "opacity", band: "level"});
const rows = [];
for (const t of [2.0, 5.3, 1.25, 3.5, 2.0]) {
  tl.seek(t);
  rows.push({t, scale: s.style.scale, want: (1 + JBFX.band(t, "bass") * 0.1).toFixed(4),
    filter: g.style.filter,
    wantF: "brightness(" + (1 + JBFX.band(t, "high") * 0.35).toFixed(3) + ")",
    op: o.style.filter, wantO: "opacity(" + (0.4 + JBFX.band(t, "level") * 0.6).toFixed(3) + ")",
    bass: JBFX.band(t, "bass")});
}
console.log(JSON.stringify(rows));
""",
        with_track=True,
    )
    for row in got:
        assert row["scale"] == row["want"], row
        assert row["filter"] == row["wantF"], row
        assert row["op"] == row["wantO"], row
    # The kicks fall on the half seconds: on one the bass is up, a quarter beat later it is not.
    on_kick, between = got[0]["bass"], got[2]["bass"]
    assert on_kick > between
    assert got[0]["scale"] != got[2]["scale"]
    assert got[0] == got[-1]  # a seek back reads the same frame


@needs_node
def test_finish_and_focus_helpers_compose_their_filters(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        """
const tl = makeTl(8), e = makeEl("", "pic");
e.style.filter = "contrast(1.1)";
const url = JBFX.grade(e, {look: "noir", strength: 0});
JBFX.focusPull(e, tl, {from: 10, to: 0, start: 1, dur: 2});
JBFX.chromatic(e, tl, {at: [5], amount: 10});
const at = (t) => { tl.seek(t); return [e.style.filter, e.style.scale]; };
const before = at(0.5), mid = at(2), after = at(3.5), hit = at(5.05), later = at(7);
const defs = document.body.children[0].children[0], grade = defs.children[0];
log.length = 0;
const ctx = makeCanvas(640, 360).getContext();
JBFX.bloom(ctx, {strength: 0.5});
console.log(JSON.stringify({url, before, mid, after, hit, later,
  table: grade.children[1].children[0].attrs.tableValues, sat: grade.children[0].attrs.values,
  bloom: log.filter((x) => x[0] === "drawImage" || x[1] === "filter").length}));
""",
        with_track=False,
    )
    url = got["url"]
    assert got["before"] == [f"contrast(1.1) {url} blur(10.00px)", "1.0300"]
    assert got["mid"][0] == f"contrast(1.1) {url} blur(5.00px)"
    assert got["after"] == [f"contrast(1.1) {url}", "1.0000"]
    assert got["hit"][0].startswith(f"contrast(1.1) {url} url(#jbfx-f")
    assert got["later"] == got["after"]
    # At strength 0 a look leaves the picture alone.
    assert got["table"] == "0 0.25 0.5 0.75 1" and got["sat"] == "1"
    assert got["bloom"] == 2


@needs_node
def test_hue_cycle_and_react_on_one_element_both_show(tmp_path: Path) -> None:
    """Both through the per-element filter, so neither clobbers the other, and react's
    opacity a filter that multiplies with a fade's own opacity instead of replacing it."""
    got = _run(
        tmp_path,
        """
const tl = makeTl(8), e = makeEl("", "e");
e.style.opacity = "0.5";  // where a fade has got to
JBFX.hueCycle(e, tl, {period: 4, start: 0, duration: 8});
JBFX.react(e, tl, {prop: "brightness", band: "bass"});
JBFX.react(e, tl, {prop: "opacity", band: "level"});
const at = (t) => { tl.seek(t); return [e.style.filter, e.style.opacity,
  "brightness(" + (1 + JBFX.band(t, "bass") * 0.35).toFixed(3) + ")",
  "opacity(" + (0.4 + JBFX.band(t, "level") * 0.6).toFixed(3) + ")"]; };
console.log(JSON.stringify({mid: at(2), again: at(6), back: at(2)}));
""",
        with_track=True,
    )
    for f, opacity, bright, op in (got["mid"], got["again"]):
        assert f.startswith("hue-rotate("), f
        assert bright in f and op in f, f
        assert opacity == "0.5"  # left to the fade
    assert got["mid"][0].startswith("hue-rotate(180.00deg) saturate(1)")
    assert got["again"][0].startswith("hue-rotate(540.00deg)")
    assert got["back"] == got["mid"]


@needs_node
def test_a_zoom_cut_on_a_bare_picture_and_kinetic_blur_compose_their_filters(
    tmp_path: Path,
) -> None:
    got = _run(
        tmp_path,
        """
const tl = makeTl(12), shots = ["a", "b", "c"].map((id) => makeEl("", id));
JBFX.slides(tl, shots, {to: 12, transition: "zoom", duration: 0.6, kenBurns: false});
JBFX.hueCycle(shots[1], tl, {period: 12});
const kin = makeTl(8), title = makeEl("Hi", "title");
const parts = JBFX.kinetic(title, kin, {style: "blur", start: 1});
JBFX.react(parts[0], kin, {prop: "glow", band: "level"});
const cut = (t) => { tl.seek(t); return shots.map((s) => s.style.filter); };
const word = (t) => { kin.seek(t); return parts.map((p) => p.style.filter); };
console.log(JSON.stringify({during: cut(4.2), after: cut(6), w0: word(1), w1: word(3),
  filters: tl.tweens.filter((x) => "filter" in x[1] || "filter" in (x[0] || {})).length
    + kin.tweens.filter((x) => "filter" in x[1]).length}));
""",
        with_track=False,
    )
    assert got["filters"] == 0  # nothing GSAP tweens writes a filter any more
    a, b, _ = got["during"]
    assert "blur(" in a  # going out
    assert "hue-rotate(" in b and "blur(" in b  # coming in, its hue kept
    assert "blur(" not in got["after"][1] and "hue-rotate(" in got["after"][1]
    assert got["w0"][0].startswith("blur(12.00px)") and "drop-shadow(" in got["w0"][0]
    assert got["w1"] == ["drop-shadow(0 0 " + got["w1"][0].split("drop-shadow(0 0 ")[1], "none"]


@needs_node
def test_slides_turns_the_first_shot_on_like_every_other(tmp_path: Path) -> None:
    # A page that hid every shot in CSS for slides to bring in opened on 7.5 s of black: slides
    # turned on shots 2..n at their cuts but never the first (2026-12-17).
    got = _run(
        tmp_path,
        """
const at0 = makeTl(12), late = makeTl(12);
JBFX.slides(at0, ["a", "b"].map((id) => makeEl("", id)), {to: 12, kenBurns: false});
JBFX.slides(late, [{el: makeEl("", "a"), start: 2, dur: 4}, {el: makeEl("", "b"), start: 6,
  dur: 6}], {kenBurns: false});
const first = (tl) => tl.tweens.filter((t) => t[3] === "a" && t[1].autoAlpha === 1)
  .map((t) => [t[0].autoAlpha, t[2]]);
console.log(JSON.stringify({at0: first(at0), late: first(late)}));
""",
        with_track=False,
    )
    # From frame 0 a from-state of 0 would still render black there, so it is on from 0 to 1.
    assert got["at0"] == [[1, 0]]
    assert got["late"] == [[0, 2]]


@needs_node
def test_a_duration_helper_takes_dur_and_a_scale_written_as_a_zoom(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        """
const kb = makeTl(140), par = makeTl(12), same = makeTl(12);
JBFX.kenBurns(makeEl("", "k1"), kb, {start: 0, dur: 7.5, zoom: 1.09});
JBFX.kenBurns(makeEl("", "k2"), kb, {start: 7.5, duration: 4, zoom: 0.06});
JBFX.parallax([makeEl("", "back"), makeEl("", "front")], par, {zoom: 1.05});
JBFX.parallax([makeEl("", "back"), makeEl("", "front")], same, {zoom: 0.05});
console.log(JSON.stringify({
  kb: kb.tweens.map((x) => [x[3], x[2], x[1].duration, x[1].scale]),
  par: par.tweens.map((x) => x[1].scale), same: same.tweens.map((x) => x[1].scale),
}));
""",
        with_track=False,
    )
    assert got["kb"] == [["k1", 0, 7.5, 1.09], ["k2", 7.5, 4, 1.1]]
    assert got["par"] == got["same"]


@needs_node
def test_captions_clear_a_letterbox_placed_before_or_after_them(tmp_path: Path) -> None:
    # At 8% up, a 2.39:1 bar (138.3 px of 1080) covered the lower half of every line.
    got = _run(
        tmp_path,
        """
const tl = makeTl(12);
const before = JBFX.captions(tl, [{text: "one", start: 1, dur: 2}]);
const bottom0 = before[0].el.style.cssText.match(/bottom:([^;]+)/)[1];
JBFX.letterbox(tl, {ratio: 2.39});
const after = JBFX.captions(tl, [{text: "two", start: 4, dur: 2}]);
const own = JBFX.captions(tl, [{text: "three", start: 7, dur: 2}], {bottom: "3%"});
JBFX.letterbox(tl, {ratio: 2.39});
console.log(JSON.stringify({bottom0, lifted: before[0].el.style.bottom,
  after: after[0].el.style.cssText.match(/bottom:([^;]+)/)[1],
  own: own[0].el.style.cssText.match(/bottom:([^;]+)/)[1], ownLater: own[0].el.style.bottom}));
""",
        with_track=False,
    )
    assert got["bottom0"] == "86.4px"
    assert got["lifted"] == got["after"] == "165.3px"
    # A page that places its own captions keeps them where it put them.
    assert got["own"] == "3%" and got.get("ownLater") is None


@needs_node
def test_a_shot_names_its_own_transition_dip_and_morph_among_them(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        """
const tl = makeTl(12), shots = ["a", "b", "c", "d"].map((id) => makeEl("", id));
const p = JBFX.slides(tl, [shots[0], {el: shots[1], transition: "dip"},
  {el: shots[2], transition: "morph"}, shots[3]], {to: 12, kenBurns: false, transition: "push"});
const dip = tl.tweens.filter((t) => t[3] === "div" && "opacity" in t[1])
  .map((t) => [t[0].opacity, t[1].opacity, t[2]]);
const at = (t) => { tl.seek(t); return shots.map((s) => s.style.filter || ""); };
console.log(JSON.stringify({kinds: p.slice(1).map((s) => s.kind), dip, mid: at(6.4),
  calm: at(7.5)}));
""",
        with_track=False,
    )
    assert got["kinds"] == ["dip", "morph", "push"]
    # Into black over the half before the cut at 3 s, out of it over the half after.
    assert got["dip"] == [[0, 1, 2.6], [1, 0, 3]]
    # Mid-morph both shots warp; off the cut nothing is filtered.
    assert [f.startswith("url(#jbfx-f") for f in got["mid"]] == [False, True, True, False]
    assert not any(f.startswith("url(") for f in got["calm"])


@needs_node
def test_slides_takes_a_container_of_shots_timed_by_cuts(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        """
const tl = makeTl(8), box = makeEl("", "shots");
for (const id of ["a", "b", "c"]) box.appendChild(makeEl("", id));
const p = JBFX.slides(tl, box, {to: 8, kenBurns: false,
  cuts: [0, {start: 2, transition: "flash"}, 5]});
let missed = "";
try { JBFX.slides(makeTl(8), makeEl("", "empty")); } catch (e) { missed = e.message; }
console.log(JSON.stringify({p: p.map((s) => [s.el.id, s.start, s.dur, s.kind]), missed}));
""",
        with_track=False,
    )
    assert got["p"] == [["a", 0, 2, "crossfade"], ["b", 2, 3, "flash"], ["c", 5, 3, "crossfade"]]
    assert got["missed"].startswith("slides: no shots")


@needs_node
def test_fade_in_end_card_and_a_shot_long_ken_burns(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        """
const tl = makeTl(10);
JBFX.fadeIn(tl, {duration: 2});
JBFX.endCard(tl, makeEl("The End", "end"), {dur: 3});
const shot = makeEl("", "shot"), pic = makeEl("", "pic");
shot.getAttribute = (k) => ({"data-start": "4", "data-duration": "2.5"}[k] ?? null);
pic.getAttribute = () => null;
pic.parentNode = shot;
JBFX.kenBurns(pic, tl, {});
console.log(JSON.stringify(tl.tweens.map((t) => [t[3], t[2], t[1].duration])));
""",
        with_track=False,
    )
    assert got == [["div", 0, 2], ["end", 7, 1], ["pic", 4, 2.5]]


@needs_node
def test_lyrics_are_captions_timed_from_the_sung_lines(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        """
JBAudio.lyrics = [{text: "Neon rain", section: "verse", start: 1, end: 2.5},
  {text: "More than human", section: "Chorus 2", start: 3, end: 5}];
const tl = makeTl(8);
const all = JBFX.lyrics(tl), chorus = JBFX.lyrics(makeTl(8), {sections: ["chorus"]});
console.log(JSON.stringify({all: all.map((l) => [l.el.children[0].textContent, l.start, l.dur]),
  chorus: chorus.length}));
""",
        with_track=True,
    )
    assert got["all"] == [["Neon rain", 0.85, 3.15], ["More than human", 2.85, 3.65]]
    assert got["chorus"] == 1


# ---- jb_gl.js: the WebGL shader cuts appended to the library

# A WebGL context that answers every call and records the ones that draw, and a DOM just big
# enough to place two pictures: each shot fills a 640x360 frame and holds one 1600x900 img.
GL_STUB = r"""
class WebGLRenderingContext {}
global.WebGLRenderingContext = WebGLRenderingContext;
const glLog = [], sources = [], glCanvases = [];
let uploads = 0, locs = 0;
function makeGl(canvas) {
  glCanvases.push(canvas);
  const quiet = new Set(["createShader", "shaderSource", "compileShader", "attachShader",
    "createProgram", "bindAttribLocation", "linkProgram", "createBuffer", "bindBuffer",
    "bufferData", "createTexture", "texParameteri", "enableVertexAttribArray",
    "vertexAttribPointer", "activeTexture", "bindTexture"]);
  return new Proxy(Object.create(WebGLRenderingContext.prototype), {
    get(t, k) {
      if (k === "canvas") return canvas;
      if (typeof k === "string" && /^[A-Z0-9_]+$/.test(k)) return k;
      if (k === "getShaderParameter" || k === "getProgramParameter") return () => true;
      if (k === "getUniformLocation") return (p, n) => { locs++; return n; };
      if (k === "texImage2D") return (...a) => {
        uploads++;
        sources.push(a[5].tagName === "CANVAS" ? [a[5].width, a[5].height] : a[5].tagName);
      };
      if (k === "getError") return () => "NO_ERROR";
      if (quiet.has(k)) return () => ({});
      return (...a) => { glLog.push([k, ...a.map((v) => (v && typeof v === "object" &&
        v.length > 1 ? Array.from(v).map(r) : r(v)))]); };
    },
  });
}
// Each surface's 2D context: what it is handed to show, the shared frame or a picture.
const c2Log = [];
function make2d(canvas) {
  return new Proxy({canvas}, {
    get(t, k) {
      if (k in t) return t[k];
      return (...a) => { c2Log.push([k, ...a.map((v) => (v && v.tagName ? v.tagName : r(v)))]); };
    },
    set(t, k, v) { c2Log.push(["set", k, r(v)]); return true; },
  });
}
const rect = (x, y, w, h) => ({left: x, top: y, width: w, height: h, right: x + w, bottom: y + h});
global.getComputedStyle = (e) => ({zIndex: "auto", objectFit: e.fit || "fill",
  objectPosition: "50% 50%"});
const host = makeEl("", "host");
host.insertBefore = (c, before) => {
  // As the DOM does, a node put before itself stays where it is.
  if (before === c) before = host.children[host.children.indexOf(c) + 1] || null;
  const kids = host.children.filter((x) => x !== c), at = kids.indexOf(before);
  if (at < 0) kids.push(c); else kids.splice(at, 0, c);
  host.children = kids;
  c.parentNode = host;
};
function shot(id) {
  const pic = {tagName: "IMG", complete: true, naturalWidth: 1600, naturalHeight: 900,
    offsetWidth: 640, offsetHeight: 360, fit: "cover", getBoundingClientRect: () => rect(0, 0, 640,
    360)};
  const s = makeEl("", id);
  pic.parentNode = s;
  s.parentNode = host;
  host.children.push(s);
  Object.defineProperty(s, "nextSibling", {get: () => host.children[host.children.indexOf(s) + 1]
    || null});
  s.querySelector = () => pic;
  s.getBoundingClientRect = () => rect(0, 0, 640, 360);
  return s;
}
const realCreate = document.createElement;
document.createElement = (tag) => {
  if (tag !== "canvas") return realCreate(tag);
  const c = {tagName: "CANVAS", width: 0, height: 0, style: {}, on: {}};
  c.addEventListener = (name, fn) => { c.on[name] = fn; };
  c.getContext = (kind) => (kind === "webgl" ? makeGl(c) : kind === "2d" ? make2d(c) : null);
  c.getBoundingClientRect = () => rect(0, 0, 640, 360);
  return c;
};
host.clientWidth = 640;
host.clientHeight = 360;
"""


@needs_node
def test_gl_cuts_fall_back_to_a_crossfade_without_webgl(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        """
const tl = makeTl(12), shots = ["a", "b", "c"].map((id) => makeEl("", id));
const p = JBFX.slides(tl, [shots[0], {el: shots[1], transition: "gl:CrossWarp"}, shots[2]],
  {to: 12, kenBurns: false, transition: "gl:InkBleed"});
const hand = makeTl(4), done = JBFX.glCut(hand, makeEl("", "x"), makeEl("", "y"), {start: 1});
console.log(JSON.stringify({kinds: p.map((s) => s.kind), done,
  hand: hand.tweens.map((t) => [t[3], t[1].autoAlpha, t[2], t[1].duration])}));
""",
        with_track=False,
    )
    assert got["kinds"][1:] == ["crossfade", "crossfade"]
    assert got["done"] is False
    assert got["hand"] == [["y", 1, 1, 1], ["x", 0, 1, 1]]


@needs_node
def test_a_gl_cut_draws_only_inside_its_cut_and_the_same_frame_every_visit(
    tmp_path: Path,
) -> None:
    got = _run(
        tmp_path,
        GL_STUB
        + """
const tl = makeTl(12), shots = ["a", "b", "c"].map(shot);
const p = JBFX.slides(tl, [shots[0], {el: shots[1], transition: "gl:crosswarp"},
  {el: shots[2], transition: "gl:NoSuchCut"}], {to: 12, kenBurns: false, duration: 1});
const cv = host.children.find((c) => c.tagName === "CANVAS");
function frame(t) {
  glLog.length = 0;
  tl.seek(t);
  return JSON.stringify([cv.style.display, glLog]);
}
const first = frame(4.5);
for (const t of [9, 4.2, 0.5, 4.99, 5.01]) frame(t);
const again = frame(4.5);
const prog = JSON.parse(first)[1].filter((c) => c[0] === "uniform1f" && c[1] === "progress");
const box = JSON.parse(first)[1].filter((c) => c[0] === "uniform4fv" && c[1] === "u_fromBox");
console.log(JSON.stringify({kinds: p.map((s) => s.kind), same: first === again,
  shown: [4.5, 3.9, 5.2, 9].map((t) => JSON.parse(frame(t))[0]), prog, box, uploads,
  vis: tl.tweens.filter((x) => x[2] >= 4 && x[2] < 6).map((x) => [x[3], x[1].autoAlpha, x[2]])}));
""",
        with_track=False,
        issues=True,
    )
    assert got["kinds"] == ["crossfade", "gl:crosswarp", "crossfade"]
    assert got["same"]
    assert got["shown"] == ["block", "none", "none", "none"]
    assert got["prog"] == [["uniform1f", "progress", 0.5]]
    # A 16:9 picture covering a 16:9 frame lands exactly on it.
    assert got["box"] == [["uniform4fv", "u_fromBox", [0, 0, 640, 360]]]
    # Two stills, each uploaded once however many frames draw them.
    assert got["uploads"] == 2
    # Under the canvas it is a hard cut: b on at its cut, a off once the shader is done.
    assert got["vis"] == [["b", 1, 4], ["a", 0, 4.999]]


@needs_node
def test_gl_cuts_on_one_canvas_each_draw_and_place_a_letterboxed_picture(tmp_path: Path) -> None:
    # Two glCuts over one host share its canvas: each must draw in its own window, which a
    # loop per cut broke (the later loop hid what the earlier had drawn). The second scene is
    # square, its 16:9 picture contained, so the picture sits 140 px down inside its box.
    got = _run(
        tmp_path,
        GL_STUB
        + """
const tl = makeTl(10), a = shot("a"), b = shot("b"), c = shot("c");
const sq = c.querySelector();
sq.fit = "contain";
sq.offsetHeight = 640;
sq.getBoundingClientRect = () => rect(0, 0, 640, 640);
c.getBoundingClientRect = () => rect(0, 0, 640, 640);
JBFX.glCut(tl, a, b, {name: "CrossWarp", start: 2, duration: 1});
JBFX.glCut(tl, b, c, {name: "BurnThrough", start: 6, duration: 1,
  params: {burnColor: "#ff8800"}});
const cv = host.children.filter((x) => x.tagName === "CANVAS");
const order = host.children.map((x) => x.id || x.tagName);
function at(t) { glLog.length = 0; tl.seek(t); return [cv[0].style.display, glLog.slice()]; }
const first = at(2.5), second = at(6.5);
const pick = (log, name) => log.filter((x) => x[1] === name).map((x) => x.slice(2));
console.log(JSON.stringify({order, canvases: cv.length, shown: [first[0], second[0], at(4)[0]],
  firstDrew: first[1].some((x) => x[0] === "drawArrays"), toBox: pick(second[1], "u_toBox"),
  toClip: pick(second[1], "u_toClip"), burn: pick(second[1], "burnColor")}));
""",
        with_track=False,
    )
    assert got["canvases"] == 1
    # The second cut brought a later shot, so the canvas moved after it, over all three.
    assert got["order"] == ["a", "b", "c", "CANVAS"]
    assert got["shown"] == ["block", "block", "none"]
    assert got["firstDrew"]
    assert got["toBox"] == [[[0, 140, 640, 360]]]
    assert got["toClip"] == [[[0, 0, 640, 640]]]
    assert got["burn"] == [[1, 0.533, 0]]


def test_every_gl_transition_declares_what_it_reads() -> None:
    # A uniform the runner never sets reads 0 and breaks the shader quietly, so each one a
    # shader declares must have a type and a default; one the source lacks is a typo.
    src = (Path(ad.__file__).parent / "jb_gl.js").read_text()
    rows = re.findall(
        r"^    (\w+): \{ by: \"[^\"]+\", ms: (\d+), types: (\{.*?\}), params: (\{.*?\}),\n"
        r"      glsl: (\".*\") \},$",
        src,
        re.M,
    )
    assert len(rows) >= 25
    for name, ms, types, params, glsl in rows:
        code = json.loads(glsl)
        declared = {n: ty for ty, n in re.findall(r"uniform\s+(\w+)\s+(\w+)\s*;", code)}
        assert json.loads(types) == declared, name
        assert set(json.loads(params)) == set(declared), name
        assert re.search(r"vec4 transition\s*\(\s*vec2", code) and "sampler2D" not in code, name
        assert int(ms) <= 700, name
        # The runner's own names: a shader redefining one would not compile and crossfade.
        assert not re.search(r"\bu_\w+|\b(getFromColor|getToColor)\s*\(\s*vec2\s+\w+\)\s*\{", code)
        assert not re.search(r"uniform\s+\w+\s+(progress|ratio)\b", code), name


def test_the_gl_shaders_ship_inside_the_library() -> None:
    js = ad.jb_fx_js()
    here = Path(ad.__file__).parent
    assert js.startswith((here / "jb_fx.js").read_bytes())
    assert js.endswith((here / "jb_gl.js").read_bytes())
    assert b"gl-transitions contributors" in js
    # The shaders are source text; the cap is there so the catalog grows on purpose.
    assert len((here / "jb_gl.js").read_bytes()) < 100_000


@needs_node
def test_a_shader_look_rides_its_hits_and_a_style_holds(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        GL_STUB
        + """
const tl = makeTl(6), a = shot("a"), b = shot("b");
const hit = JBFX.shaderLook(a, tl, {look: "shockwave", at: [1, 3], decay: 0.5});
const style = JBFX.shaderLook([b], tl, {look: "halftone", amount: 0.7});
const none = JBFX.shaderLook(a, tl, {look: "noSuchLook"});
const cv = (e) => e.children.find((x) => x.tagName === "CANVAS");
function at(t) {
  glLog.length = 0;
  tl.seek(t);
  const k = glLog.filter((x) => x[0] === "uniform1f" && x[1] === "u_k").map((x) => x[2]);
  return JSON.stringify([cv(a).style.display, cv(b).style.display, k]);
}
const first = at(1.2);
for (const t of [5, 0.4, 3.1, 1.19]) at(t);
console.log(JSON.stringify({hit, style, none, same: first === at(1.2),
  frames: [0.5, 1.2, 2, 3.25].map((t) => JSON.parse(at(t)))}));
""",
        with_track=False,
        issues=True,
    )
    assert got["hit"] is True and got["style"] is True and got["none"] is False
    assert got["same"]
    # Between hits the shot shows bare; on one, the look at (1 - since/decay)^2; the style
    # look draws every frame at its amount.
    assert got["frames"] == [
        ["none", "block", [0.7]],
        ["block", "block", [0.36, 0.7]],
        ["none", "block", [0.7]],
        ["block", "block", [0.25, 0.7]],
    ]


@needs_node
def test_shader_looks_leave_the_picture_alone_without_webgl(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        "console.log(JSON.stringify([JBFX.shaderLook(makeEl('', 'a'), makeTl(4), {}),"
        " JBFX.shaderLooks]));",
        with_track=False,
    )
    assert got[0] is False
    assert set(got[1]) >= {"shockwave", "zoomBlur", "rgbSplit", "glitch", "halftone", "crt"}


@needs_node
def test_a_shader_look_skips_bare_pictures_and_hidden_shots(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        GL_STUB
        + """
const tl = makeTl(6), a = shot("a"), bare = a.querySelector();
const onBare = JBFX.shaderLook(bare, tl, {look: "crt"});
const viaList = JBFX.shaderLook([{el: a}], tl, {look: "crt", amount: 0.5});
const cv = a.children.find((x) => x.tagName === "CANVAS");
tl.seek(1);
const shown = cv.style.display;
a.style.visibility = "hidden";
tl.seek(2);
console.log(JSON.stringify({onBare, viaList, shown, hidden: cv.style.display,
  hostCanvases: host.children.filter((x) => x.tagName === "CANVAS").length}));
""",
        with_track=False,
    )
    assert got == {
        "onBare": False,
        "viaList": True,
        "shown": "block",
        "hidden": "none",
        "hostCanvases": 0,
    }


@needs_node
def test_lyric_presets_land_words_on_beats_and_sweep_a_fill(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        """
const kin = makeTl(12), title = makeEl("one two three", "t");
const parts = JBFX.kinetic(title, kin, {style: "stomp", start: 1, on: "beat"});
const flip = makeTl(12), card = makeEl("turn me", "c");
JBFX.kinetic(card, flip, {style: "flip"});
const lt = makeTl(12), ln = makeEl("far too many words for two beats here", "x");
JBFX.kinetic(ln, lt, {style: "stomp", start: 1, on: "beat", until: 2.5});
const kar = makeTl(8), lyric = makeEl("sing it", "l");
const words = JBFX.karaoke(lyric, kar, {style: "sweep", times: [1, 2], last: 1});
function fill(t) { kar.seek(t); return words.map((w) => w.style.backgroundImage); }
const caps = makeTl(12), own = makeEl("", "own");
const lines = JBFX.captions(caps, [{text: "hey now", start: 2, dur: 3}, {el: own, start: 6,
  dur: 2}], {kinetic: "drop"});
console.log(JSON.stringify({
  stomp: kin.tweens.map((x) => [x[2], x[0].scale, x[1].scale]), n: parts.length,
  flip: flip.tweens.map((x) => [x[0].rotationY, x[0].transformPerspective, x[1].stagger]),
  long: lt.tweens.map((x) => [x[2], x[1].stagger]),
  fills: [0.5, 1.5, 2.5, 9].map(fill), clip: words[0].style.backgroundClip,
  caps: caps.tweens.filter((x) => x[0].yPercent !== undefined).map((x) => [x[2], x[0].yPercent]),
}));
""",
        with_track=False,
    )
    # Without a track the beat grid is 120 BPM: one word on each half second from 1 s.
    assert got["stomp"] == [[1, 2.6, 1], [1.5, 2.6, 1], [2, 2.6, 1]] and got["n"] == 3
    assert got["flip"] == [[90, 700, 0.06]]
    # Seven words cannot land a beat each before the line goes: they stagger in instead.
    assert got["long"] == [[1, 0.12]]
    g = "linear-gradient(90deg, #ffd84a {0}%, #ffffff {0}%)"
    assert got["fills"] == [
        [g.format("0.0"), g.format("0.0")],
        [g.format("50.0"), g.format("0.0")],
        [g.format("100.0"), g.format("50.0")],
        [g.format("100.0"), g.format("100.0")],
    ]
    assert got["clip"] == "text"
    assert got["caps"] == [[2, -160]]


@needs_node
def test_beat_cut_tricks_punch_stutter_and_montage(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        """
const tl = makeTl(12), pic = makeEl("", "pic");
JBFX.zoomPunch(pic, tl, {at: [2], decay: 0.5, amount: 0.1});
JBFX.stutter(pic, tl, {at: [5], len: 0.4, rate: 10, seed: 3});
function look(t) { tl.seek(t); return [pic.style.scale, pic.style.translate, pic.style.filter]; }
const firstPunch = JSON.stringify(look(2.25)), firstStutter = JSON.stringify(look(5.15));
for (const t of [9, 5.05, 2.1, 0]) look(t);
const imgs = ["a.png", "b.png", "c.png"].map((src) => {
  const box = makeEl("", src), im = makeEl("", "img");
  im.tagName = "IMG";
  im.src = src;
  box.querySelector = () => im;
  return box;
});
const mon = makeTl(12);
const cells = JBFX.montage(mon, imgs, {layout: "2x2", start: 4, dur: 4});
console.log(JSON.stringify({
  punch: JSON.parse(firstPunch), stutter: JSON.parse(firstStutter),
  same: firstPunch === JSON.stringify(look(2.25)) && firstStutter === JSON.stringify(look(5.15)),
  rest: look(3), srcs: cells.map((c) => c.children[0].src),
  pops: mon.tweens.filter((x) => x[0].scale === 1.15).map((x) => x[2]),
  frame: mon.tweens.filter((x) => x[1].duration === 0.001).map((x) => [x[2], x[1].autoAlpha]),
}));
""",
        with_track=False,
    )
    # A quarter of a 0.5 s decay in: (1 - 0.5)^2 of the punch.
    assert got["punch"][0] == "1.0250" and got["punch"][2].startswith("brightness(1.0")
    assert got["stutter"][1] != "0.00px 0.00px" and got["same"]
    assert got["rest"] == ["1.0000", "0.00px 0.00px", "none"]
    assert got["srcs"] == ["a.png", "b.png", "c.png", "a.png"]
    # Cells pop in on the 120 BPM beats from the montage's start.
    assert got["pops"] == [4, 4.5, 5, 5.5]
    assert got["frame"] == [[4, 1], [8, 0]]


def test_the_mirror_looks_are_listed() -> None:
    src = (Path(ad.__file__).parent / "jb_gl.js").read_text()
    for name in ("mirror", "mirrorV", "quad"):
        assert re.search(rf"^    {name}: \[\"style\"", src, re.M), name


@needs_node
def test_a_montage_with_more_cells_than_beats_fills_in_order(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        """
const box = makeEl("", "p"), im = makeEl("", "img");
im.tagName = "IMG";
im.src = "a.png";
box.querySelector = () => im;
const pop = (tl) => tl.tweens.filter((x) => x[0].scale === 1.15).map((x) => x[2]);
const bars = makeTl(12), flat = makeTl(12);
JBFX.montage(bars, [box], {layout: "2x2", start: 0, dur: 4, on: "bar"});
JBFX.montage(flat, [box], {layout: "split", start: 3, dur: 2, on: null});
console.log(JSON.stringify({bars: pop(bars), flat: pop(flat)}));
""",
        with_track=False,
    )
    # Bars at 0 and 2 s (120 BPM): cells past the last bar come on with it, never before.
    assert got == {"bars": [0, 2, 2, 2], "flat": [3, 3]}


@needs_node
def test_depth_parallax_moves_the_camera_from_t_and_plays_flat_without_a_map(
    tmp_path: Path,
) -> None:
    got = _run(
        tmp_path,
        GL_STUB
        + """
const map = {tagName: "IMG", complete: true, naturalWidth: 768, naturalHeight: 432,
  getAttribute: () => "assets/_depth/p1.png.png"};
document.querySelectorAll = (sel) => (sel === "img[data-depth-map]" ? [map] : []);
const tl = makeTl(4), a = shot("a"), b = shot("b"), c = shot("c");
a.querySelector().getAttribute = (k) => (k === "data-depth" ? "assets/_depth/p1.png.png" : null);
b.querySelector().getAttribute = (k) => (k === "data-depth" ? "assets/_depth/gone.png" : null);
c.querySelector().getAttribute = () => null;
const pan = JBFX.depthParallax([{el: a, start: 1, dur: 1.2, transition: 0.5},
  {el: b, start: 2.2, dur: 1.8, transition: 0.8}], tl, {move: "pan", amount: 0.05});
const noMap = JBFX.depthParallax(b, tl, {});
const unmarked = JBFX.depthParallax(c, tl, {});
const odd = JBFX.depthParallax(a, tl, {move: "spin"});
function at(t) {
  glLog.length = 0;
  tl.seek(t);
  const off = glLog.find((x) => x[0] === "uniform2f" && x[1] === "u_off");
  const zoom = glLog.find((x) => x[0] === "uniform1f" && x[1] === "u_zoom");
  return JSON.stringify([+off[2].toFixed(4), +zoom[2].toFixed(4)]);
}
const first = at(2);
for (const t of [3.9, 0.2, 1.5]) at(t);
// A dolly spreads the layers apart as it goes in: positive, so near things grow.
function dolly() {
  const d = shot("d"), tl2 = makeTl(2);
  d.querySelector().getAttribute = a.querySelector().getAttribute;
  JBFX.depthParallax(d, tl2, {move: "dolly", amount: 0.04});
  glLog.length = 0;
  tl2.seek(2);
  return glLog.find((x) => x[0] === "uniform1f" && x[1] === "u_radial")[2];
}
console.log(JSON.stringify({pan, noMap, unmarked, odd, same: first === at(2),
  path: [0, 1, 2, 3, 4].map((t) => JSON.parse(at(t))), moves: JBFX.depthMoves,
  dolly: dolly()}));
""",
        with_track=False,
        issues=True,
    )
    assert got["pan"] is True
    assert [got["noMap"], got["unmarked"], got["odd"]] == [False, False, False]
    assert got["same"]
    # Held at the start before the shot's window, eased across its 2 s (its own 1.2 s and the
    # next shot's 0.8 s cut), held at the end after; the zoom stays put so the frame never
    # breathes, overscaled by 1 / (1 - 2 x 0.05 x 0.5) so no shift reaches an edge.
    assert got["path"] == [
        [-0.05, 1.053],
        [-0.05, 1.053],
        [0.0, 1.053],
        [0.05, 1.053],
        [0.05, 1.053],
    ]
    assert set(got["moves"]) == {"dolly", "pan", "rise", "orbit"}
    assert got["dolly"] == 0.12


@needs_node
def test_depth_parallax_plays_flat_without_webgl(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        "console.log(JSON.stringify(JBFX.depthParallax(makeEl('', 'a'), makeTl(4), {})));",
        with_track=False,
    )
    assert got is False


@needs_node
def test_a_crossfade_holds_the_shot_underneath_until_the_one_on_top_is_opaque(
    tmp_path: Path,
) -> None:
    # Fading both shots at once let the backdrop through mid-cut, a dip toward black on every
    # crossfade (2026-12-19). The later shot paints on top, so only it fades.
    got = _run(
        tmp_path,
        """
const order = (ids) => ids.map((id, i) => Object.assign(makeEl("", id),
  {compareDocumentPosition: (o) => (i < ids.indexOf(o.id) ? 4 : 2)}));
const run = (shots) => { const tl = makeTl(8);
  JBFX.slides(tl, shots, {to: 8, kenBurns: false, duration: 0.6, transition: "crossfade"});
  return tl.tweens.filter((t) => "autoAlpha" in t[1])
    .map((t) => [t[3], t[1].autoAlpha, +t[2].toFixed(3), +t[1].duration.toFixed(3)]); };
const fwd = order(["a", "b"]), rev = order(["b", "a"]);
console.log(JSON.stringify({plain: run(["a", "b"].map((id) => makeEl("", id))),
  fwd: run(fwd), rev: run([rev[1], rev[0]])}));
""",
        with_track=False,
    )
    on_top = [["a", 1, 0, 0.001], ["b", 1, 4, 0.6], ["a", 0, 4.42, 0.18]]
    assert got["plain"] == got["fwd"] == on_top
    # A shot that comes in under the old one is shown at once while the old one fades away.
    assert got["rev"] == [["a", 1, 0, 0.001], ["b", 1, 4, 0.001], ["a", 0, 4, 0.6]]


# ---- the cold review's fixes (2026-12-23)

# Collects the library's warnings and errors instead of letting them reach stderr.
CONSOLE = """
const said = {warn: [], error: []};
console.warn = (...a) => said.warn.push(a.join(" "));
console.error = (...a) => said.error.push(String(a[0]));
"""


@needs_node
def test_scramble_is_hashed_from_t_even_with_the_gsap_plugin_loaded(tmp_path: Path) -> None:
    # The plugin draws from an unseeded random: each seek and each parallel worker showed
    # different letters. A page that loaded it must still get the hashed fallback.
    got = _run(
        tmp_path,
        """
global.ScrambleTextPlugin = {};
global.gsap = {registerPlugin() { throw new Error("the plugin was used"); }};
function render(order) {
  const tl = makeTl(4), e = makeEl("HELLO WORLD", "s");
  JBFX.scramble(tl, e, {start: 0.5, duration: 2, seed: 3});
  const seen = {};
  for (const t of order) { tl.seek(t); seen[t] = e.textContent; }
  return {seen, tweens: tl.tweens.length};
}
const a = render([0.4, 1, 1.5, 2.6]), b = render([2.6, 1.5, 0.4, 1, 1.5]);
console.log(JSON.stringify({a, b}));
""",
        with_track=False,
    )
    a, b = got["a"], got["b"]
    assert a["tweens"] == b["tweens"] == 0
    for t in ("0.4", "1", "1.5", "2.6"):
        assert a["seen"][t] == b["seen"][t], t
    # Unsettled mid-way, settled by its end: `duration` reads as its `dur`.
    assert a["seen"]["1"] != "HELLO WORLD" and a["seen"]["2.6"] == "HELLO WORLD"


@needs_node
def test_transition_names_ignore_case_and_an_unknown_one_crossfades_with_a_warning(
    tmp_path: Path,
) -> None:
    got = _run(
        tmp_path,
        CONSOLE
        + """
const tl = makeTl(12), shots = ["a", "b", "c", "d", "e", "f"].map((id) => makeEl("", id));
const p = JBFX.slides(tl, shots, {to: 12, kenBurns: false, duration: 0.5,
  transition: ["fade", "Crossfade", "slide", "cut", "WIPE"]});
console.log(JSON.stringify({kinds: p.slice(1).map((s) => s.kind), warn: said.warn}));
""",
        with_track=False,
        issues=True,
    )
    assert got["kinds"] == ["crossfade", "crossfade", "crossfade", "cut", "wipe"]
    assert len(got["warn"]) == 1 and '"slide"' in got["warn"][0]


@needs_node
def test_an_explicit_cut_swaps_the_shots_on_the_cut(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        """
const tl = makeTl(8), shots = ["a", "b"].map((id) => makeEl("", id));
JBFX.slides(tl, shots, {to: 8, kenBurns: false, transition: "cut"});
console.log(JSON.stringify(tl.tweens.filter((x) => "autoAlpha" in x[1])
  .map((x) => [x[3], x[1].autoAlpha, x[2], x[1].duration])));
""",
        with_track=False,
    )
    assert got == [["a", 1, 0, 0.001], ["b", 1, 4, 0.001], ["a", 0, 4, 0.001]]


@needs_node
def test_a_colour_list_option_takes_one_colour_string(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        """
const stops = (name, o) => JSON.parse(draws(name, 1, o)).filter((c) => c[0] === "stop")
  .map((c) => c[2]);
const fills = (name, o) => JSON.parse(draws(name, 1, o)).filter((c) => c[0] === "set" &&
  c[1] === "fillStyle" && typeof c[2] === "string" && c[2].startsWith("rgba")).map((c) => c[2]);
console.log(JSON.stringify({
  spectrum: [...new Set(stops("spectrum", {colors: "#ff00aa"}))],
  color: [...new Set(stops("spectrum", {color: "#00ff00"}))],
  sky: stops("synthGrid", {sky: "#000022", sun: false}).slice(0, 1),
  noSky: stops("synthGrid", {sky: false, sun: false}).length === stops("synthGrid",
    {sky: "#000022", sun: false}).length - 1,
  particles: [...new Set(fills("particles", {kind: "snow", colors: "#ff0000"}).map((c) =>
    c.split(",").slice(0, 3).join(",")))],
  wash: draws("noiseWash", 1, {colors: "#336699"}).length > 0,
}));
""",
        with_track=False,
    )
    assert got["spectrum"] == ["#ff00aa", "rgba(0,0,0,0)"]
    assert got["color"] == ["#00ff00", "rgba(0,0,0,0)"]
    assert got["sky"] == ["#000022"] and got["noSky"]
    assert got["particles"] == ["rgba(255,0,0"]
    assert got["wash"]


@needs_node
def test_a_throwing_drawer_spares_the_others_and_still_fails_the_page(tmp_path: Path) -> None:
    # Only an uncaught throw reaches check_video as a page_error, so the frame's error must
    # still escape onUpdate once the other drawers have drawn.
    got = _run(
        tmp_path,
        CONSOLE
        + """
const tl = makeTl(4), ran = [];
JBFX.drawLoop(tl, (t) => ran.push(["first", t]));
let armed = false;
JBFX.drawLoop(tl, (t) => { if (armed) throw new Error("bad color"); });
JBFX.drawLoop(tl, (t) => ran.push(["last", t]));
ran.length = 0;
armed = true;
let thrown = null;
try { tl.seek(2); } catch (e) { thrown = e.message; }
console.log(JSON.stringify({ran, thrown, errors: said.error.length}));
""",
        with_track=False,
    )
    assert got == {"ran": [["first", 2], ["last", 2]], "thrown": "bad color", "errors": 1}


@needs_node
def test_still_drawers_take_a_t_like_the_rest(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        """
const opts = {vignette: {strength: 1, color: "#ff0000"}, scanlines: {alpha: 0.5, spacing: 4,
  color: "#ff0000"}, graticule: {divisions: 4, color: "#ff0000"}};
const same = {};
for (const name of ["vignette", "scanlines", "graticule"]) {
  const o = opts[name];
  log.length = 0;
  JBFX[name](makeCanvas(640, 360).getContext(), o);
  const plain = JSON.stringify(log);
  log.length = 0;
  JBFX[name](makeCanvas(640, 360).getContext(), 3.2, o);
  same[name] = plain === JSON.stringify(log) && plain.includes("#ff0000");
}
const glowed = (args) => {
  log.length = 0;
  JBFX.glow(makeCanvas(64, 64).getContext(), ...args);
  return JSON.stringify(log);
};
const draw = (c) => c.fillRect(0, 0, 1, 1);
same.glow = glowed([draw, {blur: 5, color: "#00ff00"}]) ===
  glowed([1.5, draw, {blur: 5, color: "#00ff00"}]);
console.log(JSON.stringify(same));
""",
        with_track=False,
    )
    assert got == {"vignette": True, "scanlines": True, "graticule": True, "glow": True}


@needs_node
def test_a_length_takes_dur_or_duration_but_time_on_screen_is_only_dur(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        """
const n = makeEl("", "n"), m = makeEl("", "m"), a = makeTl(20), b = makeTl(20);
JBFX.countUp(a, n, {to: 100, duration: 10, ease: "linear"});
JBFX.countUp(b, m, {to: 100, dur: 10, ease: "linear"});
a.seek(5);
b.seek(5);
const at = (fn, o) => { const tl = makeTl(20); JBFX[fn](tl, makeEl("", "t"), o);
  return tl.tweens.map((x) => x[2]); };
const bars = (k) => { const tl = makeTl(20); JBFX.letterbox(tl, {[k]: 3});
  return tl.tweens.map((x) => x[1].duration); };
console.log(JSON.stringify({count: [n.textContent, m.textContent],
  title: [at("titleCard", {start: 2, duration: 0.5}), at("titleCard", {start: 2, dur: 6})],
  third: [at("lowerThird", {start: 2, duration: 0.5}), at("lowerThird", {start: 2, dur: 5})],
  bars: [bars("duration"), bars("dur")], issues: JBFX.issues}));
""",
        with_track=False,
        issues=True,
    )
    assert got["count"] == ["50", "50"]
    # A title's `duration` is not its time on screen: it once exited before it came in, and
    # now the page hears that it was ignored.
    assert got["title"] == [[2], [2, 7.4]]
    assert got["issues"] == [
        'titleCard: unknown option "duration" (did you mean "dur"?), ignored',
        'lowerThird: unknown option "duration" (did you mean "dur"?), ignored',
    ]
    assert got["third"][0] == got["third"][1]
    assert got["bars"] == [[3], [3]]


GRAIN_DOM = """
const rootBox = makeEl("", "root");
rootBox.offsetWidth = 640;
rootBox.getBoundingClientRect = () => ({left: 0, top: 0, width: 320, height: 180});
document.querySelector = (sel) => (sel === "[data-composition-id]" ? rootBox : null);
const styles = new Map();
global.getComputedStyle = (e) => Object.assign({visibility: "visible", display: "block",
  opacity: "1"}, styles.get(e) || {});
const fx = makeEl("", "fx"), cv = makeCanvas(640, 360);
cv.parentNode = fx;
fx.parentNode = rootBox;
fx.nodeType = cv.nodeType = 1;
cv.getBoundingClientRect = () => ({left: 0, top: 0, width: 320, height: 180});
"""


@needs_node
def test_grain_on_a_page_canvas_blends_with_the_frame_beneath(tmp_path: Path) -> None:
    # In-canvas overlay over a transparent canvas lifted black by 10/255 in Chrome; on a root
    # layer blended by CSS it lifts black by 0 and keeps the grain in the midtones.
    got = _run(
        tmp_path,
        GRAIN_DOM
        + """
styles.set(fx, {opacity: "0.5"});
const ctx = cv.getContext();
log.length = 0;
JBFX.grain(ctx, 1, {amount: 0.08});
const layer = rootBox.children[0], onPage = log.filter((c) => c[0] === "set" &&
  c[1] === "globalCompositeOperation").map((c) => c[2]);
// The first visit also builds the frame's tile, which later ones reuse.
const drawn = () => JSON.stringify(log.filter((c) => c[0] !== "tile"));
const first = drawn();
JBFX.grain(ctx, 2, {});
log.length = 0;
JBFX.grain(ctx, 1, {amount: 0.08});
const same = first === drawn();
log.length = 0;
JBFX.clear(ctx);
const cleared = log.filter((c) => c[0] === "clearRect").length;
log.length = 0;
JBFX.grain(makeCanvas(64, 64).getContext(), 1, {});
const offPage = log.filter((c) => c[0] === "set" && c[1] === "globalCompositeOperation")
  .map((c) => c[2]);
console.log(JSON.stringify({layers: rootBox.children.length, blend: layer.style.cssText,
  place: [layer.style.left, layer.style.width, layer.style.height, layer.style.opacity],
  size: [layer.width, layer.height], onPage, offPage, same, cleared}));
""",
        with_track=False,
    )
    assert got["layers"] == 1 and "mix-blend-mode:overlay" in got["blend"]
    # The root is drawn at half size, so its 320 px on screen are 640 px of layout.
    assert got["place"] == ["0px", "640px", "360px", "0.5"]
    assert got["size"] == [640, 360]
    assert got["onPage"] == ["source-over"] and got["offPage"] == ["overlay"]
    assert got["same"]
    # The page's canvas and its grain layer.
    assert got["cleared"] == 2


@needs_node
def test_grain_for_part_of_the_timeline_leaves_none_on_a_frame_after_it(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        GRAIN_DOM
        + """
const ctx = cv.getContext(), tl = makeTl(10);
JBFX.drawLoop(tl, (t) => { if (t < 2) JBFX.grain(ctx, t, {}); });
const layer = rootBox.children[0], cleared = [];
for (const t of [1, 5, 0.5, 8, 1.5, 6]) {
  log.length = 0;
  tl.seek(t);
  cleared.push(log.some((c) => c[0] === "clearRect" && c[3] === layer.width));
}
console.log(JSON.stringify({cleared, layers: rootBox.children.length}));
""",
        with_track=False,
    )
    # Every seek, in any order, starts from a clear layer, so a frame past the grain has none.
    assert got == {"cleared": [True] * 6, "layers": 1}


@needs_node
def test_scope_traces_and_beat_flashes_do_not_rebuild_per_point(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        """
let bandReads = 0, gridReads = 0;
const bandsAt = JBAudio.bandsAt, downbeats = JBAudio.downbeats;
JBAudio.bandsAt = (t) => { bandReads++; return bandsAt(t); };
Object.defineProperty(JBAudio, "downbeats", {get() { gridReads++; return downbeats; }});
draws("oscilloscope", 3, {persistence: 4});
const perFrame = bandReads;
gridReads = 0;
for (const t of [1, 2, 3, 4, 5, 6]) draws("beatFlash", t, {});
console.log(JSON.stringify({perFrame, gridReads}));
""",
        with_track=True,
    )
    # Five traces, each one bands() read (with its smoothing taps), not one per point.
    assert got["perFrame"] < 100
    # Built on the first frame only (one build reads the downbeats three times), not on all six.
    assert got["gridReads"] == 3


@needs_node
def test_a_second_look_on_a_shot_is_skipped_with_a_warning(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        GL_STUB
        + CONSOLE
        + """
const map = {tagName: "IMG", complete: true, naturalWidth: 768, naturalHeight: 432,
  getAttribute: () => "d.png"};
document.querySelectorAll = (sel) => (sel === "img[data-depth-map]" ? [map] : []);
const tl = makeTl(6), a = shot("a");
a.querySelector().getAttribute = (k) => (k === "data-depth" ? "d.png" : null);
const first = JBFX.shaderLook(a, tl, {look: "crt"});
const again = JBFX.shaderLook(a, tl, {look: "shockwave", at: [1]});
const depth = JBFX.depthParallax(a, tl, {});
glLog.length = 0;
tl.seek(1.1);
const drew = glLog.filter((x) => x[0] === "drawArrays").length;
console.log(JSON.stringify({first, again, depth, warned: said.warn.length, drew}));
""",
        with_track=False,
        issues=True,
    )
    assert got == {"first": True, "again": False, "depth": False, "warned": 2, "drew": 1}


@needs_node
def test_every_surface_shares_one_context_and_keeps_a_few_small_textures(
    tmp_path: Path,
) -> None:
    got = _run(
        tmp_path,
        GL_STUB
        + """
const tl = makeTl(6), shots = ["a", "b", "c", "d", "e", "f", "g", "h"].map(shot);
// A 12 MP photo is cut to 1.25x what covers the 1920x1080 frame before it uploads.
const big = shots[0].querySelector();
big.naturalWidth = 4000;
big.naturalHeight = 3000;
JBFX.shaderLook(shots, tl, {look: "crt"});
JBFX.glCut(tl, shots[0], shots[1], {start: 4, duration: 1});
let deleted = 0;
const count = () => {
  deleted += glLog.filter((x) => x[0] === "deleteTexture").length;
  glLog.length = 0;
  return {uploads, deleted, locs};
};
const built = count();
shots[6].style.visibility = shots[7].style.visibility = "hidden";
tl.seek(1);
const one = count();
tl.seek(2);
const two = count();
console.log(JSON.stringify({contexts: glCanvases.length, built, one, two, first: sources[0]}));
""",
        with_track=False,
    )
    assert got["contexts"] == 1
    assert got["first"] == [2400, 1800]
    # Eight stills drawn as the looks are built keep the six newest. With two shots hidden,
    # the six left swap in once, then every frame finds them held.
    assert [got["built"]["uploads"], got["built"]["deleted"]] == [8, 2]
    assert [got["one"]["uploads"], got["one"]["deleted"]] == [14, 8]
    assert [got["two"]["uploads"], got["two"]["deleted"]] == [14, 8]
    # Uniform locations are looked up once per program, not on every frame.
    assert got["two"]["locs"] == got["one"]["locs"] == got["built"]["locs"]


@needs_node
def test_a_lost_context_draws_its_cut_as_a_crossfade(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        GL_STUB
        + CONSOLE
        + """
const tl = makeTl(12), shots = ["a", "b"].map(shot);
const p = JBFX.slides(tl, shots, {to: 12, kenBurns: false, duration: 1,
  transition: "gl:CrossWarp"});
glCanvases[0].on.webglcontextlost();
function frame(t) {
  glLog.length = c2Log.length = 0;
  tl.seek(t);
  return {gl: glLog.filter((x) => x[0] === "drawArrays").length,
    alpha: c2Log.filter((x) => x[1] === "globalAlpha").map((x) => x[2]),
    pics: c2Log.filter((x) => x[0] === "drawImage").map((x) => x[1])};
}
const mid = frame(6.25);
console.log(JSON.stringify({kind: p[1].kind, mid, same: JSON.stringify(mid) ===
  JSON.stringify(frame(6.25)), warned: said.warn.length}));
""",
        with_track=False,
        issues=True,
    )
    assert got["kind"] == "gl:CrossWarp"
    assert got["mid"] == {"gl": 0, "alpha": [1, 0.25], "pics": ["IMG", "IMG"]}
    assert got["same"] and got["warned"] == 1


# ---- issues: what a page asked for that JBFX could not do

MISTAKES = """
const said = [];
console.warn = (...a) => said.push(a.join(" "));
const tl = makeTl(12), t = makeEl("Title", "t"), ctx = makeCanvas(640, 360).getContext();
JBFX.titleCard(tl, t, {start: 1, durration: 3});
JBFX.titleCard(tl, t, {start: 1, durration: 3, style: "slam"});
JBFX.grade(t, {look: "teal_orange"});
JBFX.particles(ctx, 1, {kind: "ember", colour: "#fff"});  // spelling-ok
JBFX.palette(["red", "#00ff00"], 0.5);
JBFX.spectrum(ctx, 1, {style: "bar", colors: {r: 1}});
JBFX.shake(t, tl, {on: "beats", amount: 4});
JBFX.kinetic(t, tl, {style: "typeon"});
JBFX.react(t, tl, {band: "treble"});
JBFX.countUp(tl, t, {to: 9, ease: "power2.out"});
JBFX.glCut(tl, shot("a"), shot("b"), {name: "CrossWrap"});
JBFX.glCut(tl, shot("a"), shot("b"), {name: "BurnThrough", params: {burnColour: "#f80"}});
JBFX.glCut(tl, shot("a"), shot("b"), {name: "BurnThrough", params: {burnColor: "orange"}});
JBFX.slides(tl, [shot("c"), shot("d")], {kenBurns: false, params: {}, transition: "wipee"});
console.log(JSON.stringify({issues: JBFX.issues, said}));
"""


@needs_node
def test_unknown_options_and_names_are_named_once_with_what_was_used(tmp_path: Path) -> None:
    got = _run(tmp_path, GL_STUB + MISTAKES, with_track=False, issues=True)
    assert got["issues"] == [
        'titleCard: unknown option "durration" (did you mean "dur"?), ignored',
        'titleCard: unknown style "slam", used "rise"',
        'grade: unknown look "teal_orange", used "warm" (did you mean "teal-orange"?)',
        'particles: unknown option "colour" (did you mean "color"?), ignored',
        'particles: unknown kind "ember", used "dust" (did you mean "embers"?)',
        'color "red" is not #hex, rgb() or [r, g, b]; used white',
        'spectrum: unknown style "bar", used "bars" (did you mean "bars"?)',
        'spectrum: colors: {"r":1} is not a color',
        'shake: unknown on "beats", used "beat" (did you mean "beat"?)',
        'kinetic: unknown style "typeon", used "pop" (did you mean "typeOn"?)',
        'react: unknown band "treble", used "bass"',
        'countUp: unknown ease "power2.out", used "inOut"',
        'glCut: unknown gl cut "CrossWrap", playing a crossfade (did you mean "CrossWarp"?)',
        'glCut: gl:BurnThrough: unknown param "burnColour" (did you mean "burnColor"?), ignored',
        'glCut: gl:BurnThrough: param burnColor "orange" is not a number, #hex, rgb() or'
        " [r, g, b] in 0-1; used the default",
        'slides: unknown option "params", ignored',
        'slides: unknown transition "wipee", playing a crossfade (did you mean "wipe"?)',
    ]
    # Each one reaches the console once, which is how the renderer's check hears of it.
    assert got["said"] == [f"JBFX issue: {m}" for m in got["issues"]]


@needs_node
def test_the_issue_list_stops_growing_and_says_so(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        """
const ctx = makeCanvas(64, 64).getContext();
for (let i = 0; i < 50; i++) JBFX.vignette(ctx, {["k" + i]: 1});
console.log(JSON.stringify(JBFX.issues));
""",
        with_track=False,
        issues=True,
    )
    assert len(got) == 31
    assert got[-1] == "more issues than these; fix these first"


# Every helper with the options the check_video reference documents for it: a page written
# from the reference raises no issue.
REFERENCE_PAGE = """
const tl = makeTl(30), e = (id) => makeEl("Words here", id);
const ctx = makeCanvas(640, 360).getContext();
const cuts = JBFX.cutTimes(3, {on: "bar", to: 30});
JBFX.slides(tl, [shot("a"), shot("b"), shot("c")], {transition: ["crossfade", "dip", "gl:Morph"],
  duration: 0.8, dipColor: "#000", cuts: [{}, {transition: "dip"}, {}], drift: 0.1, seed: 2});
JBFX.glCut(tl, shot("d"), shot("f"), {name: "BurnThrough", start: 4, duration: 1,
  params: {burnColor: "#ff8800"}});
JBFX.glCut(tl, shot("g"), shot("h"), {name: "LightningFlash", start: 6, dur: 1,
  params: {color: [1, 0.5, 0]}});
JBFX.fadeIn(tl, {duration: 1, color: "#000"});
JBFX.fadeOut(tl, {duration: 2});
JBFX.hueCycle(e("h"), tl, {period: 8});
JBFX.kenBurns(e("k"), tl, {start: 0, duration: 5, from: {scale: 1}, to: {scale: 1.1, x: 2},
  zoom: 1.1});
JBFX.shake(e("s"), tl, {on: "bar", at: [1, 2], amount: 8, decay: 0.4, seed: 3});
JBFX.parallax([e("p1"), e("p2")], tl, {x: 4, y: 1, zoom: 0.05});
JBFX.focusPull(e("f"), tl, {from: 12, to: 0, start: 1, dur: 1});
JBFX.letterbox(tl, {ratio: 2.39, at: 0, until: 20});
JBFX.spin(e("sp"), tl, {turns: 1, zoom: 1.2});
JBFX.grade(e("g"), {look: "teal-orange", strength: 0.7});
JBFX.bloom(e("b"), {strength: 0.6});
JBFX.chromatic(e("c"), tl, {on: "beat", at: [2], amount: 6});
JBFX.zoomPunch(e("z"), tl, {on: "beat", at: [1], amount: 0.05, decay: 0.2, flash: 0.1});
JBFX.stutter(e("st"), tl, {on: "bar", at: [3], len: 0.3, rate: 10, amount: 0.02});
JBFX.montage(tl, ["#a", "#b"].map(() => shot("m")), {layout: "3col", start: 10, dur: 4,
  on: "beat"});
JBFX.shaderLook([shot("l1")], tl, {look: "rgbSplit", on: "beat", every: 2, decay: 0.4,
  amount: 0.8});
JBFX.shaderLook([shot("l2")], tl, {look: "crt", band: "bass", amount: 0.5});
JBFX.depthParallax(shot("dp"), tl, {move: "orbit", amount: 0.04, focus: 0.5, start: 0, dur: 5});
JBFX.react(e("r"), tl, {prop: "glow", band: "level", amount: 20});
JBFX.onBeats(tl, () => null, {every: 2});
JBFX.onBars(tl, () => null);
JBFX.pulse(e("pu"), tl, {on: "bar"});
JBFX.kinetic(e("ki"), tl, {style: "typeOn", start: 1, dur: 3, on: "beat"});
JBFX.karaoke(e("ka"), tl, {times: [1, 2], style: "sweep"});
JBFX.captions(tl, [{text: "Six a.m.", start: cuts[0] + 0.5, dur: 4}], {style: "shadow",
  kinetic: "pop", on: "beat"});
JBFX.titleCard(tl, e("t"), {start: 0, dur: 3, style: "track"});
JBFX.endCard(tl, e("en"), {dur: 4, style: "zoom"});
JBFX.lowerThird(tl, e("lt"), {start: 2, dur: 5});
JBFX.countUp(tl, e("cu"), {from: 0, to: 99, start: 1, dur: 2, decimals: 1, prefix: "$",
  ease: "out"});
JBFX.scramble(tl, e("sc"), {start: 1, duration: 1});
JBFX.typewriter(e("tw"), tl, {start: 1, cps: 20});
JBFX.fitText(e("fi"));
for (const t of [0.5, 4.5, 6.5, 12, 29]) tl.seek(t);
console.log(JSON.stringify(JBFX.issues));
"""

# Drawers make their own canvases (grain's tile), which the GL stub does not draw on.
REFERENCE_DRAWERS = """
const tl = makeTl(30), e = (id) => makeEl("Words here", id);
const ctx = makeCanvas(640, 360).getContext();
JBFX.vignette([e("v1"), e("v2")], {strength: 0.5, inner: 0.4, color: "#000"});
JBFX.grain(e("gr"), tl, {strength: 0.3, size: 1.5, seed: 2});
window.__timelines = {main: tl};
JBFX.grain(e("g2"), {strength: 0.2});
JBFX.drawLoop(tl, (t) => {
  JBFX.clear(ctx);
  JBFX.palette(["#102", "rgb(20, 40, 90)", [200, 30, 90]], t / 30);
  JBFX.meter(ctx, t, {colors: [[61, 255, 168], "#ffd23d"]});
  JBFX.particles(ctx, t, {kind: "bokeh", colors: "#ffd27a"});
  JBFX.synthGrid(ctx, t, {});
  JBFX.beams(ctx, t, {color: "#fff"});
  JBFX.spectrum(ctx, t, {style: "ring", colors: ["#8ad8ff", "#b48cff"], gain: 1.2, floor: 0.05,
    x: 10, y: 10, w: 300, h: 200});
  JBFX.oscilloscope(ctx, t, {mode: "lissajous"});
  JBFX.waveform(ctx, t, {});
  JBFX.meter(ctx, t, {});
  JBFX.graticule(ctx, {});
  JBFX.glow(ctx, t, (c) => c.fillRect(0, 0, 1, 1), {blur: 4});
  JBFX.filmLook(ctx, t, {weave: e("w")});
  JBFX.lightLeak(ctx, t, {});
  JBFX.beatFlash(ctx, t, {on: "beat"});
  JBFX.grain(ctx, t, {amount: 0.05});
  JBFX.vignette(ctx, {strength: 0.5});
  JBFX.scanlines(ctx, t, {});
  JBFX.bloom(ctx, {strength: 0.3});
  JBFX.band(t, "mid");
  JBFX.ease(0.5, "smooth");
});
for (const t of [0.5, 4.5, 6.5, 12, 29]) tl.seek(t);
console.log(JSON.stringify(JBFX.issues));
"""


@needs_node
@pytest.mark.parametrize("with_track", [True, False])
def test_a_page_written_from_the_reference_raises_no_issue(
    tmp_path: Path, with_track: bool
) -> None:
    assert _run(tmp_path, GL_STUB + REFERENCE_PAGE, with_track=with_track) == []
    assert _run(tmp_path, REFERENCE_DRAWERS, with_track=with_track) == []


# --- A look on one layer: an element's vignette and grain ------------------------

LAYER_DOM = """
const rootBox = makeEl("", "root"), bg = makeEl("", "bg"), title = makeEl("Title", "title");
rootBox.appendChild(bg);
rootBox.appendChild(title);
const untouched = () => JSON.stringify([title.style, title.children, rootBox.style,
  rootBox.children.length, document.body.children.length]);
const before = untouched();
"""


@needs_node
def test_an_element_vignette_is_one_static_overlay_inside_it(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        LAYER_DOM
        + """
const tl = makeTl(10);
// Called from a draw loop it is still one overlay, restyled to the same thing every frame.
JBFX.drawLoop(tl, () => JBFX.vignette(bg, {strength: 0.4, inner: 0.5, color: "#102030"}));
const ov = bg.children[0], first = JSON.stringify(ov.style);
for (const t of [7, 0.5, 3, 9.9]) tl.seek(t);
const strong = makeEl("", "s"), weak = makeEl("", "w");
JBFX.vignette(strong, {strength: 0.9});
JBFX.vignette(weak, {strength: 0.1});
// A picture holds no children: its shot takes the overlay.
const shotEl = makeEl("", "shot"), pic = {tagName: "IMG", style: {}};
shotEl.appendChild(pic);
JBFX.vignette(pic, {});
console.log(JSON.stringify({kids: bg.children.length, same: JSON.stringify(ov.style) === first,
  style: ov.style.cssText, opacity: ov.style.opacity, bg: ov.style.background,
  host: bg.style.isolation, scale: [strong.children[0].style.opacity,
  weak.children[0].style.opacity], shot: shotEl.children.length, outside: untouched() === before}));
""",
        with_track=False,
    )
    assert got["kids"] == 1 and got["same"]
    assert "pointer-events:none" in got["style"] and "position:absolute" in got["style"]
    assert got["opacity"] == "0.4"
    assert got["bg"] == (
        "radial-gradient(ellipse farthest-corner at 50% 50%, rgba(0,0,0,0) 50.0%, #102030 100%)"
    )
    # Isolated, so the overlay's z-index and blend stay inside the element.
    assert got["host"] == "isolate"
    assert got["scale"] == ["0.9", "0.1"]
    assert got["shot"] == 2
    assert got["outside"]


@needs_node
def test_element_grain_is_the_same_frame_under_any_seek_order(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        LAYER_DOM
        + """
const tl = makeTl(10);
window.__timelines = {main: tl};
JBFX.grain(bg, {strength: 0.5, seed: 3, size: 1.5});
const other = makeEl("", "o"), own = makeTl(10);
JBFX.grain(other, own, {strength: 0.2});
const ov = bg.children[0], at = (t) => { tl.seek(t); return ov.style.backgroundImage + " " +
  ov.style.backgroundPosition; };
const first = at(3), seen = new Set();
for (const t of [7.1, 0.2, 5.5, 3 - 1 / 30, 1, 9.9, 4.4]) seen.add(at(t));
console.log(JSON.stringify({same: at(3) === first, frames: seen.size,
  tiles: new Set([...seen].map((x) => x.split(" ")[0])).size, kids: bg.children.length,
  blend: ov.style.mixBlendMode, size: ov.style.backgroundSize,
  opacity: [ov.style.opacity, other.children[0].style.opacity],
  follows: (own.seek(2), other.children[0].style.backgroundImage !== ""),
  outside: untouched() === before}));
""",
        with_track=False,
    )
    assert got["same"] and got["frames"] >= 6 and got["tiles"] >= 3
    assert got["kids"] == 1 and got["blend"] == "overlay" and got["size"] == "192px 192px"
    assert got["opacity"] == ["0.5", "0.2"]
    assert got["follows"] and got["outside"]


@needs_node
def test_layer_looks_go_on_every_shot_and_keep_their_box_over_a_gl_cut(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        GL_STUB
        + """
const tl = makeTl(8);
window.__timelines = {main: tl};
const a = shot("a"), b = shot("b");
// Each shot its own overlay, before slides lists the box's children: none is taken for a shot.
JBFX.vignette([a, b], {strength: 0.5});
JBFX.vignette(host, {strength: 0.3});
const list = JBFX.slides(tl, host, {to: 8, kenBurns: false, transition: "gl:CrossWarp"});
for (const t of [3.9, 1, 4.2, 6]) tl.seek(t);
const kinds = host.children.map((c) => c.tagName || (c.__jbfxOverlay ? "overlay" : c.id));
console.log(JSON.stringify({shots: list.length, kinds,
  own: [a.children.length, b.children.length]}));
""",
        with_track=False,
    )
    assert got["shots"] == 2
    assert got["own"] == [1, 1]
    # The box's vignette sits after the cut's canvas (and above it, z-index 99999), so it stays on
    # through the cut; a shot's own overlay is inside the shot, which the cut's canvas covers.
    assert got["kinds"] == ["a", "b", "CANVAS", "overlay"]


@needs_node
def test_a_strength_out_of_range_is_clamped_and_said(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        LAYER_DOM
        + """
JBFX.vignette(bg, {strength: 1.7});
JBFX.grain(title, {strength: -1});
JBFX.vignette(makeCanvas(64, 64).getContext(), {strength: "lots"});
JBFX.grade(makeEl("", "g"), {look: "warm", strength: 2});
JBFX.vignette("#nothing", {strength: 0.5});
console.log(JSON.stringify({issues: JBFX.issues, op: [bg.children[0].style.opacity,
  title.children[0].style.opacity]}));
""",
        with_track=False,
        issues=True,
    )
    assert got["op"] == ["1", "0"]
    assert got["issues"] == [
        "vignette: strength 1.7 is outside 0-1, used 1",
        "grain: strength -1 is outside 0-1, used 0",
        "grain: no timeline to follow, so the grain holds still: set window.__timelines.main"
        " first or call grain(el, tl, {...})",
        'vignette: strength "lots" is not a number, used 0.55',
        "grade: strength 2 is outside 0-1.5, used 1.5",
        "vignette: no element matches #nothing",
    ]


@needs_node
def test_a_static_host_is_placed_so_its_overlay_covers_it(tmp_path: Path) -> None:
    got = _run(
        tmp_path,
        """
global.getComputedStyle = (e) => ({position: e.pos || "static"});
const box = makeEl("", "shots"), para = makeEl("", "p"), shot = makeEl("", "s");
para.offsetHeight = 120;
shot.pos = "absolute";
JBFX.vignette([box, para, shot], {});
const place = (e) => [e.style.position, e.style.width, e.style.height];
console.log(JSON.stringify([place(box), place(para), place(shot)]));
""",
        with_track=False,
    )
    # A bare data-shots box holds only positioned shots, so it has no height: it fills its
    # containing block. Text in the flow keeps its place; a positioned element is left alone.
    assert got == [["absolute", "100%", "100%"], ["relative", None, None], [None, None, None]]
