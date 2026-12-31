"""The debug console's handle on the Minecraft sidecar (MINECRAFT_BEDROCK_PLAN §3a).

The routes are thin proxies; what is pinned here is the behavior an assistant relies
on with no terminal behind it: a stopped server reads as a state rather than a crash,
the sidecar's refusals arrive as refusals, and a restart is a stop-then-start that
honors the grace period rather than docker's 10-second restart.
"""

from __future__ import annotations

import io
import json
import tempfile
import zipfile
from types import SimpleNamespace
from typing import Any, cast

import httpx
import numpy as np
import pytest
from fastapi import HTTPException

from jbrain.api import debug_minecraft as mc
from jbrain.minecraft import client as mc_client
from jbrain.minecraft import render, visited
from jbrain.minecraft import textures as mc_textures
from jbrain.storage import FsBlobStore

SETTINGS: Any = SimpleNamespace(
    minecraft_url="http://host.docker.internal:19180",
    minecraft_token="mc-tok",
    supervisor_token="t",
)
PRINCIPAL: Any = SimpleNamespace(id="x", label="l", kind="capability_token")


class FakeSupervisor:
    def __init__(self, containers: list[dict[str, Any]], *, missing: bool = False) -> None:
        self.containers = containers
        self.missing = missing
        self.calls: list[tuple[str, Any]] = []

    async def get(self, path: str, **_kw: Any) -> httpx.Response:
        self.calls.append(("GET", path))
        req = httpx.Request("GET", f"http://supervisor{path}")
        return httpx.Response(200, json={"containers": self.containers}, request=req)

    async def request(self, method: str, path: str, **kw: Any) -> httpx.Response:
        return await (self.get(path, **kw) if method == "GET" else self.post(path, **kw))

    async def post(self, path: str, **kw: Any) -> httpx.Response:
        self.calls.append(("POST", path))
        req = httpx.Request("POST", f"http://supervisor{path}")
        if self.missing:
            return httpx.Response(404, json={"detail": "unknown"}, request=req)
        return httpx.Response(202, json={"service": kw["json"]["service"]}, request=req)


def _request(sup: FakeSupervisor) -> Any:
    return SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(supervisor_client=sup)),
        state=SimpleNamespace(),
    )


@pytest.fixture
def sidecar(monkeypatch: pytest.MonkeyPatch):
    seen: list[httpx.Request] = []
    replies: dict[str, httpx.Response] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return replies.get(request.url.path, httpx.Response(200, json={"ok": True}))

    monkeypatch.setattr(mc_client, "_transport", httpx.MockTransport(handler))
    return seen, replies


RUNNING = [{"service": "minecraft", "state": "running", "health": "healthy"}]


async def test_status_returns_the_container_and_the_server_side_by_side(sidecar) -> None:
    _, replies = sidecar
    replies["/status"] = httpx.Response(200, json={"state": "running", "version": "1.26"})
    out = await mc.minecraft_status(_request(FakeSupervisor(RUNNING)), SETTINGS, PRINCIPAL)
    assert out["container"]["state"] == "running"
    assert out["server"] == {"state": "running", "version": "1.26"}
    assert out["server_error"] is None


async def test_a_stopped_container_is_not_asked_for_server_status(sidecar) -> None:
    seen, _ = sidecar
    stopped = [{"service": "minecraft", "state": "exited"}]
    out = await mc.minecraft_status(_request(FakeSupervisor(stopped)), SETTINGS, PRINCIPAL)
    assert out["container"]["state"] == "exited"
    assert out["server"] is None
    assert seen == []


async def test_a_container_that_was_never_created_reads_as_none(sidecar) -> None:
    out = await mc.minecraft_status(_request(FakeSupervisor([])), SETTINGS, PRINCIPAL)
    assert out == {"container": None, "server": None, "server_error": None}


async def test_an_unreachable_sidecar_is_named_in_the_status_not_raised(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(_r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(mc_client, "_transport", httpx.MockTransport(refuse))
    out = await mc.minecraft_status(_request(FakeSupervisor(RUNNING)), SETTINGS, PRINCIPAL)
    assert out["server"] is None
    assert "unreachable" in (out["server_error"] or "")


async def test_restart_is_a_stop_then_a_start_never_a_docker_restart() -> None:
    sup = FakeSupervisor(RUNNING)
    await mc.minecraft_restart(_request(sup), SETTINGS, PRINCIPAL)
    assert sup.calls == [("POST", "/stop"), ("POST", "/start")]


async def test_lifecycle_on_a_missing_container_says_to_deploy() -> None:
    with pytest.raises(HTTPException) as exc:
        await mc.minecraft_start(_request(FakeSupervisor([], missing=True)), SETTINGS, PRINCIPAL)
    assert exc.value.status_code == 404
    assert "/debug/update" in str(exc.value.detail)


async def test_console_forwards_the_command_and_its_wait(sidecar) -> None:
    seen, replies = sidecar
    replies["/command"] = httpx.Response(200, json={"command": "list", "lines": ["x"]})
    body = mc.ConsoleIn(command="list", wait_s=5)
    out = await mc.minecraft_console(body, _request(FakeSupervisor(RUNNING)), SETTINGS, PRINCIPAL)
    assert out["lines"] == ["x"]
    assert json.loads(seen[0].content) == {"command": "list", "wait_s": 5.0}


async def test_a_sidecar_refusal_arrives_as_a_refusal(sidecar) -> None:
    _, replies = sidecar
    replies["/command"] = httpx.Response(400, json={"detail": "`stop` is refused"})
    with pytest.raises(HTTPException) as exc:
        await mc.minecraft_console(
            mc.ConsoleIn(command="stop"),
            _request(FakeSupervisor(RUNNING)),
            SETTINGS,
            PRINCIPAL,
        )
    assert exc.value.status_code == 400
    assert "refused" in str(exc.value.detail)


async def test_properties_put_passes_nulls_through_as_removals(sidecar) -> None:
    seen, _ = sidecar
    await mc.minecraft_set_properties(
        mc.PropertiesIn(set={"transport": "nethernet", "allow-list": None}),
        _request(FakeSupervisor(RUNNING)),
        SETTINGS,
        PRINCIPAL,
    )
    assert json.loads(seen[0].content) == {"set": {"transport": "nethernet", "allow-list": None}}


async def test_no_minecraft_url_is_a_503_naming_the_absence() -> None:
    with pytest.raises(HTTPException) as exc:
        await mc.minecraft_snapshots(
            _request(FakeSupervisor(RUNNING)),
            cast(Any, SimpleNamespace(minecraft_url="", minecraft_token="", supervisor_token="t")),
            PRINCIPAL,
        )
    assert exc.value.status_code == 503


async def test_every_sidecar_call_carries_the_bearer(sidecar) -> None:
    seen, _ = sidecar
    await mc.minecraft_snapshots(_request(FakeSupervisor(RUNNING)), SETTINGS, PRINCIPAL)
    assert seen[0].headers["Authorization"] == "Bearer mc-tok"


async def test_a_sidecar_auth_refusal_is_a_deploy_fault_not_a_state(sidecar) -> None:
    _, replies = sidecar
    replies["/snapshots"] = httpx.Response(401, json={"detail": "unauthorized"})
    with pytest.raises(HTTPException) as exc:
        await mc.minecraft_snapshots(_request(FakeSupervisor(RUNNING)), SETTINGS, PRINCIPAL)
    assert exc.value.status_code == 502


async def test_a_missing_token_is_named_instead_of_a_malformed_header() -> None:
    settings: Any = SimpleNamespace(
        minecraft_url="http://host.docker.internal:19180",
        minecraft_token="",
        supervisor_token="t",
    )
    with pytest.raises(HTTPException) as exc:
        await mc.minecraft_snapshots(_request(FakeSupervisor(RUNNING)), settings, PRINCIPAL)
    assert exc.value.status_code == 503
    assert "MINECRAFT_TOKEN" in str(exc.value.detail)


async def test_update_and_probe_pack_reach_their_sidecar_routes(sidecar) -> None:
    seen, replies = sidecar
    replies["/update"] = httpx.Response(202, json={"state": "backing_up"})
    req = _request(FakeSupervisor(RUNNING))
    assert (await mc.minecraft_update(req, SETTINGS, PRINCIPAL))["state"] == "backing_up"
    await mc.minecraft_probe_pack(mc.ProbePackIn(install=False), req, SETTINGS, PRINCIPAL)
    assert [r.url.path for r in seen] == ["/update", "/probe-pack"]
    assert json.loads(seen[1].content) == {"install": False}


async def test_a_supervisor_transport_error_becomes_a_503() -> None:
    class Down:
        async def request(self, *_a: Any, **_k: Any) -> httpx.Response:
            raise httpx.ConnectError("refused")

    req: Any = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(supervisor_client=Down())))
    with pytest.raises(HTTPException) as exc:
        await mc_client.container(req, SETTINGS)
    assert exc.value.status_code == 503 and "supervisor unreachable" in str(exc.value.detail)


