"""A character's save points as the game reads them: a summary for the list, the changes a
revert would make, the moments in play that take one, and a take that never stops a game."""

from __future__ import annotations

import copy
import itertools
from datetime import UTC, datetime
from typing import Any

from jbrain.db.session import SessionContext
from jbrain.rpg import snapshots
from jbrain.rpg.store import CharacterRow, SnapshotRow

OWNER = SessionContext(principal_id="o1", principal_kind="owner")
_AT = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)


def tsheet(
    *,
    name: str = "Ash",
    credits: int = 1000,
    items: list[str] | None = None,
    pilot: int = 1,
    lost_end: int = 0,
    training: str | None = None,
) -> dict[str, Any]:
    full = {"STR": 7, "DEX": 8, "END": 9, "INT": 10, "EDU": 7, "SOC": 6}
    path: dict[str, Any] = {
        "step": "done",
        "age": 34,
        "credits": credits,
        "items": items if items is not None else ["Laser pistol", "Vacc suit"],
        "chars": {"full": full, "lost": {"END": lost_end} if lost_end else {}, "stunned": 0},
        "skills": {"base": {"pilot": pilot, "vacc suit": 0}, "specialities": {}},
    }
    if training:
        path["training"] = {"skill": training, "weeks": 2}
    return {"name": name, "lifepath": path}


def test_a_summary_names_what_tells_save_points_apart() -> None:
    got = snapshots.summary(tsheet(lost_end=3, training="Medic"))
    assert got["name"] == "Ash" and got["credits"] == 1000 and got["age"] == 34
    assert got["upp"] == "786A76"  # current END, after the wound
    assert got["condition"] == "wounded"
    assert got["skills"] == {"Pilot": 1, "Vacc Suit": 0}
    assert got["items"] == ["Laser pistol", "Vacc suit"]
    assert got["training"] == "Medic"


def test_a_sheet_too_broken_to_read_still_has_a_name() -> None:
    assert snapshots.summary({"name": "Rook", "playbook": "Pilot"}) == {"name": "Rook"}
    broken = tsheet()
    broken["lifepath"]["chars"] = {"full": "no"}
    broken["lifepath"]["skills"] = {"base": "no"}
    got = snapshots.summary(broken)
    assert "upp" not in got and got["skills"] == {} and got["credits"] == 1000


def test_changes_say_what_going_back_would_do() -> None:
    then = snapshots.summary(tsheet(credits=1000, items=["Laser pistol", "Vacc suit"]))
    now = snapshots.summary(
        tsheet(credits=250, items=["Vacc suit", "Medkit", "Medkit"], pilot=2, lost_end=4)
    )
    got = snapshots.changes(
        then, now, logs_then={"3": [1], "4": [1]}, logs_now={"3": [1, 2, 3], "4": [9]}
    )
    assert "Credits: Cr250 → Cr1,000" in got
    assert "Condition: wounded → fit" in got
    assert "Skills: Pilot 2 → 1" in got
    assert "Gear back: Laser pistol" in got
    assert "Gear lost: Medkit, Medkit" in got
    assert "Campaign log: the newest 2 lines go" in got
    assert "Campaign log: put back as it was" in got
    assert snapshots.changes(then, then) == []


def test_changes_cut_a_long_list_short() -> None:
    then = snapshots.summary(tsheet(items=[]))
    now = snapshots.summary(tsheet(items=[f"Thing {i}" for i in range(9)]))
    (gone,) = snapshots.changes(then, now)
    assert gone.startswith("Gear lost: Thing 0") and gone.endswith("and 3 more")


def test_changes_cover_name_training_and_a_skill_gained_since() -> None:
    then = snapshots.summary(tsheet(name="Ash", training="Medic"))
    now_sheet = tsheet(name="Ash Vane")
    now_sheet["lifepath"]["skills"]["base"]["medic"] = 0
    got = snapshots.changes(then, snapshots.summary(now_sheet))
    assert "Name: Ash Vane → Ash" in got
    assert "Studying: nothing → Medic" in got
    assert "Skills: Medic 0 → –" in got


SEATS = [
    {"seat": "gm", "kind": "persona"},
    {"seat": "s1", "kind": "owner", "character_id": 7, "sheet": tsheet()},
    {"seat": "s2", "kind": "persona", "character_id": 8, "sheet": tsheet(name="Bo")},
    {"seat": "s3", "kind": "empty"},
]


def change(kind: str, seat: str | None, **detail: Any) -> dict[str, Any]:
    return {"t": "change", "kind": kind, "seat": seat, "detail": detail}


def test_the_moments_in_play_that_take_a_save_point() -> None:
    entries = [
        {"t": "narration", "text": "Hello"},
        change("training", "s1", skill="medic", level=0, weeks=8),  # no period yet
        change("training", "s1", skill="medic", level=1, period="won", raised=True),
        change("training", "s1", skill="medic", level=1, period="lost", raised=False),
        change("heal", "s2", method="first aid", healed={"END": 2}),
        change("heal", "s2", method="surgery", healed={}),  # healed nothing
        change("shop", None, open=True, place="Regina"),
        change("shop", None, open=False, place="Regina"),
        change("combat", None, started=True),
        change("heal", "s9", method="first aid", healed={"END": 1}),  # no such seat
        change("heal", "s1", method="first aid", healed="x"),
        {"t": "change", "kind": "heal", "seat": "s1", "detail": "not a mapping"},
    ]
    got = snapshots.moments(entries, SEATS)
    # One save point per character, named for every moment in the stretch.
    assert [(k, label, c) for k, label, c, _ in got] == [
        (
            "training",
            "Trained medic to level 1; Study period failed: medic; After shopping at Regina;"
            " Healed by first aid",
            7,
        ),
        ("healing", "Healed by first aid; After shopping at Regina", 8),
    ]
    assert got[0][3] is SEATS[1]["sheet"]


