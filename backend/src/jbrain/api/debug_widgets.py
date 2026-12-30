"""`GET /api/debug/widgets`, `/watches` and `/widget-library`: a chat's widgets and their
watches, and the box's widget library, for a debug token (WIDGETS_PLAN.md §7, W4).

The owner has no terminal (CLAUDE.md #10), so "my watch never pinged" is diagnosed here: each
watch's cadence, next and last run, failing streak, the alert state per key with its cooldowns,
and the day's caps used, all read under the owner's whole context. Read only: nothing here runs a
widget or moves a watch. Errors are cut to where a run failed (hosts, an exception's type), and a
widget's sources show as names and hosts, not full addresses: this is for where a watch stands,
and the owner reads the values in the chats.
"""

from __future__ import annotations

import contextlib
import re
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Query, Request

from jbrain.agent import watchalerts
from jbrain.agent.watches import (
    DEAD_AFTER,
    DEAD_EVERY_SECONDS,
    MAX_ON_BOX,
    MAX_PER_CHAT,
    Listed,
    WatchRepo,
)
from jbrain.agent.watchlane import owner_today, owner_zone
from jbrain.agent.widgetlibrary import MAX_ITEMS as MAX_LIBRARY_ITEMS
from jbrain.agent.widgets import MAX_WIDGETS_PER_CHAT, Widget, WidgetRepo
from jbrain.api.deps import DebugDep
from jbrain.auth.owner import owner_principal_id
from jbrain.db.session import SessionContext

router = APIRouter(prefix="/debug")

CLIP = 200
# Greedy to the next space: an address keeps `,` `;` `(` `[` `'` raw (only slot values are
# encoded), so stopping at punctuation leaves the query behind. The host is read by hand so a
# malformed one (an unclosed `[`) can't raise and take the whole listing down.
_URL = re.compile(r"(?i)\bhttps?://\S+")
_HOST = re.compile(r"(?i)https?://(?:[^/?#\s@]*@)?(\[[^\]/?#\s]*\]|[^/?#\s:@\[\]()<>,;'\"]*)")
_TRAIL = ")]>,;:.'\""
_CODE_FAILED = "the code failed: "
# Anchored: only the error's own type, so a type the pattern misses never falls through to a
# capitalized word from its message.
_ERROR_TYPE = re.compile(r"^(?:line \d+: )?([A-Z][\w.]*)(?::|\s|$)")
_NOT_JSON = re.compile(r"^(.{0,80}? is not JSON):.*", re.DOTALL)


def _clip(text: str) -> str:
    return text if len(text) <= CLIP else text[:CLIP] + "…"


def _address_to_host(match: re.Match[str]) -> str:
    token = match.group(0)
    found = _HOST.match(token)
    host = found.group(1) if found and found.group(1) else "<address>"
    return host + token[len(token.rstrip(_TRAIL)) :]


def _redact(error: str | None) -> str | None:
    """A run's error as the debug view may show it: where it failed, never what the data said.
    The debug view reads every domain, and three kinds of error carry a chat's data. A fetch
    error names the full address, with the owner's control values and maybe a key in the query,
    so each address goes down to its host. A code failure's message and stderr tail are the
    widget's own words about its values, so only the exception's type is kept. A not-JSON
    refusal quotes what the code printed, so the quote goes. Then clipped."""
    if error is None:
        return None
    if error.startswith(_CODE_FAILED):
        kind = _ERROR_TYPE.match(error[len(_CODE_FAILED) :].split("\nstderr:", 1)[0])
        return _CODE_FAILED.rstrip(": ") + (f" ({kind.group(1)})" if kind else "")
    # Cut before the patterns run: a widget's error is stored uncapped, and a hostile
    # redirect's address can be long.
    error = _NOT_JSON.sub(r"\1", error[:2000])
    return _clip(_URL.sub(_address_to_host, error))


def _iso(at: datetime | None) -> str | None:
    return at.isoformat() if at is not None else None


async def _owner(request: Request) -> SessionContext:
    pid = await owner_principal_id(request.app.state.session_maker)
    if pid is None:
        raise HTTPException(status_code=409, detail="this box has no owner yet")
    return SessionContext(principal_id=str(pid), principal_kind="owner")


def _repos(request: Request) -> tuple[WidgetRepo, WatchRepo | None]:
    widgets = getattr(request.app.state, "widgets", None)
    if widgets is None:
        raise HTTPException(status_code=503, detail="widgets aren't wired on this box")
    return widgets, getattr(request.app.state, "watches", None)


