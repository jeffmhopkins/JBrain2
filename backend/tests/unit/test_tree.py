"""The sub-agent tree budget (docs/archive/SUBAGENT_SPAWNING_PLAN.md, Wave S2): the shared
incremental-spend pool, the root reserve, and the admission floor — all pure, no
adapter, no model cooperation."""

from jbrain.agent.tree import (
    CHILD_MAX_COST_TOKENS,
    CHILD_MAX_STEPS,
    MAX_DEPTH,
    MIN_VIABLE_CHILD_BUDGET,
    ROOT_RESERVE_FRACTION,
    SPAWN_MULTIPLIER,
    TreeState,
    child_steps_for,
)


def test_child_steps_scale_with_effort() -> None:
    """A higher-effort child earns a longer ReAct chain; unknown/absent effort falls
    back to the base cap."""
    assert child_steps_for("high") == 112
    assert child_steps_for("medium") == 77
    assert child_steps_for("low") == CHILD_MAX_STEPS
    assert child_steps_for("none") == CHILD_MAX_STEPS
    assert child_steps_for(None) == CHILD_MAX_STEPS


def test_child_cost_cap_sits_above_the_floor_and_within_the_pool() -> None:
    """The per-child token backstop must clear the admission floor (a child's cap is
    worth more than the minimum viable slice) yet stay below a standard root's whole
    children pool — so one heavy researcher can spend its full allotment without, on
    its own, draining the fan-wide budget."""
    assert CHILD_MAX_COST_TOKENS == 2_400_000
    assert CHILD_MAX_COST_TOKENS > MIN_VIABLE_CHILD_BUDGET
    assert TreeState.rooted(800_000).children_budget() > CHILD_MAX_COST_TOKENS


def test_rooted_sizes_budget_and_reserve_off_the_root_cap() -> None:
    tree = TreeState.rooted(800_000)
    assert tree.tree_budget == int(800_000 * SPAWN_MULTIPLIER)  # 13_333_333
    assert tree.root_reserve == int(tree.tree_budget * ROOT_RESERVE_FRACTION)  # 3_333_333
    # The children's pool is the budget minus the reserve — what the budget meter shows.
    assert tree.children_remaining() == tree.tree_budget - tree.root_reserve  # 10_000_000
    assert tree.children_budget() == tree.tree_budget - tree.root_reserve  # 10_000_000


def test_charge_draws_down_the_shared_pool() -> None:
    tree = TreeState.rooted(800_000)  # children pool 10.0M
    tree.charge(250_000)
    assert tree.spent == 250_000
    assert tree.children_remaining() == 10_000_000 - 250_000
    assert tree.children_budget() == 10_000_000  # the ceiling is stable; only remaining moves


def test_admission_floor_refuses_a_fan_that_cannot_seat_each_child() -> None:
    tree = TreeState.rooted(800_000)  # children pool 10.0M
    assert tree.can_admit_budget(6)  # 6 × 125k = 750k <= 10.0M
    tree.charge(9_500_000)  # children pool now 500_000
    assert not tree.can_admit_budget(5)  # 625k > 500k
    assert tree.can_admit_budget(4)  # 500k <= 500k
    assert MIN_VIABLE_CHILD_BUDGET == 125_000  # the floor these numbers assume


def test_children_stop_at_the_pool_but_the_root_reserve_survives() -> None:
    tree = TreeState.rooted(800_000)  # budget 13.33M, reserve 3.33M, children pool 10.0M
    tree.charge(10_000_000)  # children have eaten the whole children's pool
    assert tree.children_exhausted()  # a child must stop here
    assert not tree.root_exhausted()  # ...but the root still has its 3.33M reserve
    assert tree.tree_budget - tree.spent == tree.root_reserve


def test_root_exhausts_only_at_the_whole_pool() -> None:
    tree = TreeState.rooted(800_000)
    tree.charge(tree.tree_budget)  # spend the whole tree, reserve included
    assert tree.root_exhausted()
    assert tree.children_exhausted()


def test_unseeded_budget_is_inert() -> None:
    """A plain TreeState (an ordinary non-spawn turn still passes one) has no seeded
    budget, so the budget machinery is a no-op — the turn is bounded only by its own
    per-loop Guardrails, exactly as before Wave S2."""
    tree = TreeState()
    assert tree.tree_budget == 0
    tree.charge(10_000_000)
    assert tree.children_remaining() == 0
    assert tree.can_admit_budget(6)  # structural caps only
    assert not tree.root_exhausted()
    assert not tree.children_exhausted()


def test_seconds_left_tracks_the_tree_deadline() -> None:
    """Each child's timeout is clamped to what is left of the tree deadline; an unbounded
    (None) deadline leaves only the per-child clock."""
    import time

    assert TreeState(deadline=time.monotonic() - 1).seconds_left() == 0.0
    left = TreeState(deadline=time.monotonic() + 100).seconds_left()
    assert left is not None and 0 < left <= 100
    assert TreeState().seconds_left() is None  # no deadline → unbounded


def test_rooted_stamps_a_wall_clock_deadline() -> None:
    tree = TreeState.rooted(800_000)
    assert tree.deadline is not None
    assert (tree.seconds_left() or 0) > 0


def test_only_the_root_spawns() -> None:
    tree = TreeState.rooted(800_000)
    assert MAX_DEPTH == 1
    assert tree.can_spawn_at(0)
    assert not tree.can_spawn_at(1)  # a child is a hard leaf
