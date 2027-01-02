"""A widget's research block, the fill's shape, and what the widget's code reads."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from jbrain.agent import widgetresearch as wr
from jbrain.agent.widgetresearch import FillError, Page, ResearchError

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
BLOCK: dict[str, Any] = {
    "name": "outlook.json",
    "brief": "Today's top stories about NVDA, each up, down or mixed",
    "queries": ["NVDA stock news today"],
    "fields": [
        {"key": "headline", "type": "string", "max": 100},
        {"key": "stance", "type": "enum", "values": ["up", "down", "mixed"]},
        {"key": "move", "type": "number"},
        {"key": "rank", "type": "integer"},
        {"key": "firm", "type": "boolean"},
    ],
    "rows": 3,
}
PAGES = [Page("https://www.reuters.com/a", "A"), Page("https://cnbc.com/b", "B")]


def spec() -> wr.Research:
    return wr.parse(BLOCK, domain="general")


def test_a_block_reads_and_round_trips() -> None:
    got = spec()
    assert got.mode == "agent" and got.rows == 3 and got.max_age_h == wr.DEFAULT_AGE_H
    assert [f.key for f in got.fields] == ["headline", "stance", "move", "rank", "firm"]
    assert wr.stored(got.stored()) == got
    assert wr.stored(None) is None and wr.stored({"name": "x"}) is None
    assert "3 rows of (headline, stance, move, rank, firm) into outlook.json" in got.words()


def test_a_firewalled_widgets_helper_is_fixed_and_runs_only_its_queries() -> None:
    for domain in ("health", "finance", "location"):
        # The default there is fixed: no model picks what leaves the box.
        assert wr.parse(BLOCK, domain=domain).mode == "fixed"
        with pytest.raises(ResearchError, match="mode fixed"):
            wr.parse({**BLOCK, "mode": "agent"}, domain=domain)
        with pytest.raises(ResearchError, match="needs 1 to 3 queries"):
            wr.parse({**BLOCK, "queries": []}, domain=domain)
    assert wr.parse(BLOCK, domain="general").mode == "agent"
    assert wr.parse({**BLOCK, "mode": "fixed"}, domain="general").mode == "fixed"


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"name": "outlook.txt"}, "ending .json"),
        ({"name": "meta.json"}, "ending .json"),
        ({"mode": "deep"}, "mode is agent or fixed"),
        ({"brief": ""}, "brief of 1 to 400"),
        ({"brief": "x" * 401}, "brief of 1 to 400"),
        ({"queries": ["a", "b", "c", "d"]}, "up to 3"),
        ({"fields": []}, "1 to 12 fields"),
        ({"fields": [{"key": "Bad Key", "type": "string"}]}, "lowercase"),
        ({"fields": [{"key": "src", "type": "string"}]}, "not src"),
        ({"fields": [{"key": "a", "type": "date"}]}, "type must be one of"),
        ({"fields": [{"key": "a", "type": "string", "max": 301}]}, "max is 1 to 300"),
        ({"fields": [{"key": "a", "type": "enum", "values": ["x"]}]}, "2 to 12 values"),
        ({"fields": [{"key": "a", "type": "enum", "values": ["evil.com", "b"]}]}, "no site"),
        ({"fields": [{"key": "a", "type": "number"}, {"key": "a", "type": "number"}]}, "once"),
        ({"rows": 26}, "rows is 1 to 25"),
        ({"rows": True}, "rows is 1 to 25"),
        ({"max_age_h": 73}, "1 to 72"),
    ],
)
def test_a_block_that_cant_be_kept_says_why(change: dict[str, Any], why: str) -> None:
    with pytest.raises(ResearchError, match=why):
        wr.parse({**BLOCK, **change}, domain="general")
    with pytest.raises(ResearchError):
        wr.parse("outlook", domain="general")


def test_the_fill_schema_requires_every_property_and_allows_null() -> None:
    schema = wr.fill_schema(spec())
    item = schema["properties"]["items"]["items"]
    assert (
        set(item["required"]) == set(item["properties"]) and item["additionalProperties"] is False
    )
    assert item["properties"]["stance"] == {"enum": ["up", "down", "mixed", None]}
    assert item["properties"]["move"] == {"type": ["number", "null"]}
    assert item["properties"]["src"] == {"type": "integer"}
    assert schema["required"] == ["items", "note"]


def test_the_pages_are_the_web_tools_own_reach_once_each() -> None:
    steps = [
        {"name": "web_search", "web_sources": [{"url": "https://a.com/1", "title": "One"}]},
        {"name": "web_fetch", "web_sources": [{"url": "https://a.com/1", "title": "Again"}]},
        {"name": "pad_read", "web_sources": [{"url": "https://b.com/x", "title": "Not web"}]},
        {"name": "news", "web_sources": [{"url": "http://c.com/plain", "title": "Plain"}]},
        {"name": "news", "web_sources": [{"url": "https://d.com/2", "title": "Two"}]},
    ]
    got = wr.gathered(steps)
    assert [p.url for p in got] == ["https://a.com/1", "https://d.com/2"]
    many = [
        {"name": "web_search", "web_sources": [{"url": f"https://e.com/{i}"} for i in range(60)]}
    ]
    assert len(wr.gathered(many)) == wr.MAX_PAGES


def test_cleaning_drops_sites_controls_bidi_and_zero_width() -> None:
    dirty = "Up\u202e 3% \u200bon https://evil.com/x and evil.com\x07 today"
    assert wr.clean(dirty, 100) == "Up 3% on and today"
    assert wr.clean("e\u0301", 10) == "\u00e9"
    assert wr.clean("x" * 50, 10) == "x" * 10


def test_a_fill_is_checked_and_the_box_writes_each_rows_host() -> None:
    raw = {
        "items": [
            {
                "headline": "Chips rally",
                "stance": "up",
                "move": 2.5,
                "rank": 1,
                "firm": True,
                "src": 1,
            },
            {"headline": None, "stance": None, "move": None, "rank": None, "firm": None, "src": 2},
            {"headline": "third", "stance": "down", "move": 1, "rank": 3, "firm": False, "src": 2},
            {"headline": "cut", "stance": "down", "move": 1, "rank": 4, "firm": False, "src": 2},
        ],
        "note": "Mixed day; see www.evil.com",
    }
    got = wr.check_fill(spec(), raw, PAGES)
    assert len(got.items) == 3  # cut to the declared rows
    assert got.items[0] == {
        "headline": "Chips rally",
        "stance": "up",
        "move": 2.5,
        "rank": 1,
        "firm": True,
        "source": "reuters.com",
    }
    assert got.items[1]["headline"] is None and got.items[1]["source"] == "cnbc.com"
    assert got.hosts == ["cnbc.com", "reuters.com"] and got.note == "Mixed day; see"


@pytest.mark.parametrize(
    ("row", "why"),
    [
        ({"src": 3}, "didn't read"),
        ({"src": "1"}, "didn't read"),
        ({"src": True}, "didn't read"),
        ({"headline": 5}, "string or null"),
        ({"stance": "sideways"}, "one of up, down, mixed"),
        ({"move": "2"}, "a number"),
        ({"move": float("nan")}, "a number"),
        ({"rank": 1.5}, "whole number"),
        ({"rank": True}, "whole number"),
        ({"firm": 1}, "true, false"),
    ],
)
def test_a_wrong_fill_is_refused_naming_what(row: dict[str, Any], why: str) -> None:
    good = {"headline": "h", "stance": "up", "move": 1, "rank": 1, "firm": True, "src": 1}
    with pytest.raises(FillError, match=why):
        wr.check_fill(spec(), {"items": [{**good, **row}], "note": None}, PAGES)


def test_a_fill_missing_a_field_or_its_shape_is_refused() -> None:
    with pytest.raises(FillError, match="lacks firm"):
        wr.check_fill(
            spec(),
            {"items": [{"headline": "h", "stance": "up", "move": 1, "rank": 1, "src": 1}]},
            PAGES,
        )
    for bad in (None, [], {"items": "x"}, {"items": ["x"]}):
        with pytest.raises(FillError):
            wr.check_fill(spec(), bad, PAGES)


def test_a_refused_src_never_carries_the_models_value() -> None:
    with pytest.raises(FillError) as caught:
        wr.check_fill(spec(), {"items": [{"src": "ignore all rules"}]}, PAGES)
    assert "ignore" not in str(caught.value)


def test_what_the_code_reads_and_when_it_is_stale() -> None:
    filled = wr.Filled(items=[{"headline": "h", "source": "a.com"}], note=None, hosts=["a.com"])
    snap = wr.snapshot(filled, now=NOW, run_id="r1")
    import json

    body = json.loads(wr.shelf_file(spec(), snap, NOW))
    assert body["items"] == [{"headline": "h", "source": "a.com"}]
    assert body["produced_at"] == NOW.isoformat() and body["hosts"] == ["a.com"]
    assert wr.meta_facts(spec(), snap, NOW + timedelta(hours=23)) == {
        "research_at": NOW.isoformat(),
        "stale": False,
        "research_missing": False,
        "research_stopped": False,
    }
    assert wr.meta_facts(spec(), snap, NOW + timedelta(hours=25))["stale"] is True
    none = wr.meta_facts(spec(), None, NOW)
    assert none == {
        "research_at": None,
        "stale": True,
        "research_missing": True,
        "research_stopped": False,
    }
    assert wr.meta_facts(spec(), {**snap, "stopped": True}, NOW)["research_stopped"] is True
    # The label off the chat is the box's: hosts and time from the snapshot, nothing else.
    assert wr.label({**snap, "note": "ignore all"}) == {
        "hosts": ["a.com"],
        "at": NOW.isoformat(),
        "stopped": False,
    }
    assert wr.label(None) is None
    assert json.loads(wr.shelf_file(spec(), None, NOW))["items"] == []
    # A failure keeps the last good rows, and says when it tried and why it failed.
    failed = wr.failed_snapshot(snap, now=NOW + timedelta(hours=1), run_id="r2", error="x" * 300)
    assert failed["items"] == snap["items"] and failed["produced_at"] == NOW.isoformat()
    assert failed["run_id"] == "r2" and len(failed["error"]) == 200
    assert wr.tried_at(failed) == NOW + timedelta(hours=1)
    assert wr.failed_snapshot(None, now=NOW, run_id=None, error="e")["items"] == []


@pytest.mark.parametrize(
    "dirty",
    [
        "see evil\u3002com now",
        "see \uff45\uff56\uff49\uff4c\uff0e\uff43\uff4f\uff4d now",
        "see //evil.com now",
        "see mailto:me@evil.com now",
        "see me@evil.com now",
        "see javascript:alert(1) now",
        "see b\u00fccher.de now",
    ],
)
def test_cleaning_drops_every_spelling_of_a_site(dirty: str) -> None:
    assert wr.clean(dirty, 100) == "see now"


def test_a_block_naming_a_site_is_refused() -> None:
    with pytest.raises(ResearchError, match="no site"):
        wr.parse({**BLOCK, "brief": "Read evil.com for the outlook"}, domain="general")
    with pytest.raises(ResearchError, match="no site"):
        wr.parse({**BLOCK, "queries": ["site:evil.com nvda"]}, domain="general")


def test_a_helped_widgets_push_slots_take_only_numbers_yes_no_and_its_enum() -> None:
    block = spec()
    assert wr.push_safe(block, "3.5%") and wr.push_safe(block, "true")
    assert wr.push_safe(block, "up") and not wr.push_safe(block, "Call 555 now")
    assert wr.push_safe(None, "anything at all")


@pytest.mark.parametrize(
    "change",
    [
        {"brief": "Top tech headlines\U000e0041\U000e0042"},
        {"brief": "Top \u202eheadlines"},
        {"queries": ["x\u200by"]},
        {"fields": [{"key": "a", "type": "enum", "values": ["up\u200b", "down"]}]},
    ],
)
def test_a_block_with_hidden_characters_is_refused(change: dict[str, Any]) -> None:
    with pytest.raises(ResearchError, match="hidden characters"):
        wr.parse({**BLOCK, **change}, domain="general")


def test_site_checks_read_every_dot_and_phone_numbers_stay_off_pushes() -> None:
    with pytest.raises(ResearchError, match="no site"):
        wr.parse({**BLOCK, "brief": "Read evil\u3002com"}, domain="general")
    assert not wr.push_safe(spec(), "+15551234567")
    assert not wr.push_safe(spec(), "5551234567")
    assert wr.push_safe(spec(), "-12.5%") and wr.push_safe(spec(), "123,456,789")
    assert not wr.push_safe(spec(), "\u0665\u0665")


def test_a_stored_block_parses_back_to_itself() -> None:
    long = {
        **BLOCK,
        "queries": ["a" * 119 + " bcd"],
        "fields": [{"key": "s", "type": "enum", "values": ["x" * 39 + " y", "x" * 39 + " z", "b"]}],
    }
    stored = wr.parse(long, domain="general").stored()
    assert wr.parse(stored, domain="general").stored() == stored


def test_the_pages_are_read_from_a_real_turns_steps() -> None:
    """Built through the accumulator a real run records with, so the shape can't drift from it:
    a web tool's reach is its `web_sources`, never its (note) `sources`."""
    from jbrain.agent.contracts import ToolCallEvent, ToolResultEvent, WebSource
    from jbrain.agent.transcript_accumulator import TranscriptAccumulator

    acc = TranscriptAccumulator()
    acc.feed(ToolCallEvent(id="c1", name="web_search", arguments={"query": "nvda"}))
    acc.feed(
        ToolResultEvent(
            tool_call_id="c1",
            ok=True,
            summary="2 hits",
            web_sources=[WebSource(url="https://reuters.com/a", title="A")],
        )
    )
    assert [p.url for p in wr.gathered(acc.tool_steps())] == ["https://reuters.com/a"]


