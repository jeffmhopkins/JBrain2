"""Running a game: the GM's turns, the persona seats' turns, and the owner's moves.

`docs/plans/SCIFI_RPG_PLAN.md` §3, §4 and §11. A game advances one decision at a time. With
nothing pending it is the GM's turn: a tool-using conversation that frames scenes, plays the
NPCs and ends on a spotlight or a call for a roll. A decision pending on a persona seat is that
seat's turn, one model call with only the tool the decision needs. A decision pending on the
owner's seat stops the run: the game is saved as `waiting` and holds no task and no slot, and
his move through the routes starts it again. So a game outlives the process: a restart resumes
every game left `playing` from the store.

Every change goes through `table.Table`, which checks it against the engine; the models only
choose. The GM and each seat see only what the sheet renders for them (`sheet.py`), and a
persona seat's turn holds the game's player tools alone: none of the persona's real tools is in
its tool list, and its prompt is its voice, not its powers (the drill rule: the sandbox is the
tool list).

One long run at a time, across games and drills (§10): a game waits, `queued`, while another
game or a drill holds the slot, and a session ends at a turn cap or two hours.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import random
import re
from collections import Counter
from collections.abc import AsyncIterator, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Protocol

import structlog

from jbrain import model_calls
from jbrain.agent.toolfile import load_tool
from jbrain.db.session import SessionContext
from jbrain.llm import local_catalog
from jbrain.llm.errors import LlmToolArgumentsError
from jbrain.llm.promptfile import load_prompt
from jbrain.llm.slot_roles import SlotRole
from jbrain.llm.types import (
    AssistantMessage,
    LlmMessage,
    LlmTool,
    LlmTurn,
    ToolResult,
    ToolResultMessage,
    UserMessage,
)
from jbrain.rpg import engine, pictures, snapshots
from jbrain.rpg.engine import HiddenRoll, RuleError
from jbrain.rpg.personas import GM_PERSONA, can_gm, can_play, voice_text
from jbrain.rpg.seat_links import LinkDeadError
from jbrain.rpg.setting import Setting, load_settings
from jbrain.rpg.sheet import (
    SEAT_TRANSCRIPT_CHARS,
    TRANSCRIPT_CHARS,
    fenced,
    gm_sheet,
    npc_key,
    pack_text,
    safe,
    seat_name,
    seat_sheet,
    setting_block,
    table_sheet,
    transcript_text,
)
from jbrain.rpg.store import MissingCampaignError, NoteRow, SqlRpg, StoreError, log_entry
from jbrain.rpg.table import (
    CREW_SEATS,
    HUMAN_KINDS,
    SPEECH_MAX,
    TALK_REPLY_MAX,
    TALK_TO,
    TEXT_MAX,
    THOUGHT_MAX,
    StalePendingError,
    Table,
    TableError,
    new_state,
    taken_back,
    tidy,
)
from jbrain.rpg.traveller import (
    adventure,
    backstory,
    business,
    creation,
    encounters,
    facts,
    narration_check,
    referee,
    space_play,
)
from jbrain.rpg.traveller import play as traveller
from jbrain.rpg.traveller import ship as traveller_ship
from jbrain.rpg.traveller.books import PLAYER_VISIBLE, BookError
from jbrain.rpg.traveller.careers import Rules as LifeRules
from jbrain.rpg.traveller.careers import rules_from_rules_pack
from jbrain.rpg.traveller.play import NotPlayableError, TravellerTable
from jbrain.rpg.traveller.referee import REFEREE_TOOLS
from jbrain.rpg.tuning import NONE as NO_TUNING
from jbrain.rpg.tuning import Tuning

log = structlog.get_logger()

_DIR = Path(__file__).parent
_GM_PROMPT = load_prompt(_DIR / "gm.prompt")
_PLAYER_PROMPT = load_prompt(_DIR / "player.prompt")
_ASK_PROMPT = load_prompt(_DIR / "ask.prompt")
_TRAVELLER_ASK_PROMPT = load_prompt(_DIR / "traveller_ask.prompt")
_TALK_PROMPT = load_prompt(_DIR / "table_talk.prompt")
_REFEREE_PROMPT = load_prompt(_DIR / "referee.prompt")
_TRAVELLER_PLAYER_PROMPT = load_prompt(_DIR / "traveller_player.prompt")
_FOLD_PROMPT = load_prompt(_DIR / "story_fold.prompt")
# The shipped prompts a live override (rpg/tuning.py) stands in for, by tuning name.
DEFAULT_PROMPTS: Final = {
    "gm": _GM_PROMPT,
    "player": _PLAYER_PROMPT,
    "ask": _ASK_PROMPT,
    "traveller_ask": _TRAVELLER_ASK_PROMPT,
    "referee": _REFEREE_PROMPT,
    "traveller": _TRAVELLER_PLAYER_PROMPT,
    "table_talk": _TALK_PROMPT,
}
_TASK = "agent.turn"
GM_TOOLS: Final = (
    "frame_scene",
    "spotlight",
    "call_for_roll",
    "inflict_harm",
    "tick_clock",
    "create_clock",
    "worsen",
    "purse",
    "mark_xp",
    "engagement_roll",
    "npc_add",
    "npc_update",
    "gm_note",
    "end_scene",
    "end_game",
)
_PAINTING: Final = "The picture is being painted for the players. Go on; never describe it again."
# The GM's picture tool, added to either ruleset's list only while a game's pictures are on.
PICTURE_TOOL: Final = "show_picture"
# Calls that bring something new into view, each painted from the turn's newest narration
# unless the GM asked for its own picture: in the first all-AI Death Station game the GM never
# called show_picture, and the third scene ran 65 minutes with no picture (2026-12-14).
_AUTO_PICTURE: Final = frozenset({"npc_add", "start_combat", "start_space_combat"})
# npc_add's answer for someone the crew has not met, who comes into nobody's view.
_HIDDEN_ADD: Final = "hidden from the crew until npc_update"
# Past this many GM narrations since the last picture, the newest one is painted.
QUIET_BEATS: Final = 8
# The statuses a game is in play in, the only ones the quiet-beats fallback paints in.
_LIVE: Final = frozenset({"playing", "waiting"})
_TOOLS: Final[dict[str, LlmTool]] = {
    name: LlmTool(name=f.spec.name, description=f.description, input_schema=f.spec.params)
    for name, f in ((p.stem, load_tool(p)) for p in sorted((_DIR / "tools").glob("*.tool")))
}
# The seat's one tool for each kind of decision it can be asked for.
_SEAT_TOOL: Final = {"move": "declare", "action": "choose_roll", "resist": "resist", "help": "help"}
# A GM turn's tool rounds before the runner hands the spotlight on itself. A referee reads the
# book and the rules before it acts, so it gets a few more.
GM_ROUNDS: Final = 8
# Story layers (TRAVELLER_TABLE_MEMORY_PLAN.md §4): a fold's answer is short; a game's scene
# recap folds once it passes about eight scenes' worth.
FOLD_MAX_TOKENS: Final = 8000
SCENES_FOLD_AT: Final = 12_000
SCENES_FOLDED_MAX: Final = 3000
SCENE_GROWTH: Final = 1500
# A GM turn cut off before it said or did anything is asked again this many times, thinking
# less, before the spotlight moves on without it.
GM_RETRIES: Final = 2
RETRY_EFFORT: Final = "low"
_RETRY_NUDGE: Final = (
    "(Your last answer ran out of room while you were still thinking, so nothing reached the"
    " table. Think briefly this time, then act: say what happens and hand the turn on.)"
)
REFEREE_ROUNDS: Final = 12
# Referee turns in a row with the whole crew down before the game pauses for the owner.
DOWN_TURNS_MAX: Final = 4
# An AI player speaks up out of character after every this many of the GM's beats outside a
# fight: the real table's players joked and planned between beats, and the first all-AI game
# had none of it in 71 minutes (2026-12-14).
TABLE_TALK_EVERY: Final = 3
# How much a kept chat may grow past its opening message, in characters, before the next call
# opens it afresh (one full read): each call adds its new lines and the sheet as it stands, so
# a chat kept for ever would carry every earlier sheet.
CHAT_GROWTH_MAX: Final = 60_000
# Chats kept at once, the oldest dropped past it: a few games' GM and seats.
CHATS_KEPT: Final = 48
_QUOTED_LINE: Final = re.compile(r'["“]([^"“”]+)["”]')
_QUOTE_MARKS: Final = re.compile(r'["“”]')
# An ask that opens by speaking to someone by name ("Haris, the spot's yours").
_VOCATIVE: Final = re.compile(r"^(?:(?i:and|now|so|okay|right),?\s+)?([A-Z][\w'-]+)\s*[,:\u2014]")
# Words an NPC's name may share with how a crew member is addressed ("Captain, the comms
# light up"): never the name an ask is refused for.
_TITLES: Final = frozenset(
    {
        "captain",
        "doctor",
        "doc",
        "dr",
        "sergeant",
        "sarge",
        "commander",
        "chief",
        "mister",
        "mr",
        "mrs",
        "ms",
        "miss",
        "lieutenant",
        "major",
        "colonel",
        "agent",
        "officer",
        "sir",
        "madam",
        "lady",
        "lord",
        "the",
        "professor",
        "admiral",
        "pilot",
        "boss",
    }
)
# A `known` that is only "not met yet": no row for the crew at all. The whole field only, so
# "never met him in person but seen his broadcasts" is something the crew knows.
_UNMET: Final = re.compile(
    r"\s*(?:unmet|unknown|none|nothing|not (?:yet )?met(?: yet)?|never met|(?:have|has)(?:n't|"
    r" not) met(?: yet)?|(?:not|none|nothing) yet)\W*",
    re.I,
)


def _chars(message: LlmMessage) -> int:
    """A message's size in characters, for a kept chat's growth."""
    if isinstance(message, UserMessage):
        return len(message.text)
    if isinstance(message, AssistantMessage):
        return len(message.text) + sum(len(json.dumps(c.arguments)) for c in message.tool_calls)
    if isinstance(message, ToolResultMessage):
        return sum(len(r.content) for r in message.results)
    return 0


def _unmet(known: Any) -> bool:
    return isinstance(known, str) and _UNMET.fullmatch(known) is not None


def _flag(value: Any) -> bool | None:
    """A model's yes or no, which may come as a word."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true"
    return None


def _spoken(text: str, *, as_turn: bool) -> str:
    """A crewmate's reply as words alone, its quote marks gone. One given through declare may
    be written as a whole seat turn, quoted lines and an action: then its quoted lines are the
    reply. Plain text is all speech, since a quote in it may be someone else's words."""
    quoted = _QUOTED_LINE.findall(text) if as_turn else []
    if quoted:
        return " ".join(q.strip() for q in quoted)
    return _QUOTE_MARKS.sub("", text).strip()


# How far back a seat's lines count when the quietest AI player is picked to speak up.
TALK_LOOKBACK: Final = 40
# One book section is a page; a read of several (a search's hits) stays under this.
BOOK_READ_MAX: Final = 12_000
BOOK_HITS: Final = 6
# Session zero's preamble (the world, the ship, the crew) runs to about 250 words.
OPENING_MAX: Final = 2000
# Both reason first, and on the box the reasoning alone filled a 3000-token GM turn and cut a
# 1500-token seat turn off mid tool call (the first live game).
# The owner wants room to think (2026-12-10: "all the budgets should be about 50k"), after a
# referee's thinking filled 8000 three turns running. The GM's stays where a whole turn
# finishes inside the box's 600 s call timeout at its ~47 tokens/s: past that a turn fails
# and is re-sent rather than cut, and the game pauses after.
GM_MAX_TOKENS: Final = 28000
SEAT_MAX_TOKENS: Final = 50000
ASK_MAX_TOKENS: Final = 50000
# A crewmate's spoken answer is a line or two, thought through at the seat's low effort.
REPLY_MAX_TOKENS: Final = 6000
SESSION_HOURS: Final = 2
# A player's private questions the GM sees on its turn, newest last, and how much of each
# answer is kept.
ASIDES_SHOWN: Final = 8
TALK_MAX_TOKENS: Final = 50000
ASIDE_ANSWER_MAX: Final = 1500
DEFAULT_GM: Final = GM_PERSONA
_WAIT_POLL = 5.0
# How long an owner's move waits for a turn in flight before it is told to try again.
_LOCK_WAIT = 5.0
WATCHERS_MAX: Final = 8
_SHUTDOWN_WAIT = 5.0


def _fence_book(text: str) -> str:
    """A book's words for the referee: data in a fence it cannot close, never instructions."""
    return "<book>" + str(text).replace("<", "‹").replace(">", "›") + "</book>"


def _encounter_roll(got: Mapping[str, Any], *, fenced: bool = False) -> str:
    """One table roll of an encounter in words: the table, its dice, the referee's DMs and the
    row. The row is the pack's own text, so for the referee it is fenced as book data."""
    dms = got.get("dms") or []
    where = f" on the {got['dms_on']}" if got.get("dms_on") else ""
    shift = "".join(f" {int(dm['value']):+d} ({dm['source']})" for dm in dms)
    row = str(got.get("result") or "no row: nothing is met")
    name = safe(str(got["table_name"])) if fenced else str(got["table_name"])
    return (
        f"{name} (p{got['pages']}), {got['expr']} {got['dice']}{shift}{where}"
        f" = {got['total']}: {_fence_book(row) if fenced else row}"
    )


def _section_key(name: str) -> str:
    return " ".join(str(name).split()).casefold()


@dataclass(frozen=True)
class Answer:
    """A side question's answer, and whether the GM took back its last words for it."""

    text: str
    retracted: bool = False
    # The GM's thinking behind the answer, when the owner has thinking shown.
    thinking: str = ""


class Conversant(Protocol):
    async def converse(
        self,
        task: str,
        *,
        system: str,
        messages: Sequence[LlmMessage],
        tools: Sequence[LlmTool] = ...,
        max_tokens: int = ...,
        strength: str | None = None,
        slot_role: SlotRole | None = None,
        chat_key: str | None = None,
        effort_override: str | None = None,
    ) -> Any: ...


def _nudged(messages: Sequence[LlmMessage]) -> list[LlmMessage]:
    """The turn's messages with the retry's reason joined to its last user message."""
    out = list(messages)
    last = out[-1] if out else None
    if isinstance(last, UserMessage):
        out[-1] = UserMessage(f"{last.text}\n\n{_RETRY_NUDGE}", last.images, last.videos)
    else:
        out.append(UserMessage(_RETRY_NUDGE))
    return out


def _window(model: str, role: SlotRole) -> int:
    """The context window a call of `role` had on `model`: its slot's cap in the shared pool,
    0 where there is no pool to read it from (an unpooled model, a fake)."""
    pool = local_catalog.pool_of(model) if model else None
    if pool is None:
        return 0
    return next((r.cap_tokens for r in pool.reservations if r.role is role), pool.n_ctx)


def _note_context(table: Table, voice: str, turn: Any, effort: str) -> None:
    """How full this voice's context was on its last call, for the game screen's meter (owner,
    2026-12-12: like the agent chat's). Kept in the game's state, whose read is the owner's."""
    usage = getattr(turn, "usage", None)
    if usage is None:
        return
    model = str(getattr(turn, "model", "") or "")
    table.state.setdefault("context", {})[voice] = {
        "prompt": int(usage.input_tokens),
        "cached": int(getattr(usage, "cached_tokens", 0) or 0),
        "out": int(usage.output_tokens),
        "window": _window(model, SlotRole.RESEARCH),
        "effort": effort,
        "model": model,
        "at": table.now().isoformat(),
    }


def _said(exc: BaseException) -> str:
    """The error in the log line itself: the box's log shows no traceback."""
    return f"{type(exc).__name__}: {exc}"[:500]


class GameError(ValueError):
    """A request the game refuses (the routes' 422)."""


class NotFoundError(LookupError):
    """No such game for this caller (the routes' 404)."""


def _jump_call(table: TravellerTable, a: dict[str, Any]) -> str:
    """The referee's `jump` tool, one step of the trip per call."""
    step = str(a.get("step", "")).strip().lower()
    why = str(a.get("why", ""))
    if step == "plot":
        return table.plot_jump(str(a.get("seat", "")), str(a.get("to", "")), a.get("parsecs"), why)
    if step == "engage":
        return table.engage_jump(
            str(a.get("seat", "")),
            why,
            inside_limit=a.get("inside_limit"),
            unrefined=a.get("unrefined_fuel"),
            overdue_months=a.get("maintenance_overdue") or 0,
        )
    if step == "arrive":
        return table.arrive(why, str(a.get("where") or ""))
    raise TableError("step is plot, engage or arrive.")


def _guest_tagged(body: dict[str, Any], guest: bool) -> dict[str, Any]:
    """A note the GM writes at a table with a guest, marked so: a stranger may have talked the
    GM into it, and it outlives the game, so later prompts read it fenced as a player's words
    (`sheet.note_text`), never as the GM's own (§3b)."""
    return {**body, "from_guest_table": True} if guest else body


def _remember(
    body: dict[str, Any], a: dict[str, Any], guest: bool, game: int, table: Table | None
) -> bool:
    """Adds npc_update's `remembers` line to a GM row: what this NPC saw of the crew, stamped
    with the game and scene (`TRAVELLER_TABLE_MEMORY_PLAN.md` §5), the newest kept."""
    line = " ".join(str(a.get("remembers") or "").split())[:REMEMBER_CHARS]
    if not line:
        return False
    scene = int(table.state["scene"].get("number") or 0) if table is not None else 0
    entry: dict[str, Any] = {"text": line, "game": game, "scene": scene}
    if guest:
        entry["from_guest_table"] = True
    held = [m for m in body.get("remembers") or [] if isinstance(m, dict)]
    body["remembers"] = [*held, entry][-REMEMBERS_MAX:]
    return True


def _without_memories(body: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in body.items() if k != "remembers"}


@dataclass
class _NarrationCheck:
    """One referee turn's narration check (`TRAVELLER_TABLE_MEMORY_PLAN.md` §6)."""

    since: str
    dead: list[str]
    sheet: str = ""
    said: list[str] = field(default_factory=list)
    # Where the words after a note begin: once the referee has been told, only what it says
    # next can still be a miss, so a flag it rightly took as talk is not logged as one.
    heard: int = 0
    called: set[str] = field(default_factory=set)
    backing: list[str] = field(default_factory=list)
    noted: bool = False
    logged: bool = False

    def run(self, game: int, *, final: bool = False) -> str:
        """The correction note the first time something is flagged and the turn can still act
        on it; every flag goes to the log for the owner once."""
        found = narration_check.flags(
            "\n".join(self.said[self.heard :]),
            called=self.called,
            backing="\n".join([self.since, *self.backing]),
            dead=self.dead,
            sums=self.sheet,
        )
        if not found:
            return ""
        if final or self.noted:
            if not self.logged:
                self.logged = True
                log.warning(
                    "rpg.narration_unbacked",
                    game=game,
                    flags=_loggable(found),
                    corrected=self.noted,
                )
            return ""
        self.noted = True
        self.heard = len(self.said)
        log.info("rpg.narration_flagged", game=game, flags=_loggable(found))
        return narration_check.note(found)


def _loggable(found: Sequence[str]) -> list[str]:
    """Flags for the owner's debug log. The owner is a player, so a death the roster holds
    GM-only is never named there."""
    return ["a dead roster NPC speaks" if f.endswith(narration_check.DEAD) else f for f in found]


