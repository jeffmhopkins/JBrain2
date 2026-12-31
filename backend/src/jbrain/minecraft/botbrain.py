"""The bot's brain: a goal becomes one headless agent turn (docs/plans/MINECRAFT_BOT_PLAN.md
§B2).

The owner gives a goal ("get 10 oak logs, make a crafting table and a wooden pickaxe")
through the debug API. It runs as one `minecraft_bot` turn on `LoopTurnExecutor`, in its own
slot role, at low effort, whose only tools are the bot's verbs, `bot_observe` and `bot_look`
(a picture of its view, §B3). Each verb
sends one verb through the wrapper (`minecraft/bot.py`, the same path and protected-points
send as the debug console's), waits for its outcome in short long-polls, and answers with
the outcome and the fresh observation.

The caps are the code's, never the prompt's:
- at most `GOAL_TOOL_CALLS` verbs and `GOAL_S` per goal, one goal at a time box-wide, and
  `DAILY_GOALS` goals in any 24 hours (counted from the run log, so a restart doesn't
  reset it);
- before each model call the goal waits while an owner chat turn runs, tools included
  (`agent/owner_turns.py`): the tools wait after their verb, the goal before its first step;
- the turn pauses (the verb `stop`s and the turn ends `paused`) when no real player is
  online: BDS's connected list, less the bot;
- the turn reads no scopes and its prompt holds only the goal, the primer, the recipe names
  and observations, because anything in it can come out through `bot_say` to every player.
  Player-written text in an observation is fenced, one value at a time.

A goal's context is append-only, and compacts once past `COMPACT_AT_TOKENS`
(`agent/compaction.py`) into what's done and what's left.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import re
import time
from collections.abc import Awaitable, Callable, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import numpy as np
import structlog
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain import model_calls
from jbrain.agent import owner_turns
from jbrain.agent.agents import MINECRAFT_BOT_AGENT, agent_for
from jbrain.agent.compaction import InTurnCompaction
from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.agent.minecrafttools import fence
from jbrain.agent.runlog import AgentRunLog
from jbrain.agent.session import AgentSessionRepo, read_context
from jbrain.agent.transcript_store import AgentTranscript
from jbrain.db.session import SessionContext, scoped_session
from jbrain.llm import LlmRouter, UserMessage, slot_roles
from jbrain.llm.router import MINECRAFT_BOT_EFFORT, MINECRAFT_BOT_TASK
from jbrain.llm.slot_roles import SlotRole
from jbrain.llm.types import LlmImage, LlmMessage
from jbrain.minecraft import bot as mc_bot
from jbrain.minecraft import client as mc
from jbrain.minecraft import render, routine, textures, timelapse
from jbrain.storage import BlobStore
from jbrain.tasks.runner import LoopTurnExecutor, TurnExecutor

log = structlog.get_logger(__name__)

GOAL_TOOL_CALLS = 80
GOAL_S = 20 * 60.0
DAILY_GOALS = 10
DAILY_WINDOW = timedelta(hours=24)
# Past this the context compacts, once. The bot's role cap (65,536) holds it, the prompt and a
# step's output (`slot_roles`).
COMPACT_AT_TOKENS = 48_000
GOAL_MAX_CHARS = 300
# The pack's own cap is one line every 10 s; this is the goal's (§B1a: "5 a goal" is B2's).
SAYS_PER_GOAL = 5
# Each poll waits at most this long, under the wrapper's 20 s cap and the client's 30 s.
POLL_WAIT_S = 15.0
# The longest one routine verb may run: a strip mine's 15 minutes and then its walk home,
# which the pack times at 8 s a spot and a full plan's 150-odd spots make 20 more. Cut
# short, the body would be left stopped underground.
ROUTINE_VERB_S = 40 * 60.0
# The hard backstop on top of the goal's own deadline, for a wrapper call that hangs.
GOAL_GRACE_S = 60.0
STEP_LOG_KEPT = 120
SUMMARY_MAX_TOKENS = 800
# The name the pack spawns the body as, and the numbered one BDS gives it while the old
# name is still being freed (B1a's script reload).
_BOT_NAME = re.compile(r"^JB-Bot(\(\d+\))?$")
_ID = re.compile(r"^(minecraft:)?[a-z0-9_]{1,64}$")
_GAMERTAG = re.compile(r"^[A-Za-z0-9 _]{1,32}$")
_PLACE_NAME_MAX = 40
COUNT_MAX = 64
COORD_MAX = 30_000_000
Y_MIN, Y_MAX = -64, 320
SAY_MAX = 200
# A strip mine's caps, the pack's and the wrapper's (bot_rules.js stripArgs): every block
# it digs stays inside the window the protected points cover.
STRIP_DIRS = ("north", "south", "east", "west")
STRIP_DOWN_MAX = 48
STRIP_LENGTH_MAX = 32
BRANCH_LEN_MAX = 4
FINAL = ("done", "failed", "refused")
# A look is a picture in the model's context until the goal's one compaction: a few
# hundred tokens each (§B3), so a goal gets a handful, on top of the verb cap.
LOOKS_PER_GOAL = 8
# After the one compaction nothing drops pictures again, and the router books each at
# 4,096: past this many more, the rest of a long goal's steps would no longer fit the slot.
PICTURES_AFTER_COMPACTION = 3
# Blocks a look's line names when its box holds them, seen or not (the box reaches a few
# blocks behind and below the bot): what the model may go looking for next.
_NOTABLE = re.compile(
    r"(_ore$|^ancient_debris$|^lava$|^flowing_lava$|^water$|chest$|_bed$|^bed$"
    r"|^crafting_table$|^furnace$|_door$|^torch$)"
)
NOTABLE_NAMED = 10

# The halt reasons a goal's turn can end on, besides the loop's own.
TOOL_CAP = "tool_cap"
TIMEOUT = "timeout"
PAUSED = "paused"

# Which verb each tool sends.
TOOL_VERBS: dict[str, str] = {
    "bot_go": "go_to",
    "bot_collect": "collect",
    "bot_strip_mine": "strip_mine",
    "bot_mine_to": "mine_to",
    "bot_craft": "craft",
    "bot_smelt": "smelt",
    "bot_place": "place",
    "bot_attack": "attack",
    "bot_eat": "eat",
    "bot_respawn": "respawn",
    "bot_follow": "follow",
    "bot_say": "say",
    "bot_stop": "stop",
    "bot_observe": "observe",
}


class GoalRefused(Exception):
    """A goal that can't start now, with the HTTP status the route answers."""

    def __init__(self, status: int, why: str) -> None:
        super().__init__(why)
        self.status = status
        self.why = why


