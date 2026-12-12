"""The jerv prompt-cache disk layer: every rule here answers a way a prior draft failed.

v1 (removed 2026-08-21) saved background garbage, restored stubs silently, and was inert
on the hybrids. v2's first draft was then caught by its own adversarial review comparing
two counters llama-server never makes equal — an idle slot's `n_prompt_tokens` is the
whole cache, prompt plus generated tokens, and a restored-but-unused slot reports no size
at all. The store's module docstring carries both post-mortems; these tests pin the rules
that answer them: a threshold gate instead of an equality, a restored-unused memo, exact
counts only where the max_tokens=1 prime makes them exact, poison files deleted on every
failure, and the save directory read off the launch line the server actually runs."""

import json
import os
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

import jbrain.llm.kv_prefix as _kv_prefix_mod
from jbrain import box_events
from jbrain.llm import kv_conversation, kv_prefix, llama_swap_config, local_catalog
from jbrain.llm.kv_prefix import MIN_PREFIX_TOKENS, KvPrefixStore
from jbrain.llm.local_gateway import LocalGatewayError
from jbrain.llm.slot_roles import SlotRole
from jbrain.llm.types import LlmTool

pytestmark = pytest.mark.usefixtures("legacy_models")

PRIME = 28757  # the measured jerv prefix on gpt-oss-120b — a realistic count

TOOLS = [LlmTool(name="notes", description="read notes", input_schema={"type": "object"})]

# The launch line's --slot-save-path is keyed by CATALOG ID, which differs from the served
# name for the VL models — the id≠served case is the one a gpt-oss-only fixture cannot see.
SERVED = "qwen3-vl-30b-a3b"
MODEL_ID = "qwen3-vl-30b"


_LIVE_SLOT: dict[str, object] = json.loads(
    (Path(__file__).parent / "fixtures" / "llama_slots_idle.json").read_text()
)["slot"]


@pytest.fixture(autouse=True)
def _roomy_disk(monkeypatch: pytest.MonkeyPatch) -> None:
    """The store refuses a save that would leave the volume under 20 GiB free; a test's
    scratch disk is not the box's models volume."""
    monkeypatch.setattr(_kv_prefix_mod, "_free_bytes", lambda _folder: 10**13)


def fresh_slot(**over: object) -> dict[str, object]:
    """A slot that has NEVER served a request: no `n_prompt_tokens` key at all.

    Distinct from `slot(n_prompt_tokens=0)`, and the distinction is the module's whole
    threshold argument — a slot restored into but not yet used reports no size, which is why
    `_restored_unused` has to stand in for it. Keeping the key at a small number here would
    quietly test a different thing."""
    out = slot(**over)
    out.pop("n_prompt_tokens", None)
    return out


def slot(**over: object) -> dict[str, object]:
    """A slot dict with EVERY key llama-server actually sends, overridden per test.

    Captured off the live box (see the fixture's own `_why`): the hand-written three-key
    dicts these replace made the fakes agree with this module's docstring instead of testing
    against the server, so the suite could not tell a correct reading of llama.cpp from a fake
    written to match the reading. Two things the real body settles, both of which the code
    reasons about: `n_prompt_tokens_cache` reads 0 on an idle slot that has served a request
    (which is why the store must never use it), and `params.n_keep` is 0 (nothing pins the
    prefix head if context shift ever engages)."""
    return {**_LIVE_SLOT, **over}


class FakeGateway:
    """Slots + save/restore with scripted answers, recording every call. `writes_to` makes
    save_slot create the file the way the real llama-server does — the store never writes
    slot files itself."""

    def __init__(self, writes_to: Path | None = None) -> None:
        self.slot_state: list[dict[str, object]] = []
        self.save_response: dict[str, object] | Exception = {"n_saved": PRIME}
        self.restore_response: dict[str, object] | Exception = {"n_restored": PRIME}
        self.saved: list[tuple[str, int, str]] = []
        self.restored: list[tuple[str, int, str]] = []
        self._writes_to = writes_to

    async def slots(self, served_model: str) -> list[dict[str, object]]:
        return self.slot_state

    async def save_slot(self, served: str, slot_id: int, filename: str) -> dict:
        self.saved.append((served, slot_id, filename))
        if self._writes_to is not None:
            (self._writes_to / filename).write_bytes(b"\0" * 64)
        if isinstance(self.save_response, Exception):
            raise self.save_response
        return dict(self.save_response)

    async def restore_slot(self, served: str, slot_id: int, filename: str) -> dict:
        self.restored.append((served, slot_id, filename))
        if isinstance(self.restore_response, Exception):
            raise self.restore_response
        return dict(self.restore_response)


def _write_config(root: Path, *, window: int = 131072, save_path: str | None = "default") -> None:
    """A rendered config the way the generator writes it: the save path keyed by MODEL_ID
    while the model is addressed by its served name."""
    if save_path == "default":
        save_path = f"/models/{llama_swap_config.KVSLOT_DIR}/{MODEL_ID}"
    flag = f" --slot-save-path {save_path}" if save_path else ""
    (root / "llama-swap.yaml").write_text(
        f"models:\n  {SERVED}:\n    cmd: llama-server -c {window}{flag}\n"
    )


@pytest.fixture
def root(tmp_path: Path) -> Path:
    _write_config(tmp_path)
    (tmp_path / llama_swap_config.KVSLOT_DIR / MODEL_ID).mkdir(parents=True)
    return tmp_path


def _id_dir(root: Path) -> Path:
    return root / llama_swap_config.KVSLOT_DIR / MODEL_ID


def _store(
    root: Path, *, writing: bool = False, budget: int = kv_prefix.MAX_STORE_BYTES
) -> tuple[KvPrefixStore, FakeGateway]:
    gw = FakeGateway(writes_to=_id_dir(root) if writing else None)
    return KvPrefixStore(gw, str(root), max_store_bytes=budget), gw  # type: ignore[arg-type]


def _d(value: object) -> Any:
    """Narrow one level of `snapshot()`'s JSON. It is typed `dict[str, object]` because it
    is a wire payload, not a model — the tests do the narrowing rather than the route."""
    assert isinstance(value, dict | list)
    return value


def _fingerprint_of(store: KvPrefixStore, system: str) -> str:
    """The identity a turn with this system prompt would look for."""
    fp = store.identity_of(SERVED, system, TOOLS, None)
    assert fp is not None
    return fp


def _seed_prime(store: KvPrefixStore, system: str, tokens: int = PRIME) -> None:
    """Record a prime's token count the way a real save does: under the IDENTITY's
    fingerprint, not the served model. The count belongs to the identity — a model whose tool
    set or effort flaps has two identities and two counts, and keying it by model is what made
    one identity's restore delete the other's good file."""
    resolved = store._resolve(SERVED, system, TOOLS, None)
    assert resolved is not None
    store._prime_tokens[resolved[0]] = tokens


def _slot_files(root: Path) -> list[str]:
    """The slot state on disk: a prefix's description (`.about`) is not state, only a label."""
    folder = _id_dir(root)
    if not folder.exists():
        return []
    return sorted(p.name for p in folder.iterdir() if not p.name.endswith(".about"))


def _plant_file(root: Path, store: KvPrefixStore, system: str) -> Path:
    """The file a prior successful save would have left, at the CURRENT fingerprint."""
    resolved = store._resolve(SERVED, system, TOOLS, None)
    assert resolved is not None
    fingerprint, save_dir, _identity = resolved
    assert Path(save_dir) == _id_dir(root), "the store must look where the server saves"
    path = Path(save_dir) / f"{fingerprint}.kvslot"
    path.write_bytes(b"\0" * 64)
    return path


@pytest.fixture
def events(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, str | None]]:
    """Spy on the owner-visible narration — the stated point of the feature. The store
    must speak through the module CONSTANTS, or a backend typo silently unlabels the
    rows the frontend tests assume."""
    recorded: list[tuple[str, str, str | None]] = []

    async def _spy(kind: str, subject: str, *, detail: str | None = None, **kw: object) -> None:
        recorded.append((kind, subject, detail))

    monkeypatch.setattr(box_events, "record", _spy)
    return recorded


# ---- save -------------------------------------------------------------------------------


async def test_save_captures_only_the_slot_that_exactly_matches_the_prime(
    root: Path, events: list
) -> None:
    """v1's fatal flaw inverted: identification is an exact integer match on the prime's own
    token count (exact ONLY because the max_tokens=1 prime leaves the cache at precisely
    its prompt size), so 'whatever held the slot' can never be what gets saved."""
    store, gw = _store(root)
    gw.slot_state = [
        slot(id=0, n_prompt_tokens=512, is_processing=False),  # background residue
        slot(id=2, n_prompt_tokens=PRIME, is_processing=True),  # mid-request twin
        slot(id=1, n_prompt_tokens=PRIME, is_processing=False),  # the prime
    ]
    assert await store.save_after_prime(SERVED, "persona", TOOLS, PRIME) is True
    assert [s[1] for s in gw.saved] == [1], "must save the idle matching slot only"
    assert events == [
        (box_events.KV_PREFIX_SAVED, SERVED, f"{PRIME}-token jerv prefix saved to disk")
    ]


