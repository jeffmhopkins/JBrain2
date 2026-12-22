"""In-memory AuthRepo for unit-testing auth flows without Postgres."""

import contextlib
import dataclasses
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import cast

from jbrain.agent.compact_override import CompactOverride
from jbrain.auth.service import (
    SESSION_KINDS,
    CapabilityToken,
    DeviceClass,
    ExternalSession,
    PrincipalInfo,
)
from jbrain.db.session import SessionContext
from jbrain.devices.repo import DeviceInfo, DeviceRole, DeviceScope
from jbrain.llm.engine_effort import EngineEfforts
from jbrain.llm.engine_effort import invalidate_cached as invalidate_engine_effort_cache
from jbrain.locations.pairing import CODE_TTL, RedeemedDevice
from jbrain.settings_store import (
    LLM_ENGINE_REPLAY_OFF_KEY,
    SqlSettingsStore,
    parse_chat_retention,
)


@dataclass
class FakePrincipal:
    id: str
    kind: str
    key_hash: str
    label: str
    revoked: bool = False
    subject_id: str = ""
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    expires_at: datetime | None = None
    last_used_at: datetime | None = None
    suspended_at: datetime | None = None
    jcode_session_id: str = ""
    redeemed_at: datetime | None = None
    ext_in_tokens: int = 0
    ext_out_tokens: int = 0
    ext_requests: int = 0
    # The device subject's `subjects.device_role`: None for a phone, 'jpet'/'display' for a
    # flashed panel. Lives on the principal here because the fake has no subjects table.
    device_role: str | None = None


@dataclass
class FakeSession:
    principal_id: str
    token_hash: str
    label: str
    revoked: bool = False
    # The owner-tunnel phone a session is bound to (FakeAuthRepo.device_keys maps it).
    device_id: str | None = None


@dataclass
class FakeAuthRepo:
    principals: list[FakePrincipal] = field(default_factory=list)
    sessions: list[FakeSession] = field(default_factory=list)
    # Lookups that stamped a session's last_seen_at (a write in the real repo).
    touches: int = 0
    # Owner-tunnel phones by id -> key hash, for bound sessions; a revoked phone is removed.
    device_keys: dict[str, str] = field(default_factory=dict)

    async def find_active_owner(self) -> PrincipalInfo | None:
        for p in self.principals:
            if p.kind == "owner" and not p.revoked:
                return _info(p)
        return None

    async def find_active_owner_by_key_hash(self, key_hash: str) -> PrincipalInfo | None:
        for p in self.principals:
            if p.key_hash == key_hash and p.kind == "owner" and not p.revoked:
                return _info(p)
        return None

    async def find_active_device_principal_by_key_hash(
        self, key_hash: str, device_class: DeviceClass | None = None
    ) -> PrincipalInfo | None:
        for p in self.principals:
            if p.key_hash == key_hash and p.kind == "device_key" and not p.revoked:
                if device_class == "phone" and p.device_role is not None:
                    continue
                if device_class == "panel" and p.device_role is None:
                    continue
                return _info(p)
        return None

    async def find_active_device_principal_by_id(self, principal_id: str) -> PrincipalInfo | None:
        for p in self.principals:
            if p.id == principal_id and p.kind == "device_key" and not p.revoked:
                return _info(p)
        return None

    async def create_session(
        self, principal_id: str, token_hash: str, label: str, *, device_id: str | None = None
    ) -> None:
        if device_id is not None:
            for s in self.sessions:
                if s.device_id == device_id:
                    s.revoked = True
        self.sessions.append(FakeSession(principal_id, token_hash, label, device_id=device_id))

    async def find_principal_by_session_token_hash(
        self, token_hash: str, *, device_key: str | None = None, touch: bool = True
    ) -> PrincipalInfo | None:
        now = datetime.now(UTC)
        if touch:
            self.touches += 1
        for s in self.sessions:
            bound = None if s.device_id is None else self.device_keys.get(s.device_id)
            bound_ok = (s.device_id is None and device_key is None) or (
                bound is not None and bound == device_key
            )
            if s.token_hash == token_hash and not s.revoked and bound_ok:
                for p in self.principals:
                    live = p.expires_at is None or p.expires_at > now
                    holder = p.kind in SESSION_KINDS
                    phone = p.kind != "device_key" or p.device_role is None
                    if p.id == s.principal_id and not p.revoked and live and holder and phone:
                        return _info(p)
        return None

    async def revoke_session(self, token_hash: str) -> None:
        for s in self.sessions:
            if s.token_hash == token_hash:
                s.revoked = True

    async def revoke_principals_of_kind(self, kind: str) -> None:
        for p in self.principals:
            if p.kind == kind:
                p.revoked = True

    async def create_principal(
        self, kind: str, key_hash: str, label: str, subject_id: str | None = None
    ) -> None:
        self.principals.append(
            FakePrincipal(str(uuid.uuid4()), kind, key_hash, label, subject_id=subject_id or "")
        )

    async def create_capability(
        self, key_hash: str, label: str, expires_at: datetime | None
    ) -> CapabilityToken:
        p = FakePrincipal(
            str(uuid.uuid4()), "capability_token", key_hash, label, expires_at=expires_at
        )
        self.principals.append(p)
        return _capability(p)

    async def find_active_capability_by_key_hash(self, key_hash: str) -> PrincipalInfo | None:
        now = datetime.now(UTC)
        for p in self.principals:
            live = p.expires_at is None or p.expires_at > now
            if (
                p.key_hash == key_hash
                and p.kind == "capability_token"
                and not p.revoked
                and p.suspended_at is None
                and live
            ):
                p.last_used_at = now
                return _info(p)
        return None

    async def find_lapsed_capability_expiry(self, key_hash: str) -> datetime | None:
        now = datetime.now(UTC)
        for p in self.principals:
            if (
                p.key_hash == key_hash
                and p.kind == "capability_token"
                and not p.revoked
                and p.suspended_at is None
                and p.expires_at is not None
                and p.expires_at <= now
            ):
                return p.expires_at
        return None

    async def has_active_capability(self) -> bool:
        now = datetime.now(UTC)
        return any(
            p.kind == "capability_token"
            and not p.revoked
            and p.suspended_at is None
            and (p.expires_at is None or p.expires_at > now)
            for p in self.principals
        )

    async def list_capabilities(self) -> list[CapabilityToken]:
        return [_capability(p) for p in self.principals if p.kind == "capability_token"]

    async def revoke_capability(self, capability_id: str) -> bool:
        for p in self.principals:
            if p.id == capability_id and p.kind == "capability_token" and not p.revoked:
                p.revoked = True
                return True
        return False

    async def suspend_capability(self, capability_id: str) -> bool:
        for p in self.principals:
            if (
                p.id == capability_id
                and p.kind == "capability_token"
                and not p.revoked
                and p.suspended_at is None
            ):
                p.suspended_at = datetime.now(UTC)
                return True
        return False

    async def resume_capability(self, capability_id: str) -> bool:
        for p in self.principals:
            if (
                p.id == capability_id
                and p.kind == "capability_token"
                and not p.revoked
                and p.suspended_at is not None
            ):
                p.suspended_at = None
                return True
        return False

    async def create_jcode_share(
        self, key_hash: str, label: str, session_id: str, expires_at: datetime
    ) -> CapabilityToken:
        p = FakePrincipal(
            str(uuid.uuid4()),
            "jcode_share_link",
            key_hash,
            label,
            expires_at=expires_at,
            jcode_session_id=session_id,
        )
        self.principals.append(p)
        return _capability(p)

    async def find_active_jcode_share_by_key_hash(self, key_hash: str) -> PrincipalInfo | None:
        now = datetime.now(UTC)
        for p in self.principals:
            live = p.expires_at is None or p.expires_at > now
            if p.key_hash == key_hash and p.kind == "jcode_share_link" and not p.revoked and live:
                p.last_used_at = now
                return _info(p)
        return None

    async def consume_jcode_share(self, key_hash: str) -> PrincipalInfo | None:
        now = datetime.now(UTC)
        for p in self.principals:
            live = p.expires_at is None or p.expires_at > now
            if (
                p.key_hash == key_hash
                and p.kind == "jcode_share_link"
                and not p.revoked
                and p.redeemed_at is None
                and live
            ):
                p.redeemed_at = now  # single-use: claimed, never claimable again
                return _info(p)
        return None

    async def list_jcode_shares(self, session_id: str) -> list[CapabilityToken]:
        return [
            _capability(p)
            for p in self.principals
            if p.kind == "jcode_share_link" and p.jcode_session_id == session_id and not p.revoked
        ]

    async def list_all_jcode_shares(self) -> list[tuple[CapabilityToken, str]]:
        now = datetime.now(UTC)
        return [
            (_capability(p), p.jcode_session_id or "")
            for p in self.principals
            if p.kind == "jcode_share_link"
            and not p.revoked
            and (p.expires_at is None or p.expires_at > now)
        ]

    async def jcode_share_session(self, share_id: str) -> str | None:
        for p in self.principals:
            if p.id == share_id and p.kind == "jcode_share_link" and not p.revoked:
                return p.jcode_session_id
        return None

    async def revoke_jcode_share(self, share_id: str, session_id: str) -> bool:
        for p in self.principals:
            if (
                p.id == share_id
                and p.kind == "jcode_share_link"
                and p.jcode_session_id == session_id
                and not p.revoked
            ):
                p.revoked = True
                return True
        return False

    async def create_external_llm(
        self, key_hash: str, label: str, expires_at: datetime | None
    ) -> ExternalSession:
        p = FakePrincipal(str(uuid.uuid4()), "external_llm", key_hash, label, expires_at=expires_at)
        self.principals.append(p)
        return _external(p)

    async def find_active_external_llm_by_key_hash(self, key_hash: str) -> PrincipalInfo | None:
        now = datetime.now(UTC)
        for p in self.principals:
            live = p.expires_at is None or p.expires_at > now
            if (
                p.key_hash == key_hash
                and p.kind == "external_llm"
                and not p.revoked
                and p.suspended_at is None
                and live
            ):
                p.last_used_at = now
                return _info(p)
        return None

    async def list_external_llm(self) -> list[ExternalSession]:
        return [_external(p) for p in self.principals if p.kind == "external_llm" and not p.revoked]

    async def set_external_llm_enabled(self, session_id: str, enabled: bool) -> bool:
        for p in self.principals:
            if p.id == session_id and p.kind == "external_llm" and not p.revoked:
                p.suspended_at = None if enabled else datetime.now(UTC)
                return True
        return False

    async def revoke_external_llm(self, session_id: str) -> bool:
        for p in self.principals:
            if p.id == session_id and p.kind == "external_llm" and not p.revoked:
                p.revoked = True
                return True
        return False

    async def add_external_usage(self, session_id: str, in_tokens: int, out_tokens: int) -> None:
        for p in self.principals:
            if p.id == session_id and p.kind == "external_llm":
                p.ext_in_tokens += in_tokens
                p.ext_out_tokens += out_tokens
                p.ext_requests += 1
                return


