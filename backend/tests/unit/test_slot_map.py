"""The warm slot pool's placement rules (jbrain.llm.slot_map, docs/plans/WARM_SLOT_POOL_PLAN.md):
which slot a call lands in, when a role is due a re-warm and where it goes, which slots the
idle timeout and the pool guard free and in what order, and when content may be replaced.
Pure: no gateway, no clock but the one passed in."""

from __future__ import annotations

import dataclasses

import pytest

from jbrain.llm.slot_map import BROKERED_CLAIM_TTL_S, SlotMap, SlotState, SlotView
from jbrain.llm.slot_roles import FLASH_NEXT_POOL, SlotRole

JERV, S, R = SlotRole.INTERACTIVE, SlotRole.SCHEDULED, SlotRole.RESEARCH
# A small pool keeps every slot in view: ten roles need ten slots at least.
POOL = dataclasses.replace(FLASH_NEXT_POOL, n_slots=12)


def _map(*, empty: bool = True) -> SlotMap:
    """A map whose slots a read has shown empty (`empty`), or a fresh one after a restart."""
    slots = SlotMap(POOL)
    if empty:
        for i in range(POOL.n_slots):
            slots.note_read_empty(i, 0.0)
    return slots


def _warm(slots: SlotMap, slot: int, role: SlotRole, fp: str = "fp") -> None:
    slots.note_prefix(slot, role, fp, 0.0)


def _done(slots: SlotMap, slot: int, now: float) -> None:
    slots.release(slot, now)


# ---- placement, rules 1-5 --------------------------------------------------------------------


def test_rule_1_a_keyed_call_returns_to_the_slot_holding_its_conversation() -> None:
    slots = _map()
    first = slots.place(JERV, "chat-1", 1.0)
    assert first is not None
    slots.note_turn(first.slot, "chat-1", "fp", 1.0)
    _done(slots, first.slot, 2.0)
    again = slots.place(JERV, "chat-1", 3.0)
    assert again is not None and again.slot == first.slot and again.came_from == "held"


def test_rule_2_a_keyed_call_claims_its_roles_warm_slot_and_the_role_is_due_a_rewarm() -> None:
    slots = _map()
    _warm(slots, 5, JERV, "jerv")
    placed = slots.place(JERV, "chat-1", 1.0)
    assert placed is not None and (placed.slot, placed.came_from) == (5, "warm")
    assert placed.rewarm
    entry = slots.entries[5]
    assert entry.state is SlotState.CONVERSATION and entry.key == "chat-1"
    # Until its first turn the conversation still holds the warm prefix it was claimed with.
    assert entry.fresh and entry.fingerprint == "jerv"
    assert slots.warm_slot(JERV) is None and slots.rewarm_due(JERV)


def test_rule_2_a_keyless_call_runs_in_the_warm_slot_and_leaves_it_warm() -> None:
    slots = _map()
    _warm(slots, 5, S, "jerv")
    placed = slots.place(S, None, 1.0)
    assert placed is not None and (placed.slot, placed.rewarm) == (5, False)
    slots.note_turn(5, None, "briefing", 1.0)
    assert slots.entries[5].state is SlotState.WARM and slots.entries[5].fingerprint == "briefing"


def test_rule_2_skips_a_warm_slot_another_call_holds() -> None:
    slots = _map()
    _warm(slots, 5, S)
    assert slots.place(S, None, 1.0) is not None
    second = slots.place(S, None, 1.0)
    assert second is not None and second.slot != 5 and second.came_from == "free"


def test_rule_3_a_free_slot_known_empty_first() -> None:
    slots = _map(empty=False)
    slots.note_read_empty(7, 0.0)
    placed = slots.place(R, "run-1", 1.0)
    assert placed is not None and (placed.slot, placed.came_from) == (7, "free")
    assert not slots.entries[7].prior_stale, "an empty slot holds nothing to overwrite"


def test_rule_3_content_nobody_knows_goes_last_and_is_stale() -> None:
    slots = _map(empty=False)
    placed = slots.place(R, "run-1", 1.0)
    assert placed is not None and placed.came_from == "free"
    assert slots.entries[placed.slot].prior_stale


