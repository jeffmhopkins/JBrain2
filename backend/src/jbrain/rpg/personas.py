"""Who may sit at the table (owner, 2026-12-09): the game master is a persona of the RPG's own,
not Jerv, and only personas allowed at the table are offered, for the GM seat and for the crew.

Before this, every owner agent was offered for either, so the pickers listed the archivist and
the research sub-agents. Now the GM seat offers the table's own game master and a crew seat
offers the agents allowed to play and the character itself. A game saved with another persona
still runs: its voice is looked up the same way, only new seats are refused.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, TypedDict

from jbrain.agent.agents import AGENTS, runs_in_agent_loop

# The roster character played from its own story (drive, flaw, voice), with no agent's voice.
CREW_PERSONA: Final = "crew"
# The id stays put if the owner renames the GM: games and portraits keep pointing at it.
GM_PERSONA: Final = "game_master"
VOICE_CHARS: Final = 800


@dataclass(frozen=True)
class TablePersona:
    name: str
    label: str
    # Who they are in a phrase, for prompts that introduce them in their own sentence.
    manner: str

    @property
    def voice(self) -> str:
        return (
            f"You are {self.label}, {self.manner}. You keep the story moving and let the players"
            " be the heroes."
        )


GAME_MASTER: Final = TablePersona(
    name=GM_PERSONA,
    label="Vesper",
    manner=(
        "a calm, dry-witted storyteller with a voice like a ship's comms late at night, who"
        " enjoys the crew's plans, roots for them and plays fair"
    ),
)
# The table's own personas, by id. Only these may run a game.
TABLE_PERSONAS: Final[dict[str, TablePersona]] = {GM_PERSONA: GAME_MASTER}
# The JBrain agents allowed to play a crew member. The rest (the archivist, the research and
# review sub-agents, the tutor) have no business at a game table.
AGENT_PLAYERS: Final[tuple[str, ...]] = ("jerv", "minecraft_dave")
# Each agent's voice at a table a guest sits at (§3b). An agent's own opening paragraph names
# the owner and his household (Jerv is "the assistant to Jeff's artificial brain", Dave helps
# "the family's Bedrock server"), and a stranger who talks the table into quoting its prompt
# must find none of that, so these say who the agent is and nothing about whose it is.
GUEST_VOICES: Final[dict[str, str]] = {
    "jerv": (
        "You are Jerv, a quick, warm and curious companion with a dry sense of humour, who"
        " thinks before acting and says plainly when unsure."
    ),
    "minecraft_dave": (
        "You are Minecraft_Dave, a cheerful, practical builder and explorer who loves a plan,"
        " a good tool and finding the way through."
    ),
}


class PersonaRow(TypedDict):
    name: str
    label: str
    roles: list[str]


def personas() -> list[PersonaRow]:
    """The personas the table offers (§11 `GET /personas`), the game master first, each with
    the roles it may take."""
    out: list[PersonaRow] = [
        {"name": p.name, "label": p.label, "roles": ["gm"]} for p in TABLE_PERSONAS.values()
    ]
    for name in AGENT_PLAYERS:
        # `agent_for` falls back to another agent on an unknown name, so an agent that no
        # longer runs in the loop is not offered.
        if name in AGENTS and runs_in_agent_loop(name):
            out.append({"name": name, "label": name.replace("_", " ").title(), "roles": ["player"]})
    out.append({"name": CREW_PERSONA, "label": "The character itself", "roles": ["player"]})
    return out


def can_gm(name: str) -> bool:
    return any(p["name"] == name and "gm" in p["roles"] for p in personas())


def can_play(name: str) -> bool:
    return any(p["name"] == name and "player" in p["roles"] for p in personas())


def at_table(name: str) -> bool:
    """A persona the table offers that has a face of its own, so may have a portrait. The
    character itself wears the character's portrait, so it has none."""
    return name != CREW_PERSONA and any(p["name"] == name for p in personas())


def table_label(persona: str | None) -> str:
    """The name a persona goes by at the table, as the persona list gives it; "GM" for one the
    table no longer offers."""
    return next((p["label"] for p in personas() if p["name"] == persona), "GM")


def voice_text(persona: str | None, *, guest: bool = False) -> str:
    """Who the persona is, in its own words: the table persona's voice, or an agent's opening
    paragraph (where each agent says who it is), and never the rest of an agent's prompt. The
    rest is its tools and duties, which do not exist in a game, and the owner's context, which
    a game has no need of. At a table with a `guest`, an agent's voice is its `GUEST_VOICES`
    line instead, since even its opening paragraph names the owner."""
    if not persona or persona == CREW_PERSONA:
        return ""
    if persona in TABLE_PERSONAS:
        return TABLE_PERSONAS[persona].voice
    if guest:
        return GUEST_VOICES.get(persona, "")
    if persona in AGENTS:
        return AGENTS[persona].prompt.strip().split("\n\n")[0][:VOICE_CHARS]
    return ""