async def test_save_refuses_when_no_idle_slot_matches_the_prime_count(root: Path) -> None:
    """Zero idle matches means something replaced the prime between the converse returning
    and the slots read — the exact race v1 lost by saving anyway. A BUSY slot at the right
    count is mid-request, in-flux state: it does not count as a match either."""
    store, gw = _store(root)
    gw.slot_state = [
        slot(id=0, n_prompt_tokens=512, is_processing=False),
        slot(id=1, n_prompt_tokens=PRIME, is_processing=True),
    ]
    assert await store.save_after_prime(SERVED, "persona", TOOLS, PRIME) is False
    assert gw.saved == []


async def test_save_disowns_a_file_whose_n_saved_disagrees(root: Path) -> None:
    """The server's own count is the second check: a mismatch means the slot moved under
    the save, and the file on disk is NOT the prime — it must not survive to be restored.
    Only THAT file: another config's cache was verified under its own count, and deleting
    it for this save's failure would re-charge a prefill the owner already paid."""
    store, gw = _store(root, writing=True)
    gw.slot_state = [slot(id=1, n_prompt_tokens=PRIME, is_processing=False)]
    gw.save_response = {"n_saved": 412}
    (_id_dir(root) / "deadbeef.kvslot").write_bytes(b"junk")
    assert await store.save_after_prime(SERVED, "persona", TOOLS, PRIME) is False
    assert _slot_files(root) == ["deadbeef.kvslot"], "only the bad write is disowned"


async def test_a_save_that_errors_deletes_its_own_partial_file(root: Path) -> None:
    """A failed or timed-out save can leave a PARTIAL file at the trusted name; because an
    existing file short-circuits every future save, leaving it would poison this
    fingerprint until a config change happened to move it."""
    store, gw = _store(root, writing=True)
    gw.slot_state = [slot(id=1, n_prompt_tokens=PRIME, is_processing=False)]
    gw.save_response = LocalGatewayError("timed out mid-write")
    assert await store.save_after_prime(SERVED, "persona", TOOLS, PRIME) is False
    assert _slot_files(root) == [], "the partial file must not survive"
    # ...and with the poison gone, a healthy retry succeeds where it would have
    # short-circuited against the junk.
    gw.save_response = {"n_saved": PRIME}
    assert await store.save_after_prime(SERVED, "persona", TOOLS, PRIME) is True


async def test_both_slot_configs_keep_their_files_and_each_restores_its_own(
    root: Path,
) -> None:
    """The owner flips the interactive slot (1↔2), which rewrites the launch line and moves
    the fingerprint. Under the byte budget BOTH configs' caches persist — the flip that used
    to delete the other side's file and re-charge a ~2 min prefill (observed live,
    2026-08-23) now restores in ~100 ms from whichever file matches."""
    store, gw = _store(root, writing=True)
    gw.slot_state = [slot(id=1, n_prompt_tokens=PRIME, is_processing=False)]
    assert await store.save_after_prime(SERVED, "persona", TOOLS, PRIME) is True
    _write_config(root, window=262144)  # the other slot config: a different launch line
    store2, gw2 = _store(root, writing=True)
    gw2.slot_state = [slot(id=1, n_prompt_tokens=PRIME, is_processing=False)]
    assert await store2.save_after_prime(SERVED, "persona", TOOLS, PRIME) is True
    assert len(_slot_files(root)) == 2, "a config flip must not evict the other config"
    # Flip back: the ORIGINAL config's store finds its own file and restores it.
    _write_config(root)
    store3, gw3 = _store(root)
    gw3.slot_state = [slot(id=0, n_prompt_tokens=0, is_processing=False)]
    assert await store3.restore_if_lost(SERVED, "persona", TOOLS) is True
    restored_name = gw3.restored[0][2]
    assert restored_name == gw.saved[0][2], "flipping back restores the matching file"


