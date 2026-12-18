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
    assert "gufo-probe-inner.sh 1 g0 ||" in gw._gufo_probe_command("jbrain", True, "")
    assert "gufo-probe-inner.sh 0 g0 ||" in gw._gufo_probe_command("jbrain", False, "")


def test_the_hold_runs_only_a_known_stage() -> None:
    assert "gufo-probe-inner.sh 0 g1 ||" in gw._gufo_probe_command(
        "jbrain", False, "", "g1"
    )
    assert "gufo-probe-inner.sh 0 p4 ||" in gw._gufo_probe_command(
        "jbrain", False, "", "p4"
    )
    with pytest.raises(ValueError):
        gw._gufo_probe_command("jbrain", False, "", "g1; rm -rf /")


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
    assert members == {
        "gufo-probe",
        "gufo-probe-client",
        "gufo-probe-patched",
        "gufo-probe-llama",
    }
    for name in members:
        assert doc["services"][name]["networks"] == ["gufo_probe"]
    # The GPU tests need no peer at all.
    assert doc["services"]["gufo-gputests"]["network_mode"] == "none"


def test_the_g1_services_are_locked_down_like_the_stock_one() -> None:
    services = yaml.safe_load(COMPOSE.read_text())["services"]
    for name in ("gufo-probe-patched", "gufo-gputests", "gufo-probe-llama"):
        svc = services[name]
        assert svc["profiles"] == ["gufo-probe"]
        assert "restart" not in svc
        assert svc["cap_drop"] == ["ALL"]
        assert "no-new-privileges:true" in svc["security_opt"]
        assert svc["read_only"] is True
        assert "privileged" not in svc and "ports" not in svc
    patched = services["gufo-probe-patched"]
    assert patched["image"] == services["gufo"]["image"]
    assert "./local-models:/models:ro" in patched["volumes"]
    assert services["gufo-gputests"]["build"]["target"] == "gputests"
    assert "volumes" not in services["gufo-gputests"]
    # llama.cpp gets the weights read-only and nothing else: no slot files, no build.
    llama = services["gufo-probe-llama"]
    assert llama["image"] == services["flash-next"]["image"]
    assert llama["volumes"] == ["./local-models:/models:ro"]
    assert llama["pull_policy"] == "never" and "build" not in llama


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
  "build -f"*)
    [ -n "${FAIL_ALL:-}" ] && { echo 'nix: another extension failed'; exit 1; } ;;
  *"build gufo"*|*"build gufo-gputests"*)
    [ -n "${FAIL_BUILD:-}" ] && { echo 'nix: build failed'; exit 1; } ;;
  *"/opt/gufo-rocr.txt"*) echo /nix/store/abc-rocr ;;
  *"/opt/gufo-source.txt"*) echo "deadbeef patches" ;;
  exec*) echo "7f00 r-xp 0 0 1 /nix/store/abc-rocr/lib/libhsa-runtime64.so.1.18" ;;
  logs*)
    # Each load faster than the last, as a cached weight digest makes the second.
    n=$(cat "$LOG.ms" 2>/dev/null || echo 10000)
    echo $((n - 900)) > "$LOG.ms"
    echo "event=load_completed kind=text elapsed_ms=$n model=probe" ;;
  *"/c:ro"*)
    # With NEW_DIGESTS the second start rewrote its digests: a new inode each read.
    if [ -n "${NEW_DIGESTS:-}" ]; then echo $$; else echo "  3"; fi ;;
  *"gufo-gputests"*) echo "[qwen4exp.attention_ops] passed in 2.0 s" ;;
  *"gufo-probe-client greedy"*)
    tag=$(echo "$*" | sed 's/.*greedy [^ ]* \\([^ ]*\\).*/\\1/')
    printf '[gufo-probe] RESULT greedy_%s {"code": {"status": 200}}\n' "$tag" ;;
  *"gufo-probe-client compare"*)
    name=$(echo "$*" | awk '{print $NF}')
    printf '[gufo-probe] RESULT %s {"identical": 4, "of": 4}\n' "$name" ;;
  *"gufo bench"*)
    echo '| Qwen4 | 33.75 GiB | ROCm (HIP) | pp2048 @ d32768 | 3140.21 ± 26.76 |'
    echo '| Qwen4 | 33.75 GiB | ROCm (HIP) | tg128 @ d32768 | 58.68 ± 1.00 |' ;;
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


