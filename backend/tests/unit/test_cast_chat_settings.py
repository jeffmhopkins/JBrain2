"""A chat's Settings: the TVs Jerv may always cast to there without a card (owner, 2026-12-24:
"allow it to cast to a given TV always or all TVs always without a card notification")."""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from jbrain.api import cast_notices as cast_api
from jbrain.settings_store import SqlSettingsStore

CHAT = str(uuid.UUID(int=1))
OTHER = str(uuid.UUID(int=2))
#: The fake store reads no session.
NO_CTX: Any = None
OWNER: Any = SimpleNamespace(id="o", label="owner", kind="owner")
HOUSE = {"tvs": [{"id": "tv-parents", "name": "Parents TV"}, {"id": "tv-big", "name": "Big TV"}]}


class Store(SqlSettingsStore):
    """The real grant logic over a dict instead of the settings table."""

    def __init__(self) -> None:
        self.values: dict[str, Any] = {}

    async def get(self, ctx: Any, key: str, default: Any = None) -> Any:
        got = self.values.get(key, default)
        await asyncio.sleep(0)  # a real read awaits the database: let a racer in
        return got

    async def upsert(self, ctx: Any, key: str, value: Any) -> None:
        self.values[key] = value


class Casts:
    def __init__(self, house: dict[str, Any] | None = HOUSE) -> None:
        self.house = house

    async def tvs(self) -> dict[str, Any]:
        if self.house is None:
            raise HTTPException(503, detail="No cast sidecar on this box.")
        return self.house


def _req(store: Store, casts: Casts | None = None) -> Any:
    state = SimpleNamespace(settings_store=store, cast_notices=casts or Casts())
    return SimpleNamespace(app=SimpleNamespace(state=state))


async def _switch(req: Any, tv: str, on: bool, chat: str = CHAT) -> None:
    await cast_api.switch_chat_tv(chat, tv, cast_api.ChatSwitchIn(on=on), req, OWNER)


async def _all(req: Any, on: bool, chat: str = CHAT) -> None:
    await cast_api.switch_chat_all(chat, cast_api.ChatSwitchIn(on=on), req, OWNER)


async def test_one_tv_always_is_that_tv_in_that_chat_only() -> None:
    store = Store()
    req = _req(store)
    await _switch(req, "tv-parents", True)
    assert await store.cast_granted(NO_CTX, CHAT, "tv-parents")
    assert not await store.cast_granted(NO_CTX, CHAT, "tv-big")
    assert not await store.cast_granted(NO_CTX, OTHER, "tv-parents")
    got = await cast_api.chat_tvs(CHAT, req, OWNER)
    assert got.reachable and not got.all
    assert [(t.id, t.name, t.on, t.always) for t in got.tvs] == [
        ("tv-parents", "Parents TV", True, True),
        ("tv-big", "Big TV", False, False),
    ]
    await _switch(req, "tv-parents", False)
    assert not await store.cast_granted(NO_CTX, CHAT, "tv-parents")
    assert store.values["cast_tv_always"] == {}  # nothing on keeps nothing


async def test_all_tvs_reaches_every_tv_even_one_added_later_and_off_restores_the_picks() -> None:
    store = Store()
    req = _req(store)
    await _switch(req, "tv-big", True)
    await _all(req, True)
    for tv in ("tv-parents", "tv-big", "tv-new"):
        assert await store.cast_granted(NO_CTX, CHAT, tv)
    assert not await store.cast_granted(NO_CTX, OTHER, "tv-big")
    got = await cast_api.chat_tvs(CHAT, req, OWNER)
    assert got.all and all(t.on and t.always for t in got.tvs)
    await _all(req, False)
    assert await store.cast_granted(NO_CTX, CHAT, "tv-big")
    assert not await store.cast_granted(NO_CTX, CHAT, "tv-parents")


