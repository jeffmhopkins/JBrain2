"""Widgets: a chat's saved fetch-and-draw jobs, and the run behind them (WIDGETS_PLAN.md, W1).

A widget is a few literal GET URLs fixed when it is saved, a Python snippet, and how its card is
drawn. A run fetches the URLs here in the api, hands the bodies to the network-less `pysandbox` as
`artifacts/<source name>` with `artifacts/meta.json`, reads the one JSON result the code printed
(or wrote to `widget.json`), and renders its `html` in `htmlrender` as a chat image. That saves
Dave a fetch-read-retype-draw loop of twenty-odd steps every time a card needs to be current.

**Nothing a widget computes ever reaches a URL** (§4). `web_fetch` may run directly because jerv
holds almost no personal context, but a sandbox that loads the chat's pad and could build its
own URL could carry what it loaded out in the path. So the sandbox never gets a network, the URLs
are the literal strings in the row, and only a clean owner turn saves new ones outright
(`may_save`, the rule `futuretasktools.may_schedule` uses); any other save is an ask card listing
every address, and the widget does not run until the owner allows it. Changing only the code of
an approved widget saves outright: code can't change what leaves the box. A watched widget is
the exception (W3): its code decides when the owner's phone is pushed or Dave is woken, so on a
watched widget a code or `alert_hold` change from any but a clean owner turn is an ask too.

A widget may also name a few of the chat's own files (`files`), handed to every run beside the
fetched bodies. Like the pad they can't change what leaves the box, but they are the chat's data,
so adding or changing them from any but a clean owner turn asks, as turning the pad on does. The
owner's answer on an ask card is kept (`chat_widget_answers`) until Dave's next turn reads it.
"""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import ipaddress
import json
import re
import unicodedata
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Final, Protocol
from urllib.parse import urlsplit

import structlog
from sqlalchemy import cast, delete, func, select, text, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent import url_provenance, watchalerts, widgetschedule
from jbrain.agent.futuretasktools import future_task_run
from jbrain.agent.loop import ToolContext
from jbrain.agent.remindertools import owner_turn, reminder_depth
from jbrain.agent.session import AgentSessionRepo, read_context
from jbrain.agent.tool_artifacts import artifact_domain, artifact_scopes
from jbrain.agent.widgetcontrols import (
    CONTROLS_FILE,
    Control,
    ControlError,
    check_slots,
    checked_values,
    effective_values,
    fill_url,
    inputs_of,
)
from jbrain.agent.widgetschedule import Schedule
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.agent import (
    AgentSession,
    ChatReminder,
    ChatWidget,
    ChatWidgetAnswer,
    WidgetLibraryItem,
)
from jbrain.pysandbox import Ran
from jbrain.web.fetch import FetchedFile, WebFetchError, guard_public_host
from jbrain.web.netguard import is_public_ip

log = structlog.get_logger()

# The plan's limits (§6, open for the owner in §9).
MAX_WIDGETS_PER_CHAT: Final = 5
# The most the Tasks page lists: every widget can hold a schedule, and a page stays readable.
MAX_STANDING: Final = 200
MAX_SOURCES: Final = 6
MAX_CODE_BYTES: Final = 20_000
MAX_SOURCE_BYTES: Final = 2_000_000
MAX_URL_CHARS: Final = 2_000
DEFAULT_WIDTH: Final = 720
MIN_WIDTH: Final = 240
MAX_WIDTH: Final = 1600
THEMES: Final = frozenset({"dark", "light"})
# A fetch is a GET of a feed, not a download: past this every source has had its chance.
FETCH_WALL_SECONDS: Final = 45.0
SANDBOX_TIMEOUT_SECONDS: Final = 30.0
# Fetch, sandbox, render and the writes, end to end.
RUN_WALL_SECONDS: Final = 120.0
META_FILE: Final = "meta.json"
# The sandbox cuts stdout at 10,000 characters, and a map card's SVG is longer than that, so the
# code may write its result to this file in the working folder instead of printing it.
RESULT_FILE: Final = "widget.json"
MAX_VALUES_CHARS: Final = 8_000
MAX_ALERT_CHARS: Final = 2_000
MAX_AS_OF_CHARS: Final = 64
# A widget's own data from the chat (a TLE set, a coastline), not a library: the code cap is for
# code, and five small files hold what a card needs.
MAX_FILES: Final = 5
MAX_FILES_BYTES: Final = 2_000_000

NAME_RE: Final = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
# The sandbox's own rule for a file under artifacts/ (deploy/pysandbox/server.py), shorter.
SOURCE_NAME_RE: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}(\.[A-Za-z0-9]{1,8})?")
# A file's name under artifacts/: the sandbox's own rule, so a run never sends a name it refuses.
FILE_NAME_RE: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}(\.[A-Za-z0-9]{1,8})?")
# Names an owner gives a box on his own network: never a widget's source, which runs unwatched.
_PRIVATE_SUFFIXES: Final = (
    "localhost",
    ".local",
    ".lan",
    ".internal",
    ".home.arpa",
    ".localdomain",
)


class WidgetRefused(Exception):
    """A save, run or answer that a limit refused; `str(exc)` says which, in words for jerv."""


class SourceFailed(WidgetRefused):
    """Sources that could not be fetched or read, naming every one that failed, so a save's try
    can tell a new address that doesn't work from an allowed feed that is down for a moment.
    `safe` is the same failure in the box's words alone: the message may quote what the server
    chose (its Content-Type, where it redirected), and a try that is merely skipped hands its
    words to Dave unfenced."""

    def __init__(self, message: str, sources: frozenset[str], safe: str | None = None) -> None:
        super().__init__(message)
        self.sources = sources
        self.safe = safe if safe is not None else message


class StaleProposal(WidgetRefused):
    """The owner answered a card whose addresses are no longer the ones waiting."""


class WidgetBusy(WidgetRefused):
    """A run asked for while the same widget's last one is still going."""


@dataclass(frozen=True)
class Source:
    name: str
    url: str

    def as_json(self) -> dict[str, str]:
        return {"name": self.name, "url": self.url}


@dataclass(frozen=True)
class WidgetFile:
    """One of the chat's files a widget reads: the name its code opens under artifacts/, the
    attachment it is, and that attachment's own filename and size for the card."""

    name: str
    attachment_id: str
    filename: str = ""
    size: int = 0

    def as_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "attachment_id": self.attachment_id,
            "filename": self.filename,
            "size": self.size,
        }


def _files(raw: object) -> tuple[WidgetFile, ...]:
    if not isinstance(raw, list):
        return ()
    return tuple(
        WidgetFile(
            str(f.get("name", "")),
            str(f.get("attachment_id", "")),
            str(f.get("filename", "")),
            int(f.get("size") or 0),
        )
        for f in raw
        if isinstance(f, dict)
    )


def ask_digest(
    sources: Sequence[Source],
    code: str,
    pad: bool,
    controls: Sequence[Control] = (),
    alert_template: str | None = None,
    alert_hold: int = 1,
    files: Sequence[WidgetFile] = (),
    title: str | None = None,
    research: Mapping[str, Any] | None = None,
) -> str:
    """What the owner's Allow is bound to: the exact addresses the card showed, with the code,
    the pad flag, the controls (their ranges bound the slots) and the alert words (they reach
    his phone) that would run beside them, so a tap on an old card can never approve what a
    later save put in their place. A widget with no controls and no alert words hashes as it
    did before they existed, so a card drawn then still answers. The hold (how many runs an
    alert must last) is bound only when it is not the default, for the same reason. The chat's
    files a run reads are bound by name and attachment, and only when there are some. So is the
    title, when it has one: it is the title of the owner's push, so a re-save can't rename the
    widget under the card he is about to allow. And its research block, when it has one: what
    the helper searches for and the shape it hands back are his to allow like an address."""
    body: dict[str, Any] = {"sources": [s.as_json() for s in sources], "code": code, "pad": pad}
    if research:
        # Keys sorted at every depth: jsonb hands the block back in its own key order.
        body["research"] = json.loads(json.dumps(dict(research), sort_keys=True))
    if files:
        body["files"] = [[f.name, f.attachment_id] for f in files]
    if alert_template:
        body["alert"] = alert_template
    if alert_hold != watchalerts.DEFAULT_HOLD:
        body["hold"] = alert_hold
    if title:
        body["title"] = title
    if controls:
        # Keys sorted: the row comes back from jsonb in Postgres's own key order, and the
        # card's digest and the answer's must be the same string.
        body["controls"] = [{k: _canon(v) for k, v in sorted(c.items())} for c in controls]
    canon = json.dumps(body, separators=(",", ":"))
    return hashlib.sha256(canon.encode()).hexdigest()