async def test_worlds_and_rules_are_read_only_views_of_the_sidecar(sidecar) -> None:
    seen, replies = sidecar
    replies["/worlds"] = httpx.Response(200, json={"slots": [{"id": "slot1"}]})
    req = _request(FakeSupervisor([]))
    assert (await mc.minecraft_worlds(req, SETTINGS, PRINCIPAL))["slots"][0]["id"] == "slot1"
    await mc.minecraft_world_rules("slot2", req, SETTINGS, PRINCIPAL)
    assert [(r.method, r.url.path) for r in seen] == [
        ("GET", "/worlds"),
        ("GET", "/worlds/slot2/rules"),
    ]
    # The owner's worlds are read-only here: the only world-changing routes are a load,
    # the test worlds' own make and reset, each guarded below (§SW4), and the Power Pack
    # switches, which the owner has no other no-terminal way to flip yet (§M10).
    paths = {
        (m, getattr(r, "path", "")) for r in mc.router.routes for m in getattr(r, "methods", ())
    }
    assert {(m, p) for m, p in paths if "worlds" in p and m != "GET"} == {
        ("POST", "/debug/minecraft/worlds/{slot}/load"),
        ("POST", "/debug/minecraft/test-worlds/{slot}"),
        ("POST", "/debug/minecraft/test-worlds/{slot}/reset"),
        ("PUT", "/debug/minecraft/worlds/{slot}/power-pack"),
        ("PUT", "/debug/minecraft/worlds/{slot}/power-pack-transport"),
        # A test world's Beta APIs and the bot's switch (MINECRAFT_BOT_PLAN §B0), each
        # refused for an owner world (below).
        ("POST", "/debug/minecraft/worlds/{slot}/experiments"),
        ("PUT", "/debug/minecraft/worlds/{slot}/bot"),
    }


async def test_the_power_pack_switch_passes_through_and_is_recorded(sidecar) -> None:
    seen, replies = sidecar
    replies["/worlds/slot2/power-pack"] = httpx.Response(
        200, json={"id": "slot2", "power_pack_keep": True, "applies": "now"}
    )
    req = _request(FakeSupervisor([]))
    out = await mc.minecraft_power_pack("slot2", mc.PowerPackIn(on=True), req, SETTINGS, PRINCIPAL)
    assert out["power_pack_keep"] is True
    assert seen[-1].method == "POST" and json.loads(seen[-1].content) == {"on": True}
    assert req.state.debug_detail == "minecraft power pack slot2 on=True"
    replies["/worlds/slot2/power-pack"] = httpx.Response(400, json={"detail": "bad"})
    with pytest.raises(HTTPException) as exc:
        await mc.minecraft_power_pack("slot2", mc.PowerPackIn(on=False), req, SETTINGS, PRINCIPAL)
    assert exc.value.status_code == 400


async def test_travel_reports_the_log_summary(monkeypatch: pytest.MonkeyPatch) -> None:
    async def summary(_maker: Any) -> list[dict[str, Any]]:
        return [{"world": "world", "samples": 3}]

    monkeypatch.setattr(mc.travel, "summary", summary)
    req: Any = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(session_maker=object())),
        state=SimpleNamespace(),
    )
    out = await mc.minecraft_travel(req, PRINCIPAL)
    assert out == {"players": [{"world": "world", "samples": 3}]}
    assert req.state.debug_detail == "minecraft travel summary"


async def test_markers_reports_counts_never_positions(monkeypatch: pytest.MonkeyPatch) -> None:
    row = {"world": "castle", "beacons": 2, "gates_open": 1, "gates_dormant": 0, "as_of": 7.0}

    async def summary(_maker: Any) -> list[dict[str, Any]]:
        return [row]

    monkeypatch.setattr(mc.markers, "summary", summary)
    req: Any = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(session_maker=object())),
        state=SimpleNamespace(),
    )
    assert await mc.minecraft_markers(req, PRINCIPAL) == {"worlds": [row]}
    assert req.state.debug_detail == "minecraft beacon and gate counts"


async def test_scans_reports_counts_per_world_and_player(monkeypatch: pytest.MonkeyPatch) -> None:
    async def summary(_maker: Any) -> list[dict[str, Any]]:
        return [{"world": "slot2", "xuid": "111", "day": 7, "used": 1, "left": 1}]

    monkeypatch.setattr(mc.scans, "summary", summary)
    req: Any = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(session_maker=object())),
        state=SimpleNamespace(),
    )
    out = await mc.minecraft_scans(req, PRINCIPAL)
    assert out == {
        "per_day": 2,
        "players": [{"world": "slot2", "xuid": "111", "day": 7, "used": 1, "left": 1}],
    }
    assert req.state.debug_detail == "minecraft scan counts"


