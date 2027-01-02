"""The read-only tools: result formatting, RLS-scope passthrough to the
services, and the shipped sidecars bound + pinned to their versions."""

import dataclasses
import json
from datetime import UTC, datetime

from jbrain.agent.contracts import EntityRef, NoteSource
from jbrain.agent.externaltools import build_external_handlers
from jbrain.agent.grokipediatools import build_grokipedia_handlers
from jbrain.agent.hurricanetools import build_hurricane_handlers
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.portaltools import build_portal_handlers
from jbrain.agent.publicrecordstools import build_public_records_handlers
from jbrain.agent.readtools import (
    TOOLS_DIR,
    build_entity_handlers,
    build_read_handlers,
    build_registry,
    entity_view_objects,
    entity_view_ref,
    entity_view_sources,
    format_currency,
    format_entity,
    format_neighborhood,
    format_note,
    format_relations,
    format_search,
    format_wiki_article,
    neighborhood_entities,
    neighborhood_sources,
)
from jbrain.agent.researchtools import build_research_report_handlers
from jbrain.agent.toolfile import load_tool
from jbrain.agent.weatherhistorytools import build_weather_history_handlers
from jbrain.agent.weathertools import build_weather_handlers, build_weather_umbrella
from jbrain.agent.webtools import build_web_handlers
from jbrain.agent.wikiwritetools import build_wiki_write_handlers
from jbrain.connectors.base import ConnectorRegistry
from jbrain.connectors.medical import medical_connectors
from jbrain.db.session import SessionContext
from jbrain.notes.service import NoteInfo
from jbrain.search.service import SearchResponse, SearchResult
from jbrain.web import (
    CourtListenerClient,
    FederalRegisterClient,
    GrokipediaClient,
    HurricaneClient,
    NhcGisClient,
    NhcSurgeClient,
    NppesClient,
    NwsClient,
    SearxngClient,
    WeatherClient,
    WeatherHistoryClient,
    WebFetcher,
    WikidataClient,
)
from jbrain.web.portals import FlSunbizResolver

CTX = ToolContext(session=SessionContext(principal_kind="owner"), scopes=("general",))


def result(
    note_id: str = "n1",
    domain: str = "general",
    snippet: str = "hello world",
    chunk_id: str = "c1",
) -> SearchResult:
    return SearchResult(
        note_id=note_id,
        chunk_id=chunk_id,
        snippet=snippet,
        match="both",
        score=1.0,
        domain=domain,
        destination=None,
        created_at=datetime(2026, 6, 1, tzinfo=UTC),
        body_preview="...",
        attachment_count=0,
        source_kind="note",
        source_anchor=None,
    )


def note(note_id: str = "n1", domain: str = "health", body: str = "BP 120/80") -> NoteInfo:
    return NoteInfo(
        id=note_id,
        client_id="c",
        domain=domain,
        destination=None,
        body=body,
        created_at=datetime(2026, 6, 1, tzinfo=UTC),
    )


class FakeSearch:
    def __init__(self, resp: SearchResponse):
        self.resp = resp
        self.calls: list[tuple] = []

    async def search(self, ctx, q, domain, limit):  # noqa: ANN001
        self.calls.append((ctx, q, domain, limit))
        return self.resp


class FakeNotes:
    def __init__(self, stored: NoteInfo | None):
        self.stored = stored

    async def get_note(self, ctx, note_id):  # noqa: ANN001
        return self.stored if self.stored is not None and note_id == self.stored.id else None


def entity_view(entity_id: str = "e1") -> dict:
    return {
        "id": entity_id,
        "kind": "Person",
        "canonical_name": "Odette Hopkins",
        "status": "active",
        "domain": "general",
        "aliases": ["Odette"],
        "predicates": [
            {
                "predicate": "spouse",
                "qualifier": "",
                "current": {
                    "predicate": "spouse",
                    "statement": "married to Jeff",
                    "object_entity_id": "e2",
                    "object_entity_name": "Jeff",
                    "object_entity_domain": "general",
                },
                "history": [],
            },
            {"predicate": "employer", "qualifier": "", "current": None, "history": []},
        ],
        "inbound": [{"entity_id": "e2", "name": "Jeff", "predicate": "spouse", "statement": "..."}],
        "mentions": [
            # Two mentions in one note plus one in another: the view lists
            # DISTINCT notes newest-first, first mention per note winning.
            {
                "note_id": "n1",
                "snippet": "met **Odette** at the lake",
                "created_at": datetime(2026, 6, 20, tzinfo=UTC),
                "domain": "general",
                "note_created_at": datetime(2026, 6, 20, tzinfo=UTC),
            },
            {
                "note_id": "n1",
                "snippet": "Odette again",
                "created_at": datetime(2026, 6, 20, tzinfo=UTC),
                "domain": "general",
                "note_created_at": datetime(2026, 6, 20, tzinfo=UTC),
            },
            {
                "note_id": "n2",
                "snippet": "Odette started lisinopril",
                "created_at": datetime(2026, 6, 1, tzinfo=UTC),
                "domain": "health",
                "note_created_at": datetime(2026, 6, 1, tzinfo=UTC),
            },
        ],
    }


class FakeEntities:
    def __init__(
        self,
        view: dict | None,
        matches: list[dict] | None = None,
        related: list[dict] | None = None,
        currency: dict[str, list[dict]] | None = None,
        owner_id: str | None = None,
        vicinity: dict | None = None,
        analyte: dict[str, list[dict]] | None = None,
    ):
        self.view = view
        self.owner_id = owner_id
        self.matches = matches or []
        self.related = related or []
        self.currency = currency or {}
        self.analyte = analyte or {}
        self.analyte_calls: list[list[str]] = []
        self.vicinity = vicinity
        self.searched: list[tuple] = []
        self.traversed: list[tuple] = []
        self.walked: list[tuple] = []
        self.currency_calls: list[list[str]] = []

    async def entity_view(self, ctx, entity_id):  # noqa: ANN001
        return self.view if self.view is not None and entity_id == self.view["id"] else None

    async def owner_entity_id(self, ctx):  # noqa: ANN001
        return self.owner_id

    async def list_entities(self, ctx, q=None, kind=None, limit=200):  # noqa: ANN001
        self.searched.append((q, kind, limit))
        return self.matches

    async def relate(self, ctx, anchor_id, predicates, limit=8):  # noqa: ANN001
        self.traversed.append((anchor_id, tuple(predicates), limit))
        return self.related

    async def neighborhood(self, ctx, entity_id, *, depth=2, kinds="both", total_cap=75):  # noqa: ANN001
        self.walked.append((entity_id, depth, kinds, total_cap))
        if self.vicinity is not None and entity_id == self.vicinity["anchor"]:
            return self.vicinity
        return None

    async def note_currency(self, ctx, note_ids):  # noqa: ANN001
        self.currency_calls.append(list(note_ids))
        return {n: self.currency[n] for n in note_ids if n in self.currency}

    async def analyte_currency(self, ctx, chunk_ids):  # noqa: ANN001
        self.analyte_calls.append(list(chunk_ids))
        return {c: self.analyte[c] for c in chunk_ids if c in self.analyte}


def stale(
    status: str = "superseded",
    entity_id: str = "e9",
    entity_name: str = "Sarah",
    predicate: str = "homeLocation",
    qualifier: str = "",
    stale_value: str = "Sarah lives in Austin.",
    current_value: str | None = "Sarah lives in Denver.",
) -> dict:
    return {
        "entity_id": entity_id,
        "entity_name": entity_name,
        "predicate": predicate,
        "qualifier": qualifier,
        "status": status,
        "stale_value": stale_value,
        "current_value": current_value,
    }


def analyte_stale(
    status: str = "superseded",
    entity_id: str = "e9",
    analyte: str = "Platelet count",
) -> dict:
    return {"entity_id": entity_id, "analyte": analyte, "status": status}


def handlers(
    search_resp: SearchResponse | None = None,
    stored: NoteInfo | None = None,
    currency: dict[str, list[dict]] | None = None,
    analyte: dict[str, list[dict]] | None = None,
):
    resp = search_resp if search_resp is not None else SearchResponse(degraded=False, results=[])
    return build_read_handlers(
        FakeSearch(resp),  # type: ignore[arg-type]
        FakeNotes(stored),  # type: ignore[arg-type]
        FakeEntities(None, currency=currency, analyte=analyte),  # type: ignore[arg-type]
    )


# --- formatting ----------------------------------------------------------


def test_format_search_lists_results() -> None:
    out = format_search(SearchResponse(degraded=False, results=[result(snippet="eggs and coffee")]))
    assert "note n1 [general]" in out and "eggs and coffee" in out


def test_format_search_surfaces_wiki_hits_and_sources_stay_notes() -> None:
    from jbrain.agent.readtools import search_sources
    from jbrain.search.service import WikiSearchResult

    wiki = WikiSearchResult(
        article_id="a1",
        title="Priya Nair",
        blurb="a pediatrician",
        entity_kind="Person",
        domain="general",
        snippet="founded the clinic",
        match="both",
        score=2.0,
    )
    resp = SearchResponse(degraded=False, results=[wiki, result(snippet="eggs")])
    out = format_search(resp)
    # The wiki article is surfaced as a read_wiki target; the note line is still there.
    assert 'wiki "Priya Nair" [general]' in out
    assert "note n1 [general]" in out
    # Structured source cards stay note-only (the wiki hit is in the prose, not a NoteSource).
    sources = search_sources(resp)
    assert [s.note_id for s in sources] == ["n1"]


def test_format_search_empty_and_degraded() -> None:
    assert (
        format_search(SearchResponse(degraded=False, results=[])) == "No matching notes in scope."
    )
    degraded = format_search(SearchResponse(degraded=True, results=[result()]))
    assert degraded.startswith("(keyword-only search")


def test_format_note_includes_body_and_domain() -> None:
    assert format_note(note(body="my note")) == "note n1 [health] 2026-06-01\nmy note"


# --- currency overlay ----------------------------------------------------


def test_format_currency_inlines_the_current_value_for_superseded() -> None:
    out = format_currency([stale()])
    assert "currency overlay" in out
    assert "Sarah.homeLocation: SUPERSEDED" in out
    assert "Current value: Sarah lives in Denver." in out  # inlined, not just a pointer
    assert "read_entity e9 for the current value" in out


def test_format_currency_distinguishes_retracted_and_pending() -> None:
    out = format_currency(
        [
            stale(status="retracted", current_value=None),
            stale(status="pending_review", predicate="birthDate", current_value=None),
        ]
    )
    assert "RETRACTED — no longer asserted" in out
    assert "PENDING REVIEW — unverified" in out


def test_format_currency_empty_is_blank() -> None:
    assert format_currency([]) == ""


def test_format_currency_qualifier_in_the_address() -> None:
    out = format_currency([stale(predicate="name", qualifier="nickname")])
    assert "Sarah.name.nickname:" in out


def test_format_search_flags_a_hit_whose_note_has_stale_facts() -> None:
    resp = SearchResponse(degraded=False, results=[result(note_id="n1"), result(note_id="n2")])
    out = format_search(resp, {"n1": [stale(), stale(status="retracted")]})
    assert "⚠ 2 fact(s) here are no longer current (retracted, superseded)" in out
    assert "read_entity e9" in out
    # The clean hit (n2) carries no flag.
    n2_line = [ln for ln in out.splitlines() if "note n2" in ln][0]
    assert "⚠" not in n2_line


def test_format_search_flags_a_stale_analyte_value_by_chunk() -> None:
    # The hit's chunk (c1) quotes a value whose backing reading is pending review.
    resp = SearchResponse(degraded=False, results=[result(note_id="n1")])
    out = format_search(resp, {}, {"c1": [analyte_stale(status="pending_review")]})
    assert "⚠ a value here is no longer the current reading (pending): Platelet count" in out
    assert "read_labs (or read_entity e9)" in out


def test_format_search_analyte_flag_is_chunk_precise() -> None:
    # Two hits, different chunks; only the one whose chunk backs a stale value is flagged.
    r1 = result(note_id="n1", chunk_id="c1")
    r2 = result(note_id="n2", chunk_id="c2")  # a different chunk — its value is current
    out = format_search(
        SearchResponse(degraded=False, results=[r1, r2]),
        {},
        {"c1": [analyte_stale()]},
    )
    n2_line = [ln for ln in out.splitlines() if "note n2" in ln][0]
    assert "current reading" in out  # n1/c1 is flagged
    assert "⚠" not in n2_line  # n2/c2 quotes a live value — no flag


# --- handlers ------------------------------------------------------------


async def test_search_tool_forwards_scope_and_query() -> None:
    fake = FakeSearch(SearchResponse(degraded=False, results=[result()]))
    tools = build_read_handlers(fake, FakeNotes(None), FakeEntities(None))  # type: ignore[arg-type]
    out = await tools["search"]({"query": "groceries", "limit": 3}, CTX)
    assert "note n1" in out
    # The handler ran the search under the session's scope, with its query.
    assert fake.calls == [(CTX.session, "groceries", None, 3)]


async def test_search_tool_surfaces_structured_sources() -> None:
    results = [
        result(note_id="a", snippet="<mark>eggs</mark>"),
        result(note_id="b", domain="health"),
    ]
    out = await handlers(SearchResponse(degraded=False, results=results))["search"](
        {"query": "x"}, CTX
    )
    assert isinstance(out, ToolOutput)
    # One source per hit — id, domain, snippet — for the response's cards.
    assert out.sources == (
        NoteSource(note_id="a", domain="general", snippet="<mark>eggs</mark>"),
        NoteSource(note_id="b", domain="health", snippet="hello world"),
    )


async def test_search_tool_rejects_empty_query() -> None:
    out = await handlers()["search"]({"query": "  "}, CTX)
    assert isinstance(out, ToolOutput)
    assert "non-empty query" in out and out.sources == ()


async def test_read_note_found_surfaces_a_source() -> None:
    tools = handlers(stored=note(note_id="abc", domain="health", body="line one\nline two"))
    out = await tools["read_note"]({"note_id": "abc"}, CTX)
    assert isinstance(out, ToolOutput)
    assert "line one" in out
    assert out.sources == (NoteSource(note_id="abc", domain="health", snippet="line one"),)


async def test_read_note_missing_has_no_source() -> None:
    out = await handlers(stored=note(note_id="abc"))["read_note"]({"note_id": "other"}, CTX)
    assert isinstance(out, ToolOutput)
    assert "in scope" in out and out.sources == ()


async def test_read_note_hides_a_held_meal_note() -> None:
    """A meal photo's note is held until the owner approves the meal (FOOD_TRACKER_PLAN.md F4):
    not yet a note of his record, so the agent reads nothing of it."""
    held = dataclasses.replace(note(note_id="abc", body="Meal photo"), ingest_state="held")
    out = await handlers(stored=held)["read_note"]({"note_id": "abc"}, CTX)
    assert isinstance(out, ToolOutput)
    assert "in scope" in out and out.sources == ()


async def test_read_note_needs_an_id() -> None:
    out = await handlers()["read_note"]({}, CTX)
    assert isinstance(out, ToolOutput)
    assert "needs a note_id" in out


async def test_read_note_appends_the_currency_overlay() -> None:
    tools = handlers(
        stored=note(note_id="abc", body="Sarah lives in Austin."),
        currency={"abc": [stale()]},
    )
    out = await tools["read_note"]({"note_id": "abc"}, CTX)
    assert isinstance(out, ToolOutput)
    assert "Sarah lives in Austin." in out  # the original note prose
    assert "SUPERSEDED" in out and "Current value: Sarah lives in Denver." in out


async def test_search_tool_flags_stale_hits_and_scopes_the_lookup() -> None:
    resp = SearchResponse(degraded=False, results=[result(note_id="n1")])
    entities = FakeEntities(None, currency={"n1": [stale(status="retracted", current_value=None)]})
    tools = build_read_handlers(FakeSearch(resp), FakeNotes(None), entities)  # type: ignore[arg-type]
    out = await tools["search"]({"query": "where does sarah live"}, CTX)
    assert "no longer current (retracted)" in out
    assert entities.currency_calls == [["n1"]]  # looked up exactly the hit notes