def code_key(code: str, alert_hold: int) -> str:
    return hashlib.sha256(f"{alert_hold}|{code}".encode()).hexdigest()


def _canon(value: Any) -> Any:
    """A number in one spelling, so 30 and 30.0 (as jsonb may hand either back) hash alike."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int | float):
        number = float(value)
        return int(number) if number.is_integer() else number
    if isinstance(value, list):
        return [_canon(v) for v in value]
    return value


def html_key(html: str, width: int, theme: str) -> str:
    """What decides the picture: a run whose HTML, width and theme all match the last drawn
    one's reuses that picture rather than rendering the same pixels again."""
    return hashlib.sha256(f"{width}|{theme}|{html}".encode()).hexdigest()


def _controls(raw: object) -> tuple[Control, ...]:
    return tuple(c for c in raw if isinstance(c, dict)) if isinstance(raw, list) else ()


def _sources(raw: object) -> tuple[Source, ...]:
    if not isinstance(raw, list):
        return ()
    return tuple(
        Source(str(s.get("name", "")), str(s.get("url", ""))) for s in raw if isinstance(s, dict)
    )


@dataclass(frozen=True)
class Widget:
    id: str
    session_id: str
    name: str
    sources: tuple[Source, ...]
    code: str
    pad: bool = False
    width: int = DEFAULT_WIDTH
    theme: str = "dark"
    proposed_sources: tuple[Source, ...] | None = None
    proposed_code: str | None = None
    proposed_at: datetime | None = None
    approved_at: datetime | None = None
    approved_by: str | None = None
    last_run_at: datetime | None = None
    last_ok_at: datetime | None = None
    last_error: str | None = None
    last_result: dict[str, Any] | None = None
    last_image_id: str | None = None
    controls: tuple[Control, ...] = ()
    proposed_controls: tuple[Control, ...] | None = None
    proposed_pad: bool | None = None
    control_values: dict[str, Any] = field(default_factory=dict)
    last_html_sha: str | None = None
    alert_template: str | None = None
    proposed_alert_template: str | None = None
    alert_hold: int = 1
    proposed_alert_hold: int | None = None
    code_by_owner: bool = True
    viewed_at: datetime | None = None
    pending: bool = False
    files: tuple[WidgetFile, ...] = ()
    proposed_files: tuple[WidgetFile, ...] | None = None
    title: str | None = None
    # The library item this widget was added from, if any (`agent/widgetlibrary.py`).
    library_id: str | None = None
    domain_code: str = ""
    # Its standing schedule's stored form (`agent/widgetschedule.py`), the next run, and how
    # many scheduled runs in a row failed.
    schedule: dict[str, Any] | None = None
    next_run_at: datetime | None = None
    schedule_failures: int = 0
    # The code a code-only save replaced, for the card's Undo: `{code, code_sha, at}`.
    previous: dict[str, Any] | None = None
    # The chat image of the newest canvas figure shown for it (§4.3).
    big_view_id: str | None = None
    # Its research helper (`agent/widgetresearch.py`): the approved block's stored form; an open
    # ask's `{"research": block or null}`; the newest result and its facts; the helper's chat.
    research: dict[str, Any] | None = None
    proposed_research: dict[str, Any] | None = None
    research_snapshot: dict[str, Any] | None = None
    research_session_id: str | None = None

    @property
    def shown_title(self) -> str:
        """The name the owner reads: the widget's title, else its slug prettified."""
        return self.title or pretty_name(self.name)

    @property
    def approved(self) -> bool:
        return self.approved_at is not None

    @property
    def waiting(self) -> bool:
        """An ask is open: a new widget not yet allowed, or new sources for an approved one."""
        return self.proposed_at is not None

    @property
    def asked_sources(self) -> tuple[Source, ...]:
        """The addresses the open ask would have it fetch."""
        return self.proposed_sources if self.proposed_sources is not None else self.sources

    @property
    def asked_code(self) -> str:
        """The code that would run with them once allowed."""
        if self.proposed_sources is not None and self.proposed_code is not None:
            return self.proposed_code
        return self.code

    @property
    def asked_controls(self) -> tuple[Control, ...]:
        """The controls the open ask would give it."""
        if self.proposed_sources is not None and self.proposed_controls is not None:
            return self.proposed_controls
        return self.controls

    @property
    def asked_pad(self) -> bool:
        """The pad flag the open ask would give it."""
        if self.proposed_sources is not None and self.proposed_pad is not None:
            return self.proposed_pad
        return self.pad

    @property
    def asked_alert_template(self) -> str | None:
        """The alert words the open ask would give it."""
        if self.proposed_sources is not None:
            return self.proposed_alert_template
        return self.alert_template

    @property
    def asked_alert_hold(self) -> int:
        """The hold the open ask would give it."""
        if self.proposed_sources is not None and self.proposed_alert_hold is not None:
            return self.proposed_alert_hold
        return self.alert_hold

    @property
    def asked_files(self) -> tuple[WidgetFile, ...]:
        """The chat's files the open ask would have each run read."""
        if self.proposed_sources is not None and self.proposed_files is not None:
            return self.proposed_files
        return self.files

    @property
    def asked_research(self) -> dict[str, Any] | None:
        """The research block the open ask would give it."""
        if self.proposed_sources is not None and self.proposed_research is not None:
            return self.proposed_research.get("research")
        return self.research

    @property
    def digest(self) -> str:
        """The open ask's digest (or, with none open, the widget's own)."""
        return ask_digest(
            self.asked_sources,
            self.asked_code,
            self.asked_pad,
            self.asked_controls,
            self.asked_alert_template,
            self.asked_alert_hold,
            self.asked_files,
            self.title,
            self.asked_research,
        )

    @property
    def code_key(self) -> str:
        """What a watch's Allow is bound to of the widget: the code that decides each run's
        alert, and how long an alert must hold."""
        return code_key(self.code, self.alert_hold)

    @property
    def values(self) -> dict[str, Any]:
        """The value each approved input runs with now."""
        return effective_values(self.controls, self.control_values)


def _widget(row: ChatWidget) -> Widget:
    return Widget(
        id=str(row.id),
        session_id=str(row.session_id),
        name=row.name,
        sources=_sources(row.sources),
        code=row.code,
        pad=row.pad,
        width=row.width,
        theme=row.theme,
        proposed_sources=(
            _sources(row.proposed_sources) if row.proposed_sources is not None else None
        ),
        proposed_code=row.proposed_code,
        proposed_at=row.proposed_at,
        approved_at=row.approved_at,
        approved_by=row.approved_by,
        last_run_at=row.last_run_at,
        last_ok_at=row.last_ok_at,
        last_error=row.last_error,
        last_result=row.last_result,
        last_image_id=str(row.last_image_id) if row.last_image_id else None,
        controls=_controls(row.controls),
        proposed_controls=(
            _controls(row.proposed_controls) if row.proposed_controls is not None else None
        ),
        proposed_pad=row.proposed_pad,
        control_values=dict(row.control_values or {}),
        last_html_sha=row.last_html_sha,
        alert_template=row.alert_template,
        proposed_alert_template=row.proposed_alert_template,
        alert_hold=row.alert_hold,
        proposed_alert_hold=row.proposed_alert_hold,
        code_by_owner=row.code_by_owner,
        viewed_at=row.viewed_at,
        pending=row.pending_html is not None,
        files=_files(row.files),
        proposed_files=_files(row.proposed_files) if row.proposed_files is not None else None,
        title=row.title,
        library_id=str(row.library_id) if row.library_id is not None else None,
        domain_code=row.domain_code,
        schedule=dict(row.schedule) if row.schedule is not None else None,
        next_run_at=row.next_run_at,
        schedule_failures=row.schedule_failures or 0,
        previous=dict(row.previous) if row.previous is not None else None,
        big_view_id=str(row.big_view_id) if row.big_view_id is not None else None,
        research=dict(row.research) if row.research is not None else None,
        proposed_research=(
            dict(row.proposed_research) if row.proposed_research is not None else None
        ),
        research_snapshot=(
            dict(row.research_snapshot) if row.research_snapshot is not None else None
        ),
        research_session_id=(
            str(row.research_session_id) if row.research_session_id is not None else None
        ),
    )


