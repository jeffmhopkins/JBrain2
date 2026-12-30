"""What Gufo keeps of each call: on disk, only the prefixes the warm keeper primes; in RAM, the
latest checkpoint of the chats the owner replied in last; in its sessions, the owner's
conversations ahead of automated work.

Gufo holds a conversation in the live state its session keeps between turns, which only ever
grows: the model is recurrent, so a session cannot step back to an earlier point of a chat. A
Stop while the model thinks or writes leaves it holding a reply the next message does not carry,
and only a checkpoint taken before that reply saves reading the whole chat again. The RAM cache
holds those checkpoints, at the size the owner picked, and patch 0011's `cache_ram: false` keeps
every other call out of it. The owner's rule (2026-12-22): the chat replied in last always has
its checkpoint, other chats keep theirs while they fit beside it, latest reply first, and nothing
without an owner's reply (scheduled tasks, helpers, one-offs, primes, relays) takes any room. The
GrowBot creature's conversation counts as one of the owner's chats (owner, the same day): its page
sends a read-ahead and then the turn, which part only at the last message, so without the
checkpoint there Gufo read all of it again for every call, about 11 s.

The disk tier holds starting prompts, as the pooled engine's prefix store did, and not
conversations. Every request says `cache_persist: false`. A chat's agent turn of a persona whose
prompt is fixed (jerv and the keeper's primed personas, `fixed_prompt`) and the keeper's prime of
it add patch 0014's `cache_persist_prefix: true` (`starts_from_fixed_prompt`): Gufo writes only
the checkpoint where the leading system turns and tools end, the prompt every chat with that
persona repeats, and a start still on disk is read, not written again. Gufo writes whatever that
prefix holds, so nothing else sends it: Minecraft Dave's prompt carries the chat's player and
their memory, the note persona's the owner's standing instructions, the desk panel's and the
pet's turns their transcript or memories, a sub-agent its brief, a game its state. Before 0014
the keeper's primes wrote their whole prompt, and every resend wrote it again (box, 2026-12-29:
about 26 GB a day).

An engine restart (every update) empties both the sessions and the RAM cache, so the keeper reads
those chats again while the box is idle (`rereading`), latest reply first and only those that fit.
It gives way as soon as the owner sends anything: `owner_waiting` and `owner_request` cancel it,
and Gufo keeps what it had read, so the chat's next turn goes on from there.

When a request needs room, Gufo reclaims idle sessions' state. Patch 0010's
`cache_sacrificial: true` marks a session to go first, so automated work (scheduled tasks,
background jobs and their sub-agents, the keeper's own primes) gives up its state before a chat
the owner is in. A sub-agent a chat runs keeps its session like the chat: the owner is waiting
on it. What a call is for comes from `model_calls.about`, the scope its work started under.

The fields are Gufo's alone and sent only to a model that hands out its own sessions; a pinned
llama-server model never sees them. `apply` also notes when the owner last asked each model
something, so the keeper's background primes wait for a quiet engine.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Iterator, Sequence
from contextvars import ContextVar
from typing import Any

from jbrain import model_calls
from jbrain.llm import local_catalog

_priming: ContextVar[bool] = ContextVar("jbrain_llm_gufo_priming", default=False)
_rereading: ContextVar[bool] = ContextVar("jbrain_llm_gufo_rereading", default=False)
# Set around a chat turn whose persona's prompt is fixed (`fixed_prompt`).
_fixed_prompt: ContextVar[bool] = ContextVar("jbrain_llm_gufo_fixed_prompt", default=False)
# The keeper's re-read of a chat in flight, for the owner's next request to cancel.
_reread_task: asyncio.Task[Any] | None = None
# When the owner last sent anything, on whichever model (monotonic).
_waiting_at = float("-inf")
# served model -> monotonic time of the latest request the owner is waiting on.
_owner_at: dict[str, float] = {}
# Chats the owner has replied in, the latest reply last, each with its prompt's size at its last
# call (0 until it has had one). After an api restart the keeper fills it from the stored chats
# (`remember_chats`).
_replied: dict[str, int] = {}
# When the owner last replied in each of them to this process (monotonic).
_replied_at: dict[str, float] = {}
_REPLIED_MAX = 64


def owner_replied(chat_id: str) -> None:
    """Note that the owner just wrote in a chat, which puts it first for a checkpoint."""
    ref = f"chat:{chat_id}"
    _replied[ref] = _replied.pop(ref, 0)
    _replied_at[ref] = time.monotonic()
    _trim()


def remember_chats(chats: Sequence[tuple[str, int]]) -> None:
    """Put stored chats, (id, size) with the latest reply first, behind every one already replied
    in: what this process knows is newer."""
    older = {f"chat:{chat_id}": size for chat_id, size in reversed(chats)}
    known = dict(_replied)
    _replied.clear()
    _replied.update({ref: size for ref, size in older.items() if ref not in known})
    _replied.update(known)
    _trim()


def replied_since(chat_id: str, at: float) -> bool:
    """Whether the owner has replied in a chat after `at` (monotonic): its own turn read it."""
    return _replied_at.get(f"chat:{chat_id}", float("-inf")) > at


def _trim() -> None:
    while len(_replied) > _REPLIED_MAX:
        ref = next(iter(_replied))
        del _replied[ref]
        _replied_at.pop(ref, None)


def _own_chat(about: model_calls.About) -> str | None:
    """The chat whose own turn runs under `about`, when the owner has replied in it. A helper
    or a browsing run names its own kind."""
    if about.activity != model_calls.CHAT or about.kind != "Chat" or _priming.get():
        return None
    return about.ref if about.ref in _replied else None


def keeps_checkpoint(served_model: str) -> bool:
    """Whether the turn now running may keep its checkpoint in Gufo's RAM cache: it is the chat
    the owner replied in last, or one they replied in that fits beside every chat replied in
    since. The last one is never refused on an estimate: Gufo refuses what it cannot hold."""
    chat = _own_chat(model_calls.current())
    return chat is not None and _fits(chat, served_model)


def chat_fits(chat_id: str, served_model: str) -> bool:
    """`keeps_checkpoint` for a chat named rather than running."""
    ref = f"chat:{chat_id}"
    return ref in _replied and _fits(ref, served_model)


def creature_turn(persona_id: str | None, *, spoken: bool) -> None:
    """Note a live turn of the creature's. Only `spoken` counts as a reply and puts it first: the
    read-ahead its page sends while somebody talks to it, or its greeting when somebody has just
    woken it. Its idle beats never push ahead of the owner's chat."""
    ref = _creature(persona_id)
    size = _replied.pop(ref, 0) if spoken else _replied.get(ref, 0)
    if spoken or ref in _replied:
        _replied[ref] = size
    else:
        # Behind every chat already replied in, until somebody speaks to it.
        others = dict(_replied)
        _replied.clear()
        _replied.update({ref: 0, **others})
    _trim()


