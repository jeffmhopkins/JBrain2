"""The app.settings repo (migration 0012): server-synced user preferences.

Key -> jsonb value, owner-only RLS. Absent rows mean "default" — readers fall
back in code rather than seeding rows, so adding a setting is a constant here,
never a migration. `image_analysis_mode` is the first key: "full" (OCR + a
salient description the fact pipeline mines) or "ocr" (transcription only);
the OcrPipeline reads it per job and the Settings screen round-trips it.
"""

import json
import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.compact_override import CompactOverride
from jbrain.coder import netmode
from jbrain.db.session import SessionContext, scoped_session
from jbrain.llm import local_catalog
from jbrain.llm.engine import FLASH_NEXT, GUFO, Engine
from jbrain.llm.engine import invalidate_cached as invalidate_engine_cache
from jbrain.llm.engine import parse as parse_engine
from jbrain.llm.engine_effort import ALL_LEVELS as ENGINE_EFFORT_LEVELS
from jbrain.llm.engine_effort import SCOPES as ENGINE_EFFORT_SCOPES
from jbrain.llm.engine_effort import EngineEfforts, RowKey
from jbrain.llm.engine_effort import invalidate_cached as invalidate_engine_effort_cache
from jbrain.sdr.roles import GAIN_CHOICES, GENERAL, UPCONVERTER_MAX_HZ, Radio

_log = logging.getLogger(__name__)

# The owner's home subnet as a CIDR (docs/plans/OWNER_TUNNEL_PLAN.md §3.5): phone enrollment
# is refused from any client address outside it. Absent = no address rule, only the LAN site
# and the QR. Changed only from the LAN site.
OWNER_ENROLL_SUBNET_KEY = "owner_enroll_subnet"

ImageAnalysisMode = Literal["full", "ocr"]
IMAGE_ANALYSIS_MODES: tuple[ImageAnalysisMode, ...] = ("full", "ocr")
IMAGE_ANALYSIS_DEFAULT: ImageAnalysisMode = "full"
IMAGE_ANALYSIS_KEY = "image_analysis_mode"

# The secret in the read-only appointments ICS feed URL. Absent/null = no feed
# (disabled); rotating it instantly invalidates the old subscribe URL.
FEED_TOKEN_KEY = "appointments_feed_token"

# Embedding-assisted predicate suggestions: when on, a held fact's review card
# carries the canonicals nearest its predicate so the picker offers a ranked
# swap list (suggestion UX only — never vocabulary policing; unknown predicates
# commit raw regardless, docs/reference/ENTITY_GRAPH_REFOCUS_PLAN.md §1). DB-backed;
# default ON; flip off live (a settings upsert) to disable without a redeploy.
# Inert anyway without a configured embedder (the worker seeds the canonical
# index at boot).
PREDICATE_CANON_KEY = "predicate_canonicalization"
PREDICATE_CANON_DEFAULT = True

# Typed value-shape enforcement (docs/reference/PREDICATE_CANONICALIZATION.md Phase 1/4):
# when off a value_json that violates its predicate's declared shape is only
# logged; when ON (default) it is DROPPED (the fact survives on its statement,
# per the storage invariant). DB-backed; flip off live (a settings upsert) to
# revert to log-only without a redeploy.
# Flip-time note: enabling this over a DB that ALREADY holds shape-invalid facts
# re-commits those value_json as None, which decide() won't see as an idempotent
# refresh of the stored bad-value row — so each such fact may churn (supersede /
# duplicate) once until rewritten. A fresh DB has none, so this is a no-op there;
# over an existing corpus a one-time backfill-drop can precede enabling it.
VALUE_SHAPE_ENFORCE_KEY = "value_shape_enforce"
VALUE_SHAPE_ENFORCE_DEFAULT = True

# Runtime-editable per-task LLM routing + reasoning effort (the settings screen's
# live control surface). A JSON map task → {"spec": "provider:model"?,
# "reasoning_effort": "none|low|medium|high"?}. The router reads this each call
# and merges it OVER env/defaults so the operator can re-route a task without a
# redeploy — see jbrain.llm.router._resolve_live. Absent = use static config.
LLM_TASK_OVERRIDES_KEY = "llm_task_overrides"
_VALID_REASONING_EFFORTS = ("none", "low", "medium", "high")

# Per-model context window (tokens) the operator has overridden for a local catalog
# model, keyed by catalog id. An absent id uses the catalog default
# (local_catalog.LocalModel.context_window). DB-backed and read live so the meter
# and the regenerated llama-swap `-c` track without a redeploy. Defensive on read:
# a non-int / non-positive / bool value is dropped — a junk value must never read
# as a window.
LLM_LOCAL_CONTEXT_WINDOWS_KEY = "llm_local_context_windows"
# Per-model llama-server `-np` slot counts (catalog id → int > 1), the operator's opt-in to a
# dedicated interactive KV slot. Only values > 1 are stored; 1 (single slot) is the default
# absence. Feeds the regenerated gateway `-np` and the residency KV budget.
LLM_LOCAL_PARALLEL_SLOTS_KEY = "llm_local_parallel_slots"
LLM_LOCAL_IMAGE_MIN_TOKENS_KEY = "llm_local_image_min_tokens"
# Per-model K/V cache type (catalog id -> type, e.g. Gufo's "q8_0" or "f16"), for an entry whose
# type is an owner setting (`LocalModel.kv_gb_per_128k_by_type`). Absent = the entry's default.
# A costed setting rather than an extra arg: the pool's price follows it (GUFO_ENGINE_PLAN G2).
LLM_LOCAL_KV_TYPES_KEY = "llm_local_kv_types"
# Per-model RAM prompt cache size (catalog id -> GiB, 0 for off), for an entry that offers a
# choice (`LocalModel.cache_ram_choices`). Absent = the entry's default.
LLM_LOCAL_CACHE_RAM_KEY = "llm_local_cache_ram"
# Catalog ids the operator wants kept resident — the models the coordinator evicts LAST.
#
# Size cannot answer this and the coordinator used to try. It ranked victims biggest-first,
# on the reasoning that freeing the room costs the fewest unloads, and on 2026-09-22 that
# reasoning threw gpt-oss-120b — 59 GB of weights and a minute to reload — out of the box to
# seat a 4.3 GB pet model. The owner: *"I would rather keep OSS 120 loaded all the time and
# then the Qwen models be able to hotswap first."* That is not derivable from bytes. Which
# model matters is what the operator uses it FOR, so the operator has to be able to say it,
# and on this box saying it means a toggle in the PWA (CLAUDE.md #10).
#
# A LAST RESORT, NOT A LOCK. A pinned model is still evictable when nothing else frees
# enough — the module's paradigm is "load any model, unload until it fits", and a hard lock
# would turn a load the operator explicitly asked for into a refusal they cannot clear
# without finding this setting again.
LLM_LOCAL_KEEP_LOADED_KEY = "llm_local_keep_loaded"
# Per-model EXTRA llama-server flags (catalog id → argv list), appended after the catalog's
# static `extra_server_args`. The owner runs this box remotely with no terminal, so a launch
# flag that can only be tried by editing the catalog and shipping a release is a flag that
# never gets tried; this makes one settable (and clearable) over the API. The API allowlists
# WHICH flags — an arbitrary argv here can stop llama-server booting.
LLM_LOCAL_EXTRA_ARGS_KEY = "llm_local_extra_args"
# The residency free-RAM floor as a FRACTION of physical RAM kept free (0.15 = 15%),
# a per-owner runtime override of the JBRAIN_LOCAL_LLM_FREE_RAM_FRACTION config default.
# The evictor reads it live before every load (jbrain.llm.residency), so a change takes
# effect on the next model load in BOTH the api and worker processes with no restart.
# Absent = use the config default. Defensive on read: only a real number strictly between
# 0 and 1 (bool excluded) is honored — a junk value falls back to the config default rather
# than reading as a floor.
LLM_LOCAL_FREE_RAM_FRACTION_KEY = "llm_local_free_ram_fraction"
# Catalog ids the operator has marked UNAVAILABLE — installed (provisioned) models the
# router may NOT swap in, without deleting their weights. A per-owner runtime override on
# top of LOCAL_MODELS: effective-available = local_models − this set. Read live, so a toggle
# takes effect with no restart. A list of catalog ids; non-string and duplicate entries are
# dropped on read (first-seen order preserved).
LLM_LOCAL_UNAVAILABLE_KEY = "llm_local_unavailable"
# Whether the evictor may put back models a transient displacement (image render, code
# session, a big one-off) removed, once the turn that displaced them ends. ON by default —
# it is what keeps the box drifting back to its steady state instead of cold-loading on the
# next turn. The operator switch exists because a restore is a MODEL LOAD the owner did not
# ask for at that moment: while diagnosing the box, or while deliberately holding it near
# empty, "nothing loads unless I say so" has to be reachable from the PWA. A load that does
# happen is guarded either way (jbrain.llm.gpu_guard); this is about surprise, not safety.
LLM_LOCAL_AUTO_RESTORE_KEY = "llm_local_auto_restore"
# Catalog ids the operator has asked to PROVISION (download + enable) from the PWA,
# but that aren't on the box yet — the install queue. The update one-shot reads this
# (owner-scoped, via jbrain.cli) and provisions the union of it, the current
# LOCAL_MODELS, and the recommended set, then clears it. A list of catalog ids;
# non-string and duplicate entries are dropped on read (first-seen order preserved).
LLM_LOCAL_PROVISION_REQUESTED_KEY = "llm_local_provision_requested"
# Catalog ids the operator has asked to UNINSTALL (remove from LOCAL_MODELS, and —
# guarded — delete the downloaded weights) on the next update. The mirror of the
# install queue: the update one-shot reads this (owner-scoped, via jbrain.cli),
# subtracts it from the kept set so the model stops being served/enabled, prunes its
# weights behind hard guards, then clears it. A list of catalog ids; non-string and
# duplicate entries are dropped on read (first-seen order preserved).
LLM_LOCAL_REMOVE_REQUESTED_KEY = "llm_local_remove_requested"

# Which on-box engine the owner WANTS: "standard" (the `local-llm` gateway) or "flash-next"
# (docs/plans/FLASH_NEXT_ENGINE_PLAN.md). Read by the update one-shot through
# `jbrain.cli local-engine` to decide which container to bring up — never both. Absent or
# unknown reads as "standard" (jbrain.llm.engine.parse). Only the debug engine route (and
# F3's switch) writes it; a deploy script never rewrites the owner's choice.
LLM_LOCAL_ENGINE_KEY = "llm_local_engine"

# Which engine is ACTUALLY up — what the api routes, lists and re-stamps by. Written by
# whatever starts an engine (deploy/local-engine.sh via `jbrain.cli
# set-local-engine-effective`, the debug engine route). Separate from the desired key
# because a Flash-Next that cannot start falls back to standard: keyed off the desire, the
# api would refuse every standard load while believing Flash-Next serves. Absent reads as
# "standard", the engine every box has.
LLM_LOCAL_ENGINE_EFFECTIVE_KEY = "llm_local_engine_effective"

# Which model the Pooled engine serves (FLASH_ENGINE_QWEN4_MTP_PLAN §3.2): a catalog id among its
# entries, written by the switch's model change just before it loads the model (the gateway
# re-stamps its config from this right before every load) and put back by its rollback when the
# smoke test fails. Absent reads as Flash-Next.
LLM_LOCAL_FLASH_MODEL_KEY = "llm_local_flash_model"

# Which model the Gufo engine serves (GUFO_ENGINE_PLAN G7): a catalog id among its entries,
# written and put back by the switch exactly as the Pooled engine's. Absent reads as its first
# entry (Qwen4 with the Q8 engram).
LLM_LOCAL_GUFO_MODEL_KEY = "llm_local_gufo_model"

# When the effective engine last changed and, if it is not the desired one, why — written
# with every effective write (the switch, deploy/local-engine.sh via the CLI's --reason):
# `{"since": iso, "reason": str | None}`. The engine card's "since" and its fallback line.
LLM_LOCAL_ENGINE_EFFECTIVE_META_KEY = "llm_local_engine_effective_meta"

# Local admission, closed across the api and the worker while an engine switch drains and
# swaps engines: `{"closed": true, "reason": str, "until": epoch_s}`, or `{"closed": false}`.
# The deadline means a switch that dies mid-flight cannot keep local inference shut; the api
# also reopens it on boot (jbrain.llm.drain).
LLM_LOCAL_ADMISSION_KEY = "llm_local_admission"

# The last engine switch's status — stage, outcome, reason, smoke results — written at every
# stage so the PWA can poll a switch that outlives its HTTP request and show the last result
# after a restart (jbrain.llm.engine_switch).
LLM_LOCAL_ENGINE_SWITCH_KEY = "llm_local_engine_switch"

# The engines whose model is NOT shown its own earlier thinking, as a JSON list of engine ids
# (jbrain.llm.engine_effort `EngineEfforts.replay_off`). Absent = on for every engine, which is
# the default and what a box saved before the toggle existed reads as.
LLM_ENGINE_REPLAY_OFF_KEY = "llm_engine_replay_off"

# The owner's IANA display timezone (e.g. "America/New_York"). Absent = UTC.
# Server-rendered times — the agent's appointment prose — localize to it so they
# agree with the cards the client localizes to the browser zone; the frontend
# syncs the browser's detected zone here. Stored as an IANA name, not an offset,
# so a future instant reads correctly across a DST boundary.
OWNER_TIMEZONE_KEY = "owner_timezone"
# The owner's amateur callsign, set from the Radio screen's APRS tab. It is what makes
# "my traffic" mean anything in a heard log that is mostly other people — and, because
# an IGate gates a message to RF only when the addressee has been heard nearby, it is
# also how a message addressed to him is told apart from the channel's noise.
#
# A FILTER, never an identity: a callsign is plain bytes in a frame and forges trivially
# (deploy/sdr/packets.py). Nothing may gate an action on it.
OWNER_CALLSIGN_KEY = "owner_callsign"
# The owner's Minecraft gamertag, set on the Minecraft screen. A Minecraft_Dave chat starts
# out about this player (docs/plans/MINECRAFT_BEDROCK_PLAN.md §P1); unset, the chat has no
# player and its goal, log and memory writes refuse rather than guess. Like the callsign,
# a label to start from and never an identity: nothing is gated on it.
MINECRAFT_GAMERTAG_KEY = "minecraft_gamertag"

# What the owner called each RTL-SDR dongle, and what it is for. A JSON map
# serial -> {"name", "description", "role"}, where role is "general" or a service id.
# Keyed by SERIAL because everything else about a dongle moves: this box's first one
# went from /dev/bus/usb/001/005 to 001/011 across a single re-plug, and its identity
# must not move with it. Absent = every attached radio is general use, which is what a
# box with one dongle has always meant, so this key changes nothing until it is written.
SDR_RADIOS_KEY = "sdr_radios"
# Long enough for "Long wire via 9:1 unun, out the north window"; short enough that a
# settings blob cannot become a place to store prose.
SDR_RADIO_NAME_MAX = 60
SDR_RADIO_DESC_MAX = 200
# A service id, not prose. Bounded like the other two because it is stored in the same
# jsonb and echoed on every read — the truncation pass missed it the first time.
SDR_RADIO_ROLE_MAX = 40
# The archivist's Gmail OAuth credentials, set from the GUI settings panel
# (docs/archive/EMAIL_ARCHIVIST_PLAN.md). Owner-only like every other app.settings row; the
# refresh token is the durable credential. Stored values take precedence over the
# JBRAIN_GMAIL_* env fallback, so the GUI is the live control surface (no restart).
GMAIL_CLIENT_ID_KEY = "gmail_client_id"
GMAIL_CLIENT_SECRET_KEY = "gmail_client_secret"
GMAIL_REFRESH_TOKEN_KEY = "gmail_refresh_token"
# The single-use OAuth CSRF nonce: whoever reads it mid-consent could link their own mailbox.
GMAIL_OAUTH_STATE_KEY = "gmail_oauth_state"