def _sha(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def undo_time(widget: Widget) -> str | None:
    """When a code-only save replaced the code, while its Undo still applies."""
    prev = widget.previous or {}
    if not isinstance(prev.get("code"), str) or prev.get("code_sha") != _sha(widget.code):
        return None
    at = prev.get("at")
    return at if isinstance(at, str) else None


def undo_of(
    old: str, new: str, now: datetime, *, hold: int = 1, by_owner: bool = False
) -> dict[str, Any]:
    """What the card's Undo puts back after a code-only save: the old code with the alert hold
    and the authorship it had (they were saved as a pair), bound to the new code's digest so an
    Undo after a later change is refused, and when."""
    return {
        "code": old,
        "alert_hold": hold,
        "by_owner": by_owner,
        "code_sha": _sha(new),
        "at": now.isoformat(),
    }


def library_snapshot(
    snapshot: Mapping[str, Any] | None, source_widget_id: object
) -> dict[str, Any] | None:
    """A library copy's research result as its code reads it: `stopped` once the widget whose
    helper fed it is gone, so the code can say so rather than draw old research as current."""
    if source_widget_id is not None:
        return dict(snapshot) if snapshot is not None else None
    return {**(snapshot or {}), "stopped": True}


# What a copy's snapshot drops: the fill's reasoning and the run's error text are the helper
# chat's to show, not every library copy's.
_COPY_DROPS: Final = ("fill_reasoning", "error")


def copy_snapshot(snapshot: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """A widget's research result as its library copies keep it."""
    if snapshot is None:
        return None
    return {k: v for k, v in snapshot.items() if k not in _COPY_DROPS}


def library_digest(widget: Widget) -> str:
    """What the owner's Save on a library card is bound to: the widget as it runs now (its
    approved sources, code, controls, files, alert words and hold, title and card settings,
    and whether it reads the pad, since the card says the pad is left out). A re-save between
    the card and the tap makes the tap a 409, never a save of a widget he did not see."""
    body = {
        "widget": ask_digest(
            widget.sources,
            widget.code,
            widget.pad,
            widget.controls,
            widget.alert_template,
            widget.alert_hold,
            widget.files,
            widget.title,
            widget.research,
        ),
        "width": widget.width,
        "theme": widget.theme,
    }
    return hashlib.sha256(json.dumps(body, separators=(",", ":")).encode()).hexdigest()


# Set for the one turn a watch's alert wakes Dave (`agent/watchlane.py`): the widget id he may
# rerun. The `widget` tool then refuses every other action and widget, and nothing saves.
watch_wake: contextvars.ContextVar[str | None] = contextvars.ContextVar("watch_wake", default=None)


def may_add_from_library(ctx: ToolContext) -> bool:
    """Whether a library widget goes into the chat approved: the owner's own /chat turn, as for
    a save, but read outside text does not matter. The copy fetches only the addresses the owner
    allowed in its first chat and again with his Save, and runs the code he saved; nothing a page
    says can change either, so asking again only repeats what he already said (owner,
    2026-12-28: "I shouldn't give these approvals if it's in my widget library")."""
    return (
        watch_wake.get() is None
        and owner_turn.get()
        and ctx.depth == 0
        and ctx.helper is None
        and reminder_depth.get() is None
        and not future_task_run.get()
    )


def may_save(ctx: ToolContext) -> bool:
    """Whether this turn saves new sources outright rather than asking: the owner's own /chat
    turn at the root (no helper), not a reminder's, a future task's or a watch's, before it read
    any outside text (that text may be what is asking for the address)."""
    return (
        watch_wake.get() is None
        and owner_turn.get()
        and ctx.depth == 0
        and ctx.helper is None
        and not ctx.read_outside
        and reminder_depth.get() is None
        and not future_task_run.get()
    )


def check_alert_template(raw: object) -> str | None:
    """The widget's alert words, or None for none. They go to the owner's phone as the box's
    own, so they are held to one short line with `{field}` slots and must name no site: a feed
    fills a slot, never the sentence, and no push carries a link."""
    if raw is None:
        return None
    template = " ".join(str(raw).split()) if isinstance(raw, str) else None
    if template is None:
        raise WidgetRefused("alert_template is a string, like {tail} {dist_nm} nm from the pad.")
    if not template:
        return None
    if (problem := watchalerts.template_problem(template)) is not None:
        raise WidgetRefused(problem)
    if url_provenance.names_a_site(template):
        raise WidgetRefused(
            "alert_template must not name a site or address: a push never carries a link."
        )
    return template


def check_hold(raw: object) -> int:
    if raw is None:
        return watchalerts.DEFAULT_HOLD
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise WidgetRefused("alert_hold is a whole number of runs, 1 to 3.")
    if not 1 <= raw <= watchalerts.MAX_HOLD:
        raise WidgetRefused("alert_hold is 1 to 3 runs.")
    return raw


MAX_TITLE_CHARS: Final = 60


def pretty_name(name: str) -> str:
    """ "wheres-the-iss" as "Wheres the iss": what a widget saved without a title shows."""
    # A run of dashes is one space, as the panel's prettyName has it.
    words = re.sub(r"[-_]+", " ", name).strip()
    return words[:1].upper() + words[1:] if words else "Widget"


def _printable(raw: str) -> str:
    """`raw` with what a notification would render invisibly or out of order taken out: control
    characters and line breaks become spaces, and the format characters (bidi overrides,
    zero-width joiners and spaces) go, so a title can't hide words or read backwards."""
    out = []
    for ch in raw:
        kind = unicodedata.category(ch)
        if kind == "Cf":
            continue
        out.append(" " if kind in ("Cc", "Zl", "Zp") else ch)
    return "".join(out)


def check_title(raw: object) -> str | None:
    """A widget's display title: one line, at most 60 characters, naming no site, since it is
    the title of the owner's push. None when not given; a save without one keeps the last."""
    if raw is None:
        return None
    title = " ".join(_printable(str(raw)).split())
    if not title:
        return None
    if len(title) > MAX_TITLE_CHARS:
        raise WidgetRefused(f"title must be at most {MAX_TITLE_CHARS} characters.")
    if url_provenance.names_a_site(title):
        raise WidgetRefused("title must not name a site or address.")
    return title


def free_name(base: str, taken: set[str]) -> str:
    """`base`, or `base-2`, `base-3`... the first a chat doesn't hold, within the name's 40."""
    if base not in taken:
        return base
    for n in range(2, MAX_WIDGETS_PER_CHAT + 3):
        tail = f"-{n}"
        candidate = base[: 40 - len(tail)].rstrip("-") + tail
        if candidate not in taken:
            return candidate
    return f"widget-{uuid.uuid4().hex[:8]}"


def check_name(raw: object) -> str:
    name = str(raw or "").strip().lower()
    if not NAME_RE.fullmatch(name):
        raise WidgetRefused(
            "name must be 1 to 40 lowercase letters, digits and dashes, like airspace-sweep."
        )
    return name


def _host_refusal(url: str) -> str | None:
    """Why `url` can't be a source, from its text alone: https, a public-looking host, no
    credentials, the default port."""
    if len(url) > MAX_URL_CHARS or any(c.isspace() or ord(c) < 32 for c in url):
        return "is not a plain URL"
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return "is not a URL"
    if parts.scheme != "https":
        return "is not https:// (a widget fetches over https only)"
    host = (parts.hostname or "").rstrip(".")
    if not host or parts.username is not None or parts.password is not None:
        return "has no host, or carries a login"
    if port not in (None, 443):
        return "names a port; a widget fetches public sites on the default port"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if "." not in host or host.endswith(_PRIVATE_SUFFIXES):
            return "is not a public host"
        return None
    return None if is_public_ip(ip) else "points at a non-public address"


async def resolve_public(url: str) -> None:
    """The fetcher's own SSRF rule (`guard_public_host`): every address the host resolves to is
    public. Run off the loop, since it resolves. The fetch checks again on every hop."""
    await asyncio.to_thread(guard_public_host, url)


HostCheck = Callable[[str], Awaitable[None]]


async def check_sources(
    raw: object,
    ctx: ToolContext,
    *,
    controls: Sequence[Control] = (),
    host_check: HostCheck = resolve_public,
) -> tuple[Source, ...]:
    """The sources as given, or WidgetRefused naming the first one that can't be a source:
    https on a public host, an address this conversation produced (`url_provenance`, the
    rule `web_fetch` applies to a URL the model wrote), and any `{slot}` in it one of the
    declared number or choice `controls`."""
    if raw is None:
        raw = []
    if not isinstance(raw, list):
        raise WidgetRefused('sources must be a list of {"name": ..., "url": ...}.')
    if len(raw) > MAX_SOURCES:
        raise WidgetRefused(f"a widget fetches at most {MAX_SOURCES} sources.")
    out: list[Source] = []
    for item in raw:
        if not isinstance(item, dict):
            raise WidgetRefused('each source is {"name": "aircraft.json", "url": "https://..."}.')
        name = str(item.get("name") or "").strip()
        url = str(item.get("url") or "").strip()
        if not SOURCE_NAME_RE.fullmatch(name) or name in (META_FILE, CONTROLS_FILE):
            raise WidgetRefused(
                f"source name {name!r} must be a short file name like aircraft.json (letters,"
                f" digits, - and _, one extension), and not {META_FILE} or {CONTROLS_FILE}."
            )
        if any(s.name == name for s in out):
            raise WidgetRefused(f"two sources are named {name!r}.")
        try:
            check_slots(url, controls)
        except ControlError as exc:
            raise WidgetRefused(f"source {name}: {url!r} {exc}") from exc
        if (why := _host_refusal(url)) is not None:
            raise WidgetRefused(f"source {name}: {url!r} {why}.")
        if url_provenance.refusal(url, ctx.seen_sites) is not None:
            raise WidgetRefused(
                f"source {name}: {url} didn't come from the owner, a search or a fetched page,"
                " so it can't be saved. Find the address first."
            )
        try:
            await host_check(url)
        except WebFetchError as exc:
            raise WidgetRefused(f"source {name}: {exc}.") from exc
        out.append(Source(name, url))
    return tuple(out)


@dataclass(frozen=True)
class Saved:
    widget: Widget
    # "saved": runs as saved. "asked": the new sources wait for the owner (an approved widget
    # keeps running its old ones meanwhile).
    outcome: str
    # The approved sources before this save, for the card's "+" on an added address.
    before: tuple[Source, ...] = ()
    # A title this save named but did not set: on an approved widget only the owner's own clean
    # turn renames it, and the tool says so rather than letting the turn think it took.
    title_kept: bool = False


def _same_files(a: Sequence[WidgetFile], b: Sequence[WidgetFile]) -> bool:
    """Whether two file lists read the same files under the same names (a filename shown on the
    card is no part of what a run reads)."""
    return [(f.name, f.attachment_id) for f in a] == [(f.name, f.attachment_id) for f in b]


def _clear_ask(row: ChatWidget) -> None:
    row.proposed_sources = row.proposed_code = row.proposed_at = None
    row.proposed_controls = row.proposed_pad = row.proposed_alert_template = None
    row.proposed_alert_hold = None
    row.proposed_files = None
    row.proposed_research = None


async def _stop_copies(session: AsyncSession, row: ChatWidget) -> None:
    """Mark the library copies of `row` whose block it no longer has as stopped: nothing feeds
    them now, and their label would otherwise read as live research. A copy whose block it has
    again is fed, and unmarked, by the next run."""
    current = row.research
    match = (
        WidgetLibraryItem.research.is_distinct_from(cast(dict(current), JSONB()))
        if current is not None
        else WidgetLibraryItem.research.is_not(None)
    )
    await session.execute(
        update(WidgetLibraryItem)
        .where(
            WidgetLibraryItem.source_widget_id == row.id,
            WidgetLibraryItem.research.is_not(None),
            match,
        )
        .values(
            research_snapshot=func.coalesce(
                WidgetLibraryItem.research_snapshot, cast({}, JSONB())
            ).op("||")(cast({"stopped": True}, JSONB()))
        )
    )


def _set_research(row: ChatWidget, research: dict[str, Any] | None) -> None:
    """A new block drops the old one's result: its rows, keyed by the old fields, would read as
    current under the new name until the helper runs again."""
    if (row.research or None) != research:
        row.research_snapshot = None
    row.research = research


def change_of(widget: Widget) -> str:
    """What an open ask was about, in the approval card's words (`widgettools.approval_view`)."""
    if not widget.approved:
        return "new"
    if widget.asked_sources != widget.sources:
        return "sources"
    if widget.asked_controls != widget.controls:
        return "controls"
    if not _same_files(widget.asked_files, widget.files):
        return "files"
    if widget.asked_pad != widget.pad:
        return "pad"
    if widget.asked_alert_template != widget.alert_template:
        return "alert"
    # The code before the helper: its card must say the code decides when a watch pushes, and
    # the card names a helper change on its own line whatever the headline (`research_change`).
    if widget.asked_code != widget.code:
        return "code"
    if widget.asked_research != widget.research:
        return "research"
    if widget.asked_alert_hold != widget.alert_hold:
        return "hold"
    return "controls"


def _note_answer(
    session: AsyncSession, row: ChatWidget, answer: str, change: str, now: datetime
) -> None:
    """The owner's tap on an ask card, kept for Dave's next turn (`WidgetRepo.take_answers`),
    in the same transaction as the answer itself."""
    session.add(
        ChatWidgetAnswer(
            id=uuid.uuid4(),
            session_id=row.session_id,
            domain_code=row.domain_code,
            widget_name=row.name,
            answer=answer,
            change=change,
            answered_at=now,
        )
    )


@dataclass(frozen=True)
class Answered:
    """An ask card the owner answered that Dave has not been told about yet."""

    name: str
    answer: str  # allowed | declined | kept
    change: str
    at: datetime


# The firewalled domains a widget's stamp prefers, most sensitive first.
_STAMP_ORDER = ("health", "finance", "location")


def widget_domain(domain_scopes: Sequence[str]) -> str:
    """The domain a chat's widgets, and the library items saved from them, are stamped with.
    `artifact_domain` stamps a chat of several scopes `general`, which was harmless while only
    jerv (no scopes) held `widget`; a Brain chat holds several, and a `general` stamp let a
    Research chat, which has the web, find its widget in the library and copy out the pad
    files and picture behind it. So a chat holding a firewalled domain stamps the most
    sensitive one it holds, and only a chat that holds it finds the item again."""
    for domain in _STAMP_ORDER:
        if domain in domain_scopes:
            return domain
    return artifact_domain(domain_scopes)


class WidgetRepo:
    """A chat's widgets, read and written on the chat's own RLS-narrowed session."""

    def __init__(self, maker: async_sessionmaker[AsyncSession], sessions: AgentSessionRepo):
        self._maker = maker
        self._sessions = sessions

    async def chat(self, ctx: SessionContext, session_id: str) -> tuple[SessionContext, str] | None:
        """(narrowed context, stamped domain) for this chat, or None when `ctx` can't see it."""
        info = await self._sessions.get(ctx, session_id)
        if info is None:
            return None
        narrowed = read_context(ctx.principal_id, artifact_scopes(info.domain_scopes))
        return narrowed, widget_domain(info.domain_scopes)

    async def list(self, ctx: SessionContext, session_id: str) -> list[Widget]:
        async with scoped_session(self._maker, ctx) as session:
            rows = await session.scalars(
                select(ChatWidget)
                .where(ChatWidget.session_id == uuid.UUID(session_id))
                .order_by(ChatWidget.created_at, ChatWidget.name)
            )
            return [_widget(r) for r in rows]

    async def listed(
        self, ctx: SessionContext, *, limit: int = 50
    ) -> list[tuple[Widget, str, str]]:
        """Every widget `ctx` can see, across chats, newest run first, each with its chat's
        title and its firewall domain: the debug view's, read under the owner's whole context."""
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    select(ChatWidget, AgentSession.title)
                    .join(AgentSession, AgentSession.id == ChatWidget.session_id)
                    .order_by(ChatWidget.last_run_at.desc().nulls_last(), ChatWidget.created_at)
                    .limit(limit)
                )
            ).all()
            return [(_widget(r), title or "", r.domain_code) for r, title in rows]

    async def standing(self, ctx: SessionContext) -> list[tuple[Widget, str, str]]:
        """Every widget `ctx` can see with a schedule or a research helper, across chats, by chat
        and then by name, each with its chat's title and agent: the Tasks page's *Widgets* view.
        A helper only asked for (on a widget never allowed) is listed too, since it counts."""
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    select(ChatWidget, AgentSession.title, AgentSession.agent)
                    .join(AgentSession, AgentSession.id == ChatWidget.session_id)
                    .where(
                        ChatWidget.schedule.is_not(None)
                        | ChatWidget.research.is_not(None)
                        # An open ask adding a helper counts toward the 8, so it is listed too.
                        | (func.jsonb_typeof(ChatWidget.proposed_research["research"]) == "object")
                    )
                    .order_by(AgentSession.created_at, ChatWidget.session_id, ChatWidget.name)
                    .limit(MAX_STANDING)
                )
            ).all()
            return [(_widget(r), title or "", agent or "") for r, title, agent in rows]

    async def get(self, ctx: SessionContext, session_id: str, widget_id: str) -> Widget | None:
        async with scoped_session(self._maker, ctx) as session:
            row = await self._row(session, session_id, widget_id=widget_id)
            return _widget(row) if row is not None else None

    async def named(self, ctx: SessionContext, session_id: str, name: str) -> Widget | None:
        async with scoped_session(self._maker, ctx) as session:
            row = await self._row(session, session_id, name=name)
            return _widget(row) if row is not None else None

    @staticmethod
    async def _row(
        session: AsyncSession,
        session_id: str,
        *,
        widget_id: str | None = None,
        name: str | None = None,
        lock: bool = False,
    ) -> ChatWidget | None:
        query = select(ChatWidget).where(ChatWidget.session_id == uuid.UUID(session_id))
        if widget_id is not None:
            query = query.where(ChatWidget.id == uuid.UUID(widget_id))
        if name is not None:
            query = query.where(ChatWidget.name == name)
        if lock:
            query = query.with_for_update()
        return (await session.scalars(query)).first()

    @staticmethod
    async def _watched(session: AsyncSession, widget_id: uuid.UUID, now: datetime) -> bool:
        """Whether a watch on the widget is open, asked for or running: one still asked for
        counts, since the owner's Allow on it would start running the code as it stands then."""
        found = await session.scalar(
            select(ChatReminder.id)
            .where(
                ChatReminder.widget_id == widget_id,
                ChatReminder.kind == "watch",
                ChatReminder.fired_at.is_(None),
                ChatReminder.canceled_at.is_(None),
                ChatReminder.expires_at > now,
            )
            .limit(1)
        )
        return found is not None

    async def save(
        self,
        ctx: SessionContext,
        session_id: str,
        *,
        domain_code: str,
        name: str,
        sources: tuple[Source, ...],
        code: str,
        pad: bool,
        width: int,
        theme: str,
        outright: bool,
        now: datetime,
        controls: tuple[Control, ...] = (),
        alert_template: str | None = None,
        alert_hold: int = 1,
        files: tuple[WidgetFile, ...] = (),
        title: str | None = None,
        research: dict[str, Any] | None = None,
    ) -> Saved:
        """Create or re-save the chat's widget `name`. New sources save outright only when
        `outright`; otherwise they become the open ask. The per-chat cap is counted under the
        chat's lock, so two saves can't both take the last place. A `title` (None keeps the one
        it has) is the title of the owner's push, so on an approved widget only the owner's own
        clean turn changes it; a new widget's shows on the card he allows it from."""
        listed = [s.as_json() for s in sources]
        declared = list(controls)
        kept_files = [f.as_json() for f in files]
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": f"chat-widgets:{session_id}"},
            )
            row = await self._row(session, session_id, name=name, lock=True)
            if row is None:
                count = await session.scalar(
                    select(func.count())
                    .select_from(ChatWidget)
                    .where(ChatWidget.session_id == uuid.UUID(session_id))
                )
                if int(count or 0) >= MAX_WIDGETS_PER_CHAT:
                    raise WidgetRefused(
                        f"this chat already holds {MAX_WIDGETS_PER_CHAT} widgets; delete one"
                        " first (widget list shows them)."
                    )
                row = ChatWidget(
                    id=uuid.uuid4(),
                    session_id=uuid.UUID(session_id),
                    domain_code=domain_code,
                    name=name,
                    title=title,
                    sources=listed,
                    controls=declared,
                    control_values={},
                    files=kept_files,
                    code=code,
                    pad=pad,
                    width=width,
                    theme=theme,
                    alert_template=alert_template,
                    alert_hold=alert_hold,
                    research=research,
                    code_by_owner=outright,
                    approved_at=now if outright else None,
                    approved_by="owner_turn" if outright else None,
                    proposed_at=None if outright else now,
                    created_at=now,
                    updated_at=now,
                )
                session.add(row)
                try:
                    await session.flush()
                except IntegrityError as exc:
                    raise WidgetRefused(
                        f"a widget named {name} was saved in this chat at the same moment;"
                        " save again to change it."
                    ) from exc
                return Saved(_widget(row), "saved" if outright else "asked")
            before = _sources(row.sources) if row.approved_at is not None else ()
            same = (
                _controls(row.controls) == controls
                and row.pad == pad
                and row.alert_template == alert_template
                and _same_files(_files(row.files), files)
                and (row.research or None) == research
            )
            row.width, row.theme, row.updated_at = width, theme, now
            title_kept = False
            if title is not None and (outright or row.approved_at is None):
                row.title = title
            elif title is not None and title != row.title:
                title_kept = True
            # A watched widget's code and hold decide when the owner's phone is pushed and Dave
            # woken, so only his own clean turn changes them without asking: a page an unattended
            # turn read could otherwise turn every run into a wake.
            guarded = (
                row.approved_at is not None
                and not outright
                and (row.code != code or row.alert_hold != alert_hold)
                and await self._watched(session, row.id, now)
            )
            if row.approved_at is not None and tuple(before) == sources and same and not guarded:
                # Only the code changed: what leaves the box is what the owner already allowed.
                # An open ask stays open as its card showed it; only the owner's answer ends it.
                if row.code != code:
                    # A watch card says so when a turn not the owner's last set the code.
                    row.code_by_owner = outright
                    # The card's Undo puts this back, while the new code is still the one run.
                    row.previous = undo_of(
                        row.code, code, now, hold=row.alert_hold, by_owner=row.code_by_owner
                    )
                row.code, row.alert_hold = code, alert_hold
                outcome = "saved"
            elif row.approved_at is not None and outright:
                # The owner's own clean turn sets new sources: his word now supersedes an ask
                # still open about other ones.
                row.approved_at, row.approved_by = now, "owner_turn"
                # New sources: the old code may not fit them, so there is no Undo to it.
                row.previous = None
                row.sources, row.code, row.controls, row.pad = listed, code, declared, pad
                row.files = kept_files
                row.code_by_owner = True
                row.alert_template, row.alert_hold = alert_template, alert_hold
                _set_research(row, research)
                await _stop_copies(session, row)
                _clear_ask(row)
                outcome = "saved"
            elif row.approved_at is not None:
                # The pad flag waits with the rest: a run with the pad reads the chat's files,
                # so turning it on is the owner's to allow, like a new address.
                # So do the alert words: they reach the owner's phone, so he allows them too.
                # And the chat's files: a run reads them, so naming them is his to allow.
                row.proposed_sources, row.proposed_code, row.proposed_at = listed, code, now
                row.proposed_controls, row.proposed_pad = declared, pad
                row.proposed_alert_template, row.proposed_alert_hold = alert_template, alert_hold
                row.proposed_files = kept_files
                # Wrapped, so "no research" is a value the ask can carry, not "unchanged".
                row.proposed_research = {"research": research}
                outcome = "asked"
            else:
                row.previous = None
                row.sources, row.code, row.controls, row.pad = listed, code, declared, pad
                row.files = kept_files
                row.code_by_owner = outright
                row.alert_template, row.alert_hold = alert_template, alert_hold
                _set_research(row, research)
                await _stop_copies(session, row)
                row.proposed_research = None
                row.proposed_sources = row.proposed_code = row.proposed_controls = None
                row.proposed_pad = row.proposed_alert_template = row.proposed_alert_hold = None
                row.proposed_files = None
                if outright:
                    row.approved_at, row.approved_by, row.proposed_at = now, "owner_turn", None
                    outcome = "saved"
                else:
                    row.proposed_at = now
                    outcome = "asked"
            await session.flush()
            return Saved(_widget(row), outcome, before, title_kept)

    async def add_copy(
        self,
        ctx: SessionContext,
        session_id: str,
        *,
        domain_code: str,
        base_name: str,
        title: str | None,
        sources: tuple[Source, ...],
        code: str,
        controls: tuple[Control, ...],
        width: int,
        theme: str,
        alert_template: str | None,
        alert_hold: int,
        library_id: str,
        approved_by: str | None,
        code_by_owner: bool,
        now: datetime,
        pad: bool = False,
    ) -> Widget:
        """A new widget copied from the library, never over one the chat holds: the name gets
        a number when it is taken. `approved_by` is "owner_turn" when the owner's own clean turn
        asked Dave to add it; None leaves it an ask for his card, as any other new widget from
        a turn that may not save outright. Counted against the chat's cap under the chat's lock."""
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": f"chat-widgets:{session_id}"},
            )
            taken = set(
                await session.scalars(
                    select(ChatWidget.name).where(ChatWidget.session_id == uuid.UUID(session_id))
                )
            )
            if len(taken) >= MAX_WIDGETS_PER_CHAT:
                raise WidgetRefused(
                    f"this chat already holds {MAX_WIDGETS_PER_CHAT} widgets; delete one first."
                )
            name = free_name(base_name, taken)
            row = ChatWidget(
                id=uuid.uuid4(),
                session_id=uuid.UUID(session_id),
                domain_code=domain_code,
                name=name,
                title=title,
                sources=[s.as_json() for s in sources],
                controls=list(controls),
                control_values={},
                files=[],
                code=code,
                pad=pad,
                width=width,
                theme=theme,
                alert_template=alert_template,
                alert_hold=alert_hold,
                code_by_owner=code_by_owner,
                approved_at=now if approved_by is not None else None,
                approved_by=approved_by,
                proposed_at=None if approved_by is not None else now,
                library_id=uuid.UUID(library_id),
                created_at=now,
                updated_at=now,
            )
            session.add(row)
            await session.flush()
            return _widget(row)

    async def fill_copy(
        self,
        ctx: SessionContext,
        session_id: str,
        widget_id: str,
        *,
        files: tuple[WidgetFile, ...],
        last_image_id: str | None,
    ) -> Widget:
        """A library copy's files and picture, copied into its chat once the copy was written.
        Before any ask card is shown, so the card's digest covers the files."""
        async with scoped_session(self._maker, ctx) as session:
            row = await self._row(session, session_id, widget_id=widget_id, lock=True)
            if row is None:
                raise WidgetRefused("the widget went while it was being added.")
            row.files = [f.as_json() for f in files]
            if last_image_id is not None:
                row.last_image_id = uuid.UUID(last_image_id)
            await session.flush()
            return _widget(row)

    async def approve(
        self, ctx: SessionContext, session_id: str, widget_id: str, *, digest: str, now: datetime
    ) -> Widget | None:
        """The card's Allow: the waiting sources (and the code saved with them) become the ones
        it runs. None when nothing waits; StaleProposal when what waits is not what the card
        showed."""
        async with scoped_session(self._maker, ctx) as session:
            row = await self._row(session, session_id, widget_id=widget_id, lock=True)
            if row is None or row.proposed_at is None:
                return None
            if _widget(row).digest != digest:
                raise StaleProposal(
                    "These addresses changed since this card. Answer the newer one."
                )
            change = change_of(_widget(row))
            if row.proposed_sources is not None:
                row.previous = None
                row.sources, row.code = row.proposed_sources, row.proposed_code or row.code
                row.code_by_owner = True
                if row.proposed_controls is not None:
                    row.controls = row.proposed_controls
                if row.proposed_pad is not None:
                    row.pad = row.proposed_pad
                row.alert_template = row.proposed_alert_template
                if row.proposed_alert_hold is not None:
                    row.alert_hold = row.proposed_alert_hold
                if row.proposed_files is not None:
                    row.files = row.proposed_files
                if row.proposed_research is not None:
                    _set_research(row, row.proposed_research.get("research"))
                    await _stop_copies(session, row)
            _clear_ask(row)
            row.approved_at, row.approved_by, row.updated_at = now, "owner_card", now
            _note_answer(session, row, "allowed", change, now)
            await session.flush()
            return _widget(row)

    async def undo(
        self, ctx: SessionContext, session_id: str, widget_id: str, *, now: datetime
    ) -> Widget | None:
        """The card's Undo: the code a code-only save replaced, back in one tap. None when the
        widget is gone; WidgetRefused when there is nothing to undo, or the code changed again
        since (an Undo never lands on a change the owner didn't see it for)."""
        async with scoped_session(self._maker, ctx) as session:
            row = await self._row(session, session_id, widget_id=widget_id, lock=True)
            if row is None:
                return None
            prev = row.previous or {}
            old = prev.get("code")
            if not isinstance(old, str) or prev.get("code_sha") != _sha(row.code):
                row.previous = None
                await session.flush()
                raise WidgetRefused("There's nothing to undo: the code changed again since.")
            if await self._watched(session, row.id, now):
                # A watch's code decides when the owner's phone is pushed, and this code may
                # never have run under the watch: changing it there goes through Dave and the card.
                raise WidgetRefused(
                    "It's being watched, so Undo can't change its code; ask Dave to put it back."
                )
            row.code, row.previous, row.updated_at = old, None, now
            hold = prev.get("alert_hold")
            if isinstance(hold, int) and 1 <= hold <= 3:
                row.alert_hold = hold
            row.code_by_owner = prev.get("by_owner") is True
            await session.flush()
            return _widget(row)

    async def decline(
        self, ctx: SessionContext, session_id: str, widget_id: str, *, digest: str
    ) -> str | None:
        """The card's Don't: a new widget is removed ("declined"); an approved one drops the
        waiting sources and keeps its own ("kept"). None when nothing waits."""
        async with scoped_session(self._maker, ctx) as session:
            row = await self._row(session, session_id, widget_id=widget_id, lock=True)
            if row is None or row.proposed_at is None:
                return None
            if _widget(row).digest != digest:
                raise StaleProposal(
                    "These addresses changed since this card. Answer the newer one."
                )
            change = change_of(_widget(row))
            # Kept past the row: Dave's next turn learns a new widget was turned down even
            # though the widget itself is gone.
            now = utcnow()
            if row.approved_at is None:
                _note_answer(session, row, "declined", change, now)
                await session.delete(row)
                return "declined"
            _clear_ask(row)
            _note_answer(session, row, "kept", change, now)
            return "kept"

    async def take_answers(self, ctx: SessionContext, session_id: str) -> list[Answered]:
        """The ask cards the owner answered since Dave was last told, marked told in the same
        statement, so two turns starting at once can't both tell him. Best-effort: an answer is
        marked when it is taken, not when the turn that carries it is recorded, so a turn that
        fails after this read loses the line (the card itself still shows the answer)."""
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    update(ChatWidgetAnswer)
                    .where(
                        ChatWidgetAnswer.session_id == uuid.UUID(session_id),
                        ChatWidgetAnswer.told_at.is_(None),
                    )
                    .values(told_at=func.now())
                    .returning(
                        ChatWidgetAnswer.widget_name,
                        ChatWidgetAnswer.answer,
                        ChatWidgetAnswer.change,
                        ChatWidgetAnswer.answered_at,
                    )
                )
            ).all()
        return sorted(
            (Answered(name, answer, change, at) for name, answer, change, at in rows),
            key=lambda a: a.at,
        )

    async def locate(self, ctx: SessionContext, widget_id: str) -> str | None:
        """The chat a widget belongs to, as far as `ctx` can see it: the card's routes know
        only the widget, and narrow to its chat before they touch it."""
        async with scoped_session(self._maker, ctx) as session:
            found = await session.scalar(
                select(ChatWidget.session_id).where(ChatWidget.id == uuid.UUID(widget_id))
            )
            return str(found) if found is not None else None

    async def set_values(
        self, ctx: SessionContext, session_id: str, widget_id: str, raw: object, *, now: datetime
    ) -> Widget | None:
        """The owner's tap on a control: each value checked against the approved controls under
        the row's lock, then laid over the stored ones. Only the owner's route calls this; no
        tool does, so no turn writes a value. None when there is no such widget."""
        async with scoped_session(self._maker, ctx) as session:
            row = await self._row(session, session_id, widget_id=widget_id, lock=True)
            if row is None:
                return None
            controls = _controls(row.controls)
            try:
                values = checked_values(controls, raw)
            except ControlError as exc:
                raise WidgetRefused(str(exc)) from exc
            # Only values the owner set are kept, never a default: a later save that moves a
            # default moves it for every input the owner never touched.
            kept = {k: v for k, v in (row.control_values or {}).items() if k in inputs_of(controls)}
            row.control_values = kept | values
            row.updated_at = now
            await session.flush()
            return _widget(row)

    async def rename(
        self, ctx: SessionContext, session_id: str, name: str, title: str, *, now: datetime
    ) -> Widget | None:
        """Set the widget's title. The caller has checked the turn may (`may_save`): it is the
        title of the owner's push."""
        async with scoped_session(self._maker, ctx) as session:
            row = await self._row(session, session_id, name=name, lock=True)
            if row is None:
                return None
            row.title, row.updated_at = title, now
            await session.flush()
            return _widget(row)

    async def set_schedule(
        self,
        ctx: SessionContext,
        session_id: str,
        widget_id: str,
        schedule: Schedule | None,
        *,
        now: datetime,
    ) -> Widget | None:
        """Set or clear the widget's standing schedule, and its next run from `now`. The caller
        has checked the turn may (`may_save`) or it is the owner's own route. Only an approved
        widget is scheduled: its runs fetch the approved sources."""
        async with scoped_session(self._maker, ctx) as session:
            row = await self._row(session, session_id, widget_id=widget_id, lock=True)
            if row is None:
                return None
            if schedule is not None and row.approved_at is None:
                raise WidgetRefused(
                    f"{row.name} waits for the owner's OK on its card; it can be scheduled once"
                    " it runs."
                )
            row.schedule = schedule.stored() if schedule is not None else None
            row.next_run_at = schedule.next_after(now) if schedule is not None else None
            row.schedule_failures = 0
            row.updated_at = now
            await session.flush()
            return _widget(row)

    async def drop_research(
        self, ctx: SessionContext, session_id: str, widget_id: str, *, now: datetime
    ) -> Widget | None:
        """The owner's Remove helper: the block, its last result and any ask about a block go
        at once (his own route, so nothing is asked), and the helper's chat with them."""
        async with scoped_session(self._maker, ctx) as session:
            row = await self._row(session, session_id, widget_id=widget_id, lock=True)
            if row is None:
                return None
            helper = row.research_session_id
            row.research = row.research_snapshot = None
            row.research_session_id = None
            await _stop_copies(session, row)
            if row.proposed_research is not None:
                # An open ask keeps its other changes and asks them without a block; one that
                # was only about the block has nothing left to ask.
                row.proposed_research = {"research": None}
                if row.approved_at is not None and change_of(_widget(row)) == "controls":
                    asked = _widget(row)
                    if asked.asked_controls == asked.controls:
                        _clear_ask(row)
            row.updated_at = now
            await session.flush()
            dropped = _widget(row)
        if helper is not None:
            await self._drop_helper(ctx, str(helper))
        return dropped

    async def claim_scheduled(
        self, ctx: SessionContext, *, now: datetime, limit: int, skip: frozenset[str] = frozenset()
    ) -> list[tuple[Widget, datetime]]:
        """Claim up to `limit` widgets whose scheduled run is due, each with the time it was due
        for, and move each one's next run on in the same transaction, so an overlapping tick
        claims none of them again. A schedule that no longer reads is cleared."""
        if limit <= 0:
            return []
        conditions = [ChatWidget.next_run_at <= now, ChatWidget.approved_at.is_not(None)]
        if skip:
            conditions.append(ChatWidget.id.not_in([uuid.UUID(w) for w in skip]))
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.scalars(
                    select(ChatWidget)
                    .where(*conditions)
                    .order_by(ChatWidget.next_run_at)
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                )
            ).all()
            claimed: list[tuple[Widget, datetime]] = []
            for row in rows:
                spec = widgetschedule.stored(row.schedule)
                # The latest slot already passed, not the oldest: with 7:00 and 9:00 and the box
                # down until 9:30, 9:00 runs (30 min late) rather than 7:00 being skipped as late
                # and 9:00 lost with it.
                due = row.next_run_at
                while spec is not None and due is not None:
                    after = spec.next_after(due)
                    if after is None or after > now:
                        break
                    due = after
                # From now, not from the due time: a box down for a day runs the next one, never
                # each missed one in turn.
                row.next_run_at = spec.next_after(now) if spec is not None else None
                if spec is None:
                    row.schedule = None
                elif due is not None:
                    claimed.append((_widget(row), due))
            await session.flush()
            return claimed

    async def record_scheduled(self, ctx: SessionContext, widget_id: str, *, ok: bool) -> int:
        """A scheduled run's outcome: the failing streak reset or grown; the new streak."""
        streak = 0 if ok else ChatWidget.schedule_failures + 1
        async with scoped_session(self._maker, ctx) as session:
            got = await session.scalar(
                update(ChatWidget)
                .where(ChatWidget.id == uuid.UUID(widget_id))
                .values(schedule_failures=func.least(streak, 32000))
                .returning(ChatWidget.schedule_failures)
            )
            return int(got or 0)

    async def helpers(self, ctx: SessionContext, *, besides: str | None = None) -> int:
        """How many widgets `ctx` can see have a research block, approved or asked for, other
        than `besides` (the one being saved): the box's limit is counted on this."""
        query = (
            select(func.count())
            .select_from(ChatWidget)
            .where(
                ChatWidget.research.is_not(None)
                # An ask carries `{"research": null}` when it sets no block: not a helper.
                | (func.jsonb_typeof(ChatWidget.proposed_research["research"]) == "object")
            )
        )
        if besides is not None:
            query = query.where(ChatWidget.id != uuid.UUID(besides))
        async with scoped_session(self._maker, ctx) as session:
            return int(await session.scalar(query) or 0)

    async def record_research(
        self,
        ctx: SessionContext,
        widget_id: str,
        snapshot: dict[str, Any],
        *,
        helper_session_id: str | None = None,
        block: Mapping[str, Any] | None = None,
    ) -> bool:
        """A research run's result, or its failure with the last good result kept, in one
        UPDATE, so a crash between the run and the write keeps the old snapshot whole. With
        `block`, only while the widget still has that block: a run that outlived a change keeps
        nothing. Whether a row took it."""
        values: dict[str, Any] = {"research_snapshot": snapshot}
        if helper_session_id is not None:
            values["research_session_id"] = uuid.UUID(helper_session_id)
        stmt = update(ChatWidget).where(ChatWidget.id == uuid.UUID(widget_id))
        if block is not None:
            stmt = stmt.where(ChatWidget.research == cast(dict(block), JSONB()))
        async with scoped_session(self._maker, ctx) as session:
            done = await session.execute(stmt.values(**values).returning(ChatWidget.id))
            if done.first() is None:
                return False
            # Its library copies read the same result, while they carry the block it came from:
            # a copy saved before a change keeps its last result rather than one of another
            # shape. Under the chat's own context, so RLS keeps the copies to its domain.
            await session.execute(
                update(WidgetLibraryItem)
                .where(
                    WidgetLibraryItem.source_widget_id == uuid.UUID(widget_id),
                    WidgetLibraryItem.research
                    == select(ChatWidget.research)
                    .where(ChatWidget.id == uuid.UUID(widget_id))
                    .scalar_subquery(),
                )
                .values(research_snapshot=copy_snapshot(snapshot))
            )
            return True

    async def library_research(
        self, ctx: SessionContext, library_id: str
    ) -> tuple[dict[str, Any], dict[str, Any] | None] | None:
        """The research a library item carries, for a widget added from it: its block and its
        newest result, marked `stopped` once the widget it came from is gone. None when it has
        none, or `ctx` can't see it."""
        async with scoped_session(self._maker, ctx) as session:
            row = (
                await session.execute(
                    select(
                        WidgetLibraryItem.research,
                        WidgetLibraryItem.research_snapshot,
                        WidgetLibraryItem.source_widget_id,
                    ).where(WidgetLibraryItem.id == uuid.UUID(library_id))
                )
            ).first()
        if row is None or row.research is None:
            return None
        return dict(row.research), library_snapshot(row.research_snapshot, row.source_widget_id)

    async def delete(self, ctx: SessionContext, session_id: str, name: str) -> bool:
        async with scoped_session(self._maker, ctx) as session:
            row = (
                await session.execute(
                    delete(ChatWidget)
                    .where(ChatWidget.session_id == uuid.UUID(session_id), ChatWidget.name == name)
                    .returning(ChatWidget.id, ChatWidget.research_session_id)
                )
            ).first()
        if row is not None and row.research_session_id is not None:
            # The helper's chat goes with its widget: its runs were that widget's alone.
            await self._drop_helper(ctx, str(row.research_session_id))
        return row is not None

    async def _drop_helper(self, ctx: SessionContext, session_id: str) -> None:
        info = await self._sessions.get(ctx, session_id)
        if info is not None and info.agent == "research":
            await self._sessions.delete(ctx, session_id)

    async def record_run(
        self,
        ctx: SessionContext,
        widget_id: str,
        *,
        now: datetime,
        error: str | None,
        result: dict[str, Any] | None = None,
        image_id: str | None = None,
        html_sha: str | None = None,
        pending_html: str | None = None,
    ) -> None:
        """The newest run on the row: a failure keeps the last good result and picture. A run
        that drew (or reused) a picture clears any left undrawn; one that skipped its render
        (a watch run nobody was looking at) leaves its HTML in `pending_html` for the next
        view; one with no HTML at all clears it."""
        values: dict[str, Any] = {"last_run_at": now, "last_error": error}
        if error is None:
            values |= {"last_ok_at": now, "last_result": result}
            if image_id is not None:
                values["last_image_id"] = uuid.UUID(image_id)
                values["last_html_sha"] = html_sha
                values["pending_html"] = None
            else:
                # A run with no HTML leaves nothing to draw: an older run's undrawn HTML would
                # otherwise be drawn on the next view as if it were current.
                values["pending_html"] = pending_html
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                update(ChatWidget).where(ChatWidget.id == uuid.UUID(widget_id)).values(**values)
            )

    async def record_render(
        self, ctx: SessionContext, widget_id: str, *, image_id: str, html_sha: str, html: str
    ) -> None:
        """A picture left undrawn is drawn now: it becomes the card's, unless a newer run left
        other HTML meanwhile (that one waits for the next view)."""
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                update(ChatWidget)
                .where(ChatWidget.id == uuid.UUID(widget_id), ChatWidget.pending_html == html)
                .values(
                    last_image_id=uuid.UUID(image_id), last_html_sha=html_sha, pending_html=None
                )
            )

    async def set_big_view(
        self, ctx: SessionContext, session_id: str, name: str, image_id: str
    ) -> bool:
        """A canvas figure shown for the widget `name` becomes its card's big view. False when
        the chat has no such widget."""
        async with scoped_session(self._maker, ctx) as session:
            row = (
                await session.execute(
                    update(ChatWidget)
                    .where(ChatWidget.session_id == uuid.UUID(session_id), ChatWidget.name == name)
                    .values(big_view_id=uuid.UUID(image_id))
                    .returning(ChatWidget.id)
                )
            ).first()
        return row is not None

    async def mark_viewed(self, ctx: SessionContext, widget_id: str, *, now: datetime) -> None:
        """The card was on the owner's screen: a watch run in the next while draws its picture."""
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                update(ChatWidget)
                .where(ChatWidget.id == uuid.UUID(widget_id))
                .values(viewed_at=now)
            )

    async def pending_html(self, ctx: SessionContext, widget_id: str) -> str | None:
        async with scoped_session(self._maker, ctx) as session:
            return await session.scalar(
                select(ChatWidget.pending_html).where(ChatWidget.id == uuid.UUID(widget_id))
            )