def test_a_keyless_call_of_a_role_with_no_warm_slot_leaves_its_prompt_warm() -> None:
    slots = _map()
    placed = slots.place(R, None, 1.0)
    assert placed is not None
    assert slots.entries[placed.slot].state is SlotState.WARM
    assert slots.warm_slot(R) == placed.slot
    # A second concurrent one: the role already has a warm slot, so this one is just free.
    other = slots.place(R, None, 1.0)
    assert other is not None and slots.entries[other.slot].state is SlotState.FREE


def test_rule_4_the_oldest_idle_conversation_is_reclaimed() -> None:
    slots = _map()
    for n in range(POOL.n_slots):
        placed = slots.place(R, f"run-{n}", float(n))
        assert placed is not None
        _done(slots, placed.slot, float(n))
    oldest = next(i for i, e in enumerate(slots.entries) if e.key == "run-0")
    placed = slots.place(JERV, "chat-new", 100.0)
    assert placed is not None and placed.slot == oldest
    assert placed.came_from == "reclaimed" and placed.reclaimed_key == "run-0"
    assert slots.entries[oldest].prior_stale


def test_rule_4_never_reclaims_a_warm_slot() -> None:
    slots = _map()
    roles = list(SlotRole)
    for i, role in enumerate(roles):
        _warm(slots, i, role, f"fp{i}")
    for i in range(len(roles), POOL.n_slots):
        slots.claim_exact(i, 1.0)
    # jerv's own warm slot is busy with a keyless call; every other warm slot is idle.
    assert slots.place(JERV, None, 1.0) is not None
    assert slots.place(JERV, "chat-1", 1.0) is None
    assert all(slots.entries[i].state is SlotState.WARM for i in range(len(roles)))


def test_rule_5_every_slot_busy_places_nothing() -> None:
    slots = _map()
    for n in range(POOL.n_slots):
        assert slots.place(R, f"run-{n}", 1.0) is not None
    assert slots.place(JERV, "chat", 1.0) is None


def test_a_worker_claim_nothing_released_lapses_after_its_ttl() -> None:
    slots = _map()
    for n in range(POOL.n_slots):
        assert slots.place(R, f"run-{n}", 1.0, ttl_s=BROKERED_CLAIM_TTL_S) is not None
    assert slots.place(JERV, "chat", 1.0 + BROKERED_CLAIM_TTL_S - 1) is None
    assert slots.place(JERV, "chat", 1.0 + BROKERED_CLAIM_TTL_S + 1) is not None


def test_an_api_claim_never_lapses_it_is_released_in_a_finally() -> None:
    slots = _map()
    for n in range(POOL.n_slots):
        assert slots.place(R, f"run-{n}", 1.0) is not None
    assert slots.place(JERV, "chat", 1.0 + 10 * BROKERED_CLAIM_TTL_S) is None


def test_a_renewed_worker_claim_outlives_its_ttl_while_the_call_runs() -> None:
    slots = _map()
    placed = slots.place(R, "run-1", 0.0, ttl_s=BROKERED_CLAIM_TTL_S)
    assert placed is not None
    step = BROKERED_CLAIM_TTL_S / 2
    for n in range(1, 10):
        assert slots.renew([placed.claim, "not-ours"], BROKERED_CLAIM_TTL_S, n * step) == 1
    assert slots.entries[placed.slot].claimed(10 * step)
    # A long generation keeps its slot: a second call for another key goes elsewhere.
    other = slots.place(R, "run-2", 10 * step)
    assert other is not None and other.slot != placed.slot
    # A lapsed claim cannot be renewed back to life.
    assert slots.renew([placed.claim], BROKERED_CLAIM_TTL_S, 100 * step) == 0


