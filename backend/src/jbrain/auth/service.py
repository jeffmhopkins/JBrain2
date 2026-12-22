"""Authentication flows over an abstract repository.

The repository protocol keeps these security-critical flows unit-testable at
100% coverage with a fake; the SQL implementation is exercised against real
Postgres in the integration suite.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal, Protocol

from jbrain.auth import keys


class InvalidCredentials(Exception):
    pass


@dataclass(frozen=True)
class PrincipalInfo:
    id: str
    kind: str
    label: str
    # The subject a credential is bound to ("" for the owner, who has no subject).
    # Phase 7 device keys carry their device subject so a device session can pin
    # its row visibility to that subject (jbrain.db.session.device_context).
    subject_id: str = ""
    # The single code-mode session a jcode_share_link is scoped to ("" for every
    # other kind). The jcode access gate checks this against the route's session id
    # so a share grant can never reach another session.
    jcode_session_id: str = ""
    # When the credential lapses (None = never). Carried so the debug surface can tell
    # the token's holder how long it has left: a token that dies unannounced strands
    # whatever unattended work was leaning on it.
    expires_at: datetime | None = None


@dataclass(frozen=True)
class CapabilityToken:
    """A debug-console capability token as the owner's management list sees it.
    Carries no secret — the key is shown exactly once, at mint."""

    id: str
    label: str
    created_at: datetime
    expires_at: datetime | None
    last_used_at: datetime | None
    revoked_at: datetime | None
    # Set while the token is paused (reversible); None when active. A suspended
    # token fails auth but the owner can resume it.
    suspended_at: datetime | None = None
    # Set only for jcode_share_link records: when the link was first claimed (single
    # use). None = still claimable. Lets the owner's list show "used" vs "open".
    redeemed_at: datetime | None = None


@dataclass(frozen=True)
class ExternalSession:
    """An external-LLM session as the owner's management screen sees it. Carries no
    secret (shown once at mint). `enabled` is the on/off toggle (the inverse of the
    suspended flag); the counters are cumulative token usage through the public proxy."""

    id: str
    label: str
    enabled: bool
    created_at: datetime
    expires_at: datetime | None
    last_used_at: datetime | None
    in_tokens: int
    out_tokens: int
    requests: int


# Which half of the `device_key` kind a lookup admits, by the subject's `device_role`: a phone
# (OwnTracks, the member dashboard) has none, a flashed panel has 'jpet' or 'display'.
DeviceClass = Literal["phone", "panel"]


# The principal kinds a session cookie may belong to: the owner (login), a member device
# (/session/mint), a jcode share and an intake link (their redeem routes). The cookie
# lookup admits no other kind, whatever is in device_sessions.
SESSION_KINDS = ("owner", "device_key", "jcode_share_link", "intake_link")

#: How long an owner session bound to an owner-tunnel phone lives without use. Sliding: each
#: authenticated request stamps `last_seen_at`. The app's key also needs the phone unlocked,
#: so a stolen unlocked phone does not hold the owner for a year.
BOUND_SESSION_IDLE = timedelta(days=30)


class AuthRepo(Protocol):
    async def find_active_owner_by_key_hash(self, key_hash: str) -> PrincipalInfo | None: ...

    async def find_active_owner(self) -> PrincipalInfo | None: ...

    async def find_active_device_principal_by_key_hash(
        self, key_hash: str, device_class: DeviceClass | None = None
    ) -> PrincipalInfo | None: ...

    async def find_active_device_principal_by_id(
        self, principal_id: str
    ) -> PrincipalInfo | None: ...

    async def create_session(
        self, principal_id: str, token_hash: str, label: str, *, device_id: str | None = None
    ) -> None: ...

    async def find_principal_by_session_token_hash(
        self, token_hash: str, *, device_key: str | None = None, touch: bool = True
    ) -> PrincipalInfo | None: ...

    async def revoke_session(self, token_hash: str) -> None: ...

    async def revoke_principals_of_kind(self, kind: str) -> None: ...

    async def create_principal(
        self, kind: str, key_hash: str, label: str, subject_id: str | None = None
    ) -> None: ...

    async def create_capability(
        self, key_hash: str, label: str, expires_at: datetime | None
    ) -> CapabilityToken: ...

    async def find_active_capability_by_key_hash(self, key_hash: str) -> PrincipalInfo | None: ...

    async def find_lapsed_capability_expiry(self, key_hash: str) -> datetime | None: ...

    async def has_active_capability(self) -> bool: ...

    async def list_capabilities(self) -> list[CapabilityToken]: ...

    async def revoke_capability(self, capability_id: str) -> bool: ...

    async def suspend_capability(self, capability_id: str) -> bool: ...

    async def resume_capability(self, capability_id: str) -> bool: ...

    async def create_jcode_share(
        self, key_hash: str, label: str, session_id: str, expires_at: datetime
    ) -> CapabilityToken: ...

    async def find_active_jcode_share_by_key_hash(self, key_hash: str) -> PrincipalInfo | None: ...

    async def consume_jcode_share(self, key_hash: str) -> PrincipalInfo | None: ...

    async def list_jcode_shares(self, session_id: str) -> list[CapabilityToken]: ...

    async def list_all_jcode_shares(self) -> list[tuple[CapabilityToken, str]]: ...

    async def jcode_share_session(self, share_id: str) -> str | None: ...

    async def revoke_jcode_share(self, share_id: str, session_id: str) -> bool: ...

    async def create_external_llm(
        self, key_hash: str, label: str, expires_at: datetime | None
    ) -> ExternalSession: ...

    async def find_active_external_llm_by_key_hash(self, key_hash: str) -> PrincipalInfo | None: ...

    async def list_external_llm(self) -> list[ExternalSession]: ...

    async def set_external_llm_enabled(self, session_id: str, enabled: bool) -> bool: ...

    async def revoke_external_llm(self, session_id: str) -> bool: ...

    async def add_external_usage(
        self, session_id: str, in_tokens: int, out_tokens: int
    ) -> None: ...


async def login(repo: AuthRepo, owner_key: str, device_label: str) -> str:
    """Exchange an owner key for a device session token. Only an owner key: the repo
    lookup is kind-filtered, so no other credential mints a session through login."""
    principal = await repo.find_active_owner_by_key_hash(keys.hash_key(owner_key))
    if principal is None:
        raise InvalidCredentials
    token = keys.generate_session_token()
    await repo.create_session(principal.id, keys.hash_token(token), device_label)
    return token


async def is_owner_key(repo: AuthRepo, owner_key: str) -> bool:
    """Whether this is the live owner key, for a step a session alone must not take."""
    return await repo.find_active_owner_by_key_hash(keys.hash_key(owner_key)) is not None


async def mint_device_owner_session(repo: AuthRepo, device_id: str, label: str) -> str | None:
    """An owner session bound to one enrolled owner-tunnel phone (OWNER_TUNNEL_PLAN §3.4).

    The caller has already established that the request came through the owner site from
    that phone, not revoked: its client key, verified by Caddy against the enrollment CA, is
    the owner's credential in the app. The session then authenticates only from that phone.
    None if there is no owner to bind it to."""
    owner = await repo.find_active_owner()
    if owner is None:
        return None
    token = keys.generate_session_token()
    await repo.create_session(owner.id, keys.hash_token(token), label, device_id=device_id)
    return token


async def authenticate(
    repo: AuthRepo, token: str, *, device: str | None, touch: bool = True
) -> PrincipalInfo | None:
    """The principal a session token names, or None. `device` is the request's owner-tunnel
    phone (`client_ip.device_key`), required so no call site can forget it: a session bound
    to a phone authenticates only with that phone's key. `touch=False` skips stamping the
    session's `last_seen_at` — for re-checks that are not the user's own activity."""
    if not token:
        return None
    return await repo.find_principal_by_session_token_hash(
        keys.hash_token(token), device_key=device, touch=touch
    )


async def authenticate_device(
    repo: AuthRepo, key: str, device_class: DeviceClass | None = None
) -> PrincipalInfo | None:
    """Resolve a device key (an OwnTracks Basic password, a panel's bearer) to its principal.

    Kind-filtered in SQL (`find_active_device_principal_by_key_hash`) so an owner
    or capability key presented on the device path never authenticates — the
    device surface and the owner-cookie surface can never be conflated. Security
    rests on 256-bit key entropy + SHA-256 + the `revoked_at IS NULL` filter; an
    unknown/revoked/wrong-kind key returns None (the caller 401s, writing nothing).
    `device_class` also filters on the subject's role, so a phone's key is not a panel's
    and a panel's is not a phone's; only MQTT, which serves both, passes None.
    """
    if not key:
        return None
    return await repo.find_active_device_principal_by_key_hash(keys.hash_key(key), device_class)


async def logout(repo: AuthRepo, token: str) -> None:
    if token:
        await repo.revoke_session(keys.hash_token(token))


async def mint_dashboard_session(repo: AuthRepo, device_key: str) -> str | None:
    """Exchange a device key for a dashboard session token (the WebView cookie).

    The member dashboard authenticates the *device*, not the owner: the key is
    verified exactly like the MQTT / OwnTracks path — kind-filtered, saltless
    SHA-256, `revoked_at IS NULL` — then a session token is minted bound to that
    device principal (so the cookie carries the device's subject + view-scope).
    An owner or capability key never resolves through the device lookup, so this
    surface can mint a *member* session only, never owner authority (L4). Phones only:
    a panel key on a bedroom wall is not a family member's dashboard. Returns None on an
    unknown / revoked / wrong-kind / panel key (the caller 401s)."""
    principal = await authenticate_device(repo, device_key, "phone")
    if principal is None:
        return None
    token = keys.generate_session_token()
    await repo.create_session(principal.id, keys.hash_token(token), principal.label)
    return token


async def mint_capability(
    repo: AuthRepo, label: str, ttl_hours: float
) -> tuple[str, CapabilityToken]:
    """Mint a debug-console capability token; returns the secret exactly once
    alongside its management record. The secret travels embedded in the debug
    payload, so it is hashed like a session token (plain SHA-256), never the
    paper-key path. A non-positive TTL is meaningless — the caller validates."""
    key = keys.generate_capability_key()
    expires_at = datetime.now(UTC) + timedelta(hours=ttl_hours)
    record = await repo.create_capability(keys.hash_token(key), label, expires_at)
    return key, record


async def authenticate_capability(repo: AuthRepo, key: str) -> PrincipalInfo | None:
    """Resolve a debug-console bearer key to its principal, or None.

    Kind-filtered in SQL so an owner or device key presented here never
    authenticates (no kind confusion, mirroring the device path). The repo also
    enforces `revoked_at IS NULL` AND a live `expires_at`, and stamps `last_used_at`
    — so a revoked or lapsed token fails closed and the caller 401s, writing nothing.
    """
    if not key:
        return None
    return await repo.find_active_capability_by_key_hash(keys.hash_token(key))


async def lapsed_capability_expiry(repo: AuthRepo, key: str) -> datetime | None:
    """When a debug key that no longer authenticates ran out, or None if expiry is not
    why it fails (unknown, revoked, suspended). Lets the 401 say "expired at X" instead
    of "invalid": only the key's holder can ask, so it reveals nothing they lack."""
    if not key:
        return None
    return await repo.find_lapsed_capability_expiry(keys.hash_token(key))


async def mint_jcode_share(
    repo: AuthRepo, session_id: str, label: str, ttl_hours: float
) -> tuple[str, CapabilityToken]:
    """Mint a jcode share link bound to ONE code-mode session; returns the secret
    exactly once alongside its management record. Same shape as a debug capability
    (256-bit key, SHA-256 hashed, time-boxed) but kind-tagged `jcode_share_link` and
    scoped to ``session_id`` so it can never reach another session. The caller
    validates the TTL (a non-positive box is meaningless)."""
    key = keys.generate_capability_key()
    expires_at = datetime.now(UTC) + timedelta(hours=ttl_hours)
    record = await repo.create_jcode_share(keys.hash_token(key), label, session_id, expires_at)
    return key, record


async def validate_jcode_share(repo: AuthRepo, key: str) -> PrincipalInfo | None:
    """Resolve a share-link secret to its principal — kind-filtered, revocation- and
    expiry-enforced in SQL — WITHOUT minting a session. The redeem route uses this to
    decide whether to issue a scoped cookie (it skips that when an owner session is
    already present, so an owner opening their own link isn't downgraded). A revoked /
    lapsed / wrong-kind / empty key returns None."""
    if not key:
        return None
    return await repo.find_active_jcode_share_by_key_hash(keys.hash_token(key))


async def redeem_jcode_share(repo: AuthRepo, key: str) -> tuple[str, str] | None:
    """Exchange a share-link secret for ``(session_cookie_token, session_id)``, or None.

    SINGLE USE: the secret is *consumed* atomically (`consume_jcode_share` stamps
    ``redeemed_at`` in one conditional UPDATE) so the FIRST browser to open the link
    wins and every later redemption — including a copy forwarded to someone else, or a
    concurrent double-submit — gets None. The won principal is then bound a session
    cookie (like `mint_dashboard_session` for a device key) that reaches ONLY this one
    session's operational routes, never owner or member surfaces. Consuming the link
    does not revoke the principal, so the bound cookie keeps authenticating until the
    share's own expiry/revocation."""
    principal = await repo.consume_jcode_share(keys.hash_token(key))
    if principal is None:
        return None
    token = keys.generate_session_token()
    await repo.create_session(principal.id, keys.hash_token(token), principal.label)
    return token, principal.jcode_session_id


async def rotate_owner_key(repo: AuthRepo) -> str:
    """Create (or replace) the owner principal; returns the new key exactly once.

    Revoking the previous owner principal also orphans its sessions, so a
    stolen-key scenario is fully recoverable from shell access.
    """
    key = keys.generate_owner_key()
    await repo.revoke_principals_of_kind("owner")
    await repo.create_principal("owner", keys.hash_key(key), "owner")
    return key


async def mint_external_llm(
    repo: AuthRepo, label: str, ttl_hours: float | None
) -> tuple[str, ExternalSession]:
    """Mint an external-LLM session; returns the bearer secret exactly once alongside
    its management record. Same capability-token shape (256-bit key, SHA-256 hashed) but
    kind-tagged ``external_llm``. ``ttl_hours`` is optional — an external endpoint is
    long-lived, so None means no expiry (the owner controls it via the on/off toggle and
    revoke instead)."""
    key = keys.generate_capability_key()
    expires_at = (
        datetime.now(UTC) + timedelta(hours=ttl_hours) if ttl_hours and ttl_hours > 0 else None
    )
    record = await repo.create_external_llm(keys.hash_token(key), label, expires_at)
    return key, record


async def authenticate_external_llm(repo: AuthRepo, key: str) -> PrincipalInfo | None:
    """Resolve an external-LLM bearer secret to its principal, or None. Kind-filtered so
    an owner / device / debug / share key presented here never authenticates; the repo
    also enforces ``revoked_at IS NULL`` (delete), ``suspended_at IS NULL`` (the off
    toggle), and a live expiry, and stamps ``last_used_at``. A disabled / revoked /
    lapsed / wrong-kind / empty key returns None — the proxy then refuses the call."""
    if not key:
        return None
    return await repo.find_active_external_llm_by_key_hash(keys.hash_token(key))


async def record_external_usage(
    repo: AuthRepo, session_id: str, in_tokens: int, out_tokens: int
) -> None:
    """Add one proxied call's token usage to an external session's cumulative counters."""
    await repo.add_external_usage(session_id, max(in_tokens, 0), max(out_tokens, 0))