def _host(url: str) -> str:
    return urlsplit(url).hostname or ""


def _widget(w: Widget, chat_title: str, domain: str) -> dict[str, Any]:
    last = w.last_result or {}
    return {
        "id": w.id,
        "chat": {"id": w.session_id, "title": chat_title},
        "domain": domain,
        "name": w.name,
        "approved": w.approved,
        "waiting": w.waiting,
        "sources": [{"name": s.name, "host": _host(s.url)} for s in w.sources],
        "pad": w.pad,
        "controls": len(w.controls),
        "alert_template": w.alert_template is not None,
        "alert_hold": w.alert_hold,
        "code_by_owner": w.code_by_owner,
        "last_run_at": _iso(w.last_run_at),
        "last_ok_at": _iso(w.last_ok_at),
        "last_error": _redact(w.last_error),
        "as_of": last.get("as_of"),
        "image_id": w.last_image_id,
        "viewed_at": _iso(w.viewed_at),
        "render_pending": w.pending,
        # A schedule's state, so "my morning card never ran" is answerable without a shell.
        "schedule": w.schedule,
        "next_run_at": _iso(w.next_run_at),
        "schedule_failures": w.schedule_failures,
        # The research helper's state: its block, and its newest result's facts (never rows).
        "research": w.research,
        "research_tried_at": (w.research_snapshot or {}).get("tried_at"),
        "research_produced_at": (w.research_snapshot or {}).get("produced_at"),
        "research_hosts": (w.research_snapshot or {}).get("hosts") or [],
        "research_error": (w.research_snapshot or {}).get("error"),
        "research_rows": len((w.research_snapshot or {}).get("items") or []),
        "helper_session_id": w.research_session_id,
    }


@router.get("/widgets")
async def debug_widgets(
    request: Request,
    _p: DebugDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, Any]:
    """Every chat's widgets, the most recently run first."""
    owner = await _owner(request)
    widgets, _ = _repos(request)
    request.state.debug_detail = "widgets"
    rows = await widgets.listed(owner, limit=limit)
    paused: bool | None = None
    store = getattr(request.app.state, "settings_store", None)
    # A debug read that can't reach the setting still answers, with null for the unknown.
    with contextlib.suppress(Exception):
        paused = bool(store is not None and await store.widget_helpers_paused(owner))
    return {
        "status": "ok",
        "max_per_chat": MAX_WIDGETS_PER_CHAT,
        # The Tasks page's Pause all helpers: true holds every helper, the widgets still run.
        "helpers_paused": paused,
        "runner": getattr(request.app.state, "widget_runner", None) is not None,
        "widgets": [_widget(w, title, domain) for w, title, domain in rows],
    }


def _keys(state: dict[str, Any], now: datetime) -> dict[str, Any]:
    """Each key's place in the rules, with when each level's cooldown ends, if it still runs."""
    out: dict[str, Any] = {}
    for key, raw in state.items():
        st = watchalerts.KeyState.of(raw)
        cooling: dict[str, str] = {}
        for level, stamp in (("push", st.last_push), ("wake", st.last_wake)):
            if stamp is None:
                continue
            try:
                ends = datetime.fromisoformat(stamp) + watchalerts.COOLDOWN
            except ValueError:
                continue
            if ends > now:
                cooling[level] = ends.isoformat()
        out[str(key)] = st.stored() | {"cooling_until": cooling}
    return out


def _why(item: Listed, now: datetime) -> str:
    """One line on whether the next tick runs it, and if not, why not."""
    w = item.watch
    state = w.state(now)
    if state == "ended":
        return f"ended ({w.outcome or 'past its end, not swept yet'})"
    if state == "asking":
        return "waits for the owner's Allow on its receipt card"
    if state == "paused":
        return "paused"
    pace = (
        f"failing {w.failures_in_row} runs in a row: retries every"
        f" {max(w.every_seconds, DEAD_EVERY_SECONDS)} s"
        if w.dead
        else f"every {w.every_seconds} s"
    )
    due = "due now" if w.fire_at <= now else f"next run {w.fire_at.isoformat()}"
    return f"{due}; {pace}"