async def test_the_debug_map_serves_a_picture_not_the_world(
    sidecar, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen, replies = sidecar
    asked: list[tuple[Any, ...]] = []

    async def crossed(*args: Any) -> dict[str, str]:
        asked.append(args[2:])
        return {"visited": "eJw"}

    monkeypatch.setattr(visited, "for_slot", crossed)
    replies["/map/tile/the_end/0/1/1.png"] = httpx.Response(200, content=b"\x89PNG")
    req = _request(FakeSupervisor([]))
    req.app.state.session_maker = object()
    resp = await mc.minecraft_map_tile("the_end", 0, 1, 1, req, SETTINGS, PRINCIPAL, layer="biomes")
    assert resp.body == b"\x89PNG" and resp.media_type == "image/png"
    assert seen[-1].url.params["layer"] == "biomes"
    # The ground the travel log saw crossed goes with it, as the owner's map draws it.
    assert asked == [("slot1", "the_end", 0, 1, 1)]
    assert seen[-1].url.params["visited"] == "eJw"
    await mc.minecraft_map_info(req, SETTINGS, PRINCIPAL, slot="slot1", dim="overworld")
    assert [r.url.path for r in seen] == ["/map/tile/the_end/0/1/1.png", "/map/info"]


def test_the_debug_map_bounds_its_tile_like_the_owners() -> None:
    from fastapi.routing import APIRoute

    (route,) = [r for r in mc.router.routes if isinstance(r, APIRoute) and r.path.endswith(".png")]
    bounds = {p.name: p.field_info.metadata for p in route.dependant.path_params}
    for name in ("tx", "tz"):
        limits = {type(m).__name__: m for m in bounds[name]}
        assert limits["Ge"].ge == -200_000 and limits["Le"].le == 200_000


async def test_the_debug_point_and_nearby_pass_their_coordinates_through(sidecar) -> None:
    seen, replies = sidecar
    replies["/map/point"] = httpx.Response(200, json={"source": "survey", "biome": "Plains"})
    replies["/map/nearby"] = httpx.Response(200, json={"nearby": []})
    req = _request(FakeSupervisor([]))
    got = await mc.minecraft_map_point(req, SETTINGS, PRINCIPAL, x=5, z=-6, slot="slot2")
    assert got["biome"] == "Plains"
    await mc.minecraft_map_nearby(req, SETTINGS, PRINCIPAL, x=1, z=2, dim="nether")
    assert dict(seen[0].url.params) == {"slot": "slot2", "dim": "overworld", "x": "5", "z": "-6"}
    assert dict(seen[1].url.params) == {"dim": "nether", "x": "1", "z": "2"}


async def test_the_debug_block_finder_passes_its_search_through(sidecar) -> None:
    seen, replies = sidecar
    replies["/map/find"] = httpx.Response(200, json={"found": []})
    req = _request(FakeSupervisor([]))
    await mc.minecraft_map_find(
        req, SETTINGS, PRINCIPAL, x=1, z=2, blocks="diamond_ore", dim="nether", limit=3
    )
    assert dict(seen[0].url.params) == {
        "slot": "slot1",
        "dim": "nether",
        "x": "1",
        "z": "2",
        "blocks": "diamond_ore",
        "limit": "3",
        "radius": "2048",
    }


async def test_the_debug_item_finder_passes_its_search_through(sidecar) -> None:
    seen, replies = sidecar
    replies["/map/items"] = httpx.Response(200, json={"found": [], "records": 4})
    req = _request(FakeSupervisor([]))
    got = await mc.minecraft_map_items(
        req, SETTINGS, PRINCIPAL, x=1, z=2, items="diamond,elytra", dim="nether", limit=3
    )
    assert got["records"] == 4
    assert dict(seen[0].url.params) == {
        "slot": "slot1",
        "dim": "nether",
        "x": "1",
        "z": "2",
        "items": "diamond,elytra",
        "limit": "3",
        "flush": "0",
    }
    await mc.minecraft_map_items(
        req, SETTINGS, PRINCIPAL, x=0, z=0, items="diamond", radius=48, flush=True
    )
    assert seen[1].url.params["radius"] == "48" and seen[1].url.params["flush"] == "1"


async def test_the_debug_entity_finders_pass_their_search_through(sidecar) -> None:
    """§M4e's box checks: villagers, pets (by owner id or gamertag) and portals, with no
    deep scan charged and nothing else added."""
    seen, replies = sidecar
    replies["/map/villagers"] = httpx.Response(200, json={"found": [], "records": 9})
    replies["/map/pets"] = httpx.Response(200, json={"found": [], "owner_known": True})
    replies["/map/portals"] = httpx.Response(200, json={"portals": [], "broken": 0})
    req = _request(FakeSupervisor([]))
    got = await mc.minecraft_map_villagers(
        req, SETTINGS, PRINCIPAL, x=1, z=2, enchant="mending", radius=300, flush=True
    )
    assert got["records"] == 9
    assert dict(seen[0].url.params) == {
        "slot": "slot1",
        "dim": "overworld",
        "x": "1",
        "z": "2",
        "profession": "",
        "sells": "",
        "enchant": "mending",
        "limit": "5",
        "flush": "1",
        "radius": "300",
    }
    await mc.minecraft_map_pets(
        req, SETTINGS, PRINCIPAL, x=0, z=0, owner="-4294967295", everywhere=True
    )
    pets = dict(seen[1].url.params)
    assert pets["owner"] == "-4294967295" and pets["everywhere"] == "1"
    assert "radius" not in pets and pets["flush"] == "0"
    await mc.minecraft_map_portals(req, SETTINGS, PRINCIPAL, dim="nether", check=False)
    assert dict(seen[2].url.params) == {"slot": "slot1", "check": "0", "dim": "nether"}
    await mc.minecraft_map_portals(req, SETTINGS, PRINCIPAL)
    assert dict(seen[3].url.params) == {"slot": "slot1", "check": "1"}


async def test_the_debug_entities_are_counts_and_the_villages(sidecar) -> None:
    """The map's Villagers and Pets layers for the box check of the 48-block grouping:
    each village's center and jobs, every other list only counted."""
    seen, replies = sidecar
    village = {"id": "v1", "x": -120, "z": -110, "count": 23, "jobs": {"librarian": 4}}
    replies["/map/entities"] = httpx.Response(
        200,
        json={
            "dimension": "overworld",
            "villages": [village],
            "villagers": [{"id": "1"}, {"id": "2"}],
            "villagers_truncated": False,
            "pets": [{"owner": "7", "owner_name": ""}, {"owner": None, "owner_name": ""}],
            "named": [{"name": "Clover"}],
            "traders": 1,
            "live": True,
            "as_of": 5.0,
            "age_s": 3,
            "records": 40,
        },
    )
    req = _request(FakeSupervisor([]))
    got = await mc.minecraft_map_entities(req, SETTINGS, PRINCIPAL, slot="slot2", dim="nether")
    assert dict(seen[0].url.params) == {"slot": "slot2", "dim": "nether"}
    assert got["villages"] == [village] and got["villagers_listed"] == 2
    assert (got["pets"], got["pets_owner_unknown"], got["named"], got["traders"]) == (2, 1, 1, 1)
    assert got["index"]["records"] == 40 and got["live"] is True
    assert "villagers" not in got


async def test_the_debug_structure_index_and_sweep_pass_through(sidecar) -> None:
    seen, replies = sidecar
    replies["/map/structures"] = httpx.Response(200, json={"structures": [], "stale": None})
    replies["/map/structures/sweep"] = httpx.Response(202, json={"state": "running"})
    req = _request(FakeSupervisor([]))
    got = await mc.minecraft_map_structures(req, SETTINGS, PRINCIPAL, slot="slot2", dim="the_end")
    assert got["stale"] is None
    assert dict(seen[0].url.params) == {"slot": "slot2", "dim": "the_end"}
    started = await mc.minecraft_map_sweep(req, SETTINGS, PRINCIPAL, slot="slot2")
    assert started == {"state": "running"}
    assert seen[1].method == "POST" and json.loads(seen[1].content) == {"slot": "slot2"}


async def test_the_debug_timeline_is_counts_for_the_slots_world(
    sidecar, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seen, replies = sidecar
    replies["/worlds"] = httpx.Response(
        200, json={"slots": [{"id": "slot2", "folder": "castle", "exists": True}]}
    )
    asked: list[tuple[str, float, float]] = []

    async def counts(_maker: Any, world: str, start: float, end: float) -> dict[str, Any]:
        asked.append((world, start, end))
        if end <= start:
            raise ValueError("the range must end after it starts")
        return {"world": world, "players": []}

    monkeypatch.setattr(mc.timeline, "counts", counts)
    req: Any = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(session_maker=object())),
        state=SimpleNamespace(),
    )
    out = await mc.minecraft_timeline(req, SETTINGS, PRINCIPAL, 10.0, 20.0, slot="slot2")
    assert out == {"world": "castle", "players": []} and asked == [("castle", 10.0, 20.0)]
    assert req.state.debug_detail == "minecraft timeline counts slot2"
    with pytest.raises(HTTPException) as bad:
        await mc.minecraft_timeline(req, SETTINGS, PRINCIPAL, 20.0, 10.0, slot="slot2")
    assert bad.value.status_code == 422
    with pytest.raises(HTTPException) as empty:
        await mc.minecraft_timeline(req, SETTINGS, PRINCIPAL, 10.0, 20.0, slot="slot4")
    assert empty.value.status_code == 404


