"""Anthropic Messages API client over raw httpx (no SDK — fewer deps, and the
TEI embed client set the transport-injection precedent for tests)."""

import asyncio
import contextlib
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Sequence
from typing import Any

import httpx
import structlog

from jbrain.llm import live, repetition
from jbrain.llm.errors import (
    LlmBadResponseError,
    LlmStreamInterruptedError,
    LlmStreamTruncatedError,
    LlmToolArgumentsError,
    LlmVideoUnsupportedError,
)
from jbrain.llm.retry import stream_sse
from jbrain.llm.types import (
    DEFAULT_MAX_TOKENS,
    AssistantMessage,
    LlmImage,
    LlmMessage,
    LlmResult,
    LlmTool,
    LlmTurn,
    LlmUsage,
    LlmVideo,
    Sampling,
    StopReason,
    StreamPart,
    TextChunk,
    ToolCall,
    ToolCallChunk,
    UserMessage,
    parse_json_payload,
)

log = structlog.get_logger()

# How many times a whole-answer call is asked before a cut stream raises. Three because the
# streamed local tool-call path once truncated in over half of rounds (2026-08, gpt-oss),
# and the unstreamed retry that covered it is gone; `llm.whole_stream_retry` counts them.
_WHOLE_ASKS = 3

API_VERSION = "2023-06-01"
DEFAULT_TIMEOUT = 120.0

# Anthropic's stop_reason values mapped onto our three. "stop_sequence" and any
# unknown reason collapse to a finished turn — the loop treats them as "no more
# tools," which is the safe default.
_ANTHROPIC_STOP: dict[str, StopReason] = {
    "end_turn": "end_turn",
    "tool_use": "tool_use",
    "max_tokens": "max_tokens",
}


def _parse_tool_args(accumulated_json: str) -> dict[str, Any]:
    """Parse a tool_use block's accumulated input_json_delta fragments. An empty
    string is a no-argument call (Anthropic emits no fragments); anything else
    must parse to a JSON object."""
    if not accumulated_json:
        return {}
    parsed = parse_json_payload(accumulated_json)
    if not isinstance(parsed, dict):
        raise LlmToolArgumentsError("anthropic: streamed tool input was not a JSON object")
    return parsed


def _image_block(img: LlmImage) -> dict[str, Any]:
    return {
        "type": "image",
        "source": {"type": "base64", "media_type": img.media_type, "data": img.data},
    }


def _anthropic_message(msg: LlmMessage) -> dict[str, Any]:
    """Map one provider-agnostic message onto an Anthropic message dict."""
    if isinstance(msg, UserMessage):
        if msg.videos:
            raise LlmVideoUnsupportedError("anthropic: video input is not supported")
        content: list[dict[str, Any]] = [_image_block(i) for i in msg.images]
        content.append({"type": "text", "text": msg.text})
        return {"role": "user", "content": content}
    if isinstance(msg, AssistantMessage):
        blocks: list[dict[str, Any]] = []
        if msg.text:
            blocks.append({"type": "text", "text": msg.text})
        blocks.extend(
            {"type": "tool_use", "id": c.id, "name": c.name, "input": c.arguments}
            for c in msg.tool_calls
        )
        return {"role": "assistant", "content": blocks}
    # ToolResultMessage — tool results are carried on a user-role turn.
    if any(r.videos for r in msg.results):
        raise LlmVideoUnsupportedError("anthropic: video input is not supported")
    return {
        "role": "user",
        "content": [
            {
                "type": "tool_result",
                "tool_use_id": r.tool_call_id,
                # A tool_result takes image blocks beside its text, so a picture stays with
                # the call that returned it.
                "content": (
                    [{"type": "text", "text": r.content}, *(_image_block(i) for i in r.images)]
                    if r.images
                    else r.content
                ),
                "is_error": r.is_error,
            }
            for r in msg.results
        ],
    }