def _info(p: FakePrincipal) -> PrincipalInfo:
    return PrincipalInfo(
        id=p.id,
        kind=p.kind,
        label=p.label,
        subject_id=p.subject_id,
        jcode_session_id=p.jcode_session_id,
        expires_at=p.expires_at,
    )


def _capability(p: FakePrincipal) -> CapabilityToken:
    return CapabilityToken(
        id=p.id,
        label=p.label,
        created_at=p.created_at,
        expires_at=p.expires_at,
        last_used_at=p.last_used_at,
        revoked_at=p.created_at if p.revoked else None,
        suspended_at=p.suspended_at,
        redeemed_at=p.redeemed_at,
    )


def _external(p: FakePrincipal) -> ExternalSession:
    return ExternalSession(
        id=p.id,
        label=p.label,
        enabled=p.suspended_at is None,
        created_at=p.created_at,
        expires_at=p.expires_at,
        last_used_at=p.last_used_at,
        in_tokens=p.ext_in_tokens,
        out_tokens=p.ext_out_tokens,
        requests=p.ext_requests,
    )


@dataclass
class FakeViewScopeRepo:
    """In-memory view-scope: the (viewer_subject, target_subject) pairs allowed to see."""

    allowed: set[tuple[str, str]] = field(default_factory=set)

    async def may_view(self, viewer_subject_id: str, target_subject_id: str) -> bool:
        return bool(viewer_subject_id) and (viewer_subject_id, target_subject_id) in self.allowed


@dataclass
class FakePairingRepo:
    """In-memory pairing repo: records mints and redeems configured codes."""

    minted: list[tuple[str, int]] = field(default_factory=list)  # (label, monitoring)
    targets: list[str | None] = field(default_factory=list)  # per-mint re-pair subject_id
    redeemable: dict[str, RedeemedDevice] = field(default_factory=dict)  # code -> device

    async def mint_code(
        self,
        ctx: SessionContext,
        *,
        label: str,
        monitoring: int,
        subject_id: str | None = None,
        ttl: timedelta = CODE_TTL,
    ) -> tuple[str, datetime]:
        self.minted.append((label, monitoring))
        self.targets.append(subject_id)
        return "fake-code", datetime.now(UTC) + ttl

    async def redeem(self, code: str) -> RedeemedDevice | None:
        return self.redeemable.get(code)


