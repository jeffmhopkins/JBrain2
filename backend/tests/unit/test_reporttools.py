"""`save_report`'s citation check and argument guards (docs/plans/JERV_PLANS_AND_TASKS_PLAN.md
P3). The library write itself is `persist_report`, covered by the research corpus tests; here
the no-DB branches: a report may cite only pages a tool read, every marker must resolve and
every source must be cited."""

import pytest

from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.reporttools import _ledger_from_turns, build_report_handlers, check_citations
from jbrain.agent.transcript_store import TurnRecord
from jbrain.db.session import SessionContext

READ = {"https://example.com/a": "Page A", "https://example.org/b/": "Page B"}


def test_a_report_citing_only_read_pages_passes() -> None:
    problems, stored = check_citations(
        "A is true.[^1] B too.[^2]", ["https://EXAMPLE.com/a#top", "https://example.org/b"], READ
    )
    assert problems == []
    assert stored == [
        {"url": "https://example.com/a", "title": "Page A", "read": True},
        {"url": "https://example.org/b/", "title": "Page B", "read": True},
    ]


def test_an_unread_source_is_refused_by_name() -> None:
    problems, _ = check_citations("X.[^1]", ["https://invented.example/x"], READ)
    assert len(problems) == 1 and "https://invented.example/x" in problems[0]


def test_dangling_and_unused_markers_are_refused() -> None:
    problems, _ = check_citations(
        "A.[^1] C.[^3]", ["https://example.com/a", "https://example.org/b"], READ
    )
    text = " ".join(problems)
    assert "[^3]" in text and "never cited" in text and "2 (https://example.org/b)" in text


def test_sources_without_any_marker_are_refused() -> None:
    problems, _ = check_citations("No markers.", ["https://example.com/a"], READ)
    assert any("no [^n] markers" in p for p in problems)


def test_footnote_definitions_and_code_are_not_citations() -> None:
    body = "Prose with no markers.\n\n`[^1]`\n\n```\n[^2]\n```\n\n[^1]: https://example.com/a"
    problems, _ = check_citations(body, ["https://example.com/a"], READ)
    assert any("no [^n] markers" in p for p in problems)


def test_a_report_without_sources_is_refused() -> None:
    problems, _ = check_citations("An uncited essay.", [], READ)
    assert any("needs sources" in p for p in problems)


def test_links_written_into_the_body_must_be_read_pages() -> None:
    body = "A.[^1] See [the study](https://evil.example/x) and https://example.org/b"
    problems, _ = check_citations(body, ["https://example.com/a"], READ)
    assert len(problems) == 1 and "https://evil.example/x" in problems[0]
    assert "example.org" not in problems[0]


def test_the_fullwidth_marker_counts() -> None:
    problems, _ = check_citations("A.【1】", ["https://example.com/a"], READ)
    assert problems == []


def test_the_ledger_reads_only_opened_pages_from_earlier_turns() -> None:
    turns = [
        TurnRecord(role="user", content="research"),
        TurnRecord(
            role="assistant",
            content="",
            tools=[
                {
                    "name": "web_search",
                    "web_sources": [{"url": "https://hit.example", "title": "Hit"}],
                },
                {
                    "name": "web_fetch",
                    "web_sources": [{"url": "https://read.example", "title": "R", "read": True}],
                },
            ],
        ),
    ]
    assert _ledger_from_turns(turns) == {"https://read.example": "R"}


_HANDLERS = build_report_handlers(None)  # type: ignore[arg-type]


def _ctx() -> ToolContext:
    return ToolContext(
        session=SessionContext(principal_id="p", principal_kind="owner"),
        scopes=(),
        agent_session_id=None,
    )


@pytest.mark.parametrize(
    ("args", "expect"),
    [
        ({"question": "", "markdown": "x", "sources": []}, "needs the `question`"),
        ({"question": "q" * 501, "markdown": "x", "sources": []}, "under 500"),
        ({"question": "q", "markdown": "x", "sources": "u"}, "must be a list"),
        (
            {
                "question": "q",
                "markdown": "x",
                "sources": ["https://a.example", "https://A.example/"],
            },
            "listed twice",
        ),
        (
            {"question": "q", "markdown": "x", "sources": [], "retention_days": 0},
            "retention_days",
        ),
        ({"question": "q", "markdown": "x[^1]", "sources": ["https://a.example"]}, "never opened"),
    ],
)
async def test_bad_calls_save_nothing(args: dict, expect: str) -> None:
    out = await _HANDLERS["save_report"](args, _ctx())
    assert isinstance(out, str) and out.startswith("Nothing saved") and expect in out


async def test_this_turns_reads_count() -> None:
    ctx = _ctx()
    ctx.read_pages["https://a.example/p"] = "P"
    out = await _HANDLERS["save_report"](
        {
            "question": "q",
            "markdown": "x[^1] y[^2]",
            "sources": ["https://a.example/p", "https://b.example"],
        },
        ctx,
    )
    assert isinstance(out, str) and "https://b.example" in out and "a.example/p" not in out


async def test_a_clean_report_is_filed_under_its_own_tool(monkeypatch: pytest.MonkeyPatch) -> None:
    saved: dict = {}

    async def fake_persist(maker: object, **kw: object) -> str:
        saved.update(kw)
        return "r1"

    async def fake_load(self: object, ctx: object, sid: str) -> list:
        return [
            TurnRecord(
                role="assistant",
                content="",
                tools=[
                    {
                        "web_sources": [
                            {"url": "https://old.example/p", "title": "Old", "read": True}
                        ]
                    }
                ],
            )
        ]

    monkeypatch.setattr("jbrain.agent.reporttools.persist_report", fake_persist)
    monkeypatch.setattr("jbrain.agent.reporttools.AgentTranscript.load", fake_load)
    handlers = build_report_handlers(None)  # type: ignore[arg-type]
    ctx = ToolContext(
        session=SessionContext(principal_id="p", principal_kind="owner"),
        scopes=(),
        agent_session_id="s1",
    )
    ctx.read_pages["https://new.example/q"] = "New"
    out = await handlers["save_report"](
        {
            "question": "What changed?",
            "markdown": "Earlier.[^1] Now.[^2]",
            "sources": ["https://old.example/p", "https://new.example/q"],
            "retention_days": 7,
        },
        ctx,
    )
    assert isinstance(out, ToolOutput) and out.view is not None
    assert out.view.data["complexity"] == "plan" and out.view.data["sub_agents"] == 2
    assert saved["tool"] == "plan_report" and saved["session_id"] == "s1"
    assert saved["retention_days"] == 7
    assert [s["title"] for s in saved["sources"]] == ["Old", "New"]


def test_live_link_forms_are_all_checked() -> None:
    body = (
        "A.[^1] [x](HTTPS://evil.example) [y](https:evil.example) 【https://evil.example/z】"
        " Fences use ``` marks.\n\nSee [w](https://hidden.example).\n\nClose with ``` too."
    )
    problems, _ = check_citations(body, ["https://example.com/a"], READ)
    text = " ".join(problems)
    for bad in ("HTTPS://evil.example", "https:evil.example", "evil.example/z", "hidden.example"):
        assert bad in text


def test_read_pages_written_as_links_or_text_pass() -> None:
    body = (
        "A.[^1] [Page A](HTTPS://Example.com/a) 【https://example.com/a】 **https://x.example/y**"
        "\n\n```\n[code](https://in-code.example)\n```"
    )
    problems, _ = check_citations(body, ["https://example.com/a"], READ)
    assert problems == []
