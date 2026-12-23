"""Error taxonomy for the LLM adapter.

Callers branch on these instead of provider-specific status codes: auth
failures are config bugs (never retried), rate limits and transient faults
are retried here and then surfaced for queue-level backoff, and bad-response
means the provider answered but the answer is unusable.
"""


class LlmError(Exception):
    """Base for every adapter failure."""


class LlmAuthError(LlmError):
    """Invalid or missing credentials (401/403) — retrying cannot help."""


class LlmRateLimitError(LlmError):
    """Provider rate limit (429) persisted through the adapter's retries."""


class LlmTransientError(LlmError):
    """Network failure or 5xx that persisted through the adapter's retries."""


class LlmStreamTruncatedError(LlmTransientError):
    """An SSE stream ended before the provider ever sent a `finish_reason`: the turn was
    cut off mid-generation.

    Distinct from a network drop — the body ended at a clean event boundary, just early —
    which is exactly what makes it dangerous. The deltas that did arrive look like a
    complete turn, so without this the adapter yields a perfectly well-formed `LlmTurn`
    carrying whatever fragment made it through, `stop_reason="end_turn"` and zero usage,
    and every caller reads that as "the model chose to say nothing". Observed live on
    2026-08-27: gpt-oss-120b streamed its reasoning, the `tool_calls` deltas and the
    finish/usage chunks never arrived, and nine of one agent's sixteen turns were recorded
    as successful empty turns instead of the tool calls they actually were.

    A subclass of LlmTransientError because the round IS retryable, so callers that can
    re-issue should, and everyone else gets the existing transient handling instead of
    silence. Re-issued streamed: there is no unstreamed path any more (owner, 2026-12-16),
    though in 2026-08 the same call unstreamed succeeded 12/12, which is why a whole-answer
    call is asked up to three times (`OpenAiCompatClient._whole`)."""


class LlmEngineBusyError(LlmTransientError):
    """The engine accepted the request, then refused it in the stream for want of memory: Gufo
    answers a full pool with an SSE `error` frame (`code` memory_pressure, among others) on a
    200, before any token. Not a truncation, so it is never re-asked at once: room comes back
    only when another request ends, so the adapter waits between asks, and a request that
    still does not fit is sent once more without the pictures tools returned. Carries the
    engine's code, never its message."""

    def __init__(self, provider: str, code: str) -> None:
        super().__init__(f"{provider}: engine busy ({code})")
        self.code = code


def busy_engine(exc: BaseException) -> bool:
    """Whether `exc` is, or was raised from, the engine having no memory free: a refusal after
    the model began reads as a cut stream (`openai_compat._engine_parts`) but is still this."""
    return isinstance(exc, LlmEngineBusyError) or isinstance(exc.__cause__, LlmEngineBusyError)


class LlmStreamInterruptedError(LlmTransientError):
    """The connection dropped after the provider accepted a streamed request. Not retried by
    the transport, because a stream that has shown its reader text cannot be replayed; a
    caller whose reader saw nothing (a whole-answer `complete` or `converse`) re-issues it."""


class LlmBadResponseError(LlmError):
    """The provider answered, but with something unusable: a non-retryable
    4xx, a malformed body, or JSON output that failed parsing even after
    the one re-ask."""


class LlmContextOverflowError(LlmBadResponseError):
    """The request exceeded the model's context window — the gateway rejected it
    (llama.cpp answers 400 "the request exceeds the available context size"). A
    subclass of LlmBadResponseError so it keeps the same non-retryable handling and
    any existing `except LlmBadResponseError`, but callers that want to tell the owner
    "this model ran out of context" (vs a generic failure) can catch it specifically.
    Carries NO body text — the classification reads the response, the error does not
    propagate it (prompts/answers are private, per retry.py's body-free-logs rule)."""


class LlmToolArgumentsError(LlmBadResponseError):
    """A tool call whose arguments are not a JSON object, most often a turn cut off by its
    token cap partway through them. Its own class so a caller that can carry on without the
    call (the RPG's GM turn) can tell it from an overflow or a 4xx, which would recur."""


class LlmVideoRefusedError(LlmBadResponseError):
    """The local engine refused a request's video part: a Gufo image built before its video
    patch (an update whose engine build failed keeps the previous image). The adapter sends
    the same moments again as pictures, so a caller only sees this for a request that held
    no video."""


class LlmVideoUnsupportedError(LlmBadResponseError):
    """A video was handed to a client that cannot send one. Only the local OpenAI-compatible
    engine takes `input_video`; the native-video gate keeps every other route off it, so this
    firing means a caller skipped the gate. Raised before anything is sent."""
