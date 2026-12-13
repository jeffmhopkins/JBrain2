"""`scripts/debug-connect.sh` must report a refusal as a failure.

This is a safety test, not a tidiness one. The script drives a LIVE box: `llm-set` re-points
which model serves a task, and the very next `complete` LOADS whatever it now resolves to. So
a control call that quietly does nothing leaves the caller acting on a false premise, and on
this hardware the premise is "nothing else is about to be pulled into memory".

MEASURED 2026-08-21: `llm-set agent.turn local:gpt-oss-120b` returns 422 "unknown provider"
— the ids are bare, with no `local:` prefix, and the runbook's own example carried the wrong
form. The script printed the refusal and exited 0, so a guarded `llm-set … || exit` sailed
past it. Twice, a 120B was then loaded on top of an already-resident model, on a box whose
documented failure mode is a reclaim livelock needing a power cycle.
"""

from __future__ import annotations

import json
import pathlib
import subprocess
from base64 import urlsafe_b64encode
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest

_DEV = "6a1f2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
_SCRIPT = pathlib.Path(__file__).resolve().parents[3] / "scripts" / "debug-connect.sh"
_BENCH = _SCRIPT.with_name("browse-bench.sh")

# The smallest valid PNG: a 1x1 image, so the stub returns something a decoder accepts.
_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAA"
    "DUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


# A finished browse job as /api/debug/jobs returns it: a navigation step, the `done`
# decision, and an extraction — one of each phase the benchmark adds up.
_BROWSE_RESULT = {
    "outcome": "answered",
    "verified": True,
    "elapsed_ms": 21_400,
    "steps": [
        {"action": "navigate", "model_ms": 0, "browser_ms": 900},
        {"action": "click", "model_ms": 6_000, "browser_ms": 1_100},
        {"action": "done", "model_ms": 7_000, "browser_ms": 300},
        {"action": "extract", "model_ms": 4_000, "browser_ms": 0},
    ],
}


class _Handler(BaseHTTPRequestHandler):
    """Answers every path with the status encoded in it, so one server covers both cases."""

    # What `browse` submitted, so a test reads the exact request the CLI built.
    browse_bodies: list[dict[str, object]] = []
    # What `panel-notify` sent, likewise.
    notice_bodies: list[dict[str, object]] = []
    # What `rpg-pack` posted, as (path, body), in order.
    rpg_posts: list[tuple[str, dict[str, object]]] = []

    def _send(self, status: int, payload: object) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _respond(self) -> None:
        if self.path.startswith("/api/debug/rpg/"):
            length = int(self.headers.get("Content-Length") or 0)
            sent = json.loads(self.rfile.read(length))
            _Handler.rpg_posts.append((self.path, sent))
            text = str(sent.get("text", ""))
            if "refuse me" in text:
                self._send(422, {"detail": "pack: `rules_pack` is a rules pack's id"})
            elif "book" in sent:
                self._send(201, {"id": sent["book"], "sections": len(sent["sections"])})  # type: ignore[arg-type]
            else:
                pack_id = text.split("id: ", 1)[1].split("\n", 1)[0]
                self._send(201, {"id": pack_id, "premise": text})
            return
        if self.path == "/api/debug/panel":
            self._send(
                200,
                [{"device_id": _DEV, "name": "Jeff", "board": "c6-amoled-216", "last_seen_s": 2}],
            )
            return
        if self.path == f"/api/debug/panel/{_DEV}/notice":
            length = int(self.headers.get("Content-Length") or 0)
            sent = json.loads(self.rfile.read(length))
            _Handler.notice_bodies.append(sent)
            if sent["title"] == "refuse me":
                self._send(409, {"detail": {"reason": "quiet_hours", "until": "06:30"}})
            else:
                self._send(202, {"id": "n-1", "state": "queued"})
            return
        if self.path.startswith(f"/api/debug/panel/{_DEV}/notice/n-1"):
            self._send(200, {"id": "n-1", "state": "answered", "answer": "Yes"})
            return
        status = 422 if "refuse" in self.path else 200
        if (
            "/disk/cleanup" in self.path
            or "/debug/minecraft/" in self.path
            or "/debug/image/probe" in self.path
        ):
            # Echoes the request body, so a test reads exactly what the CLI sent.
            length = int(self.headers.get("Content-Length") or 0)
            payload: dict[str, object] = {"received": json.loads(self.rfile.read(length))}
        elif "/sdr/sweep" in self.path:
            payload = {"job_id": "sweep-1"}
        elif "/debug/browse" in self.path:
            length = int(self.headers.get("Content-Length") or 0)
            _Handler.browse_bodies.append(json.loads(self.rfile.read(length)))
            payload = {"job_id": "browse-1"}
        elif "/jobs/browse-1" in self.path:
            payload = {"job_id": "browse-1", "status": "done", "result": _BROWSE_RESULT}
        elif "/jobs/" in self.path:
            # Done on the first poll, so the test does not sit through a sleep.
            payload = {
                "job_id": "sweep-1",
                "status": "done",
                "result": {
                    "rows": 8,
                    "busy": [],
                    "floor_db": -98.0,
                    # A one-pixel PNG and two CSV lines stand in for the megabytes the
                    # real route returns; what matters is that neither reaches stdout.
                    "png_base64": _PNG_B64,
                    "csv": "2026-09-03, 15:00:00, 144000000, 144005000, 5000, 12, -71.2\n",
                },
            }
        elif status == 422:
            payload = {"detail": "unknown provider: local:x"}
        else:
            payload = {"git_sha": "abc123"}
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        if "expiring" in self.path:
            self.send_header("X-Debug-Token-Warning", "debug token expires in 3h 0m")
            self.send_header("X-Debug-Token-Expires-In", "10800")
        elif "/version" in self.path:
            self.send_header("X-Debug-Token-Expires-In", "86400")
        self.end_headers()
        self.wfile.write(body)

    do_GET = _respond
    do_PUT = _respond
    do_POST = _respond

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 — base signature
        """Silenced: the handler's default writes a line per request to stderr, which would
        bury the assertion output this test exists to read."""
        return