async def test_one_tv_off_takes_back_a_cards_this_chat_and_all_off_leaves_them() -> None:
    store = Store()
    req = _req(store)
    await store.grant_casts(NO_CTX, CHAT, ["tv-parents", "tv-big"])
    await store.grant_casts(NO_CTX, OTHER, ["tv-parents"])
    got = await cast_api.chat_tvs(CHAT, req, OWNER)
    shown = {t.id: (t.on, t.always, t.until is not None) for t in got.tvs}
    assert shown == {"tv-parents": (True, False, True), "tv-big": (True, False, True)}
    await _switch(req, "tv-parents", False)
    assert not await store.cast_granted(NO_CTX, CHAT, "tv-parents")
    assert await store.cast_granted(NO_CTX, OTHER, "tv-parents")
    # All TVs off is "back to what was set one by one", so a task run's window stands.
    await _all(req, True)
    await _all(req, False)
    assert await store.cast_granted(NO_CTX, CHAT, "tv-big")
    await _switch(req, "tv-big", False)
    assert not await store.cast_granted(NO_CTX, CHAT, "tv-big")
    assert CHAT not in store.values["cast_tv_grants"]


async def test_one_tv_off_while_all_tvs_is_on_is_refused_not_pretended() -> None:
    store = Store()
    req = _req(store)
    await _all(req, True)
    with pytest.raises(HTTPException) as err:
        await _switch(req, "tv-parents", False)
    assert err.value.status_code == 409
    assert await store.cast_granted(NO_CTX, CHAT, "tv-parents")


async def test_quick_switches_in_a_row_all_land() -> None:
    store = Store()
    req = _req(store)
    await asyncio.gather(
        _switch(req, "tv-parents", True),
        _switch(req, "tv-big", True),
        store.grant_casts(NO_CTX, CHAT, ["tv-twins"]),
    )
    for tv in ("tv-parents", "tv-big", "tv-twins"):
        assert await store.cast_granted(NO_CTX, CHAT, tv)


async def test_a_tv_switched_on_shows_while_the_sidecar_is_down_and_can_be_switched_off() -> None:
    store = Store()
    await _switch(_req(store), "tv-parents", True)
    down = _req(store, Casts(None))
    got = await cast_api.chat_tvs(CHAT, down, OWNER)
    assert not got.reachable
    assert [(t.id, t.name, t.on) for t in got.tvs] == [("tv-parents", "tv-parents", True)]
    with pytest.raises(HTTPException) as err:
        await _switch(down, "tv-big", True)
    assert err.value.status_code == 503
    await _switch(down, "tv-parents", False)
    assert not await store.cast_granted(NO_CTX, CHAT, "tv-parents")


async def test_only_a_tv_the_box_sees_and_a_real_chat_id() -> None:
    store = Store()
    req = _req(store)
    with pytest.raises(HTTPException) as err:
        await _switch(req, "tv-made-up", True)
    assert err.value.status_code == 404
    for bad in ("not-a-uuid", ""):
        with pytest.raises(HTTPException) as err:
            await cast_api.chat_tvs(bad, req, OWNER)
        assert err.value.status_code == 404
        with pytest.raises(HTTPException):
            await _all(req, True, chat=bad)
    assert store.values == {}


@pytest.mark.parametrize(
    "stored",
    [
        None,
        "x",
        [1],
        {CHAT: True},
        {CHAT: {"all": "yes"}},
        {CHAT: {"tvs": "tv-parents"}},
        {CHAT: {"tvs": [1, None, ""]}},
    ],
)
async def test_junk_always_allows_nothing(stored: Any) -> None:
    store = Store()
    if stored is not None:
        store.values["cast_tv_always"] = stored
    assert not await store.cast_granted(NO_CTX, CHAT, "tv-parents")
    assert not await store.cast_granted(NO_CTX, None, "tv-parents")
    await _switch(_req(store), "tv-big", True)
    assert await store.cast_granted(NO_CTX, CHAT, "tv-big")