async def test_search_tool_flags_a_stale_analyte_value_scoped_by_chunk() -> None:
    resp = SearchResponse(degraded=False, results=[result(note_id="n1", chunk_id="c1")])
    entities = FakeEntities(None, analyte={"c1": [analyte_stale(status="superseded")]})
    tools = build_read_handlers(FakeSearch(resp), FakeNotes(None), entities)  # type: ignore[arg-type]
    out = await tools["search"]({"query": "platelets"}, CTX)
    assert "no longer the current reading (superseded): Platelet count" in out
    assert entities.analyte_calls == [["c1"]]  # keyed on the hit's chunk, not its note


async def test_search_tool_flags_value_facts_by_chunk_not_note() -> None:
    """A superseded `value` fact surfaces via the chunk-precise analyte flag only —
    the note-level flag drops `value` predicates, so a hit is not double-reported."""
    resp = SearchResponse(degraded=False, results=[result(note_id="n1", chunk_id="c1")])
    entities = FakeEntities(
        None,
        currency={"n1": [stale(predicate="value", entity_name="Potassium")]},
        analyte={"c1": [analyte_stale(status="superseded", analyte="Platelet count")]},
    )
    tools = build_read_handlers(FakeSearch(resp), FakeNotes(None), entities)  # type: ignore[arg-type]
    out = await tools["search"]({"query": "labs"}, CTX)
    assert "fact(s) here are no longer current" not in out  # note-level flag suppressed
    assert "no longer the current reading (superseded): Platelet count" in out


def test_format_entity_shows_kind_aliases_and_edges() -> None:
    out = format_entity(entity_view())
    assert "Odette Hopkins [Person]" in out  # the schema.org kind
    assert "also known as: Odette" in out
    # A relationship edge surfaces the target's id so the model can chain into
    # read_entity (the "my wife's name" traversal).
    assert "- spouse: married to Jeff → Jeff (id=e2)" in out
    assert "Jeff spouse this" in out  # inbound edge
    # Source notes list DISTINCT notes with ids the model can read_note —
    # the entity is the doorway into the prose, not just a mention count.
    assert "source notes (2 total, newest first" in out
    assert "- note n1 [general] 2026-06-20: met **Odette** at the lake" in out
    assert "- note n2 [health] 2026-06-01: Odette started lisinopril" in out
    assert out.count("note n1") == 1  # two mentions in n1 collapse to one line


def test_format_entity_shows_a_plain_value_apart_from_its_sentence() -> None:
    """Shown only the sentence, the agent read "Dr. Rosado's specialty is neurology." AS
    the stored value and offered to tidy a value that was exactly "neurology"."""
    view = entity_view()
    view["predicates"] = [
        {
            "predicate": "specialty",
            "qualifier": "",
            "current": {
                "predicate": "specialty",
                "statement": "Dr. Rosado's specialty is neurology.",
                "value_json": {"value": "neurology"},
                "object_entity_id": None,
            },
            "history": [],
        }
    ]
    out = format_entity(view)
    assert "- specialty: neurology (stated: “Dr. Rosado's specialty is neurology.”)" in out


def test_format_entity_says_when_the_id_was_merged_away() -> None:
    """A tombstoned id serves its survivor, and says so — never a live-looking stub."""
    view = entity_view()
    view["merged_from"] = "gone-1"
    assert "id gone-1 was merged into this record" in format_entity(view)
    assert "was merged" not in format_entity(entity_view())


def test_format_entity_caps_source_notes_and_counts_the_rest() -> None:
    view = entity_view()
    view["mentions"] = [
        {
            "note_id": f"n{i}",
            "snippet": f"snippet {i}",
            "created_at": datetime(2026, 6, 28 - i, tzinfo=UTC),
            "domain": "general",
            "note_created_at": datetime(2026, 6, 28 - i, tzinfo=UTC),
        }
        for i in range(7)
    ]
    out = format_entity(view)
    assert "source notes (7 total" in out
    assert "note n4" in out and "note n5" not in out  # top 5 listed, rest counted
    assert "(+2 more" in out


def test_entity_view_sources_are_note_cards_for_the_listed_notes() -> None:
    sources = entity_view_sources(entity_view())
    assert sources == (
        NoteSource(note_id="n1", domain="general", snippet="met **Odette** at the lake"),
        NoteSource(note_id="n2", domain="health", snippet="Odette started lisinopril"),
    )


def test_entity_view_objects_are_chips_for_relationship_edges() -> None:
    objects = entity_view_objects(entity_view())
    assert objects == (EntityRef(entity_id="e2", label="Jeff", domain="general"),)


def test_entity_view_ref_carries_the_subjects_facts_for_grounding() -> None:
    # The read subject itself, with its current-fact statements — so a claim answered
    # from one of those facts grounds against the fact text, not just the name.
    ref = entity_view_ref(entity_view("abc"))
    assert ref == EntityRef(
        entity_id="abc",
        label="Odette Hopkins",
        domain="general",
        aliases=["Odette"],
        facts=["married to Jeff"],
    )


async def test_read_entity_found_and_missing() -> None:
    tools = build_entity_handlers(FakeEntities(entity_view("abc")))  # type: ignore[arg-type]
    found = await tools["read_entity"]({"entity_id": "abc"}, CTX)
    assert isinstance(found, ToolOutput)
    assert "Odette Hopkins" in found
    # The listed source notes ride along as openable cards.
    assert [s.note_id for s in found.sources] == ["n1", "n2"]
    # The subject leads — carrying its current-fact statements so an answer from one
    # of its facts grounds (not just its name/aliases) — then the spouse edge's
    # target rides along as a chip the PWA can linkify.
    assert found.entities == (
        EntityRef(
            entity_id="abc",
            label="Odette Hopkins",
            domain="general",
            aliases=["Odette"],
            facts=["married to Jeff"],
        ),
        EntityRef(entity_id="e2", label="Jeff", domain="general"),
    )
    assert "in scope" in await tools["read_entity"]({"entity_id": "other"}, CTX)


async def test_read_entity_needs_an_id() -> None:
    tools = build_entity_handlers(FakeEntities(None))  # type: ignore[arg-type]
    assert "needs an entity_id" in await tools["read_entity"]({}, CTX)


async def test_read_entity_resolves_the_owner_sentinel() -> None:
    # The model's natural reach for the owner is read_entity "me" — resolve the
    # sentinel to the owner entity so it is one successful call, not a failed guess.
    fake = FakeEntities(entity_view("abc"), owner_id="abc")
    tools = build_entity_handlers(fake)  # type: ignore[arg-type]
    for sentinel in ("me", "Me", "owner", "myself"):
        out = await tools["read_entity"]({"entity_id": sentinel}, CTX)
        assert "Odette Hopkins" in out, sentinel


async def test_read_entity_sentinel_without_a_me_entity_reports_absent() -> None:
    # No owner entity yet (a graph with no Me) → the sentinel resolves to nothing,
    # and the tool says so rather than reading a bogus id.
    tools = build_entity_handlers(FakeEntities(None, owner_id=None))  # type: ignore[arg-type]
    assert "in scope" in await tools["read_entity"]({"entity_id": "me"}, CTX)


async def test_find_entity_surfaces_refs_and_passes_the_query() -> None:
    matches = [
        {
            "id": "e1",
            "kind": "Person",
            "canonical_name": "Odette",
            "domain": "general",
            "aliases": ["Odette Hopkins"],
        },
        {"id": "e2", "kind": "Person", "canonical_name": "Odette R.", "domain": "health"},
    ]
    fake = FakeEntities(None, matches)
    out = await build_entity_handlers(fake)["find_entity"](  # type: ignore[arg-type]
        {"name": "odette", "kind": "Person"}, CTX
    )
    assert isinstance(out, ToolOutput)
    assert "id=e1" in out  # the model gets ids to chain into read_entity
    # Aliases ride along so the PWA can link a prose name that isn't the label.
    assert out.entities == (
        EntityRef(entity_id="e1", label="Odette", domain="general", aliases=["Odette Hopkins"]),
        EntityRef(entity_id="e2", label="Odette R.", domain="health"),
    )
    assert fake.searched == [("odette", "Person", 8)]


async def test_find_entity_handles_no_match_and_empty_name() -> None:
    none = await build_entity_handlers(FakeEntities(None, []))["find_entity"](  # type: ignore[arg-type]
        {"name": "ghost"}, CTX
    )
    assert isinstance(none, ToolOutput) and "No entity matching" in none and none.entities == ()
    empty = await build_entity_handlers(FakeEntities(None))["find_entity"]({}, CTX)  # type: ignore[arg-type]
    assert "needs a name" in empty


async def test_relate_anchors_on_the_owner_and_maps_the_relationship_word() -> None:
    related = [
        {
            "id": "e9",
            "kind": "Person",
            "canonical_name": "Odette",
            "domain": "general",
            "aliases": ["Odette Hopkins"],
            "predicate": "spouse",
        }
    ]
    fake = FakeEntities(None, related=related)
    out = await build_entity_handlers(fake)["relate"]({"relationship": "wife"}, CTX)  # type: ignore[arg-type]
    assert isinstance(out, ToolOutput)
    # The edge → entity line carries the id so the model can read it for the name.
    assert "spouse → Odette [Person] (general) id=e9" in out
    assert out.entities == (
        EntityRef(entity_id="e9", label="Odette", domain="general", aliases=["Odette Hopkins"]),
    )
    # No `from` → anchored on the owner ("Me"); "wife" mapped to the spouse predicate.
    anchor, preds, _ = fake.traversed[0]
    assert anchor is None
    assert "spouse" in preds


async def test_relate_passes_the_from_anchor_and_handles_no_match() -> None:
    fake = FakeEntities(None, related=[])
    out = await build_entity_handlers(fake)["relate"](  # type: ignore[arg-type]
        {"relationship": "manager", "from": "e1"}, CTX
    )
    assert isinstance(out, ToolOutput) and "No 'manager' relationship" in out and out.entities == ()
    assert fake.traversed[0][0] == "e1"  # the explicit anchor flows through


async def test_relate_needs_a_relationship() -> None:
    out = await build_entity_handlers(FakeEntities(None))["relate"]({}, CTX)  # type: ignore[arg-type]
    assert "needs a relationship" in out


def test_format_relations_shows_the_edge_and_ids() -> None:
    out = format_relations(
        [
            {
                "id": "e9",
                "kind": "Person",
                "canonical_name": "Odette",
                "domain": "general",
                "predicate": "spouse",
            }
        ]
    )
    assert out == "- spouse → Odette [Person] (general) id=e9"


# --- neighborhood (the n-hop vicinity tool) --------------------------------


def vicinity(anchor_id: str = "e0") -> dict:
    """A canned SqlAnalysisRepo.neighborhood result: anchor + one neighbor per
    hop (mixed edge kinds along the hop-2 path) and one connecting note."""
    return {
        "anchor": anchor_id,
        "depth": 2,
        "entities": [
            {
                "id": anchor_id,
                "name": "Me",
                "kind": "person",
                "domain": "general",
                "hop": 0,
                "path": "Me",
            },
            {
                "id": "e2",
                "name": "Odette",
                "kind": "person",
                "domain": "general",
                "hop": 1,
                "path": "Me -spouse-> Odette",
            },
            {
                "id": "e3",
                "name": "Dr. Patel",
                "kind": "person",
                "domain": "health",
                "hop": 2,
                "path": "Me -spouse-> Odette -co-mention(note n7)-> Dr. Patel",
            },
        ],
        "notes": [
            {"note_id": "n7", "domain": "health", "hop": 1, "connects": ["Odette", "Dr. Patel"]},
        ],
    }


def test_format_neighborhood_groups_hops_and_lists_connecting_notes() -> None:
    lines = format_neighborhood(vicinity()).splitlines()
    assert lines[0] == "Me [person] (general) id=e0 — neighborhood within 2 hop(s):"
    assert "hop 1:" in lines and "hop 2:" in lines
    # format_relations' line idiom: name, kind, domain, a chainable id — plus
    # the one connecting path the traversal kept.
    assert "- Odette [person] (general) id=e2 — Me -spouse-> Odette" in lines
    assert (
        "- Dr. Patel [person] (health) id=e3 — Me -spouse-> Odette -co-mention(note n7)-> Dr. Patel"
    ) in lines
    # The connecting note carries a read_note-able id and WHO it ties together.
    assert "connecting notes:" in lines
    assert "- note n7 (hop 1) — Odette, Dr. Patel" in lines


def test_format_neighborhood_lonely_anchor() -> None:
    lonely = {"anchor": "e0", "depth": 2, "entities": vicinity()["entities"][:1], "notes": []}
    out = format_neighborhood(lonely)
    assert "no connected entities in scope." in out
    assert "connecting notes:" not in out


def test_neighborhood_chips_are_entities_and_note_sources() -> None:
    assert neighborhood_entities(vicinity()) == (
        EntityRef(entity_id="e0", label="Me", domain="general"),
        EntityRef(entity_id="e2", label="Odette", domain="general"),
        EntityRef(entity_id="e3", label="Dr. Patel", domain="health"),
    )
    # The snippet names why the note surfaced — the body was never fetched.
    assert neighborhood_sources(vicinity()) == (
        NoteSource(note_id="n7", domain="health", snippet="connects Odette, Dr. Patel"),
    )


async def test_neighborhood_defaults_anchor_to_owner_and_forwards_args() -> None:
    fake = FakeEntities(None, owner_id="e0", vicinity=vicinity())
    out = await build_entity_handlers(fake)["neighborhood"]({}, CTX)  # type: ignore[arg-type]
    assert isinstance(out, ToolOutput)
    assert "neighborhood within 2 hop(s)" in out
    # No anchor → the owner's entity, with the ratified defaults.
    assert fake.walked == [("e0", 2, "both", 75)]
    assert out.entities == neighborhood_entities(vicinity())
    assert out.sources == neighborhood_sources(vicinity())


async def test_neighborhood_resolves_sentinels_clamps_and_validates() -> None:
    fake = FakeEntities(None, owner_id="e0", vicinity=vicinity())
    tools = build_entity_handlers(fake)  # type: ignore[arg-type]
    # A sentinel anchor resolves to the owner; hops/limit clamp to the caps.
    await tools["neighborhood"]({"anchor": "Me", "hops": 9, "limit": 900}, CTX)
    assert fake.walked[-1] == ("e0", 3, "both", 75)
    await tools["neighborhood"](
        {"anchor": "e0", "hops": 0, "kinds": "co-mentions", "limit": 5}, CTX
    )
    assert fake.walked[-1] == ("e0", 1, "co-mentions", 5)
    bad = await tools["neighborhood"]({"anchor": "e0", "kinds": "webs"}, CTX)
    assert "kinds must be" in bad
    assert len(fake.walked) == 2  # the invalid call never reached the repo


async def test_neighborhood_misses_quietly() -> None:
    # No Me entity yet → the owner default resolves to nothing.
    no_me = build_entity_handlers(FakeEntities(None, owner_id=None))  # type: ignore[arg-type]
    assert "in scope" in await no_me["neighborhood"]({}, CTX)
    # An unknown/out-of-scope anchor is a quiet miss (RLS makes them one thing).
    tools = build_entity_handlers(FakeEntities(None, vicinity=vicinity()))  # type: ignore[arg-type]
    assert "in scope" in await tools["neighborhood"]({"anchor": "ghost"}, CTX)


# --- registry + version guard --------------------------------------------


