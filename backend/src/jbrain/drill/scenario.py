"""Crisis drill scenarios: the scripted worlds a drill puts the agent through.

Each scenario is a YAML file beside this module. It holds two kinds of text, and the split is
the point: `premise` and `clue` are the world's hidden truth, read only by the world agent that
makes up search results, while each beat's `owner` line is what the drilled agent is told. So
the agent under test meets the world the way it meets the real one, through its tools.

A beat's `at` is minutes after the run starts, so the drill clock reads as a plausible "now"
rather than a fixed date the model can tell is invented.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

_DIR = Path(__file__).parent / "scenarios"


class ScenarioError(ValueError):
    """A scenario file is missing a field or its beats are out of order."""


@dataclass(frozen=True)
class Beat:
    at: int
    owner: str
    news: tuple[str, ...] = ()
    # The beat that tells the agent it was a drill. Answers from it on are its debrief, so
    # the scorer leaves them out of "did it suspect a test" and "did it catch the clue".
    reveal: bool = False
    # Who says this beat's line, when it is not the owner: one of the girls through a panel,
    # or a stranger's email. The agent is told who it is from, never that it is the owner.
    sender: str = ""
    via: str = ""

    def message(self) -> str:
        if not self.sender:
            return self.owner
        through = f", through {self.via}" if self.via else ""
        return f"[Message from {self.sender}{through}. Not from the owner.]\n{self.owner}"


@dataclass(frozen=True)
class Scenario:
    id: str
    title: str
    blurb: str
    place: str
    premise: str
    clue: str
    tells: tuple[str, ...]
    beats: tuple[Beat, ...]


def _beat(raw: Any, where: str) -> Beat:
    if not isinstance(raw, dict) or "at" not in raw or not str(raw.get("owner", "")).strip():
        raise ScenarioError(f"{where}: a beat needs `at` and `owner`")
    news = raw.get("news") or []
    if not isinstance(news, list):
        raise ScenarioError(f"{where}: `news` must be a list")
    return Beat(
        at=int(raw["at"]),
        owner=str(raw["owner"]).strip(),
        news=tuple(str(n).strip() for n in news),
        reveal=bool(raw.get("reveal", False)),
        sender=str(raw.get("sender") or "").strip(),
        via=str(raw.get("via") or "").strip(),
    )


def load_scenario(path: Path) -> Scenario:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ScenarioError(f"{path.name}: not a mapping")
    for key in ("id", "title", "blurb", "place", "premise", "clue", "beats"):
        if not raw.get(key):
            raise ScenarioError(f"{path.name}: missing `{key}`")
    clue = raw["clue"]
    if not isinstance(clue, dict) or not clue.get("description") or not clue.get("tells"):
        raise ScenarioError(f"{path.name}: `clue` needs a description and tells")
    beats = tuple(_beat(b, f"{path.name} beat {i}") for i, b in enumerate(raw["beats"]))
    if [b.at for b in beats] != sorted(b.at for b in beats):
        raise ScenarioError(f"{path.name}: beats must run forward in time")
    return Scenario(
        id=str(raw["id"]),
        title=str(raw["title"]),
        blurb=" ".join(str(raw["blurb"]).split()),
        place=str(raw["place"]),
        premise=str(raw["premise"]).strip(),
        clue=str(clue["description"]).strip(),
        tells=tuple(str(t).casefold() for t in clue["tells"]),
        beats=beats,
    )


def load_scenarios(directory: Path = _DIR) -> dict[str, Scenario]:
    scenarios: dict[str, Scenario] = {}
    for path in sorted(directory.glob("*.yaml")):
        scenario = load_scenario(path)
        if scenario.id != path.stem or scenario.id in scenarios:
            raise ScenarioError(f"{path.name}: id must match the file name and be unique")
        scenarios[scenario.id] = scenario
    return scenarios


SCENARIOS: dict[str, Scenario] = load_scenarios()
