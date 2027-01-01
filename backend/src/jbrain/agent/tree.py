"""Per-root-turn sub-agent tree state (docs/archive/SUBAGENT_SPAWNING_PLAN.md).

The mutable state shared across one root turn's whole sub-agent fan. In Wave S1 it
carries the running agent count so the tree-size cap holds across nested fans (a
depth-1 child's own fan decrements the same counter the root started). Wave S2
extends it with the shared token budget (the incremental-spend pool + root reserve +
admission floor). It lives in its own module — importing nothing from the loop or the
spawn service — so both can reference it without an import cycle.
"""

import asyncio
import time
import uuid
from dataclasses import dataclass, field

# Structural fan caps (docs/archive/SUBAGENT_SPAWNING_PLAN.md, Wave S1). These shape caps
# bound the tree on their own — no model cooperation.
# spawn allowed iff parent.depth < MAX_DEPTH. At 1, only the root (jerv, depth 0) may
# spawn — a child (depth 1) is always a leaf and cannot spawn further. Child-initiated
# nesting was removed (the model wouldn't use it reliably and it carried the depth>=1
# brief-laundering surface); multi-step work is a `plan`.
MAX_DEPTH = 1
MAX_CHILDREN_PER_PARENT = 8  # the largest fan a single spawn call may launch: all of MAX_PARALLEL
# The most children running at once across a whole root turn: eight, so jerv's own stream makes
# nine (owner, 2027-01-01: "allow sub-helpers up to total quantity of eight", raised from
# 2026-12-23's five and 2026-12-19's three). The box measured eight agents at ~196 tok/s
# together (~25 each) that day, and the Qwen4 pool holds 14 warm slots, so nine streams still
# leave room for a Dave call; docs/plans/JERV_HELPERS_PLAN.md.
MAX_PARALLEL = 8
MAX_TOTAL_AGENTS_PER_TREE = 12  # every child across the whole root turn, all depths

# Per-child RUNTIME bounds. The original tight caps (10 steps / 180s) were sized for a
# PARALLEL fan on a slow single-GPU box; now the fan runs SERIALLY on a local route
# (each child gets the whole device), so a child can afford to actually research —
# search, read several sources, and synthesize — before a cap bites. The step cap is
# the primary bound and SCALES WITH EFFORT (a "high" research child needs many more
# ReAct turns than a quick lookup); the wall-clock is a generous backstop kept above
# the step budget's expected runtime so a child reaches its step cap (→ a forced final
# answer) rather than a bare timeout; the token cap is the last backstop.
CHILD_MAX_STEPS = 42  # default/low-effort ReAct iterations a child may take
# Effort lifts the step cap: a high-effort child gets the room to do thorough research.
# The runaway risk was a RETRY LOOP (jerv re-spawning fans), now closed by the prompt —
# so a single fan can afford generous per-child budgets without pegging the box forever.
# (Raised ~1.75× from 24/44/64 after a heavy verifier — the iTTP cross-check — kept
# truncating mid-chain; the token cap below stays the practical binding limit on a slow box.)
CHILD_STEPS_BY_EFFORT = {"high": 112, "medium": 77}
CHILD_WALL_CLOCK_S = 1800.0  # hard per-child time limit; past it the child returns truncated
# (Doubled from 600s to 1200s with the step caps so a medium/high child can reach its larger
# step budget on the slow local box before the clock — not the steps — stops it, then +50% to
# 1800s so a serial research fan's heaviest child isn't squeezed by the tree deadline.)
# The token cap is the last backstop, scaled with the wall clock (its whole job is to bite
# comfortably UNDER it) after the iTTP cross-check burned 906k and was force-cut with NO
# synthesized answer (the budget stop early-returns, unlike the step cap's forced final
# answer). Sized when every round billed its whole prompt, at the observed ~2.2k tok/s near
# ~1090s; since rounds bill only the uncached prompt and output (`loop._billable_tokens`), a
# child on a cached local route reaches it far later, and its step cap and the 1800s wall
# clock above bound it first.
CHILD_MAX_COST_TOKENS = 2_400_000  # per-child token backstop (steps/wall-clock bite first)


def child_steps_for(effort: str | None) -> int:
    """The ReAct step cap for a child of the given reasoning effort — higher effort
    earns a longer chain (more searches/reads) before the cap stops it."""
    return CHILD_STEPS_BY_EFFORT.get(effort or "", CHILD_MAX_STEPS)


