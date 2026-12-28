"""Short clips (growbot/patches/growbot-clip.js, docs/archive/GROWBOT_CLIP_PLAN.md, owner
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
    assert ('function(m,why){ if(why!=="motion"&&(vadOn||Date.now()<vadHoldUntil)) return;') in tick
    think = page[page.index("function think(event,kind,extra){") :]
    take = think.index("frames=_gbCl.frames;")
    # A warm-up's request is rebuilt from its own still, so a turn with a clip takes none.
    assert 'if(_gw&&_gbClipWhy) _gw=gbWarmSkip(_gw,"clip");' in think
    assert take < think.index("var _gw=gbWarmTake(")
    assert take < think.index("window.gbLooks.add(frames[frames.length-1]")
    assert take < think.index("window.gbClip.label(f,_eyeWord,Date.now())")
    # His reply's watch, never from a turn his own watch set off.
    assert '&&_mgen===_motionGen) window.gbClip.self(_gbClipWhy==="self",_gbHuman)' in think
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


def test_motion_does_not_film_while_he_rides_or_just_after() -> None:
    """The 2026-12-26 drive: a mounted phone's ride flag flickers, and the road always moves, so
    motion filmed every 20 s. It now waits RIDE_HOLD_MS after the last moment he rode."""
    got = _node(
        "function first(ride){ const c=C.make(); for(let t=0;t<400000;t+=250){"
        " const a=c.tick(still({now:t,fd:6,face:true,riding:ride(t)}),()=>'j'+t);"
        " if(a&&c.take(t)) return t; } return null; }"
        "console.log(JSON.stringify([first(t=>t<60000),first(t=>t<60000||(t>=90000&&t<91000)),"
        "C.RIDE_HOLD_MS]))"
    )
    ride_ended, ride_flickered, hold = got
    # Filmed only once the hold after the last ride has run, plus the clip's own 1.5 s after.
    assert 60000 + hold <= ride_ended < 60000 + hold + 3000
    assert 91000 + hold <= ride_flickered < 91000 + hold + 3000


def test_a_watch_says_whether_it_filmed_and_why_not() -> None:
    got = _node(
        "const c=C.make();"
        "const a=[c.self(1000,false),c.watchNote(),c.watchNote()];"  # filmed, then spent
        "const b=[c.self(1500,false),c.watchNote()];"  # a clip is already filming
        "run(c,1000,5000); c.take(5000);"
        "const g=[c.self(10000,false),c.watchNote()];"  # inside the 30 s gap
        "const p=[c.self(10000,false,true),c.watchNote()];"  # answering his person: 5 s gap
        "run(c,10000,14000); c.take(14000);"
        "const ch=[c.self(40000,true),c.watchNote()];"
        "c.self(50000,true); c.turnStart();"
        "console.log(JSON.stringify({a,b,g,p,ch,cleared:c.watchNote()}))"
    )
    assert got["a"] == [True, "(you chose to watch: your eye filmed the next few seconds)", ""]
    assert got["b"] == [False, "(you chose to watch, but your eye was already filming)"]
    assert got["g"] == [
        False,
        "(you chose to watch, but your eye could not film yet: it can film again in 21 s)",
    ]
    assert got["p"] == [True, "(you chose to watch: your eye filmed the next few seconds)"]
    assert got["ch"][0] is False and got["ch"][1].startswith("(you chose to watch again, but")
    # A new turn spends the words, so one turn's watch is never told on another.
    assert got["cleared"] == ""


def test_a_held_reply_is_said_once_the_ear_is_quiet_and_no_words_came() -> None:
    got = _node(
        "function play(steps){ const h=C.makeHeld(); h.hold(0,{say:'hi'}); const out=[];"
        " for(const [t,s] of steps){ const it=h.tick(t,s); if(it) out.push([t,it.say]); }"
        " return {out,left:h.waiting()}; }"
        "const quiet={busy:false}, ear={busy:true};"
        "console.log(JSON.stringify(["
        # Road noise: the ear stays open a second, closes, nothing is heard: said 2 s on.
        "play([[500,ear],[1000,ear],[1500,quiet],[3000,quiet],[3500,quiet],[4000,quiet]]),"
        # A turn in flight waits; asleep, paused or hidden lets it go.
        "play([[2500,{busy:false,inFlight:true}],[2750,quiet]]),"
        "play([[2500,{busy:false,stop:true}],[3000,quiet]]),"
        # Too old: an ear open for the whole window lets it go.
        "play([[5000,ear],[19000,ear],[20001,quiet],[22500,quiet]])]))"
    )
    noise, flight, asleep, old = got
    assert noise == {"out": [[3000, "hi"]], "left": False}
    assert flight == {"out": [[2750, "hi"]], "left": False}
    assert asleep == {"out": [], "left": False}
    assert old == {"out": [], "left": False}


def test_a_held_reply_is_let_go_when_a_turn_starts() -> None:
    got = _node(
        "const h=C.makeHeld(); h.hold(0,{say:'hi'}); const had=h.cancel();"
        "console.log(JSON.stringify([had,h.tick(5000,{busy:false}),h.cancel()]))"
    )
    assert got == [True, None, False]
    page = (_SITE / "growbot-clip.js").read_text(encoding="utf-8")
    half = page[page.index("root.gbClip = {") :]
    # Real words start a person's turn, which lets it go; an empty or noise transcript starts
    # none, so heard() must not (that was the drive's road noise).
    heard = half[half.index("    heard: function (txt) {") :][:200]
    assert "held" not in heard.split("\n")[0]
    start = half[half.index("    turnStart: function () {") :][:200]
    assert "held.cancel()" in start


def test_the_held_reply_waits_for_the_pages_own_talking_and_transcript_checks() -> None:
    """Review of the first cut: vadOn alone is off while a transcript is awaited, so the stale
    line was said under the person's own turn."""
    src = (_SITE / "growbot-clip.js").read_text(encoding="utf-8")
    busy = src[src.index("  function heldBusy() {") : src.index("  function heldStop() {")]
    for word in (
        "root.vadOn",
        "root._pcmLive",
        "root.recording",
        "root._humanT",
        "root._songAskBusy()",
        "root._sttBusy",
        "root._sttOvl > 0",
        "root._speechBusy()",
    ):
        assert word in busy
    # Not vadHoldUntil: its flat 5 s after every clip outlived the hold in the cab.
    assert "vadHoldUntil" not in busy.split("*/")[-1]
    stop = src[src.index("  function heldStop() {") : src.index("  function heldTick() {")]
    for word in (
        'root.energyState === "asleep"',
        "root.dreaming",
        "root.paused",
        "root.document.hidden",
        "root.soulOwned()",
    ):
        assert word in stop
    page = (_SITE / "v3" / "next.html").read_text(encoding="utf-8")
    assert ",_pcmLive" in page and "var _humanT" in page
    for name in ("_speechBusy", "soulOwned", "_songAskBusy"):
        assert f"function {name}(" in page
    assert "window._sttBusy=" in page and "var _sttSnap=null,_sttOvl" in page