def test_a_release_ends_only_the_claim_it_names() -> None:
    slots = _map()
    first = slots.place(JERV, "chat-1", 1.0, ttl_s=BROKERED_CLAIM_TTL_S)
    assert first is not None
    second = slots.place(JERV, "chat-1", 1.0)  # an api call in the same conversation
    assert second is not None and second.slot == first.slot
    assert first.claim and second.claim and first.claim != second.claim
    # A late release from before an api restart, or a repeated one: ignored.
    assert not slots.release(first.slot, 2.0, "from-before-the-restart")
    assert slots.release(first.slot, 2.0, first.claim)
    assert not slots.release(first.slot, 2.0, first.claim), "a repeat changes nothing"
    assert slots.entries[first.slot].claimed(2.0), "the api call's claim is untouched"
    assert slots.holds_claim(second.claim, 2.0) and not slots.holds_claim(first.claim, 2.0)
    # The api's own release names no claim: it ends one of its own, never a worker's.
    third = slots.place(JERV, "chat-1", 3.0, ttl_s=BROKERED_CLAIM_TTL_S)
    assert third is not None and third.slot == first.slot
    assert slots.release(first.slot, 4.0)
    assert not slots.release(first.slot, 4.0), "no api claim is left to end"
    assert slots.holds_claim(third.claim, 4.0)


def test_placement_skips_a_slot_a_fresh_read_shows_processing() -> None:
    slots = _map()
    _warm(slots, 2, R)
    placed = slots.place(R, None, 1.0, busy={2})
    assert placed is not None and placed.slot != 2, "a lapsed claim's call still runs there"
    free = slots.place(SlotRole.BROWSE, None, 1.0, busy={0, 1, 3})
    assert free is not None and free.slot not in {0, 1, 2, 3}
    held = slots.place(R, "run-1", 1.0)
    assert held is not None
    _done(slots, held.slot, 1.0)
    again = slots.place(R, "run-1", 2.0, busy={held.slot})
    assert again is not None and again.slot == held.slot, "a conversation keeps its slot"


def test_a_returning_key_is_handed_its_tended_slot_and_the_tender_sees_it() -> None:
    slots = _map()
    placed = slots.place(JERV, "chat-1", 1.0)
    assert placed is not None
    _done(slots, placed.slot, 2.0)
    entry = slots.entries[placed.slot]
    key, used = entry.key, entry.last_used
    slots.begin_tending(placed.slot)
    assert slots.untouched(placed.slot, key, used, 3.0)
    again = slots.place(JERV, "chat-1", 4.0)
    assert again is not None and again.slot == placed.slot
    assert not slots.untouched(placed.slot, key, used, 5.0), "claimed: the tender backs off"
    _done(slots, placed.slot, 6.0)
    assert not slots.untouched(placed.slot, key, used, 7.0), "used since: still backs off"


def test_tending_slots_are_never_placed_into() -> None:
    slots = _map()
    for i in range(POOL.n_slots):
        slots.begin_tending(i, JERV)
    assert slots.place(R, None, 1.0) is None
    slots.end_tending(3)
    placed = slots.place(R, None, 1.0)
    assert placed is not None and placed.slot == 3


# ---- re-warm ---------------------------------------------------------------------------------


def test_only_a_stable_role_without_a_warm_slot_is_due() -> None:
    slots = _map()
    assert slots.rewarm_due(JERV) and not slots.rewarm_due(R)
    _warm(slots, 2, JERV)
    assert not slots.rewarm_due(JERV)
    slots.free_slot(2)
    slots.begin_tending(4, JERV)
    assert not slots.rewarm_due(JERV), "a re-warm already on its way"


def test_a_role_keeps_one_warm_slot() -> None:
    slots = _map()
    _warm(slots, 2, JERV, "old")
    _warm(slots, 6, JERV, "new")
    assert slots.warm_slot(JERV) == 6
    assert slots.entries[2].state is SlotState.FREE


def test_the_rewarm_target_is_a_known_free_slot_else_the_oldest_idle_conversation() -> None:
    slots = _map(empty=False)
    assert slots.rewarm_target(1.0) is None, "never content nobody knows"
    slots.note_read_empty(9, 0.0)
    assert slots.rewarm_target(1.0) == 9
    slots = _map()
    for n in range(POOL.n_slots):
        placed = slots.place(R, f"run-{n}", float(n))
        assert placed is not None
        _done(slots, placed.slot, float(n))
    oldest = next(i for i, e in enumerate(slots.entries) if e.key == "run-0")
    assert slots.rewarm_target(50.0) == oldest