@pytest.fixture
def box() -> object:
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def _token(base: str) -> str:
    """The payload shape the script decodes: base64url(JSON{v, u, k})."""
    raw = json.dumps({"v": 1, "u": base, "k": "test-key"}).encode()
    return urlsafe_b64encode(raw).decode().rstrip("=")


def _run(base: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(_SCRIPT), "--token", _token(base), *args],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


@pytest.mark.skipif(not _SCRIPT.exists(), reason="the console script is not in this checkout")
def test_a_refused_call_exits_non_zero(box: str) -> None:
    # `raw` reaches an arbitrary path, which is how one stub server serves both cases.
    result = _run(box, "raw", "GET", "/api/debug/refuse")
    assert result.returncode != 0, "a 422 exited 0 — a guarded call would sail past it"
    # The detail still reaches the operator: it is the most useful thing on the screen, and
    # the point is to add a failure signal, not to swallow the explanation.
    assert "unknown provider" in result.stdout
    assert "422" in result.stderr


@pytest.mark.skipif(not _SCRIPT.exists(), reason="the console script is not in this checkout")
def test_a_successful_call_still_exits_zero_and_prints_only_the_body(box: str) -> None:
    result = _run(box, "raw", "GET", "/api/debug/version")
    assert result.returncode == 0, result.stderr
    # The status code rides on curl's `-w` and must be stripped back off, or every consumer
    # that parses this output as JSON breaks.
    assert json.loads(result.stdout)["git_sha"] == "abc123"


@pytest.mark.skipif(not _SCRIPT.exists(), reason="the console script is not in this checkout")
def test_a_token_near_expiry_warns_on_stderr_and_leaves_stdout_parseable(box: str) -> None:
    # A token lapsed under an unattended run with nothing said beforehand; the box now
    # warns in a header, and the harness has to put that where a session will see it.
    warned = _run(box, "raw", "GET", "/api/debug/expiring")
    assert warned.returncode == 0, warned.stderr
    assert "WARNING: debug token expires in 3h 0m" in warned.stderr
    assert "under 12h left" in warned.stderr
    assert json.loads(warned.stdout)["git_sha"] == "abc123"
    assert "WARNING" not in _run(box, "raw", "GET", "/api/debug/version").stderr