class AnthropicClient:
    """POST /v1/messages with x-api-key auth and content-block payloads."""

    provider = "anthropic"

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.anthropic.com",
        *,
        timeout: float = DEFAULT_TIMEOUT,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._transport = transport
        self._sleep = sleep

    async def complete(
        self,
        *,
        model: str,
        system: str,
        user_text: str,
        images: Sequence[LlmImage] = (),
        videos: Sequence[LlmVideo] = (),
        json_schema: dict[str, Any] | None = None,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        # Anthropic steers reasoning via a separate `thinking` mechanism, not
        # xAI's `reasoning_effort`; accept the kwarg for protocol compatibility
        # and ignore it (out of scope for this control surface).
        reasoning_effort: str | None = None,
        sampling: Sampling | None = None,
        id_slot: int | None = None,  # a llama-server slot pin; ignored here
    ) -> LlmResult:
        if videos:
            raise LlmVideoUnsupportedError("anthropic: video input is not supported")
        content: list[dict[str, Any]] = [
            {
                "type": "image",
                "source": {"type": "base64", "media_type": img.media_type, "data": img.data},
            }
            for img in images
        ]
        content.append({"type": "text", "text": user_text})
        payload: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": content}],
        }
        if json_schema is not None:
            payload["output_config"] = {"format": {"type": "json_schema", "schema": json_schema}}
        self._apply_sampling(payload, sampling)
        turn = await self._whole(payload, model)
        parsed = parse_json_payload(turn.text) if json_schema is not None else None
        return LlmResult(
            text=turn.text, parsed=parsed, usage=turn.usage, stop_reason=turn.stop_reason
        )

    @staticmethod
    def _apply_sampling(payload: dict[str, Any], sampling: Sampling | None) -> None:
        # Anthropic supports temperature, top_p, and top_k — but NOT penalties or min_p, and
        # it REJECTS temperature and top_p in the SAME request (a 4xx since Opus 4.1). So set
        # temperature when present and drop top_p (Anthropic frames temperature as the primary
        # knob), falling back to top_p only when temperature is unset. top_k pairs with either.
        # The unsupported knobs are silently dropped — a shared task override stays valid.
        if sampling is None or sampling.is_empty:
            return
        if sampling.temperature is not None:
            payload["temperature"] = sampling.temperature
        elif sampling.top_p is not None:
            payload["top_p"] = sampling.top_p
        if sampling.top_k is not None:
            payload["top_k"] = sampling.top_k

    def _converse_payload(
        self,
        *,
        model: str,
        system: str,
        messages: Sequence[LlmMessage],
        tools: Sequence[LlmTool],
        max_tokens: int,
        sampling: Sampling | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": [_anthropic_message(m) for m in messages],
        }
        if tools:
            payload["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": t.input_schema}
                for t in tools
            ]
        self._apply_sampling(payload, sampling)
        return payload

    async def converse(
        self,
        *,
        model: str,
        system: str,
        messages: Sequence[LlmMessage],
        tools: Sequence[LlmTool] = (),
        max_tokens: int = DEFAULT_MAX_TOKENS,
        reasoning_effort: str | None = None,  # ignored — see `complete`
        sampling: Sampling | None = None,
        id_slot: int | None = None,  # a llama-server slot pin; ignored here
        replay_reasoning: bool = False,  # local preserving templates only; ignored here
    ) -> LlmTurn:
        payload = self._converse_payload(
            model=model,
            system=system,
            messages=messages,
            tools=tools,
            max_tokens=max_tokens,
            sampling=sampling,
        )
        return await self._whole(payload, model)

    async def _whole(self, payload: dict[str, Any], model: str) -> LlmTurn:
        """One finished turn, over the same stream as every other call, so its parts reach
        the narrator (`llm.live`) as they are written. There is no unstreamed path: the
        owner closed it (2026-12-16) so the vitals page can never again lose a call's first
        word to it.

        A stream cut short is asked again, still streamed, up to `_WHOLE_ASKS` times in all.
        Nothing here has shown a reader any of it, so nothing can repeat; and it keeps the
        promise the unstreamed transport made a whole-answer call, that a dropped connection
        is retried rather than failed. The last cut raises, for the caller's own handling."""
        streamed = {**payload, "stream": True}
        for attempt in range(_WHOLE_ASKS):
            try:
                parts = self._stream_turn(streamed, model)
                async with contextlib.aclosing(parts):
                    async for part in parts:
                        if isinstance(part, LlmTurn):
                            return part
                        await live.heard(part)
            except (LlmStreamTruncatedError, LlmStreamInterruptedError) as exc:
                if attempt == _WHOLE_ASKS - 1:
                    raise
                log.warning(
                    "llm.whole_stream_retry", provider=self.provider, model=model, error=repr(exc)
                )
        raise LlmBadResponseError(f"{self.provider}: stream ended without a turn")

    async def converse_stream(
        self,
        *,
        model: str,
        system: str,
        messages: Sequence[LlmMessage],
        tools: Sequence[LlmTool] = (),
        max_tokens: int = DEFAULT_MAX_TOKENS,
        reasoning_effort: str | None = None,  # ignored — see `complete`
        sampling: Sampling | None = None,
        id_slot: int | None = None,  # a llama-server slot pin; ignored here
        replay_reasoning: bool = False,  # local preserving templates only; ignored here
    ) -> AsyncIterator[StreamPart]:
        """Stream a turn over the Messages SSE events. Text deltas stream live;
        tool_use blocks arrive as `input_json_delta` fragments accumulated per
        block and parsed whole at `content_block_stop`."""
        payload = self._converse_payload(
            model=model,
            system=system,
            messages=messages,
            tools=tools,
            max_tokens=max_tokens,
            sampling=sampling,
        )
        payload["stream"] = True
        parts = self._stream_turn(payload, model)
        async with contextlib.aclosing(parts):
            async for part in parts:
                yield part

    def _stream_turn(self, payload: dict[str, Any], model: str) -> AsyncGenerator[StreamPart]:
        """The parts of one streamed request, ending in its turn: the one reader of this
        adapter's SSE, whichever entry point asked, and so the one place every call is watched
        for a loop (`repetition.watched`)."""
        return repetition.watched(
            self._api_parts(payload, model),
            prompt_chars=repetition.prompt_chars(payload),
            provider=self.provider,
            model=model,
        )

    async def _api_parts(self, payload: dict[str, Any], model: str) -> AsyncGenerator[StreamPart]:
        """`_stream_turn`'s parts as the API sent them."""
        events = stream_sse(
            f"{self._base_url}/v1/messages",
            headers={"x-api-key": self._api_key, "anthropic-version": API_VERSION},
            payload=payload,
            provider=self.provider,
            request_timeout=self._timeout,
            transport=self._transport,
            sleep=self._sleep,
        )
        text_parts: list[str] = []
        # Tool-use blocks keyed by content-block index: name/id from the block
        # start, arguments accumulated from input_json_delta fragments.
        tools_by_index: dict[int, dict[str, Any]] = {}
        input_tokens = 0
        output_tokens = 0
        stop: StopReason = "end_turn"
        # Whether the provider ever told us the turn was over. The default above is a
        # LIE until this flips, and the deltas that did arrive look identical either way
        # — which is exactly the shape `LlmStreamTruncatedError` documents, and which the
        # openai-compatible adapter has guarded since it was found live. This route had
        # no such guard: a stream cut mid-generation yielded a well-formed `LlmTurn`
        # carrying a fragment, `stop_reason="end_turn"`, and every caller read it as "the
        # model chose to stop". For the note conversation that reads as `settled`, which
        # is the one state its whole-note sweep fires on.
        saw_stop = False
        # Closed explicitly, so a whole-answer call abandoned mid-answer drops the
        # request now instead of whenever the generator is collected.
        async with contextlib.aclosing(events):
            async for event in events:
                kind = event.get("type")
                if kind == "message_start":
                    usage = event.get("message", {}).get("usage", {})
                    input_tokens = int(usage.get("input_tokens", 0))
                elif kind == "content_block_start" and event.get("index") is not None:
                    block = event.get("content_block", {})
                    if block.get("type") == "tool_use":
                        tools_by_index[int(event["index"])] = {
                            "id": block.get("id", ""),
                            "name": block.get("name", ""),
                            "json": "",
                        }
                elif kind == "content_block_delta":
                    delta = event.get("delta", {})
                    if delta.get("type") == "text_delta":
                        chunk = delta.get("text", "")
                        if chunk:
                            text_parts.append(chunk)
                            yield TextChunk(text=chunk)
                    elif delta.get("type") == "input_json_delta" and event.get("index") is not None:
                        buf = tools_by_index.get(int(event["index"]))
                        fragment = delta.get("partial_json", "")
                        if buf is not None and fragment:
                            buf["json"] += fragment
                            yield ToolCallChunk(
                                index=int(event["index"]), name=buf["name"], text=fragment
                            )
                elif kind == "message_delta":
                    reason = event.get("delta", {}).get("stop_reason")
                    if reason:
                        saw_stop = True
                        stop = _ANTHROPIC_STOP.get(reason, "end_turn")
                    output_tokens = int(event.get("usage", {}).get("output_tokens", output_tokens))
        if not saw_stop:
            # Body-free log, per retry.py's rule: the SHAPE of what survived is the
            # diagnostic, never its text. Refused rather than yielded, because the round
            # IS retryable and a fragment wearing a completed turn's clothes is not.
            log.warning(
                "llm.stream_truncated",
                provider=self.provider,
                model=model,
                text_chars=sum(len(p) for p in text_parts),
                tool_calls=len(tools_by_index),
            )
            raise LlmStreamTruncatedError(
                f"{self.provider} stream ended without a stop_reason "
                f"({len(tools_by_index)} partial tool call(s) discarded)"
            )
        tool_calls = tuple(
            ToolCall(id=buf["id"], name=buf["name"], arguments=_parse_tool_args(buf["json"]))
            for _, buf in sorted(tools_by_index.items())
        )
        yield LlmTurn(
            text="".join(text_parts),
            tool_calls=tool_calls,
            stop_reason=stop,
            usage=LlmUsage(input_tokens=input_tokens, output_tokens=output_tokens),
        )
