"""Chat background pictures: the theme store's writes, the painter's jobs, the nightly run."""

import io
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from PIL import Image

from jbrain.db.session import SessionContext
from jbrain.settings_store import THEMES_KEY
from jbrain.theme_backgrounds import (
    _OLD_FRAME,
    JOBS_KEY,
    NIGHTLY_DONE_KEY,
    NIGHTLY_DUE_KEY,
    BackgroundPainter,
    Busy,
    NotAvailable,
    fit,
    idea_of,
    nightly_handler,
    positive_idea,
    prompt_for,
)
from jbrain.theme_series import VARIES, color_name, night_turn, series
from jbrain.theme_store import (
    COLOR_KEYS,
    PICKS_KEY,
    BackgroundSettings,
    NoSuchTheme,
    Size,
    ThemeBody,
    ThemeStore,
)
from tests.unit.fakes import FakeSettingsStore

CTX = SessionContext(principal_id="worker", principal_kind="owner")
COLORS = {k: "#123456" for k in COLOR_KEYS}
PHONE = Size(w=1080, h=2400)


def _png(w: int = 576, h: int = 1280, color: str = "teal") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "PNG")
    return buf.getvalue()


def _uuid(n: int) -> str:
    return f"00000000-0000-0000-0000-{n:012d}"


class FakeRows:
    def __init__(self) -> None:
        self.rows: dict[str, tuple[bytes, str, str, datetime]] = {}
        self.when = datetime(2026, 12, 27, tzinfo=UTC)
        self.made = 0

    async def add(self, jpeg: bytes, prompt: str, provenance: str, size: Size) -> str:
        self.made += 1
        image_id = _uuid(self.made)
        self.rows[image_id] = (jpeg, prompt, provenance, self.when)
        return image_id

    async def delete(self, image_ids: list[str]) -> int:
        gone = [i for i in image_ids if self.rows.pop(i, None) is not None]
        return len(gone)

    async def older_than(self, cutoff: datetime) -> list[str]:
        return [i for i, r in self.rows.items() if r[3] < cutoff]

    async def prompt(self, image_id: str) -> str | None:
        row = self.rows.get(image_id)
        return row[1] if row and row[2] == "theme_background" else None