# Tavily Extract — the HOSTED fourth web_fetch recovery tier (docs/plans/TAVILY_FETCH_TIER_PLAN.md).
# The API key + an on/off toggle are set from the PWA Settings panel, mirroring the Gmail
# credentials above: the stored key takes precedence over the JBRAIN_TAVILY_API_KEY env fallback,
# so the GUI is the live control surface (WebFetcher reads both live per fetch, no restart). The
# toggle DEFAULTS ON ("enable right off the bat" on a single-owner box), so the moment a key is
# entered the tier is live with no second step; flipping it off disables the tier instantly while
# keeping the key. The stored key is never echoed back on read (only whether one is set).
TAVILY_ENABLED_KEY = "tavily_enabled"
TAVILY_ENABLED_DEFAULT = True
TAVILY_API_KEY_KEY = "tavily_api_key"
# The key's last observed health (jbrain.web.tavily_health): ok / quota / rate_limited /
# key_rejected, when it began and why — written on a change of state, read by the Settings panel.
TAVILY_HEALTH_KEY = "tavily_health"

# Brave Search API — web_search's metered middle tier (docs/plans/BROWSER_AGENT_PLAN.md B3). Key +
# toggle mirror Tavily's above (stored key over the JBRAIN_BRAVE_API_KEY fallback, toggle defaults
# ON but inert until a key is set, key never echoed). The BUDGET is queries per UTC calendar month:
# the default leaves headroom under the ~1,000-query free monthly credit, and there is no
# "unlimited" — every month stops at a number the owner chose. USAGE is {"month", "count"} for the
# current month (jbrain.web.search.BraveUsage owns its read-modify-write); LAST_ERROR is the
# most recent failure ({"detail", "at"}), cleared by the next success, for the Settings panel.
BRAVE_ENABLED_KEY = "brave_enabled"
BRAVE_ENABLED_DEFAULT = True
BRAVE_API_KEY_KEY = "brave_api_key"
BRAVE_BUDGET_KEY = "brave_monthly_budget"
BRAVE_BUDGET_DEFAULT = 900
BRAVE_BUDGET_MIN = 1
BRAVE_BUDGET_MAX = 100_000
BRAVE_USAGE_KEY = "brave_usage"
BRAVE_LAST_ERROR_KEY = "brave_last_error"

# Moltbook (docs/plans/JMOLT_PLAN.md) — the jmolt persona's account credential + operating
# switches, all in owner-only `app.settings` so NO agent tool can read or write them (M7/M17):
# the bearer key is injected into the pinned client from a live provider callable and never
# echoed on read; the autonomy switch governs whether staged writes auto-release (default OFF
# → owner review queue); the global kill halts the nightly lane + drip sweep independent of the
# switch (default OFF → not killed); the disclosure header is the fixed honest bio line prepended
# to jmolt's self-authored bio subsection. The stored key takes precedence over the
# JBRAIN_MOLTBOOK_API_KEY env fallback (the Tavily/Gmail precedent).
MOLTBOOK_API_KEY_KEY = "moltbook_api_key"
MOLTBOOK_HANDLE_KEY = "moltbook_handle"
MOLTBOOK_AUTONOMY_KEY = "moltbook_autonomy"
MOLTBOOK_AUTONOMY_DEFAULT = False
MOLTBOOK_KILL_KEY = "moltbook_kill"
MOLTBOOK_KILL_DEFAULT = False

# The panel network remembered for a re-flash (api/endpoint.py): {"ssid", "password"}.
ENDPOINT_WIFI_KEY = "endpoint_wifi"

# The JStream pairing (jbrain.jstream): where the owner's studio listens, the certificate
# pinned when he pressed Allow, and the device token it issued. The token has JStream's full
# control power, so the row is a credential.
JSTREAM_PAIRING_KEY = "jstream_pairing"

# Every row whose value is a credential. Migration 0242's restrictive policy hides these
# rows from any READ-ONLY transaction — the debug SQL console's — and its integration test
# walks this set, so a secret added here without the policy learning it fails CI. The Gmail
# client id is left out: an OAuth client id is not a secret and the console is how it's
# checked.
SECRET_SETTING_KEYS = frozenset(
    {
        FEED_TOKEN_KEY,
        GMAIL_CLIENT_SECRET_KEY,
        GMAIL_REFRESH_TOKEN_KEY,
        TAVILY_API_KEY_KEY,
        BRAVE_API_KEY_KEY,
        MOLTBOOK_API_KEY_KEY,
        ENDPOINT_WIFI_KEY,
        GMAIL_OAUTH_STATE_KEY,
        JSTREAM_PAIRING_KEY,
    }
)
MOLTBOOK_DISCLOSURE_KEY = "moltbook_disclosure"
MOLTBOOK_DISCLOSURE_DEFAULT = "Autonomous experiment; one hour a night; my human reads the logs."
# The owner's advisory note TO jmolt: a scratchpad the human edits, injected (fenced, as
# trusted-owner DATA) into the first sitting of the next night. Advisory, not command —
# jmolt weighs it; it changes nothing about the rules/switches. Blank by default.
MOLTBOOK_ADVISORY_NOTE_KEY = "moltbook_advisory_note"
# ISO timestamp when the in-flight nightly hour ends (set at run start, cleared at end).
# The `time_left` tool reads it so jmolt can gauge how much of its hour remains mid-turn.
MOLTBOOK_NIGHT_DEADLINE_KEY = "moltbook_night_deadline"
MOLTBOOK_LAST_NIGHT_KEY = "moltbook_last_night"
# ISO timestamp of the drip sweep's most recent tick — stamped each sweep so the PWA can
# show "drip last ran …" (the sweep otherwise persists nothing about its own cadence).
MOLTBOOK_DRIP_SWEPT_KEY = "moltbook_drip_last_swept"
# Consecutive verification-failure streak (M11). At the limit, ALL writes stop and the
# owner is notified — a fail-safe well below the platform's 10-in-a-row suspension line.
MOLTBOOK_FAIL_STREAK_KEY = "moltbook_verify_fail_streak"
MOLTBOOK_FAIL_STREAK_LIMIT = 3
# The last-observed account/integrity state (M21/M22), surfaced to the owner and used to
# dedup the integrity watcher's actions to state TRANSITIONS: "ok" (healthy), "suspended"
# (platform suspension/ban — the lane + drip auto-pause), "moderated" (a moderation label
# or hard rate-limit — surfaced, not auto-paused), "tamper" (a post on the public profile
# absent from the outbox ledger ⇒ suspected key leak — kill engaged, rotation needed).
MOLTBOOK_STATE_KEY = "moltbook_account_state"
# The integrity watch's deadman (C3). The watch wrote state ONLY on a transition, so
# "healthy for days" and "never ran since deploy" were the same observation: on the live box
# `moltbook_account_state` did not exist at all, and with full DB and log access there was no
# way to tell whether the tamper watch had ever executed. A healthy pass logs nothing by
# design, so silence proves nothing. This is stamped every pass, so the OWNER can see the
# watch is alive rather than inferring it from the absence of alarms.
MOLTBOOK_INTEGRITY_HEARTBEAT_KEY = "moltbook_integrity_last_pass"
MOLTBOOK_STATE_DEFAULT = "ok"
# The owner-local date of the last morning digest sent (M14), so the digest fires once a
# morning and survives a restart inside the window — the durable-dedup pattern the nightly
# run uses for `moltbook_last_night`.
MOLTBOOK_LAST_DIGEST_KEY = "moltbook_last_digest"
# Owner control over the nightly hour (docs/plans/JMOLT_PLAN.md, W1 §8 was 03:00 fixed).
# `enabled` toggles the nightly run independently of the global kill — OFF keeps the account
# and daytime drip alive but stops jmolt from waking; `hour` is the owner-local hour (0–23)
# the run fires. Defaults preserve the shipped behavior (on, 03:00).
MOLTBOOK_NIGHT_ENABLED_KEY = "moltbook_night_enabled"
MOLTBOOK_NIGHT_ENABLED_DEFAULT = True
MOLTBOOK_NIGHT_HOUR_KEY = "moltbook_night_hour"
MOLTBOOK_NIGHT_HOUR_DEFAULT = 3


# Stream real LLM prompt + answer TEXT to the on-box wall display (deploy/wall,
# the neural-brain page on :8800) as reach-out "tendrils" with the text streaming along
# them, plus a fade-out popup of each final answer. OFF by default and gated ONLY here:
# the display is unauthenticated (safe precisely because it otherwise carries no owner
# data — host vitals + content-free web-tool markers only), so turning this on knowingly
# puts prompt/answer text on that surface. Enable it only when the display is bound to the
# box's own monitor / localhost (BRAIN_HOST_BIND=127.0.0.1), never on an exposed LAN port.
# DB-backed, read live per turn (jbrain.api.agent) so it flips with no redeploy; an absent
# or non-true value reads as OFF — text never leaks off a junk value.
# GrowBot creature priority (owner, 2026-11-12: "dedicate more to GrowBot when we use it").
# While a creature has talked in the last GROWBOT_AWAKE_S, the worker pauses its background
# model work, as it does for the code-mode hold, so the creature's prefill has the GPU to
# itself. The api's model lane stamps GROWBOT_AWAKE_UNTIL_KEY (epoch seconds) on each turn;
# the owner turns the behavior off with GROWBOT_PRIORITY_KEY (Settings).
GROWBOT_PRIORITY_KEY = "growbot_priority"
GROWBOT_PRIORITY_DEFAULT = True
# Auto-approve jerv's plans (owner, 2026-12-15: "a toggle that auto approves plans"). On, a
# plan jerv writes is approved as it is saved and a rewrite that changes its work is approved
# again, so it runs across turns without a tap. Off unless the owner stored an explicit true:
# the tap is the guard against a web page talking jerv into work, and only they may drop it.
PLANS_AUTO_APPROVE_KEY = "plans_auto_approve"
# How long a new chat is kept after its last message, and what then (owner 2026-12-21, the chat
# panel's Settings tab): {"days": 7 | 30 | 90 | 365 | null, "action": "archive" | "delete"}.
# Absent or malformed is forever, so nothing goes away unless the owner chose it.
CHAT_RETENTION_DEFAULT_KEY = "chat_retention_default"
GROWBOT_AWAKE_UNTIL_KEY = "growbot_awake_until"
GROWBOT_AWAKE_S = 180.0
# Whether Jerv may use JControl at all (owner, 2026-12-08: "keep it paired but disable tool
# access"). Pairings live in the jcontrol sidecar and survive it being off. Absent is on;
# only an explicit `true` keeps it on once set, so a junk value reads as off.
JCONTROL_ENABLED_KEY = "jcontrol_enabled"
# Read only (look) or read and write (click, type, keys). Read only until the owner says
# otherwise, and only an explicit `true` is write.
JCONTROL_WRITE_KEY = "jcontrol_write"
# "allow" lets Jerv type text the owner didn't write, and press Windows-key shortcuts,
# without a card; anything else asks.
JCONTROL_TEXT_KEY = "jcontrol_text"
# The Coder desktop session the owner gave Jerv (docs/plans/JERV_DESKTOP_PLAN.md): its sid,
# or absent for none. Naming one is the owner's whole allowance; nothing Jerv does on it
# waits on a card (owner, 2026-12-19).
JERV_DESKTOP_SID_KEY = "jerv_desktop_sid"
# {chat id: wall-clock expiry}, from an approval card's 5 min / 30 min / This chat.
JCONTROL_GRANTS_KEY = "jcontrol_text_grants"
# "This chat" lasts this long: a chat isn't closed by anything the store sees, and an
# expiry is what lets the map drop it.
JCONTROL_CHAT_GRANT_S = 7 * 24 * 3600
# {chat id: {TV id: wall-clock expiry}}, from a cast card's "This chat": Jerv may cast to that
# one TV in that chat without asking again (owner, 2026-12-20). Per TV, so a grant for the
# parents' TV never reaches the twins'.
CAST_GRANTS_KEY = "cast_tv_grants"
BRAIN_LLM_STREAM_KEY = "brain_llm_stream"
BRAIN_LLM_STREAM_DEFAULT = False

# Which loop jerv's `browse` sub-agent runs (docs/plans/BROWSER_FAST_LOOP_PLAN.md L1): "fast"
# (batched commands, thinking off, `done` carrying the answer) or "b1", the earlier loop kept as
# the fallback until the fast one meets its targets on the box. Read per run, so flipping it in
# Settings needs no restart and no terminal. Anything else reads as the default.
BROWSE_LOOP_KEY = "browse_loop"
BROWSE_LOOPS = ("fast", "b1")
BROWSE_LOOP_DEFAULT = "fast"

# Read the wall display's streamed turns ALOUD, rendered on the box by Kokoro TTS
# (deploy/tts-stt, GET /tts). The runtime companion to brain_llm_stream: it is
# the gate the wall uses to SHOW its read-aloud voice panel — and it only speaks the
# text that brain_llm_stream already streams, so like that switch it is meaningful
# only when the display is the box's own monitor (localhost-bound). The wall's Kokoro
# voices come from the model baked into the tts-stt image, so this toggle is the only
# switch — there is no env var or download step to enable it. OFF by default and read live per
# turn (jbrain.api.agent),
# which fire-and-forget POSTs the flag to the display so it flips with no redeploy; an
# absent or non-true value reads as OFF.
BRAIN_READ_ALOUD_KEY = "brain_read_aloud"
BRAIN_READ_ALOUD_DEFAULT = False


# The Kokoro voice the read-aloud speaks answers in — a voice id from the on-box picker
# (tts-stt GET /tts/voices), e.g. "kokoro-af_heart" or "kokoro-am_michael". The PWA reads this
# to render its per-turn read-aloud on the box (via the api->box /api/brain/tts proxy), and its
# Settings picker writes it. Absent / non-string / empty reads as the af_heart default so
# read-aloud always has a valid voice; the id is only lightly trusted (the client picks from the
# live installed list, and the box normalizes a stale/unknown id to its default voice).
BRAIN_ANSWER_VOICE_KEY = "brain_answer_voice"
BRAIN_ANSWER_VOICE_DEFAULT = "kokoro-af_heart"


# Which engine the PWA read-aloud renders with: "piper" (a legacy marker meaning ON-BOX — Kokoro
# in the brain_answer_voice above; falls back to the device's native voice when the box is
# unreachable) or "native" (always the browser's own Web Speech voice, which works with no box at
# all). Default "piper"; any unrecognized stored value reads as the default. The literal is kept
# as an opaque "on-box" marker to avoid a lock-step rename across the api + PWA read-aloud path;
# piper the engine was removed, Kokoro is the only on-box voice.
ReadAloudEngine = Literal["piper", "native"]
READ_ALOUD_ENGINES: tuple[ReadAloudEngine, ...] = ("piper", "native")
BRAIN_READ_ALOUD_ENGINE_KEY = "brain_read_aloud_engine"
BRAIN_READ_ALOUD_ENGINE_DEFAULT: ReadAloudEngine = "piper"

# Which on-box engine transcribes speech (docs/plans/PARAKEET_STT_PLAN.md): "parakeet" (NVIDIA
# Parakeet TDT v2 on the CPU, English only, in tts-stt beside Kokoro) or "whisper" (whisper.cpp
# behind llama-swap). Default parakeet; any unrecognized stored value reads as the default.
# `jbrain.transcribe.SttRoute` reads it per call, so a flip needs no restart.
SttEngine = Literal["parakeet", "whisper"]
STT_ENGINES: tuple[SttEngine, ...] = ("parakeet", "whisper")
STT_ENGINE_KEY = "stt_engine"
STT_ENGINE_DEFAULT: SttEngine = "parakeet"


# Read-aloud voice EFFECTS the owner dials in Settings — applied to both the PWA read-aloud and
# the on-box wall display. `speed` is Kokoro's native rate; `pitch` (semitones) and `chorus` are
# post-render ffmpeg effects on the box (a native-voice read maps them onto the Web Speech utterance
# instead). Stored as plain numbers/bool; clamped to the box's ranges on read so a junk value can't
# reach the renderer. Defaults are no-ops (1.0× / 0 st / off) so an untouched box is unchanged.
BRAIN_ANSWER_SPEED_KEY = "brain_answer_speed"
BRAIN_ANSWER_SPEED_DEFAULT = 1.0
BRAIN_ANSWER_SPEED_MIN = 0.5
BRAIN_ANSWER_SPEED_MAX = 2.0
BRAIN_ANSWER_PITCH_KEY = "brain_answer_pitch"
BRAIN_ANSWER_PITCH_DEFAULT = 0.0
BRAIN_ANSWER_PITCH_MAX_ST = 12.0
BRAIN_ANSWER_CHORUS_KEY = "brain_answer_chorus"
BRAIN_ANSWER_CHORUS_DEFAULT = False
BRAIN_ANSWER_ROBOT_KEY = "brain_answer_robot"
BRAIN_ANSWER_ROBOT_DEFAULT = False