# --- the run ---------------------------------------------------------------------------------


class Fetches(Protocol):
    """The slice of `WebFetcher` a run uses: its direct, SSRF-guarded download path."""

    async def fetch_file(self, url: str, *, max_bytes: int, page_bytes: int) -> FetchedFile: ...


def _textual(content_type: str) -> bool:
    ct = content_type.lower()
    return not ct or ct.startswith("text/") or any(k in ct for k in ("json", "xml", "csv"))


def image_type(body: bytes) -> str | None:
    """The picture a body is, told by its first bytes rather than the server's header, or None.
    A picture source is how a card shows a webcam's newest still on every run: the code gets
    its bytes and inlines them, since the render is offline (owner, 2027-01-02)."""
    if body.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if body.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if body.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        return "image/webp"
    return None


@dataclass(frozen=True)
class Fetched:
    source: Source
    body: bytes
    meta: dict[str, object]


async def fetch_sources(
    fetcher: Fetches, widget: Widget, now: datetime, values: dict[str, Any] | None = None
) -> list[Fetched]:
    """Every source's body, fetched from the literal URL in the row and nothing else, its slots
    filled from the owner's checked `values`: JSON, text or a picture, at most 2 MB each, all
    inside one wall clock. WidgetRefused names the first that failed, since code written for six
    bodies is not run on five."""
    filled = widget.values if values is None else values

    async def one(source: Source) -> Fetched:
        url = fill_url(source.url, filled, now)
        try:
            got = await fetcher.fetch_file(
                url, max_bytes=MAX_SOURCE_BYTES, page_bytes=MAX_SOURCE_BYTES
            )
        except WebFetchError as exc:
            raise SourceFailed(
                f"source {source.name} ({url}): {exc}", frozenset({source.name})
            ) from exc
        if urlsplit(got.final_url).scheme != "https":
            raise SourceFailed(
                f"source {source.name} redirected to a plain http address ({got.final_url});"
                " a widget fetches over https only.",
                frozenset({source.name}),
                safe=f"source {source.name} redirected to a plain http address",
            )
        if got.truncated:
            raise SourceFailed(
                f"source {source.name} is over {MAX_SOURCE_BYTES // 1_000_000} MB; a widget reads"
                " a feed, so pick a narrower address.",
                frozenset({source.name}),
            )
        # Sniffed first: a server may send a picture as text/plain, or with no type at all.
        picture = image_type(got.body)
        if picture is None and not _textual(got.content_type):
            raise SourceFailed(
                f"source {source.name} answered {got.content_type!r}; a widget reads JSON, text"
                " or a PNG, JPEG, WebP or GIF picture.",
                frozenset({source.name}),
                safe=f"source {source.name} answered something other than JSON, text or a picture",
            )
        return Fetched(
            source,
            got.body,
            {
                "url": url,
                "final_url": got.final_url,
                "status": got.status,
                "content_type": picture or got.content_type,
                "bytes": len(got.body),
                "fetched_at": now.isoformat(),
            },
        )

    try:
        async with asyncio.timeout(FETCH_WALL_SECONDS):
            got = await asyncio.gather(*(one(s) for s in widget.sources), return_exceptions=True)
    except TimeoutError:
        # Which source hung is unknown, so every one is named: a try with a new address fails.
        raise SourceFailed(
            f"the sources took over {FETCH_WALL_SECONDS:.0f} s to answer, so nothing ran.",
            frozenset(s.name for s in widget.sources),
        ) from None
    failed = [g for g in got if isinstance(g, BaseException)]
    if not failed:
        return [g for g in got if isinstance(g, Fetched)]
    first = failed[0]
    if not all(isinstance(f, SourceFailed) for f in failed):
        raise next(f for f in failed if not isinstance(f, SourceFailed))
    assert isinstance(first, SourceFailed)
    # Every failing source is named, so an allowed feed failing first can't hide a new one.
    raise SourceFailed(
        str(first),
        frozenset().union(*(f.sources for f in failed if isinstance(f, SourceFailed))),
        safe=first.safe,
    ) from first


