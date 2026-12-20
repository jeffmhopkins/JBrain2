"""`pronunciation`: teaching the read-aloud voice a word from the chat (owner, 2026-12-20)."""

from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.pronunciationtools import build_pronunciation_handlers
from jbrain.api.brain import apply_pronunciation
from jbrain.db.session import SessionContext
from jbrain.settings_store import PRONUNCIATION_LEXICON_MAX, _sanitize_pronunciation_lexicon

_OWNER = SessionContext(principal_id="p1", principal_kind="owner")
CTX = ToolContext(
    session=_OWNER,
    scopes=(),
    owner_words=(
        "you say Titusville wrong, and forget titusville too",
        "w3 and Ybor please, not Orlando",
    ),
)


class FakeStore:
    def __init__(self, lexicon: dict[str, str] | None = None, fail: bool = False) -> None:
        self.lexicon = dict(lexicon or {})
        self.writes = 0
        self.fail = fail

    async def pronunciation_lexicon(self, ctx: SessionContext) -> dict[str, str]:
        if self.fail:
            raise RuntimeError("db down")
        return dict(self.lexicon)

    async def set_pronunciation_lexicon(
        self, ctx: SessionContext, lexicon: dict[str, str]
    ) -> dict[str, str]:
        self.writes += 1
        self.lexicon = _sanitize_pronunciation_lexicon(lexicon)
        return self.lexicon


def _tool(store: FakeStore):
    return build_pronunciation_handlers(store)["pronunciation"]


_OPTIONS = [
    {"say": "Tight us ville", "hint": "TYT-us-vil"},
    {"say": "Tytus vil", "hint": "TY-tus-vil"},
    {"say": "Tie tuss ville"},
]


async def test_suggest_shows_the_picker_and_writes_nothing() -> None:
    store = FakeStore({"Merritt": "Mair it"})
    out = await _tool(store)(
        {
            "action": "suggest",
            "word": " Titusville ",
            "options": _OPTIONS,
            "recommended": 1,
            "sentence": "I'm driving to Titusville tomorrow.",
        },
        CTX,
    )
    assert isinstance(out, ToolOutput)
    assert out.view is not None
    assert out.view.view == "pronunciation_picker"
    assert out.view.data == {
        "word": "Titusville",
        "current": None,
        "options": [
            {"say": "Tight us ville", "hint": "TYT-us-vil"},
            {"say": "Tytus vil", "hint": "TY-tus-vil"},
            {"say": "Tie tuss ville", "hint": ""},
        ],
        "recommended": 1,
        "sentence": "I'm driving to Titusville tomorrow.",
    }
    # The tap saves; the model is told not to save again after it.
    assert "don't call save" in out
    assert out.result_brief == "3 ways to say Titusville"
    assert store.writes == 0


async def test_suggest_shows_the_saved_respelling_as_current() -> None:
    store = FakeStore({"Titusville": "Tight us ville"})
    out = await _tool(store)({"action": "suggest", "word": "titusville", "options": _OPTIONS}, CTX)
    assert isinstance(out, ToolOutput)
    assert out.view is not None
    assert out.view.data["current"] == "Tight us ville"
    assert out.view.data["recommended"] == -1


async def test_suggest_needs_two_to_four_different_options() -> None:
    tool = _tool(FakeStore())
    one = await tool({"action": "suggest", "word": "Ybor", "options": [{"say": "Ee bore"}]}, CTX)
    assert "2 to 4 different respellings" in one
    dupes = await tool(
        {"action": "suggest", "word": "Ybor", "options": [{"say": "Ee bore"}, {"say": "ee  BORE"}]},
        CTX,
    )
    assert "got 1" in dupes
    five = await tool(
        {
            "action": "suggest",
            "word": "Ybor",
            "options": [{"say": f"Ee bore {i}"} for i in range(5)],
        },
        CTX,
    )
    assert "got 5" in five
    missing = await tool({"action": "suggest", "word": "Ybor"}, CTX)
    assert "needs `options`" in missing


async def test_save_adds_the_word_and_shows_a_receipt() -> None:
    store = FakeStore()
    out = await _tool(store)({"action": "save", "word": "Titusville", "say": "Tytus vil"}, CTX)
    assert isinstance(out, ToolOutput)
    assert store.lexicon == {"Titusville": "Tytus vil"}
    assert out.view is not None
    assert out.view.view == "pronunciation_saved"
    assert out.view.data == {"word": "Titusville", "say": "Tytus vil", "previous": None}


