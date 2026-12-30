"""RLS-scoped database sessions.

Every application query runs through `scoped_session`, which sets the
per-transaction GUCs that Postgres row-level-security policies read. This is
the enforcement point for domain firewalls: a session without a scope simply
cannot see firewalled rows, regardless of what SQL the application runs.
"""

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


@dataclass(frozen=True)
class SessionContext:
    """Identity and scopes a database session runs under."""

    principal_id: str = ""
    principal_kind: str = ""
    subject_id: str = ""
    domain_scopes: Sequence[str] = field(default_factory=tuple)
    # 'login' and 'bootstrap' unlock the narrow RLS policies that let the
    # auth code path read/write principals before a principal context exists.
    auth_context: str = ""
    # When True, the owner is *also* restricted to domain_scopes (migration 0015):
    # the firewall a narrowed agent session runs under, so a health-only session
    # cannot read finance even though it keeps owner identity for owner-only
    # tables. Off by default — the worker and ordinary owner sessions see all.
    owner_scoped: bool = False
    # Who is asking, for the shared pads (migration 0356), which every agent context reaches as
    # the owner: `owner` on the owner's own pad routes, `jerv` with its chat's id on a Jerv turn.
    # Left empty, as every other context leaves them, no shared pad is reachable at all.
    agent_role: str = ""
    agent_session_id: str = ""

    def gucs(self) -> dict[str, str]:
        return {
            "app.principal_id": self.principal_id,
            "app.principal_kind": self.principal_kind,
            "app.subject_id": self.subject_id,
            "app.domain_scopes": ",".join(self.domain_scopes),
            "app.auth_context": self.auth_context,
            "app.owner_scoped": "true" if self.owner_scoped else "false",
            "app.agent_role": self.agent_role,
            "app.agent_session_id": self.agent_session_id,
        }


class ScopeStampError(ValueError):
    """A job's (principal_id, domain_code) scope stamp is malformed — exactly one
    half present. Raised (never silently downgraded to a system context) so a
    partial stamp fails CLOSED: a confused deputy can never widen its scope by
    sending a half-stamp (E1 / I-8, docs/archive/WORKFLOW_ENGINE_PLAN.md §2)."""


def narrowed_context(principal_id: str | None, domain_code: str | None) -> SessionContext:
    """The narrowed `SessionContext` a *stamped* job runs under, fail-closed.

    A complete stamp (both halves present) yields an owner-narrowed session
    (`owner_scoped=True`) firewalled to the single `domain_code`, carrying the
    triggering principal — the no-confused-deputy scope (E1): the job sees only the
    one domain its trigger touched, even though it keeps owner identity for
    owner-only tables.

    Fail-closed is the whole point. A *partial* stamp (one half present, the other
    NULL/empty) is an ERROR, not a silent widening to `SYSTEM_CTX`: a caller that
    sets a principal but drops the domain — or vice versa — must not thereby earn
    the all-domains system scope. A both-absent stamp is a *system* job, but that
    decision belongs to the worker (`SYSTEM_CTX`), not here: this helper is invoked
    only once the worker has decided a stamp is present, so a both-empty input is
    itself a bug and also raises.
    """
    has_principal = bool(principal_id)
    has_domain = bool(domain_code)
    if not (has_principal and has_domain):
        raise ScopeStampError(
            "incomplete job scope stamp:"
            f" principal_id={principal_id!r} domain_code={domain_code!r}"
            " (a stamp must carry BOTH a principal and a domain, or neither)"
        )
    return SessionContext(
        principal_id=principal_id or "",
        principal_kind="owner",
        domain_scopes=(domain_code or "",),
        owner_scoped=True,
    )


def device_context(principal_id: str, subject_id: str) -> SessionContext:
    """The session a Phase 7 OwnTracks device runs ingest under.

    Deliberately NOT `narrowed_context`: that one launders any stamp into
    `principal_kind="owner"`, which would let a device key read/write every
    subject's location under the location-fixes policy. A device must stay a
    *non-owner* principal pinned to its own subject — `is_full_owner()` is false,
    so the RLS subject pin (`subject_id = app.subject_id`) is load-bearing and a
    stolen key can touch only its own device's fixes. Scoped to `location` alone.

    The scope is no blanket grant: `has_domain_scope` honors `domain_scopes` for an
    owner only (migration 0247), so this claim counts solely where a policy names
    `has_kind_scope('device_key', ...)` — the location tables a phone's fixed queries
    touch. It still matters there: it is what tells a phone from a panel, which is also
    a `device_key` but carries no scope (`panel_context`).
    """
    return SessionContext(
        principal_id=principal_id,
        principal_kind="device_key",
        subject_id=subject_id,
        domain_scopes=("location",),
    )