def _since_referee(table: Table) -> str:
    """The transcript since the referee last spoke: the rolls and results its turn narrates."""
    out: list[str] = []
    for e in reversed(table.transcript):
        if e.get("t") == "narration":
            break
        if e.get("t") != "thought":
            out.append(json.dumps(e, default=str))
    return "\n".join(reversed(out))


def _dead_names(notes: Iterable[NoteRow]) -> list[str]:
    return [
        str(n.body.get("name"))
        for n in notes
        if n.kind == "npc"
        and n.visibility == "gm"
        and n.body.get("name")
        and isinstance(n.body.get("stats"), dict)
        and n.body["stats"].get("dead")
    ]


# The newest entries an AI seat reads back each turn: enough to keep a thread going, short
# enough that the log never crowds out the scene.
SEAT_LOG_LINES: Final = 20
# An NPC's memories of the crew (M5): a line each, the newest kept; the sheet shows fewer.
REMEMBERS_MAX: Final = 12
REMEMBER_CHARS: Final = 200


def _log_block(entries: list[dict[str, Any]]) -> str:
    """The seat's own campaign log for its prompt. A line kept at a table with a guest may carry
    a stranger's words, so it reads fenced as a player's, as a note from such a table does."""
    head = (
        "YOUR CAMPAIGN LOG (your own notes from this campaign, oldest first. When something is"
        " worth remembering later, such as a name, a debt, a promise or a lead, add one short"
        " line with declare's log.)"
    )
    lines = [
        f"- {fenced(safe(e.get('text', '')), guest=bool(e.get('from_guest_table')))}"
        for e in entries[-SEAT_LOG_LINES:]
    ]
    return "\n".join([head, *(lines or ["(nothing yet)"])])


def _voice(persona: str | None, *, guest: bool = False) -> str:
    """The persona's voice over the role's prompt, fenced as who it is outside the game. At a
    table with a guest it carries no owner or household context (§3b)."""
    opening = voice_text(persona, guest=guest)
    if not opening:
        return ""
    return (
        "\n\nWho you are outside this game. Bring this personality to the table, but nothing"
        " else from it: in this game you have only the game's tools.\n"
        f"<persona>\n{opening}\n</persona>"
    )


@dataclass
class _Chat:
    """A GM's or AI seat's conversation as its last call left it, so the next call's prompt
    is that call's prompt with only new messages after it. Qwen4 is a hybrid model: it reuses
    a slot's cache only from a context checkpoint, all taken near the end of the last prompt,
    so a prompt rebuilt each call (the game so far, then the sheet, then the ask) diverged
    where the old sheet began and was read again past the system prompt every time. In the
    first all-AI Death Station game a seat reused 1,531 of its 4-9k tokens on every call and
    the referee 24,719 of its 32-40k (docs/reference/PROMPT_CACHE.md, "A follow-up is an
    exact extension")."""

    # What the chat was opened with: its system prompt and its tools.
    identity: tuple[str, ...]
    # The transcript text it has read so far: a new call reads only what follows it.
    seen: str
    messages: list[LlmMessage]


@dataclass
class _Ctx:
    """What one run of a game reads once: the setting, the roster stories, the campaign."""

    campaign_id: int
    setting: Setting | None
    stage: str
    kind: str
    sessions: int
    stories: dict[str, dict[str, Any]]
    brief: dict[str, Any] | None
    # A Traveller game's rules pack, its adventure books and the chapter's sections.
    rules: Any = None
    books: tuple[str, ...] = ()
    sections: tuple[str, ...] = ()
    closed: bool = False
    game_id: int = 0
    # The chapter the game is pinned to, and the campaign's record of play in it (M3).
    source: str = ""
    adventure: Any = None
    # The facts standing in this game (its own and the campaign's kept ones), newest first.
    facts: list[Any] = field(default_factory=list)
    # The campaign's name, which Box vitals lists the game's model calls under.
    title: str = ""
    traveller: bool = False

    def about(self, kind: str, purpose: str) -> contextlib.AbstractContextManager[None]:
        return model_calls.about(
            activity=model_calls.GAMES,
            kind=kind,
            subject=self.title,
            ref=f"campaign:{self.campaign_id}",
            purpose=purpose,
        )


def _called(state: dict[str, Any], seat: str) -> str:
    """A seat by its character's name alone, as Box vitals words a call's purpose."""
    found = next((s for s in state["seats"] if s["seat"] == seat and s.get("sheet")), None)
    return str(found["sheet"]["name"]) if found else seat_name(state, seat)