@pytest.mark.skipif(not _SCRIPT.exists(), reason="the console script is not in this checkout")
def test_an_unreachable_box_exits_non_zero(box: str) -> None:
    # Port 1 is reserved and refuses immediately: the network-level failure has to be as loud
    # as the HTTP-level one, since "the box did not answer" and "the box said no" are equally
    # bad premises to keep working from.
    result = _run("http://127.0.0.1:1", "raw", "GET", "/api/debug/version")
    assert result.returncode != 0


@pytest.mark.skipif(not _SCRIPT.exists(), reason="the console script is not in this checkout")
def test_sweep_submits_and_then_polls_to_the_result(box: str) -> None:
    """The sweep verb is two calls, not one.

    A five-minute sweep cannot be held open through the tunnel, so the route returns a
    job id and the CLI has to poll. A verb that printed the id and stopped would leave
    the operator — who has no terminal — holding a handle with no way to redeem it."""
    result = _run(box, "sweep", "144", "148", "--seconds", "2")

    assert result.returncode == 0, result.stderr
    # What comes back is the RESULT, not the submission receipt.
    assert json.loads(result.stdout)["status"] == "done"
    assert json.loads(result.stdout)["result"]["rows"] == 8


@pytest.mark.skipif(not _SCRIPT.exists(), reason="the console script is not in this checkout")
def test_sweep_writes_the_waterfall_and_the_raw_numbers_to_files(
    box: str, tmp_path: pathlib.Path
) -> None:
    """The two big blobs go to disk; the reading goes to the screen.

    A base64 PNG of a five-minute sweep is megabytes, and printed inline it buries the
    eight lines that are the actual result. The CSV has to be RETRIEVABLE, though —
    calibrating the detector against the detector's own summary is circular, and the
    first pass of thresholds was set by eyeballing brightness off the PNG."""
    result = _run(box, "sweep", "144", "148", "--seconds", "2", "--csv", "--out", str(tmp_path))

    assert result.returncode == 0, result.stderr
    doc = json.loads(result.stdout)["result"]
    # Named, not embedded.
    assert "png_base64" not in doc
    assert "csv" not in doc
    png, csv = pathlib.Path(doc["png_file"]), pathlib.Path(doc["csv_file"])
    assert png.read_bytes().startswith(b"\x89PNG")
    assert "144000000" in csv.read_text()
    # And the rest of the reading survived the split.
    assert doc["rows"] == 8


@pytest.mark.skipif(not _SCRIPT.exists(), reason="the console script is not in this checkout")
def test_sweep_can_hand_back_the_job_id_without_waiting(box: str) -> None:
    result = _run(box, "sweep", "144", "148", "--no-wait")

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "sweep-1"


@pytest.mark.skipif(not _SCRIPT.exists(), reason="the console script is not in this checkout")
def test_disk_clean_is_a_dry_run_of_every_action_unless_told_otherwise(box: str) -> None:
    result = _run(box, "disk-clean")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["received"] == {
        "actions": ["build_cache", "unused_images", "orphan_volumes"],
        "dry_run": True,
    }


@pytest.mark.skipif(not _SCRIPT.exists(), reason="the console script is not in this checkout")
def test_disk_clean_apply_sends_only_the_named_actions(box: str) -> None:
    result = _run(box, "disk-clean", "--apply", "orphan_volumes")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["received"] == {
        "actions": ["orphan_volumes"],
        "dry_run": False,
    }


@pytest.mark.skipif(not _SCRIPT.exists(), reason="the console script is not in this checkout")
def test_disk_clean_refuses_an_unknown_action_before_calling(box: str) -> None:
    result = _run(box, "disk-clean", "--apply", "jbrain_db_data")
    assert result.returncode == 2
    assert result.stdout == ""
    assert "unknown action" in result.stderr


@pytest.mark.skipif(not _SCRIPT.exists(), reason="the console script is not in this checkout")
def test_image_probe_starts_small_and_sends_only_what_was_asked(box: str) -> None:
    # The progressive test starts small, so a bare probe must never default to large.
    result = _run(box, "image-probe", "a red flower")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["received"] == {
        "prompt": "a red flower",
        "resolution": "tiny",
    }
    result = _run(
        box, "image-probe", "--resolution", "large", "--aspect", "wide", "--seed", "7", "x"
    )
    assert json.loads(result.stdout)["received"] == {
        "prompt": "x",
        "resolution": "large",
        "aspect": "wide",
        "seed": 7,
    }


