"""The device-memory guard must be unbypassable.

Three host freezes — each needing a power cycle — came through a `gateway.load()` that never
reached the residency coordinator's guard: the settings screen's deliberate load, the debug
console's, and the coordinator's own end-of-turn restore. The guard now lives inside
`LocalGatewayClient.load`, the single chokepoint. These tests hold that property in place:
the first is a STRUCTURAL check that fails CI the moment a new unguarded gateway is built,
because a reviewer noticing is what already failed three times.
"""

from __future__ import annotations

import ast
import asyncio
import pathlib
from collections.abc import Awaitable, Callable, Mapping

import httpx
import pytest

from jbrain.llm import gpu_guard, local_catalog, local_gateway, local_weights
from jbrain.llm.local_gateway import STATE_READY, LocalGatewayClient

_SRC = pathlib.Path(__file__).resolve().parents[2] / "src" / "jbrain"


@pytest.fixture(autouse=True)
def _ample_host_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    """The pre-flight now bounds itself by the host's FREE pages as well as the GTT ceiling
    (`gpu_guard.refuse_if_no_device_room`), because on this box `gtt_total` is essentially all
    of RAM and therefore counts page cache as room the GPU could take — the reading that
    admitted the load that livelocked the host on 2026-08-19.

    That makes the guard read the REAL machine, so without this every case below would depend
    on how much memory the CI runner happens to have free. Pin it wide open by default, so
    these keep testing the GTT leg they were written for; the host leg has its own tests."""
    monkeypatch.setattr(
        "jbrain.llm.gpu_guard.read_memory_gb", lambda path="/proc/meminfo": (1024.0, 0.0)
    )


def _gateway_constructions() -> list[tuple[pathlib.Path, ast.Call]]:
    found: list[tuple[pathlib.Path, ast.Call]] = []
    for path in _SRC.rglob("*.py"):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "LocalGatewayClient"
            ):
                found.append((path, node))
    return found


def test_every_local_gateway_in_src_is_built_with_a_gpu_probe() -> None:
    """No production code path may construct a local-model gateway without the probe.

    Whisper gateways are exempt: they only ever unload. Anything pointed at
    `local_llm_url` can load, and a load with no probe is the exact hole this closes."""
    constructions = _gateway_constructions()
    assert constructions, "the AST scan found no gateways at all — the check has rotted"
    unguarded = []
    for path, call in constructions:
        first = call.args[0] if call.args else None
        target = ast.unparse(first) if first is not None else ""
        if "whisper" in target:
            continue
        if not any(kw.arg == "gpu_probe" for kw in call.keywords):
            unguarded.append(f"{path.relative_to(_SRC)}:{call.lineno}")
    assert not unguarded, (
        "LocalGatewayClient built without gpu_probe= at: "
        + ", ".join(unguarded)
        + " — every load path must pass the device-memory guard (jbrain.llm.gpu_guard)."
    )


class _StubProbe:
    def __init__(self, *samples: gpu_guard.GpuMem) -> None:
        self._samples = list(samples)
        self.calls = 0

    async def sample(self) -> gpu_guard.GpuMem | None:
        self.calls += 1
        return self._samples[min(self.calls - 1, len(self._samples) - 1)]


def _mem(used: float, total: float = 124.0) -> gpu_guard.GpuMem:
    return gpu_guard.GpuMem(
        gtt_used_gb=used, gtt_total_gb=total, vram_used_gb=0.0, vram_total_gb=0.0
    )


@pytest.mark.anyio
@pytest.mark.usefixtures("alt_gufo_model")
async def test_load_refuses_when_the_device_pool_is_short() -> None:
    """The pre-flight declines rather than risking the host. Sized off `load_footprint_gb`,
    which is weights + KV + runtime overhead — deliberately NOT the vision peak, because that
    buffer does not exist at load time (see test_the_vision_peak_is_budgeted_as_resident)."""
    model = local_catalog.get("test-gufo-alt")
    assert model is not None
    room = local_catalog.load_footprint_gb(model)
    probe = _StubProbe(_mem(124.0 - room))  # not even the floor left over
    gateway = LocalGatewayClient("http://gw", gpu_probe=probe)
    with pytest.raises(gpu_guard.GpuBudgetError) as exc:
        await gateway.load("test-gufo-alt")
    assert "refusing to load" in str(exc.value)


def _transport(*, delay_s: float = 0.0, seen: list[str] | None = None) -> httpx.MockTransport:
    """A gateway that answers /health (the load), the warm-up, and the unload."""

    async def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request.url.path)
        if request.url.path.endswith("/health") and delay_s:
            await asyncio.sleep(delay_s)
        return httpx.Response(200, json={"choices": [{"message": {"content": ""}}]})

    return httpx.MockTransport(handler)


@pytest.mark.anyio
async def test_load_without_a_probe_keeps_the_prior_behaviour() -> None:
    """A box that can't measure its device pool (no amdgpu, supervisor down) must still be
    able to serve. Absence of a probe means 'we don't know', never a refusal."""
    gateway = LocalGatewayClient("http://gw", transport=_transport())
    await gateway.load("qwen4-35b-a3b-v35-gufo")  # would be refused outright if a probe were wired


@pytest.mark.anyio
async def test_a_probe_that_cannot_read_the_pool_does_not_block_the_load() -> None:
    """Same rule one level down: a wired probe returning None is still 'we don't know'."""

    class _Blind:
        async def sample(self) -> gpu_guard.GpuMem | None:
            return None

    gateway = LocalGatewayClient("http://gw", transport=_transport(), gpu_probe=_Blind())
    await gateway.load("qwen4-35b-a3b-v35-gufo")


