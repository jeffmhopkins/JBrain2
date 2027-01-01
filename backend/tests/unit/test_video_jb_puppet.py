"""`jb_puppet.js`, the talking-puppet driver a page ships when it has a puppet (PUPPETS_PLAN.md).

A page renders by seeking its paused timeline frame by frame, in parallel and in any order, so
a puppet's every attribute must be a pure function of t. The script runs under node against a
stub DOM that keeps each element's attributes and markup, and a stub timeline whose seek is
the tween setter GSAP calls."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from jbrain.video import puppets

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

HARNESS = r"""
global.window = global;
const els = {};
function el(id, box) {
  const e = {
    id, attrs: {}, innerHTML: "", children: [], box,
    setAttribute(k, v) { this.attrs[k] = String(v); },
    getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; },
    getBBox() { if (!this.box) throw new Error("no box"); return this.box; },
    insertBefore(c, ref) { this.children.push(c); c.parentNode = this; },
    querySelector(sel) { return els[sel.slice(1)] || null; },
    get firstChild() { return this.children[0] || null; },
    get nextSibling() { return null; },
  };
  if (id) els[id] = e;
  return e;
}
global.document = {
  getElementById: (id) => els[id] || null,
  createElementNS: () => el(null),
};
const spec = JSON.parse(process.argv[3]);
const parts = JSON.parse(process.argv[4]);
const root = parts.length ? el(spec.key) : null;
for (const part of parts) {
  const e = el(`${spec.key}-${part}`, { x: 0, y: 0, width: 100, height: 80 });
  e.parentNode = root;
  if (part === "mouth") Object.assign(e.attrs, { x: "10", y: "20", width: "60", height: "30" });
}
let clock = null;
const tl = { duration: () => 9, fromTo(target) { clock = target; } };
require(process.argv[2]);
const handle = window.JBPuppet.mount(tl, spec);
function frame(t) {
  clock.t = t;
  const out = {};
  for (const [id, e] of Object.entries(els)) {
    out[id] = e.attrs.transform || "";
    if ("opacity" in e.attrs) out[`${id}:opacity`] = e.attrs.opacity;
  }
  const mouth = els[`${spec.key}-mouth`];
  out.mouth = mouth ? mouth.parentNode.children.map((c) => c.innerHTML).join("|") : "";
  return out;
}
const times = JSON.parse(process.argv[5]);
console.log(JSON.stringify({ mounted: !!handle, frames: times.map(frame) }));
"""

ALL = ["head", "mouth", "eye-l", "eye-r", "pupil-l", "pupil-r", "brow-l", "brow-r", "body"]
LINES = [{"start": 0.5, "dur": 1.5, "cues": [[0, 0.3, "B"], [0.3, 0.9, "D"], [0.9, 1.5, "F"]]}]


def _run(tmp_path: Path, spec: dict[str, Any], parts: list[str], times: list[float]) -> Any:
    lib = tmp_path / "jb-puppet.js"
    lib.write_bytes(puppets.jb_puppet_js())
    harness = tmp_path / "harness.js"
    harness.write_text(HARNESS)
    out = subprocess.run(
        ["node", str(harness), str(lib), json.dumps(spec), json.dumps(parts), json.dumps(times)],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return json.loads(out.stdout)


def _spec(**over: Any) -> dict[str, Any]:
    return {"key": "pp1", "seed": 139, "mouth": {"style": "lips"}, "lines": LINES} | over


@needs_node
def test_a_frame_is_the_same_whatever_was_drawn_before(tmp_path: Path) -> None:
    times = [0.0, 0.55, 0.8, 1.2, 1.9, 1.99, 3.3, 7.7]
    forward = _run(tmp_path, _spec(), ALL, times)["frames"]
    shuffled = [7.7, 1.2, 0.0, 3.3, 1.99, 0.55, 1.9, 0.8]
    back = _run(tmp_path, _spec(), ALL, shuffled)["frames"]
    by_t = dict(zip(shuffled, back, strict=True))
    assert [by_t[t] for t in times] == forward
    # It talks inside the line and rests outside it, easing shut just after (shapes lead
    # their sound by LEAD_S, so "just after" starts a moment before the line ends).
    assert forward[2]["mouth"] != forward[0]["mouth"]
    assert forward[5]["mouth"] != forward[6]["mouth"]
    assert forward[0]["mouth"] == forward[6]["mouth"]


@needs_node
def test_a_shape_shows_just_before_its_sound(tmp_path: Path) -> None:
    # The line starts at 0.5: a frame 40 ms earlier already moves toward its first shape.
    frames = _run(tmp_path, _spec(), ALL, [0.3, 0.4, 0.46])["frames"]
    # Still at rest 100 ms before (0.40 + 0.06 is not yet the line), moving 40 ms before.
    assert frames[0]["mouth"] == frames[1]["mouth"] != frames[2]["mouth"]


@needs_node
def test_every_style_draws_and_a_seed_changes_the_motion(tmp_path: Path) -> None:
    for style in ("lips", "screen", "bars", "beak", "laser"):
        frames = _run(tmp_path, _spec(mouth={"style": style}), ALL, [1.0])["frames"]
        assert frames[0]["mouth"]
    a = _run(tmp_path, _spec(seed=1), ALL, [4.0])["frames"][0]
    b = _run(tmp_path, _spec(seed=2), ALL, [4.0])["frames"][0]
    assert a["pp1-head"] != b["pp1-head"]


@needs_node
def test_a_rig_with_only_the_required_parts_still_talks(tmp_path: Path) -> None:
    out = _run(tmp_path, _spec(lines=[{"start": 0, "dur": 2}]), ["head", "mouth"], [0.0, 1.0])
    assert out["mounted"] and out["frames"][0]["mouth"] != out["frames"][1]["mouth"]
    gone = _run(tmp_path, _spec(), [], [])  # no element on the page with its key
    assert gone["mounted"] is False


@needs_node
def test_only_plain_colors_reach_the_markup(tmp_path: Path) -> None:
    evil = {"style": "screen", "line": '#000"/><img src=x onerror=alert(1)>', "fill": "red"}
    mouth = _run(tmp_path, _spec(mouth=evil), ALL, [1.0])["frames"][0]["mouth"]
    assert "onerror" not in mouth and "red" not in mouth and "#3e2718" in mouth
    ok = {"style": "lips", "line": "#b48cff", "fill": "rgba(180,140,255,0.16)"}
    mouth = _run(tmp_path, _spec(mouth=ok), ALL, [1.0])["frames"][0]["mouth"]
    assert "#b48cff" in mouth and "rgba(180,140,255,0.16)" in mouth


def test_no_shipped_helper_builds_a_selector_in_a_template_literal() -> None:
    """HyperFrames refuses to render a page whose script calls querySelector with a template
    literal (lint rule template_literal_selector); jb_puppet.js shipped one and every puppet
    video failed on the box (2026-12-29)."""
    pattern = re.compile(r"querySelector(?:All)?\(\s*`")
    for js in sorted(Path(puppets.__file__).parent.glob("*.js")):
        assert not pattern.search(js.read_text(encoding="utf-8")), js.name


def test_the_puppets_screen_runs_the_same_file_as_the_renderer() -> None:
    # The PWA's preview is the owner's check of how a puppet talks in a video, so it must
    # run this exact file, not a drifted copy of it.
    here = Path(puppets.__file__).with_name("jb_puppet.js")
    copy = Path(__file__).parents[3] / "frontend" / "src" / "puppets" / "jb_puppet.js"
    assert copy.read_bytes() == here.read_bytes(), (
        "copy backend/src/jbrain/video/jb_puppet.js to frontend/src/puppets/"
    )


ARMS = ["pose-wave", "hole-wave", "pose-wave-mid", "hole-wave-mid", "pose-point", "hole-point"]


def _shown(frame: dict[str, Any]) -> list[str]:
    """The arm poses a frame shows, each checked to cut its own hole in the body."""
    on = [
        k.split(":")[0][len("pp1-pose-") :] for k, v in frame.items() if "-pose-" in k and v == "1"
    ]
    for name in on:
        assert frame[f"pp1-hole-{name}:opacity"] == "1"
    holes = [k for k, v in frame.items() if "-hole-" in k and v == "1"]
    assert len(holes) == len(on)
    return on


@needs_node
def test_a_gesture_swaps_in_through_its_in_between_and_back_to_rest(tmp_path: Path) -> None:
    # A wave scripted 0.5 s into a line at 1.0 lands 0.2 s early, at 1.3, on 2s (1.3333).
    lines = [{"start": 1.0, "dur": 3, "cues": [[0, 3, "C"]], "gestures": [[0.5, "wave"]]}]
    times = [1.2, 1.34, 1.42, 2.0, 3.77, 3.81, 3.88, 5.0]
    frames = _run(tmp_path, _spec(lines=lines), [*ALL, *ARMS], times)["frames"]
    shown = [_shown(f) for f in frames]
    assert shown == [[], ["wave-mid"], ["wave"], ["wave"], ["wave"], ["wave-mid"], [], []]
    back = _run(tmp_path, _spec(lines=lines), [*ALL, *ARMS], times[::-1])["frames"]
    assert back[::-1] == frames


@needs_node
def test_a_gesture_without_a_pose_is_skipped_and_one_without_an_in_between_swaps_straight(
    tmp_path: Path,
) -> None:
    lines = [
        {
            "start": 0,
            "dur": 6,
            "cues": [],
            "gestures": [[0.2, "shrug"], [1.2, "point"], [2.2, "wave"], [2.6, "nope!"]],
        }
    ]
    frames = _run(tmp_path, _spec(lines=lines), [*ALL, *ARMS], [0.1, 1.0, 1.05, 1.9, 2.0])
    shown = [_shown(f) for f in frames["frames"]]
    # No shrug pose: rest. point has no in-between and gives way straight to wave's, with no
    # in-between out of it since wave follows at once.
    assert shown == [[], ["point"], ["point"], ["point"], ["wave-mid"]]


@needs_node
def test_a_rig_without_arms_ignores_gestures(tmp_path: Path) -> None:
    lines = [{"start": 0, "dur": 2, "cues": [], "gestures": [[0.5, "wave"], ["x", 3]]}]
    frames = _run(tmp_path, _spec(lines=lines), ALL, [0.0, 0.5, 1.0])["frames"]
    assert not any(":opacity" in k for f in frames for k in f if "pose" in k)