def test_build_registry_binds_the_shipped_sidecars() -> None:
    # build_memory_handlers only closes over the service (never calls it at build
    # time), so a placeholder stands in for the registry-shape assertion.
    registry = build_registry(
        FakeSearch(SearchResponse(False, [])),  # type: ignore[arg-type]
        FakeNotes(None),  # type: ignore[arg-type]
        FakeEntities(None),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        ConnectorRegistry(medical_connectors("http://rx", "http://mp")),
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]  # wiki reader
        build_wiki_write_handlers(object(), object(), object()),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]  # location repo
        object(),  # type: ignore[arg-type]  # device repo
        {
            **build_web_handlers(SearxngClient(""), WebFetcher()),
            **build_grokipedia_handlers(GrokipediaClient()),
            **build_public_records_handlers(
                CourtListenerClient(""),
                WikidataClient(""),
                NppesClient(""),
                FederalRegisterClient(""),
            ),
            **build_portal_handlers(WebFetcher(), (FlSunbizResolver(""),)),
            **build_weather_umbrella(
                build_weather_handlers(WeatherClient("", ""), object(), NwsClient(""))[  # type: ignore[arg-type]
                    "weather"
                ],
                build_weather_history_handlers(
                    WeatherHistoryClient(""),
                    WeatherClient("", ""),
                    object(),  # type: ignore[arg-type]
                )["weather_history"],
                build_hurricane_handlers(
                    HurricaneClient(""),
                    WeatherClient("", ""),
                    object(),  # type: ignore[arg-type]
                    NhcGisClient(""),
                    NwsClient(""),
                    NhcSurgeClient(""),
                )["hurricane"],
            ),
        },
        object(),  # type: ignore[arg-type]  # city geocoder
        object(),  # type: ignore[arg-type]  # sessionmaker (query_server_metrics)
        object(),  # type: ignore[arg-type]  # external reverse geocoder
        external_handlers=build_external_handlers(object(), object()),  # type: ignore[arg-type]
        research_report_handlers=build_research_report_handlers(object(), object()),  # type: ignore[arg-type]
    )
    # The `web` (opt-in) permission class — never offered to the default knowledge
    # agent (allow=None) at any scope. current_location is on-box but rides this gate;
    # so do the archivist's memory tools (owner-only scratchpad, archivist-only) — they
    # sit with the web tools here.
    web = {
        # The chat's pad (agent/padtools.py): its own text files, jerv's by allowlist.
        "pad_read",
        "pad_write",
        "pad_edit",
        "pad_delete",
        # Shared pads (agent/sharedpadtools.py): reached only through the turn's pass.
        "shared_pads",
        "web_search",
        "news",
        "science_search",
        "image_search",
        "web_fetch",
        "current_location",
        "nearby_places",
        "navigate",
        "weather",
        "archivist_memory_read",
        "archivist_memory_write",
        # The note conversation's `ask_owner` — always wired (the note_conversations
        # table always exists), reachable only by the `note_ingest` allowlist and kept
        # out of curator's wildcard by NEVER_DEFAULT.
        "ask_owner",
        # jmolt's scratchpad tools are `web`-classed (jmolt-only), always wired (the
        # jmolt_scratch table always exists), like archivist memory above.
        "scratch_list",
        "scratch_read",
        "scratch_write",
        "scratch_manage",
        # jmolt's journal tool is `web`-classed (jmolt-only), always wired (the
        # jmolt_journal table always exists) — its append-only line to its human.
        "journal",
        # jmolt's time_left tool is `web`-classed (jmolt-only), always wired — reports how
        # much of its nightly hour remains from the trusted local clock.
        "time_left",
        # jmolt_observe is `web`-classed (jmolt_observer-only): jerv's read-only lens on
        # jmolt's record, always wired (the jmolt tables always exist), never the curator
        # wildcard.
        "jmolt_observe",
        # The Traveller rules persona's tools, `web`-classed (traveller_rules-only) and always
        # wired: the RPG tables and the book corpus always exist.
        "rpg_characters",
        "rpg_campaigns",
        "rpg_game_log",
        "traveller_rules_search",
        "traveller_rules_read",
        "rpg_character_describe",
        # The Grokipedia umbrella is `web`-classed (jerv-only): search/traverse xAI's
        # encyclopedia and pull citations via grokipedia(action=…), never the curator wildcard.
        "grokipedia",
        # The public_records umbrella is `web`-classed (jerv-only): free keyless records
        # lookups by name across court/identity/license/federal_register via
        # public_records(sources=…), never offered to the curator wildcard.
        "public_records",
        # portal_search is `web`-classed (jerv + research children): queries a dynamic STATE
        # government portal by name via portal_search(jurisdiction, kind), never the curator
        # wildcard.
        "portal_search",
        # The spawn primitive is `web`-classed + NEVER_DEFAULT: offered to jerv (and
        # research/review children) by allowlist, never to the curator wildcard.
        "spawn_subagent",
        "wait_subagents",
        # jerv's crew tools and the helpers' own (agent/crew.py), all NEVER_DEFAULT.
        "check_helpers",
        "stop_helper",
        "message_helper",
        "ask_jerv",
        "report_progress",
        "tell_helper",
        # A child's own plan from jerv (`plan` on a spawn task), worked step by step.
        "work_step",
        "desk_share",
        "desk_handoff",
        # external_video is the `web`-classed (jerv-only) umbrella (search/list/read/show/
        # channel) over the external-source video corpus, via a purpose-built scope, never the
        # curator wildcard.
        "external_video",
        # remove_external_video is `web`-classed (jerv-only): stages an owner-approved removal.
        "remove_external_video",
        # The deep-research report library (docs/plans/DEEP_RESEARCH_TOOL_PLAN.md) —
        # `web`-classed (jerv-only), reading/managing the research-report corpus via a
        # purpose-built scope, never the curator wildcard.
        "research_report",
        "remove_research_report",
        # jerv's per-conversation planning tools are `web`-classed (jerv-only), over the
        # owner-only agent_session_plans table, never offered to the curator wildcard.
        "plan",
        "update_task",
        "save_report",
        # write_document is `web`-classed (jerv-only): a Markdown document as a chat artifact.
        "write_document",
        # pronunciation is `web`-classed (jerv-only): the owner's read-aloud word list.
        "pronunciation",
        "news_briefing",
        # reminder is `web`-classed (jerv-only): it starts a turn in the chat when it goes off.
        "reminder",
        # future_task is `web`-classed (jerv-only): work booked for a later turn in the chat.
        "future_task",
    }
    shipped = {
        "search",
        "current_time",
        # A bounded pause, domain-less like the clock read beside it.
        "wait",
        # Exact arithmetic. `read`-class and domain-less like `current_time` — it reads
        # nothing at all — so the curator wildcard holds it alongside the knowledge tools.
        "calculate",
        "read_wiki",
        "file_correction",
        "request_rebuild",
        "add_source_exclusion",
        "read_note",
        "read_entity",
        "find_entity",
        "relate",
        "neighborhood",
        "query_server_metrics",
        "read_lists",
        "read_list",
        "create_list",
        "add_list_item",
        "check_list_item",
        "remove_list_item",
        "read_appointments",
        "read_appointment",
        "manage_appointment",
        "read_labs",
        "read_encounters",
        "read_food_log",
        "read_weight",
        "read_sleep",
        "read_heart_rate",
        "lookup_food",
        "recall",
        "memory_read",
        "memory_edit",
        "remember",
        "propose_correction",
        "make_intake_link",
        "propose_merge",
        "correct_fact",
        "merge_entities",
        # The note persona's graph writes. On THIS registry because the owner's reply
        # into a note thread is an ordinary /chat turn and this is the registry it
        # consults — they were dropped here for a wave, which left the reply turn
        # allowlisted for two tools it was never offered. Reachable by `note_ingest`
        # alone: both are in NEVER_DEFAULT and in no other profile's allowlist.
        "resolve_entity",
        "assert_fact",
        "lookup_medication",
        "lookup_condition",
        "geocode_reverse",
        "where_is",
        "where_was_i",
        "device_status",
        "home_status",
        "nearby_now",
        "location_history",
        "location_query",
        "time_at_place",
        "find_when_at",
        "save_place",
        "where_are_my_tiles",
        "wifi_devices",
        "wifi_device_history",
        # The note persona's standing instructions (AGENT_INGEST_CONVERSATION_PLAN D15).
        # Registered — a handler must exist for the sidecar — but reachable by nobody:
        # both are in NEVER_DEFAULT and in no profile's allowlist, so registration here
        # is the binding, not a grant (asserted in test_agent_prefstools.py).
        "prefs_read",
        "prefs_write",
        # The note conversation's whole-note reading (`AGENT_INGEST_REWRITE.md` R1),
        # bound on this registry for the same reason `resolve_entity`/`assert_fact` are:
        # the owner's REPLY into a note thread is an ordinary /chat turn, and a name
        # allowlisted with no sidecar here is a verb the reply turn can never dispatch.
        "close_reading",
        # The chat's artifacts by name (migration 0316): its own state, no domain past it.
        "name_artifact",
        "find_artifacts",
        # The catalog's full text for a tool listed in one line (agent/toolguide.py).
        "tool_explain",
        *web,
    }
    assert registry.names() == shipped
    # The connector tools are external (no domain restriction). The geocode and
    # location read tools are location-domain, so a general-only scope doesn't see
    # them; a location scope sees the full set.
    location = {
        "geocode_reverse",
        "where_is",
        "where_was_i",
        "device_status",
        "home_status",
        "nearby_now",
        "location_history",
        "location_query",
        "time_at_place",
        "find_when_at",
        "save_place",
        "where_are_my_tiles",
        "wifi_devices",
        "wifi_device_history",
    }
    # The standing-instruction tools are `read`/`sensitive`, not `web`, so only
    # NEVER_DEFAULT keeps them out of the wildcard's set — which is the whole reason
    # they are in it (AGENT_INGEST_CONVERSATION_PLAN constraint 9). The on-reply pair is
    # here for the same reason and a sharper one: they are bound on the chat registry,
    # because the owner's reply IS a chat turn (D8), so NEVER_DEFAULT is the only thing
    # standing between a force-supersede and the curator's wildcard.
    never_default = {
        "prefs_read",
        "prefs_write",
        "correct_fact",
        "merge_entities",
        # And the graph writes, now that this registry binds them for the reply turn
        # (D8). Dropping their sidecars used to be the outer lock; NEVER_DEFAULT is what
        # replaced it, so a regression here hands `assert_fact` to curator's wildcard.
        "resolve_entity",
        "assert_fact",
        "close_reading",
        # The catalog trigger: on a wildcard list it would brief curator's tools to one line.
        "tool_explain",
    }
    # The web tools are the opt-in `web` class: never offered to the default
    # knowledge agent (allow=None), regardless of scope — only jerv allowlists them.
    assert {t.name for t in registry.schemas_for({"general"})} == (
        shipped - location - web - never_default
    )
    assert {t.name for t in registry.schemas_for({"location"})} == shipped - web - never_default
    # jerv's allowlist surfaces exactly the web tools and nothing else.
    assert {t.name for t in registry.schemas_for(set(), web)} == web