def test_a_stun_wearing_off_is_no_moment_but_a_day_of_rest_is() -> None:
    got = snapshots.moments(
        [
            change("heal", "s1", method="stun", healed={"END": 1}),
            change("heal", "s1", method="wake", healed={"awake": True}),
            change("heal", "s2", method="rest", healed={"END": 1}),
        ],
        SEATS,
    )
    assert [(label, c) for _, label, c, _ in got] == [("Healed by rest", 8)]


def test_a_lost_study_period_and_a_shop_with_no_place_are_named_plainly() -> None:
    got = snapshots.moments(
        [change("training", "s1", skill="medic", period="lost")], SEATS[:2]
    ) + snapshots.moments([change("shop", None, open=False)], SEATS[:2])
    assert [label for _, label, _, _ in got] == ["Study period failed: medic", "After shopping"]


class Store:
    def __init__(self) -> None:
        self.rows = {7: CharacterRow(7, "Ash", tsheet(), {}, None, _AT, "traveller")}
        self.snaps: list[SnapshotRow] = []
        self.ids = itertools.count(1)
        self.fail = False

    async def character(self, ctx: SessionContext, number: int) -> CharacterRow | None:
        return self.rows.get(number)

    async def latest_snapshot(self, ctx: SessionContext, character: int) -> SnapshotRow | None:
        mine = [s for s in self.snaps if s.character_id == character]
        return mine[-1] if mine else None

    async def add_snapshot(
        self, ctx: SessionContext, character: int, *, kind: str, label: str, **kw: Any
    ) -> int | None:
        if self.fail:
            raise RuntimeError("db down")
        row = self.rows.get(character)
        if row is None:
            return None
        sheet = kw.get("sheet") or row.sheet
        n = next(self.ids)
        self.snaps.append(
            SnapshotRow(
                n,
                character,
                kind,
                label,
                kind == "manual",
                kw.get("campaign_id"),
                kw.get("game_id"),
                row.name,
                copy.deepcopy(sheet),
                {},
                None,
                {},
                _AT,
            )
        )
        return n


async def test_a_take_skips_a_moment_that_changed_nothing() -> None:
    store = Store()
    take = snapshots.take
    assert await take(store, OWNER, 7, kind="game_start", label="Before")  # type: ignore[arg-type]
    assert await take(store, OWNER, 7, kind="game_end", label="After") is None  # type: ignore[arg-type]
    seat = tsheet(credits=5)
    assert await take(store, OWNER, 7, kind="shop", label="Shop", sheet=seat)  # type: ignore[arg-type]
    assert await take(store, OWNER, 7, kind="shop", label="Again", sheet=seat) is None  # type: ignore[arg-type]
    forced = await take(store, OWNER, 7, kind="game_end", label="After", skip_unchanged=False)  # type: ignore[arg-type]
    assert forced is not None
    assert [s.label for s in store.snaps] == ["Before", "Shop", "After"]
    # A redone write-back takes no second "After" for the same game.
    again = await take(store, OWNER, 7, kind="game_end", label="After", skip_unchanged=False)  # type: ignore[arg-type]
    assert again is None
    assert await take(store, OWNER, 99, kind="game_start", label="x") is None  # type: ignore[arg-type]


async def test_a_take_that_fails_never_raises() -> None:
    store = Store()
    store.fail = True
    assert await snapshots.take(store, OWNER, 7, kind="game_start", label="x") is None  # type: ignore[arg-type]


async def test_one_save_point_covers_a_visit_to_the_outfitting_shop() -> None:
    store = Store()
    now = datetime(2026, 12, 12, 13, 0, tzinfo=UTC)  # an hour after the fake's `_AT`
    # Straight after a game: the sheet matches its "After", and the visit still opens now.
    await store.add_snapshot(OWNER, 7, kind="game_end", label="After", game_id=4)
    first = await snapshots.before_outfitting(store, OWNER, 7, now=now)  # type: ignore[arg-type]
    assert first is not None and store.snaps[-1].label == "Before outfitting"
    store.rows[7] = CharacterRow(7, "Ash", tsheet(credits=1), {}, None, _AT, "traveller")
    assert await snapshots.before_outfitting(store, OWNER, 7, now=now) is None  # type: ignore[arg-type]
    later = now + snapshots.OUTFIT_VISIT
    assert await snapshots.before_outfitting(store, OWNER, 7, now=later)  # type: ignore[arg-type]


async def test_a_visit_s_save_point_that_cannot_be_read_never_stops_the_shop() -> None:
    store = Store()

    async def broken(ctx: SessionContext, character: int) -> None:
        raise RuntimeError("db down")

    store.latest_snapshot = broken  # type: ignore[method-assign]
    now = datetime(2026, 12, 12, 13, 0, tzinfo=UTC)
    assert await snapshots.before_outfitting(store, OWNER, 7, now=now) is None  # type: ignore[arg-type]
