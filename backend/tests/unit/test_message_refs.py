"""The message menu's references (agent/message_refs.py): how a quoted or corrected message is
found, what the turn's prompt is told, and what the owner's turn keeps."""

from jbrain.agent import message_refs
from jbrain.agent.message_refs import AskedRef, ResolvedRef
from jbrain.agent.transcript_store import Rewound, TurnRecord

TURNS = [
    TurnRecord(role="user", content="Our cat takes kidney meds", seq=1, at="t1"),
    TurnRecord(role="assistant", content="Pack two weeks of them.", seq=2, at="t2"),
    TurnRecord(role="assistant", content="Pack two weeks of them.", seq=4, at="t4"),
]


def test_a_reference_resolves_by_seq_then_by_the_newest_matching_words() -> None:
    by_seq = message_refs.resolve(TURNS, [AskedRef("quote", "assistant", "Pack two  weeks", 2)])
    by_words = message_refs.resolve(TURNS, [AskedRef("quote", "assistant", "Pack two weeks")])
    wrong_role = message_refs.resolve(TURNS, [AskedRef("quote", "user", "Pack two weeks", 2)])

    assert (by_seq[0].seq, by_seq[0].at, by_seq[0].text) == (2, "t2", "Pack two weeks of them.")
    assert by_words[0].seq == 4
    # Not in the chat as that role: the owner's words are still quoted, with nowhere to jump.
    assert (wrong_role[0].seq, wrong_role[0].text) == (None, "Pack two weeks")


def test_no_more_than_the_cap_of_references_resolve() -> None:
    asked = [AskedRef("quote", "user", "Our cat")] * (message_refs.MAX_REFS + 2)

    assert len(message_refs.resolve(TURNS, asked)) == message_refs.MAX_REFS


def test_a_correction_leads_the_block_and_quotes_are_numbered() -> None:
    refs = [
        ResolvedRef("quote", "assistant", "Pack two weeks of them.", 2, "t2"),
        ResolvedRef("fix", "user", "Our cat takes kidney meds", 1, "t1"),
    ]

    block = message_refs.ref_block(refs)

    assert block is not None
    assert block.startswith("(The owner is correcting an earlier message of theirs.")
    assert "> Our cat takes kidney meds" in block
    assert "Quote 1, your own earlier reply:\n> Pack two weeks of them." in block
    assert message_refs.ref_block([]) is None


def test_a_long_quote_is_clipped_in_the_prompt() -> None:
    long = "x" * (message_refs.QUOTE_MAX_CHARS + 50)

    block = message_refs.ref_block([ResolvedRef("quote", "user", long, None, None)])

    assert block is not None
    assert "x" * message_refs.QUOTE_MAX_CHARS not in block
    assert "…" in block


def test_the_rerun_block_names_what_ran_and_caps_the_list() -> None:
    calls = [{"name": f"tool_{i}", "args": {"n": i}} for i in range(message_refs.MAX_CALLS + 3)]

    block = message_refs.rerun_block(Rewound(old_text="old words", calls=calls))
    quiet = message_refs.rerun_block(Rewound(old_text="old", calls=[]))

    assert 'tool_0({"n": 0})' in block
    assert "and 3 more" in block
    assert block.endswith("> old words)")
    assert "it ran no tools." in quiet


def test_the_turn_keeps_short_excerpts_and_nothing_when_there_is_nothing() -> None:
    meta = message_refs.turn_meta(
        [ResolvedRef("quote", "assistant", "a  b\n" + "c" * 400, 2, "t2")], edited=True
    )

    assert meta is not None
    assert meta["edited"] is True
    ref = meta["refs"][0]
    assert ref["excerpt"].startswith("a b c")
    assert len(ref["excerpt"]) == message_refs.EXCERPT_CHARS
    assert message_refs.turn_meta([], edited=False) is None
