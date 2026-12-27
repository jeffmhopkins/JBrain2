"""An unplaced voice is his person's unless he knows otherwise (owner, 2026-12-26), hedged when
several people are around. Words only: no voice match grants anything."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

_SITE = Path(__file__).resolve().parents[3] / "growbot" / "site"
_PAGE = _SITE / "v3" / "next.html"


def _who(owner: str, txt: str) -> str:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    page = _PAGE.read_text(encoding="utf-8")
    i = page.index("function gbWhoLine(txt){")
    src = page[i : page.index("}", page.index("hold that loosely.", i)) + 1]
    prog = (
        f"const f=new Function('ownerTok','return ('+{json.dumps(src)}+')')"
        f"(()=>{json.dumps(owner)}); console.log(JSON.stringify(f({json.dumps(txt)})))"
    )
    out = subprocess.run([node, "-e", prog], capture_output=True, text=True, check=True)
    return str(json.loads(out.stdout))


def test_an_unplaced_voice_is_taken_to_be_his_person() -> None:
    got = _who("Jeff", "a voice you don't know yet, maybe a man's")
    assert got == (
        "a voice you don't know yet, maybe a man's: the match often misses Jeff's voice, so"
        " take it to be Jeff, your person, unless you know someone else is here or the guess"
        " plainly does not fit them; with several people around, hold that loosely."
    )


def test_a_split_of_unknown_voices_is_still_his_person() -> None:
    # In the truck one sentence of the owner's came back as two unknown voices, 12 times.
    got = _who(
        "Jeff",
        '2 voices took turns: voice A, one you don\'t know: "a";'
        ' then voice B, one you don\'t know: "b"',
    )
    assert "take it to be Jeff, your person" in got


@pytest.mark.parametrize(
    "txt",
    [
        "Quorra's voice, one you know",
        '2 voices took turns: voice A, Tamsin\'s voice, one you know: "a";'
        ' then Tamsin\'s voice again: "b"',
    ],
)
def test_a_named_voice_is_answered_as_named(txt: str) -> None:
    assert _who("Jeff", txt) == txt + ": that is who you are answering."


def test_with_no_owner_name_it_says_your_person() -> None:
    got = _who("", "a voice you don't know yet")
    assert "take it to be your person, unless" in got and "'s voice, so" in got


def test_the_moment_and_the_constitution_carry_it() -> None:
    page = _PAGE.read_text(encoding="utf-8")
    assert (
        '_gbSpeaker&&Date.now()-_gbSpeaker.t<8000)?" by the box\'s voice match, "'
        '+gbWhoLine(_gbSpeaker.txt):"";' in page
    )
    prompts = (_SITE / "v3" / "prompts.js").read_text(encoding="utf-8")
    assert "When the match does not know the voice, it is most likely your person" in prompts
    assert "any of them could be talking, so hold that loosely." in prompts


def test_spoken_words_never_read_as_a_match() -> None:
    """Review: the quoted words are the speaker's own; "someone you know" said aloud read as
    a named voice and dropped the default."""
    got = _who(
        "Jeff",
        '2 voices took turns: voice A, one you don\'t know: "is that someone you know";'
        ' then voice B, one you don\'t know: "say that voice again"',
    )
    assert "take it to be Jeff, your person" in got


def test_a_guess_with_no_match_says_no_match_was_made() -> None:
    got = _who("Jeff", "maybe a child's voice")
    assert got.startswith("maybe a child's voice: no voice match was made, so take it to be Jeff")
    assert "or the guess plainly does not fit them" in got


def test_upstreams_never_name_an_unknown_voice_rule_is_narrowed() -> None:
    prompts = (_SITE / "v3" / "prompts.js").read_text(encoding="utf-8")
    assert "never put their name on a voice you don't recognize" not in prompts
    assert (
        "never assume every voice is your person when others are around, and never put their"
        " name on a voice you know is someone else's." in prompts
    )