@pytest.mark.skipif(not _SCRIPT.exists(), reason="the console script is not in this checkout")
def test_image_service_refuses_anything_but_start_or_stop_before_calling(box: str) -> None:
    result = _run(box, "image-service", "restart")
    assert result.returncode == 2
    assert result.stdout == ""


@pytest.mark.skipif(not _SCRIPT.exists(), reason="the console script is not in this checkout")
def test_image_provision_starts_or_reads_and_refuses_anything_else(box: str) -> None:
    assert _run(box, "image-provision").returncode == 0
    assert _run(box, "image-provision", "status").returncode == 0
    refused = _run(box, "image-provision", "now")
    assert refused.returncode == 2 and refused.stdout == ""


@pytest.mark.skipif(not _SCRIPT.exists(), reason="the console script is not in this checkout")
def test_browse_submits_the_goal_and_polls_to_the_trace(box: str) -> None:
    """A browse run takes minutes, so like `sweep` it is a job the CLI must redeem — and the
    flags have to reach the route as the typed fields, not as strings or not at all."""
    _Handler.browse_bodies.clear()
    result = _run(
        box,
        "browse",
        "pick Titusville and list showtimes",
        "--start-url",
        "https://www.epictheatres.com/",
        "--max-steps",
        "7",
        "--spec",
        "local:qwen",
    )

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["status"] == "done"
    assert _Handler.browse_bodies == [
        {
            "goal": "pick Titusville and list showtimes",
            "start_url": "https://www.epictheatres.com/",
            "max_steps": 7,
            "spec": "local:qwen",
        }
    ]