def _run_inner(
    tmp_path: Path, keep: str, *args: str, **env: str
) -> tuple[int, list[str], str]:
    proc = subprocess.run(
        ["sh", str(INNER), keep, *args],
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


def _install_plain(root: Path) -> None:
    plain = root / "local-models" / "qwen4-35b-a3b" / "UD-Q4_K_XL"
    plain.mkdir(parents=True)
    (plain / S1).write_text("p1")
    (plain / S2).write_text("p2")


def test_stage_g1_builds_our_image_and_runs_every_check(tmp_path: Path) -> None:
    _install_q8e(tmp_path)
    _install_plain(tmp_path)

    rc, calls, out = _run_inner(tmp_path, "0", "g1")

    assert rc == 0, out
    # Our image and its GPU tests are built from this checkout, then the tests run.
    assert any(c.startswith("compose --profile gufo build gufo") for c in calls)
    assert any("build gufo-gputests" in c for c in calls)
    assert any("--name jbrain-gufo-probe-gputests gufo-gputests" in c for c in calls)
    assert 'RESULT build {"engine_rc":0' in out
    assert '"patched":true' in out
    serves = [c for c in calls if "--name jbrain-gufo-probe-serve" in c]
    stock = [c for c in serves if " gufo-probe gufo serve" in c]
    patched = [c for c in serves if " gufo-probe-patched gufo serve" in c]
    assert stock and patched
    # The restart pair turns the disk cache on, the only path where Gufo hashes weights;
    # the token checks never do.
    disk = [c for c in patched if "--cache-disk /tmp/gufo-disk" in c]
    assert len(disk) == 2
    assert all("--mmproj" in c for c in patched if c not in disk)
    # P1-P3 against stock: F16, shard 2's own table read through --ngram-table.
    assert any(
        "--kv-type f16" in c
        and f"--ngram-table /models/.gufo-probe/UD-Q4_K_XL/{S2}" in c
        for c in patched
    )
    # The full load: 14 sessions at 1M over a 2M pool, q8_0, Q8 engram, projector.
    full = [c for c in patched if "--sessions 14" in c and "--kv-type q8_0" in c]
    assert full and "--shared-state-tokens 2097152" in full[0]
    assert "--ngram-table /models/qwen4-35b-a3b-q8e/engram/" in full[0]
    assert "--mmproj /models/.gufo-probe/mmproj/mmproj-BF16.gguf" in full[0]
    assert any(
        "full http://jbrain-gufo-probe-serve:8080 q8_0 131072,524288,1048576" in c
        for c in calls
    )
    # llama.cpp's own q8_0 agreement, from its locked-down probe service.
    llama = [c for c in calls if "--name jbrain-gufo-probe-llama" in c]
    assert any("gufo-probe-llama" in c and "-ctk q8_0 -ctv q8_0" in c for c in llama)
    assert not any(c.startswith("network connect") for c in calls)
    assert any("gufo-probe-client verdict /models/.gufo-probe" in c for c in calls)
    for name in ("equal_stock_patched", "agree_gufo_q8", "agree_llama_q8"):
        assert f"RESULT {name} " in out
    assert 'RESULT bench_q8_0 {"pp_32k":3140.21,"tg_32k":58.68}' in out
    assert (
        'RESULT restart {"first_load_ms":10000,"second_load_ms":9100,"digests":1,'
        '"reused":true}' in out
    )
    assert any("poolimage" in c for c in calls)
    assert any(
        c.startswith(
            "build -f src/deploy/Dockerfile.gufo --build-arg GUFO_EXTENSIONS=*"
        )
        for c in calls
    )
    assert 'RESULT g1 {"rc":0}' in out
    assert any(c.startswith("volume rm jbrain_gufo_probe_cache") for c in calls)
    assert not (tmp_path / "local-models" / ".gufo-probe").exists()


def test_stage_g1_stops_when_our_image_does_not_build(tmp_path: Path) -> None:
    _install_q8e(tmp_path)

    rc, calls, out = _run_inner(tmp_path, "0", "g1", FAIL_BUILD="1")

    assert rc == 6, out
    assert "  | nix: build failed" in out
    assert 'RESULT g1 {"rc":6}' in out
    assert not any("gufo serve" in c for c in calls)


def test_the_script_refuses_an_unknown_stage(tmp_path: Path) -> None:
    rc, calls, _ = _run_inner(tmp_path, "0", "g9")
    assert rc == 64
    assert calls == []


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


# --- the client's G1 modes ----------------------------------------------------------


def _fake_server() -> tuple[http.server.ThreadingHTTPServer, str]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _FakeGufo)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def test_the_quadrant_image_is_a_valid_png() -> None:
    import zlib

    png = gufo_probe.quadrant_png(8)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    width, height = struct.unpack(">II", png[16:24])
    assert (width, height) == (8, 8)
    idat = png.index(b"IDAT")
    (length,) = struct.unpack(">I", png[idat - 4 : idat])
    rows = zlib.decompress(png[idat + 4 : idat + 4 + length])
    # Top-left red, bottom-right yellow, each row led by its filter byte.
    assert rows[1:4] == bytes((220, 30, 30))
    assert rows[-3:] == bytes((230, 200, 30))