# ---- test worlds (§SW4): the token makes, resets and empties only its own


def _worlds(*slots: dict[str, Any]) -> httpx.Response:
    base = {"name": None, "exists": False, "active": False, "test": False}
    return httpx.Response(200, json={"slots": [{**base, **s} for s in slots]})


VID = "v0123456789abcdef"


def _observed(replies: dict[str, httpx.Response], obs: dict[str, Any]) -> None:
    replies["/bot/verb"] = httpx.Response(200, json={"id": VID})
    replies[f"/bot/result/{VID}"] = httpx.Response(200, json={"status": "done", "obs": obs})


def _writes(seen: list[httpx.Request]) -> list[tuple[str, Any]]:
    return [
        (r.url.path, json.loads(r.content) if r.content else None)
        for r in seen
        if r.method == "POST"
    ]


async def test_a_test_world_is_made_only_in_an_empty_slot_and_marked(sidecar) -> None:
    seen, replies = sidecar
    replies["/worlds"] = _worlds({"id": "slot4"}, {"id": "slot2", "name": "Castle Hill"})
    req = _request(FakeSupervisor(RUNNING))
    await mc.minecraft_make_test_world("slot4", mc.TestWorldIn(seed="42"), req, SETTINGS, PRINCIPAL)
    assert _writes(seen) == [
        ("/worlds/slot4/create", {"name": "Test 42", "seed": "42", "wreck": True, "test": True})
    ]
    with pytest.raises(HTTPException) as exc:
        await mc.minecraft_make_test_world(
            "slot2", mc.TestWorldIn(seed="42"), req, SETTINGS, PRINCIPAL
        )
    assert exc.value.status_code == 409 and "Castle Hill" in str(exc.value.detail)
    assert len(_writes(seen)) == 1  # the owner's world is never written


async def test_only_a_test_world_can_be_reset_over_the_token(sidecar) -> None:
    seen, replies = sidecar
    replies["/worlds"] = _worlds(
        {"id": "slot2", "name": "Castle Hill", "exists": True},
        {"id": "slot4", "name": "Test 42", "exists": True, "test": True},
    )
    req = _request(FakeSupervisor(RUNNING))
    with pytest.raises(HTTPException) as exc:
        await mc.minecraft_reset_test_world(
            "slot2", mc.TestResetIn(mode="empty"), req, SETTINGS, PRINCIPAL
        )
    assert exc.value.status_code == 409
    assert _writes(seen) == []
    await mc.minecraft_reset_test_world(
        "slot4", mc.TestResetIn(mode="new_seed", seed="7"), req, SETTINGS, PRINCIPAL
    )
    assert _writes(seen) == [
        ("/worlds/slot4/reset", {"mode": "new_seed", "seed": "7", "wreck": True, "test": True})
    ]


async def test_the_loaded_test_world_waits_for_nobody_to_be_on(sidecar) -> None:
    seen, replies = sidecar
    replies["/worlds"] = _worlds({"id": "slot4", "name": "T", "test": True, "active": True})
    replies["/status"] = httpx.Response(200, json={"players": [{"name": "Mira_P"}]})
    with pytest.raises(HTTPException) as exc:
        await mc.minecraft_reset_test_world(
            "slot4",
            mc.TestResetIn(mode="same_seed"),
            _request(FakeSupervisor(RUNNING)),
            SETTINGS,
            PRINCIPAL,
        )
    assert exc.value.status_code == 409 and "Mira_P" in str(exc.value.detail)
    assert _writes(seen) == []


async def test_a_load_needs_a_world_and_nobody_playing(sidecar) -> None:
    seen, replies = sidecar
    replies["/worlds"] = _worlds({"id": "slot1", "name": "World"}, {"id": "slot5"})
    replies["/status"] = httpx.Response(200, json={"players": []})
    req = _request(FakeSupervisor(RUNNING))
    with pytest.raises(HTTPException) as exc:
        await mc.minecraft_load_world("slot5", req, SETTINGS, PRINCIPAL)
    assert exc.value.status_code == 409  # a load would generate a world there
    await mc.minecraft_load_world("slot1", req, SETTINGS, PRINCIPAL)
    assert _writes(seen) == [("/worlds/slot1/load", None)]
    replies["/status"] = httpx.Response(200, json={"players": [{"name": "BlockyFox"}]})
    with pytest.raises(HTTPException) as exc:
        await mc.minecraft_load_world("slot1", req, SETTINGS, PRINCIPAL)
    assert exc.value.status_code == 409 and "BlockyFox" in str(exc.value.detail)
    # The bot, listed as a player for the map and the sessions, is no one to put out.
    bot = {"name": "JB-Bot", "xuid": "", "bot": True}
    replies["/status"] = httpx.Response(200, json={"players": [bot]})
    await mc.minecraft_load_world("slot1", req, SETTINGS, PRINCIPAL)