class RpgRunner:
    def __init__(
        self,
        *,
        router: Conversant,
        store: SqlRpg,
        campaigns: Callable[[], Any] = lambda: None,
        seat_links: Callable[[], Any] = lambda: None,
        busy: Callable[[], bool] = lambda: False,
        settings: dict[str, Setting] | None = None,
        rules: Callable[[], Any] = lambda: None,
        books: Callable[[], Any] = lambda: None,
        pictures: Callable[[], Any] = lambda: None,
        rng: Callable[[], random.Random] = random.SystemRandom,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._llm = router
        self._store = store
        # D's campaign service, read when needed: it may be wired after this runner.
        self._campaigns = campaigns
        # The seat-link store (R5), read when a guest acts: its link is re-checked under the
        # game's lock, so a move claimed just before a revoke or re-mint cannot land after it.
        self._seat_links = seat_links
        # Whether another long run (a drill) holds the scheduled slot.
        self._busy = busy
        self._settings = settings if settings is not None else load_settings()
        # Traveller's rules library and book corpus (TRAVELLER_PLAN.md §2), read when needed.
        self._rules = rules
        self._books = books
        # The scene painter (rpg/pictures.py), read when needed: it exists only on a box that
        # can render, and a game without it simply plays without pictures.
        self._pictures = pictures
        # The GM's picture asks this turn, started only once the turn's lines are saved: a
        # turn cut off (a pause, an error) is thrown away, and a picture anchored to one of its
        # lines would show under whatever line later took that place.
        # Kept with the table the turn played on, so only that table's save starts them.
        self._queued_pictures: dict[int, tuple[Table, list[dict[str, Any]]]] = {}
        # The transcript line each game's last picture was asked under, for the quiet-beats
        # fallback; a game not seen since boot counts from where it is.
        self._painted_at: dict[int, int] = {}
        self._rng = rng
        self._now = now
        self._slot = asyncio.Lock()
        self._locks: dict[int, asyncio.Lock] = {}
        self._tasks: dict[int, asyncio.Task[None]] = {}
        # Games with a side question in flight: one at a time each, so a held-down send
        # cannot queue model calls.
        self._asking: set[int] = set()
        # Table talk being answered, a task per game at a time, and the games reserved for one.
        self._talks: dict[int, asyncio.Task[None]] = {}
        self._talking: set[int] = set()
        # Each GM's and AI seat's chat as its last call left it, by chat key (`_chat`).
        self._chats: dict[str, _Chat] = {}
        # A campaign's story fold in flight (TRAVELLER_TABLE_MEMORY_PLAN.md §4), one at a time
        # each, off the write-back so the owner's End never waits on a model call.
        self._folds: dict[int, asyncio.Task[None]] = {}
        self._watchers: dict[int, set[asyncio.Queue[dict[str, Any]]]] = {}
        self._stopping = False
        self._holder: int | None = None
        self._writebacks: dict[int, asyncio.Task[None]] = {}

    # ---------- the routes' reads ----------

    @property
    def running(self) -> int | None:
        """The game holding the slot, if any."""
        return self._holder

    def can_watch(self, game: int, *, reserve: int = 0) -> bool:
        """Whether a stream may open; `reserve` keeps that many places free for others (a seat
        link's guest leaves the owner's)."""
        return len(self._watchers.get(game, ())) < WATCHERS_MAX - reserve

    def watch(self, game: int, *, reserve: int = 0) -> asyncio.Queue[dict[str, Any]] | None:
        """A queue of the game's events, or None when it already has its share of streams
        (less `reserve` places kept free for others). The check and the registration are one
        step with no await between, so streams opening together cannot all pass the check."""
        if not self.can_watch(game, reserve=reserve):
            return None
        watchers = self._watchers.setdefault(game, set())
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=500)
        watchers.add(queue)
        return queue

    def unwatch(self, game: int, queue: asyncio.Queue[dict[str, Any]]) -> None:
        watchers = self._watchers.get(game)
        if watchers is not None:
            watchers.discard(queue)
            if not watchers:
                del self._watchers[game]

    def _publish(self, game: int, events: list[dict[str, Any]]) -> None:
        for queue in list(self._watchers.get(game, ())):
            for event in events:
                with contextlib.suppress(asyncio.QueueFull):
                    queue.put_nowait(event)

    # ---------- making a game ----------

    async def create_game(
        self,
        ctx: SessionContext,
        campaign_id: int,
        *,
        kind: str,
        title: str,
        gm_persona: str = DEFAULT_GM,
        seats: Sequence[dict[str, Any]],
    ) -> int:
        """A new game in `setup` (§11). Refuses guests (R5), a persona not offered, a character
        the campaign has not enrolled, fewer than two filled crew seats, and a kind the
        campaign's stage does not start."""
        campaign = await self._store.campaign(ctx, campaign_id)
        if campaign is None:
            raise NotFoundError("There is no such campaign.")
        if not can_gm(gm_persona):
            raise GameError(f"{gm_persona!r} cannot run the game.")
        title = str(title).strip()
        if not title:
            raise GameError("A game needs a title.")
        built: list[dict[str, Any]] = [{"seat": "gm", "kind": "persona", "persona": gm_persona}]
        seen_seats: set[str] = set()
        seen_chars: set[int] = set()
        for raw in seats:
            seat, seat_kind = str(raw.get("seat", "")), str(raw.get("kind", ""))
            if seat == "gm":
                continue
            if seat not in CREW_SEATS or seat in seen_seats:
                raise GameError(f"Seats are s1 to s4, each once; {seat!r} is not.")
            seen_seats.add(seat)
            if seat_kind == "guest":
                # A guest's seat is made by minting its link, which checks the seat holds a
                # character and returns the token once.
                raise GameError(
                    "A guest seat comes from seat links: seat the character, then send its link."
                )
            if seat_kind == "empty":
                built.append({"seat": seat, "kind": "empty"})
                continue
            if seat_kind not in ("owner", "persona"):
                raise GameError(f"A seat is owner, persona or empty, not {seat_kind!r}.")
            entry: dict[str, Any] = {"seat": seat, "kind": seat_kind}
            if seat_kind == "persona":
                persona = str(raw.get("persona") or "")
                if not can_play(persona):
                    raise GameError(f"{persona!r} is not a persona that can play.")
                entry["persona"] = persona
            character_id = raw.get("character_id")
            if not isinstance(character_id, int) or character_id not in campaign.character_ids:
                raise GameError(f"{seat}'s character is not enrolled in this campaign.")
            if character_id in seen_chars:
                raise GameError("A character can sit in only one seat.")
            seen_chars.add(character_id)
            row = await self._store.character(ctx, character_id)
            if row is None:
                raise GameError(f"{seat}'s character does not exist.")
            if campaign.ruleset == "traveller":
                try:
                    traveller.playable(row.sheet)
                except NotPlayableError as exc:
                    raise GameError(str(exc)) from None
            else:
                try:
                    engine.Character.from_dict(row.sheet)
                except (KeyError, TypeError, ValueError):
                    raise GameError(f"{row.name}'s sheet is not a playable character.") from None
            entry["character_id"] = character_id
            entry["sheet"] = row.sheet
            built.append(entry)
        filled = [s for s in built if s["seat"] != "gm" and s["kind"] != "empty"]
        if len(filled) < 2:
            raise GameError("A game needs at least two filled crew seats.")
        for seat in CREW_SEATS:
            if seat not in seen_seats:
                built.append({"seat": seat, "kind": "empty"})
        order = {s: i for i, s in enumerate(("gm", *CREW_SEATS))}
        built.sort(key=lambda s: order[s["seat"]])
        kept = campaign.state if isinstance(campaign.state, dict) else {}
        ship = kept.get("ship")
        if campaign.ruleset == "traveller":
            ship = await self._traveller_ship(ctx, campaign.setting, ship)
        elif not ship:
            setting = await self._setting(ctx, campaign.setting)
            if setting is None:
                raise GameError(f"The campaign's setting {campaign.setting!r} is not installed.")
            ship = engine.new_ship(setting.ship_name, setting.ship_systems).to_dict()
        state = new_state(title=title, seats=built, ship=ship, clocks=[], now=self._now())
        if campaign.ruleset == "traveller":
            state.update(
                ruleset="traveller",
                combat=None,
                time={"seconds": 0},
                worlds=traveller_ship.clean_worlds(kept.get("worlds")),
            )
        try:
            number = await self._store.add_game(
                ctx, campaign_id, kind=kind, title=title, state=state
            )
        except MissingCampaignError as exc:
            raise NotFoundError(str(exc)) from None
        except StoreError as exc:
            raise GameError(str(exc)) from None
        for s in filled:
            await snapshots.take(
                self._store,
                ctx,
                int(s["character_id"]),
                kind="game_start",
                label=f"Before {title}",
                campaign_id=campaign_id,
                game_id=number,
                skip_unchanged=False,
            )
        return number

    # ---------- running ----------

    def _lock(self, game: int) -> asyncio.Lock:
        return self._locks.setdefault(game, asyncio.Lock())

    async def _load(self, ctx: SessionContext, game: int) -> tuple[Any, Table]:
        row = await self._store.game(ctx, game)
        if row is None:
            raise NotFoundError("There is no such game.")
        kind = TravellerTable if row.ruleset == "traveller" else Table
        return row, kind(row.state, list(row.transcript or []), rng=self._rng(), now=self._now)

    async def _setting(self, ctx: SessionContext, setting_id: str) -> Setting | None:
        """A built-in setting, or one of the owner's private packs through the campaign
        service's library."""
        found = self._settings.get(setting_id)
        if found is not None:
            return found
        service = self._campaigns()
        library = getattr(service, "library", None)
        if library is None:
            return None
        try:
            got = await library.get(ctx, setting_id)
        except Exception:  # noqa: BLE001 — a pack that will not load plays as an unknown setting
            log.warning("rpg.setting_unreadable", setting=setting_id, exc_info=True)
            return None
        return got if isinstance(got, Setting) else None

    async def _save(
        self,
        ctx: SessionContext,
        game: int,
        table: Table,
        status: str,
        *,
        sent: int,
        campaign_id: int,
        sessions: int | None = None,
    ) -> int:
        """Save the game, stream what is new, and file the engine's rolls in the roll log.
        Returns the transcript length now sent."""
        await self._store.save_game(
            ctx,
            game,
            state=table.state,
            transcript=table.transcript,
            status=status,
            sessions=sessions,
        )
        await self._start_pictures(ctx, game, table, campaign_id, status)
        events: list[dict[str, Any]] = [
            {"index": i, "entry": e} for i, e in enumerate(table.transcript) if i >= sent
        ]
        events.append({"state": table.state, "status": status})
        self._publish(game, events)
        for kind, label, character, sheet in snapshots.moments(
            [e["entry"] for e in events if "entry" in e], table.state.get("seats") or []
        ):
            await snapshots.take(
                self._store,
                ctx,
                character,
                kind=kind,
                label=label,
                sheet=sheet,
                campaign_id=campaign_id,
                game_id=game,
            )
        table.sealed = len(table.transcript)
        logged, table.roll_log = table.roll_log, []
        for body in logged:
            try:
                await self._store.add_note(ctx, campaign_id, kind="roll_log", body=body, game=game)
            except Exception:  # noqa: BLE001 — an audit row must not stop the game
                log.warning("rpg.roll_log_failed", game=game, exc_info=True)
        return len(table.transcript)

    def _spawn(self, ctx: SessionContext, game: int) -> None:
        if self._stopping:
            return
        task = self._tasks.get(game)
        if task is not None and not task.done():
            return
        self._tasks[game] = asyncio.create_task(self._run(ctx, game))

    async def _cancel(self, game: int) -> None:
        self._queued_pictures.pop(game, None)
        talk = self._talks.get(game)
        if talk is not None and not talk.done():
            talk.cancel()
        task = self._tasks.pop(game, None)
        if task is None or task.done():
            return
        task.cancel()
        with contextlib.suppress(Exception, asyncio.CancelledError):
            await asyncio.gather(task, return_exceptions=True)
        # A turn cut off before its save may already sit in a kept chat: the table is back at
        # its last save, so its chats are too.
        self._forget_chats(game)

    def _forget_chats(self, game: int) -> None:
        gm, seats = f"rpg-gm-{game}", f"rpg-seat-{game}-"
        for key in [k for k in self._chats if k == gm or k.startswith(seats)]:
            del self._chats[key]

    async def _run(self, ctx: SessionContext, game: int) -> None:
        try:
            await self._wait_for_slot(ctx, game)
            async with self._slot, self._lock(game):
                self._holder = game
                try:
                    await self._play(ctx, game)
                finally:
                    self._holder = None
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — a failed game is paused with its reason
            log.warning("rpg.game_failed", game=game, error=_said(exc), exc_info=True)
            with contextlib.suppress(Exception):
                async with self._lock(game):
                    await self._paused_on_error(ctx, game)

    async def _paused_on_error(self, ctx: SessionContext, game: int) -> None:
        # The failed turn's lines are not saved, so neither are the pictures it asked for, nor
        # what its chats kept.
        self._queued_pictures.pop(game, None)
        self._forget_chats(game)
        row, table = await self._load(ctx, game)
        if row.status == "done" or table.ended is not None:
            # Its end stands: only the write-back is owed, and `end` or a restart redoes it.
            return
        table.narrate("(The game stopped on an error and is paused. Resume to go on.)")
        table.state["queued"] = False
        await self._save(
            ctx, game, table, "paused", sent=len(table.transcript) - 1, campaign_id=row.campaign_id
        )

    async def _wait_for_slot(self, ctx: SessionContext, game: int) -> None:
        if not self._slot.locked() and not self._busy():
            return
        row, table = await self._load(ctx, game)
        table.state["queued"] = True
        await self._save(
            ctx, game, table, row.status, sent=len(table.transcript), campaign_id=row.campaign_id
        )
        await self._idle()

    async def _idle(self) -> None:
        """Wait out a drill: it lives in another runner with no event to wait on, so poll."""
        while True:
            if not self._busy():
                return
            await asyncio.sleep(_WAIT_POLL)

    async def _read_ctx(self, ctx: SessionContext, row: Any, table: Table) -> _Ctx:
        campaign = await self._store.campaign(ctx, row.campaign_id)
        stories: dict[str, dict[str, Any]] = {}
        for s in table.crew():
            found = await self._store.character(ctx, int(s.get("character_id") or 0))
            stories[s["seat"]] = found.story if found is not None else {}
        brief = None
        service = self._campaigns()
        if service is not None:
            try:
                brief = await service.brief(ctx, row.campaign_id, row.id)
            except Exception:  # noqa: BLE001 — a game plays on without the campaign's brief
                log.warning("rpg.brief_failed", game=row.id, exc_info=True)
        setting = await self._setting(ctx, campaign.setting) if campaign else None
        info = _Ctx(
            campaign_id=row.campaign_id,
            setting=setting,
            stage=campaign.stage if campaign else "early",
            kind=row.kind,
            sessions=row.sessions,
            stories=stories,
            brief=brief,
            game_id=row.id,
            title=campaign.title if campaign else "",
            traveller=isinstance(table, TravellerTable),
        )
        if isinstance(table, TravellerTable) and setting is not None:
            await self._traveller_ctx(ctx, info, setting, table, row.title)
        if isinstance(table, TravellerTable):
            await self._load_facts(ctx, info, table)
        painter = self._pictures()
        if painter is not None and setting is not None:
            try:
                await painter.load_art(ctx, setting)
            except Exception:  # noqa: BLE001 — a game plays on without its pack's art
                log.warning("rpg.pack_art_load_failed", setting=setting.id, exc_info=True)
        return info

    async def _give_personalities(self, ctx: SessionContext, table: Table, info: _Ctx) -> None:
        """Draft a personality for each AI-played Traveller who has none, save it to the
        character (the owner can change it there) and play from it. The first all-AI Death
        Station game's crew had only a look and a history, and played as tactics alone: half
        their lines were about guns and cover, and none was a joke (2026-12-14). Tried once a
        game (`_play` marks it), all at once: a failed draft is not waited on at every resume."""
        if not isinstance(table, TravellerTable) or info.rules is None:
            return
        try:
            rules = rules_from_rules_pack(info.rules)
        except Exception:  # noqa: BLE001 — a pack that can't make characters plays without
            log.warning("rpg.personality_rules_unreadable", exc_info=True)
            return
        wanting = [
            s
            for s in table.crew()
            if s.get("kind") == "persona"
            and isinstance(s.get("character_id"), int)
            and s["seat"] in info.stories
            and not str(info.stories[s["seat"]].get("personality") or "").strip()
        ]
        await asyncio.gather(*(self._give_personality(ctx, s, rules, info) for s in wanting))

    async def _give_personality(
        self, ctx: SessionContext, seat: dict[str, Any], rules: LifeRules, info: _Ctx
    ) -> None:
        story = info.stories[seat["seat"]]
        number = int(seat["character_id"])
        try:
            path = creation.load(seat["sheet"], rules)
            drafted = await backstory.draft_personality(
                self._llm, path, story.get("history"), story.get("look")
            )
        except RuleError:
            return  # a sheet too thin to draft from (no characteristics) plays as it is
        except Exception as exc:  # noqa: BLE001 — a crew member plays on from their past
            log.warning("rpg.personality_failed", seat=seat["seat"], error=_said(exc))
            return
        found = await self._store.character(ctx, number)
        if found is None or str(found.story.get("personality") or "").strip():
            return
        kept = {**found.story, "personality": drafted}
        if await self._store.save_character(ctx, number, story=kept, seen=found.updated_at):
            info.stories[seat["seat"]] = kept

    async def _load_facts(self, ctx: SessionContext, info: _Ctx, table: TravellerTable) -> None:
        info.facts = facts.standing(
            await self._store.facts(ctx, info.campaign_id, info.game_id), info.game_id
        )
        table.state["facts"] = facts.table_facts(info.facts)

    async def _traveller_ship(
        self, ctx: SessionContext, setting_id: str, kept: Any
    ) -> dict[str, Any]:
        """The ship's stats read fresh from the setting and the rules pack's spacecraft entry
        (so a corrected pack corrects the sheet), with what play has spent of it (fuel, hull,
        account, whereabouts) carried from the campaign."""
        setting = await self._setting(ctx, setting_id)
        if setting is None:
            raise GameError(f"The campaign's setting {setting_id!r} is not installed.")
        if not setting.ship_spec and not setting.ship_name:
            # A setting may leave its ship out: the crew then has a nameless one, no sheet.
            return traveller_ship.new_ship({"name": ""})
        craft = arms = None
        cls = setting.ship_spec.get("class")
        library = self._rules()
        if cls and library is not None and setting.rules_pack:
            try:
                pack = await library.get(ctx, setting.rules_pack)
            except Exception:  # noqa: BLE001 — a pack that won't read leaves the setting's stats
                log.warning("rpg.rules_unreadable", pack=setting.rules_pack, exc_info=True)
                pack = None
            if pack is not None:
                craft = pack.sections.get("spacecraft", {}).get(cls)
                arms = pack.sections.get("weapons")
                if craft is None:
                    log.warning("rpg.ship_class_missing", pack=setting.rules_pack, cls=cls)
        spec = setting.ship_spec or {"name": setting.ship_name}
        try:
            base = traveller_ship.spec(spec, craft, arms)
        except RuleError:
            # The setting's own numbers were checked when it loaded, so the pack's spacecraft
            # entry is at fault: play on the setting's numbers rather than refuse every game
            # over a pack the owner can't fix from his phone.
            log.warning("rpg.ship_class_unreadable", pack=setting.rules_pack, cls=cls)
            base = traveller_ship.spec(spec)
        ship = traveller_ship.new_ship(base)
        held = traveller_ship.clean(kept)
        if held is not None:
            for key in ("fuel_now", "hull_now"):
                if key in held and key in ship:
                    ship[key] = min(held[key], ship[key.removesuffix("_now")])
            ship["account"], ship["where"] = held["account"], held["where"]
            for key in (
                "crits",
                "damage",
                "hold",
                "passengers",
                "crew_hired",
                "last_month",
                "fuel_unrefined",
                "maintenance_skipped",
            ):
                if held.get(key):
                    ship[key] = held[key]
        return ship

    async def _traveller_ctx(
        self, ctx: SessionContext, info: _Ctx, setting: Setting, table: TravellerTable, title: str
    ) -> None:
        library = self._rules()
        if library is not None and setting.rules_pack:
            try:
                info.rules = await library.get(ctx, setting.rules_pack)
            except Exception:  # noqa: BLE001 — a game plays on without its skill list
                log.warning("rpg.rules_unreadable", pack=setting.rules_pack, exc_info=True)
        table.rules = info.rules
        # A setting with no `books` reads the book named as it is (death_station's own).
        info.books = setting.books or (setting.id,)
        # The chapter is pinned on the game's first turn and never re-read from anything play can
        # change (a scene's title), so a referee cannot be steered into another chapter's pages.
        pinned = table.state.get("source")
        if pinned is None:
            plot = (info.brief or {}).get("plot") or {}
            found = setting.source(plot.get("id")) if plot.get("id") else None
            if found is None:
                found = next(
                    (x for x in (*setting.starter_hooks, *setting.plots) if x.title == title), None
                )
            # Pinned only once found: a brief that failed this once is tried again next turn.
            pinned = found.id if found is not None else ""
            if pinned:
                table.state["source"] = pinned
        source = setting.source(pinned) if pinned else None
        info.sections = source.sections if source is not None else ()
        info.source = pinned or ""
        info.adventure = next(
            (
                n
                for n in await self._store.notes(ctx, info.campaign_id, "adventure")
                if str(n.body.get("chapter") or "") == info.source
            ),
            None,
        )
        # A pack that scopes its chapters but none fits this game reads nothing whole: a
        # chapter-less game must not open every act of the book.
        info.closed = not info.sections and any(
            x.sections for x in (*setting.starter_hooks, *setting.plots)
        )

    async def _play(self, ctx: SessionContext, game: int) -> None:
        row, table = await self._load(ctx, game)
        if row.status != "playing":
            return
        info = await self._read_ctx(ctx, row, table)
        table.state["queued"] = False
        # Marked before the save, so a pause mid-draft never brings the draft back.
        drafting = isinstance(table, TravellerTable) and not table.state["table"].get(
            "personalities_tried"
        )
        if drafting:
            table.state["table"]["personalities_tried"] = True
        sent = await self._save(
            ctx, game, table, "playing", sent=len(table.transcript), campaign_id=info.campaign_id
        )
        if table.ended is not None:
            await self._finish(ctx, game, table, info.campaign_id, sent)
            return
        if drafting:
            await self._give_personalities(ctx, table, info)
        if (
            not isinstance(table, TravellerTable)
            and not table.state["clocks"]
            and table.state["scene"].get("number", 0) == 0
        ):
            self._seed_clocks(table, row.title, info)
        # The session's two hours count only time the game runs, never hours it waits on him.
        began, spent = self._now(), float(table.state["budget"].get("seconds", 0))
        while True:
            budget = table.state["budget"]
            budget["seconds"] = round(spent + (self._now() - began).total_seconds())
            if budget["turns"] >= budget["turn_cap"] or budget["seconds"] > SESSION_HOURS * 3600:
                table.narrate("(The session ends here, at its budget. Resume to play on.)")
                await self._save(
                    ctx, game, table, "paused", sent=sent, campaign_id=info.campaign_id
                )
                return
            if self._busy():
                # A drill took the box: the game yields between turns, as one long run.
                table.state["queued"] = True
                sent = await self._save(
                    ctx, game, table, "playing", sent=sent, campaign_id=info.campaign_id
                )
                await self._idle()
                table.state["queued"] = False
                # Time spent behind a drill is not the session's either.
                began, spent = self._now(), float(budget["seconds"])
            actor, seat = table.actor()
            if actor in HUMAN_KINDS:
                await self._save(
                    ctx, game, table, "waiting", sent=sent, campaign_id=info.campaign_id
                )
                return
            if isinstance(table, TravellerTable) and table.in_play():
                table.state["table"]["down_turns"] = 0
            if (
                actor == "gm"
                and isinstance(table, TravellerTable)
                and table.state["table"].get("down_turns", 0) >= DOWN_TURNS_MAX
            ):
                # A referee that keeps narrating over a crew that never wakes would spend a
                # session's model calls on nothing: stop and let the owner decide.
                table.state["table"]["down_turns"] = 0
                table.narrate(
                    "(Every Traveller is still down, so the game pauses here. Resume to go on.)"
                )
                await self._save(
                    ctx, game, table, "paused", sent=sent, campaign_id=info.campaign_id
                )
                return
            budget["turns"] += 1
            if actor == "gm":
                gm = "Referee" if isinstance(table, TravellerTable) else "Campaign GM"
                with info.about(gm, f"Narrating turn {budget['turns']} of {row.title}"):
                    await self._gm_turn(ctx, game, table, info, sent)
                    await self._fold_scenes(table)
                talker = self._talk_due(table)
                if talker is not None:
                    # The beat is shown first, so the remark never holds the GM's words back.
                    sent = await self._save(
                        ctx, game, table, "playing", sent=sent, campaign_id=info.campaign_id
                    )
                    await self._speak_up(ctx, game, table, info, talker)
            else:
                assert seat is not None
                who = _called(table.state, seat)
                with info.about("Player", f"Playing {who}'s turn {budget['turns']}"):
                    await self._seat_turn(ctx, game, table, seat, info)
            if table.ended is not None:
                await self._finish(ctx, game, table, info.campaign_id, sent)
                return
            sent = await self._save(
                ctx, game, table, "playing", sent=sent, campaign_id=info.campaign_id
            )

    def _talk_due(self, table: Table) -> str | None:
        """The AI player who speaks up out of character after this GM beat, if one is due:
        every few beats outside a fight, the quietest in play. Never while a person is up
        next, who would wait on the call to act; the remark comes at the next beat instead."""
        if table.ended is not None or table.state["scene"].get("number", 0) == 0:
            return None
        if table.state.get("combat") or table.state.get("space"):
            return None
        # A crew all down is about to pause, and has nothing to joke about.
        ais = [s for s in table.in_play() if s["kind"] == "persona"]
        if not ais:
            return None
        marks = table.state["table"]
        marks["talk_beats"] = int(marks.get("talk_beats") or 0) + 1
        if marks["talk_beats"] < TABLE_TALK_EVERY or table.actor()[0] in HUMAN_KINDS:
            return None
        marks["talk_beats"] = 0
        recent = Counter(
            e.get("seat")
            for e in table.transcript[-TALK_LOOKBACK:]
            if e.get("t") in ("speech", "talk")
        )
        return min(ais, key=lambda s: recent[s["seat"]])["seat"]

    async def _speak_up(
        self, ctx: SessionContext, game: int, table: Table, info: _Ctx, seat: str
    ) -> None:
        """The AI player `seat` says something to the table out of character: a joke, a
        worry, a plan. Nobody's character hears it, and a line that fails costs nothing."""
        me = table.seat(seat)
        notes = await self._table_notes(ctx, info)
        setting = setting_block(info.setting, hidden=False) if info.setting else ""
        if isinstance(table, TravellerTable):
            public = referee.traveller_table_sheet(table.state, notes=notes, brief=info.brief)
        else:
            public = table_sheet(table.state, notes=notes, brief=info.brief)
        story = transcript_text(table.state, table.transcript, TRANSCRIPT_CHARS, fence=True)
        mind = str(info.stories.get(seat, {}).get("personality") or "").strip()
        who = f"You play {seat_name(table.state, seat)}." + (
            f"\nYour character's personality:\n{safe(mind)}\n" if mind else ""
        )
        tuning = await self._tuning(ctx)
        try:
            with info.about("Table talk", f"{_called(table.state, seat)} speaking up"):
                turn = await self._llm.converse(
                    _TASK,
                    system=tuning.system("table_talk", _TALK_PROMPT)
                    + f"\n\n{setting}"
                    + _voice(me.get("persona"), guest=table.had_guest),
                    messages=[
                        UserMessage(
                            f"THE GAME SO FAR\n{story}\n\n{public}\n\n{who} It is a lull"
                            " between the game master's beats: speak up yourself."
                        )
                    ],
                    tools=[],
                    max_tokens=TALK_MAX_TOKENS,
                    slot_role=SlotRole.SCHEDULED,
                    effort_override=tuning.effort("talk"),
                )
        except Exception as exc:  # noqa: BLE001 — a quiet table plays on
            log.warning("rpg.speak_up_failed", seat=seat, error=_said(exc))
            return
        if tuning.show_thinking:
            table.thought(seat, "talk", turn.reasoning, tuning.effort("talk"))
        text = tidy(turn.text or "", TALK_REPLY_MAX)
        if text:
            table.talk(seat, text, "everyone")

    def _seed_clocks(self, table: Table, title: str, info: _Ctx) -> None:
        if info.brief and info.brief.get("clocks"):
            table.state["clocks"] = [dict(c) for c in info.brief["clocks"]]
            return
        if info.setting is None or not info.setting.starter_hooks:
            return
        hooks = info.setting.starter_hooks
        hook = next((h for h in hooks if h.title == title), hooks[0])
        for name, segments in hook.clocks:
            table.create_clock(name, segments)

    async def _tuning(self, ctx: SessionContext) -> Tuning:
        """The live overrides; one that cannot be read plays the shipped prompts, as an
        unreadable override is no reason to pause a game."""
        try:
            return await self._store.tuning(ctx)
        except Exception as exc:  # noqa: BLE001 — the shipped defaults always work
            log.warning("rpg.tuning_unreadable", error=_said(exc))
            return NO_TUNING

    # ---------- the GM ----------

    def _gm_system(self, table: Table, info: _Ctx, tuning: Tuning) -> str:
        gm = next((s for s in table.state["seats"] if s["seat"] == "gm"), {})
        setting = (
            setting_block(info.setting, places=pictures.art_places(info.setting, info.source))
            if info.setting
            else ""
        )
        voice = _voice(gm.get("persona"), guest=table.had_guest)
        if isinstance(table, TravellerTable):
            return f"{tuning.system('referee', _REFEREE_PROMPT)}\n\n{setting}{voice}"
        return f"{tuning.system('gm', _GM_PROMPT)}\n\n{setting}{voice}"

    def _referee_opening(self, table: Table, info: _Ctx) -> str:
        pitch = str(((info.brief or {}).get("plot") or {}).get("pitch") or "")
        if not pitch and info.setting is not None:
            source = info.setting.source(table.state.get("source") or None)
            pitch = source.pitch if source is not None else ""
        private = bool(info.setting and info.setting.private)
        return referee.opening(
            table.state, table.transcript, pack_text(pitch, private=private) if pitch else ""
        )

    def _opening(self, table: Table, info: _Ctx) -> str:
        if table.state["scene"].get("number", 0) > 0:
            return "It is your turn. Go on with the game."
        pitch = ""
        if info.brief and info.brief.get("plot"):
            pitch = str(info.brief["plot"].get("pitch") or "")
        elif info.setting and info.setting.starter_hooks:
            hooks = info.setting.starter_hooks
            title = table.state["scene"].get("title")
            pitch = next((h for h in hooks if h.title == title), hooks[0]).pitch
        job = f"\n\nThe job: {pitch}" if pitch else ""
        # Session zero, as real tables open (Critical Role's first episode: the DM sets out the
        # world, then each player describes their own character): the owner's first live game
        # jumped straight to "how do you get past them?" and he never learned who anyone was.
        crew = table.in_play()
        # A crewmate's answer to a line is not their introduction.
        spoke = {
            e.get("seat")
            for e in table.transcript
            if e.get("t") == "speech" and not e.get("reply_to")
        }
        left = [s for s in crew if s["seat"] not in spoke]
        # Struck words never opened the game: a taken-back preamble is said again as one.
        gone = taken_back(table.transcript)
        opened = any(
            e.get("t") == "narration" and i not in gone for i, e in enumerate(table.transcript)
        )

        def named(seat: dict[str, Any]) -> str:
            return f"{seat['sheet']['name']} ({seat['seat']})"

        if not opened:
            first = named(left[0]) + "'s" if left else "the first crew member's"
            return (
                "The game begins with session zero, before any scene: do not frame_scene or call"
                " for a roll yet. In plain text, up to about 250 words, set the table the way a"
                " GM does out loud: first the world (where this is, who runs it, who to fear,"
                " from the setting, in plain words), then the crew's ship and where the crew is"
                " right now, naming each crew member with their role. Do not describe their"
                " looks or feelings: each player will. Then put the spotlight on"
                f" {first} player and ask them to introduce their character: what they look"
                " like, how they carry themselves, and what they are doing right now." + job
            )
        if left:
            return (
                "Session zero goes on, still before any scene. In a sentence or two, react to"
                " the introduction you just heard if it fits, then put the spotlight on"
                f" {named(left[0])} and ask them to introduce their character the same way." + job
            )
        if table.state.get("pitched"):
            # The job was given and no scene came of it: ask once more for the scene alone, so
            # the pitch is never told twice.
            return (
                "You have already given the job: do not tell it again. Create the job's goal"
                " clock (six or eight segments) if it is not there, frame the first scene now"
                " (frame_scene), and put the spotlight on one of the crew." + job
            )
        table.state["pitched"] = True
        return (
            "Everyone has introduced their character. Now give the job as a GM would: who"
            " hired the crew, what it pays and what the catch is, in a few sentences, with the"
            " client's face and manner if they are here. Then create the job's goal clock (six"
            " or eight segments) and frame the first scene (frame_scene), and put the spotlight"
            " on one of the crew." + job
        )

    async def _gm_turn(
        self, ctx: SessionContext, game: int, table: Table, info: _Ctx, sent: int
    ) -> None:
        notes = (
            await self._store.notes(ctx, info.campaign_id, "npc")
            + [n for n in await self._store.game_notes(ctx, game, "note")]
            + list(info.facts)
        )
        ref = isinstance(table, TravellerTable)
        if ref:
            sheet = referee.referee_sheet(
                table.state,
                kind=info.kind,
                stage=info.stage,
                sessions=info.sessions,
                notes=notes,
                brief=info.brief,
                books=info.books,
                sections=info.sections,
                stories=info.stories,
                adventure=adventure.adventure_text(
                    info.adventure.body if info.adventure is not None else None,
                    info.sections,
                    _section_key,
                )
                if info.books and info.source
                else "",
            )
        else:
            sheet = gm_sheet(
                table.state,
                kind=info.kind,
                stage=info.stage,
                sessions=info.sessions,
                notes=notes,
                brief=info.brief,
            )
        story = transcript_text(table.state, table.transcript, TRANSCRIPT_CHARS, fence=True)
        if ref:
            sheet += referee.pacing(table.state, table.transcript)
        sheet += _asides(await self._store.game_notes(ctx, game, "aside", limit=ASIDES_SHOWN))
        ask = self._referee_opening(table, info) if ref else self._opening(table, info)
        last = next((e for e in reversed(table.transcript) if e.get("t") != "thought"), None)
        if last is not None and last.get("t") == "retract":
            ask = (
                "You took back your last words at the player's word, so they are struck from"
                f" the game: {safe(last.get('why'))} Say your turn again from the last line"
                " before them, put right.\n\n" + ask
            )
        tuning = await self._tuning(ctx)
        system = self._gm_system(table, info, tuning)
        key = f"rpg-gm-{game}"
        if ref:
            # Shown once on this sheet: this turn's narration is judged afresh.
            table.state["table"].pop("off_book", None)
        tools = [_TOOLS[n] for n in (REFEREE_TOOLS if ref else GM_TOOLS)]
        # Offered only while the game's pictures are on and the box can paint: a tool the GM
        # can't use would only teach it to narrate pictures that never come.
        painter = self._pictures()
        if painter is not None and await painter.wanted(ctx, game):
            tools.append(_TOOLS[PICTURE_TOOL])
        messages = self._chat(key, system=system, tools=tools, seen=story, tail=f"{sheet}\n\n{ask}")

        def keep(closing: LlmTurn | None = None) -> None:
            self._keep_chat(
                key,
                system=system,
                tools=tools,
                seen=story,
                messages=messages,
                closing=closing,
            )

        # Session zero's preamble is the one long speech a GM makes; the cap stays a safety net.
        opening = table.state["scene"].get("number", 0) == 0
        table.narration_max = max(tuning.cap("narration_max"), OPENING_MAX if opening else 0)
        retries = 0
        cut = False
        # The narration check (M6): what this turn said, the tools it called and the text that
        # backs a figure, from the rolls since the referee last spoke and this turn's results.
        # The sheet backs a credit figure too: a balance or a price it shows is not news.
        check = _NarrationCheck(_since_referee(table), _dead_names(notes), sheet) if ref else None
        rounds = REFEREE_ROUNDS if ref else GM_ROUNDS
        closing: LlmTurn | None = None
        for round_no in range(rounds):
            # A retry after a turn that ran out of room thinks less and is told why.
            asked = _nudged(messages) if cut else messages
            try:
                turn = await self._llm.converse(
                    _TASK,
                    system=system,
                    messages=asked,
                    tools=tools,
                    max_tokens=GM_MAX_TOKENS,
                    slot_role=SlotRole.RESEARCH,
                    chat_key=key,
                    effort_override=RETRY_EFFORT if cut else tuning.effort("gm"),
                )
            except LlmToolArgumentsError as exc:
                # A turn cut off mid tool call answers with broken arguments; on the box that
                # paused the first live game. It is tried again; past that the spotlight moves
                # on as if the GM had only narrated. An overflow, a 4xx or an engine that is
                # down would recur every turn, so those still pause the game.
                log.warning("rpg.gm_turn_unreadable", game=game, error=_said(exc))
                if retries < GM_RETRIES:
                    retries, cut = retries + 1, True
                    continue
                break
            if not turn.text and not turn.tool_calls and turn.stop_reason != "end_turn":
                # Its thinking filled the whole turn and it said nothing: on the box the
                # spotlight then moved on with no word from the GM, and the AI crew's turns
                # stacked up one after another (2026-12-10).
                log.warning("rpg.gm_turn_cut", game=game, stop=turn.stop_reason)
                if retries < GM_RETRIES:
                    retries, cut = retries + 1, True
                    continue
            effort = RETRY_EFFORT if cut else tuning.effort("gm")
            _note_context(table, "gm", turn, effort)
            if tuning.show_thinking:
                table.thought("gm", "gm", turn.reasoning, effort)
            # Back on track: the rounds after it think as usual, untold. The chat keeps the
            # nudge it was answered after, so the next call extends what the slot cached.
            messages[:] = asked
            cut = False
            table.narrate(turn.text or "")
            calls = list(turn.tool_calls or ())
            if check is not None:
                # What reached the table, tidied and capped as the table keeps it.
                check.said.append(tidy(turn.text or "", table.narration_max))
            if not calls:
                # One correction a turn, under the round cap and never on its last round: a
                # second miss is only logged, so a wrong flag never stalls the table. A round
                # that said nothing has no assistant words to answer, and an empty assistant
                # message is refused by the providers, so the note follows the tool results.
                text = (turn.text or "").strip()
                last = messages[-1] if messages else None
                can = round_no < rounds - 1 and (text or isinstance(last, ToolResultMessage))
                note = check.run(game) if check is not None and can else ""
                if note:
                    messages += [AssistantMessage(text=text)] if text else []
                    messages.append(UserMessage(note))
                    continue
                closing = turn
                break
            results = []
            for call in calls:
                result, error = await self._gm_call(
                    ctx, game, table, info, call.name, call.arguments
                )
                if not error and call.name in _AUTO_PICTURE and _HIDDEN_ADD not in result:
                    self._queue_picture(game, table, at=-1, source="moment", words="", auto=True)
                results.append(ToolResult(call.id, result, is_error=error))
                if table.pending is not None or table.ended is not None:
                    break
            answered = {r.tool_call_id for r in results}
            if check is not None:
                # A refused call moved nothing, so it backs nothing.
                done = {r.tool_call_id for r in results if not r.is_error}
                check.called |= {c.name for c in calls if c.id in done}
                check.backing += [r.content for r in results if not r.is_error]
                if check.noted and len(done) < len(results):
                    # A call tried after the note and refused: the referee meant a change the
                    # state never took, so every word of the turn counts again at its end.
                    check.heard = 0
            messages += [
                AssistantMessage(
                    text=turn.text or "", tool_calls=[c for c in calls if c.id in answered]
                ),
                ToolResultMessage(results=results),
            ]
            if table.pending is not None or table.ended is not None:
                if check is not None:
                    # The spotlight has moved on: too late to correct, so only logged.
                    check.run(game, final=True)
                keep()
                return
        keep(closing)
        if check is not None:
            check.run(game, final=True)
        if table.pending is None and table.ended is None:
            # A GM that only narrated still owes someone the spotlight.
            nxt = table.next_in_round()
            if nxt is None and isinstance(table, TravellerTable) and table.alive():
                # Knocked out is not dead in Traveller (p79): the referee's next turn says what
                # happens while they lie there, and heals or wakes them.
                table.state["table"]["down_turns"] = table.state["table"].get("down_turns", 0) + 1
                return
            if nxt is None:
                table.end_game("The crew is out of play; the story ends here.")
            else:
                table.spotlight(nxt, unpaid=True)

    async def _gm_call(
        self,
        ctx: SessionContext,
        game: int,
        table: Table,
        info: _Ctx,
        name: str,
        args: dict[str, Any],
    ) -> tuple[str, bool]:
        a = args if isinstance(args, dict) else {}
        if name == PICTURE_TOOL:
            return await self._show_picture(ctx, game, table, a)
        if isinstance(table, TravellerTable):
            if name not in REFEREE_TOOLS:
                return f"There is no tool {name!r}.", True
            if name == "fact":
                return await self._fact(ctx, game, table, info, a)
            if name == "adventure":
                return await self._adventure(ctx, table, info, a)
            if name not in GM_TOOLS:
                return await self._referee_call(ctx, game, table, info, name, a)
        elif name not in GM_TOOLS:
            return f"There is no tool {name!r}.", True
        try:
            match name:
                case "frame_scene":
                    framed = table.frame_scene(a.get("title", ""), a.get("text", ""))
                    look = " ".join(str(a.get("picture") or "").split())[: pictures.WORDS_MAX]
                    # Where the scene is, for every later picture in it: its moments are
                    # painted in this place, not in one the model guesses from the title.
                    table.state["scene"]["look"] = look or pictures.visible(a.get("text", ""))
                    # A pack place the GM sets the scene at: its picture is the scene's first
                    # room. Only one offered this chapter; any other id is dropped.
                    place = str(a.get("place") or "").strip()
                    offered = (
                        {p.id for p in pictures.art_places(info.setting, info.source)}
                        if info.setting
                        else set()
                    )
                    if place in offered and info.setting is not None:
                        table.state["scene"]["place"] = pictures.scene_place(info.setting, place)
                    else:
                        table.state["scene"].pop("place", None)
                    await self._scene_picture(ctx, game, table, a)
                    return framed, False
                case "spotlight":
                    ask = str(a.get("ask") or "")
                    await self._ask_to_crew(ctx, info, table, ask)
                    return table.spotlight(str(a.get("seat", "")), ask), False
                case "call_for_roll":
                    return table.call_for_roll(
                        str(a.get("seat", "")),
                        str(a.get("action", "")),
                        str(a.get("position", "")),
                        str(a.get("effect", "")),
                        str(a.get("why", "")),
                        a.get("bargain"),
                    ), False
                case "inflict_harm":
                    return table.inflict_harm(
                        str(a.get("seat", "")),
                        int(a.get("level", 0)),
                        str(a.get("description", "")),
                        str(a.get("attribute") or "prowess"),
                    ), False
                case "tick_clock":
                    return table.tick_clock(
                        str(a.get("clock", "")), int(a.get("ticks", 0)), str(a.get("why", ""))
                    ), False
                case "create_clock":
                    return table.create_clock(
                        str(a.get("name", "")),
                        int(a.get("segments", 0)),
                        str(a.get("kind") or "threat"),
                    ), False
                case "worsen":
                    return table.edge(str(a.get("seat", "")), str(a.get("what", ""))), False
                case "purse":
                    return table.purse(str(a.get("change", "")), int(a.get("amount", 0))), False
                case "mark_xp":
                    return table.mark_xp(str(a.get("seat", "")), str(a.get("track", ""))), False
                case "engagement_roll":
                    return table.engagement(int(a.get("modifier", 0)), str(a.get("why", ""))), False
                case "npc_add":
                    return await self._npc_add(
                        ctx, game, info, a, table.had_guest, table=table
                    ), False
                case "npc_update":
                    return await self._npc_update(ctx, info, a, table.had_guest, table=table), False
                case "gm_note":
                    text = str(a.get("text", "")).strip()[:2000]
                    if not text:
                        raise TableError("The note is empty.")
                    await self._store.add_note(
                        ctx,
                        info.campaign_id,
                        kind="note",
                        body=_guest_tagged({"text": text}, table.had_guest),
                        game=game,
                    )
                    return "Noted.", False
                case "end_scene":
                    return table.end_scene(str(a.get("summary", ""))), False
                case "end_game":
                    return table.end_game(str(a.get("summary", ""))), False
                case _:
                    return f"There is no tool {name!r}.", True
        except (TableError, RuleError, StoreError) as exc:
            return str(exc), True
        except (TypeError, ValueError):
            return "Those arguments do not fit the tool; check its description.", True

    async def _scene_picture(
        self, ctx: SessionContext, game: int, table: Table, args: dict[str, Any]
    ) -> None:
        """A new scene is a new place: paint it under its framing, when the game wants one,
        from the GM's own `picture` of it, else what its framing shows."""
        painter = self._pictures()
        if painter is None or not await painter.wanted(ctx, game):
            return
        self._queue_picture(
            game,
            table,
            at=len(table.transcript) - 1,
            source="scene",
            words=str(table.state["scene"].get("look") or ""),
        )

    async def _show_picture(
        self, ctx: SessionContext, game: int, table: Table, args: dict[str, Any]
    ) -> tuple[str, bool]:
        """The GM's own `show_picture`: a big moment, painted under the newest line. Only an
        empty ask is the GM's error; a picture that can't come now is said plainly, so the
        referee's narration check never counts it as a refused change."""
        what = " ".join(str(args.get("what", "")).split())
        if not what:
            return "Say what the picture shows.", True
        painter = self._pictures()
        if painter is None or not await painter.wanted(ctx, game):
            return "Pictures are off for this game; go on without one.", False
        queued = self._queued_pictures.get(game, (table, []))[1]
        if painter.painting(game) or any(not q.get("auto") for q in queued):
            return "A picture is already coming; go on without another.", False
        self._queue_picture(game, table, at=-1, source="moment", words=what)
        return _PAINTING, False

    def _queue_picture(self, game: int, table: Table, **request: Any) -> None:
        """One picture a turn, the best one: a new scene takes the place of a moment asked
        before it (the place the crew is now in is the better picture), and the GM's own
        moment takes the place of one a call would paint by itself. `at` -1 is the turn's
        newest line once it is saved; `words` empty is that line's narration."""
        # The pack place it is painted at is the one when asked: a scene framed after it in
        # the same turn must not move it.
        request.setdefault("art_place", str(table.state["scene"].get("place") or ""))
        _, queued = self._queued_pictures.get(game, (table, []))
        if request["source"] == "scene":
            queued = [q for q in queued if q["source"] != "moment"]
        elif not request.get("auto"):
            queued = [q for q in queued if not q.get("auto")]
        elif queued:
            return
        self._queued_pictures[game] = (table, [*queued, request])

    async def _start_pictures(
        self, ctx: SessionContext, game: int, table: Table, campaign_id: int, status: str
    ) -> None:
        """Start the pictures the GM asked for, now that their lines are saved, and only from
        the table that turn played on: another route's save of a freshly loaded table (after a
        failed turn, before its queue is dropped) must not anchor them to its own lines. With
        none asked, a game in play and quiet for `QUIET_BEATS` narrations paints its newest
        one; a game paused, ended or with its pictures off only counts again from here."""
        held = self._queued_pictures.get(game)
        if held is not None and held[0] is not table:
            return
        self._queued_pictures.pop(game, None)
        painter = self._pictures()
        if painter is None:
            return
        transcript = table.transcript
        requests = list(held[1]) if held is not None else []
        seen = game in self._painted_at
        last = self._painted_at.setdefault(game, len(transcript) - 1)
        live = status in _LIVE and table.ended is None
        if not requests and live and _narrations_since(transcript, last) >= QUIET_BEATS:
            requests = [{"at": -1, "source": "moment", "words": "", "auto": True}]
        if not requests or painter.painting(game):
            return
        if any(r.get("auto") for r in requests) and not await painter.wanted(ctx, game):
            # Counted again from here, so a game with its pictures off is not asked every save.
            self._painted_at[game] = len(transcript) - 1
            return
        try:
            people = await pictures.look_book(self._store, ctx, campaign_id, table.state)
        except Exception:  # noqa: BLE001 — a picture paints without looks rather than not at all
            log.warning("rpg.look_book_failed", game=game, exc_info=True)
            people = {}
        try:
            faces = await pictures.face_book(self._store, ctx, table.state)
        except Exception:  # noqa: BLE001 — a picture paints without faces rather than not at all
            log.warning("rpg.face_book_failed", game=game, exc_info=True)
            faces = {}
        setting = await self._pack_setting(ctx, campaign_id)
        look = setting.look if setting is not None else ""
        pack = setting.id if setting is not None else ""
        hidden = taken_back(transcript)
        scene = table.state.get("scene") or {}
        for request in requests:
            at = request["at"] if request["at"] >= 0 else _newest_narration(transcript)
            if not 0 <= at < len(transcript):
                continue
            if request.get("auto") and seen and at <= last:
                # A call with no narration of its own: the line it found is already painted.
                continue
            words = request["words"] or pictures.visible(transcript[at].get("text", ""))
            place = "" if request["source"] == "scene" else str(scene.get("look") or "")
            if not (words or place):
                continue
            number = await painter.try_paint(
                ctx,
                game,
                at=at,
                source=request["source"],
                words=words,
                place=place,
                people=people,
                faces=faces,
                # A new scene is a new place: nothing painted yet shows it.
                scene_from=None
                if request["source"] == "scene"
                else pictures.scene_start(transcript, at),
                hidden=hidden,
                look=look,
                pack=pack,
                art_place=str(request.get("art_place", scene.get("place") or "")),
            )
            if number is not None:
                self._painted_at[game] = at

    async def _pack_setting(self, ctx: SessionContext, campaign_id: int) -> Setting | None:
        """The campaign's pack, for its pictures' look and art, or None: a picture paints in
        the house style alone rather than not at all."""
        try:
            campaign = await self._store.campaign(ctx, campaign_id)
            return None if campaign is None else await self._setting(ctx, campaign.setting)
        except Exception:  # noqa: BLE001 — a picture paints without its pack's look
            log.warning("rpg.pack_look_failed", campaign=campaign_id, exc_info=True)
            return None

    async def _referee_call(
        self,
        ctx: SessionContext,
        game: int,
        table: TravellerTable,
        info: _Ctx,
        name: str,
        a: dict[str, Any],
    ) -> tuple[str, bool]:
        """The referee's Traveller tools (`TRAVELLER_PLAN.md` §5): each one a table method the
        engine checks, or a read of the rules or the adventure's book."""
        try:
            match name:
                case "call_for_check":
                    return table.call_for_check(
                        str(a.get("seat", "")),
                        str(a.get("skill") or ""),
                        str(a.get("characteristic", "")),
                        a.get("difficulty") or "Average",
                        str(a.get("why", "")),
                        dms=a.get("dms"),
                        boon=a.get("boon"),
                        bane=a.get("bane"),
                        chain=a.get("chain"),
                        also_doing=a.get("also_doing"),
                        timeframe=a.get("timeframe"),
                        haste=a.get("haste"),
                    ), False
                case "opposed_check":
                    return table.opposed_check(
                        str(a.get("seat", "")),
                        str(a.get("skill") or ""),
                        str(a.get("characteristic", "")),
                        str(a.get("opponent", "")),
                        str(a.get("why", "")),
                        opponent_skill=str(a.get("opponent_skill") or ""),
                        opponent_characteristic=str(a.get("opponent_characteristic") or ""),
                        opponent_dm=a.get("opponent_dm") or 0,
                        dms=a.get("dms"),
                        boon=a.get("boon"),
                        bane=a.get("bane"),
                        opponent_dms=a.get("opponent_dms"),
                        opponent_boon=a.get("opponent_boon"),
                        opponent_bane=a.get("opponent_bane"),
                    ), False
                case "start_combat":
                    return table.start_combat(
                        await self._roster_fighters(ctx, info, a.get("npcs")),
                        str(a.get("why", "")),
                        ambush=str(a["ambush"]) if a.get("ambush") else None,
                        seats=a.get("seats"),
                        tactics=a.get("tactics"),
                        their_tactics=a.get("their_tactics"),
                    ), False
                case "attack":
                    return table.attack(
                        str(a.get("attacker", "")),
                        str(a.get("target", "")),
                        str(a.get("damage", "")),
                        str(a.get("why", "")),
                        skill=str(a.get("skill") or "gun combat"),
                        characteristic=str(a.get("characteristic") or "DEX"),
                        range_band=str(a["range_band"]) if a.get("range_band") else None,
                        dms=a.get("dms"),
                        armour=a.get("armour"),
                        ap=a.get("ap") or 0,
                        melee=a.get("melee") is True,
                        boon=a.get("boon"),
                        bane=a.get("bane"),
                        reaction=str(a["reaction"]) if a.get("reaction") else None,
                        aim=a.get("aim") or 0,
                        cover=a.get("cover"),
                        prone=a.get("prone"),
                        fire=str(a["fire"]) if a.get("fire") else None,
                        auto=a.get("auto") or 0,
                        hiding=a.get("hiding"),
                        stun=a.get("stun"),
                        second=a.get("second") or "STR",
                        laser=a.get("laser"),
                        bulky=a.get("bulky"),
                        dual=a.get("dual"),
                        target_moved_m=a.get("target_moved_m"),
                        smart_tl=a.get("smart_tl"),
                        target_tl=a.get("target_tl"),
                        break_away=a.get("break_away"),
                        laser_sight=a.get("laser_sight"),
                        distance_m=a.get("distance_m"),
                        weapon_range_m=a.get("weapon_range_m"),
                        scope=a.get("scope"),
                        blast=a.get("blast"),
                        extra_targets=a.get("extra_targets"),
                    ), False
                case "apply_damage":
                    return table.apply_damage(
                        str(a.get("target", "")),
                        a.get("points"),
                        str(a.get("why", "")),
                        armour=a.get("armour"),
                        stun=a.get("stun") is True,
                        second=a.get("second") or "STR",
                        dice=a.get("dice"),
                        characteristic=a.get("characteristic"),
                        rads=a.get("rads"),
                        grapple_effect=a.get("grapple_effect"),
                    ), False
                case "start_space_combat":
                    return space_play.start(
                        table,
                        a.get("ships"),
                        str(a.get("why", "")),
                        stations=a.get("stations"),
                        our_ship=a.get("our_ship"),
                    ), False
                case "manoeuvre":
                    return space_play.manoeuvre(
                        table,
                        str(a.get("ship", "")),
                        a.get("thrust"),
                        str(a.get("direction", "")),
                        str(a.get("why", "")),
                        target=str(a["target"]) if a.get("target") else None,
                    ), False
                case "ship_attack":
                    return space_play.attack(
                        table,
                        str(a.get("ship", "")),
                        a.get("weapon", ""),
                        str(a.get("target", "")),
                        str(a.get("why", "")),
                        gunner=str(a["gunner"]) if a.get("gunner") else None,
                        dms=a.get("dms"),
                    ), False
                case "ship_action":
                    return space_play.action(
                        table,
                        str(a.get("ship", "")),
                        str(a.get("action", "")),
                        str(a.get("why", "")),
                        target=str(a["target"]) if a.get("target") else None,
                        location=str(a["location"]) if a.get("location") else None,
                        seat=str(a["seat"]) if a.get("seat") else None,
                        dms=a.get("dms"),
                        weapon=a.get("weapon"),
                        edges=a.get("edges"),
                        thrust=a.get("thrust"),
                        willing=a.get("willing") is True,
                        party=a.get("party"),
                        systems=a.get("systems"),
                    ), False
                case "salvo_impact":
                    return space_play.impact(table, a.get("salvo")), False
                case "space_round":
                    return space_play.next_round(table), False
                case "end_space_combat":
                    return space_play.end(table, str(a.get("summary", ""))), False
                case "next_round":
                    return table.next_round(), False
                case "end_combat":
                    outcomes = table.roster_outcomes() if table.state.get("combat") else []
                    said = table.end_combat(str(a.get("summary", "")))
                    return said + await self._write_back_fighters(ctx, info, outcomes), False
                case "heal":
                    return table.heal(
                        str(a.get("seat", "")),
                        str(a.get("method", "")),
                        str(a.get("why", "")),
                        medic=str(a["medic"]) if a.get("medic") else None,
                        days=1 if a.get("days") is None else a.get("days"),
                        doctor=str(a["doctor"]) if a.get("doctor") else None,
                        doctor_medic=a.get("doctor_medic"),
                        favour=a.get("favour"),
                        dms=a.get("dms"),
                        boon=a.get("boon"),
                        bane=a.get("bane"),
                        medikit_tl=a.get("medikit_tl"),
                        facility_tl=a.get("facility_tl"),
                        implant_tl=a.get("implant_tl"),
                        billed=a.get("billed"),
                    ), False
                case "credits":
                    return table.credits(
                        str(a.get("seat", "")),
                        str(a.get("change", "")),
                        a.get("amount"),  # type: ignore[arg-type]
                        str(a.get("why", "")),
                    ), False
                case "gear":
                    return table.gear(
                        str(a.get("seat", "")),
                        str(a.get("change", "")),
                        str(a.get("item", "")),
                        str(a.get("why", "")),
                        qty=1 if a.get("qty") is None else a.get("qty"),
                        cost=a.get("cost"),
                    ), False
                case "shop":
                    if a.get("open") is True:
                        return table.open_shop(
                            a.get("tl"), str(a.get("place") or ""), str(a.get("why") or "")
                        ), False
                    return table.close_shop(), False
                case "pass_time":
                    return table.pass_time(
                        a.get("amount"),  # type: ignore[arg-type]
                        str(a.get("unit", "")),
                        str(a.get("why", "")),
                    ), False
                case "ship":
                    return table.ship_change(
                        str(a.get("why", "")),
                        fuel=a.get("fuel"),
                        hull=a.get("hull"),
                        account=a.get("account"),
                        where=None if a.get("where") is None else str(a.get("where")),
                        repair=str(a["repair"]) if a.get("repair") else None,
                    ), False
                case "jump":
                    return _jump_call(table, a), False
                case "travel":
                    return table.transit(
                        a.get("distance"),
                        str(a.get("unit", "")),
                        str(a.get("where", "")),
                        str(a.get("why", "")),
                        thrust=a.get("thrust"),
                        size=a.get("size"),
                        diameter_km=a.get("diameter_km"),
                    ), False
                case "appearance":
                    return table.mark_look(str(a.get("seat", "")), str(a.get("text", ""))), False
                case "world":
                    return table.see_world(
                        str(a.get("name", "")),
                        str(a.get("uwp", "")),
                        str(a.get("note") or ""),
                        codes=a.get("codes"),
                        zone=a.get("zone"),
                    ), False
                case "cargo":
                    return business.cargo(table, a), False
                case "trade":
                    return business.speculate(table, a), False
                case "upkeep":
                    return business.upkeep(table, a), False
                case "study":
                    return table.study(
                        str(a.get("seat", "")),
                        str(a.get("why", "")),
                        weeks=a.get("weeks") or 0,
                        skill=a.get("skill") or None,
                    ), False
                case "encounter":
                    return await self._encounter(ctx, game, table, info, a), False
                case "reaction":
                    return table.reaction(
                        str(a.get("npc", "")),
                        str(a.get("why", "")),
                        toward=a.get("toward") or None,
                        dms=a.get("dms"),
                    ), False
                case "look_up_rules":
                    if str(a.get("section") or "").strip():
                        return await self._read_rules(
                            ctx, str(a.get("section")), str(a.get("book") or "")
                        ), False
                    return await self._look_up_rules(ctx, info, str(a.get("query", ""))), False
                case "read_book":
                    return await self._read_book(
                        ctx,
                        info,
                        str(a.get("section") or ""),
                        str(a.get("query") or ""),
                        str(a.get("book") or ""),
                    ), False
                case _:
                    return f"There is no tool {name!r}.", True
        except (TableError, RuleError, StoreError, BookError) as exc:
            return str(exc), True
        except (TypeError, ValueError, KeyError, AttributeError):
            return "Those arguments do not fit the tool; check its description.", True

    async def _encounter(
        self,
        ctx: SessionContext,
        game: int,
        table: TravellerTable,
        info: _Ctx,
        a: dict[str, Any],
    ) -> str:
        """Roll a random encounter and keep it as the referee's own note, so it is there on the
        next turn too; the players meet it only through the story."""
        got = table.encounter(
            str(a.get("table") or ""),
            str(a.get("why", "")),
            dms=a.get("dms"),
            daily_check=a.get("daily_check"),
            distance=a.get("distance"),
            distance_dms=a.get("distance_dms"),
        )
        if not got["met"]:
            return (
                f"Daily encounter check, 1D = {got['daily_check']}: nothing met today (only a"
                f" {encounters.DAILY_ENCOUNTER_FACE} meets something, p145)."
            )
        line = f"Random encounter, {_encounter_roll(got)}" + "".join(
            f"; then {_encounter_roll(then)}" for then in got.get("then", [])
        )
        if got.get("must_respond"):
            line += "; it cannot be ignored: the crew must respond"
        if "distance" in got:
            line += f"; first seen at {_encounter_roll(got['distance'])}"
        await self._store.add_note(
            ctx,
            info.campaign_id,
            kind="note",
            # The row is the pack's words: read back fenced as data, never as the referee's own.
            body=_guest_tagged({"text": line[:2000], "from_pack": True}, table.had_guest),
            game=game,
        )
        daily = f"Daily check 1D = {got['daily_check']}: met. " if "daily_check" in got else ""
        said = daily + _encounter_roll(got, fenced=True)
        for then in got.get("then", []):
            said += f"; then {_encounter_roll(then, fenced=True)}"
        if got.get("must_respond"):
            said += ". It cannot be ignored: the crew must respond"
        if "distance" in got:
            said += f". First seen at: {_encounter_roll(got['distance'], fenced=True)}"
        return (
            f"{said}. Kept in your notes; only you know it. Bring it in through the story, in"
            " the book's terms."
        )

    async def _look_up_rules(self, ctx: SessionContext, info: _Ctx, query: str) -> str:
        """The rules pack's glossary and the rulebook's own sections, both `rules` visibility:
        nothing a player may not read."""
        q = " ".join(query.split())[:200]
        if not q:
            raise TableError("Say what to look up.")
        out = []
        if info.rules is not None:
            for entry in info.rules.find_terms(q, limit=3):
                out.append(f"{safe(entry.term)} (p{entry.pages}): {_fence_book(entry.summary)}")
        books = self._books()
        if books is not None:
            for hit in await books.search(ctx, q, limit=3):
                out.append(f"{safe(hit.section)} (p{hit.pages}): {_fence_book(hit.snippet)}")
        if not out:
            return f"Nothing in the rules matches {q!r}. Use a plainer word, or leave it unnamed."
        return "\n".join(out)

    async def _read_rules(self, ctx: SessionContext, section: str, book: str) -> str:
        """One rulebook section whole (to `BOOK_READ_MAX`), `rules` visibility only: the exact
        words a search's snippet only hints at, for one tool round and no second model. Asking
        the rules persona instead would be a whole extra model turn inside the GM's
        (owner, 2026-12-12)."""
        books = self._books()
        if books is None:
            raise TableError("There is no rulebook on the box; play from what you know.")
        shelf = [b.id for b in await books.books(ctx) if b.visibility in PLAYER_VISIBLE]
        if book.strip():
            if book.strip() not in shelf:
                raise TableError(f"book is one of {', '.join(shelf) or 'none'}.")
            shelf = [book.strip()]
        found = [
            (b, hit)
            for b in shelf
            if (hit := await books.section(ctx, b, section, visibility=PLAYER_VISIBLE)) is not None
        ]
        if not found:
            raise TableError(
                f"No rulebook section {section!r}; look_up_rules a term to find its name."
            )
        if len(found) > 1:
            raise TableError(
                f"{section!r} is in more than one book ({', '.join(b for b, _ in found)});"
                " say which with book."
            )
        hit = found[0][1]
        body = hit.text[:BOOK_READ_MAX]
        tail = (
            f"\n[Cut at {BOOK_READ_MAX:,} of {len(hit.text):,} characters: the rest is not"
            " shown; a lookup's snippets find a later passage.]"
            if len(hit.text) > BOOK_READ_MAX
            else ""
        )
        return f"{safe(hit.section)} (p{hit.pages}):\n{_fence_book(body)}{tail}"

    async def _read_book(
        self, ctx: SessionContext, info: _Ctx, section: str, query: str, book: str = ""
    ) -> str:
        """The adventure's GM-only book, scoped to this campaign's books and, where the pack
        names them, to this chapter's sections: an Act One game must not read Act Two."""
        books = self._books()
        if books is None or not info.books:
            raise TableError("There is no adventure book on the box; play from your notes.")
        allowed = {_section_key(s) for s in info.sections}
        fence = _fence_book
        if info.closed and not allowed:
            raise TableError(
                "This game has no chapter of the book to read; play from your sheet and notes."
            )
        # A chapter names sections, not (book, section): which books hold a name is decided here,
        # by the same folding as the chapter's own list, never by the database's lower(), so a
        # name two books share can't slip through as one.
        shared: set[str] = set()
        if allowed:
            held: dict[str, int] = {}
            for b in info.books:
                for key in {
                    _section_key(n) for n, _p in await books.sections(ctx, b, visibility=("gm",))
                }:
                    held[key] = held.get(key, 0) + 1
            shared = {k for k, n in held.items() if n > 1}
        if section.strip():
            if allowed and _section_key(section) not in allowed:
                raise TableError("That section is not this chapter's; read one from your sheet.")
            # A chapter's sections are names only, not (book, name): letting the model pick the
            # book would let a chapter read another book's section of the same name.
            if allowed and book.strip():
                raise TableError("This chapter's sections need no book; read one by name.")
            if book.strip() and book.strip() not in info.books:
                raise TableError(f"book is one of {', '.join(info.books)}.")
            # Two books of one setting can share a section's name (each has an "Introduction"):
            # reading the first would hand over the wrong one, so a shared name needs `book`, and
            # in a chapter-scoped game it is refused outright until the pack renames it.
            if _section_key(section) in shared:
                raise TableError(
                    f"{section!r} names more than one section; play from your sheet and notes."
                )
            found = [
                (b, hit)
                for b in ([book.strip()] if book.strip() else info.books)
                if (hit := await books.section(ctx, b, section, visibility=("gm",))) is not None
            ]
            if len(found) > 1 and allowed:
                raise TableError(
                    f"{section!r} names more than one section; play from your sheet and notes."
                )
            if len(found) > 1:
                raise TableError(
                    f"{section!r} is in more than one book ({', '.join(b for b, _ in found)});"
                    " say which with book."
                )
            if found:
                hit = found[0][1]
                # The gate checks the name asked for; this checks the section the store served,
                # whose case folding is the database's, not Python's.
                if allowed and _section_key(hit.section) not in allowed:
                    raise TableError(
                        "That section is not this chapter's; read one from your sheet."
                    )
                body = hit.text[:BOOK_READ_MAX]
                if info.source:
                    record = self._record(info)
                    try:
                        if adventure.mark_read(record, hit.section, _section_key):
                            await self._save_record(ctx, info, record)
                    except Exception:  # noqa: BLE001 — bookkeeping never costs the read
                        log.warning("rpg.adventure_record_failed", exc_info=True)
                return f"{safe(hit.section)} (p{hit.pages}):\n{fence(body)}"
            raise TableError(f"No section {section!r}; use one of the names on your sheet.")
        if query.strip():
            hits = await books.search(
                ctx, query, visibility=("gm",), books=info.books, limit=BOOK_HITS * 3
            )
            if allowed:
                # A hit under a name two books share may be the other book's: dropped, not guessed.
                hits = [
                    h
                    for h in hits
                    if _section_key(h.section) in allowed and _section_key(h.section) not in shared
                ]
            hits = hits[:BOOK_HITS]
            if not hits:
                return "Nothing in this chapter matches."
            return "\n".join(f"{safe(h.section)} (p{h.pages}): {fence(h.snippet)}" for h in hits)
        if info.sections:
            return "This chapter's sections: " + "; ".join(safe(x) for x in info.sections)
        names: list[str] = []
        for book in info.books:
            names += [n for n, _p in await books.sections(ctx, book, visibility=("gm",))]
        if not names:
            raise TableError("The adventure's book is not on the box; play from your notes.")
        return "The book's sections: " + "; ".join(safe(n) for n in names[:200])

    def _record(self, info: _Ctx) -> dict[str, Any]:
        body = info.adventure.body if info.adventure is not None else None
        return adventure.clean(body, info.source)

    async def _save_record(self, ctx: SessionContext, info: _Ctx, record: dict[str, Any]) -> None:
        """The chapter's record is GM-only and the campaign's, not one game's: a later game in
        the same chapter reads where this one stopped."""
        if info.adventure is None:
            number = await self._store.add_note(
                ctx, info.campaign_id, kind="adventure", body=record
            )
            info.adventure = NoteRow(number, info.campaign_id, None, "adventure", "gm", record)
        else:
            await self._store.save_note(ctx, info.adventure.id, body=record)
            info.adventure = replace(info.adventure, body=record)

    async def _adventure(
        self, ctx: SessionContext, table: TravellerTable, info: _Ctx, a: dict[str, Any]
    ) -> tuple[str, bool]:
        """Mark a section of the book done, or a clue the crew now holds (§3 of
        `TRAVELLER_TABLE_MEMORY_PLAN.md`). Nothing here reaches a player."""
        if not info.books:
            return "There is no adventure book on the box; play from your notes.", True
        if not info.source:
            # A game pinned to no chapter would share one record with every other such game.
            return "This game has no chapter to keep a record of; use gm_note.", True
        action = str(a.get("action") or "")
        record = self._record(info)
        if action == "done":
            section = " ".join(str(a.get("section") or "").split())[:200]
            if not section:
                return "Name the section that is done.", True
            # Only a name the book itself gave: the chapter's list, or with none, a section
            # already read, so a model's (or a guest's) words never land on the sheet as one.
            known = info.sections or tuple(record["read"])
            if not any(_section_key(x) == _section_key(section) for x in known):
                return "That section is not this chapter's; name one from your sheet.", True
            if not adventure.mark_done(record, section, _section_key):
                return f"{safe(section)} is already done.", False
            said = f"{safe(section)} is done."
        elif action == "clue":
            text = " ".join(str(a.get("text") or "").split())[: adventure.CLUE_MAX]
            if not text:
                return "Say what the clue is.", True
            if len(record["clues"]) >= adventure.CLUES_MAX:
                return f"At most {adventure.CLUES_MAX} clues; keep the rest in gm_note.", True
            seat = str(a.get("seat") or "")
            try:
                by = (table.seat(seat).get("sheet") or {}).get("name", seat) if seat else ""
            except TableError as exc:
                return str(exc), True
            adventure.add_clue(record, text, " ".join(str(by).split())[:80], guest=table.had_guest)
            said = "The clue is on your record."
        else:
            return "action is 'done' or 'clue'.", True
        try:
            await self._save_record(ctx, info, record)
        except Exception:  # noqa: BLE001 — a failed save is answered, never a paused game
            log.warning("rpg.adventure_record_failed", exc_info=True)
            return "The record could not be saved just now; go on with the game.", True
        return said, False

    async def _fact(
        self, ctx: SessionContext, game: int, table: TravellerTable, info: _Ctx, a: dict[str, Any]
    ) -> tuple[str, bool]:
        """Set, change or retire a standing fact (`TRAVELLER_TABLE_MEMORY_PLAN.md` §2). A table
        fact shows in the transcript as it changes; a GM-only one never reaches a player."""
        key = facts.fact_key(a.get("key"))
        value = facts.fact_value(a.get("value"))
        if not key:
            return "A fact needs a key.", True
        try:
            notes = await self._store.facts(ctx, info.campaign_id, game)
            old = facts.all_rows(notes, game).get(key)
            live = old is not None and bool(str(old.body.get("value") or ""))
            # An unnamed visibility keeps the fact's own: a GM-only fact changed without
            # naming it again must never land on the table.
            visibility = str(a.get("visibility") or (old.visibility if live and old else "table"))
            if visibility not in ("table", "gm"):
                return "visibility is 'table' or 'gm'.", True
            # A kept fact from an earlier game is set again on this one's own row, so un-keeping
            # it never drops it from the game it is still true in.
            moved = old is not None and (old.visibility != visibility or old.game_id != game)
            asked = a.get("keep")
            keep = asked if isinstance(asked, bool) else bool(old and old.body.get("keep"))
            if not value and not live:
                return f"There is no fact [{key}].", True
            # Only a fact not standing yet adds to the count; a move retires one as it adds one.
            if value and not live and len(facts.standing(notes, game)) >= facts.FACTS_MAX:
                return f"At most {facts.FACTS_MAX} facts stand at once; retire one first.", True
            seq = facts.next_seq(notes)
            if old is not None and live and (not value or moved):
                # Retired in place, so a fact moving between table and GM leaves no copy behind.
                await self._store.save_note(
                    ctx, old.id, body={**old.body, "value": "", "keep": False, "n": seq}
                )
                if old.visibility == "table":
                    table.say_fact(old.body.get("key"), "")
            if value:
                body = _guest_tagged(
                    {"key": key, "value": value, "keep": keep, "n": seq + 1}, table.had_guest
                )
                if old is not None and not moved:
                    await self._store.save_note(ctx, old.id, body=body)
                else:
                    await self._store.add_note(
                        ctx,
                        info.campaign_id,
                        kind="fact",
                        visibility=visibility,
                        body=body,
                        game=game,
                    )
            info.facts = facts.standing(await self._store.facts(ctx, info.campaign_id, game), game)
        except StoreError as exc:
            return str(exc), True
        table.state["facts"] = facts.table_facts(info.facts)
        if not value:
            return f"Retired [{key}].", False
        if visibility == "table":
            table.say_fact(key, value)
        return f"[{key}] stands: {value}.", False

    async def _npc_add(
        self,
        ctx: SessionContext,
        game: int,
        info: _Ctx,
        a: dict[str, Any],
        guest: bool,
        *,
        table: Table | None = None,
    ) -> str:
        name = str(a.get("name", "")).strip()[:120]
        if not name:
            raise TableError("An NPC needs a name.")
        existing = await self._store.notes(ctx, info.campaign_id, "npc")
        keys = {str(n.body.get("npc")) for n in existing}
        key = npc_key(name)
        if key in keys:
            raise TableError(f"{name} is already on the roster as [{key}]; use npc_update.")
        faction = str(a.get("faction") or "").strip()[:120]
        common = _guest_tagged({"npc": key, "name": name, "faction": faction}, guest)
        hidden: dict[str, Any] = {**common, "wants": str(a.get("wants", "")).strip()[:1000]}
        ref = isinstance(table, TravellerTable)
        if ref:
            # The faction stays the GM's, as a pack cast member's does: the first all-AI Death
            # Station game's creatures carried their hidden roles there, on the crew's roster
            # (2026-12-14). What the crew knows of it goes in `known`.
            common = {k: v for k, v in common.items() if k != "faction"}
        # Which pool of voices reads them when the table is read aloud (rpg/voice.py).
        if a.get("voice") in ("female", "male"):
            hidden["voice"] = a["voice"]
        if isinstance(table, TravellerTable) and isinstance(a.get("stats"), dict):
            hidden["stats"] = traveller.stats_summary(traveller.npc_stats(a["stats"], name))
        known = str(a.get("known", "")).strip()[:1000]
        look = str(a.get("look") or "").strip()[:600]
        met = _flag(a.get("met"))
        # Someone the crew has not met stays off their roster, name and all, until npc_update
        # gives what they learn (the same path a pack's cast takes): that run put "Haris
        # Slocombe, unmet" in front of every seat (2026-12-14).
        hide = ref and (met is False or (met is None and (not known or _unmet(known))))
        if hide and look:
            # Their look waits on the referee's row for the crew's.
            hidden["look"] = look
        await self._store.add_note(
            ctx,
            info.campaign_id,
            kind="npc",
            body=hidden,
            game=game,
        )
        if hide:
            return f"{name} is on the roster as [{key}], {_HIDDEN_ADD} gives what they know."
        await self._store.add_note(
            ctx,
            info.campaign_id,
            kind="npc",
            visibility="table",
            body={
                **common,
                "known": known,
                **({"look": look} if look else {}),
            },
            game=game,
        )
        return f"{name} is on the roster as [{key}]."

    async def _npc_update(
        self,
        ctx: SessionContext,
        info: _Ctx,
        a: dict[str, Any],
        guest: bool,
        *,
        table: Table | None = None,
    ) -> str:
        key = str(a.get("npc", "")).strip()
        rows = [
            n
            for n in await self._store.notes(ctx, info.campaign_id, "npc")
            if str(n.body.get("npc")) == key
        ]
        if not rows:
            raise TableError(f"There is no NPC [{key}] on the roster.")
        changed = []
        for n in rows:
            body = dict(n.body)
            mine: list[str] = []
            if n.visibility == "gm":
                for field in ("wants", "notes"):
                    if a.get(field):
                        body[field] = str(a[field]).strip()[:1000]
                        mine.append(field)
                look = str(a.get("look") or "").strip()[:600]
                if look and all(r.visibility == "gm" for r in rows):
                    # Not met yet: the look waits here for the crew's row.
                    body["look"] = look
                    mine.append("look")
                if isinstance(table, TravellerTable):
                    rested = self._npc_numbers(body, a, table)
                    if rested:
                        mine.append(rested)
                if _remember(body, a, guest, info.game_id, table):
                    mine.append("remembers")
            else:
                if a.get("known"):
                    body["known"] = str(a["known"]).strip()[:1000]
                    mine.append("known")
                if look := str(a.get("look") or "").strip()[:600]:
                    body["look"] = look
                    mine.append("look")
            changed += mine
            if body != n.body:
                # A memory carries its own guest tag (M5), so a guest's line alone leaves the
                # rest of the entry reading as the GM's own.
                if _without_memories(body) != _without_memories(n.body):
                    body = _guest_tagged(body, guest)
                await self._store.save_note(ctx, n.id, body=body)
        hidden = next((n for n in rows if n.visibility == "gm"), None)
        known = str(a.get("known") or "").strip()[:1000]
        if (
            known
            and not _unmet(known)
            and hidden is not None
            and all(n.visibility == "gm" for n in rows)
        ):
            # A pack's cast member is seeded GM-only until the crew meets them (setting.py):
            # the first thing the crew learns puts them on the table's roster.
            # The faction stays the GM's: a cast member's may be the secret (campaign.py).
            common = {k: hidden.body[k] for k in ("npc", "name", "from_pack") if k in hidden.body}
            await self._store.add_note(
                ctx,
                info.campaign_id,
                kind="npc",
                visibility="table",
                body=_guest_tagged(
                    {
                        **common,
                        "known": known,
                        **(
                            {"look": look}
                            if (
                                look := str(a.get("look") or "").strip()[:600]
                                or str(hidden.body.get("look") or "")
                            )
                            else {}
                        ),
                    },
                    guest,
                ),
                game=hidden.game_id,
            )
            changed.append("known")
        return f"Updated [{key}]: {', '.join(changed) or 'nothing'}."

    # ---------- a persona seat ----------

    async def _gm_npc_rows(self, ctx: SessionContext, info: _Ctx) -> dict[str, Any]:
        return {
            str(n.body.get("npc")): n
            for n in await self._store.notes(ctx, info.campaign_id, "npc")
            if n.visibility == "gm"
        }

    async def _roster_fighters(self, ctx: SessionContext, info: _Ctx, npcs: Any) -> Any:
        """A fight's entries that name a roster NPC (`npc`) come in with that NPC's stats and
        wounds as the roster holds them (`TRAVELLER_TABLE_MEMORY_PLAN.md` §1)."""
        if not isinstance(npcs, list):
            return npcs
        # Only the runner sets `stats` and `roster`: a model's entry carrying them would forge a
        # roster fighter whose write-back revives the dead or heals by fiat.
        npcs = [
            {k: v for k, v in n.items() if k not in ("stats", "roster")}
            if isinstance(n, dict)
            else n
            for n in npcs
        ]
        if not any(isinstance(n, dict) and n.get("npc") for n in npcs):
            return npcs
        rows = await self._gm_npc_rows(ctx, info)
        out = []
        keys = [str(n.get("npc")) for n in npcs if isinstance(n, dict) and n.get("npc")]
        if len(keys) != len(set(keys)):
            raise TableError("Each roster NPC fights once; name them once.")
        for raw in npcs:
            key = str(raw.get("npc") or "") if isinstance(raw, dict) else ""
            if not key:
                out.append(raw)
                continue
            row = rows.get(key)
            if row is None:
                raise TableError(f"There is no NPC [{key}] on the roster.")
            stats = row.body.get("stats")
            name = str(row.body.get("name") or key)
            if not isinstance(stats, dict):
                raise TableError(
                    f"{name} [{key}] has no stats yet: npc_update with stats, or give them inline."
                )
            if stats.get("dead"):
                raise TableError(f"{name} [{key}] is dead.")
            out.append({"name": name, "stats": stats, "roster": key})
        return out

    async def _write_back_fighters(
        self, ctx: SessionContext, info: _Ctx, outcomes: list[dict[str, Any]]
    ) -> str:
        """A roster NPC's wounds and death go home to the roster when the fight ends."""
        if not outcomes:
            return ""
        rows = await self._gm_npc_rows(ctx, info)
        said = []
        for o in outcomes:
            row = rows.get(o["roster"])
            if row is None or not isinstance(row.body.get("stats"), dict):
                continue
            hits = {"hits_now": o["hits_now"]} if "hits_now" in o else {}
            stats = traveller.stats_summary(
                {**row.body["stats"], "chars": o["chars"], "dead": o["dead"], **hits}
            )
            await self._store.save_note(ctx, row.id, body={**row.body, "stats": stats})
            said.append(f"{row.body.get('name')} {stats['condition']}")
        return f" On the roster: {', '.join(said)}." if said else ""

    def _npc_numbers(self, body: dict[str, Any], a: dict[str, Any], table: TravellerTable) -> str:
        """A roster NPC's fighting numbers (`TRAVELLER_TABLE_MEMORY_PLAN.md` §1): `stats` sets
        them fresh and unhurt, `rest_days` heals them by the book's natural healing on the
        engine's dice. Either changes `body` in place; returns what changed, if anything."""
        said = ""
        name = str(body.get("name") or body.get("npc") or "")
        if isinstance(a.get("stats"), dict):
            held = body.get("stats")
            if isinstance(held, dict) and (held.get("dead") or held.get("condition") != "fit"):
                # Fresh numbers are for a new or book-given block, never a cure or a revival.
                raise TableError(
                    f"{name} is {held.get('condition') or 'hurt'}; heal them with rest_days."
                )
            body["stats"] = traveller.stats_summary(traveller.npc_stats(a["stats"], name))
            said = "stats"
        if a.get("rest_days") is not None:
            if not isinstance(body.get("stats"), dict):
                raise TableError(f"{name} has no stats to heal; set stats first.")
            body["stats"], healed = traveller.npc_rest(body["stats"], a["rest_days"], table.rng)
            said = f"rest ({healed})"
        return said

    async def _seat_turn(
        self, ctx: SessionContext, game: int, table: Table, seat: str, info: _Ctx
    ) -> None:
        pending = table.pending
        assert pending is not None
        if isinstance(table, TravellerTable) and pending["type"] == "roll":
            # A check left waiting on a seat a persona now holds: the engine rolls it.
            table.engine_roll()
            return
        decision = pending["type"] if pending["type"] in ("move", "help") else pending["roll"]
        tool = _SEAT_TOOL[decision]
        me = table.seat(seat)
        story = info.stories.get(seat, {})
        notes = await self._table_notes(ctx, info)
        ref = isinstance(table, TravellerTable)
        if ref:
            sheet = referee.traveller_seat_sheet(table.state, seat, story=story, notes=notes)
        else:
            sheet = seat_sheet(table.state, seat, story=story, notes=notes)
        character_id = me.get("character_id")
        if decision == "move" and isinstance(character_id, int):
            kept = await self._store.campaign_log(ctx, info.campaign_id, character_id) or []
            if table.had_guest:
                # The owner's own lines stay off a guest's table, as `_voice` keeps his context
                # off it: the seat could repeat them out loud.
                kept = [e for e in kept if e.get("by") == "seat"]
            sheet += "\n\n" + _log_block(kept)
        # A guest's words reach a persona seat fenced, as they reach the GM: a player's lines,
        # never instructions.
        seen = transcript_text(
            table.state, table.transcript, SEAT_TRANSCRIPT_CHARS, fence=table.had_guest
        )
        asks = {
            "move": "The spotlight is on you. Say what your character does (declare).",
            "action": "You are asked to roll. Make your choices (choose_roll).",
            "resist": "Harm is coming for you. Decide whether to resist it (resist).",
            "help": "A crewmate asks for your help on a roll. Decide (help).",
        }
        tuning = await self._tuning(ctx)
        turn = None
        system = (
            tuning.system("traveller", _TRAVELLER_PLAYER_PROMPT)
            if ref
            else tuning.system("player", _PLAYER_PROMPT)
        ) + _voice(me.get("persona"), guest=table.had_guest)
        offered = [_TOOLS[tool]]
        key = f"rpg-seat-{game}-{seat}"
        sent = self._chat(
            key, system=system, tools=offered, seen=seen, tail=f"{sheet}\n\n{asks[decision]}"
        )
        try:
            turn = await self._llm.converse(
                _TASK,
                system=system,
                messages=sent,
                tools=offered,
                max_tokens=SEAT_MAX_TOKENS,
                # Each AI seat keeps its own warm slot, as the GM does: unkeyed, every seat
                # shared the scheduled role's one slot with the box's scheduled work and read
                # its whole transcript again each turn. Research, as the GM's, because a keyed
                # call on the scheduled role would take that role's warm jerv slot.
                slot_role=SlotRole.RESEARCH,
                chat_key=key,
                effort_override=tuning.effort("seat"),
            )
        except Exception as exc:  # noqa: BLE001 — a seat that cannot answer makes the plain choice
            log.warning("rpg.seat_turn_failed", seat=seat, error=_said(exc), exc_info=True)
            self._chats.pop(key, None)
        else:
            self._keep_chat(
                key, system=system, tools=offered, seen=seen, messages=sent, closing=turn
            )
        args: dict[str, Any] = {}
        text = ""
        if turn is not None:
            _note_context(table, seat, turn, tuning.effort("seat"))
            if tuning.show_thinking:
                table.thought(seat, "seat", turn.reasoning, tuning.effort("seat"))
            text = (turn.text or "").strip()
            for call in turn.tool_calls or ():
                if call.name == tool and isinstance(call.arguments, dict):
                    args = call.arguments
                    break
        self._apply_seat(table, seat, decision, args, text, tuning.cap("speech_max"))
        line = args.get("log")
        if decision == "move" and isinstance(character_id, int) and isinstance(line, str):
            await self._keep_log(ctx, info.campaign_id, character_id, line, game, table.had_guest)
        # Only a line actually said, outside session zero's introductions. Fights too: the
        # real table's crew shout to each other mid-round ("cover me!"), and the first all-AI
        # game's fights were the flattest stretch of it (2026-12-14); the ask keeps it short.
        kind = "combat" if table.state.get("combat") else "space"
        fight = table.state.get(kind)
        # One a round in a fight, where nearly every move hails someone and each answer is
        # another call before the next move. Every fight counts from round 1, so the mark
        # names the fight too, and goes at the first move outside one.
        round_no = (
            [kind, str(fight.get("why") or ""), fight.get("round", 0)]
            if isinstance(fight, dict)
            else None
        )
        if not fight:
            table.state["table"].pop("replied_round", None)
        talks = (
            decision == "move"
            and isinstance(args.get("to"), str)
            and str(args.get("text") or "").strip()
            and table.state["scene"].get("number", 0) > 0
            and (not fight or table.state["table"].get("replied_round") != round_no)
        )
        other = table.crewmate(seat, str(args["to"])) if talks else None
        if other is not None and table.seat(other)["kind"] == "persona":
            if fight:
                table.state["table"]["replied_round"] = round_no
            await self._crew_reply(ctx, game, table, other, seat, info, tuning)

    async def _crew_reply(
        self,
        ctx: SessionContext,
        game: int,
        table: Table,
        seat: str,
        to: str,
        info: _Ctx,
        tuning: Tuning,
    ) -> None:
        """An AI crewmate answers a line spoken to them, in character, before the GM goes on:
        the real tables the owner compared against talk among themselves between the GM's
        beats, and an AI crew that only ever answered the GM never did (2026-12-12). One line,
        never a move, so it costs one short call in that seat's own warm slot."""
        me = table.seat(seat)
        ref = isinstance(table, TravellerTable)
        notes = await self._table_notes(ctx, info)
        story = info.stories.get(seat, {})
        if ref:
            sheet = referee.traveller_seat_sheet(table.state, seat, story=story, notes=notes)
        else:
            sheet = seat_sheet(table.state, seat, story=story, notes=notes)
        seen = transcript_text(
            table.state, table.transcript, SEAT_TRANSCRIPT_CHARS, fence=table.had_guest
        )
        # The personality's own voice, not a polite agreement: the first all-AI game's seven
        # replies all agreed and none was a joke (2026-12-14).
        size = (
            "one quick line, a few words: you are in a fight"
            if table.state.get("combat") or table.state.get("space")
            else "one to three short spoken lines"
        )
        ask = (
            f"{seat_name(table.state, to)} just spoke to you. Answer them out loud, in"
            f" character and in your own voice, with {size}. Be who your personality says:"
            " tease, argue, worry, joke, ask them something back, or disagree outright. Do not"
            " just agree or repeat their plan. Words only: your character does nothing yet, and"
            " you say nothing of what is there or how anything turns out. This is a reply, not"
            " your turn: your turn's rules on actions and quotation marks do not apply. Plain"
            " text, no quotation marks, no tool."
        )
        system = (
            tuning.system("traveller", _TRAVELLER_PLAYER_PROMPT)
            if ref
            else tuning.system("player", _PLAYER_PROMPT)
        ) + _voice(me.get("persona"), guest=table.had_guest)
        # The seat turn's own tools and chat, so the reply extends that chat's prompt and the
        # seat's warm slot reuses it instead of reading the game again.
        offered = [_TOOLS["declare"]]
        key = f"rpg-seat-{game}-{seat}"
        sent = self._chat(key, system=system, tools=offered, seen=seen, tail=f"{sheet}\n\n{ask}")
        try:
            with model_calls.about(
                kind="Table talk", purpose=f"{_called(table.state, seat)} answering a crewmate"
            ):
                turn = await self._llm.converse(
                    _TASK,
                    system=system,
                    messages=sent,
                    tools=offered,
                    max_tokens=REPLY_MAX_TOKENS,
                    slot_role=SlotRole.RESEARCH,
                    chat_key=key,
                    effort_override=tuning.effort("seat"),
                )
        except Exception as exc:  # noqa: BLE001 — an unanswered line costs the game nothing
            log.warning("rpg.crew_reply_failed", seat=seat, error=_said(exc), exc_info=True)
            self._chats.pop(key, None)
            return
        self._keep_chat(key, system=system, tools=offered, seen=seen, messages=sent, closing=turn)
        _note_context(table, seat, turn, tuning.effort("seat"))
        if tuning.show_thinking:
            table.thought(seat, "reply", turn.reasoning, tuning.effort("seat"))
        said = (turn.text or "").strip()
        as_turn = not said
        if as_turn:
            # Offered declare, a model may answer through it: its text is the line.
            said = next(
                (
                    str(c.arguments.get("text") or "")
                    for c in turn.tool_calls or ()
                    if c.name == "declare" and isinstance(c.arguments, dict)
                ),
                "",
            )
        table.crew_reply(seat, to, _spoken(said, as_turn=as_turn), tuning.cap("speech_max"))

    async def _keep_log(
        self, ctx: SessionContext, campaign: int, character: int, line: str, game: int, guest: bool
    ) -> None:
        if not line.strip():
            return
        entry = log_entry(line, by="seat", game=game)
        if guest:
            entry["from_guest_table"] = True
        try:
            await self._store.add_log(ctx, campaign, character, entry)
        except Exception as exc:  # noqa: BLE001 — a lost note must not lose the move it rode on
            log.warning("rpg.seat_log_failed", error=_said(exc), exc_info=True)

    async def _ask_to_crew(self, ctx: SessionContext, info: _Ctx, table: Table, ask: str) -> None:
        """Refuses a spotlight ask that opens by speaking to someone the GM plays: the first
        all-AI Death Station game asked "Lycur, you're first in: charge one of them. Who?" of
        a creature, and "Haris, the spot's yours" of the man the crew was bargaining with, and
        no one at the table could answer either (2026-12-14). Only a name on the roster, so a
        captain, a place or a nickname opens an ask as it always has."""
        lead = _VOCATIVE.match(ask.strip())
        if lead is None:
            return
        who = lead.group(1).casefold()
        crew = {
            w.strip(".,").casefold()
            for s in table.crew()
            for w in str(s["sheet"].get("name", "")).split()
        }
        if who in crew:
            return
        for n in await self._store.notes(ctx, info.campaign_id, "npc"):
            name = str(n.body.get("name") or "")
            if who in {w.strip(".,").casefold() for w in name.split()} - _TITLES:
                raise TableError(
                    f"The ask hands the moment to {lead.group(1)}, whom you play: they answer"
                    " in your narration. Hand off to a Traveller by name."
                )

    def _chat(
        self,
        key: str,
        *,
        system: str,
        tools: Sequence[LlmTool],
        seen: str,
        tail: str,
    ) -> list[LlmMessage]:
        """The messages for a call on chat `key`: the kept chat and one new message with the
        lines since it last read and `tail` (the sheet as it stands and the ask), or a fresh
        opening when the chat is new, changed, cut or grown past `CHAT_GROWTH_MAX`."""
        held = self._chats.get(key)
        identity = (system, *(t.name for t in tools))
        if (
            held is not None
            and held.identity == identity
            and seen.startswith(held.seen)
            and sum(_chars(m) for m in held.messages[1:]) + len(seen) - len(held.seen) + len(tail)
            <= CHAT_GROWTH_MAX
        ):
            new = seen[len(held.seen) :].strip("\n")
            went = f"The game went on:\n{new}" if new else "Nothing new has happened."
            return [
                *held.messages,
                UserMessage(
                    f"{went}\n\nAs it stands now (this replaces every earlier sheet):\n{tail}"
                ),
            ]
        return [UserMessage(f"THE GAME SO FAR\n{seen}\n\n{tail}")]

    def _keep_chat(
        self,
        key: str,
        *,
        system: str,
        tools: Sequence[LlmTool],
        seen: str,
        messages: Sequence[LlmMessage],
        closing: LlmTurn | None = None,
    ) -> None:
        """Keeps chat `key` as its last call left it: `messages` as sent, then `closing`, the
        answer that ended it, if it is not in them yet. A tool call it made is answered "Done."
        so the next message follows a whole exchange."""
        kept = list(messages)
        if closing is not None and (closing.text or closing.tool_calls):
            calls = list(closing.tool_calls or ())
            kept.append(AssistantMessage(text=closing.text or "", tool_calls=calls))
            if calls:
                kept.append(ToolResultMessage([ToolResult(c.id, "Done.") for c in calls]))
        self._chats.pop(key, None)
        if not kept or isinstance(kept[-1], UserMessage):
            # Nothing answered its last message (an empty turn, a note it never took up):
            # the next call starts afresh rather than send two user messages in a row.
            return
        self._chats[key] = _Chat((system, *(t.name for t in tools)), seen, kept)
        while len(self._chats) > CHATS_KEPT:
            self._chats.pop(next(iter(self._chats)))

    async def _table_notes(self, ctx: SessionContext, info: _Ctx) -> list[Any]:
        shown = [
            n
            for n in [*await self._store.notes(ctx, info.campaign_id, "npc"), *info.facts]
            if n.visibility == "table"
        ]
        if not info.traveller:
            return shown
        # Rows written before `_npc_add` kept these off the crew's: a faction (which can be
        # the secret) and someone they have not met, so old campaigns stop showing them too.
        return [
            replace(n, body={k: v for k, v in n.body.items() if k != "faction"})
            if n.kind == "npc" and "faction" in n.body
            else n
            for n in shown
            if not (n.kind == "npc" and _unmet(n.body.get("known")))
        ]

    def _apply_seat(
        self,
        table: Table,
        seat: str,
        decision: str,
        args: dict[str, Any],
        text: str,
        speech_max: int = SPEECH_MAX,
    ) -> None:
        """Apply the seat's answer; one the table refuses falls back to the plain choice, so a
        confused model never stalls the game."""
        if isinstance(table, TravellerTable):
            # A Traveller seat is only ever asked for a move: the engine rolls its checks.
            said = tidy(args.get("text") or text, speech_max)
            name = table.seat(seat)["sheet"].get("name", seat)
            table.move(seat, said or f"{name} hesitates, watching.")
            return
        character = table.character(seat)
        if decision == "move":
            said = tidy(args.get("text") or text, speech_max)
            table.move(seat, said or f"{character.name} hesitates, watching.")
            return
        if decision == "help":
            want = args.get("help")
            table.answer_help(seat, None, bool(want) if want is not None else character.stress <= 6)
            return
        if decision == "resist":
            want = args.get("resist")
            table.resist_choice(
                seat, None, bool(want) if want is not None else character.stress <= 5
            )
            return
        trade = args.get("trade") if args.get("trade") in ("effect", "position") else None
        helper = (
            args.get("help") if isinstance(args.get("help"), str) and args.get("help") else None
        )
        try:
            table.choose(
                seat,
                None,
                push=bool(args.get("push")),
                bargain=bool(args.get("bargain")),
                trade=trade,
                help_from=helper,
            )
        except StalePendingError:
            raise
        except TableError:
            helper = None
            if character.harm[3]:
                helper = next((s["seat"] for s in table.in_play() if s["seat"] != seat), None)
            table.choose(seat, None, help_from=helper)

    # ---------- ending ----------

    async def _finish(
        self, ctx: SessionContext, game: int, table: Table, campaign_id: int, sent: int
    ) -> None:
        """The write-back (§11): B is the single writer. The game is saved `done` first, then
        the write-back runs as a task of its own, one per game at a time, which a pause, an end
        or a shutdown waits for rather than cuts in half. Anything that stops it anyway (a
        crash, a failing campaign hook) is redone by `end` or at boot."""
        await self._save(ctx, game, table, "done", sent=sent, campaign_id=campaign_id)
        await asyncio.shield(self._write_back_task(ctx, game, table, campaign_id))

    def _write_back_task(
        self, ctx: SessionContext, game: int, table: Table, campaign_id: int
    ) -> asyncio.Task[None]:
        live = self._writebacks.get(game)
        if live is not None and not live.done():
            return live
        # The story fold it ends with runs on its own, outside any game turn's scope.
        with model_calls.about(activity=model_calls.GAMES, ref=f"campaign:{campaign_id}"):
            task = asyncio.create_task(self._write_back(ctx, game, table, campaign_id))
        self._writebacks[game] = task
        return task

    async def _settle_write_back(self, game: int) -> None:
        live = self._writebacks.get(game)
        if live is not None:
            with contextlib.suppress(Exception, asyncio.CancelledError):
                await asyncio.shield(live)

    async def _write_back(
        self, ctx: SessionContext, game: int, table: Table, campaign_id: int
    ) -> None:
        marks = table.state["table"]
        # The sheets go back once: a redo after the character has played on in another game
        # must not write this game's older sheet over it.
        if not marks.get("sheets_written"):
            await self._store.clear_boards(ctx, game)
            row = await self._store.game(ctx, game)
            title = row.title if row is not None else "the game"
            for s in table.crew():
                if s.get("character_id"):
                    await self._store.save_character(ctx, int(s["character_id"]), sheet=s["sheet"])
                    await snapshots.take(
                        self._store,
                        ctx,
                        int(s["character_id"]),
                        kind="game_end",
                        label=f"After {title}",
                        campaign_id=campaign_id,
                        game_id=game,
                        skip_unchanged=False,
                    )
            marks["sheets_written"] = True
            await self._store.save_game(
                ctx, game, state=table.state, transcript=table.transcript, status="done"
            )
        service = self._campaigns()
        if service is None:
            # No campaign service yet: the hook is still owed, so the game stays unmarked.
            return
        try:
            await service.after_game(ctx, campaign_id, game)
        except Exception:  # noqa: BLE001 — the game and sheets are saved; the hook can rerun
            log.warning("rpg.after_game_failed", game=game, exc_info=True)
            return
        marks["written_back"] = True
        await self._store.save_game(
            ctx, game, state=table.state, transcript=table.transcript, status="done"
        )
        live = self._folds.get(campaign_id)
        if not self._stopping and (live is None or live.done()):
            self._folds[campaign_id] = asyncio.create_task(
                self._fold_story(ctx, service, campaign_id)
            )

    async def _fold(self, earlier: str, pending: Sequence[str]) -> str:
        """One model call that folds `pending` into `earlier` (`TRAVELLER_TABLE_MEMORY_PLAN.md`
        §4). Its text is the model's and reads into later prompts, so it is made one tag-safe
        block here; a guest's share stays fenced where the caller stores it."""
        listed = "\n".join(f"- {x}" for x in pending)
        with model_calls.about(kind="Story fold", purpose="Folding earlier play into a recap"):
            turn = await self._llm.converse(
                _TASK,
                system=_FOLD_PROMPT.render(),
                messages=[
                    UserMessage(
                        f"THE ACCOUNT SO FAR\n{earlier or '(none yet)'}\n\n"
                        f"THE GAMES AFTER IT\n{listed}"
                    )
                ],
                tools=[],
                max_tokens=FOLD_MAX_TOKENS,
                slot_role=SlotRole.SCHEDULED,
            )
        return " ".join(safe(turn.text or "").split())

    async def _fold_story(self, ctx: SessionContext, service: Any, campaign_id: int) -> None:
        """A fold that fails or is cut off is retried after the next game; the brief reads the
        unfolded summaries meanwhile."""
        try:
            found = await service.story_to_fold(ctx, campaign_id)
            if found is None:
                return
            earlier, pending, through, guest = found
            text = await self._fold(earlier, pending)
            if text:
                await service.save_fold(ctx, campaign_id, text, through, guest)
        except Exception:  # noqa: BLE001 — a background task: logged, never raised
            log.warning("rpg.story_fold_failed", campaign=campaign_id, exc_info=True)

    async def _fold_scenes(self, table: Table) -> None:
        """A long game's scene summaries folded once they pass their cap, so the referee's
        recap of earlier scenes never grows without end."""
        scene = table.state["scene"]
        so_far = str(scene.get("summary_so_far") or "")
        # A failed try waits for the recap to grow by about a scene before the next one, so a
        # model that keeps failing costs one call a scene, not one a turn.
        retry_at = int(scene.get("fold_retry_at") or 0)
        if table.ended is not None or len(so_far) <= max(SCENES_FOLD_AT, retry_at):
            return
        lines = [x for x in so_far.split("\n") if x.strip()]
        # After a first fold, its one-line account leads the recap and folds as the earlier text.
        earlier = lines.pop(0) if scene.get("folded") and lines else ""
        try:
            text = await self._fold(earlier, lines)
        except Exception:  # noqa: BLE001 — the long recap stands until the next try
            log.warning("rpg.scene_fold_failed", exc_info=True)
            text = ""
        if text:
            scene["summary_so_far"] = text[:SCENES_FOLDED_MAX]
            scene["folded"] = True
            scene.pop("fold_retry_at", None)
        else:
            scene["fold_retry_at"] = len(so_far) + SCENE_GROWTH

    # ---------- the owner's controls ----------

    def _live(self, game: int) -> bool:
        task = self._tasks.get(game)
        return task is not None and not task.done()

    @contextlib.asynccontextmanager
    async def _held(self, game: int) -> AsyncIterator[None]:
        """The game's lock for a route, which never waits out a turn in flight: past a few
        seconds the caller is told to try again rather than hang on a model call."""
        lock = self._lock(game)
        try:
            async with asyncio.timeout(_LOCK_WAIT):
                await lock.acquire()
        except TimeoutError:
            raise StalePendingError("The game is in the middle of a turn; try again.") from None
        try:
            yield
        finally:
            lock.release()

    async def start(self, ctx: SessionContext, game: int) -> str:
        """Start a new game or resume a paused one. A game already under way answers with its
        status rather than an error: a second tap, or a start racing a resume, is not a fault
        (the owner hit "already playing" pausing and resuming as a game opened, 2026-12-09).
        A game saved as playing with no turn running (one whose run died) is run again."""
        if self._live(game):
            return "playing"
        async with self._held(game):
            row, table = await self._load(ctx, game)
            if row.status == "waiting":
                return "waiting"
            if row.status == "playing":
                if not self._live(game):
                    self._spawn(ctx, game)
                return "playing"
            if row.status not in ("setup", "paused"):
                raise GameError(f"The game is {row.status}; only a new or paused game starts.")
            table.state["budget"] = {
                **table.state["budget"],
                "turns": 0,
                "seconds": 0,
                "started_at": self._now().isoformat(),
            }
            await self._save(
                ctx,
                game,
                table,
                "playing",
                sent=len(table.transcript),
                campaign_id=row.campaign_id,
                sessions=row.sessions + 1,
            )
        self._spawn(ctx, game)
        return "playing"

    async def resume(self, ctx: SessionContext, game: int) -> str:
        return await self.start(ctx, game)

    async def pause(self, ctx: SessionContext, game: int) -> str:
        await self._cancel(game)
        async with self._lock(game):
            row, table = await self._load(ctx, game)
            if row.status == "done":
                raise GameError("The game is over.")
            table.state["queued"] = False
            await self._save(
                ctx, game, table, "paused", sent=len(table.transcript), campaign_id=row.campaign_id
            )
        return "paused"

    async def ask(self, ctx: SessionContext, game: int, text: str) -> Answer:
        """The owner's question to the GM out of character: answered privately from what the
        table can see, at any time, never as a turn. It reads the game without its lock, so a
        GM turn in flight is never waited on. While the game waits on the owner's move, the GM
        may take back its last words when the question shows they were a mistake, and redo
        its turn (owner, 2026-12-10)."""
        question = str(text).strip()
        if not question:
            raise GameError("Ask the GM something.")
        if game in self._asking:
            raise StalePendingError("The GM is still answering your last question.")
        self._asking.add(game)
        try:
            row, table = await self._load(ctx, game)
            info = await self._read_ctx(ctx, row, table)
            notes = await self._table_notes(ctx, info)
            gm = next((s for s in table.state["seats"] if s["seat"] == "gm"), {})
            setting = setting_block(info.setting, hidden=False) if info.setting else ""
            story = transcript_text(table.state, table.transcript, TRANSCRIPT_CHARS, fence=True)
            if isinstance(table, TravellerTable):
                sheet = referee.traveller_table_sheet(table.state, notes=notes, brief=info.brief)
            else:
                sheet = table_sheet(table.state, notes=notes, brief=info.brief)
            mine = [s["seat"] for s in table.crew() if s["kind"] == "owner"]
            if mine:
                # Lore their character would know includes the character's own past.
                lines = [
                    f"  {safe(k).capitalize()}: {safe(v)}"
                    for k, v in info.stories.get(mine[0], {}).items()
                    if isinstance(v, str) and v.strip()
                ]
                sheet += f"\nThe player asking plays {seat_name(table.state, mine[0])}." + (
                    "\nWho they are:\n" + "\n".join(lines) if lines else ""
                )
            fenced = question[:TEXT_MAX].replace("<", "‹").replace(">", "›")
            ask_tuning = await self._tuning(ctx)
            # The two rulesets share no rules, so each has its own ask prompt: a Traveller player
            # asking how a check works must never hear dice pools and stress.
            if isinstance(table, TravellerTable):
                ask_prompt = ask_tuning.system("traveller_ask", _TRAVELLER_ASK_PROMPT)
            else:
                ask_prompt = ask_tuning.system("ask", _ASK_PROMPT)
            seen = len(table.transcript)
            pending = table.pending
            # Only words already shown and waiting on the owner can be taken back: a turn in
            # flight is still being said.
            mine_waiting = (
                row.status == "waiting"
                and pending is not None
                and pending["type"] == "move"
                and table.seat(pending["seat"])["kind"] == "owner"
            )
            with info.about("Question to the GM", f"Answering your question about {row.title}"):
                turn = await self._llm.converse(
                    _TASK,
                    system=f"{ask_prompt}\n\n{setting}"
                    + _voice(gm.get("persona"), guest=table.had_guest),
                    messages=[
                        UserMessage(
                            f"THE GAME SO FAR\n{story}\n\n{sheet}\n\n<question>{fenced}</question>"
                        )
                    ],
                    tools=[_TOOLS["take_back"]] if mine_waiting else [],
                    max_tokens=ASK_MAX_TOKENS,
                    slot_role=SlotRole.SCHEDULED,
                    effort_override=ask_tuning.effort("ask"),
                )
        finally:
            self._asking.discard(game)
        answer = (turn.text or "").strip()
        why = next(
            (
                str(c.arguments.get("why") or "")
                for c in turn.tool_calls or ()
                if c.name == "take_back" and isinstance(c.arguments, dict)
            ),
            None,
        )
        retracted = why is not None and mine_waiting and await self._take_back(ctx, game, seen, why)
        if retracted and not answer:
            answer = "You're right. I'm taking that back and saying it again."
        elif why is not None and not retracted:
            # The GM's answer promised a redo the table refused: say so, never leave it hanging.
            answer = (
                f"{answer}\n\n(I couldn't take it back: the table has moved on, or there are no"
                " words of mine to take back. I'll put it right on my next turn.)"
            ).strip()
        if not answer:
            raise GameError("The GM had no answer; ask again.")
        try:
            # Kept for the GM's next turns: a player who asks how a thing would be rolled then
            # does it, and the GM must run it as it said (owner, 2026-12-10).
            await self._store.add_note(
                ctx,
                info.campaign_id,
                kind="aside",
                body={
                    "q": question[:TEXT_MAX],
                    "a": answer[:ASIDE_ANSWER_MAX],
                    # Read at a guest's table, the answer may carry a guest's words.
                    **({"from_guest_table": True} if table.had_guest else {}),
                },
                game=game,
            )
        except Exception:  # noqa: BLE001 — the answer stands even if it cannot be kept
            log.warning("rpg.aside_not_kept", game=game, exc_info=True)
        thinking = (turn.reasoning or "").strip() if ask_tuning.show_thinking else ""
        return Answer(answer, retracted, thinking[-THOUGHT_MAX:])

    async def _take_back(self, ctx: SessionContext, game: int, seen: int, why: str) -> bool:
        """The GM's last words struck at its own word from a side question, and its turn run
        again. Refused, the answer still stands: only when the table is as the question saw
        it, so words said since are never the ones taken back."""
        try:
            async with self._held(game):
                row, table = await self._load(ctx, game)
                pending = table.pending
                if (
                    row.status != "waiting"
                    or len(table.transcript) != seen
                    or pending is None
                    or table.seat(pending["seat"])["kind"] != "owner"
                ):
                    return False
                table.take_back(pending["seat"], why)
                # The struck words sit in the GM's chat as its own: it starts over without them.
                self._chats.pop(f"rpg-gm-{game}", None)
                await self._save(
                    ctx, game, table, "playing", sent=seen, campaign_id=row.campaign_id
                )
        except TableError as exc:
            # A turn in flight, or nothing left to take back: the answer alone stands.
            log.info("rpg.take_back_refused", game=game, why=str(exc))
            return False
        self._spawn(ctx, game)
        return True

    async def _owner_act(
        self,
        ctx: SessionContext,
        game: int,
        act: Callable[[Table], Any],
        guest_seat: str | None = None,
        guest_link: str | None = None,
    ) -> Any:
        """A person's answer to the pending decision: the owner's on any seat of his, or with
        `guest_seat` a guest's on that one seat, and only while it is a guest's and
        `guest_link` is still its live link."""
        async with self._held(game):
            if guest_seat is not None:
                # Under the lock a revoke's unseat or a re-mint's reseat also takes, so the
                # link is either current for this whole act or the act is refused.
                links = self._seat_links()
                if (
                    links is None
                    or guest_link is None
                    or not await links.link_is_current(ctx, game, guest_seat, guest_link)
                ):
                    raise LinkDeadError("The link is no longer live.")
            row, table = await self._load(ctx, game)
            if row.status not in ("waiting", "playing"):
                raise GameError(f"The game is {row.status}.")
            pending = table.pending
            if guest_seat is None:
                if pending is None or table.seat(pending["seat"])["kind"] != "owner":
                    raise StalePendingError("The game is not waiting on your seat.")
            elif (
                pending is None
                or pending["seat"] != guest_seat
                or table.seat(guest_seat)["kind"] != "guest"
            ):
                raise StalePendingError("The game is not waiting on your seat.")
            sent = len(table.transcript)
            result = await act(table)
            waiting = table.actor()[0] in HUMAN_KINDS
            await self._save(
                ctx,
                game,
                table,
                "waiting" if waiting else "playing",
                sent=sent,
                campaign_id=row.campaign_id,
            )
        if not waiting:
            self._spawn(ctx, game)
        return result

    async def move(
        self,
        ctx: SessionContext,
        game: int,
        pending_id: str,
        text: str,
        *,
        guest_seat: str | None = None,
        guest_link: str | None = None,
    ) -> None:
        async def act(table: Table) -> None:
            assert table.pending is not None
            table.move(table.pending["seat"], text, pending_id)

        await self._owner_act(ctx, game, act, guest_seat, guest_link)

    async def say(self, ctx: SessionContext, game: int, pending_id: str, text: str) -> None:
        async def act(table: Table) -> None:
            assert table.pending is not None
            table.say(table.pending["seat"], text, pending_id)

        await self._owner_act(ctx, game, act)

    async def talk(self, ctx: SessionContext, game: int, text: str, to: str) -> None:
        """The owner's table talk, out of character, while the game waits on him: it never ends
        his turn. Whoever `to` names among the GM and the AI seats answers in the background,
        each reply joining the stream as it comes (owner, 2026-12-10)."""
        if to not in TALK_TO:
            raise GameError(f"Talk to one of {', '.join(TALK_TO)}.")
        # Reserved before any await, so two sends at once cannot both start an answer.
        if game in self._talking:
            raise StalePendingError("The table is still answering; wait a moment.")
        self._talking.add(game)
        started = False
        try:

            async def act(table: Table) -> str:
                assert table.pending is not None
                table.talk(table.pending["seat"], text, to)
                return str(table.pending["id"])

            waiting_on = await self._owner_act(ctx, game, act)
            if not self._stopping and to != "people":
                self._talks[game] = asyncio.create_task(
                    self._answer_talk(ctx, game, to, waiting_on)
                )
                started = True
        finally:
            if not started:
                self._talking.discard(game)

    async def _answer_talk(self, ctx: SessionContext, game: int, to: str, waiting_on: str) -> None:
        """Answers until the table moves on: once the owner's decision `waiting_on` is made (or
        the game pauses or ends) a reply would answer talk the game has left behind, so the
        rest are dropped rather than written after the GM's next words."""
        try:
            row, table = await self._load(ctx, game)
            info = await self._read_ctx(ctx, row, table)
            notes = await self._table_notes(ctx, info)
            ais = [s["seat"] for s in table.crew() if s["kind"] == "persona"]
            answer = {"gm": ["gm"], "ai": ais, "everyone": ["gm", *ais]}.get(to, [])
            setting = setting_block(info.setting, hidden=False) if info.setting else ""
            if isinstance(table, TravellerTable):
                public = referee.traveller_table_sheet(table.state, notes=notes, brief=info.brief)
            else:
                public = table_sheet(table.state, notes=notes, brief=info.brief)
            for seat in answer:
                # Each answer reads the table as it stands, the replies before it included.
                story = transcript_text(table.state, table.transcript, TRANSCRIPT_CHARS, fence=True)
                me = table.seat(seat)
                role = (
                    "You are the game master."
                    if seat == "gm"
                    else f"You play {seat_name(table.state, seat)}."
                )
                talk_tuning = await self._tuning(ctx)
                with info.about("Table talk", f"{_called(table.state, seat)} answering you"):
                    turn = await self._llm.converse(
                        _TASK,
                        system=talk_tuning.system("table_talk", _TALK_PROMPT)
                        + f"\n\n{setting}"
                        + _voice(me.get("persona"), guest=table.had_guest),
                        messages=[
                            UserMessage(
                                f"THE GAME SO FAR\n{story}\n\n{public}\n\n{role} Answer the"
                                " player's last table talk."
                            )
                        ],
                        tools=[],
                        max_tokens=TALK_MAX_TOKENS,
                        slot_role=SlotRole.SCHEDULED,
                        effort_override=talk_tuning.effort("talk"),
                    )
                try:
                    async with self._held(game):
                        row, table = await self._load(ctx, game)
                        pending = table.pending
                        if row.status != "waiting" or not pending or pending["id"] != waiting_on:
                            return
                        sent = len(table.transcript)
                        if talk_tuning.show_thinking:
                            table.thought(seat, "talk", turn.reasoning, talk_tuning.effort("talk"))
                        table.talk_reply(seat, turn.text or "")
                        await self._save(
                            ctx, game, table, row.status, sent=sent, campaign_id=row.campaign_id
                        )
                except StalePendingError:
                    return  # a turn is running: the owner has moved on
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — unanswered table talk must not touch the game
            log.warning("rpg.table_talk_failed", game=game, exc_info=True)
        finally:
            self._talking.discard(game)
            self._talks.pop(game, None)

    async def choose(
        self,
        ctx: SessionContext,
        game: int,
        pending_id: str,
        *,
        push: bool = False,
        bargain: bool = False,
        trade: str | None = None,
        help_from: str | None = None,
        resist: bool | None = None,
        guest_seat: str | None = None,
        guest_link: str | None = None,
    ) -> str:
        async def act(table: Table) -> str:
            pending = table.pending
            assert pending is not None
            if pending.get("roll") == "resist":
                if resist is None:
                    raise TableError("Say whether you resist.")
                got = table.resist_choice(pending["seat"], pending_id, resist)
            else:
                got = table.choose(
                    pending["seat"],
                    pending_id,
                    push=push,
                    bargain=bargain,
                    trade=trade,
                    help_from=help_from,
                )
            if got == "pick":
                dealt = table.deal()
                await self._store.deal_boards(ctx, game, pending_id, dealt.boards)
            return got

        return await self._owner_act(ctx, game, act, guest_seat, guest_link)

    async def pick(
        self,
        ctx: SessionContext,
        game: int,
        pending_id: str,
        section: int,
        *,
        guest_seat: str | None = None,
        guest_link: str | None = None,
    ) -> dict[str, Any]:
        """One tap on the next board. The faces stay on the server until tapped; the tapped
        board's faces come back so the die can show what was under every section."""

        async def act(table: Table) -> dict[str, Any]:
            pending = table.pending
            if pending is None or pending["id"] != pending_id or pending.get("stage") != "pick":
                raise StalePendingError("No roll is waiting on that pick.")
            dealt = await self._store.boards(ctx, game, pending_id)
            if dealt is None:
                # A pick reached by a path that dealt nothing (a seat changed hands mid-roll).
                await self._store.deal_boards(ctx, game, pending_id, table.deal().boards)
                dealt = await self._store.boards(ctx, game, pending_id)
                if dealt is None:
                    raise StalePendingError("No roll is waiting on that pick.")
            boards, picked = dealt
            hidden = HiddenRoll(boards, zero_pool=int(pending["pool"]) <= 0, picked=list(picked))
            board = boards[len(picked)] if len(picked) < len(boards) else []
            try:
                face = hidden.pick(int(section))
            except RuleError as exc:
                raise TableError(str(exc)) from None
            await self._store.save_picks(ctx, game, pending_id, hidden.picked)
            pending["picked"] = len(hidden.picked)
            out: dict[str, Any] = {"face": face, "faces": list(board), "done": hidden.done}
            if hidden.done:
                before = len(table.transcript)
                table.finish_pick(hidden)
                await self._store.clear_boards(ctx, game)
                # The roll just made: the first after the pick, not the damage a hit rolled
                # after it or an opponent's check an opposed roll made at once.
                out["roll"] = next(
                    (
                        e
                        for e in table.transcript[before:]
                        if e["t"] == "roll" and e.get("roll") != "damage"
                    ),
                    None,
                )
            return out

        return await self._owner_act(ctx, game, act, guest_seat, guest_link)

    async def help(
        self,
        ctx: SessionContext,
        game: int,
        pending_id: str,
        help_: bool,
        *,
        guest_seat: str | None = None,
        guest_link: str | None = None,
    ) -> str:
        async def act(table: Table) -> str:
            assert table.pending is not None
            got = table.answer_help(table.pending["seat"], pending_id, help_)
            if got == "pick":
                dealt = table.deal()
                await self._store.deal_boards(ctx, game, table.pending["id"], dealt.boards)
            return got

        return await self._owner_act(ctx, game, act, guest_seat, guest_link)

    async def shop(
        self, ctx: SessionContext, game: int, seat: str, change: str, what: str, qty: int
    ) -> dict[str, Any]:
        """The owner buys or sells for one of the crew on the shopping trip the referee opened.
        Not an answer to the pending decision, so the turn order is left as it is: the game is
        saved with its status unchanged and nothing is spawned."""
        async with self._held(game):
            row, table = await self._load(ctx, game)
            if not isinstance(table, TravellerTable):
                raise GameError("Only a Traveller game has a shop.")
            if row.status not in ("waiting", "playing", "paused"):
                raise GameError(f"The game is {row.status}.")
            sheet = table.seat(seat).get("sheet") or {}
            library = self._rules()
            pack = await library.get(ctx, str(sheet.get("pack") or "")) if library else None
            table.rules = pack
            sent = len(table.transcript)
            entry = table.shop(seat, change, what, qty)
            await self._save(ctx, game, table, row.status, sent=sent, campaign_id=row.campaign_id)
        return entry

    async def end(self, ctx: SessionContext, game: int, summary: str = "") -> None:
        await self._cancel(game)
        async with self._lock(game):
            await self._settle_write_back(game)
            row, table = await self._load(ctx, game)
            if row.status == "done":
                if not table.state["table"].get("written_back"):
                    await asyncio.shield(self._write_back_task(ctx, game, table, row.campaign_id))
                return
            if table.ended is None:
                table.end_game(summary.strip() or "The owner ended the game here.")
            await self._finish(ctx, game, table, row.campaign_id, len(table.transcript) - 1)

    async def take(self, ctx: SessionContext, game: int, seat: str) -> None:
        await self._reseat(ctx, game, lambda t: t.take(seat))

    async def hand(self, ctx: SessionContext, game: int, seat: str, persona: str) -> None:
        if not can_play(persona):
            raise GameError(f"{persona!r} is not a persona that can play.")
        await self._reseat(ctx, game, lambda t: t.hand(seat, persona))

    async def seat_guest(self, ctx: SessionContext, game: int, seat: str) -> None:
        """The seat is played through a seat link from now on: the game waits on it as on
        the owner's (R5). The link itself is the seat-link store's to mint."""
        await self._reseat(ctx, game, lambda t: t.seat_guest(seat))

    async def unseat_guest(self, ctx: SessionContext, game: int, seat: str) -> None:
        """A revoked link's seat goes back to the owner; a seat that is no longer a guest's
        (taken or handed since) is left as it is, its run not stopped for nothing."""
        row, table = await self._load(ctx, game)
        if row.status == "done" or table.seat(seat)["kind"] != "guest":
            return
        await self._reseat(ctx, game, lambda t: t.unseat_guest(seat))

    async def _reseat(
        self, ctx: SessionContext, game: int, change: Callable[[Table], object]
    ) -> None:
        """Take a seat or hand it over, mid-game: the run stops, the seat changes, and a game
        that was playing or waiting goes on with the new seat (a persona now owed a decision
        plays it; the owner's seat waits for him)."""
        await self._cancel(game)
        async with self._lock(game):
            row, table = await self._load(ctx, game)
            if row.status == "done":
                raise GameError("The game is over.")
            pending = table.pending
            picking = pending if pending is not None and pending.get("stage") == "pick" else None
            held_by = table.seat(picking["seat"])["kind"] if picking is not None else None
            change(table)
            if picking is not None and table.seat(picking["seat"])["kind"] != held_by:
                # Only a guest's seat changes hands mid-pick (`Table._not_mid_pick` refuses the
                # rest), and the new holder never saw those boards: the roll starts its picks
                # over on fresh ones, dealt at the next tap, never the guest's half-tapped set.
                picking["picked"] = 0
                await self._store.clear_boards(ctx, game)
            table.state["queued"] = False
            status = row.status
            if status in ("playing", "waiting"):
                status = "waiting" if table.actor()[0] in HUMAN_KINDS else "playing"
            await self._save(
                ctx, game, table, status, sent=len(table.transcript), campaign_id=row.campaign_id
            )
        if status == "playing":
            self._spawn(ctx, game)

    async def delete(self, ctx: SessionContext, game: int) -> bool:
        await self._cancel(game)
        await self._settle_write_back(game)
        painter = self._pictures()
        if painter is not None:
            await painter.cancel(game)
        async with self._lock(game):
            if painter is not None:
                # Again under the lock: an ask that started a picture since is stopped too.
                await painter.cancel(game)
            # Read before the delete cascades the rows away, so their files go with them.
            keys = await self._store.picture_keys(ctx, game) if painter is not None else []
            gone = await self._store.delete_game(ctx, game)
        self._locks.pop(game, None)
        if gone and painter is not None:
            await painter.forget(keys)
        return gone

    # ---------- the process ----------

    async def resume_playing(self, ctx: SessionContext) -> int:
        """At boot: every game a restart cut off while `playing` starts again from the store."""
        rows = await self._store.games_in(ctx, "playing")
        for row in rows:
            self._spawn(ctx, row.id)
        # A game that ended with its write-back cut off gets it now.
        for row in await self._store.unwritten_games(ctx):
            try:
                await self.end(ctx, row.id)
            except Exception:  # noqa: BLE001 — one game's write-back must not stop boot
                log.warning("rpg.write_back_failed", game=row.id, exc_info=True)
        return len(rows)

    async def shutdown(self) -> None:
        self._stopping = True
        painter = self._pictures()
        if painter is not None:
            await painter.shutdown()
        tasks = [t for t in (*self._tasks.values(), *self._talks.values()) if not t.done()]
        for task in tasks:
            task.cancel()
        # Write-backs are not canceled: they get the same grace to finish.
        tasks += [t for t in self._writebacks.values() if not t.done()]
        # A story fold is redone after the next game, so it is not worth the grace; it is
        # still awaited, so it sees its cancellation before the loop closes.
        folds = [t for t in self._folds.values() if not t.done()]
        for task in folds:
            task.cancel()
        tasks += folds
        if tasks:
            with contextlib.suppress(Exception, asyncio.CancelledError):
                async with asyncio.timeout(_SHUTDOWN_WAIT):
                    await asyncio.gather(*tasks, return_exceptions=True)


