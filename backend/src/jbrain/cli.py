"""Operator CLI, run inside the api container (`python -m jbrain.cli <cmd>`).

The owner key is printed exactly once and stored only as a hash; there is no
way to display it again — `reset-owner-key` is the recovery path.
"""

import argparse
import asyncio
import sys

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.config import get_settings
from jbrain.llm import engine as llm_engine
from jbrain.queue import SYSTEM_CTX
from jbrain.settings_store import LLM_TASK_OVERRIDES_KEY, SqlSettingsStore


def _print_key_block(key: str) -> None:
    print()
    print("=" * 64)
    print("  YOUR OWNER KEY — copy it to paper now; it cannot be shown again")
    print()
    print(f"    {key}")
    print()
    print("  Lost keys are reset with: jbrain reset-owner-key")
    print("=" * 64)
    print()


async def _rotate() -> None:
    settings = get_settings()
    engine = create_async_engine(settings.database_url)
    try:
        repo = SqlAuthRepo(async_sessionmaker(engine, expire_on_commit=False))
        key = await service.rotate_owner_key(repo)
        _print_key_block(key)
    finally:
        await engine.dispose()


# Loopback: the api answers the count to itself only, and the update runs this CLI inside the
# api container (`docker compose exec`, deploy/local-engine.sh).
CODER_INFLIGHT_URL = "http://127.0.0.1:8000/api/coder/llm/inflight"
CODER_WAIT_S = 300.0
CODER_POLL_S = 5.0


async def wait_for_coder_streams(
    url: str = CODER_INFLIGHT_URL,
    *,
    deadline_s: float = CODER_WAIT_S,
    poll_s: float = CODER_POLL_S,
    client: httpx.AsyncClient | None = None,
) -> int:
    """Wait, bounded, for the api to report no Coder completion streaming, so the unload
    that follows does not cut one mid-stream (CODER_SESSIONS_PLAN §3 step 5). The api closed
    Coder admission when the supervisor reported the update, so the count only falls.
    Best-effort like the unload: an api that does not answer is not waited on. Returns the
    streams still running when it stopped waiting."""
    owned = client is None
    http = client or httpx.AsyncClient(timeout=5.0, trust_env=False)
    loop = asyncio.get_running_loop()
    end = loop.time() + deadline_s
    left = 0
    try:
        while True:
            try:
                resp = await http.get(url)
                resp.raise_for_status()
                left = int(resp.json().get("streams", 0))
            except Exception as exc:  # noqa: BLE001 — never a reason to hold an update
                print(f"[unload] Coder stream count unavailable ({type(exc).__name__})")
                return 0
            if left <= 0:
                return 0
            if loop.time() >= end:
                print(f"[unload] {left} Coder completion(s) still streaming; unloading anyway")
                return left
            print(f"[unload] waiting for {left} Coder completion(s) to finish")
            await asyncio.sleep(poll_s)
    finally:
        if owned:
            await http.aclose()


async def _local_llm_unload() -> int:
    """Unload every model the gateway currently holds, then report what is left.

    Called before an update stops the gateway. Stopping the container alone relies on the
    kernel reclaiming tens of gigabytes of unified memory as the process dies, at exactly
    the moment the update is about to allocate for a build and a stack recreate — and on
    this box that race once spiked into a reclaim livelock that hard-locked the host,
    keyboard included. Asking the gateway to release its models first makes the memory go
    away in a controlled way, before anything else needs it.

    Best-effort by contract: a gateway that is already down, unreachable, or holding
    nothing is a success, not a failure. It must never abort an update."""
    from jbrain.llm import gpu_guard
    from jbrain.llm.local_gateway import LocalGatewayClient

    settings = get_settings()
    if not settings.local_llm_enabled:
        print("[unload] local hosting off — nothing to unload")
        return 0
    gateway = LocalGatewayClient(settings.local_llm_url, gpu_probe=gpu_guard.probe_for(settings))
    try:
        loaded = await gateway.running()
    except Exception as exc:  # noqa: BLE001
        print(f"[unload] gateway unreachable ({exc}) — nothing to unload")
        return 0
    if not loaded:
        print("[unload] gateway holds no models")
        return 0
    for served in sorted(loaded):
        try:
            await gateway.unload(served)
            print(f"[unload] released {served}")
        except Exception as exc:  # noqa: BLE001
            # Report and keep going: releasing three of four models is still most of the
            # memory, and the container stop that follows is the backstop for the rest.
            print(f"[unload] could not release {served}: {exc}")
    return 0


