"""The American-spelling gate (`scripts/american_spelling.py`) reads prose, never names.

It runs in CI over the whole repo, so a false hit on an identifier or a stored value
would push someone to rename data; these pin what it must and must not touch.
"""

import importlib.util
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "american_spelling.py"


def _load():
    spec = importlib.util.spec_from_file_location("american_spelling", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["american_spelling"] = mod
    spec.loader.exec_module(mod)
    return mod


AS = _load()
WORDS = AS.load_words()


def _hits(tmp_path, monkeypatch, name: str, text: str, fix: bool = False):
    monkeypatch.setattr(AS, "ROOT", tmp_path)
    (tmp_path / name).write_text(text, encoding="utf-8")
    hits = list(AS.check_file(name, WORDS, fix))
    return hits, (tmp_path / name).read_text(encoding="utf-8")


def test_prose_is_flagged_and_fixed_keeping_case(tmp_path, monkeypatch):
    hits, fixed = _hits(
        tmp_path, monkeypatch, "a.md", "Colour the centre.\nMake a favourite.", fix=True
    )
    assert len(hits) == 3
    assert fixed == "Color the center.\nMake a favorite."


def test_code_names_and_single_word_values_are_left_alone(tmp_path, monkeypatch):
    src = (
        'status = "cancelled"\n'
        "except asyncio.CancelledError:\n"
        "colour = pick(grey_level)\n"
        'msg = f"{colour} it is"\n'
        "# a colour comment\n"
        'label = "Make a favourite"\n'
    )
    hits, _ = _hits(tmp_path, monkeypatch, "a.py", src)
    assert [h.split(": ", 1)[1] for h in hits] == [
        "colour -> color",
        "favourite -> favorite",
    ]


def test_jsx_text_and_attributes(tmp_path, monkeypatch):
    src = (
        '<div aria-labelledby="x" className="grey">\n'
        "  <span>Pick a colour</span>\n"
        "</div>\n"
    )
    hits, _ = _hits(tmp_path, monkeypatch, "a.tsx", src)
    assert [h.split(": ", 1)[1] for h in hits] == ["colour -> color"]


def test_yaml_keys_and_lists_keep_their_spelling(tmp_path, monkeypatch):
    src = (
        "parameters:\n"
        "  favourite:\n"
        "    description: The name of a saved favourite.\n"
        "status_values: [active, cancelled]\n"
    )
    hits, _ = _hits(tmp_path, monkeypatch, "a.tool", src)
    assert [h.split(": ", 1)[1] for h in hits] == ["favourite -> favorite"]


def test_spelling_ok_marks_a_line(tmp_path, monkeypatch):
    line = "AMC Theatre colour  <!-- spelling-ok -->"
    hits, _ = _hits(tmp_path, monkeypatch, "a.md", line)
    assert hits == []


def test_word_list_leaves_out_words_whose_american_form_is_wrong():
    for word in ("disc", "gauge", "dialogue", "analyses", "traveller", "tonnes"):
        assert word not in WORDS
    assert WORDS["colour"] == "color"


def test_code_spans_fences_and_block_enums_are_left_alone(tmp_path, monkeypatch):
    md = "Run `jbrain set colour red` here.\n```\ncolour = 1\n```\nA colour.\n"
    hits, _ = _hits(tmp_path, monkeypatch, "b.md", md)
    assert [h.split(": ", 1)[1] for h in hits] == ["colour -> color"]
    tool = "status:\n  enum:\n    - cancelled\n"
    assert _hits(tmp_path, monkeypatch, "b.tool", tool)[0] == []


def test_format_keys_alternations_and_button_names(tmp_path, monkeypatch):
    py = 'a = "%(colour)s is set"\nb = r"the (colour|color) of it"\n'
    assert _hits(tmp_path, monkeypatch, "c.py", py)[0] == []
    tsx = '<span role="img" aria-label="favourite">\n  <StarIcon /> Make a favourite\n'
    hits, _ = _hits(tmp_path, monkeypatch, "c.tsx", tsx)
    assert len(hits) == 2