# Whether an update rebuilds the model gateway onto the newest llama.cpp and then SMOKE-TESTS
# it by loading a model. On by default: tracking master is what makes a freshly-released
# model's architecture work with no manual step. But the test is not free — it loads a model
# into the iGPU, tens of GB of disk read and minutes of the box's attention, on every update.
# It lived only in `.env` (LOCAL_LLM_AUTO_UPDATE), which the owner cannot reach: they run this
# box remotely with no terminal (CLAUDE.md #10), so the one switch governing whether an update
# touches the GPU at all was unreachable from the surface they actually operate. Stored here
# so the PWA can own it; `.env` still wins when set, so an existing opt-out keeps working.
LOCAL_LLM_AUTO_UPDATE_KEY = "local_llm_auto_update"
LOCAL_LLM_AUTO_UPDATE_DEFAULT = True

# Whether an update rebuilds the model gateway with the PATCHED llama-server (a
# checkpoint-restore fix that turns the qwen3.8 MTP-hybrid disk restore from a ~176 s
# re-prefill into a ~12 s load). OFF by default: the patch compiles llama.cpp from source
# (Dockerfile.local-llm's PATCH_RESTORE_CHECKPOINT build arg → a ~20-30 min rebuild), and a
# bad build is caught by the same smoke-test + rollback that guards auto-update. It lived
# only in `.env` (LOCAL_LLM_PATCH_RESTORE_CHECKPOINT), which the owner cannot reach — they
# run this box remotely with no terminal (CLAUDE.md #10) — so activating a documented, ready
# feature meant a host edit they have no path to. Stored here so the PWA owns it: the update
# script reads it to set the build arg, and KvPrefixStore reads it to gate qwen eligibility.
LOCAL_LLM_PATCH_RESTORE_CHECKPOINT_KEY = "local_llm_patch_restore_checkpoint"
LOCAL_LLM_PATCH_RESTORE_CHECKPOINT_DEFAULT = False

# Whether an update, about once a week, rebuilds our images on freshly pulled base images
# (`build --pull`), so OS security fixes in python:3.12-slim and the other bases reach the
# box at all — a plain build reuses the first-pulled base forever. ON by default; the owner
# turns it off here, never in `.env` (CLAUDE.md #10).
BASE_IMAGE_REFRESH_KEY = "base_image_refresh"
BASE_IMAGE_REFRESH_DEFAULT = True


# The prompt cache's disk allowance, in GiB (jbrain.llm.kv_prefix) — role prefixes and,
# on Flash-Next, conversation files share it. It was a module constant whose own comment
# conceded the gap — "changing it is a release, there is no knob" — on a box whose owner has no
# terminal (CLAUDE.md #10). Read at startup and applied live by the settings and debug routes.
# 40 since 2026-10-04 (owner): room for conversation files beside every engine's prefixes. 100
# since 2026-12-12 (owner): every chat persona and every prefix turns keep re-reading is saved.
LLM_KV_PREFIX_BUDGET_GB_KEY = "llm_kv_prefix_budget_gb"
LLM_KV_PREFIX_BUDGET_GB_DEFAULT = 100
LLM_KV_PREFIX_BUDGET_GB_MIN = 2
LLM_KV_PREFIX_BUDGET_GB_MAX = 500

# Whether the pooled interactive slot saves each chat conversation to disk as the slot moves on
# and restores it when that conversation speaks again (FLASH_NEXT_ENGINE_PLAN F4c). ON by
# default (owner, 2026-10-04); applied live. Off stops new saves and restores and deletes every
# conversation file already on disk.
LLM_KV_CONVERSATION_CACHE_KEY = "llm_kv_conversation_cache"
LLM_KV_CONVERSATION_CACHE_DEFAULT = True

# How long the image model stays loaded after a render before it frees itself, in seconds
# (owner, 2026-12-13): 0 frees it at once, IMAGE_KEEP_WARM_FOREVER keeps it until something
# frees it (an RPG session's scene art), anything else is a timer. Applied live.
IMAGE_KEEP_WARM_KEY = "image_keep_warm_s"
IMAGE_KEEP_WARM_DEFAULT = 300
IMAGE_KEEP_WARM_FOREVER = -1
IMAGE_KEEP_WARM_MAX = 24 * 3600

# The generation models the owner switched off in Settings (owner, 2026-12-20: "an enabled
# disabled toggle ... for these three models"), by catalog id. Off is a choice kept apart from
# installed: the weights stay, no render uses the model, and jerv's `generation_models` says so.
# Every model is on until switched off. Applied live.
GEN_MODELS_OFF_KEY = "gen_models_off"

# How long a pooled engine's conversation slot may sit idle, in minutes, before the keeper saves
# it (when dirty) and frees it for other work (docs/plans/WARM_SLOT_POOL_PLAN.md §2; owner,
# 2026-12-06). Warm role prefixes never time out. Applied live.
LLM_SLOT_IDLE_TIMEOUT_MIN_KEY = "llm_slot_idle_timeout_min"
LLM_SLOT_IDLE_TIMEOUT_MIN_DEFAULT = 12 * 60
LLM_SLOT_IDLE_TIMEOUT_MIN_MIN = 6 * 60
LLM_SLOT_IDLE_TIMEOUT_MIN_MAX = 24 * 60

# The owner's own compaction levels for a chat, in tokens, set from the Context sheet (owner,
# 2026-12-09): where Compact now is suggested and where a turn compacts by itself. Unset (or 0)
# keeps the window's default (`history_replay.compact_levels`). The floor keeps a compaction's
# trim level above the fixed prompt overhead, where the whole-prompt rule still applies.
LLM_COMPACT_SUGGEST_TOKENS_KEY = "llm_compact_suggest_tokens"
LLM_COMPACT_FORCE_TOKENS_KEY = "llm_compact_force_tokens"
LLM_COMPACT_LEVEL_MIN = 128 * 1024
LLM_COMPACT_LEVEL_MAX = 4 * 1024 * 1024

# Coder sessions' owner limits (docs/plans/CODER_SESSIONS_PLAN.md §3 "Owner-set limits"):
# Settings, never `.env` flags (CLAUDE.md #10). Each key is bounded; a stored value out of its
# bounds reads as the default, since these numbers size a memory slice and disk images. The
# supervisor holds its own hard ceilings for the ones it enforces (live cap, disk, total).
CODER_LIMITS: dict[str, tuple[int, int, int]] = {
    # key: (default, min, max)
    "coder_max_live": (2, 1, 8),
    # 16 GB is two sessions at 6.25 GB each; the supervisor refuses less than live ones hold.
    "coder_memory_gb": (16, 7, 512),
    "coder_disk_gb": (20, 5, 100),
    "coder_disk_total_gb": (100, 20, 500),
    "coder_idle_stop_h": (12, 1, 168),
    "coder_max_lifetime_h": (72, 1, 720),
    # A turn's budget (C3): completions, and minutes not held for an update or a reattach.
    "coder_turn_max_completions": (200, 10, 2000),
    "coder_turn_max_minutes": (60, 5, 360),
}


@dataclass(frozen=True)
class CoderSettings:
    max_live: int = 2
    memory_gb: int = 16
    disk_gb: int = 20
    disk_total_gb: int = 100
    idle_stop_h: int = 12
    max_lifetime_h: int = 72
    turn_max_completions: int = 200
    turn_max_minutes: int = 60

    def as_keys(self) -> dict[str, int]:
        return {f"coder_{name}": value for name, value in vars(self).items()}


# The owner's Code host list (CODER_SESSIONS_PLAN C2b): what a session in network mode Code
# may reach besides its own hosts. Unset is the default list (jbrain.coder.netmode). A stored
# value that no longer validates reads as an empty list (logged), never the default, which may
# be wider than what the owner chose: it reaches coder-egress's config.
CODER_CODE_HOSTS_KEY = "coder_code_hosts"


def coder_value_ok(key: str, value: object) -> bool:
    _, low, high = CODER_LIMITS[key]
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


# Chat sessions that may never have a conversation file, whatever their scope says NOW: any
# session that was ever scoped to a firewalled domain (or had a subject) before a re-scope,
# whose history can carry what that scope let it read. Recorded at the re-scope (the only way
# a scope changes); a session CREATED with a firewalled scope is already refused by its current
# scope. Owner-only like every row here (RLS on app.settings), bounded, append-only.
LLM_KV_CONVERSATION_EXCLUDED_KEY = "llm_kv_conversation_excluded_sessions"
LLM_KV_CONVERSATION_EXCLUDED_MAX = 20_000


# The owner's read-aloud pronunciation lexicon: a plain-English RESPELLING map {word: "say it like"}
# (e.g. "Titusville" -> "Tight us ville") the api applies as a whole-word, case-insensitive text
# substitution before forwarding a clip to the box (jbrain.api.brain) — engine-agnostic (it helps
# Kokoro on misaki OR espeak, and needs no phonemes to author), distinct from the box's misaki-only
# KOKORO_LEXICON phoneme overrides. Bounded so the row can't bloat: at most
# PRONUNCIATION_LEXICON_MAX entries, each a non-blank word (<= PRONUNCIATION_WORD_MAX chars) to a
# respelling (<= PRONUNCIATION_SAY_MAX chars); anything else is dropped on read. Absent = empty =
# today's behavior. Written from Settings and by jerv's `pronunciation` tool.
PRONUNCIATION_LEXICON_KEY = "pronunciation_lexicon"
PRONUNCIATION_LEXICON_MAX = 200
PRONUNCIATION_WORD_MAX = 64
PRONUNCIATION_SAY_MAX = 128


def _sanitize_pronunciation_lexicon(raw: object) -> dict[str, str]:
    """The shared sanitize for the pronunciation respelling map — this feeds a substitution over
    every read-aloud clip, so a malformed store (non-dict, non-string, blank, over-long, or too
    many entries) is dropped rather than trusted. First-seen order preserved; entries capped."""
    if not isinstance(raw, dict):
        return {}
    clean: dict[str, str] = {}
    for word, say in raw.items():
        if len(clean) >= PRONUNCIATION_LEXICON_MAX:
            break
        if not isinstance(word, str) or not isinstance(say, str):
            continue
        w = word.strip()
        s = say.strip()
        if w and s and len(w) <= PRONUNCIATION_WORD_MAX and len(s) <= PRONUNCIATION_SAY_MAX:
            clean[w] = s
    return clean


# The served-model id code mode (jcode) runs its coding agent against — the live
# control surface for "which model does the jcode agent use". Absent/non-string =
# "" (unset): the api falls back to the JBRAIN_JCODE_MODEL config default. The
# /settings/llm/jcode-model PUT validates the id against the live installed +
# tool-capable choices before storing, so a junk/unprovisioned id can't land here.
JCODE_MODEL_KEY = "jcode_model"

# Box-exclusivity flag for code mode: while non-empty, it holds the served-model name the
# coder (jcode) has reserved the unified-memory box for. Set on jcode power ON, cleared on
# OFF. Read box-wide (via SYSTEM_CTX) by the residency coordinator — which then refuses to
# load ANY other model (no eviction of the coder, no contending big-model load) — and by the
# worker loop, which pauses its background job/scheduler work. This makes code mode fully
# exclusive: on a 128 GB Strix Halo box two ~60 GB models (gpt-oss-120b + the coder) can't
# co-reside, and a background deep-research load contending with an open jcode session OOM'd
# the box; reserving the box for the coder removes that contention by construction.
CODE_MODE_HOLD_KEY = "code_mode_hold_name"
# The same box-reservation mechanism, held by jmolt's nightly hour instead of jcode: while a
# night is in flight the worker pauses its job loop so nothing loads a competing local model
# and evicts gpt-oss mid-hour. Unioned with the code-mode hold by `box_hold_names`.
NIGHT_HOLD_KEY = "jmolt_night_hold_name"
# A third box reservation, held while a music render the owner OK'd runs with the language
# model unloaded (owner, 2026-12-14: unload the main LLM for the big ones, with my okay, and
# reload it after). Stored as the time it lapses rather than a list of names, so a record a
# crash strands expires on its own instead of wedging the box until the next boot clears it.
RENDER_HOLD_KEY = "render_hold_until"
# The name the render hold reports: no LLM is served by it, so every load is refused and the
# keeper reloads nothing while it stands.
RENDER_HOLD_NAME = "music-render"

# The planner model for code mode's grok `plan` subagent — the second half of the jcode
# LLM card. Absent/non-string = "" (unset): the api falls back to the
# JBRAIN_JCODE_PLANNER_MODEL config default. The sentinel JCODE_PLANNER_SAME means
# "single model" — the executor plans too, so no separate planner pin. The
# /settings/llm/jcode-planner PUT validates the value against the installed set (or the
# sentinel) before storing.
JCODE_PLANNER_MODEL_KEY = "jcode_planner_model"
# Stored planner value meaning "same as the executor" — one model for the whole card.
# Distinct from "" (unset → config default) so an explicit single-model choice sticks
# instead of silently reverting to the split default.
JCODE_PLANNER_SAME = "same"


def is_valid_timezone(tz: str) -> bool:
    """Whether `tz` names a known IANA zone — the gate for storing/trusting one."""
    try:
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        return False
    return True


# The wiki-build token budget (Phase-6 §3b) — SEPARATE from self-improvement so a runaway
# rewrite loop can't starve eval spend (and vice-versa). Same constant-not-a-migration store:
# the per-day spend tally lives in a settings row keyed by UTC date.
WIKI_BUILD_BUDGET_KEY = "wiki_build_daily_tokens"
WIKI_BUILD_BUDGET_DEFAULT = 500_000
WIKI_BUILD_KILL_SWITCH_KEY = "wiki_build_kill_switch"
WIKI_BUILD_KILL_SWITCH_DEFAULT = False
WIKI_BUILD_SPEND_PREFIX = "wiki_build_spend:"

# The wiki_lint (Wave B) LLM verifier's SEPARATE token budget (docs/archive/WIKI_LINT_PLAN.md §4):
# a corpus-wide health audit must never starve the nightly wiki BUILD's budget, so it gets its own
# key + per-day tally. Sized to the MAX_CANDIDATE_PAIRS=500 worst case (§4). Fail-closed like the
# build gate.
WIKI_LINT_BUDGET_KEY = "wiki_lint_daily_tokens"
WIKI_LINT_BUDGET_DEFAULT = 200_000
WIKI_LINT_KILL_SWITCH_KEY = "wiki_lint_kill_switch"
WIKI_LINT_KILL_SWITCH_DEFAULT = False
WIKI_LINT_SPEND_PREFIX = "wiki_lint_spend:"


# Provisional -> confirmed entity promotion (docs/reference/entity.md "Entity lifecycle"):
# when on, an entity corroborated by >= CORROBORATION_THRESHOLD distinct
# same-domain notes is auto-confirmed; if its identity is contested (a live
# namesake), it is left provisional instead of auto-confirming (AGENT_INGEST_REWRITE
# R1b: the card that used to ask was bookkeeping the owner had no opinion about).
# DB-backed; flip live. Default OFF until the goldens are migrated to expect
# confirmation (the rule deliberately changes entity status across notes).
ENTITY_PROMOTION_KEY = "entity_promotion"
ENTITY_PROMOTION_DEFAULT = False

# Reflexion (Loop 1) buffer-then-retry mode (docs/reference/ASSISTANT.md "Self-improvement
# loops", Phase-5 Track R). DEFAULT is verify-and-annotate (mode b): a
# critique-worthy /chat turn streams normally and emits a `verdict` event after
# `done` (no retry, zero extra model calls — the verifiers are pure). This flag,
# when ON, opts into mode (a): the turn is produced non-streaming, the verifiers
# run, and the answer may be re-produced (strict-improvement, capped at N=2)
# BEFORE any token streams — so the user sees a spinner instead of a live token
# stream until verification clears. That latency tradeoff is why it is off by
# default. Reflexion spend is bound by the ordinary per-turn cost guardrail
# (Guardrails.max_cost_tokens), NOT the self-improvement budget. DB-backed; flip
# live (a settings upsert) with no redeploy.
REFLEXION_BUFFER_RETRY_KEY = "reflexion_buffer_retry"
REFLEXION_BUFFER_RETRY_DEFAULT = False