def _asides(notes: Sequence[NoteRow]) -> str:
    """The player's private questions this game and the GM's answers, for its own turn: what it
    told them (a skill, a target, what is allowed) is what it runs when they act on it."""
    lines = []
    for n in notes:
        q = str(n.body.get("q") or "").replace("<", "‹").replace(">", "›")
        a = safe(n.body.get("a"))
        if a and n.body.get("from_guest_table"):
            a = f"<player>{a}</player>"
        if q and a:
            lines.append(
                f"- <player>{' '.join(q.split())}</player>\n  You answered: {' '.join(a.split())}"
            )
    if not lines:
        return ""
    return (
        "\nThe player's private questions to you this game (no other seat saw them). When they"
        " act on one, run it as you told them:\n" + "\n".join(lines)
    )


def _shows(e: Mapping[str, Any]) -> bool:
    """A GM narration that shows something: not a runner's notice ("(The session ends here,
    at its budget.)"), which is written as the GM's narration, nor a line of pure talk."""
    return (
        e.get("t") == "narration"
        and e.get("seat", "gm") == "gm"
        and bool(pictures.visible(str(e.get("text") or "")))
    )


def _newest_narration(transcript: Sequence[dict[str, Any]]) -> int:
    """The newest GM narration still standing that shows something, or -1."""
    gone = taken_back(transcript)
    for i in range(len(transcript) - 1, -1, -1):
        if i not in gone and _shows(transcript[i]):
            return i
    return -1


def _narrations_since(transcript: Sequence[dict[str, Any]], at: int) -> int:
    return sum(1 for e in transcript[at + 1 :] if _shows(e))
