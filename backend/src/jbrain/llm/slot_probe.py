"""The slot save/restore probe, and the restore gate it opens — run by hand from the debug
console (`POST /api/debug/llm/slot-probe`) and, since 2026-12-05, by the warm keeper on its own.

A patch-gated model (the Pooled engine's hybrids) restores nothing from disk until this probe has
passed against the server running NOW: its launch line and its llama.cpp build (kv_prefix, "THE
RESTORE GATE"). Every image update changes the build, so every update put the gate back to
`awaiting_probe` and turned the whole disk layer off — role prefixes, the chat pair's re-warm,
conversation files — until someone ran the probe from a console. The owner has no terminal and
nobody remembered; an update in 2026-12 left restores off silently. `AutoGateProbe` closes that:
the keeper runs the same probe once the box is idle and records a PASS. A failure is not
recorded (a request landing in a probe slot mid-run fails it for reasons that say nothing about
the build), so the gate stays `awaiting_probe`, the hand-run probe still decides, and the keeper
tries again later, a bounded number of times.

The probe: erase slots A and B, prime A with the prompt (`n_predict: 1` — the COLD read), save A,
restore that file into B, then read A (WARM) and B (RESTORED) for the same next token. It passes
when the restore was effective (B re-evaluated fewer tokens than the cold read) and the restored
distribution matches both other reads within a probability tolerance.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import math
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import structlog
from pydantic import BaseModel

from jbrain.llm import engine as engines
from jbrain.llm import kv_prefix, llama_swap_config, local_catalog
from jbrain.llm.local_gateway import LocalGatewayClient, LocalGatewayError
from jbrain.llm.slot_roles import layout_matches

log = structlog.get_logger()

# A fixed file name: each probe overwrites the last, so repeated runs never accumulate
# multi-GiB files in the `.kvslots` tree.
PROBE_FILE = "debug-slot-probe.bin"
# ~12 tokens a line on the tokenizers this box serves; numbered so no two lines are equal
# (a repeated line would let a cache reuse mask a restore that lost state).
SYNTH_LINE = "Line {i}: the ledger records {i} quiet observations about river stones.\n"
DEFAULT_TOLERANCE = 0.01
DEFAULT_N_PROBS = 10

# The automatic run: the size the owner's hand-run probes used (jerv's prefix scale), so a pass
# means the same thing whoever ran it.
AUTO_SYNTH_TOKENS = 29_000
# Attempts per gate fingerprint per api life, and the wait between them.
AUTO_MAX_TRIES = 3
AUTO_RETRY_S = 1800.0
# A 29k prefill takes seconds on the Pooled engine, minutes on a contended box.
AUTO_READ_TIMEOUT_S = 300.0
# The whole automatic run: it is awaited in the keeper's tick, which re-warms nothing while
# it waits.
AUTO_TOTAL_TIMEOUT_S = 420.0

# One probe at a time, hand-run or automatic: both use the same slots and the same file, and an
# interleaving could write a `failed` gate that stops the automatic retries.
PROBE_LOCK = asyncio.Lock()


class SlotProbeRead(BaseModel):
    slot: int
    # Top-n next-token candidates: {"id", "token", "logprob"}, most likely first.
    top: list[dict[str, Any]]
    # llama-server's `timings` (prompt_n is how many tokens it actually evaluated — the
    # number that shows whether a restored slot re-prefilled) and `tokens_cached`.
    timings: dict[str, Any]
    tokens_cached: int | None


class SlotProbeDiff(BaseModel):
    # Largest |logprob difference| over the token ids both reads put in their top-n —
    # reported, not judged: it is dominated by deep-tail noise.
    max_abs_diff: float | None
    # Largest |probability difference| over the same candidates — what `tolerance` bounds.
    max_prob_diff: float | None = None
    shared: int
    top1_equal: bool


def synth_prompt(tokens: int) -> str:
    return "".join(SYNTH_LINE.format(i=i) for i in range(max(1, tokens // 12)))


def top_logprobs(body: dict[str, Any]) -> list[dict[str, Any]]:
    """The first generated token's candidates, in both shapes llama-server has shipped:
    `top_logprobs` with log-probabilities (current), or `probs` with probabilities (older),
    normalized to log space so the two compare."""
    probs = body.get("completion_probabilities") or []
    if not probs or not isinstance(probs[0], dict):
        return []
    first = probs[0]
    if isinstance(first.get("top_logprobs"), list):
        return [
            {"id": c.get("id"), "token": c.get("token"), "logprob": float(c["logprob"])}
            for c in first["top_logprobs"]
            if isinstance(c, dict) and "logprob" in c
        ]
    out: list[dict[str, Any]] = []
    for c in first.get("probs") or []:
        if isinstance(c, dict) and c.get("prob", 0) > 0:
            out.append(
                {"id": c.get("id"), "token": c.get("tok_str"), "logprob": math.log(c["prob"])}
            )
    return out


def read_of(slot: int, body: dict[str, Any]) -> SlotProbeRead:
    return SlotProbeRead(
        slot=slot,
        top=top_logprobs(body),
        timings=body.get("timings") or {},
        tokens_cached=body.get("tokens_cached"),
    )


def completion_body(prompt: str, slot: int, n_probs: int) -> dict[str, Any]:
    return {
        "prompt": prompt,
        "n_predict": 1,
        "id_slot": slot,
        "cache_prompt": True,
        "n_probs": n_probs,
        "temperature": 0,
    }


def diff(a: SlotProbeRead, b: SlotProbeRead) -> SlotProbeDiff:
    def key(c: dict[str, Any]) -> Any:
        return c["id"] if c.get("id") is not None else c.get("token")

    left = {key(c): c["logprob"] for c in a.top}
    right = {key(c): c["logprob"] for c in b.top}
    shared = left.keys() & right.keys()
    return SlotProbeDiff(
        max_abs_diff=max((abs(left[k] - right[k]) for k in shared), default=None),
        max_prob_diff=max(
            (abs(math.exp(left[k]) - math.exp(right[k])) for k in shared), default=None
        ),
        shared=len(shared),
        top1_equal=bool(a.top and b.top and key(a.top[0]) == key(b.top[0])),
    )


def restore_effective(cold: SlotProbeRead, restored: SlotProbeRead) -> bool | None:
    full = cold.timings.get("prompt_n")
    again = restored.timings.get("prompt_n")
    if not isinstance(full, int | float) or not isinstance(again, int | float):
        return None
    return again < full


def within(d: SlotProbeDiff, tolerance: float, n_probs: int) -> bool | None:
    """Whether one comparison is the same distribution within `tolerance`: the top token
    agrees, at least half the top-n is shared (two reads that share one candidate prove
    nothing), and no shared candidate's probability moved further. None when nothing was
    comparable."""
    if d.max_prob_diff is None:
        return None
    return d.top1_equal and d.shared >= max(1, (n_probs + 1) // 2) and d.max_prob_diff <= tolerance


def default_slots(served: str, n_slots: int) -> tuple[int, int]:
    """The two slots a probe overwrites when none are named. On a pool whose slot map this
    process keeps (the api's disk store): the two its map can spare — free slots, else the
    oldest idle conversations (`SlotMap.scratch_slots`), never a warm prefix. Anything else,
    or a server still on another layout: the last two."""
    pool = local_catalog.slot_pool_of(served)
    store = kv_prefix.process_store()
    # A trial count serves slots past the map's; the map still decides which two to spare.
    if pool is not None and layout_matches(pool, [{}] * n_slots) and store is not None:
        spare = store.scratch_slots(served, 2)
        if len(spare) == 2:
            a, b = sorted(spare)
            return a, b
    return n_slots - 2, n_slots - 1


def remove_probe_file(sidecar: Path | None) -> None:
    """Runs in a thread — delete the probe's slot file and sidecar once judged. A request that
    landed in a probe slot mid-run is in that file (a pet turn or a triage of a firewalled
    note), and nothing else ever deletes it: it is not a fingerprint-named prefix."""
    if sidecar is None:
        return
    for path in (sidecar, sidecar.with_suffix("")):
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)


def sidecar_path(models_dir: str, served: str) -> Path | None:
    """Where the probe save's checkpoint sidecar lands, on the models volume the kv-prefix
    store also reads, or None when this process cannot see that folder."""
    model_id = local_catalog.id_for_served(served)
    if model_id is None:
        return None
    folder = Path(models_dir) / llama_swap_config.KVSLOT_DIR / model_id
    return folder / f"{PROBE_FILE}.ckpt" if folder.is_dir() else None


async def record_gate(
    models_dir: str,
    gateway: LocalGatewayClient,
    engine: engines.Engine,
    served: str,
    *,
    passed: bool,
    detail: dict[str, Any],
) -> str | None:
    """Write a verdict as the disk prefix cache's restore gate, keyed by the launch line and
    `/props` build_info, so a new image or launch line needs a new run. None when the model has
    no gate or the verdict could not be written. The caller drops the store's cached state."""
    model = local_catalog.get_by_served(served)
    if model is None or not model.kv_restore_needs_patch:
        return None
    line = llama_swap_config.launch_line(models_dir, served, engine)
    save_dir = None if line is None else kv_prefix.save_dir_for(line, models_dir)
    if line is None or save_dir is None:
        return None
    try:
        build = str((await gateway.props(served)).get("build_info") or "")
    except LocalGatewayError:
        return None
    verdict = "passed" if passed else "failed"
    record = {
        "fingerprint": kv_prefix.gate_fingerprint(line, build),
        "verdict": verdict,
        "model": served,
        "build_info": build,
        "at": dt.datetime.now(dt.UTC).isoformat(),
        **detail,
    }
    if not await asyncio.to_thread(kv_prefix.write_gate_verdict, save_dir, record):
        return None
    return verdict


# A slot action (`erase` / `save` / `restore`) and a one-token read, however the caller
# reaches the server: the debug route through its own client, the keeper through the gateway.
SlotAction = Callable[[int, str, dict[str, Any]], Awaitable[dict[str, Any]]]
SlotRead = Callable[[int], Awaitable[SlotProbeRead]]


@dataclass
class ProbeRun:
    cold: SlotProbeRead
    warm: SlotProbeRead
    restored: SlotProbeRead
    restored_vs_cold: SlotProbeDiff
    restored_vs_warm: SlotProbeDiff
    restore_effective: bool | None
    within_tolerance: bool | None
    passed: bool
    sidecar: bool | None
    saved: dict[str, Any]
    restored_meta: dict[str, Any]

    def gate_detail(self, tolerance: float, slots: tuple[int, int]) -> dict[str, Any]:
        return {
            "within_tolerance": self.within_tolerance,
            "restore_effective": self.restore_effective,
            "sidecar": self.sidecar,
            "tolerance": tolerance,
            "max_abs_diff_vs_cold": self.restored_vs_cold.max_abs_diff,
            "max_prob_diff_vs_cold": self.restored_vs_cold.max_prob_diff,
            "slots": list(slots),
        }


async def run(
    action: SlotAction,
    read: SlotRead,
    *,
    slot_a: int,
    slot_b: int,
    sidecar: Path | None,
    n_probs: int,
    tolerance: float,
) -> ProbeRun:
    """The probe itself. Overwrites both slots' caches."""
    # A previous run's sidecar would otherwise vouch for a build that writes none, and a save
    # that finished after a canceled run's cleanup left its file behind.
    await asyncio.to_thread(remove_probe_file, sidecar)
    await action(slot_a, "erase", {})
    await action(slot_b, "erase", {})
    cold = await read(slot_a)
    saved = await action(slot_a, "save", {"filename": PROBE_FILE})
    restored_meta = await action(slot_b, "restore", {"filename": PROBE_FILE})
    warm = await read(slot_a)
    restored = await read(slot_b)
    vs_cold = diff(restored, cold)
    vs_warm = diff(restored, warm)
    checks = (within(vs_cold, tolerance, n_probs), within(vs_warm, tolerance, n_probs))
    within_all = None if None in checks else all(checks)
    effective = restore_effective(cold, restored)
    sidecar_written = None if sidecar is None else await asyncio.to_thread(sidecar.exists)
    return ProbeRun(
        cold=cold,
        warm=warm,
        restored=restored,
        restored_vs_cold=vs_cold,
        restored_vs_warm=vs_warm,
        restore_effective=effective,
        within_tolerance=within_all,
        passed=bool(effective) and within_all is True,
        sidecar=sidecar_written,
        saved=saved,
        restored_meta=restored_meta,
    )


class AutoGateProbe:
    """Runs the probe for a model whose restore gate awaits one, so an update does not leave the
    disk layer off until someone opens a console. The warm keeper calls `maybe_run` on its
    settled tick; it acts only when the gate reads `awaiting_probe` for a readable build, no
    slot is processing, the chat has been quiet `PRIME_QUIET_S`, and this gate fingerprint has
    had fewer than `AUTO_MAX_TRIES` attempts, `AUTO_RETRY_S` apart. A pass is recorded exactly
    as a hand-run pass is; a failure is logged and counted, never recorded."""

    def __init__(
        self,
        *,
        gateway: LocalGatewayClient,
        store: kv_prefix.KvPrefixStore,
        models_dir: str,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._gateway = gateway
        self._store = store
        self._models_dir = models_dir
        self._clock = clock
        # gate fingerprint -> (attempts, monotonic time of the last)
        self._tries: dict[str, tuple[int, float]] = {}

    def _due(self, fingerprint: str) -> bool:
        tried = self._tries.get(fingerprint)
        if tried is None:
            return True
        count, at = tried
        return count < AUTO_MAX_TRIES and self._clock() - at >= AUTO_RETRY_S

    async def maybe_run(self, served: str) -> str | None:
        """The verdict recorded (`passed`), `failed` for a run that did not pass (not
        recorded), or None when no run was due or possible."""
        if PROBE_LOCK.locked():
            return None  # a hand-run probe is under way
        store = self._store
        if await store.restore_gate(served) != "awaiting_probe":
            return None
        fingerprint = store.gate_fingerprint_of(served)
        if not fingerprint or not self._due(fingerprint):
            return None
        if store.chat_quiet_s(served) < kv_prefix.PRIME_QUIET_S:
            return None
        pool = local_catalog.slot_pool_of(served)
        try:
            slots = [s for s in await self._gateway.slots(served) if isinstance(s, dict)]
        except LocalGatewayError:
            return None
        # Only on the catalog's own layout: a server still on another one would make the
        # "last two" fallback pick a chat slot, and unattended that wipes a live chat.
        if pool is None or not layout_matches(pool, slots):
            return None
        if any(s.get("is_processing") for s in slots):
            return None
        # Two slots the map can spare, tended for the run so nothing is placed there.
        claimed: list[int] = []
        tickets: list[tuple[int, int | None]] = []
        try:
            for _ in range(2):
                spare = await store.claim_for_prime(served, None)
                if spare is None:
                    store.count_gate_probe(served, "gate_auto_probe_no_room")
                    return None
                claimed.append(spare)
            slot_a, slot_b = sorted(claimed)
            # Each slot's cells, held through the pool guard for the run, so the probe can
            # never push the pool past its size under a call that arrives meanwhile, and the
            # guard never frees either probe slot mid-run.
            for slot in (slot_a, slot_b):
                reserved, ticket = await store.reserve_cells(served, slot, AUTO_SYNTH_TOKENS)
                if not reserved:
                    # Counted, not logged: on a busy box this is every tick.
                    store.count_gate_probe(served, "gate_auto_probe_no_room")
                    return None
                tickets.append((slot, ticket))
            # Checked again with no await before the acquire: a hand-run probe that started
            # meanwhile decides, and this tick must not queue behind it.
            if PROBE_LOCK.locked():
                return None
            async with PROBE_LOCK:
                count = self._tries.get(fingerprint, (0, 0.0))[0]
                self._tries[fingerprint] = (count + 1, self._clock())
                return await asyncio.wait_for(
                    self._run(served, fingerprint, slot_a, slot_b), AUTO_TOTAL_TIMEOUT_S
                )
        except TimeoutError:
            await store.note_gate_probe(served, "gate_auto_probe_error", error="timed out")
            return None
        finally:
            for slot, ticket in tickets:
                store.end_reserve(served, slot, ticket)
            for slot in claimed:
                store.release_prime(served, slot)

    async def _run(self, served: str, fingerprint: str, slot_a: int, slot_b: int) -> str | None:
        store = self._store
        gateway = self._gateway
        prompt = synth_prompt(AUTO_SYNTH_TOKENS)

        async def action(slot: int, verb: str, payload: dict[str, Any]) -> dict[str, Any]:
            if verb == "erase":
                if not await gateway.erase_slot(served, slot):
                    raise LocalGatewayError(f"{served} cannot erase slot {slot}")
                store.note_slot_erased(served, slot)
                return {}
            if verb == "save":
                return await gateway.save_slot(served, slot, payload["filename"])
            return await gateway.restore_slot(served, slot, payload["filename"])

        async def read(slot: int) -> SlotProbeRead:
            body = await gateway.probe_completion(
                served, completion_body(prompt, slot, DEFAULT_N_PROBS), AUTO_READ_TIMEOUT_S
            )
            return read_of(slot, body)

        sidecar = sidecar_path(self._models_dir, served)
        started = self._clock()
        try:
            result = await run(
                action,
                read,
                slot_a=slot_a,
                slot_b=slot_b,
                sidecar=sidecar,
                n_probs=DEFAULT_N_PROBS,
                tolerance=DEFAULT_TOLERANCE,
            )
        except LocalGatewayError as exc:
            await store.note_gate_probe(served, "gate_auto_probe_error", error=str(exc))
            return None
        finally:
            # Whatever the probe left in those slots is not any role's prefix.
            store.note_slot_erased(served, slot_a)
            store.note_slot_erased(served, slot_b)
            await asyncio.to_thread(remove_probe_file, sidecar)
        passed = result.passed and result.sidecar is True
        detail = {**result.gate_detail(DEFAULT_TOLERANCE, (slot_a, slot_b)), "auto": True}
        elapsed_ms = round((self._clock() - started) * 1000)
        if not passed:
            await store.note_gate_probe(
                served, "gate_auto_probe_failed", elapsed_ms=elapsed_ms, **detail
            )
            return "failed"
        # The server the run tested must still be the one running: an update landing mid-run
        # would otherwise get a pass it never earned.
        store.forget_gate(served)
        if (
            await store.restore_gate(served) != "awaiting_probe"
            or store.gate_fingerprint_of(served) != fingerprint
        ):
            await store.note_gate_probe(
                served, "gate_auto_probe_error", error="gate moved during the run"
            )
            return None
        verdict = await record_gate(
            self._models_dir,
            gateway,
            store.current_engine(),
            served,
            passed=True,
            detail=detail,
        )
        store.forget_gate(served)
        await store.note_gate_probe(
            served,
            "gate_auto_probe_passed" if verdict == "passed" else "gate_auto_probe_unrecorded",
            elapsed_ms=elapsed_ms,
        )
        return verdict
