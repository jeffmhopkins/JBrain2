"""Short clips (growbot/patches/growbot-clip.js, docs/plans/GROWBOT_CLIP_PLAN.md, owner
2026-12-25). The pure half (the ring, the three triggers, the gaps, the pick, the words) runs in
node; the wiring is checked in the built creature page."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

_GROWBOT = Path(__file__).resolve().parents[3] / "growbot"
_SITE = _GROWBOT / "site"
_CLIP = _GROWBOT / "patches" / "growbot-clip.js"

# A clipper fed one camera tick every 250 ms with a still, awake robot and a fresh frame each
# tick. `fd(t)` gives the frame difference at time t; the ticks' asks for a turn are collected.
_RIG = """
const C=require(%s);
function still(o){ return Object.assign({camOn:true,hidden:false,luma:120,fd:0,asleep:false,
  dreaming:false,paused:false,travel:false,selfMove:false,riding:false,act:0.1,face:false,
  speechT:0},o||{}); }
function run(c,from,to,fd,extra){ const asks=[]; for(let t=from;t<=to;t+=250){
  const a=c.tick(still(Object.assign({now:t,fd:fd?fd(t):0},extra?extra(t):{})),()=>'j'+t);
  if(a) asks.push([t,a.why]); } return asks; }
"""


def _node(script: str) -> Any:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    prog = (_RIG % json.dumps(str(_CLIP))) + script
    out = subprocess.run([node, "-e", prog], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def test_the_built_site_carries_the_clip_script_as_written() -> None:
    assert (_SITE / "growbot-clip.js").read_bytes() == _CLIP.read_bytes()


def test_motion_films_the_moment_before_and_after_and_asks_for_a_turn() -> None:
    got = _node(
        "const c=C.make(); const asks=run(c,0,12000,t=>t===8000?6:0,()=>({face:true}));"
        "const k=c.take(12000);"
        "console.log(JSON.stringify({asks:asks.slice(0,2),why:k.why,n:k.frames.length,"
        "first:k.frames[0].t,last:k.frames[k.frames.length-1].t,c:k.frames[0].c,again:c.take(12000)}))"
    )
    # The clip holds 1.5 s before the jump and 1.5 s after it, and asks once it has the after.
    assert got["asks"][0] == [9500, "motion"]
    assert got["first"] == 6500 and got["last"] == 9500
    # 13 frames at 4 a second, thinned to the cap, keeping the first and last.
    assert got["n"] == 12
    assert got["c"] == {"k": 0, "n": 12, "t0": 6500, "t1": 9500}
    # A clip rides one turn only.
    assert got["why"] == "motion" and got["again"] is None


def test_a_finished_clip_asks_again_until_a_turn_takes_it_then_lets_go() -> None:
    got = _node(
        "const c=C.make(); const asks=run(c,0,30000,t=>t===1000?6:0,()=>({face:true}));"
        "console.log(JSON.stringify({n:asks.length,first:asks[0][0],last:asks[asks.length-1][0],"
        "busy:c.busy(),late:c.take(30000)}))"
    )
    # Every RETRY_MS while it waits (a turn in flight refuses), for TTL_MS, then it is dropped.
    assert got["first"] == 2500
    assert got["last"] <= 2500 + 12000 and got["n"] >= 15
    assert got["busy"] is False and got["late"] is None


def test_the_light_changing_is_not_motion() -> None:
    got = _node(
        "console.log(JSON.stringify([C.moved(6,0),C.moved(6,5),C.moved(6,-4),C.moved(6,2),"
        "C.moved(2.5,0)]))"
    )
    # A lamp moves every pixel one way, so the mean's shift is most of the difference.
    assert got == [True, False, False, True, False]


@pytest.mark.parametrize(
    ("state", "ok"),
    [
        ({}, True),
        ({"selfMove": True}, False),  # his own gesture or walk
        ({"riding": True}, False),  # carried
        ({"act": 1.5}, False),  # the phone is moving
        ({"asleep": True}, False),
        ({"dreaming": True}, False),
        ({"paused": True}, False),
        ({"travel": True}, False),  # travel mode shuts his eyes
        ({"hidden": True}, False),
        ({"camOn": False}, False),
    ],
)
def test_he_films_motion_only_still_awake_and_seeing(state: dict[str, Any], ok: bool) -> None:
    s = {
        "camOn": True,
        "hidden": False,
        "asleep": False,
        "dreaming": False,
        "paused": False,
        "travel": False,
        "selfMove": False,
        "riding": False,
        "act": 0.1,
        "now": 500000,
        "personT": 499000,
        "lastClipT": 0,
    } | state
    assert _node(f"console.log(JSON.stringify(C.mayFilm({json.dumps(s)})))") is ok


def test_an_empty_room_films_motion_far_less_often() -> None:
    """Owner's pick (2026-12-25): motion films whether or not anyone is around, at most every
    20 s with a person near and every 2 minutes in an empty room."""
    got = _node(
        "const base={camOn:true,act:0.1,now:200000,lastClipT:200000-30000};"
        "console.log(JSON.stringify(["
        "C.mayFilm(Object.assign({},base,{personT:190000})),"  # someone 10 s ago
        "C.mayFilm(Object.assign({},base,{personT:100000})),"  # nobody for 100 s
        "C.mayFilm(Object.assign({},base,{personT:100000,lastClipT:200000-121000})),"
        "C.mayFilm(Object.assign({},base,{personT:199000,lastClipT:200000-15000}))]))"
    )
    assert got == [True, False, True, False]


def test_a_face_or_speech_counts_as_someone_around() -> None:
    got = _node(
        # Clips at 1 s and then motion every tick; the second clip comes after the gap that
        # fits who was around.
        "function second(extra){ const c=C.make(); const at=[]; for(let t=0;t<200000;t+=250){"
        " const a=c.tick(still(Object.assign({now:t,fd:6},extra(t))),()=>'j'+t);"
        " if(a&&c.take(t)) at.push(t); } return at[1]-at[0]; }"
        "console.log(JSON.stringify([second(t=>({face:true})),second(t=>({speechT:t})),"
        "second(t=>({}))]))"
    )
    face, speech, nobody = got
    assert 20000 <= face < 25000
    assert 20000 <= speech < 25000
    assert 120000 <= nobody < 125000


def test_watch_this_films_what_comes_next() -> None:
    got = _node(
        "const c=C.make(); run(c,0,1000);"
        "const ok=c.heard('Dave, watch this!',1000), twice=c.heard('watch this',1100);"
        "const asks=run(c,1250,5000); const k=c.take(5000);"
        "console.log(JSON.stringify({ok,twice,ask:asks[0],first:k.frames[0].t,"
        "last:k.frames[k.frames.length-1].t,why:k.why,"
        "words:['look at this','keep watching','watch me','I watched a movie','look at the sky']"
        ".map(w=>C.ASK_RE.test(w))}))"
    )
    assert got["ok"] is True and got["twice"] is False
    assert got["ask"] == [4000, "asked"]
    assert got["first"] == 1000 and got["last"] == 4000 and got["why"] == "asked"
    assert got["words"] == [True, True, True, False, False]


def test_his_own_watch_is_rate_limited_and_cannot_chain() -> None:
    got = _node(
        "const c=C.make();"
        "const a=c.self(1000,false); run(c,1000,5000); c.take(5000);"
        "const b=c.self(10000,false), d=c.self(40000,true), e=c.self(40000,false);"
        "console.log(JSON.stringify([a,b,d,e]))"
    )
    # Once every 30 s, and a turn his own clip set off cannot set off another.
    assert got == [True, False, False, True]


def test_too_few_frames_is_no_clip() -> None:
    got = _node(
        # The camera hands back the same bytes (a frozen element): no new frame is kept.
        "const c=C.make(); for(let t=0;t<=6000;t+=250) c.tick(still({now:t,fd:t===2000?6:0,"
        "face:true}),()=>'same');"
        "console.log(JSON.stringify(c.take(6000)))"
    )
    assert got is None


def test_the_eye_closing_empties_the_ring() -> None:
    got = _node(
        "const c=C.make(); run(c,0,2000); const before=c.ringSize();"
        "c.tick(still({now:2250,camOn:false}),()=>'x');"
        "console.log(JSON.stringify([before,c.ringSize()]))"
    )
    assert got[0] > 0 and got[1] == 0


def test_each_frame_says_where_it_sits_in_the_clip() -> None:
    got = _node(
        "const c={t0:1000,t1:3800,n:3};"
        "console.log(JSON.stringify(["
        "C.label({t:1000,c:Object.assign({k:0},c)},'your forward eye',4000),"
        "C.label({t:3800,c:Object.assign({k:2},c)},'your forward eye',4000),"
        "C.label({t:3800,c:Object.assign({k:2},c)},'your forward eye',9000),"
        "C.label({t:1},'x',1)]))"
    )
    first, last, old, plain = got
    # Opens "[camera" so a lane that cannot see strips it with its picture.
    assert first == "[camera clip (your forward eye) — frame 1 of 3, 0.0 s into 2.8 s]"
    assert last == "[camera clip (your forward eye) — frame 3 of 3, 2.8 s into 2.8 s, ended now]"
    assert old.endswith("ended 5s ago]")
    assert plain == ""


def test_the_page_films_from_the_camera_tick_and_sends_clips_in_place_of_stills() -> None:
    page = (_SITE / "v3" / "next.html").read_text(encoding="utf-8")
    assert '<script src="/growbot-clip.js?v=' in page
    tick = page[page.index("function camTick(){") : page.index("var _faceSeenT=0, FACE_REARM_MS")]
    assert "window.gbClip.tick(" in tick
    # An asked or chosen clip waits while someone is still talking, as autonomous turns do.
    assert (
        'function(m,why){ if(why!=="motion"&&vadOn) return; think(m,why==="motion"?"tick":"event",'
    ) in tick
    think = page[page.index("function think(event,kind,extra){") :]
    take = think.index("frames=_gbCl.frames;")
    # A warm-up's request is rebuilt from its own still, so a turn with a clip takes none.
    assert "var _gw=_gbClipWhy?null:gbWarmTake(kind,extra,frames);" in think
    assert take < think.index("var _gw=_gbClipWhy?null:gbWarmTake(")
    assert take < think.index("window.gbLooks.add(frames[frames.length-1]")
    assert take < think.index("window.gbClip.label(f,_eyeWord,Date.now())")
    # His reply's watch, never from a turn his own watch set off.
    assert '&&_mgen===_motionGen) window.gbClip.self(_gbClipWhy==="self")' in think
    heard = page[page.index("function heardText(txt,meta,detectedLang){") :][:1200]
    # After the emergency stop, reading mode and a body test have taken their lines.
    assert heard.index("window.gbBodyTest.heard(txt)") < heard.index("window.gbClip.heard(txt)")


def test_the_reply_schema_offers_watch() -> None:
    prompts = (_SITE / "v3" / "prompts.js").read_text(encoding="utf-8")
    schema = prompts[prompts.index("function buildOutputSchema(body)") :]
    assert '\'"watch":"OMIT almost always. true when something is happening' in schema


def test_nothing_is_stored() -> None:
    """The frames live in the page's memory for one turn: no storage, no network of its own."""
    src = _CLIP.read_text(encoding="utf-8")
    for word in ("localStorage", "indexedDB", "sessionStorage", "fetch(", "XMLHttpRequest"):
        assert word not in src
