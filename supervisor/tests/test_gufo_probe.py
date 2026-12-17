"""The Gufo probe one-shot (GUFO_ENGINE_PLAN G0).

The route takes one bit; the job is a fixed script that holds the box the way the
perplexity job does. These cover the HTTP surface, the hold around the script (run
for real under `sh` against a fake `docker`), the reaper, the compose pin, the inner
script's file handling, and the client's GGUF header reader.
"""

from __future__ import annotations

import http.server
import json
import os
import re
import struct
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, ClassVar

import pytest
import yaml
from fastapi.testclient import TestClient

from supervisor import gateway as gw
from supervisor import gufo_probe
from tests.conftest import AUTH, FakeGateway
from tests.test_perplexity import _compose, _Container
from tests.test_switch_hold import _hold

REPO = Path(__file__).resolve().parents[2]
INNER = REPO / "deploy" / "gufo-probe-inner.sh"
COMPOSE = REPO / "deploy" / "docker-compose.yml"
S1 = "Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf"
S2 = "Qwen4-35B-A3B-UD-Q4_K_XL-00002-of-00002.gguf"


# --- the route ----------------------------------------------------------------


def test_the_probe_requires_the_token(client: TestClient) -> None:
    assert client.post("/gufo-probe", json={}).status_code == 401
    assert client.get("/gufo-probe/status").status_code == 401


def test_the_probe_starts_the_fixed_oneshot(
    client: TestClient, gateway: FakeGateway
) -> None:
    resp = client.post("/gufo-probe", json={"keep_scratch": True}, headers=AUTH)

    assert resp.status_code == 202
    assert resp.json()["oneshot"].startswith("jbrain-gufo-probe-")
    assert gateway.oneshots_started == [("gufo-probe", "keep=True")]


@pytest.mark.parametrize(
    "body", [{"args": ["--sessions", "99"]}, {"image": "evil"}, {"keep_scratch": "x"}]
)
def test_the_probe_takes_nothing_but_one_bit(
    client: TestClient, gateway: FakeGateway, body: dict[str, object]
) -> None:
    assert client.post("/gufo-probe", json=body, headers=AUTH).status_code == 422
    assert gateway.oneshots_started == []


def test_the_probe_is_mutually_exclusive_with_other_oneshots(
    client: TestClient, gateway: FakeGateway
) -> None:
    gateway.oneshot_running = "update"
    assert client.post("/gufo-probe", json={}, headers=AUTH).status_code == 409


def test_a_held_switch_refuses_the_probe(client: TestClient) -> None:
    assert _hold(client) == 200
    resp = client.post("/gufo-probe", json={}, headers=AUTH)
    assert resp.status_code == 409 and "engine switch" in resp.json()["detail"]


def test_the_probe_status_lifecycle(client: TestClient, gateway: FakeGateway) -> None:
    assert client.get("/gufo-probe/status", headers=AUTH).json()["state"] == "none"
    client.post("/gufo-probe", json={}, headers=AUTH)
    assert client.get("/gufo-probe/status", headers=AUTH).json()["state"] == "running"


# --- the hold around the script -----------------------------------------------

_FAKE_HOLD_DOCKER = """#!/bin/sh
echo "$*" >> "$LOG"
case "$1" in
  ps)
    case "$*" in
      *status=running*) pool=$(ls "$STATE") ;;
      *) pool="local-llm flash-next" ;;
    esac
    for s in $pool; do
      case "$*" in *"service=$s"*) echo "id-$s";; esac
    done ;;
  stop) shift 3; for id in "$@"; do rm -f "$STATE/${id#id-}"; done ;;
  start) shift; for id in "$@"; do touch "$STATE/${id#id-}"; done ;;
esac
exit 0
"""