class FakeRenderer:
    def __init__(self, fail: set[int] | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.fail = fail or set()

    async def render_generate(
        self, *, prompt: str, aspect: str | None, resolution: str | None, seed: object = None
    ) -> tuple[bytes, Any, Any]:
        n = len(self.calls)
        self.calls.append({"prompt": prompt, "aspect": aspect, "resolution": resolution})
        if n in self.fail:
            raise RuntimeError("no room beside the model")
        return _png(), None, None


def _body(**bg: Any) -> ThemeBody:
    return ThemeBody(
        name="Night", colors=dict(COLORS), background=BackgroundSettings(**bg) if bg else None
    )


@pytest.fixture
def settings() -> FakeSettingsStore:
    return FakeSettingsStore()


@pytest.fixture
def store(settings: FakeSettingsStore) -> ThemeStore:
    return ThemeStore(lambda: settings)


def _painter(
    store: ThemeStore,
    settings: FakeSettingsStore,
    rows: FakeRows,
    renderer: FakeRenderer | None,
    now: datetime | None = None,
) -> BackgroundPainter:
    return BackgroundPainter(
        store,
        lambda: settings,
        lambda: renderer,
        rows,
        CTX,
        now=lambda: now or datetime(2026, 12, 27, 7, 30, tzinfo=UTC),
    )


async def _work_all(painter: BackgroundPainter) -> None:
    for job in await painter.jobs():
        if job.open:
            await painter._work(job)  # noqa: SLF001 - one pass of the loop, without its wait


# ---- the store ----


async def test_a_saved_theme_keeps_its_pictures_and_a_copy_starts_without(
    store: ThemeStore,
) -> None:
    await store.put(CTX, "mine-a", _body(dim=40))
    await store.change_pictures(CTX, "mine-a", lambda old: [*old, _uuid(1), _uuid(2)])
    # A phone saving darker settings never sends the pictures, and never drops them.
    themes = await store.put(CTX, "mine-a", _body(dim=70, idea="tide pools"))
    bg = themes[0].background
    assert bg is not None and bg.images == [_uuid(1), _uuid(2)] and bg.dim == 70
    assert bg.idea == "tide pools"
    # A phone that predates backgrounds sends none; the set it can't see stays.
    themes = await store.put(CTX, "mine-a", _body())
    assert themes[0].background is not None and themes[0].background.images == [_uuid(1), _uuid(2)]
    themes = await store.put(CTX, "mine-b", _body(dim=40))
    assert themes[1].background is not None and themes[1].background.images == []


async def test_each_conversation_keeps_its_picture_and_new_ones_take_turns(
    store: ThemeStore, settings: FakeSettingsStore
) -> None:
    assert await store.pick(CTX, "mine-a", "s1") is None  # no such theme
    await store.put(CTX, "mine-a", _body(dim=40))
    assert await store.pick(CTX, "mine-a", "s1") is None  # no pictures yet
    await store.change_pictures(CTX, "mine-a", lambda _: [_uuid(1), _uuid(2)])
    first = [await store.pick(CTX, "mine-a", s) for s in ("s1", "s2", "s3")]
    assert first == [_uuid(1), _uuid(2), _uuid(1)]
    assert await store.pick(CTX, "mine-a", "s2") == _uuid(2)  # kept, not the next
    assert settings.values[PICKS_KEY] == [
        ["mine-a/s1", _uuid(1)],
        ["mine-a/s2", _uuid(2)],
        ["mine-a/s3", _uuid(1)],
    ]
    await store.drop_picks(CTX, _uuid(1))
    assert await store.picks(CTX) == {"mine-a/s2": _uuid(2)}
    assert await store.in_use(CTX) == {_uuid(1), _uuid(2)}  # still in the set


async def test_a_long_press_gives_a_chat_another_picture_and_a_new_chat_its_next(
    store: ThemeStore,
) -> None:
    assert await store.shuffle(CTX, "mine-a", "s1") is None  # no such theme
    await store.put(CTX, "mine-a", _body(dim=40))
    assert await store.shuffle(CTX, "mine-a", None) is None  # no pictures yet
    await store.change_pictures(CTX, "mine-a", lambda _: [_uuid(1), _uuid(2), _uuid(3)])
    worn = await store.pick(CTX, "mine-a", "s1")
    for _ in range(20):
        got = await store.shuffle(CTX, "mine-a", "s1")
        assert got is not None and got != worn
        assert await store.pick(CTX, "mine-a", "s1") == got  # it keeps the new one
        worn = got
    # A chat not saved yet: the set's next moves, so the stand-in is what it will get.
    themes = await store.themes(CTX)
    bg = themes[0].background
    assert bg is not None
    showing = bg.images[bg.next]
    got = await store.shuffle(CTX, "mine-a", None)
    assert got is not None and got != showing
    assert await store.pick(CTX, "mine-a", "s-new") == got
    # What the phone shows is never given again either, though the box holds another.
    held = await store.pick(CTX, "mine-a", "s1")
    shown = next(i for i in (_uuid(1), _uuid(2), _uuid(3)) if i != held)
    assert await store.shuffle(CTX, "mine-a", "s1", shown) not in (held, shown)
    # A set of one has nothing else to give, so it gives that one.
    await store.change_pictures(CTX, "mine-a", lambda _: [_uuid(9)])
    assert await store.shuffle(CTX, "mine-a", "s1") == _uuid(9)


async def test_a_view_is_not_given_any_of_its_last_three_again(store: ThemeStore) -> None:
    await store.put(CTX, "mine-a", _body(dim=40))
    five = [_uuid(n) for n in range(1, 6)]
    await store.change_pictures(CTX, "mine-a", lambda _: five)
    given: list[str] = []
    for n in range(40):
        image = await store.pick(CTX, "mine-a", f"r{n}", "research")
        assert image is not None and image not in given[-3:]
        given.append(image)
    assert len(set(given)) == 5  # at random, not one fixed loop of four
    # The long-press skips them too, and its pick counts toward the view's three.
    for _ in range(20):
        got = await store.shuffle(CTX, "mine-a", "r0", None, "research")
        assert got is not None and got not in given[-3:]
        given.append(got)
    # Another view keeps its own three.
    brain = [await store.pick(CTX, "mine-a", f"b{n}", "fullbrain") for n in range(3)]
    assert len(set(brain)) == 3


async def test_a_new_chat_gets_the_stand_in_its_view_showed(store: ThemeStore) -> None:
    await store.put(CTX, "mine-a", _body(dim=40))
    four = [_uuid(n) for n in range(1, 5)]
    await store.change_pictures(CTX, "mine-a", lambda _: four)
    for n in range(30):
        view = ("research", "fullbrain", "notes")[n % 3]
        shown = await store.stand_in(CTX, "mine-a", view)
        assert shown == await store.stand_in(CTX, "mine-a", view)  # it holds until used
        assert await store.pick(CTX, "mine-a", f"c{n}", view) == shown
    # A long-press on a chat not saved yet moves that view's stand-in, and the first
    # message keeps it, noted once among the view's three.
    moved = await store.shuffle(CTX, "mine-a", None, None, "research")
    assert moved is not None and moved == await store.stand_in(CTX, "mine-a", "research")
    assert await store.pick(CTX, "mine-a", "fresh", "research") == moved
    views = await store._views(CTX)  # noqa: SLF001 - the stored three
    assert views.last["mine-a/research"].count(moved) == 1


async def test_a_removed_picture_holds_none_of_the_three_places(store: ThemeStore) -> None:
    await store.put(CTX, "mine-a", _body(dim=40))
    await store.change_pictures(CTX, "mine-a", lambda _: [_uuid(n) for n in range(1, 6)])
    given = [await store.pick(CTX, "mine-a", f"s{n}", "notes") for n in range(3)]
    await store.change_pictures(CTX, "mine-a", lambda old: [i for i in old if i != given[0]])
    for n in range(10):
        image = await store.pick(CTX, "mine-a", f"t{n}", "notes")
        assert image != given[0]
        given.append(image or "")
        assert image not in given[-4:-1]
    # Removing the background takes the views' memory with it.
    await store.clear_background(CTX, "mine-a")
    views = await store._views(CTX)  # noqa: SLF001
    assert views.last == {} and views.nexts == {}


async def test_a_small_set_lets_the_oldest_of_the_three_back_first(store: ThemeStore) -> None:
    await store.put(CTX, "mine-a", _body(dim=40))
    await store.change_pictures(CTX, "mine-a", lambda _: [_uuid(1), _uuid(2), _uuid(3)])
    given = [await store.pick(CTX, "mine-a", f"s{n}", "notes") for n in range(12)]
    # Three pictures can't skip the last three: each is only kept off the last two.
    for n in range(2, 12):
        assert given[n] not in given[n - 2 : n]
    # A set of one has nothing else to give.
    await store.change_pictures(CTX, "mine-a", lambda _: [_uuid(9)])
    assert await store.pick(CTX, "mine-a", "one", "notes") == _uuid(9)
    assert await store.shuffle(CTX, "mine-a", "one", None, "notes") == _uuid(9)


async def test_changing_a_gone_themes_pictures_says_so(store: ThemeStore) -> None:
    with pytest.raises(NoSuchTheme):
        await store.change_pictures(CTX, "mine-a", lambda old: old)


async def test_a_bad_background_drops_alone_and_keeps_its_theme(
    store: ThemeStore, settings: FakeSettingsStore
) -> None:
    good = {"id": "mine-a", "name": "A", "colors": COLORS, "background": {"dim": 40}}
    bad = {"id": "mine-b", "name": "B", "colors": COLORS, "background": {"dim": 5}}
    settings.values[THEMES_KEY] = [good, bad, {"id": "mine-c", "name": "C"}]
    themes = await store.themes(CTX)
    assert [t.id for t in themes] == ["mine-a", "mine-b"]
    assert themes[0].background is not None and themes[1].background is None


async def test_the_picks_cap_lets_the_oldest_go(
    store: ThemeStore, settings: FakeSettingsStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("jbrain.theme_store.PICKS_MAX", 3)
    await store.put(CTX, "mine-a", _body(dim=40))
    await store.change_pictures(CTX, "mine-a", lambda _: [_uuid(1)])
    for s in ("z", "y", "x", "w"):  # keys a sorted object would put in another order
        await store.pick(CTX, "mine-a", s)
    assert list(await store.picks(CTX)) == ["mine-a/y", "mine-a/x", "mine-a/w"]


# ---- making pictures ----


def test_a_picture_is_fitted_to_the_phone_without_stretching() -> None:
    out = Image.open(io.BytesIO(fit(_png(576, 1280), PHONE)))
    assert out.format == "JPEG" and out.size == (1080, 2400)
    # A wide photo is cropped to the phone's shape, not squashed into it.
    left_half_red = Image.new("RGB", (2000, 1000), "red")
    left_half_red.paste(Image.new("RGB", (1000, 1000), "blue"), (1000, 0))
    buf = io.BytesIO()
    left_half_red.save(buf, "PNG")
    crop = Image.open(io.BytesIO(fit(buf.getvalue(), Size(w=500, h=1000))))
    assert crop.size == (500, 1000)


def test_a_photo_is_turned_upright_and_its_exif_left_behind() -> None:
    img = Image.new("RGB", (400, 200), "white")
    exif = Image.Exif()
    exif[0x0112] = 6  # rotate 90 on display
    exif[0x8825] = {2: (40.0, 0.0, 0.0)}  # a GPS latitude
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=exif)
    out = Image.open(io.BytesIO(fit(buf.getvalue(), Size(w=400, h=800))))
    assert out.size == (400, 800)
    assert not out.getexif()


def test_each_picture_of_a_set_takes_the_idea_its_own_way() -> None:
    prompts = {prompt_for("Tide pools at dawn.", n) for n in range(10)}
    assert len(prompts) == 10
    one = prompt_for("Tide pools at dawn.", 0)
    assert one.startswith("Tide pools at dawn, ")
    # Only the picture is described: naming the interface, or what to leave out, draws it.
    for word in ("phone", "text", "message", "watermark", "screen", "no ", "No "):
        assert word not in one, word


@pytest.mark.parametrize(
    ("idea", "kept"),
    [
        (
            "Abstract geometric background, no UI components just a fancy wallpaper.",
            "Abstract geometric background",
        ),
        ("Misty forest without any people", "Misty forest"),
        ("Mountains at dusk. No text.", "Mountains at dusk"),
        ("Northern lights, but no buildings, wide sky", "Northern lights, wide sky"),
        ("no words", "Soft abstract color"),
        ("Nothing but stars", "Nothing but stars"),
        ("A notebook on a desk", "A notebook on a desk"),
        ("no-till farm at dawn", "no-till farm at dawn"),
        ("Cottage, not-so-dark woods", "Cottage, not-so-dark woods"),
        ("Sunset, never ending ocean", "Sunset, never ending ocean"),
        ("Mountains. Not a cloud in the sky", "Mountains. Not a cloud in the sky"),
        ("A city with no cars and neon lights", "A city and neon lights"),
        ("A world without end and stars", "A world and stars"),
        ("Tea; no. 5 perfume", "Tea; no. 5 perfume"),
        ("Snow in Norway, a knot of trees", "Snow in Norway, a knot of trees"),
    ],
)
def test_what_an_idea_asks_to_leave_out_is_never_named(idea: str, kept: str) -> None:
    assert positive_idea(idea) == kept


async def test_a_set_fills_in_as_each_picture_lands(
    store: ThemeStore, settings: FakeSettingsStore
) -> None:
    rows, renderer = FakeRows(), FakeRenderer()
    painter = _painter(store, settings, rows, renderer)
    await store.put(CTX, "mine-a", _body(dim=40))
    job = await painter.start("mine-a", "tide pools", 3, PHONE)
    assert job.state == "waiting"
    await _work_all(painter)
    [done] = await painter.jobs()
    assert (done.state, len(done.made), done.failed) == ("done", 3, 0)
    theme = (await store.themes(CTX))[0]
    assert theme.background is not None and theme.background.images == done.made
    assert {c["aspect"] for c in renderer.calls} == {"phone"}
    assert {c["resolution"] for c in renderer.calls} == {"large"}
    assert all(Image.open(io.BytesIO(rows.rows[i][0])).size == (1080, 2400) for i in done.made)
    assert {rows.rows[i][2] for i in done.made} == {"theme_background"}


async def test_a_job_stops_after_two_failures_in_a_row(
    store: ThemeStore, settings: FakeSettingsStore
) -> None:
    rows, renderer = FakeRows(), FakeRenderer(fail={1, 2, 3})
    painter = _painter(store, settings, rows, renderer)
    await store.put(CTX, "mine-a", _body(dim=40))
    await painter.start("mine-a", "tide pools", 10, PHONE)
    await _work_all(painter)
    [done] = await painter.jobs()
    assert (done.state, len(done.made), done.failed) == ("done", 1, 2)
    assert "no room" in done.error
    assert len(renderer.calls) == 3


async def test_nothing_starts_without_an_image_model(
    store: ThemeStore, settings: FakeSettingsStore
) -> None:
    painter = _painter(store, settings, FakeRows(), None)
    assert not painter.available()
    with pytest.raises(NotAvailable):
        await painter.start("mine-a", "x", 1, None)


async def test_a_theme_deleted_mid_job_takes_its_new_picture_with_it(
    store: ThemeStore, settings: FakeSettingsStore
) -> None:
    rows = FakeRows()
    painter = _painter(store, settings, rows, FakeRenderer())
    await painter.start("mine-gone", "x", 2, None)
    await _work_all(painter)
    [done] = await painter.jobs()
    assert done.state == "failed" and "removed" in done.error
    assert rows.rows == {}


# ---- removing ----


async def test_removing_a_picture_takes_it_off_its_chats_too(
    store: ThemeStore, settings: FakeSettingsStore
) -> None:
    rows = FakeRows()
    painter = _painter(store, settings, rows, FakeRenderer())
    await store.put(CTX, "mine-a", _body(dim=40))
    await painter.start("mine-a", "x", 2, PHONE)
    await _work_all(painter)
    one, two = (await store.themes(CTX))[0].background.images  # type: ignore[union-attr]
    assert await store.pick(CTX, "mine-a", "s1") == one
    await painter.remove("mine-a", one)
    assert one not in rows.rows and two in rows.rows
    assert await store.pick(CTX, "mine-a", "s1") == two  # the chat moves on


async def test_deleting_a_theme_takes_every_picture_it_held(
    store: ThemeStore, settings: FakeSettingsStore
) -> None:
    rows = FakeRows()
    painter = _painter(store, settings, rows, FakeRenderer())
    await store.put(CTX, "mine-a", _body(dim=40))
    await painter.start("mine-a", "x", 2, PHONE)
    await _work_all(painter)
    one, two = (await store.themes(CTX))[0].background.images  # type: ignore[union-attr]
    await store.pick(CTX, "mine-a", "s1")
    _themes, held = await store.delete(CTX, "mine-a")
    await painter.forget(held)
    # Its chats' picks went with it, so nothing keeps a picture of a theme that's gone.
    assert one not in rows.rows and two not in rows.rows
    assert await store.picks(CTX) == {}


async def test_removing_the_background_mid_set_stops_it_and_never_brings_it_back(
    store: ThemeStore, settings: FakeSettingsStore
) -> None:
    rows = FakeRows()
    painter = _painter(store, settings, rows, FakeRenderer())
    await store.put(CTX, "mine-a", _body(dim=40, idea="x", nightly=True))
    for replace in (False, True):
        job = await painter.start("mine-a", "x", 3, PHONE, replace=replace)
        await store.clear_background(CTX, "mine-a")
        await painter.stop("mine-a")
        await painter._work(job)  # noqa: SLF001 - the painter had already picked it up
        assert (await store.themes(CTX))[0].background is None
        assert rows.rows == {}
        await store.put(CTX, "mine-a", _body(dim=40))


async def test_a_stopped_set_stays_stopped_while_its_picture_finishes(
    store: ThemeStore, settings: FakeSettingsStore
) -> None:
    rows = FakeRows()
    painter = _painter(store, settings, rows, FakeRenderer())
    await store.put(CTX, "mine-a", _body(dim=40))

    class StopsMidway(FakeRenderer):
        async def render_generate(self, **kw: Any) -> tuple[bytes, Any, Any]:
            await painter.stop("mine-a")
            return await super().render_generate(**kw)

    painter._renderer = lambda: StopsMidway()  # noqa: SLF001
    job = await painter.start("mine-a", "x", 3, PHONE, replace=True)
    await painter._work(job)  # noqa: SLF001
    [done] = await painter.jobs()
    assert done.state == "failed" and len(rows.rows) == 0


async def test_one_set_per_theme_and_a_few_in_all(
    store: ThemeStore, settings: FakeSettingsStore
) -> None:
    painter = _painter(store, settings, FakeRows(), FakeRenderer())
    await painter.start("mine-a", "x", 1, None)
    with pytest.raises(Busy):
        await painter.start("mine-a", "x", 1, None)
    await painter.start("mine-b", "x", 1, None)
    await painter.start("mine-c", "x", 1, None)
    with pytest.raises(Busy):
        await painter.start("mine-d", "x", 1, None)


async def test_a_photo_joins_the_set(store: ThemeStore, settings: FakeSettingsStore) -> None:
    rows = FakeRows()
    painter = _painter(store, settings, rows, None)  # photos need no image model
    await store.put(CTX, "mine-a", _body(dim=40))
    image_id = await painter.add_photo("mine-a", _png(800, 600), Size(w=720, h=1600))
    assert rows.rows[image_id][2] == "theme_photo"
    assert Image.open(io.BytesIO(rows.rows[image_id][0])).size == (720, 1600)
    with pytest.raises(NoSuchTheme):
        await painter.add_photo("mine-gone", _png(), None)
    assert len(rows.rows) == 1


# ---- every night ----


async def test_the_workflow_only_marks_the_night_due(settings: FakeSettingsStore) -> None:
    at = datetime(2026, 12, 28, 7, 30, tzinfo=UTC)
    out = await nightly_handler(lambda: settings, CTX, now=lambda: at)({})
    assert settings.values[NIGHTLY_DUE_KEY] == at.isoformat() == out["due"]  # type: ignore[index]


async def test_a_night_replaces_each_nightly_set_and_keeps_worn_pictures(
    store: ThemeStore, settings: FakeSettingsStore
) -> None:
    rows = FakeRows()
    painter = _painter(store, settings, rows, FakeRenderer())
    await store.put(CTX, "mine-a", _body(dim=40, idea="tide pools", count=2, nightly=True))
    await store.put(CTX, "mine-b", _body(dim=40, idea="deserts", count=2))
    await painter.start("mine-a", "tide pools", 2, PHONE)
    await painter.start("mine-b", "deserts", 1, PHONE)
    await _work_all(painter)
    old_a = list((await store.themes(CTX))[0].background.images)  # type: ignore[union-attr]
    old_b = list((await store.themes(CTX))[1].background.images)  # type: ignore[union-attr]
    worn = await store.pick(CTX, "mine-a", "s1")

    await nightly_handler(lambda: settings, CTX)({})
    await painter._nightly()  # noqa: SLF001
    await painter._nightly()  # noqa: SLF001 - a second look the same night starts nothing
    assert [j.replace for j in await painter.jobs() if j.open] == [True]
    await _work_all(painter)

    themes = await store.themes(CTX)
    new_a = themes[0].background.images  # type: ignore[union-attr]
    assert len(new_a) == 2 and not set(new_a) & set(old_a)
    assert themes[1].background.images == old_b  # type: ignore[union-attr] - nightly off
    assert worn in rows.rows  # a chat still wears it
    assert [i for i in old_a if i != worn][0] not in rows.rows
    assert await store.pick(CTX, "mine-a", "s1") == worn


async def test_a_failed_night_keeps_yesterdays_set(
    store: ThemeStore, settings: FakeSettingsStore
) -> None:
    rows, renderer = FakeRows(), FakeRenderer()
    painter = _painter(store, settings, rows, renderer)
    await store.put(CTX, "mine-a", _body(dim=40, idea="tide pools", count=3, nightly=True))
    await painter.start("mine-a", "tide pools", 2, PHONE)
    await _work_all(painter)
    old = list((await store.themes(CTX))[0].background.images)  # type: ignore[union-attr]
    renderer.fail = set(range(100))
    await nightly_handler(lambda: settings, CTX)({})
    await painter._nightly()  # noqa: SLF001
    await _work_all(painter)
    assert (await store.themes(CTX))[0].background.images == old  # type: ignore[union-attr]
    assert (await painter.jobs())[-1].state == "failed"


async def test_a_night_sweeps_pictures_nothing_holds_any_more(
    store: ThemeStore, settings: FakeSettingsStore
) -> None:
    rows = FakeRows()
    now = datetime(2026, 12, 29, 7, 30, tzinfo=UTC)
    painter = _painter(store, settings, rows, None, now=now)
    await store.put(CTX, "mine-a", _body(dim=40))
    kept = await painter.add_photo("mine-a", _png(), None)
    rows.rows[_uuid(999)] = (b"", "", "theme_background", now - timedelta(days=3))
    rows.rows[_uuid(998)] = (b"", "", "theme_background", now - timedelta(hours=1))
    rows.rows[kept] = (*rows.rows[kept][:3], now - timedelta(days=3))
    await nightly_handler(lambda: settings, CTX)({})
    await painter._nightly()  # noqa: SLF001
    assert set(rows.rows) == {kept, _uuid(998)}


async def test_jobs_survive_a_restart_and_old_ones_are_let_go(
    store: ThemeStore, settings: FakeSettingsStore
) -> None:
    painter = _painter(store, settings, FakeRows(), FakeRenderer())
    for _ in range(14):
        await painter.start("mine-gone", "x", 1, None)
        await _work_all(painter)
    assert len(settings.values[JOBS_KEY]) == 10  # type: ignore[arg-type]
    settings.values[JOBS_KEY] = [*settings.values[JOBS_KEY], {"id": "junk"}]  # type: ignore[misc]
    again = _painter(store, settings, FakeRows(), FakeRenderer())
    assert len(await again.jobs()) == 10


def test_a_huge_canvas_is_refused_before_it_is_decoded() -> None:
    buf = io.BytesIO()
    Image.new("1", (10_000, 10_000)).save(buf, "PNG")
    with pytest.raises(ValueError, match="too large"):
        fit(buf.getvalue(), PHONE)


def test_a_photos_color_profile_rides_along() -> None:
    buf = io.BytesIO()
    Image.new("RGB", (300, 600), "red").save(buf, "JPEG", icc_profile=b"fake-p3-profile")
    out = Image.open(io.BytesIO(fit(buf.getvalue(), Size(w=320, h=640))))
    assert out.info.get("icc_profile") == b"fake-p3-profile"


def test_a_bomb_past_pillows_own_ceiling_is_refused_the_same_way(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)
    with pytest.raises(ValueError, match="too large"):
        fit(_png(100, 100), PHONE)


async def test_a_night_is_marked_done_only_once_its_sets_are_queued(
    store: ThemeStore, settings: FakeSettingsStore
) -> None:
    painter = _painter(store, settings, FakeRows(), FakeRenderer())
    await store.put(CTX, "mine-a", _body(dim=40, idea="x", nightly=True))
    await nightly_handler(lambda: settings, CTX)({})

    async def boom(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("restart")

    real = painter.start
    painter.start = boom  # type: ignore[method-assign]
    with pytest.raises(RuntimeError):
        await painter._nightly()  # noqa: SLF001
    assert NIGHTLY_DONE_KEY not in settings.values
    painter.start = real  # type: ignore[method-assign]
    await painter._nightly()  # noqa: SLF001
    assert settings.values[NIGHTLY_DONE_KEY] == settings.values[NIGHTLY_DUE_KEY]
    assert [j.replace for j in await painter.jobs()] == [True]


async def test_the_sweep_spares_a_replacing_set_still_being_made(
    store: ThemeStore, settings: FakeSettingsStore
) -> None:
    rows = FakeRows()
    now = datetime(2026, 12, 29, 7, 30, tzinfo=UTC)
    painter = _painter(store, settings, rows, FakeRenderer(), now=now)
    await store.put(CTX, "mine-a", _body(dim=40))
    job = await painter.start("mine-a", "x", 3, PHONE, replace=True)
    rows.rows[_uuid(500)] = (b"", "", "theme_background", now - timedelta(days=2))
    job.made.append(_uuid(500))
    job.state = "making"
    await painter._save_job(job)  # noqa: SLF001
    await painter.sweep()
    assert _uuid(500) in rows.rows


# ---- a set as a series ----


@pytest.mark.parametrize("vary", VARIES)
@pytest.mark.parametrize("count", [1, 4, 6, 10])
def test_every_picture_of_a_series_differs_from_the_rest(vary: str, count: int) -> None:
    plan = series(vary, count)  # type: ignore[arg-type]
    assert len(plan) == count
    assert len({t.phrase for t in plan}) == count


def test_a_short_series_spreads_across_the_wheel_and_a_night_turns_it() -> None:
    assert [t.label for t in series("color", 4)] == [
        "deep teal",
        "ember orange",
        "rose",
        "slate blue",
    ]
    tonight = series("color", 4, turn=night_turn(739000))
    tomorrow = series("color", 4, turn=night_turn(739001))
    assert {t.phrase for t in tonight} != {t.phrase for t in tomorrow}
    assert len({night_turn(d) for d in range(739000, 739010)}) == 10


def test_the_themes_own_colors_name_a_series_of_ten_with_no_repeats() -> None:
    colors = {
        **COLORS,
        "steel": "#7aa7d6",
        "green": "#8fc79a",
        "amber": "#d6b36a",
        "rose": "#d68a96",
        "violet": "#a990d6",
    }
    plan = series("color", 10, palette="theme", colors=colors)
    assert len({t.label for t in plan}) == 10
    assert plan[0].label == "sky blue" and plan[5].label == "deep sky blue"
    assert plan[0].phrase == "in sky blue tones" and plan[0].hue is not None
    # A theme of grays names one gray, and still makes a set that differs.
    gray = series("color", 4, palette="theme", colors=COLORS)
    assert len({t.label for t in gray}) == 4
    assert color_name("#808080")[0] == "slate gray"
    assert color_name("#101830")[0].startswith("deep ")


@pytest.mark.parametrize(
    ("idea", "n", "take"),
    [
        ("Misty mountains, deep teal", 0, "in jade tones"),
        ("Tide pools", 3, None),
        ("A lake, at dusk", 2, "in watercolor"),
    ],
)
def test_a_pictures_idea_reads_back_from_its_prompt(idea: str, n: int, take: str | None) -> None:
    assert idea_of(prompt_for(idea, n, take)) == idea


@pytest.mark.parametrize("n", range(10))
def test_every_lighting_takes_idea_reads_back_commas_and_all(n: int) -> None:
    assert idea_of(prompt_for("Sea cliffs, gulls", n)) == "Sea cliffs, gulls"


def test_accents_that_share_a_shade_still_name_ten_colors() -> None:
    colors = {**COLORS, "steel": "#20b2aa", "green": "#0a4a4a"}
    labels = [t.label for t in series("color", 10, palette="theme", colors=colors)]
    assert len(set(labels)) == 10


def test_an_idea_reads_back_from_a_picture_made_before_the_series_too() -> None:
    old = f"Tide pools at dawn, wrapped in gentle mist. {_OLD_FRAME}"
    assert idea_of(old) == "Tide pools at dawn"
    assert idea_of("Something from elsewhere") == "Something from elsewhere"


async def test_a_set_draws_each_pictures_own_take(
    store: ThemeStore, settings: FakeSettingsStore
) -> None:
    renderer = FakeRenderer()
    painter = _painter(store, settings, FakeRows(), renderer)
    await store.put(CTX, "mine-a", _body(dim=40))
    takes = [t.phrase for t in series("season", 3)]
    await painter.start("mine-a", "tide pools", 3, PHONE, takes=takes)
    # A job saved by an older box has no takes, and gets the lighting ones.
    assert [j.takes for j in await painter.jobs()] == [takes]
    await _work_all(painter)
    assert [c["prompt"].split(". ")[0] for c in renderer.calls] == [
        f"tide pools, {t}" for t in takes
    ]


async def test_a_night_makes_its_set_the_way_the_theme_varies(
    store: ThemeStore, settings: FakeSettingsStore
) -> None:
    renderer = FakeRenderer()
    now = datetime(2026, 12, 29, 7, 30, tzinfo=UTC)
    painter = _painter(store, settings, FakeRows(), renderer, now=now)
    await store.put(
        CTX, "mine-a", _body(idea="dunes", count=4, nightly=True, vary="time", palette="wheel")
    )
    await nightly_handler(lambda: settings, CTX)({})
    await painter._nightly()  # noqa: SLF001
    turn = night_turn(now.date().toordinal())
    [job] = await painter.jobs()
    assert job.takes == [t.phrase for t in series("time", 4, turn=turn)]


async def test_a_pictures_idea_is_read_only_from_the_themes_own_set(
    store: ThemeStore, settings: FakeSettingsStore
) -> None:
    rows = FakeRows()
    painter = _painter(store, settings, rows, FakeRenderer())
    await store.put(CTX, "mine-a", _body(dim=40))
    await store.put(CTX, "mine-b", _body(dim=40))
    await painter.start("mine-a", "tide pools, no boats", 1, PHONE, takes=["in jade tones"])
    await _work_all(painter)
    [made] = (await store.themes(CTX))[0].background.images  # type: ignore[union-attr]
    assert await painter.idea_for("mine-a", made) == "tide pools"
    with pytest.raises(NoSuchTheme):
        await painter.idea_for("mine-b", made)
    photo = await painter.add_photo("mine-a", _png(800, 600), PHONE)
    assert await painter.idea_for("mine-a", photo) is None
