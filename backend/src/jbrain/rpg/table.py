"""The game at the table: its state and transcript, changed only through the engine.

`docs/plans/SCIFI_RPG_PLAN.md` §4 and §11. This is the one place a game's state changes. The
GM's tools, a persona seat's tools and the owner's routes all call a method here, and each
method checks the move against the engine and the pending decision before it writes. So a
model can only say what it wants: what happens is this module's to decide, and the story it
writes is kept beside the state, never parsed into it.

No I/O and no model here. The runner loads a game into a `Table`, calls one method per move,
and saves what it holds. An owner roll's hidden boards are the runner's to keep (a table of
their own, never the state); this module is handed the finished `HiddenRoll`.

The state's shape is §11's. The runner's own bookkeeping lives under one extra key, `table`,
which no client reads: the roll whose consequences the GM may still apply, the spotlight's
round, edges a consequence left on a seat's next roll, and a roll held while a helper answers.
"""

from __future__ import annotations

import random
import re
import secrets
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final

from jbrain.rpg import engine
from jbrain.rpg.engine import Character, Effect, HiddenRoll, Outcome, Position, RuleError

CREW_SEATS: Final = ("s1", "s2", "s3", "s4")
SEAT_KINDS: Final = ("owner", "persona", "guest", "empty")
# The seats a person plays, who picks their own dice and whom the game waits on: the owner,
# or a guest through a seat link (R5).
HUMAN_KINDS: Final = ("owner", "guest")
TURN_CAP: Final = 120
TEXT_MAX: Final = 4000
# Safety nets only: the prompts aim turns at real-table length (a GM line under 60 words, a
# player's under 20), and the owner would rather a long line run than be cut off (2026-12-08).
# A line past these is clipped at a sentence end.
NARRATION_MAX: Final = 800
# Table talk is to the whole table, the people, the AI seats, or the GM.
TALK_TO: Final = ("everyone", "people", "ai", "gm")
TALK_REPLY_MAX: Final = 600
SPEECH_MAX: Final = 600
# One call's thinking as kept for the owner to read, its END when longer (where the model
# settles on what to do): the whole transcript is rewritten on every save, and a GM turn is up
# to twelve rounds, so this bounds what showing thinking costs a long game.
THOUGHT_MAX: Final = 12_000

_MARKUP: Final = re.compile(r"\*\*|__|`|^#+\s*", re.MULTILINE)
# Only a tool name the model set off as a label ("**declare** I run", "declare: I run"), so
# "Declared dead, she drifts" and "Declare war!" are left whole.
_TOOL_ECHO: Final = re.compile(
    r"^\s*(?:\*\*(?:declare|spotlight|narration)\*\*|(?:declare|spotlight|narration)\s*:)\s*",
    re.IGNORECASE,
)
# A paragraph the model meant for itself: a placeholder, or its plan to read before it speaks
# ("I'll read the adventure sections covering the top level before I narrate Nova's move.",
# said to the table twice in one game, 2026-12-11).
_PLACEHOLDER: Final = re.compile(r"^(?:placeholder|tbd|todo|\.\.\.|\u2026)\W*$", re.IGNORECASE)
# Only the planning sentence itself goes: narration after it on the same line stays.
_PLANNING: Final = re.compile(
    r"^(?:I'll|I will|Let me|First,? I'll|I need to|I should)\s+(?:read|check|look up|consult"
    r"|review|pull up)\b[^.!?\n]*\b(?:adventure|section|sections|book|rules|notes?|pages?)\b"
    r"[^.!?\n]*(?:[.!?]+\s*|$)",
    re.IGNORECASE,
)
# A whole paragraph of the referee talking to itself about its book, with no one's words in
# it: "That's a map. The room detail is elsewhere — let me pull the section that describes
# the ring's rooms." reached the table in the first all-AI Death Station game (2026-12-14).
_PLANNING_PARA: Final = re.compile(
    r"\b(?:let me|I'll|I will|I need to|I should|now I)\s+(?:\w+\s+){0,2}?"
    r"(?:read|check|look up|consult|review|pull|find|open)\b[^\n]{0,200}?"
    r"\b(?:adventure|section|sections|book|rulebook|notes|pages?)\b",
    re.IGNORECASE,
)
_SPOKEN: Final = re.compile(r'["“”]')
# An ask that opens by speaking to someone ("Haris, the spot's yours"), and the words that
# open a line that way without naming anyone.
_VOCATIVE: Final = re.compile(
    r"^(?:(?:and|now|so|okay|right),?\s+)?([A-Z][\w'-]+)(?:\s+[A-Z][\w'-]+)?\s*[,:\u2014]"
)
_NOT_ADDRESSED: Final = frozenset(
    {
        "okay",
        "ok",
        "so",
        "right",
        "well",
        "now",
        "then",
        "alright",
        "meanwhile",
        "quick",
        "fine",
        "good",
        "yes",
        "no",
        "first",
        "next",
        "finally",
        "everyone",
        "all",
        "crew",
        "travellers",
        "team",
        "folks",
        "guys",
        "listen",
        "look",
        "careful",
    }
)
SIDES: Final = 6
GOAL_MIN: Final = 6
_POSITIONS: Final = (Position.CONTROLLED, Position.RISKY, Position.DESPERATE)
_EFFECTS: Final = (Effect.LIMITED, Effect.STANDARD, Effect.GREAT)


class TableError(ValueError):
    """A move the table refuses: the wrong seat, a stale pending, or a rule the engine
    enforces. Its message is written for whoever made the move, model or owner."""


class StalePendingError(TableError):
    """A move answering a decision that is no longer the current one (the routes' 409)."""


RETRACT_WHY_MAX: Final = 300


def taken_back(transcript: Sequence[dict[str, Any]]) -> set[int]:
    """The indices of the GM's words withdrawn by a later retract entry: they stay in the record,
    struck through, and no prompt reads them again."""
    return {
        i
        for e in transcript
        if e.get("t") == "retract"
        for i in e.get("of") or ()
        if isinstance(i, int)
    }


def _now() -> datetime:
    return datetime.now(UTC)


def _last_word(word: str, text: str) -> re.Match[str] | None:
    """The last whole-word mention of `word` in `text`."""
    found = list(re.finditer(rf"\b{re.escape(word)}\b", text))
    return found[-1] if found else None