@dataclass
class FakeDeviceRepo:
    """In-memory DeviceRepo for unit-testing device provisioning without Postgres."""

    devices: list[DeviceInfo] = field(default_factory=list)
    key_hashes: dict[str, str] = field(default_factory=dict)  # device id -> active key hash

    async def provision(
        self,
        ctx: SessionContext,
        *,
        label: str,
        key_hash: str,
        device_role: DeviceRole | None = None,
    ) -> DeviceInfo:
        device = DeviceInfo(
            id=str(uuid.uuid4()),
            label=label,
            created_at=datetime.now(UTC),
            revoked=False,
            device_role=device_role,
        )
        self.devices.append(device)
        self.key_hashes[device.id] = key_hash
        return device

    async def list(
        self, ctx: SessionContext, *, scope: DeviceScope = "all"
    ) -> Sequence[DeviceInfo]:
        if scope == "phones":
            return [d for d in self.devices if d.device_role is None]
        if scope == "endpoints":
            return [d for d in self.devices if d.device_role is not None]
        return list(self.devices)

    async def reflash(
        self, ctx: SessionContext, *, label: str, device_role: DeviceRole, key_hash: str
    ) -> DeviceInfo | None:
        match = [d for d in self.devices if d.label == label and d.device_role == device_role]
        if not match:
            return None
        keep = match[0]
        for i, d in enumerate(self.devices):
            if d.label == label and d.device_role == device_role:
                self.devices[i] = dataclasses.replace(d, revoked=d.id != keep.id)
                if d.id != keep.id:
                    self.key_hashes.pop(d.id, None)
        self.key_hashes[keep.id] = key_hash
        return dataclasses.replace(keep, revoked=False)

    async def rotate(self, ctx: SessionContext, device_id: str, key_hash: str) -> bool:
        if not any(d.id == device_id for d in self.devices):
            return False
        self.key_hashes[device_id] = key_hash
        return True

    async def revoke(self, ctx: SessionContext, device_id: str) -> bool:
        for i, d in enumerate(self.devices):
            if d.id == device_id:
                self.devices[i] = dataclasses.replace(d, revoked=True)
                self.key_hashes.pop(device_id, None)
                return True
        return False

    async def rename(self, ctx: SessionContext, device_id: str, label: str) -> bool:
        for i, d in enumerate(self.devices):
            if d.id == device_id:
                self.devices[i] = dataclasses.replace(d, label=label)
                return True
        return False

    async def delete(self, ctx: SessionContext, device_id: str) -> bool:
        for i, d in enumerate(self.devices):
            if d.id == device_id:
                del self.devices[i]
                self.key_hashes.pop(device_id, None)
                return True
        return False


