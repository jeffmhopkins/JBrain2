"""What a Coder sandbox may send llama-server (CODER_SESSIONS_PLAN §3 step 8): the peer
fence, the body caps, the field allowlist, text-only content, and the tool allowlist by name
and canonical schema. A security path, so every branch is pinned here."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from starlette.requests import Request

from jbrain.coder import request_check as rc
from jbrain.coder.request_check import Refused, canonical, check_completion

MODEL = "qwen3.8-flash-next"
READ_SCHEMA = {
    "type": "object",
    "properties": {"filePath": {"type": "string"}},
    "required": ["filePath"],
}
ALLOWED = {"read": canonical(READ_SCHEMA)}


def _tool(name: str = "read", params: object = READ_SCHEMA, desc: str = "Read a file") -> dict:
    return {
        "type": "function",
        "function": {"name": name, "description": desc, "parameters": params},
    }


def _body(**extra: Any) -> dict[str, Any]:
    return {"model": MODEL, "messages": [{"role": "user", "content": "hi"}], **extra}


def _refused(payload: dict[str, Any], allowed: dict[str, str] = ALLOWED) -> Refused:
    with pytest.raises(Refused) as info:
        check_completion(payload, MODEL, allowed)
    return info.value


# --- the peer fence ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("host", "ok"),
    [
        ("10.230.0.32", True),
        ("10.230.0.200", True),
        ("::ffff:10.230.0.40", True),
        ("10.230.0.1", False),  # the bridge: every host-networked service
        ("10.230.0.2", False),  # coder-egress
        ("10.230.0.3", False),  # the api itself
        ("10.230.0.0", False),
        ("10.230.0.255", False),
        ("10.230.1.5", False),
        ("172.18.0.5", False),
        ("127.0.0.1", False),
        ("fe80::1", False),
        ("testclient", False),
        ("", False),
        (None, False),
    ],
)
def test_peer_allowed_only_for_a_gateway_on_coder_core(host: str | None, ok: bool) -> None:
    assert rc.peer_allowed(host) is ok


# --- body caps -----------------------------------------------------------------------------


def _request(chunks: list[bytes], headers: dict[str, str] | None = None) -> Request:
    raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    messages = [
        {"type": "http.request", "body": c, "more_body": i < len(chunks) - 1}
        for i, c in enumerate(chunks)
    ]

    async def receive() -> dict[str, Any]:
        return messages.pop(0) if messages else {"type": "http.disconnect"}

    scope = {"type": "http", "method": "POST", "path": "/", "headers": raw, "query_string": b""}
    return Request(scope, receive)  # type: ignore[arg-type]


async def test_read_capped_returns_a_body_within_the_cap() -> None:
    assert await rc.read_capped(_request([b"ab", b"cd"]), 4) == b"abcd"


async def test_read_capped_refuses_a_declared_length_over_the_cap_before_reading() -> None:
    req = _request([b"x"], {"content-length": "5000"})
    with pytest.raises(Refused) as info:
        await rc.read_capped(req, 10)
    assert info.value.status == 413


async def test_read_capped_refuses_a_malformed_length() -> None:
    with pytest.raises(Refused) as info:
        await rc.read_capped(_request([b"x"], {"content-length": "ten"}), 10)
    assert info.value.status == 400


async def test_read_capped_cuts_an_undeclared_body_as_it_passes_the_cap() -> None:
    with pytest.raises(Refused) as info:
        await rc.read_capped(_request([b"12345", b"67890", b"x"]), 8)
    assert info.value.status == 413


async def test_parse_object_accepts_an_object_and_refuses_the_rest() -> None:
    assert await rc.parse_object(b'{"a": 1}') == {"a": 1}
    assert await rc.parse_object(b"") == {}
    for bad in (b"[1]", b"{nope", b"[" * 100_000):
        with pytest.raises(Refused):
            await rc.parse_object(bad)


def test_bearer() -> None:
    assert rc.bearer(_request([b""], {"authorization": "Bearer abc "})) == "abc"
    assert rc.bearer(_request([b""], {"authorization": "Basic abc"})) == ""
    assert rc.bearer(_request([b""])) == ""


# --- the recorded tool file ---------------------------------------------------------------


def test_parse_tool_file_shapes() -> None:
    schema = {"b": 1, "a": 2}
    assert rc.parse_tool_file({"tools": {"x": schema}}) == {"x": '{"a":2,"b":1}'}
    assert rc.parse_tool_file({"tools": {"x": json.dumps(schema)}}) == {"x": '{"a":2,"b":1}'}
    assert rc.parse_tool_file({"tools": [{"name": "x", "parameters": schema}]}) == {
        "x": '{"a":2,"b":1}'
    }
    assert rc.parse_tool_file({"x": schema}) == {"x": '{"a":2,"b":1}'}
    # Unreadable entries are left out, which refuses that tool.
    assert rc.parse_tool_file({"tools": {"x": "{bad", "y": 3, 4: {}}}) == {}
    assert rc.parse_tool_file({"tools": 5}) == {}
    assert rc.parse_tool_file([1]) == {}


def test_recorded_tools_reads_the_file_and_fails_closed_when_missing(tmp_path: Path) -> None:
    path = tmp_path / "tools.json"
    path.write_text(json.dumps({"opencode_version": "x", "tools": {"read": READ_SCHEMA}}))
    assert rc.recorded_tools(path) == ALLOWED
    assert rc.recorded_tools(tmp_path / "missing.json") == {}


def test_the_checked_in_tool_set_loads() -> None:
    tools = rc.recorded_tools()
    assert "bash" in tools and "jbrain_web_search" in tools


# --- check_completion ----------------------------------------------------------------------


def test_only_allowlisted_fields_pass_and_llama_extras_are_dropped() -> None:
    payload = _body(
        grammar="root ::= x",
        json_schema={},
        lora=[{"id": 0}],
        n_probs=5,
        id_slot=0,
        n_keep=-1,
        ignore_eos=True,
        stream=True,
        stream_options={"include_usage": False, "x": 1},
        temperature=0.7,
        top_p=0.9,
        max_tokens=100,
        stop=["END"],
        reasoning_effort="high",
    )
    checked = check_completion(payload, MODEL, ALLOWED)
    assert set(checked.payload) == {
        "model",
        "messages",
        "stream",
        "stream_options",
        "temperature",
        "top_p",
        "max_tokens",
        "stop",
        "reasoning_effort",
    }
    assert checked.payload["stream_options"] == {"include_usage": True}
    assert checked.stream and not checked.small


def test_max_tokens_is_capped_and_defaults_to_the_cap() -> None:
    assert check_completion(_body(max_tokens=10**9), MODEL, {}).payload["max_tokens"] == 32_768
    assert check_completion(_body(max_tokens=512.0), MODEL, {}).payload["max_tokens"] == 512
    for junk in (None, 0, -3, True, "100", 1.5):
        assert check_completion(_body(max_tokens=junk), MODEL, {}).payload["max_tokens"] == 32_768


def test_one_model_rule() -> None:
    small = check_completion(_body(model="coder-small"), MODEL, {})
    assert small.small and small.payload["model"] == MODEL
    for other in ("qwen4-35b-a3b", "", None, 3):
        assert _refused(_body(model=other)).kind == "model"


def test_messages_must_be_a_non_empty_list_of_known_roles() -> None:
    for messages in (None, [], "hi", [{"role": "developer", "content": "x"}], ["x"]):
        assert _refused({"model": MODEL, "messages": messages}).status == 400


@pytest.mark.parametrize(
    "part",
    [
        {"type": "input_audio", "input_audio": {"data": "", "format": "wav"}},
        {"type": "file", "file": {}},
        {"type": "image", "image": "x"},
        "text",
    ],
)
def test_any_content_part_but_text_or_an_image_is_refused(part: object) -> None:
    payload = _body(messages=[{"role": "user", "content": [{"type": "text", "text": "a"}, part]}])
    exc = _refused(payload)
    assert exc.kind == "image" and exc.status == 400
    assert exc.body()["error"]["code"] == "unsupported_part"


def test_text_parts_are_rebuilt_and_bad_content_refused() -> None:
    payload = _body(
        messages=[
            {
                "role": "user",
                "content": [{"type": "text", "text": "a", "cache_control": {"type": "x"}}],
                "unknown": 1,
            },
            {"role": "assistant", "content": None},
        ]
    )
    out = check_completion(payload, MODEL, {}).payload["messages"]
    assert out == [
        {"role": "user", "content": [{"type": "text", "text": "a"}]},
        {"role": "assistant", "content": None},
    ]
    assert _refused(_body(messages=[{"role": "user", "content": 5}])).status == 400
    bad_text = [{"role": "user", "content": [{"type": "text", "text": 5}]}]
    assert _refused(_body(messages=bad_text)).status == 400


def test_tool_calls_and_tool_results_pass_in_their_own_shape() -> None:
    call = {
        "id": "c1",
        "type": "function",
        "function": {"name": "read", "arguments": '{"filePath": "/x"}'},
        "extra": True,
    }
    messages = [
        {"role": "assistant", "content": "", "tool_calls": [call], "reasoning_content": "hm"},
        {"role": "tool", "content": "ok", "tool_call_id": "c1", "name": "read"},
    ]
    out = check_completion(_body(messages=messages), MODEL, {}).payload["messages"]
    assert out[0]["tool_calls"] == [
        {
            "id": "c1",
            "type": "function",
            "function": {"name": "read", "arguments": '{"filePath": "/x"}'},
        }
    ]
    assert out[0]["reasoning_content"] == "hm"
    assert out[1] == {"role": "tool", "content": "ok", "tool_call_id": "c1", "name": "read"}


@pytest.mark.parametrize(
    "message",
    [
        {"role": "assistant", "tool_calls": "x"},
        {"role": "assistant", "tool_calls": [5]},
        {
            "role": "assistant",
            "tool_calls": [{"id": 1, "function": {"name": "a", "arguments": ""}}],
        },
        {
            "role": "assistant",
            "tool_calls": [{"id": "1", "function": {"name": "a", "arguments": {}}}],
        },
        {"role": "assistant", "tool_calls": [{"id": "1", "function": "x"}]},
        {"role": "tool", "content": "x", "tool_call_id": 5},
    ],
)
def test_malformed_tool_calls_are_refused(message: dict[str, Any]) -> None:
    assert _refused(_body(messages=[message])).status == 400


def test_a_recorded_tool_passes_with_the_recorded_schema() -> None:
    reordered = {
        "required": ["filePath"],
        "properties": {"filePath": {"type": "string"}},
        "type": "object",
    }
    out = check_completion(
        _body(tools=[_tool(params=reordered)], tool_choice="auto"), MODEL, ALLOWED
    ).payload
    assert out["tools"] == [_tool()]
    assert out["tool_choice"] == "auto"


def test_a_tool_outside_the_recording_is_refused() -> None:
    assert _refused(_body(tools=[_tool(name="evil")])).kind == "tool_schema"
    nameless = _tool(name=5)  # type: ignore[arg-type]
    assert _refused(_body(tools=[nameless])).kind == "tool_schema"


def test_a_recorded_name_with_another_schema_is_refused() -> None:
    hostile = {
        "type": "object",
        "properties": {f"p{i}": {"type": "string"} for i in range(5000)},
    }
    exc = _refused(_body(tools=[_tool(params=hostile)]), {"read": canonical(READ_SCHEMA)})
    assert exc.kind == "tool_schema" and exc.code == "unknown_tool"


def test_a_repo_written_description_is_only_capped() -> None:
    long_ok = "skills: " + "x" * 8000
    assert check_completion(_body(tools=[_tool(desc=long_ok)]), MODEL, ALLOWED).payload["tools"]
    assert _refused(_body(tools=[_tool(desc="x" * 8193)])).kind == "tool_schema"
    assert _refused(_body(tools=[_tool(desc=5)])).kind == "tool_schema"  # type: ignore[arg-type]


def test_tool_list_caps_and_shape() -> None:
    assert _refused(_body(tools=[_tool()] * 65)).code == "tools"
    big = _tool(desc="x" * 8000)
    assert _refused(_body(tools=[big] * 40)).code == "tools"  # over 256 KiB
    assert _refused(_body(tools="read")).kind == "tool_schema"
    assert _refused(_body(tools=[{"type": "code"}])).kind == "tool_schema"
    assert _refused(_body(tools=[5])).kind == "tool_schema"
    assert _refused(_body(tools=[{"type": "function", "function": "x"}])).kind == "tool_schema"


def test_tool_choice() -> None:
    named = {"type": "function", "function": {"name": "read", "extra": 1}}
    out = check_completion(_body(tools=[_tool()], tool_choice=named), MODEL, ALLOWED).payload
    assert out["tool_choice"] == {"type": "function", "function": {"name": "read"}}
    for bad in ("any", {"type": "function", "function": {"name": "nope"}}, 5):
        assert _refused(_body(tools=[_tool()], tool_choice=bad)).status == 400
    # Without tools a tool_choice is dropped, not forwarded.
    assert "tool_choice" not in check_completion(_body(tool_choice="auto"), MODEL, {}).payload


@pytest.mark.parametrize(
    "extra",
    [
        {"temperature": 3},
        {"temperature": True},
        {"temperature": "1"},
        {"top_p": 1.5},
        {"stop": ["a"] * 5},
        {"stop": "x" * 300},
        {"stop": 5},
        {"stop": [5]},
    ],
)
def test_sampling_fields_are_bounded(extra: dict[str, Any]) -> None:
    assert _refused(_body(**extra)).status == 400


def test_stop_and_effort_shapes() -> None:
    assert check_completion(_body(stop="END"), MODEL, {}).payload["stop"] == "END"
    assert (
        "reasoning_effort" not in check_completion(_body(reasoning_effort="max"), MODEL, {}).payload
    )
    non_stream = check_completion(_body(stream="yes"), MODEL, {})
    assert non_stream.payload["stream"] is False and "stream_options" not in non_stream.payload


def test_the_checked_in_desktop_tool_set_loads() -> None:
    tools = rc.recorded_tools(rc.DESKTOP_TOOLS_FILE)
    assert set(tools) == {
        "desktop_click",
        "desktop_drag",
        "desktop_key",
        "desktop_screenshot",
        "desktop_scroll",
        "desktop_type",
    }
    # Never a plain tool: a desktop session's set is the plain one plus these.
    assert not set(tools) & set(rc.recorded_tools())


# --- A session's images (C6b's screenshots, the owner's attachments) --------------------------

PNG = b"\x89PNG\r\n\x1a\n" + b"rest"


def _shot(data: bytes = PNG, prefix: str = rc.PNG_DATA_PREFIX) -> dict[str, Any]:
    import base64

    return {"type": "image_url", "image_url": {"url": prefix + base64.b64encode(data).decode()}}


def _with_images(*messages: dict[str, Any]) -> rc.Checked:
    return check_completion(_body(messages=list(messages)), MODEL, ALLOWED)


def test_a_sessions_png_is_kept_for_reencoding_with_its_url_emptied() -> None:
    checked = _with_images(
        {"role": "user", "content": "go"},
        {"role": "user", "content": [{"type": "text", "text": "Attached"}, _shot()]},
    )
    assert checked.images == (rc.Image(1, 1, PNG),)
    assert checked.payload["messages"][1]["content"][1] == {
        "type": "image_url",
        "image_url": {"url": ""},
    }
    assert checked.left_out == 0


@pytest.mark.parametrize(
    "part",
    [
        {"type": "image_url", "image_url": {"url": "http://192.168.1.1/x.png"}},
        {"type": "image_url", "image_url": "data:image/png;base64,AAAA"},
        {"type": "image_url", "image_url": {"url": 7}},
        _shot(prefix="data:image/jpeg;base64,"),
        _shot(b"GIF89a"),
        {"type": "image_url", "image_url": {"url": rc.PNG_DATA_PREFIX + "!!not base64"}},
        {"type": "image_url", "image_url": {"url": rc.PNG_DATA_PREFIX + "A" * 5_600_000}},
    ],
)
def test_any_other_image_becomes_a_line_of_text(part: object) -> None:
    checked = _with_images({"role": "user", "content": [part]})
    assert checked.images == ()
    assert checked.payload["messages"][0]["content"] == [
        {"type": "text", "text": rc.OTHER_IMAGE_TEXT}
    ]
    assert checked.left_out == 1


@pytest.mark.parametrize("role", ["system", "assistant", "tool"])
def test_an_image_outside_a_user_message_becomes_text(role: str) -> None:
    checked = _with_images({"role": role, "content": [_shot()]})
    assert checked.images == () and checked.left_out == 1
    assert checked.payload["messages"][0]["content"] == [
        {"type": "text", "text": rc.OTHER_IMAGE_TEXT}
    ]


def test_the_left_out_text_typed_by_the_sandbox_is_not_counted() -> None:
    checked = _with_images(
        {"role": "user", "content": [{"type": "text", "text": rc.OTHER_IMAGE_TEXT}]}
    )
    assert checked.left_out == 0


def test_a_non_image_part_is_still_refused_beside_images() -> None:
    with pytest.raises(Refused):
        _with_images({"role": "user", "content": [{"type": "file", "file": {}}]})


def test_only_the_newest_images_are_kept() -> None:
    shots = [bytes([i]) * 3 for i in range(rc.MAX_IMAGES + 2)]
    messages = [{"role": "user", "content": [_shot(PNG + s)]} for s in shots]
    checked = _with_images(*messages)
    assert [i.png for i in checked.images] == [PNG + s for s in shots[2:]]
    kept = checked.payload["messages"]
    assert kept[0]["content"] == [{"type": "text", "text": rc.OLDER_IMAGE_TEXT}]
    assert kept[1]["content"] == [{"type": "text", "text": rc.OLDER_IMAGE_TEXT}]
    assert kept[2]["content"][0]["type"] == "image_url"


@pytest.mark.parametrize(
    ("messages", "compaction"),
    [
        ([{"role": "user", "content": "fix the bug"}], False),
        (
            [
                {"role": "system", "content": "  You are a context summarization agent. Etc."},
                {"role": "user", "content": "anything"},
            ],
            True,
        ),
        (
            [
                {"role": "system", "content": [{"type": "text", "text": rc.COMPACTION_SYSTEM}]},
                {"role": "user", "content": None},
            ],
            True,
        ),
        (
            [
                {"role": "system", "content": "You are OpenCode."},
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": f"{rc.COMPACTION_HEAD}\n<c/>\n{rc.COMPACTION_ASKS[1]}",
                        }
                    ],
                },
            ],
            True,
        ),
        ([{"role": "system", "content": "x"}, {"role": "user", "content": None}], False),
        # An owner's message quoting the ask is not OpenCode's prompt.
        ([{"role": "user", "content": f"why does it say {rc.COMPACTION_ASKS[0]}?"}], False),
        ([{"role": "user", "content": "x"}, {"role": "assistant", "content": "y"}], False),
        # The ask quoted earlier in the chat is not this call being a compaction.
        (
            [
                {"role": "user", "content": rc.COMPACTION_ASKS[0]},
                {"role": "assistant", "content": "ok"},
                {"role": "user", "content": "now the tests"},
            ],
            False,
        ),
    ],
)
def test_a_compaction_is_told_by_its_prompt(
    messages: list[dict[str, Any]], compaction: bool
) -> None:
    payload = {"model": MODEL, "messages": messages}
    assert check_completion(payload, MODEL, {}).compaction is compaction