@dataclass(frozen=True)
class Result:
    """What a run's code said: `html` for its card, `values` and `as_of` for Dave and the card's
    time, `alert` kept for the watches of W3."""

    html: str | None
    values: dict[str, Any] | None
    as_of: str | None
    alert: dict[str, Any] | None

    def stored(self) -> dict[str, Any]:
        return {
            "values": self.values,
            "as_of": self.as_of,
            "alert": self.alert,
            "html_chars": len(self.html) if self.html else 0,
        }


_HOW = (
    f"End the code with print(json.dumps({{...}})) on one line, or write that JSON to"
    f" {RESULT_FILE} (for a long html)."
)


def parse_result(stdout: str, files: dict[str, str] | None, *, truncated: bool) -> Result:
    """The run's one JSON object, from `widget.json` when the code wrote it, else the last line
    it printed. WidgetRefused says what was wrong, in words Dave can fix the code from."""
    raw = (files or {}).get(RESULT_FILE)
    where = RESULT_FILE
    if raw is None:
        lines = [line.strip() for line in stdout.splitlines() if line.strip()]
        if not lines:
            raise WidgetRefused(f"the code printed nothing. {_HOW}")
        raw, where = lines[-1], "the last line printed"
    try:
        body = json.loads(raw)
    except ValueError:
        cut = (
            f" The output was cut at 10,000 characters: write the result to {RESULT_FILE}."
            if truncated and where != RESULT_FILE
            else ""
        )
        raise WidgetRefused(f"{where} is not JSON: {raw[:120]!r}.{cut} {_HOW}") from None
    if not isinstance(body, dict):
        raise WidgetRefused(f"{where} is JSON but not an object. {_HOW}")
    html, values, as_of, alert = (body.get(k) for k in ("html", "values", "as_of", "alert"))
    if html is not None and not isinstance(html, str):
        raise WidgetRefused("html must be a string of HTML or SVG.")
    if values is not None and (
        not isinstance(values, dict) or len(json.dumps(values)) > MAX_VALUES_CHARS
    ):
        raise WidgetRefused(f"values must be an object under {MAX_VALUES_CHARS:,} characters.")
    if as_of is not None and (not isinstance(as_of, str) or len(as_of) > MAX_AS_OF_CHARS):
        raise WidgetRefused("as_of must be the data's own time as a short ISO string.")
    if alert is not None and (
        not isinstance(alert, dict) or len(json.dumps(alert)) > MAX_ALERT_CHARS
    ):
        raise WidgetRefused(f"alert must be an object under {MAX_ALERT_CHARS:,} characters.")
    return Result(html or None, values, as_of, alert)


# One run per widget at a time. Held in this process only: the api is one process today, so
# that is every run; a second worker would need a row claim instead (W3's watch lane). A run
# that finds its widget's lock held is refused rather than queued, so nothing ever waits on a
# lock and the entry goes as soon as its run ends.
_RUNNING: dict[str, asyncio.Lock] = {}


def is_running(widget_id: str) -> bool:
    lock = _RUNNING.get(widget_id)
    return lock is not None and lock.locked()


def run_lock(widget_id: str) -> asyncio.Lock:
    return _RUNNING.setdefault(widget_id, asyncio.Lock())


def drop_lock(widget_id: str, lock: asyncio.Lock) -> None:
    if _RUNNING.get(widget_id) is lock and not lock.locked():
        del _RUNNING[widget_id]


def with_files(files: dict[str, str] | None, keep: Callable[[str], bool]) -> dict[str, str] | None:
    return None if files is None else {k: v for k, v in files.items() if keep(k)}


def strip_result_file(ran: Ran) -> Ran:
    """The run without `widget.json` among its files, so it is never saved into the pad."""
    return replace(ran, files=with_files(ran.files, lambda name: name != RESULT_FILE))


def utcnow() -> datetime:
    return datetime.now(UTC)