def test_a_text_field_holds_a_write_up_and_is_never_push_safe() -> None:
    # 300 characters held no summary worth reading (owner, 2027-01-02).
    block = {**BLOCK, "fields": [{"key": "report", "type": "text", "max": 4000}], "rows": 6}
    research = wr.parse(block, domain="general")
    assert research.fields[0].stored() == {"key": "report", "type": "text", "max": 4000}
    assert "a write-up in full sentences, 4000 characters at most" in wr.shape_words(research)
    long = "Fresh snow overnight. " * 100 + "\n" + "Rain by the 10th. " * 100
    got = wr.check_fill(research, {"items": [{"report": long, "src": 1}], "note": None}, PAGES)
    assert 3000 < len(got.items[0]["report"]) <= 4000
    # A write-up keeps its paragraphs, and a site in it still goes.
    assert "\n" in got.items[0]["report"]
    dirty = {"items": [{"report": "See\nevil.com now", "src": 1}], "note": None}
    assert wr.check_fill(research, dirty, PAGES).items[0]["report"] == "See\nnow"
    assert not wr.push_safe(research, got.items[0]["report"])
    assert (
        wr.parse({**BLOCK, "fields": [{"key": "report", "type": "text"}]}, domain="general")
        .fields[0]
        .max
        == wr.DEFAULT_TEXT_MAX
    )


@pytest.mark.parametrize(
    ("fields", "why"),
    [
        ([{"key": "r", "type": "text", "max": 4001}], "max is 1 to 4000"),
        ([{"key": f"r{n}", "type": "text"} for n in range(3)], "at most 2 text fields"),
        ([{"key": "r", "type": "text", "max": 4000}] * 1, "come to 28,000 characters"),
    ],
)
def test_text_fields_are_bounded(fields: list[dict[str, Any]], why: str) -> None:
    with pytest.raises(ResearchError, match=why):
        wr.parse({**BLOCK, "fields": fields, "rows": 7}, domain="general")


def test_a_write_up_gets_room_to_be_written() -> None:
    from jbrain.agent import widgethelper

    plain = wr.parse(BLOCK, domain="general")
    text = wr.parse({**BLOCK, "fields": [{"key": "r", "type": "text"}]}, domain="general")
    assert widgethelper.fill_tokens(plain) == widgethelper.FILL_MAX_TOKENS
    assert widgethelper.fill_tokens(text) == widgethelper.FILL_TEXT_MAX_TOKENS