async def test_the_budget_evicts_least_recently_used_across_all_models(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Past MAX_STORE_BYTES the oldest-by-mtime files go first, store-wide (another model's
    folder is the same budget), and the just-saved file survives whatever its clock says."""
    other = root / llama_swap_config.KVSLOT_DIR / "other-model"
    other.mkdir(parents=True)
    oldest = other / ("aa" * 16 + ".kvslot")
    oldest.write_bytes(b"\0" * 64)
    os.utime(oldest, (1_000, 1_000))
    middle = _id_dir(root) / ("bb" * 16 + ".kvslot")
    middle.write_bytes(b"\0" * 64)
    os.utime(middle, (2_000, 2_000))
    newest = _id_dir(root) / ("cc" * 16 + ".kvslot")
    newest.write_bytes(b"\0" * 64)
    os.utime(newest, (3_000, 3_000))
    store, gw = _store(root, writing=True, budget=192)  # 4 × 64-byte files > this
    gw.slot_state = [slot(id=1, n_prompt_tokens=PRIME, is_processing=False)]
    assert await store.save_after_prime(SERVED, "persona", TOOLS, PRIME) is True
    assert not oldest.exists(), "least-recently-used goes first"
    assert middle.exists() and newest.exists()
    assert len(_slot_files(root)) == 3  # middle + newest + the fresh save
    # Even a budget smaller than one file never eats the file just verified.
    store._max_store_bytes = 1
    saved_name = gw.saved[0][2]
    (_id_dir(root) / saved_name).unlink()
    gw.saved.clear()
    assert await store.save_after_prime(SERVED, "persona", TOOLS, PRIME) is True
    assert _slot_files(root) == [saved_name], "the just-saved file always survives"


async def test_the_checkpoint_sidecar_lives_and_dies_with_its_slot_file(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The patched engine writes `<slot file>.ckpt` (deploy/patches/0001). The store
    treats the pair as one unit: the sidecar's size counts toward the budget, eviction
    removes both, an orphaned sidecar (crash between the paired removes) is swept, and
    a known-bad slot file's sidecar goes with it — a surviving sidecar would restore
    checkpoints for state that no longer exists."""
    other = root / llama_swap_config.KVSLOT_DIR / "other-model"
    other.mkdir(parents=True)
    oldest = other / ("aa" * 16 + ".kvslot")
    oldest.write_bytes(b"\0" * 64)
    oldest_ck = other / ("aa" * 16 + ".kvslot.ckpt")
    oldest_ck.write_bytes(b"\0" * 64)
    os.utime(oldest, (1_000, 1_000))
    orphan_ck = other / ("dd" * 16 + ".kvslot.ckpt")
    orphan_ck.write_bytes(b"\0" * 64)
    newest = _id_dir(root) / ("cc" * 16 + ".kvslot")
    newest.write_bytes(b"\0" * 64)
    os.utime(newest, (3_000, 3_000))
    # oldest(64) + its sidecar(64) + newest(64) + the fresh save(>0) > 200: the budget
    # must see the sidecar's bytes, or oldest+sidecar reads as under-budget and stays.
    store, gw = _store(root, writing=True, budget=200)
    gw.slot_state = [slot(id=1, n_prompt_tokens=PRIME, is_processing=False)]
    assert await store.save_after_prime(SERVED, "persona", TOOLS, PRIME) is True
    assert not oldest.exists() and not oldest_ck.exists(), "eviction removes the pair"
    assert not orphan_ck.exists(), "an orphaned sidecar is swept"
    assert newest.exists()
    # A restore that rejects its file deletes the sidecar too.
    bad = _plant_file(root, store, "persona")
    bad_ck = bad.parent / (bad.name + ".ckpt")
    bad_ck.write_bytes(b"\0" * 8)
    store2, gw2 = _store(root)
    gw2.slot_state = [slot(id=0, n_prompt_tokens=0, is_processing=False)]
    gw2.restore_response = {"n_restored": 7}  # stub: fails the verified-size gate
    assert await store2.restore_if_lost(SERVED, "persona", TOOLS) is False
    assert not bad.exists() and not bad_ck.exists(), "a bad slot file takes its sidecar"


async def test_a_stale_file_without_its_sidecar_is_resaved_for_a_recurrent_model(
    tmp_path: Path, events: list
) -> None:
    """A slot file written by the pre-sidecar engine restores but can never REUSE on a
    checkpoint-gated model — no checkpoints ride along, so every restore re-prefills
    (measured live 2026-08-24) — and the plain touch-on-exists would freeze it that way
    forever. For a recurrent model the save must fall through and rewrite the pair; once
    the sidecar exists, it is back to a cheap touch. Attention models keep the touch
    (their restores never needed checkpoints)."""
    hybrid = "qwen3.8-27b-q4"  # recurrent + MTP: eligible only via patch_active
    (tmp_path / "llama-swap.yaml").write_text(
        f"models:\n  {hybrid}:\n    cmd: llama-server -c 131072 --spec-type draft-mtp"
        f" --slot-save-path /models/{llama_swap_config.KVSLOT_DIR}/{hybrid}\n"
    )
    save_dir = tmp_path / llama_swap_config.KVSLOT_DIR / hybrid
    save_dir.mkdir(parents=True)
    gw = FakeGateway(writes_to=save_dir)
    store = KvPrefixStore(gw, str(tmp_path), patch_active=True)  # type: ignore[arg-type]
    gw.slot_state = [slot(id=0, n_prompt_tokens=PRIME, is_processing=False)]
    resolved = store._resolve(hybrid, "persona", TOOLS, None)
    assert resolved is not None
    stale = save_dir / f"{resolved[0]}.kvslot"
    stale.write_bytes(b"\0" * 64)  # pre-sidecar era: no .ckpt beside it
    assert await store.save_after_prime(hybrid, "persona", TOOLS, PRIME) is True
    assert len(gw.saved) == 1, "a sidecar-less file on a recurrent model must be re-saved"
    # With the sidecar present the next prime is a touch again, not another 2 GiB write.
    sidecar = save_dir / f"{resolved[0]}.kvslot.ckpt"
    sidecar.write_bytes(b"\0" * 8)
    assert await store.save_after_prime(hybrid, "persona", TOOLS, PRIME) is True
    assert len(gw.saved) == 1, "once the pair exists the save is an LRU touch"


async def test_a_restore_refreshes_its_files_lru_clock(root: Path) -> None:
    """A restore IS a use: it bumps the file's mtime, so the caches that keep earning their
    restores stay and the ones nothing touches age out of the budget first."""
    store, gw = _store(root)
    gw.slot_state = [slot(id=0, n_prompt_tokens=0, is_processing=False)]
    path = _plant_file(root, store, "persona")
    os.utime(path, (1_000, 1_000))
    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is True
    assert path.stat().st_mtime > 1_000, "a successful restore must touch its file"


async def test_a_recurrent_or_unknown_model_is_never_saved(root: Path) -> None:
    """A hybrid WITHOUT the catalog opt-in refuses (nemotron: unverified restore story)
    and an uncatalogued model has no eligibility story at all — both refuse up front."""
    store, gw = _store(root)
    gw.slot_state = [slot(id=0, n_prompt_tokens=PRIME, is_processing=False)]
    assert (
        await store.save_after_prime("nemotron-3.5-lightning-30b", "persona", TOOLS, PRIME) is False
    )
    assert await store.save_after_prime("no-such-model", "persona", TOOLS, PRIME) is False
    assert gw.saved == []


async def test_the_kv_slot_restorable_flag_gates_eligibility(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The `kv_slot_restorable` catalog FLAG is what admits an otherwise-excluded model
    (a hybrid/recurrent/speculative entry) to the disk layer — the mechanism, independent
    of any live opt-in. NOTE: no shipped model sets it today — the qwen3.8 twins were
    opted in on 2026-08-23 and reverted 2026-08-24 (the restore lands but the hybrid
    re-prefills with no context checkpoint; re-enable gated on the llama-server patch).
    This pins the flag's plumbing so re-enabling is a one-line flip."""
    import jbrain.llm.kv_prefix as mod

    served = "qwen3-vl-30b-a3b"  # the fixture's served model (real catalog entry)
    base = local_catalog.get_by_served(served)
    assert base is not None
    # A recurrent+speculative variant that WITHOUT the flag would be refused, WITH it is
    # eligible — the exact override the flag exists for.
    hybrid_off = replace(base, recurrent=True, kv_slot_restorable=False)
    hybrid_on = replace(base, recurrent=True, kv_slot_restorable=True)

    monkeypatch.setattr(mod.local_catalog, "get_by_served", lambda m: hybrid_off)
    store, gw = _store(root)
    gw.slot_state = [slot(id=0, n_prompt_tokens=PRIME, is_processing=False)]
    assert await store.save_after_prime(served, "persona", TOOLS, PRIME) is False  # refused

    monkeypatch.setattr(mod.local_catalog, "get_by_served", lambda m: hybrid_on)
    assert await store.save_after_prime(served, "persona", TOOLS, PRIME) is True  # admitted
    assert len(gw.saved) == 1


async def test_the_patch_setting_gates_a_qwen_mtp_hybrid(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Fast-Qwen-loads patch setting (patch_active) is the RUNTIME gate that admits a
    recurrent + MTP-self-drafting entry to the disk layer, replacing the reverted static
    `kv_slot_restorable` flag. With the patch off the qwen MTP-hybrid is refused (stock
    server re-prefills a restored hybrid); with it on the same entry is eligible. A plain
    recurrent entry (no MTP) stays refused whatever the setting — the patch's soundness
    argument rides on MTP self-drafting verifying every draft."""
    import jbrain.llm.kv_prefix as mod

    served = "qwen3-vl-30b-a3b"  # the fixture's served model (real catalog entry)
    base = local_catalog.get_by_served(served)
    assert base is not None
    mtp_hybrid = replace(
        base,
        recurrent=True,
        kv_slot_restorable=False,
        extra_server_args=(*base.extra_server_args, "--spec-type", "draft-mtp"),
    )
    plain_hybrid = replace(base, recurrent=True, kv_slot_restorable=False)
    monkeypatch.setattr(mod.local_catalog, "get_by_served", lambda m: mtp_hybrid)

    gw = FakeGateway(writes_to=_id_dir(root))
    gw.slot_state = [slot(id=0, n_prompt_tokens=PRIME, is_processing=False)]

    off = KvPrefixStore(gw, str(root), patch_active=False)  # type: ignore[arg-type]
    assert await off.save_after_prime(served, "persona", TOOLS, PRIME) is False  # refused

    on = KvPrefixStore(gw, str(root), patch_active=True)  # type: ignore[arg-type]
    assert await on.save_after_prime(served, "persona", TOOLS, PRIME) is True  # admitted
    assert len(gw.saved) == 1

    # A plain recurrent hybrid (no MTP) is refused even with the patch on — MTP is required.
    monkeypatch.setattr(mod.local_catalog, "get_by_served", lambda m: plain_hybrid)
    gw2 = FakeGateway(writes_to=_id_dir(root))
    gw2.slot_state = [slot(id=0, n_prompt_tokens=PRIME, is_processing=False)]
    on2 = KvPrefixStore(gw2, str(root), patch_active=True)  # type: ignore[arg-type]
    assert await on2.save_after_prime(served, "persona", TOOLS, PRIME) is False


async def test_a_model_served_without_the_flag_has_no_disk_layer(root: Path) -> None:
    """Eligibility follows the launch line itself: no --slot-save-path, no saves and no
    restores — the guard cannot drift from the flag that makes either possible."""
    _write_config(root, save_path=None)
    store, gw = _store(root)
    gw.slot_state = [slot(id=1, n_prompt_tokens=PRIME, is_processing=False)]
    assert await store.save_after_prime(SERVED, "persona", TOOLS, PRIME) is False
    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is False
    assert gw.saved == [] and gw.restored == []


async def test_a_prime_below_the_floor_is_not_worth_a_file(root: Path) -> None:
    store, gw = _store(root)
    assert await store.save_after_prime(SERVED, "persona", TOOLS, 800) is False
    assert gw.saved == []


async def test_an_existing_current_file_short_circuits_the_2_gig_write(root: Path) -> None:
    # ...and the skipped write still refreshes the LRU clock: the prime that got here is a
    # use, and without the touch a re-primed unchanged config reads as the store's stalest.
    store, gw = _store(root)
    path = _plant_file(root, store, "persona")
    os.utime(path, (1_000, 1_000))
    assert await store.save_after_prime(SERVED, "persona", TOOLS, PRIME) is True
    assert gw.saved == []
    assert path.stat().st_mtime > 1_000, "the short-circuit must touch the file it trusts"


# ---- restore ----------------------------------------------------------------------------


async def test_restore_puts_the_prefix_back_when_nothing_prefix_sized_is_cached(
    root: Path, events: list
) -> None:
    store, gw = _store(root)
    _plant_file(root, store, "persona")
    _seed_prime(store, "persona")
    gw.slot_state = [
        slot(id=0, n_prompt_tokens=512, is_processing=False),
        slot(id=1, n_prompt_tokens=9000, is_processing=False),  # bigger foreign residue
    ]
    gw.restore_response = {"n_restored": PRIME}
    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is True
    # restored into the emptier slot, never the busier one
    assert [r[1] for r in gw.restored] == [0]
    assert events and events[0][0] == box_events.KV_PREFIX_RESTORED
    assert f"{PRIME}-token prompt prefix restored from disk" in (events[0][2] or "")


async def test_anything_prefix_sized_blocks_the_restore_whatever_it_is(root: Path) -> None:
    """THE gate. An idle slot's n_prompt_tokens is the whole cache — prompt plus generated
    tokens — so a conversation that grew from the prefix reads BIGGER than the prime, never
    equal. Anything at or above prime size might be that conversation, and restoring over
    it would wipe cached history to re-plant a prefix it already extends. A large foreign
    prompt reads the same and is deliberately also left alone: that mistake costs one
    un-accelerated prefill, the inverse mistake costs a conversation."""
    store, gw = _store(root)
    path = _plant_file(root, store, "persona")
    os.utime(path, (1_000, 1_000))
    _seed_prime(store, "persona")
    for cached in (PRIME, PRIME + 240, 33000):  # prime, conversation, big foreign prompt
        gw.slot_state = [
            slot(id=0, n_prompt_tokens=512, is_processing=False),
            slot(id=1, n_prompt_tokens=cached, is_processing=False),
        ]
        assert await store.restore_if_lost(SERVED, "persona", TOOLS) is False, cached
    assert gw.restored == []
    # The blocked branch is the ONLY one a healthy hot config ever reaches (the keeper's
    # settled tick), so it must be the one that keeps its file fresh in the LRU budget.
    assert path.stat().st_mtime > 1_000, "a hot config's tick must refresh its file"


async def test_before_any_prime_the_floor_protects_a_long_running_servers_cache(
    root: Path,
) -> None:
    """An api restart beside a llama-server that kept a conversation cached: the fresh
    process knows no prime size, so anything substantial (>= the floor) is untouchable
    until the keeper's first prime establishes the real number."""
    store, gw = _store(root)
    _plant_file(root, store, "persona")
    gw.slot_state = [slot(id=0, n_prompt_tokens=MIN_PREFIX_TOKENS + 5000, is_processing=False)]
    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is False
    assert gw.restored == []


async def test_a_restored_slot_reports_nothing_so_the_memo_stops_the_loop(root: Path) -> None:
    """A restored-but-unused slot has no task, hence NO n_prompt_tokens — invisible to the
    gate. Without the memo, every keeper tick would re-stream the same 2 GiB until the
    owner's first message; with it, one restore stands until a turn uses it."""
    store, gw = _store(root)
    _plant_file(root, store, "persona")
    _seed_prime(store, "persona")
    gw.slot_state = [fresh_slot(id=0, is_processing=False)]  # never served: no size key
    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is True
    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is False, "memo must hold"
    assert len(gw.restored) == 1
    # a real turn uses the restored slot; from here the slot reports its own size. The turn
    # must NAME the identity it ran: `agent.turn` is shared with the daily briefing, deep
    # research and every sub-agent, and an unnamed clear let one of those retire a restore the
    # owner's turn had not consumed.
    store.note_agent_turn(SERVED, PRIME + 300, fingerprint=_fingerprint_of(store, "persona"))
    gw.slot_state = [slot(id=0, n_prompt_tokens=512, is_processing=False)]
    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is True, (
        "after use, a genuine later loss must be restorable again"
    )


async def test_save_then_restore_compose_through_the_public_api(root: Path) -> None:
    """No private seeding: after a prime+save, the freshly primed slot must read as
    'present' to the very next probe — a store that forgot to record its own prime would
    re-restore over the state it just saved, once per process life."""
    store, gw = _store(root, writing=True)
    gw.slot_state = [slot(id=1, n_prompt_tokens=PRIME, is_processing=False)]
    assert await store.save_after_prime(SERVED, "persona", TOOLS, PRIME) is True
    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is False
    assert gw.restored == []


async def test_restore_rejects_a_stub_deletes_the_file_and_falls_back(root: Path) -> None:
    """v1 restored '400s and 2 KB files' and called it success. A restore below the floor
    (or disagreeing with the known prime count) is rejected AND the proven-bad file is
    deleted, so the next prime's save can lay down a good one instead of being
    short-circuited by the junk's existence."""
    store, gw = _store(root)
    path = _plant_file(root, store, "persona")
    _seed_prime(store, "persona")
    gw.slot_state = [slot(id=0, n_prompt_tokens=0, is_processing=False)]
    gw.restore_response = {"n_restored": 312}
    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is False
    assert not path.exists(), "a proven-bad file must not survive to poison the fingerprint"
    path2 = _plant_file(root, store, "persona")
    gw.restore_response = {"n_restored": PRIME - 1}
    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is False
    assert not path2.exists()


async def test_a_boot_restore_adopts_the_restored_count_as_the_prime_size(root: Path) -> None:
    store, gw = _store(root)
    _plant_file(root, store, "persona")
    gw.slot_state = [fresh_slot(id=0, is_processing=False)]
    gw.restore_response = {"n_restored": PRIME}
    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is True
    assert store._prime_tokens[store._resolve(SERVED, "persona", TOOLS, None)[0]] == PRIME  # type: ignore[index]


async def test_restore_waits_for_an_idle_slot_rather_than_fighting_a_live_request(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Zero the poll interval as both sibling busy-wait tests do: the behaviour under test is
    # "eight polls, still busy, give up", not the wall clock. Without it this one test slept
    # for a real 2 s — 87% of the module's runtime, on every CI run.
    monkeypatch.setattr(kv_prefix, "RESTORE_BUSY_INTERVAL_S", 0.0)
    store, gw = _store(root)
    _plant_file(root, store, "persona")
    _seed_prime(store, "persona")
    gw.slot_state = [slot(id=0, n_prompt_tokens=512, is_processing=True)]
    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is False
    assert gw.restored == []


async def test_no_file_for_the_current_fingerprint_means_no_restore(root: Path) -> None:
    store, gw = _store(root)
    (_id_dir(root) / ("ff" * 16 + ".kvslot")).write_bytes(b"stale")
    gw.slot_state = [slot(id=0, n_prompt_tokens=0, is_processing=False)]
    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is False
    assert gw.restored == []


async def test_a_gateway_error_is_contained_not_raised(root: Path) -> None:
    store, gw = _store(root)
    _plant_file(root, store, "persona")
    _seed_prime(store, "persona")
    gw.slot_state = [slot(id=0, n_prompt_tokens=0, is_processing=False)]
    gw.restore_response = LocalGatewayError("gateway went away")
    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is False
    gw2 = FakeGateway()
    store2 = KvPrefixStore(gw2, str(root))  # type: ignore[arg-type]
    gw2.slot_state = [slot(id=1, n_prompt_tokens=PRIME, is_processing=False)]
    gw2.save_response = LocalGatewayError("gateway went away")
    assert await store2.save_after_prime(SERVED, "persona-b", TOOLS, PRIME) is False


# ---- identity ---------------------------------------------------------------------------


def test_the_store_looks_exactly_where_the_launch_line_says_the_server_saves(
    root: Path,
) -> None:
    """The id-vs-served split, pinned from the direction that matters: the save dir is READ
    OFF THE LAUNCH LINE (which the generator keys by catalog id) rather than re-derived
    from the served name — so the store and the server cannot disagree about the
    directory, and an operator's --slot-save-path override moves both together."""
    store, _ = _store(root)
    resolved = store._resolve(SERVED, "persona", TOOLS, None)
    assert resolved is not None and Path(resolved[1]) == _id_dir(root)
    _write_config(root, save_path="/models/.kvslots/elsewhere")
    moved = store._resolve(SERVED, "persona", TOOLS, None)
    assert moved is not None
    assert Path(moved[1]) == root / ".kvslots" / "elsewhere"


def test_the_fingerprint_moves_with_launch_line_system_and_tools(root: Path) -> None:
    """Anything that can invalidate a saved slot must move the filename: the launch line
    (window/slots/extra args/build), the persona text, and the tool schema — and the same
    inputs must be stable, or every boot orphans the previous boot's file."""
    store, _ = _store(root)

    def fp() -> str:
        resolved = store._resolve(SERVED, "persona", TOOLS, None)
        assert resolved is not None
        return resolved[0]

    base = fp()
    assert fp() == base
    r2 = store._resolve(SERVED, "persona v2", TOOLS, None)
    assert r2 is not None and r2[0] != base
    other_tools = [LlmTool(name="notes", description="CHANGED", input_schema={"type": "object"})]
    r3 = store._resolve(SERVED, "persona", other_tools, None)
    assert r3 is not None and r3[0] != base
    _write_config(root, window=262144)
    assert fp() != base


def test_no_rendered_config_means_no_identity_and_no_disk_activity(tmp_path: Path) -> None:
    store, _ = _store(tmp_path)  # no llama-swap.yaml written
    assert store._resolve(SERVED, "persona", TOOLS, None) is None


def test_the_fingerprint_moves_with_the_reasoning_effort(root: Path) -> None:
    """The effort is part of the RENDERED prompt (gpt-oss's template writes a literal
    "Reasoning: <level>" header), so a cache saved under one effort can never match a
    prompt sent under another. If the effort didn't move the filename, changing the agent
    task's effort would restore a permanently-stale file whose save is short-circuited by
    its own existence — every reload restoring a cache no turn can use."""
    store, _ = _store(root)
    base = store._resolve(SERVED, "persona", TOOLS, None)
    low = store._resolve(SERVED, "persona", TOOLS, "low")
    high = store._resolve(SERVED, "persona", TOOLS, "high")
    assert base is not None and low is not None and high is not None
    assert len({base[0], low[0], high[0]}) == 3, "each effort keys its own file"
    assert store._resolve(SERVED, "persona", TOOLS, "low") == low  # stable per effort


async def test_a_mid_conversation_loss_restores_the_prefix_not_the_conversation(
    root: Path,
) -> None:
    """The owner's scenario (2026-08-23): a conversation several turns past the prefix,
    then an unload/reload wipes the cache. The store's job is to put the PREFIX back —
    the server's native leading-prefix match then reuses it under the conversation's
    prompt and prefills only the tail. What this pins: a lost cache mid-conversation is
    restorable (empty slot → restore fires), while a conversation still LIVE in a slot is
    never restored over (the threshold gate) — the two sides that make "restore, then
    stack the turns on top" safe."""
    store, gw = _store(root)
    _plant_file(root, store, "persona")
    _seed_prime(store, "persona")
    # The conversation's slot survived (cache = prefix + turns, bigger than the prime):
    # nothing to do, and restoring would wipe the turns.
    gw.slot_state = [slot(id=0, n_prompt_tokens=PRIME + 900, is_processing=False)]
    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is False
    assert gw.restored == []
    # The reload wiped it (empty slot): the prefix comes back from disk, ready for the
    # next turn's prompt to extend.
    gw.slot_state = [slot(id=0, n_prompt_tokens=0, is_processing=False)]
    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is True
    assert [r[0] for r in gw.restored] == [SERVED]


async def test_a_busy_slot_is_waited_out_then_restored(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The 2026-08-24 canvas miss: the hook fired while a ~22 s vision side-call was
    0.5 s from releasing the ONLY slot, gave up silently, and the next step paid a
    204 s full re-prefill. A bounded wait catches exactly that window."""
    import jbrain.llm.kv_prefix as mod

    monkeypatch.setattr(mod, "RESTORE_BUSY_INTERVAL_S", 0.0)
    store, gw = _store(root)
    _plant_file(root, store, "persona")
    _seed_prime(store, "persona")
    gw.restore_response = {"n_restored": PRIME}
    busy = [slot(id=0, n_prompt_tokens=5200, is_processing=True)]
    freed = [slot(id=0, n_prompt_tokens=5200, is_processing=False)]
    states = iter([busy, busy, freed, freed])
    gw.slots = lambda served: _next_state(states)  # type: ignore[method-assign]
    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is True
    assert len(gw.restored) == 1


def _next_state(states):  # type: ignore[no-untyped-def]
    async def _coro():  # type: ignore[no-untyped-def]
        return next(states)

    return _coro()


async def test_a_slot_still_busy_after_the_wait_is_left_alone(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import jbrain.llm.kv_prefix as mod

    monkeypatch.setattr(mod, "RESTORE_BUSY_INTERVAL_S", 0.0)
    store, gw = _store(root)
    _plant_file(root, store, "persona")
    _seed_prime(store, "persona")
    gw.slot_state = [slot(id=0, n_prompt_tokens=5200, is_processing=True)]
    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is False
    assert gw.restored == []


async def test_a_missing_file_names_the_identity_component_that_drifted(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The instrumentation the 204 s mystery needed: a save under one tool set, a
    restore attempted under another — the log must say `tools` moved, so a hidden-set
    flip is distinguishable from a race at a glance. (structlog prints to stdout.)"""
    store, gw = _store(root)
    gw.slot_state = [slot(id=0, n_prompt_tokens=PRIME, is_processing=False)]
    assert await store.save_after_prime(SERVED, "persona", TOOLS, PRIME) is True
    capsys.readouterr()
    other_tools = [LlmTool(name="extra", description="a flapped-in tool", input_schema={})]
    assert await store.restore_if_lost(SERVED, "persona", [*TOOLS, *other_tools]) is False
    out = capsys.readouterr().out
    drift = [ln for ln in out.splitlines() if "identity_drift" in ln]
    assert drift and '"tools"' in drift[0].replace("'", '"')
    assert '"changed": ["tools"]' in drift[0].replace("'", '"') or "['tools']" in drift[0]


# ---- instrumentation --------------------------------------------------------------------
#
# The store was correct and unobservable: only its two SUCCESS paths wrote a box event, so a
# store humming along and a store that had not restored anything since boot produced the same
# output on every owner surface — no row at all. That silence is how the feature shipped inert
# twice (the read-only mount; the 2026-08-24 flag/eligibility split). These pin the parts that
# make a miss visible, and the counters that stay exact when the visible surface is throttled.


async def test_every_outcome_is_counted_including_the_ones_that_never_get_a_row(
    root: Path, events: list
) -> None:
    """A counter per outcome, moved on every occurrence. This is the difference between
    'quiet because healthy' and 'quiet because dead', which no other surface can tell
    apart — both produce no rows."""
    store, gw = _store(root, writing=True)
    gw.slot_state = [slot(id=0, n_prompt_tokens=PRIME, is_processing=False)]
    assert await store.save_after_prime(SERVED, "persona", TOOLS, PRIME) is True
    # A miss: nothing prime-sized is cached and no file exists for THIS identity.
    gw.slot_state = [slot(id=0, n_prompt_tokens=12, is_processing=False)]
    other = [LlmTool(name="extra", description="flapped in", input_schema={})]
    assert await store.restore_if_lost(SERVED, "persona", [*TOOLS, *other]) is False

    snap = await store.snapshot()
    assert snap["counters"] == {"identity_drift": 1, "saved": 1}


async def test_a_miss_counts_every_time_and_writes_no_vitals_row(
    root: Path, events: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A miss is counted and ringed for the debug read, never put on the owner's vitals: most
    are the keeper skipping a slot in use, which read as a red "missed" every five minutes
    while nothing was wrong (owner, 2026-10-08)."""
    monkeypatch.setattr(kv_prefix, "RESTORE_BUSY_INTERVAL_S", 0.0)
    store, gw = _store(root)
    gw.slot_state = []  # no slots at all -> nothing to identify the prime in
    gw.save_response = LocalGatewayError("upstream 500")
    _plant_file(root, store, "persona")

    for _ in range(3):
        assert await store.restore_if_lost(SERVED, "persona", TOOLS) is False

    assert events == [], "a miss writes no vitals row"
    snap = await store.snapshot()
    assert _d(snap["counters"])["restore_skipped_busy"] == 3, "the counter is the complete record"


async def test_a_miss_names_itself_in_the_debug_read(root: Path, events: list) -> None:
    """The debug read has to say WHICH miss: `restore_rejected` (the file was bad and is gone)
    and `identity_drift` (the file is fine, the turn wants a different one) have completely
    different remedies."""
    store, gw = _store(root)
    _seed_prime(store, "persona")
    path = _plant_file(root, store, "persona")
    gw.slot_state = [slot(id=0, n_prompt_tokens=12, is_processing=False)]
    gw.restore_response = {"n_restored": 11}  # a stub: below the floor

    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is False
    assert not path.exists(), "a proven-bad file is still deleted"
    assert events == []
    recent = _d(await store.snapshot())["recent"]
    last = recent[-1]
    assert last["outcome"] == "restore_rejected" and last["n_restored"] == 11


async def test_the_snapshot_says_whether_the_file_a_turn_wants_is_on_disk(root: Path) -> None:
    """The question the debug read exists to answer. Resolving the identity here is the
    point: a `cold_no_file` beside a store full of files is an identity drift, and the
    per-component digests say which input moved — the 2026-08-24 mystery, answerable."""
    store, gw = _store(root, writing=True)
    gw.slot_state = [slot(id=0, n_prompt_tokens=PRIME, is_processing=False)]
    assert await store.save_after_prime(SERVED, "persona", TOOLS, PRIME) is True

    hit = await store.snapshot([(SERVED, "persona", TOOLS, None)])
    row = _d(_d(hit["models"])[0])
    assert row["state"] == "file_present"
    assert row["eligible"] is True
    assert row["prime_tokens"] == PRIME
    assert row["file_bytes"] == 64

    # The same store, asked about the identity a DIFFERENT tool set would send.
    other = [LlmTool(name="extra", description="flapped in", input_schema={})]
    miss = await store.snapshot([(SERVED, "persona", [*TOOLS, *other], None)])
    row = _d(_d(miss["models"])[0])
    assert row["state"] == "cold_no_file"
    assert _d(row["identity"])["tools"] != _d(row["last_known_identity"])["tools"]
    assert _d(row["identity"])["system"] == _d(row["last_known_identity"])["system"]


async def test_the_snapshot_prices_the_store_the_way_the_prune_does(root: Path) -> None:
    """One number for the budget and the owner. A sidecar is billed to its slot file and
    never counted alone — exactly `_prune_to_budget`'s rule — or a prune that fires would
    read as unexplained against a total that disagrees with it."""
    store, _gw = _store(root)
    path = _plant_file(root, store, "persona")
    os.write(os.open(str(path) + ".ckpt", os.O_CREAT | os.O_WRONLY), b"\0" * 8)

    snap = await store.snapshot()
    usage = _d(snap["store"])
    assert usage["files"] == 1, "the sidecar is not a file of its own"
    assert usage["bytes"] == 64 + 8, "it is billed to the slot file it rides with"
    assert usage["over_budget"] is False
    assert _d(_d(usage["by_file"])[0])["sidecar"] is True


async def test_an_ineligible_model_says_why_it_will_never_use_the_disk_layer(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """'This model can never restore' and 'the owner's patch setting is off' are the same
    silence from outside and have opposite remedies — one is a fact, the other is a toggle."""
    import jbrain.llm.kv_prefix as mod

    base = local_catalog.get_by_served(SERVED)
    assert base is not None
    mtp_hybrid = replace(
        base,
        recurrent=True,
        kv_slot_restorable=False,
        extra_server_args=(*base.extra_server_args, "--spec-type", "draft-mtp"),
    )
    monkeypatch.setattr(mod.local_catalog, "get_by_served", lambda m: mtp_hybrid)
    store, _gw = _store(root)  # patch_active defaults off
    snap = await store.snapshot([(SERVED, "persona", TOOLS, None)])
    row = _d(_d(snap["models"])[0])
    assert row["eligible"] is False
    assert "patch setting is off" in row["reason"]


async def test_the_outcome_ring_is_bounded(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A store that has been up for weeks must not accumulate its own history in RAM."""
    monkeypatch.setattr(kv_prefix, "RESTORE_BUSY_INTERVAL_S", 0.0)
    store, gw = _store(root)
    gw.slot_state = []
    _plant_file(root, store, "persona")
    for _ in range(kv_prefix.OUTCOME_HISTORY + 5):
        await store.restore_if_lost(SERVED, "persona", TOOLS)
    snap = await store.snapshot()
    assert len(_d(snap)["recent"]) == kv_prefix.OUTCOME_HISTORY
    assert _d(snap["counters"])["restore_skipped_busy"] == kv_prefix.OUTCOME_HISTORY + 5


# ---- eviction invalidates the restored-unused memo ---------------------------------------


async def test_an_eviction_clears_the_restored_but_unused_memo(root: Path) -> None:
    """The memo is a belief about a slot, and an eviction makes it false. It is set by a
    restore and cleared only by a turn that USES that restore or by a fresh prime, so a model
    evicted in between kept it set forever — and `restore_if_lost` returns False at its FIRST
    line, before reading `/slots` at all. The next jerv turn then paid the full prefill with a
    valid file sitting on disk unread. Residency already reported the eviction; only the
    WarmKeeper was listening."""
    store, gw = _store(root)
    _seed_prime(store, "persona")
    _plant_file(root, store, "persona")
    gw.slot_state = [slot(id=0, n_prompt_tokens=12, is_processing=False)]

    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is True
    assert len(gw.restored) == 1
    # Restored but not yet used: the slot reports no size, so the memo stands in for it and a
    # second call correctly declines.
    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is False
    assert len(gw.restored) == 1

    # The slot is now gone. Residency says so.
    store.note_prefix_lost(SERVED)

    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is True
    assert len(gw.restored) == 2, "the file must be restored again, not assumed still resident"


async def test_a_restore_that_fails_at_the_transport_removes_the_file(root: Path) -> None:
    """The asymmetry this closes. A restore REJECTED on its token count already deleted the
    file, with the reason written out: leaving it means every future save is short-circuited
    by its existence and every future restore repeats the failure. A restore that failed at
    the transport — a timeout mid-2 GiB read, a 500 — left exactly the same poisoned file and
    did not delete it, so nothing ever repaired that fingerprint."""
    store, gw = _store(root)
    _seed_prime(store, "persona")
    _plant_file(root, store, "persona")
    gw.slot_state = [slot(id=0, n_prompt_tokens=12, is_processing=False)]
    gw.restore_response = LocalGatewayError("upstream 500")

    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is False
    # The slot file AND its checkpoint sidecar: a sidecar for state that no longer exists is
    # unusable, and `_slot_files` lists the whole directory, so an orphan would show here.
    assert _slot_files(root) == [], "a file that cannot be restored must not block saves"


# ---- the owner can act on the store without a terminal -----------------------------------


async def test_clear_takes_the_files_and_the_state_that_described_them(root: Path) -> None:
    """`rm -rf .kvslots` with no shell (CLAUDE.md #10). The in-memory half matters as much as
    the files: a `_prime_tokens` entry for a file that no longer exists would have the next
    restore verify against a count nothing can match, deleting a good file it then wrote."""
    store, _gw = _store(root)
    path = _plant_file(root, store, "persona")
    os.write(os.open(str(path) + ".ckpt", os.O_CREAT | os.O_WRONLY), b"\0" * 8)
    _seed_prime(store, "persona")
    store._restored_unused[(SERVED, -1)] = (
        _fingerprint_of(store, "persona"),
        0.0,
    )

    out = await store.clear()

    assert out["files"] == 1
    assert out["bytes"] == 64 + 8, "the sidecar's bytes are freed and counted"
    assert _slot_files(root) == [], "the pair goes together"
    assert store._prime_tokens == {}
    assert store._restored_unused == {}


async def test_clear_can_take_one_model_and_leave_the_others(root: Path) -> None:
    """A full wipe costs a re-prefill on every identity. Scoping to one model is what makes
    this usable on a box where only one entry has gone bad."""
    other = root / llama_swap_config.KVSLOT_DIR / "other-model"
    other.mkdir(parents=True)
    keep = other / ("aa" * 16 + ".kvslot")
    keep.write_bytes(b"\0" * 64)
    store, _gw = _store(root)
    _plant_file(root, store, "persona")

    out = await store.clear(SERVED)

    assert out["files"] == 1
    assert _slot_files(root) == [], "the named model's files go"
    assert keep.exists(), "another model's do not"


async def test_an_eviction_says_so(root: Path) -> None:
    """Evictions were the one thing this store did that left NO trace — not even an info
    line. A config the operator flips back to next month will have been pruned silently, and
    its re-prefill then reads as a new fault rather than as the budget doing its job."""
    other = root / llama_swap_config.KVSLOT_DIR / "other-model"
    other.mkdir(parents=True)
    doomed = other / ("aa" * 16 + ".kvslot")
    doomed.write_bytes(b"\0" * 64)
    os.utime(doomed, (1_000, 1_000))
    store, gw = _store(root, writing=True, budget=100)  # 64 + the fresh save > this
    gw.slot_state = [slot(id=1, n_prompt_tokens=PRIME, is_processing=False)]

    assert await store.save_after_prime(SERVED, "persona", TOOLS, PRIME) is True

    assert not doomed.exists()
    snap = await store.snapshot()
    assert _d(snap["counters"])["evicted"] == 1
    evicted = [e for e in _d(snap["recent"]) if e["outcome"] == "evicted"]
    assert evicted and evicted[0]["bytes"] == 64


# ---- P3: identity, lanes and the slots gate ----------------------------------------------


async def test_a_background_turn_cannot_retire_a_restore_it_never_used(root: Path) -> None:
    """`agent.turn` is not an interactive lane. The daily briefing, deep research and every
    spawned sub-agent run under that same task name with their own system prompt and tools,
    and the router's post-turn hook fires for all of them. Clearing the memo on one retired a
    restore the OWNER's turn had not consumed — and `restore_if_lost` returns False on that
    belief before it reads /slots at all, so the next real turn paid a full prefill."""
    store, gw = _store(root)
    _plant_file(root, store, "persona")
    _seed_prime(store, "persona")
    gw.slot_state = [fresh_slot(id=0, is_processing=False)]
    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is True

    # The 06:00 briefing completes on the same model under the same task name.
    store.note_agent_turn(SERVED, 9_000, fingerprint=_fingerprint_of(store, "a briefing"))

    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is False, (
        "jerv's restore is still unused — a stranger's turn must not retire it"
    )
    assert len(gw.restored) == 1, "and nothing should have been re-streamed"

    # The owner's own turn does retire it.
    store.note_agent_turn(SERVED, 31_000, fingerprint=_fingerprint_of(store, "persona"))
    gw.slot_state = [slot(id=0, n_prompt_tokens=512, is_processing=False)]
    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is True


async def test_an_abandoned_stream_still_retires_the_restore_it_consumed(root: Path) -> None:
    """A stream the owner STOPS never produces a final turn, so every post-turn statement in
    the router is skipped — but the prompt was sent and the slot was grown. Left set, the memo
    makes every later restore decline for the life of the process."""
    store, gw = _store(root)
    _plant_file(root, store, "persona")
    _seed_prime(store, "persona")
    gw.slot_state = [fresh_slot(id=0, is_processing=False)]
    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is True

    store.note_prefix_used(SERVED, _fingerprint_of(store, "persona"))

    gw.slot_state = [slot(id=0, n_prompt_tokens=512, is_processing=False)]
    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is True


async def test_an_empty_idle_slot_is_restorable_whatever_another_slot_holds(root: Path) -> None:
    """The gate is about never overwriting cached history — so it has nothing to say about an
    EMPTY slot. As `any()` across ALL slots it was a single-slot argument applied to a
    multi-slot server: on `-np 2` a long background conversation in the other slot blocked
    every restore for as long as that cache lived, while the store touched the file so the box
    read as healthy."""
    store, gw = _store(root)
    _plant_file(root, store, "persona")
    _seed_prime(store, "persona")
    gw.slot_state = [
        slot(id=0, n_prompt_tokens=0, is_processing=False),  # free, and safe to fill
        slot(id=1, n_prompt_tokens=33_000, is_processing=False),  # a foreign conversation
    ]

    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is True
    assert [r[1] for r in gw.restored] == [0], "into the empty slot, never over the other one"


async def test_a_full_box_still_refuses_to_overwrite_a_conversation(root: Path) -> None:
    """The half that must not regress: with nothing free, a prefix-sized cache is still
    untouchable, whatever it holds. Restoring over a conversation to re-plant a prefix that
    conversation already extends is the one harm this store must never cause."""
    store, gw = _store(root)
    _plant_file(root, store, "persona")
    _seed_prime(store, "persona")
    gw.slot_state = [
        slot(id=0, n_prompt_tokens=33_000, is_processing=False),
        slot(id=1, n_prompt_tokens=29_000, is_processing=False),
    ]

    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is False
    assert gw.restored == []


async def test_reinstalling_a_model_does_not_orphan_every_later_models_cache(root: Path) -> None:
    """`--port` is the model's INDEX in the installed set, so installing or removing ANY model
    renumbers every entry after it. Hashed into the fingerprint, a routine PWA install
    orphaned every later model's ~1.1 GB file and charged a full prefill to rebuild a
    byte-identical cache. The port changes nothing about what the server computes."""
    store, _gw = _store(root)
    (root / "llama-swap.yaml").write_text(
        f"models:\n  {SERVED}:\n    cmd: llama-server --port 9100 -c 131072"
        f" --slot-save-path /models/{llama_swap_config.KVSLOT_DIR}/{MODEL_ID}\n"
    )
    before = store.identity_of(SERVED, "persona", TOOLS, None)

    # The owner installs a model ahead of this one; every later port shifts by one.
    (root / "llama-swap.yaml").write_text(
        f"models:\n  {SERVED}:\n    cmd: llama-server --port 9101 -c 131072"
        f" --slot-save-path /models/{llama_swap_config.KVSLOT_DIR}/{MODEL_ID}\n"
    )
    assert store.identity_of(SERVED, "persona", TOOLS, None) == before

    # A real serving change still moves it.
    (root / "llama-swap.yaml").write_text(
        f"models:\n  {SERVED}:\n    cmd: llama-server --port 9101 -c 65536"
        f" --slot-save-path /models/{llama_swap_config.KVSLOT_DIR}/{MODEL_ID}\n"
    )
    assert store.identity_of(SERVED, "persona", TOOLS, None) != before


async def test_a_slot_that_frees_into_a_conversation_is_left_alone(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The raciest form of the rule this store must never break, and the one branch nothing
    covered. The busy-wait exists because a side-call 0.5 s from releasing the only slot once
    cost a 204 s re-prefill — but the request that FREES the slot can leave a conversation in
    it, and restoring over that would wipe the cached history to re-plant a prefix the
    conversation already extends. The two sibling tests cover freed-into-empty and
    still-busy; this is the third outcome."""
    monkeypatch.setattr(kv_prefix, "RESTORE_BUSY_INTERVAL_S", 0.0)
    store, gw = _store(root)
    _plant_file(root, store, "persona")
    _seed_prime(store, "persona")

    # Busy at first; then it frees — holding a conversation grown past the prefix.
    states = [
        [slot(id=0, n_prompt_tokens=4_000, is_processing=True)],
        [slot(id=0, n_prompt_tokens=PRIME + 9_000, is_processing=False)],
    ]

    async def freeing_slots(_served: str) -> list[dict[str, object]]:
        return states.pop(0) if len(states) > 1 else states[0]

    gw.slots = freeing_slots  # type: ignore[method-assign]

    assert await store.restore_if_lost(SERVED, "persona", TOOLS) is False
    assert gw.restored == [], "a freed slot holding a conversation is not a landing site"


# ---- the owner's Context sheet ------------------------------------------------------------


async def test_last_disk_events_keeps_each_roles_latest_save_or_restore(root: Path) -> None:
    # The sheet tags a slot with its last trip to or from disk; a skip or a miss is no trip.
    store, _gw = _store(root)
    await store._note("saved", SERVED, role=SlotRole.SCHEDULED, tokens=411_000)
    await store._note("conversation_restored", SERVED, role=SlotRole.INTERACTIVE, tokens=152_000)
    await store._note("restore_skipped_busy", SERVED, role=SlotRole.RESEARCH)
    await store._note("saved", "another-model", role=SlotRole.RESEARCH, tokens=1)
    # The keeper skipping a busy slot afterwards must not erase the save it already made.
    await store._note("restore_skipped_busy", SERVED, role=SlotRole.SCHEDULED)
    got = store.last_disk_events(SERVED)
    assert set(got) == {SlotRole.SCHEDULED, SlotRole.INTERACTIVE}
    assert got[SlotRole.SCHEDULED]["kind"] == "saved"
    assert got[SlotRole.SCHEDULED]["tokens"] == 411_000
    assert got[SlotRole.INTERACTIVE]["kind"] == "restored"
    assert isinstance(got[SlotRole.INTERACTIVE]["at"], float)


async def test_disk_listing_names_each_file_by_its_chat_key_or_its_role(root: Path) -> None:
    store, _gw = _store(root)
    prefix = _plant_file(root, store, "persona")
    store._fingerprint_role[prefix.name.removesuffix(".kvslot")] = SlotRole.SCHEDULED
    store._prime_tokens[prefix.name.removesuffix(".kvslot")] = 31_000
    conv = _id_dir(root) / kv_conversation.file_name("base", "sess-1")
    conv.write_bytes(b"\0" * 128)
    meta = kv_conversation.ConversationMeta(
        base="base", key=kv_conversation.key_hash("sess-1"), n_tokens=152_000, saved_at=1000.0
    )
    with open(str(conv) + kv_conversation.META_EXT, "w", encoding="utf-8") as fh:  # noqa: ASYNC230
        fh.write(meta.to_json())

    with open(str(prefix) + ".about", "w", encoding="utf-8") as fh:  # noqa: ASYNC230
        fh.write(json.dumps({"slot": 2, "tools": 9, "system_head": "You run plans."}))

    listing = await store.disk_listing()
    files = {f["kind"]: f for f in listing["files"]}  # type: ignore[union-attr]
    assert files["prefix"]["role"] == "scheduled"
    assert files["prefix"]["slot"] == 2 and files["prefix"]["tools"] == 9
    assert files["prefix"]["system_head"] == "You run plans."
    assert files["prefix"]["retired"] is False
    assert listing["conversations_enabled"] is False, "the store default: conversations off"
    assert sum(listing["by_engine"].values()) == listing["total_bytes"]  # type: ignore[union-attr]
    assert files["prefix"]["tokens"] == 31_000
    assert files["conversation"]["key"] == kv_conversation.key_hash("sess-1")
    assert files["conversation"]["tokens"] == 152_000
    assert files["conversation"]["saved_at"] == 1000.0
    assert "path" not in files["conversation"], "the listing never carries a filesystem path"
    assert listing["budget_bytes"] == kv_prefix.MAX_STORE_BYTES
    assert listing["total_bytes"] == 64 + 128 + len(meta.to_json()) + len(
        json.dumps({"slot": 2, "tools": 9, "system_head": "You run plans."})
    )


async def test_a_saved_prefix_says_what_it_holds_and_an_older_file_learns_it_on_reuse(
    root: Path,
) -> None:
    # The fingerprint is a one-way hash: without the description every prefix on the owner's
    # Disk cache tab read "Prompt prefix" after a restart.
    store, gw = _store(root, writing=True)
    gw.slot_state = [slot(id=1, n_prompt_tokens=PRIME, is_processing=False)]
    assert await store.save_after_prime(SERVED, "You are jerv. " * 100, TOOLS, PRIME) is True
    [about_file] = [p for p in _id_dir(root).iterdir() if p.name.endswith(".about")]
    about = json.loads(about_file.read_text())
    assert about["model"] == SERVED and about["tools"] == 1
    assert about["system_head"].startswith("You are jerv.")
    assert len(about["system_head"]) == kv_prefix.ABOUT_SYSTEM_CHARS
    assert about["system_chars"] == len("You are jerv. " * 100)

    # A file saved before descriptions existed: the next prime of its prefix backfills one.
    about_file.unlink()
    assert await store.save_after_prime(SERVED, "You are jerv. " * 100, TOOLS, PRIME) is True
    assert about_file.exists()


async def test_a_retired_models_files_go_whatever_the_budget(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Nothing can load a retired model, so its files never restore; as the standard engine's
    # they sat under an allowance nothing would push past (a 61.6 GB cache on a 40 GB budget).
    monkeypatch.setattr(local_catalog, "retired_ids", lambda: ("gone-model",))
    store, _gw = _store(root)
    dead = root / llama_swap_config.KVSLOT_DIR / "gone-model"
    dead.mkdir()
    (dead / "abc.kvslot").write_bytes(b"\0" * 64)
    (dead / "abc.kvslot.ckpt").write_bytes(b"\0" * 8)
    (dead / "abc.kvslot.about").write_text("{}")
    live = _plant_file(root, store, "persona")
    gone = store._prune_to_budget(keep_path="")
    assert [os.path.basename(p) for p, _ in gone] == ["abc.kvslot"]
    assert list(dead.iterdir()) == [], "the slot file goes with its sidecar and description"
    assert live.exists(), "a live model's file is under budget and stays"


async def test_an_already_saved_prefix_still_prunes(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A box whose prefixes are all on disk writes nothing, and prunes ran only after a write.
    monkeypatch.setattr(local_catalog, "retired_ids", lambda: ("gone-model",))
    store, gw = _store(root, writing=True)
    gw.slot_state = [slot(id=1, n_prompt_tokens=PRIME, is_processing=False)]
    assert await store.save_after_prime(SERVED, "persona", TOOLS, PRIME) is True
    dead = root / llama_swap_config.KVSLOT_DIR / "gone-model"
    dead.mkdir()
    (dead / "abc.kvslot").write_bytes(b"\0" * 64)
    saves = len(gw.saved)
    assert await store.save_after_prime(SERVED, "persona", TOOLS, PRIME) is True
    assert len(gw.saved) == saves, "the file was there: no second write"
    assert not (dead / "abc.kvslot").exists()


def test_a_retired_id_back_in_the_catalog_keeps_its_files(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Only a model nothing can load loses its files; one put back in the catalog is live.
    monkeypatch.setattr(local_catalog, "retired_ids", lambda: (MODEL_ID,))
    store, _gw = _store(root)
    live = _plant_file(root, store, "persona")
    assert store._prune_to_budget(keep_path="") == []
    assert live.exists()


def test_the_prune_sweeps_orphaned_descriptions_and_torn_writes(root: Path) -> None:
    store, _gw = _store(root)
    folder = _id_dir(root)
    (folder / "abc.kvslot.about").write_text("{}")  # its slot file is gone
    (folder / "def.kvslot.about.123.tmp").write_text("{")  # a write a crash cut short
    kept = _plant_file(root, store, "persona")
    Path(str(kept) + ".about").write_text("{}")
    store._prune_to_budget(keep_path="")
    assert sorted(p.name for p in folder.iterdir()) == sorted([kept.name, kept.name + ".about"])


def test_a_description_of_a_file_that_is_gone_is_never_written(tmp_path: Path) -> None:
    _kv_prefix_mod._write_about(str(tmp_path / "gone.kvslot"), {"role": "x"}, False)
    assert list(tmp_path.iterdir()) == []


async def test_an_already_saved_prefix_does_not_wait_behind_a_save(root: Path) -> None:
    # A held save lock is a multi-GiB write in progress: the keeper's re-prime must not stall.
    store, gw = _store(root, writing=True)
    gw.slot_state = [slot(id=1, n_prompt_tokens=PRIME, is_processing=False)]
    assert await store.save_after_prime(SERVED, "persona", TOOLS, PRIME) is True
    async with store._save_lock:
        assert await store.save_after_prime(SERVED, "persona", TOOLS, PRIME) is True


# ---- prefixes turns keep reading from cold ---------------------------------------------------


def test_a_prefix_read_cold_twice_becomes_a_candidate_and_a_warm_read_does_not_count(
    tmp_path: Path,
) -> None:
    store, _gw = _store(tmp_path)
    big = kv_prefix.MIN_PREFIX_TOKENS + 10

    def seen(fp: str | None, system: str, *, tokens: int = big, cached: int = 0) -> None:
        store.note_prefix_seen(
            SERVED,
            fp,
            system,
            TOOLS,
            "high",
            role=SlotRole.RESEARCH,
            input_tokens=tokens,
            cached_tokens=cached,
        )

    seen("fp-a", "A")
    seen("fp-a", "A", cached=big)  # a follow-up off its own slot's cache
    seen("fp-small", "S", tokens=100)  # too small for any file
    seen("fp-small", "S", tokens=100)
    seen(None, "N")  # no disk layer for this model
    seen(None, "N")
    assert store.reused_prefixes(SERVED) == []
    seen("fp-a", "A")
    [found] = store.reused_prefixes(SERVED)
    assert (found.system, found.tools, found.reasoning_effort) == ("A", tuple(TOOLS), "high")
    assert found.role is SlotRole.RESEARCH and found.cold_starts == 2
    assert store.reused_prefixes("another-model") == []
    store.forget_prefix(SERVED, "fp-a")
    assert store.reused_prefixes(SERVED) == []


def _cold(store: KvPrefixStore, fp: str, role: SlotRole | None = SlotRole.SCHEDULED) -> None:
    store.note_prefix_seen(
        SERVED,
        fp,
        f"S-{fp}",
        TOOLS,
        None,
        role=role,
        input_tokens=kv_prefix.MIN_PREFIX_TOKENS,
        cached_tokens=0,
    )


def test_reused_prefixes_drops_unready_ones_first_and_orders_by_cold_reads(
    tmp_path: Path,
) -> None:
    store, _gw = _store(tmp_path)
    _cold(store, "ready")
    _cold(store, "ready")
    for i in range(kv_prefix.REUSE_CANDIDATES_MAX + 3):
        _cold(store, f"once{i}")
    _cold(store, "thrice")
    _cold(store, "thrice")
    _cold(store, "thrice")
    found = store.reused_prefixes(SERVED)
    assert [c.fingerprint for c in found] == ["thrice", "ready"], "the oldest ready one stays"
    assert found[0].role is SlotRole.SCHEDULED


def test_chat_and_workshop_prefixes_are_never_learned(tmp_path: Path) -> None:
    # A chat's personas are the persona list's, a per-chat prompt the conversation layer's;
    # a note conversation's prompt carries the owner's standing instructions.
    store, _gw = _store(tmp_path)
    for role in (None, SlotRole.INTERACTIVE, SlotRole.WORKSHOP, SlotRole.GROWBOT):
        _cold(store, f"fp-{role}", role)
        _cold(store, f"fp-{role}", role)
    assert store.reused_prefixes(SERVED) == []
    assert {SlotRole.RESEARCH, SlotRole.SCHEDULED, SlotRole.BROWSE} == kv_prefix.LEARNED_ROLES


def test_a_prefix_primed_under_the_floor_is_never_learned_again(tmp_path: Path) -> None:
    store, _gw = _store(tmp_path)
    _cold(store, "short")
    _cold(store, "short")
    store.forget_prefix(SERVED, "short", too_small=True)
    _cold(store, "short")
    _cold(store, "short")
    assert store.reused_prefixes(SERVED) == []
    store.forget_prefix(SERVED, "fine")
    _cold(store, "fine")
    _cold(store, "fine")
    assert [c.fingerprint for c in store.reused_prefixes(SERVED)] == ["fine"]