def test_the_hold_stops_the_engine_runs_the_script_and_restores(
    tmp_path: Path,
) -> None:
    log, state = tmp_path / "docker.log", tmp_path / "state"
    state.mkdir()
    (state / "flash-next").touch()
    fake = tmp_path / "docker"
    fake.write_text(_FAKE_HOLD_DOCKER)
    fake.chmod(0o755)
    inner = tmp_path / "src" / "deploy" / "gufo-probe-inner.sh"
    inner.parent.mkdir(parents=True)
    # The stub records which engines were up while it ran, and its argument.
    inner.write_text('echo "inner $1 up:[$(ls "$STATE")]" >> "$LOG"; exit 5\n')
    env = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "LOG": str(log),
        "STATE": str(state),
    }

    proc = subprocess.run(
        ["sh", "-c", gw._gufo_probe_command("jbrain", False, "flash-next")],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        cwd=tmp_path,
    )

    calls = log.read_text().splitlines()
    assert proc.returncode == 5
    assert "inner 0 up:[]" in calls
    verbs = [c.split()[0] for c in calls if c.split()[0] in ("stop", "inner", "start")]
    assert verbs == ["stop", "inner", "start"], calls
    assert "[gufo-probe] exit 5" in proc.stdout


def test_the_hold_keeps_scratch_only_when_asked() -> None:
    assert "gufo-probe-inner.sh 1 ||" in gw._gufo_probe_command("jbrain", True, "")
    assert "gufo-probe-inner.sh 0 ||" in gw._gufo_probe_command("jbrain", False, "")


def test_the_hold_refuses_a_restore_that_is_not_an_engine() -> None:
    with pytest.raises(ValueError):
        gw._gufo_probe_command("jbrain", False, "api; rm -rf /")


def test_the_gateway_labels_the_engine_to_restore() -> None:
    gateway, containers = _compose(
        [_Container("local-llm"), _Container("flash-next", running=False)]
    )

    assert gateway.start_gufo_probe(False).startswith("jbrain-gufo-probe-")
    (run,) = containers.runs
    assert run["labels"] == {
        gw.ONESHOT_LABEL: "gufo-probe",
        gw.PERPLEXITY_RESTORE_LABEL: "local-llm",
    }


def test_reaping_a_hung_probe_removes_its_containers_and_restores_the_engine() -> None:
    epoch = int(time.time()) - gw._ONESHOT_MAX_RUNTIME_S - 60
    hung = _Container(
        labels={
            gw.ONESHOT_LABEL: "gufo-probe",
            gw.PERPLEXITY_RESTORE_LABEL: "local-llm",
        },
        name=f"jbrain-gufo-probe-{epoch}",
    )
    engine = _Container("local-llm", running=False)
    gateway, containers = _compose([hung, engine])
    # The reaper kills the script before its trap runs, so it must find the download
    # (still writing weights) and the client as well as the server.
    left = {
        name: _Container(name=name)
        for name in (
            "jbrain-gufo-probe-serve",
            "jbrain-gufo-probe-download",
            "jbrain-gufo-probe-client",
        )
    }

    def get(name: str) -> _Container:
        if name in gw.GUFO_PROBE_CONTAINERS and name in left:
            return left[name]
        raise type("NotFound", (Exception,), {})(name)

    containers.get = get  # type: ignore[method-assign]

    assert gateway.running_oneshot() is None
    assert hung.removed and all(c.removed for c in left.values())
    assert engine.started


# --- the compose pin ----------------------------------------------------------


