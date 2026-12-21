"""GUFO_ENGINE_PLAN G0: the probe's client side, run by deploy/gufo-probe-inner.sh
in the `gufo-probe-client` service (the supervisor's own image, on a network with no
gateway).

Three modes; `header` and `serve` print `[gufo-probe] RESULT <name> <json>` lines,
which the debug route parses:

- `header <shard 1> <engram file>`: what Gufo will read before it loads anything — the
  native context length (whether 1M needs YaRN) and the engram tensor's shape and type.
- `ready <base url>`: exit 0 once `/ready` answers 200, for the script's load wait.
- `serve <base url>`: the request checks against a running `gufo serve` — readiness,
  the llama-server-shaped routes our readers use, each sampler field we send, a streamed
  call's progress, decode speed on short code, one request past 262,144 tokens and a
  needle near the served context.

Stdlib only: the image has no reason to carry an HTTP client for a one-shot."""

from __future__ import annotations

import base64
import json
import os
import struct
import sys
import threading
import time
import urllib.error
import urllib.request
import zlib
from collections.abc import Callable
from typing import IO, Any, cast

TAG = "[gufo-probe]"
ENGRAM_TENSOR = "per_layer_token_embd.weight"
# The native context Qwen4 ships (262,144) is what a request must exceed to prove YaRN
# or a raised context is really serving, not a silent truncation.
PAST_NATIVE_TOKENS = 300_000
NEEDLE_TARGET_TOKENS = 1_000_000
NEEDLE = "The vault code for the observatory is violet-otter-4172."
NEEDLE_ANSWER = "violet-otter-4172"
READY_TIMEOUT_S = 30 * 60
LONG_TIMEOUT_S = 90 * 60
SHORT_TIMEOUT_S = 300
ROUTES = ("/health", "/ready", "/props", "/slots")


def emit(name: str, value: object) -> None:
    print(f"{TAG} RESULT {name} {json.dumps(value, sort_keys=True)}", flush=True)


def note(text: str) -> None:
    print(f"{TAG} {text}", flush=True)


# --- GGUF header ------------------------------------------------------------------

_SCALARS = {
    0: "<B",
    1: "<b",
    2: "<H",
    3: "<h",
    4: "<I",
    5: "<i",
    6: "<f",
    7: "<?",
    10: "<Q",
    11: "<q",
    12: "<d",
}
_STRING, _ARRAY = 8, 9


def _read(f: IO[bytes], fmt: str) -> Any:
    size = struct.calcsize(fmt)
    data = f.read(size)
    if len(data) != size:
        raise ValueError("truncated GGUF header")
    return struct.unpack(fmt, data)[0]


def _string(f: IO[bytes]) -> str:
    n = cast(int, _read(f, "<Q"))
    return f.read(n).decode("utf-8", errors="replace")


def _value(f: IO[bytes], kind: int) -> Any:
    if kind in _SCALARS:
        return _read(f, _SCALARS[kind])
    if kind == _STRING:
        return _string(f)
    if kind == _ARRAY:
        item = cast(int, _read(f, "<I"))
        n = cast(int, _read(f, "<Q"))
        # Long arrays (the tokenizer's vocabulary) are read past, not kept.
        items = [_value(f, item) for _ in range(n)]
        return items if n <= 16 else f"<{n} items>"
    raise ValueError(f"unknown GGUF value type {kind}")


def read_gguf_header(path: str) -> dict[str, Any]:
    """Metadata keys and tensor infos of one GGUF file, reading no tensor data."""
    with open(path, "rb") as f:
        if f.read(4) != b"GGUF":
            raise ValueError(f"{path} is not a GGUF file")
        version = cast(int, _read(f, "<I"))
        n_tensors = cast(int, _read(f, "<Q"))
        n_kv = cast(int, _read(f, "<Q"))
        meta: dict[str, Any] = {}
        for _ in range(n_kv):
            key = _string(f)
            meta[key] = _value(f, cast(int, _read(f, "<I")))
        tensors: dict[str, dict[str, Any]] = {}
        for _ in range(n_tensors):
            name = _string(f)
            n_dims = cast(int, _read(f, "<I"))
            dims = [cast(int, _read(f, "<Q")) for _ in range(n_dims)]
            ggml_type = cast(int, _read(f, "<I"))
            _read(f, "<Q")
            tensors[name] = {"dims": dims, "type": ggml_type}
    return {"version": version, "meta": meta, "tensors": tensors}