def _new_id() -> str:
    return secrets.token_hex(6)


def _past_planning(paragraph: str) -> str:
    """A paragraph from past the referee's note to itself about its book: the sentence with
    the note goes, and what led up to it ("That's a map."), and the narration after stays. A
    paragraph with anyone's quoted words is left whole: the note may be theirs."""
    found = _PLANNING_PARA.search(paragraph)
    if found is None or _SPOKEN.search(paragraph):
        return paragraph
    end = re.search(r"[.!?]+(?:\s+|$)", paragraph[found.end() :])
    return paragraph[found.end() + end.end() :].strip() if end else ""


def tidy(text: Any, limit: int) -> str:
    """A model's line for the table: no markdown (the transcript shows plain text, so `**`
    reached the screen raw), no echoed tool name, and no longer than `limit`, cut at the
    last sentence end that fits."""
    out = _MARKUP.sub("", _TOOL_ECHO.sub("", str(text))).strip()
    if len(out) <= limit:
        return out
    # One character past the limit, so a sentence ending exactly at it still counts.
    cut = out[: limit + 1]
    end = max(cut.rfind(m) for m in (". ", "! ", "? ", '." ', '!" ', '?" ', ".\n"))
    if end > 0:
        closing = '"' if cut[end + 1 : end + 2] == '"' else ""
        return cut[: end + 1] + closing
    return out[:limit].rsplit(" ", 1)[0].rstrip(",;:—– ") + "…"


def new_state(
    *,
    title: str,
    seats: list[dict[str, Any]],
    ship: dict[str, Any],
    clocks: list[dict[str, Any]],
    now: datetime,
) -> dict[str, Any]:
    """A fresh game's state, every §11 key present."""
    return {
        "version": 1,
        "scene": {"title": title, "number": 0, "summary_so_far": ""},
        "spotlight": None,
        "seats": seats,
        "clocks": clocks,
        "ship": ship,
        "pending": None,
        "queued": False,
        "budget": {"turns": 0, "turn_cap": TURN_CAP, "started_at": now.isoformat()},
        "table": blank_table(),
    }


def had_guest(state: dict[str, Any]) -> bool:
    """Whether a guest ever held a seat in this game. Sticky (`seat_guest` sets it), because
    what a guest steered the GM into outlives a revoke or a take-back: the GM's notes, NPCs
    and the game's summary are tagged on this, never on who sits there now (§3b)."""
    table = state.get("table") or {}
    return bool(table.get("had_guest")) or any(
        s.get("kind") == "guest" for s in state.get("seats") or []
    )


def blank_table() -> dict[str, Any]:
    return {"open_roll": None, "round": [], "edges": {}, "held": None, "clock_seq": 0}


