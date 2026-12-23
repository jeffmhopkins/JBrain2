"""Logs endpoints: tail defaults and cap, 404s, and SSE framing."""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from supervisor.gateway import (
    COMPOSE_SERVICE_LABEL,
    ComposeDockerGateway,
    hide_url_secrets,
)
from tests.conftest import AUTH, FakeGateway


def test_logs_returns_plaintext_lines(client: TestClient) -> None:
    response = client.get("/logs/api", headers=AUTH)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert response.text == "line one\nline two\nline three"


def test_logs_default_tail_is_200(client: TestClient, gateway: FakeGateway) -> None:
    client.get("/logs/api", headers=AUTH)

    assert gateway.log_requests == [("api", 200)]


def test_logs_respects_tail_param(client: TestClient, gateway: FakeGateway) -> None:
    response = client.get("/logs/api", params={"tail": 2}, headers=AUTH)

    assert response.text == "line two\nline three"
    assert gateway.log_requests == [("api", 2)]


def test_logs_tail_capped_at_2000(client: TestClient, gateway: FakeGateway) -> None:
    response = client.get("/logs/api", params={"tail": 5000}, headers=AUTH)

    assert response.status_code == 200
    assert gateway.log_requests == [("api", 2000)]


def test_logs_unknown_service_is_404(client: TestClient) -> None:
    assert client.get("/logs/nope", headers=AUTH).status_code == 404


def test_stream_emits_sse_events(client: TestClient) -> None:
    with client.stream("GET", "/logs/api/stream", headers=AUTH) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        body = "".join(response.iter_text())

    assert body == "data: line one\n\ndata: line two\n\ndata: line three\n\n"


def test_stream_unknown_service_is_404(client: TestClient) -> None:
    assert client.get("/logs/nope/stream", headers=AUTH).status_code == 404


def test_a_url_token_is_hidden_in_every_services_log() -> None:
    line = (
        '{"logger":"http.log.error","uri":"/api/feed/appointments.ics?token=s3cr3t",'
        '"status":502}\n'
    )

    def docker_logs(stream: bool = False, **_kw: Any) -> Any:
        # Split inside the token: a chunk is not a line.
        return (
            iter([line[:75].encode(), line[75:].encode()]) if stream else line.encode()
        )

    container = SimpleNamespace(
        labels={COMPOSE_SERVICE_LABEL: "proxy"}, logs=docker_logs, status="running"
    )
    client = SimpleNamespace(containers=SimpleNamespace(list=lambda **_kw: [container]))
    gateway = ComposeDockerGateway(cast(Any, client), "jbrain", "/opt/jbrain2")

    shown = line.replace("s3cr3t", "[hidden]")
    assert gateway.logs("proxy", 10) == shown
    assert list(gateway.stream_logs("proxy")) == [shown.rstrip("\n")]


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("GET /x?a=1&token=s3cr3t&b=2 200", "GET /x?a=1&token=[hidden]&b=2 200"),
        ("GET /x.ics%3Ftoken%3Ds3cr3t 404", "GET /x.ics%3Ftoken%3D[hidden] 404"),
        ("tokens=5 max_tokens=9 token=abc", "tokens=5 max_tokens=9 token=abc"),
        ("GET /x?max_tokens=9&q=token 200", "GET /x?max_tokens=9&q=token 200"),
    ],
)
def test_only_secret_url_parameters_are_hidden(text: str, shown: str) -> None:
    assert hide_url_secrets(text) == shown


@pytest.mark.parametrize("unit", ["?", "&", "?a", "?token", "%3F", "a", "?token=x"])
def test_a_long_log_is_filtered_quickly(unit: str) -> None:
    start = time.monotonic()
    hide_url_secrets(unit * (1_000_000 // len(unit)))
    assert time.monotonic() - start < 10