@dataclass
class Goal:
    """One running goal, as its tools see it."""

    text: str
    deadline: float
    clock: Callable[[], float] = time.monotonic
    calls: int = 0
    says: int = 0
    looks: int = 0
    # Pictures in the context now: the compaction drops them, and until it does the router
    # books each at its flat image charge (see BotCompaction).
    pictures: int = 0
    compacted: bool = False
    # What the time-lapse's caption says the bot is doing, and its nudge after each verb.
    running: str = ""
    on_step: Callable[[], None] | None = None
    # The owner's say-so to play with nobody online (the debug route's `alone`): the empty-
    # world pause exists so the GPU never runs unasked, and this goal was asked for.
    alone: bool = False
    # One line per verb, for the compaction's summary: the verb, its arguments and how it
    # came out. Pack-written only, never an observation's player text.
    steps: list[str] = field(default_factory=list)
    last_obs: str = ""

    def left_s(self) -> float:
        return self.deadline - self.clock()

    def note(self, line: str) -> None:
        self.steps.append(line)
        del self.steps[:-STEP_LOG_KEPT]


_goal: ContextVar[Goal | None] = ContextVar("minecraft_bot_goal", default=None)


# ---- the arguments (§2: every argument the model supplies is checked here first) --------


def _num(v: Any, what: str) -> float:
    if isinstance(v, bool) or not isinstance(v, int | float) or v != v or abs(v) == float("inf"):
        raise ValueError(f"{what} isn't a number")
    return float(v)


def check_point(raw: dict[str, Any], what: str, *, need_y: bool) -> dict[str, float]:
    x, z = _num(raw.get("x"), f"{what} x"), _num(raw.get("z"), f"{what} z")
    if abs(x) > COORD_MAX or abs(z) > COORD_MAX:
        raise ValueError(f"{what} is past the world border")
    out = {"x": x, "z": z}
    if raw.get("y") is not None or need_y:
        y = _num(raw.get("y"), f"{what} y")
        if not Y_MIN <= y <= Y_MAX:
            raise ValueError(f"{what} is outside the build height ({Y_MIN} to {Y_MAX})")
        out["y"] = y
    return out


def check_id(raw: Any, what: str) -> str:
    if not isinstance(raw, str) or not _ID.fullmatch(raw.strip().lower()):
        raise ValueError(f"`{raw}` isn't a {what} id (like oak_log)")
    return raw.strip().lower().removeprefix("minecraft:")


def check_count(raw: Any) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or not 1 <= raw <= COUNT_MAX:
        raise ValueError(f"count is a whole number from 1 to {COUNT_MAX}")
    return raw


def check_gamertag(raw: Any) -> str:
    if not isinstance(raw, str) or not _GAMERTAG.fullmatch(raw.strip()):
        raise ValueError("player is an online player's gamertag")
    return raw.strip()


def _only(args: dict[str, Any], allowed: set[str], tool: str) -> None:
    extra = set(args) - allowed
    if extra:
        raise ValueError(f"{tool} takes no {', '.join(sorted(extra))}")


def _whole(raw: Any, what: str, lo: int, hi: int) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or not lo <= raw <= hi:
        raise ValueError(f"{what} is a whole number from {lo} to {hi}")
    return raw


def _strip_mine(args: dict[str, Any]) -> dict[str, Any]:
    _only(args, {"dir", "down", "length", "branch_every", "branch_len"}, "bot_strip_mine")
    if args.get("dir") not in STRIP_DIRS:
        raise ValueError("dir is north, south, east or west")
    every = _whole(args.get("branch_every", 0), "branch_every", 0, STRIP_LENGTH_MAX)
    if every == 1:
        raise ValueError("branch_every is 0 (no branches) or at least 2")
    return {
        "dir": args["dir"],
        "down": _whole(args.get("down"), "down", 0, STRIP_DOWN_MAX),
        "length": _whole(args.get("length"), "length", 1, STRIP_LENGTH_MAX),
        "branch_every": every,
        "branch_len": _whole(args.get("branch_len", 0), "branch_len", 0, BRANCH_LEN_MAX),
    }