async def test_an_idle_test_worlds_reset_doesnt_wait_on_players(sidecar) -> None:
    seen, replies = sidecar
    replies["/worlds"] = _worlds({"id": "slot4", "name": "T", "exists": True, "test": True})
    replies["/status"] = httpx.Response(200, json={"players": [{"name": "Mira_P"}]})
    await mc.minecraft_reset_test_world(
        "slot4",
        mc.TestResetIn(mode="empty"),
        _request(FakeSupervisor(RUNNING)),
        SETTINGS,
        PRINCIPAL,
    )
    # Not loaded, so nobody is put out of the game: the reset goes ahead.
    assert [r.url.path for r in seen] == ["/worlds", "/worlds/slot4/reset"]


async def test_a_slot_the_box_doesnt_have_is_a_404(sidecar) -> None:
    _, replies = sidecar
    replies["/worlds"] = _worlds({"id": "slot1", "name": "World"})
    with pytest.raises(HTTPException) as exc:
        await mc.minecraft_load_world(
            "slot9", _request(FakeSupervisor(RUNNING)), SETTINGS, PRINCIPAL
        )
    assert exc.value.status_code == 404


async def test_a_made_but_ungenerated_owner_world_is_not_a_free_slot(sidecar) -> None:
    seen, replies = sidecar
    replies["/worlds"] = _worlds({"id": "slot4", "seed": "5127"})  # name blanked
    with pytest.raises(HTTPException) as exc:
        await mc.minecraft_make_test_world(
            "slot4",
            mc.TestWorldIn(seed="9"),
            _request(FakeSupervisor(RUNNING)),
            SETTINGS,
            PRINCIPAL,
        )
    assert exc.value.status_code == 409
    assert _writes(seen) == []


async def test_beta_apis_go_only_on_a_test_world_and_only_on(sidecar) -> None:
    seen, replies = sidecar
    replies["/worlds"] = _worlds(
        {"id": "slot2", "name": "Castle Hill", "exists": True},
        {"id": "slot4", "name": "Test 42", "exists": True, "test": True},
    )
    req = _request(FakeSupervisor(RUNNING))
    on = mc.ExperimentsIn(beta_apis=True)
    with pytest.raises(HTTPException) as exc:
        await mc.minecraft_world_experiments("slot2", on, req, SETTINGS, PRINCIPAL)
    assert exc.value.status_code == 409 and "Castle Hill" in str(exc.value.detail)
    assert _writes(seen) == []
    await mc.minecraft_world_experiments("slot4", on, req, SETTINGS, PRINCIPAL)
    assert _writes(seen) == [("/worlds/slot4/experiments", {"beta_apis": True})]
    assert req.state.debug_detail == "minecraft beta apis on slot4"
    with pytest.raises(ValueError):
        mc.ExperimentsIn(beta_apis=False)  # type: ignore[arg-type]


async def test_the_bot_switch_needs_a_flagged_test_world_to_go_on(sidecar) -> None:
    seen, replies = sidecar
    replies["/worlds"] = _worlds(
        {"id": "slot2", "name": "Castle Hill", "exists": True},
        {"id": "slot3", "name": "Plain test", "exists": True, "test": True},
        {"id": "slot4", "name": "Bot lab", "exists": True, "test": True, "beta_apis": True},
    )
    req = _request(FakeSupervisor(RUNNING))
    for slot in ("slot2", "slot3"):
        with pytest.raises(HTTPException) as exc:
            await mc.minecraft_world_bot(slot, mc.BotSwitchIn(on=True), req, SETTINGS, PRINCIPAL)
        assert exc.value.status_code == 409
    assert _writes(seen) == []
    await mc.minecraft_world_bot("slot4", mc.BotSwitchIn(on=True), req, SETTINGS, PRINCIPAL)
    await mc.minecraft_world_bot("slot2", mc.BotSwitchIn(on=False), req, SETTINGS, PRINCIPAL)
    assert _writes(seen) == [
        ("/worlds/slot4/bot", {"on": True}),
        ("/worlds/slot2/bot", {"on": False}),
    ]
    assert req.state.debug_detail == "minecraft bot slot2 on=False"


async def test_the_bot_is_driven_through_the_plain_console(sidecar) -> None:
    """B0 adds no route to drive the bot: `scriptevent jb:bot {json}` is one console
    line, which the console passes through as it does every other."""
    seen, _ = sidecar
    command = 'scriptevent jb:bot {"op":"go_to","id":"g1","to":{"x":10,"y":64,"z":-4}}'
    await mc.minecraft_console(
        mc.ConsoleIn(command=command), _request(FakeSupervisor(RUNNING)), SETTINGS, PRINCIPAL
    )
    assert json.loads(seen[-1].content)["command"] == command


# ---- driving the bot by hand (MINECRAFT_BOT_PLAN §B1a) ---------------------------------

BOT_LAB = {
    "id": "slot4",
    "folder": "slot4",
    "name": "Bot lab",
    "exists": True,
    "active": True,
    "test": True,
    "bot": True,
    "beta_apis": True,
}


def _bot_req(blobs: Any = None) -> Any:
    return SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                session_maker=object(),
                blob_store=blobs or FsBlobStore(tempfile.mkdtemp(prefix="mc-blobs-")),
            )
        ),
        state=SimpleNamespace(),
    )


async def test_the_bot_status_is_the_wrappers_only_in_its_world(sidecar) -> None:
    seen, replies = sidecar
    replies["/bot"] = httpx.Response(200, json={"on": True, "spawned": False})
    replies["/worlds"] = _worlds({"id": "slot1", "name": "Castle Hill", "active": True})
    req = _bot_req()
    with pytest.raises(HTTPException) as exc:
        await mc.minecraft_bot(req, SETTINGS, PRINCIPAL)
    assert exc.value.status_code == 409
    assert [r.url.path for r in seen] == ["/worlds"]  # nothing the bot saw was read
    replies["/worlds"] = _worlds(BOT_LAB)
    assert await mc.minecraft_bot(req, SETTINGS, PRINCIPAL) == {"on": True, "spawned": False}
    assert req.state.debug_detail == "minecraft bot status"


async def test_a_verb_is_refused_unless_the_loaded_world_is_a_bot_test_world(sidecar) -> None:
    seen, replies = sidecar
    for active in (
        {"id": "slot1", "name": "Castle Hill", "exists": True, "active": True},
        {**BOT_LAB, "bot": False},
        {**BOT_LAB, "test": False},
    ):
        replies["/worlds"] = _worlds(active)
        with pytest.raises(HTTPException) as exc:
            await mc.minecraft_bot_verb(
                mc.BotVerbIn(verb="observe"), _bot_req(), SETTINGS, PRINCIPAL
            )
        assert exc.value.status_code == 409
    replies["/worlds"] = _worlds({"id": "slot1", "name": "Castle Hill", "exists": True})
    with pytest.raises(HTTPException):
        await mc.minecraft_bot_verb(mc.BotVerbIn(verb="observe"), _bot_req(), SETTINGS, PRINCIPAL)
    assert _writes(seen) == []
    # A plain name may be a pushed pack's new verb, which the wrapper holds to its shape;
    # anything else isn't a verb at all.
    assert mc.BotVerbIn(verb="dance").verb == "dance"
    for bad in ("Dance", "go-to", "x" * 25, ""):
        with pytest.raises(ValueError):
            mc.BotVerbIn(verb=bad)