@dataclass
class FakeSettingsStore:
    """In-memory app.settings: the same default semantics as the SQL store."""

    values: dict[str, object] = field(default_factory=dict)
    # app.llm_engine_effort, which is its own table rather than a settings key.
    engine_effort_rows: dict[tuple[str, str, str], str] = field(default_factory=dict)

    async def llm_engine_efforts(self, ctx: object) -> EngineEfforts:
        return EngineEfforts(
            dict(self.engine_effort_rows), replay_off=await self.llm_engine_replay_off(ctx)
        )

    async def llm_engine_replay_off(self, ctx: object) -> frozenset[str]:
        value = self.values.get(LLM_ENGINE_REPLAY_OFF_KEY, [])
        if not isinstance(value, list):
            return frozenset()
        return frozenset(v for v in cast(list[object], value) if isinstance(v, str))

    async def set_llm_engine_replay(self, ctx: object, engine: str, on: bool) -> None:
        off = set(await self.llm_engine_replay_off(ctx))
        if on:
            off.discard(engine)
        else:
            off.add(engine)
        self.values[LLM_ENGINE_REPLAY_OFF_KEY] = sorted(off)
        invalidate_engine_effort_cache()

    async def set_llm_engine_efforts(
        self, ctx: object, changes: dict[tuple[str, str, str], str | None]
    ) -> None:
        for row, effort in changes.items():
            if effort is None:
                self.engine_effort_rows.pop(row, None)
            else:
                self.engine_effort_rows[row] = effort
        invalidate_engine_effort_cache()

    async def get(self, ctx: object, key: str, default: object = None) -> object:
        return self.values.get(key, default)

    async def upsert(self, ctx: object, key: str, value: object) -> None:
        self.values[key] = value

    async def owner_callsign(self, ctx: object) -> str | None:
        call = self.values.get("owner_callsign")
        return call.strip().upper() if isinstance(call, str) and call.strip() else None

    async def minecraft_gamertag(self, ctx: object) -> str | None:
        tag = self.values.get("minecraft_gamertag")
        return tag.strip() if isinstance(tag, str) and tag.strip() else None

    async def image_analysis_mode(self, ctx: object) -> str:
        mode = self.values.get("image_analysis_mode", "full")
        return mode if mode in ("full", "ocr") else "full"

    async def tavily_enabled(self, ctx: object) -> bool:
        return self.values.get("tavily_enabled", True) is True

    async def tavily_api_key(self, ctx: object) -> str:
        raw = self.values.get("tavily_api_key", "")
        return raw if isinstance(raw, str) else ""

    async def set_tavily_enabled(self, ctx: object, enabled: bool) -> None:
        self.values["tavily_enabled"] = bool(enabled)

    async def set_tavily_api_key(self, ctx: object, api_key: str) -> None:
        self.values["tavily_api_key"] = api_key

    async def tavily_health(self, ctx: object) -> object:
        return self.values.get("tavily_health")

    async def set_tavily_health(self, ctx: object, record: dict[str, str]) -> None:
        self.values["tavily_health"] = record

    async def brave_enabled(self, ctx: object) -> bool:
        return self.values.get("brave_enabled", True) is True

    async def set_brave_enabled(self, ctx: object, enabled: bool) -> None:
        self.values["brave_enabled"] = bool(enabled)

    async def brave_api_key(self, ctx: object) -> str:
        raw = self.values.get("brave_api_key", "")
        return raw if isinstance(raw, str) else ""

    async def set_brave_api_key(self, ctx: object, api_key: str) -> None:
        self.values["brave_api_key"] = api_key

    async def brave_monthly_budget(self, ctx: object) -> int:
        raw = self.values.get("brave_monthly_budget", 900)
        if isinstance(raw, bool) or not isinstance(raw, int):
            return 900
        return raw if 1 <= raw <= 100_000 else 900

    async def set_brave_monthly_budget(self, ctx: object, budget: int) -> None:
        self.values["brave_monthly_budget"] = int(budget)

    async def brave_usage(self, ctx: object) -> object:
        return self.values.get("brave_usage")

    async def set_brave_usage(self, ctx: object, record: dict[str, object]) -> None:
        self.values["brave_usage"] = record

    async def brave_last_error(self, ctx: object) -> object:
        return self.values.get("brave_last_error")

    async def set_brave_last_error(self, ctx: object, record: dict[str, str]) -> None:
        self.values["brave_last_error"] = record

    async def moltbook_api_key(self, ctx: object) -> str:
        raw = self.values.get("moltbook_api_key", "")
        return raw if isinstance(raw, str) else ""

    async def moltbook_handle(self, ctx: object) -> str:
        raw = self.values.get("moltbook_handle", "")
        return raw if isinstance(raw, str) else ""

    async def moltbook_autonomy(self, ctx: object) -> bool:
        return self.values.get("moltbook_autonomy", False) is True

    async def moltbook_killed(self, ctx: object) -> bool:
        return self.values.get("moltbook_killed", False) is True

    async def moltbook_disclosure(self, ctx: object) -> str:
        raw = self.values.get(
            "moltbook_disclosure",
            "Autonomous experiment; one hour a night; my human reads the logs.",
        )
        return raw if isinstance(raw, str) and raw.strip() else "Autonomous experiment."

    async def set_moltbook_api_key(self, ctx: object, api_key: str) -> None:
        self.values["moltbook_api_key"] = api_key

    async def set_moltbook_handle(self, ctx: object, handle: str) -> None:
        self.values["moltbook_handle"] = handle

    async def set_moltbook_autonomy(self, ctx: object, on: bool) -> None:
        self.values["moltbook_autonomy"] = bool(on)

    async def set_moltbook_killed(self, ctx: object, killed: bool) -> None:
        self.values["moltbook_killed"] = bool(killed)

    async def set_moltbook_disclosure(self, ctx: object, line: str) -> None:
        self.values["moltbook_disclosure"] = line

    async def moltbook_advisory_note(self, ctx: object) -> str:
        raw = self.values.get("moltbook_advisory_note", "")
        return raw if isinstance(raw, str) else ""

    async def set_moltbook_advisory_note(self, ctx: object, note: str) -> None:
        self.values["moltbook_advisory_note"] = note

    async def moltbook_night_deadline(self, ctx: object) -> str:
        raw = self.values.get("moltbook_night_deadline", "")
        return raw if isinstance(raw, str) else ""

    async def set_moltbook_night_deadline(self, ctx: object, iso: str) -> None:
        self.values["moltbook_night_deadline"] = iso

    async def moltbook_last_night(self, ctx: object) -> str:
        raw = self.values.get("moltbook_last_night", "")
        return raw if isinstance(raw, str) else ""

    async def set_moltbook_last_night(self, ctx: object, iso_date: str) -> None:
        self.values["moltbook_last_night"] = iso_date

    async def moltbook_drip_last_swept(self, ctx: object) -> str:
        raw = self.values.get("moltbook_drip_last_swept", "")
        return raw if isinstance(raw, str) else ""

    async def set_moltbook_drip_last_swept(self, ctx: object, iso: str) -> None:
        self.values["moltbook_drip_last_swept"] = iso

    async def moltbook_last_digest(self, ctx: object) -> str:
        raw = self.values.get("moltbook_last_digest", "")
        return raw if isinstance(raw, str) else ""

    async def set_moltbook_last_digest(self, ctx: object, iso_date: str) -> None:
        self.values["moltbook_last_digest"] = iso_date

    async def moltbook_night_enabled(self, ctx: object) -> bool:
        return self.values.get("moltbook_night_enabled", True) is True

    async def set_moltbook_night_enabled(self, ctx: object, on: bool) -> None:
        self.values["moltbook_night_enabled"] = bool(on)

    async def moltbook_night_hour(self, ctx: object) -> int:
        raw = self.values.get("moltbook_night_hour", 3)
        try:
            return max(0, min(23, int(str(raw))))
        except (TypeError, ValueError):
            return 3

    async def set_moltbook_night_hour(self, ctx: object, hour: int) -> None:
        self.values["moltbook_night_hour"] = max(0, min(23, int(hour)))

    async def code_mode_hold_names(self, ctx: object) -> frozenset[str]:
        raw = self.values.get("code_mode_hold_name", [])
        if not isinstance(raw, list):
            return frozenset()
        return frozenset(x for x in raw if isinstance(x, str) and x)

    async def set_code_mode_hold_names(self, ctx: object, served_models: Sequence[str]) -> None:
        self.values["code_mode_hold_name"] = sorted({m for m in served_models if m})

    async def night_hold_names(self, ctx: object) -> frozenset[str]:
        raw = self.values.get("jmolt_night_hold_name", [])
        if not isinstance(raw, list):
            return frozenset()
        return frozenset(x for x in raw if isinstance(x, str) and x)

    async def set_night_hold_names(self, ctx: object, served_models: Sequence[str]) -> None:
        self.values["jmolt_night_hold_name"] = sorted({m for m in served_models if m})

    async def render_hold_names(self, ctx: object) -> frozenset[str]:
        raw = self.values.get("render_hold_until")
        if isinstance(raw, bool) or not isinstance(raw, int | float) or raw <= time.time():
            return frozenset()
        return frozenset({"music-render"})

    async def set_render_hold(self, ctx: object, until: float | None) -> None:
        self.values["render_hold_until"] = until

    async def load_hold_names(self, ctx: object) -> frozenset[str]:
        return await self.code_mode_hold_names(ctx) | await self.render_hold_names(ctx)

    async def box_hold_names(self, ctx: object) -> frozenset[str]:
        return (
            await self.code_mode_hold_names(ctx)
            | await self.night_hold_names(ctx)
            | await self.render_hold_names(ctx)
        )

    async def mark_growbot_awake(self, ctx: object, now: float | None = None) -> None:
        marks = self.values.get("growbot_awake_marks", 0)
        self.values["growbot_awake_marks"] = (marks if isinstance(marks, int) else 0) + 1

    async def moltbook_account_state(self, ctx: object) -> str:
        raw = self.values.get("moltbook_account_state", "ok")
        return raw if isinstance(raw, str) and raw.strip() else "ok"

    async def set_moltbook_account_state(self, ctx: object, state: str) -> None:
        self.values["moltbook_account_state"] = state

    async def moltbook_integrity_last_pass(self, ctx: object) -> str:
        raw = self.values.get("moltbook_integrity_last_pass", "")
        return raw if isinstance(raw, str) else ""

    async def set_moltbook_integrity_last_pass(self, ctx: object, when: str) -> None:
        self.values["moltbook_integrity_last_pass"] = when

    async def moltbook_verify_fail_streak(self, ctx: object) -> int:
        raw = self.values.get("moltbook_verify_fail_streak", 0)
        return raw if isinstance(raw, int) else 0

    async def set_moltbook_verify_fail_streak(self, ctx: object, n: int) -> None:
        self.values["moltbook_verify_fail_streak"] = int(n)

    async def jcode_model(self, ctx: object) -> str:
        raw = self.values.get("jcode_model", "")
        return raw if isinstance(raw, str) else ""

    async def set_jcode_model(self, ctx: object, model_id: str) -> str:
        self.values["jcode_model"] = model_id
        return model_id

    async def jcode_planner_model(self, ctx: object) -> str:
        raw = self.values.get("jcode_planner_model", "")
        return raw if isinstance(raw, str) else ""

    async def set_jcode_planner_model(self, ctx: object, model_id: str) -> str:
        self.values["jcode_planner_model"] = model_id
        return model_id

    async def workflow_dispatch_mode(self, ctx: object) -> str:
        mode = self.values.get("workflow_dispatch_mode", "shadow")
        return mode if mode in ("shadow", "live", "off") else "shadow"

    async def owner_timezone(self, ctx: object) -> str | None:
        from jbrain.settings_store import is_valid_timezone

        tz = self.values.get("owner_timezone")
        return tz if isinstance(tz, str) and is_valid_timezone(tz) else None

    async def gmail_credentials(self, ctx: object) -> tuple[str, str, str]:
        return (
            str(self.values.get("gmail_client_id", "") or ""),
            str(self.values.get("gmail_client_secret", "") or ""),
            str(self.values.get("gmail_refresh_token", "") or ""),
        )

    async def set_gmail_credentials(
        self,
        ctx: object,
        *,
        client_id: str | None = None,
        client_secret: str | None = None,
        refresh_token: str | None = None,
    ) -> None:
        if client_id is not None:
            self.values["gmail_client_id"] = client_id
        if client_secret is not None:
            self.values["gmail_client_secret"] = client_secret
        if refresh_token is not None:
            self.values["gmail_refresh_token"] = refresh_token

    async def reflexion_buffer_retry(self, ctx: object) -> bool:
        return self.values.get("reflexion_buffer_retry", False) is True

    async def growbot_priority(self, ctx: object) -> bool:
        return self.values.get("growbot_priority", True) is not False

    async def chat_retention_default(self, ctx: object) -> tuple[int | None, str]:
        return parse_chat_retention(self.values.get("chat_retention_default"))

    async def plans_auto_approve(self, ctx: object) -> bool:
        return self.values.get("plans_auto_approve", False) is True

    async def brain_llm_stream(self, ctx: object) -> bool:
        return self.values.get("brain_llm_stream", False) is True

    async def browse_loop(self, ctx: object) -> str:
        raw = self.values.get("browse_loop", "fast")
        return raw if raw in ("fast", "b1") else "fast"

    async def brain_read_aloud(self, ctx: object) -> bool:
        return self.values.get("brain_read_aloud", False) is True

    async def brain_answer_voice(self, ctx: object) -> str:
        raw = self.values.get("brain_answer_voice", "kokoro-af_heart")
        return raw if isinstance(raw, str) and raw else "kokoro-af_heart"

    async def brain_read_aloud_engine(self, ctx: object) -> str:
        raw = self.values.get("brain_read_aloud_engine", "piper")
        return raw if raw in ("piper", "native") else "piper"

    async def stt_engine(self, ctx: object) -> str:
        raw = self.values.get("stt_engine", "parakeet")
        return raw if raw in ("parakeet", "whisper") else "parakeet"

    async def brain_answer_speed(self, ctx: object) -> float:
        try:
            val = float(self.values.get("brain_answer_speed", 1.0))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return 1.0
        return max(0.5, min(2.0, val))

    async def brain_answer_pitch(self, ctx: object) -> float:
        try:
            val = float(self.values.get("brain_answer_pitch", 0.0))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return 0.0
        return max(-12.0, min(12.0, val))

    async def brain_answer_chorus(self, ctx: object) -> bool:
        return self.values.get("brain_answer_chorus", False) is True

    async def brain_answer_robot(self, ctx: object) -> bool:
        return self.values.get("brain_answer_robot", False) is True

    async def local_llm_auto_update(self, ctx: object) -> bool:
        # Default ON; only an explicit false turns it off (mirrors the SQL store).
        return self.values.get("local_llm_auto_update", True) is not False

    async def base_image_refresh(self, ctx: object) -> bool:
        # Default ON; only an explicit false turns it off (mirrors the SQL store).
        return self.values.get("base_image_refresh", True) is not False

    async def local_llm_patch_restore_checkpoint(self, ctx: object) -> bool:
        # Default OFF; only an explicit true turns it on (mirrors the SQL store).
        return self.values.get("local_llm_patch_restore_checkpoint", False) is True

    async def llm_kv_prefix_budget_gb(self, ctx: object) -> int:
        stored = self.values.get("llm_kv_prefix_budget_gb", 100)
        return stored if isinstance(stored, int) and 1 <= stored <= 500 else 100

    async def set_llm_kv_prefix_budget_gb(self, ctx: object, gb: int) -> int:
        self.values["llm_kv_prefix_budget_gb"] = gb
        return gb

    async def llm_kv_conversation_cache(self, ctx: object) -> bool:
        # Default ON when unset; anything but a real True reads as off (mirrors the SQL store).
        return self.values.get("llm_kv_conversation_cache", True) is True

    async def image_keep_warm_s(self, ctx: object) -> int:
        # The real bounds check, run over this fake's `get`.
        return await SqlSettingsStore.image_keep_warm_s(self, ctx)  # type: ignore[arg-type]

    async def set_image_keep_warm_s(self, ctx: object, seconds: int) -> int:
        self.values["image_keep_warm_s"] = seconds
        return seconds

    async def gen_models_off(self, ctx: object) -> frozenset[str]:
        # The real parse and update, run over this fake's `get` and `upsert`.
        return await SqlSettingsStore.gen_models_off(self, ctx)  # type: ignore[arg-type]

    async def set_gen_model_off(self, ctx: object, model_id: str, off: bool) -> frozenset[str]:
        # The SQL store does this in one statement; in memory there is no race to close.
        now = set(await self.gen_models_off(ctx))
        if off:
            now.add(model_id)
        else:
            now.discard(model_id)
        self.values["gen_models_off"] = sorted(now)
        return frozenset(now)

    async def llm_slot_idle_timeout_min(self, ctx: object) -> int:
        stored = self.values.get("llm_slot_idle_timeout_min", 720)
        return stored if isinstance(stored, int) and 360 <= stored <= 1440 else 720

    async def set_llm_slot_idle_timeout_min(self, ctx: object, minutes: int) -> int:
        self.values["llm_slot_idle_timeout_min"] = minutes
        return minutes

    async def llm_compact_override(self, ctx: object) -> CompactOverride:
        def level(key: str) -> int | None:
            v = self.values.get(key)
            ok = isinstance(v, int) and not isinstance(v, bool) and 131_072 <= v <= 4_194_304
            return v if ok else None  # type: ignore[return-value]

        return CompactOverride(
            suggest=level("llm_compact_suggest_tokens"), force=level("llm_compact_force_tokens")
        )

    async def set_llm_compact_level(self, ctx: object, key: str, tokens: int) -> None:
        self.values[key] = tokens

    async def llm_kv_conversation_excluded(self, ctx: object) -> frozenset[str]:
        stored = self.values.get("llm_kv_conversation_excluded_sessions", [])
        return frozenset(stored) if isinstance(stored, list) else frozenset({"*"})

    async def exclude_llm_kv_conversation(self, ctx: object, session_id: str) -> None:
        stored = self.values.get("llm_kv_conversation_excluded_sessions", [])
        if not isinstance(stored, list):
            return  # already reads as everything excluded; never narrowed (mirrors the SQL)
        if session_id not in stored:
            self.values["llm_kv_conversation_excluded_sessions"] = [*stored, session_id]

    async def set_llm_kv_conversation_cache(self, ctx: object, on: bool) -> bool:
        self.values["llm_kv_conversation_cache"] = on
        return on

    async def pronunciation_lexicon(self, ctx: object) -> dict[str, str]:
        raw = self.values.get("pronunciation_lexicon", {})
        if not isinstance(raw, dict):
            return {}
        return {
            w.strip(): s.strip()
            for w, s in raw.items()
            if isinstance(w, str) and isinstance(s, str) and w.strip() and s.strip()
        }

    async def set_pronunciation_lexicon(
        self, ctx: object, lexicon: dict[str, str]
    ) -> dict[str, str]:
        # Store the SANITIZED map (mirrors the SQL store — it refuses to persist what it wouldn't
        # read back), so store.values reflects what a reader would see.
        self.values["pronunciation_lexicon"] = lexicon
        clean = await self.pronunciation_lexicon(ctx)
        self.values["pronunciation_lexicon"] = clean
        return clean

    async def llm_task_overrides(self, ctx: object) -> dict[str, dict[str, str]]:
        # Mirrors the SQL store's sanitizing read (drops malformed entries).
        raw = self.values.get("llm_task_overrides", {})
        if not isinstance(raw, dict):
            return {}
        clean: dict[str, dict[str, str]] = {}
        for task, entry in raw.items():
            if not isinstance(task, str) or not isinstance(entry, dict):
                continue
            sane: dict[str, str] = {}
            spec = entry.get("spec")
            if isinstance(spec, str) and spec:
                sane["spec"] = spec
            effort = entry.get("reasoning_effort")
            if effort in ("none", "low", "medium", "high"):
                sane["reasoning_effort"] = effort
            if sane:
                clean[task] = sane
        return clean

    async def llm_local_context_windows(self, ctx: object) -> dict[str, int]:
        raw = self.values.get("llm_local_context_windows", {})
        if not isinstance(raw, dict):
            return {}
        return {
            mid: win
            for mid, win in raw.items()
            if isinstance(mid, str)
            and isinstance(win, int)
            and not isinstance(win, bool)
            and win > 0
        }

    async def set_llm_local_context_window(
        self, ctx: object, *, model_id: str, window: int | None
    ) -> dict[str, int]:
        current = await self.llm_local_context_windows(ctx)
        if window is None:
            current.pop(model_id, None)
        else:
            current[model_id] = window
        self.values["llm_local_context_windows"] = current
        return current

    async def llm_local_parallel_slots(self, ctx: object) -> dict[str, int]:
        raw = self.values.get("llm_local_parallel_slots", {})
        if not isinstance(raw, dict):
            return {}
        return {
            mid: n
            for mid, n in raw.items()
            if isinstance(mid, str) and isinstance(n, int) and not isinstance(n, bool) and n >= 1
        }

    async def set_llm_local_parallel_slots(
        self, ctx: object, *, model_id: str, slots: int | None, default: int = 1
    ) -> dict[str, int]:
        current = await self.llm_local_parallel_slots(ctx)
        if slots is None or slots < 1 or slots == default:
            current.pop(model_id, None)
        else:
            current[model_id] = slots
        self.values["llm_local_parallel_slots"] = current
        return current

    async def llm_local_keep_loaded(self, ctx: object) -> set[str]:
        raw = self.values.get("llm_local_keep_loaded", [])
        if not isinstance(raw, list):
            return set()
        return {mid for mid in raw if isinstance(mid, str) and mid}

    async def set_llm_local_keep_loaded(
        self, ctx: object, *, model_id: str, keep: bool
    ) -> set[str]:
        current = await self.llm_local_keep_loaded(ctx)
        if keep:
            current.add(model_id)
        else:
            current.discard(model_id)
        self.values["llm_local_keep_loaded"] = sorted(current)
        return current

    async def llm_local_image_min_tokens(self, ctx: object) -> dict[str, int]:
        raw = self.values.get("llm_local_image_min_tokens", {})
        return dict(raw) if isinstance(raw, dict) else {}

    async def set_llm_local_image_min_tokens(
        self, ctx: object, *, model_id: str, tokens: int | None
    ) -> dict[str, int]:
        current = await self.llm_local_image_min_tokens(ctx)
        if tokens is None or tokens <= 0:
            current.pop(model_id, None)
        else:
            current[model_id] = tokens
        self.values["llm_local_image_min_tokens"] = current
        return current

    async def llm_local_kv_types(self, ctx: object) -> dict[str, str]:
        from jbrain.llm import local_catalog

        raw = self.values.get("llm_local_kv_types", {})
        if not isinstance(raw, dict):
            return {}
        out: dict[str, str] = {}
        for mid, kind in raw.items():
            model = local_catalog.get(mid) if isinstance(mid, str) else None
            if model is not None and isinstance(kind, str) and kind in model.kv_types:
                out[mid] = kind
        return out

    async def set_llm_local_kv_type(
        self, ctx: object, *, model_id: str, kv_type: str | None
    ) -> dict[str, str]:
        from jbrain.llm import local_catalog

        model = local_catalog.get(model_id)
        if model is None or not model.kv_types:
            raise ValueError(f"{model_id!r} has no K/V type setting")
        if kv_type is not None and kv_type not in model.kv_types:
            raise ValueError(f"{kv_type!r} is not one of {', '.join(model.kv_types)}")
        current = await self.llm_local_kv_types(ctx)
        if kv_type is None:
            current.pop(model_id, None)
        else:
            current[model_id] = kv_type
        self.values["llm_local_kv_types"] = current
        local_catalog.set_kv_type_selection(current)
        return current

    async def llm_local_cache_ram(self, ctx: object) -> dict[str, int]:
        from jbrain.llm import local_catalog

        raw = self.values.get("llm_local_cache_ram", {})
        out: dict[str, int] = {}
        for mid, gb in raw.items() if isinstance(raw, dict) else ():
            model = local_catalog.get(mid) if isinstance(mid, str) else None
            if model is not None and gb in model.cache_ram_choices:
                out[mid] = gb
        return out

    async def set_llm_local_cache_ram(
        self, ctx: object, *, model_id: str, gb: int | None
    ) -> dict[str, int]:
        from jbrain.llm import local_catalog

        model = local_catalog.get(model_id)
        if model is None or not model.cache_ram_choices:
            raise ValueError(f"{model_id!r} has no RAM cache setting")
        if gb is not None and gb not in model.cache_ram_choices:
            raise ValueError(f"{gb!r} is not one of {model.cache_ram_choices}")
        current = await self.llm_local_cache_ram(ctx)
        if gb is None:
            current.pop(model_id, None)
        else:
            current[model_id] = gb
        self.values["llm_local_cache_ram"] = current
        local_catalog.set_cache_ram_selection(current)
        return current

    async def llm_local_extra_args(self, ctx: object) -> dict[str, list[str]]:
        raw = self.values.get("llm_local_extra_args", {})
        if not isinstance(raw, dict):
            return {}
        return {
            mid: list(args)
            for mid, args in raw.items()
            if isinstance(mid, str) and isinstance(args, list) and args
        }

    async def set_llm_local_extra_args(
        self, ctx: object, *, model_id: str, args: list[str] | None
    ) -> dict[str, list[str]]:
        current = await self.llm_local_extra_args(ctx)
        if not args:
            current.pop(model_id, None)
        else:
            current[model_id] = list(args)
        self.values["llm_local_extra_args"] = current
        return current

    async def llm_local_free_ram_fraction(self, ctx: object) -> float | None:
        raw = self.values.get("llm_local_free_ram_fraction")
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            return None
        return float(raw) if 0.0 < raw < 1.0 else None

    async def set_llm_local_free_ram_fraction(
        self, ctx: object, fraction: float | None
    ) -> float | None:
        if fraction is None or isinstance(fraction, bool) or not (0.0 < fraction < 1.0):
            self.values["llm_local_free_ram_fraction"] = None
            return None
        self.values["llm_local_free_ram_fraction"] = float(fraction)
        return float(fraction)

    async def llm_local_auto_restore(self, ctx: object) -> bool:
        return self.values.get("llm_local_auto_restore", True) is not False

    async def set_llm_local_auto_restore(self, ctx: object, enabled: bool) -> bool:
        clean = bool(enabled)
        self.values["llm_local_auto_restore"] = clean
        return clean

    async def llm_local_unavailable(self, ctx: object) -> list[str]:
        raw = self.values.get("llm_local_unavailable", [])
        if not isinstance(raw, list):
            return []
        seen: set[str] = set()
        out: list[str] = []
        for mid in raw:
            if isinstance(mid, str) and mid not in seen:
                seen.add(mid)
                out.append(mid)
        return out

    async def set_llm_local_unavailable(self, ctx: object, ids: list[str]) -> list[str]:
        seen: set[str] = set()
        clean: list[str] = []
        for mid in ids:
            if isinstance(mid, str) and mid not in seen:
                seen.add(mid)
                clean.append(mid)
        self.values["llm_local_unavailable"] = clean
        return clean

    async def llm_local_provision_requested(self, ctx: object) -> list[str]:
        raw = self.values.get("llm_local_provision_requested", [])
        if not isinstance(raw, list):
            return []
        seen: set[str] = set()
        out: list[str] = []
        for mid in raw:
            if isinstance(mid, str) and mid not in seen:
                seen.add(mid)
                out.append(mid)
        return out

    async def set_llm_local_provision_requested(self, ctx: object, ids: list[str]) -> list[str]:
        seen: set[str] = set()
        clean: list[str] = []
        for mid in ids:
            if isinstance(mid, str) and mid not in seen:
                seen.add(mid)
                clean.append(mid)
        self.values["llm_local_provision_requested"] = clean
        return clean

    async def llm_local_remove_requested(self, ctx: object) -> list[str]:
        raw = self.values.get("llm_local_remove_requested", [])
        if not isinstance(raw, list):
            return []
        seen: set[str] = set()
        out: list[str] = []
        for mid in raw:
            if isinstance(mid, str) and mid not in seen:
                seen.add(mid)
                out.append(mid)
        return out

    async def set_llm_local_remove_requested(self, ctx: object, ids: list[str]) -> list[str]:
        seen: set[str] = set()
        clean: list[str] = []
        for mid in ids:
            if isinstance(mid, str) and mid not in seen:
                seen.add(mid)
                clean.append(mid)
        self.values["llm_local_remove_requested"] = clean
        return clean

    async def llm_local_engine(self, ctx: object) -> str:
        from jbrain.llm.engine import selectable

        return selectable(self.values.get("llm_local_engine"))

    async def set_llm_local_engine(self, ctx: object, engine: str) -> str:
        from jbrain.llm.engine import selectable

        clean = selectable(engine)
        self.values["llm_local_engine"] = clean
        return clean

    async def llm_local_engine_effective(self, ctx: object) -> str:
        from jbrain.llm import local_catalog
        from jbrain.llm.engine import selectable

        # Mirrors the real store: every effective-engine read stamps the flash selection, which
        # is how a process that never wrote it (the worker) learns it.
        local_catalog.set_flash_selection(await self.llm_local_flash_model(ctx))
        local_catalog.set_gufo_selection(await self.llm_local_gufo_model(ctx))
        local_catalog.set_kv_type_selection(await self.llm_local_kv_types(ctx))
        local_catalog.set_cache_ram_selection(await self.llm_local_cache_ram(ctx))
        return selectable(self.values.get("llm_local_engine_effective"))

    async def set_llm_local_engine_effective(
        self, ctx: object, engine: str, *, reason: str | None = None
    ) -> str:
        from datetime import UTC, datetime

        from jbrain.llm.engine import invalidate_cached, selectable

        clean = selectable(engine)
        meta = await self.llm_local_engine_effective_meta(ctx)
        since = meta.get("since")
        if self.values.get("llm_local_engine_effective") != clean or not isinstance(since, str):
            since = datetime.now(UTC).isoformat()
        self.values["llm_local_engine_effective"] = clean
        self.values["llm_local_engine_effective_meta"] = {"since": since, "reason": reason}
        invalidate_cached()
        return clean

    async def llm_local_flash_model(self, ctx: object) -> str:
        from jbrain.llm import local_catalog

        raw = self.values.get("llm_local_flash_model")
        model = local_catalog.flash_model(raw if isinstance(raw, str) else "")
        return model.id if model is not None else ""

    async def set_llm_local_flash_model(self, ctx: object, model_id: str) -> str:
        from jbrain.llm import local_catalog

        model = local_catalog.flash_model(model_id)
        if model is None or model.id != model_id:
            raise ValueError(f"{model_id!r} is not a Flash-engine model")
        self.values["llm_local_flash_model"] = model.id
        local_catalog.set_flash_selection(model.id)
        return model.id

    async def llm_local_gufo_model(self, ctx: object) -> str:
        from jbrain.llm import local_catalog

        raw = self.values.get("llm_local_gufo_model")
        model = local_catalog.gufo_model(raw if isinstance(raw, str) else "")
        return model.id if model is not None else ""

    async def set_llm_local_gufo_model(self, ctx: object, model_id: str) -> str:
        from jbrain.llm import local_catalog

        model = local_catalog.gufo_model(model_id)
        if model is None or model.id != model_id:
            raise ValueError(f"{model_id!r} is not a Gufo-engine model")
        self.values["llm_local_gufo_model"] = model.id
        local_catalog.set_gufo_selection(model.id)
        return model.id

    async def llm_local_engine_model(self, ctx: object, engine: str) -> str | None:
        if engine == "gufo":
            return await self.llm_local_gufo_model(ctx)
        if engine == "flash-next":
            return await self.llm_local_flash_model(ctx)
        return None

    async def set_llm_local_engine_model(self, ctx: object, engine: str, model_id: str) -> str:
        if engine == "gufo":
            return await self.set_llm_local_gufo_model(ctx, model_id)
        if engine == "flash-next":
            return await self.set_llm_local_flash_model(ctx, model_id)
        raise ValueError(f"the {engine} engine serves a roster, not one model")

    async def llm_local_engine_effective_meta(self, ctx: object) -> dict[str, object]:
        value = self.values.get("llm_local_engine_effective_meta")
        return dict(value) if isinstance(value, dict) else {}

    async def llm_local_admission(self, ctx: object) -> object:
        return self.values.get("llm_local_admission")

    async def set_llm_local_admission(self, ctx: object, row: dict[str, object]) -> None:
        self.values["llm_local_admission"] = dict(row)

    async def llm_local_engine_switch(self, ctx: object) -> dict[str, object] | None:
        value = self.values.get("llm_local_engine_switch")
        return dict(value) if isinstance(value, dict) else None

    async def set_llm_local_engine_switch(self, ctx: object, status: dict[str, object]) -> None:
        self.values["llm_local_engine_switch"] = dict(status)