def test_sidecars_pinned_to_their_versions() -> None:
    """Editing a tool's behavior must be a deliberate version bump (the CI guard)."""
    pins = {
        # The note conversation's graph writes (AGENT_INGEST_CONVERSATION_PLAN.md W3).
        # These two descriptions are the model's whole instruction on how to record a
        # note's meaning — the batch shape, the handle discipline, the quote rule — so a
        # silent edit to either is a behavior change to every note the box ingests.
        # v4 is R1b: the model's own `confidence` field is DELETED (§3.3/O3b), and the
        # hold clause is rewritten from advice into the pass's obligation, because the
        # review card that used to be filed beside it is gone.
        # v5 is the O15 ruling: an attribute collision now makes the NEWEST value live
        # instead of parking both sides, so a replacement can be the resolution of a real
        # disagreement rather than housekeeping. The prose names that result and makes
        # asking the owner about it the pass's obligation — the only notice he gets.
        "assert_fact.tool": (
            "assert_fact",
            5,
            "8dd7afd8d4d1155738a89578c80da4416835d3f289a29cbfb10ecb55c0947295",
        ),
        # v3 names the two things whose ABSENCE made a note about the owner's own dog
        # resolve one surface and record `Boss.hasName -> "Boss"` — two calls to store
        # that Boss is called Boss. (1) Jeff is an ENTITY, resolved as "Me": most notes
        # are about him or about something of his, and the fact the note is making is the
        # one that joins them; the old prose said only "never a role word", which rules
        # out "my dog" and left nothing to attach it to. (2) Resolving a name already
        # stores what the thing is called, so a `hasName` fact about the name just
        # resolved records nothing — and it was the whole of what the owner could see the
        # pass do. This is a CALIBRATION change: description text is the lever
        # (TOOL_SURFACE.md), so the rewrite is the behavior change.
        "resolve_entity.tool": (
            "resolve_entity",
            3,
            "58c10a98e444d5d33f965d83137c6dc01ae6b80e8511eac36f7e9dea03f45832",
        ),
        # v2 is `distinguish` plus the current-facts half of the result
        # (`AGENT_INGEST_REWRITE.md` R1/§3.4), and the bump is the point: both are ACI
        # changes to a version-pinned sidecar.
        # v2 is R1b's half of the same rewrite: one channel, so the hold clause states
        # what the pass owes rather than what it might do.
        # v3 is the O15 ruling, the same paragraph assert_fact v5 gains: a replacement
        # that resolved a DISAGREEMENT is not housekeeping, and asking the owner about it
        # is the pass's obligation.
        # v4 asks `subject` for the NAME rather than the handle. Both have always
        # worked — `NoteGraphWriter.lookup` is `by_name=True` for a subject, "a subject is
        # an entity by definition" — and the handle is the one the model was told to
        # prefer, so the owner's own arguments block read `subject: "e1"`. The `object`
        # side keeps handles: there a handle is the only way to say "I mean the entity"
        # rather than a word that looks like one.
        "close_reading.tool": (
            "close_reading",
            6,
            "68b0c24e8951b7fa4cb16b900f1c8b57c2a60d1b6a0ae7c47217eecefa0e7e02",
        ),
        # The on-reply half (D8): reachable only from a turn the owner sent, and each
        # force-supersedes or folds, so the wording is the contract for what a reply may
        # do to the graph.
        "correct_fact.tool": (
            "correct_fact",
            2,
            "becabce6a226ac12c43a1970dc139058727ce13e8044c8fbb90cf6c78fb661b0",
        ),
        "merge_entities.tool": (
            "merge_entities",
            3,
            "4597d4843a8c808fff824ecc4b4c26d8f577710f35256a9177a92ca24cd45a79",
        ),
        "aprs_recent.tool": (
            "aprs_recent",
            4,
            "577fac4a370f18732cb7f9cb71a8a4e540ba565f92676c2979cc82622552c50d",
        ),
        # v1 folds sdr_listen, sdr_stop and sdr_aprs_logging (TOOL_CATALOG_PLAN.md T1).
        "radio.tool": (
            "radio",
            1,
            "0b3086bb969920080abe898d6c546b7376b9faeedbcbb9c08863153e8f9f768c",
        ),
        # v2 of both: they point at `radio` rather than `sdr_listen`.
        "sdr_read.tool": (
            "sdr_read",
            2,
            "4fd70cf13ce79ad96e65073e216d791c97c53f3f4ccf0c25d36c648af063c094",
        ),
        "sdr_signal.tool": (
            "sdr_signal",
            2,
            "0f50935aad9152e80017eb8f1db83a7e5d5d1c916aac1c8e8fabf3bbd716976a",
        ),
        "search.tool": (
            "search",
            2,
            "b67c76b8f8bf8a7a0910fbbaed57d35332c787bec7c9408c07219b3acc982ac4",
        ),
        "grokipedia.tool": (
            "grokipedia",
            2,
            "463d51aca67f498367696d05d51d26ebbde78d314e746ed80ff2650fbb9728aa",
        ),
        "read_note.tool": (
            "read_note",
            2,
            "5ab04ed74de5965d5bf67befcb0071c9ea9edc1e4b16d00871c373e216296a40",
        ),
        "read_entity.tool": (
            "read_entity",
            5,
            "6945efaa7e62f9290326119c779ea17f4e7e186e3fc1e3c71b2c4d0be02b03a6",
        ),
        # find_entity v3: the example name in the description is a placeholder.
        "find_entity.tool": (
            "find_entity",
            3,
            "09aa8a04bb421f3fc310f1d2a81091c7da7d2c56193ccca648d02ededbdb096b",
        ),
        "relate.tool": (
            "relate",
            2,
            "826d35a411f61531c903ef6033ae8cb7a4a43e72443e473447afe22bd1aad40a",
        ),
        "neighborhood.tool": (
            "neighborhood",
            1,
            "2467a92dbe6f5d6737dbb036ead5900dedd41fc5077d6346e15d4f7859a9f288",
        ),
        "read_lists.tool": (
            "read_lists",
            1,
            "6006f9bc4e80e0dc264686d15520574e34f09919c315a947f59df9ca24621b72",
        ),
        "read_list.tool": (
            "read_list",
            2,
            "c10af93b2a238b8811c599e17c63b70adeec696477f144e77b48ad404fcabbba",
        ),
        "create_list.tool": (
            "create_list",
            1,
            "38b00d1ef10ae6ca013bed8b797a4220c49528f05bd2a8da0ca9abf4937eaf33",
        ),
        "add_list_item.tool": (
            "add_list_item",
            1,
            "b0f1dedb8bcacfad5af1b7ae495dea059e7a164965b71d3cda96324bfbaea49e",
        ),
        "check_list_item.tool": (
            "check_list_item",
            1,
            "cb981f0e953158d154aca08da4040059cee7b2608b881e16bf08e910ad27004d",
        ),
        "remove_list_item.tool": (
            "remove_list_item",
            1,
            "a2b43edbfe32b4397bebbf11f029ea086d6ad3d6391acb01bcb4c76937a0b54c",
        ),
        "recall.tool": (
            "recall",
            1,
            "a4854e45215e2d36f77a163ce02650ebd0167a383a96dd6f6f75459def4f9332",
        ),
        "memory_read.tool": (
            "memory_read",
            1,
            "1f6e2ff3084afbe2e752fc9fccf64b60a242692d1744af75a85f8b8b96c506e8",
        ),
        "memory_edit.tool": (
            "memory_edit",
            1,
            "2ff5624584b3474d65c8f1b66aa9f1f807d7343b957368c6ed1ef40cadb08efd",
        ),
        "remember.tool": (
            "remember",
            1,
            "194945fe66eb4a4ca5ab179da3b22541036de073a3f0c15e7bf2dc6763fce0ba",
        ),
        "propose_correction.tool": (
            "propose_correction",
            3,
            "3b0f675e18a9484412d1309a3552522278ddda8b0c2d73c64eb3e332af9ad06c",
        ),
        "make_intake_link.tool": (
            "make_intake_link",
            3,
            "e8bec8c70f9af1ab3742a9a50eb6a9d7e6d5b74fc2807d4bdb0301cbac627daf",
        ),
        "propose_merge.tool": (
            "propose_merge",
            1,
            "2dc2c76d99bfcb2ffcc9f91747b506b595b08588714b5a4cd97cac9823e91fc1",
        ),
        # v3: answered from the box's own RxNorm/MedlinePlus copy first; the staged NLM
        # request is only the fallback on a miss (MEDICAL_REFS.md).
        "lookup_medication.tool": (
            "lookup_medication",
            3,
            "46674ce84a9ec9d8ca848c3a563e2137d909bc6dcd6705b1043c97343c74706b",
        ),
        "lookup_condition.tool": (
            "lookup_condition",
            3,
            "807eda6070bc8593f072b9ea6f1bd7504869516b30e276a650d3b001ccb6b99d",
        ),
        "read_appointments.tool": (
            "read_appointments",
            2,
            "64144267313d8eebcd5cb0326965b2c4d8a4b571bfa96882c3616d7aa1022dff",
        ),
        "read_labs.tool": (
            "read_labs",
            2,
            "1ef5711ff422c89d3a4afe51d28c309d9f7c11487f495de94f57e087124a4174",
        ),
        "read_encounters.tool": (
            "read_encounters",
            1,
            "537bb247f07b51d14ef10a1fd980dfd757aea5e61e663419a68b322e30de7983",
        ),
        "read_appointment.tool": (
            "read_appointment",
            2,
            "6b69d63372c148b38627546053b092dd9079995774945ce88773c7ed2a0254d5",
        ),
        "manage_appointment.tool": (
            "manage_appointment",
            3,
            "641ceb26c0382a48c0fa20994953fe7e6fd70809abfcc8558641534c55f97911",
        ),
        "read_wiki.tool": (
            "read_wiki",
            1,
            "16c880ea78ce613abb9373ec926a3a266bc40cff04176aaa49f59b87a89c2997",
        ),
        "file_correction.tool": (
            "file_correction",
            1,
            "00bdff904f7d167f0e865ce11ec01e0221d0de7570a589c531ee2af61a69d87d",
        ),
        "request_rebuild.tool": (
            "request_rebuild",
            1,
            "3e26e964361fc0f20826ae116661700603253a93bd0459f6ad276225157a9e1c",
        ),
        "add_source_exclusion.tool": (
            "add_source_exclusion",
            1,
            "216ca56795bcb7484aa43b7d14b4bf970c717a463e3b8af71d77dfd2c13eccf8",
        ),
        "geocode_reverse.tool": (
            "geocode_reverse",
            2,
            "e6a3e9bd05accc6aa1e72ea4c12f165f9840873c39ba6b01cde5130db9c69ce6",
        ),
        # v2: refused only in a chat without the location domain (2026-12-25).
        "where_is.tool": (
            "where_is",
            2,
            "ba03b37e3d24dcdefd64ac9a5c8b551d033603156bb284f60541a4147bdbc326",
        ),
        # v2: refused only in a chat without the location domain (2026-12-25).
        # v1: one of the owner's Tiles plays its song from the box (T4).
        "ring_tile.tool": (
            "ring_tile",
            1,
            "7cfe55bef7862d5112844e931c6a1e58271aa789ed7a47b71b242869df8ab8b2",
        ),
        # v1: the owner's Tile Bluetooth trackers, behind the chat's Location switch.
        "where_are_my_tiles.tool": (
            "where_are_my_tiles",
            1,
            "eeb9ef64862b79defc0ee6d1fe994eb356fd4c093c92801c9565a90f1c66a619",
        ),
        "where_was_i.tool": (
            "where_was_i",
            2,
            "7234c12f2815f53692a3e55d3bff7d4a0d8a8682ae6b22860ecacf24091ce499",
        ),
        # v2: refused only in a chat without the location domain (2026-12-25).
        "device_status.tool": (
            "device_status",
            2,
            "4f53aefa987bdb0a628869372e3e99e29f776e9ec70ebe893328c2417a4b7499",
        ),
        # v2: refused only in a chat without the location domain (2026-12-25).
        "home_status.tool": (
            "home_status",
            2,
            "90fcc2209e69d066822d11a6c23b01750db18059b6d626c914ac3f530c3129cf",
        ),
        # v2: refused only in a chat without the location domain (2026-12-25).
        "nearby_now.tool": (
            "nearby_now",
            2,
            "e3f5e739c4c5e663d4d337dfacb0aa18ed118552c69543e70fa89e42fc0f8d59",
        ),
        # v3: stops off every saved place are named from the on-box map (2026-12-25).
        "location_history.tool": (
            "location_history",
            5,
            "a03aab504b406870eb64e376724229a64a8aa2051916db73ce90b9798c460961",
        ),
        # v2: chat-scope refusal wording; show opts into the card (2026-12-25).
        "location_query.tool": (
            "location_query",
            4,
            "368f284bd66c1d727222b9522c08bcd2edef6d06dce06c29f780a7eac9f915c1",
        ),
        # v2: refused only in a chat without the location domain (2026-12-25).
        "time_at_place.tool": (
            "time_at_place",
            2,
            "6ed9510a1cd6f33ed648d82877026c6bf3188d9c04ce59777852c75c53eb09ad",
        ),
        # v2: refused only in a chat without the location domain (2026-12-25).
        "find_when_at.tool": (
            "find_when_at",
            2,
            "c2894f3d92c59a85ea1a13350448c799e722854eb6ba4eb18dd53d186733348d",
        ),
        # v2: refused only in a chat without the location domain (2026-12-25).
        "save_place.tool": (
            "save_place",
            2,
            "956691e4ec82329de594c0f37cc8c4f7407d7286703fa6cfa89bb7c61f4cea5a",
        ),
        "current_time.tool": (
            "current_time",
            1,
            "1139d8705fe31c1738afc01d13487a27626339de11b370cbafea4a446f35e02c",
        ),
        # v4: a background narration ends the wait too.
        "wait.tool": (
            "wait",
            4,
            "9687f5a3d43d4a5dd7d5bacac84b7dff0ab9a9977dc00e7a881a3fb280165fa7",
        ),
        # v2: dice_at_least / dice_at_most / dice_exactly, and a bad probability is a bad formula.
        "calculate.tool": (
            "calculate",
            2,
            "94c87228079c565b83e2a755da6ea8f1edad7a91934384a96d30410e33976085",
        ),
        # v2: checks are asserts, and a failed check means the numbers are not reported.
        # v3: `pad` and `versions`, the chat's pad files in the working folder.
        # v4: `audio`, music tracks as WAVs under audio/ (owner, 2026-12-20).
        # v5: `artifacts`, any of the chat's artifacts under artifacts/, and the analysis
        # libraries (numpy, scipy, pandas, Pillow, soundfile, OpenCV) in the sandbox.
        # v6: sympy and sgp4 in the sandbox, and never an orbit model rebuilt by hand.
        # v7: American spelling, no change in what it does.
        "run_python.tool": (
            "run_python",
            7,
            "22b0e328ea85d7f3554c088c1b94e58b3dc659812cbff1694d93a7a52412d35e",
        ),
        # The chat's pad (agent/padtools.py): text files kept, read by line, edited in
        # place and versioned, so long work is never retyped from memory.
        # v2: a version reference goes to a tool that builds from your work, not any tool.
        "pad_read.tool": (
            "pad_read",
            3,
            "e981a0f8dfba82921a821139dfead85c1b9065c04ef5be50034ba52b7d6f0dc2",
        ),
        # v2: only a tool that builds on the box takes a pad: reference.
        # v4: text over ~3,000 characters goes here first, and a tool moves it here if not.
        # v5: American spelling, no change in what it does.
        "pad_write.tool": (
            "pad_write",
            5,
            "4c4ddcc1fb334b9b387cd9c5d7e77faab13078d656c1e78271050a712cb33d35",
        ),
        "pad_edit.tool": (
            "pad_edit",
            2,
            "6aa7a489c0c9fe2219783413cb6d35ec9d5bd5011bc3d2b8999d85ba018992af",
        ),
        # pad_read/write/edit/delete v+1: a `shared:<pad>` name works on a shared pad
        # (docs/archive/SHARED_PADS_PLAN.md S2).
        "shared_pads.tool": (
            "shared_pads",
            1,
            "40a3199c4480d85cd0e37c5362501e4ac2ae62650a6b0c4a84d82084390e6d6a",
        ),
        "pad_delete.tool": (
            "pad_delete",
            2,
            "b133f754db63b4a89670a12716859d4adc788e05e737c11352c250fc10bb3cef",
        ),
        "current_location.tool": (
            "current_location",
            7,
            "3c3afcf27074fbbf0f4b711f3480b891a78c36608217f74e7fc520bc3f46525e",
        ),
        # v2: American spelling, no change in what it does.
        "nearby_places.tool": (
            "nearby_places",
            2,
            "d66fa6982eadb25a85564b07aaaf4b2e9dd12c86472e5b26c239240dcfdadd52",
        ),
        # Google Maps navigation to the nearest match, no question back (owner, 2027-01-01).
        "navigate.tool": (
            "navigate",
            1,
            "240cacffc7f2053f627a9ec7f44ebb35594890d04e1477fcc280f71d68da38d0",
        ),
        # v5: Tavily became the primary index, so the tool exposes its controls — `sites`,
        # `exclude_sites`, `exact`, `depth` — and teaches when to reach for each instead of
        # rewording (the 2026-10-03 Titusville turn reworded one query twenty times).
        "web_search.tool": (
            "web_search",
            8,
            "6926829193583726757456f79f7b9c771585d95f540ecf233fc67872436f771c",
        ),
        # v1 folds news_search and news_feed into one tool (TOOL_CATALOG_PLAN.md T1).
        "news.tool": (
            "news",
            1,
            "7a138d3a87f393e1e893a5c2ede8f8fab23d8ec32f98a21955a845d76da701ad",
        ),
        "science_search.tool": (
            "science_search",
            1,
            "f14a716caf625961f96daf93fcf920b1f19c4fb05048bd0d3a11cb74df058824",
        ),
        # Real photos over SearXNG's images category, direct image addresses from many sites.
        "image_search.tool": (
            "image_search",
            1,
            "337b9b89ddfd844de32ea1fbcd67f86e1390dd3a9379c9ee52e558673f39fca0",
        ),
        "moltbook.tool": (
            "moltbook",
            1,
            "09b73e217740472cc2efe2244fb563965c9dac04a3f6a1cefd1b7be282daae57",
        ),
        "scratch_list.tool": (
            "scratch_list",
            1,
            "67f87ebf6156386893f97fb514f9830604f19f0ee53cbec3d9db295f28054ded",
        ),
        "scratch_read.tool": (
            "scratch_read",
            2,
            "babbfed3eb456a7be7843098b18c2517d7886a479e0a900692e5e4985e14b9f3",
        ),
        "scratch_write.tool": (
            "scratch_write",
            3,
            "16e36f0330c8caa92576c4a483d8e70de813021629c62d529bedbec214e05352",
        ),
        "scratch_manage.tool": (
            "scratch_manage",
            1,
            "df360becc928bd3db53a510808965b3958b6f1a0a99cfeb47faf18c73ab3d472",
        ),
        "journal.tool": (
            "journal",
            1,
            "1ebc724f34bf259c4a587848494b4c5f48f8f53d59246171f19b7022353fc897",
        ),
        "time_left.tool": (
            "time_left",
            1,
            "3e86f85f0dceb1a833623fc2752be9b568f9daeb13666aee3ee38a1840dc07a6",
        ),
        "moltbook_post.tool": (
            "moltbook_post",
            3,
            "b57bd9fa4e6d36b61e74465de0217f5ca56a41c3fb494e355a05fa17dac29f69",
        ),
        "moltbook_comment.tool": (
            "moltbook_comment",
            3,
            "7a59ba5329ca699cbfa6a05397def7243f9a73f2ac7d5e9b6ba943a5c679bebb",
        ),
        "moltbook_vote.tool": (
            "moltbook_vote",
            2,
            "e6828b5cf239fa05991096d67311438f5ed7fdb0656be87e03bae53ff73dd0d4",
        ),
        "moltbook_social.tool": (
            "moltbook_social",
            2,
            "dde604a65490736d970d578fd72f4a4e275a06b35a0f1d4ac6764d7aeb63d7b7",
        ),
        "moltbook_profile_update.tool": (
            "moltbook_profile_update",
            1,
            "dc17a1bb6e6714a914442331eb7e9ff8dce3e3ba1c4f8b4ebfb8bd5205958c67",
        ),
        "jmolt_observe.tool": (
            "jmolt_observe",
            4,
            "636b14551df38e562a5ee22659e87674973e93ccdc158f3b673573ff3e3f7e8e",
        ),
        # The Traveller rules persona's tools (v1). v2 of search, read and characters: a
        # snippet isn't the rule, a miss isn't a missing book, a sheet read stays above.
        "rpg_characters.tool": (
            "rpg_characters",
            2,
            "995c5a14467b110ab65865370e0b22299be8f41b8859e92966e99d9a809e6798",
        ),
        "rpg_campaigns.tool": (
            "rpg_campaigns",
            1,
            "7c041cce8698f2c06708779a0868f49caed2607d6ebc09981edbaddb14f658fb",
        ),
        "rpg_game_log.tool": (
            "rpg_game_log",
            1,
            "68a4fa7b7a519a5651ae28a97e6ce1d3f2b839806086b590a103d68497f6ada9",
        ),
        "traveller_rules_search.tool": (
            "traveller_rules_search",
            2,
            "694c8c687f3bbe62be36c923ad8dcebae6de3512ff109d28c79d03cdaa5758a7",
        ),
        "traveller_rules_read.tool": (
            "traveller_rules_read",
            2,
            "35a4e3da7f329b30168cb46b4c3873dbee6c7ef9f4fc97017921374ee693fd0a",
        ),
        "rpg_character_describe.tool": (
            "rpg_character_describe",
            1,
            "fc2718e8623cb151ca2d7066be7890ba1584384a04dbfd332b2a46fea63c47e9",
        ),
        # v13: one sentence on reading a public GitHub repo/folder/file from a snapshot
        # (GITHUB_FETCH_PLAN.md) — no new params, the schema is unchanged.
        # v16: trimmed by half (tool catalog T1); every rule kept, said once. v17: a channel page
        # lists its streams, and a read gives up after 90 s.
        "web_fetch.tool": (
            "web_fetch",
            17,
            "cc55c0ce2550636592cd775e5b71156fdb939115fc28b23c74db749dd660ae0e",
        ),
        "portal_search.tool": (
            "portal_search",
            2,
            "0421e4d24f36bfdfb67845bf7d4451258c9ac2532b0ca482a22e3bcb42af73bf",
        ),
        "public_records.tool": (
            "public_records",
            4,
            "aa506e5826104d10d056bc22af4094565dfa998f380bf14fc3adbe452445db76",
        ),
        # Names, notes and Final / Source marks on a chat's artifacts, and the search over them.
        # v2: a picture, track or video made earlier in the same turn is named by its id.
        # v3: Final / Source replace the keeper mark (`role`, `source_for`).
        # v4: American spelling, no change in what it does.
        "name_artifact.tool": (
            "name_artifact",
            4,
            "ce52c60cfb6ab9fcd45d63ce14780bb6b6df2cbc624334b27517fdf8fa8bedf0",
        ),
        # v2: a chat's plans are artifacts, and `plan` lists what one plan's steps made.
        # v3: filter by `role`, or to one final's sources (`source_for`).
        "find_artifacts.tool": (
            "find_artifacts",
            3,
            "13f204c5ccb69d56314ee467186627cbb097c0a63e080a5b1a301c059ce3d975",
        ),
        "read_artifact.tool": (
            "read_artifact",
            1,
            "d8ac9d5aeb6dd3326d0a45e2824a9120466c0ec5a577176a56749f3aae7c925e",
        ),
        "analyze_image.tool": (
            "analyze_image",
            3,
            "e5bf0cfb7019958bc3088639943a0e5d024c5b64f5674930c783966374bbe538",
        ),
        # v2: text over the picture goes on a canvas page, not render_html (FIGURE_TOOL_PLAN F2).
        # v3 (generate) and v4 (edit): `model`, standard or hd, the FLUX.2 klein 9B (owner,
        # 2026-12-15).
        # v6: picks hd itself for a crowded scene, a face close-up or a retry.
        # v7: a refusal for memory no longer offers a smaller size, which needs no less.
        "generate_image.tool": (
            "generate_image",
            7,
            "54a9b70b838f90c6164790c2d53b3291e5fec3ef532814e91d03449863eeb2bf",
        ),
        # v3: `seconds`, and loops cut clear of the track's intro and ending (owner, 2026-12-14).
        "make_loop.tool": (
            "make_loop",
            3,
            "949901068e2e1c681f00fae6f3a0afc15f2d69540ca487a5d8610347fb8e1469",
        ),
        "track_lyrics.tool": (
            "track_lyrics",
            1,
            "160a54467b8f521a38c66667d6fc1fa35e7f72505aec074db0bd3c8f086e4abf",
        ),
        # Where a track is silent, and its loudness over time (owner, 2026-12-20).
        "track_levels.tool": (
            "track_levels",
            1,
            "c62214cfc000e331ff2248bf09e006fa7b2ff8d3ab86edc310e9b079c56bdf45",
        ),
        # YuE2's song edits (YUE2_MUSIC_PLAN Y3): one call carries the whole change (owner,
        # 2026-12-18: "make sure agent tool is updated to be not peacemeal").
        # v2: key, tempo and longer (YuE2 Y6), done to the score in code. v3: `remove` and
        # `keep` (Y5), a stems mix of the exact take on any song. v4 (and track_score v2): a
        # song is also found by its name, for one made on the Music screen (owner, 2026-12-19).
        # v5: `levels`, a stem turned down or up rather than off ("drums at 50%"). v6: a score
        # edit in a chat returns as it starts (agent/musicrenders.py).
        "edit_music.tool": (
            "edit_music",
            6,
            "887954e34fa661894d69515eef05703ec76a06404fc95e763d9aa2a173f088cd",
        ),
        # A chat track's render followed, and one no longer wanted stopped (musicrenders).
        "music_status.tool": (
            "music_status",
            2,
            "e1d68570fc9627247007342b5ca8fbf4ca1b96ff4c721fa91fa590ba151d8288",
        ),
        "stop_music.tool": (
            "stop_music",
            1,
            "3d417c36aaa7a3ee66590438441dc1a486051068decd200232b47b63ed6f4742",
        ),
        # The song page's Versions tab from chat: list, play one on a card, keep the pick.
        "song_versions.tool": (
            "song_versions",
            1,
            "7102e57c6207a5a519701ccc8d2d9df812a8f414818c060ad17a339677f155fe",
        ),
        # v3: American spelling, no change in what it does.
        "track_score.tool": (
            "track_score",
            3,
            "43ef20e8e9e1c47445987cb6c81e606a02f31463fb59ad2152669460c4effe9d",
        ),
        "generation_models.tool": (
            "generation_models",
            1,
            "b0596863c17ed297e37951dca3c38ff9f2125dbcfe6dbcfbc9ffb35429e0bc15",
        ),
        # v2: up to 480 s (owner, 2026-12-14: "5 to 8 minutes").
        # v4: a song with no length is sized to its lyrics; one too short for them is refused.
        # v6: YuE2 is offered (YUE2_MUSIC_PLAN Y1): `model: yue2` and how it differs.
        # v7: no `model` sends a song with lyrics to YuE2 and the rest to ACE-Step; YuE2 never
        # takes an instrumental; an ACE song that missed goes to YuE2, an instrumental to xl.
        # v8: in a chat it returns as the render starts; music_status and stop_music follow it.
        # v10: American spelling, no change in what it does.
        "generate_music.tool": (
            "generate_music",
            10,
            "e9c895cb9f449c0f961e8b6f259a6dfeabbe9ef0d0e6998675442abf28614b34",
        ),
        # v2: a caption on an attached photo goes through render_html by its id now.
        # v3: ...on a canvas page, since render_html folded into canvas (FIGURE_TOOL_PLAN F2).
        # v5: look at the source before editing one part of it, and at the result before
        # describing it (tool-use review 2026-12-07).
        # v6: picks hd itself for a crowded scene, a face close-up or a retry.
        # v7: a refusal for memory no longer offers a smaller size, which needs no less.
        "edit_image.tool": (
            "edit_image",
            7,
            "87d1a76a70434b8a6f80c47dc8867e56408cb900cb5316bff19e7c2750893365",
        ),
        "transcribe.tool": (
            "transcribe",
            5,
            "d67dc09a5667ef8b267dc784351315037e07fcd9c81bc7fa7cbdcf0b32246e6f",
        ),
        "analyze_video.tool": (
            "analyze_video",
            5,
            "2ce2189949ad74bca517c49c956363284a9b24b15c8f690abd51d8719f51789e",
        ),
        # HTML video (HTML_VIDEO_PLAN.md §5). video_assets v2: called with nothing, it also lists
        # the chat's pages, videos and narration words, for a turn that cannot see their ids.
        # v3: up to 200 pictures, was 40. v4: pages are listed without revisions left. v5: a
        # narration over a minute speaks in the background, and stop_narration drops it.
        # v6: more_audio, songs that follow the soundtrack, crossfaded in turn. v7: voice_of, a
        # puppet whose voice speaks the lines, so a presenter never mouths another voice.
        # v8: [wave]-style tags in a line script a waist-up puppet's arms.
        "video_assets.tool": (
            "video_assets",
            8,
            "986b9860ea0c937b86f5042453062e6010d19a0966cb084cf97169dac1487a14",
        ),
        # v3: spectrum takes two colors to blend ("purple and cyan"). v4: no longer says the
        # render cannot be watched; the result says whether it can. v5: returns as the render
        # starts, and points at video_status. v6: a draft is a third the size and much
        # faster, offered first for a long video's review. v7: every recipe's params in full,
        # the 15-minute ceiling, and the measured render speed (~1.3 s per second of video).
        # v8: every recipe takes `finish`, the grade, grain and vignette added at the encode;
        # span re-renders only the changed seconds of a revised page, spliced into the earlier
        # full-quality video (into_video_id names it), or as a draft clip alone. v9: the earlier
        # video is this page's (into_video_id when two fit), and a changed root renders whole.
        # v10: slideshow's motion pan and crossfade_s, and when to pick them for slow music.
        # v12: a hand-written draft takes a presenter through check_video.
        # v13: a presenter or the puppet recipe takes a saved puppet's id.
        "make_video.tool": (
            "make_video",
            13,
            "df79005429fe7353de0d827038d946ad7055efc45454f24bd0eaed9f9f59fe49",
        ),
        # The puppets a video can put on screen talking, and drawing a new one as a draft
        # (PUPPETS_PLAN.md §4). Data only, no card yet.
        # v2 each: a `show` card (the cast strip; the new drawing talking with Keep).
        # v3 each: `look` renders one to judge and `name` renames it, so jerv can iterate.
        # puppets v4: keep on an unsaved change saves it over its puppet.
        "puppets.tool": (
            "puppets",
            4,
            "74ca6a7291d3461497aa288a43428a4f79eb027faae1a8b492158bd193f1f599",
        ),
        "generate_puppet.tool": (
            "generate_puppet",
            3,
            "769f8a88626ec34743090892f788be90fcd06122664a10701ee781386ab68345",
        ),
        # Where a render started in the chat stands, checked while the turn does other work.
        # v2: waits with wait_s until the render ends. v3: a made video's `audio` (loudness,
        # true peak, notes) and what to do when it's off. v4: the automatic checks' flags, and
        # watch a made video once before telling the owner it is done.
        "video_status.tool": (
            "video_status",
            4,
            "9721ed9d5d0e66968c25d3a10eb1071a4229efbae70be92302319d4b50654d5d",
        ),
        # Stop a render the turn no longer wants (a stale page), freeing the renderer.
        "stop_video.tool": (
            "stop_video",
            1,
            "823ca5267147a4244fece9d8a42a5a9f25eb3c22740a30a34567cdb69bfc667f",
        ),
        # v11: data-shots lists, per-shot transitions with dip and morph, fadeIn, endCard,
        # lyrics, and a kenBurns that lasts its shot. v12: "gl:<Name>" shader cuts and glCut.
        # v13: shaderLook. v14: lyric presets (stomp, slot, drop, flip, stretch), on-beat parts,
        # a sweep karaoke, kinetic captions and lyrics.
        # v15: zoomPunch, stutter, montage, mirror looks. v16: data-depth and depthParallax.
        # v17: pages are written in the pad and passed as html="pad:<name>"; draft_id with
        # html replaces a draft's page as a revision.
        # v18: trimmed (tool catalog T1); every JBFX helper kept, said tersely.
        # v19: hand-timed clips must overlap by the fade, or a crossfade dips to black.
        # v20: no set count of revisions, drafts or stills; jerv decides.
        # v21: a script that throws stops every tween after it (check_video reports it as a
        # page_error); ids hold no dots; a tween's duration is a length, never an end time.
        # v22: the mix is automatic (measured gain, riding, ducking, a limiter); data-volume
        # is a trim, a page's own lane replaces riding, data-mix="off" turns it off.
        # v23: drawers all take t, `colors` takes one color, a `duration` option takes `dur`
        # (and a length's `dur` takes `duration`), and transition names are forgiving (an
        # explicit hard `cut`).
        # v24: the JBFX catalog moved to `reference=true` (helper names only here), a
        # page's unknown options and names come back as `JBFX issues`, a draft follows its pad
        # file, its one copy, and a whole-frame grade, grain or vignette is the root's
        # data-finish, applied as the frames are encoded.
        # v25: a look on one layer is JBFX.grade/vignette/grain on that element, each with a
        # 0-1 strength; data-finish's presets and keys moved to the reference's finish section.
        # v27: `presenter` with a draft_id puts a talking puppet on any page, hand-written too.
        "check_video.tool": (
            "check_video",
            27,
            "2602e1c4e9293f58edd541280d10b584d9bf80ae74b90f02461459202a88315e",
        ),
        # v2: names the pad file the draft follows (video-<id8>.html).
        "read_video.tool": (
            "read_video",
            2,
            "28a723471b63bc0adb0ef31fbf38e20705f6d54f083914ae553c696cf70e8d88",
        ),
        # Watch a render or an attached video, a span at a time. v3: also as pictures, for a
        # model that sees images but takes no video.
        # v4: what it shows stays in the chat until its history is compacted.
        # v5: a watch never vouches for a puppet's lip sync (it had, on a silent 4 fps grid).
        "watch_video.tool": (
            "watch_video",
            5,
            "c1e978b2b900e829ec498eb00e837470a4645731f6e9654fbcfc15161f703488",
        ),
        # v10: a window runs up to 120 s, "listen for a minute" passes that length, and a
        # window past the default runs in the background.
        # v11: whisper retired; full mode falls back to on-box Parakeet (English only).
        # v12: American spelling, no change in what it does.
        "analyze_stream.tool": (
            "analyze_stream",
            12,
            "1782af948808d8814fb04b6fe66eb9ea9561ba801017f4744fb061a5adcebdbd",
        ),
        "grab_frame.tool": (
            "grab_frame",
            2,
            "ac55cbd7d99e633eeb30c462f999e5263d87de3c7f12af2a4a4b3fa4f73d5f28",
        ),
        # The owner's LAN pan/tilt cameras (LAN_CAMERAS_PLAN.md W1): a still, and a move.
        # look v2 / move v3: the camera setup path named is Device settings → Cameras.
        "camera_look.tool": (
            "camera_look",
            3,
            "4bfc2c7810da35343a00d554540cf5c78ab29c93fd851aca1016332d7ec7b444",
        ),
        # W3g: the motion the cameras recorded in a window, and a few of its stills.
        "camera_events.tool": (
            "camera_events",
            1,
            "d93d93294083172eae0ed80e17c7d8e42e73451787b9417ecbeb77676eddf59d",
        ),
        # v2 (W3a): saved views — `view` goes to one by name, `save_view` names where it points.
        "camera_move.tool": (
            "camera_move",
            4,
            "9b32595d0a6be9bc1d997ae1bff0f9950a54cbec4b9fcad5cae532f1cd0ebf69",
        ),
        # DOOR_TALK_PLAN.md A1: speaking and hearing through a camera, on a timed card.
        "camera_say.tool": (
            "camera_say",
            1,
            "9fdb217196c772915ae2404291cabd2b4d610a03e7649c5996d5026fd4908575",
        ),
        "camera_listen.tool": (
            "camera_listen",
            1,
            "d7a93498e740353893cbc390d3c8d6b6828f33d12b24a946f28daeb47b6cee44",
        ),
        # v3 points at save_file for a picture or file kept for the work; v4 at image_search,
        # and off a host that answers 429. v5: an Instagram link or a page with a preview
        # picture works, and a site that refuses sends jerv to another site.
        "fetch_image.tool": (
            "fetch_image",
            5,
            "cf4c24b955c5a47479842a804348e7609cfcf6ca9c1f11ad2c812b8772ef92cc",
        ),
        # Keep a web picture or file in the chat's Artifacts, or list a page's pictures.
        # v3: `show` keeps a save on the shelf with no chat card.
        "save_file.tool": (
            "save_file",
            3,
            "4fadf251b75b15c581cee7f3da5fc5e9c50a10f473008bf712f46ffeb1afdfc6",
        ),
        "compare_images.tool": (
            "compare_images",
            1,
            "217dfd26b2e7e5c240f1e6a52e519516ece325c841b4af31f2f50cb06fb10939",
        ),
        "view_images.tool": (
            "view_images",
            1,
            "a50414d2476cf207672a98b9eaeccf382c98994136883836c39a30b1064ccc4b",
        ),
        # v3: a PDF with text of its own goes to read_pdf (owner, 2027-01-02).
        "ocr.tool": (
            "ocr",
            3,
            "0f8b02ac602e649aafb9e3ecec3ed22b17cb8d2e973a1dc7d533b4df4f6c63c5",
        ),
        # An attached PDF's own text by page range (owner, 2027-01-02).
        "read_pdf.tool": (
            "read_pdf",
            1,
            "7fa29c73fe34a33d1829b1b7726de105810931c2f348fdb9db00ea0fc663810e",
        ),
        # v4: sampled every 5 s and read from minute rollups past two days (owner 2026-12-16).
        "query_server_metrics.tool": (
            "query_server_metrics",
            4,
            "e0f473353030bb0cc2f3b311b16922afdc26502e7d5b2fd3c91a5fe4a6b5b379",
        ),
        # v5 takes weather_history and hurricane as `when: past|storm` (TOOL_CATALOG_PLAN.md T1).
        "weather.tool": (
            "weather",
            6,
            "59b8087ee22ed1f33ea6eef22a2e1eed94e8ba1b882432105e3771155f1e4fde",
        ),
        "gmail_search.tool": (
            "gmail_search",
            1,
            "ed90c5e6eff5ca4ec063a5a0f15b829ac9a4d18566f93b89fb4f0bbdaa2c3318",
        ),
        "gmail_read.tool": (
            "gmail_read",
            2,
            "42381ebc9081e834b1c3a8e937899d8ba888213b21d6af38214fcbf664628a21",
        ),
        # v2 adds `offset`: one call scans at most 25 messages, and v1's only advice for
        # reaching older mail was to raise a `limit` that cannot go past 25.
        "gmail_extract.tool": (
            "gmail_extract",
            2,
            "c382dd236dbad17ad83bd043f383e754d6a52f490f49448fdb26775e10376050",
        ),
        "gmail_list_labels.tool": (
            "gmail_list_labels",
            1,
            "5c9447164ccd0feea0389ddb6c5780f77acc9153435976ce1b34b64d57126996",
        ),
        "gmail_create_label.tool": (
            "gmail_create_label",
            1,
            "1b0b281b0eb755e49c6d5982c2702e8380f997c2eee7ea14d2940a98546ef2d1",
        ),
        "gmail_label.tool": (
            "gmail_label",
            1,
            "6504995269735307d76f3b33ffbf560b4a40f7e6317a8428d7b0838569304b37",
        ),
        "gmail_archive.tool": (
            "gmail_archive",
            1,
            "965d8f55bde6ce3ed7ac181ca06b60e7a6e2fdb237ec043bfcdc9ac8940b5607",
        ),
        "gmail_count.tool": (
            "gmail_count",
            1,
            "fff8ba00d650a1e2180f7fdad5b1f15b511cce63392a6b9815c171a1a81d1e23",
        ),
        "gmail_sender_breakdown.tool": (
            "gmail_sender_breakdown",
            1,
            "1d00b606a3eeb36d8f99f056403f17b99b6a7744bea1848d8319036a04cf518e",
        ),
        "gmail_bulk_label.tool": (
            "gmail_bulk_label",
            1,
            "8fd9bf109b08255b11ce674cb105fc720e041e6f300d9541f106f3dccdf89f44",
        ),
        "archivist_memory_read.tool": (
            "archivist_memory_read",
            1,
            "ecc3e239973ba3ab28bb52ecac3827f1bf2cf2bf2e94545e86d0c47ec64923ef",
        ),
        "archivist_memory_write.tool": (
            "archivist_memory_write",
            1,
            "29c46e596faccbd1779549d6b6d020d185fa38b2d3d8acf2c31e01c2462ccbb8",
        ),
        # v8: in a chat the helpers run beside jerv and the call returns at once
        # (JERV_HELPERS_PLAN.md H1).
        # v10: `role` starts a builder beside the helpers (BUILDER_AGENTS_PLAN.md B2).
        # v11: `handover` grants a child pictures by key (§4.3).
        # v12: and tracks (`music:<id>`), which a builder remixes and loops (B4b).
        # v13: five helpers run at once, not three (owner 2026-12-23).
        # v14: the reviewer role, and which role takes which `handover` keys.
        # v15: `reopen` starts a finished child again on its brief and findings.
        # v16: a builder takes made videos and narration too; text goes by the desk.
        # v17: `plan`, a step list a child works with work_step, no approval.
        # v18: `reopen` reaches an earlier turn's helpers, ones a Stop cut off too.
        # v19: name a role on every task; a review is a reviewer, desk file alone or not.
        # v20: `label` may be left out; a role-less check of a desk file is a reviewer.
        # v21: American spelling, no change in what it does.
        # v22: a reviewer takes a made video (`genvideo:`) and watches it.
        # v23: eight helpers run at once, not five (owner 2027-01-01).
        # v24: effort "none" for a brief that only writes something out.
        "spawn_subagent.tool": (
            "spawn_subagent",
            24,
            "a12e47956ecd1bcafc77de7a95710a60c492162d45889e17a379d17bd36cc680",
        ),
        # v2 takes `timeout_s`: a wait that runs out hands back what finished and how the
        # rest are doing, so jerv decides again instead of blocking.
        # v3 lists the desk files each finished helper stashed (BUILDER_AGENTS_PLAN.md B1).
        # v4: the wait ends early when a helper asks, or the owner sends a note.
        "wait_subagents.tool": (
            "wait_subagents",
            5,
            "21d677b6334be7b582120bb350ea8fc8c6ff1b82602e18a1a78e8c0eb7ccf8e0",
        ),
        # jerv's desk tools: share a pad file with the crew, hand a desk file to one helper.
        "desk_share.tool": (
            "desk_share",
            1,
            "dbc56e12c6707ce0aca9df7f00d3eab4d2df04f20b932f31d8c3e237cc1a19a0",
        ),
        "desk_handoff.tool": (
            "desk_handoff",
            1,
            "d3a36b820ceff8edf1f0761a0bf072303f42b5ee8e01b03dcb7eeedcbf272b8e",
        ),
        # The crew's talk: jerv looks in, stops and directs; a helper asks, reports, tells.
        "check_helpers.tool": (
            "check_helpers",
            1,
            "9168acf438bac83e66803b204770970090365bfb7426411ef5e4bedcd95211f3",
        ),
        "stop_helper.tool": (
            "stop_helper",
            1,
            "ced0b73808997bdb886fc9b0c6891eedcc1c924df7c781dcb000223d247e96df",
        ),
        "message_helper.tool": (
            "message_helper",
            3,
            "b444d8eb007503b2839b80dc72873089dbb5c8534a720a8b439270a599a5602e",
        ),
        "ask_jerv.tool": (
            "ask_jerv",
            1,
            "08d65b1e77973773975c5b014d8b5deb56c1a5a3b619d8cce1073b178116668b",
        ),
        "report_progress.tool": (
            "report_progress",
            1,
            "055651bdd895d40db6ef566f288f549cd846dff5adb2b6c1e88ac8914ca01b32",
        ),
        "work_step.tool": (
            "work_step",
            1,
            "ed6e27820255a5a089f46b27bf2367d1d9cc9cced05cc2eba03b09faca3f9d01",
        ),
        "tell_helper.tool": (
            "tell_helper",
            1,
            "80e53257387a7ca12e53eb862d95546580b1538b91ad804b19dbf80846c78dbe",
        ),
        # v4 takes show and check_channel as actions (TOOL_CATALOG_PLAN.md T1).
        "external_video.tool": (
            "external_video",
            4,
            "5a5a969f0921a0c4fa204ecfa1f45cf18c8b3069faa252758a9083f21eae58d0",
        ),
        "remove_external_video.tool": (
            "remove_external_video",
            1,
            "1cc3d5e411aa14afeffdb6521611f9ff1d7e42286f7c69690456202a672d2797",
        ),
        # The daily briefing on its own engine (JERV_PLANS_AND_TASKS_PLAN.md P3).
        "news_briefing.tool": (
            "news_briefing",
            1,
            "806b99e8f004ae00f05486792861155e9d4bf590cb0438e81f83e2ca1be5fb5f",
        ),
        # v4 takes show as an action (TOOL_CATALOG_PLAN.md T1).
        "research_report.tool": (
            "research_report",
            4,
            "c702a05cba76aa4fb17ce161d363360b785646e98c3f8822f8c8c9e90d820d1b",
        ),
        "remove_research_report.tool": (
            "remove_research_report",
            1,
            "929e5c7f2db8bd613c4a96825eaa3d7e23098c1f6d561f01195b0b39f0939543",
        ),
        # v2 and the two below are JERV_PLANS_AND_TASKS_PLAN.md P1: the plan as tasks.
        # v5: call it again as each task finishes, so the card keeps up with the work.
        "plan.tool": (
            "plan",
            8,
            "e54df86199652cc299cce8c0c39c8185e632c1d8e3882cd423225012aca601f6",
        ),
        # v1: one task moved without resending the list — status, a progress line, sub-tasks
        # (owner, 2026-12-15: sub-tasks and statuses need no approval). v2 takes `note` (T1
        # folded task_note in), and plan v8 reads the plan back when given nothing to save.
        "update_task.tool": (
            "update_task",
            2,
            "1b3545e55efd9e29c073742d18687a7e55b0e3df99bb72634a1fd6193e993773",
        ),
        "save_report.tool": (
            "save_report",
            1,
            "f0bdc322b5eb960826364956260b292a46dba15d86a9639faab1ff6a14f6fa4c",
        ),
        # v2: a long document is written in the pad and passed as markdown="pad:<name>".
        "write_document.tool": (
            "write_document",
            2,
            "819c7f8841057d5f6735ad5221501967e0da6750df08d5cb180abb772218bfda",
        ),
        # A saved report, markdown or laid-out html printed to a PDF file in the chat.
        "make_pdf.tool": (
            "make_pdf",
            1,
            "2102fcb82e6846de35f17d6247738fb227a78b987a11c2ce3556c3bc43ab41e3",
        ),
        "pronunciation.tool": (
            "pronunciation",
            1,
            "e55e3b2efe309ad14e149e64c245ca2be645efae6de0936bdf1c2a44768731d8",
        ),
        # v3: `every_minutes` and `times` set one repeating reminder (migration 0336).
        # v4: never a promise to set a repeat again from an unattended turn.
        # v6: work more than an hour out is a future task; past a day, a one-line prompt; the
        # owner's timers and alarms are the alarm tool's (OWNER_NOTIFICATIONS_PLAN N3).
        # v7: a phone timer pops up once when done; only an alarm rings until stopped.
        # v8: the alarm tool is gone; a timer or a wake-up is a reminder (owner 2026-12-23).
        # v9: American spelling, no change in what it does.
        "reminder.tool": (
            "reminder",
            9,
            "38a7ba9f44d2a06419bef7355a7fc2d13f57f612db6d9b59a1f397a9b5522551",
        ),
        # Work a chat books for later (FUTURE_TASKS_PLAN.md F1).
        # v2: a widget kept fresh is a widget schedule, never a run of future tasks.
        # v3: a repeat or chain that reruns a widget is refused.
        "future_task.tool": (
            "future_task",
            3,
            "f13cfccfdf238491438406d5ac4380aff66d790dd1162960e7ad1a2c798808eb",
        ),
        # A fetch-compute-draw loop saved once and rerun in one step (WIDGETS_PLAN.md W1); v2:
        # the card's controls (W2); v3: watches, the alert words and hold (W3); v4: `files`,
        # the try before a save, and the code cap being for code; v5: `title`, the name the
        # owner reads on the card, the Tasks tab and the push; v6: `show`; v7: the box-wide
        # library (library_save, library_find, library_add); v8: rename, a library add that
        # doesn't ask again after outside text, and the pad files a library copy carries; v9:
        # a picture of the chat as a file (img:<id>), and no sources in a chat with no internet;
        # v10: a card that paints its own background runs edge to edge, so it pads its text;
        # v11: find the feed, not the page, and a new address is tried before the save
        # (WIDGET_HELPERS_PLAN.md W1); v12: schedule and unschedule (W2); v13: research (W2b);
        # v14: research_off replaces research "none", and a helper keeps off library copies;
        # v15: fixed mode for health, finance and location widgets (W3);
        # v16: library copies carry a helper's research (W3b);
        # v17: Ask Dave to fix it, and a code-only save's Undo (W4a);
        # v18: save from a builder's desk draft (W4b).
        # v19: widget desk puts its latest values on the desk; its big view is a named canvas.
        # v20: a picture can be a source (a webcam's newest still); a helper's text write-ups.
        # v21: every few hours until a day, one OK (the card's Allow after outside text).
        # v22: {now} in a source's query busts a CDN's cache with the run's clock.
        # v23: an alert only when the owner asks, at a threshold that matters to them.
        "widget.tool": (
            "widget",
            23,
            "1c84652204250b0756d51490d0f01a848d7aa466d0df15790a21cb2c02a648e1",
        ),
        # v11: the one figure tool (FIGURE_TOOL_PLAN F2): it absorbed render_html (a page,
        # flowing or fixed, of id'd html components and marks) and show_canvas (`show`),
        # with set/resize/edit to change a component without rewriting the figure.
        # v12: show each figure once, when it is right; a placed figure shows on its own
        # no-ops call after its render is checked (six cards of one live figure, 2026-12-14).
        # v15: trimmed (tool catalog T1), and a chart of numbers in hand is drawn in the
        # call with calc() widths and a viewBox in data units, no run_python first.
        # v16: which ops need a measured model or a height, and the per-figure show cap.
        # v17: scripts do not run (the renderer turns JavaScript off).
        # v18: long markup goes in the pad first and is changed by pad_edit, never retyped.
        # v19: a figure names its widget (`widget`) and becomes the card's big view.
        "canvas.tool": (
            "canvas",
            19,
            "1a05261e0a61db607d7412b3f3d2efa10256e1d976a8dd66870c9704846b8aec",
        ),
        "crop_regions.tool": (
            "crop_regions",
            6,
            "46bd7609cfe31a9fb5f4391c7c37d6e30f6054c297e4fee670c24e17eb07818f",
        ),
        "prefs_read.tool": (
            "prefs_read",
            1,
            "a8a1430a8f357bf43ea7fca4de79079e7d5f479f2d552b8459e88e24a6fb9ae6",
        ),
        "prefs_write.tool": (
            "prefs_write",
            1,
            "b1dc0865b1ab23ba75003028e516adca6f3de47e0863ac06ba97626ffeca5419",
        ),
        # v2 is R1c's batch: the one `question` string becomes a question SET, and the
        # prose is rewritten with it — it said "Record ONE question" and "Ask once",
        # which is now the opposite of the behavior. Description text IS the calibration
        # lever (TOOL_SURFACE.md), so the rewrite is the behavior change, not a footnote
        # to it.
        # v3 is the O15 ruling: the bar ("you genuinely cannot settle it") would otherwise
        # have VETOED the ask that ruling requires, because a newest-wins supersession
        # blocks nothing. Naming the second reason here is the point — this sidecar is
        # where the bar is calibrated, so leaving it unamended would have made the write
        # line's obligation argue with the tool's own instructions.
        # v4 rewords `blocks`: it invited tool syntax ("the resolve call you are stuck
        # on"), the model duly wrote `resolve_entity("Dr. Chen")`, and `QuestionBlock`
        # renders that line VERBATIM to the owner. The field is read by a person.
        # jerv's hand-off to the browse sub-agent (BROWSER_AGENT_PLAN.md B1). Its prose is
        # the calibration lever for WHEN to browse (after web_fetch reports a gate or a JS
        # shell, never instead of a search) and for treating the result as quoted data.
        # v2: a run that stops before an answer returns its last page's text, UNVERIFIED,
        # and the prose tells jerv to read from it rather than fetch the page again.
        # v3: the answer comes back as a terse list of facts, and jerv writes it up.
        # v4: "verified" means the answer's names, times and numbers are on the final page.
        # v5: web_fetch first — browse is refused unless this turn's fetch of the site said it
        # needs a browser (gated, JS shell, thin or blocked); start_url is required.
        "browse.tool": (
            "browse",
            5,
            "3c07831aa78e47cd159e7a95c5a4e90dd9f0ffed2fe891e3cca8383e682d408e",
        ),
        # jerv's JStream studio over MCP, offered only on request (agent/jstreamtools.py).
        # v2: `ops` describes a plan's schemas at once and `calls` batches its steps.
        "jstream.tool": (
            "jstream",
            3,
            "223d3110360fe3bb7c15dd6bf41db12a4ebf880f5be2a69d718ecd634e7bddb4",
        ),
        # jerv's look at the owner's PCs through JControl, on request only
        # (agent/jcontroltools.py). v7: `tool` and `shot` spelled out per act, key_press vs
        # type_text, action="show", examples, and no blind retries (tool-use review Dec 7-13).
        # v8: trimmed (tool catalog T1); every gate and rule kept.
        # v9: pairing is named at Device settings → PCs.
        "jcontrol.tool": (
            "jcontrol",
            9,
            "0950387c5496fab5176918d1ad7026c9b5f95c608425ebd0161e3824ce51d5e0",
        ),
        # jerv's own desktop browser on a Coder desktop session the owner gave it, on request
        # only (agent/desktoptools.py, docs/plans/JERV_DESKTOP_PLAN.md D1). v2: `start` makes
        # or starts it and `stop` shuts it down (owner: "start it from jerv"). v3: a login is
        # the owner's, through the chat's Take control under the reply (D2).
        "desktop.tool": (
            "desktop",
            3,
            "a2426628e5ed4d4b15b5997773c933337d137536bf72def767105d324c57eb39",
        ),
        # The owner's past chats, only when he asks and allows it on a card
        # (agent/chatsearchtools.py, docs/archive/CHAT_SEARCH_PLAN.md S2). v2: names each chat as
        # a link, and action="show" draws the ones it picks, where every search drew its list.
        # v3: for any words that want an old chat, not a set phrase.
        "search_chats.tool": (
            "search_chats",
            3,
            "a9dd243ce25efe5bb9919642f69da0d924966b597d2cc2bed5d6414cf38cbebb",
        ),
        # A message to another of the owner's chats, on a card or under his standing OK for
        # that pair (agent/chatrelaytools.py, docs/archive/CROSS_CHAT_MESSAGES_PLAN.md X1).
        # v2: `items`, read-only links to this chat's things (X5a). v3: a document may go
        # `mode: edit` (X5b). v4: for any words that want a chat told something.
        "message_chat.tool": (
            "message_chat",
            4,
            "70667a6e7a4fd85be9f5c48adbca236ce8d0f9b7990d45842d64c89358b49dfc",
        ),
        # jerv light's hand-off to a new jerv chat (agent/handoff.py, WATCH_APP_PLAN.md W1).
        "pass_to_jerv.tool": (
            "pass_to_jerv",
            1,
            "7051da5efe0084bfb50f4932102ca6a26d9aeec51e491b19aadc08d95290de1d",
        ),
        # A question to the owner about such a message, from the turn reading it (X4).
        "ask_back.tool": (
            "ask_back",
            1,
            "cc1ac3e4af374e1f4f7945e66900ddef62740657bc2f215e43791d6649a4c010",
        ),
        # What this chat already has, handed back with the reply to a message.
        "link_back.tool": (
            "link_back",
            1,
            "d7be056db848e9fd21def489033e6718146708dc18ba782a1e03f738f49bc43b",
        ),
        # A new version of a document another chat lent this one to edit (X5b).
        "edit_linked.tool": (
            "edit_linked",
            1,
            "48af235d45cb23872ee736ad0344279cad91669afb074700e40a38005b41e98b",
        ),
        # v6: a `recommended` candidate, marked on the card (JERV_PLANS_AND_TASKS_PLAN.md).
        # v7: `candidates` is a list, one entry per option — a comma string split
        # "Both good, go ahead as-is" into two answers.
        "ask_owner.tool": (
            "ask_owner",
            7,
            "69ec1cf388ca73863b4e4693df65117ed747c4f41dfc37d7047e8bdaa6afb310",
        ),
        # Minecraft_Dave's tools (MINECRAFT_BEDROCK_PLAN.md §P1).
        # v2: an optional `item` and `count`, "I need 23 iron blocks" (§M24).
        "mc_goal_create.tool": (
            "mc_goal_create",
            2,
            "959c909df8ebd4f3028ee257eac47dc8c889cce4f217871bad0cd502e341780c",
        ),
        # v2: change a goal's `item` and `count` (§M24).
        "mc_goal_update.tool": (
            "mc_goal_update",
            2,
            "9e98e7e9630814af8f9b096200eb0baf85bc64614303227dd45429eaf058be0e",
        ),
        # How far along a counted goal is: pockets plus chests near saved places (§M24).
        "mc_goal_progress.tool": (
            "mc_goal_progress",
            1,
            "8f8bf73a653c2776c5215653e7959bd7ea7cb6026d4aa5e4a65713ac90461408",
        ),
        # v2: in game, one of the player's daily deep scans (§M17).
        "mc_find_block.tool": (
            "mc_find_block",
            2,
            "0735372944953a8f41e75735843659a24314166f79d0add9bf91f7fdb4eec921",
        ),
        # v2: `place`, a saved place's name, as an alternative to coordinates.
        # v3: the Tricorder is in every world (the jbrain pack), not the home-test kit.
        # v4: setting or clearing a waypoint ends a live scan (§M25).
        # v5: across the Overworld and the Nether it points through a known portal (§M4e).
        "mc_set_waypoint.tool": (
            "mc_set_waypoint",
            5,
            "474a2f0ab42f70641ca85bca88a75491d828a660b787ce23f92e5f9010ab9a42",
        ),
        # The Tricorder's live scan (§M25): free, until a stop or a new waypoint.
        # v2: `status`, Dave's read of what the scan is finding (the map's scan, §M25).
        "mc_tricorder_scan.tool": (
            "mc_tricorder_scan",
            2,
            "52ecc8d3f0703dcadc828a521ea5d42eb314846bac3d05a67257966763e687e8",
        ),
        # v2: no coordinates; a place is only ever where the player is right now.
        "mc_place_save.tool": (
            "mc_place_save",
            2,
            "24962528ead4bd2793c17ef132fe5559b2e02c870de178464068e2448cba5e1d",
        ),
        # Transport on request (§M10): the one acting tool, in game only, the asker only.
        "mc_transport.tool": (
            "mc_transport",
            1,
            "7081110983693064ea6333a44beafa55126753965e4b496fdf7bee79a06871d3",
        ),
        "mc_places.tool": (
            "mc_places",
            1,
            "396eef1ecf5e38018152df4d6c7aa395b56a66d92c87733ec8bb301dcf55773c",
        ),
        "mc_place_remove.tool": (
            "mc_place_remove",
            1,
            "9c9c361ada06950f833ffd1248dfc2da387830bd96796118d8aab1848c1a0b9c",
        ),
        # Wormhole gates (§M12): opens or re-aims the player's own gate at a saved place.
        "mc_wormhole_aim.tool": (
            "mc_wormhole_aim",
            1,
            "eda4dbb595d6db1ee749991fef5cb2f3a72accbe51b4180912e778a78487bde5",
        ),
        # Gates and beacons (§M26): read-only, in game only the asker's own.
        "mc_gates_beacons.tool": (
            "mc_gates_beacons",
            1,
            "f67d8391d37283e2419ace59adf0086445dc9dc6a311ac1244eb02d12df2f268",
        ),
        # In game only: the asker's held Replicator, from 8 stacks they carry (§M15).
        "mc_replicator_program.tool": (
            "mc_replicator_program",
            1,
            "6406cfd569f7751ba799020b9a934833ed5808eca95d3c5b48cfc28150a68685",
        ),
        "mc_goals.tool": (
            "mc_goals",
            1,
            "363a6a9fcc0a832b00a82f9aa5aa44747f814d44cc12c9d19dabb0290f8b4ab6",
        ),
        # v3: in game, one of the player's daily deep scans (§M17).
        # v4: `dimension`, so Nether and End structures and biomes can be found (§M22).
        "mc_locate.tool": (
            "mc_locate",
            4,
            "a7307f55955b2cafcc6b4611653099702c5bc047ee20c78253ba8d4af514dac6",
        ),
        "mc_find_mob.tool": (
            "mc_find_mob",
            1,
            "d7c0b6b987cc9165aaad2dd1a70c1e8a29202cecce205d33b7b490c087b24a84",
        ),
        # Chest contents and the ground (§M23): near is free in game, wider a deep scan.
        "mc_find_item.tool": (
            "mc_find_item",
            1,
            "3fe9f09f6faadd4a4dfc584ffb40a87d2b4ec262991b7434d0fbad6f6852612e",
        ),
        # Villagers and pets from the world's files (§M4e): the chest rule prices them,
        # and only a villager's unlocked trades are told.
        "mc_find_villager.tool": (
            "mc_find_villager",
            1,
            "cc012e6cf5b605411a5e1dbb75bba00bbc9f269909a9f9bc47852b6a63d344ac",
        ),
        "mc_find_pet.tool": (
            "mc_find_pet",
            1,
            "656858ac1f0550b5ba7a4de742edab583ed1a5161f62c609d3c3ec53a367c4fe",
        ),
        # v2: in game, one of the player's daily deep scans (§M17).
        "mc_nearby.tool": (
            "mc_nearby",
            2,
            "eba9fb3717c9ed564fe6940db88067943c8f4134d213d3bf3358c86bb01debb7",
        ),
        "mc_what_is_at.tool": (
            "mc_what_is_at",
            2,
            "bde3de8951d40facacd6525a23243d968d739892b14d199977a969dd37cd4a8a",
        ),
        # The map card (§P3): data slots only, the app builds every tile request.
        # v2: `gate` and `beacon` focuses, `beacons` and `gates` overlays (§M26).
        # v3: the `scan` focus, a player's live Tricorder scan (§M25).
        # v4: the `villager` and `pet` focuses, one a finder found (§M4e on the map).
        # v5: the `bed` focus, a player's respawn point (§M8, beds).
        "mc_show_map.tool": (
            "mc_show_map",
            6,
            "54b5cb5585723e5c4d0f1c447a9a8b33fbc1334387dab5a8896145ba5b9dfbb3",
        ),
        "mc_backups.tool": (
            "mc_backups",
            1,
            "9aec2fdc6646675396757483a6ce227d9c57cf7be10f3dcacf1590f84f119adf",
        ),
        "mc_command.tool": (
            "mc_command",
            1,
            "f2ab12cc7ce29afaf174c55b09de2c73ca320173e5622b74a948398aa9141745",
        ),
        "mc_server_action.tool": (
            "mc_server_action",
            1,
            "36a65811ed32c2b4782fd7f2883bd50b20cde583109cda52e110d00458e9d570",
        ),
        "mc_server_config.tool": (
            "mc_server_config",
            1,
            "e53bf0ce9ad1b54174c192f3475870b313ef1e9eaec0f44fb564f50947c930c8",
        ),
        "mc_server_log.tool": (
            "mc_server_log",
            1,
            "7f60c5171feb68db75053a8f5b69b4dac8aaba13217b440d6c530a3cd48c0c33",
        ),
        "mc_worlds.tool": (
            "mc_worlds",
            1,
            "0e6a2cb56231f5f9efccc0bb507fad175ded0e73d4b36d7c32456c14efcbe420",
        ),
        "mc_log.tool": (
            "mc_log",
            1,
            "6b1f4e9a06836b20d6b3ca8d502b2e1a82791ec06d5b54dbc93f59e4a715ee8b",
        ),
        "mc_log_read.tool": (
            "mc_log_read",
            1,
            "4fb484d19d760a1dea2a4d071e2d2b38f98f459d2ad893147c98e198758dd6ac",
        ),
        "mc_memory_add.tool": (
            "mc_memory_add",
            1,
            "e5dd7028e0751dd55ca3bc7d268a55cd7bcba74331749a06042b01ea58be4915",
        ),
        "mc_memory_read.tool": (
            "mc_memory_read",
            1,
            "2c5775e5e7a4606a6c0d402cf8ee1f3e108d4642dd4e44c78a14c9786e6f4863",
        ),
        "mc_memory_remove.tool": (
            "mc_memory_remove",
            1,
            "c0271dfffda472f68d156848aef68f60a3edcde1c876d46ce606839e10bf323b",
        ),
        "mc_memory_replace.tool": (
            "mc_memory_replace",
            1,
            "afab3eaa3b352a202606382b719ec6793b8a642e463b270cef92822ba5f0f862",
        ),
        "mc_play_history.tool": (
            "mc_play_history",
            1,
            "d6897a6139ca1b618bda47f336e5fa7534a7fa6bb2411ac9b2fdee0939da3a82",
        ),
        "mc_player.tool": (
            "mc_player",
            1,
            "83ce7efb2dcfdf47bf70c5fffd2d9ef0321eead76995fd5f3ce0a35ac67bf678",
        ),
        # v2: a `gamertag` for where one player is (§M18's "where is <player>").
        "mc_players.tool": (
            "mc_players",
            2,
            "3aea96cc7384be24ef144fed5bd5177f2910324e67e7f62dd8de13017e3600fc",
        ),
        # A notice on the owner's desk panel (JPANEL_C6_PLAN.md §2). v2: an omitted
        # `hide_after_s` now hides a plain notice after 20 s, and 0 asks for "until tapped".
        "panel_notify.tool": (
            "panel_notify",
            3,
            "c6312576709b96c2886bd1549600e5b3726d22dc7ebbe0e56197067bb5ec7d14",
        ),
        # A picture on one of the house's TVs, on the owner's card (agent/casttools.py).
        # v2: a track, an announcement or a video too (K3). v3: status and stop. v4: update,
        # and `show` (the frame stays out of the chat unless asked). v5: `youtube`, a video
        # played in the TV's own YouTube app. v6: a picture under `say` stays up for
        # `seconds`, and a picture with its own words in it goes alone. v7: the picture is up
        # 5 s before `say` starts. v8: `camera`, a house camera live on the TV. v9: `youtube`
        # takes a channel (what it has live now) or words (the live streams that match).
        # v10: `volume`, the TV's own volume while the box's cast is up there. v11: the
        # remote, pause / resume / seek / mute / unmute, under the same rule. v12: a full-size
        # video casts at its own quality, streamed from disk. v13: `briefing`, a report read
        # aloud on the TV. v14: `loop`, and the loop / unloop actions, a YouTube video on repeat.
        # v15: `loop` with a video or track too, which the TV loops itself (no reminder).
        "cast_to_tv.tool": (
            "cast_to_tv",
            15,
            "12f49348b41540b7ae1608bf0920102e58a296b1b2b8632639628b2e177fc5a7",
        ),
        "mc_server_status.tool": (
            "mc_server_status",
            1,
            "1f703a40f648bbeb6393be63954e1e05fc348c2636ceebf233dfc626e4139f36",
        ),
        # v2: in game, the asker's deep scans left today (§M17).
        "mc_world_info.tool": (
            "mc_world_info",
            2,
            "b8d63b8bc7295114d95e3e6b35ca49a397ce7861d2c7b1a4833b77f2b50879e5",
        ),
        # The owner's statistics (FOOD_TRACKER_PLAN.md §6, F5). Their prose carries the
        # rules the data needs read with: estimates are rough per meal and closer over a week,
        # no target exists unless the owner states one, burned is never a deficit to act on.
        # v3/v2 (F5): personal statistics, not medical readings, with a spoken-answer hint.
        # read_food_log v4: the tracker is JHealth, once "Food & weight", and both names mean it.
        # v7: the chart is off unless asked for (`show: true`); the numbers are the answer.
        "read_food_log.tool": (
            "read_food_log",
            8,
            "15b283622bbe863f0334e2ca524b82a2cc278c73e1464b985e48b41870f6c255",
        ),
        "read_weight.tool": (
            "read_weight",
            4,
            "90e85a4b6c50866a78a8d36ebdaacb4ba595ad04b7dfbdd4a519cfd666d690dd",
        ),
        # F5: the watch's sleep and heart rate through Health Connect, watch estimates and
        # no medical advice, one spoken sentence. v2: wake-ups, fell asleep, the timeline, the
        # best and worst night and week against week, and which night answers which question.
        # v3: the chart card only when asked for, each wake-up's clock times, and the newest
        # night against the others' average worked out by the tool. v4: card picks one of five
        # cards, each made for one question (SleepChatCard.tsx).
        # 2026-12-28, all four: `to_pad` writes the rows to a pad CSV for run_python (food v6,
        # weight v4, sleep v5, heart v3); heart's `minutes` writes its one-minute averages.
        "read_sleep.tool": (
            "read_sleep",
            6,
            "8f7c754a020c603d348fc71fb25720fa831f30eff555ad37a833d13005c7f839",
        ),
        "read_heart_rate.tool": (
            "read_heart_rate",
            3,
            "1f9b33624040e3d70af1782ebd2179a856f1bd5dcf9c01ce69ad1dd52ac049fb",
        ),
        # A meal from the chat (F6): a card, or with the Food log on asked in words; approved
        # only by the owner. v3: American spelling, no change in what it does. v4: with the Food
        # log on, his own device's spoken yes or undo acts.
        "log_food.tool": (
            "log_food",
            4,
            "9367b4b4ed154b048172e10d2a613bfe3ff9d634aa17d8fad6221afe63ff7188",
        ),
        # The trading-card stacks (CARD_VALUES_PLAN.md W3): read, or a scan started, no card.
        "card_values.tool": (
            "card_values",
            1,
            "d1ed6371f09fa3b337fabf592b92eb362253a35d18c36cc07b1f62621b25a5b9",
        ),
        # The box's food tables (F8a): reference data, read-only.
        "lookup_food.tool": (
            "lookup_food",
            1,
            "0f8831e4021e280053d80d372609d134aede164e49a85e6a7cfd5b049014998e",
        ),
        # The Minecraft bot's verbs and its look (MINECRAFT_BOT_PLAN.md §B2): one verb a call,
        # inside a goal only.
        "bot_attack.tool": (
            "bot_attack",
            1,
            "f81acd0fe329f445bb9324c4a27a4f40f06eb8b9180ecabfe6e339b2eb3dffac",
        ),
        "bot_collect.tool": (
            "bot_collect",
            1,
            "a29722e0f47786fede09853caf03c16d094388807ba6f6740d08f4c6393708ff",
        ),
        "bot_strip_mine.tool": (
            "bot_strip_mine",
            1,
            "f63de566c230402e8faa97515a12846e38ab1eeec1c315446b2b86d77e3ba743",
        ),
        # v1 (§B2b): dig to a buried block it knows of, as a strip mine digs.
        "bot_mine_to.tool": (
            "bot_mine_to",
            1,
            "1d69d97f009f64636f085011518c703833e300a3c7374efbdbcc3c268e8e4108",
        ),
        "bot_craft.tool": (
            "bot_craft",
            1,
            "0ea011eff89e9a9dfc55b6c1c1b508b10a8fb8c43b71cf92a675546483ff7330",
        ),
        "bot_eat.tool": (
            "bot_eat",
            1,
            "fdd77449a6a8bbf37f72558bd0aa1a0766b2ab21824d8e196ed149c085c8c751",
        ),
        "bot_respawn.tool": (
            "bot_respawn",
            1,
            "eec15b6d91404dcf63f837656dfc9fce3fbfc7146a558f54383e33cb37b2182f",
        ),
        "bot_follow.tool": (
            "bot_follow",
            1,
            "5e9dd1d7e1c89d08caa7ff135b82c6943e1ac8bc87fe0478b73af85bdbe57655",
        ),
        "bot_go.tool": (
            "bot_go",
            1,
            "bb297982f2f72c9307ed395550837338bdff120c32c532e0c45ddec29aa906e1",
        ),
        "bot_look.tool": (
            "bot_look",
            1,
            "a7f16d614aa024d4f527f6e5797cbd8c491789f2e0ec9e995998ea485bf28a4b",
        ),
        "bot_observe.tool": (
            "bot_observe",
            1,
            "942b7f576e9fc495ed6682f35842a753d07583c6d632f6d063e251fceb5af3c4",
        ),
        "bot_place.tool": (
            "bot_place",
            1,
            "8c523b7f57eb5468dd9f525ffd9f50a7ef533e8962c918b336f713fde090a422",
        ),
        "bot_say.tool": (
            "bot_say",
            1,
            "4c96098a67037a886a8168cefb83214c62678b9bc95297d249cde7ab51fa416f",
        ),
        "bot_smelt.tool": (
            "bot_smelt",
            1,
            "ec7d06471e632817a8a89e4dff040fbc9f9e296ee75eb773e68a819073d126d0",
        ),
        "bot_stop.tool": (
            "bot_stop",
            1,
            "b381a2ff181a7ead8480122f8277e981f6c750ee3b32600f42e106f7ee4205a1",
        ),
        # The home Wi-Fi watch, read only (LAN_DEVICES_PLAN.md L7).
        "wifi_devices.tool": (
            "wifi_devices",
            1,
            "8a2deb6f8538378847ef90a61c834710ad0912ac7f9c6534aefaea8e43547ab0",
        ),
        "wifi_device_history.tool": (
            "wifi_device_history",
            1,
            "f9cb1063560c54de919c181219d598833172c74c4a3cabe7b4258de367cc8b91",
        ),
        # The full text of a tool the catalog lists in one line (TOOL_CATALOG_PLAN.md T3).
        "tool_explain.tool": (
            "tool_explain",
            1,
            "52c8c877b2c6436e97743f1831cb2fcc7a920ffa8e28af17539f2d093b993447",
        ),
    }
    # Every shipped sidecar must appear above — a new `.tool` cannot slip in
    # unpinned (the gap this closes: propose_merge was registered but never pinned).
    on_disk = {p.name for p in TOOLS_DIR.glob("*.tool")}
    assert on_disk == set(pins), f"unpinned sidecars: {sorted(on_disk - set(pins))}"
    for filename, expected in pins.items():
        tf = load_tool(TOOLS_DIR / filename)
        assert (tf.spec.name, tf.spec.version, tf.digest) == expected