async def test_a_verb_passes_through_with_its_args(sidecar) -> None:
    seen, replies = sidecar
    replies["/worlds"] = _worlds(BOT_LAB)
    replies["/bot/verb"] = httpx.Response(200, json={"id": "v1", "result": {"status": "running"}})
    req = _bot_req()
    body = mc.BotVerbIn(verb="go_to", args={"x": 10, "z": -4})
    out = await mc.minecraft_bot_verb(body, req, SETTINGS, PRINCIPAL)
    assert out["id"] == "v1"
    # The bot can't be observed here, so no points are sent, and the trip still goes.
    assert _writes(seen) == [
        ("/bot/verb", {"verb": "observe", "args": {}}),
        ("/bot/verb", {"verb": "go_to", "args": {"x": 10, "z": -4}}),
    ]
    assert req.state.debug_detail == "minecraft bot go_to"


@pytest.mark.parametrize(
    ("verb", "args"),
    [
        ("smelt", {"item": "raw_iron", "count": 3}),
        ("attack", {"mob": "zombie"}),
        ("follow", {"player": "Steve42"}),
        ("sleep", {}),
        ("deposit", {"items": "all_but_kit"}),
        ("withdraw", {"item": "bread", "count": 4}),
    ],
)
async def test_smelt_attack_and_follow_pass_through_with_no_protected_points(
    sidecar, verb: str, args: dict[str, Any]
) -> None:
    # None of them breaks or places a block, so nothing is read before the verb: the
    # wrapper checks the args and resolves follow's player from its own online list.
    seen, replies = sidecar
    replies["/worlds"] = _worlds(BOT_LAB)
    replies["/bot/verb"] = httpx.Response(200, json={"id": "v1", "result": {"status": "running"}})
    req = _bot_req()
    await mc.minecraft_bot_verb(mc.BotVerbIn(verb=verb, args=args), req, SETTINGS, PRINCIPAL)  # type: ignore[arg-type]
    assert _writes(seen) == [("/bot/verb", {"verb": verb, "args": args})]
    assert req.state.debug_detail == f"minecraft bot {verb}"