def panel_context(principal_id: str, subject_id: str) -> SessionContext:
    """The session a room-endpoint panel reads its OWN row under.

    `endpoint_panel_own` (migration 0212) grants a panel exactly one row, on two GUCs:
    `principal_kind = 'device_key'` AND `subject_id = app.subject_id`. `ctx_for` builds
    neither the second one nor any subject pin — it carries the principal id and kind and
    nothing else — so the panel settings poll was reading that table with `app.subject_id`
    unset, matching no row, and every panel was served the DEFAULT appearance: an empty
    pet name and `ostrich`, whatever the owner had set. The name is the WAKE WORD, so the
    visible symptom was that changing it from the PWA did nothing at all, which looks like
    a firmware fault and is not one.

    `tests/integration/test_endpoint_panel_rls.py` passes and always did: it builds the
    pinned context by hand and proves the POLICY works. Nothing checked that the route
    built the same context, which is the gap this closes.

    Deliberately NOT `device_context`: that one carries `domain_scopes=("location",)`
    because an OwnTracks device posts fixes. A panel on a bedroom wall reads its name and
    its body, and handing it the location domain to do that is authority it has no use
    for. Same shape otherwise — a NON-owner principal whose subject pin is load-bearing,
    so a stolen panel key still reads only its own row.
    """
    return SessionContext(
        principal_id=principal_id, principal_kind="device_key", subject_id=subject_id
    )


def intake_context(principal_id: str) -> SessionContext:
    """The session a guided-intake recipient (a non-owner stranger) runs under.

    Maximally locked down — the principal model the agent loop runs a scoped
    interviewer under (GUIDED_INTAKE_PLAN.md §5). Like `device_context` it is
    deliberately NOT `narrowed_context` (which launders any stamp into owner
    identity), so `is_owner()` and `is_full_owner()` are both FALSE and the
    owner-bypass trap is shut: every `USING(app.is_owner())` table denies it.

    Unlike a device, it carries NO `subject_id` and NO `domain_scopes`, so
    `app.has_domain_scope()` is false for every domain and it can read zero
    notes/chunks/locations (#8, empty read scope). Its `principal_id` is the only
    pin that matters: the intake tables grant a recipient access to its own
    session/submission rows by `principal_id`, nothing else.
    """
    return SessionContext(principal_id=principal_id, principal_kind="intake_link")


def research_share_context(link_id: str = "") -> SessionContext:
    """The session a research-report share visitor (an unauthenticated stranger) runs under.

    Like `intake_context`, maximally locked down: a NON-owner principal kind
    (`is_owner()`/`is_full_owner()` both FALSE, so every `USING(app.is_owner())` table
    denies it) with NO `subject_id` and NO `domain_scopes` — so `app.has_domain_scope()`
    is false for every domain and it reads zero notes/chunks/locations AND, crucially,
    zero of the `external` report corpus by default. The ONLY grant it earns is the
    `research_reports_share` policy (migration 0150), which keys off two GUCs this sets:
    `auth_context='research_share'` (also unlocks the share-links SELECT policy), and
    `principal_id` — the resolved share-link id the policy pins the report read to.

    Called twice per view: with no `link_id` to resolve a token by hash (the empty pin
    matches no link — the policy compares the id as text, so it just fails closed), then
    re-opened pinned to the resolved id to read exactly that link's report(s). Read-only:
    the visitor has no write policy anywhere (the view-count bump runs under `SYSTEM_CTX`).
    """
    return SessionContext(
        principal_id=link_id,
        principal_kind="research_share",
        auth_context="research_share",
    )


def jlaunch_share_context(link_id: str = "") -> SessionContext:
    """The session a jlaunch results-share visitor (an unauthenticated stranger) runs under.

    Identical shape to `research_share_context`: a NON-owner principal kind
    (`is_owner()` is FALSE, so every `USING(app.is_owner())` table denies it) with NO
    `subject_id`/`domain_scopes`, so it reads zero notes/chunks/locations. The ONLY grant
    it earns is the `jlaunch_runs_share` policy (the share migration), which keys off
    `auth_context='jlaunch_share'` (also unlocks the share-links SELECT policy) and
    `principal_id` — the resolved share-link id the policy pins the run read to.

    Called twice per view: with no `link_id` to resolve a token by hash (the empty pin
    matches no link — the policy compares the id as text, so it fails closed), then
    re-opened pinned to the resolved id to read exactly that link's run. Read-only.
    """
    return SessionContext(
        principal_id=link_id,
        principal_kind="jlaunch_share",
        auth_context="jlaunch_share",
    )