def test_analyze_stream_params_carry_no_enum() -> None:
    """Regression guard: `analyze_stream` must ship NO JSON-Schema `enum`. gpt-oss's
    harmony tool path (llama.cpp `--jinja`) builds a GBNF grammar over the tool union,
    and an `enum` on a property of this many-optional-property object deterministically
    segfaults the upstream (HTTP 500) — bisected via the debug tool-probe as the
    enum × full-optional-field-set interaction, not byte size. Allowed values live in the
    descriptions and are validated in the handler, so re-adding an `enum` here would
    reintroduce the crash for no gain. See the sidecar's frontmatter note."""
    props = load_tool(TOOLS_DIR / "analyze_stream.tool").spec.params["properties"]
    with_enum = [name for name, schema in props.items() if "enum" in schema]
    assert with_enum == [], f"analyze_stream props must not use enum (gpt-oss crash): {with_enum}"


def test_query_server_metrics_offered_to_jerv() -> None:
    """The host-metrics read is on jerv's allowlist and (declaring no domains) is
    visible to jerv's empty-scope session — owner data stays gated by the tables' RLS,
    but the hardware-telemetry summary is offered."""
    from jbrain.agent.agents import JERV_TOOLS
    from jbrain.agent.toolregistry import RegisteredTool, ToolRegistry

    async def noop(_args: dict, _ctx: ToolContext) -> ToolOutput:
        return ToolOutput("")

    assert "query_server_metrics" in JERV_TOOLS
    registry = ToolRegistry(
        [RegisteredTool(load_tool(TOOLS_DIR / "query_server_metrics.tool"), noop)]
    )
    # Empty scopes (a sandboxed jerv session) + jerv's allowlist still surfaces it.
    assert {t.name for t in registry.schemas_for(set(), JERV_TOOLS)} == {"query_server_metrics"}


