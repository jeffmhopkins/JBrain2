"""Healing: first aid, surgery, medical care, natural healing and waking up.

Core Rulebook p78-79. Points restored go where the caller says (the player decides for first
aid; the book leaves the rest to the table), and the functions refuse a split that does not
add up or heals what is not hurt.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from jbrain.rpg.engine import RuleError
from jbrain.rpg.traveller.characteristics import MENTAL, PHYSICAL, Characteristics, names
from jbrain.rpg.traveller.checks import DM, Check
from jbrain.rpg.traveller.dice import check_face, whole

SURGERY_FAILURE_BASE: Final = 3
CARE_BASE: Final = 3
MENTAL_PER_DAY: Final = 1
# p109: a medikit helps first aid from TL10, more at TL12 and TL14; a TL8 kit adds nothing.
MEDIKIT_DMS: Final = ((14, 3), (12, 2), (10, 1))
# p108: hospital care runs about this much per month per Tech Level; surgery 1D x this x TL.
CARE_MONTHLY_PER_TL: Final = 100
SURGERY_PER_TL: Final = 50
DAYS_PER_MONTH: Final = 30


def medikit_dm(tl: int) -> int:
    """The medikit's DM on a first aid Medic check (p109)."""
    return next((dm for at, dm in MEDIKIT_DMS if tl >= at), 0)


def augment_dm(facility_tl: int, implant_tl: int) -> int:
    """Surgery on an augmented patient: DM- the TLs the implant is ahead of the facility
    (p78-79, p99). An implant at or below the facility's TL is no trouble to it."""
    return -max(0, implant_tl - facility_tl)


def surgery_cost(face: int, tl: int) -> int:
    """1D x Cr50 x the facility's Tech Level (p108)."""
    return check_face(face) * SURGERY_PER_TL * tl


def care_cost(days: int, tl: int) -> int:
    """Hospital care's bill for `days`, the book's monthly rate shared out by the day (p108),
    rounded down as every division in the book is (p5)."""
    return CARE_MONTHLY_PER_TL * tl * days // DAYS_PER_MONTH


def needs_surgery(body: Characteristics) -> bool:
    """All three physical characteristics still damaged after first aid (p78)."""
    return all(k in body.damaged() for k in PHYSICAL)


def can_have_medical_care(body: Characteristics) -> bool:
    """One or two damaged physical characteristics; the book's care needs a sickbay or
    hospital and full bed rest, which the caller checks."""
    hurt = [k for k in PHYSICAL if k in body.damaged()]
    return 0 < len(hurt) <= 2


def _shares(split: Mapping[str, int], points: int) -> dict[str, int]:
    """Check a split before anything changes, so a refused one leaves the patient as found."""
    shares = {k: whole(split[raw], k) for raw, k in zip(split, names(split), strict=True)}
    if any(v < 0 for v in shares.values()) or sum(shares.values()) != points:
        raise RuleError(f"Share out exactly {points} point(s).")
    for k, v in shares.items():
        if v and k not in PHYSICAL:
            raise RuleError(f"{k} is not a physical characteristic.")
    return {k: v for k, v in shares.items() if v}


def _split(body: Characteristics, points: int, split: Mapping[str, int]) -> dict[str, int]:
    shares = _shares(split, points)
    for k, v in shares.items():
        if v > body.wounded(k):
            raise RuleError(f"{k} has only {body.wounded(k)} point(s) to heal.")
    return {k: body.restore(k, v) for k, v in shares.items()}


def even(body: Characteristics, points: int) -> dict[str, int]:
    """Share `points` in turn across the damaged physical characteristics, a point each round,
    most hurt first, for when the book says 'divided evenly'."""
    room = {k: body.wounded(k) for k in PHYSICAL if body.wounded(k) > 0}
    order = sorted(room, key=lambda k: (-room[k], PHYSICAL.index(k)))
    share: dict[str, int] = {}
    left = max(0, points)
    while left and any(room[k] > share.get(k, 0) for k in order):
        for k in order:
            if left and room[k] > share.get(k, 0):
                share[k] = share.get(k, 0) + 1
                left -= 1
    return share


def healable(body: Characteristics, points: int) -> int:
    return min(max(0, points), sum(body.wounded(k) for k in PHYSICAL))


def first_aid(body: Characteristics, medic: Check, split: Mapping[str, int]) -> dict[str, int]:
    """First aid, begun within a minute of the injury (the caller's to judge), restores the
    Medic check's Effect in points, shared as the player likes across damaged physical
    characteristics (p78)."""
    return _split(body, healable(body, medic.effect), split)


def surgery(body: Characteristics, medic: Check, split: Mapping[str, int]) -> dict[str, int]:
    """Surgery heals like first aid; failed, it costs the patient 3 plus the size of the
    failure in points instead (p78: '3 + the Effect', read as the Effect's magnitude, since a
    negative Effect added to 3 would make a worse failure hurt less). Losses go to the
    physical characteristics named in `split`. Returns signed changes."""
    if not needs_surgery(body):
        raise RuleError("Surgery is for a patient with all three physical characteristics hurt.")
    if medic.succeeded:
        return _split(body, healable(body, medic.effect), split)
    loss = SURGERY_FAILURE_BASE + abs(medic.effect)
    shares = _shares(split, loss)
    for k, v in shares.items():
        if v > body.current(k):
            raise RuleError(f"{k} has only {body.current(k)} point(s) left to lose.")
    return {k: -body.lose(k, v) for k, v in shares.items()}


def medical_care_points(end_dm: int, doctor_medic: int) -> int:
    """A day of medical care: 3 + the patient's END DM + the doctor's Medic DM (p78); an
    untrained doctor's is `Skills.check_dm`'s unskilled penalty."""
    return max(0, CARE_BASE + end_dm + doctor_medic)


def medical_care_day(body: Characteristics, doctor_medic: int) -> dict[str, int]:
    if not can_have_medical_care(body):
        raise RuleError("Medical care is for one or two damaged physical characteristics.")
    points = healable(body, medical_care_points(body.dm("END"), doctor_medic))
    return _split(body, points, even(body, points))


def natural_healing_day(body: Characteristics, face: int | None) -> dict[str, int]:
    """A day of full rest: 1D + END DM points (p79). A patient who needs surgery gets only the
    END DM, which with a negative DM makes them worse: the loss goes to the most hurt
    characteristic that still has points, and the caller checks `combat.unconscious` and
    `combat.dead` after. `face` is unused then."""
    end_dm = body.dm("END")
    if needs_surgery(body):
        if end_dm >= 0:
            points = healable(body, end_dm)
            return _split(body, points, even(body, points))
        worst = max(PHYSICAL, key=lambda k: (body.current(k) > 0, body.wounded(k)))
        return {worst: -body.lose(worst, -end_dm)}
    if face is None:
        raise RuleError("Natural healing rolls 1D.")
    check_face(face)
    points = healable(body, face + end_dm)
    return _split(body, points, even(body, points))


def mental_healing_day(body: Characteristics) -> dict[str, int]:
    """INT and EDU heal a point each a day (p79)."""
    return {k: body.restore(k, MENTAL_PER_DAY) for k in MENTAL if body.wounded(k)}


def waking_dm(failed_before: int) -> DM | None:
    """An unconscious Traveller makes an END check each minute, +1 per earlier failure (p79)."""
    return DM("earlier tries to wake", failed_before) if failed_before > 0 else None