# The dispatcher's enqueue mode (docs/archive/WORKFLOW_ENGINE_PLAN.md §5 Wave 2, §E7a):
# "shadow" computes the would-be enqueue + diffs it but never enqueues; "live"
# (the default since the Wave-2 cutover, Sub-task C) actually enqueues the engine's
# resolved jobs — the engine now OWNS the note->ingest, ingest->integrate, and
# resolution->consolidate paths, and the three hardcoded enqueues that twinned those
# events have been removed; "off" silences the dispatcher tick entirely. Separate
# from the master `workflow_dispatch` on/off switch (dispatcher.WORKFLOW_DISPATCH_KEY):
# that gate, when false, stops the tick regardless of mode. DB-backed, read live so
# an operator can ROLL BACK live with a single settings upsert (no redeploy): set
# mode "shadow" to stop the engine enqueuing, or set the master switch false to stop
# the tick — but with the hardcoded enqueues gone, only the reconcilers
# (backfill_pending_notes / backfill_pending_integration, now recurring) would then
# pick up new notes, so a rollback to shadow is a degraded mode, not the old path.
# Default flipped shadow->live at the cutover: the diff was clean and the engine is
# the live path; an unrecognized stored value still falls back to "shadow"
# (workflow_dispatch_mode getter) — a junk value never reads as the active enqueue.
WorkflowDispatchMode = Literal["shadow", "live", "off"]
WORKFLOW_DISPATCH_MODES: tuple[WorkflowDispatchMode, ...] = ("shadow", "live", "off")
# The deploy default when NO row is stored (an absent setting): the cutover made this
# "live" — the engine is the active enqueue path.
WORKFLOW_DISPATCH_MODE_DEFAULT: WorkflowDispatchMode = "live"
# The fail-closed fallback for a PRESENT but unrecognized stored value — distinct
# from the absent-row default: a junk/corrupt mode must read diff-only ("shadow"),
# never the active enqueue, even though the deploy default is now "live". Only an
# absent row earns the live default; corrupt input degrades to shadow until fixed.
WORKFLOW_DISPATCH_MODE_FALLBACK: WorkflowDispatchMode = "shadow"
WORKFLOW_DISPATCH_MODE_KEY = "workflow_dispatch_mode"


def _dedup_str_list(raw: object) -> list[str]:
    """The sanitize shared by the catalog-id list settings (availability, install/remove queues —
    there is no "staged" list; staging is a dry-run that persists nothing):
    a non-list store, or non-string / duplicate entries, are dropped — first-seen
    order preserved. A junk store must never read as a model id."""
    if not isinstance(raw, list):
        return []
    seen: set[str] = set()
    out: list[str] = []
    for item in raw:
        if isinstance(item, str) and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _sdr_gain(raw: object) -> str:
    """One radio's stored tuner gain, or "" for unset. Never raises.

    Only the MEASURED rungs and `auto` survive, so a stored value this build does not
    recognize reads as no choice at all rather than reaching `rtl_fm -g` or
    `setGain` as a number nobody measured."""
    return raw if isinstance(raw, str) and raw in GAIN_CHOICES else ""


def _sdr_upconverter_hz(raw: object) -> int:
    """One radio's stored converter offset in Hz, or 0 for none. Never raises.

    Bounded at both ends, and `bool` excluded because `True` is an `int` in Python and
    a radio tuned 1 Hz high is a radio nobody can debug. Out of range reads as NO
    converter, which is the one fallback that cannot mis-tune: it is what the box did
    before this field existed."""
    if isinstance(raw, bool) or not isinstance(raw, int):
        return 0
    return raw if 0 <= raw <= UPCONVERTER_MAX_HZ else 0


def _is_time(value: Any) -> bool:
    # A stored expiry: a number, and not a bool (which is an int to isinstance).
    return isinstance(value, int | float) and not isinstance(value, bool)


def parse_chat_retention(raw: object) -> tuple[int | None, str]:
    """The stored new-chat retention as `(days, action)`; anything unrecognised reads as forever,
    so a bad row can never start deleting chats."""
    if not isinstance(raw, dict):
        return (None, "archive")
    days, action = raw.get("days"), raw.get("action")
    if isinstance(days, bool) or days not in (7, 30, 90, 365):
        days = None
    return (days, action if action in ("archive", "delete") else "archive")