# Not 1 or 2: a crash and an api image from before the command exit those, and neither is an
# answer. The update reads any non-zero as "take the engine down".
KEEP_ENGINE_REFUSED_EXIT = 3


async def _local_llm_keep() -> int:
    """Whether an update may leave the on-box engine loaded (deploy/local-engine.sh
    `local_engine_keepable`, which has already checked that nothing it runs changed): a model
    is ready and answering, and no install or uninstall is queued, since those need the engine
    down. An Update is also how the owner recovers a stuck engine with no terminal, so an
    engine that does not answer is refused. Prints the reason either way."""
    from jbrain.llm import gpu_guard
    from jbrain.llm.local_gateway import STATE_READY, LocalGatewayClient

    settings = get_settings()
    if not settings.local_llm_enabled:
        print("[keep] local hosting off")
        return KEEP_ENGINE_REFUSED_EXIT
    engine = create_async_engine(settings.database_url)
    try:
        store = SqlSettingsStore(async_sessionmaker(engine, expire_on_commit=False))
        queued = [
            *await store.llm_local_provision_requested(SYSTEM_CTX),
            *await store.llm_local_remove_requested(SYSTEM_CTX),
        ]
    except Exception as exc:  # noqa: BLE001 — unknown is not empty
        print(f"[keep] the model queues could not be read ({type(exc).__name__})")
        return KEEP_ENGINE_REFUSED_EXIT
    finally:
        await engine.dispose()
    if queued:
        print("[keep] a model install or uninstall is queued — the engine restarts for it")
        return KEEP_ENGINE_REFUSED_EXIT
    gateway = LocalGatewayClient(settings.local_llm_url, gpu_probe=gpu_guard.probe_for(settings))
    states = await gateway.running_states()
    if not states:
        print("[keep] no model is loaded")
        return KEEP_ENGINE_REFUSED_EXIT
    for served, state in sorted(states.items()):
        if state != STATE_READY or not await gateway.answers(served):
            print(f"[keep] {served} is not answering ({state or 'unknown state'})")
            return KEEP_ENGINE_REFUSED_EXIT
    print(f"[keep] {', '.join(sorted(states))} is loaded and answering")
    return 0


# Not 1: a crash, an import error and most `docker compose` failures also exit 1, and
# none of those is the owner saying "off".
BASE_IMAGE_REFRESH_OFF_EXIT = 3


async def _print_base_image_refresh() -> int:
    """Exit 0 when the owner has the weekly base-image refresh on, 3 when it is off in
    the PWA. An unreachable DB reads as ON: this is how OS security fixes reach the box,
    and the refresh has its own fallback build."""
    try:
        engine = create_async_engine(get_settings().database_url)
    except Exception:  # noqa: BLE001
        return 0
    try:
        store = SqlSettingsStore(async_sessionmaker(engine, expire_on_commit=False))
        on = await store.base_image_refresh(SYSTEM_CTX)
        return 0 if on else BASE_IMAGE_REFRESH_OFF_EXIT
    except Exception:  # noqa: BLE001
        return 0
    finally:
        await engine.dispose()


async def _print_provision_ids() -> None:
    """Print the install queue (one catalog id per line) for the update one-shot.
    Owner-scoped (settings RLS is is_owner()); empty output is the normal 'nothing
    queued' case, so the caller treats a clean exit with no lines as no-op."""
    settings = get_settings()
    engine = create_async_engine(settings.database_url)
    try:
        store = SqlSettingsStore(async_sessionmaker(engine, expire_on_commit=False))
        for model_id in await store.llm_local_provision_requested(SYSTEM_CTX):
            print(model_id)
    finally:
        await engine.dispose()


async def _clear_provision_ids() -> None:
    """Empty the install queue — called by the update one-shot after a successful
    provision so a completed install stops re-appearing as queued."""
    settings = get_settings()
    engine = create_async_engine(settings.database_url)
    try:
        store = SqlSettingsStore(async_sessionmaker(engine, expire_on_commit=False))
        await store.set_llm_local_provision_requested(SYSTEM_CTX, [])
    finally:
        await engine.dispose()