def header_report(shard1: str, engram: str) -> dict[str, Any]:
    trunk = read_gguf_header(shard1)
    meta = trunk["meta"]
    ctx = {k: v for k, v in meta.items() if k.endswith(".context_length")}
    table = read_gguf_header(engram)
    tensor = table["tensors"].get(ENGRAM_TENSOR)
    return {
        "architecture": meta.get("general.architecture"),
        "context_length": ctx,
        "split_count": meta.get("split.count"),
        "engram_tensor": tensor,
        "engram_split_count": table["meta"].get("split.count"),
    }


# --- HTTP -------------------------------------------------------------------------


def _request(
    base: str,
    method: str,
    path: str,
    body: object | None,
    timeout: float,
    text_limit: int = 2000,
) -> tuple[int, Any]:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        base + path,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if data is not None else {},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            status = resp.status
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        status = exc.code
    text = raw.decode("utf-8", errors="replace")
    try:
        return status, json.loads(text)
    except ValueError:
        return status, text[:text_limit]


def get(base: str, path: str, timeout: float = SHORT_TIMEOUT_S) -> tuple[int, Any]:
    return _request(base, "GET", path, None, timeout)


def post(
    base: str, path: str, body: object, timeout: float = SHORT_TIMEOUT_S
) -> tuple[int, Any]:
    return _request(base, "POST", path, body, timeout)


def wait_ready(base: str, timeout_s: float = READY_TIMEOUT_S) -> float | None:
    """Seconds until the server answered ready, or None (see `_ready`)."""
    start = time.monotonic()
    while time.monotonic() - start < timeout_s:
        try:
            if _ready(base):
                return time.monotonic() - start
        except OSError:
            pass
        time.sleep(5)
    return None


def _ready(base: str) -> bool:
    """`/ready`, since Gufo's `/health` only says the process is alive (which is why
    the gateway will read `/ready` on this engine). llama.cpp, measured beside Gufo in
    G1, has no `/ready`: its `/health` answers 200 only once the model is loaded."""
    status = get(base, "/ready", timeout=5)[0]
    if status == 404:
        status = get(base, "/health", timeout=5)[0]
    return status == 200


def chat(messages: list[dict[str, Any]], **fields: Any) -> dict[str, Any]:
    return {"model": "probe", "messages": messages, **fields}


def _user(text: str) -> list[dict[str, Any]]:
    return [{"role": "user", "content": text}]


def _content(body: Any) -> str:
    try:
        return str(body["choices"][0]["message"]["content"] or "")
    except (KeyError, IndexError, TypeError):
        return ""


# Each field our request shaping sends (llm/openai_compat.py and the slot code), tried
# alone so one refusal does not hide another.
SAMPLER_FIELDS: dict[str, dict[str, Any]] = {
    "temperature": {"temperature": 0.7},
    "top_p": {"top_p": 0.9},
    "top_k": {"top_k": 20},
    "min_p": {"min_p": 0.05},
    "presence_penalty": {"presence_penalty": 0.5},
    "frequency_penalty": {"frequency_penalty": 0.5},
    "repeat_penalty": {"repeat_penalty": 1.05},
    "seed": {"seed": 7},
    "stop": {"stop": ["\n\n"]},
    "reasoning_effort": {"reasoning_effort": "low"},
    "chat_template_kwargs": {"chat_template_kwargs": {"enable_thinking": False}},
    "cache_prompt": {"cache_prompt": True},
    "id_slot": {"id_slot": 0},
    "json_schema": {
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "probe",
                "schema": {
                    "type": "object",
                    "properties": {"ok": {"type": "boolean"}},
                    "required": ["ok"],
                },
            },
        }
    },
    "tools": {
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "get_time",
                    "description": "The current time",
                    "parameters": {"type": "object", "properties": {}},
                },
            }
        ],
        "tool_choice": "auto",
    },
}


