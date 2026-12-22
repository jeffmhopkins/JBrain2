"""Search and read the owner's past chats under one approved ask (docs/archive/CHAT_SEARCH_PLAN.md).

Every query here runs as `chat_search_context(ask_id)`, never as the owner: the database admits
only the chats the owner left searchable, and only while that ask is live (migration 0338). A
policy admits whole rows, so which columns come out is this module's job: titles, dates and
`content`, and never a turn's `tools`, `reasoning` or `wire`, which hold what jerv read from
elsewhere (a test pins it).
"""

from __future__ import annotations

import re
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
_ADDRESS = re.compile(r"@|\w\.\w")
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


def _plain(words: str) -> str:
    """The words as Postgres can take and match them: nothing it refuses (NUL, a lone surrogate),
    and `sage-gray` or `sage/gray` as two words, since as one it would miss a chat that wrote
    `sage gray`. A word with an @ or a dot inside it is an address, which Postgres keeps whole."""
    clean = words.encode("utf-8", "ignore").decode().replace("\x00", " ")
    return " ".join(w if _ADDRESS.search(w) else re.sub("[-/]", " ", w) for w in clean.split())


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
        {"words": _plain(words)[:1000], "cap": _MAX_WORDS},
    )
    return [str(r) for (r,) in rows.all()]


_IN_PERIOD = (
    " (CAST(:after AS timestamptz) IS NULL OR t.created_at >= :after)"
    " AND (CAST(:before AS timestamptz) IS NULL OR t.created_at < :before)"
)


async def _by_words(
    s: AsyncSession, lexemes: list[str], after: datetime | None, before: datetime | None
) -> SearchResult:
    """One scan that asks each word of each turn and title, so a chat's count of words found says
    whether it has them all, wherever in the chat each one is. Chats go by that count, then a
    title that matches, then how often they match, then the newest. `ts_rank` only picks the
    snippets of the chats listed: over every match it doubled the time of a search."""
    each = {f"w{i}": _tsquery([lx], "") for i, lx in enumerate(lexemes)}
    count = " + ".join(f"bool_or(m.tsv @@ CAST(:{w} AS tsquery))::int" for w in each)
    any_word = _tsquery(lexemes, " | ")
    period = {"after": after, "before": before}
    rows = (
        await s.execute(
            text(
                f"""
                WITH m AS (
                    SELECT t.session_id, t.search_tsv AS tsv, t.created_at, false AS title
                    FROM app.agent_turns t
                    WHERE t.search_tsv @@ CAST(:any AS tsquery) AND {_IN_PERIOD}
                    UNION ALL
                    SELECT c.id, to_tsvector('pg_catalog.english', c.title), NULL, true
                    FROM app.agent_sessions c
                    WHERE to_tsvector('pg_catalog.english', c.title) @@ CAST(:any AS tsquery)
                      AND ((CAST(:after AS timestamptz) IS NULL
                            AND CAST(:before AS timestamptz) IS NULL)
                           OR EXISTS (SELECT 1 FROM app.agent_turns t
                                      WHERE t.session_id = c.id AND {_IN_PERIOD}))
                ),
                found AS (
                    SELECT m.session_id, {count} AS n, bool_or(m.title) AS titled,
                           count(*) AS times, max(m.created_at) AS at
                    FROM m GROUP BY m.session_id
                )
                SELECT c.id, c.title, c.last_active_at, f.n, f.at
                FROM found f JOIN app.agent_sessions c ON c.id = f.session_id
                ORDER BY f.n DESC, f.titled DESC, f.times DESC, c.last_active_at DESC
                LIMIT :chats
                """
            ),
            {"any": any_word, "chats": MAX_CHATS, **each, **period},
        )
    ).all()
    # Sorted by how many words were found, so if any chat has them all the first one does.
    all_words = bool(rows) and rows[0].n == len(lexemes)
    kept = [r for r in rows if r.n == len(lexemes)] if all_words else list(rows)
    snippets = await _snippets(s, [r.id for r in kept], any_word, period)
    return SearchResult(
        [
            ChatHit(
                session_id=str(r.id),
                title=r.title,
                at=r.at or r.last_active_at,
                snippets=snippets.get(r.id, []),
            )
            for r in kept
        ],
        all_words=all_words,
    )