def check_args(tool: str, raw: Any) -> dict[str, Any]:
    """The verb's arguments as the wrapper takes them, or ValueError naming what's wrong."""
    args = dict(raw) if isinstance(raw, dict) else {}
    if tool == "bot_go":
        _only(args, {"x", "y", "z", "player", "place", "by"}, tool)
        coords = any(args.get(k) is not None for k in ("x", "y", "z"))
        given = [k for k in ("player", "place") if args.get(k) is not None]
        if len(given) + int(coords) != 1:
            raise ValueError("bot_go takes x and z (and y), or a player, or a place")
        if coords:
            return check_point(args, "the target", need_y=False)
        if given == ["player"]:
            return {"player": check_gamertag(args["player"])}
        place = args["place"]
        if not isinstance(place, str) or not place.strip() or len(place) > _PLACE_NAME_MAX:
            raise ValueError("place is a saved place's name")
        out: dict[str, Any] = {"place": place.strip()}
        if args.get("by") is not None:
            out["by"] = check_gamertag(args["by"])
        return out
    if tool in ("bot_collect", "bot_craft", "bot_smelt"):
        key = "block" if tool == "bot_collect" else "item"
        _only(args, {key, "count"}, tool)
        return {key: check_id(args.get(key), key), "count": check_count(args.get("count"))}
    if tool == "bot_strip_mine":
        return _strip_mine(args)
    if tool == "bot_mine_to":
        _only(args, {"x", "y", "z"}, tool)
        return check_point(args, "the block", need_y=True)
    if tool == "bot_place":
        _only(args, {"block", "x", "y", "z"}, tool)
        block = check_id(args.get("block"), "block")
        if all(args.get(k) is None for k in ("x", "y", "z")):
            return {"block": block, "at": "ahead"}
        return {"block": block, "at": check_point(args, "the spot", need_y=True)}
    if tool == "bot_attack":
        _only(args, {"mob"}, tool)
        return {"mob": check_id(args.get("mob"), "mob")}
    if tool == "bot_follow":
        _only(args, {"player"}, tool)
        return {"player": check_gamertag(args.get("player"))}
    if tool == "bot_say":
        _only(args, {"text"}, tool)
        said = args.get("text")
        if not isinstance(said, str):
            raise ValueError("text is what to say")
        said = " ".join(re.sub(r"§.?", "", said).split())[:SAY_MAX].strip()
        if not said:
            raise ValueError("nothing to say")
        if said.startswith("/"):
            raise ValueError("the bot never sends a command")
        return {"text": said}
    _only(args, set(), tool)
    return {}


# ---- what the model reads ------------------------------------------------------------------


def obs_text(obs: Any) -> str:
    """An observation as the model reads it: the pack's JSON, with each player-written value
    (`{"untrusted": …}`) taken out and fenced on its own below it."""
    if not isinstance(obs, dict):
        return "(no observation)"
    found: list[str] = []

    def walk(v: Any) -> Any:
        if isinstance(v, dict):
            if set(v) == {"untrusted"}:
                found.append(str(v["untrusted"]))
                return f"<player text {len(found)}>"
            return {k: walk(x) for k, x in v.items()}
        if isinstance(v, list):
            return [walk(x) for x in v]
        return v

    body = json.dumps(walk(obs), separators=(",", ":"), ensure_ascii=False)
    lines = [body, *(f"player text {i}:\n{fence(t)}" for i, t in enumerate(found, 1))]
    return "\n".join(lines)


def outcome_line(verb: str, answer: dict[str, Any]) -> str:
    """One line for how a verb came out, from the pack's own fields (never `obs`)."""
    status = str(answer.get("status") or "no answer")
    rest = {k: v for k, v in answer.items() if k not in ("obs", "status", "verb")}
    why = rest.pop("why", None)
    detail = f" ({why})" if why else ""
    extra = f" {json.dumps(rest, separators=(',', ':'))}" if rest else ""
    return f"{verb}: {status}{detail}{extra}"


def goal_message(goal: str, obs: str) -> str:
    """The turn's opening message. The goal is the owner's (the debug route's), so it is
    plain; the observation's player text is fenced inside it."""
    return f"Your goal:\n{goal}\n\nWhat you see now:\n{obs}"


# ---- the world -------------------------------------------------------------------------------


async def real_players(settings: Any) -> list[str]:
    """Who is online, from BDS's connected list, less the bot. An unreadable server is
    nobody, so a goal never plays on blind."""
    try:
        status = await mc.call(settings, "GET", "/status")
    except HTTPException:
        return []
    names = [str(p.get("name", "")) for p in status.get("players", []) if isinstance(p, dict)]
    return [n for n in names if n and not _BOT_NAME.fullmatch(n)]


async def stop_body(settings: Any) -> None:
    """Stop the running verb; a server that doesn't answer has nothing running."""
    with contextlib.suppress(HTTPException):
        await mc.call(settings, "POST", "/bot/verb", json={"verb": "stop", "args": {}})


async def run_verb(
    settings: Any,
    maker: async_sessionmaker[AsyncSession],
    verb: str,
    args: dict[str, Any],
    goal: Goal,
) -> tuple[dict[str, Any], bool]:
    """Send one verb and wait for its outcome in short long-polls. Returns the last answer
    and whether the goal's deadline cut the wait short (the verb is stopped then). A verb
    that arrives while a reflex runs (getting away, fighting back, eating) waits for it to
    end and is sent once more: on the box a goal spent 9 of its calls on "busy with flee"."""
    answer, out_of_time = await _send_and_wait(settings, maker, verb, args, goal)
    if (
        not out_of_time
        and answer.get("status") == "failed"
        and _BUSY_REFLEX.fullmatch(str(answer.get("why") or ""))
        and await _reflex_over(settings, goal)
        and goal.left_s() > 0
    ):
        answer, out_of_time = await _send_and_wait(settings, maker, verb, args, goal)
    return answer, out_of_time


_BUSY_REFLEX = re.compile(r"busy with (flee|retreat|defend|strike|eat)")
_REFLEXES = frozenset({"flee", "retreat", "defend", "strike", "eat"})
REFLEX_WAIT_S = 12.0
REFLEX_POLL_S = 1.0
_sleep = asyncio.sleep