def keeps_creature(served_model: str, persona_id: str | None) -> bool:
    """`keeps_checkpoint` for a turn of the creature's, whose lane is not the router's."""
    ref = _creature(persona_id)
    return ref in _replied and _fits(ref, served_model)


def note_creature_size(persona_id: str | None, input_tokens: int | None) -> None:
    ref = _creature(persona_id)
    if input_tokens and ref in _replied:
        _replied[ref] = input_tokens


def _creature(persona_id: str | None) -> str:
    return f"creature:{persona_id or ''}"


def _fits(chat: str, served_model: str) -> bool:
    model = local_catalog.get_by_served(served_model)
    if model is None or not model.serves:
        return False
    gb = local_catalog.served_cache_ram_gb(model)
    if not gb:
        return False
    if chat == next(reversed(_replied)):
        return True
    room = local_catalog.checkpoint_tokens(model, gb)
    for ref in reversed(_replied):
        size = _replied[ref]
        if ref == chat:
            return size <= room
        # One larger than the whole cache holds no checkpoint, so it takes no room.
        if size <= room:
            room -= size
    return False


def note_size(input_tokens: int) -> None:
    """Remember how long the running turn's chat is: the router's estimate as a call starts,
    then the prompt size the finished call reported."""
    chat = _own_chat(model_calls.current())
    if chat is not None and input_tokens:
        _replied[chat] = input_tokens