@pytest.mark.skipif(not _SCRIPT.exists(), reason="the console script is not in this checkout")
def test_browse_without_a_goal_is_a_usage_error() -> None:
    result = subprocess.run(
        ["bash", str(_SCRIPT), "--token", _token("http://127.0.0.1:1"), "browse"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 2
    assert "usage" in result.stderr


@pytest.mark.skipif(not _BENCH.exists(), reason="the benchmark script is not in this checkout")
def test_the_browse_benchmark_runs_each_task_and_sums_its_phases(box: str) -> None:
    """The L0 benchmark as a repo script: every task goes through `debug-connect.sh browse`
    with the run's flags, and each prints one line with the phases added up."""
    import os

    _Handler.browse_bodies.clear()
    result = subprocess.run(
        ["bash", str(_BENCH), "L1", "--budget", "0", "--loop", "fast"],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        env={**os.environ, "JBRAIN_DEBUG_TOKEN": _token(box)},
    )

    assert result.returncode == 0, result.stderr
    header, *rows = result.stdout.strip().splitlines()
    assert header.split("\t")[:4] == ["label", "task", "outcome", "verified"]
    names = [row.split("\t")[1] for row in rows]
    assert names == ["cinema", "search", "paginated", "tab", "filter", "locator"]
    # navigation = the non-final steps' model + browser time; finish and extraction = model.
    assert rows[0].split("\t") == [
        "L1",
        "cinema",
        "answered",
        "yes",
        "21",
        "4",
        "8000",
        "7000",
        "4000",
    ]
    assert len(_Handler.browse_bodies) == 6
    first = _Handler.browse_bodies[0]
    assert first["start_url"] == "https://www.epictheatres.com/"
    assert (first["reasoning_budget"], first["loop"]) == (0, "fast")


@pytest.mark.skipif(not _BENCH.exists(), reason="the benchmark script is not in this checkout")
def test_the_browse_benchmark_runs_one_task_and_needs_a_label(box: str) -> None:
    import os

    env = {**os.environ, "JBRAIN_DEBUG_TOKEN": _token(box)}
    _Handler.browse_bodies.clear()
    one = subprocess.run(
        ["bash", str(_BENCH), "x", "--only", "tab"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        env=env,
    )
    assert one.returncode == 0, one.stderr
    assert len(one.stdout.strip().splitlines()) == 2
    assert "reasoning_budget" not in _Handler.browse_bodies[0]
    bare = subprocess.run(
        ["bash", str(_BENCH)], capture_output=True, text=True, timeout=30, check=False, env=env
    )
    assert bare.returncode == 2 and "usage" in bare.stderr


@pytest.mark.skipif(not _SCRIPT.exists(), reason="the console script is not in this checkout")
def test_minecraft_console_sends_the_command_verbatim_with_its_wait(box: str) -> None:
    # Quotes and spaces are the point: a console command like a `tellraw` JSON must arrive
    # as one string, not as shell-split words.
    cmd = 'tellraw @a {"rawtext":[{"text":"hi there"}]}'
    result = _run(box, "minecraft", "console", cmd, "5")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["received"] == {"command": cmd, "wait_s": 5.0}


@pytest.mark.skipif(not _SCRIPT.exists(), reason="the console script is not in this checkout")
def test_minecraft_set_prop_null_removes_the_override(box: str) -> None:
    result = _run(box, "minecraft", "set-prop", "transport", "null")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["received"] == {"set": {"transport": None}}


@pytest.mark.skipif(not _SCRIPT.exists(), reason="the console script is not in this checkout")
def test_panel_notify_sends_the_notice_and_waits_for_the_tap(
    box: str, tmp_path: pathlib.Path
) -> None:
    """The CLI builds the body in Python (a quote in a title, a picture as base64), resolves
    `c6` to the one panel picking up as one, and ends on the tap — not on the receipt."""
    _Handler.notice_bodies.clear()
    pic = tmp_path / "banner.png"
    pic.write_bytes(__import__("base64").b64decode(_PNG_B64))
    result = _run(
        box,
        "panel-notify",
        "c6",
        'Run "cleanup" now?',
        "--body",
        "38 GB",
        "--choice",
        "Yes",
        "--choice",
        "No",
        "--image",
        str(pic),
        "--hide",
        "30",
        "--chime",
    )
    assert result.returncode == 0, result.stderr
    sent = _Handler.notice_bodies[-1]
    assert sent["title"] == 'Run "cleanup" now?' and sent["choices"] == ["Yes", "No"]
    assert sent["body"] == "38 GB" and sent["hide_after_s"] == 30 and sent["chime"] is True
    assert sent["sender"] == "debug" and sent["image_mode"] == "auto"
    assert __import__("base64").b64decode(str(sent["image_b64"])).startswith(b"\x89PNG")
    assert '"answer": "Yes"' in result.stdout
    assert "notice n-1: answered" in result.stderr


@pytest.mark.skipif(not _SCRIPT.exists(), reason="the console script is not in this checkout")
def test_panel_notify_reports_a_refusal_as_a_failure(box: str) -> None:
    result = _run(box, "panel-notify", "c6", "refuse me", "--say", "hello", "--no-wait")
    assert result.returncode != 0
    assert "quiet_hours" in result.stdout and "06:30" in result.stdout
    assert _Handler.notice_bodies[-1]["say"] == "hello"


@pytest.mark.skipif(not _SCRIPT.exists(), reason="the console script is not in this checkout")
def test_panel_notify_can_return_without_waiting(box: str) -> None:
    result = _run(box, "panel-notify", _DEV, "Hello", "--no-wait")
    assert result.returncode == 0, result.stderr
    assert '"id": "n-1"' in result.stdout and "answered" not in result.stdout


def _pack(tmp: pathlib.Path, manifest: object, files: dict[str, str]) -> pathlib.Path:
    for name, text in files.items():
        (tmp / name).write_text(text, encoding="utf-8")
    (tmp / "pack.json").write_text(json.dumps(manifest), encoding="utf-8")
    return tmp


# An invented pack: a rules pack, a GM-only book too big for one shell argument, and a setting.
_RULES = "kind: rules\nruleset: traveller\nid: starwright_rules\nname: Starwright Rules\n"
_SETTING = "id: glass_moon\nname: Glass Moon\npremise: The twist is the moon is hollow.\n"
_BOOK = {
    "book": "glass_moon",
    "title": "Glass Moon",
    "visibility": "gm",
    # Past the ~128 KiB a single argv string may hold, so `-d "$body"` could not carry it.
    "sections": [{"section": f"p{n}", "pages": str(n), "text": "x" * 4000} for n in range(60)],
}


@pytest.mark.skipif(not _SCRIPT.exists(), reason="the console script is not in this checkout")
def test_rpg_pack_loads_rules_then_books_then_settings_from_disk(
    box: str, tmp_path: pathlib.Path
) -> None:
    _Handler.rpg_posts.clear()
    pack = _pack(
        tmp_path,
        {"settings": ["glass_moon.yaml"], "books": ["glass_moon.json"], "rules": ["rules.yaml"]},
        {"rules.yaml": _RULES, "glass_moon.yaml": _SETTING, "glass_moon.json": json.dumps(_BOOK)},
    )
    result = _run(box, "rpg-pack", str(pack))
    assert result.returncode == 0, result.stderr
    # A setting names its rules pack, so the rules go first whatever order the manifest uses.
    assert [p for p, _ in _Handler.rpg_posts] == [
        "/api/debug/rpg/rules",
        "/api/debug/rpg/books",
        "/api/debug/rpg/settings",
    ]
    assert _Handler.rpg_posts[0][1] == {"text": _RULES}
    assert _Handler.rpg_posts[1][1] == _BOOK
    assert _Handler.rpg_posts[2][1] == {"text": _SETTING}
    assert "loaded settings glass_moon" in result.stdout
    assert "3 item(s) loaded" in result.stdout
    # The box echoes a setting's premise; a campaign's text is a spoiler, so only ids print.
    assert "hollow" not in result.stdout + result.stderr


@pytest.mark.skipif(not _SCRIPT.exists(), reason="the console script is not in this checkout")
def test_rpg_pack_stops_at_the_first_refusal(box: str, tmp_path: pathlib.Path) -> None:
    _Handler.rpg_posts.clear()
    pack = _pack(
        tmp_path,
        {"rules": ["bad.yaml"], "settings": ["glass_moon.yaml"]},
        {"bad.yaml": _RULES + "refuse me\n", "glass_moon.yaml": _SETTING},
    )
    result = _run(box, "rpg-pack", str(pack))
    assert result.returncode == 1
    assert "rules_pack" in result.stdout
    assert "refused: rules bad.yaml (0 loaded before it)" in result.stderr
    assert [p for p, _ in _Handler.rpg_posts] == ["/api/debug/rpg/rules"]


@pytest.mark.skipif(not _SCRIPT.exists(), reason="the console script is not in this checkout")
@pytest.mark.parametrize(
    "manifest",
    [
        {"settings": ["../outside.yaml"]},
        {"settings": ["/etc/hostname"]},
        {"settings": ["missing.yaml"]},
        {"setting": ["glass_moon.yaml"]},
        {"settings": "glass_moon.yaml"},
        {},
        {"rules": []},
        {"settings": ["glass_moon.yaml"], "books": ["broken.json"]},
        {"settings": ["glass_moon.yaml", "latin1.yaml"]},
        {"settings": ["escape.yaml"]},
    ],
)
def test_rpg_pack_refuses_a_bad_manifest_before_sending_anything(
    box: str, tmp_path: pathlib.Path, manifest: object
) -> None:
    _Handler.rpg_posts.clear()
    (tmp_path / "outside.yaml").write_text(_SETTING, encoding="utf-8")
    pack = tmp_path / "pack"
    pack.mkdir()
    _pack(pack, manifest, {"glass_moon.yaml": _SETTING, "broken.json": '{"book": '})
    (pack / "latin1.yaml").write_bytes("name: caf\u00e9\n".encode("latin-1"))
    # A symlink resolves outside the pack, so it is refused like a `..` path.
    (pack / "escape.yaml").symlink_to(tmp_path / "outside.yaml")
    result = _run(box, "rpg-pack", str(pack))
    assert result.returncode == 2
    assert _Handler.rpg_posts == []


@pytest.mark.skipif(not _SCRIPT.exists(), reason="the console script is not in this checkout")
def test_rpg_pack_needs_a_manifest(box: str, tmp_path: pathlib.Path) -> None:
    result = _run(box, "rpg-pack", str(tmp_path))
    assert result.returncode == 2
    assert "no pack.json" in result.stderr