async def _reflex_over(settings: Any, goal: Goal) -> bool:
    """Whether the running reflex ended within REFLEX_WAIT_S (and the goal's time), read
    from fresh observes."""
    until = goal.clock() + min(REFLEX_WAIT_S, goal.left_s())
    while goal.clock() < until:
        await _sleep(REFLEX_POLL_S)
        try:
            sent = await mc.call(
                settings, "POST", "/bot/verb", json={"verb": "observe", "args": {}}
            )
            vid = sent.get("id")
            if not isinstance(vid, str) or not re.fullmatch(mc_bot.VERB_ID, vid):
                return False
            wait = min(mc_bot.OBSERVE_WAIT_S, max(until - goal.clock(), 0.0))
            got = await mc_bot.result(settings, vid, wait)
        except (HTTPException, httpx.HTTPError, ValueError):
            # The verb's own answer stands: a read that failed is no reason to fail the goal.
            return False
        if got.get("status") == "done" and got.get("running") not in _REFLEXES:
            return True
    return False


async def _send_and_wait(
    settings: Any,
    maker: async_sessionmaker[AsyncSession],
    verb: str,
    args: dict[str, Any],
    goal: Goal,
) -> tuple[dict[str, Any], bool]:
    rec = await mc_bot.bot_world(settings)
    sent = await mc_bot.send_verb(settings, maker, str(rec["folder"]), verb, args)
    vid = sent.get("id")
    first = sent.get("result")
    answer: dict[str, Any] = first if isinstance(first, dict) else {}
    if not isinstance(vid, str) or not re.fullmatch(mc_bot.VERB_ID, vid):
        return {"status": "refused", "why": "the wrapper didn't take the verb"}, False
    while answer.get("status") not in FINAL:
        left = goal.left_s()
        if left <= 0:
            await stop_body(settings)
            return {**answer, "status": "stopped", "why": "the goal ran out of time"}, True
        answer = await mc_bot.result(settings, vid, min(POLL_WAIT_S, left))
    return answer, False


def step_label(verb: str, args: dict[str, Any]) -> str:
    """A verb as the time-lapse's caption names it: `collect oak_log 10`. Checked arguments,
    and never one a player wrote: a gamertag (`player`, `by`), a saved place's name or a
    say's line is left out."""
    if verb == "say":
        return "say"
    parts = [
        str(v)
        for k, v in args.items()
        if k not in _PLAYER_WRITTEN and isinstance(v, str | int | float) and not isinstance(v, bool)
    ]
    return " ".join([verb, *parts])[:60]


_PLAYER_WRITTEN = frozenset({"player", "by", "place", "text"})
# What a look's data names: the most common blocks, each with its nearest few spots.
DATA_BLOCKS = 40
DATA_NEAREST = 3
_SEE_THROUGH = frozenset({"air", "cave_air", "void_air", "light_block"})


def view_data(view: dict[str, Any]) -> dict[str, Any]:
    """The look's blocks as data beside its picture (owner, 2026-12-29: "make sure it also
    passes the actual blocks data structure"): where the bot is and faces, the box read,
    each block id with its count and nearest spots (absolute coordinates, nearest first),
    and the mobs and players by kind and spot. Ids and kinds only, never a name."""
    sx, sy, sz = (int(v) for v in view["s"])
    ox, oy, oz = (int(v) for v in view["o"])
    flat = render.decode_runs(str(view["r"]), render.PAL, sx * sy * sz)
    names = [str(n) for n in view["p"]]
    b = view["bot"]
    # The runs go y, then z, then x: index i is (x, y, z) = (i % sx, i // (sx*sz), i // sx % sz).
    idx = np.arange(flat.size)
    xs, ys, zs = idx % sx + ox, idx // (sx * sz) + oy, idx // sx % sz + oz
    dist = (xs + 0.5 - b["x"]) ** 2 + (ys - b["y"]) ** 2 + (zs + 0.5 - b["z"]) ** 2
    counts = np.bincount(flat, minlength=len(names))
    order = sorted(
        (i for i, n in enumerate(names) if n not in _SEE_THROUGH and counts[i]),
        key=lambda i: -int(counts[i]),
    )[:DATA_BLOCKS]
    blocks = []
    for i in order:
        where = np.nonzero(flat == i)[0]
        near = where[np.argsort(dist[where], kind="stable")[:DATA_NEAREST]]
        blocks.append(
            {
                "id": names[i],
                "count": int(counts[i]),
                "nearest": [[int(xs[j]), int(ys[j]), int(zs[j])] for j in near],
            }
        )
    mobs = [
        {"kind": e["k"], "at": [round(float(e[a]), 1) for a in ("x", "y", "z")]}
        for e in view.get("ents") or []
        if isinstance(e, dict) and isinstance(e.get("k"), str)
    ]
    return {
        "you": {
            "at": [round(float(b[a]), 1) for a in ("x", "y", "z")],
            "facing": [round(float(v), 2) for v in b["d"]],
        },
        "box": {"from": [ox, oy, oz], "size": [sx, sy, sz]},
        "blocks": blocks,
        "mobs": mobs,
    }


def view_line(view: dict[str, Any]) -> str:
    """One line on what a look's box holds: the notable blocks and the mobs and players by
    kind. Pack-written ids and kinds only; a view carries no names or text."""
    names = [str(n) for n in view.get("p") or []]
    notable = sorted({n for n in names if _NOTABLE.search(n)})[:NOTABLE_NAMED]
    kinds: dict[str, int] = {}
    for e in view.get("ents") or []:
        if isinstance(e, dict) and isinstance(e.get("k"), str):
            kinds[e["k"]] = kinds.get(e["k"], 0) + 1
    parts = [f"notable blocks: {', '.join(notable) if notable else 'none'}"]
    parts.append(
        "nearby: " + (", ".join(f"{k} x{n}" for k, n in sorted(kinds.items())) or "nobody")
    )
    return "; ".join(parts)