# Token-budget shape (docs/archive/SUBAGENT_SPAWNING_PLAN.md, Wave S2). The tree may spend at
# most SPAWN_MULTIPLIER × the root's own per-turn token cap; a fraction is reserved off
# the top so the root can always synthesize even after a fan drains the children's
# pool; and a fan is admitted only if each child could get a viable slice of what's
# left. Sized generously (~15M children pool with jerv's 1.2M root cap) so the runtime
# caps above — not budget exhaustion — are what stop a child. A full crew of five with two
# builders can reach the pool first (2 × 4.8M + 3 × 2.4M); the total stays bounded.
SPAWN_MULTIPLIER = 50.0 / 3.0  # tree_budget = base_max_cost_tokens × this (~20M for jerv).
# The 50/3 means the children pool (tree_budget − the 25% root reserve, i.e. × 0.75, which
# cancels the /3) is 12.5× the root cap: 10.0M at jerv's former 800k, 15.0M at its 1.2M (6×).
ROOT_RESERVE_FRACTION = 0.25  # share of tree_budget the root keeps for synthesis
MIN_VIABLE_CHILD_BUDGET = 125_000  # admission floor: tokens each child must be able to get
# The whole tree's cumulative wall-clock: every child's timeout is clamped to what is left
# of it, so a fan cannot outlive it. Sized to sit under the parent turn cap
# (_MAX_TURN_WALL_CLOCK_S=7500s) with ~900s of synthesis headroom.
TREE_WALL_CLOCK_S = 6600.0