def test_the_page_records_clip_turns_and_holds_floor_yields() -> None:
    page = (_SITE / "v3" / "next.html").read_text(encoding="utf-8")
    # A clip turn is recorded though a motion clip's turn is a tick.
    assert (
        'if((kind!=="tick"||(extra&&extra.clip)) && (!(extra&&extra.beat) || said || phoneDir)){'
        in page
    )
    # Motion clips with no turn between share one slot of the ring, and a quiet one keeps the
    # words the slot had.
    assert 'if(extra&&extra.clip==="motion") _tr.mc=1;' in page
    assert (
        "var _gbMcSame=_tr.mc&&_lastTr&&_lastTr.mc&&((gbSayOf(_tr.a)"
        "&&!(_lastTr.h||_lastTr.w||_lastTr.d||_lastTr.wn))"
        "||!(gbSayOf(_lastTr.a)||_lastTr.w||_lastTr.d||_lastTr.wn||_lastTr.h));" in page
    )
    assert "if((_tr.b&&_lastTr&&_lastTr.b)||_gbMcSame)" in page
    # A quiet turn that only carries a watch note still reaches the history.
    assert '"(stayed quiet)"&&!x.w&&!x.d&&!x.wn); }),' in page
    # Only the floor yield (an autonomous turn while the ear is open) is held to say later.
    assert 'if(!_gbHuman&&vadOn){ _yieldSaid=1; _gbFloorHeld=1; _voiceNote("yielded");' in page
    record = page[page.index("var _gbWn=window.gbClip.watchNote();") :][:400]
    # A timer's line has its own hold until it is due, so it is never held here too.
    assert "if(_gbFloorHeld&&said&&!MUTED&&!_streamVoiced&&!_gbHold){ _tr.h=1;" in record
    # The watch note rides beside the reply in the history, never inside its say.
    assert "if(_gbWn) _tr.wn=_gbWn;" in record
    assert 'gbClaimNote(r))+(t.wn?"\\n"+t.wn:""); }' in page
    assert "window.gbClip.hold({say:said,emo:o&&o.emotion,lang:_replyLang,tr:_tr})" in record
    # The record is written before it is pushed and kept, so the save carries the words.
    think = page[page.index("function think(event,kind,extra){") :]
    assert think.index("var _gbWn=window.gbClip.watchNote();") < think.index(
        "else _live.scratch.traces.push(_tr);"
    )
    assert (
        "_gbFloorHeld=0; try{ if(window.gbClip) window.gbClip.turnStart(); }catch(_gbTs){}"
        " _yieldSaid=0;" in think
    )