async def _gate(settings: Any, goal: Goal) -> ToolOutput | None:
    """The caps every tool call passes first: the verb count, the deadline, the pause."""
    goal.calls += 1
    if goal.calls > GOAL_TOOL_CALLS:
        return _halt(TOOL_CAP, f"This goal has used its {GOAL_TOOL_CALLS} verbs.")
    if goal.left_s() <= 0:
        await stop_body(settings)
        return _halt(TIMEOUT, "This goal has run out of time.")
    if not goal.alone and not await real_players(settings):
        await stop_body(settings)
        return _halt(PAUSED, "Nobody is online, so the goal is paused.")
    return None


def build_bot_handlers(
    settings: Any, maker: async_sessionmaker[AsyncSession], blobs: BlobStore | None = None
) -> dict[str, ToolHandler]:
    """The bot's tools: each sends one verb inside a running goal, under the goal's caps,
    and `bot_look` draws the bot's view as a picture (textured with the box's set, kept in
    `blobs`, when it has one)."""

    def handler(tool: str) -> ToolHandler:
        verb = TOOL_VERBS[tool]

        async def run(arguments: dict, ctx: ToolContext) -> str:
            goal = _goal.get()
            if goal is None:
                raise ValueError("the bot's verbs run only inside a bot goal")
            stop = await _gate(settings, goal)
            if stop is not None:
                return stop
            args = check_args(tool, arguments)
            if verb == "say":
                if goal.says >= SAYS_PER_GOAL:
                    return ToolOutput(
                        f"Not said: a goal says at most {SAYS_PER_GOAL} lines.",
                        result_brief="said too much",
                        failed=True,
                    )
                goal.says += 1
            goal.running = step_label(verb, args)
            try:
                answer, out_of_time = await run_verb(settings, maker, verb, args, goal)
            except HTTPException as exc:
                answer, out_of_time = {"status": "refused", "why": str(exc.detail)}, False
            finally:
                goal.running = ""
            if goal.on_step is not None:
                goal.on_step()
            line = outcome_line(verb, answer)
            goal.note(f"{verb} {json.dumps(args, separators=(',', ':'))} -> {line}")
            if "obs" in answer:
                goal.last_obs = obs_text(answer["obs"])
            body = f"{line}\nWhat you see now:\n{goal.last_obs or '(no observation)'}"
            # The next model call follows this result, so the owner's turn goes first here.
            waited = await owner_turns.wait_idle(goal.deadline, clock=goal.clock)
            halt = TIMEOUT if out_of_time or not waited else None
            return ToolOutput(
                body,
                result_brief=f"{answer.get('status', 'no answer')}",
                failed=answer.get("status") != "done",
                halt=halt,
                hold_round=halt is not None,
            )

        return run

    async def look(arguments: dict, ctx: ToolContext) -> str:
        goal = _goal.get()
        if goal is None:
            raise ValueError("the bot's verbs run only inside a bot goal")
        stop = await _gate(settings, goal)
        if stop is not None:
            return stop
        _only(arguments or {}, set(), "bot_look")
        if goal.looks >= LOOKS_PER_GOAL:
            return ToolOutput(
                f"Not looked: a goal looks at most {LOOKS_PER_GOAL} times.",
                result_brief="looked too much",
                failed=True,
            )
        if goal.compacted and goal.pictures >= PICTURES_AFTER_COMPACTION:
            return ToolOutput(
                "Not looked: this goal has no room for more pictures. Use bot_observe.",
                result_brief="looked too much",
                failed=True,
            )
        goal.looks += 1
        png: bytes | None = None
        try:
            view = await mc_bot.look(settings)
            atlas = await textures.atlas(settings, blobs) if blobs is not None else None
            png = await mc_bot.picture(view, "pov", "PNG", atlas)
            line = view_line(view)
            data = json.dumps(view_data(view), separators=(",", ":"))
            text_ = (
                "The picture is what you see from your eyes now. In the blocks around you"
                f" (some behind you, below or out of sight), {line}.\n"
                "The same look as data: each block id in the box read around you, how many,"
                f" and its nearest spots as [x, y, z]:\n{data}"
            )
        except HTTPException as exc:
            line = text_ = f"No picture: {exc.detail}"
        except ValueError as exc:
            line = text_ = f"No picture: the view couldn't be drawn ({exc})"
        goal.note(f"look -> {line}")
        if png is not None:
            goal.pictures += 1
        # The next model call follows this result, so the owner's turn goes first here too.
        waited = await owner_turns.wait_idle(goal.deadline, clock=goal.clock)
        halt = None if waited else TIMEOUT
        return ToolOutput(
            text_,
            result_brief="looked" if png is not None else "no picture",
            images=(LlmImage("image/png", base64.b64encode(png).decode()),)
            if png is not None
            else (),
            failed=png is None,
            halt=halt,
            hold_round=halt is not None,
        )

    return {**{tool: handler(tool) for tool in TOOL_VERBS}, "bot_look": look}


def _halt(reason: str, why: str) -> ToolOutput:
    return ToolOutput(why, result_brief=reason, failed=True, halt=reason, hold_round=True)


# ---- the compaction's summary ------------------------------------------------------------

SUMMARY_SYSTEM = (
    "You keep a Minecraft bot's notes short. From its goal and the verbs it has run, write"
    " what is done and what is left, in at most eight short lines. Plain text, no lists of"
    " every step."
)