def chat_share_context(link_id: str = "") -> SessionContext:
    """The session a chat-share visitor (an unauthenticated stranger) runs under.

    Identical shape to `research_share_context`: a NON-owner principal kind with NO
    `subject_id`/`domain_scopes`, so every owner-only table denies it and it reads zero
    notes/chunks/locations/attachments. Its only grants are the `*_share` policies on the
    chat's session, turns and runs plus the share-links SELECT (migration 0238), keyed off
    `auth_context='chat_share'` and `principal_id` — the resolved link id, which pins every
    read to that link's one chat.

    Called with no `link_id` to resolve a token by hash (the empty pin matches no link),
    then re-opened pinned to the resolved id. Read-only: no write policy anywhere.
    """
    return SessionContext(
        principal_id=link_id,
        principal_kind="chat_share",
        auth_context="chat_share",
    )


def chat_search_context(ask_id: str) -> SessionContext:
    """The session a search of the owner's past chats runs under (migration 0338).

    The same non-owner, scope-less shape as the share contexts, so every owner-only table
    denies it: jerv's own loop runs as the owner, and a bug in its search tool must not be able
    to read more than the owner approved. It is pinned to one `chat_search_asks` row. While that
    ask is live, its policies admit the chats the owner left searchable and their user and
    assistant turns; an unanswered, declined, ended or stale ask admits nothing. Read-only: no
    write policy anywhere.
    """
    return SessionContext(
        principal_id=ask_id,
        principal_kind="chat_search",
        auth_context="chat_search",
    )


def mc_share_context(link_id: str = "") -> SessionContext:
    """The session a Minecraft map-share visitor (an unauthenticated stranger) runs under.

    Identical shape to `research_share_context`: a NON-owner principal kind with NO
    `subject_id`/`domain_scopes`, so every owner-only table denies it and it reads zero
    notes/chunks/locations. Its only grants are the travel-log `*_share` policies and the
    share-links SELECT (migration 0230), keyed off `auth_context='mc_share'` and
    `principal_id` — the resolved link id, which pins every read to that link's world.

    Called with no `link_id` to resolve a token by hash (the empty pin matches no link),
    then re-opened pinned to the resolved id. Read-only: no write policy anywhere.
    """
    return SessionContext(
        principal_id=link_id,
        principal_kind="mc_share",
        auth_context="mc_share",
    )


def widget_share_context(link_id: str = "") -> SessionContext:
    """The session a widget-share visitor (an unauthenticated stranger) runs under.

    Identical shape to `research_share_context`: a NON-owner principal kind with NO
    `subject_id`/`domain_scopes`, so every owner-only table denies it. Its only grants are the
    share-links SELECT and `widget_library_share` (migration 0429), keyed off
    `auth_context='widget_share'` and `principal_id` — the resolved link id, which pins the
    read to that link's one `general` library item.

    Called with no `link_id` to resolve a token by hash (the empty pin matches no link),
    then re-opened pinned to the resolved id. Read-only: no write policy anywhere.
    """
    return SessionContext(
        principal_id=link_id,
        principal_kind="widget_share",
        auth_context="widget_share",
    )


def rpg_seat_context(token_sha256: str) -> SessionContext:
    """The session an RPG seat-link guest (an unauthenticated stranger) runs under.

    The same non-owner, scope-less shape as the other share contexts, so every owner-only
    table (games, GM notes, hidden rolls, intakes, characters) denies it. Unlike them it is
    pinned by the token's SHA-256, not a resolved link id: the hash is what the guest holds,
    so there is no unpinned resolve step that could list other links. Its grants are the two
    policies of migration 0285: SELECT on its own link while live, and INSERT of a move for
    that link's own game and seat. It has no UPDATE or DELETE anywhere.
    """
    return SessionContext(
        principal_id=token_sha256,
        principal_kind="rpg_seat",
        auth_context="rpg_seat",
    )


def jshare_context(slug: str = "") -> SessionContext:
    """The session a JShare visitor (an unauthenticated stranger) runs under.

    The same non-owner, scope-less shape as the other share contexts, so every owner-only
    table denies it. Its one grant is `jshare_items_public_read` (migration 0252), which
    admits the single item whose slug is the pin. There is no resolve step: the slug in the
    URL is the pin itself, and an empty or unknown one simply matches no row. Read-only.
    """
    return SessionContext(
        principal_id=slug,
        principal_kind="jshare",
        auth_context="jshare",
    )


@asynccontextmanager
async def scoped_session(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext
) -> AsyncIterator[AsyncSession]:
    """Open a transaction with `ctx` applied via SET LOCAL, commit on exit."""
    async with maker() as session, session.begin():
        for key, value in ctx.gucs().items():
            # set_config with is_local=true scopes the GUC to this transaction.
            await session.execute(
                text("SELECT set_config(:key, :value, true)"),
                {"key": key, "value": value},
            )
        yield session