async def _set_local_engine_effective(engine: str, reason: str | None = None) -> None:
    """Record the engine a deploy script actually started (deploy/local-engine.sh), which the
    api routes by; anything but gufo is recorded as gufo, the only engine left. The DESIRED
    setting is never touched here. `reason` is why the engine started is not the desired one,
    shown on the engine card; None clears it."""
    settings = get_settings()
    db = create_async_engine(settings.database_url)
    try:
        store = SqlSettingsStore(async_sessionmaker(db, expire_on_commit=False))
        await store.set_llm_local_engine_effective(
            SYSTEM_CTX, llm_engine.selectable(engine), reason=reason or None
        )
    finally:
        await db.dispose()


async def _print_local_engine() -> None:
    """Print the active on-box engine for the update one-shot, which brings up that engine's
    container. Always gufo, the only engine left: a stored retired engine reads as it, and an
    unreachable DB prints the default, which is gufo too."""
    settings = get_settings()
    db = create_async_engine(settings.database_url)
    try:
        store = SqlSettingsStore(async_sessionmaker(db, expire_on_commit=False))
        print(await store.llm_local_engine(SYSTEM_CTX))
    except Exception:  # noqa: BLE001
        print(llm_engine.DEFAULT_ENGINE)
    finally:
        await db.dispose()


async def _print_remove_ids() -> None:
    """Print the uninstall queue (one catalog id per line) for the update one-shot.
    Owner-scoped (settings RLS is is_owner()); empty output is the normal 'nothing
    queued' case, so the caller treats a clean exit with no lines as no-op."""
    settings = get_settings()
    engine = create_async_engine(settings.database_url)
    try:
        store = SqlSettingsStore(async_sessionmaker(engine, expire_on_commit=False))
        for model_id in await store.llm_local_remove_requested(SYSTEM_CTX):
            print(model_id)
    finally:
        await engine.dispose()


async def _clear_remove_ids() -> None:
    """Empty the uninstall queue — called by the update one-shot after a successful
    pass so a completed uninstall stops re-appearing as queued."""
    settings = get_settings()
    engine = create_async_engine(settings.database_url)
    try:
        store = SqlSettingsStore(async_sessionmaker(engine, expire_on_commit=False))
        await store.set_llm_local_remove_requested(SYSTEM_CTX, [])
    finally:
        await engine.dispose()


async def _local_activate(model_id: str) -> None:
    """Re-point agent.turn to a just-installed local model so it becomes the box's ACTIVE
    chat model and the WarmKeeper keeps it hot (owner decision — 'install a model' also makes
    it active). The update one-shot calls this after a successful install with the model the
    operator queued. An unknown or non-tool-capable id is a logged no-op (agent.turn is a
    tool-using agent); every OTHER stored task override is preserved. Owner-scoped like the
    queue commands (settings RLS is is_owner())."""
    from jbrain.llm import local_catalog
    from jbrain.llm.providers import active_local_override
    from jbrain.llm.router import _PRIMARY_MODEL_TASK

    model = local_catalog.get(model_id)
    if model is None or not model.supports_tools:
        print(f"[local-llm] not activating {model_id!r} — unknown or not tool-capable")
        return
    settings = get_settings()
    engine = create_async_engine(settings.database_url)
    try:
        store = SqlSettingsStore(async_sessionmaker(engine, expire_on_commit=False))
        raw = await store.get(SYSTEM_CTX, LLM_TASK_OVERRIDES_KEY, {})
        overrides = dict(raw) if isinstance(raw, dict) else {}
        overrides[_PRIMARY_MODEL_TASK] = active_local_override(model)
        await store.upsert(SYSTEM_CTX, LLM_TASK_OVERRIDES_KEY, overrides)
        print(f"[local-llm] agent.turn now routes to {model.spec} — active chat model")
    finally:
        await engine.dispose()