def test_the_date_line_names_the_year() -> None:
    """With only a weekday he searched the web for "December 26 2024" on 2026-12-26."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    prompts = _SITE / "v3" / "prompts.js"
    prog = (
        "const vm=require('vm'),fs=require('fs'); const c={console}; vm.createContext(c);"
        f"vm.runInContext(fs.readFileSync({json.dumps(str(prompts))},'utf8'),c);"
        "console.log(JSON.stringify(c._awakeClockContext(new Date(2026,11,26,18,11).getTime())))"
    )
    out = subprocess.run([node, "-e", prog], capture_output=True, text=True, check=True)
    line = json.loads(out.stdout)
    assert "it is saturday evening, december 26, 2026 (your person's local day)." in line


def test_motion_while_people_talk_waits_for_the_next_turn_instead_of_asking() -> None:
    # Owner, 2026-12-28: "if we're having a conversation, motion shouldn't interrupt it like
    # that. But obviously if we are not talking and he's sitting there by himself and he
    # detects motion, that should trigger a turn."
    got = _node(
        "const L=[]; const c=C.make({log:(k,d)=>L.push([k,d])});"
        "const asks=run(c,0,20000,t=>t===8000?6:0,()=>({face:true,humanT:1}));"
        "const k=c.take(20000); const fr=k.frames, last=fr[fr.length-2];"
        "console.log(JSON.stringify({asks:asks,talk:fr.slice(0,-1).every(f=>f.c.talk===1),"
        "now:fr[fr.length-1],rides:L.filter(x=>x[0]==='clip_rides').length,"
        "label:C.label(last,'your eye',20000)}))"
    )
    assert got["asks"] == []
    assert got["rides"] == 1
    assert got["talk"] is True
    # The clip ended at 9.5 s; the ring's newest frame rides after it, plain, so he sees now.
    assert got["now"] == {"t": 20000, "j": "j20000"}
    assert got["label"].endswith(
        "filmed while you were talking with your person: answer them first, and bring it up"
        " only if it matters]"
    )


def test_a_raw_transcript_does_not_count_as_talk() -> None:
    # A phantom "thank you" or his own echo reaches heard() before the page drops it; only a
    # person's turn (_humanT) quiets motion, so an empty room still gets its turn.
    got = _node(
        "const c=C.make(); c.heard('thank you',0);"
        "const asks=run(c,0,12000,t=>t===8000?6:0,()=>({face:true}));"
        "console.log(JSON.stringify(asks.slice(0,1)))"
    )
    assert got == [[9500, "motion"]]


def test_a_clip_waiting_on_the_talk_outlives_the_usual_wait_then_lets_go() -> None:
    got = _node(
        "const c=C.make();"
        "const h=t=>Math.floor(t/15000)*15000+1;"
        "const asks=run(c,0,60000,t=>t===1000?6:0,t=>({face:true,humanT:h(t)}));"
        "console.log(JSON.stringify({asks:asks.length,busy:c.busy()}))"
    )
    # Ready at 2.5 s, kept to 32.5 s without one ask, then dropped.
    assert got == {"asks": 0, "busy": False}
    got = _node(
        "const c=C.make(); run(c,0,20000,t=>t===8000?6:0,()=>({face:true,humanT:1}));"
        "console.log(JSON.stringify(c.take(20000)!==null))"
    )
    # Ten seconds after it was ready (past the usual wait) a turn still takes it.
    assert got is True


def test_motion_asks_again_once_the_talk_is_over_without_the_talk_note() -> None:
    got = _node(
        "const c=C.make();"
        "const asks=run(c,0,70000,t=>t===50000?6:0,()=>({face:true,humanT:1}));"
        "const k=c.take(70000);"
        "console.log(JSON.stringify({asks:asks.slice(0,1),talk:k.frames.some(f=>f.c&&f.c.talk)}))"
    )
    # Ready at 51.5 s, still inside the talk; it asks once the last words are 60 s old, and
    # its own turn is not told to answer anyone first.
    assert got == {"asks": [[60250, "motion"]], "talk": False}
    got = _node(
        "const c=C.make(); const asks=run(c,0,12000,t=>t===8000?6:0,()=>({face:true}));"
        "console.log(JSON.stringify(asks.slice(0,1)))"
    )
    # Alone, nothing has changed.
    assert got == [[9500, "motion"]]


def test_watch_this_replaces_motion_waiting_on_the_talk() -> None:
    got = _node(
        "const c=C.make(); run(c,0,12000,t=>t===8000?6:0,()=>({face:true,humanT:1}));"
        "const ok=c.heard('watch this',12000);"
        "const asks=run(c,12250,16000,null,()=>({face:true,humanT:1}));"
        "console.log(JSON.stringify({ok:ok,asks:asks.slice(0,1)}))"
    )
    assert got["ok"] is True and got["asks"] == [[15000, "asked"]]


def test_the_page_counts_a_persons_turn_as_talk() -> None:
    page = (_SITE / "v3" / "next.html").read_text(encoding="utf-8")
    tick = page[page.index("function camTick(){") : page.index("var _faceSeenT=0, FACE_REARM_MS")]
    assert 'humanT:typeof _humanT==="number"?_humanT:0}' in tick