def make_summarizer(router: LlmRouter) -> Callable[[Sequence[LlmMessage]], Awaitable[str]]:
    """What a goal's one compaction replaces its steps with: the model's own summary of the
    step log, or the step log's tail when that call fails. Built from the goal's step lines
    (pack-written outcomes), never from the observations, so no player text is restated."""

    async def summarize(_messages: Sequence[LlmMessage]) -> str:
        goal = _goal.get()
        steps = goal.steps if goal is not None else []
        log_text = "\n".join(steps) or "(none)"
        try:
            turn = await router.converse(
                MINECRAFT_BOT_TASK,
                system=SUMMARY_SYSTEM,
                messages=[
                    UserMessage(
                        text=f"Goal:\n{goal.text if goal else ''}\n\nVerbs so far:\n{log_text}"
                    )
                ],
                max_tokens=SUMMARY_MAX_TOKENS,
                effort_override=MINECRAFT_BOT_EFFORT,
                slot_role=SlotRole.MINECRAFT_BOT,
            )
            summary = turn.text.strip() or "\n".join(steps[-20:])
        except Exception as exc:  # noqa: BLE001 — the step log still says what happened
            log.warning("minecraft.bot_summary_failed", error=repr(exc))
            summary = "\n".join(steps[-20:])
        now = goal.last_obs if goal is not None else ""
        return (
            "Earlier steps were summarized to keep this short. Done and left so far:\n"
            f"{summary}\n\nWhat you see now:\n{now or '(no observation)'}\n\n"
            "Carry on with the goal from here."
        )

    return summarize


@dataclass
class BotCompaction(InTurnCompaction):
    """The goal's one compaction, due early by the pictures in its context. The model's
    usage counts a picture at what it really cost (a few hundred tokens), but the router's
    slot admission books every picture at the flat `IMAGE_TOKENS_CHARGE` (4,096). Due on
    usage alone, a few looks would push the booked prompt past the slot's cap before the
    compaction came, and the goal would end on a SlotCapError."""

    def due(self, context_tokens: int) -> bool:
        goal = _goal.get()
        booked = goal.pictures * slot_roles.IMAGE_TOKENS_CHARGE if goal is not None else 0
        return super().due(context_tokens + booked)

    async def compact(self, messages: Sequence[LlmMessage]) -> list[LlmMessage]:
        out = await super().compact(messages)
        goal = _goal.get()
        if goal is not None:
            goal.pictures = 0
            goal.compacted = True
        return out


def bot_executor(router: LlmRouter, registry: Any) -> LoopTurnExecutor:
    """The executor a goal runs on: its own lane, compacting once."""
    summarize = make_summarizer(router)
    return LoopTurnExecutor(
        router,
        registry,
        slot_role=SlotRole.MINECRAFT_BOT,
        compaction=lambda: BotCompaction(COMPACT_AT_TOKENS, summarize),
    )


# ---- the goal runner -------------------------------------------------------------------------

_RUNS_SQL = (
    "SELECT r.id, r.session_id, r.status, r.stop_reason, r.step_count, r.cost_tokens,"
    " r.started_at, r.ended_at, s.title"
    " FROM app.runs r JOIN app.agent_sessions s ON s.id = r.session_id"
    " WHERE s.agent = :agent"
)


def _run_row(r: Any) -> dict[str, Any]:
    ended = r.ended_at
    return {
        "id": str(r.id),
        "session_id": str(r.session_id),
        "goal": str(r.title or "").removeprefix("Bot goal: "),
        "status": r.status,
        "stop_reason": r.stop_reason,
        "steps": r.step_count,
        "cost_tokens": r.cost_tokens,
        "started_at": r.started_at.isoformat(),
        "ended_at": ended.isoformat() if ended else None,
        "seconds": round((ended - r.started_at).total_seconds(), 1) if ended else None,
    }