def test_the_radio_tools_reach_jerv_and_only_jerv() -> None:
    """Both halves of the radio gate, each of which shipped wrong once.

    The tools were registered but absent from JERV_TOOLS, so the one agent that is
    supposed to tune the radio could not see them — and `sdr_listen` is the ONLY way
    to take the tuner lease (now `radio`'s listen action), so the composer icon and the
    whole tuner sheet were
    unreachable no matter what the owner asked for.

    They were also `external` rather than `web`, which is the opposite mistake: an
    `external` tool falls THROUGH to the `allow=None` wildcard, handing the radio to
    the Full Brain curator (staged as an egress Proposal, for a receiver that emits
    nothing). `web` is the correct class — an on-box sidecar, jerv-only by opt-in,
    like `transcribe` and `analyze_video`.
    """
    from jbrain.agent.agents import JERV_TOOLS
    from jbrain.agent.toolregistry import RegisteredTool, ToolRegistry

    async def noop(_args: dict, _ctx: ToolContext) -> ToolOutput:
        return ToolOutput("")

    radio = {"radio"}
    assert radio <= JERV_TOOLS
    registry = ToolRegistry(
        [RegisteredTool(load_tool(TOOLS_DIR / f"{name}.tool"), noop) for name in sorted(radio)]
    )
    # jerv's allowlist surfaces both, even in an empty-scope sandboxed session.
    assert {t.name for t in registry.schemas_for(set(), JERV_TOOLS)} == radio
    # The curator wildcard never absorbs them, at any scope — the `web` class gate.
    assert registry.schemas_for({"general"}) == []
    assert registry.schemas_for({"general", "health", "location"}) == []