@pytest.mark.anyio
async def test_a_load_that_balloons_mid_flight_is_aborted_and_unloaded() -> None:
    """The leg that matters most, exercised THROUGH `load()`: the pre-flight passed, and the
    model then allocated far past its prediction anyway. An estimate can only be wrong in
    ways already seen, so the watchdog is the only check that protects the FIRST load of
    anything new — and here it must abort without the caller having asked for a watchdog."""
    # Roomy for the pre-flight and the watchdog's baseline, then GTT runs away mid-load.
    probe = _StubProbe(_mem(10.0), _mem(10.0), _mem(118.0))
    seen: list[str] = []
    gateway = LocalGatewayClient(
        "http://gw", transport=_transport(delay_s=5.0, seen=seen), gpu_probe=probe, timeout=30.0
    )
    with pytest.raises(gpu_guard.GpuBudgetError) as exc:
        await gateway.load("qwen4-35b-a3b-v35-gufo")
    assert "aborted" in str(exc.value)
    assert any("/unload/qwen4-35b-a3b-v35-gufo" in path for path in seen), seen


@pytest.mark.anyio
async def test_a_balloon_during_the_WARM_is_caught_too() -> None:
    """The warm-up runs INSIDE the watchdog, not after it.

    The warm is not an epilogue: its prefill is what allocates the KV cache and the
    graph-capture buffers, and it MEASURED at 118 s of a 198 s cold gpt-oss-120b. With the
    warm outside `guarded_load`, roughly 60% of a cold load — the 60% doing the allocating —
    ran with nothing sampling the device pool, so a balloon that appeared at prefill was seen
    by nobody and the freeze it could cause needs a power cycle.

    The probe here is roomy for the pre-flight, the watchdog's baseline AND the settled check
    that follows a load. It only balloons once the warm is under way, so this fails outright
    against a build that stops watching when the weights are read."""
    seen: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if "chat/completions" in request.url.path:
            await asyncio.sleep(5.0)  # the prefill: slow, and where the balloon appears
        return httpx.Response(200, json={"choices": [{"message": {"content": ""}}]})

    probe = _StubProbe(_mem(10.0), _mem(10.0), _mem(10.0), _mem(118.0))
    gateway = LocalGatewayClient(
        "http://gw", transport=httpx.MockTransport(handler), gpu_probe=probe, timeout=30.0
    )
    with pytest.raises(gpu_guard.GpuBudgetError) as exc:
        await gateway.load("qwen4-35b-a3b-v35-gufo")
    assert "aborted" in str(exc.value)
    assert any(path.endswith("/ready") for path in seen), "the weights read never ran: " + repr(
        seen
    )
    assert any("chat/completions" in path for path in seen), (
        "the warm never started, so this proves nothing about watching it: " + repr(seen)
    )
    assert any("/unload/qwen4-35b-a3b-v35-gufo" in path for path in seen), seen