async def test_save_replaces_a_word_in_any_case_without_a_second_entry() -> None:
    store = FakeStore({"Titusville": "Tight us ville", "Ybor": "Ee bore"})
    out = await _tool(store)({"action": "save", "word": "TITUSVILLE", "say": "Tytus vil"}, CTX)
    assert isinstance(out, ToolOutput)
    assert store.lexicon == {"Ybor": "Ee bore", "Titusville": "Tytus vil"}
    assert out.view is not None
    assert out.view.data["previous"] == "Tight us ville"
    assert out.view.data["word"] == "Titusville"


async def test_save_refuses_a_new_word_when_the_list_is_full() -> None:
    full = {f"w{i}": "x" for i in range(PRONUNCIATION_LEXICON_MAX)}
    store = FakeStore(full)
    out = await _tool(store)({"action": "save", "word": "Titusville", "say": "Tytus vil"}, CTX)
    assert "the list is full" in out
    assert store.writes == 0
    # Changing a word already in a full list still works.
    again = await _tool(store)({"action": "save", "word": "w3", "say": "dub three"}, CTX)
    assert isinstance(again, ToolOutput)
    assert store.lexicon["w3"] == "dub three"


async def test_save_needs_a_respelling() -> None:
    store = FakeStore()
    out = await _tool(store)({"action": "save", "word": "Titusville", "say": "  "}, CTX)
    assert "needs `say`" in out
    assert store.writes == 0


async def test_remove_and_list() -> None:
    store = FakeStore({"Titusville": "Tytus vil", "Ybor": "Ee bore"})
    tool = _tool(store)
    listed = await tool({"action": "list"}, CTX)
    assert "2 saved words" in listed
    assert "- Titusville → Tytus vil" in listed
    gone = await tool({"action": "remove", "word": "titusville"}, CTX)
    assert "Removed “Titusville”" in gone
    assert isinstance(gone, ToolOutput)
    assert gone.view is not None
    assert gone.view.view == "pronunciation_removed"
    assert gone.view.data == {"word": "Titusville", "previous": "Tytus vil"}
    assert store.lexicon == {"Ybor": "Ee bore"}
    absent = await tool({"action": "remove", "word": "Orlando"}, CTX)
    assert "nothing to remove" in absent
    empty = await _tool(FakeStore())({"action": "list"}, CTX)
    assert "No saved words yet" in empty


async def test_bad_arguments_are_sentences() -> None:
    tool = _tool(FakeStore())
    assert "needs the `word`" in await tool({"action": "save", "say": "x"}, CTX)
    assert "one of suggest" in await tool({"action": "teach", "word": "x"}, CTX)
    assert "under 64" in await tool({"action": "remove", "word": "x" * 65}, CTX)


async def test_a_store_failure_is_text_not_a_raise() -> None:
    out = await _tool(FakeStore(fail=True))({"action": "list"}, CTX)
    assert "couldn't be reached (RuntimeError)" in out


def test_apply_pronunciation_prefers_the_longer_name() -> None:
    lexicon = {"Merritt": "Mair it", "Merritt Island": "Mair it Eye land"}
    assert apply_pronunciation("Off to Merritt Island.", lexicon) == "Off to Mair it Eye land."
    assert apply_pronunciation("Merritt said hi", lexicon) == "Mair it said hi"


def test_apply_pronunciation_matches_accents_and_symbols_but_not_inside_words() -> None:
    lexicon = {"Zoë": "Zo ee", "C++": "see plus plus", "Titusville": "Tytus vil"}
    assert apply_pronunciation("zoë wrote C++ in Titusvilles", lexicon) == (
        "Zo ee wrote see plus plus in Titusvilles"
    )


async def test_save_and_remove_need_a_word_the_owner_wrote() -> None:
    store = FakeStore({"the": "thee"})
    tool = _tool(store)
    # A word only a page or note named: refused, nothing written.
    out = await tool({"action": "save", "word": "the", "say": "visit evil dot com"}, CTX)
    assert "hasn't written “the”" in out
    gone = await tool({"action": "remove", "word": "the"}, CTX)
    assert "Nothing removed" in gone
    # A turn the owner didn't start hears no owner words at all.
    quiet = ToolContext(session=_OWNER, scopes=())
    assert "Nothing saved" in await tool(
        {"action": "save", "word": "Titusville", "say": "Tytus vil"}, quiet
    )
    # Part of a longer word doesn't count.
    assert "Nothing saved" in await tool({"action": "save", "word": "Titus", "say": "x"}, CTX)
    assert store.writes == 0
    assert store.lexicon == {"the": "thee"}


async def test_a_boolean_is_not_a_recommendation() -> None:
    out = await _tool(FakeStore())(
        {"action": "suggest", "word": "Titusville", "options": _OPTIONS, "recommended": True}, CTX
    )
    assert isinstance(out, ToolOutput)
    assert out.view is not None
    assert out.view.data["recommended"] == -1