@dataclass
class TreeState:
    """Mutable state for one root turn's sub-agent tree.

    `agents_spawned` counts every child minted so far across the whole tree (all
    depths, every fan), so the total-agents cap holds even when more than one fan
    runs. `spent` is the running **incremental** token spend across the tree — every
    model call in any loop (root or child) charges it via `charge`. The budget is a
    single shared pool (the true ceiling); `root_reserve` is carved off the top so a
    fan leaves the root room to synthesize, and the admission floor keeps a fan from
    launching children too small to be useful.

    **Concurrency note (the reserve is best-effort, the total is hard).** Loops charge
    after each model call and check exhaustion after charging, so a fan running up to
    `max_parallel` children (plus the root itself, when the helpers run beside it in a chat
    turn) can have that many calls already in flight when the
    children's pool is crossed — `spent` overshoots `tree_budget - root_reserve` by at
    most that bounded batch, eroding (not breaching) the reserve. What is HARD: total
    tree spend is bounded (each loop stops at the first post-call check past its
    ceiling, so the worst case is `tree_budget` + one bounded in-flight batch — no
    runaway), and the root ALWAYS completes at least its synthesis call (the budget
    check is post-call, so the root makes its final `converse` before stopping). The
    reserve simply buys that synthesis comfortable multi-call room in the common case.
    Sizing pre-reservation to make the reserve a hard floor was judged not worth the
    complexity for a cost-bounded comfort cushion."""

    agents_spawned: int = 0
    max_total_agents: int = MAX_TOTAL_AGENTS_PER_TREE
    # 0 means "budget not seeded" (a non-spawn turn that still passes a TreeState):
    # charge/exhaustion are no-ops, so an ordinary turn is governed only by its own
    # per-loop Guardrails, exactly as before Wave S2.
    tree_budget: int = 0
    root_reserve: int = 0
    spent: int = 0
    # A monotonic deadline for the whole tree, or None when unbounded. `rooted` stamps
    # it TREE_WALL_CLOCK_S out; each child's timeout is clamped to it.
    deadline: float | None = None
    # Per crew role (agent/crewroles.py): how many of it the turn admitted, and the semaphore a
    # child of it takes before the path's shared one, so a third builder waits without holding
    # a stream and a helper can always start. Here, not on the crew, so the blocking fan (which
    # has no crew) holds the same limits.
    role_admitted: dict[str, int] = field(default_factory=dict)
    role_sems: dict[str, asyncio.Semaphore] = field(default_factory=dict)
    # What jerv handed its crew this turn (`handover` on a spawn task: `img:<id>`, `att:<id>`,
    # `music:<id>`),
    # which every child's by-id read consults beside what the crew made
    # (`chat_images.crew_reach`). Turn-wide, so a builder can read what jerv gave another.
    handover: set[str] = field(default_factory=set)
    # The root turn's fix. A helper runs with no position of its own, so the outward-tool gate
    # checks its calls against this one (agent/position_gate.py).
    guard_here: tuple[float, float] | None = None
    # The turn's one render slot and its line (agent/renderqueue.py), and what the crew has
    # rendered against its caps, by child session.
    render_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    render_waiting: int = 0
    renders_by: dict[str, int] = field(default_factory=dict)
    crew_renders: int = 0
    # The videos the crew started this turn: one renders at a time, so a builder cannot hold
    # the box's two video slots against the owner's own (B4c).
    crew_videos: list[uuid.UUID] = field(default_factory=list)
    # Each `spawn_subagent` call refused this turn (its arguments as canonical JSON → why), and
    # how many exact repeats of one came back, so a re-sent refused call is answered as the
    # repeat it is and spawning closes after a few (agent/spawn.py `SpawnService.spawn_fan`).
    spawn_refusals: dict[str, str] = field(default_factory=dict)
    spawn_repeats: int = 0

    @classmethod
    def rooted(cls, base_max_cost_tokens: int) -> "TreeState":
        """The tree state for a root turn, with the budget sized off the root's own
        per-turn cap (the locked spawn multiplier), the root reserve carved off, and the
        tree wall-clock deadline stamped."""
        tree_budget = int(base_max_cost_tokens * SPAWN_MULTIPLIER)
        return cls(
            tree_budget=tree_budget,
            root_reserve=int(tree_budget * ROOT_RESERVE_FRACTION),
            deadline=time.monotonic() + TREE_WALL_CLOCK_S,
        )

    def seconds_left(self) -> float | None:
        """Wall-clock remaining before the tree deadline, or None if unbounded."""
        return None if self.deadline is None else max(0.0, self.deadline - time.monotonic())

    def can_spawn_at(self, depth: int) -> bool:
        """Whether an agent at `depth` may spawn a fan: only the root (depth 0) does, and a
        child is a hard leaf."""
        return depth < MAX_DEPTH

    def can_admit(self, n: int) -> bool:
        """Whether this fan of `n` children fits under the tree-wide total cap."""
        return self.agents_spawned + n <= self.max_total_agents

    def admit(self, n: int) -> None:
        """Reserve `n` child slots against the tree total (called once a fan clears
        admission, before its children launch)."""
        self.agents_spawned += n

    # --- token budget (Wave S2) ---------------------------------------------
    def charge(self, tokens: int) -> None:
        """Charge a model call's incremental spend to the shared pool."""
        self.spent += tokens

    def children_budget(self) -> int:
        """The sub-agent budget CEILING — the children's pool (tree_budget minus the root's
        reserve), i.e. where a child actually stops (`children_exhausted`). This is what the
        budget meter shows as its denominator, so the bar fills as children exhaust instead
        of leaving the root's reserve as phantom headroom the bar can never reach."""
        return max(0, self.tree_budget - self.root_reserve)

    def children_remaining(self) -> int:
        """Tokens a fan may still draw — the pool minus the root reserve and all spend so
        far (root's own calls included; the pool is genuinely shared)."""
        if self.tree_budget <= 0:
            return 0
        return max(0, self.tree_budget - self.root_reserve - self.spent)

    def can_admit_budget(self, n: int, floor: int | None = None) -> bool:
        """The admission floor: a fan of `n` is admitted only if what's left in the
        children's pool covers a minimum viable slice for each. `floor`, when given, is the
        fan's whole floor, each child's role's own (a builder needs more than a helper)."""
        if self.tree_budget <= 0:
            return True  # budget not seeded → only the structural caps apply
        return self.children_remaining() >= (
            n * MIN_VIABLE_CHILD_BUDGET if floor is None else floor
        )

    def can_admit_role(self, role: str, n: int, most: int) -> bool:
        """Whether `n` more of `role` fit under that role's per-turn cap `most`."""
        return self.role_admitted.get(role, 0) + n <= most

    def admit_role(self, role: str, n: int) -> None:
        self.role_admitted[role] = self.role_admitted.get(role, 0) + n

    def role_semaphore(self, role: str, max_running: int) -> asyncio.Semaphore:
        """The turn's one semaphore for `role`, made on first use."""
        if role not in self.role_sems:
            self.role_sems[role] = asyncio.Semaphore(max_running)
        return self.role_sems[role]

    def root_exhausted(self) -> bool:
        """True once total tree spend has reached the whole pool — the root itself
        must stop (it has spent even its reserve)."""
        return self.tree_budget > 0 and self.spent >= self.tree_budget

    def children_exhausted(self) -> bool:
        """True once tree spend has reached the children's pool — a child must stop
        here, leaving the root reserve intact. Defined as `children_remaining() == 0` so
        the spend-time stop matches the admission gate."""
        return self.tree_budget > 0 and self.children_remaining() == 0