# --- read_wiki (the read-only wiki-editorial tool) ------------------------


class FakeWiki:
    def __init__(self, article: dict | None):
        self.article = article

    async def get_article(self, ctx, article_id):  # noqa: ANN001
        return self.article if self.article and article_id == self.article["id"] else None


def _article() -> dict:
    return {
        "id": "a1",
        "title": "Priya Nair",
        "subtitle": "Person · machine-written",
        "lead": [{"kind": "p", "text": "Priya is a pediatrician.[1]"}],
        "sections": [
            {
                "heading": "Career",
                "domain": "general",
                "blocks": [{"kind": "p", "text": "Founded a clinic.[1]"}],
                "subsections": [
                    {"heading": "Training", "blocks": [{"kind": "p", "text": "Residency."}]}
                ],
            }
        ],
        "references": [
            {
                "n": 1,
                "meta": "Note · Sep 5, 2024",
                "domain": "general",
                "snippet": "opened the clinic",
            }
        ],
    }


def test_format_wiki_article_renders_lead_sections_and_references() -> None:
    out = format_wiki_article(_article())
    assert "# Priya Nair" in out
    assert "## Career [general]" in out
    assert "### Training" in out
    assert "Founded a clinic.[1]" in out
    assert "References:" in out and "[1] Note · Sep 5, 2024 — opened the clinic" in out