@dataclass
class Table:
    state: dict[str, Any]
    transcript: list[dict[str, Any]]
    rng: random.Random = field(default_factory=random.SystemRandom)
    now: Callable[[], datetime] = _now
    # Engine-RNG rolls made since the runner last drained them, for the `roll_log` audit.
    roll_log: list[dict[str, Any]] = field(default_factory=list)
    ended: str | None = None
    # The runner sets this from the live tuning before each GM turn.
    narration_max: int = NARRATION_MAX
    # Entries before this index have been saved and streamed, so they are never rewritten.
    sealed: int = -1

    def __post_init__(self) -> None:
        if self.sealed < 0:
            self.sealed = len(self.transcript)
        # A game saved after its end entry stays ended, whatever stopped its write-back.
        if self.ended is None:
            last_end = next((e for e in reversed(self.transcript) if e.get("t") == "end"), None)
            if last_end is not None:
                self.ended = str(last_end.get("summary") or "")
        self.state.setdefault("table", blank_table())
        for key, value in blank_table().items():
            self.state["table"].setdefault(key, value)

    # ---------- reading ----------

    @property
    def pending(self) -> dict[str, Any] | None:
        return self.state.get("pending")

    @property
    def _t(self) -> dict[str, Any]:
        return self.state["table"]

    def seat(self, seat: str) -> dict[str, Any]:
        for s in self.state["seats"]:
            if s["seat"] == seat:
                return s
        raise TableError(f"There is no seat {seat!r}. The crew seats are {self._crew_names()}.")

    def crew(self) -> list[dict[str, Any]]:
        """The filled crew seats, in seat order."""
        return [s for s in self.state["seats"] if s["seat"] in CREW_SEATS and s["kind"] != "empty"]

    def in_play(self) -> list[dict[str, Any]]:
        return [s for s in self.crew() if not self.character(s["seat"]).out]

    def _crew_names(self) -> str:
        return ", ".join(f"{s['seat']} ({s['sheet']['name']})" for s in self.crew()) or "none"

    def _crew_seat(self, seat: str) -> dict[str, Any]:
        found = self.seat(seat)
        if found["seat"] not in CREW_SEATS or found["kind"] == "empty":
            raise TableError(f"{seat} is not a filled crew seat. The crew: {self._crew_names()}.")
        return found

    def character(self, seat: str) -> Character:
        return Character.from_dict(self.seat(seat)["sheet"])

    def _put(self, seat: str, character: Character) -> None:
        self.seat(seat)["sheet"] = {**self.seat(seat)["sheet"], **character.to_dict()}

    def picks_own_dice(self, seat: str) -> bool:
        return self.seat(seat)["kind"] in HUMAN_KINDS

    @property
    def has_guest(self) -> bool:
        return any(s.get("kind") == "guest" for s in self.state["seats"])

    @property
    def had_guest(self) -> bool:
        return had_guest(self.state)

    def last_live(self) -> dict[str, Any] | None:
        """The newest entry that still stands: past a retract and the words it took back, and
        past a crewmate's spoken answer, which never stands in for the move it answers, and past
        a model's thinking, which the table never hears."""
        gone = taken_back(self.transcript)
        for i in range(len(self.transcript) - 1, -1, -1):
            e = self.transcript[i]
            if i not in gone and e.get("t") not in ("retract", "thought") and not e.get("reply_to"):
                return e
        return None

    def actor(self) -> tuple[str, str | None]:
        """Who the game is waiting on: ("gm", None), or the seat's kind and the seat."""
        pending = self.pending
        if pending is None:
            return "gm", None
        return self.seat(pending["seat"])["kind"], pending["seat"]

    # ---------- writing the transcript ----------

    def _add(self, entry: dict[str, Any]) -> None:
        self.transcript.append({**entry, "at": self.now().isoformat()})

    def _change(self, kind: str, seat: str | None, detail: dict[str, Any]) -> None:
        self._add({"t": "change", "kind": kind, "seat": seat, "detail": detail})

    def narrate(self, text: str) -> str | None:
        """The GM speaks. Back-to-back lines in one unsent stretch are one speech: a scene's
        framing and the turn's own words read as two GM messages in a row otherwise. Returns
        the words that reached the table, or None when nothing did."""
        kept = [
            _PLANNING.sub("", _past_planning(p.strip()))
            for p in str(text).split("\n")
            if not _PLACEHOLDER.match(p.strip())
        ]
        text = tidy("\n".join(kept), self.narration_max)
        if not text:
            return None
        # The same words twice: a tool's narration said again as the turn's own text (a power
        # log read out twice in a row, 2026-12-11).
        said = [e for e in self.transcript if e.get("t") != "thought"]
        recent = [e for e in said[-3:] if e.get("t") == "narration"]
        # A short line (a handoff's "Rook, what now?") may fairly come again.
        if len(text) >= 80 and any(str(e.get("text", "")).endswith(text) for e in recent):
            return None
        # Past the model's thinking, which sits between a round's words when it is shown.
        end = len(self.transcript) - 1
        while end >= self.sealed and self.transcript[end].get("t") == "thought":
            end -= 1
        last = self.transcript[end] if end >= self.sealed else None
        # Capped at two lines' worth, so one entry never outgrows a seat's transcript window.
        if (
            last is not None
            and last.get("t") == "narration"
            and last.get("seat") == "gm"
            and len(last["text"]) + len(text) <= 2 * self.narration_max
        ):
            last["text"] = f"{last['text']}\n\n{text}"
            return text
        self._add({"t": "narration", "seat": "gm", "text": text})
        return text

    def _check(self, pending_id: str | None, seat: str, kind: str) -> dict[str, Any]:
        pending = self.pending
        if pending is None or (pending_id is not None and pending["id"] != pending_id):
            raise StalePendingError("That decision is no longer the one the game is waiting on.")
        if pending["seat"] != seat or pending["type"] != kind:
            raise StalePendingError(
                f"The game is waiting on {pending['seat']} for a {pending['type']}, not this."
            )
        return pending

    def _wait_on(self, pending: dict[str, Any]) -> None:
        self.state["pending"] = {"id": _new_id(), **pending}

    # ---------- the GM's moves ----------

    def frame_scene(self, title: str, text: str) -> str:
        title = str(title).strip()[:200]
        if not title:
            raise TableError("A scene needs a title.")
        scene = self.state["scene"]
        # Only while that scene is still open: a first scene may share the game's title, and a
        # scene closed by end_scene may be framed again after a jump in time.
        if (
            int(scene.get("number", 0)) > 0
            and not scene.get("closed")
            and title.casefold() == str(scene.get("title") or "").strip().casefold()
        ):
            # "Bay Two" and "The Main Laboratory" were each framed twice, the room the crew stood
            # in described again (2026-12-11).
            raise TableError(
                f"The crew is already in {title!r}: go on from where they are, and frame a new"
                " scene only when they go somewhere new or time jumps."
            )
        scene["number"] = int(scene.get("number", 0)) + 1
        scene["title"] = title
        scene["closed"] = False
        self._add({"t": "scene", "number": scene["number"], "title": title})
        self.narrate(text)
        # Told only "framed", the model opened its next narration by telling the framing again
        # ("The humming stops mid-tune" twice in a row, 2026-12-10).
        return (
            f"Scene {scene['number']}, {title!r}, is framed, and the players have read its"
            " text: go on from it, never say it again."
        )

    def spotlight(self, seat: str, ask: str = "", *, unpaid: bool = False) -> str:
        """`unpaid` moves on past a roll's unpaid cost: the runner's own fallback, which must
        never be refused."""
        found = self._crew_seat(seat)
        character = self.character(seat)
        if character.out:
            raise TableError(f"{character.name} is out of play and cannot take the spotlight.")
        if not unpaid:
            self._unpaid_cost()
            self._ask_to_crew(ask, character.name)
        if not self._handed_off(character.name):
            self.narrate(ask)
        self._close_roll()
        self.state["spotlight"] = {"seat": seat, "since": self.now().isoformat()}
        self._wait_on({"type": "move", "seat": seat})
        rnd = self._t["round"]
        if seat in rnd:
            rnd.remove(seat)
        if not rnd:
            self._t["round"] = [s["seat"] for s in self.in_play() if s["seat"] != seat]
        return f"The spotlight is on {found['sheet']['name']} ({seat}). Wait for their move."

    def _ask_to_crew(self, ask: str, name: str) -> None:
        """Refuses an ask that hands the moment to someone who is not a Traveller: the first
        all-AI Death Station game asked "Lycur, you're first in: charge one of them. Who?" of
        a creature, and "Haris, the spot's yours" of the man the crew was bargaining with, and
        no one at the table could answer either (2026-12-14)."""
        lead = _VOCATIVE.match(ask.strip())
        if lead is None or not name.split():
            return
        who = lead.group(1)
        crew = {w.casefold() for s in self.crew() for w in str(s["sheet"].get("name", "")).split()}
        if who.casefold() in crew or who.casefold() in _NOT_ADDRESSED:
            return
        if _last_word(name.split()[0], ask) is not None:
            return
        raise TableError(
            f"The ask hands the moment to {who}, who is not a Traveller: an NPC answers in your"
            f" narration. Hand off to {name} by name."
        )

    def _handed_off(self, name: str) -> bool:
        """Whether the GM's last line already handed off to this crew member, so the spotlight's
        ask would say it twice: the owner's first games showed the same question twice in a row
        again and again (2026-12-09)."""
        last = self.last_live()
        if not last or last.get("t") != "narration" or not name.split():
            return False
        # Only the closing paragraph counts: a handoff is how a turn ends, and the name
        # anywhere earlier is usually the GM telling what that character just did. A Traveller
        # game's session zero opened its last paragraph "Mesa, your turn." and then two more
        # sentences, and the ask came again (2026-12-10).
        closing = str(last.get("text", "")).strip().split("\n")[-1]
        span = re.split(r"(?<=[.!?])\s+", closing)
        first = name.split()[0]
        crew = {s["seat"]: str(s["sheet"].get("name", "")).split()[:1] for s in self.in_play()}
        named = [
            (m.end(), seat)
            for seat, words in crew.items()
            if words and (m := _last_word(words[0], " ".join(span)))
        ]
        mine = [seat for seat, words in crew.items() if words == [first]]
        last_named = bool(named) and max(named)[1] in mine

        def to(word: str) -> str:
            # "And now, Freya — same question." went unheard and the ask came again (2026-12-10).
            # A bare "And Rook, ducking low, reaches the door." tells what he does: "and" counts
            # only before a lead word, and the wider lead words only with their comma.
            lead = (
                r"(?:(?:(?i:and|but|so)\s+)?"
                r"(?:(?i:now|so|okay|right),?"
                r"|(?i:then|alright|all\s+right|well|first|next|finally),)\s+)?"
            )
            return lead + rf"{re.escape(word)}(?:\s+[A-Z][\w'-]*)?\s*[,:\u2014]"

        # Spoken to by name at the start of a sentence ("Dave, the crystal's warm.", "Now,
        # Dave Vance, you fly the Magpie."), and nobody spoken to after. Naming others later
        # in a closing question still hands off: "Mesa, ... your pistol and Dave's snub both
        # up: do you answer her?" got its ask again (2026-12-10). Naming them in a closing
        # statement ("Rook, your shot lands. Vex drops behind the crate.") does not.
        addressed = [
            (i, seat)
            for i in range(max(len(span) - 2, 0), len(span))
            for seat, words in crew.items()
            if words and re.match(to(words[0]), span[i])
        ]
        if addressed and addressed[-1][1] not in mine:
            return False
        if addressed:
            # A closing question about someone named after ("Rook, nice shot. What does Vex
            # do?") is theirs, not this crew member's.
            after = " ".join(span[addressed[-1][0] + 1 :])
            others = any(
                _last_word(words[0], after)
                for seat, words in crew.items()
                if words and seat not in mine
            )
            if last_named or (span[-1].endswith("?") and not others):
                return True
        if not last_named:
            return False
        # Earlier in the paragraph only a plain handoff counts ("Mesa, your turn." and then
        # two sentences more), never a sentence telling them what happened.
        turn = to(first) + r"\s*(?:your turn|you're up|over to you)\b"
        if any(re.match(turn, sentence, re.IGNORECASE) for sentence in span):
            return True
        # Or asked a question that names them last. A line ending in a quote is someone else's
        # question.
        return span[-1].endswith("?") and _last_word(first, span[-1]) is not None

    def next_in_round(self) -> str | None:
        """The seat the spotlight owes a turn this round, or any seat still in play."""
        playing = [s["seat"] for s in self.in_play()]
        for seat in self._t["round"]:
            if seat in playing:
                return seat
        return playing[0] if playing else None

    def call_for_roll(
        self,
        seat: str,
        action: str,
        position: str,
        effect: str,
        why: str,
        bargain: str | None = None,
    ) -> str:
        self._crew_seat(seat)
        character = self.character(seat)
        act = str(action).strip().lower()
        if act not in engine.ATTRIBUTE_OF:
            raise TableError(
                f"There is no action {action!r}. The actions: {', '.join(engine.ACTIONS)}."
            )
        try:
            pos, eff = engine.position(position), engine.effect(effect)
        except RuleError as exc:
            raise TableError(str(exc)) from None
        if character.out:
            raise TableError(f"{character.name} is out of play.")
        if character.harm[3] and not any(s["seat"] != seat for s in self.in_play()):
            raise TableError(
                f"{character.name} is too badly hurt to act without help, and nobody is left"
                " to help. Tell what happens without a roll."
            )
        if not str(why).strip():
            raise TableError("Say why: what makes it this position and effect.")
        self._unpaid_cost()
        edge = self._t["edges"].pop(seat, {})
        notes = []
        if edge.get("position"):
            pos = _POSITIONS[min(2, _POSITIONS.index(pos) + edge["position"])]
            notes.append("its position worsened by an earlier consequence")
        if edge.get("effect"):
            eff = _EFFECTS[max(0, _EFFECTS.index(eff) - edge["effect"])]
            notes.append("its effect reduced by an earlier consequence")
        self._close_roll()
        helpers = [s["seat"] for s in self.in_play() if s["seat"] != seat and s["kind"] != "empty"]
        trades = []
        if pos is not Position.DESPERATE and eff is not Effect.GREAT:
            trades.append("effect")
        if pos is not Position.CONTROLLED and eff is not Effect.LIMITED:
            trades.append("position")
        self.state["spotlight"] = {"seat": seat, "since": self.now().isoformat()}
        self._wait_on(
            {
                "type": "roll",
                "seat": seat,
                "roll": "action",
                "action": act,
                "position": pos.value,
                "effect": eff.value,
                "why": str(why).strip()[:1000],
                "stage": "choose",
                "options": {
                    # Always legal: a push past the track marks a trauma, as the engine rules.
                    "push": True,
                    "bargain": (str(bargain).strip()[:500] or None) if bargain else None,
                    "trade": trades,
                    "help_offers": helpers,
                },
                "pool": None,
                "sides": SIDES,
                "picks": None,
                "picked": 0,
            }
        )
        extra = f" ({'; '.join(notes)})" if notes else ""
        return (
            f"{character.name} ({seat}) is asked to roll {act}, {pos.value}, {eff.value}"
            f"{extra}. Wait for the roll."
        )

    def _close_roll(self) -> None:
        self._t["open_roll"] = None

    def _unpaid_cost(self) -> None:
        """A roll left with nothing applied is sent back once. In the first live game the GM
        narrated every roll's trouble and every gain and applied none of it, so no clock
        ever moved."""
        opened = self._t["open_roll"]
        if opened is None or opened.get("reminded"):
            return
        unpaid = opened["cap"] >= 1 and opened["left"] == opened["cap"]
        goals = [
            f"{c['id']} {c['name']}"
            for c in self.state["clocks"]
            if c.get("kind") == "goal" and c["filled"] < c["segments"]
        ]
        unearned = not opened["progress_used"] and opened["progress"] > 0 and bool(goals)
        if not (unpaid or unearned):
            return
        opened["reminded"] = True
        asks = []
        if unpaid:
            asks.append(
                f"it came up {opened['outcome']} and has cost nothing yet: apply the cost with a"
                " tool (inflict_harm, tick_clock on a threat with why 'consequence', or worsen)"
            )
        if unearned:
            asks.append(
                f"if it moved a goal on ({', '.join(goals)}), tick it with why 'progress', up to"
                f" {opened['progress']}"
            )
        raise TableError(
            "Before moving on, settle the last roll: "
            + "; and ".join(asks)
            + ". If the story already settled it some other way, make this call again."
        )

    def _spend_consequence(self, severity: int) -> None:
        opened = self._t["open_roll"]
        if opened is None or opened["cap"] < 1:
            raise TableError(
                "No roll is open for consequences: a consequence follows a roll that came up"
                " 1-5. Call for a roll first, or tell the story without one."
            )
        try:
            engine.check_severity(severity, opened["left"])
        except RuleError:
            raise TableError(
                f"This roll allows {opened['left']} more severity of consequences, not {severity}."
            ) from None
        opened["left"] -= severity

    def inflict_harm(
        self, seat: str, level: int, description: str, attribute: str = "prowess"
    ) -> str:
        self._crew_seat(seat)
        character = self.character(seat)
        if not str(description).strip():
            raise TableError("Harm needs a description, such as 'cracked ribs'.")
        if attribute not in engine.ATTRIBUTES:
            raise TableError("The resisting attribute is insight, prowess or resolve.")
        if character.dead:
            raise TableError(f"{character.name} is already dead.")
        self._spend_consequence(int(level))
        consequence = {
            "kind": "harm",
            "seat": seat,
            "level": int(level),
            "description": str(description).strip()[:200],
        }
        if character.out:
            return self._apply(consequence)
        self._t["held"] = {"consequence": consequence}
        self._wait_on(
            {
                "type": "roll",
                "seat": seat,
                "roll": "resist",
                "attribute": attribute,
                "consequence": f"level {level} harm: {consequence['description']}",
                "stage": "choose",
                "pool": None,
                "sides": SIDES,
                "picks": None,
                "picked": 0,
            }
        )
        return (
            f"Level {level} harm ({consequence['description']}) is coming for"
            f" {character.name}. They may resist; wait for their answer."
        )

    def _apply(self, consequence: dict[str, Any]) -> str:
        seat, level = consequence["seat"], consequence["level"]
        if level < 1:
            self._change("harm", seat, {"level": 0, "description": consequence["description"]})
            return "The harm was resisted away."
        character = self.character(seat)
        landed = engine.inflict_harm(character, level, consequence["description"], level)
        self._put(seat, character)
        self._change(
            "harm",
            seat,
            {"level": landed, "description": consequence["description"], "dead": character.dead},
        )
        if character.dead:
            return f"{character.name} is dead."
        return f"{character.name} takes level {landed} harm: {consequence['description']}."

    def _clock(self, clock_id: str) -> dict[str, Any]:
        for clock in self.state["clocks"]:
            if clock["id"] == clock_id:
                return clock
        names = ", ".join(f"{c['id']} ({c['name']})" for c in self.state["clocks"]) or "none"
        raise TableError(f"There is no clock {clock_id!r}. The clocks: {names}, and hull.")

    def tick_clock(self, clock_id: str, ticks: int, why: str) -> str:
        ticks = int(ticks)
        if why not in ("consequence", "progress"):
            raise TableError("A tick is either a consequence or the crew's progress.")
        hull = clock_id.strip().lower() == "hull"
        target = self.state["ship"]["hull"] if hull else self._clock(clock_id)
        # A threat (and the hull) fills only as a consequence; the crew's goal only as progress.
        kind = "threat" if hull else target.get("kind")
        if why == "progress" and kind == "threat":
            raise TableError(f"{target['name']} is a threat: it fills only as a consequence.")
        if why == "consequence" and kind == "goal":
            raise TableError(f"{target['name']} is the crew's goal: it fills only as progress.")
        clock = engine.Clock.from_dict(target)
        if clock.complete:
            raise TableError(f"The clock {clock.name!r} is already full.")
        if ticks < 1:
            raise TableError("Tick at least one segment.")
        if why == "consequence":
            self._spend_consequence(ticks)
        else:
            opened = self._t["open_roll"]
            if opened is None or opened.get("progress_used"):
                raise TableError("Progress comes from a roll the crew just made, once per roll.")
            if ticks > opened["progress"]:
                raise TableError(f"That roll earns at most {opened['progress']} ticks.")
            opened["progress_used"] = True
        engine.tick(clock, ticks)
        target["filled"] = clock.filled
        self._change(
            "ship" if hull else "clock",
            None,
            {"clock": clock_id, "name": clock.name, "ticks": ticks, "filled": clock.filled},
        )
        done = " It is full." if clock.complete else ""
        return f"{clock.name}: {clock.filled}/{clock.segments}.{done}"

    def create_clock(
        self, name: str, segments: int, kind: str = "threat", thread_note_id: int | None = None
    ) -> str:
        if kind not in ("threat", "goal"):
            raise TableError("A clock is a threat closing in or a goal the crew works toward.")
        try:
            clock = engine.new_clock(str(name), int(segments))
        except RuleError as exc:
            raise TableError(str(exc)) from None
        if kind == "goal" and clock.segments < GOAL_MIN:
            # A four-segment goal let one critical finish the owner's first job in two rolls.
            raise TableError(f"A goal takes at least {GOAL_MIN} segments, so no one roll ends it.")
        if len(self.state["clocks"]) >= 12:
            raise TableError("A game keeps at most twelve clocks; tick or reuse one.")
        taken = {c["id"] for c in self.state["clocks"]}
        while True:
            self._t["clock_seq"] += 1
            clock_id = f"c{self._t['clock_seq']}"
            if clock_id not in taken:
                break
        self.state["clocks"].append(
            {"id": clock_id, **clock.to_dict(), "kind": kind, "thread_note_id": thread_note_id}
        )
        self._change("clock", None, {"clock": clock_id, "name": clock.name, "filled": 0})
        return f"Clock {clock_id}, {clock.name!r}, a {kind} of {clock.segments} segments."

    def edge(self, seat: str, what: str) -> str:
        """A consequence on the seat's next roll: worse position or less effect, severity 1."""
        self._crew_seat(seat)
        if what not in ("position", "effect"):
            raise TableError("The edge is on position or effect.")
        self._spend_consequence(1)
        edges = self._t["edges"].setdefault(seat, {})
        edges[what] = min(2, edges.get(what, 0) + 1)
        return f"{seat}'s next roll has its {what} made worse."

    def purse(self, change: str, amount: int) -> str:
        ship = engine.Ship.from_dict(self.state["ship"])
        try:
            if change == "gain":
                engine.gain(ship, int(amount))
            elif change == "spend":
                engine.spend(ship, int(amount))
            elif change == "heat":
                engine.add_heat(ship, int(amount))
            else:
                raise TableError("Gain or spend credits, or add heat.")
        except RuleError as exc:
            raise TableError(str(exc)) from None
        self.state["ship"] = {**self.state["ship"], **ship.to_dict()}
        kind = "heat" if change == "heat" else "credits"
        self._change(kind, None, {"credits": ship.credits, "heat": ship.heat, change: amount})
        return f"The crew has {ship.credits} credits and {ship.heat} heat."

    def mark_xp(self, seat: str, track: str) -> str:
        self._crew_seat(seat)
        character = self.character(seat)
        try:
            ready = engine.mark_xp(character, track)
        except RuleError as exc:
            raise TableError(str(exc)) from None
        self._put(seat, character)
        self._change("xp", seat, {"track": track, "xp": character.xp[track]})
        return f"{character.name} marks {track} experience" + (
            " (an advance is ready)." if ready else "."
        )

    def engagement(self, modifier: int, why: str) -> str:
        try:
            dice, pos = engine.engagement_roll(int(modifier), self.rng)
        except RuleError as exc:
            raise TableError(str(exc)) from None
        entry = {
            "t": "roll",
            "seat": "gm",
            "roll": "engagement",
            "dice": list(dice.dice),
            "kept": dice.kept,
            "outcome": dice.outcome.value,
            "position": pos.value,
            "why": str(why)[:500],
            "picked_by": "engine",
        }
        self._add(entry)
        self.roll_log.append({k: v for k, v in entry.items() if k != "t"})
        return f"Engagement: {dice.outcome.value} ({list(dice.dice)}). The job starts {pos.value}."

    def end_scene(self, summary: str) -> str:
        summary = str(summary).strip()
        if not summary:
            raise TableError("End the scene with a short summary of what happened.")
        scene = self.state["scene"]
        so_far = scene.get("summary_so_far", "")
        scene["summary_so_far"] = (f"{so_far}\n" if so_far else "") + summary[:1500]
        scene["closed"] = True
        self.state["spotlight"] = None
        self.state["pending"] = None
        self._close_roll()
        self.narrate(summary)
        return "The scene is over. Frame the next one."

    def end_game(self, summary: str) -> str:
        summary = str(summary).strip()
        if not summary:
            raise TableError("End the game with a summary of how the story ended.")
        self.state["spotlight"] = None
        self.state["pending"] = None
        self._close_roll()
        self._add({"t": "end", "summary": summary[:TEXT_MAX]})
        self.ended = summary
        return "The game is over."

    def take_back(self, seat: str, why: str) -> list[int]:
        """The GM's last words withdrawn when the owner's seat points out its mistake, so the GM
        can say them again right (owner, 2026-12-10). Only words: a roll, a change or a new
        scene stands, since the dice and the sheets already moved on it, so the take-back runs
        back over the GM's narration only to the last entry that is not. Table talk in between
        stays as it is."""
        pending = self.pending
        if pending is None or pending["seat"] != seat or pending["type"] != "move":
            raise StalePendingError("Only the GM's words that wait on your move can be taken back.")
        why = tidy(why, RETRACT_WHY_MAX)
        if not why:
            raise TableError("Say what was wrong with it.")
        gone = taken_back(self.transcript)
        taken: list[int] = []
        for i in range(len(self.transcript) - 1, -1, -1):
            e = self.transcript[i]
            if e.get("t") in ("talk", "thought") or i in gone:
                continue
            if e.get("t") != "narration" or e.get("seat") != "gm":
                break
            taken.append(i)
        if not taken:
            raise TableError("The GM's last move was not words, and dice and changes stand.")
        self._add({"t": "retract", "seat": "gm", "of": sorted(taken), "why": why})
        # The spotlight took this seat off the round; the GM's redo hands it back as it sees fit.
        rnd = self._t["round"]
        if seat not in rnd:
            rnd.insert(0, seat)
        self.state["pending"] = None
        self.state["spotlight"] = None
        return sorted(taken)

    # ---------- a seat's moves ----------

    def move(self, seat: str, text: str, pending_id: str | None = None) -> None:
        self._check(pending_id, seat, "move")
        text = str(text).strip()
        if not text:
            raise TableError("Say what your character does.")
        self._add({"t": "speech", "seat": seat, "text": text[:TEXT_MAX]})
        self.state["pending"] = None

    def say(self, seat: str, text: str, pending_id: str | None = None) -> None:
        """A line spoken on the seat's turn that does not end it: the move is still owed."""
        self._check(pending_id, seat, "move")
        text = str(text).strip()
        if not text:
            raise TableError("Say something.")
        self._add({"t": "speech", "seat": seat, "text": text[:TEXT_MAX], "said": True})

    def thought(self, seat: str, kind: str, text: str, effort: str) -> None:
        """A model's thinking for the owner to read along: never said at the table, never read
        back into a prompt (`entry_line` has no line for it), and kept from a guest."""
        text = str(text or "").strip()
        if text:
            self._add(
                {
                    "t": "thought",
                    "seat": seat,
                    "kind": kind,
                    "effort": effort,
                    "text": text if len(text) <= THOUGHT_MAX else f"…{text[-THOUGHT_MAX:]}",
                }
            )

    def crewmate(self, seat: str, name: str) -> str | None:
        """The crewmate in play a spoken line is for: by full name, else by any one word of it
        ("Vey" for "Dr. Vey"), and only when that names one crewmate; never the speaker."""
        want = " ".join(str(name).split()).casefold()
        if not want:
            return None
        crew = [
            (str(s["seat"]), str(s["sheet"].get("name", "")).casefold())
            for s in self.in_play()
            if s["seat"] != seat
        ]
        for match in (
            [k for k, full in crew if full == want],
            [k for k, full in crew if want in re.findall(r"[^\W_]+", full)],
        ):
            if len(match) == 1:
                return match[0]
            if match:
                return None
        return None

    def crew_reply(self, seat: str, to: str, text: str, limit: int = SPEECH_MAX) -> None:
        """A crewmate's spoken answer to `to`'s line. It is not a turn: the declared move it
        answers still waits on the GM, which `last_live` keeps in view by passing over it."""
        text = tidy(text, limit).strip('"“” ')
        if text:
            self._add({"t": "speech", "seat": seat, "text": text, "said": True, "reply_to": to})

    def talk(self, seat: str, text: str, to: str) -> None:
        """Out-of-character table talk: strategy, a plan, a joke. It never ends a turn and
        nobody's character hears it; `to` names who at the table should answer."""
        if to not in TALK_TO:
            raise TableError(f"Talk to one of {', '.join(TALK_TO)}.")
        text = " ".join(str(text).split())
        if not text:
            raise TableError("Say something to the table.")
        self._add({"t": "talk", "seat": seat, "to": to, "text": text[:TEXT_MAX]})

    def talk_reply(self, seat: str, text: str) -> None:
        """An AI seat's or the GM's answer to table talk."""
        text = tidy(text, TALK_REPLY_MAX)
        if text:
            self._add({"t": "talk", "seat": seat, "text": text, "reply": True})

    def choose(
        self,
        seat: str,
        pending_id: str | None = None,
        *,
        push: bool = False,
        bargain: bool = False,
        trade: str | None = None,
        help_from: str | None = None,
    ) -> str:
        """The seat's choices before an action roll. Returns `rolled` when the engine rolled,
        `pick` when the owner now picks his dice, or `help` when a helper must answer first."""
        pending = self._check(pending_id, seat, "roll")
        if pending["roll"] != "action" or pending["stage"] != "choose":
            raise StalePendingError("This roll is not waiting on a choice.")
        character = self.character(seat)
        if push and bargain:
            raise TableError("Push or take the bargain, not both.")
        if bargain and not pending["options"]["bargain"]:
            raise TableError("The GM offered no bargain on this roll.")
        pos, eff = engine.position(pending["position"]), engine.effect(pending["effect"])
        try:
            if trade == "effect":
                pos, eff = engine.trade_for_effect(pos, eff)
            elif trade == "position":
                pos, eff = engine.trade_for_position(pos, eff)
            elif trade is not None:
                raise TableError("Trade for effect or for position.")
        except RuleError as exc:
            raise TableError(str(exc)) from None
        helper_kind = None
        if help_from is not None:
            helper_kind = self._crew_seat(help_from)["kind"]
            if help_from == seat or self.character(help_from).out:
                raise TableError("The helper must be another crew member still in play.")
        if character.harm[3] and help_from is None:
            raise TableError(f"{character.name} is too badly hurt to act without help.")
        choice = {"push": push, "bargain": bargain, "help": help_from}
        pending.update(position=pos.value, effect=eff.value, choice=choice)
        # A person helping is asked first, unless the owner is helping himself across two of
        # his own seats; a guest is always someone else.
        if helper_kind in HUMAN_KINDS and not (
            helper_kind == "owner" and self.seat(seat)["kind"] == "owner"
        ):
            self._t["held"] = {"roll": pending}
            self._wait_on(
                {"type": "help", "seat": help_from, "for_seat": seat, "action": pending["action"]}
            )
            return "help"
        return self._ready(pending)

    def _ready(self, pending: dict[str, Any]) -> str:
        if not self.picks_own_dice(pending["seat"]):
            self._resolve_action(pending, None)
            return "rolled"
        choice = pending["choice"]
        pool = engine.pool_for(
            self.character(pending["seat"]),
            pending["action"],
            push=choice["push"],
            bargain=choice["bargain"],
            helped=choice["help"] is not None,
        )
        pending.update(stage="pick", pool=pool, picks=2 if pool <= 0 else pool, picked=0)
        self.state["pending"] = pending
        return "pick"

    def answer_help(self, seat: str, pending_id: str | None, help_: bool) -> str:
        self._check(pending_id, seat, "help")
        held = (self._t.get("held") or {}).get("roll")
        if held is None:
            raise StalePendingError("There is no roll waiting on help.")
        self._t["held"] = None
        if not help_:
            held["choice"]["help"] = None
            character = self.character(held["seat"])
            if character.harm[3]:
                self._add(
                    {
                        "t": "change",
                        "kind": "harm",
                        "seat": held["seat"],
                        "detail": {"note": f"{character.name} could not act without help."},
                    }
                )
                self.state["pending"] = None
                return "refused"
        self.state["pending"] = held
        return self._ready(held)

    def _resolve_action(self, pending: dict[str, Any], picked: HiddenRoll | None) -> None:
        seat, choice = pending["seat"], pending["choice"]
        character = self.character(seat)
        helper = self.character(choice["help"]) if choice["help"] else None
        try:
            rolled = engine.action_roll(
                character,
                pending["action"],
                engine.position(pending["position"]),
                engine.effect(pending["effect"]),
                self.rng,
                push=choice["push"],
                bargain=choice["bargain"],
                helper=helper,
                picked=picked.result() if picked is not None else None,
            )
        except RuleError as exc:
            raise TableError(str(exc)) from None
        self._put(seat, character)
        if helper is not None:
            self._put(choice["help"], helper)
            self._change(
                "stress",
                choice["help"],
                {"stress": helper.stress, "by": engine.HELP_COST, "why": "help"},
            )
        if rolled.stress_paid:
            self._change(
                "stress",
                seat,
                {"stress": character.stress, "by": rolled.stress_paid, "why": "push"},
            )
        if rolled.trauma_marked:
            self._change("trauma", seat, {"trauma": list(character.trauma)})
        entry = {
            "t": "roll",
            "seat": seat,
            "roll": "action",
            **rolled.to_dict(),
            "why": pending.get("why", ""),
            "picked_by": "owner" if picked is not None else "engine",
        }
        offer = (pending.get("options") or {}).get("bargain")
        if choice["bargain"] and offer:
            # The GM's next turn is rebuilt from the transcript, so the cost it offered is kept.
            entry["bargain_offer"] = offer
        self._add(entry)
        if picked is None:
            self.roll_log.append({k: v for k, v in entry.items() if k != "t"})
        if rolled.position is Position.DESPERATE:
            attr = engine.ATTRIBUTE_OF[rolled.action]
            engine.mark_xp(character, attr)
            self._put(seat, character)
            self._change("xp", seat, {"track": attr, "xp": character.xp[attr], "why": "desperate"})
        self._t["open_roll"] = {
            "seat": seat,
            "outcome": rolled.outcome.value,
            "cap": rolled.max_severity,
            "left": rolled.max_severity,
            "effect": rolled.effect.value,
            "progress": engine.progress_ticks(rolled.dice, rolled.effect),
            "progress_used": False,
            "bargain": entry.get("bargain_offer"),
        }
        self.state["pending"] = None

    def resist_choice(self, seat: str, pending_id: str | None, resist: bool) -> str:
        """Whether to resist the held consequence. Returns `applied`, `rolled` or `pick`."""
        pending = self._check(pending_id, seat, "roll")
        if pending["roll"] != "resist" or pending["stage"] != "choose":
            raise StalePendingError("This roll is not waiting on a choice.")
        if not resist:
            held = self._take_consequence()
            self.state["pending"] = None
            self._apply(held)
            return "applied"
        if not self.picks_own_dice(seat):
            self._resolve_resist(pending, None)
            return "rolled"
        pool = engine.attribute_rating(self.character(seat), pending["attribute"])
        pending.update(stage="pick", pool=pool, picks=2 if pool <= 0 else pool, picked=0)
        return "pick"

    def _take_consequence(self) -> dict[str, Any]:
        held = (self._t.get("held") or {}).get("consequence")
        if held is None:
            raise StalePendingError("There is no consequence waiting.")
        self._t["held"] = None
        return held

    def _resolve_resist(self, pending: dict[str, Any], picked: HiddenRoll | None) -> None:
        seat = pending["seat"]
        character = self.character(seat)
        before = character.stress
        try:
            got = engine.resist(character, pending["attribute"], self.rng, picked=picked)
        except RuleError as exc:
            raise TableError(str(exc)) from None
        self._put(seat, character)
        held = self._take_consequence()
        entry = {
            "t": "roll",
            "seat": seat,
            "roll": "resist",
            "attribute": pending["attribute"],
            "dice": list(got.dice.dice),
            "kept": got.dice.kept,
            "outcome": got.dice.outcome.value,
            "stress": got.stress,
            "picked_by": "owner" if picked is not None else "engine",
        }
        self._add(entry)
        if picked is None:
            self.roll_log.append({k: v for k, v in entry.items() if k != "t"})
        # The real change, not the cost: a critical at 0 stress clears nothing. A track that
        # filled reset to 0 with a trauma, so there the cost is what was taken.
        by = got.stress if got.new_trauma else character.stress - before
        self._change("stress", seat, {"stress": character.stress, "by": by, "why": "resist"})
        if got.new_trauma:
            self._change("trauma", seat, {"trauma": list(character.trauma)})
        self.state["pending"] = None
        # Resisting takes a level off the harm; a critical takes it all.
        held["level"] = 0 if got.dice.outcome is Outcome.CRITICAL else held["level"] - 1
        self._apply(held)

    def finish_pick(self, picked: HiddenRoll) -> None:
        """The owner's last tap: resolve the waiting roll with his dice."""
        pending = self.pending
        if pending is None or pending["type"] != "roll" or pending["stage"] != "pick":
            raise StalePendingError("No roll is waiting on picks.")
        if pending["roll"] == "action":
            self._resolve_action(pending, picked)
        else:
            self._resolve_resist(pending, picked)

    def deal(self) -> HiddenRoll:
        """Fresh boards for the waiting pick, from the table's RNG."""
        pending = self.pending
        if pending is None or pending.get("stage") != "pick":
            raise StalePendingError("No roll is waiting on picks.")
        return engine.hidden_roll(int(pending["pool"]), self.rng, SIDES)

    # ---------- seats ----------

    def _not_mid_pick(self, seat: str) -> None:
        # Handing the seat away mid-pick must not reroll the dice the owner already saw.
        pending = self.pending
        if pending is not None and pending["seat"] == seat and pending.get("stage") == "pick":
            raise StalePendingError("Finish picking the dice before changing who holds the seat.")

    def take(self, seat: str) -> None:
        found = self._crew_seat(seat)
        # A guest's half-tapped roll is not the owner's to have seen: the runner starts its
        # picks over on fresh boards rather than refusing, so a dead link never strands a seat.
        if found["kind"] != "guest":
            self._not_mid_pick(seat)
        if found["kind"] == "owner":
            raise TableError("You already hold that seat.")
        found["kind"] = "owner"
        found.pop("persona", None)

    def hand(self, seat: str, persona: str) -> None:
        found = self._crew_seat(seat)
        self._not_mid_pick(seat)
        found["kind"] = "persona"
        found["persona"] = persona

    def seat_guest(self, seat: str) -> None:
        """The seat is played through a seat link from now on (R5)."""
        found = self._crew_seat(seat)
        self._not_mid_pick(seat)
        found["kind"] = "guest"
        found.pop("persona", None)
        self._t["had_guest"] = True

    def unseat_guest(self, seat: str) -> bool:
        """A revoked link's seat comes back to the owner, even mid-pick (the runner re-deals the
        roll, as for `take`). False when it is not a guest's."""
        found = self.seat(seat)
        if found["kind"] != "guest":
            return False
        found["kind"] = "owner"
        return True