def sampler_report(base: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, extra in SAMPLER_FIELDS.items():
        status, body = post(
            base,
            "/v1/chat/completions",
            chat(_user("Reply with one word."), max_tokens=16, **extra),
        )
        out[name] = {
            "status": status,
            "error": None if status == 200 else body,
        }
    return out


def stream_chat(base: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
    """One streamed completion, read to the end. Streaming with `return_progress` keeps
    bytes flowing through a long prefill, where a plain request sends nothing for longer
    than any per-read socket timeout could sensibly allow."""
    req = urllib.request.Request(
        base + "/v1/chat/completions",
        data=json.dumps(
            {
                **body,
                "stream": True,
                "return_progress": True,
                "stream_options": {"include_usage": True},
            }
        ).encode(),
        headers={"Content-Type": "application/json"},
    )
    out: dict[str, Any] = {
        "status": 200,
        "chunks": 0,
        "prompt_progress": False,
        "usage": None,
        "timings": None,
        "content": "",
        "error": None,
    }
    parts: list[str] = []
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for raw in resp:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:") or line.endswith("[DONE]"):
                    continue
                out["chunks"] += 1
                try:
                    event = json.loads(line[5:])
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                out["prompt_progress"] = (
                    out["prompt_progress"] or "prompt_progress" in event
                )
                out["usage"] = event.get("usage") or out["usage"]
                out["timings"] = event.get("timings") or out["timings"]
                if "error" in event:
                    out["error"] = event["error"]
                for choice in event.get("choices") or []:
                    delta = choice.get("delta") if isinstance(choice, dict) else None
                    if isinstance(delta, dict) and delta.get("content"):
                        parts.append(str(delta["content"]))
    except urllib.error.HTTPError as exc:
        out["status"] = exc.code
        out["error"] = exc.read().decode("utf-8", errors="replace")[:2000]
    out["content"] = "".join(parts)
    return out


def stream_report(base: str) -> dict[str, Any]:
    """Whether a stream carries `prompt_progress` (the vitals' prefill meter)."""
    got = stream_chat(
        base, chat(_user("Count from one to five."), max_tokens=32), SHORT_TIMEOUT_S
    )
    return {
        "status": got["status"],
        "chunks": got["chunks"],
        "prompt_progress": got["prompt_progress"],
        "usage": bool(got["usage"]),
        "timings": bool(got["timings"]),
        "error": got["error"],
    }


_CODE_PROMPT = (
    "Write a Python function that parses an ISO 8601 date string into a datetime, "
    "with type hints and a docstring. Only the code."
)
# Our own sampling, as the backend's catalog sends it for Qwen4 (`local_catalog.py`,
# the Flash-Next entry it inherits): Gufo's published speeds are greedy with thinking
# off, which flatters speculation. Runs before 2026-12-21 used temperature 0.6 here,
# which no call of ours does, so their "ours" figures do not compare with later ones.
_OURS = {"temperature": 1.0, "top_p": 0.95, "top_k": 20, "min_p": 0.0}
_OURS_PLAIN = {
    "temperature": 0.7,
    "top_p": 0.8,
    "top_k": 20,
    "min_p": 0.0,
    "presence_penalty": 1.5,
    "chat_template_kwargs": {"enable_thinking": False},
}


def _one_decode(base: str, fields: dict[str, Any]) -> dict[str, Any]:
    start = time.monotonic()
    status, body = post(
        base,
        "/v1/chat/completions",
        chat(_user(_CODE_PROMPT), max_tokens=256, **fields),
    )
    wall = time.monotonic() - start
    usage = body.get("usage", {}) if isinstance(body, dict) else {}
    return {
        "status": status,
        "completion_tokens": int(usage.get("completion_tokens") or 0),
        "wall_s": round(wall, 2),
        "timings": body.get("timings") if isinstance(body, dict) else None,
    }


def _concurrent(base: str, users: int, fields: dict[str, Any]) -> dict[str, Any]:
    results: list[dict[str, Any]] = [{} for _ in range(users)]

    def run(i: int) -> None:
        results[i] = _one_decode(base, fields)

    start = time.monotonic()
    threads = [threading.Thread(target=run, args=(i,)) for i in range(users)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    wall = time.monotonic() - start
    tokens = sum(int(r.get("completion_tokens") or 0) for r in results)
    return {
        "users": users,
        "wall_s": round(wall, 2),
        "aggregate_tok_s": round(tokens / wall, 1) if wall > 0 else None,
        "statuses": sorted({int(r.get("status") or 0) for r in results}),
    }


def decode_report(base: str, sessions: int) -> dict[str, Any]:
    """Short-code decode: greedy with thinking off (Gufo's published shape), then our
    own sampling with thinking on and off, then several users at once: two, every
    session that loaded, and 8 and 14 when they did (Gufo publishes nothing above 8).
    The timings carry the draft acceptance that shows which MTP head serves."""
    greedy = {"temperature": 0, "chat_template_kwargs": {"enable_thinking": False}}
    return {
        "greedy": [_one_decode(base, greedy) for _ in range(3)],
        "ours_thinking": [_one_decode(base, _OURS) for _ in range(3)],
        "ours_plain": [_one_decode(base, _OURS_PLAIN) for _ in range(3)],
        "concurrent": [
            _concurrent(base, n, _OURS)
            for n in sorted({2, sessions, 8, 14})
            if 1 < n <= sessions
        ],
    }


_WORDS = [
    "river",
    "stone",
    "lantern",
    "copper",
    "meadow",
    "signal",
    "harbor",
    "quiet",
    "orchard",
    "ember",
    "canyon",
    "velvet",
    "glacier",
    "thunder",
    "pocket",
    "marble",
    "willow",
    "cipher",
    "falcon",
    "ribbon",
    "summit",
    "cobalt",
    "prairie",
    "anchor",
    "beacon",
    "sparrow",
    "tundra",
    "saffron",
    "compass",
    "lattice",
]


def filler(n_sentences: int, seed: int = 12345) -> list[str]:
    """Deterministic, varied sentences: repetition would let a cache or the model
    shortcut the long-context checks."""
    state = seed
    out: list[str] = []
    for i in range(n_sentences):
        words: list[str] = []
        for _ in range(9):
            state = (state * 1103515245 + 12345) & 0x7FFFFFFF
            words.append(_WORDS[state % len(_WORDS)])
        out.append(f"Entry {i}: the {' '.join(words)}.")
    return out


def tokens_of(base: str, text: str) -> int:
    status, body = post(base, "/tokenize", {"content": text}, timeout=LONG_TIMEOUT_S)
    if status != 200 or not isinstance(body, dict):
        raise RuntimeError(f"/tokenize answered {status}")
    return len(cast(list[Any], body.get("tokens", [])))


def _haystack(count: int, needle_at: float) -> str:
    sentences = filler(count)
    sentences.insert(int(count * needle_at), NEEDLE)
    return " ".join(sentences)


def build_haystack(base: str, target_tokens: int, needle_at: float) -> str:
    """A haystack at most `target_tokens` long. The rate is measured on the whole text,
    not a sample: the entry numbers grow, so a 200-sentence sample under-counts by about
    9% at 300k, which put the first box run's 1M needle past the context."""
    sample = filler(200)
    count = max(1, int(target_tokens / (tokens_of(base, " ".join(sample)) / 200)))
    text = _haystack(count, needle_at)
    for _ in range(4):
        got = tokens_of(base, text)
        if got <= target_tokens:
            break
        count = max(1, int(count * target_tokens / got * 0.995))
        text = _haystack(count, needle_at)
    return text


def long_report(base: str, target_tokens: int, needle_at: float) -> dict[str, Any]:
    text = build_haystack(base, target_tokens, needle_at)
    question = (
        text
        + "\n\nSomewhere above is one sentence about a vault code. "
        + "What is the vault code? Answer with the code only."
    )
    start = time.monotonic()
    got = stream_chat(
        base,
        chat(
            _user(question),
            max_tokens=64,
            temperature=0,
            chat_template_kwargs={"enable_thinking": False},
        ),
        LONG_TIMEOUT_S,
    )
    wall = time.monotonic() - start
    answer = got["content"]
    usage = got["usage"] if isinstance(got["usage"], dict) else {}
    return {
        "status": got["status"],
        "target_tokens": target_tokens,
        "prompt_tokens": usage.get("prompt_tokens"),
        "wall_s": round(wall, 1),
        "prompt_progress": got["prompt_progress"],
        "found": NEEDLE_ANSWER in answer.lower(),
        "answer": answer[:200],
        "timings": got["timings"],
        "error": got["error"],
    }


def _section(name: str, run: Callable[[], object]) -> bool:
    """Emit one section's result, or its error: a failed or timed-out request must not
    cost the sections after it (the 1M needle is last and is the headline number)."""
    try:
        emit(name, run())
    except Exception as exc:  # any failure is a finding, not a crash
        emit(name, {"error": repr(exc)[:2000]})
        return False
    return True


def _metrics(base: str) -> dict[str, Any]:
    # Prometheus text, read whole: the gauges sit far past any error-body cap.
    status, metrics = _request(base, "GET", "/metrics", None, SHORT_TIMEOUT_S, 1 << 22)
    lines = metrics.splitlines() if isinstance(metrics, str) else []
    keep = [
        ln
        for ln in lines
        if not ln.startswith("#") and ("shared_state" in ln or "session" in ln)
    ]
    return {"status": status, "lines": keep[:80]}


def _long_limit(base: str) -> int:
    props = get(base, "/props")[1]
    cap = props.get("max_prompt_tokens") if isinstance(props, dict) else None
    return int(cap) - 1024 if isinstance(cap, int) and cap > 0 else NEEDLE_TARGET_TOKENS


def _sessions(base: str) -> int:
    slots = get(base, "/slots")[1]
    return len(slots) if isinstance(slots, list) else 1


def serve_report(base: str) -> int:
    ready_s = wait_ready(base)
    emit("ready", {"seconds": None if ready_s is None else round(ready_s, 1)})
    if ready_s is None:
        return 3

    def route(path: str) -> Callable[[], object]:
        def run() -> object:
            status, body = get(base, path)
            return {"status": status, "body": body}

        return run

    def template() -> object:
        status, body = post(base, "/apply-template", {"messages": _user("hello")})
        return {"status": status, "body": body}

    sections: list[tuple[str, Callable[[], object]]] = [
        *[(f"route{p.replace('/', '_')}", route(p)) for p in ROUTES],
        ("route_apply_template", template),
        ("metrics", lambda: _metrics(base)),
        ("stream", lambda: stream_report(base)),
        ("samplers", lambda: sampler_report(base)),
        ("decode", lambda: decode_report(base, _sessions(base))),
        (
            "past_native",
            lambda: long_report(base, min(PAST_NATIVE_TOKENS, _long_limit(base)), 0.5),
        ),
        (
            "needle",
            lambda: long_report(
                base, min(NEEDLE_TARGET_TOKENS, _long_limit(base)), 0.4
            ),
        ),
    ]
    failed = [name for name, run in sections if not _section(name, run)]
    return 4 if failed else 0


# --- G1: the patched build against the stock one, and q8_0 against F16 ----------------

_FACTS = (
    "The lighthouse keeper on the north cape is named Orrin Vale.",
    "The evening ferry across the bay is called the Saltwren.",
    "The harbor bell was cast in the year 1887.",
)
_LONG_QUESTION = (
    "Above are three facts: one about a lighthouse keeper, one about a ferry and one "
    "about a "
    "bell. List them, one line each."
)
_RESTORE_QUESTION = (
    "In the text above, what is the evening ferry called? Answer in one line."
)
_IMAGE_QUESTION = (
    "The image is split into four quadrants. Name the colour of each: top-left, "
    "top-right, "
    "bottom-left, bottom-right."
)
_GREEDY = {
    "temperature": 0,
    "seed": 1,
    "max_tokens": 128,
    "chat_template_kwargs": {"enable_thinking": False},
}


def _document(n_sentences: int = 1400) -> str:
    """About 20k tokens: past several pooled-key blocks, with three facts spread through
    it, so the answer depends on attention across the whole window."""
    sentences = filler(n_sentences, seed=777)
    for i, fact in enumerate(_FACTS):
        sentences.insert((i + 1) * n_sentences // 4, fact)
    return " ".join(sentences)


def quadrant_png(size: int = 64) -> bytes:
    """A PNG of four solid quadrants (red, green, blue, yellow), stdlib only."""
    colours = ((220, 30, 30), (30, 160, 60), (30, 60, 220), (230, 200, 30))
    rows = bytearray()
    half = size // 2
    for y in range(size):
        rows.append(0)
        for x in range(size):
            rows.extend(colours[(y >= half) * 2 + (x >= half)])

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(bytes(rows)))
        + chunk(b"IEND", b"")
    )


def _image_message() -> list[dict[str, Any]]:
    url = "data:image/png;base64," + base64.b64encode(quadrant_png()).decode()
    return [
        {
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": url}},
                {"type": "text", "text": _IMAGE_QUESTION},
            ],
        }
    ]


def _greedy_one(base: str, messages: list[dict[str, Any]]) -> dict[str, Any]:
    status, body = post(
        base, "/v1/chat/completions", chat(messages, **_GREEDY), timeout=LONG_TIMEOUT_S
    )
    text = _content(body)
    tokens: list[Any] = []
    if status == 200 and text:
        got, toks = post(base, "/tokenize", {"content": text})
        if got == 200 and isinstance(toks, dict):
            tokens = list(cast(list[Any], toks.get("tokens", [])))
    return {
        "status": status,
        "text": text,
        "tokens": tokens,
        "error": None if status == 200 else body,
    }


# Short, varied prompts for P4's agreement check. Three prompts measured q8_0 against
# F16 too coarsely on the box (one early near-tie, such as dropping a "Here are…"
# preamble, scores a whole answer 0), so the share is averaged over these as well.
_AGREE_PROMPTS = (
    "Explain in three sentences why the sky is blue.",
    "List five uses for a paperclip, one per line.",
    "Write a Python function that returns the n-th Fibonacci number iteratively.",
    "What is the difference between a list and a tuple in Python?",
    "Summarize the causes of the First World War in one paragraph.",
    "Translate 'Where is the train station?' into French, Spanish and German.",
    "Write a haiku about autumn rain.",
    "Explain what a hash table is to a ten-year-old.",
    "Give a SQL query that returns the ten most recent orders per customer.",
    "What are the main differences between TCP and UDP?",
    "Write a short email asking a colleague to move a meeting to Thursday.",
    "Describe how photosynthesis works, step by step.",
    "Write a bash one-liner that counts the lines in every .py file under a folder.",
    "Why do cats purr? Answer briefly.",
    "Compare the climates of Norway and Spain in four sentences.",
    "Write a JavaScript function that debounces another function.",
    "What is the Pythagorean theorem? Give an example with numbers.",
    "Suggest a three-day itinerary for a first visit to Rome.",
    "Explain recursion with a simple example.",
    "What does the HTTP status code 429 mean, and how should a client respond?",
    "Write a limerick about a forgetful robot.",
    "List the planets of the solar system in order from the sun.",
    "Explain the difference between weather and climate.",
    "Write a Rust function that reverses a string.",
    "What are three good habits for writing maintainable code?",
    "Describe the water cycle in five short steps.",
    "Explain what a mutex is and when you would use one.",
    "Give a recipe for a simple tomato pasta sauce.",
    "What is inflation, and what usually causes it?",
    "Write a regular expression that matches a US ZIP code, and explain it.",
    "Explain the rules of tic-tac-toe.",
    "What are the pros and cons of working from home? Two of each.",
    "Write a Python class for a bank account with deposit and withdraw methods.",
    "Explain why the moon has phases.",
    "Name four famous paintings and their painters.",
    "How does a bicycle stay upright when it is moving?",
    "Write a short motivational message for someone starting a new job.",
    "Explain big-O notation with two examples.",
    "What is the capital of Australia, and why is it not Sydney?",
    "Write a Go function that sums a slice of integers.",
)


def greedy_report(base: str, image: bool, many: bool = False) -> dict[str, Any]:
    """Greedy answers, in a fixed order both builds see alike: a long prompt, a short
    one in between, then the long document again with a new question, which resumes
    from the cached document (a restore on both builds, never restored against cold).
    `many` adds the short agreement prompts after them."""
    doc = _document()
    out: dict[str, Any] = {}
    out["long"] = _greedy_one(base, _user(doc + "\n\n" + _LONG_QUESTION))
    out["code"] = _greedy_one(base, _user(_CODE_PROMPT))
    out["restore"] = _greedy_one(base, _user(doc + "\n\n" + _RESTORE_QUESTION))
    if image:
        out["image"] = _greedy_one(base, _image_message())
    if many:
        for i, prompt in enumerate(_AGREE_PROMPTS):
            out[f"p{i:02d}"] = _greedy_one(base, _user(prompt))
    return out


def _last_result(path: str, prefix: str, exact: bool = False) -> dict[str, Any] | None:
    """The last RESULT in `path` whose name starts with `prefix`, or is it (`exact`:
    `bench_q8_mix` must not read `bench_q8_mix_fit`'s line)."""
    found: dict[str, Any] | None = None
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            at = line.find(f"{TAG} RESULT {prefix}")
            if at < 0:
                continue
            _, _, rest = line[at:].partition(f"RESULT {prefix}")
            if exact and not rest.startswith(" "):
                continue
            _, _, payload = rest.partition(" ")
            try:
                value = json.loads(payload)
            except ValueError:
                continue
            if isinstance(value, dict):
                found = cast(dict[str, Any], value)
    return found


def _answers(run: dict[str, Any] | None) -> dict[str, dict[str, Any]] | None:
    """The per-prompt answers of a greedy run, or None for a run that errored before
    answering (its result is `{"error": …}`, not prompts)."""
    if not run or "error" in run:
        return None
    if not all(isinstance(v, dict) for v in run.values()):
        return None
    return cast(dict[str, dict[str, Any]], run)


def compare_report(path_a: str, path_b: str) -> dict[str, Any]:
    """Token agreement of two greedy runs, prompt by prompt: identical text, the tokens
    they share before the first difference, and that share of the longer answer."""
    a = _answers(_last_result(path_a, "greedy_"))
    b = _answers(_last_result(path_b, "greedy_"))
    if a is None or b is None:
        missing = [p for p, v in ((path_a, a), (path_b, b)) if v is None]
        return {"error": f"no greedy answers in {', '.join(missing)}"}
    prompts: dict[str, Any] = {}
    for name in sorted(set(a) & set(b)):
        ra, rb = a[name], b[name]
        if ra.get("status") != 200 or rb.get("status") != 200:
            prompts[name] = {
                "error": "a request failed",
                "status": [ra.get("status"), rb.get("status")],
            }
            continue
        ta, tb = list(ra.get("tokens") or []), list(rb.get("tokens") or [])
        shared = 0
        for x, y in zip(ta, tb, strict=False):
            if x != y:
                break
            shared += 1
        longest = max(len(ta), len(tb), 1)
        prompts[name] = {
            "identical": ra.get("text") == rb.get("text"),
            "shared_tokens": shared,
            "of": longest,
            "share": round(shared / longest, 4),
        }
    scored = [p for p in prompts.values() if "share" in p]
    return {
        "prompts": prompts,
        "identical": sum(1 for p in scored if p["identical"]),
        "of": len(prompts),
        "mean_share": round(sum(p["share"] for p in scored) / len(scored), 4)
        if scored
        else None,
    }


# The q8 K/V types past q8_0 (patch 0005). Each is measured as q8_0 is and reported
# beside it; the verdict still judges q8_0, the default.
Q8_VARIANTS = ("q8_fit", "q8_mix", "q8_mix_fit")


def verdict_report(folder: str) -> dict[str, Any]:
    """P4's judged exit (GUFO_ENGINE_PLAN G1) from this run's own results: q8_0 agrees
    with F16 at least as well as llama.cpp's q8_0 does with its F16, over the prompts
    both measured, and q8_0's prefill and decode at 32k are within 10% of F16's. Reads
    the run's `greedy-<tag>.log` files and `bench.log` in `folder`. `variants` holds the
    same two measures for each other q8 type that ran, unjudged."""

    def log(name: str) -> str:
        return os.path.join(folder, name)

    out: dict[str, Any] = {}
    variants: dict[str, dict[str, Any]] = {}
    ok = True
    gufo = _compare_files(log("greedy-patched-f16.log"), log("greedy-patched-q8.log"))
    llama = _compare_files(log("greedy-llama-f16.log"), log("greedy-llama-q8_0.log"))

    def share(rep: dict[str, Any], names: list[str]) -> float | None:
        got = [rep["prompts"][n].get("share") for n in names]
        vals = [g for g in got if isinstance(g, float | int)]
        if not names or len(vals) != len(names):
            return None
        return round(sum(vals) / len(vals), 4)

    if "error" in gufo or "error" in llama:
        out["agreement"] = {"error": gufo.get("error") or llama.get("error")}
        ok = False
        common = sorted(gufo.get("prompts", {}))
    else:
        common = sorted(set(gufo["prompts"]) & set(llama["prompts"]))
        g, ll = share(gufo, common), share(llama, common)
        agree = g is not None and ll is not None and g >= ll
        out["agreement"] = {
            "prompts": common,
            "gufo_q8": g,
            "llama_q8": ll,
            "ok": agree,
        }
        ok = ok and agree
    for kv in Q8_VARIANTS:
        rep = _compare_files(
            log("greedy-patched-f16.log"), log(f"greedy-patched-{kv}.log")
        )
        if "error" in rep:
            continue
        # Over q8_0's prompts where it has them, so the two compare; llama.cpp's run
        # is not needed for a type's own number.
        if common and not set(common) <= set(rep["prompts"]):
            continue
        got = share(rep, common or sorted(rep["prompts"]))
        if got is not None:
            variants[kv] = {"share": got}
    speed: dict[str, Any] = {}
    try:
        f16 = _last_result(log("bench.log"), "bench_f16")
        q8 = _last_result(log("bench.log"), "bench_q8_0")
    except OSError:
        f16 = q8 = None
    for key in ("pp_32k", "tg_32k"):
        a = (f16 or {}).get(key)
        b = (q8 or {}).get(key)
        if isinstance(a, float | int) and isinstance(b, float | int) and a > 0:
            speed[key] = {"f16": a, "q8_0": b, "ratio": round(b / a, 4)}
        else:
            speed[key] = {"error": "not measured"}
    speed_ok = all("ratio" in v and v["ratio"] >= 0.9 for v in speed.values())
    out["speed"] = {**speed, "ok": speed_ok}
    for kv in Q8_VARIANTS:
        try:
            bench = _last_result(log("bench.log"), f"bench_{kv}", exact=True)
        except OSError:
            bench = None
        for key in ("pp_32k", "tg_32k"):
            a, b = (f16 or {}).get(key), (bench or {}).get(key)
            if isinstance(a, float | int) and isinstance(b, float | int) and a > 0:
                variants.setdefault(kv, {})[f"{key}_ratio"] = round(b / a, 4)
    if variants:
        out["variants"] = variants
    out["ok"] = ok and speed_ok
    return out


def _compare_files(path_a: str, path_b: str) -> dict[str, Any]:
    try:
        return compare_report(path_a, path_b)
    except OSError as exc:
        return {"error": str(exc)}


def full_report(base: str, tag: str, targets: list[int]) -> int:
    """The 2M x 14 x 1M load: that it serves a request, its pool, then needles."""
    ready_s = wait_ready(base)
    if ready_s is None:
        emit(f"full_{tag}", {"loaded": False})
        return 3
    failed = 0
    got: dict[str, Any] = {}

    def smoke() -> object:
        got["decode"] = _one_decode(base, _OURS)
        return {"loaded": True, "decode": got["decode"], "metrics": _metrics(base)}

    ok = _section(f"full_{tag}", smoke)
    failed += not ok or got["decode"].get("status") != 200
    limit = _long_limit(base)
    for target in targets:
        n = min(target, limit)

        def needle(n: int = n) -> object:
            got["needle"] = long_report(base, n, 0.4)
            return got["needle"]

        got.pop("needle", None)
        ok = _section(f"needle_{tag}_{target // 1024}k", needle)
        # A needle that answers but is not found is a failed check, not a pass.
        failed += not ok or not got["needle"].get("found")
    return 4 if failed else 0


def pool_image_report(
    base: str, conversations: int = 4, tokens: int = 66_000
) -> dict[str, Any]:
    """An image against a pool already full of idle cached conversations: P2 charges
    images to the pool, and a short pool must reclaim idle state before it refuses.
    Four of 66k overrun the 262,144-token pool the serve is given (`gufo-probe-g1.sh`),
    so the last fill already had to reclaim and the image finds no free room: it can
    only be served by reclaiming idle state. The pool's metrics are kept from before
    and after the image, to read the reclaim."""
    filled: list[int] = []
    for i in range(conversations):
        text = f"Conversation {i}. " + build_haystack(base, tokens, 0.5)
        status, _ = post(
            base,
            "/v1/chat/completions",
            chat(_user(text + "\n\nReply with one word."), max_tokens=4, temperature=0),
            timeout=LONG_TIMEOUT_S,
        )
        filled.append(status)
    before = _metrics(base)
    image = _greedy_one(base, _image_message())
    return {
        "filled": filled,
        "image_status": image["status"],
        "image_text": image["text"][:200],
        "error": image["error"],
        "metrics_before": before,
        "metrics": _metrics(base),
    }


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[0] == "header":
        try:
            emit("header", header_report(argv[1], argv[2]))
        except (OSError, ValueError) as exc:
            emit("header", {"error": str(exc)})
            return 2
        return 0
    if len(argv) == 2 and argv[0] == "ready":
        try:
            return 0 if _ready(argv[1].rstrip("/")) else 1
        except OSError:
            return 1
    if len(argv) == 2 and argv[0] == "serve":
        return serve_report(argv[1].rstrip("/"))
    flags = set(argv[3:])
    if (
        len(argv) >= 3
        and argv[0] == "greedy"
        and flags <= {"--image", "--many"}
        and len(flags) == len(argv) - 3
    ):
        base, tag = argv[1].rstrip("/"), argv[2]
        if wait_ready(base, timeout_s=600) is None:
            emit(f"greedy_{tag}", {"error": "not ready"})
            return 3
        ok = _section(
            f"greedy_{tag}",
            lambda: greedy_report(base, "--image" in flags, "--many" in flags),
        )
        return 0 if ok else 4
    if len(argv) == 4 and argv[0] == "compare":
        got = _compare_files(argv[1], argv[2])
        emit(argv[3], got)
        same = "error" not in got and got["of"] > 0 and got["identical"] == got["of"]
        return 0 if same else 1
    if len(argv) == 4 and argv[0] == "full":
        targets = [int(t) for t in argv[3].split(",") if t.strip()]
        return full_report(argv[1].rstrip("/"), argv[2], targets)
    if len(argv) == 2 and argv[0] == "poolimage":
        base = argv[1].rstrip("/")
        pool: dict[str, Any] = {}

        def run() -> object:
            pool.update(pool_image_report(base))
            return pool

        ok = _section("pool_image", run)
        served = pool.get("image_status") == 200 and all(
            s == 200 for s in pool.get("filled", [None])
        )
        return 0 if ok and served else 4
    if len(argv) == 2 and argv[0] == "verdict":
        got = verdict_report(argv[1].rstrip("/"))
        emit("p4_verdict", got)
        return 0 if got.get("ok") else 1
    print(
        "usage: gufo_probe header <shard1> <engram> | ready <url> | serve <url>"
        " | greedy <url> <tag> [--image] [--many] | compare <a> <b> <name>"
        " | full <url> <tag> <targets> | poolimage <url> | verdict <folder>",
        file=sys.stderr,
    )
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
