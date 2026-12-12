"""The referee's term bound, checked in code (`docs/plans/TRAVELLER_PLAN.md` §5): science
fiction's stock technology that Traveller does not have, caught when the referee's narration
names it and the rules pack's glossary does not.

The owner asked for hard science fiction in Traveller's own terms, never invented science or
buzzwords (2026-12-09). A model drifts into other settings' vocabulary (warp drives, force
fields, transporters), so a narration that uses one is flagged: the referee's next sheet tells
it to drop the word for the book's, and the flag goes into the roll log for the owner's audit.
The list holds only words for things the core rules do not do; anything the pack's glossary
names (a campaign that brings its own) is never flagged.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Final

from jbrain.rpg.traveller.pack import RulesPack

# Each pattern maps to the word shown back to the referee. Plurals and hyphens are allowed.
OFF_BOOK: Final[dict[str, str]] = {
    r"warp[- ]?(?:drive|speed|core|field|bubble|factor)s?": "warp drive",
    r"hyper[- ]?(?:space|drive|jump|lane)s?": "hyperspace",
    r"sub[- ]?space": "subspace",
    # Not teleportation itself: it is one of the book's psionic talents.
    r"transporter (?:room|beam|pad|chief)s?|beamed (?:up|aboard)|beam me up": "transporter",
    r"replicators?": "replicator",
    r"phasers?": "phaser",
    r"blasters?": "blaster",
    r"light ?sabers?": "lightsaber",
    # Not "force field" itself: the book's black globe is one. Not a lone shield: riot shields
    # are kit. Not tractor beams, which some of the line's ship books carry.
    r"(?:deflector|energy) shields?|shields (?:up|down|at \d+)": "deflector shield",
    r"cloaking (?:device|field)s?|cloaked (?:ship|vessel|starship)s?": "cloaking device",
    r"wormholes?|star ?gates?|jump ?gates?": "wormhole or gate",
    r"ansibles?|faster[- ]than[- ]light (?:radio|comms?|messages?)|ftl (?:radio|comms?)": (
        "faster-than-light radio"
    ),
    r"inertial dampe(?:n|ning)ers?|inertial dampening": "inertial dampener",
    r"dilithium": "dilithium",
    r"holodecks?": "holodeck",
    r"quantum (?:drive|engine|computer|core|communicator|tunnel)s?": "quantum technobabble",
    # Stasis is the book's own higher-TL technology; cryosleep is another setting's low berth.
    r"cryo[- ]?(?:sleep|pod|chamber|tube)s?": "cryosleep",
}
_PATTERN: Final = re.compile(
    "|".join(f"(?P<t{i}>\\b(?:{p})\\b)" for i, p in enumerate(OFF_BOOK)), re.IGNORECASE
)
_SHOWN: Final = list(OFF_BOOK.values())


def off_book(text: str, rules: RulesPack | None) -> list[str]:
    """The stock terms `text` names that the pack's glossary does not, in the order met."""
    found: list[str] = []
    for m in _PATTERN.finditer(text):
        group = next(k for k, v in m.groupdict().items() if v)
        label = _SHOWN[int(group[1:])]
        if label in found or _known(rules, (m.group(0), label)):
            continue
        found.append(label)
    return found


def _known(rules: RulesPack | None, names: Iterable[str]) -> bool:
    if rules is None:
        return False
    return any(rules.term(n) is not None for n in names)