class FakeLocalGateway:
    """In-memory stand-in for the llama-swap admin client (LocalGatewayClient)."""

    def __init__(
        self,
        running: set[str] | None = None,
        *,
        fail_unload: bool = False,
        fail_load: bool = False,
        fail_logs: bool = False,
        logs_text: str = "",
        fail_props: bool = False,
        props_payload: dict[str, object] | None = None,
    ) -> None:
        self._running = set(running or ())
        self.fail_unload = fail_unload
        self.fail_load = fail_load
        self.fail_logs = fail_logs
        self.logs_text = logs_text
        self.fail_props = fail_props
        self.props_payload = props_payload or {}
        self.fail_metrics = False
        self.metrics_text = ""
        self.metrics_readings: list[str] = []
        self.unloaded: list[str] = []
        self.loaded: list[str] = []
        # The prompt size the fake's warm "measured" — what after_warm receives.
        self.warm_prompt_tokens: int = 28_000
        # The persona system prompt each load() was asked to prime the warm-up with
        # (None when unset), so a test can assert the manual Load primes the cache.
        self.warmed_system: list[str | None] = []
        # The tool schemas each load() was asked to prime alongside the persona (None when
        # unset), so a test can assert the prime carries tools, not just the persona.
        self.warmed_tools: list[list[dict[str, object]] | None] = []
        # What /running would report as each model's state. Only set by tests that care;
        # an unset model reads as "" (unknown), matching the real client for a build that
        # reports no state.
        self.states: dict[str, str] = {}

    def state_of(self, served_model: str) -> str:
        return self.states.get(served_model, "")

    async def running(self) -> set[str]:
        return set(self._running)

    async def unload(self, served_model: str) -> None:
        from jbrain.llm.local_gateway import LocalGatewayError

        if self.fail_unload:
            raise LocalGatewayError("simulated gateway failure")
        self.unloaded.append(served_model)
        self._running.discard(served_model)

    async def load(
        self,
        served_model: str,
        *,
        warm_system: str | None = None,
        warm_tools: list[dict[str, object]] | None = None,
        warm_reasoning_effort: str | None = None,
        before_warm=None,
        after_warm=None,
    ) -> None:
        from jbrain.llm.local_gateway import LocalGatewayError

        # Mirror the real gateway: the restore hook runs ahead of the warm, best-effort.
        if before_warm is not None:
            with contextlib.suppress(Exception):
                await before_warm()

        if self.fail_load:
            raise LocalGatewayError("simulated gateway failure")
        self.loaded.append(served_model)
        self.warmed_system.append(warm_system)
        self.warmed_tools.append(warm_tools)
        self._running.add(served_model)
        # And the save hook runs after a successful warm, with the warm's prompt size.
        if after_warm is not None:
            with contextlib.suppress(Exception):
                await after_warm(self.warm_prompt_tokens)

    async def tail_logs(self) -> str:
        from jbrain.llm.local_gateway import LocalGatewayError

        if self.fail_logs:
            raise LocalGatewayError("simulated gateway failure")
        return self.logs_text

    async def props(self, served_model: str) -> dict[str, object]:
        from jbrain.llm.local_gateway import LocalGatewayError

        if self.fail_props:
            raise LocalGatewayError("simulated gateway failure")
        return dict(self.props_payload)

    async def metrics(self, served_model: str) -> str:
        """llama-server's Prometheus text. `metrics_readings` is a QUEUE: the prompt-cache
        counters are cumulative, so anything measuring one request brackets it with two
        reads, and a fake that answered identically both times would hide a broken delta."""
        from jbrain.llm.local_gateway import LocalGatewayError

        if self.fail_metrics:
            raise LocalGatewayError("simulated gateway failure")
        if self.metrics_readings:
            return self.metrics_readings.pop(0)
        return self.metrics_text

    # --- the engine switch's surface (jbrain.llm.engine_switch.SwitchGateway) -------------

    async def running_states(self) -> dict[str, str] | None:
        return {m: self.states.get(m, "ready") for m in self._running}

    async def slots(self, served_model: str) -> list[dict[str, object]]:
        busy = getattr(self, "busy_slots", set())
        return [{"id": 0, "is_processing": served_model in busy}]

    async def _probe_result(self, kind: str, served_model: str) -> str:
        from jbrain.llm.local_gateway import LocalGatewayError

        self.probed = [*getattr(self, "probed", []), f"{kind} {served_model}"]
        if kind in getattr(self, "fail_probes", set()):
            raise LocalGatewayError(f"simulated {kind} probe failure")
        return "red" if kind == "image" else "OK"

    async def text_probe(self, served_model: str) -> str:
        return await self._probe_result("text", served_model)

    async def tool_probe(self, served_model: str) -> None:
        await self._probe_result("tool", served_model)

    async def image_probe(self, served_model: str) -> str:
        return await self._probe_result("image", served_model)


class FakeComfyUiGateway:
    """In-memory stand-in for the ComfyUI management client: free and interrupt."""

    def __init__(self, *, fail_free: bool = False) -> None:
        self.fail_free = fail_free
        self.frees: list[tuple[bool, bool]] = []
        self.interrupts = 0

    async def interrupt(self) -> None:
        self.interrupts += 1

    async def free(self, *, unload_models: bool = True, free_memory: bool = True) -> None:
        from jbrain.image_gen.gateway import ComfyUiGatewayError

        if self.fail_free:
            raise ComfyUiGatewayError("simulated gateway failure")
        self.frees.append((unload_models, free_memory))


@dataclass
class FakeSlotPlacer:
    """A `SlotPlacer` that hands out one fixed slot and records every place and release, so a
    test can assert which role and key a call was placed as without a slot map."""

    slot: int | None = 3
    placed: list[tuple[str, object, str | None]] = field(default_factory=list)
    released: list[tuple[str, int]] = field(default_factory=list)

    async def place(
        self, served_model: str, role: object, key: str | None, *, wait_s: float
    ) -> int | None:
        self.placed.append((served_model, role, key))
        return self.slot

    async def release(self, served_model: str, slot: int) -> None:
        self.released.append((served_model, slot))