async def _snippets(
    s: AsyncSession, chats: list[uuid.UUID], query: str, period: dict[str, datetime | None]
) -> dict[uuid.UUID, list[Snippet]]:
    """Each chat's best matching turns, best first, cut to the words around the match."""
    rows = await s.execute(
        text(
            f"""
            SELECT b.session_id, b.seq, b.role, b.created_at,
                   ts_headline('pg_catalog.english', left(b.content, 200000),
                               CAST(:q AS tsquery),
                               'StartSel="", StopSel="", MaxFragments=2, MaxWords=30, MinWords=12,'
                               ' FragmentDelimiter=" … "') AS body
            FROM (
                SELECT t.session_id, t.seq, t.role, t.created_at, t.content,
                       row_number() OVER (
                           PARTITION BY t.session_id
                           ORDER BY ts_rank(t.search_tsv, CAST(:q AS tsquery)) DESC, t.seq DESC
                       ) AS place
                FROM app.agent_turns t
                WHERE t.session_id = ANY(:chats)
                  AND t.search_tsv @@ CAST(:q AS tsquery) AND {_IN_PERIOD}
            ) b WHERE b.place <= :most ORDER BY b.session_id, b.place
            """
        ),
        {"q": query, "chats": chats, "most": MAX_SNIPPETS, **period},
    )
    out: dict[uuid.UUID, list[Snippet]] = {}
    for r in rows.all():
        out.setdefault(r.session_id, []).append(
            Snippet(seq=r.seq, role=r.role, at=r.created_at, text=" ".join(r.body.split()))
        )
    return out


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


# Enough of a chat's first message to know it by.
_OPENING_CHARS = 160


async def show(
    maker: async_sessionmaker[AsyncSession], ask_id: str, session_ids: Sequence[str]
) -> list[ChatHit]:
    """These chats, in this order, each with the owner's first message to know it by. One this ask
    may not read is left out, whatever the reason."""
    ids = [uuid.UUID(i) for i in session_ids][:MAX_CHATS]
    async with scoped_session(maker, chat_search_context(ask_id)) as s:
        chats = await s.execute(
            text("SELECT id, title, last_active_at FROM app.agent_sessions WHERE id = ANY(:ids)"),
            {"ids": ids},
        )
        by_id = {r.id: r for r in chats.all()}
        openings = await s.execute(
            text(
                "SELECT DISTINCT ON (session_id) session_id, seq, role, created_at,"
                f" left(content, {_OPENING_CHARS}) AS body FROM app.agent_turns"
                " WHERE session_id = ANY(:ids) AND role = 'user' ORDER BY session_id, seq"
            ),
            {"ids": list(by_id)},
        )
        first = {
            r.session_id: Snippet(r.seq, r.role, r.created_at, " ".join(r.body.split()))
            for r in openings.all()
        }
    return [
        ChatHit(str(i), by_id[i].title, by_id[i].last_active_at, [first[i]] if i in first else [])
        for i in dict.fromkeys(ids)
        if i in by_id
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
    # The turn numbers come back from the model: one Postgres can't hold names no turn.
    if any(not 0 <= n < 2**31 - 1 for n in (around or 0, *(start or ()))):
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
                    "  substr(content, CASE WHEN seq = :seq THEN :first ELSE 1 END, :page)"
                    "   AS body"
                    " FROM app.agent_turns WHERE session_id = :sid AND seq >= :seq"
                    " ORDER BY seq LIMIT :cap"
                ),
                {
                    "sid": sid,
                    "seq": seq,
                    "first": offset + 1,
                    "page": PAGE_CHARS,
                    "cap": _PAGE_TURNS + 1,
                },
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
        if turns and (len(r.body) > left or len(turns) == _PAGE_TURNS):
            following = (r.seq, 0)
            break
        turns.append(PageTurn(r.seq, r.role, r.created_at, r.body, begin))
        left -= len(r.body)
        if begin + len(r.body) < r.size:
            following = (r.seq, begin + len(r.body))
            break
    return ChatPage(session_id, title, turns, following, earlier)


async def _lead_in(s: AsyncSession, sid: uuid.UUID, around: int) -> int:
    """The turn before `around`, if it is short and the hit still fits after it."""
    rows = (
        await s.execute(
            text(
                "SELECT seq, length(content) AS size FROM app.agent_turns"
                " WHERE session_id = :sid AND seq <= :seq ORDER BY seq DESC LIMIT 2"
            ),
            {"sid": sid, "seq": around},
        )
    ).all()
    if len(rows) < 2:
        return around
    hit, before = rows
    fits = before.size + min(hit.size, PAGE_CHARS) <= PAGE_CHARS
    return int(before.seq) if before.size <= _LEAD_CHARS and fits else around