@pytest.mark.anyio
async def test_an_abort_during_the_WARM_still_drops_the_cache_after_the_unload(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """The page-cache drop must FOLLOW `abort()`'s unload, on the warm's breach path too.

    An aborted load strands the entire weight file in `Cached` — MEASURED at +4.29 GiB for a
    4.3 GB model — and `read_memory_gb` counts page cache as USED, so a stranded copy shrinks
    the apparent headroom, which makes the next load likelier to abort, which strands more. The
    drop only works once llama-server has released the file, i.e. after the unload.

    Moving the warm inside the watchdog created a path where that ordering could invert: the
    drop between the load and the warm has already run when a breach fires DURING the warm, and
    a flag that skipped the post-abort drop as redundant would leave the only effective one
    unrun. Dropping twice costs a second sweep over already-evicted files; skipping the second
    costs the ratchet."""
    order: list[str] = []

    def _record_drop(models_dir: str, model_id: str) -> float:
        order.append("drop")
        return 0.0

    monkeypatch.setattr(
        local_gateway.local_weights, "drop_weights_page_cache_except_mapped", _record_drop
    )

    async def handler(request: httpx.Request) -> httpx.Response:
        if "/unload/" in request.url.path:
            order.append("unload")
        if "chat/completions" in request.url.path:
            await asyncio.sleep(5.0)  # the prefill, and where the balloon appears
        return httpx.Response(200, json={"choices": [{"message": {"content": ""}}]})

    probe = _StubProbe(_mem(10.0), _mem(10.0), _mem(10.0), _mem(118.0))
    gateway = LocalGatewayClient(
        "http://gw",
        transport=httpx.MockTransport(handler),
        gpu_probe=probe,
        timeout=30.0,
        models_dir=str(tmp_path),  # without this the drop is a no-op and proves nothing
    )
    with pytest.raises(gpu_guard.GpuBudgetError):
        await gateway.load("qwen4-35b-a3b-v35-gufo")

    assert "unload" in order, f"the abort never unloaded: {order}"
    assert order.index("unload") < len(order) - 1 and order[-1] == "drop", (
        f"nothing dropped the weights cache after the unload released the file: {order}"
    )


@pytest.mark.anyio
@pytest.mark.usefixtures("alt_gufo_model")
async def test_the_stop_settle_ignores_the_shared_state_cache_entirely(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One observation must decide both when to stop waiting and what the answer is.

    `state_of` reads `_last_states`, which is PROCESS-GLOBAL on a client that is shared —
    `warm_keeper` reconciles on its own loop against the same instance, so between this loop's
    poll returning and a cache read, somebody else's poll can have rewritten it. A settle that
    exited on that write and then returned its own older snapshot would be wearing two
    observations as one, and the snapshot still lists the stopping model — putting it straight
    back on the already-resident free pass this exists to close.

    So the concurrent writer is simulated exactly: every poll leaves behind a cache saying
    `ready` while returning the truth. Nothing may read that cache."""
    monkeypatch.setattr(local_gateway, "STOP_SETTLE_POLL_S", 0.01)
    gateway = LocalGatewayClient("http://gw", transport=_transport())
    polls = 0

    async def _polls_with_an_interloper() -> dict[str, str]:
        nonlocal polls
        polls += 1
        truth = {"test-gufo-alt": "stopping"} if polls <= 2 else {}
        # What a concurrent `running()` on this shared client leaves behind mid-loop.
        gateway._last_states = {"test-gufo-alt": STATE_READY}
        return truth

    monkeypatch.setattr(gateway, "running_states", _polls_with_an_interloper)
    gateway._last_states = {"test-gufo-alt": STATE_READY}

    settled = await gateway._settle_a_stopping_model("test-gufo-alt", {"test-gufo-alt": "stopping"})

    assert polls == 3, f"it exited on the interloper's cache write, after {polls} poll(s)"
    assert settled == set(), (
        f"it returned a set from a different moment than the one it exited on: {settled}"
    )


def _kv(model: local_catalog.LocalModel) -> float:
    """This model's KV term at its own catalog window — the only part of the footprint the
    cache type moves, so the piece to swap when comparing against an f16-era measurement."""
    return local_catalog._kv_gb(model, model.context_window, 1)


def test_spec_numbers_are_derived_when_the_build_has_no_draft_counters() -> None:
    """The build this box runs exposes NO draft/accept counters, so the speedup has to be
    derived from decode totals: tokens emitted per forward pass. On a bandwidth-bound box that
    ratio IS the speedup, and 1.0 means speculation is doing nothing."""
    from jbrain.llm.local_gateway import parse_spec_counters

    text = "\n".join(
        [
            "# HELP llamacpp:n_decode_total decodes",
            "llamacpp:n_decode_total 163",
            "llamacpp:tokens_predicted_total 400",
            "llamacpp:tokens_predicted_seconds_total 19.2",
            "llamacpp:prompt_tokens_total 8600",
        ]
    )
    got = parse_spec_counters(text)
    assert got["tokens_per_step"] == round(400 / 163, 4)
    assert got["tokens_per_second"] == round(400 / 19.2, 3)


def test_derived_numbers_are_absent_rather_than_divided_by_zero() -> None:
    """A freshly restarted server has zero decodes. Reporting nothing beats reporting a
    fabricated ratio, and must never raise."""
    from jbrain.llm.local_gateway import parse_spec_counters

    got = parse_spec_counters("llamacpp:n_decode_total 0\nllamacpp:tokens_predicted_total 0")
    assert "tokens_per_step" not in got
    assert "tokens_per_second" not in got
    assert parse_spec_counters("") == {}
    assert parse_spec_counters("garbage\nllamacpp:n_decode_total not_a_number") == {}


def test_real_draft_counters_are_still_passed_through_if_a_build_grows_them() -> None:
    """Matched by SUBSTRING, not exact name: llama.cpp renames metrics and this box tracks
    master, so a build that adds them should surface them without a code change."""
    from jbrain.llm.local_gateway import parse_spec_counters

    got = parse_spec_counters(
        "llamacpp:n_draft_total 400\n"
        'llamacpp:n_draft_accepted_total{slot="0"} 260\n'
        "llamacpp:n_decode_total 100\n"
        "llamacpp:tokens_predicted_total 200"
    )
    assert got["accept_rate"] == 0.65
    assert got["tokens_per_step"] == 2.0


@pytest.mark.anyio
async def test_slots_and_metrics_refuse_a_non_resident_model() -> None:
    """Same refusal as props, for the same reason: these read through llama-swap's
    /upstream/ passthrough, which LOADS the model on demand outside the residency budget.
    A read-only diagnostic must never be able to commit device memory — doing exactly that
    froze this host to a power cycle."""
    gateway = LocalGatewayClient("http://gw", transport=_transport())
    for call in (
        gateway.slots("qwen4-35b-a3b-v35-gufo"),
        gateway.metrics("qwen4-35b-a3b-v35-gufo"),
    ):
        with pytest.raises(Exception) as exc:  # noqa: PT011 — LocalGatewayError
            await call
        assert "not resident" in str(exc.value)


@pytest.mark.anyio
async def test_the_preflight_reserves_for_the_served_window_not_the_catalog_default() -> None:
    """The guard sizes off the window the engine will really serve, not the catalog's: with the
    guard blind to the override it once reserved 1.8x light for a widened model, on the one
    code path whose stated job is refusing a load rather than freezing the host. KV is linear
    in the window, so the error grows with every widening the operator makes."""
    model = local_catalog.get("qwen3.8-flash-next-gufo")
    assert model is not None
    wide = 524_288
    assert model.context_window < wide  # the premise: the box serves wider than the catalog

    at_catalog = local_catalog.load_footprint_gb(model)
    at_served = local_catalog.load_footprint_gb(model, wide)
    assert at_served > at_catalog, (at_catalog, at_served)

    # The gateway consults the override rather than the catalog: a probe with room for the
    # catalog figure but not the served one must REFUSE.
    probe = _StubProbe(_mem(124.0 - at_catalog - 8.0 + (at_served - at_catalog) / 2))
    gateway = LocalGatewayClient(
        "http://gw",
        gpu_probe=probe,
        windows_loader=_windows({model.id: wide}),
    )
    with pytest.raises(gpu_guard.GpuBudgetError):
        await gateway.load(model.served_model)


def _windows(mapping: dict[str, int]) -> Callable[[], Awaitable[Mapping[str, int]]]:
    async def load() -> Mapping[str, int]:
        return mapping

    return load


@pytest.mark.anyio
async def test_an_unreadable_override_falls_back_instead_of_blocking_the_load() -> None:
    """Settings are read per load; a DB hiccup must not become a refusal to load anything.

    The fallback is the catalog window — which under-reserves rather than over-reserves, so the
    load WATCHDOG is what covers the gap. That trade is deliberate: a guard that hard-fails
    when the settings table blinks would take the box's models offline for a transient."""
    model = local_catalog.get("qwen3.8-flash-next-gufo")
    assert model is not None

    async def boom() -> Mapping[str, int]:
        raise RuntimeError("settings unavailable")

    seen: list[str] = []
    gateway = LocalGatewayClient(
        "http://gw",
        transport=_transport(seen=seen),
        gpu_probe=_StubProbe(_mem(20.0)),  # ample for the catalog figure
        windows_loader=boom,
    )
    await gateway.load(model.served_model)
    assert any(path.endswith("/ready") for path in seen)


@pytest.mark.usefixtures("alt_gufo_model")
def test_a_finished_load_drops_the_page_cache_copy_of_the_weights(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`--no-mmap` leaves every model resident TWICE — once in GTT, once in the page cache
    the read filled — and only the GTT copy goes away on unload.

    Measured on the box: one gpt-oss-120b load took `Cached` from 5.2 to 49.1 GiB and left
    `MemFree` at 8.4 GiB of 121; after the unload the 39.4 GiB cache copy was still there.
    That invisible second copy is what livelocked the host for seven hours on 2026-08-19, so
    the drop belongs on the load chokepoint, not on the callers who remember to ask."""
    model = local_catalog.get("test-gufo-alt")
    assert model is not None
    (tmp_path / model.id).mkdir()
    (tmp_path / model.id / "weights.gguf").write_bytes(b"x" * 4096)

    dropped: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "jbrain.llm.local_weights.drop_weights_page_cache_except_mapped",
        lambda models_dir, model_id: dropped.append((models_dir, model_id)) or 12.5,
    )

    async def run() -> None:
        gateway = LocalGatewayClient(
            "http://gw",
            transport=_transport(),
            gpu_probe=_StubProbe(_mem(10.0)),
            models_dir=str(tmp_path),
        )
        await gateway.load(model.served_model)

    asyncio.run(run())
    assert dropped == [(str(tmp_path), model.id)]


@pytest.mark.usefixtures("alt_gufo_model")
def test_the_drop_is_skipped_when_the_weights_are_not_mounted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A gateway built without `models_dir` (the CLI's unload path, every structural test)
    must load exactly as before rather than erroring on a directory it cannot see."""
    called: list[object] = []
    monkeypatch.setattr(
        "jbrain.llm.local_weights.drop_weights_page_cache_except_mapped",
        lambda models_dir, model_id: called.append(models_dir),
    )

    async def run() -> None:
        gateway = LocalGatewayClient(
            "http://gw", transport=_transport(), gpu_probe=_StubProbe(_mem(10.0))
        )
        await gateway.load("test-gufo-alt")

    asyncio.run(run())
    assert called == []


@pytest.mark.usefixtures("alt_gufo_model")
def test_the_weights_cache_is_dropped_when_the_guard_aborts(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The failure path, which had no coverage at all.

    An aborted load has still READ the weights, so the page-cache copy exists — measured
    at +4.29 GiB for a 4.3 GB model on 2026-08-19, against +0.00 GiB for a SUCCESSFUL
    16.8 GB one. The drop works; it just never ran here, because `guarded_load` raises
    `GpuBudgetError` from outside its own try/finally and the drop sat on the line after
    the `await`. No unload path drops either, and the abort routes through exactly that
    unload.

    Worse than a leak: `host_metrics.read_memory_gb` counts page cache as USED, so every
    abort shrinks the apparent headroom and makes the next abort likelier, and
    `residency` suppresses `GpuBudgetError` on the end-of-turn restore — so it ratchets
    silently."""
    model = local_catalog.get("test-gufo-alt")
    assert model is not None
    (tmp_path / model.id).mkdir()
    (tmp_path / model.id / "weights.gguf").write_bytes(b"x" * 4096)

    dropped: list[str] = []
    monkeypatch.setattr(
        "jbrain.llm.local_weights.drop_weights_page_cache_except_mapped",
        lambda models_dir, model_id: dropped.append(model_id) or 4.29,
    )

    async def _refuse(*_args: object, **_kwargs: object) -> None:
        raise gpu_guard.GpuBudgetError("device memory ran away while loading")

    monkeypatch.setattr(gpu_guard, "guarded_load", _refuse)

    async def run() -> None:
        gateway = LocalGatewayClient(
            "http://gw",
            transport=_transport(),
            gpu_probe=_StubProbe(_mem(10.0)),
            models_dir=str(tmp_path),
        )
        with pytest.raises(gpu_guard.GpuBudgetError):
            await gateway.load(model.served_model)

    asyncio.run(run())
    assert dropped == [model.id], "the aborted load left its weights in the page cache"


@pytest.mark.usefixtures("alt_gufo_model")
def test_a_load_reports_the_device_delta_against_the_catalog(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The measurement that replaced three failed log-scraping attempts.

    `gpu_guard.measure_footprint` computes the GTT+VRAM a load actually pinned, from the
    samples the guard already brackets it with. It existed in the tree the whole time,
    wired into one of six call sites, while `local_gateway` — the path every caller goes
    through — threw its baseline away.

    It is also the only instrument that can see the VISION PROJECTOR: mmproj weights print
    as `model size:`, not `model buffer size`, so no log parser counts them, and the
    projector balloon is what every freeze on this box involved."""
    model = local_catalog.get("test-gufo-alt")
    assert model is not None
    (tmp_path / model.id).mkdir()
    (tmp_path / model.id / "weights.gguf").write_bytes(b"x")

    events: list[dict[str, object]] = []
    monkeypatch.setattr(
        local_gateway.log, "warning", lambda event, **kw: events.append({"e": event, **kw})
    )
    monkeypatch.setattr(
        local_gateway.log, "info", lambda event, **kw: events.append({"e": event, **kw})
    )

    async def run() -> None:
        # 10 GB of device memory in use before, 14 GB after: a 4 GB delta.
        #
        # Two DISTINCT samples on purpose. An earlier version passed one — and `_StubProbe`
        # repeats its last sample, so both reads were 10.0 and the delta this test claims to
        # check was zero. It asserted a footprint had been reported, and one had: 0.0. The
        # test was green on precisely the defect that later showed up on the box as
        # `measured_gb 0.0, drift_gb -26.59`.
        probe = _StubProbe(_mem(10.0), _mem(14.0))
        gateway = LocalGatewayClient(
            "http://gw", transport=_transport(), gpu_probe=probe, models_dir=str(tmp_path)
        )
        await gateway.load(model.served_model)

    asyncio.run(run())
    measured = [e for e in events if e["e"] == "local_gateway.footprint_measured"]
    assert measured, f"no footprint reported; saw {[e['e'] for e in events]}"
    row = measured[-1]
    assert row["model"] == model.id
    assert "predicted_gb" in row and "drift_gb" in row
    # Pin the VALUE, not just the key: a measurement that is always 0.0 has every key too.
    assert row["measured_gb"] == 4.0


@pytest.mark.usefixtures("alt_gufo_model")
def test_an_eviction_that_races_the_measurement_is_not_a_zero_footprint(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OBSERVED on the box: a load whose model was gone by sample time logged
    `measured_gb 0.0, drift_gb -26.59` at WARNING — which reads as the catalog
    over-predicting a 27B by its entire size, the exact inverse of the truth.

    A resident model always pins GB, so a delta at or below zero is a failed measurement,
    not a free model. Same class of lie as `if freed:` hiding the drop that freed nothing."""
    model = local_catalog.get("test-gufo-alt")
    assert model is not None
    (tmp_path / model.id).mkdir()
    (tmp_path / model.id / "weights.gguf").write_bytes(b"x")

    events: list[str] = []
    monkeypatch.setattr(local_gateway.log, "info", lambda event, **_kw: events.append(event))
    monkeypatch.setattr(local_gateway.log, "warning", lambda event, **_kw: events.append(event))

    async def run() -> None:
        # Same reading before and after: whatever the load pinned is already gone.
        probe = _StubProbe(_mem(10.0), _mem(10.0))
        gateway = LocalGatewayClient(
            "http://gw", transport=_transport(), gpu_probe=probe, models_dir=str(tmp_path)
        )
        await gateway.load(model.served_model)

    asyncio.run(run())
    assert "local_gateway.footprint_unmeasured" in events
    assert "local_gateway.footprint_measured" not in events, (
        "a raced eviction was reported as a real measurement of zero"
    )


@pytest.mark.usefixtures("alt_gufo_model")
def test_a_probe_less_load_reports_nothing_rather_than_zero(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No probe means no measurement — and a measurement of 0.0 would read as a model that
    costs nothing, i.e. infinite headroom. Silence is the only safe answer."""
    model = local_catalog.get("test-gufo-alt")
    assert model is not None
    events: list[str] = []
    monkeypatch.setattr(local_gateway.log, "info", lambda event, **_kw: events.append(event))
    monkeypatch.setattr(local_gateway.log, "warning", lambda event, **_kw: events.append(event))

    async def run() -> None:
        gateway = LocalGatewayClient("http://gw", transport=_transport())
        await gateway.load(model.served_model)

    asyncio.run(run())
    assert "local_gateway.footprint_measured" not in events


@pytest.mark.anyio
@pytest.mark.usefixtures("alt_gufo_model")
async def test_warming_an_already_resident_model_is_not_asked_to_make_room_for_it() -> None:
    """The pre-flight samples device memory that ALREADY holds this model's footprint, then
    asks for room for a second copy of it. So the fuller the box is with the very model being
    warmed, the likelier it is to refuse to warm it.

    MEASURED 2026-08-21: `POST /api/debug/llm/local-models/gpt-oss-120b/prime` on a RESIDENT
    gpt-oss-120b answered 500 — "needs ~68.5 GB but only 34.5 GB is safely available" — on a
    box holding exactly one healthy model with 105 GiB free. `warm_keeper` had worked around
    this at its own call site, which left every other caller carrying it: the owner's Load
    button (`gateway_load`) and the debug console's prime (`gateway_prime`) both land here.

    Warming a model that is already up is not a load and cannot need room for one."""
    model = local_catalog.get("test-gufo-alt")
    assert model is not None
    room = local_catalog.load_footprint_gb(model)
    # Exactly the state a healthy resident model produces: its own footprint accounted for,
    # and nowhere near enough left for a second copy. The old code refused here.
    probe = _StubProbe(_mem(124.0 - room + 1.0))

    seen: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path == "/running":
            return httpx.Response(200, json={"running": [{"model": "test-gufo-alt"}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": ""}}]})

    gateway = LocalGatewayClient(
        "http://gw", transport=httpx.MockTransport(handler), gpu_probe=probe
    )
    await gateway.load("test-gufo-alt")  # must not raise
    # And it really did warm — the point of the call is the prefill, not a no-op return.
    assert any(p.endswith("/v1/chat/completions") for p in seen)


@pytest.mark.anyio
@pytest.mark.usefixtures("alt_gufo_model")
async def test_a_model_that_is_not_resident_is_still_admitted_first() -> None:
    """The escape hatch above must not become a way to skip the guard. A COLD model on the
    same too-full box is still refused — that is the freeze this whole chokepoint exists to
    prevent, and it is one `running()` reading away from the case that must pass."""
    model = local_catalog.get("test-gufo-alt")
    assert model is not None
    probe = _StubProbe(_mem(124.0 - local_catalog.load_footprint_gb(model) + 1.0))

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/running":
            return httpx.Response(200, json={"running": [{"model": "something-else"}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": ""}}]})

    gateway = LocalGatewayClient(
        "http://gw", transport=httpx.MockTransport(handler), gpu_probe=probe
    )
    with pytest.raises(gpu_guard.GpuBudgetError):
        await gateway.load("test-gufo-alt")


@pytest.mark.anyio
@pytest.mark.usefixtures("alt_gufo_model")
async def test_a_model_that_is_STOPPING_does_not_get_the_resident_free_pass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The already-resident escape hatch must not swallow a model on its way OUT.

    llama-swap's `/running` filters only `stopped` and `shutdown`, so a model it is in the
    middle of stopping is still listed there — and the branch above reads that list. Taking it
    for a stopping model skips the device pre-flight AND the watchdog, and then issues a health
    GET that makes llama-swap launch a fresh process: an unguarded load, which on this box is
    the power-cycle path.

    The fix WAITS for the stop rather than re-deciding on the state name (asking for room while
    the dying model's footprint is still charged double-counts it — the error three earlier
    attempts made). So the load here must reach the guard, and be refused by it: the box is
    full, and a stopping model buys no exemption from that."""
    monkeypatch.setattr(local_gateway, "STOP_SETTLE_POLL_S", 0.01)
    model = local_catalog.get("test-gufo-alt")
    assert model is not None
    probe = _StubProbe(_mem(124.0 - local_catalog.load_footprint_gb(model) + 1.0))
    polls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal polls
        if request.url.path == "/running":
            polls += 1
            # Stopping for the first two reads, then the process is reaped and gone.
            listed = [{"model": "test-gufo-alt", "state": "stopping"}] if polls <= 2 else []
            return httpx.Response(200, json={"running": listed})
        return httpx.Response(200, json={"choices": [{"message": {"content": ""}}]})

    gateway = LocalGatewayClient(
        "http://gw", transport=httpx.MockTransport(handler), gpu_probe=probe
    )
    with pytest.raises(gpu_guard.GpuBudgetError):
        await gateway.load("test-gufo-alt")
    assert probe.calls >= 1, "the guard never ran — the stopping model took the resident branch"
    assert polls > 1, "it never waited for the stop to land"


@pytest.mark.anyio
@pytest.mark.usefixtures("alt_gufo_model")
async def test_a_stop_that_never_lands_is_refused_rather_than_loaded_over(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The timeout's fallthrough is a REFUSAL, because the only other fallthrough is the
    unguarded load this exists to prevent. Retryable by design — the caller's next attempt
    meets a settled box — so it must not be a `GpuBudgetError`, which reads as 'this box
    cannot hold this model'."""
    monkeypatch.setattr(local_gateway, "STOP_SETTLE_TIMEOUT_S", 0.0)
    monkeypatch.setattr(local_gateway, "STOP_SETTLE_POLL_S", 0.01)
    seen: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path == "/running":
            return httpx.Response(
                200, json={"running": [{"model": "test-gufo-alt", "state": "stopping"}]}
            )
        return httpx.Response(200, json={"choices": [{"message": {"content": ""}}]})

    gateway = LocalGatewayClient(
        "http://gw", transport=httpx.MockTransport(handler), gpu_probe=_StubProbe(_mem(10.0))
    )
    with pytest.raises(local_gateway.LocalGatewayError, match="stopping"):
        await gateway.load("test-gufo-alt")
    assert not any("/health" in path for path in seen), (
        "it issued the health GET anyway, which is what makes llama-swap relaunch: " + repr(seen)
    )


def _admitted_load_calls() -> list[tuple[pathlib.Path, ast.Call, str]]:
    """Every call to the two shared warm helpers, with the `residency` it passes."""
    found: list[tuple[pathlib.Path, ast.Call, str]] = []
    for path in _SRC.rglob("*.py"):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = (
                func.attr
                if isinstance(func, ast.Attribute)
                else func.id
                if isinstance(func, ast.Name)
                else ""
            )
            if name not in {"gateway_load", "gateway_prime"}:
                continue
            passed = next((kw for kw in node.keywords if kw.arg == "residency"), None)
            found.append((path, node, "" if passed is None else ast.unparse(passed.value)))
    return found


# The only two ways a caller may name the coordinator. Both can evaluate to None on a build
# with none wired, which is a DOCUMENTED degradation, not a hole: `LocalGatewayClient.load`
# still runs the device-memory guard, so an unadmitted warm loses EVICTION (a model that
# would have fit after freeing room is refused with a 409) but can never take the box down.
# A third spelling is how that distinction gets lost, so it fails here until it is added
# deliberately.
_APPROVED_RESIDENCY = {
    "residency",  # the DI dependency (get_residency) — owner + worker paths
    "getattr(request.app.state, 'residency', None)",  # debug console routes
}


def test_every_shared_warm_is_handed_a_residency_by_an_approved_name() -> None:
    """`residency` is a required keyword on both helpers, so pyright already catches an
    omission. What it cannot see is the VALUE: `None` is legal, and a getattr default that
    silently yields it is how the debug console spent two loads evicting nothing at all."""
    calls = _admitted_load_calls()
    assert calls, "the AST scan found no gateway_load/gateway_prime calls — the check has rotted"
    wrong = [
        f"{path.relative_to(_SRC)}:{call.lineno} passes {expr or '<nothing>'}"
        for path, call, expr in calls
        if expr not in _APPROVED_RESIDENCY
    ]
    assert not wrong, (
        "unapproved residency= at: "
        + "; ".join(wrong)
        + " — a load helper must be handed the box's coordinator by one of "
        + str(sorted(_APPROVED_RESIDENCY))
        + ". A bare None (or a new getattr default) makes the warm evict nothing; if that is "
        + "really what you want, add the spelling to _APPROVED_RESIDENCY and say why."
    )


def test_production_never_wires_an_inert_residency() -> None:
    """`ResidencyWiring.inert()` fills every switch with its do-nothing fallback, which is what
    tests and a cloud-only build want. It is also a way to satisfy the required-argument
    constructor without wiring anything — the half-wired gate all over again, one call shorter.
    Production names every switch or it does not build."""
    users = []
    for path in _SRC.rglob("*.py"):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "inert"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "ResidencyWiring"
            ):
                users.append(f"{path.relative_to(_SRC)}:{node.lineno}")
    assert not users, (
        "ResidencyWiring.inert() called in production code at: "
        + ", ".join(users)
        + " — inert() is for tests and cloud-only builds. A real box must name every switch, so "
        + "that a missing one is a pyright error rather than a gate that admits everything."
    )


def test_a_no_room_refusal_defers_the_job_rather_than_burning_a_retry() -> None:
    """A job that cannot get memory should wait for memory, not exhaust its retry budget
    against it.

    `ResidencyError` already deferred. `GpuBudgetError` — the same answer from the device
    pre-flight rather than the host projection — fell through to the generic
    `except Exception` handler, which FAILS the job and burns an attempt. A box briefly full
    could therefore exhaust a job's retries without the job ever being wrong.

    Structural rather than behavioral: the handler lives inside the worker's job loop, which
    needs a live queue to drive, and nothing exercises those clauses today (the behavioral
    test belongs with the integration suite). What this pins is the part that regressed — WHICH
    exceptions reach the defer, and that the defer still precedes the catch-all."""
    src = (_SRC / "worker.py").read_text()
    tree = ast.parse(src)

    defer_handlers = [
        h
        for node in ast.walk(tree)
        if isinstance(node, ast.Try)
        for h in node.handlers
        if "queue.defer" in ast.unparse(h)
    ]
    assert defer_handlers, "no handler defers a job any more — the no-room path is gone"

    caught: set[str] = set()
    for handler in defer_handlers:
        if handler.type is None:  # a bare `except:` catches everything and names nothing
            continue
        named = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
        caught |= {ast.unparse(t).rsplit(".", 1)[-1] for t in named}
    assert {"ResidencyError", "GpuBudgetError"} <= caught, (
        f"the defer handler catches {sorted(caught)} — a refusal it misses fails the job "
        "and burns a retry attempt instead of waiting for the box to have room"
    )

    for node in ast.walk(tree):
        if not isinstance(node, ast.Try):
            continue
        names = [ast.unparse(h.type) if h.type else "bare" for h in node.handlers]
        if any("queue.defer" in ast.unparse(h) for h in node.handlers):
            deferring = next(
                i for i, h in enumerate(node.handlers) if "queue.defer" in ast.unparse(h)
            )
            catch_alls = [i for i, n in enumerate(names) if n in ("Exception", "bare")]
            assert all(i > deferring for i in catch_alls), (
                "a catch-all precedes the defer handler, so a no-room refusal is swallowed "
                "as a generic failure before it can defer"
            )


def test_every_reservation_ledger_in_src_decides_rather_than_shadows() -> None:
    """The L2b flip, pinned. shadow=True was the observation period; it ended with the
    2026-08-23 roster sweep (every enforceable declaration measured, zero false shadow
    refusals). A construction that omits the shadow argument silently inherits the default and
    that process's box goes back to narrating refusals it does not act on."""
    found: list[tuple[str, int]] = []
    bad: list[tuple[str, int]] = []
    for path in _SRC.rglob("*.py"):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "ReservationLedger"
            ):
                found.append((path.name, node.lineno))
                shadow = {k.arg: k.value for k in node.keywords}.get("shadow")
                if not (isinstance(shadow, ast.Constant) and shadow.value is False):
                    bad.append((path.name, node.lineno))
    assert found, "no ReservationLedger constructions found in src/ — did the name change?"
    assert not bad, f"constructions not explicitly shadow=False: {bad}"


# --- admission relief: stale page cache must not strand a load (2026-10-12) ---------------


def _running_transport(resident: list[str] | None) -> httpx.MockTransport:
    """`_transport` with an explicit `/running`: `resident` names, or None for a read that
    fails, so the relief's dependence on knowing the resident set is visible."""

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/running":
            if resident is None:
                return httpx.Response(503)
            return httpx.Response(200, json={"running": [{"model": m} for m in resident]})
        return httpx.Response(200, json={"choices": [{"message": {"content": ""}}]})

    return httpx.MockTransport(handler)


class _CachedHost:
    """`/proc/meminfo` as the guard reads it, with `stale_gb` of page cache counted as used
    until a weights or slot-file drop releases it — the 2026-10-12 box in miniature."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, stale_gb: float, frees: bool) -> None:
        self.stale_gb = stale_gb
        self.dropped: list[str] = []
        self._frees = frees
        monkeypatch.setattr(
            "jbrain.llm.gpu_guard.read_memory_gb", lambda path="/proc/meminfo": self.reading()
        )
        monkeypatch.setattr(local_weights, "drop_weights_page_cache", self._drop("weights"))
        monkeypatch.setattr(
            local_weights, "drop_weights_page_cache_except_mapped", self._drop("keep-mapped")
        )

    def reading(self) -> tuple[float, float]:
        return 124.0, 2.0 + self.stale_gb

    def _drop(self, kind: str) -> Callable[[str, str], float | None]:
        def drop(_dir: str, model_id: str) -> float | None:
            self.dropped.append(f"{model_id}:{kind}")
            if self._frees:
                self.stale_gb = 0.0
            return None  # cachestat is blocked in the api container: unmeasured, as live

        return drop


@pytest.mark.anyio
@pytest.mark.usefixtures("alt_gufo_model")
async def test_a_load_refused_only_by_stale_page_cache_drops_it_and_loads(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """MEASURED 2026-10-12: Flash-Next unloaded, then every reload for nine minutes was refused
    "needs ~87.9 GB but only 86.3 GB is safely available — bound by the host limit (GTT
    0.1/124.0 GB used ...)" with ~20.6 GiB in `Cached`. Nothing was loaded; the cache was
    residue, counted as used, and only a global `drop_caches` (an owner-run Update) cleared it.
    The pre-flight now drops non-resident models' cache, re-reads host memory, then decides."""
    model = local_catalog.get("test-gufo-alt")
    assert model is not None
    projected = local_catalog.load_footprint_gb(model)
    # Free pages 1.6 GB short of the projection plus the floor, as on the box.
    host = _CachedHost(monkeypatch, stale_gb=124.0 - 2.0 - projected - 6.0 + 1.6, frees=True)
    gateway = LocalGatewayClient(
        "http://gw",
        transport=_running_transport([]),
        gpu_probe=_StubProbe(_mem(0.1)),
        models_dir=str(tmp_path),
    )
    await gateway.load(model.served_model)
    assert f"{model.id}:weights" in host.dropped  # its own residue, before admission
    assert "qwen3.8-flash-next-gufo:weights" in host.dropped  # a departed model's whole file too
    assert host.stale_gb == 0.0


@pytest.mark.anyio
@pytest.mark.usefixtures("alt_gufo_model")
async def test_the_admission_relief_spares_every_resident_model(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A resident model's cache may be its working set (Flash-Next serves its engram from it),
    so the pre-admission sweep leaves it alone — only what nothing is serving goes."""
    resident = local_catalog.get("qwen3.8-flash-next-gufo")
    assert resident is not None
    host = _CachedHost(monkeypatch, stale_gb=100.0, frees=False)
    gateway = LocalGatewayClient(
        "http://gw",
        transport=_running_transport([resident.served_model]),
        gpu_probe=_StubProbe(_mem(0.1)),
        models_dir=str(tmp_path),
    )
    with pytest.raises(gpu_guard.GpuBudgetError, match="bound by the host limit"):
        await gateway.load("test-gufo-alt")
    assert host.dropped, "the refusal ran without trying the drop"
    # Its first sighting may still get the range-aware drop (`_drop_cache_for_unannounced`,
    # engram kept); what must never happen is a whole-file drop under it.
    assert f"{resident.id}:weights" not in host.dropped, host.dropped


@pytest.mark.anyio
@pytest.mark.usefixtures("alt_gufo_model")
async def test_a_drop_that_frees_nothing_still_refuses(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The livelock rule holds: page cache is never counted as free. If the drop leaves the
    box short, the re-check refuses exactly as before — once, not in a loop."""
    host = _CachedHost(monkeypatch, stale_gb=100.0, frees=False)
    gateway = LocalGatewayClient(
        "http://gw",
        transport=_running_transport([]),
        gpu_probe=_StubProbe(_mem(0.1)),
        models_dir=str(tmp_path),
    )
    with pytest.raises(gpu_guard.GpuBudgetError, match="refusing to load"):
        await gateway.load("test-gufo-alt")
    assert host.dropped.count("test-gufo-alt:weights") == 1


@pytest.mark.anyio
@pytest.mark.usefixtures("alt_gufo_model")
async def test_no_admission_relief_when_the_resident_set_is_unknown(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed `/running` read is not an empty box. Sweeping every model then could evict a
    serving Flash-Next's engram, so the refusal stands untouched."""
    host = _CachedHost(monkeypatch, stale_gb=100.0, frees=True)
    gateway = LocalGatewayClient(
        "http://gw",
        transport=_running_transport(None),
        gpu_probe=_StubProbe(_mem(0.1)),
        models_dir=str(tmp_path),
    )
    with pytest.raises(gpu_guard.GpuBudgetError):
        await gateway.load("test-gufo-alt")
    assert host.dropped == []