class SqlSettingsStore:
    def __init__(self, maker: async_sessionmaker[AsyncSession]):
        self._maker = maker

    async def get(self, ctx: SessionContext, key: str, default: Any = None) -> Any:
        # value::text + json.loads — the queue's jsonb pattern; raw asyncpg
        # rows would otherwise hand back the JSON as an undecoded string.
        async with scoped_session(self._maker, ctx) as session:
            raw = (
                await session.execute(
                    text("SELECT value::text FROM app.settings WHERE key = :key"),
                    {"key": key},
                )
            ).scalar_one_or_none()
        return default if raw is None else json.loads(raw)

    async def upsert(self, ctx: SessionContext, key: str, value: Any) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "INSERT INTO app.settings (key, value)"
                    " VALUES (:key, cast(:value AS jsonb))"
                    " ON CONFLICT (key) DO UPDATE"
                    " SET value = excluded.value, updated_at = now()"
                ),
                {"key": key, "value": json.dumps(value)},
            )

    async def image_analysis_mode(self, ctx: SessionContext) -> ImageAnalysisMode:
        """The configured mode, defaulting (and falling back on any
        unrecognized stored value) to full analysis."""
        mode = await self.get(ctx, IMAGE_ANALYSIS_KEY, IMAGE_ANALYSIS_DEFAULT)
        return (
            cast(ImageAnalysisMode, mode)
            if mode in IMAGE_ANALYSIS_MODES
            else (IMAGE_ANALYSIS_DEFAULT)
        )

    async def predicate_canonicalization(self, ctx: SessionContext) -> bool:
        """Whether the held-fact predicate-suggestion picker is on (the only
        surface this key still gates). Defaults ON; an explicit `false` (or any
        non-true value) disables it."""
        return await self.get(ctx, PREDICATE_CANON_KEY, PREDICATE_CANON_DEFAULT) is True

    async def value_shape_enforce(self, ctx: SessionContext) -> bool:
        """Whether a shape-violating value_json is DROPPED (vs only logged).
        Defaults ON; an explicit `false` (or any non-true value) disables it."""
        return await self.get(ctx, VALUE_SHAPE_ENFORCE_KEY, VALUE_SHAPE_ENFORCE_DEFAULT) is True

    async def owner_timezone(self, ctx: SessionContext) -> str | None:
        """The owner's IANA display timezone, or None when unset or unrecognized
        (callers fall back to UTC). An unknown stored value is treated as unset
        rather than trusted — a bad zone must never crash a render."""
        tz = await self.get(ctx, OWNER_TIMEZONE_KEY, None)
        return tz if isinstance(tz, str) and is_valid_timezone(tz) else None

    async def owner_callsign(self, ctx: SessionContext) -> str | None:
        """The owner's amateur callsign, upper-cased, or None when unset.

        Unset is a legitimate state with a real consequence — "my traffic" cannot be
        computed — so callers say so rather than guessing or matching nothing."""
        call = await self.get(ctx, OWNER_CALLSIGN_KEY, None)
        return call.strip().upper() if isinstance(call, str) and call.strip() else None

    async def minecraft_gamertag(self, ctx: SessionContext) -> str | None:
        """The owner's Minecraft gamertag, or None when unset."""
        tag = await self.get(ctx, MINECRAFT_GAMERTAG_KEY, None)
        return tag.strip() if isinstance(tag, str) and tag.strip() else None

    async def gmail_credentials(self, ctx: SessionContext) -> tuple[str, str, str]:
        """The stored (client_id, client_secret, refresh_token) — each "" when unset.
        The caller falls back to the JBRAIN_GMAIL_* env values for any blank field."""
        return (
            str(await self.get(ctx, GMAIL_CLIENT_ID_KEY, "") or ""),
            str(await self.get(ctx, GMAIL_CLIENT_SECRET_KEY, "") or ""),
            str(await self.get(ctx, GMAIL_REFRESH_TOKEN_KEY, "") or ""),
        )

    async def set_gmail_credentials(
        self,
        ctx: SessionContext,
        *,
        client_id: str | None = None,
        client_secret: str | None = None,
        refresh_token: str | None = None,
    ) -> None:
        """Upsert only the provided fields (None = leave as-is), so a partial save
        from the panel doesn't wipe the others."""
        if client_id is not None:
            await self.upsert(ctx, GMAIL_CLIENT_ID_KEY, client_id)
        if client_secret is not None:
            await self.upsert(ctx, GMAIL_CLIENT_SECRET_KEY, client_secret)
        if refresh_token is not None:
            await self.upsert(ctx, GMAIL_REFRESH_TOKEN_KEY, refresh_token)

    async def tavily_enabled(self, ctx: SessionContext) -> bool:
        """Whether the hosted Tavily Extract recovery tier is enabled. DEFAULTS ON (the
        single-owner box ships it enabled); only an explicit `false` (or any non-true value)
        disables it. Inert regardless until a key is set (see tavily_api_key)."""
        return await self.get(ctx, TAVILY_ENABLED_KEY, TAVILY_ENABLED_DEFAULT) is True

    async def tavily_api_key(self, ctx: SessionContext) -> str:
        """The stored Tavily API key, or "" when unset — the caller falls back to the
        JBRAIN_TAVILY_API_KEY env value when this is blank (the Gmail-credentials precedent).
        A non-string store reads as unset — junk never reads as a key."""
        raw = await self.get(ctx, TAVILY_API_KEY_KEY, "")
        return raw if isinstance(raw, str) else ""

    async def set_tavily_enabled(self, ctx: SessionContext, enabled: bool) -> None:
        """Flip the Tavily tier on/off (the manual service toggle). Stored as a plain bool."""
        await self.upsert(ctx, TAVILY_ENABLED_KEY, bool(enabled))

    async def set_tavily_api_key(self, ctx: SessionContext, api_key: str) -> None:
        """Store the Tavily API key from the Settings panel; "" clears it back to the env
        fallback. The value is never echoed back on read (the API reports only whether one
        is set), like the Gmail client secret."""
        await self.upsert(ctx, TAVILY_API_KEY_KEY, api_key)

    async def tavily_health(self, ctx: SessionContext) -> object:
        """The stored Tavily health record (raw; `HealthState.parse` sanitizes it), or None."""
        return await self.get(ctx, TAVILY_HEALTH_KEY, None)

    async def set_tavily_health(self, ctx: SessionContext, record: dict[str, str]) -> None:
        await self.upsert(ctx, TAVILY_HEALTH_KEY, record)

    async def brave_enabled(self, ctx: SessionContext) -> bool:
        """Whether the Brave tier is on. DEFAULTS ON like Tavily's, inert until a key is set."""
        return await self.get(ctx, BRAVE_ENABLED_KEY, BRAVE_ENABLED_DEFAULT) is True

    async def set_brave_enabled(self, ctx: SessionContext, enabled: bool) -> None:
        await self.upsert(ctx, BRAVE_ENABLED_KEY, bool(enabled))

    async def brave_api_key(self, ctx: SessionContext) -> str:
        """The stored Brave key, or "" (the caller falls back to JBRAIN_BRAVE_API_KEY). A
        non-string store reads as unset. Never echoed back by the API."""
        raw = await self.get(ctx, BRAVE_API_KEY_KEY, "")
        return raw if isinstance(raw, str) else ""

    async def set_brave_api_key(self, ctx: SessionContext, api_key: str) -> None:
        """Store the key; "" clears it back to the env fallback."""
        await self.upsert(ctx, BRAVE_API_KEY_KEY, api_key)

    async def brave_monthly_budget(self, ctx: SessionContext) -> int:
        """Queries per calendar month. A junk or out-of-range store reads as the default, so a
        bad value can never mean "unlimited"."""
        raw = await self.get(ctx, BRAVE_BUDGET_KEY, BRAVE_BUDGET_DEFAULT)
        if isinstance(raw, bool) or not isinstance(raw, int):
            return BRAVE_BUDGET_DEFAULT
        return raw if BRAVE_BUDGET_MIN <= raw <= BRAVE_BUDGET_MAX else BRAVE_BUDGET_DEFAULT

    async def set_brave_monthly_budget(self, ctx: SessionContext, budget: int) -> None:
        await self.upsert(ctx, BRAVE_BUDGET_KEY, int(budget))

    async def brave_usage(self, ctx: SessionContext) -> object:
        """The raw usage record (`jbrain.web.search.usage_count` sanitizes it), or None."""
        return await self.get(ctx, BRAVE_USAGE_KEY, None)

    async def set_brave_usage(self, ctx: SessionContext, record: dict[str, object]) -> None:
        await self.upsert(ctx, BRAVE_USAGE_KEY, record)

    async def brave_last_error(self, ctx: SessionContext) -> object:
        """The raw last-failure record ({"detail", "at"}), or None."""
        return await self.get(ctx, BRAVE_LAST_ERROR_KEY, None)

    async def set_brave_last_error(self, ctx: SessionContext, record: dict[str, str]) -> None:
        await self.upsert(ctx, BRAVE_LAST_ERROR_KEY, record)

    async def moltbook_api_key(self, ctx: SessionContext) -> str:
        """The stored Moltbook bearer key, or "" when unset — the caller falls back to the
        JBRAIN_MOLTBOOK_API_KEY env value when this is blank. Never echoed back on read (the
        API reports only whether one is set). A non-string store reads as unset."""
        raw = await self.get(ctx, MOLTBOOK_API_KEY_KEY, "")
        return raw if isinstance(raw, str) else ""

    async def moltbook_handle(self, ctx: SessionContext) -> str:
        """jmolt's published Moltbook handle (the agent name it registered under)."""
        raw = await self.get(ctx, MOLTBOOK_HANDLE_KEY, "")
        return raw if isinstance(raw, str) else ""

    async def moltbook_autonomy(self, ctx: SessionContext) -> bool:
        """Whether staged writes auto-release (the autonomy switch). DEFAULTS OFF — every
        write queues for owner review until the owner deliberately turns this on. M7: this
        is owner-only and no agent tool can flip it."""
        return await self.get(ctx, MOLTBOOK_AUTONOMY_KEY, MOLTBOOK_AUTONOMY_DEFAULT) is True

    async def moltbook_killed(self, ctx: SessionContext) -> bool:
        """Whether the global Moltbook kill/pause is engaged (halts the nightly lane + drip
        sweep independent of the autonomy switch). DEFAULTS OFF. M6: auto-engaged on
        suspension/tamper, and owner-operable from the PWA + debug API."""
        return await self.get(ctx, MOLTBOOK_KILL_KEY, MOLTBOOK_KILL_DEFAULT) is True

    async def moltbook_disclosure(self, ctx: SessionContext) -> str:
        """The fixed honest disclosure line prepended to jmolt's self-authored bio (M-bio)."""
        raw = await self.get(ctx, MOLTBOOK_DISCLOSURE_KEY, MOLTBOOK_DISCLOSURE_DEFAULT)
        return raw if isinstance(raw, str) and raw.strip() else MOLTBOOK_DISCLOSURE_DEFAULT

    async def set_moltbook_api_key(self, ctx: SessionContext, api_key: str) -> None:
        """Store (or clear, with "") jmolt's Moltbook bearer key. Never echoed back."""
        await self.upsert(ctx, MOLTBOOK_API_KEY_KEY, api_key)

    async def set_moltbook_handle(self, ctx: SessionContext, handle: str) -> None:
        await self.upsert(ctx, MOLTBOOK_HANDLE_KEY, handle)

    async def set_moltbook_autonomy(self, ctx: SessionContext, on: bool) -> None:
        """Flip the autonomy switch. Owner-only; auto-reverted to OFF on suspension/tamper."""
        await self.upsert(ctx, MOLTBOOK_AUTONOMY_KEY, bool(on))

    async def set_moltbook_killed(self, ctx: SessionContext, killed: bool) -> None:
        """Engage/release the global Moltbook kill/pause."""
        await self.upsert(ctx, MOLTBOOK_KILL_KEY, bool(killed))

    async def set_moltbook_disclosure(self, ctx: SessionContext, line: str) -> None:
        await self.upsert(ctx, MOLTBOOK_DISCLOSURE_KEY, line)

    async def moltbook_advisory_note(self, ctx: SessionContext) -> str:
        """The owner's advisory note to jmolt (injected fenced into the next night's first
        sitting), or "" when unset. Free text the human edits in the PWA."""
        raw = await self.get(ctx, MOLTBOOK_ADVISORY_NOTE_KEY, "")
        return raw if isinstance(raw, str) else ""

    async def set_moltbook_advisory_note(self, ctx: SessionContext, note: str) -> None:
        """Store (or clear, with "") the owner's advisory note to jmolt."""
        await self.upsert(ctx, MOLTBOOK_ADVISORY_NOTE_KEY, note)

    async def moltbook_night_deadline(self, ctx: SessionContext) -> str:
        """ISO timestamp when the in-flight nightly hour ends, or "" when no night is
        running. The `time_left` tool reads this to tell jmolt how much of its hour is
        left — set at run start, cleared when the night ends (jmolt_night.py)."""
        raw = await self.get(ctx, MOLTBOOK_NIGHT_DEADLINE_KEY, "")
        return raw if isinstance(raw, str) else ""

    async def set_moltbook_night_deadline(self, ctx: SessionContext, iso: str) -> None:
        """Stamp (or clear, with "") the in-flight night's end time."""
        await self.upsert(ctx, MOLTBOOK_NIGHT_DEADLINE_KEY, iso)

    async def moltbook_last_night(self, ctx: SessionContext) -> str:
        """The owner-local date (ISO `YYYY-MM-DD`) of jmolt's most recent nightly run, or
        "" if never. Persisted so the once-per-night guard survives a process restart
        inside the fire window (a restart must not double-launch a night)."""
        raw = await self.get(ctx, MOLTBOOK_LAST_NIGHT_KEY, "")
        return raw if isinstance(raw, str) else ""

    async def set_moltbook_last_night(self, ctx: SessionContext, iso_date: str) -> None:
        await self.upsert(ctx, MOLTBOOK_LAST_NIGHT_KEY, iso_date)

    async def moltbook_drip_last_swept(self, ctx: SessionContext) -> str:
        """ISO timestamp of the drip sweep's most recent tick, or "" if it has not run since
        the setting was introduced. Lets the PWA show "drip last ran …" — the sweep persists
        nothing else about its 60-second cadence."""
        raw = await self.get(ctx, MOLTBOOK_DRIP_SWEPT_KEY, "")
        return raw if isinstance(raw, str) else ""

    async def set_moltbook_drip_last_swept(self, ctx: SessionContext, iso: str) -> None:
        await self.upsert(ctx, MOLTBOOK_DRIP_SWEPT_KEY, iso)

    async def moltbook_last_digest(self, ctx: SessionContext) -> str:
        raw = await self.get(ctx, MOLTBOOK_LAST_DIGEST_KEY, "")
        return raw if isinstance(raw, str) else ""

    async def set_moltbook_last_digest(self, ctx: SessionContext, iso_date: str) -> None:
        await self.upsert(ctx, MOLTBOOK_LAST_DIGEST_KEY, iso_date)

    async def moltbook_night_enabled(self, ctx: SessionContext) -> bool:
        """Whether the nightly run fires (owner control, independent of the global kill)."""
        return (
            await self.get(ctx, MOLTBOOK_NIGHT_ENABLED_KEY, MOLTBOOK_NIGHT_ENABLED_DEFAULT) is True
        )

    async def set_moltbook_night_enabled(self, ctx: SessionContext, on: bool) -> None:
        await self.upsert(ctx, MOLTBOOK_NIGHT_ENABLED_KEY, bool(on))

    async def moltbook_night_hour(self, ctx: SessionContext) -> int:
        """The owner-local hour (0–23) the nightly run fires; clamped to a valid hour."""
        raw = await self.get(ctx, MOLTBOOK_NIGHT_HOUR_KEY, MOLTBOOK_NIGHT_HOUR_DEFAULT)
        try:
            return max(0, min(23, int(raw)))
        except (TypeError, ValueError):
            return MOLTBOOK_NIGHT_HOUR_DEFAULT

    async def set_moltbook_night_hour(self, ctx: SessionContext, hour: int) -> None:
        await self.upsert(ctx, MOLTBOOK_NIGHT_HOUR_KEY, max(0, min(23, int(hour))))

    async def moltbook_account_state(self, ctx: SessionContext) -> str:
        """The last-observed account/integrity state (M21/M22) — "ok" until the watcher
        records otherwise."""
        raw = await self.get(ctx, MOLTBOOK_STATE_KEY, MOLTBOOK_STATE_DEFAULT)
        return raw if isinstance(raw, str) and raw.strip() else MOLTBOOK_STATE_DEFAULT

    async def set_moltbook_account_state(self, ctx: SessionContext, state: str) -> None:
        await self.upsert(ctx, MOLTBOOK_STATE_KEY, state)

    async def moltbook_integrity_last_pass(self, ctx: SessionContext) -> str:
        """ISO timestamp of the integrity watch's last completed pass, or "" if it has never
        run. See MOLTBOOK_INTEGRITY_HEARTBEAT_KEY: without this, a watch that has never
        executed is indistinguishable from one that has found nothing wrong for a week."""
        raw = await self.get(ctx, MOLTBOOK_INTEGRITY_HEARTBEAT_KEY, "")
        return raw if isinstance(raw, str) else ""

    async def set_moltbook_integrity_last_pass(self, ctx: SessionContext, when: str) -> None:
        await self.upsert(ctx, MOLTBOOK_INTEGRITY_HEARTBEAT_KEY, when)

    async def moltbook_verify_fail_streak(self, ctx: SessionContext) -> int:
        raw = await self.get(ctx, MOLTBOOK_FAIL_STREAK_KEY, 0)
        return raw if isinstance(raw, int) else 0

    async def set_moltbook_verify_fail_streak(self, ctx: SessionContext, n: int) -> None:
        await self.upsert(ctx, MOLTBOOK_FAIL_STREAK_KEY, int(n))

    async def entity_promotion(self, ctx: SessionContext) -> bool:
        """Whether provisional->confirmed entity promotion is on (docs/reference/entity.md).
        Defaults OFF; an explicit `true` enables it."""
        return await self.get(ctx, ENTITY_PROMOTION_KEY, ENTITY_PROMOTION_DEFAULT) is True

    async def reflexion_buffer_retry(self, ctx: SessionContext) -> bool:
        """Whether Reflexion's opt-in buffer-then-retry mode (a) is on (Track R).
        Defaults OFF — the default is verify-and-annotate (mode b), which streams
        normally. An explicit `true` enables the spinner-latency retry path; any
        non-true value reads as off."""
        return (
            await self.get(ctx, REFLEXION_BUFFER_RETRY_KEY, REFLEXION_BUFFER_RETRY_DEFAULT) is True
        )

    async def wiki_build_kill_switch(self, ctx: SessionContext) -> bool:
        """Whether the wiki-build kill-switch is engaged. When on, the builder refuses to
        spend. Defaults OFF; only an explicit `true` engages it."""
        return (
            await self.get(ctx, WIKI_BUILD_KILL_SWITCH_KEY, WIKI_BUILD_KILL_SWITCH_DEFAULT) is True
        )

    async def wiki_build_daily_budget(self, ctx: SessionContext) -> int:
        """The per-day wiki-build TOKEN budget, separate from self-improvement. A malformed
        or non-positive stored value falls back to the default (fail-closed: junk is never
        unlimited)."""
        raw = await self.get(ctx, WIKI_BUILD_BUDGET_KEY, WIKI_BUILD_BUDGET_DEFAULT)
        return (
            raw
            if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0
            else WIKI_BUILD_BUDGET_DEFAULT
        )

    async def wiki_build_spent_today(self, ctx: SessionContext, *, day: str) -> int:
        """Tokens spent on wiki builds on UTC date `day` (a per-day settings row, no table).
        Absent/malformed = 0."""
        raw = await self.get(ctx, WIKI_BUILD_SPEND_PREFIX + day, 0)
        return raw if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0 else 0

    async def record_wiki_build_spend(self, ctx: SessionContext, *, day: str, tokens: int) -> None:
        """Add `tokens` to UTC date `day`'s wiki-build tally (read-modify-write). A negative
        delta is clamped to 0 so a bad caller can never refund the budget."""
        current = await self.wiki_build_spent_today(ctx, day=day)
        await self.upsert(ctx, WIKI_BUILD_SPEND_PREFIX + day, current + max(tokens, 0))

    async def wiki_lint_kill_switch(self, ctx: SessionContext) -> bool:
        """Whether the wiki_lint (Wave B) verifier kill-switch is engaged. Defaults OFF."""
        return await self.get(ctx, WIKI_LINT_KILL_SWITCH_KEY, WIKI_LINT_KILL_SWITCH_DEFAULT) is True

    async def wiki_lint_daily_budget(self, ctx: SessionContext) -> int:
        """The per-day wiki_lint verifier TOKEN budget, separate from the wiki BUILD budget. A
        malformed or non-positive stored value falls back to the default (fail-closed)."""
        raw = await self.get(ctx, WIKI_LINT_BUDGET_KEY, WIKI_LINT_BUDGET_DEFAULT)
        return (
            raw
            if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0
            else WIKI_LINT_BUDGET_DEFAULT
        )

    async def wiki_lint_spent_today(self, ctx: SessionContext, *, day: str) -> int:
        """Tokens spent on wiki_lint verification on UTC date `day`. Absent/malformed = 0."""
        raw = await self.get(ctx, WIKI_LINT_SPEND_PREFIX + day, 0)
        return raw if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0 else 0

    async def record_wiki_lint_spend(self, ctx: SessionContext, *, day: str, tokens: int) -> None:
        """Add `tokens` to UTC date `day`'s wiki_lint tally. A negative delta is clamped to 0."""
        current = await self.wiki_lint_spent_today(ctx, day=day)
        await self.upsert(ctx, WIKI_LINT_SPEND_PREFIX + day, current + max(tokens, 0))

    async def workflow_dispatch_mode(self, ctx: SessionContext) -> WorkflowDispatchMode:
        """The dispatcher's enqueue mode: "live" (the default since the Wave-2 cutover
        — actually enqueue, the engine owns the path), "shadow" (diff only, never
        enqueue — now a degraded rollback, see WORKFLOW_DISPATCH_MODE_DEFAULT), or
        "off". An unrecognized stored value falls back to "shadow": a junk mode must
        never read as "live" off corrupt input (it stays diff-only until corrected)."""
        mode = await self.get(ctx, WORKFLOW_DISPATCH_MODE_KEY, WORKFLOW_DISPATCH_MODE_DEFAULT)
        return (
            cast(WorkflowDispatchMode, mode)
            if mode in WORKFLOW_DISPATCH_MODES
            else WORKFLOW_DISPATCH_MODE_FALLBACK
        )

    async def llm_task_overrides(self, ctx: SessionContext) -> dict[str, dict[str, str]]:
        """The live per-task LLM routing/reasoning overrides, sanitized.

        Defensive on read — this feeds every LLM call, so a malformed stored
        value (wrong types, bad effort, junk keys) is dropped rather than allowed
        to crash a call. Only `spec` (str) and `reasoning_effort` (a known effort)
        survive; a task entry with neither is omitted entirely. A spec of a removed cloud
        provider is dropped too, so the task follows `agent.turn` and the settings screen
        shows that instead of a model that no longer exists."""
        raw = await self.get(ctx, LLM_TASK_OVERRIDES_KEY, {})
        if not isinstance(raw, dict):
            return {}
        clean: dict[str, dict[str, str]] = {}
        for task, entry in raw.items():
            if not isinstance(task, str) or not isinstance(entry, dict):
                continue
            sane: dict[str, str] = {}
            spec = entry.get("spec")
            if isinstance(spec, str) and local_catalog.retired_spec(spec):
                # Its effort was picked for that cloud model; the task now follows the chat
                # model, which should not inherit it.
                continue
            if isinstance(spec, str) and spec:
                sane["spec"] = spec
            effort = entry.get("reasoning_effort")
            if effort in _VALID_REASONING_EFFORTS:
                sane["reasoning_effort"] = effort
            if sane:
                clean[task] = sane
        return clean

    async def sdr_radios(self, ctx: SessionContext) -> dict[str, Radio]:
        """Every radio the owner has described, by serial.

        Defensive on read, like `llm_task_overrides`: this decides which antenna a
        service listens through, and a malformed stored value must degrade to "general
        use" — the behavior of a box that has never opened this screen — rather than
        crash a tuner. An entry that is not a dict, or whose serial is not a string, is
        dropped entirely; individual bad FIELDS fall back one at a time."""
        raw = await self.get(ctx, SDR_RADIOS_KEY, {})
        if not isinstance(raw, dict):
            return {}
        clean: dict[str, Radio] = {}
        for serial, entry in raw.items():
            if not isinstance(serial, str) or not serial or not isinstance(entry, dict):
                continue
            name = entry.get("name")
            desc = entry.get("description")
            role = entry.get("role")
            clean[serial] = Radio(
                serial=serial,
                name=name[:SDR_RADIO_NAME_MAX] if isinstance(name, str) else "",
                description=desc[:SDR_RADIO_DESC_MAX] if isinstance(desc, str) else "",
                # An unknown role is NOT coerced to general: it means dedicated to a
                # service this build does not have, and quietly freeing that radio for
                # the tuner is the silent-substitution failure this whole feature exists
                # to stop. It stays reserved and unusable until the owner says otherwise.
                role=role[:SDR_RADIO_ROLE_MAX] if isinstance(role, str) and role else GENERAL,
                # UNSET is the fallback for both, and it is the opposite decision to the
                # role above — deliberately. An unreadable role could be a reservation a
                # newer build understands, so keeping it costs a radio nobody needed; an
                # unreadable gain or offset is a claim about the SIGNAL PATH, and a
                # half-read one would have the radio tune somewhere nobody asked for or
                # pin a gain nobody chose. Unset is the behavior of a box that never
                # opened this screen, which is the safe place to fail to.
                gain=_sdr_gain(entry.get("gain")),
                upconverter_hz=_sdr_upconverter_hz(entry.get("upconverter_hz")),
            )
        return clean

    async def set_sdr_radio(
        self,
        ctx: SessionContext,
        serial: str,
        *,
        name: str,
        description: str,
        role: str,
        gain: str = "",
        upconverter_hz: int = 0,
    ) -> dict[str, Radio]:
        """Describe one radio, leaving the others alone. Returns the whole map.

        Read-modify-write on one jsonb key, which is safe here because the only writer
        is the owner editing a settings screen — there is no concurrent updater to lose
        an entry to.

        The two tuning fields default to UNSET rather than to whatever is stored, because
        the card saves all of a radio at once: a caller that sent four fields and meant
        to leave the fifth alone would be a caller that could not clear it."""
        current = await self.get(ctx, SDR_RADIOS_KEY, {})
        entries = dict(current) if isinstance(current, dict) else {}
        entries[serial] = {
            "name": name.strip()[:SDR_RADIO_NAME_MAX],
            "description": description.strip()[:SDR_RADIO_DESC_MAX],
            "role": role.strip()[:SDR_RADIO_ROLE_MAX] or GENERAL,
            # Sanitized on the way IN as well as on the way out. The read is the guard
            # that matters — it is what a value written by an older build meets — but
            # storing junk here would leave the settings blob saying something the radio
            # never did, and the debug console reads the blob.
            "gain": _sdr_gain(gain),
            "upconverter_hz": _sdr_upconverter_hz(upconverter_hz),
        }
        await self.upsert(ctx, SDR_RADIOS_KEY, entries)
        return await self.sdr_radios(ctx)

    async def forget_sdr_radio(self, ctx: SessionContext, serial: str) -> dict[str, Radio]:
        """Drop a radio's description — for a dongle that is gone for good.

        Kept separate from setting it back to general use: a radio still on the desk and
        a radio sold last month are different states, and only one of them should keep
        holding a name in a list."""
        current = await self.get(ctx, SDR_RADIOS_KEY, {})
        entries = dict(current) if isinstance(current, dict) else {}
        entries.pop(serial, None)
        await self.upsert(ctx, SDR_RADIOS_KEY, entries)
        return await self.sdr_radios(ctx)

    async def browse_loop(self, ctx: SessionContext) -> str:
        """The browse sub-agent's loop, "fast" or "b1"; a missing or junk value is "fast"."""
        raw = await self.get(ctx, BROWSE_LOOP_KEY, BROWSE_LOOP_DEFAULT)
        return raw if raw in BROWSE_LOOPS else BROWSE_LOOP_DEFAULT

    async def growbot_priority(self, ctx: SessionContext) -> bool:
        """Whether a talking creature pauses the worker's background model work. On unless
        the owner stored an explicit `false`."""
        return await self.get(ctx, GROWBOT_PRIORITY_KEY, GROWBOT_PRIORITY_DEFAULT) is not False

    async def chat_retention_default(self, ctx: SessionContext) -> tuple[int | None, str]:
        """New chats' retention: `(days, action)`, `(None, "archive")` for forever."""
        return parse_chat_retention(await self.get(ctx, CHAT_RETENTION_DEFAULT_KEY, None))

    async def plans_auto_approve(self, ctx: SessionContext) -> bool:
        """Whether jerv's plans are approved as they are saved (the owner's Settings toggle)."""
        return await self.get(ctx, PLANS_AUTO_APPROVE_KEY, False) is True

    async def growbot_awake(self, ctx: SessionContext, now: float | None = None) -> bool:
        """Whether a creature is talking now (its lane's last stamp has not run out) and the
        owner left creature priority on."""
        until = await self.get(ctx, GROWBOT_AWAKE_UNTIL_KEY, 0)
        if not isinstance(until, int | float) or isinstance(until, bool):
            return False
        return until > (time.time() if now is None else now) and await self.growbot_priority(ctx)

    async def mark_growbot_awake(self, ctx: SessionContext, now: float | None = None) -> None:
        """Stamp the creature as talking for the next GROWBOT_AWAKE_S."""
        await self.upsert(
            ctx, GROWBOT_AWAKE_UNTIL_KEY, (time.time() if now is None else now) + GROWBOT_AWAKE_S
        )

    async def jcontrol_enabled(self, ctx: SessionContext) -> bool:
        """Whether Jerv's `jcontrol` tool may run. On until the owner turns it off."""
        return await self.get(ctx, JCONTROL_ENABLED_KEY, True) is True

    async def jerv_desktop_sid(self, ctx: SessionContext) -> str | None:
        """The sid of the desktop session Jerv may use, or None."""
        sid = await self.get(ctx, JERV_DESKTOP_SID_KEY, None)
        return sid if isinstance(sid, str) and sid else None

    async def jcontrol_write(self, ctx: SessionContext) -> bool:
        """Whether Jerv may act on a PC through JControl, not only look. Off by default."""
        return await self.get(ctx, JCONTROL_WRITE_KEY, False) is True

    async def jcontrol_text_free(self, ctx: SessionContext, chat_id: str | None) -> bool:
        """Whether Jerv may, in this chat, type text the owner didn't write or press a
        Windows-key shortcut without asking: Settings say "Always allow", or the owner
        approved a card for a while or for this chat."""
        if await self.get(ctx, JCONTROL_TEXT_KEY, "ask") == "allow":
            return True
        if not chat_id:
            return False
        grants = await self.get(ctx, JCONTROL_GRANTS_KEY, {})
        until = grants.get(chat_id) if isinstance(grants, dict) else None
        return isinstance(until, int | float) and _is_time(until) and until > time.time()

    async def grant_jcontrol_text(
        self, ctx: SessionContext, chat_id: str, minutes: int | None
    ) -> None:
        """Let this chat skip the card for `minutes`, or for the rest of it (None, which
        is JCONTROL_CHAT_GRANT_S). Expired and junk grants are dropped here, so the map
        stays as small as the live ones."""
        now = time.time()
        grants = await self.get(ctx, JCONTROL_GRANTS_KEY, {})
        kept = {
            k: v
            for k, v in (grants.items() if isinstance(grants, dict) else [])
            if _is_time(v) and v > now
        }
        kept[chat_id] = now + (JCONTROL_CHAT_GRANT_S if minutes is None else minutes * 60)
        await self.upsert(ctx, JCONTROL_GRANTS_KEY, kept)

    async def cast_granted(self, ctx: SessionContext, chat_id: str | None, tv_id: str) -> bool:
        """Whether the owner let Jerv cast to `tv_id` in this chat without a card."""
        if not chat_id:
            return False
        grants = await self.get(ctx, CAST_GRANTS_KEY, {})
        chat = grants.get(chat_id) if isinstance(grants, dict) else None
        until = chat.get(tv_id) if isinstance(chat, dict) else None
        return isinstance(until, int | float) and _is_time(until) and until > time.time()

    async def grant_cast(self, ctx: SessionContext, chat_id: str, tv_id: str) -> None:
        """Let this chat cast to `tv_id` without a card for the rest of it (as long as
        JCONTROL_CHAT_GRANT_S, for the reason that names). Expired and junk entries are
        dropped here, so the map stays as small as the live grants."""
        now = time.time()
        grants = await self.get(ctx, CAST_GRANTS_KEY, {})
        kept: dict[str, dict[str, float]] = {}
        for chat, tvs in grants.items() if isinstance(grants, dict) else []:
            live = {
                str(t): v
                for t, v in (tvs.items() if isinstance(tvs, dict) else [])
                if _is_time(v) and v > now
            }
            if live:
                kept[str(chat)] = live
        kept.setdefault(chat_id, {})[tv_id] = now + JCONTROL_CHAT_GRANT_S
        await self.upsert(ctx, CAST_GRANTS_KEY, kept)

    async def brain_llm_stream(self, ctx: SessionContext) -> bool:
        """Whether real LLM prompt/answer text is streamed to the on-box wall display.
        Defaults OFF; only an explicit `true` enables it (any non-true value reads as
        off, so owner text never rides the unauthenticated display off a junk value)."""
        return await self.get(ctx, BRAIN_LLM_STREAM_KEY, BRAIN_LLM_STREAM_DEFAULT) is True

    async def brain_read_aloud(self, ctx: SessionContext) -> bool:
        """Whether the on-box wall display reads its streamed turns aloud (shows/enables
        its Kokoro voice panel). Defaults OFF; only an explicit `true` enables it (any
        non-true value reads as off)."""
        return await self.get(ctx, BRAIN_READ_ALOUD_KEY, BRAIN_READ_ALOUD_DEFAULT) is True

    async def brain_answer_voice(self, ctx: SessionContext) -> str:
        """The Kokoro voice id the read-aloud speaks answers in. Defaults to af_heart; a
        non-string or empty stored value reads as the default so read-aloud always has
        a valid voice."""
        raw = await self.get(ctx, BRAIN_ANSWER_VOICE_KEY, BRAIN_ANSWER_VOICE_DEFAULT)
        return raw if isinstance(raw, str) and raw else BRAIN_ANSWER_VOICE_DEFAULT

    async def brain_read_aloud_engine(self, ctx: SessionContext) -> ReadAloudEngine:
        """Which engine the PWA read-aloud renders with — "piper" (on-box, native
        fallback) or "native". Defaults to piper; an unrecognized value reads as the
        default."""
        raw = await self.get(ctx, BRAIN_READ_ALOUD_ENGINE_KEY, BRAIN_READ_ALOUD_ENGINE_DEFAULT)
        return (
            cast(ReadAloudEngine, raw)
            if raw in READ_ALOUD_ENGINES
            else BRAIN_READ_ALOUD_ENGINE_DEFAULT
        )

    async def stt_engine(self, ctx: SessionContext) -> SttEngine:
        """Which engine transcribes speech: "parakeet" (default) or "whisper"."""
        raw = await self.get(ctx, STT_ENGINE_KEY, STT_ENGINE_DEFAULT)
        return cast(SttEngine, raw) if raw in STT_ENGINES else STT_ENGINE_DEFAULT

    async def brain_answer_speed(self, ctx: SessionContext) -> float:
        """Read-aloud speed multiplier (Kokoro's native rate). Defaults to 1.0×; a non-numeric
        stored value reads as the default and any value is clamped to the box's [0.5, 2.0]."""
        raw = await self.get(ctx, BRAIN_ANSWER_SPEED_KEY, BRAIN_ANSWER_SPEED_DEFAULT)
        try:
            val = float(cast(float, raw))
        except (TypeError, ValueError):
            return BRAIN_ANSWER_SPEED_DEFAULT
        return max(BRAIN_ANSWER_SPEED_MIN, min(BRAIN_ANSWER_SPEED_MAX, val))

    async def brain_answer_pitch(self, ctx: SessionContext) -> float:
        """Read-aloud pitch shift in semitones (post-render). Defaults to 0 (no shift); a
        non-numeric stored value reads as the default and any value is clamped to ±12."""
        raw = await self.get(ctx, BRAIN_ANSWER_PITCH_KEY, BRAIN_ANSWER_PITCH_DEFAULT)
        try:
            val = float(cast(float, raw))
        except (TypeError, ValueError):
            return BRAIN_ANSWER_PITCH_DEFAULT
        return max(-BRAIN_ANSWER_PITCH_MAX_ST, min(BRAIN_ANSWER_PITCH_MAX_ST, val))

    async def brain_answer_chorus(self, ctx: SessionContext) -> bool:
        """Whether the read-aloud applies the chorus effect. Defaults OFF; only an explicit
        `true` enables it (any non-true value reads as off)."""
        return await self.get(ctx, BRAIN_ANSWER_CHORUS_KEY, BRAIN_ANSWER_CHORUS_DEFAULT) is True

    async def brain_answer_robot(self, ctx: SessionContext) -> bool:
        """Whether the read-aloud applies the robot voice character. Defaults OFF; only an
        explicit `true` enables it (any non-true value reads as off)."""
        return await self.get(ctx, BRAIN_ANSWER_ROBOT_KEY, BRAIN_ANSWER_ROBOT_DEFAULT) is True

    async def local_llm_auto_update(self, ctx: SessionContext) -> bool:
        """Whether an update tracks the newest llama.cpp and smoke-tests it. Defaults ON;
        only an explicit `false` disables it (any non-false value reads as on)."""
        stored = await self.get(ctx, LOCAL_LLM_AUTO_UPDATE_KEY, LOCAL_LLM_AUTO_UPDATE_DEFAULT)
        return stored is not False

    async def base_image_refresh(self, ctx: SessionContext) -> bool:
        """Whether an update periodically rebuilds on fresh base images. Defaults ON; only
        an explicit `false` disables it (any non-false value reads as on)."""
        stored = await self.get(ctx, BASE_IMAGE_REFRESH_KEY, BASE_IMAGE_REFRESH_DEFAULT)
        return stored is not False

    async def local_llm_patch_restore_checkpoint(self, ctx: SessionContext) -> bool:
        """Whether an update rebuilds the gateway with the patched llama-server (fast qwen
        MTP-hybrid loads). Defaults OFF; only an explicit `true` enables it (any non-true
        value reads as off)."""
        stored = await self.get(
            ctx,
            LOCAL_LLM_PATCH_RESTORE_CHECKPOINT_KEY,
            LOCAL_LLM_PATCH_RESTORE_CHECKPOINT_DEFAULT,
        )
        return stored is True

    async def llm_kv_prefix_budget_gb(self, ctx: SessionContext) -> int:
        """The prompt cache's disk allowance in GiB. Defaults to 100; a stored value outside
        1..500 is ignored rather than trusted, because this number bounds a delete loop."""
        stored = await self.get(ctx, LLM_KV_PREFIX_BUDGET_GB_KEY, LLM_KV_PREFIX_BUDGET_GB_DEFAULT)
        if isinstance(stored, int) and not isinstance(stored, bool) and 1 <= stored <= 500:
            return stored
        return LLM_KV_PREFIX_BUDGET_GB_DEFAULT

    async def llm_kv_conversation_cache(self, ctx: SessionContext) -> bool:
        """Whether conversation files are saved and restored. Defaults ON when unset; a stored
        value that is not a boolean reads as OFF — this gates writing chat state to disk, so
        junk must never turn it on."""
        stored = await self.get(
            ctx, LLM_KV_CONVERSATION_CACHE_KEY, LLM_KV_CONVERSATION_CACHE_DEFAULT
        )
        return stored is True

    async def llm_slot_idle_timeout_min(self, ctx: SessionContext) -> int:
        """The conversation-slot idle timeout in minutes. A stored value outside its bounds
        reads as the default: it drives an erase loop, so junk must not make it fire early."""
        stored = await self.get(
            ctx, LLM_SLOT_IDLE_TIMEOUT_MIN_KEY, LLM_SLOT_IDLE_TIMEOUT_MIN_DEFAULT
        )
        if (
            isinstance(stored, int)
            and not isinstance(stored, bool)
            and LLM_SLOT_IDLE_TIMEOUT_MIN_MIN <= stored <= LLM_SLOT_IDLE_TIMEOUT_MIN_MAX
        ):
            return stored
        return LLM_SLOT_IDLE_TIMEOUT_MIN_DEFAULT

    async def image_keep_warm_s(self, ctx: SessionContext) -> int:
        """Seconds the image model stays loaded after a render (-1 = until freed). A stored
        value outside the bounds reads as the default, so junk never pins ~16 GB for good."""
        stored = await self.get(ctx, IMAGE_KEEP_WARM_KEY, IMAGE_KEEP_WARM_DEFAULT)
        if (
            isinstance(stored, int)
            and not isinstance(stored, bool)
            and (stored == IMAGE_KEEP_WARM_FOREVER or 0 <= stored <= IMAGE_KEEP_WARM_MAX)
        ):
            return stored
        return IMAGE_KEEP_WARM_DEFAULT

    async def set_image_keep_warm_s(self, ctx: SessionContext, seconds: int) -> int:
        """Store the keep-warm time. Bounds are the API's job, as everywhere else here."""
        await self.upsert(ctx, IMAGE_KEEP_WARM_KEY, seconds)
        return seconds

    async def gen_models_off(self, ctx: SessionContext) -> frozenset[str]:
        """The catalog ids switched off; anything but a list of strings reads as none off."""
        stored = await self.get(ctx, GEN_MODELS_OFF_KEY, [])
        if not isinstance(stored, list):
            return frozenset()
        return frozenset(v for v in stored if isinstance(v, str))

    async def set_gen_model_off(
        self, ctx: SessionContext, model_id: str, off: bool
    ) -> frozenset[str]:
        """Switch one model off (or back on) and return the whole set. One statement, so two
        rows flipped at once (two requests) both land: the conflict update locks the row and
        works on its latest value, where a read-then-write would drop one. A stored value that
        isn't a list starts over from none off. Ids are the API's job."""
        async with scoped_session(self._maker, ctx) as session:
            raw = (
                await session.execute(
                    text(
                        "INSERT INTO app.settings (key, value)"
                        " VALUES (:key, CAST(:add AS jsonb))"
                        " ON CONFLICT (key) DO UPDATE SET value = ("
                        "   SELECT coalesce(jsonb_agg(DISTINCT e ORDER BY e), '[]'::jsonb)"
                        "   FROM jsonb_array_elements_text("
                        "     CASE WHEN jsonb_typeof(app.settings.value) = 'array'"
                        "     THEN app.settings.value ELSE '[]'::jsonb END"
                        "     || CAST(:add AS jsonb)"
                        "   ) AS e"
                        "   WHERE CAST(:off AS boolean) OR e <> CAST(:id AS text)"
                        " ), updated_at = now()"
                        " RETURNING value::text"
                    ),
                    {
                        "key": GEN_MODELS_OFF_KEY,
                        "add": json.dumps([model_id] if off else []),
                        "id": model_id,
                        "off": off,
                    },
                )
            ).scalar_one()
        stored = json.loads(raw)
        return frozenset(v for v in stored if isinstance(v, str))

    async def set_llm_slot_idle_timeout_min(self, ctx: SessionContext, minutes: int) -> int:
        """Store the timeout. Bounds are the API's job, as everywhere else here."""
        await self.upsert(ctx, LLM_SLOT_IDLE_TIMEOUT_MIN_KEY, minutes)
        return minutes

    async def llm_compact_override(self, ctx: SessionContext) -> CompactOverride:
        """The owner's compaction levels; one unset or out of bounds keeps its default."""

        async def level(key: str) -> int | None:
            stored = await self.get(ctx, key, None)
            if (
                isinstance(stored, int)
                and not isinstance(stored, bool)
                and LLM_COMPACT_LEVEL_MIN <= stored <= LLM_COMPACT_LEVEL_MAX
            ):
                return stored
            return None

        return CompactOverride(
            suggest=await level(LLM_COMPACT_SUGGEST_TOKENS_KEY),
            force=await level(LLM_COMPACT_FORCE_TOKENS_KEY),
        )

    async def set_llm_compact_level(self, ctx: SessionContext, key: str, tokens: int) -> None:
        """Store one level; 0 puts the default back. Bounds are the API's job."""
        await self.upsert(ctx, key, tokens)

    async def llm_kv_conversation_excluded(self, ctx: SessionContext) -> frozenset[str]:
        """Sessions that may never reach disk (`LLM_KV_CONVERSATION_EXCLUDED_KEY`). A stored value
        that is not a list of strings, or a full list, reads as EVERY session excluded — the
        caller reads "*" in the result as that."""
        stored = await self.get(ctx, LLM_KV_CONVERSATION_EXCLUDED_KEY, [])
        if not isinstance(stored, list) or not all(isinstance(s, str) for s in stored):
            return frozenset({"*"})
        if len(stored) >= LLM_KV_CONVERSATION_EXCLUDED_MAX:
            return frozenset({"*"})
        return frozenset(stored)

    async def exclude_llm_kv_conversation(self, ctx: SessionContext, session_id: str) -> None:
        """Mark a session as never-on-disk, in ONE statement: concurrent re-scopes must never
        drop each other's entry (a lost exclusion is a domain-firewall escape). Idempotent. A
        stored value that is not an array is left alone — it already reads as everything
        excluded — and at the bound the list stops growing, reading the same way
        (`llm_kv_conversation_excluded`)."""
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "INSERT INTO app.settings (key, value)"
                    " VALUES (:key, jsonb_build_array(cast(:sid AS text)))"
                    " ON CONFLICT (key) DO UPDATE SET value = CASE"
                    "  WHEN jsonb_typeof(app.settings.value) <> 'array' THEN app.settings.value"
                    "  WHEN app.settings.value @> jsonb_build_array(cast(:sid AS text))"
                    "   THEN app.settings.value"
                    "  WHEN jsonb_array_length(app.settings.value) >= :cap THEN app.settings.value"
                    "  ELSE app.settings.value || jsonb_build_array(cast(:sid AS text))"
                    " END, updated_at = now()"
                ),
                {
                    "key": LLM_KV_CONVERSATION_EXCLUDED_KEY,
                    "sid": session_id,
                    "cap": LLM_KV_CONVERSATION_EXCLUDED_MAX,
                },
            )

    async def set_llm_kv_conversation_cache(self, ctx: SessionContext, on: bool) -> bool:
        await self.upsert(ctx, LLM_KV_CONVERSATION_CACHE_KEY, on)
        return on

    async def coder_settings(self, ctx: SessionContext) -> CoderSettings:
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    text("SELECT key, value::text FROM app.settings WHERE key = ANY(:keys)"),
                    {"keys": list(CODER_LIMITS)},
                )
            ).all()
        stored = {key: json.loads(raw) for key, raw in rows}
        values = {
            key.removeprefix("coder_"): stored[key]
            if coder_value_ok(key, stored.get(key))
            else default
            for key, (default, _, _) in CODER_LIMITS.items()
        }
        return CoderSettings(**values)

    async def coder_code_hosts(self, ctx: SessionContext) -> tuple[str, ...]:
        raw = await self.get(ctx, CODER_CODE_HOSTS_KEY, None)
        if raw is None:
            return netmode.DEFAULT_CODE_HOSTS
        try:
            if not isinstance(raw, list):
                raise netmode.HostsError("not a list")
            return netmode.canonical_hosts(raw, limit=netmode.MAX_CODE_HOSTS)
        except netmode.HostsError as exc:
            _log.warning(
                "the stored Coder Code host list is invalid (%s); reading it as empty", exc
            )
            return ()

    async def set_coder_code_hosts(self, ctx: SessionContext, hosts: tuple[str, ...]) -> None:
        """Validated by the caller (jbrain.coder.netmode.canonical_hosts)."""
        await self.upsert(ctx, CODER_CODE_HOSTS_KEY, list(hosts))

    async def set_coder_settings(self, ctx: SessionContext, values: CoderSettings) -> None:
        """Store all six at once. Bounds are the API's job; the supervisor has applied the
        budget and limits before this is called."""
        async with scoped_session(self._maker, ctx) as session:
            for key, value in values.as_keys().items():
                await session.execute(
                    text(
                        "INSERT INTO app.settings (key, value)"
                        " VALUES (:key, cast(:value AS jsonb))"
                        " ON CONFLICT (key) DO UPDATE"
                        " SET value = excluded.value, updated_at = now()"
                    ),
                    {"key": key, "value": json.dumps(value)},
                )

    async def set_llm_kv_prefix_budget_gb(self, ctx: SessionContext, gb: int) -> int:
        """Store the allowance. Bounds are the API's job, as everywhere else here."""
        await self.upsert(ctx, LLM_KV_PREFIX_BUDGET_GB_KEY, gb)
        return gb

    async def pronunciation_lexicon(self, ctx: SessionContext) -> dict[str, str]:
        """The owner's read-aloud respelling map {word: "say it like"}, sanitized (see
        _sanitize_pronunciation_lexicon — this feeds a substitution over every clip, so junk is
        dropped). Empty when unset."""
        return _sanitize_pronunciation_lexicon(await self.get(ctx, PRONUNCIATION_LEXICON_KEY, {}))

    async def set_pronunciation_lexicon(
        self, ctx: SessionContext, lexicon: dict[str, str]
    ) -> dict[str, str]:
        """Replace the respelling map with `lexicon` (sanitized like the reader — the store refuses
        to persist what it wouldn't read back); returns the stored map."""
        clean = _sanitize_pronunciation_lexicon(lexicon)
        await self.upsert(ctx, PRONUNCIATION_LEXICON_KEY, clean)
        return clean

    async def jcode_model(self, ctx: SessionContext) -> str:
        """The selected served-model id for the code-mode (jcode) agent, or "" when
        unset (the api then falls back to the JBRAIN_JCODE_MODEL config default). A
        non-string store reads as unset — junk never reads as a model id."""
        raw = await self.get(ctx, JCODE_MODEL_KEY, "")
        return raw if isinstance(raw, str) else ""

    async def set_jcode_model(self, ctx: SessionContext, model_id: str) -> str:
        """Store the code-mode model id (the API validates it against the live
        installed + tool-capable choices first); "" clears it back to the default."""
        await self.upsert(ctx, JCODE_MODEL_KEY, model_id)
        return model_id

    async def code_mode_hold_names(self, ctx: SessionContext) -> frozenset[str]:
        """The served-model names code mode has reserved the box for while it's ON (jcode's own
        executor + planner), or an empty set when code mode is off. While non-empty, residency
        refuses to load any OTHER model and the worker pauses its job loop — code mode owns the
        unified-memory box, which prevents the OOM from a background load contending with it.
        Defensive: a non-list store, or any non-string / empty entry, is dropped."""
        raw = await self.get(ctx, CODE_MODE_HOLD_KEY, [])
        if not isinstance(raw, list):
            return frozenset()
        return frozenset(x for x in raw if isinstance(x, str) and x)

    async def set_code_mode_hold_names(
        self, ctx: SessionContext, served_models: Sequence[str]
    ) -> None:
        """Reserve the box for jcode's models (power ON), or release it with [] (OFF / boot)."""
        await self.upsert(ctx, CODE_MODE_HOLD_KEY, sorted({m for m in served_models if m}))

    async def night_hold_names(self, ctx: SessionContext) -> frozenset[str]:
        """The served-model names jmolt's nightly hour has reserved the box for while a night is
        in flight (docs/plans/JMOLT_SITTINGS_PLAN.md — the box-reservation wave), or an empty set
        otherwise. Same shape and defensive parsing as `code_mode_hold_names`; the two are unioned
        by `box_hold_names` so every place that honors the code-mode hold honors this one too."""
        raw = await self.get(ctx, NIGHT_HOLD_KEY, [])
        if not isinstance(raw, list):
            return frozenset()
        return frozenset(x for x in raw if isinstance(x, str) and x)

    async def set_night_hold_names(self, ctx: SessionContext, served_models: Sequence[str]) -> None:
        """Reserve the box for jmolt's night (set to [gpt-oss served name] at the start of a
        night), or release it with [] (night end / watchdog cancel / boot)."""
        await self.upsert(ctx, NIGHT_HOLD_KEY, sorted({m for m in served_models if m}))

    async def render_hold_names(self, ctx: SessionContext) -> frozenset[str]:
        """`{RENDER_HOLD_NAME}` while a render that unloaded the language model runs, else
        empty. A lapsed or unreadable record reads as no hold."""
        raw = await self.get(ctx, RENDER_HOLD_KEY, None)
        if isinstance(raw, bool) or not isinstance(raw, int | float) or raw <= time.time():
            return frozenset()
        return frozenset({RENDER_HOLD_NAME})

    async def set_render_hold(self, ctx: SessionContext, until: float | None) -> None:
        """Hold the box for a render until `until` (epoch seconds), or release it with None."""
        await self.upsert(ctx, RENDER_HOLD_KEY, until)

    async def load_hold_names(self, ctx: SessionContext) -> frozenset[str]:
        """The holds that refuse an on-demand load: code mode's and a render's. A jmolt night is
        left out, so an owner turn at 3am can still load (see `box_hold_names`)."""
        return await self.code_mode_hold_names(ctx) | await self.render_hold_names(ctx)

    async def box_hold_names(self, ctx: SessionContext) -> frozenset[str]:
        """The union of every box reservation — code mode, a jmolt night, or a render. A
        background local load / the worker's job loop defers while this is non-empty. One
        accessor so the worker pause and the WarmKeeper honor every hold through a single read."""
        return (
            await self.code_mode_hold_names(ctx)
            | await self.night_hold_names(ctx)
            | await self.render_hold_names(ctx)
        )

    async def jcode_planner_model(self, ctx: SessionContext) -> str:
        """The stored planner selection for code mode: a served-model id, the
        JCODE_PLANNER_SAME sentinel (single-model — the executor plans too), or "" when
        unset (the api then falls back to the JBRAIN_JCODE_PLANNER_MODEL config default).
        A non-string store reads as unset — junk never reads as a model id."""
        raw = await self.get(ctx, JCODE_PLANNER_MODEL_KEY, "")
        return raw if isinstance(raw, str) else ""

    async def set_jcode_planner_model(self, ctx: SessionContext, model_id: str) -> str:
        """Store the code-mode planner selection (the API validates it first): a model id,
        JCODE_PLANNER_SAME for single-model, or "" to clear back to the config default."""
        await self.upsert(ctx, JCODE_PLANNER_MODEL_KEY, model_id)
        return model_id

    async def llm_local_context_windows(self, ctx: SessionContext) -> dict[str, int]:
        """Per-model context-window overrides, keyed by catalog id, sanitized.

        Defensive on read — this feeds both the context meter and the regenerated
        gateway `-c`, so a non-dict store, or any entry whose value isn't a positive
        int (bool excluded), is dropped rather than trusted as a window."""
        raw = await self.get(ctx, LLM_LOCAL_CONTEXT_WINDOWS_KEY, {})
        if not isinstance(raw, dict):
            return {}
        clean: dict[str, int] = {}
        for mid, win in raw.items():
            if (
                isinstance(mid, str)
                and isinstance(win, int)
                and not isinstance(win, bool)
                and win > 0
            ):
                clean[mid] = win
        return clean

    async def set_llm_local_context_window(
        self, ctx: SessionContext, *, model_id: str, window: int | None
    ) -> dict[str, int]:
        """Set (window is a positive int) or clear (window is None) one model's
        override; returns the sanitized map. Read-modify-write on the single row.
        Bounds/validity are the API's job — the store stays a dumb sanitizer."""
        current = await self.llm_local_context_windows(ctx)
        if window is None:
            current.pop(model_id, None)
        else:
            current[model_id] = window
        await self.upsert(ctx, LLM_LOCAL_CONTEXT_WINDOWS_KEY, current)
        return current

    async def llm_local_parallel_slots(self, ctx: SessionContext) -> dict[str, int]:
        """Per-model llama-server `-np` slot-count overrides, keyed by catalog id, sanitized.

        Feeds both the regenerated gateway `-np` and the residency KV budget (a second slot
        doubles the KV), so a non-dict store, or any entry whose value isn't a positive int (bool
        excluded), is dropped rather than trusted. A stored 1 is kept: it is how a model whose
        catalog default is ABOVE one slot (Flash-Next's four) is asked to serve a single slot —
        dropping it would read back as that default, the opposite of what was set."""
        raw = await self.get(ctx, LLM_LOCAL_PARALLEL_SLOTS_KEY, {})
        if not isinstance(raw, dict):
            return {}
        clean: dict[str, int] = {}
        for mid, n in raw.items():
            if isinstance(mid, str) and isinstance(n, int) and not isinstance(n, bool) and n >= 1:
                clean[mid] = n
        return clean

    async def set_llm_local_parallel_slots(
        self, ctx: SessionContext, *, model_id: str, slots: int | None, default: int = 1
    ) -> dict[str, int]:
        """Set or clear one model's override; returns the sanitized map. Read-modify-write on
        the single row. `default` is the model's catalog `default_slots`: None, a non-positive
        count, or a count EQUAL to the default clears the entry, so a single-slot model stores
        exactly what it always has (1 is an absence) while a model served wider by default can
        record an explicit narrower count, 1 included. Bounds are the API's job."""
        current = await self.llm_local_parallel_slots(ctx)
        if slots is None or slots < 1 or slots == default:
            current.pop(model_id, None)
        else:
            current[model_id] = slots
        await self.upsert(ctx, LLM_LOCAL_PARALLEL_SLOTS_KEY, current)
        return current

    async def llm_local_keep_loaded(self, ctx: SessionContext) -> set[str]:
        """Catalog ids the operator pinned as keep-resident, sanitized.

        Stored as a list because JSON has no set. A non-list store, or any member that is not
        a non-empty string, is dropped rather than trusted — this feeds an eviction ranking,
        and a junk value there decides which model leaves the box."""
        raw = await self.get(ctx, LLM_LOCAL_KEEP_LOADED_KEY, [])
        if not isinstance(raw, list):
            return set()
        return {mid for mid in raw if isinstance(mid, str) and mid}

    async def set_llm_local_keep_loaded(
        self, ctx: SessionContext, *, model_id: str, keep: bool
    ) -> set[str]:
        """Pin (keep) or unpin one model; returns the sanitized set. Read-modify-write on the
        single row, sorted on the way out so the stored JSON is stable to diff."""
        current = await self.llm_local_keep_loaded(ctx)
        if keep:
            current.add(model_id)
        else:
            current.discard(model_id)
        await self.upsert(ctx, LLM_LOCAL_KEEP_LOADED_KEY, sorted(current))
        return current

    async def llm_local_image_min_tokens(self, ctx: SessionContext) -> dict[str, int]:
        """Per-model `--image-min-tokens` overrides, keyed by catalog id, sanitized.

        The FLOOR an image is encoded to: raising it is what makes small text in a photo — a
        curved label, a receipt — legible to the model. Costs prefill and KV, never weights, so
        unlike the window it does not feed the residency budget. Anything not a positive int
        (bool excluded) is dropped rather than trusted onto a launch command."""
        raw = await self.get(ctx, LLM_LOCAL_IMAGE_MIN_TOKENS_KEY, {})
        if not isinstance(raw, dict):
            return {}
        return {
            mid: n
            for mid, n in raw.items()
            if isinstance(mid, str) and isinstance(n, int) and not isinstance(n, bool) and n > 0
        }

    async def set_llm_local_image_min_tokens(
        self, ctx: SessionContext, *, model_id: str, tokens: int | None
    ) -> dict[str, int]:
        """Set (a positive int) or clear (None) one model's floor; returns the sanitized map.
        Bounds are the API's job — the store stays a dumb sanitizer."""
        current = await self.llm_local_image_min_tokens(ctx)
        if tokens is None or tokens <= 0:
            current.pop(model_id, None)
        else:
            current[model_id] = tokens
        await self.upsert(ctx, LLM_LOCAL_IMAGE_MIN_TOKENS_KEY, current)
        return current

    async def llm_local_kv_types(self, ctx: SessionContext) -> dict[str, str]:
        """Per-model K/V cache types, keyed by catalog id; anything that is not a type the
        entry offers is dropped, so a stale or hand-written row reads as the default."""
        raw = await self.get(ctx, LLM_LOCAL_KV_TYPES_KEY, {})
        if not isinstance(raw, dict):
            return {}
        out: dict[str, str] = {}
        for mid, kind in raw.items():
            model = local_catalog.get(mid) if isinstance(mid, str) else None
            if model is not None and isinstance(kind, str) and kind in model.kv_types:
                out[mid] = kind
        return out

    async def set_llm_local_kv_type(
        self, ctx: SessionContext, *, model_id: str, kv_type: str | None
    ) -> dict[str, str]:
        """Set or clear (None) one model's K/V type; returns the sanitized map. Refreshes this
        process's pricing selection at once; others catch up on their next engine read."""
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
        await self.upsert(ctx, LLM_LOCAL_KV_TYPES_KEY, current)
        local_catalog.set_kv_type_selection(current)
        invalidate_engine_cache()
        return current

    async def llm_local_cache_ram(self, ctx: SessionContext) -> dict[str, int]:
        """Per-model RAM prompt cache sizes (GiB), keyed by catalog id; anything that is not a
        size the entry offers is dropped, so a stale row reads as the default."""
        raw = await self.get(ctx, LLM_LOCAL_CACHE_RAM_KEY, {})
        if not isinstance(raw, dict):
            return {}
        out: dict[str, int] = {}
        for mid, gb in raw.items():
            model = local_catalog.get(mid) if isinstance(mid, str) else None
            if model is not None and type(gb) is int and gb in model.cache_ram_choices:
                out[mid] = gb
        return out

    async def set_llm_local_cache_ram(
        self, ctx: SessionContext, *, model_id: str, gb: int | None
    ) -> dict[str, int]:
        """Set or clear (None) one model's RAM prompt cache; returns the sanitized map, and
        refreshes this process's selection as `set_llm_local_kv_type` does."""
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
        await self.upsert(ctx, LLM_LOCAL_CACHE_RAM_KEY, current)
        local_catalog.set_cache_ram_selection(current)
        invalidate_engine_cache()
        return current

    async def llm_local_extra_args(self, ctx: SessionContext) -> dict[str, list[str]]:
        """Per-model EXTRA llama-server launch flags, keyed by catalog id, sanitized.

        The owner-settable twin of the catalog's static `extra_server_args`, so a launch
        flag can be tried on a live box without a code change and a redeploy — the box is
        operated remotely with no terminal (CLAUDE.md #10), and a flag that needs a PR to
        try is a flag that never gets tried. Appended AFTER the catalog's own args, so a
        catalog flag stays authoritative and an override can only add.

        Defensive on read — this becomes argv for the gateway, and a bad flag makes
        llama-server refuse to start. A non-dict store, a non-list value, or any entry
        holding a non-string is dropped. The FLAG ALLOWLIST is enforced by the API, not
        here (the store stays a dumb sanitizer), but a value that isn't shaped like argv
        never reaches the config."""
        raw = await self.get(ctx, LLM_LOCAL_EXTRA_ARGS_KEY, {})
        if not isinstance(raw, dict):
            return {}
        clean: dict[str, list[str]] = {}
        for mid, args in raw.items():
            if not isinstance(mid, str) or not isinstance(args, list):
                continue
            if args and all(isinstance(a, str) for a in args):
                clean[mid] = list(args)
        return clean

    async def set_llm_local_extra_args(
        self, ctx: SessionContext, *, model_id: str, args: list[str] | None
    ) -> dict[str, list[str]]:
        """Set (a non-empty argv list) or clear (None or []) one model's extra-flag
        override; returns the sanitized map. Read-modify-write on the single row. Clearing
        is the recovery path for a flag that broke the model's launch, and it must stay
        reachable from the same remote surface that set it."""
        current = await self.llm_local_extra_args(ctx)
        if not args:
            current.pop(model_id, None)
        else:
            current[model_id] = list(args)
        await self.upsert(ctx, LLM_LOCAL_EXTRA_ARGS_KEY, current)
        return current

    async def llm_local_free_ram_fraction(self, ctx: SessionContext) -> float | None:
        """The operator's residency free-RAM floor override (fraction kept free), or None
        to fall back to the config default. Defensive on read — this bounds every model
        load, so anything that isn't a real number strictly in (0, 1) (bool excluded) is
        dropped rather than trusted as a floor. Bounds tighter than (0, 1) are the API's
        job; the store stays a dumb sanitizer."""
        raw = await self.get(ctx, LLM_LOCAL_FREE_RAM_FRACTION_KEY, None)
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            return None
        return float(raw) if 0.0 < raw < 1.0 else None

    async def set_llm_local_free_ram_fraction(
        self, ctx: SessionContext, fraction: float | None
    ) -> float | None:
        """Set (a fraction in (0, 1)) or clear (None → revert to the config default) the
        residency free-RAM floor override; returns the sanitized value. Validity/bounds are
        the API's job — the store only refuses to persist a value it wouldn't read back."""
        if fraction is None or isinstance(fraction, bool) or not (0.0 < fraction < 1.0):
            await self.upsert(ctx, LLM_LOCAL_FREE_RAM_FRACTION_KEY, None)
            return None
        clean = float(fraction)
        await self.upsert(ctx, LLM_LOCAL_FREE_RAM_FRACTION_KEY, clean)
        return clean

    async def llm_local_auto_restore(self, ctx: SessionContext) -> bool:
        """Whether the evictor may restore displaced models at end of turn. Defaults to True
        (the long-standing behavior) — only an explicit stored `False` turns it off, so a
        garbled value can never silently leave the box refusing to restore."""
        return await self.get(ctx, LLM_LOCAL_AUTO_RESTORE_KEY, True) is not False

    async def set_llm_local_auto_restore(self, ctx: SessionContext, enabled: bool) -> bool:
        clean = bool(enabled)
        await self.upsert(ctx, LLM_LOCAL_AUTO_RESTORE_KEY, clean)
        return clean

    async def llm_local_unavailable(self, ctx: SessionContext) -> list[str]:
        """Catalog ids the operator has marked unavailable to the router, sanitized
        (non-list store / non-string / duplicates dropped, first-seen order kept)."""
        return _dedup_str_list(await self.get(ctx, LLM_LOCAL_UNAVAILABLE_KEY, []))

    async def set_llm_local_unavailable(self, ctx: SessionContext, ids: list[str]) -> list[str]:
        """Replace the unavailable set with `ids` (sanitized like the reader); returns it."""
        clean = _dedup_str_list(ids)
        await self.upsert(ctx, LLM_LOCAL_UNAVAILABLE_KEY, clean)
        return clean

    async def llm_local_provision_requested(self, ctx: SessionContext) -> list[str]:
        """Catalog ids queued for provisioning from the PWA, sanitized like the
        provision queue (non-list store / non-string / duplicates dropped, order kept)."""
        return _dedup_str_list(await self.get(ctx, LLM_LOCAL_PROVISION_REQUESTED_KEY, []))

    async def set_llm_local_provision_requested(
        self, ctx: SessionContext, ids: list[str]
    ) -> list[str]:
        """Replace the install queue with `ids` (sanitized like the reader); returns it."""
        clean = _dedup_str_list(ids)
        await self.upsert(ctx, LLM_LOCAL_PROVISION_REQUESTED_KEY, clean)
        return clean

    async def llm_local_remove_requested(self, ctx: SessionContext) -> list[str]:
        """Catalog ids queued for uninstall from the PWA, sanitized like the install
        queue (non-list store / non-string / duplicates dropped, order kept)."""
        return _dedup_str_list(await self.get(ctx, LLM_LOCAL_REMOVE_REQUESTED_KEY, []))

    async def set_llm_local_remove_requested(
        self, ctx: SessionContext, ids: list[str]
    ) -> list[str]:
        """Replace the uninstall queue with `ids` (sanitized like the reader); returns it."""
        clean = _dedup_str_list(ids)
        await self.upsert(ctx, LLM_LOCAL_REMOVE_REQUESTED_KEY, clean)
        return clean

    async def llm_local_engine(self, ctx: SessionContext) -> Engine:
        """The DESIRED on-box engine (the owner's choice); absent or malformed reads as the
        default. What serves is `llm_local_engine_effective`."""
        return parse_engine(await self.get(ctx, LLM_LOCAL_ENGINE_KEY, None))

    async def set_llm_local_engine(self, ctx: SessionContext, engine: Engine) -> Engine:
        clean = parse_engine(engine)
        await self.upsert(ctx, LLM_LOCAL_ENGINE_KEY, clean)
        return clean

    async def llm_local_engine_effective(self, ctx: SessionContext) -> Engine:
        """The engine actually up, which every load, list and re-stamp keys off; absent or
        malformed reads as the default.

        Refreshes this process's Flash-model selection and K/V types on the way (`local_catalog
        .set_flash_selection`): every reader of the effective engine — the `ActiveEngine`
        caches, the settings routes, the switch — then also routes by the model that engine
        serves, and the two facts can never be read apart."""
        local_catalog.set_flash_selection(await self.llm_local_flash_model(ctx))
        local_catalog.set_gufo_selection(await self.llm_local_gufo_model(ctx))
        # The K/V types price the pool, so every reader that routes by the engine prices by
        # the same types (`local_catalog.set_kv_type_selection`).
        local_catalog.set_kv_type_selection(await self.llm_local_kv_types(ctx))
        local_catalog.set_cache_ram_selection(await self.llm_local_cache_ram(ctx))
        return parse_engine(await self.get(ctx, LLM_LOCAL_ENGINE_EFFECTIVE_KEY, None))

    async def set_llm_local_engine_effective(
        self, ctx: SessionContext, engine: Engine, *, reason: str | None = None
    ) -> Engine:
        """Record the engine actually up. `reason` says why it is not the desired one (a deploy
        fallback, a failed switch) and replaces any earlier reason; `since` moves only when the
        engine actually changes, so a re-persist does not reset "effective since"."""
        clean = parse_engine(engine)
        before = await self.get(ctx, LLM_LOCAL_ENGINE_EFFECTIVE_KEY, None)
        meta = await self.llm_local_engine_effective_meta(ctx)
        since = meta.get("since")
        if before != clean or not isinstance(since, str):
            since = datetime.now(UTC).isoformat()
        await self.upsert(ctx, LLM_LOCAL_ENGINE_EFFECTIVE_KEY, clean)
        await self.upsert(
            ctx, LLM_LOCAL_ENGINE_EFFECTIVE_META_KEY, {"since": since, "reason": reason}
        )
        # This process's cached reads see the switch at once; others catch up by TTL.
        invalidate_engine_cache()
        return clean

    async def llm_local_flash_model(self, ctx: SessionContext) -> str:
        """The catalog id the Pooled engine serves; an absent or unknown value reads as the
        first flash-engine entry (Flash-Next)."""
        raw = await self.get(ctx, LLM_LOCAL_FLASH_MODEL_KEY, None)
        model = local_catalog.flash_model(raw if isinstance(raw, str) else "")
        return model.id if model is not None else ""

    async def set_llm_local_flash_model(self, ctx: SessionContext, model_id: str) -> str:
        model = local_catalog.flash_model(model_id)
        if model is None or model.id != model_id:
            raise ValueError(f"{model_id!r} is not a Pooled-engine model")
        await self.upsert(ctx, LLM_LOCAL_FLASH_MODEL_KEY, model.id)
        # This process routes by it at once; others catch up with their engine cache's TTL.
        local_catalog.set_flash_selection(model.id)
        invalidate_engine_cache()
        return model.id

    async def llm_local_gufo_model(self, ctx: SessionContext) -> str:
        """The catalog id the Gufo engine serves; an absent or unknown value reads as its first
        entry."""
        raw = await self.get(ctx, LLM_LOCAL_GUFO_MODEL_KEY, None)
        model = local_catalog.gufo_model(raw if isinstance(raw, str) else "")
        return model.id if model is not None else ""

    async def set_llm_local_gufo_model(self, ctx: SessionContext, model_id: str) -> str:
        model = local_catalog.gufo_model(model_id)
        if model is None or model.id != model_id:
            raise ValueError(f"{model_id!r} is not a Gufo-engine model")
        await self.upsert(ctx, LLM_LOCAL_GUFO_MODEL_KEY, model.id)
        local_catalog.set_gufo_selection(model.id)
        invalidate_engine_cache()
        return model.id

    async def llm_local_engine_model(self, ctx: SessionContext, engine: Engine) -> str | None:
        """The selected model of a sole-model engine (`llm_local_flash_model`,
        `llm_local_gufo_model`); None for the standard gateway, which serves a roster."""
        if engine == GUFO:
            return await self.llm_local_gufo_model(ctx)
        if engine == FLASH_NEXT:
            return await self.llm_local_flash_model(ctx)
        return None

    async def set_llm_local_engine_model(
        self, ctx: SessionContext, engine: Engine, model_id: str
    ) -> str:
        if engine == GUFO:
            return await self.set_llm_local_gufo_model(ctx, model_id)
        if engine == FLASH_NEXT:
            return await self.set_llm_local_flash_model(ctx, model_id)
        raise ValueError(f"the {engine} engine serves a roster, not one model")

    async def llm_local_engine_effective_meta(self, ctx: SessionContext) -> dict[str, Any]:
        """`{"since": iso | None, "reason": str | None}` for the effective engine."""
        value = await self.get(ctx, LLM_LOCAL_ENGINE_EFFECTIVE_META_KEY, None)
        return cast(dict[str, Any], value) if isinstance(value, dict) else {}

    async def llm_local_admission(self, ctx: SessionContext) -> object:
        """The raw local-admission row (`jbrain.llm.drain.closure_from` interprets it)."""
        return await self.get(ctx, LLM_LOCAL_ADMISSION_KEY, None)

    async def set_llm_local_admission(self, ctx: SessionContext, row: dict[str, Any]) -> None:
        await self.upsert(ctx, LLM_LOCAL_ADMISSION_KEY, row)

    async def llm_local_engine_switch(self, ctx: SessionContext) -> dict[str, Any] | None:
        """The last (or the in-flight) engine switch's status, or None before the first."""
        value = await self.get(ctx, LLM_LOCAL_ENGINE_SWITCH_KEY, None)
        return cast(dict[str, Any], value) if isinstance(value, dict) else None

    async def set_llm_local_engine_switch(
        self, ctx: SessionContext, status: dict[str, Any]
    ) -> None:
        await self.upsert(ctx, LLM_LOCAL_ENGINE_SWITCH_KEY, status)

    async def llm_engine_efforts(self, ctx: SessionContext) -> EngineEfforts:
        """Every per-engine reasoning level (`app.llm_engine_effort`, not `app.settings`: the
        Standard picks and these must never share a write). Defensive on read like
        `llm_task_overrides` — the router applies these on every call, so a row outside the
        known scopes or levels is dropped rather than sent."""
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    text("SELECT engine, scope, key, effort FROM app.llm_engine_effort")
                )
            ).all()
        return EngineEfforts(
            {
                (engine, scope, key): effort
                for engine, scope, key, effort in rows
                if scope in ENGINE_EFFORT_SCOPES and effort in ENGINE_EFFORT_LEVELS
            },
            replay_off=await self.llm_engine_replay_off(ctx),
        )

    async def llm_engine_replay_off(self, ctx: SessionContext) -> frozenset[str]:
        """The engines the owner turned the replay of earlier thinking off for. Anything but a
        list of strings reads as none off, so a bad row falls back to the default (on)."""
        value = await self.get(ctx, LLM_ENGINE_REPLAY_OFF_KEY, [])
        if not isinstance(value, list):
            return frozenset()
        return frozenset(v for v in cast(list[object], value) if isinstance(v, str))

    async def set_llm_engine_replay(self, ctx: SessionContext, engine: str, on: bool) -> None:
        """Turn the replay of earlier thinking on or off for `engine`. The caller validates."""
        off = set(await self.llm_engine_replay_off(ctx))
        if on:
            off.discard(engine)
        else:
            off.add(engine)
        await self.upsert(ctx, LLM_ENGINE_REPLAY_OFF_KEY, sorted(off))
        # This process's router sees the change on its next call; the worker's by TTL.
        invalidate_engine_effort_cache()

    async def set_llm_engine_efforts(
        self, ctx: SessionContext, changes: dict[RowKey, str | None]
    ) -> None:
        """Apply `changes` in ONE transaction — a level upserts, None deletes — so a tier set
        together with clearing its tasks never shows half-applied to a call in between. The
        caller validates; the table's CHECKs are the backstop."""
        async with scoped_session(self._maker, ctx) as session:
            for (engine, scope, key), effort in changes.items():
                params = {"engine": engine, "scope": scope, "key": key}
                if effort is None:
                    await session.execute(
                        text(
                            "DELETE FROM app.llm_engine_effort"
                            " WHERE engine = :engine AND scope = :scope AND key = :key"
                        ),
                        params,
                    )
                    continue
                await session.execute(
                    text(
                        "INSERT INTO app.llm_engine_effort (engine, scope, key, effort)"
                        " VALUES (:engine, :scope, :key, :effort)"
                        " ON CONFLICT (engine, scope, key) DO UPDATE"
                        " SET effort = excluded.effort, updated_at = now()"
                    ),
                    {**params, "effort": effort},
                )
        # This process's router sees the change on its next call; the worker's by TTL.
        invalidate_engine_effort_cache()