def test_a_prefix_landing_in_a_claimed_conversation_keeps_the_claim() -> None:
    slots = _map()
    placed = slots.place(JERV, "chat-1", 1.0)
    assert placed is not None
    slots.note_prefix(placed.slot, JERV, "jerv", 1.0)
    entry = slots.entries[placed.slot]
    assert entry.state is SlotState.CONVERSATION and entry.fingerprint == "jerv"


# ---- idle timeout and the guard's order ----------------------------------------------------


def test_idle_conversations_past_the_timeout_oldest_first() -> None:
    slots = _map()
    keys = {}
    for n, at in enumerate((10.0, 5.0, 20.0)):
        placed = slots.place(JERV, f"chat-{n}", at)
        assert placed is not None
        _done(slots, placed.slot, at)
        keys[f"chat-{n}"] = placed.slot
    busy = slots.place(JERV, "chat-busy", 0.0)
    assert busy is not None
    assert slots.idle_conversations(100.0, 115.0) == [keys["chat-1"], keys["chat-0"]]
    assert busy.slot not in slots.idle_conversations(0.0, 500.0), "a running call is kept"


def test_the_eviction_order_is_free_then_conversations_by_age_then_warm_by_rank() -> None:
    slots = _map()
    _warm(slots, 0, JERV)
    _warm(slots, 1, SlotRole.SMALL)
    newer = slots.place(R, "run-new", 1.0)
    older = slots.place(R, "run-old", 1.0)
    assert newer is not None and older is not None
    _done(slots, newer.slot, 30.0)
    _done(slots, older.slot, 10.0)
    leftover = slots.place(SlotRole.BROWSE, None, 1.0)  # browse's warm leftover
    assert leftover is not None
    _done(slots, leftover.slot, 5.0)
    claimed = slots.place(SlotRole.JCODE, "code", 40.0)
    assert claimed is not None
    order = slots.eviction_order(50.0)
    assert claimed.slot not in order
    # Browse had no warm slot, so its one-shot left its prompt warm: ranked between small (0)
    # and jerv (9).
    assert order[-5:] == [older.slot, newer.slot, 1, leftover.slot, 0]


def test_the_view_carries_order_caps_and_roles_and_round_trips() -> None:
    slots = _map()
    _warm(slots, 0, JERV)
    placed = slots.place(SlotRole.PET, None, 1.0)
    assert placed is not None
    view = slots.view(2.0)
    assert view.caps[0] == POOL.cap(JERV) and view.caps[placed.slot] == POOL.cap(SlotRole.PET)
    assert view.caps[11] == POOL.max_cap, "a slot nobody holds is charged the largest cap"
    assert view.roles[0] == "interactive" and 11 not in view.roles
    assert SlotView.from_json(view.to_json()) == view
    for bad in (None, [], {"order": "x"}, {"order": [1], "caps": {"a": "b"}}):
        assert SlotView.from_json(bad) is None


def test_scratch_slots_are_free_then_old_conversations_never_warm() -> None:
    slots = _map()
    for i in range(POOL.n_slots):
        _warm(slots, i, list(SlotRole)[i % len(SlotRole)])
    assert all(slots.entries[s].state is not SlotState.WARM for s in slots.scratch_slots(2, 1.0))


# ---- what may be replaced ------------------------------------------------------------------


@pytest.mark.parametrize("background", [True, False])
def test_a_conversation_that_ran_is_never_replaced(background: bool) -> None:
    slots = _map()
    placed = slots.place(JERV, "chat-1", 1.0)
    assert placed is not None
    slots.note_turn(placed.slot, "chat-1", "fp", 1.0)
    assert not slots.replaceable(placed.slot, "other", background=background)


def test_a_warm_prefix_is_replaced_only_for_a_turn_of_another_known_identity() -> None:
    slots = _map()
    _warm(slots, 3, JERV, "jerv")
    assert not slots.replaceable(3, "archivist", background=True)
    assert not slots.replaceable(3, "jerv", background=False)
    assert slots.replaceable(3, "archivist", background=False)
    slots.note_content_unknown(3, 0.0)
    assert not slots.replaceable(3, "archivist", background=False), "unknown is never guessed"


