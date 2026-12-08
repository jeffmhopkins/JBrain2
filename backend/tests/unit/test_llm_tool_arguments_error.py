"""Unreadable tool arguments get their own error class, so a caller that can carry on
without the call tells them from an overflow or a 4xx, which recur."""

import pytest

from jbrain.llm.anthropic import _parse_tool_args
from jbrain.llm.errors import LlmBadResponseError, LlmToolArgumentsError
from jbrain.llm.openai_compat import OpenAiCompatClient


def client() -> OpenAiCompatClient:
    return OpenAiCompatClient("http://x", "", provider="local")


@pytest.mark.parametrize("cut", ['{"seat": "s1", "ask": "Wha', "[1, 2]"])
def test_a_tool_call_cut_off_mid_arguments_is_a_tool_arguments_error(cut: str) -> None:
    raw = {"id": "c1", "function": {"name": "spotlight", "arguments": cut}}
    with pytest.raises(LlmToolArgumentsError):
        client()._tool_call(raw)
    with pytest.raises(LlmToolArgumentsError):
        client()._finish_tool_call({"id": "c1", "name": "spotlight", "args": cut})
    with pytest.raises(LlmToolArgumentsError):
        _parse_tool_args(cut)


def test_it_is_still_a_bad_response_for_every_existing_handler() -> None:
    assert issubclass(LlmToolArgumentsError, LlmBadResponseError)
    assert client()._tool_call(
        {"id": "c1", "function": {"name": "spotlight", "arguments": '{"seat": "s1"}'}}
    ).arguments == {"seat": "s1"}