def test_greedy_asks_both_builds_the_same_prompts_in_the_same_order() -> None:
    server, base = _fake_server()
    try:
        got = gufo_probe.greedy_report(base, image=True)
    finally:
        server.shutdown()
    assert list(got) == ["long", "code", "restore", "image"]
    assert all(r["status"] == 200 and r["text"] == "ok" for r in got.values())


def _greedy_log(path: Path, tag: str, answers: dict[str, list[int]]) -> str:
    value = {
        name: {"status": 200, "text": " ".join(map(str, toks)), "tokens": toks}
        for name, toks in answers.items()
    }
    path.write_text(f"noise\n[gufo-probe] RESULT greedy_{tag} {json.dumps(value)}\n")
    return str(path)


def test_compare_scores_tokens_shared_before_the_first_difference(
    tmp_path: Path,
) -> None:
    a = _greedy_log(tmp_path / "a.log", "a", {"code": [1, 2, 3, 4], "long": [5, 6]})
    b = _greedy_log(tmp_path / "b.log", "b", {"code": [1, 2, 9, 4], "long": [5, 6]})

    got = gufo_probe.compare_report(a, b)

    assert got["prompts"]["code"] == {
        "identical": False,
        "shared_tokens": 2,
        "of": 4,
        "share": 0.5,
    }
    assert got["prompts"]["long"]["identical"] is True
    assert (got["identical"], got["of"], got["mean_share"]) == (1, 2, 0.75)
    assert gufo_probe.main(["compare", a, b, "agree"]) == 1
    assert gufo_probe.main(["compare", a, a, "same"]) == 0


def test_compare_reports_a_missing_run(tmp_path: Path) -> None:
    a = _greedy_log(tmp_path / "a.log", "a", {"code": [1]})
    (tmp_path / "empty.log").write_text("the server never came up\n")
    got = gufo_probe.compare_report(a, str(tmp_path / "empty.log"))
    assert "error" in got
    assert gufo_probe.main(["compare", a, str(tmp_path / "gone.log"), "x"]) == 1


def test_the_full_load_reports_its_pool_and_survives_a_failed_needle(
    capsys: pytest.CaptureFixture[str],
) -> None:
    server, base = _fake_server()
    try:
        rc = gufo_probe.full_report(base, "q8_0", [131072])
    finally:
        server.shutdown()
    out = capsys.readouterr().out
    assert rc == 4  # the fake breaks /tokenize, so the needle fails
    assert "RESULT full_q8_0 " in out and '"loaded": true' in out
    assert "gufo_shared_state_bytes 1" in out
    assert "RESULT needle_q8_0_128k " in out


def test_ready_falls_back_to_health_for_llama_cpp() -> None:
    class _Llama(_FakeGufo):
        def do_GET(self) -> None:
            self._json(404 if self.path == "/ready" else 200, {})

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Llama)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert (
            gufo_probe.main(["ready", f"http://127.0.0.1:{server.server_address[1]}"])
            == 0
        )
    finally:
        server.shutdown()


def _stub_full(monkeypatch: pytest.MonkeyPatch, found: bool) -> None:
    monkeypatch.setattr(gufo_probe, "wait_ready", lambda base, timeout_s=0: 1.0)
    monkeypatch.setattr(gufo_probe, "_one_decode", lambda base, f: {"status": 200})
    monkeypatch.setattr(gufo_probe, "_metrics", lambda base: {})
    monkeypatch.setattr(gufo_probe, "_long_limit", lambda base: 1 << 21)
    monkeypatch.setattr(
        gufo_probe, "long_report", lambda base, n, at: {"status": 200, "found": found}
    )