def test_free_content_is_replaced_but_unknown_content_only_for_a_turn() -> None:
    slots = _map(empty=False)
    assert slots.replaceable(2, "fp", background=False)
    assert not slots.replaceable(2, "fp", background=True)
    placed = slots.place(SlotRole.BROWSE, None, 1.0)
    assert placed is not None
    other = slots.place(SlotRole.BROWSE, None, 3.0)  # browse already warm: this one is free
    assert other is not None and other.slot != placed.slot
    _done(slots, other.slot, 4.0)
    assert slots.entries[other.slot].state is SlotState.FREE
    assert slots.replaceable(other.slot, "fp", background=True), "known leftovers are fair game"


def test_a_claimed_conversation_over_stale_content_is_replaceable() -> None:
    slots = _map(empty=False)
    placed = slots.place(JERV, "chat-1", 1.0)
    assert placed is not None
    assert slots.replaceable(placed.slot, "jerv", background=False)


def test_an_erase_or_reload_makes_slots_known_and_empty() -> None:
    slots = _map(empty=False)
    slots.note_erased(4, 0.0)
    assert slots.entries[4].empty and not slots.entries[4].unknown
    placed = slots.place(JERV, "chat-1", 1.0)
    assert placed is not None and placed.slot == 4
    slots.note_reloaded(1.0)
    assert slots.entries[4].state is SlotState.CONVERSATION, "a claim outlives a reload"
    assert all(e.empty for e in slots.entries)
    _done(slots, 4, 2.0)
    assert slots.rewarm_target(3.0) is not None


# ---- a lapsed claim is no claim --------------------------------------------------------------


def _lapsed(slots: SlotMap, role: SlotRole, key: str | None) -> int:
    """A worker's call placed at 1.0 that died without releasing: its claim has lapsed by the
    time the tests below look."""
    placed = slots.place(role, key, 1.0, ttl_s=BROKERED_CLAIM_TTL_S)
    assert placed is not None
    return placed.slot


LATER = 1.0 + BROKERED_CLAIM_TTL_S + 1


def test_an_erase_frees_a_slot_whose_only_claim_has_lapsed() -> None:
    slots = _map()
    slot = _lapsed(slots, R, "run-1")
    slots.note_erased(slot, LATER)
    assert slots.entries[slot].state is SlotState.FREE and slots.entries[slot].key is None


def test_a_reload_frees_a_slot_whose_only_claim_has_lapsed() -> None:
    slots = _map()
    slot = _lapsed(slots, R, "run-1")
    slots.note_reloaded(LATER)
    assert slots.entries[slot].state is SlotState.FREE


def test_a_new_warm_prefix_frees_a_stale_warm_slot_whose_claim_has_lapsed() -> None:
    slots = _map()
    _warm(slots, 2, JERV, "old")
    assert _lapsed(slots, JERV, None) == 2
    slots.note_prefix(6, JERV, "new", LATER)
    assert slots.entries[2].state is SlotState.FREE and slots.warm_slot(JERV) == 6


def test_a_lapsed_claim_does_not_keep_unknown_or_unread_content_from_being_learnt() -> None:
    slots = _map(empty=False)
    slot = _lapsed(slots, SlotRole.BROWSE, None)
    slots.free_slot(slot)
    slots.note_content_unknown(slot, LATER)
    assert slots.entries[slot].unknown
    slots.note_read_empty(slot, LATER)
    assert slots.entries[slot].empty and not slots.entries[slot].unknown


def test_a_persona_prime_slot_goes_back_to_free_once_its_claim_has_lapsed() -> None:
    slots = _map()
    _warm(slots, 3, SlotRole.BROWSE, "archivist")
    assert _lapsed(slots, SlotRole.BROWSE, None) == 3
    slots.release_warm(3, "archivist", LATER)
    assert slots.entries[3].state is SlotState.FREE


def test_known_free_never_offers_a_conversation_or_unknown_content() -> None:
    slots = _map(empty=False)
    assert slots.known_free(1.0) is None
    slots = _map()
    for n in range(POOL.n_slots):
        placed = slots.place(R, f"run-{n}", float(n))
        assert placed is not None
        _done(slots, placed.slot, float(n))
    assert slots.known_free(50.0) is None, "every slot holds a conversation"
    assert slots.rewarm_target(50.0) is not None, "a re-warm, unlike a persona prime, may"