def _owner_keys_ensure() -> int:
    from jbrain.owner_tunnel import app_release, keys
    from jbrain.storage import FsOwnerKeyFiles

    settings = get_settings()
    files = FsOwnerKeyFiles(settings.owner_keys_dir, settings.owner_site_dir)
    made = keys.ensure(files)
    print(f"[owner-keys] made: {', '.join(made)}" if made else "[owner-keys] all current")
    # Here rather than a step of its own in the update script: the update runs the copy of that
    # script it started with, so a new step there would wait for the update after. Never fatal:
    # the phones keep the version they have.
    # Each app apart: a watch build that will not sign must not keep the phones' update back.
    with httpx.Client(timeout=30) as client:
        for name, build in (
            ("android-app", app_release.PHONE),
            ("watch-app", app_release.WATCH),
            ("keyboard-app", app_release.KEYBOARD),
        ):
            try:
                print(f"[{name}] {app_release.sync(files, client, build)}")
            except Exception as exc:  # noqa: BLE001 - a failure here must not hide the keys made
                print(f"[{name}] kept what there was: {exc!r}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="jbrain-cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="create the owner principal and print the owner key")
    sub.add_parser("reset-owner-key", help="revoke the owner key and print a new one")
    sub.add_parser("local-provision-ids", help="print the local-model install queue")
    sub.add_parser("local-provision-clear", help="empty the local-model install queue")
    sub.add_parser("local-remove-ids", help="print the local-model uninstall queue")
    sub.add_parser("local-remove-clear", help="empty the local-model uninstall queue")
    sub.add_parser("local-engine", help="print the DESIRED on-box engine (always gufo)")
    p_eff = sub.add_parser(
        "set-local-engine-effective",
        help="record the on-box engine actually started (the api routes by it)",
    )
    # Any name is accepted, a retired engine's too, so an older update script cannot fail
    # here; it is recorded as gufo.
    p_eff.add_argument("engine")
    p_eff.add_argument(
        "--reason", default=None, help="why this is not the desired engine (a fallback)"
    )
    p_activate = sub.add_parser(
        "local-activate",
        help="make a just-installed local model the active chat model (agent.turn)",
    )
    p_activate.add_argument("model_id", help="catalog id of the installed model to activate")
    p_unload = sub.add_parser(
        "local-llm-unload",
        help="release every model the on-box gateway holds (run before an update stops it)",
    )
    p_unload.add_argument(
        "--wait-for-coder",
        action="store_true",
        help="first wait (at most 5 minutes) for in-flight Coder completions to finish",
    )
    sub.add_parser(
        "local-llm-keep",
        help="exit 0 if an update may leave the on-box engine loaded, after waiting (at most "
        "5 minutes) for in-flight Coder completions",
    )
    sub.add_parser(
        "base-image-refresh",
        help="exit 0 if the owner has the weekly base-image refresh on, 3 if off",
    )
    p_keys = sub.add_parser(
        "owner-keys",
        help="make the owner tunnel's CAs and renew its site certificate (run by every update)",
    )
    p_keys.add_argument("action", choices=["ensure"])
    args = parser.parse_args(argv)

    if args.command in ("init", "reset-owner-key"):
        asyncio.run(_rotate())
        return 0
    if args.command == "local-provision-ids":
        asyncio.run(_print_provision_ids())
        return 0
    if args.command == "local-provision-clear":
        asyncio.run(_clear_provision_ids())
        return 0
    if args.command == "local-remove-ids":
        asyncio.run(_print_remove_ids())
        return 0
    if args.command == "local-remove-clear":
        asyncio.run(_clear_remove_ids())
        return 0
    if args.command == "local-engine":
        asyncio.run(_print_local_engine())
        return 0
    if args.command == "set-local-engine-effective":
        asyncio.run(_set_local_engine_effective(args.engine, args.reason))
        return 0
    if args.command == "local-activate":
        asyncio.run(_local_activate(args.model_id))
        return 0
    if args.command == "local-llm-unload":
        if args.wait_for_coder:
            asyncio.run(wait_for_coder_streams())
        return asyncio.run(_local_llm_unload())
    if args.command == "local-llm-keep":
        refused = asyncio.run(_local_llm_keep())
        if not refused:
            asyncio.run(wait_for_coder_streams())
        return refused
    if args.command == "base-image-refresh":
        return asyncio.run(_print_base_image_refresh())
    if args.command == "owner-keys":
        return _owner_keys_ensure()
    return 1


if __name__ == "__main__":
    sys.exit(main())
