"""Search and read the owner's past chats, under one approved ask (docs/plans/CHAT_SEARCH_PLAN.md).

Every query here runs as `chat_search_context(ask_id)`, never as the owner: the database admits
only the chats the owner left searchable, and only while that ask is live (migration 0337). A
policy admits whole rows, so which columns come out is this module's job: titles, dates and
`content`, and never a turn's `tools`, `reasoning` or `wire`, which hold what jerv read from
elsewhere (a test pins it).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import chat_search_context, scoped_session

MAX_CHATS = 8
MAX_SNIPPETS = 3
PAGE_CHARS = 12_000
# More distinct words than this narrows nothing and costs a match each.
_MAX_WORDS = 12
# A read around a hit starts at the message it answers, unless that is long enough to crowd the
# hit off the page.
_LEAD_CHARS = 2_000
# A page never needs more turns than this to fill; it bounds a chat of one-word messages.
_PAGE_TURNS = 200


class NothingToSearch(ValueError):
    """Neither words nor a date were given, or the words were all ones too common to match."""


@dataclass(frozen=True)
class Snippet:
    # The turn it came from, for `read(around=...)`.
    seq: int
    role: str
    at: datetime
    text: str


@dataclass(frozen=True)
class ChatHit:
    session_id: str
    title: str
    # The newest matching turn's time; the chat's last activity when only its title matched.
    at: datetime
    snippets: list[Snippet] = field(default_factory=list)


@dataclass(frozen=True)
class SearchResult:
    hits: list[ChatHit]
    # False when no chat held every word and these hold only some of them.
    all_words: bool


@dataclass(frozen=True)
class PageTurn:
    seq: int
    role: str
    at: datetime
    text: str
    # Where in the turn this text starts, when a long turn runs over several pages.
    offset: int = 0


@dataclass(frozen=True)
class ChatPage:
    session_id: str
    title: str
    turns: list[PageTurn]
    # (seq, offset) for `read(start=...)`, or None at the end of the chat.
    next_start: tuple[int, int] | None
    has_earlier: bool


def _tsquery(lexemes: Sequence[str], joiner: str) -> str:
    """Lexemes as tsquery text. They are quoted rather than re-parsed: Postgres already made them
    from the words, and a second parse would split one like `sage-gray` again."""
    quoted = ("'" + lx.replace("\\", "\\\\").replace("'", "''") + "'" for lx in lexemes)
    return joiner.join(quoted)


async def search(
    maker: async_sessionmaker[AsyncSession],
    ask_id: str,
    *,
    words: str = "",
    after: datetime | None = None,
    before: datetime | None = None,
) -> SearchResult:
    """The chats that hold these words, best first: every word somewhere in the chat's title or
    its messages, or any of them when no chat has all. With no words, the chats that have a
    message in the period, newest first."""
    async with scoped_session(maker, chat_search_context(ask_id)) as s:
        lexemes = await _lexemes(s, words)
        if lexemes:
            return await _by_words(s, lexemes, after, before)
        if after is None and before is None:
            raise NothingToSearch("no words to search for and no dates")
        return SearchResult(await _by_period(s, after, before), all_words=True)


async def _lexemes(s: AsyncSession, words: str) -> list[str]:
    rows = await s.execute(
        text(
            "SELECT lexeme FROM unnest(to_tsvector('pg_catalog.english', :words))"
            " ORDER BY positions[1] LIMIT :cap"
        ),
        {"words": words[:1000], "cap": _MAX_WORDS},
    )
    return [str(r) for (r,) in rows.all()]


_IN_PERIOD = (
    " (CAST(:after AS timestamptz) IS NULL OR t.created_at >= :after)"
    " AND (CAST(:before AS timestamptz) IS NULL OR t.created_at < :before)"
)


async def _by_words(
    s: AsyncSession, lexemes: list[str], after: datetime | None, before: datetime | None
) -> SearchResult:
    """`words` is one tsquery per word, so a chat's count of distinct words found says whether it
    has them all, wherever in the chat each one is."""
    rows = (
        await s.execute(
            text(
                f"""
                WITH hit AS (
                    SELECT t.session_id, t.seq, t.role, t.created_at, t.search_tsv,
                           ts_rank(t.search_tsv, CAST(:any AS tsquery)) AS rank
                    FROM app.agent_turns t
                    WHERE t.search_tsv @@ CAST(:any AS tsquery) AND {_IN_PERIOD}
                ),
                titled AS (
                    SELECT c.id AS session_id, to_tsvector('pg_catalog.english', c.title) AS tsv
                    FROM app.agent_sessions c
                    WHERE to_tsvector('pg_catalog.english', c.title) @@ CAST(:any AS tsquery)
                      AND ((CAST(:after AS timestamptz) IS NULL
                            AND CAST(:before AS timestamptz) IS NULL)
                           OR EXISTS (SELECT 1 FROM app.agent_turns t
                                      WHERE t.session_id = c.id AND {_IN_PERIOD}))
                ),
                word AS (SELECT q::tsquery AS q FROM unnest(CAST(:words AS text[])) AS q),
                found AS (
                    SELECT h.session_id, w.q::text AS q FROM hit h JOIN word w
                        ON h.search_tsv @@ w.q
                    UNION
                    SELECT n.session_id, w.q::text FROM titled n JOIN word w ON n.tsv @@ w.q
                ),
                scored AS (
                    SELECT f.session_id, count(*) AS n,
                           coalesce((SELECT max(h.rank) FROM hit h
                                     WHERE h.session_id = f.session_id), 0)
                           + CASE WHEN EXISTS (SELECT 1 FROM titled n
                                               WHERE n.session_id = f.session_id)
                                  THEN 0.5 ELSE 0 END AS rank
                    FROM found f GROUP BY f.session_id
                )
                SELECT c.id::text AS id, c.title, c.last_active_at, x.n,
                       (SELECT max(h.created_at) FROM hit h WHERE h.session_id = c.id) AS at,
                       ARRAY(SELECT h.seq FROM hit h WHERE h.session_id = c.id
                             ORDER BY h.rank DESC, h.seq DESC LIMIT :snippets) AS seqs
                FROM scored x JOIN app.agent_sessions c ON c.id = x.session_id
                ORDER BY x.n DESC, x.rank DESC, c.last_active_at DESC
                LIMIT :chats
                """
            ),
            {
                "any": _tsquery(lexemes, " | "),
                "words": [_tsquery([lx], "") for lx in lexemes],
                "after": after,
                "before": before,
                "snippets": MAX_SNIPPETS,
                "chats": MAX_CHATS,
            },
        )
    ).all()
    # Sorted by how many words were found, so if any chat has them all the first one does.
    all_words = bool(rows) and rows[0].n == len(lexemes)
    kept = [r for r in rows if r.n == len(lexemes)] if all_words else list(rows)
    snippets = await _snippets(s, [q for r in kept for q in r.seqs], _tsquery(lexemes, " | "))
    return SearchResult(
        [
            ChatHit(
                session_id=r.id,
                title=r.title,
                at=r.at or r.last_active_at,
                snippets=[snippets[q] for q in r.seqs if q in snippets],
            )
            for r in kept
        ],
        all_words=all_words,
    )


async def _snippets(s: AsyncSession, seqs: list[int], query: str) -> dict[int, Snippet]:
    if not seqs:
        return {}
    rows = await s.execute(
        text(
            "SELECT t.seq, t.role, t.created_at,"
            "  ts_headline('pg_catalog.english', left(t.content, 200000), CAST(:q AS tsquery),"
            '   \'StartSel="", StopSel="", MaxFragments=2, MaxWords=30, MinWords=12,'
            ' FragmentDelimiter=" … "\') AS body'
            " FROM app.agent_turns t WHERE t.seq = ANY(:seqs)"
        ),
        {"q": query, "seqs": seqs},
    )
    return {
        r.seq: Snippet(seq=r.seq, role=r.role, at=r.created_at, text=" ".join(r.body.split()))
        for r in rows.all()
    }


async def _by_period(
    s: AsyncSession, after: datetime | None, before: datetime | None
) -> list[ChatHit]:
    # Two steps, because one query joining the chats to their turns took 50 s on 45,000 of them:
    # the planner can't see past the row policies and nests one scan in the other.
    chats = (
        await s.execute(
            text(
                f"""
                SELECT t.session_id AS id, max(t.created_at) AS at, min(t.seq) AS first
                FROM app.agent_turns t WHERE {_IN_PERIOD}
                GROUP BY t.session_id ORDER BY at DESC LIMIT :chats
                """
            ),
            {"after": after, "before": before, "chats": MAX_CHATS},
        )
    ).all()
    openings = await s.execute(
        text(
            "SELECT c.id, c.title, t.seq, t.role, t.created_at, left(t.content, 240) AS body"
            " FROM app.agent_turns t JOIN app.agent_sessions c ON c.id = t.session_id"
            " WHERE t.session_id = ANY(:ids) AND t.seq = ANY(:seqs)"
        ),
        {"ids": [r.id for r in chats], "seqs": [r.first for r in chats]},
    )
    first = {r.id: r for r in openings.all()}
    return [
        ChatHit(
            session_id=str(r.id),
            title=first[r.id].title,
            at=r.at,
            snippets=[
                Snippet(
                    first[r.id].seq,
                    first[r.id].role,
                    first[r.id].created_at,
                    " ".join(first[r.id].body.split()),
                )
            ],
        )
        for r in chats
        # A chat barred or deleted between the two reads is simply not listed.
        if r.id in first
    ]


async def read(
    maker: async_sessionmaker[AsyncSession],
    ask_id: str,
    session_id: str,
    *,
    around: int | None = None,
    start: tuple[int, int] | None = None,
) -> ChatPage | None:
    """One page of a chat: from its beginning, `around` a hit's turn, or from a page's
    `next_start`. None when this ask may not read that chat, whatever the reason."""
    try:
        sid = uuid.UUID(session_id)
    except ValueError:
        return None
    async with scoped_session(maker, chat_search_context(ask_id)) as s:
        title = (
            await s.execute(
                text("SELECT title FROM app.agent_sessions WHERE id = :sid"), {"sid": sid}
            )
        ).scalar_one_or_none()
        if title is None:
            return None
        if start is None and around is not None:
            start = (await _lead_in(s, sid, around), 0)
        seq, offset = start or (0, 0)
        rows = (
            await s.execute(
                # Only the first turn is entered part way; every turn is cut at one page.
                text(
                    "SELECT seq, role, created_at, length(content) AS size,"
                    "  substr(content, CASE WHEN seq = :seq THEN :offset + 1 ELSE 1 END, :page)"
                    "   AS body"
                    " FROM app.agent_turns WHERE session_id = :sid AND seq >= :seq"
                    " ORDER BY seq LIMIT :cap"
                ),
                {"sid": sid, "seq": seq, "offset": offset, "page": PAGE_CHARS, "cap": _PAGE_TURNS},
            )
        ).all()
        earlier = offset > 0 or bool(
            (
                await s.execute(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM app.agent_turns"
                        " WHERE session_id = :sid AND seq < :seq)"
                    ),
                    {"sid": sid, "seq": seq},
                )
            ).scalar_one()
        )
    turns: list[PageTurn] = []
    left = PAGE_CHARS
    following: tuple[int, int] | None = None
    for r in rows:
        begin = offset if r.seq == seq else 0
        # A turn that would only start here goes whole on the next page, unless it is the first.
        if turns and len(r.body) > left:
            following = (r.seq, 0)
            break
        turns.append(PageTurn(r.seq, r.role, r.created_at, r.body, begin))
        left -= len(r.body)
        if begin + len(r.body) < r.size:
            following = (r.seq, begin + len(r.body))
            break
    else:
        if len(rows) == _PAGE_TURNS:
            following = (rows[-1].seq + 1, 0)
    return ChatPage(session_id, title, turns, following, earlier)


async def _lead_in(s: AsyncSession, sid: uuid.UUID, around: int) -> int:
    """The turn before `around`, if it is short enough to read on the way; else `around`."""
    before = (
        await s.execute(
            text(
                "SELECT seq, length(content) AS size FROM app.agent_turns"
                " WHERE session_id = :sid AND seq < :seq ORDER BY seq DESC LIMIT 1"
            ),
            {"sid": sid, "seq": around},
        )
    ).one_or_none()
    return int(before.seq) if before is not None and before.size <= _LEAD_CHARS else around