async def test_read_wiki_tool_returns_the_article_else_a_quiet_miss() -> None:
    from jbrain.agent.readtools import build_wiki_handlers

    handler = build_wiki_handlers(FakeWiki(_article()))["read_wiki"]  # type: ignore[arg-type]
    hit = await handler({"article_id": "a1"}, CTX)
    assert isinstance(hit, ToolOutput) and "Priya Nair" in hit
    miss = await handler({"article_id": "nope"}, CTX)
    assert "No wiki article" in miss
    empty = await handler({"article_id": ""}, CTX)
    assert "needs an article_id" in empty


def test_scratch_write_requires_content_and_ships_no_enum() -> None:
    """The load-bearing half of the 2026-08-28 fix, pinned.

    v2 listed only `filename` as required; across 85 consecutive calls the model supplied
    `filename` every time and `content` — optional — never once. llama.cpp compiles
    `required` into the tool grammar, so this list is the thing actually holding the fix up.
    The SHA pin above is a change-detector: it notices an edit, but anyone re-adding an enum
    or dropping `content` and regenerating the hash sails straight through it.

    The absent enum is a precaution, not the fix (see the sidecar) — but it is a deliberate
    one, and `analyze_stream` has the same guard for the same reason."""
    spec = load_tool(TOOLS_DIR / "scratch_write.tool").spec
    assert sorted(spec.params["required"]) == ["content", "filename"]
    assert sorted(spec.params["properties"]) == ["content", "filename", "mode"]
    with_enum = [n for n, sch in spec.params["properties"].items() if "enum" in sch]
    assert with_enum == [], f"scratch_write props must not use enum: {with_enum}"


def test_scratch_manage_keeps_new_filename_off_the_write_path() -> None:
    """`new_filename` means something for one op out of three, and while it sat on
    scratch_write the model filled it with junk ("/dev/null???") in place of the note. It
    belongs on the rarely-called housekeeping tool and must not drift back."""
    write = load_tool(TOOLS_DIR / "scratch_write.tool").spec
    manage = load_tool(TOOLS_DIR / "scratch_manage.tool").spec
    assert "new_filename" not in write.params["properties"]
    assert "new_filename" in manage.params["properties"]
    assert [n for n, sch in manage.params["properties"].items() if "enum" in sch] == []


def test_jmolt_can_actually_reach_its_scratchpad_tools() -> None:
    """The allowlist is what makes a tool reachable at runtime, and nothing tested it.

    Deleting `scratch_manage` from JMOLT_TOOLS passed every suite in the repo: the
    integration tests call handlers directly and so cannot see the gate. rename, empty and
    delete would have been silently unreachable to jmolt — the same shape of silent
    inertness as the H4 standing file that loaded nothing for three nights."""
    from jbrain.agent.agents import JMOLT_TOOLS

    for name in ("scratch_list", "scratch_read", "scratch_write", "scratch_manage"):
        assert name in JMOLT_TOOLS, f"jmolt cannot call {name}"


def test_the_write_tools_tell_the_model_the_owner_is_an_entity() -> None:
    """The absence this closes, in the owner's own words: *"the agent's tools seem to
    work, but they don't really make sense to me when looking at the tool usage for what
    they are accomplishing."*

    For "My dogs name is Boss" the pass resolved ONE surface and recorded
    `Boss.hasName -> "Boss"` — two calls to store that Boss is called Boss. Both halves
    of why are prose, which is why prose is what this pins: `resolve_entity` said only
    "never a role word", which rules out "my dog" and left the note's actual subject —
    Jeff — unresolvable and unmentioned; and nothing said that resolving a name already
    records the name, so spending a fact on it looked like work.

    A digest pin (above) proves a sidecar CHANGED. It cannot prove it still says the
    thing, and the thing is the behavior."""
    resolve = load_tool(TOOLS_DIR / "resolve_entity.tool")
    body = resolve.description or ""
    assert '"Me"' in body, "the owner must be resolvable, or a note about his dog has no subject"
    assert "hasName" in body, "resolving a name already records it; the model has to be told"

    surface = resolve.spec.params["properties"]["entities"]["items"]["properties"]["surface"]
    assert "Me" in surface["description"], "the role-word rule must carve out the owner"

    # And the subject of a fact asks for the NAME, so the owner's arguments block stops
    # reading `subject: "e1"`. Both have always worked; the handle was the one asked for.
    reading = load_tool(TOOLS_DIR / "close_reading.tool")
    subject = reading.spec.params["properties"]["facts"]["items"]["properties"]["subject"]
    assert "NAME" in subject["description"]

    # Constraint 8 — no JSON-Schema `enum` may reach a sidecar, at any depth: it
    # segfaults the gpt-oss harmony grammar.
    for tool in (resolve, reading, load_tool(TOOLS_DIR / "ask_owner.tool")):
        assert "enum" not in json.dumps(tool.spec.params), tool.spec.name