def test_a_needle_that_answers_but_is_not_found_fails_the_full_load(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _stub_full(monkeypatch, found=False)
    assert gufo_probe.full_report("http://x", "q8_0", [131072]) == 4
    _stub_full(monkeypatch, found=True)
    assert gufo_probe.full_report("http://x", "q8_0", [131072, 1048576]) == 0
    assert "RESULT needle_q8_0_1024k " in capsys.readouterr().out


@pytest.mark.parametrize(
    ("filled", "image", "rc"),
    [([200, 200, 200], 200, 0), ([200, 200, 200], 503, 4), ([200, 500, 200], 200, 4)],
)
def test_the_pool_image_fails_on_a_refused_image_or_fill(
    monkeypatch: pytest.MonkeyPatch, filled: list[int], image: int, rc: int
) -> None:
    monkeypatch.setattr(
        gufo_probe,
        "pool_image_report",
        lambda base: {"filled": filled, "image_status": image},
    )
    assert gufo_probe.main(["poolimage", "http://x"]) == rc


def test_compare_treats_an_errored_greedy_run_as_missing(tmp_path: Path) -> None:
    a = _greedy_log(tmp_path / "a.log", "a", {"code": [1]})
    b = tmp_path / "b.log"
    b.write_text('[gufo-probe] RESULT greedy_b {"error": "not ready"}\n')
    got = gufo_probe.compare_report(a, str(b))
    assert "error" in got and "b.log" in got["error"]
    assert gufo_probe.main(["compare", a, str(b), "agree_llama_q8"]) == 1


def _bench(folder: Path, f16: tuple[float, float], q8: tuple[float, float]) -> None:
    lines = [
        f'[gufo-probe] RESULT bench_{kv} {{"pp_32k":{pp},"tg_32k":{tg}}}'
        for kv, (pp, tg) in (("f16", f16), ("q8_0", q8))
    ]
    (folder / "bench.log").write_text("\n".join(lines) + "\n")


def test_the_verdict_holds_q8_to_llama_cpp_s_agreement_and_f16_s_speed(
    tmp_path: Path,
) -> None:
    same = {"long": [1, 2, 3, 4], "code": [5, 6]}
    _greedy_log(tmp_path / "greedy-patched-f16.log", "f", {**same, "image": [7]})
    _greedy_log(tmp_path / "greedy-patched-q8.log", "q", {**same, "image": [8]})
    # llama.cpp ran no image prompt, so only long and code are compared.
    _greedy_log(tmp_path / "greedy-llama-f16.log", "lf", same)
    _greedy_log(
        tmp_path / "greedy-llama-q8_0.log", "lq", {"long": [1, 2, 9, 9], "code": [5, 6]}
    )
    _bench(tmp_path, (3140.0, 58.7), (3000.0, 57.0))

    got = gufo_probe.verdict_report(str(tmp_path))

    assert got["agreement"] == {
        "prompts": ["code", "long"],
        "gufo_q8": 1.0,
        "llama_q8": 0.75,
        "ok": True,
    }
    assert got["speed"]["ok"] is True and got["ok"] is True

    _bench(tmp_path, (3140.0, 58.7), (2500.0, 57.0))
    slow = gufo_probe.verdict_report(str(tmp_path))
    assert slow["speed"]["pp_32k"]["ratio"] < 0.9 and slow["ok"] is False

    (tmp_path / "greedy-llama-q8_0.log").unlink()
    assert "error" in gufo_probe.verdict_report(str(tmp_path))["agreement"]
    assert gufo_probe.main(["verdict", str(tmp_path)]) == 1


def test_the_verdict_reports_the_other_q8_types_beside_q8_0(tmp_path: Path) -> None:
    same = {"long": [1, 2, 3, 4], "code": [5, 6]}
    for tag in ("patched-f16", "patched-q8", "llama-f16", "llama-q8_0"):
        _greedy_log(tmp_path / f"greedy-{tag}.log", tag, same)
    _greedy_log(
        tmp_path / "greedy-patched-q8_mix.log",
        "m",
        {"long": [1, 2, 9, 9], "code": [5, 6]},
    )
    _greedy_log(tmp_path / "greedy-patched-q8_mix_fit.log", "x", same)
    # q8_fit answered only one of the prompts q8_0's number covers: not comparable.
    _greedy_log(tmp_path / "greedy-patched-q8_fit.log", "f", {"code": [5, 6]})
    _bench(tmp_path, (3000.0, 60.0), (3000.0, 60.0))
    with (tmp_path / "bench.log").open("a") as f:
        f.write('[gufo-probe] RESULT bench_q8_mix {"pp_32k":2700.0,"tg_32k":57.0}\n')
        f.write(
            '[gufo-probe] RESULT bench_q8_mix_fit {"pp_32k":1500.0,"tg_32k":30.0}\n'
        )

    got = gufo_probe.verdict_report(str(tmp_path))

    assert got["variants"] == {
        "q8_mix": {"share": 0.75, "pp_32k_ratio": 0.9, "tg_32k_ratio": 0.95},
        "q8_mix_fit": {"share": 1.0, "pp_32k_ratio": 0.5, "tg_32k_ratio": 0.5},
    }
    # Unjudged: a slow or drifting variant does not fail q8_0's verdict.
    assert got["ok"] is True


def test_a_q8_types_agreement_does_not_need_llama_cpp(tmp_path: Path) -> None:
    same = {"long": [1, 2, 3, 4], "code": [5, 6]}
    for tag in ("patched-f16", "patched-q8", "patched-q8_fit"):
        _greedy_log(tmp_path / f"greedy-{tag}.log", tag, same)

    got = gufo_probe.verdict_report(str(tmp_path))

    assert "error" in got["agreement"]
    assert got["variants"] == {"q8_fit": {"share": 1.0}}


def test_an_empty_greedy_run_counts_as_missing(tmp_path: Path) -> None:
    a = _greedy_log(tmp_path / "a.log", "a", {"code": [1]})
    empty = tmp_path / "e.log"
    empty.write_text("[gufo-probe] RESULT greedy_e {}\n")
    assert "error" in gufo_probe.compare_report(a, str(empty))


def test_stage_g1_fails_when_the_second_start_rehashes(tmp_path: Path) -> None:
    _install_q8e(tmp_path)
    _install_plain(tmp_path)

    rc, _, out = _run_inner(tmp_path, "0", "g1", NEW_DIGESTS="1")

    assert rc == 1, out
    assert '"reused":false' in out
    assert "FAILED: the second start did not reuse the weight digests" in out
    assert 'RESULT g1 {"rc":1}' in out


def test_stage_g1_fails_when_another_extension_breaks(tmp_path: Path) -> None:
    _install_q8e(tmp_path)
    _install_plain(tmp_path)

    rc, _, out = _run_inner(tmp_path, "0", "g1", FAIL_ALL="1")

    assert rc == 1, out
    assert 'RESULT all_extensions {"rc":1}' in out
    assert "FAILED: the every-extension build" in out


def test_stage_p4_reruns_the_gpu_tests_and_every_q8_type(tmp_path: Path) -> None:
    _install_q8e(tmp_path)
    _install_plain(tmp_path)

    rc, calls, out = _run_inner(tmp_path, "0", "p4")

    assert rc == 0, out
    serves = [c for c in calls if "--name jbrain-gufo-probe-serve" in c]
    assert not any(" gufo-probe gufo serve" in c for c in serves)  # no stock
    assert not any("--sessions 14" in c or "--cache-disk" in c for c in serves)
    # The GPU tests cover every K/V type's kernels, so a rerun of P4 runs them.
    assert any("--name jbrain-gufo-probe-gputests gufo-gputests" in c for c in calls)
    assert not any(c.startswith("build -f") for c in calls)
    assert any("build gufo-gputests" in c for c in calls)
    assert any(c.startswith("compose --profile gufo build gufo") for c in calls)
    assert not any("poolimage" in c for c in calls)
    # The agreement runs over the many short prompts on both engines and both caches.
    greedy = [c for c in calls if "gufo-probe-client greedy" in c]
    assert len(greedy) == 7 and all(c.endswith("--many") for c in greedy)
    for kv in ("q8_0", "q8_fit", "q8_mix", "q8_mix_fit"):
        assert any(f"--kv-type {kv} --speculative mtp" in c for c in serves), kv
        assert any(f"--kv-type {kv} -p 2048" in c for c in calls), kv
    for kv in gufo_probe.Q8_VARIANTS:
        assert f"RESULT agree_gufo_{kv}" in out, kv
    assert any("gufo-probe-client verdict" in c for c in calls)
    assert 'RESULT g1 {"rc":0}' in out


def test_greedy_takes_the_many_prompts_only_when_asked() -> None:
    assert gufo_probe.main(["greedy", "http://x", "t", "--bogus"]) == 64
    assert gufo_probe.main(["greedy", "http://x", "t", "--many", "--many"]) == 64
    assert len(gufo_probe._AGREE_PROMPTS) >= 30
    assert len(set(gufo_probe._AGREE_PROMPTS)) == len(gufo_probe._AGREE_PROMPTS)