def _watch(item: Listed, now: datetime, today: date) -> dict[str, Any]:
    w = item.watch
    counts = w.counts.on(today)
    return {
        "id": w.id,
        "chat": {"id": w.session_id, "title": item.chat_title, "agent": item.agent},
        "widget": {"id": w.widget_id, "name": item.widget_name},
        "domain": item.domain,
        "state": w.state(now),
        "why": _why(item, now),
        "set_by": w.set_by,
        "every_seconds": w.every_seconds,
        "created_at": _iso(w.created_at),
        "proposed_at": _iso(w.proposed_at),
        "approved_at": _iso(w.approved_at),
        "paused_at": _iso(w.paused_at),
        "expires_at": _iso(w.expires_at),
        "next_run_at": _iso(w.fire_at),
        "last_run_at": _iso(w.last_watch_run_at),
        "ended_at": _iso(w.fired_at or w.canceled_at),
        "outcome": w.outcome,
        "failures_in_row": w.failures_in_row,
        "failing": w.dead,
        "dead_told_at": _iso(w.dead_told_at),
        "last_error": _redact(w.last_error),
        "push_when": w.push_when,
        "wake_when": w.wake_when,
        "code_changed": w.code_changed,
        "today": {
            "day": today.isoformat(),
            "pushes": counts.pushes,
            "pushes_left": max(0, watchalerts.MAX_PUSHES_PER_DAY - counts.pushes),
            "wakes": counts.wakes,
            "wakes_left": max(0, watchalerts.MAX_WAKES_PER_DAY - counts.wakes),
        },
        "alert_keys": _keys(w.alert_state, now),
    }


@router.get("/watches")
async def debug_watches(
    request: Request,
    _p: DebugDep,
    ended_hours: Annotated[int, Query(ge=0, le=168)] = 24,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, Any]:
    """Every chat's watches, newest first: the open ones and those that ended within
    `ended_hours`, each with why it will or won't run next, and the box's caps used."""
    owner = await _owner(request)
    _, watches = _repos(request)
    if watches is None:
        raise HTTPException(status_code=503, detail="watches aren't wired on this box")
    request.state.debug_detail = f"watches ended<{ended_hours}h"
    now = datetime.now(UTC)
    store = getattr(request.app.state, "settings_store", None)
    today = owner_today(now, await owner_zone(store, owner))
    rows = await watches.listed(
        owner, now=now, ended_since=now - timedelta(hours=ended_hours), limit=limit
    )
    # Counted apart from the page of rows, so a short `limit` never under-reads the caps.
    open_rows = [r for r in await watches.listed(owner, now=now) if r.watch.state(now) != "ended"]
    per_chat: dict[str, int] = {}
    for r in open_rows:
        per_chat[r.watch.session_id] = per_chat.get(r.watch.session_id, 0) + 1
    return {
        "status": "ok",
        "now": now.isoformat(),
        "lane": getattr(request.app.state, "widget_runner", None) is not None,
        "caps": {
            "on_box": {"open": len(open_rows), "max": MAX_ON_BOX},
            "per_chat": {"open": per_chat, "max": MAX_PER_CHAT},
            "pushes_per_day": watchalerts.MAX_PUSHES_PER_DAY,
            "wakes_per_day": watchalerts.MAX_WAKES_PER_DAY,
            "cooldown_seconds": int(watchalerts.COOLDOWN.total_seconds()),
            "dead_after": DEAD_AFTER,
        },
        "watches": [_watch(r, now, today) for r in rows],
    }


@router.get("/widget-library")
async def debug_widget_library(
    request: Request,
    _p: DebugDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> dict[str, Any]:
    """The box-wide widget library (WIDGETS_PLAN.md "Widget library"), newest first: each
    item's title, topic, domain, the hosts it fetches (never the addresses), its files by name
    and size, and how many chats use it. Read only, under the owner's whole context; no code,
    no description, nothing a run computed."""
    owner = await _owner(request)
    library = getattr(request.app.state, "widget_library", None)
    if library is None:
        raise HTTPException(status_code=503, detail="the widget library isn't wired on this box")
    request.state.debug_detail = "widget-library"
    rows = (await library.repo.list(owner))[:limit]
    return {
        "status": "ok",
        "max": MAX_LIBRARY_ITEMS,
        "items": [
            {
                "id": item.id,
                "name": item.name,
                "title": item.title,
                "topic": item.topic,
                "domain": item.domain_code,
                "hosts": item.hosts,
                "files": [{"name": f.name, "size": f.size} for f in item.files],
                "controls": len(item.controls),
                "alert_template": item.alert_template is not None,
                "has_preview": item.preview_sha256 is not None,
                "preview_at": _iso(item.preview_at),
                "used_in": used,
                "saved_from_chat": item.source_session_id,
                "created_at": _iso(item.created_at),
                "updated_at": _iso(item.updated_at),
            }
            for item, used in rows
        ],
    }