class BotBrain:
    """Starts goals, one at a time, and reads their runs back."""

    def __init__(
        self,
        maker: async_sessionmaker[AsyncSession],
        settings: Any,
        *,
        sessions: AgentSessionRepo,
        runlog: AgentRunLog,
        transcript: AgentTranscript,
        executor: TurnExecutor,
        owner_principal_id: Callable[[], Awaitable[str | None]],
        clock: Callable[[], float] = time.monotonic,
        media: timelapse.Media | None = None,
        atlas_blobs: BlobStore | None = None,
    ) -> None:
        self._maker = maker
        self._settings = settings
        self._sessions = sessions
        self._runlog = runlog
        self._transcript = transcript
        self._executor = executor
        self._owner_principal_id = owner_principal_id
        self._clock = clock
        self.media = media
        self._atlas_blobs = atlas_blobs
        self._lock = asyncio.Lock()
        self.task: asyncio.Task[None] | None = None
        # The last goal's video, made after its run is over; kept so it is not collected.
        self.stitching: asyncio.Task[None] | None = None
        # The standing routine (§B2b): code, not the model, on the same body as a goal,
        # so the two never run at once.
        self.routine = routine.Routine(
            self._routine_send, self._routine_observe, self._anyone_on, clock=clock
        )

    def _routine_goal(self) -> Goal:
        return Goal(
            text="routine", deadline=self._clock() + ROUTINE_VERB_S, clock=self._clock, alone=True
        )

    async def _routine_send(self, verb: str, args: dict[str, Any]) -> dict[str, Any]:
        try:
            answer, _ = await run_verb(
                self._settings, self._maker, verb, args, self._routine_goal()
            )
        except HTTPException as exc:
            return {"status": "failed", "why": str(exc.detail)[:200], "blip": True}
        except (httpx.HTTPError, ValueError) as exc:
            # A sidecar blip is one failed step: the routine's fail count decides, so a
            # 24-hour run outlasts it. `blip`: no word from the pack, for its plan to learn.
            return {
                "status": "failed",
                "why": f"the sidecar didn't answer: {exc!r}"[:200],
                "blip": True,
            }
        return answer

    async def _routine_observe(self) -> dict[str, Any]:
        answer = await self._routine_send("observe", {})
        if answer.get("status") != "done":
            return {"unseen": answer.get("why") or answer.get("status") or "no answer"}
        obs = answer.get("obs")
        return {
            **(obs if isinstance(obs, dict) else {}),
            "dead": bool(answer.get("dead")),
            "running": answer.get("running"),
        }

    async def _anyone_on(self) -> bool:
        return bool(await real_players(self._settings))

    async def start_routine(self, hours: float, *, alone: bool) -> dict[str, Any]:
        """Start the routine. GoalRefused while a goal runs, or it already does."""
        # Under the goal's lock: a goal mid-start (awaiting its session) has no task yet,
        # so `busy()` alone would let both drive the body.
        async with self._lock:
            if self.busy():
                raise GoalRefused(409, "a goal is running; the routine starts after it")
            try:
                self.routine.start(hours, alone=alone)
            except RuntimeError as exc:
                raise GoalRefused(409, str(exc)) from exc
            except ValueError as exc:
                raise GoalRefused(422, str(exc)) from exc
        return self.routine.status()

    def busy(self) -> bool:
        return self.task is not None and not self.task.done()

    async def _owner(self) -> SessionContext:
        pid = await self._owner_principal_id()
        if pid is None:
            raise GoalRefused(503, "no owner on this box yet")
        return SessionContext(principal_id=pid, principal_kind="owner")

    async def goals_today(self, owner: SessionContext) -> int:
        async with scoped_session(self._maker, owner) as s:
            got = await s.execute(
                text(f"SELECT count(*) FROM ({_RUNS_SQL} AND r.started_at >= :since) AS g"),
                {"agent": MINECRAFT_BOT_AGENT, "since": datetime.now(UTC) - DAILY_WINDOW},
            )
            return int(got.scalar_one())

    async def owner(self) -> SessionContext:
        return await self._owner()

    async def start(
        self,
        goal: str,
        *,
        via: str = "",
        alone: bool = False,
        record: bool = False,
        every_s: float = timelapse.EVERY_S_DEFAULT,
    ) -> dict[str, str]:
        """Open a goal's session and run row, and play it in the background. GoalRefused
        when one is already running, the day's goals are used up, or the goal is empty."""
        goal = " ".join(goal.split())
        if not goal or len(goal) > GOAL_MAX_CHARS:
            raise GoalRefused(422, f"a goal is 1 to {GOAL_MAX_CHARS} characters")
        async with self._lock:
            if self.busy():
                raise GoalRefused(409, "a goal is already running; one at a time")
            if self.routine.running():
                raise GoalRefused(409, "the routine is running; stop it for a goal")
            owner = await self._owner()
            if await self.goals_today(owner) >= DAILY_GOALS:
                raise GoalRefused(429, f"{DAILY_GOALS} goals in 24 hours is the cap")
            profile = agent_for(MINECRAFT_BOT_AGENT)
            session = await self._sessions.create(
                owner,
                domain_scopes=[],
                title=f"Bot goal: {goal[:80]}",
                agent=MINECRAFT_BOT_AGENT,
                no_memory=True,
            )
            run_id = await self._runlog.start(
                owner, session_id=str(session.id), prompt_version=profile.version
            )
            self.task = asyncio.create_task(
                self.play(
                    owner,
                    str(session.id),
                    run_id,
                    goal,
                    via=via,
                    alone=alone,
                    every_s=every_s if record else None,
                )
            )
        return {"run_id": run_id, "session_id": str(session.id)}

    async def wait(self) -> None:
        """Until the running goal ends (tests; shutdown cancels instead)."""
        if self.task is not None:
            with contextlib.suppress(asyncio.CancelledError):
                await self.task

    def cancel(self) -> None:
        if self.task is not None:
            self.task.cancel()
        self.routine.cancel()

    async def first_look(self, goal: Goal) -> tuple[str | None, str]:
        """Whether the goal may start, and the first observation: a reason to end at once
        (no bot world, nobody online, out of time waiting on the owner), or None."""
        try:
            await mc_bot.bot_world(self._settings)
        except HTTPException as exc:
            return "no_bot_world", str(exc.detail)
        if not goal.alone and not await real_players(self._settings):
            return PAUSED, "Nobody is online, so the goal is paused."
        if not await owner_turns.wait_idle(goal.deadline, clock=goal.clock):
            return TIMEOUT, "The goal ran out of time waiting for the owner's chat."
        maker = self._maker
        answer, _ = await run_verb(self._settings, maker, "observe", {}, goal)
        if answer.get("status") != "done" and "no bot" in str(answer.get("why", "")):
            # A goal starts from wherever the body is; with none out, it spawns one.
            await run_verb(self._settings, maker, "spawn", {}, goal)
            answer, _ = await run_verb(self._settings, maker, "observe", {}, goal)
        if answer.get("status") != "done":
            return "no_bot", f"can't see the bot: {answer.get('why') or 'no answer'}"
        goal.last_obs = obs_text(answer.get("obs"))
        return None, goal.last_obs

    async def play(
        self,
        owner: SessionContext,
        session_id: str,
        run_id: str,
        text_: str,
        *,
        via: str = "",
        alone: bool = False,
        every_s: float | None = None,
    ) -> None:
        goal = Goal(text=text_, deadline=self._clock() + GOAL_S, clock=self._clock, alone=alone)
        token = _goal.set(goal)
        recording: asyncio.Task[None] | None = None
        if every_s is not None and self.media is not None:
            started = self._clock()
            recorder = timelapse.Recorder(
                self._settings,
                self.media,
                owner,
                run_id,
                label=lambda: goal.running,
                elapsed=lambda: self._clock() - started,
                atlas_blobs=self._atlas_blobs,
                every_s=every_s,
            )
            goal.on_step = recorder.poke
            recording = asyncio.create_task(recorder.run())
        status, stop_reason, steps, cost, answer = "error", "error", 0, 0, ""
        tools: list[dict[str, Any]] = []
        reasoning = ""
        try:
            with model_calls.about(
                activity=model_calls.GAMES,
                kind="minecraft_bot",
                subject=text_[:80],
                ref=f"chat:{session_id}",
                purpose="Playing a goal in Minecraft",
                via=via,
                turn=run_id,
            ):
                async with asyncio.timeout(GOAL_S + GOAL_GRACE_S):
                    ended, seen = await self.first_look(goal)
                    if ended is not None:
                        status, stop_reason, answer = "done", ended, seen
                        return
                    profile = agent_for(MINECRAFT_BOT_AGENT)
                    pid = owner.principal_id
                    executed = await self._executor.run_turn(
                        profile=profile,
                        # No scopes: no owner memory, preferences, persona or notes (§2).
                        read_ctx=read_context(pid, ()),
                        read_scopes=(),
                        conversation=[UserMessage(text=goal_message(text_, seen))],
                        timezone=None,
                        recorder=self._runlog.bound(owner, run_id),
                        agent_session_id=session_id,
                    )
                    result = executed.result
                    status, stop_reason = "done", result.stop_reason
                    steps, cost, answer = result.steps, result.cost_tokens, result.text
                    tools, reasoning = executed.tools, executed.reasoning
        except TimeoutError:
            status, stop_reason = "done", TIMEOUT
        except asyncio.CancelledError:
            status, stop_reason = "error", "stopped"
            raise
        except Exception as exc:  # noqa: BLE001 — a failed goal is a run row, not a crash
            log.warning("minecraft.bot_goal_failed", run_id=run_id, error=repr(exc))
        finally:
            _goal.reset(token)
            if recording is not None:
                recording.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await recording
            if stop_reason != "end_turn":
                # Any failure here still leaves the transcript and the run row to close.
                with contextlib.suppress(Exception):
                    await stop_body(self._settings)
            with contextlib.suppress(Exception):
                await self._transcript.record_exchange(
                    owner,
                    session_id=session_id,
                    run_id=run_id,
                    user_text=text_,
                    assistant_text=answer,
                    tools=tools,
                    reasoning=reasoning,
                )
            with contextlib.suppress(Exception):
                await self._runlog.finish(
                    owner,
                    run_id,
                    status=status,
                    stop_reason=stop_reason,
                    step_count=steps,
                    cost_tokens=cost,
                )
            with contextlib.suppress(Exception):
                await self._sessions.touch(owner, session_id)
            if recording is not None and self.media is not None and stop_reason != "stopped":
                # Its own task, after the run row: the goal is over, and a new one may start,
                # while its video is made. A stopped goal (shutdown) keeps its frames only.
                self.stitching = asyncio.create_task(self._stitch(owner, run_id))

    async def _stitch(self, owner: SessionContext, run_id: str) -> None:
        if self.media is None:
            return
        try:
            await self.media.stitch(owner, run_id)
            await self.media.sweep(owner)
        except Exception as exc:  # noqa: BLE001 — the frames stay; the run is done
            log.warning("minecraft.timelapse_failed", run_id=run_id, error=repr(exc))

    async def runs(self, limit: int = 20) -> list[dict[str, Any]]:
        owner = await self._owner()
        async with scoped_session(self._maker, owner) as s:
            rows = (
                await s.execute(
                    text(f"{_RUNS_SQL} ORDER BY r.started_at DESC LIMIT :n"),
                    {"agent": MINECRAFT_BOT_AGENT, "n": limit},
                )
            ).all()
        return [_run_row(r) for r in rows]

    async def run(self, run_id: str) -> dict[str, Any] | None:
        """One goal's run: its row, its steps with their timings, and the transcript."""
        owner = await self._owner()
        async with scoped_session(self._maker, owner) as s:
            row = (
                await s.execute(
                    text(f"{_RUNS_SQL} AND r.id = CAST(:id AS uuid)"),
                    {"agent": MINECRAFT_BOT_AGENT, "id": run_id},
                )
            ).first()
            if row is None:
                return None
            steps = (
                await s.execute(
                    text(
                        "SELECT idx, kind, name, ok, cost_tokens, at FROM app.run_steps"
                        " WHERE run_id = CAST(:id AS uuid) ORDER BY idx"
                    ),
                    {"id": run_id},
                )
            ).all()
        turns = await self._transcript.load(owner, str(row.session_id))
        return {
            **_run_row(row),
            "running": self.busy() and row.status == "running",
            "run_steps": [
                {
                    "idx": st.idx,
                    "kind": st.kind,
                    "name": st.name,
                    "ok": st.ok,
                    "cost_tokens": st.cost_tokens,
                    "at": st.at.isoformat() if st.at else None,
                }
                for st in steps
            ],
            "transcript": [
                {"role": t.role, "content": t.content, "tools": t.tools, "reasoning": t.reasoning}
                for t in turns
            ],
        }
