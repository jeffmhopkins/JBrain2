"""The request log never carries a credential from a URL (jbrain/access_log.py)."""

import logging
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

from jbrain.access_log import HideSecretParams, hide_secret_params


def _logged(path: str) -> str:
    args = ("1.2.3.4:5", "GET", path, "1.1", 200)
    record = logging.LogRecord(
        "uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d', args, None
    )
    assert HideSecretParams().filter(record) is True
    return record.getMessage()


@pytest.mark.parametrize(
    ("path", "shown"),
    [
        ("/api/feed/appointments.ics?token=s3cr3t", "/api/feed/appointments.ics?token=[hidden]"),
        ("/x?a=1&access_token=s3cr3t&b=2", "/x?a=1&access_token=[hidden]&b=2"),
        ("/x?Ticket=s3cr3t", "/x?Ticket=[hidden]"),
        ("/x?token=s3cr3t&token=s3cr3t", "/x?token=[hidden]&token=[hidden]"),
        ("/x?q=tokens&limit=5", "/x?q=tokens&limit=5"),
        ("/x?max_tokens=5&token=", "/x?max_tokens=5&token="),
        ("/api/health", "/api/health"),
    ],
)
def test_secret_query_values_are_blanked(path: str, shown: str) -> None:
    assert _logged(path) == f'1.2.3.4:5 - "GET {shown} HTTP/1.1" 200'


@pytest.mark.parametrize("unit", ["?", "&", "?a", "?token", "?token=", "a"])
def test_a_long_url_costs_nothing(unit: str) -> None:
    start = time.monotonic()
    _logged(unit * (64_000 // len(unit)))
    assert time.monotonic() - start < 2


def test_a_record_with_no_positional_args_is_left_alone() -> None:
    record = logging.LogRecord("uvicorn.error", logging.INFO, "", 0, "started", None, None)
    assert HideSecretParams().filter(record) is True
    assert record.getMessage() == "started"


def test_the_filter_is_installed_once() -> None:
    hide_secret_params()
    hide_secret_params()
    for name in ("uvicorn.access", "uvicorn.error"):
        found = [f for f in logging.getLogger(name).filters if isinstance(f, HideSecretParams)]
        assert len(found) == 1


def test_importing_the_app_installs_the_filter() -> None:
    # Its own process: here, the test above has already installed it.
    code = (
        "import logging, jbrain.main\n"
        "print([len(logging.getLogger(n).filters) for n in ('uvicorn.access', 'uvicorn.error')])"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.splitlines()[-1] == "[1, 1]"


def test_a_real_uvicorn_logs_the_request_without_its_token(tmp_path) -> None:
    """uvicorn configures logging, then imports the app: the filter has to survive that order."""
    (tmp_path / "probe_app.py").write_text(
        "from jbrain.access_log import hide_secret_params\n"
        "hide_secret_params()\n"
        "async def app(scope, receive, send):\n"
        "    if scope['type'] != 'http': return\n"
        "    await send({'type': 'http.response.start', 'status': 200, 'headers': []})\n"
        "    await send({'type': 'http.response.body', 'body': b'ok'})\n"
    )
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "probe_app:app", "--port", str(port), "--lifespan=off"],
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        for _ in range(100):
            try:
                opener.open(f"http://127.0.0.1:{port}/feed.ics?token=s3cr3t", timeout=5).read()
                break
            except OSError:
                time.sleep(0.1)
    finally:
        server.terminate()
        out, _ = server.communicate(timeout=20)
    assert "/feed.ics?token=[hidden]" in out
    assert "s3cr3t" not in out