async def test_go_to_a_place_sends_its_coordinates_not_its_name(
    sidecar, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen, replies = sidecar
    replies["/worlds"] = _worlds(BOT_LAB)
    asked: list[str] = []

    async def for_world(_maker: Any, world: str) -> dict[str, Any]:
        asked.append(world)
        return {
            "places": [
                {
                    "name": "Home",
                    "gamertag": "BlockyFox",
                    "dim": "overworld",
                    "x": 70,
                    "y": 71,
                    "z": 12,
                },
                {
                    "name": "home",
                    "gamertag": "Mira_P",
                    "dim": "overworld",
                    "x": 1,
                    "y": None,
                    "z": 2,
                },
            ]
        }

    monkeypatch.setattr(mc.mc_bot.places, "for_world", for_world)
    req = _bot_req()
    with pytest.raises(HTTPException) as exc:
        await mc.minecraft_bot_verb(
            mc.BotVerbIn(verb="go_to", args={"place": "HOME"}), req, SETTINGS, PRINCIPAL
        )
    assert exc.value.status_code == 409 and "BlockyFox, Mira_P" in str(exc.value.detail)
    with pytest.raises(HTTPException) as exc:
        await mc.minecraft_bot_verb(
            mc.BotVerbIn(verb="go_to", args={"place": "Mine"}), req, SETTINGS, PRINCIPAL
        )
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        await mc.minecraft_bot_verb(
            mc.BotVerbIn(verb="go_to", args={"place": 3}), req, SETTINGS, PRINCIPAL
        )
    assert exc.value.status_code == 422
    body = mc.BotVerbIn(verb="go_to", args={"place": "home", "by": "mira_p"})
    await mc.minecraft_bot_verb(body, req, SETTINGS, PRINCIPAL)
    assert _writes(seen)[-1] == (
        "/bot/verb",
        {
            "verb": "go_to",
            "args": {"place": {"name": "home", "dim": "overworld", "x": 1, "y": None, "z": 2}},
        },
    )
    assert asked == ["slot4"] * 3  # a bad name is refused before any read


async def test_collect_and_place_send_the_points_near_the_bot_first(
    sidecar, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen, replies = sidecar
    replies["/worlds"] = _worlds(BOT_LAB)
    # A stale last-seen position: the points are sent for where a fresh observe says.
    replies["/bot"] = httpx.Response(200, json={"position": {"x": -900, "y": 64, "z": 0}})
    _observed(replies, {"pos": {"x": 100, "y": 64, "z": 0}, "dim": "overworld"})
    replies["/bot/protect"] = httpx.Response(200, json={"points": 1, "loaded": True})
    near = {"dim": "overworld", "x": 120, "y": 64, "z": 10}
    far = {"dim": "overworld", "x": 1000, "y": 64, "z": 0}

    async def gather(_maker: Any, world: str) -> list[dict[str, Any]]:
        assert world == "slot4"
        return [near, far, {**near, "dim": "nether"}]

    monkeypatch.setattr(mc.mc_bot, "gather", gather)
    body = mc.BotVerbIn(verb="collect", args={"block": "oak_log", "count": 5})
    await mc.minecraft_bot_verb(body, _bot_req(), SETTINGS, PRINCIPAL)
    center = {"dim": "overworld", "x": 100, "z": 0}
    assert _writes(seen) == [
        ("/bot/verb", {"verb": "observe", "args": {}}),
        ("/bot/protect", {"points": [near], "center": center}),
        ("/bot/verb", {"verb": "collect", "args": {"block": "oak_log", "count": 5}}),
    ]
    waited = [r for r in seen if r.url.path == f"/bot/result/{VID}"]
    assert waited[0].url.params["wait_s"] == str(mc.BOT_OBSERVE_WAIT_S)
    seen.clear()
    await mc.minecraft_bot_verb(
        mc.BotVerbIn(verb="place", args={"block": "dirt"}), _bot_req(), SETTINGS, PRINCIPAL
    )
    assert [w[0] for w in _writes(seen)] == ["/bot/verb", "/bot/protect", "/bot/verb"]
    # A shear too: a sheep in a player's pen, near their bed or place, is theirs.
    seen.clear()
    await mc.minecraft_bot_verb(
        mc.BotVerbIn(verb="shear", args={}), _bot_req(), SETTINGS, PRINCIPAL
    )
    assert [w[0] for w in _writes(seen)] == ["/bot/verb", "/bot/protect", "/bot/verb"]
    # In the nether, only the nether's points near it go.
    _observed(replies, {"pos": {"x": 120, "y": 40, "z": 10}, "dim": "nether"})
    seen.clear()
    await mc.minecraft_bot_verb(body, _bot_req(), SETTINGS, PRINCIPAL)
    assert _writes(seen)[1] == (
        "/bot/protect",
        {"points": [{**near, "dim": "nether"}], "center": {"dim": "nether", "x": 120, "z": 10}},
    )


async def test_go_to_sends_the_points_for_its_climbs_and_goes_without_them(
    sidecar, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen, replies = sidecar
    replies["/worlds"] = _worlds(BOT_LAB)
    _observed(replies, {"pos": {"x": 100, "y": 64, "z": 0}, "dim": "overworld"})
    replies["/bot/protect"] = httpx.Response(200, json={"points": 0, "loaded": True})

    async def gather(_maker: Any, _world: str) -> list[dict[str, Any]]:
        return []

    monkeypatch.setattr(mc.mc_bot, "gather", gather)
    body = mc.BotVerbIn(verb="go_to", args={"x": 140, "z": 0})
    await mc.minecraft_bot_verb(body, _bot_req(), SETTINGS, PRINCIPAL)
    assert [w[0] for w in _writes(seen)] == ["/bot/verb", "/bot/protect", "/bot/verb"]
    assert _writes(seen)[-1][1]["verb"] == "go_to"
    # Points the pack didn't confirm, or a sidecar error or a body that isn't JSON on the
    # way: the trip goes anyway, and the pack digs nothing.
    for answer in (
        httpx.Response(200, json={"points": 0, "loaded": False}),
        httpx.Response(502, json={"detail": "bad gateway"}),
        httpx.Response(200, text="not json"),
    ):
        replies["/bot/protect"] = answer
        seen.clear()
        await mc.minecraft_bot_verb(body, _bot_req(), SETTINGS, PRINCIPAL)
        assert _writes(seen)[-1][1]["verb"] == "go_to"


async def test_collect_is_refused_when_the_bot_cant_be_observed(
    sidecar, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen, replies = sidecar
    replies["/worlds"] = _worlds(BOT_LAB)

    async def gather(_maker: Any, _world: str) -> list[dict[str, Any]]:
        raise AssertionError("nothing is read before the bot is placed")

    monkeypatch.setattr(mc.mc_bot, "gather", gather)
    body = mc.BotVerbIn(verb="collect", args={"block": "oak_log", "count": 5})
    replies["/bot/verb"] = httpx.Response(200, json={"id": "not-an-id"})
    with pytest.raises(HTTPException) as exc:
        await mc.minecraft_bot_verb(body, _bot_req(), SETTINGS, PRINCIPAL)
    assert exc.value.status_code == 409
    for answer in (
        {"status": "failed", "why": "no bot"},
        {"status": "sent"},
        {"status": "done", "obs": {"pos": {"x": 1, "y": 2, "z": 3}, "dim": "mars"}},
        {"status": "done", "obs": {"pos": {"x": True, "z": 3}, "dim": "overworld"}},
    ):
        replies["/bot/verb"] = httpx.Response(200, json={"id": VID})
        replies[f"/bot/result/{VID}"] = httpx.Response(200, json=answer)
        with pytest.raises(HTTPException) as exc:
            await mc.minecraft_bot_verb(body, _bot_req(), SETTINGS, PRINCIPAL)
        assert exc.value.status_code == 409 and "can't tell where the bot is" in exc.value.detail
    assert [w[0] for w in _writes(seen)] == ["/bot/verb"] * 5


async def test_collect_is_refused_unless_every_near_point_lands(
    sidecar, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen, replies = sidecar
    replies["/worlds"] = _worlds(BOT_LAB)
    replies["/bot/protect"] = httpx.Response(200, json={"points": 1, "loaded": False})
    _observed(replies, {"pos": {"x": 0, "y": 64, "z": 0}, "dim": "overworld"})
    points = [{"dim": "overworld", "x": i, "y": 64, "z": 0} for i in range(3)]

    async def gather(_maker: Any, _world: str) -> list[dict[str, Any]]:
        return points

    monkeypatch.setattr(mc.mc_bot, "gather", gather)
    body = mc.BotVerbIn(verb="collect", args={"block": "oak_log", "count": 5})
    with pytest.raises(HTTPException) as exc:
        await mc.minecraft_bot_verb(body, _bot_req(), SETTINGS, PRINCIPAL)
    assert exc.value.status_code == 409 and "didn't confirm" in str(exc.value.detail)
    # Too many near the bot: refused, never cut.
    points[:] = [{"dim": "overworld", "x": i % 40, "y": 64, "z": i // 40} for i in range(600)]
    seen.clear()
    with pytest.raises(HTTPException) as exc:
        await mc.minecraft_bot_verb(body, _bot_req(), SETTINGS, PRINCIPAL)
    assert exc.value.status_code == 409 and "600 protected points" in str(exc.value.detail)
    assert [w[0] for w in _writes(seen)] == ["/bot/verb"]  # only the observe


async def test_a_result_is_polled_with_its_wait(sidecar) -> None:
    seen, replies = sidecar
    replies["/bot/result/v0123456789abcdef"] = httpx.Response(200, json={"status": "done"})
    req = _bot_req()
    out = await mc.minecraft_bot_result("v0123456789abcdef", req, SETTINGS, PRINCIPAL, 12.0)
    assert out == {"status": "done"}
    assert seen[-1].url.params["wait_s"] == "12.0"
    assert req.state.debug_detail == "minecraft bot result v0123456789abcdef"
    replies["/bot/result/v0123456789abcdef"] = httpx.Response(404, json={"detail": "expired"})
    with pytest.raises(HTTPException) as exc:
        await mc.minecraft_bot_result("v0123456789abcdef", req, SETTINGS, PRINCIPAL, 0.0)
    assert exc.value.status_code == 404


async def test_a_pack_push_goes_to_the_sidecar_only_for_the_bot_world(sidecar) -> None:
    seen, replies = sidecar
    replies["/worlds"] = _worlds(BOT_LAB)
    replies["/bot/pack"] = httpx.Response(
        200, json={"pushed": {"scripts/bot.js": "ab"}, "reload": []}
    )
    req = _bot_req()
    body = mc.BotPackIn(files={"scripts/bot.js": "// body"})
    out = await mc.minecraft_bot_pack(body, req, SETTINGS, PRINCIPAL)
    assert out["pushed"] == {"scripts/bot.js": "ab"}
    assert _writes(seen) == [("/bot/pack", {"files": {"scripts/bot.js": "// body"}})]
    assert req.state.debug_detail == "minecraft bot pack ['scripts/bot.js']"
    seen.clear()
    await mc.minecraft_bot_pack(mc.BotPackIn(reset=True), _bot_req(), SETTINGS, PRINCIPAL)
    assert _writes(seen) == [("/bot/pack", {"reset": True})]
    # The new verbs the scripts add go along, or alone.
    seen.clear()
    verbs = {"dance": {"args": {"n": "int"}}}
    req = _bot_req()
    await mc.minecraft_bot_pack(mc.BotPackIn(verbs=verbs), req, SETTINGS, PRINCIPAL)
    assert _writes(seen) == [("/bot/pack", {"files": {}, "verbs": verbs})]
    assert req.state.debug_detail == "minecraft bot pack [] verbs ['dance']"
    for bad in (
        mc.BotPackIn(),
        mc.BotPackIn(files={"scripts/bot.js": "x"}, reset=True),
        mc.BotPackIn(verbs=verbs, reset=True),
    ):
        with pytest.raises(HTTPException) as exc:
            await mc.minecraft_bot_pack(bad, _bot_req(), SETTINGS, PRINCIPAL)
        assert exc.value.status_code == 422
    # Not the bot's world: nothing is written.
    replies["/worlds"] = _worlds({"id": "slot1", "name": "Castle Hill", "exists": True})
    seen.clear()
    with pytest.raises(HTTPException):
        await mc.minecraft_bot_pack(body, _bot_req(), SETTINGS, PRINCIPAL)
    assert _writes(seen) == []


@pytest.mark.parametrize(
    "files",
    [
        {"manifest.json": "{}"},
        {"scripts/../manifest.json": "{}"},
        {"scripts/sub/bot.js": "x"},
        {f"scripts/f{i}.js": "x" for i in range(9)},
    ],
)
def test_a_pack_push_takes_only_plain_scripts(files: dict[str, str]) -> None:
    with pytest.raises(ValueError):
        mc.BotPackIn(files=files)


async def test_a_look_renders_the_bots_view_as_a_png(sidecar) -> None:
    seen, replies = sidecar
    replies["/worlds"] = _worlds(BOT_LAB)
    replies["/bot/verb"] = httpx.Response(200, json={"id": VID, "result": {"status": "running"}})
    replies[f"/bot/result/{VID}"] = httpx.Response(200, json={"status": "done", "count": 1})
    pal = render.PAL
    view = {
        "o": [-1, 63, -1],
        "s": [3, 3, 3],
        "p": ["grass_block", "air"],
        "r": f"{pal[0]}9{pal[1]}i",
        "c": [[95, 159, 53], None],
        "clear": [False, False],
        "bot": {"x": 0.5, "y": 64, "z": 0.5, "d": [0, 0, -1]},
        "ents": [],
        "t": 6000,
    }
    replies[f"/bot/view/{VID}"] = httpx.Response(200, json=view)
    req = _bot_req()
    out = await mc.minecraft_bot_look(mc.BotLookIn(camera="chase"), req, SETTINGS, PRINCIPAL)
    assert out.media_type == "image/png" and bytes(out.body).startswith(b"\x89PNG")
    assert _writes(seen) == [("/bot/verb", {"verb": "look", "args": {}})]
    assert req.state.debug_detail == "minecraft bot look chase"
    # A look that didn't finish is a 409 with the pack's reason.
    replies[f"/bot/result/{VID}"] = httpx.Response(
        200, json={"status": "refused", "why": "too varied: a smaller look fits"}
    )
    with pytest.raises(HTTPException) as exc:
        await mc.minecraft_bot_look(mc.BotLookIn(), _bot_req(), SETTINGS, PRINCIPAL)
    assert exc.value.status_code == 409 and "too varied" in str(exc.value.detail)
    # Not the bot's world: no look is sent.
    replies["/worlds"] = _worlds({"id": "slot1", "name": "Castle Hill", "exists": True})
    seen.clear()
    with pytest.raises(HTTPException):
        await mc.minecraft_bot_look(mc.BotLookIn(), _bot_req(), SETTINGS, PRINCIPAL)
    assert _writes(seen) == []


def _texture_zip() -> bytes:
    """A synthetic set (never Mojang's): grass_block's top a red 16 x 16."""
    from PIL import Image

    png = io.BytesIO()
    Image.new("RGBA", (16, 16), (200, 30, 30, 255)).save(png, "PNG")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("blocks.json", json.dumps({"grass": {"textures": "red"}}))
        zf.writestr(
            "terrain_texture.json",
            json.dumps({"texture_data": {"red": {"textures": "textures/blocks/red"}}}),
        )
        zf.writestr("blocks/red.png", png.getvalue())
    return buf.getvalue()


async def test_a_look_is_textured_when_the_box_keeps_the_set(sidecar, monkeypatch) -> None:
    import hashlib

    monkeypatch.setattr(mc_textures, "_cache", None)
    seen, replies = sidecar
    data = _texture_zip()
    sha = hashlib.sha256(data).hexdigest()
    replies["/status"] = httpx.Response(200, json={"textures": {"state": "ok", "sha256": sha}})
    replies["/bot/textures"] = httpx.Response(200, content=data)
    replies["/worlds"] = _worlds(BOT_LAB)
    replies["/bot/verb"] = httpx.Response(200, json={"id": VID, "result": {"status": "running"}})
    replies[f"/bot/result/{VID}"] = httpx.Response(200, json={"status": "done", "count": 1})
    pal = render.PAL
    replies[f"/bot/view/{VID}"] = httpx.Response(
        200,
        json={
            "o": [-4, 62, -4],
            "s": [9, 4, 9],
            "p": ["grass_block", "air"],
            "r": f"{pal[0]}4i{pal[1]}4i",
            "c": [[95, 159, 53], None],
            "clear": [False, False],
            "bot": {"x": 0.5, "y": 64, "z": 0.5, "d": [0, -0.6, -0.8]},
            "ents": [],
            "t": 6000,
        },
    )
    blobs = FsBlobStore(tempfile.mkdtemp(prefix="mc-blobs-"))
    out = await mc.minecraft_bot_look(mc.BotLookIn(), _bot_req(blobs), SETTINGS, PRINCIPAL)
    assert out.headers["x-textured"] == "1"
    from PIL import Image

    img = Image.open(io.BytesIO(bytes(out.body))).convert("RGB")
    r, g, _ = np.asarray(img)[img.height - 3, img.width // 2]
    assert r > g  # the red texture, not the flat green
    # Kept through storage by its digest: the next api start needn't ask the sidecar.
    assert await blobs.namespace(mc_textures.NAMESPACE).exists(sha)
    flat = await mc.minecraft_bot_look(
        mc.BotLookIn(textures=False), _bot_req(blobs), SETTINGS, PRINCIPAL
    )
    assert flat.headers["x-textured"] == "0"


async def test_the_texture_routes_report_and_refetch(sidecar) -> None:
    seen, replies = sidecar
    replies["/status"] = httpx.Response(200, json={"textures": {"state": "failed", "error": "x"}})
    req = _bot_req()
    assert (await mc.minecraft_bot_textures(req, SETTINGS, PRINCIPAL))["state"] == "failed"
    replies["/status"] = httpx.Response(200, json={"state": "running"})
    assert (await mc.minecraft_bot_textures(req, SETTINGS, PRINCIPAL)) == {"state": "missing"}
    replies["/bot/textures"] = httpx.Response(200, json={"state": "fetching"})
    out = await mc.minecraft_bot_textures_fetch(req, SETTINGS, PRINCIPAL)
    assert out == {"state": "fetching"}
    assert _writes(seen) == [("/bot/textures", {})]
    assert req.state.debug_detail == "minecraft bot textures fetch"
