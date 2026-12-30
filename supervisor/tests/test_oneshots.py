"""Export/import/reset one-shot endpoints: triggers, validation, mutual exclusion."""

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH


def test_export_import_require_token(client: TestClient) -> None:
    assert client.post("/export").status_code == 401
    assert client.get("/export/status").status_code == 401
    assert client.post("/import", json={"archive": "x"}).status_code == 401
    assert client.get("/import/status").status_code == 401
    assert client.post("/reset").status_code == 401
    assert client.get("/reset/status").status_code == 401


def test_export_starts_detached_oneshot(client: TestClient, gateway) -> None:  # type: ignore[no-untyped-def]
    resp = client.post("/export", headers=AUTH)
    assert resp.status_code == 202
    assert resp.json()["oneshot"].startswith("jbrain-export-")
    assert ("export", None) in gateway.oneshots_started


def test_import_passes_validated_archive(client: TestClient, gateway) -> None:  # type: ignore[no-untyped-def]
    name = "import-20260610-134500.jbrain.tar"
    resp = client.post("/import", json={"archive": name}, headers=AUTH)
    assert resp.status_code == 202
    assert ("import", name) in gateway.oneshots_started


def test_import_rejects_unsafe_archive_names(client: TestClient, gateway) -> None:  # type: ignore[no-untyped-def]
    for bad in (
        "../../etc/passwd",
        "import-20260610-134500.jbrain.tar; rm -rf /",
        "export-20260610-134500.jbrain.tar",
        "import-x.jbrain.tar",
        "",
    ):
        resp = client.post("/import", json={"archive": bad}, headers=AUTH)
        assert resp.status_code == 400, bad
    assert gateway.oneshots_started == []


def test_reset_starts_detached_oneshot(client: TestClient, gateway) -> None:  # type: ignore[no-untyped-def]
    resp = client.post("/reset", headers=AUTH)
    assert resp.status_code == 202
    assert resp.json()["oneshot"].startswith("jbrain-reset-")
    assert ("reset", None) in gateway.oneshots_started


def test_provision_requires_token(client: TestClient) -> None:
    assert client.post("/provision").status_code == 401
    assert client.get("/provision/status").status_code == 401


def test_provision_starts_detached_oneshot(client: TestClient, gateway) -> None:  # type: ignore[no-untyped-def]
    resp = client.post("/provision", headers=AUTH)
    assert resp.status_code == 202
    assert resp.json()["oneshot"].startswith("jbrain-provision-")
    assert ("provision", None) in gateway.oneshots_started


def test_provision_status_lifecycle(client: TestClient, gateway) -> None:  # type: ignore[no-untyped-def]
    assert client.get("/provision/status", headers=AUTH).json()["state"] == "none"

    client.post("/provision", headers=AUTH)
    running = client.get("/provision/status", headers=AUTH).json()
    assert running["state"] == "running"
    assert "[provision]" in running["log_tail"]
    # A running provision keeps other kinds' status independent.
    assert client.get("/export/status", headers=AUTH).json()["state"] == "none"

    gateway.oneshot_running = None
    done = client.get("/provision/status", headers=AUTH).json()
    assert done["state"] == "exited"
    assert done["exit_code"] == 0


def test_provision_excludes_others(client: TestClient, gateway) -> None:  # type: ignore[no-untyped-def]
    assert client.post("/provision", headers=AUTH).status_code == 202
    assert client.post("/provision", headers=AUTH).status_code == 409
    assert client.post("/update", headers=AUTH).status_code == 409
    assert client.post("/export", headers=AUTH).status_code == 409

    # And a running update blocks a provision.
    gateway.oneshot_running = None
    gateway.updater_running = True
    assert client.post("/provision", headers=AUTH).status_code == 409


def test_image_provision_requires_token(client: TestClient) -> None:
    assert client.post("/image-provision").status_code == 401
    assert client.get("/image-provision/status").status_code == 401


def test_image_provision_is_its_own_guarded_oneshot(
    client: TestClient, gateway
) -> None:  # type: ignore[no-untyped-def]
    """The PWA's "Download image model": its own status, and the same one-shot guard as
    the LLM download, so it never races an update over the weights or .env."""
    resp = client.post("/image-provision", headers=AUTH)
    assert resp.status_code == 202
    assert resp.json()["oneshot"].startswith("jbrain-image-provision-")
    running = client.get("/image-provision/status", headers=AUTH).json()
    assert running["state"] == "running"
    assert client.get("/provision/status", headers=AUTH).json()["state"] == "none"
    assert client.post("/image-provision", headers=AUTH).status_code == 409
    assert client.post("/update", headers=AUTH).status_code == 409
    gateway.oneshot_running = None
    gateway.updater_running = True
    assert client.post("/image-provision", headers=AUTH).status_code == 409


def test_image_provision_syncs_then_starts_comfyui() -> None:
    """The command: the weight sync first (best-effort, so its failure still starts
    the service), the music service brought in line with it, then a forced recreate,
    which is what rebuilds a container left on a network an update removed. Never a
    pull: the image is a floating tag, and moving it under a working box has no smoke
    test and no rollback."""
    from supervisor.gateway import IMAGE_PROVISION_COMMAND

    assert IMAGE_PROVISION_COMMAND.split("; ") == [
        "sh src/deploy/image-models-sync.sh",
        "sh src/deploy/gufo-music-service.sh",
        "sh src/deploy/gufo-tts-service.sh",
        "exec docker compose --profile comfyui up -d --force-recreate comfyui",
    ]
    assert "pull" not in IMAGE_PROVISION_COMMAND