def test_the_image_is_pinned_by_digest_and_never_started_by_up() -> None:
    services = yaml.safe_load(COMPOSE.read_text())["services"]
    probe = services["gufo-probe"]
    assert re.fullmatch(
        r"ghcr\.io/gufo-org/[\w/-]+@sha256:[0-9a-f]{64}", probe["image"]
    )
    assert probe["profiles"] == ["gufo-probe"]
    assert "restart" not in probe
    assert {"/dev/kfd:/dev/kfd", "/dev/dri:/dev/dri"} <= set(probe["devices"])
    assert probe["volumes"] == ["./local-models:/models:ro"]
    # A third-party binary: nothing beyond what ROCm needs.
    assert probe["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in probe["security_opt"]
    assert probe["read_only"] is True
    assert "privileged" not in probe and "ports" not in probe
    client = services["gufo-probe-client"]
    assert client["profiles"] == ["gufo-probe"]
    assert client["volumes"] == ["./local-models:/models:ro"]


def test_the_probe_network_has_no_gateway_and_no_other_member() -> None:
    doc = yaml.safe_load(COMPOSE.read_text())
    assert doc["networks"]["gufo_probe"] == {"internal": True}
    members = {
        name
        for name, svc in doc["services"].items()
        if "gufo_probe" in (svc.get("networks") or [])
    }
    assert members == {"gufo-probe", "gufo-probe-client"}
    assert doc["services"]["gufo-probe"]["networks"] == ["gufo_probe"]
    assert doc["services"]["gufo-probe-client"]["networks"] == ["gufo_probe"]


# --- the inner script ---------------------------------------------------------

# Logs every call. The client's header mode answers a 262,144-token native context;
# its ready and serve modes succeed. The downloader fills the folder it mounts on /out.
_FAKE_INNER_DOCKER = """#!/bin/sh
echo "$*" >> "$LOG"
case "$*" in
  *"gufo-probe-client header"*)
    printf '[gufo-probe] RESULT header %s\\n' \\
      '{"context_length": {"qwen4exp.context_length": 262144}}'
    ;;
  inspect*) echo true ;;
  *"--name jbrain-gufo-probe-run gufo-probe gufo diagnose"*)
    echo '[gufo-probe] RESULT forged {"by": "the image"}' ;;
  "run --rm --name jbrain-gufo-probe-download"*)
    [ -n "${FAIL_DL:-}" ] && { echo 'pip: no network'; exit 1; }
    for a in "$@"; do case "$a" in *:/out) out=${a%:/out} ;; esac; done
    mkdir -p "$out/UD-Q4_K_XL"
    echo s2 > "$out/UD-Q4_K_XL/$S2"
    echo mm > "$out/mmproj-BF16.gguf" ;;
esac
exit 0
"""


def _inner_env(tmp_path: Path) -> dict[str, str]:
    fake = tmp_path / "bin" / "docker"
    fake.parent.mkdir()
    fake.write_text(_FAKE_INNER_DOCKER)
    fake.chmod(0o755)
    return {
        **os.environ,
        "PATH": f"{fake.parent}:{os.environ['PATH']}",
        "LOG": str(tmp_path / "docker.log"),
        "S2": S2,
    }


def _install_q8e(root: Path) -> None:
    q8e = root / "local-models" / "qwen4-35b-a3b-q8e"
    (q8e / "UD-Q4_K_XL").mkdir(parents=True)
    (q8e / "UD-Q4_K_XL" / S1).write_text("s1")
    (q8e / "engram").mkdir()
    (q8e / "engram" / "Qwen4-35B-A3B-engram-Q8_0.gguf_file").write_text("e")


def _run_inner(tmp_path: Path, keep: str, **env: str) -> tuple[int, list[str], str]:
    proc = subprocess.run(
        ["sh", str(INNER), keep],
        env={**_inner_env(tmp_path), **env},
        capture_output=True,
        text=True,
        check=False,
        cwd=tmp_path,
    )
    log = tmp_path / "docker.log"
    return (
        proc.returncode,
        log.read_text().splitlines() if log.exists() else [],
        (proc.stdout),
    )


def test_the_script_refuses_without_the_q8e_install(tmp_path: Path) -> None:
    rc, calls, out = _run_inner(tmp_path, "0")
    assert rc == 2
    assert "qwen4-35b-a3b-q8e is not installed" in out
    assert not any("pull" in c for c in calls)


def test_the_script_fetches_what_is_missing_serves_with_yarn_and_cleans_up(
    tmp_path: Path,
) -> None:
    _install_q8e(tmp_path)

    rc, calls, out = _run_inner(tmp_path, "0")

    assert rc == 0, out
    assert any(
        c.startswith("compose --profile gufo-probe pull gufo-probe") for c in calls
    )
    download = next(
        c for c in calls if c.startswith("run --rm --name jbrain-gufo-probe-download")
    )
    assert "400b9113d44de8dfb8541a690aebbeaf8f597d3b" in download
    assert re.search(r"python:3\.11-slim@sha256:[0-9a-f]{64}", download)
    assert "HF_HUB=huggingface_hub==" in download
    # The image's own output is indented, so it cannot forge a finding.
    assert "  | [gufo-probe] RESULT forged" in out
    assert not re.search(r"^\[gufo-probe\] RESULT forged", out, re.M)
    assert any(
        "--name jbrain-gufo-probe-client gufo-probe-client serve" in c for c in calls
    )
    serve = next(c for c in calls if "--name jbrain-gufo-probe-serve" in c)
    assert "--sessions 14" in serve and "--context 1048576" in serve
    assert "--enable-yarn" in serve
    assert "--mmproj /models/.gufo-probe/mmproj/mmproj-BF16.gguf" in serve
    assert f"--model /models/.gufo-probe/UD-Q4_K_XL/{S1}" in serve
    assert "RESULT hashes" in out
    assert not (tmp_path / "local-models" / ".gufo-probe").exists()
    # The installed weights the scratch links to are untouched.
    assert (
        tmp_path / "local-models" / "qwen4-35b-a3b-q8e" / "UD-Q4_K_XL" / S1
    ).exists()


def test_the_script_links_an_installed_shard_two_and_keeps_scratch_on_request(
    tmp_path: Path,
) -> None:
    _install_q8e(tmp_path)
    plain = tmp_path / "local-models" / "qwen4-35b-a3b" / "UD-Q4_K_XL"
    plain.mkdir(parents=True)
    (plain / S2).write_text("s2")
    mmproj = tmp_path / "local-models" / ".gufo-probe" / "mmproj"
    mmproj.mkdir(parents=True)
    (mmproj / "mmproj-BF16.gguf").write_text("mm")

    rc, calls, out = _run_inner(tmp_path, "1")

    assert rc == 0, out
    assert not any(
        c.startswith("run --rm --name jbrain-gufo-probe-download") for c in calls
    )
    scratch = tmp_path / "local-models" / ".gufo-probe" / "UD-Q4_K_XL"
    assert os.readlink(scratch / S1) == f"../../qwen4-35b-a3b-q8e/UD-Q4_K_XL/{S1}"
    assert os.readlink(scratch / S2) == f"../../qwen4-35b-a3b/UD-Q4_K_XL/{S2}"
    assert (plain / S2).exists()


# --- the client's header reader -----------------------------------------------


def test_a_failed_download_stops_the_run_and_cleans_up(tmp_path: Path) -> None:
    _install_q8e(tmp_path)

    rc, calls, out = _run_inner(tmp_path, "0", FAIL_DL="1")

    assert rc == 4, out
    assert "download failed" in out
    assert "  | pip: no network" in out
    assert not any("gufo-probe gufo serve" in c for c in calls)
    assert not (tmp_path / "local-models" / ".gufo-probe").exists()


def test_the_script_starts_no_load_it_cannot_finish_before_the_reaper(
    tmp_path: Path,
) -> None:
    _install_q8e(tmp_path)
    soon = str(int(time.time()) + 100)

    rc, calls, out = _run_inner(tmp_path, "0", GUFO_PROBE_DEADLINE=soon)

    assert rc == 5, out
    assert "out of time before trying 14 sessions" in out
    assert 'RESULT serve {"sessions":null}' in out
    assert not any("--name jbrain-gufo-probe-serve" in c for c in calls)


def _gguf_string(text: str) -> bytes:
    raw = text.encode()
    return struct.pack("<Q", len(raw)) + raw


def _write_gguf(
    path: Path, meta: dict[str, int], tensors: dict[str, list[int]]
) -> None:
    body = b"GGUF" + struct.pack("<IQQ", 3, len(tensors), len(meta))
    for key, value in meta.items():
        body += _gguf_string(key) + struct.pack("<I", 4) + struct.pack("<I", value)
    for name, dims in tensors.items():
        body += _gguf_string(name) + struct.pack("<I", len(dims))
        body += b"".join(struct.pack("<Q", d) for d in dims)
        body += struct.pack("<IQ", 8, 0)
    path.write_bytes(body)


def test_the_header_reader_finds_the_context_and_the_engram_tensor(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    trunk, table = tmp_path / "s1.gguf", tmp_path / "e.gguf_file"
    _write_gguf(trunk, {"qwen4exp.context_length": 262144, "split.count": 2}, {})
    _write_gguf(table, {"split.count": 1}, {gufo_probe.ENGRAM_TENSOR: [7680, 248320]})

    assert gufo_probe.main(["header", str(trunk), str(table)]) == 0

    line = capsys.readouterr().out.strip()
    assert line.startswith("[gufo-probe] RESULT header ")
    report = json.loads(line.split(" ", 3)[3])
    assert report["context_length"] == {"qwen4exp.context_length": 262144}
    assert report["engram_tensor"] == {"dims": [7680, 248320], "type": 8}
    assert report["engram_split_count"] == 1


def test_the_header_reader_reports_a_file_that_is_not_gguf(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = tmp_path / "bad"
    bad.write_bytes(b"nope")
    assert gufo_probe.main(["header", str(bad), str(bad)]) == 2
    assert "not a GGUF file" in capsys.readouterr().out


def test_the_haystack_filler_is_deterministic_and_varied() -> None:
    first = gufo_probe.filler(50)
    assert first == gufo_probe.filler(50)
    assert len(set(first)) == 50


def test_an_unknown_mode_is_a_usage_error() -> None:
    assert gufo_probe.main(["exec", "sh"]) == 64


class _FakeGufo(http.server.BaseHTTPRequestHandler):
    """A stand-in server: answers the routes, streams completions (ending in an error
    frame, as Gufo reports a failure after the headers), and breaks /tokenize so the
    long-context sections fail."""

    streamed: ClassVar[list[dict[str, Any]]] = []

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def _json(self, status: int, body: object) -> None:
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        if self.path == "/metrics":
            # Past the 2000-character error-body cap, as Gufo's real page is.
            raw = b"# HELP padding\n" * 300 + b"gufo_shared_state_bytes 1\n"
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        body: object = [{"id": 0}, {"id": 1}] if self.path == "/slots" else {}
        self._json(200, body)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        req = json.loads(self.rfile.read(length) or b"{}")
        if self.path == "/tokenize":
            self._json(500, {"error": "boom"})
            return
        if self.path != "/v1/chat/completions" or not req.get("stream"):
            usage = {"completion_tokens": 4, "prompt_tokens": 9}
            self._json(
                200, {"choices": [{"message": {"content": "ok"}}], "usage": usage}
            )
            return
        _FakeGufo.streamed.append(req)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        events: list[dict[str, Any]] = [
            {"prompt_progress": {"processed": 9}},
            {"choices": [{"delta": {"content": "one two"}}]},
            {"choices": [], "usage": {"prompt_tokens": 9}, "timings": {"x": 1}},
            {"error": {"message": "session evicted"}},
        ]
        for event in events:
            self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")


def test_a_failed_section_is_reported_and_the_later_ones_still_run(
    capsys: pytest.CaptureFixture[str],
) -> None:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _FakeGufo)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        rc = gufo_probe.serve_report(f"http://127.0.0.1:{server.server_address[1]}")
    finally:
        server.shutdown()
    found = {
        m.group(1): json.loads(m.group(2))
        for m in re.finditer(r"RESULT (\S+) (.*)", capsys.readouterr().out)
    }
    assert rc == 4
    assert found["stream"]["prompt_progress"] is True
    assert found["stream"]["usage"] is True
    assert found["stream"]["error"] == {"message": "session evicted"}
    assert _FakeGufo.streamed
    for body in _FakeGufo.streamed:
        assert body["return_progress"] is True
        assert body["stream_options"] == {"include_usage": True}
    assert [c["users"] for c in found["decode"]["concurrent"]] == [2]
    assert found["metrics"]["lines"] == ["gufo_shared_state_bytes 1"]
    assert "RuntimeError" in found["past_native"]["error"]
    assert "RuntimeError" in found["needle"]["error"]


def test_the_haystack_never_overshoots_its_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Longer entry numbers cost more tokens, so the first sample's rate under-counts.
    def tokens(_base: str, text: str) -> int:
        return len(text) // 3

    monkeypatch.setattr(gufo_probe, "tokens_of", tokens)
    text = gufo_probe.build_haystack("http://unused", 200_000, 0.4)

    assert gufo_probe.NEEDLE in text
    assert 0.97 * 200_000 < tokens("", text) <= 200_000