@contextlib.contextmanager
def priming() -> Iterator[None]:
    """Around a keeper prime: its session goes first, and only its starting prompt is kept."""
    token = _priming.set(True)
    try:
        yield
    finally:
        _priming.reset(token)


@contextlib.contextmanager
def rereading() -> Iterator[None]:
    """Around the keeper's re-read of a chat: the chat's checkpoint and session, but not a request
    the owner is waiting on."""
    token = _rereading.set(True)
    try:
        yield
    finally:
        _rereading.reset(token)


def reread_running(task: asyncio.Task[Any] | None) -> None:
    global _reread_task
    _reread_task = task


def is_rereading() -> bool:
    return _rereading.get()


def owner_waiting() -> None:
    """The owner has just sent something: stop a re-read in flight, so it gives up the GPU, and the
    session it holds, before the owner's own request reaches the engine."""
    global _waiting_at
    _waiting_at = time.monotonic()
    stop_reread()


def _current_task() -> asyncio.Task[Any] | None:
    try:
        return asyncio.current_task()
    except RuntimeError:  # called outside a loop
        return None


def stop_reread() -> None:
    """End a re-read in flight, for the owner or for whatever is about to take the model down.
    Never from inside the re-read itself: a load it set off may have to abort by unloading, which
    a cancel would cut short."""
    if _reread_task is not None and _reread_task is not _current_task():
        _reread_task.cancel()


def sacrificial(about: model_calls.About) -> bool:
    """Whether a call made under `about` may lose its session state before any other: anything
    but a chat, a game or a Coder session the owner works in. A call under no scope is
    background work by elimination: every owner-facing surface names itself."""
    if _priming.get():
        return True
    return about.activity in ("", model_calls.JOBS)


def owner_request(served_model: str) -> None:
    """Note a request someone is waiting on: a chat's, or a relay's (Coder, an external
    client), whose session sits idle between its tool rounds just as a chat's does."""
    owner_waiting()
    _owner_at[served_model] = time.monotonic()


def owner_quiet_s(served_model: str) -> float:
    """Seconds since a request the owner waits on was last sent to `served_model` (infinite
    when none has been this process). Gufo hands out its own sessions, so there is no slot map
    to read a chat from, and `/slots` reads idle between a chat's tool rounds."""
    at = _owner_at.get(served_model)
    return float("inf") if at is None else time.monotonic() - at


def owner_idle_s(served_model: str) -> float:
    """`owner_quiet_s`, counting a message whose turn has not reached the engine yet."""
    return min(owner_quiet_s(served_model), time.monotonic() - _waiting_at)


@contextlib.contextmanager
def fixed_prompt(fixed: bool) -> Iterator[None]:
    """Around a chat turn: whether its persona's system prompt is the same for every chat, so its
    start may be kept on disk. A task started inside copies it."""
    token = _fixed_prompt.set(fixed)
    try:
        yield
    finally:
        _fixed_prompt.reset(token)


def starts_from_fixed_prompt(about: model_calls.About, payload: dict[str, Any]) -> bool:
    """Whether a call's system prompt is a persona's fixed one, which Gufo may keep on disk: a
    keeper prime, or the agent turn of a chat whose persona says so (`fixed_prompt`), never a
    sub-agent or a helper it runs."""
    if _priming.get():
        return True
    return (
        _fixed_prompt.get()
        and about.activity == model_calls.CHAT
        and about.kind == "Chat"
        and bool(payload.get("tools"))
    )


def apply(payload: dict[str, Any], *, keep_ram: bool = False) -> None:
    """Put this call's cache policy on a request bound for a self-caching (Gufo) model.
    `keep_ram` is `keeps_checkpoint`'s answer for an agent turn."""
    if not local_catalog.self_caches(str(payload.get("model", ""))):
        return
    payload["cache_persist"] = False
    if starts_from_fixed_prompt(model_calls.current(), payload):
        payload["cache_persist_prefix"] = True
    payload["cache_ram"] = keep_ram
    if sacrificial(model_calls.current()):
        payload["cache_sacrificial"] = True
    elif not _rereading.get():
        owner_request(str(payload.get("model", "")))