def test_image_provision_installs_or_removes_named_opt_in_models(
    client: TestClient,
    gateway,  # type: ignore[no-untyped-def]
) -> None:
    """Settings' per-model Download and Remove ride the same guarded one-shot."""
    resp = client.post("/image-provision", json={"ids": ["yue2-3b"]}, headers=AUTH)
    assert resp.status_code == 202
    assert gateway.oneshots_started[-1] == ("image-provision", "yue2-3b")
    status = client.get("/image-provision/status", headers=AUTH).json()
    assert status["target"] == "download yue2-3b"
    gateway.oneshot_running = None
    resp = client.post(
        "/image-provision", json={"ids": ["yue2-3b"], "remove": True}, headers=AUTH
    )
    assert resp.status_code == 202
    assert gateway.oneshots_started[-1] == ("image-provision", "remove yue2-3b")
    status = client.get("/image-provision/status", headers=AUTH).json()
    assert status["target"] == "remove yue2-3b"
    gateway.oneshot_running = None
    client.post("/image-provision", headers=AUTH)
    assert client.get("/image-provision/status", headers=AUTH).json()["target"] == ""


@pytest.mark.parametrize(
    "body",
    [
        {"ids": ["yue2-3b; rm -rf /"]},
        {"ids": ["../x"]},
        {"ids": ["Y"]},
        {"ids": [f"m{i}" for i in range(9)]},
        {"remove": True},
    ],
)
def test_image_provision_refuses_a_bad_model_list(
    client: TestClient,
    body: dict[str, object],
) -> None:
    assert client.post("/image-provision", json=body, headers=AUTH).status_code == 422


def test_image_models_command_quotes_each_id_and_never_recreates_comfyui() -> None:
    from supervisor.gateway import image_models_command

    assert "image-models-sync.sh yue2-3b ||" in image_models_command(
        ["yue2-3b"], remove=False
    )
    assert "image-models-sync.sh --remove 'a b' ||" in image_models_command(
        ["a b"], remove=True
    )
    assert "comfyui" not in image_models_command(["yue2-3b"], remove=False)


@pytest.mark.parametrize(
    ("sync_rc", "service_rc", "tts_rc", "want"),
    [(0, 0, 0, 0), (3, 0, 0, 3), (0, 1, 0, 1), (3, 1, 0, 1), (0, 0, 1, 1)],
)
def test_image_models_command_runs_the_service_steps_and_reports_any_failure(
    tmp_path: Path, sync_rc: int, service_rc: int, tts_rc: int, want: int
) -> None:
    """A half-done remove may have left no model, so both service steps run after a
    failed sync too; and a failure of any shows in Settings as the run's stop."""
    from supervisor.gateway import image_models_command

    deploy = tmp_path / "src" / "deploy"
    deploy.mkdir(parents=True)
    (deploy / "image-models-sync.sh").write_text(f"echo sync $*\nexit {sync_rc}\n")
    (deploy / "gufo-music-service.sh").write_text(f"echo service\nexit {service_rc}\n")
    (deploy / "gufo-tts-service.sh").write_text(f"echo speech\nexit {tts_rc}\n")
    result = subprocess.run(
        ["sh", "-c", image_models_command(["yue2-3b"], remove=True)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.stdout.split("\n")[:3] == [
        "sync --remove yue2-3b",
        "service",
        "speech",
    ]
    assert result.returncode == want


def test_oneshots_and_update_exclude_each_other(client: TestClient, gateway) -> None:  # type: ignore[no-untyped-def]
    assert client.post("/export", headers=AUTH).status_code == 202
    assert client.post("/export", headers=AUTH).status_code == 409
    assert (
        client.post(
            "/import",
            json={"archive": "import-20260610-134500.jbrain.tar"},
            headers=AUTH,
        ).status_code
        == 409
    )
    assert client.post("/reset", headers=AUTH).status_code == 409
    assert client.post("/update", headers=AUTH).status_code == 409

    gateway.oneshot_running = None
    gateway.updater_running = True
    assert client.post("/export", headers=AUTH).status_code == 409
    assert client.post("/reset", headers=AUTH).status_code == 409


def test_running_reset_blocks_every_other_oneshot(client: TestClient, gateway) -> None:  # type: ignore[no-untyped-def]
    assert client.post("/reset", headers=AUTH).status_code == 202
    assert client.post("/reset", headers=AUTH).status_code == 409
    assert client.post("/export", headers=AUTH).status_code == 409
    assert (
        client.post(
            "/import",
            json={"archive": "import-20260610-134500.jbrain.tar"},
            headers=AUTH,
        ).status_code
        == 409
    )
    assert client.post("/update", headers=AUTH).status_code == 409


def test_status_lifecycle_per_kind(client: TestClient, gateway) -> None:  # type: ignore[no-untyped-def]
    assert client.get("/export/status", headers=AUTH).json()["state"] == "none"

    client.post("/export", headers=AUTH)
    assert client.get("/export/status", headers=AUTH).json()["state"] == "running"
    # The import status is independent of the export's.
    assert client.get("/import/status", headers=AUTH).json()["state"] == "none"

    gateway.oneshot_running = None
    done = client.get("/export/status", headers=AUTH).json()
    assert done["state"] == "exited"
    assert done["exit_code"] == 0


def test_reset_status_lifecycle(client: TestClient, gateway) -> None:  # type: ignore[no-untyped-def]
    assert client.get("/reset/status", headers=AUTH).json()["state"] == "none"

    client.post("/reset", headers=AUTH)
    running = client.get("/reset/status", headers=AUTH).json()
    assert running["state"] == "running"
    assert "[reset]" in running["log_tail"]
    # Other kinds keep their own status while a reset runs.
    assert client.get("/export/status", headers=AUTH).json()["state"] == "none"

    gateway.oneshot_running = None
    done = client.get("/reset/status", headers=AUTH).json()
    assert done["state"] == "exited"
    assert done["exit_code"] == 0
